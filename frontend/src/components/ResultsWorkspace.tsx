import { Fragment, useEffect, useState } from 'react'
import { pdfPageImageApi } from '../api/client'
import type { I18nDict } from '../i18n'
import type { InputStage } from '../state/inputPipeline'
import type {
  AnchorTarget,
  AuthSession,
  BenchmarkId,
  BlueprintCrossCheckSnapshot,
  CadLayerKey,
  CadOverridesState,
  CadSelection,
  CadTool,
  CircuitOverrideDraft,
  EngineeringFormState,
  PlanSheet,
  SolvePreviewEnvelope,
  WorkbenchTabId,
} from '../types/cyelec'
import type { WorkflowStage } from './Header'
import { ProjectSetupStudio } from './ProjectSetupStudio'
import { SvgSheetViewer } from './SvgSheetViewer'
import { WorkspacePanel } from './WorkspacePanel'

interface ResultsWorkspaceProps {
  dict: I18nDict
  uiLang: 'en' | 'el'
  guideTabHtml: string
  data: SolvePreviewEnvelope | null
  form: EngineeringFormState
  session: AuthSession
  stage: InputStage
  benchmark: BenchmarkId
  activeStage: WorkflowStage
  activeTab: WorkbenchTabId
  onActiveTabChange: (tab: WorkbenchTabId) => void
  planSheet: PlanSheet
  onPlanSheetChange: (sheet: PlanSheet) => void
  blueprintCrossCheck?: BlueprintCrossCheckSnapshot | null
  overrides: CadOverridesState
  pendingEditsCount: number
  canUndo: boolean
  canRedo: boolean
  selection: CadSelection
  activeTool: CadTool
  placeDeviceType: string
  anchorTarget: AnchorTarget
  relocateMode: boolean
  hiddenLayers: Partial<Record<CadLayerKey, boolean>>
  isDownloading: boolean
  onSelect: (sel: CadSelection) => void
  onToolChange: (tool: CadTool) => void
  onAnchorTargetChange: (anchor: AnchorTarget) => void
  onToggleRelocateMode: (next?: boolean) => void
  onCancelCadMode: () => void
  onOpenLayersPalette: () => void
  onPatchCircuit: (circuitId: string, patch: Partial<CircuitOverrideDraft>) => void
  onApplyOverrides: () => void
  onResetOverrides: () => void
  onUndo: () => void
  onRedo: () => void
  onPlaceAt: (xMm: number, yMm: number, roomId: string) => void
  onMoveAt: (xMm: number, yMm: number) => void
  onRelocateAnchor: (anchor: AnchorTarget, xMm: number, yMm: number) => void
  onCursorMm: (coords: { xMm: number; yMm: number } | null) => void
  onFilesSelected: (files: File[]) => void
  onSelectDemo: (id: BenchmarkId) => void
  onTriggerFilePicker: () => void
  onDownloadZip: () => void
  onOpenHowToUse: () => void
  onApiKeyChange: (apiKey: string) => void
  onFormChange: <K extends keyof EngineeringFormState>(key: K, value: EngineeringFormState[K]) => void
  onOpenFullscreen: (title: string, svg: string) => void
  onSearchKnowledge: (q: string) => void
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
  uiLang,
  guideTabHtml,
  data,
  form,
  session,
  stage,
  benchmark,
  activeStage,
  activeTab,
  onActiveTabChange,
  planSheet,
  onPlanSheetChange,
  blueprintCrossCheck = null,
  overrides,
  pendingEditsCount,
  canUndo,
  canRedo,
  selection,
  activeTool,
  placeDeviceType,
  anchorTarget,
  relocateMode,
  hiddenLayers,
  isDownloading,
  onSelect,
  onToolChange,
  onAnchorTargetChange,
  onToggleRelocateMode,
  onCancelCadMode,
  onOpenLayersPalette,
  onPatchCircuit,
  onApplyOverrides,
  onResetOverrides,
  onUndo,
  onRedo,
  onPlaceAt,
  onMoveAt,
  onRelocateAnchor,
  onCursorMm,
  onFilesSelected,
  onSelectDemo,
  onTriggerFilePicker,
  onDownloadZip,
  onOpenHowToUse,
  onApiKeyChange,
  onFormChange,
  onOpenFullscreen,
  onSearchKnowledge,
  onStatus,
}: ResultsWorkspaceProps) {
  const [splitPlanSld, setSplitPlanSld] = useState<boolean>(false)
  const [compareSource, setCompareSource] = useState<boolean>(false)
  const [compareFloorIdx, setCompareFloorIdx] = useState<number>(0)
  const [demoBannerDismissed, setDemoBannerDismissed] = useState<boolean>(false)
  const [hiResCache, setHiResCache] = useState<{
    file: File | null
    urls: Record<number, string>
  }>({ file: null, urls: {} })

  const activeSourceFile = blueprintCrossCheck?.sourceFile ?? null
  const effectiveCompareSource = Boolean(blueprintCrossCheck) && compareSource
  const activeCacheUrls = hiResCache.file === activeSourceFile ? hiResCache.urls : null

  useEffect(() => {
    if (!effectiveCompareSource || !blueprintCrossCheck) return
    const fl = blueprintCrossCheck.floors[compareFloorIdx] ?? blueprintCrossCheck.floors[0]
    if (!fl || (activeCacheUrls && activeCacheUrls[fl.pageNo])) return
    let cancelled = false
    const ac = new AbortController()
    const targetFile = blueprintCrossCheck.sourceFile
    pdfPageImageApi(targetFile, fl.pageNo, session, ac.signal)
      .then((res) => {
        if (!cancelled) {
          setHiResCache((prev) => ({
            file: targetFile,
            urls: { ...(prev.file === targetFile ? prev.urls : {}), [fl.pageNo]: res.image_data_url },
          }))
        }
      })
      .catch(() => {
        // Keep thumbnail fallback on transient fetch errors
      })
    return () => {
      cancelled = true
      ac.abort()
    }
  }, [activeCacheUrls, blueprintCrossCheck, compareFloorIdx, effectiveCompareSource, session])

  const hiResSourceUrls = activeCacheUrls ?? {}
  const design = data?.result.design
  const spatial = data?.result.spatial
  const isEl = uiLang === 'el'

  const blockers = design?.review_flags.filter((f) => f.severity === 'blocker').length ?? 0
  const warnings = design?.review_flags.filter((f) => f.severity === 'warning').length ?? 0
  const infos = design?.review_flags.filter((f) => f.severity === 'info').length ?? 0

  const phaseA = design?.phase_balance?.phase_currents_a ?? { L1: 0, L2: 0, L3: 0 }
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
        return data.lighting_heatmap_svg || data.heatmap_svg || ''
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
      cat.includes('data') ||
      cat.includes('fire') ||
      ['cat6', 'rj45', 'tv', 'wi-fi', 'smoke', 'alarm', 'knx', 'intercom', 'patch'].some((k) =>
        desc.includes(k),
      )
    ) {
      return '06'
    }
    if (
      cat.includes('earthing') ||
      cat.includes('lightning') ||
      cat.includes('site') ||
      ['earth', 'rod', 'spd', 'lps', 'trench', 'manhole', 'meter'].some((k) => desc.includes(k))
    ) {
      return '07'
    }
    if (cat.includes('power') || cat.includes('socket') || cat.includes('accessory')) return '04'
    return '08'
  }

  const groupedBoqSections = (() => {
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

  const boqGrouped = (() => {
    const map = new Map(groupedBoqSections)
    if (!map.has('10') && design && design.boq.items.length > 0) {
      map.set('10', [
        {
          item_no: 'BOQ-T1',
          category: 'Testing & Commissioning',
          description_en: 'BS 7671 Part 6 Initial Verification, Test Certificates & EAC Form HMY 58.18-1',
          description_el: 'Αρχική Επιθεώρηση BS 7671 Μέρος 6, Πιστοποιητικά & Έντυπο Η.Μ.Υ. 58.18-1',
          unit: 'lot',
          quantity: 1,
          unit_rate_eur: 0,
          total_eur: 0,
        },
      ])
    }
    return Array.from(map.entries()).sort(([a], [b]) => a.localeCompare(b))
  })()

  const isUnpricedTender =
    Boolean(design) &&
    (Boolean(design?.boq.is_tender_blank_rates || design?.boq.tender_blank_rates) ||
      (form.tenderBlankRates && (design?.boq.grand_total_eur ?? 0) === 0))

  const tabIdAttr = (id: WorkbenchTabId): string => {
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

  const gateTone = blockers > 0 ? 'telem-err' : warnings > 0 ? 'telem-warn' : 'telem-ok'

  // Floating canvas instruction banner whenever an interactive CAD mode is active
  const activeModeBanner = (() => {
    if (relocateMode) {
      return isEl
        ? `Κλικ στην κάτοψη για τοποθέτηση: ${anchorLabelMap[anchorTarget]}`
        : `Click anywhere on the floorplan to place ${anchorLabelMap[anchorTarget]}`
    }
    if (activeTool === 'place') {
      const symLabel = placeDeviceType.replace(/_/g, ' ')
      return isEl
        ? `Προσθήκη [${symLabel}] — κάντε κλικ στην κάτοψη για τοποθέτηση`
        : `Placing [${symLabel}] — click anywhere on the floorplan`
    }
    if (activeTool === 'move') {
      if (selection.kind === 'device') {
        return isEl
          ? `Μετακίνηση ${selection.deviceId} — κάντε κλικ στη νέα θέση στην κάτοψη`
          : `Moving ${selection.deviceId} — click its new location on the floorplan`
      }
      return isEl
        ? 'Λειτουργία Μετακίνησης — κάντε πρώτα κλικ σε μια συσκευή στην κάτοψη'
        : 'Move Tool — click any device on the floorplan first to pick it up'
    }
    if (activeTool === 'measure') {
      return isEl
        ? 'Χάρακας μέτρησης — κάντε κλικ σε 2 σημεία για μέτρηση (έλεγχος 3.0m ΑΗΚ)'
        : 'Ruler — click 2 points on the floorplan to measure distance & 3.0 m EAC clearance'
    }
    if (activeTool === 'pan') {
      return isEl
        ? 'Μετατόπιση (Pan) — σύρετε την κάτοψη με το ποντίκι (ή κρατήστε Space)'
        : 'Pan Tool — drag anywhere on the floorplan to move around (or hold Space)'
    }
    return null
  })()

  // Contextual sub-bar tabs strictly scoped to the active top workspace (ZERO 3-row 12-tab clutter!)
  const stage3Tabs: Array<[WorkbenchTabId, string]> = [
    ['circuits', dict.tabCircuits],
    ['sld', dict.tabSld],
    ['riser', dict.tabRiser],
    ['selectivity', dict.tabSelectivity],
    ['boards', dict.tabBoards],
    ['flags', `${dict.tabFlags} (${blockers}B/${warnings}W)`],
    ['details', dict.tabDetails],
  ]

  const stage4Tabs: Array<[WorkbenchTabId, string]> = [
    ['boq', dict.tabBoq],
    ['export', dict.tabExportPack],
    ['workspace', dict.tabWorkspace],
    ['guide', dict.tabGuide],
  ]

  const showDemoStrip =
    stage.kind === 'benchmark' &&
    !demoBannerDismissed &&
    activeTab !== 'setup' &&
    Boolean(design)

  return (
    <main className="wb-main" id="resultsSection">
      {/* Slim 34px Live Engineering Telemetry Ribbon */}
      <div className="telemetry-strip" id="telemetryStrip">
        <div className="telem-item telem-navy">
          <span className="telem-lbl">{dict.kpiSupply}</span>
          <strong className="mono" id="kpiSupply">
            {design
              ? `${design.eac_compliance.recommended_supply_tier}${
                  design.eac_compliance.supply_tier_utilization_pct !== undefined
                    ? ` (${design.eac_compliance.supply_tier_utilization_pct.toFixed(1)}%)`
                    : ''
                }`
              : '—'}
          </strong>
        </div>
        <div className="telem-item">
          <span className="telem-lbl">{dict.kpiLoad}</span>
          <strong className="mono" id="kpiLoad">
            {design
              ? `${design.eac_compliance.total_diversified_kva.toFixed(1)} / ${design.eac_compliance.total_connected_kva.toFixed(1)} kVA`
              : '—'}
          </strong>
        </div>
        <div className="telem-item">
          <span className="telem-lbl">{dict.kpiBalance}</span>
          <strong className="mono" id="kpiBalance">
            {design && spatial
              ? `${(design.phase_balance?.imbalance_pct ?? 0).toFixed(2)}% · ${spatial.total_conduit_m.toFixed(0)} m`
              : '—'}
          </strong>
        </div>
        <button
          type="button"
          className="telem-item telem-btn"
          onClick={() => onActiveTabChange('boq')}
          title="Open Bill of Quantities"
        >
          <span className="telem-lbl">{dict.kpiBoq}</span>
          <strong className="mono" id="kpiBoq">
            {design
              ? isUnpricedTender
                ? dict.unpricedTender
                : `€${design.boq.grand_total_eur.toLocaleString('en-US', {
                    minimumFractionDigits: 0,
                    maximumFractionDigits: 0,
                  })}`
              : '—'}
          </strong>
        </button>
        <button
          type="button"
          className={`telem-item telem-btn ${gateTone}`}
          onClick={() => onActiveTabChange('flags')}
          title="Inspect ETEK Review Flags"
        >
          <span className="telem-lbl">{dict.kpiGate}</span>
          <strong className="mono" id="kpiGate">
            {design ? `${blockers}B · ${warnings}W · ${infos}I` : '—'}
          </strong>
        </button>
      </div>

      {/* Dismissible 1-Row Quick-Start Banner when viewing a Demo */}
      {showDemoStrip && design && (
        <div className="demo-strip" id="demoStrip">
          <div className="demo-strip-left">
            <span className="demo-dot" />
            <span>
              {dict.demoStripPrefix} <strong>{design.building.project_name}</strong>
            </span>
          </div>
          <div className="demo-strip-actions">
            <button
              type="button"
              className="btn btn-primary btn-xs"
              onClick={() => onActiveTabChange('setup')}
            >
              ⬆ {dict.demoStripUploadCta}
            </button>
            <button
              type="button"
              className="btn btn-secondary btn-xs"
              onClick={onOpenHowToUse}
            >
              ? {dict.howToUseBtn}
            </button>
            <button
              type="button"
              className="demo-dismiss-btn"
              aria-label="Dismiss demo notice"
              onClick={() => setDemoBannerDismissed(true)}
            >
              ✕
            </button>
          </div>
        </div>
      )}

      {/* Pinned Pending CAD Overrides Bar */}
      {pendingEditsCount > 0 && (
        <div id="pendingEditsBar" className="alert-card alert-warn pending-bar">
          <span>
            <strong>{pendingEditsCount}</strong> {dict.pendingOverrides}
          </span>
          <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap' }}>
            <button
              type="button"
              className="btn btn-secondary btn-xs"
              disabled={!canUndo}
              onClick={onUndo}
            >
              ↶ {dict.undoBtn}
            </button>
            <button
              type="button"
              className="btn btn-secondary btn-xs"
              disabled={!canRedo}
              onClick={onRedo}
            >
              ↷ {dict.redoBtn}
            </button>
            <button
              type="button"
              className="btn btn-primary btn-xs"
              style={{ width: 'auto' }}
              onClick={onApplyOverrides}
            >
              {dict.applyOverrides}
            </button>
            <button type="button" className="btn btn-secondary btn-xs" onClick={onResetOverrides}>
              {dict.clearOverrides}
            </button>
          </div>
        </div>
      )}

      {/* STAGE 1: Spacious Guided Project Setup & Upload Studio */}
      {activeTab === 'setup' && (
        <ProjectSetupStudio
          dict={dict}
          uiLang={uiLang}
          benchmark={benchmark}
          stage={stage}
          data={data}
          onFilesSelected={onFilesSelected}
          onSelectDemo={onSelectDemo}
          onOpenFloorplan={() => onActiveTabChange('drawings')}
          onOpenHowToUse={onOpenHowToUse}
          onTriggerFilePicker={onTriggerFilePicker}
        />
      )}

      {/* STAGE 2: Full-Bleed Interactive Floorplan CAD Studio */}
      {activeStage === 2 && data && (
        <div className="surface-card cad-studio-card">
          {/* Single Sleek Sheet Switcher Bar */}
          <div className="sub-bar" role="tablist" aria-label="Electrical Plan Sheets">
            <div className="sub-bar-group">
              {(
                [
                  ['combined', 'btnSheetCombined', 'E-100 Combined'],
                  ['lighting', 'btnSheetLighting', 'E-101 Lighting'],
                  ['heatmap', 'btnSheetHeatmap', 'E-101 Lux Heatmap'],
                  ['power', 'btnSheetPower', 'E-102 Power'],
                  ['elv', 'btnSheetElv', 'E-103 ELV'],
                ] as Array<[PlanSheet, string, string]>
              ).map(([sh, btnId, lbl]) => (
                <button
                  key={sh}
                  id={btnId}
                  type="button"
                  role="tab"
                  aria-selected={activeTab === 'drawings' && planSheet === sh}
                  className={`tab-btn tab ${activeTab === 'drawings' && planSheet === sh ? 'active' : ''}`}
                  onClick={() => {
                    onActiveTabChange('drawings')
                    onPlanSheetChange(sh)
                  }}
                >
                  {lbl}
                </button>
              ))}
              <button
                id="tabSite"
                type="button"
                role="tab"
                aria-selected={activeTab === 'site'}
                className={`tab-btn tab ${activeTab === 'site' ? 'active' : ''}`}
                onClick={() => onActiveTabChange('site')}
              >
                {dict.tabSite}
              </button>
            </div>
            <div className="sub-bar-group">
              {blueprintCrossCheck && activeTab === 'drawings' && (
                <button
                  id="btnToggleSourceCompare"
                  type="button"
                  className={`btn btn-xs ${effectiveCompareSource ? 'btn-active' : 'btn-secondary'}`}
                  onClick={() => setCompareSource((v) => !v)}
                >
                  {effectiveCompareSource ? dict.ccCompareHideBtn : dict.ccCompareBtn}
                </button>
              )}
              {activeTab === 'drawings' && (
                <button
                  id="btnSplitPlanSld"
                  type="button"
                  className={`btn btn-xs ${splitPlanSld ? 'btn-accent' : 'btn-secondary'}`}
                  onClick={() => setSplitPlanSld((v) => !v)}
                >
                  ◫ {splitPlanSld ? dict.hideSplit : dict.splitPlanSld}
                </button>
              )}
            </div>
          </div>

          {activeTab === 'site' && (
            <SvgSheetViewer
              id="siteSvg"
              title="E-104 Site & Earthing Plan"
              svgMarkup={data.site_svg}
              onOpenFullscreen={onOpenFullscreen}
            />
          )}

          {activeTab === 'drawings' &&
            (() => {
              const activeSrcFloor = blueprintCrossCheck
                ? blueprintCrossCheck.floors[compareFloorIdx] ?? blueprintCrossCheck.floors[0] ?? null
                : null
              const activeSrcImg = activeSrcFloor
                ? hiResSourceUrls[activeSrcFloor.pageNo] ?? activeSrcFloor.thumbnailUrl
                : ''

              const solvedDevIds = new Set((spatial?.devices ?? []).map((d) => d.device_id))
              const unappliedCustomDevices = overrides.customDevices.filter(
                (d) => !solvedDevIds.has(d.device_id),
              )

              const cadDraftingToolbar = (
                <div className="cad-tool-group" id="cadToolStrip" role="group" aria-label="CAD Tools">
                  <button
                    id="cadToolSelect"
                    type="button"
                    className={`btn btn-xs ${activeTool === 'select' && !relocateMode ? 'btn-accent' : 'btn-secondary'}`}
                    onClick={() => {
                      onToggleRelocateMode(false)
                      onToolChange('select')
                    }}
                    title="Select & inspect rooms or devices (V)"
                  >
                    ↖ {dict.toolSelect}
                  </button>
                  <button
                    id="cadToolPan"
                    type="button"
                    className={`btn btn-xs ${activeTool === 'pan' && !relocateMode ? 'btn-accent' : 'btn-secondary'}`}
                    onClick={() => {
                      onToggleRelocateMode(false)
                      onToolChange('pan')
                    }}
                    title="Drag to pan floorplan (H or hold Space)"
                  >
                    ✋ {dict.toolPan}
                  </button>
                  <button
                    id="cadToolPlace"
                    type="button"
                    className={`btn btn-xs ${activeTool === 'place' ? 'btn-accent' : 'btn-secondary'}`}
                    onClick={() => {
                      onToggleRelocateMode(false)
                      onToolChange('place')
                      onOpenLayersPalette()
                    }}
                    title="Place an IEC 60617 electrical symbol on the plan (A)"
                  >
                    ＋ {dict.toolPlace}
                  </button>
                  <button
                    id="cadToolMove"
                    type="button"
                    className={`btn btn-xs ${activeTool === 'move' ? 'btn-accent' : 'btn-secondary'}`}
                    onClick={() => {
                      onToggleRelocateMode(false)
                      onToolChange('move')
                    }}
                    title="Move any device on the floorplan (M)"
                  >
                    ✥ {dict.toolMove}
                  </button>
                  <button
                    id="cadToolMeasure"
                    type="button"
                    className={`btn btn-xs ${activeTool === 'measure' ? 'btn-accent' : 'btn-secondary'}`}
                    onClick={() => {
                      onToggleRelocateMode(false)
                      onToolChange('measure')
                    }}
                    title="Measure distance & check 3.0 m Cyprus EAC bathroom clearance (R)"
                  >
                    📏 {dict.toolMeasure}
                  </button>
                  <span className="tb-sep" aria-hidden="true" />
                  <select
                    id="anchorTargetSel"
                    className="select"
                    style={{ width: 'auto', padding: '3px 6px', fontSize: '11px' }}
                    value={anchorTarget}
                    onChange={(e) => onAnchorTargetChange(e.target.value as AnchorTarget)}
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
                    onClick={() => {
                      onToggleRelocateMode()
                      onToolChange('select')
                    }}
                  >
                    {relocateMode
                      ? `${dict.relocateCancel}: ${anchorLabelMap[anchorTarget]}`
                      : anchorTarget === 'db'
                        ? dict.relocateDbBtn
                        : `${dict.relocateCancel.split(' ')[0]} ${anchorLabelMap[anchorTarget]}`}
                  </button>
                </div>
              )

              const drawingViewer = (
                <SvgSheetViewer
                  id="floorplanSvg"
                  title=""
                  svgMarkup={activeDrawingSvg}
                  isFloorplan
                  activeTool={activeTool}
                  relocateActive={relocateMode}
                  modeBanner={activeModeBanner}
                  onCancelMode={onCancelCadMode}
                  selection={selection}
                  hiddenLayers={hiddenLayers}
                  pendingCustomDevices={unappliedCustomDevices}
                  movedDevicesMm={overrides.movedDevicesMm}
                  deletedDeviceIds={overrides.deletedDeviceIds}
                  placedDevices={spatial?.devices ?? []}
                  onSelectEntity={onSelect}
                  onPlaceAt={onPlaceAt}
                  onMoveAt={onMoveAt}
                  onRelocateClick={(xMm, yMm) => {
                    onRelocateAnchor(anchorTarget, xMm, yMm)
                    onToggleRelocateMode(false)
                  }}
                  onCursorMm={onCursorMm}
                  onOpenFullscreen={onOpenFullscreen}
                  extraToolbar={cadDraftingToolbar}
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
                          </button>
                        ))}
                      </div>
                      <button
                        type="button"
                        className={`btn btn-xs ${effectiveCompareSource ? 'btn-active' : 'btn-primary'}`}
                        style={{ width: 'auto' }}
                        onClick={() => setCompareSource((v) => !v)}
                      >
                        {effectiveCompareSource ? dict.ccCompareHideBtn : dict.ccCompareBtn}
                      </button>
                    </div>
                  )}

                  {effectiveCompareSource && blueprintCrossCheck && activeSrcFloor ? (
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
                        <div className="cc-source-body">
                          {activeSrcImg ? (
                            <img
                              src={activeSrcImg}
                              alt={`${dict.ccSourcePlanHdr} ${activeSrcFloor.floor}`}
                            />
                          ) : (
                            <div style={{ padding: '24px', color: 'var(--slate-500)' }}>
                              Loading source plan...
                            </div>
                          )}
                        </div>
                      </div>
                      <div>{drawingViewer}</div>
                    </div>
                  ) : splitPlanSld ? (
                    <div className="cad-split-grid" id="splitPlanSldGrid">
                      <div>{drawingViewer}</div>
                      <div>
                        <SvgSheetViewer
                          id="splitSldSvg"
                          title="E-201 SLD (Linked)"
                          svgMarkup={data.sld_svg}
                          selection={selection}
                          onSelectEntity={onSelect}
                          onOpenFullscreen={onOpenFullscreen}
                        />
                      </div>
                    </div>
                  ) : (
                    drawingViewer
                  )}
                </div>
              )
            })()}
        </div>
      )}

      {/* STAGE 3: Engineering Calculations, SLD, Riser, Selectivity, Boards & ETEK Review */}
      {activeStage === 3 && (
        <div className="surface-card">
          <div className="sub-bar" role="tablist" aria-label="Engineering Views">
            <div className="sub-bar-group">
              {stage3Tabs.map(([id, label]) => (
                <button
                  key={id}
                  id={tabIdAttr(id)}
                  type="button"
                  role="tab"
                  aria-selected={activeTab === id}
                  className={`tab-btn tab ${activeTab === id ? 'active' : ''}`}
                  onClick={() => onActiveTabChange(id)}
                >
                  {label}
                </button>
              ))}
            </div>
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
                            <tr
                              key={pc.room_id}
                              className={
                                selection.kind === 'room' && selection.roomId === pc.room_id
                                  ? 'row-selected'
                                  : 'row-clickable'
                              }
                              onClick={() => onSelect({ kind: 'room', roomId: pc.room_id })}
                            >
                              <td>{pc.room_label || pc.room_id}</td>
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
                            <strong>{cid}</strong>
                            {c.board_way_ref && (
                              <div style={{ fontSize: '10px', color: 'var(--slate-500)' }}>
                                ({c.board_way_ref})
                              </div>
                            )}
                          </td>
                          <td>{c.spec.board_id ?? 'DB1'}</td>
                          <td>{c.spec.description}</td>
                          <td onClick={(e) => e.stopPropagation()}>
                            {is3p ? (
                              <span className="badge b-info">3P</span>
                            ) : (
                              <select
                                className="select"
                                style={{ padding: '2px 4px', fontSize: '11px', minWidth: '82px' }}
                                value={draft?.phase ?? ''}
                                onChange={(e) =>
                                  onPatchCircuit(cid, {
                                    phase: (e.target.value || undefined) as
                                      | 'L1'
                                      | 'L2'
                                      | 'L3'
                                      | undefined,
                                  })
                                }
                              >
                                <option value="">Auto ({c.phase})</option>
                                <option value="L1">L1</option>
                                <option value="L2">L2</option>
                                <option value="L3">L3</option>
                              </select>
                            )}
                          </td>
                          <td onClick={(e) => e.stopPropagation()}>
                            <input
                              className="input mono"
                              style={{ width: '54px', padding: '2px 4px', fontSize: '11px' }}
                              type="number"
                              step="1"
                              min="1"
                              max="12"
                              value={draft?.grouping_count ?? c.spec.grouping_count}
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
                          <td>{c.device_label}</td>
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

          {activeTab === 'sld' && data && (
            <SvgSheetViewer
              id="sldSvg"
              title="E-201 Single-Line Diagram"
              svgMarkup={data.sld_svg}
              selection={selection}
              onSelectEntity={onSelect}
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
                        {fl.severity.toUpperCase()}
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
                          Inspect {fl.circuit_id}
                        </button>
                      )}
                      <button
                        type="button"
                        className="btn btn-secondary btn-xs"
                        onClick={() =>
                          onSearchKnowledge(fl.regulation_ref || fl.standard_ref || fl.code.replace(/_/g, ' '))
                        }
                      >
                        KB Lookup
                      </button>
                    </div>
                  </div>
                  <span>{fl.message}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* STAGE 4: BOQ, Submission Deliverables Pack, Revisions & Guide */}
      {activeStage === 4 && (
        <div className="surface-card">
          <div className="sub-bar" role="tablist" aria-label="BOQ and Export Views">
            <div className="sub-bar-group">
              {stage4Tabs.map(([id, label]) => (
                <button
                  key={id}
                  id={tabIdAttr(id)}
                  type="button"
                  role="tab"
                  aria-selected={activeTab === id}
                  className={`tab-btn tab ${activeTab === id ? 'active' : ''}`}
                  onClick={() => onActiveTabChange(id)}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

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
                              <td className="mono">{it.item_no}</td>
                              <td>
                                {form.reportLanguage === 'el' && it.description_el
                                  ? it.description_el
                                  : it.description_en}
                              </td>
                              <td>{it.unit}</td>
                              <td className="mono">{it.quantity}</td>
                              <td className="mono">{it.unit_rate_eur.toFixed(2)}</td>
                              <td className="mono">{it.total_eur.toFixed(2)}</td>
                            </tr>
                          ))}
                        </Fragment>
                      )
                    })}
                    <tr className="boq-total-row">
                      <td colSpan={5} style={{ textAlign: 'right', fontWeight: 700 }}>
                        Subtotal (excl. VAT)
                      </td>
                      <td className="mono" style={{ fontWeight: 700 }}>
                        €{design.boq.subtotal_eur.toFixed(2)}
                      </td>
                    </tr>
                    <tr className="boq-total-row">
                      <td colSpan={5} style={{ textAlign: 'right', fontWeight: 700 }}>
                        VAT ({Math.round(design.boq.vat_rate * 100)}%)
                      </td>
                      <td className="mono" style={{ fontWeight: 700 }}>
                        €{design.boq.vat_eur.toFixed(2)}
                      </td>
                    </tr>
                    <tr className="boq-total-row">
                      <td colSpan={5} style={{ textAlign: 'right', fontWeight: 700 }}>
                        Grand Total
                      </td>
                      <td className="mono" style={{ fontWeight: 700 }}>
                        €{design.boq.grand_total_eur.toFixed(2)}
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {activeTab === 'export' && (
            <div className="export-pack-view" id="exportPackView">
              <div className="export-pack-hdr">
                <div>
                  <h3>{dict.exportPackTitle}</h3>
                  <p>{dict.exportPackSub}</p>
                </div>
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  disabled={isDownloading || !data}
                  onClick={onDownloadZip}
                >
                  ⬇ {isDownloading ? dict.downloadingZipBtn : dict.downloadZipBtn}
                </button>
              </div>

              <div className="deliverables-grid">
                <div className="deliverable-tile">
                  <span className="deliv-code mono">12 × A3 PDF</span>
                  <strong>{isEl ? 'Πλήρες Σετ Σχεδίων E-100..E-301' : 'Complete E-100..E-301 Drawing Set'}</strong>
                  <p>
                    {isEl
                      ? 'Συνδυασμένη κάτοψη, Φωτισμός, 2D Θερμοχάρτης Lux, Ισχύς, Ασθενή, Χωροταξικό, Μονογραμμικό, Στήλη, Επιλεκτικότητα I-t, Όψεις Πινάκων & Λεπτομέρειες.'
                      : 'Combined, Lighting, 2D Lux Heatmap, Power, ELV/Fire, Site/Earthing, SLD, Riser, I-t Selectivity, DIN-Rail Board Elevations & Construction Details.'}
                  </p>
                </div>
                <div className="deliverable-tile">
                  <span className="deliv-code mono">AutoCAD .DXF</span>
                  <strong>{isEl ? 'Επεξεργάσιμο Ηλεκτρολογικό CAD' : 'Editable Layered Electrical DXF'}</strong>
                  <p>
                    {isEl
                      ? 'Έτοιμο για AutoCAD / BricsCAD με ξεχωριστά layers φωτισμού, ρευματοδοτών, σωληνώσεων, συμβόλων IEC και ετικετών.'
                      : 'Ready for AutoCAD / BricsCAD with separate electrical layers for lighting, sockets, conduits, IEC symbols, and annotations.'}
                  </p>
                </div>
                <div className="deliverable-tile">
                  <span className="deliv-code mono">Excel .XLSX</span>
                  <strong>{isEl ? 'Αναλυτική Προμέτρηση BOQ (SEC 01–10)' : 'Cyprus BOQ & Schedule (SEC 01–10)'}</strong>
                  <p>
                    {isEl
                      ? 'Δίγλωσση προμέτρηση σε EUR με ΦΠΑ Κύπρου ή κενές τιμές μονάδας για διαγωνισμούς εργολάβων.'
                      : 'Bilingual EN/EL BOQ in EUR with Cyprus VAT or blank tender rates ready for contractor pricing.'}
                  </p>
                </div>
                <div className="deliverable-tile">
                  <span className="deliv-code mono">EAC HMY 58.18-1</span>
                  <strong>{isEl ? 'Έντυπο ΑΗΚ & Τεύχος Υπολογισμών ΕΤΕΚ' : 'EAC Form HMY 58.18-1 & ETEK Report'}</strong>
                  <p>
                    {isEl
                      ? 'Προσυμπληρωμένο έντυπο αίτησης ΑΗΚ και πλήρες τεύχος υπολογισμών BS 7671 & EN 12464-1.'
                      : 'Pre-filled Cyprus EAC application form plus full auditable BS 7671 & EN 12464-1 calculation schedules.'}
                  </p>
                </div>
              </div>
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
      )}
    </main>
  )
}
