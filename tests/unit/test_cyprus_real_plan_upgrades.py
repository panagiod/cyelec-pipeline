"""Synthetic MIT-original regression tests for Cyprus & BS 7671 real-plan ingestion upgrades.

Covers:
1. PDFium page rotation (0/90/180/270) coordinate projection & word extraction.
2. Greek micro-sign / Latin homoglyph normalization & Cyprus/BS 7671 room classification.
3. Multi-page PDF preflight exclusion of MEP/drainage/schedule/roof/datum/prose sheets.
4. Cyprus vector architectural recovery (`pdf_arch_recovery.py`): cut-wall pen tiering,
   exact 0°/90° glazing opening bridges, exterior tiled veranda recovery + multi-veranda
   leader resolution, appliance markers (Ψ/Φ/ΠΛ/W.M./D.W.), brochure schedule filtering &
   unscaled brochure scale calibration.
5. Cyprus 45° partially-open door leaf detection with swing-arc corroboration.
6. Flattened PDF polyline arc inference for WC bowls/bathtubs & notch-safe fixture capture.
7. 2D ceramic floor-tile anti-stairwell guards in vector (`arch_room_geometry.py`) and
   scanned raster (`blueprint_cv.py`), plus skewed titleblock detection.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pypdfium2 as pdfium
from shapely.geometry import Polygon, box
from shapely.prepared import prep

from cyelec.ingest.arch_room_geometry import _extract_stair_flight_boxes
from cyelec.ingest.arch_symbols import (
    _fit_circle_3pts,
    _infer_polyline_arcs_from_segs,
    detect_room_vector_signs,
)
from cyelec.ingest.blueprint_cv import _has_periodic_stair_treads, detect_drawing_bounds
from cyelec.ingest.pdf_arch_recovery import (
    attach_appliance_markers_to_rooms,
    extract_cyprus_appliance_markers,
    extract_glazing_opening_bridges,
    filter_brochure_schedule_tables,
    find_cut_wall_pen_tiers,
    recover_tiled_verandas,
    resolve_veranda_leader_labels,
    score_unscaled_brochure_candidate,
)
from cyelec.ingest.pdf_openings import _is_door_leaf_angle, extract_pdf_doors_and_windows
from cyelec.ingest.pdf_pdfium_extract import (
    _PageCoordBox,
    _pdf_xy_to_display,
    extract_pdfium_page_segments_and_images,
    extract_pdfium_words,
)
from cyelec.ingest.pdf_preflight import _classify_page_role, inspect_pdf_document
from cyelec.ingest.room_classifier import classify_room_label
from cyelec.models.building import Point2D, Room, RoomType
from cyelec.standards_loader import load_standards, normalize_label


def _make_minimal_pdf(
    path: Path,
    *,
    width: float = 595.0,
    height: float = 842.0,
    rotate: int = 0,
    content_stream: str = "",
) -> Path:
    """Create a minimal valid single-page PDF with optional /Rotate and vector/text stream."""
    stream_bytes = content_stream.encode("latin-1")
    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            f"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width:.1f} {height:.1f}] "
            f"/Rotate {rotate} /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
        ).encode("latin-1"),
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        (
            f"5 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("latin-1")
            + stream_bytes
            + b"\nendstream\nendobj\n"
        ),
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    out.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "latin-1"
        )
    )
    path.write_bytes(bytes(out))
    return path


# ---------------------------------------------------------------------------
# 1. PDFium rotation projection (0 / 90 / 180 / 270)
# ---------------------------------------------------------------------------


def test_pdf_xy_to_display_all_four_rotations() -> None:
    """Verify exact MediaBox-to-display projection for /Rotate 0, 90, 180, and 270."""
    # Unrotated portrait A4 MediaBox with non-zero origin offset (10, 20)
    c0 = _PageCoordBox(10.0, 20.0, 600.0, 800.0, 0, 600.0, 800.0)
    assert _pdf_xy_to_display(110.0, 220.0, c0) == (100.0, 600.0)

    c90 = _PageCoordBox(10.0, 20.0, 600.0, 800.0, 90, 800.0, 600.0)
    assert _pdf_xy_to_display(110.0, 220.0, c90) == (200.0, 100.0)

    c180 = _PageCoordBox(10.0, 20.0, 600.0, 800.0, 180, 600.0, 800.0)
    assert _pdf_xy_to_display(110.0, 220.0, c180) == (500.0, 200.0)

    c270 = _PageCoordBox(10.0, 20.0, 600.0, 800.0, 270, 800.0, 600.0)
    assert _pdf_xy_to_display(110.0, 220.0, c270) == (600.0, 500.0)


def test_pdfium_extract_rotated_pages_upright_coords(tmp_path: Path) -> None:
    """Synthetic PDFs with /Rotate 90, 180, 270 produce positive upright segments & intact words."""
    stream = (
        "1.2 w 100 100 m 300 100 l 300 250 l 100 250 l h S\n"
        "BT /F1 12 Tf 140 160 Td (BEDROOM) Tj ET\n"
    )
    for rot in (0, 90, 180, 270):
        pdf_path = _make_minimal_pdf(
            tmp_path / f"rot_{rot}.pdf",
            width=600.0,
            height=800.0,
            rotate=rot,
            content_stream=stream,
        )
        doc = pdfium.PdfDocument(str(pdf_path))
        try:
            pg = doc[0]
            w_disp, h_disp = pg.get_size()
            segs, _img_cnt, _img_cov = extract_pdfium_page_segments_and_images(pg)
            words = extract_pdfium_words(pg)
        finally:
            doc.close()
        assert len(segs) == 4
        for (x0, y0), (x1, y1), lw in segs:
            assert 0.0 <= x0 <= w_disp + 1.0 and 0.0 <= x1 <= w_disp + 1.0
            assert 0.0 <= y0 <= h_disp + 1.0 and 0.0 <= y1 <= h_disp + 1.0
            assert lw >= 1.0
        assert any("BEDROOM" in str(w["text"]).upper() for w in words)


# ---------------------------------------------------------------------------
# 2. Greek homoglyphs & Cyprus / BS 7671 room classification
# ---------------------------------------------------------------------------


def test_greek_homoglyph_normalization_and_cyprus_room_aliases() -> None:
    """Fix Latin/micro-sign homoglyphs in Greek CAD labels without altering pure Latin labels."""
    # Latin 'o' mixed inside Greek word (seen in MOEC AutoCAD PDFs)
    assert normalize_label("υπνοδωμάτιo 1") == "υπνοδωματιο 1"
    # Micro sign U+00B5 in place of Greek mu
    assert normalize_label("\u00b5πάνιο") == "μπανιο"
    # Pure Latin label must NOT be rewritten to Greek
    assert normalize_label("ROOM 101") == "room 101"

    std = load_standards()
    assert classify_room_label("υπνοδωμάτιo 1", std.room_templates).normalized_type == (
        RoomType.MASTER_BEDROOM
    )
    assert classify_room_label("υπνοδωμάτιo 2", std.room_templates).normalized_type == (
        RoomType.BEDROOM
    )
    assert classify_room_label("\u00b5πάνιο", std.room_templates).normalized_type == (
        RoomType.BATHROOM
    )
    assert classify_room_label("FAMILY HALL / LOBBY", std.room_templates).normalized_type == (
        RoomType.LIVING_ROOM
    )
    assert classify_room_label("M.BEDROOM", std.room_templates).normalized_type == (
        RoomType.MASTER_BEDROOM
    )
    for v_lbl in ("ΒΕΡΑΝΤΑ ΑΚΑΛΥΠΤΗ", "ΚΑΛΥΜΕΝΗ ΒΕΡΑΝΤΑ", "ΒΕΡΑΝΤΑ ΚΑΛΥΜΜΕΝΗ"):
        assert classify_room_label(v_lbl, std.room_templates).normalized_type == RoomType.VERANDA


# ---------------------------------------------------------------------------
# 3. Multi-page PDF preflight role filtering
# ---------------------------------------------------------------------------


def test_preflight_role_rejects_mep_schedules_roof_and_elevation_datums() -> None:
    """Ensure MEP/drainage/schedule/roof/exam pages are excluded from architectural floor plans."""

    def _words(text: str) -> list[dict[str, object]]:
        return [{"text": tok} for tok in text.split()]

    _hint, role, _fl = _classify_page_role(
        _words("GROUND FLOOR DRAINAGE LAYOUT MANHOLE SEWER BEDROOM KITCHEN"),
        page_no=1,
    )
    assert role != "floor_plan"

    _hint, role, _fl = _classify_page_role(
        _words("SCHEDULE OF DOORS SCHEDULE OF WINDOWS FINISHES LEGEND"),
        page_no=2,
    )
    assert role != "floor_plan"

    _hint, role, _fl = _classify_page_role(
        _words("ROOF FLOOR PLAN SOLAR PANEL TANK"),
        page_no=3,
    )
    assert role != "floor_plan"

    _hint, role, _fl = _classify_page_role(
        _words("ΕΞΕΤΑΣΕΙΣ ΘΕΜΑ 1 ΝΑ ΣΧΕΔΙΑΣΕΤΕ ΤΗΝ ΗΛΕΚΤΡΟΛΟΓΙΚΗ ΕΓΚΑΤΑΣΤΑΣΗ ΥΠΝΟΔΩΜΑΤΙΟ"),
        page_no=1,
    )
    assert role != "floor_plan"

    # Ground-floor architectural plan carrying a "FIRST FLOOR LEVEL +3.20" elevation datum
    _hint, role, fl = _classify_page_role(
        _words("GROUND FLOOR PLAN FIRST FLOOR LEVEL KITCHEN BEDROOM BATHROOM LIVING"),
        page_no=1,
    )
    assert role == "floor_plan"
    assert fl == "GF"


def test_preflight_inspect_single_floor_vector_pdf(tmp_path: Path) -> None:
    """Single vector floor plan PDF classifies as vector_single with page 1 mapped to GF."""
    lines = ["1.1 w"]
    for i in range(40):
        x = 60 + i * 8
        lines.append(f"{x} 80 m {x} 420 l S")
    lines.append("BT /F1 12 Tf 100 500 Td (GROUND FLOOR PLAN BEDROOM KITCHEN BATHROOM) Tj ET")
    pdf_p = _make_minimal_pdf(tmp_path / "single_gf.pdf", content_stream="\n".join(lines))
    pf = inspect_pdf_document(pdf_p, filename="single_gf.pdf")
    assert pf.classification == "vector_single"
    assert pf.vector_floor_pages == [1]


# ---------------------------------------------------------------------------
# 4. Cyprus vector architectural recovery (`pdf_arch_recovery.py`)
# ---------------------------------------------------------------------------


def test_find_cut_wall_pen_tiers() -> None:
    """Discover descending ISO 128 heavy cut-wall pen tiers when thin lines also exist."""
    segs: list[tuple[Point2D, Point2D, float]] = []
    # 50 heavy 1.08 pt cut walls + 30 thin 0.24 pt furniture/tile lines
    for i in range(50):
        segs.append((Point2D(x_mm=i * 100.0, y_mm=0.0), Point2D(x_mm=i * 100.0, y_mm=500.0), 1.08))
    for i in range(30):
        segs.append(
            (Point2D(x_mm=i * 100.0, y_mm=600.0), Point2D(x_mm=i * 100.0, y_mm=900.0), 0.24)
        )
    tiers = find_cut_wall_pen_tiers(segs)
    assert len(tiers) >= 1
    assert any(1.00 <= t <= 1.08 for t in tiers)

    # Flat single pen weight (no thin lines) -> returns []
    flat = [(Point2D(x_mm=0.0, y_mm=0.0), Point2D(x_mm=1000.0, y_mm=0.0), 1.0)] * 60
    assert find_cut_wall_pen_tiers(flat) == []


def test_extract_glazing_opening_bridges_horizontal_vertical_and_jamb_guard() -> None:
    """Recover exact 0° & 90° multi-leaf patio glazing bridges while rejecting interior twins."""
    # Two cut-wall jamb piers at x=0 and x=3000 along y=0 (horizontal opening)
    # and two cut-wall jamb piers at y=0 and y=2400 along x=5000 (vertical opening)
    wall_geom = (
        box(-200, -200, 200, 200)
        .union(box(2800, -200, 3200, 200))
        .union(box(4800, -200, 5200, 200))
        .union(box(4800, 2200, 5200, 2600))
    )
    wall_prep = prep(wall_geom)

    all_segs = [
        # Multi-leaf horizontal sliding door (2 overlapping twin leaves spanning x=0..3000)
        (Point2D(x_mm=0.0, y_mm=-30.0), Point2D(x_mm=1600.0, y_mm=-30.0), 0.24),
        (Point2D(x_mm=0.0, y_mm=30.0), Point2D(x_mm=1600.0, y_mm=30.0), 0.24),
        (Point2D(x_mm=1450.0, y_mm=-30.0), Point2D(x_mm=3000.0, y_mm=-30.0), 0.24),
        (Point2D(x_mm=1450.0, y_mm=30.0), Point2D(x_mm=3000.0, y_mm=30.0), 0.24),
        # Vertical 90° window glazing twin spanning y=0..2400 at x=5000
        (Point2D(x_mm=4970.0, y_mm=0.0), Point2D(x_mm=4970.0, y_mm=2400.0), 0.24),
        (Point2D(x_mm=5030.0, y_mm=0.0), Point2D(x_mm=5030.0, y_mm=2400.0), 0.24),
        # Unanchored interior furniture parallel twin (must NOT emit bridge!)
        (Point2D(x_mm=1200.0, y_mm=1000.0), Point2D(x_mm=2400.0, y_mm=1000.0), 0.24),
        (Point2D(x_mm=1200.0, y_mm=1060.0), Point2D(x_mm=2400.0, y_mm=1060.0), 0.24),
    ]
    bridges = extract_glazing_opening_bridges(wall_prep, all_segs, max_lw=0.60)
    assert len(bridges) == 2
    lengths = sorted(round(b.length, 0) for b in bridges)
    assert lengths == [2400.0, 3000.0]


def test_recover_tiled_verandas_and_multi_leader_labels() -> None:
    """Recover two exterior tiled verandas and resolve two identical Greek veranda labels."""
    std = load_standards()
    indoor = [box(2000.0, 2000.0, 10000.0, 9000.0)]

    segs: list[tuple[Point2D, Point2D, float]] = []
    # West tiled veranda: x=0..2000, y=5000..9000 (2m x 4m = 8 m²), 400 mm tile pitch
    for x in range(0, 2001, 400):
        segs.append(
            (Point2D(x_mm=float(x), y_mm=5000.0), Point2D(x_mm=float(x), y_mm=9000.0), 0.20)
        )
    for y in range(5000, 9001, 400):
        segs.append((Point2D(x_mm=0.0, y_mm=float(y)), Point2D(x_mm=2000.0, y_mm=float(y)), 0.20))
    # South tiled veranda: x=4000..7000, y=0..2000 (3m x 2m = 6 m²), 400 mm tile pitch
    for x in range(4000, 7001, 400):
        segs.append((Point2D(x_mm=float(x), y_mm=0.0), Point2D(x_mm=float(x), y_mm=2000.0), 0.20))
    for y in range(0, 2001, 400):
        segs.append(
            (Point2D(x_mm=4000.0, y_mm=float(y)), Point2D(x_mm=7000.0, y_mm=float(y)), 0.20)
        )

    verandas = recover_tiled_verandas(indoor, segs, max_lw=0.80)
    assert len(verandas) == 2
    v_areas = sorted(round(v.area / 1e6, 1) for v in verandas)
    assert 4.5 <= v_areas[0] <= 6.5
    assert 6.5 <= v_areas[1] <= 8.5

    # Add two oblique leader lines from two separate external "ακάλυπτη βεράντα" labels
    segs.append((Point2D(x_mm=-900.0, y_mm=8500.0), Point2D(x_mm=900.0, y_mm=7200.0), 0.20))
    segs.append((Point2D(x_mm=6500.0, y_mm=-900.0), Point2D(x_mm=5500.0, y_mm=900.0), 0.20))

    all_polys = [*indoor, *verandas]
    veranda_indices = {1, 2}
    labels = [
        ("ακάλυπτη βεράντα", Point2D(x_mm=-1000.0, y_mm=8600.0), True),
        ("ακάλυπτη βεράντα", Point2D(x_mm=6600.0, y_mm=-1000.0), True),
    ]
    poly_labels: dict[int, list[str]] = {0: ["καθιστικό"], 1: [], 2: []}
    resolve_veranda_leader_labels(all_polys, veranda_indices, labels, segs, poly_labels, std)
    assert poly_labels[1] == ["ακάλυπτη βεράντα"]
    assert poly_labels[2] == ["ακάλυπτη βεράντα"]


def test_cyprus_appliance_markers_and_attachment() -> None:
    """Extract Ψ/Φ/ΠΛ/W.M. markers and attach deduplicated FurnitureItem entries to kitchen."""
    words = [
        {"text": "Ψ", "x0": 100.0, "x1": 110.0, "top": 100.0, "bottom": 110.0},
        {"text": "Φ", "x0": 140.0, "x1": 150.0, "top": 100.0, "bottom": 110.0},
        {"text": "ΠΛ", "x0": 180.0, "x1": 195.0, "top": 100.0, "bottom": 110.0},
        {"text": "W.M.", "x0": 220.0, "x1": 240.0, "top": 100.0, "bottom": 110.0},
        {"text": "IGNORED", "x0": 300.0, "x1": 340.0, "top": 100.0, "bottom": 110.0},
    ]
    markers = extract_cyprus_appliance_markers(words, page_h_pt=500.0, mm_per_pt=10.0)
    assert [m[0] for m in markers] == ["fridge", "stove", "kitchen_counter", "kitchen_counter"]

    k_poly = box(0.0, 0.0, 5000.0, 5000.0)
    room = Room(
        id="R1",
        raw_label="Κουζίνα",
        normalized_type=RoomType.KITCHEN,
        polygon_mm=[
            Point2D(x_mm=0.0, y_mm=0.0),
            Point2D(x_mm=5000.0, y_mm=0.0),
            Point2D(x_mm=5000.0, y_mm=5000.0),
            Point2D(x_mm=0.0, y_mm=5000.0),
        ],
        area_m2=25.0,
    )
    attach_appliance_markers_to_rooms([room], {"R1": k_poly}, markers, ox=0.0, oy=0.0)
    ftypes = [f.furniture_type for f in room.furniture]
    assert "fridge" in ftypes
    assert "stove" in ftypes
    assert "kitchen_counter" in ftypes


def test_brochure_schedule_filter_and_scale_calibration() -> None:
    """Drop brochure area tables and score realistic 1:50 rooms above 4x inflated 1:100."""
    std = load_standards()
    p_room = box(0.0, 0.0, 4000.0, 3500.0)  # 14 m² bedroom
    p_table = box(10000.0, 0.0, 18000.0, 6000.0)  # 48 m² brochure schedule table
    labels = [
        ("Bedroom 1", Point2D(x_mm=2000.0, y_mm=1750.0), True),
        (
            "Apartment Number 101 Internal Area 85 m2 Total Area 110 m2",
            Point2D(x_mm=14000.0, y_mm=3000.0),
            False,
        ),
    ]
    kept = filter_brochure_schedule_tables([p_room, p_table], labels, std)
    assert len(kept) == 1
    assert abs(kept[0].area - p_room.area) < 1.0

    # Compare realistic 1:50 candidate (14 m² bedroom + 5 m² bath) vs 4x inflated 1:100 candidate
    good_polys = [box(0.0, 0.0, 4000.0, 3500.0), box(4000.0, 0.0, 6000.0, 2500.0)]
    good_lbls = [
        ("Bedroom 1", Point2D(x_mm=2000.0, y_mm=1750.0), True),
        ("Bathroom", Point2D(x_mm=5000.0, y_mm=1250.0), True),
    ]
    big_polys = [box(0.0, 0.0, 8000.0, 7000.0), box(8000.0, 0.0, 12000.0, 5000.0)]
    big_lbls = [
        ("Bedroom 1", Point2D(x_mm=4000.0, y_mm=3500.0), True),
        ("Bathroom", Point2D(x_mm=10000.0, y_mm=2500.0), True),
    ]
    assert score_unscaled_brochure_candidate(
        good_polys, good_lbls, std
    ) > score_unscaled_brochure_candidate(big_polys, big_lbls, std)


# ---------------------------------------------------------------------------
# 5. Cyprus 45° partially-open door leaves (`pdf_openings.py`)
# ---------------------------------------------------------------------------


def test_cyprus_45deg_door_leaf_requires_swing_arc() -> None:
    """Detect 45° Cyprus door leaf with swing-arc chords and reject uncorroborated 45° line."""
    assert _is_door_leaf_angle(90.0, 0.0) == (True, False)
    assert _is_door_leaf_angle(45.0, 0.0) == (True, True)
    assert _is_door_leaf_angle(10.0, 0.0) == (False, False)

    room = Room(
        id="R1",
        raw_label="Bedroom 1",
        normalized_type=RoomType.BEDROOM,
        polygon_mm=[
            Point2D(x_mm=0.0, y_mm=0.0),
            Point2D(x_mm=4000.0, y_mm=0.0),
            Point2D(x_mm=4000.0, y_mm=3500.0),
            Point2D(x_mm=0.0, y_mm=3500.0),
        ],
        area_m2=14.0,
    )
    # 850 mm leaf hinged at (1000, 0) opening at 45° inside room
    rad = math.radians(45.0)
    leaf_len = 850.0
    tip = Point2D(x_mm=1000.0 + leaf_len * math.cos(rad), y_mm=leaf_len * math.sin(rad))
    leaf_seg = (Point2D(x_mm=1000.0, y_mm=0.0), tip, 0.25)

    # Without swing arc chords -> rejected
    doors_no_arc, _ = extract_pdf_doors_and_windows([room], [leaf_seg])
    assert len(doors_no_arc) == 0

    # Add 3 Bezier swing-arc chords sweeping from 45° down toward 0°
    arc_segs = [leaf_seg]
    for a0_d, a1_d in ((45.0, 30.0), (30.0, 15.0), (15.0, 0.0)):
        a0, a1 = math.radians(a0_d), math.radians(a1_d)
        arc_segs.append(
            (
                Point2D(x_mm=1000.0 + leaf_len * math.cos(a0), y_mm=leaf_len * math.sin(a0)),
                Point2D(x_mm=1000.0 + leaf_len * math.cos(a1), y_mm=leaf_len * math.sin(a1)),
                0.18,
            )
        )
    doors_with_arc, _ = extract_pdf_doors_and_windows([room], arc_segs)
    assert len(doors_with_arc) == 1
    assert doors_with_arc[0].room_id == "R1"


# ---------------------------------------------------------------------------
# 6. Flattened PDF polyline arc inference & notch-safe WC detection
# ---------------------------------------------------------------------------


def test_flattened_pdf_wc_polyline_arc_and_notched_wall_detection() -> None:
    """Recover flattened PDF WC arcs & wall-notched cisterns without cross-wall leakage."""
    fit = _fit_circle_3pts((0.0, 200.0), (200.0, 0.0), (0.0, -200.0))
    assert fit is not None
    assert abs(fit[0]) < 1e-3 and abs(fit[1]) < 1e-3 and abs(fit[2] - 200.0) < 1e-3

    # Build WC cistern (150 x 500 mm) flush at x=0..150 + 6-chord semicircular bowl (r=200 mm)
    segs_f = [
        (0.0, 1000.0, 150.0, 1000.0),
        (150.0, 1000.0, 150.0, 1500.0),
        (150.0, 1500.0, 0.0, 1500.0),
        (0.0, 1500.0, 0.0, 1000.0),
    ]
    cx, cy, r = 480.0, 1250.0, 200.0
    angles = [-90.0 + i * 30.0 for i in range(7)]
    for i in range(6):
        a0, a1 = math.radians(angles[i]), math.radians(angles[i + 1])
        segs_f.append(
            (
                cx + r * math.cos(a0),
                cy + r * math.sin(a0),
                cx + r * math.cos(a1),
                cy + r * math.sin(a1),
            )
        )

    inferred = _infer_polyline_arcs_from_segs(segs_f)
    assert len(inferred) == 1
    assert abs(inferred[0][2] - 200.0) <= 5.0

    # Notched room polygon where the WC cistern carved a 180 mm indentation along x=0
    notched_bath = Polygon(
        [
            (20.0, 0.0),
            (2000.0, 0.0),
            (2000.0, 2300.0),
            (20.0, 2300.0),
            (20.0, 1550.0),
            (200.0, 1550.0),
            (200.0, 980.0),
            (20.0, 980.0),
        ]
    )
    pt_segs = [(Point2D(x_mm=a, y_mm=b), Point2D(x_mm=c, y_mm=d)) for a, b, c, d in segs_f]
    signs = detect_room_vector_signs(notched_bath, lines=pt_segs)
    assert any(s.sign_type == "wc_symbol" and s.room_vote == RoomType.WC for s in signs)

    # Adjacent room on the OTHER side of the left wall (x=-3000..-100) must NOT steal the WC sign
    neighbor = box(-3000.0, 0.0, -100.0, 2300.0)
    neighbor_signs = detect_room_vector_signs(neighbor, lines=pt_segs)
    assert not any(s.sign_type == "wc_symbol" for s in neighbor_signs)


# ---------------------------------------------------------------------------
# 7. 2D ceramic floor-tile anti-stairwell guards & skewed titleblock bounds
# ---------------------------------------------------------------------------


def test_vector_stair_detector_rejects_2d_tile_grid_accepts_1d_flight() -> None:
    """Reject 2D veranda tile grids while preserving genuine 1D staircase flights."""
    # 2D 300 x 300 mm veranda tile grid (8 x 8 lines) -> NOT a staircase
    tile_lines: list[tuple[Point2D, Point2D]] = []
    for i in range(8):
        pos = float(i * 300)
        tile_lines.append((Point2D(x_mm=pos, y_mm=0.0), Point2D(x_mm=pos, y_mm=2100.0)))
        tile_lines.append((Point2D(x_mm=0.0, y_mm=pos), Point2D(x_mm=2100.0, y_mm=pos)))
    assert _extract_stair_flight_boxes(tile_lines, from_explicit_stair_layer=False) == []

    # Genuine 1D staircase flight (9 parallel treads spaced 280 mm, 1100 mm wide) -> detected
    stair_lines = [
        (Point2D(x_mm=0.0, y_mm=float(i * 280)), Point2D(x_mm=1100.0, y_mm=float(i * 280)))
        for i in range(9)
    ]
    flights = _extract_stair_flight_boxes(stair_lines, from_explicit_stair_layer=False)
    assert len(flights) == 1


def test_scanned_cv_skewed_titleblock_and_2d_tile_guard() -> None:
    """Clip a slightly skewed right-hand titleblock line and reject 2D tiled veranda patches."""
    # Synthetic white A1-proportioned scan (800 x 1200) with a 3-px skewed titleblock line at x=960
    img = np.full((800, 1200), 255, dtype=np.uint8)
    for y in range(20, 780):
        x = 960 + (y // 260)  # drifts 3 px across full height (scanned tilt)
        img[y, x : x + 2] = 0
    # Outer drawing border frame
    img[20:22, 20:1180] = 0
    img[778:780, 20:1180] = 0
    img[20:780, 20:22] = 0
    img[20:780, 1178:1180] = 0
    bounds = detect_drawing_bounds(img)
    assert bounds[2] <= 970  # right bound clipped at skewed titleblock divider

    # 2D tile grid patch (both horizontal & vertical periodic lines) -> rejected as stairwell
    tile_patch = np.zeros((160, 160), dtype=bool)
    for k in range(10, 150, 16):
        tile_patch[k : k + 2, 10:150] = True
        tile_patch[10:150, k : k + 2] = True
    assert _has_periodic_stair_treads(tile_patch, mm_per_px=15.0) is False

    # Genuine 1D stair tread patch (8 horizontal treads spaced 16 px = 240 mm) -> accepted
    stair_patch = np.zeros((160, 120), dtype=bool)
    for k in range(15, 145, 16):
        stair_patch[k : k + 2, 10:110] = True
    assert _has_periodic_stair_treads(stair_patch, mm_per_px=15.0) is True
