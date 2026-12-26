using System.Runtime.InteropServices;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace CsiMcp;

internal static class Program
{
    private static readonly JsonSerializerOptions JsonOpts = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        WriteIndented = false
    };

    // MCP protocol envelope fields (protocolVersion, serverInfo, inputSchema, isError) must stay camelCase.
    private static readonly JsonSerializerOptions McpJsonOpts = new()
    {
        PropertyNamingPolicy = null,
        WriteIndented = false
    };

    private static readonly CsiClient Client = new();
    private static readonly object[] CachedTools = BuildTools();
    private const int RpcECallRejected = unchecked((int)0x80010001);
    private const int RpcEServerCallRetryLater = unchecked((int)0x8001010A);

    [STAThread]
    private static void Main(string[] args)
    {
        if (args.Any(a => a.Equals("--self-test-etabs", StringComparison.OrdinalIgnoreCase)))
        {
            RunEtabsSelfTest();
            return;
        }
        if (args.Any(a => a.Equals("--self-test-safe", StringComparison.OrdinalIgnoreCase)))
        {
            RunSafeSelfTest();
            return;
        }
        if (args.Any(a => a.Equals("--self-test-all", StringComparison.OrdinalIgnoreCase)))
        {
            RunEtabsSelfTest();
            RunSafeSelfTest();
            return;
        }

        ComMessageFilter.Register();
        try
        {
            var utf8NoBom = new UTF8Encoding(false);
            using var reader = new StreamReader(Console.OpenStandardInput(), utf8NoBom, false, 65536);
            using var writer = new StreamWriter(Console.OpenStandardOutput(), utf8NoBom, 65536) { AutoFlush = true };

            while (reader.ReadLine() is { } rawLine)
            {
                var line = rawLine.Trim().TrimStart('\uFEFF');
                if (string.IsNullOrWhiteSpace(line)) continue;

                JsonNode? id = null;
                try
                {
                    using var doc = JsonDocument.Parse(line);
                    var root = doc.RootElement;
                    if (root.TryGetProperty("id", out var idEl))
                        id = JsonNode.Parse(idEl.GetRawText());

                    if (!root.TryGetProperty("method", out var methodEl))
                        continue;

                    var method = methodEl.GetString() ?? "";
                    root.TryGetProperty("params", out var @params);

                    if (method.StartsWith("notifications/", StringComparison.Ordinal))
                        continue;

                    string clientProto = "2024-11-05";
                    if (method == "initialize" && @params.ValueKind == JsonValueKind.Object
                        && @params.TryGetProperty("protocolVersion", out var pvEl)
                        && pvEl.ValueKind == JsonValueKind.String
                        && !string.IsNullOrWhiteSpace(pvEl.GetString()))
                    {
                        clientProto = pvEl.GetString()!;
                    }

                    object result = method switch
                    {
                        "initialize" => new
                        {
                            protocolVersion = clientProto,
                            capabilities = new { tools = new { listChanged = false } },
                            serverInfo = new { name = "csi-mcp", version = "2.3.0" }
                        },
                        "ping" => new { },
                        "tools/list" => new { tools = CachedTools },
                        "tools/call" => HandleToolCall(@params),
                        _ => throw new NotSupportedException($"Method '{method}' không được hỗ trợ.")
                    };

                    WriteResponse(writer, id, result, null);
                }
                catch (NotSupportedException ex)
                {
                    if (id is not null)
                        WriteResponse(writer, id, null, new { code = -32601, message = ex.Message });
                }
                catch (Exception ex)
                {
                    Console.Error.WriteLine($"[csi-mcp] Error: {ex.Message}");
                    if (id is not null)
                        WriteResponse(writer, id, null, new { code = -32603, message = ex.Message });
                }
            }
        }
        finally
        {
            ComMessageFilter.Revoke();
        }
    }

    private static void WriteResponse(StreamWriter writer, JsonNode? id, object? result, object? error)
    {
        var payload = new JsonObject { ["jsonrpc"] = "2.0", ["id"] = id?.DeepClone() };
        if (error is not null)
            payload["error"] = JsonSerializer.SerializeToNode(error, McpJsonOpts);
        else
            payload["result"] = JsonSerializer.SerializeToNode(result, McpJsonOpts);

        writer.WriteLine(payload.ToJsonString(McpJsonOpts));
    }

    private static object HandleToolCall(JsonElement @params)
    {
        var toolName = @params.GetProperty("name").GetString() ?? "";
        var args = @params.TryGetProperty("arguments", out var a) ? a : default;

        for (int attempt = 0; attempt < 2; attempt++)
        {
            try
            {
                object res = DispatchTool(toolName, args, allowBatch: true);
                return new
                {
                    content = new[] { new { type = "text", text = JsonSerializer.Serialize(res, JsonOpts) } },
                    isError = false
                };
            }
            catch (COMException comEx) when (attempt == 0 && (comEx.HResult == RpcECallRejected || comEx.HResult == RpcEServerCallRetryLater))
            {
                Console.Error.WriteLine($"[csi-mcp] Transient COM busy ({comEx.HResult:X8}) on '{toolName}', retrying once...");
                Thread.Sleep(150);
            }
            catch (Exception ex)
            {
                return new
                {
                    content = new[] { new { type = "text", text = ex.Message } },
                    isError = true
                };
            }
        }
        return new
        {
            content = new[] { new { type = "text", text = $"COM call '{toolName}' failed after retry." } },
            isError = true
        };
    }

    private static object DispatchTool(string toolName, JsonElement args, bool allowBatch)
    {
        return toolName switch
            {
                "csi_batch" => allowBatch
                    ? RunBatch(args)
                    : throw new ArgumentException("Không cho phép gọi lồng 'csi_batch' bên trong 'csi_batch'."),

                "csi_connect" => Client.Connect(
                    GetStr(args, "app") ?? "etabs",
                    GetBool(args, "start_new") ?? false,
                    GetStr(args, "file_path")),

                "csi_model_info" => Client.ModelInfo(),

                "csi_set_units" => Client.SetUnits(GetStr(args, "units") ?? "kN_m_C"),

                "csi_create_grid_model" => Client.CreateGridModel(
                    GetBool(args, "new_model") ?? true,
                    GetStr(args, "units") ?? "kN_m_C",
                    GetInt(args, "num_stories") ?? 5,
                    GetDouble(args, "typical_story_height") ?? 3.3,
                    GetDouble(args, "bottom_story_height") ?? 3.9,
                    GetInt(args, "num_lines_x") ?? 4,
                    GetInt(args, "num_lines_y") ?? 4,
                    GetDouble(args, "spacing_x") ?? 6.0,
                    GetDouble(args, "spacing_y") ?? 6.0,
                    ParseGridLines(args, "x_lines"),
                    ParseGridLines(args, "y_lines")),

                "csi_define_stories" => Client.DefineStories(
                    GetDouble(args, "base_elevation") ?? 0.0,
                    ParseStories(args)),

                "csi_define_material" => Client.DefineMaterial(
                    GetStr(args, "name"),
                    GetStr(args, "mat_type"),
                    GetStr(args, "preset"),
                    GetDouble(args, "e_mod"),
                    GetDouble(args, "poisson"),
                    GetDouble(args, "gamma"),
                    GetDouble(args, "fc"),
                    GetDouble(args, "fy"),
                    GetDouble(args, "fu")),

                "csi_define_frame_section" => Client.DefineFrameSection(
                    GetReqStr(args, "name"),
                    GetStr(args, "shape") ?? "rectangle",
                    GetReqStr(args, "material"),
                    GetDouble(args, "t3") ?? 0.4,
                    GetDouble(args, "t2") ?? 0.25,
                    GetDouble(args, "tf") ?? 0.012,
                    GetDouble(args, "tw") ?? 0.008,
                    GetStr(args, "rebar_type"),
                    GetDouble(args, "cover") ?? 0.03,
                    GetStr(args, "rebar_mat") ?? GetStr(args, "rebar_material")),

                "csi_define_area_section" => Client.DefineAreaSection(
                    GetReqStr(args, "name"),
                    GetStr(args, "kind") ?? "slab",
                    GetReqStr(args, "material"),
                    GetDouble(args, "thickness") ?? 0.12,
                    GetStr(args, "slab_type") ?? "Slab",
                    GetStr(args, "shell_type") ?? "ShellThin"),

                "csi_add_frames" => Client.AddFrames(ParseFrames(args)),

                "csi_add_areas" => Client.AddAreas(ParseAreas(args)),

                "csi_define_load_pattern" => Client.DefineLoadPattern(
                    GetReqStr(args, "name"),
                    GetStr(args, "type") ?? GetStr(args, "pattern_type") ?? "Dead",
                    GetDouble(args, "self_weight") ?? 0.0,
                    GetBool(args, "add_case") ?? true,
                    GetStr(args, "action") ?? "add",
                    (GetStr(args, "type") ?? GetStr(args, "pattern_type")) is not null),

                "csi_run_analysis" => Client.RunAnalysis(GetStr(args, "action") ?? "run"),

                "csi_get_table" => Client.GetTable(
                    GetReqStr(args, "table_key"),
                    GetStr(args, "group"),
                    GetStrArray(args, "fields"),
                    GetInt(args, "limit") ?? 100,
                    GetStr(args, "export_csv_path"),
                    GetStrArray(args, "output_cases")),

                "csi_set_table" => Client.SetTable(
                    GetReqStr(args, "table_key"),
                    GetStrArray(args, "fields") ?? throw new ArgumentException("Thiếu fields"),
                    ParseRows(args),
                    GetStr(args, "mode") ?? "replace",
                    GetStr(args, "merge_key"),
                    GetBool(args, "allow_unsafe") ?? false),

                "csi_file_action" => Client.FileAction(
                    GetReqStr(args, "action"),
                    GetReqStr(args, "path")),

                "csi_assign_restraints" => Client.AssignRestraints(
                    GetStrArray(args, "points"),
                    GetDouble(args, "z_elevation"),
                    GetDouble(args, "tol") ?? 1e-3,
                    GetStr(args, "preset"),
                    GetBoolArray(args, "dof")),

                "csi_assign_area_load" => Client.AssignAreaLoad(ParseAreaLoads(args)),

                "csi_assign_frame_load" => Client.AssignFrameLoad(ParseFrameLoads(args)),

                "csi_assign_point_load" => Client.AssignPointLoad(ParsePointLoads(args)),

                "csi_assign_diaphragm" => Client.AssignDiaphragm(
                    GetReqStr(args, "name"),
                    GetBool(args, "semi_rigid") ?? false,
                    GetStrArray(args, "areas"),
                    GetStr(args, "story")),

                "csi_define_load_combo" => Client.DefineLoadCombo(
                    ParseCombos(args),
                    GetStr(args, "preset"),
                    GetStr(args, "dead"),
                    GetStr(args, "sdl"),
                    GetStr(args, "live"),
                    GetStr(args, "wind_x"),
                    GetStr(args, "wind_y")),

                "csi_run_concrete_design" => Client.RunConcreteDesign(
                    GetStr(args, "action") ?? "run",
                    GetStr(args, "code"),
                    GetStrArray(args, "strength_combos")),

                "csi_define_tendon" => Client.DefineTendon(
                    GetReqStr(args, "name"),
                    GetStr(args, "material"),
                    GetDouble(args, "area") ?? 0.0000987,
                    GetInt(args, "modeling_option") ?? 1),

                "csi_add_tendons" => Client.AddTendons(
                    GetStr(args, "action") ?? "add",
                    ParseTendons(args)),

                "csi_define_design_strips" => Client.DefineDesignStrips(
                    GetStr(args, "action") ?? "add",
                    ParseDesignStrips(args),
                    GetStrArray(args, "delete_names")),

                "csi_assign_springs" => Client.AssignSprings(
                    GetReqStr(args, "spring_type"),
                    GetReqStr(args, "prop_name"),
                    GetDoubleArray(args, "stiffness") ?? [],
                    GetStrArray(args, "targets"),
                    GetInt(args, "nonlinear_option") ?? 0),

                "csi_add_openings" => Client.AddOpenings(
                    args.ValueKind == JsonValueKind.Object && args.TryGetProperty("areas", out _) ? ParseAreas(args) : null,
                    GetStrArray(args, "existing_areas"),
                    GetBool(args, "is_opening") ?? true,
                    GetStr(args, "drop_panel_name"),
                    GetStr(args, "material"),
                    GetDouble(args, "drop_thickness")),

                "csi_define_load_case" => Client.DefineLoadCase(
                    GetReqStr(args, "name"),
                    GetReqStr(args, "case_type"),
                    ParseLoadCaseItems(args),
                    GetStr(args, "base_case"),
                    GetInt(args, "max_modes") ?? 12,
                    GetInt(args, "min_modes") ?? 1,
                    GetStr(args, "initial_case"),
                    GetInt(args, "geo_nonlin") ?? 0,
                    GetDouble(args, "creep_coeff") ?? 2.0,
                    GetDouble(args, "shrinkage_strain") ?? 0.0003,
                    GetDouble(args, "age_at_load") ?? 28,
                    GetDouble(args, "crack_age") ?? 28),

                "csi_set_analysis_options" => Client.SetAnalysisOptions(
                    GetReqStr(args, "action"),
                    GetStrArray(args, "targets"),
                    GetDoubleArray(args, "modifiers"),
                    GetDouble(args, "max_mesh_size"),
                    ParseMassLoads(args),
                    GetBool(args, "p_delta_include"),
                    GetBool(args, "auto_offset"),
                    GetDouble(args, "offset_len1"),
                    GetDouble(args, "offset_len2"),
                    GetDouble(args, "rigid_zone"),
                    GetBoolArray(args, "release_i"),
                    GetBoolArray(args, "release_j"),
                    GetStr(args, "mass_source_name"),
                    ParseMassLoadsByKey(args, "p_delta_loads")),

                "csi_assign_pier_spandrel" => Client.AssignPierSpandrel(
                    GetReqStr(args, "label_type"),
                    GetReqStr(args, "label_name"),
                    GetStrArray(args, "areas"),
                    GetStrArray(args, "frames")),

                "csi_run_slab_design" => Client.RunSlabDesign(
                    GetStr(args, "action") ?? "run",
                    GetStr(args, "code"),
                    GetStrArray(args, "strength_combos"),
                    GetStrArray(args, "service_combos"),
                    GetInt(args, "limit") ?? 100,
                    GetStr(args, "export_csv_path")),

                "csi_run_wall_design" => Client.RunWallDesign(
                    GetStr(args, "action") ?? "pier_summary",
                    GetStrArray(args, "strength_combos"),
                    GetInt(args, "limit") ?? 100),

                "csi_list_tables" => Client.ListTables(
                    GetStr(args, "keyword"),
                    GetStr(args, "table_key")),

                "csi_get_results" => Client.GetResults(
                    GetReqStr(args, "result_type"),
                    GetStrArray(args, "fields"),
                    GetInt(args, "limit") ?? 100,
                    GetStr(args, "export_csv_path"),
                    GetStrArray(args, "output_cases")),

                "csi_export_model" => Client.ExportModel(
                    GetStr(args, "file_path") ?? GetReqStr(args, "path"),
                    GetStr(args, "format")),

                "csi_capture_window" => Client.CaptureWindow(
                    GetReqStr(args, "output_path"),
                    GetStr(args, "app"),
                    GetBool(args, "client_only") ?? false,
                    GetInt(args, "crop_top") ?? 0,
                    GetInt(args, "crop_bottom") ?? 0),

                "csi_get_objects" => Client.GetObjects(
                    GetStr(args, "action") ?? "list",
                    GetStr(args, "object_type"),
                    GetStr(args, "story"),
                    GetStr(args, "section"),
                    GetDouble(args, "z_elevation"),
                    GetDouble(args, "tol") ?? 0.01,
                    GetStr(args, "group_name"),
                    GetStrArray(args, "objects"),
                    GetInt(args, "limit") ?? 200,
                    GetBool(args, "include_coords") ?? false),

                "csi_assign_diaphragm_load" => Client.AssignDiaphragmLoad(
                    GetReqStr(args, "load_pattern"),
                    ParseDiaphragmLoads(args),
                    GetBool(args, "clear_existing") ?? false,
                    GetDouble(args, "ecc_ratio")),

                "csi_assign_modifiers" => Client.AssignModifiers(
                    GetStr(args, "object_type") ?? "frame",
                    GetStr(args, "preset"),
                    GetStrArray(args, "targets"),
                    GetStr(args, "section"),
                    GetStr(args, "story"),
                    GetDoubleArray(args, "modifiers"),
                    GetBoolArray(args, "release_i"),
                    GetBoolArray(args, "release_j"),
                    GetBool(args, "auto_offset"),
                    GetDouble(args, "offset_len1"),
                    GetDouble(args, "offset_len2"),
                    GetDouble(args, "rigid_zone"),
                    GetInt(args, "cardinal_point"),
                    GetBool(args, "mirror2"),
                    GetBool(args, "stiff_transform")),

                "csi_modify_objects" => Client.ModifyObjects(
                    GetReqStr(args, "action"),
                    GetStr(args, "object_type") ?? "frame",
                    GetStrArray(args, "targets"),
                    GetStr(args, "old_section"),
                    GetStr(args, "new_section"),
                    GetStr(args, "story"),
                    GetStr(args, "load_pattern")),

                "csi_apply_tcvn_wind" => Client.ApplyTcvnWind(
                    GetStr(args, "wind_zone") ?? "III",
                    GetStr(args, "terrain") ?? "B",
                    GetDouble(args, "beta") ?? 0.02,
                    GetStr(args, "mode") ?? "perimeter_beams",
                    GetBool(args, "auto_sync_modal") ?? true,
                    GetBool(args, "setup_template_c2") ?? false,
                    GetBool(args, "include_friction") ?? true,
                    GetBool(args, "include_torsion") ?? true,
                    GetDouble(args, "c_fr") ?? 0.02,
                    GetDouble(args, "t1x_est") ?? 1.2,
                    GetDouble(args, "t1y_est") ?? 1.2,
                    GetDouble(args, "h_main"),
                    ParseStoryOverrides(args)),

                "csi_audit_model" => Client.AuditModel(),

                _ => throw new ArgumentException($"Tool '{toolName}' không tồn tại.")
            };
    }

    private static object RunBatch(JsonElement args)
    {
        bool stopOnError = GetBool(args, "stop_on_error") ?? true;
        var results = new List<object>();
        int ok = 0, fail = 0;
        if (args.ValueKind != JsonValueKind.Object || !args.TryGetProperty("commands", out var cmds) || cmds.ValueKind != JsonValueKind.Array)
            throw new ArgumentException("Cần truyền mảng 'commands': [{tool, arguments}].");

        int idx = 0;
        foreach (var cmd in cmds.EnumerateArray())
        {
            string tName = GetReqStr(cmd, "tool");
            var tArgs = cmd.TryGetProperty("arguments", out var ta) ? ta : default;
            try
            {
                var r = DispatchTool(tName, tArgs, allowBatch: false);
                ok++;
                results.Add(new { index = idx, tool = tName, ok = true, result = r });
            }
            catch (Exception ex)
            {
                fail++;
                results.Add(new { index = idx, tool = tName, ok = false, error = ex.Message });
                if (stopOnError) break;
            }
            idx++;
        }
        return new { total = cmds.GetArrayLength(), succeeded = ok, failed = fail, stop_on_error = stopOnError, results };
    }

    private static List<MassSourceLoadInput>? ParseMassLoadsByKey(JsonElement el, string key)
    {
        if (el.ValueKind != JsonValueKind.Object || !el.TryGetProperty(key, out var v) || v.ValueKind != JsonValueKind.Array)
            return null;
        var list = new List<MassSourceLoadInput>();
        foreach (var it in v.EnumerateArray())
            list.Add(new MassSourceLoadInput(it.GetProperty("load_pattern").GetString() ?? "", GetDouble(it, "multiplier") ?? 1.0));
        return list;
    }

    private static Dictionary<string, StoryDimOverride>? ParseStoryOverrides(JsonElement el)
    {
        if (el.ValueKind != JsonValueKind.Object || !el.TryGetProperty("story_dimensions", out var obj) || obj.ValueKind != JsonValueKind.Object)
            return null;
        var dict = new Dictionary<string, StoryDimOverride>(StringComparer.OrdinalIgnoreCase);
        foreach (var p in obj.EnumerateObject())
        {
            dict[p.Name] = new StoryDimOverride(
                GetDouble(p.Value, "bx") ?? 0,
                GetDouble(p.Value, "by") ?? 0,
                GetDouble(p.Value, "dx") ?? 0,
                GetDouble(p.Value, "dy") ?? 0);
        }
        return dict;
    }

    private static string? GetStr(JsonElement el, string prop) =>
        el.ValueKind == JsonValueKind.Object && el.TryGetProperty(prop, out var v) && v.ValueKind == JsonValueKind.String
            ? v.GetString() : null;

    private static string GetReqStr(JsonElement el, string prop) =>
        GetStr(el, prop) ?? throw new ArgumentException($"Thiếu tham số bắt buộc '{prop}'.");

    private static bool? GetBool(JsonElement el, string prop) =>
        el.ValueKind == JsonValueKind.Object && el.TryGetProperty(prop, out var v) && v.ValueKind is JsonValueKind.True or JsonValueKind.False
            ? v.GetBoolean() : null;

    private static int? GetInt(JsonElement el, string prop) =>
        el.ValueKind == JsonValueKind.Object && el.TryGetProperty(prop, out var v) && v.ValueKind == JsonValueKind.Number
            ? v.GetInt32() : null;

    private static double? GetDouble(JsonElement el, string prop) =>
        el.ValueKind == JsonValueKind.Object && el.TryGetProperty(prop, out var v) && v.ValueKind == JsonValueKind.Number
            ? v.GetDouble() : null;

    private static string[]? GetStrArray(JsonElement el, string prop)
    {
        if (el.ValueKind != JsonValueKind.Object || !el.TryGetProperty(prop, out var v) || v.ValueKind != JsonValueKind.Array)
            return null;
        return v.EnumerateArray().Select(x => x.GetString() ?? "").ToArray();
    }

    private static List<GridLineInput>? ParseGridLines(JsonElement el, string prop)
    {
        if (el.ValueKind != JsonValueKind.Object || !el.TryGetProperty(prop, out var v) || v.ValueKind != JsonValueKind.Array)
            return null;
        var list = new List<GridLineInput>();
        foreach (var item in v.EnumerateArray())
            list.Add(new GridLineInput(item.GetProperty("id").GetString() ?? "", item.GetProperty("coord").GetDouble()));
        return list;
    }

    private static List<StoryInput> ParseStories(JsonElement el)
    {
        var list = new List<StoryInput>();
        foreach (var item in el.GetProperty("stories").EnumerateArray())
        {
            list.Add(new StoryInput(
                item.GetProperty("name").GetString() ?? "Story",
                item.GetProperty("height").GetDouble(),
                item.TryGetProperty("is_master", out var m) && m.GetBoolean(),
                item.TryGetProperty("similar_to", out var s) ? s.GetString() : null));
        }
        return list;
    }

    private static List<FrameInput> ParseFrames(JsonElement el)
    {
        var list = new List<FrameInput>();
        foreach (var item in el.GetProperty("frames").EnumerateArray())
        {
            list.Add(new FrameInput(
                item.GetProperty("x1").GetDouble(), item.GetProperty("y1").GetDouble(), item.GetProperty("z1").GetDouble(),
                item.GetProperty("x2").GetDouble(), item.GetProperty("y2").GetDouble(), item.GetProperty("z2").GetDouble(),
                item.GetProperty("section").GetString() ?? "",
                item.TryGetProperty("label", out var l) ? l.GetString() : null));
        }
        return list;
    }

    private static List<AreaInput> ParseAreas(JsonElement el)
    {
        var list = new List<AreaInput>();
        foreach (var item in el.GetProperty("areas").EnumerateArray())
        {
            var pts = new List<double[]>();
            foreach (var p in item.GetProperty("points").EnumerateArray())
                pts.Add([p[0].GetDouble(), p[1].GetDouble(), p[2].GetDouble()]);
            list.Add(new AreaInput(pts, item.GetProperty("section").GetString() ?? "", item.TryGetProperty("label", out var l) ? l.GetString() : null));
        }
        return list;
    }

    private static List<string[]> ParseRows(JsonElement el)
    {
        var rows = new List<string[]>();
        foreach (var r in el.GetProperty("rows").EnumerateArray())
            rows.Add(r.EnumerateArray().Select(c => c.ToString()).ToArray());
        return rows;
    }

    private static bool[]? GetBoolArray(JsonElement el, string prop)
    {
        if (el.ValueKind != JsonValueKind.Object || !el.TryGetProperty(prop, out var v) || v.ValueKind != JsonValueKind.Array)
            return null;
        return v.EnumerateArray().Select(x => x.GetBoolean()).ToArray();
    }

    private static double[]? GetDoubleArray(JsonElement el, string prop)
    {
        if (el.ValueKind != JsonValueKind.Object || !el.TryGetProperty(prop, out var v) || v.ValueKind != JsonValueKind.Array)
            return null;
        return v.EnumerateArray().Select(x => x.GetDouble()).ToArray();
    }

    private static List<TendonInput>? ParseTendons(JsonElement el)
    {
        if (el.ValueKind != JsonValueKind.Object || !el.TryGetProperty("tendons", out var v) || v.ValueKind != JsonValueKind.Array)
            return null;
        var list = new List<TendonInput>();
        foreach (var it in v.EnumerateArray())
        {
            list.Add(new TendonInput(
                it.GetProperty("name").GetString() ?? "",
                it.GetProperty("x1").GetDouble(), it.GetProperty("y1").GetDouble(),
                it.GetProperty("x2").GetDouble(), it.GetProperty("y2").GetDouble(),
                GetDouble(it, "z_datum") ?? 0,
                GetDouble(it, "z_start") ?? 0.1,
                GetDouble(it, "z_mid") ?? 0.03,
                GetDouble(it, "z_end") ?? 0.1,
                GetStr(it, "tendon_prop") ?? "T_12.7",
                GetInt(it, "num_strands") ?? 4,
                GetDouble(it, "jacking_stress") ?? 1395000,
                GetDouble(it, "short_term_loss") ?? 100000,
                GetDouble(it, "long_term_loss") ?? 150000,
                GetStr(it, "profile") ?? "Parabola",
                GetStr(it, "layer") ?? "A",
                GetStr(it, "bonding") ?? "Bonded",
                GetStr(it, "transfer_lp") ?? "PT_Init",
                GetStr(it, "final_lp") ?? "PT_Final",
                GetStr(it, "jack_loc") ?? "Both",
                GetStr(it, "first_support") ?? "Cantilever"));
        }
        return list;
    }

    private static List<DesignStripInput>? ParseDesignStrips(JsonElement el)
    {
        if (el.ValueKind != JsonValueKind.Object || !el.TryGetProperty("strips", out var v) || v.ValueKind != JsonValueKind.Array)
            return null;
        var list = new List<DesignStripInput>();
        foreach (var it in v.EnumerateArray())
        {
            list.Add(new DesignStripInput(
                it.GetProperty("name").GetString() ?? "",
                it.GetProperty("x1").GetDouble(), it.GetProperty("y1").GetDouble(),
                it.GetProperty("x2").GetDouble(), it.GetProperty("y2").GetDouble(),
                GetDouble(it, "z") ?? 0,
                GetDouble(it, "w_start_left") ?? 1.5,
                GetDouble(it, "w_start_right") ?? 1.5,
                GetDouble(it, "w_end_left") ?? 1.5,
                GetDouble(it, "w_end_right") ?? 1.5,
                GetBool(it, "auto_widen") ?? false,
                GetStr(it, "layer") ?? "A"));
        }
        return list;
    }

    private static List<LoadCaseItemInput>? ParseLoadCaseItems(JsonElement el)
    {
        if (el.ValueKind != JsonValueKind.Object || !el.TryGetProperty("loads", out var v) || v.ValueKind != JsonValueKind.Array)
            return null;
        var list = new List<LoadCaseItemInput>();
        foreach (var it in v.EnumerateArray())
        {
            list.Add(new LoadCaseItemInput(
                GetStr(it, "load_type") ?? "Load",
                it.GetProperty("load_name").GetString() ?? "",
                GetDouble(it, "sf") ?? 1.0));
        }
        return list;
    }

    private static List<MassSourceLoadInput>? ParseMassLoads(JsonElement el)
    {
        if (el.ValueKind != JsonValueKind.Object || !el.TryGetProperty("mass_loads", out var v) || v.ValueKind != JsonValueKind.Array)
            return null;
        var list = new List<MassSourceLoadInput>();
        foreach (var it in v.EnumerateArray())
            list.Add(new MassSourceLoadInput(it.GetProperty("load_pattern").GetString() ?? "", GetDouble(it, "multiplier") ?? 1.0));
        return list;
    }

    private static void RunSafeSelfTest()
    {
        Console.WriteLine("[1] Connecting SAFE 23...");
        Console.WriteLine(JsonSerializer.Serialize(Client.Connect("safe", true, null)));
        Thread.Sleep(3000);

        Console.WriteLine("[2] Creating Grid 2x2 (6.6m x 6.2m)...");
        Client.CreateGridModel(true, "kN_m_C", 1, 3.6, 3.6, 3, 3, 6.6, 6.2, null, null);
        Console.WriteLine("StoryTables: " + JsonSerializer.Serialize(Client.ListTables("Story", null)));

        Console.WriteLine("[3] Defining Materials (B35, CB400-V, ASTM_A416_Gr270)...");
        Client.DefineMaterial(null, null, "B35", null, null, null, null, null, null);
        Client.DefineMaterial(null, null, "CB400-V", null, null, null, null, null, null);
        Client.DefineMaterial(null, null, "ASTM_A416_Gr270", null, null, null, null, null, null);
        Client.DefineTendon("T_12.7", "ASTM_A416_Gr270", 0.0000987, 1);

        Console.WriteLine("[4] Defining Sections & Drawing Slab + Columns + Opening...");
        Client.DefineAreaSection("S200", "slab", "B35", 0.20, "Slab", "ShellThin");
        Client.DefineFrameSection("C500x500", "rectangle", "B35", 0.50, 0.50, 0, 0, "column", 0.04, "CB400-V");

        double zSlab = 3.6;
        try
        {
            Client.AddAreas([new([ [0,0,3.6], [13.2,0,3.6], [13.2,12.4,3.6], [0,12.4,3.6] ], "S200", "SLAB1")]);
        }
        catch
        {
            zSlab = 0.0;
            Client.AddAreas([new([ [0,0,0], [13.2,0,0], [13.2,12.4,0], [0,12.4,0] ], "S200", "SLAB1")]);
        }
        Console.WriteLine($"Slab drawn at Z={zSlab}");
        Client.AddOpenings([new([ [5.0,5.0,zSlab], [6.0,5.0,zSlab], [6.0,6.0,zSlab], [5.0,6.0,zSlab] ], "None", "OPEN1")], null, true, null, null, null);

        var cols = new List<FrameInput>();
        double[] xs = [0, 6.6, 13.2], ys = [0, 6.2, 12.4];
        foreach (var x in xs) foreach (var y in ys) cols.Add(new(x, y, zSlab - 3.6, x, y, zSlab, "C500x500", null));
        Client.AddFrames(cols);
        Client.AssignRestraints(null, zSlab - 3.6, 0.01, "fixed", null);

        Console.WriteLine("[5] Assigning Springs, Tendons & Design Strips...");
        Client.AssignSprings("point_spring", "PILE_K", [5000, 5000, 50000, 0, 0, 0], null, 0);
        Client.AddTendons("add", [
            new("TD1", 0, 3.1, 13.2, 3.1, zSlab, 0.10, 0.03, 0.10, "T_12.7", 4),
            new("TD2", 6.6, 0, 6.6, 12.4, zSlab, 0.10, 0.03, 0.10, "T_12.7", 4, Layer: "B")
        ]);
        Client.DefineDesignStrips("add", [
            new("CSA1", 0, 6.2, 13.2, 6.2, zSlab, 1.5, 1.5, 1.5, 1.5, false, "A"),
            new("CSB1", 6.6, 0, 6.6, 12.4, zSlab, 1.5, 1.5, 1.5, 1.5, false, "B")
        ], null);

        Console.WriteLine("[6] Defining Load Patterns, Nonlinear Cracked Cases & Combos...");
        Client.DefineLoadPattern("SDL", "SuperDead", 0, true);
        Client.AssignAreaLoad([
            new("SLAB1", "SDL", 2.0, "Gravity"),
            new("SLAB1", "Live", 3.0, "Gravity")
        ]);
        Client.DefineLoadCase("Hyperstatic", "hyperstatic", null, "PT_Final", 12, 1, null, 0, 0, 0, 28, 28);
        Client.DefineLoadCase("NL_CRACKED", "nonlinear_cracked", [new("Load", "Dead", 1.0), new("Load", "SDL", 1.0), new("Load", "Live", 0.3)], null, 12, 1, null, 0, 0, 0, 28, 28);
        Client.DefineLoadCase("NL_LT_CRACKED", "nonlinear_longterm_cracked", [new("Load", "Dead", 1.0), new("Load", "SDL", 1.0), new("Load", "Live", 0.3)], null, 12, 1, null, 0, 2.0, 0.0003, 28, 28);
        Client.DefineLoadCombo(null, "PT_EC2_TCVN", "Dead", "SDL", "Live", null, null);
        Client.SetAnalysisOptions("auto_mesh", null, null, 1.0, null, null, null, null, null, null, null, null);

        string fdbPath = @"C:\Tools\csi-mcp\test_safe_v2.fdb";
        Console.WriteLine($"[7] Saving {fdbPath} & Running Analysis...");
        Client.FileAction("save", fdbPath);
        Client.RunAnalysis("run");

        Console.WriteLine("[8] Running Slab Design & Extracting Results...");
        Client.RunSlabDesign("run", null, null, null, 100, null);

        Console.WriteLine("Slab Summary: " + JsonSerializer.Serialize(Client.RunSlabDesign("summary", null, null, null, 5, null)));
        Console.WriteLine("Punching: " + JsonSerializer.Serialize(Client.RunSlabDesign("punching", null, null, null, 5, null)));
        Console.WriteLine("Joint Disp: " + JsonSerializer.Serialize(Client.GetResults("joint_displacements", null, 3, null)));
        Console.WriteLine("Strip Forces: " + JsonSerializer.Serialize(Client.GetResults("strip_forces", null, 3, null)));

        Console.WriteLine("Slab Stress Normal: " + JsonSerializer.Serialize(Client.RunSlabDesign("stress_normal", null, null, null, 3, null)));
        Console.WriteLine("Objects Check: " + JsonSerializer.Serialize(Client.GetObjects("list", "point", null, null, 0.0, 0.01, null, null)));

        string pngPath = @"C:\Tools\csi-mcp\test_safe_v2.png";
        Console.WriteLine("Capture: " + JsonSerializer.Serialize(Client.CaptureWindow(pngPath, "safe")));
        Client.CloseApp(false);
        Console.WriteLine("SELF_TEST_SAFE_OK");
    }

    private static void RunEtabsSelfTest()
    {
        Console.WriteLine("=== ETABS 23 SELF-TEST ===");
        Console.WriteLine("[1] Connecting ETABS 23...");
        Console.WriteLine(JsonSerializer.Serialize(Client.Connect("etabs", true, null)));
        Thread.Sleep(4000);

        Console.WriteLine("[2] Creating Grid 3 stories (2x2, 6.0m x 6.0m)...");
        Client.CreateGridModel(true, "kN_m_C", 3, 3.6, 4.2, 3, 3, 6.0, 6.0, null, null);

        Console.WriteLine("[3] Defining Materials & Sections (B30, CB400-V, CB240-T)...");
        Client.DefineMaterial(null, null, "B30", null, null, null, null, null, null);
        Client.DefineMaterial(null, null, "CB400-V", null, null, null, null, null, null);
        Client.DefineMaterial(null, null, "CB240-T", null, null, null, null, null, null);
        Client.DefineFrameSection("C500x500", "rectangle", "B30", 0.50, 0.50, 0, 0, "column", 0.04, "CB400-V");
        Client.DefineFrameSection("D300x600", "rectangle", "B30", 0.60, 0.30, 0, 0, "beam", 0.03, "CB400-V");
        Client.DefineAreaSection("S220", "slab", "B30", 0.22, "Slab", "ShellThin");
        Client.DefineAreaSection("W250", "wall", "B30", 0.25, "Slab", "ShellThin");

        Console.WriteLine("[4] Drawing Columns, Beams, Slabs & Shear Wall...");
        double[] zLevels = [0.0, 4.2, 7.8, 11.4];
        string[] stories = ["Story1", "Story2", "Story3"];
        var frames = new List<FrameInput>();
        var areas = new List<AreaInput>();
        double[] xs = [0, 6.0, 12.0], ys = [0, 6.0, 12.0];

        for (int s = 0; s < 3; s++)
        {
            double zb = zLevels[s], zt = zLevels[s + 1];
            foreach (var x in xs) foreach (var y in ys) frames.Add(new(x, y, zb, x, y, zt, "C500x500", null));
            for (int iy = 0; iy < 3; iy++)
                for (int ix = 0; ix < 2; ix++)
                    frames.Add(new(xs[ix], ys[iy], zt, xs[ix + 1], ys[iy], zt, "D300x600", null));
            for (int ix = 0; ix < 3; ix++)
                for (int iy = 0; iy < 2; iy++)
                    frames.Add(new(xs[ix], ys[iy], zt, xs[ix], ys[iy + 1], zt, "D300x600", null));

            areas.Add(new([[0, 0, zt], [12, 0, zt], [12, 12, zt], [0, 12, zt]], "S220", $"SLAB_{stories[s]}"));
            areas.Add(new([[6, 6, zb], [9, 6, zb], [9, 6, zt], [6, 6, zt]], "W250", $"WALL_{stories[s]}"));
        }
        Client.AddFrames(frames);
        Client.AddAreas(areas);
        Client.AssignRestraints(null, 0.0, 0.01, "fixed", null);

        Console.WriteLine("[5] Testing csi_get_objects, Groups, Diaphragms, Pier & Analysis Options...");
        var wallObjs = Client.GetObjects("list", "area", null, "W250", null, 0.01, null, null);
        Console.WriteLine("Walls found: " + JsonSerializer.Serialize(wallObjs));
        Client.GetObjects("create_group", null, null, null, null, 0.01, "CORE_WALLS", null);
        Client.GetObjects("assign_group", "area", null, null, null, 0.01, "CORE_WALLS", ["WALL_Story1", "WALL_Story2", "WALL_Story3"]);

        foreach (var st in stories)
            Client.AssignDiaphragm($"D_{st}", false, [$"SLAB_{st}"], null);

        Client.AssignPierSpandrel("pier", "P1", ["WALL_Story1", "WALL_Story2", "WALL_Story3"], null);
        Client.SetAnalysisOptions("auto_mesh", null, null, 1.5, null, null, null, null, null, null, null, null);
        Client.SetAnalysisOptions("p_delta", null, null, null, null, true, null, null, null, null, null, null);

        Console.WriteLine("[6] Defining Loads, Diaphragm Wind, Modal & TCVN_2737_2023 Combos...");
        Client.DefineLoadPattern("SDL", "SuperDead", 0, true);
        Client.DefineLoadPattern("WIND_X", "Wind", 0, true);
        Client.DefineLoadPattern("WIND_Y", "Wind", 0, true);
        foreach (var st in stories)
        {
            Client.AssignAreaLoad([
                new($"SLAB_{st}", "SDL", 2.0, "Gravity"),
                new($"SLAB_{st}", "Live", 3.0, "Gravity")
            ]);
        }
        Client.AssignDiaphragmLoad("WIND_X", [
            new("Story1", "D_Story1", 45.0, 0, 0, 6.0, 6.0),
            new("Story2", "D_Story2", 60.0, 0, 0, 6.0, 6.0),
            new("Story3", "D_Story3", 75.0, 0, 0, 6.0, 6.0)
        ]);
        Client.AssignDiaphragmLoad("WIND_Y", [
            new("Story1", "D_Story1", 0, 45.0, 0, 6.0, 6.0),
            new("Story2", "D_Story2", 0, 60.0, 0, 6.0, 6.0),
            new("Story3", "D_Story3", 0, 75.0, 0, 6.0, 6.0)
        ]);
        Client.SetAnalysisOptions("mass_source", null, null, null, [new("Dead", 1.0), new("SDL", 1.0), new("Live", 0.5)], null, null, null, null, null, null, null);
        Client.DefineLoadCase("MODAL", "modal_eigen", null, null, 9, 1, null, 0, 0, 0, 28, 28);
        Client.DefineLoadCombo(null, "TCVN_2737_2023", "Dead", "SDL", "Live", "WIND_X", "WIND_Y");

        try { Client.RunConcreteDesign("set_code", "TCVN 5574-2018"); }
        catch (Exception ex) { Console.WriteLine("SetCode TCVN 5574-2018 note: " + ex.Message); }

        string edbPath = @"C:\Tools\csi-mcp\test_etabs_v2.edb";
        Console.WriteLine($"[7] Saving {edbPath} & Running Analysis + Concrete Design...");
        Client.FileAction("save", edbPath);
        Client.RunAnalysis("run");
        Client.RunConcreteDesign("run", null);

        Console.WriteLine("[8] Extracting All Thesis Results, Exporting .f2k & Capturing Window...");
        Console.WriteLine("Base Reactions: " + JsonSerializer.Serialize(Client.GetResults("base_reactions", null, 3, null)));
        Console.WriteLine("Modal Mass: " + JsonSerializer.Serialize(Client.GetResults("modal_mass_ratios", null, 4, null)));
        Console.WriteLine("Centers Mass/Rigidity: " + JsonSerializer.Serialize(Client.GetResults("centers_mass_rigidity", null, 3, null)));
        Console.WriteLine("Story Drifts: " + JsonSerializer.Serialize(Client.GetResults("story_drifts", null, 3, null)));
        Console.WriteLine("Story Forces: " + JsonSerializer.Serialize(Client.GetResults("story_forces", null, 3, null)));
        Console.WriteLine("Pier Forces: " + JsonSerializer.Serialize(Client.GetResults("pier_forces", null, 3, null)));
        Console.WriteLine("Column Design: " + JsonSerializer.Serialize(Client.GetResults("column_design", null, 3, null)));
        Console.WriteLine("Beam Design: " + JsonSerializer.Serialize(Client.GetResults("beam_design", null, 3, null)));

        Client.ExportModel(@"C:\Tools\csi-mcp\test_etabs_v2.f2k", "f2k");
        Client.CaptureWindow(@"C:\Tools\csi-mcp\test_etabs_v2.png", "etabs");
        Client.CloseApp(false);
        Console.WriteLine("SELF_TEST_ETABS_OK");
    }

    private static List<DiaphragmLoadInput> ParseDiaphragmLoads(JsonElement el)
    {
        var list = new List<DiaphragmLoadInput>();
        foreach (var it in el.GetProperty("loads").EnumerateArray())
        {
            list.Add(new DiaphragmLoadInput(
                it.GetProperty("story").GetString() ?? "",
                it.GetProperty("diaphragm").GetString() ?? "",
                GetDouble(it, "fx") ?? 0,
                GetDouble(it, "fy") ?? 0,
                GetDouble(it, "mz") ?? 0,
                GetDouble(it, "x") ?? 0,
                GetDouble(it, "y") ?? 0));
        }
        return list;
    }

    private static List<AreaLoadInput> ParseAreaLoads(JsonElement el)
    {
        var list = new List<AreaLoadInput>();
        foreach (var it in el.GetProperty("loads").EnumerateArray())
        {
            list.Add(new AreaLoadInput(
                it.GetProperty("name").GetString() ?? "",
                it.GetProperty("load_pattern").GetString() ?? "",
                it.GetProperty("value").GetDouble(),
                GetStr(it, "direction") ?? "Gravity",
                GetBool(it, "replace") ?? true));
        }
        return list;
    }

    private static List<FrameLoadInput> ParseFrameLoads(JsonElement el)
    {
        var list = new List<FrameLoadInput>();
        foreach (var it in el.GetProperty("loads").EnumerateArray())
        {
            double v1 = GetDouble(it, "value") ?? GetDouble(it, "val1") ?? 0.0;
            double v2 = GetDouble(it, "val2") ?? v1;
            list.Add(new FrameLoadInput(
                it.GetProperty("name").GetString() ?? "",
                it.GetProperty("load_pattern").GetString() ?? "",
                v1,
                v2,
                GetStr(it, "direction") ?? "Gravity",
                GetStr(it, "load_type") ?? "Force",
                GetDouble(it, "dist1") ?? 0.0,
                GetDouble(it, "dist2") ?? 1.0,
                GetBool(it, "rel_dist") ?? true,
                GetBool(it, "replace") ?? true));
        }
        return list;
    }

    private static List<PointLoadInput> ParsePointLoads(JsonElement el)
    {
        var list = new List<PointLoadInput>();
        foreach (var it in el.GetProperty("loads").EnumerateArray())
        {
            list.Add(new PointLoadInput(
                it.GetProperty("name").GetString() ?? "",
                it.GetProperty("load_pattern").GetString() ?? "",
                GetDouble(it, "fx") ?? 0.0,
                GetDouble(it, "fy") ?? 0.0,
                GetDouble(it, "fz") ?? 0.0,
                GetDouble(it, "mx") ?? 0.0,
                GetDouble(it, "my") ?? 0.0,
                GetDouble(it, "mz") ?? 0.0,
                GetBool(it, "replace") ?? true));
        }
        return list;
    }

    private static List<ComboInput>? ParseCombos(JsonElement el)
    {
        if (el.ValueKind != JsonValueKind.Object || !el.TryGetProperty("combos", out var arr) || arr.ValueKind != JsonValueKind.Array)
            return null;
        var list = new List<ComboInput>();
        foreach (var c in arr.EnumerateArray())
        {
            var items = new List<ComboItemInput>();
            foreach (var it in c.GetProperty("items").EnumerateArray())
            {
                items.Add(new ComboItemInput(
                    it.GetProperty("name").GetString() ?? "",
                    it.GetProperty("sf").GetDouble(),
                    GetStr(it, "item_type") ?? "LoadCase"));
            }
            list.Add(new ComboInput(c.GetProperty("name").GetString() ?? "", GetStr(c, "type") ?? "LinearAdd", items));
        }
        return list;
    }

    private static object[] BuildTools() =>
    [
        Tool("csi_connect", "Kết nối tới ETABS 23 hoặc SAFE 23 đang mở, hoặc khởi tạo phiên mới và mở file.",
            Props(
                ("app", "string", "etabs hoặc safe"),
                ("start_new", "boolean", "true để khởi chạy cửa sổ mới, false để gắn vào cửa sổ đang mở"),
                ("file_path", "string", "Đường dẫn file .edb/.fdb cần mở (tùy chọn)")
            ), ["app"]),

        Tool("csi_model_info", "Lấy thông tin mô hình hiện tại: đơn vị, khóa, tầng, tải trọng, vật liệu, tiết diện thanh/tấm.", Props(), []),

        Tool("csi_set_units", "Đổi đơn vị làm việc hiện hành (vd: kN_m_C, kN_mm_C, Ton_m_C, N_mm_C).",
            Props(("units", "string", "Tên enum đơn vị CSI OAPI")), ["units"]),

        Tool("csi_create_grid_model", "Tạo mô hình lưới trục mới (lưới đều hoặc lưới tọa độ bất kỳ x_lines/y_lines).",
            Props(
                ("new_model", "boolean", "true để tạo model mới (mặc định true)"),
                ("units", "string", "Đơn vị khởi tạo (mặc định kN_m_C)"),
                ("num_stories", "integer", "Số tầng (chế độ lưới đều)"),
                ("typical_story_height", "number", "Chiều cao tầng điển hình"),
                ("bottom_story_height", "number", "Chiều cao tầng trệt"),
                ("num_lines_x", "integer", "Số trục X (lưới đều)"),
                ("num_lines_y", "integer", "Số trục Y (lưới đều)"),
                ("spacing_x", "number", "Bước cột X (lưới đều)"),
                ("spacing_y", "number", "Bước cột Y (lưới đều)"),
                ("x_lines", "array", "Danh sách trục X tùy biến [{id, coord}]"),
                ("y_lines", "array", "Danh sách trục Y tùy biến [{id, coord}]")
            ), []),

        Tool("csi_define_stories", "Định nghĩa danh sách tầng từ dưới lên trên (tên, chiều cao, tầng điển hình).",
            Props(
                ("base_elevation", "number", "Cao độ chân cột/móng (mặc định 0)"),
                ("stories", "array", "Mảng [{name, height, is_master, similar_to}]")
            ), ["stories"]),

        Tool("csi_define_material", "Định nghĩa vật liệu theo preset TCVN (B20..B40, CB300-V/400-V/500-V, SS400) hoặc thông số tùy chỉnh.",
            Props(
                ("preset", "string", "Preset TCVN: B20, B25, B30, B35, B40, CB300-V, CB400-V, CB500-V, SS400"),
                ("name", "string", "Tên vật liệu"),
                ("mat_type", "string", "Concrete, Rebar, Steel, Masonry..."),
                ("e_mod", "number", "Mô đun đàn hồi E"),
                ("poisson", "number", "Hệ số Poisson"),
                ("gamma", "number", "Trọng lượng riêng"),
                ("fc", "number", "Cường độ chịu nén bê tông"),
                ("fy", "number", "Giới hạn chảy"),
                ("fu", "number", "Giới hạn bền")
            ), []),

        Tool("csi_define_frame_section", "Tạo tiết diện cấu kiện thanh (dầm, cột, vách thép) hình chữ nhật, tròn hoặc chữ I.",
            Props(
                ("name", "string", "Tên tiết diện (vd: D300x600, C400x400)"),
                ("shape", "string", "rectangle, circle, hoặc i_section"),
                ("material", "string", "Tên vật liệu đã định nghĩa"),
                ("t3", "number", "Chiều cao tiết diện h (hoặc đường kính)"),
                ("t2", "number", "Bề rộng tiết diện b"),
                ("tf", "number", "Chiều dày bản cánh (chữ I)"),
                ("tw", "number", "Chiều dày bản bụng (chữ I)"),
                ("rebar_type", "string", "Tùy chọn: beam hoặc column"),
                ("cover", "number", "Lớp bê tông bảo vệ (mặc định 0.03)"),
                ("rebar_mat", "string", "Vật liệu cốt thép (mặc định CB400-V)")
            ), ["name", "material"]),

        Tool("csi_define_area_section", "Tạo tiết diện tấm (sàn, vách, đài móng, bản móng).",
            Props(
                ("name", "string", "Tên tiết diện (vd: S120, V250, Dai1200)"),
                ("kind", "string", "slab hoặc wall"),
                ("material", "string", "Tên vật liệu"),
                ("thickness", "number", "Chiều dày tấm"),
                ("slab_type", "string", "Slab, Drop, Mat, Footing, Waffle, Ribbed"),
                ("shell_type", "string", "ShellThin, ShellThick, Membrane")
            ), ["name", "material"]),

        Tool("csi_add_frames", "Vẽ hàng loạt cấu kiện thanh (dầm/cột) theo tọa độ 3D.",
            Props(("frames", "array", "Mảng [{x1,y1,z1,x2,y2,z2,section,label}]")), ["frames"]),

        Tool("csi_add_areas", "Vẽ hàng loạt cấu kiện tấm (sàn/vách/móng) theo danh sách điểm 3D.",
            Props(("areas", "array", "Mảng [{points:[[x,y,z],...], section, label}]")), ["areas"]),

        Tool("csi_define_load_pattern", "Định nghĩa/cập nhật/xóa loại tải trọng (hỗ trợ cả khóa 'type' lẫn alias 'pattern_type', tự đổi TYPE khi đã tồn tại).",
            Props(
                ("name", "string", "Tên tải trọng"),
                ("type", "string", "Dead, SuperDead, Live, Wind, Quake, Other... (chấp nhận cả 'Super Dead')"),
                ("pattern_type", "string", "Alias tương thích cho 'type'"),
                ("self_weight", "number", "Hệ số tự trọng (0 hoặc 1)"),
                ("add_case", "boolean", "Tự động tạo Load Case tương ứng"),
                ("action", "string", "add (mặc định) hoặc delete")
            ), ["name"]),

        Tool("csi_run_analysis", "Chạy giải nội lực (run), mở khóa mô hình (unlock), hoặc kiểm tra trạng thái (status).",
            Props(("action", "string", "run, unlock, hoặc status")), ["action"]),

        Tool("csi_get_table", "Đọc bảng dữ liệu/kết quả từ DatabaseTables, hỗ trợ lọc output_cases để tăng tốc 10–50x và xuất CSV.",
            Props(
                ("table_key", "string", "Tên bảng CSI (vd: Story Drifts, Joint Reactions, Frame Assignments - Summary)"),
                ("group", "string", "Tên nhóm lọc (mặc định All)"),
                ("fields", "array", "Danh sách cột cần lấy (tùy chọn)"),
                ("limit", "integer", "Số dòng tối đa trả về JSON (mặc định 100)"),
                ("export_csv_path", "string", "Đường dẫn xuất toàn bộ bảng ra CSV (tùy chọn)"),
                ("output_cases", "array", "Danh sách Load Case/Combo cần chọn để xuất nhanh (tùy chọn)")
            ), ["table_key"]),

        Tool("csi_set_table", "Ghi chỉnh sửa hàng loạt vào DatabaseTables (hỗ trợ mode=replace/merge; mặc định chặn 'Load Combination Definitions' để tránh popup treo ETABS 23).",
            Props(
                ("table_key", "string", "Tên bảng CSI cần sửa"),
                ("fields", "array", "Danh sách tên cột"),
                ("rows", "array", "Mảng các dòng giá trị dạng chuỗi"),
                ("mode", "string", "replace (mặc định) hoặc merge"),
                ("merge_key", "string", "Tên cột khóa khi mode=merge (mặc định cột đầu tiên)"),
                ("allow_unsafe", "boolean", "true để cho phép ghi bảng nhạy cảm (mặc định false)")
            ), ["table_key", "fields", "rows"]),

        Tool("csi_file_action", "Mở, nhập (.e2k/.$et/.f2k/.$sf), tạo mới trắng hoặc lưu file mô hình .edb / .fdb.",
            Props(
                ("action", "string", "open | import | save | new_blank"),
                ("path", "string", "Đường dẫn file")
            ), ["action", "path"]),

        Tool("csi_assign_restraints", "Gán liên kết gối tựa (fixed, pinned, roller, free hoặc 6 DOF) theo tên nút hoặc cao độ Z.",
            Props(
                ("points", "array", "Danh sách UniqueName các nút (tùy chọn nếu truyền z_elevation)"),
                ("z_elevation", "number", "Cao độ Z để lọc toàn bộ nút chân cột (vd: 0.0)"),
                ("tol", "number", "Sai số cao độ (mặc định 0.001)"),
                ("preset", "string", "fixed, pinned, roller, hoặc free (mặc định fixed)"),
                ("dof", "array", "Mảng 6 bool [UX,UY,UZ,RX,RY,RZ] (tùy chọn)")
            ), []),

        Tool("csi_assign_area_load", "Gán tải trọng phân bố đều lên tấm/sàn qua AreaObj.SetLoadUniform.",
            Props(("loads", "array", "Mảng [{name, load_pattern, value, direction, replace}] (direction: Gravity, Z, X, Y...)")), ["loads"]),

        Tool("csi_assign_frame_load", "Gán tải trọng phân bố trên dầm/cột qua FrameObj.SetLoadDistributed (hỗ trợ Gravity, X, Y, Z, Local1..3).",
            Props(("loads", "array", "Mảng [{name, load_pattern, value, val2, direction, load_type, dist1, dist2, rel_dist, replace}]")), ["loads"]),

        Tool("csi_assign_point_load", "Gán lực/mô-men tập trung tại nút qua PointObj.SetLoadForce.",
            Props(("loads", "array", "Mảng [{name, load_pattern, fx, fy, fz, mx, my, mz, replace}]")), ["loads"]),

        Tool("csi_assign_diaphragm", "Tạo và gán Diaphragm (cứng hoặc bán cứng) cho các ô sàn theo danh sách hoặc theo tên tầng.",
            Props(
                ("name", "string", "Tên diaphragm (vd: D1, D2)"),
                ("semi_rigid", "boolean", "true = bán cứng, false = cứng tuyệt đối (mặc định false)"),
                ("areas", "array", "Danh sách UniqueName các ô sàn (tùy chọn nếu truyền story)"),
                ("story", "string", "Tên tầng cần gán diaphragm (vd: Story1)")
            ), ["name"]),

        Tool("csi_define_load_combo", "Khai báo hàng loạt tổ hợp tải trọng qua RespCombo (hỗ trợ preset TCVN_2737_2023, PT_EC2_TCVN, TEMPLATE_C2_TCVN_2023).",
            Props(
                ("preset", "string", "TCVN_2737_2023 | PT_EC2_TCVN | TEMPLATE_C2_TCVN_2023 (tùy chọn)"),
                ("combos", "array", "Mảng [{name, type, items:[{name, sf, item_type}]}]"),
                ("dead", "string", "Tên tải Dead (mặc định Dead)"),
                ("sdl", "string", "Tên tải SDL (mặc định SDL)"),
                ("live", "string", "Tên tải Live (mặc định Live)"),
                ("wind_x", "string", "Tên tải gió X (mặc định WIND_X)"),
                ("wind_y", "string", "Tên tải gió Y (mặc định WIND_Y)")
            ), []),

        Tool("csi_run_concrete_design", "Chọn tiêu chuẩn, gán tổ hợp thiết kế, chạy thiết kế cốt thép BTCT và kiểm tra trạng thái (ETABS).",
            Props(
                ("action", "string", "run, status, set_code, hoặc set_combos (mặc định run)"),
                ("code", "string", "Tên tiêu chuẩn thiết kế bê tông (vd: SP 63-13330-2012, Eurocode 2-2004)"),
                ("strength_combos", "array", "Danh sách tổ hợp thiết kế khi action='set_combos' hoặc 'run'")
            ), []),

        Tool("csi_define_tendon", "Khai báo tiết diện cáp dự ứng lực (tự tạo vật liệu ASTM_A416_Gr270 nếu chưa có).",
            Props(
                ("name", "string", "Tên tiết diện cáp (vd: T_12.7)"),
                ("material", "string", "Vật liệu cáp (mặc định ASTM_A416_Gr270)"),
                ("area", "number", "Diện tích 1 tao cáp theo đơn vị hiện hành (mặc định 0.0000987 m2)"),
                ("modeling_option", "integer", "1=Loads (mặc định), 2=Elements")
            ), ["name"]),

        Tool("csi_add_tendons", "Thêm hoặc liệt kê cáp dự ứng lực (quỹ đạo parabolic/harped, lực căng, tổn hao) trong SAFE.",
            Props(
                ("action", "string", "add hoặc list"),
                ("tendons", "array", "Mảng [{name, x1, y1, x2, y2, z_datum, z_start, z_mid, z_end, tendon_prop, num_strands, jacking_stress, short_term_loss, long_term_loss, profile, layer, bonding}]")
            ), ["action"]),

        Tool("csi_define_design_strips", "Tạo, liệt kê hoặc xóa dải thiết kế sàn (Design Strips Layer A/B) trong SAFE.",
            Props(
                ("action", "string", "add, list, hoặc delete"),
                ("strips", "array", "Mảng [{name, x1, y1, x2, y2, z, w_start_left, w_start_right, w_end_left, w_end_right, auto_widen, layer}]"),
                ("delete_names", "array", "Danh sách tên strip cần xóa khi action='delete'")
            ), ["action"]),

        Tool("csi_assign_springs", "Khai báo và gán lò xo nền (area_spring), lò xo cọc (point_spring), hoặc dầm đàn hồi (line_spring).",
            Props(
                ("spring_type", "string", "area_spring, point_spring, hoặc line_spring"),
                ("prop_name", "string", "Tên property lò xo"),
                ("stiffness", "array", "Mảng độ cứng [U1, U2, U3] hoặc [UX, UY, UZ, RX, RY, RZ]"),
                ("targets", "array", "Danh sách UniqueName điểm/tấm/thanh cần gán"),
                ("nonlinear_option", "integer", "0=Linear, 1=CompressionOnly, 2=TensionOnly")
            ), ["spring_type", "prop_name", "stiffness"]),

        Tool("csi_add_openings", "Tạo lỗ mở sàn (Opening) hoặc khai báo Drop Panel cho sàn phẳng.",
            Props(
                ("areas", "array", "Mảng [{points:[[x,y,z]...], section, label}] để tạo lỗ mở mới"),
                ("existing_areas", "array", "Danh sách UniqueName ô sàn có sẵn để bật/tắt Opening"),
                ("is_opening", "boolean", "true=Opening (mặc định)"),
                ("drop_panel_name", "string", "Tên Drop Panel mới (tùy chọn)"),
                ("material", "string", "Vật liệu Drop Panel"),
                ("drop_thickness", "number", "Chiều dày Drop Panel")
            ), []),

        Tool("csi_define_load_case", "Khai báo Load Case tổng quát: static_linear, modal_eigen, hyperstatic, nonlinear_static, nonlinear_cracked, nonlinear_longterm_cracked.",
            Props(
                ("name", "string", "Tên Load Case"),
                ("case_type", "string", "static_linear | modal_eigen | hyperstatic | nonlinear_static | nonlinear_cracked | nonlinear_longterm_cracked"),
                ("loads", "array", "Mảng [{load_type, load_name, sf}] (load_type: Load, Accel...)"),
                ("base_case", "string", "Tên Load Case gốc cho hyperstatic (mặc định PT_Final)"),
                ("max_modes", "integer", "Số mode tối đa cho modal_eigen (mặc định 12)"),
                ("min_modes", "integer", "Số mode tối thiểu (mặc định 1)"),
                ("initial_case", "string", "Load Case khởi đầu cho nonlinear"),
                ("geo_nonlin", "integer", "0=None, 1=P-Delta, 2=P-Delta+LargeDisp"),
                ("creep_coeff", "number", "Hệ số từ biến phi (mặc định 2.0 cho longterm_cracked)"),
                ("shrinkage_strain", "number", "Biến dạng co ngót (mặc định 0.0003)"),
                ("age_at_load", "number", "Tuổi bê tông khi đặt tải (ngày, mặc định 28)"),
                ("crack_age", "number", "Tuổi nứt (ngày, mặc định 28)")
            ), ["name", "case_type"]),

        Tool("csi_set_analysis_options", "Cấu hình tùy chọn phân tích: frame_modifiers, area_modifiers, frame_end_offset, frame_releases, auto_mesh, mass_source, p_delta.",
            Props(
                ("action", "string", "frame_modifiers | area_modifiers | frame_end_offset | frame_releases | auto_mesh | mass_source | p_delta"),
                ("targets", "array", "Danh sách UniqueName khung/tấm"),
                ("modifiers", "array", "Mảng hệ số độ cứng (8 số cho frame, 10 số cho area)"),
                ("max_mesh_size", "number", "Kích thước lưới chia tối đa cho auto_mesh (m)"),
                ("mass_loads", "array", "Mảng [{load_pattern, multiplier}] cho mass_source"),
                ("mass_source_name", "string", "Tên Mass Source (mặc định MsSrc1, vd MsSrcWind)"),
                ("p_delta_include", "boolean", "Bật/tắt P-Delta"),
                ("p_delta_loads", "array", "Mảng [{load_pattern, multiplier}] cho P-Delta (tự dùng SW nếu Dead=0)"),
                ("auto_offset", "boolean", "Tự động End Length Offset"),
                ("offset_len1", "number", "Chiều dài offset đầu I"),
                ("offset_len2", "number", "Chiều dài offset đầu J"),
                ("rigid_zone", "number", "Hệ số vùng cứng (0..1, mặc định 0.5)"),
                ("release_i", "array", "Mảng 6 bool giải phóng liên kết đầu I"),
                ("release_j", "array", "Mảng 6 bool giải phóng liên kết đầu J")
            ), ["action"]),

        Tool("csi_assign_pier_spandrel", "Tạo và gán nhãn Pier (vách lõi) hoặc Spandrel (lanh tô) cho ETABS.",
            Props(
                ("label_type", "string", "pier hoặc spandrel"),
                ("label_name", "string", "Tên nhãn (vd: P1, S1)"),
                ("areas", "array", "Danh sách UniqueName tấm vách"),
                ("frames", "array", "Danh sách UniqueName phần tử thanh")
            ), ["label_type", "label_name"]),

        Tool("csi_run_slab_design", "Thiết kế sàn & kiểm tra chọc thủng SAFE/ETABS (set_code, set_combos, run, summary, detail, punching, stress_transfer, stress_normal, stress_longterm).",
            Props(
                ("action", "string", "set_code | set_combos | run | summary | detail | punching | stress_transfer | stress_normal | stress_longterm"),
                ("code", "string", "Tên code thiết kế (vd: Eurocode 2-2004, ACI 318-19)"),
                ("strength_combos", "array", "Danh sách tổ hợp Strength"),
                ("service_combos", "array", "Danh sách tổ hợp Service"),
                ("limit", "integer", "Số dòng trả về tối đa (mặc định 100)"),
                ("export_csv_path", "string", "Đường dẫn xuất CSV (tùy chọn)")
            ), ["action"]),

        Tool("csi_run_wall_design", "Thiết kế vách lõi ETABS (set_combos, pier_summary, spandrel_summary).",
            Props(
                ("action", "string", "set_combos | pier_summary | spandrel_summary"),
                ("strength_combos", "array", "Danh sách tổ hợp thiết kế vách"),
                ("limit", "integer", "Số dòng trả về tối đa")
            ), ["action"]),

        Tool("csi_list_tables", "Liệt kê tất cả bảng DatabaseTables khả dụng (có lọc keyword) hoặc xem tên cột của 1 bảng.",
            Props(
                ("keyword", "string", "Từ khóa lọc tên bảng (tùy chọn)"),
                ("table_key", "string", "Tên chính xác 1 bảng để liệt kê toàn bộ tên cột (tùy chọn)")
            ), []),

        Tool("csi_get_results", "Trích xuất nhanh kết quả phục vụ thuyết minh (frame_forces tự gộp Beams+Columns+Braces; shell_forces; lọc output_cases; xuất CSV).",
            Props(
                ("result_type", "string", "base_reactions | joint_reactions | joint_displacements | frame_forces | shell_forces | pier_forces | story_drifts | story_forces | modal_periods | modal_mass_ratios | centers_mass_rigidity | strip_forces | strip_forces_summary | punching_shear | slab_design | slab_stress_transfer | slab_stress_normal | slab_stress_longterm | tendon_elongation | column_design | beam_design | wall_pier_design | beam_connectivity | column_connectivity | point_connectivity | frame_summary"),
                ("fields", "array", "Danh sách cột cần lấy (tùy chọn)"),
                ("limit", "integer", "Số dòng tối đa (mặc định 100)"),
                ("export_csv_path", "string", "Đường dẫn xuất CSV (tùy chọn)"),
                ("output_cases", "array", "Danh sách Load Case/Combo cần lọc để tăng tốc (tùy chọn)")
            ), ["result_type"]),

        Tool("csi_export_model", "Xuất mô hình sang .f2k (ETABS -> SAFE), .e2k, Excel, hoặc XML.",
            Props(
                ("file_path", "string", "Đường dẫn file xuất"),
                ("path", "string", "Alias tương thích cho file_path"),
                ("format", "string", "f2k | e2k | xlsx | xml | txt (tùy chọn)")
            ), []),

        Tool("csi_capture_window", "Chụp ảnh cửa sổ SAFE hoặc ETABS bằng PrintWindow (không chụp nhầm IDE), hỗ trợ cắt client_only bỏ thanh tiêu đề.",
            Props(
                ("output_path", "string", "Đường dẫn file ảnh .png"),
                ("app", "string", "safe hoặc etabs (tùy chọn, mặc định theo kết nối hiện tại)"),
                ("client_only", "boolean", "true để cắt bỏ thanh tiêu đề & viền cửa sổ"),
                ("crop_top", "integer", "Số pixel cắt thêm từ trên xuống"),
                ("crop_bottom", "integer", "Số pixel cắt thêm từ dưới lên")
            ), ["output_path"]),

        Tool("csi_get_objects", "Lọc/liệt kê point, frame, area theo tầng/tiết diện/cao độ Z (limit=0 lấy 100% không cắt cụt, include_coords=true kèm tọa độ) và quản lý Group.",
            Props(
                ("action", "string", "list | list_groups | create_group | assign_group (mặc định list)"),
                ("object_type", "string", "point | frame | area"),
                ("story", "string", "Tên tầng cần lọc (tùy chọn)"),
                ("section", "string", "Tên tiết diện cần lọc (tùy chọn)"),
                ("z_elevation", "number", "Cao độ Z để lọc point (tùy chọn)"),
                ("tol", "number", "Sai số cao độ Z (mặc định 0.01)"),
                ("group_name", "string", "Tên Group khi create_group / assign_group"),
                ("objects", "array", "Danh sách UniqueName đối tượng cần gán vào Group"),
                ("limit", "integer", "Giới hạn số dòng trả về (mặc định 200; đặt 0 để lấy toàn bộ)"),
                ("include_coords", "boolean", "true để trả kèm tọa độ 3D và tên tầng (mặc định false)")
            ), []),

        Tool("csi_assign_diaphragm_load", "Gán tải trọng gió FX, FY, MZ vào tâm Diaphragm từng tầng chuẩn TCVN 2737:2023 (tự giữ lại các phương gió đã gán, không ghi đè).",
            Props(
                ("load_pattern", "string", "Tên Load Pattern gió (vd: WXk, WYk, WIND_X, WIND_Y)"),
                ("loads", "array", "Mảng [{story, diaphragm, fx, fy, mz, x, y}]"),
                ("clear_existing", "boolean", "true để xóa sạch các phương gió cũ trước khi ghi (mặc định false)"),
                ("ecc_ratio", "number", "Độ lệch tâm ngẫu nhiên tùy chọn (vd: 0.15 hoặc 0.0)")
            ), ["load_pattern", "loads"]),

        Tool("csi_assign_modifiers", "Gán hệ số giảm độ cứng (presets TCVN_BEAM, TCVN_COLUMN, TCVN_WALL_UNCRACKED, TCVN_WALL_CRACKED, TCVN_SLAB, RESET), giải phóng liên kết (releases), vùng cứng (rigid_zone) và điểm chèn (cardinal_point) theo danh sách hoặc lọc theo section/story.",
            Props(
                ("object_type", "string", "frame hoặc area (mặc định frame)"),
                ("preset", "string", "TCVN_BEAM | TCVN_COLUMN | TCVN_WALL_UNCRACKED | TCVN_WALL_CRACKED | TCVN_SLAB | RESET"),
                ("targets", "array", "Danh sách UniqueName (tùy chọn nếu lọc bằng section/story)"),
                ("section", "string", "Tên tiết diện cần lọc"),
                ("story", "string", "Tên tầng cần lọc"),
                ("modifiers", "array", "Mảng hệ số tùy chỉnh (8 số frame / 10 số area)"),
                ("release_i", "array", "Mảng 6 bool giải phóng đầu I"),
                ("release_j", "array", "Mảng 6 bool giải phóng đầu J"),
                ("auto_offset", "boolean", "Tự động End Length Offset"),
                ("offset_len1", "number", "Chiều dài offset đầu I"),
                ("offset_len2", "number", "Chiều dài offset đầu J"),
                ("rigid_zone", "number", "Hệ số vùng cứng (0..1)"),
                ("cardinal_point", "integer", "Điểm chèn mặt cắt frame (1..11, vd 8=Top Center, 10=Centroid)"),
                ("mirror2", "boolean", "Lật trục cục bộ 2"),
                ("stiff_transform", "boolean", "Chuyển ma trận độ cứng theo điểm chèn")
            ), []),

        Tool("csi_modify_objects", "Xóa hàng loạt đối tượng/tải/tổ hợp (delete), đổi tiết diện (set_section), hoặc xóa tải phân bố (clear_loads).",
            Props(
                ("action", "string", "delete | set_section | clear_loads"),
                ("object_type", "string", "frame | area | point | load_pattern | load_case | load_combo | group"),
                ("targets", "array", "Danh sách tên đối tượng cần tác động"),
                ("old_section", "string", "Lọc theo tiết diện cũ"),
                ("new_section", "string", "Tiết diện mới khi set_section"),
                ("story", "string", "Lọc theo tầng"),
                ("load_pattern", "string", "Tên Load Pattern khi clear_loads")
            ), ["action"]),

        Tool("csi_apply_tcvn_wind", "Tính và gán tự động tải trọng gió chuẩn TCVN 2737:2023 (ze bậc thang, k(ze) Bảng 8, Gf kết cấu mềm, Bảng F.4 vs Hình F.22/F.27, ma sát c_fr, xoắn ±0.15B, xoáy Kármán), hỗ trợ 2 chế độ diaphragm / perimeter_beams, tự đồng bộ 2 vòng Modal→Gf và tùy chọn tạo trọn bộ TEMPLATE_C2_TCVN_2023.",
            Props(
                ("wind_zone", "string", "Vùng gió QCVN 02:2022: I | II | III | IV | V"),
                ("terrain", "string", "Dạng địa hình: A | B | C"),
                ("beta", "number", "Độ cản kết cấu (mặc định 0.02 BTCT)"),
                ("mode", "string", "perimeter_beams (dầm biên + MZ) hoặc diaphragm (User Loads)"),
                ("auto_sync_modal", "boolean", "Tự chạy Modal và đồng bộ 2 vòng Gf (mặc định true)"),
                ("setup_template_c2", "boolean", "Tự tạo 14 Load Patterns, Mass Source MsSrcWind, 21 Cases, 33 ULS + 6 SLS + ULS ENV"),
                ("include_friction", "boolean", "Xét ma sát tiếp tuyến c_fr khi A_par/A_perp > 4 (mặc định true)"),
                ("include_torsion", "boolean", "Xét mô-men xoắn lệch tâm e=±0.15B (mặc định true)"),
                ("c_fr", "number", "Hệ số ma sát (mặc định 0.02)"),
                ("t1x_est", "number", "Chu kỳ ước lượng phương X (s)"),
                ("t1y_est", "number", "Chu kỳ ước lượng phương Y (s)"),
                ("h_main", "number", "Chiều cao nhà chính (m, tùy chọn bỏ qua Tum)"),
                ("story_dimensions", "object", "Ghi đè kích thước đón gió từng tầng {StoryName:{bx,by,dx,dy}}")
            ), ["wind_zone", "terrain"]),

        Tool("csi_audit_model", "Kiểm toán toàn diện mô hình ETABS/SAFE (chỉ đọc): lưới trục, đúng TYPE của Load Patterns, trùng tự trọng Dead/SW, số lượng đối tượng, phản lực đáy, tổng khối lượng Modal ≥90% và drift.", Props(), []),

        Tool("csi_batch", "Thực thi tuần tự một lô nhiều lệnh csi_* in-process để giảm round-trip JSON-RPC.",
            Props(
                ("commands", "array", "Mảng [{tool, arguments}] (không lồng csi_batch)"),
                ("stop_on_error", "boolean", "Dừng khi gặp lỗi đầu tiên (mặc định true)")
            ), ["commands"])
    ];

    private static object Tool(string name, string description, Dictionary<string, object> properties, string[] required) => new
    {
        name,
        description,
        inputSchema = new
        {
            type = "object",
            properties,
            required
        }
    };

    private static Dictionary<string, object> Props(params (string name, string type, string desc)[] items)
    {
        var dict = new Dictionary<string, object>(items.Length);
        foreach (var (n, t, d) in items)
            dict[n] = new { type = t, description = d };
        return dict;
    }
}
