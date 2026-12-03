"""Two-way IFC4 3D Electrical BIM exporter (Revit / ArchiCAD / BIMcollab compatible)."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from cyelec.models.building import BuildingModel, Point2D, Room
from cyelec.models.electrical import CircuitCategory, SolvedCircuit
from cyelec.models.spatial import DeviceType, Phase2DesignResult

_FLOOR_ELEVATION_M: dict[str, float] = {
    "FDN": -6.0,
    "B2": -6.0,
    "B1": -3.0,
    "GF": 0.0,
    "MZ": 2.8,
    "1F": 3.2,
    "2F": 6.4,
    "3F": 9.6,
    "4F": 12.8,
    "5F": 16.0,
    "6F": 19.2,
    "AT": 6.4,
    "PH": 12.8,
    "RF": 9.6,
}

_DEVICE_IFC_CLASS: dict[DeviceType, str] = {
    # Luminaires -> IfcLightFixture
    DeviceType.LUMINAIRE: "IfcLightFixture",
    DeviceType.PENDANT_LIGHT: "IfcLightFixture",
    DeviceType.WALL_SCONCE: "IfcLightFixture",
    DeviceType.MIRROR_LIGHT: "IfcLightFixture",
    DeviceType.OUTDOOR_PIR_LIGHT: "IfcLightFixture",
    DeviceType.EXTERIOR_FACADE_LIGHT: "IfcLightFixture",
    DeviceType.EMERGENCY_LUMINAIRE: "IfcLightFixture",
    DeviceType.EXIT_SIGN: "IfcLightFixture",
    DeviceType.GARDEN_BOLLARD: "IfcLightFixture",
    # Switching & Controls -> IfcSwitchingDevice
    DeviceType.SWITCH: "IfcSwitchingDevice",
    DeviceType.DIMMER_SWITCH: "IfcSwitchingDevice",
    DeviceType.SHUTTER_SWITCH: "IfcSwitchingDevice",
    DeviceType.STAIRCASE_PUSHBUTTON: "IfcSwitchingDevice",
    DeviceType.DOORBELL_PUSHBUTTON: "IfcSwitchingDevice",
    DeviceType.COOKER_CONTROL_UNIT: "IfcSwitchingDevice",
    DeviceType.WATER_HEATER_DP_SWITCH: "IfcSwitchingDevice",
    DeviceType.HEATER_DP_SWITCH: "IfcSwitchingDevice",
    DeviceType.KNX_KEYPAD: "IfcSwitchingDevice",
    # Outlets & FCUs -> IfcOutlet
    DeviceType.SOCKET_TWIN: "IfcOutlet",
    DeviceType.EXTERIOR_SOCKET_IP65: "IfcOutlet",
    DeviceType.SHAVER_SOCKET: "IfcOutlet",
    DeviceType.DATA_RJ45: "IfcOutlet",
    DeviceType.TV_OUTLET: "IfcOutlet",
    DeviceType.COOKER_OUTLET: "IfcOutlet",
    DeviceType.OVEN_OUTLET: "IfcOutlet",
    DeviceType.APPLIANCE_OUTLET: "IfcOutlet",
    DeviceType.KITCHEN_FCU: "IfcOutlet",
    DeviceType.TOWEL_RAIL_FCU: "IfcOutlet",
    # Sensors & Detectors -> IfcSensor
    DeviceType.SMOKE_DETECTOR: "IfcSensor",
    DeviceType.HEAT_DETECTOR: "IfcSensor",
    DeviceType.PIR_OCCUPANCY_SENSOR: "IfcSensor",
    DeviceType.ALARM_PIR: "IfcSensor",
    DeviceType.ROOM_THERMOSTAT: "IfcSensor",
    # Distribution Boards & Cabinets -> IfcElectricDistributionBoard
    DeviceType.EAC_METER_CABINET: "IfcElectricDistributionBoard",
    DeviceType.EV_SUB_DB: "IfcElectricDistributionBoard",
    DeviceType.POOL_SUB_DB: "IfcElectricDistributionBoard",
    DeviceType.TELECOM_CABINET: "IfcElectricDistributionBoard",
    DeviceType.ALARM_PANEL: "IfcElectricDistributionBoard",
    DeviceType.FIRE_ALARM_PANEL: "IfcElectricDistributionBoard",
    # Life-Safety Alarms -> IfcAlarm
    DeviceType.FIRE_CALL_POINT: "IfcAlarm",
    DeviceType.FIRE_SOUNDER: "IfcAlarm",
    DeviceType.ALARM_SIREN: "IfcAlarm",
    # Comms / Security -> IfcCommunicationsAppliance
    DeviceType.WIFI_AP: "IfcCommunicationsAppliance",
    DeviceType.INTERCOM_OUTDOOR: "IfcCommunicationsAppliance",
    DeviceType.INTERCOM_INDOOR: "IfcCommunicationsAppliance",
    DeviceType.CCTV_CAMERA: "IfcCommunicationsAppliance",
    DeviceType.TV_ANTENNA_RISER: "IfcCommunicationsAppliance",
}


def is_ifc_export_available() -> bool:
    """Return True if ifcopenshell is installed for IFC4 electrical BIM export."""
    try:
        import ifcopenshell.api  # noqa: F401
    except ImportError:
        return False
    return True


def _floor_elevation_m(floor: str, fallback_idx: int) -> float:
    code = floor.strip().upper()
    if code in _FLOOR_ELEVATION_M:
        return _FLOOR_ELEVATION_M[code]
    return round(fallback_idx * 3.2, 2)


def _placement_matrix(
    x_m: float,
    y_m: float,
    z_m: float,
    yaw_deg: float = 0.0,
) -> list[list[float]]:
    rad = math.radians(yaw_deg)
    c = math.cos(rad)
    s = math.sin(rad)
    return [
        [c, -s, 0.0, x_m],
        [s, c, 0.0, y_m],
        [0.0, 0.0, 1.0, z_m],
        [0.0, 0.0, 0.0, 1.0],
    ]


def _device_box_dims_m(device_type: DeviceType) -> tuple[float, float, float]:
    """Return representative (length_x, thickness_y, height_z) in meters for BIM visibility."""
    cls = _DEVICE_IFC_CLASS.get(device_type, "IfcElectricAppliance")
    if cls == "IfcElectricDistributionBoard":
        return (0.45, 0.16, 0.55)
    if cls == "IfcLightFixture":
        return (0.30, 0.30, 0.08)
    if cls in ("IfcSwitchingDevice", "IfcOutlet"):
        return (0.14, 0.05, 0.09)
    if cls == "IfcSensor":
        return (0.12, 0.12, 0.06)
    return (0.25, 0.18, 0.25)


def _add_extruded_polygon_rep(
    ifc: Any,
    body_ctx: Any,
    poly_mm: list[Point2D],
    height_m: float,
) -> Any | None:
    """Build a valid IFC4 IfcExtrudedAreaSolid representation from a 2D room polygon (mm)."""
    if len(poly_mm) < 3:
        return None
    pts = [(round(p.x_mm / 1000.0, 4), round(p.y_mm / 1000.0, 4)) for p in poly_mm]
    if pts[0] != pts[-1]:
        pts.append(pts[0])
    ifc_pts = [ifc.create_entity("IfcCartesianPoint", Coordinates=pt) for pt in pts]
    polyline = ifc.create_entity("IfcPolyline", Points=ifc_pts)
    profile = ifc.create_entity(
        "IfcArbitraryClosedProfileDef",
        ProfileType="AREA",
        OuterCurve=polyline,
    )
    origin = ifc.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0))
    axis_pos = ifc.create_entity("IfcAxis2Placement3D", Location=origin)
    extrude_dir = ifc.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0))
    solid = ifc.create_entity(
        "IfcExtrudedAreaSolid",
        SweptArea=profile,
        Position=axis_pos,
        ExtrudedDirection=extrude_dir,
        Depth=max(0.2, round(height_m, 3)),
    )
    return ifc.create_entity(
        "IfcShapeRepresentation",
        ContextOfItems=body_ctx,
        RepresentationIdentifier="Body",
        RepresentationType="SweptSolid",
        Items=[solid],
    )


def _add_box_rep(
    ifc: Any,
    body_ctx: Any,
    length_m: float,
    width_m: float,
    height_m: float,
) -> Any:
    """Build a centered IFC4 rectangular prism SweptSolid representation."""
    profile = ifc.create_entity(
        "IfcRectangleProfileDef",
        ProfileType="AREA",
        XDim=max(0.03, round(length_m, 4)),
        YDim=max(0.03, round(width_m, 4)),
    )
    origin = ifc.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0))
    axis_pos = ifc.create_entity("IfcAxis2Placement3D", Location=origin)
    extrude_dir = ifc.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0))
    solid = ifc.create_entity(
        "IfcExtrudedAreaSolid",
        SweptArea=profile,
        Position=axis_pos,
        ExtrudedDirection=extrude_dir,
        Depth=max(0.02, round(height_m, 4)),
    )
    return ifc.create_entity(
        "IfcShapeRepresentation",
        ContextOfItems=body_ctx,
        RepresentationIdentifier="Body",
        RepresentationType="SweptSolid",
        Items=[solid],
    )


def _build_storeys_and_spaces(
    ifc: Any,
    ifc_api: Any,
    building_ifc: Any,
    body_ctx: Any,
    building: BuildingModel,
    lumen_by_room: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, float], dict[str, Room]]:
    """Create IFC4 storeys and extruded IfcSpace entities for every room."""
    floors_ordered: list[str] = []
    for rm in building.rooms:
        if rm.floor not in floors_ordered:
            floors_ordered.append(rm.floor)
    if not floors_ordered:
        floors_ordered = ["GF"]

    storey_by_floor: dict[str, Any] = {}
    elev_by_floor: dict[str, float] = {}
    for idx, flr in enumerate(floors_ordered):
        elev_m = _floor_elevation_m(flr, idx)
        st = ifc_api.run(
            "root.create_entity",
            ifc,
            ifc_class="IfcBuildingStorey",
            name=flr,
        )
        st.Elevation = elev_m
        ifc_api.run("aggregate.assign_object", ifc, relating_object=building_ifc, products=[st])
        ifc_api.run(
            "geometry.edit_object_placement",
            ifc,
            product=st,
            matrix=_placement_matrix(0.0, 0.0, elev_m),
        )
        storey_by_floor[flr] = st
        elev_by_floor[flr] = elev_m

    room_by_id: dict[str, Room] = {}
    for rm in building.rooms:
        room_by_id[rm.id] = rm
        st = storey_by_floor[rm.floor]
        elev_m = elev_by_floor[rm.floor]
        space = ifc_api.run(
            "root.create_entity",
            ifc,
            ifc_class="IfcSpace",
            name=f"{rm.id} - {rm.raw_label}",
        )
        space.LongName = rm.raw_label
        ifc_api.run("aggregate.assign_object", ifc, relating_object=st, products=[space])
        ifc_api.run(
            "geometry.edit_object_placement",
            ifc,
            product=space,
            matrix=_placement_matrix(0.0, 0.0, elev_m),
        )
        rep = _add_extruded_polygon_rep(ifc, body_ctx, rm.polygon_mm, rm.ceiling_height_mm / 1000.0)
        if rep is not None:
            ifc_api.run("geometry.assign_representation", ifc, product=space, representation=rep)

        pset = ifc_api.run("pset.add_pset", ifc, product=space, name="Pset_CyElecSpace")
        lum = lumen_by_room.get(rm.id)
        props: dict[str, Any] = {
            "RoomId": rm.id,
            "RoomType": rm.normalized_type.value,
            "Floor": rm.floor,
            "AreaM2": round(rm.area_m2, 2),
            "CeilingHeightMm": round(rm.ceiling_height_mm, 0),
            "IsWetRoom": bool(rm.is_wet_room),
        }
        if lum is not None:
            props["TargetLux"] = int(lum.target_lux)
            props["AchievedLux"] = round(float(lum.achieved_lux), 1)
            if lum.ugr_estimated is not None:
                props["UgrEstimated"] = round(float(lum.ugr_estimated), 1)
            if lum.lpd_w_per_m2 is not None:
                props["LpdWPerM2"] = round(float(lum.lpd_w_per_m2), 2)
        ifc_api.run("pset.edit_pset", ifc, pset=pset, properties=props)

    return storey_by_floor, elev_by_floor, room_by_id


def _build_boards_and_circuits(
    ifc: Any,
    ifc_api: Any,
    body_ctx: Any,
    result: Phase2DesignResult,
    storey_by_floor: dict[str, Any],
    elev_by_floor: dict[str, float],
) -> dict[str, Any]:
    """Create IfcElectricDistributionBoard entities and IfcDistributionCircuit systems."""
    design = result.design
    b = design.building
    default_floor = next(iter(storey_by_floor.keys()))

    # Main DB
    mdb_floor = default_floor
    mdb_st = storey_by_floor[mdb_floor]
    mdb_elev = elev_by_floor[mdb_floor]
    mdb = ifc_api.run(
        "root.create_entity",
        ifc,
        ifc_class="IfcElectricDistributionBoard",
        name=b.db_anchor.id,
    )
    ifc_api.run("spatial.assign_container", ifc, relating_structure=mdb_st, products=[mdb])
    ifc_api.run(
        "geometry.edit_object_placement",
        ifc,
        product=mdb,
        matrix=_placement_matrix(
            b.db_anchor.location_mm.x_mm / 1000.0,
            b.db_anchor.location_mm.y_mm / 1000.0,
            mdb_elev + 1.50,
        ),
    )
    ifc_api.run(
        "geometry.assign_representation",
        ifc,
        product=mdb,
        representation=_add_box_rep(ifc, body_ctx, 0.50, 0.18, 0.65),
    )
    mdb_pset = ifc_api.run("pset.add_pset", ifc, product=mdb, name="Pset_CyElecBoard")
    ifc_api.run(
        "pset.edit_pset",
        ifc,
        pset=mdb_pset,
        properties={
            "BoardId": b.db_anchor.id,
            "BoardRole": "main_db",
            "Floor": mdb_floor,
            "SupplyTier": design.eac_compliance.recommended_supply_tier,
            "EarthingSystem": design.earthing_system.value,
            "MainBreakerA": int(design.eac_compliance.recommended_main_breaker_a),
            "ProspectiveFaultKa": round(design.prospective_fault_current_ka, 2),
        },
    )

    # Sub-Distribution Boards
    for sb in b.sub_boards:
        sb_floor = sb.floor if sb.floor in storey_by_floor else default_floor
        sb_st = storey_by_floor[sb_floor]
        sb_elev = elev_by_floor[sb_floor]
        ent = ifc_api.run(
            "root.create_entity",
            ifc,
            ifc_class="IfcElectricDistributionBoard",
            name=sb.board_id,
        )
        ifc_api.run("spatial.assign_container", ifc, relating_structure=sb_st, products=[ent])
        ifc_api.run(
            "geometry.edit_object_placement",
            ifc,
            product=ent,
            matrix=_placement_matrix(
                sb.location_mm.x_mm / 1000.0,
                sb.location_mm.y_mm / 1000.0,
                sb_elev + 1.50,
            ),
        )
        ifc_api.run(
            "geometry.assign_representation",
            ifc,
            product=ent,
            representation=_add_box_rep(ifc, body_ctx, 0.42, 0.16, 0.55),
        )
        sb_pset = ifc_api.run("pset.add_pset", ifc, product=ent, name="Pset_CyElecBoard")
        ifc_api.run(
            "pset.edit_pset",
            ifc,
            pset=sb_pset,
            properties={
                "BoardId": sb.board_id,
                "ParentBoardId": sb.parent_board_id,
                "BoardRole": "sub_db",
                "Floor": sb_floor,
                "SubMainLengthM": round(sb.submain_length_m, 1),
            },
        )

    # Circuits -> IfcDistributionCircuit with rich BS 7671 engineering Pset
    circuit_sys_map: dict[str, Any] = {}
    for c in design.circuits:
        csys = ifc_api.run("system.add_system", ifc, ifc_class="IfcDistributionCircuit")
        csys.Name = c.spec.circuit_id
        csys.Description = c.spec.description
        c_pset = ifc_api.run("pset.add_pset", ifc, product=csys, name="Pset_CyElecCircuit")
        ifc_api.run(
            "pset.edit_pset",
            ifc,
            pset=c_pset,
            properties={
                "CircuitId": c.spec.circuit_id,
                "BoardId": c.spec.board_id,
                "Category": c.spec.category.value,
                "Phase": c.phase.value,
                "DesignCurrentA": round(c.spec.design_current_ib_a, 2),
                "BreakerInA": int(c.breaker_in_a),
                "BreakerCurve": c.breaker_curve.value,
                "RcdMa": int(c.spec.rcd_idn_ma or 0),
                "CableMm2": float(c.cable_mm2),
                "CpcMm2": float(c.cpc_mm2),
                "InstallationMethod": c.spec.installation_method,
                "ConductorMaterial": c.conductor_material,
                "InsulationType": c.insulation_type,
                "ParallelRuns": int(c.parallel_runs),
                "LengthM": round(c.spec.length_m, 2),
                "VoltageDropPct": round(c.voltage_drop_pct, 2),
                "LoopImpedanceZsOhm": round(c.zs_ohm, 3),
                "Compliant": bool(c.overall_pass),
            },
        )
        circuit_sys_map[c.spec.circuit_id] = csys
    return circuit_sys_map


def _export_devices_and_conduits(
    ifc: Any,
    ifc_api: Any,
    body_ctx: Any,
    result: Phase2DesignResult,
    storey_by_floor: dict[str, Any],
    elev_by_floor: dict[str, float],
    room_by_id: dict[str, Room],
    circuit_sys_map: dict[str, Any],
) -> None:
    """Create 3D IFC4 electrical devices and routed IfcCableCarrierSegment conduit trunks."""
    default_floor = next(iter(storey_by_floor.keys()))
    circ_by_id: dict[str, SolvedCircuit] = {c.spec.circuit_id: c for c in result.design.circuits}
    sys_products: dict[str, list[Any]] = {cid: [] for cid in circuit_sys_map}

    for dev in result.spatial.devices:
        rm = room_by_id.get(dev.room_id)
        flr = rm.floor if (rm is not None and rm.floor in storey_by_floor) else default_floor
        st = storey_by_floor[flr]
        elev_m = elev_by_floor[flr]
        ifc_cls = _DEVICE_IFC_CLASS.get(dev.device_type, "IfcElectricAppliance")

        ent = ifc_api.run(
            "root.create_entity",
            ifc,
            ifc_class=ifc_cls,
            name=f"{dev.device_id} ({dev.label})",
        )
        ifc_api.run("spatial.assign_container", ifc, relating_structure=st, products=[ent])
        z_m = elev_m + (dev.mounting_height_mm / 1000.0)
        ifc_api.run(
            "geometry.edit_object_placement",
            ifc,
            product=ent,
            matrix=_placement_matrix(
                dev.location_mm.x_mm / 1000.0,
                dev.location_mm.y_mm / 1000.0,
                z_m,
                dev.wall_angle_deg,
            ),
        )
        lx, wy, hz = _device_box_dims_m(dev.device_type)
        ifc_api.run(
            "geometry.assign_representation",
            ifc,
            product=ent,
            representation=_add_box_rep(ifc, body_ctx, lx, wy, hz),
        )
        d_pset = ifc_api.run("pset.add_pset", ifc, product=ent, name="Pset_CyElecDevice")
        d_props: dict[str, Any] = {
            "DeviceId": dev.device_id,
            "DeviceType": dev.device_type.value,
            "RoomId": dev.room_id,
            "IpRating": dev.ip_rating,
            "MountingHeightMm": round(dev.mounting_height_mm, 0),
        }
        if dev.circuit_id:
            d_props["CircuitId"] = dev.circuit_id
        if dev.switch_group:
            d_props["SwitchGroup"] = dev.switch_group
        if dev.switch_type:
            d_props["SwitchType"] = dev.switch_type
        if dev.luminaire_wattage_w is not None:
            d_props["WattageW"] = round(dev.luminaire_wattage_w, 1)
        if dev.lumens is not None:
            d_props["Lumens"] = int(dev.lumens)
        ifc_api.run("pset.edit_pset", ifc, pset=d_pset, properties=d_props)

        if dev.circuit_id and dev.circuit_id in sys_products:
            sys_products[dev.circuit_id].append(ent)

    # Routed Conduit Segments -> IfcCableCarrierSegment
    for rc in result.spatial.routed_circuits:
        circ = circ_by_id.get(rc.circuit_id)
        if circ is None:
            continue
        is_lighting = circ.spec.category in (
            CircuitCategory.LIGHTING,
            CircuitCategory.EMERGENCY_LIGHTING,
        )
        first_rm = room_by_id.get(circ.spec.room_ids[0]) if circ.spec.room_ids else None
        flr = (
            first_rm.floor
            if (first_rm is not None and first_rm.floor in storey_by_floor)
            else default_floor
        )
        st = storey_by_floor[flr]
        z_conduit = elev_by_floor[flr] + (2.65 if is_lighting else 0.05)

        for idx, seg in enumerate(rc.segments):
            dx = (seg.end_mm.x_mm - seg.start_mm.x_mm) / 1000.0
            dy = (seg.end_mm.y_mm - seg.start_mm.y_mm) / 1000.0
            seg_len = math.hypot(dx, dy)
            if seg_len < 0.05:
                continue
            mid_x = ((seg.start_mm.x_mm + seg.end_mm.x_mm) / 2.0) / 1000.0
            mid_y = ((seg.start_mm.y_mm + seg.end_mm.y_mm) / 2.0) / 1000.0
            ang_deg = math.degrees(math.atan2(dy, dx))
            seg_ent = ifc_api.run(
                "root.create_entity",
                ifc,
                ifc_class="IfcCableCarrierSegment",
                name=f"{rc.circuit_id}-SEG-{idx + 1}",
            )
            ifc_api.run("spatial.assign_container", ifc, relating_structure=st, products=[seg_ent])
            ifc_api.run(
                "geometry.edit_object_placement",
                ifc,
                product=seg_ent,
                matrix=_placement_matrix(mid_x, mid_y, z_conduit, ang_deg),
            )
            ifc_api.run(
                "geometry.assign_representation",
                ifc,
                product=seg_ent,
                representation=_add_box_rep(ifc, body_ctx, seg_len, 0.032, 0.032),
            )
            c_pset = ifc_api.run("pset.add_pset", ifc, product=seg_ent, name="Pset_CyElecConduit")
            ifc_api.run(
                "pset.edit_pset",
                ifc,
                pset=c_pset,
                properties={
                    "CircuitId": rc.circuit_id,
                    "Containment": circ.recommended_containment,
                    "LengthM": round(seg_len, 3),
                },
            )
            if rc.circuit_id in sys_products:
                sys_products[rc.circuit_id].append(seg_ent)

    for cid, prods in sys_products.items():
        if prods and cid in circuit_sys_map:
            ifc_api.run(
                "system.assign_system",
                ifc,
                products=prods,
                system=circuit_sys_map[cid],
            )


def export_electrical_ifc(
    result: Phase2DesignResult,
    out_path: Path,
) -> Path | None:
    """Export the full solved 3D electrical model as a standards-compliant IFC4 BIM file.

    Returns ``None`` cleanly if optional ``ifcopenshell`` is unavailable.
    """
    try:
        import ifcopenshell.api as ifc_api
    except ImportError:
        return None

    out_path.parent.mkdir(parents=True, exist_ok=True)
    design = result.design
    b = design.building

    ifc = ifc_api.run("project.create_file", version="IFC4")
    project = ifc_api.run(
        "root.create_entity",
        ifc,
        ifc_class="IfcProject",
        name=b.project_name or "CyElec Electrical Model",
    )
    ifc_api.run("unit.assign_unit", ifc, length={"is_metric": True, "raw": "METERS"})
    model_ctx = ifc_api.run("context.add_context", ifc, context_type="Model")
    body_ctx = ifc_api.run(
        "context.add_context",
        ifc,
        context_type="Model",
        context_identifier="Body",
        target_view="MODEL_VIEW",
        parent=model_ctx,
    )

    site = ifc_api.run("root.create_entity", ifc, ifc_class="IfcSite", name="Cyprus Project Site")
    bldg = ifc_api.run(
        "root.create_entity",
        ifc,
        ifc_class="IfcBuilding",
        name=b.project_name or "Building",
    )
    ifc_api.run("aggregate.assign_object", ifc, relating_object=project, products=[site])
    ifc_api.run("aggregate.assign_object", ifc, relating_object=site, products=[bldg])

    lumen_by_room = {lc.room_id: lc for lc in design.lumen_checks}
    storey_by_floor, elev_by_floor, room_by_id = _build_storeys_and_spaces(
        ifc, ifc_api, bldg, body_ctx, b, lumen_by_room
    )
    circuit_sys_map = _build_boards_and_circuits(
        ifc, ifc_api, body_ctx, result, storey_by_floor, elev_by_floor
    )
    _export_devices_and_conduits(
        ifc,
        ifc_api,
        body_ctx,
        result,
        storey_by_floor,
        elev_by_floor,
        room_by_id,
        circuit_sys_map,
    )

    ifc.write(str(out_path))
    return out_path
