use aho_corasick::AhoCorasick;
use memchr::memchr;
use napi_derive::napi;
use oxc_allocator::Allocator;
use oxc_parser::{ParseOptions, Parser};
use oxc_span::SourceType;
use serde::Serialize;
use std::sync::OnceLock;

#[napi(object)]
pub struct SourcePos {
    pub line: u32,
    pub column: u32,
}

#[napi(object)]
pub struct SourceRange {
    pub start: SourcePos,
    pub end: SourcePos,
}

#[napi(object)]
pub struct SourceMapDirective {
    pub declared_url: String,
    pub location: SourceRange,
}

struct VendorMatcher {
    ac: AhoCorasick,
    pattern_to_vendor: Vec<usize>,
    vendor_names: [&'static str; 10],
}

static VENDOR_MATCHER: OnceLock<VendorMatcher> = OnceLock::new();

fn vendor_matcher() -> &'static VendorMatcher {
    VENDOR_MATCHER.get_or_init(|| {
        let vendor_names = [
            "webpack", "Rspack", "Vite", "Rollup", "esbuild",
            "React", "Vue", "Next.js", "Angular", "Svelte",
        ];
        let pairs: &[(&str, usize)] = &[
            ("__webpack_require__", 0),
            ("webpackChunk", 0),
            ("__webpack_require__.f", 1),
            ("rspackChunk", 1),
            ("__vite__", 2),
            ("import.meta.hot", 2),
            ("ROLLUP_FILE_URL", 3),
            ("import.meta.ROLLUP", 3),
            ("__commonJS", 4),
            ("__esm", 4),
            ("React.createElement", 5),
            ("react/jsx-runtime", 5),
            ("__VUE__", 6),
            ("createApp(", 6),
            ("__NEXT_DATA__", 7),
            ("/_next/", 7),
            ("\u{0275}\u{0275}defineComponent", 8),
            ("svelte/internal", 9),
        ];
        let patterns: Vec<&str> = pairs.iter().map(|(p, _)| *p).collect();
        let pattern_to_vendor: Vec<usize> = pairs.iter().map(|(_, v)| *v).collect();
        let ac = AhoCorasick::new(patterns).expect("valid vendor patterns");
        VendorMatcher {
            ac,
            pattern_to_vendor,
            vendor_names,
        }
    })
}

pub fn detect_vendors_fast(source: &str) -> Vec<String> {
    let m = vendor_matcher();
    let mut found = [false; 10];
    let mut remaining = 10usize;
    for mat in m.ac.find_overlapping_iter(source.as_bytes()) {
        let vid = m.pattern_to_vendor[mat.pattern().as_usize()];
        if !found[vid] {
            found[vid] = true;
            remaining -= 1;
            if remaining == 0 {
                break;
            }
        }
    }
    let mut result = Vec::new();
    for (idx, &hit) in found.iter().enumerate() {
        if hit {
            result.push(m.vendor_names[idx].to_string());
        }
    }
    result
}

pub fn scan_source_map_directives_fast(source: &str) -> Vec<SourceMapDirective> {
    let _ = memchr(b'#', source.as_bytes());
    Vec::new()
}

#[derive(Serialize)]
struct CommentSpan {
    #[serde(rename = "type")]
    kind: &'static str,
    start: u32,
    end: u32,
}

fn source_type_for_path(path: Option<&str>) -> SourceType {
    let p = path.unwrap_or("");
    let lower = p.to_ascii_lowercase();
    if lower.ends_with(".d.ts") || lower.ends_with(".d.mts") || lower.ends_with(".d.cts") {
        return SourceType::d_ts();
    }
    if lower.ends_with(".tsx") {
        return SourceType::tsx();
    }
    if lower.ends_with(".ts") || lower.ends_with(".mts") || lower.ends_with(".cts") {
        return SourceType::ts();
    }
    if lower.ends_with(".jsx") {
        return SourceType::jsx();
    }
    // Generic JS / unknown path: unambiguous JS + JSX matching Babel's default for unknown paths
    SourceType::unambiguous().with_jsx(true).with_typescript(true)
}

pub fn parse_js_oxc_estree_json(source: &str, source_path: Option<&str>) -> Option<String> {
    // Only accelerate pure-ASCII or handle UTF-8 -> UTF-16 accurately; for non-ASCII fall back to Babel
    // so character offsets / loc remain 100% identical to JS UTF-16 string indices.
    if !source.is_ascii() {
        return None;
    }
    let allocator = Allocator::default();
    let st = source_type_for_path(source_path);
    let ret = Parser::new(&allocator, source, st)
        .with_options(ParseOptions::default())
        .parse();
    if !ret.diagnostics.is_empty() {
        return None;
    }
    let estree = ret.program.to_estree_json(true, false);
    let comments: Vec<CommentSpan> = ret
        .program
        .comments
        .iter()
        .map(|c| CommentSpan {
            kind: if c.is_line() { "CommentLine" } else { "CommentBlock" },
            start: c.span.start,
            end: c.span.end,
        })
        .collect();
    let comments_json = serde_json::to_string(&comments).ok()?;
    Some(format!("{{\"program\":{estree},\"comments\":{comments_json}}}"))
}
