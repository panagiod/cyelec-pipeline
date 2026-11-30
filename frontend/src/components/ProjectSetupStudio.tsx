import { useState } from 'react'
import type { I18nDict } from '../i18n'
import type { InputStage } from '../state/inputPipeline'
import type { BenchmarkId, SolvePreviewEnvelope } from '../types/cyelec'

interface ProjectSetupStudioProps {
  dict: I18nDict
  uiLang: 'en' | 'el'
  benchmark: BenchmarkId
  stage: InputStage
  data: SolvePreviewEnvelope | null
  onFilesSelected: (files: File[]) => void
  onSelectDemo: (id: BenchmarkId) => void
  onOpenFloorplan: () => void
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
  },
]

export function ProjectSetupStudio({
  dict,
  uiLang,
  benchmark,
  stage,
  data,
  onFilesSelected,
  onSelectDemo,
  onOpenFloorplan,
  onOpenHowToUse,
  onTriggerFilePicker,
}: ProjectSetupStudioProps) {
  const [isDragging, setIsDragging] = useState(false)
  const isEl = uiLang === 'el'

  const deliverables = isEl
    ? [
        {
          code: 'E-100..E-104',
          title: 'Διαδραστικές Κατόψεις & 2D Θερμοχάρτης Lux',
          desc: 'Φωτισμός, ρευματοδότες, ασθενή, πυρανίχνευση, χωροταξικό γείωσης & ζώνες λουτρού 3.0m.',
        },
        {
          code: 'E-201..E-204',
          title: 'Μονογραμμικό, Επιλεκτικότητα & Όψεις Πινάκων',
          desc: 'Πίνακες DIN 18mm ανά φάση (RCBO/MCB), καμπύλες I-t και πλήρης έλεγχος BS 7671.',
        },
        {
          code: 'BOQ + HMY',
          title: 'Προμέτρηση EUR & Έντυπο ΑΗΚ Η.Μ.Υ. 58.18-1',
          desc: 'Ενδεικτικός προϋπολογισμός ή κενές τιμές προσφοράς + έτοιμος φάκελος υποβολής ΑΗΚ.',
        },
        {
          code: 'ZIP PACK',
          title: '12 PDF A3 + Επεξεργάσιμο .DXF + Excel',
          desc: 'Όλα τα τεύχη και σχέδια έτοιμα για εκτύπωση, AutoCAD και έλεγχο ΕΤΕΚ με ένα κλικ.',
        },
      ]
    : [
        {
          code: 'E-100..E-104',
          title: 'Interactive Floorplans & 2D Lux Heatmap',
          desc: 'Lighting, power outlets, ELV/fire, site earthing & Cyprus EAC 3.0 m wet-zone rules.',
        },
        {
          code: 'E-201..E-204',
          title: 'SLD, I-t Selectivity & DIN-Rail Elevations',
          desc: 'True 18 mm per-phase boards (RCBO/MCB), fault coordination & full BS 7671 calcs.',
        },
        {
          code: 'BOQ + HMY',
          title: 'Cyprus EUR BOQ & EAC Form HMY 58.18-1',
          desc: 'Priced or blank-rate tender schedules (SEC 01–10) plus pre-filled statutory EAC form.',
        },
        {
          code: 'ZIP PACK',
          title: '12 A3 PDFs + Editable .DXF + Excel',
          desc: 'One-click download with layered AutoCAD overlay, Excel BOQ, and ETEK calc report.',
        },
      ]

  const design = data?.result.design

  return (
    <div className="setup-studio" id="projectSetupStudio">
      <div className="setup-hero-card">
        <div className="setup-hero-copy">
          <div className="setup-kicker">BS 7671 · EN 12464-1 · CYPRUS EAC / ETEK</div>
          <h2>{dict.setupHeroTitle}</h2>
          <p>{dict.setupHeroSub}</p>
        </div>
        <div className="setup-hero-actions">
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
            <span className="fmt-chip">.DWG</span>
            <span className="fmt-chip">.DXF</span>
            <span className="fmt-chip">.IFC (BIM)</span>
            <span className="fmt-chip">.PDF Vector</span>
            <span className="fmt-chip">.PDF Scan + OCR</span>
          </div>
        </div>
        <span className="btn btn-accent btn-sm">
          {isEl ? 'Επιλογή Αρχείων' : 'Choose Plan Files'}
        </span>
      </div>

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
          <button type="button" className="btn btn-primary btn-xs" onClick={onOpenFloorplan}>
            {isEl ? 'Επεξεργασία Κάτοψης →' : 'Edit on Floorplan →'}
          </button>
        </div>
      )}

      {/* 4 Visual Sample Demo Cards */}
      <section className="setup-section">
        <div className="setup-sec-title">{dict.setupDemoHdr}</div>
        <div className="demo-cards-grid">
          {DEMO_CARDS.map((card) => {
            const isActive = stage.kind === 'benchmark' && benchmark === card.id
            return (
              <button
                key={card.id}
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
            )
          })}
        </div>
      </section>

      {/* What CyElec Automatically Builds */}
      <section className="setup-section">
        <div className="setup-sec-title">
          {isEl ? 'Τι Παράγει Αυτόματα το CyElec' : 'What CyElec Generates Automatically'}
        </div>
        <div className="deliverables-grid">
          {deliverables.map((d) => (
            <div key={d.code} className="deliverable-tile">
              <span className="deliv-code mono">{d.code}</span>
              <strong>{d.title}</strong>
              <p>{d.desc}</p>
            </div>
          ))}
        </div>
      </section>
    </div>
  )
}
