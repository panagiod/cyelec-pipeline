import { useEffect, useMemo, useRef, useState } from 'react'
import { formatDeviceType } from '../i18n/labels'
import { measureDistanceMm } from '../state/useCadOverrides'
import type {
  CadLayerKey,
  CadSelection,
  CadTool,
  CustomDeviceDraft,
  PlacedDeviceModel,
} from '../types/cyelec'

const SYMBOL_SHORT_CODE: Record<string, string> = {
  luminaire: 'LED',
  switch: '1G',
  light_switch: '1G',
  emergency_luminaire: 'EM',
  exit_sign: 'EXIT',
  socket_twin: '13A',
  shaver_socket: 'SHV',
  split_ac: 'AC',
  ac_isolator: 'AC',
  shutter_switch: 'SH',
  ev_wallbox: 'EV',
  ev_charger: 'EV',
  smoke_detector: 'SD',
  heat_detector: 'HD',
  fire_call_point: 'MCP',
  fire_mcp: 'MCP',
  data_rj45: 'RJ45',
  wifi_ap: 'AP',
}

interface SvgSheetViewerProps {
  id: string
  uiLang?: 'en' | 'el'
  title: string
  exportTitle?: string
  svgMarkup: string
  extraToolbar?: React.ReactNode
  isFloorplan?: boolean
  activeTool?: CadTool
  relocateActive?: boolean
  modeBanner?: string | null
  onCancelMode?: () => void
  selection?: CadSelection
  hiddenLayers?: Partial<Record<CadLayerKey, boolean>>
  pendingCustomDevices?: CustomDeviceDraft[]
  movedDevicesMm?: Record<string, [number, number]>
  deletedDeviceIds?: string[]
  placedDevices?: PlacedDeviceModel[]
  onSelectEntity?: (sel: CadSelection) => void
  onPlaceAt?: (xMm: number, yMm: number, roomId: string) => void
  onMoveAt?: (xMm: number, yMm: number) => void
  onRelocateClick?: (xMm: number, yMm: number) => void
  onCursorMm?: (coords: { xMm: number; yMm: number } | null) => void
  onOpenFullscreen: (title: string, svgMarkup: string) => void
}

interface RulerPoint {
  xMm: number
  yMm: number
  xPct: number
  yPct: number
}

function escapeCssAttr(val: string): string {
  return val.replace(/["\\]/g, '\\$&')
}

export function SvgSheetViewer({
  id,
  uiLang = 'en',
  title,
  exportTitle,
  svgMarkup,
  extraToolbar,
  isFloorplan = false,
  activeTool = 'select',
  relocateActive = false,
  modeBanner = null,
  onCancelMode,
  selection = { kind: 'none' },
  hiddenLayers = {},
  pendingCustomDevices = [],
  movedDevicesMm = {},
  deletedDeviceIds = [],
  placedDevices = [],
  onSelectEntity,
  onPlaceAt,
  onMoveAt,
  onRelocateClick,
  onCursorMm,
  onOpenFullscreen,
}: SvgSheetViewerProps) {
  const isEl = uiLang === 'el'
  const [zoomPct, setZoomPct] = useState<number>(100)
  const [fitToViewport, setFitToViewport] = useState<boolean>(isFloorplan)
  const [rulerStart, setRulerStart] = useState<RulerPoint | null>(null)
  const [rulerEnd, setRulerEnd] = useState<RulerPoint | null>(null)
  const [isPanning, setIsPanning] = useState(false)
  const [spaceHeld, setSpaceHeld] = useState(false)
  const panOriginRef = useRef<{ x: number; y: number; sl: number; st: number } | null>(null)
  const didDragRef = useRef<boolean>(false)
  const containerRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return
      if (e.code === 'Space' && !e.repeat) {
        setSpaceHeld(true)
      }
    }
    const onKeyUp = (e: KeyboardEvent) => {
      if (e.code === 'Space') setSpaceHeld(false)
    }
    window.addEventListener('keydown', onKeyDown)
    window.addEventListener('keyup', onKeyUp)
    return () => {
      window.removeEventListener('keydown', onKeyDown)
      window.removeEventListener('keyup', onKeyUp)
    }
  }, [])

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
    URL.revokeObjectURL(url)
  }

  const getArchCoords = (
    clientX: number,
    clientY: number,
  ): { xMm: number; yMm: number; xPct: number; yPct: number } | null => {
    const svgEl = containerRef.current?.querySelector('svg')
    if (!svgEl) return null
    const minx = Number.parseFloat(svgEl.getAttribute('data-minx') ?? '')
    const maxy = Number.parseFloat(svgEl.getAttribute('data-maxy') ?? '')
    const scale = Number.parseFloat(svgEl.getAttribute('data-scale') ?? '')
    const padLeft = Number.parseFloat(svgEl.getAttribute('data-pad-left') ?? '40')
    const padTop = Number.parseFloat(svgEl.getAttribute('data-pad-top') ?? '40')
    if (!Number.isFinite(minx) || !Number.isFinite(maxy) || !Number.isFinite(scale) || scale <= 0) {
      return null
    }
    const rect = svgEl.getBoundingClientRect()
    const vb = svgEl.viewBox?.baseVal
    const vbW = vb && vb.width > 0 ? vb.width : rect.width
    const vbH = vb && vb.height > 0 ? vb.height : rect.height
    const relX = (clientX - rect.left) / Math.max(rect.width, 1)
    const relY = (clientY - rect.top) / Math.max(rect.height, 1)
    const sx = relX * vbW
    const sy = relY * vbH
    const xMm = Math.round(minx + (sx - padLeft) / scale)
    const yMm = Math.round(maxy - (sy - padTop) / scale)
    return { xMm, yMm, xPct: relX * 100, yPct: relY * 100 }
  }

  const handleViewportClick = (e: React.MouseEvent<HTMLDivElement>) => {
    if (didDragRef.current) {
      didDragRef.current = false
      return
    }
    if (activeTool === 'pan' || spaceHeld) return

    // 1. Explicit anchor relocate mode
    if (relocateActive && onRelocateClick) {
      const pt = getArchCoords(e.clientX, e.clientY)
      if (pt) onRelocateClick(pt.xMm, pt.yMm)
      return
    }

    if (isFloorplan && activeTool === 'measure') {
      const pt = getArchCoords(e.clientX, e.clientY)
      if (!pt) return
      if (!rulerStart || rulerEnd) {
        setRulerStart(pt)
        setRulerEnd(null)
      } else {
        setRulerEnd(pt)
      }
      return
    }

    if (isFloorplan && activeTool === 'place' && onPlaceAt) {
      const pt = getArchCoords(e.clientX, e.clientY)
      if (!pt) return
      const targetEl = e.target as Element | null
      const roomPoly = targetEl?.closest('.room-poly')
      const roomId = roomPoly?.getAttribute('data-room-id') ?? ''
      onPlaceAt(pt.xMm, pt.yMm, roomId)
      return
    }

    if (isFloorplan && activeTool === 'move' && onMoveAt) {
      // Smart 2-step Move: if no device is selected yet, clicking a device picks it up first!
      const target = e.target as Element | null
      const clickedDev = target?.closest('[data-device-id]')
      if (selection.kind !== 'device' && clickedDev && onSelectEntity) {
        const deviceId = clickedDev.getAttribute('data-device-id')
        if (deviceId) {
          onSelectEntity({ kind: 'device', deviceId })
          return
        }
      }
      const pt = getArchCoords(e.clientX, e.clientY)
      if (pt) onMoveAt(pt.xMm, pt.yMm)
      return
    }

    // 2. Interactive Select mode on Floorplan or SLD
    if (!onSelectEntity) return
    const target = e.target as Element | null
    if (!target) return

    const devEl = target.closest('[data-device-id]')
    if (devEl) {
      const deviceId = devEl.getAttribute('data-device-id')
      if (deviceId) {
        onSelectEntity({ kind: 'device', deviceId })
        return
      }
    }

    const circEl = target.closest('[data-circuit-id]')
    if (circEl && !isFloorplan) {
      const circuitId = circEl.getAttribute('data-circuit-id')
      if (circuitId) {
        onSelectEntity({ kind: 'circuit', circuitId })
        return
      }
    }

    const boardEl = target.closest('[data-board-id]')
    if (boardEl) {
      const boardId = boardEl.getAttribute('data-board-id')
      if (boardId) {
        onSelectEntity({ kind: 'board', boardId })
        return
      }
    }

    const roomEl = target.closest('.room-poly[data-room-id]')
    if (roomEl) {
      const roomId = roomEl.getAttribute('data-room-id')
      if (roomId) {
        onSelectEntity({ kind: 'room', roomId })
      }
    }
  }

  const handleMouseMove = (e: React.MouseEvent<HTMLDivElement>) => {
    if (isPanning && panOriginRef.current && containerRef.current) {
      const dx = e.clientX - panOriginRef.current.x
      const dy = e.clientY - panOriginRef.current.y
      if (Math.abs(dx) > 3 || Math.abs(dy) > 3) {
        didDragRef.current = true
      }
      containerRef.current.scrollLeft = panOriginRef.current.sl - dx
      containerRef.current.scrollTop = panOriginRef.current.st - dy
      return
    }
    if (isFloorplan && onCursorMm) {
      const pt = getArchCoords(e.clientX, e.clientY)
      onCursorMm(pt ? { xMm: pt.xMm, yMm: pt.yMm } : null)
    }
  }

  const handleMouseDown = (e: React.MouseEvent<HTMLDivElement>) => {
    const wantPan =
      e.button === 1 || (e.button === 0 && (activeTool === 'pan' || spaceHeld || e.altKey))
    if (wantPan) {
      if (!containerRef.current) return
      e.preventDefault()
      didDragRef.current = false
      setIsPanning(true)
      panOriginRef.current = {
        x: e.clientX,
        y: e.clientY,
        sl: containerRef.current.scrollLeft,
        st: containerRef.current.scrollTop,
      }
    }
  }

  const stopPan = () => {
    setIsPanning(false)
    panOriginRef.current = null
  }

  const handleWheel = (e: React.WheelEvent<HTMLDivElement>) => {
    if (!e.ctrlKey && !e.metaKey) return
    e.preventDefault()
    setFitToViewport(false)
    setZoomPct((z) => {
      const delta = e.deltaY < 0 ? 20 : -20
      return Math.min(350, Math.max(50, z + delta))
    })
  }

  const scopedDynamicCss = useMemo(() => {
    const rules: string[] = []
    if (isFloorplan) {
      // Hover discoverability so users immediately see rooms and symbols are interactive
      if (activeTool === 'select' && !relocateActive) {
        rules.push(
          `#${id} .room-poly:hover { stroke: #2563eb !important; stroke-width: 1.8 !important; cursor: pointer; }`,
        )
        rules.push(
          `#${id} [data-device-id]:hover { filter: drop-shadow(0 0 3px #0284c7); cursor: pointer; }`,
        )
      }
      for (const [layer, hidden] of Object.entries(hiddenLayers)) {
        if (hidden) {
          rules.push(`#${id} [data-layer="${escapeCssAttr(layer)}"] { display: none !important; }`)
        }
      }
      for (const delId of deletedDeviceIds) {
        const d = escapeCssAttr(delId)
        rules.push(
          `#${id} [data-device-id="${d}"] { opacity: 0.2 !important; filter: grayscale(1); }`,
        )
      }
    }
    if (selection.kind === 'room' && isFloorplan) {
      const rid = escapeCssAttr(selection.roomId)
      rules.push(
        `#${id} .room-poly[data-room-id="${rid}"] { fill: #dbeafe !important; stroke: #1d4ed8 !important; stroke-width: 2.8 !important; }`,
      )
    } else if (selection.kind === 'device' && isFloorplan) {
      const did = escapeCssAttr(selection.deviceId)
      rules.push(
        `#${id} [data-device-id="${did}"] { filter: drop-shadow(0 0 4px #2563eb); stroke: #1d4ed8 !important; stroke-width: 2.4 !important; }`,
      )
    } else if (selection.kind === 'circuit') {
      const cid = escapeCssAttr(selection.circuitId)
      if (isFloorplan) {
        rules.push(`#${id} [data-layer="conduits"] { opacity: 0.22; }`)
        rules.push(
          `#${id} [data-circuit-id="${cid}"] { opacity: 1 !important; filter: drop-shadow(0 0 3px #f59e0b); stroke-width: 2.6 !important; }`,
        )
      } else {
        rules.push(
          `#${id} [data-circuit-id="${cid}"] { filter: drop-shadow(0 0 3px #2563eb); }`,
        )
        rules.push(
          `#${id} rect[data-circuit-id="${cid}"] { stroke: #1d4ed8 !important; stroke-width: 2.4 !important; }`,
        )
      }
    } else if (selection.kind === 'board') {
      const bid = escapeCssAttr(selection.boardId)
      rules.push(
        `#${id} [data-board-id="${bid}"] { filter: drop-shadow(0 0 4px #dc2626); }`,
      )
    }
    return rules.join('\n')
  }, [activeTool, deletedDeviceIds, hiddenLayers, id, isFloorplan, relocateActive, selection])

  const movedEntries = useMemo(() => Object.entries(movedDevicesMm), [movedDevicesMm])
  const needsProjectionMeta =
    isFloorplan && (pendingCustomDevices.length > 0 || movedEntries.length > 0)

  const svgMeta = useMemo(() => {
    if (!needsProjectionMeta) return null
    const getAttr = (name: string) => {
      const m = svgMarkup.match(new RegExp(`${name}="([^"]+)"`))
      return m ? Number.parseFloat(m[1]) : Number.NaN
    }
    const vbMatch = svgMarkup.match(/viewBox="0 0 ([\d.]+) ([\d.]+)"/)
    const minx = getAttr('data-minx')
    const maxy = getAttr('data-maxy')
    const scale = getAttr('data-scale')
    const padLeft = getAttr('data-pad-left')
    const padTop = getAttr('data-pad-top')
    if (
      !vbMatch ||
      !Number.isFinite(minx) ||
      !Number.isFinite(maxy) ||
      !Number.isFinite(scale) ||
      scale <= 0
    ) {
      return null
    }
    return {
      vbW: Number.parseFloat(vbMatch[1]),
      vbH: Number.parseFloat(vbMatch[2]),
      minx,
      maxy,
      scale,
      padLeft: Number.isFinite(padLeft) ? padLeft : 60,
      padTop: Number.isFinite(padTop) ? padTop : 64,
    }
  }, [needsProjectionMeta, svgMarkup])

  const rulerMeasurement =
    rulerStart && rulerEnd ? measureDistanceMm(rulerStart, rulerEnd) : null

  const viewportCursor = isPanning
    ? 'grabbing'
    : activeTool === 'pan' || spaceHeld
      ? 'grab'
      : relocateActive || activeTool === 'place' || activeTool === 'move' || activeTool === 'measure'
        ? 'crosshair'
        : 'default'

  const toPct = (xMm: number, yMm: number) => {
    if (!svgMeta) return { leftPct: 0, topPct: 0 }
    const sx = svgMeta.padLeft + (xMm - svgMeta.minx) * svgMeta.scale
    const sy = svgMeta.padTop + (svgMeta.maxy - yMm) * svgMeta.scale
    return { leftPct: (sx / svgMeta.vbW) * 100, topPct: (sy / svgMeta.vbH) * 100 }
  }

  return (
    <div className="svg-sheet-shell">
      {scopedDynamicCss && <style>{scopedDynamicCss}</style>}
      <div className="svg-toolbar">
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
                </>
              ) : (
                <span>{isEl ? 'Κλικ στο 2ο σημείο...' : 'Click 2nd point...'}</span>
              )}
              <button
                type="button"
                className="btn btn-secondary btn-xs"
                onClick={() => {
                  setRulerStart(null)
                  setRulerEnd(null)
                }}
              >
                ✕
              </button>
            </div>
          )}
          <button
            type="button"
            className="btn btn-secondary btn-xs"
            data-zoom="out"
            title={isEl ? 'Σμίκρυνση' : 'Zoom Out'}
            onClick={() => {
              setFitToViewport(false)
              setZoomPct((z) => Math.max(50, z - 25))
            }}
          >
            −
          </button>
          <span
            id={`zoomLbl_${id}`}
            className="mono"
            style={{ fontSize: '11px', minWidth: '38px', textAlign: 'center' }}
          >
            {zoomPct}%
          </span>
          <button
            type="button"
            className="btn btn-secondary btn-xs"
            data-zoom="in"
            title={isEl ? 'Μεγέθυνση' : 'Zoom In'}
            onClick={() => {
              setFitToViewport(false)
              setZoomPct((z) => Math.min(350, z + 25))
            }}
          >
            +
          </button>
          <button
            type="button"
            className={`btn btn-xs ${fitToViewport ? 'btn-accent' : 'btn-secondary'}`}
            data-zoom="fit"
            title={isEl ? 'Προσαρμογή σχεδίου στην οθόνη' : 'Fit drawing to viewport'}
            onClick={() => {
              setZoomPct(100)
              setFitToViewport(true)
            }}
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

      <div
        id={id}
        ref={containerRef}
        className={`svg-viewport ${isFloorplan ? 'is-floorplan-vp' : ''} ${fitToViewport ? 'is-fit' : ''}`}
        style={{ cursor: viewportCursor }}
        onClick={handleViewportClick}
        onMouseMove={handleMouseMove}
        onMouseDown={handleMouseDown}
        onMouseUp={stopPan}
        onMouseLeave={() => {
          stopPan()
          onCursorMm?.(null)
        }}
        onWheel={handleWheel}
      >
        {modeBanner && (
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
        )}

        <div
          className={`svg-canvas-stage ${fitToViewport ? 'is-fit' : ''}`}
          style={
            fitToViewport
              ? { position: 'relative' }
              : {
                  width: `${zoomPct}%`,
                  minWidth: '100%',
                  position: 'relative',
                  transformOrigin: 'top left',
                }
          }
        >
          <div
            className="svg-markup-host"
            // Server-generated deterministic SVG from trusted FastAPI backend
            dangerouslySetInnerHTML={{ __html: svgMarkup }}
          />

          {/* Ghost markers for unsaved engineer-placed devices prior to Recalculate */}
          {svgMeta && pendingCustomDevices.length > 0 && (
            <div className="cad-overlay-layer" aria-hidden="true">
              {pendingCustomDevices.map((d) => {
                const { leftPct, topPct } = toPct(d.x_mm, d.y_mm)
                const code = SYMBOL_SHORT_CODE[d.device_type] ?? '+'
                return (
                  <span
                    key={d.device_id}
                    className="cad-ghost-pin"
                    style={{ left: `${leftPct}%`, top: `${topPct}%` }}
                    title={`${isEl ? 'Εκκρεμής προσθήκη' : 'Pending'}: ${formatDeviceType(d.device_type, isEl)} (${Math.round(d.x_mm)}, ${Math.round(d.y_mm)} mm)`}
                  >
                    {code}
                  </span>
                )
              })}
            </div>
          )}

          {/* Dashed move vectors & destination badges for unsaved moved devices */}
          {svgMeta && movedEntries.length > 0 && (
            <svg
              className="cad-ruler-overlay"
              viewBox="0 0 100 100"
              preserveAspectRatio="none"
              aria-hidden="true"
            >
              {movedEntries.map(([devId, [nx, ny]]) => {
                const dst = toPct(nx, ny)
                const orig = placedDevices.find((d) => d.device_id === devId)
                const src = orig ? toPct(orig.location_mm.x_mm, orig.location_mm.y_mm) : null
                return (
                  <g key={devId}>
                    {src && (
                      <line
                        x1={src.leftPct}
                        y1={src.topPct}
                        x2={dst.leftPct}
                        y2={dst.topPct}
                        stroke="#2563eb"
                        strokeWidth="0.35"
                        strokeDasharray="1.1,0.8"
                      />
                    )}
                    <circle cx={dst.leftPct} cy={dst.topPct} r="0.9" fill="#2563eb" />
                  </g>
                )
              })}
            </svg>
          )}

          {/* Live vector ruler overlay */}
          {rulerStart && (
            <svg
              className="cad-ruler-overlay"
              viewBox="0 0 100 100"
              preserveAspectRatio="none"
              aria-hidden="true"
            >
              <circle cx={rulerStart.xPct} cy={rulerStart.yPct} r="0.7" fill="#dc2626" />
              {rulerEnd && (
                <>
                  <line
                    x1={rulerStart.xPct}
                    y1={rulerStart.yPct}
                    x2={rulerEnd.xPct}
                    y2={rulerEnd.yPct}
                    stroke="#dc2626"
                    strokeWidth="0.35"
                    strokeDasharray="1.2,0.8"
                  />
                  <circle cx={rulerEnd.xPct} cy={rulerEnd.yPct} r="0.7" fill="#dc2626" />
                </>
              )}
            </svg>
          )}
        </div>
      </div>
    </div>
  )
}
