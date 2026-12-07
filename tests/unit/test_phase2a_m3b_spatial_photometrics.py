"""Comprehensive unit tests for Phase 2A Sub-Milestone M3b (P2-B4, P2-B5, P2-B6, P2-C1)."""

from __future__ import annotations

import copy
import dataclasses
import gc
import math
import pickle
import threading
import warnings
import weakref

import numpy as np
import pytest
from shapely.errors import GEOSException
from shapely.geometry import GeometryCollection, Point, Polygon

from cyelec.models.building import (
    BuildingModel,
    BuildingType,
    DistributionBoardAnchor,
    DoorOpening,
    PlumbingFixture,
    Point2D,
    Room,
    RoomType,
    SubBoardSpec,
    WindowOpening,
)
from cyelec.models.spatial import DeviceType, PlacedDevice, RoomWetZones
from cyelec.solver.ies_ldt import BUILTIN_POLAR_PROFILES, PolarPhotometryProfile
from cyelec.solver.photometrics import (
    create_incremental_photometric_grid,
    evaluate_room_photometrics_2d,
    render_lux_heatmap_svg_group,
)
from cyelec.spatial.placement import (
    _place_ceiling_luminaires,
    _plan_uniformity_fill_points,
    build_switch_legs,
    compute_valid_wall_segments,
    place_electrical_devices,
)
from cyelec.spatial.placing import walls as walls_mod
from cyelec.spatial.placing.decollision import (
    _PAIR_MIN_SEP,
    _PAIR_MIN_SEP_SQ,
    _decollide_ceiling_devices,
    _decollide_exterior_devices,
    _decollide_placed_devices,
    _decollide_wall_devices,
    _dist_ge,
    _dist_lt,
    _ExteriorRingHelper,
    _orient_edge_inward,
    _PointHashGrid2D,
    compute_smart_wall_angle_deg,
)
from cyelec.spatial.placing.geom_cache import (
    DOOR_CLEARANCE_MM,
    WINDOW_CLEARANCE_MM,
    PlacementGeomCache,
    _safe_boundary,
)
from cyelec.spatial.placing.lighting import _place_room_luminaires
from cyelec.spatial.wet_zones import (
    _WET_ZONE_CACHE,
    PreparedWetZone,
    _rings_to_union,
    classify_point_wet_zone,
    clear_wet_zone_cache,
    compute_building_wet_zones,
    is_point_in_socket_exclusion,
    is_point_in_wet_zone_0_1,
    is_point_in_wet_zone_0_1_2,
    prepare_wet_zone,
)
from cyelec.standards_loader import load_standards


def _rect_pts(x0: float, y0: float, x1: float, y1: float, *, cw: bool = False) -> list[Point2D]:
    pts = [
        Point2D(x_mm=x0, y_mm=y0),
        Point2D(x_mm=x1, y_mm=y0),
        Point2D(x_mm=x1, y_mm=y1),
        Point2D(x_mm=x0, y_mm=y1),
    ]
    return list(reversed(pts)) if cw else pts


def _make_room(
    room_id: str,
    pts: list[Point2D],
    *,
    rtype: RoomType = RoomType.BEDROOM,
    floor: str = "GF",
    area_m2: float | None = None,
    is_wet: bool = False,
    is_outdoor: bool = False,
    ceiling_height_mm: float = 2800.0,
    fixtures: list[PlumbingFixture] | None = None,
) -> Room:
    poly = Polygon([(p.x_mm, p.y_mm) for p in pts])
    computed_area = max(0.01, abs(poly.area) / 1_000_000.0) if area_m2 is None else area_m2
    return Room(
        id=room_id,
        raw_label=room_id,
        normalized_type=rtype,
        floor=floor,
        polygon_mm=pts,
        area_m2=computed_area,
        ceiling_height_mm=ceiling_height_mm,
        is_wet_room=is_wet,
        is_outdoor=is_outdoor,
        fixtures=fixtures or [],
    )


def _make_building(
    rooms: list[Room],
    *,
    doors: list[DoorOpening] | None = None,
    windows: list[WindowOpening] | None = None,
    db_xy: tuple[float, float] = (100.0, 100.0),
    sub_boards: list[SubBoardSpec] | None = None,
    btype: BuildingType = BuildingType.APARTMENT_2BED,
) -> BuildingModel:
    return BuildingModel(
        project_name="M3b Test Building",
        building_type=btype,
        total_floor_area_m2=max(1.0, sum(r.area_m2 for r in rooms)),
        rooms=rooms,
        doors=doors or [],
        windows=windows or [],
        db_anchor=DistributionBoardAnchor(
            id="DB1",
            location_mm=Point2D(x_mm=db_xy[0], y_mm=db_xy[1]),
        ),
        sub_boards=sub_boards or [],
    )


def _raw_classify_wet_zone(pt: Point2D, wz: RoomWetZones | None) -> str:
    """Reference baseline wet-zone classification using unprepared contains | touches."""
    if wz is None:
        return "outside"
    sp = Point(pt.x_mm, pt.y_mm)
    for label, rings in (
        ("zone_0", wz.zone_0_polygons_mm),
        ("zone_2", wz.zone_2_polygons_mm),
        ("socket_exclusion", wz.socket_exclusion_polygons_mm),
    ):
        g = _rings_to_union(rings)
        if not g.is_empty and (g.contains(sp) or g.touches(sp)):
            return label
    return "outside"


def _make_lum(
    dev_id: str,
    room_id: str,
    x: float,
    y: float,
    *,
    lumens: int | None = 1500,
    wattage: float | None = 15.0,
    mounting_h: float = 2800.0,
    dtype: DeviceType = DeviceType.LUMINAIRE,
    fixture_type: str = "3000K Recessed LED Downlight",
) -> PlacedDevice:
    return PlacedDevice(
        device_id=dev_id,
        room_id=room_id,
        device_type=dtype,
        label=dev_id,
        location_mm=Point2D(x_mm=x, y_mm=y),
        mounting_height_mm=mounting_h,
        lumens=lumens,
        luminaire_wattage_w=wattage,
        luminaire_fixture_type=fixture_type,
        ip_rating="IP20",
    )


# =============================================================================
# P2-B4 — PreparedWetZone Cache (src/cyelec/spatial/wet_zones.py)
# =============================================================================


class TestP2B4PreparedWetZone:
    def test_exact_boundary_and_degenerate_geometry_parity(self) -> None:
        clear_wet_zone_cache()
        # Two C-shapes forming a donut annulus with interior hole (200..400, 200..400)
        c_left = [
            Point2D(x_mm=0.0, y_mm=0.0),
            Point2D(x_mm=300.0, y_mm=0.0),
            Point2D(x_mm=300.0, y_mm=200.0),
            Point2D(x_mm=200.0, y_mm=200.0),
            Point2D(x_mm=200.0, y_mm=400.0),
            Point2D(x_mm=300.0, y_mm=400.0),
            Point2D(x_mm=300.0, y_mm=600.0),
            Point2D(x_mm=0.0, y_mm=600.0),
        ]
        c_right = [
            Point2D(x_mm=300.0, y_mm=0.0),
            Point2D(x_mm=600.0, y_mm=0.0),
            Point2D(x_mm=600.0, y_mm=600.0),
            Point2D(x_mm=300.0, y_mm=600.0),
            Point2D(x_mm=300.0, y_mm=400.0),
            Point2D(x_mm=400.0, y_mm=400.0),
            Point2D(x_mm=400.0, y_mm=200.0),
            Point2D(x_mm=300.0, y_mm=200.0),
        ]
        bowtie = [
            Point2D(x_mm=1000.0, y_mm=0.0),
            Point2D(x_mm=1400.0, y_mm=400.0),
            Point2D(x_mm=1400.0, y_mm=0.0),
            Point2D(x_mm=1000.0, y_mm=400.0),
        ]
        collinear = [
            Point2D(x_mm=2000.0, y_mm=0.0),
            Point2D(x_mm=2100.0, y_mm=0.0),
            Point2D(x_mm=2200.0, y_mm=0.0),
        ]
        identical = [
            Point2D(x_mm=2500.0, y_mm=500.0),
            Point2D(x_mm=2500.0, y_mm=500.0),
            Point2D(x_mm=2500.0, y_mm=500.0),
        ]
        spike = [
            Point2D(x_mm=3000.0, y_mm=0.0),
            Point2D(x_mm=3200.0, y_mm=0.0),
            Point2D(x_mm=3400.0, y_mm=0.0),
            Point2D(x_mm=3200.0, y_mm=0.0),
            Point2D(x_mm=3200.0, y_mm=200.0),
            Point2D(x_mm=3000.0, y_mm=200.0),
        ]
        wz = RoomWetZones(
            room_id="R_BATH",
            exclusion_radius_m=2.5,
            zone_0_polygons_mm=[c_left, c_right, bowtie, collinear, identical, spike],
            zone_1_polygons_mm=[_rect_pts(4000.0, 0.0, 4500.0, 500.0)],
            zone_2_polygons_mm=[_rect_pts(0.0, 0.0, 900.0, 900.0)],
            socket_exclusion_polygons_mm=[_rect_pts(0.0, 0.0, 1800.0, 1200.0)],
        )
        pwz = prepare_wet_zone(wz)
        probes = [
            Point2D(x_mm=100.0, y_mm=100.0),  # annulus interior
            Point2D(x_mm=0.0, y_mm=300.0),  # outer edge
            Point2D(x_mm=0.0, y_mm=0.0),  # corner vertex
            Point2D(x_mm=300.0, y_mm=300.0),  # hole interior -> zone_2!
            Point2D(x_mm=200.0, y_mm=300.0),  # hole rim edge -> zone_0
            Point2D(x_mm=200.0, y_mm=200.0),  # hole corner vertex -> zone_0
            Point2D(x_mm=1200.0, y_mm=200.0),  # bowtie crossing vertex
            Point2D(x_mm=1050.0, y_mm=200.0),  # bowtie left lobe
            Point2D(x_mm=1200.0, y_mm=50.0),  # bowtie outside lobe -> socket_exclusion
            Point2D(x_mm=2100.0, y_mm=0.0),  # collinear midpoint
            Point2D(x_mm=2200.0, y_mm=0.0),  # collinear endpoint
            Point2D(x_mm=2500.0, y_mm=500.0),  # identical point
            Point2D(x_mm=3300.0, y_mm=0.0),  # spike tip line
            Point2D(x_mm=3100.0, y_mm=100.0),  # spike body
            Point2D(x_mm=4250.0, y_mm=250.0),  # zone_1 ONLY -> must be "outside"!
            Point2D(x_mm=800.0, y_mm=800.0),  # zone_2
            Point2D(x_mm=1600.0, y_mm=1000.0),  # socket_exclusion
            Point2D(x_mm=9000.0, y_mm=9000.0),  # outside
            Point2D(x_mm=-0.0, y_mm=-0.0),  # negative zero
        ]
        for pt in probes:
            expected = _raw_classify_wet_zone(pt, wz)
            assert classify_point_wet_zone(pt, wz) == expected, f"cached mismatch at {pt}"
            assert classify_point_wet_zone(pt, wz, prepared=pwz) == expected
            assert pwz.classify(pt) == expected
            assert pwz.is_in_zone_0_1_xy(pt.x_mm, pt.y_mm) == (expected in ("zone_0", "zone_1"))
            assert pwz.is_in_zone_0_1_2_xy(pt.x_mm, pt.y_mm) == (
                expected in ("zone_0", "zone_1", "zone_2")
            )
            assert pwz.is_in_socket_exclusion_xy(pt.x_mm, pt.y_mm) == (expected != "outside")
            assert is_point_in_wet_zone_0_1(pt, wz, prepared=pwz) == (expected == "zone_0")
            assert is_point_in_wet_zone_0_1_2(pt, wz, prepared=pwz) == (
                expected in ("zone_0", "zone_2")
            )
            assert is_point_in_socket_exclusion(pt, wz, prepared=pwz) == (expected != "outside")

        # zone_1 is strictly ignored when zone_0 is empty
        assert classify_point_wet_zone(Point2D(x_mm=4250.0, y_mm=250.0), wz) == "outside"
        # wet_zone=None ALWAYS returns "outside" even if prepared= is supplied
        assert classify_point_wet_zone(Point2D(x_mm=100.0, y_mm=100.0), None) == "outside"
        assert (
            classify_point_wet_zone(Point2D(x_mm=100.0, y_mm=100.0), None, prepared=pwz)
            == "outside"
        )
        # Empty wet zone
        empty_wz = RoomWetZones(room_id="R_EMPTY", exclusion_radius_m=2.5)
        assert classify_point_wet_zone(Point2D(x_mm=0.0, y_mm=0.0), empty_wz) == "outside"

        # Non-finite query points return "outside" with zero warnings
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            for bad in (
                Point2D(x_mm=float("nan"), y_mm=100.0),
                Point2D(x_mm=100.0, y_mm=float("nan")),
                Point2D(x_mm=float("inf"), y_mm=100.0),
                Point2D(x_mm=float("-inf"), y_mm=100.0),
            ):
                assert classify_point_wet_zone(bad, wz) == "outside"
                assert pwz.classify(bad) == "outside"
            assert not caught

    def test_lazy_short_circuit_with_nan_in_unreached_zones(self) -> None:
        clear_wet_zone_cache()
        nan_ring = [
            Point2D(x_mm=float("nan"), y_mm=0.0),
            Point2D(x_mm=100.0, y_mm=0.0),
            Point2D(x_mm=100.0, y_mm=100.0),
        ]
        wz = RoomWetZones(
            room_id="R_NAN",
            exclusion_radius_m=2.5,
            zone_0_polygons_mm=[_rect_pts(0.0, 0.0, 500.0, 500.0)],
            zone_2_polygons_mm=[nan_ring],
            socket_exclusion_polygons_mm=[nan_ring],
        )
        # Hitting zone_0 short-circuits without evaluating corrupt zone_2 / socket_exclusion
        assert classify_point_wet_zone(Point2D(x_mm=250.0, y_mm=250.0), wz) == "zone_0"
        lazy_pwz = PreparedWetZone.from_room_wet_zones(wz, eager=False)
        assert lazy_pwz.classify_xy(250.0, 250.0) == "zone_0"
        # Reaching zone_2 or calling eager prepare_wet_zone raises GEOSException
        with pytest.raises(GEOSException):
            classify_point_wet_zone(Point2D(x_mm=900.0, y_mm=900.0), wz)
        with pytest.raises(GEOSException):
            prepare_wet_zone(wz, eager=True)

    def test_in_place_mutation_invalidation_and_gc_reclamation(self) -> None:
        clear_wet_zone_cache()
        wz = RoomWetZones(
            room_id="R_MUT",
            exclusion_radius_m=2.5,
            zone_0_polygons_mm=[_rect_pts(0.0, 0.0, 500.0, 500.0)],
        )
        p_in = Point2D(x_mm=250.0, y_mm=250.0)
        p_far = Point2D(x_mm=1250.0, y_mm=250.0)
        assert classify_point_wet_zone(p_in, wz) == "zone_0"
        assert classify_point_wet_zone(p_far, wz) == "outside"
        assert len(_WET_ZONE_CACHE) == 1

        # 1. Outer list append
        wz.zone_0_polygons_mm.append(_rect_pts(1000.0, 0.0, 1500.0, 500.0))
        assert classify_point_wet_zone(p_far, wz) == "zone_0"

        # 2. Inner ring element replacement (expand first rect to x=800)
        p_mid = Point2D(x_mm=700.0, y_mm=250.0)
        assert classify_point_wet_zone(p_mid, wz) == "outside"
        wz.zone_0_polygons_mm[0][1] = Point2D(x_mm=800.0, y_mm=0.0)
        wz.zone_0_polygons_mm[0][2] = Point2D(x_mm=800.0, y_mm=500.0)
        assert classify_point_wet_zone(p_mid, wz) == "zone_0"

        # 3. Inner ring append (extend triangle upward)
        wz.zone_2_polygons_mm = [
            [
                Point2D(x_mm=2000.0, y_mm=0.0),
                Point2D(x_mm=2400.0, y_mm=0.0),
                Point2D(x_mm=2400.0, y_mm=100.0),
            ]
        ]
        p_hi = Point2D(x_mm=2100.0, y_mm=300.0)
        assert classify_point_wet_zone(p_hi, wz) == "outside"
        wz.zone_2_polygons_mm[0].append(Point2D(x_mm=2000.0, y_mm=500.0))
        assert classify_point_wet_zone(p_hi, wz) == "zone_2"

        # 4. Attribute reassignment
        wz.zone_0_polygons_mm = []
        assert classify_point_wet_zone(p_in, wz) == "outside"

        # 5. GC weakref eviction leaves cache empty
        wref = weakref.ref(wz)
        del wz
        gc.collect()
        assert wref() is None
        assert len(_WET_ZONE_CACHE) == 0

        # 6. clear_wet_zone_cache() empties active entries safely
        wz2 = RoomWetZones(
            room_id="R_CLR",
            exclusion_radius_m=2.5,
            zone_0_polygons_mm=[_rect_pts(0.0, 0.0, 100.0, 100.0)],
        )
        assert classify_point_wet_zone(Point2D(x_mm=50.0, y_mm=50.0), wz2) == "zone_0"
        assert len(_WET_ZONE_CACHE) == 1
        clear_wet_zone_cache()
        assert len(_WET_ZONE_CACHE) == 0

    def test_concurrent_thread_safety_and_identity(self) -> None:
        clear_wet_zone_cache()
        assert compute_building_wet_zones.__module__ == "cyelec.spatial.wet_zones"
        wz = RoomWetZones(
            room_id="R_THR",
            exclusion_radius_m=2.5,
            zone_0_polygons_mm=[_rect_pts(0.0, 0.0, 700.0, 1500.0)],
            zone_2_polygons_mm=[_rect_pts(700.0, 0.0, 1300.0, 1500.0)],
            socket_exclusion_polygons_mm=[_rect_pts(0.0, 0.0, 2500.0, 2000.0)],
        )
        errors: list[BaseException] = []

        def _worker() -> None:
            try:
                for _ in range(150):
                    assert classify_point_wet_zone(Point2D(x_mm=300.0, y_mm=500.0), wz) == "zone_0"
                    assert classify_point_wet_zone(Point2D(x_mm=900.0, y_mm=500.0), wz) == "zone_2"
                    assert (
                        classify_point_wet_zone(Point2D(x_mm=2000.0, y_mm=500.0), wz)
                        == "socket_exclusion"
                    )
                    assert (
                        classify_point_wet_zone(Point2D(x_mm=3000.0, y_mm=500.0), wz) == "outside"
                    )
            except BaseException as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_worker) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errors


# =============================================================================
# P2-B5 — Analytical Decollision 2D Hash Grid (placing/decollision.py)
# =============================================================================


class TestP2B5DecollisionHashGrid:
    def test_hash_grid_negative_coords_and_nonfinite_overflow(self) -> None:
        grid: _PointHashGrid2D[str] = _PointHashGrid2D(500.0)
        assert grid.min_dist_exact(0.0, 0.0) == 9999.0
        # Verify math.floor puts -100 into cell -1 and +100 into cell 0 (not both 0 via int())
        grid.insert(-100.0, -499.0, "neg")
        grid.insert(100.0, 100.0, "pos")
        assert (-1, -1) in grid._cells
        assert (0, 0) in grid._cells
        assert grid.has_within_fixed(-450.0, -499.0, 400.0, 160_000.0) is True
        assert grid.has_within_fixed(-600.0, -499.0, 400.0, 160_000.0) is False

        # Non-finite coordinates route to overflow without crashing
        grid_nf: _PointHashGrid2D[str] = _PointHashGrid2D(500.0)
        grid_nf.insert(float("nan"), 10.0, "nan")
        grid_nf.insert(float("inf"), 10.0, "inf")
        assert len(grid_nf._overflow) == 2
        assert grid_nf.has_within_fixed(0.0, 0.0, 340.0, 115_600.0) is False
        # IEEE-754 parity: all(hypot >= 340) is False when a peer is NaN
        assert grid_nf.all_ge_fixed(0.0, 0.0, 340.0, 115_600.0) is False
        assert grid_nf.has_within_fixed(float("nan"), 0.0, 340.0, 115_600.0) is False
        assert grid_nf.all_ge_fixed(float("nan"), 0.0, 340.0, 115_600.0) is False

    def test_pair_min_sep_matrix_and_pythagorean_boundary_parity(self) -> None:
        assert len(_PAIR_MIN_SEP) == 12
        assert len(_PAIR_MIN_SEP_SQ) == 12
        assert _PAIR_MIN_SEP[(DeviceType.TELECOM_CABINET, DeviceType.ALARM_PANEL)] == 420.0
        assert _PAIR_MIN_SEP[(DeviceType.ALARM_PANEL, DeviceType.TELECOM_CABINET)] == 420.0
        assert _PAIR_MIN_SEP_SQ[(DeviceType.DATA_RJ45, DeviceType.TV_OUTLET)] == 48_400.0

        # Exact 1-ULP boundary triples where raw dx^2+dy^2 disagrees with math.hypot!
        boundary_cases = [
            (61.6, 211.2, 220.0),
            (211.2, 61.6, 220.0),
            (81.2, 278.4, 290.0),
            (278.4, 81.2, 290.0),
            (154.25061970759424, 156.86537642138603, 220.0),
            (1e160, 1e160, 290.0),
            (float("nan"), 0.0, 220.0),
        ]
        for dx, dy, sep in boundary_cases:
            assert _dist_lt(dx, dy, sep, sep * sep) == (math.hypot(dx, dy) < sep)
            assert _dist_ge(dx, dy, sep, sep * sep) == (math.hypot(dx, dy) >= sep)

    def test_pass_a_avoid_centroid_fallback_beyond_3x3_cell(self) -> None:
        # Query at (490, 250) in cell (0, 0): peer B at (1000, 250) is in cell (2, 0) (510 mm, ±2)
        # while peer A at (990, 990) is in cell (1, 1) (~893 mm, inside 3x3).
        grid: _PointHashGrid2D[None] = _PointHashGrid2D(500.0)
        grid.insert(990.0, 990.0, None)  # cell (1, 1) -> dist 893.08 mm
        grid.insert(1000.0, 250.0, None)  # cell (2, 0) -> dist 510.0 mm (outside 3x3!)
        assert math.isclose(grid.min_dist_exact(490.0, 250.0), 510.0, rel_tol=0.0, abs_tol=1e-12)

        # Also exercise full _decollide_ceiling_devices with avoid_centroid=True
        room = _make_room("R1", _rect_pts(0.0, 0.0, 4000.0, 4000.0), area_m2=16.0)
        rpoly = Polygon([(p.x_mm, p.y_mm) for p in room.polygon_mm])
        devs = [
            _make_lum("L1", "R1", 2510.0, 2000.0),  # 510 mm east of centroid (2000, 2000)
            PlacedDevice(
                device_id="SD1",
                room_id="R1",
                device_type=DeviceType.SMOKE_DETECTOR,
                label="Smoke",
                location_mm=Point2D(x_mm=2000.0, y_mm=2000.0),  # triggers avoid_centroid
                mounting_height_mm=2800.0,
                ip_rating="IP20",
            ),
        ]
        _decollide_ceiling_devices(devs, {"R1": room}, {"R1": rpoly})
        sd = devs[1]
        assert math.hypot(sd.location_mm.x_mm - 2000.0, sd.location_mm.y_mm - 2000.0) >= 360.0
        assert math.hypot(sd.location_mm.x_mm - 2510.0, sd.location_mm.y_mm - 2000.0) >= 440.0

    def test_pass_b_120mm_window_buffer_shutter_exempt_and_5arg_compat(self) -> None:
        # Room south wall y=0, x=0..4000. Window covers x=2120..2900 (so x=2000 is 120 mm west,
        # and x=1985 is 135 mm west — PERMITTED by 120 mm buffer, would be BLOCKED by 150 mm!).
        room = _make_room("R1", _rect_pts(0.0, 0.0, 4000.0, 3000.0), area_m2=12.0)
        win = WindowOpening(
            id="W1",
            room_id="R1",
            start=Point2D(x_mm=2120.0, y_mm=0.0),
            end=Point2D(x_mm=2900.0, y_mm=0.0),
        )
        bldg = _make_building([room], windows=[win], db_xy=(100.0, 3000.0))
        rpoly = Polygon([(p.x_mm, p.y_mm) for p in room.polygon_mm])
        # Switch locked/priority 0 at x=1645 -> offset +340 lands at x=1985 (135 mm from window!)
        devs = [
            PlacedDevice(
                device_id="SW1",
                room_id="R1",
                device_type=DeviceType.SWITCH,
                label="SW",
                location_mm=Point2D(x_mm=1645.0, y_mm=0.0),
                mounting_height_mm=1200.0,
                ip_rating="IP20",
            ),
            PlacedDevice(
                device_id="S1",
                room_id="R1",
                device_type=DeviceType.SOCKET_TWIN,
                label="S1",
                location_mm=Point2D(x_mm=1645.0, y_mm=0.0),
                mounting_height_mm=450.0,
                ip_rating="IP20",
            ),
        ]
        # Direct 5-positional-arg call matching tests/unit/test_p0_remediation.py:501
        _decollide_wall_devices(bldg, devs, {"R1": room}, {"R1": rpoly}, {}, telecom_override=None)
        assert devs[1].location_mm == Point2D(x_mm=1985.0, y_mm=0.0)

        # SHUTTER_SWITCH is exempt even when offset +340 lands strictly inside the 120 mm window buf
        devs_sh = [
            PlacedDevice(
                device_id="SW1",
                room_id="R1",
                device_type=DeviceType.SWITCH,
                label="SW",
                location_mm=Point2D(x_mm=2000.0, y_mm=0.0),
                mounting_height_mm=1200.0,
                ip_rating="IP20",
            ),
            PlacedDevice(
                device_id="SH1",
                room_id="R1",
                device_type=DeviceType.SHUTTER_SWITCH,
                label="SH1",
                location_mm=Point2D(x_mm=2000.0, y_mm=0.0),
                mounting_height_mm=1200.0,
                ip_rating="IP20",
            ),
        ]
        _decollide_wall_devices(
            bldg, devs_sh, {"R1": room}, {"R1": rpoly}, {}, telecom_override=None
        )
        assert devs_sh[1].location_mm == Point2D(x_mm=2340.0, y_mm=0.0)

    def test_pass_b_db_and_subboard_seeding_as_telecom_cabinet(self) -> None:
        room_gf = _make_room("R_GF", _rect_pts(0.0, 0.0, 5000.0, 3000.0), floor="GF")
        room_1f = _make_room("R_1F", _rect_pts(10000.0, 0.0, 15000.0, 3000.0), floor="1F")
        sb = SubBoardSpec(
            board_id="DB-1F",
            floor="1F",
            location_mm=Point2D(x_mm=12000.0, y_mm=0.0),
            submain_length_m=8.0,
        )
        bldg = _make_building([room_gf, room_1f], db_xy=(2000.0, 0.0), sub_boards=[sb])
        devs = [
            # ALARM_PANEL at 350 mm from DB1 (< 420 mm TELECOM_CABINET separation -> must move!)
            PlacedDevice(
                device_id="ALM1",
                room_id="R_GF",
                device_type=DeviceType.ALARM_PANEL,
                label="Alarm",
                location_mm=Point2D(x_mm=2350.0, y_mm=0.0),
                mounting_height_mm=1600.0,
                ip_rating="IP20",
            ),
            # TV_ANTENNA_RISER at 250 mm from DB-1F (>= 220 mm paired separation -> stays!)
            PlacedDevice(
                device_id="ANT1",
                room_id="R_1F",
                device_type=DeviceType.TV_ANTENNA_RISER,
                label="Antenna",
                location_mm=Point2D(x_mm=12250.0, y_mm=0.0),
                mounting_height_mm=1800.0,
                ip_rating="IP20",
            ),
        ]
        out = _decollide_placed_devices(bldg, devs, [], geom_cache=PlacementGeomCache(bldg))
        assert math.hypot(out[0].location_mm.x_mm - 2000.0, out[0].location_mm.y_mm) >= 420.0
        assert out[1].location_mm == Point2D(x_mm=12250.0, y_mm=0.0)

    def test_pass_c_cross_floor_exterior_separation(self) -> None:
        devs = [
            PlacedDevice(
                device_id="CAM1",
                room_id="R_GF",
                device_type=DeviceType.CCTV_CAMERA,
                label="Cam GF",
                location_mm=Point2D(x_mm=0.0, y_mm=0.0),
                mounting_height_mm=2800.0,
                ip_rating="IP67",
            ),
            PlacedDevice(
                device_id="CAM2",
                room_id="R_1F",
                device_type=DeviceType.CCTV_CAMERA,
                label="Cam 1F",
                location_mm=Point2D(x_mm=100.0, y_mm=0.0),
                mounting_height_mm=2800.0,
                ip_rating="IP67",
            ),
        ]
        _decollide_exterior_devices(devs, meter_override=None, earth_pit_override=None)
        assert math.hypot(devs[1].location_mm.x_mm, devs[1].location_mm.y_mm) >= 340.0

    def test_pass_d_room_lookup_order_and_manual_rotation(self) -> None:
        r_first = _make_room("R1", _rect_pts(0.0, 0.0, 3000.0, 3000.0), floor="GF")
        r_second = _make_room("R2", _rect_pts(3000.0, 0.0, 6000.0, 3000.0), floor="GF")
        r_bath = _make_room("R_BATH", _rect_pts(0.0, 3000.0, 3000.0, 5000.0), is_wet=True)
        bldg = _make_building([r_first, r_second, r_bath], db_xy=(100.0, 100.0))
        # Switch on shared wall x=3000 owned by R_BATH (doesn't cover (3000, 1500)) -> R1 wins tie!
        sw = PlacedDevice(
            device_id="SW1",
            room_id="R_BATH",
            device_type=DeviceType.SWITCH,
            label="Bath SW",
            location_mm=Point2D(x_mm=3000.0, y_mm=1500.0),
            mounting_height_mm=1200.0,
            wall_angle_deg=270.0,
            ip_rating="IP20",
        )
        sw_manual = PlacedDevice(
            device_id="SW2",
            room_id="R1",
            device_type=DeviceType.SWITCH,
            label="Manual SW",
            location_mm=Point2D(x_mm=1500.0, y_mm=0.0),
            mounting_height_mm=1200.0,
            wall_angle_deg=123.0,
            rotation_is_manual=True,
            ip_rating="IP20",
        )
        gc_inst = PlacementGeomCache(bldg)
        out = _decollide_placed_devices(bldg, [sw, sw_manual], [], geom_cache=gc_inst)
        # Facing inward into R1 from east wall x=3000 has left normal (-1, 0) -> tangent 90.0 deg
        assert out[0].wall_angle_deg == 90.0
        assert out[1].wall_angle_deg == 123.0

    def test_orient_edge_inward_and_smart_wall_angle_edge_cases(self) -> None:
        # 1. CW vs CCW rectangle produce identical inward angles
        ccw = _make_room("R_CCW", _rect_pts(0.0, 0.0, 4000.0, 3000.0, cw=False))
        cw = _make_room("R_CW", _rect_pts(0.0, 0.0, 4000.0, 3000.0, cw=True))
        assert compute_smart_wall_angle_deg(
            _make_building([ccw]), ccw, 2000.0, 0.0
        ) == compute_smart_wall_angle_deg(_make_building([cw]), cw, 2000.0, 0.0)

        # 2. Narrow 120 mm corridor (probe at 120 mm lands on opposite wall -> contains is False)
        corridor = Polygon([(0.0, 0.0), (4000.0, 0.0), (4000.0, 120.0), (0.0, 120.0)])
        assert _orient_edge_inward(0.0, 0.0, 4000.0, 0.0, corridor, 2000.0, 60.0) == 0.0

        # 3. C-shape with 120 mm exterior notch
        c_pts = [
            Point2D(x_mm=0.0, y_mm=0.0),
            Point2D(x_mm=2000.0, y_mm=0.0),
            Point2D(x_mm=2000.0, y_mm=2000.0),
            Point2D(x_mm=0.0, y_mm=2000.0),
            Point2D(x_mm=0.0, y_mm=1060.0),
            Point2D(x_mm=1000.0, y_mm=1060.0),
            Point2D(x_mm=1000.0, y_mm=940.0),
            Point2D(x_mm=0.0, y_mm=940.0),
        ]
        c_poly = Polygon([(p.x_mm, p.y_mm) for p in c_pts])
        # Bottom edge of notch (0,940)->(1000,940): interior is BELOW (y<940), probe_d=100 in notch
        ang_notch = _orient_edge_inward(0.0, 940.0, 1000.0, 940.0, c_poly, 1000.0, 1000.0)
        assert ang_notch == 180.0

        # 4. dot == 0.0 yields want_left=True for BOTH face_inward=True and False
        assert _orient_edge_inward(0.0, 0.0, 1000.0, 0.0, None, 500.0, 0.0, face_inward=True) == 0.0
        assert (
            _orient_edge_inward(0.0, 0.0, 1000.0, 0.0, None, 500.0, 0.0, face_inward=False) == 0.0
        )

        # 5. Tiny 5x5 mm room: host rpoly.distance((10, 10)) <= 180 mm (includes <20 mm edges!)
        tiny = _make_room("R_TINY", _rect_pts(0.0, 0.0, 5.0, 5.0), area_m2=0.01)
        big = _make_room("R_BIG", _rect_pts(50.0, 0.0, 4050.0, 3000.0), area_m2=12.0)
        assert compute_smart_wall_angle_deg(_make_building([tiny, big]), tiny, 10.0, 10.0) == 0.0

        # 6. 150 mm vs 180 mm threshold (south wall y=0)
        b_ccw = _make_building([ccw])
        assert compute_smart_wall_angle_deg(b_ccw, ccw, 2000.0, -180.0) == 0.0  # inward (host<=180)
        assert compute_smart_wall_angle_deg(b_ccw, None, 2000.0, -150.0) == 0.0  # inward (<=150)
        assert compute_smart_wall_angle_deg(b_ccw, None, 2000.0, -151.0) == 180.0  # outward (>150)

        # 7. Invalid bowtie room falls back to centroid dot product cleanly
        bowtie_pts = [
            Point2D(x_mm=0.0, y_mm=0.0),
            Point2D(x_mm=2000.0, y_mm=2000.0),
            Point2D(x_mm=2000.0, y_mm=0.0),
            Point2D(x_mm=0.0, y_mm=2000.0),
        ]
        bt_room = _make_room("R_BT", bowtie_pts, area_m2=2.0)
        ang_bt = compute_smart_wall_angle_deg(_make_building([bt_room]), bt_room, 1000.0, 0.0)
        assert 0.0 <= ang_bt <= 360.0

        # 8. Exact equidistant corner GEOS tie-break parity (villa DEV-SW5 regression case)
        r_eq = _make_room("R_EQ", _rect_pts(0.0, 0.0, 5000.0, 4500.0))
        assert compute_smart_wall_angle_deg(_make_building([r_eq]), r_eq, 4880.0, 4380.0) == 180.0

    def test_exterior_ring_helper_wraparound_and_duplicates(self) -> None:
        # Duplicate consecutive vertex at (1000, 0)
        poly = Polygon(
            [(0.0, 0.0), (1000.0, 0.0), (1000.0, 0.0), (1000.0, 500.0), (0.0, 500.0), (0.0, 0.0)]
        )
        helper = _ExteriorRingHelper(poly)
        ext = poly.exterior
        assert math.isclose(helper.perim, float(ext.length), rel_tol=0.0, abs_tol=1e-12)
        for px, py in ((0.0, 0.0), (500.0, 10.0), (1000.0, 0.0), (1000.0, 250.0), (200.0, 500.0)):
            assert math.isclose(
                helper.project(px, py), float(ext.project(Point(px, py))), abs_tol=1e-9
            )
        # Guard IEEE-754 (0.0 + (-1e-17)) % perim == perim -> returns coords[0]
        assert helper.interpolate(-1e-17) == (0.0, 0.0)
        assert helper.interpolate(0.0) == (0.0, 0.0)
        assert helper.interpolate(helper.perim) == (0.0, 0.0)
        for s in (125.0, 1000.0, 1250.0, -340.0, 4200.0):
            hx, hy = helper.interpolate(s)
            sp = ext.interpolate(s % helper.perim)
            assert math.isclose(hx, float(sp.x), abs_tol=1e-9)
            assert math.isclose(hy, float(sp.y), abs_tol=1e-9)
        empty_helper = _ExteriorRingHelper(Polygon())
        assert empty_helper.perim == 0.0
        assert empty_helper.interpolate(100.0) == (0.0, 0.0)
        assert build_switch_legs.__module__ == "cyelec.spatial.placing.decollision"


# =============================================================================
# P2-B6 — PlacementGeomCache & STRtree
# =============================================================================


class TestP2B6PlacementGeomCache:
    def test_request_scoped_no_cross_call_staleness(self) -> None:
        std = load_standards()
        room = _make_room(
            "R1", _rect_pts(0.0, 0.0, 4000.0, 3000.0), rtype=RoomType.LIVING_ROOM, area_m2=12.0
        )
        bldg = _make_building([room], db_xy=(200.0, 200.0))
        d1, _ = place_electrical_devices(bldg, [], std)
        # Mutate room coordinates in place and re-run placement
        room.polygon_mm = _rect_pts(10000.0, 10000.0, 14000.0, 13000.0)
        bldg.db_anchor.location_mm = Point2D(x_mm=10200.0, y_mm=10200.0)
        d2, _ = place_electrical_devices(bldg, [], std)
        l1 = next(d for d in d1 if d.device_type == DeviceType.LUMINAIRE)
        l2 = next(d for d in d2 if d.device_type == DeviceType.LUMINAIRE)
        assert l1.location_mm.x_mm < 5000.0
        assert l2.location_mm.x_mm > 10000.0

    def test_unions_empty_and_geometry_collection_boundary_guard(self) -> None:
        empty_bldg = BuildingModel.model_construct(
            project_name="Empty",
            building_type=BuildingType.APARTMENT_2BED,
            total_floor_area_m2=1.0,
            rooms=[],
            doors=[],
            windows=[],
            db_anchor=DistributionBoardAnchor(id="DB1", location_mm=Point2D(x_mm=0.0, y_mm=0.0)),
            sub_boards=[],
        )
        gc_empty = PlacementGeomCache(empty_bldg)
        assert gc_empty.all_rooms_union.is_empty
        assert gc_empty.outer_ring.is_empty
        assert gc_empty.is_near_outer_ring(Point(0.0, 0.0)) is False
        assert gc_empty.nearest_room_index(Point(0.0, 0.0)) is None

        # GeometryCollection.boundary is None in Shapely 2.2.0 -> must return empty Polygon()
        gcoll = GeometryCollection([Point(0.0, 0.0), Polygon([(0, 0), (10, 0), (10, 10)])])
        assert gcoll.boundary is None
        assert _safe_boundary(gcoll).is_empty

        # dry_indoor_union excludes wet & outdoor; all_indoor_union includes wet, excludes outdoor
        r_dry = _make_room("R_DRY", _rect_pts(0.0, 0.0, 3000.0, 3000.0))
        r_wet = _make_room(
            "R_WET", _rect_pts(3000.0, 0.0, 5000.0, 3000.0), rtype=RoomType.BATHROOM, is_wet=True
        )
        r_out = _make_room(
            "R_OUT", _rect_pts(0.0, 3000.0, 5000.0, 5000.0), rtype=RoomType.VERANDA, is_outdoor=True
        )
        gc_inst = PlacementGeomCache(_make_building([r_dry, r_wet, r_out]))
        assert math.isclose(gc_inst.dry_indoor_union.area, 9_000_000.0)
        assert math.isclose(gc_inst.all_indoor_union.area, 15_000_000.0)
        assert math.isclose(gc_inst.all_rooms_union.area, 25_000_000.0)

    def test_primary_floor_envelope_collinear_room_and_multifloor(self) -> None:
        r_main = _make_room("R1", _rect_pts(0.0, 0.0, 4000.0, 3000.0), floor="GF")
        r_collinear = _make_room(
            "R_DEGEN",
            [
                Point2D(x_mm=50000.0, y_mm=0.0),
                Point2D(x_mm=55000.0, y_mm=0.0),
                Point2D(x_mm=60000.0, y_mm=0.0),
            ],
            floor="GF",
            area_m2=0.01,
        )
        gc_1f = PlacementGeomCache(_make_building([r_main, r_collinear]))
        u1, b1, ref1 = gc_1f.primary_floor_envelope()
        assert u1 is gc_1f.all_rooms_union  # single-floor reuses all_rooms_union
        assert b1 == (0.0, 0.0, 4000.0, 3000.0)  # zero-area collinear room dropped by unary_union!
        assert ref1 is r_main

        r_up = _make_room("R2", _rect_pts(20000.0, 0.0, 24000.0, 3000.0), floor="1F")
        gc_2f = PlacementGeomCache(_make_building([r_main, r_up]))
        u2, b2, _ = gc_2f.primary_floor_envelope()
        assert u2 is not gc_2f.all_rooms_union
        assert b2 == (0.0, 0.0, 4000.0, 3000.0)

    def test_window_clearance_cache_separation_and_nan_safety(self) -> None:
        win = WindowOpening(
            id="W1",
            room_id="R1",
            start=Point2D(x_mm=500.0, y_mm=0.0),
            end=Point2D(x_mm=1500.0, y_mm=0.0),
        )
        dummy_room = _make_room("R1", _rect_pts(0.0, 0.0, 3000.0, 3000.0))
        gc_inst = PlacementGeomCache(_make_building([dummy_room], windows=[win]))
        g150 = gc_inst.window_forbidden_geom(win, clearance_mm=150.0)
        g120 = gc_inst.window_forbidden_geom(win, clearance_mm=120.0)
        assert g150 is gc_inst.window_forbidden_geom(win)  # default is WINDOW_CLEARANCE_MM=150
        assert g150 is not g120
        assert g150.area > g120.area

        nan_win = WindowOpening(
            id="WN",
            room_id="R1",
            start=Point2D(x_mm=float("nan"), y_mm=0.0),
            end=Point2D(x_mm=100.0, y_mm=0.0),
        )
        before_len = len(gc_inst._window_forbidden)
        _ = gc_inst.window_forbidden_geom(nan_win)
        assert len(gc_inst._window_forbidden) == before_len  # never leaks NaN keys

    def test_valid_walls_key_isolation_sharing_copy_and_reexports(self) -> None:
        # Verify walls.py re-exports moved primitives
        assert walls_mod.DOOR_CLEARANCE_MM == DOOR_CLEARANCE_MM
        assert walls_mod.WINDOW_CLEARANCE_MM == WINDOW_CLEARANCE_MM
        assert hasattr(walls_mod, "safe_room_polygon")
        assert hasattr(walls_mod, "_WallSegmentCandidate")
        assert hasattr(walls_mod, "_door_forbidden_geometry")
        assert hasattr(walls_mod, "_window_forbidden_geometry")

        r_dry = _make_room("R_DRY", _rect_pts(0.0, 0.0, 4000.0, 3000.0))
        r_wet = _make_room(
            "R_WET", _rect_pts(4000.0, 0.0, 7000.0, 3000.0), rtype=RoomType.BATHROOM, is_wet=True
        )
        d_own = DoorOpening(
            id="D1",
            room_id="R_DRY",
            hinge=Point2D(x_mm=1000.0, y_mm=0.0),
            width_mm=900.0,
            angle_deg=0.0,
        )
        d_adj = DoorOpening(
            id="D2",
            room_id="R_WET",
            hinge=Point2D(x_mm=4000.0, y_mm=1500.0),
            width_mm=800.0,
            angle_deg=90.0,
        )
        wz_wet = RoomWetZones(
            room_id="R_WET",
            exclusion_radius_m=2.5,
            socket_exclusion_polygons_mm=[_rect_pts(4000.0, 0.0, 6000.0, 2000.0)],
        )
        bldg = _make_building([r_dry, r_wet], doors=[d_own, d_adj])
        gc_inst = PlacementGeomCache(bldg, [wz_wet])

        # Dry room shares cache entry across exclude_wet_zones=True and False
        near = list(gc_inst.nearby_doors(r_dry))
        assert [d.id for d in near] == ["D1", "D2"]
        s_true = compute_valid_wall_segments(
            r_dry,
            doors=near,
            windows=[],
            wet_zone=None,
            building_outer_ring=gc_inst.outer_ring,
            exclude_wet_zones=True,
            indoor_union=gc_inst.all_indoor_union,
            geom_cache=gc_inst,
        )
        count_after_first = len(gc_inst._valid_walls_cache)
        s_false = compute_valid_wall_segments(
            r_dry,
            doors=near,
            windows=[],
            wet_zone=None,
            building_outer_ring=gc_inst.outer_ring,
            exclude_wet_zones=False,
            indoor_union=gc_inst.all_indoor_union,
            geom_cache=gc_inst,
        )
        assert len(gc_inst._valid_walls_cache) == count_after_first
        assert s_true == s_false

        # Shallow-copy isolation: mutating returned list never poisons cache
        orig_len = len(s_true)
        s_true.clear()
        s_again = compute_valid_wall_segments(
            r_dry,
            doors=near,
            windows=[],
            wet_zone=None,
            building_outer_ring=gc_inst.outer_ring,
            exclude_wet_zones=True,
            indoor_union=gc_inst.all_indoor_union,
            geom_cache=gc_inst,
        )
        assert len(s_again) == orig_len

        # owned_doors != nearby_doors gets isolated cache entry
        owned = list(gc_inst.owned_doors("R_DRY"))
        assert [d.id for d in owned] == ["D1"]
        s_owned = compute_valid_wall_segments(
            r_dry,
            doors=owned,
            windows=[],
            wet_zone=None,
            building_outer_ring=gc_inst.outer_ring,
            exclude_wet_zones=True,
            indoor_union=gc_inst.all_indoor_union,
            geom_cache=gc_inst,
        )
        assert len(gc_inst._valid_walls_cache) == count_after_first + 1
        assert sum(c.line.length for c in s_owned) > sum(c.line.length for c in s_again)

        # Wet room with socket_exclusion_polygons_mm isolates True vs False
        wet_excl = compute_valid_wall_segments(
            r_wet,
            doors=list(gc_inst.nearby_doors(r_wet)),
            windows=[],
            wet_zone=wz_wet,
            building_outer_ring=gc_inst.outer_ring,
            exclude_wet_zones=True,
            indoor_union=gc_inst.all_indoor_union,
            geom_cache=gc_inst,
        )
        wet_incl = compute_valid_wall_segments(
            r_wet,
            doors=list(gc_inst.nearby_doors(r_wet)),
            windows=[],
            wet_zone=None,
            building_outer_ring=gc_inst.outer_ring,
            exclude_wet_zones=False,
            indoor_union=gc_inst.all_indoor_union,
            geom_cache=gc_inst,
        )
        assert sum(c.line.length for c in wet_incl) > sum(c.line.length for c in wet_excl)

    def test_strtree_nearby_doors_and_exact_outer_ring_corner(self) -> None:
        r1 = _make_room("R1", _rect_pts(0.0, 0.0, 4000.0, 3000.0))
        r2 = _make_room("R2", _rect_pts(4000.0, 0.0, 8000.0, 3000.0))
        d_far_owned = DoorOpening(
            id="D0",
            room_id="R1",
            hinge=Point2D(x_mm=99000.0, y_mm=99000.0),
            width_mm=900.0,
            angle_deg=0.0,
        )
        d_exact_edge = DoorOpening(
            id="D1",
            room_id="R2",
            hinge=Point2D(x_mm=4000.0 + 900.0 + 400.0, y_mm=1500.0),  # exact <= boundary!
            width_mm=900.0,
            angle_deg=0.0,
        )
        d_just_out = DoorOpening(
            id="D2",
            room_id="R2",
            hinge=Point2D(x_mm=4000.0 + 900.0 + 400.001, y_mm=1500.0),
            width_mm=900.0,
            angle_deg=0.0,
        )
        gc_inst = PlacementGeomCache(
            _make_building([r1, r2], doors=[d_far_owned, d_exact_edge, d_just_out])
        )
        assert [d.id for d in gc_inst.nearby_doors(r1)] == ["D0", "D1"]

        # Shared partition wall tie-break returns lowest room index (0)
        assert gc_inst.nearest_room_index(Point(4000.0, 1500.0)) == 0

        # Exact Euclidean < 60.0 near sharp corner (0, 0) (polygonal buffer(60) misses ~59.95!)
        d_in = 59.95 / math.sqrt(2.0)
        d_out = 60.05 / math.sqrt(2.0)
        pt_in = Point(-d_in, -d_in)
        pt_eq_exact = Point(-36.0, -48.0)  # exact 3-4-5 triangle: hypot(36, 48) == 60.0
        pt_out = Point(-d_out, -d_out)
        assert gc_inst.is_near_outer_ring(pt_in, 60.0) is True
        assert gc_inst.is_near_outer_ring(pt_eq_exact, 60.0) is False
        assert gc_inst.is_near_outer_ring(pt_out, 60.0) is False
        d_diag = 60.0 / math.sqrt(2.0)
        for probe in (pt_in, pt_eq_exact, pt_out, Point(-d_diag, -d_diag)):
            assert gc_inst.is_near_outer_ring(probe, 60.0) == (
                float(gc_inst.outer_ring.distance(probe)) < 60.0
            )

    def test_lighting_room_lum_indices_order_and_heatmap_unchanged(self) -> None:
        # L-shaped living room >= 25 m² triggers U0 fill; verify ordered IDs & rescaling
        l_pts = [
            Point2D(x_mm=0.0, y_mm=0.0),
            Point2D(x_mm=8000.0, y_mm=0.0),
            Point2D(x_mm=8000.0, y_mm=2500.0),
            Point2D(x_mm=2500.0, y_mm=2500.0),
            Point2D(x_mm=2500.0, y_mm=8000.0),
            Point2D(x_mm=0.0, y_mm=8000.0),
        ]
        room = _make_room("R_L", l_pts, rtype=RoomType.LIVING_ROOM, area_m2=33.75)
        bldg = _make_building([room])
        gc_inst = PlacementGeomCache(bldg)
        # Pre-populate unrelated device to verify indexing doesn't touch earlier devices
        other = _make_lum("DEV-L999", "R_OTHER", 0.0, 0.0, lumens=500, wattage=5.0)
        devices: list[PlacedDevice] = [other]
        flags = []
        seq = {"L": 0}

        def _next_dev(prefix: str) -> str:
            seq[prefix] = seq.get(prefix, 0) + 1
            return f"DEV-{prefix}{seq[prefix]}"

        out = _place_room_luminaires(
            room,
            gc_inst.room_polygon(room),
            None,
            [],
            2,
            15.0,
            1500,
            200,
            None,
            _next_dev,
            devices,
            flags,
            geom_cache=gc_inst,
        )
        assert devices[0] == other  # unrelated device never altered
        assert out.room_lum_ids == [d.device_id for d in devices[1:]]
        assert len(out.room_lum_ids) >= 2
        svg = render_lux_heatmap_svg_group(
            bldg, devices[1:], tx=lambda x: x * 0.1, ty=lambda y: y * 0.1, scale_px_per_mm=0.1
        )
        assert svg.startswith('  <g class="lux-heatmap"')
        assert "<rect " in svg
        assert svg.endswith("  </g>")


# =============================================================================
# P2-C1 — Incremental 2D Photometrics & PolarPhotometryProfile
# =============================================================================


class TestP2C1PhotometricsAndPolarProfile:
    @pytest.mark.parametrize("include_indirect", [True, False])
    @pytest.mark.parametrize("is_outdoor", [False, True])
    def test_incremental_grid_exact_parity_vs_fresh(
        self, include_indirect: bool, is_outdoor: bool
    ) -> None:
        room = _make_room(
            "R_OFF",
            _rect_pts(0.0, 0.0, 6000.0, 4000.0),
            rtype=RoomType.OPEN_OFFICE,
            area_m2=24.0,
            is_outdoor=is_outdoor,
        )
        lums = [
            _make_lum("L1", "R_OFF", 1500.0, 1200.0, lumens=3000, wattage=28.0),
            _make_lum(
                "L2",
                "R_OFF",
                4500.0,
                2800.0,
                lumens=0,  # falsy-or fallback to wattage * 105!
                wattage=0.0,  # falsy-or fallback to 15.0 W!
                mounting_h=0.0,  # falsy-or fallback to room.ceiling_height_mm!
                fixture_type="IP65 Vapour-Proof Batten",  # n_exp = 0.5
            ),
            _make_lum("L3", "R_OFF", 3000.0, 2000.0, lumens=2200, dtype=DeviceType.PENDANT_LIGHT),
        ]
        state = create_incremental_photometric_grid(
            room, lums[:1], grid_step_mm=250.0, include_indirect=include_indirect
        )
        for step_idx in range(1, len(lums)):
            state.add_luminaire(lums[step_idx])
            e_tot, avg_l, min_l, max_l, u0, u0_ok, _ = state.snapshot_stats()
            ref = evaluate_room_photometrics_2d(
                room, lums[: step_idx + 1], grid_step_mm=250.0, include_indirect=include_indirect
            )
            assert np.array_equal(e_tot, np.array(ref.lux_values, dtype=np.float64))
            assert (avg_l, min_l, max_l, u0, u0_ok) == (
                ref.avg_lux,
                ref.min_lux,
                ref.max_lux,
                ref.uniformity_u0,
                ref.u0_compliant,
            )
            # U0 is computed from already-rounded min_lux and avg_lux
            assert u0 == round(min_l / max(avg_l, 1e-6), 2)

        # Custom polar profile parity
        prof = BUILTIN_POLAR_PROFILES["office_panel_ugr19"]
        state_p = create_incremental_photometric_grid(
            room, lums[:1], grid_step_mm=300.0, polar_profile=prof
        )
        state_p.add_luminaire(lums[1])
        e_p, avg_p, min_p, max_p, u0_p, u0_ok_p, _ = state_p.snapshot_stats()
        ref_p = evaluate_room_photometrics_2d(
            room, lums[:2], grid_step_mm=300.0, polar_profile=prof
        )
        assert np.array_equal(e_p, np.array(ref_p.lux_values, dtype=np.float64))
        assert (avg_p, min_p, max_p, u0_p, u0_ok_p) == (
            ref_p.avg_lux,
            ref_p.min_lux,
            ref_p.max_lux,
            ref_p.uniformity_u0,
            ref_p.u0_compliant,
        )

    def test_invalid_polygon_buffer0_and_compute_ugr_false(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        bowtie = _make_room(
            "R_BOW",
            [
                Point2D(x_mm=0.0, y_mm=0.0),
                Point2D(x_mm=4000.0, y_mm=4000.0),
                Point2D(x_mm=4000.0, y_mm=0.0),
                Point2D(x_mm=0.0, y_mm=4000.0),
            ],
            rtype=RoomType.OPEN_OFFICE,
            area_m2=8.0,
        )
        lum = _make_lum("L1", "R_BOW", 1000.0, 2000.0)
        res_bow = evaluate_room_photometrics_2d(bowtie, [lum], grid_step_mm=400.0)
        assert res_bow.grid_points >= 1
        # raw_valid_room_polygon returns None for invalid raw polygon so buffer(0.0) runs
        assert PlacementGeomCache(_make_building([bowtie])).raw_valid_room_polygon(bowtie) is None

        # Verify compute_ugr=False truly skips compute_cie117_ugr and returns float 16.0
        import cyelec.solver.ies_ldt as ies_mod

        def _boom(**_kwargs: object) -> float:
            raise AssertionError("compute_cie117_ugr must not be called when compute_ugr=False")

        monkeypatch.setattr(ies_mod, "compute_cie117_ugr", _boom)
        room = _make_room("R_OK", _rect_pts(0.0, 0.0, 5000.0, 4000.0), rtype=RoomType.OPEN_OFFICE)
        res_no_ugr = evaluate_room_photometrics_2d(
            room, [_make_lum("L1", "R_OK", 2500.0, 2000.0)], compute_ugr=False
        )
        assert isinstance(res_no_ugr.ugr_estimated, float)
        assert res_no_ugr.ugr_estimated == 16.0
        assert res_no_ugr.ugr_target == 19.0
        assert res_no_ugr.ugr_compliant is True

    def test_plan_uniformity_fill_points_stable_tiebreak_and_spacing(self) -> None:
        # Perfectly symmetric square office with 1 center luminaire -> tests stable argsort parity
        room = _make_room("R_SYM", _rect_pts(0.0, 0.0, 6000.0, 6000.0), rtype=RoomType.OPEN_OFFICE)
        center = _make_lum("L1", "R_SYM", 3000.0, 3000.0, lumens=3200)
        fills, u0_b, u0_a = _plan_uniformity_fill_points(room, [center], max_extra=4)
        assert len(fills) >= 1
        assert u0_a > u0_b
        # Re-evaluating with returned rounded fill points matches final u0_a identically!
        trial = [center] + [
            _make_lum(f"F{i}", "R_SYM", p.x_mm, p.y_mm, lumens=3200) for i, p in enumerate(fills)
        ]
        ref_final = evaluate_room_photometrics_2d(
            room, trial, grid_step_mm=250.0, compute_ugr=False
        )
        assert ref_final.uniformity_u0 == u0_a
        # Deterministic lowest-index (bottom-left SW corner first in row-major y,x order)
        assert fills[0].x_mm < 3000.0 and fills[0].y_mm < 3000.0

        # min_spacing_mm <= 0.0 works safely without rejecting candidates
        fills_zero, _, _ = _plan_uniformity_fill_points(
            room, [center], max_extra=2, min_spacing_mm=0.0
        )
        assert len(fills_zero) >= 1
        assert len(_place_ceiling_luminaires(room, 4)) == 4

    def test_polar_profile_scalar_interp_exact_parity_and_edge_cases(self) -> None:
        rng = np.random.default_rng(42)
        test_gammas = np.concatenate(
            [
                np.array([-10.0, -0.0, 0.0, 90.0, 90.001, 180.0, float("-inf"), float("inf")]),
                np.linspace(-5.0, 95.0, 500),
                rng.uniform(-5.0, 100.0, 600),
            ]
        )
        for prof in BUILTIN_POLAR_PROFILES.values():
            vec = prof.intensity_cd_at_gamma(test_gammas, 3200.0)
            for g, ref_val in zip(test_gammas.tolist(), vec.tolist(), strict=True):
                got = prof.intensity_cd_scalar(g, 3200.0)
                assert got == ref_val, f"{prof.profile_id} g={g}: got={got!r} ref={ref_val!r}"

        # Non-zero right endpoints clamp strictly to 0.0 above 90.0° (NOT cd[-1]!)
        assert BUILTIN_POLAR_PROFILES["ip65_batten"].intensity_cd_scalar(90.0, 1000.0) == 18.0
        assert BUILTIN_POLAR_PROFILES["ip65_batten"].intensity_cd_scalar(90.001, 1000.0) == 0.0
        assert BUILTIN_POLAR_PROFILES["outdoor_bollard"].intensity_cd_scalar(90.0, 1000.0) == 10.0
        assert BUILTIN_POLAR_PROFILES["outdoor_bollard"].intensity_cd_scalar(90.001, 1000.0) == 0.0

        # Duplicate breakpoints, inf/nan/overflow, unsorted xp, len==1 NaN quirk
        edge_curves = [
            ((0.0, 0.0, 10.0), (100.0, 200.0, 300.0), [-1.0, 0.0, 5.0, 10.0, 11.0]),
            ((0.0, 10.0, 10.0, 20.0), (100.0, 200.0, 300.0, 400.0), [0.0, 10.0, 15.0, 20.0]),
            ((0.0, 10.0, 10.0), (100.0, 200.0, 300.0), [5.0, 10.0, 10.1]),
            ((10.0, 10.0), (100.0, 200.0), [9.0, 10.0, 11.0]),
            ((30.0,), (250.0,), [20.0, 30.0, 40.0, float("-inf"), float("inf"), float("nan")]),
            ((0.0, 10.0), (100.0, float("inf")), [0.0, 5.0, 10.0]),
            ((0.0, 10.0), (float("inf"), float("inf")), [0.0, 5.0, 10.0]),
            ((0.0, 10.0), (float("inf"), 100.0), [0.0, 5.0, 10.0]),
            ((0.0, 10.0), (float("-inf"), float("inf")), [0.0, 5.0, 10.0]),
            ((0.0, 10.0), (100.0, float("nan")), [0.0, 5.0, 10.0]),
            ((0.0, 1e-300), (-1e308, 1e308), [0.0, 5e-301, 1e-300]),
            ((20.0, 10.0, 30.0), (100.0, 200.0, 300.0), [5.0, 15.0, 25.0, 35.0]),
            ((0.0, float("nan"), 20.0), (100.0, 200.0, 300.0), [0.0, 10.0, 20.0]),
        ]
        for xp, fp, xs in edge_curves:
            p = PolarPhotometryProfile("e", "e", "builtin", 1000.0, 10.0, 0.1, xp, fp)
            for x in xs:
                ref = float(np.interp(x, xp, fp, left=fp[0], right=0.0))
                got = p.intensity_cd_scalar(x, 1000.0)
                if math.isnan(ref):
                    assert math.isnan(got), f"xp={xp} fp={fp} x={x}: expected nan got {got!r}"
                else:
                    assert got == ref, f"xp={xp} fp={fp} x={x}: got {got!r} != ref {ref!r}"

        # Empty raises IndexError; length mismatch raises ValueError
        empty_p = PolarPhotometryProfile("empty", "e", "builtin", 1000.0, 10.0, 0.1, (), ())
        with pytest.raises(IndexError):
            empty_p.intensity_cd_scalar(10.0, 1000.0)
        bad_len = PolarPhotometryProfile(
            "bad", "b", "builtin", 1000.0, 10.0, 0.1, (0.0, 10.0), (1.0,)
        )
        with pytest.raises(ValueError, match="same length"):
            bad_len.intensity_cd_scalar(5.0, 1000.0)

    def test_polar_profile_dataclass_purity_copy_and_pickle_protocols(self) -> None:
        fresh = PolarPhotometryProfile(
            profile_id="test_p",
            label="Test Profile",
            format_source="builtin",
            total_lumens=2000.0,
            input_watts=20.0,
            luminous_area_m2=0.1,
            v_angles_deg=(0.0, 45.0, 90.0),
            cd_per_klm=(400.0, 200.0, 0.0),
        )
        populated = copy.copy(fresh)
        # Populate cached_property entries on `populated` only
        _ = populated.intensity_cd_scalar(22.5, 1600.0)
        _ = populated.intensity_cd_at_gamma(np.array([0.0, 45.0], dtype=np.float64), 1600.0)

        assert populated._v_angles_arr.flags.writeable is False
        assert populated._cd_per_klm_arr.flags.writeable is False
        assert len(dataclasses.fields(populated)) == 8
        assert len(dataclasses.asdict(populated)) == 8
        assert len(dataclasses.astuple(populated)) == 8
        assert populated == fresh
        assert hash(populated) == hash(fresh)
        assert repr(populated) == repr(fresh)

        shallow = copy.copy(populated)
        deep = copy.deepcopy(populated)
        replaced = dataclasses.replace(populated, total_lumens=3000.0)
        assert shallow == fresh and deep == fresh
        assert replaced.total_lumens == 3000.0
        assert deep._v_angles_arr.flags.writeable is False

        for proto in range(pickle.HIGHEST_PROTOCOL + 1):
            blob = pickle.dumps(populated, protocol=proto)
            restored = pickle.loads(blob)
            assert restored == populated
            assert hash(restored) == hash(populated)
            assert "_v_angles_arr" not in restored.__dict__
            assert restored._v_angles_arr.flags.writeable is False
            assert restored._cd_per_klm_arr.flags.writeable is False
            assert restored.intensity_cd_scalar(22.5, 1600.0) == populated.intensity_cd_scalar(
                22.5, 1600.0
            )


# =============================================================================
# Iteration 2 Blocking Regression Tests (I1-F1, I1-F2)
# =============================================================================


class TestM3bIteration2Regressions:
    def test_exterior_ring_helper_corner_bisector_pass_b_parity(self) -> None:
        cases = [
            (
                _rect_pts(0.0, 0.0, 5000.0, 4500.0),
                (4880.0, 4380.0),
                (4540.0, 4500.0),
                180.0,
            ),
            (
                _rect_pts(0.0, 0.0, 4500.0, 2000.0),
                (120.0, 120.0),
                (0.0, 460.0),
                270.0,
            ),
            (
                _rect_pts(0.0, 0.0, 4500.0, 2000.0),
                (4380.0, 120.0),
                (4500.0, 460.0),
                90.0,
            ),
            (
                _rect_pts(0.0, 0.0, 4000.2, 3000.6),
                (3880.2, 2880.6),
                (3540.2, 3000.6),
                180.0,
            ),
        ]
        for pts, (qx, qy), (exp_x, exp_y), exp_ang in cases:
            poly = Polygon([(p.x_mm, p.y_mm) for p in pts])
            helper = _ExteriorRingHelper(poly)
            assert helper.project(qx, qy) == float(poly.exterior.project(Point(qx, qy)))

            room = _make_room("R1", pts)
            bldg = _make_building([room], db_xy=(2000.0, 1000.0))
            for use_cache in (False, True):
                devs = [
                    PlacedDevice(
                        device_id="SW1",
                        device_type=DeviceType.SWITCH,
                        room_id="R1",
                        location_mm=Point2D(x_mm=qx, y_mm=qy),
                        wall_angle_deg=0.0,
                        mounting_height_mm=1200.0,
                        label="SW1",
                    ),
                    PlacedDevice(
                        device_id="SK1",
                        device_type=DeviceType.SOCKET_TWIN,
                        room_id="R1",
                        location_mm=Point2D(x_mm=qx, y_mm=qy),
                        wall_angle_deg=0.0,
                        mounting_height_mm=300.0,
                        label="SK1",
                    ),
                ]
                cache = PlacementGeomCache(bldg) if use_cache else None
                out = _decollide_placed_devices(bldg, devs, [], geom_cache=cache)
                sk1 = next(d for d in out if d.device_id == "SK1")
                assert (sk1.location_mm.x_mm, sk1.location_mm.y_mm) == (exp_x, exp_y)
                assert sk1.wall_angle_deg == exp_ang

        # Shifted axis-aligned rectangle corner bisectors
        for k in range(1, 15):
            sh = round(0.1 * k, 1)
            poly_s = Polygon(
                [(sh, sh), (5000.0 + sh, sh), (5000.0 + sh, 4500.0 + sh), (sh, 4500.0 + sh)]
            )
            hs = _ExteriorRingHelper(poly_s)
            for bx, by in (
                (120.0 + sh, 120.0 + sh),
                (4880.0 + sh, 120.0 + sh),
                (4880.0 + sh, 4380.0 + sh),
                (120.0 + sh, 4380.0 + sh),
            ):
                assert hs.project(bx, by) == float(poly_s.exterior.project(Point(bx, by)))

        # Rotated rectangle corner bisectors
        w, h, inset = 5000.0, 4500.0, 120.0
        base_corners = [(0.0, 0.0), (w, 0.0), (w, h), (0.0, h)]
        base_queries = [
            (inset, inset),
            (w - inset, inset),
            (w - inset, h - inset),
            (inset, h - inset),
        ]
        for deg in range(1, 90, 5):
            rad = math.radians(deg)
            ca, sa = math.cos(rad), math.sin(rad)
            rot_poly = Polygon([(x * ca - y * sa, x * sa + y * ca) for x, y in base_corners])
            hr = _ExteriorRingHelper(rot_poly)
            for qx, qy in base_queries:
                rx, ry = qx * ca - qy * sa, qx * sa + qy * ca
                assert hr.project(rx, ry) == float(rot_poly.exterior.project(Point(rx, ry)))

    def test_exterior_ring_helper_subnormal_len_sq_underflow(self) -> None:
        coords = [
            (0.0, 0.0),
            (1e-165, 0.0),
            (5000.0, 0.0),
            (5000.0, 2000.0),
            (0.0, 2000.0),
        ]
        poly = Polygon(coords)
        assert poly.is_valid
        helper = _ExteriorRingHelper(poly)
        ext = poly.exterior
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            for qx, qy in (
                (0.0, 0.0),
                (5e-166, 0.0),
                (1e-165, 0.0),
                (2000.0, 0.0),
                (5e-166, 1.0),
                (5e-166, -1.0),
            ):
                assert helper.project(qx, qy) == float(ext.project(Point(qx, qy)))

        # All-subnormal polygon matches GEOS behavior without ZeroDivisionError
        tiny_poly = Polygon([(0.0, 0.0), (1e-165, 0.0), (1e-165, 1e-165), (0.0, 1e-165)])
        tiny_helper = _ExteriorRingHelper(tiny_poly)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            assert tiny_helper.project(1.0, 0.0) == float(
                tiny_poly.exterior.project(Point(1.0, 0.0))
            )
            with pytest.raises(GEOSException):
                tiny_helper.project(0.0, 0.0)

        # End-to-end Pass B _decollide_wall_devices completes without ZeroDivisionError
        room = _make_room("R_TINY", [Point2D(x_mm=x, y_mm=y) for x, y in coords], area_m2=10.0)
        bldg = _make_building([room], db_xy=(2500.0, 1000.0))
        devs = [
            PlacedDevice(
                device_id="SW1",
                device_type=DeviceType.SWITCH,
                room_id="R_TINY",
                location_mm=Point2D(x_mm=2000.0, y_mm=0.0),
                wall_angle_deg=0.0,
                mounting_height_mm=1200.0,
                label="SW1",
            ),
            PlacedDevice(
                device_id="S1",
                device_type=DeviceType.SOCKET_TWIN,
                room_id="R_TINY",
                location_mm=Point2D(x_mm=2000.0, y_mm=0.0),
                wall_angle_deg=0.0,
                mounting_height_mm=300.0,
                label="S1",
            ),
        ]
        _decollide_wall_devices(
            bldg, devs, {room.id: room}, {room.id: poly}, {}, telecom_override=None
        )
        assert (devs[1].location_mm.x_mm, devs[1].location_mm.y_mm) == (2340.0, 0.0)

    def test_exterior_ring_helper_closing_vertex_nonfinite_and_overflow(self) -> None:
        # ax + vx != bx rounding case: -1000.6 + (0.3 - (-1000.6)) != 0.3
        poly = Polygon([(0.3, 0.0), (2000.0, 0.0), (2000.0, 2000.0), (-1000.6, 2000.0)])
        helper = _ExteriorRingHelper(poly)
        assert helper.project(0.3, 0.0) == 0.0
        assert float(poly.exterior.project(Point(0.3, 0.0))) == 0.0

        # Non-finite and overflow coordinates delegate to LinearRing.project
        rect = Polygon([(0.0, 0.0), (5000.0, 0.0), (5000.0, 4000.0), (0.0, 4000.0)])
        rh = _ExteriorRingHelper(rect)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            for qx, qy in (
                (math.nan, 0.0),
                (math.inf, 0.0),
                (-math.inf, 0.0),
                (1e200, 1e200),
                (1e200, 0.0),
                (1e306, 0.0),
                (1e306, -1e306),
            ):
                with pytest.raises(GEOSException):
                    rect.exterior.project(Point(qx, qy))
                with pytest.raises(GEOSException):
                    rh.project(qx, qy)

            assert rh.project(1e150, 1e150) == float(rect.exterior.project(Point(1e150, 1e150)))

            # Polygon with len_sq == inf delegates directly to LinearRing.project
            huge_poly = Polygon([(0.0, 0.0), (1e200, 0.0), (1e200, 1e200), (0.0, 1e200)])
            huge_helper = _ExteriorRingHelper(huge_poly)
            for qx, qy in ((0.0, 0.0), (1.0, 1.0), (1e200, 0.0)):
                assert huge_helper.project(qx, qy) == float(
                    huge_poly.exterior.project(Point(qx, qy))
                )

            # Degenerate zero-perimeter non-empty ring and empty polygon
            zero_poly = Polygon([(5.0, 5.0), (5.0, 5.0), (5.0, 5.0)])
            zh = _ExteriorRingHelper(zero_poly)
            assert zh.project(10.0, 20.0) == 0.0
            with pytest.raises(GEOSException):
                zh.project(math.nan, 0.0)

        assert _ExteriorRingHelper(Polygon()).project(0.0, 0.0) == 0.0

    def test_geom_cache_is_near_outer_ring_empty_point_returns_false(self) -> None:
        room = _make_room("R1", _rect_pts(0.0, 0.0, 4000.0, 3000.0))
        bldg = _make_building([room], db_xy=(2000.0, 1500.0))
        cache = PlacementGeomCache(bldg)
        empty_pt = Point()
        for threshold in (60.0, 0.0, -10.0, math.inf, math.nan):
            assert cache.is_near_outer_ring(empty_pt, threshold_mm=threshold) is False


class TestM3bIteration3Regressions:
    """Strict append-only regression tests for I2-F1 / DEFECT-I2-1 Sterbenz subtraction fix."""

    def test_cgrs93_345_rotated_room_sterbenz_parity(self) -> None:
        from shapely.geometry import LineString

        from cyelec.spatial.placing.decollision import _point_to_segment_sq

        ox, oy = 200_000_000.0, 3_890_000_000.0
        rel_xy = [
            (0.0, 0.0),
            (3000.0, 4000.0),
            (-600.0, 6700.0),
            (-3600.0, 2700.0),
        ]
        shifted_xy = [
            (200_000_000.0, 3_890_000_000.0),
            (200_003_000.0, 3_890_004_000.0),
            (199_999_400.0, 3_890_006_700.0),
            (199_996_400.0, 3_890_002_700.0),
        ]
        poly_s = Polygon(shifted_xy)
        helper_s = _ExteriorRingHelper(poly_s)

        room_s = _make_room(
            "R1", [Point2D(x_mm=x, y_mm=y) for x, y in shifted_xy], area_m2=22.5
        )
        room_o = _make_room(
            "R1", [Point2D(x_mm=x, y_mm=y) for x, y in rel_xy], area_m2=22.5
        )
        bldg_s = _make_building(
            [room_s],
            db_xy=(199_999_700.0, 3_890_003_350.0),
            btype=BuildingType.APARTMENT_3BED_PLUS,
        )
        bldg_o = _make_building(
            [room_o],
            db_xy=(-300.0, 3350.0),
            btype=BuildingType.APARTMENT_3BED_PLUS,
        )
        geom_cache_s = PlacementGeomCache(bldg_s)

        # Binary64 representation of exact 0.1 mm rounded bisectors at y ~= 3.89e9 mm falls
        # ~0.2 ULP toward edge 0 (53.1 deg) for {102, 122, 152} and toward edge 3 (323.1 deg)
        # for {118, 123}; Iter 2 cancellation flipped all five by 90.0 deg.
        expected_angles = {
            102: 53.1,
            118: 323.1,
            122: 53.1,
            123: 323.1,
            152: 53.1,
        }
        e0_line = LineString([shifted_xy[0], shifted_xy[1]])
        e3_line = LineString([shifted_xy[3], shifted_xy[0]])

        for inset, exp_angle in expected_angles.items():
            qx = round(ox + inset * (-0.2), 1)
            qy = round(oy + inset * 1.4, 1)
            rx, ry = qx - ox, qy - oy  # Sterbenz-exact rebased binary64 query

            # 1. Exact _ExteriorRingHelper.project parity vs Shapely LinearRing.project
            assert helper_s.project(qx, qy) == float(poly_s.exterior.project(Point(qx, qy)))

            # 2. Exact _point_to_segment_sq parity on every shifted 3-4-5 edge vs origin-rebased
            for idx in range(4):
                nxt = (idx + 1) % 4
                d2_s = _point_to_segment_sq(qx, qy, *shifted_xy[idx], *shifted_xy[nxt])
                d2_o = _point_to_segment_sq(rx, ry, *rel_xy[idx], *rel_xy[nxt])
                assert d2_s == d2_o

            # 3. Exact compute_smart_wall_angle_deg parity vs origin-rebased & Shapely
            q_pt = Point(qx, qy)
            shapely_exp = 53.1 if e0_line.distance(q_pt) <= e3_line.distance(q_pt) else 323.1
            assert shapely_exp == exp_angle
            ang_s = compute_smart_wall_angle_deg(bldg_s, room_s, qx, qy)
            ang_o = compute_smart_wall_angle_deg(bldg_o, room_o, rx, ry)
            assert ang_s == ang_o == exp_angle

            # 4. Exact _decollide_placed_devices parity (geom_cache=None and PlacementGeomCache)
            base_devs_s = [
                PlacedDevice(
                    device_id="SW1",
                    device_type=DeviceType.SWITCH,
                    room_id="R1",
                    location_mm=Point2D(x_mm=qx, y_mm=qy),
                    wall_angle_deg=0.0,
                    mounting_height_mm=1200.0,
                    label="SW1",
                ),
                PlacedDevice(
                    device_id="SK1",
                    device_type=DeviceType.SOCKET_TWIN,
                    room_id="R1",
                    location_mm=Point2D(x_mm=qx, y_mm=qy),
                    wall_angle_deg=0.0,
                    mounting_height_mm=300.0,
                    label="SK1",
                ),
            ]
            devs_o = [
                PlacedDevice(
                    device_id="SW1",
                    device_type=DeviceType.SWITCH,
                    room_id="R1",
                    location_mm=Point2D(x_mm=rx, y_mm=ry),
                    wall_angle_deg=0.0,
                    mounting_height_mm=1200.0,
                    label="SW1",
                ),
                PlacedDevice(
                    device_id="SK1",
                    device_type=DeviceType.SOCKET_TWIN,
                    room_id="R1",
                    location_mm=Point2D(x_mm=rx, y_mm=ry),
                    wall_angle_deg=0.0,
                    mounting_height_mm=300.0,
                    label="SK1",
                ),
            ]
            out_o = _decollide_placed_devices(bldg_o, devs_o, [])
            exp_sig = [
                (
                    d.device_id,
                    round(ox + d.location_mm.x_mm, 1),
                    round(oy + d.location_mm.y_mm, 1),
                    d.wall_angle_deg,
                )
                for d in out_o
            ]
            for cache_arg in (None, geom_cache_s):
                out_s = _decollide_placed_devices(
                    bldg_s,
                    [d.model_copy(deep=True) for d in base_devs_s],
                    [],
                    geom_cache=cache_arg,
                )
                got_sig = [
                    (d.device_id, d.location_mm.x_mm, d.location_mm.y_mm, d.wall_angle_deg)
                    for d in out_s
                ]
                assert got_sig == exp_sig
                if inset == 122:
                    assert (qx, qy) == (199_999_975.6, 3_890_000_170.8)
                    assert out_s[0].wall_angle_deg == 53.1
                    assert (out_s[1].location_mm.x_mm, out_s[1].location_mm.y_mm) == (
                        200_000_277.2,
                        3_890_000_369.6,
                    )
                    assert out_s[1].wall_angle_deg == 53.1

        # Exact-integer 3-4-5 bisectors (multiples of 5 mm) all resolve to edge 0 (53.1 deg)
        for inset in (100, 120, 150):
            qx = ox + inset * (-0.2)
            qy = oy + inset * 1.4
            assert helper_s.project(qx, qy) == float(poly_s.exterior.project(Point(qx, qy)))
            assert compute_smart_wall_angle_deg(bldg_s, room_s, qx, qy) == 53.1

    def test_utm36n_chamfered_room_sterbenz_parity(self) -> None:
        from cyelec.spatial.placing.decollision import _point_to_segment_sq

        ux, uy = 530_000_000.0, 3_885_000_000.0

        # Case A: Axis-aligned room with exact-integer 3-4-5 chamfer edge (5000,2000)->(3500,4000)
        # Case B: 3-4-5 rotated 5-vertex chamfered room
        cases = [
            (
                [(0.0, 0.0), (5000.0, 0.0), (5000.0, 2000.0), (3500.0, 4000.0), (0.0, 4000.0)],
                [(ux + 5000.0 - 3 * k, uy + 2000.0 - k) for k in (31, 34, 39, 44, 49)],
            ),
            (
                [
                    (0.0, 0.0),
                    (3000.0, 4000.0),
                    (200.0, 6100.0),
                    (-1500.0, 5500.0),
                    (-3600.0, 2700.0),
                ],
                [
                    (round(ux + ins * (-0.2), 1), round(uy + ins * 1.4, 1))
                    for ins in (102, 118, 122)
                ],
            ),
        ]

        for rel_xy, queries in cases:
            shifted_xy = [(ux + x, uy + y) for x, y in rel_xy]
            poly_s = Polygon(shifted_xy)
            helper_s = _ExteriorRingHelper(poly_s)
            room_s = _make_room("R_UTM", [Point2D(x_mm=x, y_mm=y) for x, y in shifted_xy])
            room_o = _make_room("R_UTM", [Point2D(x_mm=x, y_mm=y) for x, y in rel_xy])
            bldg_s = _make_building([room_s], db_xy=(ux + 500.0, uy + 1500.0))
            bldg_o = _make_building([room_o], db_xy=(500.0, 1500.0))
            geom_cache_s = PlacementGeomCache(bldg_s)

            for qx, qy in queries:
                rx, ry = qx - ux, qy - uy
                assert helper_s.project(qx, qy) == float(poly_s.exterior.project(Point(qx, qy)))

                n_verts = len(rel_xy)
                for idx in range(n_verts):
                    nxt = (idx + 1) % n_verts
                    assert _point_to_segment_sq(
                        qx, qy, *shifted_xy[idx], *shifted_xy[nxt]
                    ) == _point_to_segment_sq(rx, ry, *rel_xy[idx], *rel_xy[nxt])

                assert compute_smart_wall_angle_deg(
                    bldg_s, room_s, qx, qy
                ) == compute_smart_wall_angle_deg(bldg_o, room_o, rx, ry)

                devs_o = [
                    PlacedDevice(
                        device_id="SW1",
                        device_type=DeviceType.SWITCH,
                        room_id="R_UTM",
                        location_mm=Point2D(x_mm=rx, y_mm=ry),
                        wall_angle_deg=0.0,
                        mounting_height_mm=1200.0,
                        label="SW1",
                    ),
                    PlacedDevice(
                        device_id="SK1",
                        device_type=DeviceType.SOCKET_TWIN,
                        room_id="R_UTM",
                        location_mm=Point2D(x_mm=rx, y_mm=ry),
                        wall_angle_deg=0.0,
                        mounting_height_mm=300.0,
                        label="SK1",
                    ),
                ]
                out_o = _decollide_placed_devices(bldg_o, devs_o, [])
                exp_sig = [
                    (
                        d.device_id,
                        round(ux + d.location_mm.x_mm, 1),
                        round(uy + d.location_mm.y_mm, 1),
                        d.wall_angle_deg,
                    )
                    for d in out_o
                ]
                for cache_arg in (None, geom_cache_s):
                    devs_s = [
                        PlacedDevice(
                            device_id="SW1",
                            device_type=DeviceType.SWITCH,
                            room_id="R_UTM",
                            location_mm=Point2D(x_mm=qx, y_mm=qy),
                            wall_angle_deg=0.0,
                            mounting_height_mm=1200.0,
                            label="SW1",
                        ),
                        PlacedDevice(
                            device_id="SK1",
                            device_type=DeviceType.SOCKET_TWIN,
                            room_id="R_UTM",
                            location_mm=Point2D(x_mm=qx, y_mm=qy),
                            wall_angle_deg=0.0,
                            mounting_height_mm=300.0,
                            label="SK1",
                        ),
                    ]
                    out_s = _decollide_placed_devices(
                        bldg_s, devs_s, [], geom_cache=cache_arg
                    )
                    got_sig = [
                        (d.device_id, d.location_mm.x_mm, d.location_mm.y_mm, d.wall_angle_deg)
                        for d in out_s
                    ]
                    assert got_sig == exp_sig

    def test_smart_wall_angle_150mm_exterior_cutoff_at_1e10_shifted_rotated_room(self) -> None:
        from shapely.geometry import LineString

        sx, sy = 1e10, 1e10
        seen_inward = 0
        seen_outward = 0

        for deg in (20.0, 293.0):
            ang = math.radians(deg)
            ca, sa = math.cos(ang), math.sin(ang)
            raw_xy = [(0.0, 0.0), (5000.0, 0.0), (5000.0, 4000.0), (0.0, 4000.0)]
            shifted_xy = [
                (sx + x * ca - y * sa, sy + x * sa + y * ca) for x, y in raw_xy
            ]
            rebased_xy = [(x - sx, y - sy) for x, y in shifted_xy]

            room_s = _make_room(
                "R1", [Point2D(x_mm=x, y_mm=y) for x, y in shifted_xy], area_m2=20.0
            )
            room_o = _make_room(
                "R1", [Point2D(x_mm=x, y_mm=y) for x, y in rebased_xy], area_m2=20.0
            )
            bldg_s = _make_building([room_s], db_xy=(sx, sy))
            bldg_o = _make_building([room_o], db_xy=(0.0, 0.0))
            edge0 = LineString([shifted_xy[0], shifted_xy[1]])

            for k in range(-10, 11):
                dist = 150.0 + k * 1.5e-7
                qx = sx + 2137.0 * ca + dist * sa
                qy = sy + 2137.0 * sa - dist * ca
                rx, ry = qx - sx, qy - sy

                ang_s = compute_smart_wall_angle_deg(bldg_s, None, qx, qy)
                ang_o = compute_smart_wall_angle_deg(bldg_o, None, rx, ry)
                assert ang_s == ang_o

                sh_dist = float(edge0.distance(Point(qx, qy)))
                is_inward = sh_dist <= 150.0
                expected_deg = (
                    round(deg % 360.0, 1) if is_inward else round((deg + 180.0) % 360.0, 1)
                )
                assert ang_s == expected_deg
                if is_inward:
                    seen_inward += 1
                else:
                    seen_outward += 1

        assert seen_inward > 0
        assert seen_outward > 0
