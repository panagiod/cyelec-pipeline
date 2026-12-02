"""Regression tests preventing PydanticSerializationError on legacy/mixed-encoding CAD & PDF."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Any, cast

import ezdxf
from fastapi.testclient import TestClient

from cyelec.api.app import create_app
from cyelec.ingest import pdf_pdfium_extract
from cyelec.models.building import (
    BuildingModel,
    BuildingType,
    DistributionBoardAnchor,
    Point2D,
    Room,
    RoomType,
)
from cyelec.models.electrical import ReviewFlag, ReviewSeverity
from cyelec.text_clean import clean_utf8_text, decode_mixed_cad_bytes, sanitize_model_utf8


def _build_cp1253_in_r2018_dxf(tmp_path: Path, filename: str = "cyprus_cp1253.dxf") -> bytes:
    """Create an R2018 UTF-8 DXF with embedded raw Windows-1253 Greek text & layer names."""
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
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
    msp.add_arc(
        (2500, 0),
        radius=900,
        start_angle=0,
        end_angle=90,
        dxfattribs={"layer": "LAYER_DOORS_TOKEN"},
    )
    msp.add_text("ROOM_LIVING_TOKEN", dxfattribs={"layer": "A-TEXT", "insert": (2500, 2000)})
    msp.add_text("ROOM_KITCHEN_TOKEN", dxfattribs={"layer": "A-TEXT", "insert": (7000, 2000)})
    msp.add_text("ROOM_BATH_TOKEN", dxfattribs={"layer": "A-TEXT", "insert": (1500, 5200)})

    out_path = tmp_path / filename
    doc.saveas(out_path)
    raw = out_path.read_bytes()
    # Inject raw Windows-1253 Greek bytes & mixed UTF-8 + Latin-1/CP1252 symbols into R2018 DXF
    raw = raw.replace(b"LAYER_WALLS_TOKEN", "ΤΟΙΧΟΙ".encode("cp1253"))
    raw = raw.replace(b"LAYER_DOORS_TOKEN", "ΠΟΡΤΕΣ".encode("cp1253"))
    raw = raw.replace(
        b"ROOM_LIVING_TOKEN",
        "ΣΑΛΟΝΙ / ".encode() + b"\xb0\xd8 " + "ΚΑΘΙΣΤΙΚΟ".encode("cp1253"),
    )
    raw = raw.replace(b"ROOM_KITCHEN_TOKEN", "ΚΟΥΖΙΝΑ".encode("cp1253"))
    raw = raw.replace(b"ROOM_BATH_TOKEN", "ΜΠΑΝΙΟ".encode("cp1253"))
    out_path.write_bytes(raw)
    return raw


def test_clean_utf8_text_recovers_greek_and_western_surrogates() -> None:
    """clean_utf8_text preserves valid UTF-8, recovers CP1253/CP1252 surrogates & strips junk."""
    clean_ascii = "Living Room 24.5 m2"
    assert clean_utf8_text(clean_ascii) is clean_ascii

    clean_greek = "ΣΑΛΟΝΙ / ΚΟΥΖΙΝΑ"
    assert clean_utf8_text(clean_greek) is clean_greek

    # Contiguous CP1253 Greek word in surrogateescape form (as produced by ezdxf)
    cp1253_saloni = "ΣΑΛΟΝΙ".encode("cp1253").decode("utf-8", errors="surrogateescape")
    assert clean_utf8_text(cp1253_saloni) == "ΣΑΛΟΝΙ"

    # Mixed valid UTF-8 Greek + CP1252 symbols + CP1253 Greek word in the same string
    mixed = (
        "ΣΑΛΟΝΙ "
        + b"\xb0\xd8 ".decode("utf-8", errors="surrogateescape")
        + "ΚΟΥΖΙΝΑ".encode("cp1253").decode("utf-8", errors="surrogateescape")
    )
    assert clean_utf8_text(mixed) == "ΣΑΛΟΝΙ °Ø ΚΟΥΖΙΝΑ"

    # Western European accented words & CAD symbols stay intact
    assert clean_utf8_text("BA\udcd1O / K\udcdcCHE 60\udcb0 \udcd820") == "BAÑO / KÜCHE 60° Ø20"

    # Explicit CP1253 codepage recovers 1- and 2-letter Greek abbreviations
    assert clean_utf8_text("\udcd8", codepage="cp1253") == "Ψ"
    assert clean_utf8_text("\udcd0\udccb", codepage="cp1253") == "ΠΛ"

    # Valid UTF-16 surrogate pair combines cleanly; lone surrogates & XML control chars drop
    assert clean_utf8_text("A\ud83d\ude00B\ud800C\udfffD\x00\x0b\t\n") == "A😀BCD\t\n"


def test_decode_mixed_cad_bytes_preserves_utf8_and_cp1253() -> None:
    """Mixed R2018 DXF bytes decode cleanly without GB18030 mangling of Greek text."""
    raw = (
        b"0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1032\n9\n$DWGCODEPAGE\n3\nANSI_1252\n0\nENDSEC\n"
        + "ΣΑΛΟΝΙ UTF8\n".encode()
        + "ΚΟΥΖΙΝΑ".encode("cp1253")
        + b"\n60\xb0 \xd820\n"
    )
    decoded, reencoded = decode_mixed_cad_bytes(raw)
    assert reencoded is True
    assert "ΣΑΛΟΝΙ UTF8" in decoded
    assert "ΚΟΥΖΙΝΑ" in decoded
    assert "60° Ø20" in decoded
    decoded.encode("utf-8")  # Strictly valid UTF-8


def test_sanitize_model_utf8_zero_copy_when_clean_and_cleans_nested_surrogates() -> None:
    """sanitize_model_utf8 is zero-copy on clean models and repairs nested dirty strings."""
    clean_room = Room(
        id="R1",
        raw_label="ΣΑΛΟΝΙ",
        normalized_type=RoomType.LIVING_ROOM,
        polygon_mm=[
            Point2D(x_mm=0.0, y_mm=0.0),
            Point2D(x_mm=5000.0, y_mm=0.0),
            Point2D(x_mm=5000.0, y_mm=4000.0),
            Point2D(x_mm=0.0, y_mm=4000.0),
        ],
        area_m2=20.0,
    )
    clean_model = BuildingModel(
        project_name="Nicosia Residence",
        building_type=BuildingType.APARTMENT_2BED,
        total_floor_area_m2=20.0,
        rooms=[clean_room],
        db_anchor=DistributionBoardAnchor(location_mm=Point2D(x_mm=500.0, y_mm=500.0)),
    )
    assert sanitize_model_utf8(clean_model) is clean_model

    dirty_label = "ΚΟΥΖΙΝΑ".encode("cp1253").decode("utf-8", errors="surrogateescape")
    dirty_model = clean_model.model_copy(
        update={
            "project_name": "Villa \ud800 60\udcb0",
            "rooms": [clean_room.model_copy(update={"raw_label": dirty_label})],
        }
    )
    sanitized = sanitize_model_utf8(dirty_model)
    assert sanitized.project_name == "Villa  60°"
    assert sanitized.rooms[0].raw_label == "ΚΟΥΖΙΝΑ"
    assert isinstance(sanitized.building_type, BuildingType)
    assert isinstance(sanitized.rooms[0].normalized_type, RoomType)
    # Must serialize via Pydantic JSON without raising PydanticSerializationError
    json_payload = sanitized.model_dump_json()
    assert "ΚΟΥΖΙΝΑ" in json_payload

    dirty_flag = ReviewFlag(
        code="TEST",
        severity=ReviewSeverity.WARNING,
        category="geometry",
        message="Layer \udcd4\udccf\udcc9\udcd7\udccf\udcc9\ud800",
    )
    clean_flag = sanitize_model_utf8(dirty_flag)
    assert clean_flag.message == "Layer ΤΟΙΧΟΙ"
    assert isinstance(clean_flag.severity, ReviewSeverity)
    assert "ΤΟΙΧΟΙ" in clean_flag.model_dump_json()


def test_solve_and_layers_routes_handle_cp1253_in_r2018_dxf(tmp_path: Path) -> None:
    """All DXF API endpoints succeed (HTTP 200) on R2018 DXFs with raw CP1253 Greek bytes."""
    dxf_bytes = _build_cp1253_in_r2018_dxf(tmp_path)
    app = create_app(db_path=tmp_path / "resilience.db")
    client = TestClient(app)

    # 1. /v1/dxf/layers recovers Greek layer names & infers walls/doors roles
    r_layers = client.post(
        "/v1/dxf/layers",
        files={"file": ("cyprus_cp1253.dxf", dxf_bytes, "application/octet-stream")},
    )
    assert r_layers.status_code == 200, r_layers.text
    layers_by_name = {item["layer_name"]: item for item in r_layers.json()["layers"]}
    assert "ΤΟΙΧΟΙ" in layers_by_name
    assert layers_by_name["ΤΟΙΧΟΙ"]["inferred_role"] == "walls"
    assert "ΠΟΡΤΕΣ" in layers_by_name
    assert layers_by_name["ΠΟΡΤΕΣ"]["inferred_role"] == "doors"

    # 2. /v1/solve/dxf/preview succeeds with HTTP 200 (never 500 PydanticSerializationError)
    r_prev = client.post(
        "/v1/solve/dxf/preview",
        files={"file": ("cyprus_cp1253.dxf", dxf_bytes, "application/octet-stream")},
    )
    assert r_prev.status_code == 200, r_prev.text
    body = r_prev.json()
    room_types = {r["normalized_type"] for r in body["result"]["design"]["building"]["rooms"]}
    room_labels = " ".join(r["raw_label"] for r in body["result"]["design"]["building"]["rooms"])
    assert {"living_room", "kitchen", "bathroom"}.issubset(room_types)
    assert "ΚΟΥΖΙΝΑ" in room_labels
    assert "ΜΠΑΝΙΟ" in room_labels
    assert "<svg" in body["floorplan_svg"]

    # 3. /v1/solve/dxf succeeds cleanly
    r_solve = client.post(
        "/v1/solve/dxf",
        files={"file": ("cyprus_cp1253.dxf", dxf_bytes, "application/octet-stream")},
    )
    assert r_solve.status_code == 200, r_solve.text

    # 4. /v1/solve/dxf/bundle produces a valid ZIP including DXF underlay outputs
    r_bundle = client.post(
        "/v1/solve/dxf/bundle",
        files={"file": ("cyprus_cp1253.dxf", dxf_bytes, "application/octet-stream")},
    )
    assert r_bundle.status_code == 200, r_bundle.text
    with zipfile.ZipFile(io.BytesIO(r_bundle.content)) as zf:
        names = set(zf.namelist())
        assert "electrical_layout.dxf" in names
        assert "E101_lighting_layout.dxf" in names

    # 5. /v1/solve/dxf/multifloor succeeds with per-floor sheets
    r_multi = client.post(
        "/v1/solve/dxf/multifloor",
        files=[
            ("files", ("GF.dxf", dxf_bytes, "application/octet-stream")),
            ("files", ("1F.dxf", dxf_bytes, "application/octet-stream")),
        ],
        data={"floors_json": '["GF", "1F"]'},
    )
    assert r_multi.status_code == 200, r_multi.text
    multi_body = r_multi.json()
    assert set(multi_body["floors"]) == {"GF", "1F"}
    assert set(multi_body["floor_sheets"].keys()) == {"GF", "1F"}


def test_extract_pdfium_words_handles_utf16_surrogates(monkeypatch: Any) -> None:
    """extract_pdfium_words pairs valid UTF-16 surrogates and drops unpaired surrogates."""
    # Sequence: 'R', 'M', valid pair (😀 = 0xD83D 0xDE00), lone high (0xD800), 'X',
    # lone low (0xDC80), '1', trailing lone high (0xDBFF)
    codes = [ord("R"), ord("M"), 0xD83D, 0xDE00, 0xD800, ord("X"), 0xDC80, ord("1"), 0xDBFF]

    class _FakeRaw:
        def FPDFText_CountChars(self, _tp: Any) -> int:
            return len(codes)

        def FPDFText_GetUnicode(self, _tp: Any, idx: int) -> int:
            return codes[idx]

        def FPDFText_GetCharBox(
            self, _tp: Any, idx: int, left: Any, right: Any, bottom: Any, top: Any
        ) -> int:
            x0 = 10.0 + idx * 6.0
            left._obj.value = x0
            right._obj.value = x0 + 5.5
            bottom._obj.value = 100.0
            top._obj.value = 112.0
            return 1

    class _FakeTextPage:
        raw = object()

        def close(self) -> None:
            return None

    class _FakePage:
        def get_size(self) -> tuple[float, float]:
            return (595.0, 842.0)

        def get_textpage(self) -> _FakeTextPage:
            return _FakeTextPage()

    monkeypatch.setattr(pdf_pdfium_extract, "raw", _FakeRaw())
    words = pdf_pdfium_extract.extract_pdfium_words(cast(Any, _FakePage()))
    joined = " ".join(str(w["text"]) for w in words)
    joined.encode("utf-8")  # Must never raise UnicodeEncodeError on lone surrogates
    assert "RM😀" in joined
    assert "X" in joined
    assert "1" in joined
