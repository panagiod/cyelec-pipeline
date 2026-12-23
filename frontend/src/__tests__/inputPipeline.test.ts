import { describe, expect, it } from 'vitest'
import {
  buildFloorsFromAutoDetect,
  buildTraceExportPayload,
  resolvePrimaryAction,
  type InputStage,
} from '../state/inputPipeline'
import type { AutoDetectedBlueprintResponse, PdfPreflightResult } from '../types/cyelec'

const SAMPLE_PREFLIGHT: PdfPreflightResult = {
  filename: 'Villa-Avyana-achitectural-drawings.pdf',
  page_count: 11,
  inspected_pages: 11,
  classification: 'scanned_raster',
  vector_floor_pages: [],
  scanned_floor_pages: [11, 2, 3],
  ocr_available: true,
  pages: [
    {
      page_no: 2,
      width_pt: 1735,
      height_pt: 1185,
      vector_segments: 0,
      text_words: 0,
      is_vector: false,
      detected_scale: 100,
      title_hint: 'Page 2 (Ground Floor GF)',
      suggested_role: 'floor_plan',
      suggested_floor: 'GF',
      thumbnail_data_url: 'data:image/jpeg;base64,abc',
    },
    {
      page_no: 3,
      width_pt: 1735,
      height_pt: 1185,
      vector_segments: 0,
      text_words: 0,
      is_vector: false,
      detected_scale: 100,
      title_hint: 'Page 3 (First Floor 1F)',
      suggested_role: 'floor_plan',
      suggested_floor: '1F',
      thumbnail_data_url: 'data:image/jpeg;base64,def',
    },
  ],
  recommended_action: 'Scanned architectural PDF',
}

const SAMPLE_AUTO: AutoDetectedBlueprintResponse = {
  ocr_available: true,
  overall_coverage_pct: 97.5,
  cross_check_status: 'pass',
  detected_features: ['garage', 'lift', 'swimming_pool'],
  summary: 'Auto-detected 2 floor plans and 2 rooms',
  detected_floors: [
    {
      page_no: 2,
      floor: 'GF',
      title_hint: 'Page 2 (Ground Floor GF)',
      submain_m: 10,
      detected_scale: 100,
      mm_per_px: 34.0,
      image_width_px: 1800,
      image_height_px: 1230,
      db_px: [520, 420],
      doors_px: [
        [480, 300],
        [560, 450],
      ],
      void_polygons_px: [],
      cross_check: {
        source_footprint_m2: 35.0,
        extracted_rooms_m2: 34.6,
        footprint_coverage_pct: 98.9,
        ocr_confirmed_count: 1,
        wall_inferred_count: 0,
        voids_excluded_count: 0,
        voids_excluded_m2: 0,
        doors_detected_count: 2,
        unassigned_chambers: [],
        detected_features: ['swimming_pool'],
        printed_max_span_m: 23.65,
        measured_footprint_span_m: 23.2,
        scale_deviation_pct: 1.9,
        scale_verified: true,
        status: 'pass',
        notes: [],
      },
      rooms: [
        {
          label: 'LIVING ROOM',
          room_type: 'living_room',
          x0_px: 400,
          y0_px: 300,
          x1_px: 600,
          y1_px: 450,
          polygon_px: [
            [400, 300],
            [600, 300],
            [600, 390],
            [520, 390],
            [520, 450],
            [400, 450],
          ],
          source: 'ocr_wall',
          area_m2: 34.6,
          confidence: 0.91,
        },
      ],
    },
    {
      page_no: 3,
      floor: '1F',
      title_hint: 'Page 3 (First Floor 1F)',
      submain_m: 16,
      detected_scale: 100,
      mm_per_px: 34.0,
      image_width_px: 1800,
      image_height_px: 1230,
      db_px: [500, 410],
      doors_px: [[460, 310]],
      void_polygons_px: [
        [
          [620, 310],
          [720, 310],
          [720, 420],
          [620, 420],
        ],
      ],
      rooms: [
        {
          label: 'MASTER BEDROOM',
          room_type: 'master_bedroom',
          x0_px: 420,
          y0_px: 310,
          x1_px: 610,
          y1_px: 450,
          source: 'ocr_wall',
          area_m2: 30.7,
          confidence: 0.93,
        },
      ],
    },
  ],
}

describe('Input Pipeline State Machine', () => {
  it('blocks premature solve clicks while PDF preflight or OCR auto-detect is in flight', () => {
    const file = new File(['%PDF'], 'Villa-Avyana.pdf', { type: 'application/pdf' })
    const inspecting: InputStage = { kind: 'inspecting_pdf', file }
    const detecting: InputStage = {
      kind: 'pdf_scanned_auto_detecting',
      file,
      preflight: SAMPLE_PREFLIGHT,
    }

    expect(resolvePrimaryAction(inspecting, false)).toEqual({
      action: 'busy_wait',
      disabled: true,
      labelKey: 'inspectingPdfBtn',
    })
    expect(resolvePrimaryAction(detecting, false)).toEqual({
      action: 'busy_wait',
      disabled: true,
      labelKey: 'autoDetectingPdfBtn',
    })
  })

  it('NEVER routes scanned PDFs to raw CAD solve — routes to Blueprint Review or Confirmed Blueprint Solve', () => {
    const file = new File(['%PDF'], 'Villa-Avyana.pdf', { type: 'application/pdf' })

    // No rooms yet -> opens Blueprint Review modal
    const emptyFloors = buildFloorsFromAutoDetect(SAMPLE_PREFLIGHT, {
      ocr_available: false,
      detected_floors: [],
      summary: '',
    })
    const emptyStage: InputStage = {
      kind: 'pdf_scanned_review',
      file,
      preflight: SAMPLE_PREFLIGHT,
      floors: emptyFloors.floors,
      activePageNo: emptyFloors.activePageNo,
      summary: '',
      ocrAvailable: false,
    }
    expect(resolvePrimaryAction(emptyStage, false).action).toBe('open_blueprint_review')

    // OCR-detected rooms ready -> exports traced DXFs with exact L-shaped polygons & doorways
    const autoFloors = buildFloorsFromAutoDetect(SAMPLE_PREFLIGHT, SAMPLE_AUTO)
    const readyStage: InputStage = {
      kind: 'pdf_scanned_review',
      file,
      preflight: SAMPLE_PREFLIGHT,
      floors: autoFloors.floors,
      activePageNo: autoFloors.activePageNo,
      summary: SAMPLE_AUTO.summary,
      ocrAvailable: true,
      overallCoveragePct: SAMPLE_AUTO.overall_coverage_pct,
      crossCheckStatus: SAMPLE_AUTO.cross_check_status,
      detectedFeatures: SAMPLE_AUTO.detected_features,
    }
    const action = resolvePrimaryAction(readyStage, false)
    expect(action.action).toBe('solve_confirmed_blueprint')
    expect(action.roomCount).toBe(2)

    const payload = buildTraceExportPayload(file.name, autoFloors.floors)
    expect(payload).not.toBeNull()
    expect(payload?.floors.map((f) => f.floor)).toEqual(['GF', '1F'])
    expect(payload?.floors[0]?.rooms[0]?.label).toBe('LIVING ROOM')
    // Preserves all 6 vertices of the wall-hugging L-shaped polygon + 2 doorways
    expect(payload?.floors[0]?.rooms[0]?.polygon_mm).toHaveLength(6)
    expect(payload?.floors[0]?.doors_mm).toHaveLength(2)
    // Falls back cleanly to 4-corner rect when polygon_px is omitted
    expect(payload?.floors[1]?.rooms[0]?.polygon_mm).toHaveLength(4)
  })

  it('locks primary CTA during AI reconstruction and unlocks Approve & Generate in agent_review', () => {
    const file = new File(['%PDF'], 'messy_villa.pdf', { type: 'application/pdf' })
    const reconstructing: InputStage = {
      kind: 'agent_reconstructing',
      file,
      stepMessage: 'Extracting walls and fixtures…',
      progressPct: 45,
    }
    expect(resolvePrimaryAction(reconstructing, false)).toEqual({
      action: 'busy_wait',
      disabled: true,
      labelKey: 'agentReconstructingBtn',
    })

    const reviewStage: InputStage = {
      kind: 'agent_review',
      file,
      activeFloor: 'GF',
      viewMode: 'overlay',
      result: {
        building: {
          project_name: 'Messy Villa',
          total_floor_area_m2: 142.5,
          rooms: [
            { id: 'R1', raw_label: 'LIVING', normalized_type: 'living_room', floor: 'GF', area_m2: 40 },
            { id: 'R2', raw_label: 'BATH', normalized_type: 'bathroom', floor: 'GF', area_m2: 8 },
          ],
        },
        semantic_spec: {
          project_name: 'Messy Villa',
          building_type: 'independent_house',
          floors: [
            {
              floor: 'GF',
              page_index: 0,
              crop_norm: [0, 0, 1000, 1000],
              rooms: [],
            },
          ],
        },
        flags: [],
        overlays: [],
        recreated_dxf_text: '',
        recreated_dxf_filename: 'messy_villa_arch_clean.dxf',
        needs_review: false,
        provenance: {
          provider: 'vertex_ai:europe-west1',
          models_used: ['gemini-2.5-flash'],
          escalated: false,
          critic_rounds_run: 1,
          mean_wall_alignment_pct: 91.4,
          total_input_tokens: 5000,
          total_output_tokens: 800,
          est_cost_usd: 0.0035,
          elapsed_ms: 4200,
          usage: [],
          rejected_views: [],
        },
      },
    }

    expect(resolvePrimaryAction(reviewStage, false, false)).toEqual({
      action: 'solve_agent_building',
      disabled: false,
      labelKey: 'approveAgentPlanBtn',
      roomCount: 2,
    })
    expect(resolvePrimaryAction(reviewStage, false, true)).toEqual({
      action: 'solve_agent_building',
      disabled: false,
      labelKey: 'runSolveBtn',
      roomCount: 2,
    })
  })
})

