using System;
using System.Linq;
using NUnit.Framework;
using UnityEngine;

namespace BlenderKiln.Tests
{
    /// <summary>The geometry checks on made-up meshes: silent on a good one, loud on each mistake.</summary>
    [Category("Pure")]
    public sealed class GeometryTests
    {
        static readonly Vector3 Min = new Vector3(-0.1f, 0, -0.1f), Max = new Vector3(0.5f, 0.9f, 0.7f);

        static KilnMeshSample Mesh(bool flipNormals = false, bool flipFaces = false, bool open = false)
        {
            var mesh = new KilnMeshSample();
            foreach (var part in KilnExport.Parts)
            foreach (var (corners, normal) in KilnExport.BoxFaces(part.Min, part.Max).Skip(open ? 1 : 0))
            {
                var first = mesh.Positions.Count;
                mesh.Positions.AddRange(corners);
                mesh.Normals.AddRange(Enumerable.Repeat(flipNormals ? -normal : normal, 4));
                mesh.Triangles.AddRange((flipFaces ? new[] { 0, 2, 1, 0, 3, 2 } : new[] { 0, 1, 2, 0, 2, 3 }).Select(i => first + i));
            }

            return mesh;
        }

        static KilnReport Bounds(Vector3 min, Vector3 max)
        {
            var report = new KilnReport();
            KilnGeometry.CheckBounds(min, max, Min, Max, report);
            return report;
        }

        static KilnReport Normals(KilnMeshSample mesh)
        {
            var report = new KilnReport();
            KilnGeometry.CheckNormals(mesh, report);
            return report;
        }

        [Test]
        public void BoundsMatchWithinTolerance()
        {
            Mesh().Bounds(out var min, out var max);
            Assert.That(Bounds(min, max).Success, Is.True);
            Assert.That(Bounds(min + Vector3.one * 0.0005f, max).Success, Is.True);
        }

        [Test]
        public void BoundsCheckTheMinimumAndTheMaximumOfEachAxis()
        {
            for (var axis = 0; axis < 3; axis++)
            {
                var shift = Vector3.zero;
                shift[axis] = 0.01f;
                Assert.That(Bounds(Min + shift, Max).Success, Is.False, $"min of axis {axis}");
                Assert.That(Bounds(Min, Max + shift).Success, Is.False, $"max of axis {axis}");
            }
        }

        [Test]
        public void BoundsNameAFlippedAxis()
        {
            var report = Bounds(new Vector3(-Max.x, Min.y, Min.z), new Vector3(-Min.x, Max.y, Max.z));
            Assert.That(report.Errors.Single(), Does.EndWith("It matches when X should be -X"));
        }

        [Test]
        public void BoundsNameSwappedAxes()
        {
            var report = Bounds(new Vector3(Min.x, Min.z, Min.y), new Vector3(Max.x, Max.z, Max.y));
            Assert.That(report.Errors.Single(), Does.EndWith("Y should be Z, Z should be Y"));
        }

        [TestCase(100f, "100 times too large")]
        [TestCase(0.01f, "100 times too small")]
        public void BoundsNameAWrongScale(float scale, string message) =>
            Assert.That(Bounds(Min * scale, Max * scale).Errors.Single(), Does.EndWith(message));

        [TestCase(1000, 0, 0)]
        [TestCase(995, 0, 1)]
        [TestCase(980, 1, 0)]
        [TestCase(1001, 1, 0)]
        public void TrianglesMayOnlyDropALittle(int found, int errors, int warnings)
        {
            var report = new KilnReport();
            KilnGeometry.CheckTriangles(found, 1000, report);
            Assert.That(report.Errors.Count, Is.EqualTo(errors));
            Assert.That(report.Warnings.Count, Is.EqualTo(warnings));
        }

        [Test]
        public void GoodNormalsPass()
        {
            var report = Normals(Mesh());
            Assert.That(report.Success && report.Warnings.Count == 0, Is.True, report.ToString());
        }

        [Test]
        public void FlippedNormalsFail() => Assert.That(Normals(Mesh(true)).Errors.Single(), Does.Contain("inside out"));

        [Test]
        public void FlippedFacesFail() => Assert.That(Normals(Mesh(false, true)).Errors.Single(), Does.Contain("inside out"));

        [Test]
        public void AClosedMeshTurnedInsideOutWarns() =>
            Assert.That(Normals(Mesh(true, true)).Warnings.Single(), Does.Contain("faces point inward"));

        [Test]
        public void AnOpenMeshHasNoInside() => Assert.That(Normals(Mesh(true, true, true)).Warnings, Is.Empty);

        [Test]
        public void MissingNormalsWarn()
        {
            var mesh = Mesh();
            for (var i = 0; i < mesh.Normals.Count; i++) mesh.Normals[i] = Vector3.zero;
            Assert.That(Normals(mesh).Warnings.Single(), Does.Contain("no usable normals"));
        }

        [Test]
        public void MaterialNamesMustMatchExactly()
        {
            var report = new KilnReport();
            KilnGeometry.CheckMaterials(new[] { "Wood", "Wood", "Metal" }, new[] { "Metal", "Wood" }, report);
            Assert.That(report.Success, Is.True);
            KilnGeometry.CheckMaterials(new[] { "wood" }, new[] { "Wood" }, report);
            Assert.That(report.Errors.Count, Is.EqualTo(2));
        }

        [Test]
        public void ColoursUseTheSrgbCurve()
        {
            var gamma = KilnMaterials.ToGamma(new Color(0.5f, 0.001f, 1, 0.5f));
            Assert.That(gamma.r, Is.EqualTo(0.7354f).Within(0.0005f));
            Assert.That(gamma.g, Is.EqualTo(0.01292f).Within(0.0005f));
            Assert.That(gamma.b, Is.EqualTo(1).Within(0.0005f));
            Assert.That(gamma.a, Is.EqualTo(0.5f), "alpha is not a colour");
        }
    }
}
