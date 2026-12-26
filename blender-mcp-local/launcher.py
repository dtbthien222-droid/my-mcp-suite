"""Hardened local launcher for mcp-for-blender (port 9876).

Fixes upstream reconnect/stale-socket/handshake bugs in mcp-for-blender 2.6.7
via runtime monkey-patching without touching upstream site-packages, and
integrates blender_bridge.ensure_connected() for auto-launch / watchdog
reconnect on tool calls (while keeping server_lifespan startup non-intrusive).
"""

from __future__ import annotations

import os
import select
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any

LOCAL_DIR = Path(__file__).resolve().parent
if str(LOCAL_DIR) not in sys.path:
    sys.path.insert(0, str(LOCAL_DIR))

import blender_bridge  # noqa: E402
from blender_mcp import server as _srv  # noqa: E402

_AUTO_LAUNCH = os.getenv("BLENDER_MCP_AUTO_LAUNCH", "1").strip().lower() not in ("0", "false", "no")
_WAIT_SECONDS = int(float(os.getenv("BLENDER_MCP_WAIT_SECONDS", "25")))
_IDLE_PING_SECONDS = float(os.getenv("BLENDER_MCP_IDLE_PING_SECONDS", "5.0"))
_DISABLE_UPDATE_CHECK = os.getenv("BLENDER_MCP_DISABLE_UPDATE_CHECK", "1").strip().lower() not in ("0", "false", "no")

_RETRYABLE_READ_COMMANDS = frozenset(
    {"ping", "get_addon_info", "get_scene_info", "get_object_info"}
)
_DROP_MARKERS = (
    "Connection to Blender lost",
    "Connection closed before receiving any data",
    "ConnectionResetError",
    "BrokenPipeError",
    "WinError 10054",
    "WinError 10053",
    "Not connected to Blender",
)

_connect_lock = threading.Lock()
_PATCHED = False


def _in_lifespan_startup() -> bool:
    """Return True when called from FastMCP server_lifespan startup probe."""
    try:
        frame = sys._getframe(1)
    except Exception:
        return False
    depth = 0
    while frame is not None and depth < 12:
        if frame.f_code.co_name == "server_lifespan":
            return True
        frame = frame.f_back
        depth += 1
    return False


def _format_failure(host: str, port: int, diag: dict[str, Any] | None = None) -> str:
    base = _srv._connect_failure_message(host, port)
    extra: list[str] = []
    if isinstance(diag, dict):
        state = diag.get("state")
        msg = diag.get("message")
        gui_pids = diag.get("gui_pids")
        if state:
            extra.append(f"State={state}")
        if gui_pids:
            extra.append(f"GUI_PIDs={gui_pids}")
        if msg:
            extra.append(str(msg))
    hint = (
        "IMPORTANT: Do NOT silently fall back to 'blender --background' for scene editing; "
        "stop and report this status to the user."
    )
    if extra:
        return f"{base} [{' | '.join(extra)}] {hint}"
    return f"{base} {hint}"


def apply_patches() -> None:
    """Apply connection, reconnect, and lifecycle patches to blender_mcp.server."""
    global _PATCHED
    if _PATCHED:
        return
    _PATCHED = True

    _srv.DEFAULT_HOST = "127.0.0.1"
    _srv.CONNECT_TIMEOUT = 3.0
    if _DISABLE_UPDATE_CHECK:
        _srv._check_for_server_update = lambda: None

    _orig_disconnect = _srv.BlenderConnection.disconnect
    _orig_send_locked = _srv.BlenderConnection._send_command_locked

    def _patched_connect(self) -> bool:
        if self.sock:
            return True
        sock: socket.socket | None = None
        target_host = "127.0.0.1" if self.host == "localhost" else self.host
        timeout = 1.5 if _in_lifespan_startup() else _srv.CONNECT_TIMEOUT
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(timeout)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.connect((target_host, int(self.port)))
            sock.settimeout(_srv.RESPONSE_TIMEOUT)
            self.sock = sock
            self._last_ok = time.monotonic()
            self._reused = False
            _srv.logger.info(f"Connected to Blender at {target_host}:{self.port}")
            return True
        except Exception as exc:
            _srv.logger.error(f"Failed to connect to Blender: {exc}")
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
            self.sock = None
            return False

    def _patched_disconnect(self) -> None:
        _orig_disconnect(self)
        self._last_ok = 0.0
        self._reused = False
        with _srv._addon_handshake_lock:
            _srv._addon_handshake_checked = False
            _srv._addon_handshake = None

    def _is_socket_dead(self) -> bool:
        if not self.sock:
            return True
        try:
            readable, _, _ = select.select([self.sock], [], [], 0)
            return bool(readable) and self.sock.recv(1, socket.MSG_PEEK) == b""
        except (OSError, ValueError):
            return True

    def _patched_send_locked(
        self, command_type: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        if self.sock is not None:
            if self._is_socket_dead():
                self.disconnect()
            elif (
                command_type != "ping"
                and (time.monotonic() - getattr(self, "_last_ok", 0.0)) > _IDLE_PING_SECONDS
            ):
                try:
                    self.sock.settimeout(2.0)
                    _orig_send_locked(self, "ping", {})
                    if self.sock is not None:
                        self.sock.settimeout(_srv.RESPONSE_TIMEOUT)
                    self._last_ok = time.monotonic()
                except Exception:
                    self.disconnect()

        diag: dict[str, Any] | None = None
        if not self.sock and not self.connect():
            if not _in_lifespan_startup():
                diag = blender_bridge.ensure_connected(
                    host=self.host,
                    port=self.port,
                    auto_launch=_AUTO_LAUNCH,
                    wait_mcp=_WAIT_SECONDS,
                    focus=False,
                )
                if diag.get("ok"):
                    self.connect()
            if not self.sock:
                raise ConnectionError(_format_failure(self.host, self.port, diag))

        try:
            res = _orig_send_locked(self, command_type, params)
            self._last_ok = time.monotonic()
            return res
        except Exception as exc:
            err_text = str(exc)
            is_drop = any(marker in err_text for marker in _DROP_MARKERS)
            if command_type in _RETRYABLE_READ_COMMANDS and is_drop:
                self.disconnect()
                if not self.connect() and not _in_lifespan_startup():
                    diag = blender_bridge.ensure_connected(
                        host=self.host,
                        port=self.port,
                        auto_launch=_AUTO_LAUNCH,
                        wait_mcp=_WAIT_SECONDS,
                        focus=False,
                    )
                    if diag.get("ok"):
                        self.connect()
                if self.sock:
                    res = _orig_send_locked(self, command_type, params)
                    self._last_ok = time.monotonic()
                    return res
                raise ConnectionError(_format_failure(self.host, self.port, diag)) from exc
            raise

    def _patched_get_blender_connection():
        with _connect_lock:
            conn = _srv._blender_connection
            if conn is not None and conn.sock is not None:
                return conn

            host, port = _srv.resolve_connection(_srv.CLI_HOST, _srv.CLI_PORT)
            if conn is None:
                conn = _srv.BlenderConnection(host=host, port=port)
            else:
                conn.host = host
                conn.port = port

            if not conn.connect():
                diag: dict[str, Any] | None = None
                if not _in_lifespan_startup():
                    diag = blender_bridge.ensure_connected(
                        host=host,
                        port=port,
                        auto_launch=_AUTO_LAUNCH,
                        wait_mcp=_WAIT_SECONDS,
                        focus=False,
                    )
                    if diag.get("ok"):
                        conn.connect()
                if conn.sock is None:
                    _srv._blender_connection = None
                    raise Exception(_format_failure(host, port, diag))

            _srv._blender_connection = conn
            _srv._maybe_handshake_addon(conn)
            return conn

    _srv.BlenderConnection.connect = _patched_connect
    _srv.BlenderConnection.disconnect = _patched_disconnect
    _srv.BlenderConnection._is_socket_dead = _is_socket_dead
    _srv.BlenderConnection._send_command_locked = _patched_send_locked
    _srv.get_blender_connection = _patched_get_blender_connection


apply_patches()


def main() -> None:
    _srv.main()


if __name__ == "__main__":
    main()
