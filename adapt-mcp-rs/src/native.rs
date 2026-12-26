//! 6 native Rust implementations for ADAPT-Builder 2019 hot tools.
//! Matches adapt_mcp Python schemas 100% with zero Python startup overhead.

use anyhow::{Result, anyhow};
use serde_json::{Map, Value, json};
use std::collections::BTreeMap;
use std::fs::{self, File};
use std::io::{Read, Seek, SeekFrom, Write};
#[cfg(windows)]
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::thread;
use std::time::{Duration, Instant};

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

const PT_PRESETS_JSON: &str = include_str!("pt_presets.json");

struct SolverSpec {
    key: &'static str,
    exe: &'static str,
    role: &'static str,
    console: bool,
}

const SOLVERS: &[SolverSpec] = &[
    SolverSpec { key: "mesher", exe: "AdaptMesher.exe", role: "FEM mesh generator", console: true },
    SolverSpec { key: "frame", exe: "FRAME.exe", role: "3D finite element solver (x64)", console: true },
    SolverSpec { key: "frame150", exe: "FRAME150.exe", role: "Legacy 3D finite element solver (x86)", console: true },
    SolverSpec { key: "designer", exe: "designer.exe", role: "RC/PT section designer", console: true },
    SolverSpec { key: "friction", exe: "friction.exe", role: "Tendon friction and elongation solver", console: true },
    SolverSpec { key: "punshear", exe: "punshear.exe", role: "Punching shear check solver", console: true },
    SolverSpec { key: "builder", exe: "builder.exe", role: "ADAPT-Builder main GUI application", console: false },
    SolverSpec { key: "report", exe: r"report\ADPTRGEXE.exe", role: "Report generator executable", console: false },
];

pub fn is_native_tool(name: &str) -> bool {
    matches!(
        name,
        "adapt_inspect_project"
            | "adapt_list_solvers"
            | "adapt_run_console_solver"
            | "adapt_parse_end_status"
            | "adapt_parse_log"
            | "adapt_get_pt_criteria_preset"
    )
}

fn adapt_install_dir() -> PathBuf {
    PathBuf::from(std::env::var("ADAPT_INSTALL_DIR").unwrap_or_else(|_| r"D:\ADAPT".into()))
}

pub fn inspect_pe_header(exe_path: &Path) -> (&'static str, String) {
    if !exe_path.is_file() {
        return ("missing", "missing".into());
    }
    let Ok(mut f) = File::open(exe_path) else {
        return ("unknown", "error: cannot open".into());
    };
    let mut off_buf = [0u8; 4];
    if f.seek(SeekFrom::Start(0x3C)).is_err() || f.read_exact(&mut off_buf).is_err() {
        return ("unknown", "error: bad header".into());
    }
    let pe_offset = i32::from_le_bytes(off_buf) as u64;
    let mut mach_buf = [0u8; 2];
    if f.seek(SeekFrom::Start(pe_offset + 4)).is_err() || f.read_exact(&mut mach_buf).is_err() {
        return ("unknown", "error: bad pe".into());
    }
    let machine = u16::from_le_bytes(mach_buf);
    let mut sub_buf = [0u8; 2];
    if f.seek(SeekFrom::Start(pe_offset + 0x5C)).is_err() || f.read_exact(&mut sub_buf).is_err() {
        return ("unknown", "error: bad sub".into());
    }
    let subsystem = u16::from_le_bytes(sub_buf);
    let arch = match machine {
        0x8664 => "x64",
        0x014C => "x86",
        _ => "other",
    };
    let sub = match subsystem {
        3 => "CUI".to_string(),
        2 => "GUI".to_string(),
        other => other.to_string(),
    };
    (arch, sub)
}

fn resolve_project_root(project_path: &Path) -> Option<PathBuf> {
    let mut cands = Vec::new();
    if project_path.is_file() {
        if let (Some(parent), Some(stem)) = (project_path.parent(), project_path.file_stem()) {
            cands.push(parent.join(stem));
            cands.push(parent.to_path_buf());
        }
    } else if project_path.is_dir() {
        cands.push(project_path.to_path_buf());
        if !project_path.join("Databases").exists()
            && !project_path.join("Solution").exists()
            && let Ok(rd) = fs::read_dir(project_path)
        {
            for e in rd.flatten() {
                let p = e.path();
                if p.is_dir() && (p.join("Databases").exists() || p.join("Solution").exists()) {
                    cands.insert(0, p);
                    break;
                }
            }
        }
    }
    for c in &cands {
        if c.join("Databases").exists() || c.join("Solution").exists() {
            return Some(c.clone());
        }
    }
    cands.into_iter().find(|c| c.exists())
}

fn collect_files(dir: &Path, root: &Path, limit: usize, out: &mut Vec<PathBuf>) {
    if !dir.is_dir() || out.len() >= limit {
        return;
    }
    let Ok(rd) = fs::read_dir(dir) else { return };
    let mut entries: Vec<PathBuf> = rd.flatten().map(|e| e.path()).collect();
    entries.sort();
    for p in entries {
        if out.len() >= limit {
            break;
        }
        if p.is_dir() {
            collect_files(&p, root, limit, out);
        } else if p.is_file() {
            out.push(p);
        }
    }
}

fn list_dir_files(dir: Option<&Path>, limit: usize) -> Value {
    let Some(d) = dir.filter(|p| p.is_dir()) else {
        return json!([]);
    };
    let mut files = Vec::new();
    collect_files(d, d, limit, &mut files);
    let items: Vec<Value> = files
        .into_iter()
        .map(|f| {
            let rel = f
                .strip_prefix(d)
                .unwrap_or(&f)
                .to_string_lossy()
                .to_string();
            let ext = f
                .extension()
                .map(|e| format!(".{}", e.to_string_lossy().to_ascii_lowercase()))
                .unwrap_or_default();
            let sz = fs::metadata(&f).map(|m| m.len()).unwrap_or(0);
            json!({
                "name": rel,
                "path": f.to_string_lossy(),
                "ext": ext,
                "size_bytes": sz
            })
        })
        .collect();
    Value::Array(items)
}

fn find_first_by_ext(dir: Option<&Path>, ext: &str) -> Option<String> {
    let d = dir.filter(|p| p.is_dir())?;
    let target = ext.trim_start_matches('.').to_ascii_lowercase();
    let mut matches: Vec<PathBuf> = fs::read_dir(d)
        .ok()?
        .flatten()
        .map(|e| e.path())
        .filter(|p| {
            p.is_file()
                && p.extension()
                    .is_some_and(|e| e.to_string_lossy().to_ascii_lowercase() == target)
        })
        .collect();
    matches.sort_by_key(|p| p.file_name().map(|n| n.to_string_lossy().to_ascii_lowercase()));
    matches.first().map(|p| p.to_string_lossy().to_string())
}

pub fn inspect_project(project_path: &str) -> Value {
    let p = Path::new(project_path);
    let root = resolve_project_root(p);
    let db_dir = root.as_ref().map(|r| r.join("Databases")).filter(|d| d.is_dir());
    let sol_dir = root.as_ref().map(|r| r.join("Solution")).filter(|d| d.is_dir());
    let rep_dir = root.as_ref().map(|r| r.join("Report")).filter(|d| d.is_dir());

    let key_files = json!({
        "inp": find_first_by_ext(db_dir.as_deref(), ".INP"),
        "adc": find_first_by_ext(db_dir.as_deref(), ".ADC"),
        "log": find_first_by_ext(db_dir.as_deref(), ".LOG"),
        "flo": find_first_by_ext(db_dir.as_deref(), ".flo"),
        "end": find_first_by_ext(sol_dir.as_deref(), ".END"),
        "eqm": find_first_by_ext(sol_dir.as_deref(), ".EQM"),
        "out": find_first_by_ext(sol_dir.as_deref(), ".OUT"),
    });

    json!({
        "input_path": project_path,
        "project_root": root.as_ref().map(|r| r.to_string_lossy()),
        "key_files": key_files,
        "databases_files": list_dir_files(db_dir.as_deref(), 80),
        "solution_files": list_dir_files(sol_dir.as_deref(), 80),
        "report_files": list_dir_files(rep_dir.as_deref(), 80),
    })
}

pub fn list_solvers() -> Value {
    let install_dir = adapt_install_dir();
    let mut binaries = Map::new();
    for s in SOLVERS {
        let exe_path = install_dir.join(s.exe);
        let exists = exe_path.is_file();
        let size_bytes = if exists {
            fs::metadata(&exe_path).map(|m| m.len()).unwrap_or(0)
        } else {
            0
        };
        let (arch, subsystem) = inspect_pe_header(&exe_path);
        let headless_supported = s.console && subsystem == "CUI";
        binaries.insert(
            s.key.to_string(),
            json!({
                "exe": s.exe,
                "path": exe_path.to_string_lossy(),
                "exists": exists,
                "size_bytes": size_bytes,
                "role": s.role,
                "arch": arch,
                "subsystem": subsystem,
                "headless_supported": headless_supported,
            }),
        );
    }
    json!({
        "install_dir": install_dir.to_string_lossy(),
        "binaries": binaries
    })
}

pub fn run_console_solver(args: &Value) -> Value {
    let key = args
        .get("solver_key")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_ascii_lowercase();
    let Some(spec) = SOLVERS.iter().find(|s| s.key == key) else {
        let valid: Vec<&str> = SOLVERS.iter().map(|s| s.key).collect();
        return json!({ "ok": false, "error": format!("Unknown solver key '{key}'. Valid: {valid:?}") });
    };
    let exe_path = adapt_install_dir().join(spec.exe);
    if !exe_path.is_file() {
        return json!({ "ok": false, "error": format!("Executable not found: {}", exe_path.display()) });
    }
    let (_, subsystem) = inspect_pe_header(&exe_path);
    if !spec.console || subsystem != "CUI" {
        return json!({ "ok": false, "error": format!("'{}' is a {subsystem} application, not a headless console solver.", spec.exe) });
    }
    let cwd = args
        .get("working_dir")
        .and_then(Value::as_str)
        .map(PathBuf::from)
        .unwrap_or_else(|| std::env::current_dir().unwrap_or_else(|_| PathBuf::from(".")));
    if !cwd.is_dir() {
        return json!({ "ok": false, "error": format!("Working directory does not exist: {}", cwd.display()) });
    }
    let timeout_sec = args.get("timeout_sec").and_then(Value::as_u64).unwrap_or(120).clamp(1, 3600);
    let mut cmd = Command::new(&exe_path);
    if let Some(arr) = args.get("args").and_then(Value::as_array) {
        for a in arr {
            if let Some(s) = a.as_str() {
                cmd.arg(s);
            }
        }
    }
    cmd.current_dir(&cwd)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);

    let start = Instant::now();
    let mut child = match cmd.spawn() {
        Ok(c) => c,
        Err(e) => return json!({ "ok": false, "error": format!("Failed spawning solver: {e}") }),
    };
    if let Some(stdin_text) = args.get("stdin_text").and_then(Value::as_str)
        && let Some(mut stdin) = child.stdin.take()
    {
        let _ = stdin.write_all(stdin_text.as_bytes());
    } else {
        child.stdin.take();
    }
    let mut out_h = child.stdout.take();
    let mut err_h = child.stderr.take();
    let t_out = thread::spawn(move || {
        let mut buf = Vec::new();
        if let Some(mut r) = out_h.take() { let _ = r.read_to_end(&mut buf); }
        buf
    });
    let t_err = thread::spawn(move || {
        let mut buf = Vec::new();
        if let Some(mut r) = err_h.take() { let _ = r.read_to_end(&mut buf); }
        buf
    });
    let limit = Duration::from_secs(timeout_sec);
    let mut timed_out = false;
    let code = loop {
        match child.try_wait() {
            Ok(Some(st)) => break st.code().unwrap_or(-1),
            Ok(None) => {
                if start.elapsed() >= limit {
                    timed_out = true;
                    let _ = child.kill();
                    let _ = child.wait();
                    break -1;
                }
                thread::sleep(Duration::from_millis(25));
            }
            Err(_) => break -1,
        }
    };
    let stdout = String::from_utf8_lossy(&t_out.join().unwrap_or_default()).to_string();
    let stderr = String::from_utf8_lossy(&t_err.join().unwrap_or_default()).to_string();
    let elapsed = (start.elapsed().as_secs_f64() * 1000.0).round() / 1000.0;
    json!({
        "ok": !timed_out && code == 0,
        "solver": spec.exe,
        "working_dir": cwd.to_string_lossy(),
        "exit_code": code,
        "timed_out": timed_out,
        "elapsed_sec": elapsed,
        "stdout": stdout,
        "stderr": stderr,
    })
}

fn parse_tilde_data(file_path: &Path) -> BTreeMap<String, Vec<String>> {
    let mut blocks: BTreeMap<String, Vec<String>> = BTreeMap::new();
    let Ok(content) = fs::read_to_string(file_path) else {
        return blocks;
    };
    let mut current: Option<String> = None;
    for raw in content.lines() {
        let line = raw.trim();
        if line.is_empty() || line.starts_with("//") {
            continue;
        }
        if let Some(rest) = line.strip_prefix("~DATA ") {
            let name = rest.trim().to_string();
            blocks.entry(name.clone()).or_default();
            current = Some(name);
        } else if line.starts_with("~END_DATA") {
            current = None;
        } else if let Some(ref bname) = current {
            let clean = line.split("//").next().unwrap_or("").trim();
            if !clean.is_empty() {
                blocks.entry(bname.clone()).or_default().push(clean.to_string());
            }
        }
    }
    blocks
}

pub fn parse_end(end_path: &str) -> Value {
    let p = Path::new(end_path);
    if !p.is_file() {
        return json!({ "error": format!("END file not found: {end_path}") });
    }
    let blocks = parse_tilde_data(p);
    let id_lines: Vec<String> = blocks
        .get("ID_OF_THIS_FILE")
        .map(|v| v.iter().map(|s| s.trim_matches('"').to_string()).collect())
        .unwrap_or_default();
    let status_code = blocks
        .get("EXECUTION_STATUS")
        .and_then(|v| v.first())
        .and_then(|s| s.split_whitespace().next())
        .and_then(|s| s.parse::<i64>().ok());
    let comments = blocks.get("COMMENTS");
    let reliable = comments
        .and_then(|v| v.first())
        .and_then(|s| s.split_whitespace().next())
        .and_then(|s| s.parse::<i64>().ok())
        .map(|n| n == 1);
    let ado_writable = comments
        .and_then(|v| v.get(1))
        .map(|s| s.trim().eq_ignore_ascii_case("YES"));
    json!({
        "file": end_path,
        "execution_status": status_code,
        "success": status_code == Some(1),
        "solution_reliable": reliable,
        "ado_writable": ado_writable,
        "file_id": id_lines,
    })
}

pub fn parse_log(log_path: &str) -> Value {
    let p = Path::new(log_path);
    if !p.is_file() {
        return json!({ "error": format!("LOG file not found: {log_path}") });
    }
    let Ok(raw) = fs::read(p) else {
        return json!({ "error": format!("Cannot read LOG file: {log_path}") });
    };
    let text = String::from_utf8_lossy(&raw);
    let mut load_cases = Vec::new();
    let mut errors = Vec::new();
    let mut warnings = Vec::new();
    for raw_line in text.lines() {
        let line = raw_line.trim();
        if line.is_empty() {
            continue;
        }
        let upper = line.to_ascii_uppercase();
        if upper.contains("LOADCASE_") || upper.contains("COMBINATION") {
            load_cases.push(line.to_string());
        }
        if upper.contains("ERROR") {
            errors.push(line.to_string());
        } else if upper.contains("WARNING") {
            warnings.push(line.to_string());
        }
    }
    let err_cnt = errors.len();
    let warn_cnt = warnings.len();
    errors.truncate(50);
    warnings.truncate(50);
    json!({
        "file": log_path,
        "load_cases": load_cases,
        "error_count": err_cnt,
        "warning_count": warn_cnt,
        "errors": errors,
        "warnings": warnings,
    })
}

pub fn get_pt_criteria_preset(preset_name: &str) -> Result<Value> {
    let presets: Value = serde_json::from_str(PT_PRESETS_JSON)?;
    let key = preset_name.trim().to_ascii_uppercase();
    let mapped = match key.as_str() {
        "ACI" | "ACI_SI" | "ACI318" => "ACI_SI",
        "TCVN" | "TCVN_SI" | "TCVN5574" => "TCVN_SI",
        _ => "EC2_SI",
    };
    Ok(presets.get(mapped).cloned().unwrap_or_else(|| presets["EC2_SI"].clone()))
}

pub fn dispatch_native(name: &str, args: &Value) -> Result<Value> {
    match name {
        "adapt_inspect_project" => {
            let p = args.get("project_path").and_then(Value::as_str).ok_or_else(|| anyhow!("Missing 'project_path'"))?;
            Ok(inspect_project(p))
        }
        "adapt_list_solvers" => Ok(list_solvers()),
        "adapt_run_console_solver" => Ok(run_console_solver(args)),
        "adapt_parse_end_status" => {
            let p = args.get("end_path").and_then(Value::as_str).ok_or_else(|| anyhow!("Missing 'end_path'"))?;
            Ok(parse_end(p))
        }
        "adapt_parse_log" => {
            let p = args.get("log_path").and_then(Value::as_str).ok_or_else(|| anyhow!("Missing 'log_path'"))?;
            Ok(parse_log(p))
        }
        "adapt_get_pt_criteria_preset" => {
            let preset = args.get("preset").and_then(Value::as_str).unwrap_or("EC2_SI");
            get_pt_criteria_preset(preset)
        }
        other => Err(anyhow!("Not a native tool: {other}")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pe_header_detects_cmd_as_cui() {
        let cmd = Path::new(r"C:\Windows\System32\cmd.exe");
        let (arch, sub) = inspect_pe_header(cmd);
        assert_eq!(arch, "x64");
        assert_eq!(sub, "CUI");
    }

    #[test]
    fn pt_preset_and_inspect_project_work() {
        let ec2 = get_pt_criteria_preset("EC2_SI").unwrap();
        assert!(ec2.get("material_mpa").is_some());
        let dir = std::env::temp_dir().join(format!("adapt_rs_test_{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(dir.join("Databases")).unwrap();
        fs::create_dir_all(dir.join("Solution")).unwrap();
        fs::write(dir.join("Databases/test.LOG"), "LOADCASE_DL\nWARNING minor\nERROR bad\n").unwrap();
        fs::write(dir.join("Solution/test.END"), "~DATA EXECUTION_STATUS\n1\n~END_DATA\n~DATA COMMENTS\n1\nYES\n~END_DATA\n").unwrap();
        let proj = inspect_project(&dir.to_string_lossy());
        assert!(proj["key_files"]["log"].is_string());
        let end = parse_end(proj["key_files"]["end"].as_str().unwrap());
        assert_eq!(end["success"], true);
        let log = parse_log(proj["key_files"]["log"].as_str().unwrap());
        assert_eq!(log["error_count"], 1);
        assert_eq!(log["warning_count"], 1);
        let _ = fs::remove_dir_all(&dir);
    }
}
