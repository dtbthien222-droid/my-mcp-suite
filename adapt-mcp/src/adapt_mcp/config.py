"""Configuration, binary registry, SI unit helpers, and backup utilities for adapt-mcp."""

from __future__ import annotations

import os
import shutil
import struct
from datetime import datetime
from pathlib import Path
from typing import Any

ADAPT_INSTALL_DIR = Path(os.environ.get("ADAPT_INSTALL_DIR", r"D:\ADAPT"))

# Solver and application binaries inside ADAPT_INSTALL_DIR
SOLVER_BINARIES: dict[str, dict[str, Any]] = {
    "mesher": {
        "exe": "AdaptMesher.exe",
        "role": "FEM mesh generator",
        "console": True,
    },
    "frame": {
        "exe": "FRAME.exe",
        "role": "3D finite element solver (x64)",
        "console": True,
    },
    "frame150": {
        "exe": "FRAME150.exe",
        "role": "Legacy 3D finite element solver (x86)",
        "console": True,
    },
    "designer": {
        "exe": "designer.exe",
        "role": "RC/PT section designer",
        "console": True,
    },
    "friction": {
        "exe": "friction.exe",
        "role": "Tendon friction and elongation solver",
        "console": True,
    },
    "punshear": {
        "exe": "punshear.exe",
        "role": "Punching shear check solver",
        "console": True,
    },
    "builder": {
        "exe": "builder.exe",
        "role": "ADAPT-Builder main GUI application",
        "console": False,
    },
    "report": {
        "exe": "report\\ADPTRGEXE.exe",
        "role": "Report generator executable",
        "console": False,
    },
}

# Unit conversion factors from ADAPT internal N-mm to SI (kN, m, MPa)
FORCE_N_TO_KN = 1e-3
MOMENT_NMM_TO_KNM = 1e-6
STRESS_NMM2_TO_MPA = 1.0
LENGTH_MM_TO_M = 1e-3


def convert_force(value_n: float, units: str = "SI") -> float:
    """Convert force from N to kN when units == 'SI', else keep N."""
    return round(value_n * FORCE_N_TO_KN, 4) if units.upper() == "SI" else value_n


def convert_moment(value_nmm: float, units: str = "SI") -> float:
    """Convert moment from N*mm to kN*m when units == 'SI', else keep N*mm."""
    return round(value_nmm * MOMENT_NMM_TO_KNM, 4) if units.upper() == "SI" else value_nmm


def convert_length(value_mm: float, units: str = "SI") -> float:
    """Convert length from mm to m when units == 'SI', else keep mm."""
    return round(value_mm * LENGTH_MM_TO_M, 4) if units.upper() == "SI" else value_mm


def inspect_pe_header(exe_path: Path) -> dict[str, str]:
    """Read PE machine architecture and subsystem (CUI vs GUI) from an EXE."""
    if not exe_path.is_file():
        return {"arch": "missing", "subsystem": "missing"}
    try:
        with exe_path.open("rb") as f:
            f.seek(0x3C)
            pe_offset = struct.unpack("<i", f.read(4))[0]
            f.seek(pe_offset + 4)
            machine = struct.unpack("<H", f.read(2))[0]
            f.seek(pe_offset + 0x5C)
            subsystem = struct.unpack("<H", f.read(2))[0]
        arch = "x64" if machine == 0x8664 else ("x86" if machine == 0x14C else hex(machine))
        sub = "CUI" if subsystem == 3 else ("GUI" if subsystem == 2 else str(subsystem))
        return {"arch": arch, "subsystem": sub}
    except Exception as exc:
        return {"arch": "unknown", "subsystem": f"error: {exc}"}


def backup_file(path: str | Path) -> str | None:
    """Create a timestamped .bak copy before modifying an existing file."""
    target = Path(path)
    if not target.exists():
        return None
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    bak_path = target.with_name(f"{target.name}.{stamp}.bak")
    if target.is_dir():
        shutil.copytree(target, bak_path, dirs_exist_ok=True)
    else:
        shutil.copy2(target, bak_path)
    return str(bak_path)
