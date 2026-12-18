import { memo, useEffect, useState } from 'react'
import { knowledgeRoomApi } from '../api/client'
import { IconIsolate } from '../cad/LayerIcons'
import { resolveDefaultDeviceLayerId } from '../cad/layers'
import type { I18nDict } from '../i18n'
import {
  IconCheck,
  IconFlip180,
  IconRoomFocus,
  IconRotateCcw,
  IconRotateCw,
  IconSnapMagnet,
} from './CadIcons'
import {
  formatDeviceType,
  formatFloorName,
  formatReviewFlagMessage,
  formatRoomType,
  formatSeverity,
  formatSpatialDeviceLabel,
  getEffectiveBoardCode,
  getEffectiveCircuitDesc,
  getEffectiveCircuitTag,
  getEffectiveDeviceLabel,
  getEffectiveRoomLabel,
} from '../i18n/labels'
import {
  ALL_ROOM_TYPES,
  type AuthSession,
  type BoardOverrideDraft,
  type CadLayerManagerState,
  type CadOverridesState,
  type CadSelection,
  type CircuitOverrideDraft,
  type ConductorMaterial,
  type CustomCircuitDraft,
  type InstallationMethod,
  type InsulationType,
  type KnowledgeRoomResponse,
  type MotorStartingMode,
  type RoomType,
  type SolvePreviewEnvelope,
} from '../types/cyelec'
import { BoardInspectorPanel } from './BoardInspectorPanel'

interface PropertyInspectorProps {
  dict: I18nDict
  uiLang?: 'en' | 'el'
  data: SolvePreviewEnvelope | null
  hasUploadedFile?: boolean
  uploadedFileName?: string
  isSolving?: boolean
  primaryButtonText?: string
  primaryDisabled?: boolean
  session: AuthSession
  selection: CadSelection
  overrides: CadOverridesState
  layerState?: CadLayerManagerState
  pendingEditsCount: number
  focusedRoomId?: string | null
  reviewedRoomIds?: string[]
  onFocusRoom?: (roomId: string | null) => void
  onToggleRoomReviewed?: (roomId: string) => void
  onSelect: (sel: CadSelection) => void
  onSetRoomType: (roomId: string, roomType: RoomType | null) => void
  onSetRoomCeiling: (roomId: string, ceilingMm: number | null) => void
  onSetRoomLabel?: (
    roomId: string,
    label: string | null,
    opts?: { coalesceKey?: string; timestampMs?: number },
  ) => void
  onPatchCircuit: (
    circuitId: string,
    patch: Partial<CircuitOverrideDraft>,
    opts?: { coalesceKey?: string; timestampMs?: number },
  ) => void
  onPatchBoard?: (
    boardId: string,
    patch: Partial<BoardOverrideDraft>,
    opts?: { coalesceKey?: string; timestampMs?: number },
  ) => void
  onResetBoard?: (boardId: string) => void
  onReorderBoardCircuits?: (boardId: string, circuitOrder: string[]) => void
  onDeleteSubBoard?: (boardId: string) => void
  onAddCustomCircuit?: (circuit: CustomCircuitDraft) => void
  onRelocateBoard?: (boardId: string) => void
  onOpenBoardSld?: (boardId: string) => void
  onDeleteCircuit?: (circuitId: string) => void
  onReassignDeviceCircuit: (deviceId: string, circuitId: string | null) => void
  onSetDeviceLabel?: (
    deviceId: string,
    label: string | null,
    opts?: { coalesceKey?: string; timestampMs?: number },
  ) => void
  onSetDeviceLayer?: (deviceId: string, layerId: string | null) => void
  onIsolateLayer?: (layerId: string) => void
  onSetDeviceRotation?: (deviceId: string, angleDeg: number | null) => void
  onSetSwitchGroup?: (deviceId: string, group: string | null) => void
  onStartMoveDevice: (deviceId: string) => void
  onDeleteDevice: (deviceId: string) => void
  onApplyOverrides: () => void
  onNavigateToSetup?: () => void
  onJumpToDrawings: () => void
  onJumpToSld: () => void
  onSearchKnowledge: (q: string) => void
  onQuickAddSymbol: () => void
  onQuickViewHeatmap: () => void
  onQuickMeasureRuler: () => void
  onQuickViewExport: () => void
}

const STANDARD_BREAKERS = [6, 10, 16, 20, 25, 32, 40, 50, 63, 80, 100, 125]
const STANDARD_CABLES = [1.5, 2.5, 4, 6, 10, 16, 25, 35, 50, 70, 95]
const SWITCH_GROUP_DEVICES = new Set([
  'luminaire',
  'pendant_light',
  'wall_sconce',
  'mirror_light',
  'switch',
  'dimmer_switch',
])

function PropertyInspectorImpl({
  dict,
  uiLang = 'en',
  data,
  hasUploadedFile = false,
  uploadedFileName = '',
  isSolving = false,
  primaryButtonText,
  primaryDisabled = false,
  session,
  selection,
  overrides,
  layerState,
  pendingEditsCount,
  focusedRoomId = null,
  reviewedRoomIds = [],
  onFocusRoom,
  onToggleRoomReviewed,
  onSelect,
  onSetRoomType,
  onSetRoomCeiling,
  onSetRoomLabel,
  onPatchCircuit,
  onPatchBoard,
  onResetBoard,
  onReorderBoardCircuits,
  onDeleteSubBoard,
  onAddCustomCircuit,
  onRelocateBoard,
  onOpenBoardSld,
  onDeleteCircuit,
  onReassignDeviceCircuit,
  onSetDeviceLabel,
  onSetDeviceLayer,
  onIsolateLayer,
  onSetDeviceRotation,
  onSetSwitchGroup,
  onStartMoveDevice,
  onDeleteDevice,
  onApplyOverrides,
  onNavigateToSetup,
  onJumpToDrawings,
  onJumpToSld,
  onSearchKnowledge,
  onQuickAddSymbol,
  onQuickViewHeatmap,
  onQuickMeasureRuler,
  onQuickViewExport,
}: PropertyInspectorProps) {
  const isEl = uiLang === 'el'
  const [roomKbState, setRoomKbState] = useState<{
    roomType: string
    data: KnowledgeRoomResponse
  } | null>(null)
  const design = data?.result.design
  const spatial = data?.result.spatial

  const selectedRoom =
    selection.kind === 'room'
      ? design?.building.rooms.find((r) => r.id === selection.roomId) ?? null
      : null
  const activeRoomType = selectedRoom
    ? overrides.roomTypeOverrides[selectedRoom.id] ?? selectedRoom.normalized_type
    : null
  const roomKb = roomKbState && roomKbState.roomType === activeRoomType ? roomKbState.data : null

  useEffect(() => {
    if (!activeRoomType) return
    const ac = new AbortController()
    knowledgeRoomApi(activeRoomType, session, ac.signal)
      .then((res) => setRoomKbState({ roomType: activeRoomType, data: res }))
      .catch(() => {
        // Ignore transient or aborted knowledge lookups
      })
    return () => ac.abort()
  }, [activeRoomType, session])

  if (!design || !spatial) {
    if (hasUploadedFile) {
      return (
        <div className="inspector-body" id="propertyInspector" data-inspector-kind="upload-guide">
          <div className="insp-hdr">{isEl ? 'ΠΟΡΕΙΑ ΜΕΛΕΤΗΣ' : 'YOUR UPLOAD PATH'}</div>
          <p className="insp-muted">
            {isEl
              ? `Ενεργό αρχείο: ${uploadedFileName}. Ακολουθήστε τα βήματα για πλήρη ηλεκτρολογική μελέτη:`
              : `Active plan: ${uploadedFileName}. Follow these steps to generate your complete electrical package:`}
          </p>
          <ol className="insp-upload-steps">
            <li className="is-done">
              <strong>{isEl ? '1. Μεταφόρτωση Κάτοψης' : '1. Plan Uploaded'}</strong>
              <span>{uploadedFileName}</span>
            </li>
            <li className="is-current">
              <strong>{isEl ? '2. Ρυθμίσεις & Δημιουργία' : '2. Optional Settings & Generate'}</strong>
              <span>
                {isEl
                  ? 'Ελέγξτε Παροχή / Συστήματα (προαιρετικά) και πατήστε Δημιουργία.'
                  : 'Adjust Supply / Systems if needed, then click Generate below.'}
              </span>
            </li>
            <li>
              <strong>{isEl ? '3. Έλεγχος Κατόψεων CAD' : '3. Inspect & Edit Floorplans'}</strong>
              <span>{isEl ? 'E-100..E-104 & Χάρτης Φωτισμού 2D' : 'E-100..E-104 & 2D Lux Heatmap'}</span>
            </li>
            <li>
              <strong>{isEl ? '4. Πίνακες, BOQ & ZIP' : '4. Verify & Export EAC ZIP'}</strong>
              <span>{isEl ? 'E-201..E-301, BOQ & Η.Μ.Υ. 58.18-1' : 'E-201..E-301, BOQ & HMY 58.18-1'}</span>
            </li>
          </ol>
          <button
            type="button"
            className="btn btn-primary btn-sm"
            disabled={primaryDisabled || isSolving}
            onClick={onApplyOverrides}
          >
            {isSolving ? dict.solvingBtn : primaryButtonText || dict.generatePlansBtn}
          </button>
          {onNavigateToSetup && (
            <button
              type="button"
              className="btn btn-secondary btn-xs"
              onClick={onNavigateToSetup}
            >
              {isEl ? 'Διαχείριση Αρχείων & Επιπέδων CAD' : 'Manage Files & Layers'}
            </button>
          )}
        </div>
      )
    }
    return (
      <div className="inspector-body" id="propertyInspector">
        <div className="insp-hdr">{dict.inspectorTitle}</div>
        <p className="insp-muted">{dict.inspectorClickHint}</p>
      </div>
    )
  }

  // 1. ROOM INSPECTOR
  if (selection.kind === 'room' && selectedRoom) {
    const effType = overrides.roomTypeOverrides[selectedRoom.id] ?? selectedRoom.normalized_type
    const effCeiling =
      overrides.roomCeilingOverridesMm[selectedRoom.id] ?? selectedRoom.ceiling_height_mm
    const effRoomName = getEffectiveRoomLabel(selectedRoom, overrides, isEl)
    const roomLabelDraft = overrides.roomLabelOverrides?.[selectedRoom.id] ?? ''
    const roomDevices = spatial.devices.filter(
      (d) => d.room_id === selectedRoom.id && !overrides.deletedDeviceIds.includes(d.device_id),
    )
    const lumen = design.lumen_checks?.find((l) => l.room_id === selectedRoom.id)
    const isFocusedThisRoom = focusedRoomId === selectedRoom.id
    const isReviewedThisRoom = reviewedRoomIds.includes(selectedRoom.id)
    return (
      <div className="inspector-body" id="propertyInspector" data-inspector-kind="room">
        <div className="insp-top-row">
          <div>
            <div className="insp-kicker">
              {isEl ? 'ΧΩΡΟΣ' : 'ROOM'} · {selectedRoom.id} · {formatFloorName(selectedRoom.floor, isEl)}
            </div>
            <h3 className="insp-title">{effRoomName}</h3>
          </div>
          <button
            type="button"
            className="btn btn-secondary btn-xs"
            onClick={() => onSelect({ kind: 'none' })}
          >
            ✕
          </button>
        </div>

        {(onFocusRoom || onToggleRoomReviewed) && (
          <div className="insp-room-focus-row">
            {onFocusRoom && (
              <button
                id="btnInspFocusRoom"
                type="button"
                className={`btn btn-xs ${isFocusedThisRoom ? 'btn-accent' : 'btn-secondary'}`}
                onClick={() => onFocusRoom(isFocusedThisRoom ? null : selectedRoom.id)}
              >
                <IconRoomFocus size={12} />
                <span>
                  {isFocusedThisRoom
                    ? isEl
                      ? 'Όλοι οι Χώροι'
                      : 'Exit Room Focus'
                    : isEl
                      ? 'Εστίαση Χώρου'
                      : 'Focus Room'}
                </span>
              </button>
            )}
            {onToggleRoomReviewed && (
              <button
                id="btnInspRoomReviewed"
                type="button"
                className={`btn btn-xs ${isReviewedThisRoom ? 'btn-accent' : 'btn-secondary'}`}
                aria-pressed={isReviewedThisRoom}
                onClick={() => onToggleRoomReviewed(selectedRoom.id)}
              >
                <IconCheck size={11} />
                <span>
                  {isReviewedThisRoom
                    ? isEl
                      ? 'Ολοκληρώθηκε'
                      : 'Done'
                    : isEl
                      ? 'Σήμανση ΟΚ'
                      : 'Mark Done'}
                </span>
              </button>
            )}
          </div>
        )}

        <div className="insp-kv-grid">
          <div className="insp-kv">
            <span>{isEl ? 'Εμβαδόν' : 'Area'}</span>
            <strong className="mono">{selectedRoom.area_m2.toFixed(1)} m²</strong>
          </div>
          <div className="insp-kv">
            <span>{isEl ? 'Σημεία' : 'Devices'}</span>
            <strong className="mono">
              {roomDevices.length} {isEl ? 'σημ.' : 'pts'}
            </strong>
          </div>
          <div className="insp-kv">
            <span>{isEl ? 'Ζώνη' : 'Zone'}</span>
            <strong>
              {selectedRoom.is_wet_room
                ? isEl
                  ? 'Υγρός (Τμ. 701)'
                  : 'Wet (Sec 701)'
                : selectedRoom.is_outdoor
                  ? isEl
                    ? 'Εξωτερικός (IP65)'
                    : 'Outdoor (IP65)'
                  : isEl
                    ? 'Ξηρός Εσωτερικός'
                    : 'Dry Indoor'}
            </strong>
          </div>
        </div>

        <div className="insp-card">
          {onSetRoomLabel && (
            <>
              <label className="field-label" htmlFor="inspRoomLabelInput">
                {isEl ? 'Όνομα / Ετικέτα Χώρου' : 'Room Name / Label'}
              </label>
              <div className="insp-label-input-row">
                <input
                  id="inspRoomLabelInput"
                  type="text"
                  className="input"
                  maxLength={64}
                  placeholder={effRoomName}
                  value={roomLabelDraft}
                  onChange={(e) =>
                    onSetRoomLabel(selectedRoom.id, e.target.value || null, {
                      coalesceKey: `text:room-lbl:${selectedRoom.id}`,
                      timestampMs: Date.now(),
                    })
                  }
                />
                {roomLabelDraft && (
                  <button
                    id="btnInspRoomLabelReset"
                    type="button"
                    className="btn btn-secondary btn-xs"
                    title={isEl ? 'Επαναφορά ονόματος χώρου' : 'Reset room label'}
                    onClick={() => onSetRoomLabel(selectedRoom.id, null)}
                  >
                    ↺
                  </button>
                )}
              </div>
            </>
          )}

          <label className="field-label" htmlFor="inspRoomTypeSel">
            {dict.roomReclassifyLabel}
          </label>
          <select
            id="inspRoomTypeSel"
            className="select"
            value={effType}
            onChange={(e) => {
              const next = e.target.value as RoomType
              onSetRoomType(
                selectedRoom.id,
                next === selectedRoom.normalized_type ? null : next,
              )
            }}
          >
            {ALL_ROOM_TYPES.map((rt) => (
              <option key={rt} value={rt}>
                {formatRoomType(rt, isEl)}
              </option>
            ))}
          </select>

          <label className="field-label" htmlFor="inspRoomCeilingInput">
            {dict.roomCeilingLabel}
          </label>
          <input
            id="inspRoomCeilingInput"
            type="number"
            className="input mono"
            min={2000}
            max={12000}
            step={100}
            value={effCeiling}
            onChange={(e) => {
              const val = Number.parseFloat(e.target.value)
              if (Number.isFinite(val)) {
                onSetRoomCeiling(
                  selectedRoom.id,
                  val === selectedRoom.ceiling_height_mm ? null : val,
                )
              }
            }}
          />
        </div>

        {lumen && (
          <div className="insp-card">
            <div className="insp-card-hdr">
              <span>{isEl ? 'Φωτοτεχνία EN 12464-1' : 'EN 12464-1 Photometrics'}</span>
              <span className={`badge ${lumen.compliant ? 'b-pass' : 'b-warn'}`}>
                {lumen.compliant ? (isEl ? 'ΕΓΚΡΙΤΟ' : 'PASS') : isEl ? 'ΕΛΕΓΧΟΣ' : 'CHECK'}
              </span>
            </div>
            <div className="insp-kv-grid">
              <div className="insp-kv">
                <span>E_avg</span>
                <strong className="mono">{Math.round(lumen.achieved_lux)} lx</strong>
              </div>
              <div className="insp-kv">
                <span>{isEl ? 'Στόχος' : 'Target'}</span>
                <strong className="mono">{lumen.target_lux} lx</strong>
              </div>
              <div className="insp-kv">
                <span>U₀</span>
                <strong className="mono">
                  {lumen.uniformity_u0 !== undefined && lumen.uniformity_u0 !== null
                    ? lumen.uniformity_u0.toFixed(2)
                    : '—'}
                </strong>
              </div>
              {lumen.ugr_estimated !== undefined && lumen.ugr_estimated !== null && (
                <div className="insp-kv">
                  <span>UGR</span>
                  <strong className={`mono ${lumen.ugr_pass === false ? 'txt-err' : 'txt-ok'}`}>
                    {lumen.ugr_estimated.toFixed(1)}
                    {lumen.ugr_target ? ` / ${lumen.ugr_target}` : ''}
                  </strong>
                </div>
              )}
              {lumen.lpd_w_per_m2 !== undefined && lumen.lpd_w_per_m2 !== null && (
                <div className="insp-kv">
                  <span>LPD</span>
                  <strong className={`mono ${lumen.lpd_pass === false ? 'txt-err' : 'txt-ok'}`}>
                    {lumen.lpd_w_per_m2.toFixed(1)} W/m²
                  </strong>
                </div>
              )}
            </div>
          </div>
        )}

        {roomKb && (
          <div className="insp-card insp-kb-card" id="inspRoomKnowledgeCard">
            <div className="insp-card-hdr">
              <span>{dict.kbRoomProvisions}</span>
            </div>
            <div className="insp-kb-metrics">
              <span>
                {isEl ? 'Στόχος' : 'Target'}: {roomKb.provision.target_lux} lx (CRI ≥{' '}
                {roomKb.provision.cri_min})
              </span>
              <span>
                {isEl ? 'Ρευματοδότες' : 'Res Sockets'}: {roomKb.provision.socket_res_min}–
                {roomKb.provision.socket_res_max}
              </span>
              <span>
                {isEl ? 'Πυρανίχνευση' : 'Fire'}: {roomKb.provision.fire_detector_type}
              </span>
              <span>
                {isEl ? 'Ασφαλείας' : 'Emergency'}: {roomKb.provision.emergency_luminaire_mode}
              </span>
              {roomKb.provision.shaver_socket_required && (
                <span className="badge b-info">
                  {isEl ? 'Απαιτείται Ξυριστική SHV' : 'Shaver SHV Required'}
                </span>
              )}
            </div>
            <div className="kb-ref-tags" style={{ marginTop: '6px' }}>
              {roomKb.references.map((r) => (
                <span key={r.ref_id} className="kb-ref-pill" title={r.title}>
                  {r.ref_id}
                </span>
              ))}
            </div>
          </div>
        )}

        <div className="insp-card">
          <div className="insp-card-hdr">
            <span>
              {dict.roomDevicesHdr} ({roomDevices.length})
            </span>
          </div>
          <div className="insp-device-list">
            {roomDevices.map((d) => {
              const cktObj = d.circuit_id
                ? design.circuits.find((c) => c.spec.circuit_id === d.circuit_id)
                : undefined
              return (
                <button
                  key={d.device_id}
                  type="button"
                  className="insp-list-btn"
                  onClick={() => onSelect({ kind: 'device', deviceId: d.device_id })}
                >
                  <span>
                    <strong>{getEffectiveDeviceLabel(d, overrides, isEl)}</strong>
                    <small>{formatDeviceType(d.device_type, isEl)}</small>
                  </span>
                  <span className="mono">
                    {cktObj ? getEffectiveCircuitTag(cktObj, overrides) : (d.circuit_id ?? (isEl ? 'ΑΣΘ.' : 'ELV'))}
                  </span>
                </button>
              )
            })}
          </div>
        </div>
      </div>
    )
  }

  // 2. DEVICE INSPECTOR
  if (selection.kind === 'device') {
    const placed = spatial.devices.find((d) => d.device_id === selection.deviceId)
    const custom = overrides.customDevices.find((d) => d.device_id === selection.deviceId)
    if (!placed && !custom) {
      return (
        <div className="inspector-body" id="propertyInspector">
          <div className="insp-hdr">{dict.inspectorTitle}</div>
          <p className="insp-muted">
            {isEl ? 'Η συσκευή αφαιρέθηκε ή ανανεώθηκε.' : 'Device was removed or refreshed.'}
          </p>
        </div>
      )
    }
    const devId = placed?.device_id ?? custom?.device_id ?? ''
    const devType = placed?.device_type ?? custom?.device_type ?? ''
    const devLabelRaw = placed?.label ?? custom?.label ?? devType
    const devLabelDraft = overrides.deviceLabelOverrides?.[devId] ?? ''
    const effDevLabel =
      devLabelDraft.trim() ||
      formatSpatialDeviceLabel(devLabelRaw, isEl, Boolean(placed?.label_is_custom))
    const roomId = placed?.room_id ?? custom?.room_id ?? ''
    const movedPt = overrides.movedDevicesMm[devId]
    const xMm = movedPt ? movedPt[0] : (placed?.location_mm.x_mm ?? custom?.x_mm ?? 0)
    const yMm = movedPt ? movedPt[1] : (placed?.location_mm.y_mm ?? custom?.y_mm ?? 0)
    const effCircuit =
      overrides.deviceCircuitOverrides[devId] ?? placed?.circuit_id ?? custom?.circuit_id ?? ''
    const effCircuitObj = effCircuit
      ? design.circuits.find((c) => c.spec.circuit_id === effCircuit)
      : undefined
    const effCircuitLabel = effCircuitObj
      ? getEffectiveCircuitTag(effCircuitObj, overrides)
      : effCircuit
    const roomObj = design.building.rooms.find((r) => r.id === roomId)

    return (
      <div className="inspector-body" id="propertyInspector" data-inspector-kind="device">
        <div className="insp-top-row">
          <div>
            <div className="insp-kicker">
              {isEl ? 'ΣΥΣΚΕΥΗ' : 'DEVICE'} · {devId}{' '}
              {custom ? (isEl ? '(ΠΡΟΣΘΗΚΗ)' : '(CUSTOM)') : ''}
            </div>
            <h3 className="insp-title">{effDevLabel}</h3>
          </div>
          <button
            type="button"
            className="btn btn-secondary btn-xs"
            onClick={() => onSelect({ kind: 'none' })}
          >
            ✕
          </button>
        </div>

        <div className="insp-kv-grid">
          <div className="insp-kv">
            <span>{isEl ? 'Τύπος' : 'Type'}</span>
            <strong>{formatDeviceType(devType, isEl)}</strong>
          </div>
          <div className="insp-kv">
            <span>{isEl ? 'Ύψος (ΔΑΠ.)' : 'AFFL'}</span>
            <strong className="mono">
              +{(placed?.mounting_height_mm ?? custom?.mounting_height_mm ?? 1200).toFixed(0)} mm
            </strong>
          </div>
          <div className="insp-kv">
            <span>IP</span>
            <strong className="mono">{placed?.ip_rating ?? 'IP20'}</strong>
          </div>
          <div className="insp-kv">
            <span>{isEl ? 'Συντεταγμένες (mm)' : 'Coords (mm)'}</span>
            <strong className="mono">
              {Math.round(xMm)}, {Math.round(yMm)}
            </strong>
          </div>
        </div>

        {roomObj && (
          <button
            type="button"
            className="insp-list-btn"
            onClick={() => onSelect({ kind: 'room', roomId: roomObj.id })}
          >
            <span>
              {isEl ? 'Χώρος:' : 'Room:'}{' '}
              <strong>{getEffectiveRoomLabel(roomObj, overrides, isEl)}</strong> (
              {formatFloorName(roomObj.floor, isEl)})
            </span>
            <span>→</span>
          </button>
        )}

        <div className="insp-card">
          {onSetDeviceLabel && (
            <>
              <label className="field-label" htmlFor="inspDeviceLabelInput">
                {isEl ? 'Όνομα / Ετικέτα Στοιχείου' : 'Item Label / Name'}
              </label>
              <div className="insp-label-input-row">
                <input
                  id="inspDeviceLabelInput"
                  type="text"
                  className="input"
                  maxLength={48}
                  placeholder={effDevLabel}
                  value={devLabelDraft}
                  onChange={(e) =>
                    onSetDeviceLabel(devId, e.target.value || null, {
                      coalesceKey: `text:dev-lbl:${devId}`,
                      timestampMs: Date.now(),
                    })
                  }
                />
                {devLabelDraft && (
                  <button
                    id="btnInspDeviceLabelReset"
                    type="button"
                    className="btn btn-secondary btn-xs"
                    title={isEl ? 'Επαναφορά ετικέτας' : 'Reset item label'}
                    onClick={() => onSetDeviceLabel(devId, null)}
                  >
                    ↺
                  </button>
                )}
              </div>
            </>
          )}

          <label className="field-label" htmlFor="inspDeviceCircuitSel">
            {dict.deviceCircuitLabel}
          </label>
          <select
            id="inspDeviceCircuitSel"
            className="select"
            value={effCircuit}
            onChange={(e) => {
              const val = e.target.value
              onReassignDeviceCircuit(devId, val || null)
            }}
          >
            <option value="">{isEl ? 'Αυτόματη ανάθεση' : 'Auto-assign'}</option>
            {design.circuits.map((c) => (
              <option key={c.spec.circuit_id} value={c.spec.circuit_id}>
                {getEffectiveCircuitTag(c, overrides)} ({c.phase}) —{' '}
                {getEffectiveCircuitDesc(c, overrides, isEl)}
              </option>
            ))}
          </select>

          {layerState && onSetDeviceLayer && (() => {
            const defaultLayerId = resolveDefaultDeviceLayerId(devType)
            const assignedLayerId = overrides.deviceLayerOverrides[devId] ?? ''
            const effectiveLayerId = assignedLayerId || defaultLayerId
            const defaultLayer = layerState.layers.find((l) => l.id === defaultLayerId)
            return (
              <div style={{ marginTop: '8px' }} id="inspDeviceLayerBox">
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: '6px',
                  }}
                >
                  <label className="field-label" htmlFor="inspDeviceLayerSel" style={{ margin: 0 }}>
                    {isEl ? 'Επίπεδο CAD (Layer)' : 'CAD Layer'}
                  </label>
                  {onIsolateLayer && (
                    <button
                      type="button"
                      id="inspBtnIsolateLayer"
                      className={`btn btn-xs ${layerState.isolatedLayerId === effectiveLayerId ? 'btn-accent' : 'btn-secondary'}`}
                      title={
                        isEl
                          ? 'Απομόνωση αυτού του επιπέδου CAD (LAYISO)'
                          : 'Isolate this CAD layer (LAYISO)'
                      }
                      onClick={() => onIsolateLayer(effectiveLayerId)}
                    >
                      <IconIsolate size={11} />{' '}
                      {layerState.isolatedLayerId === effectiveLayerId
                        ? isEl
                          ? 'Επαναφ.'
                          : 'Uniso'
                        : isEl
                          ? 'Απομ.'
                          : 'Solo'}
                    </button>
                  )}
                </div>
                <select
                  id="inspDeviceLayerSel"
                  className="select mono"
                  style={{ marginTop: '4px' }}
                  value={assignedLayerId}
                  onChange={(e) => {
                    const val = e.target.value
                    onSetDeviceLayer(devId, val && val !== defaultLayerId ? val : null)
                  }}
                >
                  <option value="">
                    {isEl
                      ? `Αυτόματο (${defaultLayer?.code ?? defaultLayerId})`
                      : `Auto (${defaultLayer?.code ?? defaultLayerId})`}
                  </option>
                  {layerState.layers.map((lyr) => (
                    <option key={lyr.id} value={lyr.id}>
                      {lyr.code} — {isEl ? lyr.labelEl : lyr.labelEn}
                    </option>
                  ))}
                </select>
              </div>
            )
          })()}

          {onSetSwitchGroup && SWITCH_GROUP_DEVICES.has(devType) && (
            <div style={{ marginTop: '8px' }}>
              <label className="field-label" htmlFor="inspDeviceSwitchGroup">
                {isEl ? 'Ομάδα Διακόπτη (a/b/c)' : 'Switch Group (a/b/c)'}
              </label>
              <select
                id="inspDeviceSwitchGroup"
                className="select mono"
                value={overrides.switchGroupOverrides[devId] ?? placed?.switch_group ?? ''}
                onChange={(e) => {
                  const val = e.target.value
                  onSetSwitchGroup(devId, val === (placed?.switch_group ?? '') ? null : val || null)
                }}
              >
                <option value="">
                  {isEl
                    ? `Αυτόματο (${placed?.switch_group || 'a'})`
                    : `Auto (${placed?.switch_group || 'a'})`}
                </option>
                <option value="a">a</option>
                <option value="b">b</option>
                <option value="c">c</option>
                <option value="a,b">a,b (2-Gang)</option>
                <option value="a,b,c">a,b,c (3-Gang)</option>
              </select>
            </div>
          )}

          {onSetDeviceRotation && (() => {
            const ovrAng = overrides.deviceRotationOverridesDeg[devId]
            const isManualAng =
              ovrAng !== undefined ||
              custom?.wall_angle_deg !== undefined ||
              Boolean(placed?.rotation_is_manual)
            const curAng = Math.round(
              (((ovrAng ?? custom?.wall_angle_deg ?? placed?.wall_angle_deg ?? 0) % 360) + 360) % 360,
            )
            const stepRot = (delta: number) => {
              const next = (((curAng + delta) % 360) + 360) % 360
              onSetDeviceRotation(devId, next)
            }
            return (
              <div style={{ marginTop: '10px' }} id="inspDeviceOrientationBox">
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: '6px',
                  }}
                >
                  <label className="field-label" htmlFor="inspDeviceAngleInput" style={{ margin: 0 }}>
                    {isEl ? 'Προσανατολισμός Συμβόλου' : 'Symbol Orientation'}
                  </label>
                  <span className="mono" style={{ fontSize: '10.5px', color: isManualAng ? '#0c5ca8' : '#64748b' }}>
                    {curAng}° · {isManualAng ? (isEl ? 'Χειροκ.' : 'Manual') : isEl ? 'Αυτ. Τοίχος' : 'Auto Wall'}
                  </span>
                </div>
                <div className="insp-rot-row">
                  <button
                    type="button"
                    id="inspBtnRotCcw"
                    className="btn btn-secondary btn-xs"
                    title={isEl ? 'Περιστροφή 90° αριστερά (Q)' : 'Rotate 90° CCW (Q)'}
                    onClick={() => stepRot(90)}
                  >
                    <IconRotateCcw size={12} /> 90°
                  </button>
                  <button
                    type="button"
                    id="inspBtnRotCw"
                    className="btn btn-secondary btn-xs"
                    title={isEl ? 'Περιστροφή 90° δεξιά (E)' : 'Rotate 90° CW (E)'}
                    onClick={() => stepRot(-90)}
                  >
                    <IconRotateCw size={12} /> 90°
                  </button>
                  <button
                    type="button"
                    id="inspBtnRotFlip"
                    className="btn btn-secondary btn-xs"
                    title={isEl ? 'Αναστροφή 180° (F)' : 'Flip 180° (F)'}
                    onClick={() => stepRot(180)}
                  >
                    <IconFlip180 size={12} /> 180°
                  </button>
                  <button
                    type="button"
                    id="inspBtnRotAuto"
                    className={`btn btn-xs ${!isManualAng ? 'btn-accent' : 'btn-secondary'}`}
                    title={isEl ? 'Αυτόματος προσανατολισμός σε τοίχο (O)' : 'Auto-orient to nearest wall (O)'}
                    onClick={() => onSetDeviceRotation(devId, null)}
                  >
                    <IconSnapMagnet size={11} /> {isEl ? 'Αυτ.' : 'Auto'}
                  </button>
                </div>
                <div className="insp-rot-input-row">
                  <input
                    id="inspDeviceAngleInput"
                    type="number"
                    className="input mono"
                    min={0}
                    max={359}
                    step={15}
                    value={curAng}
                    onChange={(e) => {
                      const v = Number.parseFloat(e.target.value)
                      if (Number.isFinite(v)) {
                        onSetDeviceRotation(devId, (((v % 360) + 360) % 360))
                      }
                    }}
                  />
                  <span className="mono" style={{ fontSize: '11px', color: '#64748b', flexShrink: 0 }}>°</span>
                  {([0, 90, 180, 270] as const).map((preset) => (
                    <button
                      key={preset}
                      type="button"
                      className={`btn btn-xs ${curAng === preset && isManualAng ? 'btn-accent' : 'btn-secondary'}`}
                      onClick={() => onSetDeviceRotation(devId, preset)}
                    >
                      {preset}°
                    </button>
                  ))}
                </div>
              </div>
            )
          })()}

          <div className="insp-btn-row" style={{ marginTop: '10px' }}>
            <button
              id="btnInspMoveDevice"
              type="button"
              className="btn btn-accent btn-xs"
              style={{ flex: 1 }}
              onClick={() => {
                onJumpToDrawings()
                onStartMoveDevice(devId)
              }}
            >
              ✥ {dict.deviceMoveBtn}
            </button>
            <button
              id="btnInspDeleteDevice"
              type="button"
              className="btn btn-danger btn-xs"
              onClick={() => {
                onDeleteDevice(devId)
                onSelect({ kind: 'none' })
              }}
            >
              ✕ {dict.deviceDeleteBtn}
            </button>
          </div>
        </div>

        {effCircuit && (
          <button
            type="button"
            className="btn btn-secondary btn-xs"
            onClick={() => onSelect({ kind: 'circuit', circuitId: effCircuit })}
          >
            {isEl
              ? `Έλεγχος Κυκλώματος ${effCircuitLabel} →`
              : `Inspect Circuit ${effCircuitLabel} →`}
          </button>
        )}
      </div>
    )
  }

  // 3. CIRCUIT BS 7671 CALCULATION CARD INSPECTOR
  if (selection.kind === 'circuit') {
    const circ = design.circuits.find((c) => c.spec.circuit_id === selection.circuitId)
    if (!circ) {
      return (
        <div className="inspector-body" id="propertyInspector">
          <div className="insp-hdr">{dict.inspectorTitle}</div>
          <p className="insp-muted">
            {isEl
              ? 'Το κύκλωμα δεν βρέθηκε στον τελευταίο υπολογισμό.'
              : 'Circuit not found in latest solve.'}
          </p>
        </div>
      )
    }
    const cid = circ.spec.circuit_id
    const draft = overrides.circuitOverrides[cid] ?? {}
    const effCircTag = getEffectiveCircuitTag(circ, overrides)
    const effCircDesc = getEffectiveCircuitDesc(circ, overrides, isEl)
    const effBoardCode = getEffectiveBoardCode(
      draft.board_id ?? circ.spec.board_id ?? design.building.db_anchor?.id ?? 'DB1',
      design.din_rail_boards,
      overrides,
    )
    const boundDevices = spatial.devices.filter((d) => d.circuit_id === cid)
    const topoLabel = isEl
      ? circ.spec.topology === 'ring_final'
        ? 'ΔΑΚΤΥΛΙΟΣ'
        : 'ΑΚΤΙΝΙΚΟ'
      : (circ.spec.topology ?? 'radial').toUpperCase()

    return (
      <div className="inspector-body" id="propertyInspector" data-inspector-kind="circuit">
        <div className="insp-top-row">
          <div>
            <div className="insp-kicker">
              {effBoardCode} · {circ.board_way_ref || cid} · {topoLabel}
            </div>
            <h3 className="insp-title">
              {effCircTag} — {effCircDesc}
            </h3>
          </div>
          <button
            type="button"
            className="btn btn-secondary btn-xs"
            onClick={() => onSelect({ kind: 'none' })}
          >
            ✕
          </button>
        </div>

        <div className="insp-calc-card" id="inspCircuitCalcCard">
          <div className="insp-card-hdr">
            <span>{dict.circuitCalcHdr}</span>
            <span className={`badge ${circ.overall_pass ? 'b-pass' : 'b-fail'}`}>
              {circ.overall_pass
                ? isEl
                  ? 'ΣΥΜΜΟΡΦΩΝΕΤΑΙ'
                  : 'COMPLIANT'
                : isEl
                  ? 'ΑΠΑΙΤΕΙ ΕΛΕΓΧΟ'
                  : 'NON-COMPLIANT'}
            </span>
          </div>

          <div className="calc-row">
            <span>{isEl ? 'Ρεύμα Ib / Ασφάλεια In' : 'Design Ib / Breaker In'}</span>
            <strong className="mono">
              {circ.spec.design_current_ib_a.toFixed(2)} A / {circ.breaker_in_a} A{' '}
              {isEl ? 'Τύπου' : 'Type'} {circ.breaker_curve}
            </strong>
          </div>
          <div className="calc-row">
            <span>{isEl ? 'Καλώδιο / CPC / Σωλήνα' : 'Cable / CPC / Conduit'}</span>
            <strong className="mono">
              {circ.cable_mm2}/{circ.cpc_mm2} mm² · {circ.recommended_containment ?? '20mm PVC'}
            </strong>
          </div>
          <div className="calc-row">
            <span>{isEl ? 'Συντελεστές (Ca·Cg·Ci)' : 'Derating (Ca·Cg·Ci)'}</span>
            <strong className="mono">
              {(circ.ca ?? 1).toFixed(2)} · {(circ.cg ?? 1).toFixed(2)} ·{' '}
              {(circ.ci ?? 1).toFixed(2)}
            </strong>
          </div>
          <div className="calc-row">
            <span>{isEl ? 'Αντοχή Iz_eff ≥ Iz_req' : 'Iz_derated ≥ Iz_req'}</span>
            <strong className={`mono ${circ.thermal_pass === false ? 'txt-err' : 'txt-ok'}`}>
              {circ.iz_derated_a.toFixed(1)} A ≥ {circ.required_iz_a.toFixed(1)} A
            </strong>
          </div>
          <div className="calc-row">
            <span>
              {isEl ? 'Πτώση Τάσης' : 'Voltage Drop'} (L={circ.spec.length_m.toFixed(1)}m)
            </span>
            <strong className={`mono ${circ.voltage_drop_pass === false ? 'txt-err' : 'txt-ok'}`}>
              {circ.voltage_drop_pct.toFixed(2)}% (≤ {circ.spec.vd_limit_pct ?? 5}%)
            </strong>
          </div>
          <div className="calc-row">
            <span>
              {circ.earth_fault_method === 'TT_RCD'
                ? isEl
                  ? 'Τάση Επαφής TT'
                  : 'TT Touch Voltage'
                : isEl
                  ? 'Βρόχος Σφάλματος Zs'
                  : 'Earth Loop Zs'}
            </span>
            <strong className={`mono ${circ.earth_fault_pass === false ? 'txt-err' : 'txt-ok'}`}>
              {circ.earth_fault_method === 'TT_RCD' &&
              circ.tt_touch_voltage_v !== undefined &&
              circ.tt_touch_voltage_v !== null
                ? `${circ.tt_touch_voltage_v.toFixed(1)} V ≤ 50 V`
                : `${(circ.zs_ohm ?? 0).toFixed(2)} Ω ≤ ${(circ.zs_max_ohm ?? 0).toFixed(2)} Ω`}
            </strong>
          </div>
          {circ.cpc_min_mm2 !== undefined && (
            <div className="calc-row">
              <span>{isEl ? 'Αδιαβατικό CPC S_min' : 'Adiabatic CPC S_min'}</span>
              <strong className="mono">
                {circ.cpc_min_mm2.toFixed(2)} mm² ≤ {circ.cpc_mm2} mm²
              </strong>
            </div>
          )}
        </div>

        <div className="insp-card">
          <div className="insp-card-hdr">
            <span>{dict.circuitOverridesHdr}</span>
          </div>

          <label className="field-label" htmlFor="inspCircTagInput">
            {isEl ? 'Κωδικός / Ετικέτα Κυκλώματος' : 'Circuit Tag / Code'}
          </label>
          <div className="insp-label-input-row">
            <input
              id="inspCircTagInput"
              type="text"
              className="input mono"
              maxLength={20}
              placeholder={circ.cyprus_short_tag || cid}
              value={draft.custom_tag ?? ''}
              onChange={(e) =>
                onPatchCircuit(
                  cid,
                  { custom_tag: e.target.value || undefined },
                  { coalesceKey: `text:ckt-tag:${cid}`, timestampMs: Date.now() },
                )
              }
            />
            {draft.custom_tag && (
              <button
                type="button"
                className="btn btn-secondary btn-xs"
                title={isEl ? 'Επαναφορά κωδικού κυκλώματος' : 'Reset circuit tag'}
                onClick={() => onPatchCircuit(cid, { custom_tag: undefined })}
              >
                ↺
              </button>
            )}
          </div>

          <label className="field-label" htmlFor="inspCircDescInput">
            {isEl ? 'Όνομα / Περιγραφή Κυκλώματος' : 'Circuit Name / Description'}
          </label>
          <div className="insp-label-input-row" style={{ marginBottom: '6px' }}>
            <input
              id="inspCircDescInput"
              type="text"
              className="input"
              maxLength={160}
              placeholder={effCircDesc}
              value={draft.description ?? ''}
              onChange={(e) =>
                onPatchCircuit(
                  cid,
                  { description: e.target.value || undefined },
                  { coalesceKey: `text:ckt-desc:${cid}`, timestampMs: Date.now() },
                )
              }
            />
            {draft.description && (
              <button
                type="button"
                className="btn btn-secondary btn-xs"
                title={isEl ? 'Επαναφορά περιγραφής' : 'Reset circuit description'}
                onClick={() => onPatchCircuit(cid, { description: undefined })}
              >
                ↺
              </button>
            )}
          </div>

          <div className="row2">
            <div>
              <label className="field-label" htmlFor="inspCircPhase">
                {isEl ? 'Φάση' : 'Phase'}
              </label>
              <select
                id="inspCircPhase"
                className="select"
                value={draft.phase ?? circ.phase}
                disabled={circ.phase === '3P'}
                onChange={(e) =>
                  onPatchCircuit(cid, {
                    phase:
                      e.target.value === circ.phase
                        ? undefined
                        : (e.target.value as 'L1' | 'L2' | 'L3'),
                  })
                }
              >
                {circ.phase === '3P' ? (
                  <option value="3P">3P</option>
                ) : (
                  <>
                    <option value="L1">L1</option>
                    <option value="L2">L2</option>
                    <option value="L3">L3</option>
                  </>
                )}
              </select>
            </div>
            <div>
              <label className="field-label" htmlFor="inspCircCg">
                {isEl ? 'Ομαδοποίηση Cg' : 'Grouping Cg'}
              </label>
              <input
                id="inspCircCg"
                type="number"
                className="input mono"
                min={1}
                max={12}
                value={draft.grouping_count ?? circ.spec.grouping_count}
                onChange={(e) => {
                  const v = Number.parseInt(e.target.value, 10)
                  if (Number.isFinite(v) && v >= 1) {
                    onPatchCircuit(cid, {
                      grouping_count: v === circ.spec.grouping_count ? undefined : v,
                    })
                  }
                }}
              />
            </div>
          </div>

          <div className="row2">
            <div>
              <label className="field-label" htmlFor="inspCircBreaker">
                {isEl ? 'Ασφάλεια In (A)' : 'Breaker In (A)'}
              </label>
              <select
                id="inspCircBreaker"
                className="select mono"
                value={draft.breaker_in_a ?? ''}
                onChange={(e) =>
                  onPatchCircuit(cid, {
                    breaker_in_a: e.target.value ? Number.parseInt(e.target.value, 10) : undefined,
                  })
                }
              >
                <option value="">
                  {isEl ? `Αυτόματο (${circ.breaker_in_a}A)` : `Auto (${circ.breaker_in_a}A)`}
                </option>
                {STANDARD_BREAKERS.map((a) => (
                  <option key={a} value={a}>
                    {a} A
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="field-label" htmlFor="inspCircCurve">
                {isEl ? 'Καμπύλη' : 'Curve'}
              </label>
              <select
                id="inspCircCurve"
                className="select"
                value={draft.breaker_curve ?? ''}
                onChange={(e) =>
                  onPatchCircuit(cid, {
                    breaker_curve: (e.target.value || undefined) as 'B' | 'C' | 'D' | undefined,
                  })
                }
              >
                <option value="">
                  {isEl ? `Αυτόματο (${circ.breaker_curve})` : `Auto (${circ.breaker_curve})`}
                </option>
                <option value="B">{isEl ? 'Τύπος B' : 'Type B'}</option>
                <option value="C">{isEl ? 'Τύπος C' : 'Type C'}</option>
                <option value="D">{isEl ? 'Τύπος D' : 'Type D'}</option>
              </select>
            </div>
          </div>

          <div className="row2">
            <div>
              <label className="field-label" htmlFor="inspCircCable">
                {isEl ? 'Καλώδιο (mm²)' : 'Cable (mm²)'}
              </label>
              <select
                id="inspCircCable"
                className="select mono"
                value={draft.cable_mm2 ?? ''}
                onChange={(e) =>
                  onPatchCircuit(cid, {
                    cable_mm2: e.target.value ? Number.parseFloat(e.target.value) : undefined,
                  })
                }
              >
                <option value="">
                  {isEl ? `Αυτόματο (${circ.cable_mm2}mm²)` : `Auto (${circ.cable_mm2}mm²)`}
                </option>
                {STANDARD_CABLES.map((mm2) => (
                  <option key={mm2} value={mm2}>
                    {mm2} mm²
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="field-label" htmlFor="inspCircLen">
                {isEl ? 'Μήκος (m)' : 'Length (m)'}
              </label>
              <input
                id="inspCircLen"
                type="number"
                className="input mono"
                step="0.5"
                min={1}
                placeholder={circ.spec.length_m.toFixed(1)}
                value={draft.length_m ?? ''}
                onChange={(e) => {
                  const v = Number.parseFloat(e.target.value)
                  onPatchCircuit(cid, { length_m: Number.isFinite(v) && v > 0 ? v : undefined })
                }}
              />
            </div>
          </div>

          <div className="row2" style={{ marginTop: '6px' }}>
            <div>
              <label className="field-label" htmlFor="inspCircBoard">
                {isEl ? 'Πίνακας' : 'Board'}
              </label>
              <select
                id="inspCircBoard"
                className="select mono"
                value={draft.board_id ?? circ.spec.board_id ?? design.building.db_anchor?.id ?? 'DB1'}
                onChange={(e) => {
                  const next = e.target.value
                  const curBid = circ.spec.board_id ?? design.building.db_anchor?.id ?? 'DB1'
                  onPatchCircuit(cid, { board_id: next === curBid ? undefined : next })
                }}
              >
                {Array.from(
                  new Set([
                    design.building.db_anchor?.id ?? 'DB1',
                    ...(design.building.sub_boards?.map((b) => b.board_id) ?? []),
                    ...overrides.customSubBoards.map((b) => b.board_id),
                    circ.spec.board_id ?? 'DB1',
                  ]),
                ).map((bid) => (
                  <option key={bid} value={bid}>
                    {getEffectiveBoardCode(bid, design.din_rail_boards, overrides)}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="field-label" htmlFor="inspCircLoadW">
                {isEl ? 'Φορτίο (W)' : 'Load (W)'}
              </label>
              <input
                id="inspCircLoadW"
                type="number"
                className="input mono"
                min={50}
                step={100}
                placeholder={String(Math.round(circ.spec.connected_load_w ?? 0))}
                value={draft.connected_load_w ?? ''}
                onChange={(e) => {
                  const v = Number.parseFloat(e.target.value)
                  onPatchCircuit(cid, {
                    connected_load_w: Number.isFinite(v) && v > 0 ? v : undefined,
                  })
                }}
              />
            </div>
          </div>

          <div className="row2" style={{ marginTop: '6px' }}>
            <div>
              <label className="field-label" htmlFor="inspCircMethod">
                {isEl ? 'Μέθοδος (App. 4)' : 'Method (App. 4)'}
              </label>
              <select
                id="inspCircMethod"
                className="select"
                value={draft.installation_method ?? ''}
                onChange={(e) =>
                  onPatchCircuit(cid, {
                    installation_method: (e.target.value || undefined) as
                      | InstallationMethod
                      | undefined,
                  })
                }
              >
                <option value="">
                  {isEl
                    ? `Αυτόματο (${circ.spec.installation_method ?? 'B'})`
                    : `Auto (${circ.spec.installation_method ?? 'B'})`}
                </option>
                {(['A', 'B', 'C', 'D', 'E', 'F'] as InstallationMethod[]).map((m) => (
                  <option key={m} value={m}>
                    Method {m}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="field-label" htmlFor="inspCircInsulation">
                {isEl ? 'Μόνωση' : 'Insulation'}
              </label>
              <select
                id="inspCircInsulation"
                className="select"
                value={draft.insulation_type ?? ''}
                onChange={(e) =>
                  onPatchCircuit(cid, {
                    insulation_type: (e.target.value || undefined) as InsulationType | undefined,
                  })
                }
              >
                <option value="">
                  {isEl
                    ? `Αυτόματο (${circ.insulation_type ?? 'pvc_70c'})`
                    : `Auto (${circ.insulation_type ?? 'pvc_70c'})`}
                </option>
                <option value="pvc_70c">PVC 70°C</option>
                <option value="xlpe_90c">XLPE/SWA 90°C</option>
                <option value="fp_cwz">FP200 CWZ (BS 6387)</option>
              </select>
            </div>
          </div>

          <div className="row2" style={{ marginTop: '6px' }}>
            <div>
              <label className="field-label" htmlFor="inspCircMaterial">
                {isEl ? 'Αγωγός' : 'Conductor'}
              </label>
              <select
                id="inspCircMaterial"
                className="select"
                value={draft.conductor_material ?? ''}
                onChange={(e) =>
                  onPatchCircuit(cid, {
                    conductor_material: (e.target.value || undefined) as
                      | ConductorMaterial
                      | undefined,
                  })
                }
              >
                <option value="">
                  {isEl
                    ? `Αυτόματο (${circ.conductor_material === 'aluminium' ? 'Al' : 'Cu'})`
                    : `Auto (${circ.conductor_material === 'aluminium' ? 'Al' : 'Cu'})`}
                </option>
                <option value="copper">Copper (Cu)</option>
                <option value="aluminium">Aluminium (Al)</option>
              </select>
            </div>
            <div>
              <label className="field-label" htmlFor="inspCircParallel">
                {isEl ? 'Παράλληλοι' : 'Parallel Runs'}
              </label>
              <select
                id="inspCircParallel"
                className="select mono"
                value={draft.parallel_runs ?? ''}
                onChange={(e) =>
                  onPatchCircuit(cid, {
                    parallel_runs: e.target.value ? Number.parseInt(e.target.value, 10) : undefined,
                  })
                }
              >
                <option value="">
                  {isEl
                    ? `Αυτόματο (${circ.parallel_runs ?? 1}×)`
                    : `Auto (${circ.parallel_runs ?? 1}×)`}
                </option>
                {[1, 2, 3, 4].map((n) => (
                  <option key={n} value={n}>
                    {n}×
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="row2" style={{ marginTop: '6px' }}>
            <div>
              <label className="field-label" htmlFor="inspCircMotorStart">
                {isEl ? 'Εκκίνηση Κινητήρα' : 'Motor Start'}
              </label>
              <select
                id="inspCircMotorStart"
                className="select"
                value={draft.motor_starting_mode ?? ''}
                onChange={(e) =>
                  onPatchCircuit(cid, {
                    motor_starting_mode: (e.target.value || undefined) as
                      | MotorStartingMode
                      | undefined,
                  })
                }
              >
                <option value="">
                  {isEl
                    ? `Αυτόματο (${circ.spec.motor_starting_mode ?? 'none'})`
                    : `Auto (${circ.spec.motor_starting_mode ?? 'none'})`}
                </option>
                <option value="none">None (1.0×)</option>
                <option value="dol">DOL (6.0×)</option>
                <option value="soft_start">Soft-Start (3.0×)</option>
                <option value="vfd_inverter">VFD / Inverter (1.5×)</option>
                <option value="vvvf_lift">VVVF Lift (2.0×)</option>
              </select>
            </div>
            <div>
              <label className="field-label" htmlFor="inspCircHarmonic">
                {isEl ? '3η Αρμονική (%)' : '3rd Harmonic (%)'}
              </label>
              <input
                id="inspCircHarmonic"
                type="number"
                className="input mono"
                min={0}
                max={100}
                step={5}
                placeholder={String(circ.spec.harmonic_3rd_pct ?? 0)}
                value={draft.harmonic_3rd_pct ?? ''}
                onChange={(e) => {
                  const v = Number.parseFloat(e.target.value)
                  onPatchCircuit(cid, {
                    harmonic_3rd_pct: Number.isFinite(v) && v >= 0 ? Math.min(100, v) : undefined,
                  })
                }}
              />
            </div>
          </div>

          {onDeleteCircuit && (
            <div className="insp-btn-row" style={{ marginTop: '10px' }}>
              <button
                id="btnInspDeleteCircuit"
                type="button"
                className="btn btn-danger btn-xs"
                style={{ flex: 1 }}
                onClick={() => {
                  onDeleteCircuit(cid)
                  onSelect({ kind: 'none' })
                }}
              >
                ✕ {isEl ? 'Διαγραφή Κυκλώματος' : 'Delete Circuit'}
              </button>
            </div>
          )}
        </div>

        <div className="insp-btn-row">
          <button
            type="button"
            className="btn btn-accent btn-xs"
            style={{ flex: 1 }}
            onClick={onJumpToDrawings}
          >
            {dict.highlightOnPlan}
          </button>
          <button
            type="button"
            className="btn btn-secondary btn-xs"
            style={{ flex: 1 }}
            onClick={onJumpToSld}
          >
            {dict.viewOnSld}
          </button>
        </div>

        {boundDevices.length > 0 && (
          <div className="insp-card">
            <div className="insp-card-hdr">
              <span>
                {isEl ? 'Συνδεδεμένες Συσκευές' : 'Connected Devices'} ({boundDevices.length})
              </span>
            </div>
            <div className="insp-device-list">
              {boundDevices.slice(0, 12).map((d) => (
                <button
                  key={d.device_id}
                  type="button"
                  className="insp-list-btn"
                  onClick={() => onSelect({ kind: 'device', deviceId: d.device_id })}
                >
                  <span>{getEffectiveDeviceLabel(d, overrides, isEl)}</span>
                  <span className="mono">{d.room_id}</span>
                </button>
              ))}
            </div>
          </div>
        )}
      </div>
    )
  }

  // 4. EDITABLE BOARD INSPECTOR
  if (selection.kind === 'board') {
    return (
      <BoardInspectorPanel
        boardId={selection.boardId}
        isEl={isEl}
        design={design}
        overrides={overrides}
        onSelect={onSelect}
        onPatchBoard={onPatchBoard}
        onPatchCircuit={onPatchCircuit}
        onResetBoard={onResetBoard}
        onReorderBoardCircuits={onReorderBoardCircuits}
        onDeleteSubBoard={onDeleteSubBoard}
        onAddCustomCircuit={onAddCustomCircuit}
        onDeleteCircuit={onDeleteCircuit}
        onRelocateBoard={onRelocateBoard}
        onOpenBoardSld={onOpenBoardSld}
      />
    )
  }

  // 5. DEFAULT PROJECT OVERVIEW
  const blockers = design.review_flags.filter((f) => f.severity === 'blocker')
  const warnings = design.review_flags.filter((f) => f.severity === 'warning')
  const topFlags = [...blockers, ...warnings].slice(0, 6)
  const luxOk = design.lumen_checks?.filter((l) => l.compliant).length ?? 0
  const luxTot = design.lumen_checks?.length ?? 0

  return (
    <div className="inspector-body" id="propertyInspector" data-inspector-kind="overview">
      <div className="insp-hdr">{dict.inspectorOverview}</div>
      <p className="insp-muted">{dict.inspectorClickHint}</p>

      {pendingEditsCount > 0 && (
        <button
          type="button"
          className="btn btn-primary btn-xs"
          style={{ width: '100%' }}
          onClick={onApplyOverrides}
        >
          ✓ {dict.applyOverrides} ({pendingEditsCount})
        </button>
      )}

      <div className="insp-kv-grid">
        <div className="insp-kv">
          <span>{isEl ? 'Χώροι' : 'Rooms'}</span>
          <strong className="mono">{design.building.rooms.length}</strong>
        </div>
        <div className="insp-kv">
          <span>{isEl ? 'Σημεία' : 'Devices'}</span>
          <strong className="mono">{spatial.devices.length}</strong>
        </div>
        <div className="insp-kv">
          <span>{isEl ? 'Κυκλώματα' : 'Circuits'}</span>
          <strong className="mono">{design.circuits.length}</strong>
        </div>
        <div className="insp-kv">
          <span>{isEl ? 'Φωτισμός (Lux)' : 'Lux Pass'}</span>
          <strong className="mono">
            {luxOk}/{luxTot}
          </strong>
        </div>
      </div>

      <div className="insp-card">
        <div className="insp-card-hdr">
          <span>{dict.quickActionsHdr}</span>
        </div>
        <div className="insp-qa-list">
          <button type="button" className="insp-qa-btn" onClick={onQuickAddSymbol}>
            <span>＋ {dict.qaAddSymbol}</span>
            <span>→</span>
          </button>
          <button type="button" className="insp-qa-btn" onClick={onQuickViewHeatmap}>
            <span>☀ {dict.qaViewHeatmap}</span>
            <span>→</span>
          </button>
          <button type="button" className="insp-qa-btn" onClick={onQuickMeasureRuler}>
            <span>⌖ {dict.qaMeasureRuler}</span>
            <span>→</span>
          </button>
          <button type="button" className="insp-qa-btn" onClick={onQuickViewExport}>
            <span>⬇ {dict.qaViewDeliverables}</span>
            <span>→</span>
          </button>
        </div>
      </div>

      {design.din_rail_boards && design.din_rail_boards.length > 0 && (
        <div className="insp-card">
          <div className="insp-card-hdr">
            <span>{dict.dinBoardsLabel}</span>
          </div>
          <div className="insp-device-list">
            {design.din_rail_boards.map((b) => {
              const pct = Math.min(100, Math.round((b.total_modules_used / Math.max(b.total_modules_capacity, 1)) * 100))
              const customLabel = overrides.boardOverrides?.[b.board_id]?.display_name ?? b.display_name
              return (
                <button
                  key={b.board_id}
                  type="button"
                  className="insp-board-row"
                  onClick={() => onSelect({ kind: 'board', boardId: b.board_id })}
                >
                  <div className="insp-board-top">
                    <strong>
                      {b.board_id}
                      {customLabel ? ` · ${customLabel}` : ''}
                    </strong>
                    <span className="mono">
                      {b.total_modules_used}/{b.total_modules_capacity}M ({b.spare_pct.toFixed(0)}%{' '}
                      {isEl ? 'εφεδρ.' : 'spare'})
                    </span>
                  </div>
                  <div className="phase-track">
                    <div
                      className="phase-fill"
                      style={{
                        width: `${pct}%`,
                        background: pct > 85 ? 'var(--warn-border)' : 'var(--accent)',
                      }}
                    />
                  </div>
                </button>
              )
            })}
          </div>
        </div>
      )}

      {topFlags.length > 0 && (
        <div className="insp-card">
          <div className="insp-card-hdr">
            <span>
              {isEl
                ? `Ενεργές Επισημάνσεις (${blockers.length}Κ / ${warnings.length}Π)`
                : `Active Review Flags (${blockers.length}B / ${warnings.length}W)`}
            </span>
          </div>
          <div className="insp-flag-list">
            {topFlags.map((fl, i) => (
              <div key={`${fl.code}-${i}`} className="insp-flag-item">
                <div style={{ display: 'flex', alignItems: 'center', gap: '5px', flexWrap: 'wrap' }}>
                  <span className={`badge ${fl.severity === 'blocker' ? 'b-fail' : 'b-warn'}`}>
                    {formatSeverity(fl.severity, isEl)}
                  </span>
                  <strong style={{ fontSize: '11px', overflowWrap: 'anywhere' }}>{fl.code}</strong>
                </div>
                <p>{formatReviewFlagMessage(fl.code, fl.message, isEl)}</p>
                <div style={{ display: 'flex', gap: '6px' }}>
                  {fl.circuit_id && (
                    <button
                      type="button"
                      className="btn btn-secondary btn-xs"
                      onClick={() =>
                        onSelect({ kind: 'circuit', circuitId: fl.circuit_id as string })
                      }
                    >
                      {isEl ? `Έλεγχος ${fl.circuit_id}` : `Inspect ${fl.circuit_id}`}
                    </button>
                  )}
                  <button
                    type="button"
                    className="btn btn-secondary btn-xs"
                    onClick={() =>
                      onSearchKnowledge(
                        fl.regulation_ref || fl.standard_ref || fl.code.replace(/_/g, ' '),
                      )
                    }
                  >
                    {isEl ? 'Κανονισμοί' : 'KB Lookup'}
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}

export const PropertyInspector = memo(PropertyInspectorImpl)
