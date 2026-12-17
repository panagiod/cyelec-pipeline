import { useMemo, useState } from 'react'
import { IconSearch } from '../components/CadIcons'
import type { CadLayerGroup, CadLayerManagerState } from '../types/cyelec'
import {
  IconEye,
  IconEyeOff,
  IconFadeArch,
  IconIsolate,
  IconLock,
  IconPlus,
  IconPrinter,
  IconTrash,
  IconUnlock,
} from './LayerIcons'
import {
  CAD_LAYER_PRESETS,
  LAYER_GROUP_LABELS,
  type CadLayerAction,
  countModifiedLayers,
} from './layers'

const GROUP_ORDER: CadLayerGroup[] = ['custom', 'devices', 'wiring', 'arch', 'sheet']

const GROUP_TABS: Array<{ key: 'all' | CadLayerGroup; en: string; el: string }> = [
  { key: 'all', en: 'All', el: 'Όλα' },
  { key: 'devices', en: 'Dev', el: 'Συσκ.' },
  { key: 'wiring', en: 'Wire', el: 'Γραμ.' },
  { key: 'arch', en: 'Arch', el: 'Αρχ.' },
  { key: 'sheet', en: 'Sheet', el: 'Φύλ.' },
  { key: 'custom', en: 'User', el: 'Χρήστ.' },
]

const CUSTOM_COLOR_SWATCHES = [
  '#e11d48',
  '#0ea5e9',
  '#10b981',
  '#f59e0b',
  '#8b5cf6',
  '#ec4899',
  '#14b8a6',
  '#ea580c',
]

export interface CadLayersSidePanelProps {
  uiLang: 'en' | 'el'
  layerState: CadLayerManagerState
  entityCounts: Record<string, number>
  heatmapSheetActive: boolean
  selectedDeviceLayerId?: string | null
  onToggleHeatmap: () => void
  onDispatchLayer: (action: CadLayerAction) => void
  onDeleteCustomLayer: (layerId: string) => void
  onOpenLayerManager: () => void
  onResetLayers: () => void
}

/**
 * Full AutoCAD / Rhino / QCAD docked side Layers panel:
 * - Always docked on the side of the CAD canvas (zero floating dropdowns over the drawing)
 * - Active working layer indicator + 1-click AUTO reset
 * - 1-click Isolate (LAYISO), Fade Architecture 35%, inline + New Custom Layer, & full Table Manager
 * - Discipline presets, live search, group filter tabs, & grouped ISO 13567 layer list
 * - Per-layer Eye (visible), Padlock (lock), Isolate (solo), Color swatch -> inline properties
 *   drawer (color picker, opacity slider 5-100%, plot flag, custom layer delete)
 * - Export sync checkbox (PDF / SVG / AutoCAD DXF) + Show All / Unlock All / Reset
 */
export function CadLayersSidePanel({
  uiLang,
  layerState,
  entityCounts,
  heatmapSheetActive,
  selectedDeviceLayerId,
  onToggleHeatmap,
  onDispatchLayer,
  onDeleteCustomLayer,
  onOpenLayerManager,
  onResetLayers,
}: CadLayersSidePanelProps) {
  const isEl = uiLang === 'el'
  const [search, setSearch] = useState('')
  const [groupTab, setGroupTab] = useState<'all' | CadLayerGroup>('all')
  const [expandedLayerId, setExpandedLayerId] = useState<string | null>(null)
  const [newOpen, setNewOpen] = useState(false)
  const [newName, setNewName] = useState('')
  const [newCode, setNewCode] = useState('')
  const [newColor, setNewColor] = useState(CUSTOM_COLOR_SWATCHES[0])

  const activeLayer = useMemo(
    () =>
      layerState.activeLayerId === 'auto'
        ? null
        : layerState.layers.find((l) => l.id === layerState.activeLayerId) ?? null,
    [layerState.activeLayerId, layerState.layers],
  )

  const modifiedCount = useMemo(() => countModifiedLayers(layerState), [layerState])
  const customCount = useMemo(
    () => layerState.layers.filter((l) => l.isCustom).length,
    [layerState.layers],
  )

  const groupedLayers = useMemo(() => {
    const q = search.trim().toLowerCase()
    const filtered = layerState.layers.filter((l) => {
      if (groupTab !== 'all' && l.group !== groupTab) return false
      if (!q) return true
      return (
        l.code.toLowerCase().includes(q) ||
        l.labelEn.toLowerCase().includes(q) ||
        l.labelEl.toLowerCase().includes(q) ||
        l.id.toLowerCase().includes(q)
      )
    })
    return GROUP_ORDER.map((group) => ({
      group,
      items: filtered.filter((l) => l.group === group),
    })).filter((g) => g.items.length > 0)
  }, [groupTab, layerState.layers, search])

  const isolateTargetId =
    selectedDeviceLayerId ||
    (layerState.activeLayerId !== 'auto' ? layerState.activeLayerId : 'e_lighting')

  const isIsolated = Boolean(layerState.isolatedLayerId)
  const isolatedLayer = layerState.isolatedLayerId
    ? layerState.layers.find((l) => l.id === layerState.isolatedLayerId)
    : null

  const handleCreateCustom = (e: React.FormEvent) => {
    e.preventDefault()
    const clean = newName.trim()
    if (!clean) return
    onDispatchLayer({
      type: 'ADD_CUSTOM_LAYER',
      name: clean,
      code: newCode.trim() || undefined,
      color: newColor,
      setActive: true,
    })
    setNewName('')
    setNewCode('')
    setNewColor(CUSTOM_COLOR_SWATCHES[(customCount + 1) % CUSTOM_COLOR_SWATCHES.length])
    setNewOpen(false)
  }

  return (
    <div className="side-layers-panel" id="cadLayersSidePanel">
      {/* 1. Compact Active Working Layer Line */}
      <div className="side-active-bar" data-active-layer-id={layerState.activeLayerId}>
        <span
          className="side-active-swatch"
          style={{ background: activeLayer ? activeLayer.color : '#0c5ca8' }}
        />
        <div className="side-active-val">
          <strong className="mono">{activeLayer ? activeLayer.code : 'AUTO'}</strong>
          <span>
            {activeLayer
              ? isEl
                ? activeLayer.labelEl
                : activeLayer.labelEn
              : isEl
                ? 'Αυτόματο ανά σύμβολο'
                : 'Auto by Symbol'}
          </span>
        </div>
        {activeLayer && (
          <button
            id="btnSideLayerAuto"
            type="button"
            className="btn btn-secondary btn-xs side-auto-btn"
            title={
              isEl
                ? 'Επιστροφή σε αυτόματη επιλογή επιπέδου ανά σύμβολο'
                : 'Return to automatic layer assignment by symbol'
            }
            onClick={() => onDispatchLayer({ type: 'SET_ACTIVE_LAYER', layerId: 'auto' })}
          >
            AUTO
          </button>
        )}
      </div>

      {/* 2. Quick CAD Layer Commands */}
      <div className="side-quick-bar">
        <button
          id="btnToggleLayerIsolate"
          type="button"
          className={`side-act-btn ${isIsolated ? 'is-on' : ''}`}
          aria-pressed={isIsolated}
          title={
            isIsolated
              ? isEl
                ? `Αναίρεση απομόνωσης (${isolatedLayer?.code ?? ''})`
                : `Unisolate layers (${isolatedLayer?.code ?? ''})`
              : isEl
                ? 'Απομόνωση ενεργού/επιλεγμένου επιπέδου (LAYISO)'
                : 'Isolate active or selected layer (LAYISO)'
          }
          onClick={() => {
            if (isIsolated) onDispatchLayer({ type: 'UNISOLATE' })
            else onDispatchLayer({ type: 'ISOLATE_LAYER', layerId: isolateTargetId, mode: 'fade' })
          }}
        >
          <IconIsolate size={11} />
          <span>{isIsolated ? (isEl ? 'Επαναφ.' : 'Uniso') : isEl ? 'Απομ.' : 'Isolate'}</span>
        </button>

        <button
          id="btnFadeArchLayers"
          type="button"
          className={`side-act-btn ${layerState.archFaded ? 'is-on' : ''}`}
          aria-pressed={layerState.archFaded}
          title={
            isEl
              ? 'Εξασθένηση αρχιτεκτονικού υποβάθρου στο 35%'
              : 'Fade architectural underlay & walls to 35%'
          }
          onClick={() => onDispatchLayer({ type: 'TOGGLE_FADE_ARCH' })}
        >
          <IconFadeArch size={11} />
          <span>{isEl ? 'Υπόβ. 35%' : 'Fade Arch'}</span>
        </button>

        <button
          id="btnSideNewLayer"
          type="button"
          className={`side-act-btn ${newOpen ? 'is-on' : ''}`}
          aria-expanded={newOpen}
          title={isEl ? 'Δημιουργία νέου προσαρμοσμένου επιπέδου' : 'Create a new custom CAD layer'}
          onClick={() => setNewOpen((v) => !v)}
        >
          <IconPlus size={11} />
          <span>{isEl ? 'Νέο' : 'New'}</span>
        </button>

        <button
          id="btnOpenLayerManager"
          type="button"
          className="side-act-btn"
          title={
            isEl
              ? 'Άνοιγμα πλήρους πίνακα Διαχειριστή Επιπέδων'
              : 'Open full tabular Layer Properties Manager'
          }
          onClick={onOpenLayerManager}
        >
          <span>{isEl ? 'Πίνακας' : 'Table'}</span>
        </button>
      </div>

      {/* 2b. Inline + New Custom Layer Creator */}
      {newOpen && (
        <form
          id="sideNewLayerForm"
          className="side-new-layer-form"
          onSubmit={handleCreateCustom}
        >
          <input
            id="sideNewLayerName"
            type="text"
            className="input"
            maxLength={64}
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            placeholder={isEl ? 'Όνομα (π.χ. Κάμερες CCTV)…' : 'Name (e.g. Security CCTV)…'}
            autoFocus
          />
          <div className="side-new-layer-row">
            <input
              id="sideNewLayerCode"
              type="text"
              className="input mono"
              maxLength={31}
              value={newCode}
              onChange={(e) => setNewCode(e.target.value)}
              placeholder="E-USER-1"
            />
            <input
              id="sideNewLayerColor"
              type="color"
              className="cad-lm-color-input"
              value={newColor}
              onChange={(e) => setNewColor(e.target.value)}
              aria-label={isEl ? 'Χρώμα νέου επιπέδου' : 'New layer color'}
            />
            <button
              id="btnSideCreateLayer"
              type="submit"
              className="btn btn-primary btn-xs"
              disabled={!newName.trim()}
            >
              {isEl ? '+ Προσθ.' : '+ Add'}
            </button>
          </div>
        </form>
      )}

      {/* 3. Single-Row Search + Discipline Preset + Group Filter */}
      <div className="side-layers-controls">
        <div className="side-search-preset-row">
          <div className="cad-sym-search-wrap">
            <IconSearch size={11} className="cad-sym-search-ico" />
            <input
              id="cadSideLayerSearch"
              type="search"
              className="cad-sym-search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder={isEl ? 'Φίλτρο (E-LITE)…' : 'Filter (E-LITE)…'}
              aria-label={isEl ? 'Αναζήτηση επιπέδων CAD' : 'Filter CAD layers'}
            />
          </div>
          <select
            id="cadLayerPresetSel"
            className="select side-preset-sel"
            defaultValue=""
            aria-label={isEl ? 'Προεπιλογή κλάδου' : 'Discipline layer preset'}
            title={isEl ? 'Εφαρμογή προεπιλογής επιπέδων' : 'Apply discipline layer preset'}
            onChange={(e) => {
              const id = e.target.value
              if (!id) return
              onDispatchLayer({ type: 'APPLY_PRESET', presetId: id })
              e.currentTarget.value = ''
            }}
          >
            <option value="">{isEl ? 'Προεπιλ. ▾' : 'Presets ▾'}</option>
            {CAD_LAYER_PRESETS.map((preset) => (
              <option key={preset.id} value={preset.id}>
                {isEl ? preset.labelEl : preset.labelEn}
              </option>
            ))}
          </select>
        </div>

        <div className="cad-sym-tabs" role="tablist">
          {GROUP_TABS.map((t) => (
            <button
              key={t.key}
              type="button"
              role="tab"
              aria-selected={groupTab === t.key}
              className={`cad-sym-tab ${groupTab === t.key ? 'active' : ''}`}
              onClick={() => setGroupTab(t.key)}
            >
              {isEl ? t.el : t.en}
              {t.key === 'custom' && customCount > 0 ? ` (${customCount})` : ''}
            </button>
          ))}
        </div>
      </div>

      {/* 4. Scrollable Grouped Layer List */}
      <div className="side-layers-list" role="list">
        {groupedLayers.map(({ group, items }) => (
          <div key={group} className="side-layer-group">
            <div className="side-layer-group-hdr">
              {isEl ? LAYER_GROUP_LABELS[group].el : LAYER_GROUP_LABELS[group].en}
            </div>
            {items.map((lyr) => {
              const isHeatmap = lyr.id === 'heatmap'
              const visible = isHeatmap ? heatmapSheetActive && lyr.visible : lyr.visible
              const isCurrent = layerState.activeLayerId === lyr.id
              const isSolo = layerState.isolatedLayerId === lyr.id
              const isExpanded = expandedLayerId === lyr.id
              const cnt = entityCounts[lyr.id] ?? 0
              const colorModified =
                lyr.color.toLowerCase() !== lyr.defaultColor.toLowerCase()

              return (
                <div
                  key={lyr.id}
                  role="listitem"
                  className={`side-layer-item ${isCurrent ? 'is-current' : ''} ${!visible ? 'is-hidden' : ''} ${lyr.locked ? 'is-locked' : ''}`}
                  data-side-layer-id={lyr.id}
                >
                  <div className="side-layer-row">
                    {/* Authentic CAD Eye icon backed by native checkbox */}
                    <label
                      className={`side-eye-lbl ${visible ? 'is-vis' : 'is-off'}`}
                      title={
                        visible
                          ? isEl
                            ? 'Απόκρυψη επιπέδου'
                            : 'Hide layer'
                          : isEl
                            ? 'Εμφάνιση επιπέδου'
                            : 'Show layer'
                      }
                    >
                      <input
                        type="checkbox"
                        className="side-eye-chk"
                        data-layer-toggle={lyr.id}
                        checked={visible}
                        aria-label={isEl ? lyr.labelEl : lyr.labelEn}
                        onChange={() =>
                          isHeatmap
                            ? onToggleHeatmap()
                            : onDispatchLayer({ type: 'TOGGLE_VISIBLE', layerId: lyr.id })
                        }
                      />
                      {visible ? <IconEye size={12} /> : <IconEyeOff size={12} />}
                    </label>

                    <button
                      type="button"
                      className={`layer-mini-ico ${lyr.locked ? 'is-on' : ''}`}
                      data-side-lock={lyr.id}
                      aria-pressed={lyr.locked}
                      title={
                        lyr.locked
                          ? isEl
                            ? 'Ξεκλείδωμα επιπέδου'
                            : 'Unlock layer'
                          : isEl
                            ? 'Κλείδωμα επιπέδου'
                            : 'Lock layer'
                      }
                      onClick={() => onDispatchLayer({ type: 'TOGGLE_LOCK', layerId: lyr.id })}
                    >
                      {lyr.locked ? <IconLock size={11} /> : <IconUnlock size={11} />}
                    </button>

                    <button
                      type="button"
                      className={`side-swatch-btn ${isExpanded ? 'is-open' : ''}`}
                      data-side-props={lyr.id}
                      aria-expanded={isExpanded}
                      title={
                        isEl
                          ? 'Χρώμα, διαφάνεια & εκτύπωση επιπέδου'
                          : 'Edit layer color, opacity & plot flag'
                      }
                      onClick={() =>
                        setExpandedLayerId((cur) => (cur === lyr.id ? null : lyr.id))
                      }
                    >
                      <span className="layer-swatch" style={{ background: lyr.color }} />
                    </button>

                    <button
                      type="button"
                      className="layer-row-pick"
                      data-side-pick={lyr.id}
                      title={`${lyr.code} — ${isEl ? lyr.descEl : lyr.descEn}`}
                      onClick={() =>
                        onDispatchLayer({
                          type: 'SET_ACTIVE_LAYER',
                          layerId: isCurrent ? 'auto' : lyr.id,
                        })
                      }
                    >
                      <span className="layer-row-code mono">{lyr.code}</span>
                      <span className="layer-row-name">
                        {isEl ? lyr.labelEl : lyr.labelEn}
                      </span>
                    </button>

                    {cnt > 0 && <span className="layer-row-cnt mono">{cnt}</span>}

                    {!lyr.printable && (
                      <span
                        className="side-noplot-dot"
                        title={isEl ? 'Μη εκτυπώσιμο' : 'Non-plottable'}
                      >
                        NP
                      </span>
                    )}

                    <button
                      type="button"
                      className={`layer-mini-ico ${isSolo ? 'is-on' : ''}`}
                      data-side-isolate={lyr.id}
                      aria-pressed={isSolo}
                      title={
                        isSolo
                          ? isEl
                            ? 'Επαναφορά απομόνωσης'
                            : 'Unisolate layer'
                          : isEl
                            ? 'Απομόνωση επιπέδου (LAYISO)'
                            : 'Isolate layer (LAYISO)'
                      }
                      onClick={() =>
                        onDispatchLayer({ type: 'ISOLATE_LAYER', layerId: lyr.id, mode: 'fade' })
                      }
                    >
                      <IconIsolate size={11} />
                    </button>
                  </div>

                  {/* Inline Layer Properties Drawer (Color, Opacity, Plot, Delete) */}
                  {isExpanded && (
                    <div className="side-layer-props" data-side-props-drawer={lyr.id}>
                      <div className="side-prop-row">
                        <span className="side-prop-lbl">{isEl ? 'Χρώμα' : 'Color'}</span>
                        <div className="side-prop-ctrl">
                          <input
                            type="color"
                            className="cad-lm-color-input"
                            value={lyr.color}
                            aria-label={`Color for ${lyr.code}`}
                            onChange={(e) =>
                              onDispatchLayer({
                                type: 'SET_COLOR',
                                layerId: lyr.id,
                                color: e.target.value,
                              })
                            }
                          />
                          {colorModified && !lyr.isCustom && (
                            <button
                              type="button"
                              className="cad-lm-reset-dot"
                              title={isEl ? 'Επαναφορά χρώματος' : 'Reset default color'}
                              onClick={() =>
                                onDispatchLayer({ type: 'RESET_COLOR', layerId: lyr.id })
                              }
                            >
                              ↺
                            </button>
                          )}
                          <button
                            type="button"
                            className={`side-plot-btn ${lyr.printable ? 'is-on' : 'is-off'}`}
                            data-side-print={lyr.id}
                            aria-pressed={lyr.printable}
                            title={
                              lyr.printable
                                ? isEl
                                  ? 'Εκτυπώσιμο σε PDF / SVG / DXF'
                                  : 'Plottable in PDF / SVG / DXF'
                                : isEl
                                  ? 'Μη εκτυπώσιμο (κρυφό στις εξαγωγές)'
                                  : 'Non-plottable (excluded from exports)'
                            }
                            onClick={() =>
                              onDispatchLayer({ type: 'TOGGLE_PRINTABLE', layerId: lyr.id })
                            }
                          >
                            <IconPrinter size={11} />
                            <span>{lyr.printable ? (isEl ? 'Εκτύπ.' : 'Plot') : isEl ? 'Όχι' : 'No-Plot'}</span>
                          </button>
                          {lyr.isCustom && (
                            <button
                              type="button"
                              className="layer-mini-ico side-del-btn"
                              data-side-delete={lyr.id}
                              title={isEl ? 'Διαγραφή επιπέδου' : 'Delete custom layer'}
                              onClick={() => {
                                setExpandedLayerId(null)
                                onDeleteCustomLayer(lyr.id)
                              }}
                            >
                              <IconTrash size={11} />
                            </button>
                          )}
                        </div>
                      </div>
                      <div className="side-prop-row">
                        <span className="side-prop-lbl">{isEl ? 'Διαφ.' : 'Opacity'}</span>
                        <div className="side-prop-slider">
                          <input
                            type="range"
                            min={5}
                            max={100}
                            step={5}
                            value={Math.round(lyr.opacity * 100)}
                            aria-label={`Opacity for ${lyr.code}`}
                            onChange={(e) =>
                              onDispatchLayer({
                                type: 'SET_OPACITY',
                                layerId: lyr.id,
                                opacity: Number(e.target.value) / 100,
                              })
                            }
                          />
                          <span className="mono">{Math.round(lyr.opacity * 100)}%</span>
                        </div>
                      </div>
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        ))}
        {groupedLayers.length === 0 && (
          <div className="cad-sym-empty">
            {isEl ? 'Δεν βρέθηκαν επίπεδα.' : 'No matching layers.'}
          </div>
        )}
      </div>

      {/* 5. Pinned Footer: Export Sync + Bulk Actions */}
      <div className="side-layers-footer">
        <label className="side-export-chk">
          <input
            id="chkSideLayersExportSync"
            type="checkbox"
            checked={layerState.applyToExports}
            onChange={(e) =>
              onDispatchLayer({ type: 'TOGGLE_APPLY_TO_EXPORTS', enabled: e.target.checked })
            }
          />
          <span>
            {isEl ? 'Συγχρονισμός σε PDF / SVG / DXF' : 'Sync to PDF / SVG / DXF exports'}
          </span>
        </label>
        <div className="side-footer-btns">
          <button
            id="btnSideShowAll"
            type="button"
            className="btn btn-secondary btn-xs"
            onClick={() => onDispatchLayer({ type: 'SHOW_ALL' })}
          >
            {isEl ? 'Εμφ. Όλων' : 'Show All'}
          </button>
          <button
            id="btnSideUnlockAll"
            type="button"
            className="btn btn-secondary btn-xs"
            onClick={() => onDispatchLayer({ type: 'UNLOCK_ALL' })}
          >
            {isEl ? 'Ξεκλείδ.' : 'Unlock All'}
          </button>
          <button
            id="btnSideResetLayers"
            type="button"
            className="btn btn-secondary btn-xs"
            disabled={modifiedCount === 0}
            onClick={onResetLayers}
          >
            {isEl ? 'Επαναφ.' : 'Reset'}
          </button>
        </div>
      </div>
    </div>
  )
}
