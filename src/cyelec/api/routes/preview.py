"""Active-sheet preview options and tenant-scoped lazy sheet fetch route (P2-R1)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response

from cyelec.api.context import AppContext
from cyelec.api.preview_sheets import (
    PreviewOptions,
    SheetNotFoundError,
    SheetsMode,
    render_sheet_svg,
    sheet_cache_key,
    svg_etag,
)
from cyelec.api.workers import run_cad_sync

_SHEET_CACHE_CONTROL = "private, max-age=3600, immutable"
_SAFE_PARAM = r"^[A-Za-z0-9._-]{1,64}$"


def preview_options(
    sheets: Annotated[SheetsMode, Query()] = "all",
    active_sheet: Annotated[str, Query(pattern=r"^[a-z_]{2,16}$")] = "combined",
    active_floor: Annotated[str | None, Query(pattern=_SAFE_PARAM)] = None,
    split_sld: Annotated[bool, Query()] = False,
) -> PreviewOptions:
    """FastAPI dependency parsing ``?sheets=all|active`` preview streaming options."""
    return PreviewOptions(
        sheets=sheets,
        active_sheet=active_sheet,
        active_floor=active_floor,
        split_sld=split_sld,
    )


def build_preview_router(ctx: AppContext) -> APIRouter:
    """Register ``GET /v1/preview/{preview_token}/sheets/{sheet_id}``."""
    router = APIRouter()

    @router.get("/v1/preview/{preview_token}/sheets/{sheet_id}")
    async def get_preview_sheet(
        request: Request,
        preview_token: str,
        sheet_id: str,
        floor: Annotated[str | None, Query(pattern=_SAFE_PARAM)] = None,
        board: Annotated[str | None, Query(pattern=_SAFE_PARAM)] = None,
        overlay: Annotated[str | None, Query(pattern=r"^[a-z_]{2,16}$")] = None,
        if_none_match: Annotated[str | None, Header(alias="If-None-Match")] = None,
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-ID")] = "anonymous",
    ) -> Response:
        """Lazily render one sheet of a cached ``sheets=active`` preview (ETag / 304 aware)."""
        tid = ctx.effective_tenant(request, x_tenant_id)
        cache = ctx.sheet_cache
        try:
            key = sheet_cache_key(sheet_id, floor, board, overlay)
            svg = cache.get_sheet(tid, preview_token, key)
            if svg is None:
                p2 = await run_cad_sync(cache.get_result, tid, preview_token)
                svg = await run_cad_sync(
                    lambda: render_sheet_svg(
                        p2, sheet_id, floor=floor, board=board, overlay=overlay
                    )
                )
                cache.put_sheet(tid, preview_token, key, svg)
        except SheetNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Preview sheet not found.") from exc
        etag = svg_etag(svg)
        headers = {"ETag": etag, "Cache-Control": _SHEET_CACHE_CONTROL}
        if if_none_match and etag in {t.strip() for t in if_none_match.split(",")}:
            return Response(status_code=304, headers=headers)
        return Response(content=svg, media_type="image/svg+xml", headers=headers)

    return router
