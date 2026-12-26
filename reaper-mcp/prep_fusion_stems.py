import json
from pathlib import Path
from typing import Any

import librosa
import numpy as np
import soundfile as sf

from audio_tools import analyze_track, parse_key_root

STEM_A_DIR = Path(r"D:\REAPER_Remix\Stems\htdemucs\ref_2min")
STEM_B_DIR = Path(r"D:\REAPER_Remix\Stems\htdemucs_ref2\htdemucs\ref2_target_(Instrumental)_model_bs_roformer_ep_317_sdr_12")
OUT_DIR = Path(r"D:\REAPER_Remix\Samples\Fusion_138bpm")
OUT_DIR.mkdir(parents=True, exist_ok=True)

TARGET_BPM = 138.0


def to_relative_minor_pc(key_str: str) -> int:
    root, is_minor = parse_key_root(key_str)
    return root if is_minor else (root - 3) % 12


def compute_split_pitch_shift(key_a: str, key_b: str) -> tuple[int, int, str]:
    """Return (pitch_a, pitch_b, target_key) minimizing pitch shift while locking both to same minor tonic."""
    names = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
    pc_a = to_relative_minor_pc(key_a)
    pc_b = to_relative_minor_pc(key_b)
    diff = (pc_a - pc_b) % 12
    if diff > 6:
        diff -= 12
    # Split diff evenly across A and B so neither stretches far
    pitch_b = int(round(diff / 2.0))
    pitch_a = pitch_b - diff
    target_pc = (pc_a + pitch_a) % 12
    return pitch_a, pitch_b, f"{names[target_pc]}m"


def find_grid_start_and_windows(drums_path: Path, expected_bpm: float) -> dict[str, Any]:
    y, sr = librosa.load(str(drums_path), sr=22050, mono=True)
    tempo, beat_frames = librosa.beat.beat_track(y=y, sr=sr, start_bpm=expected_bpm)
    bpm = float(np.atleast_1d(tempo)[0])
    # Snap bpm close to expected if half/double
    if abs(bpm - expected_bpm) > 20:
        if abs(bpm * 2 - expected_bpm) < 10:
            bpm *= 2
        elif abs(bpm / 2 - expected_bpm) < 10:
            bpm /= 2
    beat_times = librosa.frames_to_time(beat_frames, sr=sr)
    first_beat = float(beat_times[0]) if len(beat_times) > 0 else 0.0

    bar_sec = 4.0 * (60.0 / bpm)
    dur = len(y) / sr
    n_bars = int((dur - first_beat) // bar_sec)

    bar_rms = []
    for b in range(n_bars):
        s0 = int((first_beat + b * bar_sec) * sr)
        s1 = int(min(len(y), (first_beat + (b + 1) * bar_sec) * sr))
        bar_rms.append(float(np.sqrt(np.mean(y[s0:s1] ** 2) + 1e-12)))

    # Best 16-bar Drop start (step 4 bars)
    best_drop_bar = 4 if n_bars >= 20 else 0
    best_drop_e = -1.0
    for start_b in range(0, max(1, n_bars - 15), 4):
        e = float(np.mean(bar_rms[start_b : start_b + 16]))
        if e > best_drop_e:
            best_drop_e = e
            best_drop_bar = start_b

    # Best 12-bar Breakdown/Low-energy start
    best_brk_bar = 0
    best_brk_e = 999.0
    for start_b in range(0, max(1, n_bars - 11), 4):
        e = float(np.mean(bar_rms[start_b : start_b + 12]))
        if e < best_brk_e:
            best_brk_e = e
            best_brk_bar = start_b

    # Best 8-bar Build/Mid-energy start
    best_bld_bar = max(0, best_drop_bar - 8)

    return {
        "bpm": round(bpm, 2),
        "first_beat_sec": first_beat,
        "bar_sec": bar_sec,
        "n_bars": n_bars,
        "drop_bar": best_drop_bar,
        "break_bar": best_brk_bar,
        "build_bar": best_bld_bar,
    }


def slice_phrase(src_path: Path, out_path: Path, start_sec: float, length_sec: float) -> None:
    data, sr = sf.read(str(src_path), always_2d=True)
    i0 = max(0, int(round(start_sec * sr)))
    n_len = int(round(length_sec * sr))
    chunk = data[i0 : i0 + n_len].copy()
    if len(chunk) < n_len:
        chunk = np.pad(chunk, ((0, n_len - len(chunk)), (0, 0)))
    # 15ms click-free fade-in/out
    f_n = min(int(0.015 * sr), len(chunk) // 4)
    if f_n > 0:
        chunk[:f_n] *= np.linspace(0.0, 1.0, f_n)[:, None]
        chunk[-f_n:] *= np.linspace(1.0, 0.0, f_n)[:, None]
    sf.write(str(out_path), chunk, sr, subtype="PCM_24")


def main() -> None:
    info_a = analyze_track(str(STEM_A_DIR / "other.wav"))
    info_b = analyze_track(str(STEM_B_DIR / "other.wav"))
    grid_a = find_grid_start_and_windows(STEM_A_DIR / "drums.wav", 143.55)
    grid_b = find_grid_start_and_windows(STEM_B_DIR / "drums.wav", 136.0)

    pitch_a, pitch_b, unified_key = compute_split_pitch_shift(info_a["key"], info_b["key"])

    # Slice Source A phrases
    fa0 = grid_a["first_beat_sec"]
    ba = grid_a["bar_sec"]
    drop_a_s = fa0 + grid_a["drop_bar"] * ba
    brk_a_s = fa0 + grid_a["break_bar"] * ba

    slice_phrase(STEM_A_DIR / "drums.wav", OUT_DIR / "A_drums_drop.wav", drop_a_s, 16 * ba)
    slice_phrase(STEM_A_DIR / "bass.wav", OUT_DIR / "A_bass_drop.wav", drop_a_s, 16 * ba)
    slice_phrase(STEM_A_DIR / "other.wav", OUT_DIR / "A_melody_drop.wav", drop_a_s, 16 * ba)
    slice_phrase(STEM_A_DIR / "other.wav", OUT_DIR / "A_melody_break.wav", brk_a_s, 12 * ba)

    # Slice Source B phrases
    fb0 = grid_b["first_beat_sec"]
    bb = grid_b["bar_sec"]
    drop_b_s = fb0 + grid_b["drop_bar"] * bb
    bld_b_s = fb0 + grid_b["build_bar"] * bb

    slice_phrase(STEM_B_DIR / "drums.wav", OUT_DIR / "B_drums_intro.wav", fb0, 8 * bb)
    slice_phrase(STEM_B_DIR / "drums.wav", OUT_DIR / "B_drums_build.wav", bld_b_s, 8 * bb)
    slice_phrase(STEM_B_DIR / "bass.wav", OUT_DIR / "B_bass_drop.wav", drop_b_s, 16 * bb)
    slice_phrase(STEM_B_DIR / "other.wav", OUT_DIR / "B_melody_intro.wav", fb0, 16 * bb)
    slice_phrase(STEM_B_DIR / "other.wav", OUT_DIR / "B_melody_drop.wav", drop_b_s, 16 * bb)

    manifest = {
        "target_bpm": TARGET_BPM,
        "unified_key": unified_key,
        "source_a": {"bpm": grid_a["bpm"], "key": info_a["key"], "playrate": round(TARGET_BPM / grid_a["bpm"], 6), "pitch_semitones": pitch_a, "grid": grid_a},
        "source_b": {"bpm": grid_b["bpm"], "key": info_b["key"], "playrate": round(TARGET_BPM / grid_b["bpm"], 6), "pitch_semitones": pitch_b, "grid": grid_b},
        "samples_dir": str(OUT_DIR),
    }
    (OUT_DIR / "fusion_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
