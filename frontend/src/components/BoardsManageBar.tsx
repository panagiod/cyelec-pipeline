import { useState } from 'react'
import { getEffectiveBoardCode, getEffectiveBoardName } from '../i18n/labels'
import type {
  CadOverridesState,
  CadSelection,
  ConductorMaterial,
  CustomSubBoardDraft,
  InstallationMethod,
  SolvePreviewEnvelope,
} from '../types/cyelec'

export interface BoardsManageBarProps {
  isEl: boolean
  design: SolvePreviewEnvelope['result']['design']
  selection: CadSelection
  overrides: CadOverridesState
  onSelect: (sel: CadSelection) => void
  onAddCustomSubBoard?: (sb: CustomSubBoardDraft) => void
}

export function BoardsManageBar({
  isEl,
  design,
  selection,
  overrides,
  onSelect,
  onAddCustomSubBoard,
}: BoardsManageBarProps) {
  const [addOpen, setAddOpen] = useState(false)
  const [newId, setNewId] = useState('')
  const [newFloor, setNewFloor] = useState('GF')
  const [newParent, setNewParent] = useState('')
  const [newLenM, setNewLenM] = useState('12')
  const [new3P, setNew3P] = useState(true)
  const [newMethod, setNewMethod] = useState<InstallationMethod>('C')
  const [newMat, setNewMat] = useState<ConductorMaterial>('copper')

  const mainDbId = design.building.db_anchor?.id ?? 'DB1'
  const solvedBoards = design.din_rail_boards ?? []
  const solvedIds = new Set(solvedBoards.map((b) => b.board_id))
  const pendingCustomBoards = overrides.customSubBoards.filter(
    (sb) => !solvedIds.has(sb.board_id),
  )

  const parentOptions = Array.from(
    new Set([
      mainDbId,
      ...solvedBoards.map((b) => b.board_id),
      ...pendingCustomBoards.map((sb) => sb.board_id),
    ]),
  ).filter((id) => !overrides.deletedSubBoardIds.includes(id))

  const nextDefaultId = () => {
    let idx = 1
    while (parentOptions.includes(`DB-SUB${idx}`)) idx += 1
    return `DB-SUB${idx}`
  }

  const handleConfirmAdd = () => {
    if (!onAddCustomSubBoard) return
    const bid = (newId.trim() || nextDefaultId()).slice(0, 32)
    if (parentOptions.includes(bid)) return
    const len = Math.min(300, Math.max(1, Number.parseFloat(newLenM) || 12))
    onAddCustomSubBoard({
      board_id: bid,
      floor: newFloor.trim() || 'GF',
      parent_board_id: newParent || mainDbId,
      submain_length_m: len,
      is_three_phase: new3P,
      installation_method: newMethod,
      conductor_material: newMat,
    })
    onSelect({ kind: 'board', boardId: bid })
    setNewId('')
    setAddOpen(false)
  }

  const activeBoardId =
    selection.kind === 'board'
      ? selection.boardId
      : solvedBoards[0]?.board_id ?? mainDbId
  const activeBoardCode = getEffectiveBoardCode(activeBoardId, solvedBoards, overrides)

  return (
    <div className="boards-studio-bar" id="boardsManageBar">
      <div className="boards-studio-row">
        <span className="boards-studio-lbl">
          {isEl ? 'Πίνακες Διανομής:' : 'Distribution Boards:'}
        </span>

        <div className="boards-chip-list">
          {solvedBoards.map((b) => {
            const isSel = selection.kind === 'board' && selection.boardId === b.board_id
            const bOv = overrides.boardOverrides?.[b.board_id]
            const isMod = Boolean(bOv && Object.keys(bOv).length > 0)
            const effCode = getEffectiveBoardCode(b.board_id, solvedBoards, overrides)
            const dispName = getEffectiveBoardName(b.board_id, solvedBoards, overrides)
            return (
              <button
                key={b.board_id}
                type="button"
                data-board-chip={b.board_id}
                className={`board-chip ${isSel ? 'is-active' : ''} ${isMod ? 'is-modified' : ''}`}
                onClick={() => onSelect({ kind: 'board', boardId: b.board_id })}
                title={
                  isEl
                    ? `Επεξεργασία ${effCode} (${b.total_modules_used}/${b.total_modules_capacity}M)`
                    : `Inspect & edit ${effCode} (${b.total_modules_used}/${b.total_modules_capacity}M)`
                }
              >
                <strong>{effCode}</strong>
                {dispName && dispName !== effCode && (
                  <span className="board-chip-name">{dispName}</span>
                )}
                <span className="board-chip-meta mono">
                  {b.total_modules_used}/{b.total_modules_capacity}M
                </span>
                {isMod && <span className="board-chip-dot" aria-label="modified" />}
              </button>
            )
          })}

          {pendingCustomBoards.map((sb) => {
            const isSel = selection.kind === 'board' && selection.boardId === sb.board_id
            const effCode = getEffectiveBoardCode(sb.board_id, solvedBoards, overrides)
            return (
              <button
                key={sb.board_id}
                type="button"
                data-board-chip={sb.board_id}
                className={`board-chip is-modified ${isSel ? 'is-active' : ''}`}
                onClick={() => onSelect({ kind: 'board', boardId: sb.board_id })}
              >
                <strong>{effCode}</strong>
                <span className="board-chip-meta">{isEl ? 'Νέος' : 'New'}</span>
              </button>
            )
          })}
        </div>

        <div className="boards-studio-actions">
          <button
            type="button"
            id="btnBoardsTabEditSelected"
            className="btn btn-secondary btn-xs"
            onClick={() => onSelect({ kind: 'board', boardId: activeBoardId })}
          >
            ✎ {isEl ? `Επεξεργασία ${activeBoardCode}` : `Edit ${activeBoardCode}`}
          </button>
          {onAddCustomSubBoard && (
            <button
              type="button"
              id="btnBoardsTabAddSubBoard"
              className="btn btn-primary btn-xs"
              onClick={() => {
                if (!addOpen) {
                  setNewId(nextDefaultId())
                  setNewParent(mainDbId)
                }
                setAddOpen((v) => !v)
              }}
            >
              {addOpen ? '✕' : isEl ? '+ Νέος Υποπίνακας' : '+ Add Sub-Board'}
            </button>
          )}
        </div>
      </div>

      <div className="boards-studio-hint">
        {isEl
          ? 'Κάντε κλικ σε οποιονδήποτε πίνακα, ράγα DIN ή κύκλωμα παρακάτω για άμεση επεξεργασία (αυτόματος συγχρονισμός).'
          : 'Click any board chip, DIN module, or door-legend row below to inspect & modify live (Auto-Sync).'}
      </div>

      {addOpen && onAddCustomSubBoard && (
        <div className="boards-add-inline" id="boardsAddSubBoardForm">
          <div className="boards-add-field">
            <label htmlFor="boardsNewSubId">{isEl ? 'Κωδικός' : 'Board ID'}</label>
            <input
              id="boardsNewSubId"
              type="text"
              className="input mono"
              maxLength={32}
              value={newId}
              onChange={(e) => setNewId(e.target.value)}
            />
          </div>
          <div className="boards-add-field">
            <label htmlFor="boardsNewSubFloor">{isEl ? 'Όροφος' : 'Floor'}</label>
            <input
              id="boardsNewSubFloor"
              type="text"
              className="input mono"
              maxLength={16}
              value={newFloor}
              onChange={(e) => setNewFloor(e.target.value)}
            />
          </div>
          <div className="boards-add-field">
            <label htmlFor="boardsNewSubParent">{isEl ? 'Από Πίνακα' : 'Parent'}</label>
            <select
              id="boardsNewSubParent"
              className="select mono"
              value={newParent || mainDbId}
              onChange={(e) => setNewParent(e.target.value)}
            >
              {parentOptions.map((pid) => (
                <option key={pid} value={pid}>
                  {getEffectiveBoardCode(pid, solvedBoards, overrides)}
                </option>
              ))}
            </select>
          </div>
          <div className="boards-add-field boards-add-sm">
            <label htmlFor="boardsNewSubLen">{isEl ? 'Μήκος (m)' : 'Len (m)'}</label>
            <input
              id="boardsNewSubLen"
              type="number"
              className="input mono"
              min={1}
              max={300}
              value={newLenM}
              onChange={(e) => setNewLenM(e.target.value)}
            />
          </div>
          <div className="boards-add-field boards-add-sm">
            <label htmlFor="boardsNewSubPhase">{isEl ? 'Φάσεις' : 'Phase'}</label>
            <select
              id="boardsNewSubPhase"
              className="select"
              value={new3P ? '3p' : '1p'}
              onChange={(e) => setNew3P(e.target.value === '3p')}
            >
              <option value="3p">3P</option>
              <option value="1p">1P</option>
            </select>
          </div>
          <div className="boards-add-field boards-add-sm">
            <label htmlFor="boardsNewSubMethod">{isEl ? 'Μέθ.' : 'Method'}</label>
            <select
              id="boardsNewSubMethod"
              className="select mono"
              value={newMethod}
              onChange={(e) => setNewMethod(e.target.value as InstallationMethod)}
            >
              {(['A', 'B', 'C', 'D', 'E', 'F'] as InstallationMethod[]).map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </select>
          </div>
          <div className="boards-add-field boards-add-sm">
            <label htmlFor="boardsNewSubMat">{isEl ? 'Αγωγός' : 'Mat.'}</label>
            <select
              id="boardsNewSubMat"
              className="select"
              value={newMat}
              onChange={(e) => setNewMat(e.target.value as ConductorMaterial)}
            >
              <option value="copper">Cu</option>
              <option value="aluminium">Al</option>
            </select>
          </div>
          <div className="boards-add-submit">
            <button
              type="button"
              id="btnBoardsConfirmAddSubBoard"
              className="btn btn-primary btn-xs"
              onClick={handleConfirmAdd}
            >
              ✓ {isEl ? 'Δημιουργία' : 'Create'}
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
