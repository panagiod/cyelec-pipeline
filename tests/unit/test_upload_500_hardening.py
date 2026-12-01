"""Regression tests preventing HTTP 500 Internal Server Error on real-world CAD/BIM uploads."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import ezdxf
import pytest
from ezdxf.lldxf.const import DXFStructureError, DXFVersionError
from fastapi import FastAPI
from fastapi.testclient import TestClient
from shapely.errors import GEOSException

from cyelec.api.app import create_app
from cyelec.api.workers import _is_cad_client_error, sanitize_client_error
from cyelec.models.building import Point2D, Room, RoomType
from cyelec.models.spatial import DeviceType, PlacedDevice
from cyelec.solver.photometrics import evaluate_room_photometrics_2d


def _build_dxf_bytes(
    *,
    insunits: int = 6,
    polys: list[tuple[list[tuple[float, float]], str, tuple[float, float]]],
    layer_rooms: str = "A-AREA",
    layer_text: str = "A-ANNO",
    bom: bool = False,
) -> bytes:
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = insunits
    msp = doc.modelspace()
    for pts, label, lpos in polys:
        msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": layer_rooms})
        msp.add_text(label, dxfattribs={"layer": layer_text, "insert": lpos})
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "plan.dxf"
        doc.saveas(p)
        raw = p.read_bytes()
    return (b"\xef\xbb\xbf" + raw) if bom else raw


def test_insunits6_mm_drafted_plans_auto_correct_and_never_oom(tmp_path: Path) -> None:
    """DXFs declaring $INSUNITS=6 (metres) while drafted in mm must auto-correct to 1 mm/unit."""
    app = create_app(db_path=tmp_path / "test.db")
    client = TestClient(app, raise_server_exceptions=False)

    # 1. Standard 60m x 50m warehouse drafted in mm (60000 x 50000) with $INSUNITS=6
    warehouse_dxf = _build_dxf_bytes(
        insunits=6,
        polys=[
            ([(0, 0), (60000, 0), (60000, 50000), (0, 50000)], "WAREHOUSE", (30000, 25000)),
        ],
    )
    r = client.post(
        "/v1/solve/dxf/preview",
        files={"file": ("warehouse.dxf", warehouse_dxf, "application/octet-stream")},
        headers={"X-Tenant-ID": "unit-500-guard"},
    )
    assert r.status_code == 200, r.text[:300]
    bldg = r.json()["result"]["design"]["building"]
    assert 2900.0 <= bldg["total_floor_area_m2"] <= 3100.0
    flag_codes = {f["code"] for f in r.json()["result"]["design"]["review_flags"]}
    assert "DXF_SCALE_AUTO_CORRECTED" in flag_codes

    # 2. Cyprus UTM georeferenced mm coordinates with $INSUNITS=6
    ox, oy = 530_000_000.0, 3_885_000_000.0
    utm_dxf = _build_dxf_bytes(
        insunits=6,
        polys=[
            (
                [(ox, oy), (ox + 6000, oy), (ox + 6000, oy + 5000), (ox, oy + 5000)],
                "LIVING ROOM",
                (ox + 3000, oy + 2500),
            ),
        ],
    )
    r_utm = client.post(
        "/v1/solve/dxf/preview",
        files={"file": ("cyprus_utm.dxf", utm_dxf, "application/octet-stream")},
        headers={"X-Tenant-ID": "unit-500-guard"},
    )
    assert r_utm.status_code == 200, r_utm.text[:300]
    assert 29.0 <= r_utm.json()["result"]["design"]["building"]["total_floor_area_m2"] <= 31.0

    # 3. Single bathroom drafted in mm with $INSUNITS=6 + UTF-8 BOM
    bom_dxf = _build_dxf_bytes(
        insunits=6,
        polys=[([(0, 0), (2500, 0), (2500, 2000), (0, 2000)], "BATHROOM", (1250, 1000))],
        bom=True,
    )
    r_bom = client.post(
        "/v1/solve/dxf/preview",
        files={"file": ("bath_bom.dxf", bom_dxf, "application/octet-stream")},
        headers={"X-Tenant-ID": "unit-500-guard"},
    )
    assert r_bom.status_code == 200, r_bom.text[:300]
    assert 4.5 <= r_bom.json()["result"]["design"]["building"]["total_floor_area_m2"] <= 5.5


def test_photometrics_grid_hard_capped_on_huge_rooms() -> None:
    """evaluate_room_photometrics_2d must stay bounded (<=2600 cells) even on 40,000 m² halls."""
    room = Room(
        id="R1",
        raw_label="EXHIBITION HALL",
        normalized_type=RoomType.LIVING_ROOM,
        polygon_mm=[
            Point2D(x_mm=0.0, y_mm=0.0),
            Point2D(x_mm=200_000.0, y_mm=0.0),
            Point2D(x_mm=200_000.0, y_mm=200_000.0),
            Point2D(x_mm=0.0, y_mm=200_000.0),
        ],
        area_m2=40_000.0,
        ceiling_height_mm=6000.0,
    )
    lum = PlacedDevice(
        device_id="L1",
        device_type=DeviceType.LUMINAIRE,
        label="HB1",
        room_id="R1",
        circuit_id="C1",
        location_mm=Point2D(x_mm=100_000.0, y_mm=100_000.0),
        mounting_height_mm=6000.0,
        luminaire_wattage_w=150.0,
        lumens=18000,
    )
    res = evaluate_room_photometrics_2d(room, [lum], grid_step_mm=250.0)
    assert 1 <= res.grid_points <= 2600
    assert res.step_mm >= 3500.0


def test_corrupt_ifc_and_dxf_subclasses_map_to_422_never_500(tmp_path: Path) -> None:
    """Corrupt IFC files and all ezdxf/GEOS/timeout/OOM errors map cleanly to HTTP 422."""
    assert _is_cad_client_error(DXFStructureError("bad header"))
    assert _is_cad_client_error(DXFVersionError("AC9999"))
    assert _is_cad_client_error(GEOSException("invalid ring"))
    assert _is_cad_client_error(subprocess.TimeoutExpired(["dwg2dxf"], 60.0))
    assert _is_cad_client_error(MemoryError("89 GiB"))
    assert "processing memory" in sanitize_client_error(MemoryError("89 GiB"))

    app = create_app(db_path=tmp_path / "test.db")
    client = TestClient(app, raise_server_exceptions=False)
    r_ifc = client.post(
        "/v1/solve/dxf/preview",
        files={
            "file": (
                "corrupt.ifc",
                b"ISO-10303-21;\nHEADER;\nGARBAGE\nEND-ISO-10303-21;",
                "application/octet-stream",
            )
        },
        headers={"X-Tenant-ID": "unit-500-guard"},
    )
    # 422 whether ifcopenshell is installed (parse error) or missing (ImportError)
    assert r_ifc.status_code == 422, r_ifc.text
    assert "detail" in r_ifc.json()


def test_custom_layer_mapping_json_accepted_by_preview(tmp_path: Path) -> None:
    """Role-grouped DxfLayerMapping JSON from the frontend wizard solves cleanly."""
    app = create_app(db_path=tmp_path / "test.db")
    client = TestClient(app, raise_server_exceptions=False)
    dxf = _build_dxf_bytes(
        insunits=4,
        polys=[([(0, 0), (5000, 0), (5000, 4000), (0, 4000)], "MASTER BEDROOM", (2500, 2000))],
        layer_rooms="CUSTOM_SPACES_XYZ",
        layer_text="CUSTOM_LABELS_XYZ",
    )
    r = client.post(
        "/v1/solve/dxf/preview",
        files={"file": ("custom_layers.dxf", dxf, "application/octet-stream")},
        data={"layer_mapping_json": '{"rooms":["CUSTOM_SPACES_XYZ"],"text":["CUSTOM_LABELS_XYZ"]}'},
        headers={"X-Tenant-ID": "unit-500-guard"},
    )
    assert r.status_code == 200, r.text[:300]
    rooms = r.json()["result"]["design"]["building"]["rooms"]
    assert len(rooms) == 1
    assert rooms[0]["normalized_type"] == "master_bedroom"


def test_unhandled_server_error_returns_structured_json_with_request_id(tmp_path: Path) -> None:
    """Unexpected server exceptions return structured JSON + X-Request-ID (not raw 500 text)."""
    app: FastAPI = create_app(db_path=tmp_path / "test.db")

    @app.get("/_test_boom")
    def _boom() -> dict[str, str]:
        raise RuntimeError("synthetic boom")

    client = TestClient(app, raise_server_exceptions=False)
    r = client.get("/_test_boom")
    assert r.status_code == 500
    assert r.headers.get("x-request-id")
    body = r.json()
    assert "RuntimeError" in body["detail"]
    assert "[ref:" in body["detail"]
    assert "synthetic boom" not in body["detail"]


@pytest.mark.parametrize("insunits,span_units,expected_area", [(6, 5000, 20.0), (5, 30000, 600.0)])
def test_mismatched_metric_units_parametrized(
    tmp_path: Path, insunits: int, span_units: int, expected_area: float
) -> None:
    """Both $INSUNITS=6 (m) and $INSUNITS=5 (cm) drafted in mm recover accurate m² areas."""
    app = create_app(db_path=tmp_path / "test.db")
    client = TestClient(app, raise_server_exceptions=False)
    h = int(span_units * 0.8) if insunits == 6 else 20000
    dxf = _build_dxf_bytes(
        insunits=insunits,
        polys=[
            ([(0, 0), (span_units, 0), (span_units, h), (0, h)], "OFFICE", (span_units / 2, h / 2)),
        ],
    )
    r = client.post(
        "/v1/solve/dxf/preview",
        files={"file": (f"u{insunits}.dxf", dxf, "application/octet-stream")},
        headers={"X-Tenant-ID": "unit-500-guard"},
    )
    assert r.status_code == 200, r.text[:300]
    area = r.json()["result"]["design"]["building"]["total_floor_area_m2"]
    assert expected_area * 0.9 <= area <= expected_area * 1.1
