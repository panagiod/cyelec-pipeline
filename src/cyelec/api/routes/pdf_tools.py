"""PDF preflight, multi-page vector floor extraction & scanned-blueprint DXF export routes."""

from __future__ import annotations

import io
import json
import tempfile
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, Form, Header, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from cyelec.api.context import AppContext
from cyelec.api.staged_uploads import resolve_uploaded_cad_payload
from cyelec.api.workers import run_cad_sync, sanitize_client_error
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
from cyelec.text_clean import sanitize_model_utf8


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
        return sanitize_model_utf8(inspect_pdf_document(pdf_p, filename=filename))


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
        return sanitize_model_utf8(ExportedFloorsDxfResponse(floors=floors))


def _build_traced_dxf_sync(payload: TraceExportRequest) -> ExportedFloorsDxfResponse:
    floors = build_dxf_from_traced_floors(
        payload.floors,
        project_name=payload.project_name,
        building_type=payload.building_type,
    )
    return sanitize_model_utf8(ExportedFloorsDxfResponse(floors=floors))


def _auto_detect_pdf_sync(
    data: bytes, target_pages: list[int] | None
) -> AutoDetectedBlueprintResponse:
    with tempfile.TemporaryDirectory(prefix="cyelec_pdfocr_") as tmp_dir:
        pdf_p = Path(tmp_dir) / "upload.pdf"
        pdf_p.write_bytes(data)
        return sanitize_model_utf8(auto_analyze_scanned_pdf(pdf_p, target_pages=target_pages))


def _combine_files_to_pdf_bytes_sync(blobs: list[tuple[str, bytes]]) -> bytes:
    """Combine multiple PDFs and/or raster floorplan images into one PDF (max 20 pages)."""
    import pypdfium2 as pdfium
    from PIL import Image, ImageOps

    from cyelec.ingest.pdf_pdfium_extract import PDFIUM_LOCK

    with PDFIUM_LOCK:
        dest = pdfium.PdfDocument.new()
        page_count = 0
        max_pages = 20
        try:
            for sfx, raw in blobs:
                if page_count >= max_pages:
                    break
                if sfx == ".pdf":
                    src = pdfium.PdfDocument(raw)
                    try:
                        n = len(src)
                        if n == 0:
                            continue
                        take = min(n, max_pages - page_count)
                        dest.import_pages(src, pages=list(range(take)))
                        page_count += take
                    finally:
                        src.close()
                else:
                    max_raster_pixels = 25_000_000
                    Image.MAX_IMAGE_PIXELS = max_raster_pixels
                    with Image.open(io.BytesIO(raw)) as im:
                        if im.width * im.height > max_raster_pixels:
                            raise ValueError(
                                f"Uploaded image resolution ({im.width}x{im.height} px) exceeds "
                                f"the {max_raster_pixels:,} pixel safety limit."
                            )
                        rgb = ImageOps.exif_transpose(im).convert("RGB")
                        try:
                            # Cap extreme photo dimensions cleanly for fast OCR & low RAM
                            if max(rgb.size) > 3600:
                                rgb.thumbnail((3600, 3600))
                            pdf_buf = io.BytesIO()
                            rgb.save(pdf_buf, format="PDF", resolution=150.0)
                        finally:
                            rgb.close()
                    src = pdfium.PdfDocument(pdf_buf.getvalue())
                    try:
                        dest.import_pages(src)
                        page_count += len(src)
                    finally:
                        src.close()
            if page_count == 0:
                raise ValueError("Uploaded files contained zero readable pages.")
            out = io.BytesIO()
            dest.save(out)
            return out.getvalue()
        finally:
            dest.close()


def build_pdf_tools_router(ctx: AppContext) -> APIRouter:
    """Register PDF preflight, page imaging, OCR auto-detect, multi-page vector & DXF routes."""
    router = APIRouter()

    @router.post("/v1/pdf/preflight", response_model=PdfPreflightResult)
    async def pdf_preflight(
        request: Request,
        file: Annotated[
            UploadFile | None, File(description="Architectural .pdf to inspect")
        ] = None,
        upload_id: Annotated[str | None, Form()] = None,
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> PdfPreflightResult:
        tid = ctx.effective_tenant(request, x_tenant_id)
        data, fname, _ = await resolve_uploaded_cad_payload(
            file=file,
            upload_id=upload_id,
            tenant_id=tid,
            store=ctx.upload_store,
            allowed_suffixes=(".pdf",),
            invalid_suffix_status=422,
            invalid_suffix_detail="Preflight requires a .pdf file.",
            default_filename="plan.pdf",
        )
        try:
            return await run_cad_sync(_preflight_pdf_bytes_sync, data, fname)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=sanitize_client_error(exc)) from exc

    @router.post("/v1/pdf/auto-detect", response_model=AutoDetectedBlueprintResponse)
    async def pdf_auto_detect(
        request: Request,
        file: Annotated[UploadFile | None, File(description="Scanned architectural .pdf")] = None,
        upload_id: Annotated[str | None, Form()] = None,
        pages_json: Annotated[str | None, Form()] = None,
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> AutoDetectedBlueprintResponse:
        tid = ctx.effective_tenant(request, x_tenant_id)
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
        data, _, _ = await resolve_uploaded_cad_payload(
            file=file,
            upload_id=upload_id,
            tenant_id=tid,
            store=ctx.upload_store,
            allowed_suffixes=(".pdf",),
            invalid_suffix_status=422,
            invalid_suffix_detail="Auto-detect requires a .pdf file.",
            default_filename="plan.pdf",
        )
        try:
            return await run_cad_sync(_auto_detect_pdf_sync, data, target_pages)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=sanitize_client_error(exc)) from exc

    @router.post("/v1/pdf/page-image", response_model=PdfPageImageResponse)
    async def pdf_page_image(
        request: Request,
        page_no: Annotated[int, Form(ge=1, le=50)],
        file: Annotated[UploadFile | None, File(description="Architectural .pdf")] = None,
        upload_id: Annotated[str | None, Form()] = None,
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> PdfPageImageResponse:
        tid = ctx.effective_tenant(request, x_tenant_id)
        data, _, _ = await resolve_uploaded_cad_payload(
            file=file,
            upload_id=upload_id,
            tenant_id=tid,
            store=ctx.upload_store,
            allowed_suffixes=(".pdf",),
            invalid_suffix_status=422,
            invalid_suffix_detail="Page image requires a .pdf file.",
            default_filename="plan.pdf",
        )
        try:
            return await run_cad_sync(_render_pdf_page_bytes_sync, data, page_no)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=sanitize_client_error(exc)) from exc

    @router.post("/v1/pdf/extract-floors-dxf", response_model=ExportedFloorsDxfResponse)
    async def pdf_extract_floors_dxf(
        request: Request,
        pages_json: Annotated[str, Form()],
        file: Annotated[
            UploadFile | None, File(description="Multi-page vector architectural .pdf")
        ] = None,
        upload_id: Annotated[str | None, Form()] = None,
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> ExportedFloorsDxfResponse:
        tid = ctx.effective_tenant(request, x_tenant_id)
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
        data, fname, _ = await resolve_uploaded_cad_payload(
            file=file,
            upload_id=upload_id,
            tenant_id=tid,
            store=ctx.upload_store,
            allowed_suffixes=(".pdf",),
            invalid_suffix_status=422,
            invalid_suffix_detail="Floor extraction requires a .pdf file.",
            default_filename="plan.pdf",
        )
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

    @router.post("/v1/pdf/combine")
    async def combine_to_pdf(
        request: Request,
        files: Annotated[
            list[UploadFile],
            File(description="One or more .pdf / .png / .jpg / .jpeg / .webp / .tif floorplans"),
        ],
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> Response:
        """Merge multiple PDFs and/or floorplan images into a single PDF for preflight & OCR."""
        from cyelec.api.workers import (
            MAX_MULTIFLOOR_FILES,
            MAX_MULTIFLOOR_TOTAL_BYTES,
            read_upload_bounded,
        )

        ctx.effective_tenant(request, x_tenant_id)
        if not files:
            raise HTTPException(status_code=400, detail="At least one PDF or image is required.")
        if len(files) > MAX_MULTIFLOOR_FILES:
            raise HTTPException(
                status_code=400,
                detail=f"At most {MAX_MULTIFLOOR_FILES} files can be combined at once.",
            )
        allowed = (".pdf", ".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp")
        blobs: list[tuple[str, bytes]] = []
        total = 0
        for uf in files:
            fname = uf.filename or "plan.png"
            sfx = Path(fname).suffix.lower()
            if sfx not in allowed:
                raise HTTPException(
                    status_code=400,
                    detail=f"Unsupported file '{fname}'. Upload PDF or PNG/JPG/TIFF images.",
                )
            raw = await read_upload_bounded(uf)
            total += len(raw)
            if total > MAX_MULTIFLOOR_TOTAL_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail="Combined upload exceeds maximum allowed size (50 MB).",
                )
            blobs.append((sfx, raw))
        try:
            merged_bytes = await run_cad_sync(_combine_files_to_pdf_bytes_sync, blobs)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=sanitize_client_error(exc)) from exc
        return Response(
            content=merged_bytes,
            media_type="application/pdf",
            headers={"Content-Disposition": 'inline; filename="combined_plans.pdf"'},
        )

    return router
