import { useMemo, useState } from 'react'
import {
  LAYER_PRESETS,
  SYMBOL_BY_TYPE,
  SYMBOL_PALETTE,
  type SymbolGroupKey,
} from '../data/symbolCatalog'
import type { I18nDict } from '../i18n'
import type { AnchorTarget, CadLayerKey, CadTool, CircuitResult } from '../types/cyelec'
import { IconAnchorPin, IconArrayGrid, IconSearch } from './CadIcons'
import { RichTooltip } from './RichTooltip'

export type { SymbolPaletteItem } from '../data/symbolCatalog'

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
    descEn:
      'Red hatched Cyprus EAC 3.0 m (17th Ed.) or 2.5 m (18th Ed.) bathroom socket exclusion zones.',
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

const GROUP_TABS: Array<{ key: 'all' | SymbolGroupKey; labelEn: string; labelEl: string }> = [
  { key: 'all', labelEn: 'All', labelEl: 'Όλα' },
  { key: 'lighting', labelEn: 'Light', labelEl: 'Φωτ.' },
  { key: 'power', labelEn: 'Power', labelEl: 'Ισχύς' },
  { key: 'hvac', labelEn: 'HVAC', labelEl: 'A/C' },
  { key: 'elv_fire', labelEn: 'ELV', labelEl: 'Ασθ.' },
]

interface LayersPalettePanelProps {
  dict: I18nDict
  uiLang: 'en' | 'el'
  hiddenLayers: Partial<Record<CadLayerKey, boolean>>
  heatmapSheetActive: boolean
  activeTool: CadTool
  placeDeviceType: string
  placeCircuitId?: string
  placeHeightMm?: string
  circuits?: CircuitResult[]
  onToggleLayer: (key: CadLayerKey) => void
  onApplyLayerPreset?: (hidden: Partial<Record<CadLayerKey, boolean>>) => void
  onResetLayers: () => void
  onSelectPlaceSymbol: (deviceType: string) => void
  onStartArrayWithSymbol?: (deviceType: string) => void
  onPlaceCircuitChange?: (circuitId: string) => void
  onPlaceHeightChange?: (heightMm: string) => void
  onStartRelocateAnchor: (anchor: AnchorTarget) => void
}

export function LayersPalettePanel({
  dict,
  uiLang,
  hiddenLayers,
  heatmapSheetActive,
  activeTool,
  placeDeviceType,
  placeCircuitId = '',
  placeHeightMm = '',
  circuits = [],
  onToggleLayer,
  onApplyLayerPreset,
  onResetLayers,
  onSelectPlaceSymbol,
  onStartArrayWithSymbol,
  onPlaceCircuitChange,
  onPlaceHeightChange,
  onStartRelocateAnchor,
}: LayersPalettePanelProps) {
  const isEl = uiLang === 'el'
  const [symQuery, setSymQuery] = useState('')
  const [symGroup, setSymGroup] = useState<'all' | SymbolGroupKey>('all')
  const hiddenCount = Object.values(hiddenLayers).filter(Boolean).length

  const filteredSymbols = useMemo(() => {
    const q = symQuery.trim().toLowerCase()
    return SYMBOL_PALETTE.filter((s) => {
      if (symGroup !== 'all' && s.group !== symGroup) return false
      if (!q) return true
      return (
        s.labelEn.toLowerCase().includes(q) ||
        s.labelEl.toLowerCase().includes(q) ||
        s.code.toLowerCase().includes(q) ||
        s.deviceType.toLowerCase().includes(q) ||
        s.std.toLowerCase().includes(q)
      )
    })
  }, [symGroup, symQuery])

  const activeMeta = SYMBOL_BY_TYPE[placeDeviceType]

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
      descEn:
        'Click anywhere on the floorplan to relocate the Main Distribution Board and auto-reroute every circuit.',
      descEl:
        'Κάντε κλικ στην κάτοψη για μετακίνηση του κύριου πίνακα και αυτόματη επαναδρομολόγηση.',
    },
    {
      target: 'meter',
      label: dict.anchorMeter,
      badge: 'EAC-MC',
      descEn:
        'Relocate the boundary EAC Meter Cabinet to recalculate incoming sub-main cable length & voltage drop.',
      descEl: 'Ορίστε τη θέση του ερμαρίου μετρητή ΑΗΚ για υπολογισμό παροχικού καλωδίου.',
    },
    {
      target: 'earth',
      label: dict.anchorEarth,
      badge: isEl ? 'ΓΕΙΩΣΗ TT' : 'TT EARTH',
      descEn:
        'Relocate the TT Earth Inspection Pit & electrode on the floorplan and E-104 Site Plan.',
      descEl: 'Ορίστε τη θέση του φρεατίου γείωσης TT στην κάτοψη και στο E-104.',
    },
    {
      target: 'telecom',
      label: dict.anchorTelecom,
      badge: 'ELV 9U',
      descEn:
        'Relocate the ELV / Structured Cabling patch cabinet to re-route Cat6 & fiber runs.',
      descEl: 'Ορίστε τη θέση του ερμαρίου ασθενών (rack) για τις οδεύσεις Cat6.',
    },
  ]

  return (
    <div className="cad-panel-stack" id="layersPalettePanel">
      <section className="tree-section">
        <div className="tree-sec-hdr">
          <span>
            {dict.paletteHdr} ({SYMBOL_PALETTE.length})
          </span>
          {onStartArrayWithSymbol && (
            <button
              type="button"
              className={`btn btn-xs ${activeTool === 'array' ? 'btn-accent' : 'btn-secondary'}`}
              onClick={() => onStartArrayWithSymbol(placeDeviceType)}
              title={
                isEl
                  ? 'Τοποθέτηση σειράς ή πλέγματος συμβόλων (G)'
                  : 'Stamp evenly spaced row or grid array (G)'
              }
            >
              <IconArrayGrid size={11} /> {isEl ? 'Σειρά' : 'Array'}
            </button>
          )}
        </div>

        <div className="cad-sym-search-wrap">
          <IconSearch size={11} className="cad-sym-search-ico" />
          <input
            id="symbolPaletteSearch"
            type="search"
            className="cad-sym-search"
            value={symQuery}
            onChange={(e) => setSymQuery(e.target.value)}
            placeholder={
              isEl ? 'Αναζήτηση συμβόλου (π.χ. 13A, AC, PIR)…' : 'Filter symbols (13A, AC, PIR, CCTV)…'
            }
            aria-label={isEl ? 'Αναζήτηση συμβόλων IEC' : 'Filter IEC symbols'}
          />
        </div>

        <div className="cad-sym-tabs" role="tablist">
          {GROUP_TABS.map((t) => (
            <button
              key={t.key}
              type="button"
              role="tab"
              aria-selected={symGroup === t.key}
              className={`cad-sym-tab ${symGroup === t.key ? 'active' : ''}`}
              onClick={() => setSymGroup(t.key)}
            >
              {isEl ? t.labelEl : t.labelEn}
            </button>
          ))}
        </div>

        {(onPlaceCircuitChange || onPlaceHeightChange) && (
          <div className="cad-place-defaults">
            {onPlaceCircuitChange && (
              <label className="cad-pd-field">
                <span>{isEl ? 'Κύκλωμα' : 'Circuit'}</span>
                <select
                  id="placeDefaultCircuitSel"
                  className="select cad-pd-ctrl"
                  value={placeCircuitId}
                  onChange={(e) => onPlaceCircuitChange(e.target.value)}
                >
                  <option value="">{isEl ? 'Αυτόματο' : 'Auto-route'}</option>
                  {circuits.map((c) => {
                    const cid = c.spec.circuit_id
                    const tag = c.cyprus_tag || cid
                    return (
                      <option key={cid} value={cid}>
                        {c.spec.board_id ? `${tag} · ${c.spec.board_id}` : tag}
                      </option>
                    )
                  })}
                </select>
              </label>
            )}
            {onPlaceHeightChange && (
              <label className="cad-pd-field cad-pd-h">
                <span>AFFL (mm)</span>
                <input
                  id="placeDefaultHeightInput"
                  type="number"
                  min={0}
                  max={6000}
                  step={50}
                  className="input cad-pd-ctrl mono"
                  value={placeHeightMm}
                  placeholder={activeMeta ? String(activeMeta.defaultHeightMm) : '1200'}
                  onChange={(e) => onPlaceHeightChange(e.target.value)}
                />
              </label>
            )}
          </div>
        )}

        <div className="palette-hint">{dict.paletteHint}</div>
        <div className="symbol-grid cad-symbol-scroll">
          {filteredSymbols.map((sym) => {
            const isSelected =
              (activeTool === 'place' || activeTool === 'array') &&
              placeDeviceType === sym.deviceType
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
                  <span className="symbol-name">{isEl ? sym.labelEl : sym.labelEn}</span>
                </button>
              </RichTooltip>
            )
          })}
          {filteredSymbols.length === 0 && (
            <div className="cad-sym-empty">
              {isEl ? 'Δεν βρέθηκαν σύμβολα.' : 'No matching symbols.'}
            </div>
          )}
        </div>
      </section>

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
        {onApplyLayerPreset && (
          <div className="cad-layer-presets" role="group" aria-label="Layer presets">
            {LAYER_PRESETS.map((preset) => (
              <button
                key={preset.id}
                type="button"
                className="cad-preset-chip"
                data-layer-preset={preset.id}
                onClick={() => onApplyLayerPreset(preset.hidden)}
              >
                {isEl ? preset.labelEl : preset.labelEn}
              </button>
            ))}
          </div>
        )}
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
                style={{ width: '100%', justifyContent: 'flex-start', gap: '5px' }}
                onClick={() => onStartRelocateAnchor(anc.target)}
              >
                <IconAnchorPin size={11} /> {anc.label}
              </button>
            </RichTooltip>
          ))}
        </div>
      </section>
    </div>
  )
}
