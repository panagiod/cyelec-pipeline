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
  | { type: 'ADD_CUSTOM_SUB_BOARD'; subBoard: CustomSubBoardDraft }
  | { type: 'DELETE_SUB_BOARD'; boardId: string }
  | { type: 'ADD_CUSTOM_CIRCUIT'; circuit: CustomCircuitDraft }
  | { type: 'DELETE_CIRCUIT'; circuitId: string }
  | { type: 'SET_ROOM_TYPE'; roomId: string; roomType: RoomType | null }
  | { type: 'SET_ROOM_CEILING'; roomId: string; ceilingMm: number | null }
  | { type: 'SET_ANCHOR'; anchor: AnchorTarget; coords: [number, number] }
  | { type: 'ADD_CUSTOM_DEVICE'; device: CustomDeviceDraft }
  | { type: 'ADD_CUSTOM_DEVICES_BATCH'; devices: CustomDeviceDraft[] }
  | { type: 'MOVE_DEVICE'; deviceId: string; coords: [number, number] }
  | { type: 'MOVE_DEVICES_BATCH'; moves: Record<string, [number, number]> }
  | { type: 'DELETE_DEVICE'; deviceId: string }
  | { type: 'DELETE_DEVICES_BATCH'; deviceIds: string[] }
  | { type: 'RESTORE_DEVICE'; deviceId: string }
  | { type: 'REASSIGN_DEVICE_CIRCUIT'; deviceId: string; circuitId: string | null }
  | { type: 'REASSIGN_DEVICES_CIRCUIT_BATCH'; deviceIds: string[]; circuitId: string | null }
  | { type: 'SET_DEVICE_ROTATION'; deviceId: string; angleDeg: number | null }
  | { type: 'SET_DEVICES_ROTATION_BATCH'; rotations: Record<string, number | null> }
  | { type: 'SET_SWITCH_GROUP'; deviceId: string; switchGroup: string | null }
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
    case 'ADD_CUSTOM_DEVICES_BATCH': {
      if (action.devices.length === 0) return state
      return pushHistory(state, {
        ...cur,
        customDevices: [...cur.customDevices, ...action.devices],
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
    case 'MOVE_DEVICES_BATCH': {
      const entries = Object.entries(action.moves)
      if (entries.length === 0) return state
      const customIds = new Set(cur.customDevices.map((d) => d.device_id))
      const nextMoved = { ...cur.movedDevicesMm }
      let changedCustom = false
      for (const [id, coords] of entries) {
        if (customIds.has(id)) changedCustom = true
        else nextMoved[id] = coords
      }
      const nextCustom = changedCustom
        ? cur.customDevices.map((d) => {
            const c = action.moves[d.device_id]
            return c ? { ...d, x_mm: c[0], y_mm: c[1] } : d
          })
        : cur.customDevices
      return pushHistory(state, {
        ...cur,
        customDevices: nextCustom,
        movedDevicesMm: nextMoved,
      })
    }
    case 'DELETE_DEVICE': {
      const isCustom = cur.customDevices.some((d) => d.device_id === action.deviceId)
      if (isCustom) {
        const nextReassign = { ...cur.deviceCircuitOverrides }
        delete nextReassign[action.deviceId]
        const nextSw = { ...cur.switchGroupOverrides }
        delete nextSw[action.deviceId]
        return pushHistory(state, {
          ...cur,
          customDevices: cur.customDevices.filter((d) => d.device_id !== action.deviceId),
          deviceCircuitOverrides: nextReassign,
          switchGroupOverrides: nextSw,
        })
      }
      if (cur.deletedDeviceIds.includes(action.deviceId)) return state
      const nextMoved = { ...cur.movedDevicesMm }
      delete nextMoved[action.deviceId]
      const nextReassign = { ...cur.deviceCircuitOverrides }
      delete nextReassign[action.deviceId]
      const nextSw = { ...cur.switchGroupOverrides }
      delete nextSw[action.deviceId]
      return pushHistory(state, {
        ...cur,
        movedDevicesMm: nextMoved,
        deviceCircuitOverrides: nextReassign,
        switchGroupOverrides: nextSw,
        deletedDeviceIds: [...cur.deletedDeviceIds, action.deviceId],
      })
    }
    case 'DELETE_DEVICES_BATCH': {
      const uniqueIds = Array.from(new Set(action.deviceIds))
      if (uniqueIds.length === 0) return state
      const customIds = new Set(cur.customDevices.map((d) => d.device_id))
      const removeSet = new Set(uniqueIds)
      const nextMoved = { ...cur.movedDevicesMm }
      const nextReassign = { ...cur.deviceCircuitOverrides }
      const nextSw = { ...cur.switchGroupOverrides }
      const nextDeleted = [...cur.deletedDeviceIds]
      let changed = false
      for (const id of uniqueIds) {
        if (customIds.has(id)) {
          changed = true
        } else if (!nextDeleted.includes(id)) {
          nextDeleted.push(id)
          changed = true
        }
        if (id in nextMoved) {
          delete nextMoved[id]
          changed = true
        }
        if (id in nextReassign) delete nextReassign[id]
        if (id in nextSw) delete nextSw[id]
      }
      if (!changed) return state
      return pushHistory(state, {
        ...cur,
        customDevices: cur.customDevices.filter((d) => !removeSet.has(d.device_id)),
        movedDevicesMm: nextMoved,
        deviceCircuitOverrides: nextReassign,
        switchGroupOverrides: nextSw,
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
      const nextMap = { ...cur.deviceCircuitOverrides }
      if (!action.circuitId) delete nextMap[action.deviceId]
      else nextMap[action.deviceId] = action.circuitId
      return pushHistory(state, { ...cur, deviceCircuitOverrides: nextMap })
    }
    case 'REASSIGN_DEVICES_CIRCUIT_BATCH': {
      if (action.deviceIds.length === 0) return state
      const nextMap = { ...cur.deviceCircuitOverrides }
      for (const id of action.deviceIds) {
        if (!action.circuitId) delete nextMap[id]
        else nextMap[id] = action.circuitId
      }
      return pushHistory(state, { ...cur, deviceCircuitOverrides: nextMap })
    }
    case 'SET_DEVICE_ROTATION': {
      const nextMap = { ...cur.deviceRotationOverridesDeg }
      let nextCustom = cur.customDevices
      if (action.angleDeg === null || !Number.isFinite(action.angleDeg)) {
        delete nextMap[action.deviceId]
        // Also clear initial locked angle on custom devices so backend auto-orients to wall
        if (nextCustom.some((d) => d.device_id === action.deviceId && d.wall_angle_deg !== undefined)) {
          nextCustom = nextCustom.map((d) =>
            d.device_id === action.deviceId ? { ...d, wall_angle_deg: undefined } : d,
          )
        }
      } else {
        const norm = Math.round((((action.angleDeg % 360) + 360) % 360) * 10) / 10
        nextMap[action.deviceId] = norm >= 360 ? 0 : norm
      }
      return pushHistory(state, {
        ...cur,
        customDevices: nextCustom,
        deviceRotationOverridesDeg: nextMap,
      })
    }
    case 'SET_DEVICES_ROTATION_BATCH': {
      const entries = Object.entries(action.rotations)
      if (entries.length === 0) return state
      const nextMap = { ...cur.deviceRotationOverridesDeg }
      const clearedCustom = new Set<string>()
      for (const [id, deg] of entries) {
        if (deg === null || !Number.isFinite(deg)) {
          delete nextMap[id]
          clearedCustom.add(id)
        } else {
          const norm = Math.round((((deg % 360) + 360) % 360) * 10) / 10
          nextMap[id] = norm >= 360 ? 0 : norm
        }
      }
      const nextCustom =
        clearedCustom.size > 0
          ? cur.customDevices.map((d) =>
              clearedCustom.has(d.device_id) ? { ...d, wall_angle_deg: undefined } : d,
            )
          : cur.customDevices
      return pushHistory(state, {
        ...cur,
        customDevices: nextCustom,
        deviceRotationOverridesDeg: nextMap,
      })
    }
    case 'SET_SWITCH_GROUP': {
      const nextMap = { ...cur.switchGroupOverrides }
      if (!action.switchGroup?.trim()) delete nextMap[action.deviceId]
      else nextMap[action.deviceId] = action.switchGroup.trim()
      return pushHistory(state, { ...cur, switchGroupOverrides: nextMap })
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
    Object.keys(ov.switchGroupOverrides).length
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
    (device: CustomDeviceDraft) => dispatch({ type: 'ADD_CUSTOM_DEVICE', device }),
    [],
  )
  const addCustomDevicesBatch = useCallback(
    (devices: CustomDeviceDraft[]) => dispatch({ type: 'ADD_CUSTOM_DEVICES_BATCH', devices }),
    [],
  )
  const moveDevice = useCallback(
    (deviceId: string, coords: [number, number]) =>
      dispatch({ type: 'MOVE_DEVICE', deviceId, coords }),
    [],
  )
  const moveDevicesBatch = useCallback(
    (moves: Record<string, [number, number]>) => dispatch({ type: 'MOVE_DEVICES_BATCH', moves }),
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
    (deviceId: string, angleDeg: number | null) =>
      dispatch({ type: 'SET_DEVICE_ROTATION', deviceId, angleDeg }),
    [],
  )
  const setDevicesRotationBatch = useCallback(
    (rotations: Record<string, number | null>) =>
      dispatch({ type: 'SET_DEVICES_ROTATION_BATCH', rotations }),
    [],
  )
  const setSwitchGroup = useCallback(
    (deviceId: string, switchGroup: string | null) =>
      dispatch({ type: 'SET_SWITCH_GROUP', deviceId, switchGroup }),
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
      undo,
      redo,
      resetAll,
    ],
  )
}
