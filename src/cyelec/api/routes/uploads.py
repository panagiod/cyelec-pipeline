"""Staged large-file upload routes (V4 GCS Signed PUT on Cloud Run, 8 MiB chunked locally)."""

from __future__ import annotations

from typing import Annotated

import anyio
from fastapi import APIRouter, Header, HTTPException, Query, Request

from cyelec.api.context import AppContext
from cyelec.api.staged_uploads import (
    MAX_SINGLE_CHUNK_BYTES,
    StagedUploadChunkResponse,
    StagedUploadDeleteResponse,
    StagedUploadInitRequest,
    StagedUploadInitResponse,
)


def build_uploads_router(ctx: AppContext) -> APIRouter:
    """Register `/v1/uploads/init`, `/v1/uploads/{upload_id}/chunk` & `DELETE /v1/uploads/{id}`."""
    router = APIRouter()

    @router.post("/v1/uploads/init", response_model=StagedUploadInitResponse)
    async def init_staged_upload(
        request: Request,
        payload: StagedUploadInitRequest,
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> StagedUploadInitResponse:
        """Issue a V4 GCS signed PUT URL or local chunk ticket for CAD/PDF files up to 100 MB."""
        tid = ctx.effective_tenant(request, x_tenant_id)
        return await anyio.to_thread.run_sync(
            ctx.upload_store.init_upload,
            tid,
            payload.filename,
            payload.size_bytes,
            payload.content_type,
        )

    @router.put("/v1/uploads/{upload_id}/chunk", response_model=StagedUploadChunkResponse)
    async def put_staged_upload_chunk(
        request: Request,
        upload_id: str,
        chunk_index: Annotated[int, Query(ge=0, le=1000)],
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> StagedUploadChunkResponse:
        """Append one sequential binary chunk (local/Docker staging fallback)."""
        tid = ctx.effective_tenant(request, x_tenant_id)
        chunks: list[bytes] = []
        total = 0
        async for part in request.stream():
            if not part:
                continue
            total += len(part)
            if total > MAX_SINGLE_CHUNK_BYTES:
                max_mb = MAX_SINGLE_CHUNK_BYTES // (1024 * 1024)
                raise HTTPException(
                    status_code=413,
                    detail=f"Chunk exceeds maximum size ({max_mb} MB).",
                )
            chunks.append(part)
        body = b"".join(chunks)
        if not body:
            raise HTTPException(status_code=400, detail="Chunk payload is empty.")
        return await anyio.to_thread.run_sync(
            ctx.upload_store.append_chunk,
            tid,
            upload_id,
            chunk_index,
            body,
        )

    @router.delete("/v1/uploads/{upload_id}", response_model=StagedUploadDeleteResponse)
    async def delete_staged_upload(
        request: Request,
        upload_id: str,
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> StagedUploadDeleteResponse:
        """Delete a tenant's staged large-file upload immediately (GDPR data minimization)."""
        tid = ctx.effective_tenant(request, x_tenant_id)
        deleted = await anyio.to_thread.run_sync(ctx.upload_store.delete_upload, tid, upload_id)
        return StagedUploadDeleteResponse(upload_id=upload_id, deleted=deleted)

    return router
