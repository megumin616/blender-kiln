#!/usr/bin/env python3
"""A model's game and AR outputs, without Claude: kiln's settings, Blender headless, checked.

    python3 tools/export_outputs.py <model folder> game ar [--no-embed] [--moving FILE] [--blender PATH]

From the model's `_original.glb` (the uncompressed export of its source):
- game: game/<name>_game.fbx (tools/glb_to_fbx.py), read back: on each axis its minimum and
        its maximum must be the GLB's, and its vertices where the GLB's are; no string in it
        may hold a path of this computer;
        game/Textures/ (tools/game_textures.py): the maps for Unity and Unreal, those an
        FBX has no slot for included (roughness, metallic, occlusion);
        and game/<name>_game.json, what Unity needs to make the materials and to check the
        import (references/export-targets.md § The manifest). --no-embed leaves the textures
        out of the FBX: they are in game/Textures/. --moving: the groups of parts that move, as in an
        order (references/orders.md): their meshes are then listed on their own, and one that is not
        in the FBX fails;
- ar:   ar/<name>_ar.glb — the _original as it is (uncompressed, PNG: Scene Viewer's; its
        finishes and animations kept) — and ar/<name>_ar.usdz (tools/glb_to_usdz.py: vertex
        colours baked, WebP to PNG, Y up, the animation), passed by usdchecker --arkit.

Each file is written beside, then moved into place only once its check passed: a failed
export leaves nothing behind. The model's log gets a line per output. Prints one JSON
object: {"ok": bool, "outputs": {kind: {files, checks}}, "error": str}. Exit 1 on failure.
Studio runs it for "+ Game" and "+ AR"; print stays with Claude (print_check, parts).
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def find_blender(given: str | None) -> str | None:
    for c in (given, os.environ.get("BLENDER"), "/Applications/Blender.app/Contents/MacOS/Blender",
              str(Path.home() / "Applications/Blender.app/Contents/MacOS/Blender"), shutil.which("blender"),
              # Windows: the installer's folder is not on the PATH; the newest first.
              *sorted(glob.glob(r"C:\Program Files\Blender Foundation\Blender*\blender.exe"), reverse=True)):
        if c and Path(c).exists():
            return c
    return None


def blender_run(blender: str, script: str, *args: str) -> list[str]:
    r = subprocess.run([blender, "-b", "--factory-startup", "--python", str(HERE / script), "--", *args],
                       capture_output=True, encoding="utf-8", errors="replace", timeout=900)   # Blender's, also on Windows
    lines = [l for l in r.stdout.splitlines() if l.split(" ", 1)[0] in (
        "DIMS", "BOUNDS", "STRAY", "TRIS", "LODS", "MESHES", "MATERIALS", "FBX", "USDZ", "FAILED", "ARKIT", "ANIM", "TEX", "MAPS")]
    if r.returncode != 0 or any(l.startswith("FAILED") for l in lines):
        raise RuntimeError(next((l for l in lines if l.startswith("FAILED")), f"{script}: Blender exited {r.returncode}"))
    return lines


def glb_json(p: Path) -> dict:
    b = p.read_bytes()
    return json.loads(b[20:20 + struct.unpack("<I", b[12:16])[0]])


def misplaced(g: list[float], f: list[float], stray: float) -> str:
    """What differs between the model's bounds and the FBX's (min x y z, max x y z, Blender's
    axes), "" when nothing does. Axis by axis, both ends: sizes in any order hide a swapped
    axis, sizes alone a turned one, and bounds alone a turned model that is as wide on both
    sides — `stray`, the farthest vertex, shows that one."""
    tol = max(1e-3 * max(b - a for a, b in zip(g, g[3:])), 1e-6 * max(map(abs, g)), 1e-5)
    off = [f"{axis} {end} {f[i + k]:.4f} against {g[i + k]:.4f}" for i, axis in enumerate("XYZ")
           for k, end in ((0, "min"), (3, "max")) if not abs(f[i + k] - g[i + k]) <= tol]
    if not off and not stray <= tol:
        off = [f"same bounds, but a vertex is {stray:.4f} from its place"]
    return "; ".join(off)


def fbx_strings(b: bytes) -> list[tuple[str, str]]:
    """(field, value) of every string in a binary FBX, node by node. Numbers and image data are
    passed over: bytes there that look like a path are none."""
    if b[:21] != b"Kaydara FBX Binary  \0":
        raise RuntimeError("the FBX is not a binary one: its strings cannot be read")
    wide = struct.unpack_from("<I", b, 23)[0] >= 7500
    head, size = "<QQQB" if wide else "<IIIB", {"C": 1, "B": 1, "Z": 1, "Y": 2, "I": 4, "F": 4, "D": 8, "L": 8}
    out, ends, pos = [], [], 27
    try:
        while True:
            while ends and pos == ends[-1]:
                ends.pop()
            end, props, length, k = struct.unpack_from(head, b, pos)
            pos += struct.calcsize(head)
            if not end:   # closes a node's children, or the file's nodes
                if not ends:
                    return out
                continue
            field, pos, said = b[pos:pos + k].decode(), pos + k, []
            stop = pos + length
            for _ in range(props):
                kind, pos = chr(b[pos]), pos + 1
                if kind in "SR":
                    n = struct.unpack_from("<I", b, pos)[0]
                    if kind == "S":
                        said.append(b[pos + 4:pos + 4 + n].decode("utf-8", "replace"))
                    pos += 4 + n
                else:   # an array says its packed length, a number has its own
                    pos += 12 + struct.unpack_from("<I", b, pos + 8)[0] if kind in "fdlibc" else size[kind]
            if pos != stop:
                raise ValueError(f"{field} ends elsewhere")
            out += [(said[0] if field == "P" and said else field, s) for s in said]
            ends.append(end)
    except (struct.error, IndexError, KeyError, ValueError) as e:
        raise RuntimeError(f"the FBX's strings cannot be read: {e!r}")


# A drive, a network share, a file URL, a home or temporary folder.
LOCAL = re.compile(r"(?<![a-z])[a-z]:[\\/]|^(\\\\|//)|file://|^/(users|home|tmp)/|kiln-fbx-", re.I)


def local_paths(b: bytes, tmp: str) -> list[str]:
    """The strings of an FBX that hold a path of the computer it was made on, or `tmp`, the
    export's folder. A name may start with "/", a field for a file may not (Blender's own
    placeholder is no place)."""
    return [f"{f} '{s.split(chr(0))[0]}'" for f, s in fbx_strings(b) if LOCAL.search(s) or tmp in s
            or re.search("file|path|url", f, re.I) and s[:1] in ("/", "\\") and s != "/foobar.fbx"]


def unity_bounds(b: list[float]) -> dict:
    """Blender's (x, y, z) arrives in Unity at (-x, z, -y): a minimum becomes a maximum."""
    x0, y0, z0, x1, y1, z1 = b
    r = lambda *p: [round(v, 6) + 0.0 for v in p]   # + 0.0: no -0.0
    return {"min": r(-x1, z0, -y1), "max": r(-x0, z1, -y0)}


def sorted_out(lods: list[dict], meshes: list[dict], moving: list[dict]) -> tuple[list[dict], list[dict]]:
    """The manifest's `lods` and `moving`. lods: one entry a level, the mesh that stands still (that of the first
    group when nothing does) with the triangles of all of the level. moving: each group's own meshes, SM_<Name>__<id>
    or SM_<Name>__<id>_LOD<n>, and its bounds at level 0."""
    level = {x["mesh"]: x["level"] for x in lods}
    levels, theirs, out = sorted(set(level.values())), set(), []
    for m in moving:
        at = re.compile(rf"SM_[^_]+__{re.escape(m['id'])}(_LOD\d+)?")
        mine = sorted((x for x in meshes if at.fullmatch(x["mesh"])), key=lambda x: level.get(x["mesh"], 0))
        if [level.get(x["mesh"], 0) for x in mine] != (levels or [0]):
            raise RuntimeError(f"the FBX does not hold the group {m['id']} once at each level: {', '.join(x['mesh'] for x in mine) or 'none of it'}")
        theirs |= {x["mesh"] for x in mine}
        out.append({"id": m["id"], "parts": m["parts"], "bounds": unity_bounds(mine[0]["bounds"]),
                    "meshes": [{"level": level.get(x["mesh"], 0), "mesh": x["mesh"], "triangles": x["triangles"]} for x in mine]})
    if moving:
        per = {n: [x for x in lods if x["level"] == n] for n in levels}
        lods = [{"level": n, "mesh": next((x["mesh"] for x in per[n] if x["mesh"] not in theirs), out[0]["meshes"][k]["mesh"]),
                 "triangles": sum(x["triangles"] for x in per[n])} for k, n in enumerate(levels)]
    return lods, out


def manifest(name: str, fbx: str, g: dict, bounds: list[float], tris: int, mats: list[dict], maps: dict, lods: list[dict] = (),
             moving: list[dict] = ()) -> dict:
    """game/<name>_game.json: `mats` are the FBX's materials ({"index" in the GLB, "name"}),
    `maps` their Unity texture files by that index, `lods` its meshes <name>_LOD<n>, if it has some, and
    `moving` those of the groups that move (both as `sorted_out` gives them)."""
    out = []
    for m in sorted((m for m in mats if m["index"] is not None), key=lambda m: (m["index"], m["name"])):
        src = g["materials"][m["index"]]
        pbr = src.get("pbrMetallicRoughness", {})
        glow = src.get("extensions", {}).get("KHR_materials_emissive_strength", {}).get("emissiveStrength", 1.0)
        out.append({
            "name": m["name"],
            "baseColor": [float(c) for c in pbr.get("baseColorFactor", (1, 1, 1, 1))],
            "metallic": float(pbr.get("metallicFactor", 1)),
            "roughness": float(pbr.get("roughnessFactor", 1)),
            "emissive": [float(c * glow) for c in src.get("emissiveFactor", (0, 0, 0))],
            "normalScale": float(src.get("normalTexture", {}).get("scale", 1)),
            "alphaMode": src.get("alphaMode", "OPAQUE"),
            "alphaCutoff": float(src.get("alphaCutoff", 0.5)),
            "doubleSided": src.get("doubleSided", False),
            "textures": {slot: f"Textures/{f}" for slot, f in maps.get(str(m["index"]), {}).items()},
        })
    return {"schema": 1, "name": name, "fbx": fbx, "bounds": unity_bounds(bounds), "triangles": tris,
            # A rig without a clip too: version 1 of the manifest promises neither.
            "animated": bool(g.get("animations") or g.get("skins")),
            "vertexColors": any("COLOR_0" in p["attributes"] for m in g.get("meshes", []) for p in m["primitives"]),
            **({"lods": lods} if lods else {}),
            **({"moving": moving} if moving else {}),
            "materials": out}


def not_carried(g: dict, mats: list[dict]) -> list[str]:
    """What the model's materials use and the manifest has no field for."""
    out = []
    for m in mats:
        src = g["materials"][m["index"]] if m["index"] is not None else {}
        pbr = src.get("pbrMetallicRoughness", {})
        refs = [t for t in (pbr.get("baseColorTexture"), pbr.get("metallicRoughnessTexture"), src.get("normalTexture"),
                            src.get("occlusionTexture"), src.get("emissiveTexture")) if t]
        moved = [t.get("extensions", {}).get("KHR_texture_transform", {}) for t in refs]
        if any(t.get("scale", [1, 1]) != [1, 1] or t.get("offset", [0, 0]) != [0, 0] or t.get("rotation") for t in moved):
            out.append(f"the texture tiling of {m['name']}")
        if any(x.get("texCoord", t.get("texCoord", 0)) for t, x in zip(refs, moved)):
            out.append(f"the second UV map of {m['name']}")
    return out


def game(blender: str, d: Path, name: str, src: Path, tmp: Path, embed: bool = True, moving: list[dict] = ()) -> dict:
    out = tmp / f"{name}_game.fbx"
    lines = blender_run(blender, "glb_to_fbx.py", str(src), str(out), *([] if embed else ["--no-embed"]))
    if not any(l.startswith("FBX ") for l in lines):   # Blender exits 0 on a script that raises
        raise RuntimeError("glb_to_fbx.py stopped before the FBX was read back")
    said = {k: json.loads(v) if k in ("MATERIALS", "MESHES", "LODS") else [float(x) for x in v.split()]
            for k, v in ((l.replace("BOUNDS ", "BOUNDS-").split(" ", 1)) for l in lines if not l.startswith(("DIMS", "FBX")))}
    g, f = said["BOUNDS-glb"], said["BOUNDS-fbx"]
    wrong = misplaced(g, f, said["STRAY"][0])
    if wrong:
        raise RuntimeError(f"the FBX read back is not the model as it stands (m, Blender's axes): {wrong}")
    local = local_paths(out.read_bytes(), tmp.name)
    if local:
        raise RuntimeError(f"the FBX holds {len(local)} path(s) of this computer: {', '.join(local[:3])}")
    lines = blender_run(blender, "game_textures.py", str(src), str(tmp / "Textures"), name)
    files = [l[4:] for l in lines if l.startswith("TEX ")]
    said_maps = next((l for l in lines if l.startswith("MAPS ")), None)
    if said_maps is None:
        raise RuntimeError("game_textures.py stopped before its last line")
    maps = json.loads(said_maps[5:])
    doc = glb_json(src)
    lods, groups = sorted_out(said.get("LODS", []), said.get("MESHES", []), moving)
    about = tmp / f"{name}_game.json"
    about.write_text(json.dumps(manifest(name, out.name, doc, g, int(said["TRIS"][0]), said["MATERIALS"], maps, lods, groups),
                                indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (d / "game").mkdir(exist_ok=True)
    final = d / "game" / out.name
    shutil.move(out, final)
    if files:
        (d / "game" / "Textures").mkdir(exist_ok=True)
        for m in files:
            shutil.move(tmp / "Textures" / m, d / "game" / "Textures" / m)
    shutil.move(about, d / "game" / about.name)   # last: it names the others
    left = not_carried(doc, said["MATERIALS"])
    return {"files": [str(final), str(d / "game" / about.name)], "textures": len(files),
            "checks": f"read back {' × '.join(f'{b - a:.3f}' for a, b in zip(f, f[3:]))} m, each axis where the GLB has it; "
                      + (f"{len(files)} texture files in game/Textures/" if files else "no texture to write")
                      + (", none in the FBX" if files and not embed else "")
                      + (f"; NOT in the manifest, to set by hand in Unity: {', '.join(left)}" if left else "")}


def ar(blender: str, d: Path, name: str, src: Path, tmp: Path) -> dict:
    usdz = tmp / f"{name}_ar.usdz"
    lines = blender_run(blender, "glb_to_usdz.py", str(src), str(usdz))
    baked = next((l for l in lines if l.startswith("USDZ")), "")
    check = blender_run(blender, "check_usdz.py", str(usdz))
    fails = [l[len("ARKIT FAIL "):] for l in check if l.startswith("ARKIT FAIL")]
    if fails:
        raise RuntimeError("the USDZ fails the ARKit check: " + "; ".join(fails[:3]))
    anim = next((l for l in check if l.startswith("ANIM")), None)
    (d / "ar").mkdir(exist_ok=True)
    glb = d / "ar" / f"{name}_ar.glb"
    shutil.copy2(src, glb)
    final = d / "ar" / usdz.name
    shutil.move(usdz, final)
    note = "usdchecker --arkit clean" + (f", animated (frames {anim.split()[1]}–{anim.split()[2]})" if anim else "")
    if "baked on 0" not in baked and "baked on" in baked:
        note += ", vertex colours baked"
    return {"files": [str(glb), str(final)], "checks": note}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("folder")
    ap.add_argument("kinds", nargs="+", choices=["game", "ar"])
    ap.add_argument("--no-embed", action="store_true", help="game: leave the textures out of the FBX (they are in game/Textures/)")
    ap.add_argument("--moving", help="game: a JSON file, the groups of parts that move: each has meshes of its own")
    ap.add_argument("--blender")
    a = ap.parse_args()
    d = Path(a.folder).resolve()
    name = d.name
    src = d / f"{name}_original.glb"
    out = {"ok": False, "outputs": {}, "error": ""}
    blender = find_blender(a.blender)
    try:
        if not src.is_file():
            raise RuntimeError(f"no {src.name}: export the model's source first")
        if not blender:
            raise RuntimeError("Blender not found (install it, or set $BLENDER)")
        moving = json.loads(Path(a.moving).read_text(encoding="utf-8")) if a.moving else []
        with tempfile.TemporaryDirectory(dir=d, prefix=".export-") as t:
            for k in a.kinds:
                out["outputs"][k] = (game(blender, d, name, src, Path(t), not a.no_embed, moving) if k == "game"
                                     else ar(blender, d, name, src, Path(t)))
        log = d / f"{name}_log.md"
        lines = [f"\n## Outputs (Studio, {time.strftime('%Y-%m-%d')})"]
        for k, r in out["outputs"].items():
            files = ", ".join(str(Path(f).relative_to(d)) for f in r["files"])
            lines.append(f"- {files}: kiln's settings, tools/export_outputs.py from {src.name} — {r['checks']}")
        with log.open("a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        out["ok"] = True
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
        out["error"] = str(e)
    print(json.dumps(out))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
