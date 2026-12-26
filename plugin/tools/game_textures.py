"""The texture files a game engine needs beside the FBX, from a model's GLB. In Blender, headless.

    blender -b --factory-startup --python tools/game_textures.py -- in.glb <out folder> <model name>

An FBX carries the base colour, the normal map and the glow at best: roughness, metallic and
occlusion have no slot in it. Per set of maps the model's materials use:

- `_BaseColor`, `_Emissive`: the GLB's own image, as it is (a WebP becomes a PNG: Unity has no WebP);
- `_MetallicSmoothness_Unity`: R metallic, G occlusion, A smoothness (1 - roughness). One file for
  URP and Standard's Metallic Map (they read R and A) and Occlusion Map (G), and HDRP's Mask Map;
- `_Normal_Unity`: glTF's normal map (Y+), as it is; `_Normal_Unreal`: its green flipped (Y-);
- `_ORM`: R occlusion, G roughness, B metallic, for Unreal.

glTF's metallic and roughness factors and occlusion strength are baked into the packed maps. A
kiln name (`T_Chair_Wood_ORM`) is kept, `T_<Model>_<Material>` made otherwise; maps shared by
materials are written once. Prints `TEX <file>` for each, then `MAPS {"<material's index in the
GLB>": {"baseColor": <file>, ...}}`, Unity's maps by the manifest's names (references/
export-targets.md § The manifest), or `FAILED <reason>` (exit 1).
"""
import json
import re
import struct
import sys
import zlib
from pathlib import Path

import bpy
import numpy as np

SUFFIX = re.compile(r"_(BaseColor|Diffuse|D|Normal|N|ORM|Roughness|R|Metallic|M|AO|Emissive|E)$", re.I)


def read_glb(path: Path) -> tuple[dict, bytes]:
    b = path.read_bytes()
    if b[:4] != b"glTF":
        raise ValueError(f"{path.name} is not a GLB")
    n = struct.unpack("<I", b[12:16])[0]
    return json.loads(b[20:20 + n]), b[28 + n:]


def write_png(path: Path, px: np.ndarray) -> None:
    """8-bit RGB or RGBA, rows from the top: written here so that no alpha is multiplied in."""
    h, w, c = px.shape
    up = px.copy()
    up[1:] -= px[:-1]   # filter 2 (Up), modulo 256
    raw = np.concatenate([np.full((h, 1), 2, np.uint8), up.reshape(h, w * c)], axis=1).tobytes()
    chunk = lambda k, d: struct.pack(">I", len(d)) + k + d + struct.pack(">I", zlib.crc32(k + d))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, {3: 2, 4: 6}[c], 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


class Images:
    """The GLB's images: their bytes, and their pixels when a map has to be made from them."""

    def __init__(self, g: dict, binary: bytes, out: Path):
        self.g, self.bin, self.out, self.px = g, binary, out, {}

    def source(self, ref: dict | None) -> int | None:
        if not ref:
            return None
        tex = self.g["textures"][ref["index"]]
        return tex.get("extensions", {}).get("EXT_texture_webp", {}).get("source", tex.get("source"))

    def name(self, i: int) -> str:
        # Blender joins the names of images it packed together: T_Chair_R-T_Chair_M.
        return re.sub(r"\.\w{3,4}$", "", self.g["images"][i].get("name", "")).split("-T_")[0]

    def data(self, i: int) -> tuple[bytes, str]:
        im = self.g["images"][i]
        v = self.g["bufferViews"][im["bufferView"]]
        o = v.get("byteOffset", 0)
        return self.bin[o:o + v["byteLength"]], {"image/jpeg": ".jpg", "image/webp": ".webp"}.get(im.get("mimeType"), ".png")

    def pixels(self, i: int, size: tuple[int, int] | None = None) -> np.ndarray:
        """uint8 RGBA, rows from the top."""
        if (i, size) not in self.px:
            b, ext = self.data(i)
            tmp = self.out / f".decode{ext}"
            tmp.write_bytes(b)
            try:
                im = bpy.data.images.load(str(tmp), check_existing=False)
                im.colorspace_settings.name = "Non-Color"
                im.alpha_mode = "CHANNEL_PACKED"
                if size and tuple(im.size) != size:
                    im.scale(*size)
                w, h = im.size
                if not w or not h:
                    raise ValueError(f"image {self.name(i) or i} cannot be read")
                a = np.empty(w * h * 4, np.float32)
                im.pixels.foreach_get(a)
                bpy.data.images.remove(im)
            finally:
                tmp.unlink()
            self.px[i, size] = np.rint(np.clip(a, 0, 1) * 255).astype(np.uint8).reshape(h, w, 4)[::-1]
        return self.px[i, size]


def words(s: str) -> str:
    """wooden-chair -> WoodenChair; M_Metal_Rusted -> Metal_Rusted; anything a file name can hold."""
    s = re.sub(r"[^\w-]+", "-", re.sub(r"^M_", "", s))
    return "".join(p[:1].upper() + p[1:] for p in s.split("-") if p)


def main() -> None:
    src, out, model = sys.argv[sys.argv.index("--") + 1:][:3]
    out = Path(out).resolve()   # Blender reads a relative path from elsewhere
    out.mkdir(parents=True, exist_ok=True)
    g, binary = read_glb(Path(src))
    ims = Images(g, binary, out)
    # The materials the meshes show: a finish not shown is not in the FBX either.
    used = sorted({p["material"] for m in g.get("meshes", []) for p in m["primitives"] if "material" in p})
    done: dict[tuple, str] = {}     # what a file is made of -> its name
    taken: set[str] = set()

    def write(key: tuple, name: str, mat: str, ext: str, make) -> str:
        if key in done:
            return done[key]
        if name.lower() in taken:   # other maps under the same name: the material tells them apart
            stem, suffix = re.match(r"(.*?)((?:_(?:BaseColor|Emissive|ORM|Normal|MetallicSmoothness))(?:_Unity|_Unreal)?|)$", name).groups()
            name = f"{stem}_{mat}{suffix}"
            k = 2
            while name.lower() in taken:
                name, k = f"{stem}_{mat}{k}{suffix}", k + 1
        taken.add(name.lower())
        done[key] = f"{name}{ext}"
        make(out / done[key])
        print(f"TEX {done[key]}", flush=True)
        return done[key]

    def copy(i: int, name: str, mat: str) -> str:
        b, ext = ims.data(i)
        if ext == ".webp":
            px = ims.pixels(i)
            px = px if px[..., 3].min() < 255 else px[..., :3]
            return write(("as is", i), name, mat, ".png", lambda p: write_png(p, px))
        return write(("as is", i), name, mat, ext, lambda p: p.write_bytes(b))

    maps: dict[int, dict[str, str]] = {}
    for mi in used:
        m = g["materials"][mi]
        slots = maps[mi] = {}
        mat = words(m.get("name") or f"Material{mi}")
        pbr = m.get("pbrMetallicRoughness", {})
        base, mr, normal, ao, glow = (ims.source(x) for x in (
            pbr.get("baseColorTexture"), pbr.get("metallicRoughnessTexture"), m.get("normalTexture"),
            m.get("occlusionTexture"), m.get("emissiveTexture")))
        kiln = next((n for n in (ims.name(i) for i in (mr, ao, base, normal, glow) if i is not None)
                     if n.startswith("T_") and SUFFIX.search(n)), None)
        stem = SUFFIX.sub("", kiln) if kiln else f"T_{words(model)}_{mat}"
        own = lambda i, suffix: ims.name(i) if ims.name(i).startswith("T_") and re.search(rf"_{suffix}$", ims.name(i), re.I) else f"{stem}_{suffix}"
        if glow is not None:   # before the base colour: a lamp often uses one image for both
            slots["emissive"] = copy(glow, own(glow, "Emissive"), mat)
        if base is not None:
            slots["baseColor"] = copy(base, own(base, "BaseColor"), mat)
        if normal is not None:
            n = own(normal, "Normal")
            b, ext = ims.data(normal)
            px = lambda: ims.pixels(normal)[..., :3]

            def flipped(p: Path) -> None:
                f = px().copy()
                f[..., 1] = 255 - f[..., 1]
                write_png(p, f)
            slots["normal"] = write(("normal+", normal), f"{n}_Unity", mat, ".png" if ext == ".webp" else ext,
                                    (lambda p: write_png(p, px())) if ext == ".webp" else (lambda p: p.write_bytes(b)))
            write(("normal-", normal), f"{n}_Unreal", mat, ".png", flipped)
        if mr is not None or ao is not None:
            fm, fr = pbr.get("metallicFactor", 1.0), pbr.get("roughnessFactor", 1.0)
            fo = (m.get("occlusionTexture") or {}).get("strength", 1.0)
            key = (mr, ao, fm, fr, fo)

            def packed() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
                a = ims.pixels(mr if mr is not None else ao)
                size = (a.shape[1], a.shape[0])
                rnd = lambda x: np.rint(np.clip(x, 0, 255)).astype(np.uint8)
                full = np.full(a.shape[:2], 255, np.uint8)
                rough = a[..., 1] if mr is not None else full
                metal = a[..., 2] if mr is not None else full
                occ = full if ao is None else (a if ao == mr else ims.pixels(ao, size))[..., 0]
                return rnd(255 + fo * (occ.astype(np.float32) - 255)), rnd(rough * float(fr)), rnd(metal * float(fm))

            def unity(p: Path) -> None:
                o, r, me = packed()
                write_png(p, np.stack([me, o, np.zeros_like(me), 255 - r], axis=-1))

            slots["metallicSmoothness"] = write(("unity", *key), f"{stem}_MetallicSmoothness_Unity", mat, ".png", unity)
            if ao is not None:   # the same file: URP reads its green
                slots["occlusion"] = slots["metallicSmoothness"]
            write(("orm", *key), f"{stem}_ORM", mat, ".png", lambda p: write_png(p, np.stack(packed(), axis=-1)))
    print("MAPS", json.dumps(maps), flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"FAILED {e!r}", flush=True)
        sys.exit(1)
