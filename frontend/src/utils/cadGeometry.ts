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

function projectPointToSegmentSq(
  px: number,
  py: number,
  seg: WallSegmentMm,
): { x: number; y: number; distSq: number; t: number } {
  const vx = seg.x2 - seg.x1
  const vy = seg.y2 - seg.y1
  const lenSq = vx * vx + vy * vy
  if (lenSq < 1e-3) {
    const dx = px - seg.x1
    const dy = py - seg.y1
    return { x: seg.x1, y: seg.y1, distSq: dx * dx + dy * dy, t: 0 }
  }
  const t = Math.max(0, Math.min(1, ((px - seg.x1) * vx + (py - seg.y1) * vy) / lenSq))
  const x = seg.x1 + t * vx
  const y = seg.y1 + t * vy
  const dx = px - x
  const dy = py - y
  return { x, y, distSq: dx * dx + dy * dy, t }
}

function projectPointToSegment(
  px: number,
  py: number,
  seg: WallSegmentMm,
): { x: number; y: number; dist: number; t: number } {
  const res = projectPointToSegmentSq(px, py, seg)
  return { x: res.x, y: res.y, dist: Math.sqrt(res.distSq), t: res.t }
}

export interface FloorGeometryExtract {
  wallSegments: WallSegmentMm[]
  roomPolygons: RoomPolyMm[]
}

/**
 * Single-pass architectural wall & room polygon extractor from the rendered floorplan SVG.
 * Removes legacy 600/900 segment truncation caps so large multi-storey plans retain full OSNAP.
 */
export function extractFloorGeometryFromSvg(
  svgEl: SVGSVGElement | null,
  meta: ArchTransformMeta | null,
): FloorGeometryExtract {
  if (!svgEl || !meta || meta.scale <= 0) return { wallSegments: [], roomPolygons: [] }
  const invScale = 1 / meta.scale
  const minx = meta.minx
  const maxy = meta.maxy
  const padLeft = meta.padLeft
  const padTop = meta.padTop

  const seen = new Set<string>()
  const wallSegments: WallSegmentMm[] = []
  const roomPolygons: RoomPolyMm[] = []

  const pushSeg = (x1: number, y1: number, x2: number, y2: number) => {
    if (!Number.isFinite(x1) || !Number.isFinite(y1) || !Number.isFinite(x2) || !Number.isFinite(y2)) {
      return
    }
    const dx = x2 - x1
    const dy = y2 - y1
    if (dx * dx + dy * dy < 14400) return // < 120 mm
    const rx1 = Math.round(x1 * 0.1) * 10
    const ry1 = Math.round(y1 * 0.1) * 10
    const rx2 = Math.round(x2 * 0.1) * 10
    const ry2 = Math.round(y2 * 0.1) * 10
    const key =
      rx1 < rx2 || (rx1 === rx2 && ry1 <= ry2)
        ? `${rx1},${ry1}:${rx2},${ry2}`
        : `${rx2},${ry2}:${rx1},${ry1}`
    if (seen.has(key)) return
    seen.add(key)
    wallSegments.push({ x1, y1, x2, y2 })
  }

  // 1. Explicit architectural wall lines
  const wallLines = svgEl.querySelectorAll('line[data-layer="walls"], [data-layer="walls"] line')
  for (const ln of wallLines) {
    const sx1 = Number.parseFloat(ln.getAttribute('x1') ?? '')
    const sy1 = Number.parseFloat(ln.getAttribute('y1') ?? '')
    const sx2 = Number.parseFloat(ln.getAttribute('x2') ?? '')
    const sy2 = Number.parseFloat(ln.getAttribute('y2') ?? '')
    pushSeg(
      minx + (sx1 - padLeft) * invScale,
      maxy - (sy1 - padTop) * invScale,
      minx + (sx2 - padLeft) * invScale,
      maxy - (sy2 - padTop) * invScale,
    )
  }

  // 2. Room boundary polygons (single pass builds both roomPolygons and wall edge segments)
  const roomPolys = svgEl.querySelectorAll('polygon.room-poly')
  for (const poly of roomPolys) {
    const ptsRaw = (poly.getAttribute('points') ?? '').trim()
    if (!ptsRaw) continue
    const tokens = ptsRaw.split(/[\s,]+/)
    const coords: number[] = []
    for (const tok of tokens) {
      const v = Number.parseFloat(tok)
      if (Number.isFinite(v)) coords.push(v)
    }
    const n = Math.floor(coords.length / 2)
    if (n < 3) continue
    const points: PointMm[] = []
    let sx = 0
    let sy = 0
    for (let i = 0; i < n; i += 1) {
      const cx = coords[i * 2]
      const cy = coords[i * 2 + 1]
      if (cx === undefined || cy === undefined) continue
      const xMm = minx + (cx - padLeft) * invScale
      const yMm = maxy - (cy - padTop) * invScale
      points.push({ xMm, yMm })
      sx += xMm
      sy += yMm
    }
    if (points.length < 3) continue
    roomPolygons.push({
      roomId: poly.getAttribute('data-room-id') ?? '',
      points,
      cx: sx / points.length,
      cy: sy / points.length,
    })
    for (let i = 0; i < points.length; i += 1) {
      const a = points[i]
      const b = points[(i + 1) % points.length]
      if (!a || !b) continue
      pushSeg(a.xMm, a.yMm, b.xMm, b.yMm)
    }
  }

  return { wallSegments, roomPolygons }
}

/**
 * Parse architectural wall & room polygon edges directly from the rendered floorplan SVG
 * into architectural millimeter segments for zero-latency AutoCAD OSNAP (END / MID / WALL).
 */
export function extractWallSegmentsFromSvg(
  svgEl: SVGSVGElement | null,
  meta: ArchTransformMeta | null,
): WallSegmentMm[] {
  return extractFloorGeometryFromSvg(svgEl, meta).wallSegments
}

export interface WasmSpatialIndexLike {
  set_devices(devXy: Float64Array): void
  resolve_snap(
    rawX: number,
    rawY: number,
    flags: number,
    gridStepMm: number,
    anchorX: number,
    anchorY: number,
    tolMm: number,
    out: Float64Array,
  ): void
  smart_wall_angle(px: number, py: number, fallbackDeg: number): number
  free(): void
}

export interface SpatialIndexBackend {
  setDevices(points: PointMm[]): void
  resolveSnap(raw: PointMm, aids: DraftingAids, anchorMm: PointMm | null, shiftKey: boolean, toleranceMm: number): SnapResult
  smartWallAngle(pt: PointMm, fallbackDeg?: number): { angleDeg: number; source: 'wall' | 'default' }
  free(): void
}

const DEFAULT_CELL_SIZE_MM = 1000

type CyelecWasmModule = typeof import('../wasm/cyelec_wasm/cyelec_wasm')
let cyelecWasmPromise: Promise<CyelecWasmModule | null> | null = null

/**
 * Lazily instantiate the same-origin `cyelec-wasm` Rust `FloorSpatialIndex` module
 * (served from `/app-assets/*.wasm` with `application/wasm` MIME). Returns `null`
 * cleanly in environments without WebAssembly fetch support (e.g. jsdom unit tests).
 */
export function loadCyelecWasm(): Promise<CyelecWasmModule | null> {
  if (typeof WebAssembly === 'undefined' || typeof window === 'undefined') {
    return Promise.resolve(null)
  }
  if (!cyelecWasmPromise) {
    cyelecWasmPromise = import('../wasm/cyelec_wasm/cyelec_wasm')
      .then(async (mod) => {
        const wasmUrl = new URL('../wasm/cyelec_wasm/cyelec_wasm_bg.wasm', import.meta.url)
        if (wasmUrl.protocol !== 'http:' && wasmUrl.protocol !== 'https:') {
          return null
        }
        await mod.default({ module_or_path: wasmUrl })
        return mod
      })
      .catch(() => null)
  }
  return cyelecWasmPromise
}

/**
 * 2D uniform spatial hash grid for O(1) average-case OSNAP (END/MID/WALL),
 * device alignment, and room-polygon smart-wall orientation queries.
 */
export class TsFloorSpatialIndex implements SpatialIndexBackend {
  private readonly cellSize: number
  private readonly invCell: number
  private readonly segments: WallSegmentMm[]
  private readonly roomPolys: RoomPolyMm[]
  private readonly segGrid = new Map<string, number[]>()
  private readonly roomBounds: Array<{ minX: number; minY: number; maxX: number; maxY: number }>
  private devicePoints: PointMm[] = []
  private wasmHandle: WasmSpatialIndexLike | null = null
  private disposed = false
  private readonly wasmOut = new Float64Array(6)

  constructor(
    segments: WallSegmentMm[],
    roomPolys: RoomPolyMm[],
    cellSizeMm = DEFAULT_CELL_SIZE_MM,
    wasmHandle?: WasmSpatialIndexLike | null,
  ) {
    this.cellSize = Math.max(100, cellSizeMm)
    this.invCell = 1 / this.cellSize
    this.segments = segments
    this.roomPolys = roomPolys
    this.wasmHandle = wasmHandle ?? null

    for (let idx = 0; idx < segments.length; idx += 1) {
      const s = segments[idx]
      if (!s) continue
      const cMinX = Math.floor(Math.min(s.x1, s.x2) * this.invCell)
      const cMaxX = Math.floor(Math.max(s.x1, s.x2) * this.invCell)
      const cMinY = Math.floor(Math.min(s.y1, s.y2) * this.invCell)
      const cMaxY = Math.floor(Math.max(s.y1, s.y2) * this.invCell)
      for (let cx = cMinX; cx <= cMaxX; cx += 1) {
        for (let cy = cMinY; cy <= cMaxY; cy += 1) {
          const k = `${cx},${cy}`
          let bucket = this.segGrid.get(k)
          if (!bucket) {
            bucket = []
            this.segGrid.set(k, bucket)
          }
          bucket.push(idx)
        }
      }
    }

    this.roomBounds = roomPolys.map((rp) => {
      let minX = Infinity
      let minY = Infinity
      let maxX = -Infinity
      let maxY = -Infinity
      for (const p of rp.points) {
        if (p.xMm < minX) minX = p.xMm
        if (p.yMm < minY) minY = p.yMm
        if (p.xMm > maxX) maxX = p.xMm
        if (p.yMm > maxY) maxY = p.yMm
      }
      return { minX, minY, maxX, maxY }
    })
  }

  /** Asynchronously attach a Rust WASM `FloorSpatialIndex` handle when ready, guarding disposal. */
  upgradeToWasmAsync(signal?: AbortSignal): void {
    if (this.disposed || this.wasmHandle || signal?.aborted) return
    void loadCyelecWasm().then((mod) => {
      if (!mod || this.disposed || signal?.aborted) return
      const walls = new Float64Array(this.segments.length * 4)
      for (let i = 0; i < this.segments.length; i += 1) {
        const s = this.segments[i]
        if (!s) continue
        walls[i * 4] = s.x1
        walls[i * 4 + 1] = s.y1
        walls[i * 4 + 2] = s.x2
        walls[i * 4 + 3] = s.y2
      }
      let totalVerts = 0
      for (const rp of this.roomPolys) {
        totalVerts += rp.points.length
      }
      const roomXy = new Float64Array(totalVerts * 2)
      const roomOffsets = new Uint32Array(this.roomPolys.length + 1)
      let vCursor = 0
      for (let i = 0; i < this.roomPolys.length; i += 1) {
        roomOffsets[i] = vCursor
        const pts = this.roomPolys[i]?.points ?? []
        for (const pt of pts) {
          roomXy[vCursor * 2] = pt.xMm
          roomXy[vCursor * 2 + 1] = pt.yMm
          vCursor += 1
        }
      }
      roomOffsets[this.roomPolys.length] = vCursor

      const handle = new mod.FloorSpatialIndex(walls, roomXy, roomOffsets, this.cellSize)
      if (this.disposed || signal?.aborted) {
        handle.free()
        return
      }
      this.attachWasm(handle)
    })
  }

  attachWasm(handle: WasmSpatialIndexLike): void {
    if (this.disposed) {
      try {
        handle.free()
      } catch {
        // Ignore already freed handle
      }
      return
    }
    if (this.wasmHandle && this.wasmHandle !== handle) {
      try {
        this.wasmHandle.free()
      } catch {
        // Ignore double-free
      }
    }
    this.wasmHandle = handle
    if (this.devicePoints.length > 0) {
      this.syncWasmDevices()
    }
  }

  private syncWasmDevices(): void {
    if (!this.wasmHandle) return
    const buf = new Float64Array(this.devicePoints.length * 2)
    for (let i = 0; i < this.devicePoints.length; i += 1) {
      const dp = this.devicePoints[i]
      if (!dp) continue
      buf[i * 2] = dp.xMm
      buf[i * 2 + 1] = dp.yMm
    }
    this.wasmHandle.set_devices(buf)
  }

  setDevices(points: PointMm[]): void {
    this.devicePoints = points
    this.syncWasmDevices()
  }

  free(): void {
    this.disposed = true
    if (this.wasmHandle) {
      try {
        this.wasmHandle.free()
      } catch {
        // Ignore already freed handle
      }
      this.wasmHandle = null
    }
  }

  queryNearbySegments(x: number, y: number, radiusMm: number): WallSegmentMm[] {
    if (this.segments.length === 0) return []
    const rCells = Math.max(1, Math.ceil(radiusMm * this.invCell))
    const cx0 = Math.floor(x * this.invCell)
    const cy0 = Math.floor(y * this.invCell)
    const seen = new Set<number>()
    const out: WallSegmentMm[] = []
    for (let cx = cx0 - rCells; cx <= cx0 + rCells; cx += 1) {
      for (let cy = cy0 - rCells; cy <= cy0 + rCells; cy += 1) {
        const bucket = this.segGrid.get(`${cx},${cy}`)
        if (!bucket) continue
        for (const idx of bucket) {
          if (!seen.has(idx)) {
            seen.add(idx)
            const seg = this.segments[idx]
            if (seg) out.push(seg)
          }
        }
      }
    }
    return out
  }

  resolveSnap(
    raw: PointMm,
    aids: DraftingAids,
    anchorMm: PointMm | null,
    shiftKey: boolean,
    toleranceMm: number,
  ): SnapResult {
    if (this.wasmHandle) {
      const flags =
        (aids.osnapEnabled ? 1 : 0) |
        (aids.snapEnabled ? 2 : 0) |
        (aids.orthoEnabled || shiftKey ? 4 : 0) |
        (anchorMm !== null ? 8 : 0)
      this.wasmHandle.resolve_snap(
        raw.xMm,
        raw.yMm,
        flags,
        aids.gridStepMm,
        anchorMm?.xMm ?? 0,
        anchorMm?.yMm ?? 0,
        toleranceMm,
        this.wasmOut,
      )
      const outX = this.wasmOut[0] ?? raw.xMm
      const outY = this.wasmOut[1] ?? raw.yMm
      const outKind = this.wasmOut[2] ?? 0
      const outGx = this.wasmOut[3] ?? Number.NaN
      const outGy = this.wasmOut[4] ?? Number.NaN
      const outOrtho = this.wasmOut[5] ?? 0
      const kindCode = Math.round(outKind)
      const orthoCode = Math.round(outOrtho)
      const orthoLocked: 'h' | 'v' | undefined =
        orthoCode === 1 ? 'h' : orthoCode === 2 ? 'v' : undefined
      const kindMap: SnapKind[] = ['none', 'grid', 'wall', 'mid', 'end', 'align']
      const kind = kindMap[kindCode] ?? 'none'
      const label =
        kind === 'end'
          ? 'END'
          : kind === 'mid'
            ? 'MID'
            : kind === 'wall'
              ? 'WALL'
              : kind === 'align'
                ? 'ALIGN'
                : kind === 'grid'
                  ? orthoLocked
                    ? `ORTHO · ${aids.gridStepMm}`
                    : `GRID ${aids.gridStepMm}`
                  : orthoLocked
                    ? 'ORTHO'
                    : ''
      return {
        xMm: outX,
        yMm: outY,
        kind,
        label,
        guideXMm: Number.isFinite(outGx) ? outGx : undefined,
        guideYMm: Number.isFinite(outGy) ? outGy : undefined,
        orthoLocked,
      }
    }

    const nearby = this.queryNearbySegments(raw.xMm, raw.yMm, toleranceMm + 200)
    return resolveSnappedPoint(raw, {
      aids,
      wallSegments: nearby,
      devicePoints: this.devicePoints,
      anchorMm,
      shiftKey,
      toleranceMm,
    })
  }

  hasWasm(): boolean {
    return this.wasmHandle !== null
  }

  findContainingRoom(pt: PointMm): RoomPolyMm | null {
    for (let i = 0; i < this.roomPolys.length; i += 1) {
      const b = this.roomBounds[i]
      const rp = this.roomPolys[i]
      if (!b || !rp) continue
      if (pt.xMm >= b.minX && pt.xMm <= b.maxX && pt.yMm >= b.minY && pt.yMm <= b.maxY) {
        if (pointInPolygonMm(pt.xMm, pt.yMm, rp.points)) {
          return rp
        }
      }
    }
    return null
  }

  smartWallAngle(pt: PointMm, fallbackDeg = 0): { angleDeg: number; source: 'wall' | 'default' } {
    if (this.wasmHandle) {
      const ang = this.wasmHandle.smart_wall_angle(pt.xMm, pt.yMm, fallbackDeg)
      if (Number.isFinite(ang)) {
        const hasGeom = this.roomPolys.length > 0 || this.segments.length > 0
        return { angleDeg: normalizeAngleDeg(ang), source: hasGeom ? 'wall' : 'default' }
      }
    }
    const host = this.findContainingRoom(pt)
    if (host) {
      return computeSmartWallAngleMm(pt, this.segments, [host], fallbackDeg)
    }
    return computeSmartWallAngleMm(pt, this.segments, this.roomPolys, fallbackDeg)
  }
}

export interface ResolveSnapOptions {
  aids: DraftingAids
  wallSegments: WallSegmentMm[]
  devicePoints?: PointMm[]
  anchorMm?: PointMm | null
  shiftKey?: boolean
  /** World mm snap tolerance (scales slightly with zoom) */
  toleranceMm?: number
  /** Optional prebuilt 2D spatial hash grid */
  spatialIndex?: TsFloorSpatialIndex | null
}

/**
 * Resolve raw cursor millimeter coordinate through Ortho -> OSNAP (END / MID / WALL / ALIGN) -> Grid Snap.
 */
export function resolveSnappedPoint(raw: PointMm, opts: ResolveSnapOptions): SnapResult {
  const { aids, wallSegments, devicePoints = [], anchorMm = null, shiftKey = false, spatialIndex } =
    opts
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
  const candidateSegs =
    spatialIndex && aids.osnapEnabled && !orthoLocked
      ? spatialIndex.queryNearbySegments(x, y, tol)
      : wallSegments

  if (aids.osnapEnabled && !orthoLocked && candidateSegs.length > 0) {
    let bestEnd: { x: number; y: number; distSq: number } | null = null
    let bestMid: { x: number; y: number; distSq: number } | null = null
    let bestWall: { x: number; y: number; distSq: number } | null = null

    const endTolSq = (tol * 0.9) ** 2
    const midTolSq = (tol * 0.85) ** 2
    const wallTolSq = (tol * 0.85) ** 2

    for (const seg of candidateSegs) {
      const dx1 = x - seg.x1
      const dy1 = y - seg.y1
      const d1Sq = dx1 * dx1 + dy1 * dy1
      if (d1Sq <= endTolSq && (!bestEnd || d1Sq < bestEnd.distSq)) {
        bestEnd = { x: seg.x1, y: seg.y1, distSq: d1Sq }
      }
      const dx2 = x - seg.x2
      const dy2 = y - seg.y2
      const d2Sq = dx2 * dx2 + dy2 * dy2
      if (d2Sq <= endTolSq && (!bestEnd || d2Sq < bestEnd.distSq)) {
        bestEnd = { x: seg.x2, y: seg.y2, distSq: d2Sq }
      }
      const mx = (seg.x1 + seg.x2) * 0.5
      const my = (seg.y1 + seg.y2) * 0.5
      const dmx = x - mx
      const dmy = y - my
      const dmSq = dmx * dmx + dmy * dmy
      if (dmSq <= midTolSq && (!bestMid || dmSq < bestMid.distSq)) {
        bestMid = { x: mx, y: my, distSq: dmSq }
      }
      const proj = projectPointToSegmentSq(x, y, seg)
      if (proj.distSq <= wallTolSq && (!bestWall || proj.distSq < bestWall.distSq)) {
        bestWall = { x: proj.x, y: proj.y, distSq: proj.distSq }
      }
    }

    if (bestEnd) {
      return {
        xMm: Math.round(bestEnd.x),
        yMm: Math.round(bestEnd.y),
        kind: 'end',
        label: 'END',
      }
    }
    if (bestMid) {
      return {
        xMm: Math.round(bestMid.x),
        yMm: Math.round(bestMid.y),
        kind: 'mid',
        label: 'MID',
      }
    }
    if (bestWall) {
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
    if (!a || !b) continue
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
    const first = sorted[0]
    const last = sorted[sorted.length - 1]
    if (!first || !last) return out
    const x0 = first.xMm
    const x1 = last.xMm
    for (let i = 0; i < sorted.length; i += 1) {
      const item = sorted[i]
      if (!item) continue
      const nx = Math.round(x0 + ((x1 - x0) * i) / (sorted.length - 1))
      out[item.deviceId] = [nx, Math.round(item.yMm)]
    }
    return out
  }
  if (mode === 'dist_v' && items.length >= 3) {
    const sorted = [...items].sort((a, b) => a.yMm - b.yMm)
    const first = sorted[0]
    const last = sorted[sorted.length - 1]
    if (!first || !last) return out
    const y0 = first.yMm
    const y1 = last.yMm
    for (let i = 0; i < sorted.length; i += 1) {
      const item = sorted[i]
      if (!item) continue
      const ny = Math.round(y0 + ((y1 - y0) * i) / (sorted.length - 1))
      out[item.deviceId] = [Math.round(item.xMm), ny]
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
      const nx = nums[i * 2]
      const ny = nums[i * 2 + 1]
      if (nx === undefined || ny === undefined) continue
      const xMm = meta.minx + (nx - meta.padLeft) / meta.scale
      const yMm = meta.maxy - (ny - meta.padTop) / meta.scale
      points.push({ xMm, yMm })
      sx += xMm
      sy += yMm
    }
    if (points.length < 3) continue
    out.push({
      roomId: poly.getAttribute('data-room-id') ?? '',
      points,
      cx: sx / points.length,
      cy: sy / points.length,
    })
  }
  return out
}

function pointInPolygonMm(px: number, py: number, pts: PointMm[]): boolean {
  let inside = false
  for (let i = 0, j = pts.length - 1; i < pts.length; j = i, i += 1) {
    const pi = pts[i]
    const pj = pts[j]
    if (!pi || !pj) continue
    const xi = pi.xMm
    const yi = pi.yMm
    const xj = pj.xMm
    const yj = pj.yMm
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
      if (!a || !b) continue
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
      if (!a || !b) continue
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

