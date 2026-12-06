import type { AlignMode, DraftingAids, PlacedDeviceModel } from '../types/cyelec'

export interface PointMm {
  xMm: number
  yMm: number
}

export interface WallSegmentMm {
  x1: number
  y1: number
  x2: number
  y2: number
}

export interface ArchTransformMeta {
  minx: number
  maxy: number
  scale: number
  padLeft: number
  padTop: number
}

export type SnapKind = 'none' | 'grid' | 'wall' | 'mid' | 'end' | 'align'

export interface SnapResult {
  xMm: number
  yMm: number
  kind: SnapKind
  label: string
  /** Optional alignment reference coordinates for rendering Revit smart guides */
  guideXMm?: number
  guideYMm?: number
  /** Endpoint/origin used when drawing ortho guide line */
  orthoLocked?: 'h' | 'v'
}

export const GRID_STEP_OPTIONS: ReadonlyArray<50 | 100 | 250 | 500> = [50, 100, 250, 500]

export const DEFAULT_DRAFTING_AIDS: DraftingAids = {
  gridVisible: false,
  snapEnabled: true,
  gridStepMm: 100,
  orthoEnabled: false,
  osnapEnabled: true,
  crosshairEnabled: true,
}

export function applyOrthoConstraint(origin: PointMm, target: PointMm): {
  xMm: number
  yMm: number
  axis: 'h' | 'v'
} {
  const dx = Math.abs(target.xMm - origin.xMm)
  const dy = Math.abs(target.yMm - origin.yMm)
  if (dx >= dy) {
    return { xMm: Math.round(target.xMm), yMm: Math.round(origin.yMm), axis: 'h' }
  }
  return { xMm: Math.round(origin.xMm), yMm: Math.round(target.yMm), axis: 'v' }
}

function projectPointToSegment(
  px: number,
  py: number,
  seg: WallSegmentMm,
): { x: number; y: number; dist: number; t: number } {
  const vx = seg.x2 - seg.x1
  const vy = seg.y2 - seg.y1
  const lenSq = vx * vx + vy * vy
  if (lenSq < 1e-3) {
    return { x: seg.x1, y: seg.y1, dist: Math.hypot(px - seg.x1, py - seg.y1), t: 0 }
  }
  const t = Math.max(0, Math.min(1, ((px - seg.x1) * vx + (py - seg.y1) * vy) / lenSq))
  const x = seg.x1 + t * vx
  const y = seg.y1 + t * vy
  return { x, y, dist: Math.hypot(px - x, py - y), t }
}

/**
 * Parse architectural wall & room polygon edges directly from the rendered floorplan SVG
 * into architectural millimeter segments for zero-latency AutoCAD OSNAP (END / MID / WALL).
 */
export function extractWallSegmentsFromSvg(
  svgEl: SVGSVGElement | null,
  meta: ArchTransformMeta | null,
): WallSegmentMm[] {
  if (!svgEl || !meta || meta.scale <= 0) return []
  const toArch = (sx: number, sy: number): [number, number] => [
    meta.minx + (sx - meta.padLeft) / meta.scale,
    meta.maxy - (sy - meta.padTop) / meta.scale,
  ]
  const seen = new Set<string>()
  const segs: WallSegmentMm[] = []
  const pushSeg = (x1: number, y1: number, x2: number, y2: number) => {
    if (!Number.isFinite(x1) || !Number.isFinite(y1) || !Number.isFinite(x2) || !Number.isFinite(y2)) {
      return
    }
    if (Math.hypot(x2 - x1, y2 - y1) < 120) return
    const rx1 = Math.round(x1 / 10) * 10
    const ry1 = Math.round(y1 / 10) * 10
    const rx2 = Math.round(x2 / 10) * 10
    const ry2 = Math.round(y2 / 10) * 10
    const key =
      rx1 < rx2 || (rx1 === rx2 && ry1 <= ry2)
        ? `${rx1},${ry1}:${rx2},${ry2}`
        : `${rx2},${ry2}:${rx1},${ry1}`
    if (seen.has(key)) return
    seen.add(key)
    segs.push({ x1, y1, x2, y2 })
  }

  // 1. Explicit architectural wall lines
  const wallLines = svgEl.querySelectorAll('line[data-layer="walls"], [data-layer="walls"] line')
  for (const ln of wallLines) {
    if (segs.length >= 600) break
    const sx1 = Number.parseFloat(ln.getAttribute('x1') ?? '')
    const sy1 = Number.parseFloat(ln.getAttribute('y1') ?? '')
    const sx2 = Number.parseFloat(ln.getAttribute('x2') ?? '')
    const sy2 = Number.parseFloat(ln.getAttribute('y2') ?? '')
    const [x1, y1] = toArch(sx1, sy1)
    const [x2, y2] = toArch(sx2, sy2)
    pushSeg(x1, y1, x2, y2)
  }

  // 2. Room boundary polygons (also catches single-line / traced plans cleanly)
  const roomPolys = svgEl.querySelectorAll('polygon.room-poly')
  for (const poly of roomPolys) {
    if (segs.length >= 900) break
    const ptsRaw = (poly.getAttribute('points') ?? '').trim()
    if (!ptsRaw) continue
    const coords = ptsRaw
      .split(/[\s,]+/)
      .map((v) => Number.parseFloat(v))
      .filter((v) => Number.isFinite(v))
    const n = Math.floor(coords.length / 2)
    if (n < 3) continue
    for (let i = 0; i < n; i += 1) {
      const j = (i + 1) % n
      const [x1, y1] = toArch(coords[i * 2], coords[i * 2 + 1])
      const [x2, y2] = toArch(coords[j * 2], coords[j * 2 + 1])
      pushSeg(x1, y1, x2, y2)
    }
  }
  return segs
}

export interface ResolveSnapOptions {
  aids: DraftingAids
  wallSegments: WallSegmentMm[]
  devicePoints?: PointMm[]
  anchorMm?: PointMm | null
  shiftKey?: boolean
  /** World mm snap tolerance (scales slightly with zoom) */
  toleranceMm?: number
}

/**
 * Resolve raw cursor millimeter coordinate through Ortho -> OSNAP (END / MID / WALL / ALIGN) -> Grid Snap.
 */
export function resolveSnappedPoint(raw: PointMm, opts: ResolveSnapOptions): SnapResult {
  const { aids, wallSegments, devicePoints = [], anchorMm = null, shiftKey = false } = opts
  const tol = opts.toleranceMm ?? 220

  let x = raw.xMm
  let y = raw.yMm
  let orthoLocked: 'h' | 'v' | undefined
  const orthoActive = (aids.orthoEnabled || shiftKey) && anchorMm !== null
  if (orthoActive && anchorMm) {
    const locked = applyOrthoConstraint(anchorMm, raw)
    x = locked.xMm
    y = locked.yMm
    orthoLocked = locked.axis
  }

  // Priority 1: AutoCAD OSNAP (Wall Endpoint -> Wall Midpoint -> Wall Edge -> Device Align)
  if (aids.osnapEnabled && wallSegments.length > 0) {
    let bestEnd: { x: number; y: number; dist: number } | null = null
    let bestMid: { x: number; y: number; dist: number } | null = null
    let bestWall: { x: number; y: number; dist: number } | null = null

    const endTol = tol * 0.9
    const midTol = tol * 0.85
    const wallTol = tol * 0.85

    for (const seg of wallSegments) {
      const d1 = Math.hypot(x - seg.x1, y - seg.y1)
      if (d1 <= endTol && (!bestEnd || d1 < bestEnd.dist)) {
        bestEnd = { x: seg.x1, y: seg.y1, dist: d1 }
      }
      const d2 = Math.hypot(x - seg.x2, y - seg.y2)
      if (d2 <= endTol && (!bestEnd || d2 < bestEnd.dist)) {
        bestEnd = { x: seg.x2, y: seg.y2, dist: d2 }
      }
      const mx = (seg.x1 + seg.x2) / 2
      const my = (seg.y1 + seg.y2) / 2
      const dm = Math.hypot(x - mx, y - my)
      if (dm <= midTol && (!bestMid || dm < bestMid.dist)) {
        bestMid = { x: mx, y: my, dist: dm }
      }
      const proj = projectPointToSegment(x, y, seg)
      if (proj.dist <= wallTol && (!bestWall || proj.dist < bestWall.dist)) {
        bestWall = { x: proj.x, y: proj.y, dist: proj.dist }
      }
    }

    if (bestEnd && !orthoLocked) {
      return {
        xMm: Math.round(bestEnd.x),
        yMm: Math.round(bestEnd.y),
        kind: 'end',
        label: 'END',
      }
    }
    if (bestMid && !orthoLocked) {
      return {
        xMm: Math.round(bestMid.x),
        yMm: Math.round(bestMid.y),
        kind: 'mid',
        label: 'MID',
      }
    }
    if (bestWall && !orthoLocked) {
      return {
        xMm: Math.round(bestWall.x),
        yMm: Math.round(bestWall.y),
        kind: 'wall',
        label: 'WALL',
      }
    }
  }

  // Priority 2: Revit-style Smart Device X/Y Alignment Guides
  if (aids.osnapEnabled && devicePoints.length > 0) {
    const alignTol = Math.min(140, tol * 0.65)
    let bestGx: { val: number; dist: number } | null = null
    let bestGy: { val: number; dist: number } | null = null
    for (const dp of devicePoints) {
      const dx = Math.abs(x - dp.xMm)
      const dy = Math.abs(y - dp.yMm)
      if (dx <= alignTol && (!bestGx || dx < bestGx.dist) && orthoLocked !== 'v') {
        bestGx = { val: dp.xMm, dist: dx }
      }
      if (dy <= alignTol && (!bestGy || dy < bestGy.dist) && orthoLocked !== 'h') {
        bestGy = { val: dp.yMm, dist: dy }
      }
    }
    if (bestGx || bestGy) {
      const gx = bestGx ? Math.round(bestGx.val) : aids.snapEnabled ? snapStep(x, aids.gridStepMm) : Math.round(x)
      const gy = bestGy ? Math.round(bestGy.val) : aids.snapEnabled ? snapStep(y, aids.gridStepMm) : Math.round(y)
      return {
        xMm: orthoLocked === 'v' && anchorMm ? Math.round(anchorMm.xMm) : gx,
        yMm: orthoLocked === 'h' && anchorMm ? Math.round(anchorMm.yMm) : gy,
        kind: 'align',
        label: 'ALIGN',
        guideXMm: bestGx ? Math.round(bestGx.val) : undefined,
        guideYMm: bestGy ? Math.round(bestGy.val) : undefined,
        orthoLocked,
      }
    }
  }

  // Priority 3: Metric Grid Snap
  if (aids.snapEnabled && aids.gridStepMm > 0) {
    const sx = orthoLocked === 'v' && anchorMm ? Math.round(anchorMm.xMm) : snapStep(x, aids.gridStepMm)
    const sy = orthoLocked === 'h' && anchorMm ? Math.round(anchorMm.yMm) : snapStep(y, aids.gridStepMm)
    return {
      xMm: sx,
      yMm: sy,
      kind: 'grid',
      label: orthoLocked ? `ORTHO · ${aids.gridStepMm}` : `GRID ${aids.gridStepMm}`,
      orthoLocked,
    }
  }

  return {
    xMm: Math.round(x),
    yMm: Math.round(y),
    kind: 'none',
    label: orthoLocked ? 'ORTHO' : '',
    orthoLocked,
  }
}

function snapStep(value: number, step: number): number {
  return Math.round(value / step) * step
}

/** Generate N evenly spaced points from start to end inclusive (clamped 2..12). */
export function computeLinearArray(start: PointMm, end: PointMm, count: number): PointMm[] {
  const n = Math.max(2, Math.min(12, Math.round(count)))
  const pts: PointMm[] = []
  for (let i = 0; i < n; i += 1) {
    const t = i / (n - 1)
    pts.push({
      xMm: Math.round(start.xMm + (end.xMm - start.xMm) * t),
      yMm: Math.round(start.yMm + (end.yMm - start.yMm) * t),
    })
  }
  return pts
}

/** Generate a symmetrical cols × rows rectangular grid inside [cornerA, cornerB] (clamped 1..6). */
export function computeGridArray(
  cornerA: PointMm,
  cornerB: PointMm,
  cols: number,
  rows: number,
): PointMm[] {
  const c = Math.max(1, Math.min(6, Math.round(cols)))
  const r = Math.max(1, Math.min(6, Math.round(rows)))
  const x0 = Math.min(cornerA.xMm, cornerB.xMm)
  const x1 = Math.max(cornerA.xMm, cornerB.xMm)
  const y0 = Math.min(cornerA.yMm, cornerB.yMm)
  const y1 = Math.max(cornerA.yMm, cornerB.yMm)
  const pts: PointMm[] = []
  for (let ri = 0; ri < r; ri += 1) {
    const ty = r === 1 ? 0.5 : ri / (r - 1)
    for (let ci = 0; ci < c; ci += 1) {
      const tx = c === 1 ? 0.5 : ci / (c - 1)
      pts.push({
        xMm: Math.round(x0 + (x1 - x0) * tx),
        yMm: Math.round(y0 + (y1 - y0) * ty),
      })
    }
  }
  return pts
}

/** Compute per-segment and cumulative millimeter/meter cable route length for polyline measure. */
export function computePolylineLengthMm(points: PointMm[]): {
  totalMm: number
  totalM: number
  segments: Array<{ mm: number; m: number; midX: number; midY: number }>
} {
  const segments: Array<{ mm: number; m: number; midX: number; midY: number }> = []
  let totalMm = 0
  for (let i = 1; i < points.length; i += 1) {
    const a = points[i - 1]
    const b = points[i]
    const segMm = Math.round(Math.hypot(b.xMm - a.xMm, b.yMm - a.yMm))
    totalMm += segMm
    segments.push({
      mm: segMm,
      m: Number((segMm / 1000).toFixed(2)),
      midX: (a.xMm + b.xMm) / 2,
      midY: (a.yMm + b.yMm) / 2,
    })
  }
  return {
    totalMm,
    totalM: Number((totalMm / 1000).toFixed(2)),
    segments,
  }
}

/** Compute effective position of any placed or custom device factoring in unsaved move overrides. */
export function getEffectiveDeviceCoord(
  deviceId: string,
  placedDevices: PlacedDeviceModel[],
  customDevices: Array<{ device_id: string; x_mm: number; y_mm: number }>,
  movedDevicesMm: Record<string, [number, number]>,
): PointMm | null {
  const moved = movedDevicesMm[deviceId]
  if (moved) return { xMm: moved[0], yMm: moved[1] }
  const custom = customDevices.find((d) => d.device_id === deviceId)
  if (custom) return { xMm: custom.x_mm, yMm: custom.y_mm }
  const placed = placedDevices.find((d) => d.device_id === deviceId)
  if (placed) return { xMm: placed.location_mm.x_mm, yMm: placed.location_mm.y_mm }
  return null
}

/** AutoCAD / Revit multi-device alignment & even distribution calculator. */
export function computeAlignedCoords(
  items: Array<{ deviceId: string; xMm: number; yMm: number }>,
  mode: AlignMode,
): Record<string, [number, number]> {
  const out: Record<string, [number, number]> = {}
  if (items.length < 2) return out

  if (mode === 'align_h') {
    const avgY = Math.round(items.reduce((acc, it) => acc + it.yMm, 0) / items.length)
    for (const it of items) out[it.deviceId] = [Math.round(it.xMm), avgY]
    return out
  }
  if (mode === 'align_v') {
    const avgX = Math.round(items.reduce((acc, it) => acc + it.xMm, 0) / items.length)
    for (const it of items) out[it.deviceId] = [avgX, Math.round(it.yMm)]
    return out
  }
  if (mode === 'dist_h' && items.length >= 3) {
    const sorted = [...items].sort((a, b) => a.xMm - b.xMm)
    const x0 = sorted[0].xMm
    const x1 = sorted[sorted.length - 1].xMm
    for (let i = 0; i < sorted.length; i += 1) {
      const nx = Math.round(x0 + ((x1 - x0) * i) / (sorted.length - 1))
      out[sorted[i].deviceId] = [nx, Math.round(sorted[i].yMm)]
    }
    return out
  }
  if (mode === 'dist_v' && items.length >= 3) {
    const sorted = [...items].sort((a, b) => a.yMm - b.yMm)
    const y0 = sorted[0].yMm
    const y1 = sorted[sorted.length - 1].yMm
    for (let i = 0; i < sorted.length; i += 1) {
      const ny = Math.round(y0 + ((y1 - y0) * i) / (sorted.length - 1))
      out[sorted[i].deviceId] = [Math.round(sorted[i].xMm), ny]
    }
    return out
  }
  return out
}

/** Angle in degrees [0..360) from point a to point b in architectural coordinates (Y-up). */
export function computeAngleDeg(a: PointMm, b: PointMm): number {
  const rad = Math.atan2(b.yMm - a.yMm, b.xMm - a.xMm)
  const deg = (rad * 180) / Math.PI
  return Number((((deg % 360) + 360) % 360).toFixed(1))
}

/** Normalize any degree angle into [0, 360) rounded to 0.1°. */
export function normalizeAngleDeg(deg: number): number {
  if (!Number.isFinite(deg)) return 0
  const n = ((deg % 360) + 360) % 360
  const r = Math.round(n * 10) / 10
  return r >= 360 ? 0 : r
}

export interface RoomPolyMm {
  roomId: string
  points: PointMm[]
  cx: number
  cy: number
}

/** Parse room polygons from rendered floorplan SVG into architectural millimeter space. */
export function extractRoomPolygonsFromSvg(
  svgEl: SVGSVGElement | null,
  meta: ArchTransformMeta | null,
): RoomPolyMm[] {
  if (!svgEl || !meta || meta.scale <= 0) return []
  const out: RoomPolyMm[] = []
  const polys = svgEl.querySelectorAll('polygon.room-poly')
  for (const poly of polys) {
    const raw = (poly.getAttribute('points') ?? '').trim()
    if (!raw) continue
    const nums = raw
      .split(/[\s,]+/)
      .map((v) => Number.parseFloat(v))
      .filter((v) => Number.isFinite(v))
    const n = Math.floor(nums.length / 2)
    if (n < 3) continue
    const points: PointMm[] = []
    let sx = 0
    let sy = 0
    for (let i = 0; i < n; i += 1) {
      const xMm = meta.minx + (nums[i * 2] - meta.padLeft) / meta.scale
      const yMm = meta.maxy - (nums[i * 2 + 1] - meta.padTop) / meta.scale
      points.push({ xMm, yMm })
      sx += xMm
      sy += yMm
    }
    out.push({
      roomId: poly.getAttribute('data-room-id') ?? '',
      points,
      cx: sx / n,
      cy: sy / n,
    })
  }
  return out
}

function pointInPolygonMm(px: number, py: number, pts: PointMm[]): boolean {
  let inside = false
  for (let i = 0, j = pts.length - 1; i < pts.length; j = i, i += 1) {
    const xi = pts[i].xMm
    const yi = pts[i].yMm
    const xj = pts[j].xMm
    const yj = pts[j].yMm
    const intersect =
      yi > py !== yj > py && px < ((xj - xi) * (py - yi)) / (yj - yi + 1e-9) + xi
    if (intersect) inside = !inside
  }
  return inside
}

function orientEdgeAngleMm(
  seg: WallSegmentMm,
  poly: RoomPolyMm | null,
  faceInward: boolean,
): number {
  const dx = seg.x2 - seg.x1
  const dy = seg.y2 - seg.y1
  const len = Math.hypot(dx, dy)
  if (len < 1e-3) return 0
  const tx = dx / len
  const ty = dy / len
  // Left normal in Y-up architectural coords (-sin, cos) matches DXF & SVG symbols
  const nx = -ty
  const ny = tx
  const mx = (seg.x1 + seg.x2) * 0.5
  const my = (seg.y1 + seg.y2) * 0.5
  const ang = (Math.atan2(dy, dx) * 180) / Math.PI
  if (poly && poly.points.length >= 3) {
    const probe = Math.min(120, Math.max(25, len * 0.1))
    const inL = pointInPolygonMm(mx + nx * probe, my + ny * probe, poly.points)
    const inR = pointInPolygonMm(mx - nx * probe, my - ny * probe, poly.points)
    if (inL !== inR) {
      const wantL = faceInward ? inL : inR
      return normalizeAngleDeg(wantL ? ang : ang + 180)
    }
    const dot = (poly.cx - mx) * nx + (poly.cy - my) * ny
    const wantL = faceInward ? dot >= 0 : dot <= 0
    return normalizeAngleDeg(wantL ? ang : ang + 180)
  }
  return normalizeAngleDeg(ang)
}

/**
 * Compute smart wall tangent orientation (deg in [0, 360)) at `pt` so the symbol's
 * inward normal (-sin θ, cos θ) points into its host room (or outward away from
 * facade walls when placed outside the building footprint).
 */
export function computeSmartWallAngleMm(
  pt: PointMm,
  wallSegments: WallSegmentMm[],
  roomPolys: RoomPolyMm[],
  fallbackDeg = 0,
): { angleDeg: number; source: 'wall' | 'default' } {
  // 1. Prefer room containing `pt`
  let hostPoly: RoomPolyMm | null = null
  for (const rp of roomPolys) {
    if (pointInPolygonMm(pt.xMm, pt.yMm, rp.points)) {
      hostPoly = rp
      break
    }
  }
  if (hostPoly) {
    let bestD = Infinity
    let bestSeg: WallSegmentMm | null = null
    const pts = hostPoly.points
    for (let i = 0; i < pts.length; i += 1) {
      const a = pts[i]
      const b = pts[(i + 1) % pts.length]
      if (Math.hypot(b.xMm - a.xMm, b.yMm - a.yMm) < 20) continue
      const seg: WallSegmentMm = { x1: a.xMm, y1: a.yMm, x2: b.xMm, y2: b.yMm }
      const d = projectPointToSegment(pt.xMm, pt.yMm, seg).dist
      if (d < bestD) {
        bestD = d
        bestSeg = seg
      }
    }
    if (bestSeg) {
      return { angleDeg: orientEdgeAngleMm(bestSeg, hostPoly, true), source: 'wall' }
    }
  }

  // 2. Otherwise check nearest room polygon edge (interior if within 150 mm, else exterior outward)
  let bestD = Infinity
  let bestPoly: RoomPolyMm | null = null
  let bestSeg: WallSegmentMm | null = null
  for (const rp of roomPolys) {
    const pts = rp.points
    for (let i = 0; i < pts.length; i += 1) {
      const a = pts[i]
      const b = pts[(i + 1) % pts.length]
      if (Math.hypot(b.xMm - a.xMm, b.yMm - a.yMm) < 20) continue
      const seg: WallSegmentMm = { x1: a.xMm, y1: a.yMm, x2: b.xMm, y2: b.yMm }
      const d = projectPointToSegment(pt.xMm, pt.yMm, seg).dist
      if (d < bestD) {
        bestD = d
        bestPoly = rp
        bestSeg = seg
      }
    }
  }
  if (bestSeg && bestPoly) {
    return {
      angleDeg: orientEdgeAngleMm(bestSeg, bestPoly, bestD <= 150),
      source: 'wall',
    }
  }

  // 3. Fallback to standalone wall lines
  let bestWallD = Infinity
  let bestWall: WallSegmentMm | null = null
  for (const seg of wallSegments) {
    const d = projectPointToSegment(pt.xMm, pt.yMm, seg).dist
    if (d < bestWallD) {
      bestWallD = d
      bestWall = seg
    }
  }
  if (bestWall) {
    const ang = (Math.atan2(bestWall.y2 - bestWall.y1, bestWall.x2 - bestWall.x1) * 180) / Math.PI
    return { angleDeg: normalizeAngleDeg(ang), source: 'wall' }
  }
  return { angleDeg: normalizeAngleDeg(fallbackDeg), source: 'default' }
}

