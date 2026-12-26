"""
Shared helpers for the ETABS MCP server.

Provides:
  - COM call wrappers with error-code checking and transient COM busy retry
  - Fast compact JSON response formatting (orjson when available)
  - Fast array marshaling between Python lists and COM SAFEARRAY
  - Shared record filtering, pagination, and extreme-value summarization
  - DatabaseTables helper for single-call bulk queries
  - Unit, load-pattern, and item-type enumerations
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Callable, Sequence

try:
    import orjson  # type: ignore[import-not-found]
except ImportError:
    orjson = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

# Windows COM transient RPC error HRESULTs:
#   -2147418111 (0x80010001): RPC_E_CALL_REJECTED
#   -2147417846 (0x8001010A): RPC_E_SERVERCALL_RETRYLATER
TRANSIENT_COM_HRESULTS: frozenset[int] = frozenset({-2147418111, -2147417846})


# ────────────────────────────────────────────────────────────────────
#  COM call helpers
# ────────────────────────────────────────────────────────────────────

class ETABSError(Exception):
    """Raised when an ETABS API call returns a nonzero error code."""

    def __init__(self, method: str, ret: int, detail: str = ""):
        self.method = method
        self.ret = ret
        msg = f"ETABS API error in {method}(): returned code {ret}"
        if detail:
            msg += f" — {detail}"
        super().__init__(msg)


def check_ret(ret: int, method_name: str, *, detail: str = "") -> int:
    """Check a return value from an ETABS COM call.

    ETABS convention: 0 = success, nonzero = failure.
    """
    if ret != 0:
        raise ETABSError(method_name, ret, detail)
    return ret


def _extract_hresult(exc: Exception) -> int | None:
    """Extract numeric Windows HRESULT from a COM exception if available."""
    hresult = getattr(exc, "hresult", None)
    if isinstance(hresult, int):
        return hresult
    args = getattr(exc, "args", ())
    if args and isinstance(args[0], int):
        return args[0]
    return None


def com_retry(
    fn: Callable[..., Any],
    *args: Any,
    max_retries: int = 5,
    base_delay: float = 0.02,
    **kwargs: Any,
) -> Any:
    """Invoke a COM callable with exponential backoff on transient busy errors."""
    delay = base_delay
    for attempt in range(max_retries + 1):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            hr = _extract_hresult(exc)
            is_transient = hr in TRANSIENT_COM_HRESULTS or "RPC_E_CALL_REJECTED" in str(exc) or "RPC_E_SERVERCALL_RETRYLATER" in str(exc)
            if not is_transient or attempt >= max_retries:
                raise
            logger.warning(
                "Transient COM busy error (%s); retrying in %.3fs (attempt %d/%d)",
                hr,
                delay,
                attempt + 1,
                max_retries,
            )
            time.sleep(delay)
            delay *= 2


# ────────────────────────────────────────────────────────────────────
#  Response formatting
# ────────────────────────────────────────────────────────────────────

def _json_dumps(payload: dict[str, Any], *, compact: bool = True) -> str:
    """Serialize payload using orjson when available, falling back to stdlib json."""
    if orjson is not None:
        option = 0 if compact else orjson.OPT_INDENT_2
        return orjson.dumps(payload, default=str, option=option).decode("utf-8")
    if compact:
        return json.dumps(payload, separators=(",", ":"), default=str)
    return json.dumps(payload, indent=2, default=str)


def success_response(
    data: Any = None,
    message: str = "",
    *,
    compact: bool = True,
    meta: dict[str, Any] | None = None,
) -> str:
    """Format a successful tool response as JSON text."""
    payload: dict[str, Any] = {"status": "success"}
    if message:
        payload["message"] = message
    if meta:
        payload["meta"] = meta
    if data is not None:
        payload["data"] = data
    return _json_dumps(payload, compact=compact)


def error_response(error: str, suggestion: str = "", *, compact: bool = True) -> str:
    """Format an error tool response as JSON text."""
    payload: dict[str, Any] = {"status": "error", "error": error}
    if suggestion:
        payload["suggestion"] = suggestion
    return _json_dumps(payload, compact=compact)


# ────────────────────────────────────────────────────────────────────
#  Array marshaling
# ────────────────────────────────────────────────────────────────────

def to_python_list(com_array: Any) -> list:
    """Convert a COM SAFEARRAY (or tuple) to a plain Python list efficiently.

    Uses a C-level list() fast path for flat 1D sequences (the overwhelmingly
    common ETABS SAFEARRAY layout) and only recurses when nested iterables exist.
    """
    if com_array is None:
        return []
    if isinstance(com_array, list):
        if not com_array or not isinstance(com_array[0], (list, tuple)):
            return com_array
        return [to_python_list(x) if isinstance(x, (list, tuple)) else x for x in com_array]
    if isinstance(com_array, tuple):
        if not com_array:
            return []
        first = com_array[0]
        if not isinstance(first, (list, tuple)) and (isinstance(first, (str, bytes)) or not hasattr(first, "__iter__")):
            return list(com_array)
        return [to_python_list(x) if hasattr(x, "__iter__") and not isinstance(x, (str, bytes)) else x for x in com_array]
    if isinstance(com_array, (str, bytes)):
        return [com_array]
    try:
        seq = list(com_array)
    except TypeError:
        return [com_array]
    if not seq:
        return []
    first = seq[0]
    if not isinstance(first, (list, tuple)) and (isinstance(first, (str, bytes)) or not hasattr(first, "__iter__")):
        return seq
    return [to_python_list(x) if hasattr(x, "__iter__") and not isinstance(x, (str, bytes)) else x for x in seq]


def to_com_array(values: Sequence, element_type: str = "double") -> Any:
    """Build a COM-compatible array from a Python sequence."""
    type_map = {"double": float, "int": int, "str": str}
    cast_fn = type_map.get(element_type, float)
    return [cast_fn(v) for v in values]


# ────────────────────────────────────────────────────────────────────
#  Record filtering, pagination, summarization & bulk table reads
# ────────────────────────────────────────────────────────────────────

def filter_records(
    records: list[dict[str, Any]],
    filters: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Filter record dicts by exact value or list membership (case-insensitive for strings)."""
    if not filters:
        return records
    normalized: list[tuple[str, Any]] = []
    for key, expected in filters.items():
        if isinstance(expected, (list, tuple, set)):
            normalized.append((key, {str(v).strip().lower() for v in expected}))
        elif isinstance(expected, str):
            normalized.append((key, expected.strip().lower()))
        else:
            normalized.append((key, expected))

    out: list[dict[str, Any]] = []
    for rec in records:
        matched = True
        for key, target in normalized:
            val = rec.get(key)
            if isinstance(target, set):
                if str(val).strip().lower() not in target:
                    matched = False
                    break
            elif isinstance(target, str):
                if str(val).strip().lower() != target:
                    matched = False
                    break
            else:
                if val != target:
                    matched = False
                    break
        if matched:
            out.append(rec)
    return out


def paginate_records(
    records: list[Any],
    *,
    limit: int = 0,
    offset: int = 0,
) -> tuple[list[Any], dict[str, Any]]:
    """Slice records by offset/limit and return pagination metadata."""
    total = len(records)
    start = max(0, offset)
    if limit > 0:
        sliced = records[start:start + limit]
    elif start > 0:
        sliced = records[start:]
    else:
        sliced = records
    meta = {
        "total_records": total,
        "returned_records": len(sliced),
        "offset": start,
        "limit": limit if limit > 0 else None,
        "truncated": (start + len(sliced)) < total,
    }
    return sliced, meta


def summarize_records(
    records: list[dict[str, Any]],
    numeric_fields: Sequence[str],
) -> dict[str, Any]:
    """Compute min, max, and abs_max envelopes across records with controlling context."""
    summary: dict[str, Any] = {"total_records": len(records), "extremes": {}}
    if not records:
        return summary

    def _ctx(rec: dict[str, Any]) -> dict[str, Any]:
        ctx: dict[str, Any] = {}
        for k in ("object", "story", "Story", "load_case", "OutputCase", "station", "Frame", "UniqueName"):
            if k in rec and rec[k] is not None:
                ctx[k] = rec[k]
        return ctx

    for field_name in numeric_fields:
        min_val: float | None = None
        max_val: float | None = None
        abs_val: float | None = None
        min_ctx: dict[str, Any] = {}
        max_ctx: dict[str, Any] = {}
        abs_ctx: dict[str, Any] = {}

        for rec in records:
            raw = rec.get(field_name)
            if raw is None or raw == "":
                continue
            try:
                val = float(raw)
            except (TypeError, ValueError):
                continue

            if min_val is None or val < min_val:
                min_val = val
                min_ctx = _ctx(rec)
            if max_val is None or val > max_val:
                max_val = val
                max_ctx = _ctx(rec)
            if abs_val is None or abs(val) > abs(abs_val):
                abs_val = val
                abs_ctx = _ctx(rec)

        if min_val is not None:
            summary["extremes"][field_name] = {
                "min": min_val,
                "min_at": min_ctx,
                "max": max_val,
                "max_at": max_ctx,
                "abs_max": abs_val,
                "abs_max_at": abs_ctx,
            }
    return summary


def read_table_rows(
    sm: Any,
    candidate_keys: Sequence[str],
    field_keys: list[str] | None = None,
    group_name: str = "",
) -> tuple[str, list[str], list[dict[str, Any]]] | None:
    """Read an ETABS database table in a single COM call, trying candidate table keys.

    Returns (matched_table_key, fields, rows) or None if no candidate table is available.
    """
    requested_fields = field_keys or []
    db = getattr(sm, "DatabaseTables", None)
    if db is None:
        return None

    for key in candidate_keys:
        try:
            ret = com_retry(
                db.GetTableForDisplayArray,
                key,
                requested_fields,
                group_name,
                0,
                [],
                0,
                [],
            )
        except Exception:
            continue

        if not isinstance(ret, tuple) or ret[0] != 0 or len(ret) < 7:
            continue

        fields = to_python_list(ret[4])
        num_records = int(ret[5] or 0)
        data = to_python_list(ret[6])
        num_fields = len(fields)
        if num_fields == 0:
            continue
        if num_records == 0:
            return key, fields, []

        rows: list[dict[str, Any]] = []
        data_len = len(data)
        for i in range(num_records):
            start = i * num_fields
            end = start + num_fields
            if end <= data_len:
                rows.append(dict(zip(fields, data[start:end])))
            else:
                rows.append({
                    fields[j]: data[start + j] if (start + j) < data_len else None
                    for j in range(num_fields)
                })
        return key, fields, rows

    return None


# ────────────────────────────────────────────────────────────────────
#  Unit enumerations
# ────────────────────────────────────────────────────────────────────

UNITS = {
    "lb_in_F":   1,
    "lb_ft_F":   2,
    "kip_in_F":  3,
    "kip_ft_F":  4,
    "kN_mm_C":   5,
    "kN_m_C":    6,
    "kgf_mm_C":  7,
    "kgf_m_C":   8,
    "N_mm_C":    9,
    "N_m_C":    10,
    "Ton_mm_C": 11,
    "Ton_m_C":  12,
    "kN_cm_C":  13,
    "kgf_cm_C": 14,
    "N_cm_C":   15,
    "Ton_cm_C": 16,
}

UNITS_REVERSE = {v: k for k, v in UNITS.items()}


# ────────────────────────────────────────────────────────────────────
#  Load pattern type enumerations
# ────────────────────────────────────────────────────────────────────

LOAD_PATTERN_TYPES = {
    "Dead":            1,
    "SuperDead":       2,
    "Live":            3,
    "ReduceLive":      4,
    "Quake":           5,
    "Wind":            6,
    "Snow":            7,
    "Other":           8,
    "Move":            9,
    "Temperature":    10,
    "RoofLive":       11,
    "Notional":       12,
    "PatternLive":    13,
    "Wave":           14,
    "Braking":        15,
    "Centrifugal":    16,
    "Friction":       17,
    "Ice":            18,
    "WindOnLiveLoad": 19,
    "HorizPress":     20,
    "VertPress":      21,
    "Proof":          22,
    "Rain":           23,
    "Dust":           24,
    "Special":        25,
}


# ────────────────────────────────────────────────────────────────────
#  Item type enumerations
# ────────────────────────────────────────────────────────────────────

ITEM_TYPE = {
    "Object":          0,
    "Group":           1,
    "SelectedObjects": 2,
}


# ────────────────────────────────────────────────────────────────────
#  Safe COM method invocation
# ────────────────────────────────────────────────────────────────────

def safe_call(obj: Any, method_name: str, *args: Any, **kwargs: Any) -> Any:
    """Call a COM method by name with transient COM busy retry and error wrapping."""
    method = getattr(obj, method_name, None)
    if method is None:
        raise AttributeError(
            f"Interface has no method '{method_name}'. "
            f"Available: {[m for m in dir(obj) if not m.startswith('_')]}"
        )
    try:
        return com_retry(method, *args, **kwargs)
    except Exception as exc:
        raise ETABSError(method_name, -1, str(exc)) from exc
