using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Autodesk.Revit.UI;
using Newtonsoft.Json.Linq;
using RvtMcp.Scripting;
#if NETCOREAPP
using System.Runtime.Loader;
#endif

namespace RvtMcp.Plugin.Handlers
{
    public class SendCodeToRevitHandler : IRevitCommand
    {
        private const int MaxCompiledCacheEntries = 64;
        private static readonly object CacheLock = new object();
        private static readonly Dictionary<string, LinkedListNode<(string Key, ScriptCompileResult Result)>> CompiledCache =
            new Dictionary<string, LinkedListNode<(string Key, ScriptCompileResult Result)>>(StringComparer.Ordinal);
        private static readonly LinkedList<(string Key, ScriptCompileResult Result)> CompiledLru =
            new LinkedList<(string Key, ScriptCompileResult Result)>();
        private static readonly ConcurrentDictionary<string, byte> LoggedSkippedRefs =
            new ConcurrentDictionary<string, byte>(StringComparer.OrdinalIgnoreCase);

        private sealed class ScriptRuntimeException : Exception
        {
            public ScriptRuntimeException(string message) : base(message) { }
        }

#if NETCOREAPP
        private sealed class CollectibleScriptLoadContext : AssemblyLoadContext
        {
            public CollectibleScriptLoadContext() : base(isCollectible: true) { }

            protected override Assembly Load(AssemblyName assemblyName)
            {
                return ResolvePinnedAssembly(assemblyName.Name)
                    ?? AppDomain.CurrentDomain.GetAssemblies()
                        .Where(a => !a.IsDynamic && !a.IsCollectible
                            && string.Equals(a.GetName().Name, assemblyName.Name, StringComparison.OrdinalIgnoreCase))
                        .OrderByDescending(a => a.GetName().Version)
                        .FirstOrDefault();
            }
        }
#endif

        private static Assembly ResolvePinnedAssembly(string simpleName)
        {
            if (string.Equals(simpleName, "RevitAPIUI", StringComparison.OrdinalIgnoreCase))
                return typeof(UIApplication).Assembly;
            if (string.Equals(simpleName, "RevitAPI", StringComparison.OrdinalIgnoreCase))
                return typeof(Autodesk.Revit.DB.Document).Assembly;
            if (string.Equals(simpleName, typeof(SendCodeToRevitHandler).Assembly.GetName().Name, StringComparison.OrdinalIgnoreCase))
                return typeof(SendCodeToRevitHandler).Assembly;
            if (string.Equals(simpleName, "Newtonsoft.Json", StringComparison.OrdinalIgnoreCase))
                return typeof(JObject).Assembly;
            return null;
        }

        public string Name => "send_code_to_revit";
        public string Description => "Send C# code to Revit to compile and execute dynamically";
        public string ParametersSchema => @"{""type"":""object"",""properties"":{""code"":{""type"":""string"",""description"":""C# code to compile and execute in Revit""}},""required"":[""code""]}";

        public CommandResult Execute(UIApplication app, string paramsJson)
        {
            var request = JObject.Parse(paramsJson);
            var code = request.Value<string>("code");

            if (ScriptWireRequest.HasEnhancedOptions(request))
                return Fail(ScriptErrorCodes.CapabilityRequired + ": Enhanced script requests require a matching gateway envelope.");

            if (string.IsNullOrWhiteSpace(code))
                return Fail("code parameter is required.");

            try
            {
                var fullCode = SendCodeSourceBuilder.Build(code);
                var references = LoadReferences(GetLoadedReferenceAssemblies(), out var skipped, out var refFingerprint);
                var cacheKey = ComputeCacheKey("legacy", refFingerprint, fullCode);

                byte[] assemblyBytes;
                if (TryGetCachedCompile(cacheKey, out var cached))
                {
                    assemblyBytes = cached.AssemblyBytes;
                }
                else
                {
                    var syntaxTree = CSharpSyntaxTree.ParseText(fullCode);
                    var compilation = CSharpCompilation.Create(
                        "McpDynamic_" + Guid.NewGuid().ToString("N").Substring(0, 8),
                        new[] { syntaxTree },
                        references,
                        new CSharpCompilationOptions(OutputKind.DynamicallyLinkedLibrary));
                    compilation = SendCodeDocumentRewriter.Apply(compilation, syntaxTree);

                    using (var ms = new MemoryStream())
                    {
                        var compileResult = compilation.Emit(ms);

                        if (!compileResult.Success)
                        {
                            var errors = compileResult.Diagnostics
                                .Where(d => d.Severity == DiagnosticSeverity.Error)
                                .Select(d => d.ToString())
                                .Take(5)
                                .ToArray();
                            Failures.FailureControl.NotifyCompileFailed();
                            return Fail("Compilation failed:\n" + string.Join("\n", errors) + SkippedNote(skipped));
                        }

                        assemblyBytes = ms.ToArray();
                        StoreCachedCompile(cacheKey, new ScriptCompileResult { Success = true, AssemblyBytes = assemblyBytes });
                    }
                }

                var output = InvokeScriptBytes(
                    assemblyBytes,
                    assembly =>
                    {
                        var type = assembly.GetType("McpDynamicScript");
                        if (type == null)
                            throw new InvalidOperationException("Class 'McpDynamicScript' not found. Ensure your code defines this class with a static Run(UIApplication) method.");
                        var method = type.GetMethod("Run", BindingFlags.Public | BindingFlags.Static);
                        if (method == null)
                            throw new InvalidOperationException("Method 'Run(UIApplication)' not found in McpDynamicScript.");
                        using (McpDocument.Begin(app))
                            return method.Invoke(null, new object[] { app });
                    },
                    state: null);

                // Live wire returns raw output so the agent can read structured JSON
                // (anonymous objects serialize properly, strings stay strings, numbers stay numbers).
                // Persistence paths (McpLogger, McpSessionLog, JournalEntry, bake suggestions, usage
                // events) call BakeRedactor independently at write time, so logs/bakes remain redacted.
                if (skipped.Length != 0)
                    return CommandResult.Ok(new { executed = true, result = output, skipped_references = SkippedDto(skipped) });
                return CommandResult.Ok(new
                {
                    executed = true,
                    result = output
                });
            }
            catch (ScriptRuntimeException ex)
            {
                return Fail($"Runtime error: {ex.Message}");
            }
            catch (TargetInvocationException ex)
            {
                return Fail($"Runtime error: {ex.InnerException?.Message ?? ex.Message}");
            }
            catch (Exception ex)
            {
                return Fail($"Error: {ex.Message}");
            }
        }

        internal CommandResult ExecuteProtocol(UIApplication app, string parameters, JObject metadata, ScriptExecutionState state)
        {
            if (!ScriptProtocol.IsReady)
            {
                Failures.FailureControl.NotifyCompileFailed();
                return Fail(ScriptErrorCodes.CapabilityRequired + ": Script protocol is not enabled in this add-in.");
            }
            try
            {
                var request = ScriptWireRequest.Parse(parameters);
                request.ValidateMetadata(metadata);
                return ExecuteEnhanced(app, request.Input, request.Modules, state);
            }
            catch (ScriptContractException ex) { Failures.FailureControl.NotifyCompileFailed(); return Fail(ex.ErrorCode + ": " + ex.Message); }
            catch (Exception ex) { Failures.FailureControl.NotifyCompileFailed(); return Fail(ScriptErrorCodes.InputInvalid + ": " + ex.Message); }
        }

        internal CommandResult ExecuteEnhanced(UIApplication app, ScriptInput input, IReadOnlyList<ScriptModuleRevision> modules, ScriptExecutionState state = null)
        {
            try
            {
                var references = LoadReferences(GetLoadedReferenceAssemblies(), out var skipped, out var refFingerprint);
                ScriptCompileResult compiled = null;
                string cacheKey = null;

                if (!input.CompileOnly)
                {
                    cacheKey = ComputeEnhancedCacheKey(refFingerprint, input, modules);
                    if (TryGetCachedCompile(cacheKey, out var cached))
                    {
                        state?.Compiling();
                        compiled = cached;
                        state?.CompileFinished();
                    }
                }

                if (compiled == null)
                {
                    compiled = SendCodeCompiler.Compile(input, modules, references, () => state?.Compiling());
                    state?.CompileFinished();
                    if (compiled.Success && !input.CompileOnly && cacheKey != null)
                        StoreCachedCompile(cacheKey, compiled);
                }

                if (!compiled.Success)
                {
                    state?.Failed();
                    Failures.FailureControl.NotifyCompileFailed();
                    return new CommandResult { Success = false,
                        Error = compiled.ErrorCode + ": " + string.Join("\n", compiled.Diagnostics.Select(d =>
                            McpResponsePrivacy.RedactErrorForResponse(d.Source + ":" + d.Line + ":" + d.Column + " " + d.DiagnosticId + " " + d.Message)))
                            + SkippedNote(skipped),
                        Data = new { compiled = false, compile_only = input.CompileOnly, executed = false,
                            diagnostics = compiled.Diagnostics.Select(d => new {
                                source = McpResponsePrivacy.RedactErrorForResponse(d.Source), line = d.Line, column = d.Column,
                                diagnostic_id = d.DiagnosticId, message = McpResponsePrivacy.RedactErrorForResponse(d.Message) }).ToArray() } };
                }
                if (input.CompileOnly)
                {
                    state?.Compiled();
                    return CommandResult.Ok(new { compiled = true, compile_only = true, executed = false,
                        diagnostics = Array.Empty<object>(), module_signatures = compiled.ModuleSignatures,
                        compile_host = ScriptCompileHost.Capture(int.Parse(app.Application.VersionNumber, System.Globalization.CultureInfo.InvariantCulture)) });
                }

                var output = InvokeScriptBytes(
                    compiled.AssemblyBytes,
                    assembly =>
                    {
                        var method = assembly.GetType(ScriptCompileResult.EntryType).GetMethod("Invoke", BindingFlags.Public | BindingFlags.Static,
                            null, new[] { typeof(UIApplication), typeof(string) }, null);
                        state?.Invoking();
                        using (McpDocument.Begin(app))
                            return method.Invoke(null, new object[] { app, input.Data.Json });
                    },
                    state);

                if (skipped.Length != 0)
                    return CommandResult.Ok(new { executed = true, result = output, skipped_references = SkippedDto(skipped) });
                return CommandResult.Ok(new { executed = true, result = output });
            }
            catch (ScriptContractException ex)
            {
                if (state?.InvokeStarted != true) Failures.FailureControl.NotifyCompileFailed();
                state?.Failed(); return Fail(ex.ErrorCode + ": " + ex.Message);
            }
            catch (ScriptRuntimeException ex) { state?.Failed(); return Fail("Runtime error: " + ex.Message); }
            catch (TargetInvocationException ex) { state?.Failed(); return Fail("Runtime error: " + (ex.InnerException?.Message ?? ex.Message)); }
            catch (Exception ex) { state?.Failed(); return Fail("Error: " + ex.Message); }
        }

        private static IEnumerable<Assembly> GetLoadedReferenceAssemblies()
        {
            return AppDomain.CurrentDomain.GetAssemblies()
                .Where(a => !a.IsDynamic && !a.IsCollectible && !string.IsNullOrEmpty(a.Location) && File.Exists(a.Location))
                .GroupBy(a => a.GetName().Name)
                .Select(g => ResolvePinnedAssembly(g.Key) ?? g.OrderByDescending(a => a.GetName().Version).First());
        }

        private static object InvokeScriptBytes(byte[] assemblyBytes, Func<Assembly, object> invoker, ScriptExecutionState state)
        {
#if NETCOREAPP
            var alc = new CollectibleScriptLoadContext();
            try
            {
                using (var stream = new MemoryStream(assemblyBytes, writable: false))
                {
                    var assembly = alc.LoadFromStream(stream);
                    object output;
                    try
                    {
                        output = invoker(assembly);
                    }
                    catch (TargetInvocationException ex)
                    {
                        throw new ScriptRuntimeException(ex.InnerException?.Message ?? ex.Message);
                    }

                    if (state != null)
                        output = state.Complete(output);

                    var materialized = MaterializeBeforeUnload(output);
                    state?.ReplaceLegacyReturned(materialized);
                    return materialized;
                }
            }
            finally
            {
                alc.Unload();
            }
#else
            var assembly = Assembly.Load(assemblyBytes);
            var output = invoker(assembly);
            return state == null ? output : state.Complete(output);
#endif
        }

        private static object MaterializeBeforeUnload(object value)
        {
            if (value == null || value is string || value is JToken || value is decimal || value.GetType().IsPrimitive)
                return value;
            try { return JToken.FromObject(value); }
            catch { return value.ToString(); }
        }

        private static string ComputeEnhancedCacheKey(string refFingerprint, ScriptInput input, IReadOnlyList<ScriptModuleRevision> modules)
        {
            var sb = new StringBuilder();
            sb.Append(input.Data.IsProvided ? '1' : '0').Append('\0')
              .Append(input.ResultContract).Append('\0')
              .Append(string.Join(",", input.Modules)).Append('\0');
            if (modules != null)
            {
                foreach (var m in modules)
                {
                    if (m == null) return null;
                    sb.Append(m.Hash).Append('\0');
                }
            }
            sb.Append(input.Code);
            return ComputeCacheKey("enhanced", refFingerprint, sb.ToString());
        }

        private static string ComputeCacheKey(string mode, string refFingerprint, string payload)
        {
            if (payload == null) return null;
            using (var sha = SHA256.Create())
            {
                var bytes = Encoding.UTF8.GetBytes(mode + "\0" + refFingerprint + "\0" + payload);
                var hash = sha.ComputeHash(bytes);
                return BitConverter.ToString(hash).Replace("-", "");
            }
        }

        private static bool TryGetCachedCompile(string key, out ScriptCompileResult result)
        {
            result = null;
            if (key == null) return false;
            lock (CacheLock)
            {
                if (!CompiledCache.TryGetValue(key, out var node))
                    return false;
                CompiledLru.Remove(node);
                CompiledLru.AddFirst(node);
                result = node.Value.Result;
                return true;
            }
        }

        private static void StoreCachedCompile(string key, ScriptCompileResult result)
        {
            if (key == null || result == null || result.AssemblyBytes == null) return;
            lock (CacheLock)
            {
                if (CompiledCache.TryGetValue(key, out var existing))
                {
                    CompiledLru.Remove(existing);
                    existing.Value = (key, result);
                    CompiledLru.AddFirst(existing);
                    return;
                }

                var node = CompiledLru.AddFirst((key, result));
                CompiledCache[key] = node;
                while (CompiledLru.Count > MaxCompiledCacheEntries)
                {
                    var last = CompiledLru.Last;
                    CompiledLru.RemoveLast();
                    CompiledCache.Remove(last.Value.Key);
                }
            }
        }

        // Issue #38: a loaded add-in DLL whose metadata Roslyn cannot read is skipped instead of failing every compile.
        private static MetadataReference[] LoadReferences(IEnumerable<Assembly> assemblies, out SkippedScriptReference[] skipped, out string fingerprint)
        {
            var references = ScriptReferences.FromCachedPaths(assemblies.Select(a => a.Location), out skipped, out fingerprint);
            foreach (var skip in skipped)
            {
                if (LoggedSkippedRefs.TryAdd(skip.Path ?? skip.Name, 0))
                {
                    try { DiagnosticLog.Write("SendCodeReferences", $"Skipped reference {skip.Name} ({skip.Path}): {skip.Reason}", AuthToken.RevitVersion); }
                    catch { /* diagnostic path must not break compilation */ }
                }
            }
            return references;
        }

        private static object[] SkippedDto(SkippedScriptReference[] skipped) =>
            skipped.Select(s => (object)new { name = s.Name, reason = s.Reason }).ToArray();

        private static string SkippedNote(SkippedScriptReference[] skipped) =>
            skipped.Length == 0 ? string.Empty
                : "\nSkipped references (unreadable metadata): " + string.Join(", ", skipped.Select(s => s.Name));

        private static CommandResult Fail(string error)
        {
            return CommandResult.Fail(McpResponsePrivacy.RedactErrorForResponse(error));
        }
    }
}
