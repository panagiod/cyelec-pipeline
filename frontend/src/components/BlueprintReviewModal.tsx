import { useEffect, useMemo, useRef, useState } from 'react'
import { pdfAutoDetectApi, pdfPageImageApi } from '../api/client'
import type { I18nDict } from '../i18n'
import { countTracedRooms } from '../state/inputPipeline'
import type {
  AuthSession,
  PdfPreflightResult,
  RoomType,
  TracedFloorState,
  TracedRoomBox,
} from '../types/cyelec'

type ToolMode = 'select' | 'calibrate' | 'room' | 'db'

const ROOM_OPTIONS: Array<{ value: RoomType; label: string }> = [
  { value: 'living_room', label: 'Living / Family Room (Σαλόνι)' },
  { value: 'kitchen', label: 'Kitchen / Dining (Κουζίνα)' },
  { value: 'kitchen_living', label: 'Open Kitchen-Living (Ενιαίος)' },
  { value: 'master_bedroom', label: 'Master Bedroom (Κύριο Υπν.)' },
  { value: 'bedroom', label: 'Bedroom / Study (Υπνοδωμάτιο)' },
  { value: 'bathroom', label: 'Bathroom (Μπάνιο)' },
  { value: 'ensuite', label: 'En-Suite Bath (Μπάνιο En-Suite)' },
  { value: 'wc', label: 'Guest WC' },
  { value: 'corridor', label: 'Corridor / Foyer (Διάδρομος)' },
  { value: 'utility', label: 'Utility / Laundry (Πλυσταριό)' },
  { value: 'veranda', label: 'Veranda / Terrace / BBQ (Βεράντα)' },
  { value: 'storage', label: 'Storage / Cellar / Garage (Αποθήκη)' },
  { value: 'plant_room', label: 'Plant / Pool Mech Room (Μηχανοστάσιο)' },
  { value: 'lift_shaft', label: 'Lift Shaft (Ανελκυστήρας)' },
  { value: 'stairwell', label: 'Stairwell (Κλιμακοστάσιο)' },
  { value: 'open_office', label: 'Commercial Office (Γραφείο)' },
]

interface BlueprintReviewModalProps {
  open: boolean
  dict: I18nDict
  file: File
  preflight: PdfPreflightResult
  floors: Record<number, TracedFloorState>
  activePageNo: number
  session: AuthSession
  ocrAvailable: boolean
  onClose: () => void
  onSelectPage: (pageNo: number) => void
  onUpdateFloor: (pageNo: number, updater: (fl: TracedFloorState) => TracedFloorState) => void
  onExportAndSolve: (autoSolve: boolean) => Promise<void>
}

export function BlueprintReviewModal({
  open,
  dict,
  file,
  preflight,
  floors,
  activePageNo,
  session,
  ocrAvailable,
  onClose,
  onSelectPage,
  onUpdateFloor,
  onExportAndSolve,
}: BlueprintReviewModalProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const wrapRef = useRef<HTMLDivElement | null>(null)
  const imgRef = useRef<HTMLImageElement | null>(null)
  const pageImageCache = useRef<Map<number, { url: string; w: number; h: number }>>(new Map())

  const [mode, setMode] = useState<ToolMode>('room')
  const [zoom, setZoom] = useState<number>(0.65)
  const [imgDims, setImgDims] = useState<{ w: number; h: number }>({ w: 0, h: 0 })
  const [knownMeters, setKnownMeters] = useState<string>('10.00')
  const [roomType, setRoomType] = useState<RoomType>('living_room')
  const [roomLabel, setRoomLabel] = useState<string>('')
  const [selectedRoomId, setSelectedRoomId] = useState<string | null>(null)
  const [calPt1, setCalPt1] = useState<{ x: number; y: number } | null>(null)
  const [dragStart, setDragStart] = useState<{ x: number; y: number } | null>(null)
  const [dragCur, setDragCur] = useState<{ x: number; y: number } | null>(null)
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

    setStatusMsg(`Loading Page ${activePageNo}...`)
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
          setStatusMsg(err instanceof Error ? err.message : 'Failed to load page image')
        }
      })

    return () => {
      cancelled = true
      ac.abort()
    }
  }, [open, activePageNo, file, session])

  // Redraw canvas whenever image, zoom, activeFloor, drag, or selection changes
  useEffect(() => {
    const cv = canvasRef.current
    const img = imgRef.current
    if (!open || !cv || !img || imgDims.w === 0) return

    const cw = Math.max(300, Math.round(imgDims.w * zoom))
    const ch = Math.max(200, Math.round(imgDims.h * zoom))
    cv.width = cw
    cv.height = ch
    const ctx = cv.getContext('2d')
    if (!ctx) return

    ctx.clearRect(0, 0, cw, ch)
    ctx.drawImage(img, 0, 0, cw, ch)

    if (activeFloor.calLine) {
      const c = activeFloor.calLine
      ctx.strokeStyle = '#dc2626'
      ctx.lineWidth = 2.5
      ctx.beginPath()
      ctx.moveTo(c.x1 * zoom, c.y1 * zoom)
      ctx.lineTo(c.x2 * zoom, c.y2 * zoom)
      ctx.stroke()
    }

    if (calPt1) {
      ctx.fillStyle = '#dc2626'
      ctx.beginPath()
      ctx.arc(calPt1.x * zoom, calPt1.y * zoom, 5, 0, Math.PI * 2)
      ctx.fill()
    }

    for (const r of activeFloor.rooms) {
      const x = Math.min(r.x0Px, r.x1Px) * zoom
      const y = Math.min(r.y0Px, r.y1Px) * zoom
      const rw = Math.abs(r.x1Px - r.x0Px) * zoom
      const rh = Math.abs(r.y1Px - r.y0Px) * zoom
      const isSel = r.id === selectedRoomId
      const isOcr = r.source === 'ocr_auto'
      ctx.fillStyle = isSel
        ? 'rgba(15, 76, 129, 0.30)'
        : isOcr
          ? 'rgba(16, 185, 129, 0.18)'
          : 'rgba(37, 99, 235, 0.20)'
      ctx.strokeStyle = isSel ? '#0f4c81' : isOcr ? '#059669' : '#1d4ed8'
      ctx.lineWidth = isSel ? 3 : 2
      ctx.fillRect(x, y, rw, rh)
      ctx.strokeRect(x, y, rw, rh)

      const mm = activeFloor.mmPerPx
      const areaTxt = mm
        ? ` (${(((Math.abs(r.x1Px - r.x0Px) * mm) / 1000) * ((Math.abs(r.y1Px - r.y0Px) * mm) / 1000)).toFixed(1)} m²)`
        : ''
      ctx.fillStyle = '#0f172a'
      ctx.font = 'bold 12px Inter, sans-serif'
      ctx.fillText(`${r.label}${areaTxt}`, x + 5, y + 16)
    }

    if (dragStart && dragCur) {
      const x = Math.min(dragStart.x, dragCur.x) * zoom
      const y = Math.min(dragStart.y, dragCur.y) * zoom
      const rw = Math.abs(dragCur.x - dragStart.x) * zoom
      const rh = Math.abs(dragCur.y - dragStart.y) * zoom
      ctx.fillStyle = 'rgba(245, 158, 11, 0.22)'
      ctx.strokeStyle = '#d97706'
      ctx.lineWidth = 2
      ctx.fillRect(x, y, rw, rh)
      ctx.strokeRect(x, y, rw, rh)
    }

    if (activeFloor.dbPx) {
      const dx = activeFloor.dbPx.x * zoom
      const dy = activeFloor.dbPx.y * zoom
      ctx.fillStyle = '#dc2626'
      ctx.fillRect(dx - 9, dy - 9, 18, 18)
      ctx.fillStyle = '#ffffff'
      ctx.font = 'bold 10px Inter, sans-serif'
      ctx.fillText('DB', dx - 7, dy + 3)
    }
  }, [open, imgDims, zoom, activeFloor, selectedRoomId, calPt1, dragStart, dragCur])

  if (!open) return null

  const getImgCoords = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const rect = e.currentTarget.getBoundingClientRect()
    return {
      x: Math.max(0, Math.min(imgDims.w, (e.clientX - rect.left) / zoom)),
      y: Math.max(0, Math.min(imgDims.h, (e.clientY - rect.top) / zoom)),
    }
  }

  const applyPresetScale = (ratio: number) => {
    const wPx = imgDims.w || 1800
    const paperWidthMm = (activeFloor.widthPt / 72.0) * 25.4
    const mmPerPx = Number(((paperWidthMm * ratio) / wPx).toFixed(3))
    onUpdateFloor(activePageNo, (fl) => ({ ...fl, mmPerPx, calLine: null }))
    setMode('room')
    setStatusMsg(`Applied 1:${ratio} scale (${mmPerPx.toFixed(1)} mm/px).`)
  }

  const handleCanvasDown = (e: React.MouseEvent<HTMLCanvasElement>) => {
    if (imgDims.w === 0) return
    const pt = getImgCoords(e)
    if (mode === 'select') {
      const hit = activeFloor.rooms.find(
        (r) =>
          pt.x >= Math.min(r.x0Px, r.x1Px) &&
          pt.x <= Math.max(r.x0Px, r.x1Px) &&
          pt.y >= Math.min(r.y0Px, r.y1Px) &&
          pt.y <= Math.max(r.y0Px, r.y1Px),
      )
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
        setStatusMsg('Click second endpoint of known dimension line.')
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
          setStatusMsg(`Calibrated: ${meters} m = ${Math.round(pxDist)} px (${mmPerPx} mm/px).`)
        }
        setCalPt1(null)
      }
      return
    }
    if (mode === 'db') {
      onUpdateFloor(activePageNo, (fl) => ({ ...fl, dbPx: pt }))
      setStatusMsg(`Placed ${activeFloor.floor} DB anchor.`)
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
    if (!dragStart) return
    setDragCur(getImgCoords(e))
  }

  const handleCanvasUp = () => {
    if (!dragStart || !dragCur) return
    const rw = Math.abs(dragCur.x - dragStart.x)
    const rh = Math.abs(dragCur.y - dragStart.y)
    if (rw >= 14 && rh >= 14) {
      const opt = ROOM_OPTIONS.find((o) => o.value === roomType)
      const label = roomLabel.trim() || (opt ? opt.label.split(' (')[0] : roomType)
      const newRoom: TracedRoomBox = {
        id: `man_${Date.now()}_${Math.round(dragStart.x)}`,
        label,
        roomType,
        x0Px: Math.min(dragStart.x, dragCur.x),
        y0Px: Math.min(dragStart.y, dragCur.y),
        x1Px: Math.max(dragStart.x, dragCur.x),
        y1Px: Math.max(dragStart.y, dragCur.y),
        source: 'manual',
      }
      onUpdateFloor(activePageNo, (fl) => ({ ...fl, rooms: [...fl.rooms, newRoom] }))
      setSelectedRoomId(newRoom.id)
      setRoomLabel('')
    }
    setDragStart(null)
    setDragCur(null)
  }

  const handleRerunPageOcr = async () => {
    setIsDetectingPage(true)
    setStatusMsg(`Running EN+EL OCR on Page ${activePageNo}...`)
    try {
      const res = await pdfAutoDetectApi(file, session, [activePageNo])
      const det = res.detected_floors.find((f) => f.page_no === activePageNo)
      if (det) {
        onUpdateFloor(activePageNo, (fl) => ({
          ...fl,
          mmPerPx: det.mm_per_px,
          dbPx: det.db_px ? { x: det.db_px[0], y: det.db_px[1] } : fl.dbPx,
          rooms: det.rooms.map((r, idx) => ({
            id: `ocr_${det.page_no}_${idx}_${Math.round(r.x0_px)}`,
            label: r.label,
            roomType: r.room_type,
            x0Px: r.x0_px,
            y0Px: r.y0_px,
            x1Px: r.x1_px,
            y1Px: r.y1_px,
            source: 'ocr_auto',
            confidence: r.confidence,
          })),
        }))
        setStatusMsg(`OCR detected ${det.rooms.length} room(s) on Page ${activePageNo}.`)
      } else {
        setStatusMsg('No text labels matched on this page — trace rooms manually.')
      }
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : 'OCR failed')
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
      setStatusMsg(err instanceof Error ? err.message : 'Export failed')
    } finally {
      setIsExporting(false)
    }
  }

  const totalRoomsAllFloors = countTracedRooms(floors)

  return (
    <div
      id="pdfTracerModal"
      className="modal-backdrop"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
    >
      <div className="fs-modal">
        <div className="fs-hdr">
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
            <strong style={{ fontSize: '13.5px' }}>{dict.bpModalTitle}</strong>
            <span
              id="tracerScaleBadge"
              className={`badge ${activeFloor.mmPerPx ? 'b-pass' : 'b-warn'}`}
            >
              {activeFloor.mmPerPx
                ? `${dict.bpScaleOk} (${activeFloor.mmPerPx.toFixed(1)} mm/px)`
                : dict.bpScaleMissing}
            </span>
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
            <button
              type="button"
              className="btn btn-secondary btn-xs"
              onClick={() => setZoom((z) => Math.max(0.25, Number((z - 0.15).toFixed(2))))}
            >
              −
            </button>
            <span style={{ fontSize: '11.5px', minWidth: '38px', textAlign: 'center' }}>
              {Math.round(zoom * 100)}%
            </span>
            <button
              type="button"
              className="btn btn-secondary btn-xs"
              onClick={() => setZoom((z) => Math.min(2.0, Number((z + 0.15).toFixed(2))))}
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
                    {rCnt > 0 && <span className="badge b-pass">{rCnt}</span>}
                  </div>
                </button>
              )
            })}
          </div>

          <div ref={wrapRef} className="bp-canvas-wrap">
            <canvas
              ref={canvasRef}
              id="tracerCanvas"
              onMouseDown={handleCanvasDown}
              onMouseMove={handleCanvasMove}
              onMouseUp={handleCanvasUp}
            />
          </div>

          <div className="bp-side">
            <strong style={{ fontSize: '12px', color: 'var(--navy-800)' }}>
              {dict.bpActiveFloor} — P{activePageNo}
            </strong>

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
                title="Sub-main length (m)"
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
                  {o.label}
                </option>
              ))}
            </select>

            <label className="field-label" htmlFor="tracerRoomLabel">
              {dict.bpRoomLabel}
            </label>
            <input
              id="tracerRoomLabel"
              className="input"
              placeholder="e.g., ΣΑΛΟΝΙ / Living Room"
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
              Rooms on P{activePageNo}: {activeFloor.rooms.length} (All floors:{' '}
              {totalRoomsAllFloors})
            </strong>
            <div className="bp-room-list">
              {activeFloor.rooms.map((r) => {
                const mm = activeFloor.mmPerPx
                const area = mm
                  ? `${(((Math.abs(r.x1Px - r.x0Px) * mm) / 1000) * ((Math.abs(r.y1Px - r.y0Px) * mm) / 1000)).toFixed(1)} m²`
                  : ''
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
                      <strong>{r.label}</strong> · {r.roomType} {area}
                      {r.source === 'ocr_auto' && (
                        <span className="badge b-pass" style={{ marginLeft: '4px' }}>
                          OCR
                        </span>
                      )}
                    </span>
                    <button
                      type="button"
                      className="btn btn-secondary btn-xs"
                      aria-label={`Remove ${r.label}`}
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
                  onUpdateFloor(activePageNo, (fl) => ({ ...fl, rooms: [], dbPx: null }))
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
