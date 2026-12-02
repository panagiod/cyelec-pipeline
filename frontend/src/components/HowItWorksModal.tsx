import { useEffect } from 'react'
import type { I18nDict } from '../i18n'
import type { CyElecBootstrapConfig } from '../types/cyelec'

interface HowItWorksModalProps {
  open: boolean
  config: CyElecBootstrapConfig
  dict: I18nDict
  onClose: () => void
  onStartUpload: () => void
  onStartEditing: () => void
}

export function HowItWorksModal({
  open,
  config,
  dict,
  onClose,
  onStartUpload,
  onStartEditing,
}: HowItWorksModalProps) {
  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, onClose])

  if (!open) return null

  const isEl = config.uiLang === 'el'
  const guideHref = isEl ? '/el/guide' : '/guide'

  const steps = isEl
    ? [
        {
          n: '01',
          title: 'Ανεβάστε Κάτοψη ή Δοκιμάστε Δείγμα',
          body: 'Υποστηρίζονται AutoCAD (.dwg / .dxf), Revit BIM (.ifc), διανυσματικά PDF και σαρωμένες κατόψεις PDF με αυτόματο OCR και επεξεργαστή χώρων.',
        },
        {
          n: '02',
          title: 'Επεξεργαστείτε Άμεσα στην Κάτοψη CAD',
          body: 'Κάντε κλικ σε χώρο για αλλαγή τύπου/ύψους, προσθέστε σύμβολα IEC 60617 (A), μετακινήστε συσκευές (M) ή πίνακες (DB/Μετρητής), δείτε τον Χάρτη Φωτισμού 2D (Lux) και μετρήστε αποστάσεις 3.0 m λουτρού (R).',
        },
        {
          n: '03',
          title: 'Ελέγξτε Υπολογισμούς BS 7671 & Πίνακες',
          body: 'Επιθεωρήστε κάθε κύκλωμα (Ib/In/Iz/ΔV%/Zs), τριφασική ισορροπία, Μονογραμμικό (E-201), Επιλεκτικότητα (E-203) και Όψεις Πινάκων DIN (E-204).',
        },
        {
          n: '04',
          title: 'Κατεβάστε τον Πλήρη Φάκελο ΑΗΚ / ΕΤΕΚ',
          body: 'Με ένα κλικ εξάγετε ZIP με 12 εκτυπώσιμα PDF A3, επεξεργάσιμο AutoCAD .dxf, Excel BOQ, τεύχος υπολογισμών και Έντυπο Η.Μ.Υ. 58.18-1.',
        },
      ]
    : [
        {
          n: '01',
          title: 'Upload Your Plan or Pick a Sample',
          body: 'Drop an AutoCAD (.dwg / .dxf), Revit BIM (.ifc), vector PDF, or scanned blueprint PDF (with automatic OCR room detection and scale calibration).',
        },
        {
          n: '02',
          title: 'Edit Directly on the Electrical Floorplan',
          body: 'Click any room or symbol to inspect/edit it, add IEC 60617 points (A), move devices (M) or DB/Meter anchors, inspect the 2D Lux Heatmap, and check 3.0 m wet-zone clearances with the Ruler (R).',
        },
        {
          n: '03',
          title: 'Verify BS 7671 Calcs & Panelboards',
          body: 'Audit every circuit calculation (Ib/In/Iz/ΔV%/Zs/adiabatic), 3-phase balance, Single-Line Diagram (E-201), I-t Selectivity (E-203), and DIN-Rail Board Elevations (E-204).',
        },
        {
          n: '04',
          title: 'Download the Submission-Ready ZIP Pack',
          body: 'One click exports 12 print-ready A3 PDF sheets, editable layered AutoCAD .dxf, Cyprus Excel BOQ, ETEK engineering report, and pre-filled EAC Form HMY 58.18-1.',
        },
      ]

  const shortcuts = [
    ['V', isEl ? 'Επιλογή χώρου/συσκευής' : 'Select room or device'],
    ['H', isEl ? 'Μετατόπιση κάτοψης (Pan)' : 'Pan floorplan (or Space + drag)'],
    ['A', isEl ? 'Προσθήκη συμβόλου IEC' : 'Place IEC 60617 symbol'],
    ['M', isEl ? 'Μετακίνηση συσκευής' : 'Move device on floorplan'],
    ['R', isEl ? 'Χάρακας μέτρησης (3.0m ΑΗΚ)' : 'Ruler & 3.0 m EAC clearance check'],
    ['Esc', isEl ? 'Ακύρωση ενεργού εργαλείου' : 'Cancel active tool / return to Select'],
    ['Ctrl+Z / Y', isEl ? 'Αναίρεση / Επανάληψη' : 'Undo / Redo edits (40 steps)'],
    ['Scroll', isEl ? 'Ζουμ στην κάτοψη' : 'Zoom in / out on CAD canvas'],
  ]

  return (
    <div
      id="howToUseModal"
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label={dict.howToUseBtn}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
    >
      <div className="modal-card guide-modal-card">
        <div className="modal-hdr">
          <div>
            <strong>
              {isEl ? 'Πώς Λειτουργεί το CyElec CAD' : 'How CyElec Works — Quick Guide'}
            </strong>
            <div style={{ fontSize: '11.5px', color: 'var(--slate-500)', marginTop: '2px' }}>
              {isEl
                ? 'Από αρχιτεκτονική κάτοψη σε πλήρη ηλεκτρολογική μελέτη BS 7671 / ΑΗΚ σε 4 βήματα'
                : 'From architectural floor plan to complete BS 7671 / Cyprus EAC electrical design in 4 steps'}
            </div>
          </div>
          <button type="button" className="btn btn-secondary btn-xs" onClick={onClose}>
            ✕
          </button>
        </div>

        <div className="guide-modal-body">
          <div className="guide-steps-grid">
            {steps.map((s) => (
              <div key={s.n} className="guide-step-card">
                <span className="guide-step-num mono">{s.n}</span>
                <h4>{s.title}</h4>
                <p>{s.body}</p>
              </div>
            ))}
          </div>

          <div className="guide-shortcuts-box">
            <div className="guide-sub-hdr">
              {isEl ? 'Συντομεύσεις Κάτοψης CAD' : 'Interactive CAD Keyboard & Mouse Controls'}
            </div>
            <div className="guide-shortcuts-grid">
              {shortcuts.map(([k, desc]) => (
                <div key={k} className="guide-shortcut-row">
                  <kbd className="mono">{k}</kbd>
                  <span>{desc}</span>
                </div>
              ))}
            </div>
          </div>

          <div className="guide-modal-footer">
            <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={() => {
                  onClose()
                  onStartUpload()
                }}
              >
                {isEl ? 'Ανεβάστε Κάτοψη →' : 'Upload My Floor Plan →'}
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => {
                  onClose()
                  onStartEditing()
                }}
              >
                {isEl ? 'Επεξεργασία Κάτοψης CAD' : 'Start Editing Floorplan'}
              </button>
            </div>
            <div style={{ display: 'flex', gap: '10px', alignItems: 'center', fontSize: '12px' }}>
              <a href={guideHref} target="_blank" rel="noopener noreferrer">
                {dict.userGuide} ↗
              </a>
              {config.showApiDocs && (
                <a href="/docs" target="_blank" rel="noopener noreferrer">
                  {dict.apiDocs} ↗
                </a>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
