import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

import librosa
import numpy as np
import soundfile as sf

# Krumhansl-Schmuckler key profiles
_MAJOR_PROFILE = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
_MINOR_PROFILE = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
_PITCH_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
_NOTE_MAP = {
    "C": 0, "B#": 0, "C#": 1, "DB": 1, "D": 2, "D#": 3, "EB": 3,
    "E": 4, "FB": 4, "F": 5, "E#": 5, "F#": 6, "GB": 6, "G": 7,
    "G#": 8, "AB": 8, "A": 9, "A#": 10, "BB": 10, "B": 11, "CB": 11,
}


def parse_key_root(key: str) -> tuple[int, bool]:
    """Return (semitone_offset_from_C, is_minor)."""
    k = key.strip().upper().replace("MAJOR", "").replace("MAJ", "").strip()
    is_minor = k.endswith("M") and not k.endswith("MAJ")
    if is_minor:
        k = k[:-1].strip()
    k = k.replace("MINOR", "").replace("MIN", "").strip()
    root = _NOTE_MAP.get(k, 9)  # default A
    return root, is_minor


def analyze_track(file_path: str) -> dict[str, Any]:
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"Audio file not found: {file_path}")

    y, sr = librosa.load(str(path), sr=22050, mono=True)
    duration = float(librosa.get_duration(y=y, sr=sr))

    tempo, beat_frames = librosa.beat.beat_track(y=y, sr=sr)
    bpm = float(np.atleast_1d(tempo)[0])
    beat_times = librosa.frames_to_time(beat_frames, sr=sr)
    first_beat_sec = float(beat_times[0]) if len(beat_times) > 0 else 0.0

    # Key detection via chroma_cqt + Krumhansl-Schmuckler
    chroma = librosa.feature.chroma_cqt(y=y, sr=sr)
    chroma_mean = np.mean(chroma, axis=1)

    best_score = -1.0
    best_key = "Am"
    for i, name in enumerate(_PITCH_NAMES):
        maj_corr = float(np.corrcoef(np.roll(_MAJOR_PROFILE, i), chroma_mean)[0, 1])
        if maj_corr > best_score:
            best_score = maj_corr
            best_key = name
        min_corr = float(np.corrcoef(np.roll(_MINOR_PROFILE, i), chroma_mean)[0, 1])
        if min_corr > best_score:
            best_score = min_corr
            best_key = f"{name}m"

    peak = float(np.max(np.abs(y))) if len(y) else 0.0
    rms = float(np.sqrt(np.mean(y ** 2))) if len(y) else 0.0
    peak_db = round(20.0 * np.log10(max(peak, 1e-10)), 2)
    rms_db = round(20.0 * np.log10(max(rms, 1e-10)), 2)

    return {
        "file_path": str(path),
        "duration_sec": round(duration, 2),
        "bpm": round(bpm, 2),
        "half_bpm": round(bpm / 2.0, 2),
        "double_bpm": round(bpm * 2.0, 2),
        "first_beat_sec": round(first_beat_sec, 4),
        "key": best_key,
        "key_confidence": round(best_score, 3),
        "peak_db": peak_db,
        "rms_db": rms_db,
    }


def separate_stems(
    file_path: str,
    output_dir: str = r"D:\REAPER_Remix\Stems",
    model: str = "htdemucs",
    two_stems: Optional[str] = None,
) -> dict[str, Any]:
    src = Path(file_path)
    if not src.exists():
        raise FileNotFoundError(f"Audio file not found: {file_path}")

    out_root = Path(output_dir)
    out_root.mkdir(parents=True, exist_ok=True)

    def _run_demucs(device: str) -> subprocess.CompletedProcess[str]:
        cmd = [
            sys.executable,
            "-m",
            "demucs.separate",
            "-n",
            model,
            "-o",
            str(out_root),
            "--device",
            device,
            "--segment",
            "7",
        ]
        if two_stems:
            cmd.extend(["--two-stems", two_stems])
        cmd.append(str(src))
        return subprocess.run(cmd, capture_output=True, text=True, timeout=600)

    # Try CUDA first (RTX 3050 4GB with --segment 7), fallback to CPU on OOM/error
    used_device = "cuda"
    proc = _run_demucs("cuda")
    if proc.returncode != 0:
        used_device = "cpu"
        proc = _run_demucs("cpu")
        if proc.returncode != 0:
            raise RuntimeError(f"Demucs failed:\n{proc.stderr[-1000:]}")

    stem_dir = out_root / model / src.stem
    stems = {}
    if stem_dir.exists():
        for f in sorted(stem_dir.glob("*.wav")):
            stems[f.stem] = str(f)

    return {
        "source": str(src),
        "model": model,
        "device": used_device,
        "output_dir": str(stem_dir),
        "stems": stems,
    }


def build_midi_pattern(preset: str, key: str = "Am", bars: int = 4) -> list[dict[str, Any]]:
    """Generate MIDI note list [{start_qn, len_qn, pitch, vel}] for remix grooves."""
    root_pc, is_minor = parse_key_root(key)
    bass_root = 36 + root_pc  # C2..B2
    chord_root = 60 + root_pc  # C4..B4
    notes: list[dict[str, Any]] = []

    p = preset.lower().strip()
    if p in ("vinahouse_kick", "edm_four_on_floor"):
        vel = 122 if p == "vinahouse_kick" else 115
        for bar in range(bars):
            for beat in range(4):
                notes.append({"start_qn": bar * 4 + beat, "len_qn": 0.45, "pitch": 36, "vel": vel})
    elif p == "vinahouse_offbeat_bass":
        # Classic Vinahouse offbeat bass (8th-note offbeats with root -> b6 -> b7 movement)
        prog = [0, 0, -4, -2] if is_minor else [0, 0, -5, -3]
        for bar in range(bars):
            shift = prog[bar % len(prog)]
            for beat in range(4):
                notes.append({
                    "start_qn": bar * 4 + beat + 0.5,
                    "len_qn": 0.4,
                    "pitch": bass_root + shift,
                    "vel": 115,
                })
    elif p == "edm_buildup_snare":
        for bar in range(bars):
            if bar < bars - 2:
                step = 0.5
            elif bar == bars - 2:
                step = 0.25
            else:
                step = 0.125
            t = 0.0
            while t < 4.0 - 1e-6:
                vel = int(75 + 50 * ((bar * 4 + t) / (bars * 4)))
                notes.append({"start_qn": bar * 4 + t, "len_qn": step * 0.8, "pitch": 38, "vel": min(127, vel)})
                t += step
    elif p == "lofi_boom_bap":
        for bar in range(bars):
            b = bar * 4
            # Kick (36) & Snare (38) & Swung Hat (42)
            for kpos in (0.0, 1.75, 2.5):
                notes.append({"start_qn": b + kpos, "len_qn": 0.4, "pitch": 36, "vel": 105})
            for spos in (1.0, 3.0):
                notes.append({"start_qn": b + spos, "len_qn": 0.35, "pitch": 38, "vel": 98})
            for h in range(8):
                swing = 0.06 if h % 2 == 1 else 0.0
                notes.append({"start_qn": b + h * 0.5 + swing, "len_qn": 0.2, "pitch": 42, "vel": 72 if h % 2 else 88})
    elif p == "lofi_chords":
        # i7 - VI7 - III7 - VII7 (or I7 - vi7 - IV7 - V7)
        prog = [(0, [0, 3, 7, 10]), (-4, [0, 4, 7, 11]), (3, [0, 4, 7, 11]), (-2, [0, 4, 7, 10])] if is_minor else [
            (0, [0, 4, 7, 11]), (-3, [0, 3, 7, 10]), (5, [0, 4, 7, 11]), (7, [0, 4, 7, 10])
        ]
        for bar in range(bars):
            offset, intervals = prog[bar % len(prog)]
            for idx, iv in enumerate(intervals):
                notes.append({
                    "start_qn": bar * 4 + idx * 0.03,
                    "len_qn": 3.75,
                    "pitch": chord_root + offset + iv,
                    "vel": 82,
                })
    elif p == "pop_remix_groove":
        for bar in range(bars):
            b = bar * 4
            for beat in range(4):
                notes.append({"start_qn": b + beat, "len_qn": 0.4, "pitch": 36, "vel": 112})
            for clap in (1.0, 3.0):
                notes.append({"start_qn": b + clap, "len_qn": 0.35, "pitch": 39, "vel": 105})
            for h in range(8):
                notes.append({"start_qn": b + h * 0.5, "len_qn": 0.2, "pitch": 42, "vel": 68 if h % 2 == 0 else 95})
    else:
        raise ValueError(
            f"Unknown preset '{preset}'. Available: vinahouse_kick, vinahouse_offbeat_bass, "
            "edm_four_on_floor, edm_buildup_snare, lofi_boom_bap, lofi_chords, pop_remix_groove"
        )
    return notes


REMIX_FX_CHAINS: dict[str, list[dict[str, Any]]] = {
    "vocal_remix": [
        {"fx_name": "ReaEQ (Cockos)", "params": []},
        {"fx_name": "ReaComp (Cockos)", "params": [{"param_name": "Thresh", "value": 0.7}, {"param_name": "Ratio", "value": 0.18}]},
        {"fx_name": "ReaDelay (Cockos)", "params": [{"param_name": "Wet", "value": 0.25}]},
    ],
    "bass_punch": [
        {"fx_name": "ReaEQ (Cockos)", "params": []},
        {"fx_name": "ReaComp (Cockos)", "params": [{"param_name": "Thresh", "value": 0.72}, {"param_name": "Ratio", "value": 0.2}]},
    ],
    "kick_tight": [
        {"fx_name": "ReaEQ (Cockos)", "params": []},
        {"fx_name": "ReaComp (Cockos)", "params": [{"param_name": "Thresh", "value": 0.75}, {"param_name": "Ratio", "value": 0.22}]},
    ],
    "master_club": [
        {"fx_name": "ReaEQ (Cockos)", "params": []},
        {"fx_name": "ReaComp (Cockos)", "params": [{"param_name": "Thresh", "value": 0.85}, {"param_name": "Ratio", "value": 0.12}]},
        {"fx_name": "ReaLimit (Cockos)", "params": [{"param_name": "Threshold", "value": 0.9}, {"param_name": "Ceiling", "value": 0.95}]},
    ],
    "master_lofi": [
        {"fx_name": "ReaEQ (Cockos)", "params": []},
        {"fx_name": "ReaLimit (Cockos)", "params": [{"param_name": "Threshold", "value": 0.88}, {"param_name": "Ceiling", "value": 0.92}]},
    ],
    "buildup_filter_sweep": [
        {"fx_name": "ReaEQ (Cockos)", "params": []},
    ],
}


def align_audio_to_downbeat(
    file_path: str,
    output_path: Optional[str] = None,
    bpm: Optional[float] = None,
) -> dict[str, Any]:
    """Detect first strong beat and trim leading pre-beat silence/offset with a 5ms fade-in."""
    src = Path(file_path)
    if not src.exists():
        raise FileNotFoundError(f"Audio file not found: {file_path}")

    y_mono, sr_a = librosa.load(str(src), sr=22050, mono=True)
    kwargs: dict[str, Any] = {"y": y_mono, "sr": sr_a}
    if bpm:
        kwargs["start_bpm"] = float(bpm)
    tempo, beat_frames = librosa.beat.beat_track(**kwargs)
    det_bpm = float(np.atleast_1d(tempo)[0])
    beat_times = librosa.frames_to_time(beat_frames, sr=sr_a)
    offset_sec = float(beat_times[0]) if len(beat_times) > 0 else 0.0

    data, sr = sf.read(str(src), always_2d=True)
    trim_samples = max(0, int(round(offset_sec * sr)))
    if trim_samples >= len(data):
        trim_samples = 0
        offset_sec = 0.0
    aligned = data[trim_samples:].copy()
    fade_len = min(int(0.005 * sr), len(aligned))
    if fade_len > 0:
        fade = np.linspace(0.0, 1.0, fade_len)[:, None]
        aligned[:fade_len] *= fade

    out = Path(output_path) if output_path else src.with_name(f"{src.stem}_aligned.wav")
    out.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(out), aligned, sr, subtype="PCM_24")
    return {
        "source": str(src),
        "aligned_path": str(out),
        "offset_sec": round(offset_sec, 4),
        "bpm": round(det_bpm, 2),
        "duration_sec": round(len(aligned) / sr, 2),
    }


def separate_roformer(
    file_path: str,
    output_dir: str = r"D:\REAPER_Remix\Stems\roformer",
    model_filename: str = "model_bs_roformer_ep_317_sdr_12.9755.ckpt",
) -> dict[str, Any]:
    """Separate vocals & instrumental using BS-RoFormer via audio-separator in a clean subprocess."""
    src = Path(file_path)
    if not src.exists():
        raise FileNotFoundError(f"Audio file not found: {file_path}")

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    model_dir = Path(r"C:\Tools\reaper-mcp\models")
    model_dir.mkdir(parents=True, exist_ok=True)

    runner = (
        "import json, sys; "
        "from audio_separator.separator import Separator; "
        f"sep = Separator(output_dir={repr(str(out_dir))}, model_file_dir={repr(str(model_dir))}, output_format='WAV'); "
        f"sep.load_model(model_filename={repr(model_filename)}); "
        f"files = sep.separate({repr(str(src))}); "
        "print('__ROFORMER_RESULT__' + json.dumps(files))"
    )
    proc = subprocess.run(
        [sys.executable, "-c", runner],
        capture_output=True,
        text=True,
        timeout=900,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"BS-RoFormer failed:\n{proc.stderr[-1200:]}\n{proc.stdout[-500:]}")

    rel_files: list[str] = []
    for line in proc.stdout.splitlines():
        if line.startswith("__ROFORMER_RESULT__"):
            import json
            rel_files = json.loads(line[len("__ROFORMER_RESULT__") :])

    stems: dict[str, str] = {}
    for rf in rel_files:
        p = Path(rf)
        if not p.is_absolute():
            p = out_dir / p
        low = p.name.lower()
        if "instrumental" in low or "no_vocals" in low:
            stems["instrumental"] = str(p)
        elif "vocal" in low:
            stems["vocals"] = str(p)
        else:
            stems[p.stem] = str(p)

    return {
        "source": str(src),
        "model": model_filename,
        "output_dir": str(out_dir),
        "stems": stems,
    }


def master_audio_file(
    input_wav: str,
    output_wav: str,
    target_lufs: float = -10.0,
    true_peak_db: float = -1.0,
    export_mp3: bool = True,
) -> dict[str, Any]:
    """Apply 30Hz HPF, ITU-R BS.1770 LUFS loudness normalization, smooth limiting, and optional 320k MP3 export."""
    import pyloudnorm as pyln
    from scipy.signal import butter, sosfilt

    src = Path(input_wav)
    if not src.exists():
        raise FileNotFoundError(f"Audio file not found: {input_wav}")

    data, sr = sf.read(str(src), always_2d=True)
    # 30 Hz sub-rumble high-pass filter
    sos = butter(2, 30.0, btype="highpass", fs=sr, output="sos")
    clean = sosfilt(sos, data, axis=0)

    meter = pyln.Meter(sr)
    lufs_before = float(meter.integrated_loudness(clean))
    ceil_lin = 10.0 ** (true_peak_db / 20.0)
    drive_db = target_lufs - lufs_before
    limited = clean
    lufs_after = lufs_before
    for _ in range(3):
        gained = clean * (10.0 ** (drive_db / 20.0))
        limited = ceil_lin * np.tanh(gained / max(ceil_lin, 1e-6))
        peak_after = float(np.max(np.abs(limited)))
        if peak_after > ceil_lin:
            limited = limited * (ceil_lin / peak_after)
        lufs_after = float(meter.integrated_loudness(limited))
        err = target_lufs - lufs_after
        if abs(err) <= 0.15:
            break
        drive_db += err

    peak_db_after = round(20.0 * np.log10(max(float(np.max(np.abs(limited))), 1e-10)), 2)

    out_wav_path = Path(output_wav)
    out_wav_path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(out_wav_path), limited, sr, subtype="PCM_24")

    mp3_path_str: Optional[str] = None
    if export_mp3:
        mp3_path = out_wav_path.with_suffix(".mp3")
        proc = subprocess.run(
            ["ffmpeg", "-y", "-i", str(out_wav_path), "-b:a", "320k", str(mp3_path)],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if proc.returncode == 0 and mp3_path.exists():
            mp3_path_str = str(mp3_path)

    return {
        "input_wav": str(src),
        "output_wav": str(out_wav_path),
        "output_mp3": mp3_path_str,
        "lufs_before": round(lufs_before, 2),
        "lufs_after": round(lufs_after, 2),
        "true_peak_db": peak_db_after,
    }


def extract_polyphonic_midi(
    file_path: str,
    bpm: float = 128.0,
    output_mid: Optional[str] = None,
    onset_threshold: float = 0.5,
    frame_threshold: float = 0.3,
    min_note_len_ms: float = 80.0,
) -> dict[str, Any]:
    """Extract polyphonic MIDI from audio using Spotify basic-pitch ONNX model (no TensorFlow needed)."""
    import contextlib
    import io
    import logging

    src = Path(file_path)
    if not src.exists():
        raise FileNotFoundError(f"Audio file not found: {file_path}")

    # Suppress basic_pitch root logger warnings on import so MCP stdout stays clean
    prev_level = logging.getLogger().level
    logging.getLogger().setLevel(logging.ERROR)
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            import basic_pitch
            import onnxruntime as ort
            from basic_pitch.constants import AUDIO_N_SAMPLES, AUDIO_SAMPLE_RATE, FFT_HOP
            from basic_pitch.note_creation import model_output_to_notes
    finally:
        logging.getLogger().setLevel(prev_level)

    onnx_path = Path(basic_pitch.__file__).parent / "saved_models" / "icassp_2022" / "nmp.onnx"
    if not onnx_path.exists():
        raise FileNotFoundError(f"basic-pitch ONNX model not found at {onnx_path}")

    y, _ = librosa.load(str(src), sr=AUDIO_SAMPLE_RATE, mono=True)
    # Pad & window into AUDIO_N_SAMPLES chunks with overlap (30 frames)
    n_overlap_frames = 30
    overlap_len = n_overlap_frames * FFT_HOP
    hop_samples = AUDIO_N_SAMPLES - overlap_len
    n_samples_orig = len(y)
    pad_front = overlap_len // 2
    y_pad = np.pad(y, (pad_front, AUDIO_N_SAMPLES))

    sess = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    in_name = sess.get_inputs()[0].name
    out_names = [o.name for o in sess.get_outputs()]

    notes_chunks, onsets_chunks, contours_chunks = [], [], []
    for start in range(0, n_samples_orig + overlap_len, hop_samples):
        chunk = y_pad[start : start + AUDIO_N_SAMPLES]
        if len(chunk) < AUDIO_N_SAMPLES:
            chunk = np.pad(chunk, (0, AUDIO_N_SAMPLES - len(chunk)))
        x = chunk[None, :, None].astype(np.float32)
        outs = dict(zip(out_names, sess.run(out_names, {in_name: x})))
        # nmp.onnx outputs: StatefulPartitionedCall:0=contour(264), :1=note(88), :2=onset(88)
        c_arr = outs.get("StatefulPartitionedCall:0")
        n_arr = outs.get("StatefulPartitionedCall:1")
        o_arr = outs.get("StatefulPartitionedCall:2")
        if c_arr is not None:
            c_arr = c_arr[0]
        if n_arr is not None:
            n_arr = n_arr[0]
        if o_arr is not None:
            o_arr = o_arr[0]
        if c_arr is None or n_arr is None or o_arr is None:
            vals = [v[0] for v in outs.values()]
            vals_88 = [v for v in vals if v.shape[-1] == 88]
            vals_264 = [v for v in vals if v.shape[-1] != 88]
            c_arr = vals_264[0]
            o_arr, n_arr = vals_88[0], vals_88[1]
        half_ov = n_overlap_frames // 2
        notes_chunks.append(n_arr[half_ov:-half_ov])
        onsets_chunks.append(o_arr[half_ov:-half_ov])
        contours_chunks.append(c_arr[half_ov:-half_ov])

    model_out = {
        "note": np.concatenate(notes_chunks, axis=0),
        "onset": np.concatenate(onsets_chunks, axis=0),
        "contour": np.concatenate(contours_chunks, axis=0),
    }
    min_note_frames = max(1, int(round(min_note_len_ms / 11.6)))
    midi_obj, note_events = model_output_to_notes(
        model_out,
        onset_thresh=onset_threshold,
        frame_thresh=frame_threshold,
        min_note_len=min_note_frames,
    )

    out_mid = Path(output_mid) if output_mid else src.with_suffix(".mid")
    out_mid.parent.mkdir(parents=True, exist_ok=True)
    midi_obj.write(str(out_mid))

    qn_per_sec = float(bpm) / 60.0
    reaper_notes = []
    for st_s, en_s, pitch, amp, _ in note_events:
        len_qn = max(0.05, (en_s - st_s) * qn_per_sec)
        reaper_notes.append({
            "start_qn": round(st_s * qn_per_sec, 4),
            "len_qn": round(len_qn, 4),
            "pitch": int(pitch),
            "vel": int(max(30, min(127, round(amp * 127)))),
        })

    return {
        "source": str(src),
        "midi_path": str(out_mid),
        "note_count": len(reaper_notes),
        "notes": reaper_notes,
    }
