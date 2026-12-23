import type {
  CadLayerKey,
  CadLayerManagerState,
  CadSelection,
  CadTool,
} from '../types/cyelec'
import { escapeCssAttrValue } from '../utils/sanitize'

export interface ScopedCadCssOptions {
  id: string
  isFloorplan: boolean
  activeTool: CadTool
  relocateActive: boolean
  brushCircuitId: string
  selection: CadSelection
  selectedDeviceIds: string[]
  deletedDeviceIds: string[]
  hiddenLayers: Partial<Record<CadLayerKey, boolean>>
  layerState?: CadLayerManagerState
  deviceLayerOverrides?: Record<string, string>
  focusedRoomId?: string | null
  roomContextMode?: 'dim' | 'hide'
  useOpacityVars?: boolean
}

const HEX_COLOR_RE = /^#[0-9A-Fa-f]{6}$/

/** Deterministic CSS custom property name for 60 fps zero-reparse layer opacity updates. */
export function layerOpacityVarName(layerId: string): string {
  return `--cy-op-${layerId.replace(/[^A-Za-z0-9_-]/g, '_')}`
}

/**
 * Generates deterministic, container-scoped CSS for instant 0ms layer visibility,
 * locking, opacity/fade, custom color overrides, per-room isolation, tool hover feedback,
 * and selection halos.
 */
export function buildScopedCadCss({
  id,
  isFloorplan,
  activeTool,
  relocateActive,
  brushCircuitId,
  selection,
  selectedDeviceIds,
  deletedDeviceIds,
  hiddenLayers,
  layerState,
  deviceLayerOverrides,
  focusedRoomId = null,
  roomContextMode = 'dim',
  useOpacityVars = false,
}: ScopedCadCssOptions): string {
  const rules: string[] = []

  if (isFloorplan) {
    if (
      (activeTool === 'select' ||
        activeTool === 'move' ||
        activeTool === 'copy' ||
        activeTool === 'erase' ||
        activeTool === 'circuit_brush' ||
        activeTool === 'switch_link') &&
      !relocateActive
    ) {
      if (activeTool === 'select') {
        rules.push(
          `#${id} .room-poly:hover { stroke: #0f4c81 !important; stroke-width: 1.8 !important; cursor: pointer; }`,
        )
      }
      const hoverColor =
        activeTool === 'erase'
          ? '#dc2626'
          : activeTool === 'circuit_brush'
            ? '#d97706'
            : activeTool === 'switch_link'
              ? '#059669'
              : '#0f4c81'
      rules.push(
        `#${id} [data-device-id]:hover { stroke: ${hoverColor} !important; stroke-width: 2.2 !important; cursor: pointer; }`,
      )
    }

    if (layerState) {
      const layerMap = new Map(layerState.layers.map((l) => [l.id, l]))

      for (const lyr of layerState.layers) {
        const lid = escapeCssAttrValue(lyr.id)
        if (!lyr.visible) {
          rules.push(`#${id} [data-cad-layer="${lid}"] { display: none !important; }`)
          continue
        }
        if (useOpacityVars) {
          rules.push(
            `#${id} [data-cad-layer="${lid}"] { opacity: var(${layerOpacityVarName(lyr.id)}, 1) !important; }`,
          )
        } else if (lyr.opacity < 0.995) {
          rules.push(
            `#${id} [data-cad-layer="${lid}"] { opacity: ${lyr.opacity.toFixed(2)} !important; }`,
          )
        }
        if (lyr.locked) {
          rules.push(
            `#${id} [data-cad-layer="${lid}"] { pointer-events: none !important; cursor: not-allowed !important; }`,
          )
        }
        const colorOverride =
          HEX_COLOR_RE.test(lyr.color) &&
          (lyr.isCustom || lyr.color.toLowerCase() !== lyr.defaultColor.toLowerCase())
        if (colorOverride) {
          rules.push(
            `#${id} [data-cad-layer="${lid}"], #${id} [data-cad-layer="${lid}"] * { stroke: ${lyr.color} !important; }`,
          )
          rules.push(
            `#${id} text[data-cad-layer="${lid}"], #${id} [data-cad-layer="${lid}"] text { fill: ${lyr.color} !important; stroke: #ffffff !important; }`,
          )
        }
      }

      // Immediate 0ms visual preview for pending per-device layer reassignments prior to re-solve
      if (deviceLayerOverrides) {
        for (const [devId, targetLayerId] of Object.entries(deviceLayerOverrides)) {
          const target = layerMap.get(targetLayerId)
          if (!target) continue
          const safeDev = escapeCssAttrValue(devId)
          if (!target.visible) {
            rules.push(`#${id} [data-device-id="${safeDev}"] { display: none !important; }`)
            continue
          }
          if (useOpacityVars) {
            rules.push(
              `#${id} [data-device-id="${safeDev}"] { opacity: var(${layerOpacityVarName(target.id)}, 1) !important; }`,
            )
          } else if (target.opacity < 0.995) {
            rules.push(
              `#${id} [data-device-id="${safeDev}"] { opacity: ${target.opacity.toFixed(2)} !important; }`,
            )
          }
          if (target.locked) {
            rules.push(
              `#${id} [data-device-id="${safeDev}"] { pointer-events: none !important; }`,
            )
          }
          if (
            HEX_COLOR_RE.test(target.color) &&
            (target.isCustom || target.color.toLowerCase() !== target.defaultColor.toLowerCase())
          ) {
            rules.push(
              `#${id} [data-device-id="${safeDev}"], #${id} [data-device-id="${safeDev}"] * { stroke: ${target.color} !important; }`,
            )
          }
        }
      }
    } else {
      for (const [layer, hidden] of Object.entries(hiddenLayers)) {
        if (hidden) {
          rules.push(
            `#${id} [data-layer="${escapeCssAttrValue(layer)}"] { display: none !important; }`,
          )
        }
      }
    }

    for (const delId of deletedDeviceIds) {
      const d = escapeCssAttrValue(delId)
      rules.push(`#${id} [data-device-id="${d}"] { opacity: 0.22 !important; }`)
    }

    // Highlight target circuit while Circuit Brush is active
    if (activeTool === 'circuit_brush' && brushCircuitId) {
      const cid = escapeCssAttrValue(brushCircuitId)
      rules.push(`#${id} [data-layer="conduits"] { opacity: 0.18; }`)
      rules.push(
        `#${id} [data-circuit-id="${cid}"] { opacity: 1 !important; stroke: #d97706 !important; stroke-width: 2.6 !important; }`,
      )
    }

    // Multi-select highlight halos (crisp vector stroke rings, no blur filter)
    for (const sid of selectedDeviceIds) {
      const safe = escapeCssAttrValue(sid)
      rules.push(
        `#${id} [data-device-id="${safe}"] { stroke: #0c5ca8 !important; stroke-width: 2.6 !important; }`,
      )
    }
  }

  if (selection.kind === 'room' && isFloorplan) {
    const rid = escapeCssAttrValue(selection.roomId)
    if (focusedRoomId && selection.roomId === focusedRoomId) {
      rules.push(
        `#${id} .room-poly[data-room-id="${rid}"] { stroke: #0f4c81 !important; stroke-width: 2.2 !important; }`,
      )
    } else {
      rules.push(
        `#${id} .room-poly[data-room-id="${rid}"] { fill: #dbeafe !important; stroke: #1d4ed8 !important; stroke-width: 2.8 !important; }`,
      )
    }
  } else if (selection.kind === 'device' && isFloorplan) {
    const did = escapeCssAttrValue(selection.deviceId)
    rules.push(
      `#${id} [data-device-id="${did}"] { stroke: #1d4ed8 !important; stroke-width: 2.6 !important; }`,
    )
  } else if (selection.kind === 'circuit') {
    const cid = escapeCssAttrValue(selection.circuitId)
    if (isFloorplan) {
      rules.push(`#${id} [data-layer="conduits"] { opacity: 0.22; }`)
      rules.push(
        `#${id} [data-circuit-id="${cid}"] { opacity: 1 !important; stroke: #d97706 !important; stroke-width: 2.8 !important; }`,
      )
    } else {
      rules.push(
        `#${id} .e204-slot[data-circuit-id="${cid}"] > rect:first-of-type { stroke: #1d4ed8 !important; stroke-width: 2.6 !important; }`,
      )
      rules.push(
        `#${id} .e204-legend-row[data-circuit-id="${cid}"] > rect:first-of-type { fill: #dbeafe !important; stroke: #1d4ed8 !important; stroke-width: 1.4 !important; }`,
      )
      rules.push(
        `#${id} [data-circuit-id="${cid}"]:not(.e204-slot):not(.e204-legend-row) { stroke: #1d4ed8 !important; stroke-width: 2.4 !important; }`,
      )
      rules.push(
        `#${id} rect[data-circuit-id="${cid}"] { stroke: #1d4ed8 !important; stroke-width: 2.4 !important; }`,
      )
    }
  } else if (selection.kind === 'board') {
    const bid = escapeCssAttrValue(selection.boardId)
    if (isFloorplan) {
      rules.push(
        `#${id} [data-board-id="${bid}"] { stroke: #dc2626 !important; stroke-width: 2.8 !important; }`,
      )
    } else {
      rules.push(
        `#${id} .e204-board-card[data-board-id="${bid}"] > rect:first-of-type { stroke: #0284c7 !important; stroke-width: 3.2 !important; }`,
      )
      rules.push(
        `#${id} g[data-board-id="${bid}"]:not(.e204-board-card):not(.e204-slot):not(.e204-legend-row) > rect:first-of-type { stroke: #0284c7 !important; stroke-width: 2.8 !important; }`,
      )
    }
  }

  // Per-room isolation & edit protection (applied last so neighboring rooms stay dimmed/hidden
  // and unclickable even during circuit highlighting or hover states)
  if (isFloorplan && focusedRoomId) {
    const frid = escapeCssAttrValue(focusedRoomId)
    if (roomContextMode === 'hide') {
      rules.push(
        `#${id} [data-room-id]:not([data-room-id="${frid}"]):not(.room-poly) { display: none !important; }`,
      )
      rules.push(
        `#${id} [data-layer="conduits"]:not([data-room-id="${frid}"]) { display: none !important; }`,
      )
      rules.push(
        `#${id} .room-poly:not([data-room-id="${frid}"]) { fill: #f8fafc !important; fill-opacity: 0.45 !important; stroke: #e2e8f0 !important; pointer-events: none !important; }`,
      )
    } else {
      rules.push(
        `#${id} [data-room-id]:not([data-room-id="${frid}"]):not(.room-poly) { opacity: 0.14 !important; pointer-events: none !important; }`,
      )
      rules.push(
        `#${id} [data-layer="conduits"]:not([data-room-id="${frid}"]) { opacity: 0.12 !important; pointer-events: none !important; }`,
      )
      rules.push(
        `#${id} .room-poly:not([data-room-id="${frid}"]) { fill: #f4f5f7 !important; opacity: 0.38 !important; pointer-events: none !important; }`,
      )
    }
    rules.push(
      `#${id} .room-poly[data-room-id="${frid}"] { stroke: #0f4c81 !important; stroke-width: 2.2 !important; }`,
    )
  }

  return rules.join('\n')
}
