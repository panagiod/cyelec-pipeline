"""Agentic Architectural Plan-to-CAD Reconstruction & Visual Diff Patch API routes."""

from __future__ import annotations

import asyncio
import json
import queue
import tempfile
import threading
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Annotated

import anyio
from fastapi import APIRouter, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import TypeAdapter, ValidationError

from cyelec.api.context import AppContext
from cyelec.api.staged_uploads import resolve_uploaded_cad_payload
from cyelec.api.workers import run_cad_sync, sanitize_client_error
from cyelec.ingest.agent import (
    DEFAULT_BUDGET_TRACKER,
    AgentIngestResult,
    AgentIngestUnavailableError,
    CriticPatchOp,
    DailyBudgetExceededError,
    PlanVisionProvider,
    SemanticBuildingSpec,
    is_agent_ingest_available,
    load_agent_config_from_env,
    patch_reconstructed_plan,
    reconstruct_plan_agentic,
)
from cyelec.models.building import BuildingType
from cyelec.text_clean import sanitize_model_utf8

SUPPORTED_AGENT_SUFFIXES: tuple[str, ...] = (
    ".pdf",
    ".dxf",
    ".dwg",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
)

_PATCH_LIST_ADAPTER: TypeAdapter[list[CriticPatchOp]] = TypeAdapter(list[CriticPatchOp])
_AGENT_STREAM_SEM = threading.BoundedSemaphore(4)


def _parse_page_indices(raw: str | None) -> list[int] | None:
    if raw is None or not raw.strip():
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=422, detail=f"Invalid page_indices_json: {exc}") from exc
    if not isinstance(parsed, list) or not all(
        isinstance(i, int) and not isinstance(i, bool) and i >= 0 for i in parsed
    ):
        raise HTTPException(
            status_code=422,
            detail="page_indices_json must be a JSON array of non-negative 0-based page integers.",
        )
    return list(parsed)


async def _check_agent_ready(ctx: AppContext, *, tenant_id: str | None = None) -> None:
    if ctx.agent_provider is not None:
        return
    if not is_agent_ingest_available():
        raise HTTPException(
            status_code=503,
            detail=(
                "AI Plan Reconstruction is currently unavailable "
                "(enable CYELEC_AGENT_INGEST and configure EU Vertex AI or GEMINI_API_KEY)."
            ),
        )
    cfg = load_agent_config_from_env()
    try:
        await anyio.to_thread.run_sync(
            lambda: DEFAULT_BUDGET_TRACKER.check_budget(cfg.daily_cap_usd, tenant_id=tenant_id)
        )
    except DailyBudgetExceededError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc


def _reconstruct_bytes_sync(
    data: bytes,
    filename: str,
    suffix: str,
    project_name: str | None,
    building_type: BuildingType | None,
    page_indices: list[int] | None,
    provider: PlanVisionProvider | None,
    tenant_id: str | None = None,
) -> AgentIngestResult:
    cfg = load_agent_config_from_env()
    if provider is not None and cfg.mode == "off":
        cfg = cfg.model_copy(update={"mode": "opt_in"})
    with tempfile.TemporaryDirectory(prefix="cyelec_api_agent_") as tmp_str:
        src_path = Path(tmp_str) / f"upload{suffix}"
        src_path.write_bytes(data)
        res = reconstruct_plan_agentic(
            src_path,
            filename=filename,
            project_name=project_name,
            building_type=building_type,
            config=cfg,
            provider=provider,
            page_indices=page_indices,
            tenant_id=tenant_id,
        )
        return sanitize_model_utf8(res)


def _patch_bytes_sync(
    data: bytes,
    filename: str,
    suffix: str,
    spec: SemanticBuildingSpec,
    patches: list[CriticPatchOp],
) -> AgentIngestResult:
    with tempfile.TemporaryDirectory(prefix="cyelec_api_apatch_") as tmp_str:
        src_path = Path(tmp_str) / f"upload{suffix}"
        src_path.write_bytes(data)
        res = patch_reconstructed_plan(
            src_path,
            spec,
            patches,
            filename=filename,
            config=load_agent_config_from_env(),
        )
        return sanitize_model_utf8(res)


def _sse_frame(event: str, payload: str) -> bytes:
    return f"event: {event}\ndata: {payload}\n\n".encode()


def build_agent_ingest_router(ctx: AppContext) -> APIRouter:
    """Register Hybrid Neuro-Symbolic architectural plan reconstruction & patch endpoints."""
    router = APIRouter()

    @router.post("/v1/ingest/agent/reconstruct", response_model=AgentIngestResult)
    async def agent_reconstruct_plan(
        request: Request,
        file: Annotated[
            UploadFile | None,
            File(description="Architectural PDF, DXF, DWG, PNG, JPG, or WEBP plan"),
        ] = None,
        upload_id: Annotated[str | None, Form()] = None,
        page_indices_json: Annotated[str | None, Form()] = None,
        project_name: Annotated[str | None, Form()] = None,
        building_type: Annotated[BuildingType | None, Form()] = None,
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> AgentIngestResult:
        tid = ctx.effective_tenant(request, x_tenant_id)
        await _check_agent_ready(ctx, tenant_id=tid)
        t0 = time.perf_counter()
        data, filename, suffix = await resolve_uploaded_cad_payload(
            file=file,
            upload_id=upload_id,
            tenant_id=tid,
            store=ctx.upload_store,
            allowed_suffixes=SUPPORTED_AGENT_SUFFIXES,
            invalid_suffix_status=400,
            invalid_suffix_detail=(
                "Only .pdf, .dxf, .dwg, .png, .jpg, .jpeg, or .webp plans are supported."
            ),
            default_filename="plan.pdf",
        )
        page_indices = _parse_page_indices(page_indices_json)
        try:
            res = await run_cad_sync(
                _reconstruct_bytes_sync,
                data,
                filename,
                suffix,
                project_name,
                building_type,
                page_indices,
                ctx.agent_provider,
                tid,
            )
        except DailyBudgetExceededError as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        except AgentIngestUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=sanitize_client_error(exc)) from exc

        ctx.store.record_usage(
            tid, "agent_reconstruct", (time.perf_counter() - t0) * 1000.0, len(data)
        )
        return res

    @router.post("/v1/ingest/agent/reconstruct/stream")
    async def agent_reconstruct_stream(
        request: Request,
        file: Annotated[
            UploadFile | None,
            File(description="Architectural PDF, DXF, DWG, PNG, JPG, or WEBP plan"),
        ] = None,
        upload_id: Annotated[str | None, Form()] = None,
        page_indices_json: Annotated[str | None, Form()] = None,
        project_name: Annotated[str | None, Form()] = None,
        building_type: Annotated[BuildingType | None, Form()] = None,
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> StreamingResponse:
        tid = ctx.effective_tenant(request, x_tenant_id)
        await _check_agent_ready(ctx, tenant_id=tid)
        t0 = time.perf_counter()
        data, filename, suffix = await resolve_uploaded_cad_payload(
            file=file,
            upload_id=upload_id,
            tenant_id=tid,
            store=ctx.upload_store,
            allowed_suffixes=SUPPORTED_AGENT_SUFFIXES,
            invalid_suffix_status=400,
            invalid_suffix_detail=(
                "Only .pdf, .dxf, .dwg, .png, .jpg, .jpeg, or .webp plans are supported."
            ),
            default_filename="plan.pdf",
        )
        page_indices = _parse_page_indices(page_indices_json)

        async def _event_stream() -> AsyncIterator[bytes]:
            ev_q: queue.Queue[tuple[str, str] | None] = queue.Queue()
            cancel_event = threading.Event()

            class _ClientDisconnectedError(RuntimeError):
                pass

            def _on_progress(_stage: str, payload: dict[str, object]) -> None:
                if cancel_event.is_set():
                    raise _ClientDisconnectedError("Client disconnected from SSE stream.")
                ev_q.put(("progress", json.dumps(payload, ensure_ascii=False)))

            def _worker() -> None:
                cfg = load_agent_config_from_env()
                if ctx.agent_provider is not None and cfg.mode == "off":
                    cfg = cfg.model_copy(update={"mode": "opt_in"})
                acquired = _AGENT_STREAM_SEM.acquire(timeout=30.0)
                if not acquired:
                    err_body = json.dumps(
                        {"detail": "AI reconstruction concurrency limit reached. Retry shortly."}
                    )
                    ev_q.put(("error", err_body))
                    ev_q.put(None)
                    return
                try:
                    if cancel_event.is_set():
                        return
                    with tempfile.TemporaryDirectory(prefix="cyelec_api_asst_") as tmp_str:
                        src_path = Path(tmp_str) / f"upload{suffix}"
                        src_path.write_bytes(data)
                        res = sanitize_model_utf8(
                            reconstruct_plan_agentic(
                                src_path,
                                filename=filename,
                                project_name=project_name,
                                building_type=building_type,
                                config=cfg,
                                provider=ctx.agent_provider,
                                page_indices=page_indices,
                                on_progress=_on_progress,
                                tenant_id=tid,
                            )
                        )
                    if cancel_event.is_set():
                        return
                    ctx.store.record_usage(
                        tid,
                        "agent_reconstruct_stream",
                        (time.perf_counter() - t0) * 1000.0,
                        len(data),
                    )
                    ev_q.put(("complete", res.model_dump_json()))
                except _ClientDisconnectedError:
                    return
                except (DailyBudgetExceededError, AgentIngestUnavailableError, ValueError) as exc:
                    err_body = json.dumps({"detail": sanitize_client_error(exc)})
                    ev_q.put(("error", err_body))
                except Exception as exc:
                    err_body = json.dumps({"detail": sanitize_client_error(exc)})
                    ev_q.put(("error", err_body))
                finally:
                    _AGENT_STREAM_SEM.release()
                    ev_q.put(None)

            thread = threading.Thread(target=_worker, daemon=True)
            thread.start()
            try:
                while True:
                    if await request.is_disconnected():
                        cancel_event.set()
                        break
                    try:
                        item = ev_q.get_nowait()
                    except queue.Empty:
                        await asyncio.sleep(0.025)
                        continue
                    if item is None:
                        break
                    ev_name, ev_data = item
                    yield _sse_frame(ev_name, ev_data)
            finally:
                cancel_event.set()

        return StreamingResponse(
            _event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @router.post("/v1/ingest/agent/patch", response_model=AgentIngestResult)
    async def agent_patch_plan(
        request: Request,
        semantic_spec_json: Annotated[str, Form()],
        patches_json: Annotated[str, Form()],
        file: Annotated[
            UploadFile | None,
            File(description="Original architectural plan file"),
        ] = None,
        upload_id: Annotated[str | None, Form()] = None,
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> AgentIngestResult:
        tid = ctx.effective_tenant(request, x_tenant_id)
        t0 = time.perf_counter()
        data, filename, suffix = await resolve_uploaded_cad_payload(
            file=file,
            upload_id=upload_id,
            tenant_id=tid,
            store=ctx.upload_store,
            allowed_suffixes=SUPPORTED_AGENT_SUFFIXES,
            invalid_suffix_status=400,
            invalid_suffix_detail=(
                "Only .pdf, .dxf, .dwg, .png, .jpg, .jpeg, or .webp plans are supported."
            ),
            default_filename="plan.pdf",
        )
        try:
            spec = SemanticBuildingSpec.model_validate_json(semantic_spec_json)
            patches = _PATCH_LIST_ADAPTER.validate_json(patches_json)
        except ValidationError as exc:
            raise HTTPException(
                status_code=422, detail=f"Invalid semantic_spec_json or patches_json: {exc}"
            ) from exc

        try:
            res = await run_cad_sync(_patch_bytes_sync, data, filename, suffix, spec, patches)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=sanitize_client_error(exc)) from exc

        ctx.store.record_usage(tid, "agent_patch", (time.perf_counter() - t0) * 1000.0, len(data))
        return res

    return router
