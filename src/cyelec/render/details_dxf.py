"""Cyprus EAC & BS 7671 Standard Construction Details & General Notes sheet (E-301 DXF & SVG)."""

from __future__ import annotations

from html import escape
from pathlib import Path

from ezdxf.document import Drawing
from ezdxf.filemanagement import new as new_dxf

from cyelec.models.electrical import EacProfile, ElectricalDesignResult, ReportLanguage
from cyelec.models.spatial import Phase2DesignResult
from cyelec.render.i18n import localize_project_name, t, t_pair
from cyelec.render.text_fit import (
    dxf_char_budget,
    text_width_px,
    wrap_text_chars,
    wrap_text_to_width,
)
from cyelec.solver.eac_compliance import eac_main_feeder_spec

GENERAL_NOTES_CYPRUS: list[str] = [
    (
        "1. ALL WORKS SHALL STRICTLY COMPLY WITH BS 7671:2008+A3:2015 "
        "(17TH ED. · Κ.Δ.Π. 168/2017) & EAC (ΑΗΚ) RULES."
    ),
    (
        "2. FINAL CIRCUITS: H07V-U COPPER IN RECESSED HEAVY-DUTY PVC CONDUIT "
        "(MIN 20MM / 25MM FOR >=4MM2)."
    ),
    (
        "3. CONDUCTOR COLORS: L1=BROWN, L2=BLACK, L3=GREY, N=BLUE, "
        "PE/CPC=GREEN-YELLOW (BS 7671 TABLE 51)."
    ),
    (
        "4. PROTECTION: INDIVIDUAL 30MA TYPE A RCBO PER FINAL CIRCUIT; "
        "TYPE 2 SPD (40KA) AT ORIGIN (REG 443.4)."
    ),
    (
        "5. TT EARTHING: COPPER-BONDED ROD 16X1200MM IN EARTH PIT (EP) "
        "(RA <= 80 OHM); 16MM2 MEC TO MET."
    ),
    (
        "6. EQUIPOTENTIAL BONDING: 10MM2 CU MAIN BONDING TO INCOMING WATER, "
        "GAS & EXTRANEOUS METALWORK."
    ),
    ("7. WET ROOMS (SEC. 701): NO 13A SOCKETS WITHIN EAC 3.0M EXCLUSION; MIN IP44 LIGHTS & FAN."),
    "8. DISTRIBUTION BOARD: NON-COMBUSTIBLE ENCLOSURE (REG 421.1.201) WITH MIN 20% SPARE WAYS.",
    (
        "9. VERIFY EXACT EAC METER CABINET (EAC-MC) & EARTH PIT (EP) LOCATION "
        "AGAINST LAND REGISTRY SITE PLAN."
    ),
    (
        "10. LICENSED HMY INSTALLER (FORM Ε-ΔΔ-514) SHALL PERFORM BS 7671 INITIAL VERIFICATION "
        "& COMPLETE FORM HMY 58.18-1."
    ),
]

GENERAL_NOTES_CYPRUS_EL: list[str] = [
    (
        "1. ΟΛΕΣ ΟΙ ΕΡΓΑΣΙΕΣ ΝΑ ΣΥΜΜΟΡΦΩΝΟΝΤΑΙ ΜΕ BS 7671:2008+A3:2015 "
        "(17η ΕΚΔ. · Κ.Δ.Π. 168/2017) & ΚΑΝΟΝΙΣΜΟΥΣ ΑΗΚ."
    ),
    (
        "2. ΤΕΛΙΚΑ ΚΥΚΛΩΜΑΤΑ: ΑΓΩΓΟΙ ΧΑΛΚΟΥ H07V-U ΣΕ ΕΝΤΟΙΧΙΣΜΕΝΗ ΣΩΛΗΝΑ PVC ΒΑΡΕΩΣ ΤΥΠΟΥ "
        "(ΕΛΑΧ. Φ20 / Φ25 ΓΙΑ >=4mm²)."
    ),
    (
        "3. ΧΡΩΜΑΤΙΣΜΟΣ ΑΓΩΓΩΝ: L1=ΚΑΦΕ, L2=ΜΑΥΡΟ, L3=ΓΚΡΙ, N=ΜΠΛΕ, "
        "PE/CPC=ΠΡΑΣΙΝΟ-ΚΙΤΡΙΝΟ (BS 7671 ΠΙΝ. 51)."
    ),
    (
        "4. ΠΡΟΣΤΑΣΙΑ: ΑΤΟΜΙΚΟΣ RCBO 30mA ΤΥΠΟΥ A ΑΝΑ ΚΥΚΛΩΜΑ· ΣΥΣΚΕΥΗ ΠΡΟΣΤΑΣΙΑΣ ΑΠΟ ΥΠΕΡΤΑΣΗ "
        "SPD ΤΥΠΟΥ 2 (40kA) ΣΤΗΝ ΑΦΕΤΗΡΙΑ."
    ),
    (
        "5. ΓΕΙΩΣΗ TT: ΧΑΛΚΙΝΗ ΡΑΒΔΟΣ 16x1200mm ΣΕ ΦΡΕΑΤΙΟ ΓΕΙΩΣΗΣ (EP) "
        "(Ra <= 80 Ω)· 16mm² MEC ΠΡΟΣ MET."
    ),
    (
        "6. ΙΣΟΔΥΝΑΜΙΚΗ ΓΕΦΥΡΩΣΗ: 10mm² Cu ΚΥΡΙΑ ΙΣΟΔΥΝΑΜΙΚΗ ΓΕΦΥΡΩΣΗ ΣΕ ΥΔΡΕΥΣΗ, "
        "ΑΕΡΙΟ & ΜΕΤΑΛΛΙΚΕΣ ΚΑΤΑΣΚΕΥΕΣ (<= 0.5 Ω)."
    ),
    (
        "7. ΥΓΡΟΙ ΧΩΡΟΙ (ΤΜΗΜΑ 701): ΚΑΝΕΝΑΣ ΡΕΥΜΑΤΟΔΟΤΗΣ 13A ΕΝΤΟΣ ΖΩΝΗΣ ΑΠΟΚΛΕΙΣΜΟΥ 3.0m ΑΗΚ· "
        "ΦΩΤΙΣΤΙΚΑ & ΑΝΕΜΙΣΤΗΡΑΣ >= IP44."
    ),
    (
        "8. ΠΙΝΑΚΑΣ ΔΙΑΝΟΜΗΣ: ΜΗ ΕΥΦΛΕΚΤΟ ΜΕΤΑΛΛΙΚΟ ΠΕΡΙΒΛΗΜΑ (ΚΑΝ. 421.1.201) "
        "ΜΕ >=20% ΕΦΕΔΡΙΚΕΣ ΘΕΣΕΙΣ."
    ),
    (
        "9. ΕΠΑΛΗΘΕΥΣΗ ΑΚΡΙΒΟΥΣ ΘΕΣΗΣ ΕΡΜΑΡΙΟΥ ΜΕΤΡΗΤΗ ΑΗΚ (EAC-MC) & ΦΡΕΑΤΙΟΥ ΓΕΙΩΣΗΣ (EP) "
        "ΣΤΟ ΚΤΗΜΑΤΟΛΟΓΙΚΟ ΣΧΕΔΙΟ."
    ),
    (
        "10. ΑΔΕΙΟΥΧΟΣ ΕΓΚΑΤΑΣΤΑΤΗΣ Η.Μ.Υ. (Ε-ΔΔ-514) ΝΑ ΔΙΕΝΕΡΓΗΣΕΙ ΠΛΗΡΗ ΑΡΧΙΚΟ ΕΛΕΓΧΟ BS 7671 "
        "& ΝΑ ΥΠΟΒΑΛΕΙ ΕΝΤΥΠΟ Η.Μ.Υ. 58.18-1."
    ),
]

MOUNTING_HEIGHTS_CYPRUS: list[tuple[str, str, str]] = [
    ("Twin 13A Socket-Outlets (General)", "+450 mm FFL", "IP20 (IP65 Outdoor)"),
    ("Kitchen / Utility Worktop Sockets & SFCU", "+1,150 mm FFL", "Min 300 mm from Sink/Hob"),
    ("Light Switches (1G1W / 2G1W / 1G2W)", "+1,200 mm FFL", "Outside Wet Rooms"),
    ("Master Bedroom Bedside 2-Way Switch", "+750 mm FFL", "1G2W Strapped to Entry"),
    ("Distribution Board (DB / MDB Top)", "+1,600 mm FFL", "Clear Access 1,000 mm"),
    ("45A DP Cooker Control Unit (Neon)", "+1,150 mm FFL", "Low-Level Outlet +450 mm"),
    ("20A DP Water Heater Switch (Neon)", "+1,200 mm FFL", "Flex Outlet +1,600 mm"),
    ("20A DP Split A/C & 3P Fan Isolators", "+2,200 mm FFL", "3P Fan Isolator Outside Bath"),
    ("IP44 Bathroom Vanity Mirror Light", "+2,000 mm FFL", "Zone 2 / Outside Zone 1"),
    (
        "Bathroom Exhaust Fan / EAC Meter Cabinet",
        "+2,400 / +1,500 mm",
        "Verify EAC-MC on Site Plan",
    ),
]

MOUNTING_HEIGHTS_CYPRUS_EL: list[tuple[str, str, str]] = [
    ("Διπλοί Ρευματοδότες 13A (Γενικοί)", "+450 mm ΔΑΠ.", "IP20 (IP65 Εξωτερικοί)"),
    ("Ρευματοδότες Πάγκου Κουζίνας & SFCU 13A", "+1,150 mm ΔΑΠ.", "Ελάχ. 300 mm από Νεροχύτη"),
    ("Διακόπτες Φωτισμού (1G1W / 2G1W / 2-Way)", "+1,200 mm ΔΑΠ.", "Εκτός Υγρών Χώρων"),
    ("Διακόπτης 2-Way Κομοδίνου Υπνοδωματίου", "+750 mm ΔΑΠ.", "Δύο Κατευθύνσεων με Είσοδο"),
    ("Πίνακας Διανομής (Άνω Άκρο DB / MDB)", "+1,600 mm ΔΑΠ.", "Ελεύθερη Πρόσβαση 1,000 mm"),
    ("Διπολικός Διακόπτης Κουζίνας 45A (Ενδ.)", "+1,150 mm ΔΑΠ.", "Έξοδος Σύνδεσης +450 mm"),
    ("Διπολικός Διακόπτης Θερμοσίφωνα 20A", "+1,200 mm ΔΑΠ.", "Έξοδος Καλωδίου +1,600 mm"),
    ("Απομονωτής Κλιματιστικού 20A & 3P Ανεμ.", "+2,200 mm ΔΑΠ.", "3P Απομονωτής Εκτός Λουτρού"),
    ("Φωτιστικό Καθρέφτη Λουτρού IP44", "+2,000 mm ΔΑΠ.", "Ζώνη 2 / Εκτός Ζώνης 1"),
    (
        "Ανεμιστήρας Λουτρού / Ερμάριο Μετρητή ΑΗΚ",
        "+2,400 / +1,500 mm",
        "Επαλήθευση EAC-MC σε Σχέδιο",
    ),
]


def _build_general_notes(design: ElectricalDesignResult, *, greek: bool) -> list[str]:
    """Return active BS 7671 / EAC profile-aware general notes in EN or EL."""
    from cyelec.solver.residential_engineering import is_spd_type12_required

    eac = design.eac_compliance
    is_18th = eac.eac_profile == EacProfile.EAC_18TH_A2
    excl_m = eac.bathroom_socket_exclusion_m
    notes = list(GENERAL_NOTES_CYPRUS_EL if greek else GENERAL_NOTES_CYPRUS)
    if is_18th:
        notes[0] = (
            "1. ΟΛΕΣ ΟΙ ΕΡΓΑΣΙΕΣ ΝΑ ΣΥΜΜΟΡΦΩΝΟΝΤΑΙ ΜΕ BS 7671:2018+A2:2022 (18η ΕΚΔ. ΠΡΟΑΙΡ.) & "
            "ΚΑΝΟΝΙΣΜΟΥΣ ΑΗΚ (ΕΠΑΛΗΘΕΥΣΗ Κ.Δ.Π. 168/2017 ΖΩΝΗΣ 3.0m)."
            if greek
            else "1. ALL WORKS SHALL COMPLY WITH BS 7671:2018+A2:2022 (18TH ED. OPT-IN) & "
            "EAC (ΑΗΚ) RULES (VERIFY Κ.Δ.Π. 168/2017 3.0M BATHROOM RULE)."
        )
    if is_spd_type12_required(design):
        notes[3] = (
            "4. ΠΡΟΣΤΑΣΙΑ: ΑΤΟΜΙΚΟΣ RCBO 30mA ΤΥΠΟΥ A ΑΝΑ ΚΥΚΛΩΜΑ· ΣΥΣΚΕΥΗ ΠΡΟΣΤΑΣΙΑΣ ΑΠΟ ΥΠΕΡΤΑΣΗ "
            "SPD ΤΥΠΟΥ 1+2 (12.5kA 10/350µs) ΣΤΗΝ ΑΦΕΤΗΡΙΑ (IEC 62305-2)."
            if greek
            else "4. PROTECTION: INDIVIDUAL 30MA TYPE A RCBO PER FINAL CIRCUIT; "
            "TYPE 1+2 SPD (12.5KA 10/350US) AT ORIGIN (IEC 62305-2 / REG 443.4)."
        )
    notes[6] = (
        f"7. ΥΓΡΟΙ ΧΩΡΟΙ (ΤΜΗΜΑ 701): ΚΑΝΕΝΑΣ ΡΕΥΜΑΤΟΔΟΤΗΣ 13A ΕΝΤΟΣ ΖΩΝΗΣ ΑΠΟΚΛΕΙΣΜΟΥ "
        f"{excl_m:.1f}m ΑΗΚ· ΦΩΤΙΣΤΙΚΑ & ΑΝΕΜΙΣΤΗΡΑΣ >= IP44."
        if greek
        else f"7. WET ROOMS (SEC. 701): NO 13A SOCKETS WITHIN EAC {excl_m:.1f}M EXCLUSION; "
        "MIN IP44 LIGHTS & FAN."
    )
    return notes


def _unwrap_design(result: Phase2DesignResult | ElectricalDesignResult) -> ElectricalDesignResult:
    return result.design if isinstance(result, Phase2DesignResult) else result


def render_details_notes_dxf(result: Phase2DesignResult | ElectricalDesignResult) -> Drawing:
    """Build R2018 DXF E-301 Construction Details & General Notes sheet (ISO A3 Paper Space)."""
    design = _unwrap_design(result)
    doc = new_dxf("R2018", setup=True)
    doc.header["$INSUNITS"] = 4
    doc.header["$MEASUREMENT"] = 1

    for lname, color in (
        ("E-TITLE", 7),
        ("E-DETAIL", 4),
        ("E-EARTHING", 92),
        ("E-WETZONE-Z0", 1),
        ("E-WETZONE-Z2", 30),
        ("E-WETZONE-EXCL", 6),
        ("E-NOTES", 2),
    ):
        if lname not in doc.layers:
            doc.layers.add(lname, color=color)

    msp = doc.modelspace()

    # Canvas in model-space mm (400 x 275 mm 1:1 schematic layout for clean A3 Paper Space)
    w_tot, h_tot = 400.0, 275.0
    msp.add_lwpolyline(
        [(0.0, 0.0), (w_tot, 0.0), (w_tot, h_tot), (0.0, h_tot)],
        close=True,
        dxfattribs={"layer": "E-TITLE"},
    )
    msp.add_text(
        "E-301: CYPRUS EAC (ΑΗΚ) & BS 7671 CONSTRUCTION DETAILS, EARTHING & GENERAL NOTES",
        dxfattribs={"layer": "E-TITLE", "height": 4.2},
    ).set_placement((8.0, h_tot - 10.0))
    msp.add_line((0.0, h_tot - 14.0), (w_tot, h_tot - 14.0), dxfattribs={"layer": "E-TITLE"})

    # Left Column (x=6..196): General Notes (top) + Mounting Heights Table (bottom)
    is_18th = design.eac_compliance.eac_profile == EacProfile.EAC_18TH_A2
    sec_a_dxf = (
        "A. GENERAL ELECTRICAL NOTES (BS 7671 18TH ED. A2 OPT-IN / EAC ΑΗΚ)"
        if is_18th
        else "A. GENERAL ELECTRICAL NOTES (BS 7671:2008+A3 / Κ.Δ.Π. 168/2017 / EAC ΑΗΚ)"
    )
    msp.add_text(
        sec_a_dxf,
        dxfattribs={"layer": "E-NOTES", "height": 3.0},
    ).set_placement((8.0, h_tot - 22.0))
    notes_dxf = _build_general_notes(design, greek=False)
    # Every note is printed in full: wrapped to the 188 mm column, the font stepped down
    # (2.1 -> 1.6 mm) only as far as needed for all notes to fit above the heights table.
    note_h = 2.1
    while True:
        budget = dxf_char_budget(188.0, note_h)
        wrapped_notes = [wrap_text_chars(n, budget) for n in notes_dxf]
        n_lines = sum(len(w) for w in wrapped_notes)
        pitch = note_h * 1.45
        need = n_lines * pitch + len(wrapped_notes) * (7.2 - 2.1 * 1.45)
        if need <= (h_tot - 29.0) - (166.0 + 12.0) or note_h <= 1.6:
            break
        note_h = round(note_h - 0.1, 2)
    y_cursor = h_tot - 29.0
    for wn in wrapped_notes:
        for k, seg in enumerate(wn):
            msp.add_text(
                seg if k == 0 else f"   {seg}", dxfattribs={"layer": "E-TITLE", "height": note_h}
            ).set_placement((8.0, y_cursor))
            y_cursor -= pitch
        y_cursor -= 7.2 - 2.1 * 1.45

    # Mounting Heights Table (y=12..166)
    mh_top = 166.0
    msp.add_line((6.0, mh_top + 6.0), (196.0, mh_top + 6.0), dxfattribs={"layer": "E-TITLE"})
    msp.add_text(
        "B. STANDARD CYPRUS MOUNTING HEIGHTS SCHEDULE (ABOVE FFL)",
        dxfattribs={"layer": "E-NOTES", "height": 3.0},
    ).set_placement((8.0, mh_top))
    y_row = mh_top - 9.0
    msp.add_text(
        "ACCESSORY / EQUIPMENT", dxfattribs={"layer": "E-DETAIL", "height": 2.3}
    ).set_placement((8.0, y_row))
    msp.add_text("HEIGHT", dxfattribs={"layer": "E-DETAIL", "height": 2.3}).set_placement(
        (104.0, y_row)
    )
    msp.add_text("REQUIREMENT", dxfattribs={"layer": "E-DETAIL", "height": 2.3}).set_placement(
        (144.0, y_row)
    )
    msp.add_line((8.0, y_row - 2.0), (194.0, y_row - 2.0), dxfattribs={"layer": "E-TITLE"})
    y_row -= 7.0
    for item, height_s, req_s in MOUNTING_HEIGHTS_CYPRUS:
        item_l = wrap_text_chars(item, dxf_char_budget(92.0, 2.0))
        req_l = wrap_text_chars(req_s, dxf_char_budget(50.0, 1.9))
        for k, seg in enumerate(item_l):
            msp.add_text(seg, dxfattribs={"layer": "E-TITLE", "height": 2.0}).set_placement(
                (8.0, y_row - k * 2.8)
            )
        msp.add_text(height_s, dxfattribs={"layer": "E-NOTES", "height": 2.0}).set_placement(
            (104.0, y_row)
        )
        for k, seg in enumerate(req_l):
            msp.add_text(seg, dxfattribs={"layer": "E-TITLE", "height": 1.9}).set_placement(
                (144.0, y_row - k * 2.7)
            )
        y_row -= 7.6 + (max(len(item_l), len(req_l)) - 1) * 2.8

    # Vertical divider between Notes/Table and 3 Vector Details
    msp.add_line((200.0, 0.0), (200.0, h_tot - 14.0), dxfattribs={"layer": "E-TITLE"})

    # DETAIL 1 (top right, x=204..394, y=178..258): TT Earth Pit & Equipotential Bonding
    msp.add_lwpolyline(
        [(204.0, 178.0), (394.0, 178.0), (394.0, 258.0), (204.0, 258.0)],
        close=True,
        dxfattribs={"layer": "E-TITLE"},
    )
    msp.add_text(
        "DETAIL 1: TT EARTH INSPECTION PIT & EQUIPOTENTIAL BONDING (NTS)",
        dxfattribs={"layer": "E-EARTHING", "height": 2.8},
    ).set_placement((208.0, 252.0))
    # Ground line, concrete inspection pit, copper rod
    msp.add_line((212.0, 224.0), (315.0, 224.0), dxfattribs={"layer": "E-DETAIL"})
    msp.add_text("GROUND LEVEL", dxfattribs={"layer": "E-DETAIL", "height": 2.0}).set_placement(
        (214.0, 226.0)
    )
    msp.add_lwpolyline(
        [(246.0, 210.0), (266.0, 210.0), (266.0, 224.0), (246.0, 224.0)],
        close=True,
        dxfattribs={"layer": "E-TITLE"},
    )
    msp.add_line((256.0, 218.0), (256.0, 184.0), dxfattribs={"layer": "E-EARTHING"})
    msp.add_circle((256.0, 217.0), radius=2.2, dxfattribs={"layer": "E-EARTHING"})
    msp.add_text(
        "CU ROD 16x1200mm", dxfattribs={"layer": "E-EARTHING", "height": 2.1}
    ).set_placement((262.0, 194.0))
    msp.add_text(
        f"RA <= {design.ze_or_ra_ohm:.0f} OHM (TT)",
        dxfattribs={"layer": "E-EARTHING", "height": 2.1},
    ).set_placement((262.0, 187.0))
    # 16mm2 MEC up to MET bar -> 10mm2 Bonding to Water & Gas
    msp.add_lwpolyline(
        [(256.0, 218.0), (256.0, 238.0), (318.0, 238.0)],
        dxfattribs={"layer": "E-EARTHING"},
    )
    msp.add_text("16mm2 CU MEC", dxfattribs={"layer": "E-EARTHING", "height": 2.0}).set_placement(
        (264.0, 240.0)
    )
    msp.add_lwpolyline(
        [(318.0, 232.0), (344.0, 232.0), (344.0, 244.0), (318.0, 244.0)],
        close=True,
        dxfattribs={"layer": "E-EARTHING"},
    )
    msp.add_text("MET", dxfattribs={"layer": "E-EARTHING", "height": 2.6}).set_placement(
        (325.0, 236.5)
    )
    for by, blbl in (
        (238.0, "10mm2 WATER PIPE"),
        (224.0, "10mm2 GAS / STEEL"),
        (210.0, "16mm2 TO MDB/DB1"),
    ):
        msp.add_line((344.0, 238.0), (354.0, by), dxfattribs={"layer": "E-EARTHING"})
        msp.add_text(blbl, dxfattribs={"layer": "E-TITLE", "height": 1.9}).set_placement(
            (356.0, by - 1.0)
        )

    # DETAIL 2 (mid right, x=204..394, y=92..174): EAC Meter Cabinet & Underground Duct
    msp.add_lwpolyline(
        [(204.0, 92.0), (394.0, 92.0), (394.0, 174.0), (204.0, 174.0)],
        close=True,
        dxfattribs={"layer": "E-TITLE"},
    )
    msp.add_text(
        "DETAIL 2: CYPRUS EAC METER CABINET & INCOMING DUCT (NTS)",
        dxfattribs={"layer": "E-DETAIL", "height": 2.8},
    ).set_placement((208.0, 168.0))
    # Boundary pillar + Cabinet + Underground 100mm PVC duct
    msp.add_lwpolyline(
        [(220.0, 124.0), (274.0, 124.0), (274.0, 160.0), (220.0, 160.0)],
        close=True,
        dxfattribs={"layer": "E-DETAIL"},
    )
    msp.add_text("EAC METER BOX", dxfattribs={"layer": "E-TITLE", "height": 2.4}).set_placement(
        (226.0, 148.0)
    )
    msp.add_text("H=+1.5m FGL", dxfattribs={"layer": "E-NOTES", "height": 2.1}).set_placement(
        (228.0, 139.0)
    )
    msp.add_text("CUT-OUT & METER", dxfattribs={"layer": "E-TITLE", "height": 2.0}).set_placement(
        (225.0, 131.0)
    )
    msp.add_line((210.0, 114.0), (388.0, 114.0), dxfattribs={"layer": "E-DETAIL"})
    # Incoming duct from EAC street pillar + outgoing tails to MDB
    msp.add_lwpolyline(
        [(238.0, 124.0), (238.0, 100.0), (318.0, 100.0)],
        dxfattribs={"layer": "E-NOTES"},
    )
    msp.add_text(
        "100mm HEAVY PVC DUCT (MIN 600mm COVER) TO EAC PILLAR",
        dxfattribs={"layer": "E-NOTES", "height": 2.0},
    ).set_placement((242.0, 102.5))
    msp.add_lwpolyline(
        [(274.0, 144.0), (336.0, 144.0)],
        dxfattribs={"layer": "E-EARTHING"},
    )
    main_a = design.eac_compliance.recommended_main_breaker_a
    tail_mm2 = 16 if main_a <= 63 else 25
    msp.add_text(
        f"METER TAILS: 4x{tail_mm2}mm2 XLPE + 16mm2 E",
        dxfattribs={"layer": "E-TITLE", "height": 2.0},
    ).set_placement((280.0, 147.0))
    msp.add_lwpolyline(
        [(336.0, 134.0), (384.0, 134.0), (384.0, 154.0), (336.0, 154.0)],
        close=True,
        dxfattribs={"layer": "E-TITLE"},
    )
    msp.add_text("MDB / DB1", dxfattribs={"layer": "E-TITLE", "height": 2.5}).set_placement(
        (344.0, 143.0)
    )

    # DETAIL 3 (bottom right, x=204..394, y=6..88): BS 7671 Section 701 Bathroom Wet Zones
    msp.add_lwpolyline(
        [(204.0, 6.0), (394.0, 6.0), (394.0, 88.0), (204.0, 88.0)],
        close=True,
        dxfattribs={"layer": "E-TITLE"},
    )
    excl_m = design.eac_compliance.bathroom_socket_exclusion_m
    msp.add_text(
        f"DETAIL 3: BS 7671 SEC. 701 WET ZONES & EAC {excl_m:.1f}M SOCKET EXCLUSION",
        dxfattribs={"layer": "E-WETZONE-Z0", "height": 2.6},
    ).set_placement((208.0, 82.0))
    # Floor line & bathtub cross-section
    msp.add_line((212.0, 18.0), (388.0, 18.0), dxfattribs={"layer": "E-TITLE"})
    # Zone 0 (inside tub)
    msp.add_lwpolyline(
        [(216.0, 18.0), (258.0, 18.0), (258.0, 32.0), (216.0, 32.0)],
        close=True,
        dxfattribs={"layer": "E-WETZONE-Z0"},
    )
    msp.add_text("Z0 IPX7", dxfattribs={"layer": "E-WETZONE-Z0", "height": 2.2}).set_placement(
        (225.0, 23.0)
    )
    # Zone 1 (above tub to 2.25m)
    msp.add_lwpolyline(
        [(216.0, 32.0), (258.0, 32.0), (258.0, 66.0), (216.0, 66.0)],
        close=True,
        dxfattribs={"layer": "E-WETZONE-Z0"},
    )
    msp.add_text(
        "ZONE 1 (2.25m)", dxfattribs={"layer": "E-WETZONE-Z0", "height": 2.1}
    ).set_placement((219.0, 50.0))
    msp.add_text("IPX4 MIN", dxfattribs={"layer": "E-WETZONE-Z0", "height": 2.0}).set_placement(
        (224.0, 42.0)
    )
    # Zone 2 (0.60m outside tub)
    msp.add_lwpolyline(
        [(258.0, 18.0), (288.0, 18.0), (288.0, 66.0), (258.0, 66.0)],
        close=True,
        dxfattribs={"layer": "E-WETZONE-Z2"},
    )
    msp.add_text("ZONE 2", dxfattribs={"layer": "E-WETZONE-Z2", "height": 2.1}).set_placement(
        (262.0, 50.0)
    )
    msp.add_text("0.60m IPX4", dxfattribs={"layer": "E-WETZONE-Z2", "height": 1.9}).set_placement(
        (260.0, 42.0)
    )
    # EAC 2.5m/3.0m Socket Exclusion Boundary
    msp.add_lwpolyline(
        [(288.0, 18.0), (358.0, 18.0), (358.0, 66.0), (288.0, 66.0)],
        close=True,
        dxfattribs={"layer": "E-WETZONE-EXCL"},
    )
    msp.add_text(
        f"EAC NO 13A SOCKETS ({excl_m:.1f}m)",
        dxfattribs={"layer": "E-WETZONE-EXCL", "height": 2.1},
    ).set_placement((292.0, 46.0))
    msp.add_text(
        "SWITCHES OUTSIDE WET ROOM",
        dxfattribs={"layer": "E-WETZONE-EXCL", "height": 2.0},
    ).set_placement((292.0, 36.0))
    msp.add_text("OK", dxfattribs={"layer": "E-EARTHING", "height": 2.4}).set_placement(
        (366.0, 44.0)
    )

    from cyelec.render.paper import (
        ISO_MARGIN_BOTTOM_MM,
        ISO_MARGIN_LEFT_MM,
        ISO_MARGIN_RIGHT_MM,
        ISO_MARGIN_TOP_MM,
        select_schematic_paper,
    )

    paper = select_schematic_paper(preferred_paper=design.paper_size, sheet_kind="details")
    pw_dxf, ph_dxf = paper.width_mm, paper.height_mm
    uw_dxf = pw_dxf - ISO_MARGIN_LEFT_MM - ISO_MARGIN_RIGHT_MM
    uh_dxf = ph_dxf - ISO_MARGIN_TOP_MM - ISO_MARGIN_BOTTOM_MM
    tab_name = f"EAC-DETAILS-{paper.code}"
    if tab_name in doc.layouts:
        doc.layouts.delete(tab_name)
    psp = doc.layouts.new(tab_name)
    psp.page_setup(
        size=(pw_dxf, ph_dxf),
        margins=(ISO_MARGIN_TOP_MM, ISO_MARGIN_RIGHT_MM, ISO_MARGIN_BOTTOM_MM, ISO_MARGIN_LEFT_MM),
        units="mm",
    )
    psp.add_lwpolyline(
        [
            (ISO_MARGIN_LEFT_MM, ISO_MARGIN_BOTTOM_MM),
            (pw_dxf - ISO_MARGIN_RIGHT_MM, ISO_MARGIN_BOTTOM_MM),
            (pw_dxf - ISO_MARGIN_RIGHT_MM, ph_dxf - ISO_MARGIN_TOP_MM),
            (ISO_MARGIN_LEFT_MM, ph_dxf - ISO_MARGIN_TOP_MM),
        ],
        close=True,
        dxfattribs={"layer": "E-TITLE"},
    )
    psp.add_viewport(
        center=(ISO_MARGIN_LEFT_MM + uw_dxf * 0.5, ISO_MARGIN_BOTTOM_MM + uh_dxf * 0.5),
        size=(uw_dxf - 4.0, uh_dxf - 4.0),
        view_center_point=(200.0, 137.5),
        view_height=282.0,
        dxfattribs={"layer": "E-TITLE"},
    )
    return doc


def _wrap_note_lines(text: str, max_w: float, font_px: float) -> list[str]:
    """Word-wrap a note to `max_w` px (real glyph metrics); continuation lines indented."""
    first = wrap_text_to_width(text, max_w, font_px)
    if len(first) == 1:
        return first
    rest = wrap_text_to_width(text[len(first[0]) :].strip(), max_w - 18.0, font_px)
    return [first[0], *(f"   {ln}" for ln in rest)]


def render_details_notes_svg(result: Phase2DesignResult | ElectricalDesignResult) -> str:
    """Render print-ready A3 landscape SVG of E-301 Construction Details & General Notes."""
    design = _unwrap_design(result)
    eac = design.eac_compliance
    lang = design.report_language
    is_el = lang == ReportLanguage.EL
    br = design.branding
    meta = design.eac_metadata
    firm = (
        br.firm_name
        if br and br.firm_name
        else t_pair("ETEK Licensed Electrical Practice", "Αδειούχο Μελετητικό Γραφείο ΕΤΕΚ", lang)
    )
    eng = (
        br.engineer_name
        if br and br.engineer_name
        else t_pair("ETEK Review Pending", "Αναμονή Ελέγχου ΕΤΕΚ", lang)
    )
    reg = br.etek_reg_no if br and br.etek_reg_no else "ETEK-E"
    excl_m = eac.bathroom_socket_exclusion_m
    _, feeder_spec = eac_main_feeder_spec(
        eac.recommended_main_breaker_a,
        eac.supply_phases,
        ct_metering=eac.ct_metering_required,
    )
    short_feeder = feeder_spec.split("(")[0].strip()
    plot_str = (
        f"{meta.district} | Sheet/Plan: {meta.sheet_plan} | Plot: {meta.plot_no}"
        if meta and (meta.district or meta.plot_no)
        else t_pair(
            "Verify Cadastral Plot & Site Boundary",
            "Επαλήθευση Κτηματολογικού Σχεδίου",
            lang,
        )
    )
    sha_short = design.provenance.input_sha256[:16]
    ra_ohm = f"{design.ze_or_ra_ohm:.0f}"

    notes_list = _build_general_notes(design, greek=is_el)

    note_els: list[str] = []
    ny = 109
    for note in notes_list:
        for line in _wrap_note_lines(note, 598.0, 9.8):
            note_els.append(f'  <text x="34" y="{ny}" class="note">{escape(line)}</text>')
            ny += 14
        ny += 4
    notes_svg = "\n".join(note_els)

    tbl_title_y = max(ny + 18, 434)
    tbl_hdr_y = tbl_title_y + 8
    mh_rows: list[str] = []
    ry_top = tbl_hdr_y + 23
    mh_src = MOUNTING_HEIGHTS_CYPRUS_EL if is_el else MOUNTING_HEIGHTS_CYPRUS
    for i, (item, h_s, req_s) in enumerate(mh_src):
        item_l = wrap_text_to_width(item, 268.0, 10.0)
        h_l = wrap_text_to_width(h_s, 122.0, 10.0, bold=True)
        req_l = wrap_text_to_width(req_s, 186.0, 9.5)
        n_l = max(len(item_l), len(h_l), len(req_l))
        row_h = 26 + (n_l - 1) * 12
        ry = ry_top + 17
        bg = "#f8fafc" if i % 2 == 0 else "#ffffff"
        cells = "".join(
            f'  <text x="{x}" y="{ry + k * 12}" class="{cls}">{escape(ln)}</text>'
            for x, cls, lines in ((38, "td", item_l), (314, "td-h", h_l), (444, "td-m", req_l))
            for k, ln in enumerate(lines)
        )
        mh_rows.append(
            f'  <rect x="30" y="{ry_top}" width="606" height="{row_h}" fill="{bg}" '
            f'stroke="#e2e8f0"/>{cells}'
        )
        ry_top += row_h
    mh_svg = "\n".join(mh_rows)

    title_txt = t("sheet_e301", lang)
    sub_txt = (
        f"{localize_project_name(design.building.project_name, lang)} · "
        f"{eac.recommended_supply_tier} · {design.earthing_system.value}"
    )
    side_w = 1286.0 - 34.0 - text_width_px(title_txt, 15.0, bold=True) - 28.0
    side_lines = wrap_text_to_width(sub_txt, side_w, 10.5) if side_w > 180.0 else ["", "", ""]
    if len(side_lines) <= 2:
        bar_extra = 0
        y0 = 47 if len(side_lines) == 1 else 40
        sub_svg = "\n".join(
            f'  <text x="1286" y="{y0 + k * 14}" text-anchor="end" class="wsub">{escape(ln)}</text>'
            for k, ln in enumerate(side_lines)
        )
    else:
        full_lines = wrap_text_to_width(sub_txt, 1252.0, 10.5)
        bar_extra = len(full_lines) * 14
        sub_svg = "\n".join(
            f'  <text x="34" y="{64 + k * 14}" class="wsub">{escape(ln)}</text>'
            for k, ln in enumerate(full_lines)
        )
    bar_h = 48 + bar_extra
    g_open = f'<g transform="translate(0,{bar_extra})">' if bar_extra else ""
    g_close = "</g>" if bar_extra else ""

    drw_lbl = t_pair(
        "DRAWING: E-301 (ISO A3 — NOT TO SCALE)",
        "ΣΧΕΔΙΟ: E-301 (ISO A3 — ΧΩΡΙΣ ΚΛΙΜΑΚΑ)",
        lang,
    )
    etek_lbl = t_pair(
        "ETEK STATUTORY REVIEW & STAMP REQUIRED BEFORE EAC SUBMISSION",
        "ΑΠΑΙΤΕΙΤΑΙ ΕΛΕΓΧΟΣ & ΣΦΡΑΓΙΔΑ ΕΤΕΚ ΠΡΙΝ ΤΗΝ ΥΠΟΒΟΛΗ ΣΤΗΝ ΑΗΚ",
        lang,
    )
    firm_lbl = "ΓΡΑΦΕΙΟ" if is_el else "FIRM"
    eng_lbl = "ΜΕΛΕΤΗΤΗΣ" if is_el else "ENGINEER"
    tb_specs = (
        ("tb-h", 12.5, True, 23, f"{firm_lbl}: {firm} \u00a0|\u00a0 {eng_lbl}: {eng} ({reg})"),
        (
            "tb-s",
            11.0,
            False,
            23,
            f"{t_pair('CADASTRAL', 'ΚΤΗΜΑΤΟΛΟΓΙΟ', lang)}: {plot_str} \u00a0|\u00a0 {drw_lbl}",
        ),
        (
            "tb-m",
            10.0,
            False,
            21,
            f"SHA256: {sha_short} · {etek_lbl}",
        ),
    )
    tb_els: list[str] = []
    tb_y = 800 + 24
    for cls, fs, bold, gap, txt in tb_specs:
        for k, ln in enumerate(wrap_text_to_width(txt, 1252.0, fs, bold=bold)):
            if k:
                tb_y += int(fs * 1.4)
            tb_els.append(f'  <text x="34" y="{tb_y}" class="{cls}">{escape(ln)}</text>')
        tb_y += gap
    tb_svg = "\n".join(tb_els)
    tb_h = max(82, tb_y - gap - 800 + 14)
    body_h = 800 + tb_h + 18
    svg_h = body_h + bar_extra

    fgl_l = wrap_text_to_width(
        t_pair("Finished Ground Level (FGL)", "Στάθμη Εδάφους (FGL)", lang), 108.0, 10.0
    )
    fgl_svg = "\n".join(
        f'  <text x="680" y="{178 - (len(fgl_l) - 1 - k) * 12}" class="dtxt">{escape(ln)}</text>'
        for k, ln in enumerate(fgl_l)
    )
    mec_l = wrap_text_to_width(
        t_pair("16 mm² Cu Main Earth (MEC)", "16 mm² Cu Κύρια Γείωση (MEC)", lang),
        152.0,
        10.5,
        bold=True,
    )
    mec_svg = "\n".join(
        f'  <text x="800" y="{135 - (len(mec_l) - 1 - k) * 13}" class="dgrn">{escape(ln)}</text>'
        for k, ln in enumerate(mec_l)
    )
    sec_a_hdr = (
        t("e301_sec_a_18", lang)
        if eac.eac_profile == EacProfile.EAC_18TH_A2
        else t("e301_sec_a_17", lang)
    )
    sec_b_hdr = t("e301_sec_b", lang)
    th_item = t_pair("Accessory / Equipment", "Εξοπλισμός / Εξάρτημα", lang)
    th_height = t_pair("Mounting Height", "Ύψος Τοποθέτησης", lang)
    th_note = t_pair("Installation Note", "Σημείωση Εγκατάστασης", lang)
    d1_hdr = t_pair(
        "DETAIL 1 — TT COPPER EARTH ROD PIT (EP) & EQUIPOTENTIAL BONDING (BS 7671 CH. 54)",
        "ΛΕΠΤΟΜΕΡΕΙΑ 1 — ΦΡΕΑΤΙΟ ΓΕΙΩΣΗΣ TT (EP) & ΙΣΟΔΥΝΑΜΙΚΗ ΓΕΦΥΡΩΣΗ (BS 7671 ΚΕΦ. 54)",
        lang,
    )
    d2_hdr = t_pair(
        "DETAIL 2 — CYPRUS EAC METER CABINET (ΕΡΜΑΡΙΟ ΜΕΤΡΗΤΗ ΑΗΚ · EAC-MC) & INCOMING DUCT",
        "ΛΕΠΤΟΜΕΡΕΙΑ 2 — ΕΡΜΑΡΙΟ ΜΕΤΡΗΤΗ ΑΗΚ (EAC-MC) & ΥΠΟΓΕΙΑ ΣΩΛΗΝΑ ΠΑΡΟΧΗΣ",
        lang,
    )
    d3_hdr = t_pair(
        f"DETAIL 3 — BS 7671 SECTION 701 WET ZONES & CYPRUS EAC {excl_m:.1f} m SOCKET EXCLUSION",
        f"ΛΕΠΤΟΜΕΡΕΙΑ 3 — ΖΩΝΕΣ ΥΓΡΑΣΙΑΣ ΤΜΗΜΑ 701 & ΑΠΟΚΛΕΙΣΜΟΣ ΡΕΥΜΑΤΟΔΟΤΩΝ {excl_m:.1f} m ΑΗΚ",
        lang,
    )
    rod_lbl = t_pair("Ø16×1200mm Cu Earth Rod", "Χάλκινη Ράβδος Ø16×1200mm", lang)
    pit_lbl = t_pair(
        f"Concrete Earth Pit EP (Ra ≤ {ra_ohm} Ω)",
        f"Φρεάτιο Γείωσης EP (Ra ≤ {ra_ohm} Ω)",
        lang,
    )
    w_bond = t_pair("10 mm² Cu → Water Pipe", "10 mm² Cu → Ύδρευση", lang)
    g_bond = t_pair("10 mm² Cu → Gas / Steel", "10 mm² Cu → Αέριο / Μέταλλα", lang)
    m_bond = f"16 mm² Cu → {design.building.db_anchor.id}"
    mc_title = t_pair("EAC-MC CABINET", "ΕΡΜΑΡΙΟ ΑΗΚ (EAC-MC)", lang)
    mc_sub = t_pair("Plot Boundary · H=+1.5m FGL", "Όριο Οικοπέδου · H=+1.5m", lang)
    cutout_lbl = t_pair("EAC Cut-Out", "Ασφάλεια ΑΗΚ", lang)
    db_indoor_lbl = t_pair("H=+1.6m FFL (Indoor)", "H=+1.6m ΔΑΠ. (Εσωτ.)", lang)
    z0_lbl = t_pair("ZONE 0 (IPX7)", "ΖΩΝΗ 0 (IPX7)", lang)
    z1_lbl = t_pair("ZONE 1 (2.25 m)", "ΖΩΝΗ 1 (2.25 m)", lang)
    z1_sub = t_pair("Min IPX4 / SELV", "Ελάχ. IPX4 / SELV", lang)
    z2_lbl = t_pair("ZONE 2", "ΖΩΝΗ 2", lang)
    duct_lbl = t_pair(
        "Ø100 mm Heavy-Duty PVC Duct (Min 600 mm cover + warning tape)",
        "Σωλήνα PVC Φ100 βαρέως τύπου (Ελάχ. κάλυψη 600 mm + ταινία)",
        lang,
    )
    duct_sub = t_pair(
        "Underground service entry from EAC LV street distribution pillar",
        "Υπόγεια παροχή από το δίκτυο χαμηλής τάσης (ΧΤ) της ΑΗΚ",
        lang,
    )
    no_sock_lbl = t_pair(
        f"EAC NO 13A SOCKETS ({excl_m:.1f} m)",
        f"ΧΩΡΙΣ ΡΕΥΜΑΤΟΔΟΤΕΣ ({excl_m:.1f} m)",
        lang,
    )
    no_sock_sub = t_pair(
        "Switches & 3P Fan Isolator Outside Wet Room",
        "Διακόπτες & 3P Απομονωτής Εκτός Λουτρού",
        lang,
    )
    return f"""<svg xmlns="http://www.w3.org/2000/svg" class="cy-e301" viewBox="0 0 1320 {svg_h}"
     width="1320" height="{svg_h}">
  <style>
    .cy-e301 text {{ font-family: "DejaVu Sans", Arial, sans-serif; }}
    .cy-e301 .wtitle {{ font-size: 15px; font-weight: 700; fill: #ffffff; }}
    .cy-e301 .wsub {{ font-size: 10.5px; fill: #cbd5e1; }}
    .cy-e301 .sec {{ font-size: 12px; font-weight: 700; fill: #1b365d; }}
    .cy-e301 .note {{ font-size: 9.8px; fill: #1e293b; }}
    .cy-e301 .th {{ font-size: 10.5px; font-weight: 700; fill: #ffffff; }}
    .cy-e301 .td {{ font-size: 10px; fill: #0f172a; }}
    .cy-e301 .td-h {{ font-size: 10px; font-weight: 700; fill: #1b365d; }}
    .cy-e301 .td-m {{ font-size: 9.5px; fill: #475569; }}
    .cy-e301 .d1-h {{ font-size: 11.5px; font-weight: 700; fill: #14532d; }}
    .cy-e301 .d2-h {{ font-size: 11.5px; font-weight: 700; fill: #1e3a8a; }}
    .cy-e301 .d3-h {{ font-size: 11.5px; font-weight: 700; fill: #991b1b; }}
    .cy-e301 .dlbl {{ font-size: 10.2px; font-weight: 700; fill: #0f172a; }}
    .cy-e301 .dtxt {{ font-size: 10px; fill: #334155; }}
    .cy-e301 .dgrn {{ font-size: 10.5px; font-weight: 700; fill: #15803d; }}
    .cy-e301 .damb {{ font-size: 10px; font-weight: 700; fill: #b45309; }}
    .cy-e301 .tb-h {{ font-size: 12.5px; font-weight: 700; fill: #1b365d; }}
    .cy-e301 .tb-s {{ font-size: 11px; fill: #334155; }}
    .cy-e301 .tb-m {{ font-size: 10px; fill: #64748b; }}
  </style>
  <rect x="0" y="0" width="1320" height="{svg_h}" fill="#ffffff"/>
  <rect x="18" y="18" width="1284" height="{svg_h - 36}" fill="none" stroke="#1b365d"
        stroke-width="2.2"/>
  <rect x="18" y="18" width="1284" height="{bar_h}" fill="#1b365d"/>
  <text x="34" y="48" class="wtitle">{escape(title_txt)}</text>
{sub_svg}
{g_open}

  <!-- Left Column (x=30..636): General Notes + Mounting Heights Table -->
  <text x="34" y="87" class="sec">{escape(sec_a_hdr)}</text>
  <line x1="30" y1="93" x2="636" y2="93" stroke="#1b365d" stroke-width="1.2"/>
{notes_svg}

  <text x="34" y="{tbl_title_y}" class="sec">{escape(sec_b_hdr)}</text>
  <rect x="30" y="{tbl_hdr_y}" width="606" height="23" fill="#1b365d"/>
  <text x="38" y="{tbl_hdr_y + 15}" class="th">{escape(th_item)}</text>
  <text x="314" y="{tbl_hdr_y + 15}" class="th">{escape(th_height)}</text>
  <text x="444" y="{tbl_hdr_y + 15}" class="th">{escape(th_note)}</text>
{mh_svg}

  <!-- Right Column (x=658..1290): 3 Standard Vector Details -->
  <!-- Detail 1: TT Earth Inspection Pit & Main Protective Bonding -->
  <rect x="658" y="76" width="632" height="226" fill="#fcfdfd" stroke="#1b365d" stroke-width="1.4"/>
  <rect x="658" y="76" width="632" height="26" fill="#e6f4ea"/>
  <text x="672" y="94" class="d1-h">{escape(d1_hdr)}</text>
  <line x1="676" y1="184" x2="914" y2="184" stroke="#64748b" stroke-width="2"/>
{fgl_svg}
  <rect x="768" y="184" width="54" height="42" fill="#e2e8f0" stroke="#334155" stroke-width="1.5"/>
  <line x1="795" y1="198" x2="795" y2="288" stroke="#15803d" stroke-width="4"/>
  <circle cx="795" cy="198" r="5" fill="#15803d"/>
  <text x="812" y="248" class="dgrn">{escape(rod_lbl)}</text>
  <text x="812" y="266" class="dtxt">{escape(pit_lbl)}</text>
  <polyline points="795,198 795,142 958,142" fill="none" stroke="#15803d" stroke-width="2.6"/>
{mec_svg}
  <rect x="958" y="126" width="70" height="32" fill="#dcfce7" stroke="#15803d" stroke-width="2"/>
  <text x="993" y="147" text-anchor="middle" class="d1-h">MET</text>
  <line x1="1028" y1="136" x2="1076" y2="126" stroke="#15803d" stroke-width="2"/>
  <text x="1082" y="130" class="dlbl">{escape(w_bond)}</text>
  <line x1="1028" y1="144" x2="1076" y2="160" stroke="#15803d" stroke-width="2"/>
  <text x="1082" y="164" class="dlbl">{escape(g_bond)}</text>
  <line x1="1028" y1="152" x2="1076" y2="194" stroke="#15803d" stroke-width="2"/>
  <text x="1082" y="198" class="dlbl">{escape(m_bond)}</text>

  <!-- Detail 2: EAC Meter Cabinet & Underground Duct -->
  <rect x="658" y="318" width="632" height="222" fill="#fcfdfd"
        stroke="#1b365d" stroke-width="1.4"/>
  <rect x="658" y="318" width="632" height="26" fill="#eff6ff"/>
  <text x="672" y="336" class="d2-h">{escape(d2_hdr)}</text>
  <rect x="684" y="362" width="168" height="92" fill="#dbeafe" stroke="#1e40af" stroke-width="2"/>
  <text x="768" y="392" text-anchor="middle" class="d2-h">{escape(mc_title)}</text>
  <text x="768" y="411" text-anchor="middle" class="dtxt">{escape(mc_sub)}</text>
  <text x="768" y="431" text-anchor="middle" class="dtxt">
    {escape(cutout_lbl)} + {escape(eac.recommended_supply_tier.split("(")[0].strip())}
  </text>
  <line x1="674" y1="472" x2="1274" y2="472" stroke="#64748b" stroke-width="1.8"/>
  <polyline points="742,454 742,506 1054,506" fill="none" stroke="#b45309" stroke-width="3.2"/>
  <text x="754" y="497" class="damb">{escape(duct_lbl)}</text>
  <text x="754" y="523" class="dtxt">{escape(duct_sub)}</text>
  <line x1="852" y1="408" x2="1090" y2="408" stroke="#15803d" stroke-width="3"/>
  <text x="971" y="398" text-anchor="middle" class="dlbl">{escape(short_feeder)}</text>
  <rect x="1090" y="378" width="168" height="60" fill="#f1f5f9" stroke="#1b365d" stroke-width="2"/>
  <text x="1174" y="405" text-anchor="middle" class="sec">
    {escape(design.building.db_anchor.id)}
  </text>
  <text x="1174" y="424" text-anchor="middle" class="dtxt">{escape(db_indoor_lbl)}</text>

  <!-- Detail 3: BS 7671 Section 701 Wet Zones Elevation -->
  <rect x="658" y="556" width="632" height="226" fill="#fcfdfd"
        stroke="#1b365d" stroke-width="1.4"/>
  <rect x="658" y="556" width="632" height="26" fill="#fef2f2"/>
  <text x="672" y="574" class="d3-h">{escape(d3_hdr)}</text>
  <rect x="680" y="714" width="136" height="44" fill="#fee2e2" stroke="#dc2626" stroke-width="1.8"/>
  <text x="748" y="740" text-anchor="middle" class="d3-h">{escape(z0_lbl)}</text>
  <rect x="680" y="604" width="136" height="110" fill="#ffedd5"
        stroke="#ea580c" stroke-width="1.6"/>
  <text x="748" y="652" text-anchor="middle" class="dlbl">{escape(z1_lbl)}</text>
  <text x="748" y="672" text-anchor="middle" class="dtxt">{escape(z1_sub)}</text>
  <rect x="816" y="604" width="102" height="154" fill="#fef9c3"
        stroke="#ca8a04" stroke-width="1.6"/>
  <text x="867" y="670" text-anchor="middle" class="dlbl">{escape(z2_lbl)}</text>
  <text x="867" y="688" text-anchor="middle" class="dtxt">0.60 m (IPX4)</text>
  <rect x="918" y="604" width="256" height="154" fill="#fae8ff" stroke="#a21caf" stroke-width="1.6"
        stroke-dasharray="6,4"/>
  <text x="1046" y="668" text-anchor="middle" class="dlbl">{escape(no_sock_lbl)}</text>
  <text x="1046" y="690" text-anchor="middle" class="dtxt">{escape(no_sock_sub)}</text>
  <rect x="1174" y="604" width="96" height="154" fill="#dcfce7"
        stroke="#15803d" stroke-width="1.5"/>
  <text x="1222" y="684" text-anchor="middle" class="dgrn">13A OK</text>
  <line x1="672" y1="758" x2="1276" y2="758" stroke="#0f172a" stroke-width="2"/>

  <!-- Bottom Titleblock Strip -->
  <rect x="18" y="800" width="1284" height="{tb_h}" fill="#f8fafc" stroke="#1b365d"
        stroke-width="1.8"/>
{tb_svg}
{g_close}
</svg>
"""


def export_details_notes(
    result: Phase2DesignResult | ElectricalDesignResult,
    out_dir: Path,
) -> dict[str, Path]:
    """Export E-301 Construction Details & General Notes in DXF and SVG formats."""
    out_dir.mkdir(parents=True, exist_ok=True)
    dxf_path = out_dir / "E301_details_notes.dxf"
    svg_path = out_dir / "E301_details_notes.svg"
    render_details_notes_dxf(result).saveas(str(dxf_path))
    svg_path.write_text(render_details_notes_svg(result), encoding="utf-8")
    return {"e301_details_dxf": dxf_path, "e301_details_svg": svg_path}
