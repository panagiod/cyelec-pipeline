"""Comprehensive regression tests for the 2026 Cyprus EAC / ΑΗΚ & Η.Μ.Υ. 58.18-1 naming audit."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cyelec.api.app import create_app
from cyelec.models.building import BuildingType
from cyelec.models.electrical import (
    DesignOverrides,
    EacProfile,
    EarthingSystem,
    ReportLanguage,
    ResidentialSystemsBrief,
)
from cyelec.pipeline import run_phase1_pipeline, run_phase2_pipeline
from cyelec.render.board_designs import render_board_designs_svg
from cyelec.render.details_dxf import render_details_notes_svg
from cyelec.render.eac_forms import render_eac_application_form_html
from cyelec.render.floorplan_svg import render_floorplan_svg
from cyelec.render.label_layout import count_svg_text_bbox_overlaps
from cyelec.render.riser_dxf import render_riser_and_db_svg
from cyelec.render.selectivity_svg import render_selectivity_curves_svg
from cyelec.render.site_plan_dxf import render_site_plan_svg
from cyelec.render.sld import render_sld_svg
from cyelec.solver.eac_compliance import (
    eac_cutout_fuse_rating_a,
    eac_main_feeder_spec,
    iec_din_incomer_rating_a,
    suggested_eac_tariff,
)
from cyelec.standards_loader import load_standards
from cyelec.synth.benchmarks import BenchmarkTemplate, generate_benchmark_dxf

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_zero_legacy_or_non_eac_strings_in_codebase() -> None:
    """Lock out repealed/erroneous terms across src/cyelec, frontend/src, and standards/."""
    forbidden = re.compile(
        r"CYS HD 384|PVS-S-1\.2|Net-Meter|Net-Billing|Class A\b|HMY CLASS|\bAHK\b|"
        r"EAC-MTR|TT-EARTH|FCU-AC|Πρίζ|Απαγωγός|Ισοδυναμικές Συνδ|Κιβώτιο Μετρητή"
    )
    hits: list[str] = []
    for root in (
        REPO_ROOT / "src" / "cyelec",
        REPO_ROOT / "frontend" / "src",
        REPO_ROOT / "standards",
    ):
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.suffix not in {
                ".py",
                ".yaml",
                ".html",
                ".js",
                ".ts",
                ".tsx",
                ".json",
            }:
                continue
            text = path.read_text(encoding="utf-8")
            for idx, line in enumerate(text.splitlines(), 1):
                if forbidden.search(line):
                    hits.append(f"{path.relative_to(REPO_ROOT)}:{idx}: {line.strip()}")
    assert not hits, "Forbidden pre-audit EAC terminology found:\n" + "\n".join(hits)


def test_statutory_17th_ed_default_profile_and_18th_opt_in() -> None:
    """Verify Cyprus statutory BS 7671:2008+A3 (Κ.Δ.Π. 168/2017, 3.0 m) default & 18th opt-in."""
    std = load_standards()
    assert std.eac_rules.default_profile == EacProfile.EAC_17TH_A3
    assert std.eac_rules.supply_rules.single_phase_max_kva == 9.2
    sp_tiers = [t.amps for t in std.eac_rules.supply_tiers.single_phase]
    assert sp_tiers == [40], f"Only standard EAC 1x40A tier expected, got {sp_tiers}"

    bldg = generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED)
    p17 = run_phase2_pipeline(bldg)
    assert p17.design.eac_compliance.eac_profile == EacProfile.EAC_17TH_A3
    assert p17.design.eac_compliance.bathroom_socket_exclusion_m == 3.0
    html17 = render_eac_application_form_html(p17)
    assert "Κ.Δ.Π. 168/2017" in html17
    assert "17η Έκδοση" in html17

    p18 = run_phase2_pipeline(bldg, overrides=DesignOverrides(eac_profile=EacProfile.EAC_18TH_A2))
    assert p18.design.eac_compliance.eac_profile == EacProfile.EAC_18TH_A2
    assert p18.design.eac_compliance.bathroom_socket_exclusion_m == 2.5
    html18 = render_eac_application_form_html(p18)
    assert "18η Έκδοση" in html18


def test_official_march_2026_eac_tariffs_and_iec_ratings() -> None:
    """Verify March 2026 EAC tariff codes, IEC 60947-3 incomer ratings & BS 88-3 cutout fuses."""
    assert suggested_eac_tariff(BuildingType.APARTMENT_3BED_PLUS).startswith("Code 01")
    assert suggested_eac_tariff(BuildingType.INDEPENDENT_HOUSE).startswith("Code 01")
    assert suggested_eac_tariff(BuildingType.OFFICE, main_breaker_a=80).startswith("Code 10")
    assert suggested_eac_tariff(BuildingType.SHOP, main_breaker_a=60).startswith("Code 10")
    assert suggested_eac_tariff(BuildingType.INDUSTRIAL, main_breaker_a=80).startswith("Code 20")
    assert suggested_eac_tariff(
        BuildingType.OFFICE, ct_metering=True, main_breaker_a=200
    ).startswith("Code 30")

    assert iec_din_incomer_rating_a(40) == 40
    assert iec_din_incomer_rating_a(60) == 63
    assert iec_din_incomer_rating_a(80) == 80
    assert iec_din_incomer_rating_a(100) == 100
    assert iec_din_incomer_rating_a(200) == 200

    assert eac_cutout_fuse_rating_a(40) == 40
    assert eac_cutout_fuse_rating_a(60) == 63
    assert eac_cutout_fuse_rating_a(80) == 80
    assert eac_cutout_fuse_rating_a(100) == 100
    assert eac_cutout_fuse_rating_a(200) == 200


def test_3x60a_incomer_cutout_and_feeder_parity() -> None:
    """Verify 3x60A domestic supply uses 63A IEC DIN isolator, 63A fuse & 4x16mm² PVC tails."""
    bldg = generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED)
    p2 = run_phase2_pipeline(bldg)
    d = p2.design
    assert d.eac_compliance.recommended_main_breaker_a == 60
    assert d.selectivity_analysis is not None
    assert d.selectivity_analysis.eac_main_fuse_a == 63

    main_db = d.din_rail_boards[0]
    incomer_labels = [sl.label for row in main_db.rows for sl in row.slots if sl.kind == "incomer"]
    assert any("63A 4P" in lbl for lbl in incomer_labels), incomer_labels
    assert not any("60A 4P" in lbl for lbl in incomer_labels), incomer_labels

    sld_svg = render_sld_svg(d)
    e301_svg = render_details_notes_svg(d)
    form_html = render_eac_application_form_html(p2)
    assert "63A 4P" in sld_svg
    assert "4×16 mm²" in sld_svg
    assert "4×16 mm²" in e301_svg
    assert "4×16 mm²" in form_html


def test_commercial_200a_functional_subboards_feeder_and_hmy_tables() -> None:
    """Verify 200A commercial office promotes real SDB-LP/SDB-HVAC sub-mains & full HMY Form 58."""
    bldg = generate_benchmark_dxf(BenchmarkTemplate.COMMERCIAL_OFFICE)
    p2 = run_phase2_pipeline(bldg)
    d = p2.design
    assert d.eac_compliance.recommended_main_breaker_a == 200
    assert d.eac_compliance.ct_metering_required is True

    # Feeder cross-sheet parity: 4x95mm² Cu XLPE/SWA (Code G) everywhere
    code, spec = eac_main_feeder_spec(200, 3, ct_metering=True)
    assert code == "G" and "4×95 mm²" in spec and "XLPE/SWA" in spec
    sld_svg = render_sld_svg(d)
    e301_svg = render_details_notes_svg(d)
    form_html = render_eac_application_form_html(p2)
    for doc_name, txt in (("SLD", sld_svg), ("E-301", e301_svg), ("HMY58", form_html)):
        assert "4×95 mm²" in txt, f"Missing 4×95 mm² feeder in {doc_name}"
        assert "4×50 mm²" not in txt, f"Undersized 4×50 mm² feeder leaked into {doc_name}"

    # Real BS 7671-solved sub-mains matching circuit board_ids and E-204 cards
    sm_ids = {sm.board_id for sm in d.sub_mains}
    assert {"SDB-LP", "SDB-HVAC"} <= sm_ids
    circ_bids = {c.spec.board_id for c in d.circuits}
    assert {"SDB-LP", "SDB-HVAC"} <= circ_bids
    board_ids = {brd.board_id for brd in d.din_rail_boards}
    assert {"MDB1", "SDB-LP", "SDB-HVAC"} <= board_ids

    # Official per-board ΠΙΝΑΚΑΣ Α + Inspector Μέρος Η / ΠΙΝΑΚΑΣ Β
    assert "ΠΙΝΑΚΑΣ Α" in form_html
    assert "ΠΡΟΣΘΕΤΟΣ ΠΙΝΑΚΑΣ" in form_html
    assert "SDB-LP" in form_html and "SDB-HVAC" in form_html
    assert "Μέρος Η" in form_html and "ΠΙΝΑΚΑΣ Β" in form_html
    assert "✓ / X / Δ/Ε" in form_html


def test_pv_ev_2026_res_nomenclature_and_tag_unification() -> None:
    """Verify 2026 EAC RES Own Consumption PV/EV references & SFCU/FCU/EAC-MC/EP tags."""
    bldg = generate_benchmark_dxf(BenchmarkTemplate.VILLA_PV_EV)
    p2 = run_phase2_pipeline(
        bldg,
        overrides=DesignOverrides(
            residential_brief=ResidentialSystemsBrief(hvac_mode="vrv", vrv_outdoor_kw=7.5)
        ),
    )
    d = p2.design
    # Every circuit gets an authentic per-board HMY 58.18-1 Αρ./Φάση way reference
    assert all(c.board_way_ref for c in d.circuits)
    assert any(c.board_way_ref.startswith("1L1") for c in d.circuits)
    assert any(c.board_way_ref.startswith("TP") for c in d.circuits)

    # E-102 SVG uses unified SFCU / FCU / EAC-MC / EP tags without collision
    e102_svg = render_floorplan_svg(p2, discipline="power")
    assert ">SFCU<" in e102_svg
    assert ">FCU<" in e102_svg
    assert ">EAC-MC<" in e102_svg
    assert ">EP<" in e102_svg
    assert ">EAC-M<" not in e102_svg
    assert ">FCU-AC<" not in e102_svg

    # Official 2026 RES Own Consumption & EV form references
    form_html = render_eac_application_form_html(p2)
    assert "Ε-ΔΔ-806" in form_html
    assert "Ε-ΔΔ-740" in form_html
    assert "Παράρτημα 1" in form_html and "Παράρτημα 2" in form_html
    assert "Παράρτημα 3" in form_html and "Παράρτημα 4" in form_html
    assert "Ιδία Κατανάλωση" in form_html


def test_tns_without_substation_emits_eac_info_flag() -> None:
    """TN-S without a private MV/LV substation emits explicit EAC clarification flag."""
    bldg = generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED)
    d = run_phase1_pipeline(bldg, overrides=DesignOverrides(earthing_system=EarthingSystem.TN_S))
    codes = {f.code for f in d.review_flags}
    assert "EAC_TNS_PRIVATE_SUBSTATION_ONLY" in codes


@pytest.mark.parametrize(
    "template",
    [BenchmarkTemplate.APARTMENT_3BED, BenchmarkTemplate.VILLA_PV_EV],
)
def test_greek_el_drawing_localization_and_zero_overlaps(template: BenchmarkTemplate) -> None:
    """Verify full EL-mode Greek drawing rendering across E-101..E-301 with zero bbox overlaps."""
    bldg = generate_benchmark_dxf(template)
    p2 = run_phase2_pipeline(bldg, overrides=DesignOverrides(report_language=ReportLanguage.EL))

    for disc in ("combined", "lighting", "power", "elv"):
        svg = render_floorplan_svg(p2, discipline=disc)  # type: ignore[arg-type]
        assert count_svg_text_bbox_overlaps(svg) == 0, f"Overlap in EL {template.value}/{disc}"
        assert "ΥΠΟΜΝΗΜΑ" in svg
        assert "ΥΨΗ ΤΟΠΟΘΕΤΗΣΗΣ" in svg
    e100_el = render_floorplan_svg(p2, discipline="combined")
    assert "ΠΕΡΙΒΑΛΛΩΝ)" not in e100_el
    assert "ΕΞΩΤΕΡΙΚΑ)" in e100_el

    e102_el = render_floorplan_svg(p2, discipline="power")
    assert "Ρευματοδότης" in e102_el
    assert "Ερμάριο Μετρητή ΑΗΚ (EAC-MC)" in e102_el
    assert "Φρεάτιο Γείωσης (EP)" in e102_el
    assert "Σαλόνι" in e102_el or "Κουζίνα" in e102_el

    sld_el = render_sld_svg(p2.design)
    site_el = render_site_plan_svg(p2)
    riser_el = render_riser_and_db_svg(p2)
    sel_el = render_selectivity_curves_svg(p2.design)
    boards_el = render_board_designs_svg(p2)
    details_el = render_details_notes_svg(p2)

    assert "ΜΟΝΟΓΡΑΜΜΙΚΟ ΔΙΑΓΡΑΜΜΑ" in sld_el
    assert "Αδειούχος Μηχανικός" in sld_el
    assert "ΥΠΟΓΡΑΦΗ &amp; ΣΦΡΑΓΙΔΑ ΗΛΕΚΤΡΟΛΟΓΟΥ ΜΗΧΑΝΙΚΟΥ ΕΤΕΚ" in sld_el
    assert "Τύπου B" in sld_el and "Φωτισμός" in sld_el
    assert "ΕΓΚΡΙΤΟ" not in sld_el and "PASS" not in sld_el
    assert "ΕΡΜΑΡΙΟ ΑΗΚ" in site_el
    assert "foundation_ring" not in site_el and "copper_rod" not in site_el
    assert "ΚΑΤΑΚΟΡΥΦΟ ΔΙΑΓΡΑΜΜΑ" in riser_el
    assert "ΠΡΟΓΡΑΜΜΑ ΠΙΝΑΚΩΝ" not in riser_el
    assert "ΠΙΝΑΚΑΣ ΡΑΓΩΝ DIN" in riser_el
    assert "ΕΠΙΛΕΚΤΙΚΟΤΗΤΑ" in sel_el
    assert "Κατάσταση" in sel_el
    assert "Ικανοποιείται" in sel_el
    assert "ΕΓΚΡΙΤΟ" not in sel_el and "PASS" not in sel_el
    assert "ΚΥΡΙΟΣ ΠΙΝΑΚΑΣ" in boards_el
    assert "ΕΓΚΡΙΤΟ" not in boards_el and "PASS" not in boards_el
    assert "Γενικός Διακόπτης Παροχής" in boards_el and "ΕΦΕΔΡ." in boards_el
    assert "Socket Ring Final" not in boards_el and "Lighting - Day" not in sld_el
    assert "ΓΕΝΙΚΕΣ ΗΛΕΚΤΡΟΛΟΓΙΚΕΣ ΣΗΜΕΙΩΣΕΙΣ" in details_el
    assert "ΖΩΝΗ 0 (IPX7)" in details_el
    assert "ΓΡΑΦΕΙΟ:" in details_el and "ΜΕΛΕΤΗΤΗΣ:" in details_el

    from cyelec.render.label_layout import find_svg_text_bbox_overlaps

    busbar_lbls = {"L1", "L2", "L3", "N", "PE"}
    sld_non_bus_overlaps = [
        hit
        for hit in find_svg_text_bbox_overlaps(sld_el)
        if not ({hit.text_a, hit.text_b} <= busbar_lbls)
    ]
    assert sld_non_bus_overlaps == [], f"Unexpected E-201 overlaps: {sld_non_bus_overlaps}"

    for name, svg in (
        ("E-104", site_el),
        ("E-202", riser_el),
        ("E-203", sel_el),
        ("E-204", boards_el),
        ("E-301", details_el),
    ):
        assert count_svg_text_bbox_overlaps(svg) == 0, f"Overlap in EL {template.value}/{name}"

    # Verify zero mistranslations in Greek BOQ descriptions
    boq_el_blob = "\n".join(it.description_el for it in p2.design.boq.items)
    for bad in ("Καμπινέ", "Αφιερωμένης", "Αποζεύκτης", "Πιστοποιητικό ΗΜΥ 58"):
        assert bad not in boq_el_blob, f"Greek BOQ mistranslation '{bad}' found in {template.value}"


def test_workbench_en_and_el_default_to_statutory_17th_ed_and_hmy_scope() -> None:
    """Verify React SPA defaults to statutory 17th Ed. (Κ.Δ.Π. 168/2017) & official EAC terms."""
    from tests.spa_helpers import fetch_spa_bundle

    client = TestClient(create_app())
    en_spa = fetch_spa_bundle(client, "/")
    assert en_spa.config["uiLang"] == "en"
    assert "cyprus_eac_17th_a3" in en_spa.js
    assert "Κ.Δ.Π. 168/2017" in en_spa.js
    assert "Class A" not in en_spa.js

    el_spa = fetch_spa_bundle(client, "/el")
    assert el_spa.config["uiLang"] == "el"
    assert "Υποχρεωτικό ΑΗΚ" in el_spa.js
    assert "Η.Μ.Υ. 58.18-1" in el_spa.js
    for banned in ("Τάξης Α", "Θερμοχάρτης", "αλέ-ρετούρ", "Καμπινέ", "Εσχάρες", "Αφιερωμένης"):
        assert banned not in el_spa.js, f"Banned Greek term '{banned}' leaked into SPA bundle"


def test_printable_drawings_and_eac_forms_omit_pass_and_egkrito_labels(tmp_path: Path) -> None:
    """Printable drawings & statutory EAC forms show factual limits, never PASS / ΕΓΚΡΙΤΟ."""
    import re

    from cyelec.render.board_designs import render_board_designs_dxf, render_board_designs_svg
    from cyelec.render.eac_acroform import (
        render_eac_edd516_acroform_html,
        render_hmy_58_18_1_acroform_html,
    )
    from cyelec.render.eac_forms import render_eac_application_form_html
    from cyelec.render.selectivity_svg import render_selectivity_curves_svg
    from cyelec.render.sld import render_board_sld_svg, render_sld_svg

    dxf = tmp_path / "apt3.dxf"
    generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED, dxf)
    p2_en = run_phase2_pipeline(dxf, overrides=DesignOverrides(report_language=ReportLanguage.EN))
    p2_el = run_phase2_pipeline(dxf, overrides=DesignOverrides(report_language=ReportLanguage.EL))

    for label, p2 in (("EN", p2_en), ("EL", p2_el)):
        artifacts = {
            "E-201_master": render_sld_svg(p2.design),
            "E-203": render_selectivity_curves_svg(p2.design),
            "E-204_svg": render_board_designs_svg(p2),
            "eac_html": render_eac_application_form_html(p2),
            "eac_acroform": render_eac_edd516_acroform_html(p2),
            "hmy_acroform": render_hmy_58_18_1_acroform_html(p2),
        }
        for sm in p2.design.sub_mains:
            artifacts[f"E-201_{sm.board_id}"] = render_board_sld_svg(p2.design, sm.board_id)
        dxf_doc = render_board_designs_dxf(p2)
        dxf_texts = "\n".join(
            e.dxf.text for e in dxf_doc.modelspace().query("TEXT") if hasattr(e.dxf, "text")
        )
        artifacts["E-204_dxf"] = dxf_texts

        for name, content in artifacts.items():
            assert not re.search(r"\bPASS\b", content), f"Unexpected PASS in {label} {name}"
            assert "ΕΓΚΡΙΤΟ" not in content, f"Unexpected ΕΓΚΡΙΤΟ in {label} {name}"

    assert "Thermal (W)" in render_eac_edd516_acroform_html(p2_en)
    assert "within BS 7671 calc limits" in render_eac_application_form_html(p2_en)

    # Non-compliant circuit must still surface a visible REVIEW / ΕΛΕΓΧΟΣ flag on E-201
    failing_en = p2_en.design.model_copy(
        update={
            "circuits": [
                p2_en.design.circuits[0].model_copy(update={"overall_pass": False}),
                *p2_en.design.circuits[1:],
            ]
        }
    )
    failing_el = p2_el.design.model_copy(
        update={
            "circuits": [
                p2_el.design.circuits[0].model_copy(update={"overall_pass": False}),
                *p2_el.design.circuits[1:],
            ]
        }
    )
    assert "REVIEW" in render_sld_svg(failing_en)
    assert "ΕΛΕΓΧΟΣ" in render_sld_svg(failing_el)
