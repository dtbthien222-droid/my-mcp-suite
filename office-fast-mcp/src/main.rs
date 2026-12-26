//! CLI and MCP stdio entrypoint for `office-fast-mcp`.

mod docx;
mod mcp;
mod ooxml;
mod pptx;
mod xlsx;

use anyhow::{Result, bail};
use clap::{Parser, Subcommand};
use serde_json::json;
use std::path::PathBuf;

#[derive(Parser)]
#[command(name = "office-fast-mcp", version, about = "Fast native Rust OOXML MCP server and CLI")]
struct Cli {
    #[command(subcommand)]
    command: Option<Commands>,
}

#[derive(Subcommand)]
enum Commands {
    /// Start MCP stdio JSON-RPC 2.0 server (default when no subcommand is given)
    Serve,
    /// Inspect an .xlsx/.docx/.pptx file and print JSON stats
    Inspect { path: PathBuf },
    /// Call any MCP tool directly from CLI using JSON arguments
    Call {
        tool: String,
        #[arg(default_value = "{}")]
        args_json: String,
    },
}

fn main() -> Result<()> {
    let cli = Cli::parse();
    match cli.command.unwrap_or(Commands::Serve) {
        Commands::Serve => mcp::serve_stdio(),
        Commands::Inspect { path } => {
            let ext = path
                .extension()
                .and_then(|s| s.to_str())
                .unwrap_or("")
                .to_lowercase();
            let val = match ext.as_str() {
                "xlsx" | "xlsm" | "xls" | "xlsb" | "ods" => serde_json::to_value(xlsx::inspect_xlsx(&path)?)?,
                "docx" => serde_json::to_value(docx::inspect_docx(&path)?)?,
                "pptx" => serde_json::to_value(pptx::inspect_pptx(&path)?)?,
                _ => bail!("Unsupported extension '.{ext}'"),
            };
            println!("{}", serde_json::to_string_pretty(&val)?);
            Ok(())
        }
        Commands::Call { tool, args_json } => {
            let args: serde_json::Value = serde_json::from_str(&args_json)?;
            let out = mcp::dispatch_tool(&tool, &args)?;
            println!("{}", serde_json::to_string_pretty(&json!(out))?);
            Ok(())
        }
    }
}
