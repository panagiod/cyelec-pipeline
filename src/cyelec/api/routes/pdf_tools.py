"""PDF preflight, multi-page vector floor extraction & scanned-blueprint DXF export routes."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, Form, Header, HTTPException, Request, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from cyelec.api.context import AppContext
from cyelec.api.workers import read_upload_bounded, run_cad_sync, sanitize_client_error
from cyelec.ingest.ocr_blueprint import (
    AutoDetectedBlueprintResponse,
    auto_analyze_scanned_pdf,
)
from cyelec.ingest.pdf_preflight import (
    ExportedFloorDxf,
    PdfPreflightResult,
    TracedFloorSpec,
    build_dxf_from_traced_floors,
    extract_vector_pdf_floors_to_dxf,
    inspect_pdf_document,
    render_pdf_page_image,
)
from cyelec.models.building import BuildingType


class PdfPageImageResponse(BaseModel):
    """High-resolution JPEG image of a single PDF page for interactive blueprint tracing."""

    model_config = ConfigDict(extra="forbid")

    page_no: int = Field(ge=1)
    width_px: int = Field(ge=1)
    height_px: int = Field(ge=1)
    image_data_url: str


class TraceExportRequest(BaseModel):
    """Request payload containing calibrated browser-traced floors to convert to layered DXF."""

    model_config = ConfigDict(extra="forbid")

    project_name: str = Field(default="Traced Blueprint Project", min_length=1, max_length=120)
    building_type: BuildingType = BuildingType.INDEPENDENT_HOUSE
    floors: list[TracedFloorSpec] = Field(min_length=1, max_length=6)


class ExportedFloorsDxfResponse(BaseModel):
    """Converted standard layered AutoCAD R2018 .dxf payloads per floor."""

    model_config = ConfigDict(extra="forbid")

    floors: list[ExportedFloorDxf]


def _preflight_pdf_bytes_sync(data: bytes, filename: str) -> PdfPreflightResult:
    with tempfile.TemporaryDirectory(prefix="cyelec_pdfpre_") as tmp_dir:
        pdf_p = Path(tmp_dir) / "upload.pdf"
        pdf_p.write_bytes(data)
        return inspect_pdf_document(pdf_p, filename=filename)


def _render_pdf_page_bytes_sync(data: bytes, page_no: int) -> PdfPageImageResponse:
    with tempfile.TemporaryDirectory(prefix="cyelec_pdfimg_") as tmp_dir:
        pdf_p = Path(tmp_dir) / "upload.pdf"
        pdf_p.write_bytes(data)
        url, w_px, h_px = render_pdf_page_image(pdf_p, page_no)
        return PdfPageImageResponse(
            page_no=page_no, width_px=w_px, height_px=h_px, image_data_url=url
        )


def _extract_vector_floors_sync(
    data: bytes, page_specs: list[tuple[int, str, float]], project_name: str
) -> ExportedFloorsDxfResponse:
    with tempfile.TemporaryDirectory(prefix="cyelec_pdfext_") as tmp_dir:
        pdf_p = Path(tmp_dir) / "upload.pdf"
        pdf_p.write_bytes(data)
        floors = extract_vector_pdf_floors_to_dxf(pdf_p, page_specs, project_name=project_name)
        return ExportedFloorsDxfResponse(floors=floors)


def _build_traced_dxf_sync(payload: TraceExportRequest) -> ExportedFloorsDxfResponse:
    floors = build_dxf_from_traced_floors(
        payload.floors,
        project_name=payload.project_name,
        building_type=payload.building_type,
    )
    return ExportedFloorsDxfResponse(floors=floors)


def _auto_detect_pdf_sync(
    data: bytes, target_pages: list[int] | None
) -> AutoDetectedBlueprintResponse:
    with tempfile.TemporaryDirectory(prefix="cyelec_pdfocr_") as tmp_dir:
        pdf_p = Path(tmp_dir) / "upload.pdf"
        pdf_p.write_bytes(data)
        return auto_analyze_scanned_pdf(pdf_p, target_pages=target_pages)


def build_pdf_tools_router(ctx: AppContext) -> APIRouter:
    """Register PDF preflight, page imaging, OCR auto-detect, multi-page vector & DXF routes."""
    router = APIRouter()

    @router.post("/v1/pdf/preflight", response_model=PdfPreflightResult)
    async def pdf_preflight(
        request: Request,
        file: Annotated[UploadFile, File(description="Architectural .pdf to inspect")],
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> PdfPreflightResult:
        ctx.effective_tenant(request, x_tenant_id)
        fname = file.filename or "plan.pdf"
        if not fname.lower().endswith(".pdf"):
            raise HTTPException(status_code=422, detail="Preflight requires a .pdf file.")
        data = await read_upload_bounded(file)
        try:
            return await run_cad_sync(_preflight_pdf_bytes_sync, data, fname)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=sanitize_client_error(exc)) from exc

    @router.post("/v1/pdf/auto-detect", response_model=AutoDetectedBlueprintResponse)
    async def pdf_auto_detect(
        request: Request,
        file: Annotated[UploadFile, File(description="Scanned architectural .pdf")],
        pages_json: Annotated[str | None, Form()] = None,
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> AutoDetectedBlueprintResponse:
        ctx.effective_tenant(request, x_tenant_id)
        fname = file.filename or "plan.pdf"
        if not fname.lower().endswith(".pdf"):
            raise HTTPException(status_code=422, detail="Auto-detect requires a .pdf file.")
        target_pages: list[int] | None = None
        if pages_json and pages_json.strip():
            try:
                raw_pages = json.loads(pages_json)
                if not isinstance(raw_pages, list) or not all(
                    isinstance(p, int) and 1 <= p <= 50 for p in raw_pages
                ):
                    raise ValueError("pages_json must be a list of 1-indexed integers (1..50).")
                target_pages = raw_pages[:6]
            except Exception as exc:
                raise HTTPException(
                    status_code=422, detail=f"Invalid pages_json payload: {exc}"
                ) from exc
        data = await read_upload_bounded(file)
        try:
            return await run_cad_sync(_auto_detect_pdf_sync, data, target_pages)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=sanitize_client_error(exc)) from exc

    @router.post("/v1/pdf/page-image", response_model=PdfPageImageResponse)
    async def pdf_page_image(
        request: Request,
        file: Annotated[UploadFile, File(description="Architectural .pdf")],
        page_no: Annotated[int, Form(ge=1, le=50)],
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> PdfPageImageResponse:
        ctx.effective_tenant(request, x_tenant_id)
        fname = file.filename or "plan.pdf"
        if not fname.lower().endswith(".pdf"):
            raise HTTPException(status_code=422, detail="Page image requires a .pdf file.")
        data = await read_upload_bounded(file)
        try:
            return await run_cad_sync(_render_pdf_page_bytes_sync, data, page_no)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=sanitize_client_error(exc)) from exc

    @router.post("/v1/pdf/extract-floors-dxf", response_model=ExportedFloorsDxfResponse)
    async def pdf_extract_floors_dxf(
        request: Request,
        file: Annotated[UploadFile, File(description="Multi-page vector architectural .pdf")],
        pages_json: Annotated[str, Form()],
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> ExportedFloorsDxfResponse:
        ctx.effective_tenant(request, x_tenant_id)
        fname = file.filename or "plan.pdf"
        if not fname.lower().endswith(".pdf"):
            raise HTTPException(status_code=422, detail="Floor extraction requires a .pdf file.")
        try:
            raw_list = json.loads(pages_json)
            if not isinstance(raw_list, list) or not raw_list or len(raw_list) > 6:
                raise ValueError("Select between 1 and 6 floor pages.")
            specs: list[tuple[int, str, float]] = [
                (
                    int(item["page_no"]),
                    str(item.get("floor", f"F{i + 1}")),
                    float(item.get("submain_m", 10.0)),
                )
                for i, item in enumerate(raw_list)
            ]
        except Exception as exc:
            raise HTTPException(
                status_code=422, detail=f"Invalid pages_json payload: {exc}"
            ) from exc
        data = await read_upload_bounded(file)
        proj = Path(fname).stem.replace("_", " ").replace("-", " ").title()
        try:
            return await run_cad_sync(_extract_vector_floors_sync, data, specs, proj)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=sanitize_client_error(exc)) from exc

    @router.post("/v1/trace/export-dxf", response_model=ExportedFloorsDxfResponse)
    async def trace_export_dxf(
        request: Request,
        payload: TraceExportRequest,
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> ExportedFloorsDxfResponse:
        ctx.effective_tenant(request, x_tenant_id)
        try:
            return await run_cad_sync(_build_traced_dxf_sync, payload)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=sanitize_client_error(exc)) from exc

    return router
