using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Reflection.PortableExecutable;
using Microsoft.CodeAnalysis;

namespace RvtMcp.Plugin
{
    internal sealed class SkippedScriptReference
    {
        public string Name { get; set; }
        public string Path { get; set; }
        public string Reason { get; set; }
    }

    /// <summary>
    /// Turns assembly paths into Roslyn references, skipping files whose metadata Roslyn cannot read
    /// (issue #38: protected add-in DLLs that the CLR loads but System.Reflection.Metadata rejects with CS0009).
    /// </summary>
    internal static class ScriptReferences
    {
        private sealed class CachedPathEntry
        {
            public long Length;
            public long LastWriteUtcTicks;
            public MetadataReference Reference;
            public SkippedScriptReference Skipped;
        }

        private static readonly ConcurrentDictionary<string, CachedPathEntry> PathCache =
            new ConcurrentDictionary<string, CachedPathEntry>(StringComparer.OrdinalIgnoreCase);

        internal static MetadataReference[] FromPaths(IEnumerable<string> paths, out SkippedScriptReference[] skipped)
        {
            var references = new List<MetadataReference>();
            var skips = new List<SkippedScriptReference>();
            foreach (var path in paths)
            {
                try
                {
                    references.Add(Load(path));
                }
                catch (Exception ex) when (ex is BadImageFormatException || ex is IOException || ex is UnauthorizedAccessException)
                {
                    skips.Add(new SkippedScriptReference
                    {
                        Name = Path.GetFileNameWithoutExtension(path),
                        Path = path,
                        Reason = ex.Message
                    });
                }
            }
            skipped = skips.ToArray();
            return references.ToArray();
        }

        /// <summary>
        /// Cached reference loader for loaded AppDomain assemblies and repeated compiles.
        /// Validates cached entries against file length and last-write timestamp.
        /// </summary>
        internal static MetadataReference[] FromCachedPaths(IEnumerable<string> paths, out SkippedScriptReference[] skipped, out string fingerprint)
        {
            var references = new List<MetadataReference>();
            var skips = new List<SkippedScriptReference>();
            var fp = new System.Text.StringBuilder();

            foreach (var path in paths)
            {
                if (string.IsNullOrEmpty(path)) continue;

                long len = -1;
                long writeTicks = -1;
                try
                {
                    var fi = new FileInfo(path);
                    if (fi.Exists)
                    {
                        len = fi.Length;
                        writeTicks = fi.LastWriteTimeUtc.Ticks;
                    }
                }
                catch
                {
                    len = -1;
                }

                if (len >= 0 && PathCache.TryGetValue(path, out var cached)
                    && cached.Length == len && cached.LastWriteUtcTicks == writeTicks)
                {
                    if (cached.Reference != null)
                    {
                        references.Add(cached.Reference);
                        fp.Append(path).Append('|').Append(len).Append('|').Append(writeTicks).Append(';');
                    }
                    else if (cached.Skipped != null)
                    {
                        skips.Add(cached.Skipped);
                    }
                    continue;
                }

                try
                {
                    var reference = Load(path);
                    references.Add(reference);
                    if (len >= 0)
                    {
                        PathCache[path] = new CachedPathEntry
                        {
                            Length = len,
                            LastWriteUtcTicks = writeTicks,
                            Reference = reference
                        };
                        fp.Append(path).Append('|').Append(len).Append('|').Append(writeTicks).Append(';');
                    }
                }
                catch (Exception ex) when (ex is BadImageFormatException || ex is IOException || ex is UnauthorizedAccessException)
                {
                    var skip = new SkippedScriptReference
                    {
                        Name = Path.GetFileNameWithoutExtension(path),
                        Path = path,
                        Reason = ex.Message
                    };
                    skips.Add(skip);
                    if (len >= 0)
                    {
                        PathCache[path] = new CachedPathEntry
                        {
                            Length = len,
                            LastWriteUtcTicks = writeTicks,
                            Skipped = skip
                        };
                    }
                    else
                    {
                        PathCache.TryRemove(path, out _);
                    }
                }
            }

            skipped = skips.ToArray();
            fingerprint = fp.ToString();
            return references.ToArray();
        }

        private static MetadataReference Load(string path)
        {
            using (var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
            {
                var metadata = AssemblyMetadata.CreateFromStream(stream, PEStreamOptions.PrefetchMetadata);
                try
                {
                    // Read what Roslyn reads eagerly when it opens a reference: the assembly identity and the
                    // identities of its assembly references. Method/field signatures are read lazily and do not break compiles.
                    foreach (var module in metadata.GetModules())
                    {
                        var reader = module.GetMetadataReader();
                        if (reader.IsAssembly)
                        {
                            var definition = reader.GetAssemblyDefinition();
                            reader.GetString(definition.Name);
                            reader.GetBlobBytes(definition.PublicKey);
                        }
                        foreach (var handle in reader.AssemblyReferences)
                        {
                            var reference = reader.GetAssemblyReference(handle);
                            reader.GetString(reference.Name);
                            reader.GetBlobBytes(reference.PublicKeyOrToken);
                        }
                    }
                    return metadata.GetReference(filePath: path);
                }
                catch
                {
                    metadata.Dispose();
                    throw;
                }
            }
        }
    }
}
