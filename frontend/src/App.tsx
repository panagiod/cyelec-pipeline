import { useCallback, useEffect, useRef, useState } from 'react'
import {
  buildOverridesPayload,
  downloadBundleApi,
  exportTracedDxfApi,
  extractVectorPdfFloorsApi,
  inspectDxfLayersApi,
  pdfAutoDetectApi,
  pdfPreflightApi,
  releaseStagedUploadApi,
  solveBenchmarkApi,
  solveCadFilesApi,
} from './api/client'
import { AuthModal } from './components/AuthModal'
import { BlueprintReviewModal } from './components/BlueprintReviewModal'
import { EngineeringSidebar } from './components/EngineeringSidebar'
import { FullscreenSvgModal } from './components/FullscreenSvgModal'
import { Header } from './components/Header'
import { ResultsWorkspace } from './components/ResultsWorkspace'
import { UploadPanel } from './components/UploadPanel'
import { getDict } from './i18n'
import {
  buildFloorsFromAutoDetect,
  buildTraceExportPayload,
  getCalibratedFloorsWithRooms,
  resolvePrimaryAction,
  type InputStage,
} from './state/inputPipeline'
import type {
  AnchorOverrides,
  AnchorTarget,
  AuthSession,
  BenchmarkId,
  BlueprintCrossCheckSnapshot,
  CyElecBootstrapConfig,
  EngineeringFormState,
  ExportedFloorDxf,
  FloorRowSpec,
  SolvePreviewEnvelope,
  TracedFloorState,
  VectorPagePick,
} from './types/cyelec'

function defaultConfig(): CyElecBootstrapConfig {
  const fromWindow = window.__CYELEC_CONFIG__
  if (fromWindow) return fromWindow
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
    zeOhm: '',
    ambientC: '',
    reportLanguage: uiLang,
    pvKva: '0',
    supplyHeadroomPct: '0',
    applyCorridorCg: false,
    finalCircuitProtection: 'rcbo',
    hvacMode: 'split_ac',
    vrvOutdoorKw: '5.5',
    evChargerKw: '0',
    batteryStorageKwh: '0',
    includeEpsBackup: false,
    includePool: false,
    includeKnx: false,
    includeElectricShutters: true,
    includeElv: true,
    includeSmokeDetectors: true,
    includeKitchenFcus: true,
    includeWaterPumps: true,
    includeGateMotor: false,
    includeSiteWorks: true,
    includeWallSconces: false,
    buildingHeightM: '6.5',
    plotWidthM: '22',
    plotLengthM: '26',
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

  const [benchmark, setBenchmark] = useState<BenchmarkId>('apartment_3bed')
  const [stage, setStage] = useState<InputStage>({ kind: 'benchmark', template: 'apartment_3bed' })
  const [form, setForm] = useState<EngineeringFormState>(() => defaultForm(config.uiLang))
  const [isDirty, setIsDirty] = useState<boolean>(false)
  const [phaseOverrides, setPhaseOverrides] = useState<Record<string, string>>({})
  const [cgOverrides, setCgOverrides] = useState<Record<string, number>>({})
  const [anchorOverrides, setAnchorOverrides] = useState<AnchorOverrides>({})
  const [result, setResult] = useState<SolvePreviewEnvelope | null>(null)
  const [status, setStatus] = useState<{ msg: string; tone: '' | 'ok' | 'err' }>({
    msg: '',
    tone: '',
  })
  const [isSolving, setIsSolving] = useState<boolean>(false)
  const [isDownloading, setIsDownloading] = useState<boolean>(false)
  const [blueprintModalOpen, setBlueprintModalOpen] = useState<boolean>(false)
  const [blueprintCrossCheck, setBlueprintCrossCheck] =
    useState<BlueprintCrossCheckSnapshot | null>(null)
  const [authModalOpen, setAuthModalOpen] = useState<boolean>(false)
  const [fsModal, setFsModal] = useState<{ title: string; svg: string | null }>({
    title: '',
    svg: null,
  })
  const [session, setSession] = useState<AuthSession>(() => ({
    token: window.localStorage.getItem('cyelec_jwt'),
    apiKey: '',
    tenantId: 'anonymous',
    user: null,
  }))

  const uploadAbortRef = useRef<AbortController | null>(null)
  const solveAbortRef = useRef<AbortController | null>(null)
  const uploadSeqRef = useRef<number>(0)

  const clearOverrides = useCallback(() => {
    setPhaseOverrides({})
    setCgOverrides({})
    setAnchorOverrides({})
  }, [])

  const runSolveForTarget = useCallback(
    async (
      target:
        | { kind: 'benchmark'; template: BenchmarkId }
        | { kind: 'cad'; files: File[]; floorRows: FloorRowSpec[]; layerChoices: Record<string, string> },
      overrideForm?: EngineeringFormState,
      overrideAnchors?: AnchorOverrides,
    ) => {
      solveAbortRef.current?.abort()
      const ac = new AbortController()
      solveAbortRef.current = ac

      setIsSolving(true)
      setStatus({ msg: dict.solvingBtn, tone: '' })
      const activeForm = overrideForm ?? form
      const activeAnchors = overrideAnchors ?? anchorOverrides
      const overrides = buildOverridesPayload(
        activeForm,
        phaseOverrides,
        cgOverrides,
        activeAnchors,
      )
      try {
        const res =
          target.kind === 'benchmark'
            ? await solveBenchmarkApi(target.template, overrides, session, ac.signal)
            : await solveCadFilesApi(
                target.files,
                target.floorRows,
                target.layerChoices,
                overrides,
                session,
                ac.signal,
              )
        if (ac.signal.aborted) return
        setResult(res.data)
        setIsDirty(false)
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
    [form, phaseOverrides, cgOverrides, anchorOverrides, session, dict],
  )

  // Initial auto-solve of default benchmark on first mount (unless auth gate blocks anonymous)
  useEffect(() => {
    if (!config.authRequired || session.token) {
      void runSolveForTarget({ kind: 'benchmark', template: 'apartment_3bed' })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Keyboard Escape handler for modals
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setFsModal({ title: '', svg: null })
        setBlueprintModalOpen(false)
        setAuthModalOpen(false)
      }
    }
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
          setStatus({ msg: preflight.recommended_action, tone: '' })
          return
        }

        // Scanned raster blueprint PDF (e.g. stamped Cyprus municipality drawings like Villa Avyana!)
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
          // Graceful fallback to manual calibration/trace if OCR times out or is unavailable
        }
        if (ac.signal.aborted || seq !== uploadSeqRef.current) return

        const { floors, activePageNo } = buildFloorsFromAutoDetect(preflight, autoRes)
        const features = autoRes.detected_features ?? []
        const poolDetected = features.includes('swimming_pool')
        if (poolDetected) {
          setForm((prev) => (prev.includePool ? prev : { ...prev, includePool: true }))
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
        // Automatically surface Blueprint Review so the engineer immediately sees detected floors/rooms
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
      clearOverrides()
      setBlueprintCrossCheck(null)
      if (files.length === 0) return

      const first = files[0]
      if (files.length === 1 && first.name.toLowerCase().endsWith('.pdf')) {
        await inspectUploadedPdf(first)
        return
      }

      uploadAbortRef.current?.abort()
      const ac = new AbortController()
      uploadAbortRef.current = ac

      const floorRows: FloorRowSpec[] = files.map((fl, i) => ({
        filename: fl.name,
        floor: i === 0 ? 'GF' : `${i}F`,
        submainM: i === 0 ? 8 : 8 + i * 6,
      }))
      setStage({ kind: 'cad_ready', files, layers: [], layerChoices: {}, floorRows })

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
    [clearOverrides, inspectUploadedPdf, session],
  )

  const handleClearFiles = useCallback(() => {
    uploadAbortRef.current?.abort()
    uploadSeqRef.current += 1
    if ('file' in stage) {
      releaseStagedUploadApi(stage.file, session)
    } else if (stage.kind === 'cad_ready' && stage.files.length === 1) {
      releaseStagedUploadApi(stage.files[0], session)
    }
    setBlueprintModalOpen(false)
    setBlueprintCrossCheck(null)
    clearOverrides()
    setStage({ kind: 'benchmark', template: benchmark })
    void runSolveForTarget({ kind: 'benchmark', template: benchmark })
  }, [benchmark, clearOverrides, runSolveForTarget, session, stage])

  const loadExportedFloorsAndSolve = useCallback(
    async (floorsList: ExportedFloorDxf[], sourcePdfName: string, autoSolve: boolean) => {
      if (floorsList.length === 0) return
      if (!autoSolve) {
        for (const fl of floorsList) {
          triggerFileDownload(new Blob([fl.dxf_text], { type: 'application/dxf' }), fl.filename)
        }
        setStatus({ msg: `Downloaded ${floorsList.length} traced CAD .DXF file(s).`, tone: 'ok' })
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
      setStage({ kind: 'traced_cad_ready', files, floorRows, sourcePdfName, roomCount })
      await runSolveForTarget({ kind: 'cad', files, floorRows, layerChoices: {} })
    },
    [runSolveForTarget],
  )

  const handleExportBlueprint = useCallback(
    async (autoSolve: boolean) => {
      if (stage.kind !== 'pdf_scanned_review') return
      const payload = buildTraceExportPayload(stage.file.name, stage.floors)
      if (!payload) {
        setStatus({ msg: dict.bpNeedRoom, tone: 'err' })
        return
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
      const floorsList = await exportTracedDxfApi(payload, session)
      await loadExportedFloorsAndSolve(floorsList, stage.file.name, autoSolve)
    },
    [stage, session, dict.bpNeedRoom, loadExportedFloorsAndSolve],
  )

  const handleExtractVectorFloors = useCallback(async () => {
    if (stage.kind !== 'pdf_vector_multipage') return
    const specs = stage.picks
      .filter((p) => p.selected)
      .map((p) => ({ page_no: p.pageNo, floor: p.floor, submain_m: p.submainM }))
    if (specs.length === 0) return
    setIsSolving(true)
    setStatus({ msg: 'Extracting vector PDF floor plans into layered CAD .DXF...', tone: '' })
    try {
      const floorsList = await extractVectorPdfFloorsApi(stage.file, specs, session)
      await loadExportedFloorsAndSolve(floorsList, stage.file.name, true)
    } catch (err) {
      setStatus({
        msg: err instanceof Error ? err.message : 'Vector PDF floor extraction failed',
        tone: 'err',
      })
      setIsSolving(false)
    }
  }, [stage, session, loadExportedFloorsAndSolve])

  const primaryAction = resolvePrimaryAction(stage, isSolving)

  const handlePrimaryCtaClick = async () => {
    switch (primaryAction.action) {
      case 'busy_wait':
        return
      case 'solve_benchmark':
        await runSolveForTarget({ kind: 'benchmark', template: benchmark })
        return
      case 'solve_cad':
        if (stage.kind === 'cad_ready' || stage.kind === 'traced_cad_ready') {
          await runSolveForTarget({
            kind: 'cad',
            files: stage.files,
            floorRows: stage.floorRows,
            layerChoices: stage.kind === 'cad_ready' ? stage.layerChoices : {},
          })
        }
        return
      case 'solve_vector_pdf':
        if (stage.kind === 'pdf_vector_single') {
          await runSolveForTarget({
            kind: 'cad',
            files: [stage.file],
            floorRows: [{ filename: stage.file.name, floor: 'GF', submainM: 10 }],
            layerChoices: {},
          })
        }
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
        if (stage.kind === 'pdf_error') {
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
      const overrides = buildOverridesPayload(form, phaseOverrides, cgOverrides, anchorOverrides)
      const target: Parameters<typeof downloadBundleApi>[0] =
        stage.kind === 'benchmark'
          ? { kind: 'benchmark', template: benchmark }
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
      const blob = await downloadBundleApi(target, overrides, session)
      triggerFileDownload(blob, 'cyelec_eac_submission_pack.zip')
      setStatus({ msg: 'Downloaded full EAC submission ZIP pack.', tone: 'ok' })
    } catch (err) {
      setStatus({
        msg: err instanceof Error ? err.message : 'ZIP download failed',
        tone: 'err',
      })
    } finally {
      setIsDownloading(false)
    }
  }

  const primaryButtonText = (() => {
    if (isSolving) return dict.solvingBtn
    const base = dict[primaryAction.labelKey]
    const withRooms = primaryAction.roomCount ? `${base} (${primaryAction.roomCount})` : base
    return isDirty && !primaryAction.disabled ? `${withRooms} ●` : withRooms
  })()

  const pendingEditsCount =
    Object.keys(phaseOverrides).length +
    Object.keys(cgOverrides).length +
    Object.keys(anchorOverrides).length

  const updateFormField = <K extends keyof EngineeringFormState>(
    key: K,
    value: EngineeringFormState[K],
  ) => {
    setForm((f) => ({ ...f, [key]: value }))
    setIsDirty(true)
  }

  const handleRelocateAnchor = (anchor: AnchorTarget, xMm: number, yMm: number) => {
    const nextAnchors: AnchorOverrides = { ...anchorOverrides, [anchor]: [xMm, yMm] }
    setAnchorOverrides(nextAnchors)
    if (stage.kind === 'benchmark') {
      void runSolveForTarget({ kind: 'benchmark', template: benchmark }, form, nextAnchors)
    } else if (stage.kind === 'cad_ready' || stage.kind === 'traced_cad_ready') {
      void runSolveForTarget(
        {
          kind: 'cad',
          files: stage.files,
          floorRows: stage.floorRows,
          layerChoices: stage.kind === 'cad_ready' ? stage.layerChoices : {},
        },
        form,
        nextAnchors,
      )
    } else if (stage.kind === 'pdf_vector_single') {
      void runSolveForTarget(
        {
          kind: 'cad',
          files: [stage.file],
          floorRows: [{ filename: stage.file.name, floor: 'GF', submainM: 10 }],
          layerChoices: {},
        },
        form,
        nextAnchors,
      )
    }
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

  return (
    <>
      <Header
        config={config}
        dict={dict}
        session={session}
        onOpenAuth={() => setAuthModalOpen(true)}
        onLogout={() => {
          window.localStorage.removeItem('cyelec_jwt')
          setSession((s) => ({ ...s, token: null, user: null }))
        }}
      />

      <div className="wb-layout">
        <aside className="wb-sidebar">
          {config.authRequired && !session.token && (
            <div id="authGateBanner" className="alert-card alert-warn">
              <strong>Sign in required</strong>
              <span>Production workspace requires an ETEK firm account.</span>
              <button
                type="button"
                className="btn btn-primary btn-xs"
                onClick={() => setAuthModalOpen(true)}
              >
                {dict.signInRegister}
              </button>
            </div>
          )}

          <UploadPanel
            config={config}
            dict={dict}
            stage={stage}
            benchmark={benchmark}
            onBenchmarkChange={(id) => {
              setBenchmark(id)
              setBlueprintCrossCheck(null)
              setStage({ kind: 'benchmark', template: id })
              clearOverrides()
              void runSolveForTarget({ kind: 'benchmark', template: id })
            }}
            onFilesSelected={(files) => void handleFilesSelected(files)}
            onClearFiles={handleClearFiles}
            onFloorRowChange={(idx, patch) =>
              setStage((prev) => {
                if (prev.kind !== 'cad_ready' && prev.kind !== 'traced_cad_ready') return prev
                const floorRows = prev.floorRows.map((r, i) => (i === idx ? { ...r, ...patch } : r))
                return { ...prev, floorRows }
              })
            }
            onLayerChoiceChange={(layerName, role) =>
              setStage((prev) =>
                prev.kind === 'cad_ready'
                  ? { ...prev, layerChoices: { ...prev.layerChoices, [layerName]: role } }
                  : prev,
              )
            }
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
              }
              setBlueprintModalOpen(true)
            }}
            onExtractVectorFloors={() => void handleExtractVectorFloors()}
            onCopyArchitectEmail={() => void handleCopyArchitectEmail()}
          />

          <EngineeringSidebar dict={dict} form={form} onChange={updateFormField} />

          <div className="wb-sidebar-actions">
            <button
              id="btnRunSolve"
              type="button"
              className="btn btn-primary"
              disabled={primaryAction.disabled}
              onClick={() => void handlePrimaryCtaClick()}
            >
              {primaryButtonText}
            </button>
            <button
              id="btnDownloadZip"
              type="button"
              className="btn btn-secondary"
              disabled={
                isSolving ||
                isDownloading ||
                stage.kind === 'inspecting_pdf' ||
                stage.kind === 'pdf_scanned_auto_detecting' ||
                stage.kind === 'pdf_error'
              }
              onClick={() => void handleDownloadZip()}
            >
              {isDownloading ? dict.downloadingZipBtn : dict.downloadZipBtn}
            </button>
            <div id="statusLine" className={`status-line ${status.tone}`}>
              {status.msg}
            </div>
          </div>
        </aside>

        <ResultsWorkspace
          dict={dict}
          guideTabHtml={config.guideTabHtml}
          data={result}
          form={form}
          session={session}
          blueprintCrossCheck={blueprintCrossCheck}
          phaseOverrides={phaseOverrides}
          cgOverrides={cgOverrides}
          pendingEditsCount={pendingEditsCount}
          onPhaseOverrideChange={(cid, phase) =>
            setPhaseOverrides((prev) => {
              const next = { ...prev }
              if (!phase) delete next[cid]
              else next[cid] = phase
              return next
            })
          }
          onCgOverrideChange={(cid, cg) => setCgOverrides((prev) => ({ ...prev, [cid]: cg }))}
          onApplyOverrides={() => void handlePrimaryCtaClick()}
          onResetOverrides={clearOverrides}
          onRelocateAnchor={handleRelocateAnchor}
          onApiKeyChange={(apiKey) => setSession((s) => ({ ...s, apiKey }))}
          onFormChange={updateFormField}
          onOpenFullscreen={(title, svg) => setFsModal({ title, svg })}
          onStatus={(msg, tone) => setStatus({ msg, tone })}
        />
      </div>

      {stage.kind === 'pdf_scanned_review' && (
        <BlueprintReviewModal
          open={blueprintModalOpen}
          dict={dict}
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

      <AuthModal
        open={authModalOpen}
        inviteRequired={config.inviteCodeRequired}
        onClose={() => setAuthModalOpen(false)}
        onAuthenticated={(token, user) => {
          window.localStorage.setItem('cyelec_jwt', token)
          setSession((s) => ({ ...s, token, user }))
        }}
      />

      <FullscreenSvgModal
        title={fsModal.title}
        svgMarkup={fsModal.svg}
        onClose={() => setFsModal({ title: '', svg: null })}
      />
    </>
  )
}

export default App
