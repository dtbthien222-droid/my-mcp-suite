using System.Globalization;

namespace CsiMcp;

public sealed partial class CsiClient
{
    // =========================================================================
    // V2 Tool 1: csi_assign_modifiers
    // Modifiers (presets TCVN/ACI or custom), Releases, End Length Offset & Insertion Point
    // Supports explicit target list OR filtering by object_type + section + story
    // =========================================================================
    public object AssignModifiers(
        string objectType,
        string? preset,
        string[]? targets,
        string? section,
        string? story,
        double[]? modifiers,
        bool[]? releaseI,
        bool[]? releaseJ,
        bool? autoOffset,
        double? offsetLen1,
        double? offsetLen2,
        double? rigidZone,
        int? cardinalPoint,
        bool? mirror2,
        bool? stiffTransform)
    {
        EnsureConnected();
        var ot = (objectType ?? "frame").Trim().ToLowerInvariant();
        if (ot is not ("frame" or "area"))
            throw new ArgumentException("object_type phải là 'frame' hoặc 'area'.");

        // Resolve target list if not explicitly provided
        var resolved = new List<string>();
        if (targets is { Length: > 0 })
        {
            resolved.AddRange(targets.Where(x => !string.IsNullOrWhiteSpace(x)));
        }
        else
        {
            int n = 0; string[] names = [];
            if (ot == "frame")
            {
                if (!string.IsNullOrWhiteSpace(story))
                {
                    if (IsEtabs) _etabsModel!.FrameObj.GetNameListOnStory(story, ref n, ref names);
                    else _safeModel!.FrameObj.GetNameListOnStory(story, ref n, ref names);
                }
                else
                {
                    if (IsEtabs) _etabsModel!.FrameObj.GetNameList(ref n, ref names);
                    else _safeModel!.FrameObj.GetNameList(ref n, ref names);
                }
                foreach (var nm in names ?? [])
                {
                    if (string.IsNullOrWhiteSpace(section)) { resolved.Add(nm); continue; }
                    string prop = "", sa = "";
                    if (IsEtabs) _etabsModel!.FrameObj.GetSection(nm, ref prop, ref sa);
                    else _safeModel!.FrameObj.GetSection(nm, ref prop, ref sa);
                    if (prop.Equals(section, StringComparison.OrdinalIgnoreCase)) resolved.Add(nm);
                }
            }
            else
            {
                if (!string.IsNullOrWhiteSpace(story))
                {
                    if (IsEtabs) _etabsModel!.AreaObj.GetNameListOnStory(story, ref n, ref names);
                    else _safeModel!.AreaObj.GetNameListOnStory(story, ref n, ref names);
                }
                else
                {
                    if (IsEtabs) _etabsModel!.AreaObj.GetNameList(ref n, ref names);
                    else _safeModel!.AreaObj.GetNameList(ref n, ref names);
                }
                foreach (var nm in names ?? [])
                {
                    if (string.IsNullOrWhiteSpace(section)) { resolved.Add(nm); continue; }
                    string prop = "";
                    if (IsEtabs) _etabsModel!.AreaObj.GetProperty(nm, ref prop);
                    else _safeModel!.AreaObj.GetProperty(nm, ref prop);
                    if (prop.Equals(section, StringComparison.OrdinalIgnoreCase)) resolved.Add(nm);
                }
            }
        }

        if (resolved.Count == 0)
            return new { object_type = ot, matched = 0, applied = 0, message = "Không tìm thấy phần tử khớp điều kiện lọc." };

        double[]? modToApply = modifiers;
        if (!string.IsNullOrWhiteSpace(preset))
        {
            modToApply = preset.Trim().ToUpperInvariant() switch
            {
                "TCVN_BEAM" or "ACI_BEAM" => [1, 1, 1, 0.35, 0.35, 0.35, 1, 1],
                "TCVN_COLUMN" or "ACI_COLUMN" => [1, 1, 1, 1, 0.70, 0.70, 1, 1],
                "TCVN_WALL_UNCRACKED" => [0.70, 0.70, 0.70, 0.70, 0.70, 0.70, 1, 1, 1, 1],
                "TCVN_WALL_CRACKED" => [0.35, 0.35, 0.35, 0.35, 0.35, 0.35, 1, 1, 1, 1],
                "TCVN_SLAB" or "ACI_SLAB" => [1, 1, 1, 0.25, 0.25, 0.25, 1, 1, 1, 1],
                "RESET" => ot == "frame" ? [1, 1, 1, 1, 1, 1, 1, 1] : [1, 1, 1, 1, 1, 1, 1, 1, 1, 1],
                _ => throw new ArgumentException($"preset '{preset}' không hỗ trợ. Dùng: TCVN_BEAM, TCVN_COLUMN, TCVN_WALL_UNCRACKED, TCVN_WALL_CRACKED, TCVN_SLAB, RESET.")
            };
        }

        var ops = new List<string>();
        if (modToApply is { Length: > 0 })
        {
            if (ot == "frame")
            {
                double[] fm = modToApply.Length >= 8 ? modToApply[..8] : [.. modToApply, .. Enumerable.Repeat(1.0, 8 - modToApply.Length)];
                foreach (var nm in resolved)
                {
                    if (IsEtabs) CheckRet(_etabsModel!.FrameObj.SetModifiers(nm, ref fm, ETABSv1.eItemType.Objects), $"Frame.SetModifiers({nm})");
                    else CheckRet(_safeModel!.FrameObj.SetModifiers(nm, ref fm, SAFEv1.eItemType.Objects), $"Frame.SetModifiers({nm})");
                }
                ops.Add("modifiers");
            }
            else
            {
                double[] am = modToApply.Length >= 10 ? modToApply[..10] : [.. modToApply, .. Enumerable.Repeat(1.0, 10 - modToApply.Length)];
                foreach (var nm in resolved)
                {
                    if (IsEtabs) CheckRet(_etabsModel!.AreaObj.SetModifiers(nm, ref am, ETABSv1.eItemType.Objects), $"Area.SetModifiers({nm})");
                    else CheckRet(_safeModel!.AreaObj.SetModifiers(nm, ref am, SAFEv1.eItemType.Objects), $"Area.SetModifiers({nm})");
                }
                ops.Add("modifiers");
            }
        }

        if (ot == "frame" && (releaseI is not null || releaseJ is not null))
        {
            bool[] ii = releaseI is { Length: >= 6 } ? releaseI[..6] : [false, false, false, false, false, false];
            bool[] jj = releaseJ is { Length: >= 6 } ? releaseJ[..6] : [false, false, false, false, false, false];
            double[] sv = new double[6], ev = new double[6];
            foreach (var nm in resolved)
            {
                if (IsEtabs) CheckRet(_etabsModel!.FrameObj.SetReleases(nm, ref ii, ref jj, ref sv, ref ev, ETABSv1.eItemType.Objects), $"SetReleases({nm})");
                else CheckRet(_safeModel!.FrameObj.SetReleases(nm, ref ii, ref jj, ref sv, ref ev, SAFEv1.eItemType.Objects), $"SetReleases({nm})");
            }
            ops.Add("releases");
        }

        if (ot == "frame" && (autoOffset.HasValue || rigidZone.HasValue || offsetLen1.HasValue || offsetLen2.HasValue))
        {
            bool ao = autoOffset ?? true;
            double l1 = offsetLen1 ?? 0, l2 = offsetLen2 ?? 0, rz = rigidZone ?? 0.5;
            foreach (var nm in resolved)
            {
                if (IsEtabs) CheckRet(_etabsModel!.FrameObj.SetEndLengthOffset(nm, ao, l1, l2, rz, ETABSv1.eItemType.Objects), $"SetEndLengthOffset({nm})");
                else CheckRet(_safeModel!.FrameObj.SetEndLengthOffset(nm, ao, l1, l2, rz, SAFEv1.eItemType.Objects), $"SetEndLengthOffset({nm})");
            }
            ops.Add("rigid_zone");
        }

        if (ot == "frame" && cardinalPoint.HasValue)
        {
            double[] zOff = [0, 0, 0];
            bool m2 = mirror2 ?? false;
            bool st = stiffTransform ?? false;
            foreach (var nm in resolved)
            {
                if (IsEtabs) CheckRet(_etabsModel!.FrameObj.SetInsertionPoint(nm, cardinalPoint.Value, m2, st, ref zOff, ref zOff, "Local", ETABSv1.eItemType.Objects), $"SetInsertionPoint({nm})");
                else CheckRet(_safeModel!.FrameObj.SetInsertionPoint(nm, cardinalPoint.Value, m2, st, ref zOff, ref zOff, "Local", SAFEv1.eItemType.Objects), $"SetInsertionPoint({nm})");
            }
            ops.Add("insertion_point");
        }

        RefreshView();
        return new
        {
            object_type = ot,
            preset,
            matched = resolved.Count,
            operations = ops,
            modifiers = modToApply
        };
    }

    // =========================================================================
    // V2 Tool 2: csi_modify_objects
    // Delete objects/definitions, bulk set_section, or clear_loads
    // =========================================================================
    public object ModifyObjects(
        string action,
        string objectType,
        string[]? targets,
        string? oldSection,
        string? newSection,
        string? story,
        string? loadPattern)
    {
        EnsureConnected();
        var act = action.Trim().ToLowerInvariant();
        var ot = (objectType ?? "frame").Trim().ToLowerInvariant();

        List<string> ResolveTargets()
        {
            if (targets is { Length: > 0 }) return targets.Where(x => !string.IsNullOrWhiteSpace(x)).ToList();
            var list = new List<string>();
            if (ot is not ("frame" or "area")) return list;
            int n = 0; string[] names = [];
            if (ot == "frame")
            {
                if (!string.IsNullOrWhiteSpace(story))
                {
                    if (IsEtabs) _etabsModel!.FrameObj.GetNameListOnStory(story, ref n, ref names);
                    else _safeModel!.FrameObj.GetNameListOnStory(story, ref n, ref names);
                }
                else
                {
                    if (IsEtabs) _etabsModel!.FrameObj.GetNameList(ref n, ref names);
                    else _safeModel!.FrameObj.GetNameList(ref n, ref names);
                }
                foreach (var nm in names ?? [])
                {
                    if (string.IsNullOrWhiteSpace(oldSection)) { list.Add(nm); continue; }
                    string p = "", sa = "";
                    if (IsEtabs) _etabsModel!.FrameObj.GetSection(nm, ref p, ref sa);
                    else _safeModel!.FrameObj.GetSection(nm, ref p, ref sa);
                    if (p.Equals(oldSection, StringComparison.OrdinalIgnoreCase)) list.Add(nm);
                }
            }
            else
            {
                if (!string.IsNullOrWhiteSpace(story))
                {
                    if (IsEtabs) _etabsModel!.AreaObj.GetNameListOnStory(story, ref n, ref names);
                    else _safeModel!.AreaObj.GetNameListOnStory(story, ref n, ref names);
                }
                else
                {
                    if (IsEtabs) _etabsModel!.AreaObj.GetNameList(ref n, ref names);
                    else _safeModel!.AreaObj.GetNameList(ref n, ref names);
                }
                foreach (var nm in names ?? [])
                {
                    if (string.IsNullOrWhiteSpace(oldSection)) { list.Add(nm); continue; }
                    string p = "";
                    if (IsEtabs) _etabsModel!.AreaObj.GetProperty(nm, ref p);
                    else _safeModel!.AreaObj.GetProperty(nm, ref p);
                    if (p.Equals(oldSection, StringComparison.OrdinalIgnoreCase)) list.Add(nm);
                }
            }
            return list;
        }

        if (act == "delete")
        {
            var tList = ResolveTargets();
            if (tList.Count == 0 && targets is { Length: > 0 }) tList = targets.ToList();
            int deleted = 0;
            var errors = new List<string>();
            foreach (var nm in tList)
            {
                try
                {
                    if (ot == "load_pattern")
                    {
                        try
                        {
                            if (IsEtabs) _etabsModel!.LoadCases.Delete(nm);
                            else _safeModel!.LoadCases.Delete(nm);
                        }
                        catch { }
                    }
                    int ret = ot switch
                    {
                        "frame" => IsEtabs ? _etabsModel!.FrameObj.Delete(nm, ETABSv1.eItemType.Objects) : _safeModel!.FrameObj.Delete(nm, SAFEv1.eItemType.Objects),
                        "area" => IsEtabs ? _etabsModel!.AreaObj.Delete(nm, ETABSv1.eItemType.Objects) : _safeModel!.AreaObj.Delete(nm, SAFEv1.eItemType.Objects),
                        "point" => IsEtabs ? _etabsModel!.PointObj.DeleteSpecialPoint(nm, ETABSv1.eItemType.Objects) : _safeModel!.PointObj.DeleteSpecialPoint(nm, SAFEv1.eItemType.Objects),
                        "load_pattern" => IsEtabs ? _etabsModel!.LoadPatterns.Delete(nm) : _safeModel!.LoadPatterns.Delete(nm),
                        "load_case" => IsEtabs ? _etabsModel!.LoadCases.Delete(nm) : _safeModel!.LoadCases.Delete(nm),
                        "load_combo" => IsEtabs ? _etabsModel!.RespCombo.Delete(nm) : _safeModel!.RespCombo.Delete(nm),
                        "group" => IsEtabs ? _etabsModel!.GroupDef.Delete(nm) : _safeModel!.GroupDef.Delete(nm),
                        _ => throw new ArgumentException($"object_type '{ot}' không hỗ trợ delete.")
                    };
                    if (ret == 0) deleted++;
                    else errors.Add($"{nm}: ret={ret}");
                }
                catch (Exception ex) { errors.Add($"{nm}: {ex.Message}"); }
            }
            RefreshView();
            return new { action = act, object_type = ot, requested = tList.Count, deleted, errors };
        }

        if (act == "set_section")
        {
            if (string.IsNullOrWhiteSpace(newSection))
                throw new ArgumentException("Cần truyền 'new_section' khi action='set_section'.");
            var tList = ResolveTargets();
            foreach (var nm in tList)
            {
                if (ot == "frame")
                {
                    if (IsEtabs) CheckRet(_etabsModel!.FrameObj.SetSection(nm, newSection, ETABSv1.eItemType.Objects, 0, 0), $"Frame.SetSection({nm})");
                    else CheckRet(_safeModel!.FrameObj.SetSection(nm, newSection, SAFEv1.eItemType.Objects, 0, 0), $"Frame.SetSection({nm})");
                }
                else if (ot == "area")
                {
                    if (IsEtabs) CheckRet(_etabsModel!.AreaObj.SetProperty(nm, newSection, ETABSv1.eItemType.Objects), $"Area.SetProperty({nm})");
                    else CheckRet(_safeModel!.AreaObj.SetProperty(nm, newSection, SAFEv1.eItemType.Objects), $"Area.SetProperty({nm})");
                }
                else throw new ArgumentException("set_section chỉ hỗ trợ object_type='frame' hoặc 'area'.");
            }
            RefreshView();
            return new { action = act, object_type = ot, updated = tList.Count, new_section = newSection };
        }

        if (act == "clear_loads")
        {
            if (string.IsNullOrWhiteSpace(loadPattern))
                throw new ArgumentException("Cần truyền 'load_pattern' khi action='clear_loads'.");
            var tList = ResolveTargets();
            if (tList.Count == 0 && ot == "point")
            {
                int np = 0; string[] pNames = [];
                if (IsEtabs) _etabsModel!.PointObj.GetNameList(ref np, ref pNames);
                else _safeModel!.PointObj.GetNameList(ref np, ref pNames);
                tList = (pNames ?? []).ToList();
            }
            int cleared = 0;
            foreach (var nm in tList)
            {
                int ret = ot switch
                {
                    "frame" => IsEtabs ? _etabsModel!.FrameObj.DeleteLoadDistributed(nm, loadPattern, ETABSv1.eItemType.Objects) : _safeModel!.FrameObj.DeleteLoadDistributed(nm, loadPattern, SAFEv1.eItemType.Objects),
                    "area" => IsEtabs ? _etabsModel!.AreaObj.DeleteLoadUniform(nm, loadPattern, ETABSv1.eItemType.Objects) : _safeModel!.AreaObj.DeleteLoadUniform(nm, loadPattern, SAFEv1.eItemType.Objects),
                    "point" => IsEtabs ? _etabsModel!.PointObj.DeleteLoadForce(nm, loadPattern, ETABSv1.eItemType.Objects) : _safeModel!.PointObj.DeleteLoadForce(nm, loadPattern, SAFEv1.eItemType.Objects),
                    _ => throw new ArgumentException("clear_loads chỉ hỗ trợ frame, area hoặc point.")
                };
                if (ret == 0) cleared++;
            }
            RefreshView();
            return new { action = act, object_type = ot, load_pattern = loadPattern, checked_count = tList.Count, cleared };
        }

        throw new ArgumentException("action phải là delete, set_section, hoặc clear_loads.");
    }

    // =========================================================================
    // V2 Tool 3: csi_apply_tcvn_wind
    // Exact TCVN 2737:2023 Wind Engineering + optional TEMPLATE_C2_TCVN_2023 setup
    // Supports mode="diaphragm" OR mode="perimeter_beams", plus 2-pass Modal->Gf sync!
    // =========================================================================
    private static readonly Dictionary<string, (double W0, double V3s50)> TcvnWindZones = new(StringComparer.OrdinalIgnoreCase)
    {
        ["I"] = (0.65, 36.0),
        ["II"] = (0.95, 44.0),
        ["III"] = (1.25, 50.0),
        ["IV"] = (1.55, 56.0),
        ["V"] = (1.85, 61.0),
    };

    private sealed record TcvnTerrain(double Zg, double Zmin, double Alpha, double Kmax, double C, double L, double EpsBar, double BBar, double AlphaBar);

    private static readonly Dictionary<string, TcvnTerrain> TcvnTerrains = new(StringComparer.OrdinalIgnoreCase)
    {
        ["A"] = new(213.36, 2.13, 11.5, 1.99, 0.15, 198.12, 1.0 / 8.0, 0.80, 1.0 / 9.0),
        ["B"] = new(274.32, 4.57, 9.5, 1.97, 0.20, 152.40, 0.20, 0.65, 1.0 / 6.5),
        ["C"] = new(365.76, 9.14, 7.0, 1.98, 0.30, 97.54, 1.0 / 3.0, 0.45, 1.0 / 4.0),
    };

    private static double InterpPairs((double x, double y)[] pts, double x)
    {
        if (x <= pts[0].x) return pts[0].y;
        if (x >= pts[^1].x) return pts[^1].y;
        for (int i = 0; i < pts.Length - 1; i++)
        {
            if (pts[i].x <= x && x <= pts[i + 1].x)
            {
                double t = (x - pts[i].x) / (pts[i + 1].x - pts[i].x);
                return pts[i].y + t * (pts[i + 1].y - pts[i].y);
            }
        }
        return pts[^1].y;
    }

    private static double CalcZe(double z, double b, double h, double zmin)
    {
        double ze = h <= b ? h : (h <= 2.0 * b ? (z > b ? h : b) : (z >= h - b ? h : (z > b ? z : b)));
        return Math.Round(Math.Max(ze, zmin), 3);
    }

    private static double CalcKze(double ze, TcvnTerrain tr) =>
        Math.Round(Math.Min(2.01 * Math.Pow(Math.Max(ze, tr.Zmin) / tr.Zg, 2.0 / tr.Alpha), tr.Kmax), 4);

    private static double CalcAeroR(double eta) =>
        eta <= 1e-9 ? 1.0 : (1.0 / eta) - (1.0 - Math.Exp(-2.0 * eta)) / (2.0 * eta * eta);

    private static (double Gf, double GfAppE, string Mode, double V3600, double Izs, double Lzs, double Q, double R, double gR) CalcGfFlexible(
        double h, double b, double d, double t1, double v3s50, TcvnTerrain tr, double beta)
    {
        double zs = Math.Max(0.6 * h, tr.Zmin);
        double n1 = 1.0 / Math.Max(t1, 0.05);
        double izs = tr.C * Math.Pow(10.0 / zs, 1.0 / 6.0);
        double lzs = tr.L * Math.Pow(zs / 10.0, tr.EpsBar);
        double Q = Math.Sqrt(1.0 / (1.0 + 0.63 * Math.Pow((b + h) / lzs, 0.63)));
        double v3600 = tr.BBar * Math.Pow(zs / 10.0, tr.AlphaBar) * v3s50;
        double N1 = n1 * lzs / v3600;
        double Rn = 7.47 * N1 / Math.Pow(1.0 + 10.3 * N1, 5.0 / 3.0);
        double Rh = CalcAeroR(4.6 * n1 * h / v3600);
        double Rb = CalcAeroR(4.6 * n1 * b / v3600);
        double Rd = CalcAeroR(15.4 * n1 * d / v3600);
        double R = Math.Sqrt((1.0 / beta) * Rn * Rh * Rb * (0.53 + 0.47 * Rd));
        const double gQ = 3.4, gv = 3.4;
        double lnTerm = Math.Sqrt(2.0 * Math.Log(3600.0 * n1));
        double gR = lnTerm + 0.577 / lnTerm;
        double gfExact;
        string mode;
        if (t1 <= 1.0)
        {
            gfExact = 0.925 * (1.0 + 1.7 * gQ * izs * Q) / (1.0 + 1.7 * gv * izs);
            gfExact = Math.Max(0.85, gfExact);
            mode = "rigid";
        }
        else
        {
            gfExact = 0.925 * (1.0 + 1.7 * izs * Math.Sqrt(Math.Pow(gQ * Q, 2) + Math.Pow(gR * R, 2))) / (1.0 + 1.7 * gv * izs);
            mode = "flexible";
        }
        return (Math.Round(gfExact, 3), Math.Round(0.85 + h / 2840.0, 3), mode, Math.Round(v3600, 2), Math.Round(izs, 4), Math.Round(lzs, 2), Math.Round(Q, 4), Math.Round(R, 4), Math.Round(gR, 3));
    }

    public object ApplyTcvnWind(
        string windZone,
        string terrain,
        double beta = 0.02,
        string mode = "perimeter_beams",
        bool autoSyncModal = true,
        bool setupTemplateC2 = false,
        bool includeFriction = true,
        bool includeTorsion = true,
        double cFr = 0.02,
        double t1xEst = 1.2,
        double t1yEst = 1.2,
        double? hMainOverride = null,
        Dictionary<string, StoryDimOverride>? storyOverrides = null)
    {
        EnsureConnected();
        if (!IsEtabs)
            throw new NotSupportedException("csi_apply_tcvn_wind hiện chỉ hỗ trợ ETABS.");

        if (!TcvnWindZones.TryGetValue(windZone, out var zn))
            throw new ArgumentException("wind_zone phải là I, II, III, IV hoặc V.");
        if (!TcvnTerrains.TryGetValue(terrain, out var tr))
            throw new ArgumentException("terrain phải là A, B hoặc C.");

        var wMode = (mode ?? "perimeter_beams").Trim().ToLowerInvariant();
        if (wMode is not ("diaphragm" or "perimeter_beams"))
            throw new ArgumentException("mode phải là 'diaphragm' hoặc 'perimeter_beams'.");

        double w3s10 = Math.Round(0.852 * zn.W0, 3);
        const double gammaF = 2.1;

        // Read stories from bottom to top
        int nStories = 0; double baseElev = 0;
        string[] sNamesRaw = [], simTo = [];
        double[] sElevsRaw = [], sHeightsRaw = [], spliceH = [];
        bool[] isMaster = [], spliceAbove = [];
        int[] colors = [];
        _etabsModel!.Story.GetStories_2(ref baseElev, ref nStories, ref sNamesRaw, ref sElevsRaw, ref sHeightsRaw, ref isMaster, ref simTo, ref spliceAbove, ref spliceH, ref colors);

        var storyList = new List<(string Name, double Height, double ZTop)>();
        for (int i = 0; i < nStories; i++)
            storyList.Add((sNamesRaw[i], sHeightsRaw[i], sElevsRaw[i]));
        storyList = storyList.OrderBy(s => s.ZTop).ToList();
        if (storyList.Count == 0)
            throw new InvalidOperationException("Mô hình chưa có tầng nào.");

        // Read all points + beams once for geometry bbox, perimeter detection & torsion centroids
        var ptMap = new Dictionary<string, (double X, double Y, double Z)>();
        int nPts = 0; string[] ptNames = [];
        _etabsModel.PointObj.GetNameList(ref nPts, ref ptNames);
        foreach (var pn in ptNames ?? [])
        {
            double x = 0, y = 0, z = 0;
            _etabsModel.PointObj.GetCoordCartesian(pn, ref x, ref y, ref z);
            ptMap[pn] = (x, y, z);
        }

        int nFr = 0; string[] frNames = [];
        _etabsModel.FrameObj.GetNameList(ref nFr, ref frNames);
        var beams = new List<(string Name, string Story, double X1, double Y1, double Z1, double X2, double Y2, double Z2, double ZMid)>();
        foreach (var fn in frNames ?? [])
        {
            string p1 = "", p2 = "";
            _etabsModel.FrameObj.GetPoints(fn, ref p1, ref p2);
            if (!ptMap.TryGetValue(p1, out var c1) || !ptMap.TryGetValue(p2, out var c2)) continue;
            if (Math.Abs(c1.Z - c2.Z) > 0.2) continue; // skip columns/vertical braces
            string lbl = "", st = "";
            _etabsModel.FrameObj.GetLabelFromName(fn, ref lbl, ref st);
            beams.Add((fn, st, c1.X, c1.Y, c1.Z, c2.X, c2.Y, c2.Z, Math.Round(0.5 * (c1.Z + c2.Z), 2)));
        }

        // Compute per-story bounding boxes from points
        var storyBbox = new Dictionary<string, (double Xmin, double Xmax, double Ymin, double Ymax, double Bx, double By, double Dx, double Dy, double Xc, double Yc)>();
        foreach (var st in storyList)
        {
            var ptsOnStory = ptMap.Values.Where(p => Math.Abs(p.Z - st.ZTop) < 0.15).ToList();
            double xmin = ptsOnStory.Count > 0 ? ptsOnStory.Min(p => p.X) : 0;
            double xmax = ptsOnStory.Count > 0 ? ptsOnStory.Max(p => p.X) : 10;
            double ymin = ptsOnStory.Count > 0 ? ptsOnStory.Min(p => p.Y) : 0;
            double ymax = ptsOnStory.Count > 0 ? ptsOnStory.Max(p => p.Y) : 10;
            double bx = Math.Max(1.0, ymax - ymin); // wind X faces Y-width
            double by = Math.Max(1.0, xmax - xmin); // wind Y faces X-width
            double dx = by;
            double dy = bx;
            if (storyOverrides is not null && storyOverrides.TryGetValue(st.Name, out var ov))
            {
                if (ov.Bx > 0) bx = ov.Bx;
                if (ov.By > 0) by = ov.By;
                if (ov.Dx > 0) dx = ov.Dx;
                if (ov.Dy > 0) dy = ov.Dy;
            }
            storyBbox[st.Name] = (xmin, xmax, ymin, ymax, bx, by, dx, dy, 0.5 * (xmin + xmax), 0.5 * (ymin + ymax));
        }

        // Optional: full TEMPLATE CONG TRINH C2.$et setup
        if (setupTemplateC2)
        {
            var lpDefs = new (string Name, string Type, double Sw)[]
            {
                ("SW", "Dead", 1.0),
                ("SDL", "SuperDead", 0.0),
                ("WAL", "SuperDead", 0.0),
                ("FACADE", "SuperDead", 0.0),
                ("LP", "Live", 0.0),
                ("LW", "Live", 0.0),
                ("LM", "Live", 0.0),
                ("LA", "Live", 0.0),
                ("LC", "Live", 0.0),
                ("LH", "Live", 0.0),
                ("WXk", "Wind", 0.0),
                ("WYk", "Wind", 0.0),
                ("MTXk", "Wind", 0.0),
                ("MTYk", "Wind", 0.0),
            };
            foreach (var (nm, tp, sw) in lpDefs)
                DefineLoadPattern(nm, tp, sw, true, "add", true);

            // Zero default Dead to avoid self-weight double counting
            int nLp = 0; string[] lps = [];
            _etabsModel.LoadPatterns.GetNameList(ref nLp, ref lps);
            if ((lps ?? []).Contains("Dead", StringComparer.OrdinalIgnoreCase))
                DefineLoadPattern("Dead", "Dead", 0.0, true, "add", false);

            SetAnalysisOptions("mass_source", null, null, null,
                [new("SW", 1.0), new("SDL", 1.0), new("WAL", 1.0), new("FACADE", 1.0), new("LP", 1.0), new("LW", 1.0), new("LM", 1.0), new("LA", 0.35), new("LC", 0.35)],
                null, null, null, null, null, null, null, "MsSrcWind", null);

            DefineLoadCase("MODAL", "modal_eigen", null, null, 24, 1, null, 0, 2.0, 0.0003, 28, 28);

            var groupedCases = new (string Name, LoadCaseItemInput[] Items)[]
            {
                ("Gk",    [new("Load", "SW", 1.0), new("Load", "SDL", 1.0), new("Load", "WAL", 1.0), new("Load", "FACADE", 1.0)]),
                ("G",     [new("Load", "SW", 1.1), new("Load", "SDL", 1.2), new("Load", "WAL", 1.1), new("Load", "FACADE", 1.1)]),
                ("QLk",   [new("Load", "LW", 1.0), new("Load", "LM", 1.0), new("Load", "LP", 1.0)]),
                ("QL",    [new("Load", "LW", 1.0), new("Load", "LM", 1.05), new("Load", "LP", 1.2)]),
                ("Qtk",   [new("Load", "LA", 1.0), new("Load", "LC", 1.0), new("Load", "LH", 1.0)]),
                ("Qt",    [new("Load", "LA", 1.3), new("Load", "LC", 1.3), new("Load", "LH", 1.3)]),
                ("Qtk-L", [new("Load", "LA", 0.35), new("Load", "LC", 0.35), new("Load", "LH", 0.0)]),
                ("WX",    [new("Load", "WXk", gammaF)]),
                ("WY",    [new("Load", "WYk", gammaF)]),
                ("WXT+",  [new("Load", "WXk", 0.75 * gammaF), new("Load", "MTXk", 0.75 * gammaF)]),
                ("WXT-",  [new("Load", "WXk", 0.75 * gammaF), new("Load", "MTXk", -0.75 * gammaF)]),
                ("WYT+",  [new("Load", "WYk", 0.75 * gammaF), new("Load", "MTYk", 0.75 * gammaF)]),
                ("WYT-",  [new("Load", "WYk", 0.75 * gammaF), new("Load", "MTYk", -0.75 * gammaF)]),
                ("WXY1",  [new("Load", "WXk", 0.75 * gammaF), new("Load", "WYk", 0.75 * gammaF)]),
                ("WXY2",  [new("Load", "WXk", 0.75 * gammaF), new("Load", "WYk", -0.75 * gammaF)]),
                ("WXY3",  [new("Load", "WXk", -0.75 * gammaF), new("Load", "WYk", 0.75 * gammaF)]),
                ("WXY4",  [new("Load", "WXk", -0.75 * gammaF), new("Load", "WYk", -0.75 * gammaF)]),
                ("WXYT1", [new("Load", "WXk", 0.563 * gammaF), new("Load", "WYk", 0.563 * gammaF), new("Load", "MTXk", 0.563 * gammaF), new("Load", "MTYk", 0.563 * gammaF)]),
                ("WXYT2", [new("Load", "WXk", 0.563 * gammaF), new("Load", "WYk", -0.563 * gammaF), new("Load", "MTXk", -0.563 * gammaF), new("Load", "MTYk", 0.563 * gammaF)]),
                ("WXYT3", [new("Load", "WXk", -0.563 * gammaF), new("Load", "WYk", 0.563 * gammaF), new("Load", "MTXk", 0.563 * gammaF), new("Load", "MTYk", -0.563 * gammaF)]),
                ("WXYT4", [new("Load", "WXk", -0.563 * gammaF), new("Load", "WYk", -0.563 * gammaF), new("Load", "MTXk", -0.563 * gammaF), new("Load", "MTYk", -0.563 * gammaF)]),
            };
            foreach (var (cname, items) in groupedCases)
                DefineLoadCase(cname, "static_linear", items.ToList(), null, 12, 1, null, 0, 2.0, 0.0003, 28, 28);

            DefineLoadCombo(null, "TEMPLATE_C2_TCVN_2023", null, null, null, null, null);
        }
        else
        {
            DefineLoadPattern("WXk", "Wind", 0.0, true, "add", true);
            DefineLoadPattern("WYk", "Wind", 0.0, true, "add", true);
            if (includeTorsion)
            {
                DefineLoadPattern("MTXk", "Wind", 0.0, true, "add", true);
                DefineLoadPattern("MTYk", "Wind", 0.0, true, "add", true);
            }
        }

        // Main aerodynamic reference dimensions
        double hMain = hMainOverride ?? storyList[^1].ZTop;
        double bxMain = storyBbox.Values.Average(v => v.Bx);
        double dxMain = storyBbox.Values.Average(v => v.Dx);
        double byMain = storyBbox.Values.Average(v => v.By);
        double dyMain = storyBbox.Values.Average(v => v.Dy);

        (double x, double y)[] tabF4D = [(0.25, 0.70), (1.00, 0.80), (5.00, 0.80)];
        (double x, double y)[] tabF4E = [(0.25, -0.30), (1.00, -0.50), (5.00, -0.70)];
        (double x, double y)[] figF22 = [(0.1, 2.0), (0.2, 2.0), (0.3, 2.13), (0.5, 2.29), (0.7, 2.40), (0.9, 2.23), (1.0, 2.15), (2.0, 1.66), (5.0, 1.0), (10.0, 0.9), (50.0, 0.9)];
        (double x, double y)[] figF27 = [(1.0, 0.60), (3.0, 0.648), (4.0, 0.66), (7.0, 0.685), (10.0, 0.70), (20.0, 0.775), (30.0, 0.819), (50.0, 0.875), (100.0, 0.95), (200.0, 1.0)];

        double ceDx = Math.Round(InterpPairs(tabF4D, hMain / dxMain), 3);
        double ceEx = Math.Round(InterpPairs(tabF4E, hMain / dxMain), 3);
        double ceDy = Math.Round(InterpPairs(tabF4D, hMain / dyMain), 3);
        double ceEy = Math.Round(InterpPairs(tabF4E, hMain / dyMain), 3);
        double cxF22x = Math.Round(InterpPairs(figF22, dxMain / bxMain) * InterpPairs(figF27, 2.0 * hMain / bxMain), 3);
        double cxF22y = Math.Round(InterpPairs(figF22, dyMain / byMain) * InterpPairs(figF27, 2.0 * hMain / byMain), 3);

        double ratioFrX = Math.Round((2.0 * hMain * dxMain + bxMain * dxMain) / (hMain * bxMain), 2);
        double ratioFrY = Math.Round((2.0 * hMain * dyMain + byMain * dyMain) / (hMain * byMain), 2);

        object ApplyWindPass(double t1xVal, double t1yVal)
        {
            var gfx = CalcGfFlexible(hMain, bxMain, dxMain, t1xVal, zn.V3s50, tr, beta);
            var gfy = CalcGfFlexible(hMain, byMain, dyMain, t1yVal, zn.V3s50, tr, beta);

            var storyRows = new List<object>();
            var frameLoads = new List<FrameLoadInput>();
            var ptLoads = new List<PointLoadInput>();
            var dLoadsX = new List<DiaphragmLoadInput>();
            var dLoadsY = new List<DiaphragmLoadInput>();

            double sumFxK = 0, sumFyK = 0, sumFrX = 0, sumFrY = 0;

            for (int i = 0; i < storyList.Count; i++)
            {
                var st = storyList[i];
                double hAbove = (i + 1 < storyList.Count) ? storyList[i + 1].Height : 0.0;
                double hTrib = Math.Round(i + 1 < storyList.Count ? 0.5 * (st.Height + hAbove) : 0.5 * st.Height, 3);
                var bb = storyBbox[st.Name];

                double zex = CalcZe(st.ZTop, bxMain, hMain, tr.Zmin);
                double zey = CalcZe(st.ZTop, byMain, hMain, tr.Zmin);
                double kx = CalcKze(zex, tr);
                double ky = CalcKze(zey, tr);

                double pWwX = Math.Round(w3s10 * kx * ceDx * gfx.Gf, 3);
                double pLwX = Math.Round(w3s10 * kx * Math.Abs(ceEx) * gfx.Gf, 3);
                double pWwY = Math.Round(w3s10 * ky * ceDy * gfy.Gf, 3);
                double pLwY = Math.Round(w3s10 * ky * Math.Abs(ceEy) * gfy.Gf, 3);

                double wWwX = Math.Round(pWwX * hTrib, 3);
                double wLwX = Math.Round(pLwX * hTrib, 3);
                double wWwY = Math.Round(pWwY * hTrib, 3);
                double wLwY = Math.Round(pLwY * hTrib, 3);

                double wFrX = (includeFriction && ratioFrX > 4.0) ? Math.Round(w3s10 * kx * cFr * gfx.Gf * hTrib, 4) : 0.0;
                double wFrY = (includeFriction && ratioFrY > 4.0) ? Math.Round(w3s10 * ky * cFr * gfy.Gf * hTrib, 4) : 0.0;
                double fFrX = Math.Round(2.0 * wFrX * bb.Dx, 2);
                double fFrY = Math.Round(2.0 * wFrY * bb.Dy, 2);
                sumFrX += fFrX; sumFrY += fFrY;

                double fxK = Math.Round((pWwX + pLwX) * bb.Bx * hTrib + fFrX, 2);
                double fyK = Math.Round((pWwY + pLwY) * bb.By * hTrib + fFrY, 2);
                double mzxK = includeTorsion ? Math.Round(0.15 * bb.Bx * fxK, 2) : 0.0;
                double mzyK = includeTorsion ? Math.Round(0.15 * bb.By * fyK, 2) : 0.0;
                sumFxK += fxK; sumFyK += fyK;

                if (wMode == "perimeter_beams")
                {
                    var sBeams = beams.Where(b => Math.Abs(b.ZMid - st.ZTop) < 0.2).ToList();
                    foreach (var b in sBeams)
                    {
                        if (Math.Abs(b.X1 - b.X2) < 0.05 && Math.Abs(b.Y1 - b.Y2) > 0.2)
                        {
                            if (Math.Abs(b.X1 - bb.Xmin) < 0.1)
                                frameLoads.Add(new(b.Name, "WXk", wWwX, wWwX, "X", "Force", 0, 1, true, true));
                            else if (Math.Abs(b.X1 - bb.Xmax) < 0.1)
                                frameLoads.Add(new(b.Name, "WXk", wLwX, wLwX, "X", "Force", 0, 1, true, true));
                            if (wFrY > 0 && (Math.Abs(b.X1 - bb.Xmin) < 0.1 || Math.Abs(b.X1 - bb.Xmax) < 0.1))
                                frameLoads.Add(new(b.Name, "WYk", wFrY, wFrY, "Y", "Force", 0, 1, true, true));
                        }
                        if (Math.Abs(b.Y1 - b.Y2) < 0.05 && Math.Abs(b.X1 - b.X2) > 0.2)
                        {
                            if (Math.Abs(b.Y1 - bb.Ymin) < 0.1)
                                frameLoads.Add(new(b.Name, "WYk", wWwY, wWwY, "Y", "Force", 0, 1, true, true));
                            else if (Math.Abs(b.Y1 - bb.Ymax) < 0.1)
                                frameLoads.Add(new(b.Name, "WYk", wLwY, wLwY, "Y", "Force", 0, 1, true, true));
                            if (wFrX > 0 && (Math.Abs(b.Y1 - bb.Ymin) < 0.1 || Math.Abs(b.Y1 - bb.Ymax) < 0.1))
                                frameLoads.Add(new(b.Name, "WXk", wFrX, wFrX, "X", "Force", 0, 1, true, true));
                        }
                    }

                    if (includeTorsion)
                    {
                        var layerPts = ptMap.Where(kv => Math.Abs(kv.Value.Z - st.ZTop) < 0.15).ToList();
                        if (layerPts.Count > 0)
                        {
                            var cPt = layerPts.OrderBy(kv => Math.Abs(kv.Value.X - bb.Xc) + Math.Abs(kv.Value.Y - bb.Yc)).First().Key;
                            ptLoads.Add(new(cPt, "MTXk", 0, 0, 0, 0, 0, mzxK, true));
                            ptLoads.Add(new(cPt, "MTYk", 0, 0, 0, 0, 0, mzyK, true));
                        }
                    }
                }
                else
                {
                    string dName = $"D_{st.Name}";
                    dLoadsX.Add(new(st.Name, dName, fxK, 0, 0, bb.Xc, bb.Yc));
                    dLoadsY.Add(new(st.Name, dName, 0, fyK, 0, bb.Xc, bb.Yc));
                    if (includeTorsion)
                    {
                        var layerPts = ptMap.Where(kv => Math.Abs(kv.Value.Z - st.ZTop) < 0.15).ToList();
                        if (layerPts.Count > 0)
                        {
                            var cPt = layerPts.OrderBy(kv => Math.Abs(kv.Value.X - bb.Xc) + Math.Abs(kv.Value.Y - bb.Yc)).First().Key;
                            ptLoads.Add(new(cPt, "MTXk", 0, 0, 0, 0, 0, mzxK, true));
                            ptLoads.Add(new(cPt, "MTYk", 0, 0, 0, 0, 0, mzyK, true));
                        }
                    }
                }

                storyRows.Add(new
                {
                    story = st.Name, z_top = st.ZTop, h_trib = hTrib,
                    ze_x = zex, ze_y = zey, k_x = kx, k_y = ky,
                    w_ww_x = wWwX, w_lw_x = wLwX, w_fr_x = wFrX,
                    w_ww_y = wWwY, w_lw_y = wLwY, w_fr_y = wFrY,
                    fx_k = fxK, fy_k = fyK, fx_tt = Math.Round(fxK * gammaF, 2), fy_tt = Math.Round(fyK * gammaF, 2),
                    mzx_k = mzxK, mzy_k = mzyK
                });
            }

            if (wMode == "perimeter_beams")
            {
                if (frameLoads.Count > 0) AssignFrameLoad(frameLoads);
                if (ptLoads.Count > 0) AssignPointLoad(ptLoads);
            }
            else
            {
                if (dLoadsX.Count > 0) AssignDiaphragmLoad("WXk", dLoadsX, false, includeTorsion ? 0.0 : null);
                if (dLoadsY.Count > 0) AssignDiaphragmLoad("WYk", dLoadsY, false, includeTorsion ? 0.0 : null);
                if (ptLoads.Count > 0) AssignPointLoad(ptLoads);
            }

            double n1x = 1.0 / Math.Max(t1xVal, 0.05), n1y = 1.0 / Math.Max(t1yVal, 0.05);
            const double strouhal = 0.12;
            double vCrX = Math.Round(bxMain * n1x / strouhal, 2);
            double vCrY = Math.Round(byMain * n1y / strouhal, 2);

            return new
            {
                t1x = Math.Round(t1xVal, 3), t1y = Math.Round(t1yVal, 3),
                gf_x = new { gf = gfx.Gf, gf_app_e = gfx.GfAppE, mode = gfx.Mode, v3600 = gfx.V3600, i_zs = gfx.Izs, l_zs = gfx.Lzs, q = gfx.Q, r = gfx.R, g_r = gfx.gR },
                gf_y = new { gf = gfy.Gf, gf_app_e = gfy.GfAppE, mode = gfy.Mode, v3600 = gfy.V3600, i_zs = gfy.Izs, l_zs = gfy.Lzs, q = gfy.Q, r = gfy.R, g_r = gfy.gR },
                sum_fx_k = Math.Round(sumFxK, 2), sum_fy_k = Math.Round(sumFyK, 2),
                sum_fx_tt = Math.Round(sumFxK * gammaF, 2), sum_fy_tt = Math.Round(sumFyK * gammaF, 2),
                sum_fr_x_k = Math.Round(sumFrX, 2), sum_fr_y_k = Math.Round(sumFrY, 2),
                vortex = new { strouhal, v_cr_x = vCrX, v_cr_y = vCrY, v_lim_x = Math.Round(1.25 * gfx.V3600, 2), v_lim_y = Math.Round(1.25 * gfy.V3600, 2), safe_x = vCrX > 1.25 * gfx.V3600, safe_y = vCrY > 1.25 * gfy.V3600 },
                stories = storyRows,
                frame_loads_assigned = frameLoads.Count,
                point_torsion_assigned = ptLoads.Count
            };
        }

        // Pass 1
        var pass1 = ApplyWindPass(t1xEst, t1yEst);
        bool syncedPass2 = false;
        double? t1xActual = null, t1yActual = null;
        object finalResult = pass1;

        if (autoSyncModal)
        {
            if (GetModelIsLocked()) RunAnalysis("unlock");
            RunAnalysis("run");
            try
            {
                string[] rf = [], inc = [], data = [];
                int ver = 0, numRec = 0;
                int ret = _etabsModel.DatabaseTables.GetTableForDisplayArray("Modal Participating Mass Ratios", ref rf, "All", ref ver, ref inc, ref numRec, ref data);
                if (ret == 0 && numRec > 0 && inc.Length > 0)
                {
                    int cPer = Array.FindIndex(inc, f => f.Equals("Period", StringComparison.OrdinalIgnoreCase));
                    int cUx = Array.FindIndex(inc, f => f.Equals("UX", StringComparison.OrdinalIgnoreCase));
                    int cUy = Array.FindIndex(inc, f => f.Equals("UY", StringComparison.OrdinalIgnoreCase));
                    double bestUx = -1, bestUy = -1, px = t1xEst, py = t1yEst;
                    for (int r = 0; r < numRec; r++)
                    {
                        double per = double.TryParse(data[r * inc.Length + cPer], NumberStyles.Any, CultureInfo.InvariantCulture, out var pv) ? pv : 0;
                        double ux = double.TryParse(data[r * inc.Length + cUx], NumberStyles.Any, CultureInfo.InvariantCulture, out var uxv) ? uxv : 0;
                        double uy = double.TryParse(data[r * inc.Length + cUy], NumberStyles.Any, CultureInfo.InvariantCulture, out var uyv) ? uyv : 0;
                        if (ux > bestUx) { bestUx = ux; px = per; }
                        if (uy > bestUy) { bestUy = uy; py = per; }
                    }
                    t1xActual = Math.Round(px, 3);
                    t1yActual = Math.Round(py, 3);
                    if (Math.Abs(px - t1xEst) > 0.02 || Math.Abs(py - t1yEst) > 0.02)
                    {
                        RunAnalysis("unlock");
                        finalResult = ApplyWindPass(px, py);
                        RunAnalysis("run");
                        syncedPass2 = true;
                    }
                }
            }
            catch { }
        }

        return new
        {
            standard = "TCVN 2737:2023",
            mode = wMode,
            wind_zone = windZone,
            terrain,
            w0_kpa = zn.W0,
            w3s10_kpa = w3s10,
            v3s50_ms = zn.V3s50,
            gamma_f = gammaF,
            aero = new { ce_d_x = ceDx, ce_e_x = ceEx, cx_f22_x = cxF22x, ce_d_y = ceDy, ce_e_y = ceEy, cx_f22_y = cxF22y, ratio_fr_x = ratioFrX, ratio_fr_y = ratioFrY },
            auto_sync_modal = autoSyncModal,
            synced_pass2 = syncedPass2,
            t1x_actual = t1xActual,
            t1y_actual = t1yActual,
            setup_template_c2 = setupTemplateC2,
            wind = finalResult
        };
    }

    // =========================================================================
    // V2 Tool 4: csi_audit_model (Read-only comprehensive engineering audit)
    // =========================================================================
    public object AuditModel()
    {
        EnsureConnected();
        var errors = new List<string>();
        var warnings = new List<string>();

        // 1. Grids
        int gridCount = 0;
        try
        {
            int v = 0; string[] rf = [], inf = [], d = [];
            int r = IsEtabs
                ? _etabsModel!.DatabaseTables.GetTableForDisplayArray("Grid Definitions - Grid Lines", ref rf, "All", ref v, ref inf, ref gridCount, ref d)
                : _safeModel!.DatabaseTables.GetTableForDisplayArray("Grid Definitions - Grid Lines", ref rf, "All", ref v, ref inf, ref gridCount, ref d);
            if (r != 0 || gridCount < 2) errors.Add($"Lưới trục rỗng hoặc thiếu (grid_count={gridCount}).");
        }
        catch { warnings.Add("Không đọc được bảng Grid Definitions - Grid Lines."); }

        // 2. Load Pattern TYPE & duplicate self-weight audit
        var lpInfo = new List<object>();
        int nLp = 0; string[] lpNames = [];
        if (IsEtabs) _etabsModel!.LoadPatterns.GetNameList(ref nLp, ref lpNames);
        else _safeModel!.LoadPatterns.GetNameList(ref nLp, ref lpNames);
        var activeSwPatterns = new List<string>();
        foreach (var nm in lpNames ?? [])
        {
            string tpStr = "";
            double swMult = 0.0;
            if (IsEtabs)
            {
                ETABSv1.eLoadPatternType lt = ETABSv1.eLoadPatternType.Other;
                _etabsModel!.LoadPatterns.GetLoadType(nm, ref lt);
                _etabsModel.LoadPatterns.GetSelfWTMultiplier(nm, ref swMult);
                tpStr = lt.ToString();
            }
            else
            {
                SAFEv1.eLoadPatternType lt = SAFEv1.eLoadPatternType.Other;
                _safeModel!.LoadPatterns.GetLoadType(nm, ref lt);
                _safeModel.LoadPatterns.GetSelfWTMultiplier(nm, ref swMult);
                tpStr = lt.ToString();
            }
            lpInfo.Add(new { name = nm, type = tpStr, self_weight = swMult });
            if (swMult > 0) activeSwPatterns.Add(nm);

            var up = nm.ToUpperInvariant();
            if (tpStr == "Dead" && (up is "SDL" or "WAL" or "FACADE"))
                errors.Add($"Load Pattern '{nm}' đang có TYPE='Dead' (nên là 'SuperDead').");
            if (tpStr == "Dead" && (up is "LP" or "LW" or "LM" or "LA" or "LC" or "LH" or "LIVE"))
                errors.Add($"Load Pattern '{nm}' đang có TYPE='Dead' (nên là 'Live').");
            if (tpStr == "Dead" && (up.StartsWith("WX") || up.StartsWith("WY") || up.StartsWith("MTX") || up.StartsWith("MTY") || up.StartsWith("WIND")))
                errors.Add($"Load Pattern '{nm}' đang có TYPE='Dead' (nên là 'Wind').");
        }
        if (activeSwPatterns.Count > 1)
            errors.Add($"Phát hiện {activeSwPatterns.Count} pattern cùng có SelfWtMult > 0 (nguy cơ tính trùng tự trọng!): [{string.Join(", ", activeSwPatterns)}]");

        // 3. Object counts
        int nPts = 0, nFr = 0, nAr = 0, nCb = 0;
        string[] tmp = [];
        if (IsEtabs)
        {
            _etabsModel!.PointObj.GetNameList(ref nPts, ref tmp);
            _etabsModel.FrameObj.GetNameList(ref nFr, ref tmp);
            _etabsModel.AreaObj.GetNameList(ref nAr, ref tmp);
            _etabsModel.RespCombo.GetNameList(ref nCb, ref tmp);
        }
        else
        {
            _safeModel!.PointObj.GetNameList(ref nPts, ref tmp);
            _safeModel.FrameObj.GetNameList(ref nFr, ref tmp);
            _safeModel.AreaObj.GetNameList(ref nAr, ref tmp);
            _safeModel.RespCombo.GetNameList(ref nCb, ref tmp);
        }

        // 4. Post-analysis checks (when model is locked)
        object? analysisCheck = null;
        if (GetModelIsLocked())
        {
            double? deadFz = null, swFz = null, sumUx = null, sumUy = null, sumRz = null, t1x = null, t1y = null, maxDx = null, maxDy = null;
            try
            {
                SelectAllOutputCasesAndCombos();
                int v = 0, n = 0; string[] rf = [], inf = [], d = [];
                int r = IsEtabs
                    ? _etabsModel!.DatabaseTables.GetTableForDisplayArray("Base Reactions", ref rf, "All", ref v, ref inf, ref n, ref d)
                    : _safeModel!.DatabaseTables.GetTableForDisplayArray("Base Reactions", ref rf, "All", ref v, ref inf, ref n, ref d);
                if (r == 0 && n > 0 && inf.Length > 0)
                {
                    int cCase = Array.FindIndex(inf, f => f.Equals("OutputCase", StringComparison.OrdinalIgnoreCase));
                    int cFz = Array.FindIndex(inf, f => f.Equals("FZ", StringComparison.OrdinalIgnoreCase));
                    for (int i = 0; i < n; i++)
                    {
                        string oc = cCase >= 0 ? d[i * inf.Length + cCase] : "";
                        double fz = cFz >= 0 && double.TryParse(d[i * inf.Length + cFz], NumberStyles.Any, CultureInfo.InvariantCulture, out var fzv) ? fzv : 0;
                        if (oc.Equals("Dead", StringComparison.OrdinalIgnoreCase)) deadFz = fz;
                        if (oc.Equals("SW", StringComparison.OrdinalIgnoreCase)) swFz = fz;
                    }
                    if (deadFz.HasValue && swFz.HasValue && Math.Abs(deadFz.Value) > 1.0 && Math.Abs(swFz.Value) > 1.0)
                        errors.Add($"Phản lực đáy cho thấy Dead FZ={deadFz:F1} và SW FZ={swFz:F1} cùng khác 0 (trùng trọng lượng bản thân!).");
                }
            }
            catch { }

            if (IsEtabs)
            {
                try
                {
                    int v = 0, n = 0; string[] rf = [], inf = [], d = [];
                    int r = _etabsModel!.DatabaseTables.GetTableForDisplayArray("Modal Participating Mass Ratios", ref rf, "All", ref v, ref inf, ref n, ref d);
                    if (r == 0 && n > 0 && inf.Length > 0)
                    {
                        int cP = Array.FindIndex(inf, f => f.Equals("Period", StringComparison.OrdinalIgnoreCase));
                        int cUx = Array.FindIndex(inf, f => f.Equals("UX", StringComparison.OrdinalIgnoreCase));
                        int cUy = Array.FindIndex(inf, f => f.Equals("UY", StringComparison.OrdinalIgnoreCase));
                        int cSux = Array.FindIndex(inf, f => f.Equals("SumUX", StringComparison.OrdinalIgnoreCase));
                        int cSuy = Array.FindIndex(inf, f => f.Equals("SumUY", StringComparison.OrdinalIgnoreCase));
                        int cSrz = Array.FindIndex(inf, f => f.Equals("SumRZ", StringComparison.OrdinalIgnoreCase));
                        double bUx = -1, bUy = -1;
                        for (int i = 0; i < n; i++)
                        {
                            double p = cP >= 0 && double.TryParse(d[i * inf.Length + cP], NumberStyles.Any, CultureInfo.InvariantCulture, out var pv) ? pv : 0;
                            double ux = cUx >= 0 && double.TryParse(d[i * inf.Length + cUx], NumberStyles.Any, CultureInfo.InvariantCulture, out var uxv) ? uxv : 0;
                            double uy = cUy >= 0 && double.TryParse(d[i * inf.Length + cUy], NumberStyles.Any, CultureInfo.InvariantCulture, out var uyv) ? uyv : 0;
                            if (ux > bUx) { bUx = ux; t1x = p; }
                            if (uy > bUy) { bUy = uy; t1y = p; }
                        }
                        int last = (n - 1) * inf.Length;
                        if (cSux >= 0 && double.TryParse(d[last + cSux], NumberStyles.Any, CultureInfo.InvariantCulture, out var sux)) sumUx = Math.Round(sux * 100, 2);
                        if (cSuy >= 0 && double.TryParse(d[last + cSuy], NumberStyles.Any, CultureInfo.InvariantCulture, out var suy)) sumUy = Math.Round(suy * 100, 2);
                        if (cSrz >= 0 && double.TryParse(d[last + cSrz], NumberStyles.Any, CultureInfo.InvariantCulture, out var srz)) sumRz = Math.Round(srz * 100, 2);
                        if (sumUx.HasValue && sumUx.Value < 90.0) warnings.Add($"Tổng khối lượng tham gia UX={sumUx}% < 90%.");
                        if (sumUy.HasValue && sumUy.Value < 90.0) warnings.Add($"Tổng khối lượng tham gia UY={sumUy}% < 90%.");
                    }
                }
                catch { }

                try
                {
                    int v = 0, n = 0; string[] rf = [], inf = [], d = [];
                    int r = _etabsModel!.DatabaseTables.GetTableForDisplayArray("Story Drifts", ref rf, "All", ref v, ref inf, ref n, ref d);
                    if (r == 0 && n > 0 && inf.Length > 0)
                    {
                        int cDir = Array.FindIndex(inf, f => f.Equals("Direction", StringComparison.OrdinalIgnoreCase));
                        int cDr = Array.FindIndex(inf, f => f.Equals("Drift", StringComparison.OrdinalIgnoreCase));
                        double mx = 0, my = 0;
                        for (int i = 0; i < n; i++)
                        {
                            string dir = cDir >= 0 ? d[i * inf.Length + cDir] : "";
                            double dr = cDr >= 0 && double.TryParse(d[i * inf.Length + cDr], NumberStyles.Any, CultureInfo.InvariantCulture, out var drv) ? Math.Abs(drv) : 0;
                            if (dir.Equals("X", StringComparison.OrdinalIgnoreCase) && dr > mx) mx = dr;
                            if (dir.Equals("Y", StringComparison.OrdinalIgnoreCase) && dr > my) my = dr;
                        }
                        maxDx = Math.Round(mx, 6);
                        maxDy = Math.Round(my, 6);
                    }
                }
                catch { }
            }

            analysisCheck = new { dead_fz = deadFz, sw_fz = swFz, t1x_s = t1x, t1y_s = t1y, sum_ux_pct = sumUx, sum_uy_pct = sumUy, sum_rz_pct = sumRz, max_drift_x = maxDx, max_drift_y = maxDy };
        }

        string status = errors.Count > 0 ? "FAIL" : (warnings.Count > 0 ? "WARN" : "PASS");
        return new
        {
            status,
            app = _activeApp,
            model_file = GetModelFilePath(),
            units = GetPresentUnitsName(),
            is_locked = GetModelIsLocked(),
            counts = new { grids = gridCount, points = nPts, frames = nFr, areas = nAr, load_patterns = lpInfo.Count, combos = nCb },
            active_self_weight_patterns = activeSwPatterns,
            load_patterns = lpInfo,
            analysis = analysisCheck,
            errors,
            warnings
        };
    }
}

public sealed record StoryDimOverride(double Bx = 0, double By = 0, double Dx = 0, double Dy = 0);
