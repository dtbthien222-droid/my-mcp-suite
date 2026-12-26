import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf
import torch

from audio_tools import analyze_track, build_midi_pattern
from bridge import ReaperBridge

TEMPLATE_PATH = os.path.expandvars(r"%APPDATA%\REAPER\ProjectTemplates\Remix_Master_Template.RPP")


def test_cuda_and_demucs() -> None:
    import demucs  # noqa: F401
    assert torch.cuda.is_available(), "CUDA is not available"
    print(f"[PASS] CUDA active: {torch.cuda.get_device_name(0)} + demucs imported")


def test_audio_analyze() -> None:
    sr = 22050
    dur = 8.0
    t = np.linspace(0, dur, int(sr * dur), endpoint=False)
    y = np.zeros_like(t)
    beat_interval = 60.0 / 128.0
    for b in np.arange(0.0, dur, beat_interval):
        idx = int(b * sr)
        click_len = min(int(0.04 * sr), len(y) - idx)
        if click_len > 0:
            env = np.exp(-np.linspace(0, 8, click_len))
            y[idx : idx + click_len] += 0.8 * env * np.sin(2 * np.pi * 110 * np.arange(click_len) / sr)

    with tempfile.TemporaryDirectory() as td:
        wav_path = Path(td) / "test_128bpm.wav"
        sf.write(str(wav_path), y, sr)
        res = analyze_track(str(wav_path))
        bpm = res["bpm"]
        ok = abs(bpm - 128.0) <= 3.0 or abs(bpm - 64.0) <= 2.0 or abs(bpm - 256.0) <= 6.0
        assert ok, f"Detected BPM {bpm} too far from 128.0"
        print(f"[PASS] audio_analyze_track: bpm={bpm}, key={res['key']}, duration={res['duration_sec']}s")


def test_mcp_stdio_handshake() -> None:
    init_req = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "e2e-test", "version": "1.0"},
        },
    }) + "\n"
    proc = subprocess.Popen(
        [sys.executable, str(Path(__file__).parent / "server.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        proc.stdin.write(init_req)
        proc.stdin.flush()
        line = proc.stdout.readline()
        assert line.strip(), "Empty stdout from MCP server"
        resp = json.loads(line)
        assert resp.get("id") == 1 and "result" in resp, f"Invalid MCP handshake: {resp}"
        print(f"[PASS] MCP stdio handshake: server={resp['result'].get('serverInfo', {}).get('name')}")
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def test_reaper_live_bridge() -> None:
    b = ReaperBridge()
    ping = b.call("ping", timeout=5.0)
    assert ping.get("pong") is True, f"Ping failed: {ping}"
    assert ping.get("has_sws") is True, f"SWS not loaded: {ping}"
    assert ping.get("has_reapack") is True, f"ReaPack not loaded: {ping}"
    print(f"[PASS] REAPER live ping: v{ping.get('reaper_version')}, SWS={ping.get('has_sws')}, ReaPack={ping.get('has_reapack')}")

    b.call("new_project", {"bpm": 128.0, "timebase": 1})
    b.call("set_tempo", {"bpm": 138.0, "timebase": 1})
    info = b.call("get_project_info")
    assert abs(info["bpm"] - 138.0) < 0.1, f"Tempo mismatch: {info['bpm']}"

    t_kick = b.call("create_track", {"name": "Test Kick", "color": "#FF4444"})
    t_bass = b.call("create_track", {"name": "Test Bass", "color": "#8844FF"})
    fx = b.call("add_fx", {"track_index": t_bass["index"], "fx_name": "ReaEQ (Cockos)"})
    assert fx["fx_index"] >= 0

    notes = build_midi_pattern("vinahouse_offbeat_bass", key="Am", bars=4)
    midi = b.call("create_midi_item", {"track_index": t_bass["index"], "start_qn": 0.0, "length_qn": 16.0, "notes": notes})
    assert midi["note_count"] == len(notes)

    sc = b.call("setup_sidechain", {"source_track": t_kick["index"], "dest_track": t_bass["index"]})
    assert sc["send_index"] >= 0 and sc["reacomp_index"] >= 0

    info2 = b.call("get_project_info")
    assert info2["track_count"] >= 2
    assert info2["tracks"][t_bass["index"]]["item_count"] == 1
    assert len(info2["tracks"][t_bass["index"]]["fx"]) >= 2  # ReaEQ + ReaComp

    # Restore clean template
    if Path(TEMPLATE_PATH).exists():
        b.call("new_project", {"template_path": TEMPLATE_PATH, "bpm": 128.0, "timebase": 1})
    else:
        b.call("new_project", {"bpm": 128.0, "timebase": 1})
    print("[PASS] REAPER live bridge E2E (tempo, tracks, FX, MIDI, sidechain, template restore)")


if __name__ == "__main__":
    test_cuda_and_demucs()
    test_audio_analyze()
    test_mcp_stdio_handshake()
    test_reaper_live_bridge()
    print("ALL E2E TESTS PASSED")
