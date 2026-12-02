"""Stampable R2018 DXF electrical overlay renderer (delegates to cyelec.render.dxf_layout)."""

from __future__ import annotations

from pathlib import Path

from ezdxf.document import Drawing
from ezdxf.lldxf.const import DXFError

from cyelec.models.spatial import Phase2DesignResult
from cyelec.render.dxf_layout.blocks import _ensure_iec_blocks
from cyelec.render.dxf_layout.paper_space import (
    _add_dxf_border_and_paper_space,
)
from cyelec.render.dxf_layout.routes import (
    _add_dxf_conduit_routes,
    _add_dxf_device_blocks,
    _add_dxf_wet_zones,
    _place_decollided_label,
)
from cyelec.render.dxf_layout.underlay import (
    ELECTRICAL_LAYERS,
    STAGE5_EXTRA_LAYERS,
    LayoutDiscipline,
    _build_multifloor_underlay_doc,
    _clone_underlay_to_r2018,
    _logger,
    _read_dxf_safe,
    _resolve_original_dxf_path,
)
from cyelec.synth.sample_plan import render_building_to_dxf
from cyelec.text_clean import clean_utf8_text


def render_electrical_layout_dxf(
    result: Phase2DesignResult,
    *,
    source_dxf_path: Path | None = None,
    discipline: LayoutDiscipline = "combined",
    force_clean_r2018: bool = False,
    allowed_underlay_dir: Path | None = None,
) -> Drawing:
    """Overlay IEC 60617 electrical blocks, offset conduits & true-scale ISO sheets onto DXF."""
    orig_path = _resolve_original_dxf_path(
        result,
        source_dxf_path,
        allowed_underlay_dir=allowed_underlay_dir,
    )
    preserved_underlay = False
    inv_scale = 1.0

    mf_doc = (
        _build_multifloor_underlay_doc(result, allowed_underlay_dir=allowed_underlay_dir)
        if orig_path is None
        else None
    )
    if mf_doc is not None:
        doc = mf_doc
        preserved_underlay = True
        inv_scale = 1.0
    elif orig_path is not None:
        try:
            raw_doc = _read_dxf_safe(orig_path)
            needs_clone = force_clean_r2018 or (raw_doc.dxfversion != "AC1032")
            if not needs_clone:
                try:
                    needs_clone = len(raw_doc.audit().errors) > 0
                except Exception:
                    needs_clone = True
            doc = _clone_underlay_to_r2018(raw_doc) if needs_clone else raw_doc
            preserved_underlay = True
            unit_scale = result.design.building.source_unit_scale_to_mm
            inv_scale = 1.0 / unit_scale if unit_scale > 0 else 1.0
        except (OSError, DXFError):
            doc = render_building_to_dxf(result.design.building)
    else:
        doc = render_building_to_dxf(result.design.building)

    def _s(v_mm: float) -> float:
        return v_mm * inv_scale

    for layer_name, color_idx in {**ELECTRICAL_LAYERS, **STAGE5_EXTRA_LAYERS}.items():
        if layer_name not in doc.layers:
            doc.layers.add(layer_name, color=color_idx)

    _ensure_iec_blocks(doc, inv_scale)
    msp = doc.modelspace()
    spatial = result.spatial

    # Mark DB1 / MDB and Sub-DB anchors cleanly with named CYELEC_DB block
    db_anchor = result.design.building.db_anchor
    db_anchors = [(db_anchor.id, db_anchor.location_mm)]
    for sb in result.design.building.sub_boards:
        db_anchors.append((sb.board_id, sb.location_mm))

    occupied_boxes: list[tuple[float, float, float, float]] = []
    # Seed occupied_boxes with existing architectural TEXT/MTEXT so E-* labels never overlap them
    for ent in msp:
        etype = ent.dxftype()
        if etype not in ("TEXT", "MTEXT"):
            continue
        try:
            ins = ent.dxf.insert
            ex, ey = float(ins.x), float(ins.y)
            if etype == "TEXT":
                txt = clean_utf8_text(str(ent.dxf.text or ""))
                th = max(float(getattr(ent.dxf, "height", 0.0) or _s(80.0)), _s(40.0))
            else:
                txt = clean_utf8_text(str(ent.plain_text() if hasattr(ent, "plain_text") else ""))
                th = max(float(getattr(ent.dxf, "char_height", 0.0) or _s(80.0)), _s(40.0))
            first_ln = txt.splitlines()[0] if txt else ""
            if not first_ln:
                continue
            tw = max(th * 0.65 * min(len(first_ln), 32), th * 2.0)
            n_lines = max(1, min(len(txt.splitlines()), 3))
            pad_a = _s(20.0)
            occupied_boxes.append(
                (ex - pad_a, ey - pad_a, ex + tw + pad_a, ey + th * 1.25 * n_lines + pad_a)
            )
        except Exception:
            _logger.debug("Skipping underlay text entity during label de-collision scan.")
            continue

    for db_id, db_pt in db_anchors:
        dx, dy = _s(db_pt.x_mm), _s(db_pt.y_mm)
        msp.add_blockref("CYELEC_DB", (dx, dy), dxfattribs={"layer": "E-TITLE"})
        occupied_boxes.append((dx - _s(240.0), dy - _s(130.0), dx + _s(240.0), dy + _s(130.0)))
        lbl_x, lbl_y = _place_decollided_label(dx, dy, db_id, _s(110.0), occupied_boxes, inv_scale)
        msp.add_text(db_id, dxfattribs={"layer": "E-TITLE", "height": _s(110.0)}).set_placement(
            (lbl_x, lbl_y)
        )

    _add_dxf_wet_zones(msp, spatial, inv_scale, discipline)
    room_floor, trunk_callout_anchors = _add_dxf_conduit_routes(
        doc, msp, result, inv_scale, discipline
    )
    _add_dxf_device_blocks(
        msp, spatial, inv_scale, discipline, room_floor, occupied_boxes, trunk_callout_anchors
    )
    _add_dxf_border_and_paper_space(doc, msp, result, inv_scale, discipline, preserved_underlay)
    return doc


def export_electrical_layout_dxf(
    result: Phase2DesignResult,
    out_path: Path,
    *,
    source_dxf_path: Path | None = None,
    discipline: LayoutDiscipline = "combined",
    allowed_underlay_dir: Path | None = None,
) -> Path:
    """Write stampable Phase 2 electrical overlay R2018 DXF with IEC blocks & true-scale sheets."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        doc = render_electrical_layout_dxf(
            result,
            source_dxf_path=source_dxf_path,
            discipline=discipline,
            allowed_underlay_dir=allowed_underlay_dir,
        )
        doc.saveas(str(out_path))
    except Exception:
        doc = render_electrical_layout_dxf(
            result,
            source_dxf_path=source_dxf_path,
            discipline=discipline,
            force_clean_r2018=True,
            allowed_underlay_dir=allowed_underlay_dir,
        )
        doc.saveas(str(out_path))
    return out_path


def export_discipline_layout_dxfs(
    result: Phase2DesignResult,
    out_dir: Path,
    *,
    source_dxf_path: Path | None = None,
) -> dict[str, Path]:
    """Export E-101 Lighting, E-102 Power, and combined coordination electrical_layout.dxf."""
    out_dir.mkdir(parents=True, exist_ok=True)
    return {
        "e101_lighting_dxf": export_electrical_layout_dxf(
            result,
            out_dir / "E101_lighting_layout.dxf",
            source_dxf_path=source_dxf_path,
            discipline="lighting",
        ),
        "e102_power_dxf": export_electrical_layout_dxf(
            result,
            out_dir / "E102_power_layout.dxf",
            source_dxf_path=source_dxf_path,
            discipline="power",
        ),
        "layout_dxf": export_electrical_layout_dxf(
            result,
            out_dir / "electrical_layout.dxf",
            source_dxf_path=source_dxf_path,
            discipline="combined",
        ),
    }


__all__ = [
    "ELECTRICAL_LAYERS",
    "LayoutDiscipline",
    "export_discipline_layout_dxfs",
    "export_electrical_layout_dxf",
    "render_electrical_layout_dxf",
]
