//! Streaming single-pass DXF preflight scanner, sanitizer, and entity extractor.
//!
//! Operates in O(1) RAM using `BufReader`/`BufWriter` for giant (>14 MB) CAD DXF files
//! with exact parity to `cyelec.ingest.dxf_sanitize` and `cyelec.text_clean`.

use encoding_rs::{Encoding, GB18030, WINDOWS_1250, WINDOWS_1251, WINDOWS_1252, WINDOWS_1253, WINDOWS_1254};
use sha2::{Digest, Sha256};
use std::fs::File;
use std::io::{BufRead, BufReader, BufWriter, Read, Write};
use std::path::Path;

const STREAM_BYPASS_SIZE_BYTES: u64 = 14_000_000;
const PREFLIGHT_CHUNK_BYTES: usize = 262_144;
const HEADER_BUF_LIMIT: usize = 16_387; // 16_384 + 3-byte UTF-8 BOM
const BINARY_DXF_MAGIC: &[u8] = b"AutoCAD Binary DXF";
const UTF8_BOM: &[u8] = b"\xef\xbb\xbf";

const DXF_CODEPAGE_MAP: &[(&[u8], &str)] = &[
    (b"ANSI_936", "gb18030"),
    (b"ANSI_1253", "cp1253"),
    (b"ANSI_1251", "cp1251"),
    (b"ANSI_1254", "cp1254"),
    (b"ANSI_1250", "cp1250"),
    (b"ANSI_1252", "cp1252"),
];

const UTF8_ACADVER_TOKENS: &[&[u8]] = &[b"AC1021", b"AC1024", b"AC1027", b"AC1032"];

const TRACKED_STREAM_ENTITIES: &[&str] = &[
    "LINE",
    "LWPOLYLINE",
    "POLYLINE",
    "VERTEX",
    "SEQEND",
    "ARC",
    "CIRCLE",
    "TEXT",
    "MTEXT",
    "SPLINE",
    "INSERT",
];

/// Exact single-pass preflight metadata matching Python `_DxfPreflight`.
#[derive(Debug, Clone)]
pub struct DxfPreflight {
    pub sha256_hex: String,
    pub file_size: u64,
    pub is_binary: bool,
    pub is_ascii: bool,
    pub had_bom: bool,
    pub header_codepage: Option<String>,
    pub header_is_utf8_ver: bool,
    pub nobom_codepage: Option<String>,
    pub nobom_is_utf8_ver: bool,
    pub is_gbk: bool,
    pub is_valid_utf8: bool,
    pub can_decode_legacy_codepage: bool,
    pub has_cp1253_greek_run: bool,
    pub has_entities_section: bool,
    pub raw_proxy_count: usize,
}

#[inline]
fn is_cp1253_core_alpha(b: u8) -> bool {
    (0xC1..0xD2).contains(&b)
        || (0xD3..0xDA).contains(&b)
        || (0xE1..0xF2).contains(&b)
        || (0xF3..0xFA).contains(&b)
}

#[inline]
fn is_cp1253_ext_alpha(b: u8) -> bool {
    is_cp1253_core_alpha(b)
        || matches!(b, 0xA2 | 0xB8 | 0xB9 | 0xBA | 0xBC | 0xBE | 0xBF | 0xC0)
        || (0xDA..0xE1).contains(&b)
        || (0xFA..0xFF).contains(&b)
}

fn contains_bytes(haystack: &[u8], needle: &[u8]) -> bool {
    if needle.is_empty() {
        return true;
    }
    haystack.windows(needle.len()).any(|w| w == needle)
}

fn detect_dxf_header_encoding(raw: &[u8]) -> (Option<String>, bool) {
    let header = &raw[..raw.len().min(16_384)];
    let mut codepage = None;
    for &(tok, enc) in DXF_CODEPAGE_MAP {
        if contains_bytes(header, tok) {
            codepage = Some(enc.to_string());
            break;
        }
    }
    let is_utf8_ver = UTF8_ACADVER_TOKENS
        .iter()
        .any(|tok| contains_bytes(header, tok));
    (codepage, is_utf8_ver)
}

fn encoding_for_name(name: &str) -> Option<&'static Encoding> {
    match name {
        "gb18030" => Some(GB18030),
        "cp1253" => Some(WINDOWS_1253),
        "cp1251" => Some(WINDOWS_1251),
        "cp1254" => Some(WINDOWS_1254),
        "cp1250" => Some(WINDOWS_1250),
        "cp1252" => Some(WINDOWS_1252),
        _ => None,
    }
}

fn is_legacy_whole_file_codepage(cp: &str) -> bool {
    matches!(cp, "gb18030" | "cp1253" | "cp1251" | "cp1254" | "cp1250")
}

/// Incremental strict UTF-8 validator across arbitrary byte chunk boundaries.
struct Utf8StreamValidator {
    pending: [u8; 4],
    pending_len: usize,
    valid: bool,
}

impl Utf8StreamValidator {
    fn new() -> Self {
        Self {
            pending: [0; 4],
            pending_len: 0,
            valid: true,
        }
    }

    fn feed(&mut self, chunk: &[u8]) {
        if !self.valid || chunk.is_empty() {
            return;
        }
        if self.pending_len == 0 && chunk.is_ascii() {
            return;
        }
        let mut idx = 0usize;
        if self.pending_len > 0 {
            while self.pending_len < 4 && idx < chunk.len() {
                self.pending[self.pending_len] = chunk[idx];
                self.pending_len += 1;
                idx += 1;
                match std::str::from_utf8(&self.pending[..self.pending_len]) {
                    Ok(_) => {
                        self.pending_len = 0;
                        break;
                    }
                    Err(e) => {
                        if e.error_len().is_some() {
                            self.valid = false;
                            return;
                        }
                    }
                }
            }
            if self.pending_len > 0 {
                // Still incomplete at end of chunk
                return;
            }
        }
        let rest = &chunk[idx..];
        match std::str::from_utf8(rest) {
            Ok(_) => {}
            Err(e) => {
                if e.error_len().is_some() {
                    self.valid = false;
                } else {
                    let tail = &rest[e.valid_up_to()..];
                    self.pending[..tail.len()].copy_from_slice(tail);
                    self.pending_len = tail.len();
                }
            }
        }
    }

    fn finish(&mut self) -> bool {
        if self.pending_len > 0 {
            self.valid = false;
        }
        self.valid
    }
}

fn advance_cp1253_state(
    chunk: &[u8],
    mut run_len: usize,
    mut run_core: usize,
    mut run_valid: bool,
) -> (bool, usize, usize, bool) {
    if chunk.is_empty() {
        return (false, run_len, run_core, run_valid);
    }
    if chunk.is_ascii() {
        if run_len >= 3 && run_valid && run_core >= 2 {
            return (true, 0, 0, true);
        }
        return (false, 0, 0, true);
    }
    for &b in chunk {
        if b >= 0x80 {
            run_len += 1;
            if run_valid {
                if !is_cp1253_ext_alpha(b) {
                    run_valid = false;
                } else if is_cp1253_core_alpha(b) {
                    run_core += 1;
                }
            }
        } else if run_len > 0 {
            if run_valid && run_len >= 3 && run_core >= 2 {
                return (true, 0, 0, true);
            }
            run_len = 0;
            run_core = 0;
            run_valid = true;
        }
    }
    (false, run_len, run_core, run_valid)
}

/// Match `(?:\r?\n)ENTITIES(?:\r?\n)` with exact newline boundary requirements.
fn has_entities_marker(buf: &[u8]) -> bool {
    const NEEDLE: &[u8] = b"ENTITIES";
    let mut pos = 0usize;
    while pos + NEEDLE.len() <= buf.len() {
        if let Some(rel) = buf[pos..].windows(NEEDLE.len()).position(|w| w == NEEDLE) {
            let start = pos + rel;
            let end = start + NEEDLE.len();
            let has_lead = start > 0 && buf[start - 1] == b'\n';
            let has_trail = (end < buf.len() && buf[end] == b'\n')
                || (end + 1 < buf.len() && buf[end] == b'\r' && buf[end + 1] == b'\n');
            if has_lead && has_trail {
                return true;
            }
            pos = start + 1;
        } else {
            break;
        }
    }
    false
}

/// Count occurrences of `(?:\r?\n)ACAD_PROXY_ENTITY(?:\r?\n)` with boundary carry.
fn count_proxy_entities(buf: &[u8]) -> (usize, usize) {
    const NEEDLE: &[u8] = b"ACAD_PROXY_ENTITY";
    let mut count = 0usize;
    let mut pos = 0usize;
    let mut last_consumed = 0usize;
    while pos + NEEDLE.len() <= buf.len() {
        if let Some(rel) = buf[pos..].windows(NEEDLE.len()).position(|w| w == NEEDLE) {
            let start = pos + rel;
            let end = start + NEEDLE.len();
            let has_lead = start > 0 && buf[start - 1] == b'\n';
            let has_trail = (end < buf.len() && buf[end] == b'\n')
                || (end + 1 < buf.len() && buf[end] == b'\r' && buf[end + 1] == b'\n');
            if has_lead && has_trail {
                count += 1;
                let after = if buf[end] == b'\r' { end + 2 } else { end + 1 };
                last_consumed = after;
                pos = end; // Allow back-to-back matches sharing newline
            } else {
                pos = start + 1;
            }
        } else {
            break;
        }
    }
    (count, last_consumed)
}

fn check_legacy_strict(enc: &'static Encoding, bytes: &[u8], decoder: &mut encoding_rs::Decoder, dst: &mut String, last: bool) -> bool {
    let _ = enc;
    if !last && bytes.is_ascii() {
        return true;
    }
    dst.clear();
    let needed = decoder.max_utf8_buffer_length(bytes.len()).unwrap_or(bytes.len() * 4 + 16);
    if dst.capacity() < needed {
        dst.reserve(needed - dst.capacity());
    }
    let (_, _, had_errors) = decoder.decode_to_string(bytes, dst, last);
    !had_errors
}

/// Single-pass streaming preflight scan of a DXF file matching `dxf_sanitize._scan_dxf_preflight`.
pub fn preflight_scan_dxf(path: &Path, compute_sha256: bool) -> Result<DxfPreflight, String> {
    let file = File::open(path).map_err(|e| format!("failed to open DXF '{}': {e}", path.display()))?;
    let mut reader = BufReader::with_capacity(PREFLIGHT_CHUNK_BYTES, file);
    let mut hasher = if compute_sha256 {
        Some(Sha256::new())
    } else {
        None
    };

    let mut file_size: u64 = 0;
    let mut is_ascii = true;
    let mut utf8_val = Utf8StreamValidator::new();

    let mut header_buf: Vec<u8> = Vec::with_capacity(HEADER_BUF_LIMIT);
    let mut header_ready = false;
    let mut is_binary = false;
    let mut had_bom = false;
    let mut hdr_cp: Option<String> = None;
    let mut hdr_utf8 = false;
    let mut nobom_cp: Option<String> = None;
    let mut nobom_utf8 = false;
    let mut is_gbk = false;

    let mut cp_enc: Option<&'static Encoding> = None;
    let mut cp_dec: Option<encoding_rs::Decoder> = None;
    let mut cp_scratch = String::new();
    let mut can_decode_cp = false;

    let mut track_cp1253 = false;
    let mut has_cp1253 = false;
    let mut run_len = 0usize;
    let mut run_core = 0usize;
    let mut run_valid = true;

    let mut has_entities = false;
    let mut ent_tail: Vec<u8> = Vec::new();
    let mut proxy_count = 0usize;
    let mut proxy_carry: Vec<u8> = Vec::new();
    let mut proxy_overflow = false;

    let mut buf = vec![0u8; PREFLIGHT_CHUNK_BYTES];

    loop {
        let n = reader
            .read(&mut buf)
            .map_err(|e| format!("read error on '{}': {e}", path.display()))?;
        if n == 0 {
            break;
        }
        let chunk = &buf[..n];
        if let Some(h) = hasher.as_mut() {
            h.update(chunk);
        }
        file_size += n as u64;

        if !header_ready {
            let need = HEADER_BUF_LIMIT.saturating_sub(header_buf.len());
            let take = need.min(n);
            header_buf.extend_from_slice(&chunk[..take]);
            let tail_part = &chunk[take..];

            if header_buf.len() == HEADER_BUF_LIMIT {
                is_binary = header_buf.starts_with(BINARY_DXF_MAGIC);
                had_bom = header_buf.starts_with(UTF8_BOM);
                let pre_bom = &header_buf[..header_buf.len().min(16_384)];
                let post_bom = if had_bom {
                    &header_buf[3..header_buf.len().min(HEADER_BUF_LIMIT)]
                } else {
                    pre_bom
                };
                (hdr_cp, hdr_utf8) = detect_dxf_header_encoding(pre_bom);
                (nobom_cp, nobom_utf8) = if had_bom {
                    detect_dxf_header_encoding(post_bom)
                } else {
                    (hdr_cp.clone(), hdr_utf8)
                };
                is_gbk = contains_bytes(pre_bom, b"ANSI_936");
                header_ready = true;

                if !is_binary {
                    if !nobom_utf8 {
                        if let Some(ref cp_name) = nobom_cp {
                            if is_legacy_whole_file_codepage(cp_name) {
                                if let Some(enc) = encoding_for_name(cp_name) {
                                    let mut dec = enc.new_decoder_without_bom_handling();
                                    let init_slice = if had_bom { &header_buf[3..] } else { &header_buf };
                                    can_decode_cp = check_legacy_strict(enc, init_slice, &mut dec, &mut cp_scratch, false);
                                    if can_decode_cp && !tail_part.is_empty() {
                                        can_decode_cp = check_legacy_strict(enc, tail_part, &mut dec, &mut cp_scratch, false);
                                    }
                                    cp_enc = Some(enc);
                                    cp_dec = Some(dec);
                                }
                            }
                        }
                    }
                    if !hdr_utf8
                        && matches!(hdr_cp.as_deref(), None | Some("cp1252"))
                        && file_size <= STREAM_BYPASS_SIZE_BYTES
                    {
                        track_cp1253 = true;
                        (has_cp1253, run_len, run_core, run_valid) =
                            advance_cp1253_state(&header_buf, 0, 0, true);
                        if !has_cp1253 && !tail_part.is_empty() {
                            (has_cp1253, run_len, run_core, run_valid) =
                                advance_cp1253_state(tail_part, run_len, run_core, run_valid);
                        }
                    }
                }
            }
        } else if !is_binary {
            if can_decode_cp {
                if let (Some(enc), Some(dec)) = (cp_enc, cp_dec.as_mut()) {
                    can_decode_cp = check_legacy_strict(enc, chunk, dec, &mut cp_scratch, false);
                }
            }
            if track_cp1253 && !has_cp1253 {
                if file_size > STREAM_BYPASS_SIZE_BYTES {
                    track_cp1253 = false;
                } else {
                    (has_cp1253, run_len, run_core, run_valid) =
                        advance_cp1253_state(chunk, run_len, run_core, run_valid);
                }
            }
        }

        if is_ascii && !chunk.is_ascii() {
            is_ascii = false;
        }
        if utf8_val.valid && !is_binary {
            utf8_val.feed(chunk);
        }

        if !has_entities {
            let mut combined = Vec::with_capacity(ent_tail.len() + chunk.len());
            combined.extend_from_slice(&ent_tail);
            combined.extend_from_slice(chunk);
            if has_entities_marker(&combined) {
                has_entities = true;
                ent_tail.clear();
            } else {
                let keep = combined.len().min(12);
                ent_tail.clear();
                ent_tail.extend_from_slice(&combined[combined.len() - keep..]);
            }
        }

        if !is_binary && !proxy_overflow {
            if file_size > STREAM_BYPASS_SIZE_BYTES {
                proxy_overflow = true;
                proxy_count = 0;
                proxy_carry.clear();
            } else {
                let mut combined = Vec::with_capacity(proxy_carry.len() + chunk.len());
                combined.extend_from_slice(&proxy_carry);
                combined.extend_from_slice(chunk);
                let (c, _) = count_proxy_entities(&combined);
                proxy_count += c;
                let keep = combined.len().min(22);
                proxy_carry.clear();
                proxy_carry.extend_from_slice(&combined[combined.len() - keep..]);
            }
        }
    }

    if !header_ready {
        is_binary = header_buf.starts_with(BINARY_DXF_MAGIC);
        had_bom = header_buf.starts_with(UTF8_BOM);
        let pre_bom = &header_buf[..header_buf.len().min(16_384)];
        let post_bom = if had_bom {
            &header_buf[3..header_buf.len().min(HEADER_BUF_LIMIT)]
        } else {
            pre_bom
        };
        (hdr_cp, hdr_utf8) = detect_dxf_header_encoding(pre_bom);
        (nobom_cp, nobom_utf8) = if had_bom {
            detect_dxf_header_encoding(post_bom)
        } else {
            (hdr_cp.clone(), hdr_utf8)
        };
        is_gbk = contains_bytes(pre_bom, b"ANSI_936");
        if !is_binary {
            if !nobom_utf8 {
                if let Some(ref cp_name) = nobom_cp {
                    if is_legacy_whole_file_codepage(cp_name) {
                        if let Some(enc) = encoding_for_name(cp_name) {
                            let mut dec = enc.new_decoder_without_bom_handling();
                            let init_slice = if had_bom { &header_buf[3..] } else { &header_buf };
                            can_decode_cp = check_legacy_strict(enc, init_slice, &mut dec, &mut cp_scratch, true);
                        }
                    }
                }
            }
            if !hdr_utf8 && matches!(hdr_cp.as_deref(), None | Some("cp1252")) {
                track_cp1253 = true;
                (has_cp1253, run_len, run_core, run_valid) =
                    advance_cp1253_state(&header_buf, 0, 0, true);
            }
        }
    } else if !is_binary && can_decode_cp {
        if let (Some(enc), Some(dec)) = (cp_enc, cp_dec.as_mut()) {
            can_decode_cp = check_legacy_strict(enc, &[], dec, &mut cp_scratch, true);
        }
    }

    if track_cp1253 && !has_cp1253 && run_valid && run_len >= 3 && run_core >= 2 {
        has_cp1253 = true;
    }

    let is_valid_utf8 = !is_binary && utf8_val.finish();
    let sha256_hex = match hasher {
        Some(h) => {
            let digest = h.finalize();
            let mut s = String::with_capacity(64);
            for b in digest {
                use std::fmt::Write as _;
                let _ = write!(&mut s, "{b:02x}");
            }
            s
        }
        None => String::new(),
    };

    Ok(DxfPreflight {
        sha256_hex,
        file_size,
        is_binary,
        is_ascii,
        had_bom,
        header_codepage: hdr_cp,
        header_is_utf8_ver: hdr_utf8,
        nobom_codepage: nobom_cp,
        nobom_is_utf8_ver: nobom_utf8,
        is_gbk,
        is_valid_utf8,
        can_decode_legacy_codepage: can_decode_cp,
        has_cp1253_greek_run: has_cp1253,
        has_entities_section: is_binary || has_entities,
        raw_proxy_count: if proxy_overflow { 0 } else { proxy_count },
    })
}

#[inline]
fn is_dxf_group_code(line: &str) -> bool {
    let trimmed = line.trim();
    if trimmed.is_empty() {
        return false;
    }
    let bytes = trimmed.as_bytes();
    let start = if bytes[0] == b'-' { 1 } else { 0 };
    let digits = &bytes[start..];
    !digits.is_empty() && digits.len() <= 5 && digits.iter().all(|b| b.is_ascii_digit())
}

#[inline]
fn strip_xml_illegal_ctrl(s: &str) -> String {
    if !s.bytes().any(|b| b < 0x20 && b != b'\t' && b != b'\n' && b != b'\r') {
        return s.to_string();
    }
    s.chars()
        .filter(|&c| {
            let u = c as u32;
            !(u < 0x20 && u != 0x09 && u != 0x0A && u != 0x0D)
        })
        .collect()
}

fn decode_line_bytes(
    raw: &[u8],
    whole_file_enc: Option<&'static Encoding>,
    reencoded: &mut bool,
) -> String {
    if raw.is_ascii() {
        let s = std::str::from_utf8(raw).unwrap_or("");
        let clean = strip_xml_illegal_ctrl(s);
        if clean.len() != s.len() {
            *reencoded = true;
        }
        return clean;
    }
    if let Some(enc) = whole_file_enc {
        let (cow, _, _) = enc.decode(raw);
        *reencoded = true;
        return strip_xml_illegal_ctrl(&cow);
    }
    if let Ok(s) = std::str::from_utf8(raw) {
        let clean = strip_xml_illegal_ctrl(s);
        if clean.len() != s.len() {
            *reencoded = true;
        }
        return clean;
    }
    // Mixed non-UTF-8 fallback: detect CP1253 Greek run else CP1252
    *reencoded = true;
    let (has_greek, rl, rc, rv) = advance_cp1253_state(raw, 0, 0, true);
    let is_greek = has_greek || (rv && rl >= 3 && rc >= 2);
    let enc = if is_greek { WINDOWS_1253 } else { WINDOWS_1252 };
    let (cow, _, _) = enc.decode(raw);
    strip_xml_illegal_ctrl(&cow)
}

fn choose_whole_file_encoding(pf: &DxfPreflight) -> Option<&'static Encoding> {
    if pf.is_valid_utf8 {
        return None;
    }
    if !pf.nobom_is_utf8_ver && pf.can_decode_legacy_codepage {
        if let Some(ref cp) = pf.nobom_codepage {
            return encoding_for_name(cp);
        }
    }
    if pf.has_cp1253_greek_run {
        return Some(WINDOWS_1253);
    }
    None
}

/// Stream-sanitize `src_path` into `dst_path` in O(1) RAM.
/// Returns `Ok(true)` if the file was modified/reencoded/repaired, `Ok(false)` otherwise.
pub fn sanitize_dxf_file(src_path: &Path, dst_path: &Path) -> Result<bool, String> {
    let pf = preflight_scan_dxf(src_path, false)?;
    if pf.is_binary {
        return Ok(false);
    }

    let whole_enc = choose_whole_file_encoding(&pf);
    let mut reencoded = pf.had_bom || whole_enc.is_some();

    let in_file =
        File::open(src_path).map_err(|e| format!("failed to open '{}': {e}", src_path.display()))?;
    let mut reader = BufReader::with_capacity(PREFLIGHT_CHUNK_BYTES, in_file);
    let out_file = File::create(dst_path)
        .map_err(|e| format!("failed to create '{}': {e}", dst_path.display()))?;
    let mut writer = BufWriter::with_capacity(PREFLIGHT_CHUNK_BYTES, out_file);

    let mut pending_line: Option<String> = None;
    let mut expect_code = true;
    let mut repaired_newlines = false;
    let mut saw_input = false;
    let mut emitted_count: usize = 0;
    let mut last2 = String::new();
    let mut last1 = String::new();

    let mut emit = |line: String, w: &mut BufWriter<File>| -> Result<(), String> {
        w.write_all(line.as_bytes())
            .and_then(|_| w.write_all(b"\n"))
            .map_err(|e| format!("write error: {e}"))?;
        last2 = std::mem::replace(&mut last1, line);
        emitted_count += 1;
        Ok(())
    };

    let mut raw_line = Vec::with_capacity(256);
    let mut clean_buf = Vec::with_capacity(256);
    let mut first_line = true;
    loop {
        raw_line.clear();
        let n = reader
            .read_until(b'\n', &mut raw_line)
            .map_err(|e| format!("read error: {e}"))?;
        if n == 0 {
            break;
        }
        let mut slice = raw_line.as_slice();
        if first_line {
            first_line = false;
            if slice.starts_with(UTF8_BOM) {
                slice = &slice[3..];
                reencoded = true;
            }
        }
        if slice
            .iter()
            .any(|&b| b < 0x20 && b != b'\t' && b != b'\n' && b != b'\r')
        {
            clean_buf.clear();
            clean_buf.extend(
                slice
                    .iter()
                    .copied()
                    .filter(|&b| !(b < 0x20 && b != b'\t' && b != b'\n' && b != b'\r')),
            );
            reencoded = true;
            slice = clean_buf.as_slice();
        }
        if slice.ends_with(b"\n") {
            slice = &slice[..slice.len() - 1];
        }
        if slice.ends_with(b"\r") {
            slice = &slice[..slice.len() - 1];
        }

        // Handle bare '\r' line breaks inside a chunk
        for sub in slice.split(|&b| b == b'\r') {
            saw_input = true;
            let line = decode_line_bytes(sub, whole_enc, &mut reencoded);
            if expect_code {
                if is_dxf_group_code(&line) {
                    if let Some(prev) = pending_line.take() {
                        emit(prev, &mut writer)?;
                    }
                    pending_line = Some(line);
                    expect_code = false;
                } else if let Some(ref mut prev) = pending_line {
                    prev.push_str("\\P");
                    prev.push_str(&line);
                    repaired_newlines = true;
                } else {
                    pending_line = Some(line);
                }
            } else {
                if let Some(prev) = pending_line.take() {
                    emit(prev, &mut writer)?;
                }
                pending_line = Some(line);
                expect_code = true;
            }
        }
    }

    if !saw_input {
        return Ok(false);
    }

    if !expect_code {
        repaired_newlines = true;
    } else if let Some(prev) = pending_line.take() {
        emit(prev, &mut writer)?;
    }
    drop(emit);

    let has_eof = emitted_count >= 2 && last1.trim() == "EOF" && last2.trim() == "0";
    let mut appended_eof = false;
    if !has_eof {
        writer
            .write_all(b"0\nEOF\n")
            .map_err(|e| format!("write error: {e}"))?;
        appended_eof = true;
    }

    writer.flush().map_err(|e| format!("flush error: {e}"))?;
    Ok(reencoded || repaired_newlines || appended_eof)
}

/// Streaming DXF entity extractor returning `($INSUNITS, Vec<(entity_type, Vec<(code, value)>)>)`.
/// Exact parity with `dxf_sanitize.extract_clean_dxf_from_entities_section` in O(1) I/O RAM.
#[allow(clippy::type_complexity)]
pub fn stream_extract_entities(
    path: &Path,
) -> Result<(Option<i32>, Vec<(String, Vec<(String, String)>)>), String> {
    let pf = preflight_scan_dxf(path, false)?;
    if pf.is_binary {
        return Ok((None, Vec::new()));
    }
    let whole_enc = choose_whole_file_encoding(&pf);
    let mut dummy_reenc = false;

    let file = File::open(path).map_err(|e| format!("failed to open '{}': {e}", path.display()))?;
    let mut reader = BufReader::with_capacity(PREFLIGHT_CHUNK_BYTES, file);

    // Pull decoded lines sequentially
    let mut raw_buf = Vec::with_capacity(256);
    let mut clean_buf = Vec::with_capacity(256);
    let mut pending_sub: std::collections::VecDeque<String> = std::collections::VecDeque::new();
    let mut first_line = true;

    let mut next_line = || -> Result<Option<String>, String> {
        loop {
            if let Some(s) = pending_sub.pop_front() {
                return Ok(Some(s));
            }
            raw_buf.clear();
            let n = reader
                .read_until(b'\n', &mut raw_buf)
                .map_err(|e| format!("read error: {e}"))?;
            if n == 0 {
                return Ok(None);
            }
            let mut slice = raw_buf.as_slice();
            if first_line {
                first_line = false;
                if slice.starts_with(UTF8_BOM) {
                    slice = &slice[3..];
                }
            }
            if slice
                .iter()
                .any(|&b| b < 0x20 && b != b'\t' && b != b'\n' && b != b'\r')
            {
                clean_buf.clear();
                clean_buf.extend(
                    slice
                        .iter()
                        .copied()
                        .filter(|&b| !(b < 0x20 && b != b'\t' && b != b'\n' && b != b'\r')),
                );
                slice = clean_buf.as_slice();
            }
            if slice.ends_with(b"\n") {
                slice = &slice[..slice.len() - 1];
            }
            if slice.ends_with(b"\r") {
                slice = &slice[..slice.len() - 1];
            }
            for sub in slice.split(|&b| b == b'\r') {
                pending_sub.push_back(decode_line_bytes(sub, whole_enc, &mut dummy_reenc));
            }
        }
    };

    let mut insunits: Option<i32> = None;
    let mut insunits_done = false;
    let mut total_read: usize = 0;
    let mut win: std::collections::VecDeque<String> = std::collections::VecDeque::with_capacity(4);
    let mut ent_win: std::collections::VecDeque<String> =
        std::collections::VecDeque::with_capacity(4);

    let mut pull = |ins_out: &mut Option<i32>,
                    ins_done: &mut bool,
                    tot: &mut usize,
                    w: &mut std::collections::VecDeque<String>|
     -> Result<Option<String>, String> {
        let Some(line) = next_line()? else {
            return Ok(None);
        };
        *tot += 1;
        if !*ins_done {
            if w.len() == 4 {
                w.pop_front();
            }
            w.push_back(line.clone());
            if w.len() == 4 {
                let win_start = *tot - 4;
                if win_start >= 25_000 {
                    *ins_done = true;
                } else if w[0].trim() == "9" && w[1].trim() == "$INSUNITS" {
                    if w[2].trim() == "70" {
                        if let Ok(v) = w[3].trim().parse::<i32>() {
                            *ins_out = Some(v);
                        }
                    }
                    *ins_done = true;
                }
            }
        }
        Ok(Some(line))
    };

    let mut found_entities = false;
    while let Some(line) = pull(&mut insunits, &mut insunits_done, &mut total_read, &mut win)? {
        if ent_win.len() == 4 {
            ent_win.pop_front();
        }
        ent_win.push_back(line);
        if ent_win.len() == 4
            && ent_win[0].trim() == "0"
            && ent_win[1].trim() == "SECTION"
            && ent_win[2].trim() == "2"
            && ent_win[3].trim() == "ENTITIES"
        {
            found_entities = true;
            break;
        }
    }

    if !found_entities {
        return Ok((insunits, Vec::new()));
    }

    let mut entities: Vec<(String, Vec<(String, String)>)> = Vec::new();
    let mut cur_type: Option<String> = None;
    let mut cur_pairs: Vec<(String, String)> = Vec::new();

    let mut cur_line = pull(&mut insunits, &mut insunits_done, &mut total_read, &mut win)?;
    let mut nxt_line = if cur_line.is_some() {
        pull(&mut insunits, &mut insunits_done, &mut total_read, &mut win)?
    } else {
        None
    };

    while let (Some(cl), Some(nl)) = (cur_line, nxt_line) {
        let c = cl.trim();
        if !is_dxf_group_code(c) {
            if let Some(last) = cur_pairs.last_mut() {
                if last.0 == "1" || last.0 == "3" {
                    last.1.push_str("\\P");
                    last.1.push_str(&cl);
                }
            }
            cur_line = Some(nl);
            nxt_line = pull(&mut insunits, &mut insunits_done, &mut total_read, &mut win)?;
            continue;
        }
        let v = nl.trim();
        if c == "0" {
            if let Some(etype) = cur_type.take() {
                if TRACKED_STREAM_ENTITIES.contains(&etype.as_str()) {
                    entities.push((etype, std::mem::take(&mut cur_pairs)));
                } else {
                    cur_pairs.clear();
                }
            }
            if v == "ENDSEC" || v == "EOF" {
                break;
            }
            cur_type = Some(v.to_string());
            cur_pairs.clear();
        } else if let Some(ref etype) = cur_type {
            if TRACKED_STREAM_ENTITIES.contains(&etype.as_str()) {
                cur_pairs.push((c.to_string(), v.to_string()));
            }
        }
        cur_line = pull(&mut insunits, &mut insunits_done, &mut total_read, &mut win)?;
        nxt_line = if cur_line.is_some() {
            pull(&mut insunits, &mut insunits_done, &mut total_read, &mut win)?
        } else {
            None
        };
    }

    if let Some(etype) = cur_type.take() {
        if TRACKED_STREAM_ENTITIES.contains(&etype.as_str()) {
            entities.push((etype, cur_pairs));
        }
    }

    while !insunits_done && total_read < 25_003 {
        if pull(&mut insunits, &mut insunits_done, &mut total_read, &mut win)?.is_none() {
            break;
        }
    }

    Ok((insunits, entities))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;

    #[test]
    fn test_preflight_and_stream_extract() {
        let dir = std::env::temp_dir();
        let path = dir.join("cyelec_dxf_unit_test.dxf");
        let content = "0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1032\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n0\nSECTION\n2\nENTITIES\n0\nLINE\n8\nWALLS\n10\n0.0\n20\n0.0\n11\n4000.0\n21\n0.0\n0\nENDSEC\n0\nEOF\n";
        {
            let mut f = File::create(&path).unwrap();
            f.write_all(content.as_bytes()).unwrap();
        }
        let pf = preflight_scan_dxf(&path, true).unwrap();
        assert_eq!(pf.file_size, content.len() as u64);
        assert!(!pf.is_binary);
        assert!(pf.is_ascii);
        assert!(pf.header_is_utf8_ver);
        assert!(pf.has_entities_section);
        assert_eq!(pf.sha256_hex.len(), 64);

        let (insunits, ents) = stream_extract_entities(&path).unwrap();
        assert_eq!(insunits, Some(4));
        assert_eq!(ents.len(), 1);
        assert_eq!(ents[0].0, "LINE");
        let _ = std::fs::remove_file(&path);
    }
}
