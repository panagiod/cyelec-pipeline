import { fireEvent, render, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { App } from '../App'
import { resolvePrimaryAction, type InputStage } from '../state/inputPipeline'
import type { CyElecBootstrapConfig } from '../types/cyelec'

const TEST_CFG: CyElecBootstrapConfig = {
  uiLang: 'en',
  version: '0.2.0',
  showApiDocs: true,
  ifcAvailable: true,
  dwgAvailable: true,
  ocrAvailable: true,
  authRequired: false,
  inviteCodeRequired: false,
  guideTabHtml: '<p>Guide</p>',
}

function makeSolveResp(projectName: string, areaM2: number, rooms: number) {
  return new Response(
    JSON.stringify({
      tenant_id: 'anonymous',
      result: {
        design: {
          building: {
            project_name: projectName,
            building_type: 'independent_house',
            total_floor_area_m2: areaM2,
            rooms: Array.from({ length: rooms }, (_, i) => ({
              id: `R${i + 1}`,
              raw_label: `ROOM ${i + 1}`,
              normalized_type: 'living_room',
              floor: 'GF',
              area_m2: areaM2 / Math.max(1, rooms),
              ceiling_height_mm: 2900,
              is_wet_room: false,
              is_outdoor: false,
            })),
          },
          provenance: { input_sha256: `${projectName.toLowerCase().replace(/\s+/g, '')}1234567890` },
          eac_compliance: {
            recommended_supply_tier: '3x60A',
            total_diversified_kva: 24.5,
            total_connected_kva: 35.0,
          },
          phase_balance: { imbalance_pct: 0.4, phase_currents_a: { L1: 35, L2: 35, L3: 35 } },
          circuits: [],
          review_flags: [],
          boq: { items: [], subtotal_eur: 12000, vat_rate: 0.19, vat_eur: 2280, grand_total_eur: 14280 },
        },
        spatial: { total_conduit_m: 420, devices: [] },
      },
      floorplan_svg: `<svg data-project="${projectName}"/>`,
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
    { status: 200, headers: { 'Content-Type': 'application/json', 'X-Process-Time-Ms': '45' } },
  )
}

describe('End-to-End Workflow Gap Regression Suite', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('rejects unsupported file extensions (.docx) cleanly without entering cad_ready and clears input value', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      if (url.includes('/v1/solve/benchmark/')) return makeSolveResp('3-Bed Cyprus Apartment', 120, 11)
      throw new Error(`Unexpected fetch URL: ${url}`)
    })

    render(<App initialConfig={TEST_CFG} />)
    await waitFor(() => expect(document.getElementById('demoStrip')).toBeInTheDocument())

    const fileInput = document.getElementById('dxfFile') as HTMLInputElement
    const badFile = new File(['PK dummy'], 'contract.docx', { type: 'application/octet-stream' })
    fireEvent.change(fileInput, { target: { files: [badFile] } })

    await waitFor(() => {
      expect(document.getElementById('cadPreflightAlert')).toBeInTheDocument()
      expect(document.getElementById('cadPreflightAlert')?.textContent).toContain('Unsupported')
      expect(document.getElementById('cadPreflightAlert')?.textContent).toContain('contract.docx')
    })

    // Generate button must not be shown on unsupported upload, and input value must be cleared
    expect(document.getElementById('btnGenerateUploadedPlan')).not.toBeInTheDocument()
    expect(fileInput.value).toBe('')
  })

  it('routes PNG floorplan uploads through /v1/pdf/combine -> /v1/pdf/preflight -> /v1/pdf/auto-detect', async () => {
    const calledUrls: string[] = []
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      calledUrls.push(url)
      if (url.includes('/v1/solve/benchmark/')) return makeSolveResp('3-Bed Cyprus Apartment', 120, 11)
      if (url.includes('/v1/pdf/combine')) {
        return new Response('%PDF-1.4 mock', {
          status: 200,
          headers: { 'Content-Type': 'application/pdf' },
        })
      }
      if (url.includes('/v1/uploads/init')) {
        return new Response(
          JSON.stringify({
            upload_id: 'stg_img_1',
            tenant_id: 'anonymous',
            filename: 'floorplan_gf.pdf',
            mode: 'local_chunked',
            upload_url: '/v1/uploads/stg_img_1/chunk',
            method: 'PUT',
            headers: {},
            chunk_size_bytes: 1024 * 1024,
            max_bytes: 100 * 1024 * 1024,
            expires_in_seconds: 600,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      if (url.includes('/v1/pdf/preflight')) {
        return new Response(
          JSON.stringify({
            filename: 'floorplan_gf.pdf',
            page_count: 1,
            classification: 'scanned_raster',
            vector_floor_pages: [],
            scanned_floor_pages: [1],
            ocr_available: true,
            recommended_action: 'Scanned plan detected.',
            pages: [
              {
                page_no: 1,
                width_pt: 1190,
                height_pt: 842,
                vector_segments: 0,
                has_raster_images: true,
                is_vector_floor: false,
                suggested_floor: 'GF',
                title_hint: 'Ground Floor',
                thumbnail_data_url: 'data:image/png;base64,iVBORw0KGgo=',
              },
            ],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      if (url.includes('/v1/pdf/auto-detect')) {
        return new Response(
          JSON.stringify({
            ocr_available: true,
            detected_floors: [],
            summary: '1 scanned floor ready for calibration',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      if (url.includes('/v1/pdf/page-image')) {
        return new Response(
          JSON.stringify({
            page_no: 1,
            width_px: 1200,
            height_px: 900,
            image_data_url: 'data:image/png;base64,iVBORw0KGgo=',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      throw new Error(`Unexpected fetch URL: ${url}`)
    })

    render(<App initialConfig={TEST_CFG} />)
    await waitFor(() => expect(document.getElementById('demoStrip')).toBeInTheDocument())

    const fileInput = document.getElementById('dxfFile') as HTMLInputElement
    const pngFile = new File([new Uint8Array([137, 80, 78, 71])], 'floorplan_gf.png', {
      type: 'image/png',
    })
    fireEvent.change(fileInput, { target: { files: [pngFile] } })

    await waitFor(() => {
      expect(calledUrls.some((u) => u.includes('/v1/pdf/combine'))).toBe(true)
      expect(calledUrls.some((u) => u.includes('/v1/pdf/preflight'))).toBe(true)
      expect(calledUrls.some((u) => u.includes('/v1/pdf/auto-detect'))).toBe(true)
    })
  })

  it('exposes EAC Owner, Building Permit, and Site Plot Width/Length UI fields and serializes them into overrides', async () => {
    let lastSolvePayload: Record<string, unknown> | null = null
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      if (url.includes('/v1/solve/benchmark/')) {
        if (init?.body && typeof init.body === 'string') {
          lastSolvePayload = JSON.parse(init.body) as Record<string, unknown>
        }
        return makeSolveResp('3-Bed Cyprus Apartment', 120, 11)
      }
      throw new Error(`Unexpected fetch URL: ${url}`)
    })

    render(<App initialConfig={TEST_CFG} />)
    await waitFor(() => expect(document.getElementById('demoStrip')).toBeInTheDocument())

    // Navigate to Building Systems via Project ribbon -> verify Plot Width & Length inputs exist and update
    fireEvent.click(document.getElementById('topMenu_project') as HTMLButtonElement)
    fireEvent.click(document.getElementById('rbNav_systems') as HTMLButtonElement)
    await waitFor(() => {
      expect(document.getElementById('briefPlotW')).toBeInTheDocument()
      expect(document.getElementById('briefPlotL')).toBeInTheDocument()
    })
    fireEvent.change(document.getElementById('briefPlotW') as HTMLInputElement, {
      target: { value: '28' },
    })
    fireEvent.change(document.getElementById('briefPlotL') as HTMLInputElement, {
      target: { value: '34' },
    })

    // Navigate to EAC Form via Calcs & Export ribbon -> verify Owner & Building Permit inputs exist and update
    fireEvent.click(document.getElementById('topMenu_calcs') as HTMLButtonElement)
    fireEvent.click(document.getElementById('rbNav_eac_form') as HTMLButtonElement)
    await waitFor(() => {
      expect(document.getElementById('eacOwnerName')).toBeInTheDocument()
      expect(document.getElementById('eacPermitNo')).toBeInTheDocument()
    })
    fireEvent.change(document.getElementById('eacOwnerName') as HTMLInputElement, {
      target: { value: 'Andreas Christou' },
    })
    fireEvent.change(document.getElementById('eacPermitNo') as HTMLInputElement, {
      target: { value: 'BP-LIM-2026-99' },
    })

    // Click Recalculate and assert serialized nested payload carries all 4 fields!
    fireEvent.click(document.getElementById('btnRunSolve') as HTMLButtonElement)
    await waitFor(() => {
      const eac = lastSolvePayload?.eac_metadata as Record<string, unknown> | undefined
      const brief = lastSolvePayload?.residential_brief as Record<string, unknown> | undefined
      expect(eac?.owner_name).toBe('Andreas Christou')
      expect(eac?.building_permit_no).toBe('BP-LIM-2026-99')
      expect(brief?.plot_width_m).toBe(28)
      expect(brief?.plot_length_m).toBe(34)
    })
  })

  it('resolves saved_revision primary action to solve_building and disables retry on non-retryable pdf_error', () => {
    const revStage: InputStage = {
      kind: 'saved_revision',
      projectId: 'proj_1',
      projectName: 'Villa Limassol',
      revisionNumber: 3,
      building: { project_name: 'Villa Limassol' },
    }
    expect(resolvePrimaryAction(revStage, false, true)).toEqual({
      action: 'solve_building',
      disabled: false,
      labelKey: 'runSolveBtn',
    })

    const badUploadStage: InputStage = {
      kind: 'pdf_error',
      file: new File(['x'], 'bad.docx'),
      message: 'Unsupported format',
      retryable: false,
    }
    expect(resolvePrimaryAction(badUploadStage, false, false).disabled).toBe(true)
  })
})
