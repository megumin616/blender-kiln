using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;

namespace BlenderKiln
{
    /// <summary>Imports a Blender Kiln game export into a URP project.</summary>
    public static class KilnImporter
    {
        public const string DefaultRoot = "Assets/Kiln";

        /// <param name="manifestPath">The name_game.json of the export.</param>
        /// <param name="folder">Folder under Assets for the result, or null for Assets/Kiln/Name.</param>
        public static KilnReport Import(string manifestPath, string folder = null)
        {
            var report = new KilnReport { ManifestPath = manifestPath };
            var created = new List<string>();
            KilnBackup backup = null;
            try
            {
                Run(manifestPath, folder, report, created, ref backup);
            }
            catch (Exception e)
            {
                report.Error($"the import stopped: {e.GetType().Name}: {e.Message}");
                Debug.LogException(e);
            }

            if (report.Success)
            {
                backup?.Discard(report);
                return report;
            }

            backup?.Restore(report);
            foreach (var path in Enumerable.Reverse(created))
                if (Directory.Exists(path) && !Directory.EnumerateFileSystemEntries(path).Any())
                    AssetDatabase.DeleteAsset(path);
            return report;
        }

        static void Run(string manifestPath, string folder, KilnReport report, List<string> created,
            ref KilnBackup backup)
        {
            // Everything that can be known without writing is checked first.
            var manifest = KilnManifest.Load(manifestPath, report);
            if (manifest == null) return;
            report.ModelName = manifest.Name;
            var name = KilnNames.Words(manifest.Name);
            folder = CheckFolder(folder ?? $"{DefaultRoot}/{name}", report);
            if (folder == null) return;
            report.Folder = folder;

            var shader = Shader.Find(KilnMaterials.ShaderName);
            if (shader == null) report.Error($"the shader {KilnMaterials.ShaderName} is missing: is URP in this project?");
            if (!(GraphicsSettings.currentRenderPipeline is UniversalRenderPipelineAsset))
                report.Warn("URP is not the active render pipeline, the materials will look wrong until it is");
            if (PlayerSettings.colorSpace != ColorSpace.Linear)
                report.Warn("the project does not use the Linear colour space, colours will differ from Blender");
            if (manifest.Animated) report.Warn("the export has a rig or animation; only the still model is imported");
            if (manifest.VertexColors) report.Warn("the model has vertex colours, and URP Lit does not show them");

            var modelPath = $"{folder}/SM_{name}.fbx";
            var prefabPath = $"{folder}/PF_{name}.prefab";
            var materialNames = KilnNames.Materials(name, manifest.Materials.Select(m => m.Name));
            var textures = manifest.Materials.SelectMany(m => m.Textures, (m, t) => (Material: m, Slot: t.Key, File: t.Value))
                .GroupBy(t => t.File, StringComparer.OrdinalIgnoreCase).ToList();
            string TexturePath(string file) => $"{folder}/{KilnNames.Texture(Path.GetFileName(file))}";

            // Everything this import writes, each asset after the ones it uses.
            var plan = textures.Select(t => TexturePath(t.Key))
                .Concat(materialNames.Values.Select(m => $"{folder}/{m}.mat")).Append(modelPath).Append(prefabPath).ToList();
            foreach (var problem in plan.Select(p => KilnFiles.WhyNotWritable(p, manifest.Name)).Where(p => p != null))
                report.Error(problem);
            if (!report.Success) return;

            backup = new KilnBackup(plan);
            KilnFiles.CreateFolder(folder, created);

            // The model goes first: it is what can be wrong, and nothing else has changed yet.
            KilnModel.ImportChecked(manifest, modelPath, report);
            if (!report.Success) return;
            report.ModelPath = modelPath;

            var imported = new Dictionary<string, Texture2D>(StringComparer.OrdinalIgnoreCase);
            foreach (var file in textures)
            {
                var transparent = file.Any(t => t.Slot == KilnTextureSlot.BaseColor && t.Material.AlphaMode != KilnAlphaMode.Opaque);
                imported[file.Key] = KilnTextures.Import(manifest.Absolute(file.Key), TexturePath(file.Key),
                    KilnManifest.RoleOf(file.First().Slot), transparent, manifest.Name, report);
                report.TexturePaths.Add(TexturePath(file.Key));
            }

            if (!report.Success) return;

            var materials = new Dictionary<string, Material>(StringComparer.Ordinal);
            foreach (var material in manifest.Materials)
            {
                var path = $"{folder}/{materialNames[material.Name]}.mat";
                materials[material.Name] = KilnMaterials.CreateOrUpdate(path, shader, material,
                    material.Textures.ToDictionary(t => t.Key, t => imported[t.Value]), manifest.Name, report);
                report.MaterialPaths.Add(path);
            }

            if (!report.Success) return;

            var model = KilnModel.AssignMaterials(modelPath, materials, report);
            if (!report.Success) return;

            KilnPrefab.CreateOrUpdate(prefabPath, model, name, manifest.Name, report);
            if (!report.Success) return;
            report.PrefabPath = prefabPath;

            foreach (var old in KilnFiles.Leftovers(folder, manifest.Name, plan))
                report.Warn($"{old} is from an earlier import and no longer used");
        }

        /// <summary>Only folders below Assets: a package or a path outside the project is not ours to write.</summary>
        internal static string CheckFolder(string folder, KilnReport report)
        {
            var clean = folder.Replace('\\', '/').TrimEnd('/');
            var parts = clean.Split('/');
            if (parts[0] == "Assets" && parts.All(p => p.Length > 0 && p != "." && p != ".." && p.Trim() == p &&
                                                       p.IndexOfAny(Path.GetInvalidFileNameChars()) < 0))
                return clean;
            report.Error($"the target folder must be below Assets, like {DefaultRoot}/Chair, not \"{folder}\"");
            return null;
        }
    }
}
