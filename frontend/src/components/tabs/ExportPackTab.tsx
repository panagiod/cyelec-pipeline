import type { I18nDict } from '../../i18n'
import type { EngineeringFormState, SolvePreviewEnvelope } from '../../types/cyelec'
import type { SheetPaperMeta } from '../../utils/lazySheets'

export interface ExportPackTabProps {
  dict: I18nDict
  isEl: boolean
  form: EngineeringFormState
  data: SolvePreviewEnvelope | null
  activeSheetPaper: SheetPaperMeta | null
  isDirty: boolean
  pendingEditsCount: number
  isSolving: boolean
  isDownloading: boolean
  onFormChange: <K extends keyof EngineeringFormState>(key: K, value: EngineeringFormState[K]) => void
  onApplyOverrides: () => void
  onDownloadZip: () => void
}

export function ExportPackTab({
  dict,
  isEl,
  form,
  data,
  activeSheetPaper,
  isDirty,
  pendingEditsCount,
  isSolving,
  isDownloading,
  onFormChange,
  onApplyOverrides,
  onDownloadZip,
}: ExportPackTabProps) {
  const design = data?.result.design
  return (
    <div className="export-pack-view" id="exportPackView">
      <div className="export-pack-hdr">
        <div>
          <h3>{dict.exportPackTitle}</h3>
          <p>{dict.exportPackSub}</p>
        </div>
        <button
          type="button"
          className="btn btn-primary btn-sm"
          style={{ width: 'auto' }}
          disabled={isDownloading || isSolving || !data}
          onClick={onDownloadZip}
        >
          ⬇ {isDownloading ? dict.downloadingZipBtn : dict.downloadZipBtn}
        </button>
      </div>

      {(isDirty || pendingEditsCount > 0) && (
        <div
          id="exportUnappliedNotice"
          className="alert-card alert-info"
          style={{
            marginBottom: '12px',
            flexDirection: 'row',
            alignItems: 'center',
            justifyContent: 'space-between',
            flexWrap: 'wrap',
            gap: '8px',
          }}
        >
          <span>
            {isEl
              ? 'Έχετε μη εφαρμοσμένες ρυθμίσεις ή αλλαγές CAD — το πακέτο ZIP θα τις συμπεριλάβει αυτόματα, ή πατήστε Επανυπολογισμό για ενημέρωση της προεπισκόπησης πρώτα.'
              : 'You have unapplied settings or CAD edits — the downloaded ZIP automatically includes your latest changes, or click Recalculate to refresh on-screen previews first.'}
          </span>
          <button
            type="button"
            className="btn btn-accent btn-xs"
            disabled={isSolving}
            onClick={onApplyOverrides}
          >
            {isSolving ? dict.solvingBtn : dict.applyOverrides}
          </button>
        </div>
      )}

      <div className="export-print-bar" id="exportPrintSettingsBar">
        <div className="export-print-controls">
          <div className="export-print-field">
            <label htmlFor="exportPaperSizeSel">
              {isEl ? 'Χαρτί Εκτύπωσης Σχεδίων (ISO 216)' : 'Drawing Paper Size (ISO 216)'}
            </label>
            <select
              id="exportPaperSizeSel"
              className="select"
              value={form.paperSize}
              onChange={(e) =>
                onFormChange('paperSize', e.target.value as EngineeringFormState['paperSize'])
              }
            >
              <option value="auto">
                {isEl ? 'Αυτόματο (A3 · A2/A1 αν χρειάζεται)' : 'Auto (A3 · A2/A1 when needed)'}
              </option>
              <option value="A3">ISO A3 (420 × 297 mm)</option>
              <option value="A2">ISO A2 (594 × 420 mm)</option>
              <option value="A1">ISO A1 (841 × 594 mm)</option>
            </select>
          </div>

          <div className="export-print-field">
            <label htmlFor="exportDrawingScaleSel">
              {isEl ? 'Μετρική Κλίμακα Κατόψεων' : 'Floorplan Metric Scale'}
            </label>
            <select
              id="exportDrawingScaleSel"
              className="select"
              value={form.drawingScale}
              onChange={(e) =>
                onFormChange('drawingScale', e.target.value as EngineeringFormState['drawingScale'])
              }
            >
              <option value="auto">
                {isEl ? 'Αυτόματη (1:50 προεπιλογή · 1:100)' : 'Auto (1:50 preferred · 1:100)'}
              </option>
              <option value="1:50">1:50 (20 mm = 1 m)</option>
              <option value="1:100">1:100 (10 mm = 1 m)</option>
              <option value="1:200">1:200 (5 mm = 1 m)</option>
            </select>
          </div>

          {isDirty && (
            <button
              id="btnApplyPrintSettings"
              type="button"
              className="btn btn-accent btn-sm"
              style={{ width: 'auto' }}
              disabled={isSolving}
              onClick={onApplyOverrides}
            >
              {isSolving
                ? dict.solvingBtn
                : isEl
                  ? '↻ Εφαρμογή στα Σχέδια'
                  : '↻ Apply to Drawings'}
            </button>
          )}
        </div>

        <div className="export-print-summary mono">
          <span className="export-iso-pill">
            {activeSheetPaper
              ? `E-100..E-103: ISO ${activeSheetPaper.code} (${activeSheetPaper.wMm}×${activeSheetPaper.hMm}mm) · 1:${activeSheetPaper.scaleDenom}`
              : 'E-100..E-103: ISO A3 (420×297mm) · 1:50'}
          </span>
          <span className="export-iso-pill">
            {isEl
              ? `E-204: ${Math.max(1, design?.din_rail_boards?.length ?? 1)} σελ. A3 (1/πίνακα)`
              : `E-204: ${Math.max(1, design?.din_rail_boards?.length ?? 1)}× A3 (1/board)`}
          </span>
          <span className="export-iso-pill">
            {isEl ? 'ΑΗΚ Η.Μ.Υ.: A4 Κάθετο' : 'EAC Form: A4 Portrait'}
          </span>
          <span className="export-iso-pill">
            {isEl ? 'Τεύχος & BOQ: A4 Οριζόντιο' : 'Report & BOQ: A4 Landscape'}
          </span>
        </div>
      </div>

      <div className="deliverables-grid">
        <div className="deliverable-tile">
          <span className="deliv-code mono">
            {activeSheetPaper
              ? `ISO ${activeSheetPaper.code} · 1:${activeSheetPaper.scaleDenom} PDF`
              : 'ISO A3/A2/A1 PDF'}
          </span>
          <strong>{isEl ? 'Πλήρες Σετ Σχεδίων E-100..E-301' : 'Complete E-100..E-301 Drawing Set'}</strong>
          <p>
            {isEl
              ? 'Έτοιμα για εκτύπωση σε ακριβή μετρική κλίμακα (ISO 5457 με περιθώριο 20 mm αριστερά, γραφική κλίμακα & πινακίδα ΕΤΕΚ): E-100..E-104 & Χάρτης Φωτισμού 2D (Lux Heatmap) ανά όροφο, E-201..E-204 (1 σελίδα A3 ανά πίνακα) & E-301.'
              : 'Print-ready at exact metric scale (ISO 5457 20 mm left filing margin, graphic scale bar & ETEK title block): per-floor E-100..E-104 & E-101 2D Lux Heatmap, E-201..E-204 (1 full A3 page per board) & E-301.'}
          </p>
        </div>
        <div className="deliverable-tile">
          <span className="deliv-code mono">AutoCAD .DXF + IFC4 .IFC</span>
          <strong>
            {isEl
              ? 'Επεξεργάσιμο CAD (.DXF) & 3D BIM (.IFC4)'
              : 'Editable Electrical CAD (.DXF) & 3D BIM (.IFC4)'}
          </strong>
          <p>
            {isEl
              ? 'Αρχεία AutoCAD / BricsCAD DXF σε Paper Space ISO (με ξεχωριστά επίπεδα IEC) συν τρισδιάστατο μοντέλο IFC4 BIM (electrical_model.ifc) για Revit / ArchiCAD με πίνακες, φωτιστικά, ρευματοδότες, σωληνώσεις & κυκλώματα.'
              : 'AutoCAD / BricsCAD DXF with true-scale ISO Paper Space & IEC layers plus a standards-compliant 3D IFC4 BIM model (electrical_model.ifc) for Revit / ArchiCAD containing boards, devices, conduits & circuits.'}
          </p>
        </div>
        <div className="deliverable-tile">
          <span className="deliv-code mono">Excel .XLSX (A4)</span>
          <strong>
            {isEl
              ? 'Αναλυτική Προμέτρηση BOQ (Ενότητες 01–10)'
              : 'Cyprus BOQ & Schedule (SEC 01–10)'}
          </strong>
          <p>
            {isEl
              ? 'Δίγλωσση προμέτρηση σε EUR με ΦΠΑ Κύπρου ή κενές τιμές μονάδας, ρυθμισμένη για εκτύπωση A4 οριζόντιο (1 σελίδα πλάτος).'
              : 'Bilingual EN/EL BOQ in EUR with Cyprus VAT or blank tender rates, pre-configured for A4 Landscape fit-to-1-page-wide printing.'}
          </p>
        </div>
        <div className="deliverable-tile">
          <span className="deliv-code mono">
            {isEl
              ? 'ΑΗΚ Ε-ΔΔ-516 & Η.Μ.Υ. 58.18-1 (Fillable PDF)'
              : 'EAC Ε-ΔΔ-516 & HMY 58.18-1 (Fillable PDF)'}
          </span>
          <strong>
            {isEl
              ? 'Συμπληρώσιμα Έντυπα ΑΗΚ / Η.Μ.Υ. AcroForm & Τεύχος ΕΤΕΚ'
              : 'Fillable AcroForm EAC / HMY PDFs & ETEK Calc Report'}
          </strong>
          <p>
            {isEl
              ? 'Διαδραστικά συμπληρώσιμα PDF (AcroForm) για ΑΗΚ Ε-ΔΔ-516/707 και Η.Μ.Υ. 58.18-1 (με πεδία επιτόπιων μετρήσεων R1+R2, IR, Zs, RCD) + πλήρες τεύχος υπολογισμών BS 7671 & EN 12464-1.'
              : 'Interactive fillable AcroForm PDFs for EAC Form Ε-ΔΔ-516/707 and HMY 58.18-1 (with editable site-test cells for R1+R2, IR, Zs, RCD ms) plus full BS 7671 & EN 12464-1 calculation reports.'}
          </p>
        </div>
      </div>
    </div>
  )
}
