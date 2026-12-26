import json
import os
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any, Optional

IPC_ROOT = Path(r"C:\Tools\reaper-mcp\ipc")
REQ_DIR = IPC_ROOT / "req"
RES_DIR = IPC_ROOT / "res"
HEARTBEAT_PATH = IPC_ROOT / "heartbeat.json"


class ReaperBridgeError(RuntimeError):
    """Raised when REAPER IPC fails or returns an error."""


class ReaperBridge:
    def __init__(self, ipc_root: Path = IPC_ROOT) -> None:
        self.ipc_root = ipc_root
        self.req_dir = ipc_root / "req"
        self.res_dir = ipc_root / "res"
        self.heartbeat_path = ipc_root / "heartbeat.json"
        self.req_dir.mkdir(parents=True, exist_ok=True)
        self.res_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def is_reaper_running() -> bool:
        try:
            out = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq reaper.exe", "/NH"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            return "reaper.exe" in out.stdout.lower()
        except Exception:
            return False

    def get_heartbeat(self) -> Optional[dict[str, Any]]:
        if not self.heartbeat_path.exists():
            return None
        try:
            data = json.loads(self.heartbeat_path.read_text(encoding="utf-8"))
            age = time.time() - float(data.get("timestamp", 0))
            data["age_seconds"] = round(age, 2)
            data["alive"] = age < 10.0
            return data
        except Exception:
            return None

    def call(
        self,
        cmd: str,
        params: Optional[dict[str, Any]] = None,
        timeout: float = 15.0,
    ) -> dict[str, Any]:
        req_id = f"{int(time.time() * 1000)}_{uuid.uuid4().hex[:8]}"
        req_file = self.req_dir / f"{req_id}.json"
        tmp_file = self.req_dir / f"{req_id}.tmp"
        res_file = self.res_dir / f"{req_id}.json"

        payload = {"id": req_id, "cmd": cmd, "params": params or {}}
        tmp_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp_file, req_file)

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if res_file.exists():
                try:
                    raw = res_file.read_text(encoding="utf-8")
                    if raw:
                        res_file.unlink(missing_ok=True)
                        resp = json.loads(raw)
                        if not resp.get("ok"):
                            raise ReaperBridgeError(resp.get("error", "Unknown REAPER error"))
                        return resp.get("data") or {}
                except json.JSONDecodeError:
                    pass
            time.sleep(0.03)

        req_file.unlink(missing_ok=True)
        running = self.is_reaper_running()
        hint = (
            "REAPER is running, but the Lua bridge (reaper_mcp_bridge.lua) did not respond. "
            "Check if the evaluation dialog is open or run Scripts/reaper_mcp_bridge.lua."
            if running
            else "REAPER is not running. Launch REAPER first."
        )
        raise ReaperBridgeError(f"Timeout ({timeout}s) waiting for '{cmd}'. {hint}")
