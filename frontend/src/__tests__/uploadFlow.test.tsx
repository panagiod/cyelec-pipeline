import { fireEvent, render, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { App } from '../App'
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
    { status: 200, headers: { 'Content-Type': 'application/json', 'X-Process-Time-Ms': '55' } },
  )
}

describe('Clean Guided Upload Path & Default Demo Dismissal', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('dismisses all default demo plans immediately on upload, guides user to Generate, and auto-opens generated Floorplans', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      if (url.includes('/v1/solve/benchmark/')) return makeSolveResp('3-Bed Cyprus Apartment', 120, 11)
      if (url.includes('/v1/dxf/inspect-layers')) {
        return new Response(
          JSON.stringify({
            layers: [{ layer_name: 'A-WALL', entity_count: 42, inferred_role: 'wall' }],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      if (url.includes('/v1/solve/dxf/preview')) return makeSolveResp('Two-Story-House-410202', 158, 12)
      throw new Error(`Unexpected fetch URL: ${url}`)
    })

    render(<App initialConfig={TEST_CFG} />)

    // 1. Initial demo mode shows demo banner & DEMO chip
    await waitFor(() => {
      expect(document.getElementById('demoStrip')).toBeInTheDocument()
      expect(document.getElementById('menubarProjectChip')?.textContent).toContain('DEMO')
    })

    // 2. Upload user's own architectural plan -> ALL demo plans & stale demo KPIs vanish immediately!
    const fileInput = document.getElementById('dxfFile') as HTMLInputElement
    const dwgFile = new File(['AC1032 dummy'], 'Two-story-house-410202.dwg', {
      type: 'application/octet-stream',
    })
    fireEvent.change(fileInput, { target: { files: [dwgFile] } })

    await waitFor(() => {
      expect(document.getElementById('uploadPathCard')).toBeInTheDocument()
      expect(document.getElementById('btnGenerateUploadedPlan')).toBeInTheDocument()
    })

    // Zero demo remnants!
    expect(document.getElementById('demoStrip')).not.toBeInTheDocument()
    expect(document.getElementById('demoSamplesSection')).not.toBeInTheDocument()
    expect(document.querySelectorAll('[data-demo-card]')).toHaveLength(0)
    expect(document.getElementById('telemetryStrip')).not.toBeInTheDocument()
    expect(document.getElementById('menubarProjectChip')?.textContent).toContain('YOUR PLAN')
    expect(document.getElementById('menubarProjectChip')?.textContent).not.toContain('3-Bed Cyprus Apartment')
    expect(document.getElementById('btnRunSolve')?.textContent).toContain('Generate Electrical Plans')

    // Clicking CAD tab before generating must show the clean Awaiting-Generate card, NEVER the demo apartment!
    fireEvent.click(document.getElementById('topMenu_tools') as HTMLButtonElement)
    await waitFor(() => {
      expect(document.getElementById('awaitingGenerateCard')).toBeInTheDocument()
    })
    expect(document.getElementById('floorplanSvg')).not.toBeInTheDocument()

    // 3. Click Back to Files -> click prominent Generate Electrical Plans CTA -> auto-opens Floorplan CAD!
    fireEvent.click(document.getElementById('topMenu_project') as HTMLButtonElement)
    fireEvent.click(document.getElementById('rbNav_setup') as HTMLButtonElement)
    await waitFor(() => {
      expect(document.getElementById('btnGenerateUploadedPlan')).toBeInTheDocument()
    })
    fireEvent.click(document.getElementById('btnGenerateUploadedPlan') as HTMLButtonElement)

    await waitFor(() => {
      expect(document.getElementById('floorplanSvg')).toBeInTheDocument()
      expect(document.getElementById('menubarProjectChip')?.textContent).toContain('Two-Story-House-410202')
      expect(document.getElementById('fileStatusRow')?.textContent).toContain('YOUR PLAN')
      expect(document.getElementById('fileStatusRow')?.textContent).toContain('Next: Circuits & Boards')
    })

    // 4. Clearing the uploaded file cleanly returns to Starter mode with 5 demo cards available again
    fireEvent.click(document.getElementById('btnClearFiles') as HTMLButtonElement)
    await waitFor(() => {
      expect(document.getElementById('demoSamplesSection')).toBeInTheDocument()
      expect(document.querySelectorAll('[data-demo-card]')).toHaveLength(5)
    })
  })

  it('sends role-grouped DxfLayerMapping JSON and displays inline #uploadErrorAlert on solve failure', async () => {
    let capturedLayerMapping: string | null = null
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      if (url.includes('/v1/solve/benchmark/')) return makeSolveResp('3-Bed Cyprus Apartment', 120, 11)
      if (url.includes('/v1/dxf/layers')) {
        return new Response(
          JSON.stringify({
            layers: [{ layer_name: 'MY_CUSTOM_WALLS', entity_count: 55, inferred_role: 'unknown' }],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      if (url.includes('/v1/solve/dxf/preview')) {
        const body = init?.body as FormData | undefined
        capturedLayerMapping = (body?.get('layer_mapping_json') as string | null) ?? null
        return new Response(
          JSON.stringify({ detail: 'No closed room polygons found in custom layers.' }),
          { status: 422, headers: { 'Content-Type': 'application/json' } },
        )
      }
      throw new Error(`Unexpected fetch URL: ${url}`)
    })

    render(<App initialConfig={TEST_CFG} />)
    await waitFor(() => expect(document.getElementById('demoStrip')).toBeInTheDocument())

    const fileInput = document.getElementById('dxfFile') as HTMLInputElement
    const dxfFile = new File(['0\nEOF\n'], 'custom_house.dxf', { type: 'application/octet-stream' })
    fireEvent.change(fileInput, { target: { files: [dxfFile] } })

    await waitFor(() => {
      expect(document.getElementById('layerWizard')).toBeInTheDocument()
    })

    const selectEl = document.querySelector('#layerWizard select') as HTMLSelectElement
    fireEvent.change(selectEl, { target: { value: 'walls' } })
    fireEvent.click(document.getElementById('btnGenerateUploadedPlan') as HTMLButtonElement)

    await waitFor(() => {
      expect(document.getElementById('uploadErrorAlert')).toBeInTheDocument()
      expect(document.getElementById('uploadErrorAlert')?.textContent).toContain(
        'No closed room polygons found in custom layers.',
      )
    })
    expect(capturedLayerMapping).toBe(JSON.stringify({ walls: ['MY_CUSTOM_WALLS'] }))
  })
})
