"""Comprehensive CI real-world CAD/BIM/PDF, Greek encoding, overrides & zero-500 fuzz matrix."""

from __future__ import annotations

import io
import itertools
import json
import math
import zipfile
from pathlib import Path
from typing import Any

import ezdxf
from fastapi.testclient import TestClient
from PIL import Image

from cyelec.api.app import create_app
from cyelec.ingest.dxf_sanitize import sanitize_dxf_text_file
from cyelec.models.building import BenchmarkTemplate
from cyelec.synth.benchmarks import generate_benchmark_dxf


def _make_cp1253_dxf_bytes(
    tmp_path: Path,
    *,
    version: str,
    fmt: str = "asc",
    include_door_block: bool = True,
    pre_sanitize_to_utf8: bool = False,
) -> bytes:
    """Build a synthetic Cyprus floorplan DXF in any version/format with raw CP1253 Greek bytes."""
    doc = ezdxf.new(version)
    if version != "R12":
        doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()

    if include_door_block and version != "R12":
        blk = doc.blocks.new("DOOR_SWING_900")
        blk.add_arc((0, 0), radius=900, start_angle=0, end_angle=90)
        msp.add_blockref("DOOR_SWING_900", (2000, 0), dxfattribs={"layer": "A-DOOR"})

    if version == "R12":
        for pts in (
            [(0, 0), (5000, 0), (5000, 4000), (0, 4000), (0, 0)],
            [(5000, 0), (9000, 0), (9000, 4000), (5000, 4000), (5000, 0)],
            [(0, 4000), (3000, 4000), (3000, 6500), (0, 6500), (0, 4000)],
        ):
            for a, b in itertools.pairwise(pts):
                msp.add_line(a, b, dxfattribs={"layer": "A-WALL"})
    else:
        msp.add_lwpolyline(
            [(0, 0), (5000, 0), (5000, 4000), (0, 4000)],
            close=True,
            dxfattribs={"layer": "A-ROOM"},
        )
        msp.add_lwpolyline(
            [(5000, 0), (9000, 0), (9000, 4000), (5000, 4000)],
            close=True,
            dxfattribs={"layer": "A-ROOM"},
        )
        msp.add_lwpolyline(
            [(0, 4000), (3000, 4000), (3000, 6500), (0, 6500)],
            close=True,
            dxfattribs={"layer": "A-ROOM"},
        )
        msp.add_line((0, 0), (9000, 0), dxfattribs={"layer": "LAYER_WALLS_TOKEN"})

    msp.add_text("ROOM_LIVING_TOKEN", dxfattribs={"layer": "A-TEXT", "insert": (2500, 2000)})
    msp.add_text("ROOM_KITCHEN_TOKEN", dxfattribs={"layer": "A-TEXT", "insert": (7000, 2000)})
    msp.add_text("ROOM_BATH_TOKEN", dxfattribs={"layer": "A-TEXT", "insert": (1500, 5200)})

    out_path = tmp_path / f"plan_{version}_{fmt}.dxf"
    doc.saveas(out_path, fmt=fmt)
    raw = out_path.read_bytes()
    # Replace ASCII tokens with raw CP1253 Greek bytes (binary DXF uses NUL-terminated strings).
    raw = raw.replace(b"LAYER_WALLS_TOKEN", "ΤΟΙΧΟΙ".encode("cp1253"))
    raw = raw.replace(b"ROOM_LIVING_TOKEN", "ΣΑΛΟΝΙ".encode("cp1253"))
    raw = raw.replace(b"ROOM_KITCHEN_TOKEN", "ΚΟΥΖΙΝΑ".encode("cp1253"))
    raw = raw.replace(b"ROOM_BATH_TOKEN", "ΜΠΑΝΙΟ".encode("cp1253"))
    out_path.write_bytes(raw)

    if pre_sanitize_to_utf8:
        sanitize_dxf_text_file(out_path)
    return out_path.read_bytes()


def _make_two_page_vector_pdf_with_empty_cover() -> bytes:
    """Create a 2-page PDF: Page 1 is a text-only cover sheet, Page 2 is a closed vector plan."""
    page1_stream = (
        b"BT /F1 18 Tf 72 720 Td (CYPRUS ARCHITECTURAL COVER SHEET) Tj "
        b"0 -24 Td (DRAWING REGISTER - NO WALLS) Tj ET\n"
    )
    # Page 2 at 1:100 scale: 1 m = 28.3465 pt. Four rooms with double-line 200mm walls (>=28 segs).
    s = 28.3465
    t = 0.2 * s  # 200mm wall thickness in PDF points
    x0, y0 = 100.0, 180.0
    x1, x2 = x0 + 5.0 * s, x0 + 9.0 * s
    y1, y2 = y0 + 4.0 * s, y0 + 7.5 * s
    rects = [
        # Outer building perimeter (outer + inner cavity lines)
        (x0 - t, y0 - t, x2 + t, y2 + t),
        (x0, y0, x2, y2),
        # 4 enclosed room polygons (16+ inner wall segments + ticks -> >24 vector segments)
        (x0 + 0.5, y0 + 0.5, x1 - t / 2, y1 - t / 2),
        (x1 + t / 2, y0 + 0.5, x2 - 0.5, y1 - t / 2),
        (x0 + 0.5, y1 + t / 2, x1 - t / 2, y2 - 0.5),
        (x1 + t / 2, y1 + t / 2, x2 - 0.5, y2 - 0.5),
    ]
    draw_ops = ["1.2 w"]
    for rx0, ry0, rx1, ry1 in rects:
        draw_ops.append(
            f"{rx0:.1f} {ry0:.1f} m {rx1:.1f} {ry0:.1f} l S "
            f"{rx1:.1f} {ry0:.1f} m {rx1:.1f} {ry1:.1f} l S "
            f"{rx1:.1f} {ry1:.1f} m {rx0:.1f} {ry1:.1f} l S "
            f"{rx0:.1f} {ry1:.1f} m {rx0:.1f} {ry0:.1f} l S"
        )
    draw_ops.extend(
        [
            f"BT /F1 10 Tf {(x0 + x1) / 2 - 22:.1f} {(y0 + y1) / 2:.1f} Td (LIVING ROOM) Tj ET",
            f"BT /F1 10 Tf {(x1 + x2) / 2 - 18:.1f} {(y0 + y1) / 2:.1f} Td (KITCHEN) Tj ET",
            f"BT /F1 10 Tf {(x0 + x1) / 2 - 20:.1f} {(y1 + y2) / 2:.1f} Td (BEDROOM 1) Tj ET",
            f"BT /F1 10 Tf {(x1 + x2) / 2 - 20:.1f} {(y1 + y2) / 2:.1f} Td (BATHROOM) Tj ET",
            "BT /F1 10 Tf 100 120 Td (SCALE 1:100) Tj ET\n",
        ]
    )
    page2_stream = " ".join(draw_ops).encode("ascii")

    objs: list[bytes] = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 595] "
            b"/Resources << /Font << /F1 5 0 R >> >> /Contents 6 0 R >>\nendobj\n"
        ),
        (
            b"4 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 595] "
            b"/Resources << /Font << /F1 5 0 R >> >> /Contents 7 0 R >>\nendobj\n"
        ),
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        (
            f"6 0 obj\n<< /Length {len(page1_stream)} >>\nstream\n".encode("ascii")
            + page1_stream
            + b"endstream\nendobj\n"
        ),
        (
            f"7 0 obj\n<< /Length {len(page2_stream)} >>\nstream\n".encode("ascii")
            + page2_stream
            + b"endstream\nendobj\n"
        ),
    ]
    buf = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for obj in objs:
        offsets.append(len(buf))
        buf.extend(obj)
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(buf)


def test_dxf_versions_binary_and_r2000_utf8_matrix(tmp_path: Path, monkeypatch: Any) -> None:
    """All AutoCAD DXF generations (R12..R2018 ASCII, R2000 UTF-8 rewrite, Binary CP1253) pass."""
    monkeypatch.setenv("CYELEC_ENFORCE_QUOTAS", "0")
    client = TestClient(create_app(db_path=tmp_path / "dxf_matrix.db"))

    variants = [
        ("R12", "asc", False),
        ("R2000", "asc", False),
        ("R2000", "asc", True),  # Simulates dwg2dxf --as r2000 + sanitize_dxf_text_file
        ("R2004", "asc", False),
        ("R2007", "asc", False),
        ("R2010", "asc", False),
        ("R2018", "asc", False),
        ("R2018", "bin", False),  # Binary DXF with raw CP1253 Greek bytes!
    ]
    for ver, fmt, pre_san in variants:
        raw = _make_cp1253_dxf_bytes(tmp_path, version=ver, fmt=fmt, pre_sanitize_to_utf8=pre_san)
        fname = f"cyprus_{ver}_{fmt}_{int(pre_san)}.dxf"

        r_layers = client.post(
            "/v1/dxf/layers",
            files={"file": (fname, raw, "application/octet-stream")},
        )
        assert r_layers.status_code == 200, f"{fname} /v1/dxf/layers: {r_layers.text}"

        r_prev = client.post(
            "/v1/solve/dxf/preview",
            files={"file": (fname, raw, "application/octet-stream")},
        )
        assert r_prev.status_code == 200, f"{fname} /v1/solve/dxf/preview: {r_prev.text}"
        body = r_prev.json()
        rooms = body["result"]["design"]["building"]["rooms"]
        room_types = {r["normalized_type"] for r in rooms}
        room_labels = " ".join(r["raw_label"] for r in rooms)
        assert {"living_room", "kitchen", "bathroom"}.issubset(room_types), (
            f"{fname} misclassified rooms: {rooms}"
        )
        assert "ΣΑΛΟΝΙ" in room_labels, f"{fname} lost Greek ΣΑΛΟΝΙ: {room_labels}"
        assert "ΚΟΥΖΙΝΑ" in room_labels, f"{fname} lost Greek ΚΟΥΖΙΝΑ: {room_labels}"
        assert "<svg" in body["floorplan_svg"]

        # Verify R2000 UTF-8 rewrite preserved INSERT door block (did not drop to streaming)
        if ver == "R2000" and pre_san:
            doors = body["result"]["design"]["building"]["doors"]
            assert len(doors) >= 1, "R2000 UTF-8 rewrite dropped INSERT door blocks"


def test_greek_and_unicode_filenames_across_staged_and_direct_routes(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """Greek & non-ASCII filenames succeed across staged uploads, solve, layers & revisions."""
    monkeypatch.setenv("CYELEC_ENFORCE_QUOTAS", "0")
    monkeypatch.setenv("CYELEC_UPLOAD_STAGE_DIR", str(tmp_path / "staged"))
    client = TestClient(create_app(db_path=tmp_path / "greek_names.db"))

    dxf_path = tmp_path / "base.dxf"
    generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED, out_dxf=dxf_path)
    dxf_bytes = dxf_path.read_bytes()

    # 1. Staged upload init + chunk + solve + revision save with pure Greek filename
    for fname in ("Κάτοψη_Ισογείου.dxf", "Σχέδιο Σπιτιού (1).dxf", "κάτοψη.DXF", "   .dxf"):
        r_init = client.post(
            "/v1/uploads/init",
            json={
                "filename": fname,
                "size_bytes": len(dxf_bytes),
                "content_type": "application/octet-stream",
            },
        )
        assert r_init.status_code == 200, f"init failed for {fname!r}: {r_init.text}"
        init_data = r_init.json()
        uid = init_data["upload_id"]
        assert init_data["filename"].lower().endswith(".dxf")

        r_chunk = client.put(
            f"{init_data['upload_url']}?chunk_index=0",
            content=dxf_bytes,
            headers={"Content-Type": "application/octet-stream"},
        )
        assert r_chunk.status_code == 200, r_chunk.text
        assert r_chunk.json()["complete"] is True

        r_prev = client.post("/v1/solve/dxf/preview", data={"upload_id": uid})
        assert r_prev.status_code == 200, f"staged preview failed for {fname!r}: {r_prev.text}"

        # Save staged upload directly as a Cloud Workspace revision
        r_proj = client.post("/v1/projects", json={"name": f"Έργο {fname[:16]}"})
        assert r_proj.status_code == 201, r_proj.text
        pid = r_proj.json()["project_id"]
        r_rev = client.post(
            f"/v1/projects/{pid}/revisions/dxf",
            data={"upload_id": uid, "notes": "Staged Greek upload"},
        )
        assert r_rev.status_code == 201, f"staged revision failed for {fname!r}: {r_rev.text}"

        r_del = client.delete(f"/v1/uploads/{uid}")
        assert r_del.status_code == 200 and r_del.json()["deleted"] is True

    # 2. Greek filenames for .pdf, .dwg, .ifc staged upload init
    for fname, expected_ext in (
        ("Κάτοψη.pdf", ".pdf"),
        ("Σχέδιο_Σπιτιού.dwg", ".dwg"),
        ("Μοντέλο.ifc", ".ifc"),
    ):
        r_init = client.post(
            "/v1/uploads/init",
            json={
                "filename": fname,
                "size_bytes": 1024,
                "content_type": "application/octet-stream",
            },
        )
        assert r_init.status_code == 200, f"{fname}: {r_init.text}"
        assert r_init.json()["filename"].endswith(expected_ext)


def test_frontend_overrides_matrix_and_interactive_cad_edits(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """Exercise exact frontend buildOverridesPayload combinations + interactive CAD edits."""
    monkeypatch.setenv("CYELEC_ENFORCE_QUOTAS", "0")
    client = TestClient(create_app(db_path=tmp_path / "ov_matrix.db"))

    combos = [
        {
            "tmpl": BenchmarkTemplate.APARTMENT_3BED,
            "lang": "en",
            "paper": "auto",
            "scale": "auto",
            "profile": "cyprus_eac_18th_a2",
            "earthing": "TT",
            "hvac": "split_ac",
            "heat": "electric_heaters",
            "prot": "rcbo",
            "ev": None,
            "bess": 0.0,
            "eps": False,
            "pool": False,
            "knx": False,
        },
        {
            "tmpl": BenchmarkTemplate.VILLA_2STOREY,
            "lang": "el",
            "paper": "A3",
            "scale": "1:50",
            "profile": "cyprus_eac_17th_a3",
            "earthing": "TN-S",
            "hvac": "heat_pump_ufh",
            "heat": "central_boiler",
            "prot": "rccb_mcb",
            "ev": 7.4,
            "bess": 10.0,
            "eps": True,
            "pool": True,
            "knx": True,
        },
        {
            "tmpl": BenchmarkTemplate.COMMERCIAL_OFFICE,
            "lang": "bilingual",
            "paper": "A2",
            "scale": "1:100",
            "profile": "cyprus_eac_18th_a2",
            "earthing": "TN-C-S",
            "hvac": "vrv",
            "heat": "none",
            "prot": "rccb_mcb",
            "ev": 22.0,
            "bess": 0.0,
            "eps": False,
            "pool": False,
            "knx": True,
        },
    ]

    last_env: dict[str, Any] | None = None
    for idx, c in enumerate(combos):
        dxf_p = tmp_path / f"{c['tmpl'].value}_{idx}.dxf"
        generate_benchmark_dxf(c["tmpl"], out_dxf=dxf_p)
        ov = {
            "eac_profile": c["profile"],
            "earthing_system": c["earthing"],
            "include_tt_main_rcd_s": True,
            "report_language": c["lang"],
            "paper_size": c["paper"],
            "drawing_scale": c["scale"],
            "apply_corridor_grouping": idx == 1,
            "tender_boq_blank_rates": idx == 2,
            "boq_rate_overrides": {"vat_rate": 0.19},
            "branding": {
                "firm_name": "Γραφείο Ηλεκτρολογικών Μελετών",
                "engineer_name": "Π. Γεωργίου",
                "etek_reg_no": "E1234",
            },
            "eac_metadata": {
                "district": "Λευκωσία",
                "municipality": "Στρόβολος",
                "building_permit_no": "ΑΔ-2026/01",
                "owner_name": "Ν. Παπαδόπουλος",
                "eac_premises_no": "98765",
                "supply_connection_type": "underground",
                "measured_main_bonding_ohm": None,
                "measured_rcd_5x_ms": None,
            },
            "residential_brief": {
                "final_circuit_protection": c["prot"],
                "hvac_mode": c["hvac"],
                "heating_provision": c["heat"],
                "vrv_outdoor_kw": 5.5,
                "ev_charger_kw": c["ev"],
                "battery_storage_kwh": c["bess"],
                "include_eps_backup": c["eps"],
                "include_pool": c["pool"],
                "include_knx": c["knx"],
                "include_electric_shutters": True,
                "include_elv": True,
                "include_tv_sat_antenna": True,
                "include_bathroom_towel_rails": True,
                "include_smoke_detectors": True,
                "include_kitchen_fcus": True,
                "include_water_pumps": True,
                "include_gate_motor": True,
                "include_site_works": True,
                "include_decorative_wall_sconces": True,
                "building_height_m": 7.5,
                "plot_width_m": 18.0,
                "plot_length_m": 24.0,
            },
            "pv_capacity_kva": 6.0 if c["bess"] else 0.0,
        }
        r = client.post(
            "/v1/solve/dxf/preview",
            files={"file": (dxf_p.name, dxf_p.read_bytes(), "application/octet-stream")},
            data={"overrides_json": json.dumps(ov)},
        )
        assert r.status_code == 200, f"combo {idx} failed: {r.text[:300]}"
        env = r.json()
        # Verify finite numerical telemetry and non-empty SVGs
        for circ in env["result"]["design"]["circuits"]:
            assert math.isfinite(circ["voltage_drop_pct"])
            assert math.isfinite(circ["zs_ohm"])
        assert "<svg" in env["floorplan_svg"] and "<svg" in env["boards_svg"]
        last_env = env

    assert last_env is not None
    bldg = last_env["result"]["design"]["building"]
    devs = last_env["result"]["spatial"]["devices"]
    circs = last_env["result"]["design"]["circuits"]
    r1_id = bldg["rooms"][0]["id"]
    c0 = circs[0]["spec"]["circuit_id"]

    cad_ov = {
        "report_language": "el",
        "paper_size": "A3",
        "room_type_overrides": {r1_id: "kitchen"},
        "room_ceiling_overrides_mm": {r1_id: 3100.0},
        "custom_devices": [
            {
                "device_id": "CUST-TV-1",
                "room_id": r1_id,
                "floor": bldg["rooms"][0]["floor"],
                "device_type": "tv_outlet",
                "x_mm": 1200.0,
                "y_mm": 1500.0,
                "mounting_height_mm": 1200.0,
                "label": "TV-1",
            },
            {
                "device_id": "CUST-HTR-1",
                "room_id": r1_id,
                "floor": bldg["rooms"][0]["floor"],
                "device_type": "heater_dp_switch",
                "x_mm": 1800.0,
                "y_mm": 1500.0,
                "mounting_height_mm": 1200.0,
                "label": "ΘΕΡΜ-1",
            },
            {
                "device_id": "CUST-ETH-1",
                "room_id": r1_id,
                "floor": bldg["rooms"][0]["floor"],
                "device_type": "data_rj45",
                "x_mm": 2200.0,
                "y_mm": 1500.0,
                "mounting_height_mm": 300.0,
                "label": "RJ45-1",
            },
        ],
        "moved_devices_mm": {
            devs[0]["device_id"]: {
                "x_mm": devs[0]["location_mm"]["x_mm"] + 100.0,
                "y_mm": devs[0]["location_mm"]["y_mm"],
            }
        },
        "deleted_device_ids": [devs[1]["device_id"]],
        "device_circuit_overrides": {devs[0]["device_id"]: c0},
        "circuit_overrides": {
            c0: {"circuit_id": c0, "length_m": 25.0, "cable_mm2": 4.0, "breaker_in_a": 20}
        },
        "db_location_override_mm": {"x_mm": 1000.0, "y_mm": 1000.0},
    }
    r_bp = client.post("/v1/solve/building/preview", json={"building": bldg, "overrides": cad_ov})
    assert r_bp.status_code == 200, r_bp.text[:300]
    r_bb = client.post("/v1/solve/building/bundle", json={"building": bldg, "overrides": cad_ov})
    assert r_bb.status_code == 200, r_bb.text[:300]
    with zipfile.ZipFile(io.BytesIO(r_bb.content)) as zf:
        assert "electrical_layout.dxf" in zf.namelist()
        assert "load_schedule.xlsx" in zf.namelist()


def test_malformed_uploads_never_return_http_500(tmp_path: Path, monkeypatch: Any) -> None:
    """Adversarial/corrupt CAD, BIM, PDF & image payloads always map to clean 4xx (never 500)."""
    monkeypatch.setenv("CYELEC_ENFORCE_QUOTAS", "0")
    client = TestClient(create_app(db_path=tmp_path / "fuzz.db"))

    payloads = [
        ("empty.dxf", b""),
        ("garbage.dxf", b"\xff\xfe\x00\x01NOT_A_DXF" * 64),
        ("truncated.dxf", b"0\nSECTION\n2\nENTITIES\n0\nLINE\n8\nA-WALL\n10\n0\n"),
        ("corrupt_bin.dxf", b"AutoCAD Binary DXF\r\n\x1a\x00" + b"\xff\xfe\x00" * 32),
        ("garbage.dwg", b"AC1032" + b"\x00\xff" * 128),
        ("garbage.ifc", b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nBROKEN\nENDSEC;\n"),
        ("broken.pdf", b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"),
        ("not_a_pdf.pdf", b"plain text pretending to be pdf"),
    ]
    for name, blob in payloads:
        for ep in ("/v1/solve/dxf/preview", "/v1/solve/dxf", "/v1/solve/dxf/bundle"):
            resp = client.post(ep, files={"file": (name, blob, "application/octet-stream")})
            assert resp.status_code < 500, f"500 on {ep} {name}: {resp.text[:250]}"

    for name, blob in payloads:
        if name.endswith((".dxf", ".dwg")):
            resp = client.post(
                "/v1/dxf/layers", files={"file": (name, blob, "application/octet-stream")}
            )
            assert resp.status_code < 500, f"500 on /v1/dxf/layers {name}: {resp.text[:250]}"
        elif name.endswith(".pdf"):
            for ep in ("/v1/pdf/preflight", "/v1/pdf/auto-detect"):
                resp = client.post(ep, files={"file": (name, blob, "application/pdf")})
                assert resp.status_code < 500, f"500 on {ep} {name}: {resp.text[:250]}"


def test_multipage_vector_pdf_skips_cover_sheet_and_image_combine_solves(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """Multi-page vector PDF skips empty cover sheet; PNG combine -> trace -> multifloor solves."""
    monkeypatch.setenv("CYELEC_ENFORCE_QUOTAS", "0")
    client = TestClient(create_app(db_path=tmp_path / "pdf_e2e.db"))

    # 1. Multi-page vector PDF where Page 1 is a cover sheet and Page 2 is the floor plan
    pdf_bytes = _make_two_page_vector_pdf_with_empty_cover()
    r_pre = client.post(
        "/v1/pdf/preflight",
        files={"file": ("Κάτοψη_Μελέτης.pdf", pdf_bytes, "application/pdf")},
    )
    assert r_pre.status_code == 200, r_pre.text

    r_ext = client.post(
        "/v1/pdf/extract-floors-dxf",
        files={"file": ("Κάτοψη_Μελέτης.pdf", pdf_bytes, "application/pdf")},
        data={
            "pages_json": json.dumps(
                [
                    {"page_no": 1, "floor": "COVER", "submain_m": 10.0},
                    {"page_no": 2, "floor": "GF", "submain_m": 10.0},
                ]
            )
        },
    )
    assert r_ext.status_code == 200, r_ext.text
    floors = r_ext.json()["floors"]
    assert len(floors) == 1
    assert floors[0]["floor"] == "GF"
    assert floors[0]["room_count"] >= 2

    r_solve = client.post(
        "/v1/solve/dxf/preview",
        files={
            "file": (
                floors[0]["filename"],
                floors[0]["dxf_text"].encode("utf-8"),
                "application/dxf",
            )
        },
    )
    assert r_solve.status_code == 200, r_solve.text

    # 2. PNG image -> /v1/pdf/combine -> /v1/pdf/preflight -> /v1/trace/export-dxf -> multifloor
    img_buf = io.BytesIO()
    Image.new("RGB", (800, 600), color=(255, 255, 255)).save(img_buf, format="PNG")
    r_comb = client.post(
        "/v1/pdf/combine",
        files=[("files", ("κάτοψη_ισογείου.png", img_buf.getvalue(), "image/png"))],
    )
    assert r_comb.status_code == 200, r_comb.text
    assert r_comb.content.startswith(b"%PDF-")

    r_pre2 = client.post(
        "/v1/pdf/preflight",
        files={"file": ("κάτοψη_ισογείου.pdf", r_comb.content, "application/pdf")},
    )
    assert r_pre2.status_code == 200, r_pre2.text

    trace_payload = {
        "project_name": "Κατοικία Λευκωσίας",
        "building_type": "independent_house",
        "floors": [
            {
                "floor": "GF",
                "submain_m": 10.0,
                "rooms": [
                    {
                        "label": "ΣΑΛΟΝΙ",
                        "room_type": "living_room",
                        "polygon_mm": [[0, 0], [5000, 0], [5000, 4000], [0, 4000]],
                    },
                    {
                        "label": "ΚΟΥΖΙΝΑ",
                        "room_type": "kitchen",
                        "polygon_mm": [[5000, 0], [8500, 0], [8500, 4000], [5000, 4000]],
                    },
                ],
            },
            {
                "floor": "1F",
                "submain_m": 16.0,
                "rooms": [
                    {
                        "label": "ΥΠΝΟΔΩΜΑΤΙΟ 1",
                        "room_type": "master_bedroom",
                        "polygon_mm": [[0, 0], [4500, 0], [4500, 4000], [0, 4000]],
                    },
                    {
                        "label": "ΜΠΑΝΙΟ",
                        "room_type": "bathroom",
                        "polygon_mm": [[4500, 0], [7000, 0], [7000, 4000], [4500, 4000]],
                    },
                ],
            },
        ],
    }
    r_tr = client.post("/v1/trace/export-dxf", json=trace_payload)
    assert r_tr.status_code == 200, r_tr.text
    traced = r_tr.json()["floors"]
    r_mf = client.post(
        "/v1/solve/dxf/multifloor",
        files=[
            ("files", (fl["filename"], fl["dxf_text"].encode("utf-8"), "application/dxf"))
            for fl in traced
        ],
        data={"floors_json": json.dumps([fl["floor"] for fl in traced])},
    )
    assert r_mf.status_code == 200, r_mf.text
    assert set(r_mf.json()["floors"]) == {"GF", "1F"}
