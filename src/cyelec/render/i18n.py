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
    "e204_role_floor": ("SECONDARY FLOOR DB", "ΥΠΟΠΙΝΑΚΑΣ ΟΡΟΦΟΥ"),
    "e204_role_pool": ("SECONDARY IP65 POOL DB", "ΥΠΟΠΙΝΑΚΑΣ ΠΙΣΙΝΑΣ IP65"),
    "e204_role_eps": ("SECONDARY EPS BACKUP DB", "ΥΠΟΠΙΝΑΚΑΣ ΕΦΕΔΡΕΙΑΣ EPS"),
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


def localize_room_label(raw_label: str, room_type: RoomType, lang: ReportLanguage) -> str:
    """Return Greek room label when EL mode is active (stripping redundant English half)."""
    if lang != ReportLanguage.EL:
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
)


def localize_project_name(project_name: str, lang: ReportLanguage) -> str:
    """Return natural Greek title for built-in synthetic benchmark names in EL mode."""
    if lang != ReportLanguage.EL:
        return project_name
    for prefix, el_name in _BENCHMARK_NAME_EL:
        if prefix.lower() in project_name.lower():
            return el_name
    return project_name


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
