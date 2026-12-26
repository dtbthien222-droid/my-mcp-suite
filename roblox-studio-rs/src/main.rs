//! Fast-start (<20ms) self-healing native Rust MCP gateway for robloxstudio-mcp v2.7.0.
//! - Answers `initialize` and `tools/list` immediately from embedded exact v2.7.0 schema.
//! - Warms up the Node HTTP bridge worker in the background upon `notifications/initialized`
//!   so `MCPPlugin.rbxmx` connects immediately without blocking MCP client startup.
//! - Auto-restarts the Node worker once if it crashes or closes stdout.
//! - Kills the Node worker cleanly when stdin closes so no orphan process holds the port.

use anyhow::{Context, Result, anyhow};
use serde_json::{Value, json};
use std::io::{self, BufRead, BufReader, Write};
#[cfg(windows)]
use std::os::windows::process::CommandExt;
use std::process::{Child, ChildStdin, ChildStdout, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::thread;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

const TOOLS_JSON: &str = include_str!("tools.json");
const NODE_ENTRY: &str = r"C:\Tools\robloxstudio-mcp\src-v2.7.0\packages\robloxstudio-mcp\dist\index.js";

struct NodeWorker {
    child: Option<Child>,
    stdin: Option<ChildStdin>,
    stdout: Option<BufReader<ChildStdout>>,
    next_id: u64,
}

impl NodeWorker {
    fn new() -> Self {
        Self {
            child: None,
            stdin: None,
            stdout: None,
            next_id: 1,
        }
    }

    fn is_running(&mut self) -> bool {
        if let Some(child) = self.child.as_mut() {
            match child.try_wait() {
                Ok(None) => return true,
                _ => {
                    self.shutdown();
                    return false;
                }
            }
        }
        false
    }

    fn shutdown(&mut self) {
        self.stdin.take();
        self.stdout.take();
        if let Some(mut child) = self.child.take() {
            let _ = child.kill();
            let _ = child.wait();
        }
    }

    fn ensure_started(&mut self) -> Result<()> {
        if self.is_running() && self.stdin.is_some() && self.stdout.is_some() {
            return Ok(());
        }
        self.shutdown();

        let mut cmd = Command::new("node");
        cmd.arg(NODE_ENTRY)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null());
        #[cfg(windows)]
        cmd.creation_flags(CREATE_NO_WINDOW);

        let mut child = cmd
            .spawn()
            .with_context(|| format!("Spawning node worker '{NODE_ENTRY}'"))?;
        let stdin = child.stdin.take().ok_or_else(|| anyhow!("Missing worker stdin"))?;
        let stdout = BufReader::new(child.stdout.take().ok_or_else(|| anyhow!("Missing worker stdout"))?);
        self.child = Some(child);
        self.stdin = Some(stdin);
        self.stdout = Some(stdout);

        let init_id = self.alloc_id();
        let _ = self.roundtrip_raw(
            init_id,
            &json!({
                "jsonrpc": "2.0",
                "id": init_id,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": { "name": "roblox-studio-rs", "version": env!("CARGO_PKG_VERSION") }
                }
            }),
        )?;
        let stdin = self.stdin.as_mut().ok_or_else(|| anyhow!("Worker stdin closed"))?;
        writeln!(stdin, "{}", json!({ "jsonrpc": "2.0", "method": "notifications/initialized" }))?;
        stdin.flush()?;
        Ok(())
    }

    fn alloc_id(&mut self) -> u64 {
        let id = self.next_id;
        self.next_id += 1;
        id
    }

    fn roundtrip_raw(&mut self, target_id: u64, payload: &Value) -> Result<Value> {
        let stdin = self.stdin.as_mut().ok_or_else(|| anyhow!("Worker stdin closed"))?;
        writeln!(stdin, "{payload}")?;
        stdin.flush()?;

        let stdout = self.stdout.as_mut().ok_or_else(|| anyhow!("Worker stdout closed"))?;
        let mut line = String::new();
        loop {
            line.clear();
            let n = stdout.read_line(&mut line)?;
            if n == 0 {
                return Err(anyhow!("Node worker closed stdout unexpectedly"));
            }
            let trimmed = line.trim();
            if !trimmed.starts_with('{') {
                continue;
            }
            if let Ok(msg) = serde_json::from_str::<Value>(trimmed)
                && msg.get("id").and_then(Value::as_u64) == Some(target_id)
            {
                return Ok(msg);
            }
        }
    }

    fn call_tool(&mut self, name: &str, args: &Value) -> Result<Value> {
        for attempt in 0..2 {
            if let Err(e) = self.ensure_started() {
                if attempt == 1 {
                    return Err(e);
                }
                self.shutdown();
                continue;
            }
            let id = self.alloc_id();
            let req = json!({
                "jsonrpc": "2.0",
                "id": id,
                "method": "tools/call",
                "params": { "name": name, "arguments": args }
            });
            match self.roundtrip_raw(id, &req) {
                Ok(resp) => {
                    if let Some(res) = resp.get("result") {
                        return Ok(res.clone());
                    }
                    if let Some(err) = resp.get("error") {
                        let msg = err.get("message").and_then(Value::as_str).unwrap_or("Node worker error");
                        return Err(anyhow!("{msg}"));
                    }
                    return Err(anyhow!("Malformed worker JSON-RPC response"));
                }
                Err(e) => {
                    self.shutdown();
                    if attempt == 1 {
                        return Err(e);
                    }
                }
            }
        }
        Err(anyhow!("Node worker call failed after restart"))
    }
}

impl Drop for NodeWorker {
    fn drop(&mut self) {
        self.shutdown();
    }
}

fn main() -> Result<()> {
    let tools: Value = serde_json::from_str(TOOLS_JSON)?;
    let worker = Arc::new(Mutex::new(NodeWorker::new()));
    let mut warmed = false;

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
            if method == "notifications/initialized" && !warmed {
                warmed = true;
                // Warm up the Node HTTP bridge in background unless explicitly disabled (e.g. benchmark mode)
                let no_warmup = std::env::var("ROBLOX_MCP_NO_WARMUP")
                    .is_ok_and(|v| matches!(v.as_str(), "1" | "true" | "yes"));
                if !no_warmup {
                    let w = Arc::clone(&worker);
                    thread::spawn(move || {
                        if let Ok(mut guard) = w.lock() {
                            let _ = guard.ensure_started();
                        }
                    });
                }
            }
            continue;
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
                            "name": "roblox-studio-rs",
                            "version": env!("CARGO_PKG_VERSION")
                        },
                        "instructions": "Fast-start self-healing Rust gateway for robloxstudio-mcp v2.7.0 (background HTTP bridge warm-up + auto-restart)."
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
                let res = match worker.lock() {
                    Ok(mut guard) => guard.call_tool(name, &args),
                    Err(_) => Err(anyhow!("Worker mutex poisoned")),
                };
                match res {
                    Ok(inner) => json!({ "jsonrpc": "2.0", "id": id, "result": inner }),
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

    if let Ok(mut guard) = worker.lock() {
        guard.shutdown();
    }
    Ok(())
}
