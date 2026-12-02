"""Tests for packaged CyElec logo, favicons, OpenGraph thumbnails & HTML report branding."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from cyelec.api.app import create_app
from cyelec.assets import get_asset_bytes, get_logo_png_data_uri, get_logo_svg_data_uri
from cyelec.pipeline import export_phase3_deliverables, run_phase2_pipeline
from cyelec.synth.benchmarks import BenchmarkTemplate, generate_benchmark_dxf


def test_brand_asset_routes_and_workbench_og_thumbnails(tmp_path: Path) -> None:
    client = TestClient(create_app(db_path=tmp_path / "brand.db"))

    # 1. All 4 packaged brand assets serve with proper MIME & caching
    expected = [
        ("/favicon.ico", "image/x-icon", b"\x00\x00\x01\x00"),
        ("/favicon.svg", "image/svg+xml", b"<svg"),
        ("/logo.png", "image/png", b"\x89PNG"),
        ("/og-thumbnail.jpg", "image/jpeg", b"\xff\xd8\xff"),
    ]
    for path, mime, magic in expected:
        resp = client.get(path)
        assert resp.status_code == 200, path
        assert resp.headers["content-type"].startswith(mime)
        assert "max-age=86400" in resp.headers.get("cache-control", "")
        assert resp.content.startswith(magic)

    # 2. Workbench SPA embeds favicons, absolute HTTPS og:image, and navbar logo
    from tests.spa_helpers import fetch_spa_bundle

    spa = fetch_spa_bundle(
        client,
        "/",
        headers={
            "X-Forwarded-Proto": "https",
            "X-Forwarded-Host": "cyelec-prod.example.run.app",
        },
    )
    assert 'rel="icon" type="image/svg+xml" href="/favicon.svg"' in spa.html
    assert 'rel="icon" type="image/x-icon" href="/favicon.ico"' in spa.html
    assert (
        'property="og:image" content="https://cyelec-prod.example.run.app/og-thumbnail.jpg"'
        in spa.html
    )
    assert "wb-brand" in spa.js
    assert get_logo_svg_data_uri().startswith("data:image/svg+xml;base64,")
    assert get_logo_png_data_uri().startswith("data:image/png;base64,")
    assert len(get_asset_bytes("og_thumbnail.jpg")) > 20_000


def test_html_reports_embed_offline_favicon_and_logo(tmp_path: Path) -> None:
    building = generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED)
    p2 = run_phase2_pipeline(building)
    outputs = export_phase3_deliverables(p2, tmp_path / "brand_pack")

    calc_html = outputs["html"].read_text(encoding="utf-8")
    cover_html = outputs["eac_pack_html"].read_text(encoding="utf-8")

    for doc in (calc_html, cover_html):
        assert 'rel="icon" type="image/svg+xml" href="data:image/svg+xml;base64,' in doc
        assert 'class="hdr-logo"' in doc


def test_user_guide_and_know_how_pages(tmp_path: Path) -> None:
    from tests.spa_helpers import fetch_spa_bundle

    client = TestClient(create_app(db_path=tmp_path / "guide.db"))

    # 1. Standalone searchable /guide portal with logo, OG thumbnail & Cyprus BS 7671 know-how
    guide = client.get(
        "/guide",
        headers={
            "X-Forwarded-Proto": "https",
            "X-Forwarded-Host": "cyelec-prod.example.run.app",
        },
    )
    assert guide.status_code == 200
    assert "User Documentation" in guide.text
    assert 'rel="icon" type="image/svg+xml" href="/favicon.svg"' in guide.text
    assert (
        'property="og:image" content="https://cyelec-prod.example.run.app/og-thumbnail.jpg"'
        in guide.text
    )
    assert "Reg 433.1.204" in guide.text
    assert "ΣΑΛΟΝΙ" in guide.text
    assert "Unpriced Tender BOQ" in guide.text
    assert '<script src="/guide.js" defer></script>' in guide.text
    guide_js = client.get("/guide.js")
    assert guide_js.status_code == 200
    assert "guideSearch" in guide_js.text

    # 2. Main Workbench (GET /) embeds Guide tab HTML and links to /guide in React SPA bundle
    spa = fetch_spa_bundle(client, "/")
    assert "/guide" in spa.js
    assert "Guide & Know-How" in spa.js
    assert len(str(spa.config.get("guideTabHtml", ""))) > 100
