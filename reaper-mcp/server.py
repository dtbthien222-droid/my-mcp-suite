import os
import sys
from pathlib import Path
from typing import Any, Optional

from mcp.server.mcpserver import MCPServer

from audio_tools import (
    REMIX_FX_CHAINS,
    align_audio_to_downbeat,
    analyze_track,
    build_midi_pattern,
    extract_polyphonic_midi,
    master_audio_file,
    separate_roformer,
    separate_stems,
)
from bridge import ReaperBridge

mcp = MCPServer("reaper-mcp")
bridge = ReaperBridge()

DEFAULT_TEMPLATE = os.path.expandvars(r"%APPDATA%\REAPER\ProjectTemplates\Remix_Master_Template.RPP")
DEFAULT_WORKSPACE = Path(r"D:\REAPER_Remix")

GENRE_DEFAULTS = {
    "vinahouse": {"bpm": 138.0, "kick_preset": "vinahouse_kick", "bass_preset": "vinahouse_offbeat_bass"},
    "edm": {"bpm": 128.0, "kick_preset": "edm_four_on_floor", "bass_preset": "vinahouse_offbeat_bass"},
    "lofi": {"bpm": 85.0, "kick_preset": "lofi_boom_bap", "bass_preset": "lofi_chords"},
    "pop": {"bpm": 122.0, "kick_preset": "pop_remix_groove", "bass_preset": "vinahouse_offbeat_bass"},
}


@mcp.tool()
def reaper_health() -> dict[str, Any]:
    """Check REAPER process status, Lua bridge heartbeat, SWS & ReaPack availability."""
    running = bridge.is_reaper_running()
    hb = bridge.get_heartbeat()
    ping = None
    error = None
    if running:
        try:
            ping = bridge.call("ping", timeout=4.0)
        except Exception as exc:
            error = str(exc)
    return {
        "reaper_running": running,
        "heartbeat": hb,
        "ping": ping,
        "error": error,
    }


@mcp.tool()
def reaper_get_project_info() -> dict[str, Any]:
    """Get current REAPER project state: BPM, cursor, play state, tracks, FX, and item counts."""
    return bridge.call("get_project_info")


@mcp.tool()
def reaper_new_project(
    bpm: float = 128.0,
    template_path: Optional[str] = None,
    save_path: Optional[str] = None,
    timebase: int = 1,
) -> dict[str, Any]:
    """Create a new REAPER project (optionally from template), set BPM & timebase, and save."""
    tpl = template_path
    if tpl is None and Path(DEFAULT_TEMPLATE).exists():
        tpl = DEFAULT_TEMPLATE
    return bridge.call(
        "new_project",
        {"bpm": bpm, "template_path": tpl or "", "save_path": save_path or "", "timebase": timebase},
        timeout=20.0,
    )


@mcp.tool()
def reaper_set_tempo(bpm: float, timebase: int = 1) -> dict[str, Any]:
    """Set project BPM and timebase (1 = Beats position/length/rate for auto-stretch)."""
    return bridge.call("set_tempo", {"bpm": bpm, "timebase": timebase})


@mcp.tool()
def reaper_transport(
    action: str,
    position: Optional[float] = None,
    bar: Optional[int] = None,
    start_sec: Optional[float] = None,
    end_sec: Optional[float] = None,
    enabled: bool = True,
) -> dict[str, Any]:
    """Control REAPER transport: play, stop, pause, record, goto_sec, goto_bar, set_loop."""
    return bridge.call(
        "transport",
        {
            "action": action,
            "position": position,
            "bar": bar,
            "start_sec": start_sec,
            "end_sec": end_sec,
            "enabled": enabled,
        },
    )


@mcp.tool()
def reaper_create_track(
    name: str,
    index: Optional[int] = None,
    color: Optional[str] = None,
    volume_db: float = 0.0,
    pan: float = 0.0,
    folder_depth: Optional[int] = None,
) -> dict[str, Any]:
    """Create a track at index (or end) with optional hex color (#RRGGBB), volume_db, pan, folder_depth."""
    return bridge.call(
        "create_track",
        {
            "name": name,
            "index": index,
            "color": color,
            "volume_db": volume_db,
            "pan": pan,
            "folder_depth": folder_depth,
        },
    )


@mcp.tool()
def reaper_update_track(
    track_index: int,
    name: Optional[str] = None,
    volume_db: Optional[float] = None,
    pan: Optional[float] = None,
    mute: Optional[bool] = None,
    solo: Optional[bool] = None,
    color: Optional[str] = None,
    folder_depth: Optional[int] = None,
) -> dict[str, Any]:
    """Update track properties (track_index=-1 for Master)."""
    return bridge.call(
        "update_track",
        {
            "track_index": track_index,
            "name": name,
            "volume_db": volume_db,
            "pan": pan,
            "mute": mute,
            "solo": solo,
            "color": color,
            "folder_depth": folder_depth,
        },
    )


@mcp.tool()
def reaper_setup_sidechain(
    source_track: int,
    dest_track: int,
    threshold_db: float = -24.0,
    ratio: float = 6.0,
    attack_ms: float = 2.0,
    release_ms: float = 120.0,
) -> dict[str, Any]:
    """Route source_track (1/2) to dest_track (3/4) and configure ReaComp auxiliary sidechain."""
    return bridge.call(
        "setup_sidechain",
        {
            "source_track": source_track,
            "dest_track": dest_track,
            "threshold_db": threshold_db,
            "ratio": ratio,
            "attack_ms": attack_ms,
            "release_ms": release_ms,
        },
    )


@mcp.tool()
def reaper_insert_media(
    track_index: int,
    file_path: str,
    position_sec: float = 0.0,
    source_bpm: Optional[float] = None,
    target_bpm: Optional[float] = None,
    playrate: Optional[float] = None,
    pitch_semitones: float = 0.0,
    preserve_pitch: bool = True,
    volume_db: float = 0.0,
    loop: bool = False,
    name: Optional[str] = None,
) -> dict[str, Any]:
    """Insert audio file onto track with optional BPM matching (target_bpm/source_bpm) and pitch shift."""
    rate = playrate
    if rate is None:
        if source_bpm and target_bpm and source_bpm > 0:
            rate = float(target_bpm) / float(source_bpm)
        else:
            rate = 1.0
    return bridge.call(
        "insert_media",
        {
            "track_index": track_index,
            "file_path": file_path,
            "position_sec": position_sec,
            "playrate": rate,
            "pitch_semitones": pitch_semitones,
            "preserve_pitch": preserve_pitch,
            "volume_db": volume_db,
            "loop": loop,
            "name": name,
        },
    )


@mcp.tool()
def reaper_edit_item(
    track_index: int,
    item_index: int,
    position_sec: Optional[float] = None,
    length_sec: Optional[float] = None,
    volume_db: Optional[float] = None,
    playrate: Optional[float] = None,
    pitch_semitones: Optional[float] = None,
    preserve_pitch: Optional[bool] = None,
    fade_in_sec: Optional[float] = None,
    fade_out_sec: Optional[float] = None,
    loop: Optional[bool] = None,
    split_at_sec: Optional[float] = None,
    delete: bool = False,
) -> dict[str, Any]:
    """Edit, split, or delete a media item on a track."""
    return bridge.call(
        "edit_item",
        {
            "track_index": track_index,
            "item_index": item_index,
            "position_sec": position_sec,
            "length_sec": length_sec,
            "volume_db": volume_db,
            "playrate": playrate,
            "pitch_semitones": pitch_semitones,
            "preserve_pitch": preserve_pitch,
            "fade_in_sec": fade_in_sec,
            "fade_out_sec": fade_out_sec,
            "loop": loop,
            "split_at_sec": split_at_sec,
            "delete": delete,
        },
    )


@mcp.tool()
def reaper_create_midi_pattern(
    track_index: int,
    preset: Optional[str] = None,
    key: str = "Am",
    bars: int = 4,
    start_qn: float = 0.0,
    custom_notes: Optional[list[dict[str, Any]]] = None,
    name: Optional[str] = None,
) -> dict[str, Any]:
    """Create a MIDI item from a remix preset (vinahouse_kick, vinahouse_offbeat_bass, edm_four_on_floor, edm_buildup_snare, lofi_boom_bap, lofi_chords, pop_remix_groove) or custom_notes."""
    notes = custom_notes if custom_notes is not None else build_midi_pattern(preset or "vinahouse_kick", key=key, bars=bars)
    return bridge.call(
        "create_midi_item",
        {
            "track_index": track_index,
            "start_qn": start_qn,
            "length_qn": bars * 4.0,
            "notes": notes,
            "name": name or preset or "MIDI Pattern",
        },
    )


@mcp.tool()
def reaper_add_fx(track_index: int, fx_name: str) -> dict[str, Any]:
    """Add an FX or VST3 instrument (e.g., 'Surge XT', 'ReaEQ (Cockos)', 'ReaComp (Cockos)') to a track (-1 = Master)."""
    return bridge.call("add_fx", {"track_index": track_index, "fx_name": fx_name})


@mcp.tool()
def reaper_set_fx_param(
    track_index: int,
    fx_index: int,
    value: float,
    param_index: Optional[int] = None,
    param_name: Optional[str] = None,
) -> dict[str, Any]:
    """Set normalized FX parameter (0.0 to 1.0) by param_index or param_name."""
    return bridge.call(
        "set_fx_param",
        {
            "track_index": track_index,
            "fx_index": fx_index,
            "param_index": param_index,
            "param_name": param_name,
            "value": value,
        },
    )


@mcp.tool()
def reaper_apply_remix_fx_chain(track_index: int, chain_name: str) -> dict[str, Any]:
    """Apply a predefined Remix FX chain: vocal_remix, bass_punch, kick_tight, master_club, master_lofi, buildup_filter_sweep."""
    chain = REMIX_FX_CHAINS.get(chain_name)
    if not chain:
        raise ValueError(f"Unknown chain '{chain_name}'. Available: {list(REMIX_FX_CHAINS.keys())}")
    applied = []
    for step in chain:
        res = bridge.call("add_fx", {"track_index": track_index, "fx_name": step["fx_name"]})
        fx_idx = res["fx_index"]
        for p in step.get("params", []):
            try:
                bridge.call(
                    "set_fx_param",
                    {
                        "track_index": track_index,
                        "fx_index": fx_idx,
                        "param_name": p["param_name"],
                        "value": p["value"],
                    },
                )
            except Exception as exc:
                print(f"[reaper-mcp] param warn: {exc}", file=sys.stderr)
        applied.append(res)
    return {"track_index": track_index, "chain": chain_name, "applied_fx": applied}


@mcp.tool()
def reaper_add_automation(
    track_index: int,
    points: list[dict[str, Any]],
    envelope_name: str = "Volume",
    fx_index: Optional[int] = None,
    param_index: Optional[int] = None,
) -> dict[str, Any]:
    """Add automation points [{time_sec, value, shape?}] to Volume or an FX parameter envelope."""
    return bridge.call(
        "add_automation",
        {
            "track_index": track_index,
            "envelope_name": envelope_name,
            "fx_index": fx_index,
            "param_index": param_index,
            "points": points,
        },
    )


@mcp.tool()
def reaper_render_project(
    file_name: str = "remix_output",
    output_dir: str = r"D:\REAPER_Remix\Renders",
    bounds_flag: int = 1,
) -> dict[str, Any]:
    """Render project to output_dir/file_name using REAPER's render settings (bounds_flag: 1=entire project, 2=time selection)."""
    return bridge.call(
        "render_project",
        {"output_dir": output_dir, "file_name": file_name, "bounds_flag": bounds_flag},
        timeout=300.0,
    )


@mcp.tool()
def reaper_run_action(
    command_id: Optional[int] = None,
    named_id: Optional[str] = None,
) -> dict[str, Any]:
    """Run any REAPER or SWS action by numeric command_id or named_id (e.g., '_SWS_...')."""
    return bridge.call("run_action", {"command_id": command_id, "named_id": named_id})


@mcp.tool()
def reaper_eval_lua(code: str) -> dict[str, Any]:
    """Execute custom ReaScript Lua code inside REAPER and return the result."""
    return bridge.call("eval_lua", {"code": code})


@mcp.tool()
def audio_analyze_track(file_path: str) -> dict[str, Any]:
    """Analyze an audio file for BPM (with half/double), musical Key, duration, peak dB, and RMS dB."""
    return analyze_track(file_path)


@mcp.tool()
def audio_separate_stems(
    file_path: str,
    output_dir: str = r"D:\REAPER_Remix\Stems",
    model: str = "htdemucs",
    two_stems: Optional[str] = None,
) -> dict[str, Any]:
    """Separate audio into vocals/drums/bass/other stems using Demucs on RTX 3050 CUDA (with CPU fallback)."""
    return separate_stems(file_path, output_dir=output_dir, model=model, two_stems=two_stems)


@mcp.tool()
def remix_quickstart_project(
    audio_path: str,
    genre: str = "vinahouse",
    target_bpm: Optional[float] = None,
    separate: bool = True,
    bars: int = 16,
) -> dict[str, Any]:
    """One-shot Remix pipeline: analyze BPM/Key, optionally separate stems, create REAPER project from template, load vocal/stems matched to target BPM, and generate genre Kick + Bass MIDI."""
    g = GENRE_DEFAULTS.get(genre.lower(), GENRE_DEFAULTS["vinahouse"])
    info = analyze_track(audio_path)
    src_bpm = info["bpm"]
    key = info["key"]
    bpm = float(target_bpm or g["bpm"])

    stems_info = None
    vocal_path = audio_path
    if separate:
        stems_info = separate_stems(audio_path, output_dir=str(DEFAULT_WORKSPACE / "Stems"))
        vocal_path = stems_info["stems"].get("vocals", audio_path)

    proj_name = f"{Path(audio_path).stem}_{genre}_{int(bpm)}bpm.RPP"
    save_path = str(DEFAULT_WORKSPACE / "Projects" / proj_name)
    proj = reaper_new_project(bpm=bpm, save_path=save_path)

    # Find track indices by name from template (fallback to creating if not using template)
    track_map = {t["name"].upper(): t["index"] for t in proj.get("tracks", [])}
    vocal_idx = track_map.get("VOCAL", 0)
    kick_idx = track_map.get("KICK", 2)
    bass_idx = track_map.get("BASS", 6)

    reaper_insert_media(
        track_index=vocal_idx,
        file_path=vocal_path,
        source_bpm=src_bpm,
        target_bpm=bpm,
        preserve_pitch=True,
        name=f"Vocal ({src_bpm}->{bpm} BPM)",
    )
    reaper_create_midi_pattern(track_index=kick_idx, preset=g["kick_preset"], key=key, bars=bars)
    reaper_create_midi_pattern(track_index=bass_idx, preset=g["bass_preset"], key=key, bars=bars)

    return {
        "analysis": info,
        "target_bpm": bpm,
        "genre": genre,
        "project_path": save_path,
        "stems": stems_info,
    }


@mcp.tool()
def audio_separate_roformer(
    file_path: str,
    output_dir: str = r"D:\REAPER_Remix\Stems\roformer",
    model_filename: str = "model_bs_roformer_ep_317_sdr_12.9755.ckpt",
) -> dict[str, Any]:
    """Ultra-clean Vocal/Instrumental separation using BS-RoFormer on GPU."""
    return separate_roformer(file_path, output_dir=output_dir, model_filename=model_filename)


@mcp.tool()
def audio_align_downbeat(
    file_path: str,
    output_path: Optional[str] = None,
    bpm: Optional[float] = None,
) -> dict[str, Any]:
    """Detect first strong beat and trim leading pre-beat offset so audio locks to bar 1 beat 1."""
    return align_audio_to_downbeat(file_path, output_path=output_path, bpm=bpm)


@mcp.tool()
def audio_to_midi_polyphonic(
    file_path: str,
    bpm: float = 128.0,
    output_mid: Optional[str] = None,
    onset_threshold: float = 0.5,
    frame_threshold: float = 0.3,
    min_note_len_ms: float = 80.0,
) -> dict[str, Any]:
    """Extract polyphonic MIDI notes from audio using Spotify basic-pitch ONNX model."""
    return extract_polyphonic_midi(
        file_path,
        bpm=bpm,
        output_mid=output_mid,
        onset_threshold=onset_threshold,
        frame_threshold=frame_threshold,
        min_note_len_ms=min_note_len_ms,
    )


@mcp.tool()
def reaper_load_fx_chain(
    track_index: int,
    chain_name: str,
    replace: bool = False,
) -> dict[str, Any]:
    """Load a saved .RfxChain (e.g., Remix_Bass_Punch, Remix_Lead_Wide, Remix_Chord_Pad, Remix_Drums_Bus, Remix_Master_Club) onto a track (-1 = Master)."""
    return bridge.call("load_fx_chain", {"track_index": track_index, "chain_name": chain_name, "replace": replace})


@mcp.tool()
def reaper_set_fx_preset(
    track_index: int,
    fx_index: int = 0,
    preset_name: Optional[str] = None,
    preset_index: Optional[int] = None,
    delta: Optional[int] = None,
) -> dict[str, Any]:
    """Switch FX preset by preset_name (or .fxp path), preset_index, or relative delta."""
    return bridge.call(
        "set_fx_preset",
        {
            "track_index": track_index,
            "fx_index": fx_index,
            "preset_name": preset_name,
            "preset_index": preset_index,
            "delta": delta,
        },
    )


@mcp.tool()
def reaper_master_and_export(
    file_name: str = "remix_master",
    input_wav: Optional[str] = None,
    output_dir: str = r"D:\REAPER_Remix\Renders",
    target_lufs: float = -10.0,
    true_peak_db: float = -1.0,
    export_mp3: bool = True,
) -> dict[str, Any]:
    """Master a WAV file (or render current REAPER project first if input_wav is omitted) to target LUFS (-10.0) / -1.0 dBTP and export WAV + 320k MP3."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    src_wav = input_wav
    if not src_wav:
        raw_name = f"{file_name}_raw"
        bridge.call(
            "render_project",
            {"output_dir": str(out_dir), "file_name": raw_name, "bounds_flag": 1},
            timeout=300.0,
        )
        src_wav = str(out_dir / f"{raw_name}.wav")
    out_wav = str(out_dir / f"{file_name}.wav")
    return master_audio_file(
        src_wav,
        out_wav,
        target_lufs=target_lufs,
        true_peak_db=true_peak_db,
        export_mp3=export_mp3,
    )


if __name__ == "__main__":
    mcp.run(transport="stdio")
