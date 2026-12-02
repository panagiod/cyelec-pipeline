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

function makeMultiFloorSolveResp() {
  return new Response(
    JSON.stringify({
      tenant_id: 'anonymous',
      result: {
        design: {
          building: {
            project_name: 'Two-Story House 410202',
            building_type: 'independent_house',
            total_floor_area_m2: 245,
            rooms: [
              {
                id: 'R1',
                raw_label: 'LIVING ROOM',
                normalized_type: 'living_room',
                floor: 'GF',
                area_m2: 36,
                ceiling_height_mm: 2900,
                is_wet_room: false,
                is_outdoor: false,
              },
              {
                id: 'R2',
                raw_label: 'STAIRCASE UP',
                normalized_type: 'stairwell',
                floor: 'GF',
                area_m2: 12,
                ceiling_height_mm: 2900,
                is_wet_room: false,
                is_outdoor: false,
              },
              {
                id: 'R3',
                raw_label: 'MASTER BEDROOM',
                normalized_type: 'master_bedroom',
                floor: '1F',
                area_m2: 24,
                ceiling_height_mm: 2900,
                is_wet_room: false,
                is_outdoor: false,
              },
              {
                id: 'R4',
                raw_label: 'STAIRCASE DOWN',
                normalized_type: 'stairwell',
                floor: '1F',
                area_m2: 12,
                ceiling_height_mm: 2900,
                is_wet_room: false,
                is_outdoor: false,
              },
            ],
            sub_boards: [
              { board_id: 'DB-GF', floor: 'GF' },
              { board_id: 'DB-1F', floor: '1F' },
            ],
          },
          provenance: { input_sha256: 'multifloor1234567890' },
          eac_compliance: {
            recommended_supply_tier: '3x60A',
            total_diversified_kva: 28.4,
            total_connected_kva: 42.0,
          },
          phase_balance: { imbalance_pct: 1.2, phase_currents_a: { L1: 40, L2: 41, L3: 40 } },
          circuits: [],
          review_flags: [],
          boq: { items: [], subtotal_eur: 16000, vat_rate: 0.19, vat_eur: 3040, grand_total_eur: 19040 },
        },
        spatial: { total_conduit_m: 610, devices: [] },
      },
      floorplan_svg: '<svg data-sheet="ALL-COMBINED"><text>ALL COMBINED</text></svg>',
      lighting_svg: '<svg data-sheet="ALL-LIGHTING"><text>ALL LIGHTING</text></svg>',
      lighting_heatmap_svg: '<svg data-sheet="ALL-HEATMAP"/>',
      power_svg: '<svg data-sheet="ALL-POWER"/>',
      elv_svg: '<svg data-sheet="ALL-ELV"/>',
      site_svg: '<svg/>',
      sld_svg: '<svg/>',
      riser_svg: '<svg/>',
      selectivity_svg: '<svg/>',
      boards_svg: '<svg/>',
      details_svg: '<svg/>',
      floors: ['GF', '1F'],
      floor_sheets: {
        GF: {
          combined: '<svg data-floor="GF" data-sheet="GF-COMBINED"><text>E-100-GF</text></svg>',
          lighting: '<svg data-floor="GF" data-sheet="GF-LIGHTING"><text>E-101-GF</text></svg>',
          heatmap: '<svg data-floor="GF" data-sheet="GF-HEATMAP"/>',
          power: '<svg data-floor="GF" data-sheet="GF-POWER"/>',
          elv: '<svg data-floor="GF" data-sheet="GF-ELV"/>',
        },
        '1F': {
          combined: '<svg data-floor="1F" data-sheet="1F-COMBINED"><text>E-100-1F</text></svg>',
          lighting: '<svg data-floor="1F" data-sheet="1F-LIGHTING"><text>E-101-1F</text></svg>',
          heatmap: '<svg data-floor="1F" data-sheet="1F-HEATMAP"/>',
          power: '<svg data-floor="1F" data-sheet="1F-POWER"/>',
          elv: '<svg data-floor="1F" data-sheet="1F-ELV"/>',
        },
      },
    }),
    { status: 200, headers: { 'Content-Type': 'application/json', 'X-Process-Time-Ms': '48' } },
  )
}

describe('Dedicated Per-Floor Electrical Sheets & Stairwell Indicator', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('defaults to primary floor (GF) on multi-storey buildings, switches cleanly to 1F and All Floors, and shows stairwell link chip', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      if (url.includes('/v1/solve/benchmark/')) return makeMultiFloorSolveResp()
      throw new Error(`Unexpected fetch URL: ${url}`)
    })

    render(<App initialConfig={TEST_CFG} />)

    // Multi-floor bar appears & defaults to GF (Ground Floor)
    await waitFor(() => {
      expect(document.getElementById('floorPlanBar')).toBeInTheDocument()
      expect(document.getElementById('floorBtn_GF')?.getAttribute('aria-selected')).toBe('true')
    })

    expect(document.getElementById('stairLinkChip')?.textContent).toContain('Stairwell GF–1F')
    expect(document.getElementById('btnSheetCombined')?.textContent).toContain('E-100-GF')
    expect(document.getElementById('floorplanSvg')?.innerHTML).toContain('data-sheet="GF-COMBINED"')

    // Switch to First Floor (1F) + Lighting sheet -> serves E-101-1F
    fireEvent.click(document.getElementById('floorBtn_1F') as HTMLButtonElement)
    fireEvent.click(document.getElementById('btnSheetLighting') as HTMLButtonElement)

    await waitFor(() => {
      expect(document.getElementById('floorBtn_1F')?.getAttribute('aria-selected')).toBe('true')
      expect(document.getElementById('btnSheetLighting')?.textContent).toContain('E-101-1F')
      expect(document.getElementById('floorplanSvg')?.innerHTML).toContain('data-sheet="1F-LIGHTING"')
    })

    // Switch to All Floors Overview -> serves combined multi-floor E-101 Lighting
    fireEvent.click(document.getElementById('floorBtn_ALL') as HTMLButtonElement)
    await waitFor(() => {
      expect(document.getElementById('floorBtn_ALL')?.getAttribute('aria-selected')).toBe('true')
      expect(document.getElementById('btnSheetLighting')?.textContent).toBe('E-101 Lighting')
      expect(document.getElementById('floorplanSvg')?.innerHTML).toContain('data-sheet="ALL-LIGHTING"')
    })
  })
})
