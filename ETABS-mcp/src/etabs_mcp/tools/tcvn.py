"""
TCVN structural engineering tools — TCVN 2737:2023, TCVN 5574:2018, TCVN 9386:2012.

Tools:
  - etabs_define_tcvn_combinations
  - etabs_check_tcvn_modal_mass
  - etabs_check_tcvn_drift
  - etabs_apply_tcvn_stiffness_modifiers
"""

from __future__ import annotations

from typing import Optional

from mcp.server.fastmcp import FastMCP

from etabs_mcp.etabs_connection import get_connection
from etabs_mcp.helpers import check_ret, com_retry, error_response, success_response, to_python_list
from etabs_mcp.tools.stiffness_modifiers import (
    _apply_area_mods,
    _apply_frame_mods,
    _resolve_area_names,
    _resolve_frame_names,
)

# TCVN 9386:2012 Cl. 4.4.3.2 and TCVN 5574:2018 / TCVN 2737:2023 drift ratio limits
TCVN_DRIFT_LIMITS: dict[str, tuple[float, str]] = {
    "seismic_brittle": (0.0050, "TCVN 9386:2012 Cl. 4.4.3.2(a) — non-structural brittle infill (d_r*nu <= 0.005*h)"),
    "seismic_ductile": (0.0075, "TCVN 9386:2012 Cl. 4.4.3.2(b) — ductile non-structural elements (d_r*nu <= 0.0075*h)"),
    "seismic_isolated": (0.0100, "TCVN 9386:2012 Cl. 4.4.3.2(c) — non-interfering infills (d_r*nu <= 0.010*h)"),
    "wind_h500": (0.0020, "TCVN 5574:2018 / TCVN 2737:2023 — wind serviceability drift limit (h/500 = 0.002)"),
}

# Typical Vietnamese RC cracked-section stiffness multipliers for seismic / ULS-SLS modeling
TCVN_FRAME_MODIFIERS: dict[str, list[float]] = {
    "tcvn_beam": [1.0, 0.50, 0.50, 0.20, 1.0, 1.0, 1.0, 1.0],
    "tcvn_beam_seismic": [1.0, 0.35, 0.35, 0.15, 1.0, 1.0, 1.0, 1.0],
    "tcvn_column": [1.0, 0.70, 0.70, 0.70, 1.0, 1.0, 1.0, 1.0],
}

TCVN_AREA_MODIFIERS: dict[str, list[float]] = {
    "tcvn_wall": [0.70, 0.70, 0.70, 0.70, 0.70, 0.70, 1.0, 1.0],
    "tcvn_wall_cracked": [0.50, 0.50, 0.50, 0.50, 0.50, 0.50, 1.0, 1.0],
    "tcvn_slab": [1.0, 1.0, 1.0, 0.35, 0.35, 0.35, 1.0, 1.0],
    "tcvn_slab_cracked": [1.0, 1.0, 1.0, 0.25, 0.25, 0.25, 1.0, 1.0],
}


def _add_combo(sm, name: str, combo_type: int, items: list[tuple[str, float]]) -> None:
    ret = com_retry(sm.RespCombo.Add, name, combo_type)
    if isinstance(ret, tuple):
        check_ret(ret[0], f"RespCombo.Add({name})")
    else:
        check_ret(int(ret), f"RespCombo.Add({name})")
    for case_name, sf in items:
        com_retry(sm.RespCombo.SetCaseList, name, 0, case_name, float(sf))


def register(mcp: FastMCP) -> None:
    """Register TCVN structural code tools on the MCP server."""

    @mcp.tool(
        annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    )
    def etabs_define_tcvn_combinations(
        dead_cases: list[str],
        live_cases: list[str] | None = None,
        wind_x_cases: list[str] | None = None,
        wind_y_cases: list[str] | None = None,
        seismic_x_case: str = "",
        seismic_y_case: str = "",
        gamma_g: float = 1.1,
        gamma_q: float = 1.3,
        gamma_w: float = 2.1,
        psi_2: float = 0.3,
        include_sls: bool = True,
        prefix: str = "TCVN",
    ) -> str:
        """Create standard TCVN 2737:2023 ULS, SLS, and seismic combinations in ETABS.

        Args:
            dead_cases: Permanent load cases (e.g. ["DEAD", "SDL"]).
            live_cases: Imposed live load cases (e.g. ["LIVE"]).
            wind_x_cases: Wind cases along X (e.g. ["WX+", "WX-"]).
            wind_y_cases: Wind cases along Y (e.g. ["WY+", "WY-"]).
            seismic_x_case: Seismic case along X for TCVN 9386 accidental combos.
            seismic_y_case: Seismic case along Y for TCVN 9386 accidental combos.
            gamma_g: Partial factor for permanent loads (default 1.1 per TCVN 2737:2023).
            gamma_q: Partial factor for live loads (default 1.3 per TCVN 2737:2023).
            gamma_w: Partial factor for wind loads (default 2.1 per TCVN 2737:2023).
            psi_2: Quasi-permanent live factor for seismic mass/combo (default 0.3).
            include_sls: Also create SLS (characteristic, factor 1.0) combinations.
            prefix: Naming prefix for created combinations.
        """
        try:
            conn = get_connection()
            conn.ensure_connected()
            sm = conn.sap_model

            live = live_cases or []
            wx = wind_x_cases or []
            wy = wind_y_cases or []
            created: list[dict] = []

            def add_named(cname: str, ctype: int, items: list[tuple[str, float]]) -> None:
                _add_combo(sm, cname, ctype, items)
                created.append({"name": cname, "terms": len(items)})

            # 1. Fundamental ULS: DL + LL (single variable)
            uls_names: list[str] = []
            base_dead = [(d, gamma_g) for d in dead_cases]
            if live:
                items = base_dead + [(q, gamma_q) for q in live]
                cname = f"{prefix}_ULS_DL_LL"
                add_named(cname, 0, items)
                uls_names.append(cname)
            else:
                cname = f"{prefix}_ULS_DL"
                add_named(cname, 0, base_dead)
                uls_names.append(cname)

            # 2. Fundamental ULS with Wind (1.0 main variable + 0.9 secondary variable per TCVN 2737:2023)
            for idx, wcase in enumerate(wx + wy, start=1):
                # Wind only + dead
                cname_w = f"{prefix}_ULS_DL_{wcase}"
                add_named(cname_w, 0, base_dead + [(wcase, gamma_w)])
                uls_names.append(cname_w)
                if live:
                    # Live primary (1.0) + Wind secondary (0.9)
                    cname_lw = f"{prefix}_ULS_DL_LL_0.9{wcase}"
                    add_named(cname_lw, 0, base_dead + [(q, gamma_q) for q in live] + [(wcase, round(0.9 * gamma_w, 4))])
                    uls_names.append(cname_lw)
                    # Wind primary (1.0) + Live secondary (0.9)
                    cname_wl = f"{prefix}_ULS_DL_0.9LL_{wcase}"
                    add_named(cname_wl, 0, base_dead + [(q, round(0.9 * gamma_q, 4)) for q in live] + [(wcase, gamma_w)])
                    uls_names.append(cname_wl)

            # 3. Seismic combinations (TCVN 9386:2012: G + psi_2*Q +/- E_x +/- 0.3*E_y)
            if seismic_x_case or seismic_y_case:
                seis_base = [(d, 1.0) for d in dead_cases] + [(q, psi_2) for q in live]
                pairs: list[tuple[str, list[tuple[str, float]]]] = []
                if seismic_x_case and seismic_y_case:
                    for sx, sx_tag in [(1.0, "+EX"), (-1.0, "-EX")]:
                        for sy, sy_tag in [(0.3, "+0.3EY"), (-0.3, "-0.3EY")]:
                            pairs.append((f"{prefix}_EQ_{sx_tag}{sy_tag}", seis_base + [(seismic_x_case, sx), (seismic_y_case, sy)]))
                    for sy, sy_tag in [(1.0, "+EY"), (-1.0, "-EY")]:
                        for sx, sx_tag in [(0.3, "+0.3EX"), (-0.3, "-0.3EX")]:
                            pairs.append((f"{prefix}_EQ_{sy_tag}{sx_tag}", seis_base + [(seismic_y_case, sy), (seismic_x_case, sx)]))
                elif seismic_x_case:
                    pairs.append((f"{prefix}_EQ_+EX", seis_base + [(seismic_x_case, 1.0)]))
                    pairs.append((f"{prefix}_EQ_-EX", seis_base + [(seismic_x_case, -1.0)]))
                elif seismic_y_case:
                    pairs.append((f"{prefix}_EQ_+EY", seis_base + [(seismic_y_case, 1.0)]))
                    pairs.append((f"{prefix}_EQ_-EY", seis_base + [(seismic_y_case, -1.0)]))

                for cname, items in pairs:
                    add_named(cname, 0, items)
                    uls_names.append(cname)

            # Envelope ULS
            if len(uls_names) > 1:
                _add_combo(sm, f"{prefix}_ULS_ENV", 1, [(n, 1.0) for n in uls_names])
                created.append({"name": f"{prefix}_ULS_ENV", "terms": len(uls_names), "type": "Envelope"})

            # 4. SLS combinations (characteristic factors = 1.0)
            if include_sls:
                sls_dead = [(d, 1.0) for d in dead_cases]
                add_named(f"{prefix}_SLS_DL_LL", 0, sls_dead + [(q, 1.0) for q in live])
                for wcase in wx + wy:
                    add_named(f"{prefix}_SLS_DL_{wcase}", 0, sls_dead + [(wcase, 1.0)])
                    if live:
                        add_named(f"{prefix}_SLS_DL_0.9LL_{wcase}", 0, sls_dead + [(q, 0.9) for q in live] + [(wcase, 1.0)])

            return success_response(
                {"created_count": len(created), "combinations": created},
                message=f"Defined {len(created)} TCVN 2737:2023 / TCVN 9386 combinations.",
            )
        except Exception as exc:
            return error_response(str(exc))

    @mcp.tool(
        annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    )
    def etabs_check_tcvn_modal_mass(modal_case: str = "MODAL") -> str:
        """Check modal mass participation (>= 90% UX & UY) per TCVN 9386:2012 Cl. 4.3.3.3.1."""
        try:
            conn = get_connection()
            conn.ensure_connected()
            sm = conn.sap_model

            com_retry(sm.Results.Setup.DeselectAllCasesAndCombosForOutput)
            com_retry(sm.Results.Setup.SetCaseSelectedForOutput, modal_case)
            ret = com_retry(
                sm.Results.ModalParticipatingMassRatios,
                0, [], [], [], [], [], [], [], [], [], [], [], [], [], [],
            )
            if not isinstance(ret, tuple) or ret[0] != 0:
                return error_response(f"Failed to retrieve modal mass ratios for '{modal_case}'.")

            n = int(ret[1] or 0)
            periods = to_python_list(ret[5])
            ux = to_python_list(ret[6])
            uy = to_python_list(ret[7])
            sum_ux = to_python_list(ret[9])
            sum_uy = to_python_list(ret[10])
            rz = to_python_list(ret[14])

            modes = []
            for i in range(n):
                t_sec = float(periods[i]) if i < len(periods) else 0.0
                mx = float(ux[i]) if i < len(ux) else 0.0
                my = float(uy[i]) if i < len(uy) else 0.0
                mrz = float(rz[i]) if i < len(rz) else 0.0
                dominant = "Torsion (RZ)" if mrz > max(mx, my) else ("X (UX)" if mx >= my else "Y (UY)")
                modes.append({
                    "mode": i + 1,
                    "period_s": round(t_sec, 4),
                    "UX": round(mx, 4),
                    "UY": round(my, 4),
                    "RZ": round(mrz, 4),
                    "cum_UX": round(float(sum_ux[i]), 4) if i < len(sum_ux) else 0.0,
                    "cum_UY": round(float(sum_uy[i]), 4) if i < len(sum_uy) else 0.0,
                    "dominant": dominant,
                })

            final_ux = modes[-1]["cum_UX"] if modes else 0.0
            final_uy = modes[-1]["cum_UY"] if modes else 0.0
            passed = final_ux >= 0.90 and final_uy >= 0.90
            torsional_fundamental = bool(modes and modes[0]["dominant"].startswith("Torsion"))

            return success_response(
                {
                    "modal_case": modal_case,
                    "mode_count": len(modes),
                    "cum_UX": final_ux,
                    "cum_UY": final_uy,
                    "pass_90pct": passed,
                    "mode_1_torsional": torsional_fundamental,
                    "modes": modes,
                    "clause": "TCVN 9386:2012 Cl. 4.3.3.3.1 (>= 90% modal mass in each principal direction)",
                },
                message=f"TCVN modal check: UX={final_ux*100:.1f}%, UY={final_uy*100:.1f}% ({'PASS' if passed else 'FAIL'}).",
            )
        except Exception as exc:
            return error_response(str(exc))

    @mcp.tool(
        annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    )
    def etabs_check_tcvn_drift(
        case_x: str,
        case_y: str,
        limit_type: str = "seismic_brittle",
        nu_factor: float = 0.5,
        custom_limit: Optional[float] = None,
    ) -> str:
        """Check inter-storey drift against TCVN 9386:2012 or TCVN 5574:2018 / 2737:2023 limits.

        Args:
            case_x: Load case or combo name for X direction (e.g. "EQX" or "WX").
            case_y: Load case or combo name for Y direction (e.g. "EQY" or "WY").
            limit_type: One of 'seismic_brittle' (0.005), 'seismic_ductile' (0.0075),
                        'seismic_isolated' (0.010), or 'wind_h500' (0.002).
            nu_factor: Reduction factor nu per TCVN 9386:2012 Cl. 4.4.3.2 (default 0.5;
                       automatically treated as 1.0 for 'wind_h500').
            custom_limit: Optional override drift ratio limit.
        """
        try:
            conn = get_connection()
            conn.ensure_connected()
            sm = conn.sap_model

            if custom_limit is not None:
                limit_val = float(custom_limit)
                clause = "Custom drift limit"
            elif limit_type in TCVN_DRIFT_LIMITS:
                limit_val, clause = TCVN_DRIFT_LIMITS[limit_type]
            else:
                return error_response(
                    f"Unknown limit_type '{limit_type}'.",
                    suggestion=f"Use one of: {list(TCVN_DRIFT_LIMITS.keys())}",
                )

            effective_nu = 1.0 if limit_type == "wind_h500" else float(nu_factor)
            records: list[dict] = []

            for direction, cname in (("X", case_x), ("Y", case_y)):
                if not cname:
                    continue
                com_retry(sm.Results.Setup.DeselectAllCasesAndCombosForOutput)
                com_retry(sm.Results.Setup.SetCaseSelectedForOutput, cname)
                com_retry(sm.Results.Setup.SetComboSelectedForOutput, cname)
                ret = com_retry(sm.Results.StoryDrifts, 0, [], [], [], [], [], [], [], [], [], [])
                if not isinstance(ret, tuple) or ret[0] != 0:
                    continue

                n = int(ret[1] or 0)
                stories = to_python_list(ret[2])
                dirs = to_python_list(ret[6])
                drifts = to_python_list(ret[7])

                for i in range(n):
                    d_str = str(dirs[i]) if i < len(dirs) else ""
                    if direction not in d_str.upper():
                        continue
                    raw_drift = abs(float(drifts[i])) if i < len(drifts) else 0.0
                    checked_drift = raw_drift * effective_nu
                    ok_flag = checked_drift <= limit_val
                    records.append({
                        "story": stories[i] if i < len(stories) else "",
                        "direction": direction,
                        "case": cname,
                        "raw_drift_ratio": round(raw_drift, 6),
                        "nu_factor": effective_nu,
                        "checked_drift_ratio": round(checked_drift, 6),
                        "limit_ratio": limit_val,
                        "ratio_to_limit": round(checked_drift / limit_val, 3) if limit_val > 0 else 0.0,
                        "status": "PASS" if ok_flag else "FAIL",
                    })

            failures = [r for r in records if r["status"] == "FAIL"]
            max_checked = max((r["checked_drift_ratio"] for r in records), default=0.0)
            return success_response(
                {
                    "clause": clause,
                    "limit_ratio": limit_val,
                    "nu_factor": effective_nu,
                    "total_checks": len(records),
                    "failures": len(failures),
                    "max_checked_drift": max_checked,
                    "overall": "PASS" if not failures else "FAIL",
                    "records": records,
                },
                message=f"TCVN drift check: {len(records) - len(failures)}/{len(records)} passed (max={max_checked:.5f}, limit={limit_val:.5f}).",
            )
        except Exception as exc:
            return error_response(str(exc))

    @mcp.tool(
        annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    )
    def etabs_apply_tcvn_stiffness_modifiers(
        beam_names: Optional[list[str]] = None,
        beam_group: str = "",
        column_names: Optional[list[str]] = None,
        column_group: str = "",
        wall_names: Optional[list[str]] = None,
        wall_group: str = "",
        slab_names: Optional[list[str]] = None,
        slab_group: str = "",
        seismic: bool = True,
    ) -> str:
        """Apply TCVN 5574:2018 / TCVN 9386:2012 cracked-section stiffness modifiers."""
        try:
            conn = get_connection()
            conn.ensure_connected()
            sm = conn.sap_model

            beam_key = "tcvn_beam_seismic" if seismic else "tcvn_beam"
            wall_key = "tcvn_wall_cracked" if seismic else "tcvn_wall"
            slab_key = "tcvn_slab_cracked" if seismic else "tcvn_slab"

            applied: dict[str, int] = {}
            with conn.locked():
                if beam_names or beam_group:
                    names = _resolve_frame_names(sm, beam_names, beam_group)
                    applied["beams"] = _apply_frame_mods(sm, names, TCVN_FRAME_MODIFIERS[beam_key])
                if column_names or column_group:
                    names = _resolve_frame_names(sm, column_names, column_group)
                    applied["columns"] = _apply_frame_mods(sm, names, TCVN_FRAME_MODIFIERS["tcvn_column"])
                if wall_names or wall_group:
                    names = _resolve_area_names(sm, wall_names, wall_group)
                    applied["walls"] = _apply_area_mods(sm, names, TCVN_AREA_MODIFIERS[wall_key])
                if slab_names or slab_group:
                    names = _resolve_area_names(sm, slab_names, slab_group)
                    applied["slabs"] = _apply_area_mods(sm, names, TCVN_AREA_MODIFIERS[slab_key])

            return success_response(
                {"applied_counts": applied, "seismic_mode": seismic},
                message=f"Applied TCVN stiffness modifiers: {applied}",
            )
        except Exception as exc:
            return error_response(str(exc))
