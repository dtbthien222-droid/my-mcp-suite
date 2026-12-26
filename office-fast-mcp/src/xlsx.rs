//! High-speed native Rust Excel (.xlsx/.xlsm/.xls/.xlsb/.ods) reader, searcher, and writer.

use crate::ooxml::{self, ReplacementRule, RewriteStats};
use anyhow::{Context, Result, anyhow};
use calamine::{Data, Reader, open_workbook_auto};
use regex::Regex;
use rust_xlsxwriter::{Format, FormatAlign, Workbook};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::fs;
use std::path::Path;
use std::time::Instant;

#[derive(Debug, Serialize)]
pub struct SheetSummary {
    pub name: String,
    pub rows: usize,
    pub cols: usize,
    pub non_empty_cells: usize,
    pub start_cell: String,
    pub end_cell: String,
}

#[derive(Debug, Serialize)]
pub struct XlsxInspectReport {
    pub path: String,
    pub file_bytes: u64,
    pub parse_ms: f64,
    pub sheet_count: usize,
    pub sheets: Vec<SheetSummary>,
}

#[derive(Debug, Serialize)]
pub struct XlsxReadReport {
    pub sheet: String,
    pub total_rows: usize,
    pub total_cols: usize,
    pub start_row: usize,
    pub returned_rows: usize,
    pub truncated: bool,
    pub parse_ms: f64,
    pub rows: Vec<Vec<Value>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub formulas: Option<Vec<Vec<Option<String>>>>,
}

#[derive(Debug, Serialize)]
pub struct XlsxSearchMatch {
    pub sheet: String,
    pub cell: String,
    pub row: usize,
    pub col: usize,
    pub value: Value,
}

#[derive(Debug, Deserialize)]
pub struct SheetInput {
    pub name: String,
    #[serde(default)]
    pub headers: Vec<String>,
    pub rows: Vec<Vec<Value>>,
}

/// Convert a `calamine::Data` value into a clean JSON `Value`.
fn data_to_json(cell: &Data) -> Value {
    match cell {
        Data::Empty => Value::Null,
        Data::Int(v) => json!(*v),
        Data::Float(v) => {
            if v.fract() == 0.0 && *v >= i64::MIN as f64 && *v <= i64::MAX as f64 {
                json!(*v as i64)
            } else {
                json!(*v)
            }
        }
        Data::String(s) => json!(s),
        Data::Bool(b) => json!(*b),
        Data::DateTime(dt) => json!(dt.to_string()),
        Data::DateTimeIso(s) | Data::DurationIso(s) => json!(s),
        Data::Error(e) => json!(format!("#{e:?}")),
    }
}

/// Inspect workbook structure (sheet dimensions & non-empty cell counts) without launching Excel.
pub fn inspect_xlsx(path: &Path) -> Result<XlsxInspectReport> {
    let t0 = Instant::now();
    let file_bytes = fs::metadata(path)
        .with_context(|| format!("Cannot stat {}", path.display()))?
        .len();
    let mut wb = open_workbook_auto(path)
        .with_context(|| format!("Failed to open workbook {}", path.display()))?;
    let names = wb.sheet_names();
    let mut sheets = Vec::with_capacity(names.len());

    for name in &names {
        if let Ok(range) = wb.worksheet_range(name) {
            let (r, c) = range.get_size();
            let start = range.start().unwrap_or((0, 0));
            let end = range.end().unwrap_or((0, 0));
            let non_empty = range.rows().flatten().filter(|v| !matches!(v, Data::Empty)).count();
            sheets.push(SheetSummary {
                name: name.clone(),
                rows: r,
                cols: c,
                non_empty_cells: non_empty,
                start_cell: format!("{}{}", ooxml::col_to_a1(start.1 as usize), start.0 + 1),
                end_cell: format!("{}{}", ooxml::col_to_a1(end.1 as usize), end.0 + 1),
            });
        }
    }

    Ok(XlsxInspectReport {
        path: path.display().to_string(),
        file_bytes,
        parse_ms: t0.elapsed().as_secs_f64() * 1000.0,
        sheet_count: sheets.len(),
        sheets,
    })
}

/// Read a sheet slice (0-based row/col indices) with optional formula strings.
pub fn read_range(
    path: &Path,
    sheet: Option<&str>,
    start_row: usize,
    max_rows: usize,
    start_col: usize,
    max_cols: usize,
    include_formulas: bool,
) -> Result<XlsxReadReport> {
    let t0 = Instant::now();
    let mut wb = open_workbook_auto(path)?;
    let names = wb.sheet_names();
    let sheet_name = match sheet {
        Some(s) if !s.is_empty() => s.to_string(),
        _ => names
            .first()
            .cloned()
            .ok_or_else(|| anyhow!("Workbook has no sheets"))?,
    };

    let range = wb
        .worksheet_range(&sheet_name)
        .with_context(|| format!("Sheet '{sheet_name}' not found"))?;
    let (total_rows, total_cols) = range.get_size();

    let end_row = (start_row + max_rows).min(total_rows);
    let end_col = (start_col + max_cols).min(total_cols);

    let mut out_rows = Vec::with_capacity(end_row.saturating_sub(start_row));
    for r in start_row..end_row {
        if let Some(row_slice) = range.rows().nth(r) {
            let cells = (start_col..end_col)
                .map(|c| row_slice.get(c).map(data_to_json).unwrap_or(Value::Null))
                .collect();
            out_rows.push(cells);
        }
    }

    let formulas = if include_formulas {
        let frange = wb.worksheet_formula(&sheet_name).ok();
        frange.map(|fr| {
            (start_row..end_row)
                .map(|r| {
                    (start_col..end_col)
                        .map(|c| {
                            fr.get_value((r as u32, c as u32))
                                .filter(|f| !f.is_empty())
                                .cloned()
                        })
                        .collect()
                })
                .collect()
        })
    } else {
        None
    };

    Ok(XlsxReadReport {
        sheet: sheet_name,
        total_rows,
        total_cols,
        start_row,
        returned_rows: out_rows.len(),
        truncated: end_row < total_rows || end_col < total_cols,
        parse_ms: t0.elapsed().as_secs_f64() * 1000.0,
        rows: out_rows,
        formulas,
    })
}

/// Search across sheets for matching cell values (case-insensitive substring or regex).
pub fn search_xlsx(
    path: &Path,
    query: &str,
    sheet: Option<&str>,
    regex_mode: bool,
    max_matches: usize,
) -> Result<Vec<XlsxSearchMatch>> {
    let mut wb = open_workbook_auto(path)?;
    let target_sheets = match sheet {
        Some(s) if !s.is_empty() => vec![s.to_string()],
        _ => wb.sheet_names(),
    };

    let re = if regex_mode {
        Some(Regex::new(query)?)
    } else {
        None
    };
    let needle = query.to_lowercase();
    let mut matches = Vec::new();

    for name in target_sheets {
        let Ok(range) = wb.worksheet_range(&name) else {
            continue;
        };
        let (r0, c0) = range.start().unwrap_or((0, 0));
        for (ri, row) in range.rows().enumerate() {
            for (ci, val) in row.iter().enumerate() {
                if matches!(val, Data::Empty) {
                    continue;
                }
                let text = val.to_string();
                let hit = match &re {
                    Some(rx) => rx.is_match(&text),
                    None => text.to_lowercase().contains(&needle),
                };
                if hit {
                    let abs_r = r0 as usize + ri;
                    let abs_c = c0 as usize + ci;
                    matches.push(XlsxSearchMatch {
                        sheet: name.clone(),
                        cell: format!("{}{}", ooxml::col_to_a1(abs_c), abs_r + 1),
                        row: abs_r + 1,
                        col: abs_c + 1,
                        value: data_to_json(val),
                    });
                    if matches.len() >= max_matches {
                        return Ok(matches);
                    }
                }
            }
        }
    }

    Ok(matches)
}

/// Wrap text longer than 50 chars cleanly into 2 balanced lines per `excel-standard-formatting`.
fn split_two_lines_if_long(text: &str) -> (String, usize) {
    if text.contains('\n') {
        let lines = text.lines().count().max(1);
        return (text.to_string(), lines);
    }
    let char_len = text.chars().count();
    if char_len <= 50 {
        return (text.to_string(), 1);
    }

    let mid = char_len / 2;
    let mut best_byte_idx: Option<usize> = None;
    let mut best_dist = usize::MAX;

    for (ci, (bi, ch)) in text.char_indices().enumerate() {
        if ch == ' ' {
            let dist = ci.abs_diff(mid);
            if dist < best_dist {
                best_dist = dist;
                best_byte_idx = Some(bi);
            }
        }
    }

    if let Some(idx) = best_byte_idx {
        let left = text[..idx].trim_end();
        let right = text[idx + 1..].trim_start();
        if !left.is_empty() && !right.is_empty() {
            return (format!("{left}\n{right}"), 2);
        }
    }

    (text.to_string(), 1)
}

/// Create a formatted `.xlsx` workbook in milliseconds using `rust_xlsxwriter`.
/// When `standard_format` is true, applies `excel-standard-formatting` rules:
/// Times New Roman 13pt, horizontal + vertical center, 2-line wrap > 50 chars,
/// auto-sized column widths, and flexible row heights >= 30pt.
pub fn create_xlsx(
    output_path: &Path,
    sheets: &[SheetInput],
    standard_format: bool,
    strip_empty_rows: bool,
) -> Result<Value> {
    let t0 = Instant::now();
    if let Some(parent) = output_path.parent().filter(|p| !p.as_os_str().is_empty()) {
        fs::create_dir_all(parent)?;
    }

    let mut wb = Workbook::new();
    let header_fmt = if standard_format {
        Format::new()
            .set_font_name("Times New Roman")
            .set_font_size(13)
            .set_bold()
            .set_align(FormatAlign::Center)
            .set_align(FormatAlign::VerticalCenter)
            .set_text_wrap()
    } else {
        Format::new().set_bold()
    };

    let cell_fmt = if standard_format {
        Format::new()
            .set_font_name("Times New Roman")
            .set_font_size(13)
            .set_align(FormatAlign::Center)
            .set_align(FormatAlign::VerticalCenter)
            .set_text_wrap()
    } else {
        Format::new()
    };

    let mut sheet_stats = Vec::new();
    for sheet_in in sheets {
        let ws = wb.add_worksheet();
        ws.set_name(&sheet_in.name)?;

        let mut col_max_chars: Vec<usize> = Vec::new();
        let mut row_cursor: u32 = 0;

        if !sheet_in.headers.is_empty() {
            col_max_chars.resize(sheet_in.headers.len(), 8);
            for (c_idx, h) in sheet_in.headers.iter().enumerate() {
                let (wrapped, _) = if standard_format {
                    split_two_lines_if_long(h)
                } else {
                    (h.clone(), 1)
                };
                let max_line = wrapped.lines().map(|l| l.chars().count()).max().unwrap_or(0);
                col_max_chars[c_idx] = col_max_chars[c_idx].max(max_line);
                ws.write_string_with_format(row_cursor, c_idx as u16, &wrapped, &header_fmt)?;
            }
            if standard_format {
                ws.set_row_height(row_cursor, 42.0)?;
            }
            row_cursor += 1;
        }

        let mut written_rows = 0usize;
        for row in &sheet_in.rows {
            if strip_empty_rows && row.iter().all(|v| v.is_null() || v.as_str().is_some_and(|s| s.trim().is_empty())) {
                continue;
            }
            if col_max_chars.len() < row.len() {
                col_max_chars.resize(row.len(), 8);
            }

            let mut max_lines_in_row = 1usize;
            for (c_idx, val) in row.iter().enumerate() {
                let col = c_idx as u16;
                match val {
                    Value::Null => {}
                    Value::Bool(b) => {
                        ws.write_boolean_with_format(row_cursor, col, *b, &cell_fmt)?;
                    }
                    Value::Number(n) => {
                        if let Some(f) = n.as_f64() {
                            ws.write_number_with_format(row_cursor, col, f, &cell_fmt)?;
                        }
                        let len = n.to_string().chars().count();
                        col_max_chars[c_idx] = col_max_chars[c_idx].max(len);
                    }
                    Value::String(s) => {
                        if s.starts_with('=') {
                            ws.write_formula_with_format(row_cursor, col, s.as_str(), &cell_fmt)?;
                        } else {
                            let (wrapped, lines) = if standard_format {
                                split_two_lines_if_long(s)
                            } else {
                                (s.clone(), 1)
                            };
                            max_lines_in_row = max_lines_in_row.max(lines);
                            let longest = wrapped.lines().map(|l| l.chars().count()).max().unwrap_or(0);
                            col_max_chars[c_idx] = col_max_chars[c_idx].max(longest);
                            ws.write_string_with_format(row_cursor, col, &wrapped, &cell_fmt)?;
                        }
                    }
                    other => {
                        let s = other.to_string();
                        col_max_chars[c_idx] = col_max_chars[c_idx].max(s.chars().count());
                        ws.write_string_with_format(row_cursor, col, &s, &cell_fmt)?;
                    }
                }
            }

            if standard_format {
                let h = (max_lines_in_row as f64 * 19.0 + 4.0).max(30.0);
                ws.set_row_height(row_cursor, h)?;
            }
            row_cursor += 1;
            written_rows += 1;
        }

        if standard_format {
            for (c_idx, max_len) in col_max_chars.iter().enumerate() {
                let width = ((*max_len as f64) * 1.15 + 4.0).clamp(10.0, 80.0);
                ws.set_column_width(c_idx as u16, width)?;
            }
        }

        sheet_stats.push(json!({
            "name": sheet_in.name,
            "data_rows": written_rows,
            "cols": col_max_chars.len(),
        }));
    }

    wb.save(output_path)?;
    Ok(json!({
        "status": "created",
        "path": output_path.display().to_string(),
        "elapsed_ms": t0.elapsed().as_secs_f64() * 1000.0,
        "sheets": sheet_stats,
    }))
}

/// Replace text inside `xl/sharedStrings.xml` and worksheet inline strings without touching formulas/charts.
pub fn batch_replace_xlsx(
    path: &Path,
    rules: &[ReplacementRule],
    regex_mode: bool,
    backup: bool,
) -> Result<RewriteStats> {
    let mut total_replacements = 0usize;
    let (parts_modified, backup_path) = ooxml::rewrite_zip_entries(path, backup, |name, data| {
        let is_target = name == "xl/sharedStrings.xml"
            || (name.starts_with("xl/worksheets/sheet") && name.ends_with(".xml"));
        if !is_target {
            return Ok(None);
        }
        let (updated, count) = ooxml::replace_in_xml_text_nodes(&data, rules, regex_mode)?;
        if count > 0 {
            total_replacements += count;
            Ok(Some(updated))
        } else {
            Ok(None)
        }
    })?;

    Ok(RewriteStats {
        parts_modified,
        replacements_made: total_replacements,
        backup_path,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::env::temp_dir;

    #[test]
    fn roundtrip_create_inspect_read_search_replace() {
        let path = temp_dir().join("office_fast_mcp_xlsx_test.xlsx");
        let _ = fs::remove_file(&path);

        let sheets = vec![SheetInput {
            name: "DuToan".into(),
            headers: vec!["STT".into(), "TenCongTac".into(), "KhoiLuong".into()],
            rows: vec![
                vec![json!(1), json!("Dao dat mong cong trinh benh vien"), json!(125.5)],
                vec![json!(2), json!("Be tong lot mong da 4x6 mac 100"), json!(42)],
            ],
        }];

        create_xlsx(&path, &sheets, true, true).unwrap();
        let report = inspect_xlsx(&path).unwrap();
        assert_eq!(report.sheet_count, 1);
        assert_eq!(report.sheets[0].rows, 3);

        let read = read_range(&path, Some("DuToan"), 0, 10, 0, 10, false).unwrap();
        assert_eq!(read.returned_rows, 3);
        assert_eq!(read.rows[1][2], json!(125.5));

        let hits = search_xlsx(&path, "Be tong", None, false, 10).unwrap();
        assert_eq!(hits.len(), 1);
        assert_eq!(hits[0].cell, "B3");

        let stats = batch_replace_xlsx(
            &path,
            &[ReplacementRule {
                find: "mac 100".into(),
                replace: "mac 150".into(),
            }],
            false,
            false,
        )
        .unwrap();
        assert_eq!(stats.replacements_made, 1);

        let hits2 = search_xlsx(&path, "mac 150", None, false, 10).unwrap();
        assert_eq!(hits2.len(), 1);

        let _ = fs::remove_file(&path);
    }
}
