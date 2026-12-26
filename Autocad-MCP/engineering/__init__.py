"""Deterministic engineering CAD layer for AutoCAD MCP Pro."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .annotation import TableLayout, prepare_table_layout, validate_mleader
    from .delivery import (
        DeliveryResult,
        compare_drawing_snapshots,
        deliver_drawing,
        drawing_snapshot,
    )
    from .gear import (
        draw_gear_section_aa,
        draw_helical_gear_front_view,
        draw_spur_gear_front_view,
        generate_full_gear_outline,
        generate_involute_flank,
        involute_xy,
    )
    from .keyway import (
        DIN6885_TABLE,
        draw_keyed_bore,
        draw_keyway_section,
        keyway_dimensions,
    )
    from .layers import (
        ENGINEERING_LAYERS,
        STANDARD_LINETYPES,
        ensure_engineering_layers,
        ensure_standard_linetypes,
    )
    from .plan_spec import (
        ALL_CRITIQUE_FOCUSES,
        ISO_128_LINEWEIGHTS_MM,
        CritiqueFocus,
        DimStyle,
        Issue,
        LayerSetId,
        PlanSpec,
        SheetSize,
        SnapType,
    )
    from .preflight import (
        PreflightConflict,
        PreflightQuestion,
        PreflightResult,
        preflight_drawing,
    )
    from .refiner import RefineResult, RefineRound, RepairAction, refine_drawing
    from .sheet.frames import draw_sheet_frame, frame_metrics, frame_prims
    from .sheet.titleblock import apply_titleblock, titleblock_prims
    from .titleblock import TitleBlockMetadata, apply_iso_a3_titleblock
    from .validator import DrawingValidator, ValidationFinding, ValidationResult

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "TableLayout": (".annotation", "TableLayout"),
    "prepare_table_layout": (".annotation", "prepare_table_layout"),
    "validate_mleader": (".annotation", "validate_mleader"),
    "DeliveryResult": (".delivery", "DeliveryResult"),
    "compare_drawing_snapshots": (".delivery", "compare_drawing_snapshots"),
    "deliver_drawing": (".delivery", "deliver_drawing"),
    "drawing_snapshot": (".delivery", "drawing_snapshot"),
    "draw_gear_section_aa": (".gear", "draw_gear_section_aa"),
    "draw_helical_gear_front_view": (".gear", "draw_helical_gear_front_view"),
    "draw_spur_gear_front_view": (".gear", "draw_spur_gear_front_view"),
    "generate_full_gear_outline": (".gear", "generate_full_gear_outline"),
    "generate_involute_flank": (".gear", "generate_involute_flank"),
    "involute_xy": (".gear", "involute_xy"),
    "DIN6885_TABLE": (".keyway", "DIN6885_TABLE"),
    "draw_keyed_bore": (".keyway", "draw_keyed_bore"),
    "draw_keyway_section": (".keyway", "draw_keyway_section"),
    "keyway_dimensions": (".keyway", "keyway_dimensions"),
    "ENGINEERING_LAYERS": (".layers", "ENGINEERING_LAYERS"),
    "STANDARD_LINETYPES": (".layers", "STANDARD_LINETYPES"),
    "ensure_engineering_layers": (".layers", "ensure_engineering_layers"),
    "ensure_standard_linetypes": (".layers", "ensure_standard_linetypes"),
    "ALL_CRITIQUE_FOCUSES": (".plan_spec", "ALL_CRITIQUE_FOCUSES"),
    "ISO_128_LINEWEIGHTS_MM": (".plan_spec", "ISO_128_LINEWEIGHTS_MM"),
    "CritiqueFocus": (".plan_spec", "CritiqueFocus"),
    "DimStyle": (".plan_spec", "DimStyle"),
    "Issue": (".plan_spec", "Issue"),
    "LayerSetId": (".plan_spec", "LayerSetId"),
    "PlanSpec": (".plan_spec", "PlanSpec"),
    "SheetSize": (".plan_spec", "SheetSize"),
    "SnapType": (".plan_spec", "SnapType"),
    "PreflightConflict": (".preflight", "PreflightConflict"),
    "PreflightQuestion": (".preflight", "PreflightQuestion"),
    "PreflightResult": (".preflight", "PreflightResult"),
    "preflight_drawing": (".preflight", "preflight_drawing"),
    "RefineResult": (".refiner", "RefineResult"),
    "RefineRound": (".refiner", "RefineRound"),
    "RepairAction": (".refiner", "RepairAction"),
    "refine_drawing": (".refiner", "refine_drawing"),
    "draw_sheet_frame": (".sheet.frames", "draw_sheet_frame"),
    "frame_metrics": (".sheet.frames", "frame_metrics"),
    "frame_prims": (".sheet.frames", "frame_prims"),
    "apply_titleblock": (".sheet.titleblock", "apply_titleblock"),
    "titleblock_prims": (".sheet.titleblock", "titleblock_prims"),
    "TitleBlockMetadata": (".titleblock", "TitleBlockMetadata"),
    "apply_iso_a3_titleblock": (".titleblock", "apply_iso_a3_titleblock"),
    "DrawingValidator": (".validator", "DrawingValidator"),
    "ValidationFinding": (".validator", "ValidationFinding"),
    "ValidationResult": (".validator", "ValidationResult"),
}

__all__ = [
    "draw_helical_gear_front_view",
    "DeliveryResult",
    "compare_drawing_snapshots",
    "deliver_drawing",
    "drawing_snapshot",
    "TableLayout",
    "prepare_table_layout",
    "validate_mleader",
    "draw_spur_gear_front_view",
    "draw_gear_section_aa",
    "generate_full_gear_outline",
    "generate_involute_flank",
    "involute_xy",
    "draw_keyed_bore",
    "draw_keyway_section",
    "keyway_dimensions",
    "DIN6885_TABLE",
    "ENGINEERING_LAYERS",
    "STANDARD_LINETYPES",
    "ensure_engineering_layers",
    "ensure_standard_linetypes",
    "apply_iso_a3_titleblock",
    "TitleBlockMetadata",
    "DrawingValidator",
    "ValidationResult",
    "ValidationFinding",
    "PlanSpec",
    "Issue",
    "CritiqueFocus",
    "SheetSize",
    "LayerSetId",
    "DimStyle",
    "SnapType",
    "ALL_CRITIQUE_FOCUSES",
    "ISO_128_LINEWEIGHTS_MM",
    "PreflightConflict",
    "PreflightQuestion",
    "PreflightResult",
    "preflight_drawing",
    "RefineResult",
    "RefineRound",
    "RepairAction",
    "refine_drawing",
    "apply_titleblock",
    "draw_sheet_frame",
    "frame_metrics",
    "frame_prims",
    "titleblock_prims",
]


def __getattr__(name: str):
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = target
    value = getattr(import_module(module_name, __name__), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
