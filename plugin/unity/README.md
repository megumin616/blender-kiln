# Blender Kiln Importer for Unity

Turns a game export from Kiln into a checked Unity prefab: model, textures, URP Lit materials and a box collider.

**Status: tested in Unity 6000.7.1f1 with URP 17.7 on Windows, in batch mode. Not tested: the menu by hand, a built game, macOS and Linux.**

For Unity 6000.7 with URP 17.7. Windows, macOS and Linux builds get BC7 colour and BC5 normal maps.

## Install

Package Manager > **+** > **Install package from disk**, then choose `package.json` in this folder. Or add one line to `Packages/manifest.json`:

```json
"com.blenderkiln.importer": "file:C:/path/to/blender-kiln/plugin/unity"
```

## Use

The input is `<name>_game.json`, with its FBX and `Textures/` next to it.

- **Menu:** `Tools > Blender Kiln > Import Model...` writes to `Assets/Kiln/<Name>`. `Assets > Blender Kiln > Import Model Here...` writes to the selected folder.
- **Script:** `BlenderKiln.KilnImporter.Import(manifestPath, "Assets/Props/Chair")` returns a `KilnReport`.
- **Command line:**

```
Unity -batchmode -projectPath <project> -logFile <log> -executeMethod BlenderKiln.KilnBatch.Import -kilnManifest <a_game.json> [-kilnManifest <b_game.json>] [-kilnFolder Assets/Props]
```

| Exit code | Meaning |
| --- | --- |
| 0 | every model was imported |
| 1 | at least one model failed; the log has a `KILN ERROR` line with the reasons |
| 2 | wrong arguments |

Do not add `-quit`: the method ends Unity itself, with the exit code.

## What you get

```
SM_Chair.fbx             the model
T_Chair_Seat_BaseColor.png ...
M_Chair_Seat.mat         one per material
PF_Chair.prefab          Visual (the model) + Collision/COL_Chair (a box)
```

Before it reports success, the importer measures the imported model and compares it with the manifest: size and axes (the lowest and highest point), triangles, material names, normals and the direction of the faces.

**Parts that move.** A manifest with `moving` has a mesh of its own for every group of parts that moves, at every level of detail: `SM_Chair__m1_LOD0`. Unity puts the still and the moving meshes of a level into one LODGroup by their names, so they switch together. The importer checks that: one LODGroup, every mesh of the manifest at its level, and the triangles of each. It adds no movement; whoever places the model moves the meshes.

**Import again** after a change in Blender: the files are updated in place, so scenes keep their links. Settings from the manifest are set again; other changes made by hand to the material or prefab stay. An import that reports an error leaves every file as it was, and a first import leaves nothing behind. For this it keeps copies in `Library/KilnBackup` while it runs. If a file cannot be put back, the error names it and the copies stay there. A file that Kiln did not make is never overwritten.

## Not in this version

Rigs, animation, switch points for LODs (the ones Unity gives stay), HDRP and vertex colours in the material. The importer warns when a model has animation or vertex colours. The collider is always one box.

## Tests

Add the package to `testables` in `Packages/manifest.json` and run the EditMode tests.

- `Pure`: manifest rules and geometry checks, without imported assets.
- `Import`: a small generated export, imported into `Assets/KilnTests_Temp` and removed again.
- `Samples`: real exports from Blender. Set the environment variable `KILN_SAMPLES` to a folder with `*_game.json` files; without it these tests are skipped.
