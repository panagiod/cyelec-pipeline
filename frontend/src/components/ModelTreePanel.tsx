import { useMemo, useState } from 'react'
import type { I18nDict } from '../i18n'
import {
  formatCircuitDescription,
  formatFloorName,
  formatRoomLabel,
  formatRoomType,
} from '../i18n/labels'
import type {
  CadSelection,
  SolvePreviewEnvelope,
} from '../types/cyelec'

interface ModelTreePanelProps {
  dict: I18nDict
  uiLang?: 'en' | 'el'
  data: SolvePreviewEnvelope | null
  selection: CadSelection
  roomTypeOverrides: Record<string, string>
  onSelect: (sel: CadSelection) => void
  onJumpToDrawings: () => void
  onJumpToSld: () => void
}

const PHASE_DOT_COLOR: Record<string, string> = {
  L1: '#8B4513',
  L2: '#1e293b',
  L3: '#64748b',
  '3P': '#1b365d',
}

export function ModelTreePanel({
  dict,
  uiLang = 'en',
  data,
  selection,
  roomTypeOverrides,
  onSelect,
  onJumpToDrawings,
  onJumpToSld,
}: ModelTreePanelProps) {
  const isEl = uiLang === 'el'
  const [query, setQuery] = useState('')
  const [collapsedFloors, setCollapsedFloors] = useState<Record<string, boolean>>({})
  const [collapsedBoards, setCollapsedBoards] = useState<Record<string, boolean>>({})

  const design = data?.result.design
  const spatial = data?.result.spatial
  const q = query.trim().toLowerCase()

  const roomsByFloor = useMemo(() => {
    const map = new Map<string, NonNullable<typeof design>['building']['rooms']>()
    for (const r of design?.building.rooms ?? []) {
      const effType = roomTypeOverrides[r.id] ?? r.normalized_type
      const effTypeEl = formatRoomType(effType, true).toLowerCase()
      if (
        q &&
        !r.raw_label.toLowerCase().includes(q) &&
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
  }, [design, q, roomTypeOverrides])

  const deviceCountByRoom = useMemo(() => {
    const counts = new Map<string, number>()
    for (const d of spatial?.devices ?? []) {
      counts.set(d.room_id, (counts.get(d.room_id) ?? 0) + 1)
    }
    return counts
  }, [spatial])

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
    for (const c of design?.circuits ?? []) {
      const bid = c.spec.board_id ?? design?.building.db_anchor?.id ?? 'DB1'
      if (
        q &&
        !c.spec.circuit_id.toLowerCase().includes(q) &&
        !c.spec.description.toLowerCase().includes(q) &&
        !bid.toLowerCase().includes(q) &&
        !(c.board_way_ref ?? '').toLowerCase().includes(q)
      ) {
        continue
      }
      const list = map.get(bid) ?? []
      list.push(c)
      map.set(bid, list)
    }
    return Array.from(map.entries())
  }, [design, q])

  if (!design) {
    return (
      <div className="tree-empty">
        <p>{dict.inspectorClickHint}</p>
      </div>
    )
  }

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
                    const effType = roomTypeOverrides[room.id] ?? room.normalized_type
                    const devCount = deviceCountByRoom.get(room.id) ?? 0
                    const lux = lumenByRoom.get(room.id)
                    const isOverridden = Boolean(roomTypeOverrides[room.id])
                    return (
                      <button
                        key={room.id}
                        type="button"
                        className={`tree-row ${active ? 'active' : ''}`}
                        data-tree-room={room.id}
                        onClick={() => {
                          onSelect({ kind: 'room', roomId: room.id })
                          onJumpToDrawings()
                        }}
                      >
                        <span
                          className={`tree-dot ${
                            lux ? (lux.compliant ? 'dot-ok' : 'dot-warn') : 'dot-muted'
                          }`}
                          title={lux ? `${Math.round(lux.achieved)} / ${lux.target} lx` : ''}
                        />
                        <span className="tree-row-main">
                          <span className="tree-row-title">
                            {formatRoomLabel(room.raw_label, isEl)}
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
          <span className="tree-count">{design.circuits.length}</span>
        </div>
        {circuitsByBoard.map(([boardId, circuits]) => {
          const isCollapsed = Boolean(collapsedBoards[boardId])
          const boardActive = selection.kind === 'board' && selection.boardId === boardId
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
                  <strong>{boardId}</strong>
                  <span className="tree-meta">
                    {circuits.length} {isEl ? 'κυκλ.' : 'ccts'}
                  </span>
                </button>
                <button
                  type="button"
                  className="tree-inspect-mini"
                  title={isEl ? `Επιθεώρηση ${boardId}` : `Inspect ${boardId}`}
                  onClick={() => onSelect({ kind: 'board', boardId })}
                >
                  ⚙
                </button>
              </div>
              {!isCollapsed && (
                <div className="tree-items">
                  {circuits.map((c) => {
                    const cid = c.spec.circuit_id
                    const active = selection.kind === 'circuit' && selection.circuitId === cid
                    return (
                      <button
                        key={cid}
                        type="button"
                        className={`tree-row ${active ? 'active' : ''}`}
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
                            <strong>{cid}</strong>{' '}
                            {c.board_way_ref ? `(${c.board_way_ref})` : ''} ·{' '}
                            {formatCircuitDescription(c.spec.description, isEl)}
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
                    )
                  })}
                </div>
              )}
            </div>
          )
        })}
      </section>
    </div>
  )
}
