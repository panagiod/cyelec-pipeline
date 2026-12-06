"""Deterministic engineering solve, CAD/BIM upload, preview & EAC ZIP bundle routes."""

from __future__ import annotations

import time
from typing import Annotated, Literal

from fastapi import (
    APIRouter,
    Body,
    File,
    Form,
    Header,
    HTTPException,
    Request,
    Response,
    UploadFile,
)

from cyelec.api.context import AppContext
from cyelec.api.schemas import (
    DxfLayersResponse,
    SolveBuildingRequest,
    SolvePreviewEnvelope,
    SolveResponseEnvelope,
)
from cyelec.api.staged_uploads import resolve_uploaded_cad_payload
from cyelec.api.workers import (
    SUPPORTED_CAD_SUFFIXES,
    export_result_bundle_sync,
    inspect_dxf_layers_sync,
    json_model_response,
    parse_layer_mapping_json,
    parse_multifloor_uploads,
    parse_overrides_json,
    render_preview_envelope_async,
    render_preview_envelope_sync,
    request_payload_bytes,
    run_cad_sync,
    sanitize_untrusted_building,
    serialize_model_json_bytes,
    solve_benchmark_bundle_sync,
    solve_dxf_bundle_sync,
    solve_dxf_bytes_sync,
    solve_multifloor_bundle_sync,
    solve_multifloor_dxf_sync,
)
from cyelec.models.building import BenchmarkTemplate, BuildingType
from cyelec.models.electrical import DesignOverrides
from cyelec.pipeline import run_phase2_pipeline
from cyelec.synth.benchmarks import generate_benchmark_dxf
from cyelec.text_clean import sanitize_model_utf8


def build_solve_router(ctx: AppContext) -> APIRouter:
    """Register all single-floor, benchmark, and multi-floor solve/preview/bundle routes."""
    router = APIRouter()

    @router.post("/v1/solve/building", response_model=SolveResponseEnvelope)
    def solve_building(
        request: Request,
        payload: SolveBuildingRequest,
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> Response:
        tid = ctx.effective_tenant(request, x_tenant_id)
        t0 = time.perf_counter()
        eff_overrides = ctx.merge_tenant_defaults(tid, payload.overrides)
        safe_building = sanitize_untrusted_building(payload.building)
        p2 = run_phase2_pipeline(safe_building, overrides=eff_overrides)
        env = sanitize_model_utf8(SolveResponseEnvelope(tenant_id=tid, result=p2))
        raw_bytes = serialize_model_json_bytes(env)
        ctx.store.record_usage(
            tid,
            "solve_building",
            (time.perf_counter() - t0) * 1000.0,
            request_payload_bytes(request, len(raw_bytes)),
        )
        return Response(content=raw_bytes, media_type="application/json")

    @router.post("/v1/solve/building/preview", response_model=SolvePreviewEnvelope)
    async def solve_building_preview(
        request: Request,
        payload: SolveBuildingRequest,
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> Response:
        """Solve a canonical BuildingModel with overrides and return full E-100..E-301 SVGs."""
        tid = ctx.effective_tenant(request, x_tenant_id)
        t0 = time.perf_counter()
        eff_overrides = ctx.merge_tenant_defaults(tid, payload.overrides)
        safe_building = sanitize_untrusted_building(payload.building)
        p2 = await run_cad_sync(lambda: run_phase2_pipeline(safe_building, overrides=eff_overrides))
        env = await render_preview_envelope_async(tid, p2)
        raw_bytes = serialize_model_json_bytes(env)
        ctx.store.record_usage(
            tid,
            "solve_building_preview",
            (time.perf_counter() - t0) * 1000.0,
            request_payload_bytes(request, len(raw_bytes)),
        )
        return Response(content=raw_bytes, media_type="application/json")

    @router.post("/v1/solve/building/bundle")
    async def solve_building_bundle(
        request: Request,
        payload: SolveBuildingRequest,
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> Response:
        """Solve a canonical BuildingModel with overrides and return the full EAC ZIP pack."""
        tid = ctx.effective_tenant(request, x_tenant_id)
        t0 = time.perf_counter()
        eff_overrides = ctx.merge_tenant_defaults(tid, payload.overrides)
        safe_building = sanitize_untrusted_building(payload.building)
        p2 = await run_cad_sync(lambda: run_phase2_pipeline(safe_building, overrides=eff_overrides))
        zip_bytes = await run_cad_sync(export_result_bundle_sync, p2)
        ctx.store.record_usage(
            tid,
            "solve_building_bundle",
            (time.perf_counter() - t0) * 1000.0,
            len(zip_bytes),
        )
        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={
                "Content-Disposition": 'attachment; filename="eac_submission_pack.zip"',
                "X-Tenant-ID": tid,
                "X-Input-SHA256": p2.design.provenance.input_sha256,
            },
        )

    @router.post("/v1/solve/benchmark/{template}", response_model=SolvePreviewEnvelope)
    def solve_benchmark_preview(
        request: Request,
        template: BenchmarkTemplate,
        overrides: Annotated[DesignOverrides | None, Body()] = None,
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> Response:
        tid = ctx.effective_tenant(request, x_tenant_id)
        t0 = time.perf_counter()
        eff_overrides = ctx.merge_tenant_defaults(tid, overrides)
        building = generate_benchmark_dxf(template)
        p2 = run_phase2_pipeline(building, overrides=eff_overrides)
        env = render_preview_envelope_sync(tid, p2)
        raw_bytes = serialize_model_json_bytes(env)
        ctx.store.record_usage(
            tid,
            "solve_benchmark",
            (time.perf_counter() - t0) * 1000.0,
            len(raw_bytes),
        )
        return Response(content=raw_bytes, media_type="application/json")

    @router.post("/v1/solve/benchmark/{template}/bundle")
    def solve_benchmark_bundle(
        request: Request,
        template: BenchmarkTemplate,
        overrides: Annotated[DesignOverrides | None, Body()] = None,
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> Response:
        tid = ctx.effective_tenant(request, x_tenant_id)
        t0 = time.perf_counter()
        eff_overrides = ctx.merge_tenant_defaults(tid, overrides)
        p2, zip_bytes = solve_benchmark_bundle_sync(template, eff_overrides)
        ctx.store.record_usage(
            tid,
            "solve_benchmark_bundle",
            (time.perf_counter() - t0) * 1000.0,
            len(zip_bytes),
        )
        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="eac_pack_{template.value}.zip"',
                "X-Tenant-ID": tid,
                "X-Input-SHA256": p2.design.provenance.input_sha256,
            },
        )

    _register_acroform_routes(router, ctx)

    @router.post("/v1/dxf/layers", response_model=DxfLayersResponse)
    async def inspect_dxf_layers_upload(
        request: Request,
        file: Annotated[
            UploadFile | None, File(description="Architectural .dxf or .dwg floorplan")
        ] = None,
        upload_id: Annotated[str | None, Form()] = None,
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> DxfLayersResponse:
        """Inspect layers, entity counts, and inferred roles of an uploaded DXF or DWG."""
        tid = ctx.effective_tenant(request, x_tenant_id)
        t0 = time.perf_counter()
        data, filename, suffix = await resolve_uploaded_cad_payload(
            file=file,
            upload_id=upload_id,
            tenant_id=tid,
            store=ctx.upload_store,
            allowed_suffixes=(".dxf", ".dwg"),
            invalid_suffix_status=400,
            invalid_suffix_detail="Only .dxf or .dwg files support layer inspection.",
            default_filename="upload.dxf",
        )
        layers = await run_cad_sync(inspect_dxf_layers_sync, data, suffix)
        ctx.store.record_usage(
            tid, "dxf_layer_inspect", (time.perf_counter() - t0) * 1000.0, len(data)
        )
        return sanitize_model_utf8(
            DxfLayersResponse(tenant_id=tid, filename=filename, layers=layers)
        )

    @router.post("/v1/solve/dxf", response_model=SolveResponseEnvelope)
    async def solve_dxf_upload(
        request: Request,
        file: Annotated[
            UploadFile | None,
            File(description="Architectural .dxf, .dwg, .ifc, or vector .pdf plan"),
        ] = None,
        upload_id: Annotated[str | None, Form()] = None,
        overrides_json: Annotated[str | None, Form()] = None,
        building_type: Annotated[BuildingType | None, Form()] = None,
        layer_mapping_json: Annotated[str | None, Form()] = None,
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> SolveResponseEnvelope:
        tid = ctx.effective_tenant(request, x_tenant_id)
        t0 = time.perf_counter()
        data, filename, suffix = await resolve_uploaded_cad_payload(
            file=file,
            upload_id=upload_id,
            tenant_id=tid,
            store=ctx.upload_store,
            allowed_suffixes=SUPPORTED_CAD_SUFFIXES,
            invalid_suffix_status=400,
            invalid_suffix_detail="Only .dxf, .dwg, .ifc, or vector .pdf uploads are supported.",
            default_filename="upload.dxf",
        )
        overrides = ctx.merge_tenant_defaults(tid, parse_overrides_json(overrides_json))
        layer_mapping = parse_layer_mapping_json(layer_mapping_json)
        p2 = await run_cad_sync(
            solve_dxf_bytes_sync, data, suffix, overrides, building_type, layer_mapping, filename
        )
        ctx.store.record_usage(tid, "solve_dxf", (time.perf_counter() - t0) * 1000.0, len(data))
        return sanitize_model_utf8(SolveResponseEnvelope(tenant_id=tid, result=p2))

    @router.post("/v1/solve/dxf/preview", response_model=SolvePreviewEnvelope)
    async def solve_dxf_preview(
        request: Request,
        file: Annotated[
            UploadFile | None,
            File(description="Architectural .dxf, .dwg, .ifc, or vector .pdf plan"),
        ] = None,
        upload_id: Annotated[str | None, Form()] = None,
        overrides_json: Annotated[str | None, Form()] = None,
        building_type: Annotated[BuildingType | None, Form()] = None,
        layer_mapping_json: Annotated[str | None, Form()] = None,
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> Response:
        envelope = await solve_dxf_upload(
            request=request,
            file=file,
            upload_id=upload_id,
            overrides_json=overrides_json,
            building_type=building_type,
            layer_mapping_json=layer_mapping_json,
            x_tenant_id=x_tenant_id,
        )
        preview = await render_preview_envelope_async(
            envelope.tenant_id,
            envelope.result,
            result_already_sanitized=True,
        )
        return json_model_response(preview)

    @router.post("/v1/solve/dxf/bundle")
    async def solve_dxf_bundle(
        request: Request,
        file: Annotated[
            UploadFile | None,
            File(description="Architectural .dxf, .dwg, .ifc, or vector .pdf plan"),
        ] = None,
        upload_id: Annotated[str | None, Form()] = None,
        overrides_json: Annotated[str | None, Form()] = None,
        building_type: Annotated[BuildingType | None, Form()] = None,
        layer_mapping_json: Annotated[str | None, Form()] = None,
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> Response:
        """Run full Phase 0-3 pipeline and return a ZIP archive of the EAC submission pack."""
        tid = ctx.effective_tenant(request, x_tenant_id)
        t0 = time.perf_counter()
        data, filename, suffix = await resolve_uploaded_cad_payload(
            file=file,
            upload_id=upload_id,
            tenant_id=tid,
            store=ctx.upload_store,
            allowed_suffixes=SUPPORTED_CAD_SUFFIXES,
            invalid_suffix_status=400,
            invalid_suffix_detail="Only .dxf, .dwg, .ifc, or vector .pdf uploads are supported.",
            default_filename="upload.dxf",
        )
        overrides = ctx.merge_tenant_defaults(tid, parse_overrides_json(overrides_json))
        layer_mapping = parse_layer_mapping_json(layer_mapping_json)
        p2, zip_bytes = await run_cad_sync(
            solve_dxf_bundle_sync, data, suffix, overrides, building_type, layer_mapping, filename
        )
        ctx.store.record_usage(
            tid, "solve_dxf_bundle", (time.perf_counter() - t0) * 1000.0, len(zip_bytes)
        )
        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={
                "Content-Disposition": 'attachment; filename="eac_submission_pack.zip"',
                "X-Tenant-ID": tid,
                "X-Input-SHA256": p2.design.provenance.input_sha256,
            },
        )

    @router.post("/v1/solve/dxf/multifloor", response_model=SolvePreviewEnvelope)
    async def solve_dxf_multifloor(
        request: Request,
        files: Annotated[
            list[UploadFile],
            File(description="Two or more architectural .dxf floorplans (e.g., GF.dxf, 1F.dxf)"),
        ],
        floors_json: Annotated[str | None, Form()] = None,
        submain_lengths_json: Annotated[str | None, Form()] = None,
        overrides_json: Annotated[str | None, Form()] = None,
        building_type: Annotated[BuildingType | None, Form()] = None,
        layer_mapping_json: Annotated[str | None, Form()] = None,
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> Response:
        """Combine multiple uploaded floor DXF files into MDB -> DB-<FLOOR> preview solve."""
        tid = ctx.effective_tenant(request, x_tenant_id)
        t0 = time.perf_counter()
        floor_blobs, submain_lengths, total_bytes = await parse_multifloor_uploads(
            files,
            floors_json,
            submain_lengths_json,
            empty_detail="At least one .dxf floor file is required.",
        )
        overrides = ctx.merge_tenant_defaults(tid, parse_overrides_json(overrides_json))
        layer_mapping = parse_layer_mapping_json(layer_mapping_json)
        p2 = await run_cad_sync(
            solve_multifloor_dxf_sync,
            floor_blobs,
            submain_lengths,
            overrides,
            building_type,
            layer_mapping,
        )
        envelope = await render_preview_envelope_async(tid, p2)
        ctx.store.record_usage(
            tid, "solve_dxf_multifloor", (time.perf_counter() - t0) * 1000.0, total_bytes
        )
        return json_model_response(envelope)

    @router.post("/v1/solve/dxf/multifloor/bundle")
    async def solve_dxf_multifloor_bundle(
        request: Request,
        files: Annotated[
            list[UploadFile],
            File(description="Two or more architectural .dxf or .dwg floorplans"),
        ],
        floors_json: Annotated[str | None, Form()] = None,
        submain_lengths_json: Annotated[str | None, Form()] = None,
        overrides_json: Annotated[str | None, Form()] = None,
        building_type: Annotated[BuildingType | None, Form()] = None,
        layer_mapping_json: Annotated[str | None, Form()] = None,
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> Response:
        """Combine multiple floor DXF/DWG files into a full MDB -> DB-<FLOOR> EAC ZIP pack."""
        tid = ctx.effective_tenant(request, x_tenant_id)
        t0 = time.perf_counter()
        floor_blobs, submain_lengths, _ = await parse_multifloor_uploads(
            files,
            floors_json,
            submain_lengths_json,
            empty_detail="At least one .dxf or .dwg floor file is required.",
        )
        overrides = ctx.merge_tenant_defaults(tid, parse_overrides_json(overrides_json))
        layer_mapping = parse_layer_mapping_json(layer_mapping_json)
        p2, zip_bytes = await run_cad_sync(
            solve_multifloor_bundle_sync,
            floor_blobs,
            submain_lengths,
            overrides,
            building_type,
            layer_mapping,
        )
        ctx.store.record_usage(
            tid, "solve_dxf_multifloor_bundle", (time.perf_counter() - t0) * 1000.0, len(zip_bytes)
        )
        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={
                "Content-Disposition": 'attachment; filename="eac_submission_pack_multifloor.zip"',
                "X-Tenant-ID": tid,
                "X-Input-SHA256": p2.design.provenance.input_sha256,
            },
        )

    return router


def _register_acroform_routes(router: APIRouter, ctx: AppContext) -> None:
    """Register direct fillable AcroForm PDF download routes for EAC & HMY 58.18-1 forms."""

    @router.post("/v1/solve/benchmark/{template}/acroform/{form_kind}")
    def solve_benchmark_acroform_pdf(
        request: Request,
        template: BenchmarkTemplate,
        form_kind: Literal["eac_edd516", "hmy_58_18_1"],
        overrides: Annotated[DesignOverrides | None, Body()] = None,
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> Response:
        from cyelec.render.eac_acroform import (
            generate_eac_edd516_fillable_pdf_bytes,
            generate_hmy_58_18_1_fillable_pdf_bytes,
        )

        tid = ctx.effective_tenant(request, x_tenant_id)
        eff_overrides = ctx.merge_tenant_defaults(tid, overrides)
        building = generate_benchmark_dxf(template)
        p2 = run_phase2_pipeline(building, overrides=eff_overrides)
        if form_kind == "eac_edd516":
            pdf_bytes = generate_eac_edd516_fillable_pdf_bytes(p2)
            fname = f"EAC_Form_EDD516_EDD707_{template.value}_Fillable.pdf"
        else:
            pdf_bytes = generate_hmy_58_18_1_fillable_pdf_bytes(p2)
            fname = f"HMY_58_18_1_{template.value}_Fillable.pdf"
        if not pdf_bytes:
            raise HTTPException(
                status_code=503,
                detail="PDF AcroForm export requires WeasyPrint on this runtime.",
            )
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{fname}"',
                "X-Tenant-ID": tid,
            },
        )

    @router.post("/v1/solve/benchmark/{template}/ifc")
    def solve_benchmark_ifc_export(
        request: Request,
        template: BenchmarkTemplate,
        overrides: Annotated[DesignOverrides | None, Body()] = None,
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> Response:
        import tempfile
        from pathlib import Path

        from cyelec.render.ifc_export import export_electrical_ifc

        tid = ctx.effective_tenant(request, x_tenant_id)
        eff_overrides = ctx.merge_tenant_defaults(tid, overrides)
        building = generate_benchmark_dxf(template)
        p2 = run_phase2_pipeline(building, overrides=eff_overrides)
        with tempfile.TemporaryDirectory(prefix="cyelec_ifc_") as tmp_dir:
            ifc_path = export_electrical_ifc(p2, Path(tmp_dir) / "electrical_model.ifc")
            if ifc_path is None or not ifc_path.is_file():
                raise HTTPException(
                    status_code=503,
                    detail="IFC4 BIM export requires ifcopenshell on this runtime.",
                )
            ifc_bytes = ifc_path.read_bytes()
        fname = f"CyElec_{template.value}_Electrical_IFC4.ifc"
        return Response(
            content=ifc_bytes,
            media_type="application/x-step",
            headers={
                "Content-Disposition": f'attachment; filename="{fname}"',
                "X-Tenant-ID": tid,
            },
        )
