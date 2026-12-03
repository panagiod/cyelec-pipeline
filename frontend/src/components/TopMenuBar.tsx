import { useEffect, useRef, useState } from 'react'
import type { I18nDict } from '../i18n'
import type {
  AnchorTarget,
  AuthSession,
  BenchmarkId,
  CadDrawerMode,
  CadTool,
  CyElecBootstrapConfig,
  PlanSheet,
  WorkbenchTabId,
} from '../types/cyelec'

type MenuKey = 'file' | 'design' | 'drawings' | 'tools' | 'verify' | 'help'

interface MenuEntry {
  kind?: 'item' | 'divider'
  id?: string
  label?: string
  desc?: string
  shortcut?: string
  disabled?: boolean
  onClick?: () => void
}

interface TopMenuBarProps {
  config: CyElecBootstrapConfig
  dict: I18nDict
  session: AuthSession
  activeProjectLabel: string
  hasUploadedFile: boolean
  canUndo: boolean
  canRedo: boolean
  pendingCount: number
  isDownloading: boolean
  downloadDisabled: boolean
  onTriggerUpload: () => void
  onSelectDemo: (id: BenchmarkId) => void
  onClearUpload: () => void
  onNavigate: (tab: WorkbenchTabId) => void
  onOpenPlanSheet: (sheet: PlanSheet) => void
  onOpenCadDrawer: (mode: CadDrawerMode) => void
  onSelectTool: (tool: CadTool) => void
  onStartRelocate: (anchor: AnchorTarget) => void
  onUndo: () => void
  onRedo: () => void
  onRecalculate: () => void
  onResetOverrides: () => void
  onDownloadZip: () => void
  onOpenHowToUse: () => void
  onOpenAuth: () => void
  onLogout: () => void
}

export function TopMenuBar({
  config,
  dict,
  session,
  activeProjectLabel,
  hasUploadedFile,
  canUndo,
  canRedo,
  pendingCount,
  isDownloading,
  downloadDisabled,
  onTriggerUpload,
  onSelectDemo,
  onClearUpload,
  onNavigate,
  onOpenPlanSheet,
  onOpenCadDrawer,
  onSelectTool,
  onStartRelocate,
  onUndo,
  onRedo,
  onRecalculate,
  onResetOverrides,
  onDownloadZip,
  onOpenHowToUse,
  onOpenAuth,
  onLogout,
}: TopMenuBarProps) {
  const [openMenu, setOpenMenu] = useState<MenuKey | null>(null)
  const barRef = useRef<HTMLDivElement | null>(null)
  const hoverOpenedRef = useRef<{ key: MenuKey; ts: number } | null>(null)
  const isEl = config.uiLang === 'el'

  useEffect(() => {
    if (!openMenu) {
      hoverOpenedRef.current = null
      return
    }
    const onDocDown = (e: MouseEvent) => {
      if (barRef.current && !barRef.current.contains(e.target as Node)) {
        hoverOpenedRef.current = null
        setOpenMenu(null)
      }
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        hoverOpenedRef.current = null
        setOpenMenu(null)
      }
    }
    document.addEventListener('mousedown', onDocDown)
    window.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDocDown)
      window.removeEventListener('keydown', onKey)
    }
  }, [openMenu])

  const runAndClose = (fn?: () => void) => {
    hoverOpenedRef.current = null
    setOpenMenu(null)
    fn?.()
  }

  const menus: Array<{ key: MenuKey; label: string; items: MenuEntry[] }> = [
    {
      key: 'file',
      label: isEl ? 'Αρχείο' : 'File',
      items: [
        {
          id: 'menuUploadPlan',
          label: isEl ? 'Άνοιγμα / Μεταφόρτωση Κάτοψης...' : 'Upload Architectural Plan...',
          desc: isEl
            ? 'Εισαγωγή .dwg, .dxf, .ifc, διανυσματικού ή σαρωμένου .pdf'
            : 'Import .dwg, .dxf, .ifc, vector PDF, or scanned PDF (auto-OCR)',
          onClick: onTriggerUpload,
        },
        {
          label: isEl ? 'Κέντρο Αρχείων & Δειγμάτων' : 'Files & Sample Buildings Page',
          desc: isEl
            ? 'Διαχείριση πολλαπλών ορόφων, layers CAD και επιλογή δείγματος'
            : 'Manage multi-floor uploads, CAD layers, and Cyprus demo projects',
          onClick: () => onNavigate('setup'),
        },
        ...(hasUploadedFile
          ? [
              {
                label: isEl ? 'Καθαρισμός Αρχείου' : 'Clear Uploaded Plan',
                desc: isEl ? 'Επιστροφή σε πρότυπο έργο δείγματος' : 'Return to sample demo building',
                onClick: onClearUpload,
              },
            ]
          : []),
        { kind: 'divider' },
        {
          label: isEl ? 'Δείγμα: Διαμέρισμα 3 Υ/Δ (120 m²)' : 'Demo: 3-Bed Cyprus Apartment (120 m²)',
          desc: isEl ? 'Τυπικό TT · 3×60A · 1 πίνακας DB1' : 'Residential TT · 3×60A · 1 DB1',
          onClick: () => onSelectDemo('apartment_3bed'),
        },
        {
          label: isEl ? 'Δείγμα: Μονοκατοικία + Φ/Β & EV (216 m²)' : 'Demo: Detached Villa + PV & EV (216 m²)',
          desc: isEl ? 'Φ/Β 7.5 kVA + φορτιστής EV 7.4 kW' : '7.5 kVA Solar PV + 7.4 kW EV wallbox',
          onClick: () => onSelectDemo('villa_pv_ev'),
        },
        {
          label: isEl ? 'Δείγμα: Διώροφη Κατοικία (228 m²)' : 'Demo: 2-Storey Luxury Villa (228 m²)',
          desc: isEl ? 'Κύριος MDB + υποπίνακες DB-GF & DB-1F' : 'Multi-floor MDB feeding DB-GF & DB-1F',
          onClick: () => onSelectDemo('villa_2storey'),
        },
        {
          label: isEl ? 'Δείγμα: Πολυκατοικία Κύπρου (336 m²)' : 'Demo: Cyprus Apartment Block (336 m²)',
          desc: isEl
            ? 'Πυλωτή, Ανελκυστήρας EN 81-20, DB-COM & DB-EV'
            : 'Pilotis, EN 81-20 Lift, EAC Meter Bank, DB-COM & DB-EV',
          onClick: () => onSelectDemo('apartment_block_cyprus'),
        },
        {
          label: isEl ? 'Δείγμα: Εμπορικό Γραφείο (450 m²)' : 'Demo: Commercial Office (450 m²)',
          desc: isEl ? 'Μετρητές CT 3×200A · BS 5266 / BS 5839' : '3×200A CT metering · Emergency & Fire',
          onClick: () => onSelectDemo('commercial_office'),
        },
        { kind: 'divider' },
        {
          label: isEl ? 'Αποθηκευμένες Αναθεωρήσεις (Cloud)' : 'Saved Cloud Revisions',
          desc: isEl ? 'Αποθήκευση και σύγκριση εκδόσεων μελέτης' : 'Save & diff project revisions in workspace',
          onClick: () => onNavigate('workspace'),
        },
        {
          label: isDownloading ? dict.downloadingZipBtn : isEl ? 'Εξαγωγή Πλήρους Πακέτου ΑΗΚ (.ZIP)' : 'Export Complete EAC Submission Pack (.ZIP)',
          desc: isEl ? '12 PDF A3, AutoCAD .dxf, Excel BOQ & Έντυπο Η.Μ.Υ.' : '12 A3 PDFs, layered .dxf, Excel BOQ & EAC Form',
          disabled: downloadDisabled,
          onClick: onDownloadZip,
        },
      ],
    },
    {
      key: 'design',
      label: isEl ? 'Μελέτη' : 'Design',
      items: [
        {
          label: isEl ? 'Παροχή & Κανονισμοί (BS 7671 / ΑΗΚ)' : 'Supply & Regulatory Standards',
          desc: isEl
            ? 'Προφίλ 17ης/18ης Έκδ., Γείωση TT/TN-S, Φ/Β, Περιθώριο, Ze/Ra'
            : 'EAC 17th / BS 18th profile, TT/TN-S earthing, Solar PV, headroom & overrides',
          onClick: () => onNavigate('supply'),
        },
        {
          label: isEl ? 'Συστήματα Κτιρίου & Αρχιτεκτονική Πίνακα' : 'Building Systems & Board Architecture',
          desc: isEl
            ? 'RCBO/MCB, Κλιματισμός Split/VRV/Αντλία, EV, BESS, Πισίνα, KNX'
            : 'Per-phase RCBO/MCB rails, HVAC, EV, Battery BESS, Pool, KNX & safety systems',
          onClick: () => onNavigate('systems'),
        },
        {
          label: isEl ? 'Έντυπο ΑΗΚ Η.Μ.Υ. 58.18-1 & Στοιχεία Μελετητή' : 'EAC Form HMY 58.18-1 & Firm Branding',
          desc: isEl
            ? 'Επαρχία, Δήμος, Αρ. Υποστατικού, Μετρήσεις Ελέγχου & Σφραγίδα ΕΤΕΚ'
            : 'District, premises number, Part 6 measurements & ETEK firm title block',
          onClick: () => onNavigate('eac_form'),
        },
        { kind: 'divider' },
        {
          label: isEl ? 'Επανυπολογισμός Μελέτης' : 'Recalculate Electrical Design',
          desc: isEl
            ? 'Εφαρμογή όλων των ρυθμίσεων και επανυπολογισμός σχεδίων & BOQ'
            : 'Apply all parameter & CAD edits and re-solve drawings, circuits & BOQ',
          onClick: onRecalculate,
        },
        {
          label: isEl ? 'Απόρριψη Εκκρεμών Αλλαγών CAD' : 'Discard Pending CAD Edits',
          desc: isEl ? 'Επαναφορά μη αποθηκευμένων παρεμβάσεων' : 'Clear unsaved device, room & circuit edits',
          disabled: pendingCount === 0,
          onClick: onResetOverrides,
        },
      ],
    },
    {
      key: 'drawings',
      label: isEl ? 'Σχέδια' : 'Drawings',
      items: [
        {
          label: isEl ? 'E-100 Συνδυασμένη Κάτοψη' : 'E-100 Combined Layout',
          desc: isEl ? 'Πλήρης συνδυασμένη κάτοψη φωτισμού, ισχύος & ασθενών' : 'All disciplines: lighting, power, HVAC, ELV & wet zones',
          onClick: () => onOpenPlanSheet('combined'),
        },
        {
          label: isEl ? 'E-101 Φωτισμός & Διακόπτες' : 'E-101 Lighting & Switching',
          desc: isEl ? 'Φωτιστικά σώματα, διακόπτες και κυκλώματα φωτισμού' : 'Luminaires, switch arcs & EN 12464-1 lighting loops',
          onClick: () => onOpenPlanSheet('lighting'),
        },
        {
          label: isEl ? 'E-101 Χάρτης Φωτισμού 2D (Lux)' : 'E-101 2D Photometric Lux Heatmap',
          desc: isEl ? 'Χάρτης φωτεινότητας επιπέδου εργασίας (50–500+ lx)' : '2D working-plane illuminance grid (50–500+ lx) & scale',
          onClick: () => onOpenPlanSheet('heatmap'),
        },
        {
          label: isEl ? 'E-102 Ισχύς & Κλιματισμός' : 'E-102 Power & HVAC Layout',
          desc: isEl ? 'Ρευματοδότες 13A, απομονωτές A/C, ζώνες 3.0 m λουτρού' : '13A sockets, appliances, A/C isolators & Sec 701 zones',
          onClick: () => onOpenPlanSheet('power'),
        },
        {
          label: isEl ? 'E-103 Ασθενή, Δίκτυα & Πυρανίχνευση' : 'E-103 ELV, Data & Fire Safety',
          desc: isEl ? 'Έξοδοι RJ45 Cat6, Wi-Fi, ανιχνευτές καπνού/θερμότητας' : 'RJ45 Cat6 data, Wi-Fi APs, BS 5839 fire detection & intercom',
          onClick: () => onOpenPlanSheet('elv'),
        },
        {
          label: isEl ? 'E-104 Χωροταξικό & Γείωση' : 'E-104 Site & Earthing Plan',
          desc: isEl ? 'Υπόγεια παροχή ΑΗΚ, φρεάτιο γείωσης & περιβάλλων χώρος' : 'EAC incoming cable trench, earth pit & external site works',
          onClick: () => onNavigate('site'),
        },
        {
          label: isEl ? 'E-105 Διπλό A3 (Φωτισμός + Ισχύς)' : 'E-105 Paired A3 (Lighting + Power)',
          desc: isEl ? 'Διπλή έγχρωμη κάτοψη E-101 & E-102 σε ένα A3 (πρότυπο Κύπρου)' : 'Side-by-side full-colour E-101 & E-102 on one A3 sheet',
          onClick: () => onOpenPlanSheet('paired_lp'),
        },
        {
          label: isEl ? 'E-106 Δώμα, Ηλιακά & Ντεπόζιτα' : 'E-106 Roof, Solar Tanks & PV Plan',
          desc: isEl ? 'Ηλιακά πλαίσια, ντεπόζιτα ανά διαμέρισμα, Φ/Β & DB-ROOF' : 'Per-flat solar panels & tanks (P/WH, P/PP), PV array & DB-ROOF',
          onClick: () => onOpenPlanSheet('roof_solar'),
        },
        { kind: 'divider' },
        {
          label: isEl ? 'E-201 Μονογραμμικό Διάγραμμα (SLD)' : 'E-201 Single-Line Diagram (SLD)',
          desc: isEl ? 'Σχηματικό διάγραμμα τροφοδοσίας, πινάκων & προστασιών' : 'Main incoming supply, SPD, RCD/RCBOs & outgoing feeders',
          onClick: () => onNavigate('sld'),
        },
        {
          label: isEl ? 'E-202 Κατακόρυφη Στήλη & Πίνακες' : 'E-202 Riser & DB Schedule',
          desc: isEl ? 'Κατακόρυφη στήλη υποπινάκων & κεντρική διανομή' : 'Multi-floor vertical riser & sub-main feeder cables',
          onClick: () => onNavigate('riser'),
        },
        {
          label: isEl ? 'E-203 Καμπύλες Επιλεκτικότητας I-t' : 'E-203 I-t Selectivity Curves',
          desc: isEl ? 'Χαρακτηριστικές καμπύλες επιλεκτικότητας προστασιών' : 'Upstream/downstream breaker & RCD coordination curves',
          onClick: () => onNavigate('selectivity'),
        },
        {
          label: isEl ? 'E-204 Όψεις Πινάκων DIN 18mm' : 'E-204 DIN-Rail Board Elevations',
          desc: isEl ? 'Φυσικές όψεις πινάκων σε κλίμακα 18 mm & πίνακας θύρας' : 'True 18 mm DIN-rail layouts & inside-door circuit directories',
          onClick: () => onNavigate('boards'),
        },
        {
          label: isEl ? 'E-301 Λεπτομέρειες & Γενικές Σημειώσεις' : 'E-301 Construction Details & Notes',
          desc: isEl ? 'Τυπικές λεπτομέρειες κατασκευής & τεχνικές σημειώσεις' : 'Standard installation details, earthing & Cyprus EAC notes',
          onClick: () => onNavigate('details'),
        },
      ],
    },
    {
      key: 'tools',
      label: isEl ? 'Εργαλεία CAD' : 'CAD Tools',
      items: [
        {
          label: isEl ? 'Επιλογή & Επιθεώρηση' : 'Select & Inspect',
          desc: isEl ? 'Κλικ σε χώρο ή σύμβολο για άμεση επεξεργασία ιδιοτήτων' : 'Click any room, symbol, or circuit to inspect & edit',
          shortcut: 'V',
          onClick: () => onSelectTool('select'),
        },
        {
          label: isEl ? 'Μετατόπιση Κάτοψης (Pan)' : 'Pan Canvas',
          desc: isEl ? 'Σύρετε την κάτοψη ελεύθερα με το ποντίκι' : 'Drag floorplan smoothly (or hold Space + drag)',
          shortcut: 'H',
          onClick: () => onSelectTool('pan'),
        },
        {
          label: isEl ? 'Προσθήκη Συμβόλου IEC 60617' : 'Add IEC 60617 Symbol',
          desc: isEl ? 'Άνοιγμα παλέτας 14 συμβόλων και τοποθέτηση στην κάτοψη' : 'Open 14-symbol IEC palette and click floorplan to place',
          shortcut: 'A',
          onClick: () => {
            onOpenCadDrawer('cad')
            onSelectTool('place')
          },
        },
        {
          label: isEl ? 'Μετακίνηση Συσκευής' : 'Move Device',
          desc: isEl ? 'Επιλέξτε συσκευή και κάντε κλικ στη νέα της θέση' : 'Pick any device on the plan and click its new position',
          shortcut: 'M',
          onClick: () => onSelectTool('move'),
        },
        {
          label: isEl ? 'Χάρακας Μέτρησης & Ζώνη 3.0m' : 'Measure Ruler & 3.0 m Clearance',
          desc: isEl ? 'Μέτρηση αποστάσεων σε m/mm με έλεγχο λουτρού ΑΗΚ' : 'Two-click distance check against Cyprus EAC 3.0 m wet zone',
          shortcut: 'R',
          onClick: () => onSelectTool('measure'),
        },
        { kind: 'divider' },
        {
          label: isEl ? 'Μετακίνηση Κύριου Πίνακα DB1' : 'Relocate DB1 Main Board',
          desc: isEl ? 'Επανατοποθέτηση πίνακα & αυτόματη επαναδρομολόγηση καλωδίων' : 'Click new wall location to re-route all home-runs & lengths',
          onClick: () => onStartRelocate('db'),
        },
        {
          label: isEl ? 'Μετακίνηση Ερμαρίου Μετρητή ΑΗΚ' : 'Relocate EAC Meter Cabinet',
          desc: isEl ? 'Ορισμός θέσης μετρητή για υπολογισμό παροχικού καλωδίου' : 'Set boundary meter box location for incoming sub-main sizing',
          onClick: () => onStartRelocate('meter'),
        },
        {
          label: isEl ? 'Άνοιγμα Δέντρου Χώρων & Κυκλωμάτων' : 'Open Model Tree Drawer',
          desc: isEl ? 'Περιήγηση ορόφων, χώρων, πινάκων και κυκλωμάτων' : 'Browse floors, rooms, boards & circuits beside floorplan',
          onClick: () => onOpenCadDrawer('tree'),
        },
        {
          label: isEl ? 'Άνοιγμα Επιπέδων & Συμβόλων CAD' : 'Open CAD Layers & Symbols Drawer',
          desc: isEl ? 'Εναλλαγή 12 επιπέδων CAD και παλέτα 14 συμβόλων IEC' : 'Toggle 12 instant CAD layers & 14 IEC 60617 symbols',
          onClick: () => onOpenCadDrawer('cad'),
        },
        { kind: 'divider' },
        {
          label: dict.undoBtn,
          desc: isEl ? 'Αναίρεση τελευταίας αλλαγής CAD' : 'Undo last CAD or circuit edit',
          shortcut: 'Ctrl+Z',
          disabled: !canUndo,
          onClick: onUndo,
        },
        {
          label: dict.redoBtn,
          desc: isEl ? 'Επανάληψη αλλαγής CAD' : 'Redo reverted edit',
          shortcut: 'Ctrl+Y',
          disabled: !canRedo,
          onClick: onRedo,
        },
      ],
    },
    {
      key: 'verify',
      label: isEl ? 'Έλεγχος & BOQ' : 'Verify & Export',
      items: [
        {
          label: dict.tabCircuits,
          desc: isEl ? 'Τριφασική ισορροπία, φωτοτεχνία και πίνακας BS 7671' : '3-phase load balance, EN 12464 photometrics & BS 7671 circuit table',
          onClick: () => onNavigate('circuits'),
        },
        {
          label: isEl ? 'Πύλη Ελέγχου & Επισημάνσεις ΕΤΕΚ' : 'ETEK Review Gate & Compliance Flags',
          desc: isEl ? 'Επιθεώρηση προειδοποιήσεων και κανονιστικών ελέγχων' : 'Inspect blockers, warnings & regulatory compliance notes',
          onClick: () => onNavigate('flags'),
        },
        { kind: 'divider' },
        {
          label: dict.tabBoq,
          desc: isEl ? 'Προμέτρηση υλικών & εργασιών σε EUR (ΕΝΟΤΗΤΕΣ 01–10)' : 'Priced or blank-rate Cyprus tender schedule (SEC 01–10)',
          onClick: () => onNavigate('boq'),
        },
        {
          label: dict.tabExportPack,
          desc: isEl ? 'Προεπισκόπηση όλων των παραδοτέων του φακέλου ZIP' : 'Inspect all 5 deliverables inside the 1-click EAC ZIP pack',
          onClick: () => onNavigate('export'),
        },
        {
          label: dict.kbTitle,
          desc: isEl ? 'Αναζήτηση κανονισμών BS 7671, EN 12464, DIN 18015, BS 5266' : 'Full-text search across BS 7671, EN 12464, DIN 18015 & handbooks',
          onClick: () => onNavigate('knowledge'),
        },
      ],
    },
    {
      key: 'help',
      label: isEl ? 'Βοήθεια' : 'Help',
      items: [
        {
          label: isEl ? 'Γρήγορος Οδηγός Ροής 4 Βημάτων & Συντομεύσεις' : '4-Step Quick Start Tour & Shortcuts',
          desc: isEl ? 'Κατανόηση της ροής εργασίας και όλων των πλήκτρων CAD' : 'Visual walkthrough of CyElec workflow & keyboard controls',
          onClick: onOpenHowToUse,
        },
        {
          label: isEl ? 'Βάση Γνώσης Προτύπων & Κανονισμών' : 'Standards Knowledge Database',
          desc: isEl ? '12 τεχνικά εγχειρίδια και πρότυπα με άμεση αναζήτηση' : 'Search 12 cited electrical standards & design handbooks',
          onClick: () => onNavigate('knowledge'),
        },
        {
          label: isEl ? 'Αναλυτικός Οδηγός Μελέτης ΕΤΕΚ / ΑΗΚ' : 'Full ETEK / Cyprus EAC Engineering Guide',
          desc: isEl ? 'Όρια πτώσης τάσης, γείωση TT, ζώνες 701 & κανόνες ΑΗΚ' : 'Voltage drop limits, TT earthing, Sec 701 & EAC escalation rules',
          onClick: () => onNavigate('guide'),
        },
        ...(config.showApiDocs
          ? [
              { kind: 'divider' as const },
              {
                label: `${dict.apiDocs} (/docs) ↗`,
                desc: isEl ? 'Διαδραστική τεκμηρίωση REST API (OpenAPI)' : 'Open interactive FastAPI / OpenAPI reference in new tab',
                onClick: () => window.open('/docs', '_blank', 'noopener,noreferrer'),
              },
            ]
          : []),
      ],
    },
  ]

  return (
    <div className="app-menubar" ref={barRef} role="menubar" aria-label="Application Menu">
      <div className="menubar-left">
        <button
          type="button"
          className="menubar-brand wb-brand"
          title={dict.appTitle}
          onClick={() => onNavigate('setup')}
        >
          <img src="/logo.png" alt="CyElec" width={20} height={20} />
          <strong>CyElec Studio</strong>
        </button>

        <nav className="menubar-menus" aria-label="Main menus">
          {menus.map((m) => {
            const isOpen = openMenu === m.key
            return (
              <div key={m.key} className="menu-slot">
                <button
                  id={`topMenu_${m.key}`}
                  type="button"
                  role="menuitem"
                  aria-haspopup="menu"
                  aria-expanded={isOpen}
                  className={`menubar-trigger ${isOpen ? 'open' : ''}`}
                  onClick={() => {
                    const hovered = hoverOpenedRef.current
                    if (isOpen && hovered && hovered.key === m.key && Date.now() - hovered.ts < 500) {
                      hoverOpenedRef.current = null
                      return
                    }
                    hoverOpenedRef.current = null
                    setOpenMenu(isOpen ? null : m.key)
                  }}
                  onMouseEnter={() => {
                    if (openMenu && openMenu !== m.key) {
                      hoverOpenedRef.current = { key: m.key, ts: Date.now() }
                      setOpenMenu(m.key)
                    }
                  }}
                >
                  {m.label}
                </button>
                {isOpen && (
                  <div className="menu-dropdown" role="menu">
                    {m.items.map((it, idx) =>
                      it.kind === 'divider' ? (
                        <div key={`div-${idx}`} className="menu-divider" role="separator" />
                      ) : (
                        <button
                          key={it.id || `${m.key}-${idx}`}
                          id={it.id}
                          type="button"
                          role="menuitem"
                          disabled={it.disabled}
                          className="menu-item-btn"
                          onClick={() => runAndClose(it.onClick)}
                        >
                          <div className="menu-item-top">
                            <span className="menu-item-lbl">{it.label}</span>
                            {it.shortcut && <kbd className="menu-kbd mono">{it.shortcut}</kbd>}
                          </div>
                          {it.desc && <span className="menu-item-desc">{it.desc}</span>}
                        </button>
                      ),
                    )}
                  </div>
                )}
              </div>
            )
          })}
        </nav>
      </div>

      <div className="menubar-right">
        {activeProjectLabel && (
          <button
            id="menubarProjectChip"
            type="button"
            className={`menubar-project-chip ${hasUploadedFile ? 'is-user-plan' : 'is-demo-plan'}`}
            onClick={() => onNavigate('setup')}
            title={
              hasUploadedFile
                ? isEl
                  ? 'Ενεργό μεταφορτωμένο έργο — κλικ για διαχείριση αρχείων'
                  : 'Active uploaded plan — click to manage files & layers'
                : isEl
                  ? 'Δείγμα έργου — κλικ για μεταφόρτωση της δικής σας κάτοψης'
                  : 'Sample demo — click to upload your own architectural plan'
            }
          >
            {activeProjectLabel}
          </button>
        )}

        <div id="langSwitch" className="lang-switch" role="group" aria-label="Language">
          <a href="/" className={config.uiLang === 'en' ? 'active' : ''} title="English">
            EN
          </a>
          <a href="/el" className={config.uiLang === 'el' ? 'active' : ''} title="Ελληνικά">
            ΕΛ
          </a>
        </div>

        {session.user ? (
          <button
            id="hdrAccountBtn"
            type="button"
            className="acct-pill"
            onClick={onLogout}
            title={session.user.email}
          >
            {session.user.display_name || session.user.email} ({dict.signOut})
          </button>
        ) : (
          <button id="hdrAccountBtn" type="button" className="acct-pill" onClick={onOpenAuth}>
            {dict.signInRegister}
          </button>
        )}
      </div>
    </div>
  )
}
