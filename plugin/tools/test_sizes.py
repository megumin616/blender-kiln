#!/usr/bin/env python3
"""An order for a model in three sizes: what it asks for, what comes back, and what must stop it.

    python3 tools/test_sizes.py             # the second half needs Blender ($BLENDER, or where export_outputs.py finds it)
    python3 tools/test_sizes.py --no-blender

First with stand-ins for Blender (test_order.py's, and one for tools/sizes.py):

- an order without `lods` runs the same tools, and its result has nothing of sizes;
- with them: the limits go to sizes.py as the order has them, the FBX is made from its file, every other
  file from the master; the result, the log and the history;
- a limit that is not met is said, also when the order is passed; so is a shape that is inside out;
- a size that is empty, heavier than the one before, missing in the FBX or without its picture stops the run.

Then with Blender: three sizes within their limits, closed and facing outward, one set of materials, the
model's bounds; a blend changed by hand; limits no shape can meet; a model without a main part; a run
that is killed while the sizes are made, and the one after it.

And tools/sizes.py by itself: a floor of plates as one closed box from afar, in two tones and level from
close by; a deck on a high mast that is still right for one who stands on it; a shape that is inside out is
found; the pictures show no back faces.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from struct import unpack_from

sys.path.insert(0, str(Path(__file__).resolve().parent))
import order
import test_order
from export_outputs import find_blender, glb_json
import test_master
from test_master import ball, box, master, paint, png, quad, read, write_glb
from test_order import Tools, check, cli, fbx_parts, folder, go, new, word

HERE = Path(__file__).resolve().parent
LODS = [{"level": 0, "limit": 12, "screenHeight": 0.3}, {"level": 1, "limit": 12, "screenHeight": 0.1}, {"level": 2, "limit": 12, "screenHeight": 0}]


class Sizes(Tools):
    """test_order's stand-ins, and one for sizes.py. `counts`: the triangles it makes; `there`: those the FBX holds."""

    def __init__(self, counts=(12, 12, 12), there=None, limits=(12, 12, 12), **trouble):
        super().__init__(**trouble)
        self.counts, self.there, self.limits = counts, counts if there is None else there, limits

    def __call__(self, cmd: list, end: str, what: str) -> dict:
        if what != "sizes.py":
            return super().__call__(cmd, end, what)
        cmd = [str(c) for c in cmd]
        out = Path(cmd[cmd.index("--") + 1])
        self.asked.append(("sizes", cmd))
        self.steps.append(order.get(self.d / "order.json").get("step"))
        self.wanted = json.loads(Path(cmd[cmd.index("--lods") + 1]).read_text(encoding="utf-8"))
        write_glb(out / f"{out.name}_sizes.glb", [(f"SM_Post_LOD{i}", "main", box((0, 0, 0), (1, 1, 1)), 0) for i in range(len(self.counts))], [{"name": "M_Red"}, {"name": "M_New"}])
        (out / "review").mkdir()
        made = []
        for i, (n, limit) in enumerate(zip(self.counts, self.limits)):
            for f in (f"lod{i}.jpg", f"lod{i}_far.jpg"):
                (out / "review" / f).write_bytes(b"a picture")
            made.append({"level": i, "mesh": f"SM_Post_LOD{i}", "limit": limit, "triangles": n, "moved": 0.01 * i, "met": n <= limit,
                         **({} if n <= limit else {"why": f"LOD{i} has {n} triangles, {n - limit} over the limit of {limit}"}),
                         "picture": f"review/lod{i}.jpg", "far": {"picture": f"review/lod{i}_far.jpg", "screenHeight": 0.3, "distance": 5}})
        said = {"lods": made, "seconds": 1}
        if "sizes" in self.trouble:
            said = self.trouble["sizes"](out, said) or said
        return said

    def files(self, out: Path, name: str, do: str) -> dict:
        said, f = super().files(out, name, do), out / "game" / f"{name}_game.json"
        if self.there:
            f.write_text(json.dumps({**order.get(f), "triangles": sum(self.there), "lods": [{"level": i, "mesh": f"SM_Post_LOD{i}", "triangles": n} for i, n in enumerate(self.there)]}))
        return said

    def pictures(self, out: Path, name: str, do: str) -> dict:
        kept = {f.name: f.read_bytes() for f in (out / "review").iterdir()}
        for f in (out / "review").iterdir():
            f.unlink()
        (out / "review").rmdir()
        said = super().pictures(out, name, do)
        for k, b in kept.items():
            (out / "review" / k).write_bytes(b)
        return said


def without(t: Path) -> None:
    print("an order without sizes")
    d = new(t / "a", "post")
    go(d, plain := Tools())
    o = order.get(d / "order.json")
    check([k for k, _ in plain.asked] == ["make", "files", "pictures"] and "--whole" not in plain.asked[0][1], "the same tools as before", plain.asked)
    check("lods" not in o["result"] and "lods" not in order.get(d / "master.json") and "lods" not in order.get(d / "game" / "post_game.json"), "and nothing of sizes in what it leaves", o)

    print("an order with three")
    d = new(t / "b", "post", lods=LODS[::-1])
    said, o = go(d, tools := Sizes()), order.get(d / "order.json")
    check([k for k, _ in tools.asked] == ["make", "sizes", "files", "pictures"] and "--whole" in tools.asked[0][1], "the master, its sizes, the files, the pictures", tools.asked)
    check([(s or {}).get("n") for s in tools.steps] == [1, 1, 2, 2], "Map Studio's three steps are the same", tools.steps)
    check(tools.wanted == LODS, "sizes.py gets the order's own limits, LOD0 first", tools.wanted)
    check(said == "post: 240 -> 12 / 12 / 12 triangles, waits for a look", "the line says all of them", said)
    r = o["result"]
    check(r["triangles"] == 12 and [(x["level"], x["triangles"], x["limit"], x["met"]) for x in r["lods"]] == [(i, 12, 12, True) for i in range(3)], "so does the result", r)
    check(all((d / f).is_file() for x in r["lods"] for f in (x["picture"], x["far"]["picture"])), "with two pictures of each", folder(d).keys())
    names = lambda b: [m["name"] for m in b["nodes"] if "mesh" in m]
    f = t / "given.glb"
    f.write_bytes(tools.given)
    check(names(glb_json(f)) == [f"SM_Post_LOD{i}" for i in range(3)], "the FBX is made from the sizes", names(glb_json(f)))
    check(names(glb_json(d / "post_original.glb")) == names(glb_json(d / "web" / "post_final.glb")) == ["post"], "the GLBs hold LOD0 alone, as before")
    check(not {k for k in folder(d) if k.endswith(("_sizes.glb", ".npz", "lods.json"))}, "no work file is left", folder(d).keys())
    log = (d / "post_log.md").read_text(encoding="utf-8")
    check(all(f"LOD{i}: 12 triangles (limit 12)" in log for i in range(3)) and "NOT MET" not in log, "the log", log)
    go(d, Sizes(there=(12, 12), counts=(12, 12), limits=(12, 12)))
    check(order.get(d / "order.json")["state"] == "failed", "a size fewer than ordered is a failure", order.get(d / "order.json"))
    o = order.get(d / "order.json")
    o["lods"], o["state"] = LODS[:2], "waiting"
    order.put(d / "order.json", o)
    go(d, Sizes(counts=(12, 12), limits=(12, 12)))
    o = order.get(d / "order.json")
    check(o["state"] == "review" and len(o["result"]["lods"]) == 2 and not (d / "review" / "lod2.jpg").exists(), "a kind without LOD2: two, and the old picture is gone", (o, folder(d).keys()))

    print("a limit that is not met")
    d = new(t / "c", "post", lods=LODS)
    said, o = go(d, Sizes(limits=(10, 12, 12))), order.get(d / "order.json")
    why = "LOD0 has 12 triangles, 2 over the limit of 10"
    check(o["state"] == "review" and said.endswith(f"LIMIT NOT MET: {why}"), "the line says so", said)
    check(o["result"]["lods"][0]["met"] is False and o["result"]["lods"][0]["why"] == why and o["history"][-1]["note"] == why, "the result and the history", o)
    check(f"LIMIT NOT MET: {why}" in (d / "post_log.md").read_text(encoding="utf-8"), "the log")
    said = word(order.passed, d)
    check(why in said and why in order.get(d / "order.json")["history"][-1]["note"], "and who passes it is told", said)

    print("a shape that is inside out")
    d, why = new(t / "e", "post", lods=LODS), "LOD1 has 1 closed shape inside out, the largest at 0.50, 0.50, 0.50: Unity shows its inner side"
    said, o = go(d, Sizes(sizes=lambda out, s: s["lods"][1].update(insideOut=1, why=why))), order.get(d / "order.json")
    check(o["state"] == "review" and said.endswith(f". INSIDE OUT: {why}") and "NOT MET" not in said, "the line says so", said)
    check(o["result"]["lods"][1]["met"] and o["result"]["lods"][1]["why"] == why and o["history"][-1].get("note") == why, "the result and the history", o)
    check(f"INSIDE OUT: {why}" in (d / "post_log.md").read_text(encoding="utf-8"), "the log")
    said = word(order.passed, d)
    check(why in said and why in order.get(d / "order.json")["history"][-1].get("note", ""), "and who passes it is told", said)

    print("what must stop it")

    def stops(name: str, why: str, what: str, tools: Tools, lods=LODS) -> None:
        x = new(t / name, "post", lods=lods)
        was = folder(x)
        said, o = go(x, tools), order.get(x / "order.json")
        check(said.startswith("FAILED ") and why in said and o["state"] == "failed" and "result" not in o and folder(x) == was, what, (said, o))

    stops("s1", "empty or heavier", "a size of 0 triangles", Sizes(counts=(12, 12, 0)))
    stops("s2", "empty or heavier", "a size heavier than the one before", Sizes(counts=(12, 6, 8)))
    stops("s3", "does not hold the sizes", "one of them is not in the FBX", Sizes(there=(12, 12)))
    stops("s4", "does not hold the sizes", "the FBX has another count", Sizes(there=(12, 12, 11)))
    stops("s5", "do not agree", "LOD0 is not the web GLB's model", Sizes(counts=(11, 11, 11)))
    stops("s6", "none", "the FBX has no sizes at all", Sizes(there=()))
    stops("s7", "no picture review/lod2_far.jpg", "a picture is missing", Sizes(sizes=lambda out, s: (out / "review" / "lod2_far.jpg").unlink()))
    for i, (bad, why) in enumerate((("three", "cannot be read"), ([{"level": 0}], "cannot be read"), ([{"level": 0, "limit": 0}], "cannot be read"),
                                    ([{"level": 1, "limit": True}], "cannot be read"), ([{**LODS[0], "screenHeight": 30}], "cannot be read"),
                                    ([LODS[0], LODS[2]], "0, 2"), ([LODS[1], LODS[1]], "1, 1"), ([{"level": 3, "limit": 5}], "they are 3"))):
        stops(f"m{i}", why, f"lods {json.dumps(bad)[:60]}", Sizes(), bad)


# ------------------------------------------------------------------ with Blender

PAINT = [paint("painted_a", 2), paint("painted_b", 3)], [png(255, 128, 0), png(128, 128, 255), png(80, 110, 120), png(150, 60, 40)]
# A hut on a slab with a round tank on it (main), a porch beside it (part) and a knob (detail). GLB axes.
HUT = [("body", "main", box((0, 0, 0), (4, 2, 3), 4), 0), ("tank", "main", ball((1, 2.6, 1.5), 0.6, 24), 1),
       ("porch", "part", box((4, 0, 0.5), (5, 1, 2.5), 3), 1), ("knob", "detail", ball((4.1, 1.4, 0.3), 0.1, 16), 0)]
WANT = [{"level": 0, "limit": 2000, "screenHeight": 0.3}, {"level": 1, "limit": 150, "screenHeight": 0.1}, {"level": 2, "limit": 60, "screenHeight": 0}]


def hut(orders: Path, parts=HUT, lods=WANT) -> Path:
    d = new(orders, "hut", views=[], lods=lods)
    write_glb(d / "hut_draft.glb", parts, *PAINT)
    return d


def ends(points, turned: bool = False) -> list:
    return [round(f(p[k] * (-1 if turned and k == 2 else 1) for p in points), 3) for f in (min, max) for k in range(3)]


def killed(blender: str, d: Path) -> tuple:
    """Ended while sizes.py runs."""
    p = subprocess.Popen([sys.executable, HERE / "order.py", "run", d], stdout=subprocess.DEVNULL, env={**os.environ, "BLENDER": blender}, start_new_session=os.name != "nt")
    end = time.time() + 120
    while not (d / ".work" / "hut" / "lods.json").exists() and p.poll() is None and time.time() < end:
        time.sleep(0.02)
    time.sleep(0.3)
    if os.name == "nt":
        subprocess.run(["taskkill", "/pid", str(p.pid), "/t", "/f"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        os.killpg(p.pid, signal.SIGKILL)
    p.wait()
    time.sleep(0.5)
    o, left = order.get(d / "order.json"), {k for k in folder(d) if not k.startswith(".work/")}
    return o, left, cli(blender, "run", d), order.get(d / "order.json"), (d / ".work").exists()


def by_hand(blender: str, d: Path) -> tuple:
    cli(blender, "back", d, "the tank higher")
    subprocess.run([blender, "-b", "--factory-startup", d / "hut.blend", "--python-expr",
                    "import bpy; o=[x for x in bpy.data.objects if x.get('part')=='tank'][0]; o.location.z += 0.5; bpy.ops.wm.save_mainfile()"], stdout=subprocess.DEVNULL)
    return order.sha1(d / "hut.blend"), cli(blender, "run", d), order.get(d / "order.json")


def plate(lo, hi, c: float) -> list:
    """A box whose upper edges are broken: 20 triangles."""
    (x, y, z), (X, Y, Z) = lo, hi
    ring = lambda h, i: [(x + i, h, Z - i), (X - i, h, Z - i), (X - i, h, z + i), (x + i, h, z + i)]
    a, b, d = ring(y, 0), ring(Y - c, 0), ring(Y, c)
    return quad(*a[::-1]) + quad(*d) + [t for p, q in ((a, b), (b, d)) for i in range(4) for t in quad(p[i], p[i - 3], q[i - 3], q[i])]


# 2 x 2 m, 0.2 m high, its top at 0: a frame, a dark sheet, and on it four plates in two tones with 12 mm between
FLOOR = [("frame", "main", [t for lo, hi in (((0, -0.2, 0), (2, 0, 0.1)), ((0, -0.2, 1.9), (2, 0, 2)), ((0, -0.2, 0.1), (0.1, 0, 1.9)), ((1.9, -0.2, 0.1), (2, 0, 1.9)))
                            for t in plate(lo, hi, 0.012)], 0),
         ("sheet", "main", box((0.1, -0.2, 0.1), (1.9, -0.05, 1.9)), 3),
         *((f"plates_{k}", "main", [t for x, z in at for t in plate((x, -0.05, z), (x + 0.894, 0, z + 0.894), 0.007)], k)
           for k, at in ((1, ((0.1, 0.1), (1.006, 1.006))), (2, ((0.1, 1.006), (1.006, 0.1)))))]
DECK = [*FLOOR, ("mast", "main", box((0.9, -60, 0.9), (1.1, -0.2, 1.1)), 0), ("stand", "main", box((0.98, 0, 1.4), (1.02, 1.4, 1.44)), 0),
        ("lamp", "main", ball((1, 1.5, 1.42), 0.15, 24), 1)]
TURNED = [("body", "main", box((0, 0, 0), (1, 1, 1)), 0), ("wrong", "main", [t[::-1] for t in box((2, 0, 0), (3, 1, 1))], 1)]
BELOW = [("sheet", "main", quad((0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1)), 3)]        # it looks down
STEPS = [x for i in range(6) for x in ((f"tread{i}", "main", box((0, i * 0.2, i * 0.3), (2, i * 0.2 + 0.05, i * 0.3 + 0.3)), 0),
                                       (f"edge{i}", "part", box((0, i * 0.2, i * 0.3 - 0.02), (2, i * 0.2 + 0.05, i * 0.3)), 1))]
ALONE = [("floor", FLOOR, (1000, 108, 12)), ("deck", DECK, (3000, 1500, 60)), ("turned", TURNED, (100, 100, 100)), ("below", BELOW, (10, 10, 10)),
         ("steps", STEPS, (1000, 1000, 100))]


def alone(t: Path, blender: str, name: str, parts: list, limits) -> tuple:
    """master.py and sizes.py by themselves: what the second says of each size, and [(material, triangle)] of each."""
    said, sizes = made(t, name, parts, limits)
    return (said["lods"], [*sizes.values()]) if sizes else (said, [])


def made(t: Path, name: str, parts: list, limits, moving: list = ()) -> tuple:
    """What sizes.py says, and {mesh: [(material, triangle)]} of its file. `moving`: the groups of parts that move."""
    t.mkdir(parents=True, exist_ok=True)
    f, out = t / f"{name}_draft.glb", t / name
    tone = lambda *c: {"name": f"tone_{c[0]:g}", "doubleSided": True, "pbrMetallicRoughness": {"baseColorFactor": [*c, 1], "metallicFactor": 0, "roughnessFactor": 0.8}}
    write_glb(f, parts, [tone(0.1, 0.4, 0.4), tone(0.5, 0.6, 0.7), tone(0.3, 0.45, 0.6), tone(0.02, 0.02, 0.02)])
    (t / f"{name}_moving.json").write_text(json.dumps(moving), encoding="utf-8")
    groups = ["--moving", t / f"{name}_moving.json"] if moving else []
    code, said = master("make", f, out, "--name", name, "--materials", t / "none", "--whole", *groups)
    if code:
        return said, {}
    (out / "lods.json").write_text(json.dumps([{**w, "limit": n} for w, n in zip(WANT, limits)]), encoding="utf-8")
    code, text = test_master.blender("--python", HERE / "sizes.py", "--", out, "--name", name, "--materials", t / "none", "--lods", out / "lods.json", *groups)
    said = next((x for x in reversed(text.splitlines()) if x.startswith("RESULT ")), "")
    if code or not said:
        return text[-800:], {}
    return json.loads(said[7:]), meshes(out / f"{name}_sizes.glb")


def meshes(f: Path) -> dict:
    """{mesh: [(material, triangle)]} of a GLB, as the points are in the file."""
    b = f.read_bytes()
    n = unpack_from("<I", b, 12)[0]
    g, blob = json.loads(b[20:20 + n]), b[28 + n:]

    def numbers(i: int) -> list:
        a = g["accessors"][i]
        k, w = {5123: "H", 5125: "I", 5126: "f"}[a["componentType"]], {"SCALAR": 1, "VEC3": 3}[a["type"]]
        x = unpack_from(f"<{a['count'] * w}{k}", blob, g["bufferViews"][a["bufferView"]].get("byteOffset", 0) + a.get("byteOffset", 0))
        return list(x) if w == 1 else [x[i:i + 3] for i in range(0, len(x), 3)]
    out = {}
    for m in g["meshes"]:
        out[m["name"]] = []
        for p in m["primitives"]:
            at = numbers(p["attributes"]["POSITION"])
            i = numbers(p["indices"]) if "indices" in p else range(len(at))
            out[m["name"]] += [(p["material"], tuple(at[x] for x in i[k:k + 3])) for k in range(0, len(i), 3)]
    return out


def full(tris) -> float:
    """The room inside; below 0 for a shape that looks inward."""
    return sum(a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0]) + a[2] * (b[0] * c[1] - b[1] * c[0]) for a, b, c in tris) / 6


def looks_up(t) -> bool:
    u, v = [[t[i][k] - t[0][k] for k in range(3)] for i in (1, 2)]
    n = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]]
    return n[1] > 0.99 * sum(x * x for x in n) ** 0.5


def sizes_alone(t: Path, blender: str, got: dict) -> None:
    near = lambda a, b, by: abs(a - b) <= by * abs(b)
    print("with Blender: a floor of plates")
    said, sizes = got["floor"].result()
    check(len(sizes) == 3 and all(x["met"] and "why" not in x for x in said), "three sizes within their limits", said)
    if len(sizes) == 3:
        one, two = [x[1] for x in sizes[1]], [x[1] for x in sizes[2]]
        check(len(two) == 12 and near(full(two), 2 * 2 * 0.2, 1e-3), "from afar one closed box, facing outward, as large as the tile", (len(two), full(two)))
        check(ends([p for x in two for p in x]) == [0, -0.2, 0, 2, 0, 2], "so its neighbours close up", ends([p for x in two for p in x]))
        up, side = {m for m, x in sizes[2] if looks_up(x)}, {m for m, x in sizes[2] if ptp(x) > 0.1}
        check(len(up) == len(side) == 1 and up < {m for m, x in sizes[0] if looks_up(x) and x[0][0] > 0.1} and side == {frame(sizes[0])}, "its top has the colour of a plate, its sides the frame's", (up, side))
        tops = [(m, x) for m, x in sizes[1] if looks_up(x) and max(p[1] for p in x) > -0.02]
        check(len({m for m, _ in tops}) == 3, "from close by both tones of the plates and the frame", {m for m, _ in tops})
        check(all(abs(p[1]) < 0.001 for _, x in tops for p in x), "level, and as high as they were", {round(p[1], 4) for _, x in tops for p in x})
        true = 2 * 2 * 0.2 - 0.05 * (1.8 ** 2 - 4 * 0.894 ** 2)
        check(near(full(one), true, 0.01), "no shape of it faces inward", (full(one), true))

    print("with Blender: a deck on a mast of 60 m")
    said, sizes = got["deck"].result()
    check(len(sizes) == 3 and said[1]["met"] and said[1]["moved"] <= 0.005, "LOD1 is as near as its limit allows, not as its height would let it", said)
    if len(sizes) == 3:
        lamp = [x for _, x in sizes[1] if min(p[1] for p in x) > 1.3 and max(abs(p[0] - 1) for p in x) > 0.03]
        check(len(lamp) > 60 and len(sizes[2]) <= 60, "the lamp is round from close by; LOD2 is as light as before", (len(lamp), len(sizes[2])))
        check(all(abs(p[1]) < 0.001 for _, x in sizes[1] if looks_up(x) and -0.02 < x[0][1] < 0.02 for p in x), "what one stands on is level")

    print("with Blender: steps with a coloured edge")
    said, sizes = got["steps"].result()
    check(len(sizes) == 3 and said[1]["moved"] == 0 and said[1]["triangles"] <= said[0]["triangles"], "LOD0 lacks no part and fits: LOD1 is no further off", said)
    if len(sizes) == 3:
        edge = next(m for m, x in sizes[0] if min(p[2] for p in x) < -0.01)
        at = {int(min(p[1] for p in x) / 0.2 + 0.01) for m, x in sizes[1] if m == edge}
        check(len(at) == 6, "each step keeps its edge", at)

    print("with Blender: a draft with a box that is inside out")
    said, sizes = got["turned"].result()
    check(len(sizes) == 3 and all(x["met"] and x.get("insideOut") == 1 and "1 closed shape inside out, the largest at 2.50, 0.50, 0.50" in x["why"] for x in said),
          "found in every size, and where it is", said)
    said, sizes = got["below"].result()
    check(len(sizes) == 3 and not any(x.get("insideOut") for x in said), "an open sheet has no inside", said)
    seen = "import bpy; print('SEEN', *[round(max(p) - min(p), 2) for f in %r for p in [bpy.data.images.load(f).pixels[:]] for p in [p[1::4]]])"
    out = test_master.blender("--python-expr", seen % [str(t / x / "review" / f) for x in ("below", "floor") for f in ("lod0.jpg", "lod1.jpg", "lod2.jpg")])[1]
    span = [float(x) for x in next((l for l in out.splitlines() if l.startswith("SEEN")), "SEEN").split()[1:]]
    check(len(span) == 6 and max(span[:3]) < 0.05 and min(span[3:]) > 0.2, "seen from behind it is not in the pictures, as in Unity", span or out[-300:])


def ptp(t) -> float:
    """How high a triangle is."""
    return max(p[1] for p in t) - min(p[1] for p in t)


def frame(size) -> int:
    return next(m for m, x in size if min(p[0] for p in x) == 0)


def with_blender(t: Path, blender: str) -> None:
    test_master.BLENDER = blender
    far = [("post", "main", [x for i in range(4) for x in box((i * 5, 0, 0), (i * 5 + 1, 1, 1))] + ball((2.5, 3, 0.5), 1, 24), 0)]
    one, two, three, four = hut(t / "one"), hut(t / "two", far, [{**w, "limit": 24 if w["level"] else 300} for w in WANT]), hut(t / "three", [(n, "part", *x) for n, _, *x in HUT]), hut(t / "four")
    with ThreadPoolExecutor(3) as pool:                     # three Blenders at most
        first = pool.submit(lambda: (cli(blender, "run", one), {k: (one / k).read_bytes() for k in folder(one) if k.startswith(("game/hut", "web", "hut_original"))}, by_hand(blender, one)))
        rest = pool.submit(lambda: (cli(blender, "run", two), cli(blender, "run", three)))
        kill = pool.submit(killed, blender, four)
        got = {name: pool.submit(alone, t / "alone", blender, name, parts, limits) for name, parts, limits in ALONE}
    (code, said), was, (hand, (code2, said2), o) = first.result()

    print("with Blender: three sizes")
    check(code == 0 and "NOT MET" not in said, "made, all within their limits", said)
    if code == 0:
        about = json.loads(was["game/hut_game.json"])
        f = t / "hut.fbx"
        f.write_bytes(was["game/hut_game.fbx"])
        seen, lods = fbx_parts(f), about["lods"]
        check(list(seen) == [x["mesh"] for x in lods] == [f"SM_Hut_LOD{i}" for i in range(3)], "the FBX has the three meshes, by the names in the manifest", (list(seen), lods))
        n = [x["triangles"] for x in lods]
        check(all(0 < a <= w["limit"] for a, w in zip(n, WANT)) and n[0] > n[1] > n[2] and about["triangles"] == sum(n), "each lighter than the one before", n)
        real = 24 + 0.905
        check(all(abs(v - w) < 0.05 * w for (_, v), w in zip(list(seen.values())[1:], (real + 2, real))), "LOD1 and LOD2 are solid and face outward", [v for _, v in seen.values()])
        check(ends(seen["SM_Hut_LOD0"][0]) == about["bounds"]["min"] + about["bounds"]["max"] == [0, 0, -3, 5, 3.2, 0], "the model's bounds and side are as before", (about["bounds"]))
        check(ends(seen["SM_Hut_LOD2"][0])[3] == 4, "LOD2 has the main parts alone", ends(seen["SM_Hut_LOD2"][0]))
        check(len(about["materials"]) == 2 and all(m.get("shared") for m in about["materials"]), "one set of materials for all three", about["materials"])
        (t / "web.glb").write_bytes(was["web/hut_final.glb"])
        check(set(read(t / "web.glb")[1]) == {"body", "tank", "porch", "knob"}, "the web GLB has LOD0's parts and no other size", set(read(t / "web.glb")[1]))

    print("with Blender: the blend changed by hand")
    r = o.get("result") or {}
    check(code2 == 0 and r.get("byHand") and len(r["lods"]) == 3 and order.sha1(one / "hut.blend") == hand, "made from that blend", said2)
    if code2 == 0:
        seen = fbx_parts(one / "game" / "hut_game.fbx")
        check(all(abs(ends(p)[4] - 3.7) < 0.08 for p, _ in seen.values()), "the change is in every size", {k: ends(p) for k, (p, _) in seen.items()})
        check(all(x["met"] for x in r["lods"]) and all(abs(v - w) < 0.05 * w for (_, v), w in zip(list(seen.values())[1:], (real + 2, real))),
              "within their limits, and still solid", ([v for _, v in seen.values()], r["lods"]))

    print("with Blender: limits no shape can meet, and a model without a main part")
    (code, said), (code2, said2) = rest.result()
    r = order.get(two / "order.json").get("result", {}).get("lods", [])
    check(code == 0 and [x["met"] for x in r[1:]] == [False, False] and "LIMIT NOT MET: LOD2 has" in said and "over the limit of 24" in said and "cm" in r[2]["why"], "said, with the numbers", said)
    check(len(r) == 3 and r[0]["triangles"] >= r[1]["triangles"] >= r[2]["triangles"] > 24, "and what is there is whole", r)
    check(code2 == 1 and "no main part" in said2 and "tank is part" in said2 and order.get(three / "order.json")["state"] == "failed", f"no main part: {said2}")

    print("with Blender: killed while the sizes are made")
    o, left, (code, said), after, work = kill.result()
    check(o["state"] == "working" and "result" not in o and left == {"hut_draft.glb"}, "not finished, and no file says it is", (o["state"], left))
    check(code == 0 and after["state"] == "review" and len(after["result"]["lods"]) == 3 and not work, "the next run cleans up and works", said)
    sizes_alone(t / "alone", blender, got)


def main() -> int:
    call = order.call
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp).resolve()
        without(t)
        order.call = call
        blender = None if "--no-blender" in sys.argv else find_blender(None)
        if blender:
            with_blender(t / "real", blender)
        else:
            print("without Blender: the sizes themselves were not checked (install it, or set $BLENDER)")
    print(f"\n{test_order.count - test_order.fails}/{test_order.count}")
    return 1 if test_order.fails else 0


if __name__ == "__main__":
    sys.exit(main())
