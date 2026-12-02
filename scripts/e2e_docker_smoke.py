#!/usr/bin/env python3
"""Container Integration E2E Smoke Test for Production Dockerfile.

Validates inside a running container (or live staging URL) that all optional native
production dependencies and real-world CAD/BIM/PDF upload flows work end-to-end:
  1. Health, OWASP headers & SPA EN/EL asset checks (`dwg2dxf`, `ifcopenshell`, WeasyPrint, OCR)
  2. LibreDWG (`dwg2dxf`) binary AutoCAD `.dwg` ingestion -> preview + full ZIP pack
  3. WeasyPrint native PDF export -> >= 12 real `%PDF-` documents & 0 DXF audit errors
  4. IfcOpenShell (`ifcopenshell`) IFC4 BIM `.ifc` ingestion -> preview
  5. CP1253 Greek R2000 (UTF-8 rewrite + INSERT block), R2018 ASCII & R2018 Binary DXFs
  6. Pure Greek-filename staged upload (`/v1/uploads/init` -> chunk/PUT -> solve -> delete)
  7. Multi-floor `.dwg` + CP1253 `.dxf` with Greek EL + A3 overrides
  8. Interactive CAD edits round-trip (`/v1/solve/building/preview` with TV/Ethernet/Heater)
  9. Zero-500 malformed/corrupt upload fuzz matrix across CAD/PDF/upload endpoints
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

import ezdxf
import httpx

REPO_ROOT = Path(__file__).resolve().parents[1]
CAD_DIR = REPO_ROOT / "tests" / "fixtures" / "cad"
MIT_DWG = CAD_DIR / "cyprus_minimal_house.dwg"
MIT_IFC = CAD_DIR / "cyprus_minimal_house.ifc"


def _make_cp1253_greek_dxf_bytes(
    *,
    version: str = "R2018",
    fmt: str = "asc",
) -> bytes:
    """Create a realistic 3-room Cyprus DXF with raw Windows-1253 Greek bytes (ASCII or Binary)."""
    with tempfile.TemporaryDirectory(prefix="cyelec_e2e_cp1253_") as tmp_dir:
        out_path = Path(tmp_dir) / f"cyprus_{version}_{fmt}.dxf"
        doc = ezdxf.new(version)
        doc.header["$INSUNITS"] = 4
        msp = doc.modelspace()

        blk = doc.blocks.new("DOOR_SWING_900")
        blk.add_arc((0, 0), radius=900, start_angle=0, end_angle=90)
        msp.add_blockref("DOOR_SWING_900", (2000, 0), dxfattribs={"layer": "A-DOOR"})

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

        doc.saveas(out_path, fmt=fmt)
        raw = out_path.read_bytes()
        raw = raw.replace(b"LAYER_WALLS_TOKEN", "ΤΟΙΧΟΙ".encode("cp1253"))
        raw = raw.replace(b"ROOM_LIVING_TOKEN", "ΣΑΛΟΝΙ".encode("cp1253"))
        raw = raw.replace(b"ROOM_KITCHEN_TOKEN", "ΚΟΥΖΙΝΑ".encode("cp1253"))
        raw = raw.replace(b"ROOM_BATH_TOKEN", "ΜΠΑΝΙΟ".encode("cp1253"))
        return raw


def wait_for_health(client: httpx.Client, url: str, timeout_s: float = 45.0) -> dict[str, Any]:
    """Poll /health until container is ready or timeout expires."""
    deadline = time.perf_counter() + timeout_s
    last_err = ""
    while time.perf_counter() < deadline:
        try:
            resp = client.get(f"{url}/health", timeout=10.0)
            if resp.status_code == 200:
                hdrs = {k.lower(): v.lower() for k, v in resp.headers.items()}
                for req_hdr in (
                    "x-frame-options",
                    "x-content-type-options",
                    "referrer-policy",
                    "content-security-policy",
                ):
                    if req_hdr not in hdrs:
                        raise AssertionError(f"Missing OWASP header '{req_hdr}' on /health")
                if hdrs.get("x-frame-options") != "deny":
                    raise AssertionError(f"Unexpected X-Frame-Options: {hdrs['x-frame-options']}")
                if hdrs.get("x-content-type-options") != "nosniff":
                    raise AssertionError(
                        f"Unexpected X-Content-Type-Options: {hdrs['x-content-type-options']}"
                    )
                return dict(resp.json())
            last_err = f"HTTP {resp.status_code}: {resp.text[:200]}"
        except Exception as exc:
            last_err = str(exc)
        time.sleep(0.5)
    raise RuntimeError(f"Service at {url}/health did not become ready in {timeout_s}s: {last_err}")


def verify_zip_pack(zip_bytes: bytes) -> dict[str, Any]:
    """Validate every PDF magic header and ezdxf audit error count in an EAC ZIP bundle."""
    zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    names = sorted(zf.namelist())
    pdfs: list[str] = []
    dxfs: list[str] = []
    dxf_audit_errors: dict[str, int] = {}

    with tempfile.TemporaryDirectory(prefix="cyelec_zip_audit_") as tmp_dir:
        tmp = Path(tmp_dir)
        for name in names:
            raw = zf.read(name)
            if name.lower().endswith(".pdf"):
                if not raw.startswith(b"%PDF-"):
                    raise AssertionError(f"Invalid PDF header in {name}: {raw[:16]!r}")
                if len(raw) < 1024:
                    raise AssertionError(f"Suspiciously tiny PDF {name}: {len(raw)} bytes")
                pdfs.append(name)
            elif name.lower().endswith(".dxf"):
                dxf_path = tmp / Path(name).name
                dxf_path.write_bytes(raw)
                doc = ezdxf.readfile(str(dxf_path))
                errs = len(doc.audit().errors)
                dxf_audit_errors[name] = errs
                dxfs.append(name)

    bad_dxfs = {k: v for k, v in dxf_audit_errors.items() if v > 0}
    if bad_dxfs:
        raise AssertionError(f"Non-zero DXF audit errors in ZIP bundle: {bad_dxfs}")
    if len(pdfs) < 12:
        raise AssertionError(f"Expected >= 12 WeasyPrint PDFs in ZIP, found {len(pdfs)}: {pdfs}")
    if len(dxfs) < 8:
        raise AssertionError(f"Expected >= 8 DXF drawings in ZIP, found {len(dxfs)}: {dxfs}")

    for required_name in (
        "eac_application_form.pdf",
        "calc_report.pdf",
        "eac_submission_pack.pdf",
        "E101_lighting_layout.pdf",
        "E102_power_layout.pdf",
        "E103_elv_layout.pdf",
        "E104_site_earthing_plan.pdf",
        "E201_single_line_diagram.pdf",
        "E202_riser_and_db_layout.pdf",
        "E203_selectivity_curves.pdf",
        "E204_board_designs.pdf",
        "E301_details_notes.pdf",
        "tender_boq_10section.xlsx",
        "manifest.json",
    ):
        if required_name not in names:
            raise AssertionError(f"Required deliverable missing from ZIP: {required_name}")

    return {
        "total_files": len(names),
        "zip_kb": round(len(zip_bytes) / 1024.0, 1),
        "pdf_count": len(pdfs),
        "dxf_count": len(dxfs),
        "dxf_audit_errors_total": sum(dxf_audit_errors.values()),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="CyElec Docker Container E2E Smoke Test")
    parser.add_argument("--url", default="http://127.0.0.1:8080", help="Base URL of CyElec API")
    parser.add_argument(
        "--bundle-ceiling-s",
        type=float,
        default=60.0,
        help="Hard latency ceiling (seconds) for single .dwg + 10-PDF ZIP pack",
    )
    parser.add_argument("--report", default="", help="Optional path to write JSON report")
    args = parser.parse_args()
    base_url = args.url.rstrip("/")

    if not MIT_DWG.is_file():
        raise FileNotFoundError(f"Missing MIT .dwg fixture: {MIT_DWG}")
    if not MIT_IFC.is_file():
        raise FileNotFoundError(f"Missing MIT .ifc fixture: {MIT_IFC}")

    report: dict[str, Any] = {"url": base_url}

    with httpx.Client(timeout=120.0) as client:
        # 1. Health & optional native engines check
        health = wait_for_health(client, base_url)
        assert health.get("status") == "ok", f"Unhealthy response: {health}"
        assert health.get("dwg_available") is True, f"LibreDWG dwg2dxf missing: {health}"
        assert health.get("ifc_available") is True, f"IfcOpenShell missing: {health}"
        assert health.get("pdf_export_available") is True, f"WeasyPrint missing: {health}"
        assert health.get("ocr_available") is True, f"Tesseract EN+EL OCR missing: {health}"
        report["health"] = {
            "pipeline_version": health.get("pipeline_version"),
            "store_backend": health.get("store_backend"),
            "dwg_available": health.get("dwg_available"),
            "ifc_available": health.get("ifc_available"),
            "pdf_export_available": health.get("pdf_export_available"),
            "ocr_available": health.get("ocr_available"),
        }

        # 1b. Verify built React + TypeScript + Vite SPA serves cleanly in EN & EL
        import re as _re

        for ui_path in ("/", "/el"):
            r_ui = client.get(f"{base_url}{ui_path}")
            assert r_ui.status_code == 200, f"SPA {ui_path} failed: {r_ui.status_code}"
            js_m = _re.search(r'src="(/app-assets/[^"]+\.js)"', r_ui.text)
            css_m = _re.search(r'href="(/app-assets/[^"]+\.css)"', r_ui.text)
            assert js_m and css_m, f"Missing Vite /app-assets/ in {ui_path}"
            assert client.get(f"{base_url}{js_m.group(1)}").status_code == 200
            assert client.get(f"{base_url}{css_m.group(1)}").status_code == 200

        # 2. Binary .dwg preview (LibreDWG subprocess)
        t0 = time.perf_counter()
        dwg_bytes = MIT_DWG.read_bytes()
        r_dwg_prev = client.post(
            f"{base_url}/v1/solve/dxf/preview",
            files={"file": ("cyprus_minimal_house.dwg", dwg_bytes, "application/acad")},
        )
        assert r_dwg_prev.status_code == 200, (
            f".dwg preview failed ({r_dwg_prev.status_code}): {r_dwg_prev.text[:400]}"
        )
        dwg_prev = r_dwg_prev.json()
        dwg_prev_s = time.perf_counter() - t0
        dwg_rooms = dwg_prev["result"]["design"]["building"]["rooms"]
        dwg_circuits = dwg_prev["result"]["design"]["circuits"]
        assert len(dwg_rooms) >= 8, f"Expected >= 8 rooms from MIT .dwg, got {len(dwg_rooms)}"
        assert len(dwg_circuits) >= 10, (
            f"Expected >= 10 circuits from MIT .dwg, got {len(dwg_circuits)}"
        )
        for svg_key in ("lighting_svg", "power_svg", "elv_svg", "sld_svg", "details_svg"):
            assert "<svg" in dwg_prev.get(svg_key, ""), f"Missing {svg_key} in preview response"
        report["dwg_preview"] = {
            "elapsed_s": round(dwg_prev_s, 3),
            "rooms": len(dwg_rooms),
            "circuits": len(dwg_circuits),
            "supply": dwg_prev["result"]["design"]["eac_compliance"]["recommended_supply_tier"],
        }

        # 3. Binary .dwg full ZIP pack with >= 12 WeasyPrint PDFs & 0 DXF audit errors
        t1 = time.perf_counter()
        r_dwg_zip = client.post(
            f"{base_url}/v1/solve/dxf/bundle",
            files={"file": ("cyprus_minimal_house.dwg", dwg_bytes, "application/acad")},
        )
        dwg_zip_s = time.perf_counter() - t1
        assert r_dwg_zip.status_code == 200, (
            f".dwg bundle failed ({r_dwg_zip.status_code}): {r_dwg_zip.text[:400]}"
        )
        zip_stats = verify_zip_pack(r_dwg_zip.content)
        zip_stats["elapsed_s"] = round(dwg_zip_s, 3)
        report["dwg_bundle"] = zip_stats
        assert dwg_zip_s < args.bundle_ceiling_s, (
            f"Single .dwg + 12-PDF ZIP exceeded {args.bundle_ceiling_s}s ceiling: {dwg_zip_s:.2f}s"
        )

        # 4. IFC4 BIM preview (IfcOpenShell)
        t2 = time.perf_counter()
        ifc_bytes = MIT_IFC.read_bytes()
        r_ifc = client.post(
            f"{base_url}/v1/solve/dxf/preview",
            files={"file": ("cyprus_minimal_house.ifc", ifc_bytes, "application/x-step")},
        )
        ifc_s = time.perf_counter() - t2
        assert r_ifc.status_code == 200, (
            f".ifc preview failed ({r_ifc.status_code}): {r_ifc.text[:400]}"
        )
        ifc_data = r_ifc.json()
        ifc_rooms = ifc_data["result"]["design"]["building"]["rooms"]
        ifc_area = sum(r["area_m2"] for r in ifc_rooms)
        assert len(ifc_rooms) == 6, f"Expected 6 IfcSpace rooms in MIT .ifc, got {len(ifc_rooms)}"
        assert abs(ifc_area - 95.0) < 0.2, f"Expected 95.0 m² in MIT .ifc, got {ifc_area}"
        report["ifc_preview"] = {
            "elapsed_s": round(ifc_s, 3),
            "rooms": len(ifc_rooms),
            "total_area_m2": round(ifc_area, 2),
            "circuits": len(ifc_data["result"]["design"]["circuits"]),
        }

        # 5. CP1253 Greek DXFs: R2000 ASCII, R2018 ASCII & R2018 Binary (/v1/dxf/layers + preview)
        cp1253_results: dict[str, Any] = {}
        cp1253_r2018_bytes = _make_cp1253_greek_dxf_bytes(version="R2018", fmt="asc")
        for label, ver, fmt in (
            ("r2000_asc", "R2000", "asc"),
            ("r2018_asc", "R2018", "asc"),
            ("r2018_bin", "R2018", "bin"),
        ):
            raw_dxf = (
                cp1253_r2018_bytes
                if label == "r2018_asc"
                else _make_cp1253_greek_dxf_bytes(version=ver, fmt=fmt)
            )
            r_lay = client.post(
                f"{base_url}/v1/dxf/layers",
                files={"file": (f"cyprus_{label}.dxf", raw_dxf, "application/octet-stream")},
            )
            assert r_lay.status_code == 200, (
                f"CP1253 {label} /v1/dxf/layers failed ({r_lay.status_code}): {r_lay.text[:300]}"
            )
            r_cp = client.post(
                f"{base_url}/v1/solve/dxf/preview",
                files={"file": (f"cyprus_{label}.dxf", raw_dxf, "application/octet-stream")},
            )
            assert r_cp.status_code == 200, (
                f"CP1253 {label} preview failed ({r_cp.status_code}): {r_cp.text[:300]}"
            )
            cp_rooms = r_cp.json()["result"]["design"]["building"]["rooms"]
            labels_joined = " ".join(r["raw_label"] for r in cp_rooms)
            assert "ΣΑΛΟΝΙ" in labels_joined and "ΚΟΥΖΙΝΑ" in labels_joined, (
                f"CP1253 {label} lost Greek labels: {labels_joined}"
            )
            cp1253_results[label] = {"rooms": len(cp_rooms)}
        report["cp1253_greek_dxf"] = cp1253_results

        # 6. Pure Greek-filename staged upload (/v1/uploads/init -> PUT -> solve -> DELETE)
        r_init = client.post(
            f"{base_url}/v1/uploads/init",
            json={
                "filename": "Κάτοψη_Ισογείου.dxf",
                "size_bytes": len(cp1253_r2018_bytes),
                "content_type": "application/octet-stream",
            },
        )
        assert r_init.status_code == 200, (
            f"Greek filename /v1/uploads/init failed ({r_init.status_code}): {r_init.text[:300]}"
        )
        init_data = r_init.json()
        upload_id = init_data["upload_id"]
        assert init_data["filename"].endswith(".dxf")
        try:
            if init_data["mode"] == "gcs_signed_put":
                r_put = client.put(
                    init_data["upload_url"],
                    content=cp1253_r2018_bytes,
                    headers=init_data.get("headers", {}),
                )
                assert r_put.status_code in (200, 201), (
                    f"GCS PUT failed ({r_put.status_code}): {r_put.text[:200]}"
                )
            else:
                chunk_url = init_data["upload_url"]
                full_chunk_url = (
                    chunk_url if chunk_url.startswith("http") else f"{base_url}{chunk_url}"
                )
                r_put = client.put(
                    f"{full_chunk_url}?chunk_index=0",
                    content=cp1253_r2018_bytes,
                    headers=init_data.get("headers", {"Content-Type": "application/octet-stream"}),
                )
                assert r_put.status_code == 200 and r_put.json().get("complete") is True, (
                    f"Local chunk PUT failed ({r_put.status_code}): {r_put.text[:200]}"
                )
            r_staged = client.post(
                f"{base_url}/v1/solve/dxf/preview",
                data={"upload_id": upload_id},
            )
            assert r_staged.status_code == 200, (
                f"Staged solve failed ({r_staged.status_code}): {r_staged.text[:300]}"
            )
            report["greek_staged_upload"] = {
                "mode": init_data["mode"],
                "sanitized_filename": init_data["filename"],
                "rooms": len(r_staged.json()["result"]["design"]["building"]["rooms"]),
            }
        finally:
            r_del = client.delete(f"{base_url}/v1/uploads/{upload_id}")
            assert r_del.status_code == 200, (
                f"Staged upload cleanup failed ({r_del.status_code}): {r_del.text[:200]}"
            )

        # 7. Multi-floor (.dwg + CP1253 .dxf) with Greek EL + A3 overrides
        el_a3_overrides = {
            "report_language": "el",
            "paper_size": "A3",
            "drawing_scale": "1:100",
            "earthing_system": "TT",
            "pv_capacity_kva": 6.0,
            "residential_brief": {
                "final_circuit_protection": "rcbo",
                "hvac_mode": "split_ac",
                "heating_provision": "electric_heaters",
                "ev_charger_kw": 11.0,
                "include_elv": True,
                "include_tv_sat_antenna": True,
                "include_bathroom_towel_rails": True,
                "include_smoke_detectors": True,
                "include_kitchen_fcus": True,
            },
        }
        r_mf = client.post(
            f"{base_url}/v1/solve/dxf/multifloor",
            files=[
                ("files", ("Ισόγειο.dwg", dwg_bytes, "application/acad")),
                ("files", ("Όροφος_1.dxf", cp1253_r2018_bytes, "application/octet-stream")),
            ],
            data={
                "floor_labels_json": json.dumps(["GF", "1F"]),
                "overrides_json": json.dumps(el_a3_overrides),
            },
        )
        assert r_mf.status_code == 200, (
            f"Multi-floor EL+A3 solve failed ({r_mf.status_code}): {r_mf.text[:300]}"
        )
        mf_body = r_mf.json()
        mf_design = mf_body["result"]["design"]
        assert len(mf_design.get("sub_mains", [])) >= 2
        assert "A3" in mf_body.get("floorplan_svg", "")
        report["multifloor_el_a3"] = {
            "rooms": len(mf_design["building"]["rooms"]),
            "sub_mains": len(mf_design["sub_mains"]),
            "circuits": len(mf_design["circuits"]),
        }

        # 8. Interactive CAD edits (/v1/solve/building/preview with TV, Ethernet & Heater)
        bldg = dwg_prev["result"]["design"]["building"]
        r0 = bldg["rooms"][0]
        cad_ov = {
            "report_language": "el",
            "paper_size": "A3",
            "custom_devices": [
                {
                    "device_id": "E2E-TV-1",
                    "room_id": r0["id"],
                    "floor": r0["floor"],
                    "device_type": "tv_outlet",
                    "x_mm": 1200.0,
                    "y_mm": 1500.0,
                    "mounting_height_mm": 1200.0,
                    "label": "TV-1",
                },
                {
                    "device_id": "E2E-ETH-1",
                    "room_id": r0["id"],
                    "floor": r0["floor"],
                    "device_type": "data_rj45",
                    "x_mm": 1600.0,
                    "y_mm": 1500.0,
                    "mounting_height_mm": 300.0,
                    "label": "RJ45-1",
                },
                {
                    "device_id": "E2E-HTR-1",
                    "room_id": r0["id"],
                    "floor": r0["floor"],
                    "device_type": "heater_dp_switch",
                    "x_mm": 2000.0,
                    "y_mm": 1500.0,
                    "mounting_height_mm": 1200.0,
                    "label": "ΘΕΡΜ-1",
                },
            ],
        }
        r_cad = client.post(
            f"{base_url}/v1/solve/building/preview",
            json={"building": bldg, "overrides": cad_ov},
        )
        assert r_cad.status_code == 200, (
            f"Interactive CAD edit preview failed ({r_cad.status_code}): {r_cad.text[:300]}"
        )
        cad_dev_ids = {d["device_id"] for d in r_cad.json()["result"]["spatial"]["devices"]}
        assert {"E2E-TV-1", "E2E-ETH-1", "E2E-HTR-1"}.issubset(cad_dev_ids), (
            f"Custom TV/Ethernet/Heater devices missing after CAD solve: {cad_dev_ids}"
        )
        report["interactive_cad_edits"] = {"custom_devices_verified": 3}

        # 9. Zero-500 malformed/corrupt upload fuzz matrix
        fuzz_cases: list[tuple[str, str, bytes, tuple[int, ...]]] = [
            ("/v1/solve/dxf/preview", "corrupt.dxf", b"NOT_A_DXF_\x00\xff\xfe", (400, 422)),
            ("/v1/solve/dxf/preview", "corrupt.dwg", b"AC1032_TRUNCATED_GARBAGE", (400, 422)),
            ("/v1/solve/dxf/preview", "corrupt.ifc", b"ISO-10303-21;BROKEN", (400, 422)),
            ("/v1/solve/dxf/preview", "empty.dxf", b"", (400, 422)),
            ("/v1/solve/dxf/preview", "malware.exe", b"MZ\x90\x00", (400, 415, 422)),
            ("/v1/dxf/layers", "corrupt.dxf", b"0\nSECTION\n\xff\xfe\x00", (200, 400, 422)),
            ("/v1/pdf/preflight", "corrupt.pdf", b"%PDF-1.4\nGARBAGE_TRUNCATED", (400, 422)),
        ]
        fuzz_statuses: dict[str, int] = {}
        for endpoint, fname, payload_bytes, allowed in fuzz_cases:
            r_fz = client.post(
                f"{base_url}{endpoint}",
                files={"file": (fname, payload_bytes, "application/octet-stream")},
            )
            assert r_fz.status_code in allowed, (
                f"Fuzz {endpoint} ({fname}) returned {r_fz.status_code} "
                f"(expected {allowed}, never 500): {r_fz.text[:200]}"
            )
            fuzz_statuses[f"{endpoint}:{fname}"] = r_fz.status_code
        report["zero_500_fuzz"] = fuzz_statuses

    out = json.dumps(report, indent=2)
    print(out)
    if args.report:
        Path(args.report).write_text(out, encoding="utf-8")
    print(
        "PASS: Docker Container E2E Smoke (.dwg + .ifc + CP1253 Greek/Binary + staged upload "
        "+ EL/A3 multifloor + CAD edits + zero-500 fuzz)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
