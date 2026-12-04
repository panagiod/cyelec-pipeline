import type { ReactNode } from 'react'
import type { I18nDict } from '../i18n'
import {
  IconBoq,
  IconExportZip,
  IconFloorplan,
  IconFolderPlan,
  IconHelpCircle,
  IconInspector,
  IconRecalc,
  IconRedo,
  IconSld,
  IconUndo,
} from './CadIcons'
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
    icon: ReactNode
    label: string
    tipTitle: string
    tipDesc: string
  }> = [
    {
      num: 1,
      icon: <IconFolderPlan size={14} />,
      label: dict.stage1,
      tipTitle: isEl ? 'Έργο, Παροχή & Συστήματα' : 'Project Setup & Specs',
      tipDesc: isEl
        ? 'Εισαγωγή σχεδίων (.dwg/.dxf/.ifc/.pdf), παροχή ΑΗΚ, γείωση, HVAC, Φ/Β & EV.'
        : 'Upload architectural plans and configure supply, earthing, HVAC, PV & EV.',
    },
    {
      num: 2,
      icon: <IconFloorplan size={14} />,
      label: dict.stage2,
      tipTitle: isEl ? 'Διαδραστική Κάτοψη CAD' : 'Floorplan CAD Studio',
      tipDesc: isEl
        ? 'Προβολή E-100..E-106, τοποθέτηση συμβόλων IEC, μετακίνηση συσκευών & μετρήσεις.'
        : 'Inspect E-100..E-106 drawings, place IEC symbols, move devices & measure clearances.',
    },
    {
      num: 3,
      icon: <IconSld size={14} />,
      label: dict.stage3,
      tipTitle: isEl ? 'Υπολογισμοί & Πίνακες' : 'Calculations & Boards',
      tipDesc: isEl
        ? 'Κυκλώματα BS 7671, μονογραμμικό E-201, όψεις DIN E-204 & έλεγχος ΕΤΕΚ.'
        : 'Circuit schedule, E-201 SLD, DIN-rail boards E-204, selectivity & ETEK flags.',
    },
    {
      num: 4,
      icon: <IconBoq size={14} />,
      label: dict.stage4,
      tipTitle: isEl ? 'Προμέτρηση & Υποβολή' : 'BOQ & EAC Submission',
      tipDesc: isEl
        ? 'Προμέτρηση BOQ (EUR), έντυπο ΑΗΚ Η.Μ.Υ. 58.18-1 και εξαγωγή πακέτου ZIP.'
        : 'EUR Bill of Quantities, EAC Form HMY 58.18-1 and full ZIP pack export.',
    },
  ]

  return (
    <header className="wb-header cad-ribbon" aria-label={isEl ? 'Κορδέλα Εργαλείων' : 'Engineering Ribbon'}>
      <div className="wb-hdr-left">
        <div className="ribbon-panel">
          <nav className="wb-stepper" aria-label={isEl ? 'Ροή Μελέτης' : 'Workflow Ribbon'}>
            {stageSteps.map((st) => (
              <RichTooltip key={st.num} title={st.tipTitle} description={st.tipDesc} side="bottom">
                <button
                  id={`stageBtn_${st.num}`}
                  type="button"
                  className={`step-pill ${activeStage === st.num ? 'active' : ''}`}
                  aria-current={activeStage === st.num ? 'page' : undefined}
                  onClick={() => onSelectStage(st.num)}
                >
                  <span className="ribbon-btn-ico">{st.icon}</span>
                  <span>{st.label}</span>
                </button>
              </RichTooltip>
            ))}
          </nav>
          <span className="ribbon-panel-lbl">{isEl ? 'Ροή Μελέτης' : 'Workflow'}</span>
        </div>
      </div>

      <div className="wb-hdr-right">
        <div className="ribbon-panel">
          <div className="hdr-undo-group" role="group" aria-label={isEl ? 'Ιστορικό' : 'History'}>
            <RichTooltip
              title={dict.undoBtn}
              badge="Ctrl+Z"
              description={
                isEl ? 'Αναίρεση τελευταίας αλλαγής CAD ή κυκλώματος.' : 'Revert the last CAD or circuit edit.'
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
                <IconUndo size={14} />
              </button>
            </RichTooltip>
            <RichTooltip
              title={dict.redoBtn}
              badge="Ctrl+Y"
              description={
                isEl ? 'Επανάληψη αναιρεμένης αλλαγής.' : 'Re-apply the last undone edit.'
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
                <IconRedo size={14} />
              </button>
            </RichTooltip>
          </div>
          <span className="ribbon-panel-lbl">{isEl ? 'Ιστορικό' : 'History'}</span>
        </div>

        <span className="ribbon-divider" aria-hidden="true" />

        <div className="ribbon-panel">
          <div className="ribbon-panel-row">
            <RichTooltip
              title={
                needsFirstSolve
                  ? isEl
                    ? 'Δημιουργία Ηλεκτρολογικών Σχεδίων'
                    : 'Generate Electrical Plans'
                  : isEl
                    ? 'Επανυπολογισμός Μελέτης'
                    : 'Recalculate Design'
              }
              badge="BS 7671"
              description={
                isEl
                  ? 'Εφαρμόζει όλες τις ρυθμίσεις και ενημερώνει σχέδια, καλώδια & BOQ.'
                  : 'Runs the deterministic BS 7671 solver and refreshes all sheets, sizing & BOQ.'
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
                <IconRecalc size={13} />
                <span>{primaryButtonText}</span>
              </button>
            </RichTooltip>

            <RichTooltip
              title={isEl ? 'Εξαγωγή Πακέτου Υποβολής (.ZIP)' : 'Export Submission Pack (.ZIP)'}
              badge="PDF · DXF · XLSX"
              description={
                isEl
                  ? 'Κατεβάζει όλα τα σχέδια A3 PDF, .dxf, Excel BOQ & έντυπο ΑΗΚ Η.Μ.Υ. 58.18-1.'
                  : 'Downloads all A3 PDFs, editable .dxf, Excel BOQ & EAC Form HMY 58.18-1.'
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
                <IconExportZip size={13} />
                <span>{isDownloading ? dict.downloadingZipBtn : dict.downloadZipBtn}</span>
              </button>
            </RichTooltip>
          </div>
          <span className="ribbon-panel-lbl">{isEl ? 'Επίλυση & Εξαγωγή' : 'Solve & Output'}</span>
        </div>

        <span className="ribbon-divider" aria-hidden="true" />

        <div className="ribbon-panel">
          <div className="ribbon-panel-row">
            <RichTooltip
              title={isEl ? 'Πάνελ Ιδιοτήτων' : 'Properties Inspector'}
              description={
                isEl
                  ? 'Εμφάνιση ή απόκρυψη ιδιοτήτων χώρου, συσκευής & κυκλώματος.'
                  : 'Show or hide the right-hand contextual Properties panel.'
              }
              side="bottom"
            >
              <button
                id="btnToggleInspector"
                type="button"
                className={`hdr-link ${showInspector ? 'is-on' : ''}`}
                aria-pressed={showInspector}
                onClick={onToggleInspector}
              >
                <IconInspector size={13} />
                <span>{dict.toggleInspector}</span>
              </button>
            </RichTooltip>

            <RichTooltip
              title={isEl ? 'Γρήγορος Οδηγός & Συντομεύσεις' : 'Quick Start & Shortcuts'}
              description={
                isEl
                  ? 'Σύνοψη 4 βημάτων και συντομεύσεις CAD (V, H, A, M, R, Space).'
                  : '4-step workflow overview and CAD shortcuts (V, H, A, M, R, Space).'
              }
              side="bottom"
            >
              <button
                id="btnHowToUse"
                type="button"
                className="hdr-link"
                onClick={onOpenHowToUse}
              >
                <IconHelpCircle size={13} />
                <span>{dict.howToUseBtn}</span>
              </button>
            </RichTooltip>
          </div>
          <span className="ribbon-panel-lbl">{isEl ? 'Παράθυρα' : 'Panels'}</span>
        </div>
      </div>
    </header>
  )
}
