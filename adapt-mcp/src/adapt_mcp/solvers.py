"""Headless console solver execution for ADAPT-Builder 2019."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Any

from .config import ADAPT_INSTALL_DIR, SOLVER_BINARIES, backup_file, inspect_pe_header
from .parsers import inspect_project_dir, parse_end, parse_eqm


def list_solvers() -> dict[str, Any]:
    """List ADAPT solver & application binaries with PE architecture and CUI/GUI subsystem."""
    items: dict[str, Any] = {}
    for key, meta in SOLVER_BINARIES.items():
        exe_path = ADAPT_INSTALL_DIR / meta["exe"]
        pe = inspect_pe_header(exe_path)
        items[key] = {
            "exe": meta["exe"],
            "path": str(exe_path),
            "exists": exe_path.is_file(),
            "size_bytes": exe_path.stat().st_size if exe_path.is_file() else 0,
            "role": meta["role"],
            "arch": pe["arch"],
            "subsystem": pe["subsystem"],
            "headless_supported": bool(meta["console"] and pe["subsystem"] == "CUI"),
        }
    return {"install_dir": str(ADAPT_INSTALL_DIR), "binaries": items}


def run_console_solver(
    solver_key: str,
    args: list[str] | None = None,
    working_dir: str | None = None,
    timeout_sec: int = 120,
    stdin_text: str | None = None,
) -> dict[str, Any]:
    """Run an ADAPT console solver invisibly (CREATE_NO_WINDOW + SW_HIDE, zero focus steal)."""
    key = solver_key.lower()
    if key not in SOLVER_BINARIES:
        return {"ok": False, "error": f"Unknown solver key '{solver_key}'. Valid: {list(SOLVER_BINARIES)}"}

    meta = SOLVER_BINARIES[key]
    exe_path = ADAPT_INSTALL_DIR / meta["exe"]
    if not exe_path.is_file():
        return {"ok": False, "error": f"Executable not found: {exe_path}"}

    pe = inspect_pe_header(exe_path)
    if not meta["console"] or pe["subsystem"] != "CUI":
        return {
            "ok": False,
            "error": f"'{meta['exe']}' is a {pe['subsystem']} application, not a headless console solver.",
        }

    cwd = Path(working_dir) if working_dir else Path.cwd()
    if not cwd.is_dir():
        return {"ok": False, "error": f"Working directory does not exist: {cwd}"}

    cmd = [str(exe_path), *(args or [])]
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = 0  # SW_HIDE

    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            input=stdin_text,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            startupinfo=startupinfo,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        elapsed = round(time.perf_counter() - t0, 3)
        return {
            "ok": proc.returncode == 0,
            "solver": key,
            "command": cmd,
            "working_dir": str(cwd),
            "returncode": proc.returncode,
            "elapsed_sec": elapsed,
            "stdout_tail": proc.stdout[-3000:] if proc.stdout else "",
            "stderr_tail": proc.stderr[-2000:] if proc.stderr else "",
        }
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "solver": key,
            "command": cmd,
            "working_dir": str(cwd),
            "error": f"Timed out after {timeout_sec}s",
        }


def ensure_wall_coordinate_file(db_dir: Path, project_name: str, force: bool = False) -> Path:
    """Ensure Databases/wall_coordinate.txt exists with exact ADAPT header (required by FRAME.exe)."""
    wc_path = db_dir / "wall_coordinate.txt"
    if force or not wc_path.is_file() or wc_path.stat().st_size < 700:
        content = (
            " // --------------------------------------------------------------------------------------------\r\n"
            " //                                 ADAPT CORPORATION                                           \r\n"
            " //             1733 Woodside Road, Suite 220, Redwood City, CA 94061 USA                       \r\n"
            " //                      Tel: (650) 306 2400, Fax: (650) 364 4678                               \r\n"
            " //            E-mail: support@adaptsoft.com,  Web site: www.adaptsoft.com                      \r\n"
            " // --------------------------------------------------------------------------------------------\r\n"
            " // This is the input file of ADAPT BUILDER WITH WALL COORDINATES.                               \r\n"
            " // 132-column text file.                                                                        \r\n"
            " // All units in N-mm.                                                                           \r\n"
            " // All real numbers are given in scientific notation, to differenciate them from integer numbers.\r\n"
            " // Real numbers are defined with 6 significant digits (mantissa) plus the sign field.          \r\n\r\n"
            "~DATA ID_OF_THIS_FILE\r\n"
            '"wall_coordinate.txt"\r\n'
            '"1206 01"\r\n'
            '"11:23"\r\n'
            '"BUILDER"\r\n'
            '"5.00"\r\n'
            "~END_DATA ID_OF_THIS_FILE\r\n\r\n"
            "~DATA NAME_AND_VERSION\r\n"
            f'"{project_name}"\r\n'
            '"2026"\r\n'
            '"00:00"\r\n'
            "~END_DATA NAME_AND_VERSION\r\n\r\n"
            "~DATA WALL_COORDINATES\r\n"
            "//coordinates\r\n"
            "//ID X1 Y1 Z1 X2 Y2 Z2\r\n"
            "0\r\n"
            "~END_DATA WALL_COORDINATES\r\n"
        )
        wc_path.write_bytes(content.encode("utf-8"))
    return wc_path


def run_fem_analysis(
    project_path: str,
    timeout_sec: int = 300,
    backup: bool = True,
) -> dict[str, Any]:
    """Locate .INP and run FRAME.exe headlessly, then parse resulting .END and .EQM."""
    info = inspect_project_dir(project_path)
    root = info.get("project_root")
    inp_path = info.get("key_files", {}).get("inp")
    if not root or not inp_path:
        return {"ok": False, "error": f"Could not locate project root or .INP in {project_path}"}

    sol_dir = Path(root) / "Solution"
    sol_dir.mkdir(parents=True, exist_ok=True)
    backup_path = None
    if backup and any(sol_dir.iterdir()):
        backup_path = backup_file(sol_dir)

    inp_file = Path(inp_path)
    ensure_wall_coordinate_file(inp_file.parent, inp_file.stem)
    res = run_console_solver(
        solver_key="frame",
        args=[],
        working_dir=str(root),
        timeout_sec=timeout_sec,
        stdin_text=f"{inp_file.stem}\n",
    )

    updated = inspect_project_dir(project_path)
    kf = updated.get("key_files", {})
    end_res = parse_end(kf["end"]) if kf.get("end") else None
    eqm_res = parse_eqm(kf["eqm"], units="SI") if kf.get("eqm") else None

    return {
        "ok": res.get("ok", False) and (end_res.get("success", False) if end_res else False),
        "project_root": str(root),
        "inp_file": str(inp_file),
        "solution_backup": backup_path,
        "solver_run": res,
        "end_status": end_res,
        "equilibrium_summary": {
            "all_balanced": eqm_res.get("all_balanced"),
            "load_case_count": eqm_res.get("load_case_count"),
        } if eqm_res else None,
    }
