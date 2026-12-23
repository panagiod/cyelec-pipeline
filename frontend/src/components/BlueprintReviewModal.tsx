import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { pdfAutoDetectApi, pdfPageImageApi } from '../api/client'
import type { I18nDict } from '../i18n'
import { formatRoomType } from '../i18n/labels'
import { countTracedRooms } from '../state/inputPipeline'
import {
  applyZoomAnchor,
  captureViewportCenterAnchor,
  captureZoomAnchor,
  computeWheelZoomPct,
} from '../utils/zoomMath'
import {
  ALL_ROOM_TYPES,
  type AuthSession,
  type PdfPreflightResult,
  type RoomType,
  type TracedFloorState,
  type TracedRoomBox,
} from '../types/cyelec'

type ToolMode = 'select' | 'pan' | 'calibrate' | 'room' | 'db'

const ROOM_OPTION_LABELS: Record<RoomType, { en: string; el: string }> = {
  living_room: { en: 'Living / Family Room', el: 'Σαλόνι / Καθιστικό' },
  kitchen: { en: 'Kitchen / Dining', el: 'Κουζίνα / Τραπεζαρία' },
  kitchen_living: { en: 'Open Kitchen-Living', el: 'Ενιαία Σαλονοκουζίνα' },
  master_bedroom: { en: 'Master Bedroom', el: 'Κύριο Υπνοδωμάτιο' },
  bedroom: { en: 'Bedroom / Study', el: 'Υπνοδωμάτιο / Γραφείο' },
  bathroom: { en: 'Bathroom', el: 'Μπάνιο / Λουτρό' },
  ensuite: { en: 'En-Suite Bath', el: 'Ιδιωτικό Μπάνιο (En-Suite)' },
  wc: { en: 'Guest WC', el: 'WC Επισκεπτών' },
  corridor: { en: 'Corridor / Foyer', el: 'Διάδρομος / Χολ' },
  common_lobby: { en: 'Common / Entrance / Lift Lobby', el: 'Κοινόχρηστη Είσοδος / Λόμπι' },
  stairwell: { en: 'Stairwell', el: 'Κλιμακοστάσιο' },
  utility: { en: 'Utility / Laundry', el: 'Πλυσταριό / Βοηθητικός' },
  veranda: { en: 'Veranda / Terrace / BBQ', el: 'Βεράντα / Αίθριο' },
  storage: { en: 'Storage / Cellar', el: 'Αποθήκη' },
  parking_pilotis: { en: 'Covered Parking / Pilotis', el: 'Πυλωτή / Καλυμμένο Πάρκινγκ' },
  underground_garage: { en: 'Underground Parking Garage', el: 'Υπόγειο Γκαράζ / Πάρκινγκ' },
  meter_room: { en: 'EAC Meter / LV Switchroom', el: 'Χώρος Μετρητών ΑΗΚ / Πινάκων' },
  plant_room: { en: 'Plant / Pump / Mech Room', el: 'Μηχανοστάσιο / Αντλιοστάσιο' },
  lift_shaft: { en: 'Lift Shaft', el: 'Φρέαρ Ανελκυστήρα' },
  open_office: { en: 'Commercial Office', el: 'Χώρος Γραφείων' },
  meeting_room: { en: 'Meeting / Board Room', el: 'Αίθουσα Συσκέψεων' },
  server_room: { en: 'Server / IT Room', el: 'Χώρος Διακομιστών' },
  retail_floor: { en: 'Retail / Shop Floor', el: 'Χώρος Καταστήματος' },
  warehouse: { en: 'Warehouse / Logistics', el: 'Αποθήκη Εμπορευμάτων' },
}

const ROOM_OPTIONS: Array<{ value: RoomType; labelEn: string; labelEl: string }> =
  ALL_ROOM_TYPES.map((value) => ({
    value,
    labelEn: ROOM_OPTION_LABELS[value].en,
    labelEl: ROOM_OPTION_LABELS[value].el,
  }))

const SOURCE_STYLE: Record<
  TracedRoomBox['source'],
  { fill: string; stroke: string; badge: string; badgeCls: string }
> = {
  ocr_wall: {
    fill: 'rgba(16, 185, 129, 0.22)',
    stroke: '#059669',
    badge: 'OCR',
    badgeCls: 'b-pass',
  },
  ocr_auto: {
    fill: 'rgba(16, 185, 129, 0.22)',
    stroke: '#059669',
    badge: 'OCR',
    badgeCls: 'b-pass',
  },
  ocr_openplan: {
    fill: 'rgba(37, 99, 235, 0.20)',
    stroke: '#1d4ed8',
    badge: 'OPEN',
    badgeCls: 'b-info',
  },
  ocr_semiopen: {
    fill: 'rgba(124, 58, 237, 0.18)',
    stroke: '#7c3aed',
    badge: 'EXT',
    badgeCls: 'b-info',
  },
  wall_inferred: {
    fill: 'rgba(245, 158, 11, 0.22)',
    stroke: '#d97706',
    badge: 'WALL',
    badgeCls: 'b-warn',
  },
  manual: {
    fill: 'rgba(2, 132, 199, 0.22)',
    stroke: '#0284c7',
    badge: 'USER',
    badgeCls: 'b-info',
  },
}

function pointInPolygon(x: number, y: number, poly: Array<[number, number]>): boolean {
  let inside = false
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const pi = poly[i]
    const pj = poly[j]
    if (!pi || !pj) continue
    const [xi, yi] = pi
    const [xj, yj] = pj
    const intersect = yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi || 1e-9) + xi
    if (intersect) inside = !inside
  }
  return inside
}

function computeRoomAreaM2(r: TracedRoomBox, mmPerPx: number | null): number | null {
  if (mmPerPx && mmPerPx > 0) {
    if (r.polygonPx && r.polygonPx.length >= 3) {
      let twiceArea = 0
      for (let i = 0; i < r.polygonPx.length; i++) {
        const p1 = r.polygonPx[i]
        const p2 = r.polygonPx[(i + 1) % r.polygonPx.length]
        if (!p1 || !p2) continue
        const [x1, y1] = p1
        const [x2, y2] = p2
        twiceArea += x1 * y2 - x2 * y1
      }
      return (Math.abs(twiceArea) * 0.5 * mmPerPx * mmPerPx) / 1_000_000
    }
    return (
      ((Math.abs(r.x1Px - r.x0Px) * mmPerPx) / 1000) *
      ((Math.abs(r.y1Px - r.y0Px) * mmPerPx) / 1000)
    )
  }
  if (r.areaM2 !== undefined && r.areaM2 > 0) return r.areaM2
  return null
}

interface BlueprintReviewModalProps {
  open: boolean
  dict: I18nDict
  uiLang?: 'en' | 'el'
  file: File
  preflight: PdfPreflightResult
  floors: Record<number, TracedFloorState>
  activePageNo: number
  session: AuthSession
  ocrAvailable: boolean
  overallCoveragePct?: number
  crossCheckStatus?: 'pass' | 'review' | 'incomplete'
  detectedFeatures?: string[]
  onClose: () => void
  onSelectPage: (pageNo: number) => void
  onUpdateFloor: (pageNo: number, updater: (fl: TracedFloorState) => TracedFloorState) => void
  onExportAndSolve: (autoSolve: boolean) => Promise<void>
}

export function BlueprintReviewModal({
  open,
  dict,
  uiLang = 'en',
  file,
  preflight,
  floors,
  activePageNo,
  session,
  ocrAvailable,
  overallCoveragePct,
  crossCheckStatus,
  detectedFeatures,
  onClose,
  onSelectPage,
  onUpdateFloor,
  onExportAndSolve,
}: BlueprintReviewModalProps) {
  const isEl = uiLang === 'el'
  const bgCanvasRef = useRef<HTMLCanvasElement | null>(null)
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const wrapRef = useRef<HTMLDivElement | null>(null)
  const imgRef = useRef<HTMLImageElement | null>(null)
  const canvasRectRef = useRef<DOMRect | null>(null)
  const overlayRafRef = useRef<number | null>(null)
  const dragMoveRafRef = useRef<number | null>(null)
  const pendingDragPtRef = useRef<{ x: number; y: number } | null>(null)
  const pageImageCache = useRef<Map<number, { url: string; w: number; h: number }>>(new Map())
  const pendingZoomAnchorRef = useRef<{ fx: number; fy: number; cursorX: number; cursorY: number } | null>(null)

  const [mode, setMode] = useState<ToolMode>('select')
  const [zoom, setZoom] = useState<number>(0.65)
  const [imgDims, setImgDims] = useState<{ w: number; h: number }>({ w: 0, h: 0 })
  const [knownMeters, setKnownMeters] = useState<string>('10.00')
  const [roomType, setRoomType] = useState<RoomType>('living_room')
  const [roomLabel, setRoomLabel] = useState<string>('')
  const [selectedRoomId, setSelectedRoomId] = useState<string | null>(null)
  const [calPt1, setCalPt1] = useState<{ x: number; y: number } | null>(null)
  const [dragStart, setDragStart] = useState<{ x: number; y: number } | null>(null)
  const [dragCur, setDragCur] = useState<{ x: number; y: number } | null>(null)
  const panOriginRef = useRef<{ x: number; y: number; sl: number; st: number } | null>(null)
  const [roomUndoStack, setRoomUndoStack] = useState<TracedRoomBox[][]>([])
  const [statusMsg, setStatusMsg] = useState<string>('')
  const [isExporting, setIsExporting] = useState<boolean>(false)
  const [isDetectingPage, setIsDetectingPage] = useState<boolean>(false)

  const activeFloor: TracedFloorState = useMemo(
    () =>
      floors[activePageNo] ?? {
        pageNo: activePageNo,
        floor: 'GF',
        titleHint: `Page ${activePageNo}`,
        submainM: 10,
        widthPt: preflight.pages.find((p) => p.page_no === activePageNo)?.width_pt ?? 1735,
        mmPerPx: null,
        calLine: null,
        dbPx: null,
        doorsPx: [],
        voidPolygonsPx: [],
        crossCheck: null,
        rooms: [],
      },
    [floors, activePageNo, preflight.pages],
  )

  // Clear image cache when uploaded file changes
  useEffect(() => {
    pageImageCache.current.clear()
  }, [file])

  // Load high-res blueprint image for activePageNo
  useEffect(() => {
    if (!open) return
    let cancelled = false
    const ac = new AbortController()

    const applyImage = (url: string, fallbackW: number, fallbackH: number) => {
      const img = new Image()
      img.onload = () => {
        if (cancelled) return
        imgRef.current = img
        const w = img.naturalWidth || fallbackW
        const h = img.naturalHeight || fallbackH
        setImgDims({ w, h })
        const wrapW = wrapRef.current ? wrapRef.current.clientWidth - 28 : 960
        const fitZ = Math.min(1.0, wrapW / Math.max(w, 1))
        setZoom(Math.max(0.35, Math.round(fitZ * 20) / 20))
        setStatusMsg('')
      }
      img.src = url
    }

    const cached = pageImageCache.current.get(activePageNo)
    if (cached) {
      applyImage(cached.url, cached.w, cached.h)
      return () => {
        cancelled = true
      }
    }

    setStatusMsg(isEl ? `Φόρτωση Σελίδας ${activePageNo}...` : `Loading Page ${activePageNo}...`)
    pdfPageImageApi(file, activePageNo, session, ac.signal)
      .then((res) => {
        if (cancelled) return
        pageImageCache.current.set(activePageNo, {
          url: res.image_data_url,
          w: res.width_px,
          h: res.height_px,
        })
        applyImage(res.image_data_url, res.width_px, res.height_px)
      })
      .catch((err: unknown) => {
        if (!cancelled && !(err instanceof DOMException && err.name === 'AbortError')) {
          setStatusMsg(
            err instanceof Error
              ? err.message
              : isEl
                ? 'Αποτυχία φόρτωσης εικόνας σελίδας'
                : 'Failed to load page image',
          )
        }
      })

    return () => {
      cancelled = true
      ac.abort()
    }
  }, [open, activePageNo, file, session, isEl])

  const canvasW = imgDims.w > 0 ? Math.max(300, Math.round(imgDims.w * zoom)) : 0
  const canvasH = imgDims.h > 0 ? Math.max(200, Math.round(imgDims.h * zoom)) : 0

  useEffect(() => {
    const wrap = wrapRef.current
    if (!open || !wrap) return
    const invalidateRect = () => {
      canvasRectRef.current = null
    }
    const onWheel = (e: WheelEvent) => {
      e.preventDefault()
      invalidateRect()
      const canvas = canvasRef.current
      if (canvas) {
        pendingZoomAnchorRef.current = captureZoomAnchor(wrap, canvas, e.clientX, e.clientY)
      }
      setZoom((z) => {
        const nextPct = computeWheelZoomPct(Math.round(z * 100), e, 25, 400)
        return Number((nextPct / 100).toFixed(2))
      })
    }
    wrap.addEventListener('wheel', onWheel, { passive: false })
    wrap.addEventListener('scroll', invalidateRect, { passive: true })
    window.addEventListener('resize', invalidateRect, { passive: true })
    return () => {
      wrap.removeEventListener('wheel', onWheel)
      wrap.removeEventListener('scroll', invalidateRect)
      window.removeEventListener('resize', invalidateRect)
      if (dragMoveRafRef.current !== null) {
        window.cancelAnimationFrame(dragMoveRafRef.current)
        dragMoveRafRef.current = null
      }
    }
  }, [open])

  useLayoutEffect(() => {
    canvasRectRef.current = null
    const anchor = pendingZoomAnchorRef.current
    const wrap = wrapRef.current
    const canvas = canvasRef.current
    if (!anchor || !wrap || !canvas) return
    pendingZoomAnchorRef.current = null
    applyZoomAnchor(wrap, canvas, anchor)
  }, [zoom, canvasW, canvasH])

  // Layer 1 (Static Background): draw blueprint raster at HiDPI resolution when image or zoom changes (P2-F14)
  useEffect(() => {
    const bgCv = bgCanvasRef.current
    const img = imgRef.current
    if (!open || !bgCv || !img || canvasW === 0 || canvasH === 0) return
    const rawDpr = typeof window !== 'undefined' ? window.devicePixelRatio || 1 : 1
    const maxScale = Math.min(8192 / Math.max(canvasW, 1), 8192 / Math.max(canvasH, 1))
    const dpr = Math.max(1, Math.min(rawDpr, 2, maxScale))
    const bufW = Math.round(canvasW * dpr)
    const bufH = Math.round(canvasH * dpr)
    if (bgCv.width !== bufW) bgCv.width = bufW
    if (bgCv.height !== bufH) bgCv.height = bufH
    const ctx = bgCv.getContext('2d')
    if (!ctx) return
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    ctx.imageSmoothingEnabled = true
    ctx.imageSmoothingQuality = 'high'
    ctx.clearRect(0, 0, canvasW, canvasH)
    ctx.drawImage(img, 0, 0, canvasW, canvasH)
  }, [open, imgDims, canvasW, canvasH])

  // Layer 2 (Interactive Vector Overlay): rAF-coalesced HiDPI redraw of rooms, calibration, doors & drag box
  useEffect(() => {
    const cv = canvasRef.current
    if (!open || !cv || canvasW === 0 || canvasH === 0) return

    const drawOverlay = () => {
      overlayRafRef.current = null
      const cw = canvasW
      const ch = canvasH
      const rawDpr = typeof window !== 'undefined' ? window.devicePixelRatio || 1 : 1
      const maxScale = Math.min(8192 / Math.max(cw, 1), 8192 / Math.max(ch, 1))
      const dpr = Math.max(1, Math.min(rawDpr, 2, maxScale))
      const bufW = Math.round(cw * dpr)
      const bufH = Math.round(ch * dpr)
      if (cv.width !== bufW) cv.width = bufW
      if (cv.height !== bufH) cv.height = bufH
      const ctx = cv.getContext('2d')
      if (!ctx) return
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)

      const refW = activeFloor.imageWidthPx || imgDims.w
      const refH = activeFloor.imageHeightPx || imgDims.h
      const sx = cw / Math.max(refW, 1)
      const sy = ch / Math.max(refH, 1)

      ctx.clearRect(0, 0, cw, ch)

      if (activeFloor.calLine) {
        const c = activeFloor.calLine
        ctx.strokeStyle = '#dc2626'
        ctx.lineWidth = 2.5
        ctx.beginPath()
        ctx.moveTo(c.x1 * sx, c.y1 * sy)
        ctx.lineTo(c.x2 * sx, c.y2 * sy)
        ctx.stroke()
      }

      if (calPt1) {
        ctx.fillStyle = '#dc2626'
        ctx.beginPath()
        ctx.arc(calPt1.x * sx, calPt1.y * sy, 5, 0, Math.PI * 2)
        ctx.fill()
      }

      // Draw excluded double-height voids (OPEN DOWN / ATRIUM) with dashed outline
      for (const vPoly of activeFloor.voidPolygonsPx ?? []) {
        const v0 = vPoly[0]
        if (!v0 || vPoly.length < 3) continue
        ctx.save()
        ctx.beginPath()
        ctx.moveTo(v0[0] * sx, v0[1] * sy)
        for (let i = 1; i < vPoly.length; i++) {
          const vp = vPoly[i]
          if (vp) ctx.lineTo(vp[0] * sx, vp[1] * sy)
        }
        ctx.closePath()
        ctx.fillStyle = 'rgba(100, 116, 139, 0.14)'
        ctx.strokeStyle = '#64748b'
        ctx.lineWidth = 2
        ctx.setLineDash([6, 4])
        ctx.fill()
        ctx.stroke()
        const vx = (vPoly.reduce((s, p) => s + p[0], 0) / vPoly.length) * sx
        const vy = (vPoly.reduce((s, p) => s + p[1], 0) / vPoly.length) * sy
        ctx.setLineDash([])
        ctx.fillStyle = '#475569'
        ctx.font = 'bold 10px Inter, sans-serif'
        ctx.fillText(isEl ? 'ΚΕΝΟ (ΕΞΑΙΡΕΙΤΑΙ)' : 'VOID (EXCLUDED)', vx - 46, vy)
        ctx.restore()
      }

      // Draw wall-hugging room polygons (or rectangles for manual boxes)
      for (const r of activeFloor.rooms) {
        const isSel = r.id === selectedRoomId
        const st = SOURCE_STYLE[r.source] ?? SOURCE_STYLE.ocr_auto
        ctx.fillStyle = isSel ? 'rgba(15, 76, 129, 0.34)' : st.fill
        ctx.strokeStyle = isSel ? '#0f4c81' : st.stroke
        ctx.lineWidth = isSel ? 3 : 2

        const poly0 = r.polygonPx?.[0]
        if (r.polygonPx && poly0 && r.polygonPx.length >= 3) {
          ctx.beginPath()
          ctx.moveTo(poly0[0] * sx, poly0[1] * sy)
          for (let i = 1; i < r.polygonPx.length; i++) {
            const rp = r.polygonPx[i]
            if (rp) ctx.lineTo(rp[0] * sx, rp[1] * sy)
          }
          ctx.closePath()
          ctx.fill()
          ctx.stroke()
        } else {
          const x = Math.min(r.x0Px, r.x1Px) * sx
          const y = Math.min(r.y0Px, r.y1Px) * sy
          const rw = Math.abs(r.x1Px - r.x0Px) * sx
          const rh = Math.abs(r.y1Px - r.y0Px) * sy
          ctx.fillRect(x, y, rw, rh)
          ctx.strokeRect(x, y, rw, rh)
        }

        const cx = ((r.x0Px + r.x1Px) * 0.5) * sx
        const cy = ((r.y0Px + r.y1Px) * 0.5) * sy
        const areaNum = computeRoomAreaM2(r, activeFloor.mmPerPx)
        const areaTxt = areaNum !== null ? ` (${areaNum.toFixed(0)}m²)` : ''
        const fullTxt = `${r.label}${areaTxt}`
        ctx.font = 'bold 11px Inter, sans-serif'
        const tw = ctx.measureText(fullTxt).width
        const tx = Math.max(4, Math.min(cw - tw - 6, cx - tw * 0.5))
        const ty = Math.max(13, Math.min(ch - 6, cy + 4))
        ctx.fillStyle = 'rgba(255, 255, 255, 0.82)'
        ctx.fillRect(tx - 3, ty - 11, tw + 6, 14)
        ctx.fillStyle = '#0f172a'
        ctx.fillText(fullTxt, tx, ty)
      }

      // Draw detected doorways as crisp green markers
      if (activeFloor.doorsPx && activeFloor.doorsPx.length > 0) {
        ctx.fillStyle = '#059669'
        ctx.strokeStyle = '#ffffff'
        ctx.lineWidth = 1.5
        for (const [dx, dy] of activeFloor.doorsPx) {
          ctx.beginPath()
          ctx.arc(dx * sx, dy * sy, 3.5, 0, Math.PI * 2)
          ctx.fill()
          ctx.stroke()
        }
      }

      if (dragStart && dragCur) {
        const x = Math.min(dragStart.x, dragCur.x) * sx
        const y = Math.min(dragStart.y, dragCur.y) * sy
        const rw = Math.abs(dragCur.x - dragStart.x) * sx
        const rh = Math.abs(dragCur.y - dragStart.y) * sy
        ctx.fillStyle = 'rgba(245, 158, 11, 0.22)'
        ctx.strokeStyle = '#d97706'
        ctx.lineWidth = 2
        ctx.fillRect(x, y, rw, rh)
        ctx.strokeRect(x, y, rw, rh)
      }

      if (activeFloor.dbPx) {
        const dx = activeFloor.dbPx.x * sx
        const dy = activeFloor.dbPx.y * sy
        ctx.fillStyle = '#dc2626'
        ctx.fillRect(dx - 9, dy - 9, 18, 18)
        ctx.fillStyle = '#ffffff'
        ctx.font = 'bold 10px Inter, sans-serif'
        ctx.fillText('DB', dx - 7, dy + 3)
      }
    }

    if (overlayRafRef.current !== null) {
      window.cancelAnimationFrame(overlayRafRef.current)
    }
    overlayRafRef.current = window.requestAnimationFrame(drawOverlay)
    return () => {
      if (overlayRafRef.current !== null) {
        window.cancelAnimationFrame(overlayRafRef.current)
        overlayRafRef.current = null
      }
    }
  }, [open, imgDims, canvasW, canvasH, activeFloor, selectedRoomId, calPt1, dragStart, dragCur, isEl])

  if (!open) return null

  const getImgCoords = (e: React.MouseEvent<HTMLCanvasElement>) => {
    let rect = canvasRectRef.current
    if (!rect || rect.width === 0 || rect.height === 0) {
      rect = e.currentTarget.getBoundingClientRect()
      if (rect.width > 0 && rect.height > 0) {
        canvasRectRef.current = rect
      }
    }
    const refW = activeFloor.imageWidthPx || imgDims.w || 1800
    const refH = activeFloor.imageHeightPx || imgDims.h || 1200
    return {
      x: Math.max(0, Math.min(refW, ((e.clientX - rect.left) / Math.max(rect.width, 1)) * refW)),
      y: Math.max(0, Math.min(refH, ((e.clientY - rect.top) / Math.max(rect.height, 1)) * refH)),
    }
  }

  const applyPresetScale = (ratio: number) => {
    const wPx = activeFloor.imageWidthPx || imgDims.w || 1800
    const paperWidthMm = (activeFloor.widthPt / 72.0) * 25.4
    const mmPerPx = Number(((paperWidthMm * ratio) / wPx).toFixed(3))
    onUpdateFloor(activePageNo, (fl) => ({ ...fl, mmPerPx, calLine: null }))
    setMode('room')
    setStatusMsg(
      isEl
        ? `Εφαρμόστηκε κλίμακα 1:${ratio} (${mmPerPx.toFixed(1)} mm/px).`
        : `Applied 1:${ratio} scale (${mmPerPx.toFixed(1)} mm/px).`,
    )
  }

  const handleCanvasDown = (e: React.MouseEvent<HTMLCanvasElement>) => {
    if (imgDims.w === 0) return
    if ((e.button === 1 || (e.button === 0 && mode === 'pan')) && wrapRef.current) {
      e.preventDefault()
      panOriginRef.current = {
        x: e.clientX,
        y: e.clientY,
        sl: wrapRef.current.scrollLeft,
        st: wrapRef.current.scrollTop,
      }
      return
    }
    const pt = getImgCoords(e)
    if (mode === 'select') {
      const hit = activeFloor.rooms.find((r) => {
        if (r.polygonPx && r.polygonPx.length >= 3) {
          return pointInPolygon(pt.x, pt.y, r.polygonPx)
        }
        return (
          pt.x >= Math.min(r.x0Px, r.x1Px) &&
          pt.x <= Math.max(r.x0Px, r.x1Px) &&
          pt.y >= Math.min(r.y0Px, r.y1Px) &&
          pt.y <= Math.max(r.y0Px, r.y1Px)
        )
      })
      setSelectedRoomId(hit ? hit.id : null)
      if (hit) {
        setRoomType(hit.roomType)
        setRoomLabel(hit.label)
      }
      return
    }
    if (mode === 'calibrate') {
      if (!calPt1) {
        setCalPt1(pt)
        setStatusMsg(
          isEl
            ? 'Κάντε κλικ στο 2ο άκρο της γνωστής διάστασης.'
            : 'Click second endpoint of known dimension line.',
        )
      } else {
        const pxDist = Math.hypot(pt.x - calPt1.x, pt.y - calPt1.y)
        const meters = Number.parseFloat(knownMeters) || 10
        if (pxDist > 8) {
          const mmPerPx = Number(((meters * 1000) / pxDist).toFixed(3))
          onUpdateFloor(activePageNo, (fl) => ({
            ...fl,
            mmPerPx,
            calLine: { x1: calPt1.x, y1: calPt1.y, x2: pt.x, y2: pt.y, meters },
          }))
          setMode('room')
          setStatusMsg(
            isEl
              ? `Βαθμονομήθηκε: ${meters} m = ${Math.round(pxDist)} px (${mmPerPx} mm/px).`
              : `Calibrated: ${meters} m = ${Math.round(pxDist)} px (${mmPerPx} mm/px).`,
          )
        }
        setCalPt1(null)
      }
      return
    }
    if (mode === 'db') {
      onUpdateFloor(activePageNo, (fl) => ({ ...fl, dbPx: pt }))
      setStatusMsg(
        isEl
          ? `Τοποθετήθηκε ο πίνακας DB του ορόφου ${activeFloor.floor}.`
          : `Placed ${activeFloor.floor} DB anchor.`,
      )
      return
    }
    // Room drawing mode (auto-apply 1:100 if user draws before calibrating)
    if (!activeFloor.mmPerPx) {
      applyPresetScale(100)
    }
    setDragStart(pt)
    setDragCur(pt)
  }

  const handleCanvasMove = (e: React.MouseEvent<HTMLCanvasElement>) => {
    if (panOriginRef.current && wrapRef.current) {
      wrapRef.current.scrollLeft = panOriginRef.current.sl - (e.clientX - panOriginRef.current.x)
      wrapRef.current.scrollTop = panOriginRef.current.st - (e.clientY - panOriginRef.current.y)
      return
    }
    if (!dragStart) return
    pendingDragPtRef.current = getImgCoords(e)
    if (dragMoveRafRef.current === null) {
      dragMoveRafRef.current = window.requestAnimationFrame(() => {
        dragMoveRafRef.current = null
        if (pendingDragPtRef.current) {
          setDragCur(pendingDragPtRef.current)
        }
      })
    }
  }

  const handleCanvasUp = () => {
    if (panOriginRef.current) {
      panOriginRef.current = null
      return
    }
    if (dragMoveRafRef.current !== null) {
      window.cancelAnimationFrame(dragMoveRafRef.current)
      dragMoveRafRef.current = null
    }
    const endPt = pendingDragPtRef.current ?? dragCur
    pendingDragPtRef.current = null
    if (!dragStart || !endPt) return
    const rw = Math.abs(endPt.x - dragStart.x)
    const rh = Math.abs(endPt.y - dragStart.y)
    if (rw >= 14 && rh >= 14) {
      const opt = ROOM_OPTIONS.find((o) => o.value === roomType)
      const label =
        roomLabel.trim() || (opt ? (isEl ? opt.labelEl : opt.labelEn) : formatRoomType(roomType, isEl))
      const newRoom: TracedRoomBox = {
        id: `man_${Date.now()}_${Math.round(dragStart.x)}`,
        label,
        roomType,
        x0Px: Math.min(dragStart.x, endPt.x),
        y0Px: Math.min(dragStart.y, endPt.y),
        x1Px: Math.max(dragStart.x, endPt.x),
        y1Px: Math.max(dragStart.y, endPt.y),
        source: 'manual',
      }
      setRoomUndoStack((prev) => [...prev.slice(-19), activeFloor.rooms])
      onUpdateFloor(activePageNo, (fl) => ({ ...fl, rooms: [...fl.rooms, newRoom] }))
      setSelectedRoomId(newRoom.id)
      setRoomLabel('')
    }
    setDragStart(null)
    setDragCur(null)
  }

  const handleUndoRooms = () => {
    const prevRooms = roomUndoStack[roomUndoStack.length - 1]
    if (!prevRooms) return
    setRoomUndoStack((st) => st.slice(0, -1))
    onUpdateFloor(activePageNo, (fl) => ({ ...fl, rooms: prevRooms }))
  }

  const handleRerunPageOcr = async () => {
    setIsDetectingPage(true)
    setStatusMsg(
      isEl
        ? `Εκτέλεση τμηματοποίησης τοίχων & OCR (ΕΛ+EN) στη Σελίδα ${activePageNo}...`
        : `Running wall segmentation & EN+EL OCR on Page ${activePageNo}...`,
    )
    try {
      const res = await pdfAutoDetectApi(file, session, [activePageNo])
      const det = res.detected_floors.find((f) => f.page_no === activePageNo)
      if (det) {
        onUpdateFloor(activePageNo, (fl) => ({
          ...fl,
          imageWidthPx: det.image_width_px,
          imageHeightPx: det.image_height_px,
          mmPerPx: det.mm_per_px,
          dbPx: det.db_px ? { x: det.db_px[0], y: det.db_px[1] } : fl.dbPx,
          doorsPx: det.doors_px ?? [],
          voidPolygonsPx: det.void_polygons_px ?? [],
          crossCheck: det.cross_check ?? null,
          rooms: det.rooms.map((r, idx) => ({
            id: `ocr_${det.page_no}_${idx}_${Math.round(r.x0_px)}`,
            label: r.label,
            roomType: r.room_type,
            x0Px: r.x0_px,
            y0Px: r.y0_px,
            x1Px: r.x1_px,
            y1Px: r.y1_px,
            polygonPx: r.polygon_px && r.polygon_px.length >= 3 ? r.polygon_px : undefined,
            areaM2: r.area_m2,
            source: r.source ?? 'ocr_auto',
            confidence: r.confidence,
          })),
        }))
        const cov = det.cross_check
          ? ` (${det.cross_check.footprint_coverage_pct.toFixed(0)}% ${isEl ? 'κάλυψη' : 'coverage'})`
          : ''
        setStatusMsg(
          isEl
            ? `Εντοπίστηκαν ${det.rooms.length} χώροι στη Σελίδα ${activePageNo}${cov}.`
            : `Detected ${det.rooms.length} wall-aligned room(s) on Page ${activePageNo}${cov}.`,
        )
      } else {
        setStatusMsg(
          isEl
            ? 'Δεν εντοπίστηκαν ετικέτες χώρων στη σελίδα — σχεδιάστε τους χώρους χειροκίνητα.'
            : 'No text labels matched on this page — trace rooms manually.',
        )
      }
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : isEl ? 'Αποτυχία OCR' : 'OCR failed')
    } finally {
      setIsDetectingPage(false)
    }
  }

  const handleSolveClick = async (autoSolve: boolean) => {
    if (countTracedRooms(floors) === 0) {
      setStatusMsg(dict.bpNeedRoom)
      return
    }
    setIsExporting(true)
    try {
      await onExportAndSolve(autoSolve)
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : isEl ? 'Αποτυχία εξαγωγής' : 'Export failed')
    } finally {
      setIsExporting(false)
    }
  }

  const totalRoomsAllFloors = countTracedRooms(floors)
  const cc = activeFloor.crossCheck
  const hdrStatus = crossCheckStatus ?? cc?.status
  const hdrBadgeCls =
    hdrStatus === 'pass' ? 'b-pass' : hdrStatus === 'incomplete' ? 'b-fail' : 'b-warn'
  const hdrBadgeLbl =
    hdrStatus === 'pass'
      ? dict.ccBadgePass
      : hdrStatus === 'incomplete'
        ? dict.ccBadgeIncomplete
        : dict.ccBadgeReview

  return (
    <div
      id="pdfTracerModal"
      className="modal-backdrop"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
    >
      <div
        className="fs-modal"
        role="dialog"
        aria-modal="true"
        aria-label={dict.bpModalTitle}
      >
        <div className="fs-hdr">
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
            <strong style={{ fontSize: '13.5px' }}>{dict.bpModalTitle}</strong>
            <span
              id="tracerScaleBadge"
              className={`badge ${activeFloor.mmPerPx ? 'b-pass' : 'b-warn'}`}
            >
              {activeFloor.mmPerPx
                ? `${dict.bpScaleOk} (${activeFloor.mmPerPx.toFixed(1)} mm/px)`
                : dict.bpScaleMissing}
            </span>
            {hdrStatus && (
              <span id="tracerCrossCheckBadge" className={`badge ${hdrBadgeCls}`}>
                {hdrBadgeLbl}
                {overallCoveragePct !== undefined
                  ? ` · ${overallCoveragePct.toFixed(0)}% ${dict.ccCoverage}`
                  : cc
                    ? ` · ${cc.footprint_coverage_pct.toFixed(0)}% ${dict.ccCoverage}`
                    : ''}
              </span>
            )}
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: '5px', flexWrap: 'wrap' }}>
            <button
              type="button"
              className={`btn btn-xs ${mode === 'select' ? 'btn-active' : 'btn-secondary'}`}
              onClick={() => setMode('select')}
            >
              {dict.bpModeSelect}
            </button>
            <button
              id="btnModePan"
              type="button"
              className={`btn btn-xs ${mode === 'pan' ? 'btn-active' : 'btn-secondary'}`}
              title={isEl ? 'Μετακίνηση κάτοψης (ή μεσαίο κλικ)' : 'Pan blueprint (or middle-click drag)'}
              onClick={() => setMode('pan')}
            >
              {isEl ? 'Χέρι' : 'Pan'}
            </button>
            <button
              id="btnModeCal"
              type="button"
              className={`btn btn-xs ${mode === 'calibrate' ? 'btn-active' : 'btn-secondary'}`}
              onClick={() => {
                setCalPt1(null)
                setMode('calibrate')
              }}
            >
              {dict.bpModeCalibrate}
            </button>
            <button
              id="btnModeRoom"
              type="button"
              className={`btn btn-xs ${mode === 'room' ? 'btn-active' : 'btn-secondary'}`}
              onClick={() => setMode('room')}
            >
              {dict.bpModeRoom}
            </button>
            <button
              id="btnModeDb"
              type="button"
              className={`btn btn-xs ${mode === 'db' ? 'btn-active' : 'btn-secondary'}`}
              onClick={() => setMode('db')}
            >
              {dict.bpModeDb}
            </button>
            {roomUndoStack.length > 0 && (
              <button
                id="btnBlueprintUndo"
                type="button"
                className="btn btn-secondary btn-xs"
                title={isEl ? 'Αναίρεση τελευταίας αλλαγής δωματίων' : 'Undo last room edit'}
                onClick={handleUndoRooms}
              >
                ↶ {isEl ? 'Αναίρ.' : 'Undo'}
              </button>
            )}
            <button
              type="button"
              className="btn btn-secondary btn-xs"
              title={isEl ? 'Σμίκρυνση (ή κύλιση τροχού κάτω)' : 'Zoom Out (or scroll wheel down)'}
              onClick={() => {
                if (wrapRef.current && canvasRef.current) {
                  pendingZoomAnchorRef.current = captureViewportCenterAnchor(
                    wrapRef.current,
                    canvasRef.current,
                  )
                }
                setZoom((z) => Math.max(0.25, Number((z - 0.15).toFixed(2))))
              }}
            >
              −
            </button>
            <span
              className="mono"
              style={{ fontSize: '11.5px', minWidth: '38px', textAlign: 'center' }}
              title={
                isEl
                  ? 'Κύλιση τροχού πάνω στο σχέδιο για ζουμ (25%–400%)'
                  : 'Scroll wheel on blueprint to zoom (25%–400%)'
              }
            >
              {Math.round(zoom * 100)}%
            </span>
            <button
              type="button"
              className="btn btn-secondary btn-xs"
              title={isEl ? 'Μεγέθυνση (ή κύλιση τροχού πάνω)' : 'Zoom In (or scroll wheel up)'}
              onClick={() => {
                if (wrapRef.current && canvasRef.current) {
                  pendingZoomAnchorRef.current = captureViewportCenterAnchor(
                    wrapRef.current,
                    canvasRef.current,
                  )
                }
                setZoom((z) => Math.min(4.0, Number((z + 0.15).toFixed(2))))
              }}
            >
              +
            </button>
            <button type="button" className="btn btn-secondary btn-xs" onClick={onClose}>
              {dict.bpClose}
            </button>
          </div>
        </div>

        <div className="bp-layout">
          <div className="bp-pages">
            <strong style={{ fontSize: '11.5px', color: 'var(--navy-800)' }}>
              {dict.bpPagesHdr}
            </strong>
            {preflight.pages.map((pg) => {
              const fl = floors[pg.page_no]
              const rCnt = fl ? fl.rooms.length : 0
              const flCov = fl?.crossCheck?.footprint_coverage_pct
              const isFloorPlan = pg.suggested_role === 'floor_plan'
              return (
                <button
                  key={pg.page_no}
                  type="button"
                  className={`bp-thumb ${pg.page_no === activePageNo ? 'active' : ''} ${
                    isFloorPlan && pg.page_no !== activePageNo ? 'floor-suggested' : ''
                  }`}
                  onClick={() => {
                    setSelectedRoomId(null)
                    onSelectPage(pg.page_no)
                  }}
                >
                  <img src={pg.thumbnail_data_url} alt={`Page ${pg.page_no}`} />
                  <div className="bp-thumb-meta">
                    <span>
                      P{pg.page_no} {isFloorPlan ? `· ${pg.suggested_floor}` : ''}
                    </span>
                    {rCnt > 0 && (
                      <span className="badge b-pass">
                        {rCnt}
                        {flCov !== undefined ? ` · ${flCov.toFixed(0)}%` : ''}
                      </span>
                    )}
                  </div>
                </button>
              )
            })}
          </div>

          <div ref={wrapRef} className="bp-canvas-wrap">
            <div
              className="bp-canvas-stack"
              style={{ position: 'relative', display: 'inline-block', width: canvasW, height: canvasH }}
            >
              <canvas
                ref={bgCanvasRef}
                aria-hidden="true"
                style={{
                  display: 'block',
                  width: `${canvasW}px`,
                  height: `${canvasH}px`,
                  pointerEvents: 'none',
                }}
              />
              <canvas
                ref={canvasRef}
                id="tracerCanvas"
                data-loaded={canvasW > 0 ? '1' : '0'}
                style={{
                  position: 'absolute',
                  inset: 0,
                  width: `${canvasW}px`,
                  height: `${canvasH}px`,
                }}
                onMouseDown={handleCanvasDown}
                onMouseMove={handleCanvasMove}
                onMouseUp={handleCanvasUp}
              />
            </div>
          </div>

          <div className="bp-side">
            <strong style={{ fontSize: '12px', color: 'var(--navy-800)' }}>
              {dict.bpActiveFloor} — {isEl ? 'Σελ.' : 'P'}
              {activePageNo} ({activeFloor.floor})
            </strong>

            {cc && (
              <div id="floorCrossCheckCard" className={`cc-card cc-${cc.status}`}>
                <div
                  style={{
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                    gap: '4px',
                  }}
                >
                  <strong>
                    {dict.ccCoverage}: {cc.footprint_coverage_pct.toFixed(0)}%
                  </strong>
                  <span className={`badge ${cc.scale_verified ? 'b-pass' : 'b-warn'}`}>
                    {cc.scale_verified ? dict.ccScaleVerified : dict.ccScaleCheck}
                    {cc.scale_deviation_pct !== null ? ` (${cc.scale_deviation_pct.toFixed(1)}%)` : ''}
                  </span>
                </div>
                <div style={{ color: 'var(--slate-700)' }}>
                  {cc.extracted_rooms_m2.toFixed(0)} m² / {cc.source_footprint_m2.toFixed(0)} m² ·{' '}
                  {cc.ocr_confirmed_count} OCR + {cc.wall_inferred_count}{' '}
                  {isEl ? 'Τοίχοι' : 'Wall'} · {cc.doors_detected_count} {dict.ccDoorsDetected}
                  {cc.voids_excluded_count > 0
                    ? ` · ${cc.voids_excluded_count} ${dict.ccVoidsExcluded} (${cc.voids_excluded_m2.toFixed(0)} m²)`
                    : ''}
                </div>
                {(detectedFeatures?.length || cc.detected_features.length) > 0 && (
                  <div style={{ color: 'var(--navy-800)', fontWeight: 600 }}>
                    {dict.ccFeaturesDetected}:{' '}
                    {(detectedFeatures && detectedFeatures.length > 0
                      ? detectedFeatures
                      : cc.detected_features
                    ).join(', ')}
                  </div>
                )}
                <div className="cc-legend">
                  <span>
                    <span className="cc-dot" style={{ background: '#059669' }} />
                    {isEl ? 'Τοίχος OCR' : 'OCR Wall'}
                  </span>
                  <span>
                    <span className="cc-dot" style={{ background: '#1d4ed8' }} />
                    {isEl ? 'Ενιαίος Χώρος' : 'Open-Plan'}
                  </span>
                  <span>
                    <span className="cc-dot" style={{ background: '#d97706' }} />
                    {isEl ? 'Από Τοίχους' : 'Wall-Inferred'}
                  </span>
                  <span>
                    <span className="cc-dot" style={{ background: '#7c3aed' }} />
                    {isEl ? 'Ημιυπαίθριος' : 'Semi-Open'}
                  </span>
                </div>
              </div>
            )}

            <label className="field-label" htmlFor="tracerFloorLbl">
              {dict.bpFloorLbl}
            </label>
            <div className="row2">
              <input
                id="tracerFloorLbl"
                className="input"
                value={activeFloor.floor}
                onChange={(e) =>
                  onUpdateFloor(activePageNo, (fl) => ({
                    ...fl,
                    floor: e.target.value.toUpperCase(),
                  }))
                }
              />
              <input
                id="tracerSubmainM"
                className="input"
                type="number"
                min={1}
                max={150}
                value={activeFloor.submainM}
                title={isEl ? 'Μήκος παροχής υποπίνακα (m)' : 'Sub-main length (m)'}
                onChange={(e) =>
                  onUpdateFloor(activePageNo, (fl) => ({
                    ...fl,
                    submainM: Number.parseFloat(e.target.value) || 10,
                  }))
                }
              />
            </div>

            <label className="field-label" htmlFor="tracerKnownM">
              {dict.bpKnownM}
            </label>
            <div style={{ display: 'flex', gap: '4px' }}>
              <input
                id="tracerKnownM"
                className="input"
                type="number"
                step="0.05"
                min="0.5"
                value={knownMeters}
                onChange={(e) => setKnownMeters(e.target.value)}
              />
              <button
                type="button"
                className="btn btn-secondary btn-xs"
                onClick={() => applyPresetScale(50)}
              >
                1:50
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-xs"
                onClick={() => applyPresetScale(100)}
              >
                1:100
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-xs"
                onClick={() => applyPresetScale(200)}
              >
                1:200
              </button>
            </div>

            <label className="field-label" htmlFor="tracerRoomType">
              {dict.bpRoomType}
            </label>
            <select
              id="tracerRoomType"
              className="select"
              value={roomType}
              onChange={(e) => {
                const nextType = e.target.value as RoomType
                setRoomType(nextType)
                if (selectedRoomId) {
                  onUpdateFloor(activePageNo, (fl) => ({
                    ...fl,
                    rooms: fl.rooms.map((r) =>
                      r.id === selectedRoomId ? { ...r, roomType: nextType } : r,
                    ),
                  }))
                }
              }}
            >
              {ROOM_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>
                  {isEl ? o.labelEl : o.labelEn}
                </option>
              ))}
            </select>

            <label className="field-label" htmlFor="tracerRoomLabel">
              {dict.bpRoomLabel}
            </label>
            <input
              id="tracerRoomLabel"
              className="input"
              placeholder={isEl ? 'π.χ. ΣΑΛΟΝΙ / ΚΟΥΖΙΝΑ' : 'e.g., Living Room / Kitchen'}
              value={roomLabel}
              onChange={(e) => {
                const nextLabel = e.target.value
                setRoomLabel(nextLabel)
                if (selectedRoomId && nextLabel.trim()) {
                  onUpdateFloor(activePageNo, (fl) => ({
                    ...fl,
                    rooms: fl.rooms.map((r) =>
                      r.id === selectedRoomId ? { ...r, label: nextLabel } : r,
                    ),
                  }))
                }
              }}
            />

            {ocrAvailable && (
              <button
                type="button"
                className="btn btn-secondary btn-xs"
                disabled={isDetectingPage}
                onClick={handleRerunPageOcr}
              >
                {isDetectingPage ? '...' : dict.bpRerunOcr}
              </button>
            )}

            {statusMsg && (
              <div id="tracerStatus" style={{ fontSize: '11px', color: 'var(--navy-800)' }}>
                {statusMsg}
              </div>
            )}

            <strong style={{ fontSize: '11.5px', color: 'var(--navy-800)' }}>
              {isEl
                ? `Χώροι στη Σελ.${activePageNo}: ${activeFloor.rooms.length} (Σύνολο: ${totalRoomsAllFloors})`
                : `Rooms on P${activePageNo}: ${activeFloor.rooms.length} (All floors: ${totalRoomsAllFloors})`}
            </strong>
            <div className="bp-room-list">
              {activeFloor.rooms.map((r) => {
                const areaNum = computeRoomAreaM2(r, activeFloor.mmPerPx)
                const area = areaNum !== null ? `${areaNum.toFixed(1)} m²` : ''
                const st = SOURCE_STYLE[r.source] ?? SOURCE_STYLE.ocr_auto
                return (
                  <div
                    key={r.id}
                    className={`bp-room-item ${r.id === selectedRoomId ? 'selected' : ''}`}
                    onClick={() => {
                      setSelectedRoomId(r.id)
                      setRoomType(r.roomType)
                      setRoomLabel(r.label)
                    }}
                  >
                    <span>
                      <strong>{r.label}</strong> · {formatRoomType(r.roomType, isEl)} {area}
                      <span className={`badge ${st.badgeCls}`} style={{ marginLeft: '4px' }}>
                        {st.badge}
                      </span>
                    </span>
                    <button
                      type="button"
                      className="btn btn-secondary btn-xs"
                      aria-label={isEl ? `Αφαίρεση ${r.label}` : `Remove ${r.label}`}
                      onClick={(e) => {
                        e.stopPropagation()
                        onUpdateFloor(activePageNo, (fl) => ({
                          ...fl,
                          rooms: fl.rooms.filter((x) => x.id !== r.id),
                        }))
                        if (selectedRoomId === r.id) setSelectedRoomId(null)
                      }}
                    >
                      ×
                    </button>
                  </div>
                )
              })}
            </div>

            <div style={{ display: 'flex', flexDirection: 'column', gap: '6px', marginTop: 'auto' }}>
              <button
                id="btnTracerSolve"
                type="button"
                className="btn btn-primary"
                disabled={isExporting || totalRoomsAllFloors === 0}
                onClick={() => handleSolveClick(true)}
              >
                {isExporting ? dict.solvingBtn : `${dict.bpSolveNow} (${totalRoomsAllFloors})`}
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-xs"
                disabled={isExporting || totalRoomsAllFloors === 0}
                onClick={() => handleSolveClick(false)}
              >
                {dict.bpDownloadDxf}
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-xs"
                onClick={() =>
                  onUpdateFloor(activePageNo, (fl) => ({
                    ...fl,
                    rooms: [],
                    doorsPx: [],
                    voidPolygonsPx: [],
                    crossCheck: null,
                    dbPx: null,
                  }))
                }
              >
                {dict.bpClearFloor}
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
