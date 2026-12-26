"""
Model Geometry tools — creating and querying structural geometry.

Tools:
  - etabs_add_point
  - etabs_add_frame
  - etabs_add_area
  - etabs_get_all_points
  - etabs_get_all_frames
  - etabs_get_all_areas
  - etabs_delete_object
"""

from __future__ import annotations

from typing import Any, Optional

from mcp.server.fastmcp import FastMCP

from etabs_mcp.etabs_connection import get_connection
from etabs_mcp.helpers import (
    check_ret,
    com_retry,
    error_response,
    paginate_records,
    read_table_rows,
    success_response,
    to_python_list,
)


def _pick_field(row: dict, *candidates: str, default: Any = None) -> Any:
    """Return the first present non-empty field from candidate column names."""
    for key in candidates:
        if key in row and row[key] not in (None, ""):
            return row[key]
    return default


def _to_float(val: Any, default: float = 0.0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def register(mcp: FastMCP) -> None:
    """Register model-geometry tools on the MCP server."""

    @mcp.tool(
        annotations={
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": False,
        },
    )
    def etabs_add_point(
        x: float,
        y: float,
        z: float,
        name: str = "",
        csys: str = "Global",
    ) -> str:
        """Add a point (joint) object at the specified coordinates.

        Args:
            x: X coordinate in current units.
            y: Y coordinate in current units.
            z: Z coordinate in current units.
            name: Optional user-defined name. ETABS assigns a default if blank.
            csys: Coordinate system name (default "Global").

        Returns:
            JSON with the assigned point name.
        """
        try:
            conn = get_connection()
            conn.ensure_connected()

            result_name = ""
            ret = conn.sap_model.PointObj.AddCartesian(
                x, y, z, result_name, name, csys
            )
            # The return is (ret_code, name)
            if isinstance(ret, tuple):
                check_ret(ret[0], "PointObj.AddCartesian")
                result_name = ret[1] if len(ret) > 1 else name
            else:
                check_ret(ret, "PointObj.AddCartesian")
                result_name = name

            return success_response(
                {"name": result_name, "x": x, "y": y, "z": z},
                message=f"Point '{result_name}' added at ({x}, {y}, {z}).",
            )
        except Exception as exc:
            return error_response(str(exc))

    @mcp.tool(
        annotations={
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": False,
        },
    )
    def etabs_add_frame(
        x1: float, y1: float, z1: float,
        x2: float, y2: float, z2: float,
        prop_name: str = "Default",
        name: str = "",
        csys: str = "Global",
    ) -> str:
        """Add a frame object (beam, column, brace) between two points by coordinates.

        Args:
            x1: X coordinate of start point.
            y1: Y coordinate of start point.
            z1: Z coordinate of start point.
            x2: X coordinate of end point.
            y2: Y coordinate of end point.
            z2: Z coordinate of end point.
            prop_name: Frame section property name. Use "Default" for auto-assigned.
            name: Optional user-defined name for the frame.
            csys: Coordinate system name (default "Global").

        Returns:
            JSON with the assigned frame name.
        """
        try:
            conn = get_connection()
            conn.ensure_connected()

            result_name = ""
            ret = conn.sap_model.FrameObj.AddByCoord(
                x1, y1, z1, x2, y2, z2,
                result_name, prop_name, name, csys,
            )
            if isinstance(ret, tuple):
                check_ret(ret[0], "FrameObj.AddByCoord")
                result_name = ret[1] if len(ret) > 1 else name
            else:
                check_ret(ret, "FrameObj.AddByCoord")
                result_name = name

            return success_response(
                {
                    "name": result_name,
                    "start": {"x": x1, "y": y1, "z": z1},
                    "end": {"x": x2, "y": y2, "z": z2},
                    "section": prop_name,
                },
                message=f"Frame '{result_name}' added.",
            )
        except Exception as exc:
            return error_response(str(exc))

    @mcp.tool(
        annotations={
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": False,
        },
    )
    def etabs_add_area(
        x_coords: list[float],
        y_coords: list[float],
        z_coords: list[float],
        prop_name: str = "Default",
        name: str = "",
        csys: str = "Global",
    ) -> str:
        """Add an area object (slab, wall, deck) defined by corner coordinates.

        The coordinates should be ordered clockwise or counter-clockwise.
        Must have at least 3 points.

        Args:
            x_coords: List of X coordinates for each corner.
            y_coords: List of Y coordinates for each corner.
            z_coords: List of Z coordinates for each corner.
            prop_name: Area section property name. Use "Default" for auto-assigned.
            name: Optional user-defined name for the area.
            csys: Coordinate system name (default "Global").

        Returns:
            JSON with the assigned area name.
        """
        try:
            conn = get_connection()
            conn.ensure_connected()

            num_points = len(x_coords)
            if num_points < 3:
                return error_response(
                    "At least 3 corner points are required.",
                    suggestion="Provide x_coords, y_coords, z_coords with 3+ values each.",
                )
            if len(y_coords) != num_points or len(z_coords) != num_points:
                return error_response(
                    "x_coords, y_coords, and z_coords must have the same length.",
                )

            result_name = ""
            ret = conn.sap_model.AreaObj.AddByCoord(
                num_points, x_coords, y_coords, z_coords,
                result_name, prop_name, name, csys,
            )
            if isinstance(ret, tuple):
                check_ret(ret[0], "AreaObj.AddByCoord")
                result_name = ret[1] if len(ret) > 1 else name
            else:
                check_ret(ret, "AreaObj.AddByCoord")
                result_name = name

            return success_response(
                {"name": result_name, "num_points": num_points, "section": prop_name},
                message=f"Area '{result_name}' added with {num_points} corners.",
            )
        except Exception as exc:
            return error_response(str(exc))

    @mcp.tool(
        annotations={
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    )
    def etabs_get_all_points(limit: int = 0, offset: int = 0) -> str:
        """Get point/joint objects in the model with their coordinates.

        Uses a single DatabaseTables query when available (eliminating N+1 COM calls),
        falling back to per-point COM API calls if needed.

        Args:
            limit: Maximum records to return (0 = all).
            offset: Number of leading records to skip.

        Returns:
            JSON array of points, each with name, x, y, z coordinates.
        """
        try:
            conn = get_connection()
            conn.ensure_connected()
            sm = conn.sap_model

            points: list[dict] | None = None
            tbl = read_table_rows(
                sm,
                ("Joint Coordinates", "Point Object Connectivity"),
            )
            if tbl is not None:
                _, _, rows = tbl
                points = []
                for row in rows:
                    pt_name = _pick_field(row, "UniqueName", "Point", "Name")
                    if pt_name is None:
                        continue
                    points.append({
                        "name": str(pt_name),
                        "x": _to_float(_pick_field(row, "XorR", "X", default=0.0)),
                        "y": _to_float(_pick_field(row, "Y", default=0.0)),
                        "z": _to_float(_pick_field(row, "Z", default=0.0)),
                    })

            if points is None:
                ret = com_retry(sm.PointObj.GetNameList, 0, [])
                if not isinstance(ret, tuple):
                    return success_response([], message="No points found.")
                names = to_python_list(ret[2]) if len(ret) > 2 else []
                sliced_names, meta = paginate_records(names, limit=limit, offset=offset)
                points = []
                for name in sliced_names:
                    x, y, z = 0.0, 0.0, 0.0
                    coord_ret = com_retry(sm.PointObj.GetCoordCartesian, name, x, y, z)
                    if isinstance(coord_ret, tuple) and coord_ret[0] == 0:
                        x, y, z = coord_ret[1], coord_ret[2], coord_ret[3]
                    points.append({"name": name, "x": x, "y": y, "z": z})
                return success_response(
                    points,
                    message=f"Found {meta['total_records']} point(s); returned {len(points)}.",
                    meta=meta if (limit > 0 or offset > 0) else None,
                )

            page, meta = paginate_records(points, limit=limit, offset=offset)
            return success_response(
                page,
                message=f"Found {meta['total_records']} point(s); returned {len(page)}.",
                meta=meta if (limit > 0 or offset > 0) else None,
            )
        except Exception as exc:
            return error_response(str(exc))

    @mcp.tool(
        annotations={
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    )
    def etabs_get_all_frames(limit: int = 0, offset: int = 0) -> str:
        """Get frame objects in the model with connectivity and section info.

        Uses DatabaseTables bulk query (1-2 COM calls) when available,
        falling back to per-frame COM API calls if needed.

        Args:
            limit: Maximum records to return (0 = all).
            offset: Number of leading records to skip.

        Returns:
            JSON array of frames, each with name, start point, end point, section name.
        """
        try:
            conn = get_connection()
            conn.ensure_connected()
            sm = conn.sap_model

            frames: list[dict] | None = None
            tbl = read_table_rows(
                sm,
                ("Frame Object Connectivity", "Connectivity - Frame"),
            )
            if tbl is not None:
                _, fields, rows = tbl
                has_sect = any(f in fields for f in ("AnalysisSect", "AnalSect", "DesignSect", "Section"))
                sect_map: dict[str, str] = {}
                if not has_sect and rows:
                    sec_tbl = read_table_rows(sm, ("Frame Section Assignments",))
                    if sec_tbl is not None:
                        for srow in sec_tbl[2]:
                            uname = _pick_field(srow, "UniqueName", "Frame", "Name")
                            sval = _pick_field(srow, "AnalSect", "AnalysisSect", "DesignSect", "Section")
                            if uname is not None and sval is not None:
                                sect_map[str(uname)] = str(sval)

                frames = []
                for row in rows:
                    fname = _pick_field(row, "UniqueName", "Frame", "Name")
                    if fname is None:
                        continue
                    fname_s = str(fname)
                    info: dict = {"name": fname_s}
                    pt_i = _pick_field(row, "UniquePtI", "PointI", "JointI")
                    pt_j = _pick_field(row, "UniquePtJ", "PointJ", "JointJ")
                    if pt_i is not None:
                        info["point_i"] = str(pt_i)
                    if pt_j is not None:
                        info["point_j"] = str(pt_j)
                    sect = _pick_field(row, "AnalysisSect", "AnalSect", "DesignSect", "Section") or sect_map.get(fname_s)
                    if sect is not None:
                        info["section"] = str(sect)
                    frames.append(info)

            if frames is None:
                ret = com_retry(sm.FrameObj.GetNameList, 0, [])
                if not isinstance(ret, tuple):
                    return success_response([], message="No frames found.")
                names = to_python_list(ret[2]) if len(ret) > 2 else []
                sliced_names, meta = paginate_records(names, limit=limit, offset=offset)
                frames = []
                for name in sliced_names:
                    frame_info = {"name": name}
                    try:
                        pts_ret = com_retry(sm.FrameObj.GetPoints, name, "", "")
                        if isinstance(pts_ret, tuple) and pts_ret[0] == 0:
                            frame_info["point_i"] = pts_ret[1]
                            frame_info["point_j"] = pts_ret[2]
                    except Exception:
                        pass
                    try:
                        sec_ret = com_retry(sm.FrameObj.GetSection, name, "", "")
                        if isinstance(sec_ret, tuple) and sec_ret[0] == 0:
                            frame_info["section"] = sec_ret[1]
                    except Exception:
                        pass
                    frames.append(frame_info)
                return success_response(
                    frames,
                    message=f"Found {meta['total_records']} frame(s); returned {len(frames)}.",
                    meta=meta if (limit > 0 or offset > 0) else None,
                )

            page, meta = paginate_records(frames, limit=limit, offset=offset)
            return success_response(
                page,
                message=f"Found {meta['total_records']} frame(s); returned {len(page)}.",
                meta=meta if (limit > 0 or offset > 0) else None,
            )
        except Exception as exc:
            return error_response(str(exc))

    @mcp.tool(
        annotations={
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    )
    def etabs_get_all_areas(limit: int = 0, offset: int = 0) -> str:
        """Get area objects in the model with connectivity and section info.

        Uses DatabaseTables bulk query (1-2 COM calls) when available,
        falling back to per-area COM API calls if needed.

        Args:
            limit: Maximum records to return (0 = all).
            offset: Number of leading records to skip.

        Returns:
            JSON array of areas, each with name, number of points, point names, section.
        """
        try:
            conn = get_connection()
            conn.ensure_connected()
            sm = conn.sap_model

            areas: list[dict] | None = None
            tbl = read_table_rows(
                sm,
                ("Area Object Connectivity", "Connectivity - Area"),
            )
            if tbl is not None:
                _, fields, rows = tbl
                has_sect = any(f in fields for f in ("PropName", "DesignSect", "AnalysisSect", "Section"))
                sect_map: dict[str, str] = {}
                if not has_sect and rows:
                    sec_tbl = read_table_rows(sm, ("Area Section Assignments",))
                    if sec_tbl is not None:
                        for srow in sec_tbl[2]:
                            uname = _pick_field(srow, "UniqueName", "Area", "Name")
                            sval = _pick_field(srow, "PropName", "DesignSect", "AnalysisSect", "Section")
                            if uname is not None and sval is not None:
                                sect_map[str(uname)] = str(sval)

                areas = []
                for row in rows:
                    aname = _pick_field(row, "UniqueName", "Area", "Name")
                    if aname is None:
                        continue
                    aname_s = str(aname)
                    info: dict = {"name": aname_s}
                    joints_raw = _pick_field(row, "Joints", "UniquePts")
                    if joints_raw is not None:
                        pts = [p for p in str(joints_raw).split(";") if p]
                        info["num_points"] = len(pts)
                        info["points"] = pts
                    else:
                        npts = _pick_field(row, "NumJoints")
                        if npts is not None:
                            info["num_points"] = int(npts)
                    sect = _pick_field(row, "PropName", "DesignSect", "AnalysisSect", "Section") or sect_map.get(aname_s)
                    if sect is not None:
                        info["section"] = str(sect)
                    areas.append(info)

            if areas is None:
                ret = com_retry(sm.AreaObj.GetNameList, 0, [])
                if not isinstance(ret, tuple):
                    return success_response([], message="No areas found.")
                names = to_python_list(ret[2]) if len(ret) > 2 else []
                sliced_names, meta = paginate_records(names, limit=limit, offset=offset)
                areas = []
                for name in sliced_names:
                    area_info = {"name": name}
                    try:
                        pts_ret = com_retry(sm.AreaObj.GetPoints, name, 0, [])
                        if isinstance(pts_ret, tuple) and pts_ret[0] == 0:
                            area_info["num_points"] = pts_ret[1]
                            area_info["points"] = to_python_list(pts_ret[2])
                    except Exception:
                        pass
                    try:
                        sec_ret = com_retry(sm.AreaObj.GetProperty, name, "")
                        if isinstance(sec_ret, tuple) and sec_ret[0] == 0:
                            area_info["section"] = sec_ret[1]
                    except Exception:
                        pass
                    areas.append(area_info)
                return success_response(
                    areas,
                    message=f"Found {meta['total_records']} area(s); returned {len(areas)}.",
                    meta=meta if (limit > 0 or offset > 0) else None,
                )

            page, meta = paginate_records(areas, limit=limit, offset=offset)
            return success_response(
                page,
                message=f"Found {meta['total_records']} area(s); returned {len(page)}.",
                meta=meta if (limit > 0 or offset > 0) else None,
            )
        except Exception as exc:
            return error_response(str(exc))

    @mcp.tool(
        annotations={
            "readOnlyHint": False,
            "destructiveHint": True,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    )
    def etabs_delete_object(
        object_type: str,
        name: str,
    ) -> str:
        """Delete a named object from the model.

        Args:
            object_type: Type of object — "point", "frame", "area", or "link".
            name: Name of the object to delete.

        Returns:
            Success confirmation.
        """
        try:
            conn = get_connection()
            conn.ensure_connected()
            sm = conn.sap_model

            type_map = {
                "point": sm.PointObj,
                "frame": sm.FrameObj,
                "area": sm.AreaObj,
                "link": sm.LinkObj,
            }
            obj_interface = type_map.get(object_type.lower())
            if obj_interface is None:
                return error_response(
                    f"Unknown object type '{object_type}'.",
                    suggestion="Use one of: point, frame, area, link.",
                )

            ret = obj_interface.Delete(name)
            if isinstance(ret, tuple):
                check_ret(ret[0], f"{object_type}.Delete")
            else:
                check_ret(ret, f"{object_type}.Delete")

            return success_response(
                {"type": object_type, "name": name},
                message=f"Deleted {object_type} '{name}'.",
            )
        except Exception as exc:
            return error_response(str(exc))
