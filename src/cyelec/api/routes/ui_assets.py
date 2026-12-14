"""Workbench SPA, static app assets, User Guide, brand assets, /health & /v1/standards routes."""

from __future__ import annotations

import functools
import hashlib
import json
import mimetypes
import os
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse

from cyelec import __version__
from cyelec.api.context import AppContext
from cyelec.api.docs_ui import render_user_guide_html
from cyelec.api.schemas import HealthResponse
from cyelec.api.ui import STATIC_ASSETS_DIR, render_etek_workbench_html
from cyelec.api.ui_i18n import render_user_guide_el_html
from cyelec.api.workers import is_auth_required_env, is_ifc_available, safe_base_url
from cyelec.assets import get_asset_bytes, get_asset_media_type
from cyelec.ingest.agent.vlm_provider import get_agent_ingest_mode, is_agent_ingest_available
from cyelec.ingest.dwg_bridge import is_dwg_converter_available
from cyelec.ingest.ocr_blueprint import is_ocr_available
from cyelec.render.pdf_export import is_weasyprint_available
from cyelec.render.qet_bridge import is_qelectrotech_available
from cyelec.saas.billing import is_stripe_configured
from cyelec.saas.mailer import get_mail_provider_name, is_email_configured
from cyelec.standards_loader import load_standards


def _asset_response(filename: str) -> Response:
    return Response(
        content=get_asset_bytes(filename),
        media_type=get_asset_media_type(filename),
        headers={"Cache-Control": "public, max-age=86400"},
    )


def build_ui_assets_router(ctx: AppContext) -> APIRouter:
    """Register Workbench SPA, hashed static assets, User Guide, /health & /v1/standards."""
    router = APIRouter()

    def _agent_status() -> tuple[bool, str]:
        mode = get_agent_ingest_mode()
        if ctx.agent_provider is not None:
            return True, (mode if mode != "off" else "opt_in")
        return is_agent_ingest_available(), mode

    def _render_workbench(request: Request, ui_lang: Literal["en", "el"]) -> HTMLResponse:
        invite_req = bool(os.environ.get("CYELEC_PILOT_INVITE_CODE", "").strip())
        agent_avail, agent_mode = _agent_status()
        return HTMLResponse(
            content=render_etek_workbench_html(
                base_url=safe_base_url(request),
                show_api_docs=not ctx.disable_openapi,
                ifc_available=is_ifc_available(),
                dwg_available=is_dwg_converter_available(),
                ocr_available=is_ocr_available(),
                auth_required=is_auth_required_env(),
                invite_code_required=invite_req,
                stripe_configured=is_stripe_configured(),
                email_configured=is_email_configured(),
                mail_provider=get_mail_provider_name(),
                agent_ingest_available=agent_avail,
                agent_ingest_mode=agent_mode,
                ui_lang=ui_lang,
            )
        )

    @router.get("/", response_class=HTMLResponse)
    def workbench_ui(request: Request) -> HTMLResponse:
        raw_lang = request.query_params.get("lang", "en").strip().lower()
        ui_lang: Literal["en", "el"] = "el" if raw_lang == "el" else "en"
        return _render_workbench(request, ui_lang)

    @router.get("/el", response_class=HTMLResponse)
    def workbench_ui_el(request: Request) -> HTMLResponse:
        return _render_workbench(request, "el")

    @router.get("/app-assets/{asset_path:path}", include_in_schema=False)
    def spa_static_asset(asset_path: str) -> Response:
        base_dir = STATIC_ASSETS_DIR.resolve()
        candidate = (base_dir / asset_path).resolve()
        if not candidate.is_relative_to(base_dir) or not candidate.is_file():
            raise HTTPException(status_code=404, detail="Static asset not found.")
        if candidate.suffix.lower() == ".wasm":
            media_type: str | None = "application/wasm"
        else:
            media_type, _ = mimetypes.guess_type(candidate.name)
        return FileResponse(
            path=candidate,
            media_type=media_type or "application/octet-stream",
            headers={"Cache-Control": "public, max-age=31536000, immutable"},
        )

    @router.get("/guide", response_class=HTMLResponse)
    def user_guide_ui(request: Request) -> HTMLResponse:
        raw_lang = request.query_params.get("lang", "en").strip().lower()
        renderer = render_user_guide_el_html if raw_lang == "el" else render_user_guide_html
        return HTMLResponse(
            content=renderer(
                base_url=safe_base_url(request),
                show_api_docs=not ctx.disable_openapi,
            )
        )

    @router.get("/el/guide", response_class=HTMLResponse)
    def user_guide_ui_el(request: Request) -> HTMLResponse:
        return HTMLResponse(
            content=render_user_guide_el_html(
                base_url=safe_base_url(request),
                show_api_docs=not ctx.disable_openapi,
            )
        )

    @router.get("/guide.js", include_in_schema=False)
    def user_guide_js() -> Response:
        js = (
            "document.addEventListener('DOMContentLoaded',function(){"
            "var el=document.getElementById('guideSearch');if(!el)return;"
            "el.addEventListener('input',function(){"
            "var q=(el.value||'').trim().toLowerCase();"
            "document.querySelectorAll('section.doc-card').forEach(function(sec){"
            "var m=!q||(sec.textContent||'').toLowerCase().indexOf(q)!==-1;"
            "sec.classList.toggle('hidden',!m);"
            "});});});\n"
        )
        return Response(
            content=js,
            media_type="application/javascript; charset=utf-8",
            headers={"Cache-Control": "public, max-age=86400"},
        )

    @router.get("/favicon.ico", include_in_schema=False)
    def favicon_ico() -> Response:
        return _asset_response("favicon.ico")

    @router.get("/favicon.svg", include_in_schema=False)
    def favicon_svg() -> Response:
        return _asset_response("cyelec_logo.svg")

    @router.get("/logo.png", include_in_schema=False)
    def brand_logo_png() -> Response:
        return _asset_response("cyelec_logo.png")

    @router.get("/og-thumbnail.jpg", include_in_schema=False)
    def og_thumbnail_jpg() -> Response:
        return _asset_response("og_thumbnail.jpg")

    @router.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        std = load_standards()
        agent_avail, agent_mode = _agent_status()
        return HealthResponse(
            status="ok",
            pipeline_version=__version__,
            standards_versions=std.versions_map(),
            qelectrotech_available=is_qelectrotech_available(),
            ifc_available=is_ifc_available(),
            dwg_available=is_dwg_converter_available(),
            ocr_available=is_ocr_available(),
            pdf_export_available=is_weasyprint_available(),
            stripe_configured=is_stripe_configured(),
            email_configured=is_email_configured(),
            mail_provider=get_mail_provider_name(),
            google_sso_configured=bool(os.environ.get("CYELEC_GOOGLE_CLIENT_ID", "").strip()),
            auth_required=is_auth_required_env(),
            invite_code_required=bool(os.environ.get("CYELEC_PILOT_INVITE_CODE", "").strip()),
            store_backend=ctx.store_backend,
            agent_ingest_available=agent_avail,
            agent_ingest_mode=agent_mode,
        )

    @router.get("/v1/standards")
    def get_standards(request: Request) -> Response:
        """Versioned standards catalogue; strong ETag + ``If-None-Match`` -> 304 revalidation."""
        body, etag = _standards_payload()
        headers = {"ETag": etag, "Cache-Control": "public, max-age=300, must-revalidate"}
        inm = request.headers.get("if-none-match", "")
        if inm and etag in {t.strip() for t in inm.split(",")}:
            return Response(status_code=304, headers=headers)
        return Response(content=body, media_type="application/json", headers=headers)

    return router


@functools.cache
def _standards_payload() -> tuple[bytes, str]:
    """Serialize the immutable standards catalogue once per process (bytes + strong ETag)."""
    std = load_standards()
    payload = {
        "pipeline_version": __version__,
        "versions": std.versions_map(),
        "eac_profiles": {k.value: v.model_dump() for k, v in std.eac_rules.profiles.items()},
        "earthing_default": std.eac_rules.earthing.default_system.value,
        "ambient_defaults_c": std.eac_rules.ambient_defaults_c.model_dump(),
    }
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return body, '"' + hashlib.sha256(body).hexdigest()[:32] + '"'
