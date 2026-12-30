using System.Collections.Generic;
using System.Linq;
using Unity.Collections;
using UnityEditor;
using UnityEngine;

namespace BlenderKiln
{
    static class KilnModel
    {
        /// <summary>Imports the FBX and checks it against the manifest.</summary>
        public static void ImportChecked(KilnManifest manifest, string assetPath, KilnReport report)
        {
            KilnFiles.Copy(manifest.Absolute(manifest.Fbx), assetPath);
            if (!(AssetImporter.GetAtPath(assetPath) is ModelImporter importer))
            {
                report.Error($"Unity cannot read {manifest.Fbx} as a model");
                return;
            }

            Configure(importer, manifest.Name);
            // Without remaps the renderers show the material names that are in the FBX.
            foreach (var remap in importer.GetExternalObjectMap()) importer.RemoveRemap(remap.Key);
            importer.SaveAndReimport();

            var model = AssetDatabase.LoadAssetAtPath<GameObject>(assetPath);
            if (model == null) report.Error($"Unity could not import {manifest.Fbx}");
            else Check(model, manifest, report);
        }

        /// <summary>Points the FBX at our materials and confirms that every slot got one.</summary>
        public static GameObject AssignMaterials(string assetPath, IReadOnlyDictionary<string, Material> materials, KilnReport report)
        {
            var importer = (ModelImporter)AssetImporter.GetAtPath(assetPath);
            foreach (var material in materials)
                importer.AddRemap(new AssetImporter.SourceAssetIdentifier(typeof(Material), material.Key), material.Value);
            importer.SaveAndReimport();

            var model = AssetDatabase.LoadAssetAtPath<GameObject>(assetPath);
            if (materials.Count == 0) return model;
            foreach (var renderer in model.GetComponentsInChildren<Renderer>(true))
            foreach (var used in renderer.sharedMaterials)
                if (used == null || !materials.Values.Contains(used))
                    report.Error($"{renderer.name} did not get its Kiln material (it has {(used == null ? "none" : used.name)})");
            return model;
        }

        static void Configure(ModelImporter importer, string model)
        {
            importer.globalScale = 1;
            importer.useFileUnits = true;
            importer.useFileScale = true;
            importer.bakeAxisConversion = false;
            // Keep the file's own root, or a model with one object would become that object, with its
            // offset, rotation and scale, and change shape when a second object is added.
            importer.preserveHierarchy = true;
            importer.importCameras = false;
            importer.importLights = false;
            importer.importVisibility = false;
            importer.importBlendShapes = false;
            importer.addCollider = false;
            importer.isReadable = false;
            importer.keepQuads = false;
            importer.importNormals = ModelImporterNormals.Import;
            importer.importTangents = ModelImporterTangents.CalculateMikk;
            importer.animationType = ModelImporterAnimationType.None;
            importer.importAnimation = false;
            importer.importConstraints = false;
            importer.materialImportMode = ModelImporterMaterialImportMode.ImportViaMaterialDescription;
            importer.materialLocation = ModelImporterMaterialLocation.InPrefab;
            // The default names a material after its texture, and then no remap would match.
            importer.materialName = ModelImporterMaterialName.BasedOnMaterialName;
            KilnFiles.SetOwner(importer, model);
        }

        static void Check(GameObject model, KilnManifest manifest, KilnReport report)
        {
            var root = model.transform;
            if (root.localPosition != Vector3.zero || root.localRotation != Quaternion.identity || root.localScale != Vector3.one)
                report.Error($"the model root is not at position 0, rotation 0, scale 1: " +
                             $"{root.localPosition}, {root.localEulerAngles}, {root.localScale}");
            foreach (var child in model.GetComponentsInChildren<Transform>(true).Where(t => t != root))
            {
                var scale = child.localScale;
                if ((scale - Vector3.one).magnitude > 1e-3f)
                    report.Warn($"object {child.name} has scale {scale}; apply it in Blender");
                // -90 or 90 around X is how an FBX without baked axes looks.
                if (child.parent == root && Mathf.Abs(Mathf.Abs(Mathf.DeltaAngle(0, child.localEulerAngles.x)) - 90) < 0.1f)
                    report.Warn($"object {child.name} is rotated 90 degrees on X; the FBX axes may not be baked");
            }

            var sample = Sample(model);
            if (sample.TriangleCount == 0)
            {
                report.Error("the FBX has no mesh");
                return;
            }

            sample.Bounds(out var min, out var max);
            report.MeasuredMin = min;
            report.MeasuredMax = max;
            report.MeasuredTriangles = sample.TriangleCount;
            KilnGeometry.CheckBounds(min, max, manifest.BoundsMin, manifest.BoundsMax, report);
            KilnGeometry.CheckTriangles(sample.TriangleCount, manifest.Triangles, report);
            KilnGeometry.CheckNormals(sample, report);
            if (manifest.Moving.Count > 0) CheckMoving(model, manifest, report);

            if (manifest.Materials.Count == 0)
            {
                report.Warn("the manifest has no materials, the model keeps Unity's default material");
                return;
            }

            // A mesh with more submeshes than materials, or the reverse, would draw wrong or not at all.
            var found = new List<string>();
            foreach (var renderer in model.GetComponentsInChildren<Renderer>(true))
            {
                var mesh = MeshOf(renderer);
                var slots = renderer.sharedMaterials;
                if (mesh != null && mesh.subMeshCount != slots.Length)
                    report.Error($"{renderer.name} has {mesh.subMeshCount} mesh parts and {slots.Length} materials");
                found.AddRange(slots.Select(m => m == null ? "(none)" : m.name));
            }

            KilnGeometry.CheckMaterials(found, manifest.Materials.Select(m => m.Name), report);
        }

        /// <summary>
        /// Every moving group is a mesh of its own at every level, and still and moving meshes switch and fade
        /// together: one LODGroup. Unity builds that group from the _LOD names, so here it is only checked.
        /// </summary>
        static void CheckMoving(GameObject model, KilnManifest manifest, KilnReport report)
        {
            var renderers = model.GetComponentsInChildren<Renderer>(true);
            var groups = model.GetComponentsInChildren<LODGroup>(true);
            var moving = manifest.Moving.SelectMany(g => g.Meshes).ToList();
            foreach (var wanted in moving)
            {
                var found = renderers.Where(r => r.name == wanted.Mesh).ToList();
                if (found.Count == 1) KilnGeometry.CheckTriangles(Triangles(found[0]), wanted.Triangles, report, $"mesh {wanted.Mesh}");
                else report.Error($"the FBX has {found.Count} objects named {wanted.Mesh}, the manifest has it as one moving mesh");
            }

            if (manifest.Levels.Count < 2)
            {
                if (groups.Length > 0) report.Error("the FBX has levels of detail, the manifest lists none");
                return;
            }

            if (groups.Length != 1)
            {
                report.Error($"Unity made {groups.Length} LODGroups of the FBX instead of 1: every mesh name must end in _LOD and its level");
                return;
            }

            var levels = groups[0].GetLODs();
            if (levels.Length != manifest.Levels.Count)
            {
                report.Error($"Unity made {levels.Length} levels of the FBX, the manifest has {manifest.Levels.Count}");
                return;
            }

            for (var i = 0; i < levels.Length; i++)
            {
                var there = levels[i].renderers.Where(r => r != null).ToList();
                foreach (var mesh in manifest.Moving.Where(g => i < g.Meshes.Count).Select(g => g.Meshes[i].Mesh).Append(manifest.Levels[i].Mesh).Distinct())
                    if (there.All(r => r.name != mesh))
                        report.Error($"level {i} does not have the mesh {mesh}");
                KilnGeometry.CheckTriangles(there.Sum(Triangles), manifest.Levels[i].Triangles, report, $"level {i}");
            }

            foreach (var left in renderers.Where(r => levels.All(l => !l.renderers.Contains(r))))
                report.Error($"{left.name} is in no level, so it would be drawn at every distance");
        }

        static int Triangles(Renderer renderer)
        {
            var mesh = MeshOf(renderer);
            var count = 0L;
            for (var part = 0; mesh != null && part < mesh.subMeshCount; part++)
                if (mesh.GetTopology(part) == MeshTopology.Triangles)
                    count += mesh.GetIndexCount(part) / 3;
            return (int)count;
        }

        static Mesh MeshOf(Renderer renderer) => renderer is SkinnedMeshRenderer skinned
            ? skinned.sharedMesh
            : renderer.TryGetComponent<MeshFilter>(out var filter) ? filter.sharedMesh : null;

        /// <summary>Reads through MeshData, which also works on a mesh without Read/Write.</summary>
        internal static KilnMeshSample Sample(GameObject model)
        {
            var sample = new KilnMeshSample();
            var toRoot = model.transform.worldToLocalMatrix;
            foreach (var renderer in model.GetComponentsInChildren<Renderer>(true))
            {
                var mesh = MeshOf(renderer);
                if (mesh == null) continue;
                var matrix = toRoot * renderer.transform.localToWorldMatrix;
                var forNormals = matrix.inverse.transpose;
                var mirrored = matrix.determinant < 0;
                using var all = MeshUtility.AcquireReadOnlyMeshData(mesh);
                var data = all[0];
                var first = sample.Positions.Count;

                using var positions = new NativeArray<Vector3>(data.vertexCount, Allocator.Temp);
                using var normals = new NativeArray<Vector3>(data.vertexCount, Allocator.Temp);
                data.GetVertices(positions);
                if (data.HasVertexAttribute(UnityEngine.Rendering.VertexAttribute.Normal)) data.GetNormals(normals);
                for (var i = 0; i < positions.Length; i++)
                {
                    sample.Positions.Add(matrix.MultiplyPoint3x4(positions[i]));
                    sample.Normals.Add(forNormals.MultiplyVector(normals[i]).normalized);
                }

                for (var part = 0; part < data.subMeshCount; part++)
                {
                    var descriptor = data.GetSubMesh(part);
                    if (descriptor.topology != MeshTopology.Triangles) continue;
                    using var indices = new NativeArray<int>(descriptor.indexCount, Allocator.Temp);
                    data.GetIndices(indices, part);
                    for (var i = 0; i + 2 < indices.Length; i += 3)
                    {
                        sample.Triangles.Add(first + indices[i]);
                        // Unity turns the faces around when a transform mirrors them.
                        sample.Triangles.Add(first + indices[mirrored ? i + 2 : i + 1]);
                        sample.Triangles.Add(first + indices[mirrored ? i + 1 : i + 2]);
                    }
                }
            }

            return sample;
        }
    }
}
