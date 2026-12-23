using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;

namespace BlenderKiln
{
    /// <summary>
    /// Copies of the assets that an import may write, kept outside Assets. A failed import puts them back and
    /// removes what it made, so a bad export never reaches prefabs that already use the model.
    /// </summary>
    sealed class KilnBackup
    {
        internal const string Root = "Library/KilnBackup";

        readonly List<string> assets;

        /// <summary>Full path of the folder with the copies.</summary>
        public string Folder { get; }

        /// <param name="assetPaths">In the order in which Unity has to import them: an asset after the ones it uses.</param>
        public KilnBackup(IEnumerable<string> assetPaths)
        {
            assets = assetPaths.ToList();
            Folder = Path.GetFullPath($"{Root}/{DateTime.UtcNow:yyyyMMdd-HHmmss}-{Guid.NewGuid().ToString("N").Substring(0, 8)}");
            try
            {
                Directory.CreateDirectory(Folder);
                // Not File.Copy: a copy that is read-only like its original could not be deleted.
                foreach (var file in assets.SelectMany(Files).Where(File.Exists))
                    File.WriteAllBytes(CopyOf(file), File.ReadAllBytes(file));
            }
            catch
            {
                Discard(new KilnReport());
                throw;
            }
        }

        /// <summary>Removes the copies.</summary>
        public void Discard(KilnReport report)
        {
            try
            {
                if (Directory.Exists(Folder)) Directory.Delete(Folder, true);
                if (Directory.Exists(Root) && !Directory.EnumerateFileSystemEntries(Root).Any()) Directory.Delete(Root);
            }
            catch (Exception e) when (e is IOException || e is UnauthorizedAccessException)
            {
                report.Warn($"the copies in {Folder} are no longer needed but could not be deleted: {e.Message}");
            }
        }

        /// <summary>Makes every asset as it was. When that fails, the report says so and the copies stay.</summary>
        public void Restore(KilnReport report)
        {
            var reasons = new Dictionary<string, string>();
            void Try(string asset, Action action)
            {
                try
                {
                    action();
                }
                catch (Exception e)
                {
                    reasons[asset] = e.Message;
                }
            }

            // First all files, then the imports, because the assets use each other.
            var toImport = new List<string>();
            foreach (var asset in assets)
                Try(asset, () =>
                {
                    if (!Files(asset).All(IsAsBefore))
                    {
                        if (File.Exists(CopyOf(asset))) toImport.Add(asset);
                        else AssetDatabase.DeleteAsset(asset);
                        foreach (var file in Files(asset)) PutBack(file);
                    }
                    else if (ForgetUnsaved(asset)) toImport.Add(asset);
                });
            foreach (var asset in toImport) Try(asset, () => KilnFiles.Import(asset));

            var wrong = new List<string>();
            foreach (var asset in assets)
            {
                var good = false;
                Try(asset, () => good = Files(asset).All(IsAsBefore));
                if (!good) wrong.Add(reasons.TryGetValue(asset, out var reason) ? $"{asset} ({reason.Trim()})" : asset);
            }

            if (wrong.Count == 0) Discard(report);
            else
                report.Error($"these files could not be put back as they were before the import: {string.Join(", ", wrong)}. " +
                             $"Copies of the old files are in {Folder}; a file without a copy there is new and can be deleted");
        }

        static string[] Files(string asset) => new[] { asset, asset + ".meta" };

        string CopyOf(string file) => Path.Combine(Folder, Path.GetFileName(file));

        bool IsAsBefore(string file) => File.Exists(CopyOf(file))
            ? File.Exists(file) && File.ReadAllBytes(file).AsSpan().SequenceEqual(File.ReadAllBytes(CopyOf(file)))
            : !File.Exists(file);

        void PutBack(string file)
        {
            if (IsAsBefore(file)) return;
            if (File.Exists(CopyOf(file))) File.WriteAllBytes(file, File.ReadAllBytes(CopyOf(file)));
            else File.Delete(file);
        }

        /// <summary>Changes that only exist in memory would reach the file with the next save of the project.</summary>
        static bool ForgetUnsaved(string asset)
        {
            var objects = new List<UnityEngine.Object> { AssetImporter.GetAtPath(asset) };
            if (AssetDatabase.IsMainAssetAtPathLoaded(asset)) objects.AddRange(AssetDatabase.LoadAllAssetsAtPath(asset));
            var unsaved = objects.Where(o => o != null && EditorUtility.IsDirty(o)).ToList();
            unsaved.ForEach(EditorUtility.ClearDirty);
            return unsaved.Count > 0;
        }
    }
}
