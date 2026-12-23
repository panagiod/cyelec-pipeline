import {
  useEffect,
  useLayoutEffect,
  useRef,
  type Dispatch,
  type SetStateAction,
} from 'react'
import type {
  CadDrawerMode,
  CadOverridesState,
  CadSelection,
  CadTool,
  CustomDeviceDraft,
  DraftingAids,
  MeasureMode,
  PlacedDeviceModel,
  SolvePreviewEnvelope,
  WorkbenchTabId,
} from '../types/cyelec'
import { normalizeAngleDeg } from '../utils/cadGeometry'
import { resolveShortcutKey } from '../utils/shortcuts'

export interface UseCadKeyboardShortcutsOptions {
  activeTab: WorkbenchTabId
  activeTool: CadTool
  measureMode: MeasureMode
  copySourceDeviceId: string | null
  selection: CadSelection
  selectedDeviceIds: string[]
  focusedRoomId: string | null
  draftingAids: DraftingAids
  result: SolvePreviewEnvelope | null
  overrides: CadOverridesState
  customById: Map<string, CustomDeviceDraft>
  placedById: Map<string, PlacedDeviceModel>
  filterUnlockedIds: (ids: string[]) => string[]
  onUndo: () => void
  onRedo: () => void
  onDeleteDevice: (deviceId: string) => void
  onDeleteDevicesBatch: (deviceIds: string[]) => void
  onMoveDevicesBatch: (
    moves: Record<string, [number, number]>,
    opts?: { coalesceKey?: string; timestampMs?: number },
  ) => void
  onSetDevicesRotationBatch: (rotations: Record<string, number | null>) => void
  onDismissModals: () => void
  onFocusRoom: (roomId: string | null) => void
  setActiveTool: Dispatch<SetStateAction<CadTool>>
  setCadDrawer: Dispatch<SetStateAction<CadDrawerMode>>
  setRelocateMode: Dispatch<SetStateAction<boolean>>
  setCopySourceDeviceId: Dispatch<SetStateAction<string | null>>
  setSelectedDeviceIds: Dispatch<SetStateAction<string[]>>
  setSelection: Dispatch<SetStateAction<CadSelection>>
  setDraftingAids: Dispatch<SetStateAction<DraftingAids>>
  setArrayCount: Dispatch<SetStateAction<number>>
  setPlaceAngleDeg: Dispatch<SetStateAction<number | null>>
}

/**
 * Global CAD keyboard shortcut handler backed by a ref so the `window` keydown
 * listener is attached once on mount and never churns on state changes.
 *
 * Handles:
 * - Escape: dismiss modals & reset active CAD tool to select
 * - Ctrl/Cmd+Z / Shift+Z / Y: undo / redo
 * - Alt+ArrowLeft / Alt+ArrowRight: step rooms in Per-Room Focus Mode
 * - F3 / F7 / F8 / F9: AutoCAD drafting aids (OSNAP / Grid / Ortho / Snap)
 * - Delete / Backspace: remove selected device(s)
 * - Arrow keys (+ Shift 5x): coalesced 300 ms device nudge
 * - [ / ]: adjust array count; V/H/A/G/M/C/X/K/L/R: CAD tools; Q/E/F/O: rotate/auto-orient
 */
export function useCadKeyboardShortcuts(opts: UseCadKeyboardShortcutsOptions): void {
  const keyHandlerRef = useRef<(e: KeyboardEvent) => void>(() => {})

  useLayoutEffect(() => {
    keyHandlerRef.current = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        opts.onDismissModals()
        opts.setRelocateMode(false)
        opts.setCopySourceDeviceId(null)
        opts.setSelectedDeviceIds((prev) => (prev.length ? [] : prev))
        opts.setActiveTool('select')
        return
      }

      const tag = (e.target as HTMLElement | null)?.tagName
      const isTyping = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT'
      const shortcutKey = resolveShortcutKey(e)
      if ((e.ctrlKey || e.metaKey) && shortcutKey === 'z') {
        if (!isTyping) {
          e.preventDefault()
          if (e.shiftKey) opts.onRedo()
          else opts.onUndo()
        }
        return
      }
      if ((e.ctrlKey || e.metaKey) && shortcutKey === 'y') {
        if (!isTyping) {
          e.preventDefault()
          opts.onRedo()
        }
        return
      }
      if (isTyping || opts.activeTab !== 'drawings') return

      // Alt+ArrowLeft / Alt+ArrowRight steps rooms when in Per-Room Focus Mode
      if (
        e.altKey &&
        !e.ctrlKey &&
        !e.metaKey &&
        opts.focusedRoomId &&
        (e.key === 'ArrowLeft' || e.key === 'ArrowRight')
      ) {
        const rooms = opts.result?.result.design.building.rooms ?? []
        if (rooms.length > 0) {
          const flrs = opts.result?.floors?.length
            ? opts.result.floors
            : Object.keys(opts.result?.floor_sheets ?? {})
          const ordered =
            flrs.length >= 2
              ? [...rooms].sort((a, b) => {
                  const fa = flrs.indexOf(a.floor)
                  const fb = flrs.indexOf(b.floor)
                  return (fa < 0 ? 99 : fa) - (fb < 0 ? 99 : fb)
                })
              : rooms
          const curIdx = ordered.findIndex((r) => r.id === opts.focusedRoomId)
          if (curIdx >= 0) {
            e.preventDefault()
            const delta = e.key === 'ArrowRight' ? 1 : -1
            const next = ordered[(curIdx + delta + ordered.length) % ordered.length]
            if (next) opts.onFocusRoom(next.id)
          }
        }
        return
      }

      // AutoCAD standard function keys: F3 OSNAP, F7 Grid, F8 Ortho, F9 Snap
      if (e.key === 'F3') {
        e.preventDefault()
        opts.setDraftingAids((a) => ({ ...a, osnapEnabled: !a.osnapEnabled }))
        return
      }
      if (e.key === 'F7') {
        e.preventDefault()
        opts.setDraftingAids((a) => ({ ...a, gridVisible: !a.gridVisible }))
        return
      }
      if (e.key === 'F8') {
        e.preventDefault()
        opts.setDraftingAids((a) => ({ ...a, orthoEnabled: !a.orthoEnabled }))
        return
      }
      if (e.key === 'F9') {
        e.preventDefault()
        opts.setDraftingAids((a) => ({ ...a, snapEnabled: !a.snapEnabled }))
        return
      }

      // Delete / Backspace removes selected device(s) (except polyline Backspace handled in viewer)
      if (
        (e.key === 'Delete' ||
          (e.key === 'Backspace' &&
            !(opts.activeTool === 'measure' && opts.measureMode === 'polyline'))) &&
        !e.ctrlKey &&
        !e.metaKey
      ) {
        const rawIds =
          opts.selectedDeviceIds.length > 0
            ? opts.selectedDeviceIds
            : opts.selection.kind === 'device'
              ? [opts.selection.deviceId]
              : []
        if (rawIds.length > 0) {
          e.preventDefault()
          const ids = opts.filterUnlockedIds(rawIds)
          if (ids.length === 0) return
          const firstId = ids[0]
          if (!firstId) return
          if (ids.length === 1) opts.onDeleteDevice(firstId)
          else opts.onDeleteDevicesBatch(ids)
          opts.setSelectedDeviceIds([])
          opts.setSelection({ kind: 'none' })
        }
        return
      }

      // Arrow keys nudge selected device(s) by gridStepMm (or 50 mm; Shift = 5×), coalesced over 300 ms
      if (
        (e.key === 'ArrowLeft' ||
          e.key === 'ArrowRight' ||
          e.key === 'ArrowUp' ||
          e.key === 'ArrowDown') &&
        !e.ctrlKey &&
        !e.metaKey &&
        !e.altKey
      ) {
        const rawIds =
          opts.selectedDeviceIds.length > 0
            ? opts.selectedDeviceIds
            : opts.selection.kind === 'device'
              ? [opts.selection.deviceId]
              : []
        if (rawIds.length > 0 && opts.result) {
          e.preventDefault()
          const ids = opts.filterUnlockedIds(rawIds)
          if (ids.length === 0) return
          const base = opts.draftingAids.snapEnabled ? opts.draftingAids.gridStepMm : 50
          const step = e.shiftKey ? base * 5 : base
          const dx = e.key === 'ArrowLeft' ? -step : e.key === 'ArrowRight' ? step : 0
          const dy = e.key === 'ArrowUp' ? step : e.key === 'ArrowDown' ? -step : 0
          const moves: Record<string, [number, number]> = {}
          for (const id of ids) {
            const moved = opts.overrides.movedDevicesMm[id]
            const custom = opts.customById.get(id)
            const placed = opts.placedById.get(id)
            const cx = moved ? moved[0] : custom ? custom.x_mm : placed?.location_mm.x_mm
            const cy = moved ? moved[1] : custom ? custom.y_mm : placed?.location_mm.y_mm
            if (cx !== undefined && cy !== undefined) {
              moves[id] = [Math.round(cx + dx), Math.round(cy + dy)]
            }
          }
          if (Object.keys(moves).length > 0) {
            opts.onMoveDevicesBatch(moves, {
              coalesceKey: `arrow_nudge:${ids.join(',')}`,
              timestampMs: Date.now(),
            })
          }
        }
        return
      }

      if (!e.ctrlKey && !e.metaKey && !e.altKey) {
        if (opts.activeTool === 'array' && shortcutKey === '[') {
          opts.setArrayCount((n) => Math.max(2, n - 1))
          return
        }
        if (opts.activeTool === 'array' && shortcutKey === ']') {
          opts.setArrayCount((n) => Math.min(12, n + 1))
          return
        }
        const k = shortcutKey
        if (k === 'v') {
          opts.setRelocateMode(false)
          opts.setActiveTool('select')
        } else if (k === 'h') {
          opts.setRelocateMode(false)
          opts.setActiveTool('pan')
        } else if (k === 'a') {
          opts.setRelocateMode(false)
          opts.setActiveTool('place')
          opts.setCadDrawer('cad')
        } else if (k === 'g') {
          opts.setRelocateMode(false)
          opts.setActiveTool('array')
          opts.setCadDrawer('cad')
        } else if (k === 'm') {
          opts.setRelocateMode(false)
          opts.setActiveTool('move')
        } else if (k === 'c') {
          opts.setRelocateMode(false)
          opts.setActiveTool('copy')
          if (opts.selection.kind === 'device') opts.setCopySourceDeviceId(opts.selection.deviceId)
        } else if (k === 'x') {
          opts.setRelocateMode(false)
          opts.setActiveTool('erase')
        } else if (k === 'k') {
          opts.setRelocateMode(false)
          opts.setActiveTool('circuit_brush')
        } else if (k === 'l') {
          opts.setRelocateMode(false)
          opts.setActiveTool('switch_link')
        } else if (k === 'r') {
          opts.setRelocateMode(false)
          opts.setActiveTool('measure')
        } else if (k === 'q' || k === 'e' || k === 'f' || k === 'o') {
          const isPlacing =
            opts.activeTool === 'place' ||
            opts.activeTool === 'array' ||
            (opts.activeTool === 'copy' && Boolean(opts.copySourceDeviceId))
          const step = e.shiftKey ? 45 : 90
          const delta = k === 'q' ? step : k === 'e' ? -step : 180
          if (isPlacing) {
            e.preventDefault()
            if (k === 'o') {
              opts.setPlaceAngleDeg(null)
            } else {
              opts.setPlaceAngleDeg((prev) => normalizeAngleDeg((prev ?? 0) + delta))
            }
          } else {
            const rawIds =
              opts.selectedDeviceIds.length > 0
                ? opts.selectedDeviceIds
                : opts.selection.kind === 'device'
                  ? [opts.selection.deviceId]
                  : []
            if (rawIds.length > 0) {
              e.preventDefault()
              const ids = opts.filterUnlockedIds(rawIds)
              if (ids.length === 0) return
              if (k === 'o') {
                const map: Record<string, number | null> = {}
                for (const id of ids) map[id] = null
                opts.onSetDevicesRotationBatch(map)
              } else {
                const map: Record<string, number | null> = {}
                for (const id of ids) {
                  const cur =
                    opts.overrides.deviceRotationOverridesDeg[id] ??
                    opts.customById.get(id)?.wall_angle_deg ??
                    opts.placedById.get(id)?.wall_angle_deg ??
                    0
                  map[id] = normalizeAngleDeg(cur + delta)
                }
                opts.onSetDevicesRotationBatch(map)
              }
            }
          }
        }
      }
    }
  })

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => keyHandlerRef.current(e)
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])
}
