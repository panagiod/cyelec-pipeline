import type { I18nDict } from '../i18n'
import type { SolvePreviewEnvelope, WorkbenchTabId } from '../types/cyelec'
import { formatProjectTitle } from '../i18n/labels'
import { IconUpload } from './CadIcons'
import { RichTooltip } from './RichTooltip'

export type WorkflowStage = 0 | 1 | 2 | 3 | 4

interface HeaderProps {
  uiLang: 'en' | 'el'
  dict: I18nDict
  activeStage: WorkflowStage
  showTelemetry: boolean
  design: SolvePreviewEnvelope['result']['design'] | null
  spatial: SolvePreviewEnvelope['result']['spatial'] | null
  isUnpricedTender: boolean
  blockers: number
  warnings: number
  infos: number
  showDemoStrip: boolean
  onSelectStage: (stage: WorkflowStage) => void
  onNavigate: (tab: WorkbenchTabId) => void
  onTriggerFilePicker: () => void
  onDismissDemoBanner: () => void
}

/**
 * Slim 26px full-width top bar uniting workflow stage quick-jumps,
 * live electrical telemetry KPIs, and inline dismissible demo notice
 * so the main drawing viewport remains completely free of stacked banners.
 */
export function Header({
  uiLang,
  dict,
  activeStage,
  showTelemetry,
  design,
  spatial,
  isUnpricedTender,
  blockers,
  warnings,
  infos,
  showDemoStrip,
  onSelectStage,
  onNavigate,
  onTriggerFilePicker,
  onDismissDemoBanner,
}: HeaderProps) {
  const isEl = uiLang === 'el'
  const gateTone = blockers > 0 ? 'tone-err' : warnings > 0 ? 'tone-warn' : 'tone-ok'

  const stageSteps: Array<{
    num: WorkflowStage
    shortLabel: string
    tipTitle: string
    tipDesc: string
  }> = [
    {
      num: 1,
      shortLabel: isEl ? '1. Έργο' : '1. Setup',
      tipTitle: isEl ? 'Έργο, Παροχή & Συστήματα' : 'Project Setup & Specs',
      tipDesc: isEl
        ? 'Εισαγωγή σχεδίων (.dwg/.dxf/.ifc/.pdf), παροχή ΑΗΚ, γείωση, HVAC, Φ/Β & EV.'
        : 'Upload architectural plans and configure supply, earthing, HVAC, PV & EV.',
    },
    {
      num: 2,
      shortLabel: isEl ? '2. Κάτοψη' : '2. CAD',
      tipTitle: isEl ? 'Διαδραστική Κάτοψη CAD' : 'Floorplan CAD Studio',
      tipDesc: isEl
        ? 'Προβολή E-100..E-106, τοποθέτηση συμβόλων IEC, μετακίνηση συσκευών & μετρήσεις.'
        : 'Inspect E-100..E-106 drawings, place IEC symbols, move devices & measure clearances.',
    },
    {
      num: 3,
      shortLabel: isEl ? '3. Πίνακες' : '3. Calcs',
      tipTitle: isEl ? 'Υπολογισμοί & Πίνακες' : 'Calculations & Boards',
      tipDesc: isEl
        ? 'Κυκλώματα BS 7671, μονογραμμικό E-201, όψεις DIN E-204 & έλεγχος ΕΤΕΚ.'
        : 'Circuit schedule, E-201 SLD, DIN-rail boards E-204, selectivity & ETEK flags.',
    },
    {
      num: 4,
      shortLabel: isEl ? '4. BOQ' : '4. Export',
      tipTitle: isEl ? 'Προμέτρηση & Υποβολή' : 'BOQ & EAC Submission',
      tipDesc: isEl
        ? 'Προμέτρηση BOQ (EUR), έντυπο ΑΗΚ Η.Μ.Υ. 58.18-1 και εξαγωγή πακέτου ZIP.'
        : 'EUR Bill of Quantities, EAC Form HMY 58.18-1 and full ZIP pack export.',
    },
  ]

  return (
    <header className="wb-telemetry-bar" aria-label={isEl ? 'Ροή & Τηλεμετρία Μελέτης' : 'Workflow & Telemetry Bar'}>
      {/* Compact 4-stage quick jump */}
      <nav className="wb-stage-rail" aria-label={isEl ? 'Ροή Μελέτης' : 'Workflow Stages'}>
        {stageSteps.map((st) => (
          <RichTooltip key={st.num} title={st.tipTitle} description={st.tipDesc} side="bottom">
            <button
              id={`stageBtn_${st.num}`}
              type="button"
              className={`stage-chip ${activeStage === st.num ? 'active' : ''}`}
              aria-current={activeStage === st.num ? 'page' : undefined}
              onClick={() => onSelectStage(st.num)}
            >
              {st.shortLabel}
            </button>
          </RichTooltip>
        ))}
      </nav>

      {/* Single-line live engineering KPIs */}
      {showTelemetry && (
        <div className="wb-telem-inline" id="telemetryStrip">
          <RichTooltip
            title={isEl ? 'Προτεινόμενη Παροχή ΑΗΚ & Φόρτιση' : 'Recommended Cyprus EAC Supply & Utilization'}
            badge={isEl ? 'ΤΙΜΟΛΟΓΙΟ ΑΗΚ' : 'EAC TARIFF'}
            description={
              isEl
                ? 'Επιλεγμένη βαθμίδα παροχής ΑΗΚ και ποσοστό χρήσης με βάση τη μέγιστη ταυτόχρονη ζήτηση.'
                : 'Selected Cyprus EAC incoming supply tier and utilization based on diversified peak demand.'
            }
            side="bottom"
          >
            <span className="telem-chip telem-navy">
              <span className="telem-k">{isEl ? 'ΠΑΡΟΧΗ' : 'SUPPLY'}</span>
              <strong className="mono" id="kpiSupply">
                {design
                  ? `${design.eac_compliance.recommended_supply_tier}${
                      design.eac_compliance.supply_tier_utilization_pct !== undefined
                        ? ` (${design.eac_compliance.supply_tier_utilization_pct.toFixed(1)}%)`
                        : ''
                    }`
                  : '—'}
              </strong>
            </span>
          </RichTooltip>

          <RichTooltip
            title={isEl ? 'Ταυτόχρονη / Εγκατεστημένη Ισχύς' : 'Diversified vs Connected Total Load'}
            badge="BS 7671 OSG"
            description={
              isEl
                ? 'Μέγιστη αναμενόμενη ισχύς με συντελεστές ετεροχρονισμού vs άθροισμα κυκλωμάτων.'
                : 'Diversified maximum demand after BS 7671 diversity factors vs sum of connected loads.'
            }
            side="bottom"
          >
            <span className="telem-chip">
              <span className="telem-k">{isEl ? 'ΦΟΡΤΙΟ' : 'LOAD'}</span>
              <strong className="mono" id="kpiLoad">
                {design
                  ? `${design.eac_compliance.total_diversified_kva.toFixed(1)}/${design.eac_compliance.total_connected_kva.toFixed(1)} kVA`
                  : '—'}
              </strong>
            </span>
          </RichTooltip>

          <RichTooltip
            title={isEl ? 'Ασυμμετρία Φάσεων & Μήκος Σωληνώσεων' : '3-Phase Imbalance & Routed Cable Length'}
            badge={isEl ? '≤ 10%' : '≤ 10% TARGET'}
            description={
              isEl
                ? 'Ασυμμετρία μεταξύ L1/L2/L3 (στόχος ΑΗΚ ≤ 10%) και συνολικό μήκος καλωδίων/σωληνώσεων.'
                : 'Max phase current spread across L1/L2/L3 (target ≤ 10%) and total routed conduit length.'
            }
            side="bottom"
          >
            <span className="telem-chip">
              <span className="telem-k">{isEl ? 'ΙΣΟΡΡ.' : 'BAL'}</span>
              <strong className="mono" id="kpiBalance">
                {design && spatial
                  ? `${(design.phase_balance?.imbalance_pct ?? 0).toFixed(2)}% · ${spatial.total_conduit_m.toFixed(0)} m`
                  : '—'}
              </strong>
            </span>
          </RichTooltip>

          <RichTooltip
            title={isEl ? 'Προμέτρηση BOQ (Κλικ για Άνοιγμα)' : 'Estimated Cyprus BOQ Total (Click to Open)'}
            badge={isEl ? 'EUR + ΦΠΑ' : 'EUR + VAT'}
            description={
              isEl
                ? 'Ενδεικτικό κόστος υλικών & εργασίας σε EUR. Κάντε κλικ για την αναλυτική προμέτρηση.'
                : 'Estimated Cyprus supply & installation cost in EUR. Click to open the BOQ schedule.'
            }
            side="bottom"
          >
            <button type="button" className="telem-chip telem-chip-btn" onClick={() => onNavigate('boq')}>
              <span className="telem-k">BOQ</span>
              <strong className="mono" id="kpiBoq">
                {design?.boq
                  ? isUnpricedTender
                    ? dict.unpricedTender
                    : `€${design.boq.grand_total_eur.toLocaleString('en-US', {
                        minimumFractionDigits: 0,
                        maximumFractionDigits: 0,
                      })}`
                  : '—'}
              </strong>
            </button>
          </RichTooltip>

          <RichTooltip
            title={isEl ? 'Πύλη Συμμόρφωσης ΕΤΕΚ' : 'ETEK Regulatory Compliance Gate'}
            badge={isEl ? 'Κ / Π / Πλ' : 'B / W / I'}
            description={
              isEl
                ? 'Κ = Κρίσιμα, Π = Προειδοποιήσεις, Πλ = Πληροφοριακές σημειώσεις BS 7671 / ΑΗΚ.'
                : 'B = Blockers, W = Warnings, I = Informative BS 7671 / EAC notes.'
            }
            side="bottom"
          >
            <button
              type="button"
              className={`telem-chip telem-chip-btn ${gateTone}`}
              onClick={() => onNavigate('flags')}
            >
              <span className="telem-k">ETEK</span>
              <strong className="mono" id="kpiGate">
                {design
                  ? isEl
                    ? `${blockers}Κ·${warnings}Π·${infos}Πλ`
                    : `${blockers}B·${warnings}W·${infos}I`
                  : '—'}
              </strong>
            </button>
          </RichTooltip>
        </div>
      )}

      {/* Compact inline Demo badge (zero wasted banner inside the drawing screen) */}
      {showDemoStrip && design && (
        <div className="wb-demo-inline" id="demoStrip">
          <span className="demo-dot" />
          <span
            className="wb-demo-name"
            title={`${dict.demoStripPrefix} ${formatProjectTitle(design.building.project_name, isEl)}`}
          >
            {isEl ? 'Δείγμα' : 'Demo'}
          </span>
          <button
            type="button"
            className="wb-demo-upload-btn"
            onClick={onTriggerFilePicker}
          >
            <IconUpload size={11} />
            <span>{isEl ? 'Ανέβασμα Κάτοψης' : 'Upload Plan'}</span>
          </button>
          <button
            type="button"
            className="wb-demo-link-btn"
            onClick={() => onNavigate('setup')}
          >
            {isEl ? 'Δείγματα' : 'Demos'}
          </button>
          <button
            type="button"
            className="demo-dismiss-btn"
            aria-label={isEl ? 'Απόκρυψη ειδοποίησης δείγματος' : 'Dismiss demo notice'}
            onClick={onDismissDemoBanner}
          >
            ✕
          </button>
        </div>
      )}
    </header>
  )
}
