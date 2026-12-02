import type { I18nDict } from '../i18n'
import { RichTooltip } from './RichTooltip'

export type WorkflowStage = 0 | 1 | 2 | 3 | 4

interface HeaderProps {
  uiLang: 'en' | 'el'
  dict: I18nDict
  activeStage: WorkflowStage
  hasUploadedFile?: boolean
  hasSolvedUpload?: boolean
  canUndo: boolean
  canRedo: boolean
  primaryButtonText: string
  primaryDisabled: boolean
  pendingCount: number
  isDownloading: boolean
  downloadDisabled: boolean
  showInspector: boolean
  onSelectStage: (stage: WorkflowStage) => void
  onUndo: () => void
  onRedo: () => void
  onPrimaryAction: () => void
  onDownloadZip: () => void
  onToggleInspector: () => void
  onOpenHowToUse: () => void
}

export function Header({
  uiLang,
  dict,
  activeStage,
  hasUploadedFile = false,
  hasSolvedUpload = false,
  canUndo,
  canRedo,
  primaryButtonText,
  primaryDisabled,
  pendingCount,
  isDownloading,
  downloadDisabled,
  showInspector,
  onSelectStage,
  onUndo,
  onRedo,
  onPrimaryAction,
  onDownloadZip,
  onToggleInspector,
  onOpenHowToUse,
}: HeaderProps) {
  const isEl = uiLang === 'el'
  const needsFirstSolve = hasUploadedFile && !hasSolvedUpload && !primaryDisabled

  const stageSteps: Array<{
    num: WorkflowStage
    label: string
    tipTitle: string
    tipDesc: string
    badge: string
  }> = [
    {
      num: 1,
      label: dict.stage1,
      badge: isEl ? 'ΒΗΜΑ 1' : 'STEP 1',
      tipTitle: isEl ? 'Βήμα 1 · Έργο, Παροχή & Συστήματα' : 'Step 1 · Project Files, Supply & Systems',
      tipDesc: isEl
        ? 'Ανεβάστε αρχιτεκτονικά σχέδια (.dwg/.dxf/.ifc/.pdf), ορίστε παροχή ΑΗΚ, γείωση TT/TN-S, κλιματισμό, Φ/Β & EV.'
        : 'Upload architectural plans (.dwg/.dxf/.ifc/.pdf), choose EAC supply/earthing standards, and configure HVAC, Solar PV & EV.',
    },
    {
      num: 2,
      label: dict.stage2,
      badge: isEl ? 'ΒΗΜΑ 2' : 'STEP 2',
      tipTitle: isEl ? 'Βήμα 2 · Διαδραστική Κάτοψη CAD' : 'Step 2 · Interactive Floorplan CAD Studio',
      tipDesc: isEl
        ? 'Επιθεωρήστε E-100..E-104, τον Χάρτη Φωτισμού 2D (Lux), τοποθετήστε σύμβολα IEC, μετακινήστε συσκευές ή ελέγξτε τη ζώνη 3.0 m.'
        : 'Work on E-100..E-104 drawings and 2D Lux Heatmap, place IEC 60617 symbols, relocate boards, and measure 3.0 m clearances.',
    },
    {
      num: 3,
      label: dict.stage3,
      badge: isEl ? 'ΒΗΜΑ 3' : 'STEP 3',
      tipTitle: isEl ? 'Βήμα 3 · Υπολογισμοί BS 7671 & Πίνακες' : 'Step 3 · BS 7671 Calculations & Boards',
      tipDesc: isEl
        ? 'Ελέγξτε κυκλώματα, τριφασική ισορροπία, μονογραμμικό E-201, όψεις DIN E-204, επιλεκτικότητα E-203 & έλεγχο ΕΤΕΚ.'
        : 'Verify circuit sizing, 3-phase balance, E-201 SLD, E-204 DIN-rail boards, E-203 selectivity curves, and ETEK compliance flags.',
    },
    {
      num: 4,
      label: dict.stage4,
      badge: isEl ? 'ΒΗΜΑ 4' : 'STEP 4',
      tipTitle: isEl ? 'Βήμα 4 · Προμέτρηση BOQ & Υποβολή ΑΗΚ' : 'Step 4 · BOQ, EAC Form & Submission ZIP',
      tipDesc: isEl
        ? 'Δείτε την προμέτρηση σε EUR (ΦΠΑ ή κενές τιμές), συμπληρώστε το έντυπο ΑΗΚ Η.Μ.Υ. 58.18-1 και κατεβάστε το πακέτο ZIP.'
        : 'Review Cyprus EUR BOQ (priced or blank tender), fill EAC Form HMY 58.18-1 & firm stamp, and export the full submission ZIP.',
    },
  ]

  return (
    <header className="wb-header">
      <div className="wb-hdr-left">
        <nav className="wb-stepper" aria-label={isEl ? 'Βήματα Μελέτης' : 'Workflow Steps'}>
          {stageSteps.map((st, idx) => (
            <div key={st.num} className="step-crumb-wrap">
              <RichTooltip
                title={st.tipTitle}
                description={st.tipDesc}
                badge={st.badge}
                side="bottom"
              >
                <button
                  id={`stageBtn_${st.num}`}
                  type="button"
                  className={`step-pill ${activeStage === st.num ? 'active' : ''}`}
                  onClick={() => onSelectStage(st.num)}
                >
                  {st.label}
                </button>
              </RichTooltip>
              {idx < stageSteps.length - 1 && (
                <span className="step-arrow" aria-hidden="true">
                  ›
                </span>
              )}
            </div>
          ))}
        </nav>
      </div>

      <div className="wb-hdr-right">
        <div className="hdr-undo-group" role="group" aria-label={isEl ? 'Ιστορικό' : 'History'}>
          <RichTooltip
            title={dict.undoBtn}
            badge="Ctrl+Z"
            description={
              isEl
                ? 'Αναίρεση της τελευταίας αλλαγής συμβόλου, χώρου ή κυκλώματος.'
                : 'Revert the last CAD placement, move, room override, or circuit edit.'
            }
            side="bottom"
          >
            <button
              id="btnUndo"
              type="button"
              className="hdr-icon-btn"
              disabled={!canUndo}
              aria-label={dict.undoBtn}
              onClick={onUndo}
            >
              ↶
            </button>
          </RichTooltip>
          <RichTooltip
            title={dict.redoBtn}
            badge="Ctrl+Y"
            description={
              isEl
                ? 'Επανάληψη της τελευταίας αναιρεμένης αλλαγής.'
                : 'Re-apply the most recently undone CAD or engineering edit.'
            }
            side="bottom"
          >
            <button
              id="btnRedo"
              type="button"
              className="hdr-icon-btn"
              disabled={!canRedo}
              aria-label={dict.redoBtn}
              onClick={onRedo}
            >
              ↷
            </button>
          </RichTooltip>
        </div>

        <RichTooltip
          title={
            needsFirstSolve
              ? isEl
                ? 'Δημιουργία Ηλεκτρολογικών Σχεδίων για το Αρχείο σας'
                : 'Generate Electrical Plans for Your Uploaded Plan'
              : isEl
                ? 'Επανυπολογισμός Ηλεκτρολογικής Μελέτης'
                : 'Recalculate Complete Electrical Design'
          }
          badge="BS 7671"
          description={
            isEl
              ? 'Εκτελεί τον ντετερμινιστικό υπολογισμό BS 7671 & EN 12464-1 εφαρμόζοντας όλες τις ρυθμίσεις και τις αλλαγές CAD.'
              : 'Runs the deterministic BS 7671 & EN 12464-1 solver with your latest settings, custom symbols, moved devices, and breaker overrides.'
          }
          impact={
            isEl
              ? 'Ανανεώνει όλα τα σχέδια E-100..E-301, τις διατομές καλωδίων και το BOQ.'
              : 'Refreshes all 12 drawing sheets, cable sizing, fault checks, and BOQ totals.'
          }
          side="bottom"
        >
          <button
            id="btnRunSolve"
            type="button"
            className={`hdr-cta-primary ${pendingCount > 0 || needsFirstSolve ? 'has-pending' : ''}`}
            disabled={primaryDisabled}
            onClick={onPrimaryAction}
          >
            {primaryButtonText}
          </button>
        </RichTooltip>

        <RichTooltip
          title={isEl ? 'Εξαγωγή Πλήρους Πακέτου Υποβολής (.ZIP)' : 'Export Complete Submission Pack (.ZIP)'}
          badge="12 PDF + DXF + XLSX"
          description={
            isEl
              ? 'Κατεβάζει ένα αρχείο ZIP με 12 σχέδια PDF A3, επεξεργάσιμο .dxf, προμέτρηση Excel BOQ, τεύχος υπολογισμών ΕΤΕΚ και έντυπο ΑΗΚ Η.Μ.Υ. 58.18-1.'
              : 'Downloads a single ZIP bundle containing 12 A3 PDF sheets, editable AutoCAD .dxf, Excel BOQ, ETEK calculation report, and Cyprus EAC Form HMY 58.18-1.'
          }
          side="bottom"
        >
          <button
            id="btnDownloadZip"
            type="button"
            className="hdr-link"
            disabled={downloadDisabled}
            onClick={onDownloadZip}
          >
            ⬇ {isDownloading ? dict.downloadingZipBtn : dict.downloadZipBtn}
          </button>
        </RichTooltip>

        <RichTooltip
          title={isEl ? 'Οδηγός Γρήγορης Εκκίνησης & Συντομεύσεων' : '4-Step Quick Start & Keyboard Shortcuts'}
          badge={isEl ? 'ΟΔΗΓΟΣ' : 'GUIDE'}
          description={
            isEl
              ? 'Ανοίγει έναν συνοπτικό οδηγό με τα 4 βήματα μελέτης και όλα τα πλήκτρα CAD (V, H, A, M, R, Space).'
              : 'Opens an illustrated 4-step workflow guide plus all interactive CAD shortcuts (V, H, A, M, R, Space).'
          }
          side="bottom"
        >
          <button
            id="btnHowToUse"
            type="button"
            className="hdr-link"
            onClick={onOpenHowToUse}
          >
            ? {dict.howToUseBtn}
          </button>
        </RichTooltip>

        <RichTooltip
          title={isEl ? 'Πάνελ Ιδιοτήτων (Δεξιά)' : 'Toggle Right Properties Inspector'}
          badge={isEl ? 'ΙΔΙΟΤΗΤΕΣ' : 'INSPECTOR'}
          description={
            isEl
              ? 'Εμφανίζει ή αποκρύπτει το δεξί πάνελ ιδιοτήτων για επιλεγμένους χώρους, συσκευές, κυκλώματα και κάρτες BS 7671.'
              : 'Show or hide the right-hand contextual Inspector panel for rooms, devices, circuits, and BS 7671 calculation cards.'
          }
          side="bottom"
        >
          <button
            id="btnToggleInspector"
            type="button"
            className={`hdr-link ${showInspector ? 'is-on' : ''}`}
            onClick={onToggleInspector}
          >
            ◧ {dict.toggleInspector}
          </button>
        </RichTooltip>
      </div>
    </header>
  )
}
