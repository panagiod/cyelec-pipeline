"""Shared test helper for asserting CyElec React + TypeScript + Vite SPA shells & bundles."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from fastapi.testclient import TestClient

_JS_RE = re.compile(r'src="(/app-assets/[^"]+\.js)"')
_CSS_RE = re.compile(r'href="(/app-assets/[^"]+\.css)"')
_CFG_RE = re.compile(
    r'<script\s+id="cyelec-config"\s+type="application/json">\s*(\{.*?\})\s*</script>',
    re.DOTALL,
)


@dataclass(frozen=True)
class SpaResponse:
    """Loaded React SPA shell, typed bootstrap config, and served JS/CSS bundles."""

    html: str
    js: str
    css: str
    config: dict[str, Any]
    headers: Mapping[str, str]


def fetch_spa_bundle(client: TestClient, path: str = "/", **kwargs: Any) -> SpaResponse:
    """Fetch GET <path>, verify /app-assets/* JS & CSS load HTTP 200, and parse bootstrap config."""
    resp = client.get(path, **kwargs)
    assert resp.status_code == 200, f"{path} returned {resp.status_code}"
    html = resp.text

    js_match = _JS_RE.search(html)
    css_match = _CSS_RE.search(html)
    cfg_match = _CFG_RE.search(html)
    assert js_match is not None, f"Missing Vite JS module script in {path}"
    assert css_match is not None, f"Missing Vite CSS link in {path}"
    assert cfg_match is not None, f"Missing <script id='cyelec-config'> JSON in {path}"

    js_resp = client.get(js_match.group(1))
    css_resp = client.get(css_match.group(1))
    assert js_resp.status_code == 200, f"JS asset failed: {js_match.group(1)}"
    assert css_resp.status_code == 200, f"CSS asset failed: {css_match.group(1)}"

    raw_cfg = cfg_match.group(1).replace("<\\/", "</")
    cfg = json.loads(raw_cfg)
    return SpaResponse(
        html=html,
        js=js_resp.text,
        css=css_resp.text,
        config=cfg,
        headers=resp.headers,
    )
