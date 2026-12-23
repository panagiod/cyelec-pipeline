"""Shared multi-floor BuildingModel combiner for DXF/DWG and multi-page vector PDF inputs."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from pathlib import Path

from cyelec.ingest.dxf.geometry import _infer_building_type
from cyelec.models.building import (
    BuildingModel,
    BuildingType,
    DistributionBoardAnchor,
    DoorOpening,
    FloorUnderlayRef,
    FurnitureItem,
    PlumbingFixture,
    Point2D,
    Room,
    SubBoardSpec,
    WallSegment,
    WindowOpening,
)
from cyelec.models.electrical import ReviewFlag, ReviewSeverity


def _shift_point(pt: Point2D, dx_mm: float) -> Point2D:
    return Point2D(x_mm=round(pt.x_mm + dx_mm, 2), y_mm=round(pt.y_mm, 2))


def combine_floor_models(
    floor_entries: Sequence[tuple[str, BuildingModel, Sequence[ReviewFlag], Path | None]],
    *,
    submain_lengths_m: dict[str, float] | None = None,
    project_name: str | None = None,
    building_type: BuildingType | None = None,
    pv_capacity_kva: float = 0.0,
    floor_gap_mm: float = 3000.0,
    flag_code: str = "MULTIFLOOR_DXF_COMBINED",
    source_kind_label: str = "DXF",
) -> tuple[BuildingModel, list[ReviewFlag]]:
    """Merge per-floor BuildingModels side-by-side into one multi-board BuildingModel."""
    if not floor_entries:
        raise ValueError("Provide at least one per-floor BuildingModel entry.")

    combined_rooms: list[Room] = []
    combined_walls: list[WallSegment] = []
    combined_doors: list[DoorOpening] = []
    combined_windows: list[WindowOpening] = []
    combined_underlay_lines: list[tuple[Point2D, Point2D]] = []
    sub_boards: list[SubBoardSpec] = []
    floor_underlays: list[FloorUnderlayRef] = []
    combined_flags: list[ReviewFlag] = []
    hasher = hashlib.sha256()

    cursor_x = 0.0
    mdb_location: Point2D | None = None

    for idx, (raw_floor, f_model, f_flags, src_path) in enumerate(floor_entries):
        floor = raw_floor.strip().upper() or f"F{idx}"
        hasher.update(f"{floor}:{f_model.source_sha256 or ''}".encode())
        combined_flags.extend(f_flags)

        all_x = [p.x_mm for r in f_model.rooms for p in r.polygon_mm]
        min_x = min(all_x) if all_x else 0.0
        max_x = max(all_x) if all_x else 10_000.0
        dx = cursor_x - min_x
        if src_path is not None and src_path.suffix.lower() == ".dxf":
            floor_underlays.append(
                FloorUnderlayRef(
                    floor=floor,
                    source_file=str(src_path),
                    dx_mm=round(dx, 2),
                    unit_scale_to_mm=f_model.source_unit_scale_to_mm,
                )
            )

        for r in f_model.rooms:
            new_rid = f"{floor}-{r.id}"
            shifted_fixts = [
                PlumbingFixture(
                    id=f"{floor}-{fx.id}",
                    room_id=new_rid,
                    fixture_type=fx.fixture_type,
                    polygon_mm=[_shift_point(p, dx) for p in fx.polygon_mm],
                )
                for fx in r.fixtures
            ]
            shifted_furn = [
                FurnitureItem(
                    id=f"{floor}-{fn.id}",
                    room_id=new_rid,
                    furniture_type=fn.furniture_type,
                    polygon_mm=[_shift_point(p, dx) for p in fn.polygon_mm],
                    centroid_mm=_shift_point(fn.centroid_mm, dx),
                )
                for fn in r.furniture
            ]
            label_with_floor = (
                r.raw_label if f"({floor})" in r.raw_label else f"{r.raw_label} ({floor})"
            )
            combined_rooms.append(
                r.model_copy(
                    update={
                        "id": new_rid,
                        "floor": floor,
                        "raw_label": label_with_floor,
                        "polygon_mm": [_shift_point(p, dx) for p in r.polygon_mm],
                        "fixtures": shifted_fixts,
                        "furniture": shifted_furn,
                    }
                )
            )

        for w in f_model.walls:
            combined_walls.append(
                w.model_copy(
                    update={
                        "id": f"{floor}-{w.id}",
                        "start": _shift_point(w.start, dx),
                        "end": _shift_point(w.end, dx),
                    }
                )
            )
        for d in f_model.doors:
            combined_doors.append(
                d.model_copy(
                    update={
                        "id": f"{floor}-{d.id}",
                        "room_id": f"{floor}-{d.room_id}",
                        "hinge": _shift_point(d.hinge, dx),
                    }
                )
            )
        for win in f_model.windows:
            combined_windows.append(
                win.model_copy(
                    update={
                        "id": f"{floor}-{win.id}",
                        "room_id": f"{floor}-{win.room_id}",
                        "start": _shift_point(win.start, dx),
                        "end": _shift_point(win.end, dx),
                    }
                )
            )
        for u0, u1 in f_model.arch_underlay_lines:
            combined_underlay_lines.append((_shift_point(u0, dx), _shift_point(u1, dx)))

        shifted_db = _shift_point(f_model.db_anchor.location_mm, dx)
        if mdb_location is None:
            mdb_location = Point2D(x_mm=max(0.0, shifted_db.x_mm - 500.0), y_mm=shifted_db.y_mm)

        default_len = 6.0 + 10.0 * idx
        sm_len = (
            submain_lengths_m.get(floor, default_len)
            if submain_lengths_m is not None
            else default_len
        )
        sub_boards.append(
            SubBoardSpec(
                board_id=f"DB-{floor}",
                floor=floor,
                parent_board_id="MDB",
                location_mm=shifted_db,
                submain_length_m=sm_len,
                is_three_phase=True,
            )
        )
        cursor_x = (max_x + dx) + floor_gap_mm

    inferred_mf = _infer_building_type(combined_rooms)
    resolved_type = building_type or (
        inferred_mf
        if inferred_mf
        in (
            BuildingType.APARTMENT_BLOCK,
            BuildingType.OFFICE,
            BuildingType.SHOP,
            BuildingType.WORKSHOP,
            BuildingType.INDUSTRIAL,
        )
        else BuildingType.INDEPENDENT_HOUSE
    )
    total_area = round(sum(r.area_m2 for r in combined_rooms), 4)
    floor_list = ", ".join(sb.floor for sb in sub_boards)

    combined_flags.append(
        ReviewFlag(
            code=flag_code,
            severity=ReviewSeverity.INFO,
            category="geometry",
            message=(
                f"Combined {len(sub_boards)} architectural floor {source_kind_label} file(s) "
                f"({floor_list}) into unified MDB -> "
                f"{', '.join(sb.board_id for sb in sub_boards)} hierarchy "
                f"({total_area:.1f} m² total)."
            ),
        )
    )

    if mdb_location is None:
        raise RuntimeError("Multi-floor ingestion completed without resolving an MDB location.")

    src_strs = [str(p) for _, _, _, p in floor_entries if p is not None]
    model = BuildingModel(
        project_name=project_name or f"Multi-Floor Building ({floor_list})",
        building_type=resolved_type,
        units="mm",
        total_floor_area_m2=total_area,
        rooms=combined_rooms,
        walls=combined_walls,
        doors=combined_doors,
        windows=combined_windows,
        db_anchor=DistributionBoardAnchor(id="MDB", location_mm=mdb_location),
        sub_boards=sub_boards if len(sub_boards) >= 2 else [],
        pv_capacity_kva=pv_capacity_kva,
        source_file=",".join(src_strs) if src_strs else None,
        source_sha256=hasher.hexdigest(),
        floor_underlays=floor_underlays,
        arch_underlay_lines=combined_underlay_lines,
    )
    return model, combined_flags
