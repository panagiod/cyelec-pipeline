import type { CadDrawerMode, WorkbenchTabId } from '../types/cyelec'
import { RichTooltip } from './RichTooltip'

interface NavItemDef {
  id: string
  tab: WorkbenchTabId
  drawer?: CadDrawerMode
  icon: string
  labelEn: string
  labelEl: string
  tipTitleEn: string
  tipTitleEl: string
  tipDescEn: string
  tipDescEl: string
  tipImpactEn?: string
  tipImpactEl?: string
  tipBadge?: string
  badgeText?: string
  badgeTone?: 'info' | 'warn' | 'err' | 'ok'
}

interface NavGroupDef {
  step: string
  titleEn: string
  titleEl: string
  items: NavItemDef[]
}

interface AppNavSidebarProps {
  uiLang: 'en' | 'el'
  collapsed: boolean
  activeTab: WorkbenchTabId
  cadDrawer: CadDrawerMode
  roomCount: number
  circuitCount: number
  blockers: number
  warnings: number
  hasUploadedFile: boolean
  onNavigate: (tab: WorkbenchTabId, drawer?: CadDrawerMode) => void
  onToggleCollapse: () => void
}

export function AppNavSidebar({
  uiLang,
  collapsed,
  activeTab,
  cadDrawer,
  roomCount,
  circuitCount,
  blockers,
  warnings,
  hasUploadedFile,
  onNavigate,
  onToggleCollapse,
}: AppNavSidebarProps) {
  const isEl = uiLang === 'el'

  const groups: NavGroupDef[] = [
    {
      step: '01',
      titleEn: 'Project & Specs',
      titleEl: 'Έργο & Προδιαγραφές',
      items: [
        {
          id: 'nav_setup',
          tab: 'setup',
          icon: '📂',
          labelEn: 'Files & Plans',
          labelEl: 'Αρχεία & Κατόψεις',
          tipTitleEn: 'Step 1A · Upload Plan or Pick Sample',
          tipTitleEl: 'Βήμα 1Α · Αρχεία Κάτοψης & Δείγματα',
          tipDescEn:
            'Upload AutoCAD (.dwg/.dxf), Revit BIM (.ifc), vector PDF, or scanned PDF (auto-OCR), or switch between 4 Cyprus demo buildings.',
          tipDescEl:
            'Ανεβάστε AutoCAD (.dwg/.dxf), Revit BIM (.ifc), διανυσματικό ή σαρωμένο PDF (OCR) ή επιλέξτε δείγμα έργου Κύπρου.',
          tipImpactEn: 'Starts the electrical design pipeline from your floor geometry.',
          tipImpactEl: 'Ξεκινά τη μελέτη από τη γεωμετρία της κάτοψης.',
          tipBadge: isEl ? 'ΒΗΜΑ 1Α' : 'STEP 1A',
          badgeText: hasUploadedFile ? 'CAD' : undefined,
          badgeTone: 'ok',
        },
        {
          id: 'nav_supply',
          tab: 'supply',
          icon: '⚡',
          labelEn: 'Supply & Standards',
          labelEl: 'Παροχή & Κανονισμοί',
          tipTitleEn: 'Step 1B · Regulatory Profile & Earthing',
          tipTitleEl: 'Βήμα 1Β · Κανονιστικό Προφίλ & Γείωση',
          tipDescEn:
            'Choose statutory Cyprus EAC 17th Ed. (3.0 m wet zone) or BS 7671 18th Ed., TT/TN-S earthing, Solar PV kVA, headroom, and ambient/Cg overrides.',
          tipDescEl:
            'Επιλέξτε ΑΗΚ 17η Έκδ. (ζώνη 3.0 m) ή BS 7671 18η Έκδ., γείωση TT/TN-S, Φ/Β kVA, περιθώριο εφεδρείας και προχωρημένους συντελεστές.',
          tipImpactEn: 'Governs cable sizing, touch voltage (≤50 V), SPD & bathroom clearances.',
          tipImpactEl: 'Καθορίζει διατομές, τάση επαφής (≤50 V), SPD & ζώνες λουτρού.',
          tipBadge: isEl ? 'ΒΗΜΑ 1Β' : 'STEP 1B',
        },
        {
          id: 'nav_systems',
          tab: 'systems',
          icon: '🏠',
          labelEn: 'Building Systems',
          labelEl: 'Συστήματα Κτιρίου',
          tipTitleEn: 'Step 1C · Boards, HVAC, EV & Smart Systems',
          tipTitleEl: 'Βήμα 1Γ · Πίνακες, Κλιματισμός, EV & Συστήματα',
          tipDescEn:
            'Select Per-Phase RCBO vs RCCB+MCB boards, Split A/C / VRV / Heat Pump, EV Charger, Battery BESS, Pool, KNX, Shutters, ELV, and Fire Detection.',
          tipDescEl:
            'Επιλέξτε αρχιτεκτονική πίνακα (RCBO/MCB), κλιματισμό Split/VRV/Αντλία, EV, BESS, Πισίνα, KNX, Ρολά, Ασθενή & Πυρανίχνευση.',
          tipImpactEn: 'Automatically generates dedicated circuits, sub-boards & BOQ items.',
          tipImpactEl: 'Δημιουργεί αυτόματα κυκλώματα, υποπίνακες & γραμμές BOQ.',
          tipBadge: isEl ? 'ΒΗΜΑ 1Γ' : 'STEP 1C',
        },
      ],
    },
    {
      step: '02',
      titleEn: 'CAD Drawings',
      titleEl: 'Σχέδια CAD',
      items: [
        {
          id: 'nav_floorplan',
          tab: 'drawings',
          drawer: 'none',
          icon: '🗺',
          labelEn: 'Electrical Floorplans',
          labelEl: 'Ηλεκτρ. Κατόψεις',
          tipTitleEn: 'Step 2A · Interactive Electrical Floorplan Studio',
          tipTitleEl: 'Βήμα 2Α · Διαδραστικές Ηλεκτρολογικές Κατόψεις',
          tipDescEn:
            'Full-bleed E-100 Combined, E-101 Lighting, E-101 2D Lux Heatmap, E-102 Power, E-103 ELV, E-104 Site & Split Plan+SLD view.',
          tipDescEl:
            'Πλήρης προβολή E-100, E-101 Φωτισμός, Χάρτης Φωτισμού 2D (Lux), E-102 Ισχύς, E-103 Ασθενή, E-104 Χωροταξικό & Κάτοψη+SLD.',
          tipImpactEn: 'Click any room or symbol to inspect, move, delete or measure clearances.',
          tipImpactEl: 'Κλικ σε χώρο ή σύμβολο για επιθεώρηση, μετακίνηση ή μέτρηση.',
          tipBadge: isEl ? 'ΒΗΜΑ 2' : 'STEP 2',
        },
        {
          id: 'railBtn_tree',
          tab: 'drawings',
          drawer: 'tree',
          icon: '◫',
          labelEn: 'Model Tree & Rooms',
          labelEl: 'Δέντρο Χώρων',
          tipTitleEn: 'Step 2B · Building & Circuit Hierarchy Tree',
          tipTitleEl: 'Βήμα 2Β · Ιεραρχικό Δέντρο Κτιρίου & Δικτύου',
          tipDescEn:
            'Opens the searchable Floor → Room & Board → Circuit browser beside the floorplan. Click any item to highlight it on the plan and inspect it.',
          tipDescEl:
            'Ανοίγει το δέντρο Ορόφων/Χώρων & Πινάκων/Κυκλωμάτων δίπλα στην κάτοψη με άμεση επισήμανση.',
          tipBadge: isEl ? 'ΔΕΝΤΡΟ' : 'CAD TREE',
          badgeText: roomCount > 0 ? `${roomCount}` : undefined,
          badgeTone: 'info',
        },
        {
          id: 'railBtn_cad',
          tab: 'drawings',
          drawer: 'cad',
          icon: '❖',
          labelEn: 'Layers & IEC Symbols',
          labelEl: 'Επίπεδα & Σύμβολα',
          tipTitleEn: 'Step 2C · 12 CAD Layers & 14 IEC 60617 Symbols',
          tipTitleEl: 'Βήμα 2Γ · 12 Επίπεδα CAD & 14 Σύμβολα IEC',
          tipDescEn:
            'Toggle 12 floorplan layers instantaneously (0 ms), place any of 14 IEC 60617 symbols onto the drawing, or relocate DB / Meter / Earth / Telecom.',
          tipDescEl:
            'Άμεση εναλλαγή 12 επιπέδων CAD, προσθήκη 14 συμβόλων IEC 60617 και μετακίνηση πίνακα/μετρητή/γείωσης.',
          tipBadge: isEl ? 'ΣΧΕΔΙΑΣΗ' : 'DRAFTING',
        },
      ],
    },
    {
      step: '03',
      titleEn: 'Engineering & Boards',
      titleEl: 'Υπολογισμοί & Πίνακες',
      items: [
        {
          id: 'nav_circuits',
          tab: 'circuits',
          icon: '📋',
          labelEn: 'Circuit Schedule',
          labelEl: 'Πίνακας Κυκλωμάτων',
          tipTitleEn: 'Step 3A · BS 7671 Circuit Schedule & Balance',
          tipTitleEl: 'Βήμα 3Α · Πίνακας Κυκλωμάτων BS 7671',
          tipDescEn:
            'Inspect 3-phase current balance (L1/L2/L3), EN 12464-1 room photometrics, and every circuit breaker, cable, Iz, ΔV% and Zs check.',
          tipDescEl:
            'Έλεγχος τριφασικής ισορροπίας, φωτοτεχνίας EN 12464-1 και όλων των διατομών, ασφαλειών & πτώσης τάσης.',
          tipImpactEn: 'Click any row to open the full BS 7671 Calculation Card & overrides.',
          tipImpactEl: 'Κλικ σε κύκλωμα για την πλήρη κάρτα υπολογισμού BS 7671.',
          tipBadge: isEl ? 'ΒΗΜΑ 3Α' : 'STEP 3A',
          badgeText: circuitCount > 0 ? `${circuitCount}` : undefined,
          badgeTone: 'info',
        },
        {
          id: 'nav_sld',
          tab: 'sld',
          icon: '🔌',
          labelEn: 'Single-Line (E-201)',
          labelEl: 'Μονογραμμικό E-201',
          tipTitleEn: 'Step 3B · Interactive Single-Line Diagram (E-201)',
          tipTitleEl: 'Βήμα 3Β · Διαδραστικό Μονογραμμικό Διάγραμμα',
          tipDescEn:
            'Full electrical distribution schematic from EAC incoming supply through main isolator, SPD, RCDs/RCBOs to every final circuit.',
          tipDescEl:
            'Πλήρες μονογραμμικό από την παροχή ΑΗΚ έως τα τελικά κυκλώματα με SPD, διακόπτες φάσης & προστασίες.',
          tipBadge: 'E-201',
        },
        {
          id: 'nav_boards',
          tab: 'boards',
          icon: '📐',
          labelEn: 'Boards & Riser',
          labelEl: 'Πίνακες & Στήλη',
          tipTitleEn: 'Step 3C · DIN-Rail Boards, Riser & Selectivity',
          tipTitleEl: 'Βήμα 3Γ · Όψεις Πινάκων, Στήλη & Επιλεκτικότητα',
          tipDescEn:
            'Switch cleanly between E-204 DIN-Rail Board Elevations, E-202 Riser Schedule, E-203 I-t Selectivity Curves, and E-301 Construction Details.',
          tipDescEl:
            'Εναλλαγή μεταξύ E-204 Όψεων Πινάκων DIN, E-202 Στήλης, E-203 Επιλεκτικότητας I-t & E-301 Λεπτομερειών.',
          tipBadge: 'E-202..301',
        },
        {
          id: 'nav_flags',
          tab: 'flags',
          icon: '🛡',
          labelEn: 'ETEK Review Gate',
          labelEl: 'Έλεγχος ΕΤΕΚ',
          tipTitleEn: 'Step 3D · Automated ETEK Compliance Audit',
          tipTitleEl: 'Βήμα 3Δ · Αυτόματος Έλεγχος Συμμόρφωσης ΕΤΕΚ',
          tipDescEn:
            'Lists every BS 7671, IEC 62305, and Cyprus EAC blocker, warning, and audit note with direct links to the affected circuit and Knowledge DB.',
          tipDescEl:
            'Εμφανίζει όλα τα σφάλματα, προειδοποιήσεις και σημειώσεις BS 7671 / ΑΗΚ με άμεση σύνδεση στη Βάση Γνώσης.',
          tipBadge: isEl ? 'ΕΛΕΓΧΟΣ' : 'AUDIT',
          badgeText: isEl ? `${blockers}Κ/${warnings}Π` : `${blockers}B/${warnings}W`,
          badgeTone: blockers > 0 ? 'err' : warnings > 0 ? 'warn' : 'ok',
        },
      ],
    },
    {
      step: '04',
      titleEn: 'Costing & Export',
      titleEl: 'Κόστος & Υποβολή',
      items: [
        {
          id: 'nav_boq',
          tab: 'boq',
          icon: '💶',
          labelEn: 'Bill of Quantities',
          labelEl: 'Προμέτρηση BOQ',
          tipTitleEn: 'Step 4A · Cyprus EUR BOQ (SEC 01–10)',
          tipTitleEl: 'Βήμα 4Α · Αναλυτική Προμέτρηση EUR (01–10)',
          tipDescEn:
            'Itemized electrical quantities and Cyprus EUR rates across 10 standard sections, with 19%/5%/0% VAT and Blank-Rates Tender mode.',
          tipDescEl:
            'Αναλυτική προμέτρηση σε 10 ενότητες με ΦΠΑ 19%/5%/0% ή λειτουργία κενών τιμών μονάδας για προσφορές.',
          tipBadge: isEl ? 'ΒΗΜΑ 4Α' : 'STEP 4A',
        },
        {
          id: 'nav_eac_form',
          tab: 'eac_form',
          icon: '📝',
          labelEn: 'EAC Form & Branding',
          labelEl: 'Έντυπο ΑΗΚ & Εταιρεία',
          tipTitleEn: 'Step 4B · Cyprus EAC Form HMY 58.18-1 & Title Block',
          tipTitleEl: 'Βήμα 4Β · Έντυπο ΑΗΚ Η.Μ.Υ. 58.18-1 & Σφραγίδα',
          tipDescEn:
            'Enter District, Municipality, Premises No., Supply Feed (Underground vs Overhead), Part 6 test measurements, and ETEK firm stamp details.',
          tipDescEl:
            'Συμπληρώστε Επαρχία, Δήμο, Αρ. Υποστατικού, τύπο παροχής, μετρήσεις ελέγχου και στοιχεία μελετητή ΕΤΕΚ.',
          tipImpactEn: 'Automatically fills the EAC HMY 58.18-1 PDF and drawing title blocks.',
          tipImpactEl: 'Συμπληρώνει αυτόματα το έντυπο ΑΗΚ και τα πινακίδια σχεδίων.',
          tipBadge: isEl ? 'Η.Μ.Υ. 58.18-1' : 'HMY 58.18-1',
        },
        {
          id: 'nav_export',
          tab: 'export',
          icon: '📦',
          labelEn: 'Export & Revisions',
          labelEl: 'Εξαγωγή & Εκδόσεις',
          tipTitleEn: 'Step 4C · Download Full ZIP Pack & Cloud History',
          tipTitleEl: 'Βήμα 4Γ · Λήψη Πακέτου ZIP & Αναθεωρήσεις',
          tipDescEn:
            'Download the complete submission ZIP (12 A3 PDFs, editable AutoCAD .dxf, Excel BOQ, ETEK calc report & EAC Form) or save cloud revisions.',
          tipDescEl:
            'Λήψη πλήρους ZIP (12 PDF A3, .dxf, Excel BOQ, τεύχος υπολογισμών & έντυπο ΑΗΚ) και διαχείριση αναθεωρήσεων.',
          tipBadge: isEl ? 'ΠΑΚΕΤΟ ZIP' : 'FINAL ZIP',
        },
      ],
    },
    {
      step: isEl ? '05' : 'REF',
      titleEn: 'Reference',
      titleEl: 'Αναφορά',
      items: [
        {
          id: 'railBtn_kb',
          tab: 'knowledge',
          icon: '§',
          labelEn: 'Standards Knowledge DB',
          labelEl: 'Βάση Κανονισμών',
          tipTitleEn: 'Live Engineering Knowledge Database',
          tipTitleEl: 'Ζωντανή Βάση Γνώσης Κανονισμών',
          tipDescEn:
            'Full-text search across BS 7671, EN 12464-1, DIN 18015, BS 5266, BS 5839, Schneider EIG, and 12 cited electrical engineering standards.',
          tipDescEl:
            'Άμεση αναζήτηση σε BS 7671, EN 12464-1, DIN 18015, BS 5266, BS 5839 & 12 τεχνικά πρότυπα.',
          tipBadge: 'KDB-2026',
        },
        {
          id: 'nav_guide',
          tab: 'guide',
          icon: '?',
          labelEn: 'Engineering Guide',
          labelEl: 'Οδηγός Μελέτης',
          tipTitleEn: 'Cyprus EAC & BS 7671 Know-How Guide',
          tipTitleEl: 'Οδηγός Μελετών ΕΤΕΚ / ΑΗΚ Κύπρου',
          tipDescEn:
            'Complete reference for voltage drop limits, TT earthing, DXF layer naming, multi-floor sub-boards, and GDPR workspace API.',
          tipDescEl:
            'Πλήρης οδηγός ορίων πτώσης τάσης, γείωσης TT, ονοματολογίας DXF και κανόνων ΑΗΚ.',
        },
      ],
    },
  ]

  const isItemActive = (it: NavItemDef): boolean => {
    if (it.tab === 'drawings' && it.drawer) {
      return activeTab === 'drawings' && cadDrawer === it.drawer
    }
    if (it.tab === 'drawings') {
      return (activeTab === 'drawings' && cadDrawer === 'none') || activeTab === 'site'
    }
    if (it.tab === 'boards') {
      return activeTab === 'boards' || activeTab === 'riser' || activeTab === 'selectivity' || activeTab === 'details'
    }
    if (it.tab === 'export') {
      return activeTab === 'export' || activeTab === 'workspace'
    }
    return activeTab === it.tab
  }

  return (
    <aside
      className={`app-nav-sidebar ${collapsed ? 'is-collapsed' : ''}`}
      aria-label={isEl ? 'Κύρια Πλοήγηση Μελέτης' : 'Workflow Navigation'}
    >
      <div className="nav-sidebar-scroll">
        {groups.map((grp) => (
          <div key={grp.step} className="nav-group">
            {!collapsed && (
              <div className="nav-group-hdr">
                <span className="nav-step-tag mono">{grp.step}</span>
                <span>{isEl ? grp.titleEl : grp.titleEn}</span>
              </div>
            )}
            <div className="nav-group-list">
              {grp.items.map((it) => {
                const active = isItemActive(it)
                return (
                  <RichTooltip
                    key={it.id}
                    title={isEl ? it.tipTitleEl : it.tipTitleEn}
                    description={isEl ? it.tipDescEl : it.tipDescEn}
                    impact={isEl ? it.tipImpactEl : it.tipImpactEn}
                    badge={it.tipBadge}
                    side="right"
                  >
                    <button
                      id={it.id}
                      type="button"
                      className={`nav-item-btn ${active ? 'active' : ''}`}
                      onClick={() => onNavigate(it.tab, it.drawer)}
                    >
                      <span className="nav-item-icon" aria-hidden="true">
                        {it.icon}
                      </span>
                      {!collapsed && (
                        <>
                          <span className="nav-item-label">
                            {isEl ? it.labelEl : it.labelEn}
                          </span>
                          {it.badgeText && (
                            <span className={`nav-pill nav-pill-${it.badgeTone ?? 'info'} mono`}>
                              {it.badgeText}
                            </span>
                          )}
                        </>
                      )}
                    </button>
                  </RichTooltip>
                )
              })}
            </div>
          </div>
        ))}
      </div>

      <div className="nav-sidebar-footer">
        <button
          id="btnCollapseNav"
          type="button"
          className="nav-collapse-btn"
          onClick={onToggleCollapse}
          title={collapsed ? (isEl ? 'Ανάπτυξη μενού' : 'Expand navigation menu') : (isEl ? 'Σύμπτυξη μενού' : 'Collapse navigation menu')}
        >
          {collapsed ? '»' : isEl ? '« Σύμπτυξη Μενού' : '« Collapse Menu'}
        </button>
      </div>
    </aside>
  )
}
