using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;
using NUnit.Framework;
using UnityEditor;
using UnityEngine;
using UnityEngine.Experimental.Rendering;
using UnityEngine.TestTools;

namespace BlenderKiln.Tests
{
    /// <summary>Real imports of the made-up export in KilnExport.</summary>
    [Category("Import")]
    public sealed class ImportTests
    {
        const string Root = "Assets/KilnTests_Temp";
        const string Folder = Root + "/AxisMarker";
        const string Model = Folder + "/SM_AxisMarker.fbx";
        const string Prefab = Folder + "/PF_AxisMarker.prefab";

        KilnExport export;

        [SetUp]
        public void SetUp()
        {
            AssetDatabase.DeleteAsset(Root);
            export = new KilnExport();
        }

        [TearDown]
        public void TearDown()
        {
            AssetDatabase.DeleteAsset(Root);
            export.Dispose();
        }

        KilnReport Import()
        {
            var report = KilnImporter.Import(export.ManifestPath, Folder);
            Assert.That(report.Success, Is.True, report.ToString());
            return report;
        }

        KilnReport ImportFails(string message)
        {
            var report = KilnImporter.Import(export.ManifestPath, Folder);
            Assert.That(report.Success, Is.False, "the import should have failed");
            Assert.That(string.Join("\n", report.Errors), Does.Contain(message));
            return report;
        }

        static T Load<T>(string path) where T : UnityEngine.Object
        {
            var asset = AssetDatabase.LoadAssetAtPath<T>(path);
            Assert.That(asset, Is.Not.Null, path);
            return asset;
        }

        static Material Material(string name) => Load<Material>($"{Folder}/M_AxisMarker_{name}.mat");

        static TextureImporter Texture(int index) =>
            (TextureImporter)AssetImporter.GetAtPath($"{Folder}/{KilnExport.TextureFiles[index]}");

        static Texture2D TextureAsset(int index) => Load<Texture2D>($"{Folder}/{KilnExport.TextureFiles[index]}");

        static Dictionary<string, string> Contents() => Directory.GetFiles(Folder)
            .ToDictionary(Path.GetFileName, f => Convert.ToBase64String(File.ReadAllBytes(f)));

        static void Near(Vector3 found, Vector3 expected, float tolerance = 1e-3f) =>
            Assert.That((found - expected).magnitude, Is.LessThan(tolerance), $"found {found:F4}, expected {expected:F4}");

        static void Near(Color found, Color expected) => Assert.That(
            ((Vector4)found - (Vector4)expected).magnitude, Is.LessThan(1e-3f), $"found {found}, expected {expected}");

        // Size, axes, normals

        [Test]
        public void ModelHasTheSizeAndAxesOfTheManifest()
        {
            var report = Import();
            Assert.That(report.Warnings, Is.Empty);
            Near(report.MeasuredMin, new Vector3(-0.1f, 0, -0.1f));
            Near(report.MeasuredMax, new Vector3(0.5f, 0.9f, 0.7f));
        }

        [Test]
        public void ModelRootHasNoRotationOrScale()
        {
            Import();
            foreach (var transform in Load<GameObject>(Model).GetComponentsInChildren<Transform>(true))
            {
                Assert.That(transform.localPosition, Is.EqualTo(Vector3.zero), transform.name);
                Assert.That(Quaternion.Angle(transform.localRotation, Quaternion.identity), Is.LessThan(0.01f), transform.name);
                Near(transform.localScale, Vector3.one, 1e-4f);
            }
        }

        [Test]
        public void NormalsAndFacesPointOutward()
        {
            Import();
            var mesh = KilnModel.Sample(Load<GameObject>(Model));
            for (var i = 0; i < mesh.Triangles.Count; i += 3)
            {
                Vector3 a = mesh.Positions[mesh.Triangles[i]], b = mesh.Positions[mesh.Triangles[i + 1]],
                    c = mesh.Positions[mesh.Triangles[i + 2]];
                var face = Vector3.Cross(b - a, c - a).normalized;
                // By its corners: the boxes touch, so the middle of a face can lie on two of them.
                var part = KilnExport.Parts.Single(p => new[] { a, b, c }.All(v => IsCorner(v, p.Min, p.Max)));
                Assert.That(Vector3.Dot(face, (a + b + c) / 3 - (part.Min + part.Max) / 2), Is.GreaterThan(0), "face points inward");
                for (var corner = 0; corner < 3; corner++)
                    Assert.That(Vector3.Dot(face, mesh.Normals[mesh.Triangles[i + corner]]), Is.GreaterThan(0.99f), "normal does not follow its face");
            }
        }

        [Test]
        public void TriangleCountIsTheOneInTheManifest() => Assert.That(Import().MeasuredTriangles, Is.EqualTo(48));

        [Test]
        public void ModelImportSettingsFollowTheContract()
        {
            Import();
            var importer = (ModelImporter)AssetImporter.GetAtPath(Model);
            Assert.That(importer.globalScale, Is.EqualTo(1));
            Assert.That(importer.useFileUnits, Is.True);
            Assert.That(importer.bakeAxisConversion, Is.False);
            Assert.That(importer.isReadable, Is.False);
            Assert.That(importer.addCollider, Is.False);
            Assert.That(importer.importCameras || importer.importLights || importer.importBlendShapes, Is.False);
            Assert.That(importer.importNormals, Is.EqualTo(ModelImporterNormals.Import));
            Assert.That(importer.importTangents, Is.EqualTo(ModelImporterTangents.CalculateMikk));
            Assert.That(importer.animationType, Is.EqualTo(ModelImporterAnimationType.None));
            Assert.That(importer.importAnimation, Is.False);
        }

        [Test]
        public void SwappedAxesFail()
        {
            export.WriteFbx(p => new Vector3(p.x, p.z, p.y));
            ImportFails("Y should be Z");
        }

        [Test]
        public void AMirroredModelFails()
        {
            export.WriteFbx(p => new Vector3(-p.x, p.y, p.z));
            ImportFails("X should be -X");
        }

        [Test]
        public void ACentimetreModelFails()
        {
            export.WriteFbx(p => p * 0.01f);
            ImportFails("100 times too small");
        }

        [Test]
        public void FlippedNormalsFail()
        {
            export.WriteFbx(p => p, flipNormals: true);
            ImportFails("inside out");
        }

        [Test]
        public void AWrongTriangleCountFails()
        {
            export.Change("\"triangles\": 48", "\"triangles\": 60");
            ImportFails("48 triangles, the manifest says 60");
        }

        // Materials

        [Test]
        public void EachPartHasItsOwnMaterial()
        {
            Import();
            var renderer = Load<GameObject>(Prefab).GetComponentInChildren<MeshRenderer>();
            var mesh = renderer.GetComponent<MeshFilter>().sharedMesh;
            Assert.That(mesh.subMeshCount, Is.EqualTo(4));
            for (var i = 0; i < 4; i++)
            {
                var center = mesh.GetSubMesh(i).bounds.center;
                var part = KilnExport.Parts.OrderBy(p => ((p.Min + p.Max) / 2 - center).magnitude).First();
                var expected = $"M_AxisMarker_{KilnNames.Words(part.Material)}";
                Assert.That(AssetDatabase.GetAssetPath(renderer.sharedMaterials[i]), Is.EqualTo($"{Folder}/{expected}.mat"));
            }
        }

        [Test]
        public void MaterialsUseUrpLit()
        {
            foreach (var path in Import().MaterialPaths)
                Assert.That(Load<Material>(path).shader.name, Is.EqualTo("Universal Render Pipeline/Lit"));
        }

        [Test]
        public void BaseColourIsConvertedFromLinearToGamma()
        {
            Import();
            Near(Material("Body").GetColor("_BaseColor"), new Color(0.36f, 0.19f, 0.08f, 1).gamma);
            var see = Material("MarkZ").GetColor("_BaseColor");
            Near(see, new Color(0.05f, 0.05f, 0.8f, 0.5f).gamma);
            Assert.That(see.a, Is.EqualTo(0.5f).Within(1e-4f));
        }

        [Test]
        public void EmissionStaysLinearAndHdr()
        {
            Import();
            var glow = Material("MarkY");
            Near(glow.GetColor("_EmissionColor"), new Color(0.5f, 2, 0.25f, 1));
            Assert.That(glow.IsKeywordEnabled("_EMISSION"), Is.True);
            Assert.That(glow.GetTexture("_EmissionMap"), Is.EqualTo(TextureAsset(3)));
            Assert.That(Material("Body").IsKeywordEnabled("_EMISSION"), Is.False);
        }

        [Test]
        public void PackedMapIsNotMultipliedByTheFactorsAgain()
        {
            Import();
            var body = Material("Body"); // the manifest has metallic 0.3 and roughness 0.8 next to the map
            Assert.That(body.GetTexture("_MetallicGlossMap"), Is.EqualTo(TextureAsset(2)));
            Assert.That(body.GetFloat("_Smoothness"), Is.EqualTo(1));
            Assert.That(body.GetFloat("_Metallic"), Is.EqualTo(1));
            Assert.That(body.GetFloat("_SmoothnessTextureChannel"), Is.EqualTo(0));
            Assert.That(body.IsKeywordEnabled("_METALLICSPECGLOSSMAP"), Is.True);
        }

        [Test]
        public void WithoutAPackedMapTheFactorsAreUsed()
        {
            Import();
            var mark = Material("MarkX");
            Assert.That(mark.GetFloat("_Metallic"), Is.EqualTo(0.25f).Within(1e-4f));
            Assert.That(mark.GetFloat("_Smoothness"), Is.EqualTo(0.6f).Within(1e-4f));
            Assert.That(mark.IsKeywordEnabled("_METALLICSPECGLOSSMAP"), Is.False);
        }

        [Test]
        public void TexturesAreInTheirSlots()
        {
            Import();
            var body = Material("Body");
            Assert.That(body.GetTexture("_BaseMap"), Is.EqualTo(TextureAsset(0)));
            Assert.That(body.GetTexture("_BumpMap"), Is.EqualTo(TextureAsset(1)));
            Assert.That(body.GetFloat("_BumpScale"), Is.EqualTo(0.7f).Within(1e-4f));
            Assert.That(body.GetTexture("_OcclusionMap"), Is.EqualTo(TextureAsset(2)));
            Assert.That(body.GetFloat("_OcclusionStrength"), Is.EqualTo(1));
            Assert.That(body.IsKeywordEnabled("_NORMALMAP") && body.IsKeywordEnabled("_OCCLUSIONMAP"), Is.True);
        }

        [Test]
        public void AlphaModesAndSidesAreSet()
        {
            Import();
            Material body = Material("Body"), mask = Material("MarkY"), blend = Material("MarkZ");
            Assert.That(body.IsKeywordEnabled("_ALPHATEST_ON") || body.IsKeywordEnabled("_SURFACE_TYPE_TRANSPARENT"), Is.False);
            Assert.That(body.GetFloat("_Cull"), Is.EqualTo(2));
            Assert.That(mask.IsKeywordEnabled("_ALPHATEST_ON"), Is.True);
            Assert.That(mask.GetFloat("_Cutoff"), Is.EqualTo(0.3f).Within(1e-4f));
            Assert.That(mask.GetFloat("_Cull"), Is.EqualTo(0));
            Assert.That(blend.IsKeywordEnabled("_SURFACE_TYPE_TRANSPARENT"), Is.True);
            Assert.That(blend.renderQueue, Is.GreaterThanOrEqualTo(3000));
        }

        [Test]
        public void AMaterialThatIsNotInTheManifestFails()
        {
            export.WriteFbx(p => p, materials: new[] { "M_Body", "Mark X", "Mark Y", "Other" });
            var report = ImportFails("\"Other\", which is not in the manifest");
            Assert.That(string.Join("\n", report.Errors), Does.Contain("\"Mark Z\", which no mesh"));
        }

        // Textures

        [Test]
        public void ColourTexturesAreSrgb()
        {
            Import();
            foreach (var index in new[] { 0, 3 })
            {
                Assert.That(Texture(index).textureType, Is.EqualTo(TextureImporterType.Default));
                Assert.That(Texture(index).sRGBTexture, Is.True);
                Assert.That(GraphicsFormatUtility.IsSRGBFormat(TextureAsset(index).graphicsFormat), Is.True);
            }
        }

        [Test]
        public void PackedMapIsLinearWithItsAlpha()
        {
            Import();
            Assert.That(Texture(2).sRGBTexture, Is.False);
            Assert.That(Texture(2).alphaSource, Is.EqualTo(TextureImporterAlphaSource.FromInput));
            Assert.That(Texture(2).alphaIsTransparency, Is.False);
            Assert.That(GraphicsFormatUtility.IsSRGBFormat(TextureAsset(2).graphicsFormat), Is.False);
            Assert.That(GraphicsFormatUtility.HasAlphaChannel(TextureAsset(2).graphicsFormat), Is.True);
        }

        [Test]
        public void NormalMapIsANormalMap()
        {
            Import();
            Assert.That(Texture(1).textureType, Is.EqualTo(TextureImporterType.NormalMap));
            Assert.That(Texture(1).convertToNormalmap, Is.False);
            Assert.That(Texture(1).flipGreenChannel, Is.False);
            Assert.That(Texture(1).GetPlatformTextureSettings("Standalone").format, Is.EqualTo(TextureImporterFormat.BC5));
        }

        [Test]
        public void TexturesKeepTheirSizeAndHaveMipmaps()
        {
            export.WriteTexture(KilnExport.TextureFiles[0], new Color32(200, 180, 160, 255), 4096);
            Import();
            Assert.That(TextureAsset(0).width, Is.EqualTo(4096), "Unity's default limit is 2048");
            Assert.That(TextureAsset(0).mipmapCount, Is.GreaterThan(1));
        }

        // Prefab

        [Test]
        public void PrefabHasVisualAndCollision()
        {
            Import();
            var prefab = Load<GameObject>(Prefab).transform;
            Assert.That(prefab.name, Is.EqualTo("PF_AxisMarker"));
            Assert.That(prefab.Cast<Transform>().Select(t => t.name), Is.EqualTo(new[] { "Visual", "Collision" }));
            foreach (var transform in new[] { prefab, prefab.Find("Visual"), prefab.Find("Collision"), prefab.Find("Collision/COL_AxisMarker") })
            {
                Assert.That(transform.localPosition, Is.EqualTo(Vector3.zero), transform.name);
                Assert.That(transform.localRotation, Is.EqualTo(Quaternion.identity), transform.name);
                Assert.That(transform.localScale, Is.EqualTo(Vector3.one), transform.name);
            }

            var visual = prefab.Find("Visual").GetChild(0).gameObject;
            Assert.That(PrefabUtility.GetCorrespondingObjectFromSource(visual), Is.EqualTo(Load<GameObject>(Model)),
                "Visual must stay linked to the FBX");
            var box = prefab.GetComponentsInChildren<Collider>(true).Single() as BoxCollider;
            Assert.That(box, Is.Not.Null);
            Assert.That(box.name, Is.EqualTo("COL_AxisMarker"));
            Near(box.center - box.size / 2, new Vector3(-0.1f, 0, -0.1f));
            Near(box.center + box.size / 2, new Vector3(0.5f, 0.9f, 0.7f));
        }

        [Test]
        public void ImportMakesOnlyTheExpectedAssets()
        {
            Import();
            var expected = KilnExport.TextureFiles.Concat(new[]
            {
                "SM_AxisMarker.fbx", "PF_AxisMarker.prefab", "M_AxisMarker_Body.mat", "M_AxisMarker_MarkX.mat",
                "M_AxisMarker_MarkY.mat", "M_AxisMarker_MarkZ.mat"
            });
            Assert.That(Directory.GetFileSystemEntries(Folder).Select(Path.GetFileName).Where(f => !f.EndsWith(".meta")),
                Is.EquivalentTo(expected));
        }

        [Test]
        public void ImportLeavesTheOpenSceneAlone()
        {
            var scene = UnityEngine.SceneManagement.SceneManager.GetActiveScene();
            var before = scene.rootCount;
            Import();
            Assert.That(scene.rootCount, Is.EqualTo(before));
            Assert.That(scene.isDirty, Is.False);
        }

        // Second import

        [Test]
        public void TheSameExportAgainChangesNothing()
        {
            Import();
            var before = Contents();
            Import();
            var after = Contents();
            Assert.That(after.Keys, Is.EquivalentTo(before.Keys));
            Assert.That(after.Where(f => before[f.Key] != f.Value).Select(f => f.Key), Is.Empty);
        }

        [Test]
        public void ANewExportKeepsGuidsAndHandMadeChanges()
        {
            var first = Import();
            var paths = first.MaterialPaths.Concat(first.TexturePaths).Append(Model).Append(Prefab).ToList();
            var guids = paths.ToDictionary(p => p, AssetDatabase.AssetPathToGUID);
            Assert.That(guids.Values, Has.None.Empty);

            var root = PrefabUtility.LoadPrefabContents(Prefab);
            root.AddComponent<LODGroup>();
            PrefabUtility.SaveAsPrefabAsset(root, Prefab);
            PrefabUtility.UnloadPrefabContents(root);
            var ids = Ids();

            export.WriteFbx(p => p * 2);
            export.WriteTexture(KilnExport.TextureFiles[0], new Color32(10, 20, 30, 255), 16);
            export.Change("\"min\": [-0.1, 0.0, -0.1], \"max\": [0.5, 0.9, 0.7]", "\"min\": [-0.2, 0.0, -0.2], \"max\": [1.0, 1.8, 1.4]")
                .Change("[0.8, 0.05, 0.05, 1.0]", "[0.2, 0.3, 0.4, 1.0]");
            Import();

            foreach (var guid in guids) Assert.That(AssetDatabase.AssetPathToGUID(guid.Key), Is.EqualTo(guid.Value), guid.Key);
            Assert.That(Ids(), Is.EquivalentTo(ids), "ids inside the prefab changed, scene overrides would be lost");
            var prefab = Load<GameObject>(Prefab);
            Assert.That(prefab.GetComponent<LODGroup>(), Is.Not.Null, "a component added by hand is gone");
            Near(prefab.GetComponentInChildren<BoxCollider>().size, new Vector3(1.2f, 1.8f, 1.6f));
            Near(Material("MarkX").GetColor("_BaseColor"), new Color(0.2f, 0.3f, 0.4f, 1).gamma);
            Assert.That(TextureAsset(0).width, Is.EqualTo(16));
        }

        static List<long> Ids()
        {
            var prefab = Load<GameObject>(Prefab);
            var ids = new List<long>();
            foreach (var item in prefab.GetComponentsInChildren<Transform>(true).Select(t => (UnityEngine.Object)t.gameObject)
                         .Concat(prefab.GetComponentsInChildren<Component>(true)))
            {
                Assert.That(AssetDatabase.TryGetGUIDAndLocalFileIdentifier(item, out _, out long id), Is.True);
                ids.Add(id);
            }

            return ids;
        }

        [Test]
        public void ARemovedTextureIsReportedAndLeavesTheMaterial()
        {
            Import();
            export.Change(",\n      \"textures\": { \"emissive\": \"Textures/T_AxisMarker_MarkY_Emissive.png\" }".Replace("\n", NewLine()), "");
            var report = Import();
            Assert.That(report.Warnings.Single(), Does.Contain(KilnExport.TextureFiles[3]));
            Assert.That(Material("MarkY").GetTexture("_EmissionMap"), Is.Null);
            Assert.That(File.Exists($"{Folder}/{KilnExport.TextureFiles[3]}"), Is.True, "the importer must not delete files");
        }

        static string NewLine() => KilnExport.Manifest.Contains("\r\n") ? "\r\n" : "\n";

        // Failures

        [Test]
        public void AMissingFileFailsBeforeAnythingIsWritten()
        {
            File.Delete(export.TexturePath(KilnExport.TextureFiles[1]));
            ImportFails(KilnExport.TextureFiles[1]);
            Assert.That(AssetDatabase.IsValidFolder(Root), Is.False);
        }

        [Test]
        public void AFailedFirstImportLeavesNothing()
        {
            export.WriteFbx(p => new Vector3(p.x, p.z, p.y));
            ImportFails("Y should be Z");
            Assert.That(AssetDatabase.IsValidFolder(Root), Is.False);
        }

        [Test]
        public void AFailedSecondImportKeepsTheGoodModel()
        {
            Import();
            var before = Contents();
            export.WriteFbx(p => new Vector3(p.x, p.z, p.y));
            ImportFails("Y should be Z");
            var after = Contents();
            Assert.That(after.Where(f => before[f.Key] != f.Value).Select(f => f.Key), Is.Empty);
            Assert.That(Load<GameObject>(Prefab).GetComponentInChildren<MeshRenderer>().sharedMaterials,
                Is.All.Matches<Material>(m => m != null && AssetDatabase.GetAssetPath(m).EndsWith(".mat")));
        }

        static string[] Copies() =>
            Directory.Exists(KilnBackup.Root) ? Directory.GetDirectories(KilnBackup.Root) : new string[0];

        /// <summary>The start of the file only, as after a full disk or a stopped export.</summary>
        void Damage(string texture) =>
            File.WriteAllBytes(export.TexturePath(texture), File.ReadAllBytes(export.TexturePath(texture)).Take(60).ToArray());

        /// <summary>Fails when anything in the folder is not as before: files, content, GUIDs, or what Unity has loaded.</summary>
        void ImportChangesNothing(string message)
        {
            File.WriteAllText($"{Folder}/notes.txt", "not from Kiln");
            AssetDatabase.ImportAsset($"{Folder}/notes.txt");
            var before = Contents();
            var guids = Guids();
            var copies = Copies();
            var width = TextureAsset(0).width;
            var colour = Material("MarkX").GetColor("_BaseColor");
            var box = Load<GameObject>(Prefab).GetComponentInChildren<BoxCollider>().size;

            ImportFails(message);
            // Also writes what is only changed in memory.
            AssetDatabase.SaveAssets();
            AssetDatabase.Refresh();

            var after = Contents();
            Assert.That(after.Keys, Is.EquivalentTo(before.Keys));
            Assert.That(after.Where(f => before[f.Key] != f.Value).Select(f => f.Key), Is.Empty);
            Assert.That(Guids(), Is.EquivalentTo(guids));
            Assert.That(Copies(), Is.EquivalentTo(copies), "copies stayed behind");
            Assert.That(TextureAsset(0).width, Is.EqualTo(width));
            Near(Material("MarkX").GetColor("_BaseColor"), colour);
            Near(Load<GameObject>(Prefab).GetComponentInChildren<BoxCollider>().size, box);
            Assert.That(Load<GameObject>(Prefab).GetComponentInChildren<MeshRenderer>().sharedMaterials,
                Is.All.Matches<Material>(m => m != null && AssetDatabase.GetAssetPath(m).EndsWith(".mat")));
        }

        static Dictionary<string, string> Guids() => Directory.GetFiles(Folder).Where(f => !f.EndsWith(".meta"))
            .Select(f => f.Replace('\\', '/')).ToDictionary(f => f, AssetDatabase.AssetPathToGUID);

        [Test]
        public void ADamagedTextureInTheFirstImportLeavesNothing()
        {
            LogAssert.ignoreFailingMessages = true; // Unity logs the damaged file too
            var copies = Copies();
            Damage(KilnExport.TextureFiles[3]);
            ImportFails(KilnExport.TextureFiles[3]);
            AssetDatabase.Refresh();
            Assert.That(AssetDatabase.IsValidFolder(Root), Is.False);
            Assert.That(Directory.Exists(Root) || File.Exists(Root + ".meta"), Is.False);
            Assert.That(Copies(), Is.EquivalentTo(copies), "copies stayed behind");
        }

        [Test]
        public void ADamagedTextureInASecondImportChangesNothing()
        {
            Import();
            LogAssert.ignoreFailingMessages = true; // Unity logs the damaged file too
            const string added = "T_AxisMarker_MarkX_BaseColor.png";
            var good = File.ReadAllBytes(export.TexturePath(KilnExport.TextureFiles[3]));
            export.WriteTexture(KilnExport.TextureFiles[0], new Color32(10, 20, 30, 255), 16);
            export.WriteTexture(added, new Color32(40, 50, 60, 255));
            export.Change("\"roughness\": 0.4,", $"\"roughness\": 0.4, \"textures\": {{ \"baseColor\": \"Textures/{added}\" }},")
                .Change("[0.8, 0.05, 0.05, 1.0]", "[0.2, 0.3, 0.4, 1.0]");
            Damage(KilnExport.TextureFiles[3]);
            ImportChangesNothing(KilnExport.TextureFiles[3]);

            File.WriteAllBytes(export.TexturePath(KilnExport.TextureFiles[3]), good);
            Import();
            Assert.That(TextureAsset(0).width, Is.EqualTo(16));
            Assert.That(Material("MarkX").GetTexture("_BaseMap"), Is.EqualTo(Load<Texture2D>($"{Folder}/{added}")));
        }

        // Only Windows refuses to replace a file that another program has open.
        [Test, UnityPlatform(RuntimePlatform.WindowsEditor)]
        public void APrefabThatCannotBeWrittenChangesNothing()
        {
            Import();
            LogAssert.ignoreFailingMessages = true; // Unity logs the locked file too
            export.WriteFbx(p => p * 2);
            export.WriteTexture(KilnExport.TextureFiles[0], new Color32(10, 20, 30, 255), 16);
            export.Change("\"min\": [-0.1, 0.0, -0.1], \"max\": [0.5, 0.9, 0.7]", "\"min\": [-0.2, 0.0, -0.2], \"max\": [1.0, 1.8, 1.4]")
                .Change("[0.8, 0.05, 0.05, 1.0]", "[0.2, 0.3, 0.4, 1.0]");
            using (new FileStream(Prefab, FileMode.Open, FileAccess.Read, FileShare.Read))
                ImportChangesNothing(Prefab);

            Import();
            Near(Load<GameObject>(Prefab).GetComponentInChildren<BoxCollider>().size, new Vector3(1.2f, 1.8f, 1.6f));
            Near(Material("MarkX").GetColor("_BaseColor"), new Color(0.2f, 0.3f, 0.4f, 1).gamma);
            Assert.That(TextureAsset(0).width, Is.EqualTo(16));
        }

        [Test, UnityPlatform(RuntimePlatform.WindowsEditor)]
        public void AMaterialThatCannotBeWrittenChangesNothing()
        {
            Import();
            LogAssert.ignoreFailingMessages = true; // Unity logs the locked file too
            var material = AssetDatabase.GetAssetPath(Material("MarkX"));
            export.WriteTexture(KilnExport.TextureFiles[0], new Color32(10, 20, 30, 255), 16);
            export.Change("[0.8, 0.05, 0.05, 1.0]", "[0.2, 0.3, 0.4, 1.0]");
            using (new FileStream(material, FileMode.Open, FileAccess.Read, FileShare.Read))
                ImportChangesNothing(material);

            Import();
            Near(Material("MarkX").GetColor("_BaseColor"), new Color(0.2f, 0.3f, 0.4f, 1).gamma);
            Assert.That(TextureAsset(0).width, Is.EqualTo(16));
        }

        [Test, UnityPlatform(RuntimePlatform.WindowsEditor)]
        public void CopiesStayWhenAFileCannotBePutBack()
        {
            Import();
            string locked = $"{Folder}/{KilnExport.TextureFiles[0]}", free = $"{Folder}/{KilnExport.TextureFiles[1]}";
            var before = Contents();
            var backup = new KilnBackup(new[] { locked, free });
            var other = File.ReadAllBytes(export.TexturePath(KilnExport.TextureFiles[3]));
            File.WriteAllBytes(locked, other);
            File.WriteAllBytes(free, other);

            var report = new KilnReport();
            using (new FileStream(locked, FileMode.Open, FileAccess.Read, FileShare.Read)) backup.Restore(report);
            Assert.That(report.Errors.Single(), Does.Contain(locked).And.Contain(backup.Folder).And.Not.Contain(free));
            Assert.That(Convert.ToBase64String(File.ReadAllBytes(free)), Is.EqualTo(before[KilnExport.TextureFiles[1]]));
            Assert.That(Convert.ToBase64String(File.ReadAllBytes(Path.Combine(backup.Folder, KilnExport.TextureFiles[0]))),
                Is.EqualTo(before[KilnExport.TextureFiles[0]]));

            report = new KilnReport();
            backup.Restore(report);
            Assert.That(report.Success, Is.True, report.ToString());
            Assert.That(Contents(), Is.EquivalentTo(before));
            Assert.That(Directory.Exists(backup.Folder), Is.False);
        }

        [Test]
        public void AHandMadeFileIsNotOverwritten()
        {
            Directory.CreateDirectory(Folder);
            File.WriteAllBytes($"{Folder}/{KilnExport.TextureFiles[0]}", File.ReadAllBytes(export.TexturePath(KilnExport.TextureFiles[1])));
            AssetDatabase.Refresh();
            var before = Contents();
            ImportFails("was not made by this importer");
            Assert.That(Contents(), Is.EquivalentTo(before));
        }

        [Test]
        public void AnotherModelWithTheSameNameIsNotOverwritten()
        {
            Import();
            export.Change("\"axis-marker\"", "\"axis marker\"");
            ImportFails("belongs to the Kiln model \"axis-marker\"");
        }

        [Test]
        public void AnimatedAndVertexColoursWarn()
        {
            export.Change("\"animated\": false, \"vertexColors\": false", "\"animated\": true, \"vertexColors\": true");
            var warnings = string.Join("\n", Import().Warnings);
            Assert.That(warnings, Does.Contain("animation").And.Contain("vertex colours"));
        }

        [Test]
        public void MovingGroupsShareOneLodGroupWithTheStillMesh()
        {
            export.Moving();
            var report = Import();
            Assert.That(report.Warnings, Is.Empty);
            Assert.That(report.MeasuredTriangles, Is.EqualTo(144));
            var groups = Load<GameObject>(Prefab).GetComponentsInChildren<LODGroup>(true);
            Assert.That(groups.Length, Is.EqualTo(1));
            var levels = groups[0].GetLODs();
            Assert.That(levels.Length, Is.EqualTo(3));
            for (var i = 0; i < 3; i++)
                Assert.That(levels[i].renderers.Select(r => r.name),
                    Is.EquivalentTo(new[] { $"SM_AxisMarker_LOD{i}", $"SM_AxisMarker__m1_LOD{i}", $"SM_AxisMarker__m2_LOD{i}" }));
        }

        [Test]
        public void AModelWhereEverythingMovesHasNoStillMesh()
        {
            export.Moving();
            // The body goes into the first group, and that one stands for the level.
            export.WriteFbx(p => p, objects: KilnExport.MovingObjects.Where(o => o.Name.Contains("__"))
                .Select(o => (o.Name, o.Name.Contains("m1") ? new[] { 0, 1 } : o.Parts)).ToArray());
            var text = File.ReadAllText(export.ManifestPath).Replace("\"SM_AxisMarker_LOD", "\"SM_AxisMarker__m1_LOD").Replace("\"triangles\": 12 ", "\"triangles\": 24 ");
            export.WriteManifest(text);
            Import();
            Assert.That(Load<GameObject>(Prefab).GetComponentsInChildren<LODGroup>(true).Single().GetLODs().Select(l => l.renderers.Length),
                Is.EqualTo(new[] { 2, 2, 2 }));
        }

        [Test]
        public void MovingGroupsWithoutLevelsAreMeshesOfTheirOwn()
        {
            export.WriteFbx(p => p, objects: new[] { ("SM_AxisMarker", new[] { 0, 2, 3 }), ("SM_AxisMarker__m1", new[] { 1 }) });
            export.Change("\"animated\"", "\"moving\": [{ \"id\": \"m1\", \"meshes\": [{ \"level\": 0, \"mesh\": \"SM_AxisMarker__m1\", \"triangles\": 12 }] }], \"animated\"");
            Import();
            Assert.That(Load<GameObject>(Prefab).GetComponentsInChildren<LODGroup>(true), Is.Empty);
            Assert.That(Load<GameObject>(Prefab).GetComponentsInChildren<Renderer>(true).Length, Is.EqualTo(2));
        }

        [TestCase("SM_AxisMarker__m1_LOD1", "Fan_LOD1", "0 objects named SM_AxisMarker__m1_LOD1")]
        [TestCase("SM_AxisMarker__m2_LOD2", "SM_AxisMarker__m2_low", "is in no level")]
        [TestCase("SM_AxisMarker_LOD2", "Body_LOD2", "level 2 does not have the mesh SM_AxisMarker_LOD2")]
        public void AMovingMeshWithAnotherNameFails(string name, string wrong, string message)
        {
            export.Moving();
            export.WriteFbx(p => p, objects: KilnExport.MovingObjects.Select(o => (o.Name == name ? wrong : o.Name, o.Parts)).ToArray());
            ImportFails(message);
        }

        [TestCase("\"SM_AxisMarker__m1_LOD1\", \"triangles\": 12", "\"SM_AxisMarker__m1_LOD1\", \"triangles\": 13", "mesh SM_AxisMarker__m1_LOD1 has 12 triangles")]
        [TestCase("\"SM_AxisMarker_LOD1\", \"triangles\": 48", "\"SM_AxisMarker_LOD1\", \"triangles\": 12", "level 1 has 48 triangles")]
        public void AWrongCountOfOneMeshFails(string from, string to, string message)
        {
            export.Moving().Change(from, to);
            ImportFails(message);
        }

        [Test]
        public void BatchReturnsZeroOnlyWhenEverythingWorked()
        {
            Assert.That(KilnBatch.Run(new[] { "-kilnManifest", export.ManifestPath, "-kilnFolder", Folder }), Is.EqualTo(0));

            LogAssert.Expect(LogType.Error, new Regex("KILN ERROR .*nowhere"));
            Assert.That(KilnBatch.Run(new[] { "-kilnManifest", "nowhere_game.json", "-kilnManifest", export.ManifestPath,
                "-kilnFolder", Folder }), Is.EqualTo(1), "one bad file of two");

            LogAssert.Expect(LogType.Error, new Regex("KILN ERROR no -kilnManifest"));
            Assert.That(KilnBatch.Run(new string[0]), Is.EqualTo(2));
        }

        static bool IsCorner(Vector3 point, Vector3 min, Vector3 max) => Enumerable.Range(0, 3)
            .All(i => Mathf.Min(Mathf.Abs(point[i] - min[i]), Mathf.Abs(point[i] - max[i])) < 1e-3f);
    }
}
