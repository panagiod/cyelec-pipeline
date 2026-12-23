import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { CadHtmlOverlays, type DragMoveState, type MarqueeBoxState } from '../cad/CadHtmlOverlays'
import {
  CadVectorOverlay,
  type OverlayClearanceCircle,
  type OverlayPinnedDimension,
  type OverlayRulerPoint,
} from '../cad/CadVectorOverlay'
import { buildScopedCadCss, layerOpacityVarName } from '../cad/layerCss'
import { isDeviceLocked, isPlacementLayerLocked, resolveDeviceLayerId } from '../cad/layers'
import { bakeCadLayersIntoSvg } from '../cad/svgExport'
import { findRootSvg, useSvgViewport } from '../cad/useSvgViewport'
import { SYMBOL_SHORT_CODE } from '../data/symbolCatalog'
import { formatDeviceType } from '../i18n/labels'
import { measureDistanceMm } from '../state/useCadOverrides'
import type {
  ArrayMode,
  CadLayerKey,
  CadLayerManagerState,
  CadSelection,
  CadTool,
  CustomDeviceDraft,
  DraftingAids,
  MeasureMode,
  PlacedDeviceModel,
} from '../types/cyelec'
import {
  DEFAULT_DRAFTING_AIDS,
  type PointMm,
  type RoomPolyMm,
  type SnapResult,
  TsFloorSpatialIndex,
  type WallSegmentMm,
  computeAngleDeg,
  computeGridArray,
  computeLinearArray,
  computePolylineLengthMm,
  computeSmartWallAngleMm,
  extractFloorGeometryFromSvg,
  getEffectiveDeviceCoord,
  resolveSnappedPoint,
} from '../utils/cadGeometry'
import type { CursorCoords } from '../utils/cursorEmitter'
import { escapeCssAttrValue } from '../utils/sanitize'
import type { CadContextMenuTarget } from './CadContextMenu'
import { IconIsoSheet, IconPlanCrop } from './CadIcons'

export type ClearanceCircle = OverlayClearanceCircle

const EMPTY_CLEARANCE_CIRCLES: ClearanceCircle[] = []
const EMPTY_SELECTION: CadSelection = { kind: 'none' }
const EMPTY_STRING_ARRAY: string[] = []
const EMPTY_HIDDEN_LAYERS: Partial<Record<CadLayerKey, boolean>> = {}
const EMPTY_CUSTOM_DEVICES: CustomDeviceDraft[] = []
const EMPTY_MOVED_DEVICES: Record<string, [number, number]> = {}
const EMPTY_STR_RECORD: Record<string, string> = {}
const EMPTY_NUM_RECORD: Record<string, number> = {}
const EMPTY_PLACED_DEVICES: PlacedDeviceModel[] = []

interface PointerMoveSnapshot {
  clientX: number
  clientY: number
  shiftKey: boolean
  ctrlKey: boolean
  metaKey: boolean
  altKey: boolean
  buttons: number
}

interface SvgSheetViewerProps {
  id: string
  uiLang?: 'en' | 'el'
  title: string
  exportTitle?: string
  svgMarkup: string
  extraToolbar?: React.ReactNode
  contextBar?: React.ReactNode
  isFloorplan?: boolean
  activeTool?: CadTool
  placeDeviceType?: string
  placeAngleDeg?: number | null
  copySourceDeviceId?: string | null
  arrayMode?: ArrayMode
  arrayCount?: number
  arrayCols?: number
  arrayRows?: number
  brushCircuitId?: string
  measureMode?: MeasureMode
  clearanceRadiusMm?: number
  clearanceCircles?: ClearanceCircle[]
  onAddClearanceCircle?: (xMm: number, yMm: number) => void
  onClearClearanceCircles?: () => void
  draftingAids?: DraftingAids
  relocateActive?: boolean
  modeBanner?: string | null
  onCancelMode?: () => void
  selection?: CadSelection
  selectedDeviceIds?: string[]
  onToggleMultiSelect?: (deviceId: string) => void
  onMarqueeSelect?: (deviceIds: string[]) => void
  hiddenLayers?: Partial<Record<CadLayerKey, boolean>>
  layerState?: CadLayerManagerState
  deviceLayerOverrides?: Record<string, string>
  onBlockedLockedLayer?: (layerCode: string, layerName: string) => void
  pendingCustomDevices?: CustomDeviceDraft[]
  movedDevicesMm?: Record<string, [number, number]>
  deletedDeviceIds?: string[]
  deviceCircuitOverrides?: Record<string, string>
  deviceRotationOverridesDeg?: Record<string, number>
  switchGroupOverrides?: Record<string, string>
  placedDevices?: PlacedDeviceModel[]
  onSelectEntity?: (sel: CadSelection) => void
  onPlaceAt?: (xMm: number, yMm: number, roomId: string) => void
  onPlaceArray?: (points: Array<{ xMm: number; yMm: number; roomId: string }>) => void
  onMoveAt?: (xMm: number, yMm: number) => void
  onMoveDeviceTo?: (deviceId: string, xMm: number, yMm: number) => void
  onCopyPickOrStamp?: (
    targetDeviceId: string | null,
    xMm: number,
    yMm: number,
    roomId: string,
  ) => void
  onEraseOrRestoreDevice?: (deviceId: string) => void
  onBrushCircuitDevice?: (deviceId: string, altPick: boolean) => void
  onLinkSwitchDevice?: (deviceId: string) => void
  onRelocateClick?: (xMm: number, yMm: number) => void
  onCursorMm?: (coords: CursorCoords | null) => void
  onContextMenuTarget?: (target: CadContextMenuTarget) => void
  focusedRoomId?: string | null
  roomContextMode?: 'dim' | 'hide'
  onFocusRoom?: (roomId: string | null) => void
  onOpenFullscreen: (title: string, svgMarkup: string) => void
}

function SvgSheetViewerImpl({
  id,
  uiLang = 'en',
  title,
  exportTitle,
  svgMarkup,
  extraToolbar,
  contextBar,
  isFloorplan = false,
  activeTool = 'select',
  placeDeviceType = 'socket_twin',
  placeAngleDeg = null,
  copySourceDeviceId = null,
  arrayMode = 'linear',
  arrayCount = 4,
  arrayCols = 2,
  arrayRows = 2,
  brushCircuitId = '',
  measureMode = 'distance',
  clearanceRadiusMm = 3000,
  clearanceCircles = EMPTY_CLEARANCE_CIRCLES,
  onAddClearanceCircle,
  draftingAids = DEFAULT_DRAFTING_AIDS,
  relocateActive = false,
  modeBanner = null,
  onCancelMode,
  selection = EMPTY_SELECTION,
  selectedDeviceIds = EMPTY_STRING_ARRAY,
  onToggleMultiSelect,
  onMarqueeSelect,
  hiddenLayers = EMPTY_HIDDEN_LAYERS,
  layerState,
  deviceLayerOverrides = EMPTY_STR_RECORD,
  onBlockedLockedLayer,
  pendingCustomDevices = EMPTY_CUSTOM_DEVICES,
  movedDevicesMm = EMPTY_MOVED_DEVICES,
  deletedDeviceIds = EMPTY_STRING_ARRAY,
  deviceCircuitOverrides = EMPTY_STR_RECORD,
  deviceRotationOverridesDeg = EMPTY_NUM_RECORD,
  switchGroupOverrides = EMPTY_STR_RECORD,
  placedDevices = EMPTY_PLACED_DEVICES,
  onSelectEntity,
  onPlaceAt,
  onPlaceArray,
  onMoveAt,
  onMoveDeviceTo,
  onCopyPickOrStamp,
  onEraseOrRestoreDevice,
  onBrushCircuitDevice,
  onLinkSwitchDevice,
  onRelocateClick,
  onCursorMm,
  onContextMenuTarget,
  focusedRoomId = null,
  roomContextMode = 'dim',
  onFocusRoom,
  onOpenFullscreen,
}: SvgSheetViewerProps) {
  const isEl = uiLang === 'el'

  const {
    zoomPct,
    fitToViewport,
    setSheetViewMode,
    hasPlanFocus,
    isRoomFocused,
    effectiveViewMode,
    activeVb,
    svgGeom,
    safeSvgMarkup,
    svgInnerHtml,
    stageStyle,
    innerStageStyle,
    hasFixedStageSize,
    shellRef,
    toolbarRef,
    containerRef,
    stageRef,
    hostRef,
    svgElRef,
    svgRectRef,
    invalidateSvgRect,
    getRawArchCoords,
    toPct,
    mmRadiusToPct,
    zoomByDelta,
    resetFit,
  } = useSvgViewport(svgMarkup, isFloorplan, focusedRoomId)

  // Monotonic integer key per svgMarkup so transient tool states never retain raw SVG strings
  const [prevSvgMarkup, setPrevSvgMarkup] = useState(svgMarkup)
  const [sheetKey, setSheetKey] = useState(1)

  // Distance ruler + pinned dimensions
  const [rulerState, setRulerState] = useState<{
    sheetKey: number
    start: OverlayRulerPoint | null
    end: OverlayRulerPoint | null
  }>({ sheetKey: 0, start: null, end: null })
  const rulerStart = rulerState.sheetKey === sheetKey ? rulerState.start : null
  const rulerEnd = rulerState.sheetKey === sheetKey ? rulerState.end : null
  const [pinnedDims, setPinnedDims] = useState<OverlayPinnedDimension[]>([])
  const pinIdRef = useRef(1)

  // Polyline cable run measure
  const [polyState, setPolyState] = useState<{
    sheetKey: number
    points: PointMm[]
    closed: boolean
  }>({ sheetKey: 0, points: [], closed: false })
  const polyPoints = useMemo(
    () => (polyState.sheetKey === sheetKey ? polyState.points : []),
    [polyState.points, polyState.sheetKey, sheetKey],
  )
  const polyClosed = polyState.sheetKey === sheetKey && polyState.closed

  // Array tool start anchor
  const [arrayAnchor, setArrayAnchor] = useState<{ sheetKey: number; pt: PointMm | null }>({
    sheetKey: 0,
    pt: null,
  })
  const arrayStart = arrayAnchor.sheetKey === sheetKey ? arrayAnchor.pt : null

  if (prevSvgMarkup !== svgMarkup) {
    setPrevSvgMarkup(svgMarkup)
    setSheetKey((k) => k + 1)
    setRulerState({ sheetKey: 0, start: null, end: null })
    setPolyState({ sheetKey: 0, points: [], closed: false })
    setArrayAnchor({ sheetKey: 0, pt: null })
  }

  // Direct drag-to-move device state
  const [dragMoveDev, setDragMoveDev] = useState<DragMoveState | null>(null)
  const dragMoveRef = useRef<{
    deviceId: string
    originMm: PointMm
    startClientX: number
    startClientY: number
    active: boolean
    cachedEls: Element[] | null
  } | null>(null)
  const dragMoveLatestRef = useRef<DragMoveState | null>(null)
  const touchPointersRef = useRef<Map<number, { x: number; y: number }>>(new Map())
  const pinchStateRef = useRef<{
    initialDist: number
    lastZoomAppliedDist: number
    midX: number
    midY: number
    sl: number
    st: number
  } | null>(null)
  const stopInteractionRef = useRef<(() => void) | null>(null)

  // Shift+drag marquee box select state (in stage % coordinates)
  const [marqueeBox, setMarqueeBox] = useState<MarqueeBoxState | null>(null)
  const marqueeOriginRef = useRef<{ xPct: number; yPct: number; xMm: number; yMm: number } | null>(
    null,
  )
  const marqueeLatestRef = useRef<{
    x0Mm: number
    y0Mm: number
    x1Mm: number
    y1Mm: number
  } | null>(null)

  // Hover snap cursor state for live drafting previews, crosshairs, rubber-band lines
  const [hoverSnap, setHoverSnap] = useState<SnapResult | null>(null)
  const hoverSnapRef = useRef<SnapResult | null>(null)
  const [hoverAutoAngleDeg, setHoverAutoAngleDeg] = useState<number>(0)

  // Cached architectural wall segments, room polygons & 2D spatial hash grid parsed from SVG DOM
  const wallSegmentsRef = useRef<WallSegmentMm[]>([])
  const roomPolysRef = useRef<RoomPolyMm[]>([])
  const spatialIndexRef = useRef<TsFloorSpatialIndex | null>(null)
  const origDevTransformsRef = useRef<WeakMap<Element, string | null>>(new WeakMap())
  const optimisticElsRef = useRef<Set<Element>>(new Set())

  const [isPanning, setIsPanning] = useState(false)
  const [spaceHeld, setSpaceHeld] = useState(false)
  const panOriginRef = useRef<{ x: number; y: number; sl: number; st: number } | null>(null)
  const dragCandidateRef = useRef<{ x: number; y: number; sl: number; st: number } | null>(null)
  const didDragRef = useRef<boolean>(false)
  const moveRafRef = useRef<number | null>(null)
  const pendingMoveRef = useRef<PointerMoveSnapshot | null>(null)
  const processMouseMoveRef = useRef<((snap: PointerMoveSnapshot) => void) | null>(null)
  const onCursorMmRef = useRef(onCursorMm)

  const cancelPendingMove = useCallback(() => {
    if (moveRafRef.current !== null && typeof window.cancelAnimationFrame === 'function') {
      window.cancelAnimationFrame(moveRafRef.current)
    }
    moveRafRef.current = null
    pendingMoveRef.current = null
  }, [])

  // Clear transient anchors cleanly when switching tools or measure sub-mode
  const toolResetKey = `${activeTool}:${measureMode}`
  const [prevToolResetKey, setPrevToolResetKey] = useState(toolResetKey)
  if (prevToolResetKey !== toolResetKey) {
    setPrevToolResetKey(toolResetKey)
    setArrayAnchor({ sheetKey: 0, pt: null })
    setDragMoveDev(null)
    setMarqueeBox(null)
    if (activeTool !== 'measure') {
      setPolyState({ sheetKey: 0, points: [], closed: false })
    }
  }
  useEffect(() => {
    cancelPendingMove()
    dragMoveRef.current = null
    dragMoveLatestRef.current = null
    marqueeOriginRef.current = null
    marqueeLatestRef.current = null
  }, [activeTool, measureMode, cancelPendingMove])

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return
      if (e.code === 'Space' && !e.repeat) {
        setSpaceHeld(true)
      }
      if (e.key === 'Escape') {
        cancelPendingMove()
        setArrayAnchor({ sheetKey: 0, pt: null })
        setDragMoveDev(null)
        dragMoveRef.current = null
        dragMoveLatestRef.current = null
        setMarqueeBox(null)
        marqueeOriginRef.current = null
        marqueeLatestRef.current = null
        setPolyState({ sheetKey: 0, points: [], closed: false })
      }
      if (activeTool === 'measure' && measureMode === 'polyline') {
        if (e.key === 'Backspace' && polyPoints.length > 0) {
          e.preventDefault()
          setPolyState((prev) =>
            prev.sheetKey === sheetKey
              ? {
                  ...prev,
                  closed: false,
                  points: prev.points.slice(0, -1),
                }
              : prev,
          )
        } else if (e.key === 'Enter' && polyPoints.length >= 2) {
          e.preventDefault()
          setPolyState((prev) => (prev.sheetKey === sheetKey ? { ...prev, closed: true } : prev))
        }
      }
    }
    const onKeyUp = (e: KeyboardEvent) => {
      if (e.code === 'Space') setSpaceHeld(false)
    }
    const onBlur = () => setSpaceHeld(false)
    window.addEventListener('keydown', onKeyDown)
    window.addEventListener('keyup', onKeyUp)
    window.addEventListener('blur', onBlur)
    return () => {
      window.removeEventListener('keydown', onKeyDown)
      window.removeEventListener('keyup', onKeyUp)
      window.removeEventListener('blur', onBlur)
    }
  }, [activeTool, cancelPendingMove, measureMode, polyPoints.length, sheetKey])

  useEffect(() => {
    return () => {
      cancelPendingMove()
      onCursorMmRef.current?.(null)
    }
  }, [cancelPendingMove])

  const placedById = useMemo(() => {
    const map = new Map<string, PlacedDeviceModel>()
    for (const d of placedDevices) map.set(d.device_id, d)
    return map
  }, [placedDevices])

  const customById = useMemo(() => {
    const map = new Map<string, CustomDeviceDraft>()
    for (const d of pendingCustomDevices) map.set(d.device_id, d)
    return map
  }, [pendingCustomDevices])

  const deletedSet = useMemo(() => new Set(deletedDeviceIds), [deletedDeviceIds])
  const selectedSet = useMemo(() => new Set(selectedDeviceIds), [selectedDeviceIds])

  const checkDeviceLocked = useCallback(
    (deviceId: string): boolean => {
      if (!layerState) return false
      const dType = placedById.get(deviceId)?.device_type ?? customById.get(deviceId)?.device_type
      return isDeviceLocked(layerState, deviceId, dType, deviceLayerOverrides)
    },
    [customById, deviceLayerOverrides, layerState, placedById],
  )

  const notifyDeviceLayerLocked = useCallback(
    (deviceId: string) => {
      if (!layerState) return
      const dType = placedById.get(deviceId)?.device_type ?? customById.get(deviceId)?.device_type
      const lid = dType
        ? resolveDeviceLayerId(deviceId, dType, deviceLayerOverrides)
        : deviceLayerOverrides[deviceId]
      const layer = lid ? layerState.layers.find((l) => l.id === lid) : undefined
      if (layer) {
        onBlockedLockedLayer?.(layer.code, isEl ? layer.labelEl : layer.labelEn)
      }
    },
    [customById, deviceLayerOverrides, isEl, layerState, onBlockedLockedLayer, placedById],
  )

  const checkPlacementBlocked = useCallback(
    (devType: string): boolean => {
      const { locked, layer } = isPlacementLayerLocked(layerState, devType)
      if (locked && layer) {
        onBlockedLockedLayer?.(layer.code, isEl ? layer.labelEl : layer.labelEn)
        return true
      }
      return false
    },
    [isEl, layerState, onBlockedLockedLayer],
  )

  const allDevicePoints = useMemo<PointMm[]>(() => {
    const pts: PointMm[] = []
    for (const d of placedDevices) {
      if (deletedSet.has(d.device_id)) continue
      const moved = movedDevicesMm[d.device_id]
      pts.push(
        moved
          ? { xMm: moved[0], yMm: moved[1] }
          : { xMm: d.location_mm.x_mm, yMm: d.location_mm.y_mm },
      )
    }
    for (const c of pendingCustomDevices) {
      pts.push({ xMm: c.x_mm, yMm: c.y_mm })
    }
    return pts
  }, [deletedSet, movedDevicesMm, pendingCustomDevices, placedDevices])

  // Single-pass wall & room polygon extraction + 2D spatial hash grid once per floorplan SVG change
  useEffect(() => {
    if (!isFloorplan || !svgGeom.archMeta) {
      wallSegmentsRef.current = []
      roomPolysRef.current = []
      spatialIndexRef.current?.free()
      spatialIndexRef.current = null
      return
    }
    const svgEl = svgElRef.current?.isConnected
      ? svgElRef.current
      : (svgElRef.current = findRootSvg(hostRef.current))
    const { wallSegments, roomPolygons } = extractFloorGeometryFromSvg(svgEl, svgGeom.archMeta)
    wallSegmentsRef.current = wallSegments
    roomPolysRef.current = roomPolygons
    spatialIndexRef.current?.free()
    const idx = new TsFloorSpatialIndex(wallSegments, roomPolygons)
    idx.setDevices(allDevicePoints)
    spatialIndexRef.current = idx
    const ac = new AbortController()
    idx.upgradeToWasmAsync(ac.signal)
    return () => {
      ac.abort()
      idx.free()
      if (spatialIndexRef.current === idx) {
        spatialIndexRef.current = null
      }
    }
    // allDevicePoints synced via dedicated lightweight effect below
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [safeSvgMarkup, isFloorplan, svgGeom.archMeta])

  useEffect(() => {
    spatialIndexRef.current?.setDevices(allDevicePoints)
  }, [allDevicePoints])

  // 0 ms optimistic local SVG transform on active drag / pending device rotate/move
  useLayoutEffect(() => {
    const restored = optimisticElsRef.current
    const origMap = origDevTransformsRef.current
    for (const el of restored) {
      if (!el.isConnected) continue
      const prev = origMap.get(el)
      if (prev === null || prev === undefined) el.removeAttribute('transform')
      else el.setAttribute('transform', prev)
    }
    restored.clear()

    if (!isFloorplan || !svgGeom.archMeta) return
    const svgEl = svgElRef.current?.isConnected
      ? svgElRef.current
      : (svgElRef.current = findRootSvg(hostRef.current))
    if (!svgEl) return

    const { minx, maxy, scale, padLeft, padTop } = svgGeom.archMeta
    const pendingIds = new Set<string>([
      ...Object.keys(movedDevicesMm),
      ...Object.keys(deviceRotationOverridesDeg),
    ])
    if (dragMoveDev && !dragMoveRef.current?.cachedEls) {
      pendingIds.add(dragMoveDev.deviceId)
    }
    if (pendingIds.size === 0) return

    for (const devId of pendingIds) {
      if (deletedSet.has(devId)) continue
      const dev = placedById.get(devId)
      if (!dev) continue
      const liveDrag =
        dragMoveDev && dragMoveDev.deviceId === devId ? dragMoveDev.currentMm : null
      const moved = movedDevicesMm[devId]
      const targetX = liveDrag ? liveDrag.xMm : moved ? moved[0] : null
      const targetY = liveDrag ? liveDrag.yMm : moved ? moved[1] : null
      const rotOvr = deviceRotationOverridesDeg[devId]
      const origX = dev.location_mm.x_mm
      const origY = dev.location_mm.y_mm
      const dxSvg = targetX !== null ? (targetX - origX) * scale : 0
      const dySvg = targetY !== null ? -(targetY - origY) * scale : 0
      const origAng = dev.wall_angle_deg ?? 0
      const deltaDeg = rotOvr !== undefined ? ((rotOvr - origAng + 540) % 360) - 180 : 0
      if (Math.abs(dxSvg) < 0.05 && Math.abs(dySvg) < 0.05 && Math.abs(deltaDeg) < 0.1) continue

      const tx = padLeft + (origX - minx) * scale
      const ty = padTop + (maxy - origY) * scale
      const ops: string[] = []
      if (Math.abs(dxSvg) >= 0.05 || Math.abs(dySvg) >= 0.05) {
        ops.push(`translate(${dxSvg.toFixed(1)} ${dySvg.toFixed(1)})`)
      }
      if (Math.abs(deltaDeg) >= 0.1) {
        ops.push(`rotate(${(-deltaDeg).toFixed(1)} ${tx.toFixed(1)} ${ty.toFixed(1)})`)
      }
      const prefix = ops.join(' ')
      const safeId = escapeCssAttrValue(devId)
      const els = svgEl.querySelectorAll(`[data-device-id="${safeId}"]`)
      for (const el of els) {
        if (!origMap.has(el)) {
          origMap.set(el, el.getAttribute('transform'))
        }
        const origTransform = origMap.get(el)
        el.setAttribute('transform', origTransform ? `${prefix} ${origTransform}` : prefix)
        restored.add(el)
      }
    }
  }, [
    deletedSet,
    deviceRotationOverridesDeg,
    dragMoveDev,
    hostRef,
    isFloorplan,
    movedDevicesMm,
    placedById,
    safeSvgMarkup,
    svgElRef,
    svgGeom.archMeta,
  ])

  const activeAnchorMm = useMemo<PointMm | null>(() => {
    if (dragMoveDev) return dragMoveDev.originMm
    if (activeTool === 'array' && arrayStart) return arrayStart
    if (activeTool === 'measure' && measureMode === 'distance' && rulerStart && !rulerEnd) {
      return { xMm: rulerStart.xMm, yMm: rulerStart.yMm }
    }
    if (
      activeTool === 'measure' &&
      measureMode === 'polyline' &&
      polyPoints.length > 0 &&
      !polyClosed
    ) {
      return polyPoints[polyPoints.length - 1] ?? null
    }
    if (activeTool === 'move' && selection.kind === 'device') {
      return getEffectiveDeviceCoord(
        selection.deviceId,
        placedDevices,
        pendingCustomDevices,
        movedDevicesMm,
      )
    }
    if (activeTool === 'copy' && copySourceDeviceId) {
      return getEffectiveDeviceCoord(
        copySourceDeviceId,
        placedDevices,
        pendingCustomDevices,
        movedDevicesMm,
      )
    }
    return null
  }, [
    activeTool,
    arrayStart,
    copySourceDeviceId,
    dragMoveDev,
    measureMode,
    movedDevicesMm,
    pendingCustomDevices,
    placedDevices,
    polyClosed,
    polyPoints,
    rulerEnd,
    rulerStart,
    selection,
  ])

  const resolvedTitle = exportTitle || title || id

  const handleDownloadSvg = () => {
    const exportMarkup = isFloorplan
      ? bakeCadLayersIntoSvg(svgMarkup, layerState, deviceLayerOverrides)
      : svgMarkup
    const blob = new Blob([exportMarkup], { type: 'image/svg+xml;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    const safeName = resolvedTitle.replace(/[^A-Za-z0-9_-]+/g, '_').replace(/^_+|_+$/g, '') || id
    a.download = `${safeName}.svg`
    document.body.appendChild(a)
    a.click()
    a.remove()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  }

  const getSnappedCoords = useCallback(
    (clientX: number, clientY: number, shiftKey: boolean, ignoreSnap = false) => {
      const raw = getRawArchCoords(clientX, clientY)
      if (!raw) return null
      if (ignoreSnap) {
        return {
          ...raw,
          snap: { xMm: raw.xMm, yMm: raw.yMm, kind: 'none', label: '' } as SnapResult,
        }
      }
      const tolMm = Math.max(80, Math.min(260, Math.round(210 * (100 / Math.max(100, zoomPct)))))
      const snap = spatialIndexRef.current
        ? spatialIndexRef.current.resolveSnap(
            { xMm: raw.xMm, yMm: raw.yMm },
            draftingAids,
            activeAnchorMm,
            shiftKey,
            tolMm,
          )
        : resolveSnappedPoint(
            { xMm: raw.xMm, yMm: raw.yMm },
            {
              aids: draftingAids,
              wallSegments: wallSegmentsRef.current,
              devicePoints: allDevicePoints,
              anchorMm: activeAnchorMm,
              shiftKey,
              toleranceMm: tolMm,
            },
          )
      return {
        xMm: snap.xMm,
        yMm: snap.yMm,
        xPct: raw.xPct,
        yPct: raw.yPct,
        snap,
      }
    },
    [activeAnchorMm, allDevicePoints, draftingAids, getRawArchCoords, zoomPct],
  )

  const isDraftingMode =
    isFloorplan &&
    (relocateActive ||
      activeTool === 'place' ||
      activeTool === 'array' ||
      activeTool === 'move' ||
      activeTool === 'copy' ||
      activeTool === 'measure')

  const isDeviceOutsideFocusedRoom = useCallback(
    (devId: string): boolean => {
      if (!focusedRoomId) return false
      const dev = placedById.get(devId)
      if (dev?.room_id) return dev.room_id !== focusedRoomId
      const cust = customById.get(devId)
      if (cust?.room_id) return cust.room_id !== focusedRoomId
      return false
    },
    [customById, focusedRoomId, placedById],
  )

  const findRoomIdAtClient = (targetEl: Element | null): string =>
    targetEl?.closest('.room-poly')?.getAttribute('data-room-id') ?? focusedRoomId ?? ''

  const handleViewportClick = (e: React.MouseEvent<HTMLDivElement>) => {
    invalidateSvgRect()
    if (didDragRef.current) {
      didDragRef.current = false
      return
    }
    if (activeTool === 'pan' || spaceHeld) return
    const targetEl = e.target as Element | null
    const clickedDev = targetEl?.closest('[data-device-id]')
    const rawDevIdRaw = clickedDev?.getAttribute('data-device-id') ?? null
    const rawDevId =
      rawDevIdRaw && !isDeviceOutsideFocusedRoom(rawDevIdRaw) ? rawDevIdRaw : null
    const clickedDevLocked = Boolean(rawDevId && checkDeviceLocked(rawDevId))
    if (
      clickedDevLocked &&
      rawDevId &&
      !relocateActive &&
      (activeTool === 'select' ||
        activeTool === 'move' ||
        activeTool === 'erase' ||
        activeTool === 'circuit_brush' ||
        activeTool === 'switch_link')
    ) {
      notifyDeviceLayerLocked(rawDevId)
      return
    }
    const clickedDevId = rawDevId && !clickedDevLocked ? rawDevId : null

    // 1. Explicit anchor relocate mode
    if (relocateActive && onRelocateClick) {
      const pt = getSnappedCoords(e.clientX, e.clientY, e.shiftKey)
      if (pt) onRelocateClick(pt.xMm, pt.yMm)
      return
    }

    // 2. Measure tool (Distance / Polyline Cable Run / Clearance Circle)
    if (isFloorplan && activeTool === 'measure') {
      const pt = getSnappedCoords(e.clientX, e.clientY, e.shiftKey)
      if (!pt) return
      if (measureMode === 'clearance') {
        onAddClearanceCircle?.(pt.xMm, pt.yMm)
        return
      }
      if (measureMode === 'polyline') {
        setPolyState((prev) => {
          const sameSheet = prev.sheetKey === sheetKey && !prev.closed
          const base = sameSheet ? prev.points : []
          return { sheetKey, points: [...base, { xMm: pt.xMm, yMm: pt.yMm }], closed: false }
        })
        return
      }
      const rp: OverlayRulerPoint = { xMm: pt.xMm, yMm: pt.yMm, xPct: pt.xPct, yPct: pt.yPct }
      if (!rulerStart || rulerEnd) {
        setRulerState({ sheetKey, start: rp, end: null })
      } else {
        setRulerState({ sheetKey, start: rulerStart, end: rp })
      }
      return
    }

    // 3. Place single IEC symbol (enforce active/target layer lock)
    if (isFloorplan && activeTool === 'place' && onPlaceAt) {
      if (checkPlacementBlocked(placeDeviceType)) return
      const pt = getSnappedCoords(e.clientX, e.clientY, e.shiftKey)
      if (!pt) return
      onPlaceAt(pt.xMm, pt.yMm, findRoomIdAtClient(targetEl))
      return
    }

    // 4. Linear / Grid Symbol Array (2-click, enforce active/target layer lock)
    if (isFloorplan && activeTool === 'array' && onPlaceArray) {
      if (checkPlacementBlocked(placeDeviceType)) return
      const pt = getSnappedCoords(e.clientX, e.clientY, e.shiftKey)
      if (!pt) return
      if (!arrayStart) {
        setArrayAnchor({ sheetKey, pt: { xMm: pt.xMm, yMm: pt.yMm } })
        return
      }
      const pts =
        arrayMode === 'grid'
          ? computeGridArray(arrayStart, { xMm: pt.xMm, yMm: pt.yMm }, arrayCols, arrayRows)
          : computeLinearArray(arrayStart, { xMm: pt.xMm, yMm: pt.yMm }, arrayCount)
      const roomId = findRoomIdAtClient(targetEl)
      onPlaceArray(pts.map((p) => ({ xMm: p.xMm, yMm: p.yMm, roomId })))
      setArrayAnchor({ sheetKey: 0, pt: null })
      return
    }

    // 5. Move device (click-pick then click-drop; direct drag is also handled on mouseDown/Up)
    if (isFloorplan && activeTool === 'move' && onMoveAt) {
      if (
        selection.kind !== 'device' &&
        selectedDeviceIds.length === 0 &&
        clickedDevId &&
        onSelectEntity
      ) {
        onSelectEntity({ kind: 'device', deviceId: clickedDevId })
        return
      }
      if (selection.kind === 'device' && checkDeviceLocked(selection.deviceId)) return
      const pt = getSnappedCoords(e.clientX, e.clientY, e.shiftKey)
      if (pt) onMoveAt(pt.xMm, pt.yMm)
      return
    }

    // 6. Copy / Clone device (pick source or stamp clone)
    if (isFloorplan && activeTool === 'copy' && onCopyPickOrStamp) {
      if (copySourceDeviceId && !clickedDevId) {
        const srcType =
          placedById.get(copySourceDeviceId)?.device_type ??
          customById.get(copySourceDeviceId)?.device_type ??
          placeDeviceType
        if (checkPlacementBlocked(srcType)) return
      }
      const pt = getSnappedCoords(e.clientX, e.clientY, e.shiftKey)
      if (!pt) return
      onCopyPickOrStamp(clickedDevId, pt.xMm, pt.yMm, findRoomIdAtClient(targetEl))
      return
    }

    // 7. Rapid Eraser (skips locked devices)
    if (isFloorplan && activeTool === 'erase' && onEraseOrRestoreDevice) {
      if (clickedDevId) onEraseOrRestoreDevice(clickedDevId)
      return
    }

    // 8. Circuit Brush painter (skips locked devices)
    if (isFloorplan && activeTool === 'circuit_brush' && onBrushCircuitDevice) {
      if (clickedDevId) onBrushCircuitDevice(clickedDevId, e.altKey)
      return
    }

    // 9. Switch Group Linker (skips locked devices)
    if (isFloorplan && activeTool === 'switch_link' && onLinkSwitchDevice) {
      if (clickedDevId) onLinkSwitchDevice(clickedDevId)
      return
    }

    // 10. Interactive Select mode on Floorplan or SLD
    if (!onSelectEntity || !targetEl) return

    if (clickedDevId) {
      if (isFloorplan && e.shiftKey && onToggleMultiSelect) {
        onToggleMultiSelect(clickedDevId)
        return
      }
      onSelectEntity({ kind: 'device', deviceId: clickedDevId })
      return
    }

    const circEl = targetEl.closest('[data-circuit-id]')
    if (circEl && !isFloorplan) {
      const circuitId = circEl.getAttribute('data-circuit-id')
      if (circuitId) {
        onSelectEntity({ kind: 'circuit', circuitId })
        return
      }
    }

    const boardEl = targetEl.closest('[data-board-id]')
    if (boardEl) {
      const boardId = boardEl.getAttribute('data-board-id')
      if (boardId) {
        onSelectEntity({ kind: 'board', boardId })
        return
      }
    }

    const roomEl = targetEl.closest('.room-poly[data-room-id]')
    if (roomEl) {
      const roomId = roomEl.getAttribute('data-room-id')
      if (roomId && (!focusedRoomId || roomId === focusedRoomId)) {
        onSelectEntity({ kind: 'room', roomId })
      }
    }
  }

  const handleViewportDoubleClick = (e: React.MouseEvent<HTMLDivElement>) => {
    if (
      isFloorplan &&
      activeTool === 'measure' &&
      measureMode === 'polyline' &&
      polyPoints.length >= 2
    ) {
      setPolyState((prev) =>
        prev.sheetKey === sheetKey
          ? {
              ...prev,
              points: prev.points.length > 2 ? prev.points.slice(0, -1) : prev.points,
              closed: true,
            }
          : prev,
      )
      return
    }
    if (isFloorplan && activeTool === 'select' && !relocateActive && onFocusRoom) {
      const targetEl = e.target as Element | null
      if (!targetEl?.closest('[data-device-id]') && !targetEl?.closest('[data-board-id]')) {
        const roomEl = targetEl?.closest('.room-poly[data-room-id]')
        const roomId = roomEl?.getAttribute('data-room-id')
        if (roomId) {
          onFocusRoom(roomId)
        }
      }
    }
  }

  const handleContextMenu = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!isFloorplan || !onContextMenuTarget) return
    e.preventDefault()
    invalidateSvgRect()
    const pt = getSnappedCoords(e.clientX, e.clientY, e.shiftKey)
    if (!pt) return
    const targetEl = e.target as Element | null
    const devEl = targetEl?.closest('[data-device-id]')
    const rawDevId = devEl?.getAttribute('data-device-id') ?? null
    const deviceId =
      rawDevId && !isDeviceOutsideFocusedRoom(rawDevId) && !checkDeviceLocked(rawDevId)
        ? rawDevId
        : null
    const devObj = deviceId ? placedById.get(deviceId) : undefined
    const customObj = deviceId ? customById.get(deviceId) : undefined
    const dType = devObj?.device_type ?? customObj?.device_type
    const effectiveCircuit = deviceId
      ? deviceCircuitOverrides[deviceId] ?? devObj?.circuit_id ?? customObj?.circuit_id ?? null
      : null
    const layerId =
      deviceId && dType ? resolveDeviceLayerId(deviceId, dType, deviceLayerOverrides) : undefined
    onContextMenuTarget({
      clientX: e.clientX,
      clientY: e.clientY,
      xMm: pt.xMm,
      yMm: pt.yMm,
      roomId: findRoomIdAtClient(targetEl),
      deviceId,
      deviceLabel: dType ? `${formatDeviceType(dType, isEl)} (${deviceId})` : deviceId ?? undefined,
      deviceType: dType,
      layerId,
      circuitId: effectiveCircuit,
      isDeleted: deviceId ? deletedDeviceIds.includes(deviceId) : false,
    })
  }

  const processMouseMove = (snap: PointerMoveSnapshot) => {
    if (dragMoveRef.current) {
      const dx = snap.clientX - dragMoveRef.current.startClientX
      const dy = snap.clientY - dragMoveRef.current.startClientY
      if (!dragMoveRef.current.active && Math.hypot(dx, dy) > 5) {
        dragMoveRef.current.active = true
        didDragRef.current = true
        const svgEl = svgElRef.current?.isConnected
          ? svgElRef.current
          : (svgElRef.current = findRootSvg(hostRef.current))
        if (svgEl) {
          const safeId = escapeCssAttrValue(dragMoveRef.current.deviceId)
          const els = Array.from(svgEl.querySelectorAll(`[data-device-id="${safeId}"]`))
          const origMap = origDevTransformsRef.current
          for (const el of els) {
            if (!origMap.has(el)) origMap.set(el, el.getAttribute('transform'))
          }
          dragMoveRef.current.cachedEls = els
        }
      }
      if (dragMoveRef.current.active) {
        const pt = getSnappedCoords(snap.clientX, snap.clientY, snap.shiftKey)
        if (pt) {
          const devId = dragMoveRef.current.deviceId
          const nextDrag: DragMoveState = {
            deviceId: devId,
            originMm: dragMoveRef.current.originMm,
            currentMm: { xMm: pt.xMm, yMm: pt.yMm },
          }
          // Apply 0ms imperative SVG transform directly onto cached elements (no querySelectorAll)
          const cachedEls = dragMoveRef.current.cachedEls
          const meta = svgGeom.archMeta
          const dev = placedById.get(devId)
          if (cachedEls && cachedEls.length > 0 && meta && dev) {
            const dxSvg = (pt.xMm - dev.location_mm.x_mm) * meta.scale
            const dySvg = -(pt.yMm - dev.location_mm.y_mm) * meta.scale
            const rotOvr = deviceRotationOverridesDeg[devId]
            const origAng = dev.wall_angle_deg ?? 0
            const deltaDeg = rotOvr !== undefined ? ((rotOvr - origAng + 540) % 360) - 180 : 0
            const tx = meta.padLeft + (dev.location_mm.x_mm - meta.minx) * meta.scale
            const ty = meta.padTop + (meta.maxy - dev.location_mm.y_mm) * meta.scale
            const ops: string[] = []
            if (Math.abs(dxSvg) >= 0.05 || Math.abs(dySvg) >= 0.05) {
              ops.push(`translate(${dxSvg.toFixed(1)} ${dySvg.toFixed(1)})`)
            }
            if (Math.abs(deltaDeg) >= 0.1) {
              ops.push(`rotate(${(-deltaDeg).toFixed(1)} ${tx.toFixed(1)} ${ty.toFixed(1)})`)
            }
            const prefix = ops.join(' ')
            const origMap = origDevTransformsRef.current
            for (const el of cachedEls) {
              if (!el.isConnected) continue
              const origT = origMap.get(el)
              if (prefix) el.setAttribute('transform', origT ? `${prefix} ${origT}` : prefix)
              else if (origT === null || origT === undefined) el.removeAttribute('transform')
              else el.setAttribute('transform', origT)
            }
          }
          dragMoveLatestRef.current = nextDrag
          setDragMoveDev(nextDrag)
          hoverSnapRef.current = pt.snap
          setHoverSnap(pt.snap)
          onCursorMm?.({ xMm: pt.xMm, yMm: pt.yMm, snapLabel: pt.snap.label || undefined })
        }
        return
      }
    }

    if (marqueeOriginRef.current) {
      const raw = getRawArchCoords(snap.clientX, snap.clientY)
      if (raw) {
        const o = marqueeOriginRef.current
        if (Math.abs(raw.xPct - o.xPct) > 0.4 || Math.abs(raw.yPct - o.yPct) > 0.4) {
          didDragRef.current = true
        }
        const x0Mm = Math.min(o.xMm, raw.xMm)
        const y0Mm = Math.min(o.yMm, raw.yMm)
        const x1Mm = Math.max(o.xMm, raw.xMm)
        const y1Mm = Math.max(o.yMm, raw.yMm)
        marqueeLatestRef.current = { x0Mm, y0Mm, x1Mm, y1Mm }
        setMarqueeBox({
          x0Pct: Math.min(o.xPct, raw.xPct),
          y0Pct: Math.min(o.yPct, raw.yPct),
          x1Pct: Math.max(o.xPct, raw.xPct),
          y1Pct: Math.max(o.yPct, raw.yPct),
          x0Mm,
          y0Mm,
          x1Mm,
          y1Mm,
        })
      }
      return
    }

    if (dragCandidateRef.current && containerRef.current && !panOriginRef.current) {
      const dx = snap.clientX - dragCandidateRef.current.x
      const dy = snap.clientY - dragCandidateRef.current.y
      if (Math.hypot(dx, dy) > 4) {
        panOriginRef.current = dragCandidateRef.current
        dragCandidateRef.current = null
        didDragRef.current = true
        setIsPanning(true)
        containerRef.current.scrollLeft = panOriginRef.current.sl - dx
        containerRef.current.scrollTop = panOriginRef.current.st - dy
        invalidateSvgRect()
        return
      }
    }
    if (panOriginRef.current && containerRef.current) {
      const dx = snap.clientX - panOriginRef.current.x
      const dy = snap.clientY - panOriginRef.current.y
      if (Math.abs(dx) > 3 || Math.abs(dy) > 3) {
        didDragRef.current = true
      }
      containerRef.current.scrollLeft = panOriginRef.current.sl - dx
      containerRef.current.scrollTop = panOriginRef.current.st - dy
      invalidateSvgRect()
      return
    }
    if (isFloorplan) {
      const pt = getSnappedCoords(snap.clientX, snap.clientY, snap.shiftKey, !isDraftingMode)
      if (pt) {
        if (isDraftingMode) {
          hoverSnapRef.current = pt.snap
          setHoverSnap(pt.snap)
          if (
            placeAngleDeg === null &&
            (activeTool === 'place' || activeTool === 'array' || activeTool === 'copy')
          ) {
            const idx = spatialIndexRef.current
            const ptMm = { xMm: pt.xMm, yMm: pt.yMm }
            const autoRot =
              idx && idx.hasWasm()
                ? idx.smartWallAngle(ptMm)
                : (() => {
                    const host = idx ? idx.findContainingRoom(ptMm) : null
                    return computeSmartWallAngleMm(
                      ptMm,
                      wallSegmentsRef.current,
                      host ? [host] : roomPolysRef.current,
                    )
                  })()
            setHoverAutoAngleDeg(autoRot.angleDeg)
          }
        } else if (hoverSnapRef.current !== null) {
          hoverSnapRef.current = null
          setHoverSnap(null)
        }
        onCursorMm?.({
          xMm: pt.xMm,
          yMm: pt.yMm,
          snapLabel: isDraftingMode && pt.snap.label ? pt.snap.label : undefined,
        })
      } else {
        if (hoverSnapRef.current !== null) {
          hoverSnapRef.current = null
          setHoverSnap(null)
        }
        onCursorMm?.(null)
      }
    }
  }

  useLayoutEffect(() => {
    processMouseMoveRef.current = processMouseMove
    onCursorMmRef.current = onCursorMm
    hoverSnapRef.current = hoverSnap
  })

  useEffect(() => {
    const snap = hoverSnapRef.current
    if (
      placeAngleDeg === null &&
      snap !== null &&
      (activeTool === 'place' || activeTool === 'array' || activeTool === 'copy')
    ) {
      const idx = spatialIndexRef.current
      const ptMm = { xMm: snap.xMm, yMm: snap.yMm }
      const autoRot =
        idx && idx.hasWasm()
          ? idx.smartWallAngle(ptMm)
          : (() => {
              const host = idx ? idx.findContainingRoom(ptMm) : null
              return computeSmartWallAngleMm(
                ptMm,
                wallSegmentsRef.current,
                host ? [host] : roomPolysRef.current,
              )
            })()
      setHoverAutoAngleDeg(autoRot.angleDeg)
    }
  }, [placeAngleDeg, activeTool])

  const flushPendingDragMove = () => {
    const snap = pendingMoveRef.current
    const hasActiveInteraction = Boolean(
      dragMoveRef.current ||
        marqueeOriginRef.current ||
        dragCandidateRef.current ||
        panOriginRef.current,
    )
    cancelPendingMove()
    if (snap && hasActiveInteraction) {
      processMouseMoveRef.current?.(snap)
    }
  }

  const handleMouseMove = (e: React.MouseEvent<HTMLDivElement>) => {
    const snapshot: PointerMoveSnapshot = {
      clientX: e.clientX,
      clientY: e.clientY,
      shiftKey: e.shiftKey,
      ctrlKey: e.ctrlKey,
      metaKey: e.metaKey,
      altKey: e.altKey,
      buttons: e.buttons,
    }
    pendingMoveRef.current = snapshot
    if (typeof window.requestAnimationFrame !== 'function') {
      pendingMoveRef.current = null
      processMouseMove(snapshot)
      return
    }
    if (moveRafRef.current === null) {
      moveRafRef.current = window.requestAnimationFrame(() => {
        moveRafRef.current = null
        const latest = pendingMoveRef.current
        pendingMoveRef.current = null
        if (latest) processMouseMoveRef.current?.(latest)
      })
    }
  }

  const handleMouseDown = (e: React.MouseEvent<HTMLDivElement>) => {
    const el = containerRef.current
    if (!el) return
    cancelPendingMove()
    invalidateSvgRect()
    dragMoveLatestRef.current = null
    marqueeLatestRef.current = null
    const wantExplicitPan =
      e.button === 1 || (e.button === 0 && (activeTool === 'pan' || spaceHeld || e.altKey))
    if (wantExplicitPan && activeTool !== 'circuit_brush') {
      e.preventDefault()
      didDragRef.current = false
      dragCandidateRef.current = null
      setIsPanning(true)
      panOriginRef.current = {
        x: e.clientX,
        y: e.clientY,
        sl: el.scrollLeft,
        st: el.scrollTop,
      }
      return
    }

    // Direct press-and-drag device in Move mode (skips locked devices)
    if (
      e.button === 0 &&
      isFloorplan &&
      activeTool === 'move' &&
      !relocateActive &&
      onMoveDeviceTo
    ) {
      const devEl = (e.target as Element | null)?.closest('[data-device-id]')
      const devId = devEl?.getAttribute('data-device-id')
      if (devId && !isDeviceOutsideFocusedRoom(devId) && !checkDeviceLocked(devId)) {
        const origin = getEffectiveDeviceCoord(
          devId,
          placedDevices,
          pendingCustomDevices,
          movedDevicesMm,
        )
        if (origin) {
          e.preventDefault()
          didDragRef.current = false
          dragMoveRef.current = {
            deviceId: devId,
            originMm: origin,
            startClientX: e.clientX,
            startClientY: e.clientY,
            active: false,
            cachedEls: null,
          }
          return
        }
      }
    }

    // Shift+drag marquee box selection in Select mode
    if (
      e.button === 0 &&
      e.shiftKey &&
      isFloorplan &&
      activeTool === 'select' &&
      !relocateActive &&
      onMarqueeSelect
    ) {
      const devEl = (e.target as Element | null)?.closest('[data-device-id]')
      if (!devEl) {
        const raw = getRawArchCoords(e.clientX, e.clientY)
        if (raw) {
          e.preventDefault()
          didDragRef.current = false
          marqueeOriginRef.current = raw
          return
        }
      }
    }

    // Effortless drag-to-pan when zoomed in during normal Select mode
    const isScrollable =
      el.scrollWidth > el.clientWidth + 2 || el.scrollHeight > el.clientHeight + 2
    if (e.button === 0 && activeTool === 'select' && !relocateActive && isScrollable) {
      didDragRef.current = false
      dragCandidateRef.current = {
        x: e.clientX,
        y: e.clientY,
        sl: el.scrollLeft,
        st: el.scrollTop,
      }
    }
  }

  const stopInteraction = () => {
    flushPendingDragMove()

    const prevDrag = dragMoveRef.current
    const finalDrag = dragMoveLatestRef.current
    if (prevDrag?.cachedEls) {
      const origMap = origDevTransformsRef.current
      for (const el of prevDrag.cachedEls) {
        if (!el.isConnected) continue
        const prevT = origMap.get(el)
        if (prevT === null || prevT === undefined) el.removeAttribute('transform')
        else el.setAttribute('transform', prevT)
      }
    }
    if (prevDrag?.active && finalDrag && onMoveDeviceTo) {
      onMoveDeviceTo(finalDrag.deviceId, finalDrag.currentMm.xMm, finalDrag.currentMm.yMm)
    }
    dragMoveRef.current = null
    dragMoveLatestRef.current = null
    setDragMoveDev(null)

    const finalMarquee = marqueeLatestRef.current
    if (marqueeOriginRef.current && finalMarquee && onMarqueeSelect) {
      const { x0Mm, y0Mm, x1Mm, y1Mm } = finalMarquee
      if (Math.abs(x1Mm - x0Mm) > 100 || Math.abs(y1Mm - y0Mm) > 100) {
        const hits: string[] = []
        for (const d of placedDevices) {
          if (deletedSet.has(d.device_id)) continue
          if (isDeviceOutsideFocusedRoom(d.device_id)) continue
          if (checkDeviceLocked(d.device_id)) continue
          const moved = movedDevicesMm[d.device_id]
          const x = moved ? moved[0] : d.location_mm.x_mm
          const y = moved ? moved[1] : d.location_mm.y_mm
          if (x >= x0Mm && x <= x1Mm && y >= y0Mm && y <= y1Mm) hits.push(d.device_id)
        }
        for (const c of pendingCustomDevices) {
          if (isDeviceOutsideFocusedRoom(c.device_id)) continue
          if (checkDeviceLocked(c.device_id)) continue
          if (c.x_mm >= x0Mm && c.x_mm <= x1Mm && c.y_mm >= y0Mm && c.y_mm <= y1Mm) {
            hits.push(c.device_id)
          }
        }
        onMarqueeSelect(hits)
      }
    }
    marqueeOriginRef.current = null
    marqueeLatestRef.current = null
    setMarqueeBox(null)

    setIsPanning(false)
    panOriginRef.current = null
    dragCandidateRef.current = null
  }

  useLayoutEffect(() => {
    stopInteractionRef.current = stopInteraction
  })

  // Keep active mouse drags/pans/marquees alive when cursor briefly exits viewport edge
  useEffect(() => {
    const onWinMouseUp = () => {
      if (
        dragMoveRef.current ||
        marqueeOriginRef.current ||
        panOriginRef.current ||
        dragCandidateRef.current
      ) {
        stopInteractionRef.current?.()
      }
    }
    window.addEventListener('mouseup', onWinMouseUp)
    return () => window.removeEventListener('mouseup', onWinMouseUp)
  }, [])

  // Touch & stylus PointerEvents for tablet/iPad pan and 2-finger pinch-to-zoom
  const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.pointerType === 'mouse') return
    const el = containerRef.current
    if (!el) return
    try {
      el.setPointerCapture(e.pointerId)
    } catch {
      // ignore synthetic pointers
    }
    touchPointersRef.current.set(e.pointerId, { x: e.clientX, y: e.clientY })
    const pts = Array.from(touchPointersRef.current.values())
    const p0 = pts[0]
    const p1 = pts[1]
    if (pts.length === 2 && p0 && p1) {
      const dist = Math.hypot(p1.x - p0.x, p1.y - p0.y)
      pinchStateRef.current = {
        initialDist: Math.max(dist, 1),
        lastZoomAppliedDist: Math.max(dist, 1),
        midX: (p0.x + p1.x) * 0.5,
        midY: (p0.y + p1.y) * 0.5,
        sl: el.scrollLeft,
        st: el.scrollTop,
      }
      panOriginRef.current = null
      dragCandidateRef.current = null
      setIsPanning(true)
    } else if (pts.length === 1 && (activeTool === 'select' || activeTool === 'pan')) {
      pinchStateRef.current = null
      panOriginRef.current = {
        x: e.clientX,
        y: e.clientY,
        sl: el.scrollLeft,
        st: el.scrollTop,
      }
      setIsPanning(true)
    }
  }

  const handlePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.pointerType === 'mouse') return
    if (!touchPointersRef.current.has(e.pointerId)) return
    touchPointersRef.current.set(e.pointerId, { x: e.clientX, y: e.clientY })
    const el = containerRef.current
    if (!el) return
    const pts = Array.from(touchPointersRef.current.values())
    const p0 = pts[0]
    const p1 = pts[1]
    if (pts.length === 2 && p0 && p1 && pinchStateRef.current) {
      const dist = Math.hypot(p1.x - p0.x, p1.y - p0.y)
      const midX = (p0.x + p1.x) * 0.5
      const midY = (p0.y + p1.y) * 0.5
      el.scrollLeft = pinchStateRef.current.sl - (midX - pinchStateRef.current.midX)
      el.scrollTop = pinchStateRef.current.st - (midY - pinchStateRef.current.midY)
      const ratio = dist / Math.max(pinchStateRef.current.lastZoomAppliedDist, 1)
      if (ratio >= 1.12 || ratio <= 0.89) {
        zoomByDelta(ratio > 1 ? 25 : -25)
        pinchStateRef.current.lastZoomAppliedDist = Math.max(dist, 1)
      }
      invalidateSvgRect()
    } else if (pts.length === 1 && panOriginRef.current) {
      el.scrollLeft = panOriginRef.current.sl - (e.clientX - panOriginRef.current.x)
      el.scrollTop = panOriginRef.current.st - (e.clientY - panOriginRef.current.y)
      invalidateSvgRect()
    }
  }

  const handlePointerUpOrCancel = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.pointerType === 'mouse') return
    const el = containerRef.current
    if (el) {
      try {
        if (el.hasPointerCapture(e.pointerId)) el.releasePointerCapture(e.pointerId)
      } catch {
        // ignore
      }
    }
    touchPointersRef.current.delete(e.pointerId)
    if (touchPointersRef.current.size < 2) {
      pinchStateRef.current = null
    }
    if (touchPointersRef.current.size === 0) {
      panOriginRef.current = null
      setIsPanning(false)
    }
  }

  // Structural layer signature excludes opacity so dragging opacity sliders never rebuilds <style>
  const layerCssSignature = useMemo(() => {
    if (!layerState) return ''
    return layerState.layers
      .map((l) => `${l.id}:${l.visible ? 1 : 0}:${l.locked ? 1 : 0}:${l.color}:${l.isCustom ? 1 : 0}`)
      .join('|')
  }, [layerState])

  // Apply layer opacities imperatively via CSS custom properties on shellRef (0ms, zero CSS re-parse)
  useLayoutEffect(() => {
    const shell = shellRef.current
    if (!shell || !layerState) return
    for (const lyr of layerState.layers) {
      shell.style.setProperty(layerOpacityVarName(lyr.id), lyr.opacity.toFixed(2))
    }
  }, [layerState, shellRef])

  const structuralLayerState = useMemo(
    () =>
      layerState
        ? {
            ...layerState,
            layers: layerState.layers.map((l) => ({ ...l, opacity: 1 })),
          }
        : undefined,
    // Intentionally keyed on structural signature so pure opacity drags skip CSS regeneration
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [layerCssSignature],
  )

  const scopedDynamicCss = useMemo(
    () =>
      buildScopedCadCss({
        id,
        isFloorplan,
        activeTool,
        relocateActive,
        brushCircuitId,
        selection,
        selectedDeviceIds,
        deletedDeviceIds,
        hiddenLayers,
        layerState: structuralLayerState,
        deviceLayerOverrides,
        focusedRoomId,
        roomContextMode,
        useOpacityVars: Boolean(structuralLayerState),
      }),
    [
      activeTool,
      brushCircuitId,
      deletedDeviceIds,
      deviceLayerOverrides,
      focusedRoomId,
      hiddenLayers,
      id,
      isFloorplan,
      relocateActive,
      roomContextMode,
      selectedDeviceIds,
      selection,
      structuralLayerState,
    ],
  )

  const visiblePendingCustomDevices = useMemo(
    () =>
      focusedRoomId
        ? pendingCustomDevices.filter((d) => !d.room_id || d.room_id === focusedRoomId)
        : pendingCustomDevices,
    [focusedRoomId, pendingCustomDevices],
  )

  const visibleDeletedDeviceIds = useMemo(
    () =>
      focusedRoomId
        ? deletedDeviceIds.filter((delId) => !isDeviceOutsideFocusedRoom(delId))
        : deletedDeviceIds,
    [deletedDeviceIds, focusedRoomId, isDeviceOutsideFocusedRoom],
  )

  const movedEntries = useMemo(
    () =>
      Object.entries(movedDevicesMm).filter(([devId, [nx, ny]]) => {
        if (deletedSet.has(devId)) return false
        if (isDeviceOutsideFocusedRoom(devId)) return false
        const orig = placedById.get(devId)
        if (!orig) return false
        return Math.hypot(orig.location_mm.x_mm - nx, orig.location_mm.y_mm - ny) >= 2
      }),
    [deletedSet, isDeviceOutsideFocusedRoom, movedDevicesMm, placedById],
  )
  const reassignedEntries = useMemo(
    () =>
      focusedRoomId
        ? Object.entries(deviceCircuitOverrides).filter(
            ([devId]) => !isDeviceOutsideFocusedRoom(devId),
          )
        : Object.entries(deviceCircuitOverrides),
    [deviceCircuitOverrides, focusedRoomId, isDeviceOutsideFocusedRoom],
  )

  const switchLinkArcs = useMemo(() => {
    const groups = new Map<string, Array<{ id: string; isSw: boolean; pt: PointMm }>>()
    for (const [devId, grp] of Object.entries(switchGroupOverrides)) {
      if (!grp) continue
      if (isDeviceOutsideFocusedRoom(devId)) continue
      const pt = getEffectiveDeviceCoord(devId, placedDevices, pendingCustomDevices, movedDevicesMm)
      if (!pt) continue
      const dev = placedById.get(devId)
      const cust = customById.get(devId)
      const dt = (dev?.device_type ?? cust?.device_type ?? '').toLowerCase()
      const isSw =
        dt.includes('switch') ||
        dt.includes('dimmer') ||
        dt.includes('pushbutton') ||
        dt.includes('knx')
      const arr = groups.get(grp) ?? []
      arr.push({ id: devId, isSw, pt })
      groups.set(grp, arr)
    }
    const arcs: Array<{ key: string; grp: string; a: PointMm; b: PointMm }> = []
    for (const [grp, members] of groups.entries()) {
      if (members.length < 2) continue
      const hub = members.find((m) => m.isSw) ?? members[0]
      if (!hub) continue
      for (const m of members) {
        if (m.id === hub.id) continue
        arcs.push({ key: `${grp}:${hub.id}:${m.id}`, grp, a: hub.pt, b: m.pt })
      }
    }
    return arcs
  }, [
    customById,
    isDeviceOutsideFocusedRoom,
    movedDevicesMm,
    pendingCustomDevices,
    placedById,
    placedDevices,
    switchGroupOverrides,
  ])

  const arrayPreviewPoints = useMemo<PointMm[]>(() => {
    if (activeTool !== 'array' || !arrayStart || !hoverSnap) return []
    const end = { xMm: hoverSnap.xMm, yMm: hoverSnap.yMm }
    return arrayMode === 'grid'
      ? computeGridArray(arrayStart, end, arrayCols, arrayRows)
      : computeLinearArray(arrayStart, end, arrayCount)
  }, [activeTool, arrayCols, arrayCount, arrayMode, arrayRows, arrayStart, hoverSnap])

  const hasContextBar = Boolean(contextBar)
  const hasModeBanner = Boolean(modeBanner)
  const hasRulerReadout = Boolean(rulerStart)
  const hasPolyPoints = polyPoints.length > 0
  const hasPinnedDims = pinnedDims.length > 0
  const pendingCustomCount = pendingCustomDevices.length
  const movedDeviceCount = movedEntries.length
  const deletedDeviceCount = deletedDeviceIds.length

  useLayoutEffect(() => {
    svgRectRef.current = null
  }, [
    safeSvgMarkup,
    effectiveViewMode,
    focusedRoomId,
    isFloorplan,
    zoomPct,
    fitToViewport,
    stageStyle,
    activeTool,
    arrayMode,
    measureMode,
    relocateActive,
    hasContextBar,
    hasModeBanner,
    hasRulerReadout,
    hasPolyPoints,
    hasPinnedDims,
    pendingCustomCount,
    movedDeviceCount,
    deletedDeviceCount,
    svgRectRef,
  ])

  const rulerMeasurement =
    rulerStart && rulerEnd ? measureDistanceMm(rulerStart, rulerEnd) : null
  const liveRulerEnd: PointMm | null =
    activeTool === 'measure' && measureMode === 'distance' && rulerStart && !rulerEnd && hoverSnap
      ? { xMm: hoverSnap.xMm, yMm: hoverSnap.yMm }
      : null
  const activeRulerDelta =
    rulerStart && (rulerEnd || liveRulerEnd)
      ? (() => {
          const b = rulerEnd ?? liveRulerEnd!
          const m = measureDistanceMm(rulerStart, b)
          return {
            ...m,
            dxMm: Math.round(b.xMm - rulerStart.xMm),
            dyMm: Math.round(b.yMm - rulerStart.yMm),
            angle: computeAngleDeg(rulerStart, b),
          }
        })()
      : null

  const polyWithHover = useMemo(
    () =>
      activeTool === 'measure' &&
      measureMode === 'polyline' &&
      polyPoints.length > 0 &&
      !polyClosed &&
      hoverSnap
        ? [...polyPoints, { xMm: hoverSnap.xMm, yMm: hoverSnap.yMm }]
        : polyPoints,
    [activeTool, hoverSnap, measureMode, polyClosed, polyPoints],
  )
  const polyMetrics = useMemo(
    () => (polyWithHover.length >= 2 ? computePolylineLengthMm(polyWithHover) : null),
    [polyWithHover],
  )

  const viewportCursor = isPanning
    ? 'grabbing'
    : activeTool === 'pan' || spaceHeld
      ? 'grab'
      : isDraftingMode
        ? 'crosshair'
        : activeTool === 'erase' || activeTool === 'circuit_brush' || activeTool === 'switch_link'
          ? 'cell'
          : !fitToViewport && zoomPct > 100
            ? 'grab'
            : 'default'

  const gridPattern = useMemo(() => {
    if (!isFloorplan || !draftingAids.gridVisible || !svgGeom.archMeta) return null
    const baseStep = Math.max(
      250,
      draftingAids.gridStepMm >= 250 ? draftingAids.gridStepMm : draftingAids.gridStepMm * 5,
    )
    const stepPx = baseStep * svgGeom.archMeta.scale
    const wPct = (stepPx / Math.max(activeVb.w, 1)) * 100
    const hPct = (stepPx / Math.max(activeVb.h, 1)) * 100
    if (wPct < 0.8 || hPct < 0.8) return null
    const origin = toPct(0, 0)
    return {
      xPct: ((origin.leftPct % wPct) + wPct) % wPct,
      yPct: ((origin.topPct % hPct) + hPct) % hPct,
      wPct,
      hPct,
      majorW: wPct * 2,
      majorH: hPct * 2,
      stepMm: baseStep,
    }
  }, [
    activeVb.h,
    activeVb.w,
    draftingAids.gridStepMm,
    draftingAids.gridVisible,
    isFloorplan,
    svgGeom.archMeta,
    toPct,
  ])

  const copySourceType = useMemo(() => {
    if (!copySourceDeviceId) return null
    return (
      placedById.get(copySourceDeviceId)?.device_type ??
      customById.get(copySourceDeviceId)?.device_type ??
      null
    )
  }, [copySourceDeviceId, customById, placedById])

  const movingDeviceMeta = useMemo(() => {
    if (activeTool !== 'move' || selection.kind !== 'device') return null
    const devId = selection.deviceId
    const placed = placedById.get(devId)
    const custom = customById.get(devId)
    const deviceType = placed?.device_type ?? custom?.device_type ?? null
    const ovr = deviceRotationOverridesDeg[devId]
    const angleDeg =
      (((ovr ?? custom?.wall_angle_deg ?? placed?.wall_angle_deg ?? 0) % 360) + 360) % 360
    const isManual =
      ovr !== undefined ||
      custom?.wall_angle_deg !== undefined ||
      Boolean(placed?.rotation_is_manual)
    return { devId, deviceType, angleDeg, isManual }
  }, [activeTool, customById, deviceRotationOverridesDeg, placedById, selection])

  const activeGhostCode =
    activeTool === 'copy'
      ? (copySourceType ? SYMBOL_SHORT_CODE[copySourceType] : null) ?? 'CO'
      : activeTool === 'move'
        ? (movingDeviceMeta?.deviceType ? SYMBOL_SHORT_CODE[movingDeviceMeta.deviceType] : null) ??
          '⇄'
        : SYMBOL_SHORT_CODE[placeDeviceType] ?? '+'

  const movePreviewVec = useMemo(() => {
    if (dragMoveDev) {
      return { from: dragMoveDev.originMm, to: dragMoveDev.currentMm }
    }
    if (activeTool === 'move' && hoverSnap && activeAnchorMm) {
      return { from: activeAnchorMm, to: { xMm: hoverSnap.xMm, yMm: hoverSnap.yMm } }
    }
    return null
  }, [activeAnchorMm, activeTool, dragMoveDev, hoverSnap])

  return (
    <div ref={shellRef} className="svg-sheet-shell">
      {scopedDynamicCss && <style>{scopedDynamicCss}</style>}
      <div ref={toolbarRef} className="svg-toolbar">
        <div className="svg-tb-group">
          {title && <strong className="svg-tb-title">{title}</strong>}
          {extraToolbar}
        </div>
        <div className="svg-tb-group">
          {rulerStart && (
            <div className="ruler-readout" id="rulerReadout">
              {rulerMeasurement ? (
                <>
                  <span className="mono">
                    {rulerMeasurement.m.toFixed(2)} m ({rulerMeasurement.mm} mm)
                  </span>
                  {activeRulerDelta && (
                    <span className="ruler-delta mono">
                      Δ{activeRulerDelta.dxMm},{activeRulerDelta.dyMm} · {activeRulerDelta.angle}°
                    </span>
                  )}
                  <span
                    className={`badge ${rulerMeasurement.passesEac3m ? 'b-pass' : 'b-warn'}`}
                    title={
                      isEl
                        ? 'Απόσταση αποκλεισμού ρευματοδοτών λουτρού 3.0 m (ΑΗΚ 17η Έκδ.)'
                        : 'Cyprus EAC 17th Ed. 3.0m bathroom socket clearance'
                    }
                  >
                    {rulerMeasurement.passesEac3m
                      ? isEl
                        ? '≥3.0m ΑΗΚ ΟΚ'
                        : '≥3.0m EAC OK'
                      : isEl
                        ? '<3.0m Αποκλ. Λουτρού'
                        : '<3.0m Bath Excl'}
                  </span>
                  <button
                    type="button"
                    className="btn btn-secondary btn-xs"
                    title={isEl ? 'Καρφίτσωμα μέτρησης στο σχέδιο' : 'Pin dimension on plan'}
                    onClick={() => {
                      if (rulerStart && rulerEnd) {
                        setPinnedDims((prev) => [
                          ...prev,
                          {
                            id: pinIdRef.current++,
                            a: { xMm: rulerStart.xMm, yMm: rulerStart.yMm },
                            b: { xMm: rulerEnd.xMm, yMm: rulerEnd.yMm },
                          },
                        ])
                        setRulerState({ sheetKey: 0, start: null, end: null })
                      }
                    }}
                  >
                    {isEl ? 'Καρφ.' : 'Pin'}
                  </button>
                </>
              ) : (
                <span>
                  {activeRulerDelta
                    ? `${activeRulerDelta.m.toFixed(2)} m (${activeRulerDelta.mm} mm)`
                    : isEl
                      ? 'Κλικ στο 2ο σημείο...'
                      : 'Click 2nd point...'}
                </span>
              )}
              <button
                type="button"
                className="btn btn-secondary btn-xs"
                onClick={() => setRulerState({ sheetKey: 0, start: null, end: null })}
              >
                ✕
              </button>
            </div>
          )}

          {polyPoints.length > 0 && (
            <div className="ruler-readout" id="polylineReadout">
              <span className="mono">
                {isEl ? 'Όδευση' : 'Run'}:{' '}
                <strong>{polyMetrics ? `${polyMetrics.totalM.toFixed(2)} m` : '0.00 m'}</strong> (
                {polyPoints.length} {isEl ? 'σημ.' : 'pts'})
              </span>
              {!polyClosed && (
                <button
                  type="button"
                  className="btn btn-secondary btn-xs"
                  onClick={() =>
                    setPolyState((p) => (p.sheetKey === sheetKey ? { ...p, closed: true } : p))
                  }
                >
                  {isEl ? 'Τέλος' : 'Done'}
                </button>
              )}
              <button
                type="button"
                className="btn btn-secondary btn-xs"
                onClick={() => setPolyState({ sheetKey: 0, points: [], closed: false })}
              >
                ✕
              </button>
            </div>
          )}

          {pinnedDims.length > 0 && (
            <button
              type="button"
              className="btn btn-secondary btn-xs"
              onClick={() => setPinnedDims([])}
              title={isEl ? 'Καθαρισμός καρφιτσωμένων μετρήσεων' : 'Clear pinned dimensions'}
            >
              {isEl
                ? `Καθαρ. ${pinnedDims.length}`
                : `Clear ${pinnedDims.length} pin${pinnedDims.length > 1 ? 's' : ''}`}
            </button>
          )}

          {hasPlanFocus && (
            <div
              className="view-mode-seg"
              role="group"
              aria-label={isEl ? 'Λειτουργία Προβολής Σχεδίου' : 'Drawing View Mode'}
            >
              <button
                id="btnViewPlanFocus"
                type="button"
                className={`btn btn-xs ${effectiveViewMode === 'plan' ? 'btn-accent' : 'btn-secondary'}`}
                title={
                  isEl
                    ? 'Μεγιστοποίηση κάτοψης χωρίς κενά περιθώρια εκτύπωσης (η εκτύπωση PDF/DXF παραμένει πλήρης ISO)'
                    : 'Fill viewport with floorplan geometry (PDF/DXF print stays full ISO sheet)'
                }
                onClick={() => {
                  setSheetViewMode('plan')
                  resetFit()
                }}
              >
                <IconPlanCrop size={12} /> {isEl ? 'Κάτοψη' : 'Plan'}
              </button>
              <button
                id="btnViewIsoSheet"
                type="button"
                className={`btn btn-xs ${effectiveViewMode === 'sheet' ? 'btn-accent' : 'btn-secondary'}`}
                title={
                  isEl
                    ? 'Πλήρης προεπισκόπηση φύλλου εκτύπωσης ISO 5457 (περιθώριο 20mm, υπόμνημα & πινακίδα ΕΤΕΚ)'
                    : 'Full ISO 5457 print sheet preview (20mm filing margin, legend & ETEK title block)'
                }
                onClick={() => {
                  setSheetViewMode('sheet')
                  resetFit()
                }}
              >
                <IconIsoSheet size={12} /> {isEl ? 'Φύλλο' : 'Sheet'}
              </button>
            </div>
          )}
          <button
            type="button"
            className="btn btn-secondary btn-xs"
            data-zoom="out"
            title={isEl ? 'Σμίκρυνση (ή κύλιση τροχού κάτω)' : 'Zoom Out (or scroll wheel down)'}
            onClick={() => zoomByDelta(-25)}
          >
            −
          </button>
          <span
            id={`zoomLbl_${id}`}
            className="mono"
            style={{ fontSize: '10.5px', minWidth: '34px', textAlign: 'center' }}
            title={
              isEl
                ? 'Κύλιση τροχού πάνω στο σχέδιο για ζουμ (50%–600%) · Σύρετε για μετακίνηση'
                : 'Scroll wheel on plan to zoom (50%–600%) · Drag to pan when zoomed'
            }
          >
            {zoomPct}%
          </span>
          <button
            type="button"
            className="btn btn-secondary btn-xs"
            data-zoom="in"
            title={isEl ? 'Μεγέθυνση (ή κύλιση τροχού πάνω)' : 'Zoom In (or scroll wheel up)'}
            onClick={() => zoomByDelta(25)}
          >
            +
          </button>
          <button
            type="button"
            className={`btn btn-xs ${fitToViewport ? 'btn-accent' : 'btn-secondary'}`}
            data-zoom="fit"
            title={isEl ? 'Προσαρμογή σχεδίου στην οθόνη' : 'Fit drawing to viewport'}
            onClick={resetFit}
          >
            {isEl ? 'Προσ.' : 'Fit'}
          </button>
          <button
            type="button"
            className="btn btn-secondary btn-xs"
            data-action="fullscreen"
            aria-label={isEl ? 'Πλήρης Οθόνη' : 'Fullscreen'}
            title={isEl ? 'Πλήρης Οθόνη' : 'Fullscreen'}
            onClick={() => onOpenFullscreen(resolvedTitle, svgMarkup)}
          >
            ⛶
          </button>
          <button
            type="button"
            className="btn btn-secondary btn-xs"
            data-action="save-svg"
            aria-label={isEl ? 'Αποθήκευση SVG' : 'Save SVG'}
            title={isEl ? 'Αποθήκευση αρχείου SVG' : 'Save SVG file'}
            onClick={handleDownloadSvg}
          >
            SVG
          </button>
        </div>
      </div>

      {contextBar}

      <div
        id={id}
        ref={containerRef}
        className={`svg-viewport ${isFloorplan ? 'is-floorplan-vp' : ''} ${fitToViewport ? 'is-fit' : ''} ${effectiveViewMode === 'sheet' ? 'is-iso-sheet' : 'is-plan-focus'} ${isRoomFocused && effectiveViewMode === 'plan' ? 'is-room-focus' : ''}`}
        data-view-mode={effectiveViewMode}
        data-focused-room={isRoomFocused && focusedRoomId ? focusedRoomId : undefined}
        data-room-context={isRoomFocused && focusedRoomId ? roomContextMode : undefined}
        style={{ cursor: viewportCursor, touchAction: 'none' }}
        onClick={handleViewportClick}
        onDoubleClick={handleViewportDoubleClick}
        onContextMenu={handleContextMenu}
        onMouseMove={handleMouseMove}
        onMouseDown={handleMouseDown}
        onMouseUp={stopInteraction}
        onMouseEnter={invalidateSvgRect}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUpOrCancel}
        onPointerCancel={handlePointerUpOrCancel}
        onMouseLeave={() => {
          const dragging = Boolean(
            dragMoveRef.current?.active ||
              marqueeOriginRef.current ||
              panOriginRef.current,
          )
          if (!dragging) {
            stopInteraction()
            cancelPendingMove()
            invalidateSvgRect()
            if (hoverSnapRef.current !== null) {
              hoverSnapRef.current = null
              setHoverSnap(null)
            }
            onCursorMm?.(null)
          }
        }}
      >
        {modeBanner && (
          <div className="cad-mode-banner-anchor">
            <div className="cad-mode-banner" id="cadModeBanner">
              <span>{modeBanner}</span>
              {onCancelMode && (
                <button
                  type="button"
                  className="btn btn-secondary btn-xs"
                  onClick={(e) => {
                    e.stopPropagation()
                    onCancelMode()
                  }}
                >
                  Esc
                </button>
              )}
            </div>
          </div>
        )}

        <div
          ref={stageRef}
          className={`svg-canvas-stage ${fitToViewport ? 'is-fit' : ''} ${hasFixedStageSize ? 'has-fixed-size' : ''}`}
          style={stageStyle}
        >
          <div className="svg-gpu-stage" style={innerStageStyle}>
            <div
              ref={hostRef}
              className="svg-markup-host"
              // Server-generated deterministic SVG from trusted FastAPI backend
              dangerouslySetInnerHTML={svgInnerHtml}
            />
          </div>

          <CadVectorOverlay
            id={id}
            hasArchMeta={Boolean(svgGeom.archMeta)}
            activeTool={activeTool}
            measureMode={measureMode}
            arrayMode={arrayMode}
            isDraftingMode={isDraftingMode}
            draftingAids={draftingAids}
            gridPattern={gridPattern}
            clearanceCircles={clearanceCircles}
            clearanceRadiusMm={clearanceRadiusMm}
            switchLinkArcs={switchLinkArcs}
            movedEntries={movedEntries}
            placedById={placedById}
            movePreviewVec={movePreviewVec}
            hasActiveDragMove={Boolean(dragMoveDev)}
            arrayStart={arrayStart}
            arrayPreviewPoints={arrayPreviewPoints}
            pinnedDims={pinnedDims}
            rulerStart={rulerStart}
            rulerEnd={rulerEnd}
            liveRulerEnd={liveRulerEnd}
            polyPoints={polyPoints}
            polyWithHover={polyWithHover}
            polyClosed={polyClosed}
            hoverSnap={hoverSnap}
            toPct={toPct}
            mmRadiusToPct={mmRadiusToPct}
          />

          <CadHtmlOverlays
            isEl={isEl}
            isFloorplan={isFloorplan}
            hasArchMeta={Boolean(svgGeom.archMeta)}
            activeTool={activeTool}
            isDraftingMode={isDraftingMode}
            selection={selection}
            selectedSet={selectedSet}
            deletedSet={deletedSet}
            deletedDeviceIds={visibleDeletedDeviceIds}
            pendingCustomDevices={visiblePendingCustomDevices}
            placedDevices={placedDevices}
            placedById={placedById}
            customById={customById}
            movedDevicesMm={movedDevicesMm}
            deviceRotationOverridesDeg={deviceRotationOverridesDeg}
            reassignedEntries={reassignedEntries}
            dragMoveDev={dragMoveDev}
            movePreviewVec={movePreviewVec}
            movingDeviceMeta={movingDeviceMeta}
            copySourceDeviceId={copySourceDeviceId}
            arrayStart={arrayStart}
            arrayPreviewPoints={arrayPreviewPoints}
            activeGhostCode={activeGhostCode}
            placeAngleDeg={placeAngleDeg}
            hoverAutoAngleDeg={hoverAutoAngleDeg}
            hoverSnap={hoverSnap}
            pinnedDims={pinnedDims}
            rulerStart={rulerStart}
            rulerEnd={rulerEnd}
            liveRulerEnd={liveRulerEnd}
            activeRulerDelta={activeRulerDelta}
            polyWithHover={polyWithHover}
            polyMetrics={polyMetrics}
            marqueeBox={marqueeBox}
            toPct={toPct}
          />
        </div>
      </div>
    </div>
  )
}

export const SvgSheetViewer = memo(SvgSheetViewerImpl)
