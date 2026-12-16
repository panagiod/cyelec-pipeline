import type { ArrayMode, CadTool, DraftingAids, MeasureMode, PlacedDeviceModel } from '../types/cyelec'
import type { PointMm, SnapResult } from '../utils/cadGeometry'

export interface GridPatternSpec {
  xPct: number
  yPct: number
  wPct: number
  hPct: number
  majorW: number
  majorH: number
  stepMm: number
}

export interface OverlayClearanceCircle {
  id: number
  xMm: number
  yMm: number
  radiusMm: number
}

export interface OverlayPinnedDimension {
  id: number
  a: PointMm
  b: PointMm
}

export interface OverlayRulerPoint {
  xMm: number
  yMm: number
  xPct: number
  yPct: number
}

export interface CadVectorOverlayProps {
  id: string
  hasArchMeta: boolean
  activeTool: CadTool
  measureMode: MeasureMode
  arrayMode: ArrayMode
  isDraftingMode: boolean
  draftingAids: DraftingAids
  gridPattern: GridPatternSpec | null
  clearanceCircles: OverlayClearanceCircle[]
  clearanceRadiusMm: number
  switchLinkArcs: Array<{ key: string; grp: string; a: PointMm; b: PointMm }>
  movedEntries: Array<[string, [number, number]]>
  placedById: Map<string, PlacedDeviceModel>
  movePreviewVec: { from: PointMm; to: PointMm } | null
  hasActiveDragMove: boolean
  arrayStart: PointMm | null
  arrayPreviewPoints: PointMm[]
  pinnedDims: OverlayPinnedDimension[]
  rulerStart: OverlayRulerPoint | null
  rulerEnd: OverlayRulerPoint | null
  liveRulerEnd: PointMm | null
  polyPoints: PointMm[]
  polyWithHover: PointMm[]
  polyClosed: boolean
  hoverSnap: SnapResult | null
  toPct: (xMm: number, yMm: number) => { leftPct: number; topPct: number }
  mmRadiusToPct: (radiusMm: number) => { rx: number; ry: number }
}

/**
 * Single conditionally mounted vector overlay `<svg>` for grid, clearance rings,
 * switch arcs, move vectors, array guides, ruler/polyline lines, and OSNAP markers.
 * Strictly unmounted when idle to keep DOM lightweight.
 */
export function CadVectorOverlay({
  id,
  hasArchMeta,
  activeTool,
  measureMode,
  arrayMode,
  isDraftingMode,
  draftingAids,
  gridPattern,
  clearanceCircles,
  clearanceRadiusMm,
  switchLinkArcs,
  movedEntries,
  placedById,
  movePreviewVec,
  hasActiveDragMove,
  arrayStart,
  arrayPreviewPoints,
  pinnedDims,
  rulerStart,
  rulerEnd,
  liveRulerEnd,
  polyPoints,
  polyWithHover,
  polyClosed,
  hoverSnap,
  toPct,
  mmRadiusToPct,
}: CadVectorOverlayProps) {
  const hasClearanceLive = Boolean(
    hasArchMeta && activeTool === 'measure' && measureMode === 'clearance' && hoverSnap,
  )
  const hasArrayVec = Boolean(
    hasArchMeta && activeTool === 'array' && arrayPreviewPoints.length > 0 && arrayStart && hoverSnap,
  )
  const hasHoverVec = Boolean(
    hasArchMeta &&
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
      (hasArchMeta && clearanceCircles.length > 0) ||
      hasClearanceLive ||
      (hasArchMeta && switchLinkArcs.length > 0) ||
      (hasArchMeta && movedEntries.length > 0) ||
      (hasArchMeta && movePreviewVec) ||
      hasArrayVec ||
      (hasArchMeta && pinnedDims.length > 0) ||
      rulerStart ||
      (hasArchMeta && polyWithHover.length > 0) ||
      hasHoverVec,
  )
  if (!hasVectorOverlay) return null

  const rulerP1 = rulerStart
    ? hasArchMeta
      ? toPct(rulerStart.xMm, rulerStart.yMm)
      : { leftPct: rulerStart.xPct, topPct: rulerStart.yPct }
    : null
  const rulerEndPt = rulerStart ? (rulerEnd ?? liveRulerEnd) : null
  const rulerP2 =
    rulerP1 && rulerEndPt
      ? hasArchMeta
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

      {hasArchMeta &&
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

      {hasArchMeta &&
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

      {hasArchMeta &&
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

      {hasArchMeta &&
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
              {!hasActiveDragMove && (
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

      {hasArchMeta &&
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

      {hasArchMeta && polyWithHover.length > 0 && (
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
}
