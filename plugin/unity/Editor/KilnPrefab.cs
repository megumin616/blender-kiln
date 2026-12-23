using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace BlenderKiln
{
    /// <summary>
    /// PF_Name, with Visual (the FBX) and Collision (one box) below it. The game places PF_Name, so what
    /// is inside can change without touching the scenes.
    /// </summary>
    static class KilnPrefab
    {
        public static void CreateOrUpdate(string assetPath, GameObject model, string name, string owner, KilnReport report)
        {
            bool saved;
            if (AssetDatabase.LoadAssetAtPath<GameObject>(assetPath) != null)
            {
                // Editing the old contents keeps the ids inside the file, so scene overrides and
                // components that people added stay.
                var root = PrefabUtility.LoadPrefabContents(assetPath);
                try
                {
                    Fill(root, model, name, report);
                    PrefabUtility.SaveAsPrefabAsset(root, assetPath, out saved);
                }
                finally
                {
                    PrefabUtility.UnloadPrefabContents(root);
                }
            }
            else
            {
                // A preview scene keeps the open scene of the user unchanged.
                var scene = EditorSceneManager.NewPreviewScene();
                try
                {
                    var root = new GameObject(System.IO.Path.GetFileNameWithoutExtension(assetPath));
                    SceneManager.MoveGameObjectToScene(root, scene);
                    Fill(root, model, name, report);
                    PrefabUtility.SaveAsPrefabAsset(root, assetPath, out saved);
                }
                finally
                {
                    EditorSceneManager.ClosePreviewScene(scene);
                }
            }

            if (!saved)
            {
                report.Error($"Unity could not save {assetPath}");
                return;
            }

            KilnFiles.MarkAndWrite(assetPath, owner);
        }

        static void Fill(GameObject root, GameObject model, string name, KilnReport report)
        {
            Reset(root.transform);

            var visual = Child(root.transform, "Visual");
            Reset(visual);
            var instance = visual.Cast<Transform>()
                .FirstOrDefault(t => PrefabUtility.GetCorrespondingObjectFromSource(t.gameObject) == model);
            if (instance == null) instance = ((GameObject)PrefabUtility.InstantiatePrefab(model, visual)).transform;
            Reset(instance);

            var collision = Child(root.transform, "Collision");
            Reset(collision);
            var holder = Child(collision, $"COL_{name}");
            Reset(holder);
            if (!holder.TryGetComponent<BoxCollider>(out var box)) box = holder.gameObject.AddComponent<BoxCollider>();
            box.center = (report.MeasuredMin + report.MeasuredMax) / 2;
            // A flat model (a sign, a decal) still needs a box with some thickness.
            box.size = Vector3.Max(report.MeasuredMax - report.MeasuredMin, Vector3.one * 0.001f);
        }

        static Transform Child(Transform parent, string name)
        {
            var child = parent.Find(name);
            if (child != null) return child;
            child = new GameObject(name).transform;
            child.SetParent(parent, false);
            return child;
        }

        static void Reset(Transform transform)
        {
            transform.localPosition = Vector3.zero;
            transform.localRotation = Quaternion.identity;
            transform.localScale = Vector3.one;
        }
    }
}
