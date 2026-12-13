//! Native Rust `.xlsx` workbook writer powered by `rust_xlsxwriter`.
//!
//! Emits exact OpenPyXL-compatible formula workbooks (Load Schedule 6 sheets,
//! Tender BOQ 3 sheets) with styles, column widths, row heights, freeze panes,
//! A4 landscape/portrait print setup, and fit-to-page scaling.

use rust_xlsxwriter::{Color, Format, FormatAlign, FormatBorder, Formula, Workbook};
use std::collections::HashMap;
use std::path::Path;

#[derive(Debug, Clone, Default)]
pub struct StyleSpec {
    pub font_name: Option<String>,
    pub font_size: Option<f64>,
    pub bold: bool,
    pub font_color: Option<u32>,
    pub fill_color: Option<u32>,
    pub border_thin_color: Option<u32>,
    pub align_h: Option<String>,
    pub align_v: Option<String>,
    pub wrap_text: bool,
    pub num_format: Option<String>,
}

#[derive(Debug, Clone)]
pub enum CellValue {
    Empty,
    Str(String),
    Num(f64),
    Bool(bool),
    Formula(String),
}

#[derive(Debug, Clone)]
pub struct SheetSpec {
    pub title: String,
    pub show_gridlines: bool,
    pub landscape: bool,
    pub paper_size: u8,
    pub fit_to_page: bool,
    pub fit_to_width: u16,
    pub fit_to_height: u16,
    pub freeze_row: u32,
    pub freeze_col: u16,
    pub col_widths: Vec<(u16, f64)>,
    pub row_heights: Vec<(u32, f64)>,
    pub merges: Vec<(u32, u16, u32, u16)>,
    pub cells: Vec<(u32, u16, CellValue, Option<usize>)>,
}

fn build_format(spec: &StyleSpec) -> Format {
    let mut fmt = Format::new();
    if let Some(ref name) = spec.font_name {
        fmt = fmt.set_font_name(name);
    }
    if let Some(sz) = spec.font_size {
        fmt = fmt.set_font_size(sz);
    }
    if spec.bold {
        fmt = fmt.set_bold();
    }
    if let Some(rgb) = spec.font_color {
        fmt = fmt.set_font_color(Color::RGB(rgb));
    }
    if let Some(rgb) = spec.fill_color {
        fmt = fmt.set_background_color(Color::RGB(rgb));
    }
    if let Some(rgb) = spec.border_thin_color {
        fmt = fmt
            .set_border(FormatBorder::Thin)
            .set_border_color(Color::RGB(rgb));
    }
    if let Some(ref h) = spec.align_h {
        match h.as_str() {
            "center" => fmt = fmt.set_align(FormatAlign::Center),
            "right" => fmt = fmt.set_align(FormatAlign::Right),
            "left" => fmt = fmt.set_align(FormatAlign::Left),
            _ => {}
        }
    }
    if let Some(ref v) = spec.align_v {
        match v.as_str() {
            "center" => fmt = fmt.set_align(FormatAlign::VerticalCenter),
            "top" => fmt = fmt.set_align(FormatAlign::Top),
            "bottom" => fmt = fmt.set_align(FormatAlign::Bottom),
            _ => {}
        }
    }
    if spec.wrap_text {
        fmt = fmt.set_text_wrap();
    }
    if let Some(ref nf) = spec.num_format {
        if !nf.is_empty() && nf != "General" {
            fmt = fmt.set_num_format(nf);
        }
    }
    fmt
}

/// Write a multi-sheet styled formula workbook to `path` using `rust_xlsxwriter`.
pub fn write_workbook_xlsx(
    path: &Path,
    styles: &[StyleSpec],
    sheets: &[SheetSpec],
) -> Result<(), String> {
    let mut wb = Workbook::new();
    let formats: Vec<Format> = styles.iter().map(build_format).collect();
    let default_fmt = Format::new();

    for sheet in sheets {
        let ws = wb.add_worksheet();
        ws.set_name(&sheet.title)
            .map_err(|e| format!("invalid worksheet title '{}': {e}", sheet.title))?;
        ws.set_screen_gridlines(sheet.show_gridlines);
        if sheet.landscape {
            ws.set_landscape();
        } else {
            ws.set_portrait();
        }
        if sheet.paper_size > 0 {
            ws.set_paper_size(sheet.paper_size);
        }
        if sheet.fit_to_page {
            ws.set_print_fit_to_pages(sheet.fit_to_width, sheet.fit_to_height);
        }
        if sheet.freeze_row > 0 || sheet.freeze_col > 0 {
            ws.set_freeze_panes(sheet.freeze_row, sheet.freeze_col)
                .map_err(|e| format!("freeze_panes error: {e}"))?;
        }

        for &(col, width) in &sheet.col_widths {
            ws.set_column_width(col, width)
                .map_err(|e| format!("set_column_width({col}) error: {e}"))?;
        }
        for &(row, height) in &sheet.row_heights {
            ws.set_row_height(row, height)
                .map_err(|e| format!("set_row_height({row}) error: {e}"))?;
        }

        // Index merge top-left anchors so merged ranges write their value cleanly once
        let mut merge_anchors: HashMap<(u32, u16), (u32, u16)> = HashMap::new();
        for &(r1, c1, r2, c2) in &sheet.merges {
            merge_anchors.insert((r1, c1), (r2, c2));
        }

        let mut merged_handled: HashMap<(u32, u16), bool> = HashMap::new();

        for (row, col, val, style_idx) in &sheet.cells {
            let fmt = style_idx
                .and_then(|idx| formats.get(idx))
                .unwrap_or(&default_fmt);

            if let Some(&(r2, c2)) = merge_anchors.get(&(*row, *col)) {
                merged_handled.insert((*row, *col), true);
                match val {
                    CellValue::Str(s) => {
                        ws.merge_range(*row, *col, r2, c2, s, fmt)
                            .map_err(|e| format!("merge_range error: {e}"))?;
                    }
                    CellValue::Empty => {
                        ws.merge_range(*row, *col, r2, c2, "", fmt)
                            .map_err(|e| format!("merge_range error: {e}"))?;
                    }
                    CellValue::Num(n) => {
                        ws.merge_range(*row, *col, r2, c2, "", fmt)
                            .map_err(|e| format!("merge_range error: {e}"))?;
                        ws.write_number_with_format(*row, *col, *n, fmt)
                            .map_err(|e| format!("write_number error: {e}"))?;
                    }
                    CellValue::Bool(b) => {
                        ws.merge_range(*row, *col, r2, c2, "", fmt)
                            .map_err(|e| format!("merge_range error: {e}"))?;
                        ws.write_boolean_with_format(*row, *col, *b, fmt)
                            .map_err(|e| format!("write_boolean error: {e}"))?;
                    }
                    CellValue::Formula(f) => {
                        ws.merge_range(*row, *col, r2, c2, "", fmt)
                            .map_err(|e| format!("merge_range error: {e}"))?;
                        ws.write_formula_with_format(*row, *col, Formula::new(f), fmt)
                            .map_err(|e| format!("write_formula error: {e}"))?;
                    }
                }
                continue;
            }

            match val {
                CellValue::Empty => {
                    if style_idx.is_some() {
                        ws.write_blank(*row, *col, fmt)
                            .map_err(|e| format!("write_blank error: {e}"))?;
                    }
                }
                CellValue::Str(s) => {
                    ws.write_string_with_format(*row, *col, s, fmt)
                        .map_err(|e| format!("write_string error: {e}"))?;
                }
                CellValue::Num(n) => {
                    ws.write_number_with_format(*row, *col, *n, fmt)
                        .map_err(|e| format!("write_number error: {e}"))?;
                }
                CellValue::Bool(b) => {
                    ws.write_boolean_with_format(*row, *col, *b, fmt)
                        .map_err(|e| format!("write_boolean error: {e}"))?;
                }
                CellValue::Formula(f) => {
                    ws.write_formula_with_format(*row, *col, Formula::new(f), fmt)
                        .map_err(|e| format!("write_formula error: {e}"))?;
                }
            }
        }

        // Handle any empty merge ranges that had no explicit top-left cell entry
        for &(r1, c1, r2, c2) in &sheet.merges {
            if !merged_handled.contains_key(&(r1, c1)) {
                ws.merge_range(r1, c1, r2, c2, "", &default_fmt)
                    .map_err(|e| format!("merge_range error: {e}"))?;
            }
        }
    }

    if let Some(parent) = path.parent() {
        if !parent.as_os_str().is_empty() {
            std::fs::create_dir_all(parent)
                .map_err(|e| format!("create_dir_all failed: {e}"))?;
        }
    }

    let needs_fit_patch = sheets
        .iter()
        .any(|s| s.fit_to_page && (s.fit_to_width == 1 || s.fit_to_height == 1));
    if !needs_fit_patch {
        return wb
            .save(path)
            .map_err(|e| format!("failed to save xlsx '{}': {e}", path.display()));
    }

    let raw_buf = wb
        .save_to_buffer()
        .map_err(|e| format!("failed to serialize xlsx buffer: {e}"))?;
    let patched = patch_explicit_fit_attrs(&raw_buf, sheets)?;
    std::fs::write(path, patched)
        .map_err(|e| format!("failed to write xlsx '{}': {e}", path.display()))
}

fn patch_explicit_fit_attrs(raw_zip: &[u8], sheets: &[SheetSpec]) -> Result<Vec<u8>, String> {
    use std::io::{Cursor, Read, Write};
    use zip::write::SimpleFileOptions;
    use zip::{CompressionMethod, ZipArchive, ZipWriter};

    let mut archive =
        ZipArchive::new(Cursor::new(raw_zip)).map_err(|e| format!("zip read failed: {e}"))?;
    let mut out_cursor = Cursor::new(Vec::with_capacity(raw_zip.len() + 512));
    {
        let mut writer = ZipWriter::new(&mut out_cursor);
        let mut buf = Vec::new();
        for i in 0..archive.len() {
            let mut file = archive
                .by_index(i)
                .map_err(|e| format!("zip entry read failed: {e}"))?;
            let name = file
                .name()
                .map_err(|e| format!("zip entry name error: {e}"))?
                .into_owned();
            let opts = SimpleFileOptions::default().compression_method(CompressionMethod::Deflated);
            buf.clear();
            file.read_to_end(&mut buf)
                .map_err(|e| format!("zip content read failed: {e}"))?;

            let mut patched_bytes: Option<Vec<u8>> = None;
            if let Some(rest) = name.strip_prefix("xl/worksheets/sheet") {
                if let Some(num_str) = rest.strip_suffix(".xml") {
                    if let Ok(idx1) = num_str.parse::<usize>() {
                        if let Some(spec) = sheets.get(idx1.saturating_sub(1)) {
                            if spec.fit_to_page && (spec.fit_to_width == 1 || spec.fit_to_height == 1)
                            {
                                if let Ok(xml) = std::str::from_utf8(&buf) {
                                    if let Some(pos) = xml.find("<pageSetup ") {
                                        if let Some(rel_end) = xml[pos..].find("/>") {
                                            let end = pos + rel_end;
                                            let tag = &xml[pos..end];
                                            let mut extra = String::new();
                                            if spec.fit_to_width == 1
                                                && !tag.contains("fitToWidth=")
                                            {
                                                extra.push_str(r#" fitToWidth="1""#);
                                            }
                                            if spec.fit_to_height == 1
                                                && !tag.contains("fitToHeight=")
                                            {
                                                extra.push_str(r#" fitToHeight="1""#);
                                            }
                                            if !extra.is_empty() {
                                                let mut new_xml =
                                                    String::with_capacity(xml.len() + extra.len());
                                                new_xml.push_str(&xml[..end]);
                                                new_xml.push_str(&extra);
                                                new_xml.push_str(&xml[end..]);
                                                patched_bytes = Some(new_xml.into_bytes());
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }

            writer
                .start_file(&name, opts)
                .map_err(|e| format!("zip start_file failed: {e}"))?;
            writer
                .write_all(patched_bytes.as_deref().unwrap_or(&buf))
                .map_err(|e| format!("zip write failed: {e}"))?;
        }
        writer
            .finish()
            .map_err(|e| format!("zip finish failed: {e}"))?;
    }
    Ok(out_cursor.into_inner())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_write_formula_workbook() {
        let out = std::env::temp_dir().join("cyelec_xlsx_unit_test.xlsx");
        let styles = vec![StyleSpec {
            font_name: Some("Calibri".to_string()),
            font_size: Some(10.0),
            bold: true,
            font_color: Some(0xFFFFFF),
            fill_color: Some(0x1B365D),
            border_thin_color: Some(0xBFBFBF),
            align_h: Some("center".to_string()),
            align_v: Some("center".to_string()),
            wrap_text: true,
            num_format: None,
        }];
        let sheets = vec![SheetSpec {
            title: "Load Schedule".to_string(),
            show_gridlines: true,
            landscape: true,
            paper_size: 9,
            fit_to_page: true,
            fit_to_width: 1,
            fit_to_height: 0,
            freeze_row: 8,
            freeze_col: 2,
            col_widths: vec![(0, 14.0), (1, 32.0)],
            row_heights: vec![(7, 28.0)],
            merges: vec![],
            cells: vec![
                (0, 0, CellValue::Str("Test Schedule".to_string()), Some(0)),
                (8, 5, CellValue::Num(2000.0), None),
                (8, 6, CellValue::Num(0.8), None),
                (8, 7, CellValue::Formula("=F9*G9".to_string()), None),
            ],
        }];
        write_workbook_xlsx(&out, &styles, &sheets).unwrap();
        assert!(out.exists());
        assert!(std::fs::metadata(&out).unwrap().len() > 1000);
        let _ = std::fs::remove_file(&out);
    }
}
