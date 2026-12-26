//! Persistent lazy JSON-RPC stdio proxy to a child MCP server process.
//! Spawns on first forwarded call, performs handshake, auto-restarts once on
//! pipe failure, and kills the child cleanly on Drop so no orphan processes remain.

use anyhow::{Context, Result, anyhow};
use serde_json::{Value, json};
use std::io::{BufRead, BufReader, Write};
#[cfg(windows)]
use std::os::windows::process::CommandExt;
use std::process::{Child, ChildStdin, ChildStdout, Command, Stdio};

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

pub struct ChildMcpProxy {
    exe: String,
    args: Vec<String>,
    envs: Vec<(String, String)>,
    child: Option<Child>,
    stdin: Option<ChildStdin>,
    stdout: Option<BufReader<ChildStdout>>,
    next_id: u64,
}

impl ChildMcpProxy {
    pub fn new(exe: impl Into<String>, args: Vec<String>, envs: Vec<(String, String)>) -> Self {
        Self {
            exe: exe.into(),
            args,
            envs,
            child: None,
            stdin: None,
            stdout: None,
            next_id: 1,
        }
    }

    pub fn is_running(&mut self) -> bool {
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

    pub fn shutdown(&mut self) {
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

        let mut cmd = Command::new(&self.exe);
        cmd.args(&self.args)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null());
        for (k, v) in &self.envs {
            cmd.env(k, v);
        }
        #[cfg(windows)]
        cmd.creation_flags(CREATE_NO_WINDOW);

        let mut child = cmd
            .spawn()
            .with_context(|| format!("Spawning lazy MCP worker '{}'", self.exe))?;
        let stdin = child
            .stdin
            .take()
            .ok_or_else(|| anyhow!("Missing child stdin"))?;
        let stdout = BufReader::new(
            child
                .stdout
                .take()
                .ok_or_else(|| anyhow!("Missing child stdout"))?,
        );
        self.child = Some(child);
        self.stdin = Some(stdin);
        self.stdout = Some(stdout);

        let init_id = self.alloc_id();
        let init_req = json!({
            "jsonrpc": "2.0",
            "id": init_id,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": { "name": "windows-mcp-rs", "version": env!("CARGO_PKG_VERSION") }
            }
        });
        let _ = self.roundtrip_raw(init_id, &init_req)?;
        self.send_notification(&json!({
            "jsonrpc": "2.0",
            "method": "notifications/initialized"
        }))?;
        Ok(())
    }

    fn alloc_id(&mut self) -> u64 {
        let id = self.next_id;
        self.next_id += 1;
        id
    }

    fn send_notification(&mut self, payload: &Value) -> Result<()> {
        let stdin = self
            .stdin
            .as_mut()
            .ok_or_else(|| anyhow!("Worker stdin closed"))?;
        writeln!(stdin, "{payload}")?;
        stdin.flush()?;
        Ok(())
    }

    fn roundtrip_raw(&mut self, target_id: u64, payload: &Value) -> Result<Value> {
        let stdin = self
            .stdin
            .as_mut()
            .ok_or_else(|| anyhow!("Worker stdin closed"))?;
        writeln!(stdin, "{payload}")?;
        stdin.flush()?;

        let stdout = self
            .stdout
            .as_mut()
            .ok_or_else(|| anyhow!("Worker stdout closed"))?;
        let mut line = String::new();
        loop {
            line.clear();
            let n = stdout.read_line(&mut line)?;
            if n == 0 {
                return Err(anyhow!("Worker closed stdout unexpectedly"));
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

    /// Forward a `tools/call` and return the inner `result` object directly (with 1 auto-restart).
    pub fn call_tool(&mut self, name: &str, args: &Value) -> Result<Value> {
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
                        let msg = err
                            .get("message")
                            .and_then(Value::as_str)
                            .unwrap_or("Worker error");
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
        Err(anyhow!("Worker call failed after restart"))
    }
}

impl Drop for ChildMcpProxy {
    fn drop(&mut self) {
        self.shutdown();
    }
}
