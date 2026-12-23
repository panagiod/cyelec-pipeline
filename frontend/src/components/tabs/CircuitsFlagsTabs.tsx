import { useState } from 'react'
import type { I18nDict } from '../../i18n'
import {
  formatDeviceProtection,
  formatReviewFlagMessage,
  formatRoomLabel,
  formatSeverity,
  formatSpdRequirement,
  getEffectiveBoardCode,
  getEffectiveCircuitDesc,
  getEffectiveCircuitTag,
} from '../../i18n/labels'
import type {
  CadOverridesState,
  CadSelection,
  CircuitOverrideDraft,
  EngineeringFormState,
  SolvePreviewEnvelope,
} from '../../types/cyelec'

type DesignModel = SolvePreviewEnvelope['result']['design']

const CIRCUITS_VIRTUAL_THRESHOLD = 60
const CIRCUIT_ROW_HEIGHT_PX = 42
const CIRCUITS_VIEWPORT_HEIGHT_PX = 540

export interface CircuitsAuditTabProps {
  design: DesignModel
  dict: I18nDict
  isEl: boolean
  form: EngineeringFormState
  overrides: CadOverridesState
  selection: CadSelection
  onSelect: (sel: CadSelection) => void
  onPatchCircuit: (circuitId: string, patch: Partial<CircuitOverrideDraft>) => void
}

export function CircuitsAuditTab({
  design,
  dict,
  isEl,
  form,
  overrides,
  selection,
  onSelect,
  onPatchCircuit,
}: CircuitsAuditTabProps) {
  const [photometricsOpen, setPhotometricsOpen] = useState<boolean>(false)
  const [circuitsScrollTop, setCircuitsScrollTop] = useState<number>(0)

  const phaseA = design.phase_balance?.phase_currents_a ?? { L1: 0, L2: 0, L3: 0 }
  const maxPhaseA = Math.max(phaseA.L1, phaseA.L2, phaseA.L3, 1)

  const circuits = design.circuits
  const useVirtual = circuits.length > CIRCUITS_VIRTUAL_THRESHOLD
  const overscan = 8
  const startIdx = useVirtual
    ? Math.max(0, Math.floor(circuitsScrollTop / CIRCUIT_ROW_HEIGHT_PX) - overscan)
    : 0
  const visibleCount = useVirtual
    ? Math.ceil(CIRCUITS_VIEWPORT_HEIGHT_PX / CIRCUIT_ROW_HEIGHT_PX) + overscan * 2
    : circuits.length
  const endIdx = useVirtual ? Math.min(circuits.length, startIdx + visibleCount) : circuits.length
  const slice = useVirtual ? circuits.slice(startIdx, endIdx) : circuits
  const topPadPx = useVirtual ? startIdx * CIRCUIT_ROW_HEIGHT_PX : 0
  const bottomPadPx = useVirtual ? Math.max(0, circuits.length - endIdx) * CIRCUIT_ROW_HEIGHT_PX : 0

  return (
    <div>
      <div className="phase-bars">
        {(
          [
            ['L1', phaseA.L1, 'var(--l1-brown)'],
            ['L2', phaseA.L2, 'var(--l2-black)'],
            ['L3', phaseA.L3, 'var(--l3-grey)'],
          ] as const
        ).map(([ph, amps, color]) => (
          <div key={ph} className="phase-row">
            <strong>{ph}</strong>
            <div className="phase-track">
              <div
                className="phase-fill"
                style={{ width: `${(amps / maxPhaseA) * 100}%`, background: color }}
              />
            </div>
            <span style={{ textAlign: 'right', fontFamily: 'var(--font-mono)' }}>
              {amps.toFixed(2)} A
            </span>
          </div>
        ))}
      </div>

      <div
        id="stage5EngSummary"
        style={{
          display: 'flex',
          flexDirection: 'column',
          gap: '6px',
          marginBottom: '10px',
          fontSize: '11px',
        }}
      >
        <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
          {design.lightning_risk && (
            <span className={`badge ${design.lightning_risk.lps_required ? 'b-warn' : 'b-pass'}`}>
              IEC 62305-2:{' '}
              {design.lightning_risk.lps_required
                ? isEl
                  ? `Εξωτ. Αντικεραυνική ${design.lightning_risk.recommended_lps_class || 'IV'}`
                  : `External LPS ${design.lightning_risk.recommended_lps_class || 'IV'}`
                : isEl
                  ? 'Χωρίς Εξωτ. Αντικεραυνική'
                  : 'No External LPS'}{' '}
              · {formatSpdRequirement(design.lightning_risk.spd_requirement, isEl)}
            </span>
          )}
          {design.din_rail_boards && design.din_rail_boards.length > 0 && (
            <span className="badge b-info">
              {dict.dinBoardsLabel} ({design.din_rail_boards.length}):{' '}
              {design.din_rail_boards
                .map(
                  (b) =>
                    `${getEffectiveBoardCode(b.board_id, design.din_rail_boards, overrides)} ${b.total_modules_used}/${b.total_modules_capacity}M`,
                )
                .join(' · ')}
            </span>
          )}
          {design.lumen_checks && design.lumen_checks.length > 0 && (
            <span className="badge b-pass">
              {dict.photometricsLabel}:{' '}
              {design.lumen_checks.filter((p) => p.compliant).length}/{design.lumen_checks.length}{' '}
              {dict.compliantLabel}
            </span>
          )}
        </div>

        {design.lumen_checks && design.lumen_checks.length > 0 && (
          <details
            className="collapsible-box"
            style={{ padding: '5px 8px' }}
            open={photometricsOpen}
            onToggle={(e) => setPhotometricsOpen(e.currentTarget.open)}
          >
            <summary style={{ fontSize: '11px' }}>
              {dict.photometricsLabel} — {design.lumen_checks.filter((p) => p.compliant).length}/
              {design.lumen_checks.length} {dict.compliantLabel}
            </summary>
            {photometricsOpen && (
              <div className="data-table-wrap" style={{ marginTop: '6px' }}>
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>{isEl ? 'Χώρος' : 'Room'}</th>
                      <th>{isEl ? 'Φωτιστικά' : 'Luminaires'}</th>
                      <th>{isEl ? 'Στόχος (lx)' : 'Target (lx)'}</th>
                      <th>{isEl ? 'Επιτευχθέν (lx)' : 'Achieved (lx)'}</th>
                      <th>U0</th>
                      <th>{isEl ? 'Κατάσταση' : 'Status'}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {design.lumen_checks.map((pc) => (
                      <tr
                        key={pc.room_id}
                        className={
                          selection.kind === 'room' && selection.roomId === pc.room_id
                            ? 'row-selected'
                            : 'row-clickable'
                        }
                        onClick={() => onSelect({ kind: 'room', roomId: pc.room_id })}
                      >
                        <td>
                          {overrides.roomLabelOverrides?.[pc.room_id]?.trim() ||
                            formatRoomLabel(
                              pc.room_label || pc.room_id,
                              isEl,
                              Boolean(
                                design.building.rooms.find((r) => r.id === pc.room_id)
                                  ?.label_is_custom,
                              ),
                            )}
                        </td>
                        <td className="mono">{pc.luminaire_count}</td>
                        <td className="mono">{pc.target_lux}</td>
                        <td className="mono">{pc.achieved_lux.toFixed(0)}</td>
                        <td className="mono">
                          {pc.uniformity_u0 !== null && pc.uniformity_u0 !== undefined
                            ? pc.uniformity_u0.toFixed(2)
                            : '—'}
                        </td>
                        <td>
                          <span className={`badge ${pc.compliant ? 'b-pass' : 'b-warn'}`}>
                            {pc.compliant
                              ? isEl
                                ? 'ΕΓΚΡΙΤΟ'
                                : 'PASS'
                              : isEl
                                ? 'ΕΛΕΓΧΟΣ'
                                : 'CHECK'}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </details>
        )}
      </div>

      <div
        className="data-table-wrap"
        style={
          useVirtual
            ? { maxHeight: `${CIRCUITS_VIEWPORT_HEIGHT_PX}px`, overflowY: 'auto' }
            : undefined
        }
        onScroll={useVirtual ? (e) => setCircuitsScrollTop(e.currentTarget.scrollTop) : undefined}
      >
        <table className="data-table">
          <thead>
            <tr>
              <th>{isEl ? 'Κωδ.' : 'ID'}</th>
              <th>{isEl ? 'Πίνακας' : 'Board'}</th>
              <th>{isEl ? 'Περιγραφή' : 'Description'}</th>
              <th>{isEl ? 'Φάση' : 'Phase'}</th>
              <th>{isEl ? 'Ομαδ.' : 'Grp'}</th>
              <th>Ib (A)</th>
              <th>{isEl ? 'Προστασία' : 'Device'}</th>
              <th>{isEl ? 'Καλώδιο/CPC' : 'Cable/CPC'}</th>
              <th>L (m)</th>
              <th>{isEl ? 'Iz/Απαιτ.' : 'Iz/Req'}</th>
              <th>ΔV (%)</th>
              <th>{isEl ? 'Κατάσταση' : 'Status'}</th>
            </tr>
          </thead>
          <tbody id="circuitsBody">
            {topPadPx > 0 && (
              <tr aria-hidden="true" style={{ height: `${topPadPx}px` }}>
                <td colSpan={12} style={{ padding: 0, border: 'none' }} />
              </tr>
            )}
            {slice.map((c) => {
              const cid = c.spec.circuit_id
              const is3p = c.phase === '3P'
              const draft = overrides.circuitOverrides[cid]
              const isSelected = selection.kind === 'circuit' && selection.circuitId === cid
              return (
                <tr
                  key={cid}
                  className={isSelected ? 'row-selected' : 'row-clickable'}
                  data-circuit-row={cid}
                  onClick={() => onSelect({ kind: 'circuit', circuitId: cid })}
                >
                  <td>
                    {draft?.custom_tag?.trim() || c.custom_tag ? (
                      <>
                        <strong>{getEffectiveCircuitTag(c, overrides)}</strong>
                        <div style={{ fontSize: '10px', color: 'var(--slate-500)' }}>
                          {cid}
                          {c.board_way_ref ? ` · ${c.board_way_ref}` : ''}
                        </div>
                      </>
                    ) : c.cyprus_tag && form.circuitTagStyle !== 'sequential' ? (
                      <>
                        <strong>{c.cyprus_tag}</strong>
                        <div style={{ fontSize: '10px', color: 'var(--slate-500)' }}>
                          {cid}
                          {c.board_way_ref ? ` · ${c.board_way_ref}` : ''}
                        </div>
                      </>
                    ) : (
                      <>
                        <strong>{cid}</strong>
                        {c.board_way_ref && (
                          <div style={{ fontSize: '10px', color: 'var(--slate-500)' }}>
                            ({c.board_way_ref})
                          </div>
                        )}
                      </>
                    )}
                  </td>
                  <td>
                    {getEffectiveBoardCode(
                      draft?.board_id ?? c.spec.board_id ?? 'DB1',
                      design.din_rail_boards,
                      overrides,
                    )}
                  </td>
                  <td>
                    {getEffectiveCircuitDesc(c, overrides, isEl)}
                    {typeof c.point_count === 'number' && c.point_count > 0 && (
                      <span
                        style={{
                          marginLeft: 6,
                          fontSize: '10.5px',
                          fontWeight: 600,
                          color: '#0369a1',
                        }}
                      >
                        (×{c.point_count})
                      </span>
                    )}
                  </td>
                  <td>
                    {is3p ? (
                      <span className="badge b-info">{isEl ? '3Φ' : '3P'}</span>
                    ) : (
                      <select
                        className="select"
                        style={{ padding: '2px 4px', fontSize: '11px', minWidth: '82px' }}
                        value={draft?.phase ?? ''}
                        onClick={(e) => e.stopPropagation()}
                        onChange={(e) =>
                          onPatchCircuit(cid, {
                            phase: (e.target.value || undefined) as 'L1' | 'L2' | 'L3' | undefined,
                          })
                        }
                      >
                        <option value="">
                          {isEl ? `Αυτόματο (${c.phase})` : `Auto (${c.phase})`}
                        </option>
                        <option value="L1">L1</option>
                        <option value="L2">L2</option>
                        <option value="L3">L3</option>
                      </select>
                    )}
                  </td>
                  <td>
                    <input
                      className="input mono"
                      style={{ width: '54px', padding: '2px 4px', fontSize: '11px' }}
                      type="number"
                      step="1"
                      min="1"
                      max="12"
                      value={draft?.grouping_count ?? c.spec.grouping_count}
                      onClick={(e) => e.stopPropagation()}
                      onChange={(e) => {
                        const val = Number.parseInt(e.target.value, 10)
                        if (Number.isFinite(val) && val >= 1) {
                          onPatchCircuit(cid, {
                            grouping_count: val === c.spec.grouping_count ? undefined : val,
                          })
                        }
                      }}
                    />
                  </td>
                  <td className="mono">{c.spec.design_current_ib_a.toFixed(2)}</td>
                  <td>{formatDeviceProtection(c.device_label, isEl)}</td>
                  <td className="mono">
                    {c.cable_mm2}/{c.cpc_mm2}
                  </td>
                  <td className="mono">{c.spec.length_m.toFixed(1)}</td>
                  <td className="mono">
                    {c.iz_derated_a.toFixed(1)}/{c.required_iz_a.toFixed(1)}
                  </td>
                  <td className="mono">{c.voltage_drop_pct.toFixed(2)}%</td>
                  <td>
                    <span className={`badge ${c.overall_pass ? 'b-pass' : 'b-fail'}`}>
                      {c.overall_pass
                        ? isEl
                          ? 'ΕΓΚΡΙΤΟ'
                          : 'PASS'
                        : isEl
                          ? 'ΑΠΟΡΡ.'
                          : 'FAIL'}
                    </span>
                  </td>
                </tr>
              )
            })}
            {bottomPadPx > 0 && (
              <tr aria-hidden="true" style={{ height: `${bottomPadPx}px` }}>
                <td colSpan={12} style={{ padding: 0, border: 'none' }} />
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  )
}

export interface ReviewFlagsTabProps {
  design: DesignModel
  isEl: boolean
  onSelect: (sel: CadSelection) => void
  onSearchKnowledge: (query: string) => void
}

export function ReviewFlagsTab({
  design,
  isEl,
  onSelect,
  onSearchKnowledge,
}: ReviewFlagsTabProps) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '7px' }}>
      {design.review_flags.map((fl, idx) => (
        <div
          key={`${fl.code}-${idx}`}
          className={`alert-card ${
            fl.severity === 'blocker'
              ? 'alert-err'
              : fl.severity === 'warning'
                ? 'alert-warn'
                : 'alert-info'
          }`}
        >
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: '8px',
              flexWrap: 'wrap',
            }}
          >
            <div>
              <span
                className={`badge ${
                  fl.severity === 'blocker'
                    ? 'b-fail'
                    : fl.severity === 'warning'
                      ? 'b-warn'
                      : 'b-info'
                }`}
                style={{ marginRight: '6px' }}
              >
                {formatSeverity(fl.severity, isEl)}
              </span>
              <strong>{fl.code}</strong>
              {(fl.regulation_ref || fl.standard_ref) && (
                <span style={{ marginLeft: '6px', opacity: 0.78 }}>
                  ({fl.regulation_ref || fl.standard_ref})
                </span>
              )}
            </div>
            <div style={{ display: 'flex', gap: '6px' }}>
              {fl.circuit_id && (
                <button
                  type="button"
                  className="btn btn-secondary btn-xs"
                  onClick={() => onSelect({ kind: 'circuit', circuitId: fl.circuit_id as string })}
                >
                  {isEl ? `Έλεγχος ${fl.circuit_id}` : `Inspect ${fl.circuit_id}`}
                </button>
              )}
              <button
                type="button"
                className="btn btn-secondary btn-xs"
                onClick={() =>
                  onSearchKnowledge(fl.regulation_ref || fl.standard_ref || fl.code.replace(/_/g, ' '))
                }
              >
                {isEl ? 'Κανονισμοί' : 'KB Lookup'}
              </button>
            </div>
          </div>
          <span>{formatReviewFlagMessage(fl.code, fl.message, isEl)}</span>
        </div>
      ))}
    </div>
  )
}
