//! Ultra-fast native Rust MCP stdio server for REAPER IPC bridge.
//! All 19 IPC/preset tools execute natively with atomic temp+rename writes and
//! adaptive polling; the 7 heavy audio DSP/ML tools lazily invoke the existing
//! Python venv only when called so startup stays < 25 ms with zero RAM bloat.

mod bridge;

use anyhow::{Result, anyhow};
use bridge::ReaperBridge;
use serde_json::{Value, json};
use std::io::{self, BufRead, Write};
#[cfg(windows)]
use std::os::windows::process::CommandExt;
use std::path::Path;
use std::process::Command;
use std::time::Duration;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

const TOOLS_JSON: &str = include_str!("tools.json");
const REMIX_FX_CHAINS_JSON: &str = include_str!("remix_fx_chains.json");
const PYTHON_EXE: &str = r"C:\Tools\reaper-mcp\.venv\Scripts\python.exe";
const REAPER_DIR: &str = r"C:\Tools\reaper-mcp";
const DEFAULT_WORKSPACE: &str = r"D:\REAPER_Remix";

fn default_template_path() -> Option<String> {
    let appdata = std::env::var("APPDATA").ok()?;
    let p = Path::new(&appdata)
        .join("REAPER")
        .join("ProjectTemplates")
        .join("Remix_Master_Template.RPP");
    if p.exists() {
        Some(p.to_string_lossy().into_owned())
    } else {
        None
    }
}

fn call_python_helper(func: &str, args_json: &Value, timeout_note: &str) -> Result<Value> {
    let script = format!(
        "import json, sys; sys.path.insert(0, r'{REAPER_DIR}'); \
         import server as _s; \
         args = json.loads(sys.stdin.read()); \
         fn = getattr(_s, '{func}'); \
         res = fn(**args); \
         print('__MCP_JSON__' + json.dumps(res, ensure_ascii=False))"
    );
    let mut cmd = Command::new(PYTHON_EXE);
    cmd.args(["-c", &script])
        .stdin(std::process::Stdio::piped())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped())
        .env("PYTHONUTF8", "1");
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);

    let mut child = cmd
        .spawn()
        .map_err(|e| anyhow!("Failed spawning Python audio helper ({timeout_note}): {e}"))?;
    if let Some(mut stdin) = child.stdin.take() {
        stdin.write_all(serde_json::to_string(args_json)?.as_bytes())?;
    }
    let output = child.wait_with_output()?;
    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr);
        let tail = stderr.lines().rev().take(12).collect::<Vec<_>>();
        let tail_str = tail.into_iter().rev().collect::<Vec<_>>().join("\n");
        return Err(anyhow!("Python helper '{func}' failed:\n{tail_str}"));
    }
    let stdout = String::from_utf8_lossy(&output.stdout);
    for line in stdout.lines().rev() {
        if let Some(rest) = line.strip_prefix("__MCP_JSON__") {
            return Ok(serde_json::from_str(rest)?);
        }
    }
    Err(anyhow!(
        "Python helper '{func}' did not return JSON payload"
    ))
}

fn call_python_build_midi(preset: &str, key: &str, bars: i64) -> Result<Value> {
    let args = json!({ "preset": preset, "key": key, "bars": bars });
    let script = format!(
        "import json, sys; sys.path.insert(0, r'{REAPER_DIR}'); \
         from audio_tools import build_midi_pattern; \
         a = json.loads(sys.stdin.read()); \
         print('__MCP_JSON__' + json.dumps(build_midi_pattern(a['preset'], key=a['key'], bars=a['bars']), ensure_ascii=False))"
    );
    let mut cmd = Command::new(PYTHON_EXE);
    cmd.args(["-c", &script])
        .stdin(std::process::Stdio::piped())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped())
        .env("PYTHONUTF8", "1");
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);
    let mut child = cmd.spawn()?;
    if let Some(mut stdin) = child.stdin.take() {
        stdin.write_all(serde_json::to_string(&args)?.as_bytes())?;
    }
    let out = child.wait_with_output()?;
    if !out.status.success() {
        return Err(anyhow!(
            "build_midi_pattern failed: {}",
            String::from_utf8_lossy(&out.stderr)
        ));
    }
    let stdout = String::from_utf8_lossy(&out.stdout);
    for line in stdout.lines().rev() {
        if let Some(rest) = line.strip_prefix("__MCP_JSON__") {
            return Ok(serde_json::from_str(rest)?);
        }
    }
    Err(anyhow!("build_midi_pattern returned no JSON"))
}

fn get_f64(args: &Value, key: &str, default: f64) -> f64 {
    args.get(key).and_then(Value::as_f64).unwrap_or(default)
}

fn get_i64(args: &Value, key: &str, default: i64) -> i64 {
    args.get(key).and_then(Value::as_i64).unwrap_or(default)
}

fn get_bool(args: &Value, key: &str, default: bool) -> bool {
    args.get(key).and_then(Value::as_bool).unwrap_or(default)
}

fn get_str<'a>(args: &'a Value, key: &str, default: &'a str) -> &'a str {
    args.get(key).and_then(Value::as_str).unwrap_or(default)
}

fn opt_val(args: &Value, key: &str) -> Value {
    args.get(key).cloned().unwrap_or(Value::Null)
}

fn dispatch_tool(bridge: &ReaperBridge, name: &str, args: &Value) -> Result<Value> {
    let t15 = Duration::from_secs(15);
    match name {
        "reaper_health" => {
            let running = ReaperBridge::is_reaper_running();
            let hb = bridge.get_heartbeat();
            let (ping, error) = if running {
                match bridge.call("ping", json!({}), Duration::from_secs(4)) {
                    Ok(p) => (p, Value::Null),
                    Err(e) => (Value::Null, json!(format!("{e}"))),
                }
            } else {
                (Value::Null, Value::Null)
            };
            Ok(json!({
                "reaper_running": running,
                "heartbeat": hb,
                "ping": ping,
                "error": error,
            }))
        }
        "reaper_get_project_info" => bridge.call("get_project_info", json!({}), t15),
        "reaper_new_project" => {
            let bpm = get_f64(args, "bpm", 128.0);
            let tpl = args
                .get("template_path")
                .and_then(Value::as_str)
                .map(|s| s.to_string())
                .or_else(default_template_path)
                .unwrap_or_default();
            let save_path = get_str(args, "save_path", "");
            let timebase = get_i64(args, "timebase", 1);
            bridge.call(
                "new_project",
                json!({
                    "bpm": bpm,
                    "template_path": tpl,
                    "save_path": save_path,
                    "timebase": timebase
                }),
                Duration::from_secs(20),
            )
        }
        "reaper_set_tempo" => bridge.call(
            "set_tempo",
            json!({
                "bpm": args.get("bpm").cloned().unwrap_or(json!(128.0)),
                "timebase": get_i64(args, "timebase", 1)
            }),
            t15,
        ),
        "reaper_transport" => bridge.call(
            "transport",
            json!({
                "action": get_str(args, "action", ""),
                "position": opt_val(args, "position"),
                "bar": opt_val(args, "bar"),
                "start_sec": opt_val(args, "start_sec"),
                "end_sec": opt_val(args, "end_sec"),
                "enabled": get_bool(args, "enabled", true)
            }),
            t15,
        ),
        "reaper_create_track" => bridge.call(
            "create_track",
            json!({
                "name": get_str(args, "name", ""),
                "index": opt_val(args, "index"),
                "color": opt_val(args, "color"),
                "volume_db": get_f64(args, "volume_db", 0.0),
                "pan": get_f64(args, "pan", 0.0),
                "folder_depth": opt_val(args, "folder_depth")
            }),
            t15,
        ),
        "reaper_update_track" => bridge.call(
            "update_track",
            json!({
                "track_index": get_i64(args, "track_index", 0),
                "name": opt_val(args, "name"),
                "volume_db": opt_val(args, "volume_db"),
                "pan": opt_val(args, "pan"),
                "mute": opt_val(args, "mute"),
                "solo": opt_val(args, "solo"),
                "color": opt_val(args, "color"),
                "folder_depth": opt_val(args, "folder_depth")
            }),
            t15,
        ),
        "reaper_setup_sidechain" => bridge.call(
            "setup_sidechain",
            json!({
                "source_track": get_i64(args, "source_track", 0),
                "dest_track": get_i64(args, "dest_track", 0),
                "threshold_db": get_f64(args, "threshold_db", -24.0),
                "ratio": get_f64(args, "ratio", 6.0),
                "attack_ms": get_f64(args, "attack_ms", 2.0),
                "release_ms": get_f64(args, "release_ms", 120.0)
            }),
            t15,
        ),
        "reaper_insert_media" => {
            let playrate = match args.get("playrate").and_then(Value::as_f64) {
                Some(r) => r,
                None => {
                    let sb = args.get("source_bpm").and_then(Value::as_f64);
                    let tb = args.get("target_bpm").and_then(Value::as_f64);
                    match (sb, tb) {
                        (Some(s), Some(t)) if s > 0.0 => t / s,
                        _ => 1.0,
                    }
                }
            };
            bridge.call(
                "insert_media",
                json!({
                    "track_index": get_i64(args, "track_index", 0),
                    "file_path": get_str(args, "file_path", ""),
                    "position_sec": get_f64(args, "position_sec", 0.0),
                    "playrate": playrate,
                    "pitch_semitones": get_f64(args, "pitch_semitones", 0.0),
                    "preserve_pitch": get_bool(args, "preserve_pitch", true),
                    "volume_db": get_f64(args, "volume_db", 0.0),
                    "loop": get_bool(args, "loop", false),
                    "name": opt_val(args, "name")
                }),
                t15,
            )
        }
        "reaper_edit_item" => bridge.call(
            "edit_item",
            json!({
                "track_index": get_i64(args, "track_index", 0),
                "item_index": get_i64(args, "item_index", 0),
                "position_sec": opt_val(args, "position_sec"),
                "length_sec": opt_val(args, "length_sec"),
                "volume_db": opt_val(args, "volume_db"),
                "playrate": opt_val(args, "playrate"),
                "pitch_semitones": opt_val(args, "pitch_semitones"),
                "preserve_pitch": opt_val(args, "preserve_pitch"),
                "fade_in_sec": opt_val(args, "fade_in_sec"),
                "fade_out_sec": opt_val(args, "fade_out_sec"),
                "loop": opt_val(args, "loop"),
                "split_at_sec": opt_val(args, "split_at_sec"),
                "delete": get_bool(args, "delete", false)
            }),
            t15,
        ),
        "reaper_create_midi_pattern" => {
            let preset = args
                .get("preset")
                .and_then(Value::as_str)
                .unwrap_or("vinahouse_kick");
            let key = get_str(args, "key", "Am");
            let bars = get_i64(args, "bars", 4);
            let start_qn = get_f64(args, "start_qn", 0.0);
            let notes = match args.get("custom_notes") {
                Some(n) if !n.is_null() => n.clone(),
                _ => call_python_build_midi(preset, key, bars)?,
            };
            let item_name = args
                .get("name")
                .and_then(Value::as_str)
                .or_else(|| args.get("preset").and_then(Value::as_str))
                .unwrap_or("MIDI Pattern");
            bridge.call(
                "create_midi_item",
                json!({
                    "track_index": get_i64(args, "track_index", 0),
                    "start_qn": start_qn,
                    "length_qn": (bars as f64) * 4.0,
                    "notes": notes,
                    "name": item_name
                }),
                t15,
            )
        }
        "reaper_add_fx" => bridge.call(
            "add_fx",
            json!({
                "track_index": get_i64(args, "track_index", 0),
                "fx_name": get_str(args, "fx_name", "")
            }),
            t15,
        ),
        "reaper_set_fx_param" => bridge.call(
            "set_fx_param",
            json!({
                "track_index": get_i64(args, "track_index", 0),
                "fx_index": get_i64(args, "fx_index", 0),
                "param_index": opt_val(args, "param_index"),
                "param_name": opt_val(args, "param_name"),
                "value": get_f64(args, "value", 0.0)
            }),
            t15,
        ),
        "reaper_apply_remix_fx_chain" => {
            let chains: Value = serde_json::from_str(REMIX_FX_CHAINS_JSON)?;
            let chain_name = get_str(args, "chain_name", "");
            let track_index = get_i64(args, "track_index", 0);
            let Some(steps) = chains.get(chain_name).and_then(Value::as_array) else {
                let avail: Vec<&str> = chains
                    .as_object()
                    .map(|m| m.keys().map(String::as_str).collect())
                    .unwrap_or_default();
                return Err(anyhow!(
                    "Unknown chain '{chain_name}'. Available: {avail:?}"
                ));
            };
            let mut applied = Vec::new();
            for step in steps {
                let fx_name = step.get("fx_name").and_then(Value::as_str).unwrap_or("");
                let res = bridge.call(
                    "add_fx",
                    json!({ "track_index": track_index, "fx_name": fx_name }),
                    t15,
                )?;
                let fx_idx = res.get("fx_index").and_then(Value::as_i64).unwrap_or(0);
                if let Some(params) = step.get("params").and_then(Value::as_array) {
                    for p in params {
                        let _ = bridge.call(
                            "set_fx_param",
                            json!({
                                "track_index": track_index,
                                "fx_index": fx_idx,
                                "param_name": p.get("param_name").cloned().unwrap_or(Value::Null),
                                "value": p.get("value").cloned().unwrap_or(json!(0.0))
                            }),
                            t15,
                        );
                    }
                }
                applied.push(res);
            }
            Ok(json!({
                "track_index": track_index,
                "chain": chain_name,
                "applied_fx": applied
            }))
        }
        "reaper_add_automation" => bridge.call(
            "add_automation",
            json!({
                "track_index": get_i64(args, "track_index", 0),
                "envelope_name": get_str(args, "envelope_name", "Volume"),
                "fx_index": opt_val(args, "fx_index"),
                "param_index": opt_val(args, "param_index"),
                "points": args.get("points").cloned().unwrap_or_else(|| json!([]))
            }),
            t15,
        ),
        "reaper_render_project" => bridge.call(
            "render_project",
            json!({
                "output_dir": get_str(args, "output_dir", &format!(r"{DEFAULT_WORKSPACE}\Renders")),
                "file_name": get_str(args, "file_name", "remix_output"),
                "bounds_flag": get_i64(args, "bounds_flag", 1)
            }),
            Duration::from_secs(300),
        ),
        "reaper_run_action" => bridge.call(
            "run_action",
            json!({
                "command_id": opt_val(args, "command_id"),
                "named_id": opt_val(args, "named_id")
            }),
            t15,
        ),
        "reaper_eval_lua" => bridge.call(
            "eval_lua",
            json!({ "code": get_str(args, "code", "") }),
            t15,
        ),
        "reaper_load_fx_chain" => bridge.call(
            "load_fx_chain",
            json!({
                "track_index": get_i64(args, "track_index", 0),
                "chain_name": get_str(args, "chain_name", ""),
                "replace": get_bool(args, "replace", false)
            }),
            t15,
        ),
        "reaper_set_fx_preset" => bridge.call(
            "set_fx_preset",
            json!({
                "track_index": get_i64(args, "track_index", 0),
                "fx_index": get_i64(args, "fx_index", 0),
                "preset_name": opt_val(args, "preset_name"),
                "preset_index": opt_val(args, "preset_index"),
                "delta": opt_val(args, "delta")
            }),
            t15,
        ),
        // Heavy DSP / ML tools dispatched lazily to Python venv
        "audio_analyze_track"
        | "audio_separate_stems"
        | "remix_quickstart_project"
        | "audio_separate_roformer"
        | "audio_align_downbeat"
        | "audio_to_midi_polyphonic"
        | "reaper_master_and_export" => call_python_helper(name, args, "lazy audio DSP"),
        other => Err(anyhow!("Unknown tool: {other}")),
    }
}

fn main() -> Result<()> {
    let bridge = ReaperBridge::default_bridge()?;
    // Clean up orphaned IPC files older than 5 minutes on startup
    bridge.cleanup_stale(Duration::from_secs(300));

    let tools: Value = serde_json::from_str(TOOLS_JSON)?;
    let stdin = io::stdin();
    let stdout = io::stdout();
    let mut out = io::BufWriter::new(stdout.lock());

    for line in stdin.lock().lines() {
        let line = line?;
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }
        let req: Value = match serde_json::from_str(trimmed) {
            Ok(v) => v,
            Err(e) => {
                let err = json!({
                    "jsonrpc": "2.0",
                    "id": Value::Null,
                    "error": { "code": -32700, "message": format!("Parse error: {e}") }
                });
                writeln!(out, "{err}")?;
                out.flush()?;
                continue;
            }
        };

        let id = req.get("id").cloned();
        let method = req.get("method").and_then(Value::as_str).unwrap_or("");
        let params = req.get("params").cloned().unwrap_or_else(|| json!({}));

        if id.is_none() || id.as_ref().is_some_and(Value::is_null) {
            if method == "notifications/initialized" || method.starts_with("notifications/") {
                continue;
            }
        }

        let response = match method {
            "initialize" => {
                let client_ver = params
                    .get("protocolVersion")
                    .and_then(Value::as_str)
                    .unwrap_or("2024-11-05");
                json!({
                    "jsonrpc": "2.0",
                    "id": id,
                    "result": {
                        "protocolVersion": client_ver,
                        "capabilities": { "tools": { "listChanged": false } },
                        "serverInfo": {
                            "name": "reaper-mcp-rs",
                            "version": env!("CARGO_PKG_VERSION")
                        },
                        "instructions": "Native Rust MCP server for REAPER IPC bridge (atomic temp+rename writes, adaptive polling) with lazy Python audio DSP dispatch."
                    }
                })
            }
            "ping" => json!({ "jsonrpc": "2.0", "id": id, "result": {} }),
            "tools/list" => json!({
                "jsonrpc": "2.0",
                "id": id,
                "result": { "tools": tools }
            }),
            "tools/call" => {
                let tool_name = params.get("name").and_then(Value::as_str).unwrap_or("");
                let args = params.get("arguments").cloned().unwrap_or_else(|| json!({}));
                match dispatch_tool(&bridge, tool_name, &args) {
                    Ok(val) => json!({
                        "jsonrpc": "2.0",
                        "id": id,
                        "result": {
                            "content": [{ "type": "text", "text": serde_json::to_string_pretty(&val)? }],
                            "isError": false
                        }
                    }),
                    Err(e) => json!({
                        "jsonrpc": "2.0",
                        "id": id,
                        "result": {
                            "content": [{ "type": "text", "text": format!("Error: {e:#}") }],
                            "isError": true
                        }
                    }),
                }
            }
            other => json!({
                "jsonrpc": "2.0",
                "id": id,
                "error": { "code": -32601, "message": format!("Method not found: {other}") }
            }),
        };

        writeln!(out, "{response}")?;
        out.flush()?;
    }

    Ok(())
}
