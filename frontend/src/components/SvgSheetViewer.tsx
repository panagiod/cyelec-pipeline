import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { SYMBOL_SHORT_CODE } from '../data/symbolCatalog'
import { formatDeviceType } from '../i18n/labels'
import { measureDistanceMm } from '../state/useCadOverrides'
import type {
  ArrayMode,
  CadLayerKey,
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
import { escapeCssAttrValue, sanitizeSvgMarkup } from '../utils/sanitize'
import {
  type ZoomAnchor,
  applyZoomAnchor,
  captureViewportCenterAnchor,
  captureZoomAnchor,
  computeWheelZoomPct,
} from '../utils/zoomMath'
import type { CadContextMenuTarget } from './CadContextMenu'
import { IconIsoSheet, IconPlanCrop } from './CadIcons'

const EMPTY_CLEARANCE_CIRCLES: ClearanceCircle[] = []
const EMPTY_SELECTION: CadSelection = { kind: 'none' }
const EMPTY_STRING_ARRAY: string[] = []
const EMPTY_HIDDEN_LAYERS: Partial<Record<CadLayerKey, boolean>> = {}
const EMPTY_CUSTOM_DEVICES: CustomDeviceDraft[] = []
const EMPTY_MOVED_DEVICES: Record<string, [number, number]> = {}
const EMPTY_STR_RECORD: Record<string, string> = {}
const EMPTY_NUM_RECORD: Record<string, number> = {}
const EMPTY_PLACED_DEVICES: PlacedDeviceModel[] = []

interface PinnedDimension {
  id: number
  a: PointMm
  b: PointMm
}

export interface ClearanceCircle {
  id: number
  xMm: number
  yMm: number
  radiusMm: number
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
  onCopyPickOrStamp?: (targetDeviceId: string | null, xMm: number, yMm: number, roomId: string) => void
  onEraseOrRestoreDevice?: (deviceId: string) => void
  onBrushCircuitDevice?: (deviceId: string, altPick: boolean) => void
  onLinkSwitchDevice?: (deviceId: string) => void
  onRelocateClick?: (xMm: number, yMm: number) => void
  onCursorMm?: (coords: CursorCoords | null) => void
  onContextMenuTarget?: (target: CadContextMenuTarget) => void
  onOpenFullscreen: (title: string, svgMarkup: string) => void
}

interface RulerPoint {
  xMm: number
  yMm: number
  xPct: number
  yPct: number
}

interface PointerMoveSnapshot {
  clientX: number
  clientY: number
  shiftKey: boolean
  ctrlKey: boolean
  metaKey: boolean
  altKey: boolean
  buttons: number
}

function findRootSvg(host: HTMLDivElement | null): SVGSVGElement | null {
  if (!host) return null
  for (let child = host.firstElementChild; child; child = child.nextElementSibling) {
    if (child.tagName.toLowerCase() === 'svg') return child as SVGSVGElement
  }
  return null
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
  onOpenFullscreen,
}: SvgSheetViewerProps) {
  const isEl = uiLang === 'el'
  const [zoomPct, setZoomPct] = useState<number>(100)
  const [fitToViewport, setFitToViewport] = useState<boolean>(isFloorplan)
  const [sheetViewMode, setSheetViewMode] = useState<'plan' | 'sheet'>(
    isFloorplan ? 'plan' : 'sheet',
  )
  const [vpSize, setVpSize] = useState<{ w: number; h: number }>({ w: 0, h: 0 })

  // Monotonic integer key per svgMarkup so transient tool states never retain raw SVG strings
  const [prevSvgMarkup, setPrevSvgMarkup] = useState(svgMarkup)
  const [sheetKey, setSheetKey] = useState(1)

  // Distance ruler + pinned dimensions
  const [rulerState, setRulerState] = useState<{
    sheetKey: number
    start: RulerPoint | null
    end: RulerPoint | null
  }>({ sheetKey: 0, start: null, end: null })
  const rulerStart = rulerState.sheetKey === sheetKey ? rulerState.start : null
  const rulerEnd = rulerState.sheetKey === sheetKey ? rulerState.end : null
  const [pinnedDims, setPinnedDims] = useState<PinnedDimension[]>([])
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
  const [dragMoveDev, setDragMoveDev] = useState<{
    deviceId: string
    originMm: PointMm
    currentMm: PointMm
  } | null>(null)
  const dragMoveRef = useRef<{ deviceId: string; originMm: PointMm; startClientX: number; startClientY: number; active: boolean } | null>(null)
  const dragMoveLatestRef = useRef<{
    deviceId: string
    originMm: PointMm
    currentMm: PointMm
  } | null>(null)

  // Shift+drag marquee box select state (in stage % coordinates)
  const [marqueeBox, setMarqueeBox] = useState<{
    x0Pct: number
    y0Pct: number
    x1Pct: number
    y1Pct: number
    x0Mm: number
    y0Mm: number
    x1Mm: number
    y1Mm: number
  } | null>(null)
  const marqueeOriginRef = useRef<{ xPct: number; yPct: number; xMm: number; yMm: number } | null>(null)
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
  const shellRef = useRef<HTMLDivElement | null>(null)
  const toolbarRef = useRef<HTMLDivElement | null>(null)
  const containerRef = useRef<HTMLDivElement | null>(null)
  const stageRef = useRef<HTMLDivElement | null>(null)
  const hostRef = useRef<HTMLDivElement | null>(null)
  const svgElRef = useRef<SVGSVGElement | null>(null)
  const svgRectRef = useRef<DOMRect | null>(null)
  const origSvgAttrsRef = useRef<{
    el: SVGSVGElement
    viewBox: string | null
    width: string | null
    height: string | null
  } | null>(null)
  const pendingAnchorRef = useRef<ZoomAnchor | null>(null)
  const moveRafRef = useRef<number | null>(null)
  const pendingMoveRef = useRef<PointerMoveSnapshot | null>(null)
  const processMouseMoveRef = useRef<((snap: PointerMoveSnapshot) => void) | null>(null)
  const onCursorMmRef = useRef(onCursorMm)

  const invalidateSvgRect = useCallback(() => {
    svgRectRef.current = null
  }, [])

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
    const el = containerRef.current
    if (!el) return
    const updateSize = () => {
      invalidateSvgRect()
      const w = el.clientWidth
      const h = el.clientHeight
      setVpSize((prev) => (prev.w === w && prev.h === h ? prev : { w, h }))
    }
    updateSize()
    if (typeof ResizeObserver !== 'undefined') {
      const ro = new ResizeObserver(updateSize)
      ro.observe(el)
      return () => ro.disconnect()
    }
    window.addEventListener('resize', updateSize)
    return () => window.removeEventListener('resize', updateSize)
  }, [invalidateSvgRect])

  useEffect(() => {
    const el = containerRef.current
    el?.addEventListener('scroll', invalidateSvgRect, { passive: true })
    window.addEventListener('scroll', invalidateSvgRect, { passive: true, capture: true })
    window.addEventListener('resize', invalidateSvgRect, { passive: true })
    return () => {
      el?.removeEventListener('scroll', invalidateSvgRect)
      window.removeEventListener('scroll', invalidateSvgRect, { capture: true })
      window.removeEventListener('resize', invalidateSvgRect)
    }
  }, [invalidateSvgRect])

  useEffect(() => {
    return () => {
      cancelPendingMove()
      onCursorMmRef.current?.(null)
    }
  }, [cancelPendingMove])

  useEffect(() => {
    const el = containerRef.current
    if (!el) return
    const onWheel = (e: WheelEvent) => {
      e.preventDefault()
      const stage = stageRef.current
      if (stage) {
        pendingAnchorRef.current = captureZoomAnchor(el, stage, e.clientX, e.clientY)
      }
      setFitToViewport(false)
      setZoomPct((z) => computeWheelZoomPct(z, e, 50, 600))
    }
    el.addEventListener('wheel', onWheel, { passive: false })
    return () => el.removeEventListener('wheel', onWheel)
  }, [])

  const svgGeom = useMemo(() => {
    const openTagMatch = svgMarkup.match(/<svg\b[^>]*>/)
    const openTag = openTagMatch ? openTagMatch[0] : ''
    const getAttr = (name: string) => {
      const m = openTag.match(new RegExp(`${name}="([^"]+)"`))
      return m ? Number.parseFloat(m[1]) : Number.NaN
    }
    const vbMatch = openTag.match(/viewBox="([-\d.]+)\s+([-\d.]+)\s+([\d.]+)\s+([\d.]+)"/)
    const fullVb = vbMatch
      ? {
          x: Number.parseFloat(vbMatch[1]),
          y: Number.parseFloat(vbMatch[2]),
          w: Number.parseFloat(vbMatch[3]),
          h: Number.parseFloat(vbMatch[4]),
        }
      : { x: 0, y: 0, w: 1260, h: 891 }

    const px0 = getAttr('data-plan-x0')
    const py0 = getAttr('data-plan-y0')
    const pw = getAttr('data-plan-w')
    const ph = getAttr('data-plan-h')
    const planBox =
      Number.isFinite(px0) &&
      Number.isFinite(py0) &&
      Number.isFinite(pw) &&
      Number.isFinite(ph) &&
      pw > 40 &&
      ph > 40
        ? { x: px0, y: py0, w: pw, h: ph }
        : null

    const minx = getAttr('data-minx')
    const maxy = getAttr('data-maxy')
    const scale = getAttr('data-scale')
    const padLeft = getAttr('data-pad-left')
    const padTop = getAttr('data-pad-top')
    const archMeta =
      Number.isFinite(minx) && Number.isFinite(maxy) && Number.isFinite(scale) && scale > 0
        ? {
            minx,
            maxy,
            scale,
            padLeft: Number.isFinite(padLeft) ? padLeft : 60,
            padTop: Number.isFinite(padTop) ? padTop : 64,
          }
        : null

    return { fullVb, planBox, archMeta }
  }, [svgMarkup])

  const hasPlanFocus = isFloorplan && svgGeom.planBox !== null
  const effectiveViewMode: 'plan' | 'sheet' =
    hasPlanFocus && sheetViewMode === 'plan' ? 'plan' : 'sheet'
  const activeVb =
    effectiveViewMode === 'plan' && svgGeom.planBox ? svgGeom.planBox : svgGeom.fullVb

  const safeSvgMarkup = useMemo(() => sanitizeSvgMarkup(svgMarkup), [svgMarkup])
  const svgInnerHtml = useMemo(() => ({ __html: safeSvgMarkup }), [safeSvgMarkup])

  // Mutate root <svg> viewBox/width/height in place for Plan Focus vs ISO Sheet without
  // re-running DOMPurify or tearing down the mounted SVG DOM (declared before applyZoomAnchor).
  useLayoutEffect(() => {
    const svgEl = findRootSvg(hostRef.current)
    svgElRef.current = svgEl
    svgRectRef.current = null
    if (!svgEl) {
      origSvgAttrsRef.current = null
      return
    }
    let orig = origSvgAttrsRef.current
    if (!orig || orig.el !== svgEl) {
      orig = {
        el: svgEl,
        viewBox: svgEl.getAttribute('viewBox'),
        width: svgEl.getAttribute('width'),
        height: svgEl.getAttribute('height'),
      }
      origSvgAttrsRef.current = orig
    }
    const syncAttr = (name: string, target: string | null) => {
      if (target === null) {
        if (svgEl.hasAttribute(name)) svgEl.removeAttribute(name)
      } else if (svgEl.getAttribute(name) !== target) {
        svgEl.setAttribute(name, target)
      }
    }
    if (effectiveViewMode === 'plan' && svgGeom.planBox) {
      const { x, y, w, h } = svgGeom.planBox
      const vbVal = `${x.toFixed(2)} ${y.toFixed(2)} ${w.toFixed(2)} ${h.toFixed(2)}`
      syncAttr('viewBox', vbVal)
      syncAttr('width', String(Math.round(w)))
      syncAttr('height', String(Math.round(h)))
    } else {
      syncAttr('viewBox', orig.viewBox)
      syncAttr('width', orig.width)
      syncAttr('height', orig.height)
    }
  }, [safeSvgMarkup, effectiveViewMode, svgGeom.planBox])

  // Observe stage, root <svg>, toolbar, shell, and enclosing layout ancestors so both
  // direct resizes and non-resizing vertical shifts invalidate cached DOMRect.
  useEffect(() => {
    if (typeof ResizeObserver === 'undefined') return
    const targets = new Set<Element>()
    const add = (node: Element | null) => {
      if (node) targets.add(node)
    }
    add(stageRef.current)
    add(svgElRef.current)
    add(toolbarRef.current)
    add(shellRef.current)
    add(containerRef.current?.closest('.wb-main') ?? null)
    const chromeScope = containerRef.current?.closest('.wb-app-frame') ?? document
    add(chromeScope.querySelector('.cad-top-chrome'))
    add(chromeScope.querySelector('.wb-telemetry-bar'))
    add(chromeScope.querySelector('.wb-top-options-host'))
    if (targets.size === 0) return
    const ro = new ResizeObserver(invalidateSvgRect)
    for (const target of targets) {
      ro.observe(target)
    }
    return () => ro.disconnect()
  }, [safeSvgMarkup, invalidateSvgRect])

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

  const allDevicePoints = useMemo<PointMm[]>(() => {
    const pts: PointMm[] = []
    for (const d of placedDevices) {
      if (deletedSet.has(d.device_id)) continue
      const moved = movedDevicesMm[d.device_id]
      pts.push(moved ? { xMm: moved[0], yMm: moved[1] } : { xMm: d.location_mm.x_mm, yMm: d.location_mm.y_mm })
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

  // 0 ms optimistic local SVG transform on active drag / pending device rotate/move (never mutates data-wall-angle or data-rot-manual)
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
    if (dragMoveDev) {
      pendingIds.add(dragMoveDev.deviceId)
    }
    if (pendingIds.size === 0) return

    for (const devId of pendingIds) {
      if (deletedSet.has(devId)) continue
      const dev = placedById.get(devId)
      if (!dev) continue
      const liveDrag = dragMoveDev && dragMoveDev.deviceId === devId ? dragMoveDev.currentMm : null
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
    isFloorplan,
    movedDevicesMm,
    placedById,
    safeSvgMarkup,
    svgGeom.archMeta,
  ])

  const activeAnchorMm = useMemo<PointMm | null>(() => {
    if (dragMoveDev) return dragMoveDev.originMm
    if (activeTool === 'array' && arrayStart) return arrayStart
    if (activeTool === 'measure' && measureMode === 'distance' && rulerStart && !rulerEnd) {
      return { xMm: rulerStart.xMm, yMm: rulerStart.yMm }
    }
    if (activeTool === 'measure' && measureMode === 'polyline' && polyPoints.length > 0 && !polyClosed) {
      return polyPoints[polyPoints.length - 1]
    }
    if (activeTool === 'move' && selection.kind === 'device') {
      return getEffectiveDeviceCoord(selection.deviceId, placedDevices, pendingCustomDevices, movedDevicesMm)
    }
    if (activeTool === 'copy' && copySourceDeviceId) {
      return getEffectiveDeviceCoord(copySourceDeviceId, placedDevices, pendingCustomDevices, movedDevicesMm)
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
    const blob = new Blob([svgMarkup], { type: 'image/svg+xml;charset=utf-8' })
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

  const getRawArchCoords = useCallback(
    (
      clientX: number,
      clientY: number,
    ): { xMm: number; yMm: number; xPct: number; yPct: number } | null => {
      const archMeta = svgGeom.archMeta
      if (!archMeta) return null
      let svgEl = svgElRef.current
      if (!svgEl || !svgEl.isConnected) {
        svgEl = findRootSvg(hostRef.current)
        svgElRef.current = svgEl
        svgRectRef.current = null
      }
      if (!svgEl) return null
      let rect = svgRectRef.current
      if (!rect) {
        rect = svgEl.getBoundingClientRect()
        if (rect.width > 0 && rect.height > 0) {
          svgRectRef.current = rect
        }
      }
      const vb = svgEl.viewBox?.baseVal
      const vbX = vb && vb.width > 0 ? vb.x : 0
      const vbY = vb && vb.height > 0 ? vb.y : 0
      const vbW = vb && vb.width > 0 ? vb.width : rect.width
      const vbH = vb && vb.height > 0 ? vb.height : rect.height
      const relX = (clientX - rect.left) / Math.max(rect.width, 1)
      const relY = (clientY - rect.top) / Math.max(rect.height, 1)
      const sx = vbX + relX * vbW
      const sy = vbY + relY * vbH
      const { minx, maxy, scale, padLeft, padTop } = archMeta
      const xMm = Math.round(minx + (sx - padLeft) / scale)
      const yMm = Math.round(maxy - (sy - padTop) / scale)
      return { xMm, yMm, xPct: relX * 100, yPct: relY * 100 }
    },
    [svgGeom.archMeta],
  )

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

  const toPct = useCallback(
    (xMm: number, yMm: number) => {
      if (!svgGeom.archMeta) return { leftPct: 0, topPct: 0 }
      const { minx, maxy, scale, padLeft, padTop } = svgGeom.archMeta
      const sx = padLeft + (xMm - minx) * scale
      const sy = padTop + (maxy - yMm) * scale
      return {
        leftPct: ((sx - activeVb.x) / Math.max(activeVb.w, 1)) * 100,
        topPct: ((sy - activeVb.y) / Math.max(activeVb.h, 1)) * 100,
      }
    },
    [activeVb.h, activeVb.w, activeVb.x, activeVb.y, svgGeom.archMeta],
  )

  const mmRadiusToPct = useCallback(
    (radiusMm: number) => {
      if (!svgGeom.archMeta) return { rx: 0, ry: 0 }
      const rPx = radiusMm * svgGeom.archMeta.scale
      return {
        rx: (rPx / Math.max(activeVb.w, 1)) * 100,
        ry: (rPx / Math.max(activeVb.h, 1)) * 100,
      }
    },
    [activeVb.h, activeVb.w, svgGeom.archMeta],
  )

  const isDraftingMode =
    isFloorplan &&
    (relocateActive ||
      activeTool === 'place' ||
      activeTool === 'array' ||
      activeTool === 'move' ||
      activeTool === 'copy' ||
      activeTool === 'measure')

  const findRoomIdAtClient = (targetEl: Element | null): string =>
    targetEl?.closest('.room-poly')?.getAttribute('data-room-id') ?? ''

  const handleViewportClick = (e: React.MouseEvent<HTMLDivElement>) => {
    invalidateSvgRect()
    if (didDragRef.current) {
      didDragRef.current = false
      return
    }
    if (activeTool === 'pan' || spaceHeld) return
    const targetEl = e.target as Element | null
    const clickedDev = targetEl?.closest('[data-device-id]')
    const clickedDevId = clickedDev?.getAttribute('data-device-id') ?? null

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
      const rp: RulerPoint = { xMm: pt.xMm, yMm: pt.yMm, xPct: pt.xPct, yPct: pt.yPct }
      if (!rulerStart || rulerEnd) {
        setRulerState({ sheetKey, start: rp, end: null })
      } else {
        setRulerState({ sheetKey, start: rulerStart, end: rp })
      }
      return
    }

    // 3. Place single IEC symbol
    if (isFloorplan && activeTool === 'place' && onPlaceAt) {
      const pt = getSnappedCoords(e.clientX, e.clientY, e.shiftKey)
      if (!pt) return
      onPlaceAt(pt.xMm, pt.yMm, findRoomIdAtClient(targetEl))
      return
    }

    // 4. Linear / Grid Symbol Array (2-click)
    if (isFloorplan && activeTool === 'array' && onPlaceArray) {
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
      if (selection.kind !== 'device' && selectedDeviceIds.length === 0 && clickedDevId && onSelectEntity) {
        onSelectEntity({ kind: 'device', deviceId: clickedDevId })
        return
      }
      const pt = getSnappedCoords(e.clientX, e.clientY, e.shiftKey)
      if (pt) onMoveAt(pt.xMm, pt.yMm)
      return
    }

    // 6. Copy / Clone device (pick source or stamp clone)
    if (isFloorplan && activeTool === 'copy' && onCopyPickOrStamp) {
      const pt = getSnappedCoords(e.clientX, e.clientY, e.shiftKey)
      if (!pt) return
      onCopyPickOrStamp(clickedDevId, pt.xMm, pt.yMm, findRoomIdAtClient(targetEl))
      return
    }

    // 7. Rapid Eraser (click device to delete; click pending-deleted device to restore)
    if (isFloorplan && activeTool === 'erase' && onEraseOrRestoreDevice) {
      if (clickedDevId) onEraseOrRestoreDevice(clickedDevId)
      return
    }

    // 8. Circuit Brush painter (click device to reassign; Alt+click picks its circuit)
    if (isFloorplan && activeTool === 'circuit_brush' && onBrushCircuitDevice) {
      if (clickedDevId) onBrushCircuitDevice(clickedDevId, e.altKey)
      return
    }

    // 9. Switch Group Linker (click switches & luminaires to assign active switch group)
    if (isFloorplan && activeTool === 'switch_link' && onLinkSwitchDevice) {
      if (clickedDevId) onLinkSwitchDevice(clickedDevId)
      return
    }

    // 10. Interactive Select mode on Floorplan or SLD (Shift+click toggles multi-select!)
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
      if (roomId) {
        onSelectEntity({ kind: 'room', roomId })
      }
    }
  }

  const handleViewportDoubleClick = () => {
    if (isFloorplan && activeTool === 'measure' && measureMode === 'polyline' && polyPoints.length >= 2) {
      setPolyState((prev) =>
        prev.sheetKey === sheetKey
          ? {
              ...prev,
              points: prev.points.length > 2 ? prev.points.slice(0, -1) : prev.points,
              closed: true,
            }
          : prev,
      )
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
    const deviceId = devEl?.getAttribute('data-device-id') ?? null
    const devObj = deviceId ? placedDevices.find((d) => d.device_id === deviceId) : undefined
    const customObj = deviceId ? pendingCustomDevices.find((d) => d.device_id === deviceId) : undefined
    const dType = devObj?.device_type ?? customObj?.device_type
    const effectiveCircuit = deviceId
      ? deviceCircuitOverrides[deviceId] ?? devObj?.circuit_id ?? customObj?.circuit_id ?? null
      : null
    onContextMenuTarget({
      clientX: e.clientX,
      clientY: e.clientY,
      xMm: pt.xMm,
      yMm: pt.yMm,
      roomId: findRoomIdAtClient(targetEl),
      deviceId,
      deviceLabel: dType ? `${formatDeviceType(dType, isEl)} (${deviceId})` : deviceId ?? undefined,
      deviceType: dType,
      circuitId: effectiveCircuit,
      isDeleted: deviceId ? deletedDeviceIds.includes(deviceId) : false,
    })
  }

  const processMouseMove = (snap: PointerMoveSnapshot) => {
    // Active drag-to-move device
    if (dragMoveRef.current) {
      const dx = snap.clientX - dragMoveRef.current.startClientX
      const dy = snap.clientY - dragMoveRef.current.startClientY
      if (!dragMoveRef.current.active && Math.hypot(dx, dy) > 5) {
        dragMoveRef.current.active = true
        didDragRef.current = true
      }
      if (dragMoveRef.current.active) {
        const pt = getSnappedCoords(snap.clientX, snap.clientY, snap.shiftKey)
        if (pt) {
          const nextDrag = {
            deviceId: dragMoveRef.current.deviceId,
            originMm: dragMoveRef.current.originMm,
            currentMm: { xMm: pt.xMm, yMm: pt.yMm },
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

    // Active Shift+drag marquee box select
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

  // Recompute ghost auto-angle immediately if user toggles back to Auto ('O') while stationary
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

    // Direct press-and-drag device in Move mode
    if (e.button === 0 && isFloorplan && activeTool === 'move' && !relocateActive && onMoveDeviceTo) {
      const devEl = (e.target as Element | null)?.closest('[data-device-id]')
      const devId = devEl?.getAttribute('data-device-id')
      if (devId) {
        const origin = getEffectiveDeviceCoord(devId, placedDevices, pendingCustomDevices, movedDevicesMm)
        if (origin) {
          e.preventDefault()
          didDragRef.current = false
          dragMoveRef.current = {
            deviceId: devId,
            originMm: origin,
            startClientX: e.clientX,
            startClientY: e.clientY,
            active: false,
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

    // Effortless drag-to-pan when zoomed in during normal Select mode (short clicks still select)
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

    const finalDrag = dragMoveLatestRef.current
    if (dragMoveRef.current?.active && finalDrag && onMoveDeviceTo) {
      onMoveDeviceTo(finalDrag.deviceId, finalDrag.currentMm.xMm, finalDrag.currentMm.yMm)
    }
    dragMoveRef.current = null
    dragMoveLatestRef.current = null
    setDragMoveDev(null)

    const finalMarquee = marqueeLatestRef.current
    if (marqueeOriginRef.current && finalMarquee && onMarqueeSelect) {
      const { x0Mm, y0Mm, x1Mm, y1Mm } = finalMarquee
      if (Math.abs(x1Mm - x0Mm) > 100 || Math.abs(y1Mm - y0Mm) > 100) {
        const delSet = new Set(deletedDeviceIds)
        const hits: string[] = []
        for (const d of placedDevices) {
          if (delSet.has(d.device_id)) continue
          const moved = movedDevicesMm[d.device_id]
          const x = moved ? moved[0] : d.location_mm.x_mm
          const y = moved ? moved[1] : d.location_mm.y_mm
          if (x >= x0Mm && x <= x1Mm && y >= y0Mm && y <= y1Mm) hits.push(d.device_id)
        }
        for (const c of pendingCustomDevices) {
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

  const scopedDynamicCss = useMemo(() => {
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
            `#${id} .room-poly:hover { stroke: #2563eb !important; stroke-width: 1.8 !important; cursor: pointer; }`,
          )
        }
        const hoverColor =
          activeTool === 'erase'
            ? '#dc2626'
            : activeTool === 'circuit_brush'
              ? '#d97706'
              : activeTool === 'switch_link'
                ? '#059669'
                : '#0284c7'
        rules.push(
          `#${id} [data-device-id]:hover { stroke: ${hoverColor} !important; stroke-width: 2.2 !important; cursor: pointer; }`,
        )
      }
      for (const [layer, hidden] of Object.entries(hiddenLayers)) {
        if (hidden) {
          rules.push(
            `#${id} [data-layer="${escapeCssAttrValue(layer)}"] { display: none !important; }`,
          )
        }
      }
      for (const delId of deletedDeviceIds) {
        const d = escapeCssAttrValue(delId)
        rules.push(
          `#${id} [data-device-id="${d}"] { opacity: 0.22 !important; }`,
        )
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
      rules.push(
        `#${id} .room-poly[data-room-id="${rid}"] { fill: #dbeafe !important; stroke: #1d4ed8 !important; stroke-width: 2.8 !important; }`,
      )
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
          `#${id} [data-circuit-id="${cid}"] { stroke: #1d4ed8 !important; stroke-width: 2.4 !important; }`,
        )
        rules.push(
          `#${id} rect[data-circuit-id="${cid}"] { stroke: #1d4ed8 !important; stroke-width: 2.4 !important; }`,
        )
      }
    } else if (selection.kind === 'board') {
      const bid = escapeCssAttrValue(selection.boardId)
      rules.push(
        `#${id} [data-board-id="${bid}"] { stroke: #dc2626 !important; stroke-width: 2.8 !important; }`,
      )
    }
    return rules.join('\n')
  }, [
    activeTool,
    brushCircuitId,
    deletedDeviceIds,
    hiddenLayers,
    id,
    isFloorplan,
    relocateActive,
    selectedDeviceIds,
    selection,
  ])

  const movedEntries = useMemo(
    () =>
      Object.entries(movedDevicesMm).filter(([devId, [nx, ny]]) => {
        if (deletedSet.has(devId)) return false
        const orig = placedById.get(devId)
        if (!orig) return false
        return Math.hypot(orig.location_mm.x_mm - nx, orig.location_mm.y_mm - ny) >= 2
      }),
    [deletedSet, movedDevicesMm, placedById],
  )
  const reassignedEntries = useMemo(
    () => Object.entries(deviceCircuitOverrides),
    [deviceCircuitOverrides],
  )

  // Compute pending switch-group preview arcs linking same-group switches -> lights
  const switchLinkArcs = useMemo(() => {
    const groups = new Map<string, Array<{ id: string; isSw: boolean; pt: PointMm }>>()
    for (const [devId, grp] of Object.entries(switchGroupOverrides)) {
      if (!grp) continue
      const pt = getEffectiveDeviceCoord(devId, placedDevices, pendingCustomDevices, movedDevicesMm)
      if (!pt) continue
      const dev = placedById.get(devId)
      const cust = customById.get(devId)
      const dt = (dev?.device_type ?? cust?.device_type ?? '').toLowerCase()
      const isSw = dt.includes('switch') || dt.includes('dimmer') || dt.includes('pushbutton') || dt.includes('knx')
      const arr = groups.get(grp) ?? []
      arr.push({ id: devId, isSw, pt })
      groups.set(grp, arr)
    }
    const arcs: Array<{ key: string; grp: string; a: PointMm; b: PointMm }> = []
    for (const [grp, members] of groups.entries()) {
      if (members.length < 2) continue
      const hub = members.find((m) => m.isSw) ?? members[0]
      for (const m of members) {
        if (m.id === hub.id) continue
        arcs.push({ key: `${grp}:${hub.id}:${m.id}`, grp, a: hub.pt, b: m.pt })
      }
    }
    return arcs
  }, [customById, movedDevicesMm, pendingCustomDevices, placedById, placedDevices, switchGroupOverrides])

  // Array live preview points
  const arrayPreviewPoints = useMemo<PointMm[]>(() => {
    if (activeTool !== 'array' || !arrayStart || !hoverSnap) return []
    const end = { xMm: hoverSnap.xMm, yMm: hoverSnap.yMm }
    return arrayMode === 'grid'
      ? computeGridArray(arrayStart, end, arrayCols, arrayRows)
      : computeLinearArray(arrayStart, end, arrayCount)
  }, [activeTool, arrayCols, arrayCount, arrayMode, arrayRows, arrayStart, hoverSnap])

  const { stageStyle, innerStageStyle, hasFixedStageSize } = useMemo(() => {
    const vbW = activeVb.w
    const vbH = activeVb.h
    const hasVp = vpSize.w > 40 && vpSize.h > 40
    if (hasVp && vbW > 0 && vbH > 0 && (fitToViewport || isFloorplan)) {
      const availW = Math.max(120, vpSize.w - 4)
      const availH = Math.max(120, vpSize.h - 4)
      const fitScale = Math.min(availW / vbW, availH / vbH)
      const baseW = Math.max(120, Math.round(vbW * fitScale))
      const baseH = Math.max(120, Math.round(vbH * fitScale))
      const factor = fitToViewport ? 1 : zoomPct / 100
      const pxW = Math.max(120, Math.round(baseW * factor))
      const pxH = Math.max(120, Math.round(baseH * factor))
      return {
        hasFixedStageSize: true,
        stageStyle: {
          width: `${pxW}px`,
          height: `${pxH}px`,
          position: 'relative' as const,
          margin: fitToViewport ? undefined : '0 auto',
        },
        // Size the SVG natively to the zoomed pixel dimensions instead of CSS
        // transform: scale() / will-change: transform, which rasterizes SVGs
        // into a 1x GPU bitmap texture and blurs CAD lines/text when zoomed in.
        innerStageStyle: {
          width: '100%',
          height: '100%',
          position: 'relative' as const,
        },
      }
    }
    if (fitToViewport) {
      return {
        hasFixedStageSize: false,
        stageStyle: {
          width: '100%',
          position: 'relative' as const,
        },
        innerStageStyle: undefined,
      }
    }
    return {
      hasFixedStageSize: false,
      stageStyle: {
        width: `${zoomPct}%`,
        margin: '0 auto',
        position: 'relative' as const,
        transformOrigin: 'top left',
      },
      innerStageStyle: undefined,
    }
  }, [activeVb.h, activeVb.w, fitToViewport, isFloorplan, vpSize.h, vpSize.w, zoomPct])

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
  ])

  useLayoutEffect(() => {
    const anchor = pendingAnchorRef.current
    const vp = containerRef.current
    const stage = stageRef.current
    if (!anchor || !vp || !stage) return
    pendingAnchorRef.current = null
    applyZoomAnchor(vp, stage, anchor)
    invalidateSvgRect()
  }, [zoomPct, fitToViewport, effectiveViewMode, invalidateSvgRect])

  const zoomByDelta = (delta: number) => {
    if (containerRef.current && stageRef.current) {
      pendingAnchorRef.current = captureViewportCenterAnchor(
        containerRef.current,
        stageRef.current,
      )
    }
    setFitToViewport(false)
    setZoomPct((z) => Math.min(600, Math.max(50, z + delta)))
  }

  const resetFit = () => {
    pendingAnchorRef.current = null
    setZoomPct(100)
    setFitToViewport(true)
    if (containerRef.current) {
      containerRef.current.scrollLeft = 0
      containerRef.current.scrollTop = 0
    }
    invalidateSvgRect()
  }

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

  // Vector metric drafting grid spacing (in % of active viewBox)
  const gridPattern = useMemo(() => {
    if (!isFloorplan || !draftingAids.gridVisible || !svgGeom.archMeta) return null
    const baseStep = Math.max(250, draftingAids.gridStepMm >= 250 ? draftingAids.gridStepMm : draftingAids.gridStepMm * 5)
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
  }, [activeVb.h, activeVb.w, draftingAids.gridStepMm, draftingAids.gridVisible, isFloorplan, svgGeom.archMeta, toPct])

  const copySourceType = useMemo(() => {
    if (!copySourceDeviceId) return null
    return (
      placedDevices.find((d) => d.device_id === copySourceDeviceId)?.device_type ??
      pendingCustomDevices.find((d) => d.device_id === copySourceDeviceId)?.device_type ??
      null
    )
  }, [copySourceDeviceId, pendingCustomDevices, placedDevices])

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
        ? (movingDeviceMeta?.deviceType ? SYMBOL_SHORT_CODE[movingDeviceMeta.deviceType] : null) ?? '⇄'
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
              {isEl ? `Καθαρ. ${pinnedDims.length}` : `Clear ${pinnedDims.length} pin${pinnedDims.length > 1 ? 's' : ''}`}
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
                <IconIsoSheet size={12} /> {isEl ? 'Φύλλο ISO' : 'ISO Sheet'}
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
            style={{ fontSize: '11px', minWidth: '38px', textAlign: 'center' }}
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
            {isEl ? 'Προσαρμογή' : 'Fit'}
          </button>
          <button
            type="button"
            className="btn btn-secondary btn-xs"
            onClick={() => onOpenFullscreen(resolvedTitle, svgMarkup)}
          >
            {isEl ? 'Πλήρης Οθόνη' : 'Fullscreen'}
          </button>
          <button type="button" className="btn btn-secondary btn-xs" onClick={handleDownloadSvg}>
            {isEl ? 'Αποθήκευση SVG' : 'Save SVG'}
          </button>
        </div>
      </div>

      {contextBar}

      <div
        id={id}
        ref={containerRef}
        className={`svg-viewport ${isFloorplan ? 'is-floorplan-vp' : ''} ${fitToViewport ? 'is-fit' : ''} ${effectiveViewMode === 'sheet' ? 'is-iso-sheet' : 'is-plan-focus'}`}
        data-view-mode={effectiveViewMode}
        style={{ cursor: viewportCursor }}
        onClick={handleViewportClick}
        onDoubleClick={handleViewportDoubleClick}
        onContextMenu={handleContextMenu}
        onMouseMove={handleMouseMove}
        onMouseDown={handleMouseDown}
        onMouseUp={stopInteraction}
        onMouseEnter={invalidateSvgRect}
        onMouseLeave={() => {
          stopInteraction()
          cancelPendingMove()
          invalidateSvgRect()
          if (hoverSnapRef.current !== null) {
            hoverSnapRef.current = null
            setHoverSnap(null)
          }
          onCursorMm?.(null)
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
          <div
            className="svg-gpu-stage"
            style={innerStageStyle}
          >
            <div
              ref={hostRef}
              className="svg-markup-host"
              // Server-generated deterministic SVG from trusted FastAPI backend
              dangerouslySetInnerHTML={svgInnerHtml}
            />
          </div>

          {/* Single conditionally mounted vector overlay <svg> (strictly unmounted when idle) */}
          {(() => {
            const hasClearanceLive = Boolean(
              svgGeom.archMeta &&
                activeTool === 'measure' &&
                measureMode === 'clearance' &&
                hoverSnap,
            )
            const hasArrayVec = Boolean(
              svgGeom.archMeta &&
                activeTool === 'array' &&
                arrayPreviewPoints.length > 0 &&
                arrayStart &&
                hoverSnap,
            )
            const hasHoverVec = Boolean(
              svgGeom.archMeta &&
                isDraftingMode &&
                hoverSnap &&
                (draftingAids.crosshairEnabled ||
                  hoverSnap.guideXMm !== undefined ||
                  hoverSnap.guideYMm !== undefined ||
                  hoverSnap.kind === 'end' ||
                  hoverSnap.kind === 'mid' ||
                  hoverSnap.kind === 'wall'),
            )
            const hasVectorOverlay = Boolean(
              gridPattern ||
                (svgGeom.archMeta && clearanceCircles.length > 0) ||
                hasClearanceLive ||
                (svgGeom.archMeta && switchLinkArcs.length > 0) ||
                (svgGeom.archMeta && movedEntries.length > 0) ||
                (svgGeom.archMeta && movePreviewVec) ||
                hasArrayVec ||
                (svgGeom.archMeta && pinnedDims.length > 0) ||
                rulerStart ||
                (svgGeom.archMeta && polyWithHover.length > 0) ||
                hasHoverVec,
            )
            if (!hasVectorOverlay) return null

            const rulerP1 = rulerStart
              ? svgGeom.archMeta
                ? toPct(rulerStart.xMm, rulerStart.yMm)
                : { leftPct: rulerStart.xPct, topPct: rulerStart.yPct }
              : null
            const rulerEndPt = rulerStart ? (rulerEnd ?? liveRulerEnd) : null
            const rulerP2 =
              rulerP1 && rulerEndPt
                ? svgGeom.archMeta
                  ? toPct(rulerEndPt.xMm, rulerEndPt.yMm)
                  : { leftPct: rulerEnd?.xPct ?? rulerP1.leftPct, topPct: rulerEnd?.yPct ?? rulerP1.topPct }
                : null

            const hoverPt = hasHoverVec && hoverSnap ? toPct(hoverSnap.xMm, hoverSnap.yMm) : null
            const snapCol = hoverSnap
              ? hoverSnap.kind === 'end' || hoverSnap.kind === 'mid'
                ? '#d97706'
                : hoverSnap.kind === 'wall'
                  ? '#0d9488'
                  : hoverSnap.kind === 'align'
                    ? '#0284c7'
                    : '#0c5ca8'
              : '#0c5ca8'
            const hoverGx =
              hasHoverVec && hoverSnap && hoverSnap.guideXMm !== undefined
                ? toPct(hoverSnap.guideXMm, 0).leftPct
                : null
            const hoverGy =
              hasHoverVec && hoverSnap && hoverSnap.guideYMm !== undefined
                ? toPct(0, hoverSnap.guideYMm).topPct
                : null

            return (
              <svg
                className={`cad-ruler-overlay ${gridPattern ? 'cad-grid-overlay' : ''}`}
                width="100%"
                height="100%"
                viewBox="0 0 100 100"
                preserveAspectRatio="none"
                aria-hidden="true"
              >
                {gridPattern && (
                  <>
                    <defs>
                      <pattern
                        id={`cadGrid_${id}`}
                        x={gridPattern.xPct}
                        y={gridPattern.yPct}
                        width={gridPattern.wPct}
                        height={gridPattern.hPct}
                        patternUnits="userSpaceOnUse"
                      >
                        <path
                          d={`M ${gridPattern.wPct} 0 L 0 0 0 ${gridPattern.hPct}`}
                          fill="none"
                          stroke="#0c5ca8"
                          strokeOpacity="0.14"
                          strokeWidth="0.08"
                        />
                      </pattern>
                    </defs>
                    <rect x="0" y="0" width="100" height="100" fill={`url(#cadGrid_${id})`} />
                  </>
                )}

                {svgGeom.archMeta &&
                  clearanceCircles.map((cc) => {
                    const c = toPct(cc.xMm, cc.yMm)
                    const { rx, ry } = mmRadiusToPct(cc.radiusMm)
                    return (
                      <g key={`cc_${cc.id}`}>
                        <ellipse
                          cx={c.leftPct}
                          cy={c.topPct}
                          rx={rx}
                          ry={ry}
                          fill="#dc2626"
                          fillOpacity="0.07"
                          stroke="#dc2626"
                          strokeWidth="0.24"
                          strokeDasharray="1.1,0.7"
                        />
                        <circle cx={c.leftPct} cy={c.topPct} r="0.45" fill="#dc2626" />
                      </g>
                    )
                  })}

                {hasClearanceLive &&
                  hoverSnap &&
                  (() => {
                    const c = toPct(hoverSnap.xMm, hoverSnap.yMm)
                    const { rx, ry } = mmRadiusToPct(clearanceRadiusMm)
                    return (
                      <ellipse
                        cx={c.leftPct}
                        cy={c.topPct}
                        rx={rx}
                        ry={ry}
                        fill="#dc2626"
                        fillOpacity="0.05"
                        stroke="#dc2626"
                        strokeWidth="0.2"
                        strokeDasharray="0.9,0.6"
                      />
                    )
                  })()}

                {svgGeom.archMeta &&
                  switchLinkArcs.map((arc) => {
                    const p1 = toPct(arc.a.xMm, arc.a.yMm)
                    const p2 = toPct(arc.b.xMm, arc.b.yMm)
                    const mx = (p1.leftPct + p2.leftPct) / 2
                    const my = (p1.topPct + p2.topPct) / 2 - 2.2
                    return (
                      <path
                        key={arc.key}
                        d={`M ${p1.leftPct} ${p1.topPct} Q ${mx} ${my} ${p2.leftPct} ${p2.topPct}`}
                        fill="none"
                        stroke="#059669"
                        strokeWidth="0.28"
                        strokeDasharray="0.9,0.6"
                      />
                    )
                  })}

                {svgGeom.archMeta &&
                  movedEntries.map(([devId, [nx, ny]]) => {
                    const dst = toPct(nx, ny)
                    const orig = placedById.get(devId)
                    const src = orig ? toPct(orig.location_mm.x_mm, orig.location_mm.y_mm) : null
                    if (!src) return null
                    return (
                      <g key={`mv_${devId}`}>
                        <line
                          x1={src.leftPct}
                          y1={src.topPct}
                          x2={dst.leftPct}
                          y2={dst.topPct}
                          stroke="#2563eb"
                          strokeOpacity="0.65"
                          strokeWidth="0.24"
                          strokeDasharray="0.9,0.6"
                        />
                        <circle
                          cx={src.leftPct}
                          cy={src.topPct}
                          r="0.38"
                          fill="none"
                          stroke="#2563eb"
                          strokeOpacity="0.7"
                          strokeWidth="0.2"
                        />
                      </g>
                    )
                  })}

                {svgGeom.archMeta &&
                  movePreviewVec &&
                  (() => {
                    const p1 = toPct(movePreviewVec.from.xMm, movePreviewVec.from.yMm)
                    const p2 = toPct(movePreviewVec.to.xMm, movePreviewVec.to.yMm)
                    return (
                      <g>
                        <line
                          x1={p1.leftPct}
                          y1={p1.topPct}
                          x2={p2.leftPct}
                          y2={p2.topPct}
                          stroke="#0c5ca8"
                          strokeWidth="0.26"
                          strokeDasharray="0.8,0.5"
                        />
                        <circle cx={p1.leftPct} cy={p1.topPct} r="0.42" fill="none" stroke="#0c5ca8" strokeWidth="0.22" />
                        {!dragMoveDev && (
                          <circle cx={p2.leftPct} cy={p2.topPct} r="0.45" fill="none" stroke="#0c5ca8" strokeWidth="0.22" />
                        )}
                      </g>
                    )
                  })()}

                {hasArrayVec &&
                  arrayStart &&
                  hoverSnap &&
                  (() => {
                    const p1 = toPct(arrayStart.xMm, arrayStart.yMm)
                    const p2 = toPct(hoverSnap.xMm, hoverSnap.yMm)
                    return arrayMode === 'grid' ? (
                      <rect
                        x={Math.min(p1.leftPct, p2.leftPct)}
                        y={Math.min(p1.topPct, p2.topPct)}
                        width={Math.abs(p2.leftPct - p1.leftPct)}
                        height={Math.abs(p2.topPct - p1.topPct)}
                        fill="#0c5ca8"
                        fillOpacity="0.06"
                        stroke="#0c5ca8"
                        strokeWidth="0.22"
                        strokeDasharray="0.9,0.6"
                      />
                    ) : (
                      <line
                        x1={p1.leftPct}
                        y1={p1.topPct}
                        x2={p2.leftPct}
                        y2={p2.topPct}
                        stroke="#0c5ca8"
                        strokeWidth="0.24"
                        strokeDasharray="0.9,0.6"
                      />
                    )
                  })()}

                {svgGeom.archMeta &&
                  pinnedDims.map((pd) => {
                    const p1 = toPct(pd.a.xMm, pd.a.yMm)
                    const p2 = toPct(pd.b.xMm, pd.b.yMm)
                    return (
                      <g key={`pd_${pd.id}`}>
                        <line
                          x1={p1.leftPct}
                          y1={p1.topPct}
                          x2={p2.leftPct}
                          y2={p2.topPct}
                          stroke="#b91c1c"
                          strokeWidth="0.25"
                        />
                        <circle cx={p1.leftPct} cy={p1.topPct} r="0.45" fill="#b91c1c" />
                        <circle cx={p2.leftPct} cy={p2.topPct} r="0.45" fill="#b91c1c" />
                      </g>
                    )
                  })}

                {rulerP1 && (
                  <g>
                    <circle cx={rulerP1.leftPct} cy={rulerP1.topPct} r="0.65" fill="#dc2626" />
                    {rulerP2 && (
                      <>
                        <line
                          x1={rulerP1.leftPct}
                          y1={rulerP1.topPct}
                          x2={rulerP2.leftPct}
                          y2={rulerP2.topPct}
                          stroke="#dc2626"
                          strokeWidth="0.34"
                          strokeDasharray="1.1,0.7"
                        />
                        <circle cx={rulerP2.leftPct} cy={rulerP2.topPct} r="0.65" fill="#dc2626" />
                      </>
                    )}
                  </g>
                )}

                {svgGeom.archMeta && polyWithHover.length > 0 && (
                  <g>
                    {polyWithHover.length >= 2 && (
                      <polyline
                        points={polyWithHover
                          .map((p) => {
                            const q = toPct(p.xMm, p.yMm)
                            return `${q.leftPct},${q.topPct}`
                          })
                          .join(' ')}
                        fill="none"
                        stroke="#0284c7"
                        strokeWidth="0.34"
                        strokeDasharray={polyClosed ? undefined : '1.0,0.6'}
                      />
                    )}
                    {polyPoints.map((p, i) => {
                      const q = toPct(p.xMm, p.yMm)
                      return <circle key={`pp_${i}`} cx={q.leftPct} cy={q.topPct} r="0.55" fill="#0284c7" />
                    })}
                  </g>
                )}

                {hoverPt && hoverSnap && (
                  <g>
                    {draftingAids.crosshairEnabled && (
                      <>
                        <line
                          x1={hoverPt.leftPct}
                          y1="0"
                          x2={hoverPt.leftPct}
                          y2="100"
                          stroke="#334155"
                          strokeOpacity="0.22"
                          strokeWidth="0.1"
                          strokeDasharray="0.8,0.8"
                        />
                        <line
                          x1="0"
                          y1={hoverPt.topPct}
                          x2="100"
                          y2={hoverPt.topPct}
                          stroke="#334155"
                          strokeOpacity="0.22"
                          strokeWidth="0.1"
                          strokeDasharray="0.8,0.8"
                        />
                      </>
                    )}
                    {hoverGx !== null && (
                      <line
                        x1={hoverGx}
                        y1="0"
                        x2={hoverGx}
                        y2="100"
                        stroke="#0284c7"
                        strokeOpacity="0.55"
                        strokeWidth="0.16"
                        strokeDasharray="1.0,0.6"
                      />
                    )}
                    {hoverGy !== null && (
                      <line
                        x1="0"
                        y1={hoverGy}
                        x2="100"
                        y2={hoverGy}
                        stroke="#0284c7"
                        strokeOpacity="0.55"
                        strokeWidth="0.16"
                        strokeDasharray="1.0,0.6"
                      />
                    )}
                    {hoverSnap.kind === 'end' && (
                      <rect
                        x={hoverPt.leftPct - 0.65}
                        y={hoverPt.topPct - 0.85}
                        width="1.3"
                        height="1.7"
                        fill="none"
                        stroke={snapCol}
                        strokeWidth="0.26"
                      />
                    )}
                    {hoverSnap.kind === 'mid' && (
                      <polygon
                        points={`${hoverPt.leftPct},${hoverPt.topPct - 0.95} ${hoverPt.leftPct - 0.75},${hoverPt.topPct + 0.75} ${hoverPt.leftPct + 0.75},${hoverPt.topPct + 0.75}`}
                        fill="none"
                        stroke={snapCol}
                        strokeWidth="0.26"
                      />
                    )}
                    {hoverSnap.kind === 'wall' && (
                      <polygon
                        points={`${hoverPt.leftPct},${hoverPt.topPct - 0.85} ${hoverPt.leftPct + 0.65},${hoverPt.topPct} ${hoverPt.leftPct},${hoverPt.topPct + 0.85} ${hoverPt.leftPct - 0.65},${hoverPt.topPct}`}
                        fill="none"
                        stroke={snapCol}
                        strokeWidth="0.26"
                      />
                    )}
                  </g>
                )}
              </svg>
            )
          })()}

          {/* Ghost markers for unsaved engineer-placed devices prior to Recalculate */}
          {svgGeom.archMeta && pendingCustomDevices.length > 0 && (
            <div className="cad-overlay-layer" aria-hidden="true">
              {pendingCustomDevices.map((d) => {
                const { leftPct, topPct } = toPct(d.x_mm, d.y_mm)
                const code = SYMBOL_SHORT_CODE[d.device_type] ?? '+'
                return (
                  <span
                    key={d.device_id}
                    className={`cad-ghost-pin ${selectedSet.has(d.device_id) ? 'is-selected' : ''}`}
                    style={{ left: `${leftPct}%`, top: `${topPct}%` }}
                    title={`${isEl ? 'Εκκρεμής προσθήκη' : 'Pending'}: ${formatDeviceType(d.device_type, isEl)} (${Math.round(d.x_mm)}, ${Math.round(d.y_mm)} mm)`}
                  >
                    {code}
                  </span>
                )
              })}
            </div>
          )}

          {/* Pending deleted device X badges */}
          {svgGeom.archMeta && deletedDeviceIds.length > 0 && (
            <div className="cad-overlay-layer" aria-hidden="true">
              {deletedDeviceIds.map((delId) => {
                const dev = placedById.get(delId)
                if (!dev) return null
                const { leftPct, topPct } = toPct(dev.location_mm.x_mm, dev.location_mm.y_mm)
                return (
                  <span
                    key={delId}
                    className="cad-del-pin"
                    style={{ left: `${leftPct}%`, top: `${topPct}%` }}
                  >
                    ×
                  </span>
                )
              })}
            </div>
          )}

          {/* Live orientation ring + inward-facing arrow on selected or pending-rotated devices */}
          {svgGeom.archMeta && isFloorplan && (() => {
            const targetIds = new Set<string>()
            if (selection.kind === 'device' && activeTool !== 'erase') {
              targetIds.add(selection.deviceId)
            }
            if (dragMoveDev) {
              targetIds.add(dragMoveDev.deviceId)
            }
            for (const devId of Object.keys(deviceRotationOverridesDeg)) {
              const pDev = placedById.get(devId)
              if (pDev && Math.abs(((pDev.wall_angle_deg ?? 0) - deviceRotationOverridesDeg[devId] + 540) % 360 - 180) > 0.5) {
                targetIds.add(devId)
              }
            }
            if (targetIds.size === 0) return null
            const rings: Array<{ id: string; leftPct: number; topPct: number; ang: number; isManual: boolean; isSel: boolean }> = []
            for (const devId of targetIds) {
              if (deletedSet.has(devId)) continue
              const pt =
                dragMoveDev && dragMoveDev.deviceId === devId
                  ? dragMoveDev.currentMm
                  : getEffectiveDeviceCoord(devId, placedDevices, pendingCustomDevices, movedDevicesMm)
              if (!pt) continue
              const placed = placedById.get(devId)
              const custom = customById.get(devId)
              const ovr = deviceRotationOverridesDeg[devId]
              const isManual =
                ovr !== undefined ||
                custom?.wall_angle_deg !== undefined ||
                Boolean(placed?.rotation_is_manual)
              if (!placed && !isManual) continue
              const ang = (((ovr ?? custom?.wall_angle_deg ?? placed?.wall_angle_deg ?? 0) % 360) + 360) % 360
              const { leftPct, topPct } = toPct(pt.xMm, pt.yMm)
              rings.push({
                id: devId,
                leftPct,
                topPct,
                ang,
                isManual,
                isSel: selection.kind === 'device' && selection.deviceId === devId,
              })
            }
            if (rings.length === 0) return null
            return (
              <div className="cad-overlay-layer" aria-hidden="true">
                {rings.map((r) => (
                  <div key={r.id}>
                    <span
                      className={`cad-dir-ring ${r.isSel ? 'is-selected' : ''} ${r.isManual ? 'is-manual' : ''}`}
                      style={{
                        left: `${r.leftPct}%`,
                        top: `${r.topPct}%`,
                        transform: `translate(-50%, -50%) rotate(${-r.ang}deg)`,
                      }}
                    >
                      <span className="cad-dir-arrow" />
                      <span className="cad-dir-wallbar" />
                    </span>
                    <span
                      className="cad-rot-tag mono"
                      style={{ left: `${r.leftPct}%`, top: `${r.topPct}%` }}
                    >
                      {Math.round(r.ang)}°{r.isManual ? '' : ' A'}
                    </span>
                  </div>
                ))}
              </div>
            )
          })()}

          {/* Pending reassigned circuit badges */}
          {svgGeom.archMeta && reassignedEntries.length > 0 && (
            <div className="cad-overlay-layer" aria-hidden="true">
              {reassignedEntries.map(([devId, cid]) => {
                const pt = getEffectiveDeviceCoord(devId, placedDevices, pendingCustomDevices, movedDevicesMm)
                if (!pt) return null
                const { leftPct, topPct } = toPct(pt.xMm, pt.yMm)
                return (
                  <span
                    key={devId}
                    className="cad-cct-pin mono"
                    style={{ left: `${leftPct}%`, top: `${topPct}%` }}
                  >
                    {cid}
                  </span>
                )
              })}
            </div>
          )}

          {/* Live Linear / Grid Array preview pins */}
          {svgGeom.archMeta && activeTool === 'array' && arrayPreviewPoints.length > 0 && (
            <div className="cad-overlay-layer" aria-hidden="true">
              {arrayPreviewPoints.map((pt, idx) => {
                const { leftPct, topPct } = toPct(pt.xMm, pt.yMm)
                return (
                  <span
                    key={idx}
                    className="cad-ghost-pin is-preview"
                    style={{ left: `${leftPct}%`, top: `${topPct}%` }}
                  >
                    {activeGhostCode}
                  </span>
                )
              })}
            </div>
          )}

          {/* Pinned dimensions tags */}
          {svgGeom.archMeta && pinnedDims.length > 0 && (
            <div className="cad-overlay-layer" aria-hidden="true">
              {pinnedDims.map((pd) => {
                const p1 = toPct(pd.a.xMm, pd.a.yMm)
                const p2 = toPct(pd.b.xMm, pd.b.yMm)
                const dist = measureDistanceMm(pd.a, pd.b)
                return (
                  <span
                    key={pd.id}
                    className="cad-dim-tag mono"
                    style={{
                      left: `${(p1.leftPct + p2.leftPct) / 2}%`,
                      top: `${(p1.topPct + p2.topPct) / 2}%`,
                    }}
                  >
                    {dist.m.toFixed(2)} m
                  </span>
                )
              })}
            </div>
          )}

          {/* Live ruler distance tag */}
          {rulerStart &&
            activeRulerDelta &&
            (() => {
              const p1 = svgGeom.archMeta
                ? toPct(rulerStart.xMm, rulerStart.yMm)
                : { leftPct: rulerStart.xPct, topPct: rulerStart.yPct }
              const endPt = rulerEnd ?? liveRulerEnd
              if (!endPt) return null
              const p2 = svgGeom.archMeta
                ? toPct(endPt.xMm, endPt.yMm)
                : { leftPct: rulerEnd?.xPct ?? p1.leftPct, topPct: rulerEnd?.yPct ?? p1.topPct }
              return (
                <div className="cad-overlay-layer" aria-hidden="true">
                  <span
                    className="cad-dim-tag is-live mono"
                    style={{
                      left: `${(p1.leftPct + p2.leftPct) / 2}%`,
                      top: `${(p1.topPct + p2.topPct) / 2}%`,
                    }}
                  >
                    {activeRulerDelta.m.toFixed(2)} m
                  </span>
                </div>
              )
            })()}

          {/* Polyline segment tags */}
          {svgGeom.archMeta && polyWithHover.length > 0 && polyMetrics && (
            <div className="cad-overlay-layer" aria-hidden="true">
              {polyMetrics.segments.map((seg, i) => {
                if (seg.mm < 150) return null
                const q = toPct(seg.midX, seg.midY)
                return (
                  <span
                    key={i}
                    className="cad-dim-tag is-poly mono"
                    style={{ left: `${q.leftPct}%`, top: `${q.topPct}%` }}
                  >
                    {seg.m.toFixed(2)}m
                  </span>
                )
              })}
            </div>
          )}

          {/* Live cursor ghost & drafting HUD */}
          {svgGeom.archMeta && isDraftingMode && hoverSnap && (() => {
            const p = toPct(hoverSnap.xMm, hoverSnap.yMm)
            const isClickMoveHover =
              activeTool === 'move' && Boolean(movePreviewVec) && !dragMoveDev
            const showCursorGhost =
              activeTool === 'place' ||
              (activeTool === 'copy' && copySourceDeviceId) ||
              (activeTool === 'array' && !arrayStart) ||
              isClickMoveHover
            const liveGhostAngle = isClickMoveHover
              ? (movingDeviceMeta?.angleDeg ?? 0)
              : (placeAngleDeg ?? hoverAutoAngleDeg)
            const liveGhostManual = isClickMoveHover
              ? Boolean(movingDeviceMeta?.isManual)
              : placeAngleDeg !== null
            const hudDetail =
              movePreviewVec
                ? (() => {
                    const m = measureDistanceMm(movePreviewVec.from, movePreviewVec.to)
                    return `${m.m.toFixed(2)}m (Δ${movePreviewVec.to.xMm - movePreviewVec.from.xMm},${movePreviewVec.to.yMm - movePreviewVec.from.yMm})`
                  })()
                : activeTool === 'array' && arrayStart && arrayPreviewPoints.length >= 2
                  ? (() => {
                      const d = measureDistanceMm(arrayPreviewPoints[0], arrayPreviewPoints[1])
                      return `${arrayPreviewPoints.length}× · Δ${d.m.toFixed(2)}m · ${Math.round(liveGhostAngle)}°`
                    })()
                  : showCursorGhost
                    ? `${hoverSnap.xMm}, ${hoverSnap.yMm} · ${Math.round(liveGhostAngle)}° ${liveGhostManual ? 'LOCK' : 'AUTO'}`
                    : `${hoverSnap.xMm}, ${hoverSnap.yMm}`
            return (
              <div className="cad-overlay-layer" aria-hidden="true">
                {showCursorGhost && (
                  <>
                    <span
                      className={`cad-dir-ring ${liveGhostManual ? 'is-manual' : ''}`}
                      style={{
                        left: `${p.leftPct}%`,
                        top: `${p.topPct}%`,
                        transform: `translate(-50%, -50%) rotate(${-liveGhostAngle}deg)`,
                      }}
                    >
                      <span className="cad-dir-arrow" />
                      <span className="cad-dir-wallbar" />
                    </span>
                    <span
                      className="cad-ghost-pin is-cursor"
                      style={{ left: `${p.leftPct}%`, top: `${p.topPct}%` }}
                    >
                      {activeGhostCode}
                    </span>
                  </>
                )}
                <span
                  className={`cad-cursor-hud mono ${hoverSnap.kind !== 'none' ? `snap-${hoverSnap.kind}` : ''}`}
                  style={{ left: `${p.leftPct}%`, top: `${p.topPct}%` }}
                >
                  {hoverSnap.label && <strong>{hoverSnap.label}</strong>} {hudDetail}
                </span>
              </div>
            )
          })()}

          {/* Shift+Drag Marquee selection rectangle */}
          {marqueeBox && (
            <div className="cad-overlay-layer" aria-hidden="true">
              <div
                className="cad-marquee-box"
                style={{
                  left: `${marqueeBox.x0Pct}%`,
                  top: `${marqueeBox.y0Pct}%`,
                  width: `${marqueeBox.x1Pct - marqueeBox.x0Pct}%`,
                  height: `${marqueeBox.y1Pct - marqueeBox.y0Pct}%`,
                }}
              />
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

export const SvgSheetViewer = memo(SvgSheetViewerImpl)
