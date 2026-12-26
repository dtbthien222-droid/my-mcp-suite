using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Text;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace EtaMcp
{
    public static class Program
    {
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern bool SetDllDirectory(string lpPathName);

        private static string _etaDir = @"C:\DuToanEta\ETA";

        [STAThread]
        public static void Main(string[] args)
        {
            string envRoot = Environment.GetEnvironmentVariable("ETA_ROOT");
            if (!string.IsNullOrEmpty(envRoot))
            {
                _etaDir = Path.Combine(envRoot.TrimEnd('\\', '/'), "ETA");
            }

            string x86Dir = Path.Combine(_etaDir, "x86");
            if (Directory.Exists(x86Dir))
            {
                SetDllDirectory(x86Dir);
            }
            string oldPath = Environment.GetEnvironmentVariable("PATH") ?? "";
            Environment.SetEnvironmentVariable("PATH", x86Dir + ";" + _etaDir + ";" + oldPath);

            AppDomain.CurrentDomain.AssemblyResolve += OnAssemblyResolve;

            Console.InputEncoding = new UTF8Encoding(false);
            Console.OutputEncoding = new UTF8Encoding(false);

            RunServer();
        }

        private static Assembly OnAssemblyResolve(object sender, ResolveEventArgs args)
        {
            string shortName = new AssemblyName(args.Name).Name;
            string candidate = Path.Combine(_etaDir, shortName + ".dll");
            if (File.Exists(candidate))
            {
                return Assembly.LoadFrom(candidate);
            }
            string candidateExe = Path.Combine(_etaDir, shortName + ".exe");
            if (File.Exists(candidateExe))
            {
                return Assembly.LoadFrom(candidateExe);
            }
            return null;
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        private static void RunServer()
        {
            string line;
            while ((line = Console.In.ReadLine()) != null)
            {
                line = line.TrimStart('\uFEFF');
                if (string.IsNullOrWhiteSpace(line)) continue;

                JObject req = null;
                JToken id = null;
                try
                {
                    req = JObject.Parse(line);
                    id = req["id"];
                    string method = req["method"] != null ? req["method"].ToString() : "";

                    if (method.StartsWith("notifications/"))
                    {
                        continue;
                    }

                    JObject paramsObj = req["params"] as JObject;
                    object result = null;

                    if (method == "initialize")
                    {
                        string proto = (paramsObj != null && paramsObj["protocolVersion"] != null)
                            ? paramsObj["protocolVersion"].ToString()
                            : "2024-11-05";
                        result = new
                        {
                            protocolVersion = proto,
                            capabilities = new { tools = new { } },
                            serverInfo = new { name = "eta-mcp", version = "1.0.0" }
                        };
                    }
                    else if (method == "ping")
                    {
                        result = new { };
                    }
                    else if (method == "tools/list")
                    {
                        result = new { tools = BuildToolDefinitions() };
                    }
                    else if (method == "tools/call")
                    {
                        string toolName = (paramsObj != null && paramsObj["name"] != null)
                            ? paramsObj["name"].ToString()
                            : "";
                        JObject toolArgs = (paramsObj != null && paramsObj["arguments"] is JObject)
                            ? (JObject)paramsObj["arguments"]
                            : new JObject();

                        try
                        {
                            object toolResult = DispatchTool(toolName, toolArgs);
                            string text = JsonConvert.SerializeObject(toolResult, Formatting.Indented);
                            result = new
                            {
                                content = new object[] { new { type = "text", text = text } },
                                isError = false
                            };
                        }
                        catch (Exception tex)
                        {
                            result = new
                            {
                                content = new object[] { new { type = "text", text = "Error in " + toolName + ": " + tex.Message } },
                                isError = true
                            };
                        }
                    }
                    else
                    {
                        WriteError(id, -32601, "Method not found: " + method);
                        continue;
                    }

                    if (id != null && id.Type != JTokenType.Null)
                    {
                        WriteResult(id, result);
                    }
                }
                catch (Exception ex)
                {
                    Console.Error.WriteLine("[eta-mcp] " + ex.ToString());
                    if (id != null && id.Type != JTokenType.Null)
                    {
                        WriteError(id, -32603, ex.Message);
                    }
                }
            }
        }

        private static void WriteResult(JToken id, object result)
        {
            JObject resp = new JObject();
            resp["jsonrpc"] = "2.0";
            resp["id"] = id;
            resp["result"] = JToken.FromObject(result);
            Console.Out.WriteLine(resp.ToString(Formatting.None));
            Console.Out.Flush();
        }

        private static void WriteError(JToken id, int code, string message)
        {
            JObject resp = new JObject();
            resp["jsonrpc"] = "2.0";
            resp["id"] = id ?? JValue.CreateNull();
            JObject err = new JObject();
            err["code"] = code;
            err["message"] = message;
            resp["error"] = err;
            Console.Out.WriteLine(resp.ToString(Formatting.None));
            Console.Out.Flush();
        }

        private static string ArgStr(JObject args, string key, string defVal)
        {
            JToken t;
            if (args != null && args.TryGetValue(key, StringComparison.OrdinalIgnoreCase, out t) && t != null && t.Type != JTokenType.Null)
            {
                return t.ToString();
            }
            return defVal;
        }

        private static int ArgInt(JObject args, string key, int defVal)
        {
            JToken t;
            if (args != null && args.TryGetValue(key, StringComparison.OrdinalIgnoreCase, out t) && t != null && t.Type != JTokenType.Null)
            {
                int v;
                if (int.TryParse(t.ToString(), out v)) return v;
            }
            return defVal;
        }

        private static double ArgDouble(JObject args, string key, double defVal)
        {
            JToken t;
            if (args != null && args.TryGetValue(key, StringComparison.OrdinalIgnoreCase, out t) && t != null && t.Type != JTokenType.Null)
            {
                double v;
                if (double.TryParse(t.ToString(), out v)) return v;
            }
            return defVal;
        }

        private static bool ArgBool(JObject args, string key, bool defVal)
        {
            JToken t;
            if (args != null && args.TryGetValue(key, StringComparison.OrdinalIgnoreCase, out t) && t != null && t.Type != JTokenType.Null)
            {
                bool v;
                if (bool.TryParse(t.ToString(), out v)) return v;
            }
            return defVal;
        }

        private static object DispatchTool(string name, JObject args)
        {
            switch (name)
            {
                case "eta_health":
                    return EtaDbService.Health();

                case "eta_list_provinces":
                    return EtaDbService.ListProvinces(
                        ArgStr(args, "filter", null),
                        ArgBool(args, "include_files", true));

                case "eta_search_dinhmuc":
                    return EtaDbService.SearchDinhMuc(
                        ArgStr(args, "dgex_path_or_province", null),
                        ArgStr(args, "file_filter", null),
                        ArgStr(args, "code", null),
                        ArgStr(args, "keyword", null),
                        ArgInt(args, "limit", 25));

                case "eta_get_haophi":
                    return EtaDbService.GetHaoPhi(
                        ArgStr(args, "dgex_path_or_province", null),
                        ArgStr(args, "file_filter", null),
                        ArgStr(args, "cong_tac_id", null),
                        ArgBool(args, "include_sub_mix", true));

                case "eta_search_vattu":
                    return EtaDbService.SearchVatTu(
                        ArgStr(args, "dgex_path_or_province", null),
                        ArgStr(args, "file_filter", null),
                        ArgStr(args, "code", null),
                        ArgStr(args, "keyword", null),
                        ArgStr(args, "loai", null),
                        ArgInt(args, "limit", 30));

                case "eta_query_db":
                    return EtaDbService.QueryDb(
                        ArgStr(args, "dgex_path", null),
                        ArgStr(args, "sql", null),
                        ArgInt(args, "max_rows", 100));

                case "eta_create_project":
                    {
                        string pPath = ArgStr(args, "path", null);
                        if (EtaEtaxService.IsEtaxPath(pPath))
                        {
                            return EtaEtaxService.CreateEtax(
                                pPath,
                                ArgStr(args, "name", null),
                                ArgStr(args, "tinh_tp", null),
                                args["hang_muc"] as JArray,
                                ArgStr(args, "dgex_path", null),
                                ArgBool(args, "overwrite", false),
                                ArgStr(args, "template_path", null));
                        }
                        return EtaProjectService.CreateProject(
                            pPath,
                            ArgStr(args, "name", null),
                            ArgStr(args, "tinh_tp", null),
                            args["selected_don_gia"] as JArray,
                            args["hang_muc"] as JArray,
                            ArgStr(args, "dgex_path", null),
                            ArgBool(args, "overwrite", false));
                    }

                case "eta_open_project":
                    {
                        string pPath = ArgStr(args, "path", null);
                        if (EtaEtaxService.IsEtaxPath(pPath))
                        {
                            return EtaEtaxService.OpenEtax(pPath);
                        }
                        return EtaProjectService.OpenProject(pPath);
                    }

                case "eta_get_boq":
                    {
                        string pPath = ArgStr(args, "path", null);
                        if (EtaEtaxService.IsEtaxPath(pPath))
                        {
                            return EtaEtaxService.GetEtaxBoq(
                                pPath,
                                ArgStr(args, "hang_muc", null),
                                ArgInt(args, "offset", 0),
                                ArgInt(args, "limit", 100));
                        }
                        return EtaProjectService.GetBoq(
                            pPath,
                            ArgStr(args, "hang_muc", null),
                            ArgInt(args, "offset", 0),
                            ArgInt(args, "limit", 100));
                    }

                case "eta_upsert_items":
                    {
                        string pPath = ArgStr(args, "path", null);
                        if (EtaEtaxService.IsEtaxPath(pPath))
                        {
                            return EtaEtaxService.UpsertEtaxItems(
                                pPath,
                                ArgStr(args, "hang_muc", null),
                                args["items"] as JArray,
                                args["delete_stts"] as JArray,
                                ArgStr(args, "dgex_path", null));
                        }
                        return EtaProjectService.UpsertItems(
                            pPath,
                            ArgStr(args, "hang_muc", null),
                            args["items"] as JArray,
                            args["delete_stts"] as JArray,
                            ArgStr(args, "dgex_path", null),
                            ArgBool(args, "create_hang_muc_if_missing", true));
                    }

                case "eta_convert_eta_to_etax":
                    return EtaEtaxService.ConvertEtaToEtax(
                        ArgStr(args, "eta_path", null),
                        ArgStr(args, "etax_path", null),
                        ArgStr(args, "dgex_path", null),
                        ArgStr(args, "tinh_tp", null),
                        ArgBool(args, "overwrite", true));

                case "eta_calculate_summary":
                    return EtaProjectService.CalculateSummary(
                        ArgStr(args, "path", null),
                        ArgStr(args, "hang_muc", null),
                        ArgStr(args, "dgex_path", null),
                        ArgDouble(args, "tl_gian_tiep_pct", 7.3),
                        ArgDouble(args, "tl_thu_nhap_pct", 5.5),
                        ArgDouble(args, "vat_pct", 8.0));

                case "eta_export_excel":
                    return EtaExcelService.ExportExcel(
                        ArgStr(args, "eta_path", null),
                        ArgStr(args, "xlsx_path", null),
                        ArgStr(args, "hang_muc", null),
                        ArgStr(args, "dgex_path", null));

                case "eta_import_excel":
                    return EtaExcelService.ImportExcel(
                        ArgStr(args, "xlsx_path", null),
                        ArgStr(args, "eta_path", null),
                        ArgStr(args, "sheet_name", null),
                        ArgStr(args, "project_name", null),
                        ArgStr(args, "tinh_tp", null),
                        ArgStr(args, "hang_muc_name", null),
                        ArgStr(args, "dgex_path", null),
                        ArgBool(args, "overwrite", false));

                case "eta_app_launch":
                    return EtaUiService.AppLaunch(
                        ArgStr(args, "eta_file_path", null),
                        ArgInt(args, "wait_seconds", 10));

                case "eta_app_status":
                    return EtaUiService.AppStatus();

                case "eta_ui_inspect":
                    return EtaUiService.UiInspect(
                        ArgInt(args, "pid", 0),
                        ArgStr(args, "name_contains", null),
                        ArgStr(args, "control_type", null),
                        ArgInt(args, "max_depth", 4),
                        ArgInt(args, "max_nodes", 150));

                case "eta_ui_action":
                    return EtaUiService.UiAction(
                        ArgInt(args, "pid", 0),
                        ArgStr(args, "action", null),
                        ArgStr(args, "target_name", null),
                        ArgStr(args, "target_automation_id", null),
                        ArgStr(args, "text", null),
                        ArgStr(args, "keys", null));

                case "eta_ui_trigger_export_excel":
                    return EtaUiService.UiTriggerExportExcel(
                        ArgInt(args, "pid", 0),
                        ArgStr(args, "output_xlsx_path", null),
                        ArgInt(args, "wait_seconds", 5));

                default:
                    throw new ArgumentException("Unknown tool: " + name);
            }
        }

        private static object ToolDef(string name, string desc, object properties, string[] required)
        {
            return new
            {
                name = name,
                description = desc,
                inputSchema = new
                {
                    type = "object",
                    properties = properties,
                    required = required ?? new string[0]
                }
            };
        }

        private static object[] BuildToolDefinitions()
        {
            return new object[]
            {
                ToolDef("eta_health", "Kiểm tra kết nối ETA, thư mục C:\\DuToanEta, TDVT.dgex và tiến trình DuToanEta đang chạy.", new { }, null),
                ToolDef("eta_list_provinces", "Liệt kê các tỉnh/thành và file đơn giá/định mức (.dgex) có trong Data\\TinhTP.", new {
                    filter = new { type = "string", description = "Lọc tên tỉnh (không phân biệt hoa thường)" },
                    include_files = new { type = "boolean", description = "Có đọc metadata ThongTinChung từng file .dgex không (mặc định true)" }
                }, null),
                ToolDef("eta_search_dinhmuc", "Tra cứu mã hiệu công tác, định mức và đơn giá trong file .dgex hoặc thư mục tỉnh.", new {
                    dgex_path_or_province = new { type = "string", description = "Đường dẫn file .dgex hoặc tên tỉnh (vd: AnGiang, HoChiMinh)" },
                    file_filter = new { type = "string", description = "Lọc tên file .dgex khi truyền tên tỉnh (vd: XD, LD, SC)" },
                    code = new { type = "string", description = "Mã hiệu công tác cần tìm (vd: AB.111)" },
                    keyword = new { type = "string", description = "Từ khóa tên công tác" },
                    limit = new { type = "integer", description = "Số kết quả tối đa (mặc định 25, tối đa 200)" }
                }, new string[] { "dgex_path_or_province" }),
                ToolDef("eta_get_haophi", "Phân tích chi tiết hao phí vật liệu, nhân công, máy (và cấp phối vữa/bê tông) của 1 mã hiệu công tác.", new {
                    dgex_path_or_province = new { type = "string", description = "Đường dẫn file .dgex hoặc tên tỉnh" },
                    file_filter = new { type = "string", description = "Lọc tên file .dgex nếu truyền tên tỉnh" },
                    cong_tac_id = new { type = "string", description = "Mã hiệu công tác chính xác (vd: AB.11111)" },
                    include_sub_mix = new { type = "boolean", description = "Có phân tích tiếp cấp phối vữa/bê tông con không (mặc định true)" }
                }, new string[] { "dgex_path_or_province", "cong_tac_id" }),
                ToolDef("eta_search_vattu", "Tra cứu vật tư (vật liệu, nhân công, máy) và giá gốc trong TDVT.dgex hoặc file .dgex chỉ định.", new {
                    dgex_path_or_province = new { type = "string", description = "Đường dẫn .dgex hoặc tên tỉnh (bỏ trống để dùng TDVT.dgex)" },
                    file_filter = new { type = "string" },
                    code = new { type = "string" },
                    keyword = new { type = "string" },
                    loai = new { type = "string", description = "Loại vật tư (VL, NC, M...)" },
                    limit = new { type = "integer" }
                }, null),
                ToolDef("eta_query_db", "Chạy truy vấn SQL chỉ đọc (SELECT/PRAGMA) trực tiếp trên file .dgex đã mã hóa.", new {
                    dgex_path = new { type = "string", description = "Đường dẫn tuyệt đối tới file .dgex" },
                    sql = new { type = "string", description = "Câu lệnh SELECT hoặc PRAGMA" },
                    max_rows = new { type = "integer", description = "Số dòng tối đa (mặc định 100, tối đa 500)" }
                }, new string[] { "dgex_path", "sql" }),
                ToolDef("eta_create_project", "Tạo file dự toán .eta mới với các hạng mục và công tác (tự động tra đơn giá từ .dgex nếu thiếu).", new {
                    path = new { type = "string", description = "Đường dẫn file .eta đầu ra" },
                    name = new { type = "string", description = "Tên công trình" },
                    tinh_tp = new { type = "string", description = "Tên tỉnh/thành" },
                    dgex_path = new { type = "string", description = "File .dgex hoặc tỉnh để tự tra tên/đơn vị/đơn giá theo mã" },
                    overwrite = new { type = "boolean", description = "Ghi đè nếu file đã tồn tại (tạo .bak)" },
                    hang_muc = new { type = "array", description = "Danh sách hạng mục [{id, name, items:[{ma, kl, ten?, don_vi?, dg_vl?, dg_nc?, dg_m?}]}]" }
                }, new string[] { "path", "hang_muc" }),
                ToolDef("eta_open_project", "Đọc thông tin tổng quan công trình và danh sách hạng mục từ file .eta.", new {
                    path = new { type = "string", description = "Đường dẫn file .eta" }
                }, new string[] { "path" }),
                ToolDef("eta_get_boq", "Đọc bảng tiên lượng công tác (BOQ) có phân trang từ file .eta.", new {
                    path = new { type = "string", description = "Đường dẫn file .eta" },
                    hang_muc = new { type = "string", description = "Index (0,1..) hoặc tên hạng mục (mặc định hạng mục đầu)" },
                    offset = new { type = "integer" },
                    limit = new { type = "integer" }
                }, new string[] { "path" }),
                ToolDef("eta_upsert_items", "Thêm, sửa (theo stt hoặc ma) hoặc xóa công tác trong file .eta và tự tính lại thành tiền.", new {
                    path = new { type = "string", description = "Đường dẫn file .eta" },
                    hang_muc = new { type = "string", description = "Index hoặc tên hạng mục" },
                    dgex_path = new { type = "string", description = "File .dgex hoặc tỉnh để tự tra đơn giá cho công tác mới" },
                    create_hang_muc_if_missing = new { type = "boolean" },
                    delete_stts = new { type = "array", description = "Danh sách STT cần xóa" },
                    items = new { type = "array", description = "Danh sách công tác [{match_by?:'stt'|'ma', stt?, ma, kl, ten?, don_vi?, dg_vl?, dg_nc?, dg_m?}]" }
                }, new string[] { "path" }),
                ToolDef("eta_calculate_summary", "Tính tổng hợp kinh phí dự toán (VL, NC, M, GT, TL, VAT, sau thuế) và tổng hợp vật tư từ .eta.", new {
                    path = new { type = "string", description = "Đường dẫn file .eta" },
                    hang_muc = new { type = "string", description = "Bỏ trống để tính toàn công trình" },
                    dgex_path = new { type = "string", description = "Cung cấp .dgex hoặc tỉnh để tính thêm bảng TongHopVatTu" },
                    tl_gian_tiep_pct = new { type = "number", description = "Tỷ lệ chi phí gián tiếp % (mặc định 7.3)" },
                    tl_thu_nhap_pct = new { type = "number", description = "Tỷ lệ thu nhập chịu thuế tính trước % (mặc định 5.5)" },
                    vat_pct = new { type = "number", description = "Thuế VAT % (mặc định 8.0)" }
                }, new string[] { "path" }),
                ToolDef("eta_export_excel", "Xuất file .eta ra bảng tính Excel (.xlsx) gồm sheet TienLuong, TongHopKinhPhi và TongHopVatTu.", new {
                    eta_path = new { type = "string", description = "Đường dẫn file .eta" },
                    xlsx_path = new { type = "string", description = "Đường dẫn file .xlsx đầu ra" },
                    hang_muc = new { type = "string" },
                    dgex_path = new { type = "string", description = "Cung cấp .dgex hoặc tỉnh để xuất thêm sheet TongHopVatTu" }
                }, new string[] { "eta_path", "xlsx_path" }),
                ToolDef("eta_import_excel", "Nhập bảng tiên lượng từ Excel (.xlsx) thành file .eta (tự tra đơn giá từ .dgex nếu thiếu).", new {
                    xlsx_path = new { type = "string", description = "Đường dẫn file .xlsx nguồn" },
                    eta_path = new { type = "string", description = "Đường dẫn file .eta đầu ra" },
                    sheet_name = new { type = "string" },
                    project_name = new { type = "string" },
                    tinh_tp = new { type = "string" },
                    hang_muc_name = new { type = "string" },
                    dgex_path = new { type = "string" },
                    overwrite = new { type = "boolean" }
                }, new string[] { "xlsx_path", "eta_path" }),
                ToolDef("eta_convert_eta_to_etax", "Chuyển đổi file .eta (cũ) sang định dạng .etax chuẩn ETA 3.x mở trực tiếp không cần giao diện.", new {
                    eta_path = new { type = "string", description = "Đường dẫn file .eta nguồn" },
                    etax_path = new { type = "string", description = "Đường dẫn file .etax đầu ra (mặc định cùng tên .etax)" },
                    dgex_path = new { type = "string", description = "File .dgex hoặc tỉnh để tra lại đơn giá nếu thiếu (vd: CanTho, DinhMuc)" },
                    tinh_tp = new { type = "string", description = "Tên tỉnh/thành" },
                    overwrite = new { type = "boolean", description = "Ghi đè nếu đã tồn tại (mặc định true)" }
                }, new string[] { "eta_path" }),
                ToolDef("eta_app_launch", "Mở ứng dụng DuToanEta.exe (có thể truyền kèm file .eta).", new {
                    eta_file_path = new { type = "string" },
                    wait_seconds = new { type = "integer" }
                }, null),
                ToolDef("eta_app_status", "Kiểm tra các tiến trình DuToanEta.exe / ThamTraEta.exe đang chạy và tiêu đề cửa sổ.", new { }, null),
                ToolDef("eta_ui_inspect", "Quét cây UI Automation của cửa sổ DuToanEta đang mở để lấy tên nút/tab/control.", new {
                    pid = new { type = "integer" },
                    name_contains = new { type = "string" },
                    control_type = new { type = "string" },
                    max_depth = new { type = "integer" },
                    max_nodes = new { type = "integer" }
                }, null),
                ToolDef("eta_ui_action", "Thao tác trên cửa sổ DuToanEta đang mở: focus, click/invoke, set_value hoặc send_keys.", new {
                    pid = new { type = "integer" },
                    action = new { type = "string", description = "focus | click | invoke | set_value | send_keys" },
                    target_name = new { type = "string" },
                    target_automation_id = new { type = "string" },
                    text = new { type = "string" },
                    keys = new { type = "string", description = "Chuỗi SendKeys (vd: ^s, {F5})" }
                }, new string[] { "action" }),
                ToolDef("eta_ui_trigger_export_excel", "Kích hoạt nút Xuất Excel ngay trên giao diện DuToanEta đang mở.", new {
                    pid = new { type = "integer" },
                    output_xlsx_path = new { type = "string" },
                    wait_seconds = new { type = "integer" }
                }, null)
            };
        }
    }
}
