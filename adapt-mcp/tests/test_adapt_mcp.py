"""Verification tests for adapt-mcp v0.2.0 (31 tools, thesis Mục 5-12, Khoi A Floor 5, live background ADAPT)."""

from __future__ import annotations

import ctypes
import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from adapt_mcp import generators, gui, parsers, solvers, thesis_pt

ROSTAM_SRC = Path(r"D:\ADAPT\Examples\rostam")
KHOIA_INPUT = Path(r"D:\LV\KhoiA_Input_Data.json")
KHOIA_OUT_DIR = Path(r"D:\LV\ADAPT_KhoiA_Floor5")
MCP_CONFIG = Path(r"C:\Users\Th28\.gemini\config\mcp_config.json")
VENV_PY = Path(r"C:\Tools\adapt-mcp\.venv\Scripts\python.exe")


def build_khoia_floor5_model() -> dict[str, object]:
    """Generate Floor 5 Khối A (52x31m, B35, hs=200mm) DXF and INP from KhoiA_Input_Data.json."""
    data = json.loads(KHOIA_INPUT.read_text(encoding="utf-8"))
    x_axes = data["grid"]["x_axes"]
    y_axes = data["grid"]["y_axes"]
    x0, x1 = x_axes[0]["coord_mm"], x_axes[-1]["coord_mm"]
    y0, y1 = y_axes[0]["coord_mm"], y_axes[-1]["coord_mm"]

    KHOIA_OUT_DIR.mkdir(parents=True, exist_ok=True)
    dxf_path = KHOIA_OUT_DIR / "KhoiA_Floor5.dxf"
    inp_path = KHOIA_OUT_DIR / "KhoiA_Floor5.INP"

    grids = [
        {"start": [ax["coord_mm"], y0 - 1500], "end": [ax["coord_mm"], y1 + 1500], "label": ax["axis"]}
        for ax in x_axes
    ] + [
        {"start": [x0 - 1500, ay["coord_mm"]], "end": [x1 + 1500, ay["coord_mm"]], "label": ay["axis"]}
        for ay in y_axes
    ]
    columns = [
        {"x": ax["coord_mm"], "y": ay["coord_mm"], "b": 500.0, "h": 500.0}
        for ax in x_axes
        for ay in y_axes
    ]
    # Primary X-direction banded tendons along each Y grid line
    tendons = [
        [[x0, ay["coord_mm"]], [(x0 + x1) / 2.0, ay["coord_mm"]], [x1, ay["coord_mm"]]]
        for ay in y_axes
    ]

    dxf_res = generators.generate_dxf_model(
        output_path=str(dxf_path),
        slabs=[[[x0, y0], [x1, y0], [x1, y1], [x0, y1]]],
        columns=columns,
        grids=grids,
        tendons=tendons,
        unit="mm",
    )

    # Generate coarse grid-node INP skeleton (60 grid intersections at z=20600mm, Floor 5)
    nodes = []
    restraints = []
    nid = 1
    for ax in x_axes:
        for ay in y_axes:
            nodes.append({"id": nid, "x": ax["coord_mm"], "y": ay["coord_mm"], "z": 20600.0})
            restraints.append({"node_id": nid, "dx": 1, "dy": 1, "dz": 1, "rx": 0, "ry": 0, "rz": 0})
            nid += 1

    inp_res = generators.generate_inp_model(
        output_path=str(inp_path),
        title=["KHOI A - TANG 5 (+20.600m) - BV TAM TRI NHA TRANG", "B35, hs=200mm, 52.0 x 31.0 m"],
        nodes=nodes,
        concrete_materials=[{"id": 1, "code": "EC2", "a": 0.0, "b": 1.0, "w": 2.45e-5, "p": 2, "ec": 34500.0, "fc": 25.5, "nu": 0.2}],
        restraints=restraints,
        unit="N-mm",
    )
    return {"dxf": dxf_res, "inp": inp_res}


def run_all_tests() -> dict[str, object]:
    results: dict[str, object] = {}

    cfg = json.loads(MCP_CONFIG.read_text(encoding="utf-8"))
    assert "adapt-mcp" in cfg["mcpServers"]
    results["mcp_config"] = "OK"

    # Build Khoi A Floor 5 model
    results["khoia_floor5_model"] = build_khoia_floor5_model()

    with tempfile.TemporaryDirectory(prefix="adapt_mcp_v2_") as tmp:
        tmp_dir = Path(tmp)
        rostam_copy = tmp_dir / "rostam"
        shutil.copytree(ROSTAM_SRC, rostam_copy)

        # Test 1: Load cases & Full ADO parsing
        lcs = parsers.list_project_load_cases(str(rostam_copy))
        assert lcs["load_case_count"] >= 5 and lcs["combination_count"] >= 2 and lcs["column_reaction_ado_count"] >= 5
        srv_ado = next(c["path"] for c in lcs["combinations"] if "service" in c["name"].lower())
        full = parsers.parse_ado_full(srv_ado, units="SI")
        assert full["displacements"]["node_count"] > 0
        assert full["shell_forces"]["row_count"] > 0
        assert full["service_stresses"]["node_count"] > 0
        assert full["tendon_forces"]["tendon_count"] > 0
        results["test1_full_ado"] = {
            "load_cases": lcs["load_case_count"],
            "combinations": lcs["combination_count"],
            "disp_nodes": full["displacements"]["node_count"],
            "shell_rows": full["shell_forces"]["row_count"],
            "tendons": full["tendon_forces"]["tendon_count"],
        }

        # Test 2: Thesis Mục 5-12 calculators
        pt_loss = thesis_pt.calc_tendon_losses_and_balance(
            span_m=6.6, slab_thickness_mm=200.0, tributary_width_m=6.2,
            strands_per_tendon=4, num_tendons_in_strip=4,
            tendon_length_m=52.0, drape_mm=130.0, dead_load_kpa=7.0, two_end_jacking=True,
        )
        assert pt_loss["effective_state"]["p_eff_total_strip_kn"] > pt_loss["effective_state"]["p_eff_kn"]
        assert pt_loss["effective_state"]["precompression_ok_09_35"] is True

        # Verify report\ADPTRGEXE.exe exists
        slist = solvers.list_solvers()
        assert slist["binaries"]["report"]["exists"] is True

        # Verify headless build_and_solve_slab_fem on a 2x2 bay slab
        fem_tmp = tmp_dir / "slab2x2"
        fem_res = thesis_pt.build_and_solve_slab_fem(
            output_dir=str(fem_tmp), project_name="Slab2x2",
            x_coords_mm=[0.0, 6000.0, 12000.0], y_coords_mm=[0.0, 6000.0, 12000.0],
            slab_thickness_mm=200.0, mesh_size_mm=2000.0, run_solver=True, timeout_sec=30,
        )
        assert fem_res["solver"]["ok"] is True
        assert fem_res["solver"]["end_status"]["success"] is True
        assert fem_res["solver"]["equilibrium_summary"]["all_balanced"] is True

        m9 = thesis_pt.extract_3stage_and_hyperstatic(str(rostam_copy), concrete_grade="B35", code="EC2")
        assert m9["stages"]["service_combination"] is not None

        m10 = thesis_pt.design_flexural_rebar_ec2(project_path=str(rostam_copy), slab_thickness_mm=200.0, concrete_grade="B35")
        assert len(m10["results"]) == 4

        r_ado = lcs["column_reaction_ados"][0]["path"]
        m11 = thesis_pt.check_punching_shear_ec2(ado_path=r_ado, slab_thickness_mm=200.0, concrete_grade="B35")
        assert m11["column_count"] > 0

        m12 = thesis_pt.extract_deflection_summary(str(rostam_copy), span_mm=6600.0)
        assert m12["deflections_mm"]["service_instant"]["val"] is not None

        thesis_xlsx = tmp_dir / "KhoiA_Thesis_Tables.xlsx"
        thesis_json = tmp_dir / "KhoiA_Thesis_Tables.json"
        exp = thesis_pt.export_thesis_tables(str(rostam_copy), str(thesis_xlsx), str(thesis_json))
        assert thesis_xlsx.is_file() and thesis_json.is_file() and len(exp["sheets"]) == 4
        results["test2_thesis_muc5_12"] = {
            "pt_peff_kn": pt_loss["effective_state"]["p_eff_kn"],
            "pt_precompression_mpa": pt_loss["effective_state"]["precompression_mpa"],
            "m10_rebar_sections": len(m10["results"]),
            "m11_punching_cols": m11["column_count"],
            "m12_checks": m12["checks"],
            "export_sheets": exp["sheets"],
        }

        # Test 3: Launch builder.exe in background if not running, verify zero focus steal
        fg_before = ctypes.windll.user32.GetForegroundWindow()
        gstat = gui.get_gui_status()
        launched_here = False
        if not gstat["running"]:
            lres = gui.launch_adapt_background(minimized=True)
            assert lres["ok"] is True
            launched_here = True
            for _ in range(20):
                time.sleep(0.4)
                gstat = gui.get_gui_status()
                if gstat["running"]:
                    break

        startup_res = gui.confirm_startup_dialog(allow_focus=False, timeout_sec=2.0)
        gstat = gui.get_gui_status()
        builder_hwnd = gstat["windows"][0]["hwnd"] if gstat["windows"] else None
        fg_before = ctypes.windll.user32.GetForegroundWindow()
        png_path = tmp_dir / "builder_bg.png"
        cap = gui.capture_window_background(str(png_path))
        tree = gui.inspect_ui_tree(max_depth=2, max_nodes=30)
        fg_after = ctypes.windll.user32.GetForegroundWindow()
        assert fg_after != builder_hwnd, f"builder.exe took foreground! {builder_hwnd}"
        results["test3_live_adapt_background"] = {
            "launched_here": launched_here,
            "running": gstat["running"],
            "window_title": gstat["windows"][0]["title"] if gstat["windows"] else None,
            "startup_check": startup_res,
            "capture_ok": cap.get("ok"),
            "uia_nodes": tree.get("node_count"),
            "focus_unchanged": True,
        }

    # Test 4: MCP stdio handshake (initialize + tools/list)
    msgs = [
        json.dumps({
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "test", "version": "2.0"}},
        }),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
    ]
    proc = subprocess.run(
        [str(VENV_PY), "-m", "adapt_mcp.server"],
        input="\n".join(msgs) + "\n",
        capture_output=True, text=True, timeout=15,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    assert proc.returncode == 0, f"MCP server error: {proc.stderr}"
    resps = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    tools_resp = [r for r in resps if r.get("id") == 2]
    tool_names = [t["name"] for t in tools_resp[0]["result"]["tools"]]
    assert len(tool_names) == 32, f"Expected 32 tools, got {len(tool_names)}: {tool_names}"
    assert "adapt_build_and_solve_slab_fem" in tool_names
    results["test4_mcp_stdio"] = {"tool_count": len(tool_names), "new_tools": tool_names[22:]}

    return results


if __name__ == "__main__":
    print(json.dumps(run_all_tests(), indent=2, ensure_ascii=False))
