"""Phase 1, Phase 2, and Phase 3 turnkey Cyprus EAC & tender deliverable exporters.

Import DAG invariant: sits strictly below ``cyelec.pipeline``.
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from cyelec.ingest.dwg_bridge import convert_dwg_to_dxf
from cyelec.models.electrical import ElectricalDesignResult
from cyelec.models.spatial import Phase2DesignResult, SpatialLayoutResult
from cyelec.render.board_designs import export_board_designs_deliverables
from cyelec.render.calc_report import export_calc_reports
from cyelec.render.cyprus_sheets import export_cyprus_sheets_deliverables
from cyelec.render.details_dxf import export_details_notes
from cyelec.render.eac_forms import export_eac_application_form
from cyelec.render.eac_pack import (
    FileDigestCache,
    render_eac_submission_pack_html,
    write_deliverables_manifest,
)
from cyelec.render.floorplan_svg import render_floorplan_svg
from cyelec.render.layout_dxf import (
    export_electrical_layout_dxf,
    export_phase3_discipline_dxfs,
)
from cyelec.render.pdf_export import (
    export_html_files_to_pdf_batch,
    export_html_to_pdf,
    export_svg_pages_to_pdf,
    export_svg_sheet_to_pdf,
    export_svg_sheets_to_pdf_batch,
)
from cyelec.render.qet_bridge import export_qet_project, render_qet_via_subprocess
from cyelec.render.riser_dxf import export_riser_and_db_deliverables
from cyelec.render.schedule_xlsx import (
    export_boq_csv,
    export_load_schedule_csv,
    export_load_schedule_xlsx,
)
from cyelec.render.selectivity_svg import export_selectivity_deliverables
from cyelec.render.site_plan_dxf import export_site_plan_deliverables
from cyelec.render.sld import export_sld_deliverables
from cyelec.render.tender_boq_xlsx import export_tender_boq_10section_xlsx
from cyelec.session_cache import get_or_convert_dwg_to_dxf


def export_phase1_deliverables(
    result: ElectricalDesignResult,
    out_dir: Path,
    *,
    spatial: SpatialLayoutResult | None = None,
    include_xlsx: bool = True,
    export_load_schedule_xlsx_fn: Callable[..., Path] = export_load_schedule_xlsx,
) -> dict[str, Path]:
    """Write JSON snapshot, formula-backed Excel, CSVs, Markdown, and A4-landscape HTML outputs."""
    out_dir.mkdir(parents=True, exist_ok=True)

    json_path = out_dir / "design_result.json"
    csv_path = out_dir / "load_schedule.csv"
    boq_csv_path = out_dir / "boq.csv"
    md_path = out_dir / "calc_report.md"
    html_path = out_dir / "calc_report.html"

    json_path.write_text(result.model_dump_json(indent=2), encoding="utf-8")
    outputs: dict[str, Path] = {"json": json_path}
    if include_xlsx:
        xlsx_path = out_dir / "load_schedule.xlsx"
        export_load_schedule_xlsx_fn(result, xlsx_path, spatial=spatial)
        outputs["xlsx"] = xlsx_path
    export_load_schedule_csv(result, csv_path)
    export_boq_csv(result, boq_csv_path)
    export_calc_reports(result, md_path, html_path)

    outputs["csv"] = csv_path
    outputs["boq_csv"] = boq_csv_path
    outputs["md"] = md_path
    outputs["html"] = html_path
    return outputs


def export_phase2_deliverables(
    result: Phase2DesignResult,
    out_dir: Path,
    *,
    source_dxf_path: Path | None = None,
    allowed_underlay_dir: Path | None = None,
    export_load_schedule_xlsx_fn: Callable[..., Path] = export_load_schedule_xlsx,
    export_electrical_layout_dxf_fn: Callable[..., Path] = export_electrical_layout_dxf,
) -> dict[str, Path]:
    """Write all Phase 1 deliverables plus spatial_layout.json and electrical_layout.dxf."""
    outputs = export_phase1_deliverables(
        result.design,
        out_dir,
        spatial=result.spatial,
        export_load_schedule_xlsx_fn=export_load_schedule_xlsx_fn,
    )

    spatial_json = out_dir / "spatial_layout.json"
    layout_dxf = out_dir / "electrical_layout.dxf"

    spatial_json.write_text(result.spatial.model_dump_json(indent=2), encoding="utf-8")
    export_electrical_layout_dxf_fn(
        result,
        layout_dxf,
        source_dxf_path=source_dxf_path,
        allowed_underlay_dir=allowed_underlay_dir,
    )

    outputs["spatial_json"] = spatial_json
    outputs["layout_dxf"] = layout_dxf
    return outputs


def _export_eac_pack_pdf(
    result: Phase2DesignResult,
    out_dir: Path,
    pack_html_path: Path,
    outputs: dict[str, Path],
    digest_cache: FileDigestCache,
) -> Path | None:
    """Build ``eac_submission_pack.pdf`` by merging rendered E-100/E-201 PDFs when possible."""
    out_pdf = out_dir / "eac_submission_pack.pdf"
    e100_pdf = outputs.get("e100_combined_pdf")
    e201_pdf = outputs.get("e201_sld_pdf")
    if e100_pdf is not None and e201_pdf is not None and e100_pdf.is_file() and e201_pdf.is_file():
        import importlib

        try:
            pdfium = importlib.import_module("pypdfium2")
        except Exception:
            pdfium = None
        if pdfium is not None:
            cover_html = out_dir / "_eac_pack_cover.html"
            cover_pdf = out_dir / "_eac_pack_cover.pdf"
            try:
                cover_html.write_text(
                    render_eac_submission_pack_html(
                        result,
                        sld_svg="",
                        floorplan_svg=None,
                        deliverables=outputs,
                        digest_cache=digest_cache,
                        include_inline_svgs=False,
                    ),
                    encoding="utf-8",
                )
                rendered_cover, _ = export_html_to_pdf(cover_html, cover_pdf)
                if rendered_cover is not None and rendered_cover.is_file():
                    from cyelec.ingest.pdf_pdfium_extract import PDFIUM_LOCK

                    with PDFIUM_LOCK:
                        merged = pdfium.PdfDocument(str(rendered_cover))
                        try:
                            for sheet_pdf in (e100_pdf, e201_pdf):
                                src_doc = pdfium.PdfDocument(str(sheet_pdf))
                                try:
                                    merged.import_pages(src_doc)
                                finally:
                                    src_doc.close()
                            merged.save(str(out_pdf))
                        finally:
                            merged.close()
                    return out_pdf
            finally:
                cover_html.unlink(missing_ok=True)
                cover_pdf.unlink(missing_ok=True)
    pack_pdf, _ = export_html_to_pdf(pack_html_path, out_pdf)
    return pack_pdf


_ORIG_EXPORT_ELECTRICAL_LAYOUT_DXF = export_electrical_layout_dxf
_ORIG_EXPORT_EAC_APPLICATION_FORM = export_eac_application_form


def _export_phase3_pdfs(
    result: Phase2DesignResult,
    out_dir: Path,
    *,
    outputs: dict[str, Path],
    pack_html_path: Path,
    digest_cache: FileDigestCache,
    include_per_floor_pdfs: bool,
    distinct_floors: list[str],
    per_floor_pdf_targets: list[tuple[str, Path, str]],
    export_svg_sheet_to_pdf_fn: Callable[..., Any] = export_svg_sheet_to_pdf,
) -> None:
    """Render all Phase 3 SVG sheets (Rust batch) and HTML/AcroForm PDFs (parallel pool)."""
    from cyelec.floors import safe_floor_slug
    from cyelec.render.eac_acroform import (
        render_eac_edd516_acroform_html,
        render_hmy_58_18_1_acroform_html,
    )
    from cyelec.render.paper import select_schematic_paper

    per_floor_e100_pdfs: list[tuple[str, Path, str]] = []
    if include_per_floor_pdfs and len(distinct_floors) >= 2:
        for flr in distinct_floors:
            slug = safe_floor_slug(flr)
            slug_l = slug.lower()
            flr_e100_key = f"e100_combined_{slug_l}_svg"
            if flr_e100_key in outputs:
                per_floor_e100_pdfs.append(
                    (
                        f"e100_combined_{slug_l}_pdf",
                        outputs[flr_e100_key],
                        f"E100_combined_{slug}.pdf",
                    )
                )

    pref_paper = result.design.paper_size
    sld_paper = select_schematic_paper(
        preferred_paper=pref_paper,
        circuit_count=len(result.design.circuits),
        board_count=max(1, len(result.design.din_rail_boards)),
        sheet_kind="sld",
    )
    riser_paper = select_schematic_paper(
        preferred_paper=pref_paper,
        board_count=max(1, len(result.design.din_rail_boards)),
        sheet_kind="riser",
    )
    site_paper = select_schematic_paper(preferred_paper=pref_paper, sheet_kind="site")
    det_paper = select_schematic_paper(preferred_paper=pref_paper, sheet_kind="details")
    sel_paper = select_schematic_paper(preferred_paper=pref_paper, sheet_kind="selectivity")

    active_per_floor_targets = per_floor_pdf_targets if include_per_floor_pdfs else []
    pdf_targets: list[tuple[str, Path, str, str, bool]] = [
        (
            "e100_combined_pdf",
            outputs["floorplan_svg"],
            "E100_combined_layout.pdf",
            "A3 landscape",
            True,
        ),
        (
            "e101_lighting_pdf",
            outputs["e101_lighting_svg"],
            "E101_lighting_layout.pdf",
            "A3 landscape",
            True,
        ),
        (
            "e101_lighting_heatmap_pdf",
            outputs["e101_lighting_heatmap_svg"],
            "E101_lighting_heatmap.pdf",
            "A3 landscape",
            True,
        ),
        (
            "e102_power_pdf",
            outputs["e102_power_svg"],
            "E102_power_layout.pdf",
            "A3 landscape",
            True,
        ),
        (
            "e103_elv_pdf",
            outputs["e103_elv_svg"],
            "E103_elv_layout.pdf",
            "A3 landscape",
            True,
        ),
        *[(k, p, n, "A3 landscape", True) for k, p, n in per_floor_e100_pdfs],
        *[(k, p, n, "A3 landscape", True) for k, p, n in active_per_floor_targets],
        (
            "e104_site_pdf",
            outputs["e104_site_svg"],
            "E104_site_earthing_plan.pdf",
            f"{site_paper.code} landscape",
            True,
        ),
        (
            "e201_sld_pdf",
            outputs["e201_sld_svg"],
            "E201_single_line_diagram.pdf",
            f"{sld_paper.code} landscape",
            True,
        ),
        (
            "e202_riser_pdf",
            outputs["e202_riser_svg"],
            "E202_riser_and_db_layout.pdf",
            f"{riser_paper.code} landscape",
            True,
        ),
        (
            "e301_details_pdf",
            outputs["e301_details_svg"],
            "E301_details_notes.pdf",
            f"{det_paper.code} landscape",
            True,
        ),
    ]
    if "e105_paired_lp_svg" in outputs and "e105_paired_lp_pdf" not in outputs:
        pdf_targets.append(
            (
                "e105_paired_lp_pdf",
                outputs["e105_paired_lp_svg"],
                "E105_lighting_power_pair.pdf",
                "A3 landscape",
                False,
            )
        )
    if "e106_roof_solar_svg" in outputs and "e106_roof_solar_pdf" not in outputs:
        pdf_targets.append(
            (
                "e106_roof_solar_pdf",
                outputs["e106_roof_solar_svg"],
                "E106_roof_solar_tanks.pdf",
                "A3 landscape",
                True,
            )
        )
    if "e203_selectivity_svg" in outputs and "e203_selectivity_pdf" not in outputs:
        pdf_targets.append(
            (
                "e203_selectivity_pdf",
                outputs["e203_selectivity_svg"],
                "E203_selectivity_curves.pdf",
                f"{sel_paper.code} landscape",
                True,
            )
        )

    # 1. Unified Rust GIL-released ThreadPool batch for all SVG drawing sheets
    pdf_results = export_svg_sheets_to_pdf_batch(
        [
            (src_svg, out_dir / out_name, pg_size, halo)
            for _k, src_svg, out_name, pg_size, halo in pdf_targets
        ],
        sheet_exporter=export_svg_sheet_to_pdf_fn,
    )
    for (key, _src, _name, _pg, _halo), pdf_p in zip(pdf_targets, pdf_results, strict=True):
        if pdf_p is not None:
            outputs[key] = pdf_p

    # Multi-page per-board E-201 SLD PDF (in-process Rust svg_pages_to_pdf_bytes)
    per_board_svgs = [
        p.read_text(encoding="utf-8")
        for k, p in sorted(outputs.items())
        if k.startswith("e201_sld_") and k.endswith("_svg") and k != "e201_sld_svg"
    ]
    if per_board_svgs and "e201_per_board_slds_pdf" not in outputs:
        pb_pdf, _ = export_svg_pages_to_pdf(
            per_board_svgs,
            out_dir / "E201_per_board_SLDs.pdf",
            page_size="A3 landscape",
        )
        if pb_pdf is not None:
            outputs["e201_per_board_slds_pdf"] = pb_pdf

    # 2. Parallel WeasyPrint HTML & Fillable AcroForm PDF compilation (spawned process pool)
    temp_htmls: list[Path] = []
    html_jobs: list[tuple[str, Path, Path, bool]] = [
        ("calc_report_pdf", outputs["html"], out_dir / "calc_report.pdf", False),
    ]
    if "eac_form_html" in outputs and "eac_form_pdf" not in outputs:
        html_jobs.append(
            ("eac_form_pdf", outputs["eac_form_html"], out_dir / "eac_application_form.pdf", False)
        )

    edd_tmp = out_dir / "_tmp_eac_edd516_acroform.html"
    edd_tmp.write_text(render_eac_edd516_acroform_html(result), encoding="utf-8")
    temp_htmls.append(edd_tmp)
    html_jobs.append(
        (
            "eac_form_edd516_fillable_pdf",
            edd_tmp,
            out_dir / "EAC_Form_EDD516_EDD707_Fillable.pdf",
            True,
        )
    )

    hmy_tmp = out_dir / "_tmp_hmy_58_18_1_acroform.html"
    hmy_tmp.write_text(render_hmy_58_18_1_acroform_html(result), encoding="utf-8")
    temp_htmls.append(hmy_tmp)
    html_jobs.append(
        (
            "hmy_58_18_1_fillable_pdf",
            hmy_tmp,
            out_dir / "HMY_58_18_1_Certificate_Fillable.pdf",
            True,
        )
    )

    # Pre-compile EAC pack cover HTML in the same parallel WeasyPrint batch when merging
    e100_pdf = outputs.get("e100_combined_pdf")
    e201_pdf = outputs.get("e201_sld_pdf")
    can_merge_cover = (
        e100_pdf is not None and e201_pdf is not None and e100_pdf.is_file() and e201_pdf.is_file()
    )
    cover_html = out_dir / "_eac_pack_cover.html"
    cover_pdf = out_dir / "_eac_pack_cover.pdf"
    if can_merge_cover:
        cover_html.write_text(
            render_eac_submission_pack_html(
                result,
                sld_svg="",
                floorplan_svg=None,
                deliverables=outputs,
                digest_cache=digest_cache,
                include_inline_svgs=False,
            ),
            encoding="utf-8",
        )
        temp_htmls.append(cover_html)
        html_jobs.append(("_cover", cover_html, cover_pdf, False))

    try:
        html_results = export_html_files_to_pdf_batch(
            [(h, p, forms) for _k, h, p, forms in html_jobs],
            html_exporter=export_html_to_pdf,
        )
        rendered_cover: Path | None = None
        for (key, _h, _p, _forms), pdf_out in zip(html_jobs, html_results, strict=True):
            if key == "_cover":
                rendered_cover = pdf_out
            elif pdf_out is not None:
                outputs[key] = pdf_out

        # Merge cover + E-100 + E-201 into eac_submission_pack.pdf (or fall back cleanly)
        pack_pdf: Path | None = None
        if can_merge_cover and rendered_cover is not None and rendered_cover.is_file():
            import importlib

            try:
                pdfium = importlib.import_module("pypdfium2")
            except Exception:
                pdfium = None
            if pdfium is not None and e100_pdf is not None and e201_pdf is not None:
                from cyelec.ingest.pdf_pdfium_extract import PDFIUM_LOCK

                out_pack_pdf = out_dir / "eac_submission_pack.pdf"
                with PDFIUM_LOCK:
                    merged = pdfium.PdfDocument(str(rendered_cover))
                    try:
                        for sheet_pdf in (e100_pdf, e201_pdf):
                            src_doc = pdfium.PdfDocument(str(sheet_pdf))
                            try:
                                merged.import_pages(src_doc)
                            finally:
                                src_doc.close()
                        merged.save(str(out_pack_pdf))
                    finally:
                        merged.close()
                pack_pdf = out_pack_pdf
        if pack_pdf is None:
            pack_pdf = _export_eac_pack_pdf(result, out_dir, pack_html_path, outputs, digest_cache)
        if pack_pdf is not None:
            outputs["eac_pack_pdf"] = pack_pdf
    finally:
        for tmp in temp_htmls:
            tmp.unlink(missing_ok=True)
        cover_pdf.unlink(missing_ok=True)


def export_phase3_deliverables(
    result: Phase2DesignResult,
    out_dir: Path,
    *,
    run_qet_subprocess: bool = False,
    export_pdf: bool = False,
    include_per_floor_pdfs: bool = True,
    source_dxf_path: Path | None = None,
    allowed_underlay_dir: Path | None = None,
    export_load_schedule_xlsx_fn: Callable[..., Path] = export_load_schedule_xlsx,
    export_electrical_layout_dxf_fn: Callable[..., Path] = export_electrical_layout_dxf,
    export_eac_application_form_fn: Callable[..., dict[str, Path]] = export_eac_application_form,
    export_svg_sheet_to_pdf_fn: Callable[..., Any] = export_svg_sheet_to_pdf,
    convert_dwg_to_dxf_fn: Callable[..., Any] = convert_dwg_to_dxf,
) -> dict[str, Path]:
    """Write complete Turnkey Cyprus EAC & Tender Pack: E-100..E-301 DXF/SVG/PDF + 10-sec BOQ."""
    export_disc_dxf = export_electrical_layout_dxf_fn
    # If the source was a real .dwg file on disk and no pre-converted DXF path was supplied,
    # convert it once inside a scoped temp directory so E-100..E-103 keep the real underlay.
    dwg_ctx: tempfile.TemporaryDirectory[str] | None = None
    resolved_dxf = source_dxf_path
    eff_allowed_dir = allowed_underlay_dir
    if resolved_dxf is None:
        raw_src = result.design.building.source_file
        if raw_src and "," not in raw_src:
            src_p = Path(raw_src)
            allowed_dwg = True
            if allowed_underlay_dir is not None:
                try:
                    allowed_dwg = src_p.resolve().is_relative_to(allowed_underlay_dir.resolve())
                except OSError:
                    allowed_dwg = False
            if allowed_dwg and src_p.is_file() and src_p.suffix.lower() == ".dwg":
                try:
                    dwg_ctx = tempfile.TemporaryDirectory(prefix="cyelec_dwg_underlay_")
                    resolved_dxf, _ = get_or_convert_dwg_to_dxf(
                        src_p,
                        Path(dwg_ctx.name),
                        convert_fn=convert_dwg_to_dxf_fn,
                    )
                    eff_allowed_dir = Path(dwg_ctx.name)
                except Exception:
                    if dwg_ctx is not None:
                        dwg_ctx.cleanup()
                        dwg_ctx = None
                    resolved_dxf = None

    try:
        if export_disc_dxf is _ORIG_EXPORT_ELECTRICAL_LAYOUT_DXF:
            # Parse the architectural DXF underlay ONCE across all 4 discipline DXFs
            outputs = export_phase1_deliverables(
                result.design,
                out_dir,
                spatial=result.spatial,
                export_load_schedule_xlsx_fn=export_load_schedule_xlsx_fn,
            )
            spatial_json = out_dir / "spatial_layout.json"
            spatial_json.write_text(result.spatial.model_dump_json(indent=2), encoding="utf-8")
            outputs["spatial_json"] = spatial_json
            outputs.update(
                export_phase3_discipline_dxfs(
                    result,
                    out_dir,
                    source_dxf_path=resolved_dxf,
                    allowed_underlay_dir=eff_allowed_dir,
                )
            )
        else:
            outputs = export_phase2_deliverables(
                result,
                out_dir,
                source_dxf_path=resolved_dxf,
                allowed_underlay_dir=eff_allowed_dir,
                export_load_schedule_xlsx_fn=export_load_schedule_xlsx_fn,
                export_electrical_layout_dxf_fn=export_disc_dxf,
            )
            e101_dxf = export_disc_dxf(
                result,
                out_dir / "E101_lighting_layout.dxf",
                source_dxf_path=resolved_dxf,
                discipline="lighting",
                allowed_underlay_dir=eff_allowed_dir,
            )
            e102_dxf = export_disc_dxf(
                result,
                out_dir / "E102_power_layout.dxf",
                source_dxf_path=resolved_dxf,
                discipline="power",
                allowed_underlay_dir=eff_allowed_dir,
            )
            e103_dxf = export_disc_dxf(
                result,
                out_dir / "E103_elv_layout.dxf",
                source_dxf_path=resolved_dxf,
                discipline="elv",
                allowed_underlay_dir=eff_allowed_dir,
            )
            outputs["e101_lighting_dxf"] = e101_dxf
            outputs["e102_power_dxf"] = e102_dxf
            outputs["e103_elv_dxf"] = e103_dxf

        # Defer EAC form HTML->PDF to parallel WeasyPrint batch when unpatched
        defer_eac_pdf = export_pdf and (
            export_eac_application_form_fn is _ORIG_EXPORT_EAC_APPLICATION_FORM
        )
        eac_form_outputs = export_eac_application_form_fn(
            result, out_dir, export_pdf=(export_pdf and not defer_eac_pdf)
        )
        outputs.update(eac_form_outputs)
    finally:
        if dwg_ctx is not None:
            dwg_ctx.cleanup()

    # Vector SVG Sheets: E-101 Lighting (+ 2D Lux Heatmap), E-102 Power, E-103 ELV, E-100 Combined
    e101_svg_path = out_dir / "E101_lighting_layout.svg"
    e101_svg_path.write_text(
        render_floorplan_svg(result, discipline="lighting", apply_export_layers=True),
        encoding="utf-8",
    )
    outputs["e101_lighting_svg"] = e101_svg_path

    e101_hm_path = out_dir / "E101_lighting_heatmap.svg"
    e101_hm_path.write_text(
        render_floorplan_svg(
            result, discipline="lighting", show_lux_heatmap=True, apply_export_layers=True
        ),
        encoding="utf-8",
    )
    outputs["e101_lighting_heatmap_svg"] = e101_hm_path

    e102_svg_path = out_dir / "E102_power_layout.svg"
    e102_svg_path.write_text(
        render_floorplan_svg(result, discipline="power", apply_export_layers=True),
        encoding="utf-8",
    )
    outputs["e102_power_svg"] = e102_svg_path

    e103_svg_path = out_dir / "E103_elv_layout.svg"
    e103_svg_path.write_text(
        render_floorplan_svg(result, discipline="elv", apply_export_layers=True),
        encoding="utf-8",
    )
    outputs["e103_elv_svg"] = e103_svg_path

    floorplan_svg_path = out_dir / "floorplan_overlay.svg"
    floorplan_svg_text = render_floorplan_svg(
        result, discipline="combined", apply_export_layers=True
    )
    floorplan_svg_path.write_text(floorplan_svg_text, encoding="utf-8")
    outputs["floorplan_svg"] = floorplan_svg_path

    # Dedicated Per-Floor Electrical Plans (ISO 128 / ETEK: E-100-GF, E-101-1F, etc.)
    from cyelec.floors import ordered_building_floors, safe_floor_slug

    distinct_floors = ordered_building_floors(result.design.building)
    per_floor_pdf_targets: list[tuple[str, Path, str]] = []
    if len(distinct_floors) >= 2:
        for flr in distinct_floors:
            slug = safe_floor_slug(flr)
            slug_l = slug.lower()
            flr_e100 = out_dir / f"E100_combined_{slug}.svg"
            flr_e100.write_text(
                render_floorplan_svg(
                    result, discipline="combined", floor=flr, apply_export_layers=True
                ),
                encoding="utf-8",
            )
            outputs[f"e100_combined_{slug_l}_svg"] = flr_e100

            flr_e101 = out_dir / f"E101_lighting_{slug}.svg"
            flr_e101.write_text(
                render_floorplan_svg(
                    result, discipline="lighting", floor=flr, apply_export_layers=True
                ),
                encoding="utf-8",
            )
            outputs[f"e101_lighting_{slug_l}_svg"] = flr_e101

            flr_e101_hm = out_dir / f"E101_lighting_heatmap_{slug}.svg"
            flr_e101_hm.write_text(
                render_floorplan_svg(
                    result,
                    discipline="lighting",
                    show_lux_heatmap=True,
                    floor=flr,
                    apply_export_layers=True,
                ),
                encoding="utf-8",
            )
            outputs[f"e101_lighting_heatmap_{slug_l}_svg"] = flr_e101_hm

            flr_e102 = out_dir / f"E102_power_{slug}.svg"
            flr_e102.write_text(
                render_floorplan_svg(
                    result, discipline="power", floor=flr, apply_export_layers=True
                ),
                encoding="utf-8",
            )
            outputs[f"e102_power_{slug_l}_svg"] = flr_e102

            flr_e103 = out_dir / f"E103_elv_{slug}.svg"
            flr_e103.write_text(
                render_floorplan_svg(result, discipline="elv", floor=flr, apply_export_layers=True),
                encoding="utf-8",
            )
            outputs[f"e103_elv_{slug_l}_svg"] = flr_e103

            per_floor_pdf_targets.extend(
                [
                    (f"e101_lighting_{slug_l}_pdf", flr_e101, f"E101_lighting_{slug}.pdf"),
                    (
                        f"e101_lighting_heatmap_{slug_l}_pdf",
                        flr_e101_hm,
                        f"E101_lighting_heatmap_{slug}.pdf",
                    ),
                    (f"e102_power_{slug_l}_pdf", flr_e102, f"E102_power_{slug}.pdf"),
                    (f"e103_elv_{slug_l}_pdf", flr_e103, f"E103_elv_{slug}.pdf"),
                ]
            )

    # E-104 Site Works, Underground Trenching, Earthing & IEC 62305-2 LPS
    site_out = export_site_plan_deliverables(result, out_dir)
    outputs.update(site_out)

    # E-201 Single-Line Diagram (plus backward-compatible single_line_diagram.* copies)
    sld_svg_path = out_dir / "single_line_diagram.svg"
    sld_dxf_path = out_dir / "single_line_diagram.dxf"
    e201_svg_path = out_dir / "E201_single_line_diagram.svg"
    e201_dxf_path = out_dir / "E201_single_line_diagram.dxf"
    qet_path = out_dir / "single_line_diagram.qet"

    export_sld_deliverables(result.design, sld_svg_path, sld_dxf_path)
    e201_svg_path.write_bytes(sld_svg_path.read_bytes())
    e201_dxf_path.write_bytes(sld_dxf_path.read_bytes())
    export_qet_project(result.design, qet_path)

    outputs["sld_svg"] = sld_svg_path
    outputs["sld_dxf"] = sld_dxf_path
    outputs["e201_sld_svg"] = e201_svg_path
    outputs["e201_sld_dxf"] = e201_dxf_path
    outputs["sld_qet"] = qet_path

    # E-105 Paired Side-by-Side L+P A3, E-106 Roof Solar Tanks/Garden, & Per-Board E-201 SLDs
    # Defer individual SVG->PDF passes into unified Rust SVG batch inside _export_phase3_pdfs
    cyprus_out = export_cyprus_sheets_deliverables(
        result,
        out_dir,
        export_pdf=False,
        lighting_svg=e101_svg_path.read_text(encoding="utf-8"),
        power_svg=e102_svg_path.read_text(encoding="utf-8"),
    )
    outputs.update(cyprus_out)

    # E-202 Vertical Riser Diagram & Physical 18mm DIN-Rail DB Elevation + Selectivity
    riser_out = export_riser_and_db_deliverables(result, out_dir)
    outputs.update(riser_out)

    # E-203 Log-Log Time-Current (I-t) Selectivity & IEC 60909 Coordination Sheet
    sel_out = export_selectivity_deliverables(result, out_dir, export_pdf=False)
    outputs.update(sel_out)

    # E-204 Main & Secondary Distribution Board Front Elevations, IEC 61439 Specs & Door Schedules
    boards_out = export_board_designs_deliverables(result, out_dir, export_pdf=export_pdf)
    outputs.update(boards_out)

    # E-301 Construction Details, Earthing/Meter/Wet-Zone Sections & General Notes
    details_out = export_details_notes(result, out_dir)
    outputs.update(details_out)

    # Full 10/11-Section Cyprus Tender BOQ (Summary + Engineer Priced Estimate + Blank Contractor)
    tender_boq_path = out_dir / "tender_boq_10section.xlsx"
    export_tender_boq_10section_xlsx(result.design, tender_boq_path)
    outputs["tender_boq_xlsx"] = tender_boq_path

    # Two-way IFC4 3D Electrical BIM Export (Revit / ArchiCAD / BIMcollab)
    from cyelec.render.ifc_export import export_electrical_ifc

    ifc_path = export_electrical_ifc(result, out_dir / "electrical_model.ifc")
    if ifc_path is not None:
        outputs["electrical_ifc"] = ifc_path

    if run_qet_subprocess:
        qet_status = render_qet_via_subprocess(qet_path, out_dir / "qet_render", fmt="svg")
        if qet_status.rendered_output_path is not None:
            outputs["qet_rendered_svg"] = qet_status.rendered_output_path

    digest_cache: FileDigestCache = {}
    pack_html_path = out_dir / "eac_submission_pack.html"
    pack_html_path.write_text(
        render_eac_submission_pack_html(
            result,
            sld_svg=sld_svg_path.read_text(encoding="utf-8"),
            floorplan_svg=floorplan_svg_text,
            deliverables=outputs,
            digest_cache=digest_cache,
        ),
        encoding="utf-8",
    )
    outputs["eac_pack_html"] = pack_html_path

    if export_pdf:
        _export_phase3_pdfs(
            result,
            out_dir,
            outputs=outputs,
            pack_html_path=pack_html_path,
            digest_cache=digest_cache,
            include_per_floor_pdfs=include_per_floor_pdfs,
            distinct_floors=distinct_floors,
            per_floor_pdf_targets=per_floor_pdf_targets,
            export_svg_sheet_to_pdf_fn=export_svg_sheet_to_pdf_fn,
        )

    manifest_path = out_dir / "manifest.json"
    write_deliverables_manifest(result, outputs, manifest_path, digest_cache=digest_cache)
    outputs["manifest_json"] = manifest_path
    return outputs
