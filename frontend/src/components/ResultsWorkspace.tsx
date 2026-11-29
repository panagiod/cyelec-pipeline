import { Fragment, useEffect, useRef, useState } from 'react'
import { pdfPageImageApi } from '../api/client'
import type { I18nDict } from '../i18n'
import type {
  AnchorTarget,
  AuthSession,
  BlueprintCrossCheckSnapshot,
  EngineeringFormState,
  SolvePreviewEnvelope,
} from '../types/cyelec'
import { SvgSheetViewer } from './SvgSheetViewer'
import { WorkspacePanel } from './WorkspacePanel'

type TabId =
  | 'circuits'
  | 'drawings'
  | 'site'
  | 'sld'
  | 'riser'
  | 'selectivity'
  | 'boards'
  | 'details'
  | 'boq'
  | 'flags'
  | 'workspace'
  | 'guide'

type PlanSheet = 'combined' | 'lighting' | 'heatmap' | 'power' | 'elv'

interface ResultsWorkspaceProps {
  dict: I18nDict
  guideTabHtml: string
  data: SolvePreviewEnvelope | null
  form: EngineeringFormState
  session: AuthSession
  blueprintCrossCheck?: BlueprintCrossCheckSnapshot | null
  phaseOverrides: Record<string, string>
  cgOverrides: Record<string, number>
  pendingEditsCount: number
  onPhaseOverrideChange: (circuitId: string, phase: string) => void
  onCgOverrideChange: (circuitId: string, cg: number) => void
  onApplyOverrides: () => void
  onResetOverrides: () => void
  onRelocateAnchor: (anchor: AnchorTarget, xMm: number, yMm: number) => void
  onApiKeyChange: (apiKey: string) => void
  onFormChange: <K extends keyof EngineeringFormState>(key: K, value: EngineeringFormState[K]) => void
  onOpenFullscreen: (title: string, svg: string) => void
  onStatus: (msg: string, tone: '' | 'ok' | 'err') => void
}

const BOQ_SEC_KEYS: Record<string, keyof I18nDict> = {
  '01': 'boqSec01',
  '02': 'boqSec02',
  '03': 'boqSec03',
  '04': 'boqSec04',
  '05': 'boqSec05',
  '06': 'boqSec06',
  '07': 'boqSec07',
  '08': 'boqSec08',
  '09': 'boqSec09',
  '10': 'boqSec10',
}

export function ResultsWorkspace({
  dict,
  guideTabHtml,
  data,
  form,
  session,
  blueprintCrossCheck = null,
  phaseOverrides,
  cgOverrides,
  pendingEditsCount,
  onPhaseOverrideChange,
  onCgOverrideChange,
  onApplyOverrides,
  onResetOverrides,
  onRelocateAnchor,
  onApiKeyChange,
  onFormChange,
  onOpenFullscreen,
  onStatus,
}: ResultsWorkspaceProps) {
  const [activeTab, setActiveTab] = useState<TabId>('circuits')
  const [planSheet, setPlanSheet] = useState<PlanSheet>('combined')
  const [relocateMode, setRelocateMode] = useState<boolean>(false)
  const [anchorTarget, setAnchorTarget] = useState<AnchorTarget>('db')
  const [compareSource, setCompareSource] = useState<boolean>(false)
  const [compareFloorIdx, setCompareFloorIdx] = useState<number>(0)
  const [hiResSourceUrls, setHiResSourceUrls] = useState<Record<number, string>>({})
  const lastSourceFileRef = useRef<File | null>(null)

  // Reset cached high-res comparison images when source PDF changes
  useEffect(() => {
    const f = blueprintCrossCheck?.sourceFile ?? null
    if (f !== lastSourceFileRef.current) {
      lastSourceFileRef.current = f
      setHiResSourceUrls({})
      setCompareFloorIdx(0)
      setCompareSource(false)
    }
  }, [blueprintCrossCheck])

  // Lazily fetch high-resolution source blueprint page when side-by-side compare is visible
  useEffect(() => {
    if (!compareSource || !blueprintCrossCheck) return
    const fl = blueprintCrossCheck.floors[compareFloorIdx] ?? blueprintCrossCheck.floors[0]
    if (!fl || hiResSourceUrls[fl.pageNo]) return
    let cancelled = false
    const ac = new AbortController()
    pdfPageImageApi(blueprintCrossCheck.sourceFile, fl.pageNo, session, ac.signal)
      .then((res) => {
        if (!cancelled) {
          setHiResSourceUrls((prev) => ({ ...prev, [fl.pageNo]: res.image_data_url }))
        }
      })
      .catch(() => {
        // Keep thumbnail fallback on transient fetch errors
      })
    return () => {
      cancelled = true
      ac.abort()
    }
  }, [compareSource, compareFloorIdx, blueprintCrossCheck, hiResSourceUrls, session])

  const design = data?.result.design
  const spatial = data?.result.spatial
  const blockers = design?.review_flags.filter((f) => f.severity === 'blocker').length ?? 0
  const warnings = design?.review_flags.filter((f) => f.severity === 'warning').length ?? 0
  const infos = design?.review_flags.filter((f) => f.severity === 'info').length ?? 0

  const phaseA = design?.phase_balance.phase_currents_a ?? { L1: 0, L2: 0, L3: 0 }
  const maxPhaseA = Math.max(phaseA.L1, phaseA.L2, phaseA.L3, 1)

  const anchorLabelMap: Record<AnchorTarget, string> = {
    db: dict.anchorDb,
    meter: dict.anchorMeter,
    earth: dict.anchorEarth,
    telecom: dict.anchorTelecom,
  }

  const activeDrawingSvg = (() => {
    if (!data) return ''
    switch (planSheet) {
      case 'lighting':
        return data.lighting_svg
      case 'heatmap':
        return data.heatmap_svg
      case 'power':
        return data.power_svg
      case 'elv':
        return data.elv_svg
      default:
        return data.floorplan_svg
    }
  })()

  const mapBoqItemSection = (catRaw: string, descRaw: string): string => {
    const cat = catRaw.toLowerCase()
    const desc = descRaw.toLowerCase()
    if (cat.includes('switchgear') || cat.includes('board')) return '01'
    if (cat.includes('cable') || cat.includes('containment') || cat.includes('conduit')) return '02'
    if (
      cat.includes('lighting') ||
      ['luminaire', 'switch', 'mirror light', 'dimmer', 'pendant', 'emergency', 'exhaust fan'].some(
        (k) => desc.includes(k),
      )
    ) {
      if (desc.includes('water heater') || desc.includes('cooker') || desc.includes('shutter')) {
        return desc.includes('shutter') ? '05' : '04'
      }
      return '03'
    }
    if (
      cat.includes('mechanical') ||
      cat.includes('plant') ||
      [
        'split a/c',
        'shutter',
        'heat pump',
        'vrv',
        'pump',
        'gate',
        'pool',
        'ev charger',
        'pv ac',
      ].some((k) => desc.includes(k))
    ) {
      return '05'
    }
    if (
      cat.includes('elv') ||
      cat.includes('security') ||
      desc.includes('fire alarm') ||
      desc.includes('smoke')
    ) {
      return '06'
    }
    if (cat.includes('earthing') || desc.includes('lightning') || desc.includes('bonding')) {
      return '07'
    }
    if (cat.includes('site') || desc.includes('trench') || desc.includes('bollard')) return '08'
    if (cat.includes('knx')) return '09'
    if (cat.includes('testing') || cat.includes('commissioning')) return '10'
    return '04'
  }

  const boqGrouped = (() => {
    const items = design?.boq.items ?? []
    const map = new Map<string, typeof items>()
    for (const item of items) {
      const sec = mapBoqItemSection(item.category, item.description_en)
      const list = map.get(sec) ?? []
      list.push(item)
      map.set(sec, list)
    }
    return Array.from(map.entries()).sort(([a], [b]) => a.localeCompare(b))
  })()

  const isUnpricedTender =
    Boolean(design) &&
    (Boolean(design?.boq.tender_blank_rates) ||
      (form.tenderBlankRates && (design?.boq.grand_total_eur ?? 0) === 0))

  const tabIdAttr = (id: TabId): string => {
    switch (id) {
      case 'flags':
        return 'tabBtnFlags'
      case 'site':
        return 'tabSite'
      case 'riser':
        return 'tabRiser'
      case 'details':
        return 'tabDetails'
      default:
        return `tabBtn_${id}`
    }
  }

  return (
    <main className="wb-main" id="resultsSection">
      <div className="kpi-grid">
        <div className="kpi-card">
          <div className="k-lbl">{dict.kpiSupply}</div>
          <div className="k-val" id="kpiSupply">
            {design
              ? `${design.eac_compliance.recommended_supply_tier}${
                  design.eac_compliance.supply_tier_utilization_pct !== undefined
                    ? ` (${design.eac_compliance.supply_tier_utilization_pct.toFixed(1)}%)`
                    : ''
                }`
              : '—'}
          </div>
        </div>
        <div className="kpi-card">
          <div className="k-lbl">{dict.kpiLoad}</div>
          <div className="k-val" id="kpiLoad">
            {design
              ? `${design.eac_compliance.total_diversified_kva.toFixed(2)} / ${design.eac_compliance.total_connected_kva.toFixed(2)} kVA`
              : '—'}
          </div>
        </div>
        <div className="kpi-card">
          <div className="k-lbl">{dict.kpiBalance}</div>
          <div className="k-val" id="kpiBalance">
            {design && spatial
              ? `${design.phase_balance.imbalance_pct.toFixed(2)}% | ${spatial.total_conduit_m.toFixed(1)} m`
              : '—'}
          </div>
        </div>
        <div className="kpi-card">
          <div className="k-lbl">{dict.kpiBoq}</div>
          <div className="k-val" id="kpiBoq">
            {design
              ? isUnpricedTender
                ? dict.unpricedTender
                : `€${design.boq.grand_total_eur.toLocaleString('en-US', {
                    minimumFractionDigits: 2,
                    maximumFractionDigits: 2,
                  })}`
              : '—'}
          </div>
        </div>
        <div className="kpi-card">
          <div className="k-lbl">{dict.kpiGate}</div>
          <div className="k-val" id="kpiGate">
            {design ? `${blockers} Blk / ${warnings} Wrn / ${infos} Info` : '—'}
          </div>
        </div>
      </div>

      {pendingEditsCount > 0 && (
        <div
          id="pendingEditsBar"
          className="alert-card alert-warn"
          style={{ flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap' }}
        >
          <span>
            <strong>{pendingEditsCount}</strong> {dict.pendingOverrides}
          </span>
          <div style={{ display: 'flex', gap: '6px' }}>
            <button type="button" className="btn btn-primary btn-xs" onClick={onApplyOverrides}>
              {dict.applyOverrides}
            </button>
            <button type="button" className="btn btn-secondary btn-xs" onClick={onResetOverrides}>
              {dict.clearOverrides}
            </button>
          </div>
        </div>
      )}

      <div className="surface-card">
        <div className="tab-bar" role="tablist">
          {(
            [
              ['circuits', dict.tabCircuits],
              ['drawings', dict.tabDrawings],
              ['site', dict.tabSite],
              ['sld', dict.tabSld],
              ['riser', dict.tabRiser],
              ['selectivity', dict.tabSelectivity],
              ['boards', dict.tabBoards],
              ['details', dict.tabDetails],
              ['boq', dict.tabBoq],
              ['flags', `${dict.tabFlags} (${blockers}B/${warnings}W)`],
              ['workspace', dict.tabWorkspace],
              ['guide', dict.tabGuide],
            ] as Array<[TabId, string]>
          ).map(([id, label]) => (
            <button
              key={id}
              id={tabIdAttr(id)}
              type="button"
              role="tab"
              aria-selected={activeTab === id}
              className={`tab-btn tab ${activeTab === id ? 'active' : ''}`}
              onClick={() => setActiveTab(id)}
            >
              {label}
            </button>
          ))}
        </div>

        {activeTab === 'circuits' && design && (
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
                  <span
                    className={`badge ${design.lightning_risk.lps_required ? 'b-warn' : 'b-pass'}`}
                  >
                    IEC 62305-2:{' '}
                    {design.lightning_risk.lps_required
                      ? `External LPS ${design.lightning_risk.recommended_lps_class || 'IV'}`
                      : 'No External LPS'}{' '}
                    · {design.lightning_risk.spd_requirement}
                  </span>
                )}
                {design.din_rail_boards && design.din_rail_boards.length > 0 && (
                  <span className="badge b-info">
                    {dict.dinBoardsLabel} ({design.din_rail_boards.length}):{' '}
                    {design.din_rail_boards
                      .map((b) => `${b.board_id} ${b.total_modules_used}/${b.total_modules_capacity}M`)
                      .join(' · ')}
                  </span>
                )}
                {design.lumen_checks && design.lumen_checks.length > 0 && (
                  <span className="badge b-pass">
                    {dict.photometricsLabel}:{' '}
                    {design.lumen_checks.filter((p) => p.compliant).length}/
                    {design.lumen_checks.length} {dict.compliantLabel}
                  </span>
                )}
                {blueprintCrossCheck && (
                  <button
                    id="btnCircuitsCrossCheckJump"
                    type="button"
                    className={`badge ${
                      blueprintCrossCheck.status === 'pass'
                        ? 'b-pass'
                        : blueprintCrossCheck.status === 'incomplete'
                          ? 'b-fail'
                          : 'b-warn'
                    }`}
                    style={{ border: 'none', cursor: 'pointer' }}
                    onClick={() => {
                      setActiveTab('drawings')
                      setCompareSource(true)
                    }}
                  >
                    {blueprintCrossCheck.status === 'pass'
                      ? dict.ccBadgePass
                      : blueprintCrossCheck.status === 'incomplete'
                        ? dict.ccBadgeIncomplete
                        : dict.ccBadgeReview}{' '}
                    · {blueprintCrossCheck.overallCoveragePct.toFixed(0)}% {dict.ccCoverage} →{' '}
                    {dict.ccCompareBtn}
                  </button>
                )}
              </div>

              {design.lumen_checks && design.lumen_checks.length > 0 && (
                <details className="collapsible-box" style={{ padding: '5px 8px' }}>
                  <summary style={{ fontSize: '11px' }}>
                    {dict.photometricsLabel} —{' '}
                    {design.lumen_checks.filter((p) => p.compliant).length}/
                    {design.lumen_checks.length} {dict.compliantLabel}
                  </summary>
                  <div className="data-table-wrap" style={{ marginTop: '6px' }}>
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th>Room</th>
                          <th>Luminaires</th>
                          <th>Target (lx)</th>
                          <th>Achieved (lx)</th>
                          <th>U0</th>
                          <th>Status</th>
                        </tr>
                      </thead>
                      <tbody>
                        {design.lumen_checks.map((pc) => (
                          <tr key={pc.room_id}>
                            <td>{pc.room_label || pc.room_id}</td>
                            <td>{pc.luminaire_count}</td>
                            <td>{pc.target_lux}</td>
                            <td>{pc.achieved_lux.toFixed(0)}</td>
                            <td>
                              {pc.uniformity_u0 !== null && pc.uniformity_u0 !== undefined
                                ? pc.uniformity_u0.toFixed(2)
                                : '—'}
                            </td>
                            <td>
                              <span className={`badge ${pc.compliant ? 'b-pass' : 'b-warn'}`}>
                                {pc.compliant ? 'PASS' : 'CHECK'}
                              </span>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </details>
              )}
            </div>

            <div className="data-table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>ID</th>
                    <th>Board</th>
                    <th>Description</th>
                    <th>Phase</th>
                    <th>Grp</th>
                    <th>Ib (A)</th>
                    <th>Device</th>
                    <th>Cable/CPC</th>
                    <th>L (m)</th>
                    <th>Iz/Req</th>
                    <th>ΔV (%)</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody id="circuitsBody">
                  {design.circuits.map((c) => {
                    const cid = c.spec.circuit_id
                    const is3p = c.phase === '3P'
                    return (
                      <tr key={cid}>
                        <td>
                          <strong>{cid}</strong>
                          {c.board_way_ref && (
                            <div style={{ fontSize: '10px', color: 'var(--slate-500)' }}>
                              ({c.board_way_ref})
                            </div>
                          )}
                        </td>
                        <td>{c.spec.board_id ?? 'DB1'}</td>
                        <td>{c.spec.description}</td>
                        <td>
                          {is3p ? (
                            <span className="badge b-info">3P</span>
                          ) : (
                            <select
                              className="select"
                              style={{ padding: '2px 4px', fontSize: '11px', minWidth: '82px' }}
                              value={phaseOverrides[cid] ?? ''}
                              onChange={(e) => onPhaseOverrideChange(cid, e.target.value)}
                            >
                              <option value="">Auto ({c.phase})</option>
                              <option value="L1">L1</option>
                              <option value="L2">L2</option>
                              <option value="L3">L3</option>
                            </select>
                          )}
                        </td>
                        <td>
                          <input
                            className="input"
                            style={{ width: '54px', padding: '2px 4px', fontSize: '11px' }}
                            type="number"
                            step="1"
                            min="1"
                            max="12"
                            value={cgOverrides[cid] ?? c.spec.grouping_count}
                            onChange={(e) => {
                              const val = Number.parseInt(e.target.value, 10)
                              if (Number.isFinite(val) && val >= 1) onCgOverrideChange(cid, val)
                            }}
                          />
                        </td>
                        <td>{c.spec.design_current_ib_a.toFixed(2)}</td>
                        <td>{c.device_label}</td>
                        <td>
                          {c.cable_mm2}/{c.cpc_mm2}
                        </td>
                        <td>{c.spec.length_m.toFixed(1)}</td>
                        <td>
                          {c.iz_derated_a.toFixed(1)}/{c.required_iz_a.toFixed(1)}
                        </td>
                        <td>{c.voltage_drop_pct.toFixed(2)}%</td>
                        <td>
                          <span className={`badge ${c.overall_pass ? 'b-pass' : 'b-fail'}`}>
                            {c.overall_pass ? 'PASS' : 'FAIL'}
                          </span>
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {activeTab === 'drawings' && data && (() => {
          const activeSrcFloor = blueprintCrossCheck
            ? blueprintCrossCheck.floors[compareFloorIdx] ?? blueprintCrossCheck.floors[0] ?? null
            : null
          const activeSrcImg = activeSrcFloor
            ? hiResSourceUrls[activeSrcFloor.pageNo] ?? activeSrcFloor.thumbnailUrl
            : ''
          const drawingViewer = (
            <SvgSheetViewer
              id="floorplanSvg"
              title={`Drawing Sheet (${planSheet.toUpperCase()})`}
              svgMarkup={activeDrawingSvg}
              relocateActive={relocateMode}
              onRelocateClick={(xMm, yMm) => {
                onRelocateAnchor(anchorTarget, xMm, yMm)
                setRelocateMode(false)
              }}
              onOpenFullscreen={onOpenFullscreen}
              extraToolbar={
                <>
                  <button
                    id="btnSheetCombined"
                    type="button"
                    className={`btn btn-xs ${planSheet === 'combined' ? 'btn-accent' : 'btn-secondary'}`}
                    onClick={() => setPlanSheet('combined')}
                  >
                    E-100 Combined
                  </button>
                  <button
                    id="btnSheetLighting"
                    type="button"
                    className={`btn btn-xs ${planSheet === 'lighting' ? 'btn-accent' : 'btn-secondary'}`}
                    onClick={() => setPlanSheet('lighting')}
                  >
                    E-101 Lighting
                  </button>
                  <button
                    id="btnSheetHeatmap"
                    type="button"
                    className={`btn btn-xs ${planSheet === 'heatmap' ? 'btn-accent' : 'btn-secondary'}`}
                    onClick={() => setPlanSheet('heatmap')}
                  >
                    E-101 Lux Heatmap
                  </button>
                  <button
                    id="btnSheetPower"
                    type="button"
                    className={`btn btn-xs ${planSheet === 'power' ? 'btn-accent' : 'btn-secondary'}`}
                    onClick={() => setPlanSheet('power')}
                  >
                    E-102 Power
                  </button>
                  <button
                    id="btnSheetElv"
                    type="button"
                    className={`btn btn-xs ${planSheet === 'elv' ? 'btn-accent' : 'btn-secondary'}`}
                    onClick={() => setPlanSheet('elv')}
                  >
                    E-103 ELV
                  </button>
                  {blueprintCrossCheck && (
                    <button
                      id="btnToggleSourceCompare"
                      type="button"
                      className={`btn btn-xs ${compareSource ? 'btn-active' : 'btn-secondary'}`}
                      onClick={() => setCompareSource((v) => !v)}
                    >
                      {compareSource ? dict.ccCompareHideBtn : dict.ccCompareBtn}
                    </button>
                  )}
                  <select
                    id="anchorTargetSel"
                    className="select"
                    style={{ width: 'auto', padding: '3px 6px', fontSize: '11px' }}
                    value={anchorTarget}
                    onChange={(e) => setAnchorTarget(e.target.value as AnchorTarget)}
                  >
                    <option value="db">{dict.anchorDb}</option>
                    <option value="meter">{dict.anchorMeter}</option>
                    <option value="earth">{dict.anchorEarth}</option>
                    <option value="telecom">{dict.anchorTelecom}</option>
                  </select>
                  <button
                    id="btnDbMode"
                    type="button"
                    className={`btn btn-xs ${relocateMode ? 'btn-active' : 'btn-secondary'}`}
                    onClick={() => setRelocateMode((m) => !m)}
                  >
                    {relocateMode
                      ? `${dict.relocateCancel}: ${anchorLabelMap[anchorTarget]}`
                      : anchorTarget === 'db'
                        ? dict.relocateDbBtn
                        : `${dict.relocateCancel.split(' ')[0]} ${anchorLabelMap[anchorTarget]}`}
                  </button>
                </>
              }
            />
          )
          return (
            <div>
              {blueprintCrossCheck && (
                <div
                  id="sourceCrossCheckBar"
                  className={`cc-banner cc-${blueprintCrossCheck.status}`}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: '6px', flexWrap: 'wrap' }}>
                    <span
                      className={`badge ${
                        blueprintCrossCheck.status === 'pass'
                          ? 'b-pass'
                          : blueprintCrossCheck.status === 'incomplete'
                            ? 'b-fail'
                            : 'b-warn'
                      }`}
                    >
                      {blueprintCrossCheck.status === 'pass'
                        ? dict.ccBadgePass
                        : blueprintCrossCheck.status === 'incomplete'
                          ? dict.ccBadgeIncomplete
                          : dict.ccBadgeReview}{' '}
                      · {blueprintCrossCheck.overallCoveragePct.toFixed(0)}% {dict.ccCoverage}
                    </span>
                    {blueprintCrossCheck.floors.map((fl, idx) => (
                      <button
                        key={fl.pageNo}
                        type="button"
                        className="badge b-info"
                        style={{ border: 'none', cursor: 'pointer' }}
                        onClick={() => {
                          setCompareFloorIdx(idx)
                          setCompareSource(true)
                        }}
                      >
                        {fl.floor} (P{fl.pageNo}): {fl.roomCount} rooms
                        {fl.crossCheck
                          ? ` · ${fl.crossCheck.footprint_coverage_pct.toFixed(0)}%`
                          : ''}
                        {fl.crossCheck && fl.crossCheck.voids_excluded_count > 0
                          ? ` · ${fl.crossCheck.voids_excluded_count} void excl.`
                          : ''}
                      </button>
                    ))}
                    {blueprintCrossCheck.detectedFeatures.length > 0 && (
                      <span style={{ fontSize: '11px', color: 'var(--navy-800)', fontWeight: 600 }}>
                        {dict.ccFeaturesDetected}:{' '}
                        {blueprintCrossCheck.detectedFeatures.join(', ')}
                      </span>
                    )}
                  </div>
                  <button
                    type="button"
                    className={`btn btn-xs ${compareSource ? 'btn-active' : 'btn-primary'}`}
                    onClick={() => setCompareSource((v) => !v)}
                  >
                    {compareSource ? dict.ccCompareHideBtn : dict.ccCompareBtn}
                  </button>
                </div>
              )}

              {compareSource && blueprintCrossCheck && activeSrcFloor ? (
                <div id="sourceCompareSplit" className="cc-split-grid">
                  <div className="cc-source-pane">
                    <div className="cc-source-hdr">
                      <strong>
                        {dict.ccSourcePlanHdr}: {activeSrcFloor.floor} (P{activeSrcFloor.pageNo})
                      </strong>
                      <div style={{ display: 'flex', gap: '4px', flexWrap: 'wrap' }}>
                        {blueprintCrossCheck.floors.map((fl, idx) => (
                          <button
                            key={fl.pageNo}
                            type="button"
                            className={`btn btn-xs ${idx === compareFloorIdx ? 'btn-accent' : 'btn-secondary'}`}
                            onClick={() => setCompareFloorIdx(idx)}
                          >
                            {fl.floor} (P{fl.pageNo})
                          </button>
                        ))}
                      </div>
                    </div>
                    {activeSrcFloor.crossCheck && (
                      <div
                        style={{
                          padding: '6px 10px',
                          background: '#f8fafc',
                          borderBottom: '1px solid var(--slate-200)',
                          fontSize: '11px',
                          color: 'var(--slate-700)',
                        }}
                      >
                        <strong>{dict.ccCoverage}:</strong>{' '}
                        {activeSrcFloor.crossCheck.footprint_coverage_pct.toFixed(0)}% (
                        {activeSrcFloor.crossCheck.extracted_rooms_m2.toFixed(0)} /{' '}
                        {activeSrcFloor.crossCheck.source_footprint_m2.toFixed(0)} m²) ·{' '}
                        {activeSrcFloor.crossCheck.ocr_confirmed_count} OCR +{' '}
                        {activeSrcFloor.crossCheck.wall_inferred_count} Wall ·{' '}
                        {activeSrcFloor.crossCheck.doors_detected_count} {dict.ccDoorsDetected}
                        {activeSrcFloor.crossCheck.scale_deviation_pct !== null
                          ? ` · ${
                              activeSrcFloor.crossCheck.scale_verified
                                ? dict.ccScaleVerified
                                : dict.ccScaleCheck
                            } (${activeSrcFloor.crossCheck.scale_deviation_pct.toFixed(1)}%)`
                          : ''}
                      </div>
                    )}
                    <div className="cc-source-body">
                      {activeSrcImg ? (
                        <img
                          src={activeSrcImg}
                          alt={`${dict.ccSourcePlanHdr} ${activeSrcFloor.floor}`}
                        />
                      ) : (
                        <div style={{ padding: '24px', color: 'var(--slate-600)' }}>
                          Loading source plan...
                        </div>
                      )}
                    </div>
                  </div>
                  <div>{drawingViewer}</div>
                </div>
              ) : (
                drawingViewer
              )}
            </div>
          )
        })()}

        {activeTab === 'site' && data && (
          <SvgSheetViewer
            id="siteSvg"
            title="E-104 Site & Earthing Plan"
            svgMarkup={data.site_svg}
            onOpenFullscreen={onOpenFullscreen}
          />
        )}

        {activeTab === 'sld' && data && (
          <SvgSheetViewer
            id="sldSvg"
            title="E-201 Single-Line Diagram"
            svgMarkup={data.sld_svg}
            onOpenFullscreen={onOpenFullscreen}
          />
        )}

        {activeTab === 'riser' && data && (
          <SvgSheetViewer
            id="riserSvg"
            title="E-202 Riser & DIN-Rail DB Schedule"
            svgMarkup={data.riser_svg}
            onOpenFullscreen={onOpenFullscreen}
          />
        )}

        {activeTab === 'selectivity' && data && (
          <SvgSheetViewer
            id="selectivitySvg"
            title="E-203 I-t Selectivity Curves"
            svgMarkup={data.selectivity_svg}
            onOpenFullscreen={onOpenFullscreen}
          />
        )}

        {activeTab === 'boards' && data && (
          <SvgSheetViewer
            id="boardsSvg"
            title="E-204 Main & Secondary Board Designs"
            svgMarkup={data.boards_svg}
            onOpenFullscreen={onOpenFullscreen}
          />
        )}

        {activeTab === 'details' && data && (
          <SvgSheetViewer
            id="detailsSvg"
            title="E-301 Construction Details & Notes"
            svgMarkup={data.details_svg}
            onOpenFullscreen={onOpenFullscreen}
          />
        )}

        {activeTab === 'boq' && design && (
          <div>
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: '10px',
                flexWrap: 'wrap',
                marginBottom: '10px',
              }}
            >
              <label className="chk-item">
                <input
                  id="tenderBlankChk"
                  type="checkbox"
                  checked={form.tenderBlankRates}
                  onChange={(e) => onFormChange('tenderBlankRates', e.target.checked)}
                />
                {dict.tenderBlankLabel}
              </label>
              <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                <label htmlFor="vatRateSel" style={{ fontSize: '11.5px', fontWeight: 600 }}>
                  {dict.vatRateLabel}:
                </label>
                <select
                  id="vatRateSel"
                  className="select"
                  style={{ width: 'auto' }}
                  value={String(form.vatRate)}
                  onChange={(e) => onFormChange('vatRate', Number.parseFloat(e.target.value))}
                >
                  <option value="0.19">19% (Standard Cyprus VAT)</option>
                  <option value="0.05">5% (Reduced Primary Residence)</option>
                  <option value="0">0% (Excl. VAT)</option>
                </select>
              </div>
            </div>

            <div className="data-table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Code</th>
                    <th>Description</th>
                    <th>Unit</th>
                    <th>Qty</th>
                    <th>Rate (€)</th>
                    <th>Total (€)</th>
                  </tr>
                </thead>
                <tbody id="boqBody">
                  {boqGrouped.map(([sec, items]) => {
                    const secTitleKey = BOQ_SEC_KEYS[sec]
                    const secTitle = secTitleKey ? dict[secTitleKey] : `SEC ${sec}`
                    return (
                      <Fragment key={sec}>
                        <tr className="boq-sec-row">
                          <td colSpan={6}>{secTitle}</td>
                        </tr>
                        {items.map((it) => (
                          <tr key={`${sec}-${it.item_no}`}>
                            <td style={{ fontFamily: 'var(--font-mono)' }}>{it.item_no}</td>
                            <td>
                              {form.reportLanguage === 'el' && it.description_el
                                ? it.description_el
                                : it.description_en}
                            </td>
                            <td>{it.unit}</td>
                            <td>{it.quantity}</td>
                            <td>{it.unit_rate_eur.toFixed(2)}</td>
                            <td>{it.total_eur.toFixed(2)}</td>
                          </tr>
                        ))}
                      </Fragment>
                    )
                  })}
                  <tr className="boq-total-row">
                    <td colSpan={5} style={{ textAlign: 'right', fontWeight: 700 }}>
                      Subtotal (excl. VAT)
                    </td>
                    <td style={{ fontWeight: 700 }}>€{design.boq.subtotal_eur.toFixed(2)}</td>
                  </tr>
                  <tr className="boq-total-row">
                    <td colSpan={5} style={{ textAlign: 'right', fontWeight: 700 }}>
                      VAT ({Math.round(design.boq.vat_rate * 100)}%)
                    </td>
                    <td style={{ fontWeight: 700 }}>€{design.boq.vat_eur.toFixed(2)}</td>
                  </tr>
                  <tr className="boq-total-row">
                    <td colSpan={5} style={{ textAlign: 'right', fontWeight: 700 }}>
                      Grand Total
                    </td>
                    <td style={{ fontWeight: 700 }}>€{design.boq.grand_total_eur.toFixed(2)}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        )}

        {activeTab === 'flags' && design && (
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
                    {fl.severity.toUpperCase()}
                  </span>
                  <strong>{fl.code}</strong>
                  {fl.standard_ref && (
                    <span style={{ marginLeft: '6px', opacity: 0.78 }}>({fl.standard_ref})</span>
                  )}
                </div>
                <span>{fl.message}</span>
              </div>
            ))}
          </div>
        )}

        {activeTab === 'workspace' && (
          <WorkspacePanel
            dict={dict}
            session={session}
            currentResultPresent={Boolean(data)}
            onApiKeyChange={onApiKeyChange}
            onStatus={onStatus}
          />
        )}

        {activeTab === 'guide' && (
          <div
            // Trusted server-rendered ETEK guide snippet
            dangerouslySetInnerHTML={{ __html: guideTabHtml }}
          />
        )}
      </div>
    </main>
  )
}
