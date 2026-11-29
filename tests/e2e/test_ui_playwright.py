"""Automated Playwright Browser UI Regression Suite (CI + Live Staging).

Runs against an ephemeral local uvicorn instance by default, or against a live URL when
`CYELEC_E2E_URL` is set. Saves visual evidence screenshots into `CYELEC_SCREENSHOT_DIR`
(defaults to `out/ui_screenshots`) so GitHub Actions can archive them as build artifacts.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import zipfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from cyelec.synth.benchmarks import BenchmarkTemplate, generate_benchmark_dxf

playwright_sync = pytest.importorskip("playwright.sync_api")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _chrome_launch_kwargs() -> dict[str, object]:
    kwargs: dict[str, object] = {
        "headless": True,
        "args": ["--no-sandbox", "--disable-dev-shm-usage"],
    }
    sys_chrome = shutil.which("google-chrome") or shutil.which("chromium")
    if sys_chrome and not os.environ.get("PLAYWRIGHT_USE_BUNDLED_CHROMIUM"):
        kwargs["executable_path"] = sys_chrome
    return kwargs


@pytest.fixture(scope="module")
def workbench_url() -> Iterator[str]:
    live_url = os.environ.get("CYELEC_E2E_URL", "").strip().rstrip("/")
    if live_url:
        yield live_url
        return

    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "cyelec.api.app:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        ready = False
        for _ in range(60):
            try:
                with urllib.request.urlopen(f"{base}/health", timeout=2) as r:
                    if r.status == 200:
                        ready = True
                        break
            except Exception:
                time.sleep(0.25)
        assert ready, f"Local uvicorn failed to start on {base}"
        yield base
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


@pytest.mark.ui
def test_workbench_full_interactive_regression(workbench_url: str, tmp_path: Path) -> None:
    """Interactive Chrome UI regression covering all 5 sheets, overrides, upload & viewports."""
    shot_dir = Path(os.environ.get("CYELEC_SCREENSHOT_DIR", str(tmp_path / "screenshots")))
    shot_dir.mkdir(parents=True, exist_ok=True)

    console_errors: list[str] = []
    page_errors: list[str] = []
    http_errors: list[str] = []

    with playwright_sync.sync_playwright() as p:
        try:
            browser = p.chromium.launch(**_chrome_launch_kwargs())
        except Exception:
            browser = p.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--disable-dev-shm-usage"],
            )

        ctx = browser.new_context(
            viewport={"width": 1440, "height": 900},
            accept_downloads=True,
        )
        page = ctx.new_page()
        page.on(
            "console",
            lambda m: console_errors.append(f"{m.type}: {m.text}")
            if m.type == "error"
            else None,
        )
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on(
            "response",
            lambda r: http_errors.append(f"HTTP {r.status} {r.url}")
            if r.status >= 400 and not r.url.endswith("/favicon.ico")
            else None,
        )

        # 1. Load Workbench & verify auto-solve + Stage 5 Photometrics + 0 overflow
        page.goto(workbench_url, wait_until="networkidle", timeout=60000)
        page.wait_for_function(
            "() => document.getElementById('kSupply').textContent !== '-'",
            timeout=45000,
        )
        desktop_metrics = page.evaluate("""() => {
            const r2 = document.querySelector('.row2');
            return {
                overflowX: document.documentElement.scrollWidth > window.innerWidth + 2,
                row2Display: r2 ? getComputedStyle(r2).display : 'missing',
            };
        }""")
        assert desktop_metrics["overflowX"] is False
        assert desktop_metrics["row2Display"] == "grid"

        s5_txt = page.locator("#stage5EngSummary").inner_text()
        assert "DIN-Rail DBs" in s5_txt
        assert "11/11 Compliant" in s5_txt
        assert "undefined" not in s5_txt and "NaN" not in s5_txt
        page.click("#stage5EngSummary details summary")
        phot_txt = page.locator("#stage5EngSummary").inner_text()
        assert "undefined" not in phot_txt and "NaN" not in phot_txt
        page.screenshot(path=str(shot_dir / "01_desktop_circuits.png"), full_page=False)
        page.click("#stage5EngSummary details summary")

        # 2. Interactive Pass-2 circuit override + Apply & Re-Solve
        page.locator("#circuitsBody select.phase-sel").first.select_option("L3")
        cg_inp = page.locator("#circuitsBody input.mini-input").first
        cg_inp.fill("2")
        cg_inp.dispatch_event("change")
        assert page.locator("#pendingEditsBar").is_visible()
        prev_st = page.locator("#statusLine").text_content() or ""
        page.click("#pendingEditsBar button:has-text('Apply')")
        page.wait_for_function(
            "(prev) => { const t = document.getElementById('statusLine').textContent || ''; "
            "return t !== prev && t.includes('Solved cleanly'); }",
            arg=prev_st,
            timeout=45000,
        )

        # 3. Villa 2-Storey Turnkey Brief + Unpriced Tender BOQ toggle & SEC 01..10 order
        prev_st = page.locator("#statusLine").text_content() or ""
        page.select_option("#benchmarkSel", "villa_2storey")
        page.wait_for_function(
            "(prev) => { const t = document.getElementById('statusLine').textContent || ''; "
            "return t !== prev && t.includes('Solved cleanly'); }",
            arg=prev_st,
            timeout=45000,
        )
        page.click("#briefBox summary")
        page.select_option("#briefHvac", "heat_pump_ufh")
        page.select_option("#briefEvKw", "11")
        page.check("#briefPool")
        page.check("#briefKnx")
        page.fill("#pvKva", "6")
        page.fill("#briefHeightM", "12")
        page.check("#tenderBoqChk")
        prev_st = page.locator("#statusLine").text_content() or ""
        page.click("#btnRunSolve")
        page.wait_for_function(
            "(prev) => { const t = document.getElementById('statusLine').textContent || ''; "
            "return t !== prev && t.includes('Solved cleanly'); }",
            arg=prev_st,
            timeout=45000,
        )
        assert "3x80A" in (page.locator("#kSupply").text_content() or "")
        assert "Unpriced" in (page.locator("#kBoq").text_content() or "")
        page.click("button.tab:has-text('Bill of Quantities')")
        sec_headers = page.locator("#boqBody tr.boq-sec-row").all_inner_texts()
        assert len(sec_headers) >= 8
        assert sec_headers[0].startswith("SEC 01"), f"BOQ out of order: {sec_headers[:3]}"
        assert sec_headers[-1].startswith("SEC 10"), f"BOQ out of order: {sec_headers[-3:]}"
        page.screenshot(path=str(shot_dir / "02_boq_tender.png"), full_page=False)
        page.uncheck("#tenderBoqChk")

        # 4. Drawing Set (E-100..E-103) + Click-to-Relocate DB1 + Zoom + Fullscreen ESC
        page.click("button.tab:has-text('Drawing Set')")
        page.click("#btnSheetElv")
        page.screenshot(path=str(shot_dir / "03_sheet_E103_elv.png"), full_page=False)
        page.click("#btnSheetCombined")
        page.click("#btnDbMode")
        svg_box = page.locator("#floorplanSvg svg").bounding_box()
        assert svg_box is not None
        prev_st = page.locator("#statusLine").text_content() or ""
        page.mouse.click(
            svg_box["x"] + svg_box["width"] * 0.28,
            svg_box["y"] + svg_box["height"] * 0.45,
        )
        page.wait_for_function(
            "(prev) => { const t = document.getElementById('statusLine').textContent || ''; "
            "return t !== prev && t.includes('Solved cleanly'); }",
            arg=prev_st,
            timeout=45000,
        )
        page.click("#tabFloorplan button[onclick=\"zoomSvg('floorplanSvg', 25)\"]")
        assert (page.locator("#zoomLbl_floorplanSvg").text_content() or "") == "125%"
        page.click("#tabFloorplan button:has-text('Fullscreen')")
        assert page.locator("#fsModal.open").count() == 1
        page.keyboard.press("Escape")
        assert page.locator("#fsModal.open").count() == 0

        # 5. E-104, E-201, E-202, E-301 & live Chrome computed white header CSS check
        for tab_name in ("Site & Earthing", "SLD (E-201)", "Riser & DIN-Rail", "Details & Notes"):
            page.click(f"button.tab:has-text('{tab_name}')")
            time.sleep(0.15)
        e301_fills = page.evaluate("""() => {
            const wt = document.querySelector('#detailsSvg .cy-e301 .wtitle');
            const th = document.querySelector('#detailsSvg .cy-e301 .th');
            return {
                wt: wt ? getComputedStyle(wt).fill : 'MISSING',
                th: th ? getComputedStyle(th).fill : 'MISSING',
            };
        }""")
        assert e301_fills["wt"] == "rgb(255, 255, 255)", f"E-301 wtitle CSS bleed: {e301_fills}"
        assert e301_fills["th"] == "rgb(255, 255, 255)", f"E-301 th CSS bleed: {e301_fills}"
        page.screenshot(path=str(shot_dir / "04_tab_E301_details.png"), full_page=False)

        # 6. Real DXF upload -> Layer Wizard -> Solve -> ZIP download -> Clear File
        upload_dxf = tmp_path / "ui_upload_apt.dxf"
        generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED, out_dxf=upload_dxf)
        page.set_input_files("#dxfFile", str(upload_dxf))
        page.wait_for_function(
            "() => document.getElementById('btnClearFiles').offsetParent !== null",
            timeout=20000,
        )
        prev_st = page.locator("#statusLine").text_content() or ""
        page.click("#btnRunSolve")
        page.wait_for_function(
            "(prev) => { const t = document.getElementById('statusLine').textContent || ''; "
            "return t !== prev && t.includes('Solved cleanly'); }",
            arg=prev_st,
            timeout=45000,
        )
        with page.expect_download(timeout=60000) as dl_info:
            page.click("#btnDownloadZip")
        dl_zip = tmp_path / "ui_downloaded_pack.zip"
        dl_info.value.save_as(str(dl_zip))
        with zipfile.ZipFile(dl_zip) as zf:
            znames = zf.namelist()
            assert "E101_lighting_layout.dxf" in znames
            assert "E201_single_line_diagram.svg" in znames
            assert "tender_boq_10section.xlsx" in znames

        page.click("#btnClearFiles")
        time.sleep(0.2)
        assert not page.locator("#btnClearFiles").is_visible()

        # 6b. Scanned Raster PDF upload -> Instant Preflight -> Blueprint Tracer -> Auto-Solve
        from PIL import Image as PilImage

        scan_pdf = tmp_path / "scanned_plan_demo.pdf"
        PilImage.new("RGB", (900, 620), (248, 250, 252)).save(
            str(scan_pdf),
            format="PDF",
            save_all=True,
            append_images=[PilImage.new("RGB", (900, 620), (242, 246, 250))],
            resolution=100.0,
        )
        page.set_input_files("#dxfFile", str(scan_pdf))
        page.wait_for_selector("#btnOpenPdfTracer", timeout=25000)
        page.click("#btnOpenPdfTracer")
        page.wait_for_function(
            "() => document.getElementById('tracerCanvas').width > 200 "
            "&& tracerState.imgObj !== null",
            timeout=25000,
        )
        page.click("button:has-text('1:100')")
        tbox = page.locator("#tracerCanvas").bounding_box()
        assert tbox is not None
        for rtype, rlbl, rx0, ry0, rx1, ry1 in (
            ("living_room", "Living Room", 0.15, 0.20, 0.48, 0.55),
            ("master_bedroom", "Master Bedroom", 0.48, 0.20, 0.80, 0.55),
        ):
            page.select_option("#tracerRoomType", rtype)
            page.fill("#tracerRoomLabel", rlbl)
            page.mouse.move(tbox["x"] + tbox["width"] * rx0, tbox["y"] + tbox["height"] * ry0)
            page.mouse.down()
            page.mouse.move(
                tbox["x"] + tbox["width"] * rx1, tbox["y"] + tbox["height"] * ry1, steps=4
            )
            page.mouse.up()
        prev_st = page.locator("#statusLine").text_content() or ""
        page.click("#btnTracerSolve")
        page.wait_for_function(
            "(prev) => { const t = document.getElementById('statusLine').textContent || ''; "
            "return t !== prev && t.includes('Solved cleanly'); }",
            arg=prev_st,
            timeout=45000,
        )
        page.click("#btnClearFiles")
        time.sleep(0.2)

        # 7. Responsive Tablet 768x1024 & Mobile 390x844 (0 horizontal overflow) + /guide
        page.click("button.tab:has-text('Circuits')")
        for label, w, h in (("tablet_768", 768, 1024), ("mobile_390", 390, 844)):
            page.set_viewport_size({"width": w, "height": h})
            time.sleep(0.2)
            ov = page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 2")
            assert ov is False, f"Horizontal overflow at {label} ({w}x{h})"
            page.screenshot(path=str(shot_dir / f"05_{label}.png"), full_page=False)

        page.goto(f"{workbench_url}/guide", wait_until="networkidle", timeout=30000)
        assert "BS 7671" in page.content()

        browser.close()

    assert console_errors == [], f"Browser console errors: {console_errors}"
    assert page_errors == [], f"Uncaught page errors: {page_errors}"
    assert http_errors == [], f"HTTP >=400 errors: {http_errors}"


@pytest.mark.ui
def test_greek_workbench_playwright_regression(workbench_url: str, tmp_path: Path) -> None:
    """Chrome E2E regression for Greek /el Workbench, /el/guide, dropdowns & overhead SPD."""
    shot_dir = Path(os.environ.get("CYELEC_SCREENSHOT_DIR", str(tmp_path / "screenshots")))
    shot_dir.mkdir(parents=True, exist_ok=True)

    console_errors: list[str] = []
    page_errors: list[str] = []
    http_errors: list[str] = []

    with playwright_sync.sync_playwright() as p:
        try:
            browser = p.chromium.launch(**_chrome_launch_kwargs())
        except Exception:
            browser = p.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--disable-dev-shm-usage"],
            )

        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        page.on(
            "console",
            lambda m: console_errors.append(f"{m.type}: {m.text}")
            if m.type == "error"
            else None,
        )
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on(
            "response",
            lambda r: http_errors.append(f"HTTP {r.status} {r.url}")
            if r.status >= 400 and not r.url.endswith("/favicon.ico")
            else None,
        )

        # 1. Load /el & verify Greek UI + auto-solve + 0 overflow
        page.goto(f"{workbench_url}/el", wait_until="networkidle", timeout=60000)
        page.wait_for_function(
            "() => document.getElementById('kSupply').textContent !== '-'",
            timeout=45000,
        )
        assert page.evaluate("() => document.documentElement.lang") == "el"
        assert (
            page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 2")
            is False
        )
        assert page.locator("#reportLang").input_value() == "el"
        assert "Επιτυχής επίλυση" in (page.locator("#statusLine").text_content() or "")
        s5_txt = page.locator("#stage5EngSummary").inner_text()
        assert "Ηλεκτρικοί Πίνακες" in s5_txt
        assert "Συμμόρφωση" in s5_txt
        page.screenshot(path=str(shot_dir / "06_greek_el_desktop.png"), full_page=False)

        # 2. Greek BOQ sections (ΕΝΟΤΗΤΑ 01..10)
        page.click("button.tab:has-text('Προμέτρηση')")
        sec_headers = page.locator("#boqBody tr.boq-sec-row").all_inner_texts()
        assert len(sec_headers) >= 7
        assert sec_headers[0].startswith("ΕΝΟΤΗΤΑ 01"), f"Greek BOQ headers: {sec_headers[:3]}"
        assert sec_headers[-1].startswith("ΕΝΟΤΗΤΑ 10"), f"Greek BOQ headers: {sec_headers[-3:]}"

        # 3. Overhead EAC supply + Per-Phase RCCB/MCB dropdowns mark button dirty & update SLD/E-204
        page.click("#eacMetaBox summary")
        page.select_option("#eacSupplyConn", "overhead")
        page.select_option("#boardProtMode", "rccb_mcb")
        assert "●" in (page.locator("#btnRunSolve").text_content() or "")
        prev_st = page.locator("#statusLine").text_content() or ""
        page.click("#btnRunSolve")
        page.wait_for_function(
            "(prev) => { const t = document.getElementById('statusLine').textContent || ''; "
            "return t !== prev && t.includes('Επιτυχής επίλυση'); }",
            arg=prev_st,
            timeout=45000,
        )
        assert "Type 1+2" in page.locator("#stage5EngSummary").inner_text()
        page.click("button.tab:has-text('Μονογραμμικό')")
        sld_html = page.locator("#sldSvg").inner_html() or ""
        assert "SPD ΤΥΠΟΥ 1+2" in sld_html
        assert "Q-L1/L2/L3" in sld_html and "F-L1/L2/L3" in sld_html
        page.click("button.tab:has-text('Σχέδια Πινάκων')")
        boards_html = page.locator("#boardsSvg").inner_html() or ""
        assert "Q-L1" in boards_html and "Q-L2" in boards_html and "Q-L3" in boards_html
        assert "F-L1" in boards_html and "F-L2" in boards_html and "F-L3" in boards_html

        # 4. Anchor selector updates #btnDbMode even while relocate mode is active
        page.click("button.tab:has-text('Σχέδια Κάτοψης')")
        page.click("#btnDbMode")
        page.select_option("#anchorTargetSel", "meter")
        assert "Ερμάριο Μετρητή" in (page.locator("#btnDbMode").text_content() or "")
        page.click("#btnDbMode")

        # 5. Workspace empty #projectSel shows Greek placeholder
        page.click("button.tab:has-text('Έργα, Αναθεωρήσεις')")
        page.wait_for_function(
            "() => document.getElementById('projectSel').options.length >= 1",
            timeout=15000,
        )

        # 6. Mobile 390x844 zero overflow + /el/guide + EN switcher
        page.set_viewport_size({"width": 390, "height": 844})
        time.sleep(0.2)
        assert (
            page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 2")
            is False
        )
        page.goto(f"{workbench_url}/el/guide", wait_until="networkidle", timeout=30000)
        assert "Οδηγός Χρήσης" in page.content()

        page.goto(f"{workbench_url}/el", wait_until="networkidle", timeout=30000)
        page.click("#langSwitch a[href='/']")
        page.wait_for_function("() => document.documentElement.lang === 'en'", timeout=20000)

        browser.close()

    assert console_errors == [], f"Greek UI console errors: {console_errors}"
    assert page_errors == [], f"Greek UI uncaught page errors: {page_errors}"
    assert http_errors == [], f"Greek UI HTTP >=400 errors: {http_errors}"

