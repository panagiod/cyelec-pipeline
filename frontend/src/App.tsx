import { useCallback, useEffect, useRef, useState } from 'react'
import {
  ApiError,
  authMeApi,
  buildOverridesPayload,
  combineFilesToPdfApi,
  downloadBundleApi,
  exportTracedDxfApi,
  extractVectorPdfFloorsApi,
  inspectDxfLayersApi,
  pdfAutoDetectApi,
  pdfPreflightApi,
  releaseStagedUploadApi,
  solveBenchmarkApi,
  solveBuildingPreviewApi,
  solveCadFilesApi,
} from './api/client'
import { AppNavSidebar } from './components/AppNavSidebar'
import { AuthModal } from './components/AuthModal'
import { BlueprintReviewModal } from './components/BlueprintReviewModal'
import { FullscreenSvgModal } from './components/FullscreenSvgModal'
import { Header, type WorkflowStage } from './components/Header'
import { HowItWorksModal } from './components/HowItWorksModal'
import { PropertyInspector } from './components/PropertyInspector'
import { ResultsWorkspace } from './components/ResultsWorkspace'
import { TopMenuBar } from './components/TopMenuBar'
import { getDict } from './i18n'
import {
  formatAnchorShort,
  formatCadTool,
  formatDeviceType,
  formatProjectTitle,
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
import { safeStorageGet, safeStorageRemove, safeStorageSet } from './utils/sanitize'
import type {
  AnchorTarget,
  AuthSession,
  BenchmarkId,
  BlueprintCrossCheckSnapshot,
  CadDrawerMode,
  CadLayerKey,
  CadOverridesState,
  CadSelection,
  CadTool,
  CyElecBootstrapConfig,
  EngineeringFormState,
  ExportedFloorDxf,
  FloorRowSpec,
  PlanSheet,
  SolvePreviewEnvelope,
  TracedFloorState,
  VectorPagePick,
  WorkbenchTabId,
} from './types/cyelec'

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
  URL.revokeObjectURL(url)
}

export function App({ initialConfig }: { initialConfig?: CyElecBootstrapConfig }) {
  const [config] = useState<CyElecBootstrapConfig>(() => initialConfig ?? defaultConfig())
  const dict = getDict(config.uiLang)
  const isEl = config.uiLang === 'el'

  const [benchmark, setBenchmark] = useState<BenchmarkId>('apartment_3bed')
  const [stage, setStage] = useState<InputStage>({ kind: 'benchmark', template: 'apartment_3bed' })
  const [form, setForm] = useState<EngineeringFormState>(() => defaultForm(config.uiLang))
  const [isDirty, setIsDirty] = useState<boolean>(false)

  // CyElec Studio v4 Navigation & CAD State
  const [activeTab, setActiveTab] = useState<WorkbenchTabId>('drawings')
  const [planSheet, setPlanSheet] = useState<PlanSheet>('combined')
  const [activeFloor, setActiveFloor] = useState<string>('ALL')
  const [navCollapsed, setNavCollapsed] = useState<boolean>(false)
  const [cadDrawer, setCadDrawer] = useState<CadDrawerMode>('none')
  const [showInspector, setShowInspector] = useState<boolean>(false)
  const [selection, setSelection] = useState<CadSelection>({ kind: 'none' })
  const [activeTool, setActiveTool] = useState<CadTool>('select')
  const [placeDeviceType, setPlaceDeviceType] = useState<string>('socket_twin')
  const [anchorTarget, setAnchorTarget] = useState<AnchorTarget>('db')
  const [relocateMode, setRelocateMode] = useState<boolean>(false)
  const [hiddenLayers, setHiddenLayers] = useState<Partial<Record<CadLayerKey, boolean>>>({})
  const [cursorMm, setCursorMm] = useState<{ xMm: number; yMm: number } | null>(null)
  const [kbQuery, setKbQuery] = useState<string>('')
  const [howToUseOpen, setHowToUseOpen] = useState<boolean>(false)

  const cad = useCadOverrides()
  const [appliedOverridesKey, setAppliedOverridesKey] = useState<string>(() =>
    JSON.stringify(EMPTY_CAD_OVERRIDES),
  )

  const [result, setResult] = useState<SolvePreviewEnvelope | null>(null)
  const [hasSolvedUpload, setHasSolvedUpload] = useState<boolean>(false)
  const [status, setStatus] = useState<{ msg: string; tone: '' | 'ok' | 'err' }>({
    msg: '',
    tone: '',
  })
  const [isSolving, setIsSolving] = useState<boolean>(false)
  const [isDownloading, setIsDownloading] = useState<boolean>(false)
  const [blueprintModalOpen, setBlueprintModalOpen] = useState<boolean>(false)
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
  const uploadSeqRef = useRef<number>(0)
  const customDevCounterRef = useRef<number>(1)
  const autoEnabledPoolRef = useRef<boolean>(false)
  const initialSolveStartedRef = useRef<boolean>(false)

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
      const validFloors = flrs.filter((f) => Boolean(sheets[f]))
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
    setAppliedOverridesKey(JSON.stringify(EMPTY_CAD_OVERRIDES))
    setSelection({ kind: 'none' })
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
      initAbortRef.current?.abort()
      solveAbortRef.current?.abort()
      const ac = new AbortController()
      solveAbortRef.current = ac

      setIsSolving(true)
      setStatus({ msg: dict.solvingBtn, tone: '' })
      const activeForm = overrideForm ?? form
      const activeCad = overrideCad ?? cad.overrides
      const payload = buildOverridesPayload(activeForm, activeCad)
      try {
        const res =
          target.kind === 'benchmark'
            ? await solveBenchmarkApi(target.template, payload, session, ac.signal)
            : target.kind === 'building'
              ? await solveBuildingPreviewApi(target.building, payload, session, ac.signal)
              : await solveCadFilesApi(
                  target.files,
                  target.floorRows,
                  target.layerChoices,
                  payload,
                  session,
                  ac.signal,
                )
        if (ac.signal.aborted) return
        setResult(res.data)
        syncFloorSelectionForEnvelope(
          res.data,
          Boolean(opts?.resetFloorToPrimary || opts?.navigateToDrawingsOnSuccess),
        )
        setHasSolvedUpload(target.kind === 'cad' || target.kind === 'building')
        setIsDirty(false)
        setAppliedOverridesKey(JSON.stringify(activeCad))
        if (opts?.navigateToDrawingsOnSuccess) {
          setActiveTab('drawings')
        }
        const sha = res.data.result.design.provenance.input_sha256.slice(0, 12)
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
        if (!ac.signal.aborted) setIsSolving(false)
      }
    },
    [form, cad.overrides, session, dict, syncFloorSelectionForEnvelope],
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

  // Initial auto-solve of default benchmark on first mount (or immediately after auth-gated sign-in)
  useEffect(() => {
    if (initialSolveStartedRef.current) return
    if (config.authRequired && !session.token) return
    initialSolveStartedRef.current = true
    const ac = new AbortController()
    initAbortRef.current = ac
    const payload = buildOverridesPayload(defaultForm(config.uiLang), EMPTY_CAD_OVERRIDES)
    solveBenchmarkApi('apartment_3bed', payload, session, ac.signal)
      .then((res) => {
        if (ac.signal.aborted) return
        setResult(res.data)
        syncFloorSelectionForEnvelope(res.data, true)
        setHasSolvedUpload(false)
        const sha = res.data.result.design.provenance.input_sha256.slice(0, 12)
        setStatus({
          msg: `${dict.solvedCleanly} ${dict.solvedIn} ${res.processTimeMs} ms (SHA-256: ${sha}).`,
          tone: 'ok',
        })
      })
      .catch((err) => {
        if (err instanceof DOMException && err.name === 'AbortError') return
        initialSolveStartedRef.current = false
        setStatus({
          msg: `${dict.solveFailed}: ${err instanceof Error ? err.message : String(err)}`,
          tone: 'err',
        })
      })
    return () => ac.abort()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [config.authRequired, session.token])

  // Keyboard shortcuts: Escape cancels active CAD mode / closes modals, Ctrl+Z/Y undo/redo, V/H/A/M/R tools
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setFsModal({ title: '', svg: null })
        setBlueprintModalOpen(false)
        setAuthModalOpen(false)
        setHowToUseOpen(false)
        setRelocateMode(false)
        setActiveTool('select')
        return
      }
      const tag = (e.target as HTMLElement | null)?.tagName
      const isTyping = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT'
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') {
        if (!isTyping) {
          e.preventDefault()
          if (e.shiftKey) cad.redo()
          else cad.undo()
        }
        return
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'y') {
        if (!isTyping) {
          e.preventDefault()
          cad.redo()
        }
        return
      }
      if (!isTyping && !e.ctrlKey && !e.metaKey && !e.altKey && activeTab === 'drawings') {
        const k = e.key.toLowerCase()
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
        } else if (k === 'm') {
          setRelocateMode(false)
          setActiveTool('move')
        } else if (k === 'r') {
          setRelocateMode(false)
          setActiveTool('measure')
        }
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [activeTab, cad])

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
      const payload = buildOverridesPayload(form, cad.overrides)
      const target: Parameters<typeof downloadBundleApi>[0] =
        stage.kind === 'benchmark'
          ? { kind: 'benchmark', template: benchmark }
          : stage.kind === 'saved_revision'
            ? { kind: 'building', building: stage.building }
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

  const hasUnappliedOverrides = JSON.stringify(cad.overrides) !== appliedOverridesKey
  const unappliedPendingCount = hasUnappliedOverrides ? Math.max(1, cad.pendingCount) : 0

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
    cad.setAnchor(anchor, [xMm, yMm])
    const nextCad: CadOverridesState = {
      ...cad.overrides,
      anchorOverrides: { ...cad.overrides.anchorOverrides, [anchor]: [xMm, yMm] },
    }
    void runCurrentTargetWithOverrides(nextCad)
  }

  const handleStartRelocate = (anchor: AnchorTarget) => {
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

  const handlePlaceAt = (xMm: number, yMm: number, roomId: string) => {
    const seq = customDevCounterRef.current++
    const deviceId = `CUST_${placeDeviceType.toUpperCase().slice(0, 6)}_${seq}`
    cad.addCustomDevice({
      device_id: deviceId,
      room_id: roomId,
      floor: activeFloor !== 'ALL' ? activeFloor : undefined,
      device_type: placeDeviceType,
      x_mm: xMm,
      y_mm: yMm,
    })
    setSelection({ kind: 'device', deviceId })
    setShowInspector(true)
    setStatus({
      msg: isEl
        ? `Τοποθετήθηκε ${formatDeviceType(placeDeviceType, true)} στη θέση (${xMm}, ${yMm} mm) — πατήστε «${dict.applyOverrides}» για δρομολόγηση & ενημέρωση BOQ.`
        : `Placed ${placeDeviceType.replace(/_/g, ' ')} at (${xMm}, ${yMm} mm) — click Apply & Re-Solve to route & update BOQ.`,
      tone: 'ok',
    })
  }

  const handleMoveAt = (xMm: number, yMm: number) => {
    if (selection.kind !== 'device') {
      setStatus({
        msg: isEl
          ? 'Επιλέξτε πρώτα μια συσκευή και κατόπιν κάντε κλικ στη νέα θέση στην κάτοψη.'
          : 'Select a device first, then click on the Floorplan to move it.',
        tone: '',
      })
      return
    }
    cad.moveDevice(selection.deviceId, [xMm, yMm])
    setActiveTool('select')
    setStatus({
      msg: isEl
        ? `Μετακινήθηκε το ${selection.deviceId} στη θέση (${xMm}, ${yMm} mm) — πατήστε «${dict.applyOverrides}» για επαναδρομολόγηση σωληνώσεων.`
        : `Moved ${selection.deviceId} to (${xMm}, ${yMm} mm) — click Apply & Re-Solve to re-route conduits.`,
      tone: 'ok',
    })
  }

  const handleSelectStage = (st: WorkflowStage) => {
    if (st === 1) {
      setActiveTab('setup')
    } else if (st === 2) {
      setActiveTab('drawings')
    } else if (st === 3) {
      setActiveTab('circuits')
    } else {
      setActiveTab('boq')
    }
  }

  const handleNavigate = (tab: WorkbenchTabId, drawer?: CadDrawerMode) => {
    setActiveTab(tab)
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
    setActiveTool('select')
  }

  const handleSelectEntity = (sel: CadSelection) => {
    setSelection(sel)
    if (sel.kind !== 'none') setShowInspector(true)
    if (result?.floor_sheets && activeFloor !== 'ALL') {
      const rooms = result.result.design.building.rooms
      const subBoards = result.result.design.building.sub_boards ?? []
      let targetFloor: string | undefined
      if (sel.kind === 'room') {
        targetFloor = rooms.find((r) => r.id === sel.roomId)?.floor
      } else if (sel.kind === 'device') {
        const dev = result.result.spatial.devices.find((d) => d.device_id === sel.deviceId)
        if (dev) {
          targetFloor = rooms.find((r) => r.id === dev.room_id)?.floor
        }
      } else if (sel.kind === 'board') {
        targetFloor = subBoards.find((sb) => sb.board_id === sel.boardId)?.floor
      }
      if (targetFloor && targetFloor !== activeFloor && result.floor_sheets[targetFloor]) {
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
      setHiddenLayers((prev) => ({ ...prev, heatmap: false }))
    }
  }

  const handleToggleLayer = (key: CadLayerKey) => {
    if (key === 'heatmap' && (activeTab !== 'drawings' || planSheet !== 'heatmap')) {
      setActiveTab('drawings')
      setPlanSheet('heatmap')
      setHiddenLayers((prev) => ({ ...prev, heatmap: false }))
      return
    }
    setHiddenLayers((prev) => ({ ...prev, [key]: !prev[key] }))
  }

  const design = result?.result.design
  const blockers = design?.review_flags.filter((f) => f.severity === 'blocker').length ?? 0
  const warnings = design?.review_flags.filter((f) => f.severity === 'warning').length ?? 0
  const roomCount = design?.building.rooms.length ?? 0
  const circuitCount = design?.circuits.length ?? 0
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
    stage.kind === 'pdf_vector_multipage' ||
    stage.kind === 'pdf_scanned_review' ||
    stage.kind === 'pdf_error'

  const shellGridClass = [
    'wb-cad-shell',
    navCollapsed ? 'no-left' : 'has-left',
    showInspector ? 'has-right' : 'no-right',
  ].join(' ')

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

  return (
    <div className="wb-app-frame">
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

      {/* Row 1: True Desktop-CAD Top Menu Bar */}
      <TopMenuBar
        config={config}
        dict={dict}
        session={session}
        activeProjectLabel={activeProjectLabel}
        hasUploadedFile={hasUploadedFile}
        canUndo={cad.canUndo}
        canRedo={cad.canRedo}
        pendingCount={unappliedPendingCount}
        isDownloading={isDownloading}
        downloadDisabled={downloadDisabled}
        onTriggerUpload={handleTriggerFilePicker}
        onSelectDemo={handleSelectDemo}
        onClearUpload={handleClearFiles}
        onNavigate={(tab) => setActiveTab(tab)}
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
          setRelocateMode(false)
          setActiveTool(tool)
        }}
        onStartRelocate={handleStartRelocate}
        onUndo={cad.undo}
        onRedo={cad.redo}
        onRecalculate={() => void handlePrimaryCtaClick()}
        onResetOverrides={clearOverrides}
        onDownloadZip={() => void handleDownloadZip()}
        onOpenHowToUse={() => setHowToUseOpen(true)}
        onOpenAuth={() => setAuthModalOpen(true)}
        onLogout={() => {
          safeStorageRemove('cyelec_jwt')
          setSession((s) => ({ ...s, token: null, tenantId: 'anonymous', user: null }))
        }}
      />

      {/* Row 2: Slim 4-Step Flow Breadcrumb & Primary Action Ribbon */}
      <Header
        uiLang={config.uiLang}
        dict={dict}
        activeStage={activeStage}
        hasUploadedFile={hasUploadedFile}
        hasSolvedUpload={hasSolvedUpload}
        canUndo={cad.canUndo}
        canRedo={cad.canRedo}
        primaryButtonText={primaryButtonText}
        primaryDisabled={primaryAction.disabled}
        pendingCount={unappliedPendingCount}
        isDownloading={isDownloading}
        downloadDisabled={downloadDisabled}
        showInspector={showInspector}
        onSelectStage={handleSelectStage}
        onUndo={cad.undo}
        onRedo={cad.redo}
        onPrimaryAction={() => void handlePrimaryCtaClick()}
        onDownloadZip={() => void handleDownloadZip()}
        onToggleInspector={() => setShowInspector((v) => !v)}
        onOpenHowToUse={() => setHowToUseOpen(true)}
      />

      {/* Main 3-Column Studio Shell: Grouped Navigation Menu + Spacious Active Page + Right Inspector */}
      <div className={shellGridClass}>
        <AppNavSidebar
          uiLang={config.uiLang}
          collapsed={navCollapsed}
          activeTab={activeTab}
          cadDrawer={cadDrawer}
          roomCount={roomCount}
          circuitCount={circuitCount}
          blockers={blockers}
          warnings={warnings}
          hasUploadedFile={hasUploadedFile}
          onNavigate={handleNavigate}
          onToggleCollapse={() => setNavCollapsed((v) => !v)}
        />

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
          solveError={status.tone === 'err' ? status.msg : null}
          primaryButtonText={primaryButtonText}
          primaryDisabled={primaryAction.disabled}
          session={session}
          stage={stage}
          benchmark={benchmark}
          activeStage={activeStage}
          activeTab={activeTab}
          cadDrawer={cadDrawer}
          kbQuery={kbQuery}
          onActiveTabChange={setActiveTab}
          onCadDrawerChange={setCadDrawer}
          planSheet={planSheet}
          onPlanSheetChange={handlePlanSheetChange}
          activeFloor={activeFloor}
          onActiveFloorChange={setActiveFloor}
          blueprintCrossCheck={blueprintCrossCheck}
          overrides={cad.overrides}
          pendingEditsCount={unappliedPendingCount}
          canUndo={cad.canUndo}
          canRedo={cad.canRedo}
          selection={selection}
          activeTool={activeTool}
          placeDeviceType={placeDeviceType}
          anchorTarget={anchorTarget}
          relocateMode={relocateMode}
          hiddenLayers={hiddenLayers}
          isDownloading={isDownloading}
          onSelect={handleSelectEntity}
          onToolChange={setActiveTool}
          onAnchorTargetChange={setAnchorTarget}
          onToggleRelocateMode={(next) =>
            setRelocateMode((cur) => (typeof next === 'boolean' ? next : !cur))
          }
          onCancelCadMode={handleCancelCadMode}
          onToggleLayer={handleToggleLayer}
          onResetLayers={() => setHiddenLayers({})}
          onSelectPlaceSymbol={(deviceType) => {
            setRelocateMode(false)
            setPlaceDeviceType(deviceType)
            setActiveTool('place')
            setActiveTab('drawings')
          }}
          onStartRelocateAnchor={handleStartRelocate}
          onPatchCircuit={cad.patchCircuit}
          onApplyOverrides={() => void handlePrimaryCtaClick()}
          onResetOverrides={clearOverrides}
          onUndo={cad.undo}
          onRedo={cad.redo}
          onPlaceAt={handlePlaceAt}
          onMoveAt={handleMoveAt}
          onRelocateAnchor={handleRelocateAnchor}
          onCursorMm={setCursorMm}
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
          onStatus={(msg, tone) => setStatus({ msg, tone })}
        />

        {showInspector && (
          <aside className="wb-right-inspector" aria-label={dict.inspectorTitle}>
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
              pendingEditsCount={unappliedPendingCount}
              onSelect={handleSelectEntity}
              onSetRoomType={cad.setRoomType}
              onSetRoomCeiling={cad.setRoomCeiling}
              onPatchCircuit={cad.patchCircuit}
              onDeleteCircuit={cad.deleteCircuit}
              onReassignDeviceCircuit={cad.reassignDeviceCircuit}
              onSetSwitchGroup={cad.setSwitchGroup}
              onStartMoveDevice={(devId) => {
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
                cad.deleteDevice(devId)
                setStatus({
                  msg: isEl
                    ? `Επισημάνθηκε το ${devId} προς διαγραφή — πατήστε «${dict.applyOverrides}» (ή Αναίρεση).`
                    : `Marked ${devId} for deletion — click Apply & Recalculate (or Undo).`,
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
          </aside>
        )}
      </div>

      <footer className="wb-statusbar">
        <div id="statusLine" className={`status-line ${status.tone}`}>
          {status.msg || `v${config.version} · ${dict.metaStandard}`}
        </div>
        <div className="sb-right">
          {cursorMm && (
            <span className="sb-pill mono" id="cursorCoordsReadout">
              X: {cursorMm.xMm} mm · Y: {cursorMm.yMm} mm
            </span>
          )}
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
          <span className="sb-meta mono">
            v{config.version} · {dict.metaStandard}
          </span>
        </div>
      </footer>

      {stage.kind === 'pdf_scanned_review' && (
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
      )}

      <HowItWorksModal
        open={howToUseOpen}
        config={config}
        dict={dict}
        onClose={() => setHowToUseOpen(false)}
        onStartUpload={() => setActiveTab('setup')}
        onStartEditing={() => setActiveTab('drawings')}
      />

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

      <FullscreenSvgModal
        title={fsModal.title}
        svgMarkup={fsModal.svg}
        uiLang={config.uiLang}
        onClose={() => setFsModal({ title: '', svg: null })}
      />
    </div>
  )
}

export default App
