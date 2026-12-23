import { memo, useMemo, useState } from 'react'
import type { I18nDict } from '../i18n'
import {
  formatFloorName,
  formatRoomType,
  getEffectiveBoardCode,
  getEffectiveBoardName,
  getEffectiveCircuitDesc,
  getEffectiveCircuitTag,
  getEffectiveRoomLabel,
} from '../i18n/labels'
import type {
  CadOverridesState,
  CadSelection,
  ConductorMaterial,
  CustomCircuitDraft,
  CustomSubBoardDraft,
  InstallationMethod,
  InsulationType,
  MotorStartingMode,
  SolvePreviewEnvelope,
} from '../types/cyelec'
import { IconRoomFocus } from './CadIcons'

interface ModelTreePanelProps {
  dict: I18nDict
  uiLang?: 'en' | 'el'
  data: SolvePreviewEnvelope | null
  selection: CadSelection
  roomTypeOverrides: Record<string, string>
  overrides?: CadOverridesState
  focusedRoomId?: string | null
  reviewedRoomIds?: string[]
  onFocusRoom?: (roomId: string | null) => void
  onSelect: (sel: CadSelection) => void
  onJumpToDrawings: () => void
  onJumpToSld: () => void
  onAddCustomSubBoard?: (sb: CustomSubBoardDraft) => void
  onDeleteSubBoard?: (boardId: string) => void
  onAddCustomCircuit?: (c: CustomCircuitDraft) => void
  onDeleteCircuit?: (circuitId: string) => void
}

interface LoadPreset {
  key: string
  labelEn: string
  labelEl: string
  circuitIdPrefix: string
  description: string
  connectedLoadW: number
  isThreePhase: boolean
  method: InstallationMethod
  insulation: InsulationType
  motorStart: MotorStartingMode
  curve: 'B' | 'C' | 'D'
  harmonicPct: number
}

const CYPRUS_LOAD_PRESETS: LoadPreset[] = [
  {
    key: 'custom',
    labelEn: 'Custom Load',
    labelEl: 'Προσαρμοσμένο Φορτίο',
    circuitIdPrefix: 'C-CUST',
    description: 'Custom Dedicated Circuit',
    connectedLoadW: 3000,
    isThreePhase: false,
    method: 'B',
    insulation: 'pvc_70c',
    motorStart: 'none',
    curve: 'B',
    harmonicPct: 0,
  },
  {
    key: 'spa',
    labelEn: 'Spa / Jacuzzi 7.2 kW 3P',
    labelEl: 'Τζακούζι / Spa 7.2 kW 3Φ',
    circuitIdPrefix: 'C-SPA',
    description: 'Outdoor Hydro-Spa / Jacuzzi 3P',
    connectedLoadW: 7200,
    isThreePhase: true,
    method: 'D',
    insulation: 'xlpe_90c',
    motorStart: 'soft_start',
    curve: 'C',
    harmonicPct: 0,
  },
  {
    key: 'sauna',
    labelEn: 'Sauna Heater 9.0 kW 3P',
    labelEl: 'Σάουνα 9.0 kW 3Φ',
    circuitIdPrefix: 'C-SAUNA',
    description: 'Electric Sauna Heater 3P',
    connectedLoadW: 9000,
    isThreePhase: true,
    method: 'C',
    insulation: 'xlpe_90c',
    motorStart: 'none',
    curve: 'B',
    harmonicPct: 0,
  },
  {
    key: 'pool_pump',
    labelEn: 'Pool / Borehole Pump 2.2 kW DOL',
    labelEl: 'Αντλία Πισίνας / Γεώτρησης 2.2 kW',
    circuitIdPrefix: 'C-PUMP',
    description: 'Pool Filtration / Borehole Pump',
    connectedLoadW: 2200,
    isThreePhase: false,
    method: 'D',
    insulation: 'xlpe_90c',
    motorStart: 'dol',
    curve: 'C',
    harmonicPct: 0,
  },
  {
    key: 'ups',
    labelEn: 'Server Rack UPS 4.5 kW 3P',
    labelEl: 'UPS Εξυπηρετητών 4.5 kW 3Φ',
    circuitIdPrefix: 'C-UPS',
    description: 'Server Rack Online UPS 3P',
    connectedLoadW: 4500,
    isThreePhase: true,
    method: 'E',
    insulation: 'xlpe_90c',
    motorStart: 'none',
    curve: 'C',
    harmonicPct: 25,
  },
  {
    key: 'ev22',
    labelEn: 'EV Wallbox 22 kW 3P',
    labelEl: 'Φορτιστής EV 22 kW 3Φ',
    circuitIdPrefix: 'C-EV',
    description: 'Mode 3 EV Wallbox Charger 22 kW 3P',
    connectedLoadW: 22000,
    isThreePhase: true,
    method: 'C',
    insulation: 'xlpe_90c',
    motorStart: 'none',
    curve: 'C',
    harmonicPct: 0,
  },
]

const PHASE_DOT_COLOR: Record<string, string> = {
  L1: '#8B4513',
  L2: '#1e293b',
  L3: '#64748b',
  '3P': '#1b365d',
}

function ModelTreePanelImpl({
  dict,
  uiLang = 'en',
  data,
  selection,
  roomTypeOverrides,
  overrides,
  focusedRoomId = null,
  reviewedRoomIds = [],
  onFocusRoom,
  onSelect,
  onJumpToDrawings,
  onJumpToSld,
  onAddCustomSubBoard,
  onDeleteSubBoard,
  onAddCustomCircuit,
  onDeleteCircuit,
}: ModelTreePanelProps) {
  const isEl = uiLang === 'el'
  const [query, setQuery] = useState('')
  const [collapsedFloors, setCollapsedFloors] = useState<Record<string, boolean>>({})
  const [collapsedBoards, setCollapsedBoards] = useState<Record<string, boolean>>({})
  const [addMode, setAddMode] = useState<'none' | 'board' | 'circuit'>('none')

  // Inline custom sub-board form state
  const [sbId, setSbId] = useState('SDB-SPA')
  const [sbFloor, setSbFloor] = useState('GF')
  const [sbLengthM, setSbLengthM] = useState('15')
  const [sbMethod, setSbMethod] = useState<InstallationMethod>('C')
  const [sbMat, setSbMat] = useState<ConductorMaterial>('copper')
  const [sb3P, setSb3P] = useState(true)

  // Inline custom circuit form state
  const [cPreset, setCPreset] = useState('spa')
  const [cId, setCId] = useState('C-SPA1')
  const [cBoard, setCBoard] = useState('')
  const [cDesc, setCDesc] = useState('Outdoor Hydro-Spa / Jacuzzi 3P')
  const [cWatts, setCWatts] = useState('7200')
  const [cLenM, setCLenM] = useState('22')
  const [c3P, setC3P] = useState(true)
  const [cMethod, setCMethod] = useState<InstallationMethod>('D')
  const [cIns, setCIns] = useState<InsulationType>('xlpe_90c')
  const [cMat, setCMat] = useState<ConductorMaterial>('copper')
  const [cMotor, setCMotor] = useState<MotorStartingMode>('soft_start')
  const [cCurve, setCCurve] = useState<'B' | 'C' | 'D'>('C')
  const [cHarm, setCHarm] = useState('0')

  const design = data?.result.design
  const spatial = data?.result.spatial
  const q = query.trim().toLowerCase()

  const mainBoardId = design?.building.db_anchor?.id ?? 'DB1'
  const deletedBoards = useMemo(
    () => new Set(overrides?.deletedSubBoardIds ?? []),
    [overrides?.deletedSubBoardIds],
  )
  const deletedCircuits = useMemo(
    () => new Set(overrides?.deletedCircuitIds ?? []),
    [overrides?.deletedCircuitIds],
  )
  const customSubBoards = useMemo(
    () => overrides?.customSubBoards ?? [],
    [overrides?.customSubBoards],
  )
  const customCircuits = useMemo(
    () => overrides?.customCircuits ?? [],
    [overrides?.customCircuits],
  )

  const availableBoardIds = useMemo(() => {
    const ids = new Set<string>()
    if (design) {
      for (const c of design.circuits) {
        const bid = c.spec.board_id ?? mainBoardId
        if (!deletedBoards.has(bid)) ids.add(bid)
      }
      for (const sb of design.building.sub_boards ?? []) {
        if (!deletedBoards.has(sb.board_id)) ids.add(sb.board_id)
      }
      if (ids.size === 0) ids.add(mainBoardId)
    }
    for (const csb of customSubBoards) ids.add(csb.board_id)
    return Array.from(ids)
  }, [design, mainBoardId, deletedBoards, customSubBoards])

  const roomsByFloor = useMemo(() => {
    const map = new Map<string, NonNullable<typeof design>['building']['rooms']>()
    for (const r of design?.building.rooms ?? []) {
      const effType = roomTypeOverrides[r.id] ?? r.normalized_type
      const effTypeEl = formatRoomType(effType, true).toLowerCase()
      const effRoomLbl = getEffectiveRoomLabel(r, overrides, isEl).toLowerCase()
      if (
        q &&
        !r.raw_label.toLowerCase().includes(q) &&
        !effRoomLbl.includes(q) &&
        !r.id.toLowerCase().includes(q) &&
        !effType.toLowerCase().includes(q) &&
        !effTypeEl.includes(q) &&
        !r.floor.toLowerCase().includes(q)
      ) {
        continue
      }
      const list = map.get(r.floor) ?? []
      list.push(r)
      map.set(r.floor, list)
    }
    return Array.from(map.entries())
  }, [design, isEl, overrides, q, roomTypeOverrides])

  const deviceCountByRoom = useMemo(() => {
    const counts = new Map<string, number>()
    const deletedDevs = new Set(overrides?.deletedDeviceIds ?? [])
    for (const d of spatial?.devices ?? []) {
      if (deletedDevs.has(d.device_id)) continue
      counts.set(d.room_id, (counts.get(d.room_id) ?? 0) + 1)
    }
    for (const cd of overrides?.customDevices ?? []) {
      if (cd.room_id) {
        counts.set(cd.room_id, (counts.get(cd.room_id) ?? 0) + 1)
      }
    }
    return counts
  }, [spatial, overrides?.deletedDeviceIds, overrides?.customDevices])

  const lumenByRoom = useMemo(() => {
    const map = new Map<string, { achieved: number; target: number; compliant: boolean }>()
    for (const lc of design?.lumen_checks ?? []) {
      map.set(lc.room_id, {
        achieved: lc.achieved_lux,
        target: lc.target_lux,
        compliant: lc.compliant,
      })
    }
    return map
  }, [design])

  const circuitsByBoard = useMemo(() => {
    const map = new Map<string, NonNullable<typeof design>['circuits']>()
    for (const csb of customSubBoards) {
      map.set(csb.board_id, [])
    }
    for (const c of design?.circuits ?? []) {
      const cid = c.spec.circuit_id
      if (deletedCircuits.has(cid)) continue
      const bid = overrides?.circuitOverrides[cid]?.board_id ?? c.spec.board_id ?? mainBoardId
      if (deletedBoards.has(bid)) continue
      const effTag = getEffectiveCircuitTag(c, overrides).toLowerCase()
      const effDesc = getEffectiveCircuitDesc(c, overrides, isEl).toLowerCase()
      const effBoardCode = getEffectiveBoardCode(bid, design?.din_rail_boards, overrides).toLowerCase()
      if (
        q &&
        !cid.toLowerCase().includes(q) &&
        !effTag.includes(q) &&
        !c.spec.description.toLowerCase().includes(q) &&
        !effDesc.includes(q) &&
        !bid.toLowerCase().includes(q) &&
        !effBoardCode.includes(q) &&
        !(c.board_way_ref ?? '').toLowerCase().includes(q)
      ) {
        continue
      }
      const list = map.get(bid) ?? []
      list.push(c)
      map.set(bid, list)
    }
    return Array.from(map.entries())
  }, [design, isEl, q, mainBoardId, deletedBoards, deletedCircuits, customSubBoards, overrides])

  const applyPreset = (presetKey: string) => {
    setCPreset(presetKey)
    const p = CYPRUS_LOAD_PRESETS.find((x) => x.key === presetKey)
    if (!p) return
    const nextIdx = customCircuits.length + 1
    setCId(`${p.circuitIdPrefix}${nextIdx}`)
    setCDesc(p.description)
    setCWatts(String(p.connectedLoadW))
    setC3P(p.isThreePhase)
    setCMethod(p.method)
    setCIns(p.insulation)
    setCMotor(p.motorStart)
    setCCurve(p.curve)
    setCHarm(String(p.harmonicPct))
  }

  const handleCreateSubBoard = () => {
    if (!onAddCustomSubBoard) return
    const bid = sbId.trim()
    if (!bid) return
    const len = Math.max(2, Number.parseFloat(sbLengthM) || 12)
    onAddCustomSubBoard({
      board_id: bid,
      floor: sbFloor.trim() || 'GF',
      parent_board_id: mainBoardId,
      submain_length_m: len,
      is_three_phase: sb3P,
      installation_method: sbMethod,
      conductor_material: sbMat,
    })
    setCBoard(bid)
    setAddMode('none')
  }

  const handleCreateCircuit = () => {
    if (!onAddCustomCircuit) return
    const cid = cId.trim()
    const desc = cDesc.trim()
    const watts = Number.parseFloat(cWatts)
    if (!cid || !desc || !Number.isFinite(watts) || watts <= 0) return
    const targetBoard = cBoard.trim() || availableBoardIds[0] || mainBoardId
    onAddCustomCircuit({
      circuit_id: cid,
      board_id: targetBoard,
      description: desc,
      category: 'other',
      topology: 'radial',
      connected_load_w: watts,
      diversity_factor: 1.0,
      power_factor: 0.92,
      is_three_phase: c3P,
      length_m: Math.max(2, Number.parseFloat(cLenM) || 20),
      installation_method: cMethod,
      insulation_type: cIns,
      conductor_material: cMat,
      parallel_runs: 1,
      motor_starting_mode: cMotor,
      harmonic_3rd_pct: Math.max(0, Math.min(100, Number.parseFloat(cHarm) || 0)),
      preferred_curve: cCurve,
      rcd_protected: true,
      rcd_idn_ma: 30,
    })
    setAddMode('none')
  }

  if (!design) {
    return (
      <div className="tree-empty">
        <p>{dict.inspectorClickHint}</p>
      </div>
    )
  }

  const totalVisibleCircuits =
    design.circuits.filter((c) => !deletedCircuits.has(c.spec.circuit_id)).length +
    customCircuits.length

  return (
    <div className="cad-panel-stack" id="modelTreePanel">
      <div className="tree-search-wrap">
        <input
          id="modelTreeSearch"
          type="search"
          className="input"
          placeholder={dict.treeSearchPlaceholder}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
      </div>

      <section className="tree-section" aria-label={dict.treeBuildingHdr}>
        <div className="tree-sec-hdr">
          <span>{dict.treeBuildingHdr}</span>
          <span className="tree-count">{design.building.rooms.length}</span>
        </div>
        {roomsByFloor.map(([floor, rooms]) => {
          const isCollapsed = Boolean(collapsedFloors[floor])
          const floorArea = rooms.reduce((sum, r) => sum + r.area_m2, 0)
          return (
            <div key={floor} className="tree-group">
              <button
                type="button"
                className="tree-group-btn"
                onClick={() =>
                  setCollapsedFloors((prev) => ({ ...prev, [floor]: !prev[floor] }))
                }
              >
                <span className="tree-caret">{isCollapsed ? '▸' : '▾'}</span>
                <strong>{formatFloorName(floor, isEl)}</strong>
                <span className="tree-meta">
                  {rooms.length} {isEl ? 'χώρ.' : 'rm'} · {floorArea.toFixed(0)} m²
                </span>
              </button>
              {!isCollapsed && (
                <div className="tree-items">
                  {rooms.map((room) => {
                    const active = selection.kind === 'room' && selection.roomId === room.id
                    const isFocused = focusedRoomId === room.id
                    const isReviewed = reviewedRoomIds.includes(room.id)
                    const effType = roomTypeOverrides[room.id] ?? room.normalized_type
                    const effRoomName = getEffectiveRoomLabel(room, overrides, isEl)
                    const devCount = deviceCountByRoom.get(room.id) ?? 0
                    const lux = lumenByRoom.get(room.id)
                    const isOverridden = Boolean(
                      roomTypeOverrides[room.id] || overrides?.roomLabelOverrides?.[room.id],
                    )
                    return (
                      <div
                        key={room.id}
                        className={`tree-room-item ${isFocused ? 'is-focused' : ''}`}
                      >
                        <button
                          type="button"
                          className={`tree-row ${active || isFocused ? 'active' : ''}`}
                          data-tree-room={room.id}
                          onClick={() => {
                            onSelect({ kind: 'room', roomId: room.id })
                            onJumpToDrawings()
                          }}
                          onDoubleClick={() => onFocusRoom?.(room.id)}
                          title={
                            isEl
                              ? 'Κλικ για επιλογή · Διπλό κλικ για εστίαση χώρου'
                              : 'Click to select · Double-click to focus room on floorplan'
                          }
                        >
                          <span
                            className={`tree-dot ${
                              lux ? (lux.compliant ? 'dot-ok' : 'dot-warn') : 'dot-muted'
                            }`}
                            title={lux ? `${Math.round(lux.achieved)} / ${lux.target} lx` : ''}
                          />
                          <span className="tree-row-main">
                            <span className="tree-row-title">
                              {isReviewed && (
                                <span
                                  className="tree-room-done"
                                  title={isEl ? 'Ολοκληρώθηκε' : 'Reviewed'}
                                >
                                  ✓
                                </span>
                              )}
                              {effRoomName}
                              {isOverridden && (
                                <em className="tree-edited-tag">{isEl ? 'τροπ.' : 'edited'}</em>
                              )}
                            </span>
                            <span className="tree-row-sub">
                              {formatRoomType(effType, isEl)} · {room.area_m2.toFixed(1)} m²
                            </span>
                          </span>
                          <span className="tree-pill">
                            {devCount}
                            {isEl ? ' σημ.' : 'pt'}
                          </span>
                        </button>
                        {onFocusRoom && (
                          <button
                            type="button"
                            className={`tree-room-focus-btn ${isFocused ? 'is-active' : ''}`}
                            data-focus-room-btn={room.id}
                            aria-label={
                              isFocused
                                ? isEl
                                  ? `Έξοδος εστίασης: ${effRoomName}`
                                  : `Exit focus: ${effRoomName}`
                                : isEl
                                  ? `Εστίαση χώρου: ${effRoomName}`
                                  : `Focus room: ${effRoomName}`
                            }
                            title={
                              isFocused
                                ? isEl
                                  ? 'Επιστροφή σε όλους τους χώρους'
                                  : 'Exit room focus (All Rooms)'
                                : isEl
                                  ? 'Εστίαση & απομόνωση αυτού του χώρου'
                                  : 'Focus & isolate this room'
                            }
                            onClick={() => onFocusRoom(isFocused ? null : room.id)}
                          >
                            <IconRoomFocus size={11} />
                          </button>
                        )}
                      </div>
                    )
                  })}
                </div>
              )}
            </div>
          )
        })}
      </section>

      <section className="tree-section" aria-label={dict.treeElecHdr}>
        <div className="tree-sec-hdr">
          <span>{dict.treeElecHdr}</span>
          <span className="tree-count">{totalVisibleCircuits}</span>
        </div>

        {(onAddCustomSubBoard || onAddCustomCircuit) && (
          <div className="insp-btn-row" style={{ marginBottom: '6px', gap: '4px' }}>
            {onAddCustomSubBoard && (
              <button
                id="btnAddCustomBoard"
                type="button"
                className={`btn btn-xs ${addMode === 'board' ? 'btn-primary' : 'btn-secondary'}`}
                style={{ flex: 1 }}
                onClick={() => setAddMode(addMode === 'board' ? 'none' : 'board')}
              >
                {isEl ? '+ Υποπίνακας' : '+ Sub-Board'}
              </button>
            )}
            {onAddCustomCircuit && (
              <button
                id="btnAddCustomCircuit"
                type="button"
                className={`btn btn-xs ${addMode === 'circuit' ? 'btn-primary' : 'btn-secondary'}`}
                style={{ flex: 1 }}
                onClick={() => {
                  if (addMode !== 'circuit') {
                    setCBoard((prev) => prev || availableBoardIds[0] || mainBoardId)
                  }
                  setAddMode(addMode === 'circuit' ? 'none' : 'circuit')
                }}
              >
                {isEl ? '+ Κύκλωμα' : '+ Circuit'}
              </button>
            )}
          </div>
        )}

        {addMode === 'board' && onAddCustomSubBoard && (
          <div className="insp-card" id="addCustomBoardForm" style={{ marginBottom: '8px' }}>
            <div className="insp-card-hdr">
              <span>{isEl ? 'Νέος Υποπίνακας' : 'New Sub-Board'}</span>
            </div>
            <div className="row2">
              <div>
                <label className="field-label" htmlFor="newBoardId">
                  {isEl ? 'Κωδικός' : 'Board ID'}
                </label>
                <input
                  id="newBoardId"
                  className="input mono"
                  value={sbId}
                  onChange={(e) => setSbId(e.target.value)}
                />
              </div>
              <div>
                <label className="field-label" htmlFor="newBoardFloor">
                  {isEl ? 'Όροφος' : 'Floor'}
                </label>
                <input
                  id="newBoardFloor"
                  className="input mono"
                  value={sbFloor}
                  onChange={(e) => setSbFloor(e.target.value)}
                />
              </div>
            </div>
            <div className="row2">
              <div>
                <label className="field-label" htmlFor="newBoardLen">
                  {isEl ? 'Παροχή (m)' : 'Feeder (m)'}
                </label>
                <input
                  id="newBoardLen"
                  type="number"
                  min={2}
                  max={250}
                  className="input mono"
                  value={sbLengthM}
                  onChange={(e) => setSbLengthM(e.target.value)}
                />
              </div>
              <div>
                <label className="field-label" htmlFor="newBoardMethod">
                  {isEl ? 'Μέθοδος' : 'Method'}
                </label>
                <select
                  id="newBoardMethod"
                  className="select"
                  value={sbMethod}
                  onChange={(e) => setSbMethod(e.target.value as InstallationMethod)}
                >
                  {(['A', 'B', 'C', 'D', 'E', 'F'] as InstallationMethod[]).map((m) => (
                    <option key={m} value={m}>
                      Method {m}
                    </option>
                  ))}
                </select>
              </div>
            </div>
            <div className="row2">
              <div>
                <label className="field-label" htmlFor="newBoardMat">
                  {isEl ? 'Αγωγός' : 'Material'}
                </label>
                <select
                  id="newBoardMat"
                  className="select"
                  value={sbMat}
                  onChange={(e) => setSbMat(e.target.value as ConductorMaterial)}
                >
                  <option value="copper">{isEl ? 'Cu (Χαλκός)' : 'Cu (Copper)'}</option>
                  <option value="aluminium">{isEl ? 'Al (Αλουμίνιο)' : 'Al (Aluminium)'}</option>
                </select>
              </div>
              <div style={{ display: 'flex', alignItems: 'flex-end', paddingBottom: '4px' }}>
                <label className="chk-row" style={{ fontSize: '11px' }}>
                  <input
                    type="checkbox"
                    checked={sb3P}
                    onChange={(e) => setSb3P(e.target.checked)}
                  />{' '}
                  {isEl ? 'Τριφασικός 3Φ' : '3-Phase'}
                </label>
              </div>
            </div>
            <div className="insp-btn-row" style={{ marginTop: '6px' }}>
              <button
                id="btnConfirmAddBoard"
                type="button"
                className="btn btn-primary btn-xs"
                style={{ flex: 1 }}
                onClick={handleCreateSubBoard}
              >
                {isEl ? 'Προσθήκη Πίνακα' : 'Add Sub-Board'}
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-xs"
                onClick={() => setAddMode('none')}
              >
                ✕
              </button>
            </div>
          </div>
        )}

        {addMode === 'circuit' && onAddCustomCircuit && (
          <div className="insp-card" id="addCustomCircuitForm" style={{ marginBottom: '8px' }}>
            <div className="insp-card-hdr">
              <span>{isEl ? 'Νέο Κύκλωμα / Φορτίο' : 'New Circuit / Load'}</span>
            </div>
            <label className="field-label" htmlFor="newCircPreset">
              {isEl ? 'Πρότυπο Κύπρου' : 'Cyprus Preset'}
            </label>
            <select
              id="newCircPreset"
              className="select"
              value={cPreset}
              onChange={(e) => applyPreset(e.target.value)}
            >
              {CYPRUS_LOAD_PRESETS.map((p) => (
                <option key={p.key} value={p.key}>
                  {isEl ? p.labelEl : p.labelEn}
                </option>
              ))}
            </select>
            <div className="row2">
              <div>
                <label className="field-label" htmlFor="newCircId">
                  {isEl ? 'Κωδικός' : 'Circuit ID'}
                </label>
                <input
                  id="newCircId"
                  className="input mono"
                  value={cId}
                  onChange={(e) => setCId(e.target.value)}
                />
              </div>
              <div>
                <label className="field-label" htmlFor="newCircBoard">
                  {isEl ? 'Πίνακας' : 'Board'}
                </label>
                <select
                  id="newCircBoard"
                  className="select mono"
                  value={cBoard || availableBoardIds[0] || mainBoardId}
                  onChange={(e) => setCBoard(e.target.value)}
                >
                  {availableBoardIds.map((bid) => (
                    <option key={bid} value={bid}>
                      {bid}
                    </option>
                  ))}
                </select>
              </div>
            </div>
            <label className="field-label" htmlFor="newCircDesc">
              {isEl ? 'Περιγραφή' : 'Description'}
            </label>
            <input
              id="newCircDesc"
              className="input"
              value={cDesc}
              onChange={(e) => setCDesc(e.target.value)}
            />
            <div className="row2">
              <div>
                <label className="field-label" htmlFor="newCircWatts">
                  {isEl ? 'Ισχύς (W)' : 'Load (W)'}
                </label>
                <input
                  id="newCircWatts"
                  type="number"
                  min={50}
                  step={100}
                  className="input mono"
                  value={cWatts}
                  onChange={(e) => setCWatts(e.target.value)}
                />
              </div>
              <div>
                <label className="field-label" htmlFor="newCircLen">
                  {isEl ? 'Μήκος (m)' : 'Length (m)'}
                </label>
                <input
                  id="newCircLen"
                  type="number"
                  min={2}
                  max={400}
                  className="input mono"
                  value={cLenM}
                  onChange={(e) => setCLenM(e.target.value)}
                />
              </div>
            </div>
            <div className="row2">
              <div>
                <label className="field-label" htmlFor="newCircMethod">
                  {isEl ? 'Μέθοδος' : 'Method'}
                </label>
                <select
                  id="newCircMethod"
                  className="select"
                  value={cMethod}
                  onChange={(e) => setCMethod(e.target.value as InstallationMethod)}
                >
                  {(['A', 'B', 'C', 'D', 'E', 'F'] as InstallationMethod[]).map((m) => (
                    <option key={m} value={m}>
                      Method {m}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="field-label" htmlFor="newCircIns">
                  {isEl ? 'Μόνωση' : 'Insulation'}
                </label>
                <select
                  id="newCircIns"
                  className="select"
                  value={cIns}
                  onChange={(e) => setCIns(e.target.value as InsulationType)}
                >
                  <option value="pvc_70c">PVC 70°C</option>
                  <option value="xlpe_90c">XLPE/SWA 90°C</option>
                  <option value="fp_cwz">FP200 CWZ</option>
                </select>
              </div>
            </div>
            <div className="row2">
              <div>
                <label className="field-label" htmlFor="newCircMat">
                  {isEl ? 'Αγωγός' : 'Material'}
                </label>
                <select
                  id="newCircMat"
                  className="select"
                  value={cMat}
                  onChange={(e) => setCMat(e.target.value as ConductorMaterial)}
                >
                  <option value="copper">Cu</option>
                  <option value="aluminium">Al</option>
                </select>
              </div>
              <div style={{ display: 'flex', alignItems: 'flex-end', paddingBottom: '4px' }}>
                <label className="chk-row" style={{ fontSize: '11px' }}>
                  <input
                    type="checkbox"
                    checked={c3P}
                    onChange={(e) => setC3P(e.target.checked)}
                  />{' '}
                  {isEl ? '3Φ 400V' : '3-Phase 400V'}
                </label>
              </div>
            </div>
            <div className="insp-btn-row" style={{ marginTop: '6px' }}>
              <button
                id="btnConfirmAddCircuit"
                type="button"
                className="btn btn-primary btn-xs"
                style={{ flex: 1 }}
                onClick={handleCreateCircuit}
              >
                {isEl ? 'Προσθήκη Κυκλώματος' : 'Add Circuit'}
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-xs"
                onClick={() => setAddMode('none')}
              >
                ✕
              </button>
            </div>
          </div>
        )}

        {circuitsByBoard.map(([boardId, circuits]) => {
          const isCollapsed = Boolean(collapsedBoards[boardId])
          const boardActive = selection.kind === 'board' && selection.boardId === boardId
          const isCustomBoard = customSubBoards.some((b) => b.board_id === boardId)
          const pendingBoardCircuits = customCircuits.filter((cc) => cc.board_id === boardId)
          const boardMeta = design.din_rail_boards?.find((b) => b.board_id === boardId)
          const isProtectedSecondary =
            boardMeta?.board_role === 'secondary_pool' ||
            boardMeta?.board_role === 'secondary_eps' ||
            boardMeta?.board_role === 'secondary_ev'
          const canDeleteBoard = Boolean(
            onDeleteSubBoard && boardId !== mainBoardId && !isProtectedSecondary,
          )
          const effBoardCode = getEffectiveBoardCode(boardId, design.din_rail_boards, overrides)
          const effBoardName = getEffectiveBoardName(boardId, design.din_rail_boards, overrides)
          return (
            <div key={boardId} className="tree-group">
              <div className={`tree-board-bar ${boardActive ? 'active' : ''}`}>
                <button
                  type="button"
                  className="tree-group-btn"
                  style={{ flex: 1 }}
                  onClick={() =>
                    setCollapsedBoards((prev) => ({ ...prev, [boardId]: !prev[boardId] }))
                  }
                >
                  <span className="tree-caret">{isCollapsed ? '▸' : '▾'}</span>
                  <strong>{effBoardCode}</strong>
                  {effBoardName && effBoardName !== effBoardCode && (
                    <span className="tree-meta" style={{ marginLeft: 4 }}>
                      {effBoardName}
                    </span>
                  )}
                  {isCustomBoard && (
                    <em className="tree-edited-tag">{isEl ? 'νέο' : 'new'}</em>
                  )}
                  <span className="tree-meta">
                    {circuits.length + pendingBoardCircuits.length} {isEl ? 'κυκλ.' : 'ccts'}
                  </span>
                </button>
                <button
                  type="button"
                  className="tree-inspect-mini"
                  title={isEl ? `Επιθεώρηση ${effBoardCode}` : `Inspect ${effBoardCode}`}
                  onClick={() => onSelect({ kind: 'board', boardId })}
                >
                  ⚙
                </button>
                {canDeleteBoard && (
                  <button
                    type="button"
                    className="tree-inspect-mini"
                    title={isEl ? `Διαγραφή ${effBoardCode}` : `Delete ${effBoardCode}`}
                    onClick={() => onDeleteSubBoard?.(boardId)}
                  >
                    ✕
                  </button>
                )}
              </div>
              {!isCollapsed && (
                <div className="tree-items">
                  {circuits.map((c) => {
                    const cid = c.spec.circuit_id
                    const active = selection.kind === 'circuit' && selection.circuitId === cid
                    const effTag = getEffectiveCircuitTag(c, overrides)
                    const effDesc = getEffectiveCircuitDesc(c, overrides, isEl)
                    return (
                      <div key={cid} style={{ display: 'flex', alignItems: 'stretch', gap: '2px' }}>
                        <button
                          type="button"
                          className={`tree-row ${active ? 'active' : ''}`}
                          style={{ flex: 1 }}
                          data-tree-circuit={cid}
                          onClick={() => {
                            onSelect({ kind: 'circuit', circuitId: cid })
                          }}
                          onDoubleClick={() => {
                            onSelect({ kind: 'circuit', circuitId: cid })
                            onJumpToSld()
                          }}
                        >
                          <span
                            className="tree-phase-dot"
                            style={{ background: PHASE_DOT_COLOR[c.phase] ?? '#1b365d' }}
                            title={c.phase}
                          />
                          <span className="tree-row-main">
                            <span className="tree-row-title">
                              <strong>{effTag}</strong>{' '}
                              {c.board_way_ref ? `(${c.board_way_ref})` : ''} · {effDesc}
                            </span>
                            <span className="tree-row-sub mono">
                              {c.breaker_in_a}A {c.breaker_curve} · {c.cable_mm2}mm² · ΔV{' '}
                              {c.voltage_drop_pct.toFixed(1)}%
                            </span>
                          </span>
                          <span className={`badge ${c.overall_pass ? 'b-pass' : 'b-fail'}`}>
                            {c.overall_pass ? 'OK' : isEl ? 'ΕΛΕΓΧΟΣ' : 'FAIL'}
                          </span>
                        </button>
                        {onDeleteCircuit && (
                          <button
                            type="button"
                            className="tree-inspect-mini"
                            title={isEl ? `Διαγραφή ${cid}` : `Delete ${cid}`}
                            onClick={() => onDeleteCircuit(cid)}
                          >
                            ✕
                          </button>
                        )}
                      </div>
                    )
                  })}
                  {pendingBoardCircuits.map((cc) => (
                    <div
                      key={cc.circuit_id}
                      style={{ display: 'flex', alignItems: 'stretch', gap: '2px' }}
                    >
                      <div
                        className="tree-row"
                        style={{ flex: 1, opacity: 0.9 }}
                        data-tree-custom-circuit={cc.circuit_id}
                      >
                        <span
                          className="tree-phase-dot"
                          style={{ background: cc.is_three_phase ? '#1b365d' : '#0284c7' }}
                        />
                        <span className="tree-row-main">
                          <span className="tree-row-title">
                            <strong>{cc.circuit_id}</strong>{' '}
                            <em className="tree-edited-tag">{isEl ? 'νέο' : 'pending'}</em> ·{' '}
                            {cc.description}
                          </span>
                          <span className="tree-row-sub mono">
                            {(cc.connected_load_w / 1000).toFixed(1)} kW · {cc.is_three_phase ? '3P' : '1P'} · M{cc.installation_method}
                          </span>
                        </span>
                      </div>
                      {onDeleteCircuit && (
                        <button
                          type="button"
                          className="tree-inspect-mini"
                          title={isEl ? `Αφαίρεση ${cc.circuit_id}` : `Remove ${cc.circuit_id}`}
                          onClick={() => onDeleteCircuit(cc.circuit_id)}
                        >
                          ✕
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )
        })}
      </section>
    </div>
  )
}

export const ModelTreePanel = memo(ModelTreePanelImpl)
