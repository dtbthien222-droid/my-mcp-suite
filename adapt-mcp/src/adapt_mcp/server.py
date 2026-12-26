"""FastMCP server entrypoint for adapt-mcp."""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer

from . import generators, gui, parsers, solvers, thesis_pt

mcp = MCPServer("adapt-mcp")


# ---------------------------------------------------------------------------
# Group 1: Project & Geometry (.INP / .DXF)
# ---------------------------------------------------------------------------


@mcp.tool()
def adapt_inspect_project(project_path: str) -> dict[str, Any]:
    """Inspect an ADAPT-Builder .adm file or project folder and list Databases/Solution/Report files."""
    return parsers.inspect_project_dir(project_path)


@mcp.tool()
def adapt_parse_inp(inp_path: str, max_items: int = 50) -> dict[str, Any]:
    """Parse an ADAPT .INP file: unit, materials, sections, node/element counts, bounding box, and samples."""
    return parsers.parse_inp(inp_path, max_items=max_items)


@mcp.tool()
def adapt_generate_dxf_model(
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
    """Generate a layered R2010 DXF file ready for ADAPT-Builder Import DXF/DWG (default SI mm)."""
    return generators.generate_dxf_model(
        output_path=output_path,
        slabs=slabs,
        openings=openings,
        columns=columns,
        walls=walls,
        beams=beams,
        drop_caps=drop_caps,
        grids=grids,
        tendons=tendons,
        unit=unit,
    )


@mcp.tool()
def adapt_generate_inp_model(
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
    """Generate a clean ADAPT .INP structural model file in N-mm SI format."""
    return generators.generate_inp_model(
        output_path=output_path,
        title=title,
        nodes=nodes,
        concrete_materials=concrete_materials,
        sections=sections,
        frame_elements=frame_elements,
        shell_elements=shell_elements,
        restraints=restraints,
        unit=unit,
    )


@mcp.tool()
def adapt_update_inp_parameters(
    inp_path: str,
    updates: dict[str, Any],
    output_path: str | None = None,
) -> dict[str, Any]:
    """Safely backup and update parameters (unit, concrete_e, concrete_nu, weight_w) in an .INP file."""
    return generators.update_inp_parameters(inp_path=inp_path, updates=updates, output_path=output_path)


# ---------------------------------------------------------------------------
# Group 2: Headless Console Solvers
# ---------------------------------------------------------------------------


@mcp.tool()
def adapt_list_solvers() -> dict[str, Any]:
    """List ADAPT binaries in D:\\ADAPT with architecture (x64/x86) and headless CUI support."""
    return solvers.list_solvers()


@mcp.tool()
def adapt_run_console_solver(
    solver_key: str,
    args: list[str] | None = None,
    working_dir: str | None = None,
    timeout_sec: int = 120,
    stdin_text: str | None = None,
) -> dict[str, Any]:
    """Run an ADAPT console solver (mesher, frame, frame150, designer, friction, punshear) invisibly."""
    return solvers.run_console_solver(
        solver_key=solver_key,
        args=args,
        working_dir=working_dir,
        timeout_sec=timeout_sec,
        stdin_text=stdin_text,
    )


@mcp.tool()
def adapt_run_fem_analysis(
    project_path: str,
    timeout_sec: int = 300,
    backup: bool = True,
) -> dict[str, Any]:
    """Run FRAME.exe headlessly on an ADAPT project and parse resulting .END and .EQM status."""
    return solvers.run_fem_analysis(project_path=project_path, timeout_sec=timeout_sec, backup=backup)


# ---------------------------------------------------------------------------
# Group 3: Results & Report Extraction
# ---------------------------------------------------------------------------


@mcp.tool()
def adapt_parse_end_status(end_path: str) -> dict[str, Any]:
    """Parse ADAPT .END solver execution status file."""
    return parsers.parse_end(end_path)


@mcp.tool()
def adapt_parse_equilibrium(eqm_path: str, units: str = "SI") -> dict[str, Any]:
    """Parse ADAPT .EQM equilibrium check per load case (converted to kN in SI mode)."""
    return parsers.parse_eqm(eqm_path, units=units)


@mcp.tool()
def adapt_parse_log(log_path: str) -> dict[str, Any]:
    """Parse ADAPT .LOG file for load cases, errors, and warnings."""
    return parsers.parse_log(log_path)


@mcp.tool()
def adapt_parse_ado_results(ado_path: str, units: str = "SI", max_rows: int = 200) -> dict[str, Any]:
    """Parse ADAPT .ADO results (e.g., R_LoadCase_*.ADO column top/bot forces in kN, kN*m)."""
    return parsers.parse_ado(ado_path, units=units, max_rows=max_rows)


@mcp.tool()
def adapt_parse_out_summary(out_path: str, max_lines: int = 100) -> dict[str, Any]:
    """Stream large ADAPT .OUT file and extract section headers, errors, and warnings."""
    return parsers.parse_out_summary(out_path, max_lines=max_lines)


@mcp.tool()
def adapt_export_results_excel(
    project_path: str,
    output_xlsx: str,
    units: str = "SI",
) -> dict[str, Any]:
    """Export ADAPT project summary, equilibrium check, and column forces to formatted .xlsx."""
    return generators.export_results_excel(project_path=project_path, output_xlsx=output_xlsx, units=units)


# ---------------------------------------------------------------------------
# Group 4: Interop Bridges & Standards
# ---------------------------------------------------------------------------


@mcp.tool()
def adapt_convert_etabs_to_dxf(
    etabs_data: dict[str, Any],
    output_dxf: str,
    output_summary_json: str | None = None,
) -> dict[str, Any]:
    """Convert structured ETABS floor geometry JSON into an ADAPT-ready layered DXF."""
    return generators.convert_etabs_to_adapt(
        etabs_data=etabs_data,
        output_dxf=output_dxf,
        output_summary_json=output_summary_json,
    )


@mcp.tool()
def adapt_get_pt_criteria_preset(code: str = "EC2", concrete_grade: str = "B30") -> dict[str, Any]:
    """Get SI PT/RC design criteria presets for Eurocode 2, ACI 318, and TCVN 5574:2018 mapping."""
    return generators.get_pt_criteria_preset(code=code, concrete_grade=concrete_grade)


# ---------------------------------------------------------------------------
# Group 5: Non-Intrusive Background GUI Control
# ---------------------------------------------------------------------------


@mcp.tool()
def adapt_gui_status() -> dict[str, Any]:
    """Check running ADAPT-Builder (builder.exe) windows and active modules without stealing focus."""
    return gui.get_gui_status()


@mcp.tool()
def adapt_gui_capture_background(output_png: str, hwnd: int | None = None) -> dict[str, Any]:
    """Capture builder.exe screenshot in the background via PrintWindow without stealing focus."""
    return gui.capture_window_background(output_png=output_png, hwnd=hwnd)


@mcp.tool()
def adapt_gui_inspect_ui_tree(
    hwnd: int | None = None,
    max_depth: int = 3,
    filter_text: str | None = None,
    max_nodes: int = 80,
) -> dict[str, Any]:
    """Inspect builder.exe UI Automation control tree in the background without focusing."""
    return gui.inspect_ui_tree(hwnd=hwnd, max_depth=max_depth, filter_text=filter_text, max_nodes=max_nodes)


@mcp.tool()
def adapt_gui_send_command(command_id: int, hwnd: int | None = None) -> dict[str, Any]:
    """Send a Win32 WM_COMMAND to builder.exe silently in the background."""
    return gui.send_wm_command(command_id=command_id, hwnd=hwnd)


@mcp.tool()
def adapt_gui_invoke_control(
    name: str,
    control_type: str | None = None,
    hwnd: int | None = None,
    allow_focus: bool = False,
) -> dict[str, Any]:
    """Invoke a builder.exe UI control. Defaults to allow_focus=False so user focus is never stolen."""
    return gui.invoke_ui_control(
        name=name,
        control_type=control_type,
        hwnd=hwnd,
        allow_focus=allow_focus,
    )


@mcp.tool()
def adapt_gui_launch_background(project_path: str | None = None, minimized: bool = True) -> dict[str, Any]:
    """Launch ADAPT-Builder minimized without stealing focus from your current application."""
    return gui.launch_adapt_background(project_path=project_path, minimized=minimized)


@mcp.tool()
def adapt_gui_confirm_startup(allow_focus: bool = False, timeout_sec: float = 5.0) -> dict[str, Any]:
    """Dismiss ADAPT-Builder Startup dialog by clicking OK (defaults to allow_focus=False)."""
    return gui.confirm_startup_dialog(allow_focus=allow_focus, timeout_sec=timeout_sec)


# ---------------------------------------------------------------------------
# Group 6: Full ADO Extraction & Thesis PT/RC Calculators (Mục 5-12)
# ---------------------------------------------------------------------------


@mcp.tool()
def adapt_list_load_cases(project_path: str) -> dict[str, Any]:
    """List and classify all .ADO load cases, combinations, and column reaction ADOs in Databases/."""
    return parsers.list_project_load_cases(project_path)


@mcp.tool()
def adapt_parse_ado_full(ado_path: str, units: str = "SI", max_rows: int = 100) -> dict[str, Any]:
    """Parse all blocks in an .ADO file (displacements, shell forces, stresses, tendons, columns)."""
    return parsers.parse_ado_full(ado_path=ado_path, units=units, max_rows=max_rows)


@mcp.tool()
def adapt_calc_tendon_losses(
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
    """Calculate PT tendon friction/anchor-set/long-term losses, elongation, precompression & balanced load (Mục 5-8)."""
    return thesis_pt.calc_tendon_losses_and_balance(
        span_m=span_m,
        slab_thickness_mm=slab_thickness_mm,
        tributary_width_m=tributary_width_m,
        strands_per_tendon=strands_per_tendon,
        strand_area_mm2=strand_area_mm2,
        fpk_mpa=fpk_mpa,
        ep_mpa=ep_mpa,
        jacking_ratio=jacking_ratio,
        mu=mu,
        k_wobble_per_m=k_wobble_per_m,
        anchor_set_mm=anchor_set_mm,
        tendon_length_m=tendon_length_m,
        drape_mm=drape_mm,
        long_term_loss_pct=long_term_loss_pct,
        elastic_shortening_pct=elastic_shortening_pct,
        dead_load_kpa=dead_load_kpa,
        two_end_jacking=two_end_jacking,
        num_tendons_in_strip=num_tendons_in_strip,
    )


@mcp.tool()
def adapt_extract_3stage_hyperstatic(
    project_path: str,
    concrete_grade: str = "B35",
    code: str = "EC2",
    units: str = "SI",
) -> dict[str, Any]:
    """Extract 3-stage (Transfer/Service/ULS) forces, stresses & Hyperstatic moments from .ADO files (Mục 9)."""
    return thesis_pt.extract_3stage_and_hyperstatic(
        project_path=project_path,
        concrete_grade=concrete_grade,
        code=code,
        units=units,
    )


@mcp.tool()
def adapt_design_flexural_rebar(
    project_path: str | None = None,
    moments_knm_per_m: list[dict[str, Any]] | None = None,
    slab_thickness_mm: float = 200.0,
    cover_mm: float = 25.0,
    concrete_grade: str = "B35",
    steel_grade: str = "CB400-V",
    strip_width_m: float = 1.0,
) -> dict[str, Any]:
    """Design ULS flexural reinforcement per Eurocode 2 §6.1 & §9.2.1.1 (Mục 10)."""
    return thesis_pt.design_flexural_rebar_ec2(
        project_path=project_path,
        moments_knm_per_m=moments_knm_per_m,
        slab_thickness_mm=slab_thickness_mm,
        cover_mm=cover_mm,
        concrete_grade=concrete_grade,
        steel_grade=steel_grade,
        strip_width_m=strip_width_m,
    )


@mcp.tool()
def adapt_check_punching_shear(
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
    """Check punching shear per Eurocode 2 §6.4 for a column or all columns from R_*.ADO (Mục 11)."""
    return thesis_pt.check_punching_shear_ec2(
        v_ed_kn=v_ed_kn,
        col_bx_mm=col_bx_mm,
        col_by_mm=col_by_mm,
        slab_thickness_mm=slab_thickness_mm,
        cover_mm=cover_mm,
        concrete_grade=concrete_grade,
        col_position=col_position,
        rho_l=rho_l,
        sigma_cp_mpa=sigma_cp_mpa,
        ado_path=ado_path,
    )


@mcp.tool()
def adapt_extract_deflection_summary(
    project_path: str,
    span_mm: float = 6600.0,
    creep_factor: float = 2.0,
    cracking_factor: float = 1.0,
) -> dict[str, Any]:
    """Extract instantaneous & long-term deflections (a1, a2, a3, a5) and check L/250, L/360, L/480 (Mục 12)."""
    return thesis_pt.extract_deflection_summary(
        project_path=project_path,
        span_mm=span_mm,
        creep_factor=creep_factor,
        cracking_factor=cracking_factor,
    )


@mcp.tool()
def adapt_export_thesis_tables(
    project_path: str,
    output_xlsx: str,
    output_json: str | None = None,
    concrete_grade: str = "B35",
    slab_thickness_mm: float = 200.0,
    span_mm: float = 6600.0,
    col_bx_mm: float = 500.0,
    col_by_mm: float = 500.0,
) -> dict[str, Any]:
    """Export Mục 9-12 thesis tables to a formatted Excel workbook (Times New Roman 13pt) & optional JSON."""
    return thesis_pt.export_thesis_tables(
        project_path=project_path,
        output_xlsx=output_xlsx,
        output_json=output_json,
        concrete_grade=concrete_grade,
        slab_thickness_mm=slab_thickness_mm,
        span_mm=span_mm,
        col_bx_mm=col_bx_mm,
        col_by_mm=col_by_mm,
    )


@mcp.tool()
def adapt_build_and_solve_slab_fem(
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
    return thesis_pt.build_and_solve_slab_fem(
        output_dir=output_dir,
        project_name=project_name,
        x_coords_mm=x_coords_mm,
        y_coords_mm=y_coords_mm,
        slab_thickness_mm=slab_thickness_mm,
        mesh_size_mm=mesh_size_mm,
        concrete_grade=concrete_grade,
        sdl_kpa=sdl_kpa,
        live_load_kpa=live_load_kpa,
        pt_balance_kpa=pt_balance_kpa,
        col_support_coords=col_support_coords,
        run_solver=run_solver,
        timeout_sec=timeout_sec,
    )


def main() -> None:
    """Run the adapt-mcp FastMCP stdio server."""
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
