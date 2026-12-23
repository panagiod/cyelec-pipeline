import { SYMBOL_SHORT_CODE } from '../data/symbolCatalog'
import { formatDeviceType } from '../i18n/labels'
import { measureDistanceMm } from '../state/useCadOverrides'
import type {
  CadSelection,
  CadTool,
  CustomDeviceDraft,
  PlacedDeviceModel,
} from '../types/cyelec'
import { type PointMm, type SnapResult, getEffectiveDeviceCoord } from '../utils/cadGeometry'
import type { OverlayPinnedDimension, OverlayRulerPoint } from './CadVectorOverlay'

export interface MarqueeBoxState {
  x0Pct: number
  y0Pct: number
  x1Pct: number
  y1Pct: number
  x0Mm: number
  y0Mm: number
  x1Mm: number
  y1Mm: number
}

export interface DragMoveState {
  deviceId: string
  originMm: PointMm
  currentMm: PointMm
}

export interface MovingDeviceMeta {
  devId: string
  deviceType: string | null
  angleDeg: number
  isManual: boolean
}

export interface CadHtmlOverlaysProps {
  isEl: boolean
  isFloorplan: boolean
  hasArchMeta: boolean
  activeTool: CadTool
  isDraftingMode: boolean
  selection: CadSelection
  selectedSet: Set<string>
  deletedSet: Set<string>
  deletedDeviceIds: string[]
  pendingCustomDevices: CustomDeviceDraft[]
  placedDevices: PlacedDeviceModel[]
  placedById: Map<string, PlacedDeviceModel>
  customById: Map<string, CustomDeviceDraft>
  movedDevicesMm: Record<string, [number, number]>
  deviceRotationOverridesDeg: Record<string, number>
  reassignedEntries: Array<[string, string]>
  dragMoveDev: DragMoveState | null
  movePreviewVec: { from: PointMm; to: PointMm } | null
  movingDeviceMeta: MovingDeviceMeta | null
  copySourceDeviceId: string | null
  arrayStart: PointMm | null
  arrayPreviewPoints: PointMm[]
  activeGhostCode: string
  placeAngleDeg: number | null
  hoverAutoAngleDeg: number
  hoverSnap: SnapResult | null
  pinnedDims: OverlayPinnedDimension[]
  rulerStart: OverlayRulerPoint | null
  rulerEnd: OverlayRulerPoint | null
  liveRulerEnd: PointMm | null
  activeRulerDelta: { m: number; mm: number; dxMm: number; dyMm: number; angle: number } | null
  polyWithHover: PointMm[]
  polyMetrics: { totalM: number; segments: Array<{ mm: number; m: number; midX: number; midY: number }> } | null
  marqueeBox: MarqueeBoxState | null
  toPct: (xMm: number, yMm: number) => { leftPct: number; topPct: number }
}

/**
 * Renders HTML-layer drafting markers on top of the CAD canvas: pending ghost pins,
 * deleted pins, live orientation rings, reassigned circuit pills, array previews,
 * dimension tags, live cursor ghost + coordinate HUD, and Shift+Drag marquee box.
 */
export function CadHtmlOverlays({
  isEl,
  isFloorplan,
  hasArchMeta,
  activeTool,
  isDraftingMode,
  selection,
  selectedSet,
  deletedSet,
  deletedDeviceIds,
  pendingCustomDevices,
  placedDevices,
  placedById,
  customById,
  movedDevicesMm,
  deviceRotationOverridesDeg,
  reassignedEntries,
  dragMoveDev,
  movePreviewVec,
  movingDeviceMeta,
  copySourceDeviceId,
  arrayStart,
  arrayPreviewPoints,
  activeGhostCode,
  placeAngleDeg,
  hoverAutoAngleDeg,
  hoverSnap,
  pinnedDims,
  rulerStart,
  rulerEnd,
  liveRulerEnd,
  activeRulerDelta,
  polyWithHover,
  polyMetrics,
  marqueeBox,
  toPct,
}: CadHtmlOverlaysProps) {
  return (
    <>
      {/* Ghost markers for unsaved engineer-placed devices prior to Recalculate */}
      {hasArchMeta && pendingCustomDevices.length > 0 && (
        <div className="cad-overlay-layer" aria-hidden="true">
          {pendingCustomDevices.map((d) => {
            const { leftPct, topPct } = toPct(d.x_mm, d.y_mm)
            const code = SYMBOL_SHORT_CODE[d.device_type] ?? '+'
            return (
              <span
                key={d.device_id}
                className={`cad-ghost-pin ${selectedSet.has(d.device_id) ? 'is-selected' : ''}`}
                style={{ left: `${leftPct}%`, top: `${topPct}%` }}
                title={`${isEl ? 'Εκκρεμής προσθήκη' : 'Pending'}: ${formatDeviceType(d.device_type, isEl)} (${Math.round(d.x_mm)}, ${Math.round(d.y_mm)} mm)`}
              >
                {code}
              </span>
            )
          })}
        </div>
      )}

      {/* Pending deleted device X badges */}
      {hasArchMeta && deletedDeviceIds.length > 0 && (
        <div className="cad-overlay-layer" aria-hidden="true">
          {deletedDeviceIds.map((delId) => {
            const dev = placedById.get(delId)
            if (!dev) return null
            const { leftPct, topPct } = toPct(dev.location_mm.x_mm, dev.location_mm.y_mm)
            return (
              <span
                key={delId}
                className="cad-del-pin"
                style={{ left: `${leftPct}%`, top: `${topPct}%` }}
              >
                ×
              </span>
            )
          })}
        </div>
      )}

      {/* Live orientation ring + inward-facing arrow on selected or pending-rotated devices */}
      {hasArchMeta &&
        isFloorplan &&
        (() => {
          const targetIds = new Set<string>()
          if (selection.kind === 'device' && activeTool !== 'erase') {
            targetIds.add(selection.deviceId)
          }
          if (dragMoveDev) {
            targetIds.add(dragMoveDev.deviceId)
          }
          for (const [devId, rotOverride] of Object.entries(deviceRotationOverridesDeg)) {
            const pDev = placedById.get(devId)
            if (
              pDev &&
              Math.abs((((pDev.wall_angle_deg ?? 0) - rotOverride + 540) % 360) - 180) > 0.5
            ) {
              targetIds.add(devId)
            }
          }
          if (targetIds.size === 0) return null
          const rings: Array<{
            id: string
            leftPct: number
            topPct: number
            ang: number
            isManual: boolean
            isSel: boolean
          }> = []
          for (const devId of targetIds) {
            if (deletedSet.has(devId)) continue
            const pt =
              dragMoveDev && dragMoveDev.deviceId === devId
                ? dragMoveDev.currentMm
                : getEffectiveDeviceCoord(
                    devId,
                    placedDevices,
                    pendingCustomDevices,
                    movedDevicesMm,
                  )
            if (!pt) continue
            const placed = placedById.get(devId)
            const custom = customById.get(devId)
            const ovr = deviceRotationOverridesDeg[devId]
            const isManual =
              ovr !== undefined ||
              custom?.wall_angle_deg !== undefined ||
              Boolean(placed?.rotation_is_manual)
            if (!placed && !isManual) continue
            const ang =
              (((ovr ?? custom?.wall_angle_deg ?? placed?.wall_angle_deg ?? 0) % 360) + 360) % 360
            const { leftPct, topPct } = toPct(pt.xMm, pt.yMm)
            rings.push({
              id: devId,
              leftPct,
              topPct,
              ang,
              isManual,
              isSel: selection.kind === 'device' && selection.deviceId === devId,
            })
          }
          if (rings.length === 0) return null
          return (
            <div className="cad-overlay-layer" aria-hidden="true">
              {rings.map((r) => (
                <div key={r.id}>
                  <span
                    className={`cad-dir-ring ${r.isSel ? 'is-selected' : ''} ${r.isManual ? 'is-manual' : ''}`}
                    style={{
                      left: `${r.leftPct}%`,
                      top: `${r.topPct}%`,
                      transform: `translate(-50%, -50%) rotate(${-r.ang}deg)`,
                    }}
                  >
                    <span className="cad-dir-arrow" />
                    <span className="cad-dir-wallbar" />
                  </span>
                  <span
                    className="cad-rot-tag mono"
                    style={{ left: `${r.leftPct}%`, top: `${r.topPct}%` }}
                  >
                    {Math.round(r.ang)}°{r.isManual ? '' : ' A'}
                  </span>
                </div>
              ))}
            </div>
          )
        })()}

      {/* Pending reassigned circuit badges */}
      {hasArchMeta && reassignedEntries.length > 0 && (
        <div className="cad-overlay-layer" aria-hidden="true">
          {reassignedEntries.map(([devId, cid]) => {
            const pt = getEffectiveDeviceCoord(
              devId,
              placedDevices,
              pendingCustomDevices,
              movedDevicesMm,
            )
            if (!pt) return null
            const { leftPct, topPct } = toPct(pt.xMm, pt.yMm)
            return (
              <span
                key={devId}
                className="cad-cct-pin mono"
                style={{ left: `${leftPct}%`, top: `${topPct}%` }}
              >
                {cid}
              </span>
            )
          })}
        </div>
      )}

      {/* Live Linear / Grid Array preview pins */}
      {hasArchMeta && activeTool === 'array' && arrayPreviewPoints.length > 0 && (
        <div className="cad-overlay-layer" aria-hidden="true">
          {arrayPreviewPoints.map((pt, idx) => {
            const { leftPct, topPct } = toPct(pt.xMm, pt.yMm)
            return (
              <span
                key={idx}
                className="cad-ghost-pin is-preview"
                style={{ left: `${leftPct}%`, top: `${topPct}%` }}
              >
                {activeGhostCode}
              </span>
            )
          })}
        </div>
      )}

      {/* Pinned dimensions tags */}
      {hasArchMeta && pinnedDims.length > 0 && (
        <div className="cad-overlay-layer" aria-hidden="true">
          {pinnedDims.map((pd) => {
            const p1 = toPct(pd.a.xMm, pd.a.yMm)
            const p2 = toPct(pd.b.xMm, pd.b.yMm)
            const dist = measureDistanceMm(pd.a, pd.b)
            return (
              <span
                key={pd.id}
                className="cad-dim-tag mono"
                style={{
                  left: `${(p1.leftPct + p2.leftPct) / 2}%`,
                  top: `${(p1.topPct + p2.topPct) / 2}%`,
                }}
              >
                {dist.m.toFixed(2)} m
              </span>
            )
          })}
        </div>
      )}

      {/* Live ruler distance tag */}
      {rulerStart &&
        activeRulerDelta &&
        (() => {
          const p1 = hasArchMeta
            ? toPct(rulerStart.xMm, rulerStart.yMm)
            : { leftPct: rulerStart.xPct, topPct: rulerStart.yPct }
          const endPt = rulerEnd ?? liveRulerEnd
          if (!endPt) return null
          const p2 = hasArchMeta
            ? toPct(endPt.xMm, endPt.yMm)
            : { leftPct: rulerEnd?.xPct ?? p1.leftPct, topPct: rulerEnd?.yPct ?? p1.topPct }
          return (
            <div className="cad-overlay-layer" aria-hidden="true">
              <span
                className="cad-dim-tag is-live mono"
                style={{
                  left: `${(p1.leftPct + p2.leftPct) / 2}%`,
                  top: `${(p1.topPct + p2.topPct) / 2}%`,
                }}
              >
                {activeRulerDelta.m.toFixed(2)} m
              </span>
            </div>
          )
        })()}

      {/* Polyline segment tags */}
      {hasArchMeta && polyWithHover.length > 0 && polyMetrics && (
        <div className="cad-overlay-layer" aria-hidden="true">
          {polyMetrics.segments.map((seg, i) => {
            if (seg.mm < 150) return null
            const q = toPct(seg.midX, seg.midY)
            return (
              <span
                key={i}
                className="cad-dim-tag is-poly mono"
                style={{ left: `${q.leftPct}%`, top: `${q.topPct}%` }}
              >
                {seg.m.toFixed(2)}m
              </span>
            )
          })}
        </div>
      )}

      {/* Live cursor ghost & drafting HUD */}
      {hasArchMeta &&
        isDraftingMode &&
        hoverSnap &&
        (() => {
          const p = toPct(hoverSnap.xMm, hoverSnap.yMm)
          const isClickMoveHover =
            activeTool === 'move' && Boolean(movePreviewVec) && !dragMoveDev
          const showCursorGhost =
            activeTool === 'place' ||
            (activeTool === 'copy' && copySourceDeviceId) ||
            (activeTool === 'array' && !arrayStart) ||
            isClickMoveHover
          const liveGhostAngle = isClickMoveHover
            ? (movingDeviceMeta?.angleDeg ?? 0)
            : (placeAngleDeg ?? hoverAutoAngleDeg)
          const liveGhostManual = isClickMoveHover
            ? Boolean(movingDeviceMeta?.isManual)
            : placeAngleDeg !== null
          const hudDetail = movePreviewVec
            ? (() => {
                const m = measureDistanceMm(movePreviewVec.from, movePreviewVec.to)
                return `${m.m.toFixed(2)}m (Δ${movePreviewVec.to.xMm - movePreviewVec.from.xMm},${movePreviewVec.to.yMm - movePreviewVec.from.yMm})`
              })()
            : activeTool === 'array' &&
                arrayStart &&
                arrayPreviewPoints[0] &&
                arrayPreviewPoints[1]
              ? (() => {
                  const d = measureDistanceMm(arrayPreviewPoints[0], arrayPreviewPoints[1])
                  return `${arrayPreviewPoints.length}× · Δ${d.m.toFixed(2)}m · ${Math.round(liveGhostAngle)}°`
                })()
              : showCursorGhost
                ? `${hoverSnap.xMm}, ${hoverSnap.yMm} · ${Math.round(liveGhostAngle)}° ${liveGhostManual ? 'LOCK' : 'AUTO'}`
                : `${hoverSnap.xMm}, ${hoverSnap.yMm}`
          return (
            <div className="cad-overlay-layer" aria-hidden="true">
              {showCursorGhost && (
                <>
                  <span
                    className={`cad-dir-ring ${liveGhostManual ? 'is-manual' : ''}`}
                    style={{
                      left: `${p.leftPct}%`,
                      top: `${p.topPct}%`,
                      transform: `translate(-50%, -50%) rotate(${-liveGhostAngle}deg)`,
                    }}
                  >
                    <span className="cad-dir-arrow" />
                    <span className="cad-dir-wallbar" />
                  </span>
                  <span
                    className="cad-ghost-pin is-cursor"
                    style={{ left: `${p.leftPct}%`, top: `${p.topPct}%` }}
                  >
                    {activeGhostCode}
                  </span>
                </>
              )}
              <span
                className={`cad-cursor-hud mono ${hoverSnap.kind !== 'none' ? `snap-${hoverSnap.kind}` : ''}`}
                style={{ left: `${p.leftPct}%`, top: `${p.topPct}%` }}
              >
                {hoverSnap.label && <strong>{hoverSnap.label}</strong>} {hudDetail}
              </span>
            </div>
          )
        })()}

      {/* Shift+Drag Marquee selection rectangle */}
      {marqueeBox && (
        <div className="cad-overlay-layer" aria-hidden="true">
          <div
            className="cad-marquee-box"
            style={{
              left: `${marqueeBox.x0Pct}%`,
              top: `${marqueeBox.y0Pct}%`,
              width: `${marqueeBox.x1Pct - marqueeBox.x0Pct}%`,
              height: `${marqueeBox.y1Pct - marqueeBox.y0Pct}%`,
            }}
          />
        </div>
      )}
    </>
  )
}
