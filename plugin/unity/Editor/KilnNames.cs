using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.RegularExpressions;

namespace BlenderKiln
{
    static class KilnNames
    {
        /// <summary>
        /// The same rule as words() in plugin/tools/game_textures.py, so assets match the texture names:
        /// wooden-chair becomes WoodenChair, M_Metal_Rusted becomes Metal_Rusted.
        /// </summary>
        public static string Words(string name)
        {
            name = Regex.Replace(name, "^M_", "");
            name = Regex.Replace(name, @"[^\w-]+", "-");
            return string.Concat(name.Split('-').Where(part => part.Length > 0)
                .Select(part => char.ToUpperInvariant(part[0]) + part.Substring(1)));
        }

        public static string Texture(string fileName) =>
            fileName.StartsWith("T_", StringComparison.Ordinal) ? fileName : "T_" + fileName;

        /// <summary>
        /// Asset names per Blender material name. The model name is part of it: two models that both use
        /// "Wood" may share a folder. Two materials that end up equal ("Wood", "M_Wood") get a number,
        /// in name order so that the order in the file does not change which is which.
        /// </summary>
        public static Dictionary<string, string> Materials(string model, IEnumerable<string> names)
        {
            var result = new Dictionary<string, string>(StringComparer.Ordinal);
            var used = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (var name in names.OrderBy(n => n, StringComparer.Ordinal))
            {
                var words = Words(name);
                var asset = $"M_{model}_{(words.Length > 0 ? words : "Material")}";
                var candidate = asset;
                for (var n = 2; !used.Add(candidate); n++) candidate = $"{asset}_{n}";
                result.Add(name, candidate);
            }

            return result;
        }
    }
}
