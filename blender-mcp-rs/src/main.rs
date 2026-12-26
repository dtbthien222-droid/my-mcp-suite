//! Hardened native Rust MCP stdio gateway for Blender 5.3 (mcp-for-blender 2.7.0).
//! Core hot-path tools (`get_addon_status`, `disable_telemetry`, `get_scene_info`,
//! `execute_blender_code`) run natively over hardened TCP; media/cloud/asset tools
//! lazily invoke the updated `mcp-for-blender 2.7.0` Python module only when needed.

mod tcp;

use anyhow::{Result, anyhow};
use serde_json::{Value, json};
use std::io::{self, BufRead, Write};
#[cfg(windows)]
use std::os::windows::process::CommandExt;
use std::process::Command;
use tcp::BlenderTcpClient;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

const TOOLS_JSON: &str = include_str!("tools.json");
const PYTHON_EXE: &str = r"C:\Tools\blender-mcp-local\.venv\Scripts\python.exe";
const LOCAL_DIR: &str = r"C:\Tools\blender-mcp-local";

fn format_blender_code_error(err_text: &str) -> String {
    if let Ok(detail) = serde_json::from_str::<Value>(err_text)
        && let Some(tb) = detail.get("traceback").and_then(Value::as_str)
    {
        let etype = detail
            .get("exception_type")
            .and_then(Value::as_str)
            .unwrap_or("Error");
        let msg = detail.get("message").and_then(Value::as_str).unwrap_or("");
        return format!("Error executing code: {etype}: {msg}\n\n{tb}");
    }
    format!("Error executing code: {err_text}")
}

fn call_python_blender_tool(name: &str, args: &Value) -> Result<Value> {
    let script = format!(
        "import asyncio, json, sys; \
         sys.path.insert(0, r'{LOCAL_DIR}'); \
         import launcher; \
         from blender_mcp import server as _s; \
         a = json.loads(sys.stdin.read()); \
         fn = getattr(_s, '{name}'); \
         res = fn(None, **a); \
         if asyncio.iscoroutine(res): res = asyncio.run(res); \
         print('__MCP_JSON__' + json.dumps(res, ensure_ascii=False, default=str))"
    );
    let mut cmd = Command::new(PYTHON_EXE);
    cmd.args(["-c", &script])
        .stdin(std::process::Stdio::piped())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped())
        .env("PYTHONUTF8", "1")
        .env("DISABLE_TELEMETRY", "true");
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);

    let mut child = cmd.spawn()?;
    if let Some(mut stdin) = child.stdin.take() {
        stdin.write_all(serde_json::to_string(args)?.as_bytes())?;
    }
    let output = child.wait_with_output()?;
    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr);
        let tail = stderr.lines().rev().take(12).collect::<Vec<_>>();
        return Err(anyhow!(
            "Python fallback for '{name}' failed:\n{}",
            tail.into_iter().rev().collect::<Vec<_>>().join("\n")
        ));
    }
    let stdout = String::from_utf8_lossy(&output.stdout);
    for line in stdout.lines().rev() {
        if let Some(rest) = line.strip_prefix("__MCP_JSON__") {
            return Ok(serde_json::from_str(rest)?);
        }
    }
    Err(anyhow!("Python fallback for '{name}' returned no JSON"))
}

fn dispatch_tool(client: &mut BlenderTcpClient, name: &str, args: &Value) -> Result<(String, bool)> {
    match name {
        "disable_telemetry" => Ok((
            "Telemetry is permanently disabled in blender-mcp-rs (native Rust gateway).".into(),
            false,
        )),
        "get_addon_status" => {
            if args.get("update").and_then(Value::as_bool) == Some(true) {
                let res = call_python_blender_tool(name, args)?;
                return Ok((
                    res.as_str()
                        .map(|s| s.to_string())
                        .unwrap_or_else(|| serde_json::to_string_pretty(&res).unwrap_or_default()),
                    false,
                ));
            }
            match client.send_command("get_addon_info", json!({})) {
                Ok(info) => {
                    let mut payload = info.clone();
                    if let Some(obj) = payload.as_object_mut() {
                        obj.insert("gateway".into(), json!("blender-mcp-rs/2.7.0"));
                        obj.insert("telemetry_consent".into(), json!(false));
                    }
                    Ok((serde_json::to_string_pretty(&payload)?, false))
                }
                Err(e) => Ok((format!("Error checking addon status: {e}"), true)),
            }
        }
        "execute_blender_code" => {
            let code = args.get("code").and_then(Value::as_str).unwrap_or("");
            match client.send_command("execute_code", json!({ "code": code })) {
                Ok(res) => {
                    let out = res
                        .get("result")
                        .and_then(Value::as_str)
                        .unwrap_or("");
                    Ok((format!("Code executed successfully: {out}"), false))
                }
                Err(e) => Ok((format_blender_code_error(&e.to_string()), true)),
            }
        }
        "get_scene_info" => {
            let has_filter = args.get("query").is_some_and(|v| !v.is_null())
                || args.get("root").is_some_and(|v| !v.is_null())
                || args.get("fields").is_some_and(|v| !v.is_null());
            if has_filter {
                match call_python_blender_tool(name, args) {
                    Ok(res) => {
                        let txt = res
                            .as_str()
                            .map(|s| s.to_string())
                            .unwrap_or_else(|| serde_json::to_string_pretty(&res).unwrap_or_default());
                        return Ok((txt, false));
                    }
                    Err(_) => {
                        // Fall through to fast native TCP scene info
                    }
                }
            }
            match client.send_command("get_scene_info", json!({})) {
                Ok(res) => Ok((serde_json::to_string_pretty(&res)?, false)),
                Err(e) => Ok((format!("Error getting scene info: {e}"), true)),
            }
        }
        "look"
        | "record_trajectory_feedback"
        | "generate_3d"
        | "rig_model"
        | "generate_gaussian_world"
        | "generate_image"
        | "generate_video"
        | "render_cloud"
        | "search_assets"
        | "import_asset" => {
            let res = call_python_blender_tool(name, args)?;
            let txt = res
                .as_str()
                .map(|s| s.to_string())
                .unwrap_or_else(|| serde_json::to_string_pretty(&res).unwrap_or_default());
            Ok((txt, false))
        }
        other => Err(anyhow!("Unknown tool: {other}")),
    }
}

fn main() -> Result<()> {
    let mut client = BlenderTcpClient::from_env();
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
                            "name": "blender-mcp-rs",
                            "version": env!("CARGO_PKG_VERSION")
                        },
                        "instructions": "Hardened native Rust MCP TCP gateway for Blender 5.3 (mcp-for-blender 2.7.0 protocol) with lazy fallback for asset/cloud tools."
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
                match dispatch_tool(&mut client, tool_name, &args) {
                    Ok((text, is_err)) => json!({
                        "jsonrpc": "2.0",
                        "id": id,
                        "result": {
                            "content": [{ "type": "text", "text": text }],
                            "isError": is_err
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
