//! Shared OOXML ZIP and XML helpers used across Word, Excel, and PowerPoint modules.

use anyhow::{Context, Result};
use quick_xml::Reader;
use quick_xml::Writer;
use quick_xml::escape::resolve_predefined_entity;
use quick_xml::events::{BytesRef, BytesStart, BytesText, Event};
use regex::Regex;
use serde::Deserialize;
use std::collections::HashMap;
use std::fs::{self, File};
use std::io::{Cursor, Read, Write};
use std::path::{Path, PathBuf};
use zip::write::SimpleFileOptions;
use zip::{CompressionMethod, ZipArchive, ZipWriter};

/// Text replacement pair applied to XML text nodes.
#[derive(Debug, Clone, Deserialize)]
pub struct ReplacementRule {
    pub find: String,
    pub replace: String,
}

/// Statistics returned after rewriting an OOXML ZIP archive.
#[derive(Debug, Clone, serde::Serialize)]
pub struct RewriteStats {
    pub parts_modified: usize,
    pub replacements_made: usize,
    pub backup_path: Option<String>,
}

/// Return the local name (after `:`) of an XML QName.
pub fn local_name(raw: &str) -> &str {
    match raw.rfind(':') {
        Some(pos) => &raw[pos + 1..],
        None => raw,
    }
}

/// Resolve an XML `GeneralRef` event (e.g. `amp`, `#10`, `#x0A`) into text.
pub fn resolve_general_ref(eref: &BytesRef<'_>) -> String {
    if let Ok(Some(ch)) = eref.resolve_char_ref() {
        return ch.to_string();
    }
    if let Some(s) = resolve_predefined_entity(eref.as_ref()) {
        return s.to_string();
    }
    format!("&{};", eref.as_ref())
}

/// Open a `.docx` / `.xlsx` / `.pptx` ZIP archive for reading.
pub fn open_zip(path: &Path) -> Result<ZipArchive<File>> {
    let file =
        File::open(path).with_context(|| format!("Cannot open OOXML file: {}", path.display()))?;
    ZipArchive::new(file)
        .with_context(|| format!("Invalid ZIP/OOXML container: {}", path.display()))
}

/// Read a single named entry inside a `ZipArchive` as `Vec<u8>`.
pub fn read_zip_entry(archive: &mut ZipArchive<File>, name: &str) -> Result<Option<Vec<u8>>> {
    let mut entry = match archive.by_name(name) {
        Ok(f) => f,
        Err(zip::result::ZipError::FileNotFound) => return Ok(None),
        Err(e) => return Err(e).with_context(|| format!("Reading ZIP entry {name}")),
    };
    let mut buf = Vec::with_capacity(entry.size() as usize);
    entry.read_to_end(&mut buf)?;
    Ok(Some(buf))
}

/// Create a `.bak` backup copy next to `path` and return its path.
pub fn create_backup(path: &Path) -> Result<PathBuf> {
    let file_name = path
        .file_name()
        .map(|s| s.to_string_lossy().into_owned())
        .unwrap_or_else(|| "file".to_string());
    let bak_path = path.with_file_name(format!("{file_name}.bak"));
    fs::copy(path, &bak_path)
        .with_context(|| format!("Creating backup {}", bak_path.display()))?;
    Ok(bak_path)
}

/// Atomically rewrite an OOXML ZIP archive by transforming selected XML parts while
/// raw-copying all untouched entries (media, styles, relationships) without recompression.
pub fn rewrite_zip_entries<F>(
    path: &Path,
    backup: bool,
    mut transform: F,
) -> Result<(usize, Option<String>)>
where
    F: FnMut(&str, Vec<u8>) -> Result<Option<Vec<u8>>>,
{
    let backup_path = if backup {
        Some(create_backup(path)?.display().to_string())
    } else {
        None
    };

    let tmp_path = path.with_extension("tmp_office_fast");
    let modified_count = {
        let mut src = open_zip(path)?;
        let out_file = File::create(&tmp_path)
            .with_context(|| format!("Creating temp archive {}", tmp_path.display()))?;
        let mut writer = ZipWriter::new(out_file);
        let mut modified = 0usize;

        for idx in 0..src.len() {
            let mut entry = src.by_index(idx)?;
            let name = entry.name()?.into_owned();
            let method = entry.compression();

            if entry.is_dir() {
                writer.add_directory(name, SimpleFileOptions::default())?;
                continue;
            }

            let mut original = Vec::with_capacity(entry.size() as usize);
            entry.read_to_end(&mut original)?;
            drop(entry);

            if let Some(updated) = transform(&name, original)? {
                let opts = SimpleFileOptions::default().compression_method(
                    if matches!(method, CompressionMethod::Stored) {
                        CompressionMethod::Stored
                    } else {
                        CompressionMethod::Deflated
                    },
                );
                writer.start_file(&name, opts)?;
                writer.write_all(&updated)?;
                modified += 1;
            } else {
                let entry_raw = src.by_index(idx)?;
                writer.raw_copy_file(entry_raw)?;
            }
        }
        writer.finish()?;
        modified
    };

    if modified_count == 0 {
        let _ = fs::remove_file(&tmp_path);
    } else {
        fs::rename(&tmp_path, path)
            .with_context(|| format!("Replacing {}", path.display()))?;
    }

    Ok((modified_count, backup_path))
}

fn flush_text_buffer(
    buf: &mut String,
    writer: &mut Writer<Cursor<Vec<u8>>>,
    rules: &[ReplacementRule],
    compiled: &[(Regex, &str)],
    regex_mode: bool,
    count: &mut usize,
) -> Result<()> {
    if buf.is_empty() {
        return Ok(());
    }
    let mut current = std::mem::take(buf);
    if regex_mode {
        for (re, rep) in compiled {
            let matches = re.find_iter(&current).count();
            if matches > 0 {
                *count += matches;
                current = re.replace_all(&current, *rep).into_owned();
            }
        }
    } else {
        for rule in rules {
            if !rule.find.is_empty() {
                let matches = current.matches(&rule.find).count();
                if matches > 0 {
                    *count += matches;
                    current = current.replace(&rule.find, &rule.replace);
                }
            }
        }
    }
    writer.write_event(Event::Text(BytesText::new(&current)))?;
    Ok(())
}

/// Apply text replacements strictly within XML text nodes (including resolved entity refs),
/// returning `(updated_xml_bytes, replacement_count)`.
pub fn replace_in_xml_text_nodes(
    xml: &[u8],
    rules: &[ReplacementRule],
    regex_mode: bool,
) -> Result<(Vec<u8>, usize)> {
    let compiled: Vec<(Regex, &str)> = if regex_mode {
        rules
            .iter()
            .map(|r| Ok((Regex::new(&r.find)?, r.replace.as_str())))
            .collect::<Result<Vec<_>>>()?
    } else {
        Vec::new()
    };

    let mut reader = Reader::from_reader(xml);
    reader.config_mut().trim_text(false);
    let mut writer = Writer::new(Cursor::new(Vec::with_capacity(xml.len())));
    let mut count = 0usize;
    let mut text_buf = String::new();

    loop {
        match reader.read_event()? {
            Event::Eof => {
                flush_text_buffer(&mut text_buf, &mut writer, rules, &compiled, regex_mode, &mut count)?;
                break;
            }
            Event::Text(e) => {
                text_buf.push_str(&e.xml10_content());
            }
            Event::GeneralRef(e) => {
                text_buf.push_str(&resolve_general_ref(&e));
            }
            ev => {
                flush_text_buffer(&mut text_buf, &mut writer, rules, &compiled, regex_mode, &mut count)?;
                writer.write_event(ev)?;
            }
        }
    }

    Ok((writer.into_inner().into_inner(), count))
}

/// Convert a 0-based column index to an Excel column label (`0 -> "A"`, `26 -> "AA"`).
pub fn col_to_a1(mut col: usize) -> String {
    let mut chars = Vec::new();
    loop {
        chars.push((b'A' + (col % 26) as u8) as char);
        if col < 26 {
            break;
        }
        col = col / 26 - 1;
    }
    chars.into_iter().rev().collect()
}

/// Collect sorted ZIP entry names matching a prefix and `.xml` suffix.
pub fn matching_xml_parts(archive: &ZipArchive<File>, prefix: &str) -> Vec<String> {
    let mut parts: Vec<String> = archive
        .file_names()
        .flatten()
        .filter(|name| name.starts_with(prefix) && name.ends_with(".xml"))
        .map(|s| s.into_owned())
        .collect();
    parts.sort_by_key(|name| extract_trailing_number(name));
    parts
}

fn extract_trailing_number(name: &str) -> (usize, String) {
    let stem = name.trim_end_matches(".xml");
    let digits: String = stem
        .chars()
        .rev()
        .take_while(|c| c.is_ascii_digit())
        .collect::<String>()
        .chars()
        .rev()
        .collect();
    let num = digits.parse::<usize>().unwrap_or(usize::MAX);
    (num, name.to_string())
}

/// Build a map from XML attribute `(local_name -> decoded value)`.
pub fn attrs_to_map(elem: &BytesStart<'_>) -> HashMap<String, String> {
    let mut map = HashMap::new();
    for attr in elem.attributes().flatten() {
        let key = local_name(attr.key.as_ref()).to_string();
        if let Ok(val) = quick_xml::escape::unescape(attr.value.as_ref()) {
            map.insert(key, val.into_owned());
        }
    }
    map
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn col_to_a1_maps_excel_columns() {
        assert_eq!(col_to_a1(0), "A");
        assert_eq!(col_to_a1(25), "Z");
        assert_eq!(col_to_a1(26), "AA");
        assert_eq!(col_to_a1(27), "AB");
    }

    #[test]
    fn replace_only_mutates_text_nodes_and_escapes_xml() {
        let xml = br#"<root attr="foo"><t>Hello foo &amp; bar</t></root>"#;
        let rules = vec![ReplacementRule {
            find: "foo & bar".into(),
            replace: "A&B".into(),
        }];
        let (out, count) = replace_in_xml_text_nodes(xml, &rules, false).unwrap();
        let text = String::from_utf8(out).unwrap();
        assert_eq!(count, 1);
        assert!(text.contains(r#"attr="foo""#));
        assert!(text.contains("Hello A&amp;B"));
    }
}
