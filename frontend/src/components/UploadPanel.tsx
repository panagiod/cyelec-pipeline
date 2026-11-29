import { useRef } from 'react'
import type { I18nDict } from '../i18n'
import { countTracedRooms, type InputStage } from '../state/inputPipeline'
import type { BenchmarkId, CyElecBootstrapConfig, FloorRowSpec, VectorPagePick } from '../types/cyelec'

const LAYER_ROLES = ['auto', 'wall', 'room_label', 'door', 'window', 'db', 'fixture', 'ignore']

interface UploadPanelProps {
  config: CyElecBootstrapConfig
  dict: I18nDict
  stage: InputStage
  benchmark: BenchmarkId
  onBenchmarkChange: (id: BenchmarkId) => void
  onFilesSelected: (files: File[]) => void
  onClearFiles: () => void
  onFloorRowChange: (idx: number, patch: Partial<FloorRowSpec>) => void
  onLayerChoiceChange: (layerName: string, role: string) => void
  onVectorPickChange: (pageNo: number, patch: Partial<VectorPagePick>) => void
  onOpenBlueprintReview: () => void
  onExtractVectorFloors: () => void
  onCopyArchitectEmail: () => void
}

export function UploadPanel({
  config,
  dict,
  stage,
  benchmark,
  onBenchmarkChange,
  onFilesSelected,
  onClearFiles,
  onFloorRowChange,
  onLayerChoiceChange,
  onVectorPickChange,
  onOpenBlueprintReview,
  onExtractVectorFloors,
  onCopyArchitectEmail,
}: UploadPanelProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null)

  const acceptExts = ['.dxf']
  if (config.dwgAvailable) acceptExts.push('.dwg')
  if (config.ifcAvailable) acceptExts.push('.ifc')
  acceptExts.push('.pdf')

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

  const handleClear = () => {
    if (fileInputRef.current) fileInputRef.current.value = ''
    onClearFiles()
  }

  return (
    <section aria-label={dict.secInput}>
      <div className="sec-hdr">{dict.secInput}</div>

      <label className="field-label" htmlFor="benchmarkSel">
        {dict.benchmarkLabel}
      </label>
      <select
        id="benchmarkSel"
        className="select"
        value={benchmark}
        disabled={hasUploadedFile}
        onChange={(e) => onBenchmarkChange(e.target.value as BenchmarkId)}
      >
        <option value="apartment_3bed">{dict.benchApt}</option>
        <option value="villa_pv_ev">{dict.benchVilla}</option>
        <option value="villa_2storey">{dict.benchVilla2}</option>
        <option value="commercial_office">{dict.benchOffice}</option>
      </select>

      <label className="field-label" htmlFor="dxfFile">
        {dict.uploadLabel} ({acceptExts.join(' / ')})
      </label>
      <input
        ref={fileInputRef}
        id="dxfFile"
        type="file"
        className="input"
        accept={acceptExts.join(',')}
        multiple
        onChange={(e) => {
          const list = e.target.files ? Array.from(e.target.files) : []
          if (list.length > 0) onFilesSelected(list)
        }}
      />
      <div style={{ fontSize: '10.5px', color: 'var(--slate-500)', marginTop: '3px' }}>
        {dict.uploadHint}
      </div>

      {hasUploadedFile && (
        <div id="fileStatusRow" className="file-chip" style={{ marginTop: '7px' }}>
          <span id="fileStatusTxt" title={uploadedFileSummary}>
            {uploadedFileSummary}
          </span>
          <button
            id="btnClearFiles"
            type="button"
            className="btn btn-secondary btn-xs"
            onClick={handleClear}
          >
            {dict.clearFile}
          </button>
        </div>
      )}

      {stage.kind === 'inspecting_pdf' && (
        <div id="cadPreflightAlert" className="alert-card alert-info" style={{ marginTop: '7px' }}>
          <strong>{dict.inspectingPdfBtn}</strong>
          <span>{dict.pdfInspecting}</span>
        </div>
      )}

      {stage.kind === 'pdf_scanned_auto_detecting' && (
        <div id="cadPreflightAlert" className="alert-card alert-info" style={{ marginTop: '7px' }}>
          <strong>{dict.autoDetectingPdfBtn}</strong>
          <span>{dict.pdfAutoDetecting}</span>
        </div>
      )}

      {stage.kind === 'pdf_vector_single' && (
        <div id="cadPreflightAlert" className="alert-card alert-ok" style={{ marginTop: '7px' }}>
          <strong>
            {dict.pdfVectorSingleHdr} ({stage.preflight.page_count}p)
          </strong>
          <span>{stage.preflight.recommended_action}</span>
        </div>
      )}

      {stage.kind === 'pdf_vector_multipage' && (
        <div id="cadPreflightAlert" className="alert-card alert-info" style={{ marginTop: '7px' }}>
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
          <div style={{ display: 'flex', gap: '6px' }}>
            <button
              type="button"
              className="btn btn-primary btn-xs"
              style={{ flex: 1 }}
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
        <div id="cadPreflightAlert" className="alert-card alert-warn" style={{ marginTop: '7px' }}>
          <strong>
            {dict.pdfScannedHdr} ({stage.preflight.page_count}p · {countTracedRooms(stage.floors)}{' '}
            rooms)
          </strong>
          <span>{stage.summary || dict.pdfScannedNoRooms}</span>
          <button
            id="btnOpenPdfTracer"
            type="button"
            className="btn btn-primary btn-xs"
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
      )}

      {stage.kind === 'traced_cad_ready' && (
        <div id="cadPreflightAlert" className="alert-card alert-ok" style={{ marginTop: '7px' }}>
          <strong>
            {dict.tracedReadyHdr} ({stage.files.length} floor(s) · {stage.roomCount} rooms)
          </strong>
        </div>
      )}

      {stage.kind === 'pdf_error' && (
        <div id="cadPreflightAlert" className="alert-card alert-err" style={{ marginTop: '7px' }}>
          <strong>PDF Error</strong>
          <span>{stage.message}</span>
        </div>
      )}

      {(stage.kind === 'cad_ready' || stage.kind === 'traced_cad_ready') &&
        stage.floorRows.length > 1 && (
          <div id="multiFloorBox" className="collapsible-box" style={{ marginTop: '7px' }}>
            <strong style={{ fontSize: '11px', color: 'var(--navy-800)' }}>
              {dict.multiFloorHdr}
            </strong>
            <div style={{ display: 'flex', flexDirection: 'column', gap: '5px', marginTop: '6px' }}>
              {stage.floorRows.map((row, idx) => (
                <div
                  key={`${row.filename}-${idx}`}
                  style={{
                    display: 'grid',
                    gridTemplateColumns: '1fr 56px 56px',
                    gap: '4px',
                    alignItems: 'center',
                    fontSize: '11px',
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
                    style={{ padding: '3px 5px', fontSize: '11px' }}
                    value={row.floor}
                    onChange={(e) => onFloorRowChange(idx, { floor: e.target.value })}
                  />
                  <input
                    className="input"
                    style={{ padding: '3px 5px', fontSize: '11px' }}
                    type="number"
                    min={1}
                    value={row.submainM}
                    onChange={(e) =>
                      onFloorRowChange(idx, { submainM: Number.parseFloat(e.target.value) || 10 })
                    }
                  />
                </div>
              ))}
            </div>
          </div>
        )}

      {stage.kind === 'cad_ready' && stage.layers.length > 0 && (
        <details id="layerWizard" className="collapsible-box" style={{ marginTop: '7px' }}>
          <summary>
            {dict.layerWizardHdr} ({stage.layers.length})
          </summary>
          <div style={{ display: 'flex', flexDirection: 'column', gap: '4px', marginTop: '6px' }}>
            {stage.layers.map((layer) => (
              <div
                key={layer.layer_name}
                style={{
                  display: 'grid',
                  gridTemplateColumns: '1fr 118px',
                  gap: '6px',
                  alignItems: 'center',
                  fontSize: '11px',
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
                  style={{ padding: '3px 5px', fontSize: '10.5px' }}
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
    </section>
  )
}
