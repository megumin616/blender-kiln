using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Unity.Collections;
using UnityEditor;
using UnityEngine;

namespace BlenderKiln
{
    static class KilnModel
    {
        /// <summary>
        /// Remembers the asset as it is now. The result puts it back, so a bad export never reaches
        /// prefabs that already use the model.
        /// </summary>
        public static Action Snapshot(string assetPath)
        {
            var file = KilnFiles.FullPath(assetPath);
            var meta = file + ".meta";
            var oldFile = File.Exists(file) ? File.ReadAllBytes(file) : null;
            var oldMeta = oldFile != null && File.Exists(meta) ? File.ReadAllBytes(meta) : null;
            return () =>
            {
                if (oldFile == null)
                {
                    AssetDatabase.DeleteAsset(assetPath);
                    return;
                }

                File.WriteAllBytes(file, oldFile);
                if (oldMeta != null) File.WriteAllBytes(meta, oldMeta);
                KilnFiles.Import(assetPath);
            };
        }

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
