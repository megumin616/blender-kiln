using System;
using System.Collections.Generic;
using System.Linq;
using UnityEditor;
using UnityEditor.Rendering.Universal.ShaderGUI;
using UnityEngine;

namespace BlenderKiln
{
    static class KilnMaterials
    {
        public const string ShaderName = "Universal Render Pipeline/Lit";

        public static Material CreateOrUpdate(string assetPath, Shader shader, KilnMaterial source,
            IReadOnlyDictionary<KilnTextureSlot, Texture2D> textures, string model, KilnReport report)
        {
            var material = AssetDatabase.LoadAssetAtPath<Material>(assetPath);
            if (material == null)
            {
                material = new Material(shader);
                Apply(material, source, textures);
                AssetDatabase.CreateAsset(material, assetPath);
            }
            else
            {
                if (material.shader != shader)
                {
                    report.Warn($"{assetPath} used the shader {material.shader.name}, it is set back to {ShaderName}");
                    material.shader = shader;
                }

                Apply(material, source, textures);
                EditorUtility.SetDirty(material);
                AssetDatabase.SaveAssetIfDirty(material);
            }

            KilnFiles.MarkAndWrite(assetPath, model);
            material = AssetDatabase.LoadAssetAtPath<Material>(assetPath);
            // On the first import URP adds its version number to the material, but writes the file only later.
            // Without this the next import of the same export would show up as a change.
            if (AssetDatabase.LoadAllAssetsAtPath(assetPath).Any(EditorUtility.IsDirty))
            {
                EditorUtility.SetDirty(material);
                AssetDatabase.SaveAssetIfDirty(material);
            }

            return material;
        }

        internal static void Apply(Material material, KilnMaterial source,
            IReadOnlyDictionary<KilnTextureSlot, Texture2D> textures)
        {
            Texture2D Map(KilnTextureSlot slot) => textures.TryGetValue(slot, out var texture) ? texture : null;

            material.SetFloat("_WorkflowMode", 1); // metallic
            material.SetTexture("_BaseMap", Map(KilnTextureSlot.BaseColor));
            // Unity converts a normal colour property from sRGB to linear when it draws; glTF is linear already.
            material.SetColor("_BaseColor", ToGamma(source.BaseColor));

            // With the packed map both factors are already multiplied into it. The shader ignores _Metallic
            // then, but multiplies the map's alpha by _Smoothness, so 1 leaves the map as it is.
            var packed = Map(KilnTextureSlot.MetallicSmoothness);
            material.SetTexture("_MetallicGlossMap", packed);
            material.SetFloat("_Metallic", packed != null ? 1 : source.Metallic);
            material.SetFloat("_Smoothness", packed != null ? 1 : 1 - source.Roughness);
            material.SetFloat("_SmoothnessTextureChannel", 0); // alpha of the metallic map

            material.SetTexture("_BumpMap", Map(KilnTextureSlot.Normal));
            material.SetFloat("_BumpScale", source.NormalScale);
            material.SetTexture("_OcclusionMap", Map(KilnTextureSlot.Occlusion));
            material.SetFloat("_OcclusionStrength", 1); // the strength is in the map

            // _EmissionColor is an [HDR] property: Unity uses it as it is, in linear.
            var glows = source.Emissive.maxColorComponent > 0;
            material.SetTexture("_EmissionMap", glows ? Map(KilnTextureSlot.Emissive) : null);
            material.SetColor("_EmissionColor", source.Emissive);
            material.globalIlluminationFlags = glows
                ? MaterialGlobalIlluminationFlags.RealtimeDirectEmission
                : MaterialGlobalIlluminationFlags.None;

            material.SetFloat("_Surface", source.AlphaMode == KilnAlphaMode.Blend ? 1 : 0);
            material.SetFloat("_Blend", 0); // alpha
            material.SetFloat("_AlphaClip", source.AlphaMode == KilnAlphaMode.Mask ? 1 : 0);
            material.SetFloat("_Cutoff", source.AlphaCutoff);
            material.SetFloat("_Cull", source.DoubleSided ? 0 : 2);

            // The code the URP inspector runs after a change: keywords, blend state and render queue.
            BaseShaderGUI.SetMaterialKeywords(material, LitGUI.SetMaterialKeywords);
        }

        /// <summary>The sRGB curve on red, green and blue. Alpha is not a colour and stays.</summary>
        internal static Color ToGamma(Color linear) =>
            new Color(ToGamma(linear.r), ToGamma(linear.g), ToGamma(linear.b), linear.a);

        static float ToGamma(float c) =>
            c <= 0.0031308f ? 12.92f * c : (float)(1.055 * Math.Pow(c, 1 / 2.4) - 0.055);
    }
}
