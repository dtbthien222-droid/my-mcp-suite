"""Persistent, token-lean Camoufox anti-detect browser MCP server.

Keeps a single Camoufox browser instance warm across MCP tool calls (lazy-started
on first use so idle MCP startup takes <200ms and consumes 0 MB until needed).
Exposes compact @eN interactive snapshots, direct CSS/ref actions, and a batch
runner so agents execute multi-step flows in one tool call.
"""

from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

mcp = FastMCP(
    "camofox",
    instructions=(
        "Persistent anti-detect Firefox (Camoufox) browser automation server. "
        "Start by calling camofox_open(url), then use camofox_snapshot() to get "
        "compact @e1/@e2 element refs, camofox_click / camofox_fill / camofox_read, "
        "or camofox_batch() to run multiple steps in a single call."
    ),
)

_SNAPSHOT_JS = r"""(maxItems) => {
    const old = document.querySelectorAll('[data-cfx-ref]');
    for (const el of old) el.removeAttribute('data-cfx-ref');

    const selector = 'a[href], button, input, select, textarea, [role="button"], [role="link"], [role="textbox"], [role="checkbox"], [role="combobox"], [tabindex]:not([tabindex="-1"])';
    const nodes = Array.from(document.querySelectorAll(selector));
    const items = [];
    let idx = 1;

    for (const el of nodes) {
        if (items.length >= maxItems) break;
        const rect = el.getBoundingClientRect();
        const style = window.getComputedStyle(el);
        if (rect.width <= 0 || rect.height <= 0 || style.visibility === 'hidden' || style.display === 'none') {
            continue;
        }
        const ref = 'e' + idx++;
        el.setAttribute('data-cfx-ref', ref);

        const tag = el.tagName.toLowerCase();
        const type = el.getAttribute('type') || '';
        const role = el.getAttribute('role') || '';
        const label = (
            el.getAttribute('aria-label') ||
            el.getAttribute('placeholder') ||
            el.innerText ||
            el.value ||
            el.getAttribute('title') ||
            ''
        ).replace(/\s+/g, ' ').trim().slice(0, 80);

        const kind = type ? `${tag}:${type}` : (role ? `${tag}[${role}]` : tag);
        items.push(`@${ref} [${kind}] ${JSON.stringify(label)}`);
    }

    return {
        url: location.href,
        title: document.title,
        count: items.length,
        elements: items
    };
}"""


def resolve_selector(target: str) -> str:
    """Convert '@e12' or 'e12' ref tokens into '[data-cfx-ref="e12"]', keeping CSS selectors intact."""
    cleaned = target.strip()
    if cleaned.startswith("@") and len(cleaned) > 1 and cleaned[1] == "e" and cleaned[2:].isdigit():
        return f'[data-cfx-ref="{cleaned[1:]}"]'
    if cleaned.startswith("e") and len(cleaned) > 1 and cleaned[1:].isdigit():
        return f'[data-cfx-ref="{cleaned}"]'
    return cleaned


@dataclass
class BrowserState:
    camoufox_cm: Any = None
    browser_or_ctx: Any = None
    is_persistent_ctx: bool = False
    pages: dict[str, Any] = field(default_factory=dict)
    active_tab: str = "tab1"
    launch_cfg: dict[str, Any] = field(
        default_factory=lambda: {
            "headless": True,
            "enable_cache": True,
            "block_images": False,
        }
    )
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def ensure_browser(self, overrides: dict[str, Any] | None = None) -> Any:
        if overrides:
            self.launch_cfg.update({k: v for k, v in overrides.items() if v is not None})

        if self.browser_or_ctx is not None:
            # Verify browser connection is still alive; recover cleanly if crashed/closed
            is_connected = getattr(self.browser_or_ctx, "is_connected", None)
            if callable(is_connected):
                try:
                    if not is_connected():
                        await self.shutdown()
                except Exception:
                    await self.shutdown()
            if self.browser_or_ctx is not None:
                return self.browser_or_ctx

        from camoufox.async_api import AsyncCamoufox

        opts = dict(self.launch_cfg)
        user_data_dir = opts.pop("user_data_dir", None)
        if user_data_dir:
            opts["persistent_context"] = True
            opts["user_data_dir"] = str(Path(user_data_dir).expanduser())
            self.is_persistent_ctx = True
        else:
            self.is_persistent_ctx = False

        self.camoufox_cm = AsyncCamoufox(**opts)
        self.browser_or_ctx = await self.camoufox_cm.__aenter__()
        return self.browser_or_ctx

    async def get_page(self, tab_id: str = "") -> tuple[str, Any]:
        tid = tab_id.strip() or self.active_tab or "tab1"
        page = self.pages.get(tid)
        if page is not None and not page.is_closed():
            self.active_tab = tid
            return tid, page

        handle = await self.ensure_browser()
        try:
            if self.is_persistent_ctx:
                existing = getattr(handle, "pages", [])
                if tid == "tab1" and existing and not existing[0].is_closed() and "tab1" not in self.pages:
                    page = existing[0]
                else:
                    page = await handle.new_page()
            else:
                page = await handle.new_page()
        except Exception:
            # Browser/context closed unexpectedly; restart once and retry
            await self.shutdown()
            handle = await self.ensure_browser()
            page = await handle.new_page()

        self.pages[tid] = page
        self.active_tab = tid
        return tid, page

    async def shutdown(self) -> None:
        self.pages.clear()
        if self.camoufox_cm is not None:
            try:
                await self.camoufox_cm.__aexit__(None, None, None)
            finally:
                self.camoufox_cm = None
                self.browser_or_ctx = None
                self.is_persistent_ctx = False


_state = BrowserState()


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


@mcp.tool()
async def camofox_launch(
    headless: bool = True,
    block_images: bool = False,
    user_data_dir: str = "",
    proxy_server: str = "",
    locale: str = "",
    os_name: str = "windows",
) -> str:
    """Configure and start (or restart) the persistent Camoufox browser instance."""
    async with _state.lock:
        await _state.shutdown()
        cfg: dict[str, Any] = {
            "headless": headless,
            "enable_cache": True,
            "block_images": block_images,
            "os": os_name or "windows",
        }
        if user_data_dir.strip():
            cfg["user_data_dir"] = user_data_dir.strip()
        if proxy_server.strip():
            cfg["proxy"] = {"server": proxy_server.strip()}
        if locale.strip():
            cfg["locale"] = locale.strip()

        await _state.ensure_browser(cfg)
        tid, page = await _state.get_page("tab1")
        return _json({"status": "launched", "tab_id": tid, "headless": headless, "url": page.url})


@mcp.tool()
async def camofox_open(
    url: str,
    tab_id: str = "",
    wait_until: str = "domcontentloaded",
    timeout_ms: int = 30000,
) -> str:
    """Navigate a persistent tab to `url` without cold-starting a new browser."""
    async with _state.lock:
        tid, page = await _state.get_page(tab_id)
        resp = await page.goto(url, wait_until=wait_until, timeout=timeout_ms)
        return _json({
            "tab_id": tid,
            "url": page.url,
            "title": await page.title(),
            "status": resp.status if resp else None,
        })


@mcp.tool()
async def camofox_snapshot(tab_id: str = "", max_items: int = 120) -> str:
    """Capture a compact @e1/@e2 interactive element tree for the active or named tab."""
    async with _state.lock:
        tid, page = await _state.get_page(tab_id)
        data = await page.evaluate(_SNAPSHOT_JS, max_items)
        data["tab_id"] = tid
        return _json(data)


@mcp.tool()
async def camofox_click(target: str, tab_id: str = "", timeout_ms: int = 10000) -> str:
    """Click an @eN element ref from camofox_snapshot or a CSS selector."""
    async with _state.lock:
        tid, page = await _state.get_page(tab_id)
        sel = resolve_selector(target)
        await page.locator(sel).first.click(timeout=timeout_ms)
        return _json({"tab_id": tid, "clicked": target, "url": page.url})


@mcp.tool()
async def camofox_fill(
    target: str,
    text: str,
    tab_id: str = "",
    press_enter: bool = False,
    timeout_ms: int = 10000,
) -> str:
    """Fill text into an @eN element ref or CSS selector."""
    async with _state.lock:
        tid, page = await _state.get_page(tab_id)
        sel = resolve_selector(target)
        loc = page.locator(sel).first
        await loc.fill(text, timeout=timeout_ms)
        if press_enter:
            await loc.press("Enter")
        return _json({"tab_id": tid, "filled": target, "length": len(text)})


@mcp.tool()
async def camofox_press(key: str, tab_id: str = "") -> str:
    """Press a keyboard key or shortcut (e.g. 'Enter', 'Tab', 'Escape', 'Control+a')."""
    async with _state.lock:
        tid, page = await _state.get_page(tab_id)
        await page.keyboard.press(key)
        return _json({"tab_id": tid, "pressed": key})


@mcp.tool()
async def camofox_read(tab_id: str = "", selector: str = "body", max_chars: int = 12000) -> str:
    """Read clean visible text from the page or a matching CSS selector."""
    async with _state.lock:
        tid, page = await _state.get_page(tab_id)
        sel = resolve_selector(selector) if selector.strip() else "body"
        text = await page.locator(sel).first.inner_text()
        truncated = len(text) > max_chars
        return _json({
            "tab_id": tid,
            "url": page.url,
            "title": await page.title(),
            "truncated": truncated,
            "text": text[:max_chars],
        })


@mcp.tool()
async def camofox_eval(script: str, tab_id: str = "") -> str:
    """Evaluate JavaScript expression/function in the page context."""
    async with _state.lock:
        tid, page = await _state.get_page(tab_id)
        result = await page.evaluate(script)
        return _json({"tab_id": tid, "result": result})


@mcp.tool()
async def camofox_screenshot(output_path: str, full_page: bool = False, tab_id: str = "") -> str:
    """Save a PNG screenshot of the tab to `output_path`."""
    async with _state.lock:
        tid, page = await _state.get_page(tab_id)
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        await page.screenshot(path=str(out), full_page=full_page)
        return _json({"tab_id": tid, "path": str(out), "bytes": out.stat().st_size})


@mcp.tool()
async def camofox_cookies(action: str = "get", tab_id: str = "") -> str:
    """Get or clear browser cookies for the active context."""
    async with _state.lock:
        _, page = await _state.get_page(tab_id)
        ctx = page.context
        if action.lower() == "clear":
            await ctx.clear_cookies()
            return _json({"status": "cleared"})
        cookies = await ctx.cookies()
        return _json({"count": len(cookies), "cookies": cookies})


@mcp.tool()
async def camofox_batch(steps_json: str, tab_id: str = "") -> str:
    """Run multiple browser actions in a single MCP round-trip.

    steps_json: JSON list of objects with `action` in:
      - {"action": "open", "url": "..."}
      - {"action": "wait", "ms": 500}
      - {"action": "wait_selector", "target": "..."}
      - {"action": "click", "target": "@e1"}
      - {"action": "fill", "target": "@e2", "text": "...", "press_enter": true}
      - {"action": "press", "key": "Enter"}
      - {"action": "eval", "script": "document.title"}
      - {"action": "read", "selector": "body", "max_chars": 8000}
      - {"action": "snapshot", "max_items": 100}
    """
    steps = json.loads(steps_json)
    if not isinstance(steps, list):
        raise ValueError("steps_json must decode to a JSON list")

    results = []
    async with _state.lock:
        tid, page = await _state.get_page(tab_id)
        for idx, step in enumerate(steps):
            act = str(step.get("action", "")).lower()
            if act == "open":
                resp = await page.goto(step["url"], wait_until=step.get("wait_until", "domcontentloaded"))
                results.append({"step": idx, "action": act, "status": resp.status if resp else None, "url": page.url})
            elif act == "wait":
                await page.wait_for_timeout(int(step.get("ms", 500)))
                results.append({"step": idx, "action": act, "ok": True})
            elif act == "wait_selector":
                sel = resolve_selector(step["target"])
                await page.locator(sel).first.wait_for(timeout=int(step.get("timeout_ms", 10000)))
                results.append({"step": idx, "action": act, "ok": True})
            elif act == "click":
                sel = resolve_selector(step["target"])
                await page.locator(sel).first.click(timeout=int(step.get("timeout_ms", 10000)))
                results.append({"step": idx, "action": act, "target": step["target"]})
            elif act == "fill":
                sel = resolve_selector(step["target"])
                loc = page.locator(sel).first
                await loc.fill(step["text"], timeout=int(step.get("timeout_ms", 10000)))
                if step.get("press_enter"):
                    await loc.press("Enter")
                results.append({"step": idx, "action": act, "target": step["target"]})
            elif act == "press":
                await page.keyboard.press(step["key"])
                results.append({"step": idx, "action": act, "key": step["key"]})
            elif act == "eval":
                val = await page.evaluate(step["script"])
                results.append({"step": idx, "action": act, "result": val})
            elif act == "read":
                sel = resolve_selector(step.get("selector", "body"))
                txt = await page.locator(sel).first.inner_text()
                results.append({"step": idx, "action": act, "text": txt[: int(step.get("max_chars", 8000))]})
            elif act == "snapshot":
                snap = await page.evaluate(_SNAPSHOT_JS, int(step.get("max_items", 100)))
                results.append({"step": idx, "action": act, "snapshot": snap})
            else:
                raise ValueError(f"Unsupported batch action at step {idx}: {act!r}")

    return _json({"tab_id": tid, "steps_executed": len(results), "results": results})


@mcp.tool()
async def camofox_close(tab_id: str = "", shutdown_browser: bool = False) -> str:
    """Close a tab, or shut down the entire persistent Camoufox browser process."""
    async with _state.lock:
        if shutdown_browser:
            await _state.shutdown()
            return _json({"status": "browser_shutdown"})
        tid = tab_id.strip() or _state.active_tab
        page = _state.pages.pop(tid, None)
        if page is not None and not page.is_closed():
            await page.close()
            return _json({"status": "tab_closed", "tab_id": tid})
        return _json({"status": "not_found", "tab_id": tid})


def main() -> None:
    os.environ.setdefault("PYTHONUTF8", "1")
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
