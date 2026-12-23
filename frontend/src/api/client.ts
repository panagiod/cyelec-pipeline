import { buildCadLayersApiPayload } from '../cad/layers'
import type {
  AgentCriticPatchOp,
  AgentIngestResult,
  AgentProgressEvent,
  AgentSemanticBuildingSpec,
  AuthSession,
  AuthUser,
  AutoDetectedBlueprintResponse,
  BenchmarkId,
  CadLayerManagerState,
  CadOverridesState,
  DxfLayerInfo,
  EngineeringFormState,
  ExportedFloorDxf,
  FloorRowSpec,
  KnowledgeReferencesResponse,
  KnowledgeRoomResponse,
  KnowledgeSearchResponse,
  PdfPageImageResponse,
  PdfPreflightResult,
  SolvePreviewEnvelope,
} from '../types/cyelec'

export class ApiError extends Error {
  readonly status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

export function buildAuthHeaders(session: AuthSession, includeJson: boolean): HeadersInit {
  const headers: Record<string, string> = {}
  if (includeJson) headers['Content-Type'] = 'application/json'
  if (session.token) {
    headers['Authorization'] = `Bearer ${session.token}`
  } else if (session.apiKey.trim()) {
    headers['X-API-Key'] = session.apiKey.trim()
  }
  if (session.tenantId.trim()) {
    headers['X-Tenant-ID'] = session.tenantId.trim()
  }
  return headers
}

async function parseErrorDetail(resp: Response): Promise<string> {
  const text = await resp.text()
  try {
    const parsed = JSON.parse(text) as { detail?: unknown }
    if (typeof parsed.detail === 'string') return parsed.detail
    if (Array.isArray(parsed.detail)) return JSON.stringify(parsed.detail)
  } catch {
    // Plain text error body
  }
  return text || `HTTP ${resp.status}`
}

async function requestJson<T>(
  url: string,
  init: RequestInit,
): Promise<{ data: T; processTimeMs: string }> {
  const resp = await fetch(url, init)
  if (!resp.ok) {
    throw new ApiError(resp.status, await parseErrorDetail(resp))
  }
  const data = (await resp.json()) as T
  return { data, processTimeMs: resp.headers.get('X-Process-Time-Ms') ?? '?' }
}

export function buildOverridesPayload(
  form: EngineeringFormState,
  cadOverrides: CadOverridesState,
  layerState?: CadLayerManagerState,
) {
  const numOrUndef = (v: string): number | undefined => {
    const n = Number.parseFloat(v)
    return Number.isFinite(n) ? n : undefined
  }

  const circuitOverrides: Record<string, Record<string, unknown>> = {}
  for (const [cid, draft] of Object.entries(cadOverrides.circuitOverrides)) {
    const entry: Record<string, unknown> = { circuit_id: cid }
    if (draft.phase) entry.phase = draft.phase
    if (draft.grouping_count !== undefined) {
      entry.grouping_count = Math.max(1, Math.round(draft.grouping_count))
    }
    if (draft.breaker_in_a !== undefined && draft.breaker_in_a > 0) {
      entry.breaker_in_a = draft.breaker_in_a
    }
    if (draft.breaker_curve) entry.breaker_curve = draft.breaker_curve
    if (draft.board_id?.trim()) entry.board_id = draft.board_id.trim()
    if (draft.custom_tag?.trim()) entry.custom_tag = draft.custom_tag.trim().slice(0, 20)
    if (draft.description?.trim()) entry.description = draft.description.trim().slice(0, 160)
    if (draft.connected_load_w !== undefined && draft.connected_load_w > 0) {
      entry.connected_load_w = draft.connected_load_w
    }
    if (draft.power_factor !== undefined && draft.power_factor > 0.1 && draft.power_factor <= 1.0) {
      entry.power_factor = draft.power_factor
    }
    if (draft.cable_mm2 !== undefined && draft.cable_mm2 > 0) {
      entry.cable_mm2 = draft.cable_mm2
    }
    if (draft.length_m !== undefined && draft.length_m > 0) {
      entry.length_m = draft.length_m
    }
    if (draft.installation_method) entry.installation_method = draft.installation_method
    if (draft.insulation_type) entry.insulation_type = draft.insulation_type
    if (draft.conductor_material) entry.conductor_material = draft.conductor_material
    if (draft.parallel_runs !== undefined && draft.parallel_runs >= 1 && draft.parallel_runs <= 4) {
      entry.parallel_runs = Math.round(draft.parallel_runs)
    }
    if (draft.motor_starting_mode) entry.motor_starting_mode = draft.motor_starting_mode
    if (draft.harmonic_3rd_pct !== undefined && draft.harmonic_3rd_pct >= 0) {
      entry.harmonic_3rd_pct = draft.harmonic_3rd_pct
    }
    if (Object.keys(entry).length > 1) {
      circuitOverrides[cid] = entry
    }
  }

  const boardOverrides: Record<string, Record<string, unknown>> = {}
  for (const [bid, draft] of Object.entries(cadOverrides.boardOverrides ?? {})) {
    const entry: Record<string, unknown> = {}
    if (draft.short_label?.trim()) entry.short_label = draft.short_label.trim().slice(0, 20)
    if (draft.display_name?.trim()) entry.display_name = draft.display_name.trim().slice(0, 48)
    if (draft.floor?.trim()) entry.floor = draft.floor.trim()
    if (draft.parent_board_id?.trim()) entry.parent_board_id = draft.parent_board_id.trim()
    if (draft.modules_per_row !== undefined) entry.modules_per_row = draft.modules_per_row
    if (draft.min_rows !== undefined) entry.min_rows = Math.round(draft.min_rows)
    if (draft.ip_rating) entry.ip_rating = draft.ip_rating
    if (draft.mounting) entry.mounting = draft.mounting
    if (draft.min_spare_pct !== undefined) entry.min_spare_pct = draft.min_spare_pct
    if (draft.protection_mode) entry.protection_mode = draft.protection_mode
    if (draft.main_isolator_a !== undefined) {
      entry.main_isolator_a = Math.round(draft.main_isolator_a)
    }
    if (draft.spd_mode) entry.spd_mode = draft.spd_mode
    if (draft.is_three_phase !== undefined) entry.is_three_phase = draft.is_three_phase
    if (draft.submain_length_m !== undefined && draft.submain_length_m > 0) {
      entry.submain_length_m = draft.submain_length_m
    }
    if (draft.installation_method) entry.installation_method = draft.installation_method
    if (draft.conductor_material) entry.conductor_material = draft.conductor_material
    if (draft.insulation_type) entry.insulation_type = draft.insulation_type
    if (draft.submain_breaker_in_a !== undefined && draft.submain_breaker_in_a > 0) {
      entry.submain_breaker_in_a = Math.round(draft.submain_breaker_in_a)
    }
    if (draft.submain_cable_mm2 !== undefined && draft.submain_cable_mm2 > 0) {
      entry.submain_cable_mm2 = draft.submain_cable_mm2
    }
    if (draft.circuit_order && draft.circuit_order.length > 0) {
      entry.circuit_order = draft.circuit_order
    }
    if (draft.location_mm) {
      entry.location_mm = { x_mm: draft.location_mm[0], y_mm: draft.location_mm[1] }
    }
    if (Object.keys(entry).length > 0) {
      boardOverrides[bid] = entry
    }
  }

  const movedDevicesMm: Record<string, { x_mm: number; y_mm: number }> = {}
  for (const [did, pt] of Object.entries(cadOverrides.movedDevicesMm)) {
    movedDevicesMm[did] = { x_mm: pt[0], y_mm: pt[1] }
  }

  const roomLabelOverrides: Record<string, string> = {}
  for (const [rid, lbl] of Object.entries(cadOverrides.roomLabelOverrides ?? {})) {
    const clean = lbl.trim().slice(0, 64)
    if (clean) roomLabelOverrides[rid] = clean
  }
  const deviceLabelOverrides: Record<string, string> = {}
  for (const [did, lbl] of Object.entries(cadOverrides.deviceLabelOverrides ?? {})) {
    const clean = lbl.trim().slice(0, 48)
    if (clean) deviceLabelOverrides[did] = clean
  }

  const vrvKw = numOrUndef(form.vrvOutdoorKw)
  const evKw = numOrUndef(form.evChargerKw)
  const bessKwh = numOrUndef(form.batteryStorageKwh)
  const hM = numOrUndef(form.buildingHeightM)
  const plotW = numOrUndef(form.plotWidthM)
  const plotL = numOrUndef(form.plotLengthM)

  const overrides: Record<string, unknown> = {
    eac_profile: form.eacProfile,
    earthing_system: form.earthingSystem,
    include_tt_main_rcd_s: form.includeTtMainRcdS,
    tt_main_rcd_ma: form.ttMainRcdMa,
    report_language: form.reportLanguage,
    paper_size: form.paperSize,
    drawing_scale: form.drawingScale,
    circuit_tag_style: form.circuitTagStyle,
    cpc_sizing_mode: form.cpcSizingMode,
    containment_grouping_mode: form.containmentGroupingMode,
    apply_corridor_grouping: form.containmentGroupingMode === 'enclosed_trunking',
    boq_pricing_mode: form.boqPricingMode,
    tender_boq_blank_rates: form.tenderBlankRates,
    custom_sub_boards: cadOverrides.customSubBoards,
    deleted_sub_board_ids: cadOverrides.deletedSubBoardIds,
    board_overrides: boardOverrides,
    custom_circuits: cadOverrides.customCircuits,
    deleted_circuit_ids: cadOverrides.deletedCircuitIds,
    circuit_overrides: circuitOverrides,
    room_type_overrides: cadOverrides.roomTypeOverrides,
    room_ceiling_overrides_mm: cadOverrides.roomCeilingOverridesMm,
    room_label_overrides: roomLabelOverrides,
    custom_devices: cadOverrides.customDevices,
    moved_devices_mm: movedDevicesMm,
    deleted_device_ids: cadOverrides.deletedDeviceIds,
    device_circuit_overrides: cadOverrides.deviceCircuitOverrides,
    device_rotation_overrides_deg: cadOverrides.deviceRotationOverridesDeg,
    device_label_overrides: deviceLabelOverrides,
    switch_group_overrides: cadOverrides.switchGroupOverrides,
    boq_rate_overrides: {
      vat_rate: form.vatRate,
    },
    branding: {
      firm_name: form.firmName.trim(),
      engineer_name: form.engineerName.trim(),
      etek_reg_no: form.etekRegNo.trim(),
    },
    eac_metadata: {
      district: form.eacDistrict.trim(),
      municipality: form.eacMunicipality.trim(),
      building_permit_no: form.eacPermitNo.trim(),
      owner_name: form.eacOwnerName.trim(),
      eac_premises_no: form.eacPremisesNo.trim(),
      supply_connection_type: form.eacSupplyConn,
      measured_main_bonding_ohm: numOrUndef(form.measMainBond) ?? null,
      measured_rcd_5x_ms: numOrUndef(form.measRcd5x) ?? null,
    },
    residential_brief: {
      final_circuit_protection: form.finalCircuitProtection,
      conduit_drafting_style: form.conduitDraftingStyle,
      hvac_mode: form.hvacMode,
      heating_provision: form.heatingProvision,
      vrv_outdoor_kw: vrvKw && vrvKw > 0 ? vrvKw : 5.5,
      ev_charger_kw: evKw !== undefined && evKw >= 0 ? evKw : null,
      battery_storage_kwh: bessKwh !== undefined && bessKwh >= 0 ? bessKwh : 0,
      include_eps_backup: form.includeEpsBackup,
      include_pool: form.includePool,
      include_knx: form.includeKnx,
      include_electric_shutters: form.includeElectricShutters,
      include_elv: form.includeElv,
      include_tv_sat_antenna: form.includeTvSatAntenna,
      include_bathroom_towel_rails: form.includeBathroomTowelRails,
      include_smoke_detectors: form.includeSmokeDetectors,
      include_kitchen_fcus: form.includeKitchenFcus,
      include_water_pumps: form.includeWaterPumps,
      include_microwave_circuit: form.includeMicrowave,
      include_waste_disposal: form.includeWasteDisposal,
      include_water_softener: form.includeWaterSoftener,
      include_doorbell: form.includeDoorbell,
      include_roof_garden_db: form.includeRoofGardenDb,
      include_gate_motor: form.includeGateMotor,
      include_site_works: form.includeSiteWorks,
      include_exterior_power_lighting: form.includeExteriorPowerLighting,
      include_ev_parking_provision: form.includeEvParkingProvision,
      include_staircase_timer: form.includeStaircaseTimer,
      apartment_count: Math.max(2, Math.min(48, Math.round(numOrUndef(form.apartmentCount) ?? 6))),
      apartment_supply_tier: form.apartmentSupplyTier,
      include_decorative_wall_sconces: form.includeWallSconces,
      building_height_m: hM && hM > 2 ? hM : 7.5,
      plot_width_m: plotW && plotW > 5 ? plotW : 18.0,
      plot_length_m: plotL && plotL > 5 ? plotL : 24.0,
    },
  }

  const ze = numOrUndef(form.zeOhm)
  if (ze !== undefined && ze > 0) overrides.ze_or_ra_ohm = ze
  const amb = numOrUndef(form.ambientC)
  if (amb !== undefined && amb >= 10 && amb <= 70) overrides.ambient_temp_c = Math.round(amb)
  const pv = numOrUndef(form.pvKva)
  if (pv !== undefined && pv > 0) overrides.pv_capacity_kva = pv
  const hr = numOrUndef(form.supplyHeadroomPct)
  if (hr !== undefined && hr >= 0) overrides.min_supply_headroom_pct = hr
  const anchorOverrides = cadOverrides.anchorOverrides
  if (anchorOverrides.db) {
    overrides.db_location_override_mm = {
      x_mm: anchorOverrides.db[0],
      y_mm: anchorOverrides.db[1],
    }
  }
  if (anchorOverrides.meter) {
    overrides.meter_location_override_mm = {
      x_mm: anchorOverrides.meter[0],
      y_mm: anchorOverrides.meter[1],
    }
  }
  if (anchorOverrides.earth) {
    overrides.earth_pit_location_override_mm = {
      x_mm: anchorOverrides.earth[0],
      y_mm: anchorOverrides.earth[1],
    }
  }
  if (anchorOverrides.telecom) {
    overrides.telecom_location_override_mm = {
      x_mm: anchorOverrides.telecom[0],
      y_mm: anchorOverrides.telecom[1],
    }
  }
  const cadLayersPayload = buildCadLayersApiPayload(layerState, cadOverrides.deviceLayerOverrides)
  if (cadLayersPayload) {
    overrides.cad_layers = cadLayersPayload
  }

  return overrides
}

export const DIRECT_UPLOAD_THRESHOLD_BYTES = 256 * 1024 // >=256 KiB staged once & reused across auto-recalc
export const MAX_STAGED_UPLOAD_BYTES = 100 * 1024 * 1024

interface StagedUploadInitResponse {
  upload_id: string
  tenant_id: string
  filename: string
  mode: 'gcs_signed_put' | 'local_chunked'
  upload_url: string
  method: 'PUT'
  headers: Record<string, string>
  chunk_size_bytes: number | null
  max_bytes: number
  expires_in_seconds: number
}

const STAGED_UPLOAD_CACHE_TTL_MS = 10 * 60 * 1000
const MULTIFLOOR_STAGE_CONCURRENCY = 3

interface StagedUploadEntry {
  sessionKey: string
  promise: Promise<string>
  expiresAt: number
  controller: AbortController
  activeWaiters: number
  settled: boolean
}

const stagedUploadCache = new WeakMap<File, StagedUploadEntry>()

function sessionCacheKey(session: AuthSession): string {
  const credentialPart = session.token ? `jwt:${session.token}` : `key:${session.apiKey.trim()}`
  const userPart = session.user?.user_id ?? ''
  return `${session.tenantId.trim()}|${userPart}|${credentialPart}`
}

export interface AuthMePayload {
  principal: {
    tenant_id: string
    user_id?: string | null
    email?: string | null
    role: string
    auth_method: string
  }
  user?: AuthUser | null
}

export async function authMeApi(
  session: AuthSession,
  signal?: AbortSignal,
): Promise<AuthMePayload> {
  const { data } = await requestJson<AuthMePayload>('/v1/auth/me', {
    method: 'GET',
    headers: buildAuthHeaders(session, false),
    signal,
  })
  return data
}

async function performStagedUpload(
  file: File,
  session: AuthSession,
  signal?: AbortSignal,
): Promise<string> {
  if (file.size > MAX_STAGED_UPLOAD_BYTES) {
    throw new ApiError(
      413,
      `File "${file.name}" exceeds maximum allowed size (${MAX_STAGED_UPLOAD_BYTES / (1024 * 1024)} MB).`,
    )
  }
  const contentType = file.type || 'application/octet-stream'
  const { data: init } = await requestJson<StagedUploadInitResponse>('/v1/uploads/init', {
    method: 'POST',
    headers: buildAuthHeaders(session, true),
    body: JSON.stringify({
      filename: file.name,
      size_bytes: file.size,
      content_type: contentType,
    }),
    signal,
  })

  if (init.mode === 'gcs_signed_put') {
    const putResp = await fetch(init.upload_url, {
      method: 'PUT',
      headers: init.headers,
      body: file,
      signal,
    })
    if (!putResp.ok) {
      throw new ApiError(putResp.status, `Cloud storage upload failed (HTTP ${putResp.status}).`)
    }
    return init.upload_id
  }

  // Keep per-file local_chunked sequential so chunk_index stays strictly ordered (HTTP 409 guard)
  const chunkSize = init.chunk_size_bytes ?? 8 * 1024 * 1024
  const totalChunks = Math.max(1, Math.ceil(file.size / chunkSize))
  for (let idx = 0; idx < totalChunks; idx += 1) {
    const slice = file.slice(idx * chunkSize, Math.min(file.size, (idx + 1) * chunkSize))
    const headers: Record<string, string> = {
      ...(buildAuthHeaders(session, false) as Record<string, string>),
      'Content-Type': 'application/octet-stream',
    }
    const resp = await fetch(`${init.upload_url}?chunk_index=${idx}`, {
      method: 'PUT',
      headers,
      body: slice,
      signal,
    })
    if (!resp.ok) {
      throw new ApiError(resp.status, await parseErrorDetail(resp))
    }
  }
  return init.upload_id
}

function makeAbortError(): DOMException {
  return new DOMException('The operation was aborted.', 'AbortError')
}

function awaitWithIsolatedAbort<T>(entry: StagedUploadEntry, signal?: AbortSignal): Promise<T> {
  if (signal?.aborted) {
    return Promise.reject(makeAbortError())
  }
  entry.activeWaiters += 1
  return new Promise<T>((resolve, reject) => {
    let done = false
    const cleanup = () => {
      if (done) return
      done = true
      signal?.removeEventListener('abort', onAbort)
      entry.activeWaiters = Math.max(0, entry.activeWaiters - 1)
    }
    const onAbort = () => {
      cleanup()
      if (!entry.settled && entry.activeWaiters === 0) {
        entry.controller.abort()
      }
      reject(makeAbortError())
    }
    if (signal) {
      signal.addEventListener('abort', onAbort, { once: true })
    }
    entry.promise.then(
      (val) => {
        if (done) return
        cleanup()
        resolve(val as T)
      },
      (err) => {
        if (done) return
        cleanup()
        reject(err)
      },
    )
  })
}

export async function ensureStagedUpload(
  file: File,
  session: AuthSession,
  signal?: AbortSignal,
): Promise<string> {
  if (signal?.aborted) throw makeAbortError()
  const key = sessionCacheKey(session)
  const cached = stagedUploadCache.get(file)
  if (cached && cached.sessionKey === key && Date.now() < cached.expiresAt) {
    return awaitWithIsolatedAbort<string>(cached, signal)
  }
  const controller = new AbortController()
  const entry: StagedUploadEntry = {
    sessionKey: key,
    promise: Promise.resolve(''),
    expiresAt: Date.now() + STAGED_UPLOAD_CACHE_TTL_MS,
    controller,
    activeWaiters: 0,
    settled: false,
  }
  entry.promise = performStagedUpload(file, session, controller.signal)
    .then((uploadId) => {
      entry.settled = true
      return uploadId
    })
    .catch((err) => {
      entry.settled = true
      const cur = stagedUploadCache.get(file)
      if (cur === entry) stagedUploadCache.delete(file)
      throw err
    })
  stagedUploadCache.set(file, entry)
  return awaitWithIsolatedAbort<string>(entry, signal)
}

export function releaseStagedUploadApi(file: File | null | undefined, session: AuthSession): void {
  if (!file) return
  const cached = stagedUploadCache.get(file)
  if (!cached) return
  stagedUploadCache.delete(file)
  void cached.promise
    .then((uploadId) =>
      fetch(`/v1/uploads/${encodeURIComponent(uploadId)}`, {
        method: 'DELETE',
        headers: buildAuthHeaders(session, false),
      }),
    )
    .catch(() => {
      // Best-effort cleanup; GCS 1-day lifecycle rule guarantees deletion
    })
}

async function appendFileOrStagedUpload(
  fd: FormData,
  file: File,
  session: AuthSession,
  signal?: AbortSignal,
): Promise<void> {
  if (file.size > DIRECT_UPLOAD_THRESHOLD_BYTES) {
    const uploadId = await ensureStagedUpload(file, session, signal)
    fd.append('upload_id', uploadId)
    return
  }
  fd.append('file', file)
}

async function mapWithConcurrency<T, R>(
  items: T[],
  concurrency: number,
  worker: (item: T, idx: number) => Promise<R>,
): Promise<R[]> {
  const results = new Array<R>(items.length)
  let nextIdx = 0
  const runners = Array.from({ length: Math.min(concurrency, items.length) }, async () => {
    while (nextIdx < items.length) {
      const idx = nextIdx
      nextIdx += 1
      const item = items[idx]
      if (item !== undefined) {
        results[idx] = await worker(item, idx)
      }
    }
  })
  await Promise.all(runners)
  return results
}

async function appendMultifloorFilesOrStaged(
  fd: FormData,
  files: File[],
  session: AuthSession,
  signal?: AbortSignal,
): Promise<void> {
  const totalBytes = files.reduce((acc, fl) => acc + fl.size, 0)
  const shouldStage =
    totalBytes > DIRECT_UPLOAD_THRESHOLD_BYTES ||
    files.some((fl) => fl.size > DIRECT_UPLOAD_THRESHOLD_BYTES)
  if (!shouldStage) {
    for (const fl of files) fd.append('files', fl)
    return
  }
  const uploadIds = await mapWithConcurrency(
    files,
    MULTIFLOOR_STAGE_CONCURRENCY,
    (fl) => ensureStagedUpload(fl, session, signal),
  )
  fd.append('upload_ids_json', JSON.stringify(uploadIds))
}

export interface PreviewRequestOptions {
  sheets?: 'all' | 'active'
  activeSheet?: string
  activeFloor?: string
  splitSld?: boolean
}

function appendPreviewQuery(baseUrl: string, opts?: PreviewRequestOptions): string {
  if (!opts || (!opts.sheets && !opts.activeSheet && !opts.activeFloor && !opts.splitSld)) {
    return baseUrl
  }
  const params = new URLSearchParams()
  if (opts.sheets) params.set('sheets', opts.sheets)
  if (opts.activeSheet) params.set('active_sheet', opts.activeSheet)
  if (opts.activeFloor && opts.activeFloor !== 'ALL') params.set('active_floor', opts.activeFloor)
  if (opts.splitSld) params.set('split_sld', 'true')
  const qs = params.toString()
  return qs ? `${baseUrl}?${qs}` : baseUrl
}

export async function fetchPreviewSheetApi(
  previewToken: string,
  sheetId: string,
  session: AuthSession,
  opts?: { floor?: string; board?: string; overlay?: string; signal?: AbortSignal },
): Promise<string> {
  const params = new URLSearchParams()
  if (opts?.floor && opts.floor !== 'ALL') params.set('floor', opts.floor)
  if (opts?.board) params.set('board', opts.board)
  if (opts?.overlay) params.set('overlay', opts.overlay)
  const qs = params.toString()
  const url = `/v1/preview/${encodeURIComponent(previewToken)}/sheets/${encodeURIComponent(sheetId)}${qs ? `?${qs}` : ''}`
  const resp = await fetch(url, {
    method: 'GET',
    headers: buildAuthHeaders(session, false),
    signal: opts?.signal,
  })
  if (!resp.ok) throw new ApiError(resp.status, await parseErrorDetail(resp))
  return resp.text()
}

export async function inspectDxfLayersApi(
  file: File,
  session: AuthSession,
  signal?: AbortSignal,
): Promise<DxfLayerInfo[]> {
  const fd = new FormData()
  await appendFileOrStagedUpload(fd, file, session, signal)
  const { data } = await requestJson<{ layers: DxfLayerInfo[] }>('/v1/dxf/layers', {
    method: 'POST',
    headers: buildAuthHeaders(session, false),
    body: fd,
    signal,
  })
  return data.layers
}

export async function pdfPreflightApi(
  file: File,
  session: AuthSession,
  signal?: AbortSignal,
): Promise<PdfPreflightResult> {
  const fd = new FormData()
  await appendFileOrStagedUpload(fd, file, session, signal)
  const { data } = await requestJson<PdfPreflightResult>('/v1/pdf/preflight', {
    method: 'POST',
    headers: buildAuthHeaders(session, false),
    body: fd,
    signal,
  })
  return data
}

export async function pdfAutoDetectApi(
  file: File,
  session: AuthSession,
  targetPages?: number[],
  signal?: AbortSignal,
): Promise<AutoDetectedBlueprintResponse> {
  const fd = new FormData()
  await appendFileOrStagedUpload(fd, file, session, signal)
  if (targetPages && targetPages.length > 0) {
    fd.append('pages_json', JSON.stringify(targetPages))
  }
  const { data } = await requestJson<AutoDetectedBlueprintResponse>('/v1/pdf/auto-detect', {
    method: 'POST',
    headers: buildAuthHeaders(session, false),
    body: fd,
    signal,
  })
  return data
}

export async function pdfPageImageApi(
  file: File,
  pageNo: number,
  session: AuthSession,
  signal?: AbortSignal,
): Promise<PdfPageImageResponse> {
  const fd = new FormData()
  await appendFileOrStagedUpload(fd, file, session, signal)
  fd.append('page_no', String(pageNo))
  const { data } = await requestJson<PdfPageImageResponse>('/v1/pdf/page-image', {
    method: 'POST',
    headers: buildAuthHeaders(session, false),
    body: fd,
    signal,
  })
  return data
}

export async function extractVectorPdfFloorsApi(
  file: File,
  specs: Array<{ page_no: number; floor: string; submain_m: number }>,
  session: AuthSession,
  signal?: AbortSignal,
): Promise<ExportedFloorDxf[]> {
  const fd = new FormData()
  await appendFileOrStagedUpload(fd, file, session, signal)
  fd.append('pages_json', JSON.stringify(specs))
  const { data } = await requestJson<{ floors: ExportedFloorDxf[] }>('/v1/pdf/extract-floors-dxf', {
    method: 'POST',
    headers: buildAuthHeaders(session, false),
    body: fd,
    signal,
  })
  return data.floors
}

export async function exportTracedDxfApi(
  payload: Record<string, unknown>,
  session: AuthSession,
  signal?: AbortSignal,
): Promise<ExportedFloorDxf[]> {
  const { data } = await requestJson<{ floors: ExportedFloorDxf[] }>('/v1/trace/export-dxf', {
    method: 'POST',
    headers: buildAuthHeaders(session, true),
    body: JSON.stringify(payload),
    signal,
  })
  return data.floors
}

export async function combineFilesToPdfApi(
  files: File[],
  session: AuthSession,
  signal?: AbortSignal,
): Promise<File> {
  const fd = new FormData()
  for (const fl of files) fd.append('files', fl)
  const resp = await fetch('/v1/pdf/combine', {
    method: 'POST',
    headers: buildAuthHeaders(session, false),
    body: fd,
    signal,
  })
  if (!resp.ok) throw new ApiError(resp.status, await parseErrorDetail(resp))
  const blob = await resp.blob()
  const firstFile = files[0]
  const firstStem = (firstFile?.name ?? 'plan').replace(/\.[^.]+$/, '')
  const baseStem =
    files.length === 1
      ? firstStem
      : `${firstStem}_combined_${files.length}files`
  return new File([blob], `${baseStem}.pdf`, { type: 'application/pdf' })
}

export async function solveBenchmarkApi(
  template: BenchmarkId,
  overrides: Record<string, unknown>,
  session: AuthSession,
  signal?: AbortSignal,
  previewOpts?: PreviewRequestOptions,
): Promise<{ data: SolvePreviewEnvelope; processTimeMs: string }> {
  return requestJson<SolvePreviewEnvelope>(
    appendPreviewQuery(`/v1/solve/benchmark/${template}`, previewOpts),
    {
      method: 'POST',
      headers: buildAuthHeaders(session, true),
      body: JSON.stringify(overrides),
      signal,
    },
  )
}

export async function solveBuildingPreviewApi(
  building: Record<string, unknown>,
  overrides: Record<string, unknown>,
  session: AuthSession,
  signal?: AbortSignal,
  previewOpts?: PreviewRequestOptions,
): Promise<{ data: SolvePreviewEnvelope; processTimeMs: string }> {
  return requestJson<SolvePreviewEnvelope>(
    appendPreviewQuery('/v1/solve/building/preview', previewOpts),
    {
      method: 'POST',
      headers: buildAuthHeaders(session, true),
      body: JSON.stringify({ building, overrides }),
      signal,
    },
  )
}

const LAYER_ROLE_ALIASES: Record<string, string> = {
  rooms: 'rooms',
  room: 'rooms',
  walls: 'walls',
  wall: 'walls',
  doors: 'doors',
  door: 'doors',
  windows: 'windows',
  window: 'windows',
  fixtures: 'fixtures',
  fixture: 'fixtures',
  text: 'text',
  room_label: 'text',
  db: 'db',
}

function buildLayerMappingPayload(layerChoices: Record<string, string>): Record<string, string[]> {
  const grouped: Record<string, string[]> = {}
  for (const [layerName, rawRole] of Object.entries(layerChoices)) {
    const role = LAYER_ROLE_ALIASES[rawRole]
    if (!role) continue
    if (!grouped[role]) grouped[role] = []
    grouped[role].push(layerName)
  }
  return grouped
}

export async function solveCadFilesApi(
  files: File[],
  floorRows: FloorRowSpec[],
  layerChoices: Record<string, string>,
  overrides: Record<string, unknown>,
  session: AuthSession,
  signal?: AbortSignal,
  previewOpts?: PreviewRequestOptions,
): Promise<{ data: SolvePreviewEnvelope; processTimeMs: string }> {
  const fd = new FormData()
  const layerMapping = buildLayerMappingPayload(layerChoices)
  if (files.length > 1) {
    await appendMultifloorFilesOrStaged(fd, files, session, signal)
    fd.append(
      'floors_json',
      JSON.stringify(floorRows.map((r, i) => r.floor || (i === 0 ? 'GF' : `${i}F`))),
    )
    const submains: Record<string, number> = {}
    floorRows.forEach((r, i) => {
      submains[r.floor || (i === 0 ? 'GF' : `${i}F`)] = r.submainM || 10
    })
    fd.append('submain_lengths_json', JSON.stringify(submains))
    fd.append('overrides_json', JSON.stringify(overrides))
    if (Object.keys(layerMapping).length > 0) {
      fd.append('layer_mapping_json', JSON.stringify(layerMapping))
    }
    return requestJson<SolvePreviewEnvelope>(
      appendPreviewQuery('/v1/solve/dxf/multifloor', previewOpts),
      {
        method: 'POST',
        headers: buildAuthHeaders(session, false),
        body: fd,
        signal,
      },
    )
  }

  const singleFile = files[0]
  if (!singleFile) throw new ApiError(400, 'No architectural CAD file selected.')
  await appendFileOrStagedUpload(fd, singleFile, session, signal)
  fd.append('overrides_json', JSON.stringify(overrides))
  if (Object.keys(layerMapping).length > 0) {
    fd.append('layer_mapping_json', JSON.stringify(layerMapping))
  }
  return requestJson<SolvePreviewEnvelope>(
    appendPreviewQuery('/v1/solve/dxf/preview', previewOpts),
    {
      method: 'POST',
      headers: buildAuthHeaders(session, false),
      body: fd,
      signal,
    },
  )
}

export async function downloadBundleApi(
  mode:
    | { kind: 'benchmark'; template: BenchmarkId }
    | { kind: 'building'; building: Record<string, unknown> }
    | {
        kind: 'cad'
        files: File[]
        floorRows: FloorRowSpec[]
        layerChoices: Record<string, string>
      },
  overrides: Record<string, unknown>,
  session: AuthSession,
  signal?: AbortSignal,
): Promise<Blob> {
  let resp: Response
  if (mode.kind === 'benchmark') {
    resp = await fetch(`/v1/solve/benchmark/${mode.template}/bundle`, {
      method: 'POST',
      headers: buildAuthHeaders(session, true),
      body: JSON.stringify(overrides),
      signal,
    })
  } else if (mode.kind === 'building') {
    resp = await fetch('/v1/solve/building/bundle', {
      method: 'POST',
      headers: buildAuthHeaders(session, true),
      body: JSON.stringify({ building: mode.building, overrides }),
      signal,
    })
  } else if (mode.files.length > 1) {
    const fd = new FormData()
    const layerMapping = buildLayerMappingPayload(mode.layerChoices)
    await appendMultifloorFilesOrStaged(fd, mode.files, session, signal)
    fd.append(
      'floors_json',
      JSON.stringify(mode.floorRows.map((r, i) => r.floor || (i === 0 ? 'GF' : `${i}F`))),
    )
    const submains: Record<string, number> = {}
    mode.floorRows.forEach((r, i) => {
      submains[r.floor || (i === 0 ? 'GF' : `${i}F`)] = r.submainM || 10
    })
    fd.append('submain_lengths_json', JSON.stringify(submains))
    fd.append('overrides_json', JSON.stringify(overrides))
    if (Object.keys(layerMapping).length > 0) {
      fd.append('layer_mapping_json', JSON.stringify(layerMapping))
    }
    resp = await fetch('/v1/solve/dxf/multifloor/bundle', {
      method: 'POST',
      headers: buildAuthHeaders(session, false),
      body: fd,
      signal,
    })
  } else {
    const fd = new FormData()
    const layerMapping = buildLayerMappingPayload(mode.layerChoices)
    const singleCadFile = mode.files[0]
    if (!singleCadFile) throw new ApiError(400, 'No architectural CAD file selected.')
    await appendFileOrStagedUpload(fd, singleCadFile, session, signal)
    fd.append('overrides_json', JSON.stringify(overrides))
    if (Object.keys(layerMapping).length > 0) {
      fd.append('layer_mapping_json', JSON.stringify(layerMapping))
    }
    resp = await fetch('/v1/solve/dxf/bundle', {
      method: 'POST',
      headers: buildAuthHeaders(session, false),
      body: fd,
      signal,
    })
  }
  if (!resp.ok) throw new ApiError(resp.status, await parseErrorDetail(resp))
  return resp.blob()
}

const knowledgeGetCache = new Map<string, unknown>()
const MAX_KNOWLEDGE_CACHE_ENTRIES = 128

export function clearKnowledgeCache(): void {
  knowledgeGetCache.clear()
}

async function cachedKnowledgeGet<T>(
  url: string,
  session: AuthSession,
  signal?: AbortSignal,
): Promise<T> {
  const hit = knowledgeGetCache.get(url)
  if (hit !== undefined) return hit as T
  const { data } = await requestJson<T>(url, {
    method: 'GET',
    headers: buildAuthHeaders(session, false),
    signal,
  })
  if (knowledgeGetCache.size >= MAX_KNOWLEDGE_CACHE_ENTRIES) {
    knowledgeGetCache.clear()
  }
  knowledgeGetCache.set(url, data)
  return data
}

export async function knowledgeSearchApi(
  query: string,
  session: AuthSession,
  limit = 10,
  signal?: AbortSignal,
): Promise<KnowledgeSearchResponse> {
  const params = new URLSearchParams({ q: query, limit: String(limit) })
  return cachedKnowledgeGet<KnowledgeSearchResponse>(
    `/v1/knowledge/search?${params.toString()}`,
    session,
    signal,
  )
}

export async function knowledgeRoomApi(
  roomType: string,
  session: AuthSession,
  signal?: AbortSignal,
): Promise<KnowledgeRoomResponse> {
  return cachedKnowledgeGet<KnowledgeRoomResponse>(
    `/v1/knowledge/room/${encodeURIComponent(roomType)}`,
    session,
    signal,
  )
}

export async function knowledgeReferencesApi(
  session: AuthSession,
  signal?: AbortSignal,
): Promise<KnowledgeReferencesResponse> {
  return cachedKnowledgeGet<KnowledgeReferencesResponse>(
    '/v1/knowledge/references',
    session,
    signal,
  )
}

export async function agentReconstructApi(
  file: File,
  session: AuthSession,
  opts?: { pageIndices?: number[]; projectName?: string; buildingType?: string },
  signal?: AbortSignal,
): Promise<AgentIngestResult> {
  const fd = new FormData()
  await appendFileOrStagedUpload(fd, file, session, signal)
  if (opts?.pageIndices && opts.pageIndices.length > 0) {
    fd.append('page_indices_json', JSON.stringify(opts.pageIndices))
  }
  if (opts?.projectName) fd.append('project_name', opts.projectName)
  if (opts?.buildingType) fd.append('building_type', opts.buildingType)
  const { data } = await requestJson<AgentIngestResult>('/v1/ingest/agent/reconstruct', {
    method: 'POST',
    headers: buildAuthHeaders(session, false),
    body: fd,
    signal,
  })
  return data
}

export async function agentReconstructStreamApi(
  file: File,
  session: AuthSession,
  onProgress: (ev: AgentProgressEvent) => void,
  opts?: { pageIndices?: number[]; projectName?: string; buildingType?: string },
  signal?: AbortSignal,
): Promise<AgentIngestResult> {
  const fd = new FormData()
  await appendFileOrStagedUpload(fd, file, session, signal)
  if (opts?.pageIndices && opts.pageIndices.length > 0) {
    fd.append('page_indices_json', JSON.stringify(opts.pageIndices))
  }
  if (opts?.projectName) fd.append('project_name', opts.projectName)
  if (opts?.buildingType) fd.append('building_type', opts.buildingType)

  const resp = await fetch('/v1/ingest/agent/reconstruct/stream', {
    method: 'POST',
    headers: buildAuthHeaders(session, false),
    body: fd,
    signal,
  })
  if (!resp.ok) {
    throw new ApiError(resp.status, await parseErrorDetail(resp))
  }
  if (!resp.body) {
    return agentReconstructApi(file, session, opts, signal)
  }

  const reader = resp.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let finalResult: AgentIngestResult | null = null

  const processFrame = (rawFrame: string) => {
    const lines = rawFrame.split('\n')
    let evName = 'message'
    const dataLines: string[] = []
    for (const line of lines) {
      if (line.startsWith('event:')) evName = line.slice(6).trim()
      else if (line.startsWith('data:')) dataLines.push(line.slice(5).trim())
    }
    const payload = dataLines.join('\n')
    if (!payload) return
    if (evName === 'progress') {
      try {
        onProgress(JSON.parse(payload) as AgentProgressEvent)
      } catch {
        // Ignore malformed advisory progress frame
      }
    } else if (evName === 'complete') {
      finalResult = JSON.parse(payload) as AgentIngestResult
    } else if (evName === 'error') {
      let detail = 'AI plan reconstruction failed.'
      try {
        const parsed = JSON.parse(payload) as { detail?: string }
        if (parsed.detail) detail = parsed.detail
      } catch {
        detail = payload
      }
      throw new ApiError(422, detail)
    }
  }

  while (true) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    const frames = buffer.split('\n\n')
    buffer = frames.pop() ?? ''
    for (const frame of frames) {
      if (frame.trim()) processFrame(frame)
    }
  }
  if (buffer.trim()) processFrame(buffer)
  if (!finalResult) {
    throw new ApiError(500, 'AI plan reconstruction stream ended without a final result.')
  }
  return finalResult
}

export async function agentPatchApi(
  file: File,
  semanticSpec: AgentSemanticBuildingSpec,
  patches: AgentCriticPatchOp[],
  session: AuthSession,
  signal?: AbortSignal,
): Promise<AgentIngestResult> {
  const fd = new FormData()
  await appendFileOrStagedUpload(fd, file, session, signal)
  fd.append('semantic_spec_json', JSON.stringify(semanticSpec))
  fd.append('patches_json', JSON.stringify(patches))
  const { data } = await requestJson<AgentIngestResult>('/v1/ingest/agent/patch', {
    method: 'POST',
    headers: buildAuthHeaders(session, false),
    body: fd,
    signal,
  })
  return data
}
