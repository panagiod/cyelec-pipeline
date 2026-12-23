import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { bakeCadLayersIntoSvg } from '../cad/svgExport'
import type { CadLayerManagerState } from '../types/cyelec'
import { sanitizeSvgMarkup } from '../utils/sanitize'
import {
  applyZoomAnchor,
  captureViewportCenterAnchor,
  captureZoomAnchor,
  computeWheelZoomPct,
  type ZoomAnchor,
} from '../utils/zoomMath'

interface FullscreenSvgModalProps {
  uiLang?: 'en' | 'el'
  title: string
  svgMarkup: string | null
  layerState?: CadLayerManagerState
  deviceLayerOverrides?: Record<string, string>
  onClose: () => void
}

const FS_MIN_ZOOM = 50
const FS_MAX_ZOOM = 600

export function FullscreenSvgModal({
  uiLang = 'en',
  title,
  svgMarkup,
  layerState,
  deviceLayerOverrides,
  onClose,
}: FullscreenSvgModalProps) {
  const isEl = uiLang === 'el'
  const [zoomPct, setZoomPct] = useState<number>(100)
  const [isPanning, setIsPanning] = useState(false)
  const bodyRef = useRef<HTMLDivElement | null>(null)
  const stageRef = useRef<HTMLDivElement | null>(null)
  const pendingAnchorRef = useRef<ZoomAnchor | null>(null)
  const panOriginRef = useRef<{ x: number; y: number; sl: number; st: number } | null>(null)

  const safeSvgMarkup = useMemo(
    () => (svgMarkup ? sanitizeSvgMarkup(svgMarkup) : ''),
    [svgMarkup],
  )

  useEffect(() => {
    const body = bodyRef.current
    if (!body || !svgMarkup) return
    const onWheel = (e: WheelEvent) => {
      e.preventDefault()
      const stage = stageRef.current
      if (stage) {
        pendingAnchorRef.current = captureZoomAnchor(body, stage, e.clientX, e.clientY)
      }
      setZoomPct((z) => computeWheelZoomPct(z, e, FS_MIN_ZOOM, FS_MAX_ZOOM))
    }
    body.addEventListener('wheel', onWheel, { passive: false })
    return () => body.removeEventListener('wheel', onWheel)
  }, [svgMarkup])

  useLayoutEffect(() => {
    const anchor = pendingAnchorRef.current
    const body = bodyRef.current
    const stage = stageRef.current
    if (!anchor || !body || !stage) return
    pendingAnchorRef.current = null
    applyZoomAnchor(body, stage, anchor)
  }, [zoomPct])

  if (!svgMarkup) return null

  const zoomFromCenter = (delta: number) => {
    if (bodyRef.current && stageRef.current) {
      pendingAnchorRef.current = captureViewportCenterAnchor(bodyRef.current, stageRef.current)
    }
    setZoomPct((z) => Math.min(FS_MAX_ZOOM, Math.max(FS_MIN_ZOOM, z + delta)))
  }

  const saveSvg = () => {
    const exportSvg = layerState
      ? bakeCadLayersIntoSvg(svgMarkup, layerState, deviceLayerOverrides)
      : svgMarkup
    const blob = new Blob([exportSvg], { type: 'image/svg+xml;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `${title.replace(/[^A-Za-z0-9_-]+/g, '_')}.svg`
    document.body.appendChild(a)
    a.click()
    a.remove()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  }

  const handleMouseDown = (e: React.MouseEvent<HTMLDivElement>) => {
    if (e.button !== 0 && e.button !== 1) return
    const body = bodyRef.current
    if (!body) return
    const scrollable =
      body.scrollWidth > body.clientWidth + 2 || body.scrollHeight > body.clientHeight + 2
    if (e.button === 0 && !scrollable) return
    e.preventDefault()
    setIsPanning(true)
    panOriginRef.current = {
      x: e.clientX,
      y: e.clientY,
      sl: body.scrollLeft,
      st: body.scrollTop,
    }
  }

  const handleMouseMove = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!isPanning || !panOriginRef.current || !bodyRef.current) return
    bodyRef.current.scrollLeft = panOriginRef.current.sl - (e.clientX - panOriginRef.current.x)
    bodyRef.current.scrollTop = panOriginRef.current.st - (e.clientY - panOriginRef.current.y)
  }

  const stopPan = () => {
    setIsPanning(false)
    panOriginRef.current = null
  }

  return (
    <div
      id="fsModal"
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label={title}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
    >
      <div className="fs-modal">
        <div className="fs-hdr">
          <strong>{title}</strong>
          <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
            <button
              type="button"
              className="btn btn-secondary btn-xs"
              title={isEl ? 'Σμίκρυνση' : 'Zoom Out'}
              onClick={() => zoomFromCenter(-25)}
            >
              −
            </button>
            <span
              className="mono"
              style={{ fontSize: '11.5px', minWidth: '40px', textAlign: 'center' }}
              title={
                isEl
                  ? 'Κύλιση τροχού για ζουμ (50%–600%) · Σύρετε για μετακίνηση'
                  : 'Scroll wheel to zoom (50%–600%) · Drag to pan'
              }
            >
              {zoomPct}%
            </span>
            <button
              type="button"
              className="btn btn-secondary btn-xs"
              title={isEl ? 'Μεγέθυνση' : 'Zoom In'}
              onClick={() => zoomFromCenter(25)}
            >
              +
            </button>
            <button
              type="button"
              className="btn btn-secondary btn-xs"
              onClick={() => {
                pendingAnchorRef.current = null
                setZoomPct(100)
                if (bodyRef.current) {
                  bodyRef.current.scrollLeft = 0
                  bodyRef.current.scrollTop = 0
                }
              }}
            >
              {isEl ? 'Προσαρμογή' : 'Fit'}
            </button>
            <button type="button" className="btn btn-secondary btn-xs" onClick={saveSvg}>
              {isEl ? 'Αποθήκευση SVG' : 'Save SVG'}
            </button>
            <button type="button" className="btn btn-active btn-xs" onClick={onClose}>
              {isEl ? 'Κλείσιμο (Esc)' : 'Close (Esc)'}
            </button>
          </div>
        </div>
        <div
          ref={bodyRef}
          className="fs-body"
          style={{ cursor: isPanning ? 'grabbing' : zoomPct > 100 ? 'grab' : 'default' }}
          onMouseDown={handleMouseDown}
          onMouseMove={handleMouseMove}
          onMouseUp={stopPan}
          onMouseLeave={stopPan}
        >
          <div
            ref={stageRef}
            style={{ width: `${zoomPct}%`, margin: '0 auto' }}
            dangerouslySetInnerHTML={{ __html: safeSvgMarkup }}
          />
        </div>
      </div>
    </div>
  )
}
