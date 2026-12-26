using System.Globalization;
using System.Text;
using System.Text.Json;

namespace CsiMcp;

public sealed partial class CsiClient
{
    private const string EtabsExe = @"D:\EtabsV23\ETABS.exe";
    private const string SafeExe = @"C:\Program Files\Computers and Structures\SAFE 23\SAFE.exe";

    private ETABSv1.cOAPI? _etabsApi;
    private ETABSv1.cSapModel? _etabsModel;
    private SAFEv1.cOAPI? _safeApi;
    private SAFEv1.cSapModel? _safeModel;
    private string _activeApp = "";

    private bool IsEtabs => _activeApp == "etabs" && _etabsModel is not null;
    private bool IsSafe => _activeApp == "safe" && _safeModel is not null;

    private void EnsureConnected()
    {
        if (!IsEtabs && !IsSafe)
            throw new InvalidOperationException("Chưa kết nối tới ETABS hoặc SAFE. Hãy gọi tool csi_connect trước.");
    }

    private static void CheckRet(int ret, string op)
    {
        if (ret != 0)
            throw new InvalidOperationException($"CSI OAPI '{op}' thất bại với mã lỗi ret={ret}.");
    }

    public object Connect(string app, bool startNew, string? filePath)
    {
        var target = app.Trim().ToLowerInvariant();
        if (target is not ("etabs" or "safe"))
            throw new ArgumentException("app phải là 'etabs' hoặc 'safe'.");

        if (target == "etabs")
        {
            ETABSv1.cHelper helper = new ETABSv1.Helper();
            _etabsApi = startNew
                ? helper.CreateObject(EtabsExe)
                : helper.GetObject("CSI.ETABS.API.ETABSObject");

            if (_etabsApi is null)
                throw new InvalidOperationException("Không tìm thấy phiên ETABS đang chạy. Hãy mở ETABS hoặc truyền start_new=true.");

            if (startNew)
                CheckRet(_etabsApi.ApplicationStart(), "ETABS ApplicationStart");

            _etabsModel = _etabsApi.SapModel;
            _activeApp = "etabs";
            if (!string.IsNullOrWhiteSpace(filePath))
                CheckRet(_etabsModel.File.OpenFile(filePath), "OpenFile");
        }
        else
        {
            SAFEv1.cHelper helper = new SAFEv1.Helper();
            _safeApi = startNew
                ? helper.CreateObject(SafeExe)
                : helper.GetObject("CSI.SAFE.API.SAFEObject");

            if (_safeApi is null)
                throw new InvalidOperationException("Không tìm thấy phiên SAFE đang chạy. Hãy mở SAFE hoặc truyền start_new=true.");

            if (startNew)
                CheckRet(_safeApi.ApplicationStart(), "SAFE ApplicationStart");

            _safeModel = _safeApi.SapModel;
            _activeApp = "safe";
            if (!string.IsNullOrWhiteSpace(filePath))
                CheckRet(_safeModel.File.OpenFile(filePath), "OpenFile");
        }

        return new
        {
            connected = true,
            app = _activeApp,
            model_file = GetModelFilePath(),
            units = GetPresentUnitsName(),
            is_locked = GetModelIsLocked()
        };
    }

    private string GetModelFilePath() =>
        IsEtabs ? _etabsModel!.GetModelFilename(true) : _safeModel!.GetModelFilename(true);

    private string GetPresentUnitsName() =>
        IsEtabs ? _etabsModel!.GetPresentUnits().ToString() : _safeModel!.GetPresentUnits().ToString();

    private bool GetModelIsLocked() =>
        IsEtabs ? _etabsModel!.GetModelIsLocked() : _safeModel!.GetModelIsLocked();

    public object ModelInfo()
    {
        EnsureConnected();
        int nStories = 0;
        double baseElev = 0;
        string[] sNames = [];
        double[] sElevs = [], sHeights = [], spliceH = [];
        bool[] isMaster = [], spliceAbove = [];
        string[] simTo = [];
        int[] colors = [];

        int nLP = 0;
        string[] lpNames = [];

        if (IsEtabs)
        {
            _etabsModel!.Story.GetStories_2(ref baseElev, ref nStories, ref sNames, ref sElevs, ref sHeights, ref isMaster, ref simTo, ref spliceAbove, ref spliceH, ref colors);
            _etabsModel.LoadPatterns.GetNameList(ref nLP, ref lpNames);
        }
        else
        {
            _safeModel!.Story.GetStories_2(ref baseElev, ref nStories, ref sNames, ref sElevs, ref sHeights, ref isMaster, ref simTo, ref spliceAbove, ref spliceH, ref colors);
            _safeModel.LoadPatterns.GetNameList(ref nLP, ref lpNames);
        }

        return new
        {
            app = _activeApp,
            model_file = GetModelFilePath(),
            units = GetPresentUnitsName(),
            is_locked = GetModelIsLocked(),
            base_elevation = baseElev,
            stories = sNames,
            load_patterns = lpNames,
            materials = GetMaterialNames(),
            frame_sections = GetFrameSectionNames(),
            area_sections = GetAreaSectionNames()
        };
    }

    private string[] GetMaterialNames()
    {
        int n = 0;
        string[] names = [];
        if (IsEtabs)
            _etabsModel!.PropMaterial.GetNameList(ref n, ref names, 0);
        else
            _safeModel!.PropMaterial.GetNameList(ref n, ref names, 0);
        return names ?? [];
    }

    private string[] GetFrameSectionNames()
    {
        int n = 0;
        string[] names = [];
        if (IsEtabs)
            _etabsModel!.PropFrame.GetNameList(ref n, ref names, 0);
        else
            _safeModel!.PropFrame.GetNameList(ref n, ref names, 0);
        return names ?? [];
    }

    private string[] GetAreaSectionNames()
    {
        int n = 0;
        string[] names = [];
        if (IsEtabs)
            _etabsModel!.PropArea.GetNameList(ref n, ref names, 0);
        else
            _safeModel!.PropArea.GetNameList(ref n, ref names, 0);
        return names ?? [];
    }

    public object SetUnits(string unitName)
    {
        EnsureConnected();
        if (IsEtabs)
        {
            var u = Enum.Parse<ETABSv1.eUnits>(unitName, ignoreCase: true);
            CheckRet(_etabsModel!.SetPresentUnits(u), "SetPresentUnits");
            return new { units = u.ToString() };
        }
        else
        {
            var u = Enum.Parse<SAFEv1.eUnits>(unitName, ignoreCase: true);
            CheckRet(_safeModel!.SetPresentUnits(u), "SetPresentUnits");
            return new { units = u.ToString() };
        }
    }

    public object CreateGridModel(
        bool newModel,
        string unitName,
        int numStories,
        double typicalStoryHeight,
        double bottomStoryHeight,
        int numLinesX,
        int numLinesY,
        double spacingX,
        double spacingY,
        List<GridLineInput>? xLines,
        List<GridLineInput>? yLines)
    {
        EnsureConnected();
        bool hasCustom = (xLines is { Count: > 0 }) || (yLines is { Count: > 0 });

        if (!hasCustom)
        {
            if (IsEtabs)
            {
                var u = Enum.Parse<ETABSv1.eUnits>(unitName, true);
                CheckRet(_etabsModel!.InitializeNewModel(u), "InitializeNewModel");
                CheckRet(_etabsModel.File.NewGridOnly(numStories, typicalStoryHeight, bottomStoryHeight, numLinesX, numLinesY, spacingX, spacingY), "NewGridOnly");
                _etabsModel.View.RefreshView(0, false);
            }
            else
            {
                var u = Enum.Parse<SAFEv1.eUnits>(unitName, true);
                CheckRet(_safeModel!.InitializeNewModel(u), "InitializeNewModel");
                CheckRet(_safeModel.File.NewGridOnly(numStories, typicalStoryHeight, bottomStoryHeight, numLinesX, numLinesY, spacingX, spacingY), "NewGridOnly");
                _safeModel.View.RefreshView(0, false);
            }
            return new { mode = "uniform_grid", units = unitName, num_x = numLinesX, num_y = numLinesY, num_stories = numStories };
        }

        if (newModel)
        {
            int initNx = Math.Max(2, xLines?.Count ?? numLinesX);
            int initNy = Math.Max(2, yLines?.Count ?? numLinesY);
            if (IsEtabs)
            {
                var u = Enum.Parse<ETABSv1.eUnits>(unitName, true);
                CheckRet(_etabsModel!.InitializeNewModel(u), "InitializeNewModel");
                CheckRet(_etabsModel.File.NewGridOnly(numStories, typicalStoryHeight, bottomStoryHeight, initNx, initNy, spacingX, spacingY), "NewGridOnly");
            }
            else
            {
                var u = Enum.Parse<SAFEv1.eUnits>(unitName, true);
                CheckRet(_safeModel!.InitializeNewModel(u), "InitializeNewModel");
                CheckRet(_safeModel.File.NewGridOnly(numStories, typicalStoryHeight, bottomStoryHeight, initNx, initNy, spacingX, spacingY), "NewGridOnly");
            }
        }
        else
        {
            SetUnits(unitName);
        }

        // Read actual schema & sample LineType/BubbleLoc strings from ETABS/SAFE 23
        string[] fields = ["Name", "LineType", "ID", "Ordinate", "BubbleLoc", "Visible"];
        string gridName = "G1";
        string xLineType = "X (Cartesian)";
        string yLineType = "Y (Cartesian)";
        string xBubble = "End";
        string yBubble = "Start";
        try
        {
            int ver = 0, numRec = 0;
            string[] reqFields = [], incFields = [], rawData = [];
            int retTbl = IsEtabs
                ? _etabsModel!.DatabaseTables.GetTableForDisplayArray("Grid Definitions - Grid Lines", ref reqFields, "All", ref ver, ref incFields, ref numRec, ref rawData)
                : _safeModel!.DatabaseTables.GetTableForDisplayArray("Grid Definitions - Grid Lines", ref reqFields, "All", ref ver, ref incFields, ref numRec, ref rawData);
            if (retTbl == 0 && incFields.Length >= 4)
            {
                fields = incFields;
                int cName = Array.FindIndex(fields, f => f.Equals("Name", StringComparison.OrdinalIgnoreCase));
                int cType = Array.FindIndex(fields, f => f.Contains("Type", StringComparison.OrdinalIgnoreCase));
                int cBub = Array.FindIndex(fields, f => f.Contains("Bubble", StringComparison.OrdinalIgnoreCase));
                for (int r = 0; r < numRec; r++)
                {
                    string lt = cType >= 0 ? (rawData[r * fields.Length + cType] ?? "") : "";
                    if (cName >= 0 && !string.IsNullOrWhiteSpace(rawData[r * fields.Length + cName]))
                        gridName = rawData[r * fields.Length + cName];
                    if (lt.StartsWith("X", StringComparison.OrdinalIgnoreCase))
                    {
                        xLineType = lt;
                        if (cBub >= 0 && !string.IsNullOrWhiteSpace(rawData[r * fields.Length + cBub]))
                            xBubble = rawData[r * fields.Length + cBub];
                    }
                    else if (lt.StartsWith("Y", StringComparison.OrdinalIgnoreCase))
                    {
                        yLineType = lt;
                        if (cBub >= 0 && !string.IsNullOrWhiteSpace(rawData[r * fields.Length + cBub]))
                            yBubble = rawData[r * fields.Length + cBub];
                    }
                }
            }
        }
        catch { /* fall back to default v23 field names */ }

        string[] BuildGridRow(string lineType, string id, double coord, string bubble)
        {
            var row = new string[fields.Length];
            for (int c = 0; c < fields.Length; c++)
            {
                var fn = fields[c];
                if (fn.Equals("Name", StringComparison.OrdinalIgnoreCase)) row[c] = gridName;
                else if (fn.Contains("Type", StringComparison.OrdinalIgnoreCase)) row[c] = lineType;
                else if (fn.Equals("ID", StringComparison.OrdinalIgnoreCase)) row[c] = id;
                else if (fn.Equals("Ordinate", StringComparison.OrdinalIgnoreCase)) row[c] = coord.ToString(CultureInfo.InvariantCulture);
                else if (fn.Contains("Bubble", StringComparison.OrdinalIgnoreCase)) row[c] = bubble;
                else if (fn.Equals("Visible", StringComparison.OrdinalIgnoreCase)) row[c] = "Yes";
                else row[c] = "";
            }
            return row;
        }

        var rows = new List<string[]>();
        if (xLines is not null)
        {
            foreach (var g in xLines)
                rows.Add(BuildGridRow(xLineType, g.Id, g.Coord, xBubble));
        }
        if (yLines is not null)
        {
            foreach (var g in yLines)
                rows.Add(BuildGridRow(yLineType, g.Id, g.Coord, yBubble));
        }

        var res = SetTable("Grid Definitions - Grid Lines", fields, rows);

        // Clear stale uniform dimension lines (e.g. 5.2 m / 6.2 m)
        bool dimCleared = false;
        try
        {
            int dv = 0, dn = 0;
            string[] drf = [], dif = [], dd = [];
            int dret = IsEtabs
                ? _etabsModel!.DatabaseTables.GetTableForDisplayArray("Dimension Line Object Geometry", ref drf, "All", ref dv, ref dif, ref dn, ref dd)
                : _safeModel!.DatabaseTables.GetTableForDisplayArray("Dimension Line Object Geometry", ref drf, "All", ref dv, ref dif, ref dn, ref dd);
            if (dret == 0 && dif.Length > 0)
            {
                SetTable("Dimension Line Object Geometry", dif, []);
                dimCleared = true;
            }
        }
        catch { /* optional table may be empty or absent */ }

        // Verify exact grid count written back from model
        int verifiedCount = 0;
        try
        {
            int vv = 0;
            string[] vrf = [], vif = [], vd = [];
            int vret = IsEtabs
                ? _etabsModel!.DatabaseTables.GetTableForDisplayArray("Grid Definitions - Grid Lines", ref vrf, "All", ref vv, ref vif, ref verifiedCount, ref vd)
                : _safeModel!.DatabaseTables.GetTableForDisplayArray("Grid Definitions - Grid Lines", ref vrf, "All", ref vv, ref vif, ref verifiedCount, ref vd);
            if (vret != 0) verifiedCount = 0;
        }
        catch { }

        RefreshView();
        return new
        {
            mode = "custom_grid",
            units = unitName,
            grid_name = gridName,
            x_count = xLines?.Count ?? 0,
            y_count = yLines?.Count ?? 0,
            verified_grid_count = verifiedCount,
            dimension_lines_cleared = dimCleared,
            table_result = res
        };
    }

    public object DefineStories(double baseElevation, List<StoryInput> stories)
    {
        EnsureConnected();
        int n = stories.Count;
        var names = new string[n];
        var heights = new double[n];
        var isMaster = new bool[n];
        var simTo = new string[n];
        var spliceAbove = new bool[n];
        var spliceH = new double[n];
        var colors = new int[n];

        for (int i = 0; i < n; i++)
        {
            names[i] = stories[i].Name;
            heights[i] = stories[i].Height;
            isMaster[i] = stories[i].IsMaster;
            simTo[i] = stories[i].SimilarTo ?? "";
        }

        if (IsEtabs)
        {
            CheckRet(_etabsModel!.Story.SetStories_2(baseElevation, n, ref names, ref heights, ref isMaster, ref simTo, ref spliceAbove, ref spliceH, ref colors), "SetStories_2");
            _etabsModel.View.RefreshView(0, false);
        }
        else
        {
            CheckRet(_safeModel!.Story.SetStories_2(baseElevation, n, ref names, ref heights, ref isMaster, ref simTo, ref spliceAbove, ref spliceH, ref colors), "SetStories_2");
            _safeModel.View.RefreshView(0, false);
        }

        return new { base_elevation = baseElevation, stories_count = n };
    }

    public object DefineMaterial(string? name, string? matType, string? preset, double? eMod, double? poisson, double? gamma, double? fc, double? fy, double? fu)
    {
        EnsureConnected();

        if (!string.IsNullOrWhiteSpace(preset))
        {
            var p = preset.Trim().ToUpperInvariant();
            (string matName, string type, double eKnm2, double u, double gKnm3, double f1Knm2, double f2Knm2) = p switch
            {
                "B20" => ("B20", "Concrete", 27_000_000, 0.2, 25.0, 11_500, 0),
                "B25" => ("B25", "Concrete", 30_000_000, 0.2, 25.0, 14_500, 0),
                "B30" => ("B30", "Concrete", 32_500_000, 0.2, 25.0, 17_000, 0),
                "B35" => ("B35", "Concrete", 34_500_000, 0.2, 25.0, 19_500, 0),
                "B40" => ("B40", "Concrete", 36_000_000, 0.2, 25.0, 22_000, 0),
                "CB240-T" => ("CB240-T", "Rebar", 200_000_000, 0.3, 78.5, 210_000, 380_000),
                "CB300-V" => ("CB300-V", "Rebar", 200_000_000, 0.3, 78.5, 260_000, 450_000),
                "CB400-V" => ("CB400-V", "Rebar", 200_000_000, 0.3, 78.5, 350_000, 500_000),
                "CB500-V" => ("CB500-V", "Rebar", 200_000_000, 0.3, 78.5, 435_000, 600_000),
                "SS400" => ("SS400", "Steel", 210_000_000, 0.3, 78.5, 245_000, 400_000),
                "ASTM_A416_GR270" or "A416_270" or "A416GR270" => ("ASTM_A416_Gr270", "Tendon", 195_000_000, 0.3, 78.5, 1_674_000, 1_860_000),
                _ => throw new ArgumentException($"Preset '{preset}' không hỗ trợ. Dùng B20/B25/B30/B35/B40/CB240-T/CB300-V/CB400-V/CB500-V/SS400/ASTM_A416_Gr270.")
            };

            string finalName = string.IsNullOrWhiteSpace(name) ? matName : name!;
            var prevUnits = GetPresentUnitsName();
            SetUnits("kN_m_C");
            try
            {
                ApplyMaterial(finalName, type, eKnm2, u, gKnm3, type == "Concrete" ? f1Knm2 : null, type != "Concrete" ? f1Knm2 : null, type != "Concrete" ? f2Knm2 : null);
            }
            finally
            {
                SetUnits(prevUnits);
            }
            return new { name = finalName, preset = p, type, applied_units = "kN_m_C", restored_units = prevUnits };
        }

        if (string.IsNullOrWhiteSpace(name) || string.IsNullOrWhiteSpace(matType))
            throw new ArgumentException("Cần truyền preset hoặc (name + mat_type).");

        ApplyMaterial(name!, matType!, eMod ?? 30_000_000, poisson ?? 0.2, gamma ?? 25.0, fc, fy, fu);
        return new { name, type = matType, units = GetPresentUnitsName() };
    }

    private void ApplyMaterial(string name, string matType, double eMod, double u, double gamma, double? fc, double? fy, double? fu)
    {
        if (IsEtabs)
        {
            var m = Enum.Parse<ETABSv1.eMatType>(matType, true);
            CheckRet(_etabsModel!.PropMaterial.SetMaterial(name, m, -1, "", ""), "SetMaterial");
            CheckRet(_etabsModel.PropMaterial.SetMPIsotropic(name, eMod, u, 1e-5, 0), "SetMPIsotropic");
            CheckRet(_etabsModel.PropMaterial.SetWeightAndMass(name, 1, gamma, 0), "SetWeightAndMass");
            if (m == ETABSv1.eMatType.Concrete && fc.HasValue)
                CheckRet(_etabsModel.PropMaterial.SetOConcrete_1(name, fc.Value, false, 0, 1, 2, 0.002, 0.005, -0.1, 0, 0, 0), "SetOConcrete_1");
            else if (m == ETABSv1.eMatType.Rebar && fy.HasValue)
                CheckRet(_etabsModel.PropMaterial.SetORebar_1(name, fy.Value, fu ?? fy.Value * 1.25, fy.Value, fu ?? fy.Value * 1.25, 1, 1, 0.01, 0.09, -0.1, false, 0), "SetORebar_1");
            else if (m == ETABSv1.eMatType.Steel && fy.HasValue)
                CheckRet(_etabsModel.PropMaterial.SetOSteel_1(name, fy.Value, fu ?? fy.Value * 1.4, fy.Value, fu ?? fy.Value * 1.4, 1, 1, 0.015, 0.11, 0.17, -0.1, 0), "SetOSteel_1");
            else if (m == ETABSv1.eMatType.Tendon && fy.HasValue)
                CheckRet(_etabsModel.PropMaterial.SetOTendon(name, fy.Value, fu ?? fy.Value * 1.11, 1, 1, 0), "SetOTendon");
        }
        else
        {
            var m = Enum.Parse<SAFEv1.eMatType>(matType, true);
            CheckRet(_safeModel!.PropMaterial.SetMaterial(name, m, -1, "", ""), "SetMaterial");
            CheckRet(_safeModel.PropMaterial.SetMPIsotropic(name, eMod, u, 1e-5, 0), "SetMPIsotropic");
            CheckRet(_safeModel.PropMaterial.SetWeightAndMass(name, 1, gamma, 0), "SetWeightAndMass");
            if (m == SAFEv1.eMatType.Concrete && fc.HasValue)
                CheckRet(_safeModel.PropMaterial.SetOConcrete_1(name, fc.Value, false, 0, 1, 2, 0.002, 0.005, -0.1, 0, 0, 0), "SetOConcrete_1");
            else if (m == SAFEv1.eMatType.Rebar && fy.HasValue)
                CheckRet(_safeModel.PropMaterial.SetORebar_1(name, fy.Value, fu ?? fy.Value * 1.25, fy.Value, fu ?? fy.Value * 1.25, 1, 1, 0.01, 0.09, -0.1, false, 0), "SetORebar_1");
            else if (m == SAFEv1.eMatType.Steel && fy.HasValue)
                CheckRet(_safeModel.PropMaterial.SetOSteel_1(name, fy.Value, fu ?? fy.Value * 1.4, fy.Value, fu ?? fy.Value * 1.4, 1, 1, 0.015, 0.11, 0.17, -0.1, 0), "SetOSteel_1");
            else if (m == SAFEv1.eMatType.Tendon && fy.HasValue)
                CheckRet(_safeModel.PropMaterial.SetOTendon(name, fy.Value, fu ?? fy.Value * 1.11, 1, 1, 0), "SetOTendon");
        }
    }

    public object DefineFrameSection(string name, string shape, string material, double t3, double t2, double tf, double tw, string? rebarType, double cover, string? rebarMat)
    {
        EnsureConnected();
        var sh = shape.Trim().ToLowerInvariant();
        var rt = (rebarType ?? "").Trim().ToLowerInvariant();
        string rMat = rebarMat ?? "CB400-V";

        if (IsEtabs)
        {
            switch (sh)
            {
                case "rectangle": CheckRet(_etabsModel!.PropFrame.SetRectangle(name, material, t3, t2, -1, "", ""), "SetRectangle"); break;
                case "circle": CheckRet(_etabsModel!.PropFrame.SetCircle(name, material, t3, -1, "", ""), "SetCircle"); break;
                case "i_section": CheckRet(_etabsModel!.PropFrame.SetISection(name, material, t3, t2, tf, tw, t2, tf, -1, "", ""), "SetISection"); break;
                default: throw new ArgumentException("shape phải là rectangle, circle, hoặc i_section.");
            }
            if (!string.IsNullOrWhiteSpace(rt) && rt != "none")
            {
                if (rt == "beam")
                    CheckRet(_etabsModel.PropFrame.SetRebarBeam(name, rMat, rMat, cover, cover, 0, 0, 0, 0), "SetRebarBeam");
                else if (rt == "column")
                {
                    if (sh == "circle")
                        CheckRet(_etabsModel.PropFrame.SetRebarColumn(name, rMat, rMat, 2, 1, cover, 8, 0, 0, "18", "10", 0.15, 0, 0, true), "SetRebarColumn(circle)");
                    else
                        CheckRet(_etabsModel.PropFrame.SetRebarColumn(name, rMat, rMat, 1, 1, cover, 0, 3, 3, "18", "10", 0.15, 2, 2, true), "SetRebarColumn");
                }
            }
        }
        else
        {
            switch (sh)
            {
                case "rectangle": CheckRet(_safeModel!.PropFrame.SetRectangle(name, material, t3, t2, -1, "", ""), "SetRectangle"); break;
                case "circle": CheckRet(_safeModel!.PropFrame.SetCircle(name, material, t3, -1, "", ""), "SetCircle"); break;
                case "i_section": CheckRet(_safeModel!.PropFrame.SetISection(name, material, t3, t2, tf, tw, t2, tf, -1, "", ""), "SetISection"); break;
                default: throw new ArgumentException("shape phải là rectangle, circle, hoặc i_section.");
            }
            if (!string.IsNullOrWhiteSpace(rt) && rt != "none")
            {
                if (rt == "beam")
                    CheckRet(_safeModel.PropFrame.SetRebarBeam(name, rMat, rMat, cover, cover, 0, 0, 0, 0), "SetRebarBeam");
                else if (rt == "column")
                {
                    if (sh == "circle")
                        CheckRet(_safeModel.PropFrame.SetRebarColumn(name, rMat, rMat, 2, 1, cover, 8, 0, 0, "18", "10", 0.15, 0, 0, true), "SetRebarColumn(circle)");
                    else
                        CheckRet(_safeModel.PropFrame.SetRebarColumn(name, rMat, rMat, 1, 1, cover, 0, 3, 3, "18", "10", 0.15, 2, 2, true), "SetRebarColumn");
                }
            }
        }

        return new { name, shape = sh, material, t3, t2, rebar_type = string.IsNullOrWhiteSpace(rt) ? "none" : rt, units = GetPresentUnitsName() };
    }

    public object DefineAreaSection(string name, string kind, string material, double thickness, string slabType, string shellType)
    {
        EnsureConnected();
        var k = kind.Trim().ToLowerInvariant();
        if (IsEtabs)
        {
            var sh = Enum.Parse<ETABSv1.eShellType>(shellType, true);
            if (k == "slab")
            {
                var st = Enum.Parse<ETABSv1.eSlabType>(slabType, true);
                CheckRet(_etabsModel!.PropArea.SetSlab(name, st, sh, material, thickness, -1, "", ""), "SetSlab");
            }
            else if (k == "wall")
            {
                CheckRet(_etabsModel!.PropArea.SetWall(name, ETABSv1.eWallPropType.Specified, sh, material, thickness, -1, "", ""), "SetWall");
            }
            else throw new ArgumentException("kind phải là 'slab' hoặc 'wall'.");
        }
        else
        {
            var sh = Enum.Parse<SAFEv1.eShellType>(shellType, true);
            if (k == "slab")
            {
                var st = Enum.Parse<SAFEv1.eSlabType>(slabType, true);
                CheckRet(_safeModel!.PropArea.SetSlab(name, st, sh, material, thickness, -1, "", ""), "SetSlab");
            }
            else if (k == "wall")
            {
                CheckRet(_safeModel!.PropArea.SetWall(name, SAFEv1.eWallPropType.Specified, sh, material, thickness, -1, "", ""), "SetWall");
            }
            else throw new ArgumentException("kind phải là 'slab' hoặc 'wall'.");
        }

        return new { name, kind = k, material, thickness, slab_type = slabType, shell_type = shellType, units = GetPresentUnitsName() };
    }

    public object AddFrames(List<FrameInput> frames)
    {
        EnsureConnected();
        var created = new List<string>(frames.Count);
        foreach (var f in frames)
        {
            string outName = "";
            if (IsEtabs)
                CheckRet(_etabsModel!.FrameObj.AddByCoord(f.X1, f.Y1, f.Z1, f.X2, f.Y2, f.Z2, ref outName, f.Section, f.Label ?? "", "Global"), "FrameObj.AddByCoord");
            else
                CheckRet(_safeModel!.FrameObj.AddByCoord(f.X1, f.Y1, f.Z1, f.X2, f.Y2, f.Z2, ref outName, f.Section, f.Label ?? "", "Global"), "FrameObj.AddByCoord");
            created.Add(outName);
        }
        RefreshView();
        return new { count = created.Count, names = created };
    }

    public object AddAreas(List<AreaInput> areas)
    {
        EnsureConnected();
        var created = new List<string>(areas.Count);
        foreach (var a in areas)
        {
            int n = a.Points.Count;
            if (n < 3) throw new ArgumentException("Mỗi cấu kiện tấm cần ít nhất 3 điểm.");
            var xs = a.Points.Select(p => p[0]).ToArray();
            var ys = a.Points.Select(p => p[1]).ToArray();
            var zs = a.Points.Select(p => p[2]).ToArray();
            string outName = "";
            if (IsEtabs)
                CheckRet(_etabsModel!.AreaObj.AddByCoord(n, ref xs, ref ys, ref zs, ref outName, a.Section, a.Label ?? "", "Global"), "AreaObj.AddByCoord");
            else
                CheckRet(_safeModel!.AreaObj.AddByCoord(n, ref xs, ref ys, ref zs, ref outName, a.Section, a.Label ?? "", "Global"), "AreaObj.AddByCoord");
            created.Add(outName);
        }
        RefreshView();
        return new { count = created.Count, names = created };
    }

    private static string NormalizeLoadPatternType(string raw) =>
        raw.Trim().Replace(" ", "").Replace("_", "").Replace("-", "").ToLowerInvariant() switch
        {
            "dead" => "Dead",
            "superdead" or "sdl" => "SuperDead",
            "live" => "Live",
            "reduciblelive" => "ReducibleLive",
            "quake" or "seismic" => "Quake",
            "wind" => "Wind",
            "snow" => "Snow",
            "other" => "Other",
            "rooflive" => "Rooflive",
            "notional" => "Notional",
            _ => raw.Trim()
        };

    public object DefineLoadPattern(string name, string patternType, double selfWeight, bool addCase, string action = "add", bool typeProvided = true)
    {
        EnsureConnected();
        var act = (action ?? "add").Trim().ToLowerInvariant();
        if (act == "delete")
        {
            // Delete auto-created same-name LoadCase first (ETABS refuses deleting a LoadPattern referenced by a LoadCase)
            try
            {
                if (IsEtabs) _etabsModel!.LoadCases.Delete(name);
                else _safeModel!.LoadCases.Delete(name);
            }
            catch { }
            int retDel = IsEtabs ? _etabsModel!.LoadPatterns.Delete(name) : _safeModel!.LoadPatterns.Delete(name);
            CheckRet(retDel, $"LoadPatterns.Delete({name})");
            return new { name, action = "delete", deleted = true };
        }

        var normType = NormalizeLoadPatternType(patternType);
        int nLP = 0;
        string[] existing = [];
        if (IsEtabs) _etabsModel!.LoadPatterns.GetNameList(ref nLP, ref existing);
        else _safeModel!.LoadPatterns.GetNameList(ref nLP, ref existing);

        var matched = (existing ?? []).FirstOrDefault(x => string.Equals(x, name, StringComparison.OrdinalIgnoreCase));
        if (matched is not null)
        {
            if (IsEtabs)
            {
                CheckRet(_etabsModel!.LoadPatterns.SetSelfWTMultiplier(matched, selfWeight), "SetSelfWTMultiplier");
                if (typeProvided)
                {
                    var pt = Enum.Parse<ETABSv1.eLoadPatternType>(normType, true);
                    CheckRet(_etabsModel.LoadPatterns.SetLoadType(matched, pt), "SetLoadType");
                }
            }
            else
            {
                CheckRet(_safeModel!.LoadPatterns.SetSelfWTMultiplier(matched, selfWeight), "SetSelfWTMultiplier");
                if (typeProvided)
                {
                    var pt = Enum.Parse<SAFEv1.eLoadPatternType>(normType, true);
                    CheckRet(_safeModel.LoadPatterns.SetLoadType(matched, pt), "SetLoadType");
                }
            }
            return new { name = matched, type = normType, self_weight = selfWeight, already_existed = true, type_updated = typeProvided };
        }

        if (IsEtabs)
        {
            var pt = Enum.Parse<ETABSv1.eLoadPatternType>(normType, true);
            CheckRet(_etabsModel!.LoadPatterns.Add(name, pt, selfWeight, addCase), "LoadPatterns.Add");
        }
        else
        {
            var pt = Enum.Parse<SAFEv1.eLoadPatternType>(normType, true);
            CheckRet(_safeModel!.LoadPatterns.Add(name, pt, selfWeight, addCase), "LoadPatterns.Add");
        }
        return new { name, type = normType, self_weight = selfWeight, add_case = addCase, already_existed = false };
    }

    private static (int dir, bool negate) ParseLoadDirection(string direction) =>
        direction.Trim().ToLowerInvariant() switch
        {
            "local1" or "1" => (1, false),
            "local2" or "2" => (2, false),
            "local3" or "3" => (3, false),
            "x" or "globalx" or "4" => (4, false),
            "y" or "globaly" or "5" => (5, false),
            "z" or "globalz" or "6" => (6, false),
            "projx" or "7" => (7, false),
            "projy" or "8" => (8, false),
            "projz" or "9" => (9, false),
            "gravity" or "grav" or "10" => (6, true),
            _ => throw new ArgumentException($"Hướng tải '{direction}' không hợp lệ. Dùng: Gravity, X, Y, Z, Local1..3, ProjX..Z.")
        };

    public object AssignRestraints(string[]? pointNames, double? zElevation, double tol, string? preset, bool[]? customDof)
    {
        EnsureConnected();
        bool[] dof = customDof is { Length: 6 }
            ? customDof
            : (preset ?? "fixed").Trim().ToLowerInvariant() switch
            {
                "fixed" => [true, true, true, true, true, true],
                "pinned" => [true, true, true, false, false, false],
                "roller" => [false, false, true, false, false, false],
                "free" => [false, false, false, false, false, false],
                _ => throw new ArgumentException("preset phải là 'fixed', 'pinned', 'roller', hoặc 'free'.")
            };

        var targets = new List<string>();
        if (pointNames is { Length: > 0 })
        {
            targets.AddRange(pointNames);
        }
        else if (zElevation.HasValue)
        {
            int n = 0;
            string[] allPts = [];
            if (IsEtabs) CheckRet(_etabsModel!.PointObj.GetNameList(ref n, ref allPts), "PointObj.GetNameList");
            else CheckRet(_safeModel!.PointObj.GetNameList(ref n, ref allPts), "PointObj.GetNameList");

            foreach (var pt in allPts ?? [])
            {
                double x = 0, y = 0, z = 0;
                if (IsEtabs) CheckRet(_etabsModel!.PointObj.GetCoordCartesian(pt, ref x, ref y, ref z), "GetCoordCartesian");
                else CheckRet(_safeModel!.PointObj.GetCoordCartesian(pt, ref x, ref y, ref z), "GetCoordCartesian");
                if (Math.Abs(z - zElevation.Value) <= tol)
                    targets.Add(pt);
            }
        }
        else
        {
            throw new ArgumentException("Cần truyền 'points' hoặc 'z_elevation'.");
        }

        foreach (var pt in targets)
        {
            var dofArr = (bool[])dof.Clone();
            if (IsEtabs) CheckRet(_etabsModel!.PointObj.SetRestraint(pt, ref dofArr), $"SetRestraint({pt})");
            else CheckRet(_safeModel!.PointObj.SetRestraint(pt, ref dofArr), $"SetRestraint({pt})");
        }
        RefreshView();
        return new { count = targets.Count, points = targets, dof };
    }

    public object AssignAreaLoad(List<AreaLoadInput> items)
    {
        EnsureConnected();
        foreach (var it in items)
        {
            var (dir, negate) = ParseLoadDirection(it.Direction);
            double val = negate ? -it.Value : it.Value;
            if (IsEtabs) CheckRet(_etabsModel!.AreaObj.SetLoadUniform(it.Name, it.LoadPattern, val, dir, it.Replace, "Global"), $"AreaObj.SetLoadUniform({it.Name})");
            else CheckRet(_safeModel!.AreaObj.SetLoadUniform(it.Name, it.LoadPattern, val, dir, it.Replace, "Global"), $"AreaObj.SetLoadUniform({it.Name})");
        }
        RefreshView();
        return new { count = items.Count };
    }

    public object AssignFrameLoad(List<FrameLoadInput> items)
    {
        EnsureConnected();
        foreach (var it in items)
        {
            int myType = it.LoadType.Trim().Equals("moment", StringComparison.OrdinalIgnoreCase) ? 2 : 1;
            var (dir, negate) = ParseLoadDirection(it.Direction);
            double v1 = negate ? -it.Val1 : it.Val1;
            double v2 = negate ? -it.Val2 : it.Val2;
            if (IsEtabs) CheckRet(_etabsModel!.FrameObj.SetLoadDistributed(it.Name, it.LoadPattern, myType, dir, it.Dist1, it.Dist2, v1, v2, "Global", it.RelDist, it.Replace), $"FrameObj.SetLoadDistributed({it.Name})");
            else CheckRet(_safeModel!.FrameObj.SetLoadDistributed(it.Name, it.LoadPattern, myType, dir, it.Dist1, it.Dist2, v1, v2, "Global", it.RelDist, it.Replace), $"FrameObj.SetLoadDistributed({it.Name})");
        }
        RefreshView();
        return new { count = items.Count };
    }

    public object AssignPointLoad(List<PointLoadInput> items)
    {
        EnsureConnected();
        foreach (var it in items)
        {
            double[] vals = [it.Fx, it.Fy, it.Fz, it.Mx, it.My, it.Mz];
            if (IsEtabs) CheckRet(_etabsModel!.PointObj.SetLoadForce(it.Name, it.LoadPattern, ref vals, it.Replace, "Global"), $"PointObj.SetLoadForce({it.Name})");
            else CheckRet(_safeModel!.PointObj.SetLoadForce(it.Name, it.LoadPattern, ref vals, it.Replace, "Global"), $"PointObj.SetLoadForce({it.Name})");
        }
        RefreshView();
        return new { count = items.Count };
    }

    public object AssignDiaphragm(string name, bool semiRigid, string[]? areaNames, string? story)
    {
        EnsureConnected();
        if (IsEtabs) CheckRet(_etabsModel!.Diaphragm.SetDiaphragm(name, semiRigid), $"SetDiaphragm({name})");
        else CheckRet(_safeModel!.Diaphragm.SetDiaphragm(name, semiRigid), $"SetDiaphragm({name})");

        var targets = new List<string>();
        if (areaNames is { Length: > 0 })
        {
            targets.AddRange(areaNames);
        }
        else if (!string.IsNullOrWhiteSpace(story))
        {
            int n = 0;
            string[] names = [];
            if (IsEtabs) CheckRet(_etabsModel!.AreaObj.GetNameListOnStory(story, ref n, ref names), $"AreaObj.GetNameListOnStory({story})");
            else CheckRet(_safeModel!.AreaObj.GetNameListOnStory(story, ref n, ref names), $"AreaObj.GetNameListOnStory({story})");
            targets.AddRange(names ?? []);
        }
        else
        {
            throw new ArgumentException("Cần truyền 'areas' hoặc 'story' để gán diaphragm.");
        }

        foreach (var a in targets)
        {
            if (IsEtabs) CheckRet(_etabsModel!.AreaObj.SetDiaphragm(a, name), $"AreaObj.SetDiaphragm({a})");
            else CheckRet(_safeModel!.AreaObj.SetDiaphragm(a, name), $"AreaObj.SetDiaphragm({a})");
        }
        RefreshView();
        return new { name, semi_rigid = semiRigid, count = targets.Count, areas = targets };
    }

    public object DefineLoadCombo(
        List<ComboInput>? combos,
        string? preset,
        string? deadName,
        string? sdlName,
        string? liveName,
        string? windXName,
        string? windYName)
    {
        EnsureConnected();
        var list = combos ?? [];
        if (string.Equals(preset, "TCVN_2737_2023", StringComparison.OrdinalIgnoreCase))
        {
            string d = deadName ?? "Dead", s = sdlName ?? "SDL", l = liveName ?? "Live", wx = windXName ?? "WIND_X", wy = windYName ?? "WIND_Y";
            list =
            [
                new("COMB1_TTGH1", "LinearAdd", [new(d, 1.1), new(s, 1.2), new(l, 1.3)]),
                new("COMB2_GIO_X+", "LinearAdd", [new(d, 1.1), new(s, 1.2), new(l, 1.17), new(wx, 2.1)]),
                new("COMB3_GIO_X-", "LinearAdd", [new(d, 1.1), new(s, 1.2), new(l, 1.17), new(wx, -2.1)]),
                new("COMB4_GIO_Y+", "LinearAdd", [new(d, 1.1), new(s, 1.2), new(l, 1.17), new(wy, 2.1)]),
                new("COMB5_GIO_Y-", "LinearAdd", [new(d, 1.1), new(s, 1.2), new(l, 1.17), new(wy, -2.1)]),
                new("COMB_SLS", "LinearAdd", [new(d, 1.0), new(s, 1.0), new(l, 1.0)]),
                new("ENV_ULS", "Envelope", [new("COMB1_TTGH1", 1.0, "LoadCombo"), new("COMB2_GIO_X+", 1.0, "LoadCombo"), new("COMB3_GIO_X-", 1.0, "LoadCombo"), new("COMB4_GIO_Y+", 1.0, "LoadCombo"), new("COMB5_GIO_Y-", 1.0, "LoadCombo")])
            ];
        }
        else if (string.Equals(preset, "PT_EC2_TCVN", StringComparison.OrdinalIgnoreCase))
        {
            string d = deadName ?? "Dead", s = sdlName ?? "SDL", l = liveName ?? "Live";
            list =
            [
                new("TRANSFER", "LinearAdd", [new(d, 1.0), new("PT_Init", 1.0)]),
                new("SLS_CHAR", "LinearAdd", [new(d, 1.0), new(s, 1.0), new(l, 1.0), new("PT_Final", 1.0)]),
                new("SLS_FREQ", "LinearAdd", [new(d, 1.0), new(s, 1.0), new(l, 0.5), new("PT_Final", 1.0)]),
                new("SLS_QP", "LinearAdd", [new(d, 1.0), new(s, 1.0), new(l, 0.3), new("PT_Final", 1.0)]),
                new("ULS_PT", "LinearAdd", [new(d, 1.15), new(s, 1.2), new(l, 1.3), new("Hyperstatic", 1.0)])
            ];
        }

        else if (string.Equals(preset, "TEMPLATE_C2_TCVN_2023", StringComparison.OrdinalIgnoreCase))
        {
            var ulsList = new List<ComboInput>
            {
                new("ULS1",  "LinearAdd", [new("G", 1.0), new("QL", 1.0), new("Qt", 1.0)]),
                new("ULS2",  "LinearAdd", [new("G", 1.0), new("QL", 1.0), new("WX", 1.0)]),
                new("ULS3",  "LinearAdd", [new("G", 1.0), new("QL", 1.0), new("WX", -1.0)]),
                new("ULS4",  "LinearAdd", [new("G", 1.0), new("QL", 1.0), new("WY", 1.0)]),
                new("ULS5",  "LinearAdd", [new("G", 1.0), new("QL", 1.0), new("WY", -1.0)]),
                new("ULS6",  "LinearAdd", [new("G", 1.0), new("QL", 1.0), new("Qt", 1.0), new("WX", 0.9)]),
                new("ULS7",  "LinearAdd", [new("G", 1.0), new("QL", 1.0), new("Qt", 1.0), new("WX", -0.9)]),
                new("ULS8",  "LinearAdd", [new("G", 1.0), new("QL", 1.0), new("Qt", 1.0), new("WY", 0.9)]),
                new("ULS9",  "LinearAdd", [new("G", 1.0), new("QL", 1.0), new("Qt", 1.0), new("WY", -0.9)]),
                new("ULS10", "LinearAdd", [new("G", 1.0), new("QL", 1.0), new("Qt", 0.9), new("WX", 1.0)]),
                new("ULS11", "LinearAdd", [new("G", 1.0), new("QL", 1.0), new("Qt", 0.9), new("WX", -1.0)]),
                new("ULS12", "LinearAdd", [new("G", 1.0), new("QL", 1.0), new("Qt", 0.9), new("WY", 1.0)]),
                new("ULS13", "LinearAdd", [new("G", 1.0), new("QL", 1.0), new("Qt", 0.9), new("WY", -1.0)]),
                new("ULS14", "LinearAdd", [new("G", 0.9), new("WX", 1.0)]),
                new("ULS15", "LinearAdd", [new("G", 0.9), new("WX", -1.0)]),
                new("ULS16", "LinearAdd", [new("G", 0.9), new("WY", 1.0)]),
                new("ULS17", "LinearAdd", [new("G", 0.9), new("WY", -1.0)]),
                new("ULS_T1", "LinearAdd", [new("G", 1.0), new("QL", 1.0), new("Qt", 0.9), new("WXT+", 1.0)]),
                new("ULS_T2", "LinearAdd", [new("G", 1.0), new("QL", 1.0), new("Qt", 0.9), new("WXT-", 1.0)]),
                new("ULS_T3", "LinearAdd", [new("G", 1.0), new("QL", 1.0), new("Qt", 0.9), new("WXT+", -1.0)]),
                new("ULS_T4", "LinearAdd", [new("G", 1.0), new("QL", 1.0), new("Qt", 0.9), new("WXT-", -1.0)]),
                new("ULS_T5", "LinearAdd", [new("G", 1.0), new("QL", 1.0), new("Qt", 0.9), new("WYT+", 1.0)]),
                new("ULS_T6", "LinearAdd", [new("G", 1.0), new("QL", 1.0), new("Qt", 0.9), new("WYT-", 1.0)]),
                new("ULS_T7", "LinearAdd", [new("G", 1.0), new("QL", 1.0), new("Qt", 0.9), new("WYT+", -1.0)]),
                new("ULS_T8", "LinearAdd", [new("G", 1.0), new("QL", 1.0), new("Qt", 0.9), new("WYT-", -1.0)]),
                new("ULS_XY1", "LinearAdd", [new("G", 1.0), new("QL", 1.0), new("Qt", 0.9), new("WXY1", 1.0)]),
                new("ULS_XY2", "LinearAdd", [new("G", 1.0), new("QL", 1.0), new("Qt", 0.9), new("WXY2", 1.0)]),
                new("ULS_XY3", "LinearAdd", [new("G", 1.0), new("QL", 1.0), new("Qt", 0.9), new("WXY3", 1.0)]),
                new("ULS_XY4", "LinearAdd", [new("G", 1.0), new("QL", 1.0), new("Qt", 0.9), new("WXY4", 1.0)]),
                new("ULS_XYT1", "LinearAdd", [new("G", 1.0), new("QL", 1.0), new("Qt", 0.9), new("WXYT1", 1.0)]),
                new("ULS_XYT2", "LinearAdd", [new("G", 1.0), new("QL", 1.0), new("Qt", 0.9), new("WXYT2", 1.0)]),
                new("ULS_XYT3", "LinearAdd", [new("G", 1.0), new("QL", 1.0), new("Qt", 0.9), new("WXYT3", 1.0)]),
                new("ULS_XYT4", "LinearAdd", [new("G", 1.0), new("QL", 1.0), new("Qt", 0.9), new("WXYT4", 1.0)]),
            };
            var slsList = new List<ComboInput>
            {
                new("SLS_Total", "LinearAdd", [new("Gk", 1.0), new("QLk", 1.0), new("Qtk", 1.0)]),
                new("SLS_Long",  "LinearAdd", [new("Gk", 1.0), new("QLk", 1.0), new("Qtk-L", 1.0)]),
                new("SLS_WX",    "LinearAdd", [new("WXk", 1.0)]),
                new("SLS_WY",    "LinearAdd", [new("WYk", 1.0)]),
                new("SLS_WXT",   "LinearAdd", [new("WXk", 0.75), new("MTXk", 0.75)]),
                new("SLS_WYT",   "LinearAdd", [new("WYk", 0.75), new("MTYk", 0.75)]),
            };
            list =
            [
                .. ulsList,
                .. slsList,
                new("ULS ENV", "Envelope", ulsList.Select(u => new ComboItemInput(u.Name, 1.0, "LoadCombo")).ToList())
            ];
        }

        var created = new List<string>();
        foreach (var c in list)
        {
            int cType = c.Type.Trim().ToLowerInvariant() switch
            {
                "envelope" => 1,
                "absadd" or "abs_add" => 2,
                "srss" => 3,
                "rangeadd" or "range_add" => 4,
                _ => 0
            };

            // Delete existing combo first so re-running never duplicates items
            if (IsEtabs) _etabsModel!.RespCombo.Delete(c.Name);
            else _safeModel!.RespCombo.Delete(c.Name);

            if (IsEtabs) CheckRet(_etabsModel!.RespCombo.Add(c.Name, cType), $"RespCombo.Add({c.Name})");
            else CheckRet(_safeModel!.RespCombo.Add(c.Name, cType), $"RespCombo.Add({c.Name})");

            foreach (var it in c.Items)
            {
                bool isCombo = string.Equals(it.ItemType, "LoadCombo", StringComparison.OrdinalIgnoreCase);
                if (IsEtabs)
                {
                    var ct = isCombo ? ETABSv1.eCNameType.LoadCombo : ETABSv1.eCNameType.LoadCase;
                    CheckRet(_etabsModel!.RespCombo.SetCaseList(c.Name, ref ct, it.Name, it.Sf), $"RespCombo.SetCaseList({c.Name})");
                }
                else
                {
                    var ct = isCombo ? SAFEv1.eCNameType.LoadCombo : SAFEv1.eCNameType.LoadCase;
                    CheckRet(_safeModel!.RespCombo.SetCaseList(c.Name, ref ct, it.Name, it.Sf), $"RespCombo.SetCaseList({c.Name})");
                }
            }
            created.Add(c.Name);
        }
        return new { count = created.Count, combos = created };
    }

    public object RunConcreteDesign(string action, string? codeName, string[]? strengthCombos = null)
    {
        EnsureConnected();
        if (!IsEtabs)
            throw new NotSupportedException("csi_run_concrete_design hiện chỉ hỗ trợ ETABS.");

        switch (action.Trim().ToLowerInvariant())
        {
            case "set_code":
                if (string.IsNullOrWhiteSpace(codeName))
                    throw new ArgumentException("Cần truyền 'code' khi action='set_code'.");
                CheckRet(_etabsModel!.DesignConcrete.SetCode(codeName), "DesignConcrete.SetCode");
                return new { action = "set_code", code = codeName };
            case "set_combos":
                if (strengthCombos is not { Length: > 0 })
                    throw new ArgumentException("Cần truyền 'strength_combos' khi action='set_combos'.");
                foreach (var cb in strengthCombos)
                    CheckRet(_etabsModel!.DesignConcrete.SetComboStrength(cb, true), $"DesignConcrete.SetComboStrength({cb})");
                return new { action = "set_combos", count = strengthCombos.Length, combos = strengthCombos };
            case "run":
                if (!string.IsNullOrWhiteSpace(codeName))
                    CheckRet(_etabsModel!.DesignConcrete.SetCode(codeName), "DesignConcrete.SetCode");
                if (strengthCombos is { Length: > 0 })
                {
                    foreach (var cb in strengthCombos)
                        CheckRet(_etabsModel!.DesignConcrete.SetComboStrength(cb, true), $"DesignConcrete.SetComboStrength({cb})");
                }
                CheckRet(_etabsModel!.DesignConcrete.StartDesign(), "DesignConcrete.StartDesign");
                break;
            case "status":
                break;
            default:
                throw new ArgumentException("action phải là 'run', 'status', 'set_code', hoặc 'set_combos'.");
        }

        string currentCode = "";
        _etabsModel!.DesignConcrete.GetCode(ref currentCode);
        bool resultsAvailable = _etabsModel.DesignConcrete.GetResultsAvailable();
        return new
        {
            action = action.Trim().ToLowerInvariant(),
            code = currentCode,
            results_available = resultsAvailable
        };
    }

    public object RunAnalysis(string action)
    {
        EnsureConnected();
        switch (action.Trim().ToLowerInvariant())
        {
            case "run":
                var curFile = (GetModelFilePath() ?? "").Trim();
                if (string.IsNullOrWhiteSpace(curFile) || curFile.Contains("Untitled", StringComparison.OrdinalIgnoreCase))
                    throw new InvalidOperationException("Mô hình chưa được lưu file (.edb/.fdb). Hãy gọi csi_file_action(action='save', path=...) trước khi chạy csi_run_analysis.");
                if (IsEtabs) CheckRet(_etabsModel!.Analyze.RunAnalysis(), "RunAnalysis");
                else CheckRet(_safeModel!.Analyze.RunAnalysis(), "RunAnalysis");
                return new { action = "run", is_locked = GetModelIsLocked() };
            case "unlock":
                if (IsEtabs) CheckRet(_etabsModel!.SetModelIsLocked(false), "SetModelIsLocked");
                else CheckRet(_safeModel!.SetModelIsLocked(false), "SetModelIsLocked");
                return new { action = "unlock", is_locked = GetModelIsLocked() };
            case "status":
                return new { action = "status", is_locked = GetModelIsLocked() };
            default:
                throw new ArgumentException("action phải là 'run', 'unlock', hoặc 'status'.");
        }
    }

    public object GetTable(string tableKey, string? group, string[]? fields, int limit, string? exportCsvPath, string[]? outputCases = null)
    {
        EnsureConnected();
        SelectOutputCasesAndCombos(outputCases);
        string[] fieldList = fields is { Length: > 0 } ? fields : [];
        int ver = 0, numRec = 0;
        string[] included = [], data = [];
        int ret = IsEtabs
            ? _etabsModel!.DatabaseTables.GetTableForDisplayArray(tableKey, ref fieldList, group ?? "All", ref ver, ref included, ref numRec, ref data)
            : _safeModel!.DatabaseTables.GetTableForDisplayArray(tableKey, ref fieldList, group ?? "All", ref ver, ref included, ref numRec, ref data);
        CheckRet(ret, $"GetTableForDisplayArray({tableKey})");

        int cols = included.Length;
        var rows = new List<Dictionary<string, string?>>();
        int maxRows = Math.Min(numRec, limit > 0 ? limit : 100);

        for (int r = 0; r < maxRows; r++)
        {
            var dict = new Dictionary<string, string?>(cols);
            for (int c = 0; c < cols; c++)
                dict[included[c]] = data[r * cols + c];
            rows.Add(dict);
        }

        if (!string.IsNullOrWhiteSpace(exportCsvPath))
        {
            var dir = Path.GetDirectoryName(exportCsvPath);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            using var sw = new StreamWriter(exportCsvPath, false, new UTF8Encoding(true));
            sw.WriteLine(string.Join(",", included.Select(EscapeCsv)));
            for (int r = 0; r < numRec; r++)
            {
                var line = Enumerable.Range(0, cols).Select(c => EscapeCsv(data[r * cols + c] ?? ""));
                sw.WriteLine(string.Join(",", line));
            }
        }

        return new
        {
            table_key = tableKey,
            total_records = numRec,
            returned_records = rows.Count,
            fields = included,
            exported_csv = exportCsvPath,
            rows
        };
    }

    public object SetTable(string tableKey, string[] fields, List<string[]> rows, string mode = "replace", string? mergeKey = null, bool allowUnsafe = false)
    {
        EnsureConnected();
        if (!allowUnsafe && tableKey.Trim().Equals("Load Combination Definitions", StringComparison.OrdinalIgnoreCase))
        {
            throw new InvalidOperationException(
                "Đã chặn ghi trực tiếp bảng 'Load Combination Definitions' để tránh hộp thoại modal làm treo ETABS 23. " +
                "Hãy dùng tool 'csi_define_load_combo' (hỗ trợ item_type='LoadCombo' cho tổ hợp Bao). " +
                "Chỉ truyền allow_unsafe=true khi thật sự cần thiết.");
        }

        List<string[]> finalRows = rows;
        if (string.Equals(mode, "merge", StringComparison.OrdinalIgnoreCase))
        {
            string keyCol = string.IsNullOrWhiteSpace(mergeKey) ? fields[0] : mergeKey;
            int keyIdx = Array.FindIndex(fields, f => f.Equals(keyCol, StringComparison.OrdinalIgnoreCase));
            var newKeys = keyIdx >= 0
                ? new HashSet<string>(rows.Select(r => keyIdx < r.Length ? r[keyIdx] : ""), StringComparer.OrdinalIgnoreCase)
                : new HashSet<string>(StringComparer.OrdinalIgnoreCase);

            var merged = new List<string[]>();
            try
            {
                int ev = 0, en = 0;
                string[] erf = [], eif = [], ed = [];
                int eret = IsEtabs
                    ? _etabsModel!.DatabaseTables.GetTableForDisplayArray(tableKey, ref erf, "All", ref ev, ref eif, ref en, ref ed)
                    : _safeModel!.DatabaseTables.GetTableForDisplayArray(tableKey, ref erf, "All", ref ev, ref eif, ref en, ref ed);
                if (eret == 0 && eif.Length > 0 && en > 0)
                {
                    int ek = Array.FindIndex(eif, f => f.Equals(keyCol, StringComparison.OrdinalIgnoreCase));
                    for (int r = 0; r < en; r++)
                    {
                        string kVal = ek >= 0 ? (ed[r * eif.Length + ek] ?? "") : "";
                        if (!string.IsNullOrEmpty(kVal) && newKeys.Contains(kVal))
                            continue;
                        var mapped = new string[fields.Length];
                        for (int c = 0; c < fields.Length; c++)
                        {
                            int srcIdx = Array.FindIndex(eif, f => f.Equals(fields[c], StringComparison.OrdinalIgnoreCase));
                            mapped[c] = srcIdx >= 0 ? (ed[r * eif.Length + srcIdx] ?? "") : "";
                        }
                        merged.Add(mapped);
                    }
                }
            }
            catch { }
            merged.AddRange(rows);
            finalRows = merged;
        }

        int ver = 1;
        int cols = fields.Length;
        var flat = new string[finalRows.Count * cols];
        for (int r = 0; r < finalRows.Count; r++)
        {
            if (finalRows[r].Length != cols)
                throw new ArgumentException($"Dòng {r} có {finalRows[r].Length} cột, không khớp {cols} cột của fields.");
            for (int c = 0; c < cols; c++)
                flat[r * cols + c] = finalRows[r][c];
        }

        int ret = IsEtabs
            ? _etabsModel!.DatabaseTables.SetTableForEditingArray(tableKey, ref ver, ref fields, finalRows.Count, ref flat)
            : _safeModel!.DatabaseTables.SetTableForEditingArray(tableKey, ref ver, ref fields, finalRows.Count, ref flat);
        CheckRet(ret, $"SetTableForEditingArray({tableKey})");

        int fatal = 0, err = 0, warn = 0, info = 0;
        string log = "";
        int retApply = IsEtabs
            ? _etabsModel!.DatabaseTables.ApplyEditedTables(true, ref fatal, ref err, ref warn, ref info, ref log)
            : _safeModel!.DatabaseTables.ApplyEditedTables(true, ref fatal, ref err, ref warn, ref info, ref log);
        CheckRet(retApply, $"ApplyEditedTables({tableKey})");

        return new { table_key = tableKey, mode, records_applied = finalRows.Count, fatal, errors = err, warnings = warn, log };
    }

    public object FileAction(string action, string path)
    {
        EnsureConnected();
        switch (action.Trim().ToLowerInvariant())
        {
            case "open":
            case "import":
                if (IsEtabs) CheckRet(_etabsModel!.File.OpenFile(path), "OpenFile");
                else CheckRet(_safeModel!.File.OpenFile(path), "OpenFile");
                return new { action = action.Trim().ToLowerInvariant(), path };
            case "save":
                if (IsEtabs) CheckRet(_etabsModel!.File.Save(path), "Save");
                else CheckRet(_safeModel!.File.Save(path), "Save");
                return new { action = "save", path };
            case "new_blank":
                if (IsEtabs)
                {
                    CheckRet(_etabsModel!.InitializeNewModel(ETABSv1.eUnits.kN_m_C), "InitializeNewModel");
                    CheckRet(_etabsModel.File.NewBlank(), "NewBlank");
                }
                else
                {
                    CheckRet(_safeModel!.InitializeNewModel(SAFEv1.eUnits.kN_m_C), "InitializeNewModel");
                    CheckRet(_safeModel.File.NewBlank(), "NewBlank");
                }
                return new { action = "new_blank" };
            default:
                throw new ArgumentException("action phải là 'open', 'import', 'save', hoặc 'new_blank'.");
        }
    }

    private void RefreshView()
    {
        if (IsEtabs) _etabsModel!.View.RefreshView(0, false);
        else if (IsSafe) _safeModel!.View.RefreshView(0, false);
    }

    private static string EscapeCsv(string s) =>
        s.Contains(',') || s.Contains('"') || s.Contains('\n')
            ? $"\"{s.Replace("\"", "\"\"")}\""
            : s;
}

public sealed record GridLineInput(string Id, double Coord);
public sealed record StoryInput(string Name, double Height, bool IsMaster = false, string? SimilarTo = null);
public sealed record FrameInput(double X1, double Y1, double Z1, double X2, double Y2, double Z2, string Section, string? Label = null);
public sealed record AreaInput(List<double[]> Points, string Section, string? Label = null);
public sealed record AreaLoadInput(string Name, string LoadPattern, double Value, string Direction = "Gravity", bool Replace = true);
public sealed record FrameLoadInput(string Name, string LoadPattern, double Val1, double Val2, string Direction = "Gravity", string LoadType = "Force", double Dist1 = 0.0, double Dist2 = 1.0, bool RelDist = true, bool Replace = true);
public sealed record PointLoadInput(string Name, string LoadPattern, double Fx = 0, double Fy = 0, double Fz = 0, double Mx = 0, double My = 0, double Mz = 0, bool Replace = true);
public sealed record ComboItemInput(string Name, double Sf, string ItemType = "LoadCase");
public sealed record ComboInput(string Name, string Type, List<ComboItemInput> Items);
