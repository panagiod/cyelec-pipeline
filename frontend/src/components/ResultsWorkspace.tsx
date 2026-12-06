import { Fragment, useEffect, useMemo, useState } from 'react'
import { buildOverridesPayload, pdfPageImageApi } from '../api/client'
import type { I18nDict } from '../i18n'
import { sanitizeHtmlMarkup } from '../utils/sanitize'
import {
  IconLayers,
  IconModelTree,
  IconPrinter,
  IconSplitView,
  IconUpload,
} from './CadIcons'
import {
  formatBoqUnit,
  formatCircuitDescription,
  formatDeviceProtection,
  formatDeviceType,
  formatProjectTitle,
  formatReviewFlagMessage,
  formatRoomLabel,
  formatSeverity,
  formatSpdRequirement,
} from '../i18n/labels'
import type { InputStage } from '../state/inputPipeline'
import type {
  AlignMode,
  AnchorTarget,
  ArrayMode,
  AuthSession,
  BenchmarkId,
  BlueprintCrossCheckSnapshot,
  CadDrawerMode,
  CadLayerKey,
  CadOverridesState,
  CadSelection,
  CadTool,
  CircuitOverrideDraft,
  CustomCircuitDraft,
  CustomSubBoardDraft,
  CyElecBootstrapConfig,
  DraftingAids,
  EngineeringFormState,
  FloorRowSpec,
  MeasureMode,
  PlanSheet,
  SolvePreviewEnvelope,
  VectorPagePick,
  WorkbenchTabId,
} from '../types/cyelec'
import { CadContextMenu, type CadContextMenuTarget } from './CadContextMenu'
import { CadContextOptionsBar, CadToolStrip } from './CadDraftingBars'
import type { WorkflowStage } from './Header'
import { KnowledgeDrawerPanel } from './KnowledgeDrawerPanel'
import { LayersPalettePanel } from './LayersPalettePanel'
import { ModelTreePanel } from './ModelTreePanel'
import { ProjectSetupStudio } from './ProjectSetupStudio'
import { RichTooltip } from './RichTooltip'
import { BuildingSystemsPage, EacFormBrandingPage, SupplyStandardsPage } from './SettingsPages'
import { type ClearanceCircle, SvgSheetViewer } from './SvgSheetViewer'
import { WorkspacePanel } from './WorkspacePanel'

interface ResultsWorkspaceProps {
  config: CyElecBootstrapConfig
  dict: I18nDict
  uiLang: 'en' | 'el'
  guideTabHtml: string
  data: SolvePreviewEnvelope | null
  form: EngineeringFormState
  isDirty: boolean
  isSolving?: boolean
  hasSolvedUpload?: boolean
  solveError?: string | null
  primaryButtonText?: string
  primaryDisabled?: boolean
  session: AuthSession
  stage: InputStage
  benchmark: BenchmarkId
  activeStage: WorkflowStage
  activeTab: WorkbenchTabId
  cadDrawer: CadDrawerMode
  kbQuery: string
  onActiveTabChange: (tab: WorkbenchTabId) => void
  onCadDrawerChange: (mode: CadDrawerMode) => void
  planSheet: PlanSheet
  onPlanSheetChange: (sheet: PlanSheet) => void
  activeFloor?: string
  onActiveFloorChange?: (floor: string) => void
  blueprintCrossCheck?: BlueprintCrossCheckSnapshot | null
  overrides: CadOverridesState
  pendingEditsCount: number
  canUndo: boolean
  canRedo: boolean
  selection: CadSelection
  selectedDeviceIds?: string[]
  activeTool: CadTool
  placeDeviceType: string
  placeCircuitId?: string
  placeHeightMm?: string
  copySourceDeviceId?: string | null
  arrayMode?: ArrayMode
  arrayCount?: number
  arrayCols?: number
  arrayRows?: number
  brushCircuitId?: string
  switchGroupTag?: string
  measureMode?: MeasureMode
  clearanceRadiusMm?: number
  clearanceCircles?: ClearanceCircle[]
  draftingAids?: DraftingAids
  anchorTarget: AnchorTarget
  relocateMode: boolean
  hiddenLayers: Partial<Record<CadLayerKey, boolean>>
  isDownloading: boolean
  onSelect: (sel: CadSelection) => void
  onToggleMultiSelect?: (deviceId: string) => void
  onMarqueeSelect?: (deviceIds: string[]) => void
  onSelectSameType?: (deviceType: string) => void
  onSelectSameCircuit?: (circuitId: string) => void
  onClearMultiSelect?: () => void
  onToolChange: (tool: CadTool) => void
  onPlaceCircuitChange?: (cid: string) => void
  onPlaceHeightChange?: (h: string) => void
  placeAngleDeg?: number | null
  onPlaceAngleChange?: (angleDeg: number | null) => void
  autoSyncEnabled?: boolean
  onRotateDevices?: (deviceIds: string[], deltaDeg: number) => void
  onSetDeviceRotation?: (deviceId: string, angleDeg: number | null) => void
  onAutoOrientDevices?: (deviceIds: string[]) => void
  onArrayModeChange?: (m: ArrayMode) => void
  onArrayCountChange?: (n: number) => void
  onArrayColsChange?: (n: number) => void
  onArrayRowsChange?: (n: number) => void
  onBrushCircuitChange?: (cid: string) => void
  onSwitchGroupChange?: (tag: string) => void
  onMeasureModeChange?: (m: MeasureMode) => void
  onClearanceRadiusChange?: (rMm: number) => void
  onAddClearanceCircle?: (xMm: number, yMm: number) => void
  onClearClearanceCircles?: () => void
  onClearCopySource?: () => void
  onSetCopySource?: (deviceId: string) => void
  onAnchorTargetChange: (anchor: AnchorTarget) => void
  onToggleRelocateMode: (next?: boolean) => void
  onCancelCadMode: () => void
  onToggleLayer: (key: CadLayerKey) => void
  onApplyLayerPreset?: (hidden: Partial<Record<CadLayerKey, boolean>>) => void
  onResetLayers: () => void
  onSelectPlaceSymbol: (deviceType: string) => void
  onStartArrayWithSymbol?: (deviceType: string) => void
  onStartRelocateAnchor: (anchor: AnchorTarget) => void
  onPatchCircuit: (circuitId: string, patch: Partial<CircuitOverrideDraft>) => void
  onAddCustomSubBoard?: (sb: CustomSubBoardDraft) => void
  onDeleteSubBoard?: (boardId: string) => void
  onAddCustomCircuit?: (c: CustomCircuitDraft) => void
  onDeleteCircuit?: (circuitId: string) => void
  onApplyOverrides: () => void
  onResetOverrides: () => void
  onUndo: () => void
  onRedo: () => void
  onPlaceAt: (xMm: number, yMm: number, roomId: string) => void
  onPlaceArray?: (points: Array<{ xMm: number; yMm: number; roomId: string }>) => void
  onMoveAt: (xMm: number, yMm: number) => void
  onMoveDeviceTo?: (deviceId: string, xMm: number, yMm: number) => void
  onCopyPickOrStamp?: (targetDeviceId: string | null, xMm: number, yMm: number, roomId: string) => void
  onDuplicateDeviceOffset?: (deviceId: string, dxMm: number, dyMm: number) => void
  onEraseOrRestoreDevice?: (deviceId: string) => void
  onRestoreDevice?: (deviceId: string) => void
  onBrushCircuitDevice?: (deviceId: string, altPick: boolean) => void
  onLinkSwitchDevice?: (deviceId: string) => void
  onNudgeSelected?: (dxMm: number, dyMm: number) => void
  onAlignSelected?: (mode: AlignMode) => void
  onBatchAssignCircuit?: (cid: string) => void
  onBatchDeleteSelected?: () => void
  onRelocateAnchor: (anchor: AnchorTarget, xMm: number, yMm: number) => void
  onCursorMm: (coords: { xMm: number; yMm: number; snapLabel?: string } | null) => void
  onFilesSelected: (files: File[]) => void
  onClearFiles: () => void
  onFloorRowChange: (idx: number, patch: Partial<FloorRowSpec>) => void
  onLayerChoiceChange: (layerName: string, role: string) => void
  onVectorPickChange: (pageNo: number, patch: Partial<VectorPagePick>) => void
  onOpenBlueprintReview: () => void
  onExtractVectorFloors: () => void
  onCopyArchitectEmail: () => void
  onSelectDemo: (id: BenchmarkId) => void
  onTriggerFilePicker: () => void
  onDownloadZip: () => void
  onOpenHowToUse: () => void
  onOpenAuth: () => void
  onApiKeyChange: (apiKey: string) => void
  onLoadRevisionPreview?: (meta: {
    projectId: string
    projectName: string
    revisionNumber: number
    envelope: SolvePreviewEnvelope
  }) => void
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
  '11': 'boqSec11',
}

export function ResultsWorkspace({
  config,
  dict,
  uiLang,
  guideTabHtml,
  data,
  form,
  isDirty,
  isSolving = false,
  hasSolvedUpload = false,
  solveError = null,
  primaryButtonText,
  primaryDisabled = false,
  session,
  stage,
  benchmark,
  activeStage,
  activeTab,
  cadDrawer,
  kbQuery,
  onActiveTabChange,
  onCadDrawerChange,
  planSheet,
  onPlanSheetChange,
  activeFloor = 'ALL',
  onActiveFloorChange,
  blueprintCrossCheck = null,
  overrides,
  pendingEditsCount,
  canUndo,
  canRedo,
  selection,
  selectedDeviceIds = [],
  activeTool,
  placeDeviceType,
  placeCircuitId = '',
  placeHeightMm = '',
  copySourceDeviceId = null,
  arrayMode = 'linear',
  arrayCount = 4,
  arrayCols = 2,
  arrayRows = 2,
  brushCircuitId = '',
  switchGroupTag = 'a',
  measureMode = 'distance',
  clearanceRadiusMm = 3000,
  clearanceCircles = [],
  draftingAids,
  anchorTarget,
  relocateMode,
  hiddenLayers,
  isDownloading,
  onSelect,
  onToggleMultiSelect,
  onMarqueeSelect,
  onSelectSameType,
  onSelectSameCircuit,
  onClearMultiSelect,
  onToolChange,
  onPlaceCircuitChange,
  onPlaceHeightChange,
  placeAngleDeg = null,
  onPlaceAngleChange,
  autoSyncEnabled = true,
  onRotateDevices,
  onSetDeviceRotation,
  onAutoOrientDevices,
  onArrayModeChange,
  onArrayCountChange,
  onArrayColsChange,
  onArrayRowsChange,
  onBrushCircuitChange,
  onSwitchGroupChange,
  onMeasureModeChange,
  onClearanceRadiusChange,
  onAddClearanceCircle,
  onClearClearanceCircles,
  onClearCopySource,
  onSetCopySource,
  onAnchorTargetChange,
  onToggleRelocateMode,
  onCancelCadMode,
  onToggleLayer,
  onApplyLayerPreset,
  onResetLayers,
  onSelectPlaceSymbol,
  onStartArrayWithSymbol,
  onStartRelocateAnchor,
  onPatchCircuit,
  onAddCustomSubBoard,
  onDeleteSubBoard,
  onAddCustomCircuit,
  onDeleteCircuit,
  onApplyOverrides,
  onResetOverrides,
  onUndo,
  onRedo,
  onPlaceAt,
  onPlaceArray,
  onMoveAt,
  onMoveDeviceTo,
  onCopyPickOrStamp,
  onDuplicateDeviceOffset,
  onEraseOrRestoreDevice,
  onRestoreDevice,
  onBrushCircuitDevice,
  onLinkSwitchDevice,
  onNudgeSelected,
  onAlignSelected,
  onBatchAssignCircuit,
  onBatchDeleteSelected,
  onRelocateAnchor,
  onCursorMm,
  onFilesSelected,
  onClearFiles,
  onFloorRowChange,
  onLayerChoiceChange,
  onVectorPickChange,
  onOpenBlueprintReview,
  onExtractVectorFloors,
  onCopyArchitectEmail,
  onSelectDemo,
  onTriggerFilePicker,
  onDownloadZip,
  onOpenHowToUse,
  onOpenAuth,
  onApiKeyChange,
  onLoadRevisionPreview,
  onFormChange,
  onOpenFullscreen,
  onSearchKnowledge,
  onStatus,
}: ResultsWorkspaceProps) {
  const [splitPlanSld, setSplitPlanSld] = useState<boolean>(false)
  const [ctxMenuTarget, setCtxMenuTarget] = useState<CadContextMenuTarget | null>(null)
  const [selectedSldBoard, setSelectedSldBoard] = useState<string>('ALL')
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

  const uploadedFileSummary = (() => {
    switch (stage.kind) {
      case 'benchmark':
        return ''
      case 'cad_ready':
        return stage.files.length === 1
          ? stage.files[0].name
          : `${stage.files.length} ${isEl ? 'αρχεία' : 'files'}: ${stage.files.map((f) => f.name).join(', ')}`
      case 'traced_cad_ready':
        return `${stage.sourcePdfName} → ${stage.files.length} .dxf (${stage.roomCount} ${isEl ? 'χώροι' : 'rooms'})`
      case 'saved_revision':
        return `${stage.projectName} · v${stage.revisionNumber}`
      default:
        return stage.file.name
    }
  })()

  const availableFloors = (() => {
    if (!data?.floors || !data.floor_sheets) return []
    const valid = data.floors.filter((f) => Boolean(data.floor_sheets?.[f]))
    return valid.length >= 2 ? valid : []
  })()

  const effectiveFloor =
    availableFloors.length >= 2 && activeFloor !== 'ALL' && data?.floor_sheets?.[activeFloor]
      ? activeFloor
      : 'ALL'

  const formatFloorPillName = (flr: string): string => {
    const code = flr.toUpperCase()
    if (code === 'B1') return isEl ? 'B1 · Υπόγειο' : 'B1 · Basement'
    if (code === 'B2') return isEl ? 'B2 · Υπόγειο 2' : 'B2 · Basement 2'
    if (code === 'GF') return isEl ? 'GF · Ισόγειο' : 'GF · Ground Floor'
    if (code === 'M') return isEl ? 'M · Μεσοπάτωμα' : 'M · Mezzanine'
    if (code === '1F') return isEl ? '1F · 1ος Όροφος' : '1F · First Floor'
    if (code === '2F') return isEl ? '2F · 2ος Όροφος' : '2F · Second Floor'
    if (code === '3F') return isEl ? '3F · 3ος Όροφος' : '3F · Third Floor'
    if (code === 'RF') return isEl ? 'RF · Δώμα' : 'RF · Roof'
    return code
  }

  const floorStats = (() => {
    const map = new Map<string, { rooms: number; areaM2: number }>()
    for (const r of design?.building.rooms ?? []) {
      const cur = map.get(r.floor) ?? { rooms: 0, areaM2: 0 }
      cur.rooms += 1
      cur.areaM2 += r.area_m2
      map.set(r.floor, cur)
    }
    return map
  })()

  const stairFloors = (() => {
    const s = new Set<string>()
    for (const r of design?.building.rooms ?? []) {
      if (r.normalized_type === 'stairwell') s.add(r.floor)
    }
    return availableFloors.filter((f) => s.has(f))
  })()
  const hasLinkedStairwell = stairFloors.length >= 2

  const activeDrawingSvg = (() => {
    if (!data) return ''
    if (planSheet === 'paired_lp') {
      return data.paired_lp_svg || data.floorplan_svg
    }
    if (planSheet === 'roof_solar') {
      return data.roof_solar_svg || data.floorplan_svg
    }
    if (effectiveFloor !== 'ALL') {
      const flrSvg = data.floor_sheets?.[effectiveFloor]?.[planSheet]
      if (flrSvg) return flrSvg
    }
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

  const activeSheetPaper = (() => {
    const src = activeDrawingSvg || data?.floorplan_svg || ''
    if (!src) return null
    const sizeMatch = src.match(/data-paper-size="([^"]+)"/)
    const wMatch = src.match(/data-paper-w-mm="([^"]+)"/)
    const hMatch = src.match(/data-paper-h-mm="([^"]+)"/)
    const scaleMatch = src.match(/data-scale-denom="([^"]+)"/)
    if (!sizeMatch) return null
    return {
      code: sizeMatch[1],
      wMm: wMatch ? Math.round(Number(wMatch[1])) : 420,
      hMm: hMatch ? Math.round(Number(hMatch[1])) : 297,
      scaleDenom: scaleMatch ? Math.round(Number(scaleMatch[1])) : 50,
    }
  })()

  const mapBoqItemSection = (catRaw: string, descRaw: string): string => {
    const cat = catRaw.toLowerCase()
    const desc = descRaw.toLowerCase()
    if (cat.includes('builder') || cat.includes('bwic') || desc.includes('chasing') || desc.includes('preliminar')) {
      return '11'
    }
    if (cat.includes('testing') || cat.includes('commissioning')) return '10'
    if (cat.includes('knx')) return '09'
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
    const items = design?.boq?.items ?? []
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
    if (!map.has('10') && (design?.boq?.items?.length ?? 0) > 0) {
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

  const safeGuideHtml = useMemo(() => sanitizeHtmlMarkup(guideTabHtml), [guideTabHtml])

  const isUnpricedTender =
    Boolean(design?.boq) &&
    (Boolean(design?.boq?.is_tender_blank_rates || design?.boq?.tender_blank_rates) ||
      (form.tenderBlankRates && (design?.boq?.grand_total_eur ?? 0) === 0))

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

  const activeModeBanner = (() => {
    if (relocateMode) {
      return isEl
        ? `Κλικ στην κάτοψη για τοποθέτηση: ${anchorLabelMap[anchorTarget]}`
        : `Click anywhere on the floorplan to place ${anchorLabelMap[anchorTarget]}`
    }
    if (activeTool === 'place') {
      const symLabel = formatDeviceType(placeDeviceType, isEl)
      return isEl
        ? `Προσθήκη [${symLabel}] — κλικ στην κάτοψη (OSNAP ενεργό)`
        : `Placing [${symLabel}] — click on floorplan to stamp`
    }
    if (activeTool === 'array') {
      const symLabel = formatDeviceType(placeDeviceType, isEl)
      const countTxt = arrayMode === 'grid' ? `${arrayCols}×${arrayRows}` : `${arrayCount}×`
      return isEl
        ? `Σειρά [${countTxt} ${symLabel}] — κλικ 1ο & 2ο σημείο`
        : `Array [${countTxt} ${symLabel}] — click start & end points`
    }
    if (activeTool === 'move') {
      if (selectedDeviceIds.length > 1) {
        return isEl
          ? `Μετακίνηση ${selectedDeviceIds.length} συσκευών — κλικ νέας θέσης αναφοράς`
          : `Moving ${selectedDeviceIds.length} selected devices — click destination`
      }
      if (selection.kind === 'device') {
        return isEl
          ? `Μετακίνηση ${selection.deviceId} — σύρετε ή κάντε κλικ στη νέα θέση`
          : `Moving ${selection.deviceId} — drag or click new location`
      }
      return isEl
        ? 'Μετακίνηση — σύρετε οποιαδήποτε συσκευή ή κάντε κλικ για επιλογή'
        : 'Move Tool — drag any device directly or click to pick up'
    }
    if (activeTool === 'copy') {
      if (copySourceDeviceId) {
        return isEl
          ? `Αντιγραφή [${copySourceDeviceId}] — κλικ για τοποθέτηση αντιγράφων`
          : `Copying [${copySourceDeviceId}] — click repeatedly to stamp clones`
      }
      return isEl
        ? 'Αντιγραφή (CO) — κάντε κλικ σε συσκευή για επιλογή πηγής'
        : 'Copy Tool (CO) — click an existing device to pick source'
    }
    if (activeTool === 'erase') {
      return isEl
        ? 'Διαγραφή — κλικ σε συσκευή για αφαίρεση (ή σε × για επαναφορά)'
        : 'Erase Tool — click device to delete (click × marker to restore)'
    }
    if (activeTool === 'circuit_brush') {
      return brushCircuitId
        ? isEl
          ? `Πινέλο Κυκλώματος [${brushCircuitId}] — κλικ σε συσκευές για εκχώρηση`
          : `Circuit Brush [${brushCircuitId}] — click devices to assign`
        : isEl
          ? 'Πινέλο Κυκλώματος — επιλέξτε κύκλωμα ή Alt+κλικ σε συσκευή'
          : 'Circuit Brush — pick a circuit above or Alt+click a device'
    }
    if (activeTool === 'switch_link') {
      return isEl
        ? `Ομάδα Διακόπτη [${switchGroupTag}] — κλικ σε διακόπτη & φωτιστικά`
        : `Switch Group [${switchGroupTag}] — click switch & luminaires to link`
    }
    if (activeTool === 'measure') {
      if (measureMode === 'polyline') {
        return isEl
          ? 'Όδευση καλωδίου — κλικ κορυφές (διπλό κλικ / Enter για τέλος)'
          : 'Cable Run — click vertices (double-click or Enter to finish)'
      }
      if (measureMode === 'clearance') {
        const rm = (clearanceRadiusMm / 1000).toFixed(1)
        return isEl
          ? `Κύκλος ζώνης ${rm} m — κλικ στην κάτοψη για έλεγχο απόστασης`
          : `${rm} m Clearance Ring — click on bath/shower edge to drop zone`
      }
      return isEl
        ? 'Χάρακας μέτρησης — κλικ σε 2 σημεία (έλεγχος 3.0 m ΑΗΚ)'
        : 'Ruler — click 2 points to measure distance & 3.0 m EAC clearance'
    }
    if (activeTool === 'pan') {
      return isEl
        ? 'Μετατόπιση (Pan) — σύρετε την κάτοψη (ή κρατήστε Space)'
        : 'Pan Tool — drag anywhere on the floorplan (or hold Space)'
    }
    return null
  })()

  const stage1Tabs: Array<[WorkbenchTabId, string, string]> = [
    [
      'setup',
      isEl ? '1Α. Αρχεία & Κατόψεις' : '1A. Files & Plans',
      isEl ? 'Μεταφόρτωση DWG/DXF/IFC/PDF ή επιλογή δείγματος Κύπρου.' : 'Upload DWG/DXF/IFC/PDF floor plans or switch Cyprus demo buildings.',
    ],
    [
      'supply',
      isEl ? '1Β. Παροχή & Κανονισμοί' : '1B. Supply & Standards',
      isEl ? 'Προφίλ 17ης/18ης Έκδ., Γείωση TT/TN-S, Φ/Β & περιθώριο.' : 'Cyprus EAC 17th/18th edition, TT/TN-S earthing, Solar PV & derating.',
    ],
    [
      'systems',
      isEl ? '1Γ. Συστήματα Κτιρίου' : '1C. Building Systems',
      isEl ? 'Αρχιτεκτονική πίνακα, HVAC, EV, BESS, Πισίνα, KNX & ασθενή.' : 'Board protection mode, HVAC, EV, BESS, Pool, KNX, ELV & safety.',
    ],
  ]

  const flrCodeSfx = effectiveFloor !== 'ALL' ? `-${effectiveFloor}` : ''
  const planSheetDefs: Array<[PlanSheet, string, string, string]> = [
    [
      'combined',
      'btnSheetCombined',
      isEl ? `E-100${flrCodeSfx} Συνδυασμένη` : `E-100${flrCodeSfx} Combined`,
      isEl ? 'Όλα τα συστήματα σε 1 κάτοψη: φωτισμός, ισχύς, A/C, ασθενή & ζώνες λουτρού.' : 'All electrical disciplines together: lighting, power, HVAC, ELV & wet zones.',
    ],
    [
      'lighting',
      'btnSheetLighting',
      isEl ? `E-101${flrCodeSfx} Φωτισμός` : `E-101${flrCodeSfx} Lighting`,
      isEl ? 'Φωτιστικά LED, φωτιστικά ασφαλείας, διακόπτες & τόξα ελέγχου.' : 'LED luminaires, emergency lighting, wall switches & curved switch-drop arcs.',
    ],
    [
      'heatmap',
      'btnSheetHeatmap',
      isEl ? `E-101${flrCodeSfx} Χάρτης Lux` : `E-101${flrCodeSfx} Lux Heatmap`,
      isEl ? 'Χάρτης φωτεινότητας επιπέδου εργασίας (50–500+ lx) με κλίμακα EN 12464-1.' : '2D working-plane illuminance grid (50–500+ lx) verified against EN 12464-1.',
    ],
    [
      'power',
      'btnSheetPower',
      isEl ? `E-102${flrCodeSfx} Ισχύς` : `E-102${flrCodeSfx} Power`,
      isEl ? 'Ρευματοδότες 13A, συσκευές κουζίνας, απομονωτές A/C & ζώνες 3.0m.' : '13A sockets, kitchen FCUs, A/C isolators, EV wallbox & Sec 701 wet zones.',
    ],
    [
      'elv',
      'btnSheetElv',
      isEl ? `E-103${flrCodeSfx} Ασθενή` : `E-103${flrCodeSfx} ELV`,
      isEl ? 'Δίκτυο Cat6 RJ45, Wi-Fi AP, TV, θυροτηλεόραση & πυρανίχνευση.' : 'Cat6 RJ45 outlets, PoE Wi-Fi APs, TV, intercom & BS 5839 fire detection.',
    ],
    ...(data?.paired_lp_svg
      ? ([
          [
            'paired_lp',
            'btnSheetPairedLp',
            isEl ? 'E-105 Διπλό (Φ+Ι)' : 'E-105 Pair (L+P)',
            isEl
              ? 'Διπλή έγχρωμη κάτοψη A3: Φωτισμός (E-101) & Ισχύς (E-102) δίπλα-δίπλα.'
              : 'Side-by-side full-colour A3 sheet combining E-101 Lighting & E-102 Power.',
          ],
        ] as Array<[PlanSheet, string, string, string]>)
      : []),
    ...(data?.roof_solar_svg
      ? ([
          [
            'roof_solar',
            'btnSheetRoofSolar',
            isEl ? 'E-106 Δώμα & Ηλιακά' : 'E-106 Roof & Solar',
            isEl
              ? 'Ηλιακά πλαίσια & ντεπόζιτα ανά διαμέρισμα (P/WH, P/PP), Φ/Β & Roof Garden DB-ROOF.'
              : 'Per-flat roof solar heaters & water tanks (P/WH, P/PP), PV array & DB-ROOF.',
          ],
        ] as Array<[PlanSheet, string, string, string]>)
      : []),
  ]

  const stage3Tabs: Array<[WorkbenchTabId, string, string]> = [
    [
      'circuits',
      dict.tabCircuits,
      isEl ? 'Τριφασική ισορροπία, φωτοτεχνία EN 12464 & πίνακας κυκλωμάτων BS 7671.' : '3-phase load balance, EN 12464 photometrics & full BS 7671 circuit table.',
    ],
    [
      'sld',
      dict.tabSld,
      isEl ? 'Μονογραμμικό διάγραμμα παροχής ΑΗΚ, SPD, ΔΔΕ/RCBO & αναχωρήσεων.' : 'Single-Line Diagram from EAC supply through main isolator, SPD & outgoing circuits.',
    ],
    [
      'riser',
      dict.tabRiser,
      isEl ? 'Κατακόρυφη στήλη διανομής και καλώδια υποπινάκων.' : 'Multi-floor vertical riser diagram and sub-main distribution feeders.',
    ],
    [
      'selectivity',
      dict.tabSelectivity,
      isEl ? 'Καμπύλες επιλεκτικότητας χρόνου-ρεύματος I-t.' : 'Time-current (I-t) breaker & RCD coordination selectivity curves.',
    ],
    [
      'boards',
      dict.tabBoards,
      isEl ? 'Όψεις ηλεκτρικών πινάκων DIN 18mm & εσωτερικός πίνακας κυκλωμάτων.' : 'Physical 18 mm DIN-rail board elevations & inside-door circuit directories.',
    ],
    [
      'flags',
      `${dict.tabFlags} (${isEl ? `${blockers}Κ/${warnings}Π` : `${blockers}B/${warnings}W`})`,
      isEl ? 'Αυτόματος έλεγχος συμμόρφωσης BS 7671, IEC 62305 & κανονισμών ΑΗΚ.' : 'Automated BS 7671, IEC 62305 & Cyprus EAC compliance blockers and warnings.',
    ],
    [
      'details',
      dict.tabDetails,
      isEl ? 'Τυπικές λεπτομέρειες κατασκευής, γείωσης & τεχνικές σημειώσεις ΑΗΚ.' : 'Standard construction details, TT earthing pit & Cyprus EAC general notes.',
    ],
  ]

  const stage4Tabs: Array<[WorkbenchTabId, string, string]> = [
    [
      'boq',
      dict.tabBoq,
      isEl ? 'Προμέτρηση υλικών & εργασιών σε EUR (Ενότητες 01–10) με ΦΠΑ ή κενές τιμές.' : 'Itemized Cyprus EUR Bill of Quantities (SEC 01–10) with VAT or blank tender rates.',
    ],
    [
      'eac_form',
      isEl ? 'Έντυπο ΑΗΚ & Εταιρεία' : 'EAC Form & Branding',
      isEl ? 'Στοιχεία υποστατικού ΑΗΚ Η.Μ.Υ. 58.18-1, μετρήσεις Μέρους 6 & σφραγίδα ΕΤΕΚ.' : 'Cyprus EAC Form HMY 58.18-1 metadata, Part 6 measurements & ETEK firm stamp.',
    ],
    [
      'export',
      dict.tabExportPack,
      isEl ? 'Επιθεώρηση και λήψη του πλήρους πακέτου υποβολής ZIP (PDF, DXF, Excel).' : 'Inspect and download the complete 1-click EAC submission ZIP bundle.',
    ],
    [
      'workspace',
      dict.tabWorkspace,
      isEl ? 'Αποθήκευση και σύγκριση εκδόσεων μελέτης στο Cloud.' : 'Save, reload, and diff project revisions in your cloud workspace.',
    ],
  ]

  const showDemoStrip =
    stage.kind === 'benchmark' &&
    !demoBannerDismissed &&
    activeTab !== 'setup' &&
    activeTab !== 'supply' &&
    activeTab !== 'systems' &&
    Boolean(design)

  const isStage1Page = activeTab === 'setup' || activeTab === 'supply' || activeTab === 'systems'
  const isStage2Page = activeTab === 'drawings' || activeTab === 'site'
  const isStage4Page =
    activeTab === 'boq' ||
    activeTab === 'eac_form' ||
    activeTab === 'export' ||
    activeTab === 'workspace'

  return (
    <main className="wb-main" id="resultsSection">
      {/* Auth Gate Banner when Production requires firm login */}
      {config.authRequired && !session.token && (
        <div id="authGateBanner" className="alert-card alert-warn pending-bar">
          <div>
            <strong>{isEl ? 'Απαιτείται σύνδεση' : 'Sign in required'}</strong> —{' '}
            <span>
              {isEl
                ? 'Το περιβάλλον παραγωγής απαιτεί λογαριασμό γραφείου ΕΤΕΚ.'
                : 'Production workspace requires an ETEK firm account.'}
            </span>
          </div>
          <button type="button" className="btn btn-primary btn-xs" style={{ width: 'auto' }} onClick={onOpenAuth}>
            {dict.signInRegister}
          </button>
        </div>
      )}

      {/* Slim 36px Live Engineering Telemetry Ribbon (hidden while uploaded plan awaits generation) */}
      {(stage.kind === 'benchmark' || Boolean(design)) && (
        <div className="telemetry-strip" id="telemetryStrip">
          <RichTooltip
            title={isEl ? 'Προτεινόμενη Παροχή ΑΗΚ & Φόρτιση' : 'Recommended Cyprus EAC Supply & Utilization'}
            badge={isEl ? 'ΤΙΜΟΛΟΓΙΟ ΑΗΚ' : 'EAC TARIFF'}
            description={
              isEl
                ? 'Επιλεγμένη βαθμίδα παροχής ΑΗΚ (π.χ. 3×60A, 3×80A, 3×200A CT) και ποσοστό χρήσης με βάση τη μέγιστη ταυτόχρονη ζήτηση.'
                : 'Selected Cyprus EAC incoming supply tier (3×40A..3×200A CT) and percentage utilization based on diversified peak demand.'
            }
            side="bottom"
          >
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
          </RichTooltip>

          <RichTooltip
            title={isEl ? 'Ταυτόχρονη / Εγκατεστημένη Ισχύς' : 'Diversified vs Connected Total Load'}
            badge="BS 7671 OSG"
            description={
              isEl
                ? 'Αριστερά: Μέγιστη αναμενόμενη ισχύς με συντελεστές ετεροχρονισμού (kVA). Δεξιά: Άθροισμα ονομαστικής ισχύος όλων των κυκλωμάτων.'
                : 'Left: Diversified maximum demand after BS 7671 On-Site Guide diversity factors (kVA). Right: Sum of total connected circuit loads.'
            }
            side="bottom"
          >
            <div className="telem-item">
              <span className="telem-lbl">{dict.kpiLoad}</span>
              <strong className="mono" id="kpiLoad">
                {design
                  ? `${design.eac_compliance.total_diversified_kva.toFixed(1)} / ${design.eac_compliance.total_connected_kva.toFixed(1)} kVA`
                  : '—'}
              </strong>
            </div>
          </RichTooltip>

          <RichTooltip
            title={isEl ? 'Ασυμμετρία Φάσεων & Συνολικό Μήκος Σωληνώσεων' : '3-Phase Imbalance & Routed Cable Length'}
            badge={isEl ? 'ΣΤΟΧΟΣ ≤ 10%' : '≤ 10% TARGET'}
            description={
              isEl
                ? 'Ποσοστό ασυμμετρίας μεταξύ L1/L2/L3 (στόχος ΑΗΚ ≤ 10%) και συνολικό δρομολογημένο μήκος καλωδίων/σωληνώσεων.'
                : 'Max phase current spread across L1/L2/L3 (EAC target ≤ 10%) alongside total routed horizontal + vertical conduit length.'
            }
            side="bottom"
          >
            <div className="telem-item">
              <span className="telem-lbl">{dict.kpiBalance}</span>
              <strong className="mono" id="kpiBalance">
                {design && spatial
                  ? `${(design.phase_balance?.imbalance_pct ?? 0).toFixed(2)}% · ${spatial.total_conduit_m.toFixed(0)} m`
                  : '—'}
              </strong>
            </div>
          </RichTooltip>

          <RichTooltip
            title={isEl ? 'Προμέτρηση BOQ (Κλικ για Άνοιγμα)' : 'Estimated Cyprus BOQ Total (Click to Open)'}
            badge={isEl ? 'EUR + ΦΠΑ' : 'EUR + VAT'}
            description={
              isEl
                ? 'Συνολικό ενδεικτικό κόστος υλικών & εργασίας σε EUR (ή λειτουργία Κενών Τιμών Προσφοράς). Κάντε κλικ για την αναλυτική προμέτρηση.'
                : 'Total estimated Cyprus supply & installation cost in EUR (or Unpriced Tender mode). Click to open the 10-section BOQ schedule.'
            }
            side="bottom"
          >
            <button
              type="button"
              className="telem-item telem-btn"
              onClick={() => onActiveTabChange('boq')}
            >
              <span className="telem-lbl">{dict.kpiBoq}</span>
              <strong className="mono" id="kpiBoq">
                {design?.boq
                  ? isUnpricedTender
                    ? dict.unpricedTender
                    : `€${design.boq.grand_total_eur.toLocaleString('en-US', {
                        minimumFractionDigits: 0,
                        maximumFractionDigits: 0,
                      })}`
                  : '—'}
              </strong>
            </button>
          </RichTooltip>

          <RichTooltip
            title={isEl ? 'Πύλη Συμμόρφωσης ΕΤΕΚ (Κλικ για Λεπτομέρειες)' : 'ETEK Regulatory Compliance Gate (Click to Inspect)'}
            badge={isEl ? 'Κρ. / Πρ. / Πλ.' : 'B / W / I'}
            description={
              isEl
                ? 'Κ = Κρίσιμα σφάλματα (πρέπει να είναι 0 για υποβολή), Π = Προειδοποιήσεις μηχανικού, Πλ = Ενημερωτικές σημειώσεις BS 7671 / ΑΗΚ.'
                : 'B = Compliance Blockers (must be 0 for sign-off), W = Engineering Warnings, I = Informative BS 7671 / EAC audit notes.'
            }
            side="bottom"
          >
            <button
              type="button"
              className={`telem-item telem-btn ${gateTone}`}
              onClick={() => onActiveTabChange('flags')}
            >
              <span className="telem-lbl">{dict.kpiGate}</span>
              <strong className="mono" id="kpiGate">
                {design
                  ? isEl
                    ? `${blockers}Κ · ${warnings}Π · ${infos}Πλ`
                    : `${blockers}B · ${warnings}W · ${infos}I`
                  : '—'}
              </strong>
            </button>
          </RichTooltip>
        </div>
      )}

      {/* Active Uploaded Project Bar + Guided Next-Step Action (on non-setup pages) */}
      {stage.kind !== 'benchmark' && activeTab !== 'setup' && (
        <div
          id="fileStatusRow"
          className={`file-chip uploaded-global-bar ${design ? 'is-solved' : 'is-pending'}`}
        >
          <div className="uploaded-bar-left">
            <span className="uploaded-plan-pill mono">{isEl ? 'ΤΟ ΕΡΓΟ ΣΑΣ' : 'YOUR PLAN'}</span>
            <span id="fileStatusTxt" title={uploadedFileSummary}>
              {uploadedFileSummary}
            </span>
            {design && (
              <span className="uploaded-bar-meta mono">
                · {design.building.rooms.length} {isEl ? 'χώροι' : 'rooms'} ·{' '}
                {design.building.total_floor_area_m2.toFixed(0)} m² · {design.circuits.length}{' '}
                {isEl ? 'κυκλ.' : 'ckts'}
              </span>
            )}
          </div>
          <div style={{ display: 'flex', gap: '6px', flexShrink: 0, flexWrap: 'wrap' }}>
            {!design ? (
              <button
                type="button"
                className="btn btn-primary btn-xs"
                style={{ width: 'auto' }}
                disabled={primaryDisabled || isSolving}
                onClick={onApplyOverrides}
              >
                {isSolving ? dict.solvingBtn : `⚡ ${primaryButtonText || dict.generatePlansBtn}`}
              </button>
            ) : isStage2Page ? (
              <button
                type="button"
                className="btn btn-accent btn-xs"
                onClick={() => onActiveTabChange('circuits')}
              >
                {isEl ? 'Επόμενο: Κυκλώματα & Πίνακες →' : 'Next: Circuits & Boards →'}
              </button>
            ) : activeStage === 3 ? (
              <button
                type="button"
                className="btn btn-accent btn-xs"
                onClick={() => onActiveTabChange('boq')}
              >
                {isEl ? 'Επόμενο: BOQ & Υποβολή →' : 'Next: BOQ & Export →'}
              </button>
            ) : activeTab !== 'export' ? (
              <button
                type="button"
                className="btn btn-accent btn-xs"
                onClick={() => onActiveTabChange('export')}
              >
                {isEl ? 'Επόμενο: Πακέτο ZIP →' : 'Next: Export ZIP Pack →'}
              </button>
            ) : null}
            <button
              type="button"
              className="btn btn-secondary btn-xs"
              onClick={() => onActiveTabChange('setup')}
            >
              {isEl ? 'Αρχείο & Επίπεδα' : 'Files & Layers'}
            </button>
            <button
              id="btnClearFiles"
              type="button"
              className="btn btn-secondary btn-xs"
              onClick={onClearFiles}
            >
              {dict.clearFile}
            </button>
          </div>
        </div>
      )}

      {/* Dismissible 1-Row Demo Notice */}
      {showDemoStrip && design && (
        <div className="demo-strip" id="demoStrip">
          <div className="demo-strip-left">
            <span className="demo-dot" />
            <span>
              {dict.demoStripPrefix}{' '}
              <strong>{formatProjectTitle(design.building.project_name, isEl)}</strong>
            </span>
          </div>
          <div className="demo-strip-actions">
            <button
              type="button"
              className="btn btn-primary btn-xs"
              onClick={onTriggerFilePicker}
            >
              <IconUpload size={12} />
              <span>{dict.demoStripUploadCta}</span>
            </button>
            <button
              type="button"
              className="btn btn-secondary btn-xs"
              onClick={() => onActiveTabChange('setup')}
            >
              {isEl ? 'Δείγματα' : 'Demos'}
            </button>
            <button
              type="button"
              className="demo-dismiss-btn"
              aria-label={isEl ? 'Απόκρυψη ειδοποίησης δείγματος' : 'Dismiss demo notice'}
              onClick={() => setDemoBannerDismissed(true)}
            >
              ✕
            </button>
          </div>
        </div>
      )}

      {/* Pinned Pending CAD Overrides Bar (floating zero-jump pill when Auto-Sync is ON) */}
      {pendingEditsCount > 0 && (
        <div
          id="pendingEditsBar"
          className={`alert-card pending-bar ${autoSyncEnabled ? 'is-auto-floating' : 'alert-warn'}`}
        >
          <span>
            {autoSyncEnabled && <span className="sb-sync-dot" aria-hidden="true" />}
            <strong>{pendingEditsCount}</strong>{' '}
            {autoSyncEnabled
              ? isEl
                ? 'αυτόματη ενημέρωση σχεδίου & BOQ…'
                : 'auto-updating plan & BOQ…'
              : dict.pendingOverrides}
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
              {autoSyncEnabled ? (isEl ? 'Εφαρμογή τώρα' : 'Apply now') : dict.applyOverrides}
            </button>
            <button type="button" className="btn btn-secondary btn-xs" onClick={onResetOverrides}>
              {dict.clearOverrides}
            </button>
          </div>
        </div>
      )}

      {/* STAGE 1: Separated Project & Specification Pages (1A Files, 1B Supply, 1C Systems) */}
      {isStage1Page && (
        <div className="stage1-shell">
          <div className="sub-bar stage1-subbar" role="tablist" aria-label="Project Setup Sections">
            <div className="sub-bar-group">
              {stage1Tabs.map(([id, label, desc]) => (
                <RichTooltip key={id} title={label} description={desc} side="bottom">
                  <button
                    id={`subTab_${id}`}
                    type="button"
                    role="tab"
                    aria-selected={activeTab === id}
                    className={`tab-btn tab ${activeTab === id ? 'active' : ''}`}
                    onClick={() => onActiveTabChange(id)}
                  >
                    {label}
                  </button>
                </RichTooltip>
              ))}
            </div>
          </div>

          {activeTab === 'setup' && (
            <ProjectSetupStudio
              config={config}
              dict={dict}
              uiLang={uiLang}
              benchmark={benchmark}
              stage={stage}
              data={data}
              isSolving={isSolving}
              hasSolvedUpload={hasSolvedUpload}
              solveError={solveError}
              primaryButtonText={primaryButtonText}
              primaryDisabled={primaryDisabled}
              onPrimaryAction={onApplyOverrides}
              onFilesSelected={onFilesSelected}
              onClearFiles={onClearFiles}
              onSelectDemo={onSelectDemo}
              onFloorRowChange={onFloorRowChange}
              onLayerChoiceChange={onLayerChoiceChange}
              onVectorPickChange={onVectorPickChange}
              onOpenBlueprintReview={onOpenBlueprintReview}
              onExtractVectorFloors={onExtractVectorFloors}
              onCopyArchitectEmail={onCopyArchitectEmail}
              onOpenFloorplan={() => onActiveTabChange('drawings')}
              onNavigate={onActiveTabChange}
              onDownloadZip={onDownloadZip}
              onOpenHowToUse={onOpenHowToUse}
              onTriggerFilePicker={onTriggerFilePicker}
            />
          )}

          {activeTab === 'supply' && (
            <SupplyStandardsPage
              dict={dict}
              uiLang={uiLang}
              form={form}
              buildingType={data?.result?.design?.building?.building_type}
              isDirty={isDirty}
              awaitingUploadGenerate={stage.kind !== 'benchmark' && !hasSolvedUpload}
              primaryActionLabel={primaryButtonText}
              primaryDisabled={primaryDisabled || isSolving}
              onChange={onFormChange}
              onApply={onApplyOverrides}
              onNavigate={onActiveTabChange}
            />
          )}

          {activeTab === 'systems' && (
            <BuildingSystemsPage
              dict={dict}
              uiLang={uiLang}
              form={form}
              isDirty={isDirty}
              awaitingUploadGenerate={stage.kind !== 'benchmark' && !hasSolvedUpload}
              primaryActionLabel={primaryButtonText}
              primaryDisabled={primaryDisabled || isSolving}
              onChange={onFormChange}
              onApply={onApplyOverrides}
              onNavigate={onActiveTabChange}
            />
          )}
        </div>
      )}

      {/* Clean Awaiting-Generation Card when user uploaded a plan & clicks Stage 2 / 3 / 4 before generating */}
      {!isStage1Page &&
        activeTab !== 'knowledge' &&
        activeTab !== 'guide' &&
        activeTab !== 'eac_form' &&
        activeTab !== 'workspace' &&
        stage.kind !== 'benchmark' &&
        !data && (
          <div className="surface-card awaiting-generate-card" id="awaitingGenerateCard">
            <div className="page-step-kicker">
              {isEl ? 'ΤΟ ΑΡΧΕΙΟ ΣΑΣ ΕΙΝΑΙ ΕΤΟΙΜΟ ΓΙΑ ΕΠΙΛΥΣΗ' : 'UPLOADED PLAN READY TO GENERATE'}
            </div>
            <h3>{uploadedFileSummary}</h3>
            <p>
              {isSolving
                ? isEl
                  ? 'Εκτελείται η ανάλυση της αρχιτεκτονικής κάτοψης και ο υπολογισμός BS 7671 / ΑΗΚ…'
                  : 'Running architectural geometry analysis and BS 7671 / Cyprus EAC circuit calculations…'
                : isEl
                  ? 'Πατήστε παρακάτω για να δημιουργηθούν οι ηλεκτρολογικές κατόψεις (E-100..E-104), το μονογραμμικό (E-201), οι πίνακες DIN (E-204) και η προμέτρηση BOQ για το δικό σας αρχείο.'
                  : 'Click below to generate your complete electrical floorplans (E-100..E-104), Single-Line Diagram (E-201), DIN-rail board elevations (E-204), and Cyprus EUR BOQ.'}
            </p>
            <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                style={{ width: 'auto' }}
                disabled={primaryDisabled || isSolving}
                onClick={onApplyOverrides}
              >
                {isSolving
                  ? dict.solvingBtn
                  : `⚡ ${primaryButtonText || dict.generatePlansBtn} →`}
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => onActiveTabChange('setup')}
              >
                ← {isEl ? 'Επιστροφή στα Αρχεία & Επίπεδα' : 'Back to Files & Layers'}
              </button>
            </div>
          </div>
        )}

      {/* STAGE 2: Full-Bleed Interactive Floorplan CAD Studio + Focused Collapsible CAD Drawer */}
      {isStage2Page && data && (
        <div className="surface-card cad-studio-card">
          {activeTab === 'drawings' && availableFloors.length >= 2 && (
            <div
              id="floorPlanBar"
              className="floor-plan-bar"
              role="tablist"
              aria-label={isEl ? 'Επιλογή Ορόφου Κάτοψης' : 'Dedicated Floor Plan Selector'}
            >
              <div className="floor-plan-bar-left">
                <span className="floor-bar-kicker">
                  {isEl ? 'ΚΑΤΟΨΕΙΣ ΟΡΟΦΩΝ' : 'FLOOR PLANS'}
                </span>
                {availableFloors.map((flr) => {
                  const st = floorStats.get(flr)
                  const isActive = effectiveFloor === flr
                  return (
                    <button
                      key={flr}
                      id={`floorBtn_${flr}`}
                      type="button"
                      role="tab"
                      aria-selected={isActive}
                      className={`floor-pill ${isActive ? 'active' : ''}`}
                      onClick={() => onActiveFloorChange?.(flr)}
                    >
                      <span>{formatFloorPillName(flr)}</span>
                      {st && (
                        <span className="floor-pill-meta mono">
                          {st.rooms}
                          {isEl ? ' χώρ.' : 'r'} · {st.areaM2.toFixed(0)} m²
                        </span>
                      )}
                    </button>
                  )
                })}
                <button
                  id="floorBtn_ALL"
                  type="button"
                  role="tab"
                  aria-selected={effectiveFloor === 'ALL'}
                  className={`floor-pill ${effectiveFloor === 'ALL' ? 'active' : ''}`}
                  onClick={() => onActiveFloorChange?.('ALL')}
                >
                  {isEl ? 'Όλοι οι Όροφοι' : 'All Floors'}
                </button>
              </div>
              {hasLinkedStairwell && (
                <RichTooltip
                  title={
                    isEl
                      ? 'Κοινό Κύκλωμα Κλιμακοστασίου (BS 7671 Καν. 314.1)'
                      : 'Shared Cross-Floor Stairwell Circuit (BS 7671 Reg. 314.1)'
                  }
                  badge={
                    stairFloors.length >= 3
                      ? '1G2W + 1G-INT'
                      : isEl
                        ? '1G2W Δύο Κατευθ.'
                        : '1G2W 2-Way'
                  }
                  description={
                    isEl
                      ? `Το κλιμακοστάσιο (${stairFloors.join('–')}) τροφοδοτείται από ΕΝΑ κύριο πίνακα με διακόπτες δύο κατευθύνσεων (2-Way) / ενδιάμεσους (Intermediate), φωτιστικό ασφαλείας BS 5266 (EM), ανιχνευτή καπνού BS 5839 (SD) και χωρίς ρευματοδότες στα σκαλοπάτια.`
                      : `Stairwell across ${stairFloors.join('–')} is fed from ONE distribution board with cross-floor 2-way/intermediate switching, BS 5266 emergency lighting (EM), BS 5839 smoke detection (SD), and 0 tread sockets.`
                  }
                  side="bottom"
                >
                  <span id="stairLinkChip" className="stair-link-chip">
                    ⇅{' '}
                    {isEl
                      ? `Κλιμακοστάσιο ${stairFloors.join('–')} (${stairFloors.length >= 3 ? '1G2W+INT' : '1G2W'})`
                      : `Stairwell ${stairFloors.join('–')} (${stairFloors.length >= 3 ? '1G2W+INT' : '1G2W'})`}
                  </span>
                </RichTooltip>
              )}
            </div>
          )}

          <div
            className="sub-bar"
            role="tablist"
            aria-label={isEl ? 'Φύλλα Ηλεκτρολογικών Κατόψεων' : 'Electrical Plan Sheets'}
          >
            <div className="sub-bar-group">
              {planSheetDefs.map(([sh, btnId, lbl, tipDesc]) => (
                <RichTooltip key={sh} title={lbl} description={tipDesc} side="bottom">
                  <button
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
                </RichTooltip>
              ))}
              <RichTooltip
                title={dict.tabSite}
                badge="E-104"
                description={
                  isEl
                    ? 'Υπόγεια παροχή ΑΗΚ, φρεάτιο γείωσης TT, εξωτερικός φωτισμός & αυλόπορτα.'
                    : 'EAC incoming cable trench, TT earth inspection pit, driveway lighting & site boundaries.'
                }
                side="bottom"
              >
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
              </RichTooltip>
            </div>

            <div className="sub-bar-group">
              {activeTab === 'drawings' && (
                <>
                  <RichTooltip
                    title={isEl ? 'Δέντρο Χώρων & Κυκλωμάτων' : 'Toggle Model Tree Drawer'}
                    badge={isEl ? 'ΔΕΝΤΡΟ' : 'TREE'}
                    description={
                      isEl
                        ? 'Ανοίγει το δέντρο ορόφων, χώρων, πινάκων και κυκλωμάτων δίπλα στην κάτοψη.'
                        : 'Open or close the searchable Floors/Rooms & Boards/Circuits tree beside the floorplan.'
                    }
                    side="bottom"
                  >
                    <button
                      id="btnDrawerTree"
                      type="button"
                      className={`btn btn-xs ${cadDrawer === 'tree' ? 'btn-accent' : 'btn-secondary'}`}
                      onClick={() => onCadDrawerChange(cadDrawer === 'tree' ? 'none' : 'tree')}
                    >
                      <IconModelTree size={12} /> {dict.railTree}
                    </button>
                  </RichTooltip>

                  <RichTooltip
                    title={isEl ? 'Επίπεδα CAD & Παλέτα 42 Συμβόλων IEC' : 'Toggle CAD Layers & 42 IEC Symbols Drawer'}
                    badge={isEl ? 'ΕΠΙΠΕΔΑ + IEC' : 'LAYERS + IEC'}
                    description={
                      isEl
                        ? 'Εναλλαγή 12 επιπέδων CAD (0 ms), 6 προεπιλογές προβολής, αναζήτηση 42 συμβόλων IEC 60617 & μετακίνηση κύριων σημείων.'
                        : 'Toggle 12 instant CAD layers, 6 quick presets, search 42 IEC 60617 symbols to place/array, or relocate DB/Meter/Earth.'
                    }
                    side="bottom"
                  >
                    <button
                      id="btnDrawerCad"
                      type="button"
                      className={`btn btn-xs ${cadDrawer === 'cad' ? 'btn-accent' : 'btn-secondary'}`}
                      onClick={() => onCadDrawerChange(cadDrawer === 'cad' ? 'none' : 'cad')}
                    >
                      <IconLayers size={12} /> {dict.railCad}
                    </button>
                  </RichTooltip>
                </>
              )}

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

              {activeTab === 'drawings' && activeSheetPaper && (
                <RichTooltip
                  title={
                    isEl
                      ? `Μέγεθος Εκτύπωσης: ISO ${activeSheetPaper.code} (${activeSheetPaper.wMm}×${activeSheetPaper.hMm} mm) · 1:${activeSheetPaper.scaleDenom}`
                      : `Print Sheet: ISO ${activeSheetPaper.code} (${activeSheetPaper.wMm}×${activeSheetPaper.hMm} mm) · 1:${activeSheetPaper.scaleDenom}`
                  }
                  badge="ISO 5457"
                  description={
                    isEl
                      ? 'Το σχέδιο εκτυπώνεται σε ακριβή μετρική κλίμακα με περιθώριο αρχειοθέτησης 20 mm αριστερά, γραφική κλίμακα και πινακίδα ΕΤΕΚ. Κάντε κλικ για αλλαγή χαρτιού (A3/A2/A1) ή κλίμακας.'
                      : 'Plotted at exact true metric scale with 20 mm left filing margin, graphic scale bar & ETEK title block. Click to lock paper size (A3/A2/A1) or scale.'
                  }
                  side="bottom"
                >
                  <button
                    id="paperSpecChip"
                    type="button"
                    className="paper-spec-chip mono"
                    onClick={() => onActiveTabChange('export')}
                  >
                    <IconPrinter size={12} /> ISO {activeSheetPaper.code} ({activeSheetPaper.wMm}×{activeSheetPaper.hMm}mm) · 1:{activeSheetPaper.scaleDenom}
                  </button>
                </RichTooltip>
              )}

              {activeTab === 'drawings' && (
                <RichTooltip
                  title={isEl ? 'Διπλή Προβολή Κάτοψης + Μονογραμμικού' : 'Split View: Floorplan + Single-Line Diagram'}
                  badge="E-100 + E-201"
                  description={
                    isEl
                      ? 'Δείτε ταυτόχρονα την κάτοψη και το Μονογραμμικό E-201 με συγχρονισμένη επιλογή κυκλωμάτων.'
                      : 'View Floorplan and E-201 Single-Line Diagram side-by-side with live cross-highlighting.'
                  }
                  side="bottom"
                >
                  <button
                    id="btnSplitPlanSld"
                    type="button"
                    className={`btn btn-xs ${splitPlanSld ? 'btn-accent' : 'btn-secondary'}`}
                    onClick={() => setSplitPlanSld((v) => !v)}
                  >
                    <IconSplitView size={12} /> {splitPlanSld ? dict.hideSplit : dict.splitPlanSld}
                  </button>
                </RichTooltip>
              )}
            </div>
          </div>

          {activeTab === 'site' && (
            <SvgSheetViewer
              id="siteSvg"
              title={isEl ? 'E-104 Χωροταξικό & Γείωση' : 'E-104 Site & Earthing Plan'}
              exportTitle="E-104 Site & Earthing Plan"
              uiLang={uiLang}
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
                <CadToolStrip
                  dict={dict}
                  isEl={isEl}
                  activeTool={activeTool}
                  relocateMode={relocateMode}
                  anchorTarget={anchorTarget}
                  anchorLabelMap={anchorLabelMap}
                  showBlueprintRoomsBtn={
                    stage.kind === 'traced_cad_ready' && Boolean(stage.savedReview)
                  }
                  onToolChange={onToolChange}
                  onOpenCadDrawer={() => onCadDrawerChange('cad')}
                  onAnchorTargetChange={onAnchorTargetChange}
                  onToggleRelocateMode={onToggleRelocateMode}
                  onOpenBlueprintReview={onOpenBlueprintReview}
                />
              )

              const cadContextBar = (
                <CadContextOptionsBar
                  isEl={isEl}
                  activeTool={activeTool}
                  placeDeviceType={placeDeviceType}
                  placeCircuitId={placeCircuitId}
                  placeHeightMm={placeHeightMm}
                  copySourceDeviceId={copySourceDeviceId}
                  arrayMode={arrayMode}
                  arrayCount={arrayCount}
                  arrayCols={arrayCols}
                  arrayRows={arrayRows}
                  brushCircuitId={brushCircuitId}
                  switchGroupTag={switchGroupTag}
                  measureMode={measureMode}
                  clearanceRadiusMm={clearanceRadiusMm}
                  clearanceCount={clearanceCircles.length}
                  selectedDeviceIds={selectedDeviceIds}
                  singleSelectedDeviceId={selection.kind === 'device' ? selection.deviceId : null}
                  circuits={design?.circuits ?? []}
                  placeAngleDeg={placeAngleDeg}
                  onPlaceAngleChange={onPlaceAngleChange}
                  selectedDeviceAngleDeg={(() => {
                    if (selection.kind !== 'device') return null
                    const did = selection.deviceId
                    const ovr = overrides.deviceRotationOverridesDeg[did]
                    if (ovr !== undefined) return ovr
                    const cust = overrides.customDevices.find((d) => d.device_id === did)
                    if (cust?.wall_angle_deg !== undefined) return cust.wall_angle_deg
                    const pl = spatial?.devices.find((d) => d.device_id === did)
                    return pl?.wall_angle_deg ?? 0
                  })()}
                  selectedDeviceAngleManual={(() => {
                    if (selection.kind !== 'device') return false
                    const did = selection.deviceId
                    if (overrides.deviceRotationOverridesDeg[did] !== undefined) return true
                    const cust = overrides.customDevices.find((d) => d.device_id === did)
                    if (cust?.wall_angle_deg !== undefined) return true
                    const pl = spatial?.devices.find((d) => d.device_id === did)
                    return Boolean(pl?.rotation_is_manual)
                  })()}
                  onRotateSelected={(deltaDeg) => {
                    const ids =
                      selectedDeviceIds.length > 0
                        ? selectedDeviceIds
                        : selection.kind === 'device'
                          ? [selection.deviceId]
                          : []
                    if (ids.length > 0) onRotateDevices?.(ids, deltaDeg)
                  }}
                  onAutoOrientSelected={() => {
                    const ids =
                      selectedDeviceIds.length > 0
                        ? selectedDeviceIds
                        : selection.kind === 'device'
                          ? [selection.deviceId]
                          : []
                    if (ids.length > 0) onAutoOrientDevices?.(ids)
                  }}
                  onSetSelectedAngle={(angleDeg) => {
                    if (selection.kind === 'device') {
                      onSetDeviceRotation?.(selection.deviceId, angleDeg)
                    }
                  }}
                  onPlaceCircuitChange={(cid) => onPlaceCircuitChange?.(cid)}
                  onPlaceHeightChange={(h) => onPlaceHeightChange?.(h)}
                  onArrayModeChange={(m) => onArrayModeChange?.(m)}
                  onArrayCountChange={(n) => onArrayCountChange?.(n)}
                  onArrayColsChange={(n) => onArrayColsChange?.(n)}
                  onArrayRowsChange={(n) => onArrayRowsChange?.(n)}
                  onBrushCircuitChange={(cid) => onBrushCircuitChange?.(cid)}
                  onSwitchGroupChange={(tag) => onSwitchGroupChange?.(tag)}
                  onMeasureModeChange={(m) => onMeasureModeChange?.(m)}
                  onClearanceRadiusChange={(r) => onClearanceRadiusChange?.(r)}
                  onClearClearanceCircles={() => onClearClearanceCircles?.()}
                  onClearCopySource={() => onClearCopySource?.()}
                  onNudgeSelected={(dx, dy) => onNudgeSelected?.(dx, dy)}
                  onAlignSelected={(mode) => onAlignSelected?.(mode)}
                  onBatchAssignCircuit={(cid) => onBatchAssignCircuit?.(cid)}
                  onBatchDeleteSelected={() => onBatchDeleteSelected?.()}
                  onStartMoveSelected={() => onToolChange('move')}
                  onClearMultiSelect={() => onClearMultiSelect?.()}
                />
              )

              const floorplanExportTitle =
                planSheet === 'lighting'
                  ? `E-101${flrCodeSfx} Lighting Layout`
                  : planSheet === 'heatmap'
                    ? `E-101${flrCodeSfx} 2D Lux Heatmap`
                    : planSheet === 'power'
                      ? `E-102${flrCodeSfx} Power Layout`
                      : planSheet === 'elv'
                        ? `E-103${flrCodeSfx} ELV Fire Layout`
                        : planSheet === 'paired_lp'
                          ? 'E-105 Paired Lighting & Power Plan'
                          : planSheet === 'roof_solar'
                            ? 'E-106 Roof Solar Tanks & PV Plan'
                            : `E-100${flrCodeSfx} Combined Layout`

              const drawingViewer = (
                <>
                  <SvgSheetViewer
                    id="floorplanSvg"
                    title=""
                    exportTitle={floorplanExportTitle}
                    uiLang={uiLang}
                    svgMarkup={activeDrawingSvg}
                    isFloorplan
                    activeTool={activeTool}
                    placeDeviceType={placeDeviceType}
                    placeAngleDeg={placeAngleDeg}
                    copySourceDeviceId={copySourceDeviceId}
                    arrayMode={arrayMode}
                    arrayCount={arrayCount}
                    arrayCols={arrayCols}
                    arrayRows={arrayRows}
                    brushCircuitId={brushCircuitId}
                    measureMode={measureMode}
                    clearanceRadiusMm={clearanceRadiusMm}
                    clearanceCircles={clearanceCircles}
                    onAddClearanceCircle={onAddClearanceCircle}
                    onClearClearanceCircles={onClearClearanceCircles}
                    draftingAids={draftingAids}
                    relocateActive={relocateMode}
                    modeBanner={activeModeBanner}
                    onCancelMode={onCancelCadMode}
                    selection={selection}
                    selectedDeviceIds={selectedDeviceIds}
                    onToggleMultiSelect={onToggleMultiSelect}
                    onMarqueeSelect={onMarqueeSelect}
                    hiddenLayers={hiddenLayers}
                    pendingCustomDevices={unappliedCustomDevices}
                    movedDevicesMm={overrides.movedDevicesMm}
                    deletedDeviceIds={overrides.deletedDeviceIds}
                    deviceCircuitOverrides={overrides.deviceCircuitOverrides}
                    deviceRotationOverridesDeg={overrides.deviceRotationOverridesDeg}
                    switchGroupOverrides={overrides.switchGroupOverrides}
                    placedDevices={spatial?.devices ?? []}
                    onSelectEntity={onSelect}
                    onPlaceAt={onPlaceAt}
                    onPlaceArray={onPlaceArray}
                    onMoveAt={onMoveAt}
                    onMoveDeviceTo={onMoveDeviceTo}
                    onCopyPickOrStamp={onCopyPickOrStamp}
                    onEraseOrRestoreDevice={onEraseOrRestoreDevice}
                    onBrushCircuitDevice={onBrushCircuitDevice}
                    onLinkSwitchDevice={onLinkSwitchDevice}
                    onRelocateClick={(xMm, yMm) => {
                      onRelocateAnchor(anchorTarget, xMm, yMm)
                      onToggleRelocateMode(false)
                    }}
                    onCursorMm={onCursorMm}
                    onContextMenuTarget={setCtxMenuTarget}
                    onOpenFullscreen={onOpenFullscreen}
                    extraToolbar={cadDraftingToolbar}
                    contextBar={cadContextBar}
                  />
                  <CadContextMenu
                    target={ctxMenuTarget}
                    uiLang={uiLang}
                    selectedCount={selectedDeviceIds.length}
                    targetInSelection={Boolean(
                      ctxMenuTarget?.deviceId &&
                        selectedDeviceIds.includes(ctxMenuTarget.deviceId),
                    )}
                    onClose={() => setCtxMenuTarget(null)}
                    onInspectDevice={(devId) => onSelect({ kind: 'device', deviceId: devId })}
                    onMoveDevice={(devId) => {
                      onSelect({ kind: 'device', deviceId: devId })
                      onToggleRelocateMode(false)
                      onToolChange('move')
                    }}
                    onRotateDevice={(devId, deltaDeg) => {
                      const ids =
                        selectedDeviceIds.length > 1 && selectedDeviceIds.includes(devId)
                          ? selectedDeviceIds
                          : [devId]
                      onRotateDevices?.(ids, deltaDeg)
                    }}
                    onAutoOrientDevice={(devId) => {
                      const ids =
                        selectedDeviceIds.length > 1 && selectedDeviceIds.includes(devId)
                          ? selectedDeviceIds
                          : [devId]
                      onAutoOrientDevices?.(ids)
                    }}
                    onCopyDevice={(devId) => {
                      onToggleRelocateMode(false)
                      onToolChange('copy')
                      if (onSetCopySource) {
                        onSetCopySource(devId)
                      } else {
                        onCopyPickOrStamp?.(devId, ctxMenuTarget?.xMm ?? 0, ctxMenuTarget?.yMm ?? 0, '')
                      }
                    }}
                    onDuplicateOffset={(devId, dx, dy) => onDuplicateDeviceOffset?.(devId, dx, dy)}
                    onStartCircuitBrush={(cid) => {
                      if (cid) onBrushCircuitChange?.(cid)
                      onToggleRelocateMode(false)
                      onToolChange('circuit_brush')
                    }}
                    onStartSwitchLink={(devId) => {
                      onToggleRelocateMode(false)
                      onToolChange('switch_link')
                      onLinkSwitchDevice?.(devId)
                    }}
                    onSelectSameType={(dt) => onSelectSameType?.(dt)}
                    onSelectSameCircuit={(cid) => onSelectSameCircuit?.(cid)}
                    onDeleteDevice={(devId) => {
                      if (selectedDeviceIds.length > 1 && selectedDeviceIds.includes(devId)) {
                        onBatchDeleteSelected?.()
                      } else {
                        onEraseOrRestoreDevice?.(devId)
                      }
                    }}
                    onRestoreDevice={(devId) => onRestoreDevice?.(devId)}
                    onPlaceHere={(x, y, rid) => onPlaceAt(x, y, rid)}
                    onStartArray={() => {
                      onToggleRelocateMode(false)
                      onCadDrawerChange('cad')
                      onToolChange('array')
                    }}
                    onStartMeasure={() => {
                      onToggleRelocateMode(false)
                      onMeasureModeChange?.('distance')
                      onToolChange('measure')
                    }}
                    onDropClearance={(x, y) => onAddClearanceCircle?.(x, y)}
                    onRelocateAnchorHere={(anc, x, y) => onRelocateAnchor(anc, x, y)}
                    onResetLayers={onResetLayers}
                    onClearSelection={() => {
                      onClearMultiSelect?.()
                      onSelect({ kind: 'none' })
                    }}
                  />
                </>
              )

              const mainCanvasContent = (
                <div className="cad-canvas-col">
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
                            {fl.floor} ({isEl ? 'Σελ.' : 'P'}
                            {fl.pageNo}): {fl.roomCount} {isEl ? 'χώροι' : 'rooms'}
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
                            {dict.ccSourcePlanHdr}: {activeSrcFloor.floor} (
                            {isEl ? 'Σελ.' : 'P'}
                            {activeSrcFloor.pageNo})
                          </strong>
                          <div style={{ display: 'flex', gap: '4px', flexWrap: 'wrap' }}>
                            {blueprintCrossCheck.floors.map((fl, idx) => (
                              <button
                                key={fl.pageNo}
                                type="button"
                                className={`btn btn-xs ${idx === compareFloorIdx ? 'btn-accent' : 'btn-secondary'}`}
                                onClick={() => setCompareFloorIdx(idx)}
                              >
                                {fl.floor} ({isEl ? 'Σελ.' : 'P'}
                                {fl.pageNo})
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
                              {isEl ? 'Φόρτωση αρχικής κάτοψης...' : 'Loading source plan...'}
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
                          title={isEl ? 'E-201 Μονογραμμικό (Συνδεδεμένο)' : 'E-201 SLD (Linked)'}
                          exportTitle="E-201 Single-Line Diagram"
                          uiLang={uiLang}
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

              if (cadDrawer === 'none') {
                return mainCanvasContent
              }

              return (
                <div className="cad-workspace-split">
                  <div className="cad-side-drawer">
                    <div className="cad-drawer-hdr">
                      <strong>
                        {cadDrawer === 'tree'
                          ? isEl
                            ? '◫ Δέντρο Χώρων & Κυκλωμάτων'
                            : '◫ Model Tree & Circuits'
                          : isEl
                            ? '❖ Επίπεδα & Σύμβολα IEC'
                            : '❖ CAD Layers & IEC Symbols'}
                      </strong>
                      <button
                        type="button"
                        className="cad-drawer-close"
                        aria-label={isEl ? 'Κλείσιμο Πάνελ CAD' : 'Close CAD Drawer'}
                        onClick={() => onCadDrawerChange('none')}
                      >
                        ✕
                      </button>
                    </div>
                    <div className="cad-drawer-body">
                      {cadDrawer === 'tree' ? (
                        <ModelTreePanel
                          dict={dict}
                          uiLang={uiLang}
                          data={data}
                          selection={selection}
                          roomTypeOverrides={overrides.roomTypeOverrides}
                          overrides={overrides}
                          onSelect={onSelect}
                          onJumpToDrawings={() => onActiveTabChange('drawings')}
                          onJumpToSld={() => onActiveTabChange('sld')}
                          onAddCustomSubBoard={onAddCustomSubBoard}
                          onDeleteSubBoard={onDeleteSubBoard}
                          onAddCustomCircuit={onAddCustomCircuit}
                          onDeleteCircuit={onDeleteCircuit}
                        />
                      ) : (
                        <LayersPalettePanel
                          dict={dict}
                          uiLang={uiLang}
                          hiddenLayers={hiddenLayers}
                          heatmapSheetActive={activeTab === 'drawings' && planSheet === 'heatmap'}
                          activeTool={activeTool}
                          placeDeviceType={placeDeviceType}
                          placeCircuitId={placeCircuitId}
                          placeHeightMm={placeHeightMm}
                          circuits={design?.circuits ?? []}
                          onToggleLayer={onToggleLayer}
                          onApplyLayerPreset={onApplyLayerPreset}
                          onResetLayers={onResetLayers}
                          onSelectPlaceSymbol={onSelectPlaceSymbol}
                          onStartArrayWithSymbol={onStartArrayWithSymbol}
                          onPlaceCircuitChange={onPlaceCircuitChange}
                          onPlaceHeightChange={onPlaceHeightChange}
                          onStartRelocateAnchor={onStartRelocateAnchor}
                        />
                      )}
                    </div>
                  </div>
                  {mainCanvasContent}
                </div>
              )
            })()}
        </div>
      )}

      {/* STAGE 3: Engineering Calculations, SLD, Riser, Selectivity, Boards & ETEK Review */}
      {activeStage === 3 && Boolean(data) && (
        <div className="surface-card">
          <div className="sub-bar" role="tablist" aria-label="Engineering Views">
            <div className="sub-bar-group">
              {stage3Tabs.map(([id, label, desc]) => (
                <RichTooltip key={id} title={label} description={desc} side="bottom">
                  <button
                    id={tabIdAttr(id)}
                    type="button"
                    role="tab"
                    aria-selected={activeTab === id}
                    className={`tab-btn tab ${activeTab === id ? 'active' : ''}`}
                    onClick={() => onActiveTabChange(id)}
                  >
                    {label}
                  </button>
                </RichTooltip>
              ))}
            </div>
            <button
              type="button"
              className="btn btn-secondary btn-xs"
              onClick={() => onActiveTabChange('boq')}
            >
              {isEl ? 'Επόμενο: BOQ & Υποβολή →' : 'Next: BOQ & Export →'}
            </button>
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
                              <td>{formatRoomLabel(pc.room_label || pc.room_id, isEl)}</td>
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
                  </details>
                )}
              </div>

              <div className="data-table-wrap">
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
                            {c.cyprus_tag && form.circuitTagStyle !== 'sequential' ? (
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
                          <td>{c.spec.board_id ?? 'DB1'}</td>
                          <td>
                            {formatCircuitDescription(c.spec.description, isEl)}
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
                                    phase: (e.target.value || undefined) as
                                      | 'L1'
                                      | 'L2'
                                      | 'L3'
                                      | undefined,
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
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {activeTab === 'sld' &&
            data &&
            (() => {
              const boardMap = data.board_sld_svgs ?? {}
              const boardIds = Object.keys(boardMap)
              const effBoard =
                selectedSldBoard !== 'ALL' && boardMap[selectedSldBoard]
                  ? selectedSldBoard
                  : 'ALL'
              const activeSldSvg = effBoard === 'ALL' ? data.sld_svg : boardMap[effBoard]
              const activeTitle =
                effBoard === 'ALL'
                  ? isEl
                    ? 'E-201 Μονογραμμικό Διάγραμμα (Όλοι οι Πίνακες)'
                    : 'E-201 Single-Line Diagram (Master)'
                  : isEl
                    ? `E-201 Μονογραμμικό Πίνακα — ${effBoard}`
                    : `E-201 Single-Line Diagram — ${effBoard}`
              return (
                <div>
                  {boardIds.length >= 2 && (
                    <div
                      className="sld-board-pills"
                      style={{
                        display: 'flex',
                        flexWrap: 'wrap',
                        gap: '6px',
                        alignItems: 'center',
                        marginBottom: '8px',
                        padding: '6px 10px',
                        background: '#f8fafc',
                        border: '1px solid #cbd5e1',
                        borderRadius: '8px',
                      }}
                    >
                      <span style={{ fontSize: '11.5px', fontWeight: 700, color: '#334155' }}>
                        {isEl ? 'Φύλλο Πίνακα:' : 'Board SLD Sheet:'}
                      </span>
                      <button
                        type="button"
                        className={`btn btn-xs ${effBoard === 'ALL' ? 'btn-primary' : 'btn-secondary'}`}
                        style={{ width: 'auto' }}
                        onClick={() => setSelectedSldBoard('ALL')}
                      >
                        {isEl ? 'Γενικό (Όλοι)' : 'Master (All Boards)'}
                      </button>
                      {boardIds.map((bid) => (
                        <button
                          key={bid}
                          type="button"
                          className={`btn btn-xs ${effBoard === bid ? 'btn-primary' : 'btn-secondary'}`}
                          style={{ width: 'auto' }}
                          onClick={() => setSelectedSldBoard(bid)}
                        >
                          {bid}
                        </button>
                      ))}
                    </div>
                  )}
                  <SvgSheetViewer
                    id="sldSvg"
                    title={activeTitle}
                    exportTitle={
                      effBoard === 'ALL'
                        ? 'E-201 Single-Line Diagram'
                        : `E-201 SLD ${effBoard}`
                    }
                    uiLang={uiLang}
                    svgMarkup={activeSldSvg}
                    selection={selection}
                    onSelectEntity={onSelect}
                    onOpenFullscreen={onOpenFullscreen}
                  />
                </div>
              )
            })()}

          {activeTab === 'riser' && data && (
            <SvgSheetViewer
              id="riserSvg"
              title={
                isEl
                  ? 'E-202 Κατακόρυφη Στήλη & Πίνακες DIN'
                  : 'E-202 Riser & DIN-Rail DB Schedule'
              }
              exportTitle="E-202 Riser & DIN-Rail DB Schedule"
              uiLang={uiLang}
              svgMarkup={data.riser_svg}
              onOpenFullscreen={onOpenFullscreen}
            />
          )}

          {activeTab === 'selectivity' && data && (
            <SvgSheetViewer
              id="selectivitySvg"
              title={isEl ? 'E-203 Καμπύλες Επιλεκτικότητας I-t' : 'E-203 I-t Selectivity Curves'}
              exportTitle="E-203 I-t Selectivity Curves"
              uiLang={uiLang}
              svgMarkup={data.selectivity_svg}
              onOpenFullscreen={onOpenFullscreen}
            />
          )}

          {activeTab === 'boards' && data && (
            <SvgSheetViewer
              id="boardsSvg"
              title={
                isEl
                  ? 'E-204 Όψεις Κύριου & Δευτερευόντων Πινάκων'
                  : 'E-204 Main & Secondary Board Designs'
              }
              exportTitle="E-204 Main & Secondary Board Designs"
              uiLang={uiLang}
              svgMarkup={data.boards_svg}
              onOpenFullscreen={onOpenFullscreen}
            />
          )}

          {activeTab === 'details' && data && (
            <SvgSheetViewer
              id="detailsSvg"
              title={
                isEl
                  ? 'E-301 Λεπτομέρειες Κατασκευής & Σημειώσεις'
                  : 'E-301 Construction Details & Notes'
              }
              exportTitle="E-301 Construction Details & Notes"
              uiLang={uiLang}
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
          )}
        </div>
      )}

      {/* STAGE 4: BOQ, EAC Form & Firm Branding, Submission Deliverables Pack & Revisions */}
      {isStage4Page && (Boolean(data) || activeTab === 'eac_form' || activeTab === 'workspace') && (
        <div className="surface-card">
          <div className="sub-bar" role="tablist" aria-label="BOQ and Export Views">
            <div className="sub-bar-group">
              {stage4Tabs.map(([id, label, desc]) => (
                <RichTooltip key={id} title={label} description={desc} side="bottom">
                  <button
                    id={tabIdAttr(id)}
                    type="button"
                    role="tab"
                    aria-selected={activeTab === id}
                    className={`tab-btn tab ${activeTab === id ? 'active' : ''}`}
                    onClick={() => onActiveTabChange(id)}
                  >
                    {label}
                  </button>
                </RichTooltip>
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
                <RichTooltip
                  title={isEl ? 'Κενές Τιμές Μονάδας (Για Προσφορές)' : 'Blank-Rate Contractor Tender Mode'}
                  badge={isEl ? 'ΠΡΟΣΦΟΡΑ' : 'TENDER'}
                  description={
                    isEl
                      ? 'Αφαιρεί τις εκτιμώμενες τιμές EUR ώστε οι ηλεκτρολόγοι εργολάβοι να συμπληρώσουν τις δικές τους προσφορές στο Excel BOQ.'
                      : 'Clears estimated unit rates in the BOQ and Excel workbook so bidding electrical contractors can price their own tender.'
                  }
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
                </RichTooltip>
                <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                    <label htmlFor="boqPricingModeSel" style={{ fontSize: '11.5px', fontWeight: 600 }}>
                      {dict.boqPricingModeLabel}:
                    </label>
                    <select
                      id="boqPricingModeSel"
                      className="select"
                      style={{ width: 'auto' }}
                      value={form.boqPricingMode}
                      onChange={(e) =>
                        onFormChange(
                          'boqPricingMode',
                          e.target.value as 'itemized' | 'cyprus_per_point',
                        )
                      }
                    >
                      <option value="itemized">
                        {isEl
                          ? 'Αναλυτική (Μέτρα Καλωδίου + Υλικά)'
                          : 'Itemized (Cable m + Accessory)'}
                      </option>
                      <option value="cyprus_per_point">
                        {isEl
                          ? 'Ανά Σημείο Κύπρου (τιμή ανά σημείο + Οικοδομικά)'
                          : 'Cyprus Per-Point (τιμή ανά σημείο + BWIC)'}
                      </option>
                    </select>
                  </div>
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
                      <option value="0.19">
                        {isEl ? '19% (Κανονικός ΦΠΑ Κύπρου)' : '19% (Standard Cyprus VAT)'}
                      </option>
                      <option value="0.05">
                        {isEl ? '5% (Μειωμένος — Κύρια Κατοικία)' : '5% (Reduced Primary Residence)'}
                      </option>
                      <option value="0">{isEl ? '0% (Χωρίς ΦΠΑ)' : '0% (Excl. VAT)'}</option>
                    </select>
                  </div>
                </div>
              </div>

              <div className="data-table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>{isEl ? 'Κωδ.' : 'Code'}</th>
                      <th>{isEl ? 'Περιγραφή' : 'Description'}</th>
                      <th>{isEl ? 'Μον.' : 'Unit'}</th>
                      <th>{isEl ? 'Ποσ.' : 'Qty'}</th>
                      <th>{isEl ? 'Τιμή (€)' : 'Rate (€)'}</th>
                      <th>{isEl ? 'Σύνολο (€)' : 'Total (€)'}</th>
                    </tr>
                  </thead>
                  <tbody id="boqBody">
                    {boqGrouped.map(([sec, items]) => {
                      const secTitleKey = BOQ_SEC_KEYS[sec]
                      const secTitle = secTitleKey
                        ? dict[secTitleKey]
                        : isEl
                          ? `ΕΝΟΤΗΤΑ ${sec}`
                          : `SEC ${sec}`
                      return (
                        <Fragment key={sec}>
                          <tr className="boq-sec-row">
                            <td colSpan={6}>{secTitle}</td>
                          </tr>
                          {items.map((it) => (
                            <tr key={`${sec}-${it.item_no}`}>
                              <td className="mono">{it.item_no}</td>
                              <td>
                                {(isEl || form.reportLanguage === 'el') && it.description_el
                                  ? it.description_el
                                  : it.description_en}
                              </td>
                              <td>{formatBoqUnit(it.unit, isEl)}</td>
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
                        {isEl ? 'Υποσύνολο (χωρίς ΦΠΑ)' : 'Subtotal (excl. VAT)'}
                      </td>
                      <td className="mono" style={{ fontWeight: 700 }}>
                        €{(design.boq?.subtotal_eur ?? 0).toFixed(2)}
                      </td>
                    </tr>
                    <tr className="boq-total-row">
                      <td colSpan={5} style={{ textAlign: 'right', fontWeight: 700 }}>
                        {isEl ? 'ΦΠΑ' : 'VAT'} ({Math.round((design.boq?.vat_rate ?? 0.19) * 100)}%)
                      </td>
                      <td className="mono" style={{ fontWeight: 700 }}>
                        €{(design.boq?.vat_eur ?? 0).toFixed(2)}
                      </td>
                    </tr>
                    <tr className="boq-total-row">
                      <td colSpan={5} style={{ textAlign: 'right', fontWeight: 700 }}>
                        {isEl ? 'Γενικό Σύνολο' : 'Grand Total'}
                      </td>
                      <td className="mono" style={{ fontWeight: 700 }}>
                        €{(design.boq?.grand_total_eur ?? 0).toFixed(2)}
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {activeTab === 'eac_form' && (
            <EacFormBrandingPage
              dict={dict}
              uiLang={uiLang}
              form={form}
              isDirty={isDirty}
              onChange={onFormChange}
              onApply={onApplyOverrides}
              onNavigate={onActiveTabChange}
            />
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
                  style={{ width: 'auto' }}
                  disabled={isDownloading || isSolving || !data}
                  onClick={onDownloadZip}
                >
                  ⬇ {isDownloading ? dict.downloadingZipBtn : dict.downloadZipBtn}
                </button>
              </div>

              {(isDirty || pendingEditsCount > 0) && (
                <div
                  id="exportUnappliedNotice"
                  className="alert-card alert-info"
                  style={{ marginBottom: '12px', flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '8px' }}
                >
                  <span>
                    {isEl
                      ? 'Έχετε μη εφαρμοσμένες ρυθμίσεις ή αλλαγές CAD — το πακέτο ZIP θα τις συμπεριλάβει αυτόματα, ή πατήστε Επανυπολογισμό για ενημέρωση της προεπισκόπησης πρώτα.'
                      : 'You have unapplied settings or CAD edits — the downloaded ZIP automatically includes your latest changes, or click Recalculate to refresh on-screen previews first.'}
                  </span>
                  <button
                    type="button"
                    className="btn btn-accent btn-xs"
                    disabled={isSolving}
                    onClick={onApplyOverrides}
                  >
                    {isSolving ? dict.solvingBtn : dict.applyOverrides}
                  </button>
                </div>
              )}

              <div className="export-print-bar" id="exportPrintSettingsBar">
                <div className="export-print-controls">
                  <div className="export-print-field">
                    <label htmlFor="exportPaperSizeSel">
                      {isEl ? 'Χαρτί Εκτύπωσης Σχεδίων (ISO 216)' : 'Drawing Paper Size (ISO 216)'}
                    </label>
                    <select
                      id="exportPaperSizeSel"
                      className="select"
                      value={form.paperSize}
                      onChange={(e) =>
                        onFormChange(
                          'paperSize',
                          e.target.value as EngineeringFormState['paperSize'],
                        )
                      }
                    >
                      <option value="auto">
                        {isEl ? 'Αυτόματο (A3 · A2/A1 αν χρειάζεται)' : 'Auto (A3 · A2/A1 when needed)'}
                      </option>
                      <option value="A3">ISO A3 (420 × 297 mm)</option>
                      <option value="A2">ISO A2 (594 × 420 mm)</option>
                      <option value="A1">ISO A1 (841 × 594 mm)</option>
                    </select>
                  </div>

                  <div className="export-print-field">
                    <label htmlFor="exportDrawingScaleSel">
                      {isEl ? 'Μετρική Κλίμακα Κατόψεων' : 'Floorplan Metric Scale'}
                    </label>
                    <select
                      id="exportDrawingScaleSel"
                      className="select"
                      value={form.drawingScale}
                      onChange={(e) =>
                        onFormChange(
                          'drawingScale',
                          e.target.value as EngineeringFormState['drawingScale'],
                        )
                      }
                    >
                      <option value="auto">
                        {isEl ? 'Αυτόματη (1:50 προεπιλογή · 1:100)' : 'Auto (1:50 preferred · 1:100)'}
                      </option>
                      <option value="1:50">1:50 (20 mm = 1 m)</option>
                      <option value="1:100">1:100 (10 mm = 1 m)</option>
                      <option value="1:200">1:200 (5 mm = 1 m)</option>
                    </select>
                  </div>

                  {isDirty && (
                    <button
                      id="btnApplyPrintSettings"
                      type="button"
                      className="btn btn-accent btn-sm"
                      style={{ width: 'auto' }}
                      disabled={isSolving}
                      onClick={onApplyOverrides}
                    >
                      {isSolving
                        ? dict.solvingBtn
                        : isEl
                          ? '↻ Εφαρμογή στα Σχέδια'
                          : '↻ Apply to Drawings'}
                    </button>
                  )}
                </div>

                <div className="export-print-summary mono">
                  <span className="export-iso-pill">
                    {activeSheetPaper
                      ? `E-100..E-103: ISO ${activeSheetPaper.code} (${activeSheetPaper.wMm}×${activeSheetPaper.hMm}mm) · 1:${activeSheetPaper.scaleDenom}`
                      : 'E-100..E-103: ISO A3 (420×297mm) · 1:50'}
                  </span>
                  <span className="export-iso-pill">
                    {isEl
                      ? `E-204: ${Math.max(1, design?.din_rail_boards?.length ?? 1)} σελ. A3 (1/πίνακα)`
                      : `E-204: ${Math.max(1, design?.din_rail_boards?.length ?? 1)}× A3 (1/board)`}
                  </span>
                  <span className="export-iso-pill">
                    {isEl ? 'ΑΗΚ Η.Μ.Υ.: A4 Κάθετο' : 'EAC Form: A4 Portrait'}
                  </span>
                  <span className="export-iso-pill">
                    {isEl ? 'Τεύχος & BOQ: A4 Οριζόντιο' : 'Report & BOQ: A4 Landscape'}
                  </span>
                </div>
              </div>

              <div className="deliverables-grid">
                <div className="deliverable-tile">
                  <span className="deliv-code mono">
                    {activeSheetPaper
                      ? `ISO ${activeSheetPaper.code} · 1:${activeSheetPaper.scaleDenom} PDF`
                      : 'ISO A3/A2/A1 PDF'}
                  </span>
                  <strong>{isEl ? 'Πλήρες Σετ Σχεδίων E-100..E-301' : 'Complete E-100..E-301 Drawing Set'}</strong>
                  <p>
                    {isEl
                      ? 'Έτοιμα για εκτύπωση σε ακριβή μετρική κλίμακα (ISO 5457 με περιθώριο 20 mm αριστερά, γραφική κλίμακα & πινακίδα ΕΤΕΚ): E-100..E-104 & Χάρτης Φωτισμού 2D (Lux Heatmap) ανά όροφο, E-201..E-204 (1 σελίδα A3 ανά πίνακα) & E-301.'
                      : 'Print-ready at exact metric scale (ISO 5457 20 mm left filing margin, graphic scale bar & ETEK title block): per-floor E-100..E-104 & E-101 2D Lux Heatmap, E-201..E-204 (1 full A3 page per board) & E-301.'}
                  </p>
                </div>
                <div className="deliverable-tile">
                  <span className="deliv-code mono">AutoCAD .DXF + IFC4 .IFC</span>
                  <strong>
                    {isEl
                      ? 'Επεξεργάσιμο CAD (.DXF) & 3D BIM (.IFC4)'
                      : 'Editable Electrical CAD (.DXF) & 3D BIM (.IFC4)'}
                  </strong>
                  <p>
                    {isEl
                      ? 'Αρχεία AutoCAD / BricsCAD DXF σε Paper Space ISO (με ξεχωριστά επίπεδα IEC) συν τρισδιάστατο μοντέλο IFC4 BIM (electrical_model.ifc) για Revit / ArchiCAD με πίνακες, φωτιστικά, πρίζες, σωληνώσεις & κυκλώματα.'
                      : 'AutoCAD / BricsCAD DXF with true-scale ISO Paper Space & IEC layers plus a standards-compliant 3D IFC4 BIM model (electrical_model.ifc) for Revit / ArchiCAD containing boards, devices, conduits & circuits.'}
                  </p>
                </div>
                <div className="deliverable-tile">
                  <span className="deliv-code mono">Excel .XLSX (A4)</span>
                  <strong>
                    {isEl
                      ? 'Αναλυτική Προμέτρηση BOQ (Ενότητες 01–10)'
                      : 'Cyprus BOQ & Schedule (SEC 01–10)'}
                  </strong>
                  <p>
                    {isEl
                      ? 'Δίγλωσση προμέτρηση σε EUR με ΦΠΑ Κύπρου ή κενές τιμές μονάδας, ρυθμισμένη για εκτύπωση A4 οριζόντιο (1 σελίδα πλάτος).'
                      : 'Bilingual EN/EL BOQ in EUR with Cyprus VAT or blank tender rates, pre-configured for A4 Landscape fit-to-1-page-wide printing.'}
                  </p>
                </div>
                <div className="deliverable-tile">
                  <span className="deliv-code mono">
                    {isEl ? 'ΑΗΚ Ε-ΔΔ-516 & Η.Μ.Υ. 58.18-1 (Fillable PDF)' : 'EAC Ε-ΔΔ-516 & HMY 58.18-1 (Fillable PDF)'}
                  </span>
                  <strong>
                    {isEl
                      ? 'Συμπληρώσιμα Έντυπα ΑΗΚ / Η.Μ.Υ. AcroForm & Τεύχος ΕΤΕΚ'
                      : 'Fillable AcroForm EAC / HMY PDFs & ETEK Calc Report'}
                  </strong>
                  <p>
                    {isEl
                      ? 'Διαδραστικά συμπληρώσιμα PDF (AcroForm) για ΑΗΚ Ε-ΔΔ-516/707 και Η.Μ.Υ. 58.18-1 (με πεδία επιτόπιων μετρήσεων R1+R2, IR, Zs, RCD) + πλήρες τεύχος υπολογισμών BS 7671 & EN 12464-1.'
                      : 'Interactive fillable AcroForm PDFs for EAC Form Ε-ΔΔ-516/707 and HMY 58.18-1 (with editable site-test cells for R1+R2, IR, Zs, RCD ms) plus full BS 7671 & EN 12464-1 calculation reports.'}
                  </p>
                </div>
              </div>
            </div>
          )}

          {activeTab === 'workspace' && (
            <WorkspacePanel
              dict={dict}
              uiLang={uiLang}
              session={session}
              stripeConfigured={Boolean(config.stripeConfigured)}
              emailConfigured={Boolean(config.emailConfigured)}
              mailProvider={config.mailProvider ?? 'console'}
              currentResultPresent={Boolean(data)}
              currentBuilding={
                (data?.result.design.building as unknown as Record<string, unknown> | undefined) ??
                null
              }
              currentOverridesPayload={buildOverridesPayload(form, overrides)}
              onApiKeyChange={onApiKeyChange}
              onLoadRevisionPreview={onLoadRevisionPreview}
              onStatus={onStatus}
            />
          )}
        </div>
      )}

      {/* REFERENCE: Dedicated Standards Knowledge DB Studio */}
      {activeTab === 'knowledge' && (
        <div className="surface-card knowledge-page">
          <div className="page-hdr-card" style={{ marginBottom: '12px' }}>
            <div>
              <div className="page-step-kicker">
                {isEl ? 'ΑΝΑΦΟΡΑ · ΒΑΣΗ ΓΝΩΣΗΣ ΠΡΟΤΥΠΩΝ' : 'REFERENCE · LIVE STANDARDS KNOWLEDGE DB'}
              </div>
              <h2>{dict.kbTitle}</h2>
              <p>
                {isEl
                  ? 'Αναζητήστε απαιτήσεις BS 7671, EN 12464-1, DIN 18015, BS 5266, BS 5839, IEC 62305 και κανονισμών ΑΗΚ Κύπρου από 12 τεχνικά εγχειρίδια.'
                  : 'Search BS 7671, EN 12464-1, DIN 18015, BS 5266, BS 5839, IEC 62305, and Cyprus EAC clauses across 12 cited electrical engineering standards.'}
              </p>
            </div>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => onActiveTabChange('drawings')}
            >
              ← {isEl ? 'Επιστροφή στις Κατόψεις' : 'Back to Floorplans'}
            </button>
          </div>
          <KnowledgeDrawerPanel
            key={kbQuery || 'default'}
            dict={dict}
            uiLang={uiLang}
            session={session}
            initialQuery={kbQuery}
          />
        </div>
      )}

      {/* REFERENCE: Full ETEK / Cyprus EAC Engineering Guide */}
      {activeTab === 'guide' && (
        <div className="surface-card">
          <div
            // Defense-in-depth DOMPurify-sanitized ETEK guide HTML
            dangerouslySetInnerHTML={{ __html: safeGuideHtml }}
          />
        </div>
      )}
    </main>
  )
}
