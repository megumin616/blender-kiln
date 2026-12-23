using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using NUnit.Framework;
using UnityEditor;
using UnityEngine;

namespace BlenderKiln.Tests
{
    /// <summary>
    /// Imports real exports from Blender: every *_game.json below the folder in the environment variable
    /// KILN_SAMPLES. Without exports the test is ignored, never passed.
    /// </summary>
    [Category("Samples")]
    public sealed class SampleTests
    {
        const string Root = "Assets/KilnTests_Samples";

        static IEnumerable<TestCaseData> Samples()
        {
            var folder = Environment.GetEnvironmentVariable("KILN_SAMPLES");
            var files = !string.IsNullOrEmpty(folder) && Directory.Exists(folder)
                ? Directory.GetFiles(folder, "*_game.json", SearchOption.AllDirectories)
                : new string[0];
            if (files.Length == 0)
                yield return new TestCaseData("").SetName("RealExport(none)")
                    .Ignore("no *_game.json below KILN_SAMPLES: real Blender exports were not tested");
            foreach (var file in files.OrderBy(f => f, StringComparer.Ordinal))
                yield return new TestCaseData(file).SetName($"RealExport({Path.GetRelativePath(folder, file).Replace('\\', '/')})");
        }

        [TearDown]
        public void TearDown() => AssetDatabase.DeleteAsset(Root);

        [TestCaseSource(nameof(Samples))]
        public void RealExport(string manifest)
        {
            var folder = $"{Root}/{Guid.NewGuid():N}";
            var report = KilnImporter.Import(manifest, folder);
            Assert.That(report.Success, Is.True, report.ToString());
            foreach (var warning in report.Warnings) TestContext.WriteLine("warning: " + warning);

            var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(report.PrefabPath);
            var box = prefab.GetComponentInChildren<BoxCollider>();
            Assert.That(prefab.transform.localRotation, Is.EqualTo(Quaternion.identity));
            Assert.That(prefab.transform.localScale, Is.EqualTo(Vector3.one));
            Assert.That((box.size - (report.MeasuredMax - report.MeasuredMin)).magnitude, Is.LessThan(2e-3f));

            // The textures inside the FBX must not become assets of their own next to ours.
            var made = report.TexturePaths.Concat(report.MaterialPaths).Append(report.ModelPath).Append(report.PrefabPath)
                .Select(Path.GetFileName);
            Assert.That(Directory.GetFileSystemEntries(folder).Select(Path.GetFileName).Where(f => !f.EndsWith(".meta")),
                Is.EquivalentTo(made));

            var guid = AssetDatabase.AssetPathToGUID(report.PrefabPath);
            Assert.That(KilnImporter.Import(manifest, folder).Success, Is.True, "second import");
            Assert.That(AssetDatabase.AssetPathToGUID(report.PrefabPath), Is.EqualTo(guid));
        }
    }
}
