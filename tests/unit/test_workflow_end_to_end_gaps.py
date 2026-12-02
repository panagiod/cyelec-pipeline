"""End-to-end regression tests covering all workflow gaps from upload to final ZIP export."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from cyelec.export.pdf_renderer import is_weasyprint_available
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from cyelec.api.app import create_app
from cyelec.models.building import Point2D
from cyelec.models.electrical import (
    CustomDeviceSpec,
    DesignOverrides,
    ReviewFlag,
    ReviewSeverity,
)
from cyelec.pipeline import export_phase3_deliverables, run_phase2_pipeline
from cyelec.synth.benchmarks import generate_benchmark_dxf


def _make_png_bytes(text: str = "GF", size: tuple[int, int] = (400, 300)) -> bytes:
    img = Image.new("RGB", size, (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([20, 20, size[0] - 20, size[1] - 20], outline=(0, 0, 0), width=4)
    draw.text((40, 40), text, fill=(0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_single_page_pdf_bytes(label: str = "P1") -> bytes:
    img = Image.new("RGB", (400, 300), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([30, 30, 370, 270], outline=(20, 20, 20), width=3)
    draw.text((50, 50), label, fill=(20, 20, 20))
    buf = io.BytesIO()
    img.save(buf, format="PDF", resolution=150.0)
    return buf.getvalue()


def test_pdf_combine_images_and_pdfs_feeds_preflight(tmp_path: Path) -> None:
    """Multiple PNG images and multi-PDF uploads combine cleanly into a preflightable PDF."""
    app = create_app(db_path=tmp_path / "test_combine.db")
    client = TestClient(app)

    # 1. Combine 2 PNG floorplan photos -> 2-page PDF -> preflight succeeds
    png_gf = _make_png_bytes("GROUND FLOOR")
    png_1f = _make_png_bytes("FIRST FLOOR")
    resp = client.post(
        "/v1/pdf/combine",
        files=[
            ("files", ("ground_floor.png", png_gf, "image/png")),
            ("files", ("first_floor.png", png_1f, "image/png")),
        ],
    )
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("application/pdf")
    merged_pdf = resp.content
    assert merged_pdf.startswith(b"%PDF")

    pre = client.post(
        "/v1/pdf/preflight",
        files={"file": ("combined_floorplans.pdf", merged_pdf, "application/pdf")},
    )
    assert pre.status_code == 200, pre.text
    pre_data = pre.json()
    assert pre_data["page_count"] == 2

    # 2. Combine 2 single-page PDFs -> 2-page PDF
    pdf1 = _make_single_page_pdf_bytes("GF")
    pdf2 = _make_single_page_pdf_bytes("1F")
    resp2 = client.post(
        "/v1/pdf/combine",
        files=[
            ("files", ("GF.pdf", pdf1, "application/pdf")),
            ("files", ("1F.pdf", pdf2, "application/pdf")),
        ],
    )
    assert resp2.status_code == 200, resp2.text
    pre2 = client.post(
        "/v1/pdf/preflight",
        files={"file": ("merged.pdf", resp2.content, "application/pdf")},
    )
    assert pre2.status_code == 200
    assert pre2.json()["page_count"] == 2

    # 3. Unsupported file format rejected cleanly with HTTP 400
    bad = client.post(
        "/v1/pdf/combine",
        files=[("files", ("notes.docx", b"PK\x03\x04dummy", "application/octet-stream"))],
    )
    assert bad.status_code == 400


def test_multifloor_move_and_custom_device_stay_on_1f() -> None:
    """Moving or placing a device on 1F with overlapping (x,y) coordinates never teleports to GF."""
    bldg = generate_benchmark_dxf("villa_2storey")
    base = run_phase2_pipeline(bldg)

    room_floor = {r.id: r.floor for r in base.design.building.rooms}
    rooms_1f = [r for r in base.design.building.rooms if r.floor == "1F"]
    assert len(rooms_1f) >= 2, "villa_2storey must have multiple 1F rooms"

    # Pick an existing device on 1F and move it to the centroid of another 1F room
    devs_1f = [d for d in base.spatial.devices if room_floor.get(d.room_id) == "1F"]
    assert devs_1f, "villa_2storey must have placed devices on 1F"
    target_dev = devs_1f[0]
    other_1f_room = next(r for r in rooms_1f if r.id != target_dev.room_id)
    xs = [p.x_mm for p in other_1f_room.polygon_mm]
    ys = [p.y_mm for p in other_1f_room.polygon_mm]
    cx = (min(xs) + max(xs)) / 2.0
    cy = (min(ys) + max(ys)) / 2.0

    # Place a custom device with an intentionally unresolvable room_id but explicit floor='1F'
    overrides = DesignOverrides(
        moved_devices_mm={target_dev.device_id: Point2D(x_mm=cx, y_mm=cy)},
        custom_devices=[
            CustomDeviceSpec(
                device_id="CUST_1F_TEST",
                room_id="UNKNOWN_FALLBACK",
                floor="1F",
                device_type="socket_twin",
                x_mm=cx,
                y_mm=cy,
            )
        ],
    )
    updated = run_phase2_pipeline(bldg, overrides=overrides)
    updated_room_floor = {r.id: r.floor for r in updated.design.building.rooms}
    dev_map = {d.device_id: d for d in updated.spatial.devices}

    assert target_dev.device_id in dev_map
    assert updated_room_floor[dev_map[target_dev.device_id].room_id] == "1F"
    assert "CUST_1F_TEST" in dev_map
    assert updated_room_floor[dev_map["CUST_1F_TEST"].room_id] == "1F"


def test_has_blockers_includes_selectivity_blockers(monkeypatch) -> None:
    """design.has_blockers must be True when fault/selectivity check emits a BLOCKER flag."""
    import cyelec.pipeline as pipeline_mod

    orig_eval = pipeline_mod.evaluate_fault_and_selectivity

    def _inject_blocker(*args, **kwargs):
        sel_res, flags = orig_eval(*args, **kwargs)
        flags.append(
            ReviewFlag(
                code="TEST_SELECTIVITY_BLOCKER",
                severity=ReviewSeverity.BLOCKER,
                category="bs7671",
                regulation_ref="BS 7671 Reg 434.5.1",
                message="Synthetic Icn fault-rating blocker for regression test.",
            )
        )
        return sel_res, flags

    monkeypatch.setattr(pipeline_mod, "evaluate_fault_and_selectivity", _inject_blocker)
    bldg = generate_benchmark_dxf("apartment_3bed")
    res = run_phase2_pipeline(bldg)
    assert any(f.code == "TEST_SELECTIVITY_BLOCKER" for f in res.design.review_flags)
    assert res.design.has_blockers is True


def test_lighting_heatmap_pdfs_exported_in_phase3_and_zip(
    tmp_path: Path, monkeypatch
) -> None:
    """E101_lighting_heatmap.pdf and per-floor heatmap PDFs must exist in Phase-3 exports."""
    import cyelec.pipeline as pipeline_mod

    bldg = generate_benchmark_dxf("villa_2storey")
    res = run_phase2_pipeline(bldg)
    out_dir = tmp_path / "phase3_out"
    real_weasy = is_weasyprint_available()

    if not real_weasy:
        def _fake_svg_to_pdf(src_svg: Path, pdf_path: Path, page_size: str = "A3 landscape"):
            pdf_path.write_bytes(b"%PDF-1.4\n%%EOF\n")
            return pdf_path, None

        monkeypatch.setattr(pipeline_mod, "export_svg_sheet_to_pdf", _fake_svg_to_pdf)

    outputs = export_phase3_deliverables(res, out_dir, export_pdf=True)

    pdf_names = {p.name for p in outputs.values() if p.suffix.lower() == ".pdf"}
    assert "E101_lighting_heatmap.pdf" in pdf_names
    assert "E101_lighting_heatmap_GF.pdf" in pdf_names
    assert "E101_lighting_heatmap_1F.pdf" in pdf_names
    min_bytes = 1000 if real_weasy else 10
    for name in (
        "E101_lighting_heatmap.pdf",
        "E101_lighting_heatmap_GF.pdf",
        "E101_lighting_heatmap_1F.pdf",
    ):
        p = out_dir / name
        assert p.exists() and p.stat().st_size > min_bytes


def test_cloud_workspace_and_building_solve_roundtrip(tmp_path: Path) -> None:
    """Cloud Workspace lifecycle: create -> save v1/v2 -> diff -> preview -> ZIP -> re-solve."""
    app = create_app(db_path=tmp_path / "workspace_e2e.db")
    client = TestClient(app)

    # 1. Create project
    proj_resp = client.post(
        "/v1/projects",
        json={"name": "Limassol Villa E2E", "description": "Workflow audit test"},
    )
    assert proj_resp.status_code == 201, proj_resp.text
    pid = proj_resp.json()["project_id"]

    # 2. Save v1 (standard apartment) and v2 (with EV charger + owner/permit metadata)
    bldg_dict = generate_benchmark_dxf("apartment_3bed").model_dump(mode="json")
    r1 = client.post(
        f"/v1/projects/{pid}/revisions",
        json={
            "building": bldg_dict,
            "overrides": {"earthing_system": "TT"},
            "notes": "Initial issue",
        },
    )
    assert r1.status_code == 201, r1.text
    assert r1.json()["summary"]["revision_number"] == 1

    r2 = client.post(
        f"/v1/projects/{pid}/revisions",
        json={
            "building": bldg_dict,
            "overrides": {
                "earthing_system": "TT",
                "residential_brief": {"ev_charger_kw": 7.4},
                "eac_metadata": {
                    "owner_name": "Nicos Georgiou",
                    "building_permit_no": "BP-2026-441",
                },
            },
            "notes": "Added EV charger & EAC owner",
        },
    )
    assert r2.status_code == 201, r2.text
    assert r2.json()["summary"]["revision_number"] == 2

    # 3. List revisions returns revision_number (never revision_no)
    rev_list = client.get(f"/v1/projects/{pid}/revisions")
    assert rev_list.status_code == 200
    revs = rev_list.json()
    assert len(revs) == 2
    assert {r["revision_number"] for r in revs} == {1, 2}

    # 4. Diff endpoint /v1/projects/{pid}/diff/1/2 works
    diff_resp = client.get(f"/v1/projects/{pid}/diff/1/2")
    assert diff_resp.status_code == 200, diff_resp.text
    diff_data = diff_resp.json()
    assert diff_data["rev_a"] == 1
    assert diff_data["rev_b"] == 2

    # 5. Open v2 in CAD Studio via /revisions/2/preview
    prev_resp = client.get(f"/v1/projects/{pid}/revisions/2/preview")
    assert prev_resp.status_code == 200, prev_resp.text
    prev_data = prev_resp.json()
    assert "<svg" in prev_data["floorplan_svg"]
    assert "<svg" in prev_data["lighting_heatmap_svg"]

    # 6. Download v2 ZIP directly via /revisions/2/bundle
    rev_zip = client.get(f"/v1/projects/{pid}/revisions/2/bundle")
    assert rev_zip.status_code == 200, rev_zip.text
    with zipfile.ZipFile(io.BytesIO(rev_zip.content)) as zf:
        names = set(zf.namelist())
        assert "E101_lighting_heatmap.svg" in names
        if is_weasyprint_available():
            assert "E101_lighting_heatmap.pdf" in names
        assert any(n.endswith(".dxf") for n in names)
        assert any(n.endswith(".xlsx") for n in names)

    # 7. Re-solve & export reloaded building via /v1/solve/building/preview & /bundle
    loaded_building = prev_data["result"]["design"]["building"]
    re_prev = client.post(
        "/v1/solve/building/preview",
        json={
            "building": loaded_building,
            "overrides": {
                "pv_capacity_kva": 6.0,
                "residential_brief": {"ev_charger_kw": 7.4},
            },
        },
    )
    assert re_prev.status_code == 200, re_prev.text
    assert "<svg" in re_prev.json()["sld_svg"]

    re_zip = client.post(
        "/v1/solve/building/bundle",
        json={
            "building": loaded_building,
            "overrides": {
                "pv_capacity_kva": 6.0,
                "residential_brief": {"ev_charger_kw": 7.4},
            },
        },
    )
    assert re_zip.status_code == 200, re_zip.text
    with zipfile.ZipFile(io.BytesIO(re_zip.content)) as zf:
        re_names = set(zf.namelist())
        assert "E101_lighting_heatmap.svg" in re_names
        if is_weasyprint_available():
            assert "E101_lighting_heatmap.pdf" in re_names
