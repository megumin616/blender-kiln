using System.IO;
using System.Linq;
using System.Text;
using NUnit.Framework;
using UnityEngine;

namespace BlenderKiln.Tests
{
    /// <summary>The manifest and command line checks. Nothing here imports an asset.</summary>
    [Category("Pure")]
    public sealed class ManifestTests
    {
        KilnExport export;

        [SetUp]
        public void SetUp() => export = new KilnExport(true);

        [TearDown]
        public void TearDown() => export.Dispose();

        KilnManifest Load(out KilnReport report)
        {
            report = new KilnReport();
            return KilnManifest.Load(export.ManifestPath, report);
        }

        void Fails(string message)
        {
            Assert.That(Load(out var report), Is.Null);
            Assert.That(string.Join("\n", report.Errors), Does.Contain(message));
        }

        [Test]
        public void ReadsEveryField()
        {
            var manifest = Load(out var report);
            Assert.That(report.Errors, Is.Empty);
            Assert.That(report.Warnings, Is.Empty);
            Assert.That(manifest.Name, Is.EqualTo("axis-marker"));
            Assert.That(manifest.BoundsMin, Is.EqualTo(new Vector3(-0.1f, 0, -0.1f)));
            Assert.That(manifest.BoundsMax, Is.EqualTo(new Vector3(0.5f, 0.9f, 0.7f)));
            Assert.That(manifest.Triangles, Is.EqualTo(48));
            Assert.That(manifest.Materials.Select(m => m.Name), Is.EqualTo(new[] { "M_Body", "Mark X", "Mark Y", "Mark Z" }));

            var body = manifest.Materials[0];
            Assert.That(body.Metallic, Is.EqualTo(0.3f));
            Assert.That(body.Roughness, Is.EqualTo(0.8f));
            Assert.That(body.NormalScale, Is.EqualTo(0.7f));
            Assert.That(body.Textures.Count, Is.EqualTo(4));
            Assert.That(body.Textures[KilnTextureSlot.Occlusion], Is.EqualTo(body.Textures[KilnTextureSlot.MetallicSmoothness]));

            var glow = manifest.Materials[2];
            Assert.That(glow.AlphaMode, Is.EqualTo(KilnAlphaMode.Mask));
            Assert.That(glow.AlphaCutoff, Is.EqualTo(0.3f));
            Assert.That(glow.DoubleSided, Is.True);
            Assert.That(glow.Emissive.g, Is.EqualTo(2));
            Assert.That(manifest.Materials[3].AlphaMode, Is.EqualTo(KilnAlphaMode.Blend));
        }

        [Test]
        public void FillsOptionalFields()
        {
            var plain = Load(out _).Materials[1];
            Assert.That(plain.NormalScale, Is.EqualTo(1));
            Assert.That(plain.AlphaCutoff, Is.EqualTo(0.5f));
            Assert.That(plain.DoubleSided, Is.False);
            Assert.That(plain.Emissive.maxColorComponent, Is.EqualTo(0));
            Assert.That(plain.Textures, Is.Empty);
        }

        [TestCase("\"schema\": 1", "\"schema\": 2", "schema 2 is not supported")]
        [TestCase("\"schema\": 1, ", "", "schema is missing")]
        [TestCase("\"name\": \"axis-marker\"", "\"name\": \"--\"", "no letters or digits")]
        [TestCase("\"name\": \"axis-marker\"", "\"name\": 5", "name must be a text")]
        [TestCase("\"axis-marker_game.fbx\"", "\"../axis-marker_game.fbx\"", "below the manifest folder")]
        [TestCase("\"axis-marker_game.fbx\"", "\"C:/axis-marker_game.fbx\"", "below the manifest folder")]
        [TestCase("\"axis-marker_game.fbx\"", "\"axis-marker_game.glb\"", "must be a .fbx file")]
        [TestCase("\"axis-marker_game.fbx\"", "\"other.fbx\"", "file not found")]
        [TestCase("Textures/T_AxisMarker_Body_BaseColor.png", "Textures/gone.png", "file not found")]
        [TestCase("Textures/T_AxisMarker_Body_BaseColor.png", "Textures\\\\T_AxisMarker_Body_BaseColor.png", "\"/\" between folders")]
        [TestCase("\"min\": [-0.1, 0.0, -0.1]", "\"min\": [-0.1, 0.0]", "bounds.min must be a list of 3 numbers")]
        [TestCase("\"min\": [-0.1, 0.0, -0.1]", "\"min\": [-0.1, 1.0, -0.1]", "larger than bounds.max on Y")]
        [TestCase("\"min\": [-0.1, 0.0, -0.1]", "\"min\": [-0.1, 1e99, -0.1]", "bounds.min must be a list of 3 numbers")]
        [TestCase("\"triangles\": 48", "\"triangles\": 0", "triangles must be a whole number")]
        [TestCase("\"triangles\": 48", "\"triangles\": 4.5", "triangles must be a whole number")]
        [TestCase("\"triangles\": 48", "\"triangles\": \"48\"", "triangles must be a number")]
        [TestCase("\"animated\": false", "\"animated\": 0", "animated must be true or false")]
        [TestCase("\"metallic\": 0.3, ", "", "material \"M_Body\" metallic is missing")]
        [TestCase("\"metallic\": 0.3", "\"metallic\": 1.3", "metallic must be from 0 to 1")]
        [TestCase("[0.36, 0.19, 0.08, 1.0]", "[0.36, 0.19, 0.08]", "baseColor must be a list of 4 numbers")]
        [TestCase("[0.5, 2.0, 0.25]", "[0.5, -2.0, 0.25]", "emissive must be 0 or more")]
        [TestCase("\"MASK\"", "\"CUTOUT\"", "alphaMode must be OPAQUE, MASK or BLEND")]
        [TestCase("\"Mark X\"", "\"M_Body\"", "is listed 2 times")]
        [TestCase("\"normal\": \"Textures/T_AxisMarker_Body_Normal_Unity.png\"",
            "\"normal\": \"Textures/T_AxisMarker_Body_BaseColor.png\"", "different import settings")]
        [TestCase("\"schema\": 1,", "\"schema\": 1, \"schema\": 1,", "appears twice")]
        [TestCase("\"schema\": 1,", "\"schema\": 1", "line 2, column")]
        public void RejectsAWrongManifest(string from, string to, string message)
        {
            export.Change(from, to);
            Fails(message);
        }

        [Test]
        public void RejectsAMissingManifest()
        {
            File.Delete(export.ManifestPath);
            Fails("manifest not found");
        }

        [Test]
        public void RejectsAnEmptyManifest()
        {
            export.WriteManifest("");
            Fails("not valid JSON");
        }

        [Test]
        public void RejectsTextThatIsNotUtf8()
        {
            File.WriteAllBytes(export.ManifestPath, Encoding.Unicode.GetBytes(KilnExport.Manifest).Prepend((byte)0xC3).ToArray());
            Assert.That(Load(out var report), Is.Null);
            Assert.That(report.Errors, Is.Not.Empty);
        }

        [Test]
        public void RejectsAnEmptyTextureFile()
        {
            File.WriteAllBytes(export.TexturePath(KilnExport.TextureFiles[0]), new byte[0]);
            Fails("file is empty");
        }

        [Test]
        public void RejectsTwoTexturesThatBecomeOneAsset()
        {
            Directory.CreateDirectory(Path.Combine(export.Folder, "Other"));
            File.WriteAllText(Path.Combine(export.Folder, "Other", KilnExport.TextureFiles[0]), "x");
            export.Change("Textures/T_AxisMarker_MarkY_Emissive.png", "Other/T_AxisMarker_Body_BaseColor.png");
            Fails("would become the same asset");
        }

        [Test]
        public void ReportsAllProblemsAtOnce()
        {
            export.Change("\"triangles\": 48", "\"triangles\": 0").Change("\"MASK\"", "\"CUTOUT\"")
                .Change("\"axis-marker_game.fbx\"", "\"other.fbx\"");
            Load(out var report);
            Assert.That(report.Errors.Count, Is.EqualTo(3));
        }

        [Test]
        public void IgnoresAnUnknownTextureSlotWithAWarning()
        {
            export.Change("\"emissive\": \"Textures", "\"sheen\": \"Textures");
            Assert.That(Load(out var report), Is.Not.Null);
            Assert.That(report.Warnings.Single(), Does.Contain("sheen"));
        }

        [Test]
        public void AcceptsOneFileForBaseColourAndEmission()
        {
            export.Change("T_AxisMarker_MarkY_Emissive.png", "T_AxisMarker_Body_BaseColor.png");
            Assert.That(Load(out var report), Is.Not.Null, report.ToString());
        }

        [Test]
        public void AcceptsAByteOrderMarkAndOtherLanguages()
        {
            File.WriteAllText(export.ManifestPath, KilnExport.Manifest.Replace("Mark X", "ไม้สัก"), new UTF8Encoding(true));
            Assert.That(Load(out var report), Is.Not.Null, report.ToString());
        }

        [Test]
        public void ReadsMovingGroupsAndLevels()
        {
            export.Moving(false);
            var manifest = Load(out var report);
            Assert.That(manifest, Is.Not.Null, report.ToString());
            Assert.That(manifest.Levels.Select(l => l.Triangles), Is.EqualTo(new[] { 48, 48, 48 }));
            Assert.That(manifest.Moving.Select(g => g.Id), Is.EqualTo(new[] { "m1", "m2" }));
            Assert.That(manifest.Moving[1].Meshes[2].Mesh, Is.EqualTo("SM_AxisMarker__m2_LOD2"));
        }

        [Test]
        public void AModelThatStandsStillHasNoMovingGroups()
        {
            export.Change("\"animated\"", "\"lods\": [{ \"level\": 0, \"mesh\": \"any\", \"triangles\": 48 }], \"animated\"");
            var manifest = Load(out var report);
            Assert.That(manifest, Is.Not.Null, report.ToString());
            Assert.That(manifest.Moving, Is.Empty);
            Assert.That(manifest.Levels, Is.Empty);
        }

        [TestCase("\"id\": \"m2\"", "\"id\": \"m1\"", "moving \"m1\" is listed 2 times")]
        [TestCase("SM_AxisMarker__m2_LOD0", "SM_AxisMarker__m1_LOD0", "belongs to 2 moving groups")]
        [TestCase("\"level\": 2, \"mesh\": \"SM_AxisMarker__m1_LOD2\"", "\"level\": 3, \"mesh\": \"SM_AxisMarker__m1_LOD2\"", "level must be 2, not 3")]
        [TestCase(",\n      { \"level\": 2, \"mesh\": \"SM_AxisMarker__m1_LOD2\", \"triangles\": 12 }", "", "has 2 meshes, the model has 3 levels")]
        [TestCase("\"mesh\": \"SM_AxisMarker__m1_LOD1\", \"triangles\": 12", "\"mesh\": \"SM_AxisMarker__m1_LOD1\"", "triangles is missing")]
        [TestCase("\"mesh\": \"SM_AxisMarker__m1_LOD1\"", "\"mesh\": 5", "mesh must be a text")]
        public void RejectsAWrongMovingList(string from, string to, string message)
        {
            export.Moving(false);
            File.WriteAllText(export.ManifestPath, File.ReadAllText(export.ManifestPath).Replace("\r\n", "\n"));
            export.Change(from, to);
            Fails(message);
        }

        [TestCase("wooden-chair", "WoodenChair")]
        [TestCase("M_Metal_Rusted", "Metal_Rusted")]
        [TestCase("Wood.001", "Wood001")]
        [TestCase("old  oak (dark)", "OldOakDark")]
        public void NamesFollowTheTextureRule(string name, string expected) =>
            Assert.That(KilnNames.Words(name), Is.EqualTo(expected));

        [Test]
        public void MaterialNamesStayApart()
        {
            var names = KilnNames.Materials("Chair", new[] { "M_Wood", "Wood", "wood" });
            Assert.That(names.Values.Distinct(System.StringComparer.OrdinalIgnoreCase).Count(), Is.EqualTo(3));
            var reversed = KilnNames.Materials("Chair", new[] { "wood", "Wood", "M_Wood" });
            Assert.That(reversed, Is.EquivalentTo(names), "the order in the manifest must not matter");
        }

        [Test]
        public void ReadsTheCommandLine()
        {
            Assert.That(KilnBatch.Read(new[] { "Unity.exe", "-batchmode", "-kilnManifest", "a.json", "-kilnManifest", "b.json",
                "-kilnFolder", "Assets/Props" }, out var manifests, out var folder, out _), Is.True);
            Assert.That(manifests, Is.EqualTo(new[] { "a.json", "b.json" }));
            Assert.That(folder, Is.EqualTo("Assets/Props"));
        }

        [TestCase("no -kilnManifest", "Unity.exe", "-batchmode")]
        [TestCase("needs a value", "-kilnManifest")]
        [TestCase("needs a value", "-kilnManifest", "-kilnFolder", "Assets/A")]
        [TestCase("unknown option", "-kilnManifset", "a.json")]
        public void RejectsAWrongCommandLine(string message, params string[] args)
        {
            Assert.That(KilnBatch.Read(args, out _, out _, out var problem), Is.False);
            Assert.That(problem, Does.Contain(message));
        }

        [TestCase("Assets/Kiln/Chair", true)]
        [TestCase("Assets/", true)]
        [TestCase("Packages/a", false)]
        [TestCase("Assets/../x", false)]
        [TestCase("C:/x", false)]
        [TestCase("", false)]
        public void WritesOnlyBelowAssets(string folder, bool allowed) =>
            Assert.That(KilnImporter.CheckFolder(folder, new KilnReport()) != null, Is.EqualTo(allowed));
    }
}
