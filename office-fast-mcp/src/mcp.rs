//! MCP stdio JSON-RPC 2.0 server and tool dispatch for office-fast-mcp.

use crate::docx;
use crate::ooxml::ReplacementRule;
use crate::pptx;
use crate::xlsx::{self, SheetInput};
use anyhow::{Result, anyhow};
use serde_json::{Value, json};
use std::io::{self, BufRead, Write};
use std::path::Path;

/// Run the JSON-RPC 2.0 MCP server loop over stdin/stdout.
pub fn serve_stdio() -> Result<()> {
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

        // JSON-RPC notifications have no `id` and must not receive a response.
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
                            "name": "office-fast-mcp",
                            "version": env!("CARGO_PKG_VERSION")
                        },
                        "instructions": "Ultra-fast native Rust OOXML server for reading, searching, creating, and batch-formatting .xlsx, .docx, and .pptx files directly on disk without launching Office COM."
                    }
                })
            }
            "ping" => json!({ "jsonrpc": "2.0", "id": id, "result": {} }),
            "tools/list" => json!({
                "jsonrpc": "2.0",
                "id": id,
                "result": { "tools": tool_schemas() }
            }),
            "tools/call" => {
                let tool_name = params.get("name").and_then(Value::as_str).unwrap_or("");
                let args = params.get("arguments").cloned().unwrap_or_else(|| json!({}));
                match dispatch_tool(tool_name, &args) {
                    Ok(val) => {
                        let text = serde_json::to_string_pretty(&val)?;
                        json!({
                            "jsonrpc": "2.0",
                            "id": id,
                            "result": {
                                "content": [{ "type": "text", "text": text }],
                                "isError": false
                            }
                        })
                    }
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

fn req_str<'a>(args: &'a Value, key: &str) -> Result<&'a str> {
    args.get(key)
        .and_then(Value::as_str)
        .filter(|s| !s.is_empty())
        .ok_or_else(|| anyhow!("Missing required string argument '{key}'"))
}

fn opt_str<'a>(args: &'a Value, key: &str) -> Option<&'a str> {
    args.get(key).and_then(Value::as_str).filter(|s| !s.is_empty())
}

fn opt_usize(args: &Value, key: &str, default: usize) -> usize {
    args.get(key)
        .and_then(Value::as_u64)
        .map(|n| n as usize)
        .unwrap_or(default)
}

fn opt_bool(args: &Value, key: &str, default: bool) -> bool {
    args.get(key).and_then(Value::as_bool).unwrap_or(default)
}

fn opt_f64(args: &Value, key: &str, default: f64) -> f64 {
    args.get(key).and_then(Value::as_f64).unwrap_or(default)
}

fn parse_rules(args: &Value) -> Result<Vec<ReplacementRule>> {
    let val = args
        .get("replacements")
        .ok_or_else(|| anyhow!("Missing 'replacements' array"))?;
    Ok(serde_json::from_value(val.clone())?)
}

/// Dispatch a tool call by name and return JSON payload.
pub fn dispatch_tool(name: &str, args: &Value) -> Result<Value> {
    match name {
        "xlsx_inspect" => {
            let p = Path::new(req_str(args, "path")?);
            Ok(serde_json::to_value(xlsx::inspect_xlsx(p)?)?)
        }
        "xlsx_read_range" => {
            let p = Path::new(req_str(args, "path")?);
            let res = xlsx::read_range(
                p,
                opt_str(args, "sheet"),
                opt_usize(args, "start_row", 0),
                opt_usize(args, "max_rows", 200),
                opt_usize(args, "start_col", 0),
                opt_usize(args, "max_cols", 50),
                opt_bool(args, "include_formulas", false),
            )?;
            Ok(serde_json::to_value(res)?)
        }
        "xlsx_search" => {
            let p = Path::new(req_str(args, "path")?);
            let query = req_str(args, "query")?;
            let hits = xlsx::search_xlsx(
                p,
                query,
                opt_str(args, "sheet"),
                opt_bool(args, "regex", false),
                opt_usize(args, "max_matches", 100),
            )?;
            Ok(json!({ "match_count": hits.len(), "matches": hits }))
        }
        "xlsx_create_table" => {
            let p = Path::new(req_str(args, "output_path")?);
            let sheets_val = args
                .get("sheets")
                .ok_or_else(|| anyhow!("Missing 'sheets' array"))?;
            let sheets: Vec<SheetInput> = serde_json::from_value(sheets_val.clone())?;
            xlsx::create_xlsx(
                p,
                &sheets,
                opt_bool(args, "standard_format", true),
                opt_bool(args, "strip_empty_rows", true),
            )
        }
        "xlsx_batch_replace" => {
            let p = Path::new(req_str(args, "path")?);
            let rules = parse_rules(args)?;
            let stats = xlsx::batch_replace_xlsx(
                p,
                &rules,
                opt_bool(args, "regex", false),
                opt_bool(args, "backup", true),
            )?;
            Ok(serde_json::to_value(stats)?)
        }
        "docx_inspect" => {
            let p = Path::new(req_str(args, "path")?);
            Ok(serde_json::to_value(docx::inspect_docx(p)?)?)
        }
        "docx_read" => {
            let p = Path::new(req_str(args, "path")?);
            let table_idx = args.get("table_index").and_then(Value::as_u64).map(|n| n as usize);
            let res = docx::read_docx(
                p,
                opt_bool(args, "include_paragraphs", true),
                opt_bool(args, "include_tables", true),
                opt_usize(args, "start_paragraph", 0),
                opt_usize(args, "max_paragraphs", 200),
                table_idx,
            )?;
            Ok(serde_json::to_value(res)?)
        }
        "docx_batch_replace" => {
            let p = Path::new(req_str(args, "path")?);
            let rules = parse_rules(args)?;
            let stats = docx::batch_replace_docx(
                p,
                &rules,
                opt_bool(args, "regex", false),
                opt_bool(args, "include_headers_footers", true),
                opt_bool(args, "backup", true),
            )?;
            Ok(serde_json::to_value(stats)?)
        }
        "docx_standardize_format" => {
            let p = Path::new(req_str(args, "path")?);
            let res = docx::standardize_format_docx(
                p,
                opt_f64(args, "table_width_cm", 16.0),
                opt_str(args, "font_name").unwrap_or("Times New Roman"),
                opt_f64(args, "font_size_pt", 13.0),
                opt_bool(args, "remove_empty_paragraphs", true),
                opt_bool(args, "chapter_page_breaks", true),
                opt_bool(args, "backup", true),
            )?;
            Ok(serde_json::to_value(res)?)
        }
        "pptx_inspect" => {
            let p = Path::new(req_str(args, "path")?);
            Ok(serde_json::to_value(pptx::inspect_pptx(p)?)?)
        }
        "pptx_read_slides" => {
            let p = Path::new(req_str(args, "path")?);
            let slides = pptx::read_slides_pptx(
                p,
                opt_usize(args, "start_slide", 1),
                opt_usize(args, "end_slide", 50),
            )?;
            Ok(json!({ "slides": slides }))
        }
        "pptx_batch_replace" => {
            let p = Path::new(req_str(args, "path")?);
            let rules = parse_rules(args)?;
            let stats = pptx::batch_replace_pptx(
                p,
                &rules,
                opt_bool(args, "regex", false),
                opt_bool(args, "include_notes", true),
                opt_bool(args, "backup", true),
            )?;
            Ok(serde_json::to_value(stats)?)
        }
        _ => Err(anyhow!("Unknown tool: {name}")),
    }
}

fn tool_schemas() -> Value {
    let replace_schema = json!({
        "type": "array",
        "items": {
            "type": "object",
            "properties": {
                "find": { "type": "string" },
                "replace": { "type": "string" }
            },
            "required": ["find", "replace"]
        }
    });

    json!([
        {
            "name": "xlsx_inspect",
            "description": "Fast native Rust inspection of Excel (.xlsx/.xlsm/.xls/.xlsb/.ods) sheets, dimensions, and non-empty cells without launching Excel.",
            "inputSchema": {
                "type": "object",
                "properties": { "path": { "type": "string" } },
                "required": ["path"]
            }
        },
        {
            "name": "xlsx_read_range",
            "description": "Fast paginated read of Excel sheet cells and optional formulas directly from disk (50-500x faster than COM).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": { "type": "string" },
                    "sheet": { "type": "string" },
                    "start_row": { "type": "integer", "default": 0 },
                    "max_rows": { "type": "integer", "default": 200 },
                    "start_col": { "type": "integer", "default": 0 },
                    "max_cols": { "type": "integer", "default": 50 },
                    "include_formulas": { "type": "boolean", "default": false }
                },
                "required": ["path"]
            }
        },
        {
            "name": "xlsx_search",
            "description": "Search text/numbers across all Excel sheets in milliseconds.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": { "type": "string" },
                    "query": { "type": "string" },
                    "sheet": { "type": "string" },
                    "regex": { "type": "boolean", "default": false },
                    "max_matches": { "type": "integer", "default": 100 }
                },
                "required": ["path", "query"]
            }
        },
        {
            "name": "xlsx_create_table",
            "description": "Create formatted .xlsx workbooks in milliseconds with optional standard formatting (Times New Roman 13pt, centered, smart 2-line wrap, auto-fit widths).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "output_path": { "type": "string" },
                    "standard_format": { "type": "boolean", "default": true },
                    "strip_empty_rows": { "type": "boolean", "default": true },
                    "sheets": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": { "type": "string" },
                                "headers": { "type": "array", "items": { "type": "string" } },
                                "rows": { "type": "array", "items": { "type": "array" } }
                            },
                            "required": ["name", "rows"]
                        }
                    }
                },
                "required": ["output_path", "sheets"]
            }
        },
        {
            "name": "xlsx_batch_replace",
            "description": "Batch search-and-replace across Excel shared strings and inline cells while preserving formulas, charts, and styles.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": { "type": "string" },
                    "replacements": replace_schema,
                    "regex": { "type": "boolean", "default": false },
                    "backup": { "type": "boolean", "default": true }
                },
                "required": ["path", "replacements"]
            }
        },
        {
            "name": "docx_inspect",
            "description": "Inspect Word (.docx) structure, headings, table count, drawings, equations, page size/margins, and fonts directly from ZIP.",
            "inputSchema": {
                "type": "object",
                "properties": { "path": { "type": "string" } },
                "required": ["path"]
            }
        },
        {
            "name": "docx_read",
            "description": "Extract paragraphs and/or 2D table matrices from a .docx file in milliseconds.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": { "type": "string" },
                    "include_paragraphs": { "type": "boolean", "default": true },
                    "include_tables": { "type": "boolean", "default": true },
                    "start_paragraph": { "type": "integer", "default": 0 },
                    "max_paragraphs": { "type": "integer", "default": 200 },
                    "table_index": { "type": "integer" }
                },
                "required": ["path"]
            }
        },
        {
            "name": "docx_batch_replace",
            "description": "Batch search-and-replace text across .docx body, headers, footers, footnotes, and comments in one pass.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": { "type": "string" },
                    "replacements": replace_schema,
                    "regex": { "type": "boolean", "default": false },
                    "include_headers_footers": { "type": "boolean", "default": true },
                    "backup": { "type": "boolean", "default": true }
                },
                "required": ["path", "replacements"]
            }
        },
        {
            "name": "docx_standardize_format",
            "description": "Batch standardize .docx formatting in one Rust pass: 16cm fit-to-window tables, centered table cells, Times New Roman 13pt, left-aligned prose, centered figures/captions/equations, empty paragraph removal, and chapter page breaks.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": { "type": "string" },
                    "table_width_cm": { "type": "number", "default": 16.0 },
                    "font_name": { "type": "string", "default": "Times New Roman" },
                    "font_size_pt": { "type": "number", "default": 13.0 },
                    "remove_empty_paragraphs": { "type": "boolean", "default": true },
                    "chapter_page_breaks": { "type": "boolean", "default": true },
                    "backup": { "type": "boolean", "default": true }
                },
                "required": ["path"]
            }
        },
        {
            "name": "pptx_inspect",
            "description": "Inspect PowerPoint (.pptx) slide count, titles, shape counts, and notes preview without launching PowerPoint.",
            "inputSchema": {
                "type": "object",
                "properties": { "path": { "type": "string" } },
                "required": ["path"]
            }
        },
        {
            "name": "pptx_read_slides",
            "description": "Extract slide text and speaker notes for a 1-based slide range in milliseconds.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": { "type": "string" },
                    "start_slide": { "type": "integer", "default": 1 },
                    "end_slide": { "type": "integer", "default": 50 }
                },
                "required": ["path"]
            }
        },
        {
            "name": "pptx_batch_replace",
            "description": "Batch search-and-replace across all .pptx slides and notes in one pass.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": { "type": "string" },
                    "replacements": replace_schema,
                    "regex": { "type": "boolean", "default": false },
                    "include_notes": { "type": "boolean", "default": true },
                    "backup": { "type": "boolean", "default": true }
                },
                "required": ["path", "replacements"]
            }
        }
    ])
}
