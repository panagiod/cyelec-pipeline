"""Visual Verification Overlay Renderer, Clean CAD Preview & Deterministic Patch Engine.

Renders two inspection artifacts per reconstructed floor:
1. 45%-opacity Verification Overlay Diff over the original submitted plan with a 0..1000
   coordinate grid so both the Stage 3 Visual Critic VLM and the ETEK engineer can spot
   any missed room, misaligned wall, or missing BS 7671 Sec 701 wet fixture in 1 second.
2. Clean architectural CAD preview (white sheet, crisp double-weighted exterior/interior
   walls, doors, windows, wet fixtures, room labels & areas) for the 3-way UI toggle.
"""

from __future__ import annotations

import base64
import io
import math

from PIL import Image, ImageDraw

from cyelec.ingest.agent.reconstructor import FloorReconstructionDiagnostics
from cyelec.ingest.agent.schemas import CriticPatchOp, SemanticBuildingSpec, SemanticFloorSpec
from cyelec.ingest.agent.snap_axes import CroppedPlanContext, draw_ruler_grid
from cyelec.models.building import BuildingModel, Room, RoomType

_ROOM_FILL_RGBA: dict[str, tuple[int, int, int, int]] = {
    "wet": (56, 189, 248, 115),
    "sleep": (250, 204, 21, 105),
    "kitchen": (251, 146, 60, 110),
    "living": (74, 222, 128, 105),
    "circulation": (148, 163, 184, 105),
    "outdoor": (52, 211, 153, 90),
    "other": (167, 139, 250, 105),
}

_CAD_FILL_RGB: dict[str, tuple[int, int, int]] = {
    "wet": (224, 242, 254),
    "sleep": (254, 249, 195),
    "kitchen": (255, 237, 213),
    "living": (240, 253, 244),
    "circulation": (241, 245, 249),
    "outdoor": (236, 253, 245),
    "other": (245, 243, 255),
}


def _room_palette_key(room: Room) -> str:
    if room.is_wet_room or room.normalized_type in (
        RoomType.BATHROOM,
        RoomType.ENSUITE,
        RoomType.WC,
    ):
        return "wet"
    if room.is_outdoor or room.normalized_type == RoomType.VERANDA:
        return "outdoor"
    if room.normalized_type in (RoomType.BEDROOM, RoomType.MASTER_BEDROOM):
        return "sleep"
    if room.normalized_type in (RoomType.KITCHEN, RoomType.UTILITY):
        return "kitchen"
    if room.normalized_type in (
        RoomType.LIVING_ROOM,
        RoomType.KITCHEN_LIVING,
        RoomType.OPEN_OFFICE,
        RoomType.MEETING_ROOM,
    ):
        return "living"
    if room.normalized_type in (RoomType.CORRIDOR, RoomType.STAIRWELL, RoomType.COMMON_LOBBY):
        return "circulation"
    return "other"


def _cad_to_crop_px(
    x_mm: float,
    y_mm: float,
    diag: FloorReconstructionDiagnostics,
    crop_w: int,
    crop_h: int,
) -> tuple[float, float]:
    gx = (x_mm - diag.offset_x_mm + diag.origin_min_x_mm) / max(diag.mm_per_grid_x, 1e-6)
    gy = 1000.0 - (y_mm + diag.origin_min_y_mm) / max(diag.mm_per_grid_y, 1e-6)
    return (gx / 1000.0 * crop_w, gy / 1000.0 * crop_h)


def render_verification_overlay_pil(
    model: BuildingModel,
    diag: FloorReconstructionDiagnostics,
    floor: str,
    ctx: CroppedPlanContext,
    *,
    title: str = "",
    with_grid: bool = True,
) -> Image.Image:
    """Render a 45%-opacity room/wall/fixture verification overlay atop the original crop."""
    base = ctx.image.convert("RGBA")
    cw, ch = base.size
    layer = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    dr = ImageDraw.Draw(layer)

    floor_rooms = [r for r in model.rooms if r.floor == floor]
    floor_room_ids = {r.id for r in floor_rooms}

    for room in floor_rooms:
        pts = [_cad_to_crop_px(p.x_mm, p.y_mm, diag, cw, ch) for p in room.polygon_mm]
        if len(pts) < 3:
            continue
        fill_col = _ROOM_FILL_RGBA[_room_palette_key(room)]
        outline_col = (
            (217, 119, 6, 240) if room.detection_confidence != "high" else (6, 182, 212, 245)
        )
        dr.polygon(pts, fill=fill_col)
        closed = [*pts, pts[0]]
        dr.line(closed, fill=outline_col, width=3)

        for fx in room.fixtures:
            fx_pts = [_cad_to_crop_px(p.x_mm, p.y_mm, diag, cw, ch) for p in fx.polygon_mm]
            if len(fx_pts) >= 3:
                dr.polygon(fx_pts, fill=(239, 68, 68, 155), outline=(185, 28, 28, 255))

        cx = sum(p[0] for p in pts) / len(pts)
        cy = sum(p[1] for p in pts) / len(pts)
        tag = f"{room.raw_label[:18]}\n{room.area_m2:.1f}m2"
        dr.rectangle([cx - 46, cy - 15, cx + 46, cy + 15], fill=(255, 255, 255, 200))
        dr.text((cx - 42, cy - 12), tag, fill=(15, 23, 42, 255))

    for win in model.windows:
        if win.room_id not in floor_room_ids:
            continue
        p1 = _cad_to_crop_px(win.start.x_mm, win.start.y_mm, diag, cw, ch)
        p2 = _cad_to_crop_px(win.end.x_mm, win.end.y_mm, diag, cw, ch)
        dr.line([p1, p2], fill=(37, 99, 235, 255), width=5)

    for door in model.doors:
        if door.room_id not in floor_room_ids:
            continue
        hx, hy = _cad_to_crop_px(door.hinge.x_mm, door.hinge.y_mm, diag, cw, ch)
        dr.ellipse(
            [hx - 6, hy - 6, hx + 6, hy + 6], fill=(22, 163, 74, 235), outline=(255, 255, 255, 255)
        )

    composited = Image.alpha_composite(base, layer).convert("RGB")
    if title:
        tdr = ImageDraw.Draw(composited)
        tdr.rectangle([0, 0, cw, 24], fill=(15, 23, 42))
        tdr.text((8, 5), title[:110], fill=(248, 250, 252))
    return draw_ruler_grid(composited, step=50) if with_grid else composited


def render_clean_cad_preview_pil(
    model: BuildingModel,
    floor: str,
    *,
    size: tuple[int, int] = (1280, 900),
) -> Image.Image:
    """Render a crisp white-background CAD reconstruction preview for one floor."""
    w, h = size
    img = Image.new("RGB", (w, h), (255, 255, 255))
    dr = ImageDraw.Draw(img)

    floor_rooms = [r for r in model.rooms if r.floor == floor]
    if not floor_rooms:
        return img
    floor_room_ids = {r.id for r in floor_rooms}

    all_xs = [p.x_mm for r in floor_rooms for p in r.polygon_mm]
    all_ys = [p.y_mm for r in floor_rooms for p in r.polygon_mm]
    minx, maxx = min(all_xs), max(all_xs)
    miny, maxy = min(all_ys), max(all_ys)
    span_x = max(maxx - minx, 1000.0)
    span_y = max(maxy - miny, 1000.0)
    pad = 72.0
    scale = min((w - 2 * pad) / span_x, (h - 2 * pad) / span_y)
    ox = (w - span_x * scale) * 0.5
    oy = (h - span_y * scale) * 0.5

    def _pt(x_mm: float, y_mm: float) -> tuple[float, float]:
        return (ox + (x_mm - minx) * scale, h - (oy + (y_mm - miny) * scale))

    for room in floor_rooms:
        pts = [_pt(p.x_mm, p.y_mm) for p in room.polygon_mm]
        if len(pts) < 3:
            continue
        dr.polygon(pts, fill=_CAD_FILL_RGB[_room_palette_key(room)], outline=(51, 65, 85))
        for fx in room.fixtures:
            fx_pts = [_pt(p.x_mm, p.y_mm) for p in fx.polygon_mm]
            if len(fx_pts) >= 3:
                dr.polygon(fx_pts, fill=(254, 202, 202), outline=(220, 38, 38))

    for wall in model.walls:
        if not (
            minx - 500 <= wall.start.x_mm <= maxx + 500
            and minx - 500 <= wall.end.x_mm <= maxx + 500
        ):
            continue
        width_px = 5 if wall.is_exterior else 3
        col = (15, 23, 42) if wall.is_exterior else (51, 65, 85)
        dr.line(
            [_pt(wall.start.x_mm, wall.start.y_mm), _pt(wall.end.x_mm, wall.end.y_mm)],
            fill=col,
            width=width_px,
        )

    for win in model.windows:
        if win.room_id not in floor_room_ids:
            continue
        dr.line(
            [_pt(win.start.x_mm, win.start.y_mm), _pt(win.end.x_mm, win.end.y_mm)],
            fill=(37, 99, 235),
            width=6,
        )

    for door in model.doors:
        if door.room_id not in floor_room_ids:
            continue
        hx, hy = _pt(door.hinge.x_mm, door.hinge.y_mm)
        rad_px = max(8.0, min(32.0, door.width_mm * scale))
        ang = math.radians(door.angle_deg)
        lx = hx + math.cos(ang) * rad_px
        ly = hy - math.sin(ang) * rad_px
        dr.line([(hx, hy), (lx, ly)], fill=(22, 163, 74), width=3)
        dr.ellipse([hx - 4, hy - 4, hx + 4, hy + 4], fill=(22, 163, 74))

    for room in floor_rooms:
        c = room.centroid_mm()
        cx, cy = _pt(c.x_mm, c.y_mm)
        label = f"{room.raw_label[:20]}\n{room.area_m2:.1f} m2"
        dr.text((cx - 38, cy - 10), label, fill=(15, 23, 42))

    # Draw overall X and Y dimension bars
    x0_px, y_bot = _pt(minx, miny)
    x1_px, y_top = _pt(maxx, maxy)
    dim_y = min(h - 24.0, y_bot + 26.0)
    dr.line([(x0_px, dim_y), (x1_px, dim_y)], fill=(71, 85, 105), width=2)
    dr.text(((x0_px + x1_px) * 0.5 - 24, dim_y + 4), f"{span_x / 1000.0:.2f} m", fill=(15, 23, 42))
    dim_x = max(16.0, x0_px - 36.0)
    dr.line([(dim_x, y_top), (dim_x, y_bot)], fill=(71, 85, 105), width=2)
    dr.text((6, (y_top + y_bot) * 0.5 - 6), f"{span_y / 1000.0:.2f}m", fill=(15, 23, 42))

    total_m2 = sum(r.area_m2 for r in floor_rooms)
    header = (
        f"Clean Reconstructed CAD — Floor {floor} | {len(floor_rooms)} rooms | {total_m2:.1f} m2"
    )
    dr.rectangle([0, 0, w, 26], fill=(15, 23, 42))
    dr.text((12, 6), header, fill=(248, 250, 252))
    return img


def pil_to_jpeg_data_url(
    img: Image.Image,
    *,
    quality: int = 84,
    max_dim: int = 1400,
) -> str:
    """Encode a PIL image to a compact base64 JPEG data URL suitable for browser previews."""
    copy = img.convert("RGB")
    if max(copy.size) > max_dim:
        copy.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    copy.save(buf, format="JPEG", quality=quality, optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


def _find_floor(spec: SemanticBuildingSpec, floor: str) -> SemanticFloorSpec | None:
    for fl in spec.floors:
        if fl.floor == floor:
            return fl
    return spec.floors[0] if len(spec.floors) == 1 else None


def apply_critic_patches(
    spec: SemanticBuildingSpec,
    patches: list[CriticPatchOp],
) -> SemanticBuildingSpec:
    """Apply deterministic surgical CriticPatchOp edits to a deep copy of ``spec``."""
    updated = spec.model_copy(deep=True)
    for op in patches:
        fl = _find_floor(updated, op.floor)
        if fl is None:
            continue
        if op.op == "update_room_poly" and op.room_id and op.poly and len(op.poly) >= 3:
            for rm in fl.rooms:
                if rm.id == op.room_id:
                    rm.poly = [
                        (max(0.0, min(1000.0, float(x))), max(0.0, min(1000.0, float(y))))
                        for x, y in op.poly
                    ]
                    if op.room_type is not None:
                        rm.room_type = op.room_type
                    if op.raw_label is not None:
                        rm.raw_label = op.raw_label
                    break
        elif op.op == "reclassify_room" and op.room_id and op.room_type is not None:
            for rm in fl.rooms:
                if rm.id == op.room_id:
                    rm.room_type = op.room_type
                    if op.raw_label is not None:
                        rm.raw_label = op.raw_label
                    break
        elif op.op == "add_room" and op.room is not None:
            existing_ids = {r.id for r in fl.rooms}
            new_rm = op.room.model_copy(deep=True)
            if new_rm.id in existing_ids:
                idx = len(fl.rooms) + 1
                while f"R{idx}" in existing_ids:
                    idx += 1
                new_rm.id = f"R{idx}"
            fl.rooms.append(new_rm)
        elif op.op == "delete_room" and op.room_id and len(fl.rooms) > 1:
            fl.rooms = [r for r in fl.rooms if r.id != op.room_id]
        elif op.op == "add_fixture" and op.fixture is not None:
            fl.fixtures.append(op.fixture.model_copy(deep=True))
        elif op.op == "add_door" and op.door is not None:
            fl.doors.append(op.door.model_copy(deep=True))
        elif op.op == "add_window" and op.window is not None:
            fl.windows.append(op.window.model_copy(deep=True))
        elif op.op == "scale_multiplier" and op.factor is not None:
            for cal in fl.calibrations:
                cal.meters = max(0.2, min(240.0, cal.meters * op.factor))
            if fl.explicit_scale_denom is not None:
                scaled_denom = round(fl.explicit_scale_denom * op.factor)
                fl.explicit_scale_denom = max(10, min(500, scaled_denom))
    return updated
