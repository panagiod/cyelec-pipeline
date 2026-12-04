"""Comprehensive regression tests for all Deep Code Review P0 (and coupled P1) remediations."""

from __future__ import annotations

import base64
import io
import re
import sys
from pathlib import Path

import ezdxf
import openpyxl
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pydantic import ValidationError
from shapely.geometry import Polygon

from cyelec.api.app import create_app
from cyelec.api.workers import _HTML_CSP, sanitize_untrusted_building
from cyelec.assets import get_logo_svg_data_uri
from cyelec.ingest.dxf.layers import _iter_resolved_entities
from cyelec.ingest.pdf_pdfium_extract import bounded_pdfium_scale
from cyelec.models.building import (
    BenchmarkTemplate,
    BuildingModel,
    BuildingType,
    DistributionBoardAnchor,
    DoorOpening,
    PlumbingFixture,
    Point2D,
    Room,
    RoomType,
)
from cyelec.models.electrical import (
    CircuitOverride,
    DesignOverrides,
    TenantBranding,
)
from cyelec.models.spatial import (
    DEVICE_DISCIPLINE_MAP,
    DeviceType,
    PlacedDevice,
    RoomWetZones,
)
from cyelec.pipeline import run_phase2_pipeline
from cyelec.render.layout_dxf import render_electrical_layout_dxf
from cyelec.render.pdf_export import _validate_safe_pdf_url
from cyelec.render.schedule_xlsx import export_load_schedule_xlsx
from cyelec.render.templates import render_template
from cyelec.spatial.placing.decollision import _decollide_wall_devices
from cyelec.spatial.wet_zones import (
    compute_room_wet_zones,
    is_point_in_wet_zone_0_1_2,
)
from cyelec.synth.benchmarks import generate_benchmark_dxf

REPO_ROOT = Path(__file__).resolve().parents[2]

# 1x1 transparent PNG
_TINY_PNG_B64 = base64.b64encode(
    bytes.fromhex(
        "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
        "0000000a49444154789c63000100000500010d0a2db40000000049454e44ae426082"
    )
).decode("ascii")


# ---------------------------------------------------------------------------
# P0-1: WeasyPrint SSRF & TenantBranding.logo_data_uri validation
# ---------------------------------------------------------------------------


def test_p0_1_tenant_branding_logo_uri_allowlist() -> None:
    """logo_data_uri allows only small base64 PNG/JPEG/WebP data URIs."""
    valid_png = f"data:image/png;base64,{_TINY_PNG_B64}"
    b = TenantBranding(logo_data_uri=valid_png)
    assert b.logo_data_uri == valid_png

    blank = TenantBranding(logo_data_uri="   ")
    assert blank.logo_data_uri is None

    for bad_uri in (
        "http://169.254.169.254/latest/meta-data/",
        "https://evil.example/logo.png",
        "file:///etc/passwd",
        "data:image/svg+xml;base64,PHN2Zy8+",
        "data:text/html;base64,PHNjcmlwdD4=",
        f"data:image/png;base64,{'A' * 400_000}",
    ):
        with pytest.raises(ValidationError):
            TenantBranding(logo_data_uri=bad_uri)


def test_p0_1_weasyprint_url_validator_blocks_ssrf_and_untrusted_svg() -> None:
    """WeasyPrint URL allowlist blocks external/file/untrusted SVG URIs and allows builtin logo."""
    assert _validate_safe_pdf_url(get_logo_svg_data_uri()) == get_logo_svg_data_uri()
    tiny_png = f"data:image/png;base64,{_TINY_PNG_B64}"
    assert _validate_safe_pdf_url(tiny_png) == tiny_png

    for bad in (
        "http://169.254.169.254/computeMetadata/v1/",
        "https://example.com/a.css",
        "file:///etc/passwd",
        "relative/path.css",
        "data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciLz4=",
        "data:text/javascript;base64,YWxlcnQoMSk=",
    ):
        with pytest.raises(ValueError):
            _validate_safe_pdf_url(bad)


def test_p0_1_trusted_svg_fetcher_allows_only_exact_ephemeral_token() -> None:
    """In-memory trusted SVG map serves only exact token matches and blocks all other URIs."""
    from cyelec.render.pdf_export import (
        _build_safe_weasyprint_url_fetcher,
        is_weasyprint_available,
    )

    if not is_weasyprint_available():
        pytest.skip("weasyprint not installed")
    token = "data:image/svg+xml;charset=utf-8,cyelec-sheet-testtoken123"
    payload = b'<svg xmlns="http://www.w3.org/2000/svg"/>'
    fetcher = _build_safe_weasyprint_url_fetcher({token: payload})
    resp = fetcher.fetch(token) if hasattr(fetcher, "fetch") else fetcher(token)
    body = resp.read() if hasattr(resp, "read") else resp["string"]
    assert body == payload
    for bad in (
        f"{token}-tampered",
        "data:image/svg+xml;base64,PHN2Zy8+",
        "http://169.254.169.254/latest/meta-data/",
        "file:///etc/passwd",
    ):
        with pytest.raises(ValueError):
            fetcher.fetch(bad) if hasattr(fetcher, "fetch") else fetcher(bad)


# ---------------------------------------------------------------------------
# P0-2: Cross-tenant arbitrary .dxf/.dwg LFI via BuildingModel.source_file
# ---------------------------------------------------------------------------


def test_p0_2_sanitize_untrusted_building_and_underlay_dir_confinement(tmp_path: Path) -> None:
    """Untrusted BuildingModel strips underlay paths, and DXF underlay rejects out-of-dir files."""
    secret_dxf = tmp_path / "secret_dir" / "victim.dxf"
    secret_dxf.parent.mkdir(parents=True)
    doc = ezdxf.new("R2010")
    doc.modelspace().add_text("SECRET_VICTIM_TEXT", dxfattribs={"insert": (0, 0)})
    doc.saveas(secret_dxf)

    safe_dir = tmp_path / "safe_job"
    safe_dir.mkdir()

    bench_dxf = generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED, safe_dir / "bench.dxf")
    res = run_phase2_pipeline(bench_dxf)

    # 1. sanitize_untrusted_building strips source_file & floor_underlays
    tainted = res.design.building.model_copy(update={"source_file": str(secret_dxf)})
    cleaned = sanitize_untrusted_building(tainted)
    assert cleaned.source_file is None
    assert cleaned.floor_underlays == []
    assert tainted.source_file == str(secret_dxf)  # non-mutating

    # 2. Even if source_file points outside allowed_underlay_dir, DXF underlay refuses to load it
    tainted_design = res.design.model_copy(update={"building": tainted})
    tainted_res = res.model_copy(update={"design": tainted_design})
    exported = render_electrical_layout_dxf(tainted_res, allowed_underlay_dir=safe_dir)
    texts = [
        e.dxf.text
        for e in exported.modelspace()
        if e.dxftype() == "TEXT" and hasattr(e.dxf, "text")
    ]
    assert "SECRET_VICTIM_TEXT" not in texts


# ---------------------------------------------------------------------------
# P0-3: Google SSO pilot invite code & self-registration enforcement
# ---------------------------------------------------------------------------


def test_p0_3_google_sso_enforces_self_register_and_pilot_invite(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Google SSO new-user provisioning obeys CYELEC_DISABLE_SELF_REGISTER and PILOT_INVITE."""
    monkeypatch.setenv("CYELEC_DB_PATH", str(tmp_path / "saas.db"))
    monkeypatch.setenv("CYELEC_JWT_SECRET", "test-secret-0123456789abcdef0123456789")
    monkeypatch.setenv("CYELEC_GOOGLE_CLIENT_ID", "test-google-client-id")
    monkeypatch.setenv("CYELEC_PILOT_INVITE_CODE", "PILOT-CY-2026")
    monkeypatch.delenv("CYELEC_DISABLE_SELF_REGISTER", raising=False)

    app_mod = sys.modules["cyelec.api.app"]
    monkeypatch.setattr(
        app_mod,
        "verify_google_id_token",
        lambda token, cid: {"email": "sso-eng@example.cy", "name": "Elena ETEK"},
    )

    client = TestClient(create_app())

    # 1. Missing or wrong invite code -> 403
    r_no_inv = client.post("/v1/auth/google", json={"id_token": "tok"})
    assert r_no_inv.status_code == 403

    r_bad_inv = client.post(
        "/v1/auth/google", json={"id_token": "tok", "invite_code": "WRONG"}
    )
    assert r_bad_inv.status_code == 403

    # 2. Valid invite code -> 200 and provisioned on "pilot" plan
    r_ok = client.post(
        "/v1/auth/google",
        json={"id_token": "tok", "firm_name": "Nicosia MEP", "invite_code": "PILOT-CY-2026"},
    )
    assert r_ok.status_code == 200
    body = r_ok.json()
    assert body["tenant"]["plan"] == "pilot"
    assert body["user"]["email"] == "sso-eng@example.cy"

    # 3. With self-registration disabled: existing user still logs in, new user is blocked (403)
    monkeypatch.setenv("CYELEC_DISABLE_SELF_REGISTER", "1")
    r_existing = client.post("/v1/auth/google", json={"id_token": "tok"})
    assert r_existing.status_code == 200

    monkeypatch.setattr(
        app_mod,
        "verify_google_id_token",
        lambda token, cid: {"email": "new-sso@example.cy", "name": "New Eng"},
    )
    r_blocked = client.post(
        "/v1/auth/google", json={"id_token": "tok", "invite_code": "PILOT-CY-2026"}
    )
    assert r_blocked.status_code == 403


# ---------------------------------------------------------------------------
# P0-4: PDFium MediaBox cap, Pillow decompression bomb 422, DXF INSERT cap
# ---------------------------------------------------------------------------


def test_p0_4_pdfium_scale_cap_and_dxf_insert_entity_cap() -> None:
    """Extreme PDF MediaBox scales stay <= 16M pixels, and nested DXF INSERTs stop at cap."""
    scale = bounded_pdfium_scale(
        100_000.0,
        100_000.0,
        target_max_dim_px=4096.0,
        max_scale=2.0,
        max_pixels=16_000_000,
    )
    assert (100_000.0 * scale) * (100_000.0 * scale) <= 16_000_000 + 1

    # Nested exponential DXF block bomb: B0 has 5 lines, B1 inserts B0 5x, B2 inserts B1 5x
    doc = ezdxf.new("R2010")
    b0 = doc.blocks.new("B0")
    for i in range(5):
        b0.add_line((i, 0), (i, 10))
    b1 = doc.blocks.new("B1")
    for i in range(5):
        b1.add_blockref("B0", (i * 10, 0))
    b2 = doc.blocks.new("B2")
    for i in range(5):
        b2.add_blockref("B1", (0, i * 10))
    doc.modelspace().add_blockref("B2", (0, 0))

    capped = list(_iter_resolved_entities(doc.modelspace(), max_entities=12))
    assert len(capped) == 12


def test_p0_4_combine_to_pdf_rejects_oversized_pixel_image_with_422(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 6000x5000 (30M px) PNG decompression bomb returns HTTP 422, not 500 or OOM."""
    monkeypatch.setenv("CYELEC_DB_PATH", str(tmp_path / "saas.db"))
    buf = io.BytesIO()
    Image.new("1", (6000, 5000), 0).save(buf, format="PNG")
    png_bytes = buf.getvalue()

    client = TestClient(create_app())
    resp = client.post(
        "/v1/pdf/combine",
        files=[("files", ("bomb.png", png_bytes, "image/png"))],
    )
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# P0-5: GCP WIF branch restriction & Secret Manager IaC verification
# ---------------------------------------------------------------------------


def test_p0_5_gcp_wif_and_terraform_hardening() -> None:
    """Bootstrap WIF locks to refs/heads/main and Terraform supports Secret Manager pilot code."""
    wif_sh = (REPO_ROOT / "deploy" / "gcp" / "bootstrap_wif.sh").read_text(encoding="utf-8")
    assert "assertion.ref=='refs/heads/main'" in wif_sh
    assert "attribute.ref=assertion.ref" in wif_sh

    tf_main = (REPO_ROOT / "deploy" / "gcp" / "terraform" / "main.tf").read_text(encoding="utf-8")
    assert "var.pilot_invite_secret_id" in tf_main
    assert "google_service_account_iam_member.runtime_token_creator" in tf_main


# ---------------------------------------------------------------------------
# P0-6: CircuitOverride.length_m honored in Phase 2 solver
# ---------------------------------------------------------------------------


def test_p0_6_circuit_override_length_m_recomputes_vd_and_zs(tmp_path: Path) -> None:
    """Overriding length_m in Phase 2 clears electrical_path_length_m and increases ΔV."""
    dxf = generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED, tmp_path / "apt.dxf")
    base = run_phase2_pipeline(dxf)
    c1_base = next(c for c in base.design.circuits if c.spec.circuit_id == "C1")

    overridden = run_phase2_pipeline(
        dxf,
        overrides=DesignOverrides(
            circuit_overrides={"C1": CircuitOverride(circuit_id="C1", length_m=120.0)},
        ),
    )
    c1_ov = next(c for c in overridden.design.circuits if c.spec.circuit_id == "C1")
    assert c1_ov.spec.length_m == pytest.approx(120.0)
    assert c1_ov.voltage_drop_pct > c1_base.voltage_drop_pct * 1.4
    assert c1_ov.zs_ohm > c1_base.zs_ohm


# ---------------------------------------------------------------------------
# P0-7: Canonical DEVICE_DISCIPLINE_MAP covers all 58 DeviceTypes + DXF export
# ---------------------------------------------------------------------------


def test_p0_7_all_device_types_mapped_and_exported_to_dxf(tmp_path: Path) -> None:
    """Every DeviceType maps to a discipline and the 4 life-safety/wet devices export to DXF."""
    assert set(DEVICE_DISCIPLINE_MAP.keys()) == set(DeviceType)
    assert DEVICE_DISCIPLINE_MAP[DeviceType.EMERGENCY_LUMINAIRE] == "lighting"
    assert DEVICE_DISCIPLINE_MAP[DeviceType.EXIT_SIGN] == "lighting"
    assert DEVICE_DISCIPLINE_MAP[DeviceType.PIR_OCCUPANCY_SENSOR] == "lighting"
    assert DEVICE_DISCIPLINE_MAP[DeviceType.SHAVER_SOCKET] == "power"

    dxf = generate_benchmark_dxf(BenchmarkTemplate.COMMERCIAL_OFFICE, tmp_path / "office.dxf")
    res = run_phase2_pipeline(dxf)
    first_room = res.design.building.rooms[0]
    extra_devices = list(res.spatial.devices) + [
        PlacedDevice(
            device_id="SHV-TEST-1",
            device_type=DeviceType.SHAVER_SOCKET,
            room_id=first_room.id,
            location_mm=Point2D(x_mm=1500.0, y_mm=1500.0),
            mounting_height_mm=1200.0,
            circuit_id="C1",
            label="Shaver Socket Test",
        ),
        PlacedDevice(
            device_id="PIR-TEST-1",
            device_type=DeviceType.PIR_OCCUPANCY_SENSOR,
            room_id=first_room.id,
            location_mm=Point2D(x_mm=2500.0, y_mm=2500.0),
            mounting_height_mm=2800.0,
            circuit_id="C1",
            label="PIR Test",
        ),
    ]
    res_mod = res.model_copy(
        update={"spatial": res.spatial.model_copy(update={"devices": extra_devices})}
    )

    combined_doc = render_electrical_layout_dxf(res_mod, discipline="combined")
    lighting_doc = render_electrical_layout_dxf(res_mod, discipline="lighting")
    power_doc = render_electrical_layout_dxf(res_mod, discipline="power")

    combined_blocks = {
        e.dxf.name for e in combined_doc.modelspace() if e.dxftype() == "INSERT"
    }
    lighting_blocks = {
        e.dxf.name for e in lighting_doc.modelspace() if e.dxftype() == "INSERT"
    }
    power_blocks = {
        e.dxf.name for e in power_doc.modelspace() if e.dxftype() == "INSERT"
    }

    assert "CYELEC_EMERG_LIGHT" in combined_blocks
    assert "CYELEC_EMERG_LIGHT" in lighting_blocks
    assert "CYELEC_EXIT_SIGN" in lighting_blocks
    assert "CYELEC_OCC_PIR" in lighting_blocks
    assert "CYELEC_SHAVER" in combined_blocks
    assert "CYELEC_SHAVER" in power_blocks


# ---------------------------------------------------------------------------
# P0-8: Live Excel formulas match Python BS 7671 verdicts & block formula injection
# ---------------------------------------------------------------------------


def test_p0_8_excel_live_formulas_and_formula_injection_neutralization(tmp_path: Path) -> None:
    """Load schedule XLSX uses exact AK/AL/AM/AN formula columns and neutralizes formula cells."""
    dxf = generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED, tmp_path / "apt.dxf")
    res = run_phase2_pipeline(dxf)
    evil_building = res.design.building.model_copy(
        update={"project_name": '=HYPERLINK("http://evil.invalid","Click")'}
    )
    evil_design = res.design.model_copy(update={"building": evil_building})

    xlsx_path = tmp_path / "load_schedule.xlsx"
    export_load_schedule_xlsx(evil_design, xlsx_path)

    wb = openpyxl.load_workbook(xlsx_path, data_only=False)
    ws = wb["Load Schedule"]

    # Formula injection neutralized with leading apostrophe in project title/meta cells
    title_val = str(ws["A1"].value)
    assert not title_val.startswith("=")
    assert not str(ws["A2"].value).startswith("=")

    # Columns AK..AN appended cleanly without shifting A..AJ
    assert ws["AK8"].value == "Elec. Length (m)"
    assert ws["AL8"].value == "Dist. VD Factor"
    assert ws["AM8"].value == "R2 (Ω)"
    assert ws["AN8"].value == "Live Adiab."

    # Row 9 live formulas reference AK*AL for ΔV, AM for TT touch voltage, and AN in Overall
    assert "AK9*AL9" in str(ws["AA9"].value)
    assert "AM9" in str(ws["AG9"].value)
    assert 'AN9="PASS"' in str(ws["AJ9"].value)
    assert str(ws["AN9"].value).startswith("=IF(Q9>=AH9")


# ---------------------------------------------------------------------------
# P0-9: Invalid CAD fixture polygons & wall decollision door/wet-zone compliance
# ---------------------------------------------------------------------------


def test_p0_9_wet_zones_invalid_fixture_and_wall_decollision_exclusions() -> None:
    """Invalid fixture polygons survive wet-zone calc; wall decollision avoids doors/wet zones."""
    bowtie_tub = PlumbingFixture(
        id="FX-BOWTIE",
        room_id="R_BATH",
        fixture_type="bathtub",
        polygon_mm=[
            Point2D(x_mm=0, y_mm=0),
            Point2D(x_mm=1600, y_mm=800),
            Point2D(x_mm=1600, y_mm=0),
            Point2D(x_mm=0, y_mm=800),
        ],
    )
    bath = Room(
        id="R_BATH",
        raw_label="Bathroom",
        normalized_type=RoomType.BATHROOM,
        polygon_mm=[
            Point2D(x_mm=0, y_mm=0),
            Point2D(x_mm=3000, y_mm=0),
            Point2D(x_mm=3000, y_mm=2600),
            Point2D(x_mm=0, y_mm=2600),
        ],
        area_m2=7.8,
        is_wet_room=True,
        fixtures=[bowtie_tub],
    )
    door = DoorOpening(
        id="D1",
        room_id="R_BATH",
        hinge=Point2D(x_mm=2100, y_mm=2600),
        width_mm=800.0,
        angle_deg=0.0,
        swing_dir="cw",
    )
    bldg = BuildingModel(
        project_name="Wet Zone Test",
        building_type=BuildingType.APARTMENT_3BED_PLUS,
        total_floor_area_m2=7.8,
        rooms=[bath],
        doors=[door],
        db_anchor=DistributionBoardAnchor(location_mm=Point2D(x_mm=2900.0, y_mm=2500.0)),
    )
    rwz = compute_room_wet_zones(bath, exclusion_radius_m=3.0)
    assert rwz is not None
    assert rwz.zone_0_polygons_mm
    assert rwz.zone_1_polygons_mm

    # Two switches stacked near the top wall: decollision must push them apart without entering
    # either the door swing arc or BS 7671 Section 701 Zone 0/1/2 around the bathtub.
    devs = [
        PlacedDevice(
            device_id="SW-1",
            device_type=DeviceType.SWITCH,
            room_id="R_BATH",
            location_mm=Point2D(x_mm=1950.0, y_mm=2600.0),
            mounting_height_mm=1200.0,
            label="Switch 1",
        ),
        PlacedDevice(
            device_id="SW-2",
            device_type=DeviceType.ROOM_THERMOSTAT,
            room_id="R_BATH",
            location_mm=Point2D(x_mm=1960.0, y_mm=2600.0),
            mounting_height_mm=1400.0,
            label="Thermostat 1",
        ),
    ]
    rpoly = Polygon([(p.x_mm, p.y_mm) for p in bath.polygon_mm])
    wz_map: dict[str, RoomWetZones] = {"R_BATH": rwz}
    _decollide_wall_devices(
        bldg,
        devs,
        {"R_BATH": bath},
        {"R_BATH": rpoly},
        wz_map,
        telecom_override=None,
    )
    for d in devs:
        assert not is_point_in_wet_zone_0_1_2(
            d.location_mm, rwz
        ), f"{d.device_id} leaked into wet Zone 0/1/2: {d.location_mm}"


# ---------------------------------------------------------------------------
# P0-11: Cross-language RoomType & DeviceType enum parity (Python <-> TypeScript)
# ---------------------------------------------------------------------------


def test_p0_11_frontend_room_and_device_enum_parity() -> None:
    """Frontend ALL_ROOM_TYPES matches Python RoomType 1:1 and DEVICE_TYPE_EL covers all 58."""
    ts_types = (REPO_ROOT / "frontend" / "src" / "types" / "cyelec.ts").read_text(encoding="utf-8")
    m_rooms = re.search(r"export const ALL_ROOM_TYPES: RoomType\[\] = \[(.*?)\]", ts_types, re.S)
    assert m_rooms is not None
    ts_room_values = set(re.findall(r"'([a-z0-9_]+)'", m_rooms.group(1)))
    py_room_values = {rt.value for rt in RoomType}
    assert ts_room_values == py_room_values

    ts_labels = (REPO_ROOT / "frontend" / "src" / "i18n" / "labels.ts").read_text(encoding="utf-8")
    m_devs = re.search(
        r"const DEVICE_TYPE_EL: Record<string, string> = \{(.*?)\n\}", ts_labels, re.S
    )
    assert m_devs is not None
    ts_dev_keys = set(re.findall(r"^\s*([a-z0-9_]+):", m_devs.group(1), re.M))
    py_dev_values = {dt.value for dt in DeviceType}
    missing = py_dev_values - ts_dev_keys
    assert not missing, f"Missing DEVICE_TYPE_EL keys in labels.ts: {sorted(missing)}"


# ---------------------------------------------------------------------------
# P0-12: Strict CSP without 'unsafe-inline' in script-src & JSON config tag
# ---------------------------------------------------------------------------


def test_p0_12_strict_csp_and_non_executable_config_tag(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """HTML CSP drops 'unsafe-inline' from script-src and SPA shell uses application/json config."""
    script_src = next(
        d.strip() for d in _HTML_CSP.split(";") if d.strip().startswith("script-src")
    )
    assert "'unsafe-inline'" not in script_src

    monkeypatch.setenv("CYELEC_DB_PATH", str(tmp_path / "saas.db"))
    client = TestClient(create_app())
    resp = client.get("/")
    assert resp.status_code == 200
    assert "script-src 'self'" in resp.headers.get("content-security-policy", "")
    assert "'unsafe-inline'" not in resp.headers.get("content-security-policy", "").split(
        "style-src"
    )[0]
    assert '<script id="cyelec-config" type="application/json">' in resp.text
    assert "window.__CYELEC_CONFIG__ =" not in resp.text


# ---------------------------------------------------------------------------
# P1-9: Single-pass template rendering & bounded project_name
# ---------------------------------------------------------------------------


def test_p1_9_single_pass_template_and_project_name_max_length() -> None:
    """render_template performs single-pass substitution and project_name enforces max_length."""
    out = render_template(
        "calc_report.html",
        {
            "__REPORT_TITLE__": "__PROJECT_NAME__",
            "__PROJECT_NAME__": "SHOULD_NOT_BE_EXPANDED_INTO_REPORT_TITLE",
        },
    )
    assert "<title>__PROJECT_NAME__ — SHOULD_NOT_BE_EXPANDED_INTO_REPORT_TITLE</title>" in out

    with pytest.raises(ValidationError):
        BuildingModel(
            project_name="X" * 250,
            building_type=BuildingType.APARTMENT_3BED_PLUS,
            total_floor_area_m2=10.0,
            rooms=[],
            db_anchor=DistributionBoardAnchor(location_mm=Point2D(x_mm=0.0, y_mm=0.0)),
        )
