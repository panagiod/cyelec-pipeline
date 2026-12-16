import type { ReactNode } from 'react'
import { useState } from 'react'
import type { CadDrawerMode, WorkbenchTabId } from '../types/cyelec'
import {
  IconBoq,
  IconChevronDown,
  IconChevronRight,
  IconCircuitTable,
  IconDinBoard,
  IconDockCollapse,
  IconDockExpand,
  IconExportZip,
  IconFloorplan,
  IconFolderPlan,
  IconFormStamp,
  IconHelpCircle,
  IconLayers,
  IconModelTree,
  IconShieldCheck,
  IconSld,
  IconStandardsBook,
  IconSupply,
  IconSystems,
} from './CadIcons'
import { RichTooltip } from './RichTooltip'

interface NavItemDef {
  id: string
  tab: WorkbenchTabId
  drawer?: CadDrawerMode
  icon: ReactNode
  labelEn: string
  labelEl: string
  hintEn: string
  hintEl: string
  tipTitleEn: string
  tipTitleEl: string
  tipDescEn: string
  tipDescEl: string
  tipBadge?: string
  badgeText?: string
  badgeTone?: 'info' | 'warn' | 'err' | 'ok'
}

interface NavGroupDef {
  key: string
  titleEn: string
  titleEl: string
  items: NavItemDef[]
}

interface AppNavSidebarProps {
  uiLang: 'en' | 'el'
  collapsed: boolean
  activeTab: WorkbenchTabId
  cadDrawer: CadDrawerMode
  layersDockActive?: boolean
  layerCount?: number
  roomCount: number
  circuitCount: number
  blockers: number
  warnings: number
  hasUploadedFile: boolean
  onNavigate: (tab: WorkbenchTabId, drawer?: CadDrawerMode) => void
  onToggleLayersDock?: () => void
  onToggleCollapse: () => void
}

export function AppNavSidebar({
  uiLang,
  collapsed,
  activeTab,
  cadDrawer,
  layersDockActive = false,
  layerCount = 0,
  roomCount,
  circuitCount,
  blockers,
  warnings,
  hasUploadedFile,
  onNavigate,
  onToggleLayersDock,
  onToggleCollapse,
}: AppNavSidebarProps) {
  const isEl = uiLang === 'el'
  const [closedGroups, setClosedGroups] = useState<Record<string, boolean>>({})
  const [hoverHint, setHoverHint] = useState<string | null>(null)

  const toggleGroup = (key: string) => {
    setClosedGroups((prev) => ({ ...prev, [key]: !prev[key] }))
  }

  const groups: NavGroupDef[] = [
    {
      key: 'project',
      titleEn: 'Project',
      titleEl: 'Έργο',
      items: [
        {
          id: 'nav_setup',
          tab: 'setup',
          icon: <IconFolderPlan size={14} />,
          labelEn: 'Files & Plans',
          labelEl: 'Αρχεία & Κατόψεις',
          hintEn: 'Upload .dwg, .dxf, .ifc or .pdf',
          hintEl: 'Εισαγωγή .dwg, .dxf, .ifc ή .pdf',
          tipTitleEn: 'Files & Architectural Plans',
          tipTitleEl: 'Αρχεία & Κατόψεις',
          tipDescEn: 'Upload AutoCAD (.dwg/.dxf), Revit BIM (.ifc), vector/scanned PDF, or load a Cyprus sample.',
          tipDescEl: 'Ανεβάστε .dwg/.dxf, .ifc, διανυσματικό ή σαρωμένο PDF (OCR), ή επιλέξτε δείγμα.',
          tipBadge: 'DWG · IFC · PDF',
          badgeText: hasUploadedFile ? 'CAD' : undefined,
          badgeTone: 'ok',
        },
        {
          id: 'nav_supply',
          tab: 'supply',
          icon: <IconSupply size={14} />,
          labelEn: 'Supply & Standards',
          labelEl: 'Παροχή & Κανονισμοί',
          hintEn: 'EAC profile, earthing, PV & Cg',
          hintEl: 'Προφίλ ΑΗΚ, γείωση, Φ/Β & Cg',
          tipTitleEn: 'Supply & Standards',
          tipTitleEl: 'Παροχή & Κανονισμοί',
          tipDescEn: 'Set Cyprus EAC 17th / BS 7671 18th profile, TT/TN-S earthing, PV kVA, paper scale & tagging.',
          tipDescEl: 'Ρύθμιση προφίλ ΑΗΚ / BS 7671, γείωσης TT/TN-S, Φ/Β kVA, κλίμακας & σήμανσης.',
          tipBadge: 'BS 7671',
        },
        {
          id: 'nav_systems',
          tab: 'systems',
          icon: <IconSystems size={14} />,
          labelEn: 'Building Systems',
          labelEl: 'Συστήματα Κτιρίου',
          hintEn: 'Boards, HVAC, EV, BESS & KNX',
          hintEl: 'Πίνακες, HVAC, EV, BESS & KNX',
          tipTitleEn: 'Building Systems & Boards',
          tipTitleEl: 'Συστήματα Κτιρίου',
          tipDescEn: 'Configure RCBO vs RCCB+MCB boards, Split/VRV/Heat Pump HVAC, EV charger, BESS, KNX & fire.',
          tipDescEl: 'Επιλογή RCBO/MCB, κλιματισμού Split/VRV/Αντλίας, φορτιστή EV, BESS, KNX & πυρανίχνευσης.',
          tipBadge: 'MEP',
        },
      ],
    },
    {
      key: 'views',
      titleEn: 'Views & Plans',
      titleEl: 'Σχέδια CAD',
      items: [
        {
          id: 'nav_floorplan',
          tab: 'drawings',
          drawer: 'none',
          icon: <IconFloorplan size={14} />,
          labelEn: 'Floorplans',
          labelEl: 'Κατόψεις',
          hintEn: 'E-100 to E-106 interactive sheets',
          hintEl: 'Διαδραστικές κατόψεις E-100..E-106',
          tipTitleEn: 'Electrical Floorplans',
          tipTitleEl: 'Ηλεκτρολογικές Κατόψεις',
          tipDescEn: 'Inspect E-100 Combined, E-101 Lighting/Lux, E-102 Power, E-103 ELV, E-105 Pair & E-106 Roof.',
          tipDescEl: 'Προβολή E-100, E-101 Φωτισμού/Lux, E-102 Ισχύος, E-103 Ασθενών, E-105 & E-106 Δώματος.',
          tipBadge: 'E-100..106',
        },
        {
          id: 'railBtn_layers',
          tab: 'drawings',
          icon: <IconLayers size={14} />,
          labelEn: 'CAD Layers',
          labelEl: 'Επίπεδα CAD',
          hintEn: 'Side layer panel (ISO 13567)',
          hintEl: 'Πλαϊνό πάνελ επιπέδων (ISO 13567)',
          tipTitleEn: 'CAD Layers Side Panel',
          tipTitleEl: 'Πλαϊνό Πάνελ Επιπέδων CAD',
          tipDescEn: 'Toggle the docked right-hand Layers panel (show/hide, lock, isolate, opacity, colors & custom layers).',
          tipDescEl: 'Εμφάνιση/απόκρυψη πλαϊνού πάνελ επιπέδων (ορατότητα, κλείδωμα, απομόνωση, διαφάνεια, προσαρμοσμένα επίπεδα).',
          tipBadge: 'ISO 13567',
          badgeText: layerCount > 0 ? `${layerCount}` : undefined,
          badgeTone: 'info',
        },
        {
          id: 'railBtn_tree',
          tab: 'drawings',
          drawer: 'tree',
          icon: <IconModelTree size={14} />,
          labelEn: 'Model Tree',
          labelEl: 'Δέντρο Χώρων',
          hintEn: 'Browse floors, rooms & circuits',
          hintEl: 'Όροφοι, χώροι & κυκλώματα',
          tipTitleEn: 'Model Tree',
          tipTitleEl: 'Δέντρο Χώρων & Κυκλωμάτων',
          tipDescEn: 'Open the searchable Floor → Room & Board → Circuit browser beside the active plan.',
          tipDescEl: 'Ιεραρχική αναζήτηση ορόφων, χώρων, πινάκων και κυκλωμάτων δίπλα στην κάτοψη.',
          badgeText: roomCount > 0 ? `${roomCount}` : undefined,
          badgeTone: 'info',
        },
        {
          id: 'railBtn_cad',
          tab: 'drawings',
          drawer: 'cad',
          icon: <IconSystems size={14} />,
          labelEn: 'IEC Symbols',
          labelEl: 'Σύμβολα IEC',
          hintEn: 'Stamp 42 IEC 60617 symbols & anchors',
          hintEl: '42 σύμβολα IEC 60617 & κύρια σημεία',
          tipTitleEn: 'IEC 60617 Symbols & Anchors',
          tipTitleEl: 'Σύμβολα IEC 60617 & Κύρια Σημεία',
          tipDescEn: 'Search and place 42 IEC 60617 electrical symbols, arrays, and relocate building anchors.',
          tipDescEl: 'Αναζήτηση και τοποθέτηση 42 ηλεκτρολογικών συμβόλων IEC 60617 και κύριων σημείων.',
          tipBadge: 'IEC 60617',
        },
      ],
    },
    {
      key: 'engineering',
      titleEn: 'Engineering',
      titleEl: 'Υπολογισμοί',
      items: [
        {
          id: 'nav_circuits',
          tab: 'circuits',
          icon: <IconCircuitTable size={14} />,
          labelEn: 'Circuits',
          labelEl: 'Κυκλώματα',
          hintEn: 'Phase balance, cables, ΔV% & Zs',
          hintEl: 'Ισορροπία φάσεων, καλώδια & ΔV%',
          tipTitleEn: 'Circuit Schedule',
          tipTitleEl: 'Πίνακας Κυκλωμάτων',
          tipDescEn: 'Verify 3-phase balance, EN 12464-1 room Lux, breakers, cable sizes, Iz, ΔV% and Zs.',
          tipDescEl: 'Έλεγχος τριφασικής ισορροπίας, φωτοτεχνίας, ασφαλειών, διατομών, ΔV% & Zs.',
          badgeText: circuitCount > 0 ? `${circuitCount}` : undefined,
          badgeTone: 'info',
        },
        {
          id: 'nav_sld',
          tab: 'sld',
          icon: <IconSld size={14} />,
          labelEn: 'Single-Line (E-201)',
          labelEl: 'Μονογραμμικό',
          hintEn: 'Master & per-board schematics',
          hintEl: 'Γενικό & ανά πίνακα E-201',
          tipTitleEn: 'Single-Line Diagram (E-201)',
          tipTitleEl: 'Μονογραμμικό Διάγραμμα (E-201)',
          tipDescEn: 'Interactive schematic from EAC incoming supply through SPD & RCD/RCBOs to final circuits.',
          tipDescEl: 'Διαδραστικό μονογραμμικό από την παροχή ΑΗΚ έως όλα τα τελικά κυκλώματα.',
          tipBadge: 'E-201',
        },
        {
          id: 'nav_boards',
          tab: 'boards',
          icon: <IconDinBoard size={14} />,
          labelEn: 'Boards & Riser',
          labelEl: 'Πίνακες & Στήλη',
          hintEn: 'DIN elevations, riser & curves',
          hintEl: 'Όψεις DIN, στήλη & καμπύλες I-t',
          tipTitleEn: 'Boards, Riser & Details',
          tipTitleEl: 'Πίνακες, Στήλη & Λεπτομέρειες',
          tipDescEn: 'Switch between E-204 DIN-rail boards, E-202 Riser, E-203 Selectivity & E-301 Details.',
          tipDescEl: 'Εναλλαγή μεταξύ E-204 όψεων DIN, E-202 στήλης, E-203 επιλεκτικότητας & E-301.',
          tipBadge: 'E-202..301',
        },
        {
          id: 'nav_flags',
          tab: 'flags',
          icon: <IconShieldCheck size={14} />,
          labelEn: 'ETEK Audit',
          labelEl: 'Έλεγχος ΕΤΕΚ',
          hintEn: 'Blockers, warnings & checks',
          hintEl: 'Κωλύματα & προειδοποιήσεις',
          tipTitleEn: 'ETEK Compliance Audit',
          tipTitleEl: 'Έλεγχος Συμμόρφωσης ΕΤΕΚ',
          tipDescEn: 'Review every BS 7671, IEC 62305 and Cyprus EAC blocker, warning and audit note.',
          tipDescEl: 'Επιθεώρηση όλων των σφαλμάτων, προειδοποιήσεων & σημειώσεων BS 7671 / ΑΗΚ.',
          badgeText: isEl ? `${blockers}Κ/${warnings}Π` : `${blockers}B/${warnings}W`,
          badgeTone: blockers > 0 ? 'err' : warnings > 0 ? 'warn' : 'ok',
        },
      ],
    },
    {
      key: 'output',
      titleEn: 'Output',
      titleEl: 'Παραδοτέα',
      items: [
        {
          id: 'nav_boq',
          tab: 'boq',
          icon: <IconBoq size={14} />,
          labelEn: 'Bill of Quantities',
          labelEl: 'Προμέτρηση BOQ',
          hintEn: 'EUR rates, VAT & blank tender',
          hintEl: 'Τιμές EUR, ΦΠΑ & προσφορές',
          tipTitleEn: 'Bill of Quantities',
          tipTitleEl: 'Προμέτρηση BOQ',
          tipDescEn: 'Cyprus EUR quantities (SEC 01–10) with itemized/per-point pricing, VAT & blank tender mode.',
          tipDescEl: 'Αναλυτική προμέτρηση σε 10 ενότητες με ΦΠΑ 19%/5%/0% ή κενές τιμές προσφοράς.',
          tipBadge: 'EUR',
        },
        {
          id: 'nav_eac_form',
          tab: 'eac_form',
          icon: <IconFormStamp size={14} />,
          labelEn: 'EAC Form',
          labelEl: 'Έντυπο ΑΗΚ',
          hintEn: 'HMY 58.18-1 & firm title block',
          hintEl: 'Η.Μ.Υ. 58.18-1 & σφραγίδα ΕΤΕΚ',
          tipTitleEn: 'EAC Form & Branding',
          tipTitleEl: 'Έντυπο ΑΗΚ & Σφραγίδα',
          tipDescEn: 'Fill premises details, supply feed, Part 6 measurements & ETEK firm title block.',
          tipDescEl: 'Στοιχεία ακινήτου, τύπος παροχής, μετρήσεις ελέγχου & σφραγίδα μελετητή ΕΤΕΚ.',
          tipBadge: '58.18-1',
        },
        {
          id: 'nav_export',
          tab: 'export',
          icon: <IconExportZip size={14} />,
          labelEn: 'Export & History',
          labelEl: 'Εξαγωγή & Εκδόσεις',
          hintEn: 'Print scale, ZIP pack & cloud',
          hintEl: 'Κλίμακα, ZIP & αναθεωρήσεις',
          tipTitleEn: 'Export & Cloud Revisions',
          tipTitleEl: 'Εξαγωγή & Αναθεωρήσεις',
          tipDescEn: 'Lock paper size/scale, download the complete submission ZIP, or manage cloud revisions.',
          tipDescEl: 'Ρύθμιση εκτύπωσης, λήψη πλήρους φακέλου ZIP και διαχείριση εκδόσεων cloud.',
          tipBadge: 'ZIP',
        },
      ],
    },
    {
      key: 'reference',
      titleEn: 'Reference',
      titleEl: 'Αναφορά',
      items: [
        {
          id: 'railBtn_kb',
          tab: 'knowledge',
          icon: <IconStandardsBook size={14} />,
          labelEn: 'Standards DB',
          labelEl: 'Κανονισμοί',
          hintEn: 'Search 12 cited standards',
          hintEl: 'Αναζήτηση σε 12 πρότυπα',
          tipTitleEn: 'Standards Knowledge DB',
          tipTitleEl: 'Βάση Κανονισμών',
          tipDescEn: 'Full-text search across BS 7671, EN 12464-1, DIN 18015, BS 5266 & BS 5839.',
          tipDescEl: 'Άμεση αναζήτηση σε BS 7671, EN 12464-1, DIN 18015, BS 5266 & BS 5839.',
          tipBadge: 'KDB',
        },
        {
          id: 'nav_guide',
          tab: 'guide',
          icon: <IconHelpCircle size={14} />,
          labelEn: 'Guide',
          labelEl: 'Οδηγός',
          hintEn: 'Cyprus EAC & DXF reference',
          hintEl: 'Κανόνες ΑΗΚ & ονοματολογία DXF',
          tipTitleEn: 'Engineering Guide',
          tipTitleEl: 'Οδηγός Μελέτης',
          tipDescEn: 'Reference for voltage drop limits, TT earthing, DXF layers & Cyprus EAC rules.',
          tipDescEl: 'Όρια πτώσης τάσης, γείωση TT, επίπεδα DXF & κανονισμοί υποβολής ΑΗΚ.',
        },
      ],
    },
  ]

  const isItemActive = (it: NavItemDef): boolean => {
    if (it.id === 'railBtn_layers') {
      return activeTab === 'drawings' && layersDockActive
    }
    if (it.tab === 'drawings' && it.drawer) {
      return activeTab === 'drawings' && cadDrawer === it.drawer
    }
    if (it.tab === 'drawings') {
      return (activeTab === 'drawings' && cadDrawer === 'none') || activeTab === 'site'
    }
    if (it.tab === 'boards') {
      return (
        activeTab === 'boards' ||
        activeTab === 'riser' ||
        activeTab === 'selectivity' ||
        activeTab === 'details'
      )
    }
    if (it.tab === 'export') {
      return activeTab === 'export' || activeTab === 'workspace'
    }
    return activeTab === it.tab
  }

  return (
    <aside
      className={`app-nav-sidebar ${collapsed ? 'is-collapsed' : ''}`}
      aria-label={isEl ? 'Περιηγητής Έργου' : 'Project Browser'}
    >
      <div className="nav-browser-hdr">
        {!collapsed && (
          <span className="nav-browser-title">
            {isEl ? 'Περιηγητής Έργου' : 'Project Browser'}
          </span>
        )}
        <button
          id="btnCollapseNav"
          type="button"
          className="nav-collapse-btn"
          onClick={onToggleCollapse}
          aria-label={
            collapsed
              ? isEl
                ? 'Ανάπτυξη περιηγητή'
                : 'Expand project browser'
              : isEl
                ? 'Σύμπτυξη περιηγητή'
                : 'Collapse project browser'
          }
          title={
            collapsed
              ? isEl
                ? 'Ανάπτυξη μενού'
                : 'Expand Project Browser'
              : isEl
                ? 'Σύμπτυξη μενού'
                : 'Collapse Project Browser'
          }
        >
          {collapsed ? <IconDockExpand size={14} /> : <IconDockCollapse size={14} />}
        </button>
      </div>

      <div className="nav-sidebar-scroll" onMouseLeave={() => setHoverHint(null)}>
        {groups.map((grp) => {
          const isClosed = !collapsed && Boolean(closedGroups[grp.key])
          return (
            <div key={grp.key} className={`nav-group ${isClosed ? 'is-closed' : ''}`}>
              {!collapsed ? (
                <button
                  type="button"
                  className="nav-group-hdr"
                  aria-expanded={!isClosed}
                  onClick={() => toggleGroup(grp.key)}
                >
                  <span className="nav-group-chev" aria-hidden="true">
                    {isClosed ? <IconChevronRight size={11} /> : <IconChevronDown size={11} />}
                  </span>
                  <span>{isEl ? grp.titleEl : grp.titleEn}</span>
                </button>
              ) : (
                <div className="nav-group-rail-sep" role="separator" />
              )}

              {!isClosed && (
                <div className="nav-group-list">
                  {grp.items.map((it) => {
                    const active = isItemActive(it)
                    return (
                      <RichTooltip
                        key={it.id}
                        title={isEl ? it.tipTitleEl : it.tipTitleEn}
                        description={isEl ? it.tipDescEl : it.tipDescEn}
                        badge={it.tipBadge}
                        side="right"
                      >
                        <button
                          id={it.id}
                          type="button"
                          className={`nav-item-btn ${active ? 'active' : ''}`}
                          aria-current={active ? 'page' : undefined}
                          onMouseEnter={() => setHoverHint(isEl ? it.hintEl : it.hintEn)}
                          onFocus={() => setHoverHint(isEl ? it.hintEl : it.hintEn)}
                          onClick={() => {
                            if (it.id === 'railBtn_layers' && onToggleLayersDock) {
                              onToggleLayersDock()
                            } else {
                              onNavigate(it.tab, it.drawer)
                            }
                          }}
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
                                <span
                                  className={`nav-pill nav-pill-${it.badgeTone ?? 'info'} mono`}
                                >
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
              )}
            </div>
          )
        })}
      </div>

      {!collapsed && (
        <div className="nav-sidebar-footer" aria-live="polite">
          <span className="nav-browser-hint">
            {hoverHint || (isEl ? 'Περάστε για περιγραφή' : 'Hover item for details')}
          </span>
        </div>
      )}
    </aside>
  )
}
