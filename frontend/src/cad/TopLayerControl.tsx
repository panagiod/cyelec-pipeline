import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { IconChevronDown, IconLayers } from '../components/CadIcons'
import type { CadLayerGroup, CadLayerManagerState } from '../types/cyelec'
import {
  IconEye,
  IconEyeOff,
  IconFadeArch,
  IconIsolate,
  IconLock,
  IconPlus,
  IconUnlock,
} from './LayerIcons'
import {
  LAYER_GROUP_LABELS,
  type CadLayerAction,
  countModifiedLayers,
} from './layers'

const GROUP_ORDER: CadLayerGroup[] = ['custom', 'devices', 'wiring', 'arch', 'sheet']

export interface TopLayerControlProps {
  uiLang: 'en' | 'el'
  layerState: CadLayerManagerState
  entityCounts: Record<string, number>
  selectedDeviceLayerId?: string | null
  onDispatchLayer: (action: CadLayerAction) => void
  onOpenLayerManager: () => void
}

/**
 * AutoCAD-style docked Top Ribbon Layer Strip:
 * - Active Working Layer dropdown with inline Eye, Padlock, and Isolate controls
 * - 1-click Layer Properties Manager button
 * - 1-click Isolate / Unisolate (LAYISO) button
 * - 1-click Fade Architecture (35%) button
 */
export function TopLayerControl({
  uiLang,
  layerState,
  entityCounts,
  selectedDeviceLayerId,
  onDispatchLayer,
  onOpenLayerManager,
}: TopLayerControlProps) {
  const isEl = uiLang === 'el'
  const [open, setOpen] = useState(false)
  const [filter, setFilter] = useState('')
  const [popoverPos, setPopoverPos] = useState<{ top: number; left: number; maxHeight: number }>({
    top: 96,
    left: 16,
    maxHeight: 420,
  })
  const wrapRef = useRef<HTMLDivElement | null>(null)
  const triggerBtnRef = useRef<HTMLButtonElement | null>(null)
  const popoverRef = useRef<HTMLDivElement | null>(null)

  const updatePopoverPosition = useCallback(() => {
    const btn = triggerBtnRef.current
    if (!btn) return
    const rect = btn.getBoundingClientRect()
    const popWidth = 356
    const margin = 8
    const vw = typeof window !== 'undefined' ? window.innerWidth : 1280
    const vh = typeof window !== 'undefined' ? window.innerHeight : 800
    const left = Math.max(margin, Math.min(rect.left, vw - popWidth - margin))
    const top = Math.min(rect.bottom + 4, vh - 180)
    const maxHeight = Math.max(200, Math.min(460, vh - top - 16))
    setPopoverPos({ top, left, maxHeight })
  }, [])

  useLayoutEffect(() => {
    if (!open) return
    updatePopoverPosition()
  }, [open, updatePopoverPosition])

  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      const target = e.target as Node
      if (
        wrapRef.current?.contains(target) ||
        popoverRef.current?.contains(target)
      ) {
        return
      }
      setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false)
    }
    const onReposition = () => updatePopoverPosition()
    window.addEventListener('mousedown', onDown)
    window.addEventListener('keydown', onKey)
    window.addEventListener('resize', onReposition)
    window.addEventListener('scroll', onReposition, true)
    return () => {
      window.removeEventListener('mousedown', onDown)
      window.removeEventListener('keydown', onKey)
      window.removeEventListener('resize', onReposition)
      window.removeEventListener('scroll', onReposition, true)
    }
  }, [open, updatePopoverPosition])

  const activeLayer = useMemo(
    () =>
      layerState.activeLayerId === 'auto'
        ? null
        : layerState.layers.find((l) => l.id === layerState.activeLayerId) ?? null,
    [layerState.activeLayerId, layerState.layers],
  )

  const modifiedCount = useMemo(() => countModifiedLayers(layerState), [layerState])

  const groupedLayers = useMemo(() => {
    const q = filter.trim().toLowerCase()
    const filtered = layerState.layers.filter((l) => {
      if (!q) return true
      return (
        l.code.toLowerCase().includes(q) ||
        l.labelEn.toLowerCase().includes(q) ||
        l.labelEl.toLowerCase().includes(q)
      )
    })
    return GROUP_ORDER.map((group) => ({
      group,
      items: filtered.filter((l) => l.group === group),
    })).filter((g) => g.items.length > 0)
  }, [filter, layerState.layers])

  const isolateTargetId =
    selectedDeviceLayerId ||
    (layerState.activeLayerId !== 'auto' ? layerState.activeLayerId : 'e_lighting')

  const isIsolated = Boolean(layerState.isolatedLayerId)
  const isolatedLayer = layerState.isolatedLayerId
    ? layerState.layers.find((l) => l.id === layerState.isolatedLayerId)
    : null

  return (
    <div className="rb-layer-strip" ref={wrapRef}>
      <div className="rb-layer-stack">
        <button
          ref={triggerBtnRef}
          id="cadActiveLayerBtn"
          type="button"
          className={`rb-layer-combo ${open ? 'is-open' : ''} ${activeLayer?.locked ? 'is-locked' : ''}`}
          aria-haspopup="listbox"
          aria-expanded={open}
          title={
            isEl
              ? 'Ενεργό Επίπεδο CAD — κλικ για αλλαγή, απόκρυψη ή κλείδωμα επιπέδων'
              : 'Active CAD Layer — click to switch current layer or toggle visibility/lock'
          }
          onClick={() => setOpen((v) => !v)}
        >
          <span
            className="rb-layer-swatch"
            style={{ background: activeLayer ? activeLayer.color : '#0c5ca8' }}
          />
          <span className="rb-layer-code mono">
            {activeLayer ? activeLayer.code : isEl ? 'AUTO' : 'AUTO'}
          </span>
          <span className="rb-layer-name">
            {activeLayer
              ? isEl
                ? activeLayer.labelEl
                : activeLayer.labelEn
              : isEl
                ? 'Αυτόματο (ανά σύμβολο)'
                : 'Auto by Symbol'}
          </span>
          {activeLayer?.locked && <IconLock size={11} className="rb-layer-lock-ico" />}
          <IconChevronDown size={11} className="rb-layer-caret" />
        </button>

        <div className="rb-layer-quick-row">
          <button
            id="btnToggleLayerIsolate"
            type="button"
            className={`rb-mini-btn ${isIsolated ? 'is-active' : ''}`}
            aria-pressed={isIsolated}
            title={
              isIsolated
                ? isEl
                  ? `Αναίρεση απομόνωσης επιπέδου (${isolatedLayer?.code ?? ''})`
                  : `Unisolate layers (currently ${isolatedLayer?.code ?? ''})`
                : isEl
                  ? 'Απομόνωση ενεργού/επιλεγμένου επιπέδου (LAYISO)'
                  : 'Isolate active or selected device layer (LAYISO)'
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
            className={`rb-mini-btn ${layerState.archFaded ? 'is-active' : ''}`}
            aria-pressed={layerState.archFaded}
            title={
              isEl
                ? 'Εξασθένηση αρχιτεκτονικού υποβάθρου στο 35% για καθαρή ηλεκτρ. σχεδίαση'
                : 'Fade architectural underlay & walls to 35% so electrical work stands out'
            }
            onClick={() => onDispatchLayer({ type: 'TOGGLE_FADE_ARCH' })}
          >
            <IconFadeArch size={11} />
            <span>{isEl ? 'Υπόβ. 35%' : 'Fade Arch'}</span>
          </button>
        </div>
      </div>

      <button
        id="btnOpenLayerManager"
        type="button"
        className={`rb-tile ${modifiedCount > 0 ? 'tone-accent' : ''}`}
        title={
          isEl
            ? 'Διαχειριστής Ιδιοτήτων Επιπέδων CAD (Show/Hide, Lock, Opacity, Color, Custom Layers)'
            : 'Open CAD Layer Properties Manager (Visibility, Lock, Opacity, Color, Custom Layers)'
        }
        onClick={() => {
          setOpen(false)
          onOpenLayerManager()
        }}
      >
        <span className="rb-tile-ico" aria-hidden="true">
          <IconLayers size={18} />
        </span>
        <span className="rb-tile-lbl">{isEl ? 'Επίπεδα' : 'Layers'}</span>
        <span className="rb-tile-sub mono">
          {modifiedCount > 0 ? `${modifiedCount} mod` : `${layerState.layers.length}`}
        </span>
      </button>

      {open &&
        typeof document !== 'undefined' &&
        createPortal(
          <div
            ref={popoverRef}
            id="cadLayerQuickPopover"
            className="rb-layer-popover"
            role="dialog"
            aria-label={isEl ? 'Γρήγορη Επιλογή Επιπέδου CAD' : 'Quick CAD Layer Switcher'}
            style={{
              position: 'fixed',
              top: `${popoverPos.top}px`,
              left: `${popoverPos.left}px`,
              maxHeight: `${popoverPos.maxHeight}px`,
            }}
          >
            <div className="rb-lp-top">
              <input
                type="search"
                className="rb-lp-search"
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
                placeholder={isEl ? 'Αναζήτηση επιπέδου (π.χ. E-LITE)…' : 'Filter layers (E-LITE, A-WALL)…'}
                autoFocus
              />
              <button
                type="button"
                className="btn btn-xs btn-secondary"
                onClick={() => {
                  setOpen(false)
                  onOpenLayerManager()
                }}
              >
                <IconPlus size={11} /> {isEl ? 'Διαχείριση…' : 'Manager…'}
              </button>
            </div>

            <div className="rb-lp-list" role="listbox">
              <div
                className={`rb-lp-row is-auto ${layerState.activeLayerId === 'auto' ? 'is-current' : ''}`}
              >
                <button
                  type="button"
                  className="rb-lp-pick"
                  onClick={() => {
                    onDispatchLayer({ type: 'SET_ACTIVE_LAYER', layerId: 'auto' })
                    setOpen(false)
                  }}
                >
                  <span className="rb-layer-swatch" style={{ background: '#0c5ca8' }} />
                  <span className="rb-lp-code mono">AUTO</span>
                  <span className="rb-lp-name">
                    {isEl ? 'Αυτόματη Ανάθεση ανά Σύμβολο' : 'Auto-Assign Layer by Symbol'}
                  </span>
                </button>
              </div>

              {groupedLayers.map(({ group, items }) => (
                <div key={group} className="rb-lp-group">
                  <div className="rb-lp-group-hdr">
                    {isEl ? LAYER_GROUP_LABELS[group].el : LAYER_GROUP_LABELS[group].en}
                  </div>
                  {items.map((lyr) => {
                    const isCurrent = layerState.activeLayerId === lyr.id
                    const isSolo = layerState.isolatedLayerId === lyr.id
                    const cnt = entityCounts[lyr.id] ?? 0
                    return (
                      <div
                        key={lyr.id}
                        className={`rb-lp-row ${isCurrent ? 'is-current' : ''} ${!lyr.visible ? 'is-off' : ''} ${lyr.locked ? 'is-locked' : ''}`}
                        data-quick-layer-id={lyr.id}
                      >
                        <button
                          type="button"
                          className="rb-lp-ico-btn"
                          title={lyr.visible ? (isEl ? 'Απόκρυψη' : 'Hide') : isEl ? 'Εμφάνιση' : 'Show'}
                          onClick={() => onDispatchLayer({ type: 'TOGGLE_VISIBLE', layerId: lyr.id })}
                        >
                          {lyr.visible ? <IconEye size={12} /> : <IconEyeOff size={12} />}
                        </button>
                        <button
                          type="button"
                          className={`rb-lp-ico-btn ${lyr.locked ? 'is-on' : ''}`}
                          title={lyr.locked ? (isEl ? 'Ξεκλείδωμα' : 'Unlock') : isEl ? 'Κλείδωμα' : 'Lock'}
                          onClick={() => onDispatchLayer({ type: 'TOGGLE_LOCK', layerId: lyr.id })}
                        >
                          {lyr.locked ? <IconLock size={12} /> : <IconUnlock size={12} />}
                        </button>
                        <button
                          type="button"
                          className={`rb-lp-ico-btn ${isSolo ? 'is-on' : ''}`}
                          title={isSolo ? (isEl ? 'Επαναφορά' : 'Unisolate') : isEl ? 'Απομόνωση (Solo)' : 'Isolate (Solo)'}
                          onClick={() =>
                            onDispatchLayer({ type: 'ISOLATE_LAYER', layerId: lyr.id, mode: 'fade' })
                          }
                        >
                          <IconIsolate size={12} />
                        </button>
                        <button
                          type="button"
                          className="rb-lp-pick"
                          onClick={() => {
                            onDispatchLayer({ type: 'SET_ACTIVE_LAYER', layerId: lyr.id })
                            setOpen(false)
                          }}
                        >
                          <span className="rb-layer-swatch" style={{ background: lyr.color }} />
                          <span className="rb-lp-code mono">{lyr.code}</span>
                          <span className="rb-lp-name">{isEl ? lyr.labelEl : lyr.labelEn}</span>
                          {cnt > 0 && <span className="rb-lp-cnt mono">{cnt}</span>}
                        </button>
                      </div>
                    )
                  })}
                </div>
              ))}
            </div>

            <div className="rb-lp-foot">
              <button
                type="button"
                className="btn btn-xs btn-secondary"
                onClick={() => onDispatchLayer({ type: 'SHOW_ALL' })}
              >
                {isEl ? 'Εμφάνιση Όλων' : 'Show All'}
              </button>
              <button
                type="button"
                className="btn btn-xs btn-secondary"
                onClick={() => onDispatchLayer({ type: 'UNLOCK_ALL' })}
              >
                {isEl ? 'Ξεκλείδωμα Όλων' : 'Unlock All'}
              </button>
              <button
                type="button"
                className="btn btn-xs btn-secondary"
                onClick={() => onDispatchLayer({ type: 'RESET_ALL' })}
              >
                {isEl ? 'Επαναφορά' : 'Reset'}
              </button>
            </div>
          </div>,
          document.body,
        )}
    </div>
  )
}
