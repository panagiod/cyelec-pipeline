import type { I18nDict } from '../i18n'
import type { AnchorTarget, CadLayerKey, CadTool } from '../types/cyelec'
import { RichTooltip } from './RichTooltip'

export interface SymbolPaletteItem {
  deviceType: string
  code: string
  labelEn: string
  labelEl: string
  group: 'lighting' | 'power' | 'safety_elv'
  swatchBg: string
  swatchBorder: string
  std: string
  descEn: string
  descEl: string
  impactEn: string
  impactEl: string
}

const SYMBOL_PALETTE: SymbolPaletteItem[] = [
  {
    deviceType: 'luminaire',
    code: '⊗',
    labelEn: 'LED Luminaire',
    labelEl: 'Φωτιστικό LED',
    group: 'lighting',
    swatchBg: '#fefce8',
    swatchBorder: '#92400e',
    std: 'EN 12464-1',
    descEn: 'Ceiling-mounted LED luminaire routed to the room lighting circuit.',
    descEl: 'Φωτιστικό οροφής LED συνδεδεμένο στο κύκλωμα φωτισμού του χώρου.',
    impactEn: 'Recalculates room lux, uniformity U0, and lighting BOQ count.',
    impactEl: 'Ενημερώνει τα Lux, ομοιομορφία U0 και ποσότητες BOQ.',
  },
  {
    deviceType: 'switch',
    code: '1G',
    labelEn: 'Light Switch',
    labelEl: 'Διακόπτης Φωτ.',
    group: 'lighting',
    swatchBg: '#dcfce7',
    swatchBorder: '#166534',
    std: '1200 mm AFFL',
    descEn: 'Wall-mounted lighting switch placed near the door latch side.',
    descEl: 'Επιτοίχιος διακόπτης φωτισμού δίπλα στην πλευρά ανοίγματος της θύρας.',
    impactEn: 'Draws switch-drop arc to nearest luminaire and adds to BOQ.',
    impactEl: 'Σχεδιάζει τόξο ελέγχου προς φωτιστικό και ενημερώνει BOQ.',
  },
  {
    deviceType: 'emergency_luminaire',
    code: 'EM',
    labelEn: 'Emergency EM (BS 5266)',
    labelEl: 'Φωτ. Ασφαλείας EM',
    group: 'lighting',
    swatchBg: '#dcfce7',
    swatchBorder: '#15803d',
    std: 'BS 5266-1',
    descEn: '3-hour self-contained emergency luminaire for escape routes & stairwells.',
    descEl: 'Αυτόνομο φωτιστικό ασφαλείας 3 ωρών για οδούς διαφυγής & κλιμακοστάσια.',
    impactEn: 'Adds dedicated unswitched test feed & SEC 03 BOQ line.',
    impactEl: 'Προσθέτει μόνιμη τροφοδοσία δοκιμής & γραμμή Ενότητας 03 BOQ.',
  },
  {
    deviceType: 'exit_sign',
    code: 'EXIT',
    labelEn: 'Exit Sign (BS 5266)',
    labelEl: 'Φωτ. Εξόδου EXIT',
    group: 'lighting',
    swatchBg: '#16a34a',
    swatchBorder: '#14532d',
    std: 'ISO 7010',
    descEn: 'Maintained illuminated emergency exit sign above final egress doors.',
    descEl: 'Φωτεινή σήμανση εξόδου κινδύνου συνεχούς λειτουργίας πάνω από θύρες.',
    impactEn: 'Included in emergency lighting schedule & BOQ.',
    impactEl: 'Εντάσσεται στο κύκλωμα φωτισμού ασφαλείας & BOQ.',
  },
  {
    deviceType: 'exterior_facade_light',
    code: 'EXT-L',
    labelEn: 'Exterior Facade Light IP65',
    labelEl: 'Εξωτ. Φωτιστικό Όψης IP65',
    group: 'lighting',
    swatchBg: '#fef9c3',
    swatchBorder: '#a16207',
    std: 'BS 7671 Sec 714',
    descEn: 'Weatherproof IP65 wall-mounted architectural facade/perimeter luminaire on astro/photocell timer.',
    descEl: 'Στεγανό εξωτερικό φωτιστικό όψης IP65 συνδεδεμένο σε αστρονομικό φωτοκύτταρο.',
    impactEn: 'Included in EN 12464-2 exterior lighting check & BOQ.',
    impactEl: 'Συμμετέχει στον έλεγχο EN 12464-2 & στην προμέτρηση BOQ.',
  },
  {
    deviceType: 'staircase_pushbutton',
    code: 'PB-T',
    labelEn: 'Staircase Timer Button',
    labelEl: 'Μπουτόν Κλιμακοστ. PB-T',
    group: 'lighting',
    swatchBg: '#e0f2fe',
    swatchBorder: '#0369a1',
    std: 'KT1 · 1200mm',
    descEn: 'Illuminated communal stairwell push-button connected to DIN staircase timer relay KT1.',
    descEl: 'Φωτιζόμενο μπουτόν κοινόχρηστου κλιμακοστασίου συνδεδεμένο στον χρονοδιακόπτη KT1.',
    impactEn: 'Routes to communal stairwell lighting circuit & updates BOQ.',
    impactEl: 'Συνδέεται στο κύκλωμα κλιμακοστασίου & ενημερώνει το BOQ.',
  },
  {
    deviceType: 'socket_twin',
    code: '13A',
    labelEn: 'Twin 13A Socket',
    labelEl: 'Διπλός Ρευμ. 13A',
    group: 'power',
    swatchBg: '#ccfbf1',
    swatchBorder: '#0f766e',
    std: 'BS 1363 · 300mm',
    descEn: 'Twin switched 13A BS 1363 socket outlet (300 mm AFFL; 1100 mm kitchen).',
    descEl: 'Διπλός ρευματοδότης 13A BS 1363 με διακόπτη (ύψος 300 mm ή 1100 mm κουζίνα).',
    impactEn: 'Must stay outside 3.0 m bath exclusion zone (EAC 17th Ed.).',
    impactEl: 'Απαγορεύεται εντός ζώνης 3.0 m από λουτρό/ντους (ΑΗΚ 17η Έκδ.).',
  },
  {
    deviceType: 'exterior_socket_ip65',
    code: 'EXT-S',
    labelEn: 'Exterior IP65 Socket',
    labelEl: 'Εξωτ. Ρευματοδ. IP65',
    group: 'power',
    swatchBg: '#dcfce7',
    swatchBorder: '#15803d',
    std: 'IP65 · 30mA RCBO',
    descEn: 'Weatherproof IP65 twin 13A exterior socket on dedicated 30 mA RCBO (BS 7671 Reg. 411.3.3).',
    descEl: 'Στεγανός εξωτερικός διπλός ρευματοδότης 13A IP65 σε ανεξάρτητο RCBO 30 mA.',
    impactEn: 'Routes to dedicated exterior IP65 socket radial & BOQ.',
    impactEl: 'Συνδέεται στο εξωτερικό ακτινικό κύκλωμα IP65 & στο BOQ.',
  },
  {
    deviceType: 'shaver_socket',
    code: 'SHV',
    labelEn: 'Shaver Socket (Zone 2)',
    labelEl: 'Ρευμ. Ξυρ. SHV',
    group: 'power',
    swatchBg: '#ccfbf1',
    swatchBorder: '#0f766e',
    std: 'BS EN 61558',
    descEn: 'SELV isolating-transformer shaver supply unit permitted in Bathroom Zone 2.',
    descEl: 'Ρευματοδότης ξυριστικής μηχανής με μετασχηματιστή απομόνωσης για Ζώνη 2.',
    impactEn: 'Compliant wet-room accessory beside vanity mirror.',
    impactEl: 'Συμβατό εξάρτημα λουτρού δίπλα στον καθρέφτη.',
  },
  {
    deviceType: 'split_ac',
    code: 'AC',
    labelEn: 'Split A/C 20A Isolator',
    labelEl: 'Κλιματιστικό A/C',
    group: 'power',
    swatchBg: '#ebf8ff',
    swatchBorder: '#2b6cb0',
    std: '20A DP · 2200mm',
    descEn: 'Dedicated 20A double-pole A/C isolator & radial circuit from distribution board.',
    descEl: 'Ανεξάρτητος διπολικός απομονωτής 20A & ακτινικό κύκλωμα κλιματιστικού.',
    impactEn: 'Updates board load demand, phase balance & SEC 05 BOQ.',
    impactEl: 'Ενημερώνει τη ζήτηση ισχύος, ισορροπία φάσεων & Ενότητα 05 BOQ.',
  },
  {
    deviceType: 'shutter_switch',
    code: 'SH',
    labelEn: 'Electric Shutter Switch',
    labelEl: 'Διακόπτης Ρολών',
    group: 'power',
    swatchBg: '#e0e7ff',
    swatchBorder: '#4338ca',
    std: '10A · 1200mm',
    descEn: 'Interlocked Up/Down switch for motorized window blinds or external shutters.',
    descEl: 'Διακόπτης ανόδου/καθόδου για ηλεκτρικά ρολά παραθύρων/μπαλκονόπορτας.',
    impactEn: 'Assigned to dedicated 10A shutter RCBO circuit.',
    impactEl: 'Συνδέεται στο ανεξάρτητο κύκλωμα 10A ηλεκτρικών ρολών.',
  },
  {
    deviceType: 'ev_wallbox',
    code: 'EV',
    labelEn: 'EV Charger Wallbox',
    labelEl: 'Φορτιστής EV',
    group: 'power',
    swatchBg: '#dcfce7',
    swatchBorder: '#15803d',
    std: 'BS 7671 Sec 722',
    descEn: 'Mode 3 EV charging point with dedicated Type A + 6 mA DC RDC-DD protection.',
    descEl: 'Σημείο φόρτισης EV Mode 3 με προστασία Τύπου A + 6 mA DC.',
    impactEn: 'Creates dedicated EV feeder cable, breaker & wallbox BOQ item.',
    impactEl: 'Δημιουργεί ανεξάρτητη παροχή EV, ασφάλεια & γραμμή BOQ.',
  },
  {
    deviceType: 'smoke_detector',
    code: 'SD',
    labelEn: 'Smoke Detector (BS 5839)',
    labelEl: 'Ανιχν. Καπνού SD',
    group: 'safety_elv',
    swatchBg: '#fee2e2',
    swatchBorder: '#dc2626',
    std: 'BS 5839-6',
    descEn: 'Ceiling optical smoke detector interlinked on Grade D1 life-safety loop.',
    descEl: 'Οπτικός ανιχνευτής καπνού οροφής σε διασυνδεδεμένο κύκλωμα Grade D1.',
    impactEn: 'Rendered on E-103 ELV/Fire sheet & counted in SEC 06 BOQ.',
    impactEl: 'Εμφανίζεται στο E-103 & προσμετράται στην Ενότητα 06 BOQ.',
  },
  {
    deviceType: 'heat_detector',
    code: 'HD',
    labelEn: 'Heat Detector (Kitchen)',
    labelEl: 'Ανιχν. Θερμ. HD',
    group: 'safety_elv',
    swatchBg: '#fee2e2',
    swatchBorder: '#dc2626',
    std: 'BS 5839-6',
    descEn: 'Fixed-temperature / rate-of-rise heat detector for kitchens & garages (no steam false trips).',
    descEl: 'Ανιχνευτής θερμότητας για κουζίνες/γκαράζ (αποφυγή ψευδών συναγερμών ατμού).',
    impactEn: 'Interlinked with smoke alarm loop on E-103.',
    impactEl: 'Διασυνδέεται με τους ανιχνευτές καπνού στο E-103.',
  },
  {
    deviceType: 'fire_call_point',
    code: 'MCP',
    labelEn: 'Fire Manual Call Point',
    labelEl: 'Κομβίο Πυρ. MCP',
    group: 'safety_elv',
    swatchBg: '#fee2e2',
    swatchBorder: '#b91c1c',
    std: 'BS 5839-1',
    descEn: 'Red break-glass manual fire alarm call point at 1400 mm AFFL by exit doors.',
    descEl: 'Κομβίο χειροκίνητης ενεργοποίησης πυρανίχνευσης (1400 mm) στις εξόδους.',
    impactEn: 'Included in E-103 Fire Safety layer & SEC 06 BOQ.',
    impactEl: 'Εντάσσεται στο E-103 Πυρανίχνευσης & Ενότητα 06 BOQ.',
  },
  {
    deviceType: 'data_rj45',
    code: 'RJ45',
    labelEn: '2×Cat6 Data Outlet',
    labelEl: 'Έξοδος Δικτύου RJ45',
    group: 'safety_elv',
    swatchBg: '#eff6ff',
    swatchBorder: '#2563eb',
    std: 'ISO 11801',
    descEn: 'Twin Cat6 UTP RJ45 structured cabling outlet home-run to the ELV patch rack.',
    descEl: 'Διπλή έξοδος δεδομένων Cat6 RJ45 με ακτινική καλωδίωση προς το rack.',
    impactEn: 'Adds Cat6 cable length & RJ45 outlet count to E-103 & BOQ.',
    impactEl: 'Προσθέτει μέτρα Cat6 & έξοδο RJ45 στο E-103 & BOQ.',
  },
  {
    deviceType: 'wifi_ap',
    code: 'AP',
    labelEn: 'Ceiling PoE Wi-Fi AP',
    labelEl: 'Wi-Fi AP Οροφής',
    group: 'safety_elv',
    swatchBg: '#e0f2fe',
    swatchBorder: '#0284c7',
    std: 'Cat6 PoE+',
    descEn: 'Ceiling-mounted PoE+ wireless access point fed via Cat6 from ELV cabinet.',
    descEl: 'Σημείο πρόσβασης Wi-Fi οροφής με τροφοδοσία PoE+ μέσω Cat6.',
    impactEn: 'Added to E-103 ELV plan & SEC 06 structured cabling BOQ.',
    impactEl: 'Προστίθεται στο E-103 Ασθενών & Ενότητα 06 BOQ.',
  },
]

const CAD_LAYER_ITEMS: Array<{
  key: CadLayerKey
  labelEn: string
  labelEl: string
  swatch: string
  descEn: string
  descEl: string
}> = [
  {
    key: 'walls',
    labelEn: 'Walls & Structure',
    labelEl: 'Τοιχοποιία',
    swatch: '#1e293b',
    descEn: 'Architectural exterior & interior load-bearing/partition walls.',
    descEl: 'Εξωτερικοί και εσωτερικοί τοίχοι της αρχιτεκτονικής κάτοψης.',
  },
  {
    key: 'openings',
    labelEn: 'Doors & Windows',
    labelEl: 'Θύρες & Παράθυρα',
    swatch: '#0284c7',
    descEn: 'Door swings, sliding patio doors, and window openings used for switch placement.',
    descEl: 'Ανοίγματα θυρών και παραθύρων που καθοδηγούν τη θέση διακοπτών.',
  },
  {
    key: 'rooms',
    labelEn: 'Room Fills',
    labelEl: 'Πολύγωνα Χώρων',
    swatch: '#cbd5e1',
    descEn: 'Subtle room area fills by architectural room type (living, wet, circulation).',
    descEl: 'Χρωματική επισήμανση των αναγνωρισμένων χώρων ανά χρήση.',
  },
  {
    key: 'furniture',
    labelEn: 'Fixtures & Furniture',
    labelEl: 'Είδη Υγιεινής',
    swatch: '#94a3b8',
    descEn: 'Sanitary ware, tubs/showers, kitchen counters & architectural context.',
    descEl: 'Είδη υγιεινής, ντουζιέρες, πάγκοι κουζίνας και σταθερός εξοπλισμός.',
  },
  {
    key: 'wet_zones',
    labelEn: 'Wet Zones (Sec 701)',
    labelEl: 'Ζώνες Λουτρού 701',
    swatch: '#dc2626',
    descEn: 'Red hatched Cyprus EAC 3.0 m (17th Ed.) or 2.5 m (18th Ed.) bathroom socket exclusion zones.',
    descEl: 'Ερυθρές ζώνες αποκλεισμού ρευματοδοτών 3.0 m (ΑΗΚ 17η) / 2.5 m (18η) σε λουτρά.',
  },
  {
    key: 'heatmap',
    labelEn: '2D Lux Heatmap',
    labelEl: 'Χάρτης Φωτισμού (Lux)',
    swatch: '#22c55e',
    descEn: 'Switches to E-101 Photometric 2D Lux Heatmap showing 50–500+ lx contours & scale.',
    descEl: 'Εμφανίζει τον φωτομετρικό χάρτη 2D Lux (50–500+ lx) και την κλίμακα φωτεινότητας.',
  },
  {
    key: 'conduits',
    labelEn: 'Conduits & Switch Arcs',
    labelEl: 'Γραμμές & Τόξα',
    swatch: '#0284c7',
    descEn: 'Routed home-run cable paths to DB and curved switch-to-luminaire control arcs.',
    descEl: 'Διαδρομές καλωδίων προς τον πίνακα και τόξα διακοπτών φωτισμού.',
  },
  {
    key: 'lighting',
    labelEn: 'Lighting & Switches',
    labelEl: 'Φωτισμός & Διακόπτες',
    swatch: '#b7791f',
    descEn: 'LED luminaires, mirror lights, emergency fittings, and wall switches.',
    descEl: 'Φωτιστικά LED, φωτιστικά ασφαλείας και διακόπτες φωτισμού.',
  },
  {
    key: 'power',
    labelEn: 'Power, HVAC & Boards',
    labelEl: 'Ισχύς, A/C & Πίνακες',
    swatch: '#0f766e',
    descEn: '13A sockets, kitchen FCUs, A/C isolators, EV wallbox, and distribution boards.',
    descEl: 'Ρευματοδότες 13A, συσκευές κουζίνας, κλιματιστικά, EV και πίνακες.',
  },
  {
    key: 'elv',
    labelEn: 'ELV, Data & Fire',
    labelEl: 'Ασθενή & Πυρανίχνευση',
    swatch: '#4f46e5',
    descEn: 'Cat6 RJ45 data outlets, Wi-Fi APs, TV, intercom, smoke/heat detectors & rack.',
    descEl: 'Έξοδοι Cat6, Wi-Fi APs, θυροτηλεόραση, ανιχνευτές καπνού/θερμότητας & rack.',
  },
  {
    key: 'labels',
    labelEn: 'Room & Circuit Labels',
    labelEl: 'Ετικέτες Χώρων/Κυκλ.',
    swatch: '#334155',
    descEn: 'Room names, m² areas, and circuit tags (L1, S1, AC1, etc.) on the drawing.',
    descEl: 'Ονόματα χώρων, εμβαδά m² και κωδικοί κυκλωμάτων πάνω στο σχέδιο.',
  },
  {
    key: 'legend',
    labelEn: 'Sheet Legend Sidebar',
    labelEl: 'Υπόμνημα Σχεδίου',
    swatch: '#64748b',
    descEn: 'Toggle the right-hand IEC 60617 symbol legend and title block on the sheet.',
    descEl: 'Εναλλαγή του δεξιού υπομνήματος συμβόλων IEC 60617 και του πινακιδίου.',
  },
]

interface LayersPalettePanelProps {
  dict: I18nDict
  uiLang: 'en' | 'el'
  hiddenLayers: Partial<Record<CadLayerKey, boolean>>
  heatmapSheetActive: boolean
  activeTool: CadTool
  placeDeviceType: string
  onToggleLayer: (key: CadLayerKey) => void
  onResetLayers: () => void
  onSelectPlaceSymbol: (deviceType: string) => void
  onStartRelocateAnchor: (anchor: AnchorTarget) => void
}

export function LayersPalettePanel({
  dict,
  uiLang,
  hiddenLayers,
  heatmapSheetActive,
  activeTool,
  placeDeviceType,
  onToggleLayer,
  onResetLayers,
  onSelectPlaceSymbol,
  onStartRelocateAnchor,
}: LayersPalettePanelProps) {
  const isEl = uiLang === 'el'
  const hiddenCount = Object.values(hiddenLayers).filter(Boolean).length

  const anchorItems: Array<{
    target: AnchorTarget
    label: string
    descEn: string
    descEl: string
    badge: string
  }> = [
    {
      target: 'db',
      label: dict.anchorDb,
      badge: 'DB1',
      descEn: 'Click anywhere on the floorplan to relocate the Main Distribution Board and auto-reroute every circuit.',
      descEl: 'Κάντε κλικ στην κάτοψη για μετακίνηση του κύριου πίνακα και αυτόματη επαναδρομολόγηση.',
    },
    {
      target: 'meter',
      label: dict.anchorMeter,
      badge: 'EAC-MC',
      descEn: 'Relocate the boundary EAC Meter Cabinet to recalculate incoming sub-main cable length & voltage drop.',
      descEl: 'Ορίστε τη θέση του ερμαρίου μετρητή ΑΗΚ για υπολογισμό παροχικού καλωδίου.',
    },
    {
      target: 'earth',
      label: dict.anchorEarth,
      badge: isEl ? 'ΓΕΙΩΣΗ TT' : 'TT EARTH',
      descEn: 'Relocate the TT Earth Inspection Pit & electrode on the floorplan and E-104 Site Plan.',
      descEl: 'Ορίστε τη θέση του φρεατίου γείωσης TT στην κάτοψη και στο E-104.',
    },
    {
      target: 'telecom',
      label: dict.anchorTelecom,
      badge: 'ELV 9U',
      descEn: 'Relocate the ELV / Structured Cabling patch cabinet to re-route Cat6 & fiber runs.',
      descEl: 'Ορίστε τη θέση του ερμαρίου ασθενών (rack) για τις οδεύσεις Cat6.',
    },
  ]

  return (
    <div className="cad-panel-stack" id="layersPalettePanel">
      <section className="tree-section">
        <div className="tree-sec-hdr">
          <span>{dict.layersHdr}</span>
          {hiddenCount > 0 && (
            <button
              type="button"
              className="btn btn-secondary btn-xs"
              onClick={onResetLayers}
            >
              {dict.layersResetAll}
            </button>
          )}
        </div>
        <div className="layer-list">
          {CAD_LAYER_ITEMS.map((item) => {
            const visible =
              item.key === 'heatmap'
                ? heatmapSheetActive && !hiddenLayers.heatmap
                : !hiddenLayers[item.key]
            return (
              <RichTooltip
                key={item.key}
                title={isEl ? item.labelEl : item.labelEn}
                badge={isEl ? 'ΕΠΙΠΕΔΟ CAD' : '0 ms LAYER'}
                description={isEl ? item.descEl : item.descEn}
                side="right"
              >
                <label className={`layer-row ${visible ? '' : 'is-hidden'}`}>
                  <input
                    type="checkbox"
                    data-layer-toggle={item.key}
                    checked={visible}
                    onChange={() => onToggleLayer(item.key)}
                  />
                  <span className="layer-swatch" style={{ background: item.swatch }} />
                  <span>{isEl ? item.labelEl : item.labelEn}</span>
                </label>
              </RichTooltip>
            )
          })}
        </div>
      </section>

      <section className="tree-section">
        <div className="tree-sec-hdr">
          <span>{dict.paletteHdr}</span>
        </div>
        <div className="palette-hint">{dict.paletteHint}</div>
        <div className="symbol-grid">
          {SYMBOL_PALETTE.map((sym) => {
            const isSelected = activeTool === 'place' && placeDeviceType === sym.deviceType
            return (
              <RichTooltip
                key={sym.deviceType}
                title={isEl ? sym.labelEl : sym.labelEn}
                badge={sym.std}
                description={isEl ? sym.descEl : sym.descEn}
                impact={isEl ? sym.impactEl : sym.impactEn}
                side="right"
              >
                <button
                  type="button"
                  className={`symbol-tile ${isSelected ? 'active' : ''}`}
                  data-palette-symbol={sym.deviceType}
                  onClick={() => onSelectPlaceSymbol(sym.deviceType)}
                >
                  <span
                    className="symbol-badge"
                    style={{
                      background: sym.swatchBg,
                      borderColor: sym.swatchBorder,
                      color: sym.swatchBg === '#16a34a' ? '#ffffff' : sym.swatchBorder,
                    }}
                  >
                    {sym.code}
                  </span>
                  <span className="symbol-name">
                    {isEl ? sym.labelEl : sym.labelEn}
                  </span>
                </button>
              </RichTooltip>
            )
          })}
        </div>
      </section>

      <section className="tree-section">
        <div className="tree-sec-hdr">
          <span>{isEl ? 'Μετακίνηση Κύριων Σημείων' : 'Relocate Key Anchors'}</span>
        </div>
        <div className="anchor-quick-grid">
          {anchorItems.map((anc) => (
            <RichTooltip
              key={anc.target}
              title={anc.label}
              badge={anc.badge}
              description={isEl ? anc.descEl : anc.descEn}
              side="right"
            >
              <button
                type="button"
                className="btn btn-secondary btn-xs"
                style={{ width: '100%' }}
                onClick={() => onStartRelocateAnchor(anc.target)}
              >
                ⊕ {anc.label}
              </button>
            </RichTooltip>
          ))}
        </div>
      </section>
    </div>
  )
}
