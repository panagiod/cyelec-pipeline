import { useMemo, useRef, useState } from 'react'
import { measureDistanceMm } from '../state/useCadOverrides'
import type {
  CadLayerKey,
  CadSelection,
  CadTool,
  CustomDeviceDraft,
} from '../types/cyelec'

interface SvgSheetViewerProps {
  id: string
  title: string
  svgMarkup: string
  extraToolbar?: React.ReactNode
  isFloorplan?: boolean
  activeTool?: CadTool
  relocateActive?: boolean
  selection?: CadSelection
  hiddenLayers?: Partial<Record<CadLayerKey, boolean>>
  pendingCustomDevices?: CustomDeviceDraft[]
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
  title,
  svgMarkup,
  extraToolbar,
  isFloorplan = false,
  activeTool = 'select',
  relocateActive = false,
  selection = { kind: 'none' },
  hiddenLayers = {},
  pendingCustomDevices = [],
  onSelectEntity,
  onPlaceAt,
  onMoveAt,
  onRelocateClick,
  onCursorMm,
  onOpenFullscreen,
}: SvgSheetViewerProps) {
  const [zoomPct, setZoomPct] = useState<number>(100)
  const [rulerStart, setRulerStart] = useState<RulerPoint | null>(null)
  const [rulerEnd, setRulerEnd] = useState<RulerPoint | null>(null)
  const [isPanning, setIsPanning] = useState(false)
  const panOriginRef = useRef<{ x: number; y: number; sl: number; st: number } | null>(null)
  const containerRef = useRef<HTMLDivElement | null>(null)

  const handleDownloadSvg = () => {
    const blob = new Blob([svgMarkup], { type: 'image/svg+xml;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `${title.replace(/[^A-Za-z0-9_-]+/g, '_')}.svg`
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
    // 1. Explicit legacy anchor relocate mode (or active Move tool)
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
    if (e.button === 1 || (e.button === 0 && e.altKey)) {
      if (!containerRef.current) return
      e.preventDefault()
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
    setZoomPct((z) => {
      const delta = e.deltaY < 0 ? 15 : -15
      return Math.min(300, Math.max(50, z + delta))
    })
  }

  const scopedDynamicCss = useMemo(() => {
    const rules: string[] = []
    if (isFloorplan) {
      for (const [layer, hidden] of Object.entries(hiddenLayers)) {
        if (hidden) {
          rules.push(`#${id} [data-layer="${escapeCssAttr(layer)}"] { display: none !important; }`)
        }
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
  }, [hiddenLayers, id, isFloorplan, selection])

  // Parse SVG projection header so pending custom device preview markers align accurately
  const svgMeta = useMemo(() => {
    if (!isFloorplan || pendingCustomDevices.length === 0) return null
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
  }, [isFloorplan, pendingCustomDevices.length, svgMarkup])

  const rulerMeasurement =
    rulerStart && rulerEnd ? measureDistanceMm(rulerStart, rulerEnd) : null

  const viewportCursor = isPanning
    ? 'grabbing'
    : relocateActive || activeTool === 'place' || activeTool === 'move' || activeTool === 'measure'
      ? 'crosshair'
      : 'default'

  return (
    <div className="svg-sheet-shell">
      {scopedDynamicCss && <style>{scopedDynamicCss}</style>}
      <div className="svg-toolbar">
        <div className="svg-tb-group">
          <strong className="svg-tb-title">{title}</strong>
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
                    title="Cyprus EAC 17th Ed. 3.0m bathroom socket clearance"
                  >
                    {rulerMeasurement.passesEac3m ? '≥3.0m EAC OK' : '<3.0m Bath Excl'}
                  </span>
                </>
              ) : (
                <span>Click 2nd point...</span>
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
            onClick={() => setZoomPct((z) => Math.max(50, z - 25))}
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
            onClick={() => setZoomPct((z) => Math.min(300, z + 25))}
          >
            +
          </button>
          <button
            type="button"
            className="btn btn-secondary btn-xs"
            data-zoom="fit"
            onClick={() => setZoomPct(100)}
          >
            Fit
          </button>
          <button
            type="button"
            className="btn btn-secondary btn-xs"
            onClick={() => onOpenFullscreen(title, svgMarkup)}
          >
            Fullscreen
          </button>
          <button type="button" className="btn btn-secondary btn-xs" onClick={handleDownloadSvg}>
            Save SVG
          </button>
        </div>
      </div>

      <div
        id={id}
        ref={containerRef}
        className="svg-viewport"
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
        <div
          className="svg-canvas-stage"
          style={{
            width: `${zoomPct}%`,
            minWidth: '100%',
            position: 'relative',
            transformOrigin: 'top left',
          }}
        >
          <div
            // Server-generated deterministic SVG from trusted FastAPI backend
            dangerouslySetInnerHTML={{ __html: svgMarkup }}
          />

          {/* Ghost markers for unsaved engineer-placed devices prior to Re-Solve */}
          {svgMeta && pendingCustomDevices.length > 0 && (
            <div className="cad-overlay-layer" aria-hidden="true">
              {pendingCustomDevices.map((d) => {
                const sx = svgMeta.padLeft + (d.x_mm - svgMeta.minx) * svgMeta.scale
                const sy = svgMeta.padTop + (svgMeta.maxy - d.y_mm) * svgMeta.scale
                const leftPct = (sx / svgMeta.vbW) * 100
                const topPct = (sy / svgMeta.vbH) * 100
                return (
                  <span
                    key={d.device_id}
                    className="cad-ghost-pin"
                    style={{ left: `${leftPct}%`, top: `${topPct}%` }}
                    title={`Pending: ${d.device_type} (${Math.round(d.x_mm)}, ${Math.round(d.y_mm)} mm)`}
                  >
                    +
                  </span>
                )
              })}
            </div>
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
                    strokeDasharray="1,0.6"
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
