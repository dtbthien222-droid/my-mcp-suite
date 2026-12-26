"""
Results tools — extracting analysis results with filtering, pagination, and extreme summaries.

Tools:
  - etabs_setup_results
  - etabs_get_joint_displacements
  - etabs_get_joint_reactions
  - etabs_get_frame_forces
  - etabs_get_base_reactions
"""

from __future__ import annotations

from typing import Any, Sequence

from mcp.server.fastmcp import FastMCP

from etabs_mcp.etabs_connection import get_connection
from etabs_mcp.helpers import (
    ITEM_TYPE,
    check_ret,
    com_retry,
    error_response,
    paginate_records,
    success_response,
    summarize_records,
    to_python_list,
)


def _allowed_cases(load_cases: list[str] | None) -> set[str] | None:
    if not load_cases:
        return None
    return {c.strip().lower() for c in load_cases}


def _emit_results(
    records: list[dict[str, Any]],
    *,
    numeric_fields: Sequence[str],
    label: str,
    limit: int = 0,
    offset: int = 0,
    summary_only: bool = False,
    filtered: bool = False,
) -> str:
    """Apply summary or pagination uniformly across result extraction tools."""
    if summary_only:
        summary = summarize_records(records, numeric_fields)
        return success_response(
            summary,
            message=f"Summarized {len(records)} {label} record(s).",
        )
    page, meta = paginate_records(records, limit=limit, offset=offset)
    return success_response(
        page,
        message=f"Retrieved {len(page)} of {len(records)} {label} record(s).",
        meta=meta if (limit > 0 or offset > 0 or filtered) else None,
    )


def register(mcp: FastMCP) -> None:
    """Register results extraction tools on the MCP server."""

    @mcp.tool(
        annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    )
    def etabs_setup_results(
        case_names: list[str] | None = None,
        combo_names: list[str] | None = None,
    ) -> str:
        """Configure which load cases/combos to include when extracting results."""
        try:
            conn = get_connection()
            conn.ensure_connected()
            sm = conn.sap_model

            ret = com_retry(sm.Results.Setup.DeselectAllCasesAndCombosForOutput)
            if isinstance(ret, tuple):
                check_ret(ret[0], "Results.Setup.DeselectAllCasesAndCombosForOutput")
            else:
                check_ret(ret, "Results.Setup.DeselectAllCasesAndCombosForOutput")

            if case_names:
                for name in case_names:
                    com_retry(sm.Results.Setup.SetCaseSelectedForOutput, name)
            if combo_names:
                for name in combo_names:
                    com_retry(sm.Results.Setup.SetComboSelectedForOutput, name)

            return success_response(
                {"cases": case_names, "combos": combo_names},
                message="Result output configuration updated.",
            )
        except Exception as exc:
            return error_response(str(exc))

    @mcp.tool(
        annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    )
    def etabs_get_joint_displacements(
        name: str,
        item_type: str = "Object",
        load_cases: list[str] | None = None,
        limit: int = 0,
        offset: int = 0,
        summary_only: bool = False,
    ) -> str:
        """Get joint displacements for a specified point or group."""
        try:
            conn = get_connection()
            conn.ensure_connected()
            sm = conn.sap_model

            it = ITEM_TYPE.get(item_type, 0)
            ret = com_retry(
                sm.Results.JointDispl,
                name, it, 0, [], [], [], [], [], [], [], [], [], [],
            )
            if not isinstance(ret, tuple) or ret[0] != 0:
                return error_response("Failed to get joint displacements or no results available.")

            num = ret[1]
            obj_names = to_python_list(ret[2])
            lc_list = to_python_list(ret[4])
            step_types = to_python_list(ret[5])
            step_nums = to_python_list(ret[6])
            u1 = to_python_list(ret[7])
            u2 = to_python_list(ret[8])
            u3 = to_python_list(ret[9])
            r1 = to_python_list(ret[10])
            r2 = to_python_list(ret[11])
            r3 = to_python_list(ret[12])

            allowed = _allowed_cases(load_cases)
            records = []
            for i in range(num):
                lc = lc_list[i]
                if allowed is not None and str(lc).strip().lower() not in allowed:
                    continue
                records.append({
                    "object": obj_names[i],
                    "load_case": lc,
                    "step": f"{step_types[i]} {step_nums[i]}",
                    "U1": u1[i], "U2": u2[i], "U3": u3[i],
                    "R1": r1[i], "R2": r2[i], "R3": r3[i],
                })

            return _emit_results(
                records,
                numeric_fields=("U1", "U2", "U3", "R1", "R2", "R3"),
                label="displacement",
                limit=limit,
                offset=offset,
                summary_only=summary_only,
                filtered=allowed is not None,
            )
        except Exception as exc:
            return error_response(str(exc))

    @mcp.tool(
        annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    )
    def etabs_get_joint_reactions(
        name: str,
        item_type: str = "Object",
        load_cases: list[str] | None = None,
        limit: int = 0,
        offset: int = 0,
        summary_only: bool = False,
    ) -> str:
        """Get joint reactions (support forces) for a specified point or group."""
        try:
            conn = get_connection()
            conn.ensure_connected()
            sm = conn.sap_model

            it = ITEM_TYPE.get(item_type, 0)
            ret = com_retry(
                sm.Results.JointReact,
                name, it, 0, [], [], [], [], [], [], [], [], [], [],
            )
            if not isinstance(ret, tuple) or ret[0] != 0:
                return error_response("Failed to get joint reactions or no results available.")

            num = ret[1]
            obj_names = to_python_list(ret[2])
            lc_list = to_python_list(ret[4])
            f1 = to_python_list(ret[7])
            f2 = to_python_list(ret[8])
            f3 = to_python_list(ret[9])
            m1 = to_python_list(ret[10])
            m2 = to_python_list(ret[11])
            m3 = to_python_list(ret[12])

            allowed = _allowed_cases(load_cases)
            records = []
            for i in range(num):
                lc = lc_list[i]
                if allowed is not None and str(lc).strip().lower() not in allowed:
                    continue
                records.append({
                    "object": obj_names[i],
                    "load_case": lc,
                    "F1": f1[i], "F2": f2[i], "F3": f3[i],
                    "M1": m1[i], "M2": m2[i], "M3": m3[i],
                })

            return _emit_results(
                records,
                numeric_fields=("F1", "F2", "F3", "M1", "M2", "M3"),
                label="reaction",
                limit=limit,
                offset=offset,
                summary_only=summary_only,
                filtered=allowed is not None,
            )
        except Exception as exc:
            return error_response(str(exc))

    @mcp.tool(
        annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    )
    def etabs_get_frame_forces(
        name: str,
        item_type: str = "Object",
        load_cases: list[str] | None = None,
        limit: int = 0,
        offset: int = 0,
        summary_only: bool = False,
    ) -> str:
        """Get frame internal forces (P, V2, V3, T, M2, M3) with optional filtering and summary."""
        try:
            conn = get_connection()
            conn.ensure_connected()
            sm = conn.sap_model

            it = ITEM_TYPE.get(item_type, 0)
            ret = com_retry(
                sm.Results.FrameForce,
                name, it, 0, [], [], [], [], [], [], [], [], [], [], [],
            )
            if not isinstance(ret, tuple) or ret[0] != 0:
                return error_response("Failed to get frame forces or no results available.")

            num = ret[1]
            obj_names = to_python_list(ret[2])
            obj_sta = to_python_list(ret[3])
            lc_list = to_python_list(ret[5])
            p = to_python_list(ret[8])
            v2 = to_python_list(ret[9])
            v3 = to_python_list(ret[10])
            t = to_python_list(ret[11])
            m2 = to_python_list(ret[12])
            m3 = to_python_list(ret[13])

            allowed = _allowed_cases(load_cases)
            records = []
            for i in range(num):
                lc = lc_list[i]
                if allowed is not None and str(lc).strip().lower() not in allowed:
                    continue
                records.append({
                    "object": obj_names[i],
                    "station": obj_sta[i],
                    "load_case": lc,
                    "P": p[i], "V2": v2[i], "V3": v3[i],
                    "T": t[i], "M2": m2[i], "M3": m3[i],
                })

            return _emit_results(
                records,
                numeric_fields=("P", "V2", "V3", "T", "M2", "M3"),
                label="frame force",
                limit=limit,
                offset=offset,
                summary_only=summary_only,
                filtered=allowed is not None,
            )
        except Exception as exc:
            return error_response(str(exc))

    @mcp.tool(
        annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    )
    def etabs_get_base_reactions(
        load_cases: list[str] | None = None,
        limit: int = 0,
        offset: int = 0,
        summary_only: bool = False,
    ) -> str:
        """Get global base reactions for the model."""
        try:
            conn = get_connection()
            conn.ensure_connected()
            sm = conn.sap_model

            ret = com_retry(
                sm.Results.BaseReact,
                0, [], [], [], [], [], [], [], [], [], 0.0, 0.0, 0.0,
            )
            if not isinstance(ret, tuple) or ret[0] != 0:
                return error_response("Failed to get base reactions or no results available.")

            num = ret[1]
            lc_list = to_python_list(ret[2])
            fx = to_python_list(ret[5])
            fy = to_python_list(ret[6])
            fz = to_python_list(ret[7])
            mx = to_python_list(ret[8])
            my = to_python_list(ret[9])
            mz = to_python_list(ret[10])

            allowed = _allowed_cases(load_cases)
            records = []
            for i in range(num):
                lc = lc_list[i]
                if allowed is not None and str(lc).strip().lower() not in allowed:
                    continue
                records.append({
                    "load_case": lc,
                    "FX": fx[i], "FY": fy[i], "FZ": fz[i],
                    "MX": mx[i], "MY": my[i], "MZ": mz[i],
                })

            return _emit_results(
                records,
                numeric_fields=("FX", "FY", "FZ", "MX", "MY", "MZ"),
                label="base reaction",
                limit=limit,
                offset=offset,
                summary_only=summary_only,
                filtered=allowed is not None,
            )
        except Exception as exc:
            return error_response(str(exc))
