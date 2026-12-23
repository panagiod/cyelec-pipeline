//! Pure-Rust vector SVG-to-PDF compiler using `svg2pdf` + `usvg` + `pdf-writer`.
//!
//! Guarantees:
//! - True-scale ISO 216 / BS EN ISO 5457 physical page dimensions (`±0.05 mm`).
//! - Searchable Unicode/Greek embedded text (`embed_text: true`) using system `DejaVuSans*.ttf`.
//! - Full colour vector graphics on an opaque white page background.
//! - Clean two-pass vector white knockout halos for `paint-order: stroke` labels.

use fontdb::Database;
use pdf_writer::{Content, Finish, Name, Pdf, Rect, Ref};
use std::path::Path;
use std::sync::{Arc, OnceLock};
use svg2pdf::{ConversionOptions, PageOptions};

const MM_TO_PT: f32 = 72.0 / 25.4;

static DEFAULT_FONTDB: OnceLock<Arc<Database>> = OnceLock::new();

fn build_font_database(extra_dirs: &[String]) -> Database {
    let mut db = Database::new();
    let default_dirs = [
        "/usr/share/fonts/truetype/dejavu",
        "/usr/share/fonts/truetype/noto",
        "/usr/share/fonts/truetype/liberation",
        "/usr/share/fonts/TTF",
        "/usr/local/share/fonts",
    ];
    for dir in default_dirs {
        let p = Path::new(dir);
        if p.is_dir() {
            db.load_fonts_dir(p);
        }
    }
    for dir in extra_dirs {
        let p = Path::new(dir);
        if p.is_dir() {
            db.load_fonts_dir(p);
        }
    }
    if db.is_empty() {
        db.load_system_fonts();
    }
    db.set_sans_serif_family("DejaVu Sans");
    db.set_serif_family("DejaVu Serif");
    db.set_monospace_family("DejaVu Sans Mono");
    db
}

fn get_font_db(extra_dirs: &[String]) -> Arc<Database> {
    if extra_dirs.is_empty() {
        DEFAULT_FONTDB
            .get_or_init(|| Arc::new(build_font_database(&[])))
            .clone()
    } else {
        Arc::new(build_font_database(extra_dirs))
    }
}

/// Strip XML prolog, ensure xmlns, alias web font names to DejaVu Sans, and expand
/// CSS `paint-order: stroke` text halos into two-pass vector text halos matching WeasyPrint output.
pub fn prepare_svg_for_pdf(svg_content: &str, add_text_halos: bool) -> String {
    let mut cleaned = svg_content.trim_start();
    if cleaned.starts_with("<?xml") {
        if let Some(idx) = cleaned.find("?>") {
            cleaned = cleaned[idx + 2..].trim_start();
        }
    }

    let mut out = cleaned.to_string();

    // Ensure root <svg> carries xmlns="http://www.w3.org/2000/svg" (UTF-8 char-boundary safe)
    if let Some(svg_start) = out.find("<svg") {
        if let Some(rel_end) = out[svg_start..].find('>') {
            let open_tag = &out[svg_start..=svg_start + rel_end];
            if !open_tag.contains("xmlns=") {
                out.insert_str(svg_start + 4, r#" xmlns="http://www.w3.org/2000/svg""#);
            }
        }
    }

    // Normalize fallback font families to installed DejaVu Sans so Greek/engineering glyphs render
    if out.contains("Inter,") || out.contains("\"Noto Sans\"") {
        out = out
            .replace("font-family:Inter,Arial,sans-serif", "font-family:'DejaVu Sans',sans-serif")
            .replace("\"Noto Sans\", \"DejaVu Sans\"", "'DejaVu Sans'")
            .replace("'Noto Sans', 'DejaVu Sans'", "'DejaVu Sans'");
    }

    // Strip CSS paint-order: stroke rule (usvg renders stroke on top of fill if left in CSS)
    if out.contains("paint-order") {
        out = strip_paint_order_css(&out);
        if add_text_halos {
            out = expand_halo_text_elements(&out);
        }
    }

    out
}

fn strip_paint_order_css(input: &str) -> String {
    // Matches `paint-order: stroke; stroke: #ffffff; stroke-width: ...px; stroke-linejoin: round;`
    let mut result = String::with_capacity(input.len());
    let mut rest = input;
    while let Some(pos) = rest.find("paint-order") {
        result.push_str(&rest[..pos]);
        let after = &rest[pos..];
        if let Some(lj_pos) = after.find("stroke-linejoin") {
            if let Some(semi) = after[lj_pos..].find(';') {
                rest = &after[lj_pos + semi + 1..];
                continue;
            }
        }
        // Fallback: drop just `paint-order: ...;` declaration
        if let Some(semi) = after.find(';') {
            rest = &after[semi + 1..];
        } else {
            result.push_str(after);
            rest = "";
        }
    }
    result.push_str(rest);
    result
}

fn has_halo_class(class_val: &str) -> (bool, bool) {
    let mut is_halo = false;
    let mut is_dev_tag = false;
    for tok in class_val.split_whitespace() {
        if tok == "dev-tag" {
            is_halo = true;
            is_dev_tag = true;
        } else if tok == "room-lbl" || tok == "room-area" {
            is_halo = true;
        }
    }
    (is_halo, is_dev_tag)
}

fn expand_halo_text_elements(input: &str) -> String {
    let mut out = String::with_capacity(input.len() + input.len() / 8);
    let mut pos = 0usize;
    let bytes = input.as_bytes();

    while let Some(rel) = input[pos..].find("<text") {
        let start = pos + rel;
        // Ensure `<text` is followed by whitespace or `>`
        let next_b = bytes.get(start + 5).copied().unwrap_or(0);
        if next_b != b' ' && next_b != b'\t' && next_b != b'\n' && next_b != b'>' {
            out.push_str(&input[pos..start + 5]);
            pos = start + 5;
            continue;
        }
        out.push_str(&input[pos..start]);

        let Some(tag_end_rel) = input[start..].find('>') else {
            out.push_str(&input[start..]);
            return out;
        };
        let tag_end = start + tag_end_rel;
        let open_tag = &input[start..=tag_end];

        // Self-closing <text .../>
        if open_tag.ends_with("/>") {
            out.push_str(open_tag);
            pos = tag_end + 1;
            continue;
        }

        let Some(close_rel) = input[tag_end + 1..].find("</text>") else {
            out.push_str(&input[start..]);
            return out;
        };
        let close_start = tag_end + 1 + close_rel;
        let close_end = close_start + 7;
        let inner = &input[tag_end + 1..close_start];

        // Extract class="..."
        let mut halo = (false, false);
        if let Some(cls_pos) = open_tag.find("class=\"") {
            let val_start = cls_pos + 7;
            if let Some(val_end) = open_tag[val_start..].find('"') {
                halo = has_halo_class(&open_tag[val_start..val_start + val_end]);
            }
        }

        if halo.0 {
            let sw = if halo.1 { "2.3" } else { "2.0" };
            let open_prefix = &open_tag[..open_tag.len() - 1];
            out.push_str(open_prefix);
            out.push_str(r##" fill="none" stroke="#ffffff" stroke-width=""##);
            out.push_str(sw);
            out.push_str(r##"" stroke-linejoin="round">"##);
            out.push_str(inner);
            out.push_str("</text>\n  ");
            out.push_str(open_prefix);
            out.push_str(r#" stroke="none">"#);
            out.push_str(inner);
            out.push_str("</text>");
        } else {
            out.push_str(&input[start..close_end]);
        }

        pos = close_end;
    }

    out.push_str(&input[pos..]);
    out
}

/// Specification for a single PDF page rendered from an SVG string.
#[derive(Debug, Clone)]
pub struct PdfPageSpec {
    pub svg: String,
    pub width_mm: f64,
    pub height_mm: f64,
    pub margin_left_mm: f64,
    pub margin_top_mm: f64,
    pub margin_right_mm: f64,
    pub margin_bottom_mm: f64,
    pub add_text_halos: bool,
}

fn compile_pages(pages: &[PdfPageSpec], font_dirs: &[String]) -> Result<Vec<u8>, String> {
    if pages.is_empty() {
        return Err("cannot compile empty PDF page list".to_string());
    }

    let fontdb = get_font_db(font_dirs);
    let mut usvg_opts = usvg::Options {
        font_family: "DejaVu Sans".to_string(),
        ..Default::default()
    };
    // Security parity with WeasyPrint SSRF guard: block local filesystem / external href reads
    // from untrusted SVG <image href="..."> while preserving safe inline data: URIs (logos).
    usvg_opts.image_href_resolver.resolve_string = Box::new(|_, _| None);
    usvg_opts.fontdb = fontdb;

    let conv_opts = ConversionOptions {
        compress: true,
        raster_scale: 1.5,
        embed_text: true,
        pdfa: false,
    };

    let mut pdf = Pdf::new();
    let mut alloc = Ref::new(1);
    let catalog_id = alloc.bump();
    let page_tree_id = alloc.bump();

    let mut page_ids: Vec<Ref> = Vec::with_capacity(pages.len());

    for spec in pages {
        let prepared = prepare_svg_for_pdf(&spec.svg, spec.add_text_halos);
        let tree = usvg::Tree::from_str(&prepared, &usvg_opts)
            .map_err(|e| format!("usvg parse failed: {e}"))?;

        let svg_size = tree.size();
        let svg_w = svg_size.width().max(1.0);
        let svg_h = svg_size.height().max(1.0);

        let pw_pt = (spec.width_mm as f32).max(10.0) * MM_TO_PT;
        let ph_pt = (spec.height_mm as f32).max(10.0) * MM_TO_PT;
        let ml_pt = (spec.margin_left_mm as f32).max(0.0) * MM_TO_PT;
        let mt_pt = (spec.margin_top_mm as f32).max(0.0) * MM_TO_PT;
        let mr_pt = (spec.margin_right_mm as f32).max(0.0) * MM_TO_PT;
        let mb_pt = (spec.margin_bottom_mm as f32).max(0.0) * MM_TO_PT;

        let uw_pt = (pw_pt - ml_pt - mr_pt).max(1.0);
        let uh_pt = (ph_pt - mt_pt - mb_pt).max(1.0);

        let scale = (uw_pt / svg_w).min(uh_pt / svg_h);
        let draw_w = svg_w * scale;
        let draw_h = svg_h * scale;
        let offset_x = ml_pt + 0.5 * (uw_pt - draw_w);
        let offset_y = mb_pt + 0.5 * (uh_pt - draw_h);

        let (svg_chunk, raw_xobj_id) = svg2pdf::to_chunk(&tree, conv_opts)
            .map_err(|e| format!("svg2pdf conversion failed: {e}"))?;
        let mut ref_map: std::collections::HashMap<Ref, Ref> = std::collections::HashMap::new();
        let renumbered_chunk =
            svg_chunk.renumber(|old| *ref_map.entry(old).or_insert_with(|| alloc.bump()));
        let svg_xobj_id = *ref_map
            .get(&raw_xobj_id)
            .ok_or_else(|| "svg2pdf xobject ref missing after renumber".to_string())?;
        pdf.extend(&renumbered_chunk);

        let content_id = alloc.bump();
        let page_id = alloc.bump();
        page_ids.push(page_id);

        let mut content = Content::new();
        // Opaque white page background
        content.save_state();
        content.set_fill_rgb(1.0, 1.0, 1.0);
        content.rect(0.0, 0.0, pw_pt, ph_pt);
        content.fill_nonzero();
        content.restore_state();

        // svg2pdf::to_chunk normalizes the XObject into [0, 0, 1, 1], so scale by (draw_w, draw_h)
        content.save_state();
        content.transform([draw_w, 0.0, 0.0, draw_h, offset_x, offset_y]);
        content.x_object(Name(b"S0"));
        content.restore_state();

        pdf.stream(content_id, &content.finish());

        let mut page = pdf.page(page_id);
        page.parent(page_tree_id);
        page.media_box(Rect::new(0.0, 0.0, pw_pt, ph_pt));
        page.contents(content_id);
        page.resources().x_objects().pair(Name(b"S0"), svg_xobj_id);
        page.finish();
    }

    pdf.catalog(catalog_id).pages(page_tree_id);
    pdf.pages(page_tree_id)
        .kids(page_ids.iter().copied())
        .count(page_ids.len() as i32);

    // Unused import suppression if PageOptions not needed in chunk mode
    let _ = PageOptions::default();

    Ok(pdf.finish())
}

/// Compile a single vector SVG string to exact ISO 216/5457 PDF bytes with searchable Greek text.
#[allow(clippy::too_many_arguments)]
pub fn svg_to_pdf_bytes(
    svg_str: &str,
    width_mm: f64,
    height_mm: f64,
    margin_left_mm: f64,
    margin_top_mm: f64,
    margin_right_mm: f64,
    margin_bottom_mm: f64,
    add_text_halos: bool,
    font_dirs: &[String],
) -> Result<Vec<u8>, String> {
    let spec = PdfPageSpec {
        svg: svg_str.to_string(),
        width_mm,
        height_mm,
        margin_left_mm,
        margin_top_mm,
        margin_right_mm,
        margin_bottom_mm,
        add_text_halos,
    };
    compile_pages(&[spec], font_dirs)
}

/// Compile multiple vector SVG sheets into a single multi-page PDF document.
pub fn svg_pages_to_pdf_bytes(
    pages: &[PdfPageSpec],
    font_dirs: &[String],
) -> Result<Vec<u8>, String> {
    compile_pages(pages, font_dirs)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_svg_to_pdf_a3_with_greek_text() {
        let svg = r##"<svg xmlns="http://www.w3.org/2000/svg" width="420mm" height="297mm" viewBox="0 0 1190 842">
          <rect x="0" y="0" width="1190" height="842" fill="#ffffff"/>
          <rect x="20" y="20" width="200" height="100" fill="#2563eb"/>
          <text x="60" y="80" font-family="DejaVu Sans" font-size="18" fill="#0f172a">Πίνακας Διανομής DB1 — BS 7671</text>
        </svg>"##;
        let bytes = svg_to_pdf_bytes(svg, 420.0, 297.0, 0.0, 0.0, 0.0, 0.0, true, &[]).unwrap();
        assert!(bytes.starts_with(b"%PDF-"));
        assert!(bytes.len() > 1000);
    }
}
