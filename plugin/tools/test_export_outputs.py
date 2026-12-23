#!/usr/bin/env python3
"""Seed what export_outputs.py's game output claims, and check it does.

    python3 tools/test_export_outputs.py      # with Blender ($BLENDER, or where the tool finds it)

The GLBs are written here, byte by byte, so what the manifest must say is known. Cases:

- each axis is compared at both ends: a swapped, turned or mirrored model is named, sizes in
  any order (the check before) let every one of them pass; the model itself passes;
- a real export passes, its manifest is the expected one (bounds in Unity's axes, materials by
  their name in the FBX, factors, emissive strength, maps), embedded or not, and only the
  embedded FBX holds the images;
- an FBX really written with its axes swapped, turned half round, upside down or mirrored
  fails the export (exit 1) and leaves nothing behind, a slab with a knob, whose bounds are the
  same turned half round, included;
- a Blender script that raises, on which Blender exits 0, fails the export;
- a model without textures or materials, and one named in Thai, pass.

Without Blender the first group runs and the others are skipped, said so.
"""
from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import export_outputs as eo

HERE = Path(__file__).resolve().parent
fails = count = 0


def check(ok: bool, what: str, seen: object = "") -> None:
    global fails, count
    count += 1
    fails += not ok
    print(f"  {'ok  ' if ok else 'FAIL'} {what}" + ("" if ok else f" — {seen}"), flush=True)


def png(*rgb: int) -> bytes:
    """4 x 4, one colour (and alpha, with four values)."""
    raw = (b"\0" + bytes(rgb) * 4) * 4
    chunk = lambda k, d: struct.pack(">I", len(d)) + k + d + struct.pack(">I", zlib.crc32(k + d))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, {3: 2, 4: 6}[len(rgb)], 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def write_glb(path: Path, boxes: list[tuple], materials: list[dict] = (), images: list[tuple[str, bytes]] = (), colour: bool = False) -> None:
    """boxes: (min, max, material index or None), in glTF's axes (Y up, front +Z)."""
    blob, views, acc, prims = b"", [], [], []

    def add(data: bytes, **a) -> int:
        nonlocal blob
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(data)})
        blob += data + b"\0" * (-len(data) % 4)
        if a:
            acc.append({"bufferView": len(views) - 1, **a})
        return len(acc) - 1 if a else len(views) - 1
    for lo, hi, m in boxes:
        p, uv = [], []
        for ax in range(3):
            b, c = (ax + 1) % 3, (ax + 2) % 3
            for end in (0, 1):
                quad = [(0, 0), (1, 0), (1, 1), (0, 1)]
                for s, t in quad if end else quad[::-1]:
                    v = [0.0] * 3
                    v[ax], v[b], v[c] = (lo, hi)[end][ax], (lo, hi)[s][b], (lo, hi)[t][c]
                    p.append(v)
                    uv.append((s, t))
        idx = [f * 4 + k for f in range(6) for k in (0, 1, 2, 0, 2, 3)]
        attrs = {"POSITION": add(b"".join(struct.pack("<3f", *v) for v in p), componentType=5126, count=24, type="VEC3", min=list(lo), max=list(hi)),
                 "TEXCOORD_0": add(b"".join(struct.pack("<2f", *v) for v in uv), componentType=5126, count=24, type="VEC2")}
        if colour:
            attrs["COLOR_0"] = add(struct.pack("<4f", 1, .5, 0, 1) * 24, componentType=5126, count=24, type="VEC4")
        prims.append({"attributes": attrs, "indices": add(struct.pack("<36H", *idx), componentType=5123, count=36, type="SCALAR"),
                      **({} if m is None else {"material": m})})
    ims = [{"name": n, "mimeType": "image/png", "bufferView": add(b)} for n, b in images]
    g = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0, "name": "SM_Part"}],
         "meshes": [{"primitives": prims}], "accessors": acc, "bufferViews": views, "buffers": [{"byteLength": len(blob)}],
         **({"materials": materials, "extensionsUsed": ["KHR_materials_emissive_strength", "KHR_texture_transform"]} if materials else {}),
         **({"images": ims, "textures": [{"source": i} for i in range(len(ims))]} if ims else {})}
    j = json.dumps(g).encode()
    j += b" " * (-len(j) % 4)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"glTF" + struct.pack("<II", 2, 28 + len(j) + len(blob)) + struct.pack("<I", len(j)) + b"JSON" + j
                     + struct.pack("<I", len(blob)) + b"BIN\0" + blob)


# ── the comparison and the manifest, without Blender ─────────────────────────
print("the comparison")
G = [-0.4, -0.26, 0.0, 0.4, 0.25, 0.5]     # Blender's axes: min x y z, max x y z
FAULTS = {   # rows of the matrix the model is multiplied by, in Blender's axes
    "X and Y swapped (a quarter turn)": [[0, -1, 0], [1, 0, 0], [0, 0, 1]],
    "Y and Z swapped (lying on its back)": [[1, 0, 0], [0, 0, -1], [0, 1, 0]],
    "turned half round": [[-1, 0, 0], [0, -1, 0], [0, 0, 1]],
    "upside down": [[1, 0, 0], [0, -1, 0], [0, 0, -1]],
    "mirrored front to back": [[1, 0, 0], [0, -1, 0], [0, 0, 1]],
}


def moved(b: list[float], m: list[list[int]]) -> list[float]:
    ends = [sorted((r[k] * b[k], r[k] * b[k + 3])) for r in m for k in range(3) if r[k]]   # one axis a row
    return [e[0] for e in ends] + [e[1] for e in ends]


def old_check_passes(g: list[float], f: list[float]) -> bool:
    size = lambda b: sorted(b[i + 3] - b[i] for i in range(3))
    return all(abs(a - b) <= max(0.02 * max(size(g)), 1e-3) for a, b in zip(size(g), size(f)))


check(eo.misplaced(G, list(G), 0.0) == "", "the same bounds pass", eo.misplaced(G, list(G), 0.0))
check(eo.misplaced(G, [v + 1e-5 for v in G], 1e-5) == "", "a rounding of 0.01 mm passes")
for what, m in FAULTS.items():
    f = moved(G, m)
    check(old_check_passes(G, f) and eo.misplaced(G, f, 1.0) != "", f"{what}: refused (sizes in any order let it pass)", f)
check(eo.misplaced(G, [*G[:5], 0.51], 0.0) == "Z max 0.5100 against 0.5000", "it names the axis, the end and both values", eo.misplaced(G, [*G[:5], 0.51], 0.0))
check("vertex" in eo.misplaced(G, list(G), 0.3), "the same bounds with a vertex 0.3 m away: refused")
check(eo.misplaced(G, [float("nan")] * 6, 0.0) != "", "bounds that are not numbers: refused")

print("the manifest")
check(eo.unity_bounds(G) == {"min": [-0.4, 0.0, -0.25], "max": [0.4, 0.5, 0.26]}, "Blender (x, y, z) is Unity (-x, z, -y)", eo.unity_bounds(G))
flags = lambda **g: (lambda m: (m["animated"], m["vertexColors"]))(eo.manifest("a", "a.fbx", g, G, 1, [], {}))
check((flags(), flags(animations=[{}]), flags(skins=[{}])) == ((False, False), (True, False), (True, False)), "animated: a clip or a rig")
tiled = {"materials": [{"normalTexture": {"index": 0, "extensions": {"KHR_texture_transform": {"scale": [4, 4]}}}}, {"occlusionTexture": {"index": 0, "texCoord": 1}},
                       {"normalTexture": {"index": 0, "extensions": {"KHR_texture_transform": {"scale": [1, 1]}}}}]}
said = eo.not_carried(tiled, [{"index": i, "name": f"M_{i}"} for i in range(3)])
check(said == ["the texture tiling of M_0", "the second UV map of M_1"], "tiling and a second UV map are said, not dropped in silence", said)

# ── whole exports ────────────────────────────────────────────────────────────
blender = eo.find_blender(os.environ.get("BLENDER"))
if not blender:
    print("\nBlender not found: the exports are SKIPPED")
    print(f"\n{count - fails}/{count}")
    sys.exit(1 if fails else 0)

PICS = [("T_Part_Case_BaseColor", png(200, 120, 40)), ("T_Part_Case_Normal", png(128, 200, 255)), ("T_Part_Case_ORM", png(40, 100, 200)),
        ("T_Part_Case_Emissive", png(10, 250, 240)), ("T_Part_Mesh_BaseColor", png(90, 90, 90, 100))]
MATS = [{"name": "M_Unused"},
        {"name": "M_Case", "pbrMetallicRoughness": {"baseColorFactor": [1, 0.5, 0.25, 1], "baseColorTexture": {"index": 0}, "metallicFactor": 0.5,
                                                    "roughnessFactor": 0.5, "metallicRoughnessTexture": {"index": 2}},
         "normalTexture": {"index": 1, "scale": 0.5}, "occlusionTexture": {"index": 2}, "emissiveTexture": {"index": 3},
         "emissiveFactor": [1, 0.5, 0], "extensions": {"KHR_materials_emissive_strength": {"emissiveStrength": 4}}},
        # "Material" is taken in Blender's start scene: the FBX calls it Material.001.
        {"name": "Material", "pbrMetallicRoughness": {"baseColorTexture": {"index": 4}}, "alphaMode": "MASK", "alphaCutoff": 0.25, "doubleSided": True}]
# glTF's axes: a case, a mast on one side, a foot in front: no two ends alike.
PART = [((-0.4, 0, -0.25), (0.4, 0.5, 0.26), 1), ((0.2, 0.5, -0.1), (0.3, 0.9, 0.0), 2), ((-0.1, 0, 0.26), (0.1, 0.1, 0.6), 1)]
KNOB = [((-0.5, 0, -0.5), (0.5, 0.2, 0.5), 0), ((0.1, 0.2, 0.1), (0.4, 0.4, 0.3), 0)]
EXPECTED = {
    "schema": 1, "name": "part", "fbx": "part_game.fbx", "bounds": {"min": [-0.4, 0.0, -0.25], "max": [0.4, 0.9, 0.6]},
    "triangles": 36, "animated": False, "vertexColors": False,
    "materials": [
        {"name": "M_Case", "baseColor": [1.0, 0.5, 0.25, 1.0], "metallic": 0.5, "roughness": 0.5, "emissive": [4.0, 2.0, 0.0], "normalScale": 0.5,
         "alphaMode": "OPAQUE", "alphaCutoff": 0.5, "doubleSided": False,
         "textures": {"baseColor": "Textures/T_Part_Case_BaseColor.png", "normal": "Textures/T_Part_Case_Normal_Unity.png",
                      "metallicSmoothness": "Textures/T_Part_Case_MetallicSmoothness_Unity.png",
                      "occlusion": "Textures/T_Part_Case_MetallicSmoothness_Unity.png", "emissive": "Textures/T_Part_Case_Emissive.png"}},
        {"name": "Material.001", "baseColor": [1.0] * 4, "metallic": 1.0, "roughness": 1.0, "emissive": [0.0] * 3, "normalScale": 1.0,
         "alphaMode": "MASK", "alphaCutoff": 0.25, "doubleSided": True, "textures": {"baseColor": "Textures/T_Part_Mesh_BaseColor.png"}}]}
# The real tool, its model multiplied by a matrix between the measure and the export.
SPOIL = '''
_export = export
def export(out, embed):
    from mathutils import Matrix
    for o in bpy.data.objects:
        if o.parent is None:
            o.matrix_world = Matrix(%s).to_4x4() @ o.matrix_world
    bpy.context.view_layer.update()
    _export(out, embed)
'''


def spoiled(at: Path, matrix: list) -> Path:
    at.mkdir()
    for f in ("export_outputs.py", "game_textures.py", "glb_to_fbx.py"):
        shutil.copy(HERE / f, at / f)
    s = (at / "glb_to_fbx.py").read_text(encoding="utf-8")
    assert s.count("\ntry:\n    main()") == 1, "glb_to_fbx.py ends otherwise: this test changes nothing"
    (at / "glb_to_fbx.py").write_text(s.replace("\ntry:\n    main()", SPOIL % matrix + "\ntry:\n    main()"), encoding="utf-8")
    return at


def run(folder: Path, *flags: str, tools: Path = HERE) -> tuple[int, dict]:
    r = subprocess.run([sys.executable, str(tools / "export_outputs.py"), str(folder), "game", "--blender", blender, *flags],
                       capture_output=True, encoding="utf-8", errors="replace", timeout=600)
    line = r.stdout.strip().splitlines()[-1:] or ["{}"]
    return r.returncode, json.loads(line[0]) if line[0].startswith("{") else {"error": r.stderr[-400:]}


with tempfile.TemporaryDirectory() as t, ThreadPoolExecutor(4) as pool:   # an export is two Blenders, one after the other
    root = Path(t)
    folder = lambda k, n: root / k / n
    write_glb(folder("in", "part") / "part_original.glb", PART, MATS, PICS)
    write_glb(folder("apart", "part") / "part_original.glb", PART, MATS, PICS)
    write_glb(folder("in", "bare") / "bare_original.glb", [(*b[:2], None) for b in PART])
    write_glb(folder("in", "กล่องไม้") / "กล่องไม้_original.glb", PART[:1], [{}, {"name": "M_ไม้"}], colour=True)
    write_glb(folder("in", "knob") / "knob_original.glb", KNOB, [{"name": "M_Knob"}])
    jobs = {"in": pool.submit(run, folder("in", "part")), "apart": pool.submit(run, folder("apart", "part"), "--no-embed"),
            "bare": pool.submit(run, folder("in", "bare")), "thai": pool.submit(run, folder("in", "กล่องไม้")), "knob": pool.submit(run, folder("in", "knob"))}
    bad = {}
    for i, (what, m) in enumerate(FAULTS.items()):
        write_glb(root / f"bad{i}" / "part" / "part_original.glb", PART, MATS, PICS)
        bad[what] = (root / f"bad{i}" / "part", pool.submit(run, root / f"bad{i}" / "part", tools=spoiled(root / f"tools{i}", m)))
    half = "a slab with a knob, same bounds, turned half round"
    write_glb(root / "badk" / "knob" / "knob_original.glb", KNOB, [{"name": "M_Knob"}])
    bad[half] = (root / "badk" / "knob", pool.submit(run, root / "badk" / "knob", tools=spoiled(root / "toolsk", FAULTS["turned half round"])))
    write_glb(root / "same" / "part" / "part_original.glb", PART, MATS, PICS)
    write_glb(root / "stop" / "part" / "part_original.glb", PART, MATS, PICS)
    broken = spoiled(root / "tools-stop", FAULTS["upside down"])
    (broken / "glb_to_fbx.py").write_text("raise RuntimeError('seeded')\n", encoding="utf-8")
    stopped = pool.submit(run, root / "stop" / "part", tools=broken)
    same = pool.submit(run, root / "same" / "part", tools=spoiled(root / "tools-same", [[1, 0, 0], [0, 1, 0], [0, 0, 1]]))

    print("exports that must pass")
    for k, what in (("in", "embedded"), ("apart", "--no-embed")):
        code, out = jobs[k].result()
        d = folder(k, "part") / "game"
        check(code == 0 and out.get("ok") is True, f"{what}: passes", out)
        got = json.loads((d / "part_game.json").read_text(encoding="utf-8")) if (d / "part_game.json").is_file() else None
        check(got == EXPECTED, f"{what}: the manifest is the expected one", got)
        check(got is not None and all((d / f).is_file() for m in got["materials"] for f in m["textures"].values()), f"{what}: every texture it names is there")
        fbx = (d / "part_game.fbx").read_bytes() if (d / "part_game.fbx").is_file() else b""
        held = [n for n, b in PICS if b in fbx]
        check(bool(held) == (k == "in") and bool(fbx), f"{what}: the FBX holds {'images' if k == 'in' else 'no image'}", held)
    code, out = jobs["bare"].result()
    m = json.loads((folder("in", "bare") / "game" / "bare_game.json").read_text(encoding="utf-8")) if code == 0 else {}
    check(code == 0 and m["materials"] == [] and m["triangles"] == 36, "no texture, no material: passes, none listed", out)
    code, out = jobs["thai"].result()
    m = json.loads((folder("in", "กล่องไม้") / "game" / "กล่องไม้_game.json").read_text(encoding="utf-8")) if code == 0 else {}
    check(code == 0 and m["fbx"] == "กล่องไม้_game.fbx" and [x["name"] for x in m["materials"]] == ["M_ไม้"], "names in Thai: passes, as written", out)
    check(m.get("vertexColors") is True, "vertex colours are said", m.get("vertexColors"))
    check(jobs["knob"].result()[0] == 0, "the slab with a knob passes", jobs["knob"].result()[1])
    check(same.result()[0] == 0, "the test's own change of the tool, with a matrix that moves nothing, passes", same.result()[1])

    print("an FBX written wrong must fail the export")
    for what, (d, job) in bad.items():
        code, out = job.result()
        check(code == 1 and out.get("ok") is False and "not the model as it stands" in out.get("error", ""), f"{what}: exit 1", out)
        check("same bounds" in out.get("error", "") if what == half else " against " in out.get("error", ""), f"{what}: says what is off", out.get("error"))
        check(sorted(p.name for p in d.iterdir()) == [f"{d.name}_original.glb"], f"{what}: nothing left behind", sorted(p.name for p in d.iterdir()))
    code, out = stopped.result()
    check(code == 1 and "stopped before" in out.get("error", ""), "a Blender script that raises (Blender exits 0): exit 1", out)

print(f"\n{count - fails}/{count}")
sys.exit(1 if fails else 0)
