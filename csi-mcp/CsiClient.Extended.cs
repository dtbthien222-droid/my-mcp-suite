using System.Diagnostics;
using System.Drawing;
using System.Drawing.Imaging;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Text;

namespace CsiMcp;

public sealed partial class CsiClient
{
    private static readonly string[] SafeTendonTables =
    [
        "Tendon Object Connectivity",
        "Tendon Assignments - Properties",
        "Tendon Load Assignments - Jacking Stress",
        "Tendon Load Assignments - Loss Options"
    ];

    private void SelectAllOutputCasesAndCombos() => SelectOutputCasesAndCombos(null);

    private void SelectOutputCasesAndCombos(string[]? outputCases)
    {
        try
        {
            int nLc = 0, nCb = 0;
            string[] lcs = [], cbs = [];
            if (IsEtabs)
            {
                _etabsModel!.LoadCases.GetNameList(ref nLc, ref lcs);
                _etabsModel.RespCombo.GetNameList(ref nCb, ref cbs);
            }
            else
            {
                _safeModel!.LoadCases.GetNameList(ref nLc, ref lcs);
                _safeModel.RespCombo.GetNameList(ref nCb, ref cbs);
            }

            string[] selLc;
            string[] selCb;
            if (outputCases is { Length: > 0 })
            {
                var wanted = new HashSet<string>(outputCases.Where(x => !string.IsNullOrWhiteSpace(x)), StringComparer.OrdinalIgnoreCase);
                selLc = (lcs ?? []).Where(x => wanted.Contains(x)).ToArray();
                selCb = (cbs ?? []).Where(x => wanted.Contains(x)).ToArray();
            }
            else
            {
                selLc = lcs ?? [];
                selCb = cbs ?? [];
            }

            if (IsEtabs)
            {
                _etabsModel!.DatabaseTables.SetLoadCasesSelectedForDisplay(ref selLc);
                _etabsModel.DatabaseTables.SetLoadCombinationsSelectedForDisplay(ref selCb);
            }
            else
            {
                _safeModel!.DatabaseTables.SetLoadCasesSelectedForDisplay(ref selLc);
                _safeModel.DatabaseTables.SetLoadCombinationsSelectedForDisplay(ref selCb);
            }
        }
        catch
        {
            // Model may not have cases/combos yet; ignore.
        }
    }

    private void ApplyTableEdit(string tableKey, string[] fields, List<string[]> rows)
    {
        int numRec = rows.Count;
        string[] flat = new string[numRec * fields.Length];
        for (int r = 0; r < numRec; r++)
        {
            for (int c = 0; c < fields.Length; c++)
                flat[r * fields.Length + c] = c < rows[r].Length ? rows[r][c] : "";
        }

        int ver = 1;
        int fFatal = 0, fErr = 0, fWarn = 0, fInfo = 0;
        string log = "";

        if (IsEtabs)
        {
            CheckRet(_etabsModel!.DatabaseTables.SetTableForEditingArray(tableKey, ref ver, ref fields, numRec, ref flat), $"SetTable({tableKey})");
            CheckRet(_etabsModel.DatabaseTables.ApplyEditedTables(true, ref fFatal, ref fErr, ref fWarn, ref fInfo, ref log), $"ApplyEditedTables({tableKey})");
        }
        else
        {
            CheckRet(_safeModel!.DatabaseTables.SetTableForEditingArray(tableKey, ref ver, ref fields, numRec, ref flat), $"SetTable({tableKey})");
            CheckRet(_safeModel.DatabaseTables.ApplyEditedTables(true, ref fFatal, ref fErr, ref fWarn, ref fInfo, ref log), $"ApplyEditedTables({tableKey})");
        }

        if (fFatal > 0 || fErr > 0)
            throw new InvalidOperationException($"ApplyEditedTables({tableKey}) có {fFatal} fatal, {fErr} error: {log}");
    }

    // 1. csi_define_tendon
    public object DefineTendon(string name, string? matProp, double area, int modelingOption)
    {
        EnsureConnected();
        string mat = string.IsNullOrWhiteSpace(matProp) ? "ASTM_A416_Gr270" : matProp!;

        // Auto-create ASTM_A416_Gr270 if missing
        int nMat = 0;
        string[] mats = [];
        if (IsEtabs) _etabsModel!.PropMaterial.GetNameList(ref nMat, ref mats);
        else _safeModel!.PropMaterial.GetNameList(ref nMat, ref mats);

        if (!mats.Contains(mat, StringComparer.OrdinalIgnoreCase) &&
            mat.Equals("ASTM_A416_Gr270", StringComparison.OrdinalIgnoreCase))
        {
            DefineMaterial(mat, null, "ASTM_A416_Gr270", null, null, null, null, null, null);
        }

        double a = area > 0 ? area : 0.0000987; // m2 (12.7mm strand in kN_m_C)
        int opt = modelingOption is 1 or 2 ? modelingOption : 1; // 1 = Loads, 2 = Elements

        if (IsEtabs) CheckRet(_etabsModel!.PropTendon.SetProp(name, mat, opt, a, -1, "", ""), $"PropTendon.SetProp({name})");
        else CheckRet(_safeModel!.PropTendon.SetProp(name, mat, opt, a, -1, "", ""), $"PropTendon.SetProp({name})");

        return new { name, material = mat, area = a, modeling_option = opt, units = GetPresentUnitsName() };
    }

    // 2. csi_add_tendons
    public object AddTendons(string action, List<TendonInput>? tendons)
    {
        EnsureConnected();
        var act = action.Trim().ToLowerInvariant();
        if (act == "list")
        {
            int n = 0;
            string[] names = [];
            if (IsEtabs) _etabsModel!.TendonObj.GetNameList(ref n, ref names);
            else _safeModel!.TendonObj.GetNameList(ref n, ref names);
            return new { count = n, tendons = names };
        }

        if (act != "add" || tendons is not { Count: > 0 })
            throw new ArgumentException("Cần action='list' hoặc action='add' kèm danh sách tendons.");

        var connFields = new[]
        {
            "Name", "NumPoints", "PointName", "HorizSegNum", "HCurveType",
            "GlobalX", "GlobalY", "NumSpans", "DatumOffset", "FirstSType",
            "SpanNum", "SpanProfile", "ZL", "ZC", "ZR", "Layer"
        };
        var propFields = new[] { "Name", "TendonProp", "NumStrands", "BondingOpt" };
        var loadFields = new[] { "Name", "TranLoadPat", "FinLoadPat", "JackStress", "JackLoc" };
        var lossFields = new[] { "Name", "LossMethod", "StrLossFix", "LTLossFix" };

        var connRows = new List<string[]>();
        var propRows = new List<string[]>();
        var loadRows = new List<string[]>();
        var lossRows = new List<string[]>();
        var created = new List<string>();

        foreach (var t in tendons)
        {
            string p1 = "", p2 = "";
            if (IsEtabs)
            {
                CheckRet(_etabsModel!.PointObj.AddCartesian(t.X1, t.Y1, t.ZDatum, ref p1), "PointObj.AddCartesian(1)");
                CheckRet(_etabsModel.PointObj.AddCartesian(t.X2, t.Y2, t.ZDatum, ref p2), "PointObj.AddCartesian(2)");
            }
            else
            {
                CheckRet(_safeModel!.PointObj.AddCartesian(t.X1, t.Y1, t.ZDatum, ref p1), "PointObj.AddCartesian(1)");
                CheckRet(_safeModel.PointObj.AddCartesian(t.X2, t.Y2, t.ZDatum, ref p2), "PointObj.AddCartesian(2)");
            }

            string tName = t.Name;
            // Point 1 + Span 1
            connRows.Add([
                tName, "2", p1, "1", "Straight",
                Fmt(t.X1), Fmt(t.Y1), "1", "0", t.FirstSupportType ?? "Cantilever",
                "1", t.Profile ?? "Parabola", Fmt(t.ZStart), Fmt(t.ZMid), Fmt(t.ZEnd), t.Layer ?? "A"
            ]);
            // Point 2
            connRows.Add([
                tName, "", p2, "", "",
                Fmt(t.X2), Fmt(t.Y2), "", "", "",
                "", "", "", "", "", ""
            ]);

            propRows.Add([tName, t.TendonProp, t.NumStrands.ToString(CultureInfo.InvariantCulture), t.Bonding ?? "Bonded"]);
            loadRows.Add([tName, t.TransferLoadPattern ?? "PT_Init", t.FinalLoadPattern ?? "PT_Final", Fmt(t.JackingStress), t.JackLoc ?? "Both"]);
            lossRows.Add([tName, "Fixed", Fmt(t.ShortTermLoss), Fmt(t.LongTermLoss)]);
            created.Add(tName);
        }

        // Ensure PT load patterns exist (Transfer must be PrestressTransfer, Final must be Prestress)
        int nLp = 0; string[] existingLp = [];
        if (IsEtabs) _etabsModel!.LoadPatterns.GetNameList(ref nLp, ref existingLp);
        else _safeModel!.LoadPatterns.GetNameList(ref nLp, ref existingLp);
        var existingSet = new HashSet<string>(existingLp, StringComparer.OrdinalIgnoreCase);

        foreach (var lp in tendons.Select(x => x.TransferLoadPattern ?? "PT_Init").Distinct())
        {
            if (existingSet.Add(lp))
                DefineLoadPattern(lp, "PrestressTransfer", 0.0, true);
        }
        foreach (var lp in tendons.Select(x => x.FinalLoadPattern ?? "PT_Final").Distinct())
        {
            if (existingSet.Add(lp))
                DefineLoadPattern(lp, "Prestress", 0.0, true);
        }

        ApplyTableEdit(SafeTendonTables[0], connFields, connRows);
        ApplyTableEdit(SafeTendonTables[1], propFields, propRows);
        ApplyTableEdit(SafeTendonTables[2], loadFields, loadRows);
        ApplyTableEdit(SafeTendonTables[3], lossFields, lossRows);

        return new { count = created.Count, tendons = created };
    }

    // 3. csi_define_design_strips
    public object DefineDesignStrips(string action, List<DesignStripInput>? strips, string[]? deleteNames)
    {
        EnsureConnected();
        var act = action.Trim().ToLowerInvariant();
        if (act == "list")
        {
            int n = 0;
            string[] names = [];
            if (IsEtabs) _etabsModel!.DesignConcreteSlab.DesignStrip.GetNameList(ref n, ref names);
            else _safeModel!.DesignConcreteSlab.DesignStrip.GetNameList(ref n, ref names);
            return new { count = n, strips = names };
        }

        if (act == "delete")
        {
            var removed = new List<string>();
            foreach (var nm in deleteNames ?? [])
            {
                if (IsEtabs) CheckRet(_etabsModel!.DesignConcreteSlab.DesignStrip.Delete(nm), $"DesignStrip.Delete({nm})");
                else CheckRet(_safeModel!.DesignConcreteSlab.DesignStrip.Delete(nm), $"DesignStrip.Delete({nm})");
                removed.Add(nm);
            }
            return new { deleted = removed.Count, strips = removed };
        }

        if (act != "add" || strips is not { Count: > 0 })
            throw new ArgumentException("Cần action='list', 'delete', hoặc 'add' kèm danh sách strips.");

        var fields = new[]
        {
            "Name", "NumSegs", "StartPoint", "EndPoint",
            "WStartLeft", "WStartRight", "WEndLeft", "WEndRight", "AutoWiden", "Layer"
        };
        var rows = new List<string[]>();
        var created = new List<string>();

        foreach (var s in strips)
        {
            string p1 = "", p2 = "";
            if (IsEtabs)
            {
                CheckRet(_etabsModel!.PointObj.AddCartesian(s.X1, s.Y1, s.Z, ref p1), "PointObj.AddCartesian(S1)");
                CheckRet(_etabsModel.PointObj.AddCartesian(s.X2, s.Y2, s.Z, ref p2), "PointObj.AddCartesian(S2)");
            }
            else
            {
                CheckRet(_safeModel!.PointObj.AddCartesian(s.X1, s.Y1, s.Z, ref p1), "PointObj.AddCartesian(S1)");
                CheckRet(_safeModel.PointObj.AddCartesian(s.X2, s.Y2, s.Z, ref p2), "PointObj.AddCartesian(S2)");
            }

            rows.Add([
                s.Name, "1", p1, p2,
                Fmt(s.WStartLeft), Fmt(s.WStartRight), Fmt(s.WEndLeft), Fmt(s.WEndRight),
                s.AutoWiden ? "Yes" : "No", s.Layer ?? "A"
            ]);
            created.Add(s.Name);
        }

        ApplyTableEdit("Strip Object Connectivity", fields, rows);
        return new { count = created.Count, strips = created };
    }

    // 4. csi_assign_springs
    public object AssignSprings(
        string springType,
        string propName,
        double[] stiffness,
        string[]? targetNames,
        int nonlinearOption)
    {
        EnsureConnected();
        var st = springType.Trim().ToLowerInvariant();
        double u1 = stiffness.Length > 0 ? stiffness[0] : 0;
        double u2 = stiffness.Length > 1 ? stiffness[1] : 0;
        double u3 = stiffness.Length > 2 ? stiffness[2] : 0;
        int assigned = 0;

        switch (st)
        {
            case "area_spring":
                if (IsEtabs)
                    CheckRet(_etabsModel!.PropAreaSpring.SetAreaSpringProp(propName, u1, u2, u3, nonlinearOption, 1, "", 0, 0, -1, "", ""), $"SetAreaSpringProp({propName})");
                else
                    CheckRet(_safeModel!.PropAreaSpring.SetAreaSpringProp(propName, u1, u2, u3, nonlinearOption, 1, "", 0, 0, -1, "", ""), $"SetAreaSpringProp({propName})");

                foreach (var a in targetNames ?? [])
                {
                    if (IsEtabs) CheckRet(_etabsModel!.AreaObj.SetSpringAssignment(a, propName, ETABSv1.eItemType.Objects), $"Area.SetSpring({a})");
                    else CheckRet(_safeModel!.AreaObj.SetSpringAssignment(a, propName, SAFEv1.eItemType.Objects), $"Area.SetSpring({a})");
                    assigned++;
                }
                break;

            case "point_spring":
                double[] k6 = new double[6];
                for (int i = 0; i < Math.Min(6, stiffness.Length); i++) k6[i] = stiffness[i];
                if (IsEtabs)
                    CheckRet(_etabsModel!.PropPointSpring.SetPointSpringProp(propName, 1, ref k6, "Global", "", "", 0, -1, "", ""), $"SetPointSpringProp({propName})");
                else
                    CheckRet(_safeModel!.PropPointSpring.SetPointSpringProp(propName, 1, ref k6, "Global", "", "", 0, -1, "", ""), $"SetPointSpringProp({propName})");

                foreach (var p in targetNames ?? [])
                {
                    if (IsEtabs) CheckRet(_etabsModel!.PointObj.SetSpringAssignment(p, propName, ETABSv1.eItemType.Objects), $"Point.SetSpring({p})");
                    else CheckRet(_safeModel!.PointObj.SetSpringAssignment(p, propName, SAFEv1.eItemType.Objects), $"Point.SetSpring({p})");
                    assigned++;
                }
                break;

            case "line_spring":
                double r1 = stiffness.Length > 3 ? stiffness[3] : 0;
                if (IsEtabs)
                    CheckRet(_etabsModel!.PropLineSpring.SetLineSpringProp(propName, u1, u2, u3, r1, 0, nonlinearOption, -1, "", ""), $"SetLineSpringProp({propName})");
                else
                    CheckRet(_safeModel!.PropLineSpring.SetLineSpringProp(propName, u1, u2, u3, r1, 0, nonlinearOption, -1, "", ""), $"SetLineSpringProp({propName})");

                if (targetNames is { Length: > 0 })
                {
                    var rows = targetNames.Select(fn => new[] { fn, propName }).ToList();
                    ApplyTableEdit("Frame Assignments - Line Springs", ["UniqueName", "SpringProp"], rows);
                    assigned = rows.Count;
                }
                break;

            default:
                throw new ArgumentException("spring_type phải là 'area_spring', 'point_spring', hoặc 'line_spring'.");
        }

        return new { spring_type = st, prop_name = propName, assigned_count = assigned };
    }

    // 5. csi_add_openings
    public object AddOpenings(List<AreaInput>? openings, string[]? existingAreaNames, bool isOpening, string? dropPanelName, string? material, double? dropThickness)
    {
        EnsureConnected();
        var created = new List<string>();

        if (!string.IsNullOrWhiteSpace(dropPanelName) && !string.IsNullOrWhiteSpace(material) && dropThickness.HasValue)
        {
            if (IsEtabs)
                CheckRet(_etabsModel!.PropArea.SetSlab(dropPanelName, ETABSv1.eSlabType.Drop, ETABSv1.eShellType.ShellThin, material, dropThickness.Value), $"SetSlab.Drop({dropPanelName})");
            else
                CheckRet(_safeModel!.PropArea.SetSlab(dropPanelName, SAFEv1.eSlabType.Drop, SAFEv1.eShellType.ShellThin, material, dropThickness.Value), $"SetSlab.Drop({dropPanelName})");
        }

        if (openings is { Count: > 0 })
        {
            foreach (var op in openings)
            {
                int n = op.Points.Count;
                double[] x = op.Points.Select(p => p[0]).ToArray();
                double[] y = op.Points.Select(p => p[1]).ToArray();
                double[] z = op.Points.Select(p => p.Length > 2 ? p[2] : 0.0).ToArray();
                string name = op.Label ?? "";
                if (IsEtabs)
                {
                    CheckRet(_etabsModel!.AreaObj.AddByCoord(n, ref x, ref y, ref z, ref name, op.Section ?? "None", name), "AddByCoord(Opening)");
                    CheckRet(_etabsModel.AreaObj.SetOpening(name, true, ETABSv1.eItemType.Objects), $"SetOpening({name})");
                }
                else
                {
                    CheckRet(_safeModel!.AreaObj.AddByCoord(n, ref x, ref y, ref z, ref name, op.Section ?? "None", name), "AddByCoord(Opening)");
                    CheckRet(_safeModel.AreaObj.SetOpening(name, true, SAFEv1.eItemType.Objects), $"SetOpening({name})");
                }
                created.Add(name);
            }
        }

        foreach (var nm in existingAreaNames ?? [])
        {
            if (IsEtabs) CheckRet(_etabsModel!.AreaObj.SetOpening(nm, isOpening, ETABSv1.eItemType.Objects), $"SetOpening({nm})");
            else CheckRet(_safeModel!.AreaObj.SetOpening(nm, isOpening, SAFEv1.eItemType.Objects), $"SetOpening({nm})");
            created.Add(nm);
        }

        return new { count = created.Count, openings = created, drop_panel = dropPanelName };
    }

    // 6. csi_define_load_case
    public object DefineLoadCase(
        string name,
        string caseType,
        List<LoadCaseItemInput>? loads,
        string? baseCase,
        int maxModes,
        int minModes,
        string? initialCase,
        int geoNonlin,
        double creepCoeff,
        double shrinkageStrain,
        double ageAtLoad,
        double crackAge)
    {
        EnsureConnected();
        var ct = caseType.Trim().ToLowerInvariant();
        int nL = loads?.Count ?? 0;
        string[] lTypes = loads?.Select(l => l.LoadType).ToArray() ?? [];
        string[] lNames = loads?.Select(l => l.LoadName).ToArray() ?? [];
        double[] lSfs = loads?.Select(l => l.Sf).ToArray() ?? [];

        switch (ct)
        {
            case "static_linear":
                if (IsEtabs)
                {
                    CheckRet(_etabsModel!.LoadCases.StaticLinear.SetCase(name), $"StaticLinear.SetCase({name})");
                    if (nL > 0) CheckRet(_etabsModel.LoadCases.StaticLinear.SetLoads(name, nL, ref lTypes, ref lNames, ref lSfs), $"StaticLinear.SetLoads({name})");
                }
                else
                {
                    CheckRet(_safeModel!.LoadCases.StaticLinear.SetCase(name), $"StaticLinear.SetCase({name})");
                    if (nL > 0) CheckRet(_safeModel.LoadCases.StaticLinear.SetLoads(name, nL, ref lTypes, ref lNames, ref lSfs), $"StaticLinear.SetLoads({name})");
                }
                break;

            case "modal_eigen":
                int mx = maxModes > 0 ? maxModes : 12;
                int mn = minModes > 0 ? minModes : 1;
                if (IsEtabs)
                {
                    CheckRet(_etabsModel!.LoadCases.ModalEigen.SetCase(name), $"ModalEigen.SetCase({name})");
                    CheckRet(_etabsModel.LoadCases.ModalEigen.SetNumberModes(name, mx, mn), $"ModalEigen.SetNumberModes({name})");
                }
                else
                {
                    CheckRet(_safeModel!.LoadCases.ModalEigen.SetCase(name), $"ModalEigen.SetCase({name})");
                    CheckRet(_safeModel.LoadCases.ModalEigen.SetNumberModes(name, mx, mn), $"ModalEigen.SetNumberModes({name})");
                }
                break;

            case "hyperstatic":
                string bc = string.IsNullOrWhiteSpace(baseCase) ? "PT_Final" : baseCase!;
                if (IsEtabs)
                {
                    CheckRet(_etabsModel!.LoadCases.HyperStatic.SetCase(name), $"HyperStatic.SetCase({name})");
                    CheckRet(_etabsModel.LoadCases.HyperStatic.SetBaseCase(name, bc), $"HyperStatic.SetBaseCase({name})");
                }
                else
                {
                    CheckRet(_safeModel!.LoadCases.HyperStatic.SetCase(name), $"HyperStatic.SetCase({name})");
                    CheckRet(_safeModel.LoadCases.HyperStatic.SetBaseCase(name, bc), $"HyperStatic.SetBaseCase({name})");
                }
                break;

            case "nonlinear_static":
            case "nonlinear_cracked":
            case "nonlinear_longterm_cracked":
                if (IsEtabs)
                {
                    CheckRet(_etabsModel!.LoadCases.StaticNonlinear.SetCase(name), $"StaticNonlinear.SetCase({name})");
                    if (nL > 0) CheckRet(_etabsModel.LoadCases.StaticNonlinear.SetLoads(name, nL, ref lTypes, ref lNames, ref lSfs), $"StaticNonlinear.SetLoads({name})");
                    CheckRet(_etabsModel.LoadCases.StaticNonlinear.SetGeometricNonlinearity(name, geoNonlin), $"SetGeoNonlin({name})");
                    if (!string.IsNullOrWhiteSpace(initialCase))
                        CheckRet(_etabsModel.LoadCases.StaticNonlinear.SetInitialCase(name, initialCase), $"SetInitialCase({name})");
                }
                else
                {
                    CheckRet(_safeModel!.LoadCases.StaticNonlinear.SetCase(name), $"StaticNonlinear.SetCase({name})");
                    if (nL > 0) CheckRet(_safeModel.LoadCases.StaticNonlinear.SetLoads(name, nL, ref lTypes, ref lNames, ref lSfs), $"StaticNonlinear.SetLoads({name})");
                    CheckRet(_safeModel.LoadCases.StaticNonlinear.SetGeometricNonlinearity(name, geoNonlin), $"SetGeoNonlin({name})");
                    if (!string.IsNullOrWhiteSpace(initialCase))
                        CheckRet(_safeModel.LoadCases.StaticNonlinear.SetInitialCase(name, initialCase), $"SetInitialCase({name})");
                }

                if (ct is "nonlinear_cracked" or "nonlinear_longterm_cracked")
                {
                    bool isLt = ct == "nonlinear_longterm_cracked";
                    UpdateNonlinearCrackedRow(
                        name,
                        isLt,
                        ageAtLoad > 0 ? ageAtLoad : 28,
                        crackAge > 0 ? crackAge : 28,
                        isLt ? (creepCoeff > 0 ? creepCoeff : 2.0) : 0,
                        isLt ? (shrinkageStrain > 0 ? shrinkageStrain : 0.0003) : 0);
                }
                break;

            default:
                throw new ArgumentException("case_type phải là static_linear, modal_eigen, hyperstatic, nonlinear_static, nonlinear_cracked, hoặc nonlinear_longterm_cracked.");
        }

        return new { name, case_type = ct, load_count = nL };
    }

    private void UpdateNonlinearCrackedRow(string caseName, bool isLongTerm, double ageAtLoad, double crackAge, double creep, double shrnk)
    {
        const string tableKey = "Load Case Definitions - Nonlinear Static";
        int ver = 0, numRec = 0;
        string[] fields = [], data = [];
        int ret = IsEtabs
            ? _etabsModel!.DatabaseTables.GetTableForEditingArray(tableKey, "All", ref ver, ref fields, ref numRec, ref data)
            : _safeModel!.DatabaseTables.GetTableForEditingArray(tableKey, "All", ref ver, ref fields, ref numRec, ref data);
        CheckRet(ret, $"GetTableForEditingArray({tableKey})");

        int cols = fields.Length;
        int iName = Array.IndexOf(fields, "Name");
        int iCrack = Array.IndexOf(fields, "CrackedOpt");
        int iLt = Array.IndexOf(fields, "LongTermOpt");
        int iAge = Array.IndexOf(fields, "AgeAtLoad");
        int iCAge = Array.IndexOf(fields, "CrackAge");
        int iCreep = Array.IndexOf(fields, "CreepCoeff");
        int iShrnk = Array.IndexOf(fields, "ShrnkStrain");

        bool updated = false;
        var rows = new List<string[]>(numRec);
        for (int r = 0; r < numRec; r++)
        {
            var row = new string[cols];
            for (int c = 0; c < cols; c++) row[c] = data[r * cols + c] ?? "";
            if (!updated && iName >= 0 && row[iName].Equals(caseName, StringComparison.OrdinalIgnoreCase))
            {
                if (iLt >= 0) row[iLt] = isLongTerm ? "Yes" : "No";
                if (iAge >= 0) row[iAge] = Fmt(ageAtLoad);
                if (iCAge >= 0) row[iCAge] = Fmt(crackAge);
                if (iCreep >= 0) row[iCreep] = Fmt(creep);
                if (iShrnk >= 0) row[iShrnk] = Fmt(shrnk);
                updated = true;
            }
            rows.Add(row);
        }
        ApplyTableEdit(tableKey, fields, rows);
    }

    // 7. csi_set_analysis_options
    public object SetAnalysisOptions(
        string action,
        string[]? targetNames,
        double[]? modifiers,
        double? maxMeshSize,
        List<MassSourceLoadInput>? massLoads,
        bool? pDeltaInclude,
        bool? autoOffset,
        double? offsetLen1,
        double? offsetLen2,
        double? rigidZone,
        bool[]? releaseI,
        bool[]? releaseJ,
        string? massSourceName = null,
        List<MassSourceLoadInput>? pDeltaLoads = null)
    {
        EnsureConnected();
        var act = action.Trim().ToLowerInvariant();
        switch (act)
        {
            case "frame_modifiers":
                double[] fm = modifiers is { Length: >= 8 } ? modifiers[..8] : [1, 1, 1, 1, 0.35, 0.35, 1, 1];
                foreach (var n in targetNames ?? [])
                {
                    if (IsEtabs) CheckRet(_etabsModel!.FrameObj.SetModifiers(n, ref fm, ETABSv1.eItemType.Objects), $"Frame.SetModifiers({n})");
                    else CheckRet(_safeModel!.FrameObj.SetModifiers(n, ref fm, SAFEv1.eItemType.Objects), $"Frame.SetModifiers({n})");
                }
                return new { action = act, count = targetNames?.Length ?? 0, modifiers = fm };

            case "area_modifiers":
                double[] am = modifiers is { Length: >= 10 } ? modifiers[..10] : [1, 1, 1, 0.25, 0.25, 0.25, 1, 1, 1, 1];
                foreach (var n in targetNames ?? [])
                {
                    if (IsEtabs) CheckRet(_etabsModel!.AreaObj.SetModifiers(n, ref am, ETABSv1.eItemType.Objects), $"Area.SetModifiers({n})");
                    else CheckRet(_safeModel!.AreaObj.SetModifiers(n, ref am, SAFEv1.eItemType.Objects), $"Area.SetModifiers({n})");
                }
                return new { action = act, count = targetNames?.Length ?? 0, modifiers = am };

            case "frame_end_offset":
                bool ao = autoOffset ?? true;
                double l1 = offsetLen1 ?? 0, l2 = offsetLen2 ?? 0, rz = rigidZone ?? 0.5;
                foreach (var n in targetNames ?? [])
                {
                    if (IsEtabs) CheckRet(_etabsModel!.FrameObj.SetEndLengthOffset(n, ao, l1, l2, rz, ETABSv1.eItemType.Objects), $"SetEndLengthOffset({n})");
                    else CheckRet(_safeModel!.FrameObj.SetEndLengthOffset(n, ao, l1, l2, rz, SAFEv1.eItemType.Objects), $"SetEndLengthOffset({n})");
                }
                return new { action = act, count = targetNames?.Length ?? 0, auto_offset = ao, rz };

            case "frame_releases":
                bool[] ii = releaseI is { Length: >= 6 } ? releaseI[..6] : [false, false, false, false, true, true];
                bool[] jj = releaseJ is { Length: >= 6 } ? releaseJ[..6] : [false, false, false, false, true, true];
                double[] sv = new double[6], ev = new double[6];
                foreach (var n in targetNames ?? [])
                {
                    if (IsEtabs) CheckRet(_etabsModel!.FrameObj.SetReleases(n, ref ii, ref jj, ref sv, ref ev, ETABSv1.eItemType.Objects), $"SetReleases({n})");
                    else CheckRet(_safeModel!.FrameObj.SetReleases(n, ref ii, ref jj, ref sv, ref ev, SAFEv1.eItemType.Objects), $"SetReleases({n})");
                }
                return new { action = act, count = targetNames?.Length ?? 0 };

            case "auto_mesh":
                double msz = maxMeshSize ?? 1.0;
                ApplyTableEdit(
                    "Analysis Options - Automatic Mesh Settings for Floors",
                    ["MeshOpt", "Localized", "MergeJoints", "MaxMeshSize"],
                    [["General", "Yes", "Yes", Fmt(msz)]]);
                return new { action = act, max_mesh_size = msz };

            case "mass_source":
                var items = massLoads ?? [new("Dead", 1.0), new("SDL", 1.0), new("Live", 0.5)];
                string msName = string.IsNullOrWhiteSpace(massSourceName) ? "MsSrc1" : massSourceName;
                var mFields = new[] { "Name", "IsDefault", "IncLateral", "IncVertical", "LumpMass", "SourceSelf", "SourceAdded", "SourceLoads", "LoadPattern", "Multiplier" };
                var mRows = items.Select((x, idx) => idx == 0
                    ? new[] { msName, "Yes", "Yes", "No", "Yes", "No", "No", "Yes", x.LoadPattern, Fmt(x.Multiplier) }
                    : new[] { msName, "", "", "", "", "", "", "", x.LoadPattern, Fmt(x.Multiplier) }).ToList();
                ApplyTableEdit("Mass Source Definition", mFields, mRows);
                return new { action = act, name = msName, count = mRows.Count };

            case "p_delta":
                bool inc = pDeltaInclude ?? true;
                if (inc)
                {
                    var pdItems = pDeltaLoads;
                    if (pdItems is not { Count: > 0 })
                    {
                        pdItems = [];
                        int nLp = 0; string[] lps = [];
                        if (IsEtabs) _etabsModel!.LoadPatterns.GetNameList(ref nLp, ref lps);
                        else _safeModel!.LoadPatterns.GetNameList(ref nLp, ref lps);
                        double swMult = 0.0;
                        bool hasActiveSw = (lps ?? []).Contains("SW", StringComparer.OrdinalIgnoreCase);
                        if (hasActiveSw)
                        {
                            if (IsEtabs) _etabsModel!.LoadPatterns.GetSelfWTMultiplier("SW", ref swMult);
                            else _safeModel!.LoadPatterns.GetSelfWTMultiplier("SW", ref swMult);
                        }
                        if (hasActiveSw && swMult > 0)
                            pdItems.Add(new("SW", 1.2));
                        else if ((lps ?? []).Contains("Dead", StringComparer.OrdinalIgnoreCase))
                            pdItems.Add(new("Dead", 1.2));
                        if ((lps ?? []).Contains("SDL", StringComparer.OrdinalIgnoreCase))
                            pdItems.Add(new("SDL", 1.2));
                        if (pdItems.Count == 0)
                            pdItems.Add(new("Dead", 1.2));
                    }
                    var pdRows = pdItems.Select(x => new[] { x.LoadPattern, Fmt(x.Multiplier), "0.001", "Iterative Based on Loads" }).ToList();
                    ApplyTableEdit(
                        "P-Delta Option Definition",
                        ["LoadPattern", "ScaleFactor", "RelConTol", "AutoMethod"],
                        pdRows);
                    return new { action = act, p_delta_enabled = true, loads = pdItems };
                }
                else
                {
                    ApplyTableEdit("P-Delta Option Definition", ["LoadPattern", "ScaleFactor", "RelConTol", "AutoMethod"], []);
                    return new { action = act, p_delta_enabled = false };
                }

            case "cracking_options":
                double minTen = modifiers is { Length: > 0 } ? modifiers[0] : 0.0018;
                double minComp = modifiers is { Length: > 1 } ? modifiers[1] : 0.0;
                ApplyTableEdit(
                    "Analysis Options - Cracking Analysis Options",
                    ["ReinfSource", "MinTenRat", "MinCompRat"],
                    [["From Finite Element Based Design", Fmt(minTen), Fmt(minComp)]]);
                return new { action = act, min_ten_rat = minTen, min_comp_rat = minComp };

            default:
                throw new ArgumentException("action phải là frame_modifiers, area_modifiers, frame_end_offset, frame_releases, auto_mesh, mass_source, p_delta, hoặc cracking_options.");
        }
    }

    // 8. csi_assign_pier_spandrel
    public object AssignPierSpandrel(string labelType, string labelName, string[]? areaNames, string[]? frameNames)
    {
        EnsureConnected();
        var lt = labelType.Trim().ToLowerInvariant();
        if (lt == "pier")
        {
            int nP = 0; string[] pList = [];
            if (IsEtabs) _etabsModel!.PierLabel.GetNameList(ref nP, ref pList);
            else _safeModel!.PierLabel.GetNameList(ref nP, ref pList);
            if (!pList.Contains(labelName, StringComparer.OrdinalIgnoreCase))
            {
                if (IsEtabs) CheckRet(_etabsModel!.PierLabel.SetPier(labelName), $"SetPier({labelName})");
                else CheckRet(_safeModel!.PierLabel.SetPier(labelName), $"SetPier({labelName})");
            }

            foreach (var a in areaNames ?? [])
            {
                if (IsEtabs) CheckRet(_etabsModel!.AreaObj.SetPier(a, labelName, ETABSv1.eItemType.Objects), $"Area.SetPier({a})");
                else CheckRet(_safeModel!.AreaObj.SetPier(a, labelName, SAFEv1.eItemType.Objects), $"Area.SetPier({a})");
            }
            foreach (var f in frameNames ?? [])
            {
                if (IsEtabs) CheckRet(_etabsModel!.FrameObj.SetPier(f, labelName, ETABSv1.eItemType.Objects), $"Frame.SetPier({f})");
                else CheckRet(_safeModel!.FrameObj.SetPier(f, labelName, SAFEv1.eItemType.Objects), $"Frame.SetPier({f})");
            }
        }
        else if (lt == "spandrel")
        {
            int nS = 0; string[] sList = []; bool[] sMulti = [];
            if (IsEtabs) _etabsModel!.SpandrelLabel.GetNameList(ref nS, ref sList, ref sMulti);
            else _safeModel!.SpandrelLabel.GetNameList(ref nS, ref sList, ref sMulti);
            if (!sList.Contains(labelName, StringComparer.OrdinalIgnoreCase))
            {
                if (IsEtabs) CheckRet(_etabsModel!.SpandrelLabel.SetSpandrel(labelName, false), $"SetSpandrel({labelName})");
                else CheckRet(_safeModel!.SpandrelLabel.SetSpandrel(labelName, false), $"SetSpandrel({labelName})");
            }

            foreach (var a in areaNames ?? [])
            {
                if (IsEtabs) CheckRet(_etabsModel!.AreaObj.SetSpandrel(a, labelName, ETABSv1.eItemType.Objects), $"Area.SetSpandrel({a})");
                else CheckRet(_safeModel!.AreaObj.SetSpandrel(a, labelName, SAFEv1.eItemType.Objects), $"Area.SetSpandrel({a})");
            }
            foreach (var f in frameNames ?? [])
            {
                if (IsEtabs) CheckRet(_etabsModel!.FrameObj.SetSpandrel(f, labelName, ETABSv1.eItemType.Objects), $"Frame.SetSpandrel({f})");
                else CheckRet(_safeModel!.FrameObj.SetSpandrel(f, labelName, SAFEv1.eItemType.Objects), $"Frame.SetSpandrel({f})");
            }
        }
        else
        {
            throw new ArgumentException("label_type phải là 'pier' hoặc 'spandrel'.");
        }

        return new { label_type = lt, label_name = labelName, areas = areaNames?.Length ?? 0, frames = frameNames?.Length ?? 0 };
    }

    // 9. csi_run_slab_design
    public object RunSlabDesign(string action, string? codeName, string[]? strengthCombos, string[]? serviceCombos, int limit, string? exportCsvPath)
    {
        EnsureConnected();
        var act = action.Trim().ToLowerInvariant();
        int lim = limit > 0 ? limit : 100;

        if (act == "set_combos")
        {
            var rows = new List<string[]>();
            foreach (var c in strengthCombos ?? []) rows.Add(["Strength", c]);
            foreach (var c in serviceCombos ?? []) rows.Add(["Service", c]);
            if (rows.Count > 0) ApplyTableEdit("Concrete Slab Design Load Combination Data", ["ComboType", "ComboName"], rows);
            return new { action = act, count = rows.Count };
        }

        if (act == "set_code")
        {
            if (string.IsNullOrWhiteSpace(codeName)) throw new ArgumentException("Cần truyền code_name khi action='set_code'.");
            if (IsEtabs) CheckRet(_etabsModel!.DesignConcrete.SetCode(codeName), $"SetCode({codeName})");
            else
            {
                // In SAFE, ensure the code preference table is active / touch it if present
                string prefKey = $"Concrete Design Preferences - {codeName}";
                var keys = GetAllTableKeys(prefKey);
                if (keys.Count == 0)
                    throw new ArgumentException($"Không tìm thấy bảng thiết kế '{prefKey}' trong SAFE.");
            }
            return new { action = act, code = codeName };
        }

        if (act == "run")
        {
            if (IsEtabs) CheckRet(_etabsModel!.DesignConcreteSlab.StartSlabDesign(), "StartSlabDesign");
            else CheckRet(_safeModel!.DesignConcreteSlab.StartSlabDesign(), "StartSlabDesign");
            return new { action = "run", status = "completed" };
        }

        if (act == "summary")
            return GetTable("Concrete Slab Design Summary - Flexure and Shear Data", null, null, lim, exportCsvPath);

        if (act == "detail")
            return GetTable("Concrete Slab Design - Flexure and Shear Data", null, null, lim, exportCsvPath);

        if (act == "punching")
            return GetTable("Concrete Slab Design - Punching Shear Data", null, null, lim, exportCsvPath);

        if (act == "stress_transfer")
            return GetTable("Concrete Slab Design - Flexural Stress Check - Transfer", null, null, lim, exportCsvPath);

        if (act == "stress_normal")
            return GetTable("Concrete Slab Design - Flexural Stress Check - Normal", null, null, lim, exportCsvPath);

        if (act == "stress_longterm")
            return GetTable("Concrete Slab Design - Flexural Stress Check - Long Term", null, null, lim, exportCsvPath);

        throw new ArgumentException("action phải là set_code, set_combos, run, summary, detail, punching, stress_transfer, stress_normal, hoặc stress_longterm.");
    }

    // 10. csi_run_wall_design
    public object RunWallDesign(string action, string[]? strengthCombos, int limit)
    {
        EnsureConnected();
        var act = action.Trim().ToLowerInvariant();
        if (act == "set_combos")
        {
            foreach (var c in strengthCombos ?? [])
            {
                if (IsEtabs) CheckRet(_etabsModel!.DesignShearWall.SetComboStrength(c, true), $"SetComboStrength({c})");
                else CheckRet(_safeModel!.DesignShearWall.SetComboStrength(c, true), $"SetComboStrength({c})");
            }
            return new { action = act, count = strengthCombos?.Length ?? 0 };
        }

        if (act == "pier_summary")
        {
            var tk = FindActiveDesignTable("Shear Wall Pier Design Summary - ") ?? "Shear Wall Pier Design Summary";
            return GetTable(tk, null, null, limit > 0 ? limit : 100, null);
        }

        if (act == "spandrel_summary")
        {
            var tk = FindActiveDesignTable("Shear Wall Spandrel Design Summary - ") ?? "Shear Wall Spandrel Design Summary";
            return GetTable(tk, null, null, limit > 0 ? limit : 100, null);
        }

        throw new ArgumentException("action phải là set_combos, pier_summary, hoặc spandrel_summary.");
    }

    private string? FindActiveDesignTable(string prefix)
    {
        int n = 0; string[] keys = [], names = []; int[] imp = []; bool[] empty = [];
        if (IsEtabs) _etabsModel!.DatabaseTables.GetAllTables(ref n, ref keys, ref names, ref imp, ref empty);
        else _safeModel!.DatabaseTables.GetAllTables(ref n, ref keys, ref names, ref imp, ref empty);

        for (int i = 0; i < n; i++)
        {
            if (keys[i].StartsWith(prefix, StringComparison.OrdinalIgnoreCase) && !empty[i])
                return keys[i];
        }
        return keys.FirstOrDefault(k => k.StartsWith(prefix, StringComparison.OrdinalIgnoreCase));
    }

    private List<string> GetAllTableKeys(string? keyword)
    {
        int n = 0; string[] keys = [], names = []; int[] imp = []; bool[] empty = [];
        if (IsEtabs) _etabsModel!.DatabaseTables.GetAllTables(ref n, ref keys, ref names, ref imp, ref empty);
        else _safeModel!.DatabaseTables.GetAllTables(ref n, ref keys, ref names, ref imp, ref empty);

        return string.IsNullOrWhiteSpace(keyword)
            ? keys.ToList()
            : keys.Where(k => k.Contains(keyword, StringComparison.OrdinalIgnoreCase)).ToList();
    }

    // 11. csi_list_tables
    public object ListTables(string? keyword, string? tableKey)
    {
        EnsureConnected();
        if (!string.IsNullOrWhiteSpace(tableKey))
        {
            int tv = 0, nf = 0; string[] fk = [], fn = [], desc = [], units = []; bool[] isKey = [];
            int ret = IsEtabs
                ? _etabsModel!.DatabaseTables.GetAllFieldsInTable(tableKey, ref tv, ref nf, ref fk, ref fn, ref desc, ref units, ref isKey)
                : _safeModel!.DatabaseTables.GetAllFieldsInTable(tableKey, ref tv, ref nf, ref fk, ref fn, ref desc, ref units, ref isKey);
            CheckRet(ret, $"GetAllFieldsInTable({tableKey})");
            return new { table_key = tableKey, field_count = nf, fields = fk };
        }

        var matched = GetAllTableKeys(keyword);
        return new { count = matched.Count, tables = matched };
    }

    // 12. csi_get_results
    public object GetResults(string resultType, string[]? fields, int limit, string? exportCsvPath, string[]? outputCases = null)
    {
        EnsureConnected();
        var rt = resultType.Trim().ToLowerInvariant();

        if (rt == "frame_forces")
            return GetMergedFrameForces(limit, exportCsvPath, outputCases);

        if (rt == "shell_forces")
        {
            foreach (var tbl in new[] { "Element Forces - Area Shells", "Shell Forces - Layered", "Element Forces - Shells" })
            {
                try
                {
                    var r = GetTable(tbl, null, fields, limit, exportCsvPath, outputCases);
                    return r;
                }
                catch { }
            }
            throw new InvalidOperationException("Không xuất được bảng nội lực shell (Area Shells / Layered / Shells).");
        }

        string? primary = rt switch
        {
            "base_reactions" => "Base Reactions",
            "joint_reactions" => "Joint Reactions",
            "joint_displacements" => IsSafe ? "Joint Displacements (Including Internal Mesh Joints)" : "Joint Displacements",
            "pier_forces" => "Pier Forces",
            "story_drifts" => "Story Drifts",
            "modal_periods" => "Modal Periods And Frequencies",
            "modal_mass_ratios" => "Modal Participating Mass Ratios",
            "centers_mass_rigidity" => "Centers Of Mass And Rigidity",
            "story_forces" => "Story Forces",
            "strip_forces" => "Strip Forces",
            "strip_forces_summary" => "Strip Forces Summary",
            "punching_shear" => "Concrete Slab Design - Punching Shear Data",
            "slab_design" => "Concrete Slab Design Summary - Flexure and Shear Data",
            "slab_stress_transfer" => "Concrete Slab Design - Flexural Stress Check - Transfer",
            "slab_stress_normal" => "Concrete Slab Design - Flexural Stress Check - Normal",
            "slab_stress_longterm" => "Concrete Slab Design - Flexural Stress Check - Long Term",
            "tendon_elongation" => "Tendon  - Total Elongation",
            "column_design" => FindActiveDesignTable("Concrete Column Design Summary - "),
            "beam_design" => FindActiveDesignTable("Concrete Beam Design Summary - "),
            "wall_pier_design" => FindActiveDesignTable("Concrete Pier Design Summary - ") ?? FindActiveDesignTable("Shear Wall Pier Design Summary - "),
            "beam_connectivity" => "Beam Object Connectivity",
            "column_connectivity" => "Column Object Connectivity",
            "point_connectivity" => "Point Object Connectivity",
            "frame_summary" => "Frame Assignments - Summary",
            _ => null
        };

        if (primary is null)
            throw new ArgumentException($"result_type '{resultType}' không hỗ trợ.");

        return GetTable(primary, null, fields, limit, exportCsvPath, outputCases);
    }

    private object GetMergedFrameForces(int limit, string? exportCsvPath, string[]? outputCases)
    {
        SelectOutputCasesAndCombos(outputCases);
        string[] outFields = ["ElementType", "Story", "Label", "UniqueName", "OutputCase", "CaseType", "StepType", "Station", "P", "V2", "V3", "T", "M2", "M3"];
        var sources = new (string elType, string tblKey)[]
        {
            ("Beam", "Element Forces - Beams"),
            ("Column", "Element Forces - Columns"),
            ("Brace", "Element Forces - Braces"),
        };

        int maxJson = limit > 0 ? limit : 100;
        var previewRows = new List<Dictionary<string, string?>>();
        var countsByType = new Dictionary<string, int>();
        int total = 0;

        StreamWriter? csvWriter = null;
        if (!string.IsNullOrWhiteSpace(exportCsvPath))
        {
            var dir = Path.GetDirectoryName(exportCsvPath);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            csvWriter = new StreamWriter(exportCsvPath, false, new UTF8Encoding(true));
            csvWriter.WriteLine(string.Join(",", outFields));
        }

        try
        {
            foreach (var (elType, tblKey) in sources)
            {
                string[] req = [], inc = [], data = [];
                int ver = 0, numRec = 0;
                int ret = IsEtabs
                    ? _etabsModel!.DatabaseTables.GetTableForDisplayArray(tblKey, ref req, "All", ref ver, ref inc, ref numRec, ref data)
                    : _safeModel!.DatabaseTables.GetTableForDisplayArray(tblKey, ref req, "All", ref ver, ref inc, ref numRec, ref data);
                if (ret != 0 || inc.Length == 0 || numRec == 0)
                    continue;

                countsByType[elType] = numRec;
                int cols = inc.Length;
                var idxMap = new int[outFields.Length];
                idxMap[0] = -1;
                for (int i = 1; i < outFields.Length; i++)
                {
                    string f = outFields[i];
                    int ix = Array.FindIndex(inc, c => c.Equals(f, StringComparison.OrdinalIgnoreCase));
                    if (ix < 0 && f == "Label")
                        ix = Array.FindIndex(inc, c => c.Equals(elType, StringComparison.OrdinalIgnoreCase) || c.Equals("Beam", StringComparison.OrdinalIgnoreCase) || c.Equals("Column", StringComparison.OrdinalIgnoreCase));
                    idxMap[i] = ix;
                }

                for (int r = 0; r < numRec; r++)
                {
                    int off = r * cols;
                    if (csvWriter is not null)
                    {
                        var vals = new string[outFields.Length];
                        vals[0] = elType;
                        for (int i = 1; i < outFields.Length; i++)
                            vals[i] = EscapeCsv(idxMap[i] >= 0 ? (data[off + idxMap[i]] ?? "") : "");
                        csvWriter.WriteLine(string.Join(",", vals));
                    }
                    if (previewRows.Count < maxJson)
                    {
                        var dict = new Dictionary<string, string?>(outFields.Length) { ["ElementType"] = elType };
                        for (int i = 1; i < outFields.Length; i++)
                            dict[outFields[i]] = idxMap[i] >= 0 ? data[off + idxMap[i]] : "";
                        previewRows.Add(dict);
                    }
                    total++;
                }
            }
        }
        finally
        {
            csvWriter?.Dispose();
        }

        return new
        {
            table_key = "Merged Element Forces (Beams + Columns + Braces)",
            total_records = total,
            counts_by_type = countsByType,
            returned_records = previewRows.Count,
            fields = outFields,
            exported_csv = exportCsvPath,
            output_cases = outputCases,
            rows = previewRows
        };
    }

    // 13. csi_export_model
    public object ExportModel(string filePath, string? format)
    {
        EnsureConnected();
        var dir = Path.GetDirectoryName(filePath);
        if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);

        var fmt = (format ?? Path.GetExtension(filePath).TrimStart('.')).Trim().ToLowerInvariant();
        if (IsEtabs)
        {
            var ft = fmt switch
            {
                "xlsx" or "excel" => ETABSv1.eFileTypeIO.DBTablesExcel,
                "xml" => ETABSv1.eFileTypeIO.DBTablesXML,
                "txt" => ETABSv1.eFileTypeIO.DBTablesText,
                _ => ETABSv1.eFileTypeIO.TextFile // .e2k / .f2k
            };
            CheckRet(_etabsModel!.File.ExportFile(filePath, ft), $"ExportFile({filePath})");
        }
        else
        {
            var ft = fmt switch
            {
                "xlsx" or "excel" => SAFEv1.eFileTypeIO.DBTablesExcel,
                "xml" => SAFEv1.eFileTypeIO.DBTablesXML,
                "txt" => SAFEv1.eFileTypeIO.DBTablesText,
                _ => SAFEv1.eFileTypeIO.TextFile // .f2k
            };
            CheckRet(_safeModel!.File.ExportFile(filePath, ft), $"ExportFile({filePath})");
        }

        return new { exported = true, path = filePath, format = fmt };
    }

    // 14. csi_capture_window (PrintWindow PW_RENDERFULLCONTENT first -> never captures IDE!)
    [DllImport("user32.dll")]
    private static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);

    [DllImport("user32.dll")]
    private static extern bool GetClientRect(IntPtr hWnd, out RECT lpRect);

    [DllImport("user32.dll")]
    private static extern bool ClientToScreen(IntPtr hWnd, ref POINT lpPoint);

    [DllImport("user32.dll")]
    private static extern bool SetForegroundWindow(IntPtr hWnd);

    [DllImport("user32.dll")]
    private static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

    [DllImport("user32.dll")]
    private static extern bool PrintWindow(IntPtr hWnd, IntPtr hdcBlt, uint nFlags);

    [DllImport("user32.dll")]
    private static extern IntPtr GetForegroundWindow();

    [DllImport("user32.dll")]
    private static extern bool BringWindowToTop(IntPtr hWnd);

    [StructLayout(LayoutKind.Sequential)]
    private struct RECT { public int Left, Top, Right, Bottom; }

    [StructLayout(LayoutKind.Sequential)]
    private struct POINT { public int X, Y; }

    private static bool IsViewportMostlyBlank(Bitmap bmp)
    {
        // Sample the middle-right region (Plan + 3D OpenGL/DirectX canvases)
        int x0 = bmp.Width / 4, x1 = Math.Max(x0 + 1, bmp.Width - bmp.Width / 16);
        int y0 = bmp.Height / 5, y1 = Math.Max(y0 + 1, bmp.Height - bmp.Height / 10);
        int stepX = Math.Max(1, (x1 - x0) / 24);
        int stepY = Math.Max(1, (y1 - y0) / 16);
        int samples = 0, blank = 0;
        for (int y = y0; y < y1; y += stepY)
        {
            for (int x = x0; x < x1; x += stepX)
            {
                var px = bmp.GetPixel(x, y);
                samples++;
                bool isWhite = px.R > 250 && px.G > 250 && px.B > 250;
                bool isBlack = px.R < 10 && px.G < 10 && px.B < 10;
                if (isWhite || isBlack) blank++;
            }
        }
        return samples > 0 && (double)blank / samples > 0.94;
    }

    public object CaptureWindow(string outputPath, string? app, bool clientOnly = false, int cropTop = 0, int cropBottom = 0)
    {
        string targetProc = (app ?? (_activeApp == "etabs" ? "ETABS" : "SAFE")).Trim().ToUpperInvariant();
        var proc = Process.GetProcessesByName(targetProc).FirstOrDefault(p => p.MainWindowHandle != IntPtr.Zero)
            ?? throw new InvalidOperationException($"Không tìm thấy cửa sổ tiến trình '{targetProc}'.");

        IntPtr hWnd = proc.MainWindowHandle;
        if (IsEtabs || IsSafe)
        {
            try { RefreshView(); } catch { }
        }
        if (!GetWindowRect(hWnd, out var rect))
            throw new InvalidOperationException("Không đọc được tọa độ cửa sổ.");

        int w = Math.Max(1, rect.Right - rect.Left);
        int h = Math.Max(1, rect.Bottom - rect.Top);

        var dir = Path.GetDirectoryName(outputPath);
        if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);

        string method = "PrintWindow";
        bool foregroundVerified = true;
        string? warning = null;

        using var fullBmp = new Bitmap(w, h, PixelFormat.Format32bppArgb);
        bool okPw;
        using (var g = Graphics.FromImage(fullBmp))
        {
            IntPtr hdc = g.GetHdc();
            okPw = PrintWindow(hWnd, hdc, 2 /* PW_RENDERFULLCONTENT */);
            g.ReleaseHdc(hdc);
        }

        // OpenGL/DirectX canvases in ETABS/SAFE often render solid white under PrintWindow -> fall back to verified foreground CopyFromScreen
        if (!okPw || IsViewportMostlyBlank(fullBmp))
        {
            method = "CopyFromScreen";
            ShowWindow(hWnd, 9); // SW_RESTORE
            BringWindowToTop(hWnd);
            SetForegroundWindow(hWnd);
            Thread.Sleep(550);
            foregroundVerified = (GetForegroundWindow() == hWnd);
            if (!foregroundVerified)
                warning = $"Cửa sổ '{targetProc}' chưa ở foreground khi CopyFromScreen (có thể bị che bởi cửa sổ khác).";
            if (GetWindowRect(hWnd, out var r2))
            {
                rect = r2;
                w = Math.Max(1, rect.Right - rect.Left);
                h = Math.Max(1, rect.Bottom - rect.Top);
            }
            using var g = Graphics.FromImage(fullBmp);
            g.CopyFromScreen(rect.Left, rect.Top, 0, 0, new Size(Math.Min(w, fullBmp.Width), Math.Min(h, fullBmp.Height)), CopyPixelOperation.SourceCopy);
        }

        int srcX = 0, srcY = 0, dstW = fullBmp.Width, dstH = fullBmp.Height;
        if (clientOnly && GetClientRect(hWnd, out var cRect))
        {
            POINT pt = new() { X = 0, Y = 0 };
            if (ClientToScreen(hWnd, ref pt))
            {
                srcX = Math.Clamp(pt.X - rect.Left, 0, fullBmp.Width - 1);
                srcY = Math.Clamp(pt.Y - rect.Top, 0, fullBmp.Height - 1);
                dstW = Math.Clamp(cRect.Right - cRect.Left, 1, fullBmp.Width - srcX);
                dstH = Math.Clamp(cRect.Bottom - cRect.Top, 1, fullBmp.Height - srcY);
            }
        }
        if (cropTop > 0)
        {
            srcY = Math.Min(srcY + cropTop, fullBmp.Height - 1);
            dstH = Math.Max(1, dstH - cropTop);
        }
        if (cropBottom > 0)
        {
            dstH = Math.Max(1, dstH - cropBottom);
        }
        dstW = Math.Clamp(dstW, 1, fullBmp.Width - srcX);
        dstH = Math.Clamp(dstH, 1, fullBmp.Height - srcY);

        using var outBmp = (srcX == 0 && srcY == 0 && dstW == fullBmp.Width && dstH == fullBmp.Height)
            ? (Bitmap)fullBmp.Clone()
            : fullBmp.Clone(new Rectangle(srcX, srcY, dstW, dstH), fullBmp.PixelFormat);
        outBmp.Save(outputPath, ImageFormat.Png);
        return new { captured = true, app = targetProc, method, foreground_verified = foregroundVerified, warning, path = outputPath, width = dstW, height = dstH, client_only = clientOnly, crop_top = cropTop, crop_bottom = cropBottom };
    }

    // 15. csi_get_objects
    public object GetObjects(
        string action,
        string? objectType,
        string? story,
        string? section,
        double? zElevation,
        double tol,
        string? groupName,
        string[]? objectNames,
        int limit = 200,
        bool includeCoords = false)
    {
        EnsureConnected();
        var act = action.Trim().ToLowerInvariant();
        if (act == "list_groups")
        {
            int n = 0; string[] names = [];
            if (IsEtabs) _etabsModel!.GroupDef.GetNameList(ref n, ref names);
            else _safeModel!.GroupDef.GetNameList(ref n, ref names);
            return new { count = n, groups = names };
        }

        if (act == "create_group")
        {
            if (string.IsNullOrWhiteSpace(groupName)) throw new ArgumentException("Cần truyền group_name.");
            if (IsEtabs) CheckRet(_etabsModel!.GroupDef.SetGroup(groupName), $"SetGroup({groupName})");
            else CheckRet(_safeModel!.GroupDef.SetGroup(groupName), $"SetGroup({groupName})");
            return new { created = true, group_name = groupName };
        }

        if (act == "assign_group")
        {
            if (string.IsNullOrWhiteSpace(groupName)) throw new ArgumentException("Cần truyền group_name.");
            var ot = (objectType ?? "frame").Trim().ToLowerInvariant();
            int assigned = 0;
            foreach (var nm in objectNames ?? [])
            {
                if (ot == "point")
                {
                    if (IsEtabs) CheckRet(_etabsModel!.PointObj.SetGroupAssign(nm, groupName, false, ETABSv1.eItemType.Objects), $"Point.SetGroupAssign({nm})");
                    else CheckRet(_safeModel!.PointObj.SetGroupAssign(nm, groupName, false, SAFEv1.eItemType.Objects), $"Point.SetGroupAssign({nm})");
                }
                else if (ot == "area")
                {
                    if (IsEtabs) CheckRet(_etabsModel!.AreaObj.SetGroupAssign(nm, groupName, false, ETABSv1.eItemType.Objects), $"Area.SetGroupAssign({nm})");
                    else CheckRet(_safeModel!.AreaObj.SetGroupAssign(nm, groupName, false, SAFEv1.eItemType.Objects), $"Area.SetGroupAssign({nm})");
                }
                else
                {
                    if (IsEtabs) CheckRet(_etabsModel!.FrameObj.SetGroupAssign(nm, groupName, false, ETABSv1.eItemType.Objects), $"Frame.SetGroupAssign({nm})");
                    else CheckRet(_safeModel!.FrameObj.SetGroupAssign(nm, groupName, false, SAFEv1.eItemType.Objects), $"Frame.SetGroupAssign({nm})");
                }
                assigned++;
            }
            return new { group_name = groupName, object_type = ot, assigned_count = assigned };
        }

        if (act != "list")
            throw new ArgumentException("action phải là list, list_groups, create_group, hoặc assign_group.");

        var type = (objectType ?? "frame").Trim().ToLowerInvariant();
        if (type == "point")
        {
            int n = 0; string[] names = [];
            if (IsEtabs) _etabsModel!.PointObj.GetNameList(ref n, ref names);
            else _safeModel!.PointObj.GetNameList(ref n, ref names);

            var matched = new List<object>();
            foreach (var nm in names)
            {
                double x = 0, y = 0, z = 0;
                if (IsEtabs) _etabsModel!.PointObj.GetCoordCartesian(nm, ref x, ref y, ref z);
                else _safeModel!.PointObj.GetCoordCartesian(nm, ref x, ref y, ref z);
                if (!zElevation.HasValue || Math.Abs(z - zElevation.Value) <= tol)
                    matched.Add(new { name = nm, x, y, z });
            }
            var retPts = limit <= 0 ? matched : matched.Take(limit).ToList();
            return new { object_type = "point", count = matched.Count, returned_count = retPts.Count, truncated = retPts.Count < matched.Count, items = retPts };
        }

        if (type == "area")
        {
            int n = 0; string[] names = [];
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

            var matched = new List<object>();
            foreach (var nm in names)
            {
                string prop = "";
                if (IsEtabs) _etabsModel!.AreaObj.GetProperty(nm, ref prop);
                else _safeModel!.AreaObj.GetProperty(nm, ref prop);
                if (string.IsNullOrWhiteSpace(section) || prop.Equals(section, StringComparison.OrdinalIgnoreCase))
                {
                    if (includeCoords)
                    {
                        string lbl = "", st = "";
                        if (IsEtabs) _etabsModel!.AreaObj.GetLabelFromName(nm, ref lbl, ref st);
                        else _safeModel!.AreaObj.GetLabelFromName(nm, ref lbl, ref st);
                        int np = 0; string[] pts = [];
                        if (IsEtabs) _etabsModel!.AreaObj.GetPoints(nm, ref np, ref pts);
                        else _safeModel!.AreaObj.GetPoints(nm, ref np, ref pts);
                        var coords = new List<double[]>();
                        foreach (var p in pts ?? [])
                        {
                            double x = 0, y = 0, z = 0;
                            if (IsEtabs) _etabsModel!.PointObj.GetCoordCartesian(p, ref x, ref y, ref z);
                            else _safeModel!.PointObj.GetCoordCartesian(p, ref x, ref y, ref z);
                            coords.Add([x, y, z]);
                        }
                        matched.Add(new { name = nm, label = lbl, story = st, section = prop, points = coords });
                    }
                    else
                    {
                        matched.Add(new { name = nm, section = prop });
                    }
                }
            }
            var retAreas = limit <= 0 ? matched : matched.Take(limit).ToList();
            return new { object_type = "area", count = matched.Count, returned_count = retAreas.Count, truncated = retAreas.Count < matched.Count, items = retAreas };
        }

        // Default: frame
        {
            int n = 0; string[] names = [];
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

            var matched = new List<object>();
            foreach (var nm in names)
            {
                string prop = "", sAuto = "";
                if (IsEtabs) _etabsModel!.FrameObj.GetSection(nm, ref prop, ref sAuto);
                else _safeModel!.FrameObj.GetSection(nm, ref prop, ref sAuto);
                if (string.IsNullOrWhiteSpace(section) || prop.Equals(section, StringComparison.OrdinalIgnoreCase))
                {
                    if (includeCoords)
                    {
                        string lbl = "", st = "", p1 = "", p2 = "";
                        double x1 = 0, y1 = 0, z1 = 0, x2 = 0, y2 = 0, z2 = 0;
                        if (IsEtabs)
                        {
                            _etabsModel!.FrameObj.GetLabelFromName(nm, ref lbl, ref st);
                            _etabsModel.FrameObj.GetPoints(nm, ref p1, ref p2);
                            _etabsModel.PointObj.GetCoordCartesian(p1, ref x1, ref y1, ref z1);
                            _etabsModel.PointObj.GetCoordCartesian(p2, ref x2, ref y2, ref z2);
                        }
                        else
                        {
                            _safeModel!.FrameObj.GetLabelFromName(nm, ref lbl, ref st);
                            _safeModel.FrameObj.GetPoints(nm, ref p1, ref p2);
                            _safeModel.PointObj.GetCoordCartesian(p1, ref x1, ref y1, ref z1);
                            _safeModel.PointObj.GetCoordCartesian(p2, ref x2, ref y2, ref z2);
                        }
                        matched.Add(new { name = nm, label = lbl, story = st, section = prop, x1, y1, z1, x2, y2, z2 });
                    }
                    else
                    {
                        matched.Add(new { name = nm, section = prop });
                    }
                }
            }
            var retFrames = limit <= 0 ? matched : matched.Take(limit).ToList();
            return new { object_type = "frame", count = matched.Count, returned_count = retFrames.Count, truncated = retFrames.Count < matched.Count, items = retFrames };
        }
    }

    // 16. csi_assign_diaphragm_load (MERGES existing wind patterns -> never wipes WIND_X!)
    public object AssignDiaphragmLoad(string loadPattern, List<DiaphragmLoadInput> items, bool clearExisting = false, double? eccRatio = null)
    {
        EnsureConnected();
        if (items is not { Count: > 0 })
            throw new ArgumentException("Cần truyền ít nhất 1 phần tử trong loads.");

        int nLp = 0; string[] existingLp = [];
        if (IsEtabs) _etabsModel!.LoadPatterns.GetNameList(ref nLp, ref existingLp);
        else _safeModel!.LoadPatterns.GetNameList(ref nLp, ref existingLp);

        if (!(existingLp ?? []).Contains(loadPattern, StringComparer.OrdinalIgnoreCase))
            DefineLoadPattern(loadPattern, "Wind", 0.0, true);
        else
            DefineLoadPattern(loadPattern, "Wind", 0.0, true, "add", true);

        // Enable "User Loads" auto wind code on this load pattern (ETABS activates User Loads table)
        try
        {
            int lpv = 0, lpn = 0;
            string[] lprf = [], lpif = [], lpd = [];
            int lpret = IsEtabs
                ? _etabsModel!.DatabaseTables.GetTableForDisplayArray("Load Pattern Definitions", ref lprf, "All", ref lpv, ref lpif, ref lpn, ref lpd)
                : _safeModel!.DatabaseTables.GetTableForDisplayArray("Load Pattern Definitions", ref lprf, "All", ref lpv, ref lpif, ref lpn, ref lpd);
            if (lpret == 0 && lpif.Length > 0)
            {
                int cNm = Array.FindIndex(lpif, f => f.Equals("Name", StringComparison.OrdinalIgnoreCase));
                int cAl = Array.FindIndex(lpif, f => f.Equals("AutoLoad", StringComparison.OrdinalIgnoreCase));
                if (cNm >= 0 && cAl >= 0)
                {
                    var lpRows = new List<string[]>(lpn);
                    bool changed = false;
                    for (int r = 0; r < lpn; r++)
                    {
                        var row = new string[lpif.Length];
                        for (int c = 0; c < lpif.Length; c++) row[c] = lpd[r * lpif.Length + c] ?? "";
                        if (row[cNm].Equals(loadPattern, StringComparison.OrdinalIgnoreCase) && !row[cAl].Equals("User Loads", StringComparison.OrdinalIgnoreCase))
                        {
                            row[cAl] = "User Loads";
                            changed = true;
                        }
                        lpRows.Add(row);
                    }
                    if (changed) ApplyTableEdit("Load Pattern Definitions", lpif, lpRows);
                }
            }
        }
        catch { /* continue if AutoLoad column not present */ }

        const string tblKey = "Load Pattern Definitions - Auto Wind - User Loads";
        string[] fields = ["Name", "NumberSets", "Reversible", "SetNumber", "Story", "Diaphragm", "Fx", "Fy", "Mz", "X", "Y"];
        var keptRows = new List<string[]>();

        if (!clearExisting)
        {
            try
            {
                int ver = 0, numRec = 0;
                string[] rf = [], inf = [], raw = [];
                int ret = IsEtabs
                    ? _etabsModel!.DatabaseTables.GetTableForDisplayArray(tblKey, ref rf, "All", ref ver, ref inf, ref numRec, ref raw)
                    : _safeModel!.DatabaseTables.GetTableForDisplayArray(tblKey, ref rf, "All", ref ver, ref inf, ref numRec, ref raw);
                if (ret == 0 && inf.Length >= 5 && numRec > 0)
                {
                    fields = inf;
                    int cName = Array.FindIndex(fields, f => f.Equals("Name", StringComparison.OrdinalIgnoreCase));
                    string lastPat = "";
                    for (int r = 0; r < numRec; r++)
                    {
                        var row = new string[fields.Length];
                        for (int c = 0; c < fields.Length; c++) row[c] = raw[r * fields.Length + c] ?? "";
                        string cur = cName >= 0 ? row[cName] : "";
                        if (!string.IsNullOrWhiteSpace(cur)) lastPat = cur;
                        if (!string.Equals(lastPat, loadPattern, StringComparison.OrdinalIgnoreCase))
                            keptRows.Add(row);
                    }
                }
            }
            catch { }
        }

        string[] BuildUserRow(int idx, DiaphragmLoadInput it)
        {
            var row = new string[fields.Length];
            for (int c = 0; c < fields.Length; c++)
            {
                string fn = fields[c];
                if (fn.Equals("Name", StringComparison.OrdinalIgnoreCase)) row[c] = loadPattern;
                else if (fn.Equals("NumberSets", StringComparison.OrdinalIgnoreCase)) row[c] = idx == 0 ? "1" : "";
                else if (fn.Equals("Reversible", StringComparison.OrdinalIgnoreCase)) row[c] = idx == 0 ? "No" : "";
                else if (fn.Equals("SetNumber", StringComparison.OrdinalIgnoreCase)) row[c] = "1";
                else if (fn.Equals("Story", StringComparison.OrdinalIgnoreCase)) row[c] = it.Story;
                else if (fn.Equals("Diaphragm", StringComparison.OrdinalIgnoreCase)) row[c] = it.Diaphragm;
                else if (fn.Equals("Fx", StringComparison.OrdinalIgnoreCase)) row[c] = Fmt(it.Fx);
                else if (fn.Equals("Fy", StringComparison.OrdinalIgnoreCase)) row[c] = Fmt(it.Fy);
                else if (fn.Equals("Mz", StringComparison.OrdinalIgnoreCase)) row[c] = Fmt(it.Mz);
                else if (fn.Equals("X", StringComparison.OrdinalIgnoreCase)) row[c] = Fmt(it.X);
                else if (fn.Equals("Y", StringComparison.OrdinalIgnoreCase)) row[c] = Fmt(it.Y);
                else if (fn.Contains("Ecc", StringComparison.OrdinalIgnoreCase) && eccRatio.HasValue) row[c] = Fmt(eccRatio.Value);
                else row[c] = "";
            }
            return row;
        }

        var allRows = new List<string[]>(keptRows.Count + items.Count);
        allRows.AddRange(keptRows);
        for (int i = 0; i < items.Count; i++)
            allRows.Add(BuildUserRow(i, items[i]));

        ApplyTableEdit(tblKey, fields, allRows);
        return new { load_pattern = loadPattern, added_count = items.Count, preserved_rows = keptRows.Count, total_rows = allRows.Count, clear_existing = clearExisting };
    }

    public void CloseApp(bool savePrompt = false)
    {
        if (IsEtabs && _etabsApi is not null)
        {
            _etabsApi.ApplicationExit(savePrompt);
            _etabsApi = null;
            _etabsModel = null;
        }
        else if (IsSafe && _safeApi is not null)
        {
            _safeApi.ApplicationExit(savePrompt);
            _safeApi = null;
            _safeModel = null;
        }
        _activeApp = "";
    }

    private static string Fmt(double v) => v.ToString("G", CultureInfo.InvariantCulture);
}

public sealed record TendonInput(
    string Name,
    double X1, double Y1,
    double X2, double Y2,
    double ZDatum,
    double ZStart, double ZMid, double ZEnd,
    string TendonProp,
    int NumStrands = 4,
    double JackingStress = 1395000,
    double ShortTermLoss = 100000,
    double LongTermLoss = 150000,
    string? Profile = "Parabola",
    string? Layer = "A",
    string? Bonding = "Bonded",
    string? TransferLoadPattern = "PT_Init",
    string? FinalLoadPattern = "PT_Final",
    string? JackLoc = "Both",
    string? FirstSupportType = "Cantilever");

public sealed record DesignStripInput(
    string Name,
    double X1, double Y1,
    double X2, double Y2,
    double Z = 0,
    double WStartLeft = 1.5, double WStartRight = 1.5,
    double WEndLeft = 1.5, double WEndRight = 1.5,
    bool AutoWiden = false,
    string? Layer = "A");

public sealed record LoadCaseItemInput(string LoadType, string LoadName, double Sf = 1.0);
public sealed record MassSourceLoadInput(string LoadPattern, double Multiplier = 1.0);
public sealed record DiaphragmLoadInput(string Story, string Diaphragm, double Fx = 0, double Fy = 0, double Mz = 0, double X = 0, double Y = 0);
