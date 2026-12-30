#!/usr/bin/env python3
"""An order for a model with parts that move: each group a mesh of its own at every size, and nothing missing behind it.

    python3 tools/test_moving.py             # the second half needs Blender ($BLENDER, or where export_outputs.py finds it)
    python3 tools/test_moving.py --no-blender

First with stand-ins for Blender (test_order.py's and test_sizes.py's):

- an order without `moving` calls the tools as before and leaves nothing of it;
- a `moving` that cannot be right stops before any tool runs, with the name of what is wrong;
- the groups reach each tool, the result and the log; a mesh that is empty, missing or another one stops the run;
- a blend changed by hand: a group that was no group when it was made is told, a part that is gone stops it;
- the manifest: one entry a level with all triangles, each group with its meshes and bounds.

Then with Blender, on a toy whose right answer is known:

- what only another group covers is there, in what stands still and in what moves, at each size; what its own
  group covers is not;
- every group is at every size, whatever its level and however small; no mesh reaches into another group;
- no mesh, moving or still, has more triangles than at the size before, though a size starts from whole solids;
- no size limit, nothing that stands still, nothing `main` that stands still;
- the FBX and the manifest agree, no origin moves, the web GLB keeps its parts; also after a change by hand.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import export_outputs
import order
import test_master
import test_order
from export_outputs import find_blender, glb_json
from test_master import ball, box, read, write_glb
from test_order import Tools, check, cli, fbx_parts, folder, go, new, word
from test_sizes import LODS, PAINT, WANT, Sizes, ends, made

TWO = [{"id": "m1", "parts": ["post", "core"]}, {"id": "m2", "parts": ["floor"]}]


# ------------------------------------------------------------------ without Blender

class Moves(Sizes):
    """The stand-ins, with meshes for the groups: `each` triangles in each of them."""

    def __init__(self, each: int = 2, fbx=None, **more):
        super().__init__(**more)
        self.each, self.fbx, self.given_groups = each, fbx, []

    def __call__(self, cmd: list, end: str, what: str) -> dict:
        said = super().__call__(cmd, end, what)
        cmd = [str(c) for c in cmd]
        self.given_groups.append(json.loads(Path(cmd[cmd.index("--moving") + 1]).read_text(encoding="utf-8")) if "--moving" in cmd else None)
        if what == "sizes.py" and self.given_groups[-1]:
            self.groups = [{"id": m["id"], "meshes": [{"level": n, "mesh": f"SM_Post__{m['id']}" + f"_LOD{n}" * bool(self.counts), "triangles": self.each}
                                                       for n in range(len(self.counts) or 1)]} for m in self.given_groups[-1]]
            said["moving"] = self.groups
        return said

    def make(self, out: Path, name: str, do: str) -> dict:
        """`core` is in the post: hidden, so the blend has no mesh of it, and an export of that blend no line."""
        there = [("post", 12), ("floor", 2)] + [("core", 0)] * (do == "make")
        return {**super().make(out, name, do), "parts": [{"part": p, "level": "main", "before": 12, "after": n} for p, n in there]}

    def files(self, out: Path, name: str, do: str) -> dict:
        said, f = super().files(out, name, do), out / "game" / f"{name}_game.json"
        there = self.fbx(self.groups) if self.fbx else self.groups
        f.write_text(json.dumps({**order.get(f), "moving": [{**m, "parts": p["parts"], "bounds": {}} for m, p in zip(there, TWO)]}))
        return said


def without(t: Path) -> None:
    state = lambda d: order.get(d / "order.json")

    print("an order without parts that move")
    for name, more in (("a", {}), ("a_none", {"moving": []}), ("a_null", {"moving": None})):
        d = new(t / name, "post", **more)
        go(d, tools := Tools())
        check([k for k, _ in tools.asked] == ["make", "files", "pictures"] and not any("--moving" in c for _, c in tools.asked), f"the same tools, called as before {more}", tools.asked)
        check(state(d)["state"] == "review" and "moving" not in order.get(d / "master.json") and "holes" not in state(d)["result"], "  and nothing of it in what they leave", state(d))
    d = new(t / "a_sizes", "post", lods=LODS)
    go(d, tools := Sizes())
    check(state(d)["state"] == "review" and not any("--moving" in c for _, c in tools.asked), "with sizes as well", tools.asked)

    print("a `moving` that cannot be right")
    one = {"id": "m1", "parts": ["post"]}
    for i, (bad, why) in enumerate((
            ([{"id": "m1", "parts": ["pots"]}], "names a part the draft does not have: pots. It has floor, post, core"),
            ([one, {"id": "m2", "parts": ["core", "post"]}], "the part post is in two groups of the order's moving, m1 and m2"),
            ([one, {"id": "m1", "parts": ["core"]}], "has the id m1 twice"), ([one, {"id": "m2", "parts": []}], "the group m2 of the order's moving has no parts"),
            ({"m1": ["post"]}, "cannot be read"), ("post", "cannot be read"), (["post"], "cannot be read"), ([{"parts": ["post"]}], "cannot be read"), ([{"id": "m1"}], "cannot be read"),
            ([{"id": "m1", "parts": "post"}], "cannot be read"), ([{"id": "m1", "parts": [1]}], "cannot be read"), ([{"id": 1, "parts": ["post"]}], "cannot be read"),
            *(([{"id": x, "parts": ["post"]}], "cannot be read") for x in ("", "M1", "a-b", "a b", "../m", "m1\n", "a" * 41)))):
        x = new(t / f"bad{i}", "post", lods=LODS, moving=bad)
        was = folder(x)
        said, o = go(x, tools := Moves()), state(x)
        check(said.startswith("FAILED ") and why in said and o["state"] == "failed" and why in o["error"] and not tools.asked and folder(x) == was,
              f"{json.dumps(bad)[:60]}: stops before a tool runs", (said, tools.asked))

    print("an order with two groups")
    d = new(t / "b", "post", lods=LODS, moving=[{"id": "m1", "parts": ["post", "core", "post"]}, TWO[1]])
    said, o = go(d, tools := Moves()), state(d)
    check([k for k, _ in tools.asked] == ["make", "sizes", "files", "pictures"] and tools.given_groups == [TWO, TWO, TWO, None], "master, sizes and files get the groups", tools.given_groups)
    check(o["state"] == "review" and said == "post: 240 -> 12 / 12 / 12 triangles, waits for a look" and "holes" not in o["result"], "it waits for a look", said)
    check(o["moving"][0]["parts"] == ["post", "core", "post"] and order.get(d / "master.json")["moving"] == TWO, "the order is as it was, the master says what it was made for")
    log = (d / "post_log.md").read_text(encoding="utf-8")
    check("moves on its own: m1 (post, core), 2 / 2 / 2 triangles in SM_Post__m1_LOD0" in log and "m2 (floor)" in log, "the log", log)
    check(not {k for k in folder(d) if k.endswith("moving.json")}, "no work file is left", folder(d).keys())
    d = new(t / "c", "post", moving=TWO)
    said, o = go(d, tools := Moves(counts=(), limits=())), state(d)
    check([k for k, _ in tools.asked] == ["make", "sizes", "files", "pictures"] and "--whole" not in tools.asked[0][1] and tools.wanted == [], "without `lods`: sizes.py for the meshes alone", tools.asked)
    check(o["state"] == "review" and said.startswith("post: 240 -> 12 triangles") and "lods" not in o["result"] and "lods" not in order.get(d / "master.json"), "  and no sizes in the result", (said, o))

    print("what must stop it")

    def stops(name: str, why: str, what: str, tools: Tools) -> None:
        x = new(t / name, "post", lods=LODS, moving=TWO)
        was = folder(x)
        said, o = go(x, tools), state(x)
        check(said.startswith("FAILED ") and why in said and o["state"] == "failed" and folder(x) == was, what, (said, o))
    stops("s1", "a mesh of the parts that move is empty", "a mesh of 0 triangles", Moves(each=0))
    stops("s2", "does not hold the meshes", "a group is not in the FBX", Moves(fbx=lambda g: g[:1]))
    stops("s3", "does not hold the meshes", "a level of one is not", Moves(fbx=lambda g: [g[0], {**g[1], "meshes": g[1]["meshes"][:2]}]))
    stops("s4", "does not hold the meshes", "one has another count", Moves(fbx=lambda g: [g[0], {**g[1], "meshes": [{**x, "triangles": 3} for x in g[1]["meshes"]]}]))
    stops("s5", "does not hold the meshes", "nothing of them in the FBX", Moves(fbx=lambda g: []))

    print("a blend a person changed")

    def again(name: str, first: list, then: list, **trouble) -> tuple:
        x = new(t / name, "post", lods=LODS, **({"moving": first} if first else {}))
        go(x, Moves() if first else Sizes())
        word(order.back, x, "")
        (x / "post.blend").write_text("changed by hand")
        order.put(x / "order.json", {**state(x), "moving": then})
        said = go(x, tools := Moves(**trouble))
        return said, state(x), tools, x
    said, o, tools, x = again("h1", TWO, TWO)
    check(tools.asked[0][0] == "export" and tools.given_groups[0] == TWO and o["state"] == "review" and "holes" not in o["result"], "made for the same groups: nothing to tell", said)
    said, o, tools, x = again("h2", [], TWO)
    why = "core, floor, post did not move on their own when post.blend was made"
    check(o["state"] == "review" and why in said and why in o["result"]["holes"] and why in o["history"][-1]["note"] and why in (x / "post_log.md").read_text(encoding="utf-8"),
          "made when nothing moved: holes are possible, and it says so everywhere", (said, o))
    word(order.back, x, "")
    (x / "post.blend").write_text("changed once more")
    check("did not move on their own" in go(x, Moves()), "  and in the next round too, from the same blend")
    word(order.back, x, "")
    (x / "post.blend").unlink()
    check("did not move" not in go(x, Moves()) and order.get(x / "master.json")["moving"] == TWO, "  but not once it is made from the draft again", state(x))
    said, o, tools, x = again("h3", TWO, TWO, export=lambda out, s: {**s, "parts": [{"part": "floor", "level": "main", "before": 0, "after": 12}]})
    check("post.blend has no part post any more, and the order moves it" in said and o["state"] == "failed", "a part that is gone from it", said)
    said, o, tools, x = again("h4", TWO, TWO)
    check(o["state"] == "review", "but not one that was hidden from the start (core)", said)
    f = order.uncovered
    check(f([], [{"id": "a", "parts": ["x"]}], ["x", "y"]) == ["x"] and f([{"id": "a", "parts": ["x", "y"]}], [{"id": "a", "parts": ["x"]}, {"id": "b", "parts": ["y"]}], ["x", "y"]) == ["x", "y"],
          "a group taken apart")
    check(f([{"id": "a", "parts": ["x"]}], [{"id": "b", "parts": ["x"]}], ["x", "y"]) == [] and f([{"id": "a", "parts": ["x"]}], [], ["x", "y"]) == [], "another id, or no motion any more: nothing is missing")

    print("the manifest")
    at = lambda i: [i, 0, 0, i + 1, 2, 3]
    mesh = lambda n, tris, i: {"mesh": n, "triangles": tris, "bounds": at(i)}
    lod = lambda rows: [{"level": int(m["mesh"][-1]), "mesh": m["mesh"], "triangles": m["triangles"]} for m in rows]
    moving = [{"id": "m1", "parts": ["a", "b"]}, {"id": "m1_b", "parts": ["c"]}]
    rows = [mesh(f"SM_Toy{g}_LOD{n}", k * (3 - n), i + 10 * n) for n in (2, 0, 1) for i, (g, k) in enumerate((("__m1_b", 1), ("__m1", 10), ("", 100)))]
    lods, groups = export_outputs.sorted_out(lod(rows), rows, moving)
    check(lods == [{"level": n, "mesh": f"SM_Toy_LOD{n}", "triangles": 111 * (3 - n)} for n in range(3)], "one entry a level: the mesh that stands still, the triangles of all", lods)
    check([[(m["level"], m["mesh"], m["triangles"]) for m in g["meshes"]] for g in groups] ==
          [[(n, f"SM_Toy__{i}_LOD{n}", k * (3 - n)) for n in range(3)] for i, k in (("m1", 10), ("m1_b", 1))], "each group has its own, also when one id begins like another", groups)
    check([(g["id"], g["parts"]) for g in groups] == [("m1", ["a", "b"]), ("m1_b", ["c"])] and groups[0]["bounds"] == export_outputs.unity_bounds(at(1)), "its parts, and its bounds at level 0 in Unity's axes", groups)
    some = [r for r in rows if "__" in r["mesh"]]
    lods = export_outputs.sorted_out(lod(some), some, moving)[0]
    check([(x["mesh"], x["triangles"]) for x in lods] == [(f"SM_Toy__m1_LOD{n}", 11 * (3 - n)) for n in range(3)], "nothing stands still: the first group's mesh", lods)
    flat = [mesh("SM_Toy__m1", 5, 0), mesh("SM_Toy__m1_b", 6, 1), mesh("SM_Toy_Base", 7, 2)]
    lods, groups = export_outputs.sorted_out([], flat, moving)
    check(lods == [] and [g["meshes"] for g in groups] == [[{"level": 0, "mesh": "SM_Toy__m1", "triangles": 5}], [{"level": 0, "mesh": "SM_Toy__m1_b", "triangles": 6}]], "without sizes: level 0", groups)
    check(export_outputs.sorted_out(lod(rows), rows, []) == (lod(rows), []), "without groups: as it was")
    for what, left in (("a level of a group", rows[:-2] + rows[-1:]), ("all of a group", [r for r in rows if "__m1_LOD" not in r["mesh"]])):
        try:
            seen = export_outputs.sorted_out(lod(left), left, moving)
        except RuntimeError as e:
            seen = str(e)
        check("does not hold the group m1 once at each level" in seen, f"{what} is not in the FBX", seen)


# ------------------------------------------------------------------ with Blender

# GLB axes. A stone on a plate with a lid on it, a sleeve over a core, and a pin that is 4 cm wide: all closed, the
# stone and the lid a centimetre into what they stand on, the sleeve just over the plate. INNER is in the plate and PEARL in
# the sleeve: their own group hides them. (master.py leaves a face where it is not sure, as next to a wall that is in a wall.)
LID, SLEEVE, CORE, STONE = ((0.9, 1.19, 0.9), (2.1, 1.3, 2.1)), ((2.9, 0.25, 2.9), (3.4, 0.9, 3.4)), ((3, 0.3, 3), (3.3, 0.8, 3.3)), ((1, 0.19, 1), (2, 1.2, 2))
INNER, PEARL = ((0.3, 0.05, 2.8), (0.7, 0.15, 3.2)), ((3.32, 0.4, 3.05), (3.38, 0.5, 3.11))
TOY = [("plate", "main", box((0, 0, 0), (4, 0.2, 4)), 0), ("stone", "main", box(*STONE, 4), 1), ("inner", "part", box(*INNER), 0),
       ("lid", "main", box(*LID, 4), 0), ("sleeve", "detail", box(*SLEEVE, 2), 1), ("pearl", "detail", box(*PEARL), 0),
       ("core", "part", box(*CORE), 0), ("pin", "detail", ball((2.5, 0.25, 0.5), 0.02, 16), 1)]
MOVES = [{"id": "m1", "parts": ["lid"]}, {"id": "cover_2", "parts": ["sleeve", "pearl"]}, {"id": "m3", "parts": ["pin"]}]
ALL = [{"id": "m1", "parts": [n for n, *_ in TOY if n not in ("lid", "pin")]}, {"id": "m2", "parts": ["lid", "pin"]}]
TIGHT = (2000, 100, 60)
# Nine pegs that stand a centimetre into a block: LOD0 has them without their undersides, so it is lighter than the whole solids.
PEGS = lambda x: box((x, 0, 0), (x + 1, 0.2, 1)) + [t for i in range(9) for a, b in [(x + 0.1 + 0.3 * (i % 3), 0.1 + 0.3 * (i // 3))] for t in box((a, 0.19, b), (a + 0.2, 0.7, b + 0.2))]
STANDS = [("stand", "main", PEGS(0), 0), ("label", "detail", box((0.2, 0.05, 1.01), (0.8, 0.08, 1.02))[:2], 1), ("lift", "part", PEGS(2), 1), ("globe", "main", ball((5, 1, 0.5), 0.5), 0)]


def area(tris, y: float, up: int, lo=(-9, -9, -9), hi=(9, 9, 9)) -> float:
    """Of the triangles in the plane at this height that look up (1) or down (-1), inside a box."""
    out = 0.0
    for _, (a, b, c) in tris:
        if all(abs(p[1] - y) < 0.004 and all(l - 0.01 <= v <= h + 0.01 for v, l, h in zip(p, lo, hi)) for p in (a, b, c)):
            n = ((b[2] - a[2]) * (c[0] - a[0]) - (b[0] - a[0]) * (c[2] - a[2])) / 2
            out += max(0, n * up)
    return out


def within(tris, lo, hi, by: float = 0.03) -> bool:
    return bool(tris) and all(l - by <= v <= h + by for _, t in tris for p in t for v, l, h in zip(p, lo, hi))


def inside(tris, lo, hi) -> list:
    return [t for t in tris if within([t], lo, hi, 0.01)]


def toy_is_right(got: tuple, limits, coarse: float = 0.95) -> None:
    said, m = got
    ids = [x["id"] for x in MOVES]
    check(sorted(m) == sorted(f"SM_Toy{g}_LOD{n}" for g in ("", *(f"__{i}" for i in ids)) for n in range(3)), "one mesh for what stands still and one a group, at each size", (said, [*m]))
    if len(m) != 12:
        return
    for n in range(3):
        still, lid, sleeve, pin = (m[f"SM_Toy{g}_LOD{n}"] for g in ("", "__m1", "__cover_2", "__m3"))
        check(area(still, 1.2, 1) > 0.95 and area(lid, 1.19, -1) > 0.95 * 1.44, f"LOD{n}: the stone is closed under the lid, and the lid from below", (area(still, 1.2, 1), area(lid, 1.19, -1)))
        check(area(still, 0.2, 1) > 14.9 and area(sleeve, 0.25, -1) > (0.95 if n < 2 else coarse) * 0.25, "  the plate and the sleeve are closed as well", (area(still, 0.2, 1), area(sleeve, 0.25, -1)))
        check(bool(inside(still, *CORE)) == (n < 2), "  the core that only the sleeve covers is there" if n < 2 else "  the core is a `part`, so not in LOD2", len(inside(still, *CORE)))
        check(not inside(still, *INNER) and not inside(sleeve, *PEARL), "  what its own group covers is gone")
        check(within(lid, *LID) and within(sleeve, *SLEEVE) and within(pin, (2.48, 0.23, 0.48), (2.52, 0.27, 0.52), 0.01), "  no mesh reaches into another group")
        size = [b - a for a, b in zip(ends([p for _, t in pin for p in t])[:3], ends([p for _, t in pin for p in t])[3:])]
        check(len(pin) >= 4 and min(size) > 0.02, "  the pin of 4 cm has not vanished", (len(pin), size))
        row, each = said["lods"][n], [len(x) for x in (still, lid, sleeve, pin)]
        check(row["triangles"] == sum(each) and row["mesh"] == f"SM_Toy_LOD{n}" and row["met"] == (row["triangles"] <= limits[n]) and not row.get("insideOut"), "  the limit is for all of them", (row, each))
        check([x["meshes"][n] for x in said["moving"]] == [{"level": n, "mesh": f"SM_Toy__{i}_LOD{n}", "triangles": k} for i, k in zip(ids, each[1:])], "  and each count is said", said["moving"])


def never_heavier(what: str, got: tuple) -> None:
    said, m = got
    count = {g: [len(m.get(f"SM_Toy{g}_LOD{n}", [])) for n in range(3)] for g in ("", "__m1", "__m2")}
    check(len(m) == 9 and all(a >= b > 0 for x in count.values() for a, b in zip(x, x[1:])), f"{what}: no mesh has more triangles than at the size before", (count, said))
    if len(m) == 9:
        check([x["triangles"] for x in said["lods"]] == [sum(x) for x in zip(*count.values())] and all(x["met"] and not x.get("insideOut") for x in said["lods"]), "  the sums are right and within the limits", said["lods"])
        up = [[area(m[f"SM_Toy{g}_LOD{n}"], 0.7, 1) for g in ("", "__m1")] for n in range(3)]
        low = [[area(m[f"SM_Toy{g}_LOD{n}"], 0, -1) for g in ("", "__m1")] for n in range(3)]
        check(all(v > 0.34 for x in up for v in x) and all(v > 0.95 for x in low for v in x), "  the pegs are closed at the top and the blocks from below", (up, low))


def by_hand(blender: str, d: Path) -> tuple:
    cli(blender, "back", d, "the lid higher")
    subprocess.run([blender, "-b", "--factory-startup", d / "toy.blend", "--python-expr",
                    "import bpy; o=[x for x in bpy.data.objects if x.get('part')=='lid'][0]; o.location.z += 0.5; bpy.ops.wm.save_mainfile()"], stdout=subprocess.DEVNULL)
    was = {k: (d / k).read_bytes() for k in ("game/toy_game.fbx", "game/toy_game.json", "web/toy_final.glb", "master.json", "order.json") if (d / k).is_file()}
    return was, cli(blender, "run", d), order.get(d / "order.json")


def toy(orders: Path, moving: list, **more) -> Path:
    d = new(orders, "toy", views=[], moving=moving, **more)
    write_glb(d / "toy_draft.glb", TOY, *PAINT)
    return d


def agree(d: Path, about: dict, moving: list) -> dict:
    """The FBX against the manifest; the bounds of its meshes."""
    seen = {k: ends(p) for k, (p, _) in fbx_parts(d).items()}
    check(all(m["mesh"] in seen and (m["level"] or [round(v, 3) for k in ("min", "max") for v in g["bounds"][k]] == seen[m["mesh"]]) for g in about["moving"] for m in g["meshes"]),
          "the FBX has the meshes of the manifest, each group where it says", (seen, about["moving"]))
    check([(g["id"], g["parts"]) for g in about["moving"]] == [(m["id"], m["parts"]) for m in moving], "the groups are the order's", about["moving"])
    return seen


def with_blender(t: Path, blender: str) -> None:
    test_master.BLENDER = blender
    sized, plain = toy(t / "sized", MOVES, lods=WANT), toy(t / "plain", ALL)
    lonely = [("base", "part", box((0, 0, 0), (2, 0.2, 2)), 0), ("bolt", "detail", box((0.1, 0.2, 0.1), (0.2, 0.25, 0.2)), 0), ("arm", "main", box((0.5, 0.2, 0.5), (1, 2, 1), 3), 1)]
    with ThreadPoolExecutor(3) as pool:                     # three Blenders at most
        first = pool.submit(lambda: (cli(blender, "run", sized), by_hand(blender, sized)))
        flat = pool.submit(cli, blender, "run", plain)
        got = pool.submit(made, t / "alone", "toy", TOY, TIGHT, MOVES)
        still = pool.submit(made, t / "still", "toy", TOY, TIGHT)
        none = pool.submit(made, t / "none", "toy", TOY, TIGHT, ALL)
        air = pool.submit(made, t / "air", "toy", lonely, TIGHT, [{"id": "m1", "parts": ["arm"]}])
        least = pool.submit(made, t / "least", "toy", TOY, (12, 12, 12), MOVES)
        stands = [(what, pool.submit(made, t / f"stands{i}", "toy", STANDS, limits, [{"id": "m1", "parts": ["lift"]}, {"id": "m2", "parts": ["globe"]}]))
                  for i, (what, limits) in enumerate((("limits with room", (5000, 3000, 1000)), ("limits that bind", (5000, 250, 240))))]
        long = pool.submit(made, t / "long", "toy", TOY, TIGHT, [{"id": "a" * 40, "parts": ["lid"]}])

    print("with Blender: a lid, a sleeve and a pin that move")
    toy_is_right(got.result(), TIGHT)
    print("with Blender: under limits no shape can meet")
    toy_is_right(least.result(), (12, 12, 12), 0.45)          # the sleeve is a wedge then, closed all round

    print("with Blender: solids that are lighter with their hidden sides gone")
    for what, got in stands:
        never_heavier(what, got.result())

    print("with Blender: the same toy, nothing moves")
    said, m = still.result()
    check([*m] == [f"SM_Toy_LOD{n}" for n in range(3)] and "moving" not in said, "one mesh a size", (said, [*m]))
    if m:
        check(area(m["SM_Toy_LOD0"], 1.2, 1, *STONE) < 0.05 and not inside(m["SM_Toy_LOD0"], *CORE), "what is covered is gone, as before (from afar a solid is whole again)", area(m["SM_Toy_LOD0"], 1.2, 1, *STONE))

    print("with Blender: nothing stands still")
    said, m = none.result()
    check(sorted(m) == sorted(f"SM_Toy__m{g}_LOD{n}" for g in (1, 2) for n in range(3)), "a mesh a group and no other", (said, [*m]))
    if m:
        check([x["mesh"] for x in said["lods"]] == [f"SM_Toy__m1_LOD{n}" for n in range(3)] and all(x["triangles"] == sum(len(m[f"SM_Toy__m{g}_LOD{x['level']}"]) for g in (1, 2)) for x in said["lods"]),
              "a size is named after the first group and counts both", said["lods"])
        check(all(inside(m[f"SM_Toy__m2_LOD{n}"], (2.4, 0.2, 0.4), (2.6, 0.3, 0.6)) for n in range(3)), "the pin is in each", said)

    print("with Blender: all that is `main` moves")
    said, m = air.result()
    check(len(m) == 6 and within(m.get("SM_Toy_LOD2"), (0, 0, 0), (2, 0.2, 2)), "what stands still has its next best level from afar", (said, {k: len(v) for k, v in m.items()}))

    print("with Blender: an id of 40 characters")
    said, m = long.result()
    check(f"SM_Toy__{'a' * 40}_LOD2" in m or "63" in str(said), "whole, or refused by a Blender that would cut it", (said, [*m]))

    print("with Blender: an order, all the way")
    (code, said), (was, (code2, said2), o) = first.result()
    check(code == 0, "made", said)
    if code == 0:
        (t / "one.fbx").write_bytes(was["game/toy_game.fbx"])
        (t / "one.glb").write_bytes(was["web/toy_final.glb"])
        about = json.loads(was["game/toy_game.json"])
        seen = agree(t / "one.fbx", about, MOVES)
        check(set(seen) == {x["mesh"] for x in about["lods"]} | {x["mesh"] for g in about["moving"] for x in g["meshes"]} and len(seen) == 12, "and no other", [*seen])
        check(about["triangles"] == sum(x["triangles"] for x in about["lods"]) and len(about["lods"]) == 3, "the counts are of all", about["lods"])
        check(seen["SM_Toy__m1_LOD0"] == [0.9, 1.19, -2.1, 2.1, 1.3, -0.9], "the points stay in the model's axes: no origin moved", seen["SM_Toy__m1_LOD0"])
        g, parts = read(t / "one.glb")
        check(set(parts) == {n for n, *_ in TOY} - {"inner", "pearl"} and "animations" not in g, "the web GLB has each part by its name, and no animation", [*parts])
        check(all(m.get("shared") for m in about["materials"]) and len(about["materials"]) == 2, "one set of materials", about["materials"])
    check(code == code2 == 0 and o["result"]["byHand"] and "holes" not in o["result"], "changed by hand, though the pearl was hidden from the start", said2)
    if code == code2 == 0:
        about = order.get(sized / "game" / "toy_game.json")
        seen = agree(sized / "game" / "toy_game.fbx", about, MOVES)
        check(all(abs(seen[f"SM_Toy__m1_LOD{n}"][1] - 1.7) < 0.03 and abs(seen[f"SM_Toy_LOD{n}"][4] - 1.2) < 0.03 for n in range(3)), "the lid is higher at each size, the stone is not", seen)

    print("with Blender: an order without sizes, nothing stands still")
    code, said = flat.result()
    check(code == 0, "made", said)
    if code == 0:
        about = order.get(plain / "game" / "toy_game.json")
        seen = agree(plain / "game" / "toy_game.fbx", about, ALL)
        check(set(seen) == {"SM_Toy__m1", "SM_Toy__m2"} and "lods" not in about and [[x["level"] for x in g["meshes"]] for g in about["moving"]] == [[0], [0]], "a mesh a group, level 0", (seen, about["moving"]))
        check(about["triangles"] == sum(x["triangles"] for g in about["moving"] for x in g["meshes"]) == order.get(plain / "order.json")["result"]["triangles"], "all triangles are there", about["triangles"])
        names = [n["name"] for n in glb_json(plain / "web" / "toy_final.glb")["nodes"] if "mesh" in n]
        check(len(names) == 5 and not any("__" in n for n in names), "the web GLB is by parts, without the three that their own group hides", names)


def main() -> int:
    call = order.call
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp).resolve()
        find, order.find_blender = order.find_blender, lambda given: "blender"
        without(t)
        order.call, order.find_blender = call, find
        blender = None if "--no-blender" in sys.argv else find_blender(None)
        if blender:
            with_blender(t / "real", blender)
        else:
            print("without Blender: the meshes themselves were not checked (install it, or set $BLENDER)")
    print(f"\n{test_order.count - test_order.fails}/{test_order.count}")
    return 1 if test_order.fails else 0


if __name__ == "__main__":
    sys.exit(main())
