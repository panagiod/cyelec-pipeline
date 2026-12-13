"""Shared test helper for asserting CyElec React + TypeScript + Vite SPA shells & bundles."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

_JS_RE = re.compile(r'src="(/app-assets/[^"]+\.js)"')
_CSS_RE = re.compile(r'href="(/app-assets/[^"]+\.css)"')
_CFG_RE = re.compile(
    r'<script\s+id="cyelec-config"\s+type="application/json">\s*(\{.*?\})\s*</script>',
    re.DOTALL,
)
_SPA_MANIFEST_PATH = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "cyelec"
    / "api"
    / "static"
    / "spa"
    / ".vite"
    / "manifest.json"
)


@dataclass(frozen=True)
class SpaResponse:
    """Loaded React SPA shell, typed bootstrap config, and served JS/CSS bundles."""

    html: str
    js: str
    css: str
    config: dict[str, Any]
    headers: Mapping[str, str]
    entry_js: str = ""
    chunk_urls: tuple[str, ...] = ()


def _collect_manifest_asset_urls(
    entry_js_url: str, entry_css_url: str
) -> tuple[list[str], list[str]]:
    """Collect all JS and CSS asset URLs emitted in Vite's ``.vite/manifest.json``."""
    js_urls: list[str] = [entry_js_url]
    css_urls: list[str] = [entry_css_url]
    if not _SPA_MANIFEST_PATH.is_file():
        return js_urls, css_urls
    try:
        manifest = json.loads(_SPA_MANIFEST_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return js_urls, css_urls
    if not isinstance(manifest, dict):
        return js_urls, css_urls
    seen_js = {entry_js_url}
    seen_css = {entry_css_url}
    for meta in manifest.values():
        if not isinstance(meta, dict):
            continue
        file_rel = meta.get("file")
        if isinstance(file_rel, str) and file_rel.endswith(".js"):
            url = "/" + file_rel.lstrip("/")
            if url not in seen_js:
                seen_js.add(url)
                js_urls.append(url)
        css_list = meta.get("css")
        if isinstance(css_list, list):
            for css_rel in css_list:
                if isinstance(css_rel, str) and css_rel.endswith(".css"):
                    url = "/" + css_rel.lstrip("/")
                    if url not in seen_css:
                        seen_css.add(url)
                        css_urls.append(url)
    return js_urls, css_urls


def fetch_spa_bundle(client: TestClient, path: str = "/", **kwargs: Any) -> SpaResponse:
    """Fetch GET <path>, verify all Vite JS & CSS chunks load HTTP 200, and parse config."""
    resp = client.get(path, **kwargs)
    assert resp.status_code == 200, f"{path} returned {resp.status_code}"
    html = resp.text

    js_match = _JS_RE.search(html)
    css_match = _CSS_RE.search(html)
    cfg_match = _CFG_RE.search(html)
    assert js_match is not None, f"Missing Vite JS module script in {path}"
    assert css_match is not None, f"Missing Vite CSS link in {path}"
    assert cfg_match is not None, f"Missing <script id='cyelec-config'> JSON in {path}"

    entry_js_url = js_match.group(1)
    entry_css_url = css_match.group(1)
    js_urls, css_urls = _collect_manifest_asset_urls(entry_js_url, entry_css_url)

    js_parts: list[str] = []
    for url in js_urls:
        chunk_resp = client.get(url)
        assert chunk_resp.status_code == 200, f"JS asset failed: {url}"
        js_parts.append(chunk_resp.text)

    css_parts: list[str] = []
    for url in css_urls:
        css_resp = client.get(url)
        assert css_resp.status_code == 200, f"CSS asset failed: {url}"
        css_parts.append(css_resp.text)

    raw_cfg = cfg_match.group(1).replace("<\\/", "</")
    cfg = json.loads(raw_cfg)
    return SpaResponse(
        html=html,
        js="\n".join(js_parts),
        css="\n".join(css_parts),
        config=cfg,
        headers=resp.headers,
        entry_js=js_parts[0],
        chunk_urls=tuple(js_urls),
    )
