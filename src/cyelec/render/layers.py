"""Canonical AutoCAD/ISO CAD layer registry, device/conduit classification & export baking.

Provides a single source of truth mapping devices, conduits, architectural geometry,
and custom user layers across:
  1. Interactive SVG floorplans (`data-cad-layer` + backward-compatible `data-layer`)
  2. Exported SVG & WeasyPrint PDF deliverables (visibility, printable, opacity, color)
  3. Exported R2018 AutoCAD DXF layer tables (ON/OFF, lock, plot flag, RGB color & custom layers)
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ezdxf.document import Drawing

from cyelec.models.electrical import (
    CadLayerConfig,
    CadLayerStyleOverride,
    CircuitCategory,
    CustomCadLayerSpec,
)
from cyelec.models.spatial import (
    ELV_DEVICE_TYPES,
    LIGHTING_DEVICE_TYPES,
    DeviceType,
)

_SAFE_LAYER_ID_RE = re.compile(r"[^A-Za-z0-9_:-]+")
_SAFE_DXF_LAYER_RE = re.compile(r"[^A-Za-z0-9_-]+")
_HEX_COLOR_RE = re.compile(r"^#([0-9A-Fa-f]{6})$")

_SWITCH_DEVICE_TYPES: frozenset[DeviceType] = frozenset(
    {
        DeviceType.SWITCH,
        DeviceType.DIMMER_SWITCH,
        DeviceType.FAN_ISOLATOR_3P,
        DeviceType.STAIRCASE_PUSHBUTTON,
    }
)

_SOCKET_DEVICE_TYPES: frozenset[DeviceType] = frozenset(
    {
        DeviceType.SOCKET_TWIN,
        DeviceType.SHAVER_SOCKET,
        DeviceType.EXTERIOR_SOCKET_IP65,
    }
)

_HVAC_DEVICE_TYPES: frozenset[DeviceType] = frozenset(
    {
        DeviceType.SPLIT_AC,
        DeviceType.ROOM_THERMOSTAT,
        DeviceType.HEAT_PUMP_OUTDOOR,
        DeviceType.HEAT_PUMP_HYDROBOX,
        DeviceType.UFH_MANIFOLD,
        DeviceType.VRV_OUTDOOR,
        DeviceType.VRV_INDOOR_ISOLATOR,
        DeviceType.EXHAUST_FAN,
        DeviceType.CO_JET_FAN,
    }
)

_BOARD_ANCHOR_DEVICE_TYPES: frozenset[DeviceType] = frozenset(
    {
        DeviceType.EAC_METER_CABINET,
        DeviceType.EARTH_PIT,
        DeviceType.EV_SUB_DB,
        DeviceType.POOL_SUB_DB,
    }
)

_LIGHTING_CIRCUIT_CATEGORIES: frozenset[CircuitCategory] = frozenset(
    {
        CircuitCategory.LIGHTING,
        CircuitCategory.EMERGENCY_LIGHTING,
    }
)

_POWER_SOCKET_CATEGORIES: frozenset[CircuitCategory] = frozenset(
    {
        CircuitCategory.SOCKET_RING,
        CircuitCategory.SOCKET_RADIAL,
    }
)

_ELV_CIRCUIT_CATEGORIES: frozenset[CircuitCategory] = frozenset(
    {
        CircuitCategory.FIRE_ALARM,
        CircuitCategory.ELV_POWER,
        CircuitCategory.KNX_BUS,
        CircuitCategory.SMOKE_DETECTION,
    }
)


@dataclass(frozen=True)
class BuiltinCadLayerDef:
    """Canonical metadata for a built-in CyElec CAD layer."""

    id: str
    code: str
    group: str
    legacy_layer: str
    default_color: str
    dxf_layers: tuple[str, ...]


BUILTIN_CAD_LAYERS: tuple[BuiltinCadLayerDef, ...] = (
    # Architecture
    BuiltinCadLayerDef("arch_underlay", "A-UNDERLAY", "arch", "arch_underlay", "#94a3b8", ()),
    BuiltinCadLayerDef(
        "rooms", "A-AREA", "arch", "rooms", "#cbd5e1", ("A-AREA", "A-ROOM", "ROOMS")
    ),
    BuiltinCadLayerDef("walls", "A-WALL", "arch", "walls", "#1e293b", ("A-WALL", "WALLS")),
    BuiltinCadLayerDef(
        "openings",
        "A-DOOR-WIN",
        "arch",
        "openings",
        "#0284c7",
        ("A-DOOR", "A-WIND", "DOORS", "WINDOWS"),
    ),
    BuiltinCadLayerDef(
        "furniture",
        "A-FURN-FIXT",
        "arch",
        "furniture",
        "#94a3b8",
        ("A-FURN", "A-FIXT", "FURNITURE"),
    ),
    BuiltinCadLayerDef(
        "labels_rooms", "A-ANNO-ROOM", "arch", "labels", "#334155", ("A-ANNO-ROOM", "A-TEXT")
    ),
    # Electrical Devices
    BuiltinCadLayerDef("e_lighting", "E-LITE", "devices", "lighting", "#b7791f", ("E-LITE",)),
    BuiltinCadLayerDef("e_switches", "E-SWIT", "devices", "lighting", "#15803d", ("E-SWIT",)),
    BuiltinCadLayerDef("e_sockets", "E-SOCK", "devices", "power", "#0f766e", ("E-SOCK",)),
    BuiltinCadLayerDef("e_hvac", "E-AC", "devices", "power", "#1d4ed8", ("E-AC",)),
    BuiltinCadLayerDef("e_appliances", "E-APPL", "devices", "power", "#7e22ce", ("E-APPL",)),
    BuiltinCadLayerDef("e_boards", "E-DB-EARTHING", "devices", "power", "#dc2626", ("E-EARTHING",)),
    BuiltinCadLayerDef(
        "e_elv",
        "E-ELV-FIRE",
        "devices",
        "elv",
        "#4f46e5",
        ("E-ELV-DATA", "E-ELV-SEC", "E-ELV-SMOKE", "E-KNX"),
    ),
    # Conduits, Wiring & Circuit Tags
    BuiltinCadLayerDef(
        "e_cond_lighting",
        "E-COND-LITE",
        "wiring",
        "conduits",
        "#16a34a",
        ("E-SWIT-LEG", "E-COND-LITE"),
    ),
    BuiltinCadLayerDef(
        "e_cond_power", "E-COND-PWR", "wiring", "conduits", "#0284c7", ("E-COND-PWR",)
    ),
    BuiltinCadLayerDef(
        "e_cond_hvac_appl", "E-COND-DED", "wiring", "conduits", "#7c3aed", ("E-COND-DED",)
    ),
    BuiltinCadLayerDef(
        "e_cond_elv", "E-COND-ELV", "wiring", "conduits", "#4f46e5", ("E-ROUTE-CONDUIT",)
    ),
    BuiltinCadLayerDef("labels_circuits", "E-ANNO-CKT", "wiring", "labels", "#1e293b", ()),
    # Compliance, Photometrics & Sheet
    BuiltinCadLayerDef(
        "wet_zones",
        "E-WETZONE",
        "sheet",
        "wet_zones",
        "#dc2626",
        ("E-WETZONE-Z0", "E-WETZONE-Z2", "E-WETZONE-EXCL"),
    ),
    BuiltinCadLayerDef("heatmap", "E-LUX-MAP", "sheet", "heatmap", "#22c55e", ()),
    BuiltinCadLayerDef("legend", "E-TITLE", "sheet", "legend", "#64748b", ("E-TITLE",)),
)

BUILTIN_LAYER_BY_ID: dict[str, BuiltinCadLayerDef] = {lyr.id: lyr for lyr in BUILTIN_CAD_LAYERS}


def sanitize_layer_id(raw: str) -> str:
    """Sanitize a layer identifier for safe CSS/SVG attribute emission."""
    cleaned = _SAFE_LAYER_ID_RE.sub("_", raw.strip())
    return cleaned[:48] or "custom_layer"


def sanitize_dxf_layer_name(raw: str) -> str:
    """Sanitize a custom layer code/name into a valid AutoCAD DXF layer table name."""
    cleaned = _SAFE_DXF_LAYER_RE.sub("-", raw.strip().upper()).strip("-")
    return cleaned[:31] or "E-USER"


def resolve_device_cad_layer(
    device_type: DeviceType,
    *,
    device_id: str | None = None,
    cad_layers: CadLayerConfig | None = None,
) -> str:
    """Resolve the granular CAD layer ID for a device (honoring explicit engineer overrides)."""
    if device_id and cad_layers and device_id in cad_layers.device_layer_overrides:
        override = cad_layers.device_layer_overrides[device_id]
        if override:
            return sanitize_layer_id(override)
    if device_type in _SWITCH_DEVICE_TYPES:
        return "e_switches"
    if device_type in _BOARD_ANCHOR_DEVICE_TYPES:
        return "e_boards"
    if device_type in ELV_DEVICE_TYPES:
        return "e_elv"
    if device_type in LIGHTING_DEVICE_TYPES:
        return "e_lighting"
    if device_type in _SOCKET_DEVICE_TYPES:
        return "e_sockets"
    if device_type in _HVAC_DEVICE_TYPES:
        return "e_hvac"
    return "e_appliances"


def resolve_conduit_cad_layer(category: CircuitCategory | None) -> str:
    """Map a circuit category to its granular conduit CAD layer ID."""
    if category in _LIGHTING_CIRCUIT_CATEGORIES:
        return "e_cond_lighting"
    if category in _POWER_SOCKET_CATEGORIES:
        return "e_cond_power"
    if category in _ELV_CIRCUIT_CATEGORIES:
        return "e_cond_elv"
    return "e_cond_hvac_appl"


def resolve_dxf_layer_for_device(
    device_type: DeviceType,
    default_dxf_layer: str,
    *,
    device_id: str | None = None,
    cad_layers: CadLayerConfig | None = None,
) -> str:
    """Resolve the target AutoCAD DXF layer name when a device has a custom/overridden layer."""
    if not device_id or cad_layers is None or device_id not in cad_layers.device_layer_overrides:
        return default_dxf_layer
    target_id = cad_layers.device_layer_overrides[device_id]
    if not target_id:
        return default_dxf_layer
    custom_map = {c.id: c for c in cad_layers.custom_layers}
    if target_id in custom_map:
        return sanitize_dxf_layer_name(custom_map[target_id].code or custom_map[target_id].name)
    builtin = BUILTIN_LAYER_BY_ID.get(target_id)
    if builtin and builtin.dxf_layers:
        return builtin.dxf_layers[0]
    return default_dxf_layer


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int] | None:
    m = _HEX_COLOR_RE.match(hex_color.strip())
    if not m:
        return None
    h = m.group(1)
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _effective_layer_styles(
    cad_layers: CadLayerConfig,
) -> dict[str, CadLayerStyleOverride]:
    """Merge built-in layer overrides and custom layer specs into one effective style map."""
    merged: dict[str, CadLayerStyleOverride] = dict(cad_layers.layers)
    for cl in cad_layers.custom_layers:
        existing = merged.get(cl.id)
        if existing is None:
            merged[cl.id] = CadLayerStyleOverride(
                visible=cl.visible,
                locked=cl.locked,
                opacity=cl.opacity,
                color=cl.color,
                printable=cl.printable,
            )
    return merged


def build_svg_export_layer_css(cad_layers: CadLayerConfig | None) -> str:
    """Build CSS baking layer visibility, printable, opacity & color into SVG."""
    if cad_layers is None or not cad_layers.apply_to_exports:
        return ""
    styles = _effective_layer_styles(cad_layers)
    custom_ids = {c.id for c in cad_layers.custom_layers}
    rules: list[str] = []
    for raw_id, st in sorted(styles.items()):
        lid = sanitize_layer_id(raw_id)
        if not st.visible or not st.printable:
            rules.append(f'    [data-cad-layer="{lid}"] {{ display: none !important; }}')
            continue
        if st.opacity < 0.995:
            rules.append(
                f'    [data-cad-layer="{lid}"] {{ opacity: {st.opacity:.2f} !important; }}'
            )
        if st.color and _HEX_COLOR_RE.match(st.color):
            # Apply color override when explicitly set on a built-in layer or custom layer
            builtin = BUILTIN_LAYER_BY_ID.get(raw_id)
            is_override = builtin is not None and st.color.lower() != builtin.default_color.lower()
            if raw_id in custom_ids or is_override:
                c = st.color
                rules.append(
                    f'    [data-cad-layer="{lid}"], [data-cad-layer="{lid}"] * '
                    f"{{ stroke: {c} !important; }}"
                )
                rules.append(
                    f'    text[data-cad-layer="{lid}"], [data-cad-layer="{lid}"] text '
                    f"{{ fill: {c} !important; stroke: #ffffff !important; }}"
                )
    return "\n".join(rules)


def apply_cad_layers_to_svg(svg_text: str, cad_layers: CadLayerConfig | None) -> str:
    """Inject export-ready CAD layer CSS into rendered floorplan SVG (for SVG & PDF)."""
    css = build_svg_export_layer_css(cad_layers)
    if not css:
        return svg_text
    block = f"\n    /* CyElec CAD Layer Export State */\n{css}\n  </style>"
    if "</style>" in svg_text:
        return svg_text.replace("</style>", block, 1)
    idx = svg_text.find(">")
    if idx != -1:
        return f"{svg_text[: idx + 1]}\n  <style>{block}\n{svg_text[idx + 1 :]}"
    return svg_text


def ensure_custom_dxf_layers(doc: Drawing, cad_layers: CadLayerConfig | None) -> dict[str, str]:
    """Ensure every user-defined CustomCadLayerSpec exists in the AutoCAD DXF layer table."""
    created: dict[str, str] = {}
    if cad_layers is None:
        return created
    for spec in cad_layers.custom_layers:
        dxf_name = sanitize_dxf_layer_name(spec.code or spec.name)
        lyr = doc.layers.add(dxf_name) if dxf_name not in doc.layers else doc.layers.get(dxf_name)
        rgb = _hex_to_rgb(spec.color)
        if rgb is not None:
            lyr.rgb = rgb
        created[spec.id] = dxf_name
    return created


def apply_cad_layers_to_dxf_doc(doc: Drawing, cad_layers: CadLayerConfig | None) -> None:
    """Apply CAD layer ON/OFF, lock, plot/print flags, and RGB colors to an ezdxf Drawing."""
    if cad_layers is None or not cad_layers.apply_to_exports:
        return
    custom_map: dict[str, CustomCadLayerSpec] = {c.id: c for c in cad_layers.custom_layers}
    custom_dxf_names = ensure_custom_dxf_layers(doc, cad_layers)
    styles = _effective_layer_styles(cad_layers)

    def _apply_to_layer(
        dxf_layer_name: str, st: CadLayerStyleOverride, *, apply_color: bool
    ) -> None:
        if dxf_layer_name not in doc.layers:
            return
        lyr = doc.layers.get(dxf_layer_name)
        if not st.visible:
            lyr.off()
        else:
            lyr.on()
        if st.locked:
            lyr.lock()
        else:
            lyr.unlock()
        if not st.printable:
            lyr.dxf.plot = 0
        if apply_color and st.color:
            rgb = _hex_to_rgb(st.color)
            if rgb is not None:
                lyr.rgb = rgb

    # Handle arch_underlay (all non-electrical architectural layers not explicitly mapped)
    known_e_and_arch: set[str] = set()
    for b in BUILTIN_CAD_LAYERS:
        known_e_and_arch.update(b.dxf_layers)
    known_e_and_arch.update(custom_dxf_names.values())

    for raw_id, st in styles.items():
        if raw_id in custom_dxf_names:
            _apply_to_layer(custom_dxf_names[raw_id], st, apply_color=True)
            continue
        builtin = BUILTIN_LAYER_BY_ID.get(raw_id)
        if builtin is None:
            continue
        custom_color = bool(st.color and st.color.lower() != builtin.default_color.lower())
        if raw_id == "arch_underlay":
            for lyr in doc.layers:
                lname = str(lyr.dxf.name)
                if (
                    lname in ("0", "Defpoints")
                    or lname.startswith("E-")
                    or lname in known_e_and_arch
                ):
                    continue
                _apply_to_layer(lname, st, apply_color=custom_color)
            continue
        for dxf_name in builtin.dxf_layers:
            _apply_to_layer(dxf_name, st, apply_color=custom_color)
    # Apply custom specs without explicit overrides in the `layers` map
    for cid, spec in custom_map.items():
        if cid not in styles and cid in custom_dxf_names:
            _apply_to_layer(
                custom_dxf_names[cid],
                CadLayerStyleOverride(
                    visible=spec.visible,
                    locked=spec.locked,
                    opacity=spec.opacity,
                    color=spec.color,
                    printable=spec.printable,
                ),
                apply_color=True,
            )


__all__ = [
    "BUILTIN_CAD_LAYERS",
    "BUILTIN_LAYER_BY_ID",
    "BuiltinCadLayerDef",
    "apply_cad_layers_to_dxf_doc",
    "apply_cad_layers_to_svg",
    "build_svg_export_layer_css",
    "ensure_custom_dxf_layers",
    "resolve_conduit_cad_layer",
    "resolve_device_cad_layer",
    "resolve_dxf_layer_for_device",
    "sanitize_dxf_layer_name",
    "sanitize_layer_id",
]
