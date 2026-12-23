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
from typing import Any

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


def _solve_seq(page: Any) -> int:
    raw = page.get_attribute("#statusLine", "data-solve-seq") or "0"
    return int(raw)


def _wait_for_next_solve(
    page: Any,
    prev_seq: int,
    expected: str = "Solved cleanly",
    timeout: int = 45000,
) -> None:
    page.wait_for_function(
        "([prev, exp]) => { const el = document.getElementById('statusLine'); "
        "if (!el) return false; "
        "const seq = Number(el.dataset.solveSeq || '0'); "
        "return seq > prev && (el.textContent || '').includes(exp); }",
        arg=[prev_seq, expected],
        timeout=timeout,
    )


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
            lambda m: console_errors.append(f"{m.type}: {m.text}") if m.type == "error" else None,
        )
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on(
            "response",
            lambda r: (
                http_errors.append(f"HTTP {r.status} {r.url}")
                if r.status >= 400 and not r.url.endswith("/favicon.ico")
                else None
            ),
        )

        # 1. Load React SPA Studio & verify auto-solve + Floorplan CAD landing + 0 overflow
        page.goto(workbench_url, wait_until="networkidle", timeout=60000)
        page.wait_for_function(
            "() => { const el = document.getElementById('kpiSupply'); "
            "return el && el.textContent && el.textContent.trim() !== '—'; }",
            timeout=45000,
        )
        desktop_metrics = page.evaluate("""() => {
            const svgTb = document.querySelector('.svg-toolbar');
            return {
                overflowX: document.documentElement.scrollWidth > window.innerWidth + 2,
                hasMenubar: Boolean(document.querySelector('.app-menubar')),
                hasLeftSidebar: Boolean(document.querySelector('.app-nav-sidebar')),
                hasStageRail: Boolean(document.querySelector('.wb-stage-rail')),
                ribbonTabCount: document.querySelectorAll('.menubar-trigger').length,
                svgTbHeight: svgTb ? Math.round(svgTb.getBoundingClientRect().height) : 0,
            };
        }""")
        assert desktop_metrics["overflowX"] is False
        assert desktop_metrics["hasMenubar"] is True
        assert desktop_metrics["hasLeftSidebar"] is False
        assert desktop_metrics["hasStageRail"] is False
        assert desktop_metrics["ribbonTabCount"] == 4
        assert desktop_metrics["svgTbHeight"] <= 42, (
            f"Expected single-row floorplan toolbar <= 42px, got {desktop_metrics}"
        )
        assert page.locator("#floorplanSvg svg").is_visible()
        assert page.locator("#demoStrip").is_visible()
        # Right CAD dock opens on the docked Side Layers panel by default on 1440px desktop
        assert page.locator(".wb-right-inspector").count() == 1
        assert page.locator("#cadLayersSidePanel").is_visible()
        assert page.locator("#floorplanSvg").get_attribute("data-view-mode") == "plan"
        assert page.locator("#btnViewPlanFocus").is_visible()
        assert page.locator("#btnViewIsoSheet").is_visible()
        plan_box = page.locator("#floorplanSvg svg").bounding_box()
        assert plan_box is not None and plan_box["width"] >= 600 and plan_box["height"] >= 450, (
            f"Expected large readable floorplan on 1440px desktop, got {plan_box}"
        )
        plan_vb = page.locator("#floorplanSvg svg").get_attribute("viewBox") or ""
        assert not plan_vb.startswith("0 0 "), f"Expected cropped plan viewBox, got {plan_vb}"
        page.screenshot(path=str(shot_dir / "v4_01_landing_floorplan.png"), full_page=False)

        # Toggle to full ISO 5457 print sheet preview & back to Plan Focus
        page.click("#btnViewIsoSheet")
        assert page.locator("#floorplanSvg").get_attribute("data-view-mode") == "sheet"
        sheet_vb = page.locator("#floorplanSvg svg").get_attribute("viewBox") or ""
        assert sheet_vb.startswith("0 0 "), f"Expected full ISO sheet viewBox, got {sheet_vb}"
        page.click("#btnViewPlanFocus")
        assert page.locator("#floorplanSvg").get_attribute("data-view-mode") == "plan"

        # Open Calcs & Export -> Circuits & verify Photometrics + zero inner sub-bars
        page.click("#topMenu_calcs")
        page.click("#rbNav_circuits")
        assert page.locator(".sub-bar").count() == 0
        s5_txt = page.locator("#stage5EngSummary").inner_text()
        assert "DIN-Rail DBs" in s5_txt
        assert "Compliant" in s5_txt
        assert "undefined" not in s5_txt and "NaN" not in s5_txt
        page.screenshot(path=str(shot_dir / "01_desktop_circuits.png"), full_page=False)
        page.click("#stage5EngSummary details summary")
        phot_txt = page.locator("#stage5EngSummary").inner_text()
        assert "undefined" not in phot_txt and "NaN" not in phot_txt
        page.click("#stage5EngSummary details summary")

        # 2. Interactive circuit override auto-recalculates live (Auto-Sync ON by default)
        assert page.get_attribute("#btnAidAutoSync", "aria-pressed") == "true"
        prev_seq = _solve_seq(page)
        page.locator("#circuitsBody select").first.select_option("L3")
        cg_inp = page.locator("#circuitsBody input[type='number']").first
        cg_inp.fill("2")
        _wait_for_next_solve(page, prev_seq)

        # 3. Villa 2-Storey Turnkey Brief via lean Project & Calcs top ribbons
        page.click("#topMenu_project")
        page.click("#rbNav_setup")
        prev_seq = _solve_seq(page)
        page.select_option("#benchmarkSel", "villa_2storey")
        _wait_for_next_solve(page, prev_seq)
        page.click("#topMenu_project")
        page.click("#rbNav_supply")
        page.wait_for_selector("#supplyStandardsPage", timeout=10000)
        row2_disp = page.evaluate("""() => {
            const r2 = document.querySelector('#supplyStandardsPage .row2');
            return r2 ? getComputedStyle(r2).display : 'missing';
        }""")
        assert row2_disp == "grid"
        assert page.locator("#containmentGroupingSel").input_value() == "auto"
        assert page.locator("#containmentGroupingSel option").count() == 4
        assert "Separate Recessed" in (
            page.locator("#containmentAutoResolvedHint").text_content() or ""
        )
        page.fill("#pvKvaInput", "6")
        page.screenshot(path=str(shot_dir / "v4_03_supply_standards.png"), full_page=False)

        page.click("#rbNav_systems")
        page.wait_for_selector("#briefBox", timeout=10000)
        page.select_option("#hvacModeSel", "heat_pump_ufh")
        page.fill("#briefEvKw", "11")
        page.check("#briefPool")
        page.check("#briefKnx")
        page.fill("#briefHeightM", "12")
        page.screenshot(path=str(shot_dir / "v4_04_building_systems.png"), full_page=False)

        page.click("#topMenu_calcs")
        page.click("#rbNav_boq")
        page.check("#tenderBlankChk")
        prev_seq = _solve_seq(page)
        page.click("#btnRunSolve")
        _wait_for_next_solve(page, prev_seq)
        assert "3x80A" in (page.locator("#kpiSupply").text_content() or "")
        assert "Unpriced" in (page.locator("#kpiBoq").text_content() or "")
        sec_headers = page.locator("#boqBody tr.boq-sec-row").all_inner_texts()
        assert len(sec_headers) >= 8
        assert sec_headers[0].startswith("SEC 01"), f"BOQ out of order: {sec_headers[:3]}"
        assert sec_headers[-1].startswith("SEC 10"), f"BOQ out of order: {sec_headers[-3:]}"
        page.screenshot(path=str(shot_dir / "02_boq_tender.png"), full_page=False)
        page.uncheck("#tenderBlankChk")

        # 3b. Cyprus Per-Point (τιμή ανά σημείο) BOQ mode + Section 11 Builders' Work (Issue #8)
        page.select_option("#boqPricingModeSel", "cyprus_per_point")
        prev_seq = _solve_seq(page)
        page.click("#btnRunSolve")
        _wait_for_next_solve(page, prev_seq)
        pp_headers = page.locator("#boqBody tr.boq-sec-row").all_inner_texts()
        assert pp_headers[-1].startswith("SEC 11"), f"Expected SEC 11 BWIC, got: {pp_headers[-3:]}"
        page.select_option("#boqPricingModeSel", "itemized")

        # 4. Floorplan CAD + Click-to-Relocate DB1 + Zoom + Fullscreen ESC
        page.click("#topMenu_tools")
        page.click("#btnSheetElv")
        page.screenshot(path=str(shot_dir / "03_sheet_E103_elv.png"), full_page=False)
        page.click("#btnSheetCombined")
        page.click("#btnDbMode")
        assert page.locator("#cadModeBanner").is_visible()
        svg_box = page.locator("#floorplanSvg svg").bounding_box()
        assert svg_box is not None
        prev_seq = _solve_seq(page)
        page.mouse.click(
            svg_box["x"] + svg_box["width"] * 0.28,
            svg_box["y"] + svg_box["height"] * 0.45,
        )
        _wait_for_next_solve(page, prev_seq)
        # Dedicated Per-Floor Plan Switcher (multi-storey villa defaults to GF)
        assert page.locator("#floorPlanBar").is_visible()
        assert page.locator("#floorBtn_GF").get_attribute("aria-selected") == "true"
        page.click("button[data-zoom='in']")
        assert (page.locator("#zoomLbl_floorplanSvg").text_content() or "") == "125%"
        # Real mouse-wheel scroll zooms directly into hovered plan coordinates (no Ctrl required)
        fp_box = page.locator("#floorplanSvg").bounding_box()
        assert fp_box is not None
        page.mouse.move(fp_box["x"] + fp_box["width"] * 0.72, fp_box["y"] + fp_box["height"] * 0.65)
        page.mouse.wheel(0, -120)
        page.mouse.wheel(0, -120)
        page.mouse.wheel(0, -120)
        wheel_zoom = int((page.locator("#zoomLbl_floorplanSvg").text_content() or "0%").rstrip("%"))
        assert wheel_zoom >= 190, f"Expected wheel zoom >= 190%, got {wheel_zoom}%"
        zoom_gpu_state = page.evaluate(
            """() => {
                const inner = document.querySelector('#floorplanSvg .svg-gpu-stage');
                const stage = document.querySelector('#floorplanSvg .svg-canvas-stage');
                const svg = document.querySelector('#floorplanSvg svg');
                const cs = inner ? window.getComputedStyle(inner) : null;
                return {
                    transform: cs ? cs.transform : null,
                    willChange: cs ? cs.willChange : null,
                    stageW: stage ? stage.getBoundingClientRect().width : 0,
                    svgW: svg ? svg.getBoundingClientRect().width : 0,
                };
            }"""
        )
        assert zoom_gpu_state["transform"] == "none", (
            f"Zoomed floorplan must render natively without CSS transform scaling: {zoom_gpu_state}"
        )
        assert zoom_gpu_state["willChange"] == "auto", (
            f"Zoomed floorplan must not force will-change rasterization: {zoom_gpu_state}"
        )
        assert abs(zoom_gpu_state["stageW"] - zoom_gpu_state["svgW"]) < 2.0
        sl_after_zoom = page.evaluate("document.getElementById('floorplanSvg').scrollLeft")
        assert sl_after_zoom > 20, f"Expected cursor-anchored scrollLeft > 20, got {sl_after_zoom}"
        # Effortless left-drag pans smoothly when zoomed in
        page.mouse.down()
        page.mouse.move(fp_box["x"] + fp_box["width"] * 0.50, fp_box["y"] + fp_box["height"] * 0.50)
        page.mouse.up()
        sl_after_pan = page.evaluate("document.getElementById('floorplanSvg').scrollLeft")
        assert sl_after_pan != sl_after_zoom
        page.click("button[data-zoom='fit']")
        assert (page.locator("#zoomLbl_floorplanSvg").text_content() or "") == "100%"
        page.click("button[data-action='fullscreen']")
        assert page.locator("#fsModal").is_visible()
        assert (page.locator("#fsModal .fs-hdr strong").text_content() or "").strip() == (
            "E-100-GF Combined Layout"
        )
        fs_box = page.locator("#fsModal .fs-body").bounding_box()
        assert fs_box is not None
        page.mouse.move(fs_box["x"] + fs_box["width"] * 0.5, fs_box["y"] + fs_box["height"] * 0.5)
        page.mouse.wheel(0, -120)
        assert (page.locator("#fsModal .fs-hdr .mono").text_content() or "") != "100%"
        page.keyboard.press("Escape")
        assert page.locator("#fsModal").count() == 0
        with page.expect_download(timeout=15000) as svg_dl:
            page.click("#resultsSection button[data-action='save-svg']")
        assert svg_dl.value.suggested_filename == "E-100-GF_Combined_Layout.svg"
        # Switch to dedicated First Floor (1F) sheet, then All Floors overview
        page.click("#floorBtn_1F")
        assert page.locator("#floorBtn_1F").get_attribute("aria-selected") == "true"
        assert page.locator("#floorplanSvg svg").get_attribute("data-floor") == "1F"
        page.click("#floorBtn_ALL")
        assert page.locator("#floorBtn_ALL").get_attribute("aria-selected") == "true"

        # 5. E-104 Site + E-201, E-202, E-204, E-301 via top Sheets ribbon & white header CSS check
        page.click("#tabSite")
        page.wait_for_selector("#siteSvg svg", timeout=15000)
        page.click("#topMenu_sheets")
        for btn_id, svg_sel in (
            ("#rbNav_sld", "#sldSvg svg"),
            ("#rbNav_riser", "#riserSvg svg"),
            ("#rbNav_boards", "#boardsSvg svg"),
            ("#rbNav_details", "#detailsSvg svg"),
        ):
            page.click(btn_id)
            page.wait_for_selector(svg_sel, timeout=15000)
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

        # 6. Real DXF upload -> Clean Guided Path (Demo Plans Gone!) -> Generate -> Floorplan -> ZIP
        upload_dxf = tmp_path / "ui_upload_apt.dxf"
        generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED, out_dxf=upload_dxf)
        page.set_input_files("#dxfFile", str(upload_dxf))
        page.wait_for_selector("#uploadPathCard", timeout=20000)
        page.wait_for_selector("#btnGenerateUploadedPlan", timeout=20000)
        assert page.locator("#btnClearFiles").is_visible()
        assert page.locator("#demoStrip").count() == 0
        assert page.locator("[data-demo-card]").count() == 0
        assert page.locator("#telemetryStrip").count() == 0
        assert "YOUR PLAN" in (page.locator("#menubarProjectChip").text_content() or "")
        page.screenshot(path=str(shot_dir / "v5_01_upload_guided_path.png"), full_page=False)

        prev_seq = _solve_seq(page)
        page.click("#btnGenerateUploadedPlan")
        _wait_for_next_solve(page, prev_seq)
        # Auto-navigates cleanly straight into Step 2 Floorplan CAD with Next-Step bar!
        page.wait_for_selector("#floorplanSvg svg", timeout=15000)
        assert "YOUR PLAN" in (page.locator("#fileStatusRow").text_content() or "")
        assert "Next: Circuits & Boards" in (page.locator("#fileStatusRow").text_content() or "")
        page.screenshot(path=str(shot_dir / "v5_02_upload_solved_floorplan.png"), full_page=False)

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
        page.wait_for_selector("#demoSamplesSection", timeout=15000)
        assert page.locator("#btnClearFiles").count() == 0
        assert page.locator("[data-demo-card]").count() == 5
        assert page.locator('[data-demo-card="apartment_block_cyprus"]').count() == 1

        # 6b. Adversarial Real-User Scanned Raster PDF Flow (ZERO HTTP 422 guarantee!)
        # Upload scanned PDF -> auto-opens Blueprint Review -> trace rooms -> close modal
        # -> click sidebar #btnRunSolve -> routes through /v1/trace/export-dxf -> clean solve!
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
        page.wait_for_selector("#pdfTracerModal", timeout=30000)
        page.wait_for_function(
            "() => { const cv = document.getElementById('tracerCanvas'); "
            "return cv && cv.dataset.loaded === '1' && cv.width > 200; }",
            timeout=25000,
        )
        page.click("#pdfTracerModal button:has-text('1:100')")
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

        # Close modal first and click the MAIN SIDEBAR CTA (#btnRunSolve) — must NEVER 422!
        page.keyboard.press("Escape")
        assert page.locator("#pdfTracerModal").count() == 0
        assert "Solve Confirmed Blueprint" in (page.locator("#btnRunSolve").text_content() or "")
        prev_seq = _solve_seq(page)
        page.click("#btnRunSolve")
        _wait_for_next_solve(page, prev_seq)
        page.click("#btnClearFiles")
        time.sleep(0.2)

        # 7. Responsive Tablet 768x1024 & Mobile 390x844 (0 overflow/clipping) + /guide
        page.click("#topMenu_calcs")
        page.click("#rbNav_circuits")
        for label, w, h in (("tablet_768", 768, 1024), ("mobile_390", 390, 844)):
            page.set_viewport_size({"width": w, "height": h})
            time.sleep(0.2)
            fit = page.evaluate("""() => {
                const main = document.getElementById('resultsSection');
                return {
                    overflowX: document.documentElement.scrollWidth > window.innerWidth + 2,
                    mainRight: main ? Math.round(main.getBoundingClientRect().right) : 0,
                    vw: window.innerWidth,
                };
            }""")
            assert fit["overflowX"] is False, f"Horizontal overflow at {label}: {fit}"
            assert fit["mainRight"] <= fit["vw"] + 2, f"Main clipped at {label}: {fit}"
            page.screenshot(path=str(shot_dir / f"05_{label}.png"), full_page=False)

        page.goto(f"{workbench_url}/guide", wait_until="networkidle", timeout=30000)
        assert "BS 7671" in page.content()

        browser.close()

    assert http_errors == [], f"HTTP >=400 errors: {http_errors} (console={console_errors})"
    assert console_errors == [], f"Browser console errors: {console_errors}"
    assert page_errors == [], f"Uncaught page errors: {page_errors}"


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
            lambda m: console_errors.append(f"{m.type}: {m.text}") if m.type == "error" else None,
        )
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on(
            "response",
            lambda r: (
                http_errors.append(f"HTTP {r.status} {r.url}")
                if r.status >= 400 and not r.url.endswith("/favicon.ico")
                else None
            ),
        )

        # 1. Load /el & verify Greek UI + auto-solve + 0 overflow
        page.goto(f"{workbench_url}/el", wait_until="networkidle", timeout=60000)
        page.wait_for_function(
            "() => { const el = document.getElementById('kpiSupply'); "
            "return el && el.textContent && el.textContent.trim() !== '—'; }",
            timeout=45000,
        )
        assert page.evaluate("() => document.documentElement.lang") == "el"
        assert (
            page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 2")
            is False
        )
        assert "Επιτυχής επίλυση" in (page.locator("#statusLine").text_content() or "")
        assert page.locator("#floorplanSvg svg").is_visible()

        # Verify zero English leaks across floorplan sheet pills, SVG toolbar, inspector & footer
        assert "E-100" in (page.locator("#btnSheetCombined").text_content() or "")
        assert "Χάρτης Lux" in (page.locator("#btnSheetHeatmap").text_content() or "")
        assert "Ισχύς" in (page.locator("#btnSheetPower").text_content() or "")
        svg_tb = page.locator("#floorplanSvg").locator("..").inner_text()
        assert "Προσ." in svg_tb and "Κάτοψη" in svg_tb and "Φύλλο" in svg_tb
        assert "Fullscreen" not in svg_tb and "Save SVG" not in svg_tb
        assert "ISO Sheet" not in svg_tb
        # Right CAD dock opens on the docked Side Layers panel by default in Greek
        page.wait_for_selector("#cadLayersSidePanel", timeout=10000)
        layers_el_txt = page.locator("#cadLayersSidePanel").inner_text()
        assert "Αυτόματο ανά σύμβολο" in layers_el_txt and "Auto by Symbol" not in layers_el_txt
        page.screenshot(path=str(shot_dir / "06_greek_el_desktop.png"), full_page=False)

        # Verify Greek Per-Room Floorplan Mode localization & instant room isolation
        assert "Όλοι οι Χώροι" in (page.locator("#floorplanRoomSel").inner_text() or "")
        el_room_val = page.evaluate("""() => {
            const sel = document.getElementById('floorplanRoomSel');
            return sel && sel.options.length > 1 ? sel.options[1].value : '';
        }""")
        assert el_room_val, "Expected at least 1 room option in Greek #floorplanRoomSel"
        page.select_option("#floorplanRoomSel", el_room_val)
        page.wait_for_selector("#roomFocusBar", timeout=10000)
        rfb_el_txt = page.locator("#roomFocusBar").inner_text()
        assert "Αχνό" in rfb_el_txt and "Απόκρυψη" in rfb_el_txt and "Όλοι οι Χώροι" in rfb_el_txt
        assert "All Rooms" not in rfb_el_txt and "Mark Done" not in rfb_el_txt
        page.click("#rightDockTab_inspector")
        page.wait_for_selector("#inspRoomLabelInput", timeout=10000)
        page.fill("#inspRoomLabelInput", "Σαλόνι Κύριο Custom")
        page.wait_for_function(
            """() => {
                const svgTxt = document.querySelector('#floorplanSvg svg')?.textContent || '';
                const rfbTxt = document.querySelector('#roomFocusTitle')?.textContent || '';
                return (
                    svgTxt.includes('Σαλόνι Κύριο Custom') &&
                    rfbTxt.includes('Σαλόνι Κύριο Custom')
                );
            }""",
            timeout=45000,
        )
        page.screenshot(path=str(shot_dir / "18_per_room_focus_el.png"), full_page=False)
        page.click("#btnInspRoomLabelReset")
        page.wait_for_function(
            """() => {
                const svgTxt = document.querySelector('#floorplanSvg svg')?.textContent || '';
                return !svgTxt.includes('Σαλόνι Κύριο Custom');
            }""",
            timeout=45000,
        )
        page.click("#btnExitRoomFocus")
        assert page.locator("#roomFocusBar").count() == 0
        page.click("#rightDockTab_layers")

        page.click("#btnToggleInspector")
        page.wait_for_selector("#propertyInspector", timeout=10000)
        insp_txt = page.locator(".wb-right-inspector").inner_text()
        assert "ΣΥΝΟΨΗ ΜΕΛΕΤΗΣ" in insp_txt
        assert "ΧΩΡΟΙ" in insp_txt and "ΚΥΚΛΩΜΑΤΑ" in insp_txt
        assert "ACTIVE REVIEW FLAGS" not in insp_txt and "KB Lookup" not in insp_txt
        page.click("#btnToggleInspector")
        assert page.locator(".wb-right-inspector").count() == 0
        footer_txt = page.locator(".wb-statusbar").inner_text()
        assert "Εργαλείο:" in footer_txt and "Tool:" not in footer_txt

        # Verify top Sheets ribbon tab is docked (no dropdown overlay) & localized in Greek
        page.click("#topMenu_sheets")
        page.wait_for_selector("#cadRibbonDeck[data-ribbon-tab='sheets']", timeout=10000)
        assert page.locator(".menu-dropdown").count() == 0
        dd_el = page.locator("#cadRibbonDeck").inner_text()
        assert "Χάρτης Lux" in dd_el and "Θερμοχάρτης" not in dd_el
        assert "Πίνακες DIN" in dd_el
        page.keyboard.press("Escape")
        page.wait_for_selector("#cadRibbonDeck[data-ribbon-tab='tools']", timeout=10000)

        page.click("#topMenu_project")
        page.click("#rbNav_supply")
        assert page.locator("#reportLangSel").input_value() == "el"

        page.click("#topMenu_calcs")
        page.click("#rbNav_circuits")
        s5_txt = page.locator("#stage5EngSummary").inner_text()
        assert "Ηλεκτρικοί Πίνακες" in s5_txt
        assert "Συμμόρφωση" in s5_txt

        # 2. Greek BOQ sections (ΕΝΟΤΗΤΑ 01..10), localized table headers & zero mistranslations
        page.click("#rbNav_boq")
        page.wait_for_selector("#boqBody tr.boq-sec-row", timeout=10000)
        sec_headers = page.locator("#boqBody tr.boq-sec-row").all_inner_texts()
        assert len(sec_headers) >= 7
        assert sec_headers[0].startswith("ΕΝΟΤΗΤΑ 01"), f"Greek BOQ headers: {sec_headers[:3]}"
        assert sec_headers[-1].startswith("ΕΝΟΤΗΤΑ 10"), f"Greek BOQ headers: {sec_headers[-3:]}"
        boq_table_txt = page.locator("#boqBody").locator("..").inner_text()
        assert "Υποσύνολο (χωρίς ΦΠΑ)" in boq_table_txt and "Γενικό Σύνολο" in boq_table_txt
        assert "Subtotal" not in boq_table_txt and "Grand Total" not in boq_table_txt
        for bad_el in ("Καμπινέ", "Αφιερωμένης", "Εσχάρες"):
            assert bad_el not in boq_table_txt, f"Mistranslation '{bad_el}' shown in /el BOQ"

        # 3. Overhead EAC supply (EAC Form page) + Per-Phase RCCB/MCB (Systems page)
        page.click("#rbNav_eac_form")
        page.wait_for_selector("#eacMetaBox", timeout=10000)
        page.select_option("#eacSupplyConn", "overhead")
        page.screenshot(path=str(shot_dir / "v4_05_eac_form_branding.png"), full_page=False)

        page.click("#topMenu_project")
        page.click("#rbNav_systems")
        page.wait_for_selector("#briefBox", timeout=10000)
        page.select_option("#boardProtMode", "rccb_mcb")
        assert "●" in (page.locator("#btnRunSolve").text_content() or "")
        prev_seq = _solve_seq(page)
        page.click("#btnRunSolve")
        _wait_for_next_solve(page, prev_seq, expected="Επιτυχής επίλυση")
        page.click("#topMenu_calcs")
        page.click("#rbNav_circuits")
        assert "Type 1+2" in page.locator("#stage5EngSummary").inner_text()
        page.click("#topMenu_sheets")
        page.click("#rbNav_sld")
        page.wait_for_selector("#sldSvg svg", timeout=15000)
        sld_html = page.locator("#sldSvg").inner_html() or ""
        assert "SPD ΤΥΠΟΥ 1+2" in sld_html
        assert "Q-L1/L2/L3" in sld_html and "F-L1/L2/L3" in sld_html
        page.click("#rbNav_boards")
        page.wait_for_selector("#boardsSvg svg", timeout=15000)
        boards_html = page.locator("#boardsSvg").inner_html() or ""
        assert "Q-L1" in boards_html and "Q-L2" in boards_html and "Q-L3" in boards_html
        assert "F-L1" in boards_html and "F-L2" in boards_html and "F-L3" in boards_html

        # 4. Anchor selector updates #btnDbMode cleanly in Greek (no broken "Κλικ Ερμάριο")
        page.click("#topMenu_tools")
        page.select_option("#anchorTargetSel", "meter")
        btn_db_idle = page.locator("#btnDbMode").text_content() or ""
        assert "Μετακίνηση:" in btn_db_idle and "Ερμάριο Μετρητή" in btn_db_idle
        assert "Κλικ Ερμάριο" not in btn_db_idle
        page.click("#btnDbMode")
        assert "Ερμάριο Μετρητή" in (page.locator("#btnDbMode").text_content() or "")
        page.click("#btnDbMode")

        # 5. Workspace empty #projectSel shows Greek placeholder
        page.click("#topMenu_project")
        page.click("#rbNav_workspace")
        page.wait_for_function(
            "() => { const s = document.getElementById('projectSel'); "
            "return s && s.options && s.options.length >= 1; }",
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

        page2 = ctx.new_page()
        page2.goto(f"{workbench_url}/el", wait_until="networkidle", timeout=30000)
        page2.click("#langSwitch a[href='/']")
        page2.wait_for_function("() => document.documentElement.lang === 'en'", timeout=20000)
        page2.close()

        browser.close()

    assert http_errors == [], (
        f"Greek UI HTTP >=400 errors: {http_errors} (console={console_errors})"
    )
    assert console_errors == [], f"Greek UI console errors: {console_errors}"
    assert page_errors == [], f"Greek UI uncaught page errors: {page_errors}"


@pytest.mark.ui
def test_workbench_v2_interactive_cad_features(workbench_url: str, tmp_path: Path) -> None:
    """E2E Chrome test for Workbench v2: Model Tree, Inspector, Layers, Symbol Place, Ruler & KB."""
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
            lambda m: console_errors.append(f"{m.type}: {m.text}") if m.type == "error" else None,
        )
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on(
            "response",
            lambda r: (
                http_errors.append(f"HTTP {r.status} {r.url}")
                if r.status >= 400 and not r.url.endswith("/favicon.ico")
                else None
            ),
        )

        page.goto(workbench_url, wait_until="networkidle", timeout=60000)
        page.wait_for_function(
            "() => { const el = document.getElementById('kpiSupply'); "
            "return el && el.textContent && el.textContent.trim() !== '—'; }",
            timeout=45000,
        )

        # 0. Lean 4-Tab CAD Top Ribbon (Zero Dropdowns), Rich Hover Tooltip & Ribbon Minimize
        page.click("#topMenu_sheets")
        page.wait_for_selector("#cadRibbonDeck[data-ribbon-tab='sheets']", timeout=10000)
        assert page.locator(".menu-dropdown").count() == 0
        dd_txt = page.locator("#cadRibbonDeck").inner_text()
        assert "Lux Map" in dd_txt
        assert "DIN Boards" in dd_txt
        page.screenshot(path=str(shot_dir / "v4_02_top_menu_dropdown.png"), full_page=False)
        page.keyboard.press("Escape")
        page.wait_for_selector("#cadRibbonDeck[data-ribbon-tab='tools']", timeout=10000)
        assert page.locator("#cadToolStrip").is_visible()

        page.click("#topMenu_project")
        page.hover("#rbNav_systems")
        page.wait_for_selector(".rtip-popover", timeout=10000)
        tip_txt = page.locator(".rtip-popover").inner_text()
        assert "RCBO" in tip_txt and "EV" in tip_txt
        assert (
            page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 2")
            is False
        )
        page.screenshot(path=str(shot_dir / "v4_02b_hover_tooltip.png"), full_page=False)
        page.mouse.move(720, 450)

        page.click("#btnToggleRibbon")
        assert page.locator("#cadRibbonDeck").count() == 0
        page.click("#btnToggleRibbon")
        assert page.locator("#cadRibbonDeck").is_visible()

        # 0b. How to Use guide modal, Files & Plans Studio & Export Pack deliverables
        page.click("#btnHowToUse")
        page.wait_for_selector("#howToUseModal", timeout=10000)
        page.screenshot(path=str(shot_dir / "v3_02_how_to_use_modal.png"), full_page=False)
        page.keyboard.press("Escape")
        assert page.locator("#howToUseModal").count() == 0

        page.click("#topMenu_project")
        page.click("#rbNav_setup")
        page.wait_for_selector("#projectSetupStudio", timeout=10000)
        assert page.locator("#setupDropzone").is_visible()
        assert page.locator("[data-demo-card]").count() == 5
        assert page.locator('[data-demo-card="apartment_block_cyprus"]').count() == 1
        page.screenshot(path=str(shot_dir / "v3_03_setup_studio.png"), full_page=False)

        page.click("#topMenu_calcs")
        page.click("#rbNav_export")
        page.wait_for_selector("#exportPackView", timeout=10000)
        page.screenshot(path=str(shot_dir / "v3_04_export_pack.png"), full_page=False)

        # 1. Calcs & Export -> Circuits -> Click a row -> BS 7671 Calc Card in Right Inspector
        page.click("#rbNav_circuits")
        page.locator("#circuitsBody tr").first.locator("td").first.click()
        page.wait_for_selector("#inspCircuitCalcCard", timeout=10000)
        calc_txt = page.locator("#inspCircuitCalcCard").inner_text()
        assert "Design Ib / Breaker In" in calc_txt
        assert "Voltage Drop" in calc_txt
        page.screenshot(path=str(shot_dir / "07_v2_circuit_inspector.png"), full_page=False)

        # 2. Breaker override + manual batch Undo/Redo + Apply (toggle Auto-Sync OFF, then ON)
        page.click("#btnAidAutoSync")
        assert page.get_attribute("#btnAidAutoSync", "aria-pressed") == "false"
        page.select_option("#inspCircBreaker", "16")
        assert page.locator("#pendingEditsBar").is_visible()
        page.click("#btnUndo")
        assert page.locator("#pendingEditsBar").count() == 0
        page.click("#btnRedo")
        assert page.locator("#pendingEditsBar").is_visible()
        prev_seq = _solve_seq(page)
        page.click("#pendingEditsBar button:has-text('Apply')")
        _wait_for_next_solve(page, prev_seq)
        assert page.locator("#pendingEditsBar").count() == 0
        page.click("#btnAidAutoSync")
        assert page.get_attribute("#btnAidAutoSync", "aria-pressed") == "true"

        # 3. Model Tree -> click Room -> Drawing Set + Room Inspector + live Knowledge DB card
        page.click("#topMenu_tools")
        page.click("#btnDrawerTree")
        page.wait_for_selector("#modelTreePanel", timeout=10000)
        page.locator("[data-tree-room]").first.click()
        page.wait_for_selector("#inspRoomKnowledgeCard", timeout=15000)
        kb_room_txt = page.locator("#inspRoomKnowledgeCard").inner_text()
        assert "Target:" in kb_room_txt
        page.screenshot(path=str(shot_dir / "08_v2_model_tree_room_cad.png"), full_page=False)

        # 3b. Per-Room Floorplan Workspace: vector zoom, dim/hide isolation, stepping & Auto-Sync
        full_vb_w = page.evaluate("""() => {
            const svg = document.querySelector('#floorplanSvg svg');
            const vb = svg ? (svg.getAttribute('viewBox') || '').split(/\\s+/).map(Number) : [];
            return vb.length === 4 ? vb[2] : 0;
        }""")
        assert full_vb_w > 300
        page.click("#btnInspFocusRoom")
        page.wait_for_selector("#roomFocusBar", timeout=10000)
        focused_rid_1 = page.get_attribute("#floorplanSvg", "data-focused-room")
        assert focused_rid_1, "Expected data-focused-room attribute when focused on a room"
        room_vb_w = page.evaluate("""() => {
            const svg = document.querySelector('#floorplanSvg svg');
            const vb = svg ? (svg.getAttribute('viewBox') || '').split(/\\s+/).map(Number) : [];
            return vb.length === 4 ? vb[2] : 9999;
        }""")
        assert room_vb_w < full_vb_w * 0.72, (
            f"Expected room focus viewBox width ({room_vb_w}) < 72% of full ({full_vb_w})"
        )
        # Verify neighboring room devices are dimmed and pointer-events protected
        other_dev_dim = page.evaluate(
            """(rid) => {
                const sel = '#floorplanSvg [data-device-id][data-room-id]';
                const devs = Array.from(document.querySelectorAll(sel));
                const other = devs.find(el => el.getAttribute('data-room-id') !== rid);
                if (!other) return { found: false };
                const cs = getComputedStyle(other);
                return { found: true, opacity: parseFloat(cs.opacity), pe: cs.pointerEvents };
            }""",
            focused_rid_1,
        )
        assert other_dev_dim["found"] and other_dev_dim["opacity"] <= 0.20, (
            f"Expected dimmed outside-room device, got {other_dev_dim}"
        )
        assert other_dev_dim["pe"] == "none", (
            f"Expected pointer-events:none on outside-room device, got {other_dev_dim}"
        )
        page.screenshot(path=str(shot_dir / "16_per_room_focus_dim.png"), full_page=False)

        # Toggle Hide context mode -> neighboring room devices hidden completely
        page.click("#btnRoomCtxHide")
        assert page.get_attribute("#floorplanSvg", "data-room-context") == "hide"
        other_dev_hide = page.evaluate(
            """(rid) => {
                const sel = '#floorplanSvg [data-device-id][data-room-id]';
                const devs = Array.from(document.querySelectorAll(sel));
                const other = devs.find(el => el.getAttribute('data-room-id') !== rid);
                return other ? getComputedStyle(other).display : 'missing';
            }""",
            focused_rid_1,
        )
        assert other_dev_hide == "none", (
            f"Expected hidden outside-room device, got {other_dev_hide}"
        )
        page.screenshot(path=str(shot_dir / "17_per_room_focus_hide.png"), full_page=False)
        page.click("#btnRoomCtxDim")

        # Mark room Done + step to Next Room + verify Auto-Sync edit stays locked in focused room
        page.click("#btnToggleRoomReviewed")
        assert page.get_attribute("#btnToggleRoomReviewed", "aria-pressed") == "true"
        assert "1/" in (page.locator("#btnToggleRoomReviewed").inner_text() or "")
        page.click("#btnNextRoom")
        focused_rid_2 = page.get_attribute("#floorplanSvg", "data-focused-room")
        assert focused_rid_2 and focused_rid_2 != focused_rid_1
        assert (page.locator("#roomFocusIndex").text_content() or "").startswith("2/")

        # Change ceiling height inside focused room -> Auto-Sync runs and stays focused on same room
        prev_rf_seq = _solve_seq(page)
        page.fill("#inspRoomCeilingInput", "3200")
        _wait_for_next_solve(page, prev_rf_seq)
        assert page.get_attribute("#floorplanSvg", "data-focused-room") == focused_rid_2
        assert page.locator("#roomFocusBar").is_visible()

        # Exit back to All Rooms cleanly
        page.click("#btnExitRoomFocus")
        assert page.locator("#roomFocusBar").count() == 0
        assert page.get_attribute("#floorplanSvg", "data-focused-room") is None

        # 4. CAD Symbols Drawer + Anchor Relocate + Auto-Applied Symbol Place & Rotation
        page.click("#btnDrawerCad")
        page.wait_for_selector("#layersPalettePanel", timeout=10000)
        page.locator("#layersPalettePanel .anchor-quick-grid button:has-text('Meter')").click()
        page.wait_for_selector("#cadModeBanner", timeout=10000)
        assert "Meter" in (page.locator("#cadModeBanner").text_content() or "")
        page.keyboard.press("Escape")
        assert page.locator("#cadModeBanner").count() == 0

        # 4a. Docked Side CAD Layers Panel (AutoCAD/Rhino style, zero top-bar dropdown)
        assert page.locator("#cadActiveLayerBtn").count() == 0
        assert page.locator("#cadLayerQuickPopover").count() == 0
        page.click("#rightDockTab_layers")
        page.wait_for_selector("#cadLayersSidePanel", timeout=5000)

        # Verify Layers panel is genuinely docked on the right side beside the floorplan canvas
        fp_box_lyr = page.locator("#floorplanSvg").bounding_box()
        side_box = page.locator("#cadLayersSidePanel").bounding_box()
        assert fp_box_lyr is not None and side_box is not None
        assert side_box["x"] >= fp_box_lyr["x"] + fp_box_lyr["width"] - 12, (
            f"Expected Layers panel docked on right side, got fp={fp_box_lyr} side={side_box}"
        )
        assert side_box["height"] > 350, f"Expected full-height side layers panel, got {side_box}"

        # 0ms visibility toggle right from the docked side panel
        page.uncheck("#cadLayersSidePanel input[data-layer-toggle='e_cond_lighting']")
        conduit_disp = page.evaluate("""() => {
            const el = document.querySelector('#floorplanSvg [data-cad-layer="e_cond_lighting"]');
            return el ? getComputedStyle(el).display : 'missing';
        }""")
        assert conduit_disp == "none", f"Expected lighting conduits hidden, got {conduit_disp}"
        page.check("#cadLayersSidePanel input[data-layer-toggle='e_cond_lighting']")

        # Expand inline layer properties drawer (color / opacity / plot) & capture side panel shot
        page.click("#cadLayersSidePanel [data-side-props='e_sockets']")
        page.wait_for_selector(
            "#cadLayersSidePanel [data-side-props-drawer='e_sockets']", timeout=5000
        )
        page.screenshot(path=str(shot_dir / "13_cad_layers_side_panel.png"), full_page=False)
        page.click("#cadLayersSidePanel [data-side-props='e_sockets']")

        # Fade Architecture 35% button inside side panel
        page.click("#btnFadeArchLayers")
        wall_op = page.evaluate("""() => {
            const el = document.querySelector('#floorplanSvg [data-cad-layer="walls"]');
            return el ? parseFloat(getComputedStyle(el).opacity) : -1;
        }""")
        assert 0.25 <= wall_op <= 0.45, f"Expected faded walls opacity ~0.35, got {wall_op}"
        page.click("#btnFadeArchLayers")

        # Create custom layer inline inside the docked side panel + lock e_sockets
        page.click("#btnSideNewLayer")
        page.wait_for_selector("#sideNewLayerForm", timeout=5000)
        page.fill("#sideNewLayerName", "Security CCTV")
        page.fill("#sideNewLayerCode", "E-CCTV")
        page.click("#btnSideCreateLayer")
        page.wait_for_selector("#cadLayersSidePanel:has-text('E-CCTV')", timeout=5000)
        page.click("#cadLayersSidePanel [data-side-lock='e_sockets']")

        sock_pe = page.evaluate("""() => {
            const el = document.querySelector('#floorplanSvg [data-cad-layer="e_sockets"]');
            return el ? getComputedStyle(el).pointerEvents : 'missing';
        }""")
        assert sock_pe == "none", f"Expected locked e_sockets pointer-events: none, got {sock_pe}"

        # Optional full Table Layer Properties Manager modal shows custom layer cleanly
        page.click("#btnOpenLayerManager")
        page.wait_for_selector("#cadLayerManagerModal", timeout=5000)
        page.wait_for_selector("#cadLayerManagerModal tr:has-text('E-CCTV')", timeout=5000)
        page.screenshot(path=str(shot_dir / "14_cad_layer_manager_modal.png"), full_page=False)
        page.click("#btnCloseLayerManager")
        assert page.locator("#cadLayerManagerModal").count() == 0

        # Reset active layer back to AUTO & unlock all directly from docked side panel
        page.click("#btnSideUnlockAll")
        page.click("#btnSideLayerAuto")

        page.click("[data-palette-symbol='emergency_luminaire']")
        page.wait_for_selector("#cadModeBanner", timeout=10000)
        svg_box = page.locator("#floorplanSvg svg").bounding_box()
        assert svg_box is not None
        page.mouse.click(
            svg_box["x"] + svg_box["width"] * 0.35,
            svg_box["y"] + svg_box["height"] * 0.42,
        )
        assert page.locator("#propertyInspector").get_attribute("data-inspector-kind") == "device"
        # Auto-Sync applies the new symbol into the real solved SVG with ZERO click on Apply!
        page.wait_for_selector(
            "#floorplanSvg svg [data-device-id^='CUST_EMERGE']",
            timeout=45000,
        )
        ang_before = (
            page.locator("#floorplanSvg svg [data-device-id^='CUST_EMERGE']").first.get_attribute(
                "data-wall-angle"
            )
            or "0.0"
        )
        # Rotate 90° CW from Device Inspector and verify automatic SVG re-render
        page.click("#inspBtnRotCw")
        page.wait_for_function(
            """(prev) => {
                const el = document.querySelector(
                    "#floorplanSvg svg [data-device-id^='CUST_EMERGE']"
                );
                return Boolean(
                    el &&
                    el.getAttribute('data-wall-angle') !== prev &&
                    el.getAttribute('data-rot-manual') === '1'
                );
            }""",
            arg=ang_before,
            timeout=45000,
        )
        page.screenshot(path=str(shot_dir / "09_v2_layers_symbol_place.png"), full_page=False)

        # 4b. Move device while zoomed: 1:1 overlay alignment, no jump, no leftover blue dot
        page.click("button[data-zoom='in']")
        stage_before_move = page.evaluate(
            "() => document.querySelector('#floorplanSvg .svg-canvas-stage')"
            "?.getBoundingClientRect().toJSON()"
        )
        page.click("button:has-text('Move on Floorplan')")
        page.wait_for_selector("#cadModeBanner", timeout=10000)
        stage_during_move = page.evaluate(
            "() => document.querySelector('#floorplanSvg .svg-canvas-stage')"
            "?.getBoundingClientRect().toJSON()"
        )
        assert abs(stage_during_move["y"] - stage_before_move["y"]) < 2.0, (
            f"Move mode shifted floorplan vertically: {stage_before_move} vs {stage_during_move}"
        )
        fp_box_mv = page.locator("#floorplanSvg").bounding_box()
        assert fp_box_mv is not None
        mv_tx = fp_box_mv["x"] + fp_box_mv["width"] * 0.48
        mv_ty = fp_box_mv["y"] + fp_box_mv["height"] * 0.48
        page.mouse.move(mv_tx, mv_ty)
        page.wait_for_selector("#floorplanSvg svg.cad-ruler-overlay", timeout=10000)
        ov_align = page.evaluate(
            """() => {
                const stEl = document.querySelector('#floorplanSvg .svg-canvas-stage');
                const ovEl = document.querySelector('#floorplanSvg svg.cad-ruler-overlay');
                const st = stEl?.getBoundingClientRect();
                const ov = ovEl?.getBoundingClientRect();
                return {
                    stW: st?.width ?? 0, stH: st?.height ?? 0,
                    ovW: ov?.width ?? 0, ovH: ov?.height ?? 0,
                };
            }"""
        )
        assert abs(ov_align["ovW"] - ov_align["stW"]) < 2.0
        assert abs(ov_align["ovH"] - ov_align["stH"]) < 2.0, (
            f"CAD overlay SVG height mismatched floorplan stage height: {ov_align}"
        )
        prev_seq_mv = _solve_seq(page)
        page.mouse.click(mv_tx, mv_ty)
        _wait_for_next_solve(page, prev_seq_mv)
        leftover_circles = page.locator("#floorplanSvg svg.cad-ruler-overlay circle").count()
        assert leftover_circles == 0, (
            f"Expected 0 leftover move circles after auto-sync, got {leftover_circles}"
        )
        page.click("button[data-zoom='fit']")

        # 5. Interactive Ruler tool + Split Floorplan & SLD view
        page.click("#cadToolMeasure")
        svg_box = page.locator("#floorplanSvg svg").bounding_box()
        assert svg_box is not None
        page.mouse.click(
            svg_box["x"] + svg_box["width"] * 0.25,
            svg_box["y"] + svg_box["height"] * 0.40,
        )
        page.mouse.click(
            svg_box["x"] + svg_box["width"] * 0.55,
            svg_box["y"] + svg_box["height"] * 0.40,
        )
        page.wait_for_selector("#rulerReadout", timeout=10000)
        ruler_txt = page.locator("#rulerReadout").inner_text()
        assert "m (" in ruler_txt and "mm)" in ruler_txt

        page.click("#btnSplitPlanSld")
        page.wait_for_selector("#splitPlanSldGrid", timeout=10000)
        page.screenshot(path=str(shot_dir / "10_v2_split_plan_sld_ruler.png"), full_page=False)
        page.click("#btnSplitPlanSld")

        # 5b. E-101 2D Lux Heatmap sheet & instant CAD Layer toggle
        page.click("#btnSheetHeatmap")
        page.wait_for_selector("#floorplanSvg .lux-heatmap rect", timeout=10000)
        hm_rects = page.locator("#floorplanSvg .lux-heatmap rect").count()
        assert hm_rects > 20, f"Expected >20 Lux heatmap cells, got {hm_rects}"
        assert "500+ lx" in (page.locator("#floorplanSvg").text_content() or "")
        page.screenshot(path=str(shot_dir / "12_v2_lux_heatmap.png"), full_page=False)

        page.click("#rightDockTab_layers")
        page.wait_for_selector("#cadLayersSidePanel", timeout=5000)
        page.uncheck("#cadLayersSidePanel input[data-layer-toggle='heatmap']")
        hm_disp = page.evaluate("""() => {
            const el = document.querySelector('#floorplanSvg .lux-heatmap');
            return el ? getComputedStyle(el).display : 'missing';
        }""")
        assert hm_disp == "none", f"Expected Lux heatmap hidden on layer uncheck, got {hm_disp}"
        page.check("#cadLayersSidePanel input[data-layer-toggle='heatmap']")
        hm_disp_on = page.evaluate("""() => {
            const el = document.querySelector('#floorplanSvg .lux-heatmap');
            return el ? getComputedStyle(el).display : 'missing';
        }""")
        assert hm_disp_on != "none", (
            f"Expected Lux heatmap visible after re-check, got {hm_disp_on}"
        )

        # 5c. Interactive Distribution Board Studio (E-204) & Editable Board Inspector
        page.click("#topMenu_sheets")
        page.click("#rbNav_boards")
        page.wait_for_selector("#boardsManageBar [data-board-chip]", timeout=15000)
        page.wait_for_selector("#boardsSvg svg .e204-board-card[data-board-id]", timeout=15000)
        # Click directly on a board card inside the E-204 SVG to open the Board Inspector
        page.locator("#boardsSvg svg .e204-board-card[data-board-id]").first.click(
            position={"x": 20, "y": 20}
        )
        page.wait_for_selector(
            "#propertyInspector[data-inspector-kind='board']",
            timeout=10000,
        )
        # Modify Board Tag + Display Name, IP rating, protection & isolator (Auto-Sync)
        page.fill("#inspBoardShortLabel", "MDB-GF")
        page.fill("#inspBoardDisplayName", "Villa Main Panel")
        page.select_option("#inspBoardIp", "IP55")
        page.select_option("#inspBoardProtMode", "rccb_mcb")
        page.select_option("#inspBoardIsolator", "100")
        # Inline-rename first circuit way directly inside Board Inspector Section 5
        page.locator("#propertyInspector [data-edit-circuit-label]").first.click()
        page.locator("#propertyInspector [data-board-circuit-tag]").first.fill("L1-DAY")
        page.locator("#propertyInspector [data-board-circuit-desc]").first.fill(
            "Living Feature Lights"
        )
        page.wait_for_function(
            """() => {
                const svg = document.querySelector('#boardsSvg svg');
                const txt = svg ? (svg.textContent || '') : '';
                const chipTxt = document.querySelector('#boardsManageBar')?.textContent || '';
                return (
                    txt.includes('MDB-GF') &&
                    txt.includes('Villa Main Panel') &&
                    txt.includes('L1-DAY') &&
                    txt.includes('Living Feature Lights') &&
                    txt.includes('IP55') &&
                    txt.includes('F-L1') &&
                    chipTxt.includes('MDB-GF')
                );
            }""",
            timeout=45000,
        )
        # Reorder a circuit way on the DIN rail and verify Auto-Sync completes cleanly
        prev_ord_seq = _solve_seq(page)
        page.locator("#propertyInspector [data-move-down]").first.click()
        _wait_for_next_solve(page, prev_ord_seq)
        # Create a new custom sub-board right from the E-204 Boards Studio bar
        page.click("#btnBoardsTabAddSubBoard")
        page.wait_for_selector("#boardsAddSubBoardForm", timeout=5000)
        page.fill("#boardsNewSubId", "DB-GARAGE")
        page.fill("#boardsNewSubFloor", "GF")
        page.fill("#boardsNewSubLen", "18")
        page.click("#btnBoardsConfirmAddSubBoard")
        page.wait_for_function(
            """() => {
                const svg = document.querySelector('#boardsSvg svg');
                const txt = svg ? (svg.textContent || '') : '';
                const chip = document.querySelector(
                    '#boardsManageBar [data-board-chip="DB-GARAGE"]'
                );
                return txt.includes('DB-GARAGE') && Boolean(chip);
            }""",
            timeout=45000,
        )
        page.screenshot(path=str(shot_dir / "15_e204_boards_editor.png"), full_page=False)

        # 5d. Rename Floorplan Device & Room -> live Auto-Sync onto Floorplan SVG & Room Focus Bar
        page.click("#topMenu_sheets")
        page.click("#rbSheet_combined")
        page.wait_for_selector("#floorplanSvg svg", timeout=15000)
        page.wait_for_function(
            """() => {
                const txt = document.querySelector('#floorplanSvg svg')?.textContent || '';
                return txt.includes('MDB-GF');
            }""",
            timeout=15000,
        )
        # Focus first room via #floorplanRoomSel -> opens Room Inspector & Room Focus Bar
        room_val_lbl = page.evaluate("""() => {
            const sel = document.getElementById('floorplanRoomSel');
            return sel && sel.options.length > 1 ? sel.options[1].value : '';
        }""")
        assert room_val_lbl, "Expected room option in #floorplanRoomSel"
        page.select_option("#floorplanRoomSel", room_val_lbl)
        page.wait_for_selector("#roomFocusBar", timeout=10000)
        if page.locator("#rightDockTab_inspector").is_visible():
            page.click("#rightDockTab_inspector")
        page.wait_for_selector("#inspRoomLabelInput", timeout=10000)
        page.fill("#inspRoomLabelInput", "Master Lounge Custom")
        page.wait_for_function(
            """() => {
                const svgTxt = document.querySelector('#floorplanSvg svg')?.textContent || '';
                const rfbTxt = document.querySelector('#roomFocusTitle')?.textContent || '';
                const selTxt = document.querySelector('#floorplanRoomSel')?.textContent || '';
                return (
                    svgTxt.includes('Master Lounge Custom') &&
                    rfbTxt.includes('Master Lounge Custom') &&
                    selTxt.includes('Master Lounge Custom')
                );
            }""",
            timeout=45000,
        )
        # Select first device listed in Room Inspector -> rename Item Label -> verify on SVG
        page.locator("#propertyInspector .insp-device-list .insp-list-btn").first.click()
        page.wait_for_selector("#inspDeviceLabelInput", timeout=10000)
        page.fill("#inspDeviceLabelInput", "TV-SKT-1")
        page.wait_for_function(
            """() => {
                const svgTxt = document.querySelector('#floorplanSvg svg')?.textContent || '';
                return svgTxt.includes('TV-SKT-1');
            }""",
            timeout=45000,
        )
        page.screenshot(path=str(shot_dir / "19_editable_labels_floorplan.png"), full_page=False)
        page.click("#btnExitRoomFocus")

        # 6. Live Knowledge DB Search Drawer
        page.click("#topMenu_calcs")
        page.click("#rbNav_knowledge")
        page.wait_for_selector("#knowledgeDrawerPanel", timeout=10000)
        page.fill("#kbSearchInput", "stairwell emergency")
        page.wait_for_selector("#kbSearchResults .kb-hit-card", timeout=15000)
        kb_hits = page.locator("#kbSearchResults .kb-hit-card").count()
        assert kb_hits >= 1
        page.screenshot(path=str(shot_dir / "11_v2_knowledge_db.png"), full_page=False)

        # 7. Self-Serve Forgot Password Flow & SaaS Readiness Strip (Issue #10)
        page.click("#topMenu_project")
        page.click("#rbNav_workspace")
        page.wait_for_selector("#saasReadinessStrip", timeout=10000)
        readiness_txt = page.locator("#saasReadinessStrip").inner_text()
        assert "Billing" in readiness_txt and "Email" in readiness_txt

        page.click("#hdrAccountBtn")
        page.wait_for_selector("#authModal", timeout=10000)
        page.click("#forgotPasswordBtn")
        page.fill("#mEmail", "etek-engineer@cyprus.cy")
        page.click("#authModal button[type='submit']")
        page.wait_for_selector("#authInfoMsg", timeout=10000)
        assert "If an account exists" in (page.locator("#authInfoMsg").text_content() or "")
        page.click("#authModal button:has-text('Close')")

        browser.close()

    assert http_errors == [], (
        f"Workbench v2 HTTP >=400 errors: {http_errors} (console={console_errors})"
    )
    assert console_errors == [], f"Workbench v2 console errors: {console_errors}"
    assert page_errors == [], f"Workbench v2 uncaught page errors: {page_errors}"
