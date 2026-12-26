//! 8 native Rust implementations for windows-mcp 0.9.1 system tools.
//! Runs in milliseconds without ever spawning Python or fastmcp.

use anyhow::{Context, Result, anyhow};
use serde_json::{Value, json};
use std::fs::{self, OpenOptions};
use std::io::{Read, Write};
#[cfg(windows)]
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

pub fn is_native_tool(name: &str) -> bool {
    matches!(
        name,
        "Wait"
            | "ControlStatus"
            | "PowerShell"
            | "FileSystem"
            | "Process"
            | "Registry"
            | "Clipboard"
            | "Notification"
    )
}

fn base64_encode(input: &[u8]) -> String {
    const TABLE: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(input.len().div_ceil(3) * 4);
    for chunk in input.chunks(3) {
        let b0 = chunk[0] as u32;
        let b1 = if chunk.len() > 1 { chunk[1] as u32 } else { 0 };
        let b2 = if chunk.len() > 2 { chunk[2] as u32 } else { 0 };
        let n = (b0 << 16) | (b1 << 8) | b2;
        out.push(TABLE[((n >> 18) & 63) as usize] as char);
        out.push(TABLE[((n >> 12) & 63) as usize] as char);
        if chunk.len() > 1 {
            out.push(TABLE[((n >> 6) & 63) as usize] as char);
        } else {
            out.push('=');
        }
        if chunk.len() > 2 {
            out.push(TABLE[(n & 63) as usize] as char);
        } else {
            out.push('=');
        }
    }
    out
}

fn encode_utf16le_b64(script: &str) -> String {
    let mut bytes = Vec::with_capacity(script.len() * 2);
    for unit in script.encode_utf16() {
        bytes.extend_from_slice(&unit.to_le_bytes());
    }
    base64_encode(&bytes)
}

fn truncate_str(s: &str, max_chars: usize) -> (String, bool) {
    if s.chars().count() <= max_chars {
        (s.to_string(), false)
    } else {
        let cut: String = s.chars().take(max_chars).collect();
        (cut, true)
    }
}

pub fn run_powershell(command: &str, timeout_sec: u64, max_output: usize, sta: bool) -> Result<Value> {
    let wrapped = format!(
        "$ProgressPreference='SilentlyContinue'; [Console]::OutputEncoding=[System.Text.Encoding]::UTF8; $OutputEncoding=[System.Text.Encoding]::UTF8; {command}"
    );
    let encoded = encode_utf16le_b64(&wrapped);
    let mut cmd = Command::new("powershell.exe");
    cmd.arg("-NoProfile").arg("-NonInteractive");
    if sta {
        cmd.arg("-STA");
    }
    cmd.args(["-EncodedCommand", &encoded])
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);

    let mut child = cmd.spawn().context("Spawning powershell.exe")?;
    let mut stdout_handle = child.stdout.take();
    let mut stderr_handle = child.stderr.take();

    let out_thread = thread::spawn(move || {
        let mut buf = Vec::new();
        if let Some(mut s) = stdout_handle.take() {
            let _ = s.read_to_end(&mut buf);
        }
        buf
    });
    let err_thread = thread::spawn(move || {
        let mut buf = Vec::new();
        if let Some(mut s) = stderr_handle.take() {
            let _ = s.read_to_end(&mut buf);
        }
        buf
    });

    let start = Instant::now();
    let limit = Duration::from_secs(timeout_sec.clamp(1, 600));
    let mut timed_out = false;
    let exit_code = loop {
        match child.try_wait()? {
            Some(status) => break status.code().unwrap_or(-1),
            None => {
                if start.elapsed() >= limit {
                    timed_out = true;
                    let _ = child.kill();
                    let _ = child.wait();
                    break -1;
                }
                thread::sleep(Duration::from_millis(20));
            }
        }
    };

    let stdout_raw = out_thread.join().unwrap_or_default();
    let stderr_raw = err_thread.join().unwrap_or_default();
    let stdout_str = String::from_utf8_lossy(&stdout_raw).trim_end().to_string();
    let stderr_str = String::from_utf8_lossy(&stderr_raw).trim_end().to_string();
    let (stdout, out_trunc) = truncate_str(&stdout_str, max_output);
    let (stderr, err_trunc) = truncate_str(&stderr_str, max_output);

    Ok(json!({
        "exit_code": exit_code,
        "timed_out": timed_out,
        "elapsed_ms": start.elapsed().as_millis(),
        "stdout": stdout,
        "stderr": stderr,
        "truncated": out_trunc || err_trunc,
    }))
}

fn format_mtime(path: &Path) -> u64 {
    fs::metadata(path)
        .and_then(|m| m.modified())
        .ok()
        .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

fn is_hidden(path: &Path) -> bool {
    path.file_name()
        .and_then(|n| n.to_str())
        .is_some_and(|n| n.starts_with('.'))
}

fn glob_match_simple(name: &str, pattern: &str) -> bool {
    let n = name.to_ascii_lowercase();
    let p = pattern.to_ascii_lowercase();
    if p == "*" || p.is_empty() {
        return true;
    }
    if let Some(rest) = p.strip_prefix('*')
        && let Some(mid) = rest.strip_suffix('*')
    {
        return n.contains(mid);
    }
    if let Some(ext) = p.strip_prefix('*') {
        return n.ends_with(ext);
    }
    if let Some(prefix) = p.strip_suffix('*') {
        return n.starts_with(prefix);
    }
    n == p || n.contains(&p)
}

fn collect_entries(
    dir: &Path,
    pattern: &str,
    recursive: bool,
    show_hidden: bool,
    limit: usize,
    out: &mut Vec<Value>,
) {
    if out.len() >= limit {
        return;
    }
    let Ok(rd) = fs::read_dir(dir) else {
        return;
    };
    let mut paths: Vec<PathBuf> = rd.flatten().map(|e| e.path()).collect();
    paths.sort();
    for p in paths {
        if out.len() >= limit {
            break;
        }
        if !show_hidden && is_hidden(&p) {
            continue;
        }
        let meta = match fs::metadata(&p) {
            Ok(m) => m,
            Err(_) => continue,
        };
        let fname = p
            .file_name()
            .map(|s| s.to_string_lossy().into_owned())
            .unwrap_or_default();
        if glob_match_simple(&fname, pattern) {
            out.push(json!({
                "name": fname,
                "path": p.to_string_lossy(),
                "is_dir": meta.is_dir(),
                "size_bytes": if meta.is_file() { meta.len() } else { 0 },
                "modified_unix": format_mtime(&p),
            }));
        }
        if recursive && meta.is_dir() {
            collect_entries(&p, pattern, true, show_hidden, limit, out);
        }
    }
}

fn copy_dir_recursive(src: &Path, dst: &Path) -> Result<()> {
    fs::create_dir_all(dst)?;
    for entry in fs::read_dir(src)? {
        let entry = entry?;
        let ty = entry.file_type()?;
        let to = dst.join(entry.file_name());
        if ty.is_dir() {
            copy_dir_recursive(&entry.path(), &to)?;
        } else {
            fs::copy(entry.path(), &to)?;
        }
    }
    Ok(())
}

pub fn run_filesystem(args: &Value) -> Result<Value> {
    let mode = args
        .get("mode")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_ascii_lowercase();
    let path_str = args
        .get("path")
        .and_then(Value::as_str)
        .ok_or_else(|| anyhow!("Missing required 'path'"))?;
    let path = Path::new(path_str);

    match mode.as_str() {
        "read" => {
            let content = fs::read_to_string(path)
                .with_context(|| format!("Reading {}", path.display()))?;
            let offset = args.get("offset").and_then(Value::as_u64).unwrap_or(1).max(1) as usize;
            let limit = args.get("limit").and_then(Value::as_u64).map(|v| v as usize);
            let lines: Vec<&str> = content.lines().collect();
            let start = offset.saturating_sub(1).min(lines.len());
            let end = match limit {
                Some(l) => (start + l).min(lines.len()),
                None => lines.len(),
            };
            let slice = lines[start..end].join("\n");
            Ok(json!({
                "path": path_str,
                "total_lines": lines.len(),
                "start_line": start + 1,
                "end_line": end,
                "content": slice
            }))
        }
        "write" => {
            let content = args.get("content").and_then(Value::as_str).unwrap_or("");
            let append = args.get("append").and_then(Value::as_bool).unwrap_or(false);
            if let Some(parent) = path.parent()
                && !parent.as_os_str().is_empty()
            {
                fs::create_dir_all(parent)?;
            }
            if append {
                let mut f = OpenOptions::new().create(true).append(true).open(path)?;
                f.write_all(content.as_bytes())?;
            } else {
                // Atomic write via sibling temp file
                let tmp = path.with_extension("winmcp_tmp");
                fs::write(&tmp, content.as_bytes())?;
                fs::rename(&tmp, path)?;
            }
            Ok(json!({ "ok": true, "path": path_str, "bytes": content.len(), "append": append }))
        }
        "append" => {
            let content = args.get("content").and_then(Value::as_str).unwrap_or("");
            if let Some(parent) = path.parent()
                && !parent.as_os_str().is_empty()
            {
                fs::create_dir_all(parent)?;
            }
            let mut f = OpenOptions::new().create(true).append(true).open(path)?;
            f.write_all(content.as_bytes())?;
            Ok(json!({ "ok": true, "path": path_str, "bytes_appended": content.len() }))
        }
        "list" | "search" => {
            let pattern = args
                .get("pattern")
                .and_then(Value::as_str)
                .unwrap_or("*");
            let recursive = args
                .get("recursive")
                .and_then(Value::as_bool)
                .unwrap_or(mode == "search");
            let show_hidden = args
                .get("show_hidden")
                .and_then(Value::as_bool)
                .unwrap_or(false);
            let limit = args.get("limit").and_then(Value::as_u64).unwrap_or(200) as usize;
            let mut entries = Vec::new();
            collect_entries(path, pattern, recursive, show_hidden, limit, &mut entries);
            Ok(json!({
                "path": path_str,
                "count": entries.len(),
                "truncated": entries.len() >= limit,
                "entries": entries
            }))
        }
        "info" => {
            let meta = fs::metadata(path)
                .with_context(|| format!("Stat {}", path.display()))?;
            let now_secs = SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .map(|d| d.as_secs())
                .unwrap_or(0);
            Ok(json!({
                "path": path_str,
                "exists": true,
                "is_file": meta.is_file(),
                "is_dir": meta.is_dir(),
                "readonly": meta.permissions().readonly(),
                "size_bytes": meta.len(),
                "modified_unix": format_mtime(path),
                "checked_unix": now_secs
            }))
        }
        "mkdir" | "create_dir" => {
            fs::create_dir_all(path)?;
            Ok(json!({ "ok": true, "path": path_str }))
        }
        "delete" | "remove" => {
            if !path.exists() {
                return Err(anyhow!("Path does not exist: {path_str}"));
            }
            if path.is_dir() {
                let recursive = args.get("recursive").and_then(Value::as_bool).unwrap_or(false);
                if recursive {
                    fs::remove_dir_all(path)?;
                } else {
                    fs::remove_dir(path)?;
                }
            } else {
                fs::remove_file(path)?;
            }
            Ok(json!({ "ok": true, "deleted": path_str }))
        }
        "move" => {
            let dst = args
                .get("destination")
                .and_then(Value::as_str)
                .ok_or_else(|| anyhow!("Missing 'destination'"))?;
            fs::rename(path, dst)?;
            Ok(json!({ "ok": true, "from": path_str, "to": dst }))
        }
        "copy" => {
            let dst = args
                .get("destination")
                .and_then(Value::as_str)
                .ok_or_else(|| anyhow!("Missing 'destination'"))?;
            let dst_p = Path::new(dst);
            if path.is_dir() {
                copy_dir_recursive(path, dst_p)?;
            } else {
                if let Some(parent) = dst_p.parent()
                    && !parent.as_os_str().is_empty()
                {
                    fs::create_dir_all(parent)?;
                }
                fs::copy(path, dst_p)?;
            }
            Ok(json!({ "ok": true, "from": path_str, "to": dst }))
        }
        other => Err(anyhow!("Unsupported FileSystem mode '{other}'")),
    }
}

pub fn run_process(args: &Value) -> Result<Value> {
    let mode = args
        .get("mode")
        .and_then(Value::as_str)
        .unwrap_or("list")
        .to_ascii_lowercase();
    match mode.as_str() {
        "list" => {
            let name_filter = args.get("name").and_then(Value::as_str).unwrap_or("");
            let sort_by = args.get("sort_by").and_then(Value::as_str).unwrap_or("memory");
            let limit = args.get("limit").and_then(Value::as_u64).unwrap_or(20).clamp(1, 200);
            let sort_expr = match sort_by.to_ascii_lowercase().as_str() {
                "cpu" => "CPU",
                "name" => "ProcessName",
                "pid" => "Id",
                _ => "WorkingSet64",
            };
            let filter_ps = if name_filter.is_empty() {
                String::new()
            } else {
                let esc = name_filter.replace('\'', "''");
                format!(" | Where-Object {{ $_.ProcessName -like '*{esc}*' }}")
            };
            let desc = if sort_expr == "ProcessName" || sort_expr == "Id" { "" } else { " -Descending" };
            let script = format!(
                "$p = Get-Process{filter_ps} | Sort-Object {sort_expr}{desc} | Select-Object -First {limit} Id, ProcessName, @{{N='MB';E={{[math]::Round($_.WorkingSet64/1MB,1)}}}}, @{{N='CPU';E={{if($_.CPU){{[math]::Round($_.CPU,2)}}else{{0}}}}}}; @($p) | ConvertTo-Json -Compress"
            );
            let res = run_powershell(&script, 15, 32768, false)?;
            let out = res["stdout"].as_str().unwrap_or("[]");
            let parsed: Value = serde_json::from_str(out).unwrap_or_else(|_| json!(out));
            Ok(json!({ "processes": parsed, "sort_by": sort_by, "limit": limit }))
        }
        "kill" => {
            let force = args.get("force").and_then(Value::as_bool).unwrap_or(false);
            let mut cmd = Command::new("taskkill");
            if force {
                cmd.arg("/F");
            }
            if let Some(pid) = args.get("pid").and_then(Value::as_u64) {
                cmd.args(["/PID", &pid.to_string()]);
            } else if let Some(name) = args.get("name").and_then(Value::as_str) {
                let img = if name.to_ascii_lowercase().ends_with(".exe") {
                    name.to_string()
                } else {
                    format!("{name}.exe")
                };
                cmd.args(["/IM", &img]);
            } else {
                return Err(anyhow!("Process kill requires 'pid' or 'name'"));
            }
            #[cfg(windows)]
            cmd.creation_flags(CREATE_NO_WINDOW);
            let out = cmd.output()?;
            Ok(json!({
                "ok": out.status.success(),
                "stdout": String::from_utf8_lossy(&out.stdout).trim(),
                "stderr": String::from_utf8_lossy(&out.stderr).trim()
            }))
        }
        other => Err(anyhow!("Unsupported Process mode '{other}'")),
    }
}

pub fn run_registry(args: &Value) -> Result<Value> {
    let mode = args
        .get("mode")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_ascii_lowercase();
    let path = args
        .get("path")
        .and_then(Value::as_str)
        .ok_or_else(|| anyhow!("Missing 'path'"))?;
    let name = args.get("name").and_then(Value::as_str).unwrap_or("");
    let val = args.get("value").and_then(Value::as_str).unwrap_or("");
    let reg_type = args.get("type").and_then(Value::as_str).unwrap_or("REG_SZ");

    let mut cmd = Command::new("reg.exe");
    match mode.as_str() {
        "get" => {
            cmd.args(["query", path]);
            if !name.is_empty() {
                cmd.args(["/v", name]);
            }
        }
        "list" => {
            cmd.args(["query", path]);
        }
        "set" => {
            cmd.args(["add", path]);
            if !name.is_empty() {
                cmd.args(["/v", name]);
            } else {
                cmd.arg("/ve");
            }
            cmd.args(["/t", reg_type, "/d", val, "/f"]);
        }
        "delete" => {
            cmd.args(["delete", path]);
            if !name.is_empty() {
                cmd.args(["/v", name]);
            }
            cmd.arg("/f");
        }
        other => return Err(anyhow!("Unsupported Registry mode '{other}'")),
    }
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);
    let out = cmd.output()?;
    Ok(json!({
        "ok": out.status.success(),
        "exit_code": out.status.code().unwrap_or(-1),
        "stdout": String::from_utf8_lossy(&out.stdout).trim(),
        "stderr": String::from_utf8_lossy(&out.stderr).trim()
    }))
}

pub fn run_clipboard(args: &Value) -> Result<Value> {
    let mode = args
        .get("mode")
        .and_then(Value::as_str)
        .unwrap_or("get")
        .to_ascii_lowercase();
    match mode.as_str() {
        "get" => {
            let res = run_powershell("Get-Clipboard -Raw", 10, 65536, true)?;
            Ok(json!({ "ok": res["exit_code"] == 0, "text": res["stdout"] }))
        }
        "set" => {
            let text = args.get("text").and_then(Value::as_str).unwrap_or("");
            let esc = text.replace('\'', "''");
            let res = run_powershell(&format!("Set-Clipboard -Value '{esc}'"), 10, 4096, true)?;
            Ok(json!({ "ok": res["exit_code"] == 0, "length": text.len() }))
        }
        other => Err(anyhow!("Unsupported Clipboard mode '{other}'")),
    }
}

pub fn run_notification(args: &Value) -> Result<Value> {
    let title = args.get("title").and_then(Value::as_str).unwrap_or("").replace('\'', "''");
    let message = args.get("message").and_then(Value::as_str).unwrap_or("").replace('\'', "''");
    let app_id = args
        .get("app_id")
        .and_then(Value::as_str)
        .unwrap_or("WindowsMCP")
        .replace('\'', "''");
    let script = format!(
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null; \
         $xml = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02); \
         $txt = $xml.GetElementsByTagName('text'); \
         $txt[0].AppendChild($xml.CreateTextNode('{title}')) | Out-Null; \
         $txt[1].AppendChild($xml.CreateTextNode('{message}')) | Out-Null; \
         $toast = [Windows.UI.Notifications.ToastNotification]::new($xml); \
         [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{app_id}').Show($toast); \
         Write-Output 'sent'"
    );
    let res = run_powershell(&script, 15, 4096, false)?;
    Ok(json!({
        "ok": res["exit_code"] == 0,
        "title": title,
        "message": message,
        "stderr": res["stderr"]
    }))
}

pub fn dispatch_native(name: &str, args: &Value, python_worker_running: bool) -> Result<Value> {
    match name {
        "Wait" => {
            let secs = args
                .get("duration")
                .and_then(Value::as_f64)
                .unwrap_or(0.0)
                .clamp(0.0, 300.0);
            thread::sleep(Duration::from_secs_f64(secs));
            Ok(json!({ "ok": true, "waited_seconds": secs }))
        }
        "ControlStatus" => Ok(json!({
            "runtime": "windows-mcp-rs",
            "version": env!("CARGO_PKG_VERSION"),
            "native_rust_tools": 8,
            "lazy_python_uia_tools": 13,
            "python_worker_running": python_worker_running,
            "note": "Use agent-desktop (Rust, ~25ms) for fastest UI Automation when possible."
        })),
        "PowerShell" => {
            let command = args
                .get("command")
                .and_then(Value::as_str)
                .ok_or_else(|| anyhow!("Missing 'command'"))?;
            let timeout = args.get("timeout").and_then(Value::as_u64).unwrap_or(30);
            let max_output = args.get("max_output").and_then(Value::as_u64).unwrap_or(20000) as usize;
            run_powershell(command, timeout, max_output, false)
        }
        "FileSystem" => run_filesystem(args),
        "Process" => run_process(args),
        "Registry" => run_registry(args),
        "Clipboard" => run_clipboard(args),
        "Notification" => run_notification(args),
        other => Err(anyhow!("Not a native tool: {other}")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn filesystem_roundtrip_and_info() {
        let dir = std::env::temp_dir().join(format!("winmcp_rs_test_{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        let file = dir.join("hello.txt");
        let fstr = file.to_string_lossy().to_string();
        run_filesystem(&json!({"mode":"write","path":fstr,"content":"a\nb\nc"})).unwrap();
        let r = run_filesystem(&json!({"mode":"read","path":fstr,"offset":2,"limit":2})).unwrap();
        assert_eq!(r["content"], "b\nc");
        let info = run_filesystem(&json!({"mode":"info","path":fstr})).unwrap();
        assert_eq!(info["is_file"], true);
        let lst = run_filesystem(&json!({"mode":"list","path":dir.to_string_lossy()})).unwrap();
        assert_eq!(lst["count"], 1);
        run_filesystem(&json!({"mode":"delete","path":dir.to_string_lossy(),"recursive":true})).unwrap();
    }

    #[test]
    fn powershell_echo_and_registry_query() {
        let ps = run_powershell("Write-Output 'rust-ok'", 10, 4096, false).unwrap();
        assert_eq!(ps["exit_code"], 0);
        assert!(ps["stdout"].as_str().unwrap().contains("rust-ok"));
        let reg = run_registry(&json!({"mode":"list","path":r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run"})).unwrap();
        assert_eq!(reg["ok"], true);
    }
}
