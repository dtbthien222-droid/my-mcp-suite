import json
import subprocess
import time
from pathlib import Path

from bridge import ReaperBridge

PROJECTS_DIR = Path(r"D:\REAPER_Remix\Projects")
PROJECTS_DIR.mkdir(parents=True, exist_ok=True)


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


def build_single_project(b: ReaperBridge, sample_dir: Path, rpp_path: Path) -> dict:
    meta = json.loads((sample_dir / "track_meta.json").read_text(encoding="utf-8"))
    bpm = float(meta["bpm"])
    dur = float(meta["duration_sec"])
    total_qn = float(meta["total_bars"] * 4)

    b.call("new_project", {"bpm": bpm, "timebase": 1})

    # DRUMS folder
    b.call("create_track", {"name": "DRUMS", "color": "#FF4444", "folder_depth": 1})
    t_kick = b.call("create_track", {"name": "01 Kick", "color": "#FF5555"})["index"]
    t_clap = b.call("create_track", {"name": "02 Clap/Snare/Fills", "color": "#FF7755"})["index"]
    t_hats = b.call("create_track", {"name": "03 Hats & Ride", "color": "#FF9966", "folder_depth": -1})["index"]

    # SYNTHS & BASS folder
    b.call("create_track", {"name": "SYNTHS & BASS", "color": "#9B59B6", "folder_depth": 1})
    t_bass = b.call("create_track", {"name": "04 Bass", "color": "#8E44AD"})["index"]
    t_chords = b.call("create_track", {"name": "05 Chords & Pad", "color": "#00D4FF"})["index"]
    t_arp = b.call("create_track", {"name": "06 Pluck Arp", "color": "#1ABC9C"})["index"]
    t_lead = b.call("create_track", {"name": "07 Main Lead", "color": "#E056FD", "folder_depth": -1})["index"]

    # FX
    t_fx = b.call("create_track", {"name": "08 FX / Risers / Impacts", "color": "#FFAA00"})["index"]

    # Optional muted MIDI tracks with Surge XT for future VST tweaking
    t_m_grp = b.call("create_track", {"name": "MIDI (Optional VST)", "color": "#666666", "folder_depth": 1})["index"]
    b.call("update_track", {"track_index": t_m_grp, "mute": True})
    t_mbass = b.call("create_track", {"name": "MIDI Bass", "color": "#666666"})["index"]
    t_mchords = b.call("create_track", {"name": "MIDI Chords", "color": "#666666"})["index"]
    t_marp = b.call("create_track", {"name": "MIDI Arp", "color": "#666666"})["index"]
    t_mlead = b.call("create_track", {"name": "MIDI Lead", "color": "#666666", "folder_depth": -1})["index"]

    # Insert 8 synthesized stereo stems
    stem_tracks = [
        (t_kick, "01_kick.wav", "Kick"),
        (t_clap, "02_clap_snare.wav", "Clap/Snare/Fills"),
        (t_hats, "03_hats_ride.wav", "Hats & Ride"),
        (t_bass, "04_bass.wav", "Bass"),
        (t_chords, "05_chords_pad.wav", "Chords & Pad"),
        (t_arp, "06_pluck_arp.wav", "Pluck Arp"),
        (t_lead, "07_main_lead.wav", "Main Lead"),
        (t_fx, "08_fx_risers.wav", "FX & Risers"),
    ]
    for ti, fname, label in stem_tracks:
        b.call("insert_media", {
            "track_index": ti,
            "file_path": str(sample_dir / fname),
            "position_sec": 0.0,
            "name": label,
        })

    # Populate muted MIDI tracks
    for ti, jname, label in [
        (t_mbass, "midi_bass.json", "MIDI Bass"),
        (t_mchords, "midi_chords.json", "MIDI Chords"),
        (t_marp, "midi_arp.json", "MIDI Arp"),
        (t_mlead, "midi_lead.json", "MIDI Lead"),
    ]:
        b.call("update_track", {"track_index": ti, "mute": True})
        try:
            b.call("add_fx", {"track_index": ti, "fx_name": "Surge XT"})
        except Exception:
            pass
        notes = json.loads((sample_dir / jname).read_text(encoding="utf-8"))
        b.call("create_midi_item", {
            "track_index": ti,
            "start_qn": 0.0,
            "length_qn": total_qn,
            "notes": notes,
            "name": label,
        }, timeout=20.0)

    # Master FX Chain
    b.call("load_fx_chain", {"track_index": -1, "chain_name": "Remix_Master_Club"})

    # Loop & Save
    b.call("transport", {"action": "set_loop", "start_sec": 0.0, "end_sec": dur, "enabled": True})
    b.call("transport", {"action": "goto_bar", "bar": 1})
    b.call("eval_lua", {"code": f'reaper.Main_SaveProjectEx(0, "{rpp_path.as_posix()}", 0); return true'})
    assert rpp_path.exists(), f"RPP not saved: {rpp_path}"
    return meta


def main() -> None:
    b = ReaperBridge()
    ensure_reaper_running(b)

    t2_dir = Path(r"D:\REAPER_Remix\Samples\Track2_Dark_Acid_Fsm")
    t2_rpp = PROJECTS_DIR / "Track2_Dark_Acid_Club_144bpm_Fsm.RPP"
    m2 = build_single_project(b, t2_dir, t2_rpp)
    print(f"[PASS] Saved Track 2: {t2_rpp} (BPM={m2['bpm']}, Key={m2['key']})")

    t1_dir = Path(r"D:\REAPER_Remix\Samples\Track1_Euphoric_Gm")
    t1_rpp = PROJECTS_DIR / "Track1_Euphoric_Club_142bpm_Gm.RPP"
    m1 = build_single_project(b, t1_dir, t1_rpp)
    play = b.call("transport", {"action": "play"})
    info = b.call("get_project_info")
    assert play["play_state"] == 1 and abs(info["bpm"] - 142.0) < 0.05
    print(f"[PASS] Saved & Playing Track 1: {t1_rpp} (BPM={info['bpm']}, Tracks={info['track_count']}, PlayState={info['play_state']})")


if __name__ == "__main__":
    main()
