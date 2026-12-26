"""
Batch tools — create geometry or run multiple ETABS API calls in a single MCP turn.

Tools:
  - etabs_batch_add_points
  - etabs_batch_add_frames
  - etabs_batch_add_areas
  - etabs_batch_execute
"""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from etabs_mcp.etabs_connection import get_connection
from etabs_mcp.helpers import (
    check_ret,
    com_retry,
    error_response,
    success_response,
    to_com_array,
    to_python_list,
)


def _extract_assigned_name(ret: Any, fallback: str, method_name: str) -> str:
    if isinstance(ret, tuple):
        check_ret(ret[0], method_name)
        return str(ret[1]) if len(ret) > 1 and ret[1] else fallback
    check_ret(int(ret), method_name)
    return fallback


def register(mcp: FastMCP) -> None:
    """Register batch execution and bulk creation tools on the MCP server."""

    @mcp.tool(
        annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
    )
    def etabs_batch_add_points(
        points: list[dict[str, Any]],
        csys: str = "Global",
        stop_on_error: bool = False,
    ) -> str:
        """Add multiple point/joint objects in a single MCP tool call.

        Args:
            points: List of dicts with keys: x, y, z, and optional name, csys.
            csys: Default coordinate system if omitted in an item.
            stop_on_error: Abort on first failure if True.
        """
        try:
            conn = get_connection()
            conn.ensure_connected()
            sm = conn.sap_model

            created: list[dict[str, Any]] = []
            errors: list[dict[str, Any]] = []
            with conn.locked():
                for idx, item in enumerate(points):
                    try:
                        x = float(item["x"])
                        y = float(item["y"])
                        z = float(item["z"])
                        uname = str(item.get("name", ""))
                        item_csys = str(item.get("csys", csys))
                        ret = com_retry(sm.PointObj.AddCartesian, x, y, z, "", uname, item_csys)
                        assigned = _extract_assigned_name(ret, uname, "PointObj.AddCartesian")
                        created.append({"index": idx, "name": assigned, "x": x, "y": y, "z": z})
                    except Exception as exc:
                        errors.append({"index": idx, "error": str(exc)})
                        if stop_on_error:
                            break

            return success_response(
                {"created_count": len(created), "error_count": len(errors), "created": created, "errors": errors},
                message=f"Batch added {len(created)} point(s) with {len(errors)} error(s).",
            )
        except Exception as exc:
            return error_response(str(exc))

    @mcp.tool(
        annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
    )
    def etabs_batch_add_frames(
        frames: list[dict[str, Any]],
        default_prop: str = "Default",
        csys: str = "Global",
        stop_on_error: bool = False,
    ) -> str:
        """Add multiple frame objects (beams, columns, braces) in a single MCP tool call.

        Args:
            frames: List of dicts with keys: x1, y1, z1, x2, y2, z2, and optional prop_name, name, csys.
            default_prop: Default section property if prop_name is omitted.
            csys: Default coordinate system.
            stop_on_error: Abort on first failure if True.
        """
        try:
            conn = get_connection()
            conn.ensure_connected()
            sm = conn.sap_model

            created: list[dict[str, Any]] = []
            errors: list[dict[str, Any]] = []
            with conn.locked():
                for idx, item in enumerate(frames):
                    try:
                        x1, y1, z1 = float(item["x1"]), float(item["y1"]), float(item["z1"])
                        x2, y2, z2 = float(item["x2"]), float(item["y2"]), float(item["z2"])
                        prop = str(item.get("prop_name", default_prop))
                        uname = str(item.get("name", ""))
                        item_csys = str(item.get("csys", csys))
                        ret = com_retry(
                            sm.FrameObj.AddByCoord,
                            x1, y1, z1, x2, y2, z2, "", prop, uname, item_csys,
                        )
                        assigned = _extract_assigned_name(ret, uname, "FrameObj.AddByCoord")
                        created.append({"index": idx, "name": assigned, "section": prop})
                    except Exception as exc:
                        errors.append({"index": idx, "error": str(exc)})
                        if stop_on_error:
                            break

            return success_response(
                {"created_count": len(created), "error_count": len(errors), "created": created, "errors": errors},
                message=f"Batch added {len(created)} frame(s) with {len(errors)} error(s).",
            )
        except Exception as exc:
            return error_response(str(exc))

    @mcp.tool(
        annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
    )
    def etabs_batch_add_areas(
        areas: list[dict[str, Any]],
        default_prop: str = "Default",
        csys: str = "Global",
        stop_on_error: bool = False,
    ) -> str:
        """Add multiple area objects (slabs, walls, decks) in a single MCP tool call.

        Args:
            areas: List of dicts with keys: x_coords, y_coords, z_coords, and optional prop_name, name, csys.
            default_prop: Default area section property if prop_name is omitted.
            csys: Default coordinate system.
            stop_on_error: Abort on first failure if True.
        """
        try:
            conn = get_connection()
            conn.ensure_connected()
            sm = conn.sap_model

            created: list[dict[str, Any]] = []
            errors: list[dict[str, Any]] = []
            with conn.locked():
                for idx, item in enumerate(areas):
                    try:
                        xs = item["x_coords"]
                        ys = item["y_coords"]
                        zs = item["z_coords"]
                        if not (len(xs) == len(ys) == len(zs)) or len(xs) < 3:
                            raise ValueError("x_coords, y_coords, z_coords must have equal length >= 3")
                        prop = str(item.get("prop_name", default_prop))
                        uname = str(item.get("name", ""))
                        item_csys = str(item.get("csys", csys))
                        ret = com_retry(
                            sm.AreaObj.AddByCoord,
                            len(xs),
                            to_com_array(xs, "double"),
                            to_com_array(ys, "double"),
                            to_com_array(zs, "double"),
                            "",
                            prop,
                            uname,
                            item_csys,
                        )
                        assigned = _extract_assigned_name(ret, uname, "AreaObj.AddByCoord")
                        created.append({"index": idx, "name": assigned, "section": prop})
                    except Exception as exc:
                        errors.append({"index": idx, "error": str(exc)})
                        if stop_on_error:
                            break

            return success_response(
                {"created_count": len(created), "error_count": len(errors), "created": created, "errors": errors},
                message=f"Batch added {len(created)} area(s) with {len(errors)} error(s).",
            )
        except Exception as exc:
            return error_response(str(exc))

    @mcp.tool(
        annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": True},
    )
    def etabs_batch_execute(
        operations: list[dict[str, Any]],
        stop_on_error: bool = True,
    ) -> str:
        """Execute multiple ETABS COM API calls sequentially in one MCP roundtrip.

        Args:
            operations: List of dicts with keys:
              - interface_path: Dot-separated path under SapModel ("" for SapModel itself).
              - method_name: COM method name.
              - arguments: Optional list of positional arguments.
            stop_on_error: Stop on first failure if True.
        """
        try:
            conn = get_connection()
            conn.ensure_connected()

            results: list[dict[str, Any]] = []
            error_count = 0
            with conn.locked():
                for idx, op in enumerate(operations):
                    iface_path = str(op.get("interface_path", ""))
                    method_name = str(op.get("method_name", ""))
                    args = op.get("arguments") or []
                    try:
                        obj = conn.get_interface(iface_path) if iface_path else conn.sap_model
                        method = getattr(obj, method_name, None)
                        if method is None:
                            raise AttributeError(f"Method '{method_name}' not found on '{iface_path or 'SapModel'}'")
                        ret = com_retry(method, *args)
                        results.append({"index": idx, "ok": True, "raw_return": to_python_list(ret)})
                    except Exception as exc:
                        error_count += 1
                        results.append({"index": idx, "ok": False, "error": str(exc)})
                        if stop_on_error:
                            break

            return success_response(
                {"executed": len(results), "error_count": error_count, "results": results},
                message=f"Executed {len(results)} operation(s) with {error_count} error(s).",
            )
        except Exception as exc:
            return error_response(str(exc))
