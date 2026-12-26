#!/usr/bin/env python3
"""Take an order from Map Studio through its rounds, and make each thing go wrong that can.

    python3 tools/test_order.py             # the second half needs Blender ($BLENDER, or where export_outputs.py finds it)
    python3 tools/test_order.py --no-blender

First with stand-ins for Blender, which are quick and can fail where they are told to:

- a run ends in `review` with every file and field Map Studio reads, and the steps it shows meanwhile;
- a tool that fails, a file that is lost or a path that leaks: `failed`, a reason, the folder as it was;
- an order taken back or sent again during a run is not touched by that run;
- a blend a person changed is exported when it was sent back, kept aside when the order starts again,
  and never replaced while someone saves it;
- `pass` and `back` with their history, and when they are refused;
- order.json can be read at any moment while it is written;
- the model goes to the FBX half round, and every other file keeps the draft's axes.

Then with Blender: a round, a change by hand, `back`, another round, `pass`; a broken draft; a run that
is killed, and the one after it; and a lopsided piece whose FBX, read as it is in the file, must lie in
its colliders.
"""
from __future__ import annotations

import json
import math
import os
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import order
from export_outputs import find_blender
from test_master import box, paint, png, quad, read, write_glb

HERE = Path(__file__).resolve().parent
VIEW = {"name": "view_1", "position": [3, 2, 4], "target": [0, 0.5, 0], "fov": 45}
COLLIDER = {"kind": "box", "center": [0, 0.5, 0], "size": [1, 1, 1]}
fails = count = 0


def check(ok: bool, what: str, seen: object = "") -> None:
    global fails, count
    count += 1
    fails += not ok
    print(f"  {'ok  ' if ok else 'FAIL'} {what}" + ("" if ok else f" — {seen}"), flush=True)


def draft(path: Path) -> None:
    """A floor of 200 triangles, and a box with another one inside."""
    write_glb(path, [("floor", "main", quad((-1, 0, 1), (1, 0, 1), (1, 0, -1), (-1, 0, -1), 10, 10), 0),
                     ("post", "main", box((-0.2, 0.05, -0.2), (0.2, 1.05, 0.2), 2), 1),
                     ("core", "part", box((-0.1, 0.2, -0.1), (0.1, 0.9, 0.1)), 1)],
              [paint("painted_a", 2), paint("painted_b", 3)], [png(255, 128, 0), png(128, 128, 255), png(80, 110, 120), png(150, 60, 40)])


def new(orders: Path, name: str, **more) -> Path:
    """The folder as Map Studio leaves it."""
    d = orders / name
    d.mkdir(parents=True)
    draft(d / f"{name}_draft.glb")
    order.put(d / "order.json", {"schema": 1, "id": name, "name": "A post", "state": "waiting", "asked": "2026-12-26T09:00:00+0700",
                                 "quality": "normal", "target": None, "round": 0, "views": [VIEW], "colliders": [COLLIDER],
                                 "history": [{"at": "2026-12-26T09:00:00+0700", "what": "ordered", "by": "user"}], **more})
    return d


def folder(d: Path) -> dict:
    return {f.relative_to(d).as_posix(): order.sha1(f) for f in d.rglob("*") if f.is_file() and f.name != "order.json"}


def spin(v, q) -> tuple:
    """v turned by the quaternion x y z w."""
    (a, b, c), (x, y, z, w) = v, q
    t = (2 * (y * c - z * b), 2 * (z * a - x * c), 2 * (x * b - y * a))
    return a + w * t[0] + y * t[2] - z * t[1], b + w * t[1] + z * t[0] - x * t[2], c + w * t[2] + x * t[1] - y * t[0]


def placed(node: dict, p) -> tuple:
    """Where a glTF node puts the point p."""
    if "matrix" in node:
        m = node["matrix"]
        return tuple(sum(m[4 * k + i] * v for k, v in enumerate((*p, 1))) for i in range(3))
    q = spin([a * b for a, b in zip(p, node.get("scale", (1, 1, 1)))], node.get("rotation", (0, 0, 0, 1)))
    return tuple(a + b for a, b in zip(q, node.get("translation", (0, 0, 0))))


def fbx_nodes(b: bytes) -> list:
    """A binary FBX as (name, properties, children), read here and not by the tool that wrote it."""
    head = "<QQQB" if struct.unpack_from("<I", b, 23)[0] >= 7500 else "<IIIB"

    def value(p: int) -> tuple:
        k, p = chr(b[p]), p + 1
        if k in "SR":
            n = struct.unpack_from("<I", b, p)[0]
            return b[p + 4:p + 4 + n], p + 4 + n
        if k in "fdlib":
            n, packed, size = struct.unpack_from("<III", b, p)
            raw = b[p + 12:p + 12 + size]
            return struct.unpack(f"<{n}{k.replace('l', 'q')}", zlib.decompress(raw) if packed else raw), p + 12 + size
        f = "<" + {"C": "b", "B": "b", "Y": "h", "I": "i", "F": "f", "D": "d", "L": "q"}[k]
        return struct.unpack_from(f, b, p)[0], p + struct.calcsize(f)

    def many(p: int, end: int) -> list:
        out = []
        while p < end:
            stop, n, _, k = struct.unpack_from(head, b, p)
            if not stop:
                break
            p += struct.calcsize(head)
            name, p, props = b[p:p + k].decode(), p + k, []
            for _ in range(n):
                v, p = value(p)
                props.append(v)
            out.append((name, props, many(p, stop)))
            p = stop
        return out
    return many(27, len(b))


def fbx_parts(path: Path) -> dict:
    """Each mesh of the FBX: its corners where Unity has them, relative to the file's pivot, and its volume
    (above 0: the faces look outward). Unity takes (-x, y, z) of a file with Y up and Z to the front."""
    def under(node, name):
        return [c for c in node[2] if c[0] == name]

    def settings(node):
        return {c[1][0].decode(): c[1][4:] for p in under(node, "Properties70") for c in p[2]}
    top = {n[0]: n for n in fbx_nodes(path.read_bytes())}
    axes = settings(top["GlobalSettings"])
    if [axes[k][0] for k in ("UpAxis", "UpAxisSign", "FrontAxis", "FrontAxisSign", "CoordAxis", "CoordAxisSign")] != [1, 1, 2, 1, 0, 1]:
        raise ValueError(f"other axes: {axes}")
    models, shapes = ({n[1][0]: n for n in under(top["Objects"], k)} for k in ("Model", "Geometry"))
    links = [c[1][1:3] for c in under(top["Connections"], "C")]
    out = {}
    for shape, at in links:
        if shape not in shapes or at not in models:
            continue
        name = models[at][1][1].split(b"\0")[0].decode()
        v = under(shapes[shape], "Vertices")[0][1][0]
        points = [v[i:i + 3] for i in range(0, len(v), 3)]
        while at in models:
            s = settings(models[at])
            if any(any(s.get(k, ())) for k in ("PreRotation", "PostRotation", "GeometricTranslation", "GeometricRotation")):
                raise ValueError(f"{name}: a transform this does not read")
            size, move = s.get("Lcl Scaling", (1, 1, 1)), s.get("Lcl Translation", (0, 0, 0))
            points = [[a * b for a, b in zip(p, size)] for p in points]
            for k, angle in enumerate(s.get("Lcl Rotation", (0, 0, 0))):
                half = math.radians(angle) / 2
                points = [spin(p, [math.sin(half) * (i == k) for i in range(3)] + [math.cos(half)]) for p in points]
            points = [[a + b for a, b in zip(p, move)] for p in points]
            at = next((b for a, b in links if a == at and (b in models or b == 0)), 0)
        points = [[c * axes["UnitScaleFactor"][0] / 100 for c in p] for p in points]
        volume, face = 0.0, []
        for i in under(shapes[shape], "PolygonVertexIndex")[0][1][0]:
            face.append(points[i if i >= 0 else ~i])
            if i < 0:
                for (a, b, c), (d, e, f), (g, h, k) in ((face[0], *face[n:n + 2]) for n in range(1, len(face) - 1)):
                    volume += (a * (e * k - f * h) + b * (f * g - d * k) + c * (d * h - e * g)) / 6
                face = []
        out[name] = [(-x, y, z) for x, y, z in points], volume
    return out


# ------------------------------------------------------------------ without Blender

class Tools:
    """In the place of order.call: what each tool leaves behind, and `trouble` before it returns."""

    def __init__(self, **trouble):
        self.trouble, self.asked, self.steps, self.d = trouble, [], [], None

    def __call__(self, cmd: list, end: str, what: str) -> dict:
        cmd = [str(c) for c in cmd]
        do = "files" if "export_outputs.py" in what else "pictures" if "pictures" in cmd else "export" if "export" in cmd else "make"
        out = Path(cmd[2]) if do == "files" else Path(cmd[cmd.index("pictures") + 3]).parent if do == "pictures" else Path(cmd[cmd.index(do) + 2])
        name = out.name
        self.d = out.parent.parent
        self.asked.append((do, cmd))
        self.steps.append(order.get(self.d / "order.json").get("step"))
        said = {"make": self.make, "export": self.make, "files": self.files, "pictures": self.pictures}[do](out, name, do)
        if do in self.trouble:
            said = self.trouble[do](out, said) or said
        return said

    def make(self, out: Path, name: str, do: str) -> dict:
        (out / "web").mkdir(parents=True)
        write_glb(out / "web" / f"{name}_final.glb", [("post", "main", box((0, 0, 0), (1, 1, 1)), 0)], [{"name": "M_Red"}, {"name": "M_New"}])
        (out / f"{name}_original.glb").write_bytes((out / "web" / f"{name}_final.glb").read_bytes())
        if do == "make":
            (out / f"{name}.blend").write_text("a blend " + str(time.time_ns()))
            (out / "textures").mkdir()
            (out / "textures" / "T_New_BaseColor.png").write_bytes(png(1, 2, 3))
        (out / "materials").mkdir()
        (out / "materials" / "T_New_BaseColor.png").write_bytes(png(1, 2, 3))
        (out / "materials" / "new.json").write_text(json.dumps([{"name": "New", "maps": {"BaseColor": "T_New_BaseColor.png"}}]
                                                               if not order.known(self.d.parent / "materials") else []))
        return {"schema": 1, "name": name, "before": 240, "after": 12, "hidden": 12, "tolerance": 0.004, "farthest": 0.001, "materials_before": 2,
                "materials": 2, "materials_shared": ["Red"], "materials_new": ["New"], "parts": [{"part": "post", "waves": [100, 12], "note": "10 cm waves"}]}

    def files(self, out: Path, name: str, do: str) -> dict:
        self.given = (out / f"{name}_original.glb").read_bytes()
        (out / "game" / "Textures").mkdir(parents=True)
        (out / "game" / "Textures" / "T_New_BaseColor.png").write_bytes(png(1, 2, 3))
        (out / "game" / f"{name}_game.fbx").write_bytes(b"an FBX")
        (out / "game" / f"{name}_game.json").write_text(json.dumps({"triangles": 12, "bounds": {"min": [0, 0, 0], "max": [1, 1, 1]},
                                                                    "materials": [{"name": "M_Red"}, {"name": "M_New"}, {"name": "M_Own"}]}))
        (out / f"{name}_log.md").write_text("## Outputs\n- game\n")
        return {"ok": True}

    def pictures(self, out: Path, name: str, do: str) -> dict:
        (out / "review").mkdir()
        for k in ("before", "after"):
            (out / "review" / f"view_1_{k}.jpg").write_bytes(k.encode())
        return {"pictures": [{"name": "view_1", "before": "review/view_1_before.jpg", "after": "review/view_1_after.jpg", "changed": 0.1}]}


def go(d: Path, tools: Tools) -> str:
    """One `run`; what it says, or FAILED and why."""
    order.call = tools
    try:
        return order.run(order.Order(d), None)
    except RuntimeError as e:
        return f"FAILED {e}"


def word(do, d: Path, *note) -> str:
    try:
        return do(order.Order(d), *note)
    except RuntimeError as e:
        return f"FAILED {e}"


def without(t: Path) -> None:
    real, find = order.call, order.find_blender
    order.find_blender = lambda given: "blender"
    state = lambda d: order.get(d / "order.json")

    print("a round")
    d, tools = new(t / "a", "post"), Tools()
    (t / "a" / "materials").mkdir()
    before = state(d)
    said, o = go(d, tools), state(d)
    check(said.startswith("post: 240 -> 12 triangles"), "run says what it did in one line", said)
    check([(s["n"], s["of"], s["what"], s["pid"]) for s in tools.steps] ==
          [(1, 3, "master", os.getpid()), (2, 3, "files and pictures", os.getpid()), (2, 3, "files and pictures", os.getpid())], "the steps Map Studio shows", tools.steps)
    check(o["state"] == "review" and o["round"] == 1 and "step" not in o and "error" not in o, "it waits for a look, round 1", o)
    r = o["result"]
    check(set(r) == {"triangles", "before", "materials", "materialsBefore", "shared", "bytes", "sha1", "light", "unity", "textures", "moved",
                     "byHand", "waves", "pictures"}, "the result has every field", sorted(r))
    check((d / r["light"]).stat().st_size == r["bytes"] and order.sha1(d / r["light"]) == r["sha1"], "size and sum are the file's", r)
    check(r["waves"] == [{"part": "post", "length": 100, "height": 12}] and r["textures"] == 1 and r["byHand"] is False, "waves, textures, by hand", r)
    check(all(o[k] == before[k] for k in ("schema", "id", "name", "asked", "quality", "target", "views", "colliders")), "what Map Studio wrote is as it was", o)
    check([(h["what"], h["by"]) for h in o["history"]] == [("ordered", "user"), ("made", "kiln")], "the history", o["history"])
    files = {"post_draft.glb", "post_original.glb", "post.blend", "post_log.md", "master.json", "web/post_final.glb", "game/post_game.fbx", "game/post_game.json",
             "game/Textures/T_New_BaseColor.png", "review/view_1_before.jpg", "review/view_1_after.jpg", "textures/T_New_BaseColor.png"}
    check(set(folder(d)) == files, "these files and no others", set(folder(d)) ^ files)
    unity = order.get(d / "game" / "post_game.json")
    check(unity["colliders"] == [COLLIDER] and [m.get("shared") for m in unity["materials"]] == [None, True, None], "colliders and shared materials for Unity", unity)
    whole = (d / "post_original.glb").read_bytes()
    check(whole == (d / "web" / "post_final.glb").read_bytes() and tools.given == order.turned(whole) != whole, "only the FBX is made from the turned model", len(whole))
    lib = t / "a" / "materials"
    check([m["name"] for m in order.known(lib)] == ["New"] and (lib / "T_New_BaseColor.png").is_file(), "the new material is in the library", list(lib.iterdir()))
    text = (d / "post_log.md").read_text(encoding="utf-8")
    check("round 1" in text and "240 -> 12" in text and "10 cm waves" in text and str(t) not in text, "the log", text)
    seen = []
    for q in ("high", "normal", "light"):
        x, tools = new(t / f"q_{q}", "post", quality=q, target=5, **({"keepWaves": True} if q == "high" else {})), Tools()
        go(x, tools)
        cmd = tools.asked[0][1]
        seen.append((cmd[cmd.index("--tolerance") + 1], "--keep-waves" in cmd, cmd[cmd.index("--target") + 1]))
    check(seen == [("0.002", True, "5"), ("0.004", False, "5"), ("0.012", False, "5")], "quality, target and keepWaves reach the master", seen)

    print("half a turn for Unity")
    s = math.sqrt(0.5)
    tops = [{}, {"translation": [1, 2, 3], "rotation": [s, 0, 0, s], "scale": [2, 1, 3]}, {"rotation": [0.5, 0.5, 0.5, 0.5]},
            {"matrix": [0, 2, 0, 0, -1, 0, 0, 0, 0, 0, 3, 0, 4, 5, 6, 1]}]
    j = json.dumps({"scenes": [{"nodes": [0, 1, 2, 3]}], "nodes": [{**n, "name": "ก", "children": [4 + i]} for i, n in enumerate(tops)]
                    + [{"translation": [7, 8, 9]}] * 4}, ensure_ascii=False).encode()
    j += b" " * (-len(j) % 4)
    glb = struct.pack("<4sII", b"glTF", 2, 28 + len(j)) + struct.pack("<I4s", len(j), b"JSON") + j + struct.pack("<I4s", 0, b"BIN\0")
    now = order.turned(glb)
    n = struct.unpack_from("<I", now, 12)[0]
    g = json.loads(now[20:20 + n])["nodes"]
    p = (1, 20, 300)
    far = max(abs(a - b) for old, new_ in zip(tops, g) for (x, y, z) in [placed(old, p)] for a, b in zip(placed(new_, p), (-x, y, -z)))
    check(far < 1e-9 and g[4:] == [{"translation": [7, 8, 9]}] * 4, "a top node with any transform turns about the pivot, its children stay", (far, g))
    check(struct.unpack_from("<I", now, 8)[0] == len(now) and n % 4 == 0 and now[20 + n:] == glb[20 + len(j):], "still a GLB, the same meshes in it", len(now))

    print("pass and back")
    x = new(t / "b", "post")
    check("not waiting for a look: it is waiting" in word(order.passed, x), "a waiting one cannot pass", word(order.passed, x))
    check("cannot be sent back" in word(order.back, x, ""), "nor go back", word(order.back, x, ""))
    go(x, Tools())
    word(order.back, x, "the post is too thin")
    o = state(x)
    check(o["state"] == "back" and o["history"][-1] == {"at": o["history"][-1]["at"], "what": "sent back", "by": "user", "note": "the post is too thin"},
          "sent back with a note", o)
    word(order.passed, x)
    o = state(x)
    check(o["state"] == "passed" and o["history"][-1]["what"] == "passed" and o["history"][-1]["by"] == "user", "passed", o)
    word(order.back, x, "")
    check("note" not in state(x)["history"][-1], "back without a note has none", state(x)["history"][-1])
    (x / "web" / "post_final.glb").write_bytes(b"another file")
    check("not the one that was made" in word(order.passed, x) and state(x)["state"] == "back", "a file that was swapped does not pass", word(order.passed, x))
    (x / "game" / "post_game.json").unlink()
    check("missing" in word(order.passed, x), "nor one without its Unity files", word(order.passed, x))

    print("a blend a person changed")
    word(order.back, d, "wider")
    (d / "post.blend").write_text("changed by hand")
    tools = Tools()
    go(d, tools)
    o = state(d)
    check(tools.asked[0][0] == "export" and (d / "post.blend").read_text() == "changed by hand", "sent back: exported, and the blend is as it was", tools.asked[0])
    check(o["round"] == 2 and o["result"]["byHand"] is True and "byHand" not in o, "round 2, by hand", o)
    check((d / "textures" / "T_New_BaseColor.png").is_file(), "its textures stay", folder(d))
    word(order.back, d, "")
    tools = Tools()
    go(d, tools)
    check(tools.asked[0][0] == "make" and state(d)["result"]["byHand"] is False, "not changed since: made from the draft", tools.asked[0])
    (d / "post.blend").write_text("changed by hand again")
    o = state(d)
    o.pop("result")
    order.put(d / "order.json", {**o, "state": "waiting", "asked": "2026-12-26T10:00:00+0700"})
    tools = Tools()
    go(d, tools)
    check(tools.asked[0][0] == "make" and (d / "post_edited_3.blend").read_text() == "changed by hand again", "ordered again: from the draft, the changed one is kept", folder(d))
    was = folder(d)
    said = go(d, Tools(pictures=lambda out, s: (d / "post.blend").write_text("saved just now") and None))
    check("was saved while this ran" in said and {k for k, v in folder(d).items() if was.get(k) != v} == {"post.blend"}
          and (d / "post.blend").read_text() == "saved just now", "saved during the run: not replaced", said)

    print("what goes wrong")

    def boom(what):
        def f(*_):
            raise RuntimeError(what)
        return f

    def wrong(name: str, why: str, tools: Tools, what: str) -> None:
        """An order with a finished round; the next one fails. The files must be those of the finished one."""
        x = new(t / name, "post")
        go(x, Tools())
        word(order.back, x, "")
        was, lib = folder(x), folder(t / name / "materials")
        said, o = go(x, tools), state(x)
        check(said.startswith("FAILED ") and why in said and o["state"] == "failed" and why in o["error"] and "result" not in o and "step" not in o, what, (said, o))
        check(folder(x) == was and folder(t / name / "materials") == lib, "  and the folder is as it was", set(folder(x).items()) ^ set(was.items()))
        go(x, Tools())
        o = state(x)
        check(o["state"] == "review" and "error" not in o and o["round"] == 2, "  and the next run works", o)

    wrong("w1", "no surface", Tools(make=boom("no surface")), "the master fails")
    wrong("w2", "no room", Tools(files=lambda out, s: {"ok": False, "error": "no room"}), "the files for Unity fail")
    wrong("w3", "no picture review/view_1_after.jpg", Tools(pictures=lambda out, s: (out / "review" / "view_1_after.jpg").unlink()), "a picture is missing")
    wrong("w4", "do not agree", Tools(make=lambda out, s: {**s, "after": 11}), "the counts do not agree")
    wrong("w5", "post_game.fbx holds a path", Tools(files=lambda out, s: (out / "game" / "post_game.fbx").write_bytes(b"x" + str(out.parent.parent).encode("utf-16-le")) and None),
          "a path of this computer in the FBX")
    wrong("w6", "same material", Tools(files=lambda out, s: (out / "materials" / "new.json").write_text(json.dumps([{"name": "New", "maps": {}}])) and None),
          "a new material whose name was taken meanwhile")

    replace, n = order.os.replace, [0]

    def once(a, b):                                         # moving the files stops half way
        n[0] += Path(b).name == "review" and ".work" not in str(b)
        if n[0] == 1 and Path(b).name == "review":
            n[0] += 1
            raise OSError("the disk is full")
        replace(a, b)
    order.os.replace = once
    try:
        n[0] = -1                                           # the first round's own move goes through
        wrong("w7", "the disk is full", Tools(), "the files cannot all be moved")
    finally:
        order.os.replace = replace

    x = new(t / "c", "post")
    (x / "post_draft.glb").unlink()
    check("no post_draft.glb" in go(x, Tools()) and state(x)["state"] == "failed", "no draft", state(x))
    x = new(t / "d", "post")
    order.find_blender = lambda given: None
    check("Blender not found" in go(x, Tools()) and state(x)["state"] == "failed" and set(folder(x)) == {"post_draft.glb"}, "no Blender", state(x))
    order.find_blender = lambda given: "blender"
    x = new(t / "e", "post", state="working", step={"n": 1, "of": 3, "what": "master", "at": "", "pid": os.getpid()})
    check("being made already" in go(x, Tools()) and state(x)["state"] == "working", "two runs at once: the second does not start", state(x))
    (x / "order.json").write_text("{", encoding="utf-8")
    check("cannot be read" in go_new(x), "an order.json that is cut off", go_new(x))
    check("no order.json" in go_new(t / "nothing"), "no order", go_new(t / "nothing"))
    os.rename(new(t / "f", "post"), t / "f" / "other")
    check("its folder is other" in go_new(t / "f" / "other"), "an order in another one's folder", go_new(t / "f" / "other"))

    print("taken back or sent again during a run")
    x = new(t / "g", "post")
    said = go(x, Tools(make=lambda out, s: os.replace(x / "order.json", x / "order_cancelled.json")))
    check("taken back" in said and not (x / "order.json").exists() and set(folder(x)) == {"post_draft.glb", "order_cancelled.json"}, "taken back: no order comes back, no files", folder(x))
    x = new(t / "h", "post")
    again = {**state(x), "asked": "2026-12-26T11:00:00+0700"}
    said = go(x, Tools(files=lambda out, s: order.put(x / "order.json", again)))
    check("sent again" in said and state(x) == again and set(folder(x)) == {"post_draft.glb"}, "sent again: the new order is as Map Studio wrote it", state(x))

    print("read while it is written")
    x, bad, stop = new(t / "i", "post"), [], threading.Event()

    def reader():
        while not stop.is_set():
            try:
                json.loads((x / "order.json").read_text(encoding="utf-8"))
            except PermissionError:
                pass                                        # Windows, for the moment of the swap; a reader tries again
            except (OSError, ValueError) as e:
                bad.append(repr(e))
            time.sleep(0.001)
    readers = [threading.Thread(target=reader) for _ in range(3)]
    for r in readers:
        r.start()
    try:
        it = order.Order(x)
        for i in range(200):
            it.o["round"] = i
            it.o["name"] = "ก" * (i * 20)
            it.save()
    finally:
        stop.set()
        for r in readers:
            r.join()
    check(not bad and state(x)["round"] == 199 and sorted(f.name for f in x.iterdir()) == ["order.json", "post_draft.glb"], "never half of it, and nothing left over", bad[:3])
    order.call, order.find_blender = real, find


def go_new(d: Path) -> str:
    """As the command line does it: also what is wrong with the folder is one FAILED line."""
    p = subprocess.run([sys.executable, HERE / "order.py", "run", d], capture_output=True, encoding="utf-8", timeout=60)
    return p.stdout if p.returncode == 1 else f"exit {p.returncode}"


# ------------------------------------------------------------------ with it

def cli(blender: str, *args) -> tuple[int, str]:
    p = subprocess.run([sys.executable, HERE / "order.py", *map(str, args)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       env={**os.environ, "BLENDER": blender}, encoding="utf-8", timeout=600)
    return p.returncode, p.stdout.strip()


def killed(blender: str, d: Path) -> tuple:
    p = subprocess.Popen([sys.executable, HERE / "order.py", "run", d], stdout=subprocess.DEVNULL, env={**os.environ, "BLENDER": blender},
                         start_new_session=os.name != "nt")
    end = time.time() + 120
    while order.get(d / "order.json").get("step", {}).get("n") != 2 and p.poll() is None and time.time() < end:
        time.sleep(0.05)
    if os.name == "nt":                                     # with its Blender, as Map Studio does it
        subprocess.run(["taskkill", "/pid", str(p.pid), "/t", "/f"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        os.killpg(p.pid, signal.SIGKILL)
    p.wait()
    time.sleep(0.5)
    o, left = order.get(d / "order.json"), {k for k in folder(d) if not k.startswith(".work/")}
    return o, left, order.alive(o["step"]["pid"]) if "step" in o else None, cli(blender, "run", d), order.get(d / "order.json"), (d / ".work").exists()


def wedge(lo, hi) -> list:
    """High at lo's x, down to nothing at hi's."""
    (x, y, z), (X, Y, Z) = lo, hi
    return [((x, y, Z), (X, y, Z), (x, Y, Z)), ((X, y, z), (x, y, z), (x, Y, z)), *quad((x, y, z), (X, y, z), (X, y, Z), (x, y, Z)),
            *quad((X, y, Z), (X, y, z), (x, Y, z), (x, Y, Z)), *quad((x, y, z), (x, y, Z), (x, Y, Z), (x, Y, z))]


# A pivot at the corner of a slab, a ramp and a pin on it: no two sides are alike. GLB axes; a volume for each.
LOPSIDED = {"slab": ("main", box, (0, -0.2, -3), (4, 0, 0), 2.4), "ramp": ("part", wedge, (2.5, 0.05, -0.9), (3.7, 0.65, -0.4), 0.18),
            "pin": ("detail", box, (0.3, 0.05, -2.8), (0.5, 1.05, -2.5), 0.06)}


def lopsided(orders: Path) -> Path:
    """The order for it, with a collider for each part as Map Studio writes them: in Unity's axes, z the other way."""
    d = new(orders, "piece", colliders=[{"type": "box", "center": [(a + b) / 2 * k for a, b, k in zip(lo, hi, (1, 1, -1))],
                                        "size": [b - a for a, b in zip(lo, hi)]} for _, _, lo, hi, _ in LOPSIDED.values()])
    write_glb(d / "piece_draft.glb", [(name, level, shape(lo, hi), 0) for name, (level, shape, lo, hi, _) in LOPSIDED.items()],
              [paint("painted_a", 2)], [png(255, 128, 0), png(128, 128, 255), png(80, 110, 120)])
    return d


def lies_right(d: Path) -> None:
    unity = order.get(d / "game" / "piece_game.json")
    seen = fbx_parts(d / "game" / "piece_game.fbx")
    ends = lambda points: [f(p[k] for p in points) for f in (min, max) for k in range(3)]
    near = lambda a, b: len(a) == len(b) and all(abs(x - y) < 1e-4 for x, y in zip(a, b))
    solids = [[c + s * w / 2 for s in (-1, 1) for c, w in zip(q["center"], q["size"])] for q in unity["colliders"]]
    check(len(seen) == len(solids) == 3, "three meshes, three colliders", (list(seen), solids))
    for (name, (_, shape, lo, hi, volume)), solid in zip(LOPSIDED.items(), solids):
        points, v = next((x for k, x in seen.items() if k.lower().startswith(f"sm_piece_{name}")), ([(0, 0, 0)], 0))
        check(near(ends(points), solid), f"{name}: on the side of the pivot where its collider is", (ends(points), solid))
        want = {(x, y, -z) for t in shape(lo, hi) for x, y, z in t}
        check(all(min(math.dist(p, q) for q in points) < 1e-4 for p in want) and abs(v - volume) < 1e-3, f"{name}: turned, not mirrored", (v, sorted(points)))
    every = ends([p for points, _ in seen.values() for p in points])
    check(near(every, unity["bounds"]["min"] + unity["bounds"]["max"]), "the manifest's bounds are the FBX's", (every, unity["bounds"]))
    parts = read(d / "piece_original.glb")[1]
    check(all(near(ends(parts[k]), [*lo, *hi]) for k, (_, _, lo, hi, _) in LOPSIDED.items()), "the GLB has the draft's axes still", {k: ends(p) for k, p in parts.items()})


def with_blender(t: Path, blender: str) -> None:
    d, bad, cut = new(t / "one", "post"), new(t / "two", "post"), new(t / "three", "post")
    (bad / "post_draft.glb").write_bytes((d / "post_draft.glb").read_bytes()[:900])
    with ThreadPoolExecutor(2) as pool:
        kill = pool.submit(killed, blender, cut)
        broken = pool.submit(cli, blender, "run", bad)
        slab = lopsided(t / "four")
        side = pool.submit(cli, blender, "run", slab)
        code, said = cli(blender, "run", d)
        o = order.get(d / "order.json")
        print("with Blender: a round")
        check(code == 0 and o["state"] == "review" and "\n" not in said, "it waits for a look", (said, o))
        if o["state"] != "review":
            return
        r = o["result"]
        check((r["before"], r["triangles"], r["materials"]) == (260, 14, 2), "260 triangles become 14", r)
        want = {"web/post_final.glb", "game/post_game.fbx", "game/post_game.json", "master.json", "post.blend", "post_log.md",
                *(f"review/{k}" for p in r["pictures"] for k in (Path(p["before"]).name, Path(p["after"]).name))}
        check(want <= set(folder(d)) and all((d / k).stat().st_size for k in want) and len(r["pictures"]) >= 2, "all the files", want - set(folder(d)))
        check(any("view_1" in p["before"] for p in r["pictures"]) and all(p["changed"] < 1 for p in r["pictures"]), "Map Studio's view is there, and nothing looks different", r["pictures"])
        unity = order.get(d / "game" / "post_game.json")
        check(unity["triangles"] == 14 and all(m.get("shared") for m in unity["materials"]) and unity["colliders"] == [COLLIDER], "the Unity manifest", unity)
        check(len(order.known(t / "one" / "materials")) == 2, "both materials are in the library", order.known(t / "one" / "materials"))

        print("with Blender: changed by hand, sent back, made again, passed")
        cli(blender, "back", d, "the post is too low")
        p = subprocess.run([blender, "-b", "--factory-startup", d / "post.blend", "--python-expr",
                            "import bpy; o=[x for x in bpy.data.objects if x.get('part')=='post'][0]; o.location.z += 0.5; bpy.ops.wm.save_mainfile()"], stdout=subprocess.DEVNULL)
        hand = order.sha1(d / "post.blend")
        code, said = cli(blender, "run", d)
        o = order.get(d / "order.json")
        check(p.returncode == 0 and code == 0 and o["state"] == "review" and o["round"] == 2 and o["result"]["byHand"], "round 2, by hand", (said, o))
        top = max(p[1] for p in read(d / "web" / "post_final.glb")[1]["post"])
        check(order.sha1(d / "post.blend") == hand and abs(top - 1.55) < 1e-4, "the change is in the files, and the blend is still that one", top)
        code, said = cli(blender, "pass", d)
        o = order.get(d / "order.json")
        check(code == 0 and o["state"] == "passed" and [h["what"] for h in o["history"]] == ["ordered", "made", "sent back", "made", "passed"], "passed, all of it in the history", (said, o))

        print("with Blender: a broken draft, and a run that is killed")
        code, said = broken.result()
        o = order.get(bad / "order.json")
        check(code == 1 and said.startswith("FAILED ") and "\n" not in said and o["state"] == "failed" and o["error"] in said and set(folder(bad)) == {"post_draft.glb"}, f"broken: {said}", o)
        o, left, lives, (code, said), after, work = kill.result()
        check(o["state"] == "working" and not lives and "result" not in o and left == {"post_draft.glb"}, "killed: not finished, and no file says it is", (o, left))
        check(code == 0 and after["state"] == "review" and not work, "the next run cleans up and works", (said, after))

        print("with Blender: a lopsided piece, its FBX against its colliders")
        code, said = side.result()
        check(code == 0, "made", said)
        if code == 0:
            lies_right(slab)


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp).resolve()
        without(t)
        blender = None if "--no-blender" in sys.argv else find_blender(None)
        if blender:
            with_blender(t / "real", blender)
        else:
            print("without Blender: the full trip was not checked (install it, or set $BLENDER)")
    print(f"\n{count - fails}/{count}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
