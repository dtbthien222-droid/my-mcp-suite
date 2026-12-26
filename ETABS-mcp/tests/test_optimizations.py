from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from mcp.server.fastmcp import FastMCP

SRC = str(Path(__file__).resolve().parents[1] / "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from etabs_mcp import etabs_connection, helpers
from etabs_mcp.tools import batch, database_tables, model_geometry, results, tcvn


class _TransientComErr(Exception):
    def __init__(self, hresult: int):
        self.hresult = hresult
        super().__init__(f"COM error {hresult}")


class _MockSapModel:
    def __init__(self, *, tables_enabled: bool = True):
        self.calls: list[str] = []
        self.tables_enabled = tables_enabled
        self.combos_added: list[tuple[str, int]] = []
        self.combo_items: list[tuple[str, str, float]] = []
        self.frame_mods: list[tuple[str, list[float]]] = []
        self.area_mods: list[tuple[str, list[float]]] = []
        self.PointObj = self._PointObj(self)
        self.FrameObj = self._FrameObj(self)
        self.AreaObj = self._AreaObj(self)
        self.DatabaseTables = self._DatabaseTables(self)
        self.Results = self._Results(self)
        self.RespCombo = self._RespCombo(self)

    class _PointObj:
        def __init__(self, root: _MockSapModel):
            self.root = root

        def GetNameList(self, n, names):
            self.root.calls.append("PointObj.GetNameList")
            return (0, 2, ("P1", "P2"))

        def GetCoordCartesian(self, name, x, y, z):
            self.root.calls.append("PointObj.GetCoordCartesian")
            return (0, 1.0, 2.0, 3.0) if name == "P1" else (0, 4.0, 5.0, 6.0)

        def AddCartesian(self, x, y, z, out_name, name, csys):
            self.root.calls.append("PointObj.AddCartesian")
            return (0, name or f"P_{x:.0f}_{y:.0f}")

    class _FrameObj:
        def __init__(self, root: _MockSapModel):
            self.root = root

        def GetNameList(self, n, names):
            self.root.calls.append("FrameObj.GetNameList")
            return (0, 2, ("F1", "F2"))

        def GetNameListInGroup(self, group, n, names):
            self.root.calls.append("FrameObj.GetNameListInGroup")
            return (0, 2, ("F1", "F2"))

        def GetPoints(self, name, p1, p2):
            self.root.calls.append("FrameObj.GetPoints")
            return (0, "P1", "P2")

        def GetSection(self, name, sec, sauto):
            self.root.calls.append("FrameObj.GetSection")
            return (0, "B300x500", "")

        def AddByCoord(self, x1, y1, z1, x2, y2, z2, out, prop, name, csys):
            self.root.calls.append("FrameObj.AddByCoord")
            return (0, name or f"F_{prop}")

        def SetModifiers(self, name, mods):
            self.root.calls.append("FrameObj.SetModifiers")
            self.root.frame_mods.append((name, list(mods)))
            return 0

    class _AreaObj:
        def __init__(self, root: _MockSapModel):
            self.root = root

        def GetNameList(self, n, names):
            self.root.calls.append("AreaObj.GetNameList")
            return (0, 1, ("A1",))

        def GetNameListInGroup(self, group, n, names):
            self.root.calls.append("AreaObj.GetNameListInGroup")
            return (0, 1, ("A1",))

        def GetPoints(self, name, n, pts):
            self.root.calls.append("AreaObj.GetPoints")
            return (0, 4, ("P1", "P2", "P3", "P4"))

        def GetProperty(self, name, prop):
            self.root.calls.append("AreaObj.GetProperty")
            return (0, "S150")

        def AddByCoord(self, n, xs, ys, zs, out, prop, name, csys):
            self.root.calls.append("AreaObj.AddByCoord")
            return (0, name or f"A_{prop}")

        def SetModifiers(self, name, mods):
            self.root.calls.append("AreaObj.SetModifiers")
            self.root.area_mods.append((name, list(mods)))
            return 0

    class _DatabaseTables:
        def __init__(self, root: _MockSapModel):
            self.root = root

        def GetTableForDisplayArray(self, key, fields, group, ver, inc, n, data):
            self.root.calls.append(f"DatabaseTables.GetTableForDisplayArray:{key}")
            if not self.root.tables_enabled:
                return (1,)
            if key == "Joint Coordinates":
                return (0, fields, group, 1, ("UniqueName", "XorR", "Y", "Z"), 2, ("P1", "0.0", "0.0", "0.0", "P2", "6.0", "0.0", "3.5"))
            if key == "Frame Object Connectivity":
                return (0, fields, group, 1, ("UniqueName", "UniquePtI", "UniquePtJ", "AnalysisSect"), 2, ("F1", "P1", "P2", "B300x600", "F2", "P2", "P3", "C400x400"))
            if key == "Area Object Connectivity":
                return (0, fields, group, 1, ("UniqueName", "Joints", "DesignSect"), 1, ("A1", "P1;P2;P3;P4", "S150"))
            if key == "Element Forces - Frames":
                all_fields = ("Story", "Frame", "OutputCase", "Station", "P", "M3")
                rows = [
                    ("Story1", "F1", "DEAD", "0.0", "-100.0", "25.0"),
                    ("Story1", "F1", "ULS", "0.0", "-240.0", "115.0"),
                    ("Story2", "F2", "ULS", "1.5", "-180.0", "-140.0"),
                ]
                if fields:
                    idxs = [all_fields.index(f) for f in fields if f in all_fields]
                    sel_fields = tuple(all_fields[i] for i in idxs)
                    flat = tuple(r[i] for r in rows for i in idxs)
                    return (0, fields, group, 1, sel_fields, len(rows), flat)
                return (0, fields, group, 1, all_fields, len(rows), tuple(x for r in rows for x in r))
            return (1,)

    class _Results:
        def __init__(self, root: _MockSapModel):
            self.root = root
            self.Setup = self._Setup(root)

        class _Setup:
            def __init__(self, root: _MockSapModel):
                self.root = root

            def DeselectAllCasesAndCombosForOutput(self):
                return 0

            def SetCaseSelectedForOutput(self, name):
                return 0

            def SetComboSelectedForOutput(self, name):
                return 0

        def FrameForce(self, name, it, *args):
            return (
                0,
                3,
                ("F1", "F1", "F2"),
                (0.0, 3.0, 0.0),
                ("F1", "F1", "F2"),
                ("DEAD", "ULS", "ULS"),
                ("Max", "Max", "Max"),
                (1.0, 1.0, 1.0),
                (-100.0, -320.0, -210.0),
                (15.0, 55.0, 40.0),
                (1.0, 2.0, 1.5),
                (0.5, 1.0, 0.8),
                (5.0, 12.0, 8.0),
                (30.0, 145.0, -180.0),
            )

        def ModalParticipatingMassRatios(self, *args):
            return (
                0, 3,
                ("MODAL", "MODAL", "MODAL"),
                ("Mode", "Mode", "Mode"),
                (1.0, 2.0, 3.0),
                (1.25, 1.18, 0.92),
                (0.75, 0.02, 0.18),
                (0.01, 0.74, 0.20),
                (0.0, 0.0, 0.0),
                (0.75, 0.77, 0.95),
                (0.01, 0.75, 0.95),
                (0.0, 0.0, 0.0),
                (0.0, 0.0, 0.0),
                (0.0, 0.0, 0.0),
                (0.02, 0.03, 0.45),
            )

        def StoryDrifts(self, *args):
            return (
                0, 2,
                ("Story2", "Story1"),
                ("EQX", "EQX"),
                ("Max", "Max"),
                (1.0, 1.0),
                ("X", "X"),
                (0.008, 0.012),  # with nu=0.5 -> 0.004 (PASS <=0.005) and 0.006 (FAIL >0.005)
                ("J1", "J2"),
                (0.0, 0.0),
                (0.0, 0.0),
                (7.0, 3.5),
            )

    class _RespCombo:
        def __init__(self, root: _MockSapModel):
            self.root = root

        def Add(self, name, ctype):
            self.root.combos_added.append((name, ctype))
            return 0

        def SetCaseList(self, name, ctype, cname, sf):
            self.root.combo_items.append((name, cname, sf))
            return 0


def _make_mcp(mock_sm: _MockSapModel) -> FastMCP:
    conn = etabs_connection.get_connection()
    conn.attached = True
    conn.sap_model = mock_sm
    mcp = FastMCP("test")
    model_geometry.register(mcp)
    database_tables.register(mcp)
    results.register(mcp)
    batch.register(mcp)
    tcvn.register(mcp)
    return mcp


def _call(mcp: FastMCP, tool_name: str, **kwargs: Any) -> dict[str, Any]:
    res = asyncio.run(mcp._tool_manager.call_tool(tool_name, kwargs))
    text = res[0].text if isinstance(res, list) else str(res)
    return json.loads(text)


def test_com_retry_handles_transient_rpc_busy():
    attempts = {"n": 0}

    def flaky():
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise _TransientComErr(-2147418111)
        return "ok"

    assert helpers.com_retry(flaky, max_retries=4, base_delay=0.001) == "ok"
    assert attempts["n"] == 3

    def fatal():
        raise ValueError("bad arg")

    with pytest.raises(ValueError):
        helpers.com_retry(fatal, max_retries=3, base_delay=0.001)


def test_to_python_list_and_compact_json():
    assert helpers.to_python_list(None) == []
    assert helpers.to_python_list((1, 2, 3)) == [1, 2, 3]
    assert helpers.to_python_list(((1, 2), (3, 4))) == [[1, 2], [3, 4]]
    out = helpers.success_response({"a": 1}, message="ok")
    assert "\n" not in out
    assert json.loads(out) == {"status": "success", "message": "ok", "data": {"a": 1}}


def test_geometry_uses_single_table_call_and_falls_back_safely():
    sm = _MockSapModel(tables_enabled=True)
    mcp = _make_mcp(sm)
    pts = _call(mcp, "etabs_get_all_points")
    assert pts["status"] == "success"
    assert len(pts["data"]) == 2
    assert pts["data"][1] == {"name": "P2", "x": 6.0, "y": 0.0, "z": 3.5}
    assert len(sm.calls) == 1

    sm.calls.clear()
    frm = _call(mcp, "etabs_get_all_frames")
    assert len(frm["data"]) == 2
    assert frm["data"][0]["section"] == "B300x600"
    assert len(sm.calls) == 1

    # Fallback mode when tables_enabled=False
    sm_fb = _MockSapModel(tables_enabled=False)
    mcp_fb = _make_mcp(sm_fb)
    pts_fb = _call(mcp_fb, "etabs_get_all_points", limit=1, offset=1)
    assert len(pts_fb["data"]) == 1
    assert pts_fb["data"][0]["name"] == "P2"
    assert pts_fb["meta"]["total_records"] == 2


def test_database_tables_filtering_pagination_and_summary():
    sm = _MockSapModel(tables_enabled=True)
    mcp = _make_mcp(sm)
    res = _call(
        mcp,
        "etabs_get_table_data",
        table_key="Element Forces - Frames",
        fields=["Story", "OutputCase", "P", "M3"],
        filters={"OutputCase": "ULS"},
        limit=1,
        offset=0,
    )
    assert res["meta"]["total_records"] == 2
    assert len(res["data"]["rows"]) == 1
    assert set(res["data"]["rows"][0].keys()) == {"Story", "OutputCase", "P", "M3"}

    summary = _call(
        mcp,
        "etabs_get_table_data",
        table_key="Element Forces - Frames",
        filters={"OutputCase": "ULS"},
        summary_only=True,
    )
    assert summary["data"]["summary"]["extremes"]["M3"]["abs_max"] == -140.0
    assert summary["data"]["summary"]["extremes"]["P"]["min"] == -240.0


def test_results_filtering_and_summary():
    sm = _MockSapModel()
    mcp = _make_mcp(sm)
    res = _call(mcp, "etabs_get_frame_forces", name="ALL", item_type="Group", load_cases=["ULS"], summary_only=True)
    assert res["data"]["total_records"] == 2
    assert res["data"]["extremes"]["M3"]["abs_max"] == -180.0
    assert res["data"]["extremes"]["P"]["min"] == -320.0


def test_batch_tools():
    sm = _MockSapModel()
    mcp = _make_mcp(sm)
    r_pts = _call(mcp, "etabs_batch_add_points", points=[{"x": 0, "y": 0, "z": 0}, {"x": 6, "y": 0, "z": 0}])
    assert r_pts["data"]["created_count"] == 2

    r_frm = _call(mcp, "etabs_batch_add_frames", frames=[{"x1": 0, "y1": 0, "z1": 0, "x2": 6, "y2": 0, "z2": 0, "prop_name": "B1"}])
    assert r_frm["data"]["created_count"] == 1

    r_are = _call(mcp, "etabs_batch_add_areas", areas=[{"x_coords": [0, 6, 6, 0], "y_coords": [0, 0, 6, 6], "z_coords": [3.5]*4}])
    assert r_are["data"]["created_count"] == 1

    r_exec = _call(mcp, "etabs_batch_execute", operations=[
        {"interface_path": "PointObj", "method_name": "GetNameList", "arguments": [0, []]},
        {"interface_path": "FrameObj", "method_name": "GetSection", "arguments": ["F1", "", ""]},
    ])
    assert r_exec["data"]["executed"] == 2
    assert r_exec["data"]["error_count"] == 0


def test_tcvn_tools():
    sm = _MockSapModel()
    mcp = _make_mcp(sm)

    combos = _call(
        mcp,
        "etabs_define_tcvn_combinations",
        dead_cases=["DEAD"],
        live_cases=["LIVE"],
        wind_x_cases=["WX"],
        seismic_x_case="EQX",
        seismic_y_case="EQY",
    )
    assert combos["data"]["created_count"] > 10
    assert any(c["name"] == "TCVN_ULS_ENV" for c in combos["data"]["combinations"])

    modal = _call(mcp, "etabs_check_tcvn_modal_mass", modal_case="MODAL")
    assert modal["data"]["pass_90pct"] is True
    assert modal["data"]["mode_1_torsional"] is False

    drift = _call(mcp, "etabs_check_tcvn_drift", case_x="EQX", case_y="", limit_type="seismic_brittle", nu_factor=0.5)
    assert drift["data"]["failures"] == 1
    assert drift["data"]["overall"] == "FAIL"

    mods = _call(mcp, "etabs_apply_tcvn_stiffness_modifiers", beam_group="BEAMS", wall_group="WALLS", seismic=True)
    assert mods["data"]["applied_counts"] == {"beams": 2, "walls": 1}
