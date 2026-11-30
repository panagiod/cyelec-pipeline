import { useState } from 'react'
import type { I18nDict } from '../i18n'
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

const LAYER_ROLES = ['auto', 'wall', 'room_label', 'door', 'window', 'db', 'fixture', 'ignore']

interface ProjectSetupStudioProps {
  config: CyElecBootstrapConfig
  dict: I18nDict
  uiLang: 'en' | 'el'
  benchmark: BenchmarkId
  stage: InputStage
  data: SolvePreviewEnvelope | null
  onFilesSelected: (files: File[]) => void
  onClearFiles: () => void
  onSelectDemo: (id: BenchmarkId) => void
  onFloorRowChange: (idx: number, patch: Partial<FloorRowSpec>) => void
  onLayerChoiceChange: (layerName: string, role: string) => void
  onVectorPickChange: (pageNo: number, patch: Partial<VectorPagePick>) => void
  onOpenBlueprintReview: () => void
  onExtractVectorFloors: () => void
  onCopyArchitectEmail: () => void
  onOpenFloorplan: () => void
  onNavigate: (tab: WorkbenchTabId) => void
  onOpenHowToUse: () => void
  onTriggerFilePicker: () => void
}

const DEMO_CARDS: Array<{
  id: BenchmarkId
  badge: string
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
    badge: 'RESIDENTIAL · 1F',
    area: '120 m²',
    supply: '3×60A TT',
    titleEn: '3-Bed Cyprus Apartment',
    titleEl: 'Διαμέρισμα 3 Υπνοδωματίων',
    descEn: '11 rooms, single DB1, Split A/C, electric shutters, EN 12464 lighting & ELV.',
    descEl: '11 χώροι, 1 πίνακας DB1, κλιματισμός Split, ρολά, φωτισμός EN 12464 & ασθενή.',
    tipEn: 'Best starter demo for exploring standard residential circuits, bathroom 3.0 m wet zones, and 10-section BOQ.',
    tipEl: 'Ιδανικό αρχικό δείγμα για τυπικά κυκλώματα κατοικίας, ζώνες λουτρού 3.0m & BOQ.',
  },
  {
    id: 'villa_pv_ev',
    badge: 'SOLAR PV + EV',
    area: '216 m²',
    supply: '3×60A / 80A',
    titleEn: 'Detached Villa + PV & EV',
    titleEl: 'Μονοκατοικία + Φ/Β & EV',
    descEn: '7.5 kVA Solar PV net-metering, 7.4 kW EV wallbox (Type A + 6 mA DC) & SPD.',
    descEl: 'Φ/Β 7.5 kVA, φορτιστής EV 7.4 kW (Τύπου A + 6 mA DC) & απαγωγέας υπερτάσεων.',
    tipEn: 'Demonstrates BS 7671 Section 712 (Solar PV) and Section 722 (EV Charger RDC-DD protection).',
    tipEl: 'Περιλαμβάνει προστασίες Φ/Β (Sec 712) και φορτιστή EV (Sec 722).',
  },
  {
    id: 'villa_2storey',
    badge: 'MULTI-FLOOR MDB',
    area: '228 m²',
    supply: '3×80A TT',
    titleEn: '2-Storey Luxury Villa',
    titleEl: 'Διώροφη Κατοικία 228 m²',
    descEn: 'Multi-floor MDB feeding DB-GF & DB-1F sub-boards, full riser & selectivity.',
    descEl: 'Κύριος πίνακας MDB με υποπίνακες DB-GF & DB-1F, στήλη & επιλεκτικότητα.',
    tipEn: 'Showcases multi-storey vertical riser E-202, sub-main feeders, and multi-board DIN-rail layouts E-204.',
    tipEl: 'Παρουσιάζει κατακόρυφη στήλη E-202 και πολλαπλούς πίνακες DIN E-204.',
  },
  {
    id: 'commercial_office',
    badge: 'COMMERCIAL · CT',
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
  onFilesSelected,
  onClearFiles,
  onSelectDemo,
  onFloorRowChange,
  onLayerChoiceChange,
  onVectorPickChange,
  onOpenBlueprintReview,
  onExtractVectorFloors,
  onCopyArchitectEmail,
  onOpenFloorplan,
  onNavigate,
  onOpenHowToUse,
  onTriggerFilePicker,
}: ProjectSetupStudioProps) {
  const [isDragging, setIsDragging] = useState(false)
  const isEl = uiLang === 'el'

  const acceptExts = ['.DXF']
  if (config.dwgAvailable) acceptExts.push('.DWG')
  if (config.ifcAvailable) acceptExts.push('.IFC (BIM)')
  acceptExts.push('.PDF Vector', '.PDF Scan + OCR')

  const hasUploadedFile = stage.kind !== 'benchmark'
  const uploadedFileSummary = (() => {
    switch (stage.kind) {
      case 'benchmark':
        return ''
      case 'cad_ready':
        return stage.files.length === 1
          ? stage.files[0].name
          : `${stage.files.length} files: ${stage.files.map((f) => f.name).join(', ')}`
      case 'traced_cad_ready':
        return `${stage.sourcePdfName} -> ${stage.files.length} .dxf (${stage.roomCount} rooms)`
      default:
        return stage.file.name
    }
  })()

  const design = data?.result.design

  return (
    <div className="setup-studio" id="projectSetupStudio">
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

      {/* Uploaded File Status + PDF Preflight + Multi-Floor + Layer Wizard */}
      {hasUploadedFile && (
        <div className="settings-card">
          <div className="settings-card-hdr">
            <h3>{isEl ? 'Ενεργό Μεταφορτωμένο Αρχείο' : 'Uploaded Architectural Plan'}</h3>
            <div id="fileStatusRow" className="file-chip">
              <span id="fileStatusTxt" title={uploadedFileSummary}>
                {uploadedFileSummary}
              </span>
              <button
                id="btnClearFiles"
                type="button"
                className="btn btn-secondary btn-xs"
                onClick={onClearFiles}
              >
                {dict.clearFile}
              </button>
            </div>
          </div>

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

          {stage.kind === 'pdf_vector_single' && (
            <div id="cadPreflightAlert" className="alert-card alert-ok">
              <strong>
                {dict.pdfVectorSingleHdr} ({stage.preflight.page_count}p)
              </strong>
              <span>{stage.preflight.recommended_action}</span>
            </div>
          )}

          {stage.kind === 'pdf_vector_multipage' && (
            <div id="cadPreflightAlert" className="alert-card alert-info">
              <strong>
                {dict.pdfVectorMultiHdr} ({stage.preflight.page_count}p)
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
                        P{pg.page_no} ({pg.vector_segments}v)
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
                  type="button"
                  className="btn btn-primary btn-xs"
                  style={{ width: 'auto' }}
                  onClick={onExtractVectorFloors}
                >
                  {dict.extractFloorsSolveBtn}
                </button>
                <button
                  id="btnOpenPdfTracer"
                  type="button"
                  className="btn btn-secondary btn-xs"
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
                {dict.pdfScannedHdr} ({stage.preflight.page_count}p · {countTracedRooms(stage.floors)}{' '}
                rooms)
              </strong>
              <span>{stage.summary || dict.pdfScannedNoRooms}</span>
              <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
                <button
                  id="btnOpenPdfTracer"
                  type="button"
                  className="btn btn-primary btn-xs"
                  style={{ width: 'auto' }}
                  onClick={onOpenBlueprintReview}
                >
                  {dict.pdfOpenReviewBtn}
                </button>
                <button
                  id="btnCopyCadReq"
                  type="button"
                  className="btn btn-secondary btn-xs"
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
                {dict.tracedReadyHdr} ({stage.files.length} floor(s) · {stage.roomCount} rooms)
              </strong>
            </div>
          )}

          {stage.kind === 'pdf_error' && (
            <div id="cadPreflightAlert" className="alert-card alert-err">
              <strong>PDF Error</strong>
              <span>{stage.message}</span>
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
            <details id="layerWizard" className="collapsible-box">
              <summary>
                {dict.layerWizardHdr} ({stage.layers.length})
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
                          {r === 'auto' ? `auto (${layer.inferred_role})` : r}
                        </option>
                      ))}
                    </select>
                  </div>
                ))}
              </div>
            </details>
          )}
        </div>
      )}

      {design && (
        <div className="setup-active-summary">
          <div>
            <span className="setup-active-kicker">
              {stage.kind === 'benchmark'
                ? isEl
                  ? 'ΕΝΕΡΓΟ ΔΕΙΓΜΑ'
                  : 'ACTIVE DEMO PROJECT'
                : isEl
                  ? 'ΕΝΕΡΓΟ ΑΡΧΕΙΟ'
                  : 'ACTIVE UPLOADED PROJECT'}
            </span>
            <strong>
              {design.building.project_name} · {design.building.total_floor_area_m2.toFixed(0)} m² ·{' '}
              {design.building.rooms.length} {isEl ? 'χώροι' : 'rooms'} · {design.circuits.length}{' '}
              {isEl ? 'κυκλώματα' : 'circuits'}
            </strong>
          </div>
          <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
            <button
              type="button"
              className="btn btn-secondary btn-xs"
              onClick={() => onNavigate('supply')}
            >
              {isEl ? 'Ρύθμιση Παροχής →' : 'Configure Supply →'}
            </button>
            <button type="button" className="btn btn-primary btn-xs" onClick={onOpenFloorplan}>
              {isEl ? 'Επεξεργασία Κάτοψης →' : 'Edit on Floorplan →'}
            </button>
          </div>
        </div>
      )}

      {/* 4 Visual Sample Demo Cards + Quick Select */}
      <section className="settings-card">
        <div className="settings-card-hdr">
          <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
            <h3>{dict.setupDemoHdr}</h3>
            <InfoBadge
              title={isEl ? 'Πρότυπα Έργα Κύπρου' : 'Cyprus Sample Benchmark Buildings'}
              badge="DEMO"
              description={
                isEl
                  ? 'Κάθε δείγμα φορτώνει μια πλήρη αρχιτεκτονική κάτοψη και εκτελεί πραγματικό ντετερμινιστικό υπολογισμό BS 7671 & EN 12464-1.'
                  : 'Each sample loads a real architectural DXF and runs the live deterministic BS 7671 & EN 12464-1 engineering pipeline.'
              }
            />
          </div>
          <select
            id="benchmarkSel"
            className="select"
            style={{ width: 'auto', minWidth: '210px' }}
            value={benchmark}
            disabled={hasUploadedFile}
            aria-label={dict.benchmarkLabel}
            onChange={(e) => onSelectDemo(e.target.value as BenchmarkId)}
          >
            <option value="apartment_3bed">{dict.benchApt}</option>
            <option value="villa_pv_ev">{dict.benchVilla}</option>
            <option value="villa_2storey">{dict.benchVilla2}</option>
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
                    <span className="demo-badge mono">{card.badge}</span>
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
            ? 'Συμβουλή: Μπορείτε να αλλάξετε οποιαδήποτε ρύθμιση αργότερα από το αριστερό μενού.'
            : 'Tip: You can revisit Files, Supply, or Building Systems anytime from the left menu.'}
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
