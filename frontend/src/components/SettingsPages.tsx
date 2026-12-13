import type { I18nDict } from '../i18n'
import type { EngineeringFormState, WorkbenchTabId } from '../types/cyelec'
import { InfoBadge, RichTooltip } from './RichTooltip'

interface SharedSettingsProps {
  dict: I18nDict
  uiLang: 'en' | 'el'
  form: EngineeringFormState
  buildingType?: string
  isDirty: boolean
  awaitingUploadGenerate?: boolean
  primaryActionLabel?: string
  primaryDisabled?: boolean
  onChange: <K extends keyof EngineeringFormState>(key: K, value: EngineeringFormState[K]) => void
  onApply: () => void
  onNavigate: (tab: WorkbenchTabId) => void
}

const COMMERCIAL_BUILDING_TYPES = new Set(['office', 'shop', 'workshop', 'industrial'])

/* ============================================================================
   PAGE 1B — SUPPLY & REGULATORY STANDARDS
   ============================================================================ */

export function SupplyStandardsPage({
  dict,
  uiLang,
  form,
  buildingType,
  isDirty,
  awaitingUploadGenerate = false,
  primaryActionLabel,
  primaryDisabled = false,
  onChange,
  onApply,
  onNavigate,
}: SharedSettingsProps) {
  const isEl = uiLang === 'el'
  const autoResolvesCommercial = Boolean(buildingType && COMMERCIAL_BUILDING_TYPES.has(buildingType))

  return (
    <div className="settings-page" id="supplyStandardsPage">
      <div className="page-hdr-card">
        <div>
          <div className="page-step-kicker">
            {isEl ? 'ΒΗΜΑ 1Β ΑΠΟ 4 · ΠΑΡΟΧΗ & ΚΑΝΟΝΙΣΜΟΙ' : 'STEP 1B OF 4 · SUPPLY & STANDARDS'}
          </div>
          <h2>{isEl ? 'Παροχή ΑΗΚ, Γείωση & Κανονιστικό Προφίλ' : 'EAC Supply, Earthing & Regulatory Profile'}</h2>
          <p>
            {isEl
              ? 'Ορίστε το νομικό πλαίσιο BS 7671 / ΑΗΚ, το σύστημα γείωσης, την ισχύ Φ/Β και τις περιβαλλοντικές συνθήκες. Κάθε ρύθμιση ενημερώνει τους υπολογισμούς καλωδίων, προστασιών και πτώσης τάσης.'
              : 'Configure the governing BS 7671 / Cyprus EAC edition, earthing topology, Solar PV export capacity, and ambient derating factors. Every choice updates cable sizing, protection, and compliance checks.'}
          </p>
        </div>
        <div className="page-hdr-actions">
          {(isDirty || awaitingUploadGenerate) && (
            <button
              type="button"
              className="btn btn-primary btn-sm"
              disabled={primaryDisabled}
              onClick={onApply}
            >
              {awaitingUploadGenerate
                ? `⚡ ${primaryActionLabel || dict.generatePlansBtn}`
                : `✓ ${dict.runSolveBtn}`}
            </button>
          )}
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={() => onNavigate('systems')}
          >
            {isEl ? 'Επόμενο: Συστήματα Κτιρίου →' : 'Next: Building Systems →'}
          </button>
        </div>
      </div>

      <div className="settings-cards-grid">
        {/* Card 1: Regulatory Profile & Earthing */}
        <section className="settings-card">
          <div className="settings-card-hdr">
            <h3>{isEl ? '1. Κανονιστικό Προφίλ & Γείωση' : '1. Regulatory Profile & Earthing'}</h3>
            <span className="settings-card-tag mono">BS 7671 · Κ.Δ.Π. 168/2017</span>
          </div>

          <div className="setting-field">
            <label className="field-label field-label-info" htmlFor="eacProfileSel">
              <span>{dict.eacProfileLabel}</span>
              <InfoBadge
                title={isEl ? 'Κανονιστικό Προφίλ ΑΗΚ' : 'Statutory Cyprus EAC Profile'}
                badge="Sec 701"
                description={
                  isEl
                    ? 'Η 17η Έκδοση (Κ.Δ.Π. 168/2017) είναι η υποχρεωτική νομοθεσία της ΑΗΚ Κύπρου με ζώνη αποκλεισμού ρευματοδοτών 3.0 m από λουτρό/ντους. Η 18η Έκδοση (2.5 m) είναι προαιρετική.'
                    : 'BS 7671 17th Ed.+A3 (KDP 168/2017) is statutory in Cyprus with the 3.0 m bathroom socket exclusion zone. 18th Ed.+A2 (2.5 m) is opt-in for private/UK specs.'
                }
                impact={
                  isEl
                    ? 'Αλλάζει τη ζώνη αποκλεισμού 701 στην κάτοψη, τον χάρακα μέτρησης και τις σημειώσεις σχεδίων.'
                    : 'Updates Section 701 exclusion zones on drawings, ruler thresholds, and compliance notes.'
                }
              />
            </label>
            <select
              id="eacProfileSel"
              className="select"
              value={form.eacProfile}
              onChange={(e) =>
                onChange('eacProfile', e.target.value as EngineeringFormState['eacProfile'])
              }
            >
              <option value="cyprus_eac_17th_a3">{dict.profile17}</option>
              <option value="cyprus_eac_18th_a2">{dict.profile18}</option>
            </select>
            <span className="field-help">
              {isEl
                ? 'Προεπιλογή Κύπρου: 17η Έκδ. (ζώνη 3.0 m λουτρού) για επίσημη υποβολή ΑΗΚ.'
                : 'Cyprus statutory default: 17th Ed. (3.0 m bath exclusion) for official EAC applications.'}
            </span>
          </div>

          <div className="setting-field">
            <label className="field-label field-label-info" htmlFor="earthingSel">
              <span>{dict.earthingLabel}</span>
              <InfoBadge
                title={isEl ? 'Σύστημα Γείωσης Εγκατάστασης' : 'Installation Earthing Topology'}
                badge="BS 7671 Part 4"
                description={
                  isEl
                    ? 'TT: Τυπικό δίκτυο ΑΗΚ Κύπρου με ιδιόκτητο φρεάτιο γείωσης (Ra×IΔn ≤ 50 V, ΔΔΕ 30mA + 100mA Τύπου S). TN-S: Μόνο για κτίρια με ιδιόκτητο υποσταθμό ΑΗΚ.'
                    : 'TT is standard for Cyprus EAC public network (own earth rod, Ra×IΔn ≤ 50 V, 30 mA final RCDs + 100 mA Type S). TN-S applies to buildings with a dedicated EAC substation.'
                }
                impact={
                  isEl
                    ? 'Επηρεάζει τον έλεγχο Zs / τάσης επαφής Vt και τη διαμόρφωση του κεντρικού πίνακα.'
                    : 'Changes earth-fault verification (Vt vs Zs), main Type S RCD selection, and E-104 earthing plan.'
                }
              />
            </label>
            <select
              id="earthingSel"
              className="select"
              value={form.earthingSystem}
              onChange={(e) =>
                onChange('earthingSystem', e.target.value as EngineeringFormState['earthingSystem'])
              }
            >
              <option value="TT">{dict.earthingTT}</option>
              <option value="TN-S">{dict.earthingTNS}</option>
              <option value="TN-C-S">{dict.earthingTNCS}</option>
            </select>
            <span className="field-help">
              {isEl
                ? 'Χρησιμοποιήστε TT εκτός αν το έργο διαθέτει ιδιόκτητο υποσταθμό ΜΤ/ΧΤ.'
                : 'Keep TT for standard Cyprus EAC supplies; switch to TN-S only for private substations.'}
            </span>
          </div>
        </section>

        {/* Card 2: Capacity, Solar PV & Language */}
        <section className="settings-card">
          <div className="settings-card-hdr">
            <h3>{isEl ? '2. Ισχύς Παροχής, Φ/Β & Γλώσσα Τευχών' : '2. Supply Capacity, Solar PV & Language'}</h3>
            <span className="settings-card-tag mono">EAC 2026</span>
          </div>

          <div className="row2">
            <div className="setting-field">
              <label className="field-label field-label-info" htmlFor="pvKvaInput">
                <span>{dict.pvLabel}</span>
                <InfoBadge
                  title={isEl ? 'Φωτοβολταϊκά / ΑΠΕ (kVA)' : 'Solar PV / RES Capacity (kVA)'}
                  badge="BS 7671 Sec 712"
                  description={
                    isEl
                      ? 'Ονομαστική ισχύς αντιστροφέα Φ/Β. Πάνω από 5 kVA απαιτείται υποχρεωτικά τριφασική παροχή ΑΗΚ και διακόπτης απομόνωσης AC.'
                      : 'Inverter AC rating. Above 5 kVA triggers mandatory Cyprus EAC 3-phase supply, AC rotary isolator, and dedicated Type A/B RCBO.'
                  }
                  impact={
                    isEl
                      ? 'Προσθέτει κύκλωμα Φ/Β, εξοπλισμό προστασίας στο SLD & γραμμές BOQ.'
                      : 'Adds PV AC feeder circuit, SLD branch, isolator symbol & BOQ items.'
                  }
                />
              </label>
              <input
                id="pvKvaInput"
                className="input mono"
                type="number"
                step="0.5"
                min="0"
                value={form.pvKva}
                onChange={(e) => onChange('pvKva', e.target.value)}
              />
            </div>

            <div className="setting-field">
              <label className="field-label field-label-info" htmlFor="reportLangSel">
                <span>{dict.reportLangLabel}</span>
                <InfoBadge
                  title={isEl ? 'Γλώσσα Σχεδίων & Αναφορών' : 'Drawing & Report Output Language'}
                  badge="EN / ΕΛ"
                  description={
                    isEl
                      ? 'Επιλέγει τη γλώσσα των υπομνημάτων σχεδίων E-100..E-301, του BOQ Excel και του τεύχους υπολογισμών.'
                      : 'Controls title blocks, legends, circuit descriptions, Excel BOQ, and PDF reports inside your export pack.'
                  }
                />
              </label>
              <select
                id="reportLangSel"
                className="select"
                value={form.reportLanguage}
                onChange={(e) =>
                  onChange('reportLanguage', e.target.value as EngineeringFormState['reportLanguage'])
                }
              >
                <option value="en">{isEl ? 'Αγγλικά (EN)' : 'English (EN)'}</option>
                <option value="el">{isEl ? 'Ελληνικά (ΕΛ)' : 'Ελληνικά (EL)'}</option>
                <option value="bilingual">{isEl ? 'Δίγλωσσα (EN + ΕΛ)' : 'Bilingual (EN+EL)'}</option>
              </select>
            </div>
          </div>

          <div className="setting-field">
            <label className="field-label field-label-info" htmlFor="supplyHeadroomSel">
              <span>{dict.headroomLabel}</span>
              <InfoBadge
                title={isEl ? 'Περιθώριο Εφεδρείας Παροχής' : 'EAC Supply Headroom Reserve'}
                badge={isEl ? 'Διαστασιολ.' : 'Sizing'}
                description={
                  isEl
                    ? 'Προσθέτει επιθυμητό περιθώριο μελλοντικής επέκτασης (π.χ. μελλοντικός φορτιστής EV ή αντλία θερμότητας) πριν επιλεγεί η βαθμίδα παροχής ΑΗΚ (3×40A / 3×60A / 3×80A / 3×100A).'
                    : 'Applies a spare capacity margin before selecting the recommended Cyprus EAC supply tier (3×40A, 3×60A, 3×80A, 3×100A, or CT).'
                }
                impact={
                  isEl
                    ? 'Αναβαθμίζει εγκαίρως τον γενικό διακόπτη και το παροχικό καλώδιο.'
                    : 'Proactively steps up main incomer breaker & feeder cable when near tier limits.'
                }
              />
            </label>
            <select
              id="supplyHeadroomSel"
              className="select"
              value={form.supplyHeadroomPct}
              onChange={(e) => onChange('supplyHeadroomPct', e.target.value)}
            >
              <option value="0">{isEl ? 'Τυπική (0% εφεδρεία)' : 'Standard (0% reserve)'}</option>
              <option value="15">
                {isEl ? 'Συνιστώμενη (+15% επέκταση)' : 'Recommended (+15% expansion)'}
              </option>
              <option value="25">
                {isEl ? 'Υψηλή / Μελλοντικό EV+Φ/Β (+25%)' : 'Luxury / Future EV+PV (+25%)'}
              </option>
            </select>
          </div>

          <div className="row2">
            <div className="setting-field">
              <label className="field-label field-label-info" htmlFor="paperSizeSel">
                <span>{isEl ? 'Μέγεθος Χαρτιού Εκτύπωσης' : 'Print Paper Size (ISO 216)'}</span>
                <InfoBadge
                  title={
                    isEl
                      ? 'Διαστάσεις Χαρτιού Εκτύπωσης (BS EN ISO 216 / ISO 5457)'
                      : 'Print Sheet Dimensions (BS EN ISO 216 / ISO 5457)'
                  }
                  badge="ISO A3 / A2 / A1"
                  description={
                    isEl
                      ? 'Ορίζει τις ακριβείς διαστάσεις εκτύπωσης για όλα τα PDF & AutoCAD DXF σχέδια (E-100..E-301) με περιθώριο αρχειοθέτησης 20 mm αριστερά, γραφική κλίμακα και πινακίδα ΕΤΕΚ.'
                      : 'Sets exact physical paper dimensions for all PDF & AutoCAD DXF drawings (E-100..E-301) with 20 mm left filing margin, metric scale bar, and ETEK title block.'
                  }
                  impact={
                    isEl
                      ? 'Προεπιλογή: ISO A3 (420×297 mm) σε 1:50 ή 1:100 · αυτόματη αναβάθμιση σε A2/A1 για μεγάλα κτίρια.'
                      : 'Default: ISO A3 (420×297 mm) at 1:50 or 1:100 · auto-upgrades to A2/A1 for large buildings.'
                  }
                />
              </label>
              <select
                id="paperSizeSel"
                className="select"
                value={form.paperSize}
                onChange={(e) =>
                  onChange('paperSize', e.target.value as EngineeringFormState['paperSize'])
                }
              >
                <option value="auto">
                  {isEl
                    ? 'Αυτόματο (A3 προεπιλογή · A2/A1 αν χρειάζεται)'
                    : 'Auto (A3 default · A2/A1 when needed)'}
                </option>
                <option value="A3">
                  {isEl ? 'ISO A3 Οριζόντιο (420 × 297 mm)' : 'ISO A3 Landscape (420 × 297 mm)'}
                </option>
                <option value="A2">
                  {isEl ? 'ISO A2 Οριζόντιο (594 × 420 mm)' : 'ISO A2 Landscape (594 × 420 mm)'}
                </option>
                <option value="A1">
                  {isEl ? 'ISO A1 Οριζόντιο (841 × 594 mm)' : 'ISO A1 Landscape (841 × 594 mm)'}
                </option>
              </select>
            </div>

            <div className="setting-field">
              <label className="field-label field-label-info" htmlFor="drawingScaleSel">
                <span>{isEl ? 'Μετρική Κλίμακα Εκτύπωσης' : 'Metric Drawing Scale'}</span>
                <InfoBadge
                  title={
                    isEl
                      ? 'Ακριβής Μετρική Κλίμακα Εκτύπωσης (1:50 / 1:100)'
                      : 'Exact True Metric Print Scale (1:50 / 1:100)'
                  }
                  badge="1:50 · 1:100"
                  description={
                    isEl
                      ? 'Όλες οι κατόψεις εκτυπώνονται σε ακριβή μετρική κλίμακα ώστε να μετρώνται απευθείας στο χαρτί με κλιμακόμετρο (20 mm = 1 m στην 1:50, 10 mm = 1 m στην 1:100).'
                      : 'All floorplans plot at exact true metric scale for direct scale-ruler measurement on paper (20 mm = 1 m at 1:50, 10 mm = 1 m at 1:100).'
                  }
                  impact={
                    isEl
                      ? 'Κλειδώνει την κλίμακα 1:50, 1:100 ή 1:200 σε PDF, SVG και AutoCAD Paper Space.'
                      : 'Locks 1:50, 1:100, or 1:200 across PDF sheets, SVG viewports, and AutoCAD Paper Space.'
                  }
                />
              </label>
              <select
                id="drawingScaleSel"
                className="select"
                value={form.drawingScale}
                onChange={(e) =>
                  onChange('drawingScale', e.target.value as EngineeringFormState['drawingScale'])
                }
              >
                <option value="auto">
                  {isEl ? 'Αυτόματη (1:50 προεπιλογή · 1:100)' : 'Auto (1:50 preferred · 1:100)'}
                </option>
                <option value="1:50">
                  {isEl ? '1:50 (Κατοικίες / Λεπτομερής κάτοψη)' : '1:50 (Residential / Detailed plan)'}
                </option>
                <option value="1:100">
                  {isEl ? '1:100 (Μεγάλοι όροφοι / Εμπορικά)' : '1:100 (Large floors / Commercial)'}
                </option>
                <option value="1:200">
                  {isEl ? '1:200 (Πολύ μεγάλα κτίρια / Γενική)' : '1:200 (Very large buildings / Overall)'}
                </option>
              </select>
            </div>
          </div>
        </section>

        {/* Card 3: Advanced BS 7671 Engineering Overrides */}
        <section className="settings-card settings-card-full">
          <div className="settings-card-hdr">
            <h3>{dict.advOverridesHdr}</h3>
            <span className="settings-card-tag mono">
              {isEl ? 'Πίν. 4B1 · 4C1 · Καν. 536' : 'Table 4B1 · 4C1 · Reg 536'}
            </span>
          </div>

          <div className="row2">
            <div className="setting-field">
              <label className="field-label field-label-info" htmlFor="zeInput">
                <span>{dict.zeLabel}</span>
                <InfoBadge
                  title={isEl ? 'Αντίσταση Γείωσης Ra / Ze' : 'External Loop Impedance Ze / Ra'}
                  badge="Ω"
                  description={
                    isEl
                      ? 'Αφήστε κενό για αυτόματες τιμές Κύπρου (TT: Ra = 80 Ω, TN-S: Ze = 0.8 Ω) ή εισάγετε μετρημένη τιμή πεδίου.'
                      : 'Leave blank for Cyprus defaults (TT Ra = 80 Ω, TN-S Ze = 0.8 Ω) or enter a measured site value.'
                  }
                />
              </label>
              <input
                id="zeInput"
                className="input mono"
                placeholder="TT=80, TN-S=0.8"
                value={form.zeOhm}
                onChange={(e) => onChange('zeOhm', e.target.value)}
              />
            </div>

            <div className="setting-field">
              <label className="field-label field-label-info" htmlFor="ambInput">
                <span>{dict.ambLabel}</span>
                <InfoBadge
                  title={isEl ? 'Θερμοκρασία Περιβάλλοντος (Ca)' : 'Ambient Temperature Derating (Ca)'}
                  badge={isEl ? 'Πίν. 4B1' : 'Table 4B1'}
                  description={
                    isEl
                      ? 'Προεπιλογή Κύπρου: 40°C εσωτερικά (Ca = 0.87 PVC) και 45°C δώμα/εξωτερικά. Προσαρμόστε για ειδικούς μηχανολογικούς χώρους.'
                      : 'Cyprus default uses 40°C indoor (Ca = 0.87 for 70°C PVC) and 45°C roof/outdoor. Override for plant rooms or extreme temperatures.'
                  }
                />
              </label>
              <input
                id="ambInput"
                className="input mono"
                placeholder="40°C / 45°C"
                value={form.ambientC}
                onChange={(e) => onChange('ambientC', e.target.value)}
              />
            </div>
          </div>

          <div className="setting-field">
            <label className="field-label field-label-info" htmlFor="containmentGroupingSel">
              <span>{dict.containmentGroupingLabel}</span>
              <InfoBadge
                title={isEl ? 'Κύρια Όδευση & Ομαδοποίηση Cg (Πίν. 4C1)' : 'Main Containment & Grouping (BS 7671 Table 4C1)'}
                badge={isEl ? 'Πίν. 4C1' : 'Table 4C1'}
                description={
                  isEl
                    ? 'Καθορίζει τον τρόπο όδευσης των κύριων κυκλωμάτων και τον αντίστοιχο συντελεστή ομαδοποίησης Cg κατά BS 7671 Πίνακα 4C1. Στη λειτουργία «Αυτόματα», οι κατοικίες χρησιμοποιούν ξεχωριστές εντοιχισμένες σωλήνες PVC (Cg = 1.00) και τα εμπορικά/γραφεία διάτρητη σχάρα καλωδίων (Περίπτ. 4, Μέθοδος E, Cg = 0.72–0.88). Μεμονωμένα κυκλώματα μπορούν πάντα να ρυθμιστούν στον Επιθεωρητή.'
                    : 'Sets the main corridor containment arrangement and corresponding BS 7671 Table 4C1 grouping factor Cg. In Auto mode, residential buildings use separate recessed Cyprus masonry PVC conduits (Cg = 1.00) while commercial offices/shops default to single-layer perforated cable tray (Item 4, Method E, Cg = 0.72–0.88). Individual circuits can still override grouping in the Circuit Inspector.'
                }
                impact={
                  isEl
                    ? 'Προσαρμόζει Cg, Μέθοδο Εγκατάστασης (B/E), διατομές καλωδίων και σχάρες/κανάλια στο BOQ.'
                    : 'Updates Table 4C1 Cg derating, installation method (B/E), cable sizing, and BOQ containment.'
                }
              />
            </label>
            <select
              id="containmentGroupingSel"
              className="select"
              value={form.containmentGroupingMode}
              onChange={(e) =>
                onChange(
                  'containmentGroupingMode',
                  e.target.value as EngineeringFormState['containmentGroupingMode'],
                )
              }
            >
              <option value="auto">
                {isEl
                  ? 'Αυτόματα ανά Τύπο Κτιρίου (Κατοικίες: PVC Cg=1.00 · Εμπορικά: Σχάρα Περίπτ. 4)'
                  : 'Auto by Building Type (Residential: Separate PVC Cg=1.00 · Commercial: Perforated Tray Item 4)'}
              </option>
              <option value="separate_conduits">
                {isEl
                  ? 'Ξεχωριστές Χωνευτές Σωλήνες PVC (Μέθοδος B · απόσταση ≥ 2×D · Cg = 1.00)'
                  : 'Separate Recessed PVC Conduits (Method B · ≥ 2×D spacing · Cg = 1.00)'}
              </option>
              <option value="perforated_tray">
                {isEl
                  ? 'Διάτρητη Σχάρα Καλωδίων — Μονή Στρώση (Πίν. 4C1 Περίπτ. 4 · Μέθοδος E · Cg = 0.72–0.88)'
                  : 'Perforated Cable Tray — Single Layer (Table 4C1 Item 4 · Method E · Cg = 0.72–0.88)'}
              </option>
              <option value="enclosed_trunking">
                {isEl
                  ? 'Κλειστό Κανάλι / Ομαδοποιημένοι Σωλήνες (Πίν. 4C1 Περίπτ. 1 · Μέθοδος B · Cg = 0.57–0.80)'
                  : 'Enclosed Trunking / Bundled Conduit (Table 4C1 Item 1 · Method B · Cg = 0.57–0.80)'}
              </option>
            </select>
            {form.containmentGroupingMode === 'auto' && buildingType && (
              <div className="field-hint" id="containmentAutoResolvedHint" style={{ marginTop: 4, fontSize: '11.5px', color: 'var(--text-muted, #475569)' }}>
                {autoResolvesCommercial
                  ? isEl
                    ? 'Ενεργή προεπιλογή για εμπορικό κτίριο: Διάτρητη Σχάρα Καλωδίων (Πίν. 4C1 Περίπτ. 4 · Μέθοδος E · Cg ≥ 0.72).'
                    : 'Active default for commercial building: Perforated Cable Tray (Table 4C1 Item 4 · Method E · Cg ≥ 0.72).'
                  : isEl
                    ? 'Ενεργή προεπιλογή για κατοικία: Ξεχωριστές Χωνευτές Σωλήνες PVC στην τοιχοποιία (Μέθοδος B · Cg = 1.00).'
                    : 'Active default for residential building: Separate Recessed Masonry PVC Conduits (Method B · Cg = 1.00).'}
              </div>
            )}
          </div>

          <div className="settings-toggle-row">
            <RichTooltip
              title={isEl ? 'Γενικός Επιλεκτικός ΔΔΕ 100 mA Τύπου S' : '100 mA Type S Time-Delayed Main TT RCD'}
              badge={isEl ? 'Καν. 536.4' : 'Reg 536.4'}
              description={
                isEl
                  ? 'Παρέχει επιλεκτική (χρονοκαθυστερημένη) προστασία διαρροής στην είσοδο πινάκων TT, αποτρέποντας την ταυτόχρονη απόζευξη με τους τελικούς ΔΔΕ/RCBO 30 mA.'
                  : 'Provides upstream selective (time-delayed) earth-fault protection on TT installations so downstream 30 mA final RCBOs trip first.'
              }
            >
              <label className="toggle-card">
                <input
                  id="ttMainRcdChk"
                  type="checkbox"
                  checked={form.includeTtMainRcdS}
                  onChange={(e) => onChange('includeTtMainRcdS', e.target.checked)}
                />
                <div>
                  <strong>{dict.ttMainRcdLabel}</strong>
                  <span>
                    {isEl
                      ? 'Συνιστάται για πλήρη επιλεκτικότητα I-t σε εγκαταστάσεις TT.'
                      : 'Recommended for full upstream/downstream selectivity on Cyprus TT grids.'}
                  </span>
                </div>
              </label>
            </RichTooltip>
          </div>

          {form.includeTtMainRcdS && form.earthingSystem === 'TT' && (
            <div className="field-row" style={{ marginTop: 8 }}>
              <label htmlFor="ttMainRcdMaSel">
                {isEl ? 'Ευαισθησία Γενικού ΔΔΕ Τύπου S (mA)' : 'Main Type S TT RCD Rating (IΔn)'}
              </label>
              <select
                id="ttMainRcdMaSel"
                className="select"
                value={String(form.ttMainRcdMa)}
                onChange={(e) =>
                  onChange('ttMainRcdMa', (Number(e.target.value) === 300 ? 300 : 100) as 100 | 300)
                }
              >
                <option value="100">
                  {isEl
                    ? '100 mA Τύπου S (Προεπιλογή Κύπρου · Ra ≤ 500 Ω)'
                    : '100 mA Type S (Standard Cyprus · Ra ≤ 500 Ω)'}
                </option>
                <option value="300">
                  {isEl
                    ? '300 mA Τύπου S (Υψηλή αντοχή διαρροής / Μεγάλοι πίνακες · Ra ≤ 166 Ω)'
                    : '300 mA Type S (High leakage immunity / Large boards · Ra ≤ 166 Ω)'}
                </option>
              </select>
            </div>
          )}

          <div className="field-row" style={{ marginTop: 10 }}>
            <label htmlFor="circuitTagStyleSel">
              {isEl ? 'Σήμανση Κυκλωμάτων (Σχέδια & SLD)' : 'Circuit Tagging Style (Plans & SLD)'}
            </label>
            <select
              id="circuitTagStyleSel"
              className="select"
              value={form.circuitTagStyle}
              onChange={(e) =>
                onChange(
                  'circuitTagStyle',
                  e.target.value as EngineeringFormState['circuitTagStyle'],
                )
              }
            >
              <option value="cyprus_lsp">
                {isEl
                  ? 'Πρότυπο Κύπρου L / S / P (L1, S1, P1/COOKER, P2/AC, P4/WH…)'
                  : 'Cyprus Functional L / S / P (L1, S1, P1/COOKER, P2/AC, P4/WH…)'}
              </option>
              <option value="sequential">
                {isEl
                  ? 'Αύξουσα Αρίθμηση (C1, C2, C3…)'
                  : 'Sequential Numbering (C1, C2, C3…)'}
              </option>
            </select>
          </div>

          <div className="field-row" style={{ marginTop: 10 }}>
            <label htmlFor="conduitDraftingStyleSel">
              {isEl ? 'Στυλ Σχεδίασης Ισχύος E-102 (Έγχρωμο)' : 'Power Plan E-102 Drafting Style (Full Colour)'}
            </label>
            <select
              id="conduitDraftingStyleSel"
              className="select"
              value={form.conduitDraftingStyle}
              onChange={(e) =>
                onChange(
                  'conduitDraftingStyle',
                  e.target.value as EngineeringFormState['conduitDraftingStyle'],
                )
              }
            >
              <option value="cyprus_clean">
                {isEl
                  ? 'Καθαρό Κυπριακό (Έγχρωμο · απευθείας ετικέτες S1/P-κωδικοί & τόξα κουζίνας)'
                  : 'Cyprus Clean Tags (Full Colour · direct S1/P-codes & kitchen DP arcs)'}
              </option>
              <option value="homerun_arcs">
                {isEl
                  ? 'Τόξα & Βέλη Προς Πίνακα (Home-Run)'
                  : 'Home-Run Arrows & Loop Arcs'}
              </option>
              <option value="full_routed">
                {isEl
                  ? 'Πλήρης Δρομολόγηση Σωληνώσεων'
                  : 'Full Routed Perimeter Conduits'}
              </option>
            </select>
          </div>

          <div className="field-row" style={{ marginTop: 10 }}>
            <label htmlFor="cpcSizingModeSel">
              {isEl ? 'Διατομή Αγωγού Γείωσης CPC (BS 7671 Καν. 543)' : 'CPC Earthing Conductor Sizing (BS 7671 Reg 543)'}
            </label>
            <select
              id="cpcSizingModeSel"
              className="select"
              value={form.cpcSizingMode}
              onChange={(e) =>
                onChange(
                  'cpcSizingMode',
                  e.target.value as EngineeringFormState['cpcSizingMode'],
                )
              }
            >
              <option value="standard">
                {isEl
                  ? 'Τυπική Ίση Διατομή Πίν. 54.7 (2.5/2.5 · 6/6 · 10/10 mm²)'
                  : 'Standard Table 54.7 Full Size (2.5/2.5 · 6/6 · 10/10 mm²)'}
              </option>
              <option value="cyprus_reduced">
                {isEl
                  ? 'Μειωμένος CPC Κύπρου (αδιαβατικά ελεγμένος: 2.5/1.5 · 6/2.5 · 10/4 mm²)'
                  : 'Cyprus Reduced H07V-U (adiabatic/Zs verified: 2.5/1.5 · 6/2.5 · 10/4 mm²)'}
              </option>
            </select>
          </div>
        </section>
      </div>

      <div className="page-flow-footer">
        <button type="button" className="btn btn-secondary btn-sm" onClick={() => onNavigate('setup')}>
          ← {isEl ? 'Αρχεία & Κατόψεις' : 'Back: Files & Plans'}
        </button>
        <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
          <button
            type="button"
            className="btn btn-primary btn-sm"
            disabled={primaryDisabled}
            onClick={onApply}
          >
            {awaitingUploadGenerate
              ? `⚡ ${primaryActionLabel || dict.generatePlansBtn} →`
              : `✓ ${dict.runSolveBtn}`}
          </button>
          <button type="button" className="btn btn-accent btn-sm" onClick={() => onNavigate('systems')}>
            {isEl ? 'Επόμενο: Συστήματα Κτιρίου →' : 'Next: Building Systems →'}
          </button>
        </div>
      </div>
    </div>
  )
}

/* ============================================================================
   PAGE 1C — BUILDING SYSTEMS & BOARD ARCHITECTURE
   ============================================================================ */

export function BuildingSystemsPage({
  dict,
  uiLang,
  form,
  isDirty,
  awaitingUploadGenerate = false,
  primaryActionLabel,
  primaryDisabled = false,
  onChange,
  onApply,
  onNavigate,
}: SharedSettingsProps) {
  const isEl = uiLang === 'el'

  const systemToggles: Array<{
    id: string
    key: keyof EngineeringFormState
    titleEn: string
    titleEl: string
    descEn: string
    descEl: string
    stdEn: string
    stdEl: string
    impactEn: string
    impactEl: string
  }> = [
    {
      id: 'briefEpsBackup',
      key: 'includeEpsBackup',
      titleEn: 'EPS Emergency Backup DB',
      titleEl: 'Υποπίνακας Εφεδρείας EPS',
      descEn: 'Dedicated backup rail for fridge, Wi-Fi & essential lighting during grid outages.',
      descEl: 'Ξεχωριστή γραμμή εφεδρείας από συσσωρευτή BESS σε διακοπή ρεύματος ΑΗΚ.',
      stdEn: 'BS 7671 Sec 551',
      stdEl: 'BS 7671 Τμ. 551',
      impactEn: 'Adds changeover contactor + protected essential loads sub-circuit.',
      impactEl: 'Προσθέτει αυτόματο μεταγωγέα και κυκλώματα κρίσιμων φορτίων.',
    },
    {
      id: 'briefPool',
      key: 'includePool',
      titleEn: 'Swimming Pool Plant (DB-POOL IP65)',
      titleEl: 'Πισίνα & Υποπίνακας DB-POOL IP65',
      descEn: 'Dedicated IP65 sub-board for filtration pump, underwater SELV lighting & bonding.',
      descEl: 'Ανεξάρτητος υποπίνακας IP65 για αντλία φιλτραρίσματος & υποβρύχιο φωτισμό 12V SELV.',
      stdEn: 'BS 7671 Sec 702',
      stdEl: 'BS 7671 Τμ. 702',
      impactEn: 'Creates DB-POOL sub-board on E-201/E-204, SWA feeder & BOQ items.',
      impactEl: 'Δημιουργεί υποπίνακα DB-POOL στο SLD/E-204 και καλώδιο SWA.',
    },
    {
      id: 'briefKnx',
      key: 'includeKnx',
      titleEn: 'KNX Smart Home Automation',
      titleEl: 'Έξυπνο Σπίτι / Αυτοματισμός KNX',
      descEn: 'DIN-rail KNX power supply, dimming/shutter actuators & green bus loop.',
      descEl: 'Τροφοδοτικό KNX ράγας DIN, ενεργοποιητές φωτισμού/ρολών & γραμμή bus.',
      stdEn: 'EN 50090 / KNX',
      stdEl: 'EN 50090 / KNX',
      impactEn: 'Adds KNX bus hardware in DIN-rail board & SEC 09 BOQ section.',
      impactEl: 'Προσθέτει εξοπλισμό KNX στον πίνακα & Ενότητα 09 στο BOQ.',
    },
    {
      id: 'briefShutters',
      key: 'includeElectricShutters',
      titleEn: 'Motorized Window Shutters',
      titleEl: 'Ηλεκτρικά Ρολά / Περσίδες',
      descEn: 'Dedicated 10 A shutter circuit & dual-interlocked switch symbols at windows.',
      descEl: 'Ανεξάρτητο κύκλωμα 10 A και διακόπτες ρολών στα ανοίγματα.',
      stdEn: 'Cyprus Std',
      stdEl: 'Πρότυπο Κύπρου',
      impactEn: 'Places shutter switches on E-100/E-102 + dedicated 10A RCBO circuit.',
      impactEl: 'Τοποθετεί διακόπτες ρολών στην κάτοψη + κύκλωμα 10A.',
    },
    {
      id: 'briefElv',
      key: 'includeElv',
      titleEn: 'ELV / Structured Data / CCTV',
      titleEl: 'Ασθενή Ρεύματα / Δίκτυο Cat6 / CCTV',
      descEn: '9U rack, twin Cat6 RJ45 outlets, ceiling PoE Wi-Fi APs, TV & intercom.',
      descEl: 'Ερμάριο 9U, διπλές έξοδοι δικτύου Cat6 RJ45, Wi-Fi APs, TV & θυροτηλεόραση.',
      stdEn: 'ISO/IEC 11801',
      stdEl: 'ISO/IEC 11801',
      impactEn: 'Populates full E-103 ELV drawing sheet & SEC 06 BOQ.',
      impactEl: 'Δημιουργεί πλήρες σχέδιο E-103 Ασθενών & Ενότητα 06 BOQ.',
    },
    {
      id: 'briefTvSatAntenna',
      key: 'includeTvSatAntenna',
      titleEn: 'Roof TV/SAT Antenna Mast & Coax Riser',
      titleEl: 'Κεραία TV/SAT Δώματος & Άνοδος 2×Ø25mm',
      descEn: 'UHF+Satellite roof mast, 2×Ø25 mm riser to 9U rack multiswitch & 10 mm² bonding.',
      descEl: 'Ιστός κεραίας UHF+δορυφορικής δώματος, άνοδος 2×Ø25mm στο ερμάριο 9U & γείωση 10mm².',
      stdEn: 'E-103 / E-202',
      stdEl: 'E-103 / E-202',
      impactEn: 'Adds Roof TV/SAT Mast on E-202 Riser, ANT↑ on E-103 & SEC 06 BOQ item.',
      impactEl: 'Προσθέτει κεραία δώματος στο E-202 Κατακόρυφο, ANT↑ στο E-103 & BOQ.',
    },
    {
      id: 'briefTowelRails',
      key: 'includeBathroomTowelRails',
      titleEn: 'Bathroom Heated Towel Rails (13A SFCU)',
      titleEl: 'Θερμαινόμενες Πετσετοκρεμάστρες Λουτρού (13A)',
      descEn: 'IP44 switched 13 A FCU outlet placed strictly outside BS 7671 Sec. 701 Zone 2.',
      descEl: 'Ασφαλειοδιακόπτης 13 A SFCU (IP44) εκτός Ζώνης 2 λουτρού (BS 7671 Τμ. 701).',
      stdEn: 'BS 7671 Sec 701',
      stdEl: 'BS 7671 Τμ. 701',
      impactEn: 'Adds TR badges on E-102, dedicated 16A RCBO heating circuit & BOQ line.',
      impactEl: 'Προσθέτει σύμβολα TR στο E-102, κύκλωμα RCBO 16A & γραμμή BOQ.',
    },
    {
      id: 'briefSmoke',
      key: 'includeSmokeDetectors',
      titleEn: 'Smoke & Heat Detection (Grade D1)',
      titleEl: 'Ανίχνευση Καπνού & Θερμότητας (Grade D1)',
      descEn: 'Interlinked mains + battery optical smoke alarms & kitchen heat detector.',
      descEl: 'Διασυνδεδεμένοι ανιχνευτές καπνού & ανιχνευτής θερμότητας κουζίνας.',
      stdEn: 'BS 5839-6',
      stdEl: 'BS 5839-6',
      impactEn: 'Adds SD/HD symbols on E-103 + dedicated 6A life-safety circuit.',
      impactEl: 'Προσθέτει ανιχνευτές SD/HD στο E-103 + κύκλωμα 6A.',
    },
    {
      id: 'briefKitchenFcus',
      key: 'includeKitchenFcus',
      titleEn: 'Kitchen Fixed Appliances (FCUs & Cooker)',
      titleEl: 'Σταθερές Συσκευές Κουζίνας (Φούρνος/Εστία)',
      descEn: '32 A cooker control unit, dishwasher, fridge & extractor 13 A switched FCUs.',
      descEl: 'Κύκλωμα κουζίνας 32 A και ασφαλειοδιακόπτες συσκευών 13 A (SFCU).',
      stdEn: 'BS 7671',
      stdEl: 'BS 7671',
      impactEn: 'Adds dedicated 32A cooker radial & kitchen appliance symbols on E-102.',
      impactEl: 'Προσθέτει κύκλωμα 32A κουζίνας & σύμβολα συσκευών στο E-102.',
    },
    {
      id: 'briefWaterPumps',
      key: 'includeWaterPumps',
      titleEn: 'Domestic Water Pressure & Solar Pumps',
      titleEl: 'Πιεστικό Νερού & Κυκλοφορητής Ηλιακού',
      descEn: 'Dedicated IP55/DP spur for Cyprus roof water booster pump & immersion heater.',
      descEl: 'Παροχή πιεστικού νερού και διπολικός διακόπτης θερμοσίφωνα 20 A.',
      stdEn: 'Cyprus EAC',
      stdEl: 'ΑΗΚ Κύπρου',
      impactEn: 'Adds water heater 20A DP switch + pressure pump FCU circuit.',
      impactEl: 'Προσθέτει κύκλωμα θερμοσίφωνα 20A & πιεστικού.',
    },
    {
      id: 'briefExteriorPowerLighting',
      key: 'includeExteriorPowerLighting',
      titleEn: 'Exterior Facade Lighting & IP65 Power (Sec. 714)',
      titleEl: 'Εξωτερικός Φωτισμός Όψης & Στεγανοί Ρευματοδότες IP65',
      descEn: 'Astro/photocell perimeter luminaires, EN 12464-2 lux check, exit emergency light & dedicated 30 mA IP65 sockets.',
      descEl: 'Φωτιστικά όψης με αστρον. φωτοκύτταρο (TWL), έλεγχος EN 12464-2, φωτ. εξόδου & ρευματοδότες IP65 30 mA.',
      stdEn: 'BS 7671 Sec 714',
      stdEl: 'BS 7671 Τμ. 714',
      impactEn: 'Adds TWL DIN timer, facade/bollard lights, IP65 sockets & E-104 site works.',
      impactEl: 'Προσθέτει χρονοδιακόπτη TWL, εξωτ. φωτιστικά, ρευματοδότες IP65 & E-104.',
    },
    {
      id: 'briefEvParking',
      key: 'includeEvParkingProvision',
      titleEn: 'EU EPBD EV-Ready Parking Sub-DB (DB-EV + DLM)',
      titleEl: 'Υποπίνακας EV Στάθμευσης (DB-EV + DLM, ΕΕ EPBD)',
      descEn: 'Dynamic load-managed IP65 parking board (DB-EV) with 32 A Type A + 6 mA DC EV RCBOs & bay pre-wiring ducts.',
      descEl: 'Στεγανός πίνακας IP65 στάθμευσης (DB-EV) με δυναμική διαχείριση DLM, EV RCBOs & σωληνώσεις ανά θέση.',
      stdEn: 'EU EPBD · Sec 722',
      stdEl: 'ΕΕ EPBD · Τμ. 722',
      impactEn: 'Creates DB-EV sub-board on E-202/E-204, parking bay ducts & BOQ.',
      impactEl: 'Δημιουργεί υποπίνακα DB-EV σε E-202/E-204, πρόνοιες θέσεων & BOQ.',
    },
    {
      id: 'briefStaircaseTimer',
      key: 'includeStaircaseTimer',
      titleEn: 'Communal Staircase Timer (KT1 + Illuminated PB-T)',
      titleEl: 'Χρονοδιακόπτης Κλιμακοστασίου (KT1 + Μπουτόν PB-T)',
      descEn: '1M DIN staircase time-lag relay & illuminated push-buttons across communal stairwells & landings.',
      descEl: 'Χρονοδιακόπτης ράγας DIN 1M & φωτιζόμενα μπουτόν σε κοινόχρηστα κλιμακοστάσια.',
      stdEn: 'Communal Std',
      stdEl: 'Κοινόχρηστα',
      impactEn: 'Adds KT1 DIN module on DB-COM/MDB and PB-T symbols on E-101.',
      impactEl: 'Προσθέτει KT1 στον DB-COM/MDB και σύμβολα PB-T στο E-101.',
    },
    {
      id: 'briefGate',
      key: 'includeGateMotor',
      titleEn: 'Electric Driveway Gate / Parking Barrier Motor',
      titleEl: 'Μοτέρ Αυλόπορτας / Μπάρας Στάθμευσης',
      descEn: 'Underground SWA feeder to driveway gate or parking barrier actuator & photocell safety loop.',
      descEl: 'Υπόγειο καλώδιο SWA προς μηχανισμό αυλόπορτας / μπάρας στάθμευσης & φωτοκύτταρα.',
      stdEn: 'E-104 Site',
      stdEl: 'E-104 Χωροταξικό',
      impactEn: 'Adds external armored feeder on E-104 Site Plan & BOQ.',
      impactEl: 'Προσθέτει υπόγεια παροχή στο E-104 Χωροταξικό & BOQ.',
    },
    {
      id: 'briefWallSconces',
      key: 'includeWallSconces',
      titleEn: 'Architectural Wall Sconces',
      titleEl: 'Απλίκες Τοίχου (Αρχιτεκτονικός Φωτισμός)',
      descEn: 'Adds decorative wall-mounted luminaire points in living & master bedrooms.',
      descEl: 'Προσθέτει σημεία επιτοίχιου φωτισμού σε σαλόνι & κύριο υπνοδωμάτιο.',
      stdEn: 'E-101 Light',
      stdEl: 'E-101 Φωτισμός',
      impactEn: 'Places wall sconce symbols on E-101 Lighting & BOQ.',
      impactEl: 'Τοποθετεί απλίκες στο E-101 Φωτισμού & στο BOQ.',
    },
    {
      id: 'briefMicrowave',
      key: 'includeMicrowave',
      titleEn: 'Built-in Microwave Radial (P/MW · 16A RCBO)',
      titleEl: 'Εντοιχισμένος Φούρνος Μικροκυμάτων (P/MW · 16A RCBO)',
      descEn: 'Dedicated 16 A / 2.5 mm² radial circuit controlled via kitchen 20 A DP switch grid.',
      descEl: 'Ανεξάρτητη γραμμή 16 A / 2.5 mm² με διακόπτη DP 20 A στον πάγκο κουζίνας.',
      stdEn: 'Cyprus Kitchen',
      stdEl: 'Κουζίνα Κύπρου',
      impactEn: 'Adds P/MW circuit, SLD way, kitchen DP arc & BOQ entry.',
      impactEl: 'Προσθέτει κύκλωμα P/MW, θέση στο SLD, τόξο κουζίνας & BOQ.',
    },
    {
      id: 'briefWasteDisposal',
      key: 'includeWasteDisposal',
      titleEn: 'Sink Waste Disposal / Skoupidofagos (P/WD · 16A)',
      titleEl: 'Σκουπιδοφάγος Νεροχύτη (P/WD · 16A RCBO)',
      descEn: 'Dedicated 16 A Type A RCBO under-sink food waste disposer circuit with counter DP isolator.',
      descEl: 'Ανεξάρτητη γραμμή 16 A Type A RCBO για σκουπιδοφάγο με διακόπτη DP στον πάγκο.',
      stdEn: 'Cyprus Kitchen',
      stdEl: 'Κουζίνα Κύπρου',
      impactEn: 'Adds P/WD (Skoupidofagos) circuit on SLD, E-102 & BOQ.',
      impactEl: 'Προσθέτει κύκλωμα P/WD (Σκουπιδοφάγος) σε SLD, E-102 & BOQ.',
    },
    {
      id: 'briefWaterSoftener',
      key: 'includeWaterSoftener',
      titleEn: 'Water Softener Supply (P/SOFT · 10A RCBO)',
      titleEl: 'Αποσκληρυντής Νερού (P/SOFT · 10A RCBO)',
      descEn: 'Dedicated 10 A supply routed to roof plant or utility (assigned to DB-ROOF when enabled).',
      descEl: 'Ανεξάρτητη παροχή 10 A (συνδέεται στον DB-ROOF εάν είναι ενεργός).',
      stdEn: 'Cyprus Roof/Util',
      stdEl: 'Δώμα / Μηχ.',
      impactEn: 'Adds P/SOFT circuit on main DB or DB-ROOF & E-106 roof sheet.',
      impactEl: 'Προσθέτει P/SOFT στον πίνακα/DB-ROOF & στο σχέδιο E-106.',
    },
    {
      id: 'briefDoorbell',
      key: 'includeDoorbell',
      titleEn: 'Entrance Doorbell Push-Button (B)',
      titleEl: 'Μπουτόν Κουδουνιού Εισόδου (B)',
      descEn: 'Places an IP44 circular (B) bell push-button adjacent to the main entrance door (+1.2 m).',
      descEl: 'Τοποθετεί στεγανό μπουτόν κουδουνιού (B) IP44 στην κύρια είσοδο (+1.2 m).',
      stdEn: 'E-101 Entrance',
      stdEl: 'E-101 Είσοδος',
      impactEn: 'Places warm-amber (B) doorbell symbol on E-101 Lighting plan.',
      impactEl: 'Τοποθετεί έγχρωμο σύμβολο (B) στο E-101 Φωτισμού.',
    },
    {
      id: 'briefRoofGardenDb',
      key: 'includeRoofGardenDb',
      titleEn: 'Penthouse Roof-Garden Sub-DB (DB-ROOF · IP65)',
      titleEl: 'Υποπίνακας Roof Garden (DB-ROOF · IP65)',
      descEn: 'Dedicated IP65 roof sub-board with 63 A isolator, Type 2 SPD, S1 BBQ socket ring & L1 pergola lights.',
      descEl: 'Στεγανός υποπίνακας δώματος με απομονωτή 63 A, SPD T2, ρευματοδότες BBQ (S1) & φωτισμό πέργκολας (L1).',
      stdEn: 'E-106 & E-201',
      stdEl: 'E-106 & E-201',
      impactEn: 'Generates DB-ROOF sub-main, dedicated E-201-DB-ROOF SLD & E-106 roof garden layout.',
      impactEl: 'Δημιουργεί υποπαροχή DB-ROOF, ξεχωριστό SLD E-201-DB-ROOF & κάτοψη E-106.',
    },
  ]

  return (
    <div className="settings-page" id="briefBox">
      <div className="page-hdr-card">
        <div>
          <div className="page-step-kicker">
            {isEl ? 'ΒΗΜΑ 1Γ ΑΠΟ 4 · ΣΥΣΤΗΜΑΤΑ ΚΤΙΡΙΟΥ' : 'STEP 1C OF 4 · BUILDING SYSTEMS'}
          </div>
          <h2>{isEl ? 'Αρχιτεκτονική Πίνακα, Κλιματισμός, EV & Συστήματα' : 'Board Architecture, HVAC, EV & Building Systems'}</h2>
          <p>
            {isEl
              ? 'Επιλέξτε τα ηλεκτρομηχανολογικά συστήματα του κτιρίου. Κάθε ενεργοποιημένη επιλογή δημιουργεί αυτόματα κυκλώματα, σύμβολα κάτοψης, θέσεις DIN στον πίνακα και γραμμές προμέτρησης BOQ.'
              : 'Select the mechanical, EV, storage, and smart systems installed in this building. Each option automatically adds dedicated circuits, floorplan symbols, DIN-rail breakers, and BOQ items.'}
          </p>
        </div>
        <div className="page-hdr-actions">
          {(isDirty || awaitingUploadGenerate) && (
            <button
              type="button"
              className="btn btn-primary btn-sm"
              disabled={primaryDisabled}
              onClick={onApply}
            >
              {awaitingUploadGenerate
                ? `⚡ ${primaryActionLabel || dict.generatePlansBtn} →`
                : `✓ ${dict.runSolveBtn}`}
            </button>
          )}
          {!awaitingUploadGenerate && (
            <button
              type="button"
              className="btn btn-accent btn-sm"
              onClick={() => onNavigate('drawings')}
            >
              {isEl ? 'Επόμενο: Κατόψεις CAD →' : 'Next: Electrical Floorplans →'}
            </button>
          )}
        </div>
      </div>

      <div className="settings-cards-grid">
        {/* Card 1: Board Protection Architecture */}
        <section className="settings-card">
          <div className="settings-card-hdr">
            <h3>{isEl ? '1. Αρχιτεκτονική Ηλεκτρικού Πίνακα' : '1. Distribution Board Architecture'}</h3>
            <span className="settings-card-tag mono">IEC 61439-3</span>
          </div>

          <div className="setting-field">
            <label className="field-label field-label-info" htmlFor="boardProtMode">
              <span>{dict.boardProtLabel}</span>
              <InfoBadge
                title={isEl ? 'Ατομικοί RCBO vs Ομαδικοί ΔΔΕ + MCB' : 'Individual RCBOs vs Grouped RCCBs + MCBs'}
                badge="E-201 / E-204"
                description={
                  isEl
                    ? 'Ατομικοί RCBO 30 mA: Ένα σφάλμα διαρροής απομονώνει μόνο 1 κύκλωμα (μέγιστη διαθεσιμότητα). ΔΔΕ ανά φάση (F-L1/L2/L3) + MCB: Οικονομικότερη λύση με 3 διακόπτες διαρροής ανά φάση.'
                    : 'Individual 30 mA RCBOs isolate faults to a single circuit (zero nuisance tripping across rooms). Grouped per-phase RCCBs (F-L1/L2/L3) + 1P MCBs reduce switchgear cost.'
                }
                impact={
                  isEl
                    ? 'Αναδιαμορφώνει αμέσως το Μονογραμμικό E-201, την Όψη Πίνακα E-204 και το BOQ.'
                    : 'Rebuilds E-201 Single-Line, E-204 DIN-rail elevation, and SEC 01 BOQ.'
                }
              />
            </label>
            <select
              id="boardProtMode"
              className="select"
              value={form.finalCircuitProtection}
              onChange={(e) =>
                onChange(
                  'finalCircuitProtection',
                  e.target.value as EngineeringFormState['finalCircuitProtection'],
                )
              }
            >
              <option value="rcbo">{dict.protRcbo}</option>
              <option value="rccb_mcb">{dict.protRccbMcb}</option>
            </select>
            <span className="field-help">
              {isEl
                ? 'Και οι δύο επιλογές περιλαμβάνουν 3 διακόπτες φάσης (Q-L1/L2/L3) σύμφωνα με την πρακτική Κύπρου.'
                : 'Both topologies include dedicated per-phase isolators (Q-L1/L2/L3) per Cyprus practice.'}
            </span>
          </div>

          <div className="row2" style={{ marginTop: '12px' }}>
            <div className="setting-field">
              <label className="field-label field-label-info" htmlFor="briefAptCount">
                <span>{isEl ? 'Αρ. Διαμερισμάτων (Πολυκατοικία)' : 'Apartment Units (Multi-Unit Block)'}</span>
                <InfoBadge
                  title={isEl ? 'Κεντρικός Πίνακας Μετρητών ΑΗΚ & DB-EV' : 'EAC Central Meter Bank & EV Bays'}
                  badge={isEl ? 'Πολυκατοικία' : 'Apartment Block'}
                  description={
                    isEl
                      ? 'Ορίζει τον αριθμό μετρητών ΑΗΚ στον κεντρικό πίνακα (N× διαμερίσματα + 1× κοινόχρηστος M-COM) και τις θέσεις φόρτισης EV στον υποπίνακα DB-EV (ΕΕ EPBD).'
                      : 'Sizes the central EAC meter bank (N flat meters + 1 landlord M-COM) and EU EPBD EV-ready bays on DB-EV for multi-unit residential blocks.'
                  }
                />
              </label>
              <input
                id="briefAptCount"
                className="input mono"
                type="number"
                step="1"
                min="2"
                max="48"
                value={form.apartmentCount}
                onChange={(e) => onChange('apartmentCount', e.target.value)}
              />
            </div>
            <div className="setting-field">
              <label className="field-label" htmlFor="briefAptTier">
                {isEl ? 'Παροχή ΑΗΚ ανά Διαμέρισμα' : 'EAC Meter Tier per Flat'}
              </label>
              <select
                id="briefAptTier"
                className="select"
                value={form.apartmentSupplyTier}
                onChange={(e) =>
                  onChange(
                    'apartmentSupplyTier',
                    e.target.value as EngineeringFormState['apartmentSupplyTier'],
                  )
                }
              >
                <option value="3x30A">3×30A (20.7 kVA — {isEl ? 'Πρότυπο Κύπρου' : 'Cyprus Std'})</option>
                <option value="3x40A">3×40A (27.6 kVA — {isEl ? 'Μεγάλο Διαμ.' : 'Large Flat'})</option>
                <option value="1x40A">1×40A (9.2 kVA — {isEl ? 'Στούντιο / 1 Υ/Δ' : 'Studio / 1-Bed'})</option>
              </select>
            </div>
          </div>
        </section>

        {/* Card 2: HVAC, EV, BESS & Building Height */}
        <section className="settings-card">
          <div className="settings-card-hdr">
            <h3>{isEl ? '2. Κλιματισμός, Θέρμανση, EV & Ύψος' : '2. HVAC, Space Heating, EV & Height'}</h3>
            <span className="settings-card-tag mono">
              {isEl ? 'Τμ. 722 · IEC 62305' : 'Sec 722 · IEC 62305'}
            </span>
          </div>

          <div className="setting-field">
            <label className="field-label field-label-info" htmlFor="hvacModeSel">
              <span>{dict.hvacModeLabel}</span>
              <InfoBadge
                title={isEl ? 'Σύστημα Κλιματισμού / Θέρμανσης' : 'HVAC / Heating & Cooling Topology'}
                badge={isEl ? 'Φορτία' : 'Load Sizing'}
                description={
                  isEl
                    ? 'Split A/C: Ανεξάρτητος απομονωτής 20 A σε κάθε κύριο χώρο. VRV / Αντλία Θερμότητας: Τριφασική κεντρική παροχή + κυκλώματα FCU/ενδοδαπέδιας.'
                    : 'Split A/C places a dedicated 16A/20A circuit per room. VRV or Air-to-Water Heat Pump creates a 3-phase central outdoor feeder plus indoor FCU/UFH supplies.'
                }
              />
            </label>
            <select
              id="hvacModeSel"
              className="select"
              value={form.hvacMode}
              onChange={(e) =>
                onChange('hvacMode', e.target.value as EngineeringFormState['hvacMode'])
              }
            >
              <option value="split_ac">
                {isEl ? 'Μονάδες Split A/C ανά Χώρο' : 'Split A/C Units per Room'}
              </option>
              <option value="vrv">
                {isEl ? 'Κεντρικό Τριφασικό Σύστημα VRV / VRF' : 'VRV / VRF 3-Phase Central System'}
              </option>
              <option value="heat_pump_ufh">
                {isEl ? 'Αντλία Θερμότητας Αέρα-Νερού (Ενδοδαπέδια)' : 'Air-to-Water Heat Pump'}
              </option>
            </select>
          </div>

          <div className="setting-field">
            <label className="field-label field-label-info" htmlFor="heatingProvSel">
              <span>{isEl ? 'Πρόνοια Θέρμανσης Χώρων' : 'Space Heating Provision (Thermasis)'}</span>
              <InfoBadge
                title={isEl ? 'Διακόπτες Θέρμανσης 20A DP / Λέβητας' : 'Cyprus Space Heating Provision'}
                badge="HTR / BLR"
                description={
                  isEl
                    ? 'Ηλεκτρικά Σώματα (20A DP): Τοποθετεί διπολικούς διακόπτες θέρμανσης 20A (HTR, H=+450 mm) σε σαλόνι & υπνοδωμάτια σε ανεξάρτητα κυκλώματα RCBO 2.5 mm². Κεντρικός Λέβητας: Απομονωτής λέβητα 20A (BLR) + θερμοστάτες χώρου (T).'
                    : 'Electric Heaters (20A DP): Places 20A DP heater switches with neon (HTR, H=+450mm) in living & bedrooms on dedicated 2.5mm² RCBO circuits. Central Boiler: 20A DP Boiler Isolator (BLR) + Room Thermostats (T).'
                }
              />
            </label>
            <select
              id="heatingProvSel"
              className="select"
              value={form.heatingProvision}
              onChange={(e) =>
                onChange(
                  'heatingProvision',
                  e.target.value as EngineeringFormState['heatingProvision'],
                )
              }
            >
              <option value="electric_heaters">
                {isEl
                  ? 'Διακόπτες Θέρμανσης 20A DP ανά Δωμάτιο (HTR)'
                  : '20A DP Electric Heater Switches per Room (HTR)'}
              </option>
              <option value="central_boiler">
                {isEl
                  ? 'Κεντρικός Λέβητας Θέρμανσης (BLR) + Θερμοστάτες (T)'
                  : 'Central Heating Boiler (BLR) + Room Thermostats (T)'}
              </option>
              <option value="none">
                {isEl
                  ? 'Καμία (Μόνο A/C ή Αντλία Θερμότητας)'
                  : 'None (Split A/C or Heat Pump UFH Only)'}
              </option>
            </select>
          </div>

          <div className="row2">
            <div className="setting-field">
              <label className="field-label" htmlFor="briefVrvKw">
                {dict.vrvKwLabel}
              </label>
              <input
                id="briefVrvKw"
                className="input mono"
                type="number"
                step="0.5"
                min="0"
                value={form.vrvOutdoorKw}
                onChange={(e) => onChange('vrvOutdoorKw', e.target.value)}
              />
            </div>
            <div className="setting-field">
              <label className="field-label field-label-info" htmlFor="briefEvKw">
                <span>{dict.evKwLabel}</span>
                <InfoBadge
                  title={isEl ? 'Φορτιστής EV (kW)' : 'EV Charger Wallbox (kW)'}
                  badge={isEl ? 'BS 7671 Τμ. 722' : 'BS 7671 Sec 722'}
                  description={
                    isEl
                      ? '7.4 kW (Μονοφασικός 32A) ή 11/22 kW (Τριφασικός 16A/32A). Προσθέτει αυτόματα προστασία Τύπου A + 6 mA DC RDC-DD.'
                      : '7.4 kW (1P 32A) or 11–22 kW (3P). Automatically adds a Type A + 6 mA DC RDC-DD RCBO, dedicated feeder & wallbox symbol.'
                  }
                />
              </label>
              <input
                id="briefEvKw"
                className="input mono"
                type="number"
                step="0.1"
                min="0"
                value={form.evChargerKw}
                onChange={(e) => onChange('evChargerKw', e.target.value)}
              />
            </div>
          </div>

          <div className="row2">
            <div className="setting-field">
              <label className="field-label" htmlFor="briefBatteryKwh">
                {dict.bessKwhLabel}
              </label>
              <input
                id="briefBatteryKwh"
                className="input mono"
                type="number"
                step="1"
                min="0"
                value={form.batteryStorageKwh}
                onChange={(e) => onChange('batteryStorageKwh', e.target.value)}
              />
            </div>
            <div className="setting-field">
              <label className="field-label field-label-info" htmlFor="briefHeightM">
                <span>{dict.heightLabel}</span>
                <InfoBadge
                  title={isEl ? 'Ύψος Κτιρίου & Κίνδυνος Κεραυνού' : 'Building Height & Lightning Risk'}
                  badge="IEC 62305-2"
                  description={
                    isEl
                      ? 'Χρησιμοποιείται στον υπολογισμό εκτίμησης κινδύνου R1 (IEC 62305-2) για απαίτηση εξωτερικής αντικεραυνικής προστασίας LPS και SPD Τύπου 1+2.'
                      : 'Feeds directly into the IEC 62305-2 lightning risk assessment (R1) to determine whether external LPS and Type 1+2 SPD are mandatory.'
                  }
                />
              </label>
              <input
                id="briefHeightM"
                className="input mono"
                type="number"
                step="0.5"
                min="3"
                value={form.buildingHeightM}
                onChange={(e) => onChange('buildingHeightM', e.target.value)}
              />
            </div>
          </div>
          <div className="row2">
            <div className="setting-field">
              <label className="field-label" htmlFor="briefPlotW">
                {isEl ? 'Πλάτος Οικοπέδου E-104 (m)' : 'Site Plot Width E-104 (m)'}
              </label>
              <input
                id="briefPlotW"
                className="input mono"
                type="number"
                step="1"
                min="6"
                value={form.plotWidthM}
                onChange={(e) => onChange('plotWidthM', e.target.value)}
              />
            </div>
            <div className="setting-field">
              <label className="field-label" htmlFor="briefPlotL">
                {isEl ? 'Μήκος Οικοπέδου E-104 (m)' : 'Site Plot Length E-104 (m)'}
              </label>
              <input
                id="briefPlotL"
                className="input mono"
                type="number"
                step="1"
                min="6"
                value={form.plotLengthM}
                onChange={(e) => onChange('plotLengthM', e.target.value)}
              />
            </div>
          </div>
        </section>

        {/* Card 3: Dedicated System Toggles */}
        <section className="settings-card settings-card-full">
          <div className="settings-card-hdr">
            <h3>{isEl ? '3. Πρόσθετα Συστήματα & Εγκαταστάσεις' : '3. Additional Systems & Sub-Installations'}</h3>
            <span className="settings-card-tag mono">
              {isEl ? 'Κλικ για ενεργοποίηση / απενεργοποίηση' : 'Hover any option for standard details'}
            </span>
          </div>

          <div className="settings-toggle-grid">
            {systemToggles.map((t) => (
              <RichTooltip
                key={t.id}
                title={isEl ? t.titleEl : t.titleEn}
                badge={isEl ? t.stdEl : t.stdEn}
                description={isEl ? t.descEl : t.descEn}
                impact={isEl ? t.impactEl : t.impactEn}
              >
                <label className="toggle-card">
                  <input
                    id={t.id}
                    type="checkbox"
                    checked={Boolean(form[t.key])}
                    onChange={(e) => onChange(t.key, e.target.checked as never)}
                  />
                  <div>
                    <strong>{isEl ? t.titleEl : t.titleEn}</strong>
                    <span>{isEl ? t.descEl : t.descEn}</span>
                  </div>
                </label>
              </RichTooltip>
            ))}
          </div>
        </section>
      </div>

      <div className="page-flow-footer">
        <button type="button" className="btn btn-secondary btn-sm" onClick={() => onNavigate('supply')}>
          ← {isEl ? 'Παροχή & Κανονισμοί' : 'Back: Supply & Standards'}
        </button>
        <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
          <button
            type="button"
            className="btn btn-primary btn-sm"
            disabled={primaryDisabled}
            onClick={onApply}
          >
            {awaitingUploadGenerate
              ? `⚡ ${primaryActionLabel || dict.generatePlansBtn} →`
              : `✓ ${dict.runSolveBtn}`}
          </button>
          {!awaitingUploadGenerate && (
            <button type="button" className="btn btn-accent btn-sm" onClick={() => onNavigate('drawings')}>
              {isEl ? 'Επόμενο: Διαδραστική Κάτοψη CAD →' : 'Next: Open Interactive Floorplans →'}
            </button>
          )}
        </div>
      </div>
    </div>
  )
}

/* ============================================================================
   PAGE 4B — CYPRUS EAC FORM HMY 58.18-1 & FIRM BRANDING
   ============================================================================ */

export function EacFormBrandingPage({
  dict,
  uiLang,
  form,
  isDirty,
  onChange,
  onApply,
  onNavigate,
}: SharedSettingsProps) {
  const isEl = uiLang === 'el'

  return (
    <div className="settings-page" id="eacMetaBox">
      <div className="page-hdr-card">
        <div>
          <div className="page-step-kicker">
            {isEl ? 'ΒΗΜΑ 4Β ΑΠΟ 4 · ΕΝΤΥΠΟ ΑΗΚ & ΣΦΡΑΓΙΔΑ ΕΤΕΚ' : 'STEP 4B OF 4 · EAC FORM & FIRM BRANDING'}
          </div>
          <h2>{isEl ? 'Έντυπο ΑΗΚ Η.Μ.Υ. 58.18-1 & Πινακίδιο Μελετητή' : 'Cyprus EAC Form HMY 58.18-1 & ETEK Title Block'}</h2>
          <p>
            {isEl
              ? 'Τα στοιχεία αυτά συμπληρώνουν αυτόματα το επίσημο έντυπο αίτησης ΑΗΚ (Η.Μ.Υ. 58.18-1) και το πινακίδιο τίτλου σε όλα τα σχέδια PDF του πακέτου υποβολής.'
              : 'These details automatically pre-fill the statutory Cyprus EAC Form HMY 58.18-1 PDF and stamp your consulting firm title block across all PDF drawing sheets.'}
          </p>
        </div>
        <div className="page-hdr-actions">
          {isDirty && (
            <button type="button" className="btn btn-primary btn-sm" onClick={onApply}>
              ✓ {dict.runSolveBtn}
            </button>
          )}
          <button type="button" className="btn btn-accent btn-sm" onClick={() => onNavigate('export')}>
            {isEl ? 'Επόμενο: Εξαγωγή Πακέτου ZIP →' : 'Next: Export Submission ZIP →'}
          </button>
        </div>
      </div>

      <div className="settings-cards-grid">
        {/* Card 1: EAC Premises & Supply Connection */}
        <section className="settings-card">
          <div className="settings-card-hdr">
            <h3>{isEl ? '1. Στοιχεία Υποστατικού & Παροχής ΑΗΚ' : '1. Premises & EAC Service Connection'}</h3>
            <span className="settings-card-tag mono">{isEl ? 'Η.Μ.Υ. 58.18-1' : 'HMY 58.18-1'}</span>
          </div>

          <div className="row2">
            <div className="setting-field">
              <label className="field-label" htmlFor="eacOwnerName">
                {isEl ? 'Ιδιοκτήτης / Αιτητής' : 'Property Owner / Applicant'}
              </label>
              <input
                id="eacOwnerName"
                className="input"
                placeholder={isEl ? 'π.χ. Γιώργος Παπαδόπουλος' : 'e.g. George Papadopoulos'}
                value={form.eacOwnerName}
                onChange={(e) => onChange('eacOwnerName', e.target.value)}
              />
            </div>
            <div className="setting-field">
              <label className="field-label" htmlFor="eacPermitNo">
                {isEl ? 'Αρ. Άδειας Οικοδομής' : 'Building Permit No.'}
              </label>
              <input
                id="eacPermitNo"
                className="input mono"
                placeholder={isEl ? 'π.χ. ΑΟ/2026/1428' : 'e.g. BP/2026/1428'}
                value={form.eacPermitNo}
                onChange={(e) => onChange('eacPermitNo', e.target.value)}
              />
            </div>
          </div>

          <div className="row2">
            <div className="setting-field">
              <label className="field-label" htmlFor="eacDistrict">
                {isEl ? 'Επαρχία' : 'District'}
              </label>
              <input
                id="eacDistrict"
                className="input"
                placeholder={isEl ? 'Πάφος / Λεμεσός / Λευκωσία' : 'Paphos / Limassol / Nicosia'}
                value={form.eacDistrict}
                onChange={(e) => onChange('eacDistrict', e.target.value)}
              />
            </div>
            <div className="setting-field">
              <label className="field-label" htmlFor="eacMunicipality">
                {isEl ? 'Δήμος / Κοινότητα' : 'Municipality / Community'}
              </label>
              <input
                id="eacMunicipality"
                className="input"
                placeholder={isEl ? 'Πέγεια / Στρόβολος' : 'Peyia / Strovolos'}
                value={form.eacMunicipality}
                onChange={(e) => onChange('eacMunicipality', e.target.value)}
              />
            </div>
          </div>

          <div className="row2">
            <div className="setting-field">
              <label className="field-label" htmlFor="eacPremisesNo">
                {isEl ? 'Αρ. Υποστατικού ΑΗΚ' : 'EAC Premises No.'}
              </label>
              <input
                id="eacPremisesNo"
                className="input mono"
                value={form.eacPremisesNo}
                onChange={(e) => onChange('eacPremisesNo', e.target.value)}
              />
            </div>
            <div className="setting-field">
              <label className="field-label field-label-info" htmlFor="eacSupplyConn">
                <span>{isEl ? 'Τύπος Παροχής ΑΗΚ' : 'Supply Feed Type'}</span>
                <InfoBadge
                  title={isEl ? 'Υπόγεια vs Εναέρια Παροχή ΑΗΚ' : 'Underground vs Overhead EAC Service'}
                  badge="IEC 62305 · SPD"
                  description={
                    isEl
                      ? 'Η εναέρια παροχή ενεργοποιεί αυτόματα υποχρεωτική συσκευή προστασίας από υπέρταση SPD Τύπου 1+2 στον κεντρικό πίνακα (E-201 / E-204 / BOQ).'
                      : 'Selecting Overhead Service automatically upgrades incoming surge protection to combined Type 1+2 SPD across SLD, Board Designs & BOQ.'
                  }
                />
              </label>
              <select
                id="eacSupplyConn"
                className="select"
                value={form.eacSupplyConn}
                onChange={(e) =>
                  onChange('eacSupplyConn', e.target.value as EngineeringFormState['eacSupplyConn'])
                }
              >
                <option value="underground">{isEl ? 'Υπόγειο Καλώδιο' : 'Underground Cable'}</option>
                <option value="overhead">
                  {isEl ? 'Εναέρια Παροχή (SPD Τύπου 1+2)' : 'Overhead Service (Type 1+2 SPD)'}
                </option>
              </select>
            </div>
          </div>
        </section>

        {/* Card 2: Firm Branding & Part 6 Measurements */}
        <section className="settings-card">
          <div className="settings-card-hdr">
            <h3>{isEl ? '2. Μελετητής ΕΤΕΚ & Μετρήσεις Ελέγχου' : '2. ETEK Firm Stamp & Part 6 Tests'}</h3>
            <span className="settings-card-tag mono">
              {isEl ? 'BS 7671 Μέρος 6' : 'BS 7671 Part 6'}
            </span>
          </div>

          <div className="setting-field">
            <label className="field-label" htmlFor="firmNameInput">
              {isEl ? 'Γραφείο Μελετών ΕΤΕΚ' : 'ETEK Consulting Firm'}
            </label>
            <input
              id="firmNameInput"
              className="input"
              placeholder={
                isEl
                  ? 'π.χ. Ηλεκτρολογικές Μελέτες Κύπρου Λτδ'
                  : 'e.g. Cyprus Electrical Consultants Ltd'
              }
              value={form.firmName}
              onChange={(e) => onChange('firmName', e.target.value)}
            />
          </div>

          <div className="row2">
            <div className="setting-field">
              <label className="field-label" htmlFor="engNameInput">
                {isEl ? 'Υπεύθυνος Μηχανικός' : 'Lead Electrical Engineer'}
              </label>
              <input
                id="engNameInput"
                className="input"
                value={form.engineerName}
                onChange={(e) => onChange('engineerName', e.target.value)}
              />
            </div>
            <div className="setting-field">
              <label className="field-label" htmlFor="etekRegInput">
                {isEl ? 'Αρ. Μητρώου ΕΤΕΚ' : 'ETEK Reg. No.'}
              </label>
              <input
                id="etekRegInput"
                className="input mono"
                value={form.etekRegNo}
                onChange={(e) => onChange('etekRegNo', e.target.value)}
              />
            </div>
          </div>

          <div className="row2">
            <div className="setting-field">
              <label className="field-label" htmlFor="measMainBond">
                {isEl ? 'Κύρια Ισοδυναμική Γεφύρωση (Ω)' : 'Main Bonding Continuity (Ω)'}
              </label>
              <input
                id="measMainBond"
                className="input mono"
                placeholder="0.05"
                value={form.measMainBond}
                onChange={(e) => onChange('measMainBond', e.target.value)}
              />
            </div>
            <div className="setting-field">
              <label className="field-label" htmlFor="measRcd5x">
                {isEl ? 'Χρόνος Απόζευξης ΔΔΕ 5×IΔn (ms)' : 'RCD Trip Time 5×IΔn (ms)'}
              </label>
              <input
                id="measRcd5x"
                className="input mono"
                placeholder="18"
                value={form.measRcd5x}
                onChange={(e) => onChange('measRcd5x', e.target.value)}
              />
            </div>
          </div>
        </section>
      </div>

      <div className="page-flow-footer">
        <button type="button" className="btn btn-secondary btn-sm" onClick={() => onNavigate('boq')}>
          ← {isEl ? 'Προμέτρηση BOQ' : 'Back: Bill of Quantities'}
        </button>
        <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
          <button type="button" className="btn btn-primary btn-sm" onClick={onApply}>
            ✓ {dict.runSolveBtn}
          </button>
          <button type="button" className="btn btn-accent btn-sm" onClick={() => onNavigate('export')}>
            {isEl ? 'Επόμενο: Εξαγωγή Πακέτου ZIP →' : 'Next: Export Submission ZIP →'}
          </button>
        </div>
      </div>
    </div>
  )
}
