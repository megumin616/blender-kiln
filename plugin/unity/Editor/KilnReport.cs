using System.Collections.Generic;
using System.Text;
using UnityEngine;

namespace BlenderKiln
{
    /// <summary>What one import did. A report with an error means the import failed.</summary>
    public sealed class KilnReport
    {
        readonly List<string> errors = new List<string>();
        readonly List<string> warnings = new List<string>();

        public string ManifestPath { get; internal set; }
        public string ModelName { get; internal set; }
        public string Folder { get; internal set; }
        public string ModelPath { get; internal set; }
        public string PrefabPath { get; internal set; }
        public List<string> TexturePaths { get; } = new List<string>();
        public List<string> MaterialPaths { get; } = new List<string>();

        /// <summary>Bounds measured on the imported vertices, in metres.</summary>
        public Vector3 MeasuredMin { get; internal set; }
        public Vector3 MeasuredMax { get; internal set; }
        public int MeasuredTriangles { get; internal set; }

        public IReadOnlyList<string> Errors => errors;
        public IReadOnlyList<string> Warnings => warnings;
        public bool Success => errors.Count == 0;

        internal void Error(string message) => errors.Add(message);
        internal void Warn(string message) => warnings.Add(message);

        public override string ToString()
        {
            var text = new StringBuilder();
            text.Append(Success ? "KILN OK " : "KILN ERROR ").Append(ModelName ?? ManifestPath);
            if (Success)
                text.Append(" -> ").Append(PrefabPath).Append(" (").Append(MeasuredTriangles).Append(" triangles)");
            foreach (var error in errors) text.Append("\n  error: ").Append(error);
            foreach (var warning in warnings) text.Append("\n  warning: ").Append(warning);
            return text.ToString();
        }
    }
}
