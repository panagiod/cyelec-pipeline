import { useCallback, useMemo, useReducer } from 'react'
import type {
  AnchorTarget,
  CadOverridesState,
  CircuitOverrideDraft,
  CustomCircuitDraft,
  CustomDeviceDraft,
  CustomSubBoardDraft,
  RoomType,
} from '../types/cyelec'

export const EMPTY_CAD_OVERRIDES: CadOverridesState = {
  circuitOverrides: {},
  customSubBoards: [],
  deletedSubBoardIds: [],
  customCircuits: [],
  deletedCircuitIds: [],
  roomTypeOverrides: {},
  roomCeilingOverridesMm: {},
  anchorOverrides: {},
  customDevices: [],
  movedDevicesMm: {},
  deletedDeviceIds: [],
  deviceCircuitOverrides: {},
  deviceRotationOverridesDeg: {},
  switchGroupOverrides: {},
  deviceLayerOverrides: {},
}

export interface CadOverridesHistory {
  past: CadOverridesState[]
  present: CadOverridesState
  future: CadOverridesState[]
  lastCoalesceKey?: string
  lastCoalesceAtMs?: number
}

export const INITIAL_CAD_HISTORY: CadOverridesHistory = {
  past: [],
  present: EMPTY_CAD_OVERRIDES,
  future: [],
}

export type CadOverrideAction =
  | { type: 'PATCH_CIRCUIT'; circuitId: string; patch: Partial<CircuitOverrideDraft> }
  | { type: 'ADD_CUSTOM_SUB_BOARD'; subBoard: CustomSubBoardDraft }
  | { type: 'DELETE_SUB_BOARD'; boardId: string }
  | { type: 'ADD_CUSTOM_CIRCUIT'; circuit: CustomCircuitDraft }
  | { type: 'DELETE_CIRCUIT'; circuitId: string }
  | { type: 'SET_ROOM_TYPE'; roomId: string; roomType: RoomType | null }
  | { type: 'SET_ROOM_CEILING'; roomId: string; ceilingMm: number | null }
  | { type: 'SET_ANCHOR'; anchor: AnchorTarget; coords: [number, number] }
  | { type: 'ADD_CUSTOM_DEVICE'; device: CustomDeviceDraft; layerId?: string }
  | { type: 'ADD_CUSTOM_DEVICES_BATCH'; devices: CustomDeviceDraft[]; layerId?: string }
  | {
      type: 'MOVE_DEVICE'
      deviceId: string
      coords: [number, number]
      coalesceKey?: string
      timestampMs?: number
    }
  | {
      type: 'MOVE_DEVICES_BATCH'
      moves: Record<string, [number, number]>
      coalesceKey?: string
      timestampMs?: number
    }
  | { type: 'DELETE_DEVICE'; deviceId: string }
  | { type: 'DELETE_DEVICES_BATCH'; deviceIds: string[] }
  | { type: 'RESTORE_DEVICE'; deviceId: string }
  | { type: 'REASSIGN_DEVICE_CIRCUIT'; deviceId: string; circuitId: string | null }
  | { type: 'REASSIGN_DEVICES_CIRCUIT_BATCH'; deviceIds: string[]; circuitId: string | null }
  | {
      type: 'SET_DEVICE_ROTATION'
      deviceId: string
      angleDeg: number | null
      coalesceKey?: string
      timestampMs?: number
    }
  | {
      type: 'SET_DEVICES_ROTATION_BATCH'
      rotations: Record<string, number | null>
      coalesceKey?: string
      timestampMs?: number
    }
  | { type: 'SET_SWITCH_GROUP'; deviceId: string; switchGroup: string | null }
  | { type: 'SET_DEVICE_LAYER'; deviceId: string; layerId: string | null }
  | { type: 'SET_DEVICES_LAYER_BATCH'; deviceIds: string[]; layerId: string | null }
  | { type: 'CLEAR_LAYER_ASSIGNMENTS'; layerId: string }
  | { type: 'UNDO' }
  | { type: 'REDO' }
  | { type: 'RESET_ALL' }

const MAX_HISTORY = 40
const COALESCE_WINDOW_MS = 300

function pushHistory(
  state: CadOverridesHistory,
  nextPresent: CadOverridesState,
  coalesceKey?: string,
  timestampMs?: number,
): CadOverridesHistory {
  if (
    coalesceKey &&
    timestampMs !== undefined &&
    state.lastCoalesceKey === coalesceKey &&
    state.lastCoalesceAtMs !== undefined &&
    timestampMs - state.lastCoalesceAtMs >= 0 &&
    timestampMs - state.lastCoalesceAtMs <= COALESCE_WINDOW_MS &&
    state.past.length > 0
  ) {
    return {
      past: state.past,
      present: nextPresent,
      future: [],
      lastCoalesceKey: coalesceKey,
      lastCoalesceAtMs: timestampMs,
    }
  }
  return {
    past: [...state.past.slice(-(MAX_HISTORY - 1)), state.present],
    present: nextPresent,
    future: [],
    lastCoalesceKey: coalesceKey,
    lastCoalesceAtMs: timestampMs,
  }
}

function cleanCircuitDraft(draft: CircuitOverrideDraft): CircuitOverrideDraft | null {
  const out: CircuitOverrideDraft = {}
  if (draft.board_id?.trim()) out.board_id = draft.board_id.trim()
  if (draft.description?.trim()) out.description = draft.description.trim()
  if (draft.connected_load_w !== undefined && draft.connected_load_w > 0) {
    out.connected_load_w = draft.connected_load_w
  }
  if (draft.power_factor !== undefined && draft.power_factor > 0.1 && draft.power_factor <= 1.0) {
    out.power_factor = draft.power_factor
  }
  if (draft.phase) out.phase = draft.phase
  if (draft.grouping_count !== undefined && draft.grouping_count >= 1) {
    out.grouping_count = Math.round(draft.grouping_count)
  }
  if (draft.breaker_in_a !== undefined && draft.breaker_in_a > 0) {
    out.breaker_in_a = draft.breaker_in_a
  }
  if (draft.breaker_curve) out.breaker_curve = draft.breaker_curve
  if (draft.cable_mm2 !== undefined && draft.cable_mm2 > 0) out.cable_mm2 = draft.cable_mm2
  if (draft.length_m !== undefined && draft.length_m > 0) out.length_m = draft.length_m
  if (draft.installation_method) out.installation_method = draft.installation_method
  if (draft.insulation_type) out.insulation_type = draft.insulation_type
  if (draft.conductor_material) out.conductor_material = draft.conductor_material
  if (draft.parallel_runs !== undefined && draft.parallel_runs >= 1 && draft.parallel_runs <= 4) {
    out.parallel_runs = Math.round(draft.parallel_runs)
  }
  if (draft.motor_starting_mode) out.motor_starting_mode = draft.motor_starting_mode
  if (
    draft.harmonic_3rd_pct !== undefined &&
    draft.harmonic_3rd_pct >= 0 &&
    draft.harmonic_3rd_pct <= 100
  ) {
    out.harmonic_3rd_pct = draft.harmonic_3rd_pct
  }
  return Object.keys(out).length > 0 ? out : null
}

function shallowEqualRecord(
  a: Record<string, unknown> | undefined,
  b: Record<string, unknown> | undefined,
): boolean {
  if (a === b) return true
  if (!a || !b) return false
  const ka = Object.keys(a)
  const kb = Object.keys(b)
  if (ka.length !== kb.length) return false
  for (const k of ka) {
    if (a[k] !== b[k]) return false
  }
  return true
}

export function cadOverridesReducer(
  state: CadOverridesHistory,
  action: CadOverrideAction,
): CadOverridesHistory {
  const cur = state.present
  switch (action.type) {
    case 'UNDO': {
      if (state.past.length === 0) return state
      const previous = state.past[state.past.length - 1]
      return {
        past: state.past.slice(0, -1),
        present: previous,
        future: [state.present, ...state.future.slice(0, MAX_HISTORY - 1)],
      }
    }
    case 'REDO': {
      if (state.future.length === 0) return state
      const next = state.future[0]
      return {
        past: [...state.past.slice(-(MAX_HISTORY - 1)), state.present],
        present: next,
        future: state.future.slice(1),
      }
    }
    case 'RESET_ALL': {
      if (countPendingOverrides(cur) === 0 && state.past.length === 0 && state.future.length === 0) {
        return state
      }
      return INITIAL_CAD_HISTORY
    }
    case 'PATCH_CIRCUIT': {
      const prevEntry = cur.circuitOverrides[action.circuitId]
      const merged: CircuitOverrideDraft = {
        ...(prevEntry ?? {}),
        ...action.patch,
      }
      const cleaned = cleanCircuitDraft(merged)
      if (!cleaned && prevEntry === undefined) return state
      if (
        cleaned &&
        prevEntry &&
        shallowEqualRecord(
          cleaned as unknown as Record<string, unknown>,
          prevEntry as unknown as Record<string, unknown>,
        )
      ) {
        return state
      }
      const nextMap = { ...cur.circuitOverrides }
      if (cleaned) nextMap[action.circuitId] = cleaned
      else delete nextMap[action.circuitId]
      return pushHistory(state, { ...cur, circuitOverrides: nextMap })
    }
    case 'ADD_CUSTOM_SUB_BOARD': {
      const bid = action.subBoard.board_id.trim()
      if (!bid || cur.customSubBoards.some((b) => b.board_id === bid)) return state
      return pushHistory(state, {
        ...cur,
        customSubBoards: [...cur.customSubBoards, { ...action.subBoard, board_id: bid }],
        deletedSubBoardIds: cur.deletedSubBoardIds.filter((id) => id !== bid),
      })
    }
    case 'DELETE_SUB_BOARD': {
      const isCustom = cur.customSubBoards.some((b) => b.board_id === action.boardId)
      if (isCustom) {
        return pushHistory(state, {
          ...cur,
          customSubBoards: cur.customSubBoards.filter((b) => b.board_id !== action.boardId),
          customCircuits: cur.customCircuits.filter((c) => c.board_id !== action.boardId),
        })
      }
      if (cur.deletedSubBoardIds.includes(action.boardId)) return state
      return pushHistory(state, {
        ...cur,
        deletedSubBoardIds: [...cur.deletedSubBoardIds, action.boardId],
      })
    }
    case 'ADD_CUSTOM_CIRCUIT': {
      const cid = action.circuit.circuit_id.trim()
      if (!cid || cur.customCircuits.some((c) => c.circuit_id === cid)) return state
      return pushHistory(state, {
        ...cur,
        customCircuits: [...cur.customCircuits, { ...action.circuit, circuit_id: cid }],
        deletedCircuitIds: cur.deletedCircuitIds.filter((id) => id !== cid),
      })
    }
    case 'DELETE_CIRCUIT': {
      const isCustom = cur.customCircuits.some((c) => c.circuit_id === action.circuitId)
      if (isCustom) {
        const nextMap = { ...cur.circuitOverrides }
        delete nextMap[action.circuitId]
        return pushHistory(state, {
          ...cur,
          customCircuits: cur.customCircuits.filter((c) => c.circuit_id !== action.circuitId),
          circuitOverrides: nextMap,
        })
      }
      if (cur.deletedCircuitIds.includes(action.circuitId)) return state
      const nextMap = { ...cur.circuitOverrides }
      delete nextMap[action.circuitId]
      return pushHistory(state, {
        ...cur,
        circuitOverrides: nextMap,
        deletedCircuitIds: [...cur.deletedCircuitIds, action.circuitId],
      })
    }
    case 'SET_ROOM_TYPE': {
      const prev = cur.roomTypeOverrides[action.roomId]
      if (!action.roomType) {
        if (prev === undefined) return state
      } else if (prev === action.roomType) {
        return state
      }
      const nextMap = { ...cur.roomTypeOverrides }
      if (!action.roomType) delete nextMap[action.roomId]
      else nextMap[action.roomId] = action.roomType
      return pushHistory(state, { ...cur, roomTypeOverrides: nextMap })
    }
    case 'SET_ROOM_CEILING': {
      const prev = cur.roomCeilingOverridesMm[action.roomId]
      const nextVal =
        action.ceilingMm === null || !Number.isFinite(action.ceilingMm)
          ? undefined
          : Math.min(12000, Math.max(2000, Math.round(action.ceilingMm)))
      if (prev === nextVal) return state
      const nextMap = { ...cur.roomCeilingOverridesMm }
      if (nextVal === undefined) delete nextMap[action.roomId]
      else nextMap[action.roomId] = nextVal
      return pushHistory(state, { ...cur, roomCeilingOverridesMm: nextMap })
    }
    case 'SET_ANCHOR': {
      const prev = cur.anchorOverrides[action.anchor]
      if (prev && prev[0] === action.coords[0] && prev[1] === action.coords[1]) return state
      return pushHistory(state, {
        ...cur,
        anchorOverrides: { ...cur.anchorOverrides, [action.anchor]: action.coords },
      })
    }
    case 'ADD_CUSTOM_DEVICE': {
      const nextLyr =
        action.layerId && action.layerId !== 'auto'
          ? { ...cur.deviceLayerOverrides, [action.device.device_id]: action.layerId }
          : cur.deviceLayerOverrides
      return pushHistory(state, {
        ...cur,
        customDevices: [...cur.customDevices, action.device],
        deviceLayerOverrides: nextLyr,
      })
    }
    case 'ADD_CUSTOM_DEVICES_BATCH': {
      if (action.devices.length === 0) return state
      const nextLyr =
        action.layerId && action.layerId !== 'auto'
          ? {
              ...cur.deviceLayerOverrides,
              ...Object.fromEntries(
                action.devices.map((d) => [d.device_id, action.layerId as string]),
              ),
            }
          : cur.deviceLayerOverrides
      return pushHistory(state, {
        ...cur,
        customDevices: [...cur.customDevices, ...action.devices],
        deviceLayerOverrides: nextLyr,
      })
    }
    case 'MOVE_DEVICE': {
      const customTarget = cur.customDevices.find((d) => d.device_id === action.deviceId)
      if (customTarget) {
        if (customTarget.x_mm === action.coords[0] && customTarget.y_mm === action.coords[1]) {
          return state
        }
        return pushHistory(
          state,
          {
            ...cur,
            customDevices: cur.customDevices.map((d) =>
              d.device_id === action.deviceId
                ? { ...d, x_mm: action.coords[0], y_mm: action.coords[1] }
                : d,
            ),
          },
          action.coalesceKey,
          action.timestampMs,
        )
      }
      const prev = cur.movedDevicesMm[action.deviceId]
      if (prev && prev[0] === action.coords[0] && prev[1] === action.coords[1]) return state
      return pushHistory(
        state,
        {
          ...cur,
          movedDevicesMm: { ...cur.movedDevicesMm, [action.deviceId]: action.coords },
        },
        action.coalesceKey,
        action.timestampMs,
      )
    }
    case 'MOVE_DEVICES_BATCH': {
      const entries = Object.entries(action.moves)
      if (entries.length === 0) return state
      const customById = new Map(cur.customDevices.map((d) => [d.device_id, d]))
      const nextMoved = { ...cur.movedDevicesMm }
      let changedCustom = false
      let changedMoved = false
      for (const [id, coords] of entries) {
        const customDev = customById.get(id)
        if (customDev) {
          if (customDev.x_mm !== coords[0] || customDev.y_mm !== coords[1]) changedCustom = true
        } else {
          const prev = nextMoved[id]
          if (!prev || prev[0] !== coords[0] || prev[1] !== coords[1]) {
            nextMoved[id] = coords
            changedMoved = true
          }
        }
      }
      if (!changedCustom && !changedMoved) return state
      const nextCustom = changedCustom
        ? cur.customDevices.map((d) => {
            const c = action.moves[d.device_id]
            return c ? { ...d, x_mm: c[0], y_mm: c[1] } : d
          })
        : cur.customDevices
      return pushHistory(
        state,
        {
          ...cur,
          customDevices: nextCustom,
          movedDevicesMm: nextMoved,
        },
        action.coalesceKey,
        action.timestampMs,
      )
    }
    case 'DELETE_DEVICE': {
      const isCustom = cur.customDevices.some((d) => d.device_id === action.deviceId)
      if (isCustom) {
        const nextReassign = { ...cur.deviceCircuitOverrides }
        delete nextReassign[action.deviceId]
        const nextSw = { ...cur.switchGroupOverrides }
        delete nextSw[action.deviceId]
        const nextRot = { ...cur.deviceRotationOverridesDeg }
        delete nextRot[action.deviceId]
        const nextLyr = { ...cur.deviceLayerOverrides }
        delete nextLyr[action.deviceId]
        return pushHistory(state, {
          ...cur,
          customDevices: cur.customDevices.filter((d) => d.device_id !== action.deviceId),
          deviceCircuitOverrides: nextReassign,
          deviceRotationOverridesDeg: nextRot,
          switchGroupOverrides: nextSw,
          deviceLayerOverrides: nextLyr,
        })
      }
      if (cur.deletedDeviceIds.includes(action.deviceId)) return state
      const nextMoved = { ...cur.movedDevicesMm }
      delete nextMoved[action.deviceId]
      const nextReassign = { ...cur.deviceCircuitOverrides }
      delete nextReassign[action.deviceId]
      const nextRot = { ...cur.deviceRotationOverridesDeg }
      delete nextRot[action.deviceId]
      const nextSw = { ...cur.switchGroupOverrides }
      delete nextSw[action.deviceId]
      const nextLyr = { ...cur.deviceLayerOverrides }
      delete nextLyr[action.deviceId]
      return pushHistory(state, {
        ...cur,
        movedDevicesMm: nextMoved,
        deviceCircuitOverrides: nextReassign,
        deviceRotationOverridesDeg: nextRot,
        switchGroupOverrides: nextSw,
        deviceLayerOverrides: nextLyr,
        deletedDeviceIds: [...cur.deletedDeviceIds, action.deviceId],
      })
    }
    case 'DELETE_DEVICES_BATCH': {
      const removeSet = new Set(action.deviceIds)
      if (removeSet.size === 0) return state
      const customIds = new Set(cur.customDevices.map((d) => d.device_id))
      const deletedSet = new Set(cur.deletedDeviceIds)
      const nextMoved = { ...cur.movedDevicesMm }
      const nextReassign = { ...cur.deviceCircuitOverrides }
      const nextRot = { ...cur.deviceRotationOverridesDeg }
      const nextSw = { ...cur.switchGroupOverrides }
      const nextLyr = { ...cur.deviceLayerOverrides }
      const nextDeleted = [...cur.deletedDeviceIds]
      let changed = false
      for (const id of removeSet) {
        if (customIds.has(id)) {
          changed = true
        } else if (!deletedSet.has(id)) {
          deletedSet.add(id)
          nextDeleted.push(id)
          changed = true
        }
        if (id in nextMoved) {
          delete nextMoved[id]
          changed = true
        }
        if (id in nextReassign) {
          delete nextReassign[id]
          changed = true
        }
        if (id in nextRot) {
          delete nextRot[id]
          changed = true
        }
        if (id in nextSw) {
          delete nextSw[id]
          changed = true
        }
        if (id in nextLyr) {
          delete nextLyr[id]
          changed = true
        }
      }
      if (!changed) return state
      return pushHistory(state, {
        ...cur,
        customDevices: cur.customDevices.filter((d) => !removeSet.has(d.device_id)),
        movedDevicesMm: nextMoved,
        deviceCircuitOverrides: nextReassign,
        deviceRotationOverridesDeg: nextRot,
        switchGroupOverrides: nextSw,
        deviceLayerOverrides: nextLyr,
        deletedDeviceIds: nextDeleted,
      })
    }
    case 'RESTORE_DEVICE': {
      if (!cur.deletedDeviceIds.includes(action.deviceId)) return state
      return pushHistory(state, {
        ...cur,
        deletedDeviceIds: cur.deletedDeviceIds.filter((id) => id !== action.deviceId),
      })
    }
    case 'REASSIGN_DEVICE_CIRCUIT': {
      const prev = cur.deviceCircuitOverrides[action.deviceId]
      const nextVal = action.circuitId || undefined
      if (prev === nextVal) return state
      const nextMap = { ...cur.deviceCircuitOverrides }
      if (!nextVal) delete nextMap[action.deviceId]
      else nextMap[action.deviceId] = nextVal
      return pushHistory(state, { ...cur, deviceCircuitOverrides: nextMap })
    }
    case 'REASSIGN_DEVICES_CIRCUIT_BATCH': {
      if (action.deviceIds.length === 0) return state
      const nextMap = { ...cur.deviceCircuitOverrides }
      const nextVal = action.circuitId || undefined
      let changed = false
      for (const id of action.deviceIds) {
        if (nextMap[id] !== nextVal) {
          if (!nextVal) delete nextMap[id]
          else nextMap[id] = nextVal
          changed = true
        }
      }
      if (!changed) return state
      return pushHistory(state, { ...cur, deviceCircuitOverrides: nextMap })
    }
    case 'SET_DEVICE_ROTATION': {
      const nextMap = { ...cur.deviceRotationOverridesDeg }
      let nextCustom = cur.customDevices
      let changed = false
      if (action.angleDeg === null || !Number.isFinite(action.angleDeg)) {
        if (action.deviceId in nextMap) {
          delete nextMap[action.deviceId]
          changed = true
        }
        // Also clear initial locked angle on custom devices so backend auto-orients to wall
        if (nextCustom.some((d) => d.device_id === action.deviceId && d.wall_angle_deg !== undefined)) {
          nextCustom = nextCustom.map((d) =>
            d.device_id === action.deviceId ? { ...d, wall_angle_deg: undefined } : d,
          )
          changed = true
        }
      } else {
        const norm = Math.round((((action.angleDeg % 360) + 360) % 360) * 10) / 10
        const finalNorm = norm >= 360 ? 0 : norm
        if (nextMap[action.deviceId] !== finalNorm) {
          nextMap[action.deviceId] = finalNorm
          changed = true
        }
      }
      if (!changed) return state
      return pushHistory(
        state,
        {
          ...cur,
          customDevices: nextCustom,
          deviceRotationOverridesDeg: nextMap,
        },
        action.coalesceKey,
        action.timestampMs,
      )
    }
    case 'SET_DEVICES_ROTATION_BATCH': {
      const entries = Object.entries(action.rotations)
      if (entries.length === 0) return state
      const nextMap = { ...cur.deviceRotationOverridesDeg }
      const clearedCustom = new Set<string>()
      let changed = false
      for (const [id, deg] of entries) {
        if (deg === null || !Number.isFinite(deg)) {
          if (id in nextMap) {
            delete nextMap[id]
            changed = true
          }
          clearedCustom.add(id)
        } else {
          const norm = Math.round((((deg % 360) + 360) % 360) * 10) / 10
          const finalNorm = norm >= 360 ? 0 : norm
          if (nextMap[id] !== finalNorm) {
            nextMap[id] = finalNorm
            changed = true
          }
        }
      }
      let nextCustom = cur.customDevices
      if (
        clearedCustom.size > 0 &&
        cur.customDevices.some((d) => clearedCustom.has(d.device_id) && d.wall_angle_deg !== undefined)
      ) {
        nextCustom = cur.customDevices.map((d) =>
          clearedCustom.has(d.device_id) ? { ...d, wall_angle_deg: undefined } : d,
        )
        changed = true
      }
      if (!changed) return state
      return pushHistory(
        state,
        {
          ...cur,
          customDevices: nextCustom,
          deviceRotationOverridesDeg: nextMap,
        },
        action.coalesceKey,
        action.timestampMs,
      )
    }
    case 'SET_SWITCH_GROUP': {
      const clean = action.switchGroup?.trim() || undefined
      if (cur.switchGroupOverrides[action.deviceId] === clean) return state
      const nextMap = { ...cur.switchGroupOverrides }
      if (!clean) delete nextMap[action.deviceId]
      else nextMap[action.deviceId] = clean
      return pushHistory(state, { ...cur, switchGroupOverrides: nextMap })
    }
    case 'SET_DEVICE_LAYER': {
      const clean = action.layerId?.trim() || undefined
      if (cur.deviceLayerOverrides[action.deviceId] === clean) return state
      const nextMap = { ...cur.deviceLayerOverrides }
      if (!clean || clean === 'auto') delete nextMap[action.deviceId]
      else nextMap[action.deviceId] = clean
      return pushHistory(state, { ...cur, deviceLayerOverrides: nextMap })
    }
    case 'SET_DEVICES_LAYER_BATCH': {
      if (action.deviceIds.length === 0) return state
      const clean = action.layerId?.trim() || undefined
      const eff = !clean || clean === 'auto' ? undefined : clean
      const nextMap = { ...cur.deviceLayerOverrides }
      let changed = false
      for (const id of action.deviceIds) {
        if (nextMap[id] !== eff) {
          if (!eff) delete nextMap[id]
          else nextMap[id] = eff
          changed = true
        }
      }
      if (!changed) return state
      return pushHistory(state, { ...cur, deviceLayerOverrides: nextMap })
    }
    case 'CLEAR_LAYER_ASSIGNMENTS': {
      const nextMap = { ...cur.deviceLayerOverrides }
      let changed = false
      for (const [id, lid] of Object.entries(nextMap)) {
        if (lid === action.layerId) {
          delete nextMap[id]
          changed = true
        }
      }
      if (!changed) return state
      return pushHistory(state, { ...cur, deviceLayerOverrides: nextMap })
    }
  }
}

export function countPendingOverrides(ov: CadOverridesState): number {
  let circuitEdits = 0
  for (const entry of Object.values(ov.circuitOverrides)) {
    circuitEdits += Object.keys(entry).length
  }
  return (
    circuitEdits +
    ov.customSubBoards.length +
    ov.deletedSubBoardIds.length +
    ov.customCircuits.length +
    ov.deletedCircuitIds.length +
    Object.keys(ov.roomTypeOverrides).length +
    Object.keys(ov.roomCeilingOverridesMm).length +
    Object.keys(ov.anchorOverrides).length +
    ov.customDevices.length +
    Object.keys(ov.movedDevicesMm).length +
    ov.deletedDeviceIds.length +
    Object.keys(ov.deviceCircuitOverrides).length +
    Object.keys(ov.deviceRotationOverridesDeg).length +
    Object.keys(ov.switchGroupOverrides).length +
    Object.keys(ov.deviceLayerOverrides).length
  )
}

export function measureDistanceMm(
  a: { xMm: number; yMm: number },
  b: { xMm: number; yMm: number },
): { mm: number; m: number; passesEac3m: boolean; passesBs18th25m: boolean } {
  const mm = Math.round(Math.hypot(b.xMm - a.xMm, b.yMm - a.yMm))
  const m = Number((mm / 1000).toFixed(2))
  return {
    mm,
    m,
    passesEac3m: mm >= 3000,
    passesBs18th25m: mm >= 2500,
  }
}

export function useCadOverrides() {
  const [history, dispatch] = useReducer(cadOverridesReducer, INITIAL_CAD_HISTORY)

  const patchCircuit = useCallback(
    (circuitId: string, patch: Partial<CircuitOverrideDraft>) =>
      dispatch({ type: 'PATCH_CIRCUIT', circuitId, patch }),
    [],
  )
  const addCustomSubBoard = useCallback(
    (subBoard: CustomSubBoardDraft) => dispatch({ type: 'ADD_CUSTOM_SUB_BOARD', subBoard }),
    [],
  )
  const deleteSubBoard = useCallback(
    (boardId: string) => dispatch({ type: 'DELETE_SUB_BOARD', boardId }),
    [],
  )
  const addCustomCircuit = useCallback(
    (circuit: CustomCircuitDraft) => dispatch({ type: 'ADD_CUSTOM_CIRCUIT', circuit }),
    [],
  )
  const deleteCircuit = useCallback(
    (circuitId: string) => dispatch({ type: 'DELETE_CIRCUIT', circuitId }),
    [],
  )
  const setRoomType = useCallback(
    (roomId: string, roomType: RoomType | null) =>
      dispatch({ type: 'SET_ROOM_TYPE', roomId, roomType }),
    [],
  )
  const setRoomCeiling = useCallback(
    (roomId: string, ceilingMm: number | null) =>
      dispatch({ type: 'SET_ROOM_CEILING', roomId, ceilingMm }),
    [],
  )
  const setAnchor = useCallback(
    (anchor: AnchorTarget, coords: [number, number]) =>
      dispatch({ type: 'SET_ANCHOR', anchor, coords }),
    [],
  )
  const addCustomDevice = useCallback(
    (device: CustomDeviceDraft, layerId?: string) =>
      dispatch({ type: 'ADD_CUSTOM_DEVICE', device, layerId }),
    [],
  )
  const addCustomDevicesBatch = useCallback(
    (devices: CustomDeviceDraft[], layerId?: string) =>
      dispatch({ type: 'ADD_CUSTOM_DEVICES_BATCH', devices, layerId }),
    [],
  )
  const moveDevice = useCallback(
    (
      deviceId: string,
      coords: [number, number],
      opts?: { coalesceKey?: string; timestampMs?: number },
    ) => dispatch({ type: 'MOVE_DEVICE', deviceId, coords, ...opts }),
    [],
  )
  const moveDevicesBatch = useCallback(
    (
      moves: Record<string, [number, number]>,
      opts?: { coalesceKey?: string; timestampMs?: number },
    ) => dispatch({ type: 'MOVE_DEVICES_BATCH', moves, ...opts }),
    [],
  )
  const deleteDevice = useCallback(
    (deviceId: string) => dispatch({ type: 'DELETE_DEVICE', deviceId }),
    [],
  )
  const deleteDevicesBatch = useCallback(
    (deviceIds: string[]) => dispatch({ type: 'DELETE_DEVICES_BATCH', deviceIds }),
    [],
  )
  const restoreDevice = useCallback(
    (deviceId: string) => dispatch({ type: 'RESTORE_DEVICE', deviceId }),
    [],
  )
  const reassignDeviceCircuit = useCallback(
    (deviceId: string, circuitId: string | null) =>
      dispatch({ type: 'REASSIGN_DEVICE_CIRCUIT', deviceId, circuitId }),
    [],
  )
  const reassignDevicesCircuitBatch = useCallback(
    (deviceIds: string[], circuitId: string | null) =>
      dispatch({ type: 'REASSIGN_DEVICES_CIRCUIT_BATCH', deviceIds, circuitId }),
    [],
  )
  const setDeviceRotation = useCallback(
    (
      deviceId: string,
      angleDeg: number | null,
      opts?: { coalesceKey?: string; timestampMs?: number },
    ) => dispatch({ type: 'SET_DEVICE_ROTATION', deviceId, angleDeg, ...opts }),
    [],
  )
  const setDevicesRotationBatch = useCallback(
    (
      rotations: Record<string, number | null>,
      opts?: { coalesceKey?: string; timestampMs?: number },
    ) => dispatch({ type: 'SET_DEVICES_ROTATION_BATCH', rotations, ...opts }),
    [],
  )
  const setSwitchGroup = useCallback(
    (deviceId: string, switchGroup: string | null) =>
      dispatch({ type: 'SET_SWITCH_GROUP', deviceId, switchGroup }),
    [],
  )
  const setDeviceLayer = useCallback(
    (deviceId: string, layerId: string | null) =>
      dispatch({ type: 'SET_DEVICE_LAYER', deviceId, layerId }),
    [],
  )
  const setDevicesLayerBatch = useCallback(
    (deviceIds: string[], layerId: string | null) =>
      dispatch({ type: 'SET_DEVICES_LAYER_BATCH', deviceIds, layerId }),
    [],
  )
  const clearLayerAssignments = useCallback(
    (layerId: string) => dispatch({ type: 'CLEAR_LAYER_ASSIGNMENTS', layerId }),
    [],
  )
  const undo = useCallback(() => dispatch({ type: 'UNDO' }), [])
  const redo = useCallback(() => dispatch({ type: 'REDO' }), [])
  const resetAll = useCallback(() => dispatch({ type: 'RESET_ALL' }), [])

  const pendingCount = useMemo(
    () => countPendingOverrides(history.present),
    [history.present],
  )
  const canUndo = history.past.length > 0
  const canRedo = history.future.length > 0

  return useMemo(
    () => ({
      overrides: history.present,
      canUndo,
      canRedo,
      pendingCount,
      patchCircuit,
      addCustomSubBoard,
      deleteSubBoard,
      addCustomCircuit,
      deleteCircuit,
      setRoomType,
      setRoomCeiling,
      setAnchor,
      addCustomDevice,
      addCustomDevicesBatch,
      moveDevice,
      moveDevicesBatch,
      deleteDevice,
      deleteDevicesBatch,
      restoreDevice,
      reassignDeviceCircuit,
      reassignDevicesCircuitBatch,
      setDeviceRotation,
      setDevicesRotationBatch,
      setSwitchGroup,
      setDeviceLayer,
      setDevicesLayerBatch,
      clearLayerAssignments,
      undo,
      redo,
      resetAll,
    }),
    [
      history.present,
      canUndo,
      canRedo,
      pendingCount,
      patchCircuit,
      addCustomSubBoard,
      deleteSubBoard,
      addCustomCircuit,
      deleteCircuit,
      setRoomType,
      setRoomCeiling,
      setAnchor,
      addCustomDevice,
      addCustomDevicesBatch,
      moveDevice,
      moveDevicesBatch,
      deleteDevice,
      deleteDevicesBatch,
      restoreDevice,
      reassignDeviceCircuit,
      reassignDevicesCircuitBatch,
      setDeviceRotation,
      setDevicesRotationBatch,
      setSwitchGroup,
      setDeviceLayer,
      setDevicesLayerBatch,
      clearLayerAssignments,
      undo,
      redo,
      resetAll,
    ],
  )
}
