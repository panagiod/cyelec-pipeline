"""Cyprus Per-Point (τιμή ανά σημείο) BOQ pricing schedule & Section 11 Builders' Work (BWIC)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable

from cyelec.models.electrical import CircuitCategory, ElectricalDesignResult
from cyelec.models.spatial import DeviceType, SpatialLayoutResult
from cyelec.standards_loader import CyprusBoqRates, StandardsBundle

_AddBoqItem = Callable[[str, str, str, str, float, float], None]

_EN_SUFFIX = "(All-in Cyprus Point Rate — incl. conduit, cable, backbox & accessory)"
_EL_SUFFIX = "(Τιμή ανά Σημείο Κύπρου — συμπ. σωλήνα, καλώδιο, κουτί & εξάρτημα)"


def add_boq_per_point_schedule(
    _add: _AddBoqItem,
    design: ElectricalDesignResult,
    rates: CyprusBoqRates,
    standards: StandardsBundle,
    spatial: SpatialLayoutResult | None,
) -> int:
    """Emit Cyprus all-in per-point lines (zero cable/conduit double-counting).

    Returns total billable concealed masonry electrical points for Section 11 chasing calc.
    """
    pp = rates.per_point_eur
    acc = rates.accessories_eur

    if spatial is not None and spatial.devices:
        dev_counts = Counter(d.device_type for d in spatial.devices)
        n_lum = dev_counts[DeviceType.LUMINAIRE]
        n_pendant = dev_counts[DeviceType.PENDANT_LIGHT]
        n_sconce = dev_counts[DeviceType.WALL_SCONCE]
        n_mirror = dev_counts[DeviceType.MIRROR_LIGHT]
        n_fan = dev_counts[DeviceType.EXHAUST_FAN]
        n_dimmer = dev_counts[DeviceType.DIMMER_SWITCH]
        n_sw_2w = sum(
            1
            for d in spatial.devices
            if d.device_type == DeviceType.SWITCH
            and ("2W" in (d.switch_type or "") or "INT" in (d.switch_type or ""))
        )
        n_sw_1w = max(0, dev_counts[DeviceType.SWITCH] - n_sw_2w)
        n_sock = dev_counts[DeviceType.SOCKET_TWIN]
        n_out_light = (
            dev_counts[DeviceType.OUTDOOR_PIR_LIGHT] + dev_counts[DeviceType.EXTERIOR_FACADE_LIGHT]
        )
        n_out_sock = dev_counts[DeviceType.EXTERIOR_SOCKET_IP65]
        n_ac = dev_counts[DeviceType.SPLIT_AC]
        n_cooker = dev_counts[DeviceType.COOKER_OUTLET] or dev_counts[
            DeviceType.COOKER_CONTROL_UNIT
        ]
        n_oven = dev_counts[DeviceType.OVEN_OUTLET]
        n_wh = dev_counts[DeviceType.WATER_HEATER_ISOLATOR] or dev_counts[
            DeviceType.WATER_HEATER_DP_SWITCH
        ]
        n_fcu = dev_counts[DeviceType.KITCHEN_FCU] + dev_counts[DeviceType.APPLIANCE_OUTLET]
        n_shutter = dev_counts[DeviceType.SHUTTER_SWITCH]
        n_thermo = dev_counts[DeviceType.ROOM_THERMOSTAT]
        n_heater = dev_counts[DeviceType.HEATER_DP_SWITCH]
        n_towel = dev_counts[DeviceType.TOWEL_RAIL_FCU]
        n_data = dev_counts[DeviceType.DATA_RJ45]
        n_tv = dev_counts[DeviceType.TV_OUTLET]
        n_smoke = dev_counts[DeviceType.SMOKE_DETECTOR] + dev_counts[DeviceType.HEAT_DETECTOR]
    else:
        n_lum = max(2, len(design.building.rooms) * 2)
        n_pendant = 0
        n_sconce = 0
        n_wet = sum(1 for r in design.building.rooms if r.is_wet_room)
        n_mirror = n_wet
        n_fan = n_wet
        n_dimmer = 0
        n_sw_1w = len(design.building.rooms)
        n_sw_2w = 0
        n_sock = sum(
            standards.room_templates.rooms[r.normalized_type].socket_count_default
            for r in design.building.rooms
        )
        n_out_light = 0
        n_out_sock = 0
        n_ac = sum(1 for c in design.circuits if c.spec.category == CircuitCategory.SPLIT_AC)
        n_cooker = sum(1 for c in design.circuits if c.spec.category == CircuitCategory.COOKER)
        n_oven = sum(1 for c in design.circuits if c.spec.category == CircuitCategory.OVEN)
        n_wh = sum(1 for c in design.circuits if c.spec.category == CircuitCategory.WATER_HEATER)
        n_fcu = sum(1 for c in design.circuits if c.spec.category == CircuitCategory.APPLIANCE)
        n_shutter = 0
        n_thermo = 0
        n_heater = 0
        n_towel = 0
        n_data = 0
        n_tv = 0
        n_smoke = 0

    # Section 03 — Lighting & Switching All-In Points
    _add(
        "Lighting",
        f"Ceiling Luminaire Point {_EN_SUFFIX}",
        f"Φωτιστικό Σημείο Οροφής {_EL_SUFFIX}",
        "pt",
        n_lum,
        pp.get("lighting_point", 58.0),
    )
    _add(
        "Lighting",
        f"Feature / Dining Pendant Luminaire Point {_EN_SUFFIX}",
        f"Φωτιστικό Σημείο Κρεμαστού Τραπεζαρίας {_EL_SUFFIX}",
        "pt",
        n_pendant,
        pp.get("pendant_light_point", 76.0),
    )
    _add(
        "Lighting",
        f"Decorative LED Wall Sconce Point {_EN_SUFFIX}",
        f"Φωτιστικό Σημείο Τοίχου / Απλίκα {_EL_SUFFIX}",
        "pt",
        n_sconce,
        pp.get("wall_sconce_point", 68.0),
    )
    _add(
        "Lighting",
        f"IP44 Bathroom Vanity Mirror Light Point {_EN_SUFFIX}",
        f"Φωτιστικό Σημείο Καθρέφτη Μπάνιου IP44 {_EL_SUFFIX}",
        "pt",
        n_mirror,
        pp.get("mirror_light_ip44_point", 72.0),
    )
    _add(
        "Lighting",
        f"IP65 Exterior Facade / PIR Floodlight Point {_EN_SUFFIX}",
        f"Εξωτερικό Φωτιστικό Σημείο IP65 / PIR {_EL_SUFFIX}",
        "pt",
        n_out_light,
        pp.get("outdoor_ip65_light_point", 105.0),
    )
    _add(
        "Lighting",
        f"10 A 1-Way Lighting Switch Point {_EN_SUFFIX}",
        f"Σημείο Διακόπτη Φωτισμού Απλού 10 A {_EL_SUFFIX}",
        "pt",
        n_sw_1w,
        pp.get("switch_point", 42.0),
    )
    _add(
        "Lighting",
        f"10 A 2-Way / Intermediate Switch Point {_EN_SUFFIX}",
        f"Σημείο Διακόπτη Αλέ-Ρετούρ / Μεσαίου 10 A {_EL_SUFFIX}",
        "pt",
        n_sw_2w,
        pp.get("two_way_switch_point", 52.0),
    )
    _add(
        "Lighting",
        f"LED Trailing-Edge Dimmer Switch Point {_EN_SUFFIX}",
        f"Σημείο Ρυθμιστή Έντασης LED (Dimmer) {_EL_SUFFIX}",
        "pt",
        n_dimmer,
        pp.get("dimmer_point", 75.0),
    )

    # Section 04 — Power Outlets & Fixed Appliance All-In Points
    _add(
        "Accessories",
        f"Twin 13 A BS 1363 Switched Socket-Outlet Point {_EN_SUFFIX}",
        f"Σημείο Διπλού Ρευματοδότη 13 A BS 1363 {_EL_SUFFIX}",
        "pt",
        n_sock,
        pp.get("twin_13a_socket_point", 68.0),
    )
    _add(
        "Accessories",
        f"IP65 Weatherproof 13 A Exterior Twin Socket Point {_EN_SUFFIX}",
        f"Σημείο Εξωτερικού Στεγανού Ρευματοδότη IP65 {_EL_SUFFIX}",
        "pt",
        n_out_sock,
        pp.get("outdoor_ip65_socket_point", 95.0),
    )
    _add(
        "Accessories",
        f"45 A Cooker Point (CCU + Outlet, 6 mm² Cu radial) {_EN_SUFFIX}",
        f"Σημείο Ηλεκτρικής Κουζίνας 45 A (6 mm² Cu) {_EL_SUFFIX}",
        "pt",
        n_cooker,
        pp.get("cooker_45a_point", 145.0),
    )
    _add(
        "Accessories",
        f"20 A Dedicated Electric Oven Point (2.5–4 mm² Cu) {_EN_SUFFIX}",
        f"Σημείο Ανεξάρτητου Φούρνου 20 A {_EL_SUFFIX}",
        "pt",
        n_oven,
        pp.get("oven_20a_point", 98.0),
    )
    _add(
        "Accessories",
        f"20 A Electric Water Heater DP Switch & Flex Point {_EN_SUFFIX}",
        f"Σημείο Θερμοσίφωνα 20 A με Διπολικό Διακόπτη {_EL_SUFFIX}",
        "pt",
        n_wh,
        pp.get("water_heater_20a_point", 95.0),
    )
    _add(
        "Accessories",
        f"13 A Switched FCU / Fixed Kitchen Appliance Point {_EN_SUFFIX}",
        f"Σημείο Σταθερής Συσκευής Κουζίνας 13 A SFCU {_EL_SUFFIX}",
        "pt",
        n_fcu,
        pp.get("appliance_13a_fcu_point", 78.0),
    )

    # Section 05 — HVAC, Shutters, Ventilation & Heating Points
    _add(
        "Mechanical & Plant",
        f"20 A DP Split A/C Isolator Point (2.5–4 mm² radial) {_EN_SUFFIX}",
        f"Σημείο Κλιματιστικού Split A/C 20 A {_EL_SUFFIX}",
        "pt",
        n_ac,
        pp.get("ac_isolator_point", 95.0),
    )
    _add(
        "Mechanical & Plant",
        f"IP44 Bathroom Exhaust Fan + 3P Isolator Point {_EN_SUFFIX}",
        f"Σημείο Ανεμιστήρα Μπάνιου IP44 + Τριπολικού Διακόπτη {_EL_SUFFIX}",
        "pt",
        n_fan,
        pp.get("exhaust_fan_point", 115.0),
    )
    _add(
        "Mechanical & Plant",
        f"Motorized Window Shutter Up/Down Switch Point {_EN_SUFFIX}",
        f"Σημείο Ηλεκτρικού Ρολού (Διακόπτης & Παροχή) {_EL_SUFFIX}",
        "pt",
        n_shutter,
        pp.get("shutter_point", 72.0),
    )
    _add(
        "Mechanical & Plant",
        f"Room Heating/Cooling Thermostat Point {_EN_SUFFIX}",
        f"Σημείο Θερμοστάτη Χώρου (Θέρμανση / VRV) {_EL_SUFFIX}",
        "pt",
        n_thermo,
        pp.get("thermostat_point", 88.0),
    )
    _add(
        "Mechanical & Plant",
        f"20 A DP Space Heater Point {_EN_SUFFIX}",
        f"Σημείο Θέρμανσης 20 A Διπολικού Διακόπτη {_EL_SUFFIX}",
        "pt",
        n_heater,
        pp.get("heater_20a_point", 92.0),
    )
    _add(
        "Mechanical & Plant",
        f"13 A SFCU Bathroom Heated Towel Rail Point {_EN_SUFFIX}",
        f"Σημείο Θερμαινόμενης Πετσετοκρεμάστρας 13 A SFCU {_EL_SUFFIX}",
        "pt",
        n_towel,
        pp.get("towel_rail_fcu_point", 82.0),
    )

    # Section 06 — ELV Data, TV & Smoke Points
    _add(
        "ELV & Security",
        f"Dual Cat6 UTP RJ45 Data Point (star run to rack) {_EN_SUFFIX}",
        f"Σημείο Δεδομένων Διπλού Cat6 RJ45 {_EL_SUFFIX}",
        "pt",
        n_data,
        pp.get("elv_data_rj45_point", 85.0),
    )
    _add(
        "ELV & Security",
        f"TV / SAT Coaxial Point (RG6 star run to rack) {_EN_SUFFIX}",
        f"Σημείο Τηλεόρασης / Δορυφορικής RG6 {_EL_SUFFIX}",
        "pt",
        n_tv,
        pp.get("elv_tv_point", 65.0),
    )
    _add(
        "ELV & Security",
        f"Interlinked Optical Smoke / Heat Detector Point (BS 5839-6) {_EN_SUFFIX}",
        f"Σημείο Ανιχνευτή Καπνού / Θερμότητας (BS 5839-6) {_EL_SUFFIX}",
        "pt",
        n_smoke,
        pp.get("smoke_detector_point", 78.0),
    )

    n_emg_circ = sum(
        1 for c in design.circuits if c.spec.category == CircuitCategory.EMERGENCY_LIGHTING
    )
    if n_emg_circ > 0 and (
        spatial is None
        or not any(d.device_type == DeviceType.EMERGENCY_LUMINAIRE for d in spatial.devices)
    ):
        n_emg_pts = max(4, len(design.building.rooms))
        _add(
            "Lighting",
            f"BS 5266 3h LED Emergency Luminaire Point {_EN_SUFFIX}",
            f"Σημείο Φωτιστικού Ασφαλείας LED 3 ωρών (BS 5266) {_EL_SUFFIX}",
            "pt",
            n_emg_pts,
            pp.get("emergency_luminaire_point", 135.0),
        )

    n_fa_circ = sum(1 for c in design.circuits if c.spec.category == CircuitCategory.FIRE_ALARM)
    if n_fa_circ > 0:
        _add(
            "ELV & Security",
            "BS 5839 Fire Alarm Panel Lockable Red Fused Connection Unit (3 A)",
            "Ασφαλειοδιακόπτης Πυρανίχνευσης (BS 5839, κλειδωμένος, κόκκινος)",
            "no.",
            n_fa_circ,
            acc.get("fire_alarm_spur", 95.0),
        )

    return int(
        n_lum
        + n_pendant
        + n_sconce
        + n_mirror
        + n_fan
        + n_sw_1w
        + n_sw_2w
        + n_dimmer
        + n_sock
        + n_out_light
        + n_out_sock
        + n_ac
        + n_cooker
        + n_oven
        + n_wh
        + n_fcu
        + n_shutter
        + n_thermo
        + n_heater
        + n_towel
        + n_data
        + n_tv
        + n_smoke
    )


def add_boq_builders_work(
    _add: _AddBoqItem,
    design: ElectricalDesignResult,
    rates: CyprusBoqRates,
    total_points: int,
) -> None:
    """Append Section 11: Builders' Work in Connection with Electrical (BWIC) & Preliminaries."""
    bw = rates.builders_work_eur
    n_boards = max(1, 1 + len(design.sub_mains))
    area_m2 = max(10.0, round(design.building.total_floor_area_m2, 1))

    _add(
        "Builders Work",
        "Masonry Wall Chasing, Back-Box Cutting & Conduit Fixing (per electrical point)",
        "Σκάψιμο Τοιχοποιίας (Κανάλια), Κοπή Κουτιών & Στερέωση Σωληνώσεων (ανά σημείο)",
        "pt",
        max(1, total_points),
        bw.get("masonry_chasing_per_point", 14.0),
    )
    _add(
        "Builders Work",
        "Reinforced Concrete Slab / Beam Core-Drilling & Fire-Stopping for Board Risers",
        "Διάτρηση Πλάκας Οπλισμένου Σκυροδέματος & Πυροφραγή Ανόδων Πινάκων",
        "no.",
        n_boards,
        bw.get("core_drilling_per_board", 65.0),
    )
    _add(
        "Builders Work",
        "Making Good Plasterwork, Cement Mortar Filling & Chasing Reinstatement",
        "Αποκατάσταση Επιχρισμάτων, Σοβάτισμα Καναλιών & Οικοδομικά Μερεμέτια",
        "m²",
        area_m2,
        bw.get("making_good_plaster_per_m2", 3.50),
    )
    _add(
        "Builders Work",
        "Electrical Contractor Site Preliminaries, Access Scaffolding, Supervision & Welfare",
        "Γενικά Έξοδα Εργοταξίου Ηλεκτρολόγου, Ικριώματα, Επίβλεψη & Ασφάλεια",
        "item",
        1,
        bw.get("site_preliminaries_lump", 350.0),
    )
