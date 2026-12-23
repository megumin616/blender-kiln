using System;
using System.Collections.Generic;
using UnityEditor;
using UnityEngine;

namespace BlenderKiln
{
    /// <summary>
    /// Command line entry:
    /// Unity -batchmode -projectPath P -executeMethod BlenderKiln.KilnBatch.Import
    ///       -kilnManifest A_game.json [-kilnManifest B_game.json] [-kilnFolder Assets/Props] -logFile L
    /// Exit code 0: all imported. 1: at least one failed. 2: wrong arguments.
    /// </summary>
    public static class KilnBatch
    {
        public const int Ok = 0, Failed = 1, BadArguments = 2;

        public static void Import()
        {
            int code;
            try
            {
                code = Run(Environment.GetCommandLineArgs());
            }
            catch (Exception e)
            {
                Debug.LogException(e);
                code = Failed;
            }

            EditorApplication.Exit(code);
        }

        public static int Run(string[] args)
        {
            if (!Read(args, out var manifests, out var folder, out var problem))
            {
                Debug.LogError($"KILN ERROR {problem}");
                return BadArguments;
            }

            var code = Ok;
            foreach (var manifest in manifests)
            {
                var report = KilnImporter.Import(manifest, folder);
                if (report.Success) Debug.Log(report);
                else
                {
                    Debug.LogError(report);
                    code = Failed;
                }
            }

            return code;
        }

        internal static bool Read(string[] args, out List<string> manifests, out string folder, out string problem)
        {
            manifests = new List<string>();
            folder = problem = null;
            for (var i = 0; i < args.Length; i++)
            {
                // A misspelled option must not fall back to a default in silence.
                if (!args[i].StartsWith("-kiln", StringComparison.OrdinalIgnoreCase)) continue;
                var isManifest = args[i].Equals("-kilnManifest", StringComparison.OrdinalIgnoreCase);
                if (!isManifest && !args[i].Equals("-kilnFolder", StringComparison.OrdinalIgnoreCase))
                    problem = $"unknown option {args[i]}";
                else if (i + 1 >= args.Length || args[i + 1].StartsWith("-", StringComparison.Ordinal))
                    problem = $"{args[i]} needs a value";
                else if (isManifest) manifests.Add(args[++i]);
                else if (folder != null) problem = "-kilnFolder is given twice";
                else folder = args[++i];
                if (problem != null) return false;
            }

            if (manifests.Count == 0) problem = "no -kilnManifest given";
            return problem == null;
        }
    }
}
