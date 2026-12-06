import type { ReactNode } from 'react'
import { useEffect, useRef, useState } from 'react'
import type { I18nDict } from '../i18n'
import type {
  AnchorTarget,
  AuthSession,
  BenchmarkId,
  CadDrawerMode,
  CadTool,
  CyElecBootstrapConfig,
  DraftingAids,
  PlanSheet,
  WorkbenchTabId,
} from '../types/cyelec'
import {
  IconAnchorPin,
  IconArrayGrid,
  IconAutoSync,
  IconBoq,
  IconBuilding,
  IconCircuitBrush,
  IconCircuitTable,
  IconCopyClone,
  IconCursorSelect,
  IconDataElv,
  IconDetails,
  IconDinBoard,
  IconDiscard,
  IconEraser,
  IconExportZip,
  IconExternal,
  IconFloorplan,
  IconFolderPlan,
  IconFormStamp,
  IconGridDots,
  IconHandPan,
  IconHelpCircle,
  IconLayers,
  IconLuminaire,
  IconLuxHeatmap,
  IconModelTree,
  IconMoveAxes,
  IconOrthoAngle,
  IconPairedSheet,
  IconPowerSocket,
  IconRecalc,
  IconRedo,
  IconRevision,
  IconRiser,
  IconRoofSolar,
  IconRuler,
  IconSelectivity,
  IconShieldCheck,
  IconSiteEarth,
  IconSld,
  IconSnapMagnet,
  IconStampAdd,
  IconStandardsBook,
  IconSupply,
  IconSwitchLink,
  IconSystems,
  IconUndo,
  IconUpload,
  IconUser,
} from './CadIcons'

type MenuKey = 'file' | 'design' | 'drawings' | 'tools' | 'verify' | 'help'

interface MenuEntry {
  kind?: 'item' | 'divider' | 'section'
  id?: string
  icon?: ReactNode
  label?: string
  desc?: string
  shortcut?: string
  code?: string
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
  draftingAids?: DraftingAids
  onToggleDraftingAid?: (key: 'gridVisible' | 'snapEnabled' | 'orthoEnabled' | 'osnapEnabled') => void
  autoSyncEnabled?: boolean
  onToggleAutoSync?: () => void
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
  draftingAids,
  onToggleDraftingAid,
  autoSyncEnabled,
  onToggleAutoSync,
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
        { kind: 'section', label: isEl ? 'Εισαγωγή' : 'Import' },
        {
          id: 'menuUploadPlan',
          icon: <IconUpload size={14} />,
          label: isEl ? 'Άνοιγμα Κάτοψης...' : 'Upload Architectural Plan...',
          desc: isEl ? '.dwg, .dxf, .ifc ή .pdf (με OCR)' : 'Import .dwg, .dxf, .ifc, vector or scanned .pdf',
          onClick: onTriggerUpload,
        },
        {
          icon: <IconFolderPlan size={14} />,
          label: isEl ? 'Διαχείριση Αρχείων' : 'Files & Sample Projects',
          desc: isEl ? 'Όροφοι, επίπεδα CAD και δείγματα' : 'Multi-floor files, CAD layers & demos',
          onClick: () => onNavigate('setup'),
        },
        ...(hasUploadedFile
          ? [
              {
                icon: <IconDiscard size={14} />,
                label: isEl ? 'Καθαρισμός Αρχείου' : 'Clear Uploaded Plan',
                desc: isEl ? 'Επιστροφή σε δείγμα έργου' : 'Return to sample demo building',
                onClick: onClearUpload,
              },
            ]
          : []),
        { kind: 'divider' },
        { kind: 'section', label: isEl ? 'Δείγματα Κύπρου' : 'Sample Buildings' },
        {
          icon: <IconBuilding size={14} />,
          label: isEl ? 'Διαμέρισμα 3 Υ/Δ (120 m²)' : '3-Bed Cyprus Apartment (120 m²)',
          desc: isEl ? 'TT · 3×60A · DB1' : 'Residential TT · 3×60A · single DB1',
          onClick: () => onSelectDemo('apartment_3bed'),
        },
        {
          icon: <IconBuilding size={14} />,
          label: isEl ? 'Μονοκατοικία + Φ/Β & EV (216 m²)' : 'Detached Villa + PV & EV (216 m²)',
          desc: isEl ? 'Φ/Β 7.5 kVA · EV 7.4 kW' : '7.5 kVA Solar PV · 7.4 kW EV wallbox',
          onClick: () => onSelectDemo('villa_pv_ev'),
        },
        {
          icon: <IconBuilding size={14} />,
          label: isEl ? 'Διώροφη Κατοικία (228 m²)' : '2-Storey Luxury Villa (228 m²)',
          desc: isEl ? 'MDB → DB-GF & DB-1F' : 'Multi-floor MDB → DB-GF & DB-1F',
          onClick: () => onSelectDemo('villa_2storey'),
        },
        {
          icon: <IconBuilding size={14} />,
          label: isEl ? 'Πολυκατοικία Κύπρου (336 m²)' : 'Cyprus Apartment Block (336 m²)',
          desc: isEl ? 'Πυλωτή, Ανελκυστήρας, DB-COM & DB-EV' : 'Pilotis, lift, meter bank, DB-COM & DB-EV',
          onClick: () => onSelectDemo('apartment_block_cyprus'),
        },
        {
          icon: <IconBuilding size={14} />,
          label: isEl ? 'Εμπορικό Γραφείο (450 m²)' : 'Commercial Office (450 m²)',
          desc: isEl ? '3×200A CT · BS 5266 / BS 5839' : '3×200A CT metering · emergency & fire',
          onClick: () => onSelectDemo('commercial_office'),
        },
        { kind: 'divider' },
        { kind: 'section', label: isEl ? 'Αποθήκευση & Εξαγωγή' : 'Save & Export' },
        {
          icon: <IconRevision size={14} />,
          label: isEl ? 'Αναθεωρήσεις Cloud' : 'Saved Cloud Revisions',
          desc: isEl ? 'Αποθήκευση & σύγκριση εκδόσεων' : 'Save snapshots and compare revisions',
          onClick: () => onNavigate('workspace'),
        },
        {
          icon: <IconExportZip size={14} />,
          label: isDownloading
            ? dict.downloadingZipBtn
            : isEl
              ? 'Εξαγωγή Πακέτου ΑΗΚ (.ZIP)'
              : 'Export EAC Submission Pack (.ZIP)',
          desc: isEl ? 'PDF A3, .dxf, Excel BOQ & Η.Μ.Υ. 58.18-1' : 'A3 PDFs, layered .dxf, BOQ & EAC form',
          disabled: downloadDisabled,
          onClick: onDownloadZip,
        },
      ],
    },
    {
      key: 'design',
      label: isEl ? 'Μελέτη' : 'Design',
      items: [
        { kind: 'section', label: isEl ? 'Προδιαγραφές' : 'Parameters' },
        {
          icon: <IconSupply size={14} />,
          label: isEl ? 'Παροχή & Κανονισμοί' : 'Supply & Standards',
          desc: isEl ? 'BS 7671, γείωση TT/TN-S, Φ/Β & Cg' : 'EAC profile, TT/TN-S earthing, PV & Cg',
          onClick: () => onNavigate('supply'),
        },
        {
          icon: <IconSystems size={14} />,
          label: isEl ? 'Συστήματα Κτιρίου' : 'Building Systems & Boards',
          desc: isEl ? 'RCBO/MCB, HVAC, EV, BESS, KNX & ασφάλεια' : 'RCBO/MCB rails, HVAC, EV, BESS & KNX',
          onClick: () => onNavigate('systems'),
        },
        {
          icon: <IconFormStamp size={14} />,
          label: isEl ? 'Έντυπο ΑΗΚ & Σφραγίδα' : 'EAC Form HMY 58.18-1 & Stamp',
          desc: isEl ? 'Στοιχεία ακινήτου, μετρήσεις & ΕΤΕΚ' : 'Premises metadata, tests & title block',
          onClick: () => onNavigate('eac_form'),
        },
        { kind: 'divider' },
        { kind: 'section', label: isEl ? 'Επίλυση' : 'Solver' },
        {
          icon: <IconRecalc size={14} />,
          label: isEl ? 'Επανυπολογισμός Μελέτης' : 'Recalculate Design',
          desc: isEl ? 'Ενημέρωση σχεδίων, καλωδίων & BOQ' : 'Re-run BS 7671 solver with latest edits',
          onClick: onRecalculate,
        },
        {
          icon: <IconDiscard size={14} />,
          label: isEl ? 'Απόρριψη Εκκρεμών Αλλαγών' : 'Discard Pending CAD Edits',
          desc: isEl ? 'Επαναφορά μη αποθηκευμένων αλλαγών' : 'Revert unsaved device & circuit edits',
          disabled: pendingCount === 0,
          onClick: onResetOverrides,
        },
      ],
    },
    {
      key: 'drawings',
      label: isEl ? 'Σχέδια' : 'Drawings',
      items: [
        { kind: 'section', label: isEl ? 'Κατόψεις (E-100 – E-106)' : 'Plans (E-100 – E-106)' },
        {
          icon: <IconFloorplan size={14} />,
          label: isEl ? 'E-100 Συνδυασμένη Κάτοψη' : 'E-100 Combined Layout',
          desc: isEl ? 'Φωτισμός, ισχύς, HVAC & ασθενή' : 'Lighting, power, HVAC, ELV & wet zones',
          onClick: () => onOpenPlanSheet('combined'),
        },
        {
          icon: <IconLuminaire size={14} />,
          label: isEl ? 'E-101 Φωτισμός & Διακόπτες' : 'E-101 Lighting & Switching',
          desc: isEl ? 'Φωτιστικά, τόξα διακοπτών & βρόχοι' : 'Luminaires, switch arcs & lighting loops',
          onClick: () => onOpenPlanSheet('lighting'),
        },
        {
          icon: <IconLuxHeatmap size={14} />,
          label: isEl ? 'E-101 Χάρτης Φωτισμού 2D (Lux)' : 'E-101 2D Photometric Lux Heatmap',
          desc: isEl ? 'Κατανομή φωτεινότητας (50–500+ lx)' : 'EN 12464-1 illuminance grid (50–500+ lx)',
          onClick: () => onOpenPlanSheet('heatmap'),
        },
        {
          icon: <IconPowerSocket size={14} />,
          label: isEl ? 'E-102 Ισχύς & Κλιματισμός' : 'E-102 Power & HVAC Layout',
          desc: isEl ? 'Ρευματοδότες 13A, συσκευές & A/C' : '13A sockets, appliances & A/C isolators',
          onClick: () => onOpenPlanSheet('power'),
        },
        {
          icon: <IconDataElv size={14} />,
          label: isEl ? 'E-103 Ασθενή & Πυρανίχνευση' : 'E-103 ELV, Data & Fire Safety',
          desc: isEl ? 'RJ45 Cat6, Wi-Fi, καπνού & θυροτηλ.' : 'Data, Wi-Fi APs, BS 5839 fire & intercom',
          onClick: () => onOpenPlanSheet('elv'),
        },
        {
          icon: <IconSiteEarth size={14} />,
          label: isEl ? 'E-104 Χωροταξικό & Γείωση' : 'E-104 Site & Earthing Plan',
          desc: isEl ? 'Παροχή ΑΗΚ, φρεάτιο & εξωτερικά' : 'Incoming trench, earth pit & externals',
          onClick: () => onNavigate('site'),
        },
        {
          icon: <IconPairedSheet size={14} />,
          label: isEl ? 'E-105 Διπλό A3 (Φωτισμός + Ισχύς)' : 'E-105 Paired A3 (Lighting + Power)',
          desc: isEl ? 'E-101 & E-102 δίπλα-δίπλα σε ένα A3' : 'Side-by-side full-colour E-101 & E-102',
          onClick: () => onOpenPlanSheet('paired_lp'),
        },
        {
          icon: <IconRoofSolar size={14} />,
          label: isEl ? 'E-106 Δώμα, Ηλιακά & Ντεπόζιτα' : 'E-106 Roof, Solar Tanks & PV Plan',
          desc: isEl ? 'Ηλιακά ανά διαμέρισμα, Φ/Β & DB-ROOF' : 'Solar tanks (P/WH, P/PP), PV & DB-ROOF',
          onClick: () => onOpenPlanSheet('roof_solar'),
        },
        { kind: 'divider' },
        { kind: 'section', label: isEl ? 'Διαγράμματα (E-201 – E-301)' : 'Schematics (E-201 – E-301)' },
        {
          icon: <IconSld size={14} />,
          label: isEl ? 'E-201 Μονογραμμικό Διάγραμμα' : 'E-201 Single-Line Diagram (SLD)',
          desc: isEl ? 'Παροχή, SPD, ΔΔΕ/RCBO & αναχωρήσεις' : 'Incoming supply, SPD, RCDs & feeders',
          onClick: () => onNavigate('sld'),
        },
        {
          icon: <IconRiser size={14} />,
          label: isEl ? 'E-202 Κατακόρυφη Στήλη' : 'E-202 Riser & DB Schedule',
          desc: isEl ? 'Κεντρική διανομή & υποπίνακες' : 'Vertical riser & sub-main feeder cables',
          onClick: () => onNavigate('riser'),
        },
        {
          icon: <IconSelectivity size={14} />,
          label: isEl ? 'E-203 Επιλεκτικότητα I-t' : 'E-203 I-t Selectivity Curves',
          desc: isEl ? 'Συντονισμός ασφαλειών & ΔΔΕ' : 'Breaker & RCD coordination curves',
          onClick: () => onNavigate('selectivity'),
        },
        {
          icon: <IconDinBoard size={14} />,
          label: isEl ? 'E-204 Όψεις Πινάκων DIN 18mm' : 'E-204 DIN-Rail Board Elevations',
          desc: isEl ? 'Κλίμακα 18 mm & ευρετήριο θύρας' : '18 mm DIN layouts & circuit directory',
          onClick: () => onNavigate('boards'),
        },
        {
          icon: <IconDetails size={14} />,
          label: isEl ? 'E-301 Λεπτομέρειες Κατασκευής' : 'E-301 Construction Details & Notes',
          desc: isEl ? 'Τυπικές λεπτομέρειες & σημειώσεις ΑΗΚ' : 'Earthing details & Cyprus EAC notes',
          onClick: () => onNavigate('details'),
        },
      ],
    },
    {
      key: 'tools',
      label: isEl ? 'Εργαλεία CAD' : 'CAD Tools',
      items: [
        { kind: 'section', label: isEl ? 'Σχεδίαση & Τοποθέτηση' : 'Drafting & Placement' },
        {
          icon: <IconCursorSelect size={14} />,
          label: isEl ? 'Επιλογή & Πολλαπλή Επιλογή' : 'Select / Multi-Select',
          desc: isEl ? 'Shift+κλικ ή Shift+πλαίσιο για ομαδικές ενέργειες' : 'Shift+click or Shift+drag box to align/batch edit',
          shortcut: 'V',
          onClick: () => onSelectTool('select'),
        },
        {
          icon: <IconHandPan size={14} />,
          label: isEl ? 'Μετατόπιση Κάτοψης' : 'Pan Canvas',
          desc: isEl ? 'Σύρετε ελεύθερα (ή Space + σύρσιμο)' : 'Drag viewport (or hold Space + drag)',
          shortcut: 'H',
          onClick: () => onSelectTool('pan'),
        },
        {
          icon: <IconStampAdd size={14} />,
          label: isEl ? 'Προσθήκη Συμβόλου IEC (42)' : 'Add IEC 60617 Symbol (42)',
          desc: isEl ? 'Επιλογή & τοποθέτηση με έλξη τοίχων' : 'Stamp symbols with wall OSNAP & circuit default',
          shortcut: 'A',
          onClick: () => {
            onOpenCadDrawer('cad')
            onSelectTool('place')
          },
        },
        {
          icon: <IconArrayGrid size={14} />,
          label: isEl ? 'Σειρά / Πλέγμα Συμβόλων' : 'Linear / 2D Grid Array',
          desc: isEl ? 'Ισαπέχουσα τοποθέτηση N φωτιστικών/ρευμ.' : 'Stamp evenly spaced row or room luminaire grid',
          shortcut: 'G',
          onClick: () => {
            onOpenCadDrawer('cad')
            onSelectTool('array')
          },
        },
        { kind: 'divider' },
        { kind: 'section', label: isEl ? 'Τροποποίηση & Καλωδίωση' : 'Modify & Wiring' },
        {
          icon: <IconMoveAxes size={14} />,
          label: isEl ? 'Μετακίνηση Συσκευής' : 'Move Device(s)',
          desc: isEl ? 'Σύρσιμο, κλικ ή μετατόπιση ΔX/ΔY & βελάκια' : 'Drag, click target, or exact ΔX/ΔY & Arrow nudge',
          shortcut: 'M',
          onClick: () => onSelectTool('move'),
        },
        {
          icon: <IconCopyClone size={14} />,
          label: isEl ? 'Αντιγραφή / Κλώνος (CO)' : 'Copy / Stamp Clones (CO)',
          desc: isEl ? 'Πολλαπλή σφράγιση όμοιου συμβόλου' : 'Clone existing device (type, circuit & AFFL)',
          shortcut: 'C',
          onClick: () => onSelectTool('copy'),
        },
        {
          icon: <IconEraser size={14} />,
          label: isEl ? 'Διαγραφή / Επαναφορά' : 'Erase / Restore Device',
          desc: isEl ? 'Κλικ για αφαίρεση · ξανά κλικ για επαναφορά' : 'Click to remove · click × marker to restore',
          shortcut: 'X',
          onClick: () => onSelectTool('erase'),
        },
        {
          icon: <IconCircuitBrush size={14} />,
          label: isEl ? 'Πινέλο Κυκλώματος' : 'Assign Circuit Brush',
          desc: isEl ? 'Ταχεία εκχώρηση συσκευών σε κύκλωμα' : 'Paint target circuit onto devices (Alt+click pick)',
          shortcut: 'K',
          onClick: () => onSelectTool('circuit_brush'),
        },
        {
          icon: <IconSwitchLink size={14} />,
          label: isEl ? 'Σύνδεση Ομάδας Διακόπτη' : 'Link Switch Group',
          desc: isEl ? 'Ομαδοποίηση διακόπτη & φωτιστικών (a, b, c)' : 'Bind switches & luminaires into group a, b, c…',
          shortcut: 'L',
          onClick: () => onSelectTool('switch_link'),
        },
        {
          icon: <IconRuler size={14} />,
          label: isEl ? 'Μέτρηση / Όδευση / Ζώνη 3.0m' : 'Measure, Cable Run & Wet Zone',
          desc: isEl ? 'Απόσταση, πολυγωνική όδευση & κύκλος 3.0m' : 'Distance (+pin), polyline route & 3.0 m ring',
          shortcut: 'R',
          onClick: () => onSelectTool('measure'),
        },
        ...(onToggleDraftingAid
          ? [
              { kind: 'divider' as const },
              { kind: 'section' as const, label: isEl ? 'Βοηθήματα Ακριβείας' : 'Precision Aids' },
              {
                icon: <IconSnapMagnet size={14} />,
                label: `${isEl ? 'Έλξη Τοίχων OSNAP' : 'Wall & Corner OSNAP'} (${draftingAids?.osnapEnabled ? 'ON' : 'OFF'})`,
                desc: isEl ? 'Γωνίες (END), μέσα (MID), τοίχοι & ευθυγράμμιση' : 'Snap to endpoints, midpoints, walls & align guides',
                shortcut: 'F3',
                onClick: () => onToggleDraftingAid('osnapEnabled'),
              },
              {
                icon: <IconGridDots size={14} />,
                label: `${isEl ? 'Πλέγμα Κάτοψης' : 'Metric Drafting Grid'} (${draftingAids?.gridVisible ? 'ON' : 'OFF'})`,
                desc: isEl ? 'Εμφάνιση μετρικού πλέγματος αναφοράς' : 'Show true-scale metric reference grid',
                shortcut: 'F7',
                onClick: () => onToggleDraftingAid('gridVisible'),
              },
              {
                icon: <IconOrthoAngle size={14} />,
                label: `${isEl ? 'Κλείδωμα Ορθής Γωνίας (Ortho)' : 'Ortho 90° Lock'} (${draftingAids?.orthoEnabled ? 'ON' : 'OFF'})`,
                desc: isEl ? 'Οριζόντια/κάθετη δέσμευση (ή κρατήστε Shift)' : 'Constrain moves & runs to 0°/90° (or hold Shift)',
                shortcut: 'F8',
                onClick: () => onToggleDraftingAid('orthoEnabled'),
              },
              {
                icon: <IconGridDots size={14} />,
                label: `${isEl ? 'Βήμα Πλέγματος Snap' : 'Grid Snap'} (${draftingAids?.snapEnabled ? `${draftingAids.gridStepMm}mm` : 'OFF'})`,
                desc: isEl ? 'Στρογγυλοποίηση σε βήμα 50/100/250/500 mm' : 'Round coordinates to 50/100/250/500 mm step',
                shortcut: 'F9',
                onClick: () => onToggleDraftingAid('snapEnabled'),
              },
              ...(onToggleAutoSync
                ? [
                    {
                      icon: <IconAutoSync size={14} />,
                      label: `${isEl ? 'Αυτόματη Ενημέρωση Σχεδίου' : 'Auto-Apply CAD Edits'} (${autoSyncEnabled ? 'ON' : 'OFF'})`,
                      desc: isEl
                        ? 'Άμεση επανεπίλυση σε προσθήκη, αλλαγή, περιστροφή & διαγραφή'
                        : 'Automatically recalculate plan, conduits & BOQ on every edit',
                      onClick: onToggleAutoSync,
                    },
                  ]
                : []),
            ]
          : []),
        { kind: 'divider' },
        { kind: 'section', label: isEl ? 'Σημεία & Πάνελ' : 'Anchors & Palettes' },
        {
          icon: <IconAnchorPin size={14} />,
          label: isEl ? 'Μετακίνηση Πίνακα DB1' : 'Relocate DB1 Main Board',
          desc: isEl ? 'Νέα θέση πίνακα & μήκη καλωδίων' : 'Re-route home-runs to new wall location',
          onClick: () => onStartRelocate('db'),
        },
        {
          icon: <IconAnchorPin size={14} />,
          label: isEl ? 'Μετακίνηση Μετρητή ΑΗΚ' : 'Relocate EAC Meter Cabinet',
          desc: isEl ? 'Θέση ερμαρίου για παροχικό καλώδιο' : 'Set boundary meter box position',
          onClick: () => onStartRelocate('meter'),
        },
        {
          icon: <IconModelTree size={14} />,
          label: isEl ? 'Δέντρο Χώρων' : 'Model Tree Palette',
          desc: isEl ? 'Όροφοι, χώροι, πίνακες & κυκλώματα' : 'Toggle room & circuit hierarchy drawer',
          onClick: () => onOpenCadDrawer('tree'),
        },
        {
          icon: <IconLayers size={14} />,
          label: isEl ? 'Επίπεδα & Σύμβολα CAD' : 'Layers & Symbols Palette',
          desc: isEl ? '12 επίπεδα CAD, 6 προεπιλογές & 42 σύμβολα IEC' : 'Toggle 12 layers, presets & 42 IEC symbols',
          onClick: () => onOpenCadDrawer('cad'),
        },
        { kind: 'divider' },
        { kind: 'section', label: isEl ? 'Ιστορικό' : 'History' },
        {
          icon: <IconUndo size={14} />,
          label: dict.undoBtn,
          desc: isEl ? 'Αναίρεση τελευταίας αλλαγής' : 'Revert last CAD or circuit edit',
          shortcut: 'Ctrl+Z',
          disabled: !canUndo,
          onClick: onUndo,
        },
        {
          icon: <IconRedo size={14} />,
          label: dict.redoBtn,
          desc: isEl ? 'Επανάληψη αλλαγής' : 'Re-apply undone edit',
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
        { kind: 'section', label: isEl ? 'Επαλήθευση' : 'Verification' },
        {
          icon: <IconCircuitTable size={14} />,
          label: dict.tabCircuits,
          desc: isEl ? 'Ισορροπία φάσεων, Lux & διατομές' : 'Phase balance, Lux & BS 7671 schedule',
          onClick: () => onNavigate('circuits'),
        },
        {
          icon: <IconShieldCheck size={14} />,
          label: isEl ? 'Έλεγχος Συμμόρφωσης ΕΤΕΚ' : 'ETEK Review Gate',
          desc: isEl ? 'Σφάλματα, προειδοποιήσεις & σημειώσεις' : 'Blockers, warnings & regulatory flags',
          onClick: () => onNavigate('flags'),
        },
        { kind: 'divider' },
        { kind: 'section', label: isEl ? 'Κόστος & Υποβολή' : 'Deliverables' },
        {
          icon: <IconBoq size={14} />,
          label: dict.tabBoq,
          desc: isEl ? 'Προμέτρηση EUR (10 ενότητες)' : 'Cyprus EUR tender schedule (SEC 01–10)',
          onClick: () => onNavigate('boq'),
        },
        {
          icon: <IconExportZip size={14} />,
          label: dict.tabExportPack,
          desc: isEl ? 'Προεπισκόπηση & λήψη φακέλου ZIP' : 'Inspect deliverables & print settings',
          onClick: () => onNavigate('export'),
        },
        {
          icon: <IconStandardsBook size={14} />,
          label: dict.kbTitle,
          desc: isEl ? 'Αναζήτηση σε 12 πρότυπα & εγχειρίδια' : 'Search BS 7671, EN 12464 & DIN 18015',
          onClick: () => onNavigate('knowledge'),
        },
      ],
    },
    {
      key: 'help',
      label: isEl ? 'Βοήθεια' : 'Help',
      items: [
        {
          icon: <IconHelpCircle size={14} />,
          label: isEl ? 'Γρήγορος Οδηγός & Συντομεύσεις' : 'Quick Start & How to Use',
          desc: isEl ? 'Ροή 4 βημάτων και πλήκτρα CAD' : '4-step workflow tour & keyboard shortcuts',
          onClick: onOpenHowToUse,
        },
        {
          icon: <IconStandardsBook size={14} />,
          label: isEl ? 'Βάση Κανονισμών' : 'Standards Knowledge Database',
          desc: isEl ? '12 τεχνικά πρότυπα με αναζήτηση' : '12 cited electrical standards & clauses',
          onClick: () => onNavigate('knowledge'),
        },
        {
          icon: <IconFormStamp size={14} />,
          label: isEl ? 'Οδηγός Μελέτης ΕΤΕΚ / ΑΗΚ' : 'ETEK / Cyprus EAC Guide',
          desc: isEl ? 'Πτώση τάσης, TT, ζώνες 701 & ΑΗΚ' : 'Voltage drop, TT earthing & EAC rules',
          onClick: () => onNavigate('guide'),
        },
        ...(config.showApiDocs
          ? [
              { kind: 'divider' as const },
              {
                icon: <IconExternal size={14} />,
                label: `${dict.apiDocs} (/docs)`,
                desc: isEl ? 'Τεκμηρίωση REST API (OpenAPI)' : 'Open interactive OpenAPI docs',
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
          <img src="/logo.png" alt="CyElec" width={18} height={18} />
          <strong>CyElec</strong>
          <span className="menubar-brand-tag">CAD</span>
        </button>

        <span className="menubar-sep" aria-hidden="true" />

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
                    {m.items.map((it, idx) => {
                      if (it.kind === 'divider') {
                        return <div key={`div-${idx}`} className="menu-divider" role="separator" />
                      }
                      if (it.kind === 'section') {
                        return (
                          <div key={`sec-${idx}`} className="menu-section-lbl" role="presentation">
                            {it.label}
                          </div>
                        )
                      }
                      return (
                        <button
                          key={it.id || `${m.key}-${idx}`}
                          id={it.id}
                          type="button"
                          role="menuitem"
                          disabled={it.disabled}
                          className="menu-item-btn"
                          onClick={() => runAndClose(it.onClick)}
                        >
                          <span className="menu-item-ico" aria-hidden="true">
                            {it.icon}
                          </span>
                          <span className="menu-item-body">
                            <span className="menu-item-top">
                              <span className="menu-item-lbl">{it.label}</span>
                              {it.shortcut && <kbd className="menu-kbd mono">{it.shortcut}</kbd>}
                            </span>
                            {it.desc && <span className="menu-item-desc">{it.desc}</span>}
                          </span>
                        </button>
                      )
                    })}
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
                  ? 'Ενεργό έργο — κλικ για διαχείριση αρχείων'
                  : 'Active uploaded plan — click to manage files'
                : isEl
                  ? 'Δείγμα έργου — κλικ για μεταφόρτωση κάτοψης'
                  : 'Sample demo — click to upload your own plan'
            }
          >
            <span className="menubar-doc-dot" aria-hidden="true" />
            <span className="menubar-doc-name">{activeProjectLabel}</span>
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
            <IconUser size={13} />
            <span>
              {session.user.display_name || session.user.email} ({dict.signOut})
            </span>
          </button>
        ) : (
          <button id="hdrAccountBtn" type="button" className="acct-pill" onClick={onOpenAuth}>
            <IconUser size={13} />
            <span>{dict.signInRegister}</span>
          </button>
        )}
      </div>
    </div>
  )
}
