import {
  Suspense,
  lazy,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useReducer,
  useRef,
  useState,
} from 'react'
import {
  ApiError,
  agentPatchApi,
  agentReconstructStreamApi,
  authMeApi,
  buildOverridesPayload,
  combineFilesToPdfApi,
  downloadBundleApi,
  exportTracedDxfApi,
  extractVectorPdfFloorsApi,
  fetchPreviewSheetApi,
  inspectDxfLayersApi,
  pdfAutoDetectApi,
  pdfPreflightApi,
  releaseStagedUploadApi,
  solveBenchmarkApi,
  solveBuildingPreviewApi,
  solveCadFilesApi,
  type PreviewRequestOptions,
} from './api/client'
import { CadLayersSidePanel } from './cad/CadLayersSidePanel'
import {
  cadLayersReducer,
  computeLayerEntityCounts,
  createInitialCadLayerState,
  isDeviceLocked,
  resolveDeviceLayerId,
} from './cad/layers'
import {
  IconAutoSync,
  IconCrosshair,
  IconGridDots,
  IconInspector,
  IconLayers,
  IconOrthoAngle,
  IconSnapMagnet,
} from './components/CadIcons'
import { CadContextOptionsBar } from './components/CadDraftingBars'
import { CursorCoordsReadout } from './components/CursorCoordsReadout'
import { Header, type WorkflowStage } from './components/Header'
import { PropertyInspector } from './components/PropertyInspector'
import { ResultsWorkspace, type LazySheetRequest } from './components/ResultsWorkspace'
import type { ClearanceCircle } from './components/SvgSheetViewer'
import { TopMenuBar, type RibbonTabKey } from './components/TopMenuBar'
import { getDict, isDictLoaded, loadDict, type I18nDict } from './i18n'
import {
  formatAnchorShort,
  formatCadTool,
  formatDeviceType,
  formatProjectTitle,
  formatRoomLabel,
} from './i18n/labels'
import {
  buildFloorsFromAutoDetect,
  buildTraceExportPayload,
  getCalibratedFloorsWithRooms,
  resolvePrimaryAction,
  type InputStage,
  type SavedBlueprintReviewSnapshot,
} from './state/inputPipeline'
import { EMPTY_CAD_OVERRIDES, useCadOverrides } from './state/useCadOverrides'
import {
  DEFAULT_DRAFTING_AIDS,
  GRID_STEP_OPTIONS,
  computeAlignedCoords,
  getEffectiveDeviceCoord,
  normalizeAngleDeg,
} from './utils/cadGeometry'
import { createCursorEmitter } from './utils/cursorEmitter'
import { mergeLazySheetIntoEnvelope, resolveActiveSheetId } from './utils/lazySheets'
import { safeStorageGet, safeStorageRemove, safeStorageSet } from './utils/sanitize'
import { resolveShortcutKey } from './utils/shortcuts'
import type {
  AgentCriticPatchOp,
  AlignMode,
  AnchorTarget,
  ArrayMode,
  AuthSession,
  BenchmarkId,
  BlueprintCrossCheckSnapshot,
  CadDrawerMode,
  CadOverridesState,
  CadSelection,
  CadTool,
  CustomDeviceDraft,
  CyElecBootstrapConfig,
  DraftingAids,
  EngineeringFormState,
  ExportedFloorDxf,
  FloorRowSpec,
  MeasureMode,
  PlacedDeviceModel,
  PlanSheet,
  SolvePreviewEnvelope,
  TracedFloorState,
  VectorPagePick,
  WorkbenchTabId,
} from './types/cyelec'

import type { FullscreenSvgModal as FullscreenSvgModalType } from './components/FullscreenSvgModal'

const loadFullscreenSvgModal = () =>
  import('./components/FullscreenSvgModal').then((m) => {
    preloadedFullscreenSvgModal = m.FullscreenSvgModal
    return { default: m.FullscreenSvgModal }
  })
let preloadedFullscreenSvgModal: typeof FullscreenSvgModalType | null = null

const AgentOverlayReviewModal = lazy(() =>
  import('./components/AgentOverlayReviewModal').then((m) => ({
    default: m.AgentOverlayReviewModal,
  })),
)
const AuthModal = lazy(() =>
  import('./components/AuthModal').then((m) => ({ default: m.AuthModal })),
)
const BlueprintReviewModal = lazy(() =>
  import('./components/BlueprintReviewModal').then((m) => ({ default: m.BlueprintReviewModal })),
)
const FullscreenSvgModal = lazy(loadFullscreenSvgModal)
const HowItWorksModal = lazy(() =>
  import('./components/HowItWorksModal').then((m) => ({ default: m.HowItWorksModal })),
)
const LayerManagerModal = lazy(() =>
  import('./cad/LayerManagerModal').then((m) => ({ default: m.LayerManagerModal })),
)

const EMPTY_CAD_OVERRIDES_KEY = JSON.stringify(EMPTY_CAD_OVERRIDES)

function readBootstrapConfigFromDom(): CyElecBootstrapConfig | null {
  try {
    const el = document.getElementById('cyelec-config')
    const raw = el?.textContent?.trim() ?? ''
    if (raw && raw.startsWith('{')) {
      return JSON.parse(raw) as CyElecBootstrapConfig
    }
  } catch {
    // Ignore malformed or placeholder config tag in Vite dev mode
  }
  return window.__CYELEC_CONFIG__ ?? null
}

function defaultConfig(): CyElecBootstrapConfig {
  const fromDom = readBootstrapConfigFromDom()
  if (fromDom) return fromDom
  const isEl = window.location.pathname.startsWith('/el') || window.location.search.includes('lang=el')
  return {
    uiLang: isEl ? 'el' : 'en',
    version: '0.1.0',
    showApiDocs: true,
    ifcAvailable: false,
    dwgAvailable: false,
    ocrAvailable: true,
    authRequired: false,
    inviteCodeRequired: false,
    guideTabHtml: '',
  }
}

function defaultForm(uiLang: 'en' | 'el'): EngineeringFormState {
  return {
    eacProfile: 'cyprus_eac_17th_a3',
    earthingSystem: 'TT',
    includeTtMainRcdS: true,
    ttMainRcdMa: 100,
    zeOhm: '',
    ambientC: '',
    reportLanguage: uiLang,
    paperSize: 'auto',
    drawingScale: 'auto',
    circuitTagStyle: 'cyprus_lsp',
    cpcSizingMode: 'standard',
    conduitDraftingStyle: 'cyprus_clean',
    pvKva: '0',
    supplyHeadroomPct: '0',
    containmentGroupingMode: 'auto',
    finalCircuitProtection: 'rcbo',
    hvacMode: 'split_ac',
    heatingProvision: 'electric_heaters',
    vrvOutdoorKw: '5.5',
    evChargerKw: '0',
    batteryStorageKwh: '0',
    includeEpsBackup: false,
    includePool: false,
    includeKnx: false,
    includeElectricShutters: true,
    includeElv: true,
    includeTvSatAntenna: true,
    includeBathroomTowelRails: false,
    includeSmokeDetectors: true,
    includeKitchenFcus: true,
    includeWaterPumps: true,
    includeMicrowave: false,
    includeWasteDisposal: false,
    includeWaterSoftener: false,
    includeDoorbell: false,
    includeRoofGardenDb: false,
    includeGateMotor: false,
    includeSiteWorks: true,
    includeExteriorPowerLighting: true,
    includeEvParkingProvision: true,
    includeStaircaseTimer: true,
    apartmentCount: '6',
    apartmentSupplyTier: '3x30A',
    includeWallSconces: false,
    buildingHeightM: '6.5',
    plotWidthM: '22',
    plotLengthM: '26',
    boqPricingMode: 'itemized',
    tenderBlankRates: false,
    vatRate: 0.19,
    firmName: '',
    engineerName: '',
    etekRegNo: '',
    eacDistrict: '',
    eacMunicipality: '',
    eacPermitNo: '',
    eacOwnerName: '',
    eacPremisesNo: '',
    eacSupplyConn: 'underground',
    measMainBond: '',
    measRcd5x: '',
  }
}

const PDF_IMAGE_EXTS = new Set(['.pdf', '.png', '.jpg', '.jpeg', '.webp', '.tif', '.tiff', '.bmp'])
const CAD_MULTI_EXTS = new Set(['.dxf', '.dwg'])
const SINGLE_BIM_EXTS = new Set(['.ifc'])

function fileExtLower(filename: string): string {
  const dot = filename.lastIndexOf('.')
  return dot >= 0 ? filename.slice(dot).toLowerCase() : ''
}

function buildExportZipName(projectName?: string | null): string {
  if (!projectName) return 'cyelec_eac_submission_pack.zip'
  const cleaned = projectName
    .trim()
    .replace(/[^\w\u0370-\u03ff\u1f00-\u1fff-]+/g, '_')
    .replace(/^_+|_+$/g, '')
    .slice(0, 48)
  return cleaned ? `${cleaned}_EAC_Pack.zip` : 'cyelec_eac_submission_pack.zip'
}

function triggerFileDownload(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export function App({ initialConfig }: { initialConfig?: CyElecBootstrapConfig }) {
  const [config, setConfig] = useState<CyElecBootstrapConfig>(() => initialConfig ?? defaultConfig())
  const [loadedDict, setLoadedDict] = useState<{ lang: 'en' | 'el'; dict: I18nDict }>(() => ({
    lang: config.uiLang,
    dict: getDict(config.uiLang),
  }))
  const dict = isDictLoaded(config.uiLang)
    ? getDict(config.uiLang)
    : loadedDict.lang === config.uiLang
      ? loadedDict.dict
      : getDict('en')
  const isEl = config.uiLang === 'el'

  const [benchmark, setBenchmark] = useState<BenchmarkId>('apartment_3bed')
  const [stage, setStage] = useState<InputStage>({ kind: 'benchmark', template: 'apartment_3bed' })
  const [form, setForm] = useState<EngineeringFormState>(() => defaultForm(config.uiLang))
  const [isDirty, setIsDirty] = useState<boolean>(false)
  const [solveSeq, setSolveSeq] = useState<number>(0)

  useEffect(() => {
    if (typeof document !== 'undefined') {
      document.documentElement.lang = config.uiLang
    }
    if (isDictLoaded(config.uiLang)) {
      return
    }
    let cancelled = false
    const targetLang = config.uiLang
    void loadDict(targetLang).then((loaded) => {
      if (!cancelled) setLoadedDict({ lang: targetLang, dict: loaded })
    })
    return () => {
      cancelled = true
    }
  }, [config.uiLang])

  const handleSwitchUiLang = useCallback(
    (nextLang: 'en' | 'el') => {
      if (config.uiLang === nextLang) return
      const prevLang = config.uiLang
      setConfig((prev) => (prev.uiLang === nextLang ? prev : { ...prev, uiLang: nextLang }))
      setForm((f) => (f.reportLanguage === prevLang ? { ...f, reportLanguage: nextLang } : f))
      if (typeof document !== 'undefined') {
        document.documentElement.lang = nextLang
      }
      if (typeof window !== 'undefined') {
        const p = window.location.pathname
        if (p === '/' || p === '/el' || p === '/el/') {
          const nextUrl = `${nextLang === 'el' ? '/el' : '/'}${window.location.search}${window.location.hash}`
          window.history.replaceState(null, '', nextUrl)
        }
      }
    },
    [config.uiLang],
  )

  // CyElec Studio v4 Navigation & CAD State
  const [activeTab, setActiveTab] = useState<WorkbenchTabId>('drawings')
  const [planSheet, setPlanSheet] = useState<PlanSheet>('combined')
  const [activeFloor, setActiveFloor] = useState<string>('ALL')
  const [selectedSldBoard, setSelectedSldBoard] = useState<string>('ALL')
  const [focusedRoomId, setFocusedRoomId] = useState<string | null>(null)
  const [roomContextMode, setRoomContextMode] = useState<'dim' | 'hide'>('dim')
  const [reviewedRoomIds, setReviewedRoomIds] = useState<string[]>([])
  const [ribbonTab, setRibbonTab] = useState<RibbonTabKey>('tools')
  const [ribbonCollapsed, setRibbonCollapsed] = useState<boolean>(false)
  const [splitPlanSld, setSplitPlanSld] = useState<boolean>(false)
  const [cadDrawer, setCadDrawer] = useState<CadDrawerMode>('none')
  const [rightDockOpen, setRightDockOpen] = useState<boolean>(() =>
    typeof window === 'undefined' ? true : window.innerWidth >= 1100,
  )
  const [rightDockTab, setRightDockTab] = useState<'layers' | 'inspector'>('layers')
  const [selection, setSelection] = useState<CadSelection>({ kind: 'none' })
  const [rawSelectedDeviceIds, setSelectedDeviceIds] = useState<string[]>([])
  const [activeTool, setActiveTool] = useState<CadTool>('select')
  const [placeDeviceType, setPlaceDeviceType] = useState<string>('socket_twin')
  const [placeCircuitId, setPlaceCircuitId] = useState<string>('')
  const [placeHeightMm, setPlaceHeightMm] = useState<string>('')
  const [placeAngleDeg, setPlaceAngleDeg] = useState<number | null>(null)
  const [autoSyncEnabled, setAutoSyncEnabled] = useState<boolean>(true)
  const inFlightOverridesKeyRef = useRef<string | null>(null)
  const autoSyncTimerRef = useRef<number | null>(null)
  const [rawCopySourceDeviceId, setCopySourceDeviceId] = useState<string | null>(null)
  const [arrayMode, setArrayMode] = useState<ArrayMode>('linear')
  const [arrayCount, setArrayCount] = useState<number>(4)
  const [arrayCols, setArrayCols] = useState<number>(2)
  const [arrayRows, setArrayRows] = useState<number>(2)
  const [brushCircuitId, setBrushCircuitId] = useState<string>('')
  const [switchGroupTag, setSwitchGroupTag] = useState<string>('a')
  const [measureMode, setMeasureMode] = useState<MeasureMode>('distance')
  const [clearanceRadiusMm, setClearanceRadiusMm] = useState<number>(3000)
  const [clearanceCircles, setClearanceCircles] = useState<ClearanceCircle[]>([])
  const clearanceIdRef = useRef<number>(1)
  const [draftingAids, setDraftingAids] = useState<DraftingAids>(DEFAULT_DRAFTING_AIDS)
  const [anchorTarget, setAnchorTarget] = useState<AnchorTarget>('db')
  const [relocateMode, setRelocateMode] = useState<boolean>(false)
  const [relocateSubBoardId, setRelocateSubBoardId] = useState<string | null>(null)
  const [layerState, dispatchLayer] = useReducer(
    cadLayersReducer,
    undefined,
    createInitialCadLayerState,
  )
  const [layerManagerOpen, setLayerManagerOpen] = useState<boolean>(false)
  const layerStateRef = useRef(layerState)
  const [cursorEmitter] = useState(createCursorEmitter)
  const [kbQuery, setKbQuery] = useState<string>('')
  const [howToUseOpen, setHowToUseOpen] = useState<boolean>(false)

  const cad = useCadOverrides()
  const overridesKey = useMemo(() => JSON.stringify(cad.overrides), [cad.overrides])
  const [appliedOverridesKey, setAppliedOverridesKey] = useState<string>(EMPTY_CAD_OVERRIDES_KEY)

  const [result, setResult] = useState<SolvePreviewEnvelope | null>(null)

  useEffect(() => {
    if (activeTab !== 'drawings' || !result) {
      cursorEmitter.emit(null)
    }
  }, [activeTab, result, cursorEmitter])

  const placedById = useMemo(() => {
    const map = new Map<string, PlacedDeviceModel>()
    for (const d of result?.result.spatial.devices ?? []) map.set(d.device_id, d)
    return map
  }, [result?.result.spatial.devices])

  const customById = useMemo(() => {
    const map = new Map<string, CustomDeviceDraft>()
    for (const c of cad.overrides.customDevices) map.set(c.device_id, c)
    return map
  }, [cad.overrides.customDevices])

  const liveDeviceIdSet = useMemo(() => {
    const ids = new Set<string>(placedById.keys())
    for (const id of customById.keys()) ids.add(id)
    return ids
  }, [customById, placedById])

  const layerEntityCounts = useMemo(
    () =>
      computeLayerEntityCounts(
        result?.result.spatial.devices ?? [],
        cad.overrides.customDevices,
        cad.overrides.deletedDeviceIds,
        cad.overrides.deviceLayerOverrides,
      ),
    [
      result?.result.spatial.devices,
      cad.overrides.customDevices,
      cad.overrides.deletedDeviceIds,
      cad.overrides.deviceLayerOverrides,
    ],
  )

  const selectedDeviceLayerId = useMemo(() => {
    if (selection.kind !== 'device') return null
    const dev = placedById.get(selection.deviceId) ?? customById.get(selection.deviceId)
    if (!dev) return null
    return resolveDeviceLayerId(
      selection.deviceId,
      dev.device_type,
      cad.overrides.deviceLayerOverrides,
    )
  }, [selection, placedById, customById, cad.overrides.deviceLayerOverrides])

  const selectedDeviceIds = useMemo(
    () =>
      rawSelectedDeviceIds.length === 0
        ? rawSelectedDeviceIds
        : rawSelectedDeviceIds.filter((id) => liveDeviceIdSet.has(id)),
    [liveDeviceIdSet, rawSelectedDeviceIds],
  )
  const copySourceDeviceId =
    rawCopySourceDeviceId && liveDeviceIdSet.has(rawCopySourceDeviceId)
      ? rawCopySourceDeviceId
      : null
  const [hasSolvedUpload, setHasSolvedUpload] = useState<boolean>(false)
  const [status, setStatus] = useState<{ msg: string; tone: '' | 'ok' | 'err' }>({
    msg: '',
    tone: '',
  })
  const [isSolving, setIsSolving] = useState<boolean>(false)
  const [isDownloading, setIsDownloading] = useState<boolean>(false)
  const [blueprintModalOpen, setBlueprintModalOpen] = useState<boolean>(false)
  const [agentModalOpen, setAgentModalOpen] = useState<boolean>(false)
  const [isAgentPatching, setIsAgentPatching] = useState<boolean>(false)
  const [blueprintCrossCheck, setBlueprintCrossCheck] =
    useState<BlueprintCrossCheckSnapshot | null>(null)
  const [initialResetToken, setInitialResetToken] = useState<string>(() => {
    if (typeof window === 'undefined') return ''
    const params = new URLSearchParams(window.location.search)
    const tok = (params.get('reset_token') || '').trim()
    if (tok) {
      params.delete('reset_token')
      const cleanQs = params.toString()
      const cleanUrl = `${window.location.pathname}${cleanQs ? `?${cleanQs}` : ''}${window.location.hash}`
      window.history.replaceState({}, '', cleanUrl)
    }
    return tok
  })
  const [authModalOpen, setAuthModalOpen] = useState<boolean>(() => Boolean(initialResetToken))
  const [fsModal, setFsModal] = useState<{ title: string; svg: string | null }>({
    title: '',
    svg: null,
  })
  const [session, setSession] = useState<AuthSession>(() => ({
    token: safeStorageGet('cyelec_jwt'),
    apiKey: '',
    tenantId: 'anonymous',
    user: null,
  }))

  const globalFileInputRef = useRef<HTMLInputElement | null>(null)
  const initAbortRef = useRef<AbortController | null>(null)
  const uploadAbortRef = useRef<AbortController | null>(null)
  const solveAbortRef = useRef<AbortController | null>(null)
  const lazySheetAbortRef = useRef<AbortController | null>(null)
  const lazySheetInFlightRef = useRef<Set<string>>(new Set())
  const uploadSeqRef = useRef<number>(0)
  const customDevCounterRef = useRef<number>(1)
  const autoEnabledPoolRef = useRef<boolean>(false)
  const initialSolveStartedRef = useRef<boolean>(false)
  const manualActionStartedRef = useRef<boolean>(false)
  const previewViewRef = useRef<{
    activeTab: WorkbenchTabId
    planSheet: PlanSheet
    activeFloor: string
    splitPlanSld: boolean
  }>({ activeTab, planSheet, activeFloor, splitPlanSld })
  const sessionRef = useRef<AuthSession>(session)
  const resultTokenRef = useRef<string>('')

  useLayoutEffect(() => {
    previewViewRef.current = { activeTab, planSheet, activeFloor, splitPlanSld }
    sessionRef.current = session
    layerStateRef.current = layerState
    const nextToken = result?.preview_token ?? ''
    if (resultTokenRef.current !== nextToken) {
      resultTokenRef.current = nextToken
      lazySheetAbortRef.current?.abort()
      lazySheetAbortRef.current = new AbortController()
      lazySheetInFlightRef.current.clear()
    }
  })

  // Abort any in-flight lazy sheet fetches strictly on unmount (token rotation happens in useLayoutEffect
  // above so child useEffect lazy fetches on a new token are never aborted by parent cleanup order).
  useEffect(() => {
    return () => {
      lazySheetAbortRef.current?.abort()
    }
  }, [])

  // Warm the tiny FullscreenSvgModal split chunk during idle time so opening fullscreen has 0ms flicker
  useEffect(() => {
    if (preloadedFullscreenSvgModal) return
    const timer = window.setTimeout(() => {
      void loadFullscreenSvgModal().catch(() => {
        // Retry lazily on user click if offline during idle warmup
      })
    }, 150)
    return () => window.clearTimeout(timer)
  }, [])

  const [lazySheetState, setLazySheetState] = useState<{
    loading: boolean
    error: string | null
    lastReq: LazySheetRequest | null
  }>({ loading: false, error: null, lastReq: null })

  const handleRequestLazySheet = useCallback((req: LazySheetRequest) => {
    const token = resultTokenRef.current
    if (!token) return
    const key = `${token}|${req.sheetId}|${req.floor ?? ''}|${req.board ?? ''}|${req.overlay ?? ''}`
    if (lazySheetInFlightRef.current.has(key)) return
    lazySheetInFlightRef.current.add(key)
    setLazySheetState({ loading: true, error: null, lastReq: req })
    if (!lazySheetAbortRef.current) {
      lazySheetAbortRef.current = new AbortController()
    }
    const signal = lazySheetAbortRef.current.signal
    void fetchPreviewSheetApi(token, req.sheetId, sessionRef.current, {
      floor: req.floor,
      board: req.board,
      overlay: req.overlay,
      signal,
    })
      .then((svg) => {
        if (signal.aborted) return
        if (!svg) {
          setLazySheetState({ loading: false, error: 'Empty sheet response', lastReq: req })
          return
        }
        setResult((prev) =>
          prev && prev.preview_token === token
            ? mergeLazySheetIntoEnvelope(prev, req, svg)
            : prev,
        )
        setLazySheetState((prev) => (prev.lastReq === req ? { loading: false, error: null, lastReq: null } : prev))
      })
      .catch((err) => {
        if (err instanceof DOMException && err.name === 'AbortError') return
        const msg = err instanceof Error ? err.message : 'Failed to load drawing sheet'
        setLazySheetState({ loading: false, error: msg, lastReq: req })
      })
      .finally(() => {
        lazySheetInFlightRef.current.delete(key)
      })
  }, [])

  const acceptExts = ['.dxf']
  if (config.dwgAvailable) acceptExts.push('.dwg')
  if (config.ifcAvailable) acceptExts.push('.ifc')
  acceptExts.push('.pdf', '.png', '.jpg', '.jpeg', '.webp', '.tif', '.tiff')

  const resetAutoEnabledPool = useCallback(() => {
    if (autoEnabledPoolRef.current) {
      autoEnabledPoolRef.current = false
      setForm((prev) => (prev.includePool ? { ...prev, includePool: false } : prev))
    }
  }, [])

  const syncFloorSelectionForEnvelope = useCallback(
    (env: SolvePreviewEnvelope, resetToPrimary: boolean) => {
      const flrs = env.floors ?? []
      const sheets = env.floor_sheets ?? {}
      const validFloors = env.preview_token ? flrs : flrs.filter((f) => Boolean(sheets[f]))
      if (validFloors.length < 2) {
        setActiveFloor('ALL')
        return
      }
      const primary = validFloors.includes('GF') ? 'GF' : validFloors[0]
      setActiveFloor((prev) => {
        if (!resetToPrimary && (prev === 'ALL' || validFloors.includes(prev))) {
          return prev
        }
        return primary
      })
    },
    [],
  )

  const clearOverrides = useCallback(() => {
    cad.resetAll()
    setAppliedOverridesKey(EMPTY_CAD_OVERRIDES_KEY)
    setSelection({ kind: 'none' })
    setFocusedRoomId(null)
    setReviewedRoomIds([])
    setActiveTool('select')
  }, [cad])

  const runSolveForTarget = useCallback(
    async (
      target:
        | { kind: 'benchmark'; template: BenchmarkId }
        | { kind: 'cad'; files: File[]; floorRows: FloorRowSpec[]; layerChoices: Record<string, string> }
        | { kind: 'building'; building: Record<string, unknown> },
      overrideForm?: EngineeringFormState,
      overrideCad?: CadOverridesState,
      opts?: { navigateToDrawingsOnSuccess?: boolean; resetFloorToPrimary?: boolean },
    ) => {
      manualActionStartedRef.current = true
      if (autoSyncTimerRef.current !== null) {
        window.clearTimeout(autoSyncTimerRef.current)
        autoSyncTimerRef.current = null
      }
      initAbortRef.current?.abort()
      solveAbortRef.current?.abort()
      const ac = new AbortController()
      solveAbortRef.current = ac

      setIsSolving(true)
      setStatus({ msg: dict.solvingBtn, tone: '' })
      const activeForm = overrideForm ?? form
      const activeCad = overrideCad ?? cad.overrides
      const activeCadKey =
        overrideCad === undefined || overrideCad === cad.overrides
          ? overridesKey
          : overrideCad === EMPTY_CAD_OVERRIDES
            ? EMPTY_CAD_OVERRIDES_KEY
            : JSON.stringify(activeCad)
      inFlightOverridesKeyRef.current = activeCadKey
      const payload = buildOverridesPayload(activeForm, activeCad, layerStateRef.current)
      const view = previewViewRef.current
      const previewOpts: PreviewRequestOptions = {
        sheets: 'active',
        activeSheet: opts?.navigateToDrawingsOnSuccess
          ? view.planSheet
          : resolveActiveSheetId(view.activeTab, view.planSheet),
        activeFloor:
          opts?.resetFloorToPrimary || opts?.navigateToDrawingsOnSuccess
            ? undefined
            : view.activeFloor !== 'ALL'
              ? view.activeFloor
              : undefined,
        splitSld: view.splitPlanSld,
      }
      try {
        const res =
          target.kind === 'benchmark'
            ? await solveBenchmarkApi(target.template, payload, session, ac.signal, previewOpts)
            : target.kind === 'building'
              ? await solveBuildingPreviewApi(
                  target.building,
                  payload,
                  session,
                  ac.signal,
                  previewOpts,
                )
              : await solveCadFilesApi(
                  target.files,
                  target.floorRows,
                  target.layerChoices,
                  payload,
                  session,
                  ac.signal,
                  previewOpts,
                )
        if (ac.signal.aborted) return
        setResult(res.data)
        syncFloorSelectionForEnvelope(
          res.data,
          Boolean(opts?.resetFloorToPrimary || opts?.navigateToDrawingsOnSuccess),
        )
        setHasSolvedUpload(target.kind === 'cad' || target.kind === 'building')
        setIsDirty(false)
        setAppliedOverridesKey(activeCadKey)
        if (opts?.navigateToDrawingsOnSuccess) {
          setActiveTab('drawings')
          setRibbonTab('tools')
        }
        const sha = res.data.result.design.provenance.input_sha256.slice(0, 12)
        setSolveSeq((n) => n + 1)
        setStatus({
          msg: `${dict.solvedCleanly} ${dict.solvedIn} ${res.processTimeMs} ms (SHA-256: ${sha}).`,
          tone: 'ok',
        })
      } catch (err) {
        if (err instanceof DOMException && err.name === 'AbortError') return
        setStatus({
          msg: `${dict.solveFailed}: ${err instanceof Error ? err.message : String(err)}`,
          tone: 'err',
        })
      } finally {
        if (!ac.signal.aborted) {
          if (inFlightOverridesKeyRef.current === activeCadKey) {
            inFlightOverridesKeyRef.current = null
          }
          setIsSolving(false)
        }
      }
    },
    [form, cad.overrides, overridesKey, session, dict, syncFloorSelectionForEnvelope],
  )

  // Hydrate persisted JWT session profile on page reload (and purge expired tokens on 401)
  useEffect(() => {
    const token = session.token
    if (!token || session.user) return
    const ac = new AbortController()
    authMeApi({ token, apiKey: '', tenantId: '', user: null }, ac.signal)
      .then((res) => {
        if (ac.signal.aborted) return
        const resolvedUser =
          res.user ??
          (res.principal.email
            ? {
                user_id: res.principal.user_id ?? '',
                email: res.principal.email,
                display_name: res.principal.email,
                role: res.principal.role,
                tenant_id: res.principal.tenant_id,
              }
            : null)
        setSession((prev) => {
          if (prev.token !== token) return prev
          return {
            ...prev,
            tenantId: res.principal.tenant_id || prev.tenantId,
            user: resolvedUser,
          }
        })
      })
      .catch((err) => {
        if (ac.signal.aborted) return
        if (err instanceof ApiError && err.status === 401) {
          safeStorageRemove('cyelec_jwt')
          setSession((prev) => ({
            ...prev,
            token: null,
            tenantId: 'anonymous',
            user: null,
          }))
        }
      })
    return () => ac.abort()
  }, [session.token, session.user])

  // Initial auto-solve of default benchmark on first mount (StrictMode-safe cleanup without replay after manual upload)
  useEffect(() => {
    if (initialSolveStartedRef.current || manualActionStartedRef.current) return
    if (config.authRequired && !session.token) return
    initialSolveStartedRef.current = true
    let settled = false
    const ac = new AbortController()
    initAbortRef.current = ac
    const payload = buildOverridesPayload(defaultForm(config.uiLang), EMPTY_CAD_OVERRIDES)
    solveBenchmarkApi('apartment_3bed', payload, session, ac.signal, {
      sheets: 'active',
      activeSheet: 'combined',
    })
      .then((res) => {
        if (ac.signal.aborted) return
        settled = true
        setResult(res.data)
        syncFloorSelectionForEnvelope(res.data, true)
        setHasSolvedUpload(false)
        const sha = res.data.result.design.provenance.input_sha256.slice(0, 12)
        setSolveSeq((n) => n + 1)
        setStatus({
          msg: `${dict.solvedCleanly} ${dict.solvedIn} ${res.processTimeMs} ms (SHA-256: ${sha}).`,
          tone: 'ok',
        })
      })
      .catch((err) => {
        if (err instanceof DOMException && err.name === 'AbortError') return
        settled = true
        initialSolveStartedRef.current = false
        setStatus({
          msg: `${dict.solveFailed}: ${err instanceof Error ? err.message : String(err)}`,
          tone: 'err',
        })
      })
    return () => {
      ac.abort()
      // Under React <StrictMode> double-mount, reset guard if aborted before settling & before any manual upload/solve
      if (!settled && !manualActionStartedRef.current) {
        initialSolveStartedRef.current = false
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [config.authRequired, session.token])

  const handleBlockedLockedLayer = useCallback(
    (layerCode: string, layerName: string) => {
      setStatus({
        msg: isEl
          ? `Το επίπεδο ${layerCode} (${layerName}) είναι κλειδωμένο — ξεκλειδώστε το από τη γραμμή Επιπέδων.`
          : `Layer ${layerCode} (${layerName}) is locked — unlock it in the Layers toolbar to edit.`,
        tone: 'err',
      })
    },
    [isEl],
  )

  const getDeviceLockedLayer = useCallback(
    (deviceId: string) => {
      const dev = placedById.get(deviceId) ?? customById.get(deviceId)
      if (
        !isDeviceLocked(
          layerState,
          deviceId,
          dev?.device_type,
          cad.overrides.deviceLayerOverrides,
        )
      ) {
        return null
      }
      const lid = dev
        ? resolveDeviceLayerId(deviceId, dev.device_type, cad.overrides.deviceLayerOverrides)
        : cad.overrides.deviceLayerOverrides[deviceId]
      return layerState.layers.find((l) => l.id === lid) ?? null
    },
    [layerState, placedById, customById, cad.overrides.deviceLayerOverrides],
  )

  const filterUnlockedIds = useCallback(
    (ids: string[]): string[] => {
      const unlocked: string[] = []
      let firstLocked: ReturnType<typeof getDeviceLockedLayer> = null
      for (const id of ids) {
        const lockedLayer = getDeviceLockedLayer(id)
        if (lockedLayer) {
          if (!firstLocked) firstLocked = lockedLayer
        } else {
          unlocked.push(id)
        }
      }
      if (unlocked.length === 0 && firstLocked) {
        handleBlockedLockedLayer(
          firstLocked.code,
          isEl ? firstLocked.labelEl : firstLocked.labelEn,
        )
      }
      return unlocked
    },
    [getDeviceLockedLayer, handleBlockedLockedLayer, isEl],
  )

  const handleFocusRoom = useCallback(
    (roomId: string | null) => {
      if (!roomId) {
        const exitingId = focusedRoomId
        setFocusedRoomId(null)
        if (exitingId) {
          setSelection((prev) =>
            prev.kind === 'room' && prev.roomId === exitingId ? { kind: 'none' } : prev,
          )
        }
        setStatus({
          msg: isEl
            ? 'Πλήρης κάτοψη όλων των χώρων.'
            : 'Showing full floorplan (All Rooms).',
          tone: '',
        })
        return
      }
      const rooms = result?.result.design.building.rooms ?? []
      const room = rooms.find((r) => r.id === roomId)
      setFocusedRoomId(roomId)
      setSelectedDeviceIds([])
      setSelection({ kind: 'room', roomId })
      setActiveTab('drawings')
      setPlanSheet((cur) => (cur === 'paired_lp' || cur === 'roof_solar' ? 'combined' : cur))
      if (result && room?.floor) {
        const floorKeys = result.floors?.length
          ? result.floors
          : Object.keys(result.floor_sheets ?? {})
        if (floorKeys.length >= 2) {
          const floorAvailable =
            Boolean(result.floor_sheets?.[room.floor]) ||
            (Boolean(result.preview_token) && Boolean(result.floors?.includes(room.floor)))
          if (floorAvailable) {
            setActiveFloor(room.floor)
          }
        }
      }
      if (room) {
        const roomDisp =
          cad.overrides.roomLabelOverrides?.[room.id]?.trim() ||
          formatRoomLabel(room.raw_label, isEl, Boolean(room.label_is_custom))
        setStatus({
          msg: isEl
            ? `Εστίαση χώρου: ${roomDisp} (${room.area_m2.toFixed(1)} m²) — Alt+←/→ για πλοήγηση.`
            : `Room Focus: ${roomDisp} (${room.area_m2.toFixed(1)} m²) — Alt+←/→ to step rooms.`,
          tone: 'ok',
        })
      }
    },
    [cad.overrides.roomLabelOverrides, focusedRoomId, isEl, result],
  )

  const handleActiveFloorChange = useCallback(
    (nextFloor: string) => {
      setActiveFloor(nextFloor)
      if (focusedRoomId && nextFloor !== 'ALL' && result) {
        const curRoom = result.result.design.building.rooms.find((r) => r.id === focusedRoomId)
        if (curRoom && curRoom.floor !== nextFloor) {
          setFocusedRoomId(null)
        }
      }
    },
    [focusedRoomId, result],
  )

  const handleToggleRoomReviewed = useCallback((roomId: string) => {
    setReviewedRoomIds((prev) =>
      prev.includes(roomId) ? prev.filter((id) => id !== roomId) : [...prev, roomId],
    )
  }, [])

  // Keyboard shortcuts: single mount listener backed by ref (P2-F10) so window listener never churns.
  // Escape cancels active CAD mode, Ctrl+Z/Y undo/redo, V/H/A/G/M/C/X/K/L/R tools,
  // F3/F7/F8/F9 drafting aids, Delete, Arrow nudge (300 ms coalesced), Alt+Arrow room step, [/] array count.
  const keyHandlerRef = useRef<(e: KeyboardEvent) => void>(() => {})
  useLayoutEffect(() => {
    keyHandlerRef.current = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setFsModal({ title: '', svg: null })
        setBlueprintModalOpen(false)
        setAgentModalOpen(false)
        setAuthModalOpen(false)
        setHowToUseOpen(false)
        setLayerManagerOpen(false)
        setRelocateMode(false)
        setCopySourceDeviceId(null)
        setSelectedDeviceIds((prev) => (prev.length ? [] : prev))
        setActiveTool('select')
        return
      }
      const tag = (e.target as HTMLElement | null)?.tagName
      const isTyping = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT'
      const shortcutKey = resolveShortcutKey(e)
      if ((e.ctrlKey || e.metaKey) && shortcutKey === 'z') {
        if (!isTyping) {
          e.preventDefault()
          if (e.shiftKey) cad.redo()
          else cad.undo()
        }
        return
      }
      if ((e.ctrlKey || e.metaKey) && shortcutKey === 'y') {
        if (!isTyping) {
          e.preventDefault()
          cad.redo()
        }
        return
      }
      if (isTyping || activeTab !== 'drawings') return

      // Alt+ArrowLeft / Alt+ArrowRight steps rooms when in Per-Room Focus Mode
      if (
        e.altKey &&
        !e.ctrlKey &&
        !e.metaKey &&
        focusedRoomId &&
        (e.key === 'ArrowLeft' || e.key === 'ArrowRight')
      ) {
        const rooms = result?.result.design.building.rooms ?? []
        if (rooms.length > 0) {
          const flrs = result?.floors?.length
            ? result.floors
            : Object.keys(result?.floor_sheets ?? {})
          const ordered =
            flrs.length >= 2
              ? [...rooms].sort((a, b) => {
                  const fa = flrs.indexOf(a.floor)
                  const fb = flrs.indexOf(b.floor)
                  return (fa < 0 ? 99 : fa) - (fb < 0 ? 99 : fb)
                })
              : rooms
          const curIdx = ordered.findIndex((r) => r.id === focusedRoomId)
          if (curIdx >= 0) {
            e.preventDefault()
            const delta = e.key === 'ArrowRight' ? 1 : -1
            const next = ordered[(curIdx + delta + ordered.length) % ordered.length]
            if (next) handleFocusRoom(next.id)
          }
        }
        return
      }

      // AutoCAD standard function keys: F3 OSNAP, F7 Grid, F8 Ortho, F9 Snap
      if (e.key === 'F3') {
        e.preventDefault()
        setDraftingAids((a) => ({ ...a, osnapEnabled: !a.osnapEnabled }))
        return
      }
      if (e.key === 'F7') {
        e.preventDefault()
        setDraftingAids((a) => ({ ...a, gridVisible: !a.gridVisible }))
        return
      }
      if (e.key === 'F8') {
        e.preventDefault()
        setDraftingAids((a) => ({ ...a, orthoEnabled: !a.orthoEnabled }))
        return
      }
      if (e.key === 'F9') {
        e.preventDefault()
        setDraftingAids((a) => ({ ...a, snapEnabled: !a.snapEnabled }))
        return
      }

      // Delete / Backspace removes selected device(s) (except polyline Backspace handled in viewer)
      if (
        (e.key === 'Delete' || (e.key === 'Backspace' && !(activeTool === 'measure' && measureMode === 'polyline'))) &&
        !e.ctrlKey &&
        !e.metaKey
      ) {
        const rawIds =
          selectedDeviceIds.length > 0
            ? selectedDeviceIds
            : selection.kind === 'device'
              ? [selection.deviceId]
              : []
        if (rawIds.length > 0) {
          e.preventDefault()
          const ids = filterUnlockedIds(rawIds)
          if (ids.length === 0) return
          if (ids.length === 1) cad.deleteDevice(ids[0])
          else cad.deleteDevicesBatch(ids)
          setSelectedDeviceIds([])
          setSelection({ kind: 'none' })
        }
        return
      }

      // Arrow keys nudge selected device(s) by gridStepMm (or 50 mm; Shift = 5×), coalesced over 300 ms
      if (
        (e.key === 'ArrowLeft' ||
          e.key === 'ArrowRight' ||
          e.key === 'ArrowUp' ||
          e.key === 'ArrowDown') &&
        !e.ctrlKey &&
        !e.metaKey &&
        !e.altKey
      ) {
        const rawIds =
          selectedDeviceIds.length > 0
            ? selectedDeviceIds
            : selection.kind === 'device'
              ? [selection.deviceId]
              : []
        if (rawIds.length > 0 && result) {
          e.preventDefault()
          const ids = filterUnlockedIds(rawIds)
          if (ids.length === 0) return
          const base = draftingAids.snapEnabled ? draftingAids.gridStepMm : 50
          const step = e.shiftKey ? base * 5 : base
          const dx = e.key === 'ArrowLeft' ? -step : e.key === 'ArrowRight' ? step : 0
          const dy = e.key === 'ArrowUp' ? step : e.key === 'ArrowDown' ? -step : 0
          const moves: Record<string, [number, number]> = {}
          for (const id of ids) {
            const moved = cad.overrides.movedDevicesMm[id]
            const custom = customById.get(id)
            const placed = placedById.get(id)
            const cx = moved ? moved[0] : custom ? custom.x_mm : placed?.location_mm.x_mm
            const cy = moved ? moved[1] : custom ? custom.y_mm : placed?.location_mm.y_mm
            if (cx !== undefined && cy !== undefined) {
              moves[id] = [Math.round(cx + dx), Math.round(cy + dy)]
            }
          }
          if (Object.keys(moves).length > 0) {
            cad.moveDevicesBatch(moves, {
              coalesceKey: `arrow_nudge:${ids.join(',')}`,
              timestampMs: Date.now(),
            })
          }
        }
        return
      }

      if (!e.ctrlKey && !e.metaKey && !e.altKey) {
        if (activeTool === 'array' && shortcutKey === '[') {
          setArrayCount((n) => Math.max(2, n - 1))
          return
        }
        if (activeTool === 'array' && shortcutKey === ']') {
          setArrayCount((n) => Math.min(12, n + 1))
          return
        }
        const k = shortcutKey
        if (k === 'v') {
          setRelocateMode(false)
          setActiveTool('select')
        } else if (k === 'h') {
          setRelocateMode(false)
          setActiveTool('pan')
        } else if (k === 'a') {
          setRelocateMode(false)
          setActiveTool('place')
          setCadDrawer('cad')
        } else if (k === 'g') {
          setRelocateMode(false)
          setActiveTool('array')
          setCadDrawer('cad')
        } else if (k === 'm') {
          setRelocateMode(false)
          setActiveTool('move')
        } else if (k === 'c') {
          setRelocateMode(false)
          setActiveTool('copy')
          if (selection.kind === 'device') setCopySourceDeviceId(selection.deviceId)
        } else if (k === 'x') {
          setRelocateMode(false)
          setActiveTool('erase')
        } else if (k === 'k') {
          setRelocateMode(false)
          setActiveTool('circuit_brush')
        } else if (k === 'l') {
          setRelocateMode(false)
          setActiveTool('switch_link')
        } else if (k === 'r') {
          setRelocateMode(false)
          setActiveTool('measure')
        } else if (k === 'q' || k === 'e' || k === 'f' || k === 'o') {
          const isPlacing =
            activeTool === 'place' ||
            activeTool === 'array' ||
            (activeTool === 'copy' && Boolean(copySourceDeviceId))
          const step = e.shiftKey ? 45 : 90
          const delta = k === 'q' ? step : k === 'e' ? -step : 180
          if (isPlacing) {
            e.preventDefault()
            if (k === 'o') {
              setPlaceAngleDeg(null)
            } else {
              setPlaceAngleDeg((prev) => normalizeAngleDeg((prev ?? 0) + delta))
            }
          } else {
            const rawIds =
              selectedDeviceIds.length > 0
                ? selectedDeviceIds
                : selection.kind === 'device'
                  ? [selection.deviceId]
                  : []
            if (rawIds.length > 0) {
              e.preventDefault()
              const ids = filterUnlockedIds(rawIds)
              if (ids.length === 0) return
              if (k === 'o') {
                const map: Record<string, number | null> = {}
                for (const id of ids) map[id] = null
                cad.setDevicesRotationBatch(map)
              } else {
                const map: Record<string, number | null> = {}
                for (const id of ids) {
                  const cur =
                    cad.overrides.deviceRotationOverridesDeg[id] ??
                    customById.get(id)?.wall_angle_deg ??
                    placedById.get(id)?.wall_angle_deg ??
                    0
                  map[id] = normalizeAngleDeg(cur + delta)
                }
                cad.setDevicesRotationBatch(map)
              }
            }
          }
        }
      }
    }
  })

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => keyHandlerRef.current(e)
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const inspectUploadedPdf = useCallback(
    async (file: File) => {
      uploadAbortRef.current?.abort()
      const ac = new AbortController()
      uploadAbortRef.current = ac
      const seq = ++uploadSeqRef.current

      setStage({ kind: 'inspecting_pdf', file })
      setStatus({ msg: dict.pdfInspecting, tone: '' })
      try {
        const preflight = await pdfPreflightApi(file, session, ac.signal)
        if (ac.signal.aborted || seq !== uploadSeqRef.current) return

        if (preflight.classification === 'vector_single') {
          setStage({ kind: 'pdf_vector_single', file, preflight })
          setStatus({ msg: preflight.recommended_action, tone: 'ok' })
          return
        }

        if (preflight.classification === 'vector_multipage') {
          const picks: VectorPagePick[] = preflight.pages.map((pg, idx) => ({
            pageNo: pg.page_no,
            selected: preflight.vector_floor_pages.includes(pg.page_no),
            floor: pg.suggested_floor || (idx === 0 ? 'GF' : `${idx}F`),
            submainM: 10,
          }))
          setStage({ kind: 'pdf_vector_multipage', file, preflight, picks })
          setActiveTab('setup')
          setStatus({ msg: preflight.recommended_action, tone: '' })
          return
        }

        // Scanned raster blueprint PDF
        setStage({ kind: 'pdf_scanned_auto_detecting', file, preflight })
        setStatus({ msg: dict.pdfAutoDetecting, tone: '' })

        let autoRes = {
          ocr_available: preflight.ocr_available,
          detected_floors: [],
          summary: dict.pdfScannedNoRooms,
        } as Awaited<ReturnType<typeof pdfAutoDetectApi>>
        try {
          autoRes = await pdfAutoDetectApi(
            file,
            session,
            preflight.scanned_floor_pages.length > 0 ? preflight.scanned_floor_pages : undefined,
            ac.signal,
          )
        } catch {
          // Graceful fallback to manual calibration/trace
        }
        if (ac.signal.aborted || seq !== uploadSeqRef.current) return

        const { floors, activePageNo } = buildFloorsFromAutoDetect(preflight, autoRes)
        const features = autoRes.detected_features ?? []
        const poolDetected = features.includes('swimming_pool')
        if (poolDetected) {
          setForm((prev) => {
            if (prev.includePool) return prev
            autoEnabledPoolRef.current = true
            return { ...prev, includePool: true }
          })
        }
        setStage({
          kind: 'pdf_scanned_review',
          file,
          preflight,
          floors,
          activePageNo,
          summary: autoRes.summary,
          ocrAvailable: autoRes.ocr_available,
          overallCoveragePct: autoRes.overall_coverage_pct,
          crossCheckStatus: autoRes.cross_check_status,
          detectedFeatures: features,
          crossCheckNotes: autoRes.cross_check_notes,
        })
        const statusPrefix = autoRes.summary || dict.pdfScannedHdr
        setStatus({
          msg: poolDetected ? `${statusPrefix} · ${dict.ccPoolAutoEnabled}` : statusPrefix,
          tone: 'ok',
        })
        setBlueprintModalOpen(true)
      } catch (err) {
        if (err instanceof DOMException && err.name === 'AbortError') return
        if (seq !== uploadSeqRef.current) return
        const message = err instanceof Error ? err.message : String(err)
        setStage({ kind: 'pdf_error', file, message })
        setStatus({ msg: message, tone: 'err' })
      }
    },
    [session, dict],
  )

  const handleFilesSelected = useCallback(
    async (files: File[]) => {
      manualActionStartedRef.current = true
      initAbortRef.current?.abort()
      solveAbortRef.current?.abort()
      uploadAbortRef.current?.abort()
      resetAutoEnabledPool()
      clearOverrides()
      setBlueprintCrossCheck(null)
      if (files.length === 0) return

      // Immediately exit Demo Mode — never leave stale default demo drawings/KPIs on screen!
      setResult(null)
      setHasSolvedUpload(false)
      setIsSolving(false)
      setIsDirty(false)
      setActiveTab('setup')

      const first = files[0]
      const exts = files.map((f) => fileExtLower(f.name))
      const unsupported = files.filter((f) => {
        const ext = fileExtLower(f.name)
        return !PDF_IMAGE_EXTS.has(ext) && !CAD_MULTI_EXTS.has(ext) && !SINGLE_BIM_EXTS.has(ext)
      })
      if (unsupported.length > 0) {
        const badNames = unsupported.map((f) => f.name).join(', ')
        const msg = isEl
          ? `Μη υποστηριζόμενη μορφή αρχείου (${badNames}). Ανεβάστε αρχεία .DXF, .DWG, .IFC, .PDF ή εικόνες κατόψεων (.PNG, .JPG, .WEBP, .TIF).`
          : `Unsupported file format (${badNames}). Please upload .DXF, .DWG, .IFC, .PDF, or floorplan images (.PNG, .JPG, .WEBP, .TIF).`
        setStage({ kind: 'pdf_error', file: first, message: msg, retryable: false })
        setStatus({ msg, tone: 'err' })
        return
      }

      const hasPdfOrImg = exts.some((e) => PDF_IMAGE_EXTS.has(e))
      const hasCad = exts.some((e) => CAD_MULTI_EXTS.has(e))
      const hasIfc = exts.some((e) => SINGLE_BIM_EXTS.has(e))
      if ((hasPdfOrImg && (hasCad || hasIfc)) || (hasCad && hasIfc)) {
        const msg = isEl
          ? 'Μην αναμειγνύετε αρχεία CAD (.dxf/.dwg), BIM (.ifc) και PDF/εικόνες στην ίδια μεταφόρτωση. Επιλέξτε έναν τύπο αρχείων ανά έργο.'
          : 'Do not mix CAD (.dxf/.dwg), BIM (.ifc), and PDF/image files in the same upload. Select one file family per project.'
        setStage({ kind: 'pdf_error', file: first, message: msg, retryable: false })
        setStatus({ msg, tone: 'err' })
        return
      }

      if (hasIfc && files.length > 1) {
        const msg = isEl
          ? 'Ανεβάστε ένα μόνο αρχείο .IFC ανά έργο — το μοντέλο BIM περιέχει ήδη όλους τους ορόφους.'
          : 'Upload a single .IFC file per project — an IFC BIM model already contains all building storeys.'
        setStage({ kind: 'pdf_error', file: first, message: msg, retryable: false })
        setStatus({ msg, tone: 'err' })
        return
      }

      if (hasPdfOrImg) {
        if (files.length === 1 && exts[0] === '.pdf') {
          await inspectUploadedPdf(first)
          return
        }
        const ac = new AbortController()
        uploadAbortRef.current = ac
        const seq = ++uploadSeqRef.current
        setStage({ kind: 'inspecting_pdf', file: first })
        setStatus({
          msg: isEl
            ? `Συνένωση ${files.length} αρχείων κάτοψης (PDF/εικόνες) για έλεγχο & OCR...`
            : `Combining ${files.length} floorplan file(s) (PDF/images) for preflight & OCR...`,
          tone: '',
        })
        try {
          const mergedPdf = await combineFilesToPdfApi(files, session, ac.signal)
          if (ac.signal.aborted || seq !== uploadSeqRef.current) return
          await inspectUploadedPdf(mergedPdf)
        } catch (err) {
          if (err instanceof DOMException && err.name === 'AbortError') return
          if (seq !== uploadSeqRef.current) return
          const message = err instanceof Error ? err.message : String(err)
          setStage({ kind: 'pdf_error', file: first, message, retryable: false })
          setStatus({ msg: message, tone: 'err' })
        }
        return
      }

      const ac = new AbortController()
      uploadAbortRef.current = ac

      const floorRows: FloorRowSpec[] = files.map((fl, i) => ({
        filename: fl.name,
        floor: i === 0 ? 'GF' : `${i}F`,
        submainM: i === 0 ? 8 : 8 + i * 6,
      }))
      setStage({ kind: 'cad_ready', files, layers: [], layerChoices: {}, floorRows })
      const label =
        files.length === 1
          ? first.name
          : isEl
            ? `${files.length} αρχεία κατόψεων`
            : `${files.length} plan files`
      setStatus({
        msg: isEl
          ? `Φορτώθηκε '${label}' — ελέγξτε προαιρετικά τις ρυθμίσεις ή πατήστε Δημιουργία Ηλεκτρολογικών Σχεδίων.`
          : `Loaded '${label}' — review optional settings below or click Generate Electrical Plans.`,
        tone: 'ok',
      })

      const lower = first.name.toLowerCase()
      if (lower.endsWith('.dxf') || lower.endsWith('.dwg')) {
        try {
          const layers = await inspectDxfLayersApi(first, session, ac.signal)
          if (ac.signal.aborted) return
          setStage((prev) => (prev.kind === 'cad_ready' ? { ...prev, layers } : prev))
        } catch {
          // Layer inspection is optional advisory UI
        }
      }
    },
    [clearOverrides, inspectUploadedPdf, isEl, resetAutoEnabledPool, session],
  )

  const handleClearFiles = useCallback(() => {
    initAbortRef.current?.abort()
    uploadAbortRef.current?.abort()
    solveAbortRef.current?.abort()
    uploadSeqRef.current += 1
    if (globalFileInputRef.current) globalFileInputRef.current.value = ''
    if ('file' in stage) {
      releaseStagedUploadApi(stage.file, session)
    } else if (stage.kind === 'cad_ready' && stage.files.length === 1) {
      releaseStagedUploadApi(stage.files[0], session)
    } else if (stage.kind === 'traced_cad_ready' && stage.savedReview) {
      releaseStagedUploadApi(stage.savedReview.file, session)
    }
    resetAutoEnabledPool()
    setBlueprintModalOpen(false)
    setBlueprintCrossCheck(null)
    setHasSolvedUpload(false)
    setResult(null)
    clearOverrides()
    setStage({ kind: 'benchmark', template: benchmark })
    setActiveTab('setup')
    void runSolveForTarget({ kind: 'benchmark', template: benchmark }, form, EMPTY_CAD_OVERRIDES)
  }, [benchmark, clearOverrides, form, resetAutoEnabledPool, runSolveForTarget, session, stage])

  const loadExportedFloorsAndSolve = useCallback(
    async (
      floorsList: ExportedFloorDxf[],
      sourcePdfName: string,
      autoSolve: boolean,
      savedReview?: SavedBlueprintReviewSnapshot,
    ) => {
      if (floorsList.length === 0) return
      if (!autoSolve) {
        for (const fl of floorsList) {
          triggerFileDownload(new Blob([fl.dxf_text], { type: 'application/dxf' }), fl.filename)
        }
        setStatus({
          msg: isEl
            ? `Ολοκληρώθηκε η λήψη ${floorsList.length} ιχνηλατημένων αρχείων CAD .DXF.`
            : `Downloaded ${floorsList.length} traced CAD .DXF file(s).`,
          tone: 'ok',
        })
        return
      }
      const files = floorsList.map((fl) => new File([fl.dxf_text], fl.filename, { type: 'application/dxf' }))
      const floorRows: FloorRowSpec[] = floorsList.map((fl) => ({
        filename: fl.filename,
        floor: fl.floor,
        submainM: fl.submain_m || 10,
      }))
      const roomCount = floorsList.reduce((acc, fl) => acc + fl.room_count, 0)
      setBlueprintModalOpen(false)
      setStage({
        kind: 'traced_cad_ready',
        files,
        floorRows,
        sourcePdfName,
        roomCount,
        savedReview,
      })
      await runSolveForTarget(
        { kind: 'cad', files, floorRows, layerChoices: {} },
        undefined,
        undefined,
        { navigateToDrawingsOnSuccess: true },
      )
    },
    [isEl, runSolveForTarget],
  )

  const handleExportBlueprint = useCallback(
    async (autoSolve: boolean) => {
      if (stage.kind !== 'pdf_scanned_review') return
      const payload = buildTraceExportPayload(stage.file.name, stage.floors)
      if (!payload) {
        setStatus({ msg: dict.bpNeedRoom, tone: 'err' })
        return
      }
      const savedReview: SavedBlueprintReviewSnapshot = {
        file: stage.file,
        preflight: stage.preflight,
        floors: stage.floors,
        activePageNo: stage.activePageNo,
        summary: stage.summary,
        ocrAvailable: stage.ocrAvailable,
        overallCoveragePct: stage.overallCoveragePct,
        crossCheckStatus: stage.crossCheckStatus,
        detectedFeatures: stage.detectedFeatures,
        crossCheckNotes: stage.crossCheckNotes,
      }
      const orderRank: Record<string, number> = { B2: 0, B1: 1, GF: 2, '1F': 3, '2F': 4, '3F': 5 }
      const readyFloors = getCalibratedFloorsWithRooms(stage.floors).sort(
        (a, b) => (orderRank[a.floor] ?? 9) - (orderRank[b.floor] ?? 9) || a.pageNo - b.pageNo,
      )
      const thumbByPage = new Map(stage.preflight.pages.map((p) => [p.page_no, p.thumbnail_data_url]))
      const snapshotFloors = readyFloors.map((fl) => ({
        pageNo: fl.pageNo,
        floor: fl.floor,
        titleHint: fl.titleHint,
        roomCount: fl.rooms.length,
        areaM2: fl.crossCheck?.extracted_rooms_m2 ?? 0,
        crossCheck: fl.crossCheck,
        thumbnailUrl: thumbByPage.get(fl.pageNo) ?? '',
      }))
      const avgCov =
        stage.overallCoveragePct ??
        (snapshotFloors.some((f) => f.crossCheck)
          ? snapshotFloors.reduce((acc, f) => acc + (f.crossCheck?.footprint_coverage_pct ?? 0), 0) /
            Math.max(1, snapshotFloors.filter((f) => f.crossCheck).length)
          : 100)
      setBlueprintCrossCheck({
        sourcePdfName: stage.file.name,
        sourceFile: stage.file,
        overallCoveragePct: avgCov,
        status: stage.crossCheckStatus ?? 'pass',
        detectedFeatures: stage.detectedFeatures ?? [],
        notes: stage.crossCheckNotes ?? [],
        floors: snapshotFloors,
      })
      try {
        const floorsList = await exportTracedDxfApi(payload, session)
        await loadExportedFloorsAndSolve(floorsList, stage.file.name, autoSolve, savedReview)
      } catch (err) {
        setStatus({
          msg:
            err instanceof Error
              ? err.message
              : isEl
                ? 'Αποτυχία εξαγωγής ιχνηλατημένης κάτοψης σε DXF'
                : 'Traced blueprint DXF export failed',
          tone: 'err',
        })
      }
    },
    [stage, session, dict.bpNeedRoom, isEl, loadExportedFloorsAndSolve],
  )

  const handleExtractVectorFloors = useCallback(async () => {
    if (stage.kind !== 'pdf_vector_multipage') return
    const specs = stage.picks
      .filter((p) => p.selected)
      .map((p) => ({ page_no: p.pageNo, floor: p.floor, submain_m: p.submainM }))
    if (specs.length === 0) return
    setIsSolving(true)
    setStatus({
      msg: isEl
        ? 'Εξαγωγή διανυσματικών κατόψεων PDF σε επίπεδα CAD .DXF...'
        : 'Extracting vector PDF floor plans into layered CAD .DXF...',
      tone: '',
    })
    try {
      const floorsList = await extractVectorPdfFloorsApi(stage.file, specs, session)
      if (floorsList.length === 0) {
        setStatus({
          msg: isEl
            ? 'Δεν εξήχθησαν δωμάτια από τις επιλεγμένες σελίδες PDF. Χρησιμοποιήστε τη χειροκίνητη ιχνηλάτηση κάτοψης.'
            : 'No floor-plan rooms could be extracted from the selected PDF pages. Use the Interactive Blueprint Tracer instead.',
          tone: 'err',
        })
        return
      }
      await loadExportedFloorsAndSolve(floorsList, stage.file.name, true)
    } catch (err) {
      setStatus({
        msg:
          err instanceof Error
            ? err.message
            : isEl
              ? 'Αποτυχία εξαγωγής διανυσματικού PDF'
              : 'Vector PDF floor extraction failed',
        tone: 'err',
      })
    } finally {
      setIsSolving(false)
    }
  }, [stage, session, isEl, loadExportedFloorsAndSolve])

  const handleRunAgentReconstruct = useCallback(async () => {
    const targetFile: File | null =
      stage.kind === 'cad_ready' || stage.kind === 'traced_cad_ready'
        ? (stage.files[0] ?? null)
        : stage.kind === 'pdf_vector_single' ||
            stage.kind === 'pdf_vector_multipage' ||
            stage.kind === 'pdf_scanned_review' ||
            stage.kind === 'pdf_error' ||
            stage.kind === 'agent_review'
          ? stage.file
          : null
    if (!targetFile) return

    uploadAbortRef.current?.abort()
    const ac = new AbortController()
    uploadAbortRef.current = ac
    const seq = ++uploadSeqRef.current

    const initMsg = isEl
      ? 'Προετοιμασία κάτοψης για ανακατασκευή AI…'
      : 'Preparing architectural plan for AI reconstruction…'
    setStage({
      kind: 'agent_reconstructing',
      file: targetFile,
      stepMessage: initMsg,
      progressPct: 5,
    })
    setStatus({ msg: initMsg, tone: '' })

    try {
      const selectedPages =
        stage.kind === 'pdf_vector_multipage'
          ? stage.picks.filter((p) => p.selected).map((p) => Math.max(0, p.pageNo - 1))
          : undefined
      const res = await agentReconstructStreamApi(
        targetFile,
        session,
        (ev) => {
          if (ac.signal.aborted || seq !== uploadSeqRef.current) return
          setStage((prev) =>
            prev.kind === 'agent_reconstructing'
              ? { ...prev, stepMessage: ev.message, progressPct: ev.progress_pct }
              : prev,
          )
        },
        { pageIndices: selectedPages },
        ac.signal,
      )
      if (ac.signal.aborted || seq !== uploadSeqRef.current) return
      const firstFloor = res.overlays[0]?.floor ?? res.semantic_spec.floors[0]?.floor ?? 'GF'
      setStage({
        kind: 'agent_review',
        file: targetFile,
        result: res,
        activeFloor: firstFloor,
        viewMode: 'overlay',
      })
      setAgentModalOpen(true)
      setStatus({
        msg: isEl
          ? `Ανακατασκευή AI έτοιμη (${res.building.rooms?.length ?? 0} χώροι · ευθυγράμμιση ${res.provenance.mean_wall_alignment_pct.toFixed(1)}%).`
          : `AI reconstruction ready (${res.building.rooms?.length ?? 0} rooms · ${res.provenance.mean_wall_alignment_pct.toFixed(1)}% wall alignment).`,
        tone: 'ok',
      })
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') return
      if (seq !== uploadSeqRef.current) return
      const message = err instanceof Error ? err.message : String(err)
      setStage({ kind: 'pdf_error', file: targetFile, message, retryable: true })
      setStatus({ msg: message, tone: 'err' })
    }
  }, [isEl, session, stage])

  const handleApplyAgentPatch = useCallback(
    async (patches: AgentCriticPatchOp[]) => {
      if (stage.kind !== 'agent_review') return
      setIsAgentPatching(true)
      try {
        const updated = await agentPatchApi(
          stage.file,
          stage.result.semantic_spec,
          patches,
          session,
        )
        setStage((prev) =>
          prev.kind === 'agent_review' ? { ...prev, result: updated } : prev,
        )
      } finally {
        setIsAgentPatching(false)
      }
    },
    [session, stage],
  )

  const handleDownloadCleanDxf = useCallback(() => {
    if (stage.kind !== 'agent_review' || !stage.result.recreated_dxf_text) return
    const blob = new Blob([stage.result.recreated_dxf_text], { type: 'application/dxf;charset=utf-8' })
    triggerFileDownload(blob, stage.result.recreated_dxf_filename || 'reconstructed_arch.dxf')
  }, [stage])

  const primaryAction = resolvePrimaryAction(stage, isSolving, hasSolvedUpload)

  const runCurrentTargetWithOverrides = useCallback(
    async (nextCad?: CadOverridesState) => {
      const openDrawings =
        stage.kind !== 'benchmark' &&
        (!hasSolvedUpload || activeTab === 'setup')
      if (stage.kind === 'benchmark') {
        await runSolveForTarget({ kind: 'benchmark', template: benchmark }, form, nextCad)
      } else if (stage.kind === 'saved_revision') {
        await runSolveForTarget(
          { kind: 'building', building: stage.building },
          form,
          nextCad,
          { navigateToDrawingsOnSuccess: openDrawings },
        )
      } else if (stage.kind === 'agent_review') {
        setAgentModalOpen(false)
        await runSolveForTarget(
          { kind: 'building', building: stage.result.building },
          form,
          nextCad,
          { navigateToDrawingsOnSuccess: true, resetFloorToPrimary: true },
        )
      } else if (stage.kind === 'cad_ready' || stage.kind === 'traced_cad_ready') {
        await runSolveForTarget(
          {
            kind: 'cad',
            files: stage.files,
            floorRows: stage.floorRows,
            layerChoices: stage.kind === 'cad_ready' ? stage.layerChoices : {},
          },
          form,
          nextCad,
          { navigateToDrawingsOnSuccess: openDrawings },
        )
      } else if (stage.kind === 'pdf_vector_single') {
        await runSolveForTarget(
          {
            kind: 'cad',
            files: [stage.file],
            floorRows: [{ filename: stage.file.name, floor: 'GF', submainM: 10 }],
            layerChoices: {},
          },
          form,
          nextCad,
          { navigateToDrawingsOnSuccess: openDrawings },
        )
      }
    },
    [activeTab, benchmark, form, hasSolvedUpload, runSolveForTarget, stage],
  )

  const handlePrimaryCtaClick = async () => {
    switch (primaryAction.action) {
      case 'busy_wait':
        return
      case 'solve_benchmark':
      case 'solve_cad':
      case 'solve_vector_pdf':
      case 'solve_building':
      case 'solve_agent_building':
        await runCurrentTargetWithOverrides()
        return
      case 'extract_multipage_vector_pdf':
        await handleExtractVectorFloors()
        return
      case 'open_blueprint_review':
        setBlueprintModalOpen(true)
        return
      case 'solve_confirmed_blueprint':
        await handleExportBlueprint(true)
        return
      case 'retry_pdf_inspect':
        if (stage.kind === 'pdf_error' && stage.retryable !== false) {
          await inspectUploadedPdf(stage.file)
        }
        return
    }
  }

  const handleDownloadZip = async () => {
    if (
      stage.kind === 'inspecting_pdf' ||
      stage.kind === 'pdf_scanned_auto_detecting' ||
      stage.kind === 'agent_reconstructing' ||
      stage.kind === 'pdf_scanned_review' ||
      stage.kind === 'pdf_vector_multipage' ||
      stage.kind === 'pdf_error'
    ) {
      if (stage.kind === 'pdf_scanned_review') setBlueprintModalOpen(true)
      return
    }
    setIsDownloading(true)
    setStatus({ msg: dict.downloadingZipBtn, tone: '' })
    try {
      const payload = buildOverridesPayload(form, cad.overrides, layerStateRef.current)
      const target: Parameters<typeof downloadBundleApi>[0] =
        stage.kind === 'benchmark'
          ? { kind: 'benchmark', template: benchmark }
          : stage.kind === 'saved_revision'
            ? { kind: 'building', building: stage.building }
            : stage.kind === 'agent_review'
              ? { kind: 'building', building: stage.result.building }
              : stage.kind === 'pdf_vector_single'
                ? {
                    kind: 'cad',
                    files: [stage.file],
                    floorRows: [{ filename: stage.file.name, floor: 'GF', submainM: 10 }],
                    layerChoices: {},
                  }
                : {
                    kind: 'cad',
                    files: stage.files,
                    floorRows: stage.floorRows,
                    layerChoices: stage.kind === 'cad_ready' ? stage.layerChoices : {},
                  }
      const blob = await downloadBundleApi(target, payload, session)
      triggerFileDownload(blob, buildExportZipName(result?.result.design.building.project_name))
      setStatus({
        msg: isEl
          ? 'Ολοκληρώθηκε η λήψη του πλήρους πακέτου υποβολής ΑΗΚ (ZIP).'
          : 'Downloaded full EAC submission ZIP pack.',
        tone: 'ok',
      })
    } catch (err) {
      setStatus({
        msg:
          err instanceof Error
            ? err.message
            : isEl
              ? 'Αποτυχία λήψης πακέτου ZIP'
              : 'ZIP download failed',
        tone: 'err',
      })
    } finally {
      setIsDownloading(false)
    }
  }

  const hasUnappliedOverrides = overridesKey !== appliedOverridesKey
  const unappliedPendingCount = hasUnappliedOverrides ? Math.max(1, cad.pendingCount) : 0

  const handleDiscardOverrides = useCallback(() => {
    const hadApplied = appliedOverridesKey !== EMPTY_CAD_OVERRIDES_KEY
    cad.resetAll()
    setSelection({ kind: 'none' })
    setSelectedDeviceIds([])
    setCopySourceDeviceId(null)
    setActiveTool('select')
    if (hadApplied && result) {
      void runCurrentTargetWithOverrides(EMPTY_CAD_OVERRIDES)
    } else {
      setAppliedOverridesKey(EMPTY_CAD_OVERRIDES_KEY)
    }
  }, [appliedOverridesKey, cad, result, runCurrentTargetWithOverrides])

  const autoSyncDispatchRef = useRef<{
    overrides: CadOverridesState
    run: (nextCad?: CadOverridesState) => Promise<void>
  }>({ overrides: cad.overrides, run: runCurrentTargetWithOverrides })
  useLayoutEffect(() => {
    autoSyncDispatchRef.current = {
      overrides: cad.overrides,
      run: runCurrentTargetWithOverrides,
    }
  })

  const hasResult = result !== null
  const autoSyncTargetSolved =
    stage.kind === 'benchmark' ||
    stage.kind === 'saved_revision' ||
    (hasSolvedUpload &&
      (stage.kind === 'cad_ready' ||
        stage.kind === 'traced_cad_ready' ||
        stage.kind === 'pdf_vector_single' ||
        stage.kind === 'agent_review'))

  const hasUnsavedWork =
    stage.kind !== 'benchmark' || hasUnappliedOverrides || cad.pendingCount > 0 || isDirty

  useEffect(() => {
    if (!hasUnsavedWork || typeof window === 'undefined') return
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault()
      e.returnValue = ''
    }
    window.addEventListener('beforeunload', onBeforeUnload)
    return () => window.removeEventListener('beforeunload', onBeforeUnload)
  }, [hasUnsavedWork])

  // Automatic live recalculation for all CAD edits (add, move, drag, rotate, erase, circuit, switch, undo/redo)
  useEffect(() => {
    if (autoSyncTimerRef.current !== null) {
      window.clearTimeout(autoSyncTimerRef.current)
      autoSyncTimerRef.current = null
    }
    if (!autoSyncEnabled || !hasUnappliedOverrides || !hasResult || !autoSyncTargetSolved) return
    if (inFlightOverridesKeyRef.current === overridesKey) return

    const snapshotCad = autoSyncDispatchRef.current.overrides
    autoSyncTimerRef.current = window.setTimeout(() => {
      autoSyncTimerRef.current = null
      void autoSyncDispatchRef.current.run(snapshotCad)
    }, 380)

    return () => {
      if (autoSyncTimerRef.current !== null) {
        window.clearTimeout(autoSyncTimerRef.current)
        autoSyncTimerRef.current = null
      }
    }
  }, [
    autoSyncEnabled,
    autoSyncTargetSolved,
    hasResult,
    hasUnappliedOverrides,
    overridesKey,
  ])

  const primaryButtonText = (() => {
    if (isSolving) return dict.solvingBtn
    const base = dict[primaryAction.labelKey]
    const withRooms = primaryAction.roomCount ? `${base} (${primaryAction.roomCount})` : base
    return (isDirty || hasUnappliedOverrides) && !primaryAction.disabled ? `${withRooms} ●` : withRooms
  })()

  const updateFormField = <K extends keyof EngineeringFormState>(
    key: K,
    value: EngineeringFormState[K],
  ) => {
    if (key === 'includePool') autoEnabledPoolRef.current = false
    setForm((f) => ({ ...f, [key]: value }))
    setIsDirty(true)
  }

  const handleRelocateAnchor = (anchor: AnchorTarget, xMm: number, yMm: number) => {
    if (relocateSubBoardId) {
      const targetBoardId = relocateSubBoardId
      cad.patchBoard(targetBoardId, { location_mm: [xMm, yMm] })
      const prevBoardOv = cad.overrides.boardOverrides?.[targetBoardId] ?? {}
      const nextCad: CadOverridesState = {
        ...cad.overrides,
        boardOverrides: {
          ...(cad.overrides.boardOverrides ?? {}),
          [targetBoardId]: { ...prevBoardOv, location_mm: [xMm, yMm] },
        },
      }
      setRelocateSubBoardId(null)
      setRelocateMode(false)
      void runCurrentTargetWithOverrides(nextCad)
      return
    }
    cad.setAnchor(anchor, [xMm, yMm])
    const nextCad: CadOverridesState = {
      ...cad.overrides,
      anchorOverrides: { ...cad.overrides.anchorOverrides, [anchor]: [xMm, yMm] },
    }
    void runCurrentTargetWithOverrides(nextCad)
  }

  const handleStartRelocate = (anchor: AnchorTarget) => {
    setRelocateSubBoardId(null)
    setAnchorTarget(anchor)
    setRelocateMode(true)
    setActiveTool('select')
    setActiveTab('drawings')
    setStatus({
      msg: isEl
        ? `Κάντε κλικ στην κάτοψη για μετακίνηση: ${formatAnchorShort(anchor, true)} (Esc για ακύρωση).`
        : `Click anywhere on the Floorplan to relocate ${anchor.toUpperCase()} anchor (Esc to cancel).`,
      tone: '',
    })
  }

  const handleStartRelocateBoard = (boardId: string) => {
    const mainDbId = result?.result.design.building.db_anchor?.id ?? 'DB1'
    if (boardId === mainDbId) {
      handleStartRelocate('db')
      return
    }
    setRelocateSubBoardId(boardId)
    setAnchorTarget('db')
    setRelocateMode(true)
    setActiveTool('select')
    setActiveTab('drawings')
    const sbFloor =
      cad.overrides.boardOverrides?.[boardId]?.floor ??
      result?.result.design.building.sub_boards?.find((s) => s.board_id === boardId)?.floor
    if (sbFloor && result?.floors?.includes(sbFloor) && activeFloor !== 'ALL') {
      setActiveFloor(sbFloor)
    }
    setStatus({
      msg: isEl
        ? `Κάντε κλικ στην κάτοψη για μετακίνηση υποπίνακα ${boardId} (Esc για ακύρωση).`
        : `Click anywhere on the Floorplan to relocate sub-board ${boardId} (Esc to cancel).`,
      tone: '',
    })
  }

  const parsedPlaceHeightMm = (() => {
    const n = Number.parseFloat(placeHeightMm)
    return Number.isFinite(n) && n >= 0 && n <= 6000 ? n : undefined
  })()

  const handlePlaceAt = (xMm: number, yMm: number, roomId: string) => {
    const seq = customDevCounterRef.current++
    const deviceId = `CUST_${placeDeviceType.toUpperCase().slice(0, 6)}_${seq}`
    const targetLayerId =
      layerState.activeLayerId !== 'auto' ? layerState.activeLayerId : undefined
    cad.addCustomDevice(
      {
        device_id: deviceId,
        room_id: roomId,
        floor: activeFloor !== 'ALL' ? activeFloor : undefined,
        device_type: placeDeviceType,
        x_mm: xMm,
        y_mm: yMm,
        circuit_id: placeCircuitId || undefined,
        mounting_height_mm: parsedPlaceHeightMm,
        wall_angle_deg: placeAngleDeg ?? undefined,
      },
      targetLayerId,
    )
    setSelectedDeviceIds([])
    setSelection({ kind: 'device', deviceId })
    setRightDockOpen(true)
    setRightDockTab('inspector')
    const orientNote =
      placeAngleDeg !== null
        ? `${Math.round(placeAngleDeg)}°`
        : isEl
          ? 'αυτ. τοίχος'
          : 'auto wall'
    setStatus({
      msg: isEl
        ? `Τοποθετήθηκε ${formatDeviceType(placeDeviceType, true)} (${xMm}, ${yMm} mm · ${orientNote}) — ${autoSyncEnabled ? 'αυτόματη ενημέρωση…' : `πατήστε «${dict.applyOverrides}».`}`
        : `Placed ${placeDeviceType.replace(/_/g, ' ')} at (${xMm}, ${yMm} mm · ${orientNote}) — ${autoSyncEnabled ? 'updating automatically…' : 'click Apply & Recalculate.'}`,
      tone: 'ok',
    })
  }

  const handlePlaceArray = (points: Array<{ xMm: number; yMm: number; roomId: string }>) => {
    if (points.length === 0) return
    const targetLayerId =
      layerState.activeLayerId !== 'auto' ? layerState.activeLayerId : undefined
    const drafts: CustomDeviceDraft[] = points.map((pt) => {
      const seq = customDevCounterRef.current++
      return {
        device_id: `CUST_${placeDeviceType.toUpperCase().slice(0, 6)}_${seq}`,
        room_id: pt.roomId,
        floor: activeFloor !== 'ALL' ? activeFloor : undefined,
        device_type: placeDeviceType,
        x_mm: pt.xMm,
        y_mm: pt.yMm,
        circuit_id: placeCircuitId || undefined,
        mounting_height_mm: parsedPlaceHeightMm,
        wall_angle_deg: placeAngleDeg ?? undefined,
      }
    })
    cad.addCustomDevicesBatch(drafts, targetLayerId)
    const ids = drafts.map((d) => d.device_id)
    setSelectedDeviceIds(ids)
    setSelection({ kind: 'device', deviceId: ids[0] })
    setStatus({
      msg: isEl
        ? `Τοποθετήθηκαν ${drafts.length}× ${formatDeviceType(placeDeviceType, true)} (1 βήμα Ctrl+Z)${autoSyncEnabled ? ' — αυτόματη ενημέρωση…' : ''}.`
        : `Stamped ${drafts.length}× ${placeDeviceType.replace(/_/g, ' ')} array (single Ctrl+Z step)${autoSyncEnabled ? ' — updating automatically…' : ''}.`,
      tone: 'ok',
    })
  }

  const handleRotateDevices = (rawDeviceIds: string[], deltaDeg: number) => {
    const deviceIds = filterUnlockedIds(rawDeviceIds)
    if (deviceIds.length === 0) return
    const rotations: Record<string, number | null> = {}
    for (const id of deviceIds) {
      const cur =
        cad.overrides.deviceRotationOverridesDeg[id] ??
        customById.get(id)?.wall_angle_deg ??
        placedById.get(id)?.wall_angle_deg ??
        0
      rotations[id] = normalizeAngleDeg(cur + deltaDeg)
    }
    if (deviceIds.length === 1) {
      const only = deviceIds[0]
      cad.setDeviceRotation(only, rotations[only])
      setStatus({
        msg: isEl
          ? `Περιστράφηκε το ${only} στις ${Math.round(rotations[only] ?? 0)}°.`
          : `Rotated ${only} to ${Math.round(rotations[only] ?? 0)}°.`,
        tone: 'ok',
      })
    } else {
      cad.setDevicesRotationBatch(rotations)
      setStatus({
        msg: isEl
          ? `Περιστράφηκαν ${deviceIds.length} συσκευές (${deltaDeg > 0 ? '+' : ''}${deltaDeg}°).`
          : `Rotated ${deviceIds.length} devices (${deltaDeg > 0 ? '+' : ''}${deltaDeg}°).`,
        tone: 'ok',
      })
    }
  }

  const handleSetDeviceRotation = (deviceId: string, angleDeg: number | null) => {
    const lockedLayer = getDeviceLockedLayer(deviceId)
    if (lockedLayer) {
      handleBlockedLockedLayer(lockedLayer.code, isEl ? lockedLayer.labelEl : lockedLayer.labelEn)
      return
    }
    const next = angleDeg === null ? null : normalizeAngleDeg(angleDeg)
    cad.setDeviceRotation(deviceId, next)
    setStatus({
      msg:
        next === null
          ? isEl
            ? `Αυτόματος προσανατολισμός τοίχου για ${deviceId}.`
            : `Reset ${deviceId} to auto wall orientation.`
          : isEl
            ? `Προσανατολισμός ${deviceId} → ${Math.round(next)}°.`
            : `Oriented ${deviceId} → ${Math.round(next)}°.`,
      tone: 'ok',
    })
  }

  const handleAutoOrientDevices = (rawDeviceIds: string[]) => {
    const deviceIds = filterUnlockedIds(rawDeviceIds)
    if (deviceIds.length === 0) return
    const map: Record<string, number | null> = {}
    for (const id of deviceIds) map[id] = null
    cad.setDevicesRotationBatch(map)
    setStatus({
      msg: isEl
        ? `Επαναφορά σε αυτόματο προσανατολισμό τοίχου (${deviceIds.length}).`
        : `Auto-oriented ${deviceIds.length} device(s) to nearest wall.`,
      tone: 'ok',
    })
  }

  const handleMoveDeviceTo = (deviceId: string, xMm: number, yMm: number) => {
    const lockedLayer = getDeviceLockedLayer(deviceId)
    if (lockedLayer) {
      handleBlockedLockedLayer(lockedLayer.code, isEl ? lockedLayer.labelEl : lockedLayer.labelEn)
      return
    }
    cad.moveDevice(deviceId, [xMm, yMm])
    setSelection({ kind: 'device', deviceId })
    setStatus({
      msg: isEl
        ? `Μετακινήθηκε το ${deviceId} στη θέση (${xMm}, ${yMm} mm).`
        : `Moved ${deviceId} to (${xMm}, ${yMm} mm).`,
      tone: 'ok',
    })
  }

  const handleMoveAt = (xMm: number, yMm: number) => {
    const placed = result?.result.spatial.devices ?? []
    if (selectedDeviceIds.length > 1) {
      const movableIds = filterUnlockedIds(selectedDeviceIds)
      if (movableIds.length === 0) return
      const anchor = getEffectiveDeviceCoord(
        movableIds[0],
        placed,
        cad.overrides.customDevices,
        cad.overrides.movedDevicesMm,
      )
      if (!anchor) return
      const dx = xMm - anchor.xMm
      const dy = yMm - anchor.yMm
      const moves: Record<string, [number, number]> = {}
      for (const id of movableIds) {
        const cur = getEffectiveDeviceCoord(
          id,
          placed,
          cad.overrides.customDevices,
          cad.overrides.movedDevicesMm,
        )
        if (cur) moves[id] = [Math.round(cur.xMm + dx), Math.round(cur.yMm + dy)]
      }
      cad.moveDevicesBatch(moves)
      setActiveTool('select')
      setStatus({
        msg: isEl
          ? `Μετακινήθηκαν ${Object.keys(moves).length} συσκευές (ΔX ${dx}, ΔY ${dy} mm).`
          : `Moved ${Object.keys(moves).length} devices by (ΔX ${dx}, ΔY ${dy} mm).`,
        tone: 'ok',
      })
      return
    }
    if (selection.kind !== 'device') {
      setStatus({
        msg: isEl
          ? 'Σύρετε μια συσκευή ή επιλέξτε την πρώτα και κάντε κλικ στη νέα θέση.'
          : 'Drag any device directly, or click to select one and then click its new location.',
        tone: '',
      })
      return
    }
    const lockedLayer = getDeviceLockedLayer(selection.deviceId)
    if (lockedLayer) {
      handleBlockedLockedLayer(lockedLayer.code, isEl ? lockedLayer.labelEl : lockedLayer.labelEn)
      return
    }
    cad.moveDevice(selection.deviceId, [xMm, yMm])
    setActiveTool('select')
    setStatus({
      msg: autoSyncEnabled
        ? isEl
          ? `Μετακινήθηκε το ${selection.deviceId} στη θέση (${xMm}, ${yMm} mm).`
          : `Moved ${selection.deviceId} to (${xMm}, ${yMm} mm).`
        : isEl
          ? `Μετακινήθηκε το ${selection.deviceId} στη θέση (${xMm}, ${yMm} mm) — πατήστε «${dict.applyOverrides}» για επαναδρομολόγηση.`
          : `Moved ${selection.deviceId} to (${xMm}, ${yMm} mm) — click Apply & Re-Solve to re-route conduits.`,
      tone: 'ok',
    })
  }

  const resolveDeviceMeta = (deviceId: string) => {
    const placed = placedById.get(deviceId)
    if (placed) {
      return {
        deviceType: placed.device_type,
        circuitId: cad.overrides.deviceCircuitOverrides[deviceId] ?? placed.circuit_id ?? undefined,
        heightMm: placed.mounting_height_mm,
        label: placed.label,
        roomId: placed.room_id,
      }
    }
    const cust = customById.get(deviceId)
    if (cust) {
      return {
        deviceType: cust.device_type,
        circuitId: cad.overrides.deviceCircuitOverrides[deviceId] ?? cust.circuit_id ?? undefined,
        heightMm: cust.mounting_height_mm,
        label: cust.label,
        roomId: cust.room_id,
      }
    }
    return null
  }

  const handleCopyPickOrStamp = (
    targetDeviceId: string | null,
    xMm: number,
    yMm: number,
    roomId: string,
  ) => {
    if (!copySourceDeviceId) {
      if (!targetDeviceId) {
        setStatus({
          msg: isEl
            ? 'Κάντε κλικ σε μια υπάρχουσα συσκευή για επιλογή πηγής αντιγραφής.'
            : 'Click an existing device first to pick it as the copy source.',
          tone: '',
        })
        return
      }
      setCopySourceDeviceId(targetDeviceId)
      setSelection({ kind: 'device', deviceId: targetDeviceId })
      setStatus({
        msg: isEl
          ? `Πηγή αντιγραφής: ${targetDeviceId} — κλικ στην κάτοψη για τοποθέτηση αντιγράφων.`
          : `Copy source: ${targetDeviceId} — click anywhere on the plan to stamp clones.`,
        tone: 'ok',
      })
      return
    }
    const meta = resolveDeviceMeta(copySourceDeviceId)
    if (!meta) return
    const seq = customDevCounterRef.current++
    const newId = `CUST_${meta.deviceType.toUpperCase().slice(0, 6)}_${seq}`
    const targetLayerId =
      layerState.activeLayerId !== 'auto'
        ? layerState.activeLayerId
        : cad.overrides.deviceLayerOverrides[copySourceDeviceId]
    cad.addCustomDevice(
      {
        device_id: newId,
        room_id: roomId || meta.roomId,
        floor: activeFloor !== 'ALL' ? activeFloor : undefined,
        device_type: meta.deviceType,
        x_mm: xMm,
        y_mm: yMm,
        circuit_id: meta.circuitId,
        mounting_height_mm: meta.heightMm,
        wall_angle_deg: placeAngleDeg ?? undefined,
        label: meta.label,
      },
      targetLayerId,
    )
    setSelection({ kind: 'device', deviceId: newId })
    setStatus({
      msg: isEl
        ? `Αντιγράφηκε ${formatDeviceType(meta.deviceType, true)} → (${xMm}, ${yMm} mm).`
        : `Cloned ${meta.deviceType.replace(/_/g, ' ')} to (${xMm}, ${yMm} mm).`,
      tone: 'ok',
    })
  }

  const handleDuplicateDeviceOffset = (deviceId: string, dxMm: number, dyMm: number) => {
    const meta = resolveDeviceMeta(deviceId)
    const coord = getEffectiveDeviceCoord(
      deviceId,
      result?.result.spatial.devices ?? [],
      cad.overrides.customDevices,
      cad.overrides.movedDevicesMm,
    )
    if (!meta || !coord) return
    const seq = customDevCounterRef.current++
    const newId = `CUST_${meta.deviceType.toUpperCase().slice(0, 6)}_${seq}`
    const nx = Math.round(coord.xMm + dxMm)
    const ny = Math.round(coord.yMm + dyMm)
    const targetLayerId =
      layerState.activeLayerId !== 'auto'
        ? layerState.activeLayerId
        : cad.overrides.deviceLayerOverrides[deviceId]
    cad.addCustomDevice(
      {
        device_id: newId,
        room_id: meta.roomId,
        floor: activeFloor !== 'ALL' ? activeFloor : undefined,
        device_type: meta.deviceType,
        x_mm: nx,
        y_mm: ny,
        circuit_id: meta.circuitId,
        mounting_height_mm: meta.heightMm,
        label: meta.label,
      },
      targetLayerId,
    )
    setSelection({ kind: 'device', deviceId: newId })
    setStatus({
      msg: isEl
        ? `Διπλασιάστηκε το ${deviceId} (+${dxMm}, +${dyMm} mm).`
        : `Duplicated ${deviceId} (+${dxMm}, +${dyMm} mm).`,
      tone: 'ok',
    })
  }

  const handleEraseOrRestoreDevice = (deviceId: string) => {
    const lockedLayer = getDeviceLockedLayer(deviceId)
    if (lockedLayer) {
      handleBlockedLockedLayer(lockedLayer.code, isEl ? lockedLayer.labelEl : lockedLayer.labelEn)
      return
    }
    if (cad.overrides.deletedDeviceIds.includes(deviceId)) {
      cad.restoreDevice(deviceId)
      setStatus({
        msg: isEl ? `Επαναφέρθηκε το ${deviceId}.` : `Restored ${deviceId}.`,
        tone: 'ok',
      })
      return
    }
    cad.deleteDevice(deviceId)
    setSelectedDeviceIds((prev) => prev.filter((id) => id !== deviceId))
    if (selection.kind === 'device' && selection.deviceId === deviceId) {
      setSelection({ kind: 'none' })
    }
    setStatus({
      msg: isEl
        ? `Διαγράφηκε το ${deviceId} (κλικ ξανά στο × για επαναφορά ή Ctrl+Z).`
        : `Marked ${deviceId} deleted (click × again to restore or Ctrl+Z).`,
      tone: 'ok',
    })
  }

  const handleBrushCircuitDevice = (deviceId: string, altPick: boolean) => {
    const meta = resolveDeviceMeta(deviceId)
    if (altPick || !brushCircuitId) {
      if (meta?.circuitId) {
        setBrushCircuitId(meta.circuitId)
        setStatus({
          msg: isEl
            ? `Επιλέχθηκε κύκλωμα ${meta.circuitId} από ${deviceId} — κλικ σε συσκευές για εκχώρηση.`
            : `Sampled circuit ${meta.circuitId} from ${deviceId} — click devices to assign.`,
          tone: 'ok',
        })
      } else {
        setStatus({
          msg: isEl
            ? 'Επιλέξτε πρώτα κύκλωμα στόχο από τη γραμμή επιλογών.'
            : 'Choose a target circuit in the options bar first.',
          tone: '',
        })
      }
      return
    }
    const lockedLayer = getDeviceLockedLayer(deviceId)
    if (lockedLayer) {
      handleBlockedLockedLayer(lockedLayer.code, isEl ? lockedLayer.labelEl : lockedLayer.labelEn)
      return
    }
    cad.reassignDeviceCircuit(deviceId, brushCircuitId)
    setStatus({
      msg: isEl
        ? `Εκχωρήθηκε το ${deviceId} στο κύκλωμα ${brushCircuitId}.`
        : `Assigned ${deviceId} → circuit ${brushCircuitId}.`,
      tone: 'ok',
    })
  }

  const handleLinkSwitchDevice = (deviceId: string) => {
    const lockedLayer = getDeviceLockedLayer(deviceId)
    if (lockedLayer) {
      handleBlockedLockedLayer(lockedLayer.code, isEl ? lockedLayer.labelEl : lockedLayer.labelEn)
      return
    }
    const tag = switchGroupTag.trim() || 'a'
    cad.setSwitchGroup(deviceId, tag)
    setStatus({
      msg: isEl
        ? `Συνδέθηκε το ${deviceId} στην ομάδα διακόπτη «${tag}».`
        : `Linked ${deviceId} to switch group "${tag}".`,
      tone: 'ok',
    })
  }

  const handleNudgeSelected = (dxMm: number, dyMm: number) => {
    const placed = result?.result.spatial.devices ?? []
    const rawIds =
      selectedDeviceIds.length > 0
        ? selectedDeviceIds
        : selection.kind === 'device'
          ? [selection.deviceId]
          : []
    const ids = filterUnlockedIds(rawIds)
    if (ids.length === 0) return
    const moves: Record<string, [number, number]> = {}
    for (const id of ids) {
      const c = getEffectiveDeviceCoord(id, placed, cad.overrides.customDevices, cad.overrides.movedDevicesMm)
      if (c) moves[id] = [Math.round(c.xMm + dxMm), Math.round(c.yMm + dyMm)]
    }
    if (Object.keys(moves).length > 0) {
      cad.moveDevicesBatch(moves)
      setStatus({
        msg: isEl
          ? `Μετατοπίστηκαν ${Object.keys(moves).length} συσκευή(ές) κατά (ΔX ${dxMm}, ΔY ${dyMm} mm).`
          : `Nudged ${Object.keys(moves).length} device(s) by (ΔX ${dxMm}, ΔY ${dyMm} mm).`,
        tone: 'ok',
      })
    }
  }

  const handleAlignSelected = (mode: AlignMode) => {
    if (selectedDeviceIds.length < 2) return
    const movableIds = filterUnlockedIds(selectedDeviceIds)
    if (movableIds.length < 2) return
    const placed = result?.result.spatial.devices ?? []
    const items = movableIds
      .map((id) => {
        const c = getEffectiveDeviceCoord(id, placed, cad.overrides.customDevices, cad.overrides.movedDevicesMm)
        return c ? { deviceId: id, xMm: c.xMm, yMm: c.yMm } : null
      })
      .filter((x): x is { deviceId: string; xMm: number; yMm: number } => x !== null)
    const moves = computeAlignedCoords(items, mode)
    if (Object.keys(moves).length > 0) {
      cad.moveDevicesBatch(moves)
      setStatus({
        msg: isEl
          ? `Ευθυγραμμίστηκαν ${Object.keys(moves).length} συσκευές (1 βήμα Ctrl+Z).`
          : `Aligned ${Object.keys(moves).length} devices (single Ctrl+Z step).`,
        tone: 'ok',
      })
    }
  }

  const handleToggleMultiSelect = (deviceId: string) => {
    setSelectedDeviceIds((prev) => {
      const seed =
        prev.length === 0 && selection.kind === 'device' && selection.deviceId !== deviceId
          ? [selection.deviceId]
          : prev
      const next = seed.includes(deviceId)
        ? seed.filter((id) => id !== deviceId)
        : [...seed, deviceId]
      if (next.length === 1) setSelection({ kind: 'device', deviceId: next[0] })
      else if (next.length === 0) setSelection({ kind: 'none' })
      return next
    })
  }

  const handleSelectSameType = (deviceType: string) => {
    const delSet = new Set(cad.overrides.deletedDeviceIds)
    const hits = [
      ...(result?.result.spatial.devices ?? [])
        .filter((d) => !delSet.has(d.device_id) && d.device_type === deviceType)
        .map((d) => d.device_id),
      ...cad.overrides.customDevices
        .filter((d) => d.device_type === deviceType)
        .map((d) => d.device_id),
    ]
    setSelectedDeviceIds(hits)
    if (hits.length > 0) setSelection({ kind: 'device', deviceId: hits[0] })
    setStatus({
      msg: isEl
        ? `Επιλέχθηκαν ${hits.length}× ${formatDeviceType(deviceType, true)}.`
        : `Selected ${hits.length}× ${deviceType.replace(/_/g, ' ')}.`,
      tone: 'ok',
    })
  }

  const handleSelectSameCircuit = (circuitId: string) => {
    const delSet = new Set(cad.overrides.deletedDeviceIds)
    const hits = [
      ...(result?.result.spatial.devices ?? [])
        .filter(
          (d) =>
            !delSet.has(d.device_id) &&
            (cad.overrides.deviceCircuitOverrides[d.device_id] ?? d.circuit_id) === circuitId,
        )
        .map((d) => d.device_id),
      ...cad.overrides.customDevices
        .filter((d) => (cad.overrides.deviceCircuitOverrides[d.device_id] ?? d.circuit_id) === circuitId)
        .map((d) => d.device_id),
    ]
    setSelectedDeviceIds(hits)
    if (hits.length > 0) setSelection({ kind: 'device', deviceId: hits[0] })
    setStatus({
      msg: isEl
        ? `Επιλέχθηκαν ${hits.length} συσκευές στο κύκλωμα ${circuitId}.`
        : `Selected ${hits.length} devices on circuit ${circuitId}.`,
      tone: 'ok',
    })
  }

  const handleToggleDraftingAid = (
    key: 'gridVisible' | 'snapEnabled' | 'orthoEnabled' | 'osnapEnabled' | 'crosshairEnabled',
  ) => {
    setDraftingAids((a) => ({ ...a, [key]: !a[key] }))
  }

  const handleCycleGridStep = () => {
    setDraftingAids((a) => {
      const idx = GRID_STEP_OPTIONS.indexOf(a.gridStepMm)
      const next = GRID_STEP_OPTIONS[(idx + 1) % GRID_STEP_OPTIONS.length]
      return { ...a, snapEnabled: true, gridStepMm: next }
    })
  }

  const syncRibbonForTab = (tab: WorkbenchTabId) => {
    if (tab === 'drawings') setRibbonTab('tools')
    else if (tab === 'setup' || tab === 'supply' || tab === 'systems' || tab === 'workspace') {
      setRibbonTab('project')
    } else if (
      tab === 'site' ||
      tab === 'sld' ||
      tab === 'riser' ||
      tab === 'selectivity' ||
      tab === 'boards' ||
      tab === 'details'
    ) {
      setRibbonTab('sheets')
    } else {
      setRibbonTab('calcs')
    }
  }

  const handleRibbonTabChange = useCallback((next: RibbonTabKey) => {
    setRibbonTab(next)
    if (next === 'tools') {
      setActiveTab((prev) => (prev !== 'drawings' ? 'drawings' : prev))
    }
  }, [])

  const handleNavigate = (tab: WorkbenchTabId, drawer?: CadDrawerMode) => {
    setActiveTab(tab)
    syncRibbonForTab(tab)
    if (tab === 'drawings' && drawer !== undefined) {
      setCadDrawer(drawer)
    }
  }

  const handleSelectDemo = (id: BenchmarkId) => {
    if (globalFileInputRef.current) globalFileInputRef.current.value = ''
    resetAutoEnabledPool()
    setBenchmark(id)
    setHasSolvedUpload(false)
    setBlueprintCrossCheck(null)
    setStage({ kind: 'benchmark', template: id })
    clearOverrides()
    setActiveTab('drawings')
    setRibbonTab('tools')
    void runSolveForTarget(
      { kind: 'benchmark', template: id },
      form,
      EMPTY_CAD_OVERRIDES,
      { resetFloorToPrimary: true },
    )
  }

  const handleLoadRevisionPreview = useCallback(
    (meta: {
      projectId: string
      projectName: string
      revisionNumber: number
      envelope: SolvePreviewEnvelope
    }) => {
      manualActionStartedRef.current = true
      initAbortRef.current?.abort()
      uploadAbortRef.current?.abort()
      solveAbortRef.current?.abort()
      resetAutoEnabledPool()
      clearOverrides()
      setBlueprintModalOpen(false)
      setBlueprintCrossCheck(null)
      setIsDirty(false)
      setStage({
        kind: 'saved_revision',
        projectId: meta.projectId,
        projectName: meta.projectName,
        revisionNumber: meta.revisionNumber,
        building: meta.envelope.result.design.building as unknown as Record<string, unknown>,
      })
      setResult(meta.envelope)
      setHasSolvedUpload(true)
      syncFloorSelectionForEnvelope(meta.envelope, true)
      setActiveTab('drawings')
      setStatus({
        msg: isEl
          ? `Φορτώθηκε η αναθεώρηση v${meta.revisionNumber} του έργου «${meta.projectName}» στο CAD Studio.`
          : `Loaded revision v${meta.revisionNumber} of "${meta.projectName}" in CAD Studio.`,
        tone: 'ok',
      })
    },
    [clearOverrides, isEl, resetAutoEnabledPool, syncFloorSelectionForEnvelope],
  )

  const handleTriggerFilePicker = () => {
    globalFileInputRef.current?.click()
  }

  const handleCancelCadMode = () => {
    setRelocateMode(false)
    setRelocateSubBoardId(null)
    setCopySourceDeviceId(null)
    setSelectedDeviceIds([])
    setActiveTool('select')
  }

  const handleSelectEntity = (sel: CadSelection) => {
    setSelectedDeviceIds([])
    setSelection(sel)
    if (sel.kind !== 'none') {
      setRightDockOpen(true)
      setRightDockTab('inspector')
    } else if (activeTab === 'drawings') {
      setRightDockTab('layers')
    }
    if (result && activeFloor !== 'ALL' && (result.floor_sheets || result.preview_token)) {
      const rooms = result.result.design.building.rooms
      const subBoards = result.result.design.building.sub_boards ?? []
      let targetFloor: string | undefined
      if (sel.kind === 'room') {
        targetFloor = rooms.find((r) => r.id === sel.roomId)?.floor
      } else if (sel.kind === 'device') {
        const dev = placedById.get(sel.deviceId)
        if (dev) {
          targetFloor = rooms.find((r) => r.id === dev.room_id)?.floor
        }
      } else if (sel.kind === 'board') {
        targetFloor = subBoards.find((sb) => sb.board_id === sel.boardId)?.floor
      }
      const floorAvailable =
        Boolean(targetFloor) &&
        (Boolean(result.floor_sheets?.[targetFloor as string]) ||
          (Boolean(result.preview_token) && Boolean(result.floors?.includes(targetFloor as string))))
      if (targetFloor && targetFloor !== activeFloor && floorAvailable) {
        setActiveFloor(targetFloor)
      }
    }
  }

  const handleSearchKnowledge = (q: string) => {
    setKbQuery(q)
    setActiveTab('knowledge')
  }

  const handleCopyArchitectEmail = async () => {
    const fname = stage.kind === 'pdf_scanned_review' ? stage.file.name : 'architectural_plans.pdf'
    const txt =
      config.uiLang === 'el'
        ? `Καλημέρα σας,\n\nΣχετικά με τα αρχιτεκτονικά σχέδια (${fname}), το PDF είναι σαρωμένη εικόνα χωρίς διανυσματική γεωμετρία CAD. Θα μπορούσατε να μας αποστείλετε τα πρωτότυπα αρχεία AutoCAD (.dwg / .dxf) ή διανυσματικό PDF κατόψεων;\n\nΕυχαριστούμε.`
        : `Hello,\n\nRegarding the architectural drawings (${fname}), the PDF contains scanned raster images rather than vector CAD geometry. Could you please share the original AutoCAD (.dwg / .dxf) or vector PDF floor plans?\n\nThank you.`
    try {
      await navigator.clipboard.writeText(txt)
      setStatus({ msg: dict.pdfEmailCopied, tone: 'ok' })
    } catch {
      setStatus({ msg: txt, tone: '' })
    }
  }

  const handlePlanSheetChange = (sheet: PlanSheet) => {
    setPlanSheet(sheet)
    if (sheet === 'heatmap') {
      dispatchLayer({ type: 'SET_VISIBLE', layerId: 'heatmap', visible: true })
    }
  }

  const handleToggleHeatmap = () => {
    if (activeTab !== 'drawings' || planSheet !== 'heatmap') {
      setActiveTab('drawings')
      setPlanSheet('heatmap')
      dispatchLayer({ type: 'SET_VISIBLE', layerId: 'heatmap', visible: true })
      return
    }
    dispatchLayer({ type: 'TOGGLE_VISIBLE', layerId: 'heatmap' })
  }

  const handleDeleteCustomLayer = useCallback(
    (layerId: string) => {
      cad.clearLayerAssignments(layerId)
      dispatchLayer({ type: 'DELETE_CUSTOM_LAYER', layerId })
    },
    [cad],
  )

  const design = result?.result.design
  const { blockers, warnings, infos } = useMemo(() => {
    let b = 0
    let w = 0
    let i = 0
    for (const fl of design?.review_flags ?? []) {
      if (fl.severity === 'blocker') b += 1
      else if (fl.severity === 'warning') w += 1
      else if (fl.severity === 'info') i += 1
    }
    return { blockers: b, warnings: w, infos: i }
  }, [design?.review_flags])
  const hasUploadedFile = stage.kind !== 'benchmark'
  const uploadedShortName = (() => {
    switch (stage.kind) {
      case 'benchmark':
        return ''
      case 'cad_ready':
        return stage.files.length === 1
          ? stage.files[0].name
          : `${stage.files.length} ${isEl ? 'αρχεία CAD' : 'CAD files'}`
      case 'traced_cad_ready':
        return stage.sourcePdfName
      case 'saved_revision':
        return `${stage.projectName} · v${stage.revisionNumber}`
      default:
        return stage.file.name
    }
  })()

  const activeProjectLabel = hasUploadedFile
    ? design
      ? `${isEl ? 'ΕΡΓΟ' : 'YOUR PLAN'} · ${formatProjectTitle(design.building.project_name, isEl)} · ${design.building.total_floor_area_m2.toFixed(0)} m²`
      : `${isEl ? 'ΕΡΓΟ' : 'YOUR PLAN'} · ${uploadedShortName}`
    : design
      ? `${isEl ? 'ΔΕΙΓΜΑ' : 'DEMO'} · ${formatProjectTitle(design.building.project_name, isEl)} · ${design.building.total_floor_area_m2.toFixed(0)} m²`
      : ''

  const downloadDisabled =
    isSolving ||
    isDownloading ||
    !result ||
    stage.kind === 'inspecting_pdf' ||
    stage.kind === 'pdf_scanned_auto_detecting' ||
    stage.kind === 'agent_reconstructing' ||
    stage.kind === 'pdf_vector_multipage' ||
    stage.kind === 'pdf_scanned_review' ||
    stage.kind === 'pdf_error'

  const showRightDock =
    rightDockOpen && (rightDockTab === 'inspector' || activeTab === 'drawings')
  const showLayersInDock = showRightDock && rightDockTab === 'layers' && activeTab === 'drawings'
  const showInspectorInDock = showRightDock && rightDockTab === 'inspector'

  const handleToggleInspector = () => {
    if (showInspectorInDock) {
      setRightDockOpen(false)
    } else {
      setRightDockOpen(true)
      setRightDockTab('inspector')
    }
  }

  const handleToggleLayersDock = () => {
    if (activeTab !== 'drawings') {
      setActiveTab('drawings')
      syncRibbonForTab('drawings')
      setRightDockOpen(true)
      setRightDockTab('layers')
      return
    }
    if (showLayersInDock) {
      setRightDockOpen(false)
    } else {
      setRightDockOpen(true)
      setRightDockTab('layers')
    }
  }

  const shellGridClass = `wb-cad-shell ${showRightDock ? 'has-right' : 'no-right'}`

  const activeStage: WorkflowStage =
    activeTab === 'setup' || activeTab === 'supply' || activeTab === 'systems'
      ? 1
      : activeTab === 'drawings' || activeTab === 'site'
        ? 2
        : activeTab === 'circuits' ||
            activeTab === 'sld' ||
            activeTab === 'riser' ||
            activeTab === 'selectivity' ||
            activeTab === 'boards' ||
            activeTab === 'flags' ||
            activeTab === 'details'
          ? 3
          : activeTab === 'knowledge' || activeTab === 'guide'
            ? 0
            : 4

  const spatial = result?.result.spatial ?? null
  const isUnpricedTender =
    Boolean(design?.boq) &&
    (Boolean(design?.boq?.is_tender_blank_rates || design?.boq?.tender_blank_rates) ||
      (form.tenderBlankRates && (design?.boq?.grand_total_eur ?? 0) === 0))
  const showDemoStrip =
    stage.kind === 'benchmark' &&
    activeTab !== 'setup' &&
    activeTab !== 'supply' &&
    activeTab !== 'systems' &&
    Boolean(design)
  const anchorLabelMap: Record<AnchorTarget, string> = {
    db: dict.anchorDb,
    meter: dict.anchorMeter,
    earth: dict.anchorEarth,
    telecom: dict.anchorTelecom,
  }
  const hasDeviceSelection = selectedDeviceIds.length > 0 || selection.kind === 'device'
  const selectedDeviceAngleDeg = (() => {
    if (selection.kind !== 'device') return null
    const did = selection.deviceId
    const ovr = cad.overrides.deviceRotationOverridesDeg[did]
    if (ovr !== undefined) return ovr
    const cust = customById.get(did)
    if (cust?.wall_angle_deg !== undefined) return cust.wall_angle_deg
    const pl = placedById.get(did)
    return pl?.wall_angle_deg ?? 0
  })()
  const selectedDeviceAngleManual = (() => {
    if (selection.kind !== 'device') return false
    const did = selection.deviceId
    if (cad.overrides.deviceRotationOverridesDeg[did] !== undefined) return true
    const cust = customById.get(did)
    if (cust?.wall_angle_deg !== undefined) return true
    const pl = placedById.get(did)
    return Boolean(pl?.rotation_is_manual)
  })()
  const handleRibbonRotate = (deltaDeg: number) => {
    const ids =
      selectedDeviceIds.length > 0
        ? selectedDeviceIds
        : selection.kind === 'device'
          ? [selection.deviceId]
          : []
    if (ids.length > 0) {
      handleRotateDevices(ids, deltaDeg)
      return
    }
    const base = placeAngleDeg ?? 0
    const next = (((base + deltaDeg) % 360) + 360) % 360
    setPlaceAngleDeg(next >= 360 ? 0 : next)
  }
  const handleRibbonAutoOrient = () => {
    const ids =
      selectedDeviceIds.length > 0
        ? selectedDeviceIds
        : selection.kind === 'device'
          ? [selection.deviceId]
          : []
    if (ids.length > 0) {
      handleAutoOrientDevices(ids)
    } else {
      setPlaceAngleDeg(null)
    }
  }
  const openBlueprintReviewFromTop = () => {
    if (stage.kind === 'traced_cad_ready' && stage.savedReview) {
      setStage({ kind: 'pdf_scanned_review', ...stage.savedReview })
      setBlueprintModalOpen(true)
    }
  }

  return (
    <div className={`wb-app-frame ${ribbonCollapsed ? 'is-ribbon-min' : ''}`}>
      {/* Globally accessible hidden file input for File Menu, Dropzone & Automated Tests */}
      <input
        ref={globalFileInputRef}
        id="dxfFile"
        type="file"
        className="sr-only"
        accept={acceptExts.join(',')}
        multiple
        onChange={(e) => {
          const list = e.target.files ? Array.from(e.target.files) : []
          e.target.value = ''
          if (list.length > 0) void handleFilesSelected(list)
        }}
      />

      {/* Row 1 & 2: Lean 4-Tab AutoCAD/Revit Top Ribbon (Zero Duplicate Controls) */}
      <TopMenuBar
        config={config}
        dict={dict}
        session={session}
        activeProjectLabel={activeProjectLabel}
        benchmark={benchmark}
        hasUploadedFile={hasUploadedFile}
        hasSolvedUpload={hasSolvedUpload}
        canUndo={cad.canUndo}
        canRedo={cad.canRedo}
        pendingCount={unappliedPendingCount}
        blockers={blockers}
        warnings={warnings}
        isDownloading={isDownloading}
        downloadDisabled={downloadDisabled}
        primaryButtonText={primaryButtonText}
        primaryDisabled={primaryAction.disabled}
        showInspector={showInspectorInDock}
        activeRibbonTab={ribbonTab}
        onRibbonTabChange={handleRibbonTabChange}
        ribbonCollapsed={ribbonCollapsed}
        onToggleRibbonCollapsed={() => setRibbonCollapsed((v) => !v)}
        activeTab={activeTab}
        planSheet={planSheet}
        cadDrawer={cadDrawer}
        splitPlanSld={splitPlanSld}
        activeTool={activeTool}
        relocateMode={relocateMode}
        anchorTarget={anchorTarget}
        anchorLabelMap={anchorLabelMap}
        showBlueprintRoomsBtn={stage.kind === 'traced_cad_ready' && Boolean(stage.savedReview)}
        hasDeviceSelection={hasDeviceSelection}
        placeAngleDeg={placeAngleDeg}
        selectedDeviceAngleDeg={selectedDeviceAngleDeg}
        selectedDeviceAngleManual={selectedDeviceAngleManual}
        layerState={layerState}
        layersDockOpen={showLayersInDock}
        onToggleLayersDock={handleToggleLayersDock}
        onOpenLayerManager={() => setLayerManagerOpen(true)}
        onTriggerUpload={handleTriggerFilePicker}
        onSelectDemo={handleSelectDemo}
        onClearUpload={handleClearFiles}
        onNavigate={handleNavigate}
        onOpenPlanSheet={(sh) => {
          setActiveTab('drawings')
          handlePlanSheetChange(sh)
        }}
        onOpenCadDrawer={(mode) => {
          setActiveTab('drawings')
          setCadDrawer(mode)
        }}
        onSelectTool={(tool) => {
          setActiveTab('drawings')
          setRibbonTab('tools')
          setRelocateMode(false)
          if (tool === 'copy' && selection.kind === 'device' && !copySourceDeviceId) {
            setCopySourceDeviceId(selection.deviceId)
          }
          setActiveTool(tool)
        }}
        onStartRelocate={handleStartRelocate}
        onAnchorTargetChange={setAnchorTarget}
        onToggleRelocateMode={(next) =>
          setRelocateMode((cur) => (typeof next === 'boolean' ? next : !cur))
        }
        onOpenBlueprintReview={openBlueprintReviewFromTop}
        onToggleSplitPlanSld={() => setSplitPlanSld((v) => !v)}
        onRotateAction={handleRibbonRotate}
        onAutoOrientAction={handleRibbonAutoOrient}
        onToggleInspector={handleToggleInspector}
        onUndo={cad.undo}
        onRedo={cad.redo}
        onRecalculate={() => void handlePrimaryCtaClick()}
        onResetOverrides={handleDiscardOverrides}
        onDownloadZip={() => void handleDownloadZip()}
        onOpenHowToUse={() => setHowToUseOpen(true)}
        onOpenAuth={() => setAuthModalOpen(true)}
        onLogout={() => {
          safeStorageRemove('cyelec_jwt')
          setSession((s) => ({ ...s, token: null, tenantId: 'anonymous', user: null }))
        }}
        onSwitchUiLang={handleSwitchUiLang}
      />

      {/* Row 3: Razor-Thin 24px Live Engineering Telemetry Strip */}
      <Header
        uiLang={config.uiLang}
        dict={dict}
        showTelemetry={stage.kind === 'benchmark' || Boolean(design)}
        design={design ?? null}
        spatial={spatial}
        isUnpricedTender={isUnpricedTender}
        blockers={blockers}
        warnings={warnings}
        infos={infos}
        showDemoStrip={showDemoStrip}
        onNavigate={handleNavigate}
        onTriggerFilePicker={handleTriggerFilePicker}
      />

      {/* Optional Revit-Style Contextual Tool Options Bar docked flush on the top bar */}
      {activeTab === 'drawings' && Boolean(result) && (
        <div className="wb-top-options-host">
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
            onPlaceAngleChange={setPlaceAngleDeg}
            selectedDeviceAngleDeg={selectedDeviceAngleDeg}
            selectedDeviceAngleManual={selectedDeviceAngleManual}
            onRotateSelected={(deltaDeg) => {
              const ids =
                selectedDeviceIds.length > 0
                  ? selectedDeviceIds
                  : selection.kind === 'device'
                    ? [selection.deviceId]
                    : []
              if (ids.length > 0) handleRotateDevices(ids, deltaDeg)
            }}
            onAutoOrientSelected={() => {
              const ids =
                selectedDeviceIds.length > 0
                  ? selectedDeviceIds
                  : selection.kind === 'device'
                    ? [selection.deviceId]
                    : []
              if (ids.length > 0) handleAutoOrientDevices(ids)
            }}
            onSetSelectedAngle={(angleDeg) => {
              if (selection.kind === 'device') {
                handleSetDeviceRotation(selection.deviceId, angleDeg)
              }
            }}
            onPlaceCircuitChange={setPlaceCircuitId}
            onPlaceHeightChange={setPlaceHeightMm}
            onArrayModeChange={setArrayMode}
            onArrayCountChange={setArrayCount}
            onArrayColsChange={setArrayCols}
            onArrayRowsChange={setArrayRows}
            onBrushCircuitChange={setBrushCircuitId}
            onSwitchGroupChange={setSwitchGroupTag}
            onMeasureModeChange={setMeasureMode}
            onClearanceRadiusChange={setClearanceRadiusMm}
            onClearClearanceCircles={() => setClearanceCircles([])}
            onClearCopySource={() => setCopySourceDeviceId(null)}
            onNudgeSelected={handleNudgeSelected}
            onAlignSelected={handleAlignSelected}
            onBatchAssignCircuit={(cid) => {
              const ids = filterUnlockedIds(selectedDeviceIds)
              if (ids.length === 0) return
              cad.reassignDevicesCircuitBatch(ids, cid)
              setStatus({
                msg: isEl
                  ? `Εκχωρήθηκαν ${ids.length} συσκευές στο κύκλωμα ${cid}.`
                  : `Assigned ${ids.length} devices → circuit ${cid}.`,
                tone: 'ok',
              })
            }}
            onBatchDeleteSelected={() => {
              const ids = filterUnlockedIds(selectedDeviceIds)
              if (ids.length === 0) return
              cad.deleteDevicesBatch(ids)
              setStatus({
                msg: isEl
                  ? `Διαγράφηκαν ${ids.length} συσκευές.`
                  : `Removed ${ids.length} selected devices.`,
                tone: 'ok',
              })
              setSelectedDeviceIds([])
              setSelection({ kind: 'none' })
            }}
            onStartMoveSelected={() => setActiveTool('move')}
            onClearMultiSelect={() => setSelectedDeviceIds([])}
          />
        </div>
      )}

      {/* Main Full-Width Studio Shell: Spacious Active Page + Docked Right Layers/Inspector */}
      <div className={shellGridClass}>
        <ResultsWorkspace
          config={config}
          dict={dict}
          uiLang={config.uiLang}
          guideTabHtml={config.guideTabHtml}
          data={result}
          form={form}
          isDirty={isDirty}
          isSolving={isSolving}
          hasSolvedUpload={hasSolvedUpload}
          lazySheetLoading={lazySheetState.loading}
          lazySheetError={lazySheetState.error}
          onRetryLazySheet={() => {
            if (lazySheetState.lastReq) {
              handleRequestLazySheet(lazySheetState.lastReq)
            }
          }}
          solveError={status.tone === 'err' ? status.msg : null}
          primaryButtonText={primaryButtonText}
          primaryDisabled={primaryAction.disabled}
          session={session}
          stage={stage}
          benchmark={benchmark}
          activeStage={activeStage}
          activeTab={activeTab}
          cadDrawer={cadDrawer}
          splitPlanSld={splitPlanSld}
          onToggleSplitPlanSld={() => setSplitPlanSld((v) => !v)}
          kbQuery={kbQuery}
          onActiveTabChange={(tab) => {
            setActiveTab(tab)
            syncRibbonForTab(tab)
          }}
          onCadDrawerChange={setCadDrawer}
          planSheet={planSheet}
          onPlanSheetChange={handlePlanSheetChange}
          activeFloor={activeFloor}
          onActiveFloorChange={handleActiveFloorChange}
          selectedSldBoard={selectedSldBoard}
          onSelectSldBoard={setSelectedSldBoard}
          focusedRoomId={focusedRoomId}
          roomContextMode={roomContextMode}
          reviewedRoomIds={reviewedRoomIds}
          onFocusRoom={handleFocusRoom}
          onRoomContextModeChange={setRoomContextMode}
          onToggleRoomReviewed={handleToggleRoomReviewed}
          blueprintCrossCheck={blueprintCrossCheck}
          overrides={cad.overrides}
          pendingEditsCount={unappliedPendingCount}
          canUndo={cad.canUndo}
          canRedo={cad.canRedo}
          selection={selection}
          selectedDeviceIds={selectedDeviceIds}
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
          clearanceCircles={clearanceCircles}
          draftingAids={draftingAids}
          anchorTarget={anchorTarget}
          relocateMode={relocateMode}
          layerState={layerState}
          layerEntityCounts={layerEntityCounts}
          isDownloading={isDownloading}
          onSelect={handleSelectEntity}
          onRenameDevice={(devId) => {
            handleSelectEntity({ kind: 'device', deviceId: devId })
            window.requestAnimationFrame(() => {
              const inp = document.getElementById('inspDeviceLabelInput') as HTMLInputElement | null
              inp?.focus()
              inp?.select()
            })
          }}
          onToggleMultiSelect={handleToggleMultiSelect}
          onMarqueeSelect={(ids) => {
            setSelectedDeviceIds(ids)
            if (ids.length === 1) setSelection({ kind: 'device', deviceId: ids[0] })
            else if (ids.length > 1) {
              setSelection({ kind: 'device', deviceId: ids[0] })
              setStatus({
                msg: isEl
                  ? `Επιλέχθηκαν ${ids.length} συσκευές με πλαίσιο — χρησιμοποιήστε Ευθυγράμμιση / Κατανομή / Διαγραφή.`
                  : `Box-selected ${ids.length} devices — use Align, Distribute, Batch Circuit, Move, or Delete.`,
                tone: 'ok',
              })
            }
          }}
          onSelectSameType={handleSelectSameType}
          onSelectSameCircuit={handleSelectSameCircuit}
          onClearMultiSelect={() => setSelectedDeviceIds([])}
          onToolChange={(tool) => {
            if (tool === 'copy' && selection.kind === 'device' && !copySourceDeviceId) {
              setCopySourceDeviceId(selection.deviceId)
            }
            setActiveTool(tool)
          }}
          onPlaceCircuitChange={setPlaceCircuitId}
          onPlaceHeightChange={setPlaceHeightMm}
          placeAngleDeg={placeAngleDeg}
          onPlaceAngleChange={setPlaceAngleDeg}
          autoSyncEnabled={autoSyncEnabled}
          onRotateDevices={handleRotateDevices}
          onSetDeviceRotation={handleSetDeviceRotation}
          onAutoOrientDevices={handleAutoOrientDevices}
          onArrayModeChange={setArrayMode}
          onArrayCountChange={setArrayCount}
          onArrayColsChange={setArrayCols}
          onArrayRowsChange={setArrayRows}
          onBrushCircuitChange={setBrushCircuitId}
          onSwitchGroupChange={setSwitchGroupTag}
          onMeasureModeChange={setMeasureMode}
          onClearanceRadiusChange={setClearanceRadiusMm}
          onAddClearanceCircle={(xMm, yMm) =>
            setClearanceCircles((prev) => [
              ...prev,
              { id: clearanceIdRef.current++, xMm, yMm, radiusMm: clearanceRadiusMm },
            ])
          }
          onClearClearanceCircles={() => setClearanceCircles([])}
          onClearCopySource={() => setCopySourceDeviceId(null)}
          onSetCopySource={(devId) => {
            setCopySourceDeviceId(devId)
            setSelection({ kind: 'device', deviceId: devId })
            setStatus({
              msg: isEl
                ? `Πηγή αντιγραφής: ${devId} — κλικ στην κάτοψη για τοποθέτηση αντιγράφων.`
                : `Copy source: ${devId} — click anywhere on the plan to stamp clones.`,
              tone: 'ok',
            })
          }}
          onAnchorTargetChange={setAnchorTarget}
          onToggleRelocateMode={(next) =>
            setRelocateMode((cur) => (typeof next === 'boolean' ? next : !cur))
          }
          onCancelCadMode={handleCancelCadMode}
          onToggleHeatmap={handleToggleHeatmap}
          onDispatchLayer={dispatchLayer}
          onOpenLayerManager={() => setLayerManagerOpen(true)}
          onBlockedLockedLayer={handleBlockedLockedLayer}
          onSetDeviceLayer={cad.setDeviceLayer}
          onResetLayers={() => dispatchLayer({ type: 'SHOW_ALL' })}
          onSelectPlaceSymbol={(deviceType) => {
            setRelocateMode(false)
            setPlaceDeviceType(deviceType)
            setActiveTool((cur) => (cur === 'array' ? 'array' : 'place'))
            setActiveTab('drawings')
          }}
          onStartArrayWithSymbol={(deviceType) => {
            setRelocateMode(false)
            setPlaceDeviceType(deviceType)
            setActiveTool('array')
            setActiveTab('drawings')
          }}
          onStartRelocateAnchor={handleStartRelocate}
          onPatchCircuit={cad.patchCircuit}
          onApplyOverrides={() => void handlePrimaryCtaClick()}
          onResetOverrides={handleDiscardOverrides}
          onUndo={cad.undo}
          onRedo={cad.redo}
          onPlaceAt={handlePlaceAt}
          onPlaceArray={handlePlaceArray}
          onMoveAt={handleMoveAt}
          onMoveDeviceTo={handleMoveDeviceTo}
          onCopyPickOrStamp={handleCopyPickOrStamp}
          onDuplicateDeviceOffset={handleDuplicateDeviceOffset}
          onEraseOrRestoreDevice={handleEraseOrRestoreDevice}
          onRestoreDevice={(id) => {
            cad.restoreDevice(id)
            setStatus({
              msg: isEl ? `Επαναφέρθηκε το ${id}.` : `Restored ${id}.`,
              tone: 'ok',
            })
          }}
          onBrushCircuitDevice={handleBrushCircuitDevice}
          onLinkSwitchDevice={handleLinkSwitchDevice}
          onNudgeSelected={handleNudgeSelected}
          onAlignSelected={handleAlignSelected}
          onBatchAssignCircuit={(cid) => {
            const ids = filterUnlockedIds(selectedDeviceIds)
            if (ids.length === 0) return
            cad.reassignDevicesCircuitBatch(ids, cid)
            setStatus({
              msg: isEl
                ? `Εκχωρήθηκαν ${ids.length} συσκευές στο κύκλωμα ${cid}.`
                : `Assigned ${ids.length} devices → circuit ${cid}.`,
              tone: 'ok',
            })
          }}
          onBatchDeleteSelected={() => {
            const ids = filterUnlockedIds(selectedDeviceIds)
            if (ids.length === 0) return
            const n = ids.length
            cad.deleteDevicesBatch(ids)
            setSelectedDeviceIds([])
            setSelection({ kind: 'none' })
            setStatus({
              msg: isEl ? `Διαγράφηκαν ${n} συσκευές (Ctrl+Z αναίρεση).` : `Deleted ${n} devices (Ctrl+Z to undo).`,
              tone: 'ok',
            })
          }}
          onRelocateAnchor={handleRelocateAnchor}
          onCursorMm={cursorEmitter.emit}
          onFilesSelected={(files) => void handleFilesSelected(files)}
          onClearFiles={handleClearFiles}
          onFloorRowChange={(idx, patch) => {
            setIsDirty(true)
            setStage((prev) => {
              if (prev.kind !== 'cad_ready' && prev.kind !== 'traced_cad_ready') return prev
              const floorRows = prev.floorRows.map((r, i) => (i === idx ? { ...r, ...patch } : r))
              return { ...prev, floorRows }
            })
          }}
          onLayerChoiceChange={(layerName, role) => {
            setIsDirty(true)
            setStage((prev) =>
              prev.kind === 'cad_ready'
                ? { ...prev, layerChoices: { ...prev.layerChoices, [layerName]: role } }
                : prev,
            )
          }}
          onVectorPickChange={(pageNo, patch) =>
            setStage((prev) =>
              prev.kind === 'pdf_vector_multipage'
                ? {
                    ...prev,
                    picks: prev.picks.map((p) => (p.pageNo === pageNo ? { ...p, ...patch } : p)),
                  }
                : prev,
            )
          }
          onOpenBlueprintReview={() => {
            if (stage.kind === 'pdf_vector_multipage') {
              const { floors, activePageNo } = buildFloorsFromAutoDetect(stage.preflight, {
                ocr_available: false,
                detected_floors: [],
                summary: '',
              })
              setStage({
                kind: 'pdf_scanned_review',
                file: stage.file,
                preflight: stage.preflight,
                floors,
                activePageNo,
                summary: '',
                ocrAvailable: stage.preflight.ocr_available,
              })
            } else if (stage.kind === 'traced_cad_ready' && stage.savedReview) {
              setStage({ kind: 'pdf_scanned_review', ...stage.savedReview })
            }
            setBlueprintModalOpen(true)
          }}
          onExtractVectorFloors={() => void handleExtractVectorFloors()}
          onRunAgentReconstruct={() => void handleRunAgentReconstruct()}
          onOpenAgentReview={() => setAgentModalOpen(true)}
          onDownloadCleanDxf={handleDownloadCleanDxf}
          onCopyArchitectEmail={() => void handleCopyArchitectEmail()}
          onSelectDemo={handleSelectDemo}
          onTriggerFilePicker={handleTriggerFilePicker}
          onDownloadZip={() => void handleDownloadZip()}
          onOpenHowToUse={() => setHowToUseOpen(true)}
          onOpenAuth={() => setAuthModalOpen(true)}
          onApiKeyChange={(apiKey) => setSession((s) => ({ ...s, apiKey }))}
          onLoadRevisionPreview={handleLoadRevisionPreview}
          onFormChange={updateFormField}
          onOpenFullscreen={(title, svg) => setFsModal({ title, svg })}
          onSearchKnowledge={handleSearchKnowledge}
          onAddCustomSubBoard={cad.addCustomSubBoard}
          onDeleteSubBoard={cad.deleteSubBoard}
          onAddCustomCircuit={cad.addCustomCircuit}
          onDeleteCircuit={cad.deleteCircuit}
          onRequestLazySheet={handleRequestLazySheet}
          onStatus={(msg, tone) => setStatus({ msg, tone })}
        />

        {showRightDock && (
          <aside
            className="wb-right-inspector"
            data-dock-tab={showLayersInDock ? 'layers' : 'inspector'}
            aria-label={
              showLayersInDock
                ? isEl
                  ? 'Πλαϊνό Πάνελ Επιπέδων CAD'
                  : 'CAD Layers Panel'
                : dict.inspectorTitle
            }
          >
            <div className="right-dock-hdr" role="tablist" aria-label={isEl ? 'Πλαϊνά Πάνελ CAD' : 'CAD Side Panels'}>
              {activeTab === 'drawings' && (
                <button
                  id="rightDockTab_layers"
                  type="button"
                  role="tab"
                  aria-selected={showLayersInDock}
                  className={`right-dock-tab ${showLayersInDock ? 'is-active' : ''}`}
                  onClick={() => setRightDockTab('layers')}
                >
                  <IconLayers size={12} />
                  <span>{isEl ? 'Επίπεδα' : 'Layers'}</span>
                  <span className="right-dock-cnt mono">{layerState.layers.length}</span>
                </button>
              )}
              <button
                id="rightDockTab_inspector"
                type="button"
                role="tab"
                aria-selected={showInspectorInDock}
                className={`right-dock-tab ${showInspectorInDock ? 'is-active' : ''}`}
                onClick={() => setRightDockTab('inspector')}
              >
                <IconInspector size={12} />
                <span>{dict.toggleInspector}</span>
              </button>
              <button
                id="btnCloseRightDock"
                type="button"
                className="right-dock-close"
                aria-label={isEl ? 'Κλείσιμο πλαϊνού πάνελ' : 'Close side panel'}
                title={isEl ? 'Απόκρυψη πλαϊνού πάνελ' : 'Collapse side panel'}
                onClick={() => setRightDockOpen(false)}
              >
                ✕
              </button>
            </div>

            {showLayersInDock ? (
              <div className="right-dock-layers-wrap">
                <CadLayersSidePanel
                  uiLang={config.uiLang}
                  layerState={layerState}
                  entityCounts={layerEntityCounts}
                  heatmapSheetActive={activeTab === 'drawings' && planSheet === 'heatmap'}
                  selectedDeviceLayerId={selectedDeviceLayerId}
                  onToggleHeatmap={handleToggleHeatmap}
                  onDispatchLayer={dispatchLayer}
                  onDeleteCustomLayer={handleDeleteCustomLayer}
                  onOpenLayerManager={() => setLayerManagerOpen(true)}
                  onResetLayers={() => dispatchLayer({ type: 'RESET_ALL' })}
                />
              </div>
            ) : (
              <div className="right-dock-insp-wrap">
                <PropertyInspector
                  dict={dict}
                  uiLang={config.uiLang}
                  data={result}
                  hasUploadedFile={hasUploadedFile}
                  uploadedFileName={uploadedShortName}
                  isSolving={isSolving}
                  primaryButtonText={primaryButtonText}
                  primaryDisabled={primaryAction.disabled}
                  session={session}
                  selection={selection}
                  overrides={cad.overrides}
                  layerState={layerState}
                  pendingEditsCount={unappliedPendingCount}
                  focusedRoomId={focusedRoomId}
                  reviewedRoomIds={reviewedRoomIds}
                  onFocusRoom={handleFocusRoom}
                  onToggleRoomReviewed={handleToggleRoomReviewed}
                  onSelect={handleSelectEntity}
                  onSetRoomType={cad.setRoomType}
                  onSetRoomCeiling={cad.setRoomCeiling}
                  onSetRoomLabel={cad.setRoomLabel}
                  onPatchCircuit={cad.patchCircuit}
                  onPatchBoard={cad.patchBoard}
                  onResetBoard={cad.resetBoard}
                  onReorderBoardCircuits={cad.reorderBoardCircuits}
                  onDeleteSubBoard={cad.deleteSubBoard}
                  onAddCustomCircuit={cad.addCustomCircuit}
                  onRelocateBoard={handleStartRelocateBoard}
                  onOpenBoardSld={(boardId) => {
                    setSelectedSldBoard(boardId)
                    setActiveTab('sld')
                  }}
                  onDeleteCircuit={cad.deleteCircuit}
                  onReassignDeviceCircuit={cad.reassignDeviceCircuit}
                  onSetDeviceLabel={cad.setDeviceLabel}
                  onSetDeviceLayer={cad.setDeviceLayer}
                  onIsolateLayer={(layerId) =>
                    dispatchLayer({ type: 'ISOLATE_LAYER', layerId, mode: 'fade' })
                  }
                  onSetDeviceRotation={handleSetDeviceRotation}
                  onSetSwitchGroup={cad.setSwitchGroup}
                  onStartMoveDevice={(devId) => {
                    const lockedLayer = getDeviceLockedLayer(devId)
                    if (lockedLayer) {
                      handleBlockedLockedLayer(
                        lockedLayer.code,
                        isEl ? lockedLayer.labelEl : lockedLayer.labelEn,
                      )
                      return
                    }
                    setRelocateMode(false)
                    setSelection({ kind: 'device', deviceId: devId })
                    setActiveTool('move')
                    setStatus({
                      msg: isEl
                        ? `Κάντε κλικ στην κάτοψη για μετακίνηση της συσκευής ${devId} (Esc για ακύρωση).`
                        : `Click anywhere on the Floorplan to relocate device ${devId} (Esc to cancel).`,
                      tone: '',
                    })
                  }}
                  onDeleteDevice={(devId) => {
                    const lockedLayer = getDeviceLockedLayer(devId)
                    if (lockedLayer) {
                      handleBlockedLockedLayer(
                        lockedLayer.code,
                        isEl ? lockedLayer.labelEl : lockedLayer.labelEn,
                      )
                      return
                    }
                    cad.deleteDevice(devId)
                    setStatus({
                      msg: isEl
                        ? `Διαγράφηκε το ${devId} — ${autoSyncEnabled ? 'αυτόματη ενημέρωση σχεδίου…' : `πατήστε «${dict.applyOverrides}» (ή Αναίρεση).`}`
                        : `Deleted ${devId} — ${autoSyncEnabled ? 'updating plan automatically…' : 'click Apply & Recalculate (or Undo).'}`,
                      tone: 'ok',
                    })
                  }}
                  onApplyOverrides={() => void handlePrimaryCtaClick()}
                  onNavigateToSetup={() => setActiveTab('setup')}
                  onJumpToDrawings={() => setActiveTab('drawings')}
                  onJumpToSld={() => setActiveTab('sld')}
                  onSearchKnowledge={handleSearchKnowledge}
                  onQuickAddSymbol={() => {
                    setActiveTab('drawings')
                    setCadDrawer('cad')
                    setRelocateMode(false)
                    setActiveTool('place')
                  }}
                  onQuickViewHeatmap={() => {
                    setActiveTab('drawings')
                    handlePlanSheetChange('heatmap')
                  }}
                  onQuickMeasureRuler={() => {
                    setActiveTab('drawings')
                    setRelocateMode(false)
                    setActiveTool('measure')
                  }}
                  onQuickViewExport={() => setActiveTab('export')}
                />
              </div>
            )}
          </aside>
        )}
      </div>

      <footer className="wb-statusbar">
        <div
          id="statusLine"
          role="status"
          aria-live="polite"
          aria-atomic="true"
          className={`status-line ${status.tone}`}
          data-solve-seq={solveSeq}
        >
          {status.msg || `v${config.version} · ${dict.metaStandard}`}
        </div>
        <div className="sb-right">
          <button
            type="button"
            id="btnAidAutoSync"
            className={`sb-aid-btn${autoSyncEnabled ? ' is-auto-on' : ''}`}
            aria-pressed={autoSyncEnabled}
            title={
              isEl
                ? 'Αυτόματη ενημέρωση σχεδίου & BOQ σε κάθε αλλαγή (χωρίς πάτημα Εφαρμογή)'
                : 'Auto-apply all CAD device & circuit edits automatically (no Apply button needed)'
            }
            onClick={() => setAutoSyncEnabled((v) => !v)}
          >
            {autoSyncEnabled && (isSolving || hasUnappliedOverrides) ? (
              <span className="sb-sync-dot" aria-hidden="true" />
            ) : (
              <IconAutoSync size={11} />
            )}
            <span>{isEl ? 'ΑΥΤ.' : 'AUTO'}</span>
          </button>
          {activeTab === 'drawings' && (
            <div
              className="sb-aids-group"
              role="group"
              aria-label={isEl ? 'Βοηθήματα σχεδίασης CAD' : 'CAD precision drafting aids'}
            >
              <button
                type="button"
                id="btnAidGrid"
                className={`sb-aid-btn${draftingAids.gridVisible ? ' is-on' : ''}`}
                aria-pressed={draftingAids.gridVisible}
                title={isEl ? 'Εμφάνιση μετρικού πλέγματος (F7)' : 'Toggle metric grid overlay (F7)'}
                onClick={() => handleToggleDraftingAid('gridVisible')}
              >
                <IconGridDots size={11} />
                <span>GRID</span>
              </button>
              <button
                type="button"
                id="btnAidSnap"
                className={`sb-aid-btn${draftingAids.snapEnabled ? ' is-on' : ''}`}
                aria-pressed={draftingAids.snapEnabled}
                title={isEl ? 'Έλξη σε πλέγμα (F9)' : 'Toggle grid snap (F9)'}
                onClick={() => handleToggleDraftingAid('snapEnabled')}
              >
                <span>SNAP</span>
              </button>
              <button
                type="button"
                id="btnAidGridStep"
                className="sb-aid-btn is-step"
                title={
                  isEl
                    ? 'Αλλαγή βήματος πλέγματος (50 / 100 / 250 / 500 mm)'
                    : 'Cycle grid snap step (50 / 100 / 250 / 500 mm)'
                }
                onClick={handleCycleGridStep}
              >
                {draftingAids.gridStepMm}mm
              </button>
              <button
                type="button"
                id="btnAidOrtho"
                className={`sb-aid-btn${draftingAids.orthoEnabled ? ' is-on' : ''}`}
                aria-pressed={draftingAids.orthoEnabled}
                title={isEl ? 'Ορθογώνιο κλείδωμα 0°/90° (F8 ή Shift)' : 'Toggle 0°/90° Ortho lock (F8 or hold Shift)'}
                onClick={() => handleToggleDraftingAid('orthoEnabled')}
              >
                <IconOrthoAngle size={11} />
                <span>ORTHO</span>
              </button>
              <button
                type="button"
                id="btnAidOsnap"
                className={`sb-aid-btn${draftingAids.osnapEnabled ? ' is-on' : ''}`}
                aria-pressed={draftingAids.osnapEnabled}
                title={
                  isEl
                    ? 'OSNAP: άκρα, μέσα & ακμές τοίχων + ευθυγράμμιση συσκευών (F3)'
                    : 'Toggle OSNAP: wall endpoints, midpoints, edges & device alignment (F3)'
                }
                onClick={() => handleToggleDraftingAid('osnapEnabled')}
              >
                <IconSnapMagnet size={11} />
                <span>OSNAP</span>
              </button>
              <button
                type="button"
                id="btnAidCrosshair"
                className={`sb-aid-btn${draftingAids.crosshairEnabled ? ' is-on' : ''}`}
                aria-pressed={draftingAids.crosshairEnabled}
                title={isEl ? 'Νηματόσταυρος πλήρους οθόνης' : 'Toggle full-viewport CAD crosshair'}
                onClick={() => handleToggleDraftingAid('crosshairEnabled')}
              >
                <IconCrosshair size={11} />
                <span>XHAIR</span>
              </button>
            </div>
          )}
          <CursorCoordsReadout emitter={cursorEmitter} />
          <span className="sb-pill">
            {isEl ? 'Εργαλείο:' : 'Tool:'}{' '}
            {relocateMode
              ? isEl
                ? `ΜΕΤΑΚΙΝΗΣΗ (${formatAnchorShort(anchorTarget, true)})`
                : `RELOCATE ${anchorTarget.toUpperCase()}`
              : formatCadTool(activeTool, isEl)}
          </span>
          {unappliedPendingCount > 0 ? (
            <span className="sb-pill sb-warn">
              {unappliedPendingCount} {isEl ? 'εκκρ.' : 'pending'}
            </span>
          ) : cad.pendingCount > 0 ? (
            <span className="sb-pill">
              ✓ {cad.pendingCount} {isEl ? 'εφαρμ.' : 'applied'}
            </span>
          ) : null}
        </div>
      </footer>

      {stage.kind === 'pdf_scanned_review' && blueprintModalOpen && (
        <Suspense fallback={null}>
          <BlueprintReviewModal
            open={blueprintModalOpen}
            dict={dict}
            uiLang={config.uiLang}
            file={stage.file}
            preflight={stage.preflight}
            floors={stage.floors}
            activePageNo={stage.activePageNo}
            session={session}
            ocrAvailable={stage.ocrAvailable}
            overallCoveragePct={stage.overallCoveragePct}
            crossCheckStatus={stage.crossCheckStatus}
            detectedFeatures={stage.detectedFeatures}
            onClose={() => setBlueprintModalOpen(false)}
            onSelectPage={(pageNo) =>
              setStage((prev) =>
                prev.kind === 'pdf_scanned_review' ? { ...prev, activePageNo: pageNo } : prev,
              )
            }
            onUpdateFloor={(pageNo, updater: (fl: TracedFloorState) => TracedFloorState) =>
              setStage((prev) => {
                if (prev.kind !== 'pdf_scanned_review') return prev
                const cur = prev.floors[pageNo]
                if (!cur) return prev
                return { ...prev, floors: { ...prev.floors, [pageNo]: updater(cur) } }
              })
            }
            onExportAndSolve={handleExportBlueprint}
          />
        </Suspense>
      )}

      {stage.kind === 'agent_review' && agentModalOpen && (
        <Suspense fallback={null}>
          <AgentOverlayReviewModal
            open={agentModalOpen}
            uiLang={config.uiLang}
            result={stage.result}
            activeFloor={stage.activeFloor}
            viewMode={stage.viewMode}
            isPatching={isAgentPatching}
            isSolving={isSolving}
            onSelectFloor={(floor) =>
              setStage((prev) => (prev.kind === 'agent_review' ? { ...prev, activeFloor: floor } : prev))
            }
            onSelectViewMode={(viewMode) =>
              setStage((prev) => (prev.kind === 'agent_review' ? { ...prev, viewMode } : prev))
            }
            onApplyPatch={handleApplyAgentPatch}
            onDownloadCleanDxf={handleDownloadCleanDxf}
            onApproveAndSolve={() => void runCurrentTargetWithOverrides()}
            onClose={() => setAgentModalOpen(false)}
          />
        </Suspense>
      )}

      {howToUseOpen && (
        <Suspense fallback={null}>
          <HowItWorksModal
            open={howToUseOpen}
            config={config}
            dict={dict}
            onClose={() => setHowToUseOpen(false)}
            onStartUpload={() => setActiveTab('setup')}
            onStartEditing={() => setActiveTab('drawings')}
          />
        </Suspense>
      )}

      {authModalOpen && (
        <Suspense fallback={null}>
          <AuthModal
            key={initialResetToken || 'auth'}
            open={authModalOpen}
            uiLang={config.uiLang}
            inviteRequired={config.inviteCodeRequired}
            emailConfigured={Boolean(config.emailConfigured)}
            initialResetToken={initialResetToken}
            onClose={() => {
              setAuthModalOpen(false)
              setInitialResetToken('')
            }}
            onAuthenticated={(token, user) => {
              safeStorageSet('cyelec_jwt', token)
              setSession((s) => ({
                ...s,
                token,
                tenantId: user.tenant_id || s.tenantId,
                user,
              }))
            }}
          />
        </Suspense>
      )}

      {layerManagerOpen && (
        <Suspense fallback={null}>
          <LayerManagerModal
            open={layerManagerOpen}
            uiLang={config.uiLang}
            layerState={layerState}
            entityCounts={layerEntityCounts}
            onDispatchLayer={dispatchLayer}
            onDeleteCustomLayer={handleDeleteCustomLayer}
            onClose={() => setLayerManagerOpen(false)}
          />
        </Suspense>
      )}

      {Boolean(fsModal.svg) &&
        (preloadedFullscreenSvgModal ? (
          (() => {
            const FsModal = preloadedFullscreenSvgModal
            return (
              <FsModal
                title={fsModal.title}
                svgMarkup={fsModal.svg}
                uiLang={config.uiLang}
                layerState={layerState}
                deviceLayerOverrides={cad.overrides.deviceLayerOverrides}
                onClose={() => setFsModal({ title: '', svg: null })}
              />
            )
          })()
        ) : (
          <Suspense fallback={null}>
            <FullscreenSvgModal
              title={fsModal.title}
              svgMarkup={fsModal.svg}
              uiLang={config.uiLang}
              layerState={layerState}
              deviceLayerOverrides={cad.overrides.deviceLayerOverrides}
              onClose={() => setFsModal({ title: '', svg: null })}
            />
          </Suspense>
        ))}
    </div>
  )
}

export default App
