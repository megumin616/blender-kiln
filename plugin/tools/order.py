#!/usr/bin/env python3
"""An order from Map Studio: a map piece's draft in, its optimized master and Unity files out.

    python3 tools/order.py run  <orders>/<id> [--blender PATH]
    python3 tools/order.py pass <orders>/<id>
    python3 tools/order.py back <orders>/<id> [note]

Map Studio writes <orders>/<id>/order.json and <id>_draft.glb, runs this and shows what the order says
meanwhile. The file, its states and the folder are described in references/orders.md.

`run` works in <id>/.work and moves the files into place only once all of them are made and checked;
the order says `review` after that, last of all. A run that fails says `failed` and why, and leaves the
folder as it was. A run that is killed leaves the order `working` with the number of a process that is
gone: that, too, is never a finished one, and the next run cleans up.

A blend that a person changed is not made again from the draft: an order that was sent `back` (or one
that waits for a look) is exported from it. Only a new order starts from the draft, and then that blend
is kept as <id>_edited_<round>.blend.

Prints one line. `FAILED <reason>` and exit 1 when it did not work.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import struct
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from export_outputs import find_blender, glb_json                          # noqa: E402

TOLERANCE = {"high": 0.002, "normal": 0.004, "light": 0.012}                # metres a surface may move
STEPS = ("master", "files and pictures", "log")                             # Map Studio knows these names
FOLDERS = ("web", "game", "review", "textures")                             # a run fills these; what else is in them stays
OURS = re.compile(r"web/[^/]+_final\.glb|game/[^/]+_game\.(fbx|json)|game/Textures/.+|review/[^/]+_(before|after)\.jpg|textures/T_[^/]+")
now = lambda: time.strftime("%Y-%m-%dT%H:%M:%S%z")


class Gone(Exception):
    """The order was cancelled or sent again while this run worked on it."""


# ------------------------------------------------------------------ files another program reads

def patient(do, *a):
    """On Windows a file cannot be replaced while someone reads it; Map Studio reads for a moment only."""
    end = time.monotonic() + 5
    while True:
        try:
            return do(*a)
        except PermissionError:
            if time.monotonic() > end:
                raise
            time.sleep(0.02)


def write(path: Path, text: str) -> None:
    beside = path.with_name(f".{path.name}.{os.getpid()}")
    beside.write_text(text, encoding="utf-8", newline="\n")
    try:
        patient(os.replace, beside, path)
    finally:
        beside.unlink(missing_ok=True)


def put(path: Path, what: dict) -> None:
    write(path, json.dumps(what, indent=1, ensure_ascii=False) + "\n")


def get(path: Path) -> dict:
    return json.loads(patient(lambda: path.read_text(encoding="utf-8")))


def sha1(path: Path) -> str:
    return hashlib.sha1(path.read_bytes()).hexdigest()


def alive(pid) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            pass
        return True
    import ctypes                                           # os.kill(pid, 0) ends the process on Windows
    k = ctypes.windll.kernel32
    k.OpenProcess.restype, k.OpenProcess.argtypes = ctypes.c_void_p, (ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong)
    k.WaitForSingleObject.argtypes, k.CloseHandle.argtypes = (ctypes.c_void_p, ctypes.c_ulong), (ctypes.c_void_p,)
    h = k.OpenProcess(0x100000, 0, pid)                     # SYNCHRONIZE
    if not h:
        return k.GetLastError() == 5                        # there, and somebody else's
    try:
        return k.WaitForSingleObject(h, 0) == 0x102         # WAIT_TIMEOUT: still running
    finally:
        k.CloseHandle(h)


# ------------------------------------------------------------------ the order

class Order:
    def __init__(self, folder: Path):
        self.dir, self.path = folder, folder / "order.json"
        if not self.path.is_file():
            raise RuntimeError(f"no order.json in {folder.name}")
        try:
            self.o = get(self.path)
        except ValueError:
            raise RuntimeError("order.json cannot be read")
        self.id = self.o.get("id")
        if self.id != folder.name:
            raise RuntimeError(f"the order is for {self.id}, its folder is {folder.name}")

    def save(self) -> None:
        put(self.path, self.o)

    def mine(self) -> None:
        """Map Studio may have taken the order back, or sent it again, since this run began."""
        try:
            there = get(self.path)
        except (OSError, ValueError):
            raise Gone("the order was taken back")
        if there.get("asked") != self.o.get("asked") or (there.get("step") or {}).get("pid") != os.getpid():
            raise Gone("the order was changed while it was being made")

    def step(self, n: int, first: bool = False) -> None:
        if not first:
            self.mine()
        self.o["step"] = {"n": n, "of": len(STEPS), "what": STEPS[n - 1], "at": now(), "pid": os.getpid()}
        self.save()

    def note(self, what: str, by: str, **more) -> None:
        self.o.setdefault("history", []).append({"at": now(), "what": what, "by": by, **more})


def edited(d: Path, name: str) -> bool:
    """The blend is not the one the last run wrote. An older master.json does not say: then it may be."""
    blend, last = d / f"{name}.blend", d / "master.json"
    if not blend.is_file():
        return False
    try:
        return get(last).get("blend") != sha1(blend)
    except (OSError, ValueError):
        return True


# ------------------------------------------------------------------ run

def call(cmd: list, end: str, what: str) -> dict:
    """Runs a tool that prints its result, as JSON, on a line that starts with `end`."""
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    p = subprocess.Popen([str(c) for c in cmd], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         env=env, encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        said = p.communicate(timeout=3600)[0]
    except BaseException as e:                              # never leave a Blender behind
        p.kill()
        p.communicate()
        if isinstance(e, subprocess.TimeoutExpired):
            raise RuntimeError(f"{what} took more than an hour")
        raise
    lines = said.splitlines()
    failed = next((l[7:] for l in lines if l.startswith("FAILED ")), None)
    got = next((l[l.index("{"):] for l in reversed(lines) if l.startswith(end)), None)
    if failed or got is None:
        raise RuntimeError(failed or f"{what} stopped without a result (exit {p.returncode})")
    return json.loads(got)


def run(order: Order, given: str | None) -> str:
    o, d, name = order.o, order.dir, order.id
    if o.get("state") == "working" and alive((o.get("step") or {}).get("pid")):
        raise RuntimeError("this order is being made already")
    by_hand = edited(d, name) and (o.get("byHand") or o.get("state") in ("review", "back", "passed"))
    o["state"] = "working"
    for k in ("error", "result", "byHand"):
        o.pop(k, None)
    if by_hand:
        o["byHand"] = True                                  # a run that is cut off goes on from the blend, not the draft
    order.step(1, first=True)
    work = d / ".work"
    try:
        back_in_place(d, work / "old")                      # a run that was killed while it moved the files
        shutil.rmtree(work, ignore_errors=True)
        made = make(order, work / name, given, by_hand)
        order.mine()
        o.pop("step")
        o.pop("byHand", None)
        o.pop("tries", None)
        o["state"], o["round"], o["result"] = "review", o.get("round", 0) + 1, made
        order.note("made", "kiln")
        order.save()
        return f"{name}: {made['before']} -> {made['triangles']} triangles, waits for a look"
    except Gone:
        raise RuntimeError("stopped: the order was taken back or sent again")
    except (Exception, KeyboardInterrupt) as e:
        why = "stopped by hand" if isinstance(e, KeyboardInterrupt) else str(e) or type(e).__name__
        try:
            order.mine()
            for k in ("step", "result"):
                o.pop(k, None)
            o["state"], o["error"] = "failed", why
            order.save()
        except (Gone, OSError):
            pass
        raise RuntimeError(why)
    finally:
        if not (work / "old").is_dir() or o["state"] == "review" or not any((work / "old").iterdir()):
            shutil.rmtree(work, ignore_errors=True)         # else it holds files that could not go back: the next run tries


def make(order: Order, out: Path, given: str | None, by_hand: bool) -> dict:
    """Everything of a round, made in `out` and moved into the order's folder. Returns the result."""
    o, d, name, library = order.o, order.dir, order.id, order.dir.parent / "materials"
    began = time.time()
    draft, blend = d / f"{name}_draft.glb", d / f"{name}.blend"
    if not draft.is_file():
        raise RuntimeError(f"no {draft.name} in the order's folder")
    blender = find_blender(given)
    if not blender:
        raise RuntimeError("Blender not found (install it, or set $BLENDER)")
    was = sha1(blend) if blend.is_file() else ""
    out.mkdir(parents=True)
    tool = [blender, "-b", "--factory-startup", "--python-exit-code", "1", "--python", HERE / "master.py", "--"]
    with_ = ["--name", name, "--materials", library, "--tolerance", TOLERANCE.get(o.get("quality"), TOLERANCE["normal"])]

    if by_hand:
        master = call([*tool, "export", blend, out, *with_, "--draft", draft], "RESULT ", "master.py")
    else:
        master = call([*tool, "make", draft, out, *with_, "--target", o.get("target") or 0,
                       *(["--keep-waves"] if o.get("keepWaves") else [])], "RESULT ", "master.py")

    order.step(2)
    whole = out / f"{name}_original.glb"
    master_glb = whole.read_bytes()
    whole.write_bytes(turned(master_glb))                   # for Unity only: the GLBs, the blend and the pictures keep the draft's axes
    try:
        said = call([sys.executable, HERE / "export_outputs.py", out, "game", "--no-embed", "--blender", blender], '{"ok"', "export_outputs.py")
    finally:
        whole.write_bytes(master_glb)
    if not said["ok"]:
        raise RuntimeError(said["error"])
    fresh = out / "materials" / "new.json"
    fresh = json.loads(fresh.read_text(encoding="utf-8")) if fresh.is_file() else []
    about = out / "game" / f"{name}_game.json"
    unity, shared = get(about), {"M_" + m["name"] for m in known(library) + fresh}
    for m in unity["materials"]:
        if m["name"] in shared:
            m["shared"] = True                              # Unity makes one material for all pieces that use it
    unity["colliders"] = o.get("colliders") or []
    about.write_text(json.dumps(unity, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    views = out / "views.json"
    views.write_text(json.dumps(o.get("views") or []), encoding="utf-8")
    light = out / "web" / f"{name}_final.glb"
    pictures = call([*tool, "pictures", draft, light, out / "review", "--views", views], "RESULT ", "the pictures")["pictures"]

    order.step(3)
    count = sum(g["accessors"][q.get("indices", q["attributes"]["POSITION"])]["count"] // 3 for g in [glb_json(light)]
                for n in g["nodes"] if "mesh" in n for q in g["meshes"][n["mesh"]]["primitives"])
    if not count == master["after"] == unity["triangles"]:
        raise RuntimeError(f"the files do not agree: {count} triangles in the GLB, {unity['triangles']} for Unity, {master['after']} made")
    lost = [f for p in pictures for f in (p["before"], p["after"]) if not (out / f).is_file()]
    if lost:
        raise RuntimeError(f"no picture {lost[0]}")
    aside = f"{name}_edited_{o.get('round', 0)}.blend" if was and not by_hand and edited(d, name) else ""
    master["blend"] = was if by_hand else sha1(out / f"{name}.blend")
    master["seconds"] = round(time.time() - began, 1)
    (out / "master.json").write_text(json.dumps(master, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    write_log(order, out, master, unity, by_hand, aside)
    clean(d, out)

    order.mine()
    if was and sha1(blend) != was:
        raise RuntimeError(f"{blend.name} was saved while this ran; run the order again")
    share(library, out / "materials", fresh)
    if aside:
        patient(shutil.copy2, blend, d / aside)
    into_place(d, out, d / ".work" / "old", by_hand)
    return {"triangles": master["after"], "before": master["before"], "materials": master["materials"],
            "materialsBefore": master["materials_before"], "shared": len(master["materials_shared"]),
            "bytes": (d / "web" / light.name).stat().st_size, "sha1": sha1(d / "web" / light.name),
            "light": f"web/{light.name}", "unity": f"game/{about.name}",
            "textures": sum(f.is_file() for f in (d / "game" / "Textures").glob("*")),
            "moved": master["farthest"], "byHand": by_hand,
            "waves": [{"part": p["part"], "length": p["waves"][0], "height": p["waves"][1]} for p in master["parts"] if p.get("waves")],
            "pictures": pictures}


def turned(glb: bytes) -> bytes:
    """The model half round the vertical axis: a rotation of its top nodes, the meshes stay as they are.

    Map Studio's (x, y, z) in a GLB is (x, y, -z) in Unity, and that is what an order's colliders are in.
    The game export makes (-x, y, z) of it (export-targets.md). Between the two is half a turn."""
    n = struct.unpack_from("<I", glb, 12)[0]
    g, rest = json.loads(glb[20:20 + n]), glb[20 + n:]
    for i in g["scenes"][g.get("scene", 0)]["nodes"]:
        node = g["nodes"][i]
        if "matrix" in node:
            node["matrix"] = [-v if k % 4 in (0, 2) else v for k, v in enumerate(node["matrix"])]
            continue
        x, y, z, w = node.get("rotation", (0, 0, 0, 1))
        node["rotation"] = [z, w, -x, -y]
        if "translation" in node:
            x, y, z = node["translation"]
            node["translation"] = [-x, y, -z]
    j = json.dumps(g, ensure_ascii=False).encode()
    j += b" " * (-len(j) % 4)
    return struct.pack("<4sII", b"glTF", 2, 20 + len(j) + len(rest)) + struct.pack("<I4s", len(j), b"JSON") + j + rest


def known(library: Path) -> list[dict]:
    f = library / "materials.json"
    return get(f)["materials"] if f.is_file() else []


def share(library: Path, maps: Path, fresh: list[dict]) -> None:
    """The model's new materials into the library, for the next model to use. The list last."""
    if not fresh:
        return
    there = known(library)
    if {m["name"] for m in there} & {m["name"] for m in fresh}:
        raise RuntimeError("another order added the same material meanwhile; run the order again")
    library.mkdir(exist_ok=True)
    for f in (f for m in fresh for f in m.get("maps", {}).values()):
        shutil.copyfile(maps / f, library / f)
    put(library / "materials.json", {"schema": 1, "materials": there + fresh})


def clean(d: Path, out: Path) -> None:
    """No file for others names a folder of this computer."""
    ways = [f(p) for p in (d.resolve(), Path.home()) for f in (str, Path.as_posix, lambda p: str(p).replace("\\", "\\\\"))]
    ways = {w.encode(code) for w in ways for code in ("utf-8", "utf-16-le")}
    for f in out.rglob("*"):
        if f.is_file() and f.name != "views.json":
            b = f.read_bytes()
            if any(w in b for w in ways):
                raise RuntimeError(f"{f.name} holds a path of this computer")


def into_place(d: Path, out: Path, old: Path, by_hand: bool) -> None:
    """Each new file or folder in the place of the last one; all of them, or none."""
    for k in FOLDERS:
        if by_hand and k == "textures":
            continue                                        # the blend uses what is there
        (out / k).mkdir(exist_ok=True)
        for f in (d / k).rglob("*"):
            rel = f.relative_to(d).as_posix()
            if f.is_file() and not OURS.fullmatch(rel) and not (out / rel).exists():
                (out / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, out / rel)
    n = d.name
    names = [k for k in FOLDERS if (out / k).is_dir()] + [f"{n}_original.glb", f"{n}_log.md", f"{n}.blend", "master.json"]
    old.mkdir(parents=True)
    moved = []
    try:
        for k in (k for k in names if (out / k).exists()):
            if (d / k).exists():
                patient(os.replace, d / k, old / k)
            moved.append(k)
            if not (out / k).is_dir() or any((out / k).iterdir()):
                patient(os.replace, out / k, d / k)
    except BaseException:                                   # also when it is told to stop here
        for k in moved:
            shutil.rmtree(d / k) if (d / k).is_dir() else (d / k).unlink(missing_ok=True)
        back_in_place(d, old)
        raise


def back_in_place(d: Path, old: Path) -> None:
    for f in old.iterdir() if old.is_dir() else ():
        if not (d / f.name).exists():
            patient(os.replace, f, d / f.name)


def write_log(order: Order, out: Path, master: dict, unity: dict, by_hand: bool, aside: str) -> None:
    """references/log-format.md. tools/export_outputs.py wrote its own lines already."""
    o, name, f = order.o, order.id, out / f"{order.id}_log.md"
    outputs, there = f.read_text(encoding="utf-8"), order.dir / f.name
    text = there.read_text(encoding="utf-8").rstrip() + "\n" if there.is_file() else f"""# {o.get('name') or name} — Production Log

## Config
- Type: map piece (from Map Studio)
- Target: Unity (URP)
- Quality: {o.get('quality', 'normal')}

## Source
- Method: draft {name}_draft.glb, kept as it is
"""
    x, y, z = (b - a for a, b in zip(unity["bounds"]["min"], unity["bounds"]["max"]))
    if by_hand:
        how = [f"{name}.blend, changed by hand: {master['after']} triangles, {master['materials']} materials, bbox {x:.2f} x {y:.2f} x {z:.2f} m",
               f"farthest from the draft: {master['farthest'] * 1000:.1f} mm; not checked against a tolerance"]
    else:
        how = [f"tools/master.py: {master['before']} -> {master['after']} triangles, {master['materials_before']} -> {master['materials']} materials, "
               f"bbox {x:.2f} x {y:.2f} x {z:.2f} m",
               f"{master['hidden']} hidden triangles gone; no surface moved more than {master['farthest'] * 1000:.1f} mm "
               f"(allowed {master['tolerance'] * 1000:g} mm)"]
        how += [f"{p['part']}: {p['note']}" for p in master["parts"] if p.get("note")]
        if o.get("target") and master["after"] > o["target"]:
            how.append(f"{o['target']} triangles were asked for; fewer than {master['after']} would move a surface further than allowed")
    if aside:
        how.append(f"the blend changed by hand is kept as {aside}; this round starts from the draft again")
    lines = [f"## Pipeline, round {o.get('round', 0) + 1} ({time.strftime('%Y-%m-%d')})", *(f"- {h}" for h in how), "",
             "## Licenses", "- Own work: made from code in Map Studio", "",
             "## Checkpoint", "- Last completed step: EXPORT, waits for the user's look", f"- Timestamp: {now()}"]
    f.write_text(text + outputs.rstrip() + "\n\n" + "\n".join(lines) + "\n", encoding="utf-8", newline="\n")


# ------------------------------------------------------------------ the user's word

def passed(order: Order) -> str:
    o, r = order.o, order.o.get("result") or {}
    if o.get("state") not in ("review", "back") or not r:       # one that was sent back may be good enough after all
        raise RuntimeError(f"{order.id} is not waiting for a look: it is {o.get('state')}")
    for k in ("light", "unity"):
        if not (order.dir / r[k]).is_file():
            raise RuntimeError(f"{r[k]} is missing; run the order again")
    if sha1(order.dir / r["light"]) != r["sha1"]:
        raise RuntimeError(f"{r['light']} is not the one that was made; run the order again")
    o["state"] = "passed"
    order.note("passed", "user")
    order.save()
    return f"{order.id}: passed"


def back(order: Order, note: str) -> str:
    o = order.o
    if o.get("state") not in ("review", "back", "passed"):
        raise RuntimeError(f"{order.id} cannot be sent back: it is {o.get('state')}")
    o["state"] = "back"
    order.note("sent back", "user", **({"note": note} if note else {}))
    order.save()
    return f"{order.id}: sent back"


def main() -> int:
    a = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    a.add_argument("do", choices=["run", "pass", "back"])
    a.add_argument("folder", help="<orders>/<id>")
    a.add_argument("note", nargs="?", default="", help="back: what to change")
    a.add_argument("--blender")
    a = a.parse_args()
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="replace")   # names in any language, also in a Windows console
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))                 # takes its Blender with it
    try:
        order = Order(Path(a.folder).resolve())
        print(run(order, a.blender) if a.do == "run" else passed(order) if a.do == "pass" else back(order, a.note.strip()))
        return 0
    except (RuntimeError, OSError) as e:
        print("FAILED " + " ".join(str(e).split()))
        return 1


if __name__ == "__main__":
    sys.exit(main())
