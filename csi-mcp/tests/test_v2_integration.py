# -*- coding: utf-8 -*-
r"""
Integration Test Suite for csi-mcp v2.2.0 (publish_v2\CsiMcp.exe)
Tests ALL 10+ bugfixes & ALL 5 new V2 tools against real ETABS 23 and SAFE 23,
plus read-only csi_audit_model on the real Khối A thesis models (never saves over D:\LV\).
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

MCP_EXE = r"C:\Tools\csi-mcp\publish_v2\CsiMcp.exe"
TEST_DIR = Path(r"C:\Tools\csi-mcp\tests")
TEST_DIR.mkdir(parents=True, exist_ok=True)


def kill_csi(proc_name: str):
    subprocess.run(["taskkill", "/F", "/IM", f"{proc_name}.exe"], capture_output=True)
    time.sleep(1.5)


class McpClient:
    def __init__(self, exe_path: str):
        self.proc = subprocess.Popen(
            [exe_path],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )
        self._id = 0

    def rpc(self, method: str, params: dict):
        self._id += 1
        req = {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params}
        self.proc.stdin.write(json.dumps(req) + "\n")
        self.proc.stdin.flush()
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError(f"MCP EOF on {method}: {self.proc.stderr.read()}")
            line = line.strip()
            if not line:
                continue
            resp = json.loads(line)
            if resp.get("id") == self._id:
                if "error" in resp:
                    raise RuntimeError(f"RPC error {method}: {resp['error']}")
                return resp["result"]

    def call_raw(self, name: str, arguments: dict):
        res = self.rpc("tools/call", {"name": name, "arguments": arguments})
        txt = res["content"][0]["text"]
        return res.get("isError", False), txt

    def call(self, name: str, arguments: dict):
        is_err, txt = self.call_raw(name, arguments)
        if is_err:
            raise RuntimeError(f"Tool '{name}' failed: {txt}")
        return json.loads(txt)

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.terminate()
            self.proc.wait(timeout=5)
        except Exception:
            pass


def assert_true(cond, msg):
    if not cond:
        raise AssertionError(f"ASSERT FAIL: {msg}")
    print(f"  [PASS] {msg}", flush=True)


def run_all():
    # ==========================================================
    # TEST 0: PROTOCOL & TOOL COUNT
    # ==========================================================
    print("=== TEST 0: Protocol & Tool Count ===", flush=True)
    mcp = McpClient(MCP_EXE)
    try:
        init = mcp.rpc("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "v2-test", "version": "1.0"}
        })
        assert_true(init["serverInfo"]["version"] == "2.2.0", f"serverInfo.version={init['serverInfo']['version']}")
        tools = mcp.rpc("tools/list", {})["tools"]
        names = [t["name"] for t in tools]
        assert_true(len(names) == 43, f"tools/list count={len(names)} (expected 43)")
        for req_t in ["csi_assign_modifiers", "csi_modify_objects", "csi_apply_tcvn_wind", "csi_audit_model", "csi_batch"]:
            assert_true(req_t in names, f"new tool '{req_t}' registered")

        # ==========================================================
        # TEST 1: ETABS 23 FULL V2 TEST SUITE
        # ==========================================================
        print("\n=== TEST 1: ETABS 23 Bugfixes & V2 Tools ===", flush=True)
        kill_csi("SAFE")
        kill_csi("ETABS")
        mcp.call("csi_connect", {"app": "etabs", "start_new": True})
        time.sleep(2.5)

        # 1a. Custom non-uniform grid + dim line clearing
        g_res = mcp.call("csi_create_grid_model", {
            "new_model": True,
            "units": "kN_m_C",
            "num_stories": 3,
            "typical_story_height": 3.8,
            "bottom_story_height": 4.2,
            "spacing_x": 6.0,
            "spacing_y": 6.0,
            "x_lines": [{"id": "1", "coord": 0.0}, {"id": "2", "coord": 6.0}, {"id": "3", "coord": 12.6}],
            "y_lines": [{"id": "A", "coord": 0.0}, {"id": "B", "coord": 6.4}, {"id": "C", "coord": 12.6}],
        })
        assert_true(g_res["verified_grid_count"] == 6, f"CreateGridModel verified_grid_count={g_res['verified_grid_count']} (dim_cleared={g_res['dimension_lines_cleared']})")

        # 1b. csi_batch: materials + sections (including circular column rebar_type='column'!)
        b_res = mcp.call("csi_batch", {
            "commands": [
                {"tool": "csi_define_material", "arguments": {"preset": "B30"}},
                {"tool": "csi_define_material", "arguments": {"preset": "CB400-V"}},
                {"tool": "csi_define_frame_section", "arguments": {"name": "C600x600", "shape": "rectangle", "material": "B30", "t3": 0.6, "t2": 0.6, "rebar_type": "column", "cover": 0.04}},
                {"tool": "csi_define_frame_section", "arguments": {"name": "D300x600", "shape": "rectangle", "material": "B30", "t3": 0.6, "t2": 0.3, "rebar_type": "beam", "cover": 0.03}},
                {"tool": "csi_define_frame_section", "arguments": {"name": "D300x500", "shape": "rectangle", "material": "B30", "t3": 0.5, "t2": 0.3, "rebar_type": "beam", "cover": 0.03}},
                {"tool": "csi_define_frame_section", "arguments": {"name": "PILE_D600", "shape": "circle", "material": "B30", "t3": 0.6, "t2": 0.6, "rebar_type": "column", "cover": 0.05}},
                {"tool": "csi_define_area_section", "arguments": {"name": "S140", "kind": "slab", "material": "B30", "thickness": 0.14, "slab_type": "Slab", "shell_type": "ShellThin"}},
            ]
        })
        assert_true(b_res["failed"] == 0 and b_res["succeeded"] == 7, f"csi_batch succeeded={b_res['succeeded']}/7 (incl. circular column rebar!)")

        # Nested csi_batch must be rejected
        is_err, err_txt = mcp.call_raw("csi_batch", {"commands": [{"tool": "csi_batch", "arguments": {"commands": []}}]})
        # Outer batch records inner failure
        jb = json.loads(err_txt)
        assert_true(jb["failed"] == 1, "Nested csi_batch blocked cleanly")

        # 1c. Build 3-story 2x2 frame + slabs + restraints + diaphragms
        xs = [0.0, 6.0, 12.6]
        ys = [0.0, 6.4, 12.6]
        zs = [0.0, 4.2, 8.0, 11.8]
        frames = []
        areas = []
        for s in range(3):
            zb, zt = zs[s], zs[s + 1]
            for x in xs:
                for y in ys:
                    frames.append({"x1": x, "y1": y, "z1": zb, "x2": x, "y2": y, "z2": zt, "section": "C600x600"})
            for i in range(2):
                for y in ys:
                    frames.append({"x1": xs[i], "y1": y, "z1": zt, "x2": xs[i + 1], "y2": y, "z2": zt, "section": "D300x600"})
            for j in range(2):
                for x in xs:
                    frames.append({"x1": x, "y1": ys[j], "z1": zt, "x2": x, "y2": ys[j + 1], "z2": zt, "section": "D300x600"})
            for i in range(2):
                for j in range(2):
                    areas.append({
                        "points": [[xs[i], ys[j], zt], [xs[i + 1], ys[j], zt], [xs[i + 1], ys[j + 1], zt], [xs[i], ys[j + 1], zt]],
                        "section": "S140",
                        "label": f"SL_S{s+1}_{i}_{j}"
                    })
        mcp.call("csi_add_frames", {"frames": frames})
        mcp.call("csi_add_areas", {"areas": areas})
        mcp.call("csi_assign_restraints", {"z_elevation": 0.0, "tol": 0.01, "preset": "fixed"})
        for s in range(3):
            mcp.call("csi_assign_diaphragm", {"name": f"D_Story{s+1}", "semi_rigid": False, "story": f"Story{s+1}"})

        # 1d. Test Load Pattern alias 'pattern_type', update TYPE, and delete
        lp1 = mcp.call("csi_define_load_pattern", {"name": "TEMP_PAT", "pattern_type": "Dead", "self_weight": 0.0, "add_case": True})
        lp2 = mcp.call("csi_define_load_pattern", {"name": "TEMP_PAT", "pattern_type": "Super Dead", "self_weight": 0.0, "add_case": True})
        assert_true(lp2["type"] == "SuperDead" and lp2["type_updated"] is True, f"LoadPattern alias + SetLoadType update: {lp2}")
        lp3 = mcp.call("csi_define_load_pattern", {"name": "TEMP_PAT", "action": "delete"})
        assert_true(lp3["deleted"] is True, "LoadPattern delete OK")

        # 1e. Test csi_get_objects(limit=0, include_coords=True)
        obj_f = mcp.call("csi_get_objects", {"object_type": "frame", "limit": 0, "include_coords": True})
        assert_true(obj_f["count"] == len(frames) and obj_f["truncated"] is False and "x1" in obj_f["items"][0],
                    f"GetObjects frame limit=0 include_coords=True: {obj_f['count']}/{len(frames)}")

        # 1f. Test csi_assign_modifiers (presets + releases + insertion_point)
        m1 = mcp.call("csi_assign_modifiers", {"object_type": "frame", "preset": "TCVN_BEAM", "section": "D300x600", "cardinal_point": 8, "rigid_zone": 0.5})
        m2 = mcp.call("csi_assign_modifiers", {"object_type": "frame", "preset": "TCVN_COLUMN", "section": "C600x600"})
        m3 = mcp.call("csi_assign_modifiers", {"object_type": "area", "preset": "TCVN_SLAB", "section": "S140"})
        assert_true(m1["matched"] == 36 and m2["matched"] == 27 and m3["matched"] == 12,
                    f"Modifiers matched beams={m1['matched']}, cols={m2['matched']}, slabs={m3['matched']}")

        # 1g. Test SetTable guard against 'Load Combination Definitions' modal popup
        is_err, txt = mcp.call_raw("csi_set_table", {"table_key": "Load Combination Definitions", "fields": ["Name"], "rows": [["X"]]})
        assert_true(is_err and "csi_define_load_combo" in txt, "SetTable blocked unsafe 'Load Combination Definitions' modal popup!")

        # 1h. Test csi_assign_diaphragm_load MERGE (must NOT erase first wind direction!)
        d1 = mcp.call("csi_assign_diaphragm_load", {
            "load_pattern": "WIND_X",
            "loads": [{"story": "Story3", "diaphragm": "D_Story3", "fx": 100, "fy": 0, "mz": 0, "x": 6.3, "y": 6.3}]
        })
        d2 = mcp.call("csi_assign_diaphragm_load", {
            "load_pattern": "WIND_Y",
            "loads": [{"story": "Story3", "diaphragm": "D_Story3", "fx": 0, "fy": 120, "mz": 0, "x": 6.3, "y": 6.3}]
        })
        assert_true(d2["preserved_rows"] >= 1 and d2["total_rows"] >= 2, f"DiaphragmLoad merge preserved WIND_X! {d2}")
        # Clean up temp diaphragm wind patterns before TCVN wind test
        mcp.call("csi_modify_objects", {"action": "delete", "object_type": "load_pattern", "targets": ["WIND_X", "WIND_Y"]})

        # Save test model before running analysis / auto_sync_modal
        mcp.call("csi_file_action", {"action": "save", "path": str(TEST_DIR / "v2_etabs_test.edb")})

        # 1i. Test csi_apply_tcvn_wind (perimeter_beams + setup_template_c2 + auto_sync_modal!)
        w_res = mcp.call("csi_apply_tcvn_wind", {
            "wind_zone": "III",
            "terrain": "B",
            "mode": "perimeter_beams",
            "setup_template_c2": True,
            "auto_sync_modal": True,
            "t1x_est": 0.5,
            "t1y_est": 0.5,
        })
        assert_true(w_res["wind"]["sum_fx_k"] > 0 and w_res["wind"]["sum_fy_k"] > 0,
                    f"TCVN wind applied: Fx,k={w_res['wind']['sum_fx_k']} kN, Fy,k={w_res['wind']['sum_fy_k']} kN, synced_pass2={w_res['synced_pass2']}")

        # Assign sample SDL/LA/WAL (unlock first since auto_sync_modal ran analysis!)
        mcp.call("csi_run_analysis", {"action": "unlock"})
        all_slabs = mcp.call("csi_get_objects", {"object_type": "area", "limit": 0})["items"]
        mcp.call("csi_assign_area_load", {"loads": [
            {"name": s["name"], "load_pattern": "SDL", "value": 1.63, "direction": "Gravity"} for s in all_slabs
        ] + [
            {"name": s["name"], "load_pattern": "LA", "value": 2.0, "direction": "Gravity"} for s in all_slabs
        ]})
        all_beams = [f["name"] for f in obj_f["items"] if abs(f["z1"] - f["z2"]) < 0.1]
        mcp.call("csi_assign_frame_load", {"loads": [
            {"name": bn, "load_pattern": "WAL", "value": 7.27, "direction": "Gravity"} for bn in all_beams
        ]})
        # Re-run analysis with gravity loads
        mcp.call("csi_run_analysis", {"action": "unlock"})
        mcp.call("csi_run_analysis", {"action": "run"})

        # 1j. Test csi_get_results('frame_forces' & 'shell_forces') with output_cases filter!
        t0 = time.time()
        ff = mcp.call("csi_get_results", {
            "result_type": "frame_forces",
            "output_cases": ["ULS ENV"],
            "limit": 10,
            "export_csv_path": str(TEST_DIR / "v2_etabs_ff.csv"),
        })
        dt_ff = time.time() - t0
        assert_true(ff["total_records"] > 0 and "Beam" in ff["counts_by_type"] and "Column" in ff["counts_by_type"],
                    f"frame_forces merged & filtered (ULS ENV): {ff['total_records']} rows in {dt_ff:.2f}s {ff['counts_by_type']}")
        sf = mcp.call("csi_get_results", {
            "result_type": "shell_forces",
            "output_cases": ["ULS ENV"],
            "limit": 5,
        })
        assert_true(sf["total_records"] > 0, f"shell_forces filtered (ULS ENV): {sf['total_records']} rows")

        # 1k. Test csi_capture_window (PrintWindow + client_only)
        cap = mcp.call("csi_capture_window", {"output_path": str(TEST_DIR / "v2_etabs_cap.png"), "app": "etabs", "client_only": True})
        assert_true(cap["captured"] and Path(cap["path"]).stat().st_size > 10000,
                    f"CaptureWindow method={cap.get('method')} size={cap['width']}x{cap['height']} bytes={Path(cap['path']).stat().st_size}")

        # 1l. Test csi_modify_objects (set_section + delete temp combo)
        mcp.call("csi_run_analysis", {"action": "unlock"})
        ms = mcp.call("csi_modify_objects", {"action": "set_section", "object_type": "frame", "targets": [all_beams[0]], "new_section": "D300x500"})
        assert_true(ms["updated"] == 1, "ModifyObjects set_section OK")
        mcp.call("csi_define_load_combo", {"combos": [{"name": "TMP_CB", "type": "LinearAdd", "items": [{"name": "G", "sf": 1.0}]}]})
        md = mcp.call("csi_modify_objects", {"action": "delete", "object_type": "load_combo", "targets": ["TMP_CB"]})
        assert_true(md["deleted"] == 1, "ModifyObjects delete load_combo OK")

        # Save test model & run analysis + csi_audit_model
        mcp.call("csi_run_analysis", {"action": "run"})
        mcp.call("csi_file_action", {"action": "save", "path": str(TEST_DIR / "v2_etabs_test.edb")})
        aud = mcp.call("csi_audit_model", {})
        print(f"  Audit ETABS test: status={aud['status']}, errors={aud['errors']}, warnings={aud['warnings']}", flush=True)
        assert_true(aud["status"] in ("PASS", "WARN") and len(aud["errors"]) == 0, f"csi_audit_model ETABS test clean ({aud['status']})")

        # ==========================================================
        # TEST 2: READ-ONLY AUDIT ON REAL KHỐI A ETABS MODEL
        # ==========================================================
        print("\n=== TEST 2: Read-Only csi_audit_model on Khối A ETABS Model ===", flush=True)
        mcp.call("csi_file_action", {"action": "open", "path": r"D:\LV\ETABS_SanThuong\KhoiA_SanThuong_Khung11Tang.edb"})
        aud_real = mcp.call("csi_audit_model", {})
        print(f"  Khối A ETABS Audit: status={aud_real['status']}, counts={aud_real['counts']}, analysis={aud_real['analysis']}, errors={aud_real['errors']}, warnings={aud_real['warnings']}", flush=True)
        assert_true(aud_real["status"] == "PASS", "Khối A ETABS model audited PASS with 0 errors!")

        # ==========================================================
        # TEST 3: SAFE 23 BUGFIXES & V2 TOOLS + KHỐI A AUDIT
        # ==========================================================
        print("\n=== TEST 3: SAFE 23 Bugfixes & V2 Tools ===", flush=True)
        kill_csi("ETABS")
        kill_csi("SAFE")
        mcp.call("csi_connect", {"app": "safe", "start_new": True})
        time.sleep(2.5)

        sg = mcp.call("csi_create_grid_model", {
            "new_model": True, "units": "kN_m_C", "num_stories": 1,
            "typical_story_height": 3.8, "bottom_story_height": 4.2,
            "spacing_x": 6.0, "spacing_y": 6.0,
            "x_lines": [{"id": "1", "coord": 0.0}, {"id": "2", "coord": 6.0}, {"id": "3", "coord": 12.6}],
            "y_lines": [{"id": "A", "coord": 0.0}, {"id": "B", "coord": 6.4}],
        })
        assert_true(sg["verified_grid_count"] == 5, f"SAFE CreateGridModel verified_grid_count={sg['verified_grid_count']}")

        sb = mcp.call("csi_batch", {"commands": [
            {"tool": "csi_define_material", "arguments": {"preset": "B30"}},
            {"tool": "csi_define_material", "arguments": {"preset": "CB400-V"}},
            {"tool": "csi_define_frame_section", "arguments": {"name": "PILE_D600", "shape": "circle", "material": "B30", "t3": 0.6, "t2": 0.6, "rebar_type": "column", "cover": 0.05}},
            {"tool": "csi_define_area_section", "arguments": {"name": "S160", "kind": "slab", "material": "B30", "thickness": 0.16, "slab_type": "Slab", "shell_type": "ShellThin"}},
            {"tool": "csi_define_load_pattern", "arguments": {"name": "SDL", "pattern_type": "SuperDead", "self_weight": 0.0}},
            {"tool": "csi_define_load_pattern", "arguments": {"name": "LA", "type": "Live", "self_weight": 0.0}},
        ]})
        assert_true(sb["failed"] == 0, f"SAFE batch succeeded={sb['succeeded']}/6 (incl. circular column rebar)")

        mcp.call("csi_add_areas", {"areas": [{"points": [[0, 0, 0], [6, 0, 0], [6, 6.4, 0], [0, 6.4, 0]], "section": "S160", "label": "S1"}]})
        mcp.call("csi_add_frames", {"frames": [{"x1": 0, "y1": 0, "z1": -4.2, "x2": 0, "y2": 0, "z2": 0, "section": "PILE_D600"}]})
        mcp.call("csi_assign_restraints", {"z_elevation": -4.2, "tol": 0.05, "preset": "fixed"})
        mcp.call("csi_assign_restraints", {"z_elevation": 0.0, "tol": 0.05, "preset": "pinned"})
        mcp.call("csi_assign_area_load", {"loads": [{"name": "S1", "load_pattern": "SDL", "value": 1.63, "direction": "Gravity"}]})
        mcp.call("csi_file_action", {"action": "save", "path": str(TEST_DIR / "v2_safe_test.fdb")})
        mcp.call("csi_run_analysis", {"action": "run"})

        sff = mcp.call("csi_get_results", {"result_type": "frame_forces", "output_cases": ["Dead"], "limit": 5})
        assert_true(sff["total_records"] > 0, f"SAFE frame_forces works (no ret=-96!): {sff['total_records']} rows")
        scap = mcp.call("csi_capture_window", {"output_path": str(TEST_DIR / "v2_safe_cap.png"), "app": "safe", "client_only": True})
        assert_true(scap["captured"] and Path(scap["path"]).stat().st_size > 10000,
                    f"SAFE CaptureWindow method={scap.get('method')} size={scap['width']}x{scap['height']}")
        mcp.call("csi_file_action", {"action": "save", "path": str(TEST_DIR / "v2_safe_test.fdb")})
        saud = mcp.call("csi_audit_model", {})
        assert_true(saud["status"] == "PASS", f"SAFE test audit={saud['status']}")

        # Read-only audit on real Khối A SAFE T5 model
        mcp.call("csi_file_action", {"action": "open", "path": r"D:\LV\SAFE_SanThuong\KhoiA_SanThuong_T5.fdb"})
        saud_real = mcp.call("csi_audit_model", {})
        print(f"  Khối A SAFE T5 Audit: status={saud_real['status']}, counts={saud_real['counts']}, errors={saud_real['errors']}, warnings={saud_real['warnings']}", flush=True)
        assert_true(saud_real["status"] in ("PASS", "WARN") and len(saud_real["errors"]) == 0, "Khối A SAFE T5 model audited with 0 errors!")

        print("\nALL_V2_TESTS_PASSED", flush=True)
    finally:
        mcp.close()
        kill_csi("ETABS")
        kill_csi("SAFE")


if __name__ == "__main__":
    run_all()
