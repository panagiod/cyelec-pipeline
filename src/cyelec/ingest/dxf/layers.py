"""DXF layer role classification, furniture hint matching & recursive INSERT explosion."""

from __future__ import annotations

import contextlib
import logging
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from functools import lru_cache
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


@lru_cache(maxsize=4096)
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


@lru_cache(maxsize=2048)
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


_ROLE_ROOMS = 1 << 0
_ROLE_WALLS = 1 << 1
_ROLE_DOORS = 1 << 2
_ROLE_WINDOWS = 1 << 3
_ROLE_FIXTURES = 1 << 4
_ROLE_TEXT = 1 << 5
_ROLE_DB = 1 << 6
_ROLE_STAIRS = 1 << 7
_ALL_MAPPING_ROLES_MASK = 0x7F
_LAYER_ROLE_CACHE_MAX_ENTRIES = 16_384

_ROLE_TO_BIT: dict[str, int] = {
    "rooms": _ROLE_ROOMS,
    "walls": _ROLE_WALLS,
    "doors": _ROLE_DOORS,
    "windows": _ROLE_WINDOWS,
    "fixtures": _ROLE_FIXTURES,
    "text": _ROLE_TEXT,
    "db": _ROLE_DB,
}
_MAPPING_ROLE_BITS: tuple[tuple[str, int], ...] = (
    ("rooms", _ROLE_ROOMS),
    ("walls", _ROLE_WALLS),
    ("doors", _ROLE_DOORS),
    ("windows", _ROLE_WINDOWS),
    ("fixtures", _ROLE_FIXTURES),
    ("text", _ROLE_TEXT),
    ("db", _ROLE_DB),
)


@lru_cache(maxsize=4096)
def _default_layer_role_mask(layer: str) -> int:
    """Compute heuristic role bitmask (all 7 mapping roles + stairs) with one NFD pass."""
    up = _normalize_layer_upper(layer)
    mask = 0
    if any(tok in up for tok in _ROOM_LAYER_TOKENS):
        mask |= _ROLE_ROOMS
    if not any(excl in up for excl in _WALL_EXCLUSION_TOKENS) and any(
        tok in up for tok in _WALL_LAYER_TOKENS
    ):
        mask |= _ROLE_WALLS
    if any(tok in up for tok in _DOOR_LAYER_TOKENS):
        mask |= _ROLE_DOORS
    if any(tok in up for tok in _WIND_LAYER_TOKENS):
        mask |= _ROLE_WINDOWS
    if any(tok in up for tok in _FIXT_LAYER_TOKENS):
        mask |= _ROLE_FIXTURES
    if "TEXTUR" not in up and any(tok in up for tok in _TEXT_LAYER_TOKENS):
        mask |= _ROLE_TEXT
    if any(tok in up for tok in _DB_LAYER_TOKENS):
        mask |= _ROLE_DB
    if any(tok in up for tok in _STAIR_LAYER_TOKENS):
        mask |= _ROLE_STAIRS
    return mask


@lru_cache(maxsize=512)
def _compile_explicit_layers(items: tuple[str, ...]) -> frozenset[str]:
    """Normalize explicit `DxfLayerMapping` layer entries using accent-sensitive casefold."""
    return frozenset(item.strip().casefold() for item in items)


class _LayerRoleCache:
    """Per-scan bounded layer -> role_bitmask resolver snapshotting DxfLayerMapping once."""

    __slots__ = ("_cache", "_default_keep_mask", "_explicit_roles")

    def __init__(self, mapping: DxfLayerMapping | None) -> None:
        explicit_roles: list[tuple[int, frozenset[str]]] = []
        override_mask = 0
        if mapping is not None:
            for role_name, bit in _MAPPING_ROLE_BITS:
                raw_items = getattr(mapping, role_name, ())
                if raw_items:
                    explicit_roles.append((bit, _compile_explicit_layers(tuple(raw_items))))
                    override_mask |= bit
        self._explicit_roles: tuple[tuple[int, frozenset[str]], ...] = tuple(explicit_roles)
        self._default_keep_mask: int = (_ALL_MAPPING_ROLES_MASK | _ROLE_STAIRS) & ~override_mask
        self._cache: dict[str, int] = {}

    def mask(self, layer: str) -> int:
        """Return the 8-bit role mask for `layer` (bits 0..6 mapping roles, bit 7 stairs)."""
        cached = self._cache.get(layer)
        if cached is not None:
            return cached
        result = _default_layer_role_mask(layer) & self._default_keep_mask
        if self._explicit_roles:
            norm = layer.strip().casefold()
            for bit, fset in self._explicit_roles:
                if norm in fset:
                    result |= bit
        if len(self._cache) < _LAYER_ROLE_CACHE_MAX_ENTRIES:
            self._cache[layer] = result
        return result


def _layer_matches(layer: str, tokens: tuple[str, ...]) -> bool:
    up = _normalize_layer_upper(layer)
    return any(tok in up for tok in tokens)


def _is_wall_layer(layer: str) -> bool:
    """Match architectural wall/structural layers while excluding WALL-HATCH / WALL-TEXT / APART."""
    return bool(_default_layer_role_mask(layer) & _ROLE_WALLS)


def _is_text_layer(layer: str) -> bool:
    """Match architectural text/annotation layers while excluding TEXTURA/TEXTURE hatch layers."""
    return bool(_default_layer_role_mask(layer) & _ROLE_TEXT)


def _is_stair_layer(layer: str) -> bool:
    """Return True if a DXF layer name explicitly holds architectural staircase geometry."""
    return bool(_default_layer_role_mask(layer) & _ROLE_STAIRS)


def _infer_layer_role(layer: str) -> _LayerRole:
    mask = _default_layer_role_mask(layer)
    if mask & _ROLE_ROOMS:
        return "rooms"
    if mask & _ROLE_WALLS:
        return "walls"
    if mask & _ROLE_DOORS:
        return "doors"
    if mask & _ROLE_WINDOWS:
        return "windows"
    if mask & _ROLE_FIXTURES:
        return "fixtures"
    if mask & _ROLE_DB:
        return "db"
    if mask & _ROLE_TEXT:
        return "text"
    return "unknown"


def _role_matches(
    layer: str,
    role: _LayerRole,
    mapping: DxfLayerMapping | None,
) -> bool:
    """Match a layer name using explicit DxfLayerMapping when provided, else token heuristics."""
    bit = _ROLE_TO_BIT.get(role, 0)
    if bit == 0:
        return False
    if mapping is not None:
        explicit: list[str] | tuple[str, ...] = getattr(mapping, role, ())
        if explicit:
            return layer.strip().casefold() in _compile_explicit_layers(tuple(explicit))
    return bool(_default_layer_role_mask(layer) & bit)


MAX_RESOLVED_DXF_ENTITIES = 200_000
_TRUNCATED_INSERT_ATTR = "_cyelec_insert_truncated"


def _clean_layer_cached(raw_name: str, memo: dict[str, str]) -> str:
    """Memoize `clean_utf8_text` on layer strings within a single explosion pass."""
    cleaned = memo.get(raw_name)
    if cleaned is not None:
        return cleaned
    cleaned = clean_utf8_text(raw_name)
    if len(memo) < _LAYER_ROLE_CACHE_MAX_ENTRIES:
        memo[raw_name] = cleaned
    return cleaned


def _iter_resolved_entities(
    entities: Iterable[DXFGraphic],
    *,
    parent_layer: str | None = None,
    block_hint: str | None = None,
    depth: int = 0,
    max_depth: int = 4,
    max_entities: int = MAX_RESOLVED_DXF_ENTITIES,
    _emitted: list[int] | None = None,
    _layer_memo: dict[str, str] | None = None,
    _last_ref: list[DXFGraphic | None] | None = None,
    _truncated_ref: list[bool] | None = None,
) -> Iterator[tuple[DXFGraphic, str, str | None]]:
    """Yield primitives, recursively exploding AutoCAD INSERT blocks with Layer-0 inheritance."""
    counter = _emitted if _emitted is not None else [0]
    layer_memo = _layer_memo if _layer_memo is not None else {}
    seq_len = len(entities) if isinstance(entities, list) else -1
    for idx, ent in enumerate(entities):
        if counter[0] >= max_entities:
            _logger.warning(
                "DXF INSERT explosion capped at %d entities to guard against CAD DoS.",
                max_entities,
            )
            if _truncated_ref is not None:
                _truncated_ref[0] = True
            return
        raw_layer = _clean_layer_cached(str(ent.dxf.layer), layer_memo)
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
            sub_last: list[DXFGraphic | None] | None = [None] if depth == 0 else _last_ref
            sub_trunc: list[bool] | None = [False] if depth == 0 else _truncated_ref
            yield from _iter_resolved_entities(
                virtual,
                parent_layer=eff_layer,
                block_hint=bname,
                depth=depth + 1,
                max_depth=max_depth,
                max_entities=max_entities,
                _emitted=counter,
                _layer_memo=layer_memo,
                _last_ref=sub_last,
                _truncated_ref=sub_trunc,
            )
            if depth == 0 and sub_trunc is not None and sub_trunc[0] and sub_last is not None:
                last_ent = sub_last[0]
                if last_ent is not None:
                    with contextlib.suppress(AttributeError, TypeError):
                        setattr(last_ent, _TRUNCATED_INSERT_ATTR, True)
            if counter[0] >= max_entities:
                if _truncated_ref is not None and (seq_len < 0 or idx + 1 < seq_len):
                    _truncated_ref[0] = True
                return
        else:
            counter[0] += 1
            if _last_ref is not None:
                _last_ref[0] = ent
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
