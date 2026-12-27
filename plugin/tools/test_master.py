#!/usr/bin/env python3
"""Give master.py a draft whose right answer is known, and check it finds that one.

    python3 tools/test_master.py      # needs Blender ($BLENDER, or where export_outputs.py finds it)

The draft is written here, triangle by triangle. In it: a floor cut into 200 triangles where 2 do, a
box with another one inside that nobody can see, a glass box with one inside that everybody can, a
ball of a known radius, a corrugated sheet, a sign with a picture of its own, and two paints so close
that they are one. Cases:

- the hidden box goes, the one behind glass stays; the floor is 2 triangles;
- no point of the ball is further from the true ball than the tolerance, and the size, the place and
  the pivot are the draft's;
- parts and levels are kept; the sheet is flat with its waves in a normal map, or as it was with
  --keep-waves;
- a material of the library is used again and not listed as new, whatever its name, and a new one
  gets a name the library does not have;
- a blend changed by hand is exported as it stands; one whose object lost its part is refused;
- nothing written holds a path of this computer;
- a broken, cut, empty or animated draft fails with a reason, exit 1.
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
import tempfile
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from struct import pack, unpack_from

sys.path.insert(0, str(Path(__file__).resolve().parent))
from export_outputs import find_blender

HERE = Path(__file__).resolve().parent
RADIUS, CENTRE = 0.3, (1.0, 1.5, 0.5)
fails = count = 0


def check(ok: bool, what: str, seen: object = "") -> None:
    global fails, count
    count += 1
    fails += not ok
    print(f"  {'ok  ' if ok else 'FAIL'} {what}" + ("" if ok else f" — {seen}"), flush=True)


# ------------------------------------------------------------------ a draft, as Map Studio writes one

def png(*rgb: int) -> bytes:
    """4 x 4, one colour."""
    chunk = lambda k, d: pack(">I", len(d)) + k + d + pack(">I", zlib.crc32(k + d))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress((b"\0" + bytes(rgb) * 4) * 4)) + chunk(b"IEND", b""))


def quad(a, b, c, d, n: int = 1, m: int = 1) -> list:
    """Four corners, counter-clockwise from outside, as n x m squares of two triangles."""
    at = lambda i, j: tuple((a[k] * (n - i) * (m - j) + b[k] * i * (m - j) + c[k] * i * j + d[k] * (n - i) * j) / (n * m) for k in range(3))
    return [t for i in range(n) for j in range(m) for p, q, r, s in [(at(i, j), at(i + 1, j), at(i + 1, j + 1), at(i, j + 1))]
            for t in ((p, q, r), (p, r, s))]


def box(lo, hi, n: int = 1) -> list:
    (x, y, z), (X, Y, Z) = lo, hi
    return [t for c in (((x, y, Z), (X, y, Z), (X, Y, Z), (x, Y, Z)), ((X, y, z), (x, y, z), (x, Y, z), (X, Y, z)),
                        ((X, y, Z), (X, y, z), (X, Y, z), (X, Y, Z)), ((x, y, z), (x, y, Z), (x, Y, Z), (x, Y, z)),
                        ((x, Y, Z), (X, Y, Z), (X, Y, z), (x, Y, z)), ((x, y, z), (X, y, z), (X, y, Z), (x, y, Z))) for t in quad(*c, n, n)]


def ball(c, r: float, n: int = 48) -> list:
    at = lambda i, j: tuple(c[k] + r * v for k, v in enumerate((math.sin(math.pi * j / (n // 2)) * math.cos(2 * math.pi * (i % n) / n),
                                                                math.cos(math.pi * j / (n // 2)),
                                                                -math.sin(math.pi * j / (n // 2)) * math.sin(2 * math.pi * (i % n) / n))))
    out = []
    for i in range(n):
        for j in range(n // 2):
            a, b, d, e = at(i, j), at(i, j + 1), at(i + 1, j + 1), at(i + 1, j)
            out += ([(a, b, d)] if j < n // 2 - 1 else []) + ([(a, d, e)] if j else [])
    return out


def sheet(waves: int = 30, length: float = 0.1, high: float = 0.012, step: int = 12) -> list:
    """Waves along x, 3 m of them, 1 m deep, at y = 2.5."""
    at = lambda i: (i * length / step, 2.5 + high * math.sin(2 * math.pi * i / step))
    return [t for i in range(waves * step) for (x, y), (X, Y) in [(at(i), at(i + 1))]
            for t in quad((x, y, 1), (X, Y, 1), (X, Y, 0), (x, y, 0))]


def write_glb(path: Path, parts: list, materials: list, images: list[bytes] = (), **more) -> None:
    """parts: (name, level, triangles, material). One node for each, UVs in metres / 2 across the longest axes."""
    blob, views, acc, meshes, nodes = b"", [], [], [], [{"name": "model", "children": list(range(1, len(parts) + 1))}]

    def add(data: bytes) -> int:
        nonlocal blob
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(data)})
        blob += data + b"\0" * (-len(data) % 4)
        return len(views) - 1
    for name, level, tris, m in parts:
        p, nor, uv = [], [], []
        for a, b, c in tris:
            u, v = [b[k] - a[k] for k in range(3)], [c[k] - a[k] for k in range(3)]
            n = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]]
            size = math.sqrt(sum(x * x for x in n)) or 1
            flat = max(range(3), key=lambda k: abs(n[k]))
            for q in (a, b, c):
                p += q
                nor += [x / size for x in n]
                uv += [q[k] / 2 for k in range(3) if k != flat]
        at = {}
        for k, x, w in (("POSITION", p, 3), ("NORMAL", nor, 3), ("TEXCOORD_0", uv, 2)):
            at[k] = len(acc)
            acc.append({"bufferView": add(pack(f"<{len(x)}f", *x)), "componentType": 5126, "count": len(x) // w, "type": f"VEC{w}",
                        **({"min": [min(x[i::3]) for i in range(3)], "max": [max(x[i::3]) for i in range(3)]} if k == "POSITION" else {})})
        nodes.append({"name": name, "extras": {"part": name, "level": level}, "mesh": len(meshes)})
        meshes.append({"primitives": [{"attributes": at, "material": m}]})
    pics = [{"bufferView": add(i), "mimeType": "image/png"} for i in images]
    g = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": nodes, "meshes": meshes, "materials": materials,
         "accessors": acc, "bufferViews": views, "buffers": [{"byteLength": len(blob)}], **more}
    if pics:
        g["images"], g["textures"] = pics, [{"source": i} for i in range(len(pics))]
    j = json.dumps(g).encode()
    j += b" " * (-len(j) % 4)
    path.write_bytes(pack("<4sII", b"glTF", 2, 28 + len(j) + len(blob)) + pack("<I4s", len(j), b"JSON") + j + pack("<I4s", len(blob), b"BIN\0") + blob)


def paint(name: str, colour: int, of: int = 0) -> dict:
    """A tiling material: its colour, then the pictures all of them share (roughness and normal)."""
    return {"name": name, "extras": {"tile": 2}, "normalTexture": {"index": of + 1},
            "pbrMetallicRoughness": {"baseColorTexture": {"index": colour}, "metallicRoughnessTexture": {"index": of}}}


def shed(path: Path) -> None:
    write_glb(path, [
        ("floor", "main", quad((0, 0, 1), (3, 0, 1), (3, 0, 0), (0, 0, 0), 10, 10), 0),
        ("post", "main", box((0.1, 0.1, 0.1), (0.5, 1.1, 0.5), 3), 1),
        ("post_core", "part", box((0.2, 0.3, 0.2), (0.4, 0.9, 0.4), 2), 2),
        ("window", "main", box((2, 0.1, 0.1), (2.8, 1, 0.9)), 3),
        ("shown", "detail", box((2.2, 0.3, 0.3), (2.5, 0.6, 0.6)), 2),
        ("ball", "detail", ball(CENTRE, RADIUS), 2),
        ("roof", "main", sheet(), 0),
        ("sign", "detail", quad((0, 1.5, 1), (0.5, 1.5, 1), (0.5, 1.8, 1), (0, 1.8, 1)), 4),
    ], [paint("painted_a", 2), paint("painted_b", 3), paint("painted_c", 4),
        {"name": "glass", "alphaMode": "BLEND", "pbrMetallicRoughness": {"baseColorFactor": [0.6, 0.8, 0.9, 0.3], "metallicFactor": 0, "roughnessFactor": 0.1}},
        {"name": "sign", "pbrMetallicRoughness": {"baseColorTexture": {"index": 5}, "metallicFactor": 0}}],
        [png(255, 128, 0), png(128, 128, 255), png(80, 110, 120), png(81, 111, 121), png(150, 60, 40), png(220, 200, 90)])


# ------------------------------------------------------------------ what came out

def read(path: Path) -> tuple[dict, dict]:
    """The GLB, and the corners of each part, three for a triangle."""
    b = path.read_bytes()
    n = unpack_from("<I", b, 12)[0]
    g, blob = json.loads(b[20:20 + n]), b[28 + n:]

    def numbers(i: int) -> list:
        a = g["accessors"][i]
        k, w = {5121: "B", 5123: "H", 5125: "I", 5126: "f"}[a["componentType"]], {"SCALAR": 1, "VEC3": 3}[a["type"]]
        x = unpack_from(f"<{a['count'] * w}{k}", blob, g["bufferViews"][a["bufferView"]].get("byteOffset", 0) + a.get("byteOffset", 0))
        return list(x) if w == 1 else [x[i:i + 3] for i in range(0, len(x), 3)]
    parts = {}
    for node in g["nodes"]:
        for p in g["meshes"][node["mesh"]]["primitives"] if "mesh" in node else ():
            at, by = numbers(p["attributes"]["POSITION"]), node.get("translation", (0, 0, 0))
            parts.setdefault(node["extras"]["part"], []).extend(
                tuple(v + d for v, d in zip(at[i], by)) for i in (numbers(p["indices"]) if "indices" in p else range(len(at))))
    return g, parts


def bounds(points) -> list:
    return [f(p[k] for p in points) for f in (min, max) for k in range(3)]


def blender(*args) -> tuple[int, str]:
    p = subprocess.run([BLENDER, "-b", "--factory-startup", "--python-exit-code", "1", *map(str, args)], stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, encoding="utf-8", errors="replace", timeout=600)
    return p.returncode, p.stdout


def master(*args) -> tuple[int, dict | str]:
    code, out = blender("--python", HERE / "master.py", "--", *args)
    said = next((l for l in reversed(out.splitlines()) if l.startswith(("RESULT ", "FAILED "))), out[-600:])
    return code, json.loads(said[7:]) if said.startswith("RESULT ") else said


def main() -> int:
    global BLENDER
    BLENDER = find_blender(None)
    if not BLENDER:
        print("no Blender: nothing was checked (install it, or set $BLENDER)")
        return 0
    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(3) as pool:
        t = Path(tmp).resolve()
        draft, none, library = t / "shed_draft.glb", t / "none", t / "library"
        shed(draft)
        library.mkdir()
        for slot, p in (("BaseColor", png(80, 111, 120)), ("ORM", png(255, 128, 0)), ("Normal", png(128, 128, 255))):
            (library / f"T_Painted_Blue_{slot}.png").write_bytes(p)
        (library / "materials.json").write_text(json.dumps({"schema": 1, "materials": [
            {"name": "Painted_Blue", "kind": "painted", "tile": 2, "colour": [80 / 255, 111 / 255, 120 / 255], "roughness": 0.502, "metallic": 0,
             "sides": 2, "maps": {s: f"T_Painted_Blue_{s}.png" for s in ("BaseColor", "ORM", "Normal")}},
            {"name": "Painted_963C28", "kind": "painted", "tile": 1, "colour": [0, 0, 0], "roughness": 1, "metallic": 0, "sides": 2, "maps": {}}]}))
        cut, empty, moving = t / "cut_draft.glb", t / "empty_draft.glb", t / "moving_draft.glb"
        cut.write_bytes(draft.read_bytes()[:len(draft.read_bytes()) // 2])
        (t / "text_draft.glb").write_text("not a model")
        write_glb(empty, [], [])
        # a dark sheet under two plates with 5 mm between them, and one under a plate without a gap; and a sheet that looks down
        write_glb(t / "groove_draft.glb", [("sheet", "main", box((0, -0.1, 0), (3, 0, 2)), 0), ("shut", "main", box((5, -0.1, 0), (8, 0, 2)), 0),
                                           ("plates", "main", box((0, 0, 0), (1.234, 0.05, 2)) + box((1.239, 0, 0), (3, 0.05, 2)) + box((5, 0, 0), (8, 0.05, 2)), 1)],
                  [{"name": "a", "doubleSided": True}, {"name": "b"}])
        write_glb(t / "below_draft.glb", [("sheet", "main", quad((0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1)), 0)],
                  [{"name": "a", "doubleSided": True, "pbrMetallicRoughness": {"baseColorFactor": [0.02, 0.02, 0.02, 1], "metallicFactor": 0}}])
        write_glb(moving, [("a", "main", box((0, 0, 0), (1, 1, 1)), 0)], [{"name": "a"}], animations=[{"channels": [], "samplers": []}])
        run = lambda f, out, lib, *more: pool.submit(master, "make", f, t / out, "--name", "shed", "--materials", lib, *more)
        jobs = {"made": run(draft, "made", none), "kept": run(draft, "kept", library, "--keep-waves", "--tolerance", 0.002, "--target", 5),
                **{k: run(t / f"{k}_draft.glb", k, none) for k in ("cut", "text", "empty", "moving", "groove")},
                "below": pool.submit(master, "pictures", t / "below_draft.glb", t / "below_draft.glb", t / "below")}

        print("the master of a draft whose answer is known")
        code, m = jobs["made"].result()
        check(code == 0, "it is made", m)
        if code:
            return 1
        g, parts = read(t / "made" / "web" / "shed_final.glb")
        was = read(draft)[1]
        n = {k: len(v) // 3 for k, v in parts.items()}
        check("post_core" not in n, "the box nobody can see is gone", n)
        check(n.get("shown") == 12, "the one behind glass is there", n)
        check(n.get("floor") == 2 and n.get("post") == 12, "a floor is 2 triangles, a box 12", n)
        check(sum(n.values()) == m["after"] and len(sum(was.values(), [])) // 3 == m["before"], "master.json counts what is in the files", (n, m["after"], m["before"]))
        true = 1000 * RADIUS * (1 - math.cos(math.pi / 48) ** 2)                # the draft's ball is not quite one either
        tri = [parts["ball"][i:i + 3] for i in range(0, len(parts["ball"]), 3)]
        off = max(abs(math.dist([sum(w * p[k] for w, p in zip(ws, c)) for k in range(3)], CENTRE) - RADIUS) * 1000
                  for c in tri for i in range(9) for j in range(9 - i) for ws in [(i / 8, j / 8, (8 - i - j) / 8)])
        check(1 < off <= 4 + true, "no point of the ball is more than 4 mm off the true ball", off)
        check(n["ball"] < 500, "and it has far fewer triangles than 2208", n["ball"])
        check(m["farthest"] <= m["tolerance"] == 0.004, "master.json says so too", m["farthest"])
        a, b = bounds(sum(parts.values(), [])), bounds(sum(was.values(), []))
        flat = [x + (0.012 if k == 4 else 0) for k, x in enumerate(a)]          # the waves' height is in the picture now
        check(max(abs(x - y) for x, y in zip(flat, b)) < 0.002, "the size, the place and the pivot are the draft's", (a, b))
        moved = [x["name"] for x in g["nodes"] if {"translation", "rotation", "scale", "matrix"} & set(x)]
        check(not moved, "no part is turned, moved or scaled by its node", moved)
        level = {x["extras"]["part"]: x["extras"]["level"] for x in g["nodes"] if "mesh" in x}
        check(level == {"floor": "main", "post": "main", "window": "main", "shown": "detail", "ball": "detail", "roof": "main", "sign": "detail"},
              "parts and levels are kept", level)
        roof = next(p for p in m["parts"] if p["part"] == "roof")
        check(roof.get("waves") == [100, 12] and n["roof"] <= 4 and "_Waves" in roof["material"], "a corrugated sheet is flat, its waves in a normal map", roof)
        check(max(p[1] for p in parts["roof"]) - min(p[1] for p in parts["roof"]) < 0.001, "really flat", n["roof"])
        names = {x["name"] for x in g["materials"]}
        check(len(names) == 5 and m["materials_before"] == 5, "two paints that look the same are one", names)
        check(m["materials_shared"] == [] and m["materials_new"] == ["Glass_CBE7F3", "Painted_506E78", "Painted_963C28"], "the new ones are named", m["materials_new"])
        new = json.loads((t / "made" / "materials" / "new.json").read_text(encoding="utf-8"))
        check([x["name"] for x in new if "maps" in x and all((t / "made" / "materials" / f).is_file() for f in x["maps"].values())]
              == ["Painted_506E78", "Painted_963C28"], "with their pictures, for the library", new)
        check(any(x["name"] == "M_Sign" for x in g["materials"]) and "Sign" not in m["materials_new"], "a picture of its own stays the model's", names)

        print("with a library, --keep-waves and 2 mm")
        code, m = jobs["kept"].result()
        check(code == 0 and m["materials_shared"] == ["Painted_Blue"], "a material that looks the same is used, whatever its name", m)
        check(code == 0 and "Painted_963C28_2" in m["materials_new"], "a new one does not take a name the library has", m)
        roof = next(p for p in m["parts"] if p["part"] == "roof") if code == 0 else {}
        check("waves" not in roof and roof.get("after", 0) > 100, "the waves are still there", roof)
        check(code == 0 and m["farthest"] <= 0.002 and m["target_met"] is False, "2 mm are 2 mm, also when fewer triangles were asked for", m)

        print("a draft that is none")
        for k, why in (("cut", ""), ("text", "not a readable GLB"), ("empty", ""), ("moving", "animation")):
            code, said = jobs[k].result()
            check(code == 1 and isinstance(said, str) and said.startswith("FAILED ") and why in said and "Traceback" not in said, f"{k}: {str(said)[:90]}", said)
            check(not (t / k / "master.json").exists(), f"{k}: no result", list((t / k).glob("*")))

        print("a groove, and a face seen from behind")
        code, m = jobs["groove"].result()
        parts = read(t / "groove" / "web" / "shed_final.glb")[1] if code == 0 else {}
        up = lambda k: [q for q in (parts[k][i:i + 3] for i in range(0, len(parts.get(k, ())), 3)) if all(abs(p[1]) < 1e-4 for p in q)]
        check(any(min(p[0] for p in q) < 1.234 and max(p[0] for p in q) > 1.239 for q in up("sheet")), "what lies under a groove of 5 mm is kept", (m, up("sheet")))
        check(code == 0 and not up("shut"), "what lies under a plate without one is not", up("shut"))
        code, m = jobs["below"].result()
        check(code == 0 and all(x["changed"] > 1 for x in m["pictures"][:1]), "the picture after shows no back face, as Unity does", m)

        print("a blend a person changed")
        edit = "import bpy; o=[x for x in bpy.data.objects if x.get('part')=='post'][0]; o.location.x += 0.1; bpy.ops.wm.save_mainfile()"
        blend, bad = t / "made" / "shed.blend", t / "bad.blend"
        opened = blender(blend, "--python-expr", "import bpy; print('IMAGES', sum(not i.has_data and not i.packed_file for i in bpy.data.images), len(bpy.data.images))")
        check("IMAGES 0 " in opened[1], "the blend opens with all its pictures", opened[1][-300:])
        leak = [f.name for f in (t / "made").rglob("*") if f.is_file() for b in [f.read_bytes()]
                if any(str(p).encode() in b or p.as_posix().encode() in b for p in (t, Path.home()))]
        check(not leak, "nothing written holds a path of this computer", leak)
        bad.write_bytes(blend.read_bytes())
        both = [pool.submit(blender, blend, "--python-expr", edit), pool.submit(blender, bad, "--python-expr", edit.replace("o.location.x += 0.1", "del o['part']"))]
        check([j.result()[0] for j in both] == [0, 0], "changed", [j.result()[1][-200:] for j in both])
        one = pool.submit(master, "export", blend, t / "hand", "--name", "shed", "--materials", none, "--draft", draft)
        two = pool.submit(master, "export", bad, t / "bad", "--name", "shed", "--materials", none, "--draft", draft)
        code, m = one.result()
        check(code == 0 and m["byHand"] and 0.09 < m["farthest"] < 0.101, "exported as it stands, and how far it is from the draft is measured", m)
        x = bounds(read(t / "hand" / "web" / "shed_final.glb")[1]["post"]) if code == 0 else [0]
        check(abs(x[0] - 0.2) < 1e-4, "the change is in the GLB", x)
        code, said = two.result()
        check(code == 1 and "no part and level" in said, "an object that lost its part is refused", said)
    print(f"\n{count - fails}/{count}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
