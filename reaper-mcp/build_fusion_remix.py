import json
import subprocess
import time
from pathlib import Path

from audio_tools import master_audio_file
from bridge import ReaperBridge

SAMPLES_DIR = Path(r"D:\REAPER_Remix\Samples\Fusion_138bpm")
KIT_DIR = Path(r"D:\REAPER_Remix\Samples\Kit")
RENDERS_DIR = Path(r"D:\REAPER_Remix\Renders")
PROJECTS_DIR = Path(r"D:\REAPER_Remix\Projects")


def ensure_reaper_running(b: ReaperBridge) -> None:
    if not b.is_reaper_running():
        subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                'Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{CommandLine=\'"C:\\Program Files\\REAPER (x64)\\reaper.exe"\'}',
            ],
            check=True,
        )
        for _ in range(18):
            time.sleep(1)
            hb = b.get_heartbeat()
            if hb and hb.get("alive"):
                return
        raise RuntimeError("REAPER failed to start")


def main() -> None:
    manifest = json.loads((SAMPLES_DIR / "fusion_manifest.json").read_text(encoding="utf-8"))
    bpm = float(manifest["target_bpm"])
    bar_s = 4.0 * (60.0 / bpm)
    total_bars = 68
    total_dur = total_bars * bar_s

    ra = manifest["source_a"]["playrate"]
    pa = manifest["source_a"]["pitch_semitones"]
    rb = manifest["source_b"]["playrate"]
    pb = manifest["source_b"]["pitch_semitones"]

    b = ReaperBridge()
    ensure_reaper_running(b)
    b.call("new_project", {"bpm": bpm, "timebase": 1})

    # Folder structure
    b.call("create_track", {"name": "DRUMS", "color": "#FF4444", "folder_depth": 1})
    t_da = b.call("create_track", {"name": "Drums A (Club Punch)", "color": "#FF5555"})["index"]
    t_db = b.call("create_track", {"name": "Drums B (Vinahouse Groove)", "color": "#FF7755", "folder_depth": -1})["index"]

    t_sc = b.call("create_track", {"name": "SIDECHAIN BUS", "color": "#9B59B6", "folder_depth": 1})["index"]
    t_bass = b.call("create_track", {"name": "Bass Fusion", "color": "#8E44AD"})["index"]
    t_mb = b.call("create_track", {"name": "Melody B (Hook)", "color": "#00D4FF"})["index"]
    t_ma = b.call("create_track", {"name": "Melody A (Club Synth)", "color": "#E056FD", "folder_depth": -1})["index"]

    t_fx = b.call("create_track", {"name": "FX / RISERS", "color": "#FFAA00"})["index"]

    # EQ & Sidechain
    b.call("add_fx", {"track_index": t_bass, "fx_name": "ReaEQ (Cockos)"})
    b.call("add_fx", {"track_index": t_mb, "fx_name": "ReaEQ (Cockos)"})
    b.call("add_fx", {"track_index": t_ma, "fx_name": "ReaEQ (Cockos)"})
    b.call("setup_sidechain", {
        "source_track": t_da,
        "dest_track": t_sc,
        "threshold_db": -20.0,
        "ratio": 3.0,
        "attack_ms": 2.0,
        "release_ms": 95.0,
    })

    def bar_pos(bar_1based: int) -> float:
        return (bar_1based - 1) * bar_s

    # --- 1. Intro (Bars 1-8) ---
    b.call("insert_media", {"track_index": t_db, "file_path": str(SAMPLES_DIR / "B_drums_intro.wav"), "position_sec": bar_pos(1), "playrate": rb, "pitch_semitones": 0.0, "volume_db": -2.0, "name": "Intro Drums B"})
    b.call("insert_media", {"track_index": t_mb, "file_path": str(SAMPLES_DIR / "B_melody_intro.wav"), "position_sec": bar_pos(1), "playrate": rb, "pitch_semitones": pb, "volume_db": -1.5, "name": "Intro+Build Melody B"})

    # --- 2. Build-up 1 (Bars 9-16) ---
    b.call("insert_media", {"track_index": t_db, "file_path": str(SAMPLES_DIR / "B_drums_build.wav"), "position_sec": bar_pos(9), "playrate": rb, "pitch_semitones": 0.0, "volume_db": -1.0, "name": "Build 1 Drums B"})
    b.call("insert_media", {"track_index": t_fx, "file_path": str(KIT_DIR / "riser_4bar_138.wav"), "position_sec": bar_pos(13), "volume_db": -4.0, "name": "Riser 1"})

    # --- 3. Drop 1 (Bars 17-32, Cross-Fusion: Drums A + Bass B + Melody B) ---
    b.call("insert_media", {"track_index": t_da, "file_path": str(SAMPLES_DIR / "A_drums_drop.wav"), "position_sec": bar_pos(17), "playrate": ra, "pitch_semitones": 0.0, "volume_db": 0.0, "name": "Drop 1 Drums A"})
    b.call("insert_media", {"track_index": t_bass, "file_path": str(SAMPLES_DIR / "B_bass_drop.wav"), "position_sec": bar_pos(17), "playrate": rb, "pitch_semitones": pb, "volume_db": -1.0, "name": "Drop 1 Bass B"})
    b.call("insert_media", {"track_index": t_mb, "file_path": str(SAMPLES_DIR / "B_melody_drop.wav"), "position_sec": bar_pos(17), "playrate": rb, "pitch_semitones": pb, "volume_db": -0.5, "name": "Drop 1 Melody B"})
    b.call("insert_media", {"track_index": t_fx, "file_path": str(KIT_DIR / "crash_wide.wav"), "position_sec": bar_pos(17), "volume_db": -3.0, "name": "Drop 1 Crash"})

    # --- 4. Breakdown (Bars 33-44, Vibe Switch: Melody A Break + Sub Drop) ---
    b.call("insert_media", {"track_index": t_fx, "file_path": str(KIT_DIR / "sub_drop.wav"), "position_sec": bar_pos(33), "volume_db": -3.0, "name": "Break Sub Drop"})
    b.call("insert_media", {"track_index": t_ma, "file_path": str(SAMPLES_DIR / "A_melody_break.wav"), "position_sec": bar_pos(33), "playrate": ra, "pitch_semitones": pa, "volume_db": -1.0, "name": "Breakdown Melody A"})

    # --- 5. Build-up 2 (Bars 45-52) ---
    b.call("insert_media", {"track_index": t_db, "file_path": str(SAMPLES_DIR / "B_drums_build.wav"), "position_sec": bar_pos(45), "playrate": rb, "pitch_semitones": 0.0, "volume_db": -0.5, "name": "Build 2 Drums B"})
    it_ma_bld = b.call("insert_media", {"track_index": t_ma, "file_path": str(SAMPLES_DIR / "A_melody_drop.wav"), "position_sec": bar_pos(45), "playrate": ra, "pitch_semitones": pa, "volume_db": -3.5, "name": "Build 2 Tease A"})
    b.call("edit_item", {"track_index": t_ma, "item_index": it_ma_bld["item_index"], "length_sec": 8 * bar_s})
    b.call("insert_media", {"track_index": t_fx, "file_path": str(KIT_DIR / "riser_4bar_138.wav"), "position_sec": bar_pos(49), "volume_db": -3.5, "name": "Riser 2"})

    # --- 6. Drop 2 (Bars 53-68, Climax Fusion: Drums A + Bass A + Melody A + Counter Melody B) ---
    b.call("insert_media", {"track_index": t_da, "file_path": str(SAMPLES_DIR / "A_drums_drop.wav"), "position_sec": bar_pos(53), "playrate": ra, "pitch_semitones": 0.0, "volume_db": 0.5, "name": "Drop 2 Drums A"})
    b.call("insert_media", {"track_index": t_bass, "file_path": str(SAMPLES_DIR / "A_bass_drop.wav"), "position_sec": bar_pos(53), "playrate": ra, "pitch_semitones": pa, "volume_db": -0.5, "name": "Drop 2 Bass A"})
    b.call("insert_media", {"track_index": t_ma, "file_path": str(SAMPLES_DIR / "A_melody_drop.wav"), "position_sec": bar_pos(53), "playrate": ra, "pitch_semitones": pa, "volume_db": 0.0, "name": "Drop 2 Melody A"})
    b.call("insert_media", {"track_index": t_mb, "file_path": str(SAMPLES_DIR / "B_melody_drop.wav"), "position_sec": bar_pos(53), "playrate": rb, "pitch_semitones": pb, "volume_db": -5.0, "name": "Drop 2 Counter Melody B"})
    b.call("insert_media", {"track_index": t_fx, "file_path": str(KIT_DIR / "crash_wide.wav"), "position_sec": bar_pos(53), "volume_db": -2.5, "name": "Drop 2 Crash"})

    # Master chain & save
    b.call("load_fx_chain", {"track_index": -1, "chain_name": "Remix_Master_Club"})
    b.call("transport", {"action": "set_loop", "start_sec": 0.0, "end_sec": total_dur, "enabled": True})
    b.call("transport", {"action": "goto_bar", "bar": 1})
    rpp_path = PROJECTS_DIR / "Vinahouse_Fusion_Remix_138bpm.RPP"
    b.call("eval_lua", {"code": f'reaper.Main_SaveProjectEx(0, "{rpp_path.as_posix()}", 0); return true'})
    assert rpp_path.exists(), f"RPP not created: {rpp_path}"

    # Render raw mix from REAPER
    raw_name = "Vinahouse_Fusion_Remix_138bpm_raw"
    raw_wav = RENDERS_DIR / f"{raw_name}.wav"
    raw_wav.unlink(missing_ok=True)
    b.call("render_project", {"output_dir": str(RENDERS_DIR), "file_name": raw_name, "bounds_flag": 1}, timeout=180.0)
    # Wait briefly if REAPER flushes file
    for _ in range(20):
        if raw_wav.exists() and raw_wav.stat().st_size > 100000:
            break
        time.sleep(0.5)
    assert raw_wav.exists(), f"REAPER render missing: {raw_wav}"

    # Auto-Master to -10.0 LUFS / -1.0 dBTP + MP3
    master_wav = RENDERS_DIR / "Vinahouse_Fusion_Remix_138bpm.wav"
    ms = master_audio_file(str(raw_wav), str(master_wav), target_lufs=-10.0, true_peak_db=-1.0, export_mp3=True)
    raw_wav.unlink(missing_ok=True)

    # Start live playback in REAPER
    play = b.call("transport", {"action": "play"})
    info = b.call("get_project_info")
    print("FUSION_DONE:", json.dumps({
        "rpp": str(rpp_path),
        "bpm": info["bpm"],
        "unified_key": manifest["unified_key"],
        "play_state": play["play_state"],
        "master": ms,
    }, indent=2))


if __name__ == "__main__":
    main()
