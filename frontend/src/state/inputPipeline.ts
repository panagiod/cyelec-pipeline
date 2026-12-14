import type {
  AgentIngestResult,
  AutoDetectedBlueprintResponse,
  BenchmarkId,
  DxfLayerInfo,
  FloorRowSpec,
  PdfPreflightResult,
  TracedFloorState,
  TracedRoomBox,
  VectorPagePick,
} from '../types/cyelec'

/**
 * Exhaustive discriminated union governing the entire Upload -> Inspect -> Digitize -> Solve
 * lifecycle. Eliminates conflicting global variables and guarantees that a scanned raster PDF
 * can NEVER be sent blindly to `/v1/solve/dxf/preview` for an HTTP 422 crash.
 */
export interface SavedBlueprintReviewSnapshot {
  file: File
  preflight: PdfPreflightResult
  floors: Record<number, TracedFloorState>
  activePageNo: number
  summary: string
  ocrAvailable: boolean
  overallCoveragePct?: number
  crossCheckStatus?: 'pass' | 'review' | 'incomplete'
  detectedFeatures?: string[]
  crossCheckNotes?: string[]
}

export type AgentReviewViewMode = 'original' | 'overlay' | 'clean_cad'

export type InputStage =
  | { kind: 'benchmark'; template: BenchmarkId }
  | { kind: 'inspecting_pdf'; file: File }
  | {
      kind: 'cad_ready'
      files: File[]
      layers: DxfLayerInfo[]
      layerChoices: Record<string, string>
      floorRows: FloorRowSpec[]
    }
  | { kind: 'pdf_vector_single'; file: File; preflight: PdfPreflightResult }
  | {
      kind: 'pdf_vector_multipage'
      file: File
      preflight: PdfPreflightResult
      picks: VectorPagePick[]
    }
  | { kind: 'pdf_scanned_auto_detecting'; file: File; preflight: PdfPreflightResult }
  | ({ kind: 'pdf_scanned_review' } & SavedBlueprintReviewSnapshot)
  | {
      kind: 'agent_reconstructing'
      file: File
      stepMessage: string
      progressPct: number
    }
  | {
      kind: 'agent_review'
      file: File
      result: AgentIngestResult
      activeFloor: string
      viewMode: AgentReviewViewMode
    }
  | {
      kind: 'traced_cad_ready'
      files: File[]
      floorRows: FloorRowSpec[]
      sourcePdfName: string
      roomCount: number
      savedReview?: SavedBlueprintReviewSnapshot
    }
  | {
      kind: 'saved_revision'
      projectId: string
      projectName: string
      revisionNumber: number
      building: Record<string, unknown>
    }
  | { kind: 'pdf_error'; file: File; message: string; retryable?: boolean }

export type PrimaryActionKind =
  | 'busy_wait'
  | 'solve_benchmark'
  | 'solve_cad'
  | 'solve_vector_pdf'
  | 'solve_building'
  | 'solve_agent_building'
  | 'extract_multipage_vector_pdf'
  | 'open_blueprint_review'
  | 'solve_confirmed_blueprint'
  | 'retry_pdf_inspect'

export interface PrimaryActionSpec {
  action: PrimaryActionKind
  disabled: boolean
  labelKey:
    | 'runSolveBtn'
    | 'generatePlansBtn'
    | 'inspectingPdfBtn'
    | 'autoDetectingPdfBtn'
    | 'agentReconstructingBtn'
    | 'approveAgentPlanBtn'
    | 'extractFloorsSolveBtn'
    | 'openBlueprintReviewBtn'
    | 'solveBlueprintBtn'
    | 'retryInspectBtn'
  roomCount?: number
}

export function countTracedRooms(floors: Record<number, TracedFloorState>): number {
  return Object.values(floors).reduce((acc, fl) => acc + fl.rooms.length, 0)
}

export function getCalibratedFloorsWithRooms(
  floors: Record<number, TracedFloorState>,
): TracedFloorState[] {
  return Object.values(floors)
    .filter((fl) => fl.rooms.length > 0 && fl.mmPerPx !== null && fl.mmPerPx > 0)
    .sort((a, b) => a.pageNo - b.pageNo)
}

/**
 * Pure deterministic resolver for the main primary CTA button (`#btnRunSolve`).
 * Guarantees that clicking the primary CTA ALWAYS performs the safe, valid next step for the
 * current input stage — never blindly firing `/v1/solve/dxf/preview` on a scanned PDF.
 */
export function resolvePrimaryAction(
  stage: InputStage,
  isSolving: boolean,
  hasSolvedCurrentUpload = true,
): PrimaryActionSpec {
  if (isSolving) {
    return { action: 'busy_wait', disabled: true, labelKey: 'runSolveBtn' }
  }
  switch (stage.kind) {
    case 'benchmark':
      return { action: 'solve_benchmark', disabled: false, labelKey: 'runSolveBtn' }
    case 'saved_revision':
      return { action: 'solve_building', disabled: false, labelKey: 'runSolveBtn' }
    case 'inspecting_pdf':
      return { action: 'busy_wait', disabled: true, labelKey: 'inspectingPdfBtn' }
    case 'pdf_scanned_auto_detecting':
      return { action: 'busy_wait', disabled: true, labelKey: 'autoDetectingPdfBtn' }
    case 'agent_reconstructing':
      return { action: 'busy_wait', disabled: true, labelKey: 'agentReconstructingBtn' }
    case 'agent_review':
      return {
        action: 'solve_agent_building',
        disabled: false,
        labelKey: hasSolvedCurrentUpload ? 'runSolveBtn' : 'approveAgentPlanBtn',
        roomCount: stage.result.building.rooms?.length ?? 0,
      }
    case 'cad_ready':
    case 'traced_cad_ready':
      return {
        action: 'solve_cad',
        disabled: false,
        labelKey: hasSolvedCurrentUpload ? 'runSolveBtn' : 'generatePlansBtn',
      }
    case 'pdf_vector_single':
      return {
        action: 'solve_vector_pdf',
        disabled: false,
        labelKey: hasSolvedCurrentUpload ? 'runSolveBtn' : 'generatePlansBtn',
      }
    case 'pdf_vector_multipage':
      return {
        action: 'extract_multipage_vector_pdf',
        disabled: !stage.picks.some((p) => p.selected),
        labelKey: 'extractFloorsSolveBtn',
      }
    case 'pdf_scanned_review': {
      const ready = getCalibratedFloorsWithRooms(stage.floors)
      const count = ready.reduce((sum, fl) => sum + fl.rooms.length, 0)
      if (count > 0) {
        return {
          action: 'solve_confirmed_blueprint',
          disabled: false,
          labelKey: 'solveBlueprintBtn',
          roomCount: count,
        }
      }
      return {
        action: 'open_blueprint_review',
        disabled: false,
        labelKey: 'openBlueprintReviewBtn',
      }
    }
    case 'pdf_error':
      return {
        action: 'retry_pdf_inspect',
        disabled: stage.retryable === false,
        labelKey: 'retryInspectBtn',
      }
  }
}

export function buildFloorsFromAutoDetect(
  preflight: PdfPreflightResult,
  auto: AutoDetectedBlueprintResponse,
): { floors: Record<number, TracedFloorState>; activePageNo: number } {
  const floors: Record<number, TracedFloorState> = {}

  for (const pg of preflight.pages) {
    floors[pg.page_no] = {
      pageNo: pg.page_no,
      floor: pg.suggested_floor || 'GF',
      titleHint: pg.title_hint || `Page ${pg.page_no}`,
      submainM: pg.suggested_floor === 'B1' ? 6 : pg.suggested_floor === '1F' ? 16 : 10,
      widthPt: pg.width_pt,
      mmPerPx: null,
      calLine: null,
      dbPx: null,
      doorsPx: [],
      voidPolygonsPx: [],
      crossCheck: null,
      rooms: [],
    }
  }

  for (const det of auto.detected_floors) {
    const rooms: TracedRoomBox[] = det.rooms.map((r, idx) => ({
      id: `ocr_${det.page_no}_${idx}_${Math.round(r.x0_px)}`,
      label: r.label,
      roomType: r.room_type,
      x0Px: r.x0_px,
      y0Px: r.y0_px,
      x1Px: r.x1_px,
      y1Px: r.y1_px,
      polygonPx: r.polygon_px && r.polygon_px.length >= 3 ? r.polygon_px : undefined,
      areaM2: r.area_m2,
      source: r.source ?? 'ocr_auto',
      confidence: r.confidence,
    }))
    floors[det.page_no] = {
      pageNo: det.page_no,
      floor: det.floor,
      titleHint: det.title_hint,
      submainM: det.submain_m,
      widthPt: floors[det.page_no]?.widthPt ?? 1735.0,
      imageWidthPx: det.image_width_px,
      imageHeightPx: det.image_height_px,
      mmPerPx: det.mm_per_px,
      calLine: null,
      dbPx: det.db_px ? { x: det.db_px[0], y: det.db_px[1] } : null,
      doorsPx: det.doors_px ?? [],
      voidPolygonsPx: det.void_polygons_px ?? [],
      crossCheck: det.cross_check ?? null,
      rooms,
    }
  }

  const preferredFloor =
    auto.detected_floors.find((f) => f.floor === 'GF') ??
    auto.detected_floors[0] ??
    preflight.pages.find((p) => p.suggested_role === 'floor_plan') ??
    preflight.pages[Math.min(1, preflight.pages.length - 1)]

  return {
    floors,
    activePageNo: preferredFloor
      ? 'page_no' in preferredFloor
        ? preferredFloor.page_no
        : 1
      : 1,
  }
}

export function buildTraceExportPayload(
  sourceFilename: string,
  floors: Record<number, TracedFloorState>,
) {
  const ready = getCalibratedFloorsWithRooms(floors)
  if (ready.length === 0) {
    return null
  }
  const orderRank: Record<string, number> = { B2: 0, B1: 1, GF: 2, '1F': 3, '2F': 4, '3F': 5 }
  ready.sort((a, b) => (orderRank[a.floor] ?? 9) - (orderRank[b.floor] ?? 9) || a.pageNo - b.pageNo)

  const projectName =
    sourceFilename
      .replace(/\.pdf$/i, '')
      .replace(/[_-]+/g, ' ')
      .trim() || 'Traced Blueprint Project'

  return {
    project_name: projectName,
    building_type: 'independent_house',
    floors: ready.map((fl) => {
      const mm = fl.mmPerPx as number
      const allPts: Array<[number, number]> = []
      for (const r of fl.rooms) {
        if (r.polygonPx && r.polygonPx.length >= 3) {
          for (const pt of r.polygonPx) allPts.push(pt)
        } else {
          allPts.push([r.x0Px, r.y0Px], [r.x1Px, r.y1Px])
        }
      }
      const minX = Math.min(...allPts.map((p) => p[0]))
      const maxY = Math.max(...allPts.map((p) => p[1]))
      const toMm = (px: number, py: number): [number, number] => [
        Math.round((px - minX) * mm),
        Math.round((maxY - py) * mm),
      ]
      return {
        floor: fl.floor,
        submain_m: fl.submainM,
        ceiling_height_mm: 3000,
        db_location_mm: fl.dbPx ? toMm(fl.dbPx.x, fl.dbPx.y) : null,
        doors_mm: (fl.doorsPx ?? []).slice(0, 60).map(([dx, dy]) => toMm(dx, dy)),
        rooms: fl.rooms.map((r) => {
          if (r.polygonPx && r.polygonPx.length >= 3) {
            return {
              label: r.label,
              room_type: r.roomType,
              polygon_mm: r.polygonPx.slice(0, 64).map(([px, py]) => toMm(px, py)),
            }
          }
          const x0 = Math.min(r.x0Px, r.x1Px)
          const y0 = Math.min(r.y0Px, r.y1Px)
          const x1 = Math.max(r.x0Px, r.x1Px)
          const y1 = Math.max(r.y0Px, r.y1Px)
          return {
            label: r.label,
            room_type: r.roomType,
            polygon_mm: [toMm(x0, y1), toMm(x1, y1), toMm(x1, y0), toMm(x0, y0)],
          }
        }),
      }
    }),
  }
}
