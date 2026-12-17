import { fireEvent, render, waitFor } from '@testing-library/react'
import { StrictMode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  DIRECT_UPLOAD_THRESHOLD_BYTES,
  clearKnowledgeCache,
  fetchPreviewSheetApi,
  knowledgeSearchApi,
  solveCadFilesApi,
} from '../api/client'
import { App } from '../App'
import {
  INITIAL_CAD_HISTORY,
  cadOverridesReducer,
} from '../state/useCadOverrides'
import type { AuthSession, CyElecBootstrapConfig } from '../types/cyelec'
import {
  DEFAULT_DRAFTING_AIDS,
  TsFloorSpatialIndex,
  resolveSnappedPoint,
  type RoomPolyMm,
  type WallSegmentMm,
} from '../utils/cadGeometry'
import {
  composePairedLpSvg,
  extractSheetPaperMeta,
  mergeLazySheetIntoEnvelope,
} from '../utils/lazySheets'

const SESSION: AuthSession = { token: null, apiKey: '', tenantId: 'anonymous', user: null }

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

describe('Phase 2C Frontend Performance & Lazy Sheets (M5)', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    clearKnowledgeCache()
  })

  it('P2-F7b: TsFloorSpatialIndex matches resolveSnappedPoint and manages WASM handle lifecycle', () => {
    const walls: WallSegmentMm[] = [
      { x1: 0, y1: 0, x2: 4000, y2: 0 },
      { x1: 4000, y1: 0, x2: 4000, y2: 3000 },
      { x1: 4000, y1: 3000, x2: 0, y2: 3000 },
      { x1: 0, y1: 3000, x2: 0, y2: 0 },
    ]
    const rooms: RoomPolyMm[] = [
      {
        roomId: 'R1',
        cx: 2000,
        cy: 1500,
        points: [
          { xMm: 0, yMm: 0 },
          { xMm: 4000, yMm: 0 },
          { xMm: 4000, yMm: 3000 },
          { xMm: 0, yMm: 3000 },
        ],
      },
    ]
    const idx = new TsFloorSpatialIndex(walls, rooms, 1000)
    expect(idx.hasWasm()).toBe(false)
    expect(idx.findContainingRoom({ xMm: 2000, yMm: 1500 })?.roomId).toBe('R1')
    expect(idx.findContainingRoom({ xMm: 9000, yMm: 9000 })).toBeNull()

    const raw = { xMm: 3960, yMm: 25 }
    const direct = resolveSnappedPoint(raw, {
      aids: DEFAULT_DRAFTING_AIDS,
      wallSegments: walls,
      toleranceMm: 220,
    })
    const indexed = idx.resolveSnap(raw, DEFAULT_DRAFTING_AIDS, null, false, 220)
    expect(indexed).toEqual(direct)
    expect(indexed.kind).toBe('end')

    const freeSpy = vi.fn()
    const setDevicesSpy = vi.fn()
    idx.attachWasm({
      set_devices: setDevicesSpy,
      resolve_snap: (_x, _y, _f, _g, _ax, _ay, _t, out) => {
        out[0] = 4000
        out[1] = 0
        out[2] = 4
        out[3] = Number.NaN
        out[4] = Number.NaN
        out[5] = 0
      },
      smart_wall_angle: () => 90,
      free: freeSpy,
    })
    expect(idx.hasWasm()).toBe(true)
    idx.setDevices([{ xMm: 500, yMm: 500 }])
    expect(setDevicesSpy).toHaveBeenCalledTimes(1)
    expect(idx.smartWallAngle({ xMm: 2000, yMm: 100 }).angleDeg).toBe(90)
    idx.free()
    expect(freeSpy).toHaveBeenCalledTimes(1)
    expect(idx.hasWasm()).toBe(false)
  })

  it('P2-F11: useCadOverrides prunes rotations on delete, skips no-ops, and coalesces arrow nudges within 300ms', () => {
    let st = INITIAL_CAD_HISTORY
    st = cadOverridesReducer(st, { type: 'SET_DEVICE_ROTATION', deviceId: 'D1', angleDeg: 90 })
    st = cadOverridesReducer(st, { type: 'SET_DEVICE_ROTATION', deviceId: 'D2', angleDeg: 180 })
    expect(st.present.deviceRotationOverridesDeg).toEqual({ D1: 90, D2: 180 })

    // No-op rotation must not push duplicate history entry
    const prevPastLen = st.past.length
    st = cadOverridesReducer(st, { type: 'SET_DEVICE_ROTATION', deviceId: 'D1', angleDeg: 90 })
    expect(st.past.length).toBe(prevPastLen)

    // DELETE_DEVICE prunes D1 rotation
    st = cadOverridesReducer(st, { type: 'DELETE_DEVICE', deviceId: 'D1' })
    expect(st.present.deviceRotationOverridesDeg.D1).toBeUndefined()
    expect(st.present.deviceRotationOverridesDeg.D2).toBe(180)

    // DELETE_DEVICES_BATCH prunes D2 rotation
    st = cadOverridesReducer(st, { type: 'DELETE_DEVICES_BATCH', deviceIds: ['D2'] })
    expect(st.present.deviceRotationOverridesDeg.D2).toBeUndefined()

    // 300ms coalescing on arrow nudges keeps 1 undo entry for rapid consecutive taps
    const beforeNudge = st.past.length
    st = cadOverridesReducer(st, {
      type: 'MOVE_DEVICES_BATCH',
      moves: { D3: [100, 100] },
      coalesceKey: 'arrow_nudge:D3',
      timestampMs: 1000,
    })
    st = cadOverridesReducer(st, {
      type: 'MOVE_DEVICES_BATCH',
      moves: { D3: [150, 100] },
      coalesceKey: 'arrow_nudge:D3',
      timestampMs: 1120,
    })
    st = cadOverridesReducer(st, {
      type: 'MOVE_DEVICES_BATCH',
      moves: { D3: [200, 100] },
      coalesceKey: 'arrow_nudge:D3',
      timestampMs: 1240,
    })
    expect(st.past.length).toBe(beforeNudge + 1)
    expect(st.present.movedDevicesMm.D3).toEqual([200, 100])
  })

  it('P2-F4 & P2-F12: stages multi-floor uploads >256 KiB via upload_ids_json and caches knowledge search', async () => {
    expect(DIRECT_UPLOAD_THRESHOLD_BYTES).toBe(256 * 1024)
    let uploadSeq = 0
    let multifloorBody: FormData | null = null
    let kbCalls = 0
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      if (url === '/v1/uploads/init') {
        uploadSeq += 1
        return new Response(
          JSON.stringify({
            upload_id: `stg_mf_${uploadSeq}`,
            tenant_id: 'anonymous',
            filename: `f${uploadSeq}.dxf`,
            mode: 'local_chunked',
            upload_url: `/v1/uploads/stg_mf_${uploadSeq}/chunk`,
            method: 'PUT',
            headers: {},
            chunk_size_bytes: 1024 * 1024,
            max_bytes: 100 * 1024 * 1024,
            expires_in_seconds: 600,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      if (url.includes('/chunk?chunk_index=')) {
        return new Response(JSON.stringify({ received_bytes: 300000 }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      }
      if (url.startsWith('/v1/solve/dxf/multifloor')) {
        multifloorBody = init?.body as FormData
        return new Response(JSON.stringify({ ok: true }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      }
      if (url.startsWith('/v1/knowledge/search')) {
        kbCalls += 1
        return new Response(JSON.stringify({ query: 'TT', total: 0, results: [] }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      }
      if (url.startsWith('/v1/preview/tok_abc/sheets/sld')) {
        return new Response('<svg data-lazy="sld"/>', {
          status: 200,
          headers: { 'Content-Type': 'image/svg+xml' },
        })
      }
      throw new Error(`Unexpected URL: ${url}`)
    })

    const big1 = new File([new Uint8Array(200 * 1024)], 'gf.dxf', { type: 'application/dxf' })
    const big2 = new File([new Uint8Array(200 * 1024)], '1f.dxf', { type: 'application/dxf' })
    await solveCadFilesApi(
      [big1, big2],
      [
        { filename: 'gf.dxf', floor: 'GF', submainM: 8 },
        { filename: '1f.dxf', floor: '1F', submainM: 14 },
      ],
      {},
      {},
      SESSION,
    )
    expect(multifloorBody).not.toBeNull()
    const idsRaw = (multifloorBody as unknown as FormData).get('upload_ids_json')
    expect(idsRaw).toBe(JSON.stringify(['stg_mf_1', 'stg_mf_2']))

    // Knowledge GET cache hits on second identical call
    await knowledgeSearchApi('TT', SESSION)
    await knowledgeSearchApi('TT', SESSION)
    expect(kbCalls).toBe(1)

    const sldSvg = await fetchPreviewSheetApi('tok_abc', 'sld', SESSION, { board: 'MDB' })
    expect(sldSvg).toContain('data-lazy="sld"')
  })

  it('P2-F5 & P2-LS: extractSheetPaperMeta parses opening tag only and composePairedLpSvg scopes IDs', () => {
    const svg =
      '<svg data-paper-size="A2" data-paper-w-mm="594" data-paper-h-mm="420" data-scale-denom="50" viewBox="0 0 800 600">' +
      '<defs><linearGradient id="g1"/></defs><rect fill="url(#g1)"/></svg>'
    expect(extractSheetPaperMeta(svg)).toEqual({ code: 'A2', wMm: 594, hMm: 420, scaleDenom: 50 })

    const paired = composePairedLpSvg(svg, svg)
    expect(paired).toContain('data-paired-client="1"')
    expect(paired).toContain('id="lpl-g1"')
    expect(paired).toContain('id="lpp-g1"')
    expect(paired).toContain('url(#lpl-g1)')
    expect(paired).toContain('url(#lpp-g1)')
  })

  it('P2-LS & P2-F10: App requests ?sheets=active, works under StrictMode, and lazily fetches SLD on tab switch', async () => {
    const calledUrls: string[] = []
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      calledUrls.push(url)
      if (url.includes('/v1/solve/benchmark/apartment_3bed')) {
        return new Response(
          JSON.stringify({
            tenant_id: 'anonymous',
            preview_token: 'tok_strict_lazy_123456',
            available_sheets: ['combined', 'lighting', 'heatmap', 'power', 'elv', 'paired_lp', 'sld'],
            available_board_slds: ['DB1'],
            result: {
              design: {
                building: {
                  project_name: 'Lazy Sheet Demo',
                  building_type: 'apartment',
                  total_floor_area_m2: 110,
                  rooms: [],
                },
                provenance: { input_sha256: 'lazy1234567890abcdef' },
                eac_compliance: {
                  recommended_supply_tier: '3x40A',
                  total_diversified_kva: 18,
                  total_connected_kva: 25,
                },
                phase_balance: { imbalance_pct: 1.0, phase_currents_a: { L1: 25, L2: 25, L3: 25 } },
                circuits: [],
                review_flags: [],
                boq: { items: [], subtotal_eur: 9000, vat_rate: 0.19, vat_eur: 1710, grand_total_eur: 10710 },
              },
              spatial: { total_conduit_m: 320, devices: [] },
            },
            floorplan_svg: '<svg data-paper-size="A3" data-sheet="E100-ACTIVE"><text>ACTIVE</text></svg>',
            lighting_svg: '',
            lighting_heatmap_svg: '',
            power_svg: '',
            elv_svg: '',
            site_svg: '',
            sld_svg: '',
            riser_svg: '',
            selectivity_svg: '',
            boards_svg: '',
            details_svg: '',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json', 'X-Process-Time-Ms': '19' } },
        )
      }
      if (url === '/v1/preview/tok_strict_lazy_123456/sheets/sld') {
        return new Response('<svg data-lazy-sheet="E201-SLD"><text>LAZY SLD</text></svg>', {
          status: 200,
          headers: { 'Content-Type': 'image/svg+xml' },
        })
      }
      throw new Error(`Unexpected URL: ${url}`)
    })

    render(
      <StrictMode>
        <App initialConfig={TEST_CFG} />
      </StrictMode>,
    )

    await waitFor(() => {
      expect(document.getElementById('floorplanSvg')?.innerHTML).toContain('data-sheet="E100-ACTIVE"')
    })
    expect(calledUrls.some((u) => u.includes('sheets=active'))).toBe(true)

    // Switch to SLD tab via Sheets ribbon -> lazy fetch hydrates E-201 SLD
    fireEvent.click(document.getElementById('topMenu_sheets') as HTMLButtonElement)
    fireEvent.click(document.getElementById('rbNav_sld') as HTMLButtonElement)
    await waitFor(() => {
      expect(calledUrls).toContain('/v1/preview/tok_strict_lazy_123456/sheets/sld')
      expect(document.getElementById('sldSvg')?.innerHTML).toContain('data-lazy-sheet="E201-SLD"')
    })

    // Sanity check merge helper for floor sheets
    const merged = mergeLazySheetIntoEnvelope(
      {
        tenant_id: 'anonymous',
        result: {} as never,
        floorplan_svg: '',
        lighting_svg: '',
        lighting_heatmap_svg: '',
        power_svg: '',
        elv_svg: '',
        site_svg: '',
        sld_svg: '',
        riser_svg: '',
        selectivity_svg: '',
        boards_svg: '',
        details_svg: '',
      },
      { sheetId: 'power', floor: '1F' },
      '<svg data-floor="1F"/>',
    )
    expect(merged.floor_sheets?.['1F']?.power).toBe('<svg data-floor="1F"/>')
  })
})
