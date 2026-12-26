//! Hardened file-IPC bridge to REAPER's Lua script (reaper_mcp_bridge.lua).

use anyhow::{Context, Result, anyhow};
use serde_json::{Value, json};
use std::fs;
#[cfg(windows)]
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::atomic::{AtomicU64, Ordering};
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

static REQ_COUNTER: AtomicU64 = AtomicU64::new(1);

pub struct ReaperBridge {
    pub ipc_root: PathBuf,
    pub req_dir: PathBuf,
    pub res_dir: PathBuf,
    pub heartbeat_path: PathBuf,
}

impl ReaperBridge {
    pub fn new(ipc_root: impl Into<PathBuf>) -> Result<Self> {
        let root = ipc_root.into();
        let req_dir = root.join("req");
        let res_dir = root.join("res");
        let heartbeat_path = root.join("heartbeat.json");
        fs::create_dir_all(&req_dir)
            .with_context(|| format!("Creating {}", req_dir.display()))?;
        fs::create_dir_all(&res_dir)
            .with_context(|| format!("Creating {}", res_dir.display()))?;
        Ok(Self {
            ipc_root: root,
            req_dir,
            res_dir,
            heartbeat_path,
        })
    }

    pub fn default_bridge() -> Result<Self> {
        let root = std::env::var("REAPER_IPC_ROOT")
            .unwrap_or_else(|_| r"C:\Tools\reaper-mcp\ipc".to_string());
        Self::new(root)
    }

    /// Clean up stale req/res/tmp files older than `max_age`.
    pub fn cleanup_stale(&self, max_age: Duration) {
        let now = SystemTime::now();
        for dir in [&self.req_dir, &self.res_dir] {
            if let Ok(entries) = fs::read_dir(dir) {
                for entry in entries.flatten() {
                    let path = entry.path();
                    if let Ok(meta) = entry.metadata()
                        && meta.is_file()
                        && let Ok(mtime) = meta.modified()
                        && let Ok(age) = now.duration_since(mtime)
                        && age > max_age
                    {
                        let _ = fs::remove_file(&path);
                    }
                }
            }
        }
    }

    pub fn is_reaper_running() -> bool {
        let mut cmd = Command::new("tasklist");
        cmd.args(["/FI", "IMAGENAME eq reaper.exe", "/NH"]);
        #[cfg(windows)]
        cmd.creation_flags(CREATE_NO_WINDOW);
        match cmd.output() {
            Ok(out) => String::from_utf8_lossy(&out.stdout)
                .to_ascii_lowercase()
                .contains("reaper.exe"),
            Err(_) => false,
        }
    }

    pub fn get_heartbeat(&self) -> Value {
        if !self.heartbeat_path.exists() {
            return Value::Null;
        }
        let Ok(raw) = fs::read_to_string(&self.heartbeat_path) else {
            return Value::Null;
        };
        let Ok(mut data) = serde_json::from_str::<Value>(&raw) else {
            return Value::Null;
        };
        if let Some(obj) = data.as_object_mut() {
            let now_sec = SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .map(|d| d.as_secs_f64())
                .unwrap_or(0.0);
            let ts = obj.get("timestamp").and_then(Value::as_f64).unwrap_or(0.0);
            let age = now_sec - ts;
            let rounded = (age * 100.0).round() / 100.0;
            obj.insert("age_seconds".into(), json!(rounded));
            obj.insert("alive".into(), json!(age < 10.0));
        }
        data
    }

    fn next_req_id() -> String {
        let ms = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_millis())
            .unwrap_or(0);
        let pid = std::process::id();
        let seq = REQ_COUNTER.fetch_add(1, Ordering::Relaxed);
        format!("{ms}_{pid}_{seq:04x}")
    }

    /// Write JSON atomically to `ipc/req/<id>.json` via `.tmp` + rename, then wait with adaptive backoff.
    pub fn call(&self, cmd: &str, params: Value, timeout: Duration) -> Result<Value> {
        let req_id = Self::next_req_id();
        let tmp_file = self.req_dir.join(format!("{req_id}.tmp"));
        let req_file = self.req_dir.join(format!("{req_id}.json"));
        let res_file = self.res_dir.join(format!("{req_id}.json"));

        let payload = json!({
            "id": req_id,
            "cmd": cmd,
            "params": params
        });
        let bytes = serde_json::to_vec(&payload)?;
        fs::write(&tmp_file, &bytes)
            .with_context(|| format!("Writing temp IPC file {}", tmp_file.display()))?;
        fs::rename(&tmp_file, &req_file)
            .with_context(|| format!("Renaming IPC file to {}", req_file.display()))?;

        let start = Instant::now();
        let deadline = start + timeout;
        while Instant::now() < deadline {
            if res_file.exists() {
                if let Ok(raw) = fs::read_to_string(&res_file)
                    && !raw.trim().is_empty()
                    && let Ok(resp) = serde_json::from_str::<Value>(&raw)
                {
                    let _ = fs::remove_file(&res_file);
                    let ok = resp.get("ok").and_then(Value::as_bool).unwrap_or(false);
                    if !ok {
                        let msg = resp
                            .get("error")
                            .and_then(Value::as_str)
                            .unwrap_or("Unknown REAPER error");
                        return Err(anyhow!("{msg}"));
                    }
                    return Ok(resp.get("data").cloned().unwrap_or_else(|| json!({})));
                }
            }
            // Adaptive polling: fast 5ms initially, easing to 12ms then 20ms to save CPU
            let elapsed = start.elapsed();
            let sleep_ms = if elapsed < Duration::from_millis(150) {
                5
            } else if elapsed < Duration::from_secs(1) {
                12
            } else {
                20
            };
            thread::sleep(Duration::from_millis(sleep_ms));
        }

        let _ = fs::remove_file(&req_file);
        let _ = fs::remove_file(&tmp_file);
        let running = Self::is_reaper_running();
        let hint = if running {
            "REAPER is running, but the Lua bridge (reaper_mcp_bridge.lua) did not respond. Check if the evaluation dialog is open or run Scripts/reaper_mcp_bridge.lua."
        } else {
            "REAPER is not running. Launch REAPER first."
        };
        Err(anyhow!(
            "Timeout ({:.1}s) waiting for '{cmd}'. {hint}",
            timeout.as_secs_f64()
        ))
    }
}

/// Remove a file safely ignoring missing-file errors.
#[allow(dead_code)]
pub fn remove_quiet(path: &Path) {
    let _ = fs::remove_file(path);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn heartbeat_returns_null_when_missing() {
        let dir = std::env::temp_dir().join(format!("reaper_mcp_test_{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        let bridge = ReaperBridge::new(&dir).unwrap();
        assert!(bridge.get_heartbeat().is_null());
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn ipc_roundtrip_atomic_and_cleans_up() {
        let dir = std::env::temp_dir().join(format!("reaper_mcp_rt_{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        let bridge = ReaperBridge::new(&dir).unwrap();
        let req_dir = bridge.req_dir.clone();
        let res_dir = bridge.res_dir.clone();

        let mock = thread::spawn(move || {
            for _ in 0..100 {
                if let Ok(entries) = fs::read_dir(&req_dir) {
                    for e in entries.flatten() {
                        let p = e.path();
                        if p.extension().and_then(|x| x.to_str()) == Some("json") {
                            let raw = fs::read_to_string(&p).unwrap();
                            let req: Value = serde_json::from_str(&raw).unwrap();
                            let id = req["id"].as_str().unwrap();
                            let _ = fs::remove_file(&p);
                            let resp = json!({"id": id, "ok": true, "data": {"pong": true}});
                            fs::write(res_dir.join(format!("{id}.json")), resp.to_string()).unwrap();
                            return;
                        }
                    }
                }
                thread::sleep(Duration::from_millis(5));
            }
        });

        let data = bridge
            .call("ping", json!({}), Duration::from_secs(2))
            .unwrap();
        assert_eq!(data["pong"], json!(true));
        mock.join().unwrap();
        let _ = fs::remove_dir_all(&dir);
    }
}
