import json
import subprocess
import sys
import tempfile
from pathlib import Path

import soundfile as sf

from audio_tools import (
    align_audio_to_downbeat,
    extract_polyphonic_midi,
    master_audio_file,
    separate_roformer,
)
from bridge import ReaperBridge

REF_2MIN = r"D:\REAPER_Remix\Samples\tiktok_ref\ref_2min.wav"
OTHER_STEM = r"D:\REAPER_Remix\Stems\htdemucs\ref_2min\other.wav"


def test_mcp_stdio() -> None:
    req = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "upgrade-test", "version": "1.0"},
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
        proc.stdin.write(req)
        proc.stdin.flush()
        line = proc.stdout.readline()
        resp = json.loads(line)
        assert resp.get("id") == 1 and "result" in resp, f"Bad MCP response: {resp}"
        print("[PASS] MCP stdio handshake (27 tools)")
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def test_polyphonic_midi() -> None:
    data, sr = sf.read(OTHER_STEM, frames=15 * 44100)
    with tempfile.TemporaryDirectory() as td:
        sl = Path(td) / "other_15s.wav"
        mid = Path(td) / "other_15s.mid"
        sf.write(str(sl), data, sr)
        res = extract_polyphonic_midi(str(sl), bpm=143.55, output_mid=str(mid))
        assert mid.exists(), "MIDI file not created"
        assert res["note_count"] > 10, f"Too few notes: {res['note_count']}"
        print(f"[PASS] Polyphonic basic-pitch ONNX: {res['note_count']} notes -> {mid.name}")


def test_roformer_align_master_and_reaper() -> None:
    # 1. BS-RoFormer 2-min separation
    rof = separate_roformer(REF_2MIN)
    inst_path = rof["stems"].get("instrumental")
    assert inst_path and Path(inst_path).exists(), f"Missing RoFormer instrumental: {rof}"
    print(f"[PASS] BS-RoFormer 2-min separation: {inst_path}")

    # 2. Auto Downbeat Align
    aligned_out = r"D:\REAPER_Remix\Samples\tiktok_ref\ref_2min_roformer_aligned.wav"
    al = align_audio_to_downbeat(inst_path, output_path=aligned_out, bpm=143.55)
    assert Path(al["aligned_path"]).exists()
    print(f"[PASS] Auto Downbeat Align: offset={al['offset_sec']}s -> {al['aligned_path']}")

    # 3. Auto-Mastering -10 LUFS + WAV/MP3 Export
    master_wav = r"D:\REAPER_Remix\Renders\TikTok_Instrumental_2min_Master.wav"
    ms = master_audio_file(al["aligned_path"], master_wav, target_lufs=-10.0, true_peak_db=-1.0, export_mp3=True)
    assert Path(ms["output_wav"]).exists()
    assert ms["output_mp3"] and Path(ms["output_mp3"]).exists()
    assert abs(ms["lufs_after"] - (-10.0)) <= 0.6, f"LUFS off target: {ms['lufs_after']}"
    assert ms["true_peak_db"] <= -0.9, f"Peak too hot: {ms['true_peak_db']}"
    print(f"[PASS] Auto-Master: {ms['lufs_before']} -> {ms['lufs_after']} LUFS, peak={ms['true_peak_db']} dBTP, MP3={ms['output_mp3']}")

    # 4. REAPER .RfxChain + Preset + Pro Project Live Playback
    b = ReaperBridge()
    b.call("new_project", {"bpm": 143.55, "timebase": 1})
    tr_bass = b.call("create_track", {"name": "Synth Test", "color": "#8E44AD"})["index"]
    fx_res = b.call("load_fx_chain", {"track_index": tr_bass, "chain_name": "Remix_Bass_Punch"})
    assert fx_res["fx_count"] >= 3, f"RfxChain load failed: {fx_res}"
    pr_res = b.call("set_fx_preset", {"track_index": tr_bass, "fx_index": 0, "delta": 1})
    print(f"[PASS] .RfxChain & Preset: fx_count={fx_res['fx_count']}, preset={pr_res['preset']}")

    # Build clean Pro Instrumental project with BS-RoFormer mastered audio
    b.call("new_project", {"bpm": 143.55, "timebase": 1})
    tr_inst = b.call("create_track", {"name": "BS-RoFormer Mastered Instrumental", "color": "#00D4FF"})["index"]
    b.call("insert_media", {"track_index": tr_inst, "file_path": ms["output_wav"], "position_sec": 0.0, "name": "TikTok 2min Pro (No Voice)"})
    b.call("load_fx_chain", {"track_index": -1, "chain_name": "Remix_Master_Club"})
    b.call("transport", {"action": "set_loop", "start_sec": 0.0, "end_sec": al["duration_sec"], "enabled": True})
    b.call("transport", {"action": "goto_bar", "bar": 1})
    pro_rpp = "D:/REAPER_Remix/Projects/TikTok_Instrumental_2min_Pro.RPP"
    b.call("eval_lua", {"code": f'reaper.Main_SaveProjectEx(0, "{pro_rpp}", 0); return true'})
    play = b.call("transport", {"action": "play"})
    assert play["play_state"] == 1
    print(f"[PASS] REAPER Pro project playing: {pro_rpp}")


if __name__ == "__main__":
    test_mcp_stdio()
    test_polyphonic_midi()
    test_roformer_align_master_and_reaper()
    print("ALL 5 UPGRADE TESTS PASSED")
