import { useState } from 'react'
import { EditableLabelInput, NumericDraftInput } from './EditableFieldInputs'
import {
  formatFloorName,
  getEffectiveBoardCode,
  getEffectiveBoardName,
  getEffectiveCircuitDesc,
  getEffectiveCircuitTag,
} from '../i18n/labels'
import type {
  BoardIpRating,
  BoardMountingMode,
  BoardOverrideDraft,
  BoardSpdMode,
  CadOverridesState,
  CadSelection,
  CircuitOverrideDraft,
  ConductorMaterial,
  CustomCircuitDraft,
  InstallationMethod,
  InsulationType,
  SolvePreviewEnvelope,
} from '../types/cyelec'

const ISOLATOR_RATINGS_A = [32, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630]
const SUBMAIN_BREAKERS_A = [16, 20, 25, 32, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400]
const SUBMAIN_CABLES_MM2 = [2.5, 4, 6, 10, 16, 25, 35, 50, 70, 95, 120, 150, 185, 240]

const ROLE_LABELS: Record<string, { en: string; el: string }> = {
  main: { en: 'Main Board', el: 'Κύριος Πίνακας' },
  meter_bank: { en: 'EAC Meter Bank', el: 'Συστοιχία Μετρητών ΑΗΚ' },
  secondary_floor: { en: 'Sub-Board', el: 'Υποπίνακας Ορόφου' },
  secondary_pool: { en: 'Pool Sub-DB', el: 'Πίνακας Πισίνας' },
  secondary_eps: { en: 'EPS Backup DB', el: 'Πίνακας Εφεδρείας EPS' },
  secondary_ev: { en: 'EV Sub-DB', el: 'Πίνακας Φόρτισης EV' },
  secondary_functional: { en: 'Functional SDB', el: 'Λειτουργικός Υποπίνακας' },
}

export interface BoardInspectorPanelProps {
  boardId: string
  isEl: boolean
  design: SolvePreviewEnvelope['result']['design']
  overrides: CadOverridesState
  onSelect: (sel: CadSelection) => void
  onPatchBoard?: (
    boardId: string,
    patch: Partial<BoardOverrideDraft>,
    opts?: { coalesceKey?: string; timestampMs?: number },
  ) => void
  onPatchCircuit?: (
    circuitId: string,
    patch: Partial<CircuitOverrideDraft>,
    opts?: { coalesceKey?: string; timestampMs?: number },
  ) => void
  onResetBoard?: (boardId: string) => void
  onReorderBoardCircuits?: (boardId: string, circuitOrder: string[]) => void
  onDeleteSubBoard?: (boardId: string) => void
  onAddCustomCircuit?: (circuit: CustomCircuitDraft) => void
  onDeleteCircuit?: (circuitId: string) => void
  onRelocateBoard?: (boardId: string) => void
  onOpenBoardSld?: (boardId: string) => void
}

export function BoardInspectorPanel({
  boardId,
  isEl,
  design,
  overrides,
  onSelect,
  onPatchBoard,
  onPatchCircuit,
  onResetBoard,
  onReorderBoardCircuits,
  onDeleteSubBoard,
  onAddCustomCircuit,
  onDeleteCircuit,
  onRelocateBoard,
  onOpenBoardSld,
}: BoardInspectorPanelProps) {
  const [addCktOpen, setAddCktOpen] = useState(false)
  const [editingCktId, setEditingCktId] = useState<string | null>(null)
  const [cktId, setCktId] = useState('')
  const [cktDesc, setCktDesc] = useState('')
  const [cktLoadW, setCktLoadW] = useState('2000')
  const [ckt3P, setCkt3P] = useState(false)

  const mainDbId = design.building.db_anchor?.id ?? 'DB1'
  const isMainBoard = boardId === mainDbId
  const board = design.din_rail_boards?.find((b) => b.board_id === boardId)
  const subBoardSpec = design.building.sub_boards?.find((sb) => sb.board_id === boardId)
  const customSubSpec = overrides.customSubBoards.find((sb) => sb.board_id === boardId)
  const solvedSubMain = design.sub_mains?.find((sm) => sm.board_id === boardId)
  const bOv: BoardOverrideDraft = overrides.boardOverrides?.[boardId] ?? {}
  const hasBoardOverride = Object.keys(bOv).length > 0

  const isRemovableSubBoard =
    !isMainBoard &&
    (Boolean(subBoardSpec) || Boolean(customSubSpec)) &&
    board?.board_role !== 'secondary_pool' &&
    board?.board_role !== 'secondary_eps' &&
    board?.board_role !== 'secondary_ev'

  const isSubBoardWithFeeder =
    !isMainBoard && (Boolean(subBoardSpec) || Boolean(customSubSpec) || Boolean(solvedSubMain))

  const allBoardIds = Array.from(
    new Set([
      mainDbId,
      ...(design.building.sub_boards?.map((sb) => sb.board_id) ?? []),
      ...(design.din_rail_boards?.map((b) => b.board_id) ?? []),
      ...overrides.customSubBoards.map((sb) => sb.board_id),
    ]),
  ).filter((id) => !overrides.deletedSubBoardIds.includes(id))

  const parentCandidates = allBoardIds.filter((id) => id !== boardId)

  // Resolve circuits belonging to this board (respecting pending circuit board_id reassignments & deletes)
  const rawBoardCircuits = design.circuits.filter((c) => {
    if (overrides.deletedCircuitIds.includes(c.spec.circuit_id)) return false
    const effBid =
      overrides.circuitOverrides[c.spec.circuit_id]?.board_id ??
      c.spec.board_id ??
      mainDbId
    return effBid === boardId
  })

  // Apply explicit circuit_order so ↑/↓ arrows reflect immediately even before server round-trip
  const orderedCircuits = (() => {
    const order = bOv.circuit_order
    if (!order || order.length === 0) return rawBoardCircuits
    const rank = new Map(order.map((cid, idx) => [cid, idx]))
    return [...rawBoardCircuits].sort((a, b) => {
      const ra = rank.get(a.spec.circuit_id) ?? 100_000
      const rb = rank.get(b.spec.circuit_id) ?? 100_000
      return ra - rb
    })
  })()

  const handleMoveCircuit = (index: number, delta: -1 | 1) => {
    if (!onReorderBoardCircuits) return
    const target = index + delta
    if (target < 0 || target >= orderedCircuits.length) return
    const ids = orderedCircuits.map((c) => c.spec.circuit_id)
    const curId = ids[index]
    const targetId = ids[target]
    if (curId === undefined || targetId === undefined) return
    ids[index] = targetId
    ids[target] = curId
    onReorderBoardCircuits(boardId, ids)
  }

  const handleCreateCircuit = () => {
    if (!onAddCustomCircuit) return
    const loadW = Math.max(100, Number.parseFloat(cktLoadW) || 2000)
    const cleanId =
      cktId.trim() || `C${design.circuits.length + overrides.customCircuits.length + 1}`
    const cleanDesc = cktDesc.trim() || (isEl ? 'Νέο Κύκλωμα Πίνακα' : 'Custom Board Circuit')
    onAddCustomCircuit({
      circuit_id: cleanId,
      board_id: boardId,
      description: cleanDesc,
      category: 'other',
      topology: 'radial',
      connected_load_w: loadW,
      diversity_factor: 1.0,
      power_factor: 0.95,
      is_three_phase: ckt3P,
      length_m: 18,
      installation_method: 'B',
      insulation_type: 'pvc_70c',
      conductor_material: 'copper',
      parallel_runs: 1,
      motor_starting_mode: 'none',
      harmonic_3rd_pct: 0,
      preferred_curve: ckt3P ? 'C' : 'B',
      rcd_protected: true,
      rcd_idn_ma: 30,
    })
    setCktId('')
    setCktDesc('')
    setAddCktOpen(false)
  }

  const patch = (
    p: Partial<BoardOverrideDraft>,
    opts?: { coalesceKey?: string; timestampMs?: number },
  ) => (opts ? onPatchBoard?.(boardId, p, opts) : onPatchBoard?.(boardId, p))

  const effShortLabel = getEffectiveBoardCode(boardId, design.din_rail_boards, overrides)
  const effDisplayName = getEffectiveBoardName(boardId, design.din_rail_boards, overrides)
  const effFloor = bOv.floor ?? subBoardSpec?.floor ?? customSubSpec?.floor ?? board?.floor ?? 'GF'
  const effParent =
    bOv.parent_board_id ??
    subBoardSpec?.parent_board_id ??
    customSubSpec?.parent_board_id ??
    board?.parent_board_id ??
    mainDbId
  const effIs3P =
    bOv.is_three_phase ??
    subBoardSpec?.is_three_phase ??
    customSubSpec?.is_three_phase ??
    solvedSubMain?.is_three_phase ??
    true
  const effSubmainLen =
    bOv.submain_length_m ??
    subBoardSpec?.submain_length_m ??
    customSubSpec?.submain_length_m ??
    solvedSubMain?.length_m ??
    12
  const effSubmainMethod: InstallationMethod =
    bOv.installation_method ??
    subBoardSpec?.installation_method ??
    customSubSpec?.installation_method ??
    solvedSubMain?.installation_method ??
    'C'
  const effSubmainMat: ConductorMaterial =
    bOv.conductor_material ??
    subBoardSpec?.conductor_material ??
    customSubSpec?.conductor_material ??
    solvedSubMain?.conductor_material ??
    'copper'
  const effSubmainIns: InsulationType | '' =
    bOv.insulation_type ?? solvedSubMain?.insulation_type ?? ''

  const roleMeta = ROLE_LABELS[board?.board_role ?? (isMainBoard ? 'main' : 'secondary_floor')]
  const roleLabel = roleMeta ? (isEl ? roleMeta.el : roleMeta.en) : board?.board_role ?? ''

  const phaseLoads = board?.phase_loads_a

  return (
    <div className="inspector-body" id="propertyInspector" data-inspector-kind="board">
      {/* Header */}
      <div className="insp-top-row">
        <div>
          <div className="insp-kicker">
            {roleLabel.toUpperCase()} · {formatFloorName(effFloor, isEl)}
            {effShortLabel !== boardId ? ` · ${boardId}` : ''}
          </div>
          <h3 className="insp-title">
            {effShortLabel}
            {effDisplayName && effDisplayName !== effShortLabel ? ` — ${effDisplayName}` : ''}
          </h3>
        </div>
        <button
          type="button"
          className="btn btn-secondary btn-xs"
          onClick={() => onSelect({ kind: 'none' })}
          title={isEl ? 'Κλείσιμο' : 'Close'}
        >
          ✕
        </button>
      </div>

      {/* Quick Board Action Bar */}
      <div className="insp-board-actions">
        {onRelocateBoard && (
          <button
            type="button"
            id="btnInspRelocateBoard"
            className="btn btn-secondary btn-xs"
            onClick={() => onRelocateBoard(boardId)}
            title={
              isEl
                ? 'Μετακίνηση πίνακα στην κάτοψη με αυτόματη επαναδρομολόγηση σωληνώσεων'
                : 'Relocate board on floorplan with automatic conduit re-routing'
            }
          >
            {isEl ? 'Μετακίνηση' : 'Relocate'}
          </button>
        )}
        {onOpenBoardSld && (
          <button
            type="button"
            id="btnInspBoardSld"
            className="btn btn-secondary btn-xs"
            onClick={() => onOpenBoardSld(boardId)}
          >
            SLD
          </button>
        )}
        {hasBoardOverride && onResetBoard && (
          <button
            type="button"
            id="btnInspResetBoard"
            className="btn btn-secondary btn-xs"
            onClick={() => onResetBoard(boardId)}
            title={isEl ? 'Επαναφορά προεπιλογών πίνακα' : 'Reset all overrides for this board'}
          >
            ↺ {isEl ? 'Επαναφορά' : 'Reset'}
          </button>
        )}
        {isRemovableSubBoard && onDeleteSubBoard && (
          <button
            type="button"
            id="btnInspDeleteBoard"
            className="btn btn-danger-outline btn-xs"
            onClick={() => {
              onDeleteSubBoard(boardId)
              onSelect({ kind: 'none' })
            }}
          >
            {isEl ? 'Διαγραφή' : 'Delete'}
          </button>
        )}
      </div>

      {/* Live IEC 61439 Telemetry Card */}
      {board && (
        <div className="insp-card">
          <div className="insp-kv-grid">
            <div className="insp-kv">
              <span>{isEl ? 'Θέσεις DIN' : 'DIN Modules'}</span>
              <strong className="mono">
                {board.total_modules_used}/{board.total_modules_capacity}M
              </strong>
            </div>
            <div className="insp-kv">
              <span>{isEl ? 'Εφεδρεία' : 'Spare'}</span>
              <strong className="mono">{board.spare_pct.toFixed(0)}%</strong>
            </div>
            <div className="insp-kv">
              <span>{isEl ? 'Θερμικός' : 'Thermal'}</span>
              <span className={`badge ${board.thermal_pass ? 'b-pass' : 'b-fail'}`}>
                {board.power_dissipation_w !== undefined &&
                board.max_enclosure_dissipation_w !== undefined
                  ? `${board.power_dissipation_w.toFixed(0)}/${board.max_enclosure_dissipation_w.toFixed(0)}W`
                  : board.thermal_pass
                    ? isEl
                      ? 'ΕΓΚΡΙΤΟ'
                      : 'PASS'
                    : isEl
                      ? 'ΕΛΕΓΧΟΣ'
                      : 'CHECK'}
              </span>
            </div>
            <div className="insp-kv">
              <span>{isEl ? 'Επιλεκτικότητα' : 'Selectivity'}</span>
              <span className={`badge ${board.selectivity_pass ? 'b-pass' : 'b-warn'}`}>
                {board.selectivity_pass ? (isEl ? 'ΕΓΚΡΙΤΟ' : 'PASS') : isEl ? 'ΕΛΕΓΧΟΣ' : 'CHECK'}
              </span>
            </div>
            {board.busbar_rating_a !== undefined && (
              <div className="insp-kv">
                <span>{isEl ? 'Ζυγός' : 'Busbar'}</span>
                <strong className="mono">{board.busbar_rating_a}A Cu</strong>
              </div>
            )}
            {board.ip_rating && (
              <div className="insp-kv">
                <span>IP / IK</span>
                <strong className="mono">{board.ip_rating}</strong>
              </div>
            )}
          </div>
          {phaseLoads && (
            <div className="insp-muted mono" style={{ marginTop: '5px', fontSize: '11px' }}>
              L1: {(phaseLoads.L1 ?? 0).toFixed(1)}A · L2: {(phaseLoads.L2 ?? 0).toFixed(1)}A · L3:{' '}
              {(phaseLoads.L3 ?? 0).toFixed(1)}A
            </div>
          )}
          {board.enclosure_spec && (
            <div className="insp-muted" style={{ marginTop: '4px' }}>
              {board.enclosure_spec}
            </div>
          )}
        </div>
      )}

      {/* 1. Identity & Hierarchy */}
      <div className="insp-card">
        <div className="insp-card-hdr">
          <span>{isEl ? '1. Ταυτότητα & Ιεραρχία' : '1. Identity & Hierarchy'}</span>
          {hasBoardOverride && (
            <span className="badge b-warn">{isEl ? 'Τροποποιημένος' : 'Modified'}</span>
          )}
        </div>

        <label className="field-label" htmlFor="inspBoardShortLabel">
          {isEl ? 'Κωδικός / Ετικέτα Πίνακα' : 'Board Tag / Code'}
        </label>
        <div className="insp-label-input-row">
          <EditableLabelInput
            id="inspBoardShortLabel"
            className="input mono"
            maxLength={20}
            defaultValue={boardId}
            overrideValue={bOv.short_label}
            onCommit={(val) =>
              patch(
                { short_label: val ?? undefined },
                { coalesceKey: `text:board-short:${boardId}`, timestampMs: Date.now() },
              )
            }
          />
          {bOv.short_label && (
            <button
              type="button"
              className="btn btn-secondary btn-xs"
              title={isEl ? 'Επαναφορά κωδικού' : 'Reset board tag'}
              onClick={() => patch({ short_label: undefined })}
            >
              ↺
            </button>
          )}
        </div>

        <label className="field-label" htmlFor="inspBoardDisplayName">
          {isEl ? 'Όνομα / Περιγραφή Πίνακα' : 'Board Display Name'}
        </label>
        <div className="insp-label-input-row">
          <EditableLabelInput
            id="inspBoardDisplayName"
            className="input"
            maxLength={48}
            defaultValue={board?.display_name ?? ''}
            placeholder={isEl ? 'π.χ. Κύριος Πίνακας Ισογείου' : 'e.g. Ground Floor Main Panel'}
            overrideValue={bOv.display_name}
            onCommit={(val) =>
              patch(
                { display_name: val ?? undefined },
                { coalesceKey: `text:board-name:${boardId}`, timestampMs: Date.now() },
              )
            }
          />
          {bOv.display_name && (
            <button
              type="button"
              className="btn btn-secondary btn-xs"
              title={isEl ? 'Επαναφορά ονόματος' : 'Reset display name'}
              onClick={() => patch({ display_name: undefined })}
            >
              ↺
            </button>
          )}
        </div>

        <div className="insp-two-col">
          <div>
            <label className="field-label" htmlFor="inspBoardFloor">
              {isEl ? 'Όροφος' : 'Floor'}
            </label>
            <input
              id="inspBoardFloor"
              type="text"
              className="input mono"
              maxLength={16}
              value={effFloor}
              onChange={(e) => patch({ floor: e.target.value || undefined })}
            />
          </div>
          {!isMainBoard && parentCandidates.length > 0 && (
            <div>
              <label className="field-label" htmlFor="inspBoardParent">
                {isEl ? 'Τροφοδοτείται από' : 'Parent Board'}
              </label>
              <select
                id="inspBoardParent"
                className="select mono"
                value={effParent}
                onChange={(e) => patch({ parent_board_id: e.target.value || undefined })}
              >
                {parentCandidates.map((pid) => (
                  <option key={pid} value={pid}>
                    {getEffectiveBoardCode(pid, design.din_rail_boards, overrides)}
                  </option>
                ))}
              </select>
            </div>
          )}
        </div>
      </div>

      {/* 2. Enclosure & DIN-Rail Layout (IEC 61439) */}
      <div className="insp-card">
        <div className="insp-card-hdr">
          <span>{isEl ? '2. Περίβλημα & Ράγες DIN' : '2. Enclosure & DIN Layout'}</span>
        </div>

        <div className="insp-two-col">
          <div>
            <label className="field-label" htmlFor="inspBoardMpr">
              {isEl ? 'Θέσεις / Ράγα' : 'Modules / Row'}
            </label>
            <select
              id="inspBoardMpr"
              className="select mono"
              value={bOv.modules_per_row ? String(bOv.modules_per_row) : ''}
              onChange={(e) => {
                const v = e.target.value ? (Number(e.target.value) as 12 | 18 | 24) : undefined
                patch({ modules_per_row: v })
              }}
            >
              <option value="">{isEl ? 'Αυτόματο' : 'Auto'}</option>
              <option value="12">12M</option>
              <option value="18">18M</option>
              <option value="24">24M</option>
            </select>
          </div>

          <div>
            <label className="field-label" htmlFor="inspBoardMinRows">
              {isEl ? 'Ελάχ. Σειρές DIN' : 'Min DIN Rows'}
            </label>
            <select
              id="inspBoardMinRows"
              className="select mono"
              value={bOv.min_rows ? String(bOv.min_rows) : ''}
              onChange={(e) => {
                const v = e.target.value ? Number(e.target.value) : undefined
                patch({ min_rows: v })
              }}
            >
              <option value="">{isEl ? 'Αυτόματο' : 'Auto'}</option>
              {[1, 2, 3, 4, 5, 6, 7, 8].map((n) => (
                <option key={n} value={String(n)}>
                  {n} {isEl ? 'σειρές' : n === 1 ? 'row' : 'rows'}
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="insp-two-col">
          <div>
            <label className="field-label" htmlFor="inspBoardIp">
              {isEl ? 'Βαθμός IP' : 'IP Rating'}
            </label>
            <select
              id="inspBoardIp"
              className="select mono"
              value={bOv.ip_rating ?? ''}
              onChange={(e) =>
                patch({
                  ip_rating: (e.target.value as BoardIpRating) || undefined,
                })
              }
            >
              <option value="">{isEl ? 'Αυτόματο' : 'Auto'}</option>
              <option value="IP40">IP40 / IK07</option>
              <option value="IP41">IP41 / IK08</option>
              <option value="IP55">IP55 / IK08</option>
              <option value="IP65">IP65 / IK09</option>
            </select>
          </div>

          <div>
            <label className="field-label" htmlFor="inspBoardMounting">
              {isEl ? 'Τοποθέτηση' : 'Mounting'}
            </label>
            <select
              id="inspBoardMounting"
              className="select"
              value={bOv.mounting ?? ''}
              onChange={(e) =>
                patch({
                  mounting: (e.target.value as BoardMountingMode) || undefined,
                })
              }
            >
              <option value="">{isEl ? 'Αυτόματο' : 'Auto'}</option>
              <option value="flush">{isEl ? 'Εντοιχισμένος' : 'Flush-Mounted'}</option>
              <option value="surface">{isEl ? 'Επίτοιχος' : 'Surface-Mounted'}</option>
              <option value="floor_standing">{isEl ? 'Επιδαπέδιος' : 'Floor-Standing'}</option>
            </select>
          </div>
        </div>

        <label className="field-label" htmlFor="inspBoardSparePct">
          {isEl ? 'Ελάχ. Εφεδρεία Χωρητικότητας (%)' : 'Min Spare Capacity (%)'}
        </label>
        <input
          id="inspBoardSparePct"
          type="number"
          className="input mono"
          min={0}
          max={50}
          step={5}
          placeholder="20"
          value={bOv.min_spare_pct !== undefined ? String(bOv.min_spare_pct) : ''}
          onChange={(e) => {
            const raw = e.target.value.trim()
            if (!raw) {
              patch({ min_spare_pct: undefined })
              return
            }
            const n = Number.parseFloat(raw)
            if (Number.isFinite(n) && n >= 0 && n <= 50) patch({ min_spare_pct: n })
          }}
        />
      </div>

      {/* 3. Protection & Incomer Switchgear */}
      <div className="insp-card">
        <div className="insp-card-hdr">
          <span>{isEl ? '3. Προστασία & Γενικός Διακόπτης' : '3. Protection & Incomer'}</span>
        </div>

        <label className="field-label" htmlFor="inspBoardProtMode">
          {isEl ? 'Τοπολογία Τελικών Κυκλωμάτων' : 'Final Circuit Protection'}
        </label>
        <select
          id="inspBoardProtMode"
          className="select"
          value={bOv.protection_mode ?? ''}
          onChange={(e) =>
            patch({
              protection_mode: (e.target.value as 'rcbo' | 'rccb_mcb') || undefined,
            })
          }
        >
          <option value="">{isEl ? 'Προεπιλογή Έργου' : 'Project Default'}</option>
          <option value="rcbo">{isEl ? 'Ανεξάρτητα RCBO 30mA' : 'Individual 30mA RCBOs'}</option>
          <option value="rccb_mcb">
            {isEl ? 'Ομαδικός ΔΔΕ (RCCB) + 1P MCB' : 'Per-Phase RCCB + 1P MCBs'}
          </option>
        </select>

        <div className="insp-two-col">
          <div>
            <label className="field-label" htmlFor="inspBoardIsolator">
              {isEl ? 'Γενικός Διακόπτης (A)' : 'Main Isolator (A)'}
            </label>
            <select
              id="inspBoardIsolator"
              className="select mono"
              value={bOv.main_isolator_a ? String(bOv.main_isolator_a) : ''}
              onChange={(e) =>
                patch({
                  main_isolator_a: e.target.value ? Number(e.target.value) : undefined,
                })
              }
            >
              <option value="">{isEl ? 'Αυτόματο' : 'Auto'}</option>
              {ISOLATOR_RATINGS_A.map((r) => (
                <option key={r} value={String(r)}>
                  {r} A
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="field-label" htmlFor="inspBoardSpdMode">
              {isEl ? 'Προστασία Υπερτάσεων (SPD)' : 'Surge Protection (SPD)'}
            </label>
            <select
              id="inspBoardSpdMode"
              className="select"
              value={bOv.spd_mode ?? ''}
              onChange={(e) =>
                patch({
                  spd_mode: (e.target.value as BoardSpdMode) || undefined,
                })
              }
            >
              <option value="">{isEl ? 'Αυτόματο (BS 7671)' : 'Auto (BS 7671)'}</option>
              <option value="type_1_2">
                {isEl ? 'Τύπος 1+2 (50kA)' : 'Type 1+2 (50kA)'}
              </option>
              <option value="type_2">
                {isEl ? 'Τύπος 2 (40kA)' : 'Type 2 (40kA)'}
              </option>
              <option value="none">{isEl ? 'Χωρίς SPD' : 'None (Disabled)'}</option>
            </select>
          </div>
        </div>
      </div>

      {/* 4. Sub-Main Feeder Overrides (Secondary / Sub-Boards) */}
      {isSubBoardWithFeeder && (
        <div className="insp-card">
          <div className="insp-card-hdr">
            <span>{isEl ? '4. Γραμμή Υποπίνακα (Sub-Main)' : '4. Sub-Main Feeder'}</span>
            {solvedSubMain && (
              <span className={`badge ${solvedSubMain.overall_pass ? 'b-pass' : 'b-fail'}`}>
                {solvedSubMain.breaker_in_a}A · {solvedSubMain.cable_mm2}mm² · ΔV{' '}
                {solvedSubMain.voltage_drop_pct.toFixed(2)}%
              </span>
            )}
          </div>

          <div className="insp-two-col">
            <div>
              <label className="field-label" htmlFor="inspBoardPhase">
                {isEl ? 'Φάσεις Παροχής' : 'Supply Phases'}
              </label>
              <select
                id="inspBoardPhase"
                className="select"
                value={effIs3P ? '3p' : '1p'}
                onChange={(e) => patch({ is_three_phase: e.target.value === '3p' })}
              >
                <option value="3p">{isEl ? 'Τριφασική (400V)' : '3-Phase (400V)'}</option>
                <option value="1p">{isEl ? 'Μονοφασική (230V)' : '1-Phase (230V)'}</option>
              </select>
            </div>

            <div>
              <label className="field-label" htmlFor="inspBoardSubmainLen">
                {isEl ? 'Μήκος Γραμμής (m)' : 'Feeder Length (m)'}
              </label>
              <NumericDraftInput
                id="inspBoardSubmainLen"
                min={1}
                max={300}
                step={0.5}
                value={effSubmainLen}
                onCommit={(n) =>
                  patch(
                    { submain_length_m: n },
                    { coalesceKey: `num:board-submain:${boardId}`, timestampMs: Date.now() },
                  )
                }
              />
            </div>
          </div>

          <div className="insp-two-col">
            <div>
              <label className="field-label" htmlFor="inspBoardSubmainMethod">
                {isEl ? 'Μέθοδος Εγκατάστασης' : 'Install Method'}
              </label>
              <select
                id="inspBoardSubmainMethod"
                className="select mono"
                value={effSubmainMethod}
                onChange={(e) =>
                  patch({ installation_method: e.target.value as InstallationMethod })
                }
              >
                {(['A', 'B', 'C', 'D', 'E', 'F'] as InstallationMethod[]).map((m) => (
                  <option key={m} value={m}>
                    Method {m}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label className="field-label" htmlFor="inspBoardSubmainMat">
                {isEl ? 'Αγωγός' : 'Conductor'}
              </label>
              <select
                id="inspBoardSubmainMat"
                className="select"
                value={effSubmainMat}
                onChange={(e) =>
                  patch({ conductor_material: e.target.value as ConductorMaterial })
                }
              >
                <option value="copper">{isEl ? 'Χαλκός (Cu)' : 'Copper (Cu)'}</option>
                <option value="aluminium">{isEl ? 'Αλουμίνιο (Al)' : 'Aluminium (Al)'}</option>
              </select>
            </div>
          </div>

          <label className="field-label" htmlFor="inspBoardSubmainIns">
            {isEl ? 'Μόνωση Καλωδίου' : 'Cable Insulation'}
          </label>
          <select
            id="inspBoardSubmainIns"
            className="select"
            value={bOv.insulation_type ?? effSubmainIns}
            onChange={(e) =>
              patch({
                insulation_type: (e.target.value as InsulationType) || undefined,
              })
            }
          >
            <option value="">{isEl ? 'Αυτόματο' : 'Auto'}</option>
            <option value="pvc_70c">PVC 70°C</option>
            <option value="xlpe_90c">XLPE/SWA 90°C</option>
            <option value="fp_cwz">FP200 CWZ (Fire-Resistant)</option>
          </select>

          <div className="insp-two-col">
            <div>
              <label className="field-label" htmlFor="inspBoardSubmainBreaker">
                {isEl ? 'Ασφάλεια Παροχής In' : 'Feeder Breaker In'}
              </label>
              <select
                id="inspBoardSubmainBreaker"
                className="select mono"
                value={bOv.submain_breaker_in_a ? String(bOv.submain_breaker_in_a) : ''}
                onChange={(e) =>
                  patch({
                    submain_breaker_in_a: e.target.value ? Number(e.target.value) : undefined,
                  })
                }
              >
                <option value="">
                  {isEl
                    ? `Αυτόματο (${solvedSubMain?.breaker_in_a ?? '—'}A)`
                    : `Auto (${solvedSubMain?.breaker_in_a ?? '—'}A)`}
                </option>
                {SUBMAIN_BREAKERS_A.map((r) => (
                  <option key={r} value={String(r)}>
                    {r} A
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label className="field-label" htmlFor="inspBoardSubmainCable">
                {isEl ? 'Διατομή Παροχής' : 'Feeder Cable mm²'}
              </label>
              <select
                id="inspBoardSubmainCable"
                className="select mono"
                value={bOv.submain_cable_mm2 ? String(bOv.submain_cable_mm2) : ''}
                onChange={(e) =>
                  patch({
                    submain_cable_mm2: e.target.value ? Number(e.target.value) : undefined,
                  })
                }
              >
                <option value="">
                  {isEl
                    ? `Αυτόματο (${solvedSubMain?.cable_mm2 ?? '—'}mm²)`
                    : `Auto (${solvedSubMain?.cable_mm2 ?? '—'}mm²)`}
                </option>
                {SUBMAIN_CABLES_MM2.map((sz) => (
                  <option key={sz} value={String(sz)}>
                    {sz} mm²
                  </option>
                ))}
              </select>
            </div>
          </div>
        </div>
      )}

      {/* 5. Outgoing Circuits & Interactive DIN-Rail Way Order */}
      <div className="insp-card">
        <div className="insp-card-hdr">
          <span>
            {isEl ? '5. Κυκλώματα & Σειρά Ράγας DIN' : '5. Circuits & DIN Way Order'} (
            {orderedCircuits.length})
          </span>
          {onAddCustomCircuit && (
            <button
              type="button"
              id="btnInspBoardAddCircuit"
              className="btn btn-secondary btn-xs"
              onClick={() => setAddCktOpen((v) => !v)}
            >
              {addCktOpen ? '✕' : isEl ? '+ Κύκλωμα' : '+ Circuit'}
            </button>
          )}
        </div>

        {addCktOpen && onAddCustomCircuit && (
          <div className="insp-inline-add" id="inspBoardAddCircuitForm">
            <div className="insp-two-col">
              <input
                type="text"
                className="input mono"
                placeholder={isEl ? 'Κωδικός (π.χ. C26)' : 'ID (e.g. C26)'}
                value={cktId}
                onChange={(e) => setCktId(e.target.value)}
              />
              <input
                type="number"
                className="input mono"
                min={100}
                max={200000}
                step={100}
                placeholder="Watts"
                value={cktLoadW}
                onChange={(e) => setCktLoadW(e.target.value)}
              />
            </div>
            <input
              type="text"
              className="input"
              placeholder={isEl ? 'Περιγραφή φορτίου' : 'Circuit load description'}
              value={cktDesc}
              onChange={(e) => setCktDesc(e.target.value)}
            />
            <div className="insp-inline-add-row">
              <label className="insp-chk-inline">
                <input
                  type="checkbox"
                  checked={ckt3P}
                  onChange={(e) => setCkt3P(e.target.checked)}
                />
                <span>{isEl ? 'Τριφασικό (3P)' : '3-Phase'}</span>
              </label>
              <button
                type="button"
                id="btnInspBoardConfirmAddCircuit"
                className="btn btn-primary btn-xs"
                onClick={handleCreateCircuit}
              >
                {isEl ? 'Προσθήκη στον Πίνακα' : 'Add to Board'}
              </button>
            </div>
          </div>
        )}

        <div className="insp-device-list">
          {orderedCircuits.map((c, idx) => {
            const cid = c.spec.circuit_id
            const cDraft = overrides.circuitOverrides[cid]
            const effTag = getEffectiveCircuitTag(c, overrides)
            const effDesc = getEffectiveCircuitDesc(c, overrides, isEl)
            const isEditing = editingCktId === cid
            const hasLabelOverride = Boolean(cDraft?.custom_tag || cDraft?.description)
            return (
              <div key={cid} className="insp-circ-order-wrap" data-board-circuit-row={cid}>
                <div className="insp-circ-order-row">
                  {onReorderBoardCircuits && (
                    <div className="insp-ord-btns">
                      <button
                        type="button"
                        className="insp-ord-btn"
                        data-move-up={cid}
                        disabled={idx === 0}
                        onClick={() => handleMoveCircuit(idx, -1)}
                        title={isEl ? 'Μετακίνηση επάνω στη ράγα DIN' : 'Move up on DIN rail'}
                      >
                        ↑
                      </button>
                      <button
                        type="button"
                        className="insp-ord-btn"
                        data-move-down={cid}
                        disabled={idx === orderedCircuits.length - 1}
                        onClick={() => handleMoveCircuit(idx, 1)}
                        title={isEl ? 'Μετακίνηση κάτω στη ράγα DIN' : 'Move down on DIN rail'}
                      >
                        ↓
                      </button>
                    </div>
                  )}
                  <button
                    type="button"
                    className="insp-list-btn insp-circ-order-main"
                    onClick={() => onSelect({ kind: 'circuit', circuitId: cid })}
                  >
                    <span>
                      <strong>{effTag}</strong>{' '}
                      <span className="insp-phase-mini">{c.phase}</span> {effDesc}
                    </span>
                    <span className="mono">{c.breaker_in_a}A</span>
                  </button>
                  {onPatchCircuit && (
                    <button
                      type="button"
                      className={`insp-ord-edit ${isEditing || hasLabelOverride ? 'is-active' : ''}`}
                      data-edit-circuit-label={cid}
                      onClick={() => setEditingCktId(isEditing ? null : cid)}
                      title={
                        isEl
                          ? 'Μετονομασία κωδικού & περιγραφής κυκλώματος'
                          : 'Rename circuit tag & description'
                      }
                      aria-label={
                        isEl ? `Μετονομασία ${cid}` : `Rename circuit ${cid}`
                      }
                    >
                      ✎
                    </button>
                  )}
                  {onDeleteCircuit && (
                    <button
                      type="button"
                      className="insp-ord-del"
                      onClick={() => onDeleteCircuit(cid)}
                      title={isEl ? `Διαγραφή ${cid}` : `Delete ${cid}`}
                    >
                      ✕
                    </button>
                  )}
                </div>
                {isEditing && onPatchCircuit && (
                  <div className="insp-circ-edit-box" data-board-circuit-editor={cid}>
                    <div className="insp-circ-edit-grid">
                      <div>
                        <label className="field-label" htmlFor={`boardCktTag_${cid}`}>
                          {isEl ? 'Κωδικός Θέσης' : 'Way Tag'}
                        </label>
                        <input
                          id={`boardCktTag_${cid}`}
                          data-board-circuit-tag={cid}
                          type="text"
                          className="input mono"
                          maxLength={20}
                          placeholder={c.cyprus_short_tag || cid}
                          value={cDraft?.custom_tag ?? ''}
                          onChange={(e) =>
                            onPatchCircuit(
                              cid,
                              { custom_tag: e.target.value || undefined },
                              { coalesceKey: `text:ckt-tag:${cid}`, timestampMs: Date.now() },
                            )
                          }
                        />
                      </div>
                      <div>
                        <label className="field-label" htmlFor={`boardCktDesc_${cid}`}>
                          {isEl ? 'Όνομα / Περιγραφή' : 'Circuit Name / Desc'}
                        </label>
                        <input
                          id={`boardCktDesc_${cid}`}
                          data-board-circuit-desc={cid}
                          type="text"
                          className="input"
                          maxLength={160}
                          placeholder={effDesc}
                          value={cDraft?.description ?? ''}
                          onChange={(e) =>
                            onPatchCircuit(
                              cid,
                              { description: e.target.value || undefined },
                              { coalesceKey: `text:ckt-desc:${cid}`, timestampMs: Date.now() },
                            )
                          }
                        />
                      </div>
                    </div>
                    <div className="insp-circ-edit-actions">
                      {hasLabelOverride && (
                        <button
                          type="button"
                          className="btn btn-secondary btn-xs"
                          data-board-circuit-reset={cid}
                          onClick={() =>
                            onPatchCircuit(cid, { custom_tag: undefined, description: undefined })
                          }
                        >
                          ↺ {isEl ? 'Επαναφορά' : 'Reset'}
                        </button>
                      )}
                      <button
                        type="button"
                        className="btn btn-secondary btn-xs"
                        onClick={() => setEditingCktId(null)}
                      >
                        ✓ {isEl ? 'ΟΚ' : 'Done'}
                      </button>
                    </div>
                  </div>
                )}
              </div>
            )
          })}
          {orderedCircuits.length === 0 && (
            <div className="insp-muted">
              {isEl
                ? 'Κανένα τελικό κύκλωμα σε αυτόν τον πίνακα. Πατήστε "+ Κύκλωμα" για προσθήκη.'
                : 'No final circuits on this board yet. Click "+ Circuit" to add one.'}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
