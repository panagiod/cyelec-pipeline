"""React + TypeScript + Vite SPA shell bootstrapper for the CyElec ETEK Workbench."""

from __future__ import annotations

import html
import json
import re
from functools import lru_cache
from pathlib import Path

from cyelec import __version__
from cyelec.api.docs_ui import render_workbench_guide_tab_html
from cyelec.api.ui_i18n import UiLang, render_workbench_guide_tab_el_html

STATIC_DIST_DIR = Path(__file__).resolve().parent / "static" / "spa"
STATIC_ASSETS_DIR = STATIC_DIST_DIR / "app-assets"


@lru_cache(maxsize=2)
def _load_spa_index_template() -> str:
    index_path = STATIC_DIST_DIR / "index.html"
    if not index_path.is_file():
        raise FileNotFoundError(
            f"Built React SPA entrypoint missing at {index_path}. "
            "Run `cd frontend && npm ci && npm run build`."
        )
    return index_path.read_text(encoding="utf-8")


def _safe_inline_json(payload: dict[str, object]) -> str:
    """Serialize JSON safely for inline <script> embedding (neutralizes </script> breakouts)."""
    return (
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        .replace("</", "<\\/")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def render_etek_workbench_html(
    base_url: str = "",
    *,
    show_api_docs: bool = True,
    ifc_available: bool = False,
    dwg_available: bool = False,
    ocr_available: bool = False,
    auth_required: bool = False,
    invite_code_required: bool = False,
    stripe_configured: bool = False,
    email_configured: bool = False,
    mail_provider: str = "console",
    agent_ingest_available: bool = False,
    agent_ingest_mode: str = "off",
    ui_lang: UiLang = "en",
) -> str:
    """Return the versioned React + TypeScript ETEK Workbench SPA shell (EN at / or EL at /el)."""
    prefix = base_url.rstrip("/")
    og_img = html.escape(f"{prefix}/og-thumbnail.jpg", quote=True)
    logo_url = html.escape(f"{prefix}/logo.png", quote=True)
    guide_tab_html = (
        render_workbench_guide_tab_el_html(show_api_docs=show_api_docs)
        if ui_lang == "el"
        else render_workbench_guide_tab_html(show_api_docs=show_api_docs)
    )
    page_title = (
        "CyElec — Πλατφόρμα Μελετών & Ελέγχου Ηλεκτρολόγου Μηχανικού ΕΤΕΚ"
        if ui_lang == "el"
        else "CyElec — ETEK Engineer Review & Visual Pass-2 Workbench"
    )
    og_title = (
        "CyElec — Πλατφόρμα Μελετών ΕΤΕΚ / ΑΗΚ"
        if ui_lang == "el"
        else "CyElec — ETEK Electrical Engineering & EAC Workbench"
    )
    bootstrap_cfg: dict[str, object] = {
        "uiLang": ui_lang,
        "version": __version__,
        "showApiDocs": show_api_docs,
        "ifcAvailable": ifc_available,
        "dwgAvailable": dwg_available,
        "ocrAvailable": ocr_available,
        "authRequired": auth_required,
        "inviteCodeRequired": invite_code_required,
        "stripeConfigured": stripe_configured,
        "emailConfigured": email_configured,
        "mailProvider": mail_provider,
        "agentIngestAvailable": agent_ingest_available,
        "agentIngestMode": agent_ingest_mode,
        "guideTabHtml": guide_tab_html,
    }

    template = _load_spa_index_template()
    replacements = {
        "__UI_LANG__": ui_lang,
        "__PAGE_TITLE__": html.escape(page_title, quote=True),
        "__OG_TITLE__": html.escape(og_title, quote=True),
        "__OG_IMG__": og_img,
        "__LOGO_URL__": logo_url,
        "__CYELEC_CONFIG_JSON__": _safe_inline_json(bootstrap_cfg),
    }
    pattern = re.compile("|".join(re.escape(token) for token in replacements))
    return pattern.sub(lambda match: replacements[match.group(0)], template)
