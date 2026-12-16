import { useMemo, useState } from 'react'
import { IconIsolate, IconLock, IconUnlock } from '../cad/LayerIcons'
import {
  CAD_LAYER_PRESETS,
  type CadLayerAction,
  countModifiedLayers,
} from '../cad/layers'
import {
  SYMBOL_BY_TYPE,
  SYMBOL_PALETTE,
  type SymbolGroupKey,
} from '../data/symbolCatalog'
import type { I18nDict } from '../i18n'
import type {
  AnchorTarget,
  CadLayerGroup,
  CadLayerManagerState,
  CadTool,
  CircuitResult,
} from '../types/cyelec'
import { IconAnchorPin, IconArrayGrid, IconLayers, IconSearch } from './CadIcons'
import { RichTooltip } from './RichTooltip'

export type { SymbolPaletteItem } from '../data/symbolCatalog'

const GROUP_TABS: Array<{ key: 'all' | SymbolGroupKey; labelEn: string; labelEl: string }> = [
  { key: 'all', labelEn: 'All', labelEl: 'Όλα' },
  { key: 'lighting', labelEn: 'Light', labelEl: 'Φωτ.' },
  { key: 'power', labelEn: 'Power', labelEl: 'Ισχύς' },
  { key: 'hvac', labelEn: 'HVAC', labelEl: 'A/C' },
  { key: 'elv_fire', labelEn: 'ELV', labelEl: 'Ασθ.' },
]

const LAYER_FILTER_TABS: Array<{ key: 'all' | CadLayerGroup; en: string; el: string }> = [
  { key: 'all', en: 'All', el: 'Όλα' },
  { key: 'devices', en: 'Dev', el: 'Συσκ.' },
  { key: 'wiring', en: 'Wire', el: 'Γραμ.' },
  { key: 'arch', en: 'Arch', el: 'Αρχ.' },
  { key: 'custom', en: 'User', el: 'Χρήστ.' },
]

interface LayersPalettePanelProps {
  dict: I18nDict
  uiLang: 'en' | 'el'
  layerState: CadLayerManagerState
  layerEntityCounts?: Record<string, number>
  heatmapSheetActive: boolean
  activeTool: CadTool
  placeDeviceType: string
  placeCircuitId?: string
  placeHeightMm?: string
  circuits?: CircuitResult[]
  onToggleHeatmap: () => void
  onDispatchLayer: (action: CadLayerAction) => void
  onOpenLayerManager: () => void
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
  layerState,
  layerEntityCounts = {},
  heatmapSheetActive,
  activeTool,
  placeDeviceType,
  placeCircuitId = '',
  placeHeightMm = '',
  circuits = [],
  onToggleHeatmap,
  onDispatchLayer,
  onOpenLayerManager,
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
  const [layerSearch, setLayerSearch] = useState('')
  const [layerGroup, setLayerGroup] = useState<'all' | CadLayerGroup>('all')

  const modifiedLayersCount = countModifiedLayers(layerState)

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

  const filteredGranularLayers = useMemo(() => {
    const q = layerSearch.trim().toLowerCase()
    return layerState.layers.filter((l) => {
      if (layerGroup !== 'all' && l.group !== layerGroup) return false
      if (!q) return true
      return (
        l.code.toLowerCase().includes(q) ||
        l.labelEn.toLowerCase().includes(q) ||
        l.labelEl.toLowerCase().includes(q)
      )
    })
  }, [layerGroup, layerSearch, layerState.layers])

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
              isEl
                ? 'Αναζήτηση συμβόλου (π.χ. 13A, AC, PIR)…'
                : 'Filter symbols (13A, AC, PIR, CCTV)…'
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
          <span>
            {dict.layersHdr} ({layerState.layers.length})
          </span>
          <div style={{ display: 'flex', gap: '4px', alignItems: 'center' }}>
            <button
              type="button"
              className="btn btn-accent btn-xs"
              onClick={onOpenLayerManager}
              title={
                isEl
                  ? 'Άνοιγμα πλήρους Διαχειριστή Επιπέδων (Προσαρμοσμένα επίπεδα, Χρώματα, Εκτύπωση)'
                  : 'Open full Layer Properties Manager (Custom layers, Colors, Plot flags)'
              }
            >
              <IconLayers size={11} /> {isEl ? 'Διαχείρ.' : 'Manager'}
            </button>
            {modifiedLayersCount > 0 && (
              <button type="button" className="btn btn-secondary btn-xs" onClick={onResetLayers}>
                {dict.layersResetAll}
              </button>
            )}
          </div>
        </div>

        <div className="cad-layer-presets" role="group" aria-label="Layer presets">
          {CAD_LAYER_PRESETS.map((preset) => (
            <button
              key={preset.id}
              type="button"
              className="cad-preset-chip"
              data-layer-preset={preset.id}
              onClick={() => onDispatchLayer({ type: 'APPLY_PRESET', presetId: preset.id })}
            >
              {isEl ? preset.labelEl : preset.labelEn}
            </button>
          ))}
        </div>

        <div className="cad-sym-search-wrap" style={{ marginBottom: '4px' }}>
          <IconSearch size={11} className="cad-sym-search-ico" />
          <input
            type="search"
            className="cad-sym-search"
            value={layerSearch}
            onChange={(e) => setLayerSearch(e.target.value)}
            placeholder={
              isEl ? 'Φίλτρο επιπέδων (E-LITE, A-WALL)…' : 'Filter layers (E-LITE, A-WALL)…'
            }
          />
        </div>

        <div className="cad-sym-tabs" role="tablist">
          {LAYER_FILTER_TABS.map((t) => (
            <button
              key={t.key}
              type="button"
              role="tab"
              aria-selected={layerGroup === t.key}
              className={`cad-sym-tab ${layerGroup === t.key ? 'active' : ''}`}
              onClick={() => setLayerGroup(t.key)}
            >
              {isEl ? t.el : t.en}
            </button>
          ))}
        </div>

        <div className="layer-list cad-layer-scroll">
          {filteredGranularLayers.map((lyr) => {
            const isHeatmap = lyr.id === 'heatmap'
            const visible = isHeatmap ? heatmapSheetActive && lyr.visible : lyr.visible
            const isSolo = layerState.isolatedLayerId === lyr.id
            const cnt = layerEntityCounts[lyr.id] ?? 0
            return (
              <div
                key={lyr.id}
                className={`layer-row cad-granular-row ${visible ? '' : 'is-hidden'} ${lyr.locked ? 'is-locked' : ''} ${layerState.activeLayerId === lyr.id ? 'is-current' : ''}`}
                data-drawer-layer-id={lyr.id}
              >
                <input
                  type="checkbox"
                  data-layer-toggle={lyr.id}
                  checked={visible}
                  aria-label={isEl ? lyr.labelEl : lyr.labelEn}
                  onChange={() =>
                    isHeatmap
                      ? onToggleHeatmap()
                      : onDispatchLayer({ type: 'TOGGLE_VISIBLE', layerId: lyr.id })
                  }
                />
                <span className="layer-swatch" style={{ background: lyr.color }} />
                <button
                  type="button"
                  className="layer-row-pick"
                  title={`${lyr.code} — ${isEl ? lyr.descEl : lyr.descEn}`}
                  onClick={() => onDispatchLayer({ type: 'SET_ACTIVE_LAYER', layerId: lyr.id })}
                >
                  <span className="layer-row-code mono">{lyr.code}</span>
                  <span className="layer-row-name">{isEl ? lyr.labelEl : lyr.labelEn}</span>
                </button>
                {cnt > 0 && <span className="layer-row-cnt mono">{cnt}</span>}
                <button
                  type="button"
                  className={`layer-mini-ico ${lyr.locked ? 'is-on' : ''}`}
                  title={lyr.locked ? (isEl ? 'Ξεκλείδωμα' : 'Unlock') : isEl ? 'Κλείδωμα' : 'Lock'}
                  onClick={() => onDispatchLayer({ type: 'TOGGLE_LOCK', layerId: lyr.id })}
                >
                  {lyr.locked ? <IconLock size={11} /> : <IconUnlock size={11} />}
                </button>
                <button
                  type="button"
                  className={`layer-mini-ico ${isSolo ? 'is-on' : ''}`}
                  title={isSolo ? (isEl ? 'Επαναφορά' : 'Unisolate') : isEl ? 'Απομόνωση' : 'Isolate'}
                  onClick={() =>
                    onDispatchLayer({ type: 'ISOLATE_LAYER', layerId: lyr.id, mode: 'fade' })
                  }
                >
                  <IconIsolate size={11} />
                </button>
              </div>
            )
          })}
          {filteredGranularLayers.length === 0 && (
            <div className="cad-sym-empty">
              {isEl ? 'Δεν βρέθηκαν επίπεδα.' : 'No matching layers.'}
            </div>
          )}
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
