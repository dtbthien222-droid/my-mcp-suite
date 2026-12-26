import gc
import json
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
from scipy.signal import resample_poly
from transformers import AutoProcessor, MusicgenForConditionalGeneration

from audio_tools import master_audio_file

OUT_DIR = Path(r"D:\REAPER_Remix\Samples\AI_Original_Vinahouse")
KIT_DIR = Path(r"D:\REAPER_Remix\Samples\Kit")
RENDERS_DIR = Path(r"D:\REAPER_Remix\Renders")
OUT_DIR.mkdir(parents=True, exist_ok=True)
RENDERS_DIR.mkdir(parents=True, exist_ok=True)

TARGET_SR = 48000

SECTIONS = [
    (
        "part1_intro_buildup",
        "Vietnamese club Vinahouse EDM instrumental, 138 BPM, A minor, no vocals, "
        "atmospheric synth intro gradually building up with punchy kick drum and snare roll, clean modern club production",
    ),
    (
        "part2_drop1",
        "Energetic Vietnamese Vinahouse club drop instrumental, 138 BPM, A minor, no vocals, "
        "heavy punchy four-on-the-floor kick, bouncy offbeat sub bass, bright euphoric supersaw lead melody, crisp hi-hats",
    ),
    (
        "part3_breakdown_build2",
        "Emotional EDM Vinahouse breakdown and build-up instrumental, 138 BPM, A minor, no vocals, "
        "lush warm synth pad chords, melodic pluck arpeggio with delay, rising snare roll tension",
    ),
    (
        "part4_drop2_climax",
        "Explosive climax Vinahouse EDM drop instrumental, 138 BPM, A minor, no vocals, "
        "powerful club kick and rolling offbeat bass, soaring layered supersaw lead anthem, bright ride cymbals, festival energy",
    ),
]


def load_musicgen() -> tuple[AutoProcessor, MusicgenForConditionalGeneration, str]:
    for model_id in ("facebook/musicgen-stereo-small", "facebook/musicgen-small"):
        try:
            proc = AutoProcessor.from_pretrained(model_id)
            model = MusicgenForConditionalGeneration.from_pretrained(
                model_id,
                torch_dtype=torch.float16,
            ).to("cuda")
            return proc, model, model_id
        except Exception as exc:
            print(f"[WARN] Failed loading {model_id}: {exc}", flush=True)
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
    raise RuntimeError("Could not load any MusicGen model on CUDA")


def ensure_stereo_48k(arr: np.ndarray, src_sr: int) -> np.ndarray:
    # arr shape: (channels, samples)
    if arr.ndim == 1:
        arr = arr[None, :]
    if arr.shape[0] == 1:
        # Gentle stereo micro-delay + phase spread for mono fallback
        mono = arr[0]
        shift = int(round(0.011 * src_sr))
        right = np.roll(mono, shift) * 0.96
        arr = np.stack([mono, right], axis=0)
    st = arr[:2].T.astype(np.float64)  # (samples, 2)
    if src_sr != TARGET_SR:
        g = np.gcd(src_sr, TARGET_SR)
        st = resample_poly(st, TARGET_SR // g, src_sr // g, axis=0)
    return st.astype(np.float32)


def rms_normalize(st: np.ndarray, target_rms: float = 0.14) -> np.ndarray:
    cur = float(np.sqrt(np.mean(st ** 2) + 1e-12))
    out = st * (target_rms / cur)
    pk = float(np.max(np.abs(out)))
    if pk > 0.92:
        out = out * (0.92 / pk)
    return out.astype(np.float32)


def crossfade_stitch(chunks: list[np.ndarray], xfade_sec: float = 1.5) -> np.ndarray:
    xf_n = int(round(xfade_sec * TARGET_SR))
    out = chunks[0].copy()
    t = np.linspace(0.0, np.pi * 0.5, xf_n, dtype=np.float32)
    fade_out = np.cos(t)[:, None]
    fade_in = np.sin(t)[:, None]
    for nxt in chunks[1:]:
        n_ov = min(xf_n, len(out) // 4, len(nxt) // 4)
        out[-n_ov:] = out[-n_ov:] * fade_out[:n_ov] + nxt[:n_ov] * fade_in[:n_ov]
        out = np.concatenate([out, nxt[n_ov:]], axis=0)
    return out


def main() -> None:
    torch.manual_seed(202612)
    proc, model, model_id = load_musicgen()
    src_sr = int(model.config.audio_encoder.sampling_rate)
    print(f"Loaded {model_id} (sr={src_sr})", flush=True)

    rendered_chunks: list[np.ndarray] = []
    for idx, (sec_name, prompt) in enumerate(SECTIONS):
        inputs = proc(text=[prompt], padding=True, return_tensors="pt").to("cuda")
        with torch.inference_mode():
            audio_values = model.generate(
                **inputs,
                do_sample=True,
                guidance_scale=3.2,
                max_new_tokens=1500,
            )
        raw = audio_values[0].detach().float().cpu().numpy()
        st_48k = ensure_stereo_48k(raw, src_sr)
        target_rms = 0.11 if idx in (0, 2) else 0.16  # Intro/Breakdown slightly softer than Drops
        st_48k = rms_normalize(st_48k, target_rms=target_rms)
        sec_path = OUT_DIR / f"{sec_name}.wav"
        sf.write(str(sec_path), st_48k, TARGET_SR, subtype="PCM_24")
        rendered_chunks.append(st_48k)
        print(f"[GEN] {sec_name}.wav ({len(st_48k)/TARGET_SR:.2f}s)", flush=True)
        del inputs, audio_values
        gc.collect()
        torch.cuda.empty_cache()

    # Stitch with 1.5s equal-power crossfades
    xfade_sec = 1.5
    stitched = crossfade_stitch(rendered_chunks, xfade_sec=xfade_sec)

    # Layer subtle crash_wide.wav at Drop 1 and Drop 2 transitions
    crash_path = KIT_DIR / "crash_wide.wav"
    if crash_path.exists():
        crash, csr = sf.read(str(crash_path), always_2d=True)
        if csr == TARGET_SR:
            d1_pos = len(rendered_chunks[0]) - int(round(xfade_sec * TARGET_SR))
            d2_pos = (
                len(rendered_chunks[0])
                + len(rendered_chunks[1])
                + len(rendered_chunks[2])
                - 3 * int(round(xfade_sec * TARGET_SR))
            )
            for pos in (d1_pos, d2_pos):
                m = min(len(crash), len(stitched) - pos)
                if pos >= 0 and m > 0:
                    stitched[pos : pos + m] += crash[:m] * 0.45

    # Clean 15ms fade-in & 2.5s fade-out
    fi = int(0.015 * TARGET_SR)
    fo = int(2.5 * TARGET_SR)
    stitched[:fi] *= np.linspace(0.0, 1.0, fi, dtype=np.float32)[:, None]
    stitched[-fo:] *= np.linspace(1.0, 0.0, fo, dtype=np.float32)[:, None]

    premaster = OUT_DIR / "ai_vinahouse_premaster.wav"
    pk = float(np.max(np.abs(stitched)))
    if pk > 0.94:
        stitched = stitched * (0.94 / pk)
    sf.write(str(premaster), stitched, TARGET_SR, subtype="PCM_24")

    master_wav = RENDERS_DIR / "AI_Original_Vinahouse_138bpm.wav"
    ms = master_audio_file(str(premaster), str(master_wav), target_lufs=-10.0, true_peak_db=-1.0, export_mp3=True)
    meta = {
        "model": model_id,
        "duration_sec": round(len(stitched) / TARGET_SR, 2),
        "master": ms,
    }
    (OUT_DIR / "ai_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print("AI_VINAHOUSE_DONE:", json.dumps(meta, indent=2))


if __name__ == "__main__":
    main()
