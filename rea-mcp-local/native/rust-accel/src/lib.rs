mod js_accel;
mod native_aot_pe;

use napi::bindgen_prelude::*;
use napi_derive::napi;
use sha2::{Digest, Sha256};

#[napi]
pub fn sha256_hex_fast(data: Buffer) -> String {
    let mut hasher = Sha256::new();
    hasher.update(data.as_ref());
    hex_lower(&hasher.finalize())
}

#[napi]
pub fn detect_vendors_fast(source: String) -> Vec<String> {
    js_accel::detect_vendors_fast(&source)
}

#[napi]
pub fn scan_source_map_directives_fast(source: String) -> Vec<js_accel::SourceMapDirective> {
    js_accel::scan_source_map_directives_fast(&source)
}

#[napi]
pub fn parse_js_oxc_estree_json(source: String, source_path: Option<String>) -> napi::Result<Option<String>> {
    Ok(js_accel::parse_js_oxc_estree_json(&source, source_path.as_deref()))
}

#[napi]
pub fn analyze_native_aot_pe_fast(
    bytes: Buffer,
    expected_sha256: String,
    maximum_summary_bytes: u32,
    loaded_image_base: Option<String>,
    source_bytes_limit: u32,
    work_units_limit: u32,
    working_memory_limit: u32,
) -> napi::Result<String> {
    native_aot_pe::analyze_native_aot_pe_fast(
        bytes.as_ref(),
        &expected_sha256,
        maximum_summary_bytes as usize,
        loaded_image_base.as_deref(),
        source_bytes_limit as usize,
        work_units_limit as usize,
        working_memory_limit as usize,
    )
    .map_err(|e| napi::Error::from_reason(e))
}

pub(crate) fn hex_lower(bytes: &[u8]) -> String {
    const HEX: &[u8; 16] = b"0123456789abcdef";
    let mut out = String::with_capacity(bytes.len() * 2);
    for &b in bytes {
        out.push(HEX[(b >> 4) as usize] as char);
        out.push(HEX[(b & 0x0f) as usize] as char);
    }
    out
}
