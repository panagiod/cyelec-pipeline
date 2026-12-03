"""R2018 DXF architectural underlay cloning and multi-floor canvas composition."""

from __future__ import annotations

import logging
from contextlib import suppress
from pathlib import Path
from typing import Literal

from ezdxf.addons.importer import Importer
from ezdxf.document import Drawing
from ezdxf.filemanagement import new as new_dxf
from ezdxf.lldxf.const import DXFError

from cyelec.ingest.dxf_sanitize import read_dxf_resilient
from cyelec.models.spatial import (
    ELV_DEVICE_TYPES,
    LIGHTING_DEVICE_TYPES,
    POWER_DEVICE_TYPES,
    DeviceType,
    Phase2DesignResult,
)
from cyelec.text_clean import clean_utf8_text

_logger = logging.getLogger(__name__)

LayoutDiscipline = Literal["combined", "lighting", "power", "elv"]

_LIGHTING_DEVICE_TYPES: frozenset[DeviceType] = LIGHTING_DEVICE_TYPES
_POWER_DEVICE_TYPES: frozenset[DeviceType] = POWER_DEVICE_TYPES
_ELV_DEVICE_TYPES: frozenset[DeviceType] = ELV_DEVICE_TYPES


def _read_dxf_safe(path: str | Path) -> Drawing:
    """Read a DXF underlay via resilient strict-UTF-8/CP1253 recovery."""
    doc, _recovered, _errs = read_dxf_resilient(Path(path))
    return doc


def _clone_underlay_to_r2018(src_doc: Drawing) -> Drawing:
    """Clone architect modelspace into a pristine R2018 Drawing for reliable Paper Space export."""
    target = new_dxf("R2018", setup=True)
    try:
        target.header["$INSUNITS"] = int(src_doc.header.get("$INSUNITS", 4))
        target.header["$MEASUREMENT"] = int(src_doc.header.get("$MEASUREMENT", 1))
    except Exception:
        target.header["$INSUNITS"] = 4
        target.header["$MEASUREMENT"] = 1
    for lyr in src_doc.layers:
        lname = clean_utf8_text(str(lyr.dxf.name))
        if lname and lname not in target.layers:
            try:
                target.layers.add(lname, color=int(getattr(lyr.dxf, "color", 7)))
            except Exception:
                _logger.debug("Skipping underlay layer '%s' during R2018 clone.", lname)
                continue
    t_msp = target.modelspace()
    importer = Importer(src_doc, target)
    for ent in list(src_doc.modelspace()):
        try:
            importer.import_entity(ent, t_msp)
        except Exception:
            _logger.debug("Skipping non-importable underlay entity '%s'.", ent.dxftype())
            continue
    with suppress(Exception):
        importer.finalize()
    return target


ELECTRICAL_LAYERS: dict[str, int] = {
    "E-WETZONE-Z0": 1,  # Red: Section 701 Zone 0/1
    "E-WETZONE-Z2": 30,  # Orange: Section 701 Zone 2 (600 mm)
    "E-WETZONE-EXCL": 6,  # Magenta: EAC socket exclusion (2.5 m / 3.0 m)
    "E-LITE": 2,  # Yellow: Ceiling luminaires, pendants, mirror lights & fans
    "E-SWIT": 3,  # Green: Light switches, dimmers & 3P fan isolators
    "E-SWIT-LEG": 94,  # Light green: Dashed switch-to-luminaire control arcs
    "E-SOCK": 4,  # Cyan: Twin 13A sockets & kitchen FCUs
    "E-AC": 5,  # Blue: Split A/C, VRV, Heat Pump & thermostats
    "E-APPL": 210,  # Purple: Dedicated appliances, shutters, CCU, EV, Pool & pumps
    "E-EARTHING": 92,  # Green-Yellow: EAC Meter Cabinet & TT Earth Pit
    "E-COND-LITE": 50,  # Warm yellow-amber: Lighting home-run arrows & loop arcs
    "E-COND-PWR": 140,  # Cool cyan-blue: Socket/ring power home-run arrows & arcs
    "E-COND-DED": 200,  # Violet: Dedicated A/C, cooker, EV, PV, 3P home-runs
    "E-TITLE": 7,  # White/Black: EAC / ETEK CAD title block & legend
}

STAGE5_EXTRA_LAYERS: dict[str, int] = {
    "E-ROUTE-CONDUIT": 8,  # Grey (OFF by default): Full NetworkX wall/ceiling routed paths
    "E-ELV-DATA": 150,  # Deep blue: Cat6 Data, TV, Wi-Fi AP & 9U Telecom Rack
    "E-ELV-SEC": 220,  # Violet-red: Video Intercom, Intruder Alarm & CCTV
    "E-ELV-SMOKE": 30,  # Orange: BS 5839-6 Interlinked Smoke & Heat Detectors
    "E-KNX": 82,  # Emerald: Optional KNX Bus & Scene Keypads
}

_BLOCK_NAMES: dict[DeviceType, str] = {
    DeviceType.LUMINAIRE: "CYELEC_LUMINAIRE",
    DeviceType.PENDANT_LIGHT: "CYELEC_PENDANT",
    DeviceType.WALL_SCONCE: "CYELEC_MIRROR_LIGHT",
    DeviceType.LINEAR_COVE: "CYELEC_LUMINAIRE",
    DeviceType.OUTDOOR_PIR_LIGHT: "CYELEC_OUTDOOR_PIR",
    DeviceType.EXTERIOR_FACADE_LIGHT: "CYELEC_EXT_FACADE",
    DeviceType.GARDEN_BOLLARD: "CYELEC_LUMINAIRE",
    DeviceType.MIRROR_LIGHT: "CYELEC_MIRROR_LIGHT",
    DeviceType.EXHAUST_FAN: "CYELEC_EXHAUST_FAN",
    DeviceType.SWITCH: "CYELEC_SWITCH",
    DeviceType.DIMMER_SWITCH: "CYELEC_DIMMER",
    DeviceType.STAIRCASE_PUSHBUTTON: "CYELEC_SWITCH",
    DeviceType.DOORBELL_PUSHBUTTON: "CYELEC_SWITCH",
    DeviceType.FAN_ISOLATOR_3P: "CYELEC_FAN_ISOL",
    DeviceType.EMERGENCY_LUMINAIRE: "CYELEC_EMERG_LIGHT",
    DeviceType.EXIT_SIGN: "CYELEC_EXIT_SIGN",
    DeviceType.PIR_OCCUPANCY_SENSOR: "CYELEC_OCC_PIR",
    DeviceType.SOCKET_TWIN: "CYELEC_SOCKET_13A",
    DeviceType.EXTERIOR_SOCKET_IP65: "CYELEC_SOCK_IP65",
    DeviceType.SHAVER_SOCKET: "CYELEC_SHAVER",
    DeviceType.KITCHEN_FCU: "CYELEC_DP_20A",
    DeviceType.SPLIT_AC: "CYELEC_AC_ISOL",
    DeviceType.SHUTTER_SWITCH: "CYELEC_SHUTTER",
    DeviceType.HEAT_PUMP_OUTDOOR: "CYELEC_PLANT_BOX",
    DeviceType.HEAT_PUMP_HYDROBOX: "CYELEC_PLANT_BOX",
    DeviceType.UFH_MANIFOLD: "CYELEC_PLANT_BOX",
    DeviceType.ROOM_THERMOSTAT: "CYELEC_THERMOSTAT",
    DeviceType.VRV_OUTDOOR: "CYELEC_PLANT_BOX",
    DeviceType.VRV_INDOOR_ISOLATOR: "CYELEC_AC_ISOL",
    DeviceType.WATER_BOOSTER_PUMP: "CYELEC_PLANT_BOX",
    DeviceType.GATE_MOTOR: "CYELEC_PLANT_BOX",
    DeviceType.EV_WALLBOX: "CYELEC_EV_BOX",
    DeviceType.EV_SUB_DB: "CYELEC_DB",
    DeviceType.LIFT_ISOLATOR_3P: "CYELEC_PLANT_BOX",
    DeviceType.CO_JET_FAN: "CYELEC_PLANT_BOX",
    DeviceType.POOL_SUB_DB: "CYELEC_DB",
    DeviceType.COOKER_CONTROL_UNIT: "CYELEC_CCU_45A",
    DeviceType.COOKER_OUTLET: "CYELEC_APPL",
    DeviceType.OVEN_OUTLET: "CYELEC_APPL",
    DeviceType.APPLIANCE_OUTLET: "CYELEC_APPL",
    DeviceType.WATER_HEATER_DP_SWITCH: "CYELEC_DP_20A",
    DeviceType.WATER_HEATER_ISOLATOR: "CYELEC_APPL",
    DeviceType.HEATER_DP_SWITCH: "CYELEC_DP_20A",
    DeviceType.BOILER_ISOLATOR: "CYELEC_PLANT_BOX",
    DeviceType.TOWEL_RAIL_FCU: "CYELEC_DP_20A",
    DeviceType.EAC_METER_CABINET: "CYELEC_METER_BOX",
    DeviceType.EARTH_PIT: "CYELEC_EARTH_PIT",
    DeviceType.TELECOM_CABINET: "CYELEC_RACK",
    DeviceType.DATA_RJ45: "CYELEC_DATA",
    DeviceType.TV_OUTLET: "CYELEC_TV",
    DeviceType.TV_ANTENNA_RISER: "CYELEC_TV",
    DeviceType.WIFI_AP: "CYELEC_WIFI",
    DeviceType.INTERCOM_OUTDOOR: "CYELEC_INTERCOM",
    DeviceType.INTERCOM_INDOOR: "CYELEC_INTERCOM",
    DeviceType.ALARM_PANEL: "CYELEC_RACK",
    DeviceType.ALARM_PIR: "CYELEC_PIR",
    DeviceType.ALARM_KEYPAD: "CYELEC_INTERCOM",
    DeviceType.ALARM_SIREN: "CYELEC_SIREN",
    DeviceType.CCTV_CAMERA: "CYELEC_CCTV",
    DeviceType.SMOKE_DETECTOR: "CYELEC_SMOKE",
    DeviceType.HEAT_DETECTOR: "CYELEC_SMOKE",
    DeviceType.FIRE_ALARM_PANEL: "CYELEC_FACP",
    DeviceType.FIRE_CALL_POINT: "CYELEC_MCP",
    DeviceType.FIRE_SOUNDER: "CYELEC_FIRE_SOUNDER",
    DeviceType.KNX_KEYPAD: "CYELEC_KNX",
}


def _is_within_allowed_dir(candidate: Path, allowed_dir: Path | None) -> bool:
    """Return True if candidate resolves inside allowed_dir (when confinement is requested)."""
    if allowed_dir is None:
        return True
    try:
        return candidate.resolve().is_relative_to(allowed_dir.resolve())
    except OSError:
        return False


def _resolve_original_dxf_path(
    result: Phase2DesignResult,
    source_dxf_path: Path | None = None,
    *,
    allowed_underlay_dir: Path | None = None,
) -> Path | None:
    if source_dxf_path is not None and source_dxf_path.is_file():
        if source_dxf_path.suffix.lower() != ".dxf":
            return None
        return (
            source_dxf_path
            if _is_within_allowed_dir(source_dxf_path, allowed_underlay_dir)
            else None
        )
    src = result.design.building.source_file
    if not src or "," in src:
        return None
    candidate = Path(src)
    if (
        candidate.is_file()
        and candidate.suffix.lower() == ".dxf"
        and _is_within_allowed_dir(candidate, allowed_underlay_dir)
    ):
        return candidate
    return None


def _build_multifloor_underlay_doc(
    result: Phase2DesignResult,
    *,
    allowed_underlay_dir: Path | None = None,
) -> Drawing | None:
    """Merge each floor's original architect DXF into mm modelspace at exact dx_mm."""
    refs = [
        ref
        for ref in result.design.building.floor_underlays
        if Path(ref.source_file).is_file()
        and Path(ref.source_file).suffix.lower() == ".dxf"
        and _is_within_allowed_dir(Path(ref.source_file), allowed_underlay_dir)
    ]
    if len(refs) < 2:
        return None

    target = new_dxf("R2018", setup=True)
    target.header["$INSUNITS"] = 4
    target.header["$MEASUREMENT"] = 1
    t_msp = target.modelspace()
    merged_any = False

    for idx, ref in enumerate(refs):
        try:
            src_doc = _read_dxf_safe(ref.source_file)
            for lyr in src_doc.layers:
                lname = str(lyr.dxf.name)
                if lname and lname not in target.layers:
                    target.layers.add(lname, color=int(getattr(lyr.dxf, "color", 7)))
            blk_name = f"ARCH_FLOOR_{idx}_{ref.floor[:8]}"
            if blk_name in target.blocks:
                target.blocks.delete_block(blk_name, safe=False)
            importer = Importer(src_doc, target)
            # Copy source modelspace into a dedicated floor block, then insert scaled+shifted
            tmp_blk = src_doc.blocks.new(name=blk_name)
            for ent in list(src_doc.modelspace()):
                try:
                    tmp_blk.add_entity(ent.copy())
                except Exception:
                    _logger.debug("Skipping non-copyable underlay entity '%s'.", ent.dxftype())
                    continue
            importer.import_block(blk_name)
            importer.finalize()
            s = ref.unit_scale_to_mm
            t_msp.add_blockref(
                blk_name,
                (ref.dx_mm, 0.0),
                dxfattribs={"xscale": s, "yscale": s, "zscale": s},
            )
            merged_any = True
        except (OSError, DXFError):
            continue

    return target if merged_any else None
