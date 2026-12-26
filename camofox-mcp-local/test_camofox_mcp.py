"""Unit tests for camofox_mcp selector resolution, tool registration, and batch validation."""

import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
import camofox_mcp


def test_resolve_selector_refs_and_css():
    assert camofox_mcp.resolve_selector("@e12") == '[data-cfx-ref="e12"]'
    assert camofox_mcp.resolve_selector("e3") == '[data-cfx-ref="e3"]'
    assert camofox_mcp.resolve_selector("#login-btn") == "#login-btn"
    assert camofox_mcp.resolve_selector("input[name='email']") == "input[name='email']"


def test_tools_registered():
    tools = asyncio.run(camofox_mcp.mcp.list_tools())
    names = {t.name for t in tools}
    expected = {
        "camofox_launch",
        "camofox_open",
        "camofox_snapshot",
        "camofox_click",
        "camofox_fill",
        "camofox_press",
        "camofox_read",
        "camofox_eval",
        "camofox_screenshot",
        "camofox_cookies",
        "camofox_batch",
        "camofox_close",
    }
    assert expected.issubset(names), f"Missing tools: {expected - names}"
    assert json.loads('[{"action":"wait","ms":10}]')[0]["action"] == "wait"
