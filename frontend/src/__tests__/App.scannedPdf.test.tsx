import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { App } from '../App'
import type { CyElecBootstrapConfig } from '../types/cyelec'

const TEST_CFG: CyElecBootstrapConfig = {
  uiLang: 'en',
  version: '0.2.0',
  showApiDocs: true,
  ifcAvailable: false,
  dwgAvailable: true,
  ocrAvailable: true,
  authRequired: false,
  inviteCodeRequired: false,
  guideTabHtml: '<p>Guide</p>',
}

function makeMockSolveResponse() {
  return new Response(
    JSON.stringify({
      tenant_id: 'anonymous',
      result: {
        design: {
          building: { project_name: 'Demo', building_type: 'independent_house', total_floor_area_m2: 120, rooms: [] },
          provenance: { input_sha256: 'abc123def4567890' },
          eac_compliance: { recommended_supply_tier: '3x60A', total_diversified_kva: 24.5, total_connected_kva: 35.0 },
          phase_balance: { imbalance_pct: 0.2, phase_currents_a: { L1: 35, L2: 35, L3: 35 } },
          circuits: [],
          review_flags: [],
          boq: { items: [], subtotal_eur: 10000, vat_rate: 0.19, vat_eur: 1900, grand_total_eur: 11900 },
        },
        spatial: { total_conduit_m: 420, devices: [] },
      },
      floorplan_svg: '<svg/>',
      lighting_svg: '<svg/>',
      lighting_heatmap_svg: '<svg/>',
      power_svg: '<svg/>',
      elv_svg: '<svg/>',
      site_svg: '<svg/>',
      sld_svg: '<svg/>',
      riser_svg: '<svg/>',
      selectivity_svg: '<svg/>',
      boards_svg: '<svg/>',
      details_svg: '<svg/>',
    }),
    { status: 200, headers: { 'Content-Type': 'application/json', 'X-Process-Time-Ms': '42' } },
  )
}

describe('Scanned PDF real-user regression (never hits /v1/solve/dxf/preview 422)', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('uploading a scanned PDF auto-detects floors, opens Blueprint Review, and clicking Run Solve NEVER sends the raw PDF to /v1/solve/dxf/preview', async () => {
    const calledUrls: string[] = []
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      calledUrls.push(url)
      if (url.includes('/v1/solve/benchmark/')) return makeMockSolveResponse()
      if (url.includes('/v1/pdf/preflight')) {
        return new Response(
          JSON.stringify({
            filename: 'Villa-Avyana-achitectural-drawings.pdf',
            page_count: 11,
            inspected_pages: 11,
            classification: 'scanned_raster',
            vector_floor_pages: [],
            scanned_floor_pages: [2],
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
                thumbnail_data_url: 'data:image/jpeg;base64,AA==',
              },
            ],
            recommended_action: 'Scanned PDF',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      if (url.includes('/v1/pdf/auto-detect')) {
        return new Response(
          JSON.stringify({
            ocr_available: true,
            overall_coverage_pct: 98.0,
            cross_check_status: 'pass',
            detected_features: ['swimming_pool', 'lift'],
            cross_check_notes: [],
            summary: 'Analyzed 1 floor, 1 wall-aligned room (98% coverage)',
            detected_floors: [
              {
                page_no: 2,
                floor: 'GF',
                title_hint: 'Page 2 (Ground Floor GF)',
                submain_m: 10,
                detected_scale: 100,
                mm_per_px: 34,
                image_width_px: 1800,
                image_height_px: 1230,
                db_px: [500, 400],
                doors_px: [[450, 300]],
                void_polygons_px: [],
                cross_check: {
                  source_footprint_m2: 35.3,
                  extracted_rooms_m2: 34.6,
                  footprint_coverage_pct: 98.0,
                  ocr_confirmed_count: 1,
                  wall_inferred_count: 0,
                  voids_excluded_count: 0,
                  voids_excluded_m2: 0,
                  doors_detected_count: 1,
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
                    label: 'LIVING',
                    room_type: 'living_room',
                    x0_px: 400,
                    y0_px: 300,
                    x1_px: 600,
                    y1_px: 450,
                    polygon_px: [
                      [400, 300],
                      [600, 300],
                      [600, 450],
                      [400, 450],
                    ],
                    source: 'ocr_wall',
                    area_m2: 34.6,
                    confidence: 0.9,
                  },
                ],
              },
            ],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      if (url.includes('/v1/pdf/page-image')) {
        return new Response(
          JSON.stringify({
            page_no: 2,
            width_px: 1800,
            height_px: 1230,
            image_data_url: 'data:image/jpeg;base64,AA==',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      if (url.includes('/v1/trace/export-dxf')) {
        return new Response(
          JSON.stringify({
            floors: [
              {
                floor: 'GF',
                filename: 'Villa_GF.dxf',
                submain_m: 10,
                room_count: 1,
                total_area_m2: 34.6,
                dxf_text: '0\nSECTION\n2\nHEADER\n0\nENDSEC\n0\nEOF\n',
              },
            ],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      if (url.includes('/v1/solve/dxf/preview')) {
        return makeMockSolveResponse()
      }
      throw new Error(`Unexpected fetch URL: ${url}`)
    })

    render(<App initialConfig={TEST_CFG} />)

    const fileInput = document.getElementById('dxfFile') as HTMLInputElement
    const pdfFile = new File(['%PDF-1.4 scanned'], 'Villa-Avyana-achitectural-drawings.pdf', {
      type: 'application/pdf',
    })
    fireEvent.change(fileInput, { target: { files: [pdfFile] } })

    // Immediately clicking #btnRunSolve while inspecting MUST NOT send raw PDF to /v1/solve/dxf/preview
    const runBtn = document.getElementById('btnRunSolve') as HTMLButtonElement
    expect(runBtn.disabled).toBe(true)
    fireEvent.click(runBtn)

    // Blueprint Review modal opens automatically with Cross-Check badge & auto-enabled Swimming Pool
    await waitFor(() => {
      expect(document.getElementById('pdfTracerModal')).toBeInTheDocument()
      expect(document.getElementById('tracerCrossCheckBadge')).toBeInTheDocument()
      expect(document.getElementById('floorCrossCheckCard')).toBeInTheDocument()
    })
    const poolChk = document.getElementById('includePool') as HTMLInputElement | null
    if (poolChk) expect(poolChk.checked).toBe(true)
    expect(calledUrls.filter((u) => u.includes('/v1/solve/dxf/preview'))).toHaveLength(0)

    // Close modal and click primary #btnRunSolve in sidebar -> exports clean DXF first, THEN solves!
    fireEvent.click(screen.getByText('Close (Esc)'))
    await waitFor(() => {
      expect(document.getElementById('pdfTracerModal')).not.toBeInTheDocument()
    })
    fireEvent.click(document.getElementById('btnRunSolve') as HTMLButtonElement)

    await waitFor(() => {
      expect(calledUrls.some((u) => u.includes('/v1/trace/export-dxf'))).toBe(true)
      expect(calledUrls.some((u) => u.includes('/v1/solve/dxf/preview'))).toBe(true)
    })
    expect(calledUrls.findIndex((u) => u.includes('/v1/trace/export-dxf'))).toBeLessThan(
      calledUrls.findIndex((u) => u.includes('/v1/solve/dxf/preview')),
    )

    // Default Floorplan CAD view shows Cross-Check bar immediately; toggle side-by-side comparison!
    await waitFor(() => {
      expect(document.getElementById('sourceCrossCheckBar')).toBeInTheDocument()
      expect(document.getElementById('btnToggleSourceCompare')).toBeInTheDocument()
    })
    fireEvent.click(document.getElementById('btnToggleSourceCompare') as HTMLButtonElement)
    await waitFor(() => {
      expect(document.getElementById('sourceCompareSplit')).toBeInTheDocument()
    })
  })
})
