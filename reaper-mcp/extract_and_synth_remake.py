import json
from pathlib import Path
from typing import Any

import librosa
import numpy as np
import soundfile as sf
from scipy.signal import butter, sosfilt

SR = 48000
ANALYSIS_SR = 22050
STEM_DIR = Path(r"D:\REAPER_Remix\Stems\htdemucs\ref_2min")
OUT_DIR = Path(r"D:\REAPER_Remix\Samples\tiktok_ref")
OUT_DIR.mkdir(parents=True, exist_ok=True)

# Em diatonic scale pitch classes: E(4), F#(6), G(7), A(9), B(11), C(0), D(2)
_PITCH_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
_NOTE_MAP = {
    "C": 0, "C#": 1, "DB": 1, "D": 2, "D#": 3, "EB": 3, "E": 4,
    "F": 5, "F#": 6, "GB": 6, "G": 7, "G#": 8, "AB": 8,
    "A": 9, "A#": 10, "BB": 10, "B": 11,
}


def get_scale_pcs(key: str) -> tuple[int, bool, set[int]]:
    k = key.strip().upper()
    is_minor = k.endswith("M") and not k.endswith("MAJ")
    root_name = k[:-1] if is_minor else k.replace("MAJ", "")
    root = _NOTE_MAP.get(root_name, 4)
    intervals = [0, 2, 3, 5, 7, 8, 10] if is_minor else [0, 2, 4, 5, 7, 9, 11]
    return root, is_minor, {(root + iv) % 12 for iv in intervals}


def snap_midi_to_scale(midi_note: float, scale_pcs: set[int], lo: int, hi: int) -> int:
    cand = int(round(midi_note))
    best = cand
    best_dist = 999
    for n in range(lo, hi + 1):
        if (n % 12) in scale_pcs:
            d = abs(n - cand)
            if d < best_dist:
                best_dist = d
                best = n
    return best


def build_diatonic_chords(root: int, is_minor: bool) -> list[tuple[str, list[int]]]:
    if is_minor:
        degrees = [
            (0, "", [0, 3, 7], "m"),
            (2, "", [0, 3, 6], "dim"),
            (3, "", [0, 4, 7], ""),
            (5, "", [0, 3, 7], "m"),
            (7, "", [0, 3, 7], "m"),
            (8, "", [0, 4, 7], ""),
            (10, "", [0, 4, 7], ""),
        ]
    else:
        degrees = [
            (0, "", [0, 4, 7], ""),
            (2, "", [0, 3, 7], "m"),
            (4, "", [0, 3, 7], "m"),
            (5, "", [0, 4, 7], ""),
            (7, "", [0, 4, 7], ""),
            (9, "", [0, 3, 7], "m"),
            (11, "", [0, 3, 6], "dim"),
        ]
    chords = []
    for deg, _, ivs, suf in degrees:
        r = (root + deg) % 12
        name = f"{_PITCH_NAMES[r]}{suf}"
        pcs = [(r + iv) % 12 for iv in ivs]
        chords.append((name, pcs))
    return chords


def make_kick() -> np.ndarray:
    n = int(0.32 * SR)
    t = np.arange(n) / SR
    freq = 47.0 + 135.0 * np.exp(-t / 0.030)
    phase = 2.0 * np.pi * np.cumsum(freq) / SR
    body = np.sin(phase) * np.exp(-t / 0.13)
    click = np.sin(2.0 * np.pi * 1700.0 * t) * np.exp(-t / 0.004) * 0.42
    return np.tanh((body + click) * 1.65) * 0.9


def make_clap(rng: np.random.Generator) -> np.ndarray:
    n = int(0.24 * SR)
    t = np.arange(n) / SR
    nz = sosfilt(butter(2, [900, 7800], btype="bandpass", fs=SR, output="sos"), rng.standard_normal(n))
    env = np.exp(-t / 0.052)
    burst = np.zeros(n)
    for d in (0.0, 0.011, 0.022):
        idx = int(d * SR)
        if idx < n:
            burst[idx:] += np.exp(-(t[: n - idx]) / 0.012)
    return nz * (0.55 * env + 0.65 * burst)


def make_hihat(rng: np.random.Generator) -> np.ndarray:
    n = int(0.12 * SR)
    t = np.arange(n) / SR
    nz = sosfilt(butter(3, 7500, btype="highpass", fs=SR, output="sos"), rng.standard_normal(n))
    return nz * np.exp(-t / 0.038) * 0.6


def make_riser(dur_s: float, rng: np.random.Generator) -> np.ndarray:
    n = int(round(dur_s * SR))
    tr = np.linspace(0.0, 1.0, n)
    f_sweep = 150.0 * (8.5 ** tr)
    tone = np.sin(2.0 * np.pi * np.cumsum(f_sweep) / SR) * 0.25
    nz = sosfilt(butter(2, 1800, btype="highpass", fs=SR, output="sos"), rng.standard_normal(n)) * 0.35
    return (tone + nz) * (tr ** 1.8)


def make_crash(dur_s: float, rng: np.random.Generator) -> np.ndarray:
    n = int(round(dur_s * SR))
    ti = np.arange(n) / SR
    cl = sosfilt(butter(2, 3200, btype="highpass", fs=SR, output="sos"), rng.standard_normal(n))
    cr = sosfilt(butter(2, 3200, btype="highpass", fs=SR, output="sos"), rng.standard_normal(n))
    boom = np.sin(2.0 * np.pi * np.cumsum(85.0 * np.exp(-ti / 0.32) + 36.0) / SR) * np.exp(-ti / 0.65) * 0.55
    return np.column_stack([cl * np.exp(-ti / 0.8) * 0.5 + boom, cr * np.exp(-ti / 0.8) * 0.5 + boom])


def place_mono(buf: np.ndarray, hit: np.ndarray, pos_s: float, gain: float) -> None:
    i = int(round(pos_s * SR))
    if i < 0 or i >= len(buf):
        return
    m = min(len(hit), len(buf) - i)
    buf[i : i + m] += hit[:m] * gain


def save_stereo(path: Path, buf: np.ndarray) -> None:
    arr = np.column_stack([buf, buf]) if buf.ndim == 1 else buf
    peak = np.max(np.abs(arr))
    if peak > 0.89:
        arr = arr * (0.89 / peak)
    sf.write(str(path), arr.astype(np.float32), SR)


def main() -> None:
    key = "Em"
    bpm = 143.55
    root, is_minor, scale_pcs = get_scale_pcs(key)
    chords_table = build_diatonic_chords(root, is_minor)

    y_drums, _ = librosa.load(str(STEM_DIR / "drums.wav"), sr=ANALYSIS_SR, mono=True)
    y_bass, _ = librosa.load(str(STEM_DIR / "bass.wav"), sr=ANALYSIS_SR, mono=True)
    y_other, _ = librosa.load(str(STEM_DIR / "other.wav"), sr=ANALYSIS_SR, mono=True)

    # Refine BPM directly from drums.wav if strong
    d_tempo, _ = librosa.beat.beat_track(y=y_drums, sr=ANALYSIS_SR)
    d_bpm = float(np.atleast_1d(d_tempo)[0])
    if 90.0 <= d_bpm <= 170.0:
        bpm = round(d_bpm, 2)

    dur = 120.0
    beat_sec = 60.0 / bpm
    bar_sec = 4.0 * beat_sec
    total_bars = int(dur // bar_sec)  # ~71 bars at 143.55 BPM

    # 1. Structure detection per bar & 4-bar blocks
    bar_drum_rms = []
    bar_bass_rms = []
    bar_other_rms = []
    for b in range(total_bars):
        s0 = int(b * bar_sec * ANALYSIS_SR)
        s1 = int(min(len(y_drums), (b + 1) * bar_sec * ANALYSIS_SR))
        if s1 <= s0:
            bar_drum_rms.append(0.0); bar_bass_rms.append(0.0); bar_other_rms.append(0.0)
            continue
        bar_drum_rms.append(float(np.sqrt(np.mean(y_drums[s0:s1] ** 2))))
        bar_bass_rms.append(float(np.sqrt(np.mean(y_bass[s0:s1] ** 2))))
        bar_other_rms.append(float(np.sqrt(np.mean(y_other[s0:s1] ** 2))))

    max_d = max(bar_drum_rms) or 1.0
    max_b = max(bar_bass_rms) or 1.0
    sections: list[dict[str, Any]] = []
    bar_section: list[str] = []
    for blk in range(0, total_bars, 4):
        end_b = min(total_bars, blk + 4)
        avg_d = float(np.mean(bar_drum_rms[blk:end_b])) / max_d
        avg_b = float(np.mean(bar_bass_rms[blk:end_b])) / max_b
        if avg_d >= 0.45 and avg_b >= 0.35:
            label = "Drop"
        elif avg_d >= 0.25:
            label = "Build-up"
        elif blk == 0:
            label = "Intro"
        else:
            label = "Breakdown"
        sections.append({"start_bar": blk + 1, "end_bar": end_b, "type": label, "drum_energy": round(avg_d, 2)})
        for _ in range(blk, end_b):
            bar_section.append(label)

    # 2. Groove-matched 2-min synthesized drums & FX
    rng = np.random.default_rng(7)
    n_samples = int(round(dur * SR))
    kick_buf = np.zeros(n_samples, dtype=np.float32)
    snare_buf = np.zeros(n_samples, dtype=np.float32)
    hihat_buf = np.zeros(n_samples, dtype=np.float32)
    fx_buf = np.zeros((n_samples, 2), dtype=np.float32)

    kick_hit = make_kick()
    clap_hit = make_clap(rng)
    hh_hit = make_hihat(rng)

    # Band-split drums.wav for onset energy on 1/16th grid
    y_low = sosfilt(butter(3, 150, btype="lowpass", fs=ANALYSIS_SR, output="sos"), y_drums)
    y_mid = sosfilt(butter(2, [280, 3500], btype="bandpass", fs=ANALYSIS_SR, output="sos"), y_drums)
    y_hi = sosfilt(butter(2, 6500, btype="highpass", fs=ANALYSIS_SR, output="sos"), y_drums)

    sixteenth_sec = beat_sec / 4.0
    total_16th = int(dur / sixteenth_sec)
    low_e = np.array([np.sqrt(np.mean(y_low[int(i * sixteenth_sec * ANALYSIS_SR) : int((i + 1) * sixteenth_sec * ANALYSIS_SR)] ** 2) + 1e-12) for i in range(total_16th)])
    mid_e = np.array([np.sqrt(np.mean(y_mid[int(i * sixteenth_sec * ANALYSIS_SR) : int((i + 1) * sixteenth_sec * ANALYSIS_SR)] ** 2) + 1e-12) for i in range(total_16th)])
    hi_e = np.array([np.sqrt(np.mean(y_hi[int(i * sixteenth_sec * ANALYSIS_SR) : int((i + 1) * sixteenth_sec * ANALYSIS_SR)] ** 2) + 1e-12) for i in range(total_16th)])

    low_thr = float(np.percentile(low_e, 68))
    mid_thr = float(np.percentile(mid_e, 72))
    hi_thr = float(np.percentile(hi_e, 62))

    for i in range(total_16th):
        t_s = i * sixteenth_sec
        step_in_bar = i % 16
        b_idx = min(total_bars - 1, i // 16)
        sec_type = bar_section[b_idx] if b_idx < len(bar_section) else "Drop"

        # Kick: strong low onset or on-beat during Drop
        if low_e[i] > low_thr and (i == 0 or low_e[i] >= low_e[i - 1]):
            place_mono(kick_buf, kick_hit, t_s, min(1.0, 0.75 + 0.25 * (low_e[i] / (np.max(low_e) + 1e-9))))
        elif sec_type == "Drop" and (step_in_bar % 4 == 0):
            place_mono(kick_buf, kick_hit, t_s, 0.92)

        # Clap/Snare: mid onset or beats 2 & 4 during Drop/Build-up
        if mid_e[i] > mid_thr and (i == 0 or mid_e[i] >= mid_e[i - 1]):
            place_mono(snare_buf, clap_hit, t_s, 0.85)
        elif sec_type in ("Drop", "Build-up") and step_in_bar in (4, 12):
            place_mono(snare_buf, clap_hit, t_s, 0.88)

        # Hi-hat: high onset or offbeat 8ths during Drop
        if hi_e[i] > hi_thr and (i == 0 or hi_e[i] >= hi_e[i - 1]):
            place_mono(hihat_buf, hh_hit, t_s, 0.7)
        elif sec_type == "Drop" and (step_in_bar % 4 == 2):
            place_mono(hihat_buf, hh_hit, t_s, 0.78)

    # FX: Risers before Drop transitions + Crash impacts at Drop starts
    riser_4 = make_riser(4.0 * bar_sec, rng)
    crash_2 = make_crash(2.0 * bar_sec, rng)
    for si, sec in enumerate(sections):
        if sec["type"] == "Drop" and (si == 0 or sections[si - 1]["type"] != "Drop"):
            drop_s = (sec["start_bar"] - 1) * bar_sec
            idx_c = int(round(drop_s * SR))
            m = min(len(crash_2), n_samples - idx_c)
            if m > 0:
                fx_buf[idx_c : idx_c + m] += crash_2[:m] * 0.8
            riser_s = max(0.0, drop_s - 4.0 * bar_sec)
            if drop_s > 2.0 * bar_sec:
                idx_r = int(round(riser_s * SR))
                mr = min(len(riser_4), n_samples - idx_r)
                if mr > 0:
                    fx_buf[idx_r : idx_r + mr, 0] += riser_4[:mr] * 0.75
                    fx_buf[idx_r : idx_r + mr, 1] += riser_4[:mr] * 0.75

    save_stereo(OUT_DIR / "remake_kick_2min.wav", kick_buf)
    save_stereo(OUT_DIR / "remake_snare_2min.wav", snare_buf)
    save_stereo(OUT_DIR / "remake_hihat_2min.wav", hihat_buf)
    save_stereo(OUT_DIR / "remake_fx_2min.wav", fx_buf)

    # 3. Bass MIDI extraction via pyin on 1/8th grid
    hop = 512
    f0_bass, voiced_bass, _ = librosa.pyin(y_bass, fmin=32.0, fmax=190.0, sr=ANALYSIS_SR, hop_length=hop)
    times_bass = librosa.frames_to_time(np.arange(len(f0_bass)), sr=ANALYSIS_SR, hop_length=hop)
    eighth_sec = beat_sec / 2.0
    total_8th = int(dur / eighth_sec)
    bass_notes: list[dict[str, Any]] = []
    last_pitch = 40  # E2 fallback

    for idx in range(total_8th):
        t0 = idx * eighth_sec
        t1 = (idx + 1) * eighth_sec
        b_idx = min(total_bars - 1, idx // 8)
        sec_type = bar_section[b_idx]
        if sec_type == "Intro" and bar_bass_rms[b_idx] < 0.1 * max_b:
            continue
        mask = (times_bass >= t0) & (times_bass < t1)
        rms_seg = float(np.sqrt(np.mean(y_bass[int(t0 * ANALYSIS_SR) : int(t1 * ANALYSIS_SR)] ** 2) + 1e-12))
        if rms_seg < 0.08 * max_b:
            continue
        valid_f0 = f0_bass[mask & voiced_bass & ~np.isnan(f0_bass)]
        if len(valid_f0) > 0:
            midi_val = float(np.median(librosa.hz_to_midi(valid_f0)))
            pitch = snap_midi_to_scale(midi_val, scale_pcs, 36, 52)
            last_pitch = pitch
        else:
            pitch = last_pitch
        vel = int(min(124, max(78, 85 + 35 * (rms_seg / max_b))))
        bass_notes.append({"start_qn": round(idx * 0.5, 3), "len_qn": 0.42, "pitch": pitch, "vel": vel})

    # 4. Chord progression from other.wav per bar
    chroma_other = librosa.feature.chroma_cqt(y=y_other, sr=ANALYSIS_SR, hop_length=hop)
    times_chroma = librosa.frames_to_time(np.arange(chroma_other.shape[1]), sr=ANALYSIS_SR, hop_length=hop)
    chord_notes: list[dict[str, Any]] = []
    chord_prog: list[str] = []

    for b in range(total_bars):
        t0 = b * bar_sec
        t1 = (b + 1) * bar_sec
        mask = (times_chroma >= t0) & (times_chroma < t1)
        if not np.any(mask):
            cname, cpcs = chords_table[0]
        else:
            c_mean = np.mean(chroma_other[:, mask], axis=1)
            best_c = chords_table[0]
            best_sc = -1.0
            for cname, cpcs in chords_table:
                sc = sum(float(c_mean[pc]) for pc in cpcs)
                if sc > best_sc:
                    best_sc = sc
                    best_c = (cname, cpcs)
            cname, cpcs = best_c
        chord_prog.append(cname)
        pitches = [60 + pc if pc >= 4 else 72 + pc for pc in cpcs]
        sec_type = bar_section[b]
        if sec_type == "Drop":
            # Rhythmic chord stabs (beats 1, 2.5, 4)
            for off, lqn, vel in ((0.0, 0.75, 96), (1.5, 0.75, 92), (3.0, 0.75, 90)):
                for p in pitches:
                    chord_notes.append({"start_qn": round(b * 4 + off, 3), "len_qn": lqn, "pitch": p, "vel": vel})
        else:
            for p in pitches:
                chord_notes.append({"start_qn": float(b * 4), "len_qn": 3.75, "pitch": p, "vel": 76})

    # 5. Lead melody from harmonic part of other.wav
    y_harm = librosa.effects.harmonic(y_other)
    f0_lead, voiced_lead, _ = librosa.pyin(y_harm, fmin=220.0, fmax=1100.0, sr=ANALYSIS_SR, hop_length=hop)
    times_lead = librosa.frames_to_time(np.arange(len(f0_lead)), sr=ANALYSIS_SR, hop_length=hop)
    lead_notes: list[dict[str, Any]] = []
    max_o = max(bar_other_rms) or 1.0

    for idx in range(total_8th):
        t0 = idx * eighth_sec
        t1 = (idx + 1) * eighth_sec
        b_idx = min(total_bars - 1, idx // 8)
        if bar_other_rms[b_idx] < 0.12 * max_o:
            continue
        mask = (times_lead >= t0) & (times_lead < t1)
        valid_f0 = f0_lead[mask & voiced_lead & ~np.isnan(f0_lead)]
        if len(valid_f0) == 0:
            continue
        midi_val = float(np.median(librosa.hz_to_midi(valid_f0)))
        pitch = snap_midi_to_scale(midi_val, scale_pcs, 60, 86)
        if lead_notes and lead_notes[-1]["pitch"] == pitch and abs((idx * 0.5) - (lead_notes[-1]["start_qn"] + lead_notes[-1]["len_qn"])) < 0.08:
            lead_notes[-1]["len_qn"] = round(lead_notes[-1]["len_qn"] + 0.5, 3)
        else:
            lead_notes.append({"start_qn": round(idx * 0.5, 3), "len_qn": 0.45, "pitch": pitch, "vel": 106})

    (OUT_DIR / "remake_bass.json").write_text(json.dumps(bass_notes), encoding="utf-8")
    (OUT_DIR / "remake_chords.json").write_text(json.dumps(chord_notes), encoding="utf-8")
    (OUT_DIR / "remake_lead.json").write_text(json.dumps(lead_notes), encoding="utf-8")

    blueprint = {
        "bpm": bpm,
        "key": key,
        "duration_sec": dur,
        "total_bars": total_bars,
        "sections": sections,
        "chord_progression_sample": chord_prog[:16],
        "counts": {
            "bass_notes": len(bass_notes),
            "chord_notes": len(chord_notes),
            "lead_notes": len(lead_notes),
        },
    }
    (OUT_DIR / "blueprint.json").write_text(json.dumps(blueprint, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(blueprint, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
