import { describe, expect, it } from 'vitest'
import { LAYER_PRESETS, SYMBOL_BY_TYPE, SYMBOL_PALETTE, SYMBOL_SHORT_CODE } from '../data/symbolCatalog'
import {
  applyOrthoConstraint,
  computeAlignedCoords,
  computeAngleDeg,
  computeGridArray,
  computeLinearArray,
  computePolylineLengthMm,
  computeSmartWallAngleMm,
  DEFAULT_DRAFTING_AIDS,
  getEffectiveDeviceCoord,
  normalizeAngleDeg,
  resolveSnappedPoint,
  type RoomPolyMm,
  type WallSegmentMm,
} from '../utils/cadGeometry'

const WALLS: WallSegmentMm[] = [
  { x1: 0, y1: 0, x2: 4000, y2: 0 },
  { x1: 4000, y1: 0, x2: 4000, y2: 3000 },
]

describe('cadGeometry OSNAP & Ortho engine', () => {
  it('locks horizontal vs vertical axis correctly with applyOrthoConstraint', () => {
    expect(applyOrthoConstraint({ xMm: 1000, yMm: 1000 }, { xMm: 2600, yMm: 1240 })).toEqual({
      xMm: 2600,
      yMm: 1000,
      axis: 'h',
    })
    expect(applyOrthoConstraint({ xMm: 1000, yMm: 1000 }, { xMm: 1180, yMm: 2900 })).toEqual({
      xMm: 1000,
      yMm: 2900,
      axis: 'v',
    })
  })

  it('prioritizes END > MID > WALL > ALIGN > GRID snaps', () => {
    // Wall endpoint
    const end = resolveSnappedPoint(
      { xMm: 3940, yMm: 60 },
      { aids: DEFAULT_DRAFTING_AIDS, wallSegments: WALLS },
    )
    expect(end.kind).toBe('end')
    expect(end.label).toBe('END')
    expect([end.xMm, end.yMm]).toEqual([4000, 0])

    // Wall midpoint (4000,0) -> (0,0) midpoint is (2000,0)
    const mid = resolveSnappedPoint(
      { xMm: 2040, yMm: 55 },
      { aids: DEFAULT_DRAFTING_AIDS, wallSegments: WALLS },
    )
    expect(mid.kind).toBe('mid')
    expect([mid.xMm, mid.yMm]).toEqual([2000, 0])

    // Wall edge away from endpoints & midpoint
    const wall = resolveSnappedPoint(
      { xMm: 1120, yMm: 80 },
      { aids: DEFAULT_DRAFTING_AIDS, wallSegments: WALLS },
    )
    expect(wall.kind).toBe('wall')
    expect([wall.xMm, wall.yMm]).toEqual([1120, 0])

    // Revit smart X/Y device alignment away from walls
    const align = resolveSnappedPoint(
      { xMm: 1545, yMm: 1830 },
      {
        aids: DEFAULT_DRAFTING_AIDS,
        wallSegments: WALLS,
        devicePoints: [{ xMm: 1500, yMm: 900 }],
      },
    )
    expect(align.kind).toBe('align')
    expect(align.xMm).toBe(1500)
    expect(align.guideXMm).toBe(1500)
    expect(align.yMm).toBe(1800) // snapped to 100mm grid on free axis

    // Pure metric grid snap when far from walls & devices
    const grid = resolveSnappedPoint(
      { xMm: 1462, yMm: 1738 },
      {
        aids: { ...DEFAULT_DRAFTING_AIDS, gridStepMm: 250 },
        wallSegments: WALLS,
      },
    )
    expect(grid.kind).toBe('grid')
    expect([grid.xMm, grid.yMm]).toEqual([1500, 1750])

    // Free coordinates when all snaps disabled
    const free = resolveSnappedPoint(
      { xMm: 1462.4, yMm: 1738.6 },
      {
        aids: { ...DEFAULT_DRAFTING_AIDS, snapEnabled: false, osnapEnabled: false },
        wallSegments: WALLS,
      },
    )
    expect(free.kind).toBe('none')
    expect([free.xMm, free.yMm]).toEqual([1462, 1739])
  })

  it('honors Shift / Ortho constraint relative to anchor point', () => {
    const res = resolveSnappedPoint(
      { xMm: 2530, yMm: 1290 },
      {
        aids: { ...DEFAULT_DRAFTING_AIDS, osnapEnabled: false, gridStepMm: 100 },
        wallSegments: WALLS,
        anchorMm: { xMm: 1000, yMm: 1000 },
        shiftKey: true,
      },
    )
    expect(res.orthoLocked).toBe('h')
    expect(res.xMm).toBe(2500)
    expect(res.yMm).toBe(1000)
  })
})

describe('cadGeometry arrays, polyline, angles & alignment', () => {
  it('generates evenly spaced linear arrays clamped to [2..12]', () => {
    const pts = computeLinearArray({ xMm: 0, yMm: 500 }, { xMm: 3000, yMm: 500 }, 4)
    expect(pts).toEqual([
      { xMm: 0, yMm: 500 },
      { xMm: 1000, yMm: 500 },
      { xMm: 2000, yMm: 500 },
      { xMm: 3000, yMm: 500 },
    ])
    expect(computeLinearArray({ xMm: 0, yMm: 0 }, { xMm: 100, yMm: 0 }, 1)).toHaveLength(2)
    expect(computeLinearArray({ xMm: 0, yMm: 0 }, { xMm: 1000, yMm: 0 }, 99)).toHaveLength(12)
  })

  it('generates symmetrical rectangular grid arrays regardless of drag corner order', () => {
    const pts = computeGridArray({ xMm: 3000, yMm: 2000 }, { xMm: 1000, yMm: 1000 }, 3, 2)
    expect(pts).toHaveLength(6)
    expect(pts[0]).toEqual({ xMm: 1000, yMm: 1000 })
    expect(pts[1]).toEqual({ xMm: 2000, yMm: 1000 })
    expect(pts[5]).toEqual({ xMm: 3000, yMm: 2000 })
  })

  it('computes multi-segment polyline cable run lengths and Y-up angles', () => {
    const poly = computePolylineLengthMm([
      { xMm: 0, yMm: 0 },
      { xMm: 3000, yMm: 0 },
      { xMm: 3000, yMm: 4000 },
    ])
    expect(poly.totalMm).toBe(7000)
    expect(poly.totalM).toBe(7)
    expect(poly.segments).toHaveLength(2)
    expect(poly.segments[0]?.m).toBe(3)
    expect(poly.segments[1]?.m).toBe(4)

    expect(computeAngleDeg({ xMm: 0, yMm: 0 }, { xMm: 100, yMm: 0 })).toBe(0)
    expect(computeAngleDeg({ xMm: 0, yMm: 0 }, { xMm: 0, yMm: 100 })).toBe(90)
    expect(computeAngleDeg({ xMm: 0, yMm: 0 }, { xMm: -100, yMm: 0 })).toBe(180)
    expect(computeAngleDeg({ xMm: 0, yMm: 0 }, { xMm: 0, yMm: -100 })).toBe(270)
  })

  it('aligns and evenly distributes multi-selected devices', () => {
    const items = [
      { deviceId: 'A', xMm: 100, yMm: 200 },
      { deviceId: 'B', xMm: 350, yMm: 500 },
      { deviceId: 'C', xMm: 1300, yMm: 800 },
    ]
    expect(computeAlignedCoords(items, 'align_h')).toEqual({
      A: [100, 500],
      B: [350, 500],
      C: [1300, 500],
    })
    expect(computeAlignedCoords(items, 'dist_h')).toEqual({
      A: [100, 200],
      B: [700, 500],
      C: [1300, 800],
    })
    expect(computeAlignedCoords(items, 'dist_v')).toEqual({
      A: [100, 200],
      B: [350, 500],
      C: [1300, 800],
    })
    // Distribution requires >= 3 items
    expect(computeAlignedCoords(items.slice(0, 2), 'dist_h')).toEqual({})
  })

  it('resolves effective device coordinates with moved overrides taking precedence', () => {
    const moved = getEffectiveDeviceCoord(
      'CUST_1',
      [],
      [{ device_id: 'CUST_1', x_mm: 500, y_mm: 600 }],
      { CUST_1: [900, 1200] },
    )
    expect(moved).toEqual({ xMm: 900, yMm: 1200 })
  })
})

describe('symbolCatalog integrity', () => {
  it('contains unique IEC 60617 symbols indexed by deviceType with short codes and layer presets', () => {
    expect(SYMBOL_PALETTE.length).toBeGreaterThanOrEqual(40)
    const types = SYMBOL_PALETTE.map((s) => s.deviceType)
    expect(new Set(types).size).toBe(SYMBOL_PALETTE.length)
    for (const sym of SYMBOL_PALETTE) {
      expect(SYMBOL_BY_TYPE[sym.deviceType]).toBe(sym)
      expect(SYMBOL_SHORT_CODE[sym.deviceType]).toBeTruthy()
      // Cyprus EAC 2026 nomenclature: never use colloquial "πρίζ"
      expect(sym.labelEl.toLowerCase()).not.toContain('πρίζ')
      expect(sym.labelEl.toLowerCase()).not.toContain('πριζ')
    }
    expect(LAYER_PRESETS.length).toBe(6)
    expect(SYMBOL_BY_TYPE['emergency_luminaire']).toBeDefined()
  })
})

describe('smart inward wall orientation engine', () => {
  const ccwRoom: RoomPolyMm = {
    roomId: 'R1',
    cx: 2000,
    cy: 1500,
    points: [
      { xMm: 0, yMm: 0 },
      { xMm: 4000, yMm: 0 },
      { xMm: 4000, yMm: 3000 },
      { xMm: 0, yMm: 3000 },
    ],
  }
  const cwRoom: RoomPolyMm = {
    ...ccwRoom,
    points: [...ccwRoom.points].reverse(),
  }

  it('normalizes arbitrary angles cleanly into [0, 360)', () => {
    expect(normalizeAngleDeg(-90)).toBe(270)
    expect(normalizeAngleDeg(450)).toBe(90)
    expect(normalizeAngleDeg(360)).toBe(0)
    expect(normalizeAngleDeg(359.99)).toBe(0)
  })

  it('orients interior points inward for both CCW and CW room polygons', () => {
    for (const room of [ccwRoom, cwRoom]) {
      expect(computeSmartWallAngleMm({ xMm: 2000, yMm: 50 }, [], [room]).angleDeg).toBe(0)
      expect(computeSmartWallAngleMm({ xMm: 3950, yMm: 1500 }, [], [room]).angleDeg).toBe(90)
      expect(computeSmartWallAngleMm({ xMm: 2000, yMm: 2950 }, [], [room]).angleDeg).toBe(180)
      expect(computeSmartWallAngleMm({ xMm: 50, yMm: 1500 }, [], [room]).angleDeg).toBe(270)
    }
  })

  it('orients exterior points outside the footprint outward away from the nearest facade', () => {
    expect(computeSmartWallAngleMm({ xMm: 4600, yMm: 1500 }, [], [ccwRoom]).angleDeg).toBe(270)
    expect(computeSmartWallAngleMm({ xMm: 2000, yMm: -500 }, [], [ccwRoom]).angleDeg).toBe(180)
  })
})

