"""Tests for PDF preflight, Blueprint Tracer -> DXF export, and 3-level luxury villa fixes."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from cyelec.api.app import create_app


def _make_scanned_raster_pdf(path: Path, pages: int = 3) -> None:
    """Create a genuine multi-page raster-only JPEG PDF (0 CAD vectors, 0 embedded text)."""
    imgs = [Image.new("RGB", (800, 560), color=(248 - i * 8, 250, 252)) for i in range(pages)]
    imgs[0].save(str(path), format="PDF", save_all=True, append_images=imgs[1:], resolution=100.0)


def test_scanned_pdf_preflight_and_page_image(tmp_path: Path) -> None:
    """Preflight detects scanned raster PDFs cleanly with thumbnails & high-res page imaging."""
    pdf_p = tmp_path / "scanned_villa.pdf"
    _make_scanned_raster_pdf(pdf_p, pages=3)

    client = TestClient(create_app())
    with pdf_p.open("rb") as f:
        r = client.post("/v1/pdf/preflight", files={"file": (pdf_p.name, f, "application/pdf")})
    assert r.status_code == 200
    pre = r.json()
    assert pre["classification"] == "scanned_raster"
    assert pre["page_count"] == 3
    assert pre["inspected_pages"] == 3
    assert pre["vector_floor_pages"] == []
    assert len(pre["pages"]) == 3
    for pg in pre["pages"]:
        assert pg["is_vector"] is False
        assert pg["vector_segments"] == 0
        assert pg["thumbnail_data_url"].startswith("data:image/jpeg;base64,")

    with pdf_p.open("rb") as f:
        r2 = client.post(
            "/v1/pdf/page-image",
            files={"file": (pdf_p.name, f, "application/pdf")},
            data={"page_no": "2"},
        )
    assert r2.status_code == 200
    img_body = r2.json()
    assert img_body["page_no"] == 2
    assert img_body["width_px"] >= 400
    assert img_body["image_data_url"].startswith("data:image/jpeg;base64,")


def test_traced_3level_luxury_villa_residential_scope_pool_panelboard_and_knx() -> None:
    """Tracing B1+GF+1F villa with Office, Plant Room, Cellar & Lift solves cleanly end-to-end."""
    client = TestClient(create_app())
    trace_payload = {
        "project_name": "Villa Avyana Peyia",
        "building_type": "independent_house",
        "floors": [
            {
                "floor": "B1",
                "submain_m": 6.0,
                "ceiling_height_mm": 3400.0,
                "db_location_mm": [5500.0, 9000.0],
                "rooms": [
                    {
                        "label": "ΜΗΧΑΝΟΣΤΑΣΙΟ / Pool Plant Room",
                        "room_type": "plant_room",
                        "polygon_mm": [[0, 0], [5000, 0], [5000, 4000], [0, 4000]],
                    },
                    {
                        "label": "ΠΛΥΣΤΑΡΙΟ / Laundry",
                        "room_type": "utility",
                        "polygon_mm": [[0, 4000], [5000, 4000], [5000, 8200], [0, 8200]],
                    },
                    {
                        "label": "ΚΕΛΑΡΙ / Wine Cellar",
                        "room_type": "storage",
                        "polygon_mm": [[5000, 0], [8500, 0], [8500, 4000], [5000, 4000]],
                    },
                    {
                        "label": "LIFT / Ανελκυστήρας",
                        "room_type": "lift_shaft",
                        "polygon_mm": [[5000, 4000], [6600, 4000], [6600, 5600], [5000, 5600]],
                    },
                    {
                        "label": "ΑΠΟΘΗΚΗ ΕΡΓΑΛΕΙΩΝ / Tool Storage",
                        "room_type": "storage",
                        "polygon_mm": [[6600, 4000], [16000, 4000], [16000, 9500], [6600, 9500]],
                    },
                ],
            },
            {
                "floor": "GF",
                "submain_m": 10.0,
                "ceiling_height_mm": 3400.0,
                "db_location_mm": [5200.0, 9500.0],
                "rooms": [
                    {
                        "label": "KITCHEN / Κουζίνα",
                        "room_type": "kitchen",
                        "polygon_mm": [[0, 0], [5200, 0], [5200, 5200], [0, 5200]],
                    },
                    {
                        "label": "FAMILY ROOM / Καθιστικό",
                        "room_type": "living_room",
                        "polygon_mm": [[0, 5200], [5200, 5200], [5200, 11000], [0, 11000]],
                    },
                    {
                        "label": "OFFICE / Γραφείο",
                        "room_type": "bedroom",
                        "polygon_mm": [[5200, 0], [8400, 0], [8400, 5200], [5200, 5200]],
                    },
                    {
                        "label": "LIVING ROOM / Σαλόνι",
                        "room_type": "living_room",
                        "polygon_mm": [[8400, 0], [15000, 0], [15000, 6800], [8400, 6800]],
                    },
                    {
                        "label": "GUEST WC",
                        "room_type": "wc",
                        "polygon_mm": [[5200, 5200], [7400, 5200], [7400, 8200], [5200, 8200]],
                    },
                    {
                        "label": "POOL VERANDA / Βεράντα",
                        "room_type": "veranda",
                        "polygon_mm": [[5200, 8200], [15000, 8200], [15000, 12200], [5200, 12200]],
                    },
                ],
            },
            {
                "floor": "1F",
                "submain_m": 18.0,
                "ceiling_height_mm": 3400.0,
                "db_location_mm": [6000.0, 6000.0],
                "rooms": [
                    {
                        "label": "MASTER BEDROOM / Κύριο Υπνοδωμάτιο",
                        "room_type": "master_bedroom",
                        "polygon_mm": [[0, 0], [4500, 0], [4500, 4400], [0, 4400]],
                    },
                    {
                        "label": "MASTER BATH / Κύριο Μπάνιο",
                        "room_type": "bathroom",
                        "polygon_mm": [[0, 4400], [3600, 4400], [3600, 7800], [0, 7800]],
                    },
                    {
                        "label": "BEDROOM 2 / Υπνοδωμάτιο 2",
                        "room_type": "bedroom",
                        "polygon_mm": [[4500, 0], [8500, 0], [8500, 4400], [4500, 4400]],
                    },
                    {
                        "label": "BEDROOM 3 / Υπνοδωμάτιο 3",
                        "room_type": "bedroom",
                        "polygon_mm": [[8500, 0], [12500, 0], [12500, 4400], [8500, 4400]],
                    },
                    {
                        "label": "GALLERY / Διάδρομος",
                        "room_type": "corridor",
                        "polygon_mm": [[3600, 4400], [12500, 4400], [12500, 7200], [3600, 7200]],
                    },
                ],
            },
        ],
    }

    r_exp = client.post("/v1/trace/export-dxf", json=trace_payload)
    assert r_exp.status_code == 200
    exported = r_exp.json()["floors"]
    assert [fl["floor"] for fl in exported] == ["B1", "GF", "1F"]
    assert all("SECTION" in fl["dxf_text"] for fl in exported)

    # Feed exported DXFs directly into /v1/solve/dxf/multifloor WITHOUT explicit building_type
    files = [
        ("files", (fl["filename"], fl["dxf_text"].encode("utf-8"), "application/dxf"))
        for fl in exported
    ]
    overrides = {
        "pv_capacity_kva": 10.0,
        "min_main_breaker_a": 160,
        "residential_brief": {
            "final_circuit_protection": "rccb_mcb",
            "hvac_mode": "vrv",
            "vrv_outdoor_kw": 12.0,
            "ev_charger_kw": 11.0,
            "battery_storage_kwh": 15.0,
            "include_eps_backup": True,
            "include_pool": True,
            "include_knx": True,
            "building_height_m": 11.5,
        },
    }
    r_solve = client.post(
        "/v1/solve/dxf/multifloor",
        files=files,
        data={
            "floors_json": json.dumps(["B1", "GF", "1F"]),
            "submain_lengths_json": json.dumps({"B1": 6.0, "GF": 10.0, "1F": 18.0}),
            "overrides_json": json.dumps(overrides),
        },
    )
    assert r_solve.status_code == 200, r_solve.text
    design = r_solve.json()["result"]["design"]

    # 1. Must stay residential independent_house despite Home Office, Plant Room & Lift
    assert design["building"]["building_type"] == "independent_house"
    # 2. Zero ambiguous room label warning on ΚΕΛΑΡΙ / Wine Cellar
    amb_flags = [f for f in design["review_flags"] if f["code"] == "AMBIGUOUS_ROOM_LABEL"]
    assert not amb_flags, amb_flags
    # 3. All 6 boards present: MDB (Form 2b MCCB Panelboard >100A), DB-B1/GF/1F, DB-POOL, DB-EPS
    boards = {b["board_id"]: b for b in design["din_rail_boards"]}
    assert {"MDB", "DB-B1", "DB-GF", "DB-1F", "DB-POOL", "DB-EPS"} <= set(boards)
    assert "61439-2" in boards["MDB"]["standard_ref"]
    assert any(sl["code"] == "M1" for r in boards["MDB"]["rows"] for sl in r["slots"])
    # 4. KNX placed ONLY once (on DB-GF, not duplicated on DB-B1)
    knx_boards = [
        bid
        for bid, b in boards.items()
        if any(sl["kind"] == "knx" for r in b["rows"] for sl in r["slots"])
    ]
    assert knx_boards == ["DB-GF"], f"Expected KNX only on DB-GF, got {knx_boards}"
    # 5. DB-EPS Icu scales >= Ipf when site Ipf=10kA
    assert boards["DB-EPS"]["incoming_ipf_ka"] <= boards["DB-EPS"]["min_device_icu_ka"]
    # 6. Residential special circuits + domestic passenger lift both present
    cats = {c["spec"]["category"] for c in design["circuits"]}
    expected_cats = {
        "lift",
        "pool",
        "ev_charger",
        "hvac_3p",
        "cooker",
        "shutters",
        "smoke_detection",
    }
    assert expected_cats <= cats


def test_workbench_en_and_el_render_blueprint_tracer_modal() -> None:
    """Verify EN and EL React SPA bundles include the OCR Blueprint Review & Room Digitizer."""
    from tests.spa_helpers import fetch_spa_bundle

    client = TestClient(create_app())
    en_spa = fetch_spa_bundle(client, "/")
    el_spa = fetch_spa_bundle(client, "/el")
    assert en_spa.config["uiLang"] == "en"
    assert el_spa.config["uiLang"] == "el"
    for token in (
        "pdfTracerModal",
        "tracerCanvas",
        "Blueprint OCR Review, Scale & Room Digitizer",
        "Εργαλείο Κλίμακας, Αυτόματου OCR & Ιχνηλάτησης Κάτοψης",
        "Δημιουργία CAD .DXF & Επίλυση Τώρα",
        "/v1/pdf/auto-detect",
    ):
        assert token in en_spa.js


def test_pdf_auto_detect_endpoint_and_ocr_title_classifier(tmp_path: Path) -> None:
    """Verify OCR title classification and POST /v1/pdf/auto-detect on scanned PDFs."""
    from PIL import Image, ImageDraw

    from cyelec.ingest.ocr_blueprint import classify_ocr_title_text

    hint, role, floor, scale = classify_ocr_title_text("GROUND FLOOR PLAN SCALE 1:100", 2)
    assert role == "floor_plan" and floor == "GF" and scale == 100 and "Ground Floor" in hint

    _, role_el, _, _ = classify_ocr_title_text("NORTH ELEVATION", 4)
    assert role_el == "elevation_section"

    _, role_b1, floor_b1, _ = classify_ocr_title_text("ΚΑΤΟΨΗ ΥΠΟΓΕΙΟΥ BASEMENT PLAN", 11)
    assert role_b1 == "floor_plan" and floor_b1 == "B1"

    # Build a synthetic scanned floor plan image PDF with clean wall rectangle + printed room text
    img = Image.new("RGB", (1200, 820), "white")
    draw = ImageDraw.Draw(img)
    draw.rectangle([120, 120, 760, 560], outline="black", width=8)
    draw.line([440, 120, 440, 560], fill="black", width=8)
    pdf_p = tmp_path / "scanned_ocr_plan.pdf"
    img.save(str(pdf_p), format="PDF", resolution=100.0)

    client = TestClient(create_app())
    resp = client.post(
        "/v1/pdf/auto-detect",
        files={"file": (pdf_p.name, pdf_p.read_bytes(), "application/pdf")},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "ocr_available" in body
    assert isinstance(body["detected_floors"], list)
