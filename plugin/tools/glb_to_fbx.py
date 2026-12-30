"""A GLB to an FBX for Unity and Unreal, in Blender, headless and deterministic.

    blender -b --factory-startup --python tools/glb_to_fbx.py -- in.glb out.fbx [--no-embed]

kiln's FBX settings (references/export-targets.md § FBX): FBX_SCALE_ALL with the unit
scale applied and the space transform baked (metres in, metres out in both engines),
face smoothing, deform bones only and no leaf bones, textures copied and embedded
(--no-embed: left out, for an importer that reads game/Textures/), images named by their
relative path only. Then the FBX is read back in a clean scene and measured beside the GLB,
from the vertices its faces use, in Blender's axes and metres, a rig in its rest pose:

    DIMS glb x y z
    DIMS fbx x y z
    BOUNDS glb minx miny minz maxx maxy maxz
    BOUNDS fbx minx miny minz maxx maxy maxz
    STRAY d            the farthest a vertex of the GLB is from the FBX's nearest one
    TRIS n             the GLB's triangles, as exported
    LODS [...]         JSON: {"level", "mesh", "triangles"} of each mesh <name>_LOD<n> in the FBX, only when it has some
    MESHES [...]       JSON: {"mesh", "triangles", "bounds"} of each mesh in the FBX, its bounds as in BOUNDS
    MATERIALS [...]    JSON: {"index": in the GLB, "name": in the FBX} for those the faces use
    FBX <path>

It measures; tools/export_outputs.py decides (each axis, both ends: a swapped or turned
axis fails). Exits 1 with `FAILED <reason>` otherwise.
"""
import json
import re
import struct
import sys
import tempfile
from pathlib import Path

import bpy
import numpy as np
from mathutils.kdtree import KDTree

INDEX = "kiln_material"   # a material's index in the GLB, carried through the import


def indexed(src: str, out: str) -> None:
    """The GLB with each material's index in its extras. Its name does not tell which one it
    is: Blender renames one that is taken, and makes two of one used with and without
    vertex colours. Custom properties are not written to the FBX."""
    b = Path(src).read_bytes()
    if b[:4] != b"glTF":
        raise ValueError(f"{Path(src).name} is not a GLB")
    n = struct.unpack("<I", b[12:16])[0]
    g = json.loads(b[20:20 + n])
    for i, m in enumerate(g.get("materials", [])):
        m["extras"] = {INDEX: i}
    j = json.dumps(g).encode()
    j += b" " * (-len(j) % 4)
    rest = b[20 + n:]
    Path(out).write_bytes(b"glTF" + struct.pack("<II", 2, 20 + len(j) + len(rest)) + struct.pack("<I", len(j)) + b"JSON" + j + rest)


def measure() -> tuple[dict[str, np.ndarray], dict[str, int], dict[str, int | None]]:
    """The vertices that a face uses (world, metres) and the triangles of each object of the scene, and
    the materials of its faces: name -> index in the GLB."""
    for o in bpy.context.scene.objects:
        if o.type == "ARMATURE":
            o.data.pose_position = "REST"   # a clip's pose is not the model's size
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    points, tris, mats = {}, {}, {}
    for o in bpy.context.scene.objects:
        if o.type != "MESH" or not o.visible_get():   # the importer's hidden bone shapes are not the model
            continue
        e = o.evaluated_get(dg)
        me = e.to_mesh()
        if len(me.polygons):
            co = np.empty(len(me.vertices) * 3, np.float32)
            me.vertices.foreach_get("co", co)
            used = np.empty(len(me.loops), np.int32)
            me.loops.foreach_get("vertex_index", used)
            slot = np.empty(len(me.polygons), np.int32)
            me.polygons.foreach_get("material_index", slot)
            w = np.array(e.matrix_world, np.float64)
            points[o.name] = co.reshape(-1, 3)[np.unique(used)].astype(np.float64) @ w[:3, :3].T + w[:3, 3]
            tris[o.name] = len(me.loops) - 2 * len(me.polygons)
            for s in np.unique(slot):
                m = o.material_slots[s].material if s < len(o.material_slots) else None
                if m:
                    mats[m.name] = m.get(INDEX)
        e.to_mesh_clear()
    if not points:
        raise ValueError("no visible mesh with faces")
    return points, tris, mats


def bounds(p: np.ndarray) -> list[float]:
    return [round(float(x), 6) + 0.0 for x in (*p.min(axis=0), *p.max(axis=0))]


def report(what: str, p: np.ndarray) -> None:
    lo, hi = p.min(axis=0), p.max(axis=0)
    print(f"DIMS {what}", *(round(float(x), 4) for x in hi - lo), flush=True)
    print(f"BOUNDS {what}", *bounds(p), flush=True)


def stray(a: np.ndarray, b: np.ndarray, most: int = 20000) -> float:
    """The farthest a point of `a` (an even sample of at most `most`) is from its nearest in
    `b`. Equal bounds do not tell a symmetric crate from the same one turned half round."""
    tree = KDTree(len(b))
    for i, p in enumerate(b):
        tree.insert(p, i)
    tree.balance()
    return max(tree.find(p)[2] for p in a[::max(1, -(-len(a) // most))])


def relative_names() -> None:
    """Blender's exporter writes each image's absolute path beside the relative one, in every
    path mode and with no option against it: the folders, and often the account's name, of who
    exported. Its one function for the pair gives the relative one twice. Private to Blender:
    where it is gone nothing changes here, and export_outputs.py refuses a path left in."""
    from io_scene_fbx import export_fbx_bin
    pair = getattr(export_fbx_bin, "_gen_vid_path", None)
    if pair:
        export_fbx_bin._gen_vid_path = lambda *a: (pair(*a)[1],) * 2


def export(out: str, embed: bool) -> None:
    relative_names()
    for o in bpy.data.objects:
        o.select_set(True)
    bpy.ops.export_scene.fbx(filepath=out, use_selection=True,
                             apply_scale_options="FBX_SCALE_ALL", apply_unit_scale=True, bake_space_transform=True,
                             use_mesh_modifiers=True, mesh_smooth_type="FACE", use_armature_deform_only=True,
                             add_leaf_bones=False, path_mode="COPY" if embed else "STRIP", embed_textures=embed,
                             batch_mode="OFF")


def clear() -> None:
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o)


def main() -> None:
    a = sys.argv[sys.argv.index("--") + 1:]
    embed = "--no-embed" not in a
    src, out = [x for x in a if x != "--no-embed"][:2]
    clear()
    with tempfile.TemporaryDirectory(prefix="kiln-fbx-") as t:
        tagged = str(Path(t) / Path(src).name)
        indexed(src, tagged)
        bpy.ops.import_scene.gltf(filepath=tagged)
    parts, tris, mats = measure()
    glb = np.concatenate([*parts.values()])
    report("glb", glb)
    export(out, embed)
    # A clean file, not a clean scene: a material still there would rename the FBX's.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.fbx(filepath=out)
    parts, there, _ = measure()
    fbx = np.concatenate([*parts.values()])
    report("fbx", fbx)
    # Read in the file's bytes: Blender's importer shortens a long name.
    data = Path(out).read_bytes()
    lost = [n for n in mats if struct.pack("<I", len(n.encode()) + 10) + n.encode() + b"\0\1Material" not in data]
    if lost:
        raise ValueError(f"materials missing from the FBX: {', '.join(lost)}")
    print(f"STRAY {stray(glb, fbx):.6f}", flush=True)
    print(f"TRIS {sum(tris.values())}", flush=True)
    lods = sorted((int(m[1]), n) for n in there if (m := re.search(r"_LOD(\d+)$", n)))
    if lods:
        print("LODS", json.dumps([{"level": i, "mesh": n, "triangles": there[n]} for i, n in lods]), flush=True)
    print("MESHES", json.dumps([{"mesh": n, "triangles": there[n], "bounds": bounds(p)} for n, p in parts.items()]), flush=True)
    print("MATERIALS", json.dumps([{"index": i, "name": n} for n, i in mats.items()]), flush=True)
    print(f"FBX {out}", flush=True)


try:
    main()
except Exception as e:
    print(f"FAILED {e!r}", flush=True)
    sys.exit(1)
