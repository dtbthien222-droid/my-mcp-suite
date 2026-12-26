"""Standalone Blender 5.3 GUI + MCP (127.0.0.1:9876) connection bridge.

Zero dependency on any workspace repository. Safely ensures a live Blender GUI
with the BlenderMCP addon listening on 127.0.0.1:9876 without spawning
duplicate Blender instances or silently falling back to --background.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Iterator

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 9876

LOCAL_DIR = Path(__file__).resolve().parent
RUNTIME_DIR = LOCAL_DIR / "runtime"
RECONNECT_FLAG = RUNTIME_DIR / "reconnect.flag"
LAUNCH_LOCK = RUNTIME_DIR / "launch.lock"

APPDATA_DIR = Path(os.environ.get("APPDATA", ""))
BLENDER_USER_DIR = APPDATA_DIR / "Blender Foundation" / "Blender" / "5.3"
ADDON_PATH = BLENDER_USER_DIR / "scripts" / "addons" / "blender_mcp.py"
WATCHDOG_PATH = BLENDER_USER_DIR / "scripts" / "startup" / "blender_mcp_watchdog.py"


def find_blender_exe() -> str:
    """Locate Blender executable, preferring Blender 5.3."""
    which_exe = shutil.which("blender")
    if which_exe and Path(which_exe).is_file():
        return str(Path(which_exe).resolve())

    preferred = Path(r"C:\Program Files\Blender Foundation\Blender 5.3\blender.exe")
    if preferred.is_file():
        return str(preferred)

    base = Path(r"C:\Program Files\Blender Foundation")
    if base.is_dir():
        candidates = sorted(base.glob("Blender */blender.exe"), reverse=True)
        for cand in candidates:
            if cand.is_file():
                return str(cand)

    raise RuntimeError("Blender executable not found on this machine.")


def is_port_open(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, timeout: float = 0.35) -> bool:
    """Return True when TCP connect succeeds on host:port (IPv4)."""
    probe_host = "127.0.0.1" if host in ("localhost", "0.0.0.0") else host
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        return sock.connect_ex((probe_host, int(port))) == 0
    except OSError:
        return False
    finally:
        try:
            sock.close()
        except OSError:
            pass


def send_mcp_command(
    cmd_type: str,
    params: dict[str, Any] | None = None,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = 4.0,
) -> dict[str, Any] | None:
    """Send one JSON command over AF_INET and return the parsed dict response."""
    target_host = "127.0.0.1" if host == "localhost" else host
    payload = json.dumps({"type": cmd_type, "params": params or {}}).encode("utf-8")
    sock: socket.socket | None = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.connect((target_host, int(port)))
        sock.sendall(payload)
        chunks: list[bytes] = []
        while True:
            data = sock.recv(8192)
            if not data:
                break
            chunks.append(data)
            raw = b"".join(chunks).decode("utf-8", errors="ignore").strip()
            if not raw:
                continue
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                continue
    except OSError:
        return None
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
    return None


def probe_mcp(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = 1.5,
) -> dict[str, Any] | None:
    """Verify BlenderMCP is actively servicing JSON commands."""
    for cmd_type in ("ping", "get_addon_info", "get_scene_info"):
        res = send_mcp_command(cmd_type, {}, host=host, port=port, timeout=timeout)
        if isinstance(res, dict) and res.get("status") == "success":
            return res
    return None


def _is_background_cmdline(cmdline: str) -> bool:
    low = f" {cmdline.lower()} "
    return " --background " in low or " -b " in low or low.rstrip().endswith(" -b")


def running_blenders() -> list[dict[str, Any]]:
    """Return running blender.exe processes with GUI vs --background classification."""
    ps_script = (
        "$ErrorActionPreference='SilentlyContinue'; "
        "$p = Get-CimInstance Win32_Process -Filter \"Name='blender.exe'\" | "
        "Select-Object ProcessId, Name, ExecutablePath, CommandLine; "
        "if ($null -eq $p) { '[]' } else { @($p) | ConvertTo-Json -Compress }"
    )
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
        capture_output=True,
        text=True,
        check=False,
    )
    out = proc.stdout.strip()
    if proc.returncode == 0 and out:
        try:
            raw = json.loads(out)
            rows = raw if isinstance(raw, list) else ([raw] if isinstance(raw, dict) else [])
            items: list[dict[str, Any]] = []
            for row in rows:
                pid = int(row.get("ProcessId", 0) or 0)
                if pid <= 0:
                    continue
                cmdline = str(row.get("CommandLine") or "")
                items.append(
                    {
                        "pid": pid,
                        "name": str(row.get("Name") or "blender.exe"),
                        "path": str(row.get("ExecutablePath") or ""),
                        "command_line": cmdline,
                        "is_background": _is_background_cmdline(cmdline),
                    }
                )
            return items
        except (ValueError, TypeError):
            pass

    # Fallback: tasklist
    tl = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq blender.exe", "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
        check=False,
    )
    fallback: list[dict[str, Any]] = []
    for line in tl.stdout.splitlines():
        line = line.strip()
        if not line or "blender.exe" not in line.lower():
            continue
        cols = [c.strip('"') for c in line.split('","')]
        if len(cols) >= 2 and cols[1].isdigit():
            fallback.append(
                {
                    "pid": int(cols[1]),
                    "name": cols[0],
                    "path": "",
                    "command_line": "",
                    "is_background": False,
                }
            )
    return fallback


def find_blender_hwnd(
    pid: int | None = None,
    allowed_pids: set[int] | None = None,
) -> tuple[int | None, int | None]:
    """Return (hwnd, owner_pid) of a visible Blender GUI window, verified by PID."""
    if allowed_pids is None:
        allowed_pids = {p["pid"] for p in running_blenders() if not p.get("is_background")}
    if not allowed_pids:
        return None, None

    try:
        import ctypes
        import ctypes.wintypes as wt

        user32 = ctypes.windll.user32
        matches: list[tuple[int, int]] = []

        @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        def _enum_cb(hwnd: int, _lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            proc_id = wt.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(proc_id))
            owner_pid = int(proc_id.value)
            if owner_pid not in allowed_pids:
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            if "blender" not in buf.value.lower():
                return True
            matches.append((int(hwnd), owner_pid))
            return True

        user32.EnumWindows(_enum_cb, 0)
        if pid is not None:
            for hwnd, owner_pid in matches:
                if owner_pid == pid:
                    return hwnd, owner_pid
        if matches:
            return matches[0]
    except Exception:
        pass
    return None, None


def focus_window(hwnd: int | None) -> bool:
    """Restore and bring Blender GUI window to foreground."""
    if not hwnd:
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32
        user32.ShowWindow(int(hwnd), 9)  # SW_RESTORE
        user32.SetForegroundWindow(int(hwnd))
        return True
    except Exception:
        return False


def signal_reconnect() -> Path:
    """Write reconnect.flag so Blender's startup watchdog re-arms the MCP server."""
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    RECONNECT_FLAG.write_text(f"{time.time():.6f}\n", encoding="utf-8")
    return RECONNECT_FLAG


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    proc = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
        check=False,
    )
    return str(pid) in proc.stdout


@contextlib.contextmanager
def _acquire_launch_lock(timeout: float = 30.0) -> Iterator[None]:
    """Cross-process exclusive lock around Blender launch/reconnect."""
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout
    acquired = False
    while time.monotonic() < deadline:
        try:
            fd = os.open(str(LAUNCH_LOCK), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                payload = json.dumps({"pid": os.getpid(), "ts": time.time()})
                os.write(fd, payload.encode("utf-8"))
            finally:
                os.close(fd)
            acquired = True
            break
        except FileExistsError:
            # Recover stale lock (>45s or dead owner PID)
            try:
                raw = json.loads(LAUNCH_LOCK.read_text(encoding="utf-8"))
                lock_pid = int(raw.get("pid", 0) or 0)
                lock_ts = float(raw.get("ts", 0.0) or 0.0)
                if (time.time() - lock_ts) > 45.0 or (lock_pid and not _is_pid_alive(lock_pid)):
                    LAUNCH_LOCK.unlink(missing_ok=True)
                    continue
            except Exception:
                try:
                    if (time.time() - LAUNCH_LOCK.stat().st_mtime) > 45.0:
                        LAUNCH_LOCK.unlink(missing_ok=True)
                        continue
                except OSError:
                    pass
            time.sleep(0.25)

    try:
        yield
    finally:
        if acquired:
            try:
                LAUNCH_LOCK.unlink(missing_ok=True)
            except OSError:
                pass


def spawn_detached_blender(
    blender_exe: str,
    blend_path: Path | None = None,
    cwd: Path | None = None,
) -> int | None:
    """Launch Blender GUI detached via WMI Win32_Process.Create (fallback Popen)."""
    work_dir = cwd or (blend_path.parent if blend_path else LOCAL_DIR)
    cmd = [
        blender_exe,
        "--python-expr",
        "import os; os.environ['BLENDER_MCP_FORCE_START']='1'",
    ]
    if blend_path is not None:
        cmd.append(str(blend_path.resolve()))

    quoted = " ".join(f'"{c}"' if (" " in c or "'" in c or "=" in c) else c for c in cmd)
    ps_cmd = (
        f"$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
        f"-Arguments @{{CommandLine='{quoted.replace(chr(39), chr(39) * 2)}'; "
        f"CurrentDirectory='{str(work_dir).replace(chr(39), chr(39) * 2)}'}}; "
        f"if ($r.ReturnValue -eq 0) {{ Write-Output $r.ProcessId }}"
    )
    res = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
        capture_output=True,
        text=True,
        check=False,
    )
    out = res.stdout.strip()
    if res.returncode == 0 and out.isdigit():
        return int(out)

    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 1  # SW_SHOWNORMAL
    proc = subprocess.Popen(
        cmd,
        cwd=str(work_dir),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        startupinfo=si,
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
    )
    return proc.pid


def _maybe_reload_blend(
    bp: Path | None,
    host: str,
    port: int,
    wait_mcp: int,
    force_reload: bool,
) -> bool:
    if bp is None:
        return False
    cur_res = send_mcp_command(
        "execute_code",
        {"code": "import bpy; print(bpy.data.filepath)"},
        host=host,
        port=port,
        timeout=4.0,
    )
    cur_path = ""
    if isinstance(cur_res, dict):
        cur_path = str(cur_res.get("result", {}).get("result", "")).strip()
    needs_load = force_reload or (not cur_path)
    if not needs_load:
        try:
            needs_load = Path(cur_path).resolve() != bp.resolve()
        except OSError:
            needs_load = True
    if not needs_load:
        return False

    bp_literal = json.dumps(str(bp.resolve()))
    load_code = (
        "import bpy\n"
        f"_fp = {bp_literal}\n"
        "bpy.app.timers.register(lambda: (bpy.ops.wm.open_mainfile(filepath=_fp), None)[1], first_interval=0.05)\n"
    )
    send_mcp_command("execute_code", {"code": load_code}, host=host, port=port, timeout=4.0)
    time.sleep(0.8)
    deadline = time.monotonic() + max(2, wait_mcp)
    while time.monotonic() < deadline:
        if probe_mcp(host=host, port=port, timeout=1.5) is not None:
            return True
        time.sleep(0.4)
    return False


def _terminate_pids(pids: list[int]) -> None:
    for pid in pids:
        subprocess.run(["taskkill", "/PID", str(pid)], capture_output=True, text=True, check=False)
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        alive = [p["pid"] for p in running_blenders() if p["pid"] in pids]
        if not alive:
            return
        time.sleep(0.3)
    for pid in pids:
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, text=True, check=False)


def ensure_connected(
    blend_path: str | Path | None = None,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    auto_launch: bool = True,
    wait_mcp: int = 25,
    reconnect_wait: float = 6.0,
    busy_wait: float = 6.0,
    reload: bool = False,
    focus: bool = False,
    allow_duplicate: bool = False,
    restart_gui: bool = False,
) -> dict[str, Any]:
    """Ensure Blender GUI + BlenderMCP server are live and answering on host:port."""
    bp: Path | None = None
    if blend_path:
        bp = Path(blend_path).resolve()
        if not bp.is_file():
            raise FileNotFoundError(f"Blend file not found: {bp}")

    if probe_mcp(host=host, port=port, timeout=1.5) is not None:
        reloaded = _maybe_reload_blend(bp, host, port, wait_mcp, reload)
        gui_pids = [p["pid"] for p in running_blenders() if not p.get("is_background")]
        hwnd, owner_pid = find_blender_hwnd(allowed_pids=set(gui_pids))
        if focus:
            focus_window(hwnd)
        return {
            "ok": True,
            "state": "connected",
            "reused": True,
            "reloaded": reloaded,
            "pid": owner_pid or (gui_pids[0] if gui_pids else None),
            "hwnd": hwnd,
            "window_visible": bool(hwnd),
            "host": host,
            "port": port,
            "blend_path": str(bp) if bp else None,
        }

    with _acquire_launch_lock(timeout=max(20.0, float(wait_mcp) + 5.0)):
        if probe_mcp(host=host, port=port, timeout=1.5) is not None:
            reloaded = _maybe_reload_blend(bp, host, port, wait_mcp, reload)
            gui_pids = [p["pid"] for p in running_blenders() if not p.get("is_background")]
            hwnd, owner_pid = find_blender_hwnd(allowed_pids=set(gui_pids))
            if focus:
                focus_window(hwnd)
            return {
                "ok": True,
                "state": "connected",
                "reused": True,
                "reloaded": reloaded,
                "pid": owner_pid or (gui_pids[0] if gui_pids else None),
                "hwnd": hwnd,
                "window_visible": bool(hwnd),
                "host": host,
                "port": port,
                "blend_path": str(bp) if bp else None,
            }

        procs = running_blenders()
        gui_procs = [p for p in procs if not p.get("is_background")]
        bg_procs = [p for p in procs if p.get("is_background")]
        gui_pids = [p["pid"] for p in gui_procs]
        bg_pids = [p["pid"] for p in bg_procs]

        if is_port_open(host=host, port=port):
            deadline = time.monotonic() + min(float(wait_mcp), float(busy_wait))
            while time.monotonic() < deadline:
                time.sleep(0.4)
                if probe_mcp(host=host, port=port, timeout=1.5) is not None:
                    reloaded = _maybe_reload_blend(bp, host, port, wait_mcp, reload)
                    hwnd, owner_pid = find_blender_hwnd(allowed_pids=set(gui_pids))
                    if focus:
                        focus_window(hwnd)
                    return {
                        "ok": True,
                        "state": "connected",
                        "reused": True,
                        "reloaded": reloaded,
                        "pid": owner_pid or (gui_pids[0] if gui_pids else None),
                        "hwnd": hwnd,
                        "window_visible": bool(hwnd),
                        "host": host,
                        "port": port,
                        "blend_path": str(bp) if bp else None,
                    }
            return {
                "ok": False,
                "state": "busy_or_hung",
                "port_open": True,
                "gui_pids": gui_pids,
                "bg_pids": bg_pids,
                "host": host,
                "port": port,
                "message": (
                    f"TCP port {host}:{port} is open but BlenderMCP did not respond to ping. "
                    "Blender may be running a heavy operation or blocked by a modal dialog."
                ),
            }

        if gui_procs and not allow_duplicate:
            signal_reconnect()
            deadline = time.monotonic() + float(reconnect_wait)
            while time.monotonic() < deadline:
                time.sleep(0.4)
                if probe_mcp(host=host, port=port, timeout=1.5) is not None:
                    reloaded = _maybe_reload_blend(bp, host, port, wait_mcp, reload)
                    hwnd, owner_pid = find_blender_hwnd(allowed_pids=set(gui_pids))
                    if focus:
                        focus_window(hwnd)
                    return {
                        "ok": True,
                        "state": "reconnected",
                        "reused": True,
                        "reloaded": reloaded,
                        "pid": owner_pid or gui_pids[0],
                        "hwnd": hwnd,
                        "window_visible": bool(hwnd),
                        "host": host,
                        "port": port,
                        "blend_path": str(bp) if bp else None,
                    }

            if restart_gui:
                _terminate_pids(gui_pids)
            else:
                hwnd, _ = find_blender_hwnd(allowed_pids=set(gui_pids))
                return {
                    "ok": False,
                    "state": "gui_running_mcp_disabled",
                    "port_open": False,
                    "gui_pids": gui_pids,
                    "bg_pids": bg_pids,
                    "hwnd": hwnd,
                    "window_visible": bool(hwnd),
                    "host": host,
                    "port": port,
                    "message": (
                        f"Blender GUI is running (PID {gui_pids}) but MCP port {host}:{port} is closed "
                        "and watchdog reconnect timed out. Open Blender -> N -> MCP for Blender -> "
                        "Connect to MCP server (or pass --restart-gui)."
                    ),
                }

        if not auto_launch:
            return {
                "ok": False,
                "state": "blender_not_running",
                "port_open": False,
                "gui_pids": [],
                "bg_pids": bg_pids,
                "host": host,
                "port": port,
                "message": "No running Blender GUI detected and auto_launch is disabled.",
            }

        blender_exe = find_blender_exe()
        pid = spawn_detached_blender(blender_exe, bp)
        deadline = time.monotonic() + max(1, int(wait_mcp))
        mcp_ready = False
        hwnd: int | None = None
        while time.monotonic() < deadline:
            if hwnd is None and pid:
                hwnd, _ = find_blender_hwnd(pid=pid, allowed_pids={pid})
            if probe_mcp(host=host, port=port, timeout=1.5) is not None:
                mcp_ready = True
                if hwnd is None:
                    allowed = {pid} if pid else None
                    hwnd, _ = find_blender_hwnd(pid=pid, allowed_pids=allowed)
                break
            time.sleep(0.4)

        if focus and hwnd:
            focus_window(hwnd)

        return {
            "ok": mcp_ready,
            "state": "launched" if mcp_ready else "launch_timeout",
            "reused": False,
            "reloaded": False,
            "pid": pid,
            "hwnd": hwnd,
            "window_visible": bool(hwnd),
            "host": host,
            "port": port,
            "blend_path": str(bp) if bp else None,
            "message": None if mcp_ready else f"Launched Blender (PID {pid}) but MCP did not answer within {wait_mcp}s.",
        }


def get_status(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> dict[str, Any]:
    """Collect live status of Blender processes, port 9876, addon, and watchdog."""
    procs = running_blenders()
    gui_procs = [p for p in procs if not p.get("is_background")]
    bg_procs = [p for p in procs if p.get("is_background")]
    gui_pids = {p["pid"] for p in gui_procs}
    hwnd, _ = find_blender_hwnd(allowed_pids=gui_pids)
    port_open = is_port_open(host=host, port=port)
    ping_res = probe_mcp(host=host, port=port, timeout=1.5) if port_open else None
    try:
        blender_exe = find_blender_exe()
    except RuntimeError as exc:
        blender_exe = str(exc)

    return {
        "host": host,
        "port": port,
        "blender_exe": blender_exe,
        "mcp_port_open": port_open,
        "mcp_responding": bool(ping_res),
        "ping_result": ping_res,
        "window_visible": bool(hwnd),
        "hwnd": hwnd,
        "gui_blender": gui_procs,
        "background_blender": bg_procs,
        "addon_installed": ADDON_PATH.is_file(),
        "watchdog_installed": WATCHDOG_PATH.is_file(),
        "local_mcp_installed": (LOCAL_DIR / "launcher.py").is_file(),
        "reconnect_flag_pending": RECONNECT_FLAG.is_file(),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Standalone Blender 5.3 + MCP Bridge")
    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help="Inspect Blender GUI, background, and MCP status")
    p_status.add_argument("--host", default=DEFAULT_HOST)
    p_status.add_argument("--port", type=int, default=DEFAULT_PORT)

    for cmd_name, default_focus in (("ensure", False), ("open", True)):
        p_cmd = sub.add_parser(cmd_name, help="Ensure Blender GUI + MCP are connected")
        p_cmd.add_argument("blend_path", nargs="?", help="Optional .blend file to open")
        p_cmd.add_argument("--host", default=DEFAULT_HOST)
        p_cmd.add_argument("--port", type=int, default=DEFAULT_PORT)
        p_cmd.add_argument("--wait-mcp", type=int, default=25)
        p_cmd.add_argument("--no-auto-launch", action="store_true")
        p_cmd.add_argument("--reload", action="store_true")
        p_cmd.add_argument("--focus", dest="focus", action="store_true", default=default_focus)
        p_cmd.add_argument("--no-focus", dest="focus", action="store_false")
        p_cmd.add_argument("--allow-duplicate", action="store_true")
        p_cmd.add_argument("--restart-gui", action="store_true")

    p_rec = sub.add_parser("reconnect", help="Signal watchdog to restart MCP server in running Blender")
    p_rec.add_argument("--host", default=DEFAULT_HOST)
    p_rec.add_argument("--port", type=int, default=DEFAULT_PORT)
    p_rec.add_argument("--wait-mcp", type=float, default=6.0)

    p_ping = sub.add_parser("ping", help="Ping BlenderMCP TCP server")
    p_ping.add_argument("--host", default=DEFAULT_HOST)
    p_ping.add_argument("--port", type=int, default=DEFAULT_PORT)

    args = parser.parse_args()

    if args.command == "status":
        print(json.dumps(get_status(host=args.host, port=args.port), ensure_ascii=False, indent=2))
        return 0

    if args.command in ("ensure", "open"):
        res = ensure_connected(
            blend_path=args.blend_path,
            host=args.host,
            port=args.port,
            auto_launch=not args.no_auto_launch,
            wait_mcp=args.wait_mcp,
            reload=args.reload,
            focus=args.focus,
            allow_duplicate=args.allow_duplicate,
            restart_gui=args.restart_gui,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 2

    if args.command == "reconnect":
        signal_reconnect()
        deadline = time.monotonic() + float(args.wait_mcp)
        res = None
        while time.monotonic() < deadline:
            res = probe_mcp(host=args.host, port=args.port, timeout=1.5)
            if res is not None:
                break
            time.sleep(0.4)
        out = {"ok": res is not None, "response": res}
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if res is not None else 2

    if args.command == "ping":
        res = probe_mcp(host=args.host, port=args.port, timeout=2.0)
        print(json.dumps({"ok": res is not None, "response": res}, ensure_ascii=False, indent=2))
        return 0 if res is not None else 2

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
