import json
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from scipy.signal import butter, lfilter, sosfilt

from audio_tools import master_audio_file

SR = 48000
RENDER_DIR = Path(r"D:\REAPER_Remix\Renders")
RENDER_DIR.mkdir(parents=True, exist_ok=True)


def midi_to_hz(midi: float) -> float:
    return 440.0 * (2.0 ** ((midi - 69.0) / 12.0))


def polyblep_saw(phase: np.ndarray, dt: np.ndarray | float) -> np.ndarray:
    """Anti-aliased sawtooth in [-1, 1] for phase in [0, 1)."""
    y = 2.0 * phase - 1.0
    # Rising edge at phase ~ 0
    m1 = phase < dt
    if np.any(m1):
        t = phase[m1] / (dt[m1] if isinstance(dt, np.ndarray) else dt)
        y[m1] -= t + t - t * t - 1.0
    m2 = phase > (1.0 - dt)
    if np.any(m2):
        t = (phase[m2] - 1.0) / (dt[m2] if isinstance(dt, np.ndarray) else dt)
        y[m2] -= t * t + t + t + 1.0
    return y


def polyblep_square(phase: np.ndarray, dt: np.ndarray | float) -> np.ndarray:
    """Anti-aliased square wave in [-1, 1] for phase in [0, 1)."""
    y = np.where(phase < 0.5, 1.0, -1.0)
    y = y + polyblep_saw(phase, dt) * 0.0  # keep shape
    m1 = phase < dt
    if np.any(m1):
        t = phase[m1] / (dt[m1] if isinstance(dt, np.ndarray) else dt)
        y[m1] += t + t - t * t - 1.0
    m2 = phase > (1.0 - dt)
    if np.any(m2):
        t = (phase[m2] - 1.0) / (dt[m2] if isinstance(dt, np.ndarray) else dt)
        y[m2] += t * t + t + t + 1.0
    p2 = (phase + 0.5) % 1.0
    m3 = p2 < dt
    if np.any(m3):
        t = p2[m3] / (dt[m3] if isinstance(dt, np.ndarray) else dt)
        y[m3] -= t + t - t * t - 1.0
    m4 = p2 > (1.0 - dt)
    if np.any(m4):
        t = (p2[m4] - 1.0) / (dt[m4] if isinstance(dt, np.ndarray) else dt)
        y[m4] -= t * t + t + t + 1.0
    return y


def biquad_lpf_coeffs(fc: float, q: float) -> tuple[np.ndarray, np.ndarray]:
    fc = float(np.clip(fc, 35.0, SR * 0.44))
    q = float(np.clip(q, 0.5, 10.0))
    w0 = 2.0 * np.pi * fc / SR
    cosw = np.cos(w0)
    alpha = np.sin(w0) / (2.0 * q)
    b0 = (1.0 - cosw) * 0.5
    b1 = 1.0 - cosw
    b2 = (1.0 - cosw) * 0.5
    a0 = 1.0 + alpha
    a1 = -2.0 * cosw
    a2 = 1.0 - alpha
    return np.array([b0 / a0, b1 / a0, b2 / a0]), np.array([1.0, a1 / a0, a2 / a0])


def time_varying_lpf(stereo: np.ndarray, cutoff_curve: np.ndarray, q: float = 0.85) -> np.ndarray:
    """Block-based resonant biquad LPF (256-sample blocks) preserving filter state smoothly."""
    n = len(stereo)
    out = np.zeros_like(stereo)
    blk = 256
    zi_l = np.zeros(2, dtype=np.float64)
    zi_r = np.zeros(2, dtype=np.float64)
    for s in range(0, n, blk):
        e = min(n, s + blk)
        fc = float(cutoff_curve[(s + e) // 2])
        b, a = biquad_lpf_coeffs(fc, q)
        out[s:e, 0], zi_l = lfilter(b, a, stereo[s:e, 0], zi=zi_l)
        out[s:e, 1], zi_r = lfilter(b, a, stereo[s:e, 1], zi=zi_r)
    return out.astype(np.float32)


def add_ping_pong_delay(stereo: np.ndarray, delay_sec: float, feedback: float = 0.36, mix: float = 0.28) -> np.ndarray:
    d = max(1, int(round(delay_sec * SR)))
    out = stereo.copy()
    buf_l = np.zeros(len(stereo), dtype=np.float32)
    buf_r = np.zeros(len(stereo), dtype=np.float32)
    # 4 clean ping-pong taps for zero-loop speed
    g = 1.0
    for tap in range(1, 5):
        off = tap * d
        if off >= len(stereo):
            break
        g *= feedback
        if tap % 2 == 1:
            buf_r[off:] += stereo[:-off, 0] * g
            buf_l[off:] += stereo[:-off, 1] * (g * 0.45)
        else:
            buf_l[off:] += stereo[:-off, 1] * g
            buf_r[off:] += stereo[:-off, 0] * (g * 0.45)
    out[:, 0] += buf_l * mix
    out[:, 1] += buf_r * mix
    return out


def add_stereo_reverb(stereo: np.ndarray, mix: float = 0.24, decay: float = 0.65) -> np.ndarray:
    """Fast lush stereo multi-tap reverb with high-frequency damping."""
    taps_ms = [23, 37, 53, 79, 113, 151, 197, 251, 311, 389]
    wet = np.zeros_like(stereo)
    for idx, ms in enumerate(taps_ms):
        off = int(round(ms * 0.001 * SR))
        if off >= len(stereo):
            continue
        g = (decay ** (idx * 0.65)) * 0.26
        if idx % 2 == 0:
            wet[off:, 0] += stereo[:-off, 0] * g + stereo[:-off, 1] * (g * 0.4)
            wet[off:, 1] += stereo[:-off, 1] * (g * 0.5)
        else:
            wet[off:, 1] += stereo[:-off, 1] * g + stereo[:-off, 0] * (g * 0.4)
            wet[off:, 0] += stereo[:-off, 0] * (g * 0.5)
    sos = butter(1, 5200.0, btype="lowpass", fs=SR, output="sos")
    wet = sosfilt(sos, wet, axis=0).astype(np.float32)
    return stereo + wet * mix


def apply_sidechain_curve(stereo: np.ndarray, kick_times_sec: list[float], depth: float = 0.72, release_sec: float = 0.14) -> np.ndarray:
    env = np.ones(len(stereo), dtype=np.float32)
    rel_n = int(round(release_sec * SR))
    atk_n = int(round(0.004 * SR))
    t_rel = np.linspace(0.0, 1.0, rel_n, dtype=np.float32)
    duck_shape = 1.0 - depth * np.exp(-t_rel * 3.4)
    for kt in kick_times_sec:
        i0 = int(round(kt * SR))
        if i0 < 0 or i0 >= len(env):
            continue
        # Quick 4ms fade down
        a_end = min(len(env), i0 + atk_n)
        if a_end > i0:
            env[i0:a_end] = np.minimum(env[i0:a_end], np.linspace(1.0, 1.0 - depth, a_end - i0, dtype=np.float32))
        r_start = a_end
        r_end = min(len(env), r_start + rel_n)
        if r_end > r_start:
            env[r_start:r_end] = np.minimum(env[r_start:r_end], duck_shape[: r_end - r_start])
    return stereo * env[:, None]


def synth_supersaw_note(
    freq: float,
    dur_s: float,
    vel: float,
    rng: np.random.Generator,
    detune_cents: float = 24.0,
    attack_s: float = 0.008,
    release_s: float = 0.08,
    sub_mix: float = 0.22,
) -> np.ndarray:
    n = max(64, int(round((dur_s + release_s) * SR)))
    t = np.arange(n, dtype=np.float64) / SR
    detunes = [-1.0, -0.62, -0.31, 0.0, 0.31, 0.62, 1.0]
    pans = [-0.85, -0.55, -0.25, 0.0, 0.25, 0.55, 0.85]
    out = np.zeros((n, 2), dtype=np.float64)

    for dc, pan in zip(detunes, pans):
        f = freq * (2.0 ** ((dc * detune_cents) / 1200.0))
        dt = f / SR
        ph0 = rng.random()
        ph = (ph0 + f * t) % 1.0
        osc = polyblep_saw(ph, dt)
        gl = np.sqrt(0.5 * (1.0 - pan))
        gr = np.sqrt(0.5 * (1.0 + pan))
        out[:, 0] += osc * gl
        out[:, 1] += osc * gr

    out /= len(detunes) ** 0.65
    if sub_mix > 0:
        sub = np.sin(2.0 * np.pi * (freq * 0.5) * t) * sub_mix
        out[:, 0] += sub
        out[:, 1] += sub

    # ADSR envelope
    env = np.ones(n, dtype=np.float64)
    atk_n = min(n, max(1, int(round(attack_s * SR))))
    rel_n = min(n, max(1, int(round(release_s * SR))))
    env[:atk_n] = np.linspace(0.0, 1.0, atk_n)
    env[-rel_n:] = np.linspace(1.0, 0.0, rel_n)
    return (out * env[:, None] * vel).astype(np.float32)


def synth_pluck_note(freq: float, dur_s: float, vel: float, rng: np.random.Generator, bright: float = 1.0) -> np.ndarray:
    n = max(64, int(round((dur_s + 0.14) * SR)))
    t = np.arange(n, dtype=np.float64) / SR
    out = np.zeros((n, 2), dtype=np.float64)
    for dc, pan in ((-10.0, -0.5), (0.0, 0.0), (10.0, 0.5)):
        f = freq * (2.0 ** (dc / 1200.0))
        ph = (rng.random() + f * t) % 1.0
        osc = 0.65 * polyblep_saw(ph, f / SR) + 0.35 * polyblep_square(ph, f / SR)
        out[:, 0] += osc * np.sqrt(0.5 * (1.0 - pan))
        out[:, 1] += osc * np.sqrt(0.5 * (1.0 + pan))
    out *= 0.45
    # Pluck snappy filter envelope approximated with dynamic LPF in 3 chunks + amp exp decay
    amp_env = np.exp(-t / max(0.08, min(0.28, dur_s * 0.85)))
    atk_n = min(n, int(0.003 * SR))
    amp_env[:atk_n] = np.linspace(0.0, 1.0, atk_n)
    amp_env[-int(0.02 * SR):] *= np.linspace(1.0, 0.0, int(0.02 * SR))
    cutoff = 380.0 + 4800.0 * bright * np.exp(-t / 0.09)
    filtered = time_varying_lpf(out.astype(np.float32), cutoff, q=1.4)
    return (filtered * amp_env[:, None] * vel).astype(np.float32)


def synth_bass_note(
    freq: float,
    dur_s: float,
    vel: float,
    style: str,
    cutoff_hz: float = 900.0,
    res_q: float = 1.2,
) -> np.ndarray:
    n = max(64, int(round((dur_s + 0.03) * SR)))
    t = np.arange(n, dtype=np.float64) / SR
    ph = (freq * t) % 1.0
    sub = np.sin(2.0 * np.pi * freq * t)
    if style == "acid303":
        raw = 0.75 * polyblep_saw(ph, freq / SR) + 0.25 * polyblep_square(ph, freq / SR)
        fc_curve = np.clip(cutoff_hz * (0.35 + 2.4 * np.exp(-t / 0.075)), 120.0, 9500.0)
        flt = time_varying_lpf(np.column_stack([raw, raw]).astype(np.float32), fc_curve, q=res_q)
        driven = np.tanh(flt * 2.2) * 0.55 + np.column_stack([sub, sub]).astype(np.float32) * 0.52
    else:
        # Punchy Vinahouse offbeat bass (round sub + warm midrange punch)
        mid = 0.7 * polyblep_saw(ph, freq / SR) + 0.3 * polyblep_saw((2.0 * ph) % 1.0, 2.0 * freq / SR)
        fc_curve = np.clip(cutoff_hz * (0.45 + 1.5 * np.exp(-t / 0.06)), 140.0, 4200.0)
        flt = time_varying_lpf(np.column_stack([mid, mid]).astype(np.float32), fc_curve, q=1.1)
        driven = np.tanh(flt * 1.4) * 0.45 + np.column_stack([sub, sub]).astype(np.float32) * 0.65

    env = np.ones(n, dtype=np.float32)
    atk = min(n, int(0.004 * SR))
    rel = min(n, int(0.025 * SR))
    env[:atk] = np.linspace(0.0, 1.0, atk, dtype=np.float32)
    env[-rel:] = np.linspace(1.0, 0.0, rel, dtype=np.float32)
    return driven * env[:, None] * vel


def place_stereo(buf: np.ndarray, clip: np.ndarray, pos_s: float, gain: float = 1.0) -> None:
    i = int(round(pos_s * SR))
    if i < 0 or i >= len(buf):
        return
    m = min(len(clip), len(buf) - i)
    buf[i : i + m] += clip[:m] * gain


# ============================================================================
# Drum & FX Generators
# ============================================================================
def build_drum_palette(style: str, rng: np.random.Generator) -> dict[str, np.ndarray]:
    # Kick
    tk = np.arange(int(0.30 * SR)) / SR
    if style == "euphoric":
        f_k = 48.0 + 145.0 * np.exp(-tk / 0.028)
        k_body = np.sin(2.0 * np.pi * np.cumsum(f_k) / SR) * np.exp(-tk / 0.13)
        k_clk = np.sin(2.0 * np.pi * 1750.0 * tk) * np.exp(-tk / 0.004) * 0.42
        kick = np.tanh((k_body + k_clk) * 1.65) * 0.92
    else:
        # Tight punchy Dark/Acid techno kick
        f_k = 44.0 + 170.0 * np.exp(-tk / 0.022)
        k_body = np.sin(2.0 * np.pi * np.cumsum(f_k) / SR) * np.exp(-tk / 0.115)
        k_clk = np.sin(2.0 * np.pi * 2100.0 * tk) * np.exp(-tk / 0.003) * 0.50
        kick = np.tanh((k_body + k_clk) * 1.95) * 0.92
    kick_st = np.column_stack([kick, kick]).astype(np.float32)

    # Clap (stereo multi-burst)
    tc = np.arange(int(0.26 * SR)) / SR
    nz_l = sosfilt(butter(2, [850, 8200], btype="bandpass", fs=SR, output="sos"), rng.standard_normal(len(tc)))
    nz_r = sosfilt(butter(2, [850, 8200], btype="bandpass", fs=SR, output="sos"), rng.standard_normal(len(tc)))
    b_l, b_r = np.zeros_like(tc), np.zeros_like(tc)
    for d in (0.0, 0.011, 0.023):
        idx = int(d * SR)
        b_l[idx:] += np.exp(-tc[: len(tc) - idx] / 0.012)
        b_r[idx + 40 :] += np.exp(-tc[: len(tc) - idx - 40] / 0.012)
    clap_st = add_stereo_reverb(
        np.column_stack([nz_l * (0.45 * np.exp(-tc / 0.055) + 0.6 * b_l), nz_r * (0.45 * np.exp(-tc / 0.055) + 0.6 * b_r)]).astype(np.float32),
        mix=0.22,
        decay=0.5,
    )

    # Snare (tight for fills/build)
    tsn = np.arange(int(0.18 * SR)) / SR
    sn_tone = np.sin(2.0 * np.pi * (205.0 if style == "euphoric" else 185.0) * tsn * np.exp(-tsn * 2.4)) * np.exp(-tsn / 0.045) * 0.6
    sn_nz = sosfilt(butter(2, [1100, 9500], btype="bandpass", fs=SR, output="sos"), rng.standard_normal(len(tsn)))
    sn = sn_tone + sn_nz * np.exp(-tsn / 0.042) * 0.72
    snare_st = np.column_stack([sn, sn]).astype(np.float32)

    # Closed Hat, Open Hat, Ride
    thc = np.arange(int(0.065 * SR)) / SR
    hh_c = sosfilt(butter(3, 8200, btype="highpass", fs=SR, output="sos"), rng.standard_normal(len(thc))) * np.exp(-thc / 0.016) * 0.6
    tho = np.arange(int(0.24 * SR)) / SR
    hh_o = sosfilt(butter(3, 7000, btype="highpass", fs=SR, output="sos"), rng.standard_normal(len(tho))) * np.exp(-tho / 0.078) * 0.68
    trd = np.arange(int(0.38 * SR)) / SR
    rd_metal = (np.sin(2 * np.pi * 3400 * trd) * 0.12 + np.sin(2 * np.pi * 5180 * trd) * 0.1) * np.exp(-trd / 0.14)
    rd_nz = sosfilt(butter(2, [5500, 14500], btype="bandpass", fs=SR, output="sos"), rng.standard_normal(len(trd))) * np.exp(-trd / 0.11) * 0.55
    ride = rd_metal + rd_nz

    return {
        "kick": kick_st,
        "clap": clap_st,
        "snare": snare_st,
        "hh_closed": np.column_stack([hh_c * 0.9, hh_c * 1.1]).astype(np.float32),
        "hh_open": np.column_stack([hh_o * 1.05, hh_o * 0.95]).astype(np.float32),
        "ride": np.column_stack([ride * 0.85, ride * 1.15]).astype(np.float32),
    }


def make_riser_fx(dur_s: float, rng: np.random.Generator) -> np.ndarray:
    n = int(round(dur_s * SR))
    tr = np.linspace(0.0, 1.0, n)
    f = 130.0 * (10.0 ** tr)
    tone = np.sin(2.0 * np.pi * np.cumsum(f) / SR) * 0.25
    nz_l = sosfilt(butter(2, 1600, btype="highpass", fs=SR, output="sos"), rng.standard_normal(n))
    nz_r = sosfilt(butter(2, 1600, btype="highpass", fs=SR, output="sos"), rng.standard_normal(n))
    st = np.column_stack([tone + nz_l * 0.35, tone + nz_r * 0.35]).astype(np.float32) * (tr[:, None] ** 1.9)
    return add_stereo_reverb(st, mix=0.2, decay=0.6)


def make_downlifter_fx(dur_s: float, rng: np.random.Generator) -> np.ndarray:
    n = int(round(dur_s * SR))
    tr = np.linspace(0.0, 1.0, n)
    f = 1200.0 * ((1.0 / 12.0) ** tr)
    tone = np.sin(2.0 * np.pi * np.cumsum(f) / SR) * 0.22
    nz = sosfilt(butter(2, 1200, btype="highpass", fs=SR, output="sos"), rng.standard_normal(n)) * 0.32
    env = np.exp(-tr * 3.5)
    return np.column_stack([tone + nz, tone + nz]).astype(np.float32) * env[:, None]


def make_crash_impact(dur_s: float, rng: np.random.Generator) -> np.ndarray:
    n = int(round(dur_s * SR))
    ti = np.arange(n) / SR
    cl = sosfilt(butter(2, 3200, btype="highpass", fs=SR, output="sos"), rng.standard_normal(n)) * np.exp(-ti / 0.85) * 0.55
    cr = sosfilt(butter(2, 3200, btype="highpass", fs=SR, output="sos"), rng.standard_normal(n)) * np.exp(-ti / 0.85) * 0.55
    boom = np.sin(2.0 * np.pi * np.cumsum(88.0 * np.exp(-ti / 0.32) + 34.0) / SR) * np.exp(-ti / 0.7) * 0.6
    return np.column_stack([cl + boom, cr + boom]).astype(np.float32)


# ============================================================================
# Composition Blueprints (72 Bars = 6 Sections)
# ============================================================================
def section_of_bar(bar: int) -> str:
    # 0-based bar 0..71
    if bar < 8:
        return "intro"
    if bar < 16:
        return "build1"
    if bar < 32:
        return "drop1"
    if bar < 48:
        return "break"
    if bar < 56:
        return "build2"
    return "drop2"


def generate_track(track_cfg: dict[str, Any]) -> dict[str, Any]:
    name = track_cfg["name"]
    style = track_cfg["style"]  # "euphoric" | "acid"
    bpm = float(track_cfg["bpm"])
    out_dir = Path(track_cfg["out_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(track_cfg["seed"])

    beat_s = 60.0 / bpm
    bar_s = 4.0 * beat_s
    total_bars = 72
    total_dur = total_bars * bar_s
    n_samples = int(round((total_dur + 2.0) * SR))

    drums = build_drum_palette(style, rng)
    buf_kick = np.zeros((n_samples, 2), dtype=np.float32)
    buf_clap = np.zeros((n_samples, 2), dtype=np.float32)
    buf_hats = np.zeros((n_samples, 2), dtype=np.float32)
    buf_bass = np.zeros((n_samples, 2), dtype=np.float32)
    buf_chords = np.zeros((n_samples, 2), dtype=np.float32)
    buf_arp = np.zeros((n_samples, 2), dtype=np.float32)
    buf_lead = np.zeros((n_samples, 2), dtype=np.float32)
    buf_fx = np.zeros((n_samples, 2), dtype=np.float32)

    midi_bass, midi_chords, midi_arp, midi_lead = [], [], [], []
    kick_times: list[float] = []

    if style == "euphoric":
        # Gm -> Eb -> Bb -> F
        prog_chords = [
            (43, [55, 58, 62, 67]),  # Gm (root G2=43)
            (39, [51, 55, 58, 63]),  # Eb
            (46, [58, 62, 65, 70]),  # Bb
            (41, [53, 57, 60, 65]),  # F
        ]
        # Catchy 4-bar euphoric hook (relative QN 0..16)
        lead_motif = [
            (0.0, 0.45, 74), (0.75, 0.45, 74), (1.5, 0.45, 79), (2.25, 0.45, 77), (3.0, 0.45, 74), (3.5, 0.4, 70),
            (4.0, 0.45, 75), (4.75, 0.45, 75), (5.5, 0.45, 79), (6.25, 0.45, 77), (7.0, 0.45, 75), (7.5, 0.4, 74),
            (8.0, 0.45, 77), (8.75, 0.45, 77), (9.5, 0.45, 82), (10.25, 0.45, 81), (11.0, 0.45, 79), (11.5, 0.4, 77),
            (12.0, 0.45, 77), (12.75, 0.45, 75), (13.5, 0.45, 74), (14.25, 0.45, 72), (15.0, 0.75, 74),
        ]
    else:
        # Dark / Acid Club: F#m -> G -> F#m -> E (Phrygian tension)
        prog_chords = [
            (42, [54, 57, 61, 66]),  # F#m (root F#2=42)
            (43, [55, 59, 62, 67]),  # G
            (42, [54, 57, 61, 66]),  # F#m
            (40, [52, 56, 59, 64]),  # E
        ]
        # Syncopated dark/acid motif (relative QN 0..16)
        lead_motif = [
            (0.0, 0.35, 66), (0.75, 0.35, 66), (1.5, 0.4, 67), (2.5, 0.35, 66), (3.25, 0.35, 73),
            (4.0, 0.35, 67), (4.75, 0.35, 67), (5.5, 0.4, 71), (6.5, 0.35, 67), (7.25, 0.35, 66),
            (8.0, 0.35, 66), (8.5, 0.35, 69), (9.5, 0.4, 73), (10.5, 0.35, 71), (11.25, 0.35, 69),
            (12.0, 0.35, 64), (12.75, 0.35, 67), (13.5, 0.4, 66), (14.5, 0.35, 64), (15.25, 0.55, 61),
        ]

    # 1. Drums & FX Arrangement
    for bar in range(total_bars):
        sec = section_of_bar(bar)
        t_bar = bar * bar_s

        # Kick placement
        if sec == "intro":
            if (style == "acid" and bar >= 2) or (style == "euphoric" and bar >= 4):
                for b in range(4):
                    kt = t_bar + b * beat_s
                    place_stereo(buf_kick, drums["kick"], kt, 0.85)
                    kick_times.append(kt)
        elif sec in ("drop1", "drop2"):
            for b in range(4):
                # Skip last beat of bar 32 for fill breath
                if bar in (31, 71) and b == 3:
                    continue
                kt = t_bar + b * beat_s
                place_stereo(buf_kick, drums["kick"], kt, 0.96)
                kick_times.append(kt)
        elif sec == "build1":
            if bar < 15:
                step = 1 if bar < 12 else 0.5
                t = 0.0
                while t < 4.0 - 1e-6:
                    kt = t_bar + t * beat_s
                    place_stereo(buf_kick, drums["kick"], kt, 0.78)
                    t += step
        elif sec == "build2":
            if bar < 55:
                step = 1 if bar < 52 else 0.5
                t = 0.0
                while t < 4.0 - 1e-6:
                    kt = t_bar + t * beat_s
                    place_stereo(buf_kick, drums["kick"], kt, 0.82)
                    t += step

        # Clap / Snare / Build-up Rolls / Fills
        if sec in ("drop1", "drop2"):
            for b in (1, 3):
                place_stereo(buf_clap, drums["clap"], t_bar + b * beat_s, 0.88)
            if bar in (23, 31, 63, 71):  # Bar-end fills
                for step_off, g in ((2.5, 0.55), (3.0, 0.7), (3.25, 0.78), (3.5, 0.88), (3.75, 0.96)):
                    place_stereo(buf_clap, drums["snare"], t_bar + step_off * beat_s, g)
        elif sec in ("build1", "build2"):
            rel_b = bar - (8 if sec == "build1" else 48)
            if rel_b < 4:
                step = 0.5
            elif rel_b < 6:
                step = 0.25
            else:
                step = 0.125
            t = 0.0
            limit = 3.0 if rel_b == 7 else 4.0  # Pre-drop breath on beat 4 of bar 16 / 56
            while t < limit - 1e-6:
                prog = (rel_b * 4 + t) / 31.0
                place_stereo(buf_clap, drums["snare"], t_bar + t * beat_s, 0.25 + 0.7 * prog)
                t += step
        elif sec == "intro" and bar >= 4:
            for b in (1, 3):
                place_stereo(buf_clap, drums["clap"], t_bar + b * beat_s, 0.55)

        # Hats & Ride
        if sec == "intro" and bar >= 2:
            for s16 in range(16):
                if s16 % 4 == 2 or (style == "acid" and s16 % 2 == 0):
                    place_stereo(buf_hats, drums["hh_closed"], t_bar + s16 * (beat_s / 4.0), 0.5)
        elif sec in ("drop1", "drop2"):
            for b in range(4):
                place_stereo(buf_hats, drums["hh_open"], t_bar + (b + 0.5) * beat_s, 0.82)
                if style == "acid" or sec == "drop2":
                    for sub in (0.25, 0.75):
                        place_stereo(buf_hats, drums["hh_closed"], t_bar + (b + sub) * beat_s, 0.45)
                if sec == "drop2":
                    place_stereo(buf_hats, drums["ride"], t_bar + b * beat_s, 0.52)
                    place_stereo(buf_hats, drums["ride"], t_bar + (b + 0.5) * beat_s, 0.34)

    # FX Events (Risers, Crash Impacts, Downlifter)
    riser_8 = make_riser_fx(8.0 * bar_s, rng)
    crash_2 = make_crash_impact(2.5 * bar_s, rng)
    down_4 = make_downlifter_fx(4.0 * bar_s, rng)
    place_stereo(buf_fx, riser_8, 8.0 * bar_s, 0.72)      # Build 1
    place_stereo(buf_fx, crash_2, 16.0 * bar_s, 0.88)     # Drop 1
    place_stereo(buf_fx, crash_2, 24.0 * bar_s, 0.55)     # Drop 1 mid
    place_stereo(buf_fx, down_4, 32.0 * bar_s, 0.75)      # Breakdown start
    place_stereo(buf_fx, riser_8, 48.0 * bar_s, 0.80)     # Build 2
    place_stereo(buf_fx, crash_2, 56.0 * bar_s, 0.94)     # Drop 2
    place_stereo(buf_fx, crash_2, 64.0 * bar_s, 0.58)     # Drop 2 mid

    # 2. Bass, Chords/Pad, Pluck Arp & Lead Synthesis + MIDI export
    for bar in range(total_bars):
        sec = section_of_bar(bar)
        t_bar = bar * bar_s
        qn_bar = bar * 4.0
        bass_root, chord_notes = prog_chords[bar % 4]

        # --- BASS ---
        if style == "euphoric":
            if sec in ("intro", "build1", "build2"):
                if bar >= 4:
                    # Subtle sub pulse on beats
                    for b in range(4):
                        if bar in (15, 55) and b == 3:
                            continue
                        fc = 260.0 + (700.0 * ((bar - 8) / 8.0) if "build" in sec else 0.0)
                        clip = synth_bass_note(midi_to_hz(bass_root), beat_s * 0.45, 0.55, "vinahouse", cutoff_hz=fc)
                        place_stereo(buf_bass, clip, t_bar + b * beat_s)
                        midi_bass.append({"start_qn": qn_bar + b, "len_qn": 0.45, "pitch": bass_root, "vel": 85})
            elif sec in ("drop1", "drop2"):
                for b in range(4):
                    if bar in (31, 71) and b == 3:
                        continue
                    pos_qn = qn_bar + b + 0.5
                    clip = synth_bass_note(midi_to_hz(bass_root), beat_s * 0.44, 0.92, "vinahouse", cutoff_hz=1100.0)
                    place_stereo(buf_bass, clip, t_bar + (b + 0.5) * beat_s)
                    midi_bass.append({"start_qn": pos_qn, "len_qn": 0.44, "pitch": bass_root, "vel": 118})
        else:
            # Acid 303 rolling 16ths in Drop, filter sweep in build
            if sec in ("drop1", "drop2", "build1", "build2"):
                if "build" in sec and bar in (8, 9, 48, 49):
                    pass
                else:
                    # 16th-note acid pattern
                    steps = [0, 2, 3, 6, 8, 10, 11, 14]
                    for s16 in steps:
                        if bar in (15, 31, 55, 71) and s16 >= 12:
                            continue
                        pitch = bass_root + (12 if s16 in (3, 11) else 0)
                        sweep = 0.5 + 0.5 * np.sin(2.0 * np.pi * (bar + s16 / 16.0) / 4.0)
                        fc = (420.0 + 1800.0 * sweep) if "drop" in sec else (320.0 + 1400.0 * ((bar % 8) / 8.0))
                        q = 2.9 if "drop" in sec else 2.4
                        clip = synth_bass_note(midi_to_hz(pitch), (beat_s / 4.0) * 0.82, 0.88 if "drop" in sec else 0.65, "acid303", cutoff_hz=fc, res_q=q)
                        place_stereo(buf_bass, clip, t_bar + s16 * (beat_s / 4.0))
                        midi_bass.append({"start_qn": qn_bar + s16 * 0.25, "len_qn": 0.22, "pitch": pitch, "vel": 112})

        # --- CHORDS / PAD ---
        if sec == "break":
            for mn in chord_notes:
                clip = synth_supersaw_note(midi_to_hz(mn), bar_s * 0.96, 0.34, rng, detune_cents=18.0, attack_s=0.18, release_s=0.25, sub_mix=0.0)
                place_stereo(buf_chords, clip, t_bar)
                midi_chords.append({"start_qn": qn_bar, "len_qn": 3.85, "pitch": mn, "vel": 78})
        elif sec in ("drop1", "drop2"):
            stab_offs = (0.0, 1.5, 3.0) if style == "euphoric" else (0.0, 0.75, 2.0, 3.25)
            for off in stab_offs:
                if bar in (31, 71) and off >= 3.0:
                    continue
                for mn in chord_notes:
                    clip = synth_supersaw_note(midi_to_hz(mn), beat_s * 0.55, 0.36, rng, detune_cents=24.0, attack_s=0.005, release_s=0.07, sub_mix=0.0)
                    place_stereo(buf_chords, clip, t_bar + off * beat_s)
                    midi_chords.append({"start_qn": qn_bar + off, "len_qn": 0.5, "pitch": mn, "vel": 96})
        elif sec in ("build1", "build2"):
            for mn in chord_notes:
                clip = synth_supersaw_note(midi_to_hz(mn), bar_s * 0.92, 0.26, rng, detune_cents=20.0, attack_s=0.04, release_s=0.1, sub_mix=0.0)
                place_stereo(buf_chords, clip, t_bar)
                midi_chords.append({"start_qn": qn_bar, "len_qn": 3.7, "pitch": mn, "vel": 84})

        # --- PLUCK / ARP ---
        if sec in ("intro", "break", "build1", "build2", "drop2"):
            arp_seq = [chord_notes[0], chord_notes[1], chord_notes[2], chord_notes[3], chord_notes[2], chord_notes[1], chord_notes[2], chord_notes[3]]
            for idx8, mn in enumerate(arp_seq):
                if bar in (15, 55) and idx8 >= 6:
                    continue
                vel_a = 0.55 if sec == "break" else (0.42 if sec == "intro" else 0.5)
                clip = synth_pluck_note(midi_to_hz(mn + 12), beat_s * 0.42, vel_a, rng, bright=1.1 if sec != "intro" else 0.65)
                place_stereo(buf_arp, clip, t_bar + idx8 * (beat_s * 0.5))
                midi_arp.append({"start_qn": qn_bar + idx8 * 0.5, "len_qn": 0.4, "pitch": mn + 12, "vel": 92})

        # --- MAIN LEAD ---
        if sec in ("drop1", "drop2") or (sec == "break" and bar >= 40) or (sec in ("build1", "build2") and (bar % 8) >= 4):
            bar_in_4 = bar % 4
            rel_start = bar_in_4 * 4.0
            rel_end = rel_start + 4.0
            for q0, lq, pitch in lead_motif:
                if rel_start <= q0 < rel_end:
                    if bar in (15, 31, 55, 71) and (q0 - rel_start) >= 3.0:
                        continue
                    local_q = q0 - rel_start
                    vel_l = 0.68 if sec in ("drop1", "drop2") else 0.42
                    clip = synth_supersaw_note(midi_to_hz(pitch), lq * beat_s, vel_l, rng, detune_cents=26.0, attack_s=0.006, release_s=0.08, sub_mix=0.08)
                    place_stereo(buf_lead, clip, t_bar + local_q * beat_s)
                    midi_lead.append({"start_qn": qn_bar + local_q, "len_qn": lq, "pitch": pitch, "vel": 114})
                    # Drop 2 adds octave harmony layer!
                    if sec == "drop2":
                        clip_hi = synth_supersaw_note(midi_to_hz(pitch + 12), lq * beat_s, 0.32, rng, detune_cents=30.0, attack_s=0.008, release_s=0.09, sub_mix=0.0)
                        place_stereo(buf_lead, clip_hi, t_bar + local_q * beat_s)
                        midi_lead.append({"start_qn": qn_bar + local_q, "len_qn": lq, "pitch": pitch + 12, "vel": 96})

    # 3. Post-Processing: Filter sweeps on Chords/Lead, Delay on Arp/Lead, Reverb, and Sidechain
    # Build filter cutoff curve across 72 bars for Chords & Lead
    fc_curve = np.full(n_samples, 11500.0, dtype=np.float32)
    for b_start, b_end, fc0, fc1 in ((0, 8, 900.0, 2200.0), (8, 16, 1200.0, 12000.0), (32, 48, 2200.0, 6500.0), (48, 56, 1500.0, 13000.0)):
        i0, i1 = int(b_start * bar_s * SR), min(n_samples, int(b_end * bar_s * SR))
        fc_curve[i0:i1] = np.linspace(fc0, fc1, i1 - i0, dtype=np.float32)

    buf_chords = time_varying_lpf(buf_chords, fc_curve, q=0.95)
    buf_chords = add_stereo_reverb(buf_chords, mix=0.28, decay=0.72)

    buf_arp = add_ping_pong_delay(buf_arp, delay_sec=beat_s * 0.75, feedback=0.42, mix=0.35)
    buf_arp = add_stereo_reverb(buf_arp, mix=0.18, decay=0.6)

    buf_lead = time_varying_lpf(buf_lead, fc_curve, q=0.85)
    buf_lead = add_ping_pong_delay(buf_lead, delay_sec=beat_s * 0.5, feedback=0.32, mix=0.24)
    buf_lead = add_stereo_reverb(buf_lead, mix=0.24, decay=0.66)

    # Apply Sidechain pumping to Bass, Chords, Arp, Lead against Kick
    sc_depth = 0.76 if style == "euphoric" else 0.70
    buf_bass = apply_sidechain_curve(buf_bass, kick_times, depth=0.68, release_sec=0.12)
    buf_chords = apply_sidechain_curve(buf_chords, kick_times, depth=sc_depth, release_sec=0.15)
    buf_arp = apply_sidechain_curve(buf_arp, kick_times, depth=0.55, release_sec=0.13)
    buf_lead = apply_sidechain_curve(buf_lead, kick_times, depth=0.58, release_sec=0.13)

    # Trim to clean tail (total_dur + 1.0s)
    end_n = int(round((total_dur + 1.0) * SR))
    stems = {
        "01_kick": buf_kick[:end_n] * 0.92,
        "02_clap_snare": buf_clap[:end_n] * 0.85,
        "03_hats_ride": buf_hats[:end_n] * 0.78,
        "04_bass": buf_bass[:end_n] * 0.88,
        "05_chords_pad": buf_chords[:end_n] * 0.72,
        "06_pluck_arp": buf_arp[:end_n] * 0.72,
        "07_main_lead": buf_lead[:end_n] * 0.82,
        "08_fx_risers": buf_fx[:end_n] * 0.82,
    }

    premaster = np.zeros((end_n, 2), dtype=np.float32)
    for sname, sbuf in stems.items():
        sf.write(str(out_dir / f"{sname}.wav"), sbuf, SR, subtype="PCM_24")
        premaster += sbuf

    premaster_path = out_dir / "premaster_mix.wav"
    # Prevent premaster hard clipping before mastering
    pk = float(np.max(np.abs(premaster)))
    if pk > 0.95:
        premaster = premaster * (0.95 / pk)
    sf.write(str(premaster_path), premaster, SR, subtype="PCM_24")

    # Save MIDI JSONs for optional VST replacement
    (out_dir / "midi_bass.json").write_text(json.dumps(midi_bass), encoding="utf-8")
    (out_dir / "midi_chords.json").write_text(json.dumps(midi_chords), encoding="utf-8")
    (out_dir / "midi_arp.json").write_text(json.dumps(midi_arp), encoding="utf-8")
    (out_dir / "midi_lead.json").write_text(json.dumps(midi_lead), encoding="utf-8")

    # Auto-Master to -10.0 LUFS / -1.0 dBTP + 320k MP3
    master_wav = RENDER_DIR / f"{name}.wav"
    master_res = master_audio_file(
        str(premaster_path),
        str(master_wav),
        target_lufs=-10.0,
        true_peak_db=-1.0,
        export_mp3=True,
    )

    meta = {
        "name": name,
        "style": style,
        "bpm": bpm,
        "key": track_cfg["key"],
        "total_bars": total_bars,
        "duration_sec": round(end_n / SR, 2),
        "out_dir": str(out_dir),
        "master": master_res,
    }
    (out_dir / "track_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta


def main() -> None:
    tracks = [
        {
            "name": "Track1_Euphoric_Club_142bpm_Gm",
            "style": "euphoric",
            "bpm": 142.0,
            "key": "Gm",
            "seed": 20261,
            "out_dir": r"D:\REAPER_Remix\Samples\Track1_Euphoric_Gm",
        },
        {
            "name": "Track2_Dark_Acid_Club_144bpm_Fsm",
            "style": "acid",
            "bpm": 144.0,
            "key": "F#m",
            "seed": 20262,
            "out_dir": r"D:\REAPER_Remix\Samples\Track2_Dark_Acid_Fsm",
        },
    ]
    results = [generate_track(cfg) for cfg in tracks]
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
