"""Stampable R2018 DXF electrical overlay renderer (delegates to cyelec.render.dxf_layout)."""

from __future__ import annotations

import contextlib
import io
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ezdxf.document import Drawing
from ezdxf.filemanagement import read as ezdxf_read
from ezdxf.layouts.layout import Modelspace
from ezdxf.lldxf.const import DXFError

from cyelec.models.spatial import Phase2DesignResult
from cyelec.render.building_dxf import render_building_to_dxf
from cyelec.render.dxf_layout.blocks import _ensure_iec_blocks
from cyelec.render.dxf_layout.paper_space import (
    _add_dxf_border_and_paper_space,
)
from cyelec.render.dxf_layout.routes import (
    OccupiedBoxIndex,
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
from cyelec.render.layers import apply_cad_layers_to_dxf_doc, ensure_custom_dxf_layers
from cyelec.text_clean import clean_utf8_text

_Box = tuple[float, float, float, float]
_LABEL_GRID_CELL_MM = 1000.0
_UNDERLAY_CACHE_MAX_ENTRIES = 2
_UNDERLAY_CACHE_MAX_CHARS = 64 * 1024 * 1024
_UNDERLAY_LOCK = threading.Lock()


@dataclass(frozen=True)
class _PreparedUnderlay:
    """Serialized, already-cloned R2018 underlay plus seeded architectural text boxes."""

    dxf_text: str
    preserved: bool
    inv_scale: float
    text_boxes: tuple[_Box, ...]


_UNDERLAY_CACHE: OrderedDict[tuple[object, ...], _PreparedUnderlay] = OrderedDict()


def _file_sig(path: Path) -> tuple[str, int, int] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return (str(path.resolve()), st.st_mtime_ns, st.st_size)


def _underlay_cache_key(
    result: Phase2DesignResult,
    orig_path: Path | None,
    force_clean_r2018: bool,
    allowed_underlay_dir: Path | None,
) -> tuple[object, ...] | None:
    allowed = str(allowed_underlay_dir) if allowed_underlay_dir is not None else ""
    bldg = result.design.building
    if orig_path is not None:
        sig = _file_sig(orig_path)
        if sig is None:
            return None
        return ("src", sig, force_clean_r2018, bldg.source_unit_scale_to_mm, allowed)
    refs: list[object] = []
    for ref in bldg.floor_underlays:
        p = Path(ref.source_file)
        sig = _file_sig(p) if p.is_file() else None
        refs.append((sig, ref.floor, ref.dx_mm, ref.unit_scale_to_mm))
    if len(refs) < 2:
        return None
    return ("mf", tuple(refs), allowed)


def _seed_text_boxes(msp: Modelspace, inv_scale: float) -> list[_Box]:
    """Collect padded boxes of architectural TEXT/MTEXT so E-* labels never overlap them."""

    def _s(v_mm: float) -> float:
        return v_mm * inv_scale

    boxes: list[_Box] = []
    for ent in msp.query("TEXT MTEXT"):
        etype = ent.dxftype()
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
            boxes.append(
                (ex - pad_a, ey - pad_a, ex + tw + pad_a, ey + th * 1.25 * n_lines + pad_a)
            )
        except Exception:
            _logger.debug("Skipping underlay text entity during label de-collision scan.")
            continue
    return boxes


def _load_underlay_doc(
    result: Phase2DesignResult,
    orig_path: Path | None,
    force_clean_r2018: bool,
    allowed_underlay_dir: Path | None,
) -> tuple[Drawing, bool, float]:
    """Read/clone the architect underlay (or synthesize one) exactly as the legacy path did."""
    mf_doc = (
        _build_multifloor_underlay_doc(result, allowed_underlay_dir=allowed_underlay_dir)
        if orig_path is None
        else None
    )
    if mf_doc is not None:
        return mf_doc, True, 1.0
    if orig_path is not None:
        try:
            raw_doc = _read_dxf_safe(orig_path)
            needs_clone = force_clean_r2018 or (raw_doc.dxfversion != "AC1032")
            if not needs_clone:
                try:
                    needs_clone = len(raw_doc.audit().errors) > 0
                except Exception:
                    needs_clone = True
            doc = _clone_underlay_to_r2018(raw_doc) if needs_clone else raw_doc
            unit_scale = result.design.building.source_unit_scale_to_mm
            return doc, True, (1.0 / unit_scale if unit_scale > 0 else 1.0)
        except (OSError, DXFError):
            pass
    return render_building_to_dxf(result.design.building), False, 1.0


def _prepare_underlay(
    result: Phase2DesignResult,
    orig_path: Path | None,
    force_clean_r2018: bool,
    allowed_underlay_dir: Path | None,
) -> tuple[Drawing, bool, float, list[_Box]]:
    """Return a private underlay Drawing, reusing a cached R2018 snapshot when the source is
    unchanged (same resolved path, mtime and size)."""
    key = _underlay_cache_key(result, orig_path, force_clean_r2018, allowed_underlay_dir)
    if key is not None:
        with _UNDERLAY_LOCK:
            hit = _UNDERLAY_CACHE.get(key)
            if hit is not None:
                _UNDERLAY_CACHE.move_to_end(key)
        if hit is not None:
            try:
                doc = ezdxf_read(io.StringIO(hit.dxf_text))
                return doc, hit.preserved, hit.inv_scale, list(hit.text_boxes)
            except Exception:
                _logger.debug("Cached underlay snapshot unreadable; rebuilding.")

    doc, preserved, inv_scale = _load_underlay_doc(
        result, orig_path, force_clean_r2018, allowed_underlay_dir
    )
    boxes = _seed_text_boxes(doc.modelspace(), inv_scale)
    if key is not None and preserved:
        try:
            buf = io.StringIO()
            doc.write(buf)
            text = buf.getvalue()
            if len(text) <= _UNDERLAY_CACHE_MAX_CHARS:
                snap = _PreparedUnderlay(text, preserved, inv_scale, tuple(boxes))
                with _UNDERLAY_LOCK:
                    _UNDERLAY_CACHE[key] = snap
                    _UNDERLAY_CACHE.move_to_end(key)
                    while len(_UNDERLAY_CACHE) > _UNDERLAY_CACHE_MAX_ENTRIES:
                        _UNDERLAY_CACHE.popitem(last=False)
        except Exception:
            _logger.debug("Underlay snapshot failed; continuing without cache.")
    return doc, preserved, inv_scale, boxes


def clear_underlay_cache() -> None:
    """Drop all cached underlay snapshots (tests / memory pressure)."""
    with _UNDERLAY_LOCK:
        _UNDERLAY_CACHE.clear()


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
    doc, preserved_underlay, inv_scale, text_boxes = _prepare_underlay(
        result, orig_path, force_clean_r2018, allowed_underlay_dir
    )

    def _s(v_mm: float) -> float:
        return v_mm * inv_scale

    for layer_name, color_idx in {**ELECTRICAL_LAYERS, **STAGE5_EXTRA_LAYERS}.items():
        if layer_name not in doc.layers:
            doc.layers.add(layer_name, color=color_idx)
    ensure_custom_dxf_layers(doc, result.design.cad_layers)

    _ensure_iec_blocks(doc, inv_scale)
    msp = doc.modelspace()
    spatial = result.spatial

    # Mark DB1 / MDB and Sub-DB anchors cleanly with named CYELEC_DB block
    db_anchor = result.design.building.db_anchor
    db_anchors = [(db_anchor.id, db_anchor.location_mm)]
    for sb in result.design.building.sub_boards:
        db_anchors.append((sb.board_id, sb.location_mm))

    # Seeded with existing architectural TEXT/MTEXT; spatial-hash indexed for O(1) probes.
    occupied_boxes = OccupiedBoxIndex(_s(_LABEL_GRID_CELL_MM), text_boxes)

    from cyelec.render.i18n import board_display_code

    for db_id, db_pt in db_anchors:
        dx, dy = _s(db_pt.x_mm), _s(db_pt.y_mm)
        db_disp = board_display_code(result.design, db_id)
        msp.add_blockref("CYELEC_DB", (dx, dy), dxfattribs={"layer": "E-TITLE"})
        occupied_boxes.append((dx - _s(240.0), dy - _s(130.0), dx + _s(240.0), dy + _s(130.0)))
        lbl_x, lbl_y = _place_decollided_label(
            dx, dy, db_disp, _s(110.0), occupied_boxes, inv_scale
        )
        msp.add_text(db_disp, dxfattribs={"layer": "E-TITLE", "height": _s(110.0)}).set_placement(
            (lbl_x, lbl_y)
        )

    _add_dxf_wet_zones(msp, spatial, inv_scale, discipline)
    room_floor, trunk_callout_anchors = _add_dxf_conduit_routes(
        doc, msp, result, inv_scale, discipline
    )
    _add_dxf_device_blocks(
        msp,
        spatial,
        inv_scale,
        discipline,
        room_floor,
        occupied_boxes,
        trunk_callout_anchors,
        cad_layers=result.design.cad_layers,
    )
    _add_dxf_border_and_paper_space(doc, msp, result, inv_scale, discipline, preserved_underlay)
    apply_cad_layers_to_dxf_doc(doc, result.design.cad_layers)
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


def _overlay_discipline_on_prepared_doc(
    doc: Drawing,
    result: Phase2DesignResult,
    *,
    preserved_underlay: bool,
    inv_scale: float,
    base_text_boxes: list[_Box],
    discipline: LayoutDiscipline,
) -> list[Any]:
    """Overlay discipline entities on a prepared doc and return newly added entities."""
    def _s(v_mm: float) -> float:
        return v_mm * inv_scale

    msp = doc.modelspace()
    spatial = result.spatial
    before_handles = {e.dxf.handle for e in msp if hasattr(e, "dxf") and e.dxf.hasattr("handle")}

    occupied_boxes = OccupiedBoxIndex(_s(_LABEL_GRID_CELL_MM), list(base_text_boxes))
    _add_dxf_wet_zones(msp, spatial, inv_scale, discipline)
    room_floor, trunk_callout_anchors = _add_dxf_conduit_routes(
        doc, msp, result, inv_scale, discipline
    )
    _add_dxf_device_blocks(
        msp,
        spatial,
        inv_scale,
        discipline,
        room_floor,
        occupied_boxes,
        trunk_callout_anchors,
        cad_layers=result.design.cad_layers,
    )
    _add_dxf_border_and_paper_space(doc, msp, result, inv_scale, discipline, preserved_underlay)
    apply_cad_layers_to_dxf_doc(doc, result.design.cad_layers)
    return [
        e for e in list(msp) if not (hasattr(e, "dxf") and e.dxf.handle in before_handles)
    ]


def export_phase3_discipline_dxfs(
    result: Phase2DesignResult,
    out_dir: Path,
    *,
    source_dxf_path: Path | None = None,
    allowed_underlay_dir: Path | None = None,
) -> dict[str, Path]:
    """Export all 4 Phase 3 discipline DXFs reusing a single parsed ezdxf underlay."""
    out_dir.mkdir(parents=True, exist_ok=True)
    targets: tuple[tuple[str, str, LayoutDiscipline], ...] = (
        ("layout_dxf", "electrical_layout.dxf", "combined"),
        ("e101_lighting_dxf", "E101_lighting_layout.dxf", "lighting"),
        ("e102_power_dxf", "E102_power_layout.dxf", "power"),
        ("e103_elv_dxf", "E103_elv_layout.dxf", "elv"),
    )
    try:
        orig_path = _resolve_original_dxf_path(
            result,
            source_dxf_path,
            allowed_underlay_dir=allowed_underlay_dir,
        )
        doc, preserved_underlay, inv_scale, text_boxes = _prepare_underlay(
            result, orig_path, False, allowed_underlay_dir
        )

        def _s(v_mm: float) -> float:
            return v_mm * inv_scale

        for layer_name, color_idx in {**ELECTRICAL_LAYERS, **STAGE5_EXTRA_LAYERS}.items():
            if layer_name not in doc.layers:
                doc.layers.add(layer_name, color=color_idx)
        ensure_custom_dxf_layers(doc, result.design.cad_layers)
        _ensure_iec_blocks(doc, inv_scale)

        msp = doc.modelspace()
        db_anchor = result.design.building.db_anchor
        db_anchors = [(db_anchor.id, db_anchor.location_mm)]
        for sb in result.design.building.sub_boards:
            db_anchors.append((sb.board_id, sb.location_mm))

        shared_boxes = OccupiedBoxIndex(_s(_LABEL_GRID_CELL_MM), text_boxes)
        from cyelec.render.i18n import board_display_code

        for db_id, db_pt in db_anchors:
            dx, dy = _s(db_pt.x_mm), _s(db_pt.y_mm)
            db_disp = board_display_code(result.design, db_id)
            msp.add_blockref("CYELEC_DB", (dx, dy), dxfattribs={"layer": "E-TITLE"})
            shared_boxes.append((dx - _s(240.0), dy - _s(130.0), dx + _s(240.0), dy + _s(130.0)))
            lbl_x, lbl_y = _place_decollided_label(
                dx, dy, db_disp, _s(110.0), shared_boxes, inv_scale
            )
            msp.add_text(
                db_disp, dxfattribs={"layer": "E-TITLE", "height": _s(110.0)}
            ).set_placement((lbl_x, lbl_y))

        base_text_boxes = list(shared_boxes)
        base_layout_names = set(doc.layouts.names())
        outputs: dict[str, Path] = {}
        for key, filename, disc in targets:
            added_entities = _overlay_discipline_on_prepared_doc(
                doc,
                result,
                preserved_underlay=preserved_underlay,
                inv_scale=inv_scale,
                base_text_boxes=base_text_boxes,
                discipline=disc,
            )
            out_path = out_dir / filename
            doc.saveas(str(out_path))
            outputs[key] = out_path
            # Cleanly strip discipline-specific entities & paper-space layouts before next sheet
            for ent in added_entities:
                with contextlib.suppress(Exception):
                    msp.delete_entity(ent)
            for lname in list(doc.layouts.names()):
                if lname not in base_layout_names:
                    with contextlib.suppress(Exception):
                        doc.layouts.delete(lname)
        return outputs
    except Exception:
        return {
            key: export_electrical_layout_dxf(
                result,
                out_dir / filename,
                source_dxf_path=source_dxf_path,
                discipline=disc,
                allowed_underlay_dir=allowed_underlay_dir,
            )
            for key, filename, disc in targets
        }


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
    "export_phase3_discipline_dxfs",
    "render_electrical_layout_dxf",
]
