//! High-speed native Rust Word (.docx) inspector, reader, batch replacer, and formatter.

use crate::ooxml::{self, ReplacementRule, RewriteStats};
use anyhow::{Context, Result, anyhow};
use quick_xml::events::{BytesEnd, BytesStart, BytesText, Event};
use quick_xml::{Reader, Writer};
use regex::Regex;
use serde::Serialize;
use std::collections::BTreeSet;
use std::fs;
use std::io::Cursor;
use std::path::Path;
use std::time::Instant;

const DXA_PER_CM: f64 = 566.929133858;

#[derive(Debug, Serialize)]
pub struct HeadingItem {
    pub paragraph_index: usize,
    pub style: String,
    pub text: String,
}

#[derive(Debug, Serialize)]
pub struct PageLayout {
    pub width_cm: Option<f64>,
    pub height_cm: Option<f64>,
    pub margin_left_cm: Option<f64>,
    pub margin_right_cm: Option<f64>,
    pub printable_width_cm: Option<f64>,
}

#[derive(Debug, Serialize)]
pub struct DocxInspectReport {
    pub path: String,
    pub file_bytes: u64,
    pub parse_ms: f64,
    pub paragraph_count: usize,
    pub empty_paragraph_count: usize,
    pub table_count: usize,
    pub drawing_count: usize,
    pub equation_count: usize,
    pub fonts: Vec<String>,
    pub page_layout: PageLayout,
    pub headings: Vec<HeadingItem>,
}

#[derive(Debug, Serialize)]
pub struct ParagraphItem {
    pub index: usize,
    pub style: String,
    pub text: String,
    pub has_drawing: bool,
    pub has_equation: bool,
}

#[derive(Debug, Serialize)]
pub struct TableItem {
    pub table_index: usize,
    pub rows: Vec<Vec<String>>,
}

#[derive(Debug, Serialize)]
pub struct DocxReadReport {
    pub total_paragraphs: usize,
    pub total_tables: usize,
    pub parse_ms: f64,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub paragraphs: Vec<ParagraphItem>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub tables: Vec<TableItem>,
}

#[derive(Debug, Serialize)]
pub struct FormatReport {
    pub elapsed_ms: f64,
    pub tables_formatted: usize,
    pub cells_formatted: usize,
    pub paragraphs_aligned: usize,
    pub empty_paragraphs_removed: usize,
    pub chapter_breaks_added: usize,
    pub backup_path: Option<String>,
}

#[derive(Debug, Clone)]
enum XmlNode {
    Element {
        name: String,
        attrs: Vec<(String, String)>,
        children: Vec<XmlNode>,
    },
    Text(String),
    CData(String),
    Comment(String),
    PI(String),
    Decl(String),
}

impl XmlNode {
    fn parse(xml: &[u8]) -> Result<Vec<XmlNode>> {
        let mut reader = Reader::from_reader(xml);
        reader.config_mut().trim_text(false);
        let mut stack: Vec<(String, Vec<(String, String)>, Vec<XmlNode>)> = Vec::new();
        let mut roots: Vec<XmlNode> = Vec::new();

        loop {
            match reader.read_event()? {
                Event::Eof => break,
                Event::Decl(e) => {
                    roots.push(XmlNode::Decl(e.as_ref().to_string()));
                }
                Event::Start(e) => {
                    let name = e.name().as_ref().to_string();
                    let attrs = collect_attrs(&e);
                    stack.push((name, attrs, Vec::new()));
                }
                Event::Empty(e) => {
                    let node = XmlNode::Element {
                        name: e.name().as_ref().to_string(),
                        attrs: collect_attrs(&e),
                        children: Vec::new(),
                    };
                    push_node(&mut stack, &mut roots, node);
                }
                Event::End(_) => {
                    if let Some((name, attrs, children)) = stack.pop() {
                        push_node(
                            &mut stack,
                            &mut roots,
                            XmlNode::Element {
                                name,
                                attrs,
                                children,
                            },
                        );
                    }
                }
                Event::Text(e) => {
                    let text = e.xml10_content().into_owned();
                    push_node(&mut stack, &mut roots, XmlNode::Text(text));
                }
                Event::GeneralRef(e) => {
                    let resolved = ooxml::resolve_general_ref(&e);
                    push_node(&mut stack, &mut roots, XmlNode::Text(resolved));
                }
                Event::CData(e) => {
                    push_node(&mut stack, &mut roots, XmlNode::CData(e.as_ref().to_string()));
                }
                Event::Comment(e) => {
                    push_node(
                        &mut stack,
                        &mut roots,
                        XmlNode::Comment(e.as_ref().to_string()),
                    );
                }
                Event::PI(e) => {
                    push_node(&mut stack, &mut roots, XmlNode::PI(e.as_ref().to_string()));
                }
                Event::DocType(_) => {}
            }
        }

        while let Some((name, attrs, children)) = stack.pop() {
            push_node(
                &mut stack,
                &mut roots,
                XmlNode::Element {
                    name,
                    attrs,
                    children,
                },
            );
        }

        Ok(roots)
    }

    fn serialize(nodes: &[XmlNode]) -> Result<Vec<u8>> {
        let mut writer = Writer::new(Cursor::new(Vec::with_capacity(64 * 1024)));
        for node in nodes {
            write_node(&mut writer, node)?;
        }
        Ok(writer.into_inner().into_inner())
    }

    fn is_elem(&self, local: &str) -> bool {
        matches!(self, XmlNode::Element { name, .. } if ooxml::local_name(name) == local)
    }

    fn attr(&self, local: &str) -> Option<&str> {
        if let XmlNode::Element { attrs, .. } = self {
            attrs
                .iter()
                .find(|(k, _)| ooxml::local_name(k) == local)
                .map(|(_, v)| v.as_str())
        } else {
            None
        }
    }

    fn set_attr(&mut self, full_key: &str, val: &str) {
        if let XmlNode::Element { attrs, .. } = self {
            let target_local = ooxml::local_name(full_key);
            if let Some(slot) = attrs
                .iter_mut()
                .find(|(k, _)| ooxml::local_name(k) == target_local)
            {
                slot.1 = val.to_string();
            } else {
                attrs.push((full_key.to_string(), val.to_string()));
            }
        }
    }

    fn children_mut(&mut self) -> Option<&mut Vec<XmlNode>> {
        if let XmlNode::Element { children, .. } = self {
            Some(children)
        } else {
            None
        }
    }

    fn find_or_insert_child(&mut self, tag_name: &str, prepend: bool) -> &mut XmlNode {
        let local = ooxml::local_name(tag_name);
        let children = self.children_mut().expect("element");
        if let Some(idx) = children.iter().position(|n| n.is_elem(local)) {
            return &mut children[idx];
        }
        let elem = XmlNode::Element {
            name: tag_name.to_string(),
            attrs: Vec::new(),
            children: Vec::new(),
        };
        if prepend {
            children.insert(0, elem);
            &mut children[0]
        } else {
            children.push(elem);
            let last = children.len() - 1;
            &mut children[last]
        }
    }
}

fn collect_attrs(e: &BytesStart<'_>) -> Vec<(String, String)> {
    e.attributes()
        .flatten()
        .filter_map(|a| {
            let k = a.key.as_ref().to_string();
            let v = quick_xml::escape::unescape(a.value.as_ref()).ok()?.into_owned();
            Some((k, v))
        })
        .collect()
}

fn push_node(
    stack: &mut Vec<(String, Vec<(String, String)>, Vec<XmlNode>)>,
    roots: &mut Vec<XmlNode>,
    node: XmlNode,
) {
    if let Some((_, _, children)) = stack.last_mut() {
        children.push(node);
    } else {
        roots.push(node);
    }
}

fn write_node(writer: &mut Writer<Cursor<Vec<u8>>>, node: &XmlNode) -> Result<()> {
    match node {
        XmlNode::Decl(raw) => {
            writer.get_mut().get_mut().extend_from_slice(b"<?");
            writer.get_mut().get_mut().extend_from_slice(raw.as_bytes());
            writer.get_mut().get_mut().extend_from_slice(b"?>");
        }
        XmlNode::Text(s) => writer.write_event(Event::Text(BytesText::new(s)))?,
        XmlNode::CData(s) => {
            writer.get_mut().get_mut().extend_from_slice(b"<![CDATA[");
            writer.get_mut().get_mut().extend_from_slice(s.as_bytes());
            writer.get_mut().get_mut().extend_from_slice(b"]]>");
        }
        XmlNode::Comment(s) => {
            writer.get_mut().get_mut().extend_from_slice(b"<!--");
            writer.get_mut().get_mut().extend_from_slice(s.as_bytes());
            writer.get_mut().get_mut().extend_from_slice(b"-->");
        }
        XmlNode::PI(s) => {
            writer.get_mut().get_mut().extend_from_slice(b"<?");
            writer.get_mut().get_mut().extend_from_slice(s.as_bytes());
            writer.get_mut().get_mut().extend_from_slice(b"?>");
        }
        XmlNode::Element {
            name,
            attrs,
            children,
        } => {
            let mut start = BytesStart::new(name.as_str());
            for (k, v) in attrs {
                start.push_attribute((k.as_str(), v.as_str()));
            }
            if children.is_empty() {
                writer.write_event(Event::Empty(start))?;
            } else {
                writer.write_event(Event::Start(start))?;
                for child in children {
                    write_node(writer, child)?;
                }
                writer.write_event(Event::End(BytesEnd::new(name.as_str())))?;
            }
        }
    }
    Ok(())
}

fn collect_paragraph_text(node: &XmlNode, out: &mut String) {
    if let XmlNode::Element { name, children, .. } = node {
        let local = ooxml::local_name(name);
        if local == "t" || local == "delText" {
            for ch in children {
                if let XmlNode::Text(t) = ch {
                    out.push_str(t);
                }
            }
            return;
        }
        if local == "tab" {
            out.push('\t');
            return;
        }
        if local == "br" {
            out.push('\n');
            return;
        }
        for ch in children {
            collect_paragraph_text(ch, out);
        }
    }
}

fn contains_any_elem(node: &XmlNode, targets: &[&str]) -> bool {
    if let XmlNode::Element { name, children, .. } = node {
        if targets.contains(&ooxml::local_name(name)) {
            return true;
        }
        return children.iter().any(|c| contains_any_elem(c, targets));
    }
    false
}

fn paragraph_style(p: &XmlNode) -> String {
    if let XmlNode::Element { children, .. } = p
        && let Some(XmlNode::Element {
            children: ppr_kids, ..
        }) = children.iter().find(|c| c.is_elem("pPr"))
        && let Some(ps) = ppr_kids.iter().find(|c| c.is_elem("pStyle"))
    {
        return ps.attr("val").unwrap_or("").to_string();
    }
    String::new()
}

struct InspectAcc {
    paragraph_count: usize,
    empty_paragraph_count: usize,
    table_count: usize,
    drawing_count: usize,
    equation_count: usize,
    fonts: BTreeSet<String>,
    headings: Vec<HeadingItem>,
    layout: PageLayout,
    in_p: bool,
    p_depth: usize,
    in_t: bool,
    cur_style: String,
    cur_text: String,
    cur_has_media: bool,
}

impl InspectAcc {
    fn handle_tag(&mut self, e: &BytesStart<'_>, is_empty: bool) {
        let qname = e.name();
        let local = ooxml::local_name(qname.as_ref());
        match local {
            "tbl" if !is_empty => self.table_count += 1,
            "drawing" | "pict" => {
                self.drawing_count += 1;
                if self.in_p {
                    self.cur_has_media = true;
                }
            }
            "oMath" | "oMathPara" => {
                self.equation_count += 1;
                if self.in_p {
                    self.cur_has_media = true;
                }
            }
            "p" => {
                if is_empty {
                    if !self.in_p {
                        self.paragraph_count += 1;
                        self.empty_paragraph_count += 1;
                    }
                } else if !self.in_p {
                    self.in_p = true;
                    self.p_depth = 1;
                    self.cur_style.clear();
                    self.cur_text.clear();
                    self.cur_has_media = false;
                } else {
                    self.p_depth += 1;
                }
            }
            "pStyle" if self.in_p => {
                if let Some(v) = ooxml::attrs_to_map(e).get("val") {
                    self.cur_style = v.clone();
                }
            }
            "t" if self.in_p && !is_empty => self.in_t = true,
            "rFonts" => {
                let map = ooxml::attrs_to_map(e);
                for k in ["ascii", "hAnsi", "cs"] {
                    if let Some(f) = map.get(k)
                        && !f.is_empty()
                    {
                        self.fonts.insert(f.clone());
                    }
                }
            }
            "pgSz" => {
                let map = ooxml::attrs_to_map(e);
                if let Some(w) = map.get("w").and_then(|s| s.parse::<f64>().ok()) {
                    self.layout.width_cm = Some((w / DXA_PER_CM * 100.0).round() / 100.0);
                }
                if let Some(h) = map.get("h").and_then(|s| s.parse::<f64>().ok()) {
                    self.layout.height_cm = Some((h / DXA_PER_CM * 100.0).round() / 100.0);
                }
            }
            "pgMar" => {
                let map = ooxml::attrs_to_map(e);
                if let Some(l) = map.get("left").and_then(|s| s.parse::<f64>().ok()) {
                    self.layout.margin_left_cm = Some((l / DXA_PER_CM * 100.0).round() / 100.0);
                }
                if let Some(r) = map.get("right").and_then(|s| s.parse::<f64>().ok()) {
                    self.layout.margin_right_cm = Some((r / DXA_PER_CM * 100.0).round() / 100.0);
                }
            }
            _ => {}
        }
    }
}

/// Inspect a `.docx` file structure, headings, tables, fonts, and margins without unpacking to disk.
pub fn inspect_docx(path: &Path) -> Result<DocxInspectReport> {
    let t0 = Instant::now();
    let file_bytes = fs::metadata(path)?.len();
    let mut archive = ooxml::open_zip(path)?;
    let doc_xml = ooxml::read_zip_entry(&mut archive, "word/document.xml")?
        .ok_or_else(|| anyhow!("Missing word/document.xml in {}", path.display()))?;

    let mut reader = Reader::from_reader(doc_xml.as_slice());
    reader.config_mut().trim_text(false);

    let mut acc = InspectAcc {
        paragraph_count: 0,
        empty_paragraph_count: 0,
        table_count: 0,
        drawing_count: 0,
        equation_count: 0,
        fonts: BTreeSet::new(),
        headings: Vec::new(),
        layout: PageLayout {
            width_cm: None,
            height_cm: None,
            margin_left_cm: None,
            margin_right_cm: None,
            printable_width_cm: None,
        },
        in_p: false,
        p_depth: 0,
        in_t: false,
        cur_style: String::new(),
        cur_text: String::new(),
        cur_has_media: false,
    };

    loop {
        match reader.read_event()? {
            Event::Eof => break,
            Event::Empty(ref e) => acc.handle_tag(e, true),
            Event::Start(ref e) => acc.handle_tag(e, false),
            Event::End(ref e) => {
                let qname = e.name();
                let local = ooxml::local_name(qname.as_ref());
                if local == "t" {
                    acc.in_t = false;
                } else if local == "p" && acc.in_p {
                    acc.p_depth -= 1;
                    if acc.p_depth == 0 {
                        acc.in_p = false;
                        let trimmed = acc.cur_text.trim();
                        if trimmed.is_empty() && !acc.cur_has_media {
                            acc.empty_paragraph_count += 1;
                        }
                        let is_heading = acc.cur_style.to_lowercase().contains("heading")
                            || acc.cur_style.to_lowercase().starts_with("chương")
                            || trimmed.to_uppercase().starts_with("CHƯƠNG ");
                        if is_heading && !trimmed.is_empty() {
                            acc.headings.push(HeadingItem {
                                paragraph_index: acc.paragraph_count,
                                style: acc.cur_style.clone(),
                                text: trimmed.to_string(),
                            });
                        }
                        acc.paragraph_count += 1;
                    }
                }
            }
            Event::Text(e) if acc.in_t => {
                acc.cur_text.push_str(&e.xml10_content());
            }
            Event::GeneralRef(e) if acc.in_t => {
                acc.cur_text.push_str(&ooxml::resolve_general_ref(&e));
            }
            _ => {}
        }
    }

    if let (Some(w), Some(l), Some(r)) = (
        acc.layout.width_cm,
        acc.layout.margin_left_cm,
        acc.layout.margin_right_cm,
    ) {
        acc.layout.printable_width_cm = Some(((w - l - r) * 100.0).round() / 100.0);
    }

    Ok(DocxInspectReport {
        path: path.display().to_string(),
        file_bytes,
        parse_ms: t0.elapsed().as_secs_f64() * 1000.0,
        paragraph_count: acc.paragraph_count,
        empty_paragraph_count: acc.empty_paragraph_count,
        table_count: acc.table_count,
        drawing_count: acc.drawing_count,
        equation_count: acc.equation_count,
        fonts: acc.fonts.into_iter().collect(),
        page_layout: acc.layout,
        headings: acc.headings,
    })
}

/// Extract paragraphs and/or tables from `.docx` in milliseconds.
pub fn read_docx(
    path: &Path,
    include_paragraphs: bool,
    include_tables: bool,
    start_paragraph: usize,
    max_paragraphs: usize,
    table_index: Option<usize>,
) -> Result<DocxReadReport> {
    let t0 = Instant::now();
    let mut archive = ooxml::open_zip(path)?;
    let doc_xml = ooxml::read_zip_entry(&mut archive, "word/document.xml")?
        .ok_or_else(|| anyhow!("Missing word/document.xml"))?;
    let roots = XmlNode::parse(&doc_xml)?;

    let mut all_paragraphs = Vec::new();
    let mut all_tables = Vec::new();

    if let Some(XmlNode::Element { children, .. }) = find_body(&roots) {
        for child in children {
            if child.is_elem("p") {
                let mut text = String::new();
                collect_paragraph_text(child, &mut text);
                all_paragraphs.push(ParagraphItem {
                    index: all_paragraphs.len(),
                    style: paragraph_style(child),
                    text,
                    has_drawing: contains_any_elem(child, &["drawing", "pict"]),
                    has_equation: contains_any_elem(child, &["oMath", "oMathPara"]),
                });
            } else if child.is_elem("tbl") {
                let rows = extract_table_rows(child);
                all_tables.push(TableItem {
                    table_index: all_tables.len(),
                    rows,
                });
            }
        }
    }

    let total_paragraphs = all_paragraphs.len();
    let total_tables = all_tables.len();

    let paragraphs = if include_paragraphs {
        all_paragraphs
            .into_iter()
            .skip(start_paragraph)
            .take(max_paragraphs)
            .collect()
    } else {
        Vec::new()
    };

    let tables = if include_tables {
        match table_index {
            Some(idx) => all_tables
                .into_iter()
                .filter(|t| t.table_index == idx)
                .collect(),
            None => all_tables,
        }
    } else {
        Vec::new()
    };

    Ok(DocxReadReport {
        total_paragraphs,
        total_tables,
        parse_ms: t0.elapsed().as_secs_f64() * 1000.0,
        paragraphs,
        tables,
    })
}

fn extract_table_rows(tbl: &XmlNode) -> Vec<Vec<String>> {
    let mut rows = Vec::new();
    if let XmlNode::Element { children, .. } = tbl {
        for tr in children.iter().filter(|c| c.is_elem("tr")) {
            let mut row_cells = Vec::new();
            if let XmlNode::Element {
                children: tr_kids, ..
            } = tr
            {
                for tc in tr_kids.iter().filter(|c| c.is_elem("tc")) {
                    let mut cell_lines = Vec::new();
                    if let XmlNode::Element {
                        children: tc_kids, ..
                    } = tc
                    {
                        for p in tc_kids.iter().filter(|c| c.is_elem("p")) {
                            let mut t = String::new();
                            collect_paragraph_text(p, &mut t);
                            if !t.is_empty() {
                                cell_lines.push(t);
                            }
                        }
                    }
                    row_cells.push(cell_lines.join("\n"));
                }
            }
            rows.push(row_cells);
        }
    }
    rows
}

fn find_body(roots: &[XmlNode]) -> Option<&XmlNode> {
    for root in roots {
        if root.is_elem("document")
            && let XmlNode::Element { children, .. } = root
        {
            return children.iter().find(|c| c.is_elem("body"));
        }
    }
    None
}

fn find_body_mut(roots: &mut [XmlNode]) -> Option<&mut XmlNode> {
    for root in roots {
        if root.is_elem("document")
            && let XmlNode::Element { children, .. } = root
        {
            return children.iter_mut().find(|c| c.is_elem("body"));
        }
    }
    None
}

/// Replace text across `word/document.xml` and optional headers/footers/footnotes/comments.
pub fn batch_replace_docx(
    path: &Path,
    rules: &[ReplacementRule],
    regex_mode: bool,
    include_headers_footers: bool,
    backup: bool,
) -> Result<RewriteStats> {
    let mut total_replacements = 0usize;
    let (parts_modified, backup_path) = ooxml::rewrite_zip_entries(path, backup, |name, data| {
        let is_doc = name == "word/document.xml";
        let is_extra = include_headers_footers
            && (name.starts_with("word/header")
                || name.starts_with("word/footer")
                || name == "word/footnotes.xml"
                || name == "word/comments.xml")
            && name.ends_with(".xml");
        if !is_doc && !is_extra {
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

/// Apply `word-standard-formatting` across all tables and body paragraphs in one fast Rust pass.
pub fn standardize_format_docx(
    path: &Path,
    table_width_cm: f64,
    font_name: &str,
    font_size_pt: f64,
    remove_empty_paragraphs: bool,
    chapter_page_breaks: bool,
    backup: bool,
) -> Result<FormatReport> {
    let t0 = Instant::now();
    let target_dxa = (table_width_cm * DXA_PER_CM).round() as i64;
    let sz_half_pt = (font_size_pt * 2.0).round() as i64;
    let caption_re = Regex::new(r"^(Hình|Sơ đồ|Biểu đồ|Figure|Chart)\s+\d")?;
    let chapter_re = Regex::new(r"^(CHƯƠNG\s+(\d+|[IVXLCDM]+)|KẾT LUẬN|TÀI LIỆU THAM KHẢO)")?;

    let mut tables_formatted = 0usize;
    let mut cells_formatted = 0usize;
    let mut paragraphs_aligned = 0usize;
    let mut empty_paragraphs_removed = 0usize;
    let mut chapter_breaks_added = 0usize;

    let (_, backup_path) = ooxml::rewrite_zip_entries(path, backup, |name, data| {
        if name != "word/document.xml" {
            return Ok(None);
        }
        let mut roots = XmlNode::parse(&data).with_context(|| "Parsing word/document.xml")?;
        let Some(body) = find_body_mut(&mut roots) else {
            return Ok(None);
        };
        let body_children = body.children_mut().ok_or_else(|| anyhow!("body element"))?;

        let mut new_children = Vec::with_capacity(body_children.len());
        for mut child in std::mem::take(body_children) {
            if child.is_elem("p") {
                let mut text = String::new();
                collect_paragraph_text(&child, &mut text);
                let trimmed = text.trim();
                let has_protected = contains_any_elem(
                    &child,
                    &["drawing", "pict", "oMath", "oMathPara", "sectPr", "br", "object"],
                );

                if remove_empty_paragraphs && trimmed.is_empty() && !has_protected {
                    empty_paragraphs_removed += 1;
                    continue;
                }

                let is_center =
                    contains_any_elem(&child, &["drawing", "pict", "oMath", "oMathPara", "object"])
                        || caption_re.is_match(trimmed);
                if is_center || !trimmed.is_empty() {
                    set_paragraph_jc(&mut child, if is_center { "center" } else { "left" });
                    paragraphs_aligned += 1;
                }

                if chapter_page_breaks && chapter_re.is_match(&trimmed.to_uppercase()) {
                    let ppr = child.find_or_insert_child("w:pPr", true);
                    ppr.find_or_insert_child("w:pageBreakBefore", false);
                    chapter_breaks_added += 1;
                }
                new_children.push(child);
            } else if child.is_elem("tbl") {
                cells_formatted += format_table(&mut child, target_dxa, font_name, sz_half_pt);
                tables_formatted += 1;
                new_children.push(child);
            } else {
                new_children.push(child);
            }
        }
        *body_children = new_children;
        Ok(Some(XmlNode::serialize(&roots)?))
    })?;

    Ok(FormatReport {
        elapsed_ms: t0.elapsed().as_secs_f64() * 1000.0,
        tables_formatted,
        cells_formatted,
        paragraphs_aligned,
        empty_paragraphs_removed,
        chapter_breaks_added,
        backup_path,
    })
}

fn set_paragraph_jc(p: &mut XmlNode, align: &str) {
    let ppr = p.find_or_insert_child("w:pPr", true);
    let jc = ppr.find_or_insert_child("w:jc", false);
    jc.set_attr("w:val", align);
}

fn format_table(tbl: &mut XmlNode, target_dxa: i64, font_name: &str, sz_half_pt: i64) -> usize {
    let tbl_pr = tbl.find_or_insert_child("w:tblPr", true);
    let tbl_w = tbl_pr.find_or_insert_child("w:tblW", false);
    tbl_w.set_attr("w:w", &target_dxa.to_string());
    tbl_w.set_attr("w:type", "dxa");

    let jc = tbl_pr.find_or_insert_child("w:jc", false);
    jc.set_attr("w:val", "center");

    let mut scaled_cols: Vec<i64> = Vec::new();
    if let Some(kids) = tbl.children_mut()
        && let Some(grid) = kids.iter_mut().find(|c| c.is_elem("tblGrid"))
        && let Some(gcols) = grid.children_mut()
    {
        let raw_widths: Vec<i64> = gcols
            .iter()
            .filter(|c| c.is_elem("gridCol"))
            .map(|c| {
                c.attr("w")
                    .and_then(|s| s.parse::<i64>().ok())
                    .unwrap_or(1000)
                    .max(200)
            })
            .collect();
        let sum: i64 = raw_widths.iter().sum();
        if sum > 0 && !raw_widths.is_empty() {
            let mut acc = 0i64;
            for (i, w) in raw_widths.iter().enumerate() {
                let nw = if i + 1 == raw_widths.len() {
                    (target_dxa - acc).max(300)
                } else {
                    (((*w as f64 / sum as f64) * target_dxa as f64).round() as i64).max(300)
                };
                acc += nw;
                scaled_cols.push(nw);
            }
            let mut idx = 0usize;
            for c in gcols.iter_mut().filter(|c| c.is_elem("gridCol")) {
                if let Some(&nw) = scaled_cols.get(idx) {
                    c.set_attr("w:w", &nw.to_string());
                }
                idx += 1;
            }
        }
    }

    let mut cell_count = 0usize;
    if let Some(kids) = tbl.children_mut() {
        for tr in kids.iter_mut().filter(|c| c.is_elem("tr")) {
            if let Some(tr_kids) = tr.children_mut() {
                if let Some(tr_pr) = tr_kids.iter_mut().find(|c| c.is_elem("trPr"))
                    && let Some(tr_pr_kids) = tr_pr.children_mut()
                    && let Some(tr_h) = tr_pr_kids.iter_mut().find(|c| c.is_elem("trHeight"))
                {
                    tr_h.set_attr("w:hRule", "atLeast");
                }

                let mut col_cursor = 0usize;
                for tc in tr_kids.iter_mut().filter(|c| c.is_elem("tc")) {
                    let tc_pr = tc.find_or_insert_child("w:tcPr", true);
                    let span = tc_pr
                        .children_mut()
                        .and_then(|k| k.iter().find(|c| c.is_elem("gridSpan")).cloned())
                        .and_then(|gs| gs.attr("val").and_then(|v| v.parse::<usize>().ok()))
                        .unwrap_or(1)
                        .max(1);
                    if !scaled_cols.is_empty() && col_cursor < scaled_cols.len() {
                        let end = (col_cursor + span).min(scaled_cols.len());
                        let w_sum: i64 = scaled_cols[col_cursor..end].iter().sum();
                        let tc_w = tc_pr.find_or_insert_child("w:tcW", false);
                        tc_w.set_attr("w:w", &w_sum.to_string());
                        tc_w.set_attr("w:type", "dxa");
                    }
                    col_cursor += span;

                    let valign = tc_pr.find_or_insert_child("w:vAlign", false);
                    valign.set_attr("w:val", "center");

                    if let Some(tc_kids) = tc.children_mut() {
                        for p in tc_kids.iter_mut().filter(|c| c.is_elem("p")) {
                            format_table_paragraph(p, font_name, sz_half_pt);
                        }
                    }
                    cell_count += 1;
                }
            }
        }
    }

    cell_count
}

fn format_table_paragraph(p: &mut XmlNode, font_name: &str, sz_half_pt: i64) {
    let ppr = p.find_or_insert_child("w:pPr", true);
    let jc = ppr.find_or_insert_child("w:jc", false);
    jc.set_attr("w:val", "center");

    let sp = ppr.find_or_insert_child("w:spacing", false);
    sp.set_attr("w:before", "0");
    sp.set_attr("w:after", "0");
    sp.set_attr("w:line", "276");
    sp.set_attr("w:lineRule", "auto");

    if let Some(kids) = p.children_mut() {
        for r in kids.iter_mut().filter(|c| c.is_elem("r")) {
            let rpr = r.find_or_insert_child("w:rPr", true);
            let rf = rpr.find_or_insert_child("w:rFonts", false);
            rf.set_attr("w:ascii", font_name);
            rf.set_attr("w:hAnsi", font_name);
            rf.set_attr("w:cs", font_name);

            let sz = rpr.find_or_insert_child("w:sz", false);
            sz.set_attr("w:val", &sz_half_pt.to_string());
            let sz_cs = rpr.find_or_insert_child("w:szCs", false);
            sz_cs.set_attr("w:val", &sz_half_pt.to_string());
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::env::temp_dir;
    use std::io::Write;
    use zip::ZipWriter;
    use zip::write::SimpleFileOptions;

    #[test]
    fn docx_inspect_read_replace_and_standardize() {
        let path = temp_dir().join("office_fast_mcp_docx_test.docx");
        let xml = r#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>
    <w:p><w:pPr><w:pStyle w:val="Heading1"/><w:jc w:val="center"/></w:pPr><w:r><w:t>CHƯƠNG 1: GIỚI THIỆU</w:t></w:r></w:p>
    <w:p><w:r><w:t></w:t></w:r></w:p>
    <w:p><w:pPr><w:jc w:val="center"/></w:pPr><w:r><w:t>Nội dung thuyết minh dự án cũ.</w:t></w:r></w:p>
    <w:p><w:r><w:t>Hình 1.1 Sơ đồ mặt bằng</w:t></w:r></w:p>
    <w:tbl>
      <w:tblPr><w:tblW w:w="5000" w:type="dxa"/></w:tblPr>
      <w:tblGrid><w:gridCol w:w="2500"/><w:gridCol w:w="2500"/></w:tblGrid>
      <w:tr><w:tc><w:p><w:r><w:t>STT</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>Hạng mục</w:t></w:r></w:p></w:tc></w:tr>
    </w:tbl>
    <w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:left="1701" w:right="1134"/></w:sectPr>
  </w:body>
</w:document>"#;

        {
            let f = fs::File::create(&path).unwrap();
            let mut zw = ZipWriter::new(f);
            zw.start_file("word/document.xml", SimpleFileOptions::default())
                .unwrap();
            zw.write_all(xml.as_bytes()).unwrap();
            zw.finish().unwrap();
        }

        let info = inspect_docx(&path).unwrap();
        assert_eq!(info.table_count, 1);
        assert_eq!(info.empty_paragraph_count, 1);
        assert_eq!(info.headings.len(), 1);

        let rep = batch_replace_docx(
            &path,
            &[ReplacementRule {
                find: "dự án cũ".into(),
                replace: "dự án mới".into(),
            }],
            false,
            false,
            false,
        )
        .unwrap();
        assert_eq!(rep.replacements_made, 1);

        let fmt = standardize_format_docx(
            &path,
            16.0,
            "Times New Roman",
            13.0,
            true,
            true,
            false,
        )
        .unwrap();
        assert_eq!(fmt.tables_formatted, 1);
        assert_eq!(fmt.cells_formatted, 2);
        assert_eq!(fmt.empty_paragraphs_removed, 1);
        assert_eq!(fmt.chapter_breaks_added, 1);

        let read = read_docx(&path, true, true, 0, 50, None).unwrap();
        assert!(read.paragraphs.iter().any(|p| p.text.contains("dự án mới")));
        assert_eq!(read.tables[0].rows[0], vec!["STT", "Hạng mục"]);

        let mut z = ooxml::open_zip(&path).unwrap();
        let doc_after =
            String::from_utf8(ooxml::read_zip_entry(&mut z, "word/document.xml").unwrap().unwrap())
                .unwrap();
        assert!(doc_after.contains(r#"w:w="9071""#));
        assert!(doc_after.contains("Times New Roman"));
        assert!(doc_after.contains("pageBreakBefore"));

        let _ = fs::remove_file(&path);
    }
}
