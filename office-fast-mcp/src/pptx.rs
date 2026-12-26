//! High-speed native Rust PowerPoint (.pptx) inspector, slide extractor, and batch replacer.

use crate::ooxml::{self, ReplacementRule, RewriteStats};
use anyhow::{Result, anyhow};
use quick_xml::Reader;
use quick_xml::events::Event;
use serde::Serialize;
use std::fs;
use std::path::Path;
use std::time::Instant;

#[derive(Debug, Serialize)]
pub struct SlideSummary {
    pub slide: usize,
    pub shape_count: usize,
    pub title: String,
    pub notes_preview: String,
    pub char_count: usize,
}

#[derive(Debug, Serialize)]
pub struct PptxInspectReport {
    pub path: String,
    pub file_bytes: u64,
    pub parse_ms: f64,
    pub slide_count: usize,
    pub slides: Vec<SlideSummary>,
}

#[derive(Debug, Serialize)]
pub struct SlideContent {
    pub slide: usize,
    pub paragraphs: Vec<String>,
    pub notes: Vec<String>,
}

/// Extract paragraphs (`<a:p>`) from a DrawingML slide or notes XML slice.
fn extract_drawingml_paragraphs(xml: &[u8]) -> Result<(Vec<String>, usize)> {
    let mut reader = Reader::from_reader(xml);
    reader.config_mut().trim_text(false);
    let mut paragraphs = Vec::new();
    let mut current_p = String::new();
    let mut in_p = false;
    let mut in_t = false;
    let mut shape_count = 0usize;

    loop {
        match reader.read_event()? {
            Event::Eof => break,
            Event::Start(ref e) => {
                let qname = e.name();
                let local = ooxml::local_name(qname.as_ref());
                if local == "sp" || local == "graphicFrame" || local == "pic" {
                    shape_count += 1;
                } else if local == "p" {
                    in_p = true;
                    current_p.clear();
                } else if local == "t" && in_p {
                    in_t = true;
                }
            }
            Event::End(ref e) => {
                let qname = e.name();
                let local = ooxml::local_name(qname.as_ref());
                if local == "t" {
                    in_t = false;
                } else if local == "p" && in_p {
                    in_p = false;
                    let trimmed = current_p.trim().to_string();
                    if !trimmed.is_empty() {
                        paragraphs.push(trimmed);
                    }
                }
            }
            Event::Text(e) if in_t => {
                current_p.push_str(&e.xml10_content());
            }
            Event::GeneralRef(e) if in_t => {
                current_p.push_str(&ooxml::resolve_general_ref(&e));
            }
            _ => {}
        }
    }

    Ok((paragraphs, shape_count))
}

/// Inspect a `.pptx` deck without launching PowerPoint.
pub fn inspect_pptx(path: &Path) -> Result<PptxInspectReport> {
    let t0 = Instant::now();
    let file_bytes = fs::metadata(path)?.len();
    let mut archive = ooxml::open_zip(path)?;
    let slide_parts = ooxml::matching_xml_parts(&archive, "ppt/slides/slide");
    let mut slides = Vec::with_capacity(slide_parts.len());

    for (idx, slide_path) in slide_parts.iter().enumerate() {
        let slide_num = idx + 1;
        let data = ooxml::read_zip_entry(&mut archive, slide_path)?
            .ok_or_else(|| anyhow!("Missing {slide_path}"))?;
        let (paragraphs, shape_count) = extract_drawingml_paragraphs(&data)?;

        let notes_path = format!("ppt/notesSlides/notesSlide{slide_num}.xml");
        let notes = match ooxml::read_zip_entry(&mut archive, &notes_path)? {
            Some(ndata) => extract_drawingml_paragraphs(&ndata)?.0,
            None => Vec::new(),
        };

        let title = paragraphs.first().cloned().unwrap_or_default();
        let char_count = paragraphs.iter().map(|s| s.chars().count()).sum();
        let notes_preview = notes.join(" ").chars().take(160).collect();

        slides.push(SlideSummary {
            slide: slide_num,
            shape_count,
            title,
            notes_preview,
            char_count,
        });
    }

    Ok(PptxInspectReport {
        path: path.display().to_string(),
        file_bytes,
        parse_ms: t0.elapsed().as_secs_f64() * 1000.0,
        slide_count: slides.len(),
        slides,
    })
}

/// Extract text paragraphs and speaker notes for a 1-based slide range.
pub fn read_slides_pptx(
    path: &Path,
    start_slide: usize,
    end_slide: usize,
) -> Result<Vec<SlideContent>> {
    let mut archive = ooxml::open_zip(path)?;
    let slide_parts = ooxml::matching_xml_parts(&archive, "ppt/slides/slide");
    let start_idx = start_slide.saturating_sub(1);
    let end_idx = end_slide.min(slide_parts.len());

    let mut out = Vec::new();
    for idx in start_idx..end_idx {
        let slide_num = idx + 1;
        let data = ooxml::read_zip_entry(&mut archive, &slide_parts[idx])?
            .ok_or_else(|| anyhow!("Missing slide"))?;
        let (paragraphs, _) = extract_drawingml_paragraphs(&data)?;
        let notes_path = format!("ppt/notesSlides/notesSlide{slide_num}.xml");
        let notes = match ooxml::read_zip_entry(&mut archive, &notes_path)? {
            Some(ndata) => extract_drawingml_paragraphs(&ndata)?.0,
            None => Vec::new(),
        };
        out.push(SlideContent {
            slide: slide_num,
            paragraphs,
            notes,
        });
    }

    Ok(out)
}

/// Replace text across all `.pptx` slides and optionally speaker notes in one pass.
pub fn batch_replace_pptx(
    path: &Path,
    rules: &[ReplacementRule],
    regex_mode: bool,
    include_notes: bool,
    backup: bool,
) -> Result<RewriteStats> {
    let mut total_replacements = 0usize;
    let (parts_modified, backup_path) = ooxml::rewrite_zip_entries(path, backup, |name, data| {
        let is_slide = name.starts_with("ppt/slides/slide") && name.ends_with(".xml");
        let is_notes =
            include_notes && name.starts_with("ppt/notesSlides/notesSlide") && name.ends_with(".xml");
        if !is_slide && !is_notes {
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
    use std::io::Write;
    use zip::ZipWriter;
    use zip::write::SimpleFileOptions;

    #[test]
    fn inspect_read_and_replace_pptx() {
        let path = temp_dir().join("office_fast_mcp_pptx_test.pptx");
        {
            let f = fs::File::create(&path).unwrap();
            let mut zw = ZipWriter::new(f);
            zw.start_file("ppt/slides/slide1.xml", SimpleFileOptions::default())
                .unwrap();
            zw.write_all(br#"<p:sld><p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>Hello Slide One</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>"#).unwrap();
            zw.finish().unwrap();
        }

        let info = inspect_pptx(&path).unwrap();
        assert_eq!(info.slide_count, 1);
        assert_eq!(info.slides[0].title, "Hello Slide One");

        let stats = batch_replace_pptx(
            &path,
            &[ReplacementRule {
                find: "Slide One".into(),
                replace: "Updated Deck".into(),
            }],
            false,
            false,
            false,
        )
        .unwrap();
        assert_eq!(stats.replacements_made, 1);

        let slides = read_slides_pptx(&path, 1, 5).unwrap();
        assert_eq!(slides[0].paragraphs[0], "Hello Updated Deck");

        let _ = fs::remove_file(&path);
    }
}
