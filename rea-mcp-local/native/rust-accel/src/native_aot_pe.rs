use serde::Serialize;
use sha2::{Digest, Sha256};
use std::collections::{HashMap, VecDeque};

use crate::hex_lower;

const RTR_SIGNATURE: u32 = 0x0052_5452;
const RTR_ROW_SIZE: u8 = 24;
const RTR_ROW_TYPE: u8 = 1;
const DEHYDRATED_DATA: u32 = 207;
const FROZEN_OBJECT_REGION: u32 = 206;
const TYPE_MANAGER_INDIRECTION: u32 = 204;

struct Budget {
    work_units: usize,
    work_limit: usize,
    working_mem: usize,
    working_mem_peak: usize,
    working_mem_limit: usize,
    truncation_reason: Option<&'static str>,
}

impl Budget {
    fn new(work_limit: usize, working_mem_limit: usize) -> Self {
        Self {
            work_units: 0,
            work_limit,
            working_mem: 0,
            working_mem_peak: 0,
            working_mem_limit,
            truncation_reason: None,
        }
    }

    #[inline]
    fn consume_work(&mut self, units: usize) -> bool {
        if units > self.work_limit.saturating_sub(self.work_units) {
            if self.truncation_reason.is_none() {
                self.truncation_reason = Some("work-unit-budget");
            }
            return false;
        }
        self.work_units += units;
        true
    }

    #[inline]
    fn reserve_mem(&mut self, bytes: usize) -> bool {
        if bytes > self.working_mem_limit.saturating_sub(self.working_mem) {
            if self.truncation_reason.is_none() {
                self.truncation_reason = Some("working-memory-budget");
            }
            return false;
        }
        self.working_mem += bytes;
        if self.working_mem > self.working_mem_peak {
            self.working_mem_peak = self.working_mem;
        }
        true
    }

    #[inline]
    fn release_mem(&mut self, bytes: usize) {
        self.working_mem = self.working_mem.saturating_sub(bytes);
    }
}

#[derive(Clone, Copy)]
struct PeSection {
    virtual_size: u32,
    rva: u32,
    raw_size: u32,
    raw_offset: u32,
    characteristics: u32,
}

impl PeSection {
    #[inline]
    fn virtual_extent(self) -> u32 {
        if self.virtual_size == 0 {
            self.raw_size
        } else {
            self.virtual_size
        }
    }

    #[inline]
    fn file_backed_virtual_extent(self) -> u32 {
        self.virtual_extent().min(self.raw_size)
    }

    #[inline]
    fn is_init_non_exec(self) -> bool {
        (self.characteristics & 0x4000_0000) != 0 && (self.characteristics & 0x2000_0000) == 0
    }

    #[inline]
    fn is_exec(self) -> bool {
        (self.characteristics & 0x2000_0000) != 0
    }
}

struct Overlay {
    base: u64,
    bytes: Vec<u8>,
    sha256: String,
}

struct PeImage<'a> {
    bytes: &'a [u8],
    image_base: u64,
    size_of_image: u32,
    size_of_headers: u32,
    sections: Vec<PeSection>,
    overlay: Option<Overlay>,
}

#[inline]
fn read_u16(b: &[u8], off: usize) -> Option<u16> {
    b.get(off..off + 2).map(|s| u16::from_le_bytes([s[0], s[1]]))
}

#[inline]
fn read_u32(b: &[u8], off: usize) -> Option<u32> {
    b.get(off..off + 4)
        .map(|s| u32::from_le_bytes([s[0], s[1], s[2], s[3]]))
}

#[inline]
fn read_i32(b: &[u8], off: usize) -> Option<i32> {
    b.get(off..off + 4)
        .map(|s| i32::from_le_bytes([s[0], s[1], s[2], s[3]]))
}

#[inline]
fn read_u64(b: &[u8], off: usize) -> Option<u64> {
    b.get(off..off + 8)
        .map(|s| u64::from_le_bytes([s[0], s[1], s[2], s[3], s[4], s[5], s[6], s[7]]))
}

impl<'a> PeImage<'a> {
    fn parse(bytes: &'a [u8]) -> Result<Self, &'static str> {
        if bytes.len() < 0x40 || &bytes[0..2] != b"MZ" {
            return Err("Not a PE image");
        }
        let pe_offset = read_u32(bytes, 0x3c).ok_or("PE field leaves the captured file")? as usize;
        let pe_hdr = bytes
            .get(pe_offset..pe_offset + 24)
            .ok_or("PE field leaves the captured file")?;
        if &pe_hdr[0..4] != b"PE\0\0" {
            return Err("Invalid PE signature");
        }
        let machine = read_u16(pe_hdr, 4).unwrap();
        let count = read_u16(pe_hdr, 6).unwrap() as usize;
        if count > 96 {
            return Err("PE image exceeds the Windows 96-section limit");
        }
        let optional_size = read_u16(pe_hdr, 20).unwrap() as usize;
        let optional_off = pe_offset + 24;
        let opt = bytes
            .get(optional_off..optional_off + optional_size)
            .ok_or("PE field leaves the captured file")?;
        let magic = read_u16(opt, 0).ok_or("PE field leaves the captured file")?;
        if magic != 0x20b || machine != 0x8664 {
            return Err("Only x64 PE32+ is supported");
        }
        let image_base = read_u64(opt, 24).ok_or("PE field leaves the captured file")?;
        let size_of_image = read_u32(opt, 56).ok_or("PE field leaves the captured file")?;
        let size_of_headers = read_u32(opt, 60).ok_or("PE field leaves the captured file")?;
        if count < 1 || size_of_image == 0 {
            return Err("Unsupported PE image extent");
        }
        let sec_off = optional_off + optional_size;
        let sec_bytes = bytes
            .get(sec_off..sec_off + count * 40)
            .ok_or("PE field leaves the captured file")?;
        let mut sections = Vec::with_capacity(count);
        for i in 0..count {
            let p = i * 40;
            let s = PeSection {
                virtual_size: read_u32(sec_bytes, p + 8).unwrap(),
                rva: read_u32(sec_bytes, p + 12).unwrap(),
                raw_size: read_u32(sec_bytes, p + 16).unwrap(),
                raw_offset: read_u32(sec_bytes, p + 20).unwrap(),
                characteristics: read_u32(sec_bytes, p + 36).unwrap(),
            };
            let end_raw = (s.raw_offset as usize).checked_add(s.raw_size as usize);
            if end_raw.is_none_or(|e| e > bytes.len()) {
                return Err("PE field leaves the captured file");
            }
            if (s.rva as u64) + (s.virtual_extent() as u64) > (size_of_image as u64) {
                return Err("PE section exceeds the declared image extent");
            }
            sections.push(s);
        }
        Ok(Self {
            bytes,
            image_base,
            size_of_image,
            size_of_headers,
            sections,
            overlay: None,
        })
    }

    #[inline]
    fn has_image_range(&self, start: u64, end: u64) -> bool {
        end >= start
            && start >= self.image_base
            && (end - self.image_base) <= (self.size_of_image as u64)
    }

    #[inline]
    fn read(&self, address: u64, size: usize, budget: &mut Budget) -> Option<&[u8]> {
        if address < self.image_base {
            return None;
        }
        if let Some(ref ov) = self.overlay {
            if address >= ov.base {
                let off = (address - ov.base) as usize;
                if off <= ov.bytes.len().saturating_sub(size) && size <= ov.bytes.len() {
                    return Some(&ov.bytes[off..off + size]);
                }
            }
        }
        let rva = address - self.image_base;
        if rva > u32::MAX as u64 {
            return None;
        }
        let rel = rva as usize;
        if rel < self.size_of_headers as usize && rel <= self.bytes.len().saturating_sub(size) {
            return Some(&self.bytes[rel..rel + size]);
        }
        for s in &self.sections {
            if !budget.consume_work(1) {
                return None;
            }
            let extent = s.virtual_extent() as usize;
            let srva = s.rva as usize;
            if rel < srva || (rel - srva) > extent.saturating_sub(size) || size > extent {
                continue;
            }
            let delta = rel - srva;
            if delta > (s.raw_size as usize).saturating_sub(size) || size > s.raw_size as usize {
                return None;
            }
            let off = s.raw_offset as usize + delta;
            return Some(&self.bytes[off..off + size]);
        }
        None
    }

    #[inline]
    fn read_fast(&self, address: u64, size: usize) -> Option<&[u8]> {
        if address < self.image_base {
            return None;
        }
        if let Some(ref ov) = self.overlay {
            if address >= ov.base {
                let off = (address - ov.base) as usize;
                if off <= ov.bytes.len().saturating_sub(size) && size <= ov.bytes.len() {
                    return Some(&ov.bytes[off..off + size]);
                }
            }
        }
        let rva = address - self.image_base;
        if rva > u32::MAX as u64 {
            return None;
        }
        let rel = rva as usize;
        if rel < self.size_of_headers as usize && rel <= self.bytes.len().saturating_sub(size) {
            return Some(&self.bytes[rel..rel + size]);
        }
        for s in &self.sections {
            let extent = s.virtual_extent() as usize;
            let srva = s.rva as usize;
            if rel >= srva && size <= extent && (rel - srva) <= extent - size {
                let delta = rel - srva;
                if delta <= (s.raw_size as usize).saturating_sub(size) && size <= s.raw_size as usize {
                    let off = s.raw_offset as usize + delta;
                    return Some(&self.bytes[off..off + size]);
                }
                return None;
            }
        }
        None
    }

    #[inline]
    fn is_executable(&self, address: u64, budget: &mut Budget) -> bool {
        if address < self.image_base {
            return false;
        }
        let rva = address - self.image_base;
        for s in &self.sections {
            if !budget.consume_work(1) {
                return false;
            }
            if s.is_exec() && rva >= s.rva as u64 && rva < (s.rva as u64 + s.virtual_extent() as u64) {
                return true;
            }
        }
        false
    }

    fn virtual_bytes_remaining(&self, address: u64, budget: &mut Budget) -> usize {
        if address < self.image_base {
            return 0;
        }
        let rva = address - self.image_base;
        for s in &self.sections {
            if !budget.consume_work(1) {
                return 0;
            }
            let end_rva = s.rva as u64 + s.virtual_extent() as u64;
            if rva >= s.rva as u64 && rva < end_rva {
                return (end_rva - rva) as usize;
            }
        }
        0
    }
}

#[derive(Clone, Copy)]
struct RtrRow {
    rtype: u32,
    start: u64,
    end: u64,
}

struct RtrDirectory {
    address: u64,
    major: u16,
    minor: u16,
    sections: Vec<RtrRow>,
}

fn find_directory(image: &PeImage<'_>, budget: &mut Budget) -> (Option<RtrDirectory>, usize, usize, usize, bool) {
    let mut found: Option<RtrDirectory> = None;
    let mut matches = 0usize;
    let mut scan_bytes_examined = 0usize;
    let mut total_scan_bytes = 0usize;
    let mut truncated = false;

    'scan: for s in &image.sections {
        if !s.is_init_non_exec() {
            continue;
        }
        let begin = s.raw_offset as usize;
        let end = begin + s.file_backed_virtual_extent() as usize;
        let first = (begin + 7) & !7;
        let cand_bytes = if end >= 16 && first <= end - 16 {
            ((end - 16 - first) / 8 + 1) * 8
        } else {
            0
        };
        total_scan_bytes += cand_bytes;

        let mut offset = first;
        while offset + 16 <= end {
            if !budget.consume_work(8) {
                truncated = true;
                break 'scan;
            }
            scan_bytes_examined += 8;
            if read_u32(image.bytes, offset).unwrap() != RTR_SIGNATURE {
                offset += 8;
                continue;
            }
            if !budget.consume_work(16) {
                truncated = true;
                break 'scan;
            }
            let count = read_u16(image.bytes, offset + 12).unwrap() as usize;
            let row_size = image.bytes[offset + 14];
            let row_type = image.bytes[offset + 15];
            if row_size != RTR_ROW_SIZE
                || row_type != RTR_ROW_TYPE
                || count < 1
                || offset > end.saturating_sub(16 + count * RTR_ROW_SIZE as usize)
            {
                offset += 8;
                continue;
            }
            let mut rows: Vec<RtrRow> = Vec::new();
            let mut valid = true;
            for r in 0..count {
                if !budget.consume_work(RTR_ROW_SIZE as usize) {
                    truncated = true;
                    break 'scan;
                }
                let p = offset + 16 + r * RTR_ROW_SIZE as usize;
                let rtype = read_u32(image.bytes, p).unwrap();
                let start = read_u64(image.bytes, p + 8).unwrap();
                let finish = read_u64(image.bytes, p + 16).unwrap();
                let is_consumed = rtype == FROZEN_OBJECT_REGION || rtype == DEHYDRATED_DATA;
                let is_type_mgr = rtype == TYPE_MANAGER_INDIRECTION;
                if is_consumed && finish != start && !image.has_image_range(start, finish) {
                    valid = false;
                    break;
                }
                if is_type_mgr && start != 0 && image.read(start, 8, budget).is_none() {
                    valid = false;
                    break;
                }
                if is_consumed || is_type_mgr {
                    if rows.iter().any(|x| x.rtype == rtype) {
                        valid = false;
                        break;
                    }
                    rows.push(RtrRow {
                        rtype,
                        start,
                        end: finish,
                    });
                }
            }
            if valid {
                matches += 1;
                if found.is_none() {
                    let addr = image.image_base + s.rva as u64 + (offset - begin) as u64;
                    found = Some(RtrDirectory {
                        address: addr,
                        major: read_u16(image.bytes, offset + 4).unwrap(),
                        minor: read_u16(image.bytes, offset + 6).unwrap(),
                        sections: rows,
                    });
                }
            }
            offset += 8;
        }
    }
    (
        found,
        matches,
        scan_bytes_examined,
        total_scan_bytes.saturating_sub(scan_bytes_examined),
        truncated,
    )
}

fn read_rel_ptr(image: &PeImage<'_>, address: u64, budget: &mut Budget) -> Option<u64> {
    let raw = image.read(address, 4, budget)?;
    let delta = read_i32(raw, 0)? as i64;
    Some((address as i64 + delta) as u64)
}

fn hydrate(image: &mut PeImage<'_>, dehydrated: RtrRow, budget: &mut Budget) -> Result<Overlay, String> {
    if dehydrated.end < dehydrated.start {
        return Err("DEHYDRATED_DATA length is outside its mapped section".into());
    }
    let length = (dehydrated.end - dehydrated.start) as usize;
    let rem = image.virtual_bytes_remaining(dehydrated.start, budget);
    if length < 5 || length > rem {
        return Err("DEHYDRATED_DATA length is outside its mapped section".into());
    }
    let first = image
        .read(dehydrated.start, length, budget)
        .ok_or_else(|| "DEHYDRATED_DATA leaves captured PE sections".to_string())?
        .to_vec();
    let base = read_rel_ptr(image, dehydrated.start, budget)
        .ok_or_else(|| "DEHYDRATED_DATA has no hydration base pointer".to_string())?;
    let base_rem = image.virtual_bytes_remaining(base, budget);
    let output_limit = base_rem
        .min(budget.work_limit.saturating_sub(budget.work_units))
        .min(budget.working_mem_limit.saturating_sub(budget.working_mem));
    if output_limit == 0 {
        return Err("DEHYDRATED_DATA hydration base is outside mapped PE sections".into());
    }
    let init_cap = output_limit.min(64 * 1024);
    if !budget.reserve_mem(init_cap) {
        return Err("NativeAOT working-memory budget is exhausted".into());
    }
    let mut output: Vec<u8> = Vec::with_capacity(init_cap);
    let mut reserved_cap = init_cap;

    let ensure_cap = |output: &mut Vec<u8>,
                      reserved_cap: &mut usize,
                      extra: usize,
                      budget: &mut Budget|
     -> Result<(), String> {
        let needed = output.len() + extra;
        if needed > output_limit {
            return Err("Hydrated metadata exceeds its mapped PE section".into());
        }
        if needed > *reserved_cap {
            let new_cap = output_limit.min(needed.max((*reserved_cap).saturating_mul(2)).max(64 * 1024));
            if !budget.reserve_mem(new_cap) {
                return Err("NativeAOT working-memory budget is exhausted".into());
            }
            output.reserve(new_cap - output.len());
            budget.release_mem(*reserved_cap);
            *reserved_cap = new_cap;
        }
        Ok(())
    };

    let mut cursor = 4usize;
    let res: Result<(), String> = (|| {
        while cursor < first.len() {
            if !budget.consume_work(1) {
                return Err("NativeAOT parser work budget is exhausted".into());
            }
            let encoded = first[cursor];
            cursor += 1;
            let cmd = encoded & 7;
            let mut payload = (encoded >> 3) as usize;
            if payload > 28 {
                let extra = payload - 28;
                if extra > 3 || cursor > first.len().saturating_sub(extra) {
                    return Err("Invalid DEHYDRATED_DATA payload encoding".into());
                }
                payload = 0;
                for i in 0..extra {
                    payload += (first[cursor] as usize) << (8 * i);
                    cursor += 1;
                }
                payload += 28;
            }
            match cmd {
                0 => {
                    if cursor > first.len().saturating_sub(payload) {
                        return Err("DEHYDRATED_DATA COPY leaves its section".into());
                    }
                    if !budget.consume_work(payload) {
                        return Err("NativeAOT parser work budget is exhausted".into());
                    }
                    ensure_cap(&mut output, &mut reserved_cap, payload, budget)?;
                    output.extend_from_slice(&first[cursor..cursor + payload]);
                    cursor += payload;
                }
                1 => {
                    if !budget.consume_work(payload) {
                        return Err("NativeAOT parser work budget is exhausted".into());
                    }
                    ensure_cap(&mut output, &mut reserved_cap, payload, budget)?;
                    output.resize(output.len() + payload, 0);
                }
                2 => {
                    let fixup_loc = dehydrated.end + (payload as u64) * 4;
                    let target = read_rel_ptr(image, fixup_loc, budget)
                        .ok_or_else(|| "DEHYDRATED_DATA fixup leaves captured PE sections".to_string())?;
                    if !budget.consume_work(4) {
                        return Err("NativeAOT parser work budget is exhausted".into());
                    }
                    let delta = (target as i128) - ((base as i128) + (output.len() as i128));
                    let d32 = i32::try_from(delta)
                        .map_err(|_| "Hydrated relative pointer does not fit int32".to_string())?;
                    ensure_cap(&mut output, &mut reserved_cap, 4, budget)?;
                    output.extend_from_slice(&d32.to_le_bytes());
                }
                3 => {
                    let fixup_loc = dehydrated.end + (payload as u64) * 4;
                    let target = read_rel_ptr(image, fixup_loc, budget)
                        .ok_or_else(|| "DEHYDRATED_DATA fixup leaves captured PE sections".to_string())?;
                    if !budget.consume_work(8) {
                        return Err("NativeAOT parser work budget is exhausted".into());
                    }
                    ensure_cap(&mut output, &mut reserved_cap, 8, budget)?;
                    output.extend_from_slice(&target.to_le_bytes());
                }
                4 => {
                    if !budget.consume_work(payload * 4) {
                        return Err("NativeAOT parser work budget is exhausted".into());
                    }
                    if payload > (first.len() - cursor) / 4 {
                        return Err("Inline relative fixups leave DEHYDRATED_DATA".into());
                    }
                    for _ in 0..payload {
                        let target = read_rel_ptr(image, dehydrated.start + cursor as u64, budget)
                            .ok_or_else(|| "Invalid inline relative pointer".to_string())?;
                        cursor += 4;
                        if !budget.consume_work(4) {
                            return Err("NativeAOT parser work budget is exhausted".into());
                        }
                        let delta = (target as i128) - ((base as i128) + (output.len() as i128));
                        let d32 = i32::try_from(delta)
                            .map_err(|_| "Hydrated relative pointer does not fit int32".to_string())?;
                        ensure_cap(&mut output, &mut reserved_cap, 4, budget)?;
                        output.extend_from_slice(&d32.to_le_bytes());
                    }
                }
                5 => {
                    if !budget.consume_work(payload * 4) {
                        return Err("NativeAOT parser work budget is exhausted".into());
                    }
                    if payload > (first.len() - cursor) / 4 {
                        return Err("Inline pointer fixups leave DEHYDRATED_DATA".into());
                    }
                    for _ in 0..payload {
                        let target = read_rel_ptr(image, dehydrated.start + cursor as u64, budget)
                            .ok_or_else(|| "Invalid inline pointer".to_string())?;
                        cursor += 4;
                        if !budget.consume_work(8) {
                            return Err("NativeAOT parser work budget is exhausted".into());
                        }
                        ensure_cap(&mut output, &mut reserved_cap, 8, budget)?;
                        output.extend_from_slice(&target.to_le_bytes());
                    }
                }
                other => return Err(format!("Unsupported DEHYDRATED_DATA command {other}")),
            }
        }
        Ok(())
    })();

    if let Err(e) = res {
        budget.release_mem(reserved_cap);
        return Err(e);
    }

    let mut hasher = Sha256::new();
    hasher.update(&output);
    let sha256 = hex_lower(&hasher.finalize());
    let ov = Overlay {
        base,
        bytes: output,
        sha256: sha256.clone(),
    };
    let ret_ov = Overlay {
        base,
        bytes: ov.bytes.clone(),
        sha256,
    };
    image.overlay = Some(ov);
    Ok(ret_ov)
}

#[derive(Clone, Copy)]
struct MethodTable {
    address: u64,
    flags: u32,
    base_size: u32,
    related: u64,
    slots_count: u16,
    interfaces_count: u16,
    included: bool,
}

fn parse_method_table(
    image: &PeImage<'_>,
    address: u64,
    remaining_validation_items: usize,
    budget: &mut Budget,
) -> Option<MethodTable> {
    let header = image.read(address, 20, budget)?;
    let flags = read_u32(header, 0)?;
    let base_size = read_u32(header, 4)?;
    let related = read_u64(header, 8)?;
    let slots_count = read_u16(header, 16)?;
    let interfaces_count = read_u16(header, 18)?;
    if base_size > 0x1000_0000 || (base_size != 0 && base_size < 16) {
        return None;
    }
    let item_count = (slots_count as usize) + (interfaces_count as usize);
    if item_count > remaining_validation_items {
        return None;
    }
    let table_bytes = 24 + item_count * 8;
    let table = image.read(address, table_bytes, budget)?;
    for slot in 0..(slots_count as usize) {
        let target = read_u64(table, 24 + slot * 8)?;
        if target != 0 && !image.is_executable(target, budget) {
            return None;
        }
    }
    for idx in 0..(interfaces_count as usize) {
        let iface = read_u64(table, 24 + (slots_count as usize + idx) * 8)?;
        if iface != 0 && image.read(iface, 20, budget).is_none() {
            return None;
        }
    }
    Some(MethodTable {
        address,
        flags,
        base_size,
        related,
        slots_count,
        interfaces_count,
        included: false,
    })
}

struct DiscoveredTables {
    tables: Vec<MethodTable>,
    included_count: usize,
    pointer_count: usize,
    pointer_slots_examined: usize,
    scan_bytes_examined: usize,
    scan_bytes_omitted: usize,
    validation_items_examined: usize,
    truncated: bool,
}

fn discover_tables(image: &PeImage<'_>, overlay: Option<&Overlay>, budget: &mut Budget) -> DiscoveredTables {
    let mut ranges: Vec<(u64, u64)> = Vec::new();
    for s in &image.sections {
        if !s.is_init_non_exec() {
            continue;
        }
        let ext = s.file_backed_virtual_extent();
        if ext > 0 {
            let start = image.image_base + s.rva as u64;
            ranges.push((start, start + ext as u64));
        }
    }
    if let Some(ov) = overlay {
        let in_init_non_exec = image.sections.iter().any(|s| {
            s.is_init_non_exec()
                && ov.base >= image.image_base + s.rva as u64
                && ov.base + ov.bytes.len() as u64 <= image.image_base + s.rva as u64 + s.virtual_extent() as u64
        });
        if in_init_non_exec {
            ranges.push((ov.base, ov.base + ov.bytes.len() as u64));
        }
    }
    ranges.sort_by_key(|r| r.0);
    let mut merged: Vec<(u64, u64)> = Vec::new();
    for (start, end) in ranges {
        if let Some(prev) = merged.last_mut() {
            if start <= prev.1 {
                if end > prev.1 {
                    prev.1 = end;
                }
                continue;
            }
        }
        merged.push((start, end));
    }

    let total_scan_bytes: usize = merged.iter().map(|(s, e)| (e - s) as usize).sum();
    let mut pointer_count = 0usize;
    let mut pointer_slots_examined = 0usize;
    let mut scan_bytes_examined = 0usize;
    let mut validation_items = 0usize;
    let mut truncated = false;
    let mut candidates: Vec<MethodTable> = Vec::new();

    'scan: for &(r_start, r_end) in &merged {
        let mut address = (r_start + 7) & !7;
        while address + 8 <= r_end {
            if !budget.consume_work(8) {
                truncated = true;
                break 'scan;
            }
            if let Some(val_slice) = image.read_fast(address, 8) {
                let value = read_u64(val_slice, 0).unwrap();
                if value != 0 {
                    pointer_count += 1;
                }
            }
            pointer_slots_examined += 1;
            scan_bytes_examined += 8;

            if address >= image.image_base + 8 {
                let cand_addr = address - 8;
                if let Some(hdr) = image.read_fast(cand_addr, 24) {
                    let flags = read_u32(hdr, 0).unwrap();
                    let elem_type = (flags & 0x7c00_0000) >> 26;
                    let base_size = read_u32(hdr, 4).unwrap();
                    let related = read_u64(hdr, 8).unwrap();
                    let plausible = (elem_type == 0x14 || elem_type == 0x15)
                        && base_size >= 16
                        && base_size <= 0x1000_0000
                        && (related == 0 || image.read_fast(related, 24).is_some());
                    if plausible {
                        let slots_c = read_u16(hdr, 16).unwrap() as usize;
                        let ifaces_c = read_u16(hdr, 18).unwrap() as usize;
                        let item_count = slots_c + ifaces_c;
                        if !budget.consume_work(item_count * 8) {
                            truncated = true;
                            break 'scan;
                        }
                        validation_items += item_count;
                        if let Some(cand) = parse_method_table(image, cand_addr, item_count, budget) {
                            candidates.push(cand);
                        }
                    }
                }
            }
            address += 8;
        }
    }

    let mut object_root: isize = -1;
    let mut object_count = 0usize;
    for (idx, cand) in candidates.iter().enumerate() {
        if cand.flags != 0x5000_0000
            || cand.base_size != 0x18
            || cand.related != 0
            || cand.slots_count != 3
            || cand.interfaces_count != 0
        {
            continue;
        }
        if !budget.consume_work(32) {
            truncated = true;
            break;
        }
        if let Some(vtable) = image.read_fast(cand.address + 24, 32) {
            let s0 = read_u64(vtable, 0).unwrap();
            let s1 = read_u64(vtable, 8).unwrap();
            let s2 = read_u64(vtable, 16).unwrap();
            let s3 = read_u64(vtable, 24).unwrap();
            if image.is_executable(s0, budget)
                && image.is_executable(s1, budget)
                && image.is_executable(s2, budget)
                && !image.is_executable(s3, budget)
            {
                object_root = idx as isize;
                object_count += 1;
            }
        }
    }

    let mut included_count = 0usize;
    if object_count == 1 && object_root >= 0 && !truncated {
        let root_idx = object_root as usize;
        let mut related_map: HashMap<u64, Vec<usize>> = HashMap::with_capacity(candidates.len());
        let mut addr_map: HashMap<u64, usize> = HashMap::with_capacity(candidates.len());
        for (i, c) in candidates.iter().enumerate() {
            addr_map.insert(c.address, i);
            if c.related != 0 {
                related_map.entry(c.related).or_default().push(i);
            }
        }
        candidates[root_idx].included = true;
        included_count = 1;
        let mut queue: VecDeque<usize> = VecDeque::new();
        queue.push_back(root_idx);
        while let Some(base_idx) = queue.pop_front() {
            let base = candidates[base_idx];
            if let Some(children) = related_map.get(&base.address) {
                for &child_idx in children {
                    if !candidates[child_idx].included {
                        candidates[child_idx].included = true;
                        included_count += 1;
                        queue.push_back(child_idx);
                    }
                }
            }
            for i in 0..(base.interfaces_count as usize) {
                let ptr_addr = base.address + 24 + ((base.slots_count as usize + i) * 8) as u64;
                if let Some(raw) = image.read_fast(ptr_addr, 8) {
                    let iface_addr = read_u64(raw, 0).unwrap();
                    if let Some(&iface_idx) = addr_map.get(&iface_addr) {
                        if !candidates[iface_idx].included {
                            candidates[iface_idx].included = true;
                            included_count += 1;
                            queue.push_back(iface_idx);
                        }
                    }
                }
            }
        }
    }

    DiscoveredTables {
        tables: candidates,
        included_count,
        pointer_count,
        pointer_slots_examined,
        scan_bytes_examined,
        scan_bytes_omitted: total_scan_bytes.saturating_sub(scan_bytes_examined),
        validation_items_examined: validation_items,
        truncated,
    }
}

#[derive(Serialize)]
struct TypeRow {
    address: String,
    #[serde(rename = "type")]
    type_name: Option<String>,
}

#[derive(Serialize)]
struct FrozenStringRow {
    address: String,
    value: String,
}

#[derive(Serialize)]
struct OverlayInfo {
    address: String,
    size_bytes: usize,
    sha256: String,
}

#[derive(Serialize)]
struct CoverageInfo {
    pointer_candidates_examined: usize,
    pointer_slots_examined: usize,
    scan_bytes_examined: usize,
    scan_bytes_omitted: usize,
    rtr_signature_scan_bytes_examined: usize,
    rtr_signature_scan_bytes_omitted: usize,
    method_table_validation_items_examined: usize,
    work_units_examined: usize,
    work_budget_units: usize,
    source_byte_budget_bytes: usize,
    working_memory_budget_bytes: usize,
    working_memory_bytes_peak: usize,
    #[serde(skip_serializing_if = "Option::is_none")]
    truncation_reason: Option<&'static str>,
    method_tables_recovered: usize,
    frozen_string_candidates: usize,
    frozen_scan_bytes_examined: usize,
    frozen_string_data_bytes_examined: usize,
    frozen_scan_bytes_omitted: usize,
    basis: &'static str,
}

#[derive(Serialize)]
struct SummaryReport {
    format: &'static str,
    status: &'static str,
    reason: Option<String>,
    analysis_artifact_sha256: String,
    analysis_mode: &'static str,
    header_address: Option<String>,
    discovery: Option<&'static str>,
    format_major: Option<u16>,
    format_minor: Option<u16>,
    method_tables: usize,
    types: Vec<TypeRow>,
    frozen_strings: Vec<FrozenStringRow>,
    truncated: bool,
    types_omitted: usize,
    frozen_strings_omitted: usize,
    output_budget_bytes: usize,
    derived_overlay: Option<OverlayInfo>,
    derived_memory: Option<serde_json::Value>,
    coverage: CoverageInfo,
    diagnostics: Vec<String>,
    limitations: Vec<&'static str>,
}

#[inline]
fn hex_u64(v: u64) -> String {
    format!("0x{v:x}")
}

fn json_utf16_bytes(slice: &[u8], code_units: usize) -> usize {
    let mut total = 2usize;
    let mut i = 0usize;
    while i < code_units {
        let val = u16::from_le_bytes([slice[i * 2], slice[i * 2 + 1]]);
        if val == 0x22 || val == 0x5c {
            total += 2;
        } else if val < 0x20 {
            total += if matches!(val, 8 | 9 | 10 | 12 | 13) { 2 } else { 6 };
        } else if (0xd800..=0xdbff).contains(&val) {
            let next = if i + 1 < code_units {
                u16::from_le_bytes([slice[(i + 1) * 2], slice[(i + 1) * 2 + 1]])
            } else {
                0
            };
            if (0xdc00..=0xdfff).contains(&next) {
                total += 4;
                i += 1;
            } else {
                total += 6;
            }
        } else if (0xdc00..=0xdfff).contains(&val) {
            total += 6;
        } else if val <= 0x7f {
            total += 1;
        } else if val <= 0x7ff {
            total += 2;
        } else {
            total += 3;
        }
        i += 1;
    }
    total
}

pub fn analyze_native_aot_pe_fast(
    bytes: &[u8],
    expected_sha256: &str,
    max_summary_bytes: usize,
    loaded_image_base: Option<&str>,
    source_bytes_limit: usize,
    work_units_limit: usize,
    working_memory_limit: usize,
) -> Result<String, String> {
    if bytes.len() > source_bytes_limit {
        return Ok("{\"fallback\":\"over_capacity\"}".to_string());
    }
    let mut hasher = Sha256::new();
    hasher.update(bytes);
    let sha256 = hex_lower(&hasher.finalize());
    if sha256 != expected_sha256 {
        return Err("NativeAOT snapshot digest does not match the admitted artifact identity".into());
    }

    let mut image = match PeImage::parse(bytes) {
        Ok(img) => img,
        Err(_) => return Ok("{\"fallback\":\"js\"}".to_string()),
    };

    if let Some(base_str) = loaded_image_base {
        let parsed = if let Some(h) = base_str.strip_prefix("0x").or_else(|| base_str.strip_prefix("0X")) {
            u64::from_str_radix(h, 16).ok()
        } else {
            base_str.parse::<u64>().ok()
        };
        if parsed != Some(image.image_base) {
            return Ok("{\"fallback\":\"js\"}".to_string());
        }
    }

    let mut budget = Budget::new(work_units_limit, working_memory_limit);
    let (dir_opt, matches, rtr_examined, rtr_omitted, rtr_trunc) = find_directory(&image, &mut budget);
    if rtr_trunc || dir_opt.is_none() || matches != 1 {
        return Ok("{\"fallback\":\"js\"}".to_string());
    }
    let dir = dir_opt.unwrap();
    if dir.major != 9 || dir.minor != 1 {
        return Ok("{\"fallback\":\"js\"}".to_string());
    }
    let dehydrated_list: Vec<RtrRow> = dir.sections.iter().copied().filter(|s| s.rtype == DEHYDRATED_DATA).collect();
    if dehydrated_list.len() != 1 {
        return Ok("{\"fallback\":\"js\"}".to_string());
    }

    let (overlay, hydration_err) = match hydrate(&mut image, dehydrated_list[0], &mut budget) {
        Ok(ov) => (Some(ov), None),
        Err(e) => (None, Some(e)),
    };

    let discovered = discover_tables(&image, overlay.as_ref(), &mut budget);
    let frozen = dir.sections.iter().copied().find(|s| s.rtype == FROZEN_OBJECT_REGION);

    let addr_to_idx: HashMap<u64, usize> = discovered
        .tables
        .iter()
        .enumerate()
        .map(|(i, t)| (t.address, i))
        .collect();

    let is_recovered_string_table = |addr: u64| -> bool {
        if let Some(&idx) = addr_to_idx.get(&addr) {
            let t = discovered.tables[idx];
            if !t.included || ((t.flags & 0x7c00_0000) >> 26) != 0x14 || t.base_size != 0x16 || t.related == 0 {
                return false;
            }
            if let Some(&ridx) = addr_to_idx.get(&t.related) {
                return discovered.tables[ridx].included;
            }
        }
        false
    };

    let frozen_first = frozen.map(|f| (f.start + 7) & !7).unwrap_or(0);
    let frozen_cand_bound = match frozen {
        Some(f) if f.end >= frozen_first + 14 => ((f.end - 14 - frozen_first) / 8 + 1) as usize,
        _ => 0,
    };

    let recovery_reason = if discovered.truncated && discovered.included_count == 0 {
        Some("RTR 9.1 was found, but method-table discovery reached its resource budget before determining whether a unique System.Object root exists.".to_string())
    } else if discovered.included_count == 0 {
        Some("RTR 9.1 was found, but no unique System.Object method-table root could be recovered from the fully examined image pointers.".to_string())
    } else {
        hydration_err.clone()
    };

    let mut report_limitations = vec![
        "Only x64 PE32+ with RTR 9.1 is supported.",
        "No Ghidra database types, labels, functions, or bytes are created or changed.",
        "Names are address identities; original managed type names are unavailable.",
        "Metadata rows omitted to fit the NativeAOT report-byte budget are counted explicitly.",
        "Parser work, parser-owned typed buffers, NativeAOT report JSON, and MCP delivery have separate byte budgets; incomplete scans report examined and unexamined coverage.",
    ];
    if frozen.is_none() {
        report_limitations.push("The RTR directory has no FROZEN_OBJECT_REGION section.");
    }

    let skeleton = SummaryReport {
        format: "dotnet-nativeaot",
        status: "complete",
        reason: recovery_reason.clone(),
        analysis_artifact_sha256: sha256.clone(),
        analysis_mode: "read-only-derived-overlay",
        header_address: Some(hex_u64(dir.address)),
        discovery: Some("signature-heuristic"),
        format_major: Some(dir.major),
        format_minor: Some(dir.minor),
        method_tables: discovered.included_count,
        types: Vec::new(),
        frozen_strings: Vec::new(),
        truncated: true,
        types_omitted: discovered.included_count,
        frozen_strings_omitted: frozen_cand_bound,
        output_budget_bytes: max_summary_bytes,
        derived_overlay: overlay.as_ref().map(|ov| OverlayInfo {
            address: hex_u64(ov.base),
            size_bytes: ov.bytes.len(),
            sha256: ov.sha256.clone(),
        }),
        derived_memory: None,
        coverage: CoverageInfo {
            pointer_candidates_examined: discovered.pointer_count,
            pointer_slots_examined: discovered.pointer_slots_examined,
            scan_bytes_examined: discovered.scan_bytes_examined,
            scan_bytes_omitted: discovered.scan_bytes_omitted,
            rtr_signature_scan_bytes_examined: rtr_examined,
            rtr_signature_scan_bytes_omitted: rtr_omitted,
            method_table_validation_items_examined: discovered.validation_items_examined,
            work_units_examined: work_units_limit,
            work_budget_units: work_units_limit,
            source_byte_budget_bytes: source_bytes_limit,
            working_memory_budget_bytes: working_memory_limit,
            working_memory_bytes_peak: working_memory_limit,
            truncation_reason: Some("response-budget"),
            method_tables_recovered: discovered.included_count,
            frozen_string_candidates: 0,
            frozen_scan_bytes_examined: frozen_cand_bound * 8,
            frozen_string_data_bytes_examined: frozen.map(|f| (f.end - f.start) as usize).unwrap_or(0),
            frozen_scan_bytes_omitted: frozen_cand_bound * 8,
            basis: if overlay.is_none() {
                "raw-image-pointer-scan"
            } else {
                "raw-image-and-rehydrated-pointer-scan"
            },
        },
        diagnostics: hydration_err
            .as_ref()
            .map(|e| vec![format!("Read-only hydration stopped: {e}")])
            .unwrap_or_default(),
        limitations: report_limitations.clone(),
    };

    let skel_bytes = serde_json::to_string(&skeleton).map_err(|e| e.to_string())?.len();
    if skel_bytes > max_summary_bytes {
        return Err("NativeAOT metadata summary exceeds its report-byte budget".into());
    }
    let mut remaining_bytes = max_summary_bytes - skel_bytes;

    let mut types = Vec::new();
    let mut types_omitted = 0usize;
    for t in &discovered.tables {
        if !t.included {
            continue;
        }
        let addr_hex = hex_u64(t.address);
        let row_bytes = 25 + addr_hex.len() + if types.is_empty() { 0 } else { 1 };
        if row_bytes > remaining_bytes {
            types_omitted += 1;
            continue;
        }
        remaining_bytes -= row_bytes;
        types.push(TypeRow {
            address: addr_hex,
            type_name: None,
        });
    }

    let mut frozen_strings = Vec::new();
    let mut frozen_candidates = 0usize;
    let mut frozen_strings_omitted = 0usize;
    let mut frozen_scan_bytes_examined = 0usize;
    let mut frozen_string_data_bytes_examined = 0usize;
    let mut frozen_scan_truncated = false;

    if let Some(f) = frozen {
        let mut address = frozen_first;
        while address + 14 <= f.end {
            if !budget.consume_work(8) {
                frozen_scan_truncated = true;
                break;
            }
            frozen_scan_bytes_examined += 8;
            let Some(tbl_raw) = image.read_fast(address, 8) else {
                address += 8;
                continue;
            };
            let tbl_addr = read_u64(tbl_raw, 0).unwrap();
            if !is_recovered_string_table(tbl_addr) {
                address += 8;
                continue;
            }
            frozen_candidates += 1;
            let Some(len_raw) = image.read_fast(address + 8, 4) else {
                address += 8;
                continue;
            };
            let length = read_u32(len_raw, 0).unwrap() as usize;
            if address + 14 + (length as u64) * 2 > f.end {
                address += 8;
                continue;
            }
            let str_bytes = length * 2 + 2;
            if !budget.consume_work(str_bytes) {
                frozen_scan_truncated = true;
                break;
            }
            frozen_string_data_bytes_examined += str_bytes;
            let Some(raw) = image.read_fast(address + 12, str_bytes) else {
                address += 8;
                continue;
            };
            if u16::from_le_bytes([raw[length * 2], raw[length * 2 + 1]]) != 0 {
                address += 8;
                continue;
            }
            if !budget.consume_work(str_bytes) {
                frozen_scan_truncated = true;
                break;
            }
            let addr_hex = hex_u64(address);
            let row_prefix = 24 + addr_hex.len(); // {"address":"...","value":""}
            let row_bytes = row_prefix - 2 + json_utf16_bytes(raw, length) + if frozen_strings.is_empty() { 0 } else { 1 };
            if row_bytes > remaining_bytes {
                frozen_strings_omitted += 1;
                address += 8;
                continue;
            }
            let u16_iter = raw[..length * 2]
                .chunks_exact(2)
                .map(|c| u16::from_le_bytes([c[0], c[1]]));
            let decoded: String = std::char::decode_utf16(u16_iter)
                .map(|r| r.unwrap_or('\u{FFFD}'))
                .collect();
            remaining_bytes -= row_bytes;
            frozen_strings.push(FrozenStringRow {
                address: addr_hex,
                value: decoded,
            });
            address += 8;
        }
    }

    let truncated = discovered.truncated || frozen_scan_truncated || types_omitted > 0 || frozen_strings_omitted > 0;
    let truncation_reason = budget.truncation_reason.or_else(|| {
        if types_omitted > 0 || frozen_strings_omitted > 0 {
            Some("response-budget")
        } else {
            None
        }
    });

    let summary = SummaryReport {
        format: "dotnet-nativeaot",
        status: if truncated || hydration_err.is_some() || discovered.included_count == 0 {
            "partial"
        } else {
            "complete"
        },
        reason: recovery_reason,
        analysis_artifact_sha256: sha256,
        analysis_mode: "read-only-derived-overlay",
        header_address: Some(hex_u64(dir.address)),
        discovery: Some("signature-heuristic"),
        format_major: Some(dir.major),
        format_minor: Some(dir.minor),
        method_tables: discovered.included_count,
        types,
        frozen_strings,
        truncated,
        types_omitted,
        frozen_strings_omitted,
        output_budget_bytes: max_summary_bytes,
        derived_overlay: overlay.as_ref().map(|ov| OverlayInfo {
            address: hex_u64(ov.base),
            size_bytes: ov.bytes.len(),
            sha256: ov.sha256.clone(),
        }),
        derived_memory: None,
        coverage: CoverageInfo {
            pointer_candidates_examined: discovered.pointer_count,
            pointer_slots_examined: discovered.pointer_slots_examined,
            scan_bytes_examined: discovered.scan_bytes_examined,
            scan_bytes_omitted: discovered.scan_bytes_omitted,
            rtr_signature_scan_bytes_examined: rtr_examined,
            rtr_signature_scan_bytes_omitted: rtr_omitted,
            method_table_validation_items_examined: discovered.validation_items_examined,
            work_units_examined: budget.work_units,
            work_budget_units: budget.work_limit,
            source_byte_budget_bytes: source_bytes_limit,
            working_memory_budget_bytes: working_memory_limit,
            working_memory_bytes_peak: budget.working_mem_peak,
            truncation_reason,
            method_tables_recovered: discovered.included_count,
            frozen_string_candidates: frozen_candidates,
            frozen_scan_bytes_examined,
            frozen_string_data_bytes_examined,
            frozen_scan_bytes_omitted: (frozen_cand_bound * 8).saturating_sub(frozen_scan_bytes_examined),
            basis: if overlay.is_none() {
                "raw-image-pointer-scan"
            } else {
                "raw-image-and-rehydrated-pointer-scan"
            },
        },
        diagnostics: hydration_err
            .map(|e| vec![format!("Read-only hydration stopped: {e}")])
            .unwrap_or_default(),
        limitations: report_limitations,
    };

    serde_json::to_string(&summary).map_err(|e| e.to_string())
}
