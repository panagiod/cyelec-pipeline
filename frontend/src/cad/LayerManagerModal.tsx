import { useEffect, useMemo, useState } from 'react'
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
} from './layers'

export interface LayerManagerModalProps {
  open: boolean
  uiLang: 'en' | 'el'
  layerState: CadLayerManagerState
  entityCounts: Record<string, number>
  onDispatchLayer: (action: CadLayerAction) => void
  onDeleteCustomLayer: (layerId: string) => void
  onClose: () => void
}

const GROUP_TABS: Array<{ key: 'all' | CadLayerGroup; en: string; el: string }> = [
  { key: 'all', en: 'All', el: 'Όλα' },
  { key: 'devices', en: 'Devices', el: 'Συσκευές' },
  { key: 'wiring', en: 'Conduits', el: 'Γραμμές' },
  { key: 'arch', en: 'Arch', el: 'Αρχιτ.' },
  { key: 'sheet', en: 'Sheet', el: 'Φύλλο' },
  { key: 'custom', en: 'Custom', el: 'Προσαρμ.' },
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

/**
 * Full AutoCAD-style Layer Properties Manager modal:
 * Visibility, Lock, Printable, Opacity slider (5–100%), Color Override, Isolate (LAYISO),
 * Active Working Layer, Unlimited Custom Layers, and PDF/SVG/DXF Export sync toggle.
 */
export function LayerManagerModal({
  open,
  uiLang,
  layerState,
  entityCounts,
  onDispatchLayer,
  onDeleteCustomLayer,
  onClose,
}: LayerManagerModalProps) {
  const isEl = uiLang === 'el'
  const [query, setQuery] = useState('')
  const [groupTab, setGroupTab] = useState<'all' | CadLayerGroup>('all')
  const [newName, setNewName] = useState('')
  const [newCode, setNewCode] = useState('')
  const [newColor, setNewColor] = useState('#e11d48')

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, onClose])

  const filteredLayers = useMemo(() => {
    const q = query.trim().toLowerCase()
    return layerState.layers.filter((l) => {
      if (groupTab !== 'all' && l.group !== groupTab) return false
      if (!q) return true
      return (
        l.code.toLowerCase().includes(q) ||
        l.labelEn.toLowerCase().includes(q) ||
        l.labelEl.toLowerCase().includes(q) ||
        l.id.toLowerCase().includes(q)
      )
    })
  }, [groupTab, layerState.layers, query])

  if (!open) return null

  const customCount = layerState.layers.filter((l) => l.isCustom).length
  const hiddenCount = layerState.layers.filter((l) => !l.visible).length
  const lockedCount = layerState.layers.filter((l) => l.locked).length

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
    setNewColor(
      CUSTOM_COLOR_SWATCHES[(customCount + 1) % CUSTOM_COLOR_SWATCHES.length] ?? '#0284c7',
    )
  }

  return (
    <div
      id="cadLayerManagerModal"
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="cadLayerMgrTitle"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
    >
      <div className="modal-card cad-layer-modal">
        <div className="modal-hdr">
          <div>
            <h3 id="cadLayerMgrTitle">
              {isEl ? 'Διαχειριστής Επιπέδων CAD (ISO 13567)' : 'CAD Layer Properties Manager (ISO 13567)'}
            </h3>
            <p className="cad-lm-sub">
              {isEl
                ? `${layerState.layers.length} επίπεδα · ${hiddenCount} κρυφά · ${lockedCount} κλειδωμένα · ${customCount} προσαρμοσμένα`
                : `${layerState.layers.length} layers · ${hiddenCount} hidden · ${lockedCount} locked · ${customCount} custom`}
            </p>
          </div>
          <button
            id="btnCloseLayerManager"
            type="button"
            className="btn btn-secondary btn-xs"
            onClick={onClose}
          >
            ✕
          </button>
        </div>

        {/* Filter, Group Tabs & Discipline Presets */}
        <div className="cad-lm-toolbar">
          <input
            id="cadLayerMgrSearch"
            type="search"
            className="input cad-lm-search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={isEl ? 'Αναζήτηση επιπέδου (E-LITE, A-WALL, CCTV)…' : 'Filter layers by ISO code or name…'}
          />
          <div className="cad-lm-tabs" role="tablist">
            {GROUP_TABS.map((t) => (
              <button
                key={t.key}
                type="button"
                role="tab"
                aria-selected={groupTab === t.key}
                className={`cad-lm-tab ${groupTab === t.key ? 'active' : ''}`}
                onClick={() => setGroupTab(t.key)}
              >
                {isEl ? t.el : t.en}
                {t.key === 'custom' && customCount > 0 ? ` (${customCount})` : ''}
              </button>
            ))}
          </div>
        </div>

        <div className="cad-lm-presets-bar">
          <span className="cad-lm-presets-lbl">{isEl ? 'Προεπιλογές:' : 'Presets:'}</span>
          {CAD_LAYER_PRESETS.map((p) => (
            <button
              key={p.id}
              type="button"
              className="cad-preset-chip"
              onClick={() => onDispatchLayer({ type: 'APPLY_PRESET', presetId: p.id })}
            >
              {isEl ? p.labelEl : p.labelEn}
            </button>
          ))}
          <span className="cad-lm-spacer" />
          <button
            type="button"
            className={`btn btn-xs ${layerState.archFaded ? 'btn-accent' : 'btn-secondary'}`}
            onClick={() => onDispatchLayer({ type: 'TOGGLE_FADE_ARCH' })}
          >
            <IconFadeArch size={12} /> {isEl ? 'Αρχιτ. 35%' : 'Fade Arch 35%'}
          </button>
          {layerState.isolatedLayerId && (
            <button
              type="button"
              className="btn btn-xs btn-accent"
              onClick={() => onDispatchLayer({ type: 'UNISOLATE' })}
            >
              <IconIsolate size={12} /> {isEl ? 'Επαναφορά Απομ.' : 'Unisolate'}
            </button>
          )}
          <button
            type="button"
            className={`btn btn-xs ${layerState.activeLayerId === 'auto' ? 'btn-accent' : 'btn-secondary'}`}
            onClick={() => onDispatchLayer({ type: 'SET_ACTIVE_LAYER', layerId: 'auto' })}
          >
            {isEl ? 'Ενεργό: AUTO' : 'Active: AUTO'}
          </button>
        </div>

        {/* Inline + New Custom Layer Creator */}
        <form className="cad-lm-new-form" onSubmit={handleCreateCustom}>
          <strong className="cad-lm-new-lbl">
            <IconPlus size={12} /> {isEl ? 'Νέο Επίπεδο:' : 'New Layer:'}
          </strong>
          <input
            id="cadNewLayerName"
            type="text"
            className="input cad-lm-new-name"
            maxLength={64}
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            placeholder={isEl ? 'π.χ. Κάμερες CCTV, Φωτισμός Κήπου…' : 'e.g. CCTV Cameras, Garden Lighting…'}
          />
          <input
            id="cadNewLayerCode"
            type="text"
            className="input mono cad-lm-new-code"
            maxLength={31}
            value={newCode}
            onChange={(e) => setNewCode(e.target.value)}
            placeholder="E-USER-1"
          />
          <input
            id="cadNewLayerColor"
            type="color"
            className="cad-lm-color-input"
            value={newColor}
            onChange={(e) => setNewColor(e.target.value)}
            aria-label={isEl ? 'Χρώμα νέου επιπέδου' : 'New layer color'}
          />
          <button
            id="btnCreateCustomLayer"
            type="submit"
            className="btn btn-primary btn-xs"
            disabled={!newName.trim()}
          >
            {isEl ? '+ Δημιουργία' : '+ Add Layer'}
          </button>
        </form>

        {/* Full AutoCAD Layer Table */}
        <div className="cad-lm-table-wrap">
          <table className="cad-lm-table">
            <thead>
              <tr>
                <th title={isEl ? 'Ενεργό επίπεδο για νέα σύμβολα' : 'Active working layer for newly placed symbols'}>
                  {isEl ? 'Εν.' : 'Cur'}
                </th>
                <th>{isEl ? 'Κωδικός ISO & Επίπεδο' : 'ISO Code & Layer Name'}</th>
                <th>{isEl ? 'Ομάδα' : 'Group'}</th>
                <th className="num">{isEl ? 'Σημ.' : 'Qty'}</th>
                <th className="ctr" title={isEl ? 'Εμφάνιση / Απόκρυψη' : 'Show / Hide'}>
                  {isEl ? 'Ορατ.' : 'On'}
                </th>
                <th className="ctr" title={isEl ? 'Κλείδωμα από επεξεργασία' : 'Lock from edit/select/drag'}>
                  {isEl ? 'Κλειδ.' : 'Lock'}
                </th>
                <th className="ctr" title={isEl ? 'Εκτύπωση σε PDF / SVG / DXF' : 'Plot in PDF / SVG / DXF exports'}>
                  {isEl ? 'Εκτ.' : 'Plot'}
                </th>
                <th>{isEl ? 'Χρώμα' : 'Color'}</th>
                <th>{isEl ? 'Διαφάνεια' : 'Opacity'}</th>
                <th className="ctr">{isEl ? 'Ενέργ.' : 'Act'}</th>
              </tr>
            </thead>
            <tbody>
              {filteredLayers.map((lyr) => {
                const isActive = layerState.activeLayerId === lyr.id
                const isSolo = layerState.isolatedLayerId === lyr.id
                const cnt = entityCounts[lyr.id] ?? 0
                const colorModified = lyr.color.toLowerCase() !== lyr.defaultColor.toLowerCase()
                return (
                  <tr
                    key={lyr.id}
                    data-manager-layer-id={lyr.id}
                    className={`${isActive ? 'is-active-row' : ''} ${!lyr.visible ? 'is-off-row' : ''} ${lyr.locked ? 'is-locked-row' : ''}`}
                  >
                    <td className="ctr">
                      <input
                        type="radio"
                        name="activeCadLayer"
                        checked={isActive}
                        aria-label={`Set ${lyr.code} active`}
                        onChange={() => onDispatchLayer({ type: 'SET_ACTIVE_LAYER', layerId: lyr.id })}
                      />
                    </td>
                    <td>
                      <div className="cad-lm-name-cell">
                        <span className="cad-lm-code mono">{lyr.code}</span>
                        <span className="cad-lm-name">{isEl ? lyr.labelEl : lyr.labelEn}</span>
                      </div>
                    </td>
                    <td>
                      <span className={`cad-lm-grp-badge grp-${lyr.group}`}>
                        {isEl ? LAYER_GROUP_LABELS[lyr.group].el : LAYER_GROUP_LABELS[lyr.group].en}
                      </span>
                    </td>
                    <td className="num mono">{cnt > 0 ? cnt : '—'}</td>
                    <td className="ctr">
                      <button
                        type="button"
                        className={`cad-lm-ico-btn ${lyr.visible ? 'is-vis' : 'is-off'}`}
                        data-mgr-visible={lyr.id}
                        aria-pressed={lyr.visible}
                        onClick={() => onDispatchLayer({ type: 'TOGGLE_VISIBLE', layerId: lyr.id })}
                      >
                        {lyr.visible ? <IconEye size={13} /> : <IconEyeOff size={13} />}
                      </button>
                    </td>
                    <td className="ctr">
                      <button
                        type="button"
                        className={`cad-lm-ico-btn ${lyr.locked ? 'is-locked' : ''}`}
                        data-mgr-lock={lyr.id}
                        aria-pressed={lyr.locked}
                        onClick={() => onDispatchLayer({ type: 'TOGGLE_LOCK', layerId: lyr.id })}
                      >
                        {lyr.locked ? <IconLock size={13} /> : <IconUnlock size={13} />}
                      </button>
                    </td>
                    <td className="ctr">
                      <button
                        type="button"
                        className={`cad-lm-ico-btn ${lyr.printable ? 'is-vis' : 'is-off'}`}
                        data-mgr-print={lyr.id}
                        aria-pressed={lyr.printable}
                        title={
                          lyr.printable
                            ? isEl
                              ? 'Συμπεριλαμβάνεται σε εκτύπωση/εξαγωγή'
                              : 'Plottable in exports'
                            : isEl
                              ? 'Μη εκτυπώσιμο (αποκρύπτεται σε PDF/SVG/DXF)'
                              : 'Non-plottable (hidden in PDF/SVG/DXF)'
                        }
                        onClick={() => onDispatchLayer({ type: 'TOGGLE_PRINTABLE', layerId: lyr.id })}
                      >
                        <IconPrinter size={13} />
                      </button>
                    </td>
                    <td>
                      <div className="cad-lm-color-cell">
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
                            title={isEl ? 'Επαναφορά προεπιλ. χρώματος' : 'Reset default color'}
                            onClick={() => onDispatchLayer({ type: 'RESET_COLOR', layerId: lyr.id })}
                          >
                            ↺
                          </button>
                        )}
                      </div>
                    </td>
                    <td>
                      <div className="cad-lm-opacity-cell">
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
                    </td>
                    <td className="ctr">
                      <div className="cad-lm-act-cell">
                        <button
                          type="button"
                          className={`cad-lm-ico-btn ${isSolo ? 'is-locked' : ''}`}
                          data-mgr-isolate={lyr.id}
                          title={isSolo ? (isEl ? 'Επαναφορά' : 'Unisolate') : isEl ? 'Απομόνωση (LAYISO)' : 'Isolate (LAYISO)'}
                          onClick={() =>
                            onDispatchLayer({ type: 'ISOLATE_LAYER', layerId: lyr.id, mode: 'fade' })
                          }
                        >
                          <IconIsolate size={13} />
                        </button>
                        {lyr.isCustom && (
                          <button
                            type="button"
                            className="cad-lm-ico-btn is-danger"
                            data-mgr-delete={lyr.id}
                            title={isEl ? 'Διαγραφή προσαρμοσμένου επιπέδου' : 'Delete custom layer'}
                            onClick={() => onDeleteCustomLayer(lyr.id)}
                          >
                            <IconTrash size={13} />
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                )
              })}
              {filteredLayers.length === 0 && (
                <tr>
                  <td colSpan={10} className="cad-lm-empty">
                    {isEl ? 'Δεν βρέθηκαν επίπεδα.' : 'No matching layers.'}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>

        {/* Footer: Export Sync + Bulk Actions */}
        <div className="cad-lm-footer">
          <label className="cad-lm-export-chk">
            <input
              id="chkCadLayersExportSync"
              type="checkbox"
              checked={layerState.applyToExports}
              onChange={(e) =>
                onDispatchLayer({ type: 'TOGGLE_APPLY_TO_EXPORTS', enabled: e.target.checked })
              }
            />
            <span>
              {isEl
                ? 'Εφαρμογή κατάστασης επιπέδων στις εξαγωγές PDF, SVG & AutoCAD DXF'
                : 'Apply layer visibility, plot flags, opacity & colors to PDF, SVG & AutoCAD DXF exports'}
            </span>
          </label>
          <div className="cad-lm-footer-btns">
            <button
              type="button"
              className="btn btn-secondary btn-xs"
              onClick={() => onDispatchLayer({ type: 'SHOW_ALL' })}
            >
              {isEl ? 'Εμφάνιση Όλων' : 'Show All'}
            </button>
            <button
              type="button"
              className="btn btn-secondary btn-xs"
              onClick={() => onDispatchLayer({ type: 'UNLOCK_ALL' })}
            >
              {isEl ? 'Ξεκλείδωμα Όλων' : 'Unlock All'}
            </button>
            <button
              type="button"
              className="btn btn-secondary btn-xs"
              onClick={() => onDispatchLayer({ type: 'RESET_ALL' })}
            >
              {isEl ? 'Επαναφορά Προεπ.' : 'Reset Defaults'}
            </button>
            <button type="button" className="btn btn-primary btn-xs" onClick={onClose}>
              {isEl ? 'Ολοκλήρωση' : 'Done'}
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
