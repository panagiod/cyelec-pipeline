//! PyO3 native Python extension module `cyelec_core`.
//!
//! Exposes six submodules (`geom`, `routing`, `balancer`, `dxf_stream`, `pdf`, `xlsx`)
//! and releases the Python GIL on all CPU/I/O-heavy Rust kernels.

use pyo3::exceptions::{PyIOError, PyRuntimeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyBool, PyBytes, PyDict, PyFloat, PyInt, PyList, PyString};
use std::path::Path;

// ============================================================================
// Submodule: cyelec_core.geom
// ============================================================================

#[pyclass(name = "PointHashGrid2D")]
struct PyPointHashGrid2D {
    inner: cyelec_geom::PointHashGrid2D,
}

#[pymethods]
impl PyPointHashGrid2D {
    #[new]
    #[pyo3(signature = (cell_mm = 500.0))]
    fn new(cell_mm: f64) -> Self {
        Self {
            inner: cyelec_geom::PointHashGrid2D::new(cell_mm),
        }
    }

    fn __bool__(&self) -> bool {
        !self.inner.is_empty()
    }

    fn __len__(&self) -> usize {
        self.inner.len()
    }

    #[pyo3(signature = (x, y, tag = 0))]
    fn insert(&mut self, x: f64, y: f64, tag: u32) {
        self.inner.insert(x, y, tag);
    }

    fn has_within_fixed(&self, x: f64, y: f64, sep: f64, sep_sq: f64) -> bool {
        self.inner.has_within_fixed(x, y, sep, sep_sq)
    }

    fn all_ge_fixed(&self, x: f64, y: f64, sep: f64, sep_sq: f64) -> bool {
        self.inner.all_ge_fixed(x, y, sep, sep_sq)
    }

    fn min_dist_exact(&self, x: f64, y: f64) -> f64 {
        self.inner.min_dist_exact(x, y)
    }

    #[allow(clippy::too_many_arguments)]
    fn has_within_tagged(
        &self,
        x: f64,
        y: f64,
        tag: u32,
        default_sep: f64,
        default_sep_sq: f64,
        max_sep: f64,
        pair_seps: Vec<(u32, f64, f64)>,
    ) -> bool {
        self.inner
            .has_within_tagged(x, y, tag, default_sep, default_sep_sq, max_sep, &pair_seps)
    }

    #[allow(clippy::too_many_arguments)]
    fn all_ge_tagged(
        &self,
        x: f64,
        y: f64,
        tag: u32,
        default_sep: f64,
        default_sep_sq: f64,
        max_sep: f64,
        pair_seps: Vec<(u32, f64, f64)>,
    ) -> bool {
        self.inner
            .all_ge_tagged(x, y, tag, default_sep, default_sep_sq, max_sep, &pair_seps)
    }
}

#[pyfunction]
#[pyo3(signature = (ax, ay, bx, by, arg5, arg6, ref_y = None, face_inward = true))]
#[allow(clippy::too_many_arguments)]
fn orient_edge_inward(
    ax: f64,
    ay: f64,
    bx: f64,
    by: f64,
    arg5: &Bound<'_, PyAny>,
    arg6: f64,
    ref_y: Option<f64>,
    face_inward: bool,
) -> PyResult<f64> {
    if let Some(ry) = ref_y {
        let poly_xy: Vec<f64> = arg5.extract()?;
        Ok(cyelec_geom::orient_edge_inward(
            ax,
            ay,
            bx,
            by,
            &poly_xy,
            arg6,
            ry,
            face_inward,
        ))
    } else {
        let rx: f64 = arg5.extract()?;
        Ok(cyelec_geom::orient_edge_inward(
            ax,
            ay,
            bx,
            by,
            &[],
            rx,
            arg6,
            face_inward,
        ))
    }
}

#[pyfunction]
#[pyo3(signature = (x_mm, y_mm, host_poly_xy, rooms_xy, room_offsets))]
fn compute_smart_wall_angle_deg(
    x_mm: f64,
    y_mm: f64,
    host_poly_xy: Option<Vec<f64>>,
    rooms_xy: Vec<f64>,
    room_offsets: Vec<u32>,
) -> f64 {
    cyelec_geom::compute_smart_wall_angle_deg(
        x_mm,
        y_mm,
        host_poly_xy.as_deref(),
        &rooms_xy,
        &room_offsets,
    )
}

#[pyfunction]
#[pyo3(signature = (segs, tol_mm = 45.0))]
fn extract_axis_rectangles(
    py: Python<'_>,
    segs: Vec<(f64, f64, f64, f64)>,
    tol_mm: f64,
) -> Vec<(f64, f64, f64, f64)> {
    py.allow_threads(|| cyelec_geom::extract_axis_rectangles(&segs, tol_mm))
}

#[pyfunction]
#[pyo3(signature = (lines, min_rafters = 4, min_spacing_mm = 300.0, max_spacing_mm = 900.0))]
fn strip_interior_pergola_rafters(
    py: Python<'_>,
    lines: Vec<(f64, f64, f64, f64)>,
    min_rafters: usize,
    min_spacing_mm: f64,
    max_spacing_mm: f64,
) -> Vec<usize> {
    py.allow_threads(|| {
        cyelec_geom::strip_interior_pergola_rafters_dropped(
            &lines,
            min_rafters,
            min_spacing_mm,
            max_spacing_mm,
        )
    })
}

#[pyfunction]
#[pyo3(signature = (segs, buffer_mms, subtract_thin_mm = 65.0, min_hole_area_mm2 = 150000.0, min_area_m2 = 1.2, max_area_m2 = 650.0, min_compactness = 0.12, simplify_mm = 35.0))]
#[allow(clippy::too_many_arguments)]
fn extract_wall_cavities_multi(
    py: Python<'_>,
    segs: Vec<(f64, f64, f64, f64)>,
    buffer_mms: Vec<f64>,
    subtract_thin_mm: f64,
    min_hole_area_mm2: f64,
    min_area_m2: f64,
    max_area_m2: f64,
    min_compactness: f64,
    simplify_mm: f64,
) -> Option<Vec<Vec<cyelec_geom::cavity::CavityRing>>> {
    py.allow_threads(|| {
        cyelec_geom::extract_wall_cavities_multi(
            &segs,
            &buffer_mms,
            subtract_thin_mm,
            min_hole_area_mm2,
            min_area_m2,
            max_area_m2,
            min_compactness,
            simplify_mm,
        )
    })
}

// ============================================================================
// Submodule: cyelec_core.routing & cyelec_core.balancer
// ============================================================================

#[pyfunction]
fn route_batch(
    py: Python<'_>,
    num_nodes: usize,
    indptr: Vec<usize>,
    indices: Vec<usize>,
    weights: Vec<f64>,
    queries: Vec<(usize, Vec<usize>)>,
) -> Vec<(Option<usize>, f64, Vec<usize>)> {
    py.allow_threads(|| {
        cyelec_routing::route_batch(num_nodes, &indptr, &indices, &weights, &queries)
            .into_iter()
            .map(|(t, d, path)| (if t == usize::MAX { None } else { Some(t) }, d, path))
            .collect()
    })
}

#[pyfunction]
fn route_batch_checked(
    py: Python<'_>,
    num_nodes: usize,
    indptr: Vec<usize>,
    indices: Vec<usize>,
    weights: Vec<f64>,
    queries: Vec<(usize, Vec<usize>)>,
) -> Vec<(Option<usize>, f64, Vec<usize>, bool)> {
    py.allow_threads(|| {
        cyelec_routing::route_batch_checked(num_nodes, &indptr, &indices, &weights, &queries)
            .into_iter()
            .map(|(t, d, path, tie)| (if t == usize::MAX { None } else { Some(t) }, d, path, tie))
            .collect()
    })
}

#[pyfunction]
#[pyo3(signature = (arg1, arg2, arg3, arg4, total_l_override = None, ib_a_override = None))]
fn compute_ring_kirchhoff(
    arg1: &Bound<'_, PyAny>,
    arg2: &Bound<'_, PyAny>,
    arg3: f64,
    arg4: f64,
    total_l_override: Option<f64>,
    ib_a_override: Option<f64>,
) -> PyResult<(f64, f64, Option<usize>)> {
    if let Some(total_l_raw) = total_l_override {
        let db_xy = (arg3, arg4);
        let ib_a = ib_a_override.unwrap_or(32.0);
        let mut dev_xys: Vec<(f64, f64)> = Vec::new();
        for item in arg2.try_iter()? {
            let entry = item?;
            if let Ok((x, y)) = entry.extract::<(f64, f64)>() {
                dev_xys.push((x, y));
            } else {
                let x: f64 = entry.get_item(1)?.extract()?;
                let y: f64 = entry.get_item(2)?.extract()?;
                dev_xys.push((x, y));
            }
        }
        Ok(cyelec_routing::compute_ring_kirchhoff(
            db_xy,
            &dev_xys,
            total_l_raw,
            ib_a,
        ))
    } else {
        let db_xy: (f64, f64) = arg1.extract()?;
        let dev_xys: Vec<(f64, f64)> = arg2.extract()?;
        Ok(cyelec_routing::compute_ring_kirchhoff(
            db_xy, &dev_xys, arg3, arg4,
        ))
    }
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn compute_radial_distributed_metrics(
    py: Python<'_>,
    segments: Vec<(f64, f64, f64, f64)>,
    db_xy: (f64, f64),
    dev_xys: Vec<(f64, f64)>,
    dev_weights: Vec<f64>,
    dev_drop_m: Vec<f64>,
    total_m_raw: f64,
    ib_a: f64,
    db_riser_m: f64,
) -> (f64, f64, Option<usize>) {
    py.allow_threads(|| {
        cyelec_routing::compute_radial_distributed_metrics(
            &segments,
            db_xy,
            &dev_xys,
            &dev_weights,
            &dev_drop_m,
            total_m_raw,
            ib_a,
            db_riser_m,
        )
    })
}

#[pyfunction]
fn solve_exact_3phase_bnb(
    py: Python<'_>,
    currents_a: Vec<f64>,
    fixed_phases: Vec<Option<i8>>,
    base_current_a: f64,
) -> Option<(Vec<usize>, f64)> {
    let fixed: Vec<i8> = fixed_phases
        .into_iter()
        .map(|v| v.unwrap_or(-1))
        .collect();
    py.allow_threads(|| {
        cyelec_routing::solve_exact_3phase_bnb(&currents_a, &fixed, base_current_a)
    })
}

// ============================================================================
// Submodule: cyelec_core.dxf_stream
// ============================================================================

#[pyfunction]
#[pyo3(signature = (path, compute_sha256 = true))]
fn preflight_scan_dxf<'py>(
    py: Python<'py>,
    path: String,
    compute_sha256: bool,
) -> PyResult<Bound<'py, PyDict>> {
    let pf = py
        .allow_threads(|| cyelec_dxf::preflight_scan_dxf(Path::new(&path), compute_sha256))
        .map_err(PyIOError::new_err)?;
    let d = PyDict::new(py);
    d.set_item("sha256_hex", pf.sha256_hex)?;
    d.set_item("file_size", pf.file_size)?;
    d.set_item("is_binary", pf.is_binary)?;
    d.set_item("is_ascii", pf.is_ascii)?;
    d.set_item("had_bom", pf.had_bom)?;
    d.set_item("header_codepage", pf.header_codepage)?;
    d.set_item("header_is_utf8_ver", pf.header_is_utf8_ver)?;
    d.set_item("nobom_codepage", pf.nobom_codepage)?;
    d.set_item("nobom_is_utf8_ver", pf.nobom_is_utf8_ver)?;
    d.set_item("is_gbk", pf.is_gbk)?;
    d.set_item("is_valid_utf8", pf.is_valid_utf8)?;
    d.set_item("can_decode_legacy_codepage", pf.can_decode_legacy_codepage)?;
    d.set_item("has_cp1253_greek_run", pf.has_cp1253_greek_run)?;
    d.set_item("has_entities_section", pf.has_entities_section)?;
    d.set_item("raw_proxy_count", pf.raw_proxy_count)?;
    d.set_item("proxy_count", pf.raw_proxy_count)?;
    d.set_item("proxy_entity_count", pf.raw_proxy_count)?;
    Ok(d)
}

#[pyfunction]
fn sanitize_dxf_file(py: Python<'_>, src_path: String, dst_path: String) -> PyResult<bool> {
    py.allow_threads(|| cyelec_dxf::sanitize_dxf_file(Path::new(&src_path), Path::new(&dst_path)))
        .map_err(PyIOError::new_err)
}

#[pyfunction]
#[allow(clippy::type_complexity)]
fn stream_extract_entities(
    py: Python<'_>,
    path: String,
) -> PyResult<(Option<i32>, Vec<(String, Vec<(String, String)>)>)> {
    py.allow_threads(|| cyelec_dxf::stream_extract_entities(Path::new(&path)))
        .map_err(PyIOError::new_err)
}

// ============================================================================
// Submodule: cyelec_core.pdf
// ============================================================================

#[pyfunction]
#[pyo3(signature = (svg_str, width_mm, height_mm, margin_left_mm = 0.0, margin_top_mm = 0.0, margin_right_mm = 0.0, margin_bottom_mm = 0.0, add_text_halos = true, font_dirs = None))]
#[allow(clippy::too_many_arguments)]
fn svg_to_pdf_bytes<'py>(
    py: Python<'py>,
    svg_str: String,
    width_mm: f64,
    height_mm: f64,
    margin_left_mm: f64,
    margin_top_mm: f64,
    margin_right_mm: f64,
    margin_bottom_mm: f64,
    add_text_halos: bool,
    font_dirs: Option<Vec<String>>,
) -> PyResult<Bound<'py, PyBytes>> {
    let dirs = font_dirs.unwrap_or_default();
    let bytes = py
        .allow_threads(|| {
            cyelec_pdf::svg_to_pdf_bytes(
                &svg_str,
                width_mm,
                height_mm,
                margin_left_mm,
                margin_top_mm,
                margin_right_mm,
                margin_bottom_mm,
                add_text_halos,
                &dirs,
            )
        })
        .map_err(PyRuntimeError::new_err)?;
    Ok(PyBytes::new(py, &bytes))
}

#[pyfunction]
#[pyo3(signature = (pages, font_dirs = None))]
fn svg_pages_to_pdf_bytes<'py>(
    py: Python<'py>,
    pages: Vec<(String, f64, f64, f64, f64, f64, f64, bool)>,
    font_dirs: Option<Vec<String>>,
) -> PyResult<Bound<'py, PyBytes>> {
    let dirs = font_dirs.unwrap_or_default();
    let specs: Vec<cyelec_pdf::PdfPageSpec> = pages
        .into_iter()
        .map(|(svg, w, h, ml, mt, mr, mb, halos)| cyelec_pdf::PdfPageSpec {
            svg,
            width_mm: w,
            height_mm: h,
            margin_left_mm: ml,
            margin_top_mm: mt,
            margin_right_mm: mr,
            margin_bottom_mm: mb,
            add_text_halos: halos,
        })
        .collect();
    let bytes = py
        .allow_threads(|| cyelec_pdf::svg_pages_to_pdf_bytes(&specs, &dirs))
        .map_err(PyRuntimeError::new_err)?;
    Ok(PyBytes::new(py, &bytes))
}

// ============================================================================
// Submodule: cyelec_core.xlsx
// ============================================================================

fn parse_cell_val(obj: &Bound<'_, PyAny>) -> PyResult<cyelec_xlsx::CellValue> {
    if obj.is_none() {
        return Ok(cyelec_xlsx::CellValue::Empty);
    }
    if obj.is_instance_of::<PyBool>() {
        return Ok(cyelec_xlsx::CellValue::Bool(obj.extract::<bool>()?));
    }
    if obj.is_instance_of::<PyInt>() || obj.is_instance_of::<PyFloat>() {
        return Ok(cyelec_xlsx::CellValue::Num(obj.extract::<f64>()?));
    }
    if obj.is_instance_of::<PyString>() {
        let s: String = obj.extract()?;
        if s.starts_with('=') {
            return Ok(cyelec_xlsx::CellValue::Formula(s));
        }
        return Ok(cyelec_xlsx::CellValue::Str(s));
    }
    Ok(cyelec_xlsx::CellValue::Str(obj.str()?.to_string()))
}

fn parse_a1_freeze_panes(cell_ref: &str) -> (u32, u16) {
    let mut col: u16 = 0;
    let mut row: u32 = 0;
    for ch in cell_ref.trim().chars() {
        if ch.is_ascii_alphabetic() {
            let v = (ch.to_ascii_uppercase() as u16) - (b'A' as u16) + 1;
            col = col.saturating_mul(26).saturating_add(v);
        } else if ch.is_ascii_digit() {
            let d = (ch as u32) - (b'0' as u32);
            row = row.saturating_mul(10).saturating_add(d);
        }
    }
    (row.saturating_sub(1), col.saturating_sub(1))
}

#[pyfunction]
#[pyo3(signature = (path, styles_or_spec, sheets_py = None))]
fn write_workbook_xlsx(
    py: Python<'_>,
    path: String,
    styles_or_spec: &Bound<'_, PyAny>,
    sheets_py: Option<&Bound<'_, PyList>>,
) -> PyResult<()> {
    let (styles_list_opt, sheets_list): (Option<Bound<'_, PyList>>, Bound<'_, PyList>) =
        if let Some(sheets_arg) = sheets_py {
            let styles_list = styles_or_spec
                .downcast::<PyList>()
                .map_err(|_| PyValueError::new_err("styles_py must be a list"))?
                .clone();
            (Some(styles_list), sheets_arg.clone())
        } else {
            let spec_obj: Bound<'_, PyAny> = if styles_or_spec.is_instance_of::<PyString>() {
                let s: String = styles_or_spec.extract()?;
                py.import("json")?.call_method1("loads", (s,))?
            } else {
                styles_or_spec.clone()
            };
            let spec_dict = spec_obj
                .downcast::<PyDict>()
                .map_err(|_| PyValueError::new_err("workbook spec must be a dict or JSON string"))?;
            let styles_opt = match spec_dict.get_item("styles")? {
                Some(v) if !v.is_none() => Some(
                    v.downcast::<PyList>()
                        .map_err(|_| PyValueError::new_err("spec['styles'] must be a list"))?
                        .clone(),
                ),
                _ => None,
            };
            let sheets_any = spec_dict
                .get_item("sheets")?
                .ok_or_else(|| PyValueError::new_err("workbook spec missing 'sheets'"))?;
            let sheets_l = sheets_any
                .downcast::<PyList>()
                .map_err(|_| PyValueError::new_err("spec['sheets'] must be a list"))?
                .clone();
            (styles_opt, sheets_l)
        };

    let mut styles: Vec<cyelec_xlsx::StyleSpec> = Vec::new();
    if let Some(styles_py) = styles_list_opt {
        styles.reserve(styles_py.len());
        for item in styles_py.iter() {
            let d = item
                .downcast::<PyDict>()
                .map_err(|_| PyValueError::new_err("each style entry must be a dict"))?;
            let get_opt_str = |k: &str| -> PyResult<Option<String>> {
                match d.get_item(k)? {
                    Some(v) if !v.is_none() => Ok(Some(v.extract()?)),
                    _ => Ok(None),
                }
            };
            let get_opt_u32 = |k: &str| -> PyResult<Option<u32>> {
                match d.get_item(k)? {
                    Some(v) if !v.is_none() => Ok(Some(v.extract()?)),
                    _ => Ok(None),
                }
            };
            let get_opt_f64 = |k: &str| -> PyResult<Option<f64>> {
                match d.get_item(k)? {
                    Some(v) if !v.is_none() => Ok(Some(v.extract()?)),
                    _ => Ok(None),
                }
            };
            let get_bool = |k: &str| -> PyResult<bool> {
                match d.get_item(k)? {
                    Some(v) if !v.is_none() => v.extract(),
                    _ => Ok(false),
                }
            };
            styles.push(cyelec_xlsx::StyleSpec {
                font_name: get_opt_str("font_name")?,
                font_size: get_opt_f64("font_size")?,
                bold: get_bool("bold")?,
                font_color: get_opt_u32("font_color")?,
                fill_color: get_opt_u32("fill_color")?,
                border_thin_color: get_opt_u32("border_thin_color")?,
                align_h: get_opt_str("align_h")?,
                align_v: get_opt_str("align_v")?,
                wrap_text: get_bool("wrap_text")?,
                num_format: get_opt_str("num_format")?,
            });
        }
    }

    let mut sheets: Vec<cyelec_xlsx::SheetSpec> = Vec::with_capacity(sheets_list.len());
    for item in sheets_list.iter() {
        let d = item
            .downcast::<PyDict>()
            .map_err(|_| PyValueError::new_err("each sheet entry must be a dict"))?;
        let title: String = match d.get_item("title")? {
            Some(v) if !v.is_none() => v.extract()?,
            _ => d
                .get_item("name")?
                .ok_or_else(|| PyValueError::new_err("sheet missing title/name"))?
                .extract()?,
        };
        let show_gridlines: bool = d
            .get_item("show_gridlines")?
            .map(|v| v.extract())
            .transpose()?
            .unwrap_or(true);
        let landscape: bool = d
            .get_item("landscape")?
            .map(|v| v.extract())
            .transpose()?
            .unwrap_or(true);
        let paper_size: u8 = d
            .get_item("paper_size")?
            .map(|v| v.extract())
            .transpose()?
            .unwrap_or(9);
        let fit_to_page: bool = d
            .get_item("fit_to_page")?
            .map(|v| v.extract())
            .transpose()?
            .unwrap_or(false);
        let fit_to_width: u16 = d
            .get_item("fit_to_width")?
            .map(|v| v.extract())
            .transpose()?
            .unwrap_or(1);
        let fit_to_height: u16 = d
            .get_item("fit_to_height")?
            .map(|v| v.extract())
            .transpose()?
            .unwrap_or(0);
        let (mut freeze_row, mut freeze_col): (u32, u16) = (0, 0);
        if let Some(fp_any) = d.get_item("freeze_panes")? {
            if !fp_any.is_none() {
                let fp_str: String = fp_any.extract()?;
                let (fr, fc) = parse_a1_freeze_panes(&fp_str);
                freeze_row = fr;
                freeze_col = fc;
            }
        }
        if let Some(v) = d.get_item("freeze_row")? {
            if !v.is_none() {
                freeze_row = v.extract()?;
            }
        }
        if let Some(v) = d.get_item("freeze_col")? {
            if !v.is_none() {
                freeze_col = v.extract()?;
            }
        }
        let col_widths: Vec<(u16, f64)> = d
            .get_item("col_widths")?
            .map(|v| v.extract())
            .transpose()?
            .unwrap_or_default();
        let row_heights: Vec<(u32, f64)> = d
            .get_item("row_heights")?
            .map(|v| v.extract())
            .transpose()?
            .unwrap_or_default();
        let merges: Vec<(u32, u16, u32, u16)> = d
            .get_item("merges")?
            .map(|v| v.extract())
            .transpose()?
            .unwrap_or_default();

        let mut cells: Vec<(u32, u16, cyelec_xlsx::CellValue, Option<usize>)> = Vec::new();
        if let Some(cells_any) = d.get_item("cells")? {
            let cells_list = cells_any
                .downcast::<PyList>()
                .map_err(|_| PyValueError::new_err("sheet cells must be a list"))?;
            cells.reserve(cells_list.len());
            for entry in cells_list.iter() {
                let row: u32 = entry.get_item(0)?.extract()?;
                let col: u16 = entry.get_item(1)?.extract()?;
                let val = parse_cell_val(&entry.get_item(2)?)?;
                let style_idx: Option<usize> = entry.get_item(3)?.extract()?;
                cells.push((row, col, val, style_idx));
            }
        } else if let Some(rows_any) = d.get_item("rows")? {
            let rows_list = rows_any
                .downcast::<PyList>()
                .map_err(|_| PyValueError::new_err("sheet rows must be a list"))?;
            for (r_idx, row_item) in rows_list.iter().enumerate() {
                for (c_idx, val_item) in row_item.try_iter()?.enumerate() {
                    let val = parse_cell_val(&val_item?)?;
                    cells.push((r_idx as u32, c_idx as u16, val, None));
                }
            }
        }

        sheets.push(cyelec_xlsx::SheetSpec {
            title,
            show_gridlines,
            landscape,
            paper_size,
            fit_to_page,
            fit_to_width,
            fit_to_height,
            freeze_row,
            freeze_col,
            col_widths,
            row_heights,
            merges,
            cells,
        });
    }

    py.allow_threads(|| cyelec_xlsx::write_workbook_xlsx(Path::new(&path), &styles, &sheets))
        .map_err(PyIOError::new_err)
}

// ============================================================================
// Root PyModule registration
// ============================================================================

#[pymodule]
fn cyelec_core(py: Python<'_>, m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("__version__", env!("CARGO_PKG_VERSION"))?;

    let sys_modules = py.import("sys")?.getattr("modules")?;

    let geom_mod = PyModule::new(py, "geom")?;
    geom_mod.add_class::<PyPointHashGrid2D>()?;
    geom_mod.add_function(wrap_pyfunction!(orient_edge_inward, &geom_mod)?)?;
    geom_mod.add_function(wrap_pyfunction!(compute_smart_wall_angle_deg, &geom_mod)?)?;
    geom_mod.add_function(wrap_pyfunction!(extract_axis_rectangles, &geom_mod)?)?;
    geom_mod.add_function(wrap_pyfunction!(strip_interior_pergola_rafters, &geom_mod)?)?;
    geom_mod.add_function(wrap_pyfunction!(extract_wall_cavities_multi, &geom_mod)?)?;
    m.add_submodule(&geom_mod)?;
    sys_modules.set_item("cyelec_core.geom", &geom_mod)?;

    let routing_mod = PyModule::new(py, "routing")?;
    routing_mod.add_function(wrap_pyfunction!(route_batch, &routing_mod)?)?;
    routing_mod.add_function(wrap_pyfunction!(route_batch_checked, &routing_mod)?)?;
    routing_mod.add_function(wrap_pyfunction!(compute_ring_kirchhoff, &routing_mod)?)?;
    routing_mod.add_function(wrap_pyfunction!(
        compute_radial_distributed_metrics,
        &routing_mod
    )?)?;
    m.add_submodule(&routing_mod)?;
    sys_modules.set_item("cyelec_core.routing", &routing_mod)?;

    let balancer_mod = PyModule::new(py, "balancer")?;
    balancer_mod.add_function(wrap_pyfunction!(solve_exact_3phase_bnb, &balancer_mod)?)?;
    m.add_submodule(&balancer_mod)?;
    sys_modules.set_item("cyelec_core.balancer", &balancer_mod)?;

    let dxf_mod = PyModule::new(py, "dxf_stream")?;
    dxf_mod.add_function(wrap_pyfunction!(preflight_scan_dxf, &dxf_mod)?)?;
    dxf_mod.add_function(wrap_pyfunction!(sanitize_dxf_file, &dxf_mod)?)?;
    dxf_mod.add_function(wrap_pyfunction!(stream_extract_entities, &dxf_mod)?)?;
    m.add_submodule(&dxf_mod)?;
    sys_modules.set_item("cyelec_core.dxf_stream", &dxf_mod)?;

    let pdf_mod = PyModule::new(py, "pdf")?;
    pdf_mod.add_function(wrap_pyfunction!(svg_to_pdf_bytes, &pdf_mod)?)?;
    pdf_mod.add_function(wrap_pyfunction!(svg_pages_to_pdf_bytes, &pdf_mod)?)?;
    m.add_submodule(&pdf_mod)?;
    sys_modules.set_item("cyelec_core.pdf", &pdf_mod)?;

    let xlsx_mod = PyModule::new(py, "xlsx")?;
    xlsx_mod.add_function(wrap_pyfunction!(write_workbook_xlsx, &xlsx_mod)?)?;
    m.add_submodule(&xlsx_mod)?;
    sys_modules.set_item("cyelec_core.xlsx", &xlsx_mod)?;

    Ok(())
}
