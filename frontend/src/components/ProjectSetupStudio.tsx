import { useState } from 'react'
import type { I18nDict } from '../i18n'
import { formatLayerRole } from '../i18n/labels'
import { countTracedRooms, type InputStage } from '../state/inputPipeline'
import type {
  BenchmarkId,
  CyElecBootstrapConfig,
  FloorRowSpec,
  SolvePreviewEnvelope,
  VectorPagePick,
  WorkbenchTabId,
} from '../types/cyelec'
import { InfoBadge, RichTooltip } from './RichTooltip'

const LAYER_ROLES = ['auto', 'rooms', 'walls', 'doors', 'windows', 'fixtures', 'text', 'db']

interface ProjectSetupStudioProps {
  config: CyElecBootstrapConfig
  dict: I18nDict
  uiLang: 'en' | 'el'
  benchmark: BenchmarkId
  stage: InputStage
  data: SolvePreviewEnvelope | null
  isSolving?: boolean
  hasSolvedUpload?: boolean
  solveError?: string | null
  primaryButtonText?: string
  primaryDisabled?: boolean
  onPrimaryAction?: () => void
  onFilesSelected: (files: File[]) => void
  onClearFiles: () => void
  onSelectDemo: (id: BenchmarkId) => void
  onFloorRowChange: (idx: number, patch: Partial<FloorRowSpec>) => void
  onLayerChoiceChange: (layerName: string, role: string) => void
  onVectorPickChange: (pageNo: number, patch: Partial<VectorPagePick>) => void
  onOpenBlueprintReview: () => void
  onExtractVectorFloors: () => void
  onRunAgentReconstruct?: () => void
  onOpenAgentReview?: () => void
  onDownloadCleanDxf?: () => void
  onCopyArchitectEmail: () => void
  onOpenFloorplan: () => void
  onNavigate: (tab: WorkbenchTabId) => void
  onDownloadZip?: () => void
  onOpenHowToUse: () => void
  onTriggerFilePicker: () => void
}

const DEMO_CARDS: Array<{
  id: BenchmarkId
  badgeEn: string
  badgeEl: string
  area: string
  supply: string
  titleEn: string
  titleEl: string
  descEn: string
  descEl: string
  tipEn: string
  tipEl: string
}> = [
  {
    id: 'apartment_3bed',
    badgeEn: 'RESIDENTIAL · 1F',
    badgeEl: 'ΚΑΤΟΙΚΙΑ · 1 ΟΡ.',
    area: '120 m²',
    supply: '3×60A TT',
    titleEn: '3-Bed Cyprus Apartment',
    titleEl: 'Διαμέρισμα 3 Υπνοδωματίων',
    descEn: '11 rooms, single DB1, Split A/C, electric shutters, EN 12464 lighting & ELV.',
    descEl: '11 χώροι, 1 πίνακας DB1, κλιματισμός Split, ρολά, φωτισμός EN 12464 & ασθενή.',
    tipEn: 'Best starter demo for exploring standard residential circuits, bathroom 3.0 m wet zones, and 10-section BOQ.',
    tipEl: 'Ιδανικό αρχικό δείγμα για τυπικά κυκλώματα κατοικίας, ζώνες λουτρού 3.0 m & BOQ.',
  },
  {
    id: 'villa_pv_ev',
    badgeEn: 'SOLAR PV + EV',
    badgeEl: 'Φ/Β + EV',
    area: '216 m²',
    supply: '3×60A / 80A',
    titleEn: 'Detached Villa + PV & EV',
    titleEl: 'Μονοκατοικία + Φ/Β & EV',
    descEn: '7.5 kVA Solar PV (RES own-consumption), 7.4 kW EV wallbox (Type A + 6 mA DC) & SPD.',
    descEl: 'Φ/Β 7.5 kVA, φορτιστής EV 7.4 kW (Τύπου A + 6 mA DC) & προστασία υπερτάσεων SPD.',
    tipEn: 'Demonstrates BS 7671 Section 712 (Solar PV) and Section 722 (EV Charger RDC-DD protection).',
    tipEl: 'Περιλαμβάνει προστασίες Φ/Β (Τμ. 712) και φορτιστή EV (Τμ. 722).',
  },
  {
    id: 'villa_2storey',
    badgeEn: 'MULTI-FLOOR MDB',
    badgeEl: 'ΠΟΛΥΩΡΟΦΗ · MDB',
    area: '228 m²',
    supply: '3×80A TT',
    titleEn: '2-Storey Luxury Villa',
    titleEl: 'Διώροφη Κατοικία 228 m²',
    descEn: 'Multi-floor MDB feeding DB-GF & DB-1F sub-boards, full riser & selectivity.',
    descEl: 'Κύριος πίνακας MDB με υποπίνακες DB-GF & DB-1F, κατακόρυφη στήλη & επιλεκτικότητα.',
    tipEn: 'Showcases multi-storey vertical riser E-202, sub-main feeders, and multi-board DIN-rail layouts E-204.',
    tipEl: 'Παρουσιάζει κατακόρυφη στήλη E-202 και πολλαπλούς πίνακες DIN E-204.',
  },
  {
    id: 'apartment_block_cyprus',
    badgeEn: 'APARTMENT BLOCK',
    badgeEl: 'ΠΟΛΥΚΑΤΟΙΚΙΑ · ΑΗΚ',
    area: '336 m²',
    supply: 'DB-COM + DB-EV',
    titleEn: 'Cyprus Apartment Block',
    titleEl: 'Πολυκατοικία Κύπρου 336 m²',
    descEn: 'Pilotis parking, EN 81-20 lift, EAC central meter bank, plant room, DB-COM & EPBD DB-EV.',
    descEl: 'Πυλωτή, ανελκυστήρας EN 81-20, πίνακας μετρητών ΑΗΚ, μηχανοστάσιο, DB-COM & DB-EV.',
    tipEn: 'Full Cyprus multi-unit residential building: communal lighting/staircase timer, 3-circuit lift package, EV-ready DB-EV (DLM), fire recall & exterior lighting.',
    tipEl: 'Πλήρης πολυκατοικία Κύπρου: κοινόχρηστα, χρονοδιακόπτης κλιμακοστασίου, ανελκυστήρας EN 81-20, DB-EV (DLM), πυρανίχνευση & εξωτερικός φωτισμός.',
  },
  {
    id: 'commercial_office',
    badgeEn: 'COMMERCIAL · CT',
    badgeEl: 'ΕΜΠΟΡΙΚΟ · CT',
    area: '450 m²',
    supply: '3×200A CT',
    titleEn: 'Commercial Office Floor',
    titleEl: 'Εμπορικό Γραφείο 450 m²',
    descEn: 'CT metering, functional sub-boards, BS 5266 emergency lighting & BS 5839 fire.',
    descEl: 'Μετρητές CT, λειτουργικοί υποπίνακες, φωτισμός ασφαλείας BS 5266 & πυρανίχνευση.',
    tipEn: 'Demonstrates 3×200A CT metering, BS 5266 emergency lighting, BS 5839 fire alarm, and structured Cat6.',
    tipEl: 'Εμπορική παροχή 3×200A CT, φωτισμός ασφαλείας BS 5266 & πυρανίχνευση BS 5839.',
  },
]

export function ProjectSetupStudio({
  config,
  dict,
  uiLang,
  benchmark,
  stage,
  data,
  isSolving = false,
  hasSolvedUpload = false,
  solveError = null,
  primaryButtonText,
  primaryDisabled = false,
  onPrimaryAction,
  onFilesSelected,
  onClearFiles,
  onSelectDemo,
  onFloorRowChange,
  onLayerChoiceChange,
  onVectorPickChange,
  onOpenBlueprintReview,
  onExtractVectorFloors,
  onRunAgentReconstruct,
  onOpenAgentReview,
  onDownloadCleanDxf,
  onCopyArchitectEmail,
  onOpenFloorplan,
  onNavigate,
  onDownloadZip,
  onOpenHowToUse,
  onTriggerFilePicker,
}: ProjectSetupStudioProps) {
  const [isDragging, setIsDragging] = useState(false)
  const isEl = uiLang === 'el'

  const acceptExts = ['.DXF']
  if (config.dwgAvailable) acceptExts.push('.DWG')
  if (config.ifcAvailable) acceptExts.push('.IFC (BIM)')
  acceptExts.push(
    isEl ? '.PDF Διανυσματικό' : '.PDF Vector',
    isEl ? '.PDF Σαρωμένο + OCR' : '.PDF Scan + OCR',
    '.PNG / .JPG',
  )

  const hasUploadedFile = stage.kind !== 'benchmark'
  const uploadedFileSummary = (() => {
    switch (stage.kind) {
      case 'benchmark':
        return ''
      case 'cad_ready':
        return stage.files.length === 1
          ? stage.files[0].name
          : `${stage.files.length} ${isEl ? 'αρχεία' : 'files'}: ${stage.files.map((f) => f.name).join(', ')}`
      case 'traced_cad_ready':
        return `${stage.sourcePdfName} → ${stage.files.length} .dxf (${stage.roomCount} ${isEl ? 'χώροι' : 'rooms'})`
      case 'saved_revision':
        return `${stage.projectName} · v${stage.revisionNumber}`
      default:
        return stage.file.name
    }
  })()

  const design = data?.result.design
  const uploadSolved = hasUploadedFile && hasSolvedUpload && Boolean(design)
  const isBusyStage =
    isSolving ||
    stage.kind === 'inspecting_pdf' ||
    stage.kind === 'pdf_scanned_auto_detecting' ||
    stage.kind === 'agent_reconstructing'

  // Active guided path for uploaded plans (NO competing default demo cards!)
  if (hasUploadedFile) {
    const step2Done = uploadSolved
    const step2Title =
      stage.kind === 'agent_reconstructing'
        ? isEl
          ? 'Ανακατασκευή Κάτοψης AI…'
          : 'AI Plan-to-CAD Reconstruction…'
        : stage.kind === 'agent_review'
          ? isEl
            ? 'Έλεγχος Επικάλυψης AI & Δημιουργία'
            : 'Verify AI Overlay & Generate'
          : stage.kind === 'pdf_vector_multipage'
            ? isEl
              ? 'Επιλογή Ορόφων & Δημιουργία'
              : 'Pick Floor Pages & Generate'
            : stage.kind === 'pdf_scanned_review'
              ? isEl
                ? 'Έλεγχος OCR & Δημιουργία'
                : 'Review Rooms & Generate'
              : isEl
                ? 'Ρυθμίσεις & Δημιουργία'
                : 'Review Options & Generate'

    return (
      <div className="setup-studio" id="projectSetupStudio" data-mode="uploaded">
        {/* Clean 4-Step Upload Guided Progress Bar */}
        <div className="upload-path-card" id="uploadPathCard">
          <div className="upload-path-top">
            <div>
              <div className="page-step-kicker">
                {uploadSolved
                  ? isEl
                    ? 'ΤΟ ΕΡΓΟ ΣΑΣ ΕΙΝΑΙ ΕΤΟΙΜΟ · ΑΚΟΛΟΥΘΗΣΤΕ ΤΑ ΕΠΟΜΕΝΑ ΒΗΜΑΤΑ'
                    : 'YOUR PLAN IS GENERATED · FOLLOW YOUR PROJECT PATH'
                  : isEl
                    ? 'ΚΑΘΟΔΗΓΟΥΜΕΝΗ ΠΟΡΕΙΑ ΜΕΤΑΦΟΡΤΩΣΗΣ'
                    : 'GUIDED UPLOAD WORKFLOW'}
              </div>
              <h2 className="upload-path-title" id="fileStatusTxt" title={uploadedFileSummary}>
                {uploadedFileSummary}
              </h2>
            </div>

            <div id="fileStatusRow" className="upload-path-actions">
              <button
                type="button"
                className="btn btn-secondary btn-xs"
                onClick={onTriggerFilePicker}
              >
                ⬆ {isEl ? 'Αντικατάσταση Αρχείου' : 'Upload Different Plan'}
              </button>
              <button
                id="btnClearFiles"
                type="button"
                className="btn btn-secondary btn-xs"
                onClick={onClearFiles}
              >
                ✕ {dict.clearFile}
              </button>
            </div>
          </div>

          <ol className="upload-stepper" aria-label="Uploaded Plan Steps">
            <li className="u-step is-done">
              <span className="u-step-num">✓</span>
              <div className="u-step-copy">
                <strong>{isEl ? '1. Κάτοψη Φορτώθηκε' : '1. Plan Uploaded'}</strong>
                <span>{isEl ? 'Έτοιμο αρχιτεκτονικό αρχείο' : 'Architectural file loaded'}</span>
              </div>
            </li>
            <li className={`u-step ${step2Done ? 'is-done' : 'is-active'}`}>
              <span className="u-step-num">{step2Done ? '✓' : '2'}</span>
              <div className="u-step-copy">
                <strong>{`2. ${step2Title}`}</strong>
                <span>
                  {step2Done
                    ? isEl
                      ? `${design?.building.rooms.length ?? 0} χώροι · ${design?.circuits.length ?? 0} κυκλώματα`
                      : `${design?.building.rooms.length ?? 0} rooms · ${design?.circuits.length ?? 0} circuits`
                    : isEl
                      ? 'Προαιρετικές ρυθμίσεις & επίλυση'
                      : 'Optional specs, then generate'}
                </span>
              </div>
            </li>
            <li className={`u-step ${step2Done ? 'is-ready' : ''}`}>
              <button
                type="button"
                className="u-step-link"
                disabled={!step2Done}
                onClick={onOpenFloorplan}
              >
                <span className="u-step-num">3</span>
                <div className="u-step-copy">
                  <strong>{isEl ? '3. Ηλεκτρολογικές Κατόψεις' : '3. Electrical Floorplans'}</strong>
                  <span>
                    {isEl ? 'E-100..E-104 & Χάρτης Φωτισμού 2D' : 'E-100..E-104 & Lux Heatmap'}
                  </span>
                </div>
              </button>
            </li>
            <li className={`u-step ${step2Done ? 'is-ready' : ''}`}>
              <button
                type="button"
                className="u-step-link"
                disabled={!step2Done}
                onClick={() => onNavigate('export')}
              >
                <span className="u-step-num">4</span>
                <div className="u-step-copy">
                  <strong>{isEl ? '4. Έλεγχος, BOQ & ZIP' : '4. Verify, BOQ & Export ZIP'}</strong>
                  <span>
                    {isEl ? 'Μονογραμμικό, Πίνακες DIN & ΑΗΚ' : 'SLD, DIN Boards & EAC Form'}
                  </span>
                </div>
              </button>
            </li>
          </ol>
        </div>

        {/* Step 2 Focused Action & Options Card */}
        <div className="settings-card upload-focus-card">
          {stage.kind === 'inspecting_pdf' && (
            <div id="cadPreflightAlert" className="alert-card alert-info">
              <strong>{dict.inspectingPdfBtn}</strong>
              <span>{dict.pdfInspecting}</span>
            </div>
          )}

          {stage.kind === 'pdf_scanned_auto_detecting' && (
            <div id="cadPreflightAlert" className="alert-card alert-info">
              <strong>{dict.autoDetectingPdfBtn}</strong>
              <span>{dict.pdfAutoDetecting}</span>
            </div>
          )}

          {stage.kind === 'agent_reconstructing' && (
            <div id="cadPreflightAlert" className="alert-card alert-info">
              <strong>
                ✨ {dict.agentReconstructingBtn} ({stage.progressPct}%)
              </strong>
              <span>{stage.stepMessage}</span>
              <div
                style={{
                  width: '100%',
                  height: '7px',
                  borderRadius: '999px',
                  background: '#dbeafe',
                  overflow: 'hidden',
                  marginTop: '6px',
                }}
              >
                <div
                  style={{
                    width: `${Math.max(5, Math.min(100, stage.progressPct))}%`,
                    height: '100%',
                    background: '#2563eb',
                    transition: 'width 0.25s ease',
                  }}
                />
              </div>
            </div>
          )}

          {stage.kind === 'agent_review' && (
            <div
              id="cadPreflightAlert"
              className={`alert-card ${stage.result.needs_review ? 'alert-warn' : 'alert-ok'}`}
            >
              <strong>
                ✨{' '}
                {isEl
                  ? `Ανακατασκευή AI Ολοκληρώθηκε (${stage.result.overlays.length} όροφ. · ${stage.result.building.rooms?.length ?? 0} χώροι · ${(stage.result.building.total_floor_area_m2 ?? 0).toFixed(1)} m²)`
                  : `AI Plan-to-CAD Ready (${stage.result.overlays.length} floor(s) · ${stage.result.building.rooms?.length ?? 0} rooms · ${(stage.result.building.total_floor_area_m2 ?? 0).toFixed(1)} m²)`}
              </strong>
              <span>
                {isEl
                  ? `Μέση ευθυγράμμιση τοίχων: ${stage.result.provenance.mean_wall_alignment_pct.toFixed(1)}% · Ελέγξτε την επικάλυψη 50% ή εγκρίνετε απευθείας για ηλεκτρολογικά σχέδια.`
                  : `Mean wall ink alignment: ${stage.result.provenance.mean_wall_alignment_pct.toFixed(1)}% · Inspect the 3-way visual diff or approve straight into BS 7671 electrical plans.`}
              </span>
              <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap', marginTop: '6px' }}>
                {onOpenAgentReview && (
                  <button
                    id="btnOpenAgentOverlayReview"
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={onOpenAgentReview}
                  >
                    🔍 {dict.aiReconstructReviewBtn}
                  </button>
                )}
                {onDownloadCleanDxf && stage.result.recreated_dxf_text && (
                  <button
                    id="btnDownloadAgentCleanDxf"
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={onDownloadCleanDxf}
                  >
                    ⬇ {dict.downloadCleanDxfBtn}
                  </button>
                )}
                {onPrimaryAction && (
                  <button
                    id="btnGenerateUploadedPlan"
                    type="button"
                    className="btn btn-primary btn-sm"
                    style={{ width: 'auto' }}
                    disabled={primaryDisabled || isBusyStage}
                    onClick={onPrimaryAction}
                  >
                    ⚡ {dict.approveAgentPlanBtn} →
                  </button>
                )}
              </div>
            </div>
          )}

          {stage.kind === 'pdf_vector_single' && (
            <div id="cadPreflightAlert" className="alert-card alert-ok">
              <strong>
                {dict.pdfVectorSingleHdr} ({stage.preflight.page_count}
                {isEl ? ' σελ.' : 'p'})
              </strong>
              <span>{stage.preflight.recommended_action}</span>
            </div>
          )}

          {stage.kind === 'pdf_vector_multipage' && (
            <div id="cadPreflightAlert" className="alert-card alert-info">
              <strong>
                {dict.pdfVectorMultiHdr} ({stage.preflight.page_count}
                {isEl ? ' σελ.' : 'p'})
              </strong>
              <span>{dict.pdfVectorMultiSub}</span>
              <div className="pdf-multi-grid">
                {stage.preflight.pages.map((pg) => {
                  const pick = stage.picks.find((p) => p.pageNo === pg.page_no)
                  if (!pick) return null
                  return (
                    <div key={pg.page_no} className="pdf-multi-card">
                      <img src={pg.thumbnail_data_url} alt={`P${pg.page_no}`} />
                      <label className="chk-item">
                        <input
                          type="checkbox"
                          checked={pick.selected}
                          onChange={(e) =>
                            onVectorPickChange(pg.page_no, { selected: e.target.checked })
                          }
                        />
                        {isEl ? `Σελ. ${pg.page_no}` : `P${pg.page_no}`} ({pg.vector_segments}
                        {isEl ? ' δ.' : 'v'})
                      </label>
                      <div className="row2">
                        <input
                          className="input"
                          style={{ padding: '2px 4px', fontSize: '10px' }}
                          value={pick.floor}
                          onChange={(e) => onVectorPickChange(pg.page_no, { floor: e.target.value })}
                        />
                        <input
                          className="input"
                          style={{ padding: '2px 4px', fontSize: '10px' }}
                          type="number"
                          min={1}
                          value={pick.submainM}
                          onChange={(e) =>
                            onVectorPickChange(pg.page_no, {
                              submainM: Number.parseFloat(e.target.value) || 10,
                            })
                          }
                        />
                      </div>
                    </div>
                  )
                })}
              </div>
              <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
                <button
                  id="btnGenerateUploadedPlan"
                  type="button"
                  className="btn btn-primary btn-sm"
                  style={{ width: 'auto' }}
                  disabled={primaryDisabled || isBusyStage}
                  onClick={onExtractVectorFloors}
                >
                  ⚡ {dict.extractFloorsSolveBtn}
                </button>
                <button
                  id="btnOpenPdfTracer"
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={onOpenBlueprintReview}
                >
                  {dict.pdfOpenReviewBtn}
                </button>
              </div>
            </div>
          )}

          {stage.kind === 'pdf_scanned_review' && (
            <div id="cadPreflightAlert" className="alert-card alert-warn">
              <strong>
                {dict.pdfScannedHdr} ({stage.preflight.page_count}
                {isEl ? ' σελ.' : 'p'} · {countTracedRooms(stage.floors)}{' '}
                {isEl ? 'χώροι' : 'rooms'})
              </strong>
              <span>{stage.summary || dict.pdfScannedNoRooms}</span>
              <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
                <button
                  id="btnOpenPdfTracer"
                  type="button"
                  className="btn btn-primary btn-sm"
                  style={{ width: 'auto' }}
                  onClick={onOpenBlueprintReview}
                >
                  {dict.pdfOpenReviewBtn}
                </button>
                {config.agentIngestAvailable && onRunAgentReconstruct && (
                  <button
                    id="btnAiReconstructPlan"
                    type="button"
                    className="btn btn-accent btn-sm"
                    style={{ width: 'auto' }}
                    disabled={isBusyStage}
                    onClick={onRunAgentReconstruct}
                  >
                    ✨ {dict.aiReconstructBtn}
                  </button>
                )}
                {countTracedRooms(stage.floors) > 0 && onPrimaryAction && (
                  <button
                    id="btnGenerateUploadedPlan"
                    type="button"
                    className="btn btn-accent btn-sm"
                    style={{ width: 'auto' }}
                    disabled={primaryDisabled || isBusyStage}
                    onClick={onPrimaryAction}
                  >
                    ⚡ {primaryButtonText || dict.solveBlueprintBtn}
                  </button>
                )}
                <button
                  id="btnCopyCadReq"
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={onCopyArchitectEmail}
                >
                  {dict.pdfCopyEmailBtn}
                </button>
              </div>
            </div>
          )}

          {stage.kind === 'traced_cad_ready' && (
            <div id="cadPreflightAlert" className="alert-card alert-ok">
              <strong>
                {dict.tracedReadyHdr} ({stage.files.length} {isEl ? 'όροφ.' : 'floor(s)'} ·{' '}
                {stage.roomCount} {isEl ? 'χώροι' : 'rooms'})
              </strong>
              {stage.savedReview && (
                <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap', marginTop: '6px' }}>
                  <button
                    id="btnReopenBlueprintReview"
                    type="button"
                    className="btn btn-secondary btn-xs"
                    onClick={onOpenBlueprintReview}
                  >
                    ✎ {isEl ? 'Επεξεργασία Χώρων & Κλίμακας Κάτοψης' : 'Edit Blueprint Rooms & Scale'}
                  </button>
                </div>
              )}
            </div>
          )}

          {stage.kind === 'saved_revision' && (
            <div id="cadPreflightAlert" className="alert-card alert-ok">
              <strong>
                {isEl ? 'Αποθηκευμένη Αναθεώρηση Cloud' : 'Loaded Cloud Revision'}:{' '}
                {stage.projectName} · v{stage.revisionNumber}
              </strong>
              <span>
                {isEl
                  ? 'Μπορείτε να τροποποιήσετε ρυθμίσεις παροχής, συστήματα ή θέσεις συσκευών στην κάτοψη, να επανυπολογίσετε και να εξάγετε νέο πακέτο ZIP ή αναθεώρηση.'
                  : 'You can modify supply specs, building systems, or CAD device placements, recalculate, and export a fresh ZIP pack or save a new revision.'}
              </span>
            </div>
          )}

          {stage.kind === 'pdf_error' && (
            <div id="cadPreflightAlert" className="alert-card alert-err">
              <strong>
                {stage.retryable === false
                  ? isEl
                    ? 'Μη Υποστηριζόμενο Αρχείο'
                    : 'Unsupported File Upload'
                  : isEl
                    ? 'Σφάλμα PDF'
                    : 'PDF Error'}
              </strong>
              <span>{stage.message}</span>
            </div>
          )}

          {solveError && stage.kind !== 'pdf_error' && (
            <div id="uploadErrorAlert" className="alert-card alert-err" role="alert">
              <strong>
                {isEl
                  ? 'Η δημιουργία σχεδίων δεν ολοκληρώθηκε'
                  : 'Plan generation could not complete'}
              </strong>
              <span>{solveError}</span>
            </div>
          )}

          {(stage.kind === 'cad_ready' || stage.kind === 'traced_cad_ready') &&
            stage.floorRows.length > 1 && (
              <div id="multiFloorBox" className="collapsible-box">
                <strong style={{ fontSize: '11.5px', color: 'var(--navy-800)' }}>
                  {dict.multiFloorHdr}
                </strong>
                <div style={{ display: 'flex', flexDirection: 'column', gap: '5px', marginTop: '6px' }}>
                  {stage.floorRows.map((row, idx) => (
                    <div
                      key={`${row.filename}-${idx}`}
                      style={{
                        display: 'grid',
                        gridTemplateColumns: '1fr 80px 80px',
                        gap: '6px',
                        alignItems: 'center',
                        fontSize: '11.5px',
                      }}
                    >
                      <span
                        title={row.filename}
                        style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
                      >
                        {row.filename}
                      </span>
                      <input
                        className="input"
                        style={{ padding: '3px 6px', fontSize: '11.5px' }}
                        value={row.floor}
                        onChange={(e) => onFloorRowChange(idx, { floor: e.target.value })}
                      />
                      <input
                        className="input"
                        style={{ padding: '3px 6px', fontSize: '11.5px' }}
                        type="number"
                        min={1}
                        value={row.submainM}
                        onChange={(e) =>
                          onFloorRowChange(idx, {
                            submainM: Number.parseFloat(e.target.value) || 10,
                          })
                        }
                      />
                    </div>
                  ))}
                </div>
              </div>
            )}

          {stage.kind === 'cad_ready' && stage.layers.length > 0 && (
            <details
              id="layerWizard"
              className="collapsible-box"
              open={Boolean(solveError) || undefined}
            >
              <summary>
                {dict.layerWizardHdr} ({stage.layers.length}{' '}
                {isEl ? 'επίπεδα — αυτόματη ανίχνευση' : 'layers — auto-detected, optional'})
              </summary>
              <div style={{ display: 'flex', flexDirection: 'column', gap: '4px', marginTop: '6px' }}>
                {stage.layers.map((layer) => (
                  <div
                    key={layer.layer_name}
                    style={{
                      display: 'grid',
                      gridTemplateColumns: '1fr 140px',
                      gap: '8px',
                      alignItems: 'center',
                      fontSize: '11.5px',
                    }}
                  >
                    <span
                      title={layer.layer_name}
                      style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
                    >
                      {layer.layer_name} ({layer.entity_count})
                    </span>
                    <select
                      className="select"
                      style={{ padding: '3px 6px', fontSize: '11px' }}
                      value={stage.layerChoices[layer.layer_name] ?? 'auto'}
                      onChange={(e) => onLayerChoiceChange(layer.layer_name, e.target.value)}
                    >
                      {LAYER_ROLES.map((r) => (
                        <option key={r} value={r}>
                          {r === 'auto'
                            ? `${isEl ? 'Αυτόματο' : 'auto'} (${formatLayerRole(layer.inferred_role, isEl)})`
                            : formatLayerRole(r, isEl)}
                        </option>
                      ))}
                    </select>
                  </div>
                ))}
              </div>
            </details>
          )}

          {/* Optional pre-solve engineering settings shortcuts */}
          <div className="upload-optional-row">
            <span className="upload-optional-lbl">
              {isEl ? 'Προαιρετικές Ρυθμίσεις (πριν ή μετά):' : 'Optional specs (before or after):'}
            </span>
            <div className="upload-optional-btns">
              <button
                type="button"
                className="btn btn-secondary btn-xs"
                onClick={() => onNavigate('supply')}
              >
                ⚡ {isEl ? '1Β. Παροχή & Γείωση (TT / Φ/Β)' : '1B. Supply & Earthing (TT / PV)'}
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-xs"
                onClick={() => onNavigate('systems')}
              >
                🏠 {isEl ? '1Γ. Συστήματα (A/C, EV, Πισίνα, KNX)' : '1C. Building Systems (HVAC, EV, Pool)'}
              </button>
            </div>
          </div>

          {/* Primary Action Bar — Unmistakable Next Step */}
          {!uploadSolved &&
            stage.kind !== 'pdf_vector_multipage' &&
            stage.kind !== 'pdf_scanned_review' &&
            stage.kind !== 'agent_review' &&
            !(stage.kind === 'pdf_error' && stage.retryable === false) && (
              <div className="upload-generate-bar">
                <div className="upload-generate-copy">
                  <strong>
                    {isBusyStage
                      ? isEl
                        ? 'Ανάλυση κάτοψης & υπολογισμός ηλεκτρολογικής μελέτης…'
                        : 'Analyzing architectural geometry & sizing BS 7671 circuits…'
                      : isEl
                        ? 'Έτοιμο για αυτόματη δημιουργία ηλεκτρολογικών σχεδίων'
                        : 'Ready to generate your complete BS 7671 / Cyprus EAC design'}
                  </strong>
                  <span>
                    {isEl
                      ? 'Θα παραχθούν αυτόματα οι κατόψεις E-100..E-104, μονογραμμικό E-201, όψεις πινάκων DIN E-204 & προμέτρηση BOQ.'
                      : 'Generates E-100..E-104 electrical layouts, 2D Lux Heatmap, E-201 SLD, E-204 DIN boards, and Cyprus EUR BOQ.'}
                  </span>
                </div>
                <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap', alignItems: 'center' }}>
                  {config.agentIngestAvailable &&
                    onRunAgentReconstruct &&
                    stage.kind !== 'saved_revision' &&
                    stage.kind !== 'agent_reconstructing' && (
                      <button
                        id="btnAiReconstructPlan"
                        type="button"
                        className="btn btn-secondary btn-sm"
                        disabled={isBusyStage}
                        onClick={onRunAgentReconstruct}
                      >
                        ✨ {dict.aiReconstructBtn}
                      </button>
                    )}
                  {onPrimaryAction && (
                    <button
                      id="btnGenerateUploadedPlan"
                      type="button"
                      className="btn btn-primary"
                      style={{ width: 'auto', padding: '10px 20px', fontSize: '13.5px' }}
                      disabled={primaryDisabled || isBusyStage}
                      onClick={onPrimaryAction}
                    >
                      {isBusyStage
                        ? dict.solvingBtn
                        : `⚡ ${primaryButtonText || dict.generatePlansBtn} →`}
                    </button>
                  )}
                </div>
              </div>
            )}

          {uploadSolved && design && (
            <div className="setup-active-summary">
              <div>
                <span className="setup-active-kicker">
                  ✓ {isEl ? 'Η ΜΕΛΕΤΗ ΣΑΣ ΟΛΟΚΛΗΡΩΘΗΚΕ' : 'YOUR ELECTRICAL DESIGN IS READY'}
                </span>
                <strong>
                  {design.building.project_name} · {design.building.total_floor_area_m2.toFixed(0)}{' '}
                  m² · {design.building.rooms.length} {isEl ? 'χώροι' : 'rooms'} ·{' '}
                  {design.circuits.length} {isEl ? 'κυκλώματα' : 'circuits'}
                </strong>
              </div>
              <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
                <button type="button" className="btn btn-primary btn-sm" onClick={onOpenFloorplan}>
                  {isEl ? 'Άνοιγμα Κατόψεων E-100 →' : 'Open Electrical Floorplans →'}
                </button>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => onNavigate('circuits')}
                >
                  {isEl ? 'Κυκλώματα & Μονογραμμικό →' : 'Circuits & SLD →'}
                </button>
                {onDownloadZip && (
                  <button type="button" className="btn btn-secondary btn-sm" onClick={onDownloadZip}>
                    ⬇ {dict.downloadZipBtn}
                  </button>
                )}
              </div>
            </div>
          )}
        </div>

        {/* Subtle return link — NO distracting demo cards on screen! */}
        <div className="page-flow-footer">
          <span style={{ fontSize: '12px', color: 'var(--slate-500)' }}>
            {isEl
              ? 'Εργάζεστε αποκλειστικά στο δικό σας αρχείο. Για επιστροφή στα δείγματα Κύπρου, πατήστε «Εκκαθάριση».'
              : 'Working exclusively on your uploaded plan (sample demos hidden). Click Clear File above to browse sample demos.'}
          </span>
          <button type="button" className="btn btn-secondary btn-xs" onClick={onOpenHowToUse}>
            ? {dict.howToUseBtn}
          </button>
        </div>
      </div>
    )
  }

  // Starter / Demo Mode (no uploaded plan yet)
  return (
    <div className="setup-studio" id="projectSetupStudio" data-mode="starter">
      {/* Step 1A Page Header */}
      <div className="page-hdr-card">
        <div>
          <div className="page-step-kicker">
            {isEl ? 'ΒΗΜΑ 1Α ΑΠΟ 4 · ΑΡΧΕΙΑ & ΚΑΤΟΨΕΙΣ' : 'STEP 1A OF 4 · FILES & ARCHITECTURAL PLANS'}
          </div>
          <h2>{dict.setupHeroTitle}</h2>
          <p>{dict.setupHeroSub}</p>
        </div>
        <div className="page-hdr-actions">
          <button
            type="button"
            className="btn btn-primary btn-sm"
            onClick={onOpenFloorplan}
            disabled={!data}
          >
            {dict.setupOpenCanvasBtn}
          </button>
          <button type="button" className="btn btn-secondary btn-sm" onClick={onOpenHowToUse}>
            ? {dict.howToUseBtn}
          </button>
        </div>
      </div>

      {/* Big Drag & Drop Uploader */}
      <div
        id="setupDropzone"
        className={`setup-dropzone ${isDragging ? 'is-dragging' : ''}`}
        role="button"
        tabIndex={0}
        onClick={onTriggerFilePicker}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault()
            onTriggerFilePicker()
          }
        }}
        onDragOver={(e) => {
          e.preventDefault()
          setIsDragging(true)
        }}
        onDragLeave={() => setIsDragging(false)}
        onDrop={(e) => {
          e.preventDefault()
          setIsDragging(false)
          const files = Array.from(e.dataTransfer.files)
          if (files.length > 0) onFilesSelected(files)
        }}
      >
        <div className="setup-drop-icon" aria-hidden="true">
          ⬆
        </div>
        <div className="setup-drop-main">
          <strong>{dict.setupDropTitle}</strong>
          <span>{dict.setupDropSub}</span>
          <div className="setup-fmt-row">
            {acceptExts.map((fmt) => (
              <span key={fmt} className="fmt-chip">
                {fmt}
              </span>
            ))}
          </div>
        </div>
        <span className="btn btn-accent btn-sm">
          {isEl ? 'Επιλογή Αρχείων' : 'Choose Plan Files'}
        </span>
      </div>

      {/* 4 Visual Sample Demo Cards (ONLY shown when no user plan is uploaded) */}
      <section className="settings-card" id="demoSamplesSection">
        <div className="settings-card-hdr">
          <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
            <h3>{dict.setupDemoHdr}</h3>
            <InfoBadge
              title={isEl ? 'Πρότυπα Έργα Κύπρου' : 'Cyprus Sample Benchmark Buildings'}
              badge={isEl ? 'ΔΕΙΓΜΑ' : 'DEMO'}
              description={
                isEl
                  ? 'Κάθε δείγμα φορτώνει μια πλήρη αρχιτεκτονική κάτοψη και εκτελεί πραγματικό ντετερμινιστικό υπολογισμό BS 7671 & EN 12464-1. Εξαφανίζονται αυτόματα μόλις ανεβάσετε τη δική σας κάτοψη.'
                  : 'Each sample loads a real architectural DXF and runs the live BS 7671 & EN 12464-1 pipeline. Sample demos automatically disappear the moment you upload your own plan.'
              }
            />
          </div>
          <select
            id="benchmarkSel"
            className="select"
            style={{ width: 'auto', minWidth: '210px' }}
            value={benchmark}
            aria-label={dict.benchmarkLabel}
            onChange={(e) => onSelectDemo(e.target.value as BenchmarkId)}
          >
            <option value="apartment_3bed">{dict.benchApt}</option>
            <option value="villa_pv_ev">{dict.benchVilla}</option>
            <option value="villa_2storey">{dict.benchVilla2}</option>
            <option value="apartment_block_cyprus">{dict.benchAptBlock}</option>
            <option value="commercial_office">{dict.benchOffice}</option>
          </select>
        </div>

        <div className="demo-cards-grid">
          {DEMO_CARDS.map((card) => {
            const isActive = stage.kind === 'benchmark' && benchmark === card.id
            return (
              <RichTooltip
                key={card.id}
                title={isEl ? card.titleEl : card.titleEn}
                badge={card.supply}
                description={isEl ? card.tipEl : card.tipEn}
                impact={isEl ? 'Κλικ για άμεση φόρτωση & υπολογισμό.' : 'Click to load & solve immediately.'}
              >
                <button
                  type="button"
                  className={`demo-card ${isActive ? 'active' : ''}`}
                  data-demo-card={card.id}
                  onClick={() => onSelectDemo(card.id)}
                >
                  <div className="demo-card-top">
                    <span className="demo-badge mono">
                      {isEl ? card.badgeEl : card.badgeEn}
                    </span>
                    <span className="demo-meta mono">
                      {card.area} · {card.supply}
                    </span>
                  </div>
                  <strong>{isEl ? card.titleEl : card.titleEn}</strong>
                  <p>{isEl ? card.descEl : card.descEn}</p>
                </button>
              </RichTooltip>
            )
          })}
        </div>
      </section>

      {/* Guided Step Footer */}
      <div className="page-flow-footer">
        <span style={{ fontSize: '12px', color: 'var(--slate-500)' }}>
          {isEl
            ? 'Συμβουλή: Ανεβάστε τη δική σας κάτοψη παραπάνω για να ξεκινήσετε ένα καθαρό έργο χωρίς δείγματα.'
            : 'Tip: Upload your own floor plan above to dismiss sample demos and start your guided project.'}
        </span>
        <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={() => onNavigate('supply')}
          >
            {isEl ? 'Επόμενο: Παροχή & Κανονισμοί →' : 'Next: Supply & Standards →'}
          </button>
          <button type="button" className="btn btn-accent btn-sm" onClick={onOpenFloorplan}>
            {isEl ? 'Μετάβαση στις Κατόψεις CAD →' : 'Go to CAD Floorplans →'}
          </button>
        </div>
      </div>
    </div>
  )
}
