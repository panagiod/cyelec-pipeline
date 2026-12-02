"""DXF layer role classification, furniture hint matching & recursive INSERT explosion."""

from __future__ import annotations

import logging
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterator
from pathlib import Path
from typing import Literal

from ezdxf.entities.dxfgfx import DXFGraphic
from ezdxf.entities.insert import Insert

from cyelec.ingest.dxf_sanitize import read_dxf_resilient
from cyelec.models.building import (
    DxfLayerInfo,
    DxfLayerMapping,
)
from cyelec.text_clean import clean_utf8_text

_logger = logging.getLogger(__name__)


def _normalize_layer_upper(layer: str) -> str:
    """Uppercase and strip Greek/Latin accents ('Τοίχοι' -> 'ΤΟΙΧΟΙ', 'Πόρτες' -> 'ΠΟΡΤΕΣ')."""
    if layer.isascii():
        return layer.upper()
    decomposed = unicodedata.normalize("NFD", layer)
    stripped = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return stripped.upper()


_FurnitureKind = Literal[
    "bed",
    "tv",
    "sofa",
    "wardrobe",
    "dining_table",
    "kitchen_counter",
    "stove",
    "fridge",
]

_FURNITURE_TOKENS: tuple[tuple[_FurnitureKind, tuple[str, ...]], ...] = (
    ("bed", ("BED", "KING", "QUEEN", "CAMA", "ΚΡΕΒΑΤ")),
    ("tv", ("TV", "TELEVISION", "MEDIA", "ΤΗΛΕΟΡ")),
    ("sofa", ("SOFA", "COUCH", "LOUNGE_SEAT", "SILLON", "ΚΑΝΑΠ")),
    ("wardrobe", ("WARDROBE", "CLOSET", "CUPBOARD", "ARMARIO", "ΝΤΟΥΛΑΠ")),
    ("dining_table", ("DINING", "TABLE", "COMEDOR", "MESA", "ΤΡΑΠΕΖ")),
    ("stove", ("STOVE", "COOKER", "COOKTOP", "CKTOP", "HOB", "RANGE", "ESTUFA", "ΚΟΥΖΙΝΑ_ΕΣΤ")),
    ("fridge", ("FRIDGE", "REFRIG", "SNGREF", "DBLREF", "FREEZER", "NEVERA", "ΨΥΓΕΙ")),
    ("kitchen_counter", ("COUNTER", "ISLAND", "ISLA", "WORKTOP", "CABINET", "ΠΑΓΚ")),
)

# Short Cyprus/Greek architectural appliance callout letters (Ψ=fridge, ΠΛ=washer/dishwasher)
_APPLIANCE_CALLOUT_TOKENS: frozenset[str] = frozenset(
    {"ψ", "πλ", "θ", "η/σ", "wm", "dw", "w/m", "d/w"}
)
_FRIDGE_CALLOUT_TOKENS: frozenset[str] = frozenset({"ψ", "ψυγ", "fr"})


def _classify_furniture_hint(layer: str, block_hint: str | None) -> _FurnitureKind | None:
    """Detect architectural furniture/joinery blocks from block name or furniture layer."""
    combined = _normalize_layer_upper(f"{layer} {block_hint or ''}")
    if not combined.strip():
        return None
    for fkind, tokens in _FURNITURE_TOKENS:
        if any(tok in combined for tok in tokens):
            return fkind
    return None


_INSUNITS_TO_MM: dict[int, float] = {
    1: 25.4,  # Inches
    2: 304.8,  # Feet
    4: 1.0,  # Millimeters
    5: 10.0,  # Centimeters
    6: 1000.0,  # Meters
}

_ROOM_LAYER_TOKENS = ("A-ROOM", "ROOM", "SPACE", "AREA", "ZONE")
_WALL_LAYER_TOKENS = (
    "A-WALL",
    "WALL",
    "A-CORE",
    "CORE",
    "PARTIT",
    "A-PART",
    "PART-",
    "PART_",
    "ΤΟΙΧ",
    "TOIX",
    "TOICH",
    "ΔΟΜΗΣ",
    "ΟΠΤΟΠΛ",
    "ΜΠΕΤΟΝ",
    "ΣΚΥΡΟΔ",
    "ΚΟΛΩΝ",
    "ΥΠΟΣΤΥΛ",
    "MASONRY",
    "BRICK",
    "CONCRETE",
    "BLOCKWORK",
    "COLUMN",
    "MUR",
    "MURO",
    "PARED",
    "TABIQUE",
    "CLOISON",
    "WAND",
    "PARETE",
    "DUVAR",
    "MUUR",
)
_WALL_EXCLUSION_TOKENS = (
    "HATCH",
    "TEXT",
    "NOTE",
    "ANNO",
    "DIM",
    "LABEL",
    "FURN",
    "SYMB",
    "TAG",
    "DECOR",
    "APART",
    "CARPORT",
    "DEPAR",
)
_DOOR_LAYER_TOKENS = (
    "A-DOOR",
    "DOOR",
    "OPENING",
    "ΠΟΡΤ",
    "PORTES",
    "ΘΥΡ",
    "THYR",
    "PORTE",
    "TUER",
    "PORTA",
    "PUERT",
    "PUERYVENTA",
    "KAPI",
    "DEUR",
)
_DOOR_BLOCK_TOKENS: tuple[str, ...] = (
    "DOOR",
    "PUERTA",
    "PORTE",
    "PORTA",
    "TUER",
    "ΠΟΡΤ",
    "KAPI",
    "DEUR",
)


def _is_door_block_hint(hint_up: str) -> bool:
    """Return True if an AutoCAD INSERT block name represents an architectural door."""
    if not hint_up:
        return False
    norm_up = _normalize_layer_upper(hint_up)
    return (
        any(tok in norm_up for tok in _DOOR_BLOCK_TOKENS)
        or norm_up.startswith(("DR_", "DR-", "D0", "D1", "D2", "D3", "D4"))
        or "_DR" in norm_up
    )


_WIND_LAYER_TOKENS = (
    "A-WIND",
    "WIND",
    "GLAZ",
    "GLASS",
    "ALUM",
    "ΑΛΟΥΜ",
    "ΚΟΥΦ",
    "KOUF",
    "ΠΑΡΑΘ",
    "PARATH",
    "SLID",
    "MULLION",
    "CURTAIN",
    "FENETRE",
    "FENSTER",
    "FINESTRA",
    "VENTANA",
    "PENCERE",
    "RAAM",
)
_FIXT_LAYER_TOKENS = ("A-FIXT", "FIXT", "SANIT", "PLUMB", "BATH", "ΕΙΔΗ", "ΥΓΙΕΙΝ")
_TEXT_LAYER_TOKENS = (
    "A-TEXT",
    "TEXT",
    "TEXTE",
    "LABEL",
    "ANNO",
    "NOTE",
    "ROOM-TXT",
    "NAME",
    "IDEN",
    "BESCHR",
    "ΚΕΙΜ",
)
_DB_LAYER_TOKENS = ("A-DB", "E-DB", "E-BOARD", "BOARD", "DB", "PANEL", "ΠΙΝΑΚ")
_STAIR_LAYER_TOKENS = (
    "STAIR",
    "STEPS",
    "RAMP",
    "ΣΚΑΛ",
    "ΚΛΙΜΑΚ",
    "TREPP",
    "ESCAL",
    "SCALA",
    "MERDIVEN",
    "TRAP",
)

_LayerRole = Literal["rooms", "walls", "doors", "windows", "fixtures", "text", "db", "unknown"]


def _layer_matches(layer: str, tokens: tuple[str, ...]) -> bool:
    up = _normalize_layer_upper(layer)
    return any(tok in up for tok in tokens)


def _is_wall_layer(layer: str) -> bool:
    """Match architectural wall/structural layers while excluding WALL-HATCH / WALL-TEXT / APART."""
    up = _normalize_layer_upper(layer)
    if any(excl in up for excl in _WALL_EXCLUSION_TOKENS):
        return False
    return any(tok in up for tok in _WALL_LAYER_TOKENS)


def _is_text_layer(layer: str) -> bool:
    """Match architectural text/annotation layers while excluding TEXTURA/TEXTURE hatch layers."""
    up = _normalize_layer_upper(layer)
    if "TEXTUR" in up:
        return False
    return any(tok in up for tok in _TEXT_LAYER_TOKENS)


def _is_stair_layer(layer: str) -> bool:
    """Return True if a DXF layer name explicitly holds architectural staircase geometry."""
    return _layer_matches(layer, _STAIR_LAYER_TOKENS)


def _infer_layer_role(layer: str) -> _LayerRole:
    if _layer_matches(layer, _ROOM_LAYER_TOKENS):
        return "rooms"
    if _is_wall_layer(layer):
        return "walls"
    if _layer_matches(layer, _DOOR_LAYER_TOKENS):
        return "doors"
    if _layer_matches(layer, _WIND_LAYER_TOKENS):
        return "windows"
    if _layer_matches(layer, _FIXT_LAYER_TOKENS):
        return "fixtures"
    if _layer_matches(layer, _DB_LAYER_TOKENS):
        return "db"
    if _is_text_layer(layer):
        return "text"
    return "unknown"


def _role_matches(
    layer: str,
    role: _LayerRole,
    mapping: DxfLayerMapping | None,
) -> bool:
    """Match a layer name using explicit DxfLayerMapping when provided, else token heuristics."""
    if mapping is not None:
        explicit: list[str] = getattr(mapping, role, [])
        if explicit:
            norm = layer.strip().casefold()
            return any(norm == item.strip().casefold() for item in explicit)

    if role == "text":
        return _is_text_layer(layer)
    if role == "walls":
        return _is_wall_layer(layer)

    token_map: dict[str, tuple[str, ...]] = {
        "rooms": _ROOM_LAYER_TOKENS,
        "doors": _DOOR_LAYER_TOKENS,
        "windows": _WIND_LAYER_TOKENS,
        "fixtures": _FIXT_LAYER_TOKENS,
        "db": _DB_LAYER_TOKENS,
    }
    tokens = token_map.get(role)
    return _layer_matches(layer, tokens) if tokens else False


MAX_RESOLVED_DXF_ENTITIES = 200_000


def _iter_resolved_entities(
    entities: list[DXFGraphic],
    *,
    parent_layer: str | None = None,
    block_hint: str | None = None,
    depth: int = 0,
    max_depth: int = 4,
    max_entities: int = MAX_RESOLVED_DXF_ENTITIES,
    _emitted: list[int] | None = None,
) -> Iterator[tuple[DXFGraphic, str, str | None]]:
    """Yield primitives, recursively exploding AutoCAD INSERT blocks with Layer-0 inheritance."""
    counter = _emitted if _emitted is not None else [0]
    for ent in entities:
        if counter[0] >= max_entities:
            _logger.warning(
                "DXF INSERT explosion capped at %d entities to guard against CAD DoS.",
                max_entities,
            )
            return
        raw_layer = clean_utf8_text(str(ent.dxf.layer))
        eff_layer = (
            parent_layer if (parent_layer is not None and raw_layer in ("0", "")) else raw_layer
        )
        if isinstance(ent, Insert) and depth < max_depth:
            bname = clean_utf8_text(str(ent.dxf.name))
            try:
                virtual = list(ent.virtual_entities())
            except Exception:
                _logger.debug("Skipping non-explodable DXF INSERT block '%s'.", bname)
                continue
            yield from _iter_resolved_entities(
                virtual,
                parent_layer=eff_layer,
                block_hint=bname,
                depth=depth + 1,
                max_depth=max_depth,
                max_entities=max_entities,
                _emitted=counter,
            )
            if counter[0] >= max_entities:
                return
        else:
            counter[0] += 1
            yield ent, eff_layer, block_hint


def inspect_dxf_layers(dxf_path: Path) -> list[DxfLayerInfo]:
    """Inspect all layers in a DXF file with entity counts and inferred architectural roles."""
    if not dxf_path.is_file():
        raise FileNotFoundError(f"DXF file not found: {dxf_path}")
    doc, _recovered, _errs = read_dxf_resilient(dxf_path)
    msp = doc.modelspace()

    counts_by_layer: dict[str, Counter[str]] = defaultdict(Counter)
    for ent, eff_layer, _hint in _iter_resolved_entities(list(msp)):
        counts_by_layer[eff_layer][ent.dxftype()] += 1

    infos: list[DxfLayerInfo] = []
    for layer_name in sorted(counts_by_layer):
        type_counts = dict(sorted(counts_by_layer[layer_name].items()))
        infos.append(
            DxfLayerInfo(
                layer_name=layer_name,
                entity_count=sum(type_counts.values()),
                entity_types=type_counts,
                inferred_role=_infer_layer_role(layer_name),
            )
        )
    return infos
