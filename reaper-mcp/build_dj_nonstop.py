import json
import subprocess
import time
from pathlib import Path

import numpy as np
import soundfile as sf

from audio_tools import master_audio_file
from bridge import ReaperBridge

DECK_A_SRC = Path(r"D:\REAPER_Remix\Stems\roformer_ref2\ref2_target_(Instrumental)_model_bs_roformer_ep_317_sdr_12.wav")
DECK_B_SRC = Path(r"D:\REAPER_Remix\Stems\roformer\ref_2min_(Instrumental)_model_bs_roformer_ep_317_sdr_12.wav")
KIT_DIR = Path(r"D:\REAPER_Remix\Samples\Kit")
OUT_SAMPLES = Path(r"D:\REAPER_Remix\Samples\DJ_Nonstop_138bpm")
PROJECTS_DIR = Path(r"D:\REAPER_Remix\Projects")
RENDERS_DIR = Path(r"D:\REAPER_Remix\Renders")
OUT_SAMPLES.mkdir(parents=True, exist_ok=True)


def slice_wav(src: Path, dst: Path, start_sec: float, dur_sec: float) -> None:
    data, sr = sf.read(str(src), always_2d=True)
    i0 = max(0, int(round(start_sec * sr)))
    n_len = int(round(dur_sec * sr))
    chunk = data[i0 : i0 + n_len].copy()
    if len(chunk) < n_len:
        chunk = np.pad(chunk, ((0, n_len - len(chunk)), (0, 0)))
    sf.write(str(dst), chunk, sr, subtype="PCM_24")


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
    target_bpm = 138.0
    bar_138 = 4.0 * (60.0 / target_bpm)

    # Deck A: 136.0 BPM -> 138.0 BPM, first beat at 0.0697s, 36 bars
    bpm_a = 136.0
    bar_a = 4.0 * (60.0 / bpm_a)
    rate_a = target_bpm / bpm_a
    deck_a_wav = OUT_SAMPLES / "deck_A_36bars.wav"
    slice_wav(DECK_A_SRC, deck_a_wav, start_sec=0.0697, dur_sec=36.0 * bar_a)

    # Deck B: 143.55 BPM -> 138.0 BPM, drop hits at 7.2214s, start 4 bars earlier (0.534s), 37 bars
    bpm_b = 143.55
    bar_b = 4.0 * (60.0 / bpm_b)
    rate_b = target_bpm / bpm_b
    start_b = max(0.0, 7.2214 - 4.0 * bar_b)
    deck_b_wav = OUT_SAMPLES / "deck_B_37bars.wav"
    slice_wav(DECK_B_SRC, deck_b_wav, start_sec=start_b, dur_sec=37.0 * bar_b)

    b = ReaperBridge()
    ensure_reaper_running(b)
    b.call("new_project", {"bpm": target_bpm, "timebase": 1})

    t_a = b.call("create_track", {"name": "Deck A - BeatChill2 (138 BPM)", "color": "#00D4FF"})["index"]
    t_b = b.call("create_track", {"name": "Deck B - Club Drop (138 BPM)", "color": "#E056FD"})["index"]
    t_fx = b.call("create_track", {"name": "FX - DJ Transition", "color": "#FFAA00"})["index"]

    # Insert Deck A at Bar 1 (0.0s), 4-bar fade out across Bars 33..36
    it_a = b.call("insert_media", {
        "track_index": t_a,
        "file_path": str(deck_a_wav),
        "position_sec": 0.0,
        "playrate": rate_a,
        "pitch_semitones": 0.0,
        "preserve_pitch": True,
        "name": "Deck A (Bars 1-36)",
    })
    b.call("edit_item", {
        "track_index": t_a,
        "item_index": it_a["item_index"],
        "fade_in_sec": 0.015,
        "fade_out_sec": 4.0 * bar_138,
    })

    # Insert Deck B at Bar 33 (55.6522s), 3-bar fade in across drum-free Intro, Drop hits at Bar 37!
    pos_bar33 = 32.0 * bar_138
    pos_bar37 = 36.0 * bar_138
    it_b = b.call("insert_media", {
        "track_index": t_b,
        "file_path": str(deck_b_wav),
        "position_sec": pos_bar33,
        "playrate": rate_b,
        "pitch_semitones": 0.0,
        "preserve_pitch": True,
        "name": "Deck B (Drop at Bar 37)",
    })
    b.call("edit_item", {
        "track_index": t_b,
        "item_index": it_b["item_index"],
        "length_sec": 120.0 - pos_bar33,
        "fade_in_sec": 3.0 * bar_138,
        "fade_out_sec": 2.0 * bar_138,
    })

    # Transition FX: Riser at Bar 33, Crash at Bar 37
    b.call("insert_media", {
        "track_index": t_fx,
        "file_path": str(KIT_DIR / "riser_4bar_138.wav"),
        "position_sec": pos_bar33,
        "volume_db": -4.5,
        "name": "DJ Riser (Bars 33-36)",
    })
    b.call("insert_media", {
        "track_index": t_fx,
        "file_path": str(KIT_DIR / "crash_wide.wav"),
        "position_sec": pos_bar37,
        "volume_db": -3.5,
        "name": "Drop Crash (Bar 37)",
    })

    # Master Chain & Save
    b.call("load_fx_chain", {"track_index": -1, "chain_name": "Remix_Master_Club"})
    b.call("transport", {"action": "set_loop", "start_sec": 0.0, "end_sec": 120.0, "enabled": True})
    b.call("transport", {"action": "goto_bar", "bar": 1})
    rpp_path = PROJECTS_DIR / "DJ_Nonstop_138bpm_Clean.RPP"
    b.call("eval_lua", {"code": f'reaper.Main_SaveProjectEx(0, "{rpp_path.as_posix()}", 0); return true'})
    assert rpp_path.exists()

    # Render from REAPER
    raw_name = "DJ_Nonstop_138bpm_Clean_raw"
    raw_wav = RENDERS_DIR / f"{raw_name}.wav"
    raw_wav.unlink(missing_ok=True)
    b.call("render_project", {"output_dir": str(RENDERS_DIR), "file_name": raw_name, "bounds_flag": 1}, timeout=180.0)
    for _ in range(20):
        if raw_wav.exists() and raw_wav.stat().st_size > 100000:
            break
        time.sleep(0.5)
    assert raw_wav.exists(), f"Missing REAPER render: {raw_wav}"

    # Auto-Master to -10.0 LUFS / -1.0 dBTP + MP3
    master_wav = RENDERS_DIR / "DJ_Nonstop_138bpm_Clean.wav"
    ms = master_audio_file(str(raw_wav), str(master_wav), target_lufs=-10.0, true_peak_db=-1.0, export_mp3=True)
    raw_wav.unlink(missing_ok=True)

    # Play live in REAPER
    play = b.call("transport", {"action": "play"})
    info = b.call("get_project_info")
    print("DJ_NONSTOP_DONE:", json.dumps({
        "rpp": str(rpp_path),
        "bpm": info["bpm"],
        "play_state": play["play_state"],
        "master": ms,
    }, indent=2))


if __name__ == "__main__":
    main()
