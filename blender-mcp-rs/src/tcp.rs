//! Hardened TCP client for BlenderMCP addon (127.0.0.1:9876).
//! Features: TCP_NODELAY, strict IPv4 resolution, complete JSON framing,
//! idle ping probe, automatic reconnect & retry for idempotent read commands,
//! and optional auto-launch via blender_bridge.py without silent --background fallback.

use anyhow::{Result, anyhow};
use serde_json::{Value, json};
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream, ToSocketAddrs};
#[cfg(windows)]
use std::os::windows::process::CommandExt;
use std::process::Command;
use std::time::{Duration, Instant};

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

const RETRYABLE_READ_COMMANDS: &[&str] = &[
    "ping",
    "get_addon_info",
    "get_scene_info",
    "get_object_info",
];

const CONNECT_TIMEOUT: Duration = Duration::from_secs(3);
const RESPONSE_TIMEOUT: Duration = Duration::from_secs(180);

pub struct BlenderTcpClient {
    host: String,
    port: u16,
    auto_launch: bool,
    wait_seconds: u64,
    idle_ping_after: Duration,
    stream: Option<TcpStream>,
    last_ok: Option<Instant>,
}

impl BlenderTcpClient {
    pub fn from_env() -> Self {
        let raw_host = std::env::var("BLENDER_HOST").unwrap_or_else(|_| "127.0.0.1".into());
        let host = if raw_host.eq_ignore_ascii_case("localhost") {
            "127.0.0.1".to_string()
        } else {
            raw_host
        };
        let port = std::env::var("BLENDER_PORT")
            .ok()
            .and_then(|s| s.parse::<u16>().ok())
            .unwrap_or(9876);
        let auto_launch = std::env::var("BLENDER_MCP_AUTO_LAUNCH")
            .map(|v| !matches!(v.trim().to_ascii_lowercase().as_str(), "0" | "false" | "no"))
            .unwrap_or(true);
        let wait_seconds = std::env::var("BLENDER_MCP_WAIT_SECONDS")
            .ok()
            .and_then(|s| s.parse::<f64>().ok())
            .map(|f| f.max(1.0) as u64)
            .unwrap_or(25);
        let idle_ping_secs = std::env::var("BLENDER_MCP_IDLE_PING_SECONDS")
            .ok()
            .and_then(|s| s.parse::<f64>().ok())
            .unwrap_or(5.0);
        Self {
            host,
            port,
            auto_launch,
            wait_seconds,
            idle_ping_after: Duration::from_secs_f64(idle_ping_secs.max(1.0)),
            stream: None,
            last_ok: None,
        }
    }

    fn resolve_addr(&self) -> Result<SocketAddr> {
        let target = format!("{}:{}", self.host, self.port);
        let mut addrs = target.to_socket_addrs()?;
        addrs
            .find(|a| a.is_ipv4())
            .or_else(|| target.to_socket_addrs().ok().and_then(|mut it| it.next()))
            .ok_or_else(|| anyhow!("Could not resolve Blender address {target}"))
    }

    pub fn disconnect(&mut self) {
        self.stream = None;
        self.last_ok = None;
    }

    fn connect_once(&mut self, timeout: Duration) -> Result<()> {
        let addr = self.resolve_addr()?;
        let sock = TcpStream::connect_timeout(&addr, timeout)?;
        let _ = sock.set_nodelay(true);
        let _ = sock.set_read_timeout(Some(RESPONSE_TIMEOUT));
        let _ = sock.set_write_timeout(Some(Duration::from_secs(15)));
        self.stream = Some(sock);
        self.last_ok = Some(Instant::now());
        Ok(())
    }

    fn is_socket_alive(&self) -> bool {
        let Some(sock) = &self.stream else {
            return false;
        };
        let mut buf = [0u8; 1];
        let _ = sock.set_nonblocking(true);
        let alive = match sock.peek(&mut buf) {
            Ok(0) => false, // EOF
            Ok(_) => true,
            Err(ref e) if e.kind() == std::io::ErrorKind::WouldBlock => true,
            Err(_) => false,
        };
        let _ = sock.set_nonblocking(false);
        alive
    }

    fn send_raw_once(&mut self, cmd_type: &str, params: &Value, read_timeout: Duration) -> Result<Value> {
        let sock = self
            .stream
            .as_mut()
            .ok_or_else(|| anyhow!("Not connected to Blender"))?;
        let _ = sock.set_read_timeout(Some(read_timeout));
        let payload = serde_json::to_vec(&json!({ "type": cmd_type, "params": params }))?;
        sock.write_all(&payload)?;
        sock.flush()?;

        let mut chunks: Vec<u8> = Vec::with_capacity(8192);
        let mut buf = [0u8; 8192];
        loop {
            match sock.read(&mut buf) {
                Ok(0) => {
                    if chunks.is_empty() {
                        return Err(anyhow!("Connection closed before receiving any data"));
                    }
                    break;
                }
                Ok(n) => {
                    chunks.extend_from_slice(&buf[..n]);
                    if let Ok(text) = std::str::from_utf8(&chunks)
                        && let Ok(parsed) = serde_json::from_str::<Value>(text)
                    {
                        if parsed.get("status").and_then(Value::as_str) == Some("error") {
                            let msg = parsed
                                .get("message")
                                .and_then(Value::as_str)
                                .unwrap_or("Unknown error from Blender");
                            return Err(anyhow!("{msg}"));
                        }
                        self.last_ok = Some(Instant::now());
                        return Ok(parsed.get("result").cloned().unwrap_or_else(|| json!({})));
                    }
                }
                Err(e)
                    if e.kind() == std::io::ErrorKind::TimedOut
                        || e.kind() == std::io::ErrorKind::WouldBlock =>
                {
                    return Err(anyhow!("Socket timeout waiting for '{cmd_type}'"));
                }
                Err(e) => {
                    return Err(anyhow!("Connection to Blender lost: {e}"));
                }
            }
        }
        let text = std::str::from_utf8(&chunks)
            .map_err(|e| anyhow!("Invalid UTF-8 response from Blender: {e}"))?;
        let parsed: Value = serde_json::from_str(text)?;
        if parsed.get("status").and_then(Value::as_str) == Some("error") {
            let msg = parsed
                .get("message")
                .and_then(Value::as_str)
                .unwrap_or("Unknown error from Blender");
            return Err(anyhow!("{msg}"));
        }
        self.last_ok = Some(Instant::now());
        Ok(parsed.get("result").cloned().unwrap_or_else(|| json!({})))
    }

    fn ensure_connected_with_bridge(&mut self) -> Result<()> {
        if self.connect_once(CONNECT_TIMEOUT).is_ok() {
            return Ok(());
        }
        let mut diag = String::new();
        if self.auto_launch {
            let py = r"C:\Tools\blender-mcp-local\.venv\Scripts\python.exe";
            let bridge = r"C:\Tools\blender-mcp-local\blender_bridge.py";
            let mut cmd = Command::new(py);
            cmd.args([
                bridge,
                "ensure",
                "--host",
                &self.host,
                "--port",
                &self.port.to_string(),
                "--wait",
                &self.wait_seconds.to_string(),
            ]);
            #[cfg(windows)]
            cmd.creation_flags(CREATE_NO_WINDOW);
            if let Ok(out) = cmd.output() {
                diag = String::from_utf8_lossy(&out.stdout).trim().to_string();
                if out.status.success() && self.connect_once(CONNECT_TIMEOUT).is_ok() {
                    return Ok(());
                }
            }
        }
        let hint = "IMPORTANT: Do NOT silently fall back to 'blender --background' for scene editing; stop and report this status to the user.";
        if diag.is_empty() {
            Err(anyhow!(
                "Could not connect to Blender at {}:{}. {hint}",
                self.host,
                self.port
            ))
        } else {
            Err(anyhow!(
                "Could not connect to Blender at {}:{}. [{diag}] {hint}",
                self.host,
                self.port
            ))
        }
    }

    pub fn send_command(&mut self, cmd_type: &str, params: Value) -> Result<Value> {
        if self.stream.is_some() {
            if !self.is_socket_alive() {
                self.disconnect();
            } else if cmd_type != "ping"
                && self
                    .last_ok
                    .is_some_and(|t| t.elapsed() > self.idle_ping_after)
            {
                if self
                    .send_raw_once("ping", &json!({}), Duration::from_secs(2))
                    .is_err()
                {
                    self.disconnect();
                }
            }
        }

        if self.stream.is_none() {
            self.ensure_connected_with_bridge()?;
        }

        match self.send_raw_once(cmd_type, &params, RESPONSE_TIMEOUT) {
            Ok(val) => Ok(val),
            Err(first_err) => {
                let err_text = first_err.to_string();
                let is_drop = err_text.contains("Connection to Blender lost")
                    || err_text.contains("Connection closed before receiving any data")
                    || err_text.contains("Socket timeout");
                if is_drop {
                    self.disconnect();
                }
                if RETRYABLE_READ_COMMANDS.contains(&cmd_type) && is_drop {
                    self.ensure_connected_with_bridge()?;
                    self.send_raw_once(cmd_type, &params, RESPONSE_TIMEOUT)
                } else {
                    Err(first_err)
                }
            }
        }
    }
}
