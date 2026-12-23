using System;
using UnityEditor;
using UnityEngine;

namespace BlenderKiln
{
    static class KilnTextures
    {
        const int LargestSize = 8192;

        public static Texture2D Import(string source, string assetPath, KilnTextureRole role, bool transparent,
            string model, KilnReport report)
        {
            KilnFiles.Copy(source, assetPath);
            if (!(AssetImporter.GetAtPath(assetPath) is TextureImporter importer))
            {
                report.Error($"Unity cannot read {source} as a texture");
                return null;
            }

            if (!TryGetSize(importer, out var width, out var height))
            {
                report.Error($"Unity cannot read {source}: the file is damaged or not an image");
                return null;
            }

            importer.textureType = role == KilnTextureRole.Normal ? TextureImporterType.NormalMap : TextureImporterType.Default;
            importer.textureShape = TextureImporterShape.Texture2D;
            // Unity ignores sRGB on a normal map, but a wrong value would show up in reviews of the .meta.
            importer.sRGBTexture = role == KilnTextureRole.Color;
            importer.convertToNormalmap = false;
            importer.flipGreenChannel = false;
            importer.alphaSource = TextureImporterAlphaSource.FromInput;
            // Bleeds colour into see-through texels. For a data map it would change the metallic values.
            importer.alphaIsTransparency = role == KilnTextureRole.Color && transparent;
            importer.mipmapEnabled = true;
            importer.isReadable = false;
            importer.wrapMode = TextureWrapMode.Repeat;
            importer.textureCompression = TextureImporterCompression.CompressedHQ;

            var size = SizeFor(width, height);
            importer.maxTextureSize = size;
            if (Mathf.Max(width, height) > LargestSize)
                report.Warn($"{assetPath} is {width} x {height}, Unity shrinks it to {LargestSize}");

            // CompressedHQ gives BC7 on desktop. Normal maps get BC5: two channels, no blocks of false colour.
            importer.SetPlatformTextureSettings(new TextureImporterPlatformSettings
            {
                name = "Standalone",
                overridden = role == KilnTextureRole.Normal,
                maxTextureSize = size,
                format = role == KilnTextureRole.Normal ? TextureImporterFormat.BC5 : TextureImporterFormat.Automatic,
                textureCompression = TextureImporterCompression.CompressedHQ,
            });

            KilnFiles.SetOwner(importer, model);
            if (EditorUtility.IsDirty(importer)) importer.SaveAndReimport();

            var texture = AssetDatabase.LoadAssetAtPath<Texture2D>(assetPath);
            if (texture == null) report.Error($"Unity could not import {source}");
            return texture;
        }

        /// <summary>False when Unity could not read the file. It then throws a message about something else.</summary>
        static bool TryGetSize(TextureImporter importer, out int width, out int height)
        {
            width = height = 0;
            try
            {
                importer.GetSourceTextureWidthAndHeight(out width, out height);
            }
            catch (InvalidOperationException)
            {
            }

            return width > 0 && height > 0;
        }

        /// <summary>The smallest allowed limit that does not shrink the texture.</summary>
        internal static int SizeFor(int width, int height)
        {
            var size = 32;
            while (size < LargestSize && size < Mathf.Max(width, height)) size *= 2;
            return size;
        }
    }
}
