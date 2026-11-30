import type { I18nDict } from '../i18n'
import type { AnchorTarget, CadLayerKey, CadTool } from '../types/cyelec'

export interface SymbolPaletteItem {
  deviceType: string
  code: string
  labelEn: string
  labelEl: string
  group: 'lighting' | 'power' | 'safety_elv'
  swatchBg: string
  swatchBorder: string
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
  },
  {
    deviceType: 'switch',
    code: '1G',
    labelEn: 'Light Switch',
    labelEl: 'Διακόπτης Φωτ.',
    group: 'lighting',
    swatchBg: '#dcfce7',
    swatchBorder: '#166534',
  },
  {
    deviceType: 'emergency_luminaire',
    code: 'EM',
    labelEn: 'Emergency EM (BS 5266)',
    labelEl: 'Φωτ. Ασφαλείας EM',
    group: 'lighting',
    swatchBg: '#dcfce7',
    swatchBorder: '#15803d',
  },
  {
    deviceType: 'exit_sign',
    code: 'EXIT',
    labelEn: 'Exit Sign (BS 5266)',
    labelEl: 'Φωτ. Εξόδου EXIT',
    group: 'lighting',
    swatchBg: '#16a34a',
    swatchBorder: '#14532d',
  },
  {
    deviceType: 'socket_twin',
    code: '13A',
    labelEn: 'Twin 13A Socket',
    labelEl: 'Διπλός Ρευμ. 13A',
    group: 'power',
    swatchBg: '#ccfbf1',
    swatchBorder: '#0f766e',
  },
  {
    deviceType: 'shaver_socket',
    code: 'SHV',
    labelEn: 'Shaver Socket (Zone 2)',
    labelEl: 'Ρευμ. Ξυρ. SHV',
    group: 'power',
    swatchBg: '#ccfbf1',
    swatchBorder: '#0f766e',
  },
  {
    deviceType: 'split_ac',
    code: 'AC',
    labelEn: 'Split A/C 20A Isolator',
    labelEl: 'Κλιματιστικό A/C',
    group: 'power',
    swatchBg: '#ebf8ff',
    swatchBorder: '#2b6cb0',
  },
  {
    deviceType: 'shutter_switch',
    code: 'SH',
    labelEn: 'Electric Shutter Switch',
    labelEl: 'Διακόπτης Ρολών',
    group: 'power',
    swatchBg: '#e0e7ff',
    swatchBorder: '#4338ca',
  },
  {
    deviceType: 'ev_wallbox',
    code: 'EV',
    labelEn: 'EV Charger Wallbox',
    labelEl: 'Φορτιστής EV',
    group: 'power',
    swatchBg: '#dcfce7',
    swatchBorder: '#15803d',
  },
  {
    deviceType: 'smoke_detector',
    code: 'SD',
    labelEn: 'Smoke Detector (BS 5839)',
    labelEl: 'Ανιχν. Καπνού SD',
    group: 'safety_elv',
    swatchBg: '#fee2e2',
    swatchBorder: '#dc2626',
  },
  {
    deviceType: 'heat_detector',
    code: 'HD',
    labelEn: 'Heat Detector (Kitchen)',
    labelEl: 'Ανιχν. Θερμ. HD',
    group: 'safety_elv',
    swatchBg: '#fee2e2',
    swatchBorder: '#dc2626',
  },
  {
    deviceType: 'fire_call_point',
    code: 'MCP',
    labelEn: 'Fire Manual Call Point',
    labelEl: 'Κομβίο Πυρ. MCP',
    group: 'safety_elv',
    swatchBg: '#fee2e2',
    swatchBorder: '#b91c1c',
  },
  {
    deviceType: 'data_rj45',
    code: 'RJ45',
    labelEn: '2×Cat6 Data Outlet',
    labelEl: 'Έξοδος Δικτύου RJ45',
    group: 'safety_elv',
    swatchBg: '#eff6ff',
    swatchBorder: '#2563eb',
  },
  {
    deviceType: 'wifi_ap',
    code: 'AP',
    labelEn: 'Ceiling PoE Wi-Fi AP',
    labelEl: 'Wi-Fi AP Οροφής',
    group: 'safety_elv',
    swatchBg: '#e0f2fe',
    swatchBorder: '#0284c7',
  },
]

const CAD_LAYER_ITEMS: Array<{
  key: CadLayerKey
  labelEn: string
  labelEl: string
  swatch: string
}> = [
  { key: 'walls', labelEn: 'Walls & Structure', labelEl: 'Τοιχοποιία', swatch: '#1e293b' },
  { key: 'openings', labelEn: 'Doors & Windows', labelEl: 'Θύρες & Παράθυρα', swatch: '#0284c7' },
  { key: 'rooms', labelEn: 'Room Fills', labelEl: 'Πολύγωνα Χώρων', swatch: '#cbd5e1' },
  { key: 'furniture', labelEn: 'Fixtures & Furniture', labelEl: 'Είδη Υγιεινής', swatch: '#94a3b8' },
  { key: 'wet_zones', labelEn: 'Wet Zones (Sec 701)', labelEl: 'Ζώνες Λουτρού 701', swatch: '#dc2626' },
  { key: 'heatmap', labelEn: '2D Lux Heatmap', labelEl: 'Θερμοχάρτης Lux', swatch: '#22c55e' },
  { key: 'conduits', labelEn: 'Conduits & Switch Arcs', labelEl: 'Γραμμές & Τόξα', swatch: '#0284c7' },
  { key: 'lighting', labelEn: 'Lighting & Switches', labelEl: 'Φωτισμός & Διακόπτες', swatch: '#b7791f' },
  { key: 'power', labelEn: 'Power, HVAC & Boards', labelEl: 'Ισχύς, A/C & Πίνακες', swatch: '#0f766e' },
  { key: 'elv', labelEn: 'ELV, Data & Fire', labelEl: 'Ασθενή & Πυρανίχνευση', swatch: '#4f46e5' },
  { key: 'labels', labelEn: 'Room & Circuit Labels', labelEl: 'Ετικέτες Χώρων/Κυκλ.', swatch: '#334155' },
  { key: 'legend', labelEn: 'Sheet Legend Sidebar', labelEl: 'Υπόμνημα Σχεδίου', swatch: '#64748b' },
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
  const hiddenCount = Object.values(hiddenLayers).filter(Boolean).length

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
              <label key={item.key} className={`layer-row ${visible ? '' : 'is-hidden'}`}>
                <input
                  type="checkbox"
                  data-layer-toggle={item.key}
                  checked={visible}
                  onChange={() => onToggleLayer(item.key)}
                />
                <span className="layer-swatch" style={{ background: item.swatch }} />
                <span>{uiLang === 'el' ? item.labelEl : item.labelEn}</span>
              </label>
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
              <button
                key={sym.deviceType}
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
                  {uiLang === 'el' ? sym.labelEl : sym.labelEn}
                </span>
              </button>
            )
          })}
        </div>
      </section>

      <section className="tree-section">
        <div className="tree-sec-hdr">
          <span>{uiLang === 'el' ? 'Μετακίνηση Κύριων Σημείων' : 'Relocate Key Anchors'}</span>
        </div>
        <div className="anchor-quick-grid">
          {(
            [
              ['db', dict.anchorDb],
              ['meter', dict.anchorMeter],
              ['earth', dict.anchorEarth],
              ['telecom', dict.anchorTelecom],
            ] as Array<[AnchorTarget, string]>
          ).map(([target, lbl]) => (
            <button
              key={target}
              type="button"
              className="btn btn-secondary btn-xs"
              onClick={() => onStartRelocateAnchor(target)}
            >
              ⊕ {lbl}
            </button>
          ))}
        </div>
      </section>
    </div>
  )
}
