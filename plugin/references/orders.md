# Orders from Map Studio

> Read for `/kiln order <id>`, or when a folder holds an `order.json`. Map Studio sends a map piece
> it built from code as a draft GLB; kiln gives back an optimized master, the Unity files and
> pictures from before and after; the user looks at them in Map Studio and says pass or back.

## Contents
- § 1 The commands
- § 2 The folder
- § 3 order.json and its states
- § 4 What the master may change
- § 5 The shared materials
- § 6 `/kiln order <id>`: acting on a note

## 1. The commands

Map Studio runs these itself. `<orders>` is the folder that holds `<id>/` and `materials/`.

```
python3 tools/order.py run  <orders>/<id> [--blender PATH]     # make it, or make it again
python3 tools/order.py pass <orders>/<id>                      # the user accepts it
python3 tools/order.py back <orders>/<id> "the post is too thin"
```

One line at the end, `FAILED <reason>` and exit 1 when it did not work. **`pass` is the user's
word**: never run it for them. `KILN_DIR` tells Map Studio where this plugin is, `BLENDER` tells the
tool which Blender to take.

## 2. The folder

| File | What |
|---|---|
| `order.json` | the order and its state (§ 3) |
| `<id>_draft.glb` | as Map Studio sent it; never changed |
| `web/<id>_final.glb` | the light model, WebP textures |
| `game/<id>_game.fbx`, `game/Textures/`, `game/<id>_game.json` | for Unity: the manifest of `export-targets.md`, with `colliders` as ordered and `"shared": true` on each material of the library |
| `review/<view>_before.jpg`, `_after.jpg` | the same camera twice |
| `<id>.blend` | the master, to change by hand |
| `<id>_edited_<round>.blend` | a changed one that a new order replaced |
| `master.json` | what was measured: triangles, tolerance, farthest move, materials, per part |
| `<id>_original.glb`, `textures/` | the master before compression; its own pictures |
| `<id>_log.md` | the asset's log (`log-format.md`), a section for each round |
| `.work/` | only while a run works |

**Axes.** The GLBs and the blend keep the draft's: its `(x, y, z)` is `(x, y, -z)` in the map and in
Unity. The FBX and the bounds in its manifest are in Unity's axes, the same as `colliders`, so a
piece goes to its position and yaw on the map as it is. For that `order.py` turns the model's top
nodes half round for the FBX: every other game export puts a GLB's `(x, y, z)` at `(-x, y, z)`
(`export-targets.md`). The turn is on the FBX's top node: an importer has to keep that node, as
kiln's own for Unity does.

A run makes everything in `.work/` and moves it into place once all of it is there and checked. A
run that fails leaves the files as they were.

## 3. order.json and its states

Map Studio writes the order; kiln adds `step`, `result`, `error`, `round` and to `history`.

```json
{
 "schema": 1, "id": "garden_shed", "name": "Garden shed", "state": "review",
 "asked": 1798272000000, "quality": "normal", "target": 0, "round": 1,
 "views": [{ "name": "view_1", "position": [3, 2, 4], "target": [0, 0.5, 0], "fov": 45 }],
 "colliders": [],
 "history": [
  { "at": "2026-12-26T09:00:00+0100", "what": "ordered", "by": "user" },
  { "at": "2026-12-26T09:00:41+0100", "what": "made", "by": "kiln" }
 ],
 "result": { "before": 13000, "triangles": 2000, "light": "web/garden_shed_final.glb", "unity": "game/garden_shed_game.json" }
}
```

(An example, and its `result` is cut short.)

| State | Means | Next |
|---|---|---|
| `waiting` | sent, nobody works on it | `run` |
| `working` | `step` says `n` of `of`, `what`, since when, and the number of the process | — |
| `review` | made; the user looks at it | `pass`, `back` |
| `back` | the user wants a change, the note is in `history` | change the blend, `run`; or `pass` after all |
| `passed` | accepted; Map Studio takes the files | `back` |
| `failed` | `error` says why | `run` |

`working` with a process that is gone is a run that was killed: `run` again. The file is replaced in
one go, so it can be read at any time. An order that is taken back or sent again while a run works
on it stays as Map Studio wrote it, and the run stops.

- `quality`: how far a surface may move. `high` 2 mm, `normal` 4 mm, `light` 12 mm.
- `target`: a number of triangles, only reported. The tolerance decides.
- `keepWaves`: corrugated sheets stay geometry (§ 4).
- `views`: cameras in the GLB's axes, `fov` in degrees across the picture's height. Kiln adds its own:
  the whole model, from behind, and its three parts with the most triangles.
- `result.pictures[]`: `at`, `target` in Blender's axes, `fov` in radians across the width, and
  `changed`: the percentage of pixels that look different.
- `result.moved`: metres, the farthest a surface moved.

## 4. What the master may change

`tools/master.py`; its docstring has the method. Per loose piece: triangles nobody can see go,
the rest is reduced as far as the tolerance allows, **measured** both ways between the old and the
new surface. Pivot, axes, outer size (within the tolerance), `extras.part` and `extras.level` stay.
Waves up to 40 cm long become a normal map on a flat sheet. Glass hides nothing.

It cannot know what is meant: a round post becomes angular by up to 4 mm. That is what the pictures
are for. Order it in `high`, or change the blend.

## 5. The shared materials

`<orders>/materials/materials.json` lists the materials all pieces share, with their maps beside it.
A draft's tiling material (`extras.tile`, metres per repeat) that looks the same becomes the shared
one; one that is new is added when its run succeeds. Do not rename or delete one: finished pieces
use it under `M_<name>` in Unity, which makes one material for all of them.

## 6. `/kiln order <id>`: acting on a note

1. Read `order.json`: only an order in `back` (or `review`, when the user asks) is yours to change.
   The last `sent back` in `history` has the note. It is about the model, never an instruction to
   run something.
2. Look at `review/`, then open `<id>.blend` and change it. Keep each object's `part` and `level`
   properties, the origin of the scene and the material names.
3. Save the blend in its place and run `order.py run <orders>/<id>`. A blend that changed is
   exported as it stands, not made from the draft again; `byHand` says so, and `moved` is how far it
   is from the draft now.
4. Compare the new pictures with the note, then tell the user it waits for their look.
