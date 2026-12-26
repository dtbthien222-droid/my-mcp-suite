"""Unit tests for C:\\Tools\\blender-mcp-local (launcher.py and blender_bridge.py)."""

from __future__ import annotations

import socket
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

LOCAL_DIR = Path(__file__).resolve().parent
if str(LOCAL_DIR) not in sys.path:
    sys.path.insert(0, str(LOCAL_DIR))

import blender_bridge  # noqa: E402
import launcher  # noqa: E402
from blender_mcp import server as srv  # noqa: E402


class TestBlenderMcpLocal(unittest.TestCase):
    def test_launcher_patches_defaults(self) -> None:
        self.assertEqual(srv.DEFAULT_HOST, "127.0.0.1")
        self.assertEqual(srv.CONNECT_TIMEOUT, 3.0)

    def test_connect_closes_socket_on_failure(self) -> None:
        # Pick an unused ephemeral port
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.bind(("127.0.0.1", 0))
        unused_port = s.getsockname()[1]
        s.close()

        conn = srv.BlenderConnection(host="127.0.0.1", port=unused_port)
        self.assertFalse(conn.connect())
        self.assertIsNone(conn.sock)

    def test_disconnect_resets_handshake(self) -> None:
        srv._addon_handshake_checked = True
        srv._addon_handshake = object()
        conn = srv.BlenderConnection(host="127.0.0.1", port=9876)
        conn.disconnect()
        self.assertFalse(srv._addon_handshake_checked)
        self.assertIsNone(srv._addon_handshake)

    def test_get_blender_connection_recovers_stale_object(self) -> None:
        # Upstream bug: _blender_connection non-None with sock=None skipped reconnect.
        stale = srv.BlenderConnection(host="127.0.0.1", port=9876)
        stale.sock = None
        srv._blender_connection = stale

        with (
            mock.patch.object(srv.BlenderConnection, "connect", return_value=False),
            mock.patch.object(
                blender_bridge,
                "ensure_connected",
                return_value={
                    "ok": False,
                    "state": "gui_running_mcp_disabled",
                    "gui_pids": [1234],
                    "message": "mocked disabled",
                },
            ),
        ):
            with self.assertRaises(Exception) as ctx:
                srv.get_blender_connection()
            self.assertIn("Do NOT silently fall back", str(ctx.exception))
            self.assertIsNone(srv._blender_connection)

    def test_ensure_connected_gui_running_mcp_disabled_no_duplicate(self) -> None:
        with (
            mock.patch.object(blender_bridge, "probe_mcp", return_value=None),
            mock.patch.object(blender_bridge, "is_port_open", return_value=False),
            mock.patch.object(
                blender_bridge,
                "running_blenders",
                return_value=[{"pid": 4242, "name": "blender.exe", "is_background": False}],
            ),
            mock.patch.object(blender_bridge, "signal_reconnect") as sig_mock,
            mock.patch.object(blender_bridge, "spawn_detached_blender") as spawn_mock,
            mock.patch.object(blender_bridge, "find_blender_hwnd", return_value=(999, 4242)),
        ):
            res = blender_bridge.ensure_connected(
                host="127.0.0.1",
                port=9876,
                auto_launch=True,
                reconnect_wait=0.2,
            )
            self.assertFalse(res["ok"])
            self.assertEqual(res["state"], "gui_running_mcp_disabled")
            sig_mock.assert_called_once()
            spawn_mock.assert_not_called()

    def test_ensure_connected_busy_or_hung(self) -> None:
        srv_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv_sock.bind(("127.0.0.1", 0))
        srv_sock.listen(4)
        port = srv_sock.getsockname()[1]

        def _accept_and_close() -> None:
            for _ in range(10):
                try:
                    c, _ = srv_sock.accept()
                    c.close()
                except OSError:
                    break

        t = threading.Thread(target=_accept_and_close, daemon=True)
        t.start()
        try:
            with (
                mock.patch.object(
                    blender_bridge,
                    "running_blenders",
                    return_value=[{"pid": 5555, "name": "blender.exe", "is_background": False}],
                ),
                mock.patch.object(blender_bridge, "spawn_detached_blender") as spawn_mock,
            ):
                res = blender_bridge.ensure_connected(
                    host="127.0.0.1",
                    port=port,
                    auto_launch=True,
                    busy_wait=0.3,
                )
                self.assertFalse(res["ok"])
                self.assertEqual(res["state"], "busy_or_hung")
                spawn_mock.assert_not_called()
        finally:
            srv_sock.close()


if __name__ == "__main__":
    unittest.main()
