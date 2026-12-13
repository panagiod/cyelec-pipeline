"""Shared opaque-box test helpers for `tests/e2e_hybrid/` (Tiers 1-4)."""

from __future__ import annotations

import copy
import gzip
import json
import math
import re
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import ezdxf
import pypdfium2 as pdfium
from fastapi.testclient import TestClient

from cyelec.models.building import (
    BuildingModel,
    BuildingType,
    DistributionBoardAnchor,
    DoorOpening,
    Point2D,
    Room,
    RoomType,
    SubBoardSpec,
    WindowOpening,
)
from cyelec.models.spatial import Phase2DesignResult

REPO_ROOT: Path = Path(__file__).resolve().parents[2]
FIXTURES_DIR: Path = REPO_ROOT / "tests" / "fixtures"
GOLDEN_PATH: Path = FIXTURES_DIR / "golden_baselines.json"
SPA_DIR: Path = REPO_ROOT / "src" / "cyelec" / "api" / "static" / "spa"

EAC_BANNED_REGEX: re.Pattern[str] = re.compile(
    r"πρίζ|Πρίζ|Θερμοχάρτης|Net-Meter|Net-Billing|CYS HD 384|PVS-S-1\.2|"
    r"Class A\b|HMY CLASS|\bAHK\b|EAC-MTR|TT-EARTH|FCU-AC|"
    r"Απαγωγός|Ισοδυναμικές Συνδ|Κιβώτιο Μετρητή"
)

E201_BUSBAR_LABELS: frozenset[str] = frozenset({"L1", "L2", "L3", "N", "PE"})

PASS_STAMP_RE: re.Pattern[str] = re.compile(r"\bPASS\b")
API_STRICT_CSP: str = "default-src 'none'; frame-ancestors 'none'"

_HEX_COLOUR_RE: re.Pattern[str] = re.compile(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")
_UTC_TIMESTAMP_RE: re.Pattern[str] = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
_CONFIG_SCRIPT_RE: re.Pattern[str] = re.compile(
    r'<script[^>]*id="cyelec-config"[^>]*type="application/json"[^>]*>(.*?)</script>',
    re.DOTALL,
)


def stage_file_via_api(
    client: TestClient,
    filename: str,
    payload: bytes,
    *,
    headers: Mapping[str, str] | None = None,
    chunk_size: int | None = None,
) -> str:
    """Stage binary payload via `/v1/uploads/init` + sequential `/chunk` PUT calls."""
    req_headers = dict(headers or {})
    init_resp = client.post(
        "/v1/uploads/init",
        headers=req_headers,
        json={
            "filename": filename,
            "size_bytes": len(payload),
            "content_type": "application/octet-stream",
        },
    )
    assert init_resp.status_code == 200, (
        f"Staged upload init failed ({init_resp.status_code}): {init_resp.text}"
    )
    init_data = init_resp.json()
    upload_id: str = init_data["upload_id"]
    step = chunk_size if chunk_size is not None else int(init_data["chunk_size_bytes"])
    assert step > 0, "chunk_size must be positive"

    offset = 0
    chunk_idx = 0
    last_body: dict[str, Any] = {}
    while offset < len(payload):
        piece = payload[offset : offset + step]
        put_headers = {**req_headers, "Content-Type": "application/octet-stream"}
        put_resp = client.put(
            f"/v1/uploads/{upload_id}/chunk",
            params={"chunk_index": chunk_idx},
            headers=put_headers,
            content=piece,
        )
        assert put_resp.status_code == 200, (
            f"Chunk {chunk_idx} failed ({put_resp.status_code}): {put_resp.text}"
        )
        last_body = put_resp.json()
        offset += len(piece)
        chunk_idx += 1

    assert last_body.get("bytes_received") == len(payload)
    assert last_body.get("complete") is True
    return upload_id


def build_minimal_house_dxf(
    path: Path,
    *,
    greek_labels: bool = False,
    floor_label: str = "GF",
) -> Path:
    """Create a valid clean R2018 DXF floorplan with 5 residential rooms, doors, walls & DB."""
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 4  # millimetres
    msp = doc.modelspace()

    for layer_name in ("A-ROOMS", "A-WALL", "A-DOOR", "A-TEXT", "E-DB"):
        if layer_name not in doc.layers:
            doc.layers.add(layer_name)

    labels = (
        {
            "living": f"ΣΑΛΟΝΙ {floor_label}",
            "kitchen": f"ΚΟΥΖΙΝΑ {floor_label}",
            "corridor": f"ΔΙΑΔΡΟΜΟΣ {floor_label}",
            "bedroom": f"ΥΠΝΟΔΩΜΑΤΙΟ {floor_label}",
            "bathroom": f"ΜΠΑΝΙΟ {floor_label}",
        }
        if greek_labels
        else {
            "living": f"LIVING ROOM {floor_label}",
            "kitchen": f"KITCHEN {floor_label}",
            "corridor": f"CORRIDOR {floor_label}",
            "bedroom": f"BEDROOM {floor_label}",
            "bathroom": f"BATHROOM {floor_label}",
        }
    )

    rooms_spec: list[tuple[str, float, float, float, float]] = [
        (labels["living"], 0.0, 0.0, 5000.0, 4500.0),
        (labels["kitchen"], 5000.0, 0.0, 9000.0, 4500.0),
        (labels["corridor"], 0.0, 4500.0, 9000.0, 6000.0),
        (labels["bedroom"], 0.0, 6000.0, 5000.0, 10000.0),
        (labels["bathroom"], 5000.0, 6000.0, 9000.0, 10000.0),
    ]

    for label, x0, y0, x1, y1 in rooms_spec:
        pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": "A-ROOMS"})
        for i in range(4):
            p_a = pts[i]
            p_b = pts[(i + 1) % 4]
            msp.add_line(p_a, p_b, dxfattribs={"layer": "A-WALL"})
        cx = (x0 + x1) / 2.0
        cy = (y0 + y1) / 2.0
        txt = msp.add_text(label, height=220.0, dxfattribs={"layer": "A-TEXT"})
        txt.dxf.insert = (cx - 600.0, cy)

    # Door swing arcs into corridor
    for dx, dy, start_ang, end_ang in (
        (2000.0, 4500.0, 0.0, 90.0),
        (6500.0, 4500.0, 0.0, 90.0),
        (2000.0, 6000.0, 270.0, 360.0),
        (6500.0, 6000.0, 270.0, 360.0),
    ):
        msp.add_arc(
            center=(dx, dy),
            radius=850.0,
            start_angle=start_ang,
            end_angle=end_ang,
            dxfattribs={"layer": "A-DOOR"},
        )

    db_txt = msp.add_text("DB1", height=220.0, dxfattribs={"layer": "E-DB"})
    db_txt.dxf.insert = (400.0, 5250.0)

    path.parent.mkdir(parents=True, exist_ok=True)
    doc.saveas(str(path))
    return path


def _append_ascii_lwpoly(lines: list[str], layer: str, pts: list[tuple[float, float]]) -> None:
    lines.extend(["0", "LWPOLYLINE", "8", layer, "90", str(len(pts)), "70", "1"])
    for x, y in pts:
        lines.extend(["10", f"{x:.1f}", "20", f"{y:.1f}"])


def _append_ascii_text(lines: list[str], layer: str, x: float, y: float, value: str) -> None:
    lines.extend(
        [
            "0",
            "TEXT",
            "8",
            layer,
            "10",
            f"{x:.1f}",
            "20",
            f"{y:.1f}",
            "30",
            "0.0",
            "40",
            "240.0",
            "1",
            value,
        ]
    )


def build_cp1253_greek_dxf(
    path: Path,
    *,
    corrupt_eof: bool = False,
    stray_newline: bool = False,
) -> Path:
    """Write a legacy AC1015 / ANSI_1253 ASCII DXF with genuine CP1253-encoded Greek labels."""
    lines: list[str] = [
        "0",
        "SECTION",
        "2",
        "HEADER",
        "9",
        "$ACADVER",
        "1",
        "AC1015",
        "9",
        "$DWGCODEPAGE",
        "3",
        "ANSI_1253",
        "9",
        "$INSUNITS",
        "70",
        "4",
        "0",
        "ENDSEC",
        "0",
        "SECTION",
        "2",
        "ENTITIES",
    ]

    rooms: list[tuple[str, float, float, float, float]] = [
        ("ΣΑΛΟΝΙ", 0.0, 0.0, 5200.0, 4600.0),
        ("ΚΟΥΖΙΝΑ", 5200.0, 0.0, 9200.0, 4600.0),
        ("ΥΠΝΟΔΩΜΑΤΙΟ", 0.0, 4600.0, 5200.0, 8800.0),
        ("ΜΠΑΝΙΟ", 5200.0, 4600.0, 9200.0, 8800.0),
    ]
    for label, x0, y0, x1, y1 in rooms:
        pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        _append_ascii_lwpoly(lines, "A-ROOMS", pts)
        for i in range(4):
            ax, ay = pts[i]
            bx, by = pts[(i + 1) % 4]
            lines.extend(
                [
                    "0",
                    "LINE",
                    "8",
                    "A-WALL",
                    "10",
                    f"{ax:.1f}",
                    "20",
                    f"{ay:.1f}",
                    "30",
                    "0.0",
                    "11",
                    f"{bx:.1f}",
                    "21",
                    f"{by:.1f}",
                    "31",
                    "0.0",
                ]
            )
        _append_ascii_text(lines, "A-TEXT", (x0 + x1) / 2.0, (y0 + y1) / 2.0, label)

    if stray_newline:
        _append_ascii_text(lines, "A-NOTE", 1000.0, -500.0, "ΣΗΜΕΙΩΣΗ\nΚΑΤΟΨΗΣ")

    _append_ascii_text(lines, "E-DB", 4800.0, 4300.0, "DB1")

    lines.extend(["0", "ENDSEC"])
    if not corrupt_eof:
        lines.extend(["0", "EOF"])

    raw_text = "\r\n".join(lines) + "\r\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw_text.encode("cp1253"))
    return path


def build_large_streaming_dxf(path: Path, *, target_bytes: int = 14_200_000) -> Path:
    """Create an ASCII DXF > 14 MB with valid rooms plus benign filler LINE entities."""
    header_lines: list[str] = [
        "0",
        "SECTION",
        "2",
        "HEADER",
        "9",
        "$ACADVER",
        "1",
        "AC1015",
        "9",
        "$INSUNITS",
        "70",
        "4",
        "0",
        "ENDSEC",
        "0",
        "SECTION",
        "2",
        "ENTITIES",
    ]
    rooms: list[tuple[str, float, float, float, float]] = [
        ("LIVING ROOM", 0.0, 0.0, 5000.0, 4500.0),
        ("KITCHEN", 5000.0, 0.0, 9000.0, 4500.0),
        ("BEDROOM", 0.0, 4500.0, 5000.0, 8500.0),
        ("BATHROOM", 5000.0, 4500.0, 9000.0, 8500.0),
    ]
    for label, x0, y0, x1, y1 in rooms:
        _append_ascii_lwpoly(header_lines, "A-ROOMS", [(x0, y0), (x1, y0), (x1, y1), (x0, y1)])
        _append_ascii_text(header_lines, "A-TEXT", (x0 + x1) / 2.0, (y0 + y1) / 2.0, label)
    _append_ascii_text(header_lines, "E-DB", 500.0, 4200.0, "DB1")

    header_bytes = ("\n".join(header_lines) + "\n").encode("ascii")
    footer_bytes = b"0\nENDSEC\n0\nEOF\n"
    filler_unit = (
        "0\nLINE\n8\nA-HATCH-FILL\n"
        "10\n200.0\n20\n200.0\n30\n0.0\n"
        "11\n260.0\n21\n260.0\n31\n0.0\n"
    ).encode("ascii")
    block = filler_unit * 256

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as fh:
        fh.write(header_bytes)
        written = len(header_bytes) + len(footer_bytes)
        while written < target_bytes:
            remaining = target_bytes - written
            if remaining >= len(block):
                fh.write(block)
                written += len(block)
            else:
                reps = math.ceil(remaining / len(filler_unit))
                fh.write(filler_unit * reps)
                written += len(filler_unit) * reps
        fh.write(footer_bytes)
    return path


def build_minimal_vector_pdf(path: Path, *, with_greek: bool = False) -> Path:
    """Create a clean vector architectural floorplan PDF with measurable rooms & labels."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if with_greek:
        from cyelec.render.pdf_export import export_svg_sheet_to_pdf

        # A3 landscape (420 x 297 mm) at 1:100 scale: 1 m = 10 mm
        rooms_mm = [
            ("ΣΑΛΟΝΙ", 60.0, 70.0, 55.0, 45.0),
            ("ΚΟΥΖΙΝΑ", 115.0, 70.0, 45.0, 45.0),
            ("ΔΙΑΔΡΟΜΟΣ", 60.0, 115.0, 100.0, 18.0),
            ("ΥΠΝΟΔΩΜΑΤΙΟ", 60.0, 133.0, 55.0, 42.0),
            ("ΜΠΑΝΙΟ", 115.0, 133.0, 45.0, 42.0),
        ]
        stroke_parts = [
            '<rect x="58" y="68" width="104" height="109"/>',
            '<rect x="60" y="70" width="100" height="105"/>',
        ]
        label_parts: list[str] = []
        for lbl, rx, ry, rw, rh in rooms_mm:
            stroke_parts.append(f'<rect x="{rx}" y="{ry}" width="{rw}" height="{rh}"/>')
            stroke_parts.append(
                f'<rect x="{rx + 1.2}" y="{ry + 1.2}" width="{rw - 2.4}" height="{rh - 2.4}"/>'
            )
            label_parts.append(
                f'<text x="{rx + rw * 0.5}" y="{ry + rh * 0.5}" text-anchor="middle">{lbl}</text>'
            )
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 420 297" '
            'data-paper-w-mm="420" data-paper-h-mm="297">'
            '<rect x="0" y="0" width="420" height="297" fill="#ffffff"/>'
            '<g stroke="#000000" stroke-width="0.6" fill="none">'
            + "".join(stroke_parts)
            + "</g>"
            '<g fill="#000000" font-family="DejaVu Sans, sans-serif" font-size="3.8">'
            + "".join(label_parts)
            + '<text x="60" y="192">GROUND FLOOR PLAN - SCALE 1:100</text>'
            + "</g></svg>"
        )
        svg_tmp = path.with_suffix(".src.svg")
        svg_tmp.write_text(svg, encoding="utf-8")
        try:
            out_pdf, flag = export_svg_sheet_to_pdf(
                svg_tmp,
                path,
                page_size="A3 landscape",
                add_text_halos=False,
            )
            assert out_pdf is not None and flag is None, f"Greek vector PDF build failed: {flag}"
        finally:
            svg_tmp.unlink(missing_ok=True)
        return path

    # Pure deterministic PDF 1.4 vector floorplan on A3 landscape (1190.55 x 841.89 pt)
    # At 1:50 scale: 1000 mm = 20 mm = 56.6929 pt (>= 48 CAD vector segments).
    pt_per_m = 72.0 / 25.4 * 20.0
    ox, oy = 180.0, 150.0
    rooms: list[tuple[str, float, float, float, float]] = [
        ("LIVING ROOM", 0.0, 0.0, 5.5, 4.2),
        ("KITCHEN", 5.5, 0.0, 4.5, 4.2),
        ("CORRIDOR", 0.0, 4.2, 10.0, 1.6),
        ("BEDROOM", 0.0, 5.8, 5.5, 3.8),
        ("BATHROOM", 5.5, 5.8, 4.5, 3.8),
    ]
    ops: list[str] = ["1.4 w", "0 0 0 RG", "0 0 0 rg"]
    # Outer exterior wall perimeter + inner cavity face
    ext_w = 10.0 * pt_per_m
    ext_h = 9.6 * pt_per_m
    wall_t = 0.20 * pt_per_m
    ops.append(
        f"{ox - wall_t:.2f} {oy - wall_t:.2f} "
        f"{ext_w + 2 * wall_t:.2f} {ext_h + 2 * wall_t:.2f} re S"
    )
    ops.append(f"{ox:.2f} {oy:.2f} {ext_w:.2f} {ext_h:.2f} re S")
    # Individual room boundaries drawn as explicit line segments (double-wall thickness)
    inset = 0.08 * pt_per_m
    for label, rx, ry, rw, rh in rooms:
        x0 = ox + rx * pt_per_m
        y0 = oy + ry * pt_per_m
        w = rw * pt_per_m
        h = rh * pt_per_m
        ops.append(f"{x0:.2f} {y0:.2f} m {x0 + w:.2f} {y0:.2f} l S")
        ops.append(f"{x0 + w:.2f} {y0:.2f} m {x0 + w:.2f} {y0 + h:.2f} l S")
        ops.append(f"{x0 + w:.2f} {y0 + h:.2f} m {x0:.2f} {y0 + h:.2f} l S")
        ops.append(f"{x0:.2f} {y0 + h:.2f} m {x0:.2f} {y0:.2f} l S")
        ix, iy, iw, ih = x0 + inset, y0 + inset, w - 2 * inset, h - 2 * inset
        ops.append(f"{ix:.2f} {iy:.2f} m {ix + iw:.2f} {iy:.2f} l S")
        ops.append(f"{ix + iw:.2f} {iy:.2f} m {ix + iw:.2f} {iy + ih:.2f} l S")
        ops.append(f"{ix + iw:.2f} {iy + ih:.2f} m {ix:.2f} {iy + ih:.2f} l S")
        ops.append(f"{ix:.2f} {iy + ih:.2f} m {ix:.2f} {iy:.2f} l S")
        tx = x0 + w * 0.28
        ty = y0 + h * 0.5
        ops.append(f"BT /F1 11 Tf {tx:.2f} {ty:.2f} Td ({label}) Tj ET")
    ops.append(f"BT /F1 10 Tf {ox:.2f} {oy - 42.0:.2f} Td (GROUND FLOOR PLAN SCALE 1:50) Tj ET")
    ops.append(f"BT /F1 9 Tf {ox + 15.0:.2f} {oy + 4.9 * pt_per_m:.2f} Td (DB1) Tj ET")
    stream_bytes = ("\n".join(ops) + "\n").encode("latin-1")

    objs: list[bytes] = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 1190.55 841.89] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
        ),
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        (
            f"5 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"endstream\nendobj\n"
        ),
    ]

    buf = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for obj in objs:
        offsets.append(len(buf))
        buf.extend(obj)
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objs) + 1}\n".encode("ascii"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        (
            f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode("ascii")
    )
    path.write_bytes(bytes(buf))
    return path


def build_stress_48_room_4storey_model() -> BuildingModel:
    """Independently build a 4-storey x 12-room (48 rooms, 720 m2) commercial office model."""
    floors = ("GF", "1F", "2F", "3F")
    rooms: list[Room] = []
    doors: list[DoorOpening] = []
    windows: list[WindowOpening] = []
    sub_boards: list[SubBoardSpec] = []

    south_types: tuple[RoomType, ...] = (
        RoomType.OPEN_OFFICE,
        RoomType.OPEN_OFFICE,
        RoomType.OPEN_OFFICE,
        RoomType.MEETING_ROOM,
        RoomType.KITCHEN,
        RoomType.UTILITY,
    )

    for f_idx, flr in enumerate(floors):
        x_off = f_idx * 24_000.0
        sub_boards.append(
            SubBoardSpec(
                board_id=f"DB-{flr}",
                floor=flr,
                parent_board_id="MDB",
                location_mm=Point2D(x_mm=x_off + 400.0, y_mm=4_500.0),
                submain_length_m=6.0 + f_idx * 4.5,
                is_three_phase=True,
            )
        )

        # Central corridor: 18 m x 2 m = 36 m2
        corr_id = f"R-{flr}-CORR"
        rooms.append(
            Room(
                id=corr_id,
                raw_label=f"CORRIDOR {flr}",
                normalized_type=RoomType.CORRIDOR,
                floor=flr,
                polygon_mm=[
                    Point2D(x_mm=x_off, y_mm=4_000.0),
                    Point2D(x_mm=x_off + 18_000.0, y_mm=4_000.0),
                    Point2D(x_mm=x_off + 18_000.0, y_mm=6_000.0),
                    Point2D(x_mm=x_off, y_mm=6_000.0),
                ],
                area_m2=36.0,
                ceiling_height_mm=2_900.0,
            )
        )
        doors.append(
            DoorOpening(
                id=f"D-{flr}-CORR",
                room_id=corr_id,
                hinge=Point2D(x_mm=x_off, y_mm=4_550.0),
                width_mm=1_000.0,
                angle_deg=0.0,
            )
        )

        # 6 south rooms: 3 m x 4 m = 12 m2 each (72 m2)
        for idx, rtype in enumerate(south_types):
            rx0 = x_off + idx * 3_000.0
            rx1 = rx0 + 3_000.0
            rid = f"R-{flr}-S{idx + 1}"
            rooms.append(
                Room(
                    id=rid,
                    raw_label=f"{rtype.value.upper()} {flr}-S{idx + 1}",
                    normalized_type=rtype,
                    floor=flr,
                    polygon_mm=[
                        Point2D(x_mm=rx0, y_mm=0.0),
                        Point2D(x_mm=rx1, y_mm=0.0),
                        Point2D(x_mm=rx1, y_mm=4_000.0),
                        Point2D(x_mm=rx0, y_mm=4_000.0),
                    ],
                    area_m2=12.0,
                    ceiling_height_mm=2_900.0,
                    is_wet_room=rtype is RoomType.UTILITY,
                )
            )
            doors.append(
                DoorOpening(
                    id=f"D-{flr}-S{idx + 1}",
                    room_id=rid,
                    hinge=Point2D(x_mm=rx0 + 1_050.0, y_mm=4_000.0),
                    width_mm=900.0,
                    angle_deg=270.0,
                )
            )
            windows.append(
                WindowOpening(
                    id=f"W-{flr}-S{idx + 1}",
                    room_id=rid,
                    start=Point2D(x_mm=rx0 + 700.0, y_mm=0.0),
                    end=Point2D(x_mm=rx1 - 700.0, y_mm=0.0),
                )
            )

        # 5 north rooms: 3.6 m x 4 m = 14.4 m2 each (72 m2)
        north_types: tuple[RoomType, ...] = (
            RoomType.OPEN_OFFICE,
            RoomType.OPEN_OFFICE,
            RoomType.OPEN_OFFICE,
            RoomType.SERVER_ROOM if flr == "GF" else RoomType.OPEN_OFFICE,
            RoomType.WC,
        )
        for idx, rtype in enumerate(north_types):
            rx0 = x_off + idx * 3_600.0
            rx1 = rx0 + 3_600.0
            rid = f"R-{flr}-N{idx + 1}"
            rooms.append(
                Room(
                    id=rid,
                    raw_label=f"{rtype.value.upper()} {flr}-N{idx + 1}",
                    normalized_type=rtype,
                    floor=flr,
                    polygon_mm=[
                        Point2D(x_mm=rx0, y_mm=6_000.0),
                        Point2D(x_mm=rx1, y_mm=6_000.0),
                        Point2D(x_mm=rx1, y_mm=10_000.0),
                        Point2D(x_mm=rx0, y_mm=10_000.0),
                    ],
                    area_m2=14.4,
                    ceiling_height_mm=2_900.0,
                    is_wet_room=rtype is RoomType.WC,
                )
            )
            doors.append(
                DoorOpening(
                    id=f"D-{flr}-N{idx + 1}",
                    room_id=rid,
                    hinge=Point2D(x_mm=rx0 + 1_350.0, y_mm=6_000.0),
                    width_mm=900.0,
                    angle_deg=90.0,
                )
            )
            windows.append(
                WindowOpening(
                    id=f"W-{flr}-N{idx + 1}",
                    room_id=rid,
                    start=Point2D(x_mm=rx0 + 900.0, y_mm=10_000.0),
                    end=Point2D(x_mm=rx1 - 900.0, y_mm=10_000.0),
                )
            )

    return BuildingModel(
        project_name="Stress 48-Room 4-Storey Office",
        building_type=BuildingType.OFFICE,
        total_floor_area_m2=720.0,
        rooms=rooms,
        walls=[],
        doors=doors,
        windows=windows,
        db_anchor=DistributionBoardAnchor(
            id="MDB",
            location_mm=Point2D(x_mm=400.0, y_mm=5_000.0),
        ),
        sub_boards=sub_boards,
    )


def device_floor_map(result: Phase2DesignResult) -> dict[str, str]:
    """Map each PlacedDevice.device_id to its room's floor label."""
    room_floor = {room.id: room.floor for room in result.design.building.rooms}
    return {dev.device_id: room_floor.get(dev.room_id, "GF") for dev in result.spatial.devices}


def count_stacked_devices_lt_mm(result: Phase2DesignResult, threshold_mm: float = 100.0) -> int:
    """Count pairs of distinct placed devices on the same floor closer than `threshold_mm`."""
    floor_lookup = device_floor_map(result)
    by_floor: dict[str, list[tuple[float, float]]] = {}
    for dev in result.spatial.devices:
        flr = floor_lookup[dev.device_id]
        by_floor.setdefault(flr, []).append((dev.location_mm.x_mm, dev.location_mm.y_mm))

    thresh_sq = threshold_mm * threshold_mm
    stacked = 0
    for coords in by_floor.values():
        n = len(coords)
        for i in range(n):
            xi, yi = coords[i]
            for j in range(i + 1, n):
                dx = xi - coords[j][0]
                dy = yi - coords[j][1]
                if dx * dx + dy * dy < thresh_sq:
                    stacked += 1
    return stacked


def load_spa_manifest_bundle(client: TestClient, path: str = "/") -> dict[str, Any]:
    """Fetch HTML route plus every JS, CSS, and WASM asset referenced by `.vite/manifest.json`."""
    html_resp = client.get(path)
    assert html_resp.status_code == 200, f"GET {path} returned {html_resp.status_code}"
    html = html_resp.text

    cfg_match = _CONFIG_SCRIPT_RE.search(html)
    assert cfg_match is not None, f"Missing #cyelec-config script tag on {path}"
    raw_cfg = cfg_match.group(1).replace(r"<\/", "</")
    config = json.loads(raw_cfg)

    manifest_path = SPA_DIR / ".vite" / "manifest.json"
    assert manifest_path.is_file(), f"Missing Vite manifest at {manifest_path}"
    manifest: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))

    js_paths: set[str] = set()
    css_paths: set[str] = set()
    wasm_paths: set[str] = set()

    for entry in manifest.values():
        if not isinstance(entry, dict):
            continue
        file_rel = entry.get("file")
        if isinstance(file_rel, str):
            if file_rel.endswith(".js"):
                js_paths.add(file_rel)
            elif file_rel.endswith(".css"):
                css_paths.add(file_rel)
            elif file_rel.endswith(".wasm"):
                wasm_paths.add(file_rel)
        for css_rel in entry.get("css", []) or []:
            if isinstance(css_rel, str):
                css_paths.add(css_rel)
        for asset_rel in entry.get("assets", []) or []:
            if isinstance(asset_rel, str) and asset_rel.endswith(".wasm"):
                wasm_paths.add(asset_rel)

    # Also include any .wasm emitted into app-assets/ even if referenced via new URL(...)
    assets_dir = SPA_DIR / "app-assets"
    if assets_dir.is_dir():
        for wasm_file in sorted(assets_dir.rglob("*.wasm")):
            wasm_paths.add(wasm_file.relative_to(SPA_DIR).as_posix())

    js_chunks: dict[str, str] = {}
    for rel in sorted(js_paths):
        r = client.get("/" + rel.lstrip("/"))
        assert r.status_code == 200, f"JS asset /{rel} failed: {r.status_code}"
        js_chunks[rel] = r.text

    css_chunks: dict[str, str] = {}
    for rel in sorted(css_paths):
        r = client.get("/" + rel.lstrip("/"))
        assert r.status_code == 200, f"CSS asset /{rel} failed: {r.status_code}"
        css_chunks[rel] = r.text

    wasm_assets: dict[str, tuple[str, bytes]] = {}
    for rel in sorted(wasm_paths):
        r = client.get("/" + rel.lstrip("/"))
        assert r.status_code == 200, f"WASM asset /{rel} failed: {r.status_code}"
        wasm_assets[rel] = (r.headers.get("content-type", ""), r.content)

    return {
        "html": html,
        "headers": dict(html_resp.headers),
        "config": config,
        "manifest": manifest,
        "js_chunks": js_chunks,
        "all_js": "\n".join(js_chunks.values()),
        "css_chunks": css_chunks,
        "all_css": "\n".join(css_chunks.values()),
        "wasm_assets": wasm_assets,
    }


def count_central_dark_pixels(
    pdf_bytes_or_path: bytes | Path,
    *,
    page_index: int = 0,
    threshold: int = 90,
    scale: float = 2.0,
) -> int:
    """Render a PDF page via pypdfium2 and count dark pixels inside the central viewport."""
    raw = (
        pdf_bytes_or_path.read_bytes()
        if isinstance(pdf_bytes_or_path, Path)
        else pdf_bytes_or_path
    )
    doc = pdfium.PdfDocument(raw)
    try:
        img = doc[page_index].render(scale=scale).to_pil().convert("L")
        w, h = img.size
        crop = img.crop((int(w * 0.12), int(h * 0.18), int(w * 0.68), int(h * 0.85)))
        pixels = (
            crop.get_flattened_data()
            if hasattr(crop, "get_flattened_data")
            else crop.getdata()
        )
        return sum(1 for px in pixels if px < threshold)
    finally:
        doc.close()


def inspect_pdf_metrics(pdf_bytes_or_path: bytes | Path) -> dict[str, Any]:
    """Inspect page count, ISO page dims (mm), extracted text, form type & dark-pixel counter."""
    raw = (
        pdf_bytes_or_path.read_bytes()
        if isinstance(pdf_bytes_or_path, Path)
        else pdf_bytes_or_path
    )
    assert raw.startswith(b"%PDF-"), "Payload does not start with %PDF- header"
    doc = pdfium.PdfDocument(raw)
    try:
        page_count = len(doc)
        page_dims_mm: list[tuple[float, float]] = []
        text_parts: list[str] = []
        for idx in range(page_count):
            page = doc[idx]
            w_pt, h_pt = page.get_size()
            page_dims_mm.append((round(w_pt * 25.4 / 72.0, 2), round(h_pt * 25.4 / 72.0, 2)))
            tp = page.get_textpage()
            text_parts.append(tp.get_text_range())
        form_type = int(doc.get_formtype())
    finally:
        doc.close()

    def _dark_pixels(page_index: int = 0, threshold: int = 90) -> int:
        return count_central_dark_pixels(raw, page_index=page_index, threshold=threshold)

    return {
        "page_count": page_count,
        "page_dims_mm": page_dims_mm,
        "text_all": "\n".join(text_parts),
        "form_type": form_type,
        "count_central_dark_pixels": _dark_pixels,
    }


def assert_no_pass_or_egkrito_stamps(text: str, label: str) -> None:
    """Assert printable drawings and statutory forms contain no PASS or ΕΓΚΡΙΤΟ stamps."""
    assert PASS_STAMP_RE.search(text) is None, f"Forbidden 'PASS' stamp found in {label}"
    assert "ΕΓΚΡΙΤΟ" not in text, f"Forbidden 'ΕΓΚΡΙΤΟ' stamp found in {label}"


def normalize_svg_utc_timestamps(svg: str) -> str:
    """Replace per-second ISO-8601 UTC timestamps in SVG markup with `<UTC>`."""
    return _UTC_TIMESTAMP_RE.sub("<UTC>", svg)


def angular_diff_deg(a: float, b: float) -> float:
    """Return shortest unsigned circular angular difference in degrees `[0, 180]`."""
    d = abs((a - b) % 360.0)
    return min(d, 360.0 - d)


def _xml_local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def assert_svg_well_formed(svg: str) -> ET.Element:
    """Parse SVG as strict XML and assert the root local tag is `svg`."""
    assert isinstance(svg, str) and svg.strip(), "SVG content is empty"
    root = ET.fromstring(svg)
    assert _xml_local_tag(root.tag) == "svg", f"Unexpected XML root tag: {root.tag!r}"
    return root


def count_heatmap_rects(svg: str) -> int:
    """Count unique `<rect>` elements inside `<g class="lux-heatmap">` groups."""
    root = assert_svg_well_formed(svg)
    seen: set[int] = set()
    for elem in root.iter():
        if _xml_local_tag(elem.tag) == "g":
            cls = elem.attrib.get("class", "").split()
            if "lux-heatmap" in cls:
                for child in elem.iter():
                    if _xml_local_tag(child.tag) == "rect":
                        seen.add(id(child))
    return len(seen)


def extract_svg_colours(svg: str) -> set[str]:
    """Extract normalized lowercase 6-digit hex colours referenced inside an SVG string."""
    colours: set[str] = set()
    for match in _HEX_COLOUR_RE.finditer(svg):
        token = match.group(1).lower()
        if len(token) == 3:
            token = "".join(ch * 2 for ch in token)
        colours.add(f"#{token}")
    return colours


def is_non_greyscale_hex(hex_colour: str) -> bool:
    """Return True when a `#rrggbb` hex colour has distinct RGB channels (not greyscale)."""
    raw = hex_colour.lstrip("#")
    if len(raw) != 6:
        return False
    r, g, b = int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)
    return max(r, g, b) - min(r, g, b) >= 16


def check_dxf_zero_audit_errors(dxf_path: Path) -> int:
    """Open a DXF via ezdxf, run audit(), and return error count (expected 0)."""
    doc = ezdxf.readfile(str(dxf_path))
    auditor = doc.audit()
    return len(auditor.errors)


def assert_owasp_headers(
    headers: Mapping[str, str],
    *,
    expect_https: bool = False,
    expect_api_csp: bool = False,
) -> None:
    """Verify baseline OWASP security headers on HTTP responses."""
    lower = {k.lower(): v for k, v in headers.items()}
    assert lower.get("x-content-type-options") == "nosniff"
    assert lower.get("x-frame-options") == "DENY"
    assert lower.get("referrer-policy") == "no-referrer"
    assert lower.get("permissions-policy") == (
        "camera=(), microphone=(), geolocation=(), payment=()"
    )
    assert lower.get("x-request-id"), "Missing X-Request-ID header"
    assert lower.get("content-security-policy"), "Missing Content-Security-Policy header"
    if expect_api_csp:
        assert lower["content-security-policy"] == API_STRICT_CSP
    if expect_https:
        assert lower.get("strict-transport-security") == "max-age=31536000; includeSubDomains"


class _FakeSnapshot:
    def __init__(self, ref: _FakeDocRef, data: dict[str, Any] | None) -> None:
        self.reference = ref
        self.id = ref.id
        self._data = copy.deepcopy(data) if data is not None else None

    @property
    def exists(self) -> bool:
        return self._data is not None

    def to_dict(self) -> dict[str, Any] | None:
        return copy.deepcopy(self._data)


class _FakeDocRef:
    def __init__(self, db: _FakeFirestoreClient, path: str) -> None:
        self._db = db
        self.path = path
        self.id = path.rsplit("/", 1)[-1]

    def collection(self, name: str) -> _FakeCollectionRef:
        return _FakeCollectionRef(self._db, f"{self.path}/{name}")

    def get(self) -> _FakeSnapshot:
        self._db.get_calls += 1
        return _FakeSnapshot(self, self._db.docs.get(self.path))

    def set(self, data: dict[str, Any], *, merge: bool = False) -> None:
        if merge and self.path in self._db.docs:
            merged = copy.deepcopy(self._db.docs[self.path])
            merged.update(copy.deepcopy(data))
            self._db.docs[self.path] = merged
        else:
            self._db.docs[self.path] = copy.deepcopy(data)

    def delete(self) -> None:
        self._db.docs.pop(self.path, None)


class _FakeQuery:
    def __init__(self, col: _FakeCollectionRef, field: str, op: str, value: Any) -> None:
        self._col = col
        self._field = field
        self._op = op
        self._value = value

    def stream(self) -> list[_FakeSnapshot]:
        out: list[_FakeSnapshot] = []
        for snap in self._col.stream():
            data = snap.to_dict() or {}
            if self._op == "==" and data.get(self._field) == self._value:
                out.append(snap)
        return out


class _FakeCollectionRef:
    """Minimal Firestore collection fake intentionally omitting order_by/limit."""

    def __init__(self, db: _FakeFirestoreClient, path: str) -> None:
        self._db = db
        self.path = path

    def document(self, doc_id: str) -> _FakeDocRef:
        return _FakeDocRef(self._db, f"{self.path}/{doc_id}")

    def where(self, field: str, op: str, value: Any) -> _FakeQuery:
        return _FakeQuery(self, field, op, value)

    def stream(self) -> list[_FakeSnapshot]:
        prefix = f"{self.path}/"
        snaps: list[_FakeSnapshot] = []
        for key, val in sorted(self._db.docs.items()):
            if key.startswith(prefix) and "/" not in key[len(prefix) :]:
                self._db.get_calls += 1
                snaps.append(_FakeSnapshot(_FakeDocRef(self._db, key), val))
        return snaps


class _FakeBatch:
    def __init__(self) -> None:
        self._ops: list[tuple[str, _FakeDocRef, dict[str, Any] | None, bool]] = []

    def set(self, ref: _FakeDocRef, data: dict[str, Any], *, merge: bool = False) -> None:
        self._ops.append(("set", ref, data, merge))

    def delete(self, ref: _FakeDocRef) -> None:
        self._ops.append(("delete", ref, None, False))

    def commit(self) -> None:
        for op, ref, data, merge in self._ops:
            if op == "delete":
                ref.delete()
            elif data is not None:
                ref.set(data, merge=merge)
        self._ops.clear()


class _FakeFirestoreClient:
    def __init__(self) -> None:
        self.docs: dict[str, dict[str, Any]] = {}
        self.get_calls: int = 0

    def collection(self, name: str) -> _FakeCollectionRef:
        return _FakeCollectionRef(self, name)

    def batch(self) -> _FakeBatch:
        return _FakeBatch()


class _CountingGzipBlobStore:
    """In-memory BlobStoreProtocol measuring exact gzip blob RPC counts."""

    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}
        self.get_calls: int = 0
        self.put_calls: int = 0
        self.delete_calls: int = 0
        self.delete_prefix_calls: int = 0

    def put_gzip_json(self, path: str, json_text: str) -> None:
        self.put_calls += 1
        self.blobs[path] = gzip.compress(json_text.encode("utf-8"), compresslevel=2)

    def get_gzip_json(self, path: str) -> str | None:
        self.get_calls += 1
        raw = self.blobs.get(path)
        if raw is None:
            return None
        return gzip.decompress(raw).decode("utf-8")

    def delete_blob(self, path: str) -> None:
        self.delete_calls += 1
        self.blobs.pop(path, None)

    def delete_prefix(self, prefix: str) -> int:
        self.delete_prefix_calls += 1
        keys = [k for k in self.blobs if k.startswith(prefix)]
        for key in keys:
            del self.blobs[key]
        return len(keys)


def make_fake_firestore_and_blob() -> tuple[_FakeFirestoreClient, _CountingGzipBlobStore]:
    """Create offline Firestore + call-counting gzip BlobStore fakes for DI store tests."""
    return _FakeFirestoreClient(), _CountingGzipBlobStore()


def compute_overrides_parity_digest(result: Phase2DesignResult) -> dict[str, Any]:
    """Extract canonical digest comparing cold vs warm incremental DesignOverrides solves."""
    design = result.design
    spatial = result.spatial
    return {
        "earthing_system": str(design.earthing_system),
        "supply_tier": design.eac_compliance.recommended_supply_tier,
        "main_breaker_a": design.eac_compliance.recommended_main_breaker_a,
        "bathroom_exclusion_m": design.eac_compliance.bathroom_socket_exclusion_m,
        "diversified_kva": round(design.eac_compliance.total_diversified_kva, 4),
        "connected_kva": round(design.eac_compliance.total_connected_kva, 4),
        "total_conduit_m": round(spatial.total_conduit_m, 4),
        "imbalance_pct": (
            round(design.phase_balance.imbalance_pct, 4)
            if design.phase_balance is not None
            else None
        ),
        "boq_pricing_mode": design.boq.pricing_mode if design.boq else None,
        "boq_subtotal_eur": round(design.boq.subtotal_eur, 2) if design.boq else None,
        "boq_grand_total_eur": round(design.boq.grand_total_eur, 2) if design.boq else None,
        "circuits": [
            (
                c.spec.circuit_id,
                c.spec.board_id,
                str(c.phase),
                c.breaker_in_a,
                str(c.breaker_curve),
                c.cable_mm2,
                c.cpc_mm2,
                round(c.spec.length_m, 3),
                round(c.voltage_drop_pct, 3),
                c.overall_pass,
            )
            for c in design.circuits
        ],
        "devices": [
            (
                d.device_id,
                d.room_id,
                str(d.device_type),
                round(d.location_mm.x_mm, 2),
                round(d.location_mm.y_mm, 2),
                round(d.wall_angle_deg, 2),
                d.rotation_is_manual,
                d.circuit_id,
            )
            for d in spatial.devices
        ],
        "routed_lengths": [
            (rc.circuit_id, round(rc.total_routed_length_m, 3)) for rc in spatial.routed_circuits
        ],
        "spatial_flags": [(f.code, str(f.severity), f.category, f.message) for f in spatial.flags],
        "review_flags": [
            (f.code, str(f.severity), f.category, f.message) for f in design.review_flags
        ],
    }
