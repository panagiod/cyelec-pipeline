import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { sanitizeSvgMarkup } from '../utils/sanitize'
import {
  type ZoomAnchor,
  applyZoomAnchor,
  captureViewportCenterAnchor,
  captureZoomAnchor,
  computeWheelZoomPct,
} from '../utils/zoomMath'

export interface SvgViewBox {
  x: number
  y: number
  w: number
  h: number
}

export interface ArchTransformMeta {
  minx: number
  maxy: number
  scale: number
  padLeft: number
  padTop: number
}

export interface ParsedSvgGeom {
  fullVb: SvgViewBox
  planBox: SvgViewBox | null
  archMeta: ArchTransformMeta | null
}

export function findRootSvg(host: HTMLDivElement | null): SVGSVGElement | null {
  if (!host) return null
  for (let child = host.firstElementChild; child; child = child.nextElementSibling) {
    if (child.tagName.toLowerCase() === 'svg') return child as SVGSVGElement
  }
  return null
}

/**
 * Computes a crisp SVG viewBox tightly framing a single room polygon (+ architectural
 * wall/door margin) directly from the floorplan SVG markup.
 */
export function extractRoomFocusBox(
  svgMarkup: string,
  roomId: string | null | undefined,
  geom: ParsedSvgGeom,
): SvgViewBox | null {
  if (!roomId || !svgMarkup) return null
  const polyRe = /<polygon\b[^>]*>/g
  let minX = Number.POSITIVE_INFINITY
  let minY = Number.POSITIVE_INFINITY
  let maxX = Number.NEGATIVE_INFINITY
  let maxY = Number.NEGATIVE_INFINITY
  let found = false

  let match: RegExpExecArray | null = polyRe.exec(svgMarkup)
  while (match !== null) {
    const tag = match[0]
    if (tag.includes('room-poly')) {
      const idMatch = tag.match(/\bdata-room-id="([^"]+)"/)
      if (idMatch && idMatch[1] === roomId) {
        const ptsMatch = tag.match(/\bpoints="([^"]+)"/)
        const ptsRaw = ptsMatch?.[1]
        if (ptsRaw) {
          const tokens = ptsRaw.trim().split(/[\s,]+/)
          const count = Math.floor(tokens.length / 2)
          for (let i = 0; i < count; i += 1) {
            const tx = tokens[i * 2]
            const ty = tokens[i * 2 + 1]
            if (tx === undefined || ty === undefined) continue
            const x = Number.parseFloat(tx)
            const y = Number.parseFloat(ty)
            if (Number.isFinite(x) && Number.isFinite(y)) {
              if (x < minX) minX = x
              if (y < minY) minY = y
              if (x > maxX) maxX = x
              if (y > maxY) maxY = y
              found = true
            }
          }
        }
      }
    }
    match = polyRe.exec(svgMarkup)
  }

  if (!found || !Number.isFinite(minX) || maxX - minX < 1 || maxY - minY < 1) {
    return null
  }

  const scale = geom.archMeta?.scale ?? 0
  const rawW = maxX - minX
  const rawH = maxY - minY
  const padPx =
    scale > 0
      ? Math.max(28, Math.min(88, 850 * scale))
      : Math.max(26, Math.min(rawW, rawH) * 0.24)
  const minSpan = scale > 0 ? Math.max(88, 2400 * scale) : 96

  const cx = (minX + maxX) * 0.5
  const cy = (minY + maxY) * 0.5
  const halfW = Math.max(rawW * 0.5 + padPx, minSpan * 0.5)
  const halfH = Math.max(rawH * 0.5 + padPx, minSpan * 0.5)

  const vb = geom.fullVb
  const maxRight = vb.x + vb.w
  const maxBottom = vb.y + vb.h
  const x0 = Math.max(vb.x, cx - halfW)
  const y0 = Math.max(vb.y, cy - halfH)
  const x1 = Math.min(maxRight, cx + halfW)
  const y1 = Math.min(maxBottom, cy + halfH)
  const w = x1 - x0
  const h = y1 - y0
  if (w < 20 || h < 20) return null
  return { x: x0, y: y0, w, h }
}

export function useSvgViewport(
  svgMarkup: string,
  isFloorplan: boolean,
  focusedRoomId?: string | null,
) {
  const normFocusRoom = isFloorplan ? (focusedRoomId ?? null) : null
  const [zoomPct, setZoomPct] = useState<number>(100)
  const [fitToViewport, setFitToViewport] = useState<boolean>(isFloorplan)
  const [sheetViewMode, setSheetViewMode] = useState<'plan' | 'sheet'>(
    isFloorplan ? 'plan' : 'sheet',
  )
  const [vpSize, setVpSize] = useState<{ w: number; h: number }>({ w: 0, h: 0 })
  const [prevFocusRoom, setPrevFocusRoom] = useState<string | null>(normFocusRoom)

  // When switching between rooms (or entering/exiting Room Focus), cleanly re-fit to the new frame
  // without resetting zoom/pan when Auto-Sync refreshes svgMarkup inside the same room.
  if (normFocusRoom !== prevFocusRoom) {
    setPrevFocusRoom(normFocusRoom)
    setZoomPct(100)
    setFitToViewport(true)
    if (normFocusRoom) {
      setSheetViewMode('plan')
    }
  }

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

  const invalidateSvgRect = useCallback(() => {
    svgRectRef.current = null
  }, [])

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

  const svgGeom = useMemo<ParsedSvgGeom>(() => {
    const openTagMatch = svgMarkup.match(/<svg\b[^>]*>/)
    const openTag = openTagMatch ? openTagMatch[0] : ''
    const getAttr = (name: string) => {
      const m = openTag.match(new RegExp(`${name}="([^"]+)"`))
      return m?.[1] ? Number.parseFloat(m[1]) : Number.NaN
    }
    const vbMatch = openTag.match(/viewBox="([-\d.]+)\s+([-\d.]+)\s+([\d.]+)\s+([\d.]+)"/)
    const fullVb =
      vbMatch && vbMatch[1] && vbMatch[2] && vbMatch[3] && vbMatch[4]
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

  const roomFocusBox = useMemo<SvgViewBox | null>(
    () => (normFocusRoom ? extractRoomFocusBox(svgMarkup, normFocusRoom, svgGeom) : null),
    [normFocusRoom, svgGeom, svgMarkup],
  )

  const hasPlanFocus = isFloorplan && (roomFocusBox !== null || svgGeom.planBox !== null)
  const effectiveViewMode: 'plan' | 'sheet' =
    hasPlanFocus && sheetViewMode === 'plan' ? 'plan' : 'sheet'
  const planCropBox = roomFocusBox ?? svgGeom.planBox
  const activeVb = effectiveViewMode === 'plan' && planCropBox ? planCropBox : svgGeom.fullVb

  const safeSvgMarkup = useMemo(() => sanitizeSvgMarkup(svgMarkup), [svgMarkup])
  const svgInnerHtml = useMemo(() => ({ __html: safeSvgMarkup }), [safeSvgMarkup])

  // Reset scroll position strictly when switching rooms (not on in-room Auto-Sync updates)
  useLayoutEffect(() => {
    pendingAnchorRef.current = null
    if (containerRef.current) {
      containerRef.current.scrollLeft = 0
      containerRef.current.scrollTop = 0
    }
    invalidateSvgRect()
  }, [normFocusRoom, invalidateSvgRect])

  // Mutate root <svg> viewBox/width/height in place for Room Focus / Plan Focus vs ISO Sheet
  // without re-running DOMPurify or tearing down mounted SVG DOM (declared before applyZoomAnchor).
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
    if (effectiveViewMode === 'plan' && planCropBox) {
      const { x, y, w, h } = planCropBox
      const vbVal = `${x.toFixed(2)} ${y.toFixed(2)} ${w.toFixed(2)} ${h.toFixed(2)}`
      syncAttr('viewBox', vbVal)
      syncAttr('width', String(Math.round(w)))
      syncAttr('height', String(Math.round(h)))
    } else {
      syncAttr('viewBox', orig.viewBox)
      syncAttr('width', orig.width)
      syncAttr('height', orig.height)
    }
  }, [safeSvgMarkup, effectiveViewMode, planCropBox])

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
        // Native vector pixel dimensions keep SVG lines & text razor-sharp at 600% zoom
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

  useLayoutEffect(() => {
    const anchor = pendingAnchorRef.current
    const vp = containerRef.current
    const stage = stageRef.current
    if (!anchor || !vp || !stage) return
    pendingAnchorRef.current = null
    applyZoomAnchor(vp, stage, anchor)
    invalidateSvgRect()
  }, [zoomPct, fitToViewport, effectiveViewMode, invalidateSvgRect])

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

  const zoomByDelta = useCallback((delta: number) => {
    if (containerRef.current && stageRef.current) {
      pendingAnchorRef.current = captureViewportCenterAnchor(
        containerRef.current,
        stageRef.current,
      )
    }
    setFitToViewport(false)
    setZoomPct((z) => Math.min(600, Math.max(50, z + delta)))
  }, [])

  const resetFit = useCallback(() => {
    pendingAnchorRef.current = null
    setZoomPct(100)
    setFitToViewport(true)
    if (containerRef.current) {
      containerRef.current.scrollLeft = 0
      containerRef.current.scrollTop = 0
    }
    invalidateSvgRect()
  }, [invalidateSvgRect])

  return {
    zoomPct,
    fitToViewport,
    sheetViewMode,
    setSheetViewMode,
    hasPlanFocus,
    roomFocusBox,
    isRoomFocused: roomFocusBox !== null,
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
  }
}
