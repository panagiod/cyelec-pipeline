"""Official fillable Cyprus EAC (Ε-ΔΔ-516 / Ε-ΔΔ-707) & HMY 58.18-1 AcroForm PDF generator.

Uses WeasyPrint ``write_pdf(pdf_forms=True)`` with CSS ``appearance: auto`` so every text field,
checkbox, and per-circuit site-commissioning cell is emitted as a genuine interactive Unicode
(Greek + English) PDF AcroForm widget pre-populated with exact solved engineering values.
"""

from __future__ import annotations

import logging
from html import escape as esc
from pathlib import Path
from typing import Any

from cyelec.models.building import BuildingType
from cyelec.models.electrical import (
    CircuitCategory,
    ElectricalDesignResult,
    ReviewSeverity,
    SolvedCircuit,
)
from cyelec.models.spatial import Phase2DesignResult
from cyelec.render.pdf_export import (
    _build_safe_weasyprint_url_fetcher,
    get_weasyprint_font_config,
    is_weasyprint_available,
)
from cyelec.solver.eac_compliance import (
    eac_main_feeder_spec,
    iec_din_incomer_rating_a,
    suggested_eac_tariff,
)

_logger = logging.getLogger(__name__)

_ACROFORM_BASE_CSS = """
@page {
  size: A4 portrait;
  margin: 12mm 12mm 13mm 14mm;
  @bottom-right {
    content: "Page " counter(page) " / " counter(pages);
    font-family: 'DejaVu Sans', 'Noto Sans', Arial, sans-serif;
    font-size: 7.5pt;
    color: #475569;
  }
}
* { box-sizing: border-box; }
body {
  font-family: 'DejaVu Sans', 'Noto Sans', Arial, sans-serif;
  font-size: 8.5pt;
  color: #0f172a;
  line-height: 1.3;
  margin: 0;
}
.hdr {
  border: 1.5pt solid #1e3a5f;
  background: #f8fafc;
  padding: 7pt 10pt;
  margin-bottom: 8pt;
}
.hdr-top {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  border-bottom: 1pt solid #cbd5e1;
  padding-bottom: 4pt;
  margin-bottom: 4pt;
}
.hdr h1 {
  font-size: 11.5pt;
  margin: 0;
  color: #1e3a5f;
}
.hdr .code {
  font-size: 8.5pt;
  font-weight: 700;
  color: #0f172a;
  background: #e2e8f0;
  padding: 2pt 6pt;
  border-radius: 2pt;
}
.hdr .sub {
  font-size: 7.8pt;
  color: #334155;
  margin: 0;
}
h2 {
  font-size: 9.2pt;
  background: #1e3a5f;
  color: #ffffff;
  padding: 3.5pt 7pt;
  margin: 8pt 0 4pt 0;
  letter-spacing: 0.2pt;
}
table {
  width: 100%;
  border-collapse: collapse;
  margin-bottom: 6pt;
  table-layout: fixed;
}
th, td {
  border: 0.6pt solid #94a3b8;
  padding: 3pt 4.5pt;
  vertical-align: middle;
  font-size: 7.8pt;
  word-wrap: break-word;
  overflow-wrap: break-word;
}
th {
  background: #e2e8f0;
  color: #0f172a;
  font-weight: 700;
  text-align: left;
}
td.lbl {
  width: 21%;
  background: #f8fafc;
  font-weight: 600;
  color: #1e293b;
}
table.grid4 td.lbl { width: 20%; }
table.grid4 td:not(.lbl) { width: 30%; }
table.grid6 td.lbl { width: 14%; }
table.grid6 td:not(.lbl) { width: 19.3%; }
input[type="text"], textarea, select {
  appearance: auto;
  width: 100%;
  max-width: 100%;
  font-family: 'DejaVu Sans', 'Noto Sans', Arial, sans-serif;
  font-size: 7.8pt;
  color: #0f172a;
  background: #ffffff;
  border: 0.6pt solid #64748b;
  padding: 2pt 4pt;
  min-height: 15pt;
}
input[type="checkbox"] {
  appearance: auto;
  width: 10pt;
  height: 10pt;
  vertical-align: middle;
  margin-right: 3pt;
}
.chk-inline {
  display: inline-block;
  margin-right: 10pt;
  margin-bottom: 2pt;
  font-size: 7.8pt;
}
.sig-grid {
  display: flex;
  gap: 8pt;
  margin-top: 6pt;
}
.sig-box {
  flex: 1;
  border: 0.8pt solid #475569;
  padding: 6pt 8pt;
  min-height: 78pt;
  background: #ffffff;
}
.sig-box h3 {
  font-size: 8.2pt;
  margin: 0 0 4pt 0;
  color: #1e3a5f;
}
.note {
  font-size: 7.2pt;
  color: #475569;
  margin-top: 4pt;
}
.num { text-align: right; font-variant-numeric: tabular-nums; }
.ctr { text-align: center; }
"""

_HMY_LANDSCAPE_CSS = """
@page {
  size: A4 landscape;
  margin: 10mm 10mm 11mm 12mm;
  @bottom-right {
    content: "Η.Μ.Υ. 58.18-1 · Page " counter(page) " / " counter(pages);
    font-family: 'DejaVu Sans', 'Noto Sans', Arial, sans-serif;
    font-size: 7.5pt;
    color: #475569;
  }
}
table.sched th, table.sched td {
  font-size: 7pt;
  padding: 2.2pt 3pt;
}
table.sched input[type="text"] {
  font-size: 7pt;
  min-height: 13pt;
  padding: 1pt 2.5pt;
}
"""


def _inp(name: str, value: str = "", *, placeholder: str = "") -> str:
    ph = f' placeholder="{esc(placeholder)}"' if placeholder else ""
    return f'<input type="text" name="{esc(name)}" value="{esc(value)}"{ph} />'


def _chk(name: str, checked: bool, label: str) -> str:
    ck = " checked" if checked else ""
    return (
        f'<label class="chk-inline">'
        f'<input type="checkbox" name="{esc(name)}" value="yes"{ck} /> {esc(label)}'
        f"</label>"
    )


def render_eac_edd516_acroform_html(result: Phase2DesignResult | ElectricalDesignResult) -> str:
    """Build bilingual Greek+English fillable HTML for Cyprus EAC Form Ε-ΔΔ-516 / Ε-ΔΔ-707."""
    design = result.design if isinstance(result, Phase2DesignResult) else result
    b = design.building
    eac = design.eac_compliance
    pb = design.phase_balance
    meta = design.eac_metadata
    br = design.branding
    ps = design.power_source_design

    tariff = (
        meta.eac_tariff.strip()
        if (meta and meta.eac_tariff.strip())
        else suggested_eac_tariff(
            b.building_type,
            ct_metering=eac.ct_metering_required,
            diversified_kva=eac.total_diversified_kva,
            main_breaker_a=eac.recommended_main_breaker_a,
            supply_phases=eac.supply_phases,
        )
    )
    incomer_a = iec_din_incomer_rating_a(eac.recommended_main_breaker_a)
    feeder_code, feeder_spec = eac_main_feeder_spec(
        eac.recommended_main_breaker_a,
        eac.supply_phases,
        ct_metering=eac.ct_metering_required,
    )
    feeder = f"Code {feeder_code} — {feeder_spec}"
    is_apt_bank = b.building_type == BuildingType.APARTMENT_BLOCK and any(
        sb.independent_eac_meter for sb in b.sub_boards
    )
    meter_count = sum(1 for sb in b.sub_boards if sb.independent_eac_meter) if is_apt_bank else 1
    is_ug = (meta.supply_connection_type if meta else "underground") == "underground"
    has_pv = b.pv_capacity_kva > 0.0
    ev_kw_eff = (
        design.residential_brief.ev_charger_kw
        if design.residential_brief.ev_charger_kw is not None
        else b.ev_charger_kw
    )
    has_ev = (
        ev_kw_eff > 0.0
        or any(c.spec.category == CircuitCategory.EV_CHARGER for c in design.circuits)
        or any(bd.board_role == "secondary_ev" for bd in design.din_rail_boards)
    )
    ev_lbl = (
        f"EV Charger / DB-EV ({ev_kw_eff:g} kW)"
        if ev_kw_eff > 0.0
        else ("EV-Ready Parking Sub-DB (DB-EV)" if has_ev else "EV Charger (0 kW)")
    )
    has_bess = design.residential_brief.battery_storage_kwh > 0.0
    has_lift = any(c.spec.category == CircuitCategory.LIFT for c in design.circuits)
    has_fa = any(c.spec.category == CircuitCategory.FIRE_ALARM for c in design.circuits)
    has_em = any(c.spec.category == CircuitCategory.EMERGENCY_LIGHTING for c in design.circuits)
    blockers = sum(1 for f in design.review_flags if f.severity == ReviewSeverity.BLOCKER)

    phase_txt = (
        f"L1={pb.phase_currents_a['L1']:.1f}A / L2={pb.phase_currents_a['L2']:.1f}A / "
        f"L3={pb.phase_currents_a['L3']:.1f}A (Imb {pb.imbalance_pct:.1f}%)"
        if pb is not None
        else f"1-Phase {eac.max_phase_demand_a:.1f} A"
    )
    tx_txt = (
        f"{ps.transformer_kva} kVA 11kV/0.415kV Dyn11 (Uk={ps.transformer_uk_pct:.1f}%)"
        if (ps and ps.has_mv_lv_transformer and ps.transformer_kva)
        else "LV Network Supply (No Private MV/LV Substation)"
    )
    gen_txt = (
        f"{ps.generator_kva:g} kVA Prime + {ps.ats_spec}"
        if (ps and ps.has_standby_generator and ps.generator_kva)
        else "None"
    )

    board_rows = "".join(
        f"<tr>"
        f"<td><strong>{esc(brd.board_id)}</strong></td>"
        f"<td>{esc(brd.floor)}</td>"
        f"<td>{esc(brd.eac_meter_id or ('EAC-MB' if brd.board_role == 'meter_bank' else 'M-1'))}"
        f"</td>"
        f"<td>{esc(brd.incoming_supply_spec or f'{brd.busbar_rating_a}A')}</td>"
        f"<td>{esc(brd.enclosure_spec)}</td>"
        f"<td class='ctr'>{len(brd.door_legend)}</td>"
        f"<td class='ctr'>{brd.power_dissipation_w:.1f} / {brd.max_enclosure_dissipation_w:.0f} W"
        f"{'' if brd.thermal_pass and brd.selectivity_pass else ' · REVIEW'}</td>"
        f"</tr>"
        for brd in design.din_rail_boards
    )

    return f"""<!DOCTYPE html>
<html lang="el">
<head>
  <meta charset="utf-8" />
  <title>EAC Form Ε-ΔΔ-516 / Ε-ΔΔ-707 — {esc(b.project_name)}</title>
  <style>{_ACROFORM_BASE_CSS}</style>
</head>
<body>
  <div class="hdr">
    <div class="hdr-top">
      <h1>ΑΡΧΗ ΗΛΕΚΤΡΙΣΜΟΥ ΚΥΠΡΟΥ (ΑΗΚ / EAC) — ΑΙΤΗΣΗ ΠΑΡΟΧΗΣ &amp; ΕΓΚΡΙΣΗΣ ΣΧΕΔΙΩΝ</h1>
      <span class="code">Ε-ΔΔ-516 / Ε-ΔΔ-707 · FILLABLE</span>
    </div>
    <p class="sub">
      Electricity Authority of Cyprus — Interactive Pre-Populated Application &amp; Load Schedule
      · Statutory Basis: Κ.Δ.Π. 168/2017 ({esc(design.provenance.eac_profile.value)})
      · Input SHA: {esc(design.provenance.input_sha256[:12])}
    </p>
  </div>

  <h2>Α. ΣΤΟΙΧΕΙΑ ΥΠΟΣΤΑΤΙΚΟΥ &amp; ΙΔΙΟΚΤΗΤΗ / PREMISES &amp; CADASTRAL DETAILS</h2>
  <table class="grid4">
    <tr>
      <td class="lbl">Τίτλος Έργου / Project Title</td>
      <td>{_inp("project_name", b.project_name)}</td>
      <td class="lbl">Κατηγορία / Building Type</td>
      <td>{_inp("building_type", b.building_type.value.replace("_", " ").title())}</td>
    </tr>
    <tr>
      <td class="lbl">Ιδιοκτήτης / Owner Name</td>
      <td>{_inp("owner_name", meta.owner_name if meta else "")}</td>
      <td class="lbl">Επαρχία / District</td>
      <td>{_inp("district", meta.district if meta else "")}</td>
    </tr>
    <tr>
      <td class="lbl">Δήμος / Κοινότητα / Municipality</td>
      <td>{_inp("municipality", meta.municipality if meta else "")}</td>
      <td class="lbl">Φύλλο/Σχέδιο · Τεμάχιο / Plot</td>
      <td>{_inp(
          "cadastral_plot",
          f"{meta.sheet_plan} / {meta.plot_no}".strip(" /") if meta else "",
      )}</td>
    </tr>
    <tr>
      <td class="lbl">Αρ. Άδειας Οικοδομής / Permit No.</td>
      <td>{_inp("building_permit_no", meta.building_permit_no if meta else "")}</td>
      <td class="lbl">Αρ. Υποστατικού ΑΗΚ / EAC Premises</td>
      <td>{_inp("eac_premises_no", meta.eac_premises_no if meta else "")}</td>
    </tr>
  </table>

  <h2>Β. ΤΕΧΝΙΚΑ ΣΤΟΙΧΕΙΑ ΠΑΡΟΧΗΣ, ΜΕΤΡΗΣΗΣ &amp; ΓΕΙΩΣΗΣ / SUPPLY, METERING &amp; EARTHING</h2>
  <table class="grid4">
    <tr>
      <td class="lbl">Ζητούμενη Παροχή / Supply Tier</td>
      <td>{_inp("supply_tier", f"{eac.recommended_supply_tier} ({incomer_a}A Incomer)")}</td>
      <td class="lbl">Προτεινόμενη Διατίμηση / Tariff</td>
      <td>{_inp("eac_tariff", tariff)}</td>
    </tr>
    <tr>
      <td class="lbl">Συνδεδεμένο / Μέγιστο Φορτίο</td>
      <td>{_inp(
          "demand_kva",
          f"{eac.total_connected_kva:.2f} kVA conn. / {eac.total_diversified_kva:.2f} kVA divers.",
      )}</td>
      <td class="lbl">Κατανομή Φάσεων / Phase Balance</td>
      <td>{_inp("phase_balance", phase_txt)}</td>
    </tr>
    <tr>
      <td class="lbl">Σύστημα Γείωσης / Earthing</td>
      <td>{_inp(
          "earthing",
          f"{design.earthing_system.value} (Ze/Ra={design.ze_or_ra_ohm:.2f} Ω)",
      )}</td>
      <td class="lbl">Αριθμός Μετρητών ΑΗΚ / Meters</td>
      <td>{_inp(
          "meter_bank",
          f"{meter_count} independent EAC meter(s)"
          if is_apt_bank
          else "1 EAC Meter (Single Supply)",
      )}</td>
    </tr>
    <tr>
      <td class="lbl">Κύρια Παροχή / Main Feeder</td>
      <td>{_inp("main_feeder", feeder)}</td>
      <td class="lbl">Ρεύμα Βραχυκύκλωσης Ipf</td>
      <td>{_inp("ipf_ka", f"{design.prospective_fault_current_ka:.2f} kA")}</td>
    </tr>
    <tr>
      <td class="lbl">Τύπος Σύνδεσης &amp; Μέτρησης</td>
      <td colspan="3">
        {_chk("conn_underground", is_ug, "Υπόγεια / Underground")}
        {_chk("conn_overhead", not is_ug, "Εναέρια / Overhead")}
        {_chk("ct_metering", eac.ct_metering_required, "Μέτρηση CT (>100A/ph)")}
        {_chk("multi_meter_bank", is_apt_bank, "Κεντρικό Ερμάριο Μετρητών Πολυκατοικίας (EAC-MB)")}
        {_chk(
            "substation_req",
            eac.substation_consultation_required,
            "Απαιτείται Υποσταθμός ΑΗΚ (Substation)",
        )}
      </td>
    </tr>
  </table>

  <h2>Γ. ΑΠΕ, ΗΛΕΚΤΡΟΚΙΝΗΣΗ &amp; ΕΙΔΙΚΕΣ ΕΓΚΑΤΑΣΤΑΣΕΙΣ / PV, BESS, EV &amp; SPECIAL LOADS</h2>
  <table class="grid4">
    <tr>
      <td class="lbl">Συστήματα / Systems Present</td>
      <td colspan="3">
        {_chk(
            "has_pv",
            has_pv,
            f"PV RES Own Consumption ({b.pv_capacity_kva:g} kVA)",
        )}
        {_chk("has_bess", has_bess, f"BESS ({design.residential_brief.battery_storage_kwh:g} kWh)")}
        {_chk("has_ev", has_ev, ev_lbl)}
        {_chk("has_lift", has_lift, "Ανελκυστήρας / Lift")}
        {_chk("has_fa", has_fa, "Πυρανίχνευση / Fire Alarm")}
        {_chk("has_em", has_em, "Φωτισμός Ασφαλείας / Emergency")}
      </td>
    </tr>
    <tr>
      <td class="lbl">Υποσταθμός ΜΤ/ΧΤ / MV-LV TX</td>
      <td>{_inp("mv_lv_tx", tx_txt)}</td>
      <td class="lbl">Ηλεκτροπαραγωγό Ζεύγος / Genset</td>
      <td>{_inp("genset_ats", gen_txt)}</td>
    </tr>
  </table>

  <h2>Δ. ΠΙΝΑΚΕΣ ΔΙΑΝΟΜΗΣ / DISTRIBUTION BOARD &amp; METER SUMMARY</h2>
  <table>
    <thead>
      <tr>
        <th>Board ID</th>
        <th>Floor</th>
        <th>EAC Meter</th>
        <th>Incoming Supply</th>
        <th>Enclosure Spec</th>
        <th class="ctr">Ways</th>
        <th class="ctr">Thermal (W)</th>
      </tr>
    </thead>
    <tbody>
      {board_rows}
    </tbody>
  </table>

  <h2>Ε. ΥΠΕΥΘΥΝΕΣ ΔΗΛΩΣΕΙΣ ΜΕΛΕΤΗΤΗ &amp; ΕΓΚΑΤΑΣΤΑΤΗ / LICENSED SIGN-OFF</h2>
  <div class="sig-grid">
    <div class="sig-box">
      <h3>Μελετητής Ηλεκτρολόγος Μηχανικός (ΕΤΕΚ / Η.Μ.Υ.)</h3>
      <table>
        <tr><td class="lbl">Ονοματεπώνυμο</td><td>{_inp(
            "designer_name", br.engineer_name if br else ""
        )}</td></tr>
        <tr><td class="lbl">Αρ. ΕΤΕΚ / Η.Μ.Υ.</td><td>{_inp(
            "designer_etek",
            " / ".join(
                p
                for p in (br.etek_reg_no if br else "", meta.designer_hmy_reg if meta else "")
                if p
            ),
        )}</td></tr>
        <tr><td class="lbl">Ημερομηνία / Υπογραφή</td><td>{_inp(
            "designer_date", meta.inspection_date if meta else ""
        )}</td></tr>
      </table>
    </div>
    <div class="sig-box">
      <h3>Αδειούχος Εγκαταστάτης (Η.Μ.Υ. · Ε-ΔΔ-514)</h3>
      <table>
        <tr><td class="lbl">Ονοματεπώνυμο</td><td>{_inp(
            "installer_name", meta.contractor_name if meta else ""
        )}</td></tr>
        <tr><td class="lbl">Αρ. Μητρώου Η.Μ.Υ.</td><td>{_inp(
            "installer_hmy", meta.contractor_hmy_reg if meta else ""
        )}</td></tr>
        <tr><td class="lbl">Ημερομηνία / Υπογραφή</td><td>{_inp("installer_date", "")}</td></tr>
      </table>
    </div>
  </div>
  <p class="note">
    Pre-flight engineering summary: {len(design.circuits)} circuits, {b.total_floor_area_m2:.1f} m²,
    {blockers} ETEK blocker(s). Final statutory responsibility rests with the signing licensed ETEK
    engineer and HMY-registered electrical contractor.
  </p>
</body>
</html>
"""


def render_hmy_58_18_1_acroform_html(result: Phase2DesignResult | ElectricalDesignResult) -> str:
    """Build fillable A4-landscape HMY 58.18-1 Commissioning Certificate & Site Test Schedule."""
    design = result.design if isinstance(result, Phase2DesignResult) else result
    b = design.building
    eac = design.eac_compliance
    meta = design.eac_metadata
    br = design.branding

    ze_val = (
        meta.measured_ra_ohm
        if (meta and meta.measured_ra_ohm is not None)
        else (meta.measured_ze_ohm if meta else None)
    )
    meas_ze = f"{ze_val:.2f}" if ze_val is not None else ""
    meas_ipf = ""
    meas_bond = (
        f"{meta.measured_main_bonding_ohm:.2f}"
        if (meta and meta.measured_main_bonding_ohm is not None)
        else ""
    )
    meas_rcd5 = (
        f"{meta.measured_rcd_5x_ms:.1f}" if (meta and meta.measured_rcd_5x_ms is not None) else ""
    )

    from cyelec.standards_loader import load_standards

    std_prof = load_standards().eac_rules.profiles.get(eac.eac_profile)
    excl_m = std_prof.bathroom_socket_exclusion_m if std_prof is not None else 3.0

    def _wiring_code(method: str, ins: str) -> str:
        if ins == "fp_cwz":
            return "F"
        if method == "D":
            return "H"
        if method in ("E", "F"):
            return "G"
        if method == "C":
            return "A"
        return "B"

    by_board: dict[str, list[SolvedCircuit]] = {}
    for c in design.circuits:
        by_board.setdefault(c.spec.board_id, []).append(c)

    sched_rows: list[str] = []
    for bid, board_ckts in by_board.items():
        sched_rows.append(
            f"<tr style='background:#edf2f7;'>"
            f"<td colspan='16'><strong>ΠΙΝΑΚΑΣ / BOARD: {esc(bid)}</strong> "
            f"({len(board_ckts)} circuits)</td></tr>"
        )
        for c in board_ckts:
            cid = c.spec.circuit_id
            way = c.board_way_ref or cid
            wcode = _wiring_code(c.spec.installation_method, c.spec.insulation_type)
            dev_str = f"{c.breaker_in_a}A {c.breaker_curve.value}"
            idn_str = (
                f"{c.spec.rcd_idn_ma}"
                if (c.spec.rcd_protected and c.spec.rcd_idn_ma is not None)
                else "—"
            )
            cbl_str = c.cable_spec_label or f"{c.cable_mm2:g}/{c.cpc_mm2:g} mm²"
            ring_ph = "r1/rn/r2" if c.spec.topology.value == "ring_final" else "N/A"
            sched_rows.append(
                f"<tr>"
                f"<td><strong>{esc(way)}</strong></td>"
                f"<td><strong>{esc(cid)}</strong> · {esc(c.spec.description[:38])}</td>"
                f"<td class='ctr'>{esc(wcode)}</td>"
                f"<td class='ctr'>{esc(c.phase.value)}</td>"
                f"<td>{esc(dev_str)}</td>"
                f"<td class='ctr'>{esc(idn_str)}</td>"
                f"<td>{esc(cbl_str)}</td>"
                f"<td class='num'>{c.spec.design_current_ib_a:.1f}</td>"
                f"<td class='num'>{c.voltage_drop_pct:.2f}%</td>"
                f"<td class='num'>{c.zs_max_ohm:.2f}</td>"
                f"<td>{_inp(f'ring_{cid}', '', placeholder=ring_ph)}</td>"
                f"<td>{_inp(f'r1r2_{cid}', '', placeholder=f'{c.r1_plus_r2_ohm:.2f}')}</td>"
                f"<td>{_inp(f'ir_{cid}', '', placeholder='>200')}</td>"
                f"<td>{_inp(f'zs_{cid}', '', placeholder=f'{c.zs_ohm:.2f}')}</td>"
                f"<td>{_inp(f'rcd1_{cid}', '', placeholder='<=200')}</td>"
                f"<td class='ctr'>{_inp(f'rcd5_{cid}', '', placeholder='<=40')} "
                f"<input type='checkbox' name='pol_{esc(cid)}' value='ok' /></td>"
                f"</tr>"
            )

    for brd in design.din_rail_boards:
        if brd.board_role not in ("secondary_pool", "secondary_ev"):
            continue
        sub_ways = [
            lr
            for lr in brd.door_legend
            if lr.circuit_id.startswith(("P", "EV")) and not lr.circuit_id.startswith(("Q-", "SPD"))
        ]
        if not sub_ways:
            continue
        sched_rows.append(
            f"<tr style='background:#edf2f7;'>"
            f"<td colspan='16'><strong>ΥΠΟΠΙΝΑΚΑΣ / SUB-BOARD: {esc(brd.board_id)}</strong> "
            f"({esc(brd.floor)} · {len(sub_ways)} sub-ways)</td></tr>"
        )
        for lr in sub_ways:
            wid = lr.circuit_id
            sched_rows.append(
                f"<tr>"
                f"<td><strong>{esc(wid)}</strong></td>"
                f"<td><strong>{esc(wid)}</strong> · {esc(lr.description[:38])}</td>"
                f"<td class='ctr'>B</td>"
                f"<td class='ctr'>{esc(lr.phase)}</td>"
                f"<td>{esc(lr.device_spec[:18])}</td>"
                f"<td class='ctr'>30</td>"
                f"<td>{esc(lr.cable_spec[:18])}</td>"
                f"<td class='num'>—</td>"
                f"<td class='num'>—</td>"
                f"<td class='num'>—</td>"
                f"<td>{_inp(f'ring_{brd.board_id}_{wid}', '', placeholder='N/A')}</td>"
                f"<td>{_inp(f'r1r2_{brd.board_id}_{wid}', '', placeholder='Ω')}</td>"
                f"<td>{_inp(f'ir_{brd.board_id}_{wid}', '', placeholder='>200')}</td>"
                f"<td>{_inp(f'zs_{brd.board_id}_{wid}', '', placeholder='Ω')}</td>"
                f"<td>{_inp(f'rcd1_{brd.board_id}_{wid}', '', placeholder='<=200')}</td>"
                f"<td class='ctr'>{_inp(f'rcd5_{brd.board_id}_{wid}', '', placeholder='<=40')} "
                f"<input type='checkbox' name='pol_{esc(brd.board_id)}_{esc(wid)}' value='ok' />"
                f"</td>"
                f"</tr>"
            )

    return f"""<!DOCTYPE html>
<html lang="el">
<head>
  <meta charset="utf-8" />
  <title>Η.Μ.Υ. 58.18-1 — {esc(b.project_name)}</title>
  <style>{_ACROFORM_BASE_CSS}{_HMY_LANDSCAPE_CSS}</style>
</head>
<body>
  <div class="hdr">
    <div class="hdr-top">
      <h1>ΠΙΣΤΟΠΟΙΗΤΙΚΟ ΚΑΤΑΛΛΗΛΟΤΗΤΑΣ &amp; ΕΛΕΓΧΟΥ ΗΛΕΚΤΡΙΚΗΣ ΕΓΚΑΤΑΣΤΑΣΗΣ — Η.Μ.Υ. 58.18-1</h1>
      <span class="code">Κ.Δ.Π. 168/2017 · FILLABLE ACROFORM</span>
    </div>
    <p class="sub">
      Republic of Cyprus · Department of Electromechanical Services (Η.Μ.Υ.) · Initial Verification
      &amp; Commissioning Test Schedule ({esc(design.provenance.eac_profile.value)})
    </p>
  </div>

  <h2>1. ΣΤΟΙΧΕΙΑ ΕΓΚΑΤΑΣΤΑΣΗΣ &amp; ΟΡΓΑΝΟΥ ΜΕΤΡΗΣΕΩΝ / INSTALLATION &amp; INSTRUMENT DATA</h2>
  <table class="grid6">
    <tr>
      <td class="lbl">Έργο / Premises</td>
      <td>{_inp("hmy_project", b.project_name)}</td>
      <td class="lbl">Ιδιοκτήτης / Owner</td>
      <td>{_inp("hmy_owner", meta.owner_name if meta else "")}</td>
      <td class="lbl">Αρ. Υποστατικού ΑΗΚ</td>
      <td>{_inp("hmy_eac_no", meta.eac_premises_no if meta else "")}</td>
    </tr>
    <tr>
      <td class="lbl">Παροχή / Supply</td>
      <td>{_inp(
          "hmy_supply",
          f"{eac.recommended_supply_tier} · {design.earthing_system.value}",
      )}</td>
      <td class="lbl">Μετρημένο Ze / Ra (Ω)</td>
      <td>{_inp("hmy_ze_ra", meas_ze, placeholder=f"Design {design.ze_or_ra_ohm:.2f} Ω")}</td>
      <td class="lbl">Μετρημένο Ipf (kA)</td>
      <td>{_inp(
          "hmy_ipf",
          meas_ipf,
          placeholder=f"Design {design.prospective_fault_current_ka:.1f} kA",
      )}</td>
    </tr>
    <tr>
      <td class="lbl">Κύρια Ισοδυναμική (Ω)</td>
      <td>{_inp("hmy_bonding", meas_bond, placeholder="<= 0.5 Ω")}</td>
      <td class="lbl">Κύριο RCD 5×IΔn (ms)</td>
      <td>{_inp("hmy_rcd5x", meas_rcd5, placeholder="<= 40 ms")}</td>
      <td class="lbl">Όργανο Ελέγχου / S/N</td>
      <td>{_inp("hmy_instrument", "", placeholder="Multifunction Tester Model & Cal. Date")}</td>
    </tr>
  </table>

  <h2>2. ΠΙΝΑΚΑΣ Β — ΟΠΤΙΚΟΣ ΕΛΕΓΧΟΣ BS 7671 PART 6 &amp; Κ.Δ.Π. 168/2017 /
    INSPECTION CHECKLIST</h2>
  <table>
    <tr>
      <td>
        {_chk("chk_polarity", False, "Ορθή Πολικότητα / Polarity Verified")}
        {_chk("chk_sec701", False, f"Ζώνες Λουτρού Τμ. 701 ({excl_m:g}m) / Wet Zones OK")}
        {_chk("chk_bonding", False, "Γείωση & Ισοδυναμικές (<=0.5Ω) / Earthing & Bonding OK")}
        {_chk("chk_rcd_sel", False, "Επιλεκτικότητα RCD / RCD Selectivity OK")}
        {_chk("chk_labels", False, "Σήμανση & Υπόμνημα Πινάκων / Door Legends OK")}
        {_chk("chk_firestop", False, "Πυροφραγές & Καλώδια CWZ / Fire Stopping OK")}
        {_chk("chk_spd", False, "Προστασία Υπερτάσεων SPD / Surge Protection OK")}
        {_chk("chk_ip_wet", False, "Βαθμός IP Λουτρών & Εξωτερικών / IP Ratings OK")}
        {_chk("chk_isolation", False, "Μέσα Απομόνωσης & Κλειδώματος / Isolators OK")}
        {_chk("chk_earth_elec", False, "Φρεάτιο & Ηλεκτρόδιο Γείωσης / Earth Electrode OK")}
      </td>
    </tr>
  </table>

  <h2>3. ΠΙΝΑΚΑΣ Α — ΜΕΤΡΗΣΕΙΣ ΚΥΚΛΩΜΑΤΩΝ / PER-CIRCUIT SITE TEST RESULTS (FILLABLE)</h2>
  <table class="sched">
    <thead>
      <tr>
        <th style="width:5%">Way</th>
        <th style="width:17%">Circuit ID &amp; Description</th>
        <th class="ctr" style="width:3%">WC</th>
        <th class="ctr" style="width:3%">Ph</th>
        <th style="width:7%">Device</th>
        <th class="ctr" style="width:4%">IΔn</th>
        <th style="width:10%">Cable</th>
        <th class="num" style="width:4%">Ib</th>
        <th class="num" style="width:4%">ΔV%</th>
        <th class="num" style="width:5%">Max Zs</th>
        <th style="width:6%">r1/rn/r2</th>
        <th style="width:6%">R1+R2</th>
        <th style="width:6%">IR (MΩ)</th>
        <th style="width:6%">Zs (Ω)</th>
        <th style="width:6%">RCD 1×</th>
        <th class="ctr" style="width:8%">5× / Pol✓</th>
      </tr>
    </thead>
    <tbody>
      {"".join(sched_rows)}
    </tbody>
  </table>

  <div class="sig-grid">
    <div class="sig-box">
      <h3>Υπεύθυνος Εγκαταστάτης (Η.Μ.Υ.) / Commissioning Installer</h3>
      <table>
        <tr><td class="lbl">Όνομα / Αρ. Η.Μ.Υ.</td><td>{_inp(
            "hmy_sig_installer",
            " / ".join(
                p
                for p in (
                    meta.contractor_name if meta else "",
                    meta.contractor_hmy_reg if meta else "",
                )
                if p
            ),
        )}</td></tr>
        <tr><td class="lbl">Ημερομηνία Ελέγχου</td><td>{_inp(
            "hmy_sig_date", meta.inspection_date if meta else ""
        )}</td></tr>
      </table>
    </div>
    <div class="sig-box">
      <h3>Επιβλέπων Μηχανικός (ΕΤΕΚ) / Supervising ETEK Engineer</h3>
      <table>
        <tr><td class="lbl">Όνομα / Αρ. ΕΤΕΚ</td><td>{_inp(
            "hmy_sig_etek",
            " / ".join(
                p
                for p in (br.engineer_name if br else "", br.etek_reg_no if br else "")
                if p
            ),
        )}</td></tr>
        <tr><td class="lbl">Επιθεωρητής ΑΗΚ / EAC</td><td>{_inp("hmy_eac_inspector", "")}</td></tr>
      </table>
    </div>
  </div>
</body>
</html>
"""


def _render_html_to_acroform_pdf_bytes(html_str: str) -> bytes | None:
    """Compile HTML containing form controls into a genuine PDF AcroForm via WeasyPrint."""
    if not is_weasyprint_available():
        return None
    try:
        import weasyprint

        fetcher = _build_safe_weasyprint_url_fetcher()
        doc: Any = weasyprint.HTML(string=html_str, url_fetcher=fetcher)
        pdf_bytes: bytes = doc.write_pdf(
            pdf_forms=True,
            font_config=get_weasyprint_font_config(),
        )
        return pdf_bytes
    except Exception:
        _logger.warning("Failed to generate fillable AcroForm PDF via WeasyPrint.", exc_info=True)
        return None


def generate_eac_edd516_fillable_pdf_bytes(
    result: Phase2DesignResult | ElectricalDesignResult,
) -> bytes | None:
    """Return fillable AcroForm PDF bytes for EAC Form Ε-ΔΔ-516 / Ε-ΔΔ-707."""
    return _render_html_to_acroform_pdf_bytes(render_eac_edd516_acroform_html(result))


def generate_hmy_58_18_1_fillable_pdf_bytes(
    result: Phase2DesignResult | ElectricalDesignResult,
) -> bytes | None:
    """Return fillable AcroForm PDF bytes for HMY 58.18-1 Commissioning Certificate."""
    return _render_html_to_acroform_pdf_bytes(render_hmy_58_18_1_acroform_html(result))


def export_eac_acroform_pdfs(
    result: Phase2DesignResult | ElectricalDesignResult,
    out_dir: Path,
) -> dict[str, Path]:
    """Write fillable EAC Ε-ΔΔ-516/707 and Η.Μ.Υ. 58.18-1 AcroForm PDFs into ``out_dir``."""
    out_dir.mkdir(parents=True, exist_ok=True)
    outputs: dict[str, Path] = {}

    eac_bytes = generate_eac_edd516_fillable_pdf_bytes(result)
    if eac_bytes:
        p_eac = out_dir / "EAC_Form_EDD516_EDD707_Fillable.pdf"
        p_eac.write_bytes(eac_bytes)
        outputs["eac_form_edd516_fillable_pdf"] = p_eac

    hmy_bytes = generate_hmy_58_18_1_fillable_pdf_bytes(result)
    if hmy_bytes:
        p_hmy = out_dir / "HMY_58_18_1_Certificate_Fillable.pdf"
        p_hmy.write_bytes(hmy_bytes)
        outputs["hmy_58_18_1_fillable_pdf"] = p_hmy

    return outputs
