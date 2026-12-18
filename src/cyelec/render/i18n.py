"""Bilingual EN / EL / Bilingual labels & ETEK tenant branding helpers for deliverables."""

from __future__ import annotations

from cyelec.models.building import RoomType
from cyelec.models.electrical import ReportLanguage, TenantBranding

_STRINGS: dict[str, tuple[str, str]] = {
    "report_title": (
        "BS 7671 & Cyprus EAC Electrical Design Report",
        "ΜΕΛΕΤΗ ΗΛΕΚΤΡΟΛΟΓΙΚΗΣ ΕΓΚΑΤΑΣΤΑΣΗΣ — BS 7671 & ΑΗΚ",
    ),
    "sld_title": (
        "SINGLE-LINE DIAGRAM (SLD)",
        "ΜΟΝΟΓΡΑΜΜΙΚΟ ΔΙΑΓΡΑΜΜΑ (SLD)",
    ),
    "eac_pack_title": (
        "CYPRUS EAC PLAN-APPROVAL SUBMISSION PACK",
        "ΦΑΚΕΛΟΣ ΥΠΟΒΟΛΗΣ ΣΧΕΔΙΩΝ ΑΗΚ",
    ),
    "load_schedule_title": (
        "LOAD SCHEDULE",
        "ΠΙΝΑΚΑΣ ΦΟΡΤΙΩΝ",
    ),
    "boq_title": (
        "Bill of Quantities (Indicative EUR + 19% Cyprus VAT)",
        "ΠΡΟΜΕΤΡΗΣΗ & ΚΟΣΤΟΛΟΓΗΣΗ (BOQ — EUR + 19% ΦΠΑ Κύπρου)",
    ),
    "statutory_notice": (
        "Automated deterministic design output requires formal review, verification, "
        "and stamp by a licensed ETEK Electrical Engineer before EAC submission.",
        "Η παρούσα μελέτη απαιτεί έλεγχο, επαλήθευση και σφραγίδα από εγγεγραμμένο "
        "Ηλεκτρολόγο Μηχανικό ΕΤΕΚ πριν την υποβολή στην ΑΗΚ.",
    ),
    "etek_signoff": (
        "Statutory ETEK Electrical Engineer Sign-Off",
        "Υπογραφή & Σφραγίδα Ηλεκτρολόγου Μηχανικού ΕΤΕΚ",
    ),
    # Floorplan sheets (E-100 / E-101 / E-102 / E-103)
    "sheet_e100": (
        "E-100 COMBINED ELECTRICAL LAYOUT (LIGHTING, POWER, ELV & SITE)",
        "E-100 ΣΥΝΔΥΑΣΜΕΝΗ ΗΛΕΚΤΡΟΛΟΓΙΚΗ ΚΑΤΟΨΗ (ΦΩΤΙΣΜΟΣ, ΙΣΧΥΣ, ΑΣΘΕΝΗ & ΕΞΩΤΕΡΙΚΑ)",
    ),
    "sheet_e101": (
        "E-101 LIGHTING, PHOTOMETRICS & SWITCHING LAYOUT",
        "E-101 ΚΑΤΟΨΗ ΦΩΤΙΣΜΟΥ, ΦΩΤΟΜΕΤΡΙΑΣ & ΔΙΑΚΟΠΤΩΝ",
    ),
    "sheet_e102": (
        "E-102 POWER SOCKETS, APPLIANCES, HVAC & PLANT LAYOUT",
        "E-102 ΚΑΤΟΨΗ ΡΕΥΜΑΤΟΔΟΤΩΝ ΙΣΧΥΟΣ, ΣΥΣΚΕΥΩΝ & Η/Μ",
    ),
    "sheet_e103": (
        "E-103 ELV, TELECOM, SECURITY, INTERCOM & LIFE SAFETY",
        "E-103 ΚΑΤΟΨΗ ΑΣΘΕΝΩΝ ΡΕΥΜΑΤΩΝ, ΤΗΛΕΠΙΚΟΙΝΩΝΙΩΝ & ΑΣΦΑΛΕΙΑΣ",
    ),
    "sheet_e104": (
        "E-104 SITE WORKS, TRENCHING, EARTHING & LPS",
        "E-104 ΕΞΩΤΕΡΙΚΑ ΕΡΓΑ, ΕΚΣΚΑΦΕΣ, ΓΕΙΩΣΗ & ΑΝΤΙΚΕΡΑΥΝΙΚΗ",
    ),
    "sheet_e202": (
        "E-202 VERTICAL RISER & 18mm DIN-RAIL DB SCHEDULE",
        "E-202 ΚΑΤΑΚΟΡΥΦΟ ΔΙΑΓΡΑΜΜΑ & ΠΙΝΑΚΕΣ ΡΑΓΑΣ DIN 18mm",
    ),
    "sheet_e203": (
        "E-203 TIME-CURRENT (I-t) SELECTIVITY & IEC 60909 FAULT COORDINATION",
        "E-203 ΕΠΙΛΕΚΤΙΚΟΤΗΤΑ ΧΡΟΝΟΥ-ΡΕΥΜΑΤΟΣ (I-t) & ΒΡΑΧΥΚΥΚΛΩΜΑ IEC 60909",
    ),
    "sheet_e204": (
        "E-204 MAIN & SECONDARY DISTRIBUTION BOARD DESIGNS",
        "E-204 ΣΧΕΔΙΑ ΚΥΡΙΟΥ & ΔΕΥΤΕΡΕΥΟΝΤΩΝ ΠΙΝΑΚΩΝ ΔΙΑΝΟΜΗΣ",
    ),
    "sheet_e301": (
        "E-301 CYPRUS EAC (ΑΗΚ) & BS 7671 CONSTRUCTION DETAILS & GENERAL NOTES",
        "E-301 ΚΑΤΑΣΚΕΥΑΣΤΙΚΕΣ ΛΕΠΤΟΜΕΡΕΙΕΣ ΑΗΚ / BS 7671 & ΓΕΝΙΚΕΣ ΣΗΜΕΙΩΣΕΙΣ",
    ),
    # SLD (E-201)
    "sld_service_cutout": ("EAC SERVICE CUT-OUT", "ΑΣΦΑΛΕΙΑ ΠΑΡΟΧΗΣ ΑΗΚ"),
    "sld_meter_kwh": ("EAC kWh METER", "ΜΕΤΡΗΤΗΣ kWh ΑΗΚ"),
    "sld_meter_bi": ("EAC BIDIRECTIONAL METER", "ΑΜΦΙΔΡΟΜΟΣ ΜΕΤΡΗΤΗΣ ΑΗΚ"),
    "sld_main_isolator": ("MAIN ISOLATOR", "ΓΕΝΙΚΟΣ ΔΙΑΚΟΠΤΗΣ"),
    "sld_main_mccb": ("MAIN MCCB", "ΓΕΝΙΚΟΣ MCCB"),
    "sld_main_rcd_s": ("MAIN RCD 100mA TYPE-S", "ΚΥΡΙΟΣ ΔΔΕ 100mA ΤΥΠΟΥ S"),
    "sld_time_delayed": ("TIME-DELAYED (TT)", "ΧΡΟΝΟΚΑΘΥΣΤΕΡΗΣΗΣ (TT)"),
    "sld_main_bonding": (
        "10mm² Main Bonding (≤0.5Ω): Water/Gas/Steel",
        "10mm² Κύρια Ισοδυν. Γεφύρωση (≤0.5Ω)",
    ),
    "sld_mec": (
        "16mm² Cu Main Earth Conductor (MEC)",
        "16mm² Cu Κύριος Αγωγός Γείωσης (MEC)",
    ),
    "sld_pv_header": (
        "RES OWN CONSUMPTION PV (EAC 2026)",
        "Φ/Β ΙΔΙΑΣ ΚΑΤΑΝΑΛΩΣΗΣ (ΑΗΚ 2026)",
    ),
    # E-202 Riser
    "e202_sec_a": (
        "A. VERTICAL RISER SCHEMATIC (POWER / ELV / PV / EARTHING)",
        "Α. ΚΑΤΑΚΟΡΥΦΟ ΔΙΑΓΡΑΜΜΑ (ΙΣΧΥΣ / ΑΣΘΕΝΗ / Φ/Β / ΓΕΙΩΣΗ)",
    ),
    "e202_sec_b": (
        "B. 18mm DIN-RAIL DB SCHEDULE & IEC 61439 SUMMARY",
        "Β. ΠΙΝΑΚΑΣ ΡΑΓΩΝ DIN 18mm & ΣΥΝΟΨΗ IEC 61439",
    ),
    "e202_site": ("SITE / STREET", "ΟΙΚΟΠΕΔΟ / ΟΔΟΣ"),
    "e202_roof": ("ROOF", "ΔΩΜΑ / ΣΤΕΓΗ"),
    "e202_eac_mc": ("EAC METER CABINET", "ΕΡΜΑΡΙΟ ΜΕΤΡΗΤΗ ΑΗΚ"),
    "e202_fiber_pit": ("CYTA FIBER PIT", "ΦΡΕΑΤΙΟ ΟΠΤΙΚΗΣ CYTA"),
    "e202_earth_pit": ("EARTH PIT (EP)", "ΦΡΕΑΤΙΟ ΓΕΙΩΣΗΣ (EP)"),
    # E-203 Selectivity
    "e203_x_axis": (
        "Prospective / Overload Current I (Amperes, Log Scale)",
        "Προσδοκώμενο Ρεύμα Σφάλματος / Υπερφόρτισης I (A, Λογ. Κλίμακα)",
    ),
    "e203_y_axis": (
        "Operating Time t (Seconds, Log Scale)",
        "Χρόνος Απόζευξης t (Δευτερόλεπτα, Λογ. Κλίμακα)",
    ),
    "e203_legend": ("PROTECTIVE CURVE LEGEND", "ΥΠΟΜΝΗΜΑ ΚΑΜΠΥΛΩΝ ΠΡΟΣΤΑΣΙΑΣ"),
    "e203_table_hdr": (
        "IEC 60909 FAULT LEVEL & SELECTIVITY SCHEDULE BY BOARD",
        "ΠΙΝΑΚΑΣ ΒΡΑΧΥΚΥΚΛΩΜΑΤΟΣ IEC 60909 & ΕΠΙΛΕΚΤΙΚΟΤΗΤΑΣ ΑΝΑ ΠΙΝΑΚΑ",
    ),
    # E-204 Board Designs
    "e204_role_main": ("MAIN BOARD", "ΚΥΡΙΟΣ ΠΙΝΑΚΑΣ"),
    "e204_role_meter_bank": ("EAC MULTI-METER BANK", "ΚΕΝΤΡΙΚΟ ΠΕΔΙΟ ΜΕΤΡΗΤΩΝ ΑΗΚ"),
    "e204_role_floor": ("SECONDARY FLOOR DB", "ΥΠΟΠΙΝΑΚΑΣ ΟΡΟΦΟΥ"),
    "e204_role_pool": ("SECONDARY IP65 POOL DB", "ΥΠΟΠΙΝΑΚΑΣ ΠΙΣΙΝΑΣ IP65"),
    "e204_role_eps": ("SECONDARY EPS BACKUP DB", "ΥΠΟΠΙΝΑΚΑΣ ΕΦΕΔΡΕΙΑΣ EPS"),
    "e204_role_ev": ("SECONDARY EV PARKING DB", "ΥΠΟΠΙΝΑΚΑΣ EV ΣΤΑΘΜΕΥΣΗΣ (DB-EV)"),
    "e204_role_func": ("SECONDARY FUNCTIONAL SDB", "ΛΕΙΤΟΥΡΓΙΚΟΣ ΥΠΟΠΙΝΑΚΑΣ SDB"),
    "e204_door_hdr": (
        "INSIDE-DOOR CIRCUIT DIRECTORY (BS 7671 REG 514.9.1 / HMY 58.18-1)",
        "ΠΙΝΑΚΑΣ ΚΥΚΛΩΜΑΤΩΝ ΘΥΡΑΣ (BS 7671 ΚΑΝ. 514.9.1 / Η.Μ.Υ. 58.18-1)",
    ),
    "e204_col_way": ("Way", "Αρ."),
    "e204_col_id": ("Ref", "Κωδ."),
    "e204_col_ph": ("Ph", "Φ."),
    "e204_col_dev": ("Protective Device", "Συσκευή Προστασίας"),
    "e204_col_cab": ("Cable", "Καλώδιο"),
    "e204_col_desc": ("Circuit Description / Room", "Περιγραφή Κυκλώματος / Χώρος"),
    # E-104 Site Plan
    "e104_street": (
        "PUBLIC STREET — EAC (ΑΗΚ) LV NETWORK & CYTA FIBER CORRIDOR",
        "ΔΗΜΟΣΙΟΣ ΔΡΟΜΟΣ — ΔΙΚΤΥΟ ΧΤ ΑΗΚ & ΟΠΤΙΚΗ ΙΝΑ CYTA",
    ),
    "e104_plot": ("PLOT BOUNDARY", "ΟΡΙΑ ΟΙΚΟΠΕΔΟΥ — ΕΠΑΛΗΘΕΥΣΗ ΣΕ ΚΤΗΜΑΤΟΛΟΓΙΚΟ"),
    "e104_bldg": ("BUILDING ENVELOPE", "ΠΕΡΙΓΡΑΜΜΑ ΚΤΙΡΙΟΥ"),
    "e104_ring": (
        "FOUNDATION / RING EARTH ELECTRODE (30x3.5mm Cu/Galv Tape + Test Links)",
        "ΘΕΜΕΛΙΑΚΗ / ΔΑΚΤΥΛΙΟΕΙΔΗΣ ΓΕΙΩΣΗ (ΤΑΙΝΙΑ 30x3.5mm + ΣΗΜΕΙΑ ΕΛΕΓΧΟΥ)",
    ),
    "e104_sec_a": (
        "A. UNDERGROUND TRENCH & EARTHING SPECIFICATION",
        "Α. ΠΡΟΔΙΑΓΡΑΦΕΣ ΥΠΟΓΕΙΩΝ ΕΚΣΚΑΦΩΝ & ΓΕΙΩΣΗΣ",
    ),
    "e104_sec_b": (
        "B. IEC 62305-2 LIGHTNING RISK ASSESSMENT",
        "Β. ΜΕΛΕΤΗ ΚΙΝΔΥΝΟΥ ΚΕΡΑΥΝΟΥ (IEC 62305-2)",
    ),
    "e104_eac_mc": ("EAC-MC METER", "ΕΡΜΑΡΙΟ ΑΗΚ"),
    "e104_ep": ("EARTH PIT (EP)", "ΦΡΕΑΤΙΟ ΓΕΙΩΣΗΣ (EP)"),
    # E-301 Details & Notes
    "e301_sec_a_17": (
        "A. GENERAL ELECTRICAL NOTES (BS 7671:2008+A3 / Κ.Δ.Π. 168/2017 / ΑΗΚ)",
        "Α. ΓΕΝΙΚΕΣ ΗΛΕΚΤΡΟΛΟΓΙΚΕΣ ΣΗΜΕΙΩΣΕΙΣ (BS 7671 17η Έκδ. / Κ.Δ.Π. 168/2017 / ΑΗΚ)",
    ),
    "e301_sec_a_18": (
        "A. GENERAL ELECTRICAL NOTES (BS 7671 18TH ED. A2 OPT-IN / ΑΗΚ)",
        "Α. ΓΕΝΙΚΕΣ ΗΛΕΚΤΡΟΛΟΓΙΚΕΣ ΣΗΜΕΙΩΣΕΙΣ (BS 7671 18η Έκδ. A2 / ΑΗΚ)",
    ),
    "e301_sec_b": (
        "B. STANDARD MOUNTING HEIGHTS (CYPRUS PRACTICE)",
        "Β. ΤΥΠΟΠΟΙΗΜΕΝΑ ΥΨΗ ΤΟΠΟΘΕΤΗΣΗΣ (ΠΡΑΚΤΙΚΗ ΚΥΠΡΟΥ)",
    ),
    "e301_sec_c": (
        "C. CYPRUS EAC TT EARTHING & MAIN BONDING DETAIL",
        "Γ. ΛΕΠΤΟΜΕΡΕΙΑ ΓΕΙΩΣΗΣ TT ΑΗΚ & ΚΥΡΙΑΣ ΙΣΟΔΥΝΑΜΙΚΗΣ ΓΕΦΥΡΩΣΗΣ",
    ),
    "e301_sec_d": (
        "D. BATHROOM WET ZONES (BS 7671 SECTION 701)",
        "Δ. ΖΩΝΕΣ ΥΓΡΑΣΙΑΣ ΛΟΥΤΡΟΥ (BS 7671 ΤΜΗΜΑ 701)",
    ),
    "e301_sec_e": (
        "E. EAC METER CABINET & SITE BOUNDARY DETAIL",
        "Ε. ΛΕΠΤΟΜΕΡΕΙΑ ΕΡΜΑΡΙΟΥ ΜΕΤΡΗΤΗ ΑΗΚ ΣΤΟ ΟΡΙΟ ΟΙΚΟΠΕΔΟΥ",
    ),
}

_ROOM_TYPE_EL: dict[RoomType, str] = {
    RoomType.LIVING_ROOM: "Σαλόνι",
    RoomType.KITCHEN: "Κουζίνα",
    RoomType.KITCHEN_LIVING: "Σαλονοκουζίνα",
    RoomType.MASTER_BEDROOM: "Κύριο Υπνοδωμάτιο",
    RoomType.BEDROOM: "Υπνοδωμάτιο",
    RoomType.BATHROOM: "Μπάνιο",
    RoomType.ENSUITE: "Ιδιωτικό Μπάνιο",
    RoomType.WC: "WC",
    RoomType.CORRIDOR: "Διάδρομος",
    RoomType.UTILITY: "Πλυσταριό",
    RoomType.VERANDA: "Βεράντα",
    RoomType.STORAGE: "Αποθήκη",
    RoomType.COMMON_LOBBY: "Κοινόχρηστη Είσοδος / Λόμπι",
    RoomType.PARKING_PILOTIS: "Πυλωτή / Καλυμμένος Χώρος Στάθμευσης",
    RoomType.UNDERGROUND_GARAGE: "Υπόγειο Γκαράζ",
    RoomType.METER_ROOM: "Χώρος Μετρητών ΑΗΚ",
    RoomType.OPEN_OFFICE: "Χώρος Γραφείων",
    RoomType.MEETING_ROOM: "Αίθουσα Συσκέψεων",
    RoomType.SERVER_ROOM: "Χώρος Διακομιστών",
    RoomType.RETAIL_FLOOR: "Χώρος Καταστήματος",
    RoomType.WAREHOUSE: "Αποθήκη Εμπορευμάτων",
    RoomType.PLANT_ROOM: "Μηχανοστάσιο",
    RoomType.STAIRWELL: "Κλιμακοστάσιο",
    RoomType.LIFT_SHAFT: "Φρέαρ Ανελκυστήρα",
}


def t(key: str, lang: ReportLanguage) -> str:
    """Resolve a localized heading in EN, EL, or BILINGUAL ('EN / EL') mode."""
    en_txt, el_txt = _STRINGS[key]
    if lang == ReportLanguage.EL:
        return el_txt
    if lang == ReportLanguage.BILINGUAL:
        return f"{en_txt} / {el_txt}"
    return en_txt


def t_pair(en_txt: str, el_txt: str, lang: ReportLanguage) -> str:
    """Select an inline localized EN / EL string without duplicating boilerplate."""
    if lang == ReportLanguage.EL:
        return el_txt
    if lang == ReportLanguage.BILINGUAL:
        return f"{en_txt} / {el_txt}"
    return en_txt


_GREEK_TONOS_MAP = str.maketrans("ΆΈΉΊΌΎΏΪΫ", "ΑΕΗΙΟΥΩΙΥ")


def greek_upper(text: str) -> str:
    """Uppercase text following Modern Greek typography (no tonos accents on ALL-CAPS)."""
    return text.upper().translate(_GREEK_TONOS_MAP)


def localize_room_label(
    raw_label: str,
    room_type: RoomType,
    lang: ReportLanguage,
    *,
    is_custom: bool = False,
) -> str:
    """Return Greek room label when EL mode is active (preserving manual custom labels)."""
    if is_custom or lang != ReportLanguage.EL:
        return raw_label

    def _has_greek(txt: str) -> bool:
        return any("\u0370" <= ch <= "\u03ff" or "\u1f00" <= ch <= "\u1fff" for ch in txt)

    if _has_greek(raw_label):
        if " / " in raw_label:
            greek_parts = [p.strip() for p in raw_label.split(" / ") if _has_greek(p)]
            if greek_parts:
                return " / ".join(greek_parts)
        return raw_label
    base_el = _ROOM_TYPE_EL.get(room_type)
    if not base_el:
        return raw_label
    # Preserve trailing digits such as "Bedroom 2" -> "Υπνοδωμάτιο 2"
    parts = raw_label.strip().split()
    if parts and parts[-1].isdigit():
        return f"{base_el} {parts[-1]}"
    return base_el


_BENCHMARK_NAME_EL: tuple[tuple[str, str], ...] = (
    ("Cyprus 3-Bedroom Apartment", "Διαμέρισμα 3 Υπνοδωματίων Κύπρου (120 m²)"),
    ("Cyprus 4-Bedroom Detached Villa", "Μονοκατοικία 4 Υπνοδωματίων + Φ/Β & EV (216 m²)"),
    ("Cyprus 2-Storey Villa", "Διώροφη Κατοικία Κύπρου (228 m² — MDB → DB-GF & DB-1F)"),
    ("Cyprus Commercial Office", "Εμπορικό Γραφείο Κύπρου (450 m² — Μετρητές CT)"),
    (
        "Cyprus Multi-Unit Apartment Block",
        "Πολυκατοικία Κύπρου 336 m² (Πυλωτή, Κοινόχρηστα & Τυπικό 1ου)",
    ),
    (
        "Cyprus Apartment Block",
        "Πολυκατοικία Κύπρου (Πυλωτή, Ανελκυστήρας, Κοινόχρηστα & Ερμάριο Μετρητών ΑΗΚ)",
    ),
)


_BUILDING_TYPE_EL: dict[str, str] = {
    "studio": "Στούντιο",
    "apartment_1bed": "Διαμέρισμα 1 Υπν.",
    "apartment_2bed": "Διαμέρισμα 2 Υπν.",
    "apartment_3bed_plus": "Διαμέρισμα 3+ Υπν.",
    "apartment": "Διαμέρισμα",
    "independent_house": "Μονοκατοικία",
    "apartment_block": "Πολυκατοικία (Κοινόχρηστα + Μετρητές ΑΗΚ)",
    "common_area_small": "Μικροί Κοινόχρηστοι Χώροι",
    "office": "Γραφειακοί Χώροι",
    "shop": "Εμπορικό Κατάστημα",
    "workshop": "Εργαστήριο / Αποθήκη",
    "industrial": "Βιομηχανικό Κτίριο",
    "commercial": "Εμπορικό Κτίριο",
}

_FLOOR_PREFIX_EL: tuple[tuple[str, str], ...] = (
    ("[GF] ", "[ΙΣ.] "),
    ("[1F] ", "[1ος] "),
    ("[2F] ", "[2ος] "),
    ("[3F] ", "[3ος] "),
    ("[4F] ", "[4ος] "),
    ("[B1] ", "[ΥΠ.] "),
    ("[B2] ", "[ΥΠ.2] "),
    ("[RF] ", "[ΔΩΜΑ] "),
)

_CIRCUIT_DESC_EXACT_EL: tuple[tuple[str, str], ...] = (
    ("Lighting - Day / Living Zone", "Φωτισμός — Ζώνη Ημέρας / Σαλονιού"),
    ("Lighting - Night / Sleeping Zone", "Φωτισμός — Ζώνη Ύπνου"),
    ("Lighting - General / Task Zone", "Φωτισμός — Γενικός / Εργασίας"),
    ("Lighting - Circulation / Perimeter Zone", "Φωτισμός — Κυκλοφορίας / Περιμέτρου"),
    ("Socket Ring Final - Kitchen & Utility", "Δακτύλιος Ρευματοδοτών — Κουζίνα & Πλυσταριό"),
    ("Socket Ring Final - General", "Δακτύλιος Ρευματοδοτών — Γενικός"),
    ("Socket Radial - Kitchen & Utility", "Ακτινικό Ρευματοδοτών — Κουζίνα & Πλυσταριό"),
    ("Socket Radial - General", "Ακτινικό Ρευματοδοτών — Γενικό"),
    ("Outdoor / Veranda IP65 Socket Radial", "Εξωτερικοί Ρευματοδότες Βεράντας IP65"),
    ("Motorized Window Shutters / Blinds", "Ηλεκτρικά Ρολά / Περσίδες"),
    (
        "Space Heating Provision — 20A DP Heater Switches",
        "Πρόνοια Θέρμανσης — Διακόπτες 20A DP",
    ),
    (
        "Bathroom Heated Towel Rails (13A SFCU, Outside Zone 2)",
        "Πετσετοκρεμάστρες Λουτρού (SFCU 13A)",
    ),
    (
        "Interlinked Smoke & Kitchen Heat Detectors (BS 5839-6 Grade D1)",
        "Ανιχνευτές Καπνού & Θερμότητας (BS 5839-6)",
    ),
    (
        "ELV Telecom Rack, PoE Switch, Intercom, Alarm & CCTV Spur",
        "Ερμάριο Τηλεπικοινωνιών, PoE, Θυροτηλεόραση & CCTV",
    ),
    (
        "Water Pressure Booster & Hot-Water Recirculation Pumps",
        "Πιεστικό Νερού & Κυκλοφορητής Ζεστού Νερού",
    ),
    (
        "Sliding Yard Gate / Garage Door Motor & Photocells",
        "Μοτέρ Αυλόπορτας / Γκαραζόπορτας & Φωτοκύτταρα",
    ),
    (
        "External Garden & Perimeter Lighting (Photocell / Astro Timer)",
        "Εξωτερικός Φωτισμός Κήπου & Περιμέτρου",
    ),
    (
        "Swimming Pool Sub-DB Feeder (BS 7671 Sec. 702, Pump + SELV 12V)",
        "Υποπαροχή Πισίνας DB-POOL (Τμ. 702, Αντλία + SELV 12V)",
    ),
    (
        "KNX Bus Power Supply (640mA), Actuators & DALI Gateway",
        "Αυτοματισμός KNX (Τροφοδοτικό 640mA, Ενεργοποιητές & DALI)",
    ),
    (
        "Heat Pump Hydrobox, UFH Manifolds & Room Thermostats",
        "Αντλία Θερμότητας (Hydrobox), Ενδοδαπέδια & Θερμοστάτες",
    ),
    (
        "VRV Concealed Indoor Fan-Coil Units & Controllers",
        "Εσωτερικές Μονάδες VRV Fan-Coil & Χειριστήρια",
    ),
    (
        "Central Heating Boiler, Circulation Pump & Room Thermostats (20A DP)",
        "Λέβητας Κεντρικής Θέρμανσης, Κυκλοφορητής & Θερμοστάτες",
    ),
    (
        "Immersion / Solar Water Heater Booster (Roof Tank, 20A DP)",
        "Αντίσταση Ηλιακού Θερμοσίφωνα (20A DP)",
    ),
    ("Emergency Lighting (BS 5266 / EN 1838)", "Φωτισμός Ασφαλείας (BS 5266 / EN 1838)"),
    (
        "Fire Alarm Panel Dedicated Spur (BS 5839 — Dedicated RCBO)",
        "Ανεξάρτητη Παροχή Πίνακα Πυρανίχνευσης (BS 5839)",
    ),
    # E-204 board door incoming / protective rows
    (
        "Main Incoming Supply Isolator from EAC Meter Cabinet",
        "Γενικός Διακόπτης Παροχής από Ερμάριο Μετρητή ΑΗΚ",
    ),
    (
        "Upstream Time-Delayed Selective RCD (TT Earthing)",
        "Κύριος Επιλεκτικός ΔΔΕ Χρονοκαθυστέρησης (Γείωση TT)",
    ),
    (
        "Transient Overvoltage Surge Protection (Reg 443)",
        "Προστασία Υπερτάσεων SPD (Καν. 443)",
    ),
    ("Phase L1 (Brown) Main Phase Isolator Switch", "Διακόπτης Φάσης L1 (Καφέ)"),
    ("Phase L2 (Black) Main Phase Isolator Switch", "Διακόπτης Φάσης L2 (Μαύρο)"),
    ("Phase L3 (Grey) Main Phase Isolator Switch", "Διακόπτης Φάσης L3 (Γκρι)"),
    ("Phase L1 (Brown) Group 30mA Type-A RCCB", "Ομαδικός ΔΔΕ Φάσης L1 30mA Τύπου A"),
    ("Phase L2 (Black) Group 30mA Type-A RCCB", "Ομαδικός ΔΔΕ Φάσης L2 30mA Τύπου A"),
    ("Phase L3 (Grey) Group 30mA Type-A RCCB", "Ομαδικός ΔΔΕ Φάσης L3 30mA Τύπου A"),
    # Dedicated appliances
    ("Electric Cooker / Induction Hob", "Ηλεκτρική Κουζίνα / Εστίες"),
    ("Built-in Electric Oven", "Εντοιχισμένος Φούρνος"),
    ("Dishwasher", "Πλυντήριο Πιάτων"),
    ("Washing Machine", "Πλυντήριο Ρούχων"),
    ("Immersion / Solar Water Heater Booster", "Αντίσταση Ηλιακού Θερμοσίφωνα"),
    ("Server Rack UPS / Clean Power Feeder", "Παροχή UPS / Καθαρού Ρεύματος Server Rack"),
    ("3-Phase 32A CEE Industrial Socket Radial", "Τριφασικός Βιομηχανικός Ρευματοδότης 32A CEE"),
    (
        "3-Phase Central HVAC / Chiller Plant Feeder",
        "Τριφασική Παροχή Κεντρικού Κλιματισμού / Ψύκτη",
    ),
    (
        "External Garden, Facade & Perimeter Lighting (Photocell / Astro Timer)",
        "Εξωτερικός Φωτισμός Κήπου, Όψης & Περιμέτρου (Φωτοκύτταρο / Αστρον.)",
    ),
    (
        (
            "External Facade, Entrance & Perimeter Lighting "
            "(Photocell / Astro Timer, BS 7671 Sec. 714)"
        ),
        "Εξωτερικός Φωτισμός Όψης, Εισόδου & Περιμέτρου (Τμ. 714)",
    ),
    (
        "External Weatherproof IP65 Power Sockets (Dedicated 30 mA RCBO, BS 7671 Reg. 411.3.3)",
        "Εξωτερικοί Στεγανοί Ρευματοδότες IP65 (Ανεξ. 30 mA RCBO)",
    ),
    (
        "Vehicular Parking Barrier / Garage Roller-Shutter Motor & Beacon (IP65)",
        "Μπάρα / Ρολό Εισόδου Στάθμευσης & Φάρος Ασφαλείας (IP65)",
    ),
    (
        "Underground Garage CO/NO2 Detection & Jet-Fan Smoke Extraction Feeder",
        "Εξαερισμός Υπόγειου Γκαράζ — Ανίχνευση CO/NO2 & Jet-Fan",
    ),
    (
        "Underground Garage Stormwater / Sewage Sump Pump Set (Duty/Standby)",
        "Αντλιοστάσιο Ομβρίων / Αποστράγγισης Υπόγειου Γκαράζ",
    ),
    (
        "Communal Duty/Standby Cold-Water Booster Pump Set",
        "Κοινόχρηστο Πιεστικό Συγκρότημα Νερού (Duty/Standby)",
    ),
    (
        "Domestic Water Booster & Plant Circulation Pump Set",
        "Πιεστικό Νερού & Κυκλοφορητής Μηχανοστασίου",
    ),
    (
        "Fire-Fighting Booster & Jockey Pump Feeder (FP200 Fire-Rated, ",
        "Πυροσβεστικό Συγκρότημα & Jockey (Πυράντοχο FP200, ",
    ),
    (
        "EV-Ready Parking Sub-DB Feeder (DB-EV, ",
        "Υποπαροχή Πίνακα Φόρτισης EV Στάθμευσης (DB-EV, ",
    ),
    (
        "Bays Dynamic Load Managed, BS 7671 Sec. 722)",
        "Θέσεις Δυναμικής Διαχείρισης DLM, Τμ. 722)",
    ),
    (
        "Communal Fire Alarm Panel & Lift Fire Recall Spur (BS 5839-1 — Dedicated RCBO)",
        "Κοινόχρηστος Πίνακας Πυρανίχνευσης & Ανάκληση Ανελκυστήρα (BS 5839-1)",
    ),
    (
        "Communal Stairwell Lighting",
        "Κοινόχρηστος Φωτισμός Κλιμακοστασίου",
    ),
    (
        "Staircase Timer / PIR Push-Buttons",
        "Χρονοδιακόπτης Κλιμακοστασίου / Μπουτόν PIR",
    ),
    (
        "3-Phase Passenger Lift Motor Feeder (EN 81-20, Lockable 3P Isolator, Type D)",
        "Τριφασική Παροχή Κινητήρα Ανελκυστήρα (EN 81-20, Απομονωτής 3Π, Τύπου D)",
    ),
    (
        "Lift Shaft Lighting & Pit / Car-Top 13A Socket (Independent 1P, EN 81-20 Cl. 5.2.1.4)",
        "Φωτισμός Φρεατίου & Ρευματοδότης 13A Πυθμένα Ανελκυστήρα (EN 81-20)",
    ),
    (
        "Lift Car Lighting, Ventilation & Emergency Alarm (Independent 1P, EN 81-20 Cl. 5.4.10)",
        "Φωτισμός, Εξαερισμός & Συναγερμός Θαλάμου Ανελκυστήρα (EN 81-20)",
    ),
    (
        "Automatic Dusk-to-Dawn Exterior Facade & Perimeter Lighting Control (Sec. 714)",
        "Αυτόματος Έλεγχος Εξωτερικού Φωτισμού Όψης & Περιμέτρου (Τμ. 714)",
    ),
    (
        "Communal Stairwell & Landing Timed Push-Button Lighting Controller",
        "Χρονοδιακόπτης Φωτισμού Κοινόχρηστου Κλιμακοστασίου (ΚΤ1)",
    ),
    (
        "EV Parking Sub-DB Main Disconnection (BS 7671 Sec. 722)",
        "Γενικός Απομονωτής Υποπίνακα Φόρτισης EV (Τμ. 722)",
    ),
    (
        "EV Sub-Distribution Transient Overvoltage Protection",
        "Προστασία Υπερτάσεων Υποπίνακα EV (SPD)",
    ),
    (
        "Dynamic Load Balancing across Parking EV Bays (EU EPBD 2024/1275)",
        "Δυναμική Διαχείριση Φορτίου Φορτιστών EV (ΕΕ EPBD 2024/1275)",
    ),
    (
        "Mode 3 EV Charger Point (7.4 kW DLM Controlled)",
        "Σημείο Φόρτισης EV Mode 3 (7.4 kW με Έλεγχο DLM)",
    ),
    ("Parking Bay #", "Θέση Στάθμευσης #"),
    ("3-Phase Passenger Lift Motor Feeder (Type D)", "Τριφασική Παροχή Ανελκυστήρα (Τύπου D)"),
    ("Kitchenette Water Boiler / Coffee Radial", "Παροχή Βραστήρα / Κουζινάκι Γραφείου"),
    ("Split A/C Unit - ", "Κλιματιστικό Split A/C — "),
    ("EV Charger Mode 3", "Φορτιστής EV Mode 3"),
    ("Air-to-Water Heat Pump 3P Outdoor Unit", "Αντλία Θερμότητας 3Φ Εξωτ. Μονάδα"),
    ("VRV / VRF 3P Outdoor Condenser", "Εξωτερική Μονάδα VRV / VRF 3Φ"),
    ("3-Phase Commercial HVAC / VRF Feeder", "Τριφασική Παροχή Εμπορικού HVAC / VRF"),
    ("Stairwell Lighting", "Φωτισμός Κλιμακοστασίου"),
)


def _has_greek(txt: str) -> bool:
    return any("\u0370" <= ch <= "\u03ff" or "\u1f00" <= ch <= "\u1fff" for ch in txt)


def strip_bilingual_english(text: str) -> str:
    """In bilingual labels like 'ΣΑΛΟΝΙ / Living Room', keep only the Greek half."""
    if " / " not in text or not _has_greek(text):
        return text
    # Handle parenthesized room labels: 'Foo (ΣΑΛΟΝΙ / Living Room)'
    if "(" in text and ")" in text:
        head, _, tail = text.partition("(")
        inner, sep, rest = tail.rpartition(")")
        if sep and " / " in inner and _has_greek(inner):
            g_parts = [p.strip() for p in inner.split(" / ") if _has_greek(p)]
            if g_parts:
                return f"{head}({' / '.join(g_parts)}){rest}"
    # Handle dash-suffixed room labels: 'Split A/C — ΣΑΛΟΝΙ / Living Room'
    for dash in (" — ", " - "):
        if dash in text:
            head, _, tail = text.partition(dash)
            if " / " in tail and _has_greek(tail):
                g_parts = [p.strip() for p in tail.split(" / ") if _has_greek(p)]
                if g_parts:
                    return f"{head}{dash}{' / '.join(g_parts)}"
    g_parts = [p.strip() for p in text.split(" / ") if _has_greek(p)]
    return " / ".join(g_parts) if g_parts else text


def localize_building_type(building_type_val: str, lang: ReportLanguage) -> str:
    """Return Greek building type label in EL mode."""
    if lang != ReportLanguage.EL:
        return building_type_val
    return _BUILDING_TYPE_EL.get(building_type_val, building_type_val)


def localize_circuit_description(
    desc: str,
    lang: ReportLanguage,
    *,
    is_custom: bool = False,
) -> str:
    """Translate deterministic solver circuit & board-door descriptions into Cyprus Greek."""
    if is_custom or lang != ReportLanguage.EL or not desc:
        return desc
    out = desc
    for en_pre, el_pre in _FLOOR_PREFIX_EL:
        if out.startswith(en_pre):
            out = el_pre + out[len(en_pre) :]
            break
    for en_pat, el_pat in _CIRCUIT_DESC_EXACT_EL:
        if en_pat in out:
            out = out.replace(en_pat, el_pat)
    out = out.replace("(Split ", "(Τμήμα ")
    out = out.replace("Cross-Floor 2-Way + Intermediate", "Διαώροφος 2-Way + Ενδιάμεσος")
    out = out.replace("Cross-Floor 2-Way", "Διαώροφος 2-Way")
    out = out.replace("Shared from ", "Κοινό από ")
    out = out.replace("Sub-DB Feeder to ", "Υποπαροχή προς ")
    out = out.replace("Sub-Main Feeder to Secondary Board ", "Υποπαροχή Υποπίνακα ")
    out = out.replace("Local Disconnection for Secondary Board ", "Τοπικός Απομονωτής Υποπίνακα ")
    return strip_bilingual_english(out)


def localize_device_spec(spec: str, lang: ReportLanguage) -> str:
    """Translate protective device and cable specs on E-204 door schedules for EL mode."""
    if lang != ReportLanguage.EL or not spec:
        return spec
    out = spec
    replacements = (
        ("Local Main Isolator", "Τοπικός Γεν. Διακόπτης"),
        ("Main Isolator", "Γεν. Διακόπτης"),
        ("Sub-Main from ", "Υποπαροχή από "),
        ("Phase L1 Switch-Disconnector", "Διακόπτης Φάσης L1"),
        ("Phase L2 Switch-Disconnector", "Διακόπτης Φάσης L2"),
        ("Phase L3 Switch-Disconnector", "Διακόπτης Φάσης L3"),
        ("Internal L1 Busbar", "Εσωτ. Ζυγός L1"),
        ("Internal L2 Busbar", "Εσωτ. Ζυγός L2"),
        ("Internal L3 Busbar", "Εσωτ. Ζυγός L3"),
        ("Internal Busbar", "Εσωτ. Ζυγός"),
        ("Cu PVC Meter Tails", "Παροχικά Μετρητή Cu"),
        ("in Conduit", "σε σωλήνα"),
        ("Type-S RCCB", "ΔΔΕ Τύπου S"),
        ("Type-A RCCB", "ΔΔΕ Τύπου A"),
        ("SPD TYPE 1+2", "SPD ΤΥΠΟΥ 1+2"),
        ("SPD TYPE 2", "SPD ΤΥΠΟΥ 2"),
        ("Type B", "Τύπου B"),
        ("Type C", "Τύπου C"),
        ("Type D", "Τύπου D"),
        ("Type A", "Τύπου A"),
        ("Type S", "Τύπου S"),
    )
    for en_s, el_s in replacements:
        out = out.replace(en_s, el_s)
    return out


def localize_project_name(project_name: str, lang: ReportLanguage) -> str:
    """Return natural Greek title for built-in synthetic benchmark names in EL mode."""
    if lang != ReportLanguage.EL:
        return project_name
    for prefix, el_name in _BENCHMARK_NAME_EL:
        if prefix.lower() in project_name.lower():
            return el_name
    return project_name


def board_display_code(design: object, board_id: str) -> str:
    """Return custom short board tag/code override if configured, else canonical board_id."""
    boards = getattr(design, "din_rail_boards", None) or ()
    for brd in boards:
        if getattr(brd, "board_id", None) == board_id:
            short = getattr(brd, "short_label", None)
            if short and str(short).strip():
                return str(short).strip()
            break
    return board_id


def board_display_name(design: object, board_id: str) -> str | None:
    """Return custom full board display title override if configured, else None."""
    boards = getattr(design, "din_rail_boards", None) or ()
    for brd in boards:
        if getattr(brd, "board_id", None) == board_id:
            disp = getattr(brd, "display_name", None)
            if disp and str(disp).strip():
                return str(disp).strip()
            break
    return None


def board_title_text(
    board_code: str,
    display_name: str | None = None,
    floor: str | None = None,
) -> str:
    """Format concise board heading `CODE — Name (Floor)` across E-201/E-202/E-204."""
    base = (
        f"{board_code} — {display_name}"
        if (display_name and display_name != board_code)
        else board_code
    )
    return f"{base} ({floor})" if floor else base


def format_branding_line(branding: TenantBranding | None) -> str:
    """Format a compact single-line firm + ETEK engineer branding string."""
    if branding is None:
        return ""
    parts: list[str] = []
    if branding.firm_name.strip():
        parts.append(branding.firm_name.strip())
    if branding.engineer_name.strip():
        eng = branding.engineer_name.strip()
        if branding.etek_reg_no.strip():
            eng = f"{eng} (ETEK {branding.etek_reg_no.strip()})"
        parts.append(eng)
    elif branding.etek_reg_no.strip():
        parts.append(f"ETEK {branding.etek_reg_no.strip()}")
    if branding.phone.strip():
        parts.append(branding.phone.strip())
    if branding.email.strip():
        parts.append(branding.email.strip())
    return " | ".join(parts)
