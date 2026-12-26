"""AutoCAD MCP Pro – backend package."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .base import AutoCADBackend, BlockInfo, DrawingInfo, EntityInfo, LayerInfo
    from .com_backend import ComBackend
    from .ezdxf_backend import EzdxfBackend

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "AutoCADBackend": (".base", "AutoCADBackend"),
    "BlockInfo": (".base", "BlockInfo"),
    "DrawingInfo": (".base", "DrawingInfo"),
    "EntityInfo": (".base", "EntityInfo"),
    "LayerInfo": (".base", "LayerInfo"),
    "ComBackend": (".com_backend", "ComBackend"),
    "EzdxfBackend": (".ezdxf_backend", "EzdxfBackend"),
}

__all__ = [
    "AutoCADBackend",
    "EntityInfo",
    "LayerInfo",
    "BlockInfo",
    "DrawingInfo",
    "ComBackend",
    "EzdxfBackend",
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
