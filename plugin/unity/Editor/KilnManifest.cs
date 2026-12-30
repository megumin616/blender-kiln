using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using UnityEngine;

namespace BlenderKiln
{
    enum KilnTextureSlot { BaseColor, Normal, MetallicSmoothness, Occlusion, Emissive }

    /// <summary>How Unity has to read the file. One file can have only one role.</summary>
    enum KilnTextureRole { Color, Normal, Data }

    enum KilnAlphaMode { Opaque, Mask, Blend }

    sealed class KilnMaterial
    {
        public string Name;
        public Color BaseColor;
        public float Metallic;
        public float Roughness;
        public Color Emissive;
        public float NormalScale;
        public KilnAlphaMode AlphaMode;
        public float AlphaCutoff;
        public bool DoubleSided;

        /// <summary>Paths as written in the manifest, relative to it.</summary>
        public readonly Dictionary<KilnTextureSlot, string> Textures = new Dictionary<KilnTextureSlot, string>();
    }

    /// <summary>One level of detail: its still mesh, and the triangles of everything it draws, still and moving.</summary>
    sealed class KilnLevel
    {
        public string Mesh;
        public int Triangles;
    }

    /// <summary>One group of parts that moves as one, with its mesh at every level.</summary>
    sealed class KilnMovingGroup
    {
        public string Id;
        public readonly List<KilnLevel> Meshes = new List<KilnLevel>();
    }

    /// <summary>
    /// A checked name_game.json (schema 1). Load collects every problem at once, so one failed import
    /// is enough to see all that is wrong with an export.
    /// </summary>
    sealed class KilnManifest
    {
        public const int Schema = 1;

        static readonly Dictionary<string, KilnTextureSlot> Slots = new Dictionary<string, KilnTextureSlot>
        {
            { "baseColor", KilnTextureSlot.BaseColor },
            { "normal", KilnTextureSlot.Normal },
            { "metallicSmoothness", KilnTextureSlot.MetallicSmoothness },
            { "occlusion", KilnTextureSlot.Occlusion },
            { "emissive", KilnTextureSlot.Emissive },
        };

        static readonly string[] TextureExtensions = { ".png", ".jpg", ".jpeg", ".tga", ".tif", ".tiff", ".exr" };

        public string Directory;
        public string Name;
        public string Fbx;
        public Vector3 BoundsMin;
        public Vector3 BoundsMax;
        public int Triangles;
        public bool Animated;
        public bool VertexColors;
        public readonly List<KilnMaterial> Materials = new List<KilnMaterial>();

        /// <summary>What moves by itself. Empty for a model that stands still, and then Levels is not read either.</summary>
        public readonly List<KilnMovingGroup> Moving = new List<KilnMovingGroup>();

        /// <summary>The levels of a model with moving groups. Empty when it has no levels.</summary>
        public readonly List<KilnLevel> Levels = new List<KilnLevel>();

        KilnReport report;

        public string Absolute(string relative) =>
            Path.GetFullPath(Path.Combine(Directory, relative.Replace('/', Path.DirectorySeparatorChar)));

        public static KilnTextureRole RoleOf(KilnTextureSlot slot)
        {
            switch (slot)
            {
                case KilnTextureSlot.BaseColor:
                case KilnTextureSlot.Emissive: return KilnTextureRole.Color;
                case KilnTextureSlot.Normal: return KilnTextureRole.Normal;
                default: return KilnTextureRole.Data;
            }
        }

        /// <summary>Returns null, with the reasons in the report, when the manifest cannot be used.</summary>
        public static KilnManifest Load(string path, KilnReport report)
        {
            string text;
            try
            {
                path = Path.GetFullPath(path);
                if (!File.Exists(path))
                {
                    report.Error($"manifest not found: {path}");
                    return null;
                }

                text = File.ReadAllText(path, new UTF8Encoding(false, true));
            }
            catch (Exception e) when (e is IOException || e is UnauthorizedAccessException ||
                                      e is ArgumentException || e is NotSupportedException)
            {
                // A decoding error is an ArgumentException too: the file is not UTF-8.
                report.Error($"cannot read the manifest {path}: {e.Message}");
                return null;
            }

            object json;
            try
            {
                json = KilnJson.Parse(text);
            }
            catch (KilnJsonException e)
            {
                report.Error($"the manifest is not valid JSON, {e.Message}");
                return null;
            }

            if (!(json is Dictionary<string, object> root))
            {
                report.Error("the manifest must be a JSON object");
                return null;
            }

            var manifest = new KilnManifest { Directory = Path.GetDirectoryName(path), report = report };
            var before = report.Errors.Count;
            manifest.Read(root);
            return report.Errors.Count == before ? manifest : null;
        }

        void Read(Dictionary<string, object> root)
        {
            // Another schema may mean anything by the same field names: stop here.
            var schema = Number(root, "schema", "schema");
            if (schema == null) return;
            if (schema != Schema)
            {
                report.Error($"schema {schema} is not supported, this importer reads schema {Schema}");
                return;
            }

            Name = Text(root, "name", "name");
            if (Name != null && KilnNames.Words(Name).Length == 0)
                report.Error($"name \"{Name}\" has no letters or digits to name the assets with");

            Fbx = RelativeFile(root, "fbx", "fbx", new[] { ".fbx" });

            if (Get(root, "bounds", "bounds") is Dictionary<string, object> bounds)
            {
                var min = Numbers(bounds, "min", "bounds.min", 3);
                var max = Numbers(bounds, "max", "bounds.max", 3);
                if (min != null && max != null)
                {
                    BoundsMin = new Vector3(min[0], min[1], min[2]);
                    BoundsMax = new Vector3(max[0], max[1], max[2]);
                    for (var i = 0; i < 3; i++)
                        if (min[i] > max[i])
                            report.Error($"bounds.min is larger than bounds.max on {"XYZ"[i]} ({min[i]} > {max[i]})");
                    if (BoundsMin == BoundsMax) report.Error("bounds have no size");
                }
            }
            else if (root.ContainsKey("bounds")) report.Error("bounds must be an object with min and max");

            var triangles = Number(root, "triangles", "triangles");
            if (triangles != null)
            {
                if (triangles < 1 || triangles > int.MaxValue || triangles != Math.Floor(triangles.Value))
                    report.Error($"triangles must be a whole number above 0, not {triangles}");
                else Triangles = (int)triangles.Value;
            }

            Animated = Flag(root, "animated", "animated");
            VertexColors = Flag(root, "vertexColors", "vertexColors");

            if (Get(root, "materials", "materials") is List<object> materials)
            {
                for (var i = 0; i < materials.Count; i++)
                {
                    if (materials[i] is Dictionary<string, object> entry) ReadMaterial(entry, $"materials[{i}]");
                    else report.Error($"materials[{i}] must be an object");
                }
            }
            else if (root.ContainsKey("materials")) report.Error("materials must be a list");

            foreach (var twice in Materials.GroupBy(m => m.Name, StringComparer.Ordinal).Where(g => g.Count() > 1))
                report.Error($"material \"{twice.Key}\" is listed {twice.Count()} times");
            CheckTextureRoles();
            if (root.ContainsKey("moving")) ReadMoving(root);
        }

        /// <summary>
        /// "moving" says which meshes are groups of their own, "lods" which levels there are. A model without
        /// moving groups needs neither: Unity finds its levels by the names in the FBX.
        /// </summary>
        void ReadMoving(Dictionary<string, object> root)
        {
            if (!(root["moving"] is List<object> groups))
            {
                report.Error("moving must be a list");
                return;
            }

            if (groups.Count == 0) return;
            if (root.TryGetValue("lods", out var lods))
            {
                if (lods is List<object> levels) ReadLevels(levels, "lods", Levels);
                else report.Error("lods must be a list");
            }

            for (var i = 0; i < groups.Count; i++)
            {
                var where = $"moving[{i}]";
                if (!(groups[i] is Dictionary<string, object> entry))
                {
                    report.Error($"{where} must be an object");
                    continue;
                }

                var group = new KilnMovingGroup { Id = Text(entry, "id", $"{where}.id") };
                if (group.Id != null) where = $"moving \"{group.Id}\"";
                if (Get(entry, "meshes", $"{where} meshes") is List<object> meshes) ReadLevels(meshes, $"{where} meshes", group.Meshes);
                else if (entry.ContainsKey("meshes")) report.Error($"{where} meshes must be a list");
                // A group that is missing at one level would vanish there.
                if (group.Meshes.Count > 0 && group.Meshes.Count != Math.Max(1, Levels.Count))
                    report.Error($"{where} has {group.Meshes.Count} meshes, the model has {Math.Max(1, Levels.Count)} levels");
                Moving.Add(group);
            }

            foreach (var twice in Moving.GroupBy(g => g.Id, StringComparer.Ordinal).Where(g => g.Key != null && g.Count() > 1))
                report.Error($"moving \"{twice.Key}\" is listed {twice.Count()} times");
            foreach (var twice in Moving.SelectMany(g => g.Meshes).GroupBy(m => m.Mesh, StringComparer.Ordinal).Where(g => g.Key != null && g.Count() > 1))
                report.Error($"mesh \"{twice.Key}\" belongs to {twice.Count()} moving groups or levels");
        }

        /// <summary>A list with one mesh a level: level 0 first, none left out.</summary>
        void ReadLevels(List<object> entries, string where, List<KilnLevel> into)
        {
            for (var i = 0; i < entries.Count; i++)
            {
                if (!(entries[i] is Dictionary<string, object> entry))
                {
                    report.Error($"{where}[{i}] must be an object");
                    continue;
                }

                var level = Number(entry, "level", $"{where}[{i}].level");
                if (level != null && level != i) report.Error($"{where}[{i}].level must be {i}, not {level}");
                var triangles = Number(entry, "triangles", $"{where}[{i}].triangles");
                if (triangles != null && (triangles < 1 || triangles > int.MaxValue || triangles != Math.Floor(triangles.Value)))
                {
                    report.Error($"{where}[{i}].triangles must be a whole number above 0, not {triangles}");
                    triangles = null;
                }

                into.Add(new KilnLevel { Mesh = Text(entry, "mesh", $"{where}[{i}].mesh"), Triangles = (int)(triangles ?? 0) });
            }
        }

        void ReadMaterial(Dictionary<string, object> entry, string where)
        {
            var name = Text(entry, "name", $"{where}.name");
            if (name != null) where = $"material \"{name}\"";
            var material = new KilnMaterial { Name = name ?? where };

            var color = Numbers(entry, "baseColor", $"{where} baseColor", 4);
            if (color != null)
            {
                InRange(color, 0, 1, $"{where} baseColor");
                material.BaseColor = new Color(color[0], color[1], color[2], color[3]);
            }

            material.Metallic = Fraction(entry, "metallic", where, null);
            material.Roughness = Fraction(entry, "roughness", where, null);
            material.AlphaCutoff = Fraction(entry, "alphaCutoff", where, 0.5f);
            material.DoubleSided = Flag(entry, "doubleSided", $"{where} doubleSided");
            material.NormalScale = entry.ContainsKey("normalScale")
                ? (float)(Number(entry, "normalScale", $"{where} normalScale") ?? 1)
                : 1;

            if (entry.ContainsKey("emissive"))
            {
                var emissive = Numbers(entry, "emissive", $"{where} emissive", 3);
                if (emissive != null)
                {
                    InRange(emissive, 0, float.MaxValue, $"{where} emissive");
                    material.Emissive = new Color(emissive[0], emissive[1], emissive[2], 1);
                }
            }

            switch (Text(entry, "alphaMode", $"{where} alphaMode"))
            {
                case null: break;
                case "OPAQUE": material.AlphaMode = KilnAlphaMode.Opaque; break;
                case "MASK": material.AlphaMode = KilnAlphaMode.Mask; break;
                case "BLEND": material.AlphaMode = KilnAlphaMode.Blend; break;
                case var other:
                    report.Error($"{where} alphaMode must be OPAQUE, MASK or BLEND, not \"{other}\"");
                    break;
            }

            if (entry.TryGetValue("textures", out var value))
            {
                if (value is Dictionary<string, object> textures) ReadTextures(textures, material, where);
                else report.Error($"{where} textures must be an object");
            }

            Materials.Add(material);
        }

        void ReadTextures(Dictionary<string, object> textures, KilnMaterial material, string where)
        {
            foreach (var key in textures.Keys)
            {
                if (!Slots.TryGetValue(key, out var slot))
                {
                    report.Warn($"{where} has an unknown texture slot \"{key}\", it is ignored");
                    continue;
                }

                var file = RelativeFile(textures, key, $"{where} texture {key}", TextureExtensions);
                if (file != null) material.Textures.Add(slot, file);
            }
        }

        /// <summary>One file is one asset with one set of import settings, so its uses have to agree.</summary>
        void CheckTextureRoles()
        {
            var uses = Materials.SelectMany(m => m.Textures);
            foreach (var file in uses.GroupBy(t => t.Value, StringComparer.OrdinalIgnoreCase))
            {
                var roles = file.Select(t => RoleOf(t.Key)).Distinct().ToList();
                if (roles.Count > 1)
                    report.Error($"{file.Key} is used in slots that need different import settings " +
                                 $"({string.Join(", ", file.Select(t => t.Key).Distinct())})");
            }

            var assets = Materials.SelectMany(m => m.Textures.Values).Distinct(StringComparer.OrdinalIgnoreCase)
                .GroupBy(f => KilnNames.Texture(Path.GetFileName(f)), StringComparer.OrdinalIgnoreCase);
            foreach (var asset in assets.Where(a => a.Count() > 1))
                report.Error($"two textures would become the same asset {asset.Key}: {string.Join(", ", asset)}");
        }

        object Get(Dictionary<string, object> from, string key, string where)
        {
            if (from.TryGetValue(key, out var value)) return value;
            report.Error($"{where} is missing");
            return null;
        }

        string Text(Dictionary<string, object> from, string key, string where)
        {
            var value = Get(from, key, where);
            if (value is string text && text.Trim().Length > 0) return text;
            if (from.ContainsKey(key)) report.Error($"{where} must be a text that is not empty");
            return null;
        }

        double? Number(Dictionary<string, object> from, string key, string where)
        {
            var value = Get(from, key, where);
            // JSON has no infinity, but 1e999 parses to it, and 1e39 does not fit in a float.
            if (value is double number && Math.Abs(number) <= float.MaxValue) return number;
            if (from.ContainsKey(key)) report.Error($"{where} must be a number");
            return null;
        }

        float Fraction(Dictionary<string, object> from, string key, string where, float? missing)
        {
            if (missing != null && !from.ContainsKey(key)) return missing.Value;
            var number = Number(from, key, $"{where} {key}");
            if (number == null) return 0;
            InRange(new[] { (float)number }, 0, 1, $"{where} {key}");
            return (float)number;
        }

        bool Flag(Dictionary<string, object> from, string key, string where)
        {
            if (!from.TryGetValue(key, out var value)) return false;
            if (value is bool flag) return flag;
            report.Error($"{where} must be true or false");
            return false;
        }

        float[] Numbers(Dictionary<string, object> from, string key, string where, int count)
        {
            var value = Get(from, key, where);
            if (value is List<object> list && list.Count == count &&
                list.All(n => n is double d && Math.Abs(d) <= float.MaxValue))
                return list.Select(n => (float)(double)n).ToArray();
            if (from.ContainsKey(key)) report.Error($"{where} must be a list of {count} numbers");
            return null;
        }

        void InRange(float[] values, float min, float max, string where)
        {
            if (values.Any(v => v < min || v > max))
                report.Error($"{where} must be {(max < float.MaxValue ? $"from {min} to {max}" : $"{min} or more")}");
        }

        string RelativeFile(Dictionary<string, object> from, string key, string where, string[] extensions)
        {
            var file = Text(from, key, where);
            if (file == null) return null;
            if (file.IndexOfAny(new[] { '\\', ':', '*', '?', '"', '<', '>', '|' }) >= 0 || file[0] == '/' ||
                file.Split('/').Any(part => part == ".." || part.Length == 0))
            {
                report.Error($"{where} must be a path below the manifest folder with \"/\" between folders, not \"{file}\"");
                return null;
            }

            if (!extensions.Contains(Path.GetExtension(file), StringComparer.OrdinalIgnoreCase))
            {
                report.Error($"{where} must be a {string.Join(" or ", extensions)} file, not \"{file}\"");
                return null;
            }

            var info = new FileInfo(Absolute(file));
            if (!info.Exists) report.Error($"{where}: file not found: {info.FullName}");
            else if (info.Length == 0) report.Error($"{where}: file is empty: {info.FullName}");
            else return file;
            return null;
        }
    }
}
