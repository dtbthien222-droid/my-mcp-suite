"""Non-intrusive background Win32 + UIA control for ADAPT-Builder (builder.exe)."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import subprocess
from pathlib import Path
from typing import Any


from .config import ADAPT_INSTALL_DIR

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
kernel32 = ctypes.windll.kernel32

# Proper 64-bit handle argtypes/restypes for GDI/User32
user32.GetForegroundWindow.restype = wt.HWND
user32.GetWindowDC.argtypes = [wt.HWND]
user32.GetWindowDC.restype = wt.HDC
user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
user32.ReleaseDC.restype = ctypes.c_int
user32.PrintWindow.argtypes = [wt.HWND, wt.HDC, wt.UINT]
user32.PrintWindow.restype = wt.BOOL
gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
gdi32.CreateCompatibleDC.restype = wt.HDC
gdi32.CreateCompatibleBitmap.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = wt.HBITMAP
gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
gdi32.SelectObject.restype = wt.HGDIOBJ
gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
gdi32.DeleteObject.restype = wt.BOOL
gdi32.DeleteDC.argtypes = [wt.HDC]
gdi32.DeleteDC.restype = wt.BOOL
gdi32.GetDIBits.argtypes = [wt.HDC, wt.HBITMAP, wt.UINT, wt.UINT, ctypes.c_void_p, ctypes.c_void_p, wt.UINT]
gdi32.GetDIBits.restype = ctypes.c_int

WM_COMMAND = 0x0111
PW_RENDERFULLCONTENT = 0x00000002
SW_SHOWMINNOACTIVE = 7
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD),
        ("biWidth", wt.LONG),
        ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", wt.LONG),
        ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]


def _get_process_name(pid: int) -> str:
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = wt.DWORD(512)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return Path(buf.value).name.lower()
        return ""
    finally:
        kernel32.CloseHandle(handle)


def _find_builder_windows() -> list[dict[str, Any]]:
    windows: list[dict[str, Any]] = []
    fg_hwnd = user32.GetForegroundWindow()

    WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def _cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if _get_process_name(pid.value) == "builder.exe":
            length = user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value
            rect = wt.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            modules = [p.strip() for p in title.split("|")[1:]] if "|" in title else []
            windows.append({
                "hwnd": int(hwnd),
                "pid": int(pid.value),
                "title": title,
                "active_modules": modules,
                "minimized": bool(user32.IsIconic(hwnd)),
                "has_foreground": int(hwnd) == int(fg_hwnd or 0),
                "rect": {
                    "left": rect.left,
                    "top": rect.top,
                    "right": rect.right,
                    "bottom": rect.bottom,
                    "width": rect.right - rect.left,
                    "height": rect.bottom - rect.top,
                },
            })
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    return windows


def _resolve_hwnd(hwnd: int | None) -> int | None:
    if hwnd is not None:
        return int(hwnd)
    wins = _find_builder_windows()
    return wins[0]["hwnd"] if wins else None


def get_gui_status() -> dict[str, Any]:
    """Return running ADAPT-Builder windows without altering foreground focus."""
    wins = _find_builder_windows()
    return {"running": len(wins) > 0, "window_count": len(wins), "windows": wins}


def capture_window_background(output_png: str, hwnd: int | None = None) -> dict[str, Any]:
    """Capture builder.exe window via Win32 PrintWindow without stealing foreground focus."""
    target = _resolve_hwnd(hwnd)
    if not target:
        return {"ok": False, "error": "No visible builder.exe window found."}

    rect = wt.RECT()
    user32.GetWindowRect(target, ctypes.byref(rect))
    width = max(1, rect.right - rect.left)
    height = max(1, rect.bottom - rect.top)

    hwnd_dc = user32.GetWindowDC(target)
    mem_dc = gdi32.CreateCompatibleDC(hwnd_dc)
    bmp = gdi32.CreateCompatibleBitmap(hwnd_dc, width, height)
    old_bmp = gdi32.SelectObject(mem_dc, bmp)

    try:
        ok = user32.PrintWindow(target, mem_dc, PW_RENDERFULLCONTENT)
        if not ok:
            ok = user32.PrintWindow(target, mem_dc, 0)

        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = width
        bmi.bmiHeader.biHeight = -height
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0  # BI_RGB

        buf_size = width * height * 4
        raw = ctypes.create_string_buffer(buf_size)
        gdi32.GetDIBits(mem_dc, bmp, 0, height, raw, ctypes.byref(bmi), 0)

        from PIL import Image

        img = Image.frombuffer("RGBA", (width, height), raw, "raw", "BGRA", 0, 1).convert("RGB")
        out = Path(output_png)
        out.parent.mkdir(parents=True, exist_ok=True)
        img.save(out, format="PNG")
        return {
            "ok": bool(ok),
            "hwnd": target,
            "file": str(out),
            "width": width,
            "height": height,
            "minimized": bool(user32.IsIconic(target)),
        }
    finally:
        gdi32.SelectObject(mem_dc, old_bmp)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(target, hwnd_dc)


def inspect_ui_tree(
    hwnd: int | None = None,
    max_depth: int = 3,
    filter_text: str | None = None,
    max_nodes: int = 80,
) -> dict[str, Any]:
    """Walk UI Automation control tree of builder.exe in the background without focusing."""
    target = _resolve_hwnd(hwnd)
    if not target:
        return {"ok": False, "error": "No visible builder.exe window found."}

    import uiautomation as auto

    with auto.UIAutomationInitializerInThread():
        root = auto.ControlFromHandle(target)
        if not root:
            return {"ok": False, "error": f"Failed to attach UIA to HWND {target}"}

        nodes: list[dict[str, Any]] = []
        ft = filter_text.lower() if filter_text else None

        def _walk(ctrl: auto.Control, depth: int) -> None:
            if len(nodes) >= max_nodes or depth > max_depth:
                return
            name = ctrl.Name or ""
            ctype = ctrl.ControlTypeName or ""
            aid = ctrl.AutomationId or ""
            if ft is None or ft in name.lower() or ft in aid.lower() or ft in ctype.lower():
                nodes.append({
                    "depth": depth,
                    "type": ctype,
                    "name": name,
                    "automation_id": aid,
                })
            if depth < max_depth:
                for child in ctrl.GetChildren():
                    if len(nodes) >= max_nodes:
                        break
                    _walk(child, depth + 1)

        _walk(root, 0)
        return {"ok": True, "hwnd": target, "node_count": len(nodes), "nodes": nodes}


def send_wm_command(command_id: int, hwnd: int | None = None) -> dict[str, Any]:
    """Post a Win32 WM_COMMAND message to builder.exe in the background."""
    target = _resolve_hwnd(hwnd)
    if not target:
        return {"ok": False, "error": "No visible builder.exe window found."}
    posted = bool(user32.PostMessageW(target, WM_COMMAND, int(command_id), 0))
    return {"ok": posted, "hwnd": target, "command_id": int(command_id)}


def invoke_ui_control(
    name: str,
    control_type: str | None = None,
    hwnd: int | None = None,
    allow_focus: bool = False,
) -> dict[str, Any]:
    """Invoke a UIA control by name. Defaults to allow_focus=False (never steals user focus)."""
    target = _resolve_hwnd(hwnd)
    if not target:
        return {"ok": False, "error": "No visible builder.exe window found."}

    import uiautomation as auto

    with auto.UIAutomationInitializerInThread():
        root = auto.ControlFromHandle(target)
        if not root:
            return {"ok": False, "error": f"Failed to attach UIA to HWND {target}"}

        match: auto.Control | None = None
        target_name = name.lower()

        def _find(ctrl: auto.Control, depth: int) -> None:
            nonlocal match
            if match is not None or depth > 6:
                return
            cname = (ctrl.Name or "").lower()
            ctype = (ctrl.ControlTypeName or "").lower()
            if target_name in cname and (control_type is None or control_type.lower() in ctype):
                match = ctrl
                return
            for child in ctrl.GetChildren():
                _find(child, depth + 1)

        _find(root, 0)
        if match is None:
            return {"ok": False, "error": f"Control matching '{name}' not found."}

        # Try background InvokePattern first (does not require foreground)
        try:
            inv = match.GetInvokePattern()
            if inv is not None:
                inv.Invoke()
                return {"ok": True, "mode": "background_invoke", "control": match.Name}
        except Exception:
            pass

        if not allow_focus:
            return {
                "ok": False,
                "reason": "focus_required",
                "control": match.Name,
                "message": "Control does not support background InvokePattern; rerun with allow_focus=True if brief focus switch is acceptable.",
            }

        prev_fg = user32.GetForegroundWindow()
        try:
            user32.SetForegroundWindow(target)
            match.Click(simulateMove=False)
            return {"ok": True, "mode": "foreground_click_restored", "control": match.Name}
        finally:
            if prev_fg and prev_fg != target:
                user32.SetForegroundWindow(prev_fg)


def launch_adapt_background(project_path: str | None = None, minimized: bool = True) -> dict[str, Any]:
    """Launch ADAPT-Builder minimized without stealing active window focus."""
    import time

    exe = ADAPT_INSTALL_DIR / "builder.exe"
    if not exe.is_file():
        return {"ok": False, "error": f"builder.exe not found at {exe}"}

    prev_fg = user32.GetForegroundWindow()
    cmd = [str(exe)]
    if project_path:
        cmd.append(str(project_path))

    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = SW_SHOWMINNOACTIVE if minimized else 4  # SW_SHOWNOACTIVATE

    proc = subprocess.Popen(cmd, startupinfo=startupinfo)
    # ADAPT-Builder's MFC startup dialog may briefly grab focus; restore user's window immediately
    for _ in range(10):
        time.sleep(0.25)
        cur_fg = user32.GetForegroundWindow()
        if prev_fg and cur_fg != prev_fg:
            user32.SetForegroundWindow(prev_fg)
            break

    return {
        "ok": True,
        "pid": proc.pid,
        "command": cmd,
        "minimized": minimized,
        "focus_restored": True,
    }


def confirm_startup_dialog(allow_focus: bool = False, timeout_sec: float = 5.0) -> dict[str, Any]:
    """Dismiss ADAPT-Builder Startup Configuration dialog by clicking OK (background InvokePattern/BM_CLICK first)."""
    import time

    BM_CLICK = 0x00F5
    deadline = time.time() + timeout_sec
    wins: list[dict[str, Any]] = []
    while time.time() < deadline:
        wins = _find_builder_windows()
        if wins:
            break
        time.sleep(0.25)

    if not wins:
        return {"ok": False, "status": "not_running", "error": "No visible builder.exe window found."}

    # Check each builder window for Startup dialog ("ADAPT-Builder" or "OK"+"Cancel" buttons)
    import uiautomation as auto

    with auto.UIAutomationInitializerInThread():
        for w in wins:
            hwnd = w["hwnd"]
            root = auto.ControlFromHandle(hwnd)
            if not root:
                continue
            ok_btn: auto.Control | None = None
            has_cancel = False

            def _scan(ctrl: auto.Control, depth: int) -> None:
                nonlocal ok_btn, has_cancel
                if depth > 4:
                    return
                nm = (ctrl.Name or "").strip()
                ct = (ctrl.ControlTypeName or "")
                if ct == "ButtonControl":
                    if nm == "OK":
                        ok_btn = ctrl
                    elif nm == "Cancel":
                        has_cancel = True
                for ch in ctrl.GetChildren():
                    _scan(ch, depth + 1)

            _scan(root, 0)
            if ok_btn is not None and has_cancel:
                prev_fg = user32.GetForegroundWindow()
                # 1. Try UIA InvokePattern in background
                try:
                    inv = ok_btn.GetInvokePattern()
                    if inv is not None:
                        inv.Invoke()
                        if not allow_focus and prev_fg:
                            time.sleep(1.0)
                            user32.SetForegroundWindow(prev_fg)
                        return {"ok": True, "mode": "background_uia_invoke", "hwnd": hwnd, "focus_stolen": False}
                except Exception:
                    pass
                # 2. Try Win32 BM_CLICK on child button HWND
                try:
                    btn_hwnd = ok_btn.NativeWindowHandle
                    if btn_hwnd:
                        user32.PostMessageW(btn_hwnd, BM_CLICK, 0, 0)
                        if not allow_focus and prev_fg:
                            time.sleep(1.0)
                            user32.SetForegroundWindow(prev_fg)
                        return {"ok": True, "mode": "background_bm_click", "hwnd": hwnd, "focus_stolen": False}
                except Exception:
                    pass

                if not allow_focus:
                    return {
                        "ok": False,
                        "status": "startup_dialog_waiting",
                        "reason": "focus_required",
                        "hwnd": hwnd,
                        "message": "Startup dialog detected; background click unavailable. Rerun with allow_focus=True to briefly click OK and restore focus.",
                    }

                prev_fg = user32.GetForegroundWindow()
                try:
                    user32.SetForegroundWindow(hwnd)
                    ok_btn.Click(simulateMove=False)
                    return {"ok": True, "mode": "foreground_click_restored", "hwnd": hwnd}
                finally:
                    if prev_fg and prev_fg != hwnd:
                        user32.SetForegroundWindow(prev_fg)

    return {"ok": True, "status": "no_startup_dialog", "windows": len(wins)}
