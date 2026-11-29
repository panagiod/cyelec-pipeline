import type {
  AuthSession,
  AutoDetectedBlueprintResponse,
  BenchmarkId,
  DxfLayerInfo,
  EngineeringFormState,
  ExportedFloorDxf,
  FloorRowSpec,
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
  phaseOverrides: Record<string, string>,
  groupingOverrides: Record<string, number>,
  anchorOverrides: Partial<Record<'db' | 'meter' | 'earth' | 'telecom', [number, number]>>,
) {
  const numOrUndef = (v: string): number | undefined => {
    const n = Number.parseFloat(v)
    return Number.isFinite(n) ? n : undefined
  }

  const circuitOverrides: Record<string, Record<string, unknown>> = {}
  const allCids = new Set([...Object.keys(phaseOverrides), ...Object.keys(groupingOverrides)])
  for (const cid of allCids) {
    const entry: Record<string, unknown> = { circuit_id: cid }
    if (phaseOverrides[cid]) entry.phase = phaseOverrides[cid]
    if (groupingOverrides[cid] !== undefined) {
      entry.grouping_count = Math.max(1, Math.round(groupingOverrides[cid]))
    }
    circuitOverrides[cid] = entry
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
    report_language: form.reportLanguage,
    apply_corridor_grouping: form.applyCorridorCg,
    tender_boq_blank_rates: form.tenderBlankRates,
    circuit_overrides: circuitOverrides,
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
      hvac_mode: form.hvacMode,
      vrv_outdoor_kw: vrvKw && vrvKw > 0 ? vrvKw : 5.5,
      ev_charger_kw: evKw !== undefined && evKw >= 0 ? evKw : null,
      battery_storage_kwh: bessKwh !== undefined && bessKwh >= 0 ? bessKwh : 0,
      include_eps_backup: form.includeEpsBackup,
      include_pool: form.includePool,
      include_knx: form.includeKnx,
      include_electric_shutters: form.includeElectricShutters,
      include_elv: form.includeElv,
      include_smoke_detectors: form.includeSmokeDetectors,
      include_kitchen_fcus: form.includeKitchenFcus,
      include_water_pumps: form.includeWaterPumps,
      include_gate_motor: form.includeGateMotor,
      include_site_works: form.includeSiteWorks,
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

  return overrides
}

export async function inspectDxfLayersApi(
  file: File,
  session: AuthSession,
  signal?: AbortSignal,
): Promise<DxfLayerInfo[]> {
  const fd = new FormData()
  fd.append('file', file)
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
  fd.append('file', file)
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
  fd.append('file', file)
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
  fd.append('file', file)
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
): Promise<ExportedFloorDxf[]> {
  const fd = new FormData()
  fd.append('file', file)
  fd.append('pages_json', JSON.stringify(specs))
  const { data } = await requestJson<{ floors: ExportedFloorDxf[] }>('/v1/pdf/extract-floors-dxf', {
    method: 'POST',
    headers: buildAuthHeaders(session, false),
    body: fd,
  })
  return data.floors
}

export async function exportTracedDxfApi(
  payload: Record<string, unknown>,
  session: AuthSession,
): Promise<ExportedFloorDxf[]> {
  const { data } = await requestJson<{ floors: ExportedFloorDxf[] }>('/v1/trace/export-dxf', {
    method: 'POST',
    headers: buildAuthHeaders(session, true),
    body: JSON.stringify(payload),
  })
  return data.floors
}

export async function solveBenchmarkApi(
  template: BenchmarkId,
  overrides: Record<string, unknown>,
  session: AuthSession,
  signal?: AbortSignal,
): Promise<{ data: SolvePreviewEnvelope; processTimeMs: string }> {
  return requestJson<SolvePreviewEnvelope>(`/v1/solve/benchmark/${template}`, {
    method: 'POST',
    headers: buildAuthHeaders(session, true),
    body: JSON.stringify(overrides),
    signal,
  })
}

export async function solveCadFilesApi(
  files: File[],
  floorRows: FloorRowSpec[],
  layerChoices: Record<string, string>,
  overrides: Record<string, unknown>,
  session: AuthSession,
  signal?: AbortSignal,
): Promise<{ data: SolvePreviewEnvelope; processTimeMs: string }> {
  const fd = new FormData()
  const layerMapping = Object.fromEntries(
    Object.entries(layerChoices).filter(([, role]) => role && role !== 'auto'),
  )
  if (files.length > 1) {
    for (const fl of files) fd.append('files', fl)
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
    return requestJson<SolvePreviewEnvelope>('/v1/solve/dxf/multifloor', {
      method: 'POST',
      headers: buildAuthHeaders(session, false),
      body: fd,
      signal,
    })
  }

  fd.append('file', files[0])
  fd.append('overrides_json', JSON.stringify(overrides))
  if (Object.keys(layerMapping).length > 0) {
    fd.append('layer_mapping_json', JSON.stringify(layerMapping))
  }
  return requestJson<SolvePreviewEnvelope>('/v1/solve/dxf/preview', {
    method: 'POST',
    headers: buildAuthHeaders(session, false),
    body: fd,
    signal,
  })
}

export async function downloadBundleApi(
  mode: { kind: 'benchmark'; template: BenchmarkId } | { kind: 'cad'; files: File[]; floorRows: FloorRowSpec[]; layerChoices: Record<string, string> },
  overrides: Record<string, unknown>,
  session: AuthSession,
): Promise<Blob> {
  let resp: Response
  if (mode.kind === 'benchmark') {
    resp = await fetch(`/v1/solve/benchmark/${mode.template}/bundle`, {
      method: 'POST',
      headers: buildAuthHeaders(session, true),
      body: JSON.stringify(overrides),
    })
  } else if (mode.files.length > 1) {
    const fd = new FormData()
    for (const fl of mode.files) fd.append('files', fl)
    fd.append('floors_json', JSON.stringify(mode.floorRows.map((r, i) => r.floor || `${i}F`)))
    const submains: Record<string, number> = {}
    mode.floorRows.forEach((r, i) => {
      submains[r.floor || `${i}F`] = r.submainM || 10
    })
    fd.append('submain_lengths_json', JSON.stringify(submains))
    fd.append('overrides_json', JSON.stringify(overrides))
    resp = await fetch('/v1/solve/dxf/multifloor/bundle', {
      method: 'POST',
      headers: buildAuthHeaders(session, false),
      body: fd,
    })
  } else {
    const fd = new FormData()
    fd.append('file', mode.files[0])
    fd.append('overrides_json', JSON.stringify(overrides))
    resp = await fetch('/v1/solve/dxf/bundle', {
      method: 'POST',
      headers: buildAuthHeaders(session, false),
      body: fd,
    })
  }
  if (!resp.ok) throw new ApiError(resp.status, await parseErrorDetail(resp))
  return resp.blob()
}
