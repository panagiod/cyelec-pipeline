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
    """Return True if ifcopenshell is installed for IFC4 electrical BIM export.

    Uses ``importlib.util.find_spec`` so capability probes never pay the heavy import cost.
    """
    from importlib.util import find_spec

    try:
        return find_spec("ifcopenshell") is not None
    except (ImportError, ValueError):
        return False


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


def _measure_type(value: Any) -> str:
    """Mirror ``ifcopenshell.api.pset.edit_pset`` primary-measure inference (str/float/bool/int)."""
    if isinstance(value, str):
        return "IfcLabel"
    if isinstance(value, float):
        return "IfcReal"
    if isinstance(value, bool):
        return "IfcBoolean"
    if isinstance(value, int):
        return "IfcInteger"
    return "IfcLabel"


_MEASURE_CAST: dict[str, Any] = {
    "IfcLabel": str,
    "IfcReal": float,
    "IfcBoolean": bool,
    "IfcInteger": int,
}


class _BatchedIfcWriter:
    """Direct-entity IFC4 builder (P2-R3).

    Produces the same semantic model as the per-call ``ifcopenshell.api`` usecases (classes,
    names, storey containment/aggregation, local placements relative to the storey, SweptSolid
    bodies, typed ``Pset_CyElec*`` property sets) while avoiding their per-product overhead:
    one ``IfcRelContainedInSpatialStructure`` / ``IfcRelAggregates`` per storey written at the
    end, shared origin/axis/direction singletons, cached box solids per ``(lx, wy, hz)`` and
    direct ``IfcPropertySet`` creation without template lookups.
    """

    def __init__(self, ifc: Any, body_ctx: Any) -> None:
        import ifcopenshell.api.owner
        import ifcopenshell.guid

        self.ifc = ifc
        self.body_ctx = body_ctx
        self._new_guid = ifcopenshell.guid.new
        self._create_owner_history = ifcopenshell.api.owner.create_owner_history
        # ``None`` unless an owner-history user/application is configured; when it is, keep the
        # per-entity history semantics of the API usecases.
        first_history = self._create_owner_history(ifc)
        self._history_enabled = first_history is not None
        self._first_history = first_history
        self._origin3d = ifc.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0))
        self._z_dir = ifc.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0))
        self._solid_pos = ifc.create_entity("IfcAxis2Placement3D", Location=self._origin3d)
        self._ref_dirs: dict[tuple[float, float], Any] = {}
        self._box_solids: dict[tuple[float, float, float], Any] = {}
        self._contained: dict[int, tuple[Any, list[Any]]] = {}
        self._aggregated: dict[int, tuple[Any, list[Any]]] = {}

    # -- identity -------------------------------------------------------------------------
    def owner_history(self) -> Any:
        if not self._history_enabled:
            return None
        if self._first_history is not None:
            hist, self._first_history = self._first_history, None
            return hist
        return self._create_owner_history(self.ifc)

    def create_product(self, ifc_class: str, name: str | None) -> Any:
        return self.ifc.create_entity(
            ifc_class,
            GlobalId=self._new_guid(),
            OwnerHistory=self.owner_history(),
            Name=name or None,
        )

    # -- spatial structure ----------------------------------------------------------------
    def contain(self, storey: Any, product: Any) -> None:
        self._contained.setdefault(storey.id(), (storey, []))[1].append(product)

    def aggregate(self, storey: Any, product: Any) -> None:
        self._aggregated.setdefault(storey.id(), (storey, []))[1].append(product)

    def flush_relationships(self) -> None:
        for storey, objs in self._aggregated.values():
            self.ifc.create_entity(
                "IfcRelAggregates",
                GlobalId=self._new_guid(),
                OwnerHistory=self.owner_history(),
                RelatingObject=storey,
                RelatedObjects=objs,
            )
        for storey, prods in self._contained.values():
            self.ifc.create_entity(
                "IfcRelContainedInSpatialStructure",
                GlobalId=self._new_guid(),
                OwnerHistory=self.owner_history(),
                RelatedElements=prods,
                RelatingStructure=storey,
            )
        self._aggregated.clear()
        self._contained.clear()

    # -- placement ------------------------------------------------------------------------
    def _ref_dir(self, c: float, s: float) -> Any:
        key = (c, s)
        ent = self._ref_dirs.get(key)
        if ent is None:
            ent = self.ifc.create_entity("IfcDirection", DirectionRatios=(c, s, 0.0))
            self._ref_dirs[key] = ent
        return ent

    def place(
        self,
        product: Any,
        storey: Any,
        storey_elev_m: float,
        x_m: float,
        y_m: float,
        z_abs_m: float,
        yaw_deg: float = 0.0,
    ) -> None:
        """Local placement relative to the (translation-only) storey placement."""
        rad = math.radians(yaw_deg)
        loc = self.ifc.create_entity(
            "IfcCartesianPoint", Coordinates=(float(x_m), float(y_m), z_abs_m - storey_elev_m)
        )
        axis = self.ifc.create_entity(
            "IfcAxis2Placement3D",
            Location=loc,
            Axis=self._z_dir,
            RefDirection=self._ref_dir(math.cos(rad), math.sin(rad)),
        )
        product.ObjectPlacement = self.ifc.create_entity(
            "IfcLocalPlacement",
            PlacementRelTo=storey.ObjectPlacement,
            RelativePlacement=axis,
        )

    # -- geometry -------------------------------------------------------------------------
    def _shape(self, product: Any, solid: Any) -> None:
        rep = self.ifc.create_entity(
            "IfcShapeRepresentation",
            ContextOfItems=self.body_ctx,
            RepresentationIdentifier="Body",
            RepresentationType="SweptSolid",
            Items=[solid],
        )
        product.Representation = self.ifc.create_entity(
            "IfcProductDefinitionShape", Representations=[rep]
        )

    def box(self, product: Any, length_m: float, width_m: float, height_m: float) -> None:
        key = (
            max(0.03, round(length_m, 4)),
            max(0.03, round(width_m, 4)),
            max(0.02, round(height_m, 4)),
        )
        solid = self._box_solids.get(key)
        if solid is None:
            profile = self.ifc.create_entity(
                "IfcRectangleProfileDef", ProfileType="AREA", XDim=key[0], YDim=key[1]
            )
            solid = self.ifc.create_entity(
                "IfcExtrudedAreaSolid",
                SweptArea=profile,
                Position=self._solid_pos,
                ExtrudedDirection=self._z_dir,
                Depth=key[2],
            )
            self._box_solids[key] = solid
        self._shape(product, solid)

    def extruded_polygon(self, product: Any, poly_mm: list[Point2D], height_m: float) -> None:
        if len(poly_mm) < 3:
            return
        pts = [(round(p.x_mm / 1000.0, 4), round(p.y_mm / 1000.0, 4)) for p in poly_mm]
        if pts[0] != pts[-1]:
            pts.append(pts[0])
        ifc_pts = [self.ifc.create_entity("IfcCartesianPoint", Coordinates=pt) for pt in pts]
        polyline = self.ifc.create_entity("IfcPolyline", Points=ifc_pts)
        profile = self.ifc.create_entity(
            "IfcArbitraryClosedProfileDef", ProfileType="AREA", OuterCurve=polyline
        )
        solid = self.ifc.create_entity(
            "IfcExtrudedAreaSolid",
            SweptArea=profile,
            Position=self._solid_pos,
            ExtrudedDirection=self._z_dir,
            Depth=max(0.2, round(height_m, 3)),
        )
        self._shape(product, solid)

    # -- properties -----------------------------------------------------------------------
    def pset(self, obj: Any, name: str, properties: dict[str, Any]) -> None:
        create = self.ifc.create_entity
        props = []
        for prop_name, value in properties.items():
            if value is None:
                continue
            measure = _measure_type(value)
            props.append(
                create(
                    "IfcPropertySingleValue",
                    Name=prop_name,
                    NominalValue=create(measure, _MEASURE_CAST[measure](value)),
                )
            )
        pset = create(
            "IfcPropertySet",
            GlobalId=self._new_guid(),
            OwnerHistory=self.owner_history(),
            Name=name,
            HasProperties=props,
        )
        create(
            "IfcRelDefinesByProperties",
            GlobalId=self._new_guid(),
            OwnerHistory=self.owner_history(),
            RelatedObjects=[obj],
            RelatingPropertyDefinition=pset,
        )


def _build_storeys_and_spaces(
    w: _BatchedIfcWriter,
    ifc_api: Any,
    building_ifc: Any,
    building: BuildingModel,
    lumen_by_room: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, float], dict[str, Room]]:
    """Create IFC4 storeys and extruded IfcSpace entities for every room."""
    ifc = w.ifc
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
        space = w.create_product("IfcSpace", f"{rm.id} - {rm.raw_label}")
        space.LongName = rm.raw_label
        w.aggregate(st, space)
        w.place(space, st, elev_m, 0.0, 0.0, elev_m)
        w.extruded_polygon(space, rm.polygon_mm, rm.ceiling_height_mm / 1000.0)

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
        w.pset(space, "Pset_CyElecSpace", props)

    return storey_by_floor, elev_by_floor, room_by_id


def _build_boards_and_circuits(
    w: _BatchedIfcWriter,
    ifc_api: Any,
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
    mdb = w.create_product("IfcElectricDistributionBoard", b.db_anchor.id)
    w.contain(mdb_st, mdb)
    w.place(
        mdb,
        mdb_st,
        mdb_elev,
        b.db_anchor.location_mm.x_mm / 1000.0,
        b.db_anchor.location_mm.y_mm / 1000.0,
        mdb_elev + 1.50,
    )
    w.box(mdb, 0.50, 0.18, 0.65)
    w.pset(
        mdb,
        "Pset_CyElecBoard",
        {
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
        ent = w.create_product("IfcElectricDistributionBoard", sb.board_id)
        w.contain(sb_st, ent)
        w.place(
            ent,
            sb_st,
            sb_elev,
            sb.location_mm.x_mm / 1000.0,
            sb.location_mm.y_mm / 1000.0,
            sb_elev + 1.50,
        )
        w.box(ent, 0.42, 0.16, 0.55)
        w.pset(
            ent,
            "Pset_CyElecBoard",
            {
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
        csys = ifc_api.run("system.add_system", w.ifc, ifc_class="IfcDistributionCircuit")
        csys.Name = c.spec.circuit_id
        csys.Description = c.spec.description
        w.pset(
            csys,
            "Pset_CyElecCircuit",
            {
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


def _export_devices(
    w: _BatchedIfcWriter,
    result: Phase2DesignResult,
    storey_by_floor: dict[str, Any],
    elev_by_floor: dict[str, float],
    room_by_id: dict[str, Room],
    sys_products: dict[str, list[Any]],
) -> None:
    """Create 3D IFC4 electrical devices with ``Pset_CyElecDevice``."""
    default_floor = next(iter(storey_by_floor.keys()))
    for dev in result.spatial.devices:
        rm = room_by_id.get(dev.room_id)
        flr = rm.floor if (rm is not None and rm.floor in storey_by_floor) else default_floor
        st = storey_by_floor[flr]
        elev_m = elev_by_floor[flr]
        ifc_cls = _DEVICE_IFC_CLASS.get(dev.device_type, "IfcElectricAppliance")

        ent = w.create_product(ifc_cls, f"{dev.device_id} ({dev.label})")
        w.contain(st, ent)
        z_m = elev_m + (dev.mounting_height_mm / 1000.0)
        w.place(
            ent,
            st,
            elev_m,
            dev.location_mm.x_mm / 1000.0,
            dev.location_mm.y_mm / 1000.0,
            z_m,
            dev.wall_angle_deg,
        )
        lx, wy, hz = _device_box_dims_m(dev.device_type)
        w.box(ent, lx, wy, hz)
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
        w.pset(ent, "Pset_CyElecDevice", d_props)

        if dev.circuit_id and dev.circuit_id in sys_products:
            sys_products[dev.circuit_id].append(ent)


def _export_conduits(
    w: _BatchedIfcWriter,
    result: Phase2DesignResult,
    storey_by_floor: dict[str, Any],
    elev_by_floor: dict[str, float],
    room_by_id: dict[str, Room],
    sys_products: dict[str, list[Any]],
) -> None:
    """Create routed ``IfcCableCarrierSegment`` conduit trunks with ``Pset_CyElecConduit``."""
    default_floor = next(iter(storey_by_floor.keys()))
    circ_by_id: dict[str, SolvedCircuit] = {c.spec.circuit_id: c for c in result.design.circuits}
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
        elev_m = elev_by_floor[flr]
        z_conduit = elev_m + (2.65 if is_lighting else 0.05)
        prods = sys_products.get(rc.circuit_id)

        for idx, seg in enumerate(rc.segments):
            dx = (seg.end_mm.x_mm - seg.start_mm.x_mm) / 1000.0
            dy = (seg.end_mm.y_mm - seg.start_mm.y_mm) / 1000.0
            seg_len = math.hypot(dx, dy)
            if seg_len < 0.05:
                continue
            mid_x = ((seg.start_mm.x_mm + seg.end_mm.x_mm) / 2.0) / 1000.0
            mid_y = ((seg.start_mm.y_mm + seg.end_mm.y_mm) / 2.0) / 1000.0
            ang_deg = math.degrees(math.atan2(dy, dx))
            seg_ent = w.create_product("IfcCableCarrierSegment", f"{rc.circuit_id}-SEG-{idx + 1}")
            w.contain(st, seg_ent)
            w.place(seg_ent, st, elev_m, mid_x, mid_y, z_conduit, ang_deg)
            w.box(seg_ent, seg_len, 0.032, 0.032)
            w.pset(
                seg_ent,
                "Pset_CyElecConduit",
                {
                    "CircuitId": rc.circuit_id,
                    "Containment": circ.recommended_containment,
                    "LengthM": round(seg_len, 3),
                },
            )
            if prods is not None:
                prods.append(seg_ent)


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

    writer = _BatchedIfcWriter(ifc, body_ctx)
    lumen_by_room = {lc.room_id: lc for lc in design.lumen_checks}
    storey_by_floor, elev_by_floor, room_by_id = _build_storeys_and_spaces(
        writer, ifc_api, bldg, b, lumen_by_room
    )
    circuit_sys_map = _build_boards_and_circuits(
        writer, ifc_api, result, storey_by_floor, elev_by_floor
    )
    sys_products: dict[str, list[Any]] = {cid: [] for cid in circuit_sys_map}
    _export_devices(writer, result, storey_by_floor, elev_by_floor, room_by_id, sys_products)
    _export_conduits(writer, result, storey_by_floor, elev_by_floor, room_by_id, sys_products)
    writer.flush_relationships()

    for cid, prods in sys_products.items():
        if prods and cid in circuit_sys_map:
            ifc_api.run(
                "system.assign_system",
                ifc,
                products=prods,
                system=circuit_sys_map[cid],
            )

    ifc.write(str(out_path))
    return out_path
