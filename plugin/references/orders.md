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
- § 7 Three sizes: LOD0, LOD1, LOD2
- § 8 Parts that move: a mesh of their own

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
| `review/lod<N>.jpg`, `lod<N>_far.jpg` | each size, close and as small as Unity shows it (§ 7) |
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
- `lods`: the sizes the game wants and the limit of each (§ 7). Without it: one mesh, as before.
- `moving`: the groups of parts that move (§ 8). Without it: one mesh, as before.
- `views`: cameras in the GLB's axes, `fov` in degrees across the picture's height. Kiln adds its own:
  the whole model, from behind, and its three parts with the most triangles.
- `result.pictures[]`: `at`, `target` in Blender's axes, `fov` in radians across the width, and
  `changed`: the percentage of pixels that look different.
- `result.moved`: metres, the farthest a surface moved.

## 4. What the master may change

`tools/master.py`; its docstring has the method. Per loose piece: triangles nobody can see go,
the rest is reduced as far as the tolerance allows, **measured** both ways between the old and the
new surface. Pivot, axes, outer size (within the tolerance), `extras.part` and `extras.level` stay.
Waves up to 40 cm long become a normal map on a flat sheet. Glass hides nothing, and neither does a part
that moves on its own (§ 8).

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

## 7. Three sizes: LOD0, LOD1, LOD2

Map Studio takes the limits from the game's rules and writes them in the order. Kiln has no numbers
of its own:

```json
"lods": [
 { "level": 0, "limit": 2500, "screenHeight": 0.3 },
 { "level": 1, "limit": 900, "screenHeight": 0.1 },
 { "level": 2, "limit": 200, "screenHeight": 0.01 }
]
```

- `level`: 0, 1, 2, none left out between. The game wants no LOD2 of a model: no entry for it. LOD0
  is always made.
- `limit`: triangles, at least 1.
- `screenHeight`: Unity shows the size until the model is lower than this share of the screen height.
  The last one is where the model is hidden, 0 = never. Optional.

**How they are made** (`tools/sizes.py`, after the master):

- **LOD0** is the master (§ 4), triangle for triangle. Only `quality` decides how light it gets.
- **LOD1** is its parts of level `main` and `part`; **LOD2** those of `main` alone. A model without a
  `main` part would be gone from far away: when an LOD2 is ordered, the run fails and names the
  parts and their levels.
- Then the triangles go down until the limit is met: each loose piece is collapsed, or becomes its
  hull or a closed box, or goes when it is small; pieces that lie together may become one box. One
  distance, the smallest that meets the limit, holds for the whole model. No card with a picture.
- No surface moves more than 8 pixels of a 1080 screen, at the height where Unity first shows the
  size. A limit that asks for more is **not met**: the size keeps its shape and says so.
- **LOD1 is also seen from close by**: on Low the player stands on it. So it uses its limit to stay
  within 3 mm of LOD0, and goes further only as far as the limit asks, 15 cm at most; then the rule of
  8 pixels holds for it too. What one walks on comes first (it stays level, at its height), then what is
  up to eye height beside it. LOD0 itself is LOD1 when it fits, has no part of level `detail` and a
  lighter one would be further off than 3 mm.
- **A size that is still over its limit becomes one closed box** when that is what it looks like: from
  each of three sides no more than 2 % of the box is empty, and the 8 pixels hold. It is as large as the
  model, so tiles close up; each side has the colour of most of what lay there, a small part's goes. A
  floor's LOD2 is 12 triangles this way. A bench, a railing or a station never does.
- A size never has 0 triangles or more than the one before, or the run fails.
- After a round by hand LOD0 is the blend as it stands, and LOD1 and LOD2 are made from it.

**Where they are.** The FBX holds `SM_<Name>_LOD0`, `_LOD1`, `_LOD2`, with the same materials, inside
the same bounds. `game/<id>_game.json` has `lods` (`export-targets.md`). The web GLB, the blend and
`result.triangles` are LOD0 only.

**What came of it**: `result.lods`, one entry for each size, from LOD0 on (example, not measured):

```json
{
 "level": 1, "mesh": "SM_StationBench_LOD1", "limit": 900, "triangles": 1130, "moved": 0.0068,
 "met": false, "why": "LOD1 has 1130 triangles, 230 over the limit of 900: ...",
 "picture": "review/lod1.jpg",
 "far": { "picture": "review/lod1_far.jpg", "screenHeight": 0.3, "distance": 5.2 }
}
```

| Field | What |
|---|---|
| `mesh` | its name in the FBX |
| `limit` | as ordered; `null` for an LOD0 the order gives no limit |
| `triangles` | counted in the FBX, read back |
| `moved` | metres, how far its outline is from LOD0's at most |
| `met`, `why` | within the limit; `why` only when it is not, or when a shape is inside out: a sentence with the numbers |
| `insideOut` | only when there are any: how many closed shapes of this size look inward. Unity draws no back faces, so one sees into them; `why` names the largest and where it is |
| `picture` | one camera for all sizes, the model as large in each |
| `far` | the picture at the place where Unity changes: the model at `screenHeight` of the picture's height, `distance` metres away with a 60° camera and LOD bias 1. LOD0 and LOD1 are shown at the change between them, LOD2 where it takes over from LOD1. Look at it at full size: shrunk, it hides what the player would see |

A limit that is not met does not fail the order: it goes to `review`, with `why` also as the `note` of
`made` in `history`, in the log and in the last line of the run (`LIMIT NOT MET`). Map Studio's
gate stops the model. What helps: a lighter `quality` for LOD0, a simpler draft, or a part's `level`.
A shape that is inside out is said in the same places (`INSIDE OUT`) and leaves `met` as it is; it comes
from the draft, whose triangles run the wrong way round there.

The pictures of all sizes, and the `after` pictures of the master, show no back faces, whatever the
materials say, because Unity draws none. The `before` pictures show the draft as Map Studio does.

## 8. Parts that move: a mesh of their own

A dish that turns, a boom that lifts: the order names the parts that move together, for any model.

```json
"moving": [ { "id": "m1", "parts": ["blades", "hub"] }, { "id": "m2", "parts": ["beacon"] } ]
```

- `id`: `a-z`, `0-9` and `_`, at most 40. It only makes names; nothing reads a meaning in it.
- `parts`: names of the draft's parts (`extras.part`, or the node's name). At least one, each in one group.
- A part the draft does not have, a part in two groups, an id twice or a group without parts: the run
  fails before Blender starts and says which.

What moves, how far and around what is not in the order, and Kiln does not ask. All points stay in the
model's axes: no origin moves, no animation is written.

**What comes of it**, in the FBX:

| Mesh | Holds |
|---|---|
| `SM_<Name>_LOD<n>` | what stands still; not there when all of the model moves |
| `SM_<Name>__<id>_LOD<n>` | one group, two underscores before its id |
| `SM_<Name>__<id>` | the same in an order without `lods`; the parts that stand still keep a mesh each there |

- **Every group is at every size**, whatever the `level` of its parts and however small it is. When no
  `main` part stands still, what does stand still has its next best level in LOD2.
- **No mesh holds a triangle of another group.** Nothing is joined, hulled or boxed across groups.
- **A group hides nothing of another**, nor of what stands still: behind a dish the mast is closed, and the
  dish has its back. Inside one group hidden triangles go as before. So such a model has a few more
  triangles than the same one with nothing that moves.
- A `limit` holds for all meshes of the size together, and so do the counts in `lods`.
- **No mesh has more triangles than its own one at the size before.** Where a group would, it keeps the triangles
  it had there, so LOD1 of a small group can be the same as LOD0.
- The pictures show the whole model. The web GLB and the blend stay by parts, without groups.
- `game/<id>_game.json` has `moving`: the meshes, triangles and bounds of each group
  (`export-targets.md`). `master.json` has the groups the master was made for.

**After a round by hand** the blend is taken as it is. When a part moves that did not move on its own as
the blend was made, what it covers was cut away then: `result.holes`, the note of `made`, the log and the
last line name those parts. Look behind them, or start again from the draft. The run fails when a part that
moves is gone from the blend: keep each object's `part` property.

A Blender before 5.0 cuts names at 63 bytes: with a long `<Name>` and `id` the run fails there and says so.
