"""Bounded 3-Stage Hybrid Neuro-Symbolic Architectural Plan-to-CAD Orchestrator.

Coordinates:
  Stage 1: Sheet Triage (isolate floorplans, reject elevations/sections/titleblocks)
  Stage 2: Per-Floor Semantic Extraction + Deterministic Vector/Raster Wall-Axis Snapping
  Stage 3: 45%-Opacity Visual Overlay Critic Loop (bounded <= max_critic_rounds, auto-escalates
           once to escalation_model when wall ink alignment < threshold or defects persist)
  Stage 4: Canonical BuildingModel + AutoCAD R2018 DXF + 3-way UI Overlays + ReviewFlags.
"""

from __future__ import annotations

import logging
import tempfile
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
from PIL import Image

from cyelec.ingest.agent.overlay_critic import (
    apply_critic_patches,
    pil_to_jpeg_data_url,
    render_clean_cad_preview_pil,
    render_verification_overlay_pil,
)
from cyelec.ingest.agent.reconstructor import (
    FloorReconstructionDiagnostics,
    export_clean_recreated_dxf_text,
    reconstruct_building_model,
)
from cyelec.ingest.agent.schemas import (
    AgentIngestConfig,
    AgentIngestProvenance,
    AgentIngestResult,
    CriticPatchOp,
    FloorOverlayArtifact,
    FloorViewportHint,
    SemanticBuildingSpec,
    SemanticFloorSpec,
    TokenUsageRecord,
)
from cyelec.ingest.agent.snap_axes import (
    CroppedPlanContext,
    draw_ruler_grid,
    render_dxf_crop_context,
    render_pdf_crop_context,
    render_raster_crop_context,
)
from cyelec.ingest.agent.vlm_provider import (
    AgentIngestUnavailableError,
    DailyBudgetExceededError,
    PlanVisionProvider,
    VertexGeminiProvider,
    load_agent_config_from_env,
)
from cyelec.ingest.dwg_bridge import convert_dwg_to_dxf
from cyelec.models.building import BuildingModel, BuildingType
from cyelec.models.electrical import ReviewFlag, ReviewSeverity

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[str, dict[str, object]], None]

_SUPPORTED_RASTER_EXTS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".webp"})
_SUPPORTED_EXTS: frozenset[str] = frozenset({".pdf", ".dxf", ".dwg"}) | _SUPPORTED_RASTER_EXTS


def _emit(
    cb: ProgressCallback | None,
    stage: str,
    message: str,
    progress_pct: int,
    **extra: object,
) -> None:
    if cb is None:
        return
    payload: dict[str, object] = {
        "stage": stage,
        "message": message,
        "progress_pct": max(0, min(100, progress_pct)),
        **extra,
    }
    cb(stage, payload)


def _prepare_source_path(
    source: Path,
    tmp_dir: Path,
    filename: str | None = None,
) -> tuple[Path, str, list[ReviewFlag]]:
    """Normalize extension and convert .dwg via isolated subprocess if needed."""
    display_name = filename or source.name
    ext = Path(display_name).suffix.lower() or source.suffix.lower()
    if ext not in _SUPPORTED_EXTS:
        raise ValueError(
            f"Unsupported file format '{ext}' for agentic reconstruction. "
            "Supported formats: PDF, DXF, DWG, PNG, JPG, WEBP."
        )
    flags: list[ReviewFlag] = []
    if ext == ".dwg":
        dxf_path, dwg_flag = convert_dwg_to_dxf(source, tmp_dir)
        flags.append(dwg_flag)
        return dxf_path, ".dxf", flags
    return source, ext, flags


def _select_pdf_pages(pdf_path: Path, page_indices: list[int] | None, max_pages: int) -> list[int]:
    from cyelec.ingest.pdf_pdfium_extract import PDFIUM_LOCK

    with PDFIUM_LOCK:
        doc = pdfium.PdfDocument(pdf_path)
        try:
            total = len(doc)
        finally:
            doc.close()
    if total == 0:
        raise ValueError(f"PDF '{pdf_path.name}' contains zero pages.")
    if page_indices:
        valid = [p for p in page_indices if 0 <= p < total]
        if not valid:
            raise ValueError(f"Requested page_indices {page_indices} out of range (pages={total}).")
        return valid[:max_pages]
    return list(range(min(total, max_pages)))


def _render_overview_for_triage(
    active_path: Path,
    ext: str,
    page_index: int,
) -> tuple[Image.Image, list[str]]:
    if ext == ".pdf":
        ctx = render_pdf_crop_context(active_path, page_index=page_index, max_dim=1400)
        return ctx.image, ctx.text_hints
    if ext == ".dxf":
        ctx = render_dxf_crop_context(active_path, max_dim=1400)
        return ctx.image, ctx.text_hints
    ctx = render_raster_crop_context(active_path, max_dim=1400)
    return ctx.image, ctx.text_hints


def _render_floor_context(
    active_path: Path,
    ext: str,
    page_index: int,
    crop_norm: tuple[float, float, float, float],
) -> CroppedPlanContext:
    if ext == ".pdf":
        return render_pdf_crop_context(
            active_path, page_index=page_index, crop_norm=crop_norm, max_dim=1600
        )
    if ext == ".dxf":
        return render_dxf_crop_context(active_path, crop_norm=crop_norm, max_dim=1600)
    return render_raster_crop_context(active_path, crop_norm=crop_norm, max_dim=1600)


def _deduplicate_floor_codes(viewports: list[FloorViewportHint]) -> list[FloorViewportHint]:
    used: set[str] = set()
    out: list[FloorViewportHint] = []
    for idx, vp in enumerate(viewports):
        code = vp.floor.strip() or (f"{idx}F" if idx > 0 else "GF")
        if code in used:
            suffix = 2
            while f"{code}_{suffix}" in used:
                suffix += 1
            code = f"{code}_{suffix}"
        used.add(code)
        out.append(vp.model_copy(update={"floor": code}))
    return out


def _build_artifacts_and_flags(
    model: BuildingModel,
    spec: SemanticBuildingSpec,
    diagnostics: dict[str, FloorReconstructionDiagnostics],
    floor_contexts: dict[str, CroppedPlanContext],
    defects_by_floor: dict[str, list[str]],
    base_flags: list[ReviewFlag],
) -> tuple[list[FloorOverlayArtifact], list[ReviewFlag], bool]:
    overlays: list[FloorOverlayArtifact] = []
    flags = list(base_flags)
    needs_review = False

    for fspec in spec.floors:
        diag = diagnostics.get(fspec.floor)
        ctx = floor_contexts.get(fspec.floor)
        if diag is None or ctx is None:
            continue
        title = (
            f"Floor {fspec.floor} | {diag.rooms} rooms | {diag.area_m2:.1f} m2 | "
            f"Wall Align {diag.wall_ink_alignment_pct:.1f}%"
        )
        overlay_img = render_verification_overlay_pil(
            model, diag, fspec.floor, ctx, title=title, with_grid=False
        )
        clean_cad_img = render_clean_cad_preview_pil(model, fspec.floor)
        low_conf = [rm.raw_label for rm in fspec.rooms if rm.confidence != "high"]
        floor_defects = defects_by_floor.get(fspec.floor, [])

        overlays.append(
            FloorOverlayArtifact(
                floor=fspec.floor,
                page_index=fspec.page_index,
                original_data_url=pil_to_jpeg_data_url(ctx.image),
                overlay_data_url=pil_to_jpeg_data_url(overlay_img),
                clean_cad_data_url=pil_to_jpeg_data_url(clean_cad_img),
                room_count=diag.rooms,
                area_m2=diag.area_m2,
                wall_alignment_pct=diag.wall_ink_alignment_pct,
                scale_residual_pct=diag.scale_residual_pct,
                low_confidence_rooms=low_conf,
                critic_defects=floor_defects,
            )
        )

        if low_conf:
            needs_review = True
            flags.append(
                ReviewFlag(
                    code="AGENT_LOW_CONFIDENCE_ROOMS",
                    severity=ReviewSeverity.WARNING,
                    category="geometry",
                    message=(
                        f"Floor {fspec.floor}: verify uncertain room boundaries/labels "
                        f"({', '.join(low_conf[:6])})."
                    ),
                    requires_etek_signoff=True,
                )
            )
        if diag.scale_residual_pct > 5.0:
            needs_review = True
            flags.append(
                ReviewFlag(
                    code="AGENT_SCALE_RESIDUAL_HIGH",
                    severity=ReviewSeverity.WARNING,
                    category="geometry",
                    message=(
                        f"Floor {fspec.floor}: calibration residual is "
                        f"{diag.scale_residual_pct:.1f}% (>5%). Verify overall scale."
                    ),
                    requires_etek_signoff=True,
                )
            )
        if diag.wall_ink_alignment_pct < 75.0 or floor_defects:
            needs_review = True
            flags.append(
                ReviewFlag(
                    code="AGENT_VISUAL_DIFF_CHECK",
                    severity=ReviewSeverity.WARNING,
                    category="geometry",
                    message=(
                        f"Floor {fspec.floor}: visual overlay alignment "
                        f"{diag.wall_ink_alignment_pct:.1f}%"
                        + (f"; critic noted: {floor_defects[0]}" if floor_defects else ".")
                    ),
                    requires_etek_signoff=True,
                )
            )

    flags.append(
        ReviewFlag(
            code="AGENT_RECONSTRUCTION_SIGN_OFF",
            severity=ReviewSeverity.INFO,
            category="governance",
            message=(
                "Architectural geometry reconstructed via CyElec Hybrid Neuro-Symbolic Agent. "
                "Verify the 45% visual overlay before issuing statutory EAC/ETEK drawings."
            ),
            requires_etek_signoff=True,
        )
    )
    return overlays, flags, needs_review


def _build_provenance(
    provider_name: str,
    usage: list[TokenUsageRecord],
    *,
    escalated: bool,
    critic_rounds_run: int,
    diagnostics: dict[str, FloorReconstructionDiagnostics],
    rejected_views: list[str],
    t0: float,
) -> AgentIngestProvenance:
    models_used = list(dict.fromkeys(u.model for u in usage))
    mean_align = (
        round(
            sum(d.wall_ink_alignment_pct for d in diagnostics.values()) / len(diagnostics),
            1,
        )
        if diagnostics
        else 0.0
    )
    return AgentIngestProvenance(
        provider=provider_name,
        models_used=models_used,
        escalated=escalated,
        critic_rounds_run=critic_rounds_run,
        mean_wall_alignment_pct=mean_align,
        total_input_tokens=sum(u.input_tokens for u in usage),
        total_output_tokens=sum(u.output_tokens for u in usage),
        est_cost_usd=round(sum(u.est_usd for u in usage), 6),
        elapsed_ms=round((time.perf_counter() - t0) * 1000.0),
        usage=usage,
        rejected_views=rejected_views,
    )


def reconstruct_plan_agentic(
    source: Path,
    *,
    filename: str | None = None,
    project_name: str | None = None,
    building_type: BuildingType | None = None,
    config: AgentIngestConfig | None = None,
    provider: PlanVisionProvider | None = None,
    page_indices: list[int] | None = None,
    on_progress: ProgressCallback | None = None,
    tenant_id: str | None = None,
) -> AgentIngestResult:
    """Run the full 3-stage Hybrid Neuro-Symbolic Plan-to-CAD reconstruction loop."""
    t0 = time.perf_counter()
    cfg = config or load_agent_config_from_env()
    if provider is None:
        if cfg.mode == "off":
            raise AgentIngestUnavailableError(
                "Agentic plan reconstruction is disabled (CYELEC_AGENT_INGEST=off)."
            )
        active_provider: PlanVisionProvider = VertexGeminiProvider(cfg, tenant_id=tenant_id)
    else:
        active_provider = provider

    display_name = filename or source.name
    stem_name = (project_name or Path(display_name).stem or "Reconstructed Project")[:200]

    with tempfile.TemporaryDirectory(prefix="cyelec_agent_") as tmp_str:
        tmp_dir = Path(tmp_str)
        _emit(on_progress, "prepare", f"Preparing '{display_name}'...", 5)
        active_path, ext, base_flags = _prepare_source_path(source, tmp_dir, filename=display_name)

        # Stage 1: Sheet Triage across candidate pages
        pages = (
            _select_pdf_pages(active_path, page_indices, cfg.max_floors) if ext == ".pdf" else [0]
        )
        viewports: list[FloorViewportHint] = []
        rejected_views: list[str] = []
        detected_btype = building_type or BuildingType.INDEPENDENT_HOUSE

        def _triage_one(pg: int) -> tuple[int, Any]:
            ov_img, ov_hints = _render_overview_for_triage(active_path, ext, pg)
            ov_grid = draw_ruler_grid(ov_img, step=100)
            triage = active_provider.triage_sheet(
                ov_grid, page_index=pg, filename=display_name, text_hints=ov_hints
            )
            return pg, triage

        if len(pages) > 1:
            _emit(on_progress, "triage", f"Triaging {len(pages)} sheet pages in parallel...", 12)
            with ThreadPoolExecutor(max_workers=min(3, len(pages))) as pool:
                triage_results = list(pool.map(_triage_one, pages))
        else:
            triage_results = []
            for idx, pg in enumerate(pages):
                pct = 10 + int(20 * (idx / max(len(pages), 1)))
                _emit(on_progress, "triage", f"Triaging sheet page {pg + 1}/{len(pages)}...", pct)
                triage_results.append(_triage_one(pg))

        for pg, triage in triage_results:
            rejected_views.extend(triage.rejected_views)
            if building_type is None and triage.is_architectural_floorplan:
                detected_btype = triage.building_type
            if triage.is_architectural_floorplan:
                for vp in triage.floor_viewports:
                    viewports.append(vp.model_copy(update={"page_index": pg}))

        if not viewports:
            raise ValueError(
                f"Sheet triage found no architectural floorplans in '{display_name}'"
                + (f" (rejected: {', '.join(rejected_views[:5])})." if rejected_views else ".")
            )
        viewports = _deduplicate_floor_codes(viewports[: cfg.max_floors])

        # Stage 2: Per-Floor Semantic Extraction + Wall-Axis Extraction
        def _extract_one(
            vp: FloorViewportHint,
        ) -> tuple[FloorViewportHint, CroppedPlanContext, SemanticFloorSpec]:
            ctx = _render_floor_context(active_path, ext, vp.page_index, vp.crop_norm)
            grid_img = draw_ruler_grid(ctx.image, step=50)
            fspec = active_provider.extract_floor(grid_img, viewport=vp, text_hints=ctx.text_hints)
            fspec = fspec.model_copy(
                update={
                    "floor": vp.floor,
                    "page_index": vp.page_index,
                    "crop_norm": vp.crop_norm,
                    "explicit_scale_denom": fspec.explicit_scale_denom or vp.explicit_scale_denom,
                }
            )
            return vp, ctx, fspec

        floor_specs: list[SemanticFloorSpec] = []
        floor_contexts: dict[str, CroppedPlanContext] = {}
        if len(viewports) > 1:
            _emit(
                on_progress,
                "extract",
                f"Extracting walls, rooms & fixtures across {len(viewports)} floors in parallel...",
                35,
            )
            with ThreadPoolExecutor(max_workers=min(3, len(viewports))) as pool:
                extracted_items = list(pool.map(_extract_one, viewports))
        else:
            extracted_items = []
            for idx, vp in enumerate(viewports):
                pct = 32 + int(35 * (idx / max(len(viewports), 1)))
                _emit(
                    on_progress,
                    "extract",
                    f"Extracting walls, rooms & fixtures for floor {vp.floor}...",
                    pct,
                    floor=vp.floor,
                )
                extracted_items.append(_extract_one(vp))

        for vp, ctx, fspec in extracted_items:
            floor_contexts[vp.floor] = ctx
            floor_specs.append(fspec)

        spec = SemanticBuildingSpec(
            project_name=stem_name,
            building_type=detected_btype,
            floors=floor_specs,
        )
        _emit(on_progress, "snap", "Snapping room geometry to vector/raster wall axes...", 70)
        model, diagnostics = reconstruct_building_model(
            spec, floor_contexts, snap_mode=cfg.snap_mode
        )

        # Stage 3: Bounded Visual Overlay Critic Loop (+ automatic single escalation if needed)
        defects_by_floor: dict[str, list[str]] = {}
        critic_rounds_run = 0
        escalated = False
        escalation_lock = threading.Lock()

        for r_idx in range(cfg.max_critic_rounds):
            critic_rounds_run += 1
            pct = 74 + int(16 * (r_idx / max(cfg.max_critic_rounds, 1)))
            _emit(
                on_progress,
                "critic",
                f"Running visual overlay critic (round {r_idx + 1}/{cfg.max_critic_rounds})...",
                pct,
                round=r_idx + 1,
            )

            eligible_floors = [
                fspec
                for fspec in spec.floors
                if fspec.floor in diagnostics and fspec.floor in floor_contexts
            ]

            def _critique_one(
                fspec: SemanticFloorSpec,
                *,
                cur_model: BuildingModel = model,
                cur_diags: dict[str, FloorReconstructionDiagnostics] = diagnostics,
            ) -> tuple[str, Any]:
                nonlocal escalated
                diag = cur_diags[fspec.floor]
                floor_ctx = floor_contexts[fspec.floor]
                model_override: str | None = None
                with escalation_lock:
                    use_escalation = (
                        not escalated
                        and diag.wall_ink_alignment_pct < cfg.escalation_align_threshold_pct
                        and cfg.escalation_model != cfg.critic_model
                    )
                    if use_escalation:
                        escalated = True
                        model_override = cfg.escalation_model
                orig_grid = draw_ruler_grid(floor_ctx.image, step=50)
                ov_grid = render_verification_overlay_pil(
                    cur_model, diag, fspec.floor, floor_ctx, with_grid=True
                )
                try:
                    audit = active_provider.critique_overlay(
                        orig_grid,
                        ov_grid,
                        floor_spec=fspec,
                        wall_alignment_pct=diag.wall_ink_alignment_pct,
                        scale_residual_pct=diag.scale_residual_pct,
                        model_override=model_override,
                    )
                except DailyBudgetExceededError:
                    raise
                except Exception as exc:
                    if model_override is None:
                        raise
                    logger.warning(
                        "Stage 3 escalation model '%s' failed for floor '%s' (%s); "
                        "falling back to primary critic model '%s'.",
                        model_override,
                        fspec.floor,
                        exc,
                        cfg.critic_model,
                    )
                    with escalation_lock:
                        escalated = False
                    audit = active_provider.critique_overlay(
                        orig_grid,
                        ov_grid,
                        floor_spec=fspec,
                        wall_alignment_pct=diag.wall_ink_alignment_pct,
                        scale_residual_pct=diag.scale_residual_pct,
                        model_override=None,
                    )
                return fspec.floor, audit

            if len(eligible_floors) > 1:
                with ThreadPoolExecutor(max_workers=min(3, len(eligible_floors))) as pool:
                    critic_results = list(pool.map(_critique_one, eligible_floors))
            else:
                critic_results = [_critique_one(fspec) for fspec in eligible_floors]

            round_patches: list[CriticPatchOp] = []
            all_passed = True
            for floor_code, audit in critic_results:
                defects_by_floor[floor_code] = list(audit.visual_defects)
                if not audit.alignment_pass:
                    all_passed = False
                    for p in audit.patches:
                        round_patches.append(p.model_copy(update={"floor": floor_code}))

            if all_passed or not round_patches:
                break

            spec = apply_critic_patches(spec, round_patches)
            model, diagnostics = reconstruct_building_model(
                spec, floor_contexts, snap_mode=cfg.snap_mode
            )

        # Stage 4: Export Clean AutoCAD R2018 DXF + Overlays + Provenance
        _emit(on_progress, "export", "Generating clean CAD DXF and visual diff overlays...", 94)
        overlays, flags, needs_review = _build_artifacts_and_flags(
            model, spec, diagnostics, floor_contexts, defects_by_floor, base_flags
        )
        dxf_text = export_clean_recreated_dxf_text(model)
        safe_stem = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in stem_name)[:60]
        usage = active_provider.drain_usage_records()
        provenance = _build_provenance(
            active_provider.provider_name,
            usage,
            escalated=escalated,
            critic_rounds_run=critic_rounds_run,
            diagnostics=diagnostics,
            rejected_views=rejected_views,
            t0=t0,
        )
        _emit(on_progress, "complete", "Architectural reconstruction complete.", 100)

        return AgentIngestResult(
            building=model,
            semantic_spec=spec,
            flags=flags,
            overlays=overlays,
            recreated_dxf_text=dxf_text,
            recreated_dxf_filename=f"{safe_stem or 'reconstructed'}_arch_clean.dxf",
            needs_review=needs_review,
            provenance=provenance,
        )


def patch_reconstructed_plan(
    source: Path,
    current_spec: SemanticBuildingSpec,
    patches: list[CriticPatchOp],
    *,
    filename: str | None = None,
    config: AgentIngestConfig | None = None,
) -> AgentIngestResult:
    """Deterministically apply user/engineer patches, re-snap walls, and refresh overlays + DXF."""
    t0 = time.perf_counter()
    cfg = config or load_agent_config_from_env()
    display_name = filename or source.name
    patched_spec = apply_critic_patches(current_spec, patches)

    with tempfile.TemporaryDirectory(prefix="cyelec_agent_patch_") as tmp_str:
        active_path, ext, base_flags = _prepare_source_path(
            source, Path(tmp_str), filename=display_name
        )
        floor_contexts: dict[str, CroppedPlanContext] = {}
        for fspec in patched_spec.floors:
            floor_contexts[fspec.floor] = _render_floor_context(
                active_path, ext, fspec.page_index, fspec.crop_norm
            )
        model, diagnostics = reconstruct_building_model(
            patched_spec, floor_contexts, snap_mode=cfg.snap_mode
        )
        overlays, flags, needs_review = _build_artifacts_and_flags(
            model, patched_spec, diagnostics, floor_contexts, {}, base_flags
        )
        dxf_text = export_clean_recreated_dxf_text(model)
        safe_stem = "".join(
            c if c.isalnum() or c in ("-", "_") else "_" for c in patched_spec.project_name
        )[:60]
        provenance = _build_provenance(
            "deterministic_patch",
            [],
            escalated=False,
            critic_rounds_run=0,
            diagnostics=diagnostics,
            rejected_views=[],
            t0=t0,
        )
        return AgentIngestResult(
            building=model,
            semantic_spec=patched_spec,
            flags=flags,
            overlays=overlays,
            recreated_dxf_text=dxf_text,
            recreated_dxf_filename=f"{safe_stem or 'reconstructed'}_arch_clean.dxf",
            needs_review=needs_review,
            provenance=provenance,
        )
