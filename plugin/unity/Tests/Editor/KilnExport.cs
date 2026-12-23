using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using NUnit.Framework;
using UnityEngine;

namespace BlenderKiln.Tests
{
    /// <summary>
    /// A made-up Kiln export: a cube with one bar per axis, each of another length, so a flipped or
    /// swapped axis changes the bounds. Every part has its own material. Textures are 8 x 8.
    /// It follows the file contract but does not come from Blender; SampleTests covers real exports.
    /// </summary>
    sealed class KilnExport : IDisposable
    {
        public const string Manifest = @"{
  ""schema"": 1, ""name"": ""axis-marker"", ""fbx"": ""axis-marker_game.fbx"",
  ""bounds"": { ""min"": [-0.1, 0.0, -0.1], ""max"": [0.5, 0.9, 0.7] },
  ""triangles"": 48, ""animated"": false, ""vertexColors"": false,
  ""materials"": [
    { ""name"": ""M_Body"", ""baseColor"": [0.36, 0.19, 0.08, 1.0], ""metallic"": 0.3, ""roughness"": 0.8,
      ""emissive"": [0, 0, 0], ""normalScale"": 0.7, ""alphaMode"": ""OPAQUE"", ""alphaCutoff"": 0.5, ""doubleSided"": false,
      ""textures"": {
        ""baseColor"": ""Textures/T_AxisMarker_Body_BaseColor.png"",
        ""normal"": ""Textures/T_AxisMarker_Body_Normal_Unity.png"",
        ""metallicSmoothness"": ""Textures/T_AxisMarker_Body_MetallicSmoothness_Unity.png"",
        ""occlusion"": ""Textures/T_AxisMarker_Body_MetallicSmoothness_Unity.png"" } },
    { ""name"": ""Mark X"", ""baseColor"": [0.8, 0.05, 0.05, 1.0], ""metallic"": 0.25, ""roughness"": 0.4, ""alphaMode"": ""OPAQUE"" },
    { ""name"": ""Mark Y"", ""baseColor"": [0.05, 0.8, 0.05, 1.0], ""metallic"": 0.0, ""roughness"": 0.5, ""alphaMode"": ""MASK"",
      ""alphaCutoff"": 0.3, ""doubleSided"": true, ""emissive"": [0.5, 2.0, 0.25],
      ""textures"": { ""emissive"": ""Textures/T_AxisMarker_MarkY_Emissive.png"" } },
    { ""name"": ""Mark Z"", ""baseColor"": [0.05, 0.05, 0.8, 0.5], ""metallic"": 0.0, ""roughness"": 0.5, ""alphaMode"": ""BLEND"" }
  ]
}";

        public static readonly string[] TextureFiles =
        {
            "T_AxisMarker_Body_BaseColor.png", "T_AxisMarker_Body_Normal_Unity.png",
            "T_AxisMarker_Body_MetallicSmoothness_Unity.png", "T_AxisMarker_MarkY_Emissive.png"
        };

        /// <summary>Material, lowest and highest corner of each part, in Unity metres.</summary>
        public static readonly (string Material, Vector3 Min, Vector3 Max)[] Parts =
        {
            ("M_Body", new Vector3(-0.1f, 0, -0.1f), new Vector3(0.1f, 0.2f, 0.1f)),
            ("Mark X", new Vector3(0.1f, 0.05f, -0.05f), new Vector3(0.5f, 0.15f, 0.05f)),
            ("Mark Y", new Vector3(-0.05f, 0.2f, -0.05f), new Vector3(0.05f, 0.9f, 0.05f)),
            ("Mark Z", new Vector3(-0.05f, 0.05f, 0.1f), new Vector3(0.05f, 0.15f, 0.7f)),
        };

        public readonly string Folder;
        public string ManifestPath => Path.Combine(Folder, "axis-marker_game.json");
        public string FbxPath => Path.Combine(Folder, "axis-marker_game.fbx");

        /// <param name="dummies">Placeholder bytes in place of a real FBX and PNGs: enough for the manifest checks.</param>
        public KilnExport(bool dummies = false)
        {
            Folder = Path.Combine(Path.GetTempPath(), "kiln-test-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(Path.Combine(Folder, "Textures"));
            WriteManifest(Manifest);
            if (dummies)
            {
                File.WriteAllText(FbxPath, "x");
                foreach (var file in TextureFiles) File.WriteAllText(TexturePath(file), "x");
                return;
            }

            WriteFbx(p => p);
            WriteTexture(TextureFiles[0], new Color32(200, 180, 160, 255));
            WriteTexture(TextureFiles[1], new Color32(128, 128, 255, 255));
            WriteTexture(TextureFiles[2], new Color32(77, 230, 0, 51));
            WriteTexture(TextureFiles[3], new Color32(255, 255, 255, 255));
        }

        public string TexturePath(string file) => Path.Combine(Folder, "Textures", file);

        public void WriteManifest(string json) => File.WriteAllText(ManifestPath, json, new UTF8Encoding(false));

        /// <summary>Changes one piece of the manifest, and fails when that piece is not there.</summary>
        public KilnExport Change(string from, string to)
        {
            var text = File.ReadAllText(ManifestPath);
            Assert.That(text, Does.Contain(from), "the test changes text that is not in the manifest");
            WriteManifest(text.Replace(from, to));
            return this;
        }

        public void WriteTexture(string file, Color32 color, int size = 8)
        {
            var texture = new Texture2D(size, size, TextureFormat.RGBA32, false);
            texture.SetPixels32(Enumerable.Repeat(color, size * size).ToArray());
            File.WriteAllBytes(TexturePath(file), texture.EncodeToPNG());
            UnityEngine.Object.DestroyImmediate(texture);
        }

        /// <summary>
        /// ASCII FBX 7.4 in metres, Y up. FBX is right-handed and Unity negates X, so X is mirrored and
        /// the corner order reversed here. The options make the mistakes that the checks must find.
        /// </summary>
        public void WriteFbx(Func<Vector3, Vector3> move, bool flipNormals = false, bool flipFaces = false,
            string[] materials = null)
        {
            materials ??= Parts.Select(p => p.Material).ToArray();
            var points = new List<string>();
            var indices = new List<string>();
            var normals = new List<string>();
            var uvs = new List<string>();
            var slots = new List<string>();
            for (var part = 0; part < Parts.Length; part++)
                foreach (var (corners, normal) in BoxFaces(Parts[part].Min, Parts[part].Max))
                {
                    for (var i = 0; i < 4; i++)
                    {
                        var p = move(corners[flipFaces ? i : 3 - i]);
                        indices.Add(Number(i == 3 ? -points.Count - 1 : points.Count));
                        points.Add($"{Number(-p.x)},{Number(p.y)},{Number(p.z)}");
                        var n = move(normal) * (flipNormals ? -1 : 1);
                        normals.Add($"{Number(-n.x)},{Number(n.y)},{Number(n.z)}");
                        uvs.Add($"{Number(i is 1 or 2 ? 1 : 0)},{Number(i >= 2 ? 1 : 0)}");
                    }

                    slots.Add(Number(part));
                }

            var fbx = new StringBuilder();
            fbx.Append("; FBX 7.4.0 project file\nFBXHeaderExtension:  {\n\tFBXHeaderVersion: 1003\n\tFBXVersion: 7400\n}\n")
                .Append("GlobalSettings:  {\n\tVersion: 1000\n\tProperties70:  {\n");
            foreach (var (name, value) in new[]
                     {
                         ("UpAxis", 1), ("UpAxisSign", 1), ("FrontAxis", 2), ("FrontAxisSign", 1), ("CoordAxis", 0),
                         ("CoordAxisSign", 1)
                     })
                fbx.Append($"\t\tP: \"{name}\", \"int\", \"Integer\", \"\",{value}\n");
            fbx.Append("\t\tP: \"UnitScaleFactor\", \"double\", \"Number\", \"\",100\n\t}\n}\n");
            fbx.Append($"Definitions:  {{\n\tVersion: 100\n\tCount: {3 + materials.Length}\n")
                .Append("\tObjectType: \"GlobalSettings\" {\n\t\tCount: 1\n\t}\n\tObjectType: \"Model\" {\n\t\tCount: 1\n\t}\n")
                .Append("\tObjectType: \"Geometry\" {\n\t\tCount: 1\n\t}\n")
                .Append($"\tObjectType: \"Material\" {{\n\t\tCount: {materials.Length}\n\t}}\n}}\n");

            fbx.Append("Objects:  {\n");
            for (var i = 0; i < materials.Length; i++)
                fbx.Append($"\tMaterial: {1000 + i}, \"Material::{materials[i]}\", \"\" {{\n\t\tVersion: 102\n")
                    .Append("\t\tShadingModel: \"lambert\"\n\t\tProperties70:  {\n")
                    .Append("\t\t\tP: \"DiffuseColor\", \"Color\", \"\", \"A\",0.8,0.8,0.8\n\t\t}\n\t}\n");
            fbx.Append("\tGeometry: 100, \"Geometry::AxisMarker\", \"Mesh\" {\n");
            Array(fbx, "Vertices", points, 3);
            Array(fbx, "PolygonVertexIndex", indices, 1);
            fbx.Append("\t\tGeometryVersion: 124\n");
            Layer(fbx, "LayerElementNormal", "ByPolygonVertex", "Direct");
            Array(fbx, "Normals", normals, 3);
            fbx.Append("\t\t}\n");
            Layer(fbx, "LayerElementUV", "ByPolygonVertex", "Direct");
            Array(fbx, "UV", uvs, 2);
            fbx.Append("\t\t}\n");
            Layer(fbx, "LayerElementMaterial", "ByPolygon", "IndexToDirect");
            Array(fbx, "Materials", slots, 1);
            fbx.Append("\t\t}\n\t\tLayer: 0 {\n\t\t\tVersion: 100\n");
            foreach (var type in new[] { "LayerElementNormal", "LayerElementUV", "LayerElementMaterial" })
                fbx.Append($"\t\t\tLayerElement:  {{\n\t\t\t\tType: \"{type}\"\n\t\t\t\tTypedIndex: 0\n\t\t\t}}\n");
            fbx.Append("\t\t}\n\t}\n\tModel: 200, \"Model::AxisMarker\", \"Mesh\" {\n\t\tVersion: 232\n")
                .Append("\t\tShading: T\n\t\tCulling: \"CullingOff\"\n\t}\n}\n");
            fbx.Append("Connections:  {\n\tC: \"OO\",200,0\n\tC: \"OO\",100,200\n");
            for (var i = 0; i < materials.Length; i++) fbx.Append($"\tC: \"OO\",{1000 + i},200\n");
            fbx.Append("}\n");
            File.WriteAllText(FbxPath, fbx.ToString(), new UTF8Encoding(false));
        }

        /// <summary>Six quads; seen from outside the corners go clockwise, which is Unity's front.</summary>
        public static IEnumerable<(Vector3[] Corners, Vector3 Normal)> BoxFaces(Vector3 min, Vector3 max)
        {
            for (var axis = 0; axis < 3; axis++)
                foreach (var high in new[] { false, true })
                {
                    int u = (axis + 1) % 3, v = (axis + 2) % 3;
                    var corners = new Vector3[4];
                    for (var i = 0; i < 4; i++)
                    {
                        corners[i][axis] = high ? max[axis] : min[axis];
                        corners[i][u] = i is 1 or 2 ? max[u] : min[u];
                        corners[i][v] = i >= 2 ? max[v] : min[v];
                    }

                    if (!high) System.Array.Reverse(corners);
                    var normal = Vector3.zero;
                    normal[axis] = high ? 1 : -1;
                    yield return (corners, normal);
                }
        }

        static void Layer(StringBuilder text, string name, string mapping, string reference) =>
            text.Append($"\t\t{name}: 0 {{\n\t\t\tVersion: 101\n\t\t\tName: \"\"\n\t\t\tMappingInformationType: \"{mapping}\"\n")
                .Append($"\t\t\tReferenceInformationType: \"{reference}\"\n");

        static void Array(StringBuilder text, string name, List<string> items, int size) =>
            text.Append($"\t\t{name}: *{items.Count * size} {{\n\t\t\ta: ").Append(string.Join(",", items)).Append("\n\t\t}\n");

        static string Number(double value) => value.ToString("0.######", CultureInfo.InvariantCulture);

        public void Dispose() => Directory.Delete(Folder, true);
    }
}
