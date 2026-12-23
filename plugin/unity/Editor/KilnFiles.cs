using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;

namespace BlenderKiln
{
    /// <summary>
    /// Files the importer may replace carry a mark in their .meta. Without it a model called "chair"
    /// could silently overwrite a hand-made SM_Chair.
    /// </summary>
    static class KilnFiles
    {
        const string Mark = "kiln:";

        public static string FullPath(string assetPath) => Path.GetFullPath(assetPath);

        /// <summary>Null when the asset may be written, else the reason it may not.</summary>
        public static string WhyNotWritable(string assetPath, string model)
        {
            if (Directory.Exists(FullPath(assetPath))) return $"{assetPath} is a folder";
            if (!File.Exists(FullPath(assetPath))) return null;
            var owner = Owner(assetPath);
            if (owner == model) return null;
            return owner == null
                ? $"{assetPath} already exists and was not made by this importer; move it or choose another folder"
                : $"{assetPath} belongs to the Kiln model \"{owner}\"; choose another folder";
        }

        public static string Owner(string assetPath)
        {
            var data = AssetImporter.GetAtPath(assetPath)?.userData;
            return data != null && data.StartsWith(Mark, StringComparison.Ordinal) ? data.Substring(Mark.Length) : null;
        }

        /// <summary>Marks an importer whose settings the caller still has to write.</summary>
        public static void SetOwner(AssetImporter importer, string model) => importer.userData = Mark + model;

        public static void MarkAndWrite(string assetPath, string model)
        {
            if (Owner(assetPath) == model) return;
            var importer = AssetImporter.GetAtPath(assetPath);
            SetOwner(importer, model);
            importer.SaveAndReimport();
        }

        /// <summary>Copies only when the content differs, so an unchanged file is not imported again.</summary>
        public static void Copy(string source, string assetPath)
        {
            var target = FullPath(assetPath);
            var bytes = File.ReadAllBytes(source);
            if (!File.Exists(target) || !bytes.AsSpan().SequenceEqual(File.ReadAllBytes(target)))
            {
                File.WriteAllBytes(target, bytes);
                Import(assetPath);
            }
            else if (AssetImporter.GetAtPath(assetPath) == null) Import(assetPath);
        }

        public static void Import(string assetPath) =>
            AssetDatabase.ImportAsset(assetPath, ImportAssetOptions.ForceUpdate | ImportAssetOptions.ForceSynchronousImport);

        /// <summary>Creates the folder and returns the ones that were new, outermost first.</summary>
        public static List<string> CreateFolder(string folder)
        {
            var created = new List<string>();
            var parts = folder.Split('/');
            var path = parts[0];
            foreach (var part in parts.Skip(1))
            {
                var next = $"{path}/{part}";
                if (!AssetDatabase.IsValidFolder(next))
                {
                    if (string.IsNullOrEmpty(AssetDatabase.CreateFolder(path, part)))
                        throw new IOException($"cannot create the folder {next}");
                    created.Add(next);
                }

                path = next;
            }

            return created;
        }

        /// <summary>Assets this model made earlier that the new export no longer has.</summary>
        public static IEnumerable<string> Leftovers(string folder, string model, ICollection<string> current) =>
            Directory.GetFiles(FullPath(folder))
                .Where(file => !file.EndsWith(".meta", StringComparison.OrdinalIgnoreCase))
                .Select(file => $"{folder}/{Path.GetFileName(file)}")
                .Where(path => !current.Contains(path, StringComparer.OrdinalIgnoreCase) && Owner(path) == model)
                .OrderBy(path => path, StringComparer.Ordinal);
    }
}
