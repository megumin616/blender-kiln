using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;

namespace BlenderKiln
{
    /// <summary>All vertices of a model in the space of its root, as Unity will draw them.</summary>
    sealed class KilnMeshSample
    {
        public readonly List<Vector3> Positions = new List<Vector3>();
        /// <summary>One per position. Zero where a mesh has no normals.</summary>
        public readonly List<Vector3> Normals = new List<Vector3>();
        public readonly List<int> Triangles = new List<int>();

        public int TriangleCount => Triangles.Count / 3;

        public void Bounds(out Vector3 min, out Vector3 max)
        {
            min = max = Positions.Count > 0 ? Positions[0] : Vector3.zero;
            foreach (var p in Positions)
            {
                min = Vector3.Min(min, p);
                max = Vector3.Max(max, p);
            }
        }
    }

    /// <summary>
    /// Checks of the imported geometry against the manifest. Plain maths, so they are tested on made-up
    /// meshes without an import.
    /// </summary>
    static class KilnGeometry
    {
        const string Axes = "XYZ";

        /// <summary>0.2% of the largest side, and never below 0.1 mm: FBX stores and scales floats.</summary>
        public static float Tolerance(Vector3 min, Vector3 max)
        {
            var size = max - min;
            return Math.Max(1e-4f, 0.002f * Math.Max(size.x, Math.Max(size.y, size.z)));
        }

        public static void CheckBounds(Vector3 min, Vector3 max, Vector3 wantedMin, Vector3 wantedMax, KilnReport report)
        {
            var tolerance = Tolerance(wantedMin, wantedMax);
            if (Close(min, wantedMin, tolerance) && Close(max, wantedMax, tolerance)) return;
            report.Error($"the model does not fill the bounds in the manifest: Unity has {Text(min)} to {Text(max)}, " +
                         $"the manifest has {Text(wantedMin)} to {Text(wantedMax)} (metres, tolerance {tolerance:0.####})" +
                         Diagnose(min, max, wantedMin, wantedMax, tolerance));
        }

        /// <summary>Tries the usual mistakes: axes swapped or flipped, and centimetres read as metres.</summary>
        static string Diagnose(Vector3 min, Vector3 max, Vector3 wantedMin, Vector3 wantedMax, float tolerance)
        {
            var orders = new[]
            {
                new[] { 0, 1, 2 }, new[] { 0, 2, 1 }, new[] { 2, 1, 0 },
                new[] { 1, 0, 2 }, new[] { 1, 2, 0 }, new[] { 2, 0, 1 }
            };
            string best = null;
            var fewest = int.MaxValue;
            foreach (var scale in new[] { 1f, 0.01f, 100f })
            foreach (var order in orders)
                for (var flips = 0; flips < 8; flips++)
                {
                    Vector3 low = default, high = default;
                    var changes = scale == 1f ? 0 : 1;
                    for (var i = 0; i < 3; i++)
                    {
                        var flip = (flips >> i & 1) == 1;
                        low[i] = scale * (flip ? -max[order[i]] : min[order[i]]);
                        high[i] = scale * (flip ? -min[order[i]] : max[order[i]]);
                        if (flip || order[i] != i) changes++;
                    }

                    if (changes >= fewest || !Close(low, wantedMin, tolerance) || !Close(high, wantedMax, tolerance))
                        continue;
                    fewest = changes;
                    var map = string.Join(", ", Enumerable.Range(0, 3)
                        .Where(i => (flips >> i & 1) == 1 || order[i] != i)
                        .Select(i => $"{Axes[i]} should be {((flips >> i & 1) == 1 ? "-" : "")}{Axes[order[i]]}"));
                    var size = scale == 1f ? "" : $"it is {(scale < 1f ? "100 times too large" : "100 times too small")}";
                    best = ". It matches when " + string.Join(" and ", new[] { map, size }.Where(s => s.Length > 0));
                }

            return best ?? "";
        }

        /// <summary>
        /// Unity may drop triangles without area, so a few fewer is a warning. More, or many fewer, is
        /// another mesh than the one that was measured.
        /// </summary>
        public static void CheckTriangles(int found, int wanted, KilnReport report, string what = "the model")
        {
            if (found == wanted) return;
            var message = $"{what} has {found} triangles, the manifest says {wanted}";
            if (found < wanted && wanted - found <= wanted / 100) report.Warn(message + " (Unity drops triangles without area)");
            else report.Error(message);
        }

        /// <summary>
        /// The side that is drawn against the side the normals point to, by area. A few percent is normal
        /// for smooth shading on coarse meshes. Then, for a closed mesh, whether that side is the outside.
        /// </summary>
        public static void CheckNormals(KilnMeshSample mesh, KilnReport report)
        {
            double all = 0, against = 0, volume = 0, missing = 0;
            var closed = new Dictionary<(Vector3Int, Vector3Int), int>();
            mesh.Bounds(out var min, out var max);
            var cell = Math.Max(1e-6f, Tolerance(min, max) * 0.01f);
            Vector3Int Key(Vector3 p) => new Vector3Int(
                (int)Math.Round((p.x - min.x) / cell), (int)Math.Round((p.y - min.y) / cell), (int)Math.Round((p.z - min.z) / cell));

            for (var i = 0; i < mesh.Triangles.Count; i += 3)
            {
                int ia = mesh.Triangles[i], ib = mesh.Triangles[i + 1], ic = mesh.Triangles[i + 2];
                Vector3 a = mesh.Positions[ia] - min, b = mesh.Positions[ib] - min, c = mesh.Positions[ic] - min;

                Vector3Int ka = Key(mesh.Positions[ia]), kb = Key(mesh.Positions[ib]), kc = Key(mesh.Positions[ic]);
                if (ka == kb || kb == kc || kc == ka) continue;
                foreach (var (from, to) in new[] { (ka, kb), (kb, kc), (kc, ka) })
                {
                    closed.TryGetValue((from, to), out var count);
                    closed[(from, to)] = count + 1;
                    closed.TryGetValue((to, from), out count);
                    closed[(to, from)] = count - 1;
                }

                var face = Vector3.Cross(b - a, c - a);
                var area = face.magnitude;
                volume += Vector3.Dot(a, Vector3.Cross(b, c));
                all += area;
                var normal = mesh.Normals[ia] + mesh.Normals[ib] + mesh.Normals[ic];
                if (normal == Vector3.zero) missing += area;
                else if (Vector3.Dot(face, normal) < 0) against += area;
            }

            if (all <= 0)
            {
                report.Error("the model has no surface");
                return;
            }

            if (missing / all > 0.01) report.Warn($"{missing / all:P0} of the surface has no usable normals");
            var share = against / all;
            if (share > 0.5) report.Error($"the normals are inside out on {share:P0} of the surface");
            else if (share > 0.01) report.Warn($"the normals point away from the visible side on {share:P0} of the surface");

            if (volume < 0 && closed.Values.All(count => count == 0))
                report.Warn("the closed mesh is inside out: its faces point inward");
        }

        public static void CheckMaterials(IEnumerable<string> found, IEnumerable<string> wanted, KilnReport report)
        {
            var inModel = new HashSet<string>(found, StringComparer.Ordinal);
            var inManifest = new HashSet<string>(wanted, StringComparer.Ordinal);
            foreach (var name in inModel.Except(inManifest).OrderBy(n => n, StringComparer.Ordinal))
                report.Error($"the FBX uses material \"{name}\", which is not in the manifest");
            foreach (var name in inManifest.Except(inModel).OrderBy(n => n, StringComparer.Ordinal))
                report.Error($"the manifest lists material \"{name}\", which no mesh in the FBX uses");
        }

        static bool Close(Vector3 a, Vector3 b, float tolerance) =>
            Math.Abs(a.x - b.x) <= tolerance && Math.Abs(a.y - b.y) <= tolerance && Math.Abs(a.z - b.z) <= tolerance;

        static string Text(Vector3 v) => FormattableString.Invariant($"({v.x:0.####}, {v.y:0.####}, {v.z:0.####})");
    }
}
