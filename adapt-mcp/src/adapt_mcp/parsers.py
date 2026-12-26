"""Parsers for ADAPT-Builder text/database/solution files (.INP, .END, .EQM, .LOG, .ADC, .ADO, .OUT)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .config import convert_force, convert_length, convert_moment

_KV_RE = re.compile(r"([A-Za-z0-9_/\-]+)=([^\s]+)")
_SECTION_HEADER_RE = re.compile(r"^([A-Z][A-Z0-9 _/\-]+?)(?:\s+N=(\d+)|\s+U=([^\s]+))?$")


def _resolve_project_roots(project_path: str | Path) -> dict[str, Path | None]:
    """Locate project root, Databases, Solution, and Report directories from a .adm file or folder."""
    p = Path(project_path)
    candidates: list[Path] = []
    if p.is_file():
        # ADAPT stores Databases/Solution in a sibling folder matching stem or parent dir
        candidates.append(p.parent / p.stem)
        candidates.append(p.parent)
    elif p.is_dir():
        candidates.append(p)
        # Check if parent/stem style
        if not (p / "Databases").exists() and not (p / "Solution").exists():
            for child in p.iterdir():
                if child.is_dir() and ((child / "Databases").exists() or (child / "Solution").exists()):
                    candidates.append(child)
                    break

    root = candidates[0] if candidates else p
    for c in candidates:
        if (c / "Databases").exists() or (c / "Solution").exists():
            root = c
            break

    return {
        "input_path": p,
        "project_root": root if root.exists() else None,
        "databases_dir": (root / "Databases") if (root / "Databases").is_dir() else None,
        "solution_dir": (root / "Solution") if (root / "Solution").is_dir() else None,
        "report_dir": (root / "Report") if (root / "Report").is_dir() else None,
    }


def _find_first_by_ext(directory: Path | None, ext: str) -> Path | None:
    if not directory or not directory.is_dir():
        return None
    matches = sorted(directory.glob(f"*{ext}"), key=lambda x: x.name.lower())
    if not matches:
        matches = sorted(directory.glob(f"*{ext.lower()}"), key=lambda x: x.name.lower())
    return matches[0] if matches else None


def inspect_project_dir(project_path: str) -> dict[str, Any]:
    """Inspect an ADAPT project (.adm or folder) and list all Databases/Solution/Report artifacts."""
    roots = _resolve_project_roots(project_path)
    db_dir = roots["databases_dir"]
    sol_dir = roots["solution_dir"]
    rep_dir = roots["report_dir"]

    def _list_files(d: Path | None, limit: int = 80) -> list[dict[str, Any]]:
        if not d or not d.is_dir():
            return []
        items = []
        for f in sorted(d.rglob("*")):
            if f.is_file():
                items.append({
                    "name": str(f.relative_to(d)),
                    "path": str(f),
                    "ext": f.suffix.lower(),
                    "size_bytes": f.stat().st_size,
                })
                if len(items) >= limit:
                    break
        return items

    key_files = {
        "inp": str(p) if (p := _find_first_by_ext(db_dir, ".INP")) else None,
        "adc": str(p) if (p := _find_first_by_ext(db_dir, ".ADC")) else None,
        "log": str(p) if (p := _find_first_by_ext(db_dir, ".LOG")) else None,
        "flo": str(p) if (p := _find_first_by_ext(db_dir, ".flo")) else None,
        "end": str(p) if (p := _find_first_by_ext(sol_dir, ".END")) else None,
        "eqm": str(p) if (p := _find_first_by_ext(sol_dir, ".EQM")) else None,
        "out": str(p) if (p := _find_first_by_ext(sol_dir, ".OUT")) else None,
    }

    return {
        "input_path": str(roots["input_path"]),
        "project_root": str(roots["project_root"]) if roots["project_root"] else None,
        "key_files": key_files,
        "databases_files": _list_files(db_dir),
        "solution_files": _list_files(sol_dir),
        "report_files": _list_files(rep_dir),
    }


def parse_inp(inp_path: str, max_items: int = 50) -> dict[str, Any]:
    """Parse ADAPT .INP file: counts, unit, materials, sections, bounding box, and bounded samples."""
    path = Path(inp_path)
    if not path.is_file():
        return {"error": f"INP file not found: {inp_path}"}

    sections_found: list[str] = []
    title_lines: list[str] = []
    unit_str = ""
    concrete_params: list[dict[str, Any]] = []
    concrete_props: list[dict[str, Any]] = []
    section_props: list[dict[str, Any]] = []
    nodes_sample: list[dict[str, Any]] = []
    frames_sample: list[dict[str, Any]] = []
    shells_sample: list[dict[str, Any]] = []
    restraints_sample: list[str] = []

    counts: dict[str, int] = {
        "nodes": 0,
        "frame_elements": 0,
        "shell_elements": 0,
        "macro_elements": 0,
        "section_properties": 0,
        "concrete_materials": 0,
        "restraints": 0,
    }

    min_x = min_y = min_z = float("inf")
    max_x = max_y = max_z = float("-inf")
    current_section = ""

    with path.open("r", encoding="utf-8", errors="replace") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line:
                continue

            m = _SECTION_HEADER_RE.match(line)
            if m and not line[0].isdigit():
                sec_name = m.group(1).strip()
                n_val = int(m.group(2)) if m.group(2) else None
                u_val = m.group(3)
                current_section = sec_name
                sections_found.append(sec_name)
                if sec_name == "UNIT" and u_val:
                    unit_str = u_val
                elif sec_name == "NODES" and n_val is not None:
                    counts["nodes"] = n_val
                elif sec_name == "FRAME ELEMENTS" and n_val is not None:
                    counts["frame_elements"] = n_val
                elif sec_name == "SHELL ELEMENTS" and n_val is not None:
                    counts["shell_elements"] = n_val
                elif sec_name == "MACRO ELEMENTS" and n_val is not None:
                    counts["macro_elements"] = n_val
                elif sec_name == "SECTION PROPERTIES" and n_val is not None:
                    counts["section_properties"] = n_val
                elif sec_name == "CONCRETE PARAMETERS" and n_val is not None:
                    counts["concrete_materials"] = n_val
                continue

            if current_section == "TITLE":
                title_lines.append(line.strip('"'))
            elif current_section == "CONCRETE PARAMETERS":
                kv = dict(_KV_RE.findall(line))
                if kv:
                    concrete_params.append({"raw": line, **kv})
            elif current_section == "CONCRETE PROPERTIES":
                kv = dict(_KV_RE.findall(line))
                if kv:
                    concrete_props.append({"raw": line, **kv})
            elif current_section == "SECTION PROPERTIES":
                kv = dict(_KV_RE.findall(line))
                if kv and len(section_props) < max_items:
                    section_props.append({"raw": line, **kv})
            elif current_section == "NODES":
                kv = dict(_KV_RE.findall(line))
                if "X" in kv and "Y" in kv and "Z" in kv:
                    x, y, z = float(kv["X"]), float(kv["Y"]), float(kv["Z"])
                    min_x, max_x = min(min_x, x), max(max_x, x)
                    min_y, max_y = min(min_y, y), max(max_y, y)
                    min_z, max_z = min(min_z, z), max(max_z, z)
                    if counts["nodes"] == 0:
                        counts["nodes"] += 1
                    if len(nodes_sample) < max_items:
                        parts = line.split()
                        nid = int(parts[0]) if parts[0].isdigit() else None
                        nodes_sample.append({"id": nid, "x_mm": x, "y_mm": y, "z_mm": z})
            elif current_section == "FRAME ELEMENTS":
                if len(frames_sample) < max_items and line[0].isdigit():
                    frames_sample.append({"raw": line})
            elif current_section == "SHELL ELEMENTS":
                if len(shells_sample) < max_items and line[0].isdigit():
                    shells_sample.append({"raw": line})
            elif current_section == "RESTRAINTS":
                counts["restraints"] += 1
                if len(restraints_sample) < max_items:
                    restraints_sample.append(line)

    bbox_mm = None
    bbox_m = None
    if min_x != float("inf"):
        bbox_mm = {
            "min_x": round(min_x, 3),
            "max_x": round(max_x, 3),
            "min_y": round(min_y, 3),
            "max_y": round(max_y, 3),
            "min_z": round(min_z, 3),
            "max_z": round(max_z, 3),
        }
        bbox_m = {k: convert_length(v, "SI") for k, v in bbox_mm.items()}

    return {
        "file": str(path),
        "title": title_lines,
        "unit": unit_str or "unknown",
        "sections": sections_found,
        "counts": counts,
        "bounding_box_mm": bbox_mm,
        "bounding_box_m": bbox_m,
        "concrete_parameters": concrete_params,
        "concrete_properties": concrete_props,
        "section_properties_sample": section_props,
        "nodes_sample": nodes_sample,
        "frames_sample": frames_sample,
        "shells_sample": shells_sample,
        "restraints_sample": restraints_sample,
    }


def parse_tilde_data(file_path: str) -> dict[str, list[str]]:
    """Parse ~DATA <BLOCK> ... ~END_DATA sections used by .END, .ADC, .ADO, .EQM."""
    path = Path(file_path)
    if not path.is_file():
        return {}
    blocks: dict[str, list[str]] = {}
    current_block: str | None = None
    with path.open("r", encoding="utf-8", errors="replace") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("//"):
                continue
            if line.startswith("~DATA "):
                current_block = line[6:].strip()
                blocks.setdefault(current_block, [])
            elif line.startswith("~END_DATA"):
                current_block = None
            elif current_block is not None:
                # Strip inline // comments
                clean = line.split("//")[0].strip()
                if clean:
                    blocks[current_block].append(clean)
    return blocks


def parse_end(end_path: str) -> dict[str, Any]:
    """Parse ADAPT .END solver status file."""
    path = Path(end_path)
    if not path.is_file():
        return {"error": f"END file not found: {end_path}"}
    blocks = parse_tilde_data(end_path)
    id_lines = [s.strip('"') for s in blocks.get("ID_OF_THIS_FILE", [])]
    exec_lines = blocks.get("EXECUTION_STATUS", [])
    comment_lines = blocks.get("COMMENTS", [])

    status_code = None
    if exec_lines:
        try:
            status_code = int(exec_lines[0].split()[0])
        except ValueError:
            pass

    reliable = None
    ado_writable = None
    if len(comment_lines) >= 1:
        try:
            reliable = int(comment_lines[0].split()[0]) == 1
        except ValueError:
            pass
    if len(comment_lines) >= 2:
        ado_writable = comment_lines[1].strip().upper() == "YES"

    return {
        "file": str(path),
        "execution_status": status_code,
        "success": status_code == 1,
        "solution_reliable": reliable,
        "ado_writable": ado_writable,
        "file_id": id_lines,
    }


def parse_eqm(eqm_path: str, units: str = "SI") -> dict[str, Any]:
    """Parse ADAPT .EQM equilibrium check per load case."""
    path = Path(eqm_path)
    if not path.is_file():
        return {"error": f"EQM file not found: {eqm_path}"}

    cases: list[dict[str, Any]] = []
    current_case: dict[str, Any] | None = None

    num_re = re.compile(r"[-+]?\d+(?:\.\d+)?(?:[Ee][-+]?\d+)?")

    with path.open("r", encoding="utf-8", errors="replace") as f:
        for raw_line in f:
            line = raw_line.strip()
            if line.startswith("LOAD CASE NAME"):
                if current_case:
                    cases.append(current_case)
                name = line.split("=", 1)[1].strip().strip('"')
                current_case = {"load_case": name}
            elif current_case is not None:
                if line.startswith("TOTAL APPLIED LOAD"):
                    nums = [float(x) for x in num_re.findall(line.split("=", 1)[-1])]
                    if len(nums) >= 3:
                        current_case["applied_load"] = {
                            "x": convert_force(nums[0], units),
                            "y": convert_force(nums[1], units),
                            "z": convert_force(nums[2], units),
                            "unit": "kN" if units.upper() == "SI" else "N",
                        }
                elif line.startswith("TOTAL REACTION"):
                    nums = [float(x) for x in num_re.findall(line.split("=", 1)[-1])]
                    if len(nums) >= 3:
                        current_case["reaction"] = {
                            "x": convert_force(nums[0], units),
                            "y": convert_force(nums[1], units),
                            "z": convert_force(nums[2], units),
                            "unit": "kN" if units.upper() == "SI" else "N",
                        }
                elif line.startswith("%DIFFERENCE"):
                    nums = [float(x) for x in num_re.findall(line.split("=", 1)[-1])]
                    if len(nums) >= 3:
                        current_case["percent_diff"] = {"x": nums[0], "y": nums[1], "z": nums[2]}
                        current_case["balanced"] = max(abs(n) for n in nums[:3]) < 0.5

    if current_case:
        cases.append(current_case)

    all_balanced = all(c.get("balanced", False) for c in cases) if cases else False
    return {
        "file": str(path),
        "units": "kN" if units.upper() == "SI" else "N",
        "load_case_count": len(cases),
        "all_balanced": all_balanced,
        "load_cases": cases,
    }


def parse_log(log_path: str) -> dict[str, Any]:
    """Parse ADAPT .LOG file for load cases, warnings, and errors."""
    path = Path(log_path)
    if not path.is_file():
        return {"error": f"LOG file not found: {log_path}"}
    load_cases: list[str] = []
    warnings: list[str] = []
    errors: list[str] = []

    with path.open("r", encoding="utf-8", errors="replace") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line:
                continue
            upper = line.upper()
            if "LOADCASE_" in upper or "COMBINATION" in upper:
                load_cases.append(line)
            if "ERROR" in upper:
                errors.append(line)
            elif "WARNING" in upper:
                warnings.append(line)

    return {
        "file": str(path),
        "load_cases": load_cases,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors[:50],
        "warnings": warnings[:50],
    }


def parse_ado(ado_path: str, units: str = "SI", max_rows: int = 200) -> dict[str, Any]:
    """Parse ADAPT .ADO result files (e.g., R_LoadCase_*.ADO column top/bot forces)."""
    path = Path(ado_path)
    if not path.is_file():
        return {"error": f"ADO file not found: {ado_path}"}

    blocks = parse_tilde_data(ado_path)
    col_forces: list[dict[str, Any]] = []
    raw_col_lines = blocks.get("COL_TOP_BOT_FORCES", [])
    for line in raw_col_lines:
        parts = line.split()
        # Skip header descriptor line like `100000 "COL_TOP_BOT_FORCES"`
        if len(parts) < 8 or parts[1].startswith('"'):
            continue
        try:
            col_id = int(parts[0])
            end_tag = parts[1]
            fr = convert_force(float(parts[2]), units)
            fs = convert_force(float(parts[3]), units)
            fz = convert_force(float(parts[4]), units)
            mrr = convert_moment(float(parts[5]), units)
            mss = convert_moment(float(parts[6]), units)
            mzz = convert_moment(float(parts[7]), units)
            col_forces.append({
                "col_id": col_id,
                "end": end_tag,
                "Fr": fr,
                "Fs": fs,
                "Fz": fz,
                "Mrr": mrr,
                "Mss": mss,
                "Mzz": mzz,
            })
            if len(col_forces) >= max_rows:
                break
        except (ValueError, IndexError):
            continue

    return {
        "file": str(path),
        "units": {"force": "kN", "moment": "kN*m"} if units.upper() == "SI" else {"force": "N", "moment": "N*mm"},
        "blocks": {k: len(v) for k, v in blocks.items()},
        "col_top_bot_forces_count": len(col_forces),
        "col_top_bot_forces": col_forces,
    }


def parse_out_summary(out_path: str, max_lines: int = 100) -> dict[str, Any]:
    """Stream large ADAPT .OUT file and extract headers, warnings/errors, and summary."""
    path = Path(out_path)
    if not path.is_file():
        return {"error": f"OUT file not found: {out_path}"}

    total_lines = 0
    headers: list[str] = []
    warnings: list[str] = []
    errors: list[str] = []
    prev_line = ""

    with path.open("r", encoding="utf-8", errors="replace") as f:
        for raw_line in f:
            total_lines += 1
            line = raw_line.strip()
            if not line:
                continue
            if set(line) <= {"=", "-"} and len(line) >= 5 and prev_line:
                if len(headers) < max_lines:
                    headers.append(prev_line)
            upper = line.upper()
            if "ERROR" in upper and len(errors) < max_lines:
                errors.append(f"L{total_lines}: {line}")
            elif "WARNING" in upper and len(warnings) < max_lines:
                warnings.append(f"L{total_lines}: {line}")
            prev_line = line

    return {
        "file": str(path),
        "size_bytes": path.stat().st_size,
        "total_lines": total_lines,
        "section_headers": headers,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
    }


def list_project_load_cases(project_path: str) -> dict[str, Any]:
    """Scan Databases/ recursively for .ADO files and classify load cases, combinations, and column reaction ADOs."""
    roots = _resolve_project_roots(project_path)
    db_dir = roots["databases_dir"]
    if not db_dir or not db_dir.is_dir():
        return {"error": f"Databases directory not found for: {project_path}"}

    load_cases: list[dict[str, Any]] = []
    combinations: list[dict[str, Any]] = []
    column_ados: list[dict[str, Any]] = []

    for f in sorted(db_dir.rglob("*.ADO")):
        name_low = f.name.lower()
        entry = {"name": f.stem, "file": f.name, "path": str(f), "size_bytes": f.stat().st_size}
        if name_low.startswith("r_"):
            column_ados.append(entry)
        elif "combination" in name_low:
            combinations.append(entry)
        else:
            load_cases.append(entry)

    return {
        "project_root": str(roots["project_root"]),
        "databases_dir": str(db_dir),
        "load_case_count": len(load_cases),
        "combination_count": len(combinations),
        "column_reaction_ado_count": len(column_ados),
        "load_cases": load_cases,
        "combinations": combinations,
        "column_reaction_ados": column_ados,
    }


def parse_ado_full(ado_path: str, units: str = "SI", max_rows: int = 100) -> dict[str, Any]:
    """Parse all structural blocks in an ADAPT .ADO file and return envelope/extreme statistics."""
    path = Path(ado_path)
    if not path.is_file():
        return {"error": f"ADO file not found: {ado_path}"}

    blocks = parse_tilde_data(ado_path)

    # 1. TOTAL_DISPLACEMENTS: NODE X Y Z XX YY ZZ
    disp_count = 0
    min_z = {"val": float("inf"), "node": None}
    max_z = {"val": float("-inf"), "node": None}
    max_abs_x = {"val": 0.0, "node": None}
    max_abs_y = {"val": 0.0, "node": None}
    for line in blocks.get("TOTAL_DISPLACEMENTS", []):
        parts = line.split()
        if len(parts) < 4 or parts[1].startswith('"'):
            continue
        try:
            nid = int(parts[0])
            x, y, z = float(parts[1]), float(parts[2]), float(parts[3])
            disp_count += 1
            if z < min_z["val"]:
                min_z = {"val": round(z, 4), "node": nid}
            if z > max_z["val"]:
                max_z = {"val": round(z, 4), "node": nid}
            if abs(x) > max_abs_x["val"]:
                max_abs_x = {"val": round(abs(x), 4), "node": nid}
            if abs(y) > max_abs_y["val"]:
                max_abs_y = {"val": round(abs(y), 4), "node": nid}
        except ValueError:
            continue

    # 2. SHELL_FORCES: ELEM NODE FX FY FZ MXX MYY MZZ (N, N*mm -> kN, kN*m in SI)
    sf_count = 0
    max_mxx = {"val": float("-inf"), "elem": None, "node": None}
    min_mxx = {"val": float("inf"), "elem": None, "node": None}
    max_myy = {"val": float("-inf"), "elem": None, "node": None}
    min_myy = {"val": float("inf"), "elem": None, "node": None}
    max_abs_fz = {"val": 0.0, "elem": None, "node": None}
    for line in blocks.get("SHELL_FORCES", []):
        parts = line.split()
        if len(parts) < 8 or parts[1].startswith('"'):
            continue
        try:
            eid, nid = int(parts[0]), int(parts[1])
            fz = abs(convert_force(float(parts[4]), units))
            mxx = convert_moment(float(parts[5]), units)
            myy = convert_moment(float(parts[6]), units)
            sf_count += 1
            if mxx > max_mxx["val"]:
                max_mxx = {"val": mxx, "elem": eid, "node": nid}
            if mxx < min_mxx["val"]:
                min_mxx = {"val": mxx, "elem": eid, "node": nid}
            if myy > max_myy["val"]:
                max_myy = {"val": myy, "elem": eid, "node": nid}
            if myy < min_myy["val"]:
                min_myy = {"val": myy, "elem": eid, "node": nid}
            if fz > max_abs_fz["val"]:
                max_abs_fz = {"val": fz, "elem": eid, "node": nid}
        except ValueError:
            continue

    # 3. SERVICE_STRESSES: NODE TOP_SXX TOP_SYY TOP_SXY BOT_SXX BOT_SYY BOT_SXY (MPa)
    ss_count = 0
    top_max_t = {"val": float("-inf"), "node": None}
    top_max_c = {"val": float("inf"), "node": None}
    bot_max_t = {"val": float("-inf"), "node": None}
    bot_max_c = {"val": float("inf"), "node": None}
    for line in blocks.get("SERVICE_STRESSES", []):
        parts = line.split()
        if len(parts) < 7 or parts[1].startswith('"'):
            continue
        try:
            nid = int(parts[0])
            tsxx, tsyy = float(parts[1]), float(parts[2])
            bsxx, bsyy = float(parts[4]), float(parts[5])
            ss_count += 1
            tmax, tmin = max(tsxx, tsyy), min(tsxx, tsyy)
            bmax, bmin = max(bsxx, bsyy), min(bsxx, bsyy)
            if tmax > top_max_t["val"]:
                top_max_t = {"val": round(tmax, 4), "node": nid}
            if tmin < top_max_c["val"]:
                top_max_c = {"val": round(tmin, 4), "node": nid}
            if bmax > bot_max_t["val"]:
                bot_max_t = {"val": round(bmax, 4), "node": nid}
            if bmin < bot_max_c["val"]:
                bot_max_c = {"val": round(bmin, 4), "node": nid}
        except ValueError:
            continue

    # 4. TENDON_FORCES: TENDON_ID SEG_ID ELEM_TYPE ELEM_ID MAT_ID AREA TOTAL_FORCE PERCENT_LOSS TOTAL_STRESS
    tf_count = 0
    tendon_ids: set[int] = set()
    forces_kn: list[float] = []
    stresses_mpa: list[float] = []
    losses_pct: list[float] = []
    per_tendon: dict[int, dict[str, Any]] = {}
    for line in blocks.get("TENDON_FORCES", []):
        parts = line.split()
        if len(parts) < 9 or parts[1].startswith('"'):
            continue
        try:
            tid = int(parts[0])
            area = float(parts[5])
            force_kn = convert_force(float(parts[6]), units)
            loss_pct = float(parts[7])
            stress_mpa = float(parts[8])
            tf_count += 1
            tendon_ids.add(tid)
            forces_kn.append(force_kn)
            stresses_mpa.append(stress_mpa)
            losses_pct.append(loss_pct)
            td = per_tendon.setdefault(tid, {"tendon_id": tid, "area_mm2": area, "segments": 0, "min_force_kn": float("inf"), "max_force_kn": float("-inf"), "max_loss_pct": 0.0})
            td["segments"] += 1
            td["min_force_kn"] = min(td["min_force_kn"], force_kn)
            td["max_force_kn"] = max(td["max_force_kn"], force_kn)
            td["max_loss_pct"] = max(td["max_loss_pct"], loss_pct)
        except ValueError:
            continue

    # 5. COL_TOP_BOT_FORCES
    col_data = parse_ado(ado_path, units=units, max_rows=max_rows) if "COL_TOP_BOT_FORCES" in blocks else None

    return {
        "file": str(path),
        "units": {"length": "mm", "force": "kN", "moment": "kN*m", "stress": "MPa"} if units.upper() == "SI" else "N-mm",
        "block_line_counts": {k: len(v) for k, v in blocks.items()},
        "displacements": {
            "node_count": disp_count,
            "min_z_mm": min_z if disp_count else None,
            "max_z_mm": max_z if disp_count else None,
            "max_abs_x_mm": max_abs_x if disp_count else None,
            "max_abs_y_mm": max_abs_y if disp_count else None,
        },
        "shell_forces": {
            "row_count": sf_count,
            "max_mxx": max_mxx if sf_count else None,
            "min_mxx": min_mxx if sf_count else None,
            "max_myy": max_myy if sf_count else None,
            "min_myy": min_myy if sf_count else None,
            "max_abs_fz": max_abs_fz if sf_count else None,
        },
        "service_stresses": {
            "node_count": ss_count,
            "top_max_tension_mpa": top_max_t if ss_count else None,
            "top_max_compression_mpa": top_max_c if ss_count else None,
            "bot_max_tension_mpa": bot_max_t if ss_count else None,
            "bot_max_compression_mpa": bot_max_c if ss_count else None,
        },
        "tendon_forces": {
            "tendon_count": len(tendon_ids),
            "segment_count": tf_count,
            "avg_force_kn": round(sum(forces_kn) / len(forces_kn), 3) if forces_kn else None,
            "min_force_kn": round(min(forces_kn), 3) if forces_kn else None,
            "max_force_kn": round(max(forces_kn), 3) if forces_kn else None,
            "avg_stress_mpa": round(sum(stresses_mpa) / len(stresses_mpa), 2) if stresses_mpa else None,
            "max_loss_percent": round(max(losses_pct), 2) if losses_pct else None,
            "per_tendon_sample": list(per_tendon.values())[:max_rows],
        },
        "col_top_bot_forces": col_data.get("col_top_bot_forces", []) if col_data else [],
    }
