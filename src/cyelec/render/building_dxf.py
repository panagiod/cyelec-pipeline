"""AutoCAD R2018 architectural DXF renderer for canonical BuildingModel instances.

Lives in `cyelec.render` so production renderers (`render/layout_dxf.py`) and ingestion
modules (`ingest/pdf_preflight.py`, `ingest/agent/reconstructor.py`) never depend on the
synthetic test-fixture generator package (`cyelec.synth`).
"""

from __future__ import annotations

import math

from ezdxf.document import Drawing
from ezdxf.filemanagement import new as new_dxf

from cyelec.models.building import BuildingModel

STANDARD_LAYERS: dict[str, int] = {
    "A-WALL": 7,  # White / Black
    "A-ROOM": 8,  # Grey closed room polygons
    "A-DOOR": 3,  # Green doors & swing arcs
    "A-WIND": 4,  # Cyan windows
    "A-FIXT": 5,  # Blue plumbing fixtures (bathtub, shower tray, etc.)
    "A-TEXT": 2,  # Yellow bilingual Greek + English labels
    "A-DB": 1,  # Red main distribution board anchor (DB1)
}


def render_building_to_dxf(building: BuildingModel) -> Drawing:
    """Create an R2018 DXF document (millimetres, $INSUNITS=4) from a BuildingModel."""
    doc = new_dxf("R2018", setup=True)
    doc.header["$INSUNITS"] = 4  # Millimeters
    doc.header["$MEASUREMENT"] = 1  # Metric

    for layer_name, color_idx in STANDARD_LAYERS.items():
        if layer_name not in doc.layers:
            doc.layers.add(layer_name, color=color_idx)

    msp = doc.modelspace()

    # 1. Closed room polygons + bilingual room labels
    for room in building.rooms:
        pts = [(p.x_mm, p.y_mm) for p in room.polygon_mm]
        msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": "A-ROOM"})

        centroid = room.centroid_mm()
        label = f"{room.raw_label}\\P({room.area_m2:.2f} m²)"
        mtext = msp.add_mtext(
            label,
            dxfattribs={"layer": "A-TEXT", "char_height": 180.0},
        )
        mtext.set_location((centroid.x_mm, centroid.y_mm), attachment_point=5)

        # Plumbing fixtures inside room
        for fixt in room.fixtures:
            fpts = [(p.x_mm, p.y_mm) for p in fixt.polygon_mm]
            msp.add_lwpolyline(fpts, close=True, dxfattribs={"layer": "A-FIXT"})
            fx = sum(p.x_mm for p in fixt.polygon_mm) / len(fixt.polygon_mm)
            fy = sum(p.y_mm for p in fixt.polygon_mm) / len(fixt.polygon_mm)
            ftext = msp.add_text(
                fixt.fixture_type.upper(),
                dxfattribs={"layer": "A-FIXT", "height": 90.0},
            )
            ftext.set_placement((fx, fy))

    # 2. Architectural walls
    for wall in building.walls:
        msp.add_line(
            (wall.start.x_mm, wall.start.y_mm),
            (wall.end.x_mm, wall.end.y_mm),
            dxfattribs={"layer": "A-WALL", "lineweight": 35 if wall.is_exterior else 25},
        )

    # 3. Doors (leaf line + 90-degree swing arc)
    for door in building.doors:
        hx, hy = door.hinge.x_mm, door.hinge.y_mm
        open_angle = door.angle_deg + (90.0 if door.swing_dir == "ccw" else -90.0)
        rad = math.radians(open_angle)
        leaf_end = (hx + door.width_mm * math.cos(rad), hy + door.width_mm * math.sin(rad))
        msp.add_line((hx, hy), leaf_end, dxfattribs={"layer": "A-DOOR"})

        if door.swing_dir == "ccw":
            start_ang = door.angle_deg % 360.0
            end_ang = (door.angle_deg + 90.0) % 360.0
        else:
            start_ang = (door.angle_deg - 90.0) % 360.0
            end_ang = door.angle_deg % 360.0

        msp.add_arc(
            center=(hx, hy),
            radius=door.width_mm,
            start_angle=start_ang,
            end_angle=end_ang,
            dxfattribs={"layer": "A-DOOR"},
        )

    # 4. Windows (double parallel line marker)
    for win in building.windows:
        msp.add_line(
            (win.start.x_mm, win.start.y_mm),
            (win.end.x_mm, win.end.y_mm),
            dxfattribs={"layer": "A-WIND", "lineweight": 30},
        )

    # 5. Distribution Board anchor (DB1)
    dbx = building.db_anchor.location_mm.x_mm
    dby = building.db_anchor.location_mm.y_mm
    half_w, half_h = 250.0, 120.0
    db_rect = [
        (dbx - half_w, dby - half_h),
        (dbx + half_w, dby - half_h),
        (dbx + half_w, dby + half_h),
        (dbx - half_w, dby + half_h),
    ]
    msp.add_lwpolyline(db_rect, close=True, dxfattribs={"layer": "A-DB"})
    msp.add_line(
        (dbx - half_w, dby - half_h),
        (dbx + half_w, dby + half_h),
        dxfattribs={"layer": "A-DB"},
    )
    db_text = msp.add_text(
        building.db_anchor.id,
        dxfattribs={"layer": "A-DB", "height": 160.0},
    )
    db_text.set_placement((dbx - 180.0, dby - 320.0))

    return doc
