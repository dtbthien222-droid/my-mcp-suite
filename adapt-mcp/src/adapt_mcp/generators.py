"""Generators, modifiers, ETABS/CAD bridges, PT criteria presets, and Excel exporters."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


from .config import backup_file
from .parsers import inspect_project_dir, parse_ado, parse_end, parse_eqm, parse_inp


def generate_dxf_model(
    output_path: str,
    slabs: list[list[list[float]]] | None = None,
    openings: list[list[list[float]]] | None = None,
    columns: list[dict[str, Any]] | None = None,
    walls: list[list[list[float]]] | None = None,
    beams: list[list[list[float]]] | None = None,
    drop_caps: list[list[list[float]]] | None = None,
    grids: list[dict[str, Any]] | None = None,
    tendons: list[list[list[float]]] | None = None,
    unit: str = "mm",
) -> dict[str, Any]:
    """Generate a layered R2010 DXF ready for ADAPT-Builder Import DXF/DWG."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        backup_file(out)

    import ezdxf

    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 4 if unit.lower() == "mm" else 6  # 4=mm, 6=m
    msp = doc.modelspace()

    layers_cfg = {
        "ADAPT_SLAB": 3,
        "ADAPT_OPENING": 1,
        "ADAPT_COLUMN": 5,
        "ADAPT_WALL": 4,
        "ADAPT_BEAM": 2,
        "ADAPT_DROPCAP": 6,
        "ADAPT_GRID": 8,
        "ADAPT_TENDON": 30,
    }
    for lname, color in layers_cfg.items():
        if lname not in doc.layers:
            doc.layers.add(lname, color=color)

    counts = {k: 0 for k in layers_cfg}

    def _add_poly_list(items: list[list[list[float]]] | None, layer: str, close: bool = True) -> None:
        if not items:
            return
        for pts in items:
            if len(pts) >= 2:
                pts2d = [(float(p[0]), float(p[1])) for p in pts]
                msp.add_lwpolyline(pts2d, close=close, dxfattribs={"layer": layer})
                counts[layer] += 1

    _add_poly_list(slabs, "ADAPT_SLAB", close=True)
    _add_poly_list(openings, "ADAPT_OPENING", close=True)
    _add_poly_list(drop_caps, "ADAPT_DROPCAP", close=True)

    # Columns: either polygon `points` or center `(x, y)` + `b` x `h`
    for col in columns or []:
        if "points" in col and len(col["points"]) >= 3:
            pts2d = [(float(p[0]), float(p[1])) for p in col["points"]]
            msp.add_lwpolyline(pts2d, close=True, dxfattribs={"layer": "ADAPT_COLUMN"})
        else:
            cx = float(col.get("x", 0.0))
            cy = float(col.get("y", 0.0))
            b = float(col.get("b", 400.0))
            h = float(col.get("h", 400.0))
            dx, dy = b / 2.0, h / 2.0
            rect = [(cx - dx, cy - dy), (cx + dx, cy - dy), (cx + dx, cy + dy), (cx - dx, cy + dy)]
            msp.add_lwpolyline(rect, close=True, dxfattribs={"layer": "ADAPT_COLUMN"})
        counts["ADAPT_COLUMN"] += 1

    # Walls and Beams: polyline or 2-point centerline
    for wall in walls or []:
        if len(wall) >= 2:
            pts2d = [(float(p[0]), float(p[1])) for p in wall]
            msp.add_lwpolyline(pts2d, close=(len(pts2d) >= 3), dxfattribs={"layer": "ADAPT_WALL"})
            counts["ADAPT_WALL"] += 1

    for beam in beams or []:
        if len(beam) == 2:
            msp.add_line((float(beam[0][0]), float(beam[0][1])), (float(beam[1][0]), float(beam[1][1])), dxfattribs={"layer": "ADAPT_BEAM"})
            counts["ADAPT_BEAM"] += 1
        elif len(beam) >= 3:
            msp.add_lwpolyline([(float(p[0]), float(p[1])) for p in beam], close=False, dxfattribs={"layer": "ADAPT_BEAM"})
            counts["ADAPT_BEAM"] += 1

    for grid in grids or []:
        p1 = grid.get("start", [0.0, 0.0])
        p2 = grid.get("end", [0.0, 0.0])
        msp.add_line((float(p1[0]), float(p1[1])), (float(p2[0]), float(p2[1])), dxfattribs={"layer": "ADAPT_GRID"})
        label = grid.get("label")
        if label:
            msp.add_text(str(label), height=250.0 if unit.lower() == "mm" else 0.25, dxfattribs={"layer": "ADAPT_GRID"}).set_placement((float(p1[0]), float(p1[1])))
        counts["ADAPT_GRID"] += 1

    _add_poly_list(tendons, "ADAPT_TENDON", close=False)

    doc.saveas(out)
    return {"file": str(out), "unit": unit, "entity_counts": counts}


def generate_inp_model(
    output_path: str,
    title: list[str] | None = None,
    nodes: list[dict[str, float]] | None = None,
    concrete_materials: list[dict[str, Any]] | None = None,
    sections: list[dict[str, Any]] | None = None,
    frame_elements: list[dict[str, Any]] | None = None,
    shell_elements: list[dict[str, Any]] | None = None,
    restraints: list[dict[str, Any]] | None = None,
    unit: str = "N-mm",
) -> dict[str, Any]:
    """Generate a clean ADAPT .INP file in N-mm SI format."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        backup_file(out)

    title_lines = title or ["ADAPT-MCP GENERATED MODEL", "", f'"{out.name}"']
    mats = concrete_materials or [{"id": 1, "code": "EC2", "a": 0.0, "b": 1.0, "w": 2.4e-5, "p": 2, "ec": 33000.0, "fc": 30.0, "nu": 0.2}]
    secs = sections or []
    nds = nodes or []
    frames = frame_elements or []
    shells = shell_elements or []
    rests = restraints or []

    lines: list[str] = ["START", "", f"TITLE N={len(title_lines)}"]
    lines.extend(f"\t{t}" for t in title_lines)
    lines.extend(["", f"UNIT U={unit}", "", f"CONCRETE PARAMETERS  N={len(mats)}"])
    for m in mats:
        lines.append(
            f"   {m.get('id', 1)} M={m.get('code', 'EC2')} A={m.get('a', 0.0):.6f} "
            f"B={m.get('b', 1.0):.6f} W={m.get('w', 2.4e-5):.6f} P={m.get('p', 2)}"
        )

    lines.extend(["", "MESH INPUT", "", f"NODES N={len(nds)}"])
    for idx, nd in enumerate(nds, start=1):
        nid = nd.get("id", idx)
        lines.append(f"   {nid} X={float(nd['x']):.6f} Y={float(nd['y']):.6f} Z={float(nd.get('z', 0.0)):.6f}")

    lines.extend(["", f"CONCRETE PROPERTIES  N={len(mats)}"])
    for m in mats:
        lines.append(f"   {m.get('id', 1)} E={float(m.get('ec', 33000.0)):.6f} U={float(m.get('nu', 0.2)):.6f}")

    lines.extend(["", f"SECTION PROPERTIES N={len(secs)}"])
    for idx, s in enumerate(secs, start=1):
        sid = s.get("id", idx)
        lines.append(
            f"   {sid} A={float(s.get('area', 0.0)):.6f} I22={float(s.get('i22', 0.0)):.6f} "
            f"I33={float(s.get('i33', 0.0)):.6f} J={float(s.get('j', 0.0)):.6f}"
        )

    lines.extend(["", f"FRAME ELEMENTS N={len(frames)}"])
    for idx, fr in enumerate(frames, start=1):
        fid = fr.get("id", idx)
        lines.append(
            f"   {fid} I={fr['i']} J={fr['j']} S={fr.get('section_id', 1)} M={fr.get('mat_id', 1)}"
        )

    lines.extend(["", f"SHELL ELEMENTS N={len(shells)}"])
    for idx, sh in enumerate(shells, start=1):
        shid = sh.get("id", idx)
        n_str = " ".join(f"{k}={v}" for k, v in sh.get("nodes", {}).items())
        lines.append(f"   {shid} {n_str} T={float(sh.get('thickness', 200.0)):.6f} M={sh.get('mat_id', 1)}")

    lines.extend(["", "MESH COMPLETE", "", "RESTRAINTS"])
    for r in rests:
        lines.append(
            f"   {r['node_id']} DX={r.get('dx', 1)} DY={r.get('dy', 1)} DZ={r.get('dz', 1)} "
            f"RX={r.get('rx', 0)} RY={r.get('ry', 0)} RZ={r.get('rz', 0)}"
        )

    lines.extend(["", "CHANGE COMPLETE", "", "STOP", ""])
    out.write_text("\n".join(lines), encoding="utf-8")

    return {
        "file": str(out),
        "counts": {
            "nodes": len(nds),
            "frames": len(frames),
            "shells": len(shells),
            "sections": len(secs),
            "restraints": len(rests),
        },
    }


def update_inp_parameters(
    inp_path: str,
    updates: dict[str, Any],
    output_path: str | None = None,
) -> dict[str, Any]:
    """Safely backup and update parameters (unit, concrete_e, concrete_nu, weight_w) in an .INP file."""
    src = Path(inp_path)
    if not src.is_file():
        return {"error": f"INP file not found: {inp_path}"}

    dst = Path(output_path) if output_path else src
    bak = backup_file(dst) if dst.exists() else None

    text = src.read_text(encoding="utf-8", errors="replace")
    applied: list[str] = []

    if "unit" in updates:
        new_text, n = re.subn(r"(?m)^UNIT\s+U=.*$", f"UNIT U={updates['unit']}", text)
        if n > 0:
            text = new_text
            applied.append(f"UNIT -> {updates['unit']}")

    if "concrete_e" in updates:
        e_val = float(updates["concrete_e"])
        new_text, n = re.subn(r"(\bCONCRETE PROPERTIES[\s\S]*?\bE=)([0-9.Ee+-]+)", rf"\g<1>{e_val:.6f}", text, count=1)
        if n > 0:
            text = new_text
            applied.append(f"CONCRETE E -> {e_val:.6f}")

    if "concrete_nu" in updates:
        nu_val = float(updates["concrete_nu"])
        new_text, n = re.subn(r"(\bCONCRETE PROPERTIES[\s\S]*?\bU=)([0-9.Ee+-]+)", rf"\g<1>{nu_val:.6f}", text, count=1)
        if n > 0:
            text = new_text
            applied.append(f"CONCRETE U -> {nu_val:.6f}")

    if "weight_w" in updates:
        w_val = float(updates["weight_w"])
        new_text, n = re.subn(r"(\bCONCRETE PARAMETERS[\s\S]*?\bW=)([0-9.Ee+-]+)", rf"\g<1>{w_val:.6f}", text, count=1)
        if n > 0:
            text = new_text
            applied.append(f"CONCRETE W -> {w_val:.6f}")

    dst.write_text(text, encoding="utf-8")
    return {"file": str(dst), "backup": bak, "applied_updates": applied}


def convert_etabs_to_adapt(
    etabs_data: dict[str, Any],
    output_dxf: str,
    output_summary_json: str | None = None,
) -> dict[str, Any]:
    """Convert structured ETABS floor geometry JSON (slabs, openings, columns, walls, beams, grids) to ADAPT DXF."""
    scale = float(etabs_data.get("scale_to_mm", 1.0))

    def _scale_pts(polys: list[list[list[float]]]) -> list[list[list[float]]]:
        return [[[float(p[0]) * scale, float(p[1]) * scale] for p in poly] for poly in polys]

    slabs = _scale_pts(etabs_data.get("slabs", []))
    openings = _scale_pts(etabs_data.get("openings", []))
    walls = _scale_pts(etabs_data.get("walls", []))
    beams = _scale_pts(etabs_data.get("beams", []))
    drop_caps = _scale_pts(etabs_data.get("drop_caps", []))

    cols: list[dict[str, Any]] = []
    for c in etabs_data.get("columns", []):
        if "points" in c:
            cols.append({"points": [[float(p[0]) * scale, float(p[1]) * scale] for p in c["points"]]})
        else:
            cols.append({
                "x": float(c.get("x", 0.0)) * scale,
                "y": float(c.get("y", 0.0)) * scale,
                "b": float(c.get("b", 400.0)) * scale,
                "h": float(c.get("h", 400.0)) * scale,
            })

    grids: list[dict[str, Any]] = []
    for g in etabs_data.get("grids", []):
        p1 = g.get("start", [0.0, 0.0])
        p2 = g.get("end", [0.0, 0.0])
        grids.append({
            "start": [float(p1[0]) * scale, float(p1[1]) * scale],
            "end": [float(p2[0]) * scale, float(p2[1]) * scale],
            "label": g.get("label", ""),
        })

    dxf_res = generate_dxf_model(
        output_path=output_dxf,
        slabs=slabs,
        openings=openings,
        columns=cols,
        walls=walls,
        beams=beams,
        drop_caps=drop_caps,
        grids=grids,
        unit="mm",
    )

    summary = {
        "source": etabs_data.get("source", "ETABS"),
        "story": etabs_data.get("story", ""),
        "elevation_mm": float(etabs_data.get("elevation_mm", 0.0)),
        "dxf_output": dxf_res,
        "loads_note": etabs_data.get("loads", []),
    }
    if output_summary_json:
        p = Path(output_summary_json)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
        summary["summary_json"] = str(p)

    return summary


def get_pt_criteria_preset(code: str = "EC2", concrete_grade: str = "B30") -> dict[str, Any]:
    """Return SI PT/RC design criteria presets for EC2, ACI318, and TCVN5574 mapping."""
    grades = {
        "B25": {"fck": 20.0, "fc_prime": 20.0, "ecm": 30000.0, "fctm": 2.2},
        "B30": {"fck": 22.0, "fc_prime": 25.0, "ecm": 32500.0, "fctm": 2.5},
        "B35": {"fck": 25.5, "fc_prime": 28.0, "ecm": 34500.0, "fctm": 2.8},
        "B40": {"fck": 29.0, "fc_prime": 32.0, "ecm": 36000.0, "fctm": 3.0},
        "C30/37": {"fck": 30.0, "fc_prime": 30.0, "ecm": 33000.0, "fctm": 2.9},
        "C35/45": {"fck": 35.0, "fc_prime": 35.0, "ecm": 34000.0, "fctm": 3.2},
        "C40/50": {"fck": 40.0, "fc_prime": 40.0, "ecm": 35000.0, "fctm": 3.5},
    }
    mat = grades.get(concrete_grade.upper(), grades["B30"])
    fck = mat["fck"]
    fc_ci = 0.75 * fck

    c = code.upper().replace(" ", "")
    if "ACI" in c:
        criteria = {
            "design_code": "ACI 318-14 / 318-19 (SI)",
            "transfer_compression_limit_mpa": round(0.60 * fc_ci, 2),
            "transfer_tension_limit_mpa": round(0.25 * (fc_ci ** 0.5), 2),
            "service_sustained_compression_mpa": round(0.45 * mat["fc_prime"], 2),
            "service_total_compression_mpa": round(0.60 * mat["fc_prime"], 2),
            "service_tension_uncracked_mpa": round(0.50 * (mat["fc_prime"] ** 0.5), 2),
            "service_tension_transition_mpa": round(1.00 * (mat["fc_prime"] ** 0.5), 2),
        }
    else:
        criteria = {
            "design_code": "Eurocode 2 (EN 1992-1-1) / TCVN 5574:2018 SI",
            "transfer_compression_limit_mpa": round(0.60 * fc_ci, 2),
            "transfer_tension_limit_mpa": round(mat["fctm"], 2),
            "service_quasi_perm_compression_mpa": round(0.45 * fck, 2),
            "service_characteristic_compression_mpa": round(0.60 * fck, 2),
            "service_tension_limit_fctm_mpa": round(mat["fctm"], 2),
        }

    return {
        "concrete_grade": concrete_grade,
        "units": "SI (mm, kN, MPa)",
        "material_mpa": mat,
        "stress_limits": criteria,
        "pt_guidelines": {
            "precompression_min_mpa": 0.9,
            "precompression_max_mpa": 3.5,
            "balanced_load_ratio_percent": "60% - 80% DL",
            "tendon_fpk_mpa": 1860.0,
            "jacking_stress_ratio": 0.75,
            "deflection_limits": {"total_quasi_perm": "L/250", "live_load": "L/360", "after_partitions": "L/480"},
        },
    }


def export_results_excel(project_path: str, output_xlsx: str, units: str = "SI") -> dict[str, Any]:
    """Export ADAPT project summary, .END status, .EQM equilibrium, and .ADO forces to formatted .xlsx."""
    info = inspect_project_dir(project_path)
    out = Path(output_xlsx)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        backup_file(out)

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    font_body = Font(name="Times New Roman", size=13)
    font_hdr = Font(name="Times New Roman", size=13, bold=True, color="FFFFFF")
    fill_hdr = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    thin = Side(style="thin", color="000000")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    def _style_sheet(ws: Any, headers: list[str], rows: list[list[Any]]) -> None:
        ws.append(headers)
        for col_idx in range(1, len(headers) + 1):
            c = ws.cell(row=1, column=col_idx)
            c.font = font_hdr
            c.fill = fill_hdr
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            c.border = border
        for row_idx, r in enumerate(rows, start=2):
            ws.append(r)
            for col_idx in range(1, len(headers) + 1):
                c = ws.cell(row=row_idx, column=col_idx)
                c.font = font_body
                c.alignment = Alignment(horizontal="center", vertical="center")
                c.border = border
        for col_idx in range(1, len(headers) + 1):
            col_letter = get_column_letter(col_idx)
            max_len = max((len(str(ws.cell(row=r, column=col_idx).value or "")) for r in range(1, ws.max_row + 1)), default=10)
            ws.column_dimensions[col_letter].width = min(max(max_len + 4, 12), 45)
        ws.row_dimensions[1].height = 28

    # Sheet 1: Summary
    ws_sum = wb.active
    ws_sum.title = "Project_Summary"
    kf = info.get("key_files", {})
    inp_data = parse_inp(kf["inp"], max_items=5) if kf.get("inp") else {}
    end_data = parse_end(kf["end"]) if kf.get("end") else {}
    sum_rows = [
        ["Project Root", info.get("project_root") or ""],
        ["INP File", kf.get("inp") or ""],
        ["INP Unit", inp_data.get("unit", "")],
        ["Nodes", inp_data.get("counts", {}).get("nodes", 0)],
        ["Frame Elements", inp_data.get("counts", {}).get("frame_elements", 0)],
        ["Shell Elements", inp_data.get("counts", {}).get("shell_elements", 0)],
        ["Execution Status", end_data.get("execution_status", "")],
        ["Solver Success", str(end_data.get("success", ""))],
    ]
    _style_sheet(ws_sum, ["Parameter", "Value"], sum_rows)

    # Sheet 2: Equilibrium
    ws_eqm = wb.create_sheet("Equilibrium_Check")
    eqm_rows: list[list[Any]] = []
    if kf.get("eqm"):
        eqm_data = parse_eqm(kf["eqm"], units=units)
        for lc in eqm_data.get("load_cases", []):
            app = lc.get("applied_load", {})
            rea = lc.get("reaction", {})
            dif = lc.get("percent_diff", {})
            eqm_rows.append([
                lc.get("load_case", ""),
                app.get("x", 0), app.get("y", 0), app.get("z", 0),
                rea.get("x", 0), rea.get("y", 0), rea.get("z", 0),
                dif.get("z", 0),
                str(lc.get("balanced", False)),
            ])
    _style_sheet(
        ws_eqm,
        ["Load Case", "Applied X (kN)", "Applied Y (kN)", "Applied Z (kN)", "Reaction X (kN)", "Reaction Y (kN)", "Reaction Z (kN)", "Diff Z (%)", "Balanced"],
        eqm_rows,
    )

    # Sheet 3: Column Forces (first R_LoadCase_*.ADO found)
    ws_col = wb.create_sheet("Column_Forces")
    col_rows: list[list[Any]] = []
    db_dir = Path(info["project_root"]) / "Databases" if info.get("project_root") else None
    ado_files = sorted(db_dir.rglob("R_*.ADO")) if db_dir and db_dir.is_dir() else []
    if ado_files:
        ado_data = parse_ado(ado_files[0], units=units, max_rows=500)
        for r in ado_data.get("col_top_bot_forces", []):
            col_rows.append([r["col_id"], r["end"], r["Fr"], r["Fs"], r["Fz"], r["Mrr"], r["Mss"], r["Mzz"]])
    _style_sheet(
        ws_col,
        ["Col ID", "End", "Fr (kN)", "Fs (kN)", "Fz (kN)", "Mrr (kN*m)", "Mss (kN*m)", "Mzz (kN*m)"],
        col_rows,
    )

    wb.save(out)
    return {
        "file": str(out),
        "sheets": wb.sheetnames,
        "equilibrium_cases": len(eqm_rows),
        "column_force_rows": len(col_rows),
    }
