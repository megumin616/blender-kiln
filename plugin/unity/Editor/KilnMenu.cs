using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;

namespace BlenderKiln
{
    static class KilnMenu
    {
        [MenuItem("Tools/Blender Kiln/Import Model...")]
        static void Import() => Ask(null);

        [MenuItem("Assets/Blender Kiln/Import Model Here...")]
        static void ImportHere() => Ask(SelectedFolder());

        static string SelectedFolder()
        {
            var path = Selection.assetGUIDs.Select(AssetDatabase.GUIDToAssetPath).FirstOrDefault();
            if (string.IsNullOrEmpty(path)) return "Assets";
            return AssetDatabase.IsValidFolder(path) ? path : Path.GetDirectoryName(path).Replace('\\', '/');
        }

        static void Ask(string folder)
        {
            const string last = "BlenderKiln.LastFolder";
            var manifest = EditorUtility.OpenFilePanel("Choose the _game.json of a Kiln export",
                SessionState.GetString(last, ""), "json");
            if (string.IsNullOrEmpty(manifest)) return;
            SessionState.SetString(last, Path.GetDirectoryName(manifest));

            var report = KilnImporter.Import(manifest, folder);
            if (report.Success)
            {
                Debug.Log(report);
                var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(report.PrefabPath);
                Selection.activeObject = prefab;
                EditorGUIUtility.PingObject(prefab);
                if (report.Warnings.Count == 0) return;
            }
            else Debug.LogError(report);

            EditorUtility.DisplayDialog("Blender Kiln",
                report.Success ? "Imported, with warnings:\n\n" + string.Join("\n\n", report.Warnings)
                    : "The import failed:\n\n" + string.Join("\n\n", report.Errors), "OK");
        }
    }
}
