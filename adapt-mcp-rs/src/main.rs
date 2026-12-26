//! Hybrid native Rust MCP stdio server for ADAPT-Builder 2019.
//! 6 hot tools run natively in Rust (<20ms startup); 26 calculation/DXF/XLSX/UIA
//! tools lazily proxy to the persistent Python adapt-mcp worker.

mod native;
mod proxy;

use anyhow::Result;
use proxy::ChildMcpProxy;
use serde_json::{Value, json};
use std::io::{self, BufRead, Write};

const TOOLS_JSON: &str = include_str!("tools.json");

fn main() -> Result<()> {
    let tools: Value = serde_json::from_str(TOOLS_JSON)?;
    let mut worker = ChildMcpProxy::new(
        r"C:\Tools\adapt-mcp\.venv\Scripts\python.exe",
        vec!["-m".into(), "adapt_mcp.server".into()],
        vec![("PYTHONUTF8".into(), "1".into())],
    );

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
                writeln!(
                    out,
                    "{}",
                    json!({
                        "jsonrpc": "2.0",
                        "id": Value::Null,
                        "error": { "code": -32700, "message": format!("Parse error: {e}") }
                    })
                )?;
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
                            "name": "adapt-mcp-rs",
                            "version": env!("CARGO_PKG_VERSION")
                        },
                        "instructions": "Hybrid native Rust ADAPT-Builder MCP (6 native Rust tools + 26 lazy Python calculation/DXF/XLSX/UIA tools)."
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
                let name = params.get("name").and_then(Value::as_str).unwrap_or("");
                let args = params.get("arguments").cloned().unwrap_or_else(|| json!({}));
                if native::is_native_tool(name) {
                    match native::dispatch_native(name, &args) {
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
                } else {
                    match worker.call_tool(name, &args) {
                        Ok(res) => json!({ "jsonrpc": "2.0", "id": id, "result": res }),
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

    worker.shutdown();
    Ok(())
}
