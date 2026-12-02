import { useCallback, useMemo, useReducer } from 'react'
import type {
  AnchorTarget,
  CadOverridesState,
  CircuitOverrideDraft,
  CustomDeviceDraft,
  RoomType,
} from '../types/cyelec'

export const EMPTY_CAD_OVERRIDES: CadOverridesState = {
  circuitOverrides: {},
  roomTypeOverrides: {},
  roomCeilingOverridesMm: {},
  anchorOverrides: {},
  customDevices: [],
  movedDevicesMm: {},
  deletedDeviceIds: [],
  deviceCircuitOverrides: {},
}

export interface CadOverridesHistory {
  past: CadOverridesState[]
  present: CadOverridesState
  future: CadOverridesState[]
}

export const INITIAL_CAD_HISTORY: CadOverridesHistory = {
  past: [],
  present: EMPTY_CAD_OVERRIDES,
  future: [],
}

export type CadOverrideAction =
  | { type: 'PATCH_CIRCUIT'; circuitId: string; patch: Partial<CircuitOverrideDraft> }
  | { type: 'SET_ROOM_TYPE'; roomId: string; roomType: RoomType | null }
  | { type: 'SET_ROOM_CEILING'; roomId: string; ceilingMm: number | null }
  | { type: 'SET_ANCHOR'; anchor: AnchorTarget; coords: [number, number] }
  | { type: 'ADD_CUSTOM_DEVICE'; device: CustomDeviceDraft }
  | { type: 'MOVE_DEVICE'; deviceId: string; coords: [number, number] }
  | { type: 'DELETE_DEVICE'; deviceId: string }
  | { type: 'REASSIGN_DEVICE_CIRCUIT'; deviceId: string; circuitId: string | null }
  | { type: 'UNDO' }
  | { type: 'REDO' }
  | { type: 'RESET_ALL' }

const MAX_HISTORY = 40

function pushHistory(state: CadOverridesHistory, nextPresent: CadOverridesState): CadOverridesHistory {
  return {
    past: [...state.past.slice(-(MAX_HISTORY - 1)), state.present],
    present: nextPresent,
    future: [],
  }
}

function cleanCircuitDraft(draft: CircuitOverrideDraft): CircuitOverrideDraft | null {
  const out: CircuitOverrideDraft = {}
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
  return Object.keys(out).length > 0 ? out : null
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
      const merged: CircuitOverrideDraft = {
        ...(cur.circuitOverrides[action.circuitId] ?? {}),
        ...action.patch,
      }
      const cleaned = cleanCircuitDraft(merged)
      const nextMap = { ...cur.circuitOverrides }
      if (cleaned) nextMap[action.circuitId] = cleaned
      else delete nextMap[action.circuitId]
      return pushHistory(state, { ...cur, circuitOverrides: nextMap })
    }
    case 'SET_ROOM_TYPE': {
      const nextMap = { ...cur.roomTypeOverrides }
      if (!action.roomType) delete nextMap[action.roomId]
      else nextMap[action.roomId] = action.roomType
      return pushHistory(state, { ...cur, roomTypeOverrides: nextMap })
    }
    case 'SET_ROOM_CEILING': {
      const nextMap = { ...cur.roomCeilingOverridesMm }
      if (action.ceilingMm === null || !Number.isFinite(action.ceilingMm)) {
        delete nextMap[action.roomId]
      } else {
        nextMap[action.roomId] = Math.min(12000, Math.max(2000, Math.round(action.ceilingMm)))
      }
      return pushHistory(state, { ...cur, roomCeilingOverridesMm: nextMap })
    }
    case 'SET_ANCHOR': {
      return pushHistory(state, {
        ...cur,
        anchorOverrides: { ...cur.anchorOverrides, [action.anchor]: action.coords },
      })
    }
    case 'ADD_CUSTOM_DEVICE': {
      return pushHistory(state, {
        ...cur,
        customDevices: [...cur.customDevices, action.device],
      })
    }
    case 'MOVE_DEVICE': {
      const isCustom = cur.customDevices.some((d) => d.device_id === action.deviceId)
      if (isCustom) {
        return pushHistory(state, {
          ...cur,
          customDevices: cur.customDevices.map((d) =>
            d.device_id === action.deviceId
              ? { ...d, x_mm: action.coords[0], y_mm: action.coords[1] }
              : d,
          ),
        })
      }
      return pushHistory(state, {
        ...cur,
        movedDevicesMm: { ...cur.movedDevicesMm, [action.deviceId]: action.coords },
      })
    }
    case 'DELETE_DEVICE': {
      const isCustom = cur.customDevices.some((d) => d.device_id === action.deviceId)
      if (isCustom) {
        const nextReassign = { ...cur.deviceCircuitOverrides }
        delete nextReassign[action.deviceId]
        return pushHistory(state, {
          ...cur,
          customDevices: cur.customDevices.filter((d) => d.device_id !== action.deviceId),
          deviceCircuitOverrides: nextReassign,
        })
      }
      if (cur.deletedDeviceIds.includes(action.deviceId)) return state
      const nextMoved = { ...cur.movedDevicesMm }
      delete nextMoved[action.deviceId]
      const nextReassign = { ...cur.deviceCircuitOverrides }
      delete nextReassign[action.deviceId]
      return pushHistory(state, {
        ...cur,
        movedDevicesMm: nextMoved,
        deviceCircuitOverrides: nextReassign,
        deletedDeviceIds: [...cur.deletedDeviceIds, action.deviceId],
      })
    }
    case 'REASSIGN_DEVICE_CIRCUIT': {
      const nextMap = { ...cur.deviceCircuitOverrides }
      if (!action.circuitId) delete nextMap[action.deviceId]
      else nextMap[action.deviceId] = action.circuitId
      return pushHistory(state, { ...cur, deviceCircuitOverrides: nextMap })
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
    Object.keys(ov.roomTypeOverrides).length +
    Object.keys(ov.roomCeilingOverridesMm).length +
    Object.keys(ov.anchorOverrides).length +
    ov.customDevices.length +
    Object.keys(ov.movedDevicesMm).length +
    ov.deletedDeviceIds.length +
    Object.keys(ov.deviceCircuitOverrides).length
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
    (device: CustomDeviceDraft) => dispatch({ type: 'ADD_CUSTOM_DEVICE', device }),
    [],
  )
  const moveDevice = useCallback(
    (deviceId: string, coords: [number, number]) =>
      dispatch({ type: 'MOVE_DEVICE', deviceId, coords }),
    [],
  )
  const deleteDevice = useCallback(
    (deviceId: string) => dispatch({ type: 'DELETE_DEVICE', deviceId }),
    [],
  )
  const reassignDeviceCircuit = useCallback(
    (deviceId: string, circuitId: string | null) =>
      dispatch({ type: 'REASSIGN_DEVICE_CIRCUIT', deviceId, circuitId }),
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
      setRoomType,
      setRoomCeiling,
      setAnchor,
      addCustomDevice,
      moveDevice,
      deleteDevice,
      reassignDeviceCircuit,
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
      setRoomType,
      setRoomCeiling,
      setAnchor,
      addCustomDevice,
      moveDevice,
      deleteDevice,
      reassignDeviceCircuit,
      undo,
      redo,
      resetAll,
    ],
  )
}
