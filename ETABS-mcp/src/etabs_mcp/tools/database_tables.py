"""
Database Tables tools — powerful API for reading/writing all ETABS tables.

Tools:
  - etabs_get_available_tables
  - etabs_get_table_data
  - etabs_set_table_data
  - etabs_apply_table_edits
"""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from etabs_mcp.etabs_connection import get_connection
from etabs_mcp.helpers import (
    check_ret,
    com_retry,
    error_response,
    filter_records,
    paginate_records,
    read_table_rows,
    success_response,
    summarize_records,
    to_python_list,
)


def _infer_numeric_fields(fields: list[str], rows: list[dict[str, Any]]) -> list[str]:
    """Identify columns that hold numeric values based on sampled non-empty cells."""
    if not rows:
        return []
    sample = rows[: min(25, len(rows))]
    numeric: list[str] = []
    for col in fields:
        saw_value = False
        all_numeric = True
        for row in sample:
            val = row.get(col)
            if val is None or val == "":
                continue
            saw_value = True
            try:
                float(val)
            except (TypeError, ValueError):
                all_numeric = False
                break
        if saw_value and all_numeric:
            numeric.append(col)
    return numeric


def register(mcp: FastMCP) -> None:
    """Register database table tools on the MCP server."""

    @mcp.tool(
        annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    )
    def etabs_get_available_tables() -> str:
        """Get a list of all available database tables in the ETABS model.

        Returns:
            JSON array of table names and internal keys.
        """
        try:
            conn = get_connection()
            conn.ensure_connected()
            sm = conn.sap_model

            ret = com_retry(sm.DatabaseTables.GetAllTables, 0, [], [], [])
            if not isinstance(ret, tuple) or ret[0] != 0:
                return error_response("Failed to get available tables.")

            num = ret[1]
            table_names = to_python_list(ret[3])
            table_keys = to_python_list(ret[2])

            tables = [
                {"name": table_names[i], "key": table_keys[i]}
                for i in range(num)
            ]

            return success_response(tables, message=f"Found {num} tables.")
        except Exception as exc:
            return error_response(str(exc))

    @mcp.tool(
        annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    )
    def etabs_get_table_data(
        table_key: str,
        group_name: str = "",
        fields: list[str] | None = None,
        filters: dict[str, Any] | None = None,
        limit: int = 0,
        offset: int = 0,
        summary_only: bool = False,
    ) -> str:
        """Get the contents of a specific database table with optional filtering, pagination, and summary.

        Args:
            table_key: The internal key of the table (from get_available_tables).
            group_name: Optional group name to filter results (default "" means all).
            fields: Optional list of column keys to request from ETABS.
            filters: Optional dict of {column: expected_value_or_list} for server-side filtering.
            limit: Maximum number of rows to return (0 = all).
            offset: Number of leading rows to skip after filtering.
            summary_only: If True, return min/max/abs_max extremes of numeric columns instead of raw rows.

        Returns:
            JSON object containing table fields and row data (or extreme-value summary).
        """
        try:
            conn = get_connection()
            conn.ensure_connected()
            sm = conn.sap_model

            tbl = read_table_rows(
                sm,
                (table_key,),
                field_keys=fields,
                group_name=group_name,
            )
            if tbl is None:
                return error_response(f"Failed to get data for table '{table_key}'.")

            _, actual_fields, rows = tbl
            if not actual_fields or not rows:
                return success_response({"table_key": table_key, "fields": actual_fields, "rows": []}, message="Table is empty.")

            filtered = filter_records(rows, filters)
            if summary_only:
                num_cols = _infer_numeric_fields(actual_fields, filtered)
                summary = summarize_records(filtered, num_cols)
                return success_response(
                    {"table_key": table_key, "fields": actual_fields, "summary": summary},
                    message=f"Summarized {len(filtered)} matching row(s) from '{table_key}'.",
                )

            page, meta = paginate_records(filtered, limit=limit, offset=offset)
            return success_response(
                {"table_key": table_key, "fields": actual_fields, "rows": page},
                message=f"Retrieved {len(page)} of {len(filtered)} row(s) from '{table_key}'.",
                meta=meta if (limit > 0 or offset > 0 or filters) else None,
            )
        except Exception as exc:
            return error_response(str(exc))

    @mcp.tool(
        annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
    )
    def etabs_set_table_data(
        table_key: str,
        fields: list[str],
        data_rows: list[list[str]],
    ) -> str:
        """Set data in a specific database table (for interactive editing).

        Note: You must call etabs_apply_table_edits after setting data for it to take effect.
        """
        try:
            conn = get_connection()
            conn.ensure_connected()
            sm = conn.sap_model

            flat_data = []
            for row in data_rows:
                if len(row) != len(fields):
                    return error_response("All rows must have the same number of elements as 'fields'.")
                flat_data.extend(row)

            table_version = 0
            ret = com_retry(
                sm.DatabaseTables.SetTableForEditingArray,
                table_key,
                table_version,
                fields,
                len(data_rows),
                flat_data,
            )
            if isinstance(ret, tuple):
                check_ret(ret[0], "DatabaseTables.SetTableForEditingArray")
            else:
                check_ret(ret, "DatabaseTables.SetTableForEditingArray")

            return success_response(
                {"table_key": table_key, "rows_added": len(data_rows)},
                message="Table edits staged. Call etabs_apply_table_edits to apply.",
            )
        except Exception as exc:
            return error_response(str(exc))

    @mcp.tool(
        annotations={"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False},
    )
    def etabs_apply_table_edits() -> str:
        """Apply all pending database table edits to the model."""
        try:
            conn = get_connection()
            conn.ensure_connected()
            sm = conn.sap_model

            ret = com_retry(sm.DatabaseTables.ApplyEditedTables, False, 0, 0, 0, "")
            if not isinstance(ret, tuple) or ret[0] != 0:
                return error_response("Failed to apply table edits.")

            num_fatal = ret[1]
            num_error = ret[2]
            num_warn = ret[3]
            num_info = ret[4]
            import_log = ret[5]

            msg = "Table edits applied."
            if num_fatal > 0 or num_error > 0:
                msg = f"Table edits applied with {num_error} errors and {num_fatal} fatal errors."

            return success_response(
                {
                    "fatal_errors": num_fatal,
                    "errors": num_error,
                    "warnings": num_warn,
                    "info_messages": num_info,
                    "log_file": import_log,
                },
                message=msg,
            )
        except Exception as exc:
            return error_response(str(exc))
