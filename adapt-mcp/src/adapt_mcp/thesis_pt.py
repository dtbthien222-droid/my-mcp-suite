"""PT/RC engineering calculators and thesis extractors (Mục 5-12 of SÀN DƯL - ADAPT.docx)."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any


from .config import backup_file
from .generators import get_pt_criteria_preset
from .parsers import list_project_load_cases, parse_ado, parse_ado_full, parse_eqm

_STEEL_FYK = {
    "CB240-T": 240.0,
    "CB300-V": 300.0,
    "CB400-V": 400.0,
    "CB500-V": 500.0,
    "B500B": 500.0,
}

_BAR_AREAS_MM2 = {8: 50.27, 10: 78.54, 12: 113.10, 14: 153.94, 16: 201.06, 18: 254.47, 20: 314.16}


def calc_tendon_losses_and_balance(
    span_m: float = 6.6,
    slab_thickness_mm: float = 200.0,
    tributary_width_m: float = 6.2,
    strands_per_tendon: int = 4,
    strand_area_mm2: float = 98.7,
    fpk_mpa: float = 1860.0,
    ep_mpa: float = 195000.0,
    jacking_ratio: float = 0.75,
    mu: float = 0.19,
    k_wobble_per_m: float = 0.0033,
    anchor_set_mm: float = 6.0,
    tendon_length_m: float | None = None,
    drape_mm: float = 130.0,
    long_term_loss_pct: float = 10.0,
    elastic_shortening_pct: float = 1.5,
    dead_load_kpa: float = 7.0,
    two_end_jacking: bool = False,
    num_tendons_in_strip: int = 1,
) -> dict[str, Any]:
    """Calculate PT tendon friction, anchorage set, long-term losses, elongation, precompression & balanced load (Mục 5-8)."""
    l_span = float(span_m)
    l_tend = float(tendon_length_m) if tendon_length_m else l_span
    ap_total = strands_per_tendon * strand_area_mm2
    sigma_p0 = jacking_ratio * fpk_mpa
    p0_kn = sigma_p0 * ap_total / 1000.0

    # Equivalent parabolic drape angular change per span: theta_span = 8 * drape / L
    e_m = drape_mm / 1000.0
    n_spans = max(1.0, l_tend / l_span)
    theta_per_m = (8.0 * e_m / l_span) / l_span

    # Sample 21 points along effective jacking half-length (if two_end_jacking) or full length
    l_eff_friction = l_tend / 2.0 if two_end_jacking else l_tend
    n_pts = 21
    dx = l_eff_friction / (n_pts - 1)
    xs = [i * dx for i in range(n_pts)]
    sigmas_fric = [sigma_p0 * math.exp(-mu * (theta_per_m * x + k_wobble_per_m * x)) for x in xs]

    # Anchorage draw-in influence length x_set where integral of (sigma_fric(0) - sigma_fric(x)) ~ delta_set * Ep / 2
    # Approximate linear friction slope m_slope (MPa/m)
    m_slope = max(0.01, (sigma_p0 - sigmas_fric[-1]) / max(l_eff_friction, 0.1))
    x_set = math.sqrt((anchor_set_mm * ep_mpa) / (1000.0 * m_slope))
    x_set = min(x_set, l_eff_friction)
    delta_sigma_set_anchor = 2.0 * m_slope * x_set

    sigmas_after_set = []
    for x, sf in zip(xs, sigmas_fric):
        if x < x_set:
            s_drop = delta_sigma_set_anchor * (1.0 - x / max(x_set, 1e-6))
            sigmas_after_set.append(max(0.0, sf - s_drop))
        else:
            sigmas_after_set.append(sf)

    avg_sigma_imm = sum(sigmas_after_set) / len(sigmas_after_set)
    imm_loss_pct = (1.0 - avg_sigma_imm / sigma_p0) * 100.0
    total_loss_pct = imm_loss_pct + elastic_shortening_pct + long_term_loss_pct
    sigma_eff = sigma_p0 * max(0.0, 1.0 - total_loss_pct / 100.0)
    p_eff_kn = sigma_eff * ap_total / 1000.0

    # Elongation (at jacking, before anchor set) in mm
    avg_sigma_jack = sum(sigmas_fric) / len(sigmas_fric)
    elongation_mm = (avg_sigma_jack / ep_mpa) * (l_tend * 1000.0)

    # Precompression on tributary strip & balanced load (scaled by num_tendons_in_strip)
    p_eff_total_kn = p_eff_kn * max(1, int(num_tendons_in_strip))
    area_conc_mm2 = (tributary_width_m * 1000.0) * slab_thickness_mm
    precompression_mpa = (p_eff_total_kn * 1000.0) / area_conc_mm2
    w_bal_kn_per_m = (8.0 * p_eff_total_kn * e_m) / (l_span ** 2)
    w_bal_kpa = w_bal_kn_per_m / tributary_width_m
    dl_balance_pct = (w_bal_kpa / dead_load_kpa) * 100.0 if dead_load_kpa > 0 else 0.0

    return {
        "inputs": {
            "span_m": l_span,
            "tendon_length_m": l_tend,
            "slab_thickness_mm": slab_thickness_mm,
            "tributary_width_m": tributary_width_m,
            "strands_per_tendon": strands_per_tendon,
            "num_tendons_in_strip": max(1, int(num_tendons_in_strip)),
            "ap_total_mm2": round(ap_total, 2),
            "fpk_mpa": fpk_mpa,
            "sigma_p0_mpa": round(sigma_p0, 2),
            "p0_kn": round(p0_kn, 2),
            "n_spans_approx": round(n_spans, 2),
        },
        "losses": {
            "friction_loss_end_mpa": round(sigma_p0 - sigmas_fric[-1], 2),
            "anchor_set_influence_m": round(x_set, 3),
            "anchor_set_max_drop_mpa": round(delta_sigma_set_anchor, 2),
            "immediate_loss_avg_pct": round(imm_loss_pct, 2),
            "elastic_shortening_pct": elastic_shortening_pct,
            "long_term_loss_pct": long_term_loss_pct,
            "total_loss_pct": round(total_loss_pct, 2),
        },
        "effective_state": {
            "sigma_eff_mpa": round(sigma_eff, 2),
            "p_eff_kn": round(p_eff_kn, 2),
            "p_eff_total_strip_kn": round(p_eff_total_kn, 2),
            "elongation_mm": round(elongation_mm, 2),
            "precompression_mpa": round(precompression_mpa, 3),
            "precompression_ok_09_35": 0.9 <= precompression_mpa <= 3.5,
            "w_bal_kpa": round(w_bal_kpa, 3),
            "dead_load_balanced_pct": round(dl_balance_pct, 1),
            "balance_ok_60_80": 60.0 <= dl_balance_pct <= 80.0,
        },
    }


def _match_ado(ados: list[dict[str, Any]], keywords: tuple[str, ...]) -> dict[str, Any] | None:
    for item in ados:
        low = item["name"].lower()
        if any(k in low for k in keywords):
            return item
    return None


def extract_3stage_and_hyperstatic(
    project_path: str,
    concrete_grade: str = "B35",
    code: str = "EC2",
    units: str = "SI",
) -> dict[str, Any]:
    """Extract 3-stage (Transfer/Service/ULS) forces, stresses & Hyperstatic moments from project .ADO files (Mục 9)."""
    lc_info = list_project_load_cases(project_path)
    if "error" in lc_info:
        return lc_info

    all_ados = lc_info["load_cases"] + lc_info["combinations"]
    criteria = get_pt_criteria_preset(code=code, concrete_grade=concrete_grade)
    limits = criteria["stress_limits"]

    stage_map = {
        "transfer_construction": _match_ado(all_ados, ("construction", "transfer", "initial")),
        "prestressing": _match_ado(all_ados, ("prestress", "pt")),
        "hyperstatic": _match_ado(all_ados, ("hyperstatic", "hyp")),
        "dead_load": _match_ado(all_ados, ("dead",)),
        "live_load": _match_ado(all_ados, ("live",)),
        "service_combination": _match_ado(all_ados, ("service",)),
        "strength_uls": _match_ado(all_ados, ("strength", "uls")),
    }

    stages: dict[str, Any] = {}
    for key, item in stage_map.items():
        if not item:
            stages[key] = None
            continue
        parsed = parse_ado_full(item["path"], units=units, max_rows=20)
        ss = parsed.get("service_stresses", {})
        sf = parsed.get("shell_forces", {})
        dp = parsed.get("displacements", {})

        stress_status = "N/A"
        if ss.get("node_count", 0) > 0:
            max_tens = max(ss["top_max_tension_mpa"]["val"], ss["bot_max_tension_mpa"]["val"])
            max_comp = abs(min(ss["top_max_compression_mpa"]["val"], ss["bot_max_compression_mpa"]["val"]))
            if "transfer" in key:
                t_lim = limits.get("transfer_tension_limit_mpa", 2.5)
                c_lim = limits.get("transfer_compression_limit_mpa", 14.0)
            else:
                t_lim = limits.get("service_tension_limit_fctm_mpa", limits.get("service_tension_uncracked_mpa", 2.8))
                c_lim = limits.get("service_characteristic_compression_mpa", limits.get("service_total_compression_mpa", 15.0))
            stress_status = "PASS" if (max_tens <= t_lim and max_comp <= c_lim) else "CHECK_LIMIT"

        stages[key] = {
            "file": item["file"],
            "displacements": dp,
            "shell_forces": sf,
            "service_stresses": ss,
            "tendon_forces_summary": {
                k: v for k, v in parsed.get("tendon_forces", {}).items() if k != "per_tendon_sample"
            },
            "stress_check": stress_status,
        }

    return {
        "project_root": lc_info["project_root"],
        "code": code,
        "concrete_grade": concrete_grade,
        "stress_limits": limits,
        "stages": stages,
    }


def design_flexural_rebar_ec2(
    project_path: str | None = None,
    moments_knm_per_m: list[dict[str, Any]] | None = None,
    slab_thickness_mm: float = 200.0,
    cover_mm: float = 25.0,
    concrete_grade: str = "B35",
    steel_grade: str = "CB400-V",
    strip_width_m: float = 1.0,
) -> dict[str, Any]:
    """Design ULS flexural reinforcement per Eurocode 2 §6.1 & §9.2.1.1 (Mục 10)."""
    preset = get_pt_criteria_preset("EC2", concrete_grade)
    fck = preset["material_mpa"]["fck"]
    fctm = preset["material_mpa"]["fctm"]
    fcd = fck / 1.5
    fyk = _STEEL_FYK.get(steel_grade.upper(), 400.0)
    fyd = fyk / 1.15

    b_mm = strip_width_m * 1000.0
    d_mm = max(50.0, slab_thickness_mm - cover_mm - 6.0)
    as_min_mm2 = max(0.26 * (fctm / fyk) * b_mm * d_mm, 0.0013 * b_mm * d_mm)

    cases: list[dict[str, Any]] = list(moments_knm_per_m or [])
    source = "user_input"
    if not cases and project_path:
        lc_info = list_project_load_cases(project_path)
        all_ados = lc_info.get("load_cases", []) + lc_info.get("combinations", [])
        uls = _match_ado(all_ados, ("strength", "uls")) or _match_ado(all_ados, ("service",))
        if uls:
            source = uls["file"]
            sf = parse_ado_full(uls["path"], units="SI").get("shell_forces", {})
            for label, val_dict in [
                ("X_Positive_Max_Mxx", sf.get("max_mxx")),
                ("X_Negative_Min_Mxx", sf.get("min_mxx")),
                ("Y_Positive_Max_Myy", sf.get("max_myy")),
                ("Y_Negative_Min_Myy", sf.get("min_myy")),
            ]:
                if val_dict:
                    cases.append({"location": label, "m_ed_knm": abs(float(val_dict["val"]))})
        else:
            # Combine individual load-case ADOs: 1.35*(SW + DL) + 1.50*LL
            sw = _match_ado(all_ados, ("selfweight",))
            dl = _match_ado(all_ados, ("dead",))
            ll = _match_ado(all_ados, ("live",))
            comps = [(sw, 1.35), (dl, 1.35), (ll, 1.50)]
            if any(c[0] for c in comps):
                source = "EC2_ULS_Combined(1.35SW+1.35DL+1.50LL)"
                agg = {"max_mxx": 0.0, "min_mxx": 0.0, "max_myy": 0.0, "min_myy": 0.0}
                for item, fac in comps:
                    if not item:
                        continue
                    sf = parse_ado_full(item["path"], units="SI").get("shell_forces", {})
                    for k in agg:
                        if sf.get(k):
                            agg[k] += fac * abs(float(sf[k]["val"]))
                for label, k in [
                    ("X_Positive_Max_Mxx", "max_mxx"),
                    ("X_Negative_Min_Mxx", "min_mxx"),
                    ("Y_Positive_Max_Myy", "max_myy"),
                    ("Y_Negative_Min_Myy", "min_myy"),
                ]:
                    cases.append({"location": label, "m_ed_knm": round(agg[k], 3)})

    designed: list[dict[str, Any]] = []
    for c in cases:
        m_ed = abs(float(c.get("m_ed_knm", 0.0)))
        loc = c.get("location", "Section")
        # Convert kN*m to N*mm
        m_nmm = m_ed * 1e6
        k_val = m_nmm / (b_mm * (d_mm ** 2) * fck)
        k_lim = 0.167
        if k_val <= k_lim:
            z = d_mm * (0.5 + math.sqrt(max(0.0, 0.25 - k_val / 1.134)))
            z = min(z, 0.95 * d_mm)
            as_calc = m_nmm / (fyd * z)
            compression_rebar_needed = False
        else:
            z = 0.82 * d_mm
            as_calc = m_nmm / (fyd * z)
            compression_rebar_needed = True

        as_prov_req = max(as_calc, as_min_mm2)
        # Pick practical bar spacing per 1m width (dia 10 or 12, spacings 200, 150, 125, 100)
        suggestion = "phi12a100"
        as_prov = 0.0
        for dia in (10, 12, 14):
            found = False
            for sp in (200, 150, 125, 100):
                area = _BAR_AREAS_MM2[dia] * (1000.0 / sp) * strip_width_m
                if area >= as_prov_req:
                    suggestion = f"phi{dia}a{sp}"
                    as_prov = round(area, 1)
                    found = True
                    break
            if found:
                break
        if as_prov == 0.0:
            as_prov = round(_BAR_AREAS_MM2[16] * (1000.0 / 100) * strip_width_m, 1)
            suggestion = "phi16a100"

        designed.append({
            "location": loc,
            "m_ed_knm": round(m_ed, 3),
            "K": round(k_val, 4),
            "compression_rebar_needed": compression_rebar_needed,
            "as_calc_mm2": round(as_calc, 1),
            "as_min_mm2": round(as_min_mm2, 1),
            "as_req_mm2": round(as_prov_req, 1),
            "suggested_rebar": suggestion,
            "as_prov_mm2": as_prov,
        })

    return {
        "standard": "Eurocode 2 (EN 1992-1-1) §6.1 & §9.2.1.1",
        "source": source,
        "concrete_grade": concrete_grade,
        "steel_grade": steel_grade,
        "fck_mpa": fck,
        "fcd_mpa": round(fcd, 2),
        "fyd_mpa": round(fyd, 2),
        "d_mm": d_mm,
        "as_min_mm2_per_m": round(as_min_mm2, 1),
        "results": designed,
    }


def _punch_single(
    v_ed_kn: float,
    col_bx_mm: float,
    col_by_mm: float,
    slab_thickness_mm: float,
    cover_mm: float,
    fck: float,
    col_position: str,
    rho_l: float,
    sigma_cp_mpa: float,
) -> dict[str, Any]:
    d_mm = max(50.0, slab_thickness_mm - cover_mm - 12.0)
    pos = col_position.lower()
    if "corner" in pos:
        u1_mm = col_bx_mm + col_by_mm + math.pi * d_mm
        beta = 1.50
    elif "edge" in pos:
        u1_mm = col_bx_mm + 2.0 * col_by_mm + 2.0 * math.pi * d_mm
        beta = 1.40
    else:
        u1_mm = 2.0 * (col_bx_mm + col_by_mm) + 4.0 * math.pi * d_mm
        beta = 1.15

    u0_mm = 2.0 * (col_bx_mm + col_by_mm)
    v_ed_mpa = (beta * abs(v_ed_kn) * 1000.0) / (u1_mm * d_mm)
    v_ed_u0_mpa = (beta * abs(v_ed_kn) * 1000.0) / (u0_mm * d_mm)

    k = min(2.0, 1.0 + math.sqrt(200.0 / d_mm))
    c_rdc = 0.18 / 1.5
    rho = min(0.02, max(0.001, rho_l))
    v_min = 0.035 * (k ** 1.5) * (fck ** 0.5)
    k1 = 0.10
    v_rdc = max(c_rdc * k * ((100.0 * rho * fck) ** (1.0 / 3.0)) + k1 * sigma_cp_mpa, v_min + k1 * sigma_cp_mpa)

    nu = 0.6 * (1.0 - fck / 250.0)
    fcd = fck / 1.5
    v_rd_max = 0.4 * nu * fcd

    ratio_c = v_ed_mpa / v_rdc if v_rdc > 0 else 999.0
    ratio_max = v_ed_u0_mpa / v_rd_max if v_rd_max > 0 else 999.0
    if ratio_max > 1.0:
        status = "FAIL_CRUSHING"
    elif ratio_c > 1.0:
        status = "NEED_SHEAR_REINF"
    else:
        status = "PASS"

    return {
        "v_ed_kn": round(abs(v_ed_kn), 2),
        "col_position": col_position,
        "beta": beta,
        "d_mm": d_mm,
        "u1_mm": round(u1_mm, 1),
        "v_ed_mpa": round(v_ed_mpa, 3),
        "v_rdc_mpa": round(v_rdc, 3),
        "v_rd_max_mpa": round(v_rd_max, 3),
        "utilization_ratio": round(ratio_c, 3),
        "status": status,
    }


def check_punching_shear_ec2(
    v_ed_kn: float = 0.0,
    col_bx_mm: float = 500.0,
    col_by_mm: float = 500.0,
    slab_thickness_mm: float = 200.0,
    cover_mm: float = 25.0,
    concrete_grade: str = "B35",
    col_position: str = "interior",
    rho_l: float = 0.005,
    sigma_cp_mpa: float = 1.5,
    ado_path: str | None = None,
) -> dict[str, Any]:
    """Check punching shear per Eurocode 2 §6.4, either single column or all columns from R_*.ADO (Mục 11)."""
    fck = get_pt_criteria_preset("EC2", concrete_grade)["material_mpa"]["fck"]

    if ado_path:
        ado = parse_ado(ado_path, units="SI", max_rows=500)
        if "error" in ado:
            return ado
        # Take max |Fz| per col_id
        by_col: dict[int, float] = {}
        for row in ado.get("col_top_bot_forces", []):
            cid = row["col_id"]
            fz = abs(float(row["Fz"]))
            if fz > by_col.get(cid, 0.0):
                by_col[cid] = fz
        checks = []
        for cid, fz in sorted(by_col.items()):
            res = _punch_single(fz, col_bx_mm, col_by_mm, slab_thickness_mm, cover_mm, fck, col_position, rho_l, sigma_cp_mpa)
            res["col_id"] = cid
            checks.append(res)
        max_ratio = max((c["utilization_ratio"] for c in checks), default=0.0)
        return {
            "standard": "Eurocode 2 (EN 1992-1-1) §6.4",
            "source": ado_path,
            "concrete_grade": concrete_grade,
            "column_count": len(checks),
            "max_utilization_ratio": max_ratio,
            "all_pass": all(c["status"] == "PASS" for c in checks) if checks else False,
            "columns": checks,
        }

    single = _punch_single(v_ed_kn, col_bx_mm, col_by_mm, slab_thickness_mm, cover_mm, fck, col_position, rho_l, sigma_cp_mpa)
    single["standard"] = "Eurocode 2 (EN 1992-1-1) §6.4"
    single["concrete_grade"] = concrete_grade
    return single


def extract_deflection_summary(
    project_path: str,
    span_mm: float = 6600.0,
    creep_factor: float = 2.0,
    cracking_factor: float = 1.0,
) -> dict[str, Any]:
    """Extract instantaneous & long-term deflections (a1, a2, a3, a5) and check L/250, L/360, L/480 (Mục 12)."""
    lc_info = list_project_load_cases(project_path)
    if "error" in lc_info:
        return lc_info

    all_ados = lc_info["load_cases"] + lc_info["combinations"]

    def _max_down_mm(item: dict[str, Any] | None, upward: bool = False) -> tuple[float | None, str | None]:
        if not item:
            return None, None
        dp = parse_ado_full(item["path"], units="SI").get("displacements", {})
        mz = dp.get("max_z_mm") if upward else dp.get("min_z_mm")
        return (round(abs(mz["val"]), 3), item["file"]) if mz else (None, item["file"])

    a1_dl, f_dl = _max_down_mm(_match_ado(all_ados, ("dead", "selfweight")))
    a2_pt, f_pt = _max_down_mm(_match_ado(all_ados, ("prestress", "pt")), upward=True)
    a3_ll, f_ll = _max_down_mm(_match_ado(all_ados, ("live",)))
    a_srv, f_srv = _max_down_mm(_match_ado(all_ados, ("service",)))

    # Long-term estimate if component values exist
    a_inst_quasi = (a_srv if a_srv is not None else ((a1_dl or 0.0) - (a2_pt or 0.0) + 0.3 * (a3_ll or 0.0)))
    a5_long_term = round(a_inst_quasi * (1.0 + creep_factor * 0.6) * cracking_factor, 3)

    lim_250 = round(span_mm / 250.0, 2)
    lim_360 = round(span_mm / 360.0, 2)
    lim_480 = round(span_mm / 480.0, 2)

    return {
        "project_root": lc_info["project_root"],
        "span_mm": span_mm,
        "creep_factor": creep_factor,
        "cracking_factor": cracking_factor,
        "deflections_mm": {
            "a1_dead_or_sw": {"val": a1_dl, "file": f_dl},
            "a2_prestress": {"val": a2_pt, "file": f_pt},
            "a3_live": {"val": a3_ll, "file": f_ll},
            "service_instant": {"val": a_srv, "file": f_srv},
            "a5_long_term_est": a5_long_term,
        },
        "limits_mm": {"L_250": lim_250, "L_360": lim_360, "L_480": lim_480},
        "checks": {
            "service_vs_L360": "PASS" if a_inst_quasi <= lim_360 else "FAIL",
            "long_term_a5_vs_L250": "PASS" if a5_long_term <= lim_250 else "FAIL",
        },
    }


def export_thesis_tables(
    project_path: str,
    output_xlsx: str,
    output_json: str | None = None,
    concrete_grade: str = "B35",
    slab_thickness_mm: float = 200.0,
    span_mm: float = 6600.0,
    col_bx_mm: float = 500.0,
    col_by_mm: float = 500.0,
) -> dict[str, Any]:
    """Compile Mục 9-12 thesis tables into a formatted Excel workbook (Times New Roman 13pt) & optional JSON."""
    m9 = extract_3stage_and_hyperstatic(project_path, concrete_grade=concrete_grade, code="EC2", units="SI")
    if "error" in m9:
        return m9
    m10 = design_flexural_rebar_ec2(project_path=project_path, slab_thickness_mm=slab_thickness_mm, concrete_grade=concrete_grade)
    lc_info = list_project_load_cases(project_path)
    r_ado = lc_info["column_reaction_ados"][0]["path"] if lc_info.get("column_reaction_ados") else None
    m11 = check_punching_shear_ec2(ado_path=r_ado, col_bx_mm=col_bx_mm, col_by_mm=col_by_mm, slab_thickness_mm=slab_thickness_mm, concrete_grade=concrete_grade) if r_ado else {"columns": []}
    m12 = extract_deflection_summary(project_path, span_mm=span_mm)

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

    def _write_sheet(ws: Any, headers: list[str], rows: list[list[Any]]) -> None:
        ws.append(headers)
        for ci in range(1, len(headers) + 1):
            c = ws.cell(row=1, column=ci)
            c.font = font_hdr
            c.fill = fill_hdr
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            c.border = border
        for ri, row in enumerate(rows, start=2):
            ws.append(row)
            for ci in range(1, len(headers) + 1):
                c = ws.cell(row=ri, column=ci)
                c.font = font_body
                c.alignment = Alignment(horizontal="center", vertical="center")
                c.border = border
        for ci in range(1, len(headers) + 1):
            col_let = get_column_letter(ci)
            w = max((len(str(ws.cell(row=r, column=ci).value or "")) for r in range(1, ws.max_row + 1)), default=12)
            ws.column_dimensions[col_let].width = min(max(w + 4, 14), 45)
        ws.row_dimensions[1].height = 28

    # Sheet 1: Muc9
    ws9 = wb.active
    ws9.title = "Muc9_3Stage_Hyperstatic"
    rows9: list[list[Any]] = []
    for st_name, st in m9.get("stages", {}).items():
        if not st:
            continue
        sf = st.get("shell_forces", {})
        ss = st.get("service_stresses", {})
        rows9.append([
            st_name,
            st.get("file", ""),
            sf.get("max_mxx", {}).get("val", "") if sf.get("max_mxx") else "",
            sf.get("min_mxx", {}).get("val", "") if sf.get("min_mxx") else "",
            sf.get("max_myy", {}).get("val", "") if sf.get("max_myy") else "",
            sf.get("min_myy", {}).get("val", "") if sf.get("min_myy") else "",
            ss.get("top_max_tension_mpa", {}).get("val", "") if ss.get("top_max_tension_mpa") else "",
            ss.get("bot_max_tension_mpa", {}).get("val", "") if ss.get("bot_max_tension_mpa") else "",
            st.get("stress_check", ""),
        ])
    _write_sheet(ws9, ["Stage", "ADO File", "Max Mxx (kN*m)", "Min Mxx (kN*m)", "Max Myy (kN*m)", "Min Myy (kN*m)", "Top Max Tens (MPa)", "Bot Max Tens (MPa)", "Check"], rows9)

    # Sheet 2: Muc10
    ws10 = wb.create_sheet("Muc10_ULS_Rebar")
    rows10 = [[r["location"], r["m_ed_knm"], r["K"], r["as_calc_mm2"], r["as_min_mm2"], r["as_req_mm2"], r["suggested_rebar"], r["as_prov_mm2"]] for r in m10.get("results", [])]
    _write_sheet(ws10, ["Location", "M_Ed (kN*m/m)", "K", "As_calc (mm2)", "As_min (mm2)", "As_req (mm2)", "Suggested", "As_prov (mm2)"], rows10)

    # Sheet 3: Muc11
    ws11 = wb.create_sheet("Muc11_Punching_Shear")
    rows11 = [[c.get("col_id", 1), c["v_ed_kn"], c["d_mm"], c["u1_mm"], c["v_ed_mpa"], c["v_rdc_mpa"], c["utilization_ratio"], c["status"]] for c in m11.get("columns", [])]
    _write_sheet(ws11, ["Col ID", "V_Ed (kN)", "d (mm)", "u1 (mm)", "v_Ed (MPa)", "v_Rd,c (MPa)", "Ratio", "Status"], rows11)

    # Sheet 4: Muc12
    ws12 = wb.create_sheet("Muc12_Deflection")
    defs = m12.get("deflections_mm", {})
    lims = m12.get("limits_mm", {})
    rows12 = [
        ["a1 (Dead/SW)", defs.get("a1_dead_or_sw", {}).get("val"), lims["L_250"], "-"],
        ["a2 (Prestress)", defs.get("a2_prestress", {}).get("val"), "-", "-"],
        ["a3 (Live)", defs.get("a3_live", {}).get("val"), lims["L_360"], "-"],
        ["Service Instant", defs.get("service_instant", {}).get("val"), lims["L_360"], m12["checks"]["service_vs_L360"]],
        ["a5 (Long-term Est.)", defs.get("a5_long_term_est"), lims["L_250"], m12["checks"]["long_term_a5_vs_L250"]],
    ]
    _write_sheet(ws12, ["Component", "Deflection (mm)", "Limit (mm)", "Status"], rows12)

    wb.save(out)

    bundle = {"muc9": m9, "muc10": m10, "muc11": m11, "muc12": m12}
    if output_json:
        jp = Path(output_json)
        jp.parent.mkdir(parents=True, exist_ok=True)
        jp.write_text(json.dumps(bundle, indent=2, ensure_ascii=False), encoding="utf-8")

    return {
        "xlsx_file": str(out),
        "json_file": output_json,
        "sheets": wb.sheetnames,
        "muc9_stages": len(rows9),
        "muc10_sections": len(rows10),
        "muc11_columns": len(rows11),
        "muc12_checks": m12["checks"],
    }


def _subdivide_coords(axes_mm: list[float], max_step_mm: float) -> list[float]:
    """Subdivide bay intervals so every element edge <= max_step_mm while keeping exact grid coordinates."""
    pts: list[float] = []
    sorted_ax = sorted(float(x) for x in axes_mm)
    for i in range(len(sorted_ax) - 1):
        a, b = sorted_ax[i], sorted_ax[i + 1]
        n = max(1, math.ceil((b - a) / max_step_mm))
        for k in range(n):
            pts.append(round(a + (b - a) * k / n, 3))
    pts.append(round(sorted_ax[-1], 3))
    return pts


def build_and_solve_slab_fem(
    output_dir: str,
    project_name: str,
    x_coords_mm: list[float],
    y_coords_mm: list[float],
    slab_thickness_mm: float = 200.0,
    mesh_size_mm: float = 2000.0,
    concrete_grade: str = "B35",
    sdl_kpa: float = 2.0,
    live_load_kpa: float = 3.0,
    pt_balance_kpa: float = 4.9,
    col_support_coords: list[list[float]] | None = None,
    run_solver: bool = True,
    timeout_sec: int = 120,
) -> dict[str, Any]:
    """Generate a structured 2D quad-shell FEM mesh (.INP) for a PT slab and solve headlessly via FRAME.exe."""
    from .solvers import run_fem_analysis

    root = Path(output_dir)
    db_dir = root / "Databases"
    sol_dir = root / "Solution"
    db_dir.mkdir(parents=True, exist_ok=True)
    sol_dir.mkdir(parents=True, exist_ok=True)

    xs = _subdivide_coords(x_coords_mm, mesh_size_mm)
    ys = _subdivide_coords(y_coords_mm, mesh_size_mm)
    nx, ny = len(xs), len(ys)

    # Map (ix, iy) -> 1-based node id
    nodes: list[tuple[int, float, float, float]] = []
    node_map: dict[tuple[int, int], int] = {}
    nid = 1
    for ix, x in enumerate(xs):
        for iy, y in enumerate(ys):
            node_map[(ix, iy)] = nid
            nodes.append((nid, x, y, 0.0))
            nid += 1

    # Quad shell elements + nodal tributary area (mm^2)
    shells: list[tuple[int, int, int, int, int]] = []
    nodal_area_mm2: dict[int, float] = {n[0]: 0.0 for n in nodes}
    eid = 1
    for ix in range(nx - 1):
        dx = xs[ix + 1] - xs[ix]
        for iy in range(ny - 1):
            dy = ys[iy + 1] - ys[iy]
            area = dx * dy
            n1 = node_map[(ix, iy)]
            n2 = node_map[(ix + 1, iy)]
            n3 = node_map[(ix + 1, iy + 1)]
            n4 = node_map[(ix, iy + 1)]
            shells.append((eid, n1, n2, n3, n4))
            for n in (n1, n2, n3, n4):
                nodal_area_mm2[n] += area * 0.25
            eid += 1

    # Identify restrained column support nodes
    sup_coords = col_support_coords or [[x, y] for x in x_coords_mm for y in y_coords_mm]
    restraint_nodes: list[tuple[int, float, float, float]] = []
    seen_rest: set[int] = set()
    for sx, sy in sup_coords:
        best_n = min(nodes, key=lambda n: (n[1] - sx) ** 2 + (n[2] - sy) ** 2)
        if best_n[0] not in seen_rest:
            seen_rest.add(best_n[0])
            restraint_nodes.append(best_n)

    preset = get_pt_criteria_preset("EC2", concrete_grade)
    fck = preset["material_mpa"]["fck"]
    ecm = preset["material_mpa"]["ecm"]
    gcm = round(ecm / (2.0 * 1.2), 3)
    h = float(slab_thickness_mm)
    half_h = -h / 2.0

    # Unit weight in N/mm^3 (~25 kN/m3 = 2.5e-5 N/mm3)
    gamma_n_mm3 = 2.5e-5
    sw_kpa = 25.0 * (h / 1000.0)

    lines: list[str] = [
        "START",
        "",
        "TITLE N=3",
        f"\t{project_name} - HEADLESS FEM SLAB MODEL",
        f"\t\"EC2 {concrete_grade}, hs={h:.0f}mm\"",
        f"\t\"{project_name}.INP\"",
        "",
        "UNIT U=N-mm",
        "",
        "CONCRETE PARAMETERS  N=1",
        f"   1 M=EC2 A=0.000000 B=1.000000 W={gamma_n_mm3:.6f} P=2",
        "",
        "MESH INPUT",
        "",
        f"NODES N={len(nodes)}",
    ]
    for nid, x, y, z in nodes:
        lines.append(f"   {nid} X={x:.6f} Y={y:.6f} Z={z:.6f}")

    lines.extend([
        "",
        "CONCRETE PROPERTIES  N=1",
        f"   1 F={fck:.6f} C=2.000000 S=0.000000 W={gamma_n_mm3:.6f} M=1 N=0.200000,0.200000 O=1.000000 P=1.000000 T=1 E={ecm:.6f},{ecm:.6f} G={gcm:.6f} A=0.000010",
        "",
        f"SHELL ELEMENTS N={len(shells)}",
    ])
    for sid, n1, n2, n3, n4 in shells:
        lines.append(
            f"  {sid},{n1},{n2},{n3},{n4} T={h:.6f},{h:.6f},{h:.6f},{h:.6f} D=28 F=1 M=1 V=1.000000,0.000000,0.000000 "
            f"O=0.000000,0.000000,{half_h:.6f},0.000000,0.000000,{half_h:.6f},0.000000,0.000000,{half_h:.6f},0.000000,0.000000,{half_h:.6f}"
        )

    lines.extend([
        "",
        "MESH COMPLETE",
        "",
        "SET D=28 T=20.000000 G=0.000000,0.000000,-1.000000 C=0.010000,0.050000,0.050000,0.010000,10000.000000,10000000.000000,1000000.000000,0.400000 I=1,1",
        "",
        'CHANGE STRUCTURE N="CONSTRUCTIONPHASE"',
        "",
        f"CAST N=1,{len(shells)},1",
        "",
        "RESTRAINTS",
    ])
    for nid, x, y, z in restraint_nodes:
        # Restrain DX, DY, DZ and RZ at column supports (prevent rigid body rotation)
        lines.append(f"   {nid} R=1,1,1,0,0,1 C={x:.6f},{y:.6f},{z:.6f}")

    lines.extend(["", "CHANGE COMPLETE", "", "SOLVE T=0 C=0 S=1 D=28 L=1 G=0 X=0 P=0", "", "CAPTURE STATUS", ""])

    def _add_load_case(name: str, pressure_kpa: float) -> None:
        # 1 kPa = 0.001 N/mm^2; downward is negative Z
        p_n_mm2 = pressure_kpa * 0.001
        lines.append(f'LOADING N="{name}" S=1')
        for nid, area in nodal_area_mm2.items():
            fz = p_n_mm2 * area
            if abs(fz) > 1e-6:
                lines.append(f"   N={nid} F=0.000000,0.000000,{fz:.6f},0.000000,0.000000,0.000000")
        lines.append("")
        lines.append("SOLVE T=0 C=0 S=1 D=28 L=1 G=0 X=0 P=0")
        lines.append("")

    _add_load_case("Selfweight", -sw_kpa)
    _add_load_case("Dead^load", -sdl_kpa)
    _add_load_case("Live^load", -live_load_kpa)
    _add_load_case("Prestressing", +pt_balance_kpa)

    lines.extend([
        "COMBINATION N=Service^Combination",
        '  N="Selfweight" F=1.000000',
        '  N="Dead^load" F=1.000000',
        '  N="Live^load" F=1.000000',
        '  N="Prestressing" F=1.000000',
        "",
        "COMBINATION N=Strength^Combination",
        '  N="Selfweight" F=1.350000',
        '  N="Dead^load" F=1.350000',
        '  N="Live^load" F=1.500000',
        "",
        "STOP",
        "",
    ])

    inp_file = db_dir / f"{project_name}.INP"
    inp_file.write_text("\n".join(lines), encoding="utf-8")

    result: dict[str, Any] = {
        "project_root": str(root),
        "inp_file": str(inp_file),
        "mesh": {"nodes": len(nodes), "shells": len(shells), "restraints": len(restraint_nodes)},
        "loads_kpa": {"selfweight": sw_kpa, "sdl": sdl_kpa, "live": live_load_kpa, "pt_balance_upward": pt_balance_kpa},
    }
    if run_solver:
        result["solver"] = run_fem_analysis(str(root), timeout_sec=timeout_sec, backup=False)
    return result
