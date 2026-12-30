"""The optimized master of a map piece, from the draft GLB an order brings. In Blender, headless.

    blender -b --factory-startup --python-exit-code 1 --python tools/master.py -- make DRAFT.glb OUT \\
        --name station_bench --materials DIR [--tolerance 0.004] [--target N] [--keep-waves]
    ... -- export MODEL.blend OUT --name station_bench --draft DRAFT.glb     a blend a person changed
    ... --whole                                     either of the two, when tools/sizes.py follows
    ... --moving moving.json                        either of the two: the groups of parts that move
    ... -- pictures BEFORE.glb AFTER.glb OUT --views views.json             the same cameras, twice

tools/order.py runs these; the order itself is references/orders.md. `make` changes the draft in four
steps, and none of them moves a surface further than --tolerance (metres):

- **Materials.** A tiling material (`extras.tile`: metres per repeat) that looks like one of the
  library's becomes that one; a new one is written to OUT/materials, for the caller to add. The
  limits are measured on the six models of 2026-12-24: merges a person accepted were up to 2.3
  apart (CIE76), colours kept apart 2.8 and more. A picture that does not repeat stays the model's.
- **Fine waves** (a corrugated sheet) become a flat sheet with the waves in its normal map:
  44760 triangles for one roof. Their height is counted from the middle, so a wave of 18 mm is 36 mm
  from valley to crest. --keep-waves leaves them as they are.
- **Hidden triangles.** One goes only when no ray from anywhere on it reaches the open, directly or
  by way of a surface that does: a room seen through a door stays, what is inside a post does not.
  What only another group of --moving covers stays too, on both: it shows when that one moves.
- **Fewer triangles.** Each loose piece is collapsed (Blender's Decimate) as far as the distance
  between the two surfaces allows, measured both ways on vertices, edges and faces, and brought back
  to its own outer size. A normal or a UV comes from the draft's surface at that place.

A part keeps `extras.part` and `extras.level`; the pivot and the axes are the draft's.
Writes OUT/<name>.blend, <name>_original.glb (the maps as they came: tools/export_outputs.py reads
it), web/<name>_final.glb (WebP) and master.json; prints one JSON line, or `FAILED <reason>`, exit 1.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
import time
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Quaternion, Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from game_textures import Images, read_glb, write_png                      # noqa: E402

LEVELS = {"part": "_Part", "detail": "_Detail"}                             # "main" has no suffix
KINDS = ("flat", "glow", "glass")
SAME_COLOUR, SAME_ROUGHNESS, SAME_METALLIC = 2.5, 0.08, 0.05
GAP = 0.001                # a surface this close to another one is covered by it
SMALL = 64                 # a piece of so few triangles goes to sizes.py as it is in the draft
NARROW = 0.005             # a groove this wide shows what lies under it
WAVE_LENGTH, WAVE_HEIGHT, WAVE_COUNT = 0.4, 0.06, 6     # the longest, the highest, the fewest
DTYPE = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}


def camel(s: str) -> str:
    return "".join(w[:1].upper() + w[1:] for w in re.split(r"[^A-Za-z0-9]+", s)) or "Part"


# ------------------------------------------------------------------ the draft

def accessor(g: dict, b: bytes, i: int) -> np.ndarray:
    a = g["accessors"][i]
    if "sparse" in a or "bufferView" not in a:
        raise ValueError("the draft has compressed or sparse geometry, which an order does not use")
    v, t, w = g["bufferViews"][a["bufferView"]], np.dtype(DTYPE[a["componentType"]]), WIDTH[a["type"]]
    at, step = v.get("byteOffset", 0) + a.get("byteOffset", 0), v.get("byteStride") or t.itemsize * w
    if at + step * (a["count"] - 1) + t.itemsize * w > len(b):
        raise ValueError("the draft GLB is cut off")
    out = np.ndarray((a["count"], w), t, b, at, (step, t.itemsize)).astype(np.float64)
    return out / np.iinfo(t).max if a.get("normalized") else out


def local(n: dict) -> np.ndarray:
    if "matrix" in n:
        return np.array(n["matrix"], float).reshape(4, 4).T
    x, y, z, w = n.get("rotation", (0, 0, 0, 1))
    return np.array(Matrix.LocRotScale(Vector(n.get("translation", (0, 0, 0))), Quaternion((w, x, y, z)), Vector(n.get("scale", (1, 1, 1)))))


class Draft:
    """Every triangle of the draft, in Blender's axes: corners P, normals N, UVs (V up), material M,
    part K (an index into `parts`)."""

    def __init__(self, path: Path):
        try:
            self.g, self.bin = read_glb(path)
        except (ValueError, IndexError, KeyError, OSError) as e:
            raise ValueError(f"the draft {path.name} is not a readable GLB") from e
        g = self.g
        if g.get("skins") or g.get("animations"):
            raise ValueError("the draft has a skeleton or an animation; an order is for a still map piece")
        self.parts: list[tuple[str, str]] = []
        got: list[list] = [[], [], [], [], []]
        todo = [(i, np.eye(4), None) for i in g["scenes"][g.get("scene", 0)].get("nodes", [])]
        while todo:
            i, m, part = todo.pop(0)
            n = g["nodes"][i]
            m, x = m @ local(n), n.get("extras") or {}
            if x.get("part"):
                part = (str(x["part"]), str(x.get("level") or "main"))
            todo += [(c, m, part) for c in n.get("children", [])]
            if "mesh" in n:
                self.read(n, m, part or (n.get("name") or f"node_{i}", "main"), got)
        if not got[0]:
            raise ValueError("the draft has no triangles")
        self.P, self.N, self.U = (np.concatenate(x) for x in got[:3])
        self.M, self.K = (np.concatenate(x) for x in got[3:])
        self.normals()

    def read(self, n: dict, m: np.ndarray, part: tuple[str, str], got: list) -> None:
        if part not in self.parts:
            self.parts.append(part)
        for p in self.g["meshes"][n["mesh"]]["primitives"]:
            if p.get("mode", 4) != 4 or "POSITION" not in p["attributes"]:
                continue
            at = {k: accessor(self.g, self.bin, v) for k, v in p["attributes"].items() if k in ("POSITION", "NORMAL", "TEXCOORD_0")}
            co = at["POSITION"]
            f = accessor(self.g, self.bin, p["indices"]).astype(int).ravel() if "indices" in p else np.arange(len(co))
            if len(f) < 3:
                continue
            f = f[:len(f) // 3 * 3].reshape(-1, 3)
            if f.max() >= len(co) or not np.isfinite(co).all():
                raise ValueError("the draft GLB has broken geometry")
            if np.linalg.det(m[:3, :3]) < 0:
                f = f[:, ::-1]
            tri = (co @ m[:3, :3].T + m[:3, 3])[f]
            flat = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
            nor = (at["NORMAL"] @ np.linalg.inv(m[:3, :3]))[f] if "NORMAL" in at else np.repeat(flat[:, None], 3, 1)
            uv = at["TEXCOORD_0"][f] if "TEXCOORD_0" in at else np.zeros((len(f), 3, 2))
            turn = lambda a: np.stack([a[..., 0], -a[..., 2], a[..., 1]], -1)
            for to, a in zip(got, (turn(tri), turn(nor), np.stack([uv[..., 0], 1 - uv[..., 1]], -1),
                                   np.full(len(f), p.get("material", -1)), np.full(len(f), self.parts.index(part)))):
                to.append(a)

    def normals(self) -> None:
        c = np.cross(self.P[:, 1] - self.P[:, 0], self.P[:, 2] - self.P[:, 0])
        self.area = np.linalg.norm(c, axis=1) / 2
        self.F = c / np.maximum(self.area * 2, 1e-20)[:, None]              # the flat normal
        size = np.linalg.norm(self.N, axis=-1, keepdims=True)
        self.N = np.where(size > 1e-6, self.N / np.maximum(size, 1e-20), self.F[:, None])


def group_of(parts: list[tuple[str, str]], moving: list[dict]) -> np.ndarray:
    """The group of each part: 0 stands still, 1 is the first of the order's `moving`, and so on."""
    at = {name: k for k, m in enumerate(moving, 1) for name in m["parts"]}
    return np.array([at.get(name, 0) for name, _ in parts], int)


def read_moving(path: str | None) -> list[dict]:
    return json.loads(Path(path).read_text(encoding="utf-8")) if path else []


def weld(p: np.ndarray, grid: float = 5e-5) -> np.ndarray:
    """The index of each point's place. Three shifted grids, so that no pair is cut by a cell's edge."""
    keys = [np.unique(np.floor(p / grid + s).astype(np.int64), axis=0, return_inverse=True)[1].ravel() for s in (0, 1 / 3, 2 / 3)]
    lab = keys[0]
    while True:
        old = lab
        for k in keys:
            low = np.full(k.max() + 1, len(p))
            np.minimum.at(low, k, lab)
            lab = low[k]
        if (lab == old).all():
            return np.unique(lab, return_inverse=True)[1].ravel()


def loose(faces: np.ndarray) -> np.ndarray:
    """The loose piece of each triangle."""
    up = list(range(faces.max() + 1))

    def top(x: int) -> int:
        while up[x] != x:
            up[x] = up[up[x]]
            x = up[x]
        return x
    for a, b, c in faces.tolist():
        a = top(a)
        up[top(b)] = a
        up[top(c)] = a
    return np.unique([top(a) for a in faces[:, 0].tolist()], return_inverse=True)[1].ravel()


def solid(p: np.ndarray, f: np.ndarray) -> bool:
    """A closed piece whose triangles look outward: nobody sees its inner side."""
    e = np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
    n = f.max() + 1
    there, back = np.sort(e[:, 0] * n + e[:, 1]), np.sort(e[:, 1] * n + e[:, 0])
    return bool((there == back).all()) and volume(p) > 0


def volume(p: np.ndarray) -> float:
    q = p - p[0, 0]
    return float(np.einsum("ij,ij->i", q[:, 0], np.cross(q[:, 1], q[:, 2])).sum() / 6)


# ------------------------------------------------------------------ materials

def lab(rgb) -> np.ndarray:
    c = np.asarray(rgb, float)
    c = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    x = c @ np.array([[0.4124, 0.2126, 0.0193], [0.3576, 0.7152, 0.1192], [0.1805, 0.0722, 0.9505]]) / (0.9505, 1, 1.089)
    x = np.where(x > 0.008856, np.cbrt(x), 7.787 * x + 16 / 116)
    return np.array([116 * x[1] - 16, 500 * (x[0] - x[1]), 200 * (x[1] - x[2])])


def hexa(rgb) -> str:
    return "".join(f"{round(max(0, min(1, float(c))) * 255):02X}" for c in rgb)


def srgb(c: float) -> float:
    return c * 12.92 if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


class Materials:
    """The draft's materials as the library's, the new ones, and the ones that stay the model's own."""

    def __init__(self, draft: Draft, library: Path, out: Path):
        self.g, self.library, self.out = draft.g, library, out
        self.images = Images(draft.g, draft.bin, out)
        f = library / "materials.json"
        self.known = json.loads(f.read_text(encoding="utf-8"))["materials"] if f.is_file() else []
        self.names = {m["name"] for m in self.known}
        self.new: list[dict] = []
        self.made: dict[str, bpy.types.Material] = {}
        self.of = {int(i): self.entry(int(i)) for i in np.unique(draft.M)}

    def entry(self, i: int) -> dict:
        m = self.g["materials"][i] if i >= 0 else {}
        p, x, name = m.get("pbrMetallicRoughness", {}), m.get("extensions", {}), m.get("name", "")
        tex = {"BaseColor": p.get("baseColorTexture"), "ORM": p.get("metallicRoughnessTexture"), "Normal": m.get("normalTexture")}
        base, glow = p.get("baseColorFactor", [1, 1, 1, 1]), m.get("emissiveFactor", [0, 0, 0])
        k = x.get("KHR_materials_emissive_strength", {}).get("emissiveStrength", 1)
        kind, sides = name.split("_")[0].lower(), 2 if m.get("doubleSided") else 1
        tile = (m.get("extras") or {}).get("tile")
        if not any(tex.values()) and not m.get("emissiveTexture"):
            plain = {"kind": kind if kind in KINDS else "glow" if any(glow) else "plain",
                     "base": [round(c, 4) for c in base[:3]], "alpha": round(base[3], 4),
                     "metallic": round(p.get("metallicFactor", 1), 4), "roughness": round(p.get("roughnessFactor", 1), 4),
                     "glow": [round(c * k, 3) for c in glow],
                     "through": round(x.get("KHR_materials_transmission", {}).get("transmissionFactor", 0), 4), "sides": sides}
            return self.plain(plain)
        full = all(tex.values()) and base == [1, 1, 1, 1] and p.get("metallicFactor", 1) == p.get("roughnessFactor", 1) == 1
        if tile and full and not m.get("emissiveTexture") and not any(glow):
            return self.tiling(kind or "painted", float(tile), {k: self.images.source(t) for k, t in tex.items()}, sides)
        return {"name": camel(name) if name else f"Material_{i}", "own": i}

    def plain(self, want: dict) -> dict:
        flat = lambda p: [*p["base"], p["alpha"], p["metallic"], p["roughness"], *p["glow"], p["through"], p["sides"]]
        for m in self.known + self.new:
            if "plain" in m and m["plain"]["kind"] == want["kind"] and np.abs(np.subtract(flat(m["plain"]), flat(want))).max() < 0.002:
                return m
        return self.add(f"{want['kind'].capitalize()}_{hexa(map(srgb, want['base']))}", {"plain": want})

    def tiling(self, kind: str, tile: float, src: dict, sides: int) -> dict:
        mean = lambda i: self.images.pixels(i)[..., :3].reshape(-1, 3).mean(0) / 255
        colour, orm = mean(src["BaseColor"]), mean(src["ORM"])
        best = None
        for m in self.known + self.new:
            if m.get("kind") != kind or m.get("tile") != tile or abs(m["roughness"] - orm[1]) > SAME_ROUGHNESS \
                    or abs(m["metallic"] - orm[2]) > SAME_METALLIC or m.get("sides", 2) < sides:
                continue
            d = float(np.linalg.norm(lab(m["colour"]) - lab(colour)))
            if d < (best[0] if best else SAME_COLOUR):
                best = d, m
        if best:
            return best[1]
        return self.add(f"{kind.capitalize()}_{hexa(colour)}", {
            "kind": kind, "tile": tile, "colour": [round(float(c), 4) for c in colour], "roughness": round(float(orm[1]), 3),
            "metallic": round(float(orm[2]), 3), "sides": 2}, src)

    def add(self, name: str, entry: dict, src: dict | None = None) -> dict:
        stem, k = name, 2
        while name in self.names:
            name, k = f"{stem}_{k}", k + 1
        self.names.add(name)
        entry = {"name": name, **entry}
        if src:
            (self.out / "materials").mkdir(exist_ok=True)
            entry["maps"] = {}
            for slot, i in src.items():
                data, ext = self.images.data(i)
                entry["maps"][slot] = f"T_{name}_{slot}{ext}"
                (self.out / "materials" / entry["maps"][slot]).write_bytes(data)
        self.new.append(entry)
        return entry

    def clear(self, e: dict) -> bool:
        """See-through: it hides nothing that is behind it."""
        if "own" in e:
            return self.g["materials"][e["own"]].get("alphaMode", "OPAQUE") != "OPAQUE"
        return "plain" in e and (e["plain"]["alpha"] < 1 or e["plain"]["through"] > 0)

    def file(self, entry: dict, slot: str) -> Path:
        f = entry["maps"][slot]
        return next((d / f for d in (self.library, self.out / "materials", self.out / "textures") if (d / f).is_file()), self.library / f)

    # -- as Blender materials

    def blender(self, e: dict) -> bpy.types.Material:
        if e["name"] not in self.made:
            mat = self.made[e["name"]] = bpy.data.materials.new("M_" + e["name"])
            mat.use_nodes = True
            b = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
            (self.wire_plain if "plain" in e else self.wire_own if "own" in e else self.wire_maps)(mat, b, e)
        return self.made[e["name"]]

    def wire_plain(self, mat, b, e: dict) -> None:
        p = e["plain"]
        b.inputs["Base Color"].default_value = (*p["base"], 1)
        for slot, v in (("Alpha", p["alpha"]), ("Metallic", p["metallic"]), ("Roughness", p["roughness"]), ("Transmission Weight", p["through"])):
            b.inputs[slot].default_value = v
        k = max(p["glow"])
        if k:
            b.inputs["Emission Color"].default_value = (*(c / k for c in p["glow"]), 1)
            b.inputs["Emission Strength"].default_value = k
        mat.use_backface_culling = p["sides"] == 1
        if p["alpha"] < 1 and hasattr(mat, "surface_render_method"):
            mat.surface_render_method = "BLENDED"

    def wire_maps(self, mat, b, e: dict) -> None:
        where = e.get("folder", "../materials")
        img = {s: picture(self.file(e, s), f"//{where}/{f}", s == "BaseColor") for s, f in e["maps"].items()}
        wire(mat, b, img)
        mat.use_backface_culling = e.get("sides", 2) == 1

    def wire_own(self, mat, b, e: dict) -> None:
        """A material only this model has: its pictures and its factors, as the draft has them."""
        m = self.g["materials"][e["own"]]
        p, img = m.get("pbrMetallicRoughness", {}), {}
        for slot, ref in (("BaseColor", p.get("baseColorTexture")), ("ORM", p.get("metallicRoughnessTexture")),
                          ("Normal", m.get("normalTexture")), ("Emissive", m.get("emissiveTexture"))):
            if ref:
                i = self.images.source(ref)
                data, ext = self.images.data(i)
                f = self.out / f".own{ext}"
                f.write_bytes(data)
                img[slot] = picture(f, f"//Image_{i}{ext}", slot in ("BaseColor", "Emissive"), f"Image_{i}")
                f.unlink()
        base = p.get("baseColorFactor", [1, 1, 1, 1])
        b.inputs["Base Color"].default_value = (*base[:3], 1)
        b.inputs["Alpha"].default_value = base[3]
        glow = m.get("emissiveFactor", [0, 0, 0])
        b.inputs["Emission Color"].default_value = (*glow, 1)
        b.inputs["Emission Strength"].default_value = m.get("extensions", {}).get(
            "KHR_materials_emissive_strength", {}).get("emissiveStrength", 1) if any(glow) else 0
        wire(mat, b, img, p.get("metallicFactor", 1), p.get("roughnessFactor", 1), base[:3])
        if m.get("alphaMode") == "BLEND" and "BaseColor" in img:
            tex = b.inputs["Base Color"].links[0].from_node
            mat.node_tree.links.new((tex if tex.type == "TEX_IMAGE" else tex.inputs[6].links[0].from_node).outputs["Alpha"], b.inputs["Alpha"])
        mat.use_backface_culling = not m.get("doubleSided")


def picture(path: Path, rel: str, colour: bool, name: str = "") -> bpy.types.Image:
    im = bpy.data.images.load(str(path), check_existing=False)
    im.name = name or path.stem
    im.colorspace_settings.name = "sRGB" if colour else "Non-Color"
    im.pack()
    im.filepath_raw = rel                                   # beside the blend, never this computer's path
    for p in im.packed_files:
        p.filepath = rel
    return im


def wire(mat, b, img: dict, metallic: float = 1, roughness: float = 1, base=(1, 1, 1)) -> None:
    t = mat.node_tree
    node = {}
    for k, (slot, im) in enumerate(img.items()):
        n = node[slot] = t.nodes.new("ShaderNodeTexImage")
        n.image, n.location = im, (-900, 300 - 300 * k)
    if "BaseColor" in node:
        out = node["BaseColor"].outputs["Color"]
        if min(base) < 1:
            mix = t.nodes.new("ShaderNodeMix")
            mix.data_type, mix.blend_type, mix.inputs[0].default_value = "RGBA", "MULTIPLY", 1
            t.links.new(out, mix.inputs[6])
            mix.inputs[7].default_value = (*base, 1)
            out = mix.outputs[2]
        t.links.new(out, b.inputs["Base Color"])
    b.inputs["Metallic"].default_value, b.inputs["Roughness"].default_value = metallic, roughness
    if "ORM" in node:
        sep = t.nodes.new("ShaderNodeSeparateColor")
        sep.location = (-500, 0)
        t.links.new(node["ORM"].outputs["Color"], sep.inputs[0])
        for ch, slot, k in (("Blue", "Metallic", metallic), ("Green", "Roughness", roughness)):
            out = sep.outputs[ch]
            if k != 1:
                mul = t.nodes.new("ShaderNodeMath")
                mul.operation, mul.inputs[1].default_value = "MULTIPLY", k
                t.links.new(out, mul.inputs[0])
                out = mul.outputs[0]
            t.links.new(out, b.inputs[slot])
    if "Normal" in node:
        nm = t.nodes.new("ShaderNodeNormalMap")
        nm.location = (-500, -300)
        t.links.new(node["Normal"].outputs["Color"], nm.inputs["Color"])
        t.links.new(nm.outputs["Normal"], b.inputs["Normal"])
    if "Emissive" in node:
        t.links.new(node["Emissive"].outputs["Color"], b.inputs["Emission Color"])


# ------------------------------------------------------------------ fine waves

def waves(d: Draft, piece: np.ndarray, tile: float) -> dict | None:
    """Flatten a corrugated sheet in place. The waves run along x, y or z; None when it has none."""
    for axis in range(3):
        a = np.eye(3)[axis]
        sheet = piece[(np.abs(d.F[piece, axis]) < 0.8)]
        if len(sheet) < 0.5 * len(piece) or not 0.02 < np.average(np.abs(d.F[sheet, axis]), weights=d.area[sheet]) :
            continue
        w = profile(d, sheet, axis)
        if w:
            break
    else:
        return None
    length, height, table, start, up = w
    lift = lambda t: np.interp(((t - start) / length) % 1, np.linspace(0, 1, len(table)), table)
    keep = d.P[piece].copy(), d.N[piece].copy()
    # The way out of the sheet at each vertex, without the waves: the mean of its faces, across the axis.
    at = weld(d.P[piece].reshape(-1, 3))
    out = np.zeros((at.max() + 1, 3))
    inside = np.isin(piece, sheet)
    across = d.F[piece] - d.F[piece] @ a[:, None] * a
    across *= np.sign(across @ up)[:, None] * (d.area[piece] * inside)[:, None]
    np.add.at(out, at, np.repeat(across, 3, axis=0))
    out /= np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-20)
    d.P[piece] -= (lift(d.P[piece][..., axis])[..., None] * out[at].reshape(-1, 3, 3))
    height = straight(d, piece, keep[0], axis, length, height)
    n = d.N[sheet] - (d.N[sheet] @ a)[..., None] * a
    d.N[sheet] = n
    d.normals()
    left = profile(d, sheet, axis, raw=(length, start))
    if left is None or left > height * 0.15:                # not a sheet this can flatten: as it was
        d.P[piece], d.N[piece] = keep
        d.normals()
        return None
    # Which way the picture lies: along U or V, and with or against the axis.
    e1, e2 = d.P[sheet, 1] - d.P[sheet, 0], d.P[sheet, 2] - d.P[sheet, 0]
    u1, u2 = d.U[sheet, 1] - d.U[sheet, 0], d.U[sheet, 2] - d.U[sheet, 0]
    grad = lambda k: (u1[:, k, None] * np.cross(e2, d.F[sheet]) + u2[:, k, None] * np.cross(d.F[sheet], e1))[:, axis]
    along = [np.abs(grad(k)).sum() for k in (0, 1)]         # already weighted: twice the area is in it
    k = int(along[1] > along[0])
    run = grad(k)
    sign = 1.0 if run.sum() >= 0 else -1.0
    count = max(1, round(tile / length))
    size = count * length                                   # metres of the new picture: whole waves
    under = (d.F[sheet] @ up) < 0
    uv = d.U[sheet] * (tile / size)
    uv[..., k] = sign * (d.P[sheet][..., axis] - start) / size + (0.5 / count) * under[:, None]
    d.U[sheet] = uv
    return {"sheet": sheet, "length": round(length * 1000), "height": round(height * 500), "way": "UV"[k], "count": count,
            "size": size, "table": table, "sign": sign}


def straight(d: Draft, piece: np.ndarray, before: np.ndarray, axis: int, length: float, height: float) -> float:
    """Each row of vertices along a flattened sheet on one line again, so that its faces are flat and can go.
    The line comes from the row as it was: a wave fitted to its own vertices. The height those have."""
    p, q = d.P[piece].reshape(-1, 3), before.reshape(-1, 3)
    side = [i for i in range(3) if i != axis]
    row = weld(np.column_stack([p[:, side], np.zeros(len(p))]), 0.005)
    order, seen = np.argsort(row, kind="stable"), []
    for r in np.split(order, np.flatnonzero(np.diff(row[order])) + 1):
        while len(r) and np.ptp(q[r, axis]) > 2 * length and len(np.unique(np.round(q[r, axis], 4))) > 40:
            turn = 2 * np.pi / length * q[r, axis][:, None] * np.arange(1, 9)     # the underside is no plain sine
            a = np.column_stack([np.ones(len(r)), np.cos(turn), np.sin(turn)])
            x = np.linalg.lstsq(a, q[r][:, side], rcond=None)[0]
            rest = np.abs(q[r][:, side] - a @ x).max(1)
            if rest.max() < height * 0.03:
                p[np.ix_(r, side)] = x[0]
                seen.append(float(np.ptp(a[:, 1:] @ x[1:] @ (x[1] + x[9]) / max(np.linalg.norm(x[1] + x[9]), 1e-9))))
                break
            r = r[rest < rest.max() / 2]                    # a vertex of something else, close to the row
    d.P[piece] = p.reshape(-1, 3, 3)
    return float(np.median(seen)) if seen else height


def profile(d: Draft, sheet: np.ndarray, axis: int, raw=None):
    """(length, height, one wave's heights around their mean, where it starts, the way up), looked at
    along three lines. With raw=(length, start): the height of what is left of that wave."""
    big = sheet[np.argsort(-d.area[sheet])[:2000]]
    f = d.F[big] - d.F[big][:, axis][:, None] * np.eye(3)[axis]
    f /= np.maximum(np.linalg.norm(f, axis=1, keepdims=True), 1e-20)
    up = np.zeros(3)
    up[[i for i in range(3) if i != axis][int(np.abs(f).mean(0)[[i for i in range(3) if i != axis]].argmax())]] = 1
    pts = d.P[sheet].reshape(-1, 3)
    lo, hi = pts.min(0), pts.max(0)
    span = hi[axis] - lo[axis]
    tree = BVHTree.FromPolygons(pts.tolist(), np.arange(len(pts)).reshape(-1, 3).tolist())
    n = int(min(4096, max(64, span / 0.0023)))
    t = lo[axis] + span * (np.arange(n) + 0.5) / n
    side = 3 - axis - int(up.argmax())
    found = []
    for share in (0.5, 0.37, 0.61):
        o = lo + (hi - lo) * share
        o[int(up.argmax())] = hi[int(up.argmax())] + 0.05
        o[side] = lo[side] + (hi[side] - lo[side]) * share
        hit = []
        for x in t:
            o[axis] = x
            h = tree.ray_cast(o.tolist(), (-up).tolist())
            if h[0] is None:
                hit.append((np.nan, 1))
                continue
            m = np.array(h[1])
            m[axis] = 0                                     # the sheet's slope, without the waves'
            hit.append((h[0][int(up.argmax())], abs(m @ up) / max(np.linalg.norm(m), 1e-9)))
        h, lean = np.array(hit).T
        ok = np.isfinite(h)
        if ok.mean() < 0.9:
            continue
        h = np.interp(t, t[ok], h[ok])
        h = h - np.polyval(np.polyfit(t, h, 1), t)
        found.append((h, float(np.median(lean[ok]))))       # seen from above, a wave on a slope is taller
    if len(found) < 2:
        return None
    if raw:
        fold = ((t - raw[1]) / raw[0] * 32).astype(int) % 32
        return float(np.median([np.ptp([np.median(h[fold == k]) for k in range(32) if (fold == k).any()]) for h, _ in found]))
    seen = []
    for h, lean in found:
        spec = np.abs(np.fft.rfft(h * np.hanning(n), 8 * n))
        spec[:8 * 3] = 0
        i = int(spec.argmax())
        j = np.clip(i + 0.5 * (spec[i - 1] - spec[(i + 1) % len(spec)]) / (spec[i - 1] - 2 * spec[i] + spec[(i + 1) % len(spec)] - 1e-20), 1, None)
        seen.append(span * 8 / j)
    length = float(np.median(seen))
    if np.ptp(seen) > 0.02 * length or length > WAVE_LENGTH or span / length < WAVE_COUNT:
        return None
    length = round(length, 3) if abs(length - round(length, 3)) < 0.004 * length else length
    turn = np.exp(2j * np.pi * t / length)
    h, lean = found[0]
    start = (-np.angle((h * np.conj(turn)).sum()) / (2 * np.pi) * length) % length        # a crest
    fold = ((t - start) / length * 32).astype(int) % 32
    there = np.unique(fold)                                 # short waves are met at the same few places each time
    if len(there) < 16:
        return None
    one = np.interp(np.arange(32), there, [np.median(h[fold == k]) for k in there], period=32)
    rest = h - np.interp(((t - start) / length) % 1, (np.arange(33) + 0.5) / 32, np.append(one, one[0]))
    if np.median(np.abs(rest)) > 0.2 * np.ptp(one):
        return None                                         # a shape, not waves
    one = (one - one.mean()) * lean
    ring = np.interp(np.linspace(0, 1, 65), (np.arange(-1, 33) + 0.5) / 32, np.concatenate([one[-1:], one, one[:1]]))
    height = float(np.ptp(ring))
    if not 0.002 < height < WAVE_HEIGHT:
        return None
    return length, height, ring, start, up


def wave_maps(m: Materials, base: dict, w: dict) -> dict:
    """The base material with the waves in its normal map, and a little dirt in the valleys."""
    name = f"{base['name']}_Waves{w['length']}x{w['height']}{w['way']}"
    entry = {"name": name, "maps": dict(base["maps"]), "sides": base.get("sides", 2), "folder": "textures", "base": base}
    (m.out / "textures").mkdir(exist_ok=True)
    n = 512
    u = (np.arange(n) + 0.5) / n * (1 if w["way"] == "U" else -1)          # V goes up, rows go down
    at = lambda x: np.interp((x * w["count"]) % 1, np.linspace(0, 1, len(w["table"])), w["table"])
    h = at(w["sign"] * u)
    step = 1 / n
    slope = -(at(w["sign"] * (u + step)) - at(w["sign"] * (u - step))) / (2 * step * w["size"])
    dark = 1 - 0.14 * np.clip(0.5 - h / max(np.ptp(w["table"]), 1e-9), 0, 1) ** 2
    if w["way"] == "V":
        slope, dark = slope[:, None], dark[:, None]
    else:
        slope, dark = slope[None], dark[None]
    px = {}
    for slot in ("BaseColor", "Normal"):
        im = bpy.data.images.load(str(m.file(base, slot)), check_existing=False)
        im.colorspace_settings.name = "Non-Color"
        if tuple(im.size) != (n, n):
            im.scale(n, n)
        a = np.empty(n * n * 4, np.float32)
        im.pixels.foreach_get(a)
        px[slot] = a.reshape(n, n, 4)[::-1, :, :3].astype(float)
        bpy.data.images.remove(im)
    v = px["Normal"] * 2 - 1
    v /= np.maximum(np.abs(v[..., 2:]), 0.05)
    v[..., 0 if w["way"] == "U" else 1] += slope
    v /= np.linalg.norm(v, axis=-1, keepdims=True)
    for slot, a in (("BaseColor", px["BaseColor"] * dark[..., None]), ("Normal", v / 2 + 0.5)):
        f = f"T_{name}_{slot}.png"
        write_png(m.out / "textures" / f, np.rint(np.clip(a, 0, 1) * 255).astype(np.uint8))
        entry["maps"][slot] = f
    return entry


# ------------------------------------------------------------------ hidden triangles

def spread(n: int) -> list:
    """n directions over the half sphere around +z, the first ones already spread well."""
    k = np.arange(n) + 0.5
    z, turn = 1 - k / n * 0.97, k * math.pi * (1 + 5 ** 0.5)
    r = np.sqrt(1 - z * z)
    d = np.stack([r * np.cos(turn), r * np.sin(turn), z], 1)
    return d[np.argsort([int(f"{i:010b}"[::-1], 2) for i in range(n)])].tolist()


@lru_cache(None)
def cells(n: int) -> np.ndarray:
    """The middles of the n*n small triangles of a triangle, as shares of its corners."""
    out = [((i + 1 / 3) / n, (j + 1 / 3) / n) for i in range(n) for j in range(n - i)]
    out += [((i + 2 / 3) / n, (j + 2 / 3) / n) for i in range(n) for j in range(n - i - 1)]
    a = np.array(out)
    return np.column_stack([1 - a.sum(1), a])


def hidden(d: Draft, closed: np.ndarray, clear: np.ndarray) -> np.ndarray:
    """True for each triangle nobody can see. `closed`: it belongs to a solid. `clear`: see-through."""
    block = np.flatnonzero(~clear & (d.area > 1e-12))
    if not len(block):
        return np.zeros(len(d.P), bool)
    pts = d.P[block].reshape(-1, 3)
    cast = BVHTree.FromPolygons(pts.tolist(), np.arange(len(pts)).reshape(-1, 3).tolist()).ray_cast
    normal, shut, ids = d.F.tolist(), closed.tolist(), block.tolist()
    seen = [[False, False] for _ in range(len(d.P))]
    todo = [(t, 0) for t in range(len(d.P)) if d.area[t] > 1e-12] + [(t, 1) for t in np.flatnonzero(~closed & (d.area > 1e-12)).tolist()]

    def open_from(p: list, n: list, rays: list) -> bool:
        x = Vector(n).orthogonal().normalized()
        y = Vector(n).cross(x)
        for a, b, c in rays:
            r = (a * x[0] + b * y[0] + c * n[0], a * x[1] + b * y[1] + c * n[1], a * x[2] + b * y[2] + c * n[2])
            hit = cast(p, r)
            if hit[2] is None:
                return True
            t = ids[hit[2]]
            m = normal[t]
            back = r[0] * m[0] + r[1] * m[1] + r[2] * m[2] > 0
            if back and shut[t]:
                return False                                # inside a solid
            if seen[t][back]:
                return True
        return False

    longest = np.linalg.norm(d.P - np.roll(d.P, 1, axis=1), axis=-1).max(1)
    for fine, rays in ((1, spread(6)), (2, spread(16)), (0, spread(48)), (0, spread(48)), (0, spread(48))):
        rest = []
        for t, side in todo:
            if side and seen[t][0]:
                continue                                    # one side is enough
            n = fine or int(min(8, max(3, math.ceil(longest[t] / 0.15))))
            f = [-c for c in normal[t]] if side else normal[t]
            for p in (cells(n) @ d.P[t] + np.multiply(f, GAP)).tolist():
                if open_from(p, f, rays):
                    seen[t][side] = True
                    break
            else:
                rest.append((t, side))
        if fine == 0 and len(rest) == len(todo):
            break
        todo = rest

    # A net of points steps over a groove between two plates. So from a point of a face that is still hidden,
    # along the face to the walls of what covers it: a groove is on the other side of such a wall.
    steps, up = np.arange(1, 5) * NARROW / 2, [(0.0, 0.0, 1.0), *spread(16)]

    def groove(t: int, side: int) -> bool:
        p, n = d.P[t], -d.F[t] if side else d.F[t]
        e = np.roll(p, -1, 0) - p
        e /= np.linalg.norm(e, axis=1, keepdims=True)
        inward = np.cross(n, e) * (1 if np.cross(e[0], e[1]) @ n > 0 else -1)
        x = e[np.abs(e @ e.T).sum(1).argmin()]              # the side that is most across the others
        y = np.cross(n, x)
        f, down = n.tolist(), (-n).tolist()
        for q in cells(2) @ p:
            on = q + n * GAP
            hit = cast(on.tolist(), f)
            for start in [on] + ([on + n * (hit[3] + GAP / 5)] if hit[2] is not None else []):      # on the face, and in what covers it
                for way in (x, -x, y, -y):
                    slope = inward @ way
                    room = np.where(slope < -1e-9, ((q - p) * inward).sum(1) / np.where(slope < -1e-9, -slope, 1), math.inf).min()
                    at, w = 0.0, way.tolist()
                    for _ in range(40):
                        hit = cast((start + way * at).tolist(), w, room - at)
                        if hit[2] is None:
                            break
                        at += hit[3]
                        for s in steps.tolist():
                            if at + s >= room:
                                break
                            spot = start + way * (at + s)
                            if start is not on:
                                under = cast(spot.tolist(), down)
                                if under[2] is None or ids[under[2]] != t:
                                    continue
                                spot = spot - n * (under[3] - GAP)
                            if open_from(spot.tolist(), f, up):
                                return True
                        at += 5 * GAP
        return False

    for t, side in todo:
        if longest[t] > 3 * NARROW and not (side and seen[t][0]) and groove(t, side):
            seen[t][side] = True
    return ~np.array(seen).any(1)


def hidden_apart(d: Draft, closed: np.ndarray, clear: np.ndarray, group: np.ndarray) -> np.ndarray:
    """`hidden`, also with each group on its own: what another one covers can be seen once that one has moved."""
    out = hidden(d, closed, clear)
    for g in np.unique(group) if len(set(group.tolist())) > 1 else ():
        i = group == g
        out[i] &= hidden(SimpleNamespace(P=d.P[i], F=d.F[i], area=d.area[i]), closed[i], clear[i])
    return out


# ------------------------------------------------------------------ fewer triangles

class Collapse:
    """Blender's Decimate on one small mesh at a time, in a scene of its own."""

    def __init__(self):
        self.scene = bpy.data.scenes.new("collapse")
        self.ob = None

    def load(self, v: np.ndarray, f: np.ndarray) -> None:
        self.drop()
        me = bpy.data.meshes.new("collapse")
        me.from_pydata(v.tolist(), [], f.tolist())
        self.ob = bpy.data.objects.new("collapse", me)
        self.scene.collection.objects.link(self.ob)
        self.mod = self.ob.modifiers.new("d", "DECIMATE")
        self.mod.use_collapse_triangulate = True
        self.n = len(f)

    def drop(self) -> None:
        if self.ob:
            me = self.ob.data
            bpy.data.objects.remove(self.ob)
            bpy.data.meshes.remove(me)
            self.ob = None

    def close(self) -> None:
        self.drop()
        bpy.data.scenes.remove(self.scene)

    def __call__(self, count: int) -> tuple[np.ndarray, np.ndarray]:
        self.mod.ratio = min(1, (count + 0.5) / self.n)
        layer = self.scene.view_layers[0]
        layer.update()
        ev = self.ob.evaluated_get(layer.depsgraph)
        me = ev.to_mesh()
        me.calc_loop_triangles()
        v, f = np.empty(len(me.vertices) * 3), np.empty(len(me.loop_triangles) * 3, int)
        me.vertices.foreach_get("co", v)
        me.loop_triangles.foreach_get("vertices", f)
        ev.to_mesh_clear()
        return v.reshape(-1, 3), f.reshape(-1, 3)


def flat_faces(v: np.ndarray, f: np.ndarray, angle: float = 1) -> tuple[np.ndarray, np.ndarray]:
    """Faces within a degree of each other as one, cut into triangles again. Collapsing alone leaves a net
    on a flat sheet, or bends its rim before the net is gone."""
    bm = bmesh.new()
    vs = [bm.verts.new(p) for p in v.tolist()]
    for t in f.tolist():
        try:
            bm.faces.new([vs[i] for i in t])
        except ValueError:                                  # the same triangle twice
            pass
    bm.normal_update()
    bmesh.ops.dissolve_limit(bm, angle_limit=math.radians(angle), verts=bm.verts[:], edges=bm.edges[:])
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    bm.verts.index_update()
    out = np.array([x.co[:] for x in bm.verts]), np.array([[x.index for x in g.verts] for g in bm.faces], int).reshape(-1, 3)
    bm.free()
    return out


def samples(p: np.ndarray, fine: float, most: int) -> np.ndarray:
    """Points on triangles: corners, middles of edges, and a net of `fine` metres on the large ones."""
    out = [p.reshape(-1, 3), ((p + np.roll(p, 1, axis=1)) / 2).reshape(-1, 3)]
    size = np.linalg.norm(p - np.roll(p, 1, axis=1), axis=-1).max(1)
    n = np.clip(np.ceil(size / fine), 1, most).astype(int)
    for k in np.unique(n):
        out.append(np.einsum("ij,njk->nik", cells(int(k)), p[n == k]).reshape(-1, 3))
    return np.unique(np.round(np.concatenate(out), 6), axis=0)


def tree_of(p: np.ndarray, most: float = 0.4) -> BVHTree:
    """For the nearest point on triangles. The tree works in single precision and is millimetres off on
    a triangle that is metres long and a hair wide, so a long one goes in as pieces (longer ones for a
    rope of 400 m: farthest() measures again what comes out too far)."""
    done, most = [], max(most, float(np.ptp(p.reshape(-1, 3), axis=0).max()) / 200)
    while len(p):
        size = np.linalg.norm(p - np.roll(p, -1, axis=1), axis=2)
        long = size.max(1) > most
        done.append(p[~long])
        q, i = p[long], size[long].argmax(1)
        a, b, c = (q[np.arange(len(q)), (i + k) % 3] for k in range(3))
        mid = (a + b) / 2
        p = np.concatenate([np.stack([a, mid, c], 1), np.stack([mid, b, c], 1)])
    p = np.concatenate(done)
    return BVHTree.FromPolygons(p.reshape(-1, 3).tolist(), np.arange(len(p) * 3).reshape(-1, 3).tolist())


def apart(q, p: np.ndarray) -> float:
    """The distance from a point to the nearest of the triangles, in double precision."""
    e, w = np.roll(p, -1, axis=1) - p, q - p
    n = np.cross(e[:, 0], e[:, 1])
    size = np.maximum(np.linalg.norm(n, axis=1), 1e-30)
    t = np.clip(np.einsum("ijk,ijk->ij", w, e) / np.maximum(np.einsum("ijk,ijk->ij", e, e), 1e-30), 0, 1)
    rim = np.linalg.norm(w - t[..., None] * e, axis=2).min(1)
    inside = (np.einsum("ijk,ik->ij", np.cross(e, w), n) >= 0).all(1) & (size > 1e-14)
    return float(np.where(inside, np.abs(np.einsum("ij,ij->i", w[:, 0], n)) / size, rim).min())


def farthest(points: np.ndarray, p: np.ndarray, tree: BVHTree, limit: float, stop: bool = True) -> float:
    """The largest distance from the points to the triangles p; stops at the first one over the limit.
    The tree is never too near, but may still be a little too far: what it puts over the limit is measured again."""
    most, near = 0.0, tree.find_nearest
    for q in np.concatenate([points[k::17] for k in range(17)]).tolist():       # a far one shows up soon
        x = near(q)[3]
        if x is None:
            return math.inf
        if x > most:
            most = max(most, x if x <= limit else apart(q, p))
            if most > limit and stop:
                break
    return most


def fewer(collapse: Collapse, v: np.ndarray, f: np.ndarray, shut: bool, tolerance: float) -> tuple[np.ndarray, np.ndarray, float]:
    """(vertices, triangles, farthest move) of a loose piece with as few triangles as the tolerance allows."""
    if len(f) < 4:
        return v, f, 0.0
    old, lo, hi = v[f], v.min(0), v.max(0)
    ref, points = tree_of(old), samples(old, max(0.02, float((hi - lo).max()) / 40), 4)
    full = volume(old)

    def off(q: np.ndarray, most: int, limit: float) -> float:
        net = samples(q, max(0.005, float((hi - lo).max()) / 60), most)
        a = farthest(net, old, ref, limit)
        return a if a > limit else max(a, farthest(points, q, tree_of(q), limit))

    def fits(w: np.ndarray, g: np.ndarray):
        g = g[np.linalg.norm(np.cross(w[g[:, 1]] - w[g[:, 0]], w[g[:, 2]] - w[g[:, 0]]), axis=1) > 1e-10]    # slivers cover nothing
        if len(g) < 2 or len(g) >= len(f):
            return None
        a, b = w[g].reshape(-1, 3).min(0), w[g].reshape(-1, 3).max(0)
        if ((hi - lo > 1e-6) & (b - a < 0.5 * (hi - lo))).any() or shut and not 0.4 < volume(w[g]) / full < 2:
            return None
        sized = lo + (w - a) * np.where(b - a > 1e-6, (hi - lo) / np.maximum(b - a, 1e-9), 1)     # its own outer size
        for x in (sized, w) if max(np.abs(a - lo).max(), np.abs(b - hi).max()) <= tolerance / 2 else (sized,):
            if off(x[g], 6, tolerance) <= tolerance:
                return len(g), x, g
        return None

    # Two ways down, from the piece as it is and from its flat faces made one; the better one wins. Fewer
    # triangles is not always further away, so: up from very few to the first count that fits, then between
    # that one and the last that did not.
    flat = flat_faces(v, f)
    good, ways, less = [r for r in [fits(*flat)] if r], [(v, f), flat], 0.0
    if good:
        less = off(good[0][1][good[0][2]], 16, tolerance)
        if less < tolerance / 20:                           # as good as the piece, with far less to measure
            _, w, f = good[0]
            old, ways, tolerance = w[f], [(w, f)], tolerance - less
            ref, points = tree_of(old), samples(old, max(0.02, float((hi - lo).max()) / 40), 4)
        else:
            less = 0.0
    for w, g in ways:
        collapse.load(w, g)
        low, high, r = 3, max(4, len(g) // 100), None
        top = min([len(g)] + [r[0] for r in good])
        while high < top and not r:
            r = fits(*collapse(high))
            if not r:
                low, high = high, max(high + 1, int(high * 1.2))
        while r and high - low > max(1, high // 30):
            good.append(r)
            mid = (low + high) // 2
            r = fits(*collapse(mid))
            if r:
                high = mid
            else:
                low, r = mid, good[-1]
        if r:
            good.append(r)
    for n, w, g in sorted(good, key=lambda r: r[0]):
        x = off(w[g], 16, tolerance)                        # once more, on a finer net: this is what is reported
        if x <= tolerance:
            return w, g, x + less
    return (*ways[0], less)


def dress(d: Draft, piece: np.ndarray, gone: np.ndarray, v: np.ndarray, f: np.ndarray, tolerance: float):
    """Normals, UVs and materials for new triangles, from the draft's surface at the same place; and which
    of them lie wholly on hidden triangles."""
    tree, P, N, U, F = tree_of(d.P[piece], math.inf), d.P[piece], d.N[piece], d.U[piece], d.F[piece]
    some, own = gone[piece].any(), d.M2[piece]

    def source(p, n) -> int:
        _, _, i, x = tree.find_nearest(p)
        if F[i] @ n > 0.95:
            return i
        cost = lambda j, y: y + 3 * tolerance * (1 - float(F[j] @ n))
        return min(((cost(j, y), j) for _, _, j, y in [(0, 0, i, x), *tree.find_nearest_range(p, x + 2 * tolerance)]))[1]

    def weights(i: int, p) -> np.ndarray:
        a, b, c = P[i]
        e, g, h = b - a, c - a, p - a
        ee, eg, gg, he, hg = e @ e, e @ g, g @ g, h @ e, h @ g
        k = ee * gg - eg * eg
        if k < 1e-24:
            return np.array([1.0, 0, 0])
        s, t = (gg * he - eg * hg) / k, (ee * hg - eg * he) / k
        return np.array([1 - s - t, s, t])

    keep, nor, uv, mat = [], [], [], []
    for tri in f:
        q = v[tri]
        n = np.cross(q[1] - q[0], q[2] - q[0])
        n /= max(np.linalg.norm(n), 1e-20)
        mid = q.mean(0)
        i = source(mid, n)
        if some and gone[piece[i]]:
            size = np.linalg.norm(q - np.roll(q, 1, axis=0), axis=1).max()
            if all(gone[piece[source(p, n)]] for p in cells(int(min(12, max(3, math.ceil(size / 0.03))))) @ q):
                keep.append(False)
                continue
        keep.append(True)
        mat.append(own[i])
        inner = mid + (q - mid) * 0.85
        at = [source(p, n) for p in inner]
        w = [weights(j, p) for j, p in zip(at, inner)]
        cn = np.array([np.clip(x, 0, 1) @ N[j] for j, x in zip(at, w)])
        cn /= np.maximum(np.linalg.norm(cn, axis=1, keepdims=True), 1e-20)
        cn[(cn @ n) < 0.2] = n
        nor.append(cn)
        one = np.array([weights(i, p) @ U[i] for p in q])                   # the middle's own map, drawn out
        cu = np.array([x @ U[j] for j, x in zip(at, w)])
        cu = cu.mean(0) + (cu - cu.mean(0)) / 0.85
        uv.append(cu if np.abs(cu - one).max() < 0.15 else one)
    return np.array(keep, bool), np.array(nor).reshape(-1, 3, 3), np.array(uv).reshape(-1, 3, 2), np.array(mat, int)


def join(f: np.ndarray, nor: np.ndarray, uv: np.ndarray) -> None:
    """Corners that meet at a vertex and nearly agree get one normal and one UV: smooth, and fewer vertices."""
    by: dict[int, list] = {}
    for t, tri in enumerate(f.tolist()):
        for c, i in enumerate(tri):
            by.setdefault(i, []).append((t, c))
    for at in by.values():
        while at:
            t, c = at[0]
            same = [(a, b) for a, b in at if nor[a, b] @ nor[t, c] > 0.9]
            m = sum(nor[a, b] for a, b in same)
            m = m / np.linalg.norm(m)
            near = [(a, b) for a, b in same if np.abs(uv[a, b] - uv[t, c]).max() < 0.02]
            mu = sum(uv[a, b] for a, b in near) / len(near)
            for a, b in same:
                nor[a, b] = m
            for a, b in near:
                uv[a, b] = mu
            at = [x for x in at if x not in same]


# ------------------------------------------------------------------ make

def needs_main(parts: list[tuple[str, str]], moving: list[dict]) -> None:
    """The smallest size is the `main` parts and all that moves."""
    if not any(level == "main" for _, level in parts) and not group_of(parts, moving).all():
        raise ValueError(f"the model has no main part, so it would be gone from far away: "
                         f"{', '.join(f'{n} is {l}' for n, l in parts[:4])}{', ...' if len(parts) > 4 else ''}. "
                         "Make the part that carries its shape main (extras.level)")


def make(o) -> dict:
    began = time.time()
    draft, out = Path(o.source), Path(o.out)
    out.mkdir(parents=True, exist_ok=True)
    d, moving = Draft(draft), read_moving(o.moving)
    if o.whole:
        needs_main(d.parts, moving)
    size = lambda p: (p.reshape(-1, 3).min(0), p.reshape(-1, 3).max(0))
    before_box = size(d.P)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    mats = Materials(d, Path(o.materials), out)
    entries, index = [], {}
    for i, e in mats.of.items():
        index[i] = next((k for k, x in enumerate(entries) if x is e), len(entries))
        if index[i] == len(entries):
            entries.append(e)
    d.M2 = np.array([index[int(i)] for i in d.M])

    # loose pieces, per part and material
    piece_of, closed, k = np.zeros(len(d.P), int), np.zeros(len(d.P), bool), 0
    whole = d.area > 1e-12
    pieces = []
    for part in range(len(d.parts)):
        for m in range(len(entries)):
            ids = np.flatnonzero((d.K == part) & (d.M2 == m) & whole)
            if not len(ids):
                continue
            f = weld(d.P[ids].reshape(-1, 3)).reshape(-1, 3)
            flat = (f[:, 0] == f[:, 1]) | (f[:, 1] == f[:, 2]) | (f[:, 0] == f[:, 2])
            whole[ids[flat]] = False
            ids, f = ids[~flat], f[~flat]
            if not len(ids):
                continue
            lab_ = loose(f)
            order = np.argsort(lab_, kind="stable")
            for g in np.split(order, np.flatnonzero(np.diff(lab_[order])) + 1):
                piece_of[ids[g]], k = k, k + 1
                closed[ids[g]] = solid(d.P[ids[g]], f[g])
                pieces.append(ids[g])

    notes: dict[tuple, dict] = {}
    if not o.keep_waves:
        for p in pieces:
            e = entries[d.M2[p[0]]]
            if len(p) < 200 or "maps" not in e:
                continue
            w = waves(d, p, e["tile"])
            if not w:
                continue
            name = f"{e['name']}_Waves{w['length']}x{w['height']}{w['way']}"
            j = next((j for j, x in enumerate(entries) if x["name"] == name), None)
            if j is None:
                j = len(entries)
                entries.append(wave_maps(mats, e, w))
            d.M2[w["sheet"]] = j
            notes[int(d.K[p[0]]), j] = {"note": f"{w['length'] / 10:g} cm waves, {w['height']} mm high to each side, now in the normal map",
                                        "waves": [w["length"], w["height"]]}

    clear = np.array([mats.clear(e) for e in entries])[d.M2]
    gone = hidden_apart(d, closed, clear, group_of(d.parts, moving)[d.K]) | ~whole

    # each piece on its own; the same shape twice is worked out once
    collapse, done, far = Collapse(), {}, 0.0
    parts: dict[int, list] = {}
    whole, none = [], np.zeros(len(d.P), bool)              # each piece with its hidden triangles too, for sizes.py
    for p in pieces:
        if gone[p].all() and not o.whole:
            continue
        flat = d.P[p].reshape(-1, 3)
        lab_ = weld(flat)
        v = np.zeros((lab_.max() + 1, 3))
        v[lab_] = flat
        f = lab_.reshape(-1, 3)
        if "own" in entries[d.M2[p[0]]]:                    # a picture that fits its surface: not to be bent
            w, g, x = v, f, 0.0
        else:
            at = v.min(0)
            key = np.round((v - at) * 1e4).astype(int).tobytes() + f.tobytes()
            if key not in done:
                w, g, x = fewer(collapse, v, f, bool(closed[p[0]]), o.tolerance)
                done[key] = w - at, g, x
            w, g, x = done[key]
            w = w + at
        if o.whole:
            if len(g) == len(f) or len(f) <= SMALL:         # a plate is not to be simplified twice: it would lean
                whole.append((v[f], d.N[p], d.U[p], d.M2[p], d.K[p]))
            else:
                whole.append((w[g], *dress(d, p, none, w, g, o.tolerance)[1:], np.full(len(g), d.K[p[0]])))
            if gone[p].all():
                continue
        if len(g) == len(f):
            ok = ~gone[p]
            keep, nor, uv, mat = ok, d.N[p][ok].copy(), d.U[p][ok].copy(), d.M2[p][ok]
            w, g = v, f
        else:
            keep, nor, uv, mat = dress(d, p, gone, w, g, o.tolerance)
        g = g[keep]
        if not len(g):
            continue
        join(g, nor, uv)
        far = max(far, x)
        parts.setdefault(int(d.K[p[0]]), []).append((w, g, nor, uv, mat))
    collapse.close()
    if not parts:
        raise ValueError("nothing of the draft can be seen")

    root = bpy.data.objects.new(camel(o.name), None)
    bpy.context.scene.collection.objects.link(root)
    after = {}
    corners = []
    for part, got in sorted(parts.items(), key=lambda x: d.parts[x[0]]):
        name, level = d.parts[part]
        ob = build(f"SM_{root.name}_{camel(name)}{LEVELS.get(level, '')}", got, lambda j: mats.blender(entries[j]))
        ob["part"], ob["level"], ob.parent = name, level, root
        for w, g, _, _, mat in got:
            corners.append(w[g].reshape(-1, 3))
            for j, n in zip(*np.unique(mat, return_counts=True)):
                after[part, int(j)] = after.get((part, int(j)), 0) + int(n)
    lights(draft, root)
    box = size(np.concatenate(corners))
    used = {j for _, j in after}
    library = [entries[j].get("base", entries[j]) for j in used if "own" not in entries[j]]
    fresh = sorted({e["name"] for e in library if e in mats.new})
    mats.new = [e for e in mats.new if e["name"] in fresh]
    table = []
    for part, j in sorted({(int(a), int(b)) for a, b in zip(d.K, d.M2)} | set(after)):
        n = int(((d.K == part) & (d.M2 == j)).sum())
        table.append({"part": d.parts[part][0], "level": d.parts[part][1], "material": "M_" + entries[j]["name"],
                      "before": n, "after": after.get((part, j), 0), **notes.get((part, j), {})})
    total = sum(after.values())
    report = {
        "schema": 1, "name": o.name, "before": len(d.P), "after": total, "hidden": int(gone.sum()),
        "tolerance": o.tolerance, "farthest": round(far, 5),
        "size_moved": round(float(max(np.abs(np.subtract(box, before_box)).max(), 0)), 5),
        **({"target": o.target, "target_met": total <= o.target} if o.target else {}),
        "materials_before": len(mats.of), "materials": len(used),
        "materials_shared": sorted({e["name"] for e in library} - set(fresh)), "materials_new": fresh,
        "seconds": 0, "sha1": hashlib.sha1(draft.read_bytes()).hexdigest(), "blender": bpy.app.version_string.split()[0],
        "parts": sorted(table, key=lambda r: -r["before"])}
    if mats.new:
        (out / "materials" / "new.json").parent.mkdir(exist_ok=True)
        (out / "materials" / "new.json").write_text(json.dumps(mats.new), encoding="utf-8")
    write_files(out, o.name)
    if o.whole:
        np.savez(out / "whole.npz", **{k: np.concatenate(x) for k, x in zip("PNUMK", zip(*whole))},
                 names=np.array(["M_" + e["name"] for e in entries]), parts=np.array(d.parts))
    report["seconds"] = round(time.time() - began, 1)
    (out / "master.json").write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return report


def build(name: str, got: list, material) -> bpy.types.Object:
    v, f, n, base = [], [], [], 0
    for w, g, _, _, _ in got:
        used, g = np.unique(g, return_inverse=True)
        v.append(w[used])
        f.append(g.reshape(-1, 3) + base)
        base += len(used)
    v, f = np.concatenate(v), np.concatenate(f)
    nor, uv, mat = (np.concatenate([x[i] for x in got]) for i in (2, 3, 4))
    me = bpy.data.meshes.new(name)
    me.from_pydata(v.tolist(), [], f.tolist())
    slots = sorted(set(mat.tolist()), key=lambda j: material(j).name)
    for j in slots:
        me.materials.append(material(j))
    me.polygons.foreach_set("material_index", [slots.index(j) for j in mat.tolist()])
    me.polygons.foreach_set("use_smooth", np.ones(len(f), bool))
    me.uv_layers.new(name="UVMap").data.foreach_set("uv", uv.astype(np.float32).ravel())
    if len(me.polygons) != len(f):
        raise ValueError(f"{name}: a triangle was lost")
    me.normals_split_custom_set(nor.reshape(-1, 3).tolist())
    me.update()
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def lights(draft: Path, root) -> None:
    """The draft's lamps, as Blender reads them."""
    if "KHR_lights_punctual" not in json.dumps(read_glb(draft)[0].get("extensionsUsed", [])):
        return
    old = {k: set(getattr(bpy.data, k)) for k in ("objects", "meshes", "materials", "images", "cameras")}
    bpy.ops.import_scene.gltf(filepath=str(draft))
    new = [ob for ob in bpy.data.objects if ob not in old["objects"]]
    bpy.context.view_layer.update()
    for i, ob in enumerate([x for x in new if x.type == "LIGHT"], 1):
        at = ob.matrix_world.copy()
        ob.parent, ob.matrix_world, ob.name = root, at, f"L_{root.name}_{i}"
        ob.data.name = ob.name
        for c in list(ob.users_collection):
            c.objects.unlink(ob)
        bpy.context.scene.collection.objects.link(ob)
    for ob in new:
        if ob.type != "LIGHT":
            bpy.data.objects.remove(ob)
    for k in ("meshes", "materials", "images", "cameras"):
        for x in set(getattr(bpy.data, k)) - old[k]:
            getattr(bpy.data, k).remove(x)


def write_files(out: Path, name: str, blend: bool = True) -> None:
    for sc in list(bpy.data.scenes):
        if sc != bpy.context.scene:
            bpy.data.scenes.remove(sc)
    if blend:
        for c in list(bpy.data.collections):
            if not c.all_objects:
                bpy.data.collections.remove(c)
        f = out / f"{name}.blend"
        bpy.ops.wm.save_as_mainfile(filepath=str(f), compress=False, check_existing=False)
        forget_path(f)
    (out / "web").mkdir(exist_ok=True)
    common = dict(export_format="GLB", export_extras=True, export_lights=True, export_animations=False, export_apply=True)
    bpy.ops.export_scene.gltf(filepath=str(out / f"{name}_original.glb"), export_image_format="AUTO", **common)
    bpy.ops.export_scene.gltf(filepath=str(out / "web" / f"{name}_final.glb"), export_image_format="WEBP", export_image_quality=90, **common)


def forget_path(f: Path) -> None:
    """Blender writes the place a blend was saved, and its file browser's folder, into the blend. This takes them out again."""
    b = bytearray(f.read_bytes())
    home = Path.home()
    for s in sorted({str(f), f.as_posix(), str(f.parent), f.parent.as_posix(), str(home), home.as_posix()}, key=len, reverse=True):
        s = s.encode("utf-8")
        at = b.find(s)
        while at >= 0:
            b[at:at + len(s)] = bytes(len(s))
            at = b.find(s, at)
    f.write_bytes(b)


# ------------------------------------------------------------------ export: a blend a person changed

def export(o) -> dict:
    began = time.time()
    out, src = Path(o.out), Path(o.source)
    out.mkdir(parents=True, exist_ok=True)
    d = Draft(Path(o.draft))
    bpy.ops.wm.open_mainfile(filepath=str(src), load_ui=False, use_scripts=False)
    shown = [ob for ob in bpy.context.scene.objects if ob.type == "MESH" and not ob.hide_render]
    if not shown:
        raise ValueError(f"{src.name} has no mesh to export")
    lost = [ob.name for ob in shown if "part" not in ob or "level" not in ob]
    if lost:
        raise ValueError(f"{src.name}: {', '.join(lost[:3])} has no part and level (Object Properties > Custom Properties)")
    for ob in [x for x in bpy.data.objects if x.hide_render or x.type == "CAMERA"]:
        bpy.data.objects.remove(ob)
    write_files(out, o.name, blend=False)
    got, moving = Draft(out / f"{o.name}_original.glb"), read_moving(o.moving)
    if o.whole:
        needs_main(got.parts, moving)
    size = max(0.02, float(np.ptp(d.P.reshape(-1, 3), axis=0).max()) / 60)
    a = farthest(samples(got.P, size, 8), d.P, tree_of(d.P), o.tolerance, stop=False)
    names = lambda x: sorted(x.g["materials"][i]["name"] for i in np.unique(x.M) if i >= 0)
    f = Path(o.materials) / "materials.json"
    known = {"M_" + m["name"] for m in json.loads(f.read_text(encoding="utf-8"))["materials"]} if f.is_file() else set()
    box = lambda x: np.array([x.P.reshape(-1, 3).min(0), x.P.reshape(-1, 3).max(0)])
    report = {"schema": 1, "name": o.name, "byHand": True, "before": len(d.P), "after": len(got.P), "hidden": 0,
              "tolerance": o.tolerance, "farthest": round(a, 5), "size_moved": round(float(np.abs(box(got) - box(d)).max()), 5),
              "materials_before": len(np.unique(d.M)), "materials": len(names(got)),
              "materials_shared": [n[2:] for n in names(got) if n in known], "materials_new": [],
              "seconds": round(time.time() - began, 1), "sha1": hashlib.sha1(Path(o.draft).read_bytes()).hexdigest(),
              "blender": bpy.app.version_string.split()[0],
              "parts": [{"part": p, "level": l, "material": got.g["materials"][m]["name"] if m >= 0 else "", "before": 0,
                         "after": int(((got.K == k) & (got.M == m)).sum())}
                        for k, (p, l) in enumerate(got.parts) for m in np.unique(got.M[got.K == k]).tolist()]}
    (out / "master.json").write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return report


# ------------------------------------------------------------------ pictures

WIDE, HIGH = 1280, 800


def views(o, d: Draft) -> list[dict]:
    """The model from the front and from behind, its three heaviest parts, then the places the user picked.
    Places in Blender's axes, as Map Studio wants them back; the ones it sends are in the GLB's.
    `fov` is the picture's whole width, in radians."""
    fov, out, names = math.radians(40), [], set()

    def free(name: str) -> str:                             # a file name Map Studio shows
        name = base = re.sub(r"[^a-z0-9_-]+", "_", str(name).lower()) or "part"
        while name in names:
            name = f"{base}_{len(names)}"
        names.add(name)
        return name
    near4 = lambda p: [round(float(c), 4) for c in p]
    count = np.bincount(d.K, minlength=len(d.parts))
    look = [("whole", d.P, (0.781, -1, 0.364)), ("behind", d.P, (-0.781, 1, 0.27))]
    if len(d.parts) > 1:
        look += [(d.parts[k][0], d.P[d.K == k], (0.625, -1, 0.294)) for k in np.argsort(-count, kind="stable")[:3]]
    for name, p, way in look:
        p = p.reshape(-1, 3)
        mid = (p.min(0) + p.max(0)) / 2
        z = np.array(way) / np.linalg.norm(way)
        x = np.cross((0, 0, 1), z)
        x /= np.linalg.norm(x)
        q = p - mid
        across, up, near = np.abs(q @ x), np.abs(q @ np.cross(z, x)), q @ z
        far = 1.05 * float(max((across / math.tan(fov / 2) + near).max(), (up * WIDE / HIGH / math.tan(fov / 2) + near).max()))
        at = mid + z * max(far, 0.2)
        out.append({"view": free(name), "at": near4(at), "target": near4(mid), "fov": round(fov, 5)})
    for v in json.loads(Path(o.views).read_text(encoding="utf-8")) if o.views else []:
        at, to = ((p[0], -p[2], p[1]) for p in (v["position"], v["target"]))
        out.append({"view": free(v["name"]), "at": near4(at), "target": near4(to),
                    "fov": round(2 * math.atan(math.tan(math.radians(v["fov"]) / 2) * WIDE / HIGH), 5)})
    return out


def pictures(o) -> dict:
    out = Path(o.out)
    out.mkdir(parents=True, exist_ok=True)
    d = Draft(Path(o.source))
    shots, seen = views(o, d), {}
    size = float(np.linalg.norm(np.ptp(d.P.reshape(-1, 3), axis=0)))
    for side, glb in (("before", o.source), ("after", o.after)):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.import_scene.gltf(filepath=str(Path(glb).resolve()))
        for ob in [x for x in bpy.data.objects if x.type in ("CAMERA", "LIGHT")]:
            bpy.data.objects.remove(ob)
        sc = bpy.context.scene
        stage(sc)
        if side == "after":
            for m in bpy.data.materials:
                m.use_backface_culling = True               # as Unity does, whatever the file says
        cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
        sc.collection.objects.link(cam)
        sc.camera = cam
        for s in shots:
            at, to = Vector(s["at"]), Vector(s["target"])
            cam.location, cam.rotation_euler = at, (to - at).to_track_quat("-Z", "Y").to_euler()
            cam.data.angle, cam.data.clip_start, cam.data.clip_end = s["fov"], 0.01, (at - to).length + 4 * size + 10
            sc.render.filepath = str((out / f"{s['view']}_{side}.jpg").resolve())
            bpy.ops.render.render(write_still=True)
            im = bpy.data.images.load(sc.render.filepath, check_existing=False)
            a = np.empty(WIDE * HIGH * 4, np.float32)
            im.pixels.foreach_get(a)
            bpy.data.images.remove(im)
            a = a.reshape(-1, 4)[:, :3]
            if side == "before":
                seen[s["view"]] = a
            else:                                           # percent of the picture that is clearly another colour now
                s["changed"] = round(float((np.abs(a - seen[s["view"]]).max(1) > 0.3).mean()) * 100, 2)
    done = [{**{k: s[k] for k in ("view", "changed", "at", "target", "fov")},
             "before": f"review/{s['view']}_before.jpg", "after": f"review/{s['view']}_after.jpg"} for s in shots]
    return {"pictures": done}


def stage(sc) -> None:
    """Daylight: a bright sky, a sun and a weaker light from behind it."""
    w = bpy.data.worlds.new("sky")
    sc.world = w
    w.use_nodes = True
    bg = next(n for n in w.node_tree.nodes if n.type == "BACKGROUND")
    bg.inputs["Color"].default_value, bg.inputs["Strength"].default_value = (0.62, 0.72, 0.85, 1), 0.75
    for turn, power, colour in (((0.85, 0.1, 0.65), 3.2, (1, 0.96, 0.9)), ((1.05, 0, 3.6), 1.0, (0.85, 0.92, 1))):
        sun = bpy.data.lights.new("sun", "SUN")
        sun.energy, sun.color, sun.angle = power, colour, 0.05
        ob = bpy.data.objects.new("sun", sun)
        ob.rotation_euler = turn
        sc.collection.objects.link(ob)
    try:
        sc.render.engine = "BLENDER_EEVEE_NEXT"             # its name from 4.2 to 4.5
    except TypeError:
        sc.render.engine = "BLENDER_EEVEE"
    sc.eevee.taa_render_samples = 24
    sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage = WIDE, HIGH, 100
    sc.render.image_settings.file_format, sc.render.image_settings.quality = "JPEG", 90
    sc.render.use_stamp = False
    sc.render.image_settings.color_mode = "RGB"
    try:
        sc.view_settings.view_transform = "Khronos PBR Neutral"
    except TypeError:
        sc.view_settings.view_transform = "Standard"


def main() -> None:
    a = argparse.ArgumentParser(prog="master.py")
    sub = a.add_subparsers(dest="do", required=True)
    for name in ("make", "export"):
        p = sub.add_parser(name)
        p.add_argument("source")
        p.add_argument("out")
        p.add_argument("--name", required=True)
        p.add_argument("--materials", required=True, help="the library: materials.json and its maps")
        p.add_argument("--tolerance", type=float, default=0.004, help="metres")
        p.add_argument("--target", type=int, default=0, help="only reported: the tolerance decides")
        p.add_argument("--keep-waves", action="store_true")
        p.add_argument("--draft")
        p.add_argument("--whole", action="store_true", help="the model gets more sizes: leave what tools/sizes.py starts from")
        p.add_argument("--moving", help="a JSON file: the groups of parts that move, as in the order")
    p = sub.add_parser("pictures")
    p.add_argument("source")
    p.add_argument("after")
    p.add_argument("out")
    p.add_argument("--views")
    o = a.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    o.out = str(Path(o.out).resolve())
    print("RESULT", json.dumps({"make": make, "export": export, "pictures": pictures}[o.do](o), ensure_ascii=False), flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:                                  # one line the caller can show; the trace is above it
        import traceback
        traceback.print_exc()
        print(f"FAILED {e}", flush=True)
        sys.exit(1)
