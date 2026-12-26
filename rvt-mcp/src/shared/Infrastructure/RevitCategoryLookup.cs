using System;
using System.Collections.Generic;
using Autodesk.Revit.DB;

namespace RvtMcp.Plugin
{
    /// <summary>
    /// Fast, low-exception category lookup helpers shared across handlers.
    /// Searches <c>doc.Settings.Categories</c> and O(1) enum parsing before
    /// falling back to scanning <see cref="BuiltInCategory"/>.
    /// </summary>
    internal static class RevitCategoryLookup
    {
        private static readonly BuiltInCategory[] AllBuiltInCategories =
            (BuiltInCategory[])Enum.GetValues(typeof(BuiltInCategory));

        private static readonly HashSet<int> DefinedBuiltInIds = BuildDefinedIdSet();

        private static HashSet<int> BuildDefinedIdSet()
        {
            var set = new HashSet<int>();
            foreach (var bic in AllBuiltInCategories)
                set.Add((int)bic);
            return set;
        }

        private static Category TryGetCategory(Document doc, BuiltInCategory bic)
        {
            try { return Category.GetCategory(doc, bic); }
            catch { return null; }
        }

        private static Category FindInSettings(Document doc, string name)
        {
            try
            {
                var categories = doc?.Settings?.Categories;
                if (categories == null) return null;
                foreach (Category cat in categories)
                {
                    if (cat?.Name != null && cat.Name.Equals(name, StringComparison.OrdinalIgnoreCase))
                        return cat;
                }
            }
            catch { }
            return null;
        }

        internal static Category ResolveCategory(
            Document doc,
            string categoryName,
            bool matchOstEnumNames = true,
            bool matchStrippedOst = false)
        {
            if (doc == null || string.IsNullOrWhiteSpace(categoryName))
                return null;

            var trimmed = categoryName.Trim();

            var fromSettings = FindInSettings(doc, trimmed);
            if (fromSettings != null)
                return fromSettings;

            if (matchOstEnumNames && Enum.TryParse<BuiltInCategory>(trimmed, true, out var directBic))
            {
                var cat = TryGetCategory(doc, directBic);
                if (cat != null) return cat;
            }

            if (matchStrippedOst && !trimmed.StartsWith("OST_", StringComparison.OrdinalIgnoreCase)
                && Enum.TryParse<BuiltInCategory>("OST_" + trimmed, true, out var ostBic))
            {
                var cat = TryGetCategory(doc, ostBic);
                if (cat != null) return cat;
            }

            if (matchStrippedOst)
            {
                foreach (var value in AllBuiltInCategories)
                {
                    var enumName = value.ToString();
                    if (enumName.Equals(trimmed, StringComparison.OrdinalIgnoreCase)
                        || enumName.EndsWith(trimmed, StringComparison.OrdinalIgnoreCase)
                        || enumName.Replace("OST_", "").Equals(trimmed, StringComparison.OrdinalIgnoreCase))
                    {
                        var cat = TryGetCategory(doc, value);
                        if (cat != null) return cat;
                    }
                }
            }

            foreach (var bic in AllBuiltInCategories)
            {
                var cat = TryGetCategory(doc, bic);
                if (cat?.Name != null && cat.Name.Equals(trimmed, StringComparison.OrdinalIgnoreCase))
                    return cat;
            }

            return null;
        }

        internal static BuiltInCategory? ResolveBuiltInCategory(Document doc, string categoryName)
        {
            if (doc == null || string.IsNullOrWhiteSpace(categoryName))
                return null;

            var trimmed = categoryName.Trim();

            var fromSettings = FindInSettings(doc, trimmed);
            if (fromSettings != null)
            {
                var idVal = RevitCompat.GetId(fromSettings.Id);
                if (idVal >= int.MinValue && idVal <= int.MaxValue && DefinedBuiltInIds.Contains((int)idVal))
                    return (BuiltInCategory)(int)idVal;
            }

            if (Enum.TryParse<BuiltInCategory>(trimmed, true, out var directBic)
                && TryGetCategory(doc, directBic) != null)
                return directBic;

            foreach (var bic in AllBuiltInCategories)
            {
                var cat = TryGetCategory(doc, bic);
                if (cat?.Name != null && cat.Name.Equals(trimmed, StringComparison.OrdinalIgnoreCase))
                    return bic;
            }

            return null;
        }

        internal static List<Category> ResolveCategories(Document doc, IEnumerable<string> categoryNames)
        {
            var resolved = new List<Category>();
            if (doc == null || categoryNames == null) return resolved;

            foreach (var name in categoryNames)
            {
                if (string.IsNullOrWhiteSpace(name)) continue;
                var found = ResolveCategory(doc, name, matchOstEnumNames: true, matchStrippedOst: false);
                if (found != null) resolved.Add(found);
            }
            return resolved;
        }

        internal static Dictionary<long, string> BuildSettingsCategoryNameMap(Document doc)
        {
            var map = new Dictionary<long, string>();
            try
            {
                var categories = doc?.Settings?.Categories;
                if (categories == null) return map;
                foreach (Category cat in categories)
                {
                    if (cat == null) continue;
                    var key = RevitCompat.GetId(cat.Id);
                    if (!map.ContainsKey(key))
                        map[key] = cat.Name;
                }
            }
            catch { }
            return map;
        }
    }
}
