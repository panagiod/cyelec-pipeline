import { Profiler, StrictMode, useState } from 'react'
import { act, fireEvent, render, waitFor } from '@testing-library/react'
import DOMPurify from 'dompurify'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { App } from '../App'
import { createInitialCadLayerState } from '../cad/layers'
import { CursorCoordsReadout } from '../components/CursorCoordsReadout'
import { ResultsWorkspace } from '../components/ResultsWorkspace'
import { SvgSheetViewer } from '../components/SvgSheetViewer'
import { getDict } from '../i18n'
import { EMPTY_CAD_OVERRIDES } from '../state/useCadOverrides'
import type {
  BlueprintCrossCheckSnapshot,
  CadDrawerMode,
  CustomDeviceDraft,
  CyElecBootstrapConfig,
  EngineeringFormState,
  PlacedDeviceModel,
  SolvePreviewEnvelope,
} from '../types/cyelec'
import * as cadGeometry from '../utils/cadGeometry'
import {
  DEFAULT_DRAFTING_AIDS,
  type WallSegmentMm,
  resolveSnappedPoint,
} from '../utils/cadGeometry'
import { createCursorEmitter } from '../utils/cursorEmitter'
import { clearSanitizeSvgCache, sanitizeSvgMarkup } from '../utils/sanitize'
import { captureViewportCenterAnchor } from '../utils/zoomMath'

const FLOORPLAN_SVG_A =
  '<svg xmlns="http://www.w3.org/2000/svg" class="cy-plan" data-sheet="A" ' +
  'viewBox="0 0 1260 891" width="1260" height="891" ' +
  'data-minx="0.00" data-maxy="8000.00" data-scale="0.060000" ' +
  'data-pad-left="200.00" data-pad-top="150.00" ' +
  'data-plan-x0="166.00" data-plan-y0="116.00" ' +
  'data-plan-w="668.00" data-plan-h="548.00">' +
  '<polygon class="room-poly" data-room-id="R1" points="200,150 800,150 800,630 200,630" fill="#fff" />' +
  '<line class="wall-line" x1="200" y1="150" x2="800" y2="150" stroke="#111" stroke-width="2" />' +
  '</svg>'

const FLOORPLAN_SVG_B =
  '<svg xmlns="http://www.w3.org/2000/svg" class="cy-plan" data-sheet="B" ' +
  'viewBox="0 0 1260 891" width="1260" height="891" ' +
  'data-minx="0.00" data-maxy="8000.00" data-scale="0.060000" ' +
  'data-pad-left="200.00" data-pad-top="150.00" ' +
  'data-plan-x0="166.00" data-plan-y0="116.00" ' +
  'data-plan-w="668.00" data-plan-h="548.00">' +
  '<rect class="room-poly" data-room-id="R2" x="200" y="150" width="600" height="480" fill="#f8fafc" />' +
  '</svg>'

const PAIRED_NESTED_SVG =
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1260 891" width="1260" height="891">' +
  '<g id="leftPane"><svg class="cy-plan" viewBox="0 0 400 300" width="400" height="300"><rect x="0" y="0" width="400" height="300" /></svg></g>' +
  '<g id="rightPane"><svg class="cy-plan" viewBox="0 0 400 300" width="400" height="300"><rect x="0" y="0" width="400" height="300" /></svg></g>' +
  '</svg>'

const FLOORPLAN_SVG_WITH_DEV =
  '<svg xmlns="http://www.w3.org/2000/svg" class="cy-plan" data-sheet="DEV" ' +
  'viewBox="0 0 1260 891" width="1260" height="891" ' +
  'data-minx="0.00" data-maxy="8000.00" data-scale="0.060000" ' +
  'data-pad-left="200.00" data-pad-top="150.00" ' +
  'data-plan-x0="166.00" data-plan-y0="116.00" ' +
  'data-plan-w="668.00" data-plan-h="548.00">' +
  '<polygon class="room-poly" data-room-id="R1" points="200,150 800,150 800,630 200,630" fill="#fff" />' +
  '<g data-device-id="DEV-1"><circle cx="500" cy="390" r="8" /></g>' +
  '</svg>'

const FLOORPLAN_SVG_NO_WH =
  '<svg xmlns="http://www.w3.org/2000/svg" class="cy-plan" ' +
  'viewBox="0 0 1260 891" ' +
  'data-minx="0.00" data-maxy="8000.00" data-scale="0.060000" ' +
  'data-pad-left="200.00" data-pad-top="150.00" ' +
  'data-plan-x0="166.00" data-plan-y0="116.00" ' +
  'data-plan-w="668.00" data-plan-h="548.00">' +
  '<rect x="200" y="150" width="600" height="480" fill="#fff" />' +
  '</svg>'

const SAMPLE_DEVICE: PlacedDeviceModel = {
  device_id: 'DEV-1',
  room_id: 'R1',
  device_type: 'socket_twin',
  label: 'S1',
  location_mm: { x_mm: 5000, y_mm: 4000 },
  mounting_height_mm: 300,
  ip_rating: 'IP20',
  circuit_id: 'C1',
}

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

function makeManualRaf() {
  let nextId = 1
  const queue = new Map<number, FrameRequestCallback>()
  const rafSpy = vi.spyOn(window, 'requestAnimationFrame').mockImplementation((cb) => {
    const id = nextId++
    queue.set(id, cb)
    return id
  })
  const cafSpy = vi.spyOn(window, 'cancelAnimationFrame').mockImplementation((id) => {
    queue.delete(id)
  })
  const flushAll = () => {
    const callbacks = Array.from(queue.entries())
    queue.clear()
    for (const [, cb] of callbacks) {
      cb(16)
    }
  }
  return { rafSpy, cafSpy, queue, flushAll }
}

function makeSolveEnvelope(floorplanSvg = FLOORPLAN_SVG_A): SolvePreviewEnvelope {
  return {
    tenant_id: 'anonymous',
    result: {
      design: {
        building: {
          project_name: 'Nicosia Perf Test House',
          building_type: 'independent_house',
          total_floor_area_m2: 140,
          rooms: [
            {
              id: 'R1',
              raw_label: 'LIVING ROOM',
              normalized_type: 'living_room',
              floor: 'GF',
              area_m2: 40,
              ceiling_height_mm: 2900,
              is_wet_room: false,
              is_outdoor: false,
            },
          ],
          sub_boards: [],
        },
        provenance: { input_sha256: 'phase1perf123456' },
        eac_compliance: {
          recommended_supply_tier: '3x40A',
          total_diversified_kva: 18.2,
          total_connected_kva: 26.5,
        },
        phase_balance: { imbalance_pct: 1.5, phase_currents_a: { L1: 26, L2: 27, L3: 26 } },
        circuits: [],
        review_flags: [],
        boq: { items: [], subtotal_eur: 10000, vat_rate: 0.19, vat_eur: 1900, grand_total_eur: 11900 },
      },
      spatial: { total_conduit_m: 320, devices: [] },
    },
    floorplan_svg: floorplanSvg,
    lighting_svg: FLOORPLAN_SVG_B,
    lighting_heatmap_svg: '<svg viewBox="0 0 1260 891" />',
    power_svg: '<svg viewBox="0 0 1260 891" />',
    elv_svg: '<svg viewBox="0 0 1260 891" />',
    site_svg: '<svg viewBox="0 0 1260 891" />',
    sld_svg: '<svg viewBox="0 0 1260 891"><text>SLD</text></svg>',
    riser_svg: '<svg viewBox="0 0 1260 891" />',
    selectivity_svg: '<svg viewBox="0 0 1260 891" />',
    boards_svg: '<svg viewBox="0 0 1260 891" />',
    details_svg: '<svg viewBox="0 0 1260 891" />',
  } as unknown as SolvePreviewEnvelope
}

const MINIMAL_FORM = {
  projectName: 'Nicosia Perf Test House',
  buildingType: 'independent_house',
  supplyTier: 'auto',
  region: 'nicosia',
  language: 'en',
  paperSize: 'A3',
  designScale: '1:100',
  designerName: 'Test Engineer',
  designerLicense: 'ETEK-0001',
  ownerName: 'Test Owner',
  plotNumber: '123',
  municipality: 'Nicosia',
  includePv: false,
  pvKw: 0,
  includeEv: false,
  evKw: 0,
  includePool: false,
  includeHeatPump: false,
  includeSmartHome: false,
  includeGenerator: false,
  generatorKva: 0,
  earthingSystem: 'TN-S',
  cableType: 'PVC',
  ambientTempC: 35,
  defaultCeilingHeightMm: 2900,
  voltageDropLightingMaxPct: 3,
  voltageDropPowerMaxPct: 5,
  apiKey: '',
} as unknown as EngineeringFormState

describe('Phase 1 Frontend P0 Smoothness (M2)', () => {
  beforeEach(() => {
    clearSanitizeSvgCache()
  })

  afterEach(() => {
    clearSanitizeSvgCache()
    vi.restoreAllMocks()
  })

  describe('P1-F1: CursorCoords emitter & leaf CursorCoordsReadout', () => {
    it('deduplicates identical emits and manages subscriptions cleanly', () => {
      const emitter = createCursorEmitter()
      const calls: Array<{ xMm: number; yMm: number; snapLabel?: string } | null> = []
      const unsub = emitter.subscribe((c) => calls.push(c))

      expect(emitter.get()).toBeNull()
      // Duplicate null -> 0 listener calls
      emitter.emit(null)
      expect(calls).toHaveLength(0)

      emitter.emit({ xMm: 100, yMm: 200 })
      expect(calls).toEqual([{ xMm: 100, yMm: 200 }])
      expect(emitter.get()).toEqual({ xMm: 100, yMm: 200 })

      // Identical values (including undefined vs empty snapLabel) -> deduplicated
      emitter.emit({ xMm: 100, yMm: 200 })
      emitter.emit({ xMm: 100, yMm: 200, snapLabel: '' })
      expect(calls).toHaveLength(1)

      // Snap label change triggers notification
      emitter.emit({ xMm: 100, yMm: 200, snapLabel: 'END' })
      emitter.emit({ xMm: 100, yMm: 200, snapLabel: 'END' })
      expect(calls).toHaveLength(2)

      // Reset to null + duplicate null
      emitter.emit(null)
      emitter.emit(null)
      expect(calls).toHaveLength(3)
      expect(calls[2]).toBeNull()

      // Unsubscribe stops notifications
      unsub()
      emitter.emit({ xMm: 300, yMm: 400 })
      expect(calls).toHaveLength(3)
      expect(emitter.get()).toEqual({ xMm: 300, yMm: 400 })
    })

    it('renders exact DOM contract with 0 parent and 0 leaf re-renders across continuous moves and handles same-tick null+coords race', () => {
      const emitter = createCursorEmitter()
      let parentRenders = 0
      let leafCommits = 0

      function Host() {
        parentRenders += 1
        return (
          <Profiler
            id="cursor-leaf"
            onRender={() => {
              leafCommits += 1
            }}
          >
            <CursorCoordsReadout emitter={emitter} />
          </Profiler>
        )
      }

      render(<Host />)
      expect(document.getElementById('cursorCoordsReadout')).toBeNull()
      expect(parentRenders).toBe(1)
      expect(leafCommits).toBe(1)

      // Initial enter mounts #cursorCoordsReadout (1 leaf flip, 0 parent re-renders)
      act(() => {
        emitter.emit({ xMm: 1200, yMm: 3450 })
      })
      const pill = document.getElementById('cursorCoordsReadout')
      expect(pill).not.toBeNull()
      expect(pill?.classList.contains('sb-pill')).toBe(true)
      expect(pill?.classList.contains('mono')).toBe(true)
      expect(pill?.textContent).toBe('X: 1200 mm · Y: 3450 mm')
      expect(pill?.querySelector('.sb-snap-tag')).toBeNull()
      expect(parentRenders).toBe(1)
      const commitsAfterEnter = leafCommits

      // Continuous non-null emits update DOM directly: 0 parent renders, 0 leaf commits!
      act(() => {
        emitter.emit({ xMm: 1250, yMm: 3500 })
        emitter.emit({ xMm: 1250, yMm: 3500, snapLabel: 'END' })
        emitter.emit({ xMm: 1275, yMm: 3525, snapLabel: 'MID' })
      })
      expect(pill?.textContent).toBe('X: 1275 mm · Y: 3525 mmMID')
      expect(pill?.querySelectorAll('.sb-snap-tag')).toHaveLength(1)
      expect(pill?.querySelector('.sb-snap-tag')?.textContent).toBe('MID')
      expect(parentRenders).toBe(1)
      expect(leafCommits).toBe(commitsAfterEnter)

      // CRITICAL same-tick race: emit(null) immediately followed by emit(coords without snapLabel)
      act(() => {
        emitter.emit(null)
        emitter.emit({ xMm: 500, yMm: 600 })
      })
      const pillAfterRace1 = document.getElementById('cursorCoordsReadout')
      expect(pillAfterRace1).toBe(pill)
      expect(pillAfterRace1?.childNodes).toHaveLength(1)
      expect(pillAfterRace1?.textContent).toBe('X: 500 mm · Y: 600 mm')
      expect(pillAfterRace1?.querySelector('.sb-snap-tag')).toBeNull()

      // Same-tick race restoring a snap label: single text node + single .sb-snap-tag
      act(() => {
        emitter.emit(null)
        emitter.emit({ xMm: 700, yMm: 800, snapLabel: 'WALL' })
      })
      expect(pill?.childNodes).toHaveLength(2)
      expect(pill?.firstChild?.nodeValue).toBe('X: 700 mm · Y: 800 mm')
      expect(pill?.querySelectorAll('.sb-snap-tag')).toHaveLength(1)
      expect(pill?.querySelector('.sb-snap-tag')?.textContent).toBe('WALL')

      // Leaving removes node from DOM
      act(() => {
        emitter.emit(null)
      })
      expect(document.getElementById('cursorCoordsReadout')).toBeNull()
      expect(parentRenders).toBe(1)
    })

    it('renders pre-mounted coordinates cleanly under StrictMode without duplicate DOM nodes', () => {
      const emitter = createCursorEmitter()
      emitter.emit({ xMm: 420, yMm: 840, snapLabel: 'END' })

      render(
        <StrictMode>
          <CursorCoordsReadout emitter={emitter} />
        </StrictMode>,
      )

      const pill = document.getElementById('cursorCoordsReadout')
      expect(pill).not.toBeNull()
      expect(pill?.childNodes).toHaveLength(2)
      expect(pill?.firstChild?.nodeValue).toBe('X: 420 mm · Y: 840 mm')
      expect(pill?.querySelectorAll('.sb-snap-tag')).toHaveLength(1)
      expect(pill?.querySelector('.sb-snap-tag')?.textContent).toBe('END')
    })

    it('updates #cursorCoordsReadout during rapid floorplan mousemove with 0 App re-renders and clears on tab switch', async () => {
      vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
        const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
        if (url.includes('/v1/solve/benchmark/')) {
          return new Response(JSON.stringify(makeSolveEnvelope(FLOORPLAN_SVG_A)), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          })
        }
        throw new Error(`Unexpected fetch URL: ${url}`)
      })

      const { flushAll } = makeManualRaf()
      let appCommits = 0
      render(
        <Profiler
          id="app-root"
          onRender={() => {
            appCommits += 1
          }}
        >
          <App initialConfig={TEST_CFG} />
        </Profiler>,
      )

      await waitFor(() => {
        expect(document.getElementById('floorplanSvg')?.querySelector('svg')).not.toBeNull()
      })

      const vp = document.getElementById('floorplanSvg') as HTMLElement
      const svgEl = vp.querySelector('svg') as SVGSVGElement
      vi.spyOn(svgEl, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 668, 548))

      const commitsBeforeHover = appCommits

      // Enter + several continuous frames of mousemove
      for (let i = 0; i < 6; i += 1) {
        act(() => {
          fireEvent.mouseMove(vp, { clientX: 100 + i * 40, clientY: 120 + i * 20 })
          flushAll()
        })
      }

      const readout = document.getElementById('cursorCoordsReadout')
      expect(readout).not.toBeNull()
      expect(readout?.textContent).toMatch(/^X: -?\d+ mm · Y: -?\d+ mm$/)
      // Initial enter causes 1 commit of leaf CursorCoordsReadout (bubbles to App's Profiler),
      // so measure 0 commits specifically across subsequent continuous moves!
      const commitsAfterFirstHover = appCommits
      for (let i = 6; i < 15; i += 1) {
        act(() => {
          fireEvent.mouseMove(vp, { clientX: 100 + i * 20, clientY: 140 + i * 10 })
          flushAll()
        })
      }
      expect(appCommits).toBe(commitsAfterFirstHover)
      // At most 1 commit on initial enter (leaf visibility flip inside subtree), zero during steady hover
      expect(commitsAfterFirstHover - commitsBeforeHover).toBeLessThanOrEqual(1)

      // Switching away from drawings tab clears #cursorCoordsReadout even without mouseleave
      const calcsTab = document.getElementById('topMenu_calcs') as HTMLButtonElement | null
      expect(calcsTab).not.toBeNull()
      act(() => {
        fireEvent.click(calcsTab!)
      })
      const circuitsBtn = document.getElementById('rbNav_circuits') as HTMLButtonElement | null
      expect(circuitsBtn).not.toBeNull()
      act(() => {
        fireEvent.click(circuitsBtn!)
      })
      await waitFor(() => {
        expect(document.getElementById('cursorCoordsReadout')).toBeNull()
      })
    })

    it('deduplicates consecutive synthetic NaN coordinates and -0/+0 in createCursorEmitter', () => {
      const emitter = createCursorEmitter()
      const calls: Array<{ xMm: number; yMm: number; snapLabel?: string } | null> = []
      emitter.subscribe((c) => calls.push(c))

      emitter.emit({ xMm: Number.NaN, yMm: 0 })
      emitter.emit({ xMm: Number.NaN, yMm: 0 })
      emitter.emit({ xMm: Number.NaN, yMm: -0, snapLabel: '' })
      expect(calls).toHaveLength(1)

      emitter.emit({ xMm: Number.NaN, yMm: Number.NaN })
      emitter.emit({ xMm: Number.NaN, yMm: Number.NaN })
      expect(calls).toHaveLength(2)

      emitter.emit({ xMm: 0, yMm: -0 })
      emitter.emit({ xMm: -0, yMm: 0 })
      expect(calls).toHaveLength(3)
    })

    it('avoids nested-update on first null->visible flip, handles same-tick emit(coords)+emit(null) from hidden, and supports dynamic emitter swaps', () => {
      const emA = createCursorEmitter()
      const emB = createCursorEmitter()
      const emC = createCursorEmitter()
      emC.emit({ xMm: 910, yMm: 220, snapLabel: 'MID' })

      const phases: string[] = []
      const { rerender } = render(
        <Profiler
          id="readout-phases"
          onRender={(_id, phase) => {
            phases.push(phase)
          }}
        >
          <CursorCoordsReadout emitter={emA} />
        </Profiler>,
      )
      expect(phases).toEqual(['mount'])
      expect(document.getElementById('cursorCoordsReadout')).toBeNull()

      // Same-tick emit(coords) + emit(null) while hidden keeps DOM unmounted
      act(() => {
        emA.emit({ xMm: 50, yMm: 60, snapLabel: 'END' })
        emA.emit(null)
      })
      expect(document.getElementById('cursorCoordsReadout')).toBeNull()

      // First visible transition must emit strictly 1 'update' and 0 'nested-update' commits
      phases.length = 0
      act(() => {
        emA.emit({ xMm: 100, yMm: 200 })
      })
      expect(phases).toEqual(['update'])
      const pill = document.getElementById('cursorCoordsReadout')
      expect(pill?.textContent).toBe('X: 100 mm · Y: 200 mm')

      // Swap emitter: non-null (emA) -> different non-null (emC) updates in place and unsubscribes emA
      rerender(
        <Profiler id="readout-phases" onRender={() => {}}>
          <CursorCoordsReadout emitter={emC} />
        </Profiler>,
      )
      expect(document.getElementById('cursorCoordsReadout')).toBe(pill)
      expect(pill?.firstChild?.nodeValue).toBe('X: 910 mm · Y: 220 mm')
      expect(pill?.querySelector('.sb-snap-tag')?.textContent).toBe('MID')

      // Updates on old emA must be ignored after swap
      act(() => {
        emA.emit({ xMm: 9999, yMm: 9999 })
      })
      expect(pill?.firstChild?.nodeValue).toBe('X: 910 mm · Y: 220 mm')

      // Swap emitter: non-null (emC) -> null (emB) hides readout cleanly
      rerender(
        <Profiler id="readout-phases" onRender={() => {}}>
          <CursorCoordsReadout emitter={emB} />
        </Profiler>,
      )
      expect(document.getElementById('cursorCoordsReadout')).toBeNull()
    })
  })

  describe('P1-F2a: Cached DOMRect, single-read center anchor & rAF mousemove coalescing', () => {
    it('captureViewportCenterAnchor reads viewport and stage getBoundingClientRect once each with exact math', () => {
      const vp = document.createElement('div')
      const stage = document.createElement('div')
      Object.defineProperty(vp, 'clientWidth', { value: 800, configurable: true })
      Object.defineProperty(vp, 'clientHeight', { value: 600, configurable: true })
      const vpSpy = vi.spyOn(vp, 'getBoundingClientRect').mockReturnValue(new DOMRect(50, 40, 800, 600))
      const stageSpy = vi
        .spyOn(stage, 'getBoundingClientRect')
        .mockReturnValue(new DOMRect(-150, -60, 1600, 1200))

      const anchor = captureViewportCenterAnchor(vp, stage)
      expect(vpSpy).toHaveBeenCalledTimes(1)
      expect(stageSpy).toHaveBeenCalledTimes(1)
      expect(anchor.cursorX).toBe(400)
      expect(anchor.cursorY).toBe(300)
      // (50 + 400 - (-150)) / 1600 = 600 / 1600 = 0.375
      expect(anchor.fx).toBeCloseTo(0.375, 6)
      // (40 + 300 - (-60)) / 1200 = 400 / 1200 = 0.333333...
      expect(anchor.fy).toBeCloseTo(1 / 3, 6)
    })

    it('lazily caches non-zero DOMRect across mousemoves, skips 0x0 jsdom rect, and invalidates on scroll/resize/zoom/ResizeObserver', () => {
      const { flushAll } = makeManualRaf()
      const roCallbacks: ResizeObserverCallback[] = []
      const origRO = globalThis.ResizeObserver
      class FakeResizeObserver {
        private cb: ResizeObserverCallback
        constructor(cb: ResizeObserverCallback) {
          this.cb = cb
          roCallbacks.push(cb)
        }
        observe() {}
        unobserve() {}
        disconnect() {}
        trigger() {
          this.cb([], this as unknown as ResizeObserver)
        }
      }
      globalThis.ResizeObserver = FakeResizeObserver as unknown as typeof ResizeObserver

      try {
        const onCursorMm = vi.fn()
        render(
          <SvgSheetViewer
            id="floorplanSvg"
            title="E-100"
            svgMarkup={FLOORPLAN_SVG_A}
            isFloorplan
            onCursorMm={onCursorMm}
            onOpenFullscreen={vi.fn()}
          />,
        )

        const vp = document.getElementById('floorplanSvg') as HTMLElement
        const svgEl = vp.querySelector('svg') as SVGSVGElement

        // Unmocked 0x0 rect must NOT poison cache
        const rectSpy = vi
          .spyOn(svgEl, 'getBoundingClientRect')
          .mockReturnValue(new DOMRect(0, 0, 0, 0))
        act(() => {
          fireEvent.mouseMove(vp, { clientX: 50, clientY: 50 })
          flushAll()
        })
        expect(rectSpy).toHaveBeenCalledTimes(1)

        // Switching to a valid non-zero rect is immediately observed and cached
        rectSpy.mockReturnValue(new DOMRect(0, 0, 668, 548))
        for (let i = 0; i < 8; i += 1) {
          act(() => {
            fireEvent.mouseMove(vp, { clientX: 100 + i * 10, clientY: 120 + i * 5 })
            flushAll()
          })
        }
        expect(rectSpy).toHaveBeenCalledTimes(2)

        // Viewport scroll invalidates cache
        act(() => {
          vp.dispatchEvent(new Event('scroll'))
          fireEvent.mouseMove(vp, { clientX: 250, clientY: 200 })
          flushAll()
        })
        expect(rectSpy).toHaveBeenCalledTimes(3)

        // Window resize invalidates cache
        act(() => {
          window.dispatchEvent(new Event('resize'))
          fireEvent.mouseMove(vp, { clientX: 260, clientY: 210 })
          flushAll()
        })
        expect(rectSpy).toHaveBeenCalledTimes(4)

        // Zoom + button invalidates cache once React commits the layout update
        fireEvent.click(document.querySelector('button[data-zoom="in"]') as HTMLButtonElement)
        act(() => {
          fireEvent.mouseMove(vp, { clientX: 270, clientY: 220 })
          flushAll()
        })
        expect(rectSpy).toHaveBeenCalledTimes(5)

        // ResizeObserver callback invalidates cache
        expect(roCallbacks.length).toBeGreaterThan(0)
        act(() => {
          for (const cb of roCallbacks) cb([], {} as ResizeObserver)
          fireEvent.mouseMove(vp, { clientX: 280, clientY: 230 })
          flushAll()
        })
        expect(rectSpy).toHaveBeenCalledTimes(6)
      } finally {
        globalThis.ResizeObserver = origRO
      }
    })

    it('coalesces rapid mousemoves to 1 rAF with latest coords, cancels on mouseleave/unmount, flushes sub-frame pan drag on mouseup, and keeps onWheel synchronous', () => {
      const { rafSpy, cafSpy, flushAll } = makeManualRaf()
      const onCursorMm = vi.fn()
      const { unmount } = render(
        <SvgSheetViewer
          id="floorplanSvg"
          title="E-100"
          svgMarkup={FLOORPLAN_SVG_A}
          isFloorplan
          onCursorMm={onCursorMm}
          onOpenFullscreen={vi.fn()}
        />,
      )

      const vp = document.getElementById('floorplanSvg') as HTMLElement
      const svgEl = vp.querySelector('svg') as SVGSVGElement
      vi.spyOn(svgEl, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 668, 548))

      // 10 synchronous mousemoves coalesce into 1 rAF with the LAST point (center 334, 274 -> 5000, 4000)
      act(() => {
        for (let i = 0; i < 9; i += 1) {
          fireEvent.mouseMove(vp, { clientX: 20 + i * 10, clientY: 20 + i * 10 })
        }
        fireEvent.mouseMove(vp, { clientX: 334, clientY: 274 })
      })
      expect(rafSpy).toHaveBeenCalledTimes(1)
      expect(onCursorMm).not.toHaveBeenCalled()

      act(() => {
        flushAll()
      })
      expect(onCursorMm).toHaveBeenCalledTimes(1)
      expect(onCursorMm).toHaveBeenLastCalledWith({ xMm: 5000, yMm: 4000, snapLabel: undefined })

      // mouseLeave cancels pending rAF so stale coords cannot resurrect after null
      onCursorMm.mockClear()
      cafSpy.mockClear()
      act(() => {
        fireEvent.mouseMove(vp, { clientX: 200, clientY: 200 })
        fireEvent.mouseLeave(vp)
        flushAll()
      })
      expect(cafSpy).toHaveBeenCalledTimes(1)
      expect(onCursorMm).toHaveBeenCalledTimes(1)
      expect(onCursorMm).toHaveBeenLastCalledWith(null)

      // Synchronous wheel zoom: + -> 125%, then 3x deltaY=-120 immediately reaches >= 190% with NO rAF flush
      const zoomLbl = document.getElementById('zoomLbl_floorplanSvg') as HTMLElement
      fireEvent.click(document.querySelector('button[data-zoom="in"]') as HTMLButtonElement)
      expect(zoomLbl.textContent).toBe('125%')
      for (let i = 0; i < 3; i += 1) {
        fireEvent.wheel(vp, { deltaY: -120, clientX: 300, clientY: 250 })
      }
      expect(Number.parseInt(zoomLbl.textContent ?? '0', 10)).toBeGreaterThanOrEqual(190)

      // Sub-frame left-drag pan flushes scrollLeft/scrollTop synchronously on mouseup
      Object.defineProperty(vp, 'scrollWidth', { value: 2000, configurable: true })
      Object.defineProperty(vp, 'clientWidth', { value: 800, configurable: true })
      Object.defineProperty(vp, 'scrollHeight', { value: 1600, configurable: true })
      Object.defineProperty(vp, 'clientHeight', { value: 600, configurable: true })
      vp.scrollLeft = 200
      vp.scrollTop = 150
      act(() => {
        fireEvent.mouseDown(vp, { button: 0, clientX: 400, clientY: 300 })
        fireEvent.mouseMove(vp, { clientX: 320, clientY: 250 })
        fireEvent.mouseUp(vp)
      })
      // Without ever calling flushAll(), scrollLeft/scrollTop already reflect dx=-80, dy=-50
      expect(vp.scrollLeft).toBe(280)
      expect(vp.scrollTop).toBe(200)

      // Unmount cancels pending rAF and clears cursor
      onCursorMm.mockClear()
      cafSpy.mockClear()
      act(() => {
        fireEvent.mouseMove(vp, { clientX: 150, clientY: 150 })
      })
      unmount()
      expect(cafSpy).toHaveBeenCalled()
      expect(onCursorMm).toHaveBeenLastCalledWith(null)
    })

    it('cancels stale pre-mousedown queued rAF hover move on sub-frame stationary click across all 4 modes', () => {
      const { cafSpy } = makeManualRaf()
      const onMoveDeviceTo = vi.fn()
      const onSelectEntity = vi.fn()
      const onMarqueeSelect = vi.fn()

      const makeScrollable = (vp: HTMLElement) => {
        Object.defineProperty(vp, 'scrollWidth', { value: 2000, configurable: true })
        Object.defineProperty(vp, 'clientWidth', { value: 800, configurable: true })
        Object.defineProperty(vp, 'scrollHeight', { value: 1600, configurable: true })
        Object.defineProperty(vp, 'clientHeight', { value: 600, configurable: true })
        vp.scrollLeft = 400
        vp.scrollTop = 300
      }

      // 1. move mode: queued hover at (550, 450) must NOT teleport DEV-1 on stationary click at (334, 274)
      const { rerender } = render(
        <SvgSheetViewer
          id="floorplanSvg"
          title="E-100"
          svgMarkup={FLOORPLAN_SVG_WITH_DEV}
          isFloorplan
          activeTool="move"
          placedDevices={[SAMPLE_DEVICE]}
          onMoveDeviceTo={onMoveDeviceTo}
          onMoveAt={vi.fn()}
          onSelectEntity={onSelectEntity}
          onMarqueeSelect={onMarqueeSelect}
          onOpenFullscreen={vi.fn()}
        />,
      )
      const vp = document.getElementById('floorplanSvg') as HTMLElement
      const svgEl = vp.querySelector('.svg-markup-host > svg') as SVGSVGElement
      vi.spyOn(svgEl, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 668, 548))
      const devEl = svgEl.querySelector('[data-device-id="DEV-1"]') as Element

      act(() => {
        fireEvent.mouseMove(vp, { clientX: 550, clientY: 450 })
        fireEvent.mouseDown(devEl, { button: 0, clientX: 334, clientY: 274 })
        fireEvent.mouseUp(devEl, { button: 0, clientX: 334, clientY: 274 })
        fireEvent.click(devEl, { button: 0, clientX: 334, clientY: 274 })
      })
      expect(cafSpy).toHaveBeenCalled()
      expect(onMoveDeviceTo).toHaveBeenCalledTimes(0)
      expect(onSelectEntity).toHaveBeenCalledTimes(1)
      expect(onSelectEntity).toHaveBeenCalledWith({ kind: 'device', deviceId: 'DEV-1' })

      // 2. zoomed select mode: stationary click must NOT jump scrollLeft or swallow selection click
      onSelectEntity.mockClear()
      rerender(
        <SvgSheetViewer
          id="floorplanSvg"
          title="E-100"
          svgMarkup={FLOORPLAN_SVG_WITH_DEV}
          isFloorplan
          activeTool="select"
          placedDevices={[SAMPLE_DEVICE]}
          onMoveDeviceTo={onMoveDeviceTo}
          onSelectEntity={onSelectEntity}
          onMarqueeSelect={onMarqueeSelect}
          onOpenFullscreen={vi.fn()}
        />,
      )
      makeScrollable(vp)
      act(() => {
        fireEvent.mouseMove(vp, { clientX: 600, clientY: 500 })
        fireEvent.mouseDown(devEl, { button: 0, clientX: 200, clientY: 200 })
        fireEvent.mouseUp(devEl, { button: 0, clientX: 200, clientY: 200 })
        fireEvent.click(devEl, { button: 0, clientX: 200, clientY: 200 })
      })
      expect(vp.scrollLeft).toBe(400)
      expect(vp.scrollTop).toBe(300)
      expect(onSelectEntity).toHaveBeenCalledTimes(1)
      expect(onSelectEntity).toHaveBeenCalledWith({ kind: 'device', deviceId: 'DEV-1' })

      // 3. select + Shift+click on empty canvas: must NOT fire phantom onMarqueeSelect
      act(() => {
        fireEvent.mouseMove(vp, { clientX: 450, clientY: 350 })
        fireEvent.mouseDown(vp, { button: 0, shiftKey: true, clientX: 200, clientY: 200 })
        fireEvent.mouseUp(vp, { button: 0, shiftKey: true, clientX: 200, clientY: 200 })
        fireEvent.click(vp, { button: 0, shiftKey: true, clientX: 200, clientY: 200 })
      })
      expect(onMarqueeSelect).toHaveBeenCalledTimes(0)

      // 4. explicit pan mode: must NOT jerk scrollLeft/scrollTop on stationary click
      rerender(
        <SvgSheetViewer
          id="floorplanSvg"
          title="E-100"
          svgMarkup={FLOORPLAN_SVG_WITH_DEV}
          isFloorplan
          activeTool="pan"
          placedDevices={[SAMPLE_DEVICE]}
          onOpenFullscreen={vi.fn()}
        />,
      )
      vp.scrollLeft = 400
      vp.scrollTop = 300
      act(() => {
        fireEvent.mouseMove(vp, { clientX: 600, clientY: 500 })
        fireEvent.mouseDown(vp, { button: 0, clientX: 200, clientY: 200 })
        fireEvent.mouseUp(vp, { button: 0, clientX: 200, clientY: 200 })
      })
      expect(vp.scrollLeft).toBe(400)
      expect(vp.scrollTop).toBe(300)
    })

    it('cancels stale pre-mousedown queued rAF on stationary press-and-hold across 1 rAF tick in all 4 modes', () => {
      const capturedCbs: FrameRequestCallback[] = []
      let nextId = 1
      const queue = new Map<number, FrameRequestCallback>()
      vi.spyOn(window, 'requestAnimationFrame').mockImplementation((cb) => {
        capturedCbs.push(cb)
        const id = nextId++
        queue.set(id, cb)
        return id
      })
      vi.spyOn(window, 'cancelAnimationFrame').mockImplementation((id) => {
        queue.delete(id)
      })
      const flushAll = () => {
        const callbacks = Array.from(queue.entries())
        queue.clear()
        for (const [, cb] of callbacks) {
          cb(16)
        }
      }

      const onMoveDeviceTo = vi.fn()
      const onSelectEntity = vi.fn()
      const onMarqueeSelect = vi.fn()

      const { rerender } = render(
        <SvgSheetViewer
          id="floorplanSvg"
          title="E-100"
          svgMarkup={FLOORPLAN_SVG_WITH_DEV}
          isFloorplan
          activeTool="move"
          placedDevices={[SAMPLE_DEVICE]}
          onMoveDeviceTo={onMoveDeviceTo}
          onMoveAt={vi.fn()}
          onSelectEntity={onSelectEntity}
          onMarqueeSelect={onMarqueeSelect}
          onOpenFullscreen={vi.fn()}
        />,
      )
      const vp = document.getElementById('floorplanSvg') as HTMLElement
      const svgEl = vp.querySelector('.svg-markup-host > svg') as SVGSVGElement
      vi.spyOn(svgEl, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 668, 548))
      const devEl = svgEl.querySelector('[data-device-id="DEV-1"]') as Element

      // move hold across rAF tick (plus forcible stale callback invocation)
      act(() => {
        fireEvent.mouseMove(vp, { clientX: 550, clientY: 450 })
        fireEvent.mouseDown(devEl, { button: 0, clientX: 334, clientY: 274 })
        expect(queue.size).toBe(0)
        flushAll()
        capturedCbs[capturedCbs.length - 1]?.(16)
        fireEvent.mouseUp(devEl, { button: 0, clientX: 334, clientY: 274 })
        fireEvent.click(devEl, { button: 0, clientX: 334, clientY: 274 })
      })
      expect(onMoveDeviceTo).toHaveBeenCalledTimes(0)
      expect(onSelectEntity).toHaveBeenCalledTimes(1)

      // zoomed select hold + Shift+select hold
      onSelectEntity.mockClear()
      rerender(
        <SvgSheetViewer
          id="floorplanSvg"
          title="E-100"
          svgMarkup={FLOORPLAN_SVG_WITH_DEV}
          isFloorplan
          activeTool="select"
          placedDevices={[SAMPLE_DEVICE]}
          onSelectEntity={onSelectEntity}
          onMarqueeSelect={onMarqueeSelect}
          onOpenFullscreen={vi.fn()}
        />,
      )
      Object.defineProperty(vp, 'scrollWidth', { value: 2000, configurable: true })
      Object.defineProperty(vp, 'clientWidth', { value: 800, configurable: true })
      Object.defineProperty(vp, 'scrollHeight', { value: 1600, configurable: true })
      Object.defineProperty(vp, 'clientHeight', { value: 600, configurable: true })
      vp.scrollLeft = 400
      vp.scrollTop = 300

      act(() => {
        fireEvent.mouseMove(vp, { clientX: 600, clientY: 500 })
        fireEvent.mouseDown(devEl, { button: 0, clientX: 200, clientY: 200 })
        flushAll()
        fireEvent.mouseUp(devEl, { button: 0, clientX: 200, clientY: 200 })
        fireEvent.click(devEl, { button: 0, clientX: 200, clientY: 200 })
      })
      expect(vp.scrollLeft).toBe(400)
      expect(vp.scrollTop).toBe(300)
      expect(onSelectEntity).toHaveBeenCalledTimes(1)

      act(() => {
        fireEvent.mouseMove(vp, { clientX: 450, clientY: 350 })
        fireEvent.mouseDown(vp, { button: 0, shiftKey: true, clientX: 200, clientY: 200 })
        flushAll()
        fireEvent.mouseUp(vp, { button: 0, shiftKey: true, clientX: 200, clientY: 200 })
      })
      expect(onMarqueeSelect).toHaveBeenCalledTimes(0)

      // explicit pan hold
      rerender(
        <SvgSheetViewer
          id="floorplanSvg"
          title="E-100"
          svgMarkup={FLOORPLAN_SVG_WITH_DEV}
          isFloorplan
          activeTool="pan"
          placedDevices={[SAMPLE_DEVICE]}
          onOpenFullscreen={vi.fn()}
        />,
      )
      vp.scrollLeft = 400
      vp.scrollTop = 300
      act(() => {
        fireEvent.mouseMove(vp, { clientX: 600, clientY: 500 })
        fireEvent.mouseDown(vp, { button: 0, clientX: 200, clientY: 200 })
        flushAll()
        fireEvent.mouseUp(vp, { button: 0, clientX: 200, clientY: 200 })
      })
      expect(vp.scrollLeft).toBe(400)
      expect(vp.scrollTop).toBe(300)
    })

    it('still flushes real sub-frame move device drag and Shift+drag marquee on mouseup and suppresses trailing click', () => {
      const { flushAll } = makeManualRaf()
      const onMoveDeviceTo = vi.fn()
      const onSelectEntity = vi.fn()
      const onMarqueeSelect = vi.fn()

      const { rerender } = render(
        <SvgSheetViewer
          id="floorplanSvg"
          title="E-100"
          svgMarkup={FLOORPLAN_SVG_WITH_DEV}
          isFloorplan
          activeTool="move"
          placedDevices={[SAMPLE_DEVICE]}
          onMoveDeviceTo={onMoveDeviceTo}
          onMoveAt={vi.fn()}
          onSelectEntity={onSelectEntity}
          onMarqueeSelect={onMarqueeSelect}
          onOpenFullscreen={vi.fn()}
        />,
      )
      const vp = document.getElementById('floorplanSvg') as HTMLElement
      const svgEl = vp.querySelector('.svg-markup-host > svg') as SVGSVGElement
      vi.spyOn(svgEl, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 668, 548))
      const devEl = svgEl.querySelector('[data-device-id="DEV-1"]') as Element

      // Stale hover at (550, 450), then REAL post-mousedown sub-frame drag to (394, 214) -> (6000, 5000 mm)
      act(() => {
        fireEvent.mouseMove(vp, { clientX: 550, clientY: 450 })
        fireEvent.mouseDown(devEl, { button: 0, clientX: 334, clientY: 274 })
        fireEvent.mouseMove(vp, { clientX: 394, clientY: 214 })
        fireEvent.mouseUp(vp, { button: 0, clientX: 394, clientY: 214 })
        fireEvent.click(devEl, { button: 0, clientX: 394, clientY: 214 })
      })
      expect(onMoveDeviceTo).toHaveBeenCalledTimes(1)
      expect(onMoveDeviceTo).toHaveBeenCalledWith('DEV-1', 6000, 5000)
      expect(onSelectEntity).toHaveBeenCalledTimes(0)

      // Sub-frame Shift+drag marquee enclosing DEV-1 (334, 274)
      rerender(
        <SvgSheetViewer
          id="floorplanSvg"
          title="E-100"
          svgMarkup={FLOORPLAN_SVG_WITH_DEV}
          isFloorplan
          activeTool="select"
          placedDevices={[SAMPLE_DEVICE]}
          onSelectEntity={onSelectEntity}
          onMarqueeSelect={onMarqueeSelect}
          onOpenFullscreen={vi.fn()}
        />,
      )
      act(() => {
        fireEvent.mouseMove(vp, { clientX: 600, clientY: 500 })
        fireEvent.mouseDown(vp, { button: 0, shiftKey: true, clientX: 250, clientY: 200 })
        fireEvent.mouseMove(vp, { shiftKey: true, clientX: 400, clientY: 350 })
        fireEvent.mouseUp(vp, { button: 0, shiftKey: true, clientX: 400, clientY: 350 })
        fireEvent.click(devEl, { button: 0, clientX: 334, clientY: 274 })
      })
      expect(onMarqueeSelect).toHaveBeenCalledTimes(1)
      expect(onMarqueeSelect).toHaveBeenCalledWith(['DEV-1'])
      expect(onSelectEntity).toHaveBeenCalledTimes(0)

      // Same-tick mouseup (finish committed marquee) -> stationary Shift+click must NOT replay stale marqueeBox
      onMarqueeSelect.mockClear()
      act(() => {
        fireEvent.mouseDown(vp, { button: 0, shiftKey: true, clientX: 250, clientY: 200 })
        fireEvent.mouseMove(vp, { shiftKey: true, clientX: 400, clientY: 350 })
        flushAll()
      })
      act(() => {
        fireEvent.mouseUp(vp, { button: 0, shiftKey: true, clientX: 400, clientY: 350 })
        fireEvent.mouseDown(vp, { button: 0, shiftKey: true, clientX: 250, clientY: 200 })
        fireEvent.mouseUp(vp, { button: 0, shiftKey: true, clientX: 250, clientY: 200 })
      })
      expect(onMarqueeSelect).toHaveBeenCalledTimes(1)
    })

    it('invalidates cached svgRectRef across non-resizing vertical translations while keeping 30 hover frames at exactly 1 rect read', () => {
      const { flushAll } = makeManualRaf()
      const observedByCb = new Map<ResizeObserverCallback, Set<Element>>()
      const origRO = globalThis.ResizeObserver
      class TrackingResizeObserver {
        private els = new Set<Element>()
        constructor(cb: ResizeObserverCallback) {
          observedByCb.set(cb, this.els)
        }
        observe(target: Element) {
          this.els.add(target)
        }
        unobserve(target: Element) {
          this.els.delete(target)
        }
        disconnect() {
          this.els.clear()
        }
      }
      globalThis.ResizeObserver = TrackingResizeObserver as unknown as typeof ResizeObserver

      try {
        const onCursorMm = vi.fn()
        const onPlaceAt = vi.fn()
        const onContextMenuTarget = vi.fn()
        const onMarqueeSelect = vi.fn()
        const draftDev: CustomDeviceDraft = {
          device_id: 'CUST-1',
          room_id: 'R1',
          device_type: 'socket_twin',
          x_mm: 2000,
          y_mm: 2000,
        }

        const renderTree = (props: {
          activeTool?: 'select' | 'place' | 'measure' | 'array'
          arrayMode?: 'linear' | 'grid'
          pendingCustomDevices?: CustomDeviceDraft[]
        }) => (
          <div className="wb-app-frame">
            <div className="cad-top-chrome" />
            <header className="wb-telemetry-bar" />
            <div className="wb-top-options-host" />
            <div className="scroll-ancestor">
              <main className="wb-main">
                <SvgSheetViewer
                  id="floorplanSvg"
                  title="E-100"
                  svgMarkup={FLOORPLAN_SVG_A}
                  isFloorplan
                  activeTool={props.activeTool ?? 'select'}
                  arrayMode={props.arrayMode ?? 'linear'}
                  pendingCustomDevices={props.pendingCustomDevices ?? []}
                  onCursorMm={onCursorMm}
                  onPlaceAt={onPlaceAt}
                  onContextMenuTarget={onContextMenuTarget}
                  onMarqueeSelect={onMarqueeSelect}
                  onOpenFullscreen={vi.fn()}
                />
              </main>
            </div>
          </div>
        )

        const { rerender, unmount } = render(renderTree({}))
        const vp = document.getElementById('floorplanSvg') as HTMLElement
        const svgEl = vp.querySelector('.svg-markup-host > svg') as SVGSVGElement
        const shellEl = document.querySelector('.svg-sheet-shell') as Element
        const toolbarEl = document.querySelector('.svg-toolbar') as Element
        const wbMainEl = document.querySelector('.wb-main') as Element
        const topChromeEl = document.querySelector('.cad-top-chrome') as Element
        const telemetryEl = document.querySelector('.wb-telemetry-bar') as Element
        const topOptionsEl = document.querySelector('.wb-top-options-host') as Element
        const scrollAncestor = document.querySelector('.scroll-ancestor') as HTMLElement

        // Verify ResizeObserver watches toolbar, shell, .wb-main, and top chrome bars
        const allObserved = new Set<Element>()
        for (const set of observedByCb.values()) {
          for (const el of set) allObserved.add(el)
        }
        expect(allObserved.has(toolbarEl)).toBe(true)
        expect(allObserved.has(shellEl)).toBe(true)
        expect(allObserved.has(wbMainEl)).toBe(true)
        expect(allObserved.has(topChromeEl)).toBe(true)
        expect(allObserved.has(telemetryEl)).toBe(true)
        expect(allObserved.has(topOptionsEl)).toBe(true)

        let currentTop = 0
        const rectSpy = vi
          .spyOn(svgEl, 'getBoundingClientRect')
          .mockImplementation(() => new DOMRect(0, currentTop, 668, 548))

        // 30 uninterrupted hover mousemove frames -> EXACTLY 1 getBoundingClientRect() read!
        for (let i = 0; i < 30; i += 1) {
          act(() => {
            fireEvent.mouseMove(vp, { clientX: 100 + i * 5, clientY: 120 + i * 2 })
            flushAll()
          })
        }
        expect(rectSpy).toHaveBeenCalledTimes(1)

        const triggerHoverAtCenter = (expectedTop: number) => {
          currentTop = expectedTop
          const before = rectSpy.mock.calls.length
          act(() => {
            fireEvent.mouseMove(vp, { clientX: 334, clientY: 274 + expectedTop })
            flushAll()
          })
          expect(rectSpy).toHaveBeenCalledTimes(before + 1)
          expect(onCursorMm).toHaveBeenLastCalledWith({
            xMm: 5000,
            yMm: 4000,
            snapLabel: undefined,
          })
        }

        // 1. window passive scroll invalidation
        act(() => {
          window.dispatchEvent(new Event('scroll'))
        })
        triggerHoverAtCenter(24)

        // 2. capture-phase nested scrollable ancestor scroll (bubbles: false by DOM spec)
        act(() => {
          scrollAncestor.dispatchEvent(new Event('scroll', { bubbles: false }))
        })
        triggerHoverAtCenter(48)

        // 3. mouseLeave + mouseEnter (e.g. leaving canvas to toggle responsive stacked drawer)
        act(() => {
          fireEvent.mouseLeave(vp)
        })
        triggerHoverAtCenter(320)
        act(() => {
          fireEvent.mouseEnter(vp)
        })
        triggerHoverAtCenter(360)

        // 4. Discrete handleMouseDown (Shift+mousedown marquee origin reads fresh rect immediately)
        currentTop = 400
        const readsBeforeDown = rectSpy.mock.calls.length
        act(() => {
          fireEvent.mouseDown(vp, { button: 0, shiftKey: true, clientX: 334, clientY: 274 + 400 })
          fireEvent.mouseUp(vp, { button: 0, shiftKey: true, clientX: 334, clientY: 274 + 400 })
        })
        expect(rectSpy).toHaveBeenCalledTimes(readsBeforeDown + 1)

        // 5. Discrete handleContextMenu reads fresh shifted rect
        currentTop = 440
        const readsBeforeCtx = rectSpy.mock.calls.length
        act(() => {
          fireEvent.contextMenu(vp, { clientX: 334, clientY: 274 + 440 })
        })
        expect(rectSpy).toHaveBeenCalledTimes(readsBeforeCtx + 1)
        expect(onContextMenuTarget).toHaveBeenLastCalledWith(
          expect.objectContaining({ xMm: 5000, yMm: 4000 }),
        )

        // 6. Discrete handleViewportClick in place mode reads fresh shifted rect
        rerender(renderTree({ activeTool: 'place' }))
        // Prime cache at top=440
        act(() => {
          fireEvent.mouseMove(vp, { clientX: 334, clientY: 274 + 440 })
          flushAll()
        })
        currentTop = 482
        const readsBeforeClick = rectSpy.mock.calls.length
        act(() => {
          fireEvent.click(vp, { clientX: 334, clientY: 274 + 482 })
        })
        expect(rectSpy).toHaveBeenCalledTimes(readsBeforeClick + 1)
        expect(onPlaceAt).toHaveBeenLastCalledWith(5000, 4000, '')

        // 7. pendingCustomDevices 0 -> 1 (#pendingEditsBar mounts in-flow when Auto-Sync is OFF)
        rerender(renderTree({ activeTool: 'select', pendingCustomDevices: [] }))
        act(() => {
          fireEvent.mouseMove(vp, { clientX: 334, clientY: 274 + 482 })
          flushAll()
        })
        rerender(renderTree({ activeTool: 'select', pendingCustomDevices: [draftDev] }))
        triggerHoverAtCenter(524)

        // 8. arrayMode linear -> grid
        rerender(renderTree({ activeTool: 'array', arrayMode: 'linear', pendingCustomDevices: [draftDev] }))
        act(() => {
          fireEvent.mouseMove(vp, { clientX: 200, clientY: 200 })
          flushAll()
        })
        rerender(renderTree({ activeTool: 'array', arrayMode: 'grid', pendingCustomDevices: [draftDev] }))
        const readsBeforeGridHover = rectSpy.mock.calls.length
        currentTop = 550
        act(() => {
          fireEvent.mouseMove(vp, { clientX: 334, clientY: 274 + 550 })
          flushAll()
        })
        expect(rectSpy).toHaveBeenCalledTimes(readsBeforeGridHover + 1)

        // 9. pinnedDims 0 -> 1 -> 0 (Pin mounts "Clear 1 pin"; clearing tests hasPinnedDims alone)
        rerender(renderTree({ activeTool: 'measure' }))
        fireEvent.click(vp, { clientX: 100, clientY: 100 + 550 })
        fireEvent.click(vp, { clientX: 300, clientY: 100 + 550 })
        act(() => {
          fireEvent.mouseMove(vp, { clientX: 200, clientY: 200 + 550 })
          flushAll()
        })
        const pinBtn = Array.from(document.querySelectorAll('button')).find(
          (b) => b.textContent === 'Pin',
        ) as HTMLButtonElement
        expect(pinBtn).toBeDefined()
        fireEvent.click(pinBtn)
        const readsAfterPin = rectSpy.mock.calls.length
        currentTop = 580
        act(() => {
          fireEvent.mouseMove(vp, { clientX: 334, clientY: 274 + 580 })
          flushAll()
        })
        expect(rectSpy).toHaveBeenCalledTimes(readsAfterPin + 1)

        const clearPinBtn = Array.from(document.querySelectorAll('button')).find(
          (b) => b.textContent === 'Clear 1 pin',
        ) as HTMLButtonElement
        expect(clearPinBtn).toBeDefined()
        fireEvent.click(clearPinBtn)
        const readsAfterClearPin = rectSpy.mock.calls.length
        currentTop = 560
        act(() => {
          fireEvent.mouseMove(vp, { clientX: 334, clientY: 274 + 560 })
          flushAll()
        })
        expect(rectSpy).toHaveBeenCalledTimes(readsAfterClearPin + 1)

        // 10. ResizeObserver callback on .wb-main / .svg-toolbar / .svg-sheet-shell / top chrome bars
        rerender(renderTree({ activeTool: 'select' }))
        act(() => {
          fireEvent.mouseMove(vp, { clientX: 334, clientY: 274 + 560 })
          flushAll()
        })
        const layoutCb = Array.from(observedByCb.entries()).find(([, els]) => els.has(wbMainEl))?.[0]
        expect(layoutCb).toBeDefined()
        act(() => {
          layoutCb!([], {} as ResizeObserver)
        })
        triggerHoverAtCenter(620)

        // 11. Unmount cleanly disconnects all ResizeObserver targets
        unmount()
        const remainingObserved = Array.from(observedByCb.values()).reduce(
          (sum, set) => sum + set.size,
          0,
        )
        expect(remainingObserved).toBe(0)
      } finally {
        globalThis.ResizeObserver = origRO
      }
    })

    it('avoids redundant hoverSnap alternate-fiber bailout commits after place -> select transition', () => {
      const { flushAll } = makeManualRaf()
      let viewerCommits = 0

      const { rerender } = render(
        <Profiler
          id="viewer-hover"
          onRender={() => {
            viewerCommits += 1
          }}
        >
          <SvgSheetViewer
            id="floorplanSvg"
            title="E-100"
            svgMarkup={FLOORPLAN_SVG_A}
            isFloorplan
            activeTool="place"
            onCursorMm={vi.fn()}
            onOpenFullscreen={vi.fn()}
          />
        </Profiler>,
      )
      const vp = document.getElementById('floorplanSvg') as HTMLElement
      const svgEl = vp.querySelector('.svg-markup-host > svg') as SVGSVGElement
      vi.spyOn(svgEl, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 668, 548))

      // Populate hoverSnap in place mode
      act(() => {
        fireEvent.mouseMove(vp, { clientX: 250, clientY: 220 })
        flushAll()
      })

      // Switch to select mode
      rerender(
        <Profiler
          id="viewer-hover"
          onRender={() => {
            viewerCommits += 1
          }}
        >
          <SvgSheetViewer
            id="floorplanSvg"
            title="E-100"
            svgMarkup={FLOORPLAN_SVG_A}
            isFloorplan
            activeTool="select"
            onCursorMm={vi.fn()}
            onOpenFullscreen={vi.fn()}
          />
        </Profiler>,
      )

      // Move 1 clears hoverSnap (1 commit)
      const commitsBeforeMove1 = viewerCommits
      act(() => {
        fireEvent.mouseMove(vp, { clientX: 260, clientY: 230 })
        flushAll()
      })
      expect(viewerCommits - commitsBeforeMove1).toBe(1)

      // Moves 2..10 must produce STRICTLY 0 commits (no alternate-fiber bailout on move 2!)
      const commitsAfterMove1 = viewerCommits
      for (let i = 0; i < 9; i += 1) {
        act(() => {
          fireEvent.mouseMove(vp, { clientX: 270 + i * 10, clientY: 240 + i * 5 })
          flushAll()
        })
      }
      expect(viewerCommits).toBe(commitsAfterMove1)
    })
  })

  describe('P1-F3: Sanitize LRU, direct viewBox toggle, monotonic sheetKey & stable ResultsWorkspace', () => {
    it('enforces bounded exact-key LRU caching, XSS stripping, empty output caching, 32-entry and 8 MiB UTF-16 eviction, and oversized bypass', () => {
      const purifySpy = vi.spyOn(DOMPurify, 'sanitize')

      // Cache miss + hit with XSS stripping preserved
      const dirty =
        '<svg xmlns="http://www.w3.org/2000/svg" data-plan-x0="10" onload="alert(1)">' +
        '<style>.a{fill:red}</style><script>alert(2)</script>' +
        '<foreignObject><div>bad</div></foreignObject>' +
        '<rect data-room-id="R1" onclick="evil()" width="10" height="10" /></svg>'
      const first = sanitizeSvgMarkup(dirty)
      const second = sanitizeSvgMarkup(dirty)
      expect(first).toBe(second)
      expect(purifySpy).toHaveBeenCalledTimes(1)
      expect(first).not.toContain('<script')
      expect(first).not.toContain('onload')
      expect(first).not.toContain('onclick')
      expect(first).not.toContain('foreignObject')
      expect(first).toContain('<style>')
      expect(first).toContain('data-plan-x0="10"')

      // Empty sanitized output is cached as a hit
      purifySpy.mockClear()
      const emptyDirty = '<script>alert(1)</script>'
      expect(sanitizeSvgMarkup(emptyDirty)).toBe('')
      expect(sanitizeSvgMarkup(emptyDirty)).toBe('')
      expect(purifySpy).toHaveBeenCalledTimes(1)

      // Collision-free distinct same-length strings with identical prefix/suffix
      clearSanitizeSvgCache()
      purifySpy.mockClear()
      const sA = '<svg><text>AAAA_1_ZZZZ</text></svg>'
      const sB = '<svg><text>AAAA_2_ZZZZ</text></svg>'
      expect(sA.length).toBe(sB.length)
      expect(sanitizeSvgMarkup(sA)).toContain('AAAA_1_ZZZZ')
      expect(sanitizeSvgMarkup(sB)).toContain('AAAA_2_ZZZZ')
      expect(purifySpy).toHaveBeenCalledTimes(2)

      // 33rd entry evicts LRU while promoted entry0 stays cached
      clearSanitizeSvgCache()
      purifySpy.mockClear()
      const items = Array.from({ length: 33 }, (_, i) => `<svg data-k="${i}"/>`)
      for (let i = 0; i < 32; i += 1) {
        sanitizeSvgMarkup(items[i] ?? '')
      }
      expect(purifySpy).toHaveBeenCalledTimes(32)
      // Promote entry 0 to MRU
      sanitizeSvgMarkup(items[0] ?? '')
      expect(purifySpy).toHaveBeenCalledTimes(32)
      // Inserting entry 32 (33rd) evicts entry 1 (LRU), NOT entry 0
      sanitizeSvgMarkup(items[32] ?? '')
      expect(purifySpy).toHaveBeenCalledTimes(33)
      sanitizeSvgMarkup(items[0] ?? '')
      expect(purifySpy).toHaveBeenCalledTimes(33)
      sanitizeSvgMarkup(items[1] ?? '')
      expect(purifySpy).toHaveBeenCalledTimes(34)

      // 8 MiB UTF-16 byte budget eviction & oversized single-entry bypass (use stubbed purify to stay fast)
      clearSanitizeSvgCache()
      purifySpy.mockReset()
      purifySpy.mockImplementation((input) => String(input))

      const oneMibRaw = 'x'.repeat(512 * 1024) // 1 MiB UTF-16 raw + 1 MiB clean = 2 MiB per entry
      const chunk0 = `0${oneMibRaw.slice(1)}`
      const chunk1 = `1${oneMibRaw.slice(1)}`
      const chunk2 = `2${oneMibRaw.slice(1)}`
      const chunk3 = `3${oneMibRaw.slice(1)}`
      const chunk4 = `4${oneMibRaw.slice(1)}`
      sanitizeSvgMarkup(chunk0) // 2 MiB
      sanitizeSvgMarkup(chunk1) // 4 MiB
      sanitizeSvgMarkup(chunk2) // 6 MiB
      sanitizeSvgMarkup(chunk3) // 8 MiB (exact fit)
      expect(purifySpy).toHaveBeenCalledTimes(4)
      sanitizeSvgMarkup(chunk4) // evicts chunk0 to keep total <= 8 MiB
      expect(purifySpy).toHaveBeenCalledTimes(5)
      sanitizeSvgMarkup(chunk1) // still warm
      expect(purifySpy).toHaveBeenCalledTimes(5)
      sanitizeSvgMarkup(chunk0) // was evicted -> miss
      expect(purifySpy).toHaveBeenCalledTimes(6)

      // Oversized raw > 8 MiB bypasses WITHOUT evicting warm entry (chunk0 / chunk1)
      const warmProbe = '<svg id="warm"/>'
      clearSanitizeSvgCache()
      purifySpy.mockClear()
      sanitizeSvgMarkup(warmProbe)
      expect(purifySpy).toHaveBeenCalledTimes(1)

      const hugeRaw = 'h'.repeat(4 * 1024 * 1024 + 8) // > 8 MiB UTF-16 raw alone
      sanitizeSvgMarkup(hugeRaw)
      expect(purifySpy).toHaveBeenCalledTimes(2)
      sanitizeSvgMarkup(warmProbe) // STILL cached!
      expect(purifySpy).toHaveBeenCalledTimes(2)

      // Post-sanitize combined raw + clean > 8 MiB (raw = 5 MiB <= 8 MiB, raw+clean = 10 MiB > 8 MiB)
      const fiveMibRaw = 'm'.repeat(2.5 * 1024 * 1024)
      sanitizeSvgMarkup(fiveMibRaw)
      expect(purifySpy).toHaveBeenCalledTimes(3)
      sanitizeSvgMarkup(warmProbe) // STILL cached!
      expect(purifySpy).toHaveBeenCalledTimes(3)
    })

    it('toggles Plan/ISO by mutating viewBox/width/height on the SAME <svg> node under StrictMode without re-sanitizing and handles nested SVGs', () => {
      const purifySpy = vi.spyOn(DOMPurify, 'sanitize')
      const onOpenFullscreen = vi.fn()

      const { rerender } = render(
        <StrictMode>
          <SvgSheetViewer
            id="floorplanSvg"
            title="E-100"
            exportTitle="E-100 Combined Layout"
            svgMarkup={FLOORPLAN_SVG_A}
            isFloorplan
            onOpenFullscreen={onOpenFullscreen}
          />
        </StrictMode>,
      )

      const vp = document.getElementById('floorplanSvg') as HTMLElement
      const svgPlan = vp.querySelector('.svg-markup-host > svg') as SVGSVGElement
      expect(svgPlan).not.toBeNull()
      expect(svgPlan.getAttribute('viewBox')).toBe('166.00 116.00 668.00 548.00')
      expect(svgPlan.getAttribute('width')).toBe('668')
      expect(svgPlan.getAttribute('height')).toBe('548')
      expect(purifySpy).toHaveBeenCalledTimes(1)

      // Toggle to ISO Sheet: identical DOM node, original attrs restored, 0 extra DOMPurify calls
      fireEvent.click(document.getElementById('btnViewIsoSheet') as HTMLButtonElement)
      const svgIso = vp.querySelector('.svg-markup-host > svg') as SVGSVGElement
      expect(svgIso).toBe(svgPlan)
      expect(svgIso.getAttribute('viewBox')).toBe('0 0 1260 891')
      expect(svgIso.getAttribute('width')).toBe('1260')
      expect(svgIso.getAttribute('height')).toBe('891')
      expect(purifySpy).toHaveBeenCalledTimes(1)

      // Toggle back to Plan Focus: still identical DOM node
      fireEvent.click(document.getElementById('btnViewPlanFocus') as HTMLButtonElement)
      expect(vp.querySelector('.svg-markup-host > svg')).toBe(svgPlan)
      expect(svgPlan.getAttribute('viewBox')).toBe('166.00 116.00 668.00 548.00')
      expect(purifySpy).toHaveBeenCalledTimes(1)

      // Fullscreen receives untouched raw svgMarkup
      const fsBtn = document.querySelector('button[data-action="fullscreen"]') as HTMLButtonElement
      fireEvent.click(fsBtn)
      expect(onOpenFullscreen).toHaveBeenCalledWith('E-100 Combined Layout', FLOORPLAN_SVG_A)

      // Switch to paired nested-SVG sheet without data-plan-*: nested <svg> viewBoxes stay untouched
      rerender(
        <StrictMode>
          <SvgSheetViewer
            id="floorplanSvg"
            title="E-105"
            svgMarkup={PAIRED_NESTED_SVG}
            isFloorplan
            onOpenFullscreen={onOpenFullscreen}
          />
        </StrictMode>,
      )
      const rootPaired = vp.querySelector('.svg-markup-host > svg') as SVGSVGElement
      const nestedSvgs = rootPaired.querySelectorAll('svg.cy-plan')
      expect(rootPaired.getAttribute('viewBox')).toBe('0 0 1260 891')
      expect(nestedSvgs).toHaveLength(2)
      expect(nestedSvgs[0]?.getAttribute('viewBox')).toBe('0 0 400 300')
      expect(nestedSvgs[1]?.getAttribute('viewBox')).toBe('0 0 400 300')
    })

    it('restores originally absent width and height attributes via removeAttribute when toggling Plan -> ISO', () => {
      render(
        <SvgSheetViewer
          id="floorplanSvg"
          title="E-100"
          svgMarkup={FLOORPLAN_SVG_NO_WH}
          isFloorplan
          onOpenFullscreen={vi.fn()}
        />,
      )
      const vp = document.getElementById('floorplanSvg') as HTMLElement
      const svgEl = vp.querySelector('.svg-markup-host > svg') as SVGSVGElement
      expect(svgEl.getAttribute('viewBox')).toBe('166.00 116.00 668.00 548.00')
      expect(svgEl.getAttribute('width')).toBe('668')
      expect(svgEl.getAttribute('height')).toBe('548')

      fireEvent.click(document.getElementById('btnViewIsoSheet') as HTMLButtonElement)
      expect(svgEl.getAttribute('viewBox')).toBe('0 0 1260 891')
      expect(svgEl.hasAttribute('width')).toBe(false)
      expect(svgEl.hasAttribute('height')).toBe(false)
    })

    it('resets ruler, polyline, and array tool state across Sheet A -> Sheet B -> Sheet A via monotonic sheetKey', () => {
      const onPlaceArray = vi.fn()
      const { rerender } = render(
        <SvgSheetViewer
          id="floorplanSvg"
          title="E-100"
          svgMarkup={FLOORPLAN_SVG_A}
          isFloorplan
          activeTool="measure"
          measureMode="distance"
          onPlaceArray={onPlaceArray}
          onOpenFullscreen={vi.fn()}
        />,
      )

      const mockRect = () => {
        const svgEl = document.querySelector('#floorplanSvg .svg-markup-host > svg') as SVGSVGElement
        vi.spyOn(svgEl, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 668, 548))
      }
      const vp = document.getElementById('floorplanSvg') as HTMLElement

      // 1. Distance ruler on Sheet A -> switch to B -> back to A (must remain cleared!)
      mockRect()
      fireEvent.click(vp, { clientX: 100, clientY: 100 })
      fireEvent.click(vp, { clientX: 300, clientY: 100 })
      expect(document.getElementById('rulerReadout')).toBeInTheDocument()

      rerender(
        <SvgSheetViewer
          id="floorplanSvg"
          title="E-101"
          svgMarkup={FLOORPLAN_SVG_B}
          isFloorplan
          activeTool="measure"
          measureMode="distance"
          onPlaceArray={onPlaceArray}
          onOpenFullscreen={vi.fn()}
        />,
      )
      expect(document.getElementById('rulerReadout')).toBeNull()

      rerender(
        <SvgSheetViewer
          id="floorplanSvg"
          title="E-100"
          svgMarkup={FLOORPLAN_SVG_A}
          isFloorplan
          activeTool="measure"
          measureMode="distance"
          onPlaceArray={onPlaceArray}
          onOpenFullscreen={vi.fn()}
        />,
      )
      expect(document.getElementById('rulerReadout')).toBeNull()

      // 2. Polyline on Sheet A -> switch to B -> back to A
      rerender(
        <SvgSheetViewer
          id="floorplanSvg"
          title="E-100"
          svgMarkup={FLOORPLAN_SVG_A}
          isFloorplan
          activeTool="measure"
          measureMode="polyline"
          onPlaceArray={onPlaceArray}
          onOpenFullscreen={vi.fn()}
        />,
      )
      mockRect()
      fireEvent.click(vp, { clientX: 100, clientY: 100 })
      fireEvent.click(vp, { clientX: 250, clientY: 150 })
      expect(document.getElementById('polylineReadout')).toBeInTheDocument()

      rerender(
        <SvgSheetViewer
          id="floorplanSvg"
          title="E-101"
          svgMarkup={FLOORPLAN_SVG_B}
          isFloorplan
          activeTool="measure"
          measureMode="polyline"
          onPlaceArray={onPlaceArray}
          onOpenFullscreen={vi.fn()}
        />,
      )
      expect(document.getElementById('polylineReadout')).toBeNull()

      rerender(
        <SvgSheetViewer
          id="floorplanSvg"
          title="E-100"
          svgMarkup={FLOORPLAN_SVG_A}
          isFloorplan
          activeTool="measure"
          measureMode="polyline"
          onPlaceArray={onPlaceArray}
          onOpenFullscreen={vi.fn()}
        />,
      )
      expect(document.getElementById('polylineReadout')).toBeNull()

      // 3. Array start anchor on Sheet A -> switch to B -> back to A: single click sets new anchor, does NOT place
      rerender(
        <SvgSheetViewer
          id="floorplanSvg"
          title="E-100"
          svgMarkup={FLOORPLAN_SVG_A}
          isFloorplan
          activeTool="array"
          onPlaceArray={onPlaceArray}
          onOpenFullscreen={vi.fn()}
        />,
      )
      mockRect()
      fireEvent.click(vp, { clientX: 100, clientY: 100 })
      expect(onPlaceArray).not.toHaveBeenCalled()

      rerender(
        <SvgSheetViewer
          id="floorplanSvg"
          title="E-101"
          svgMarkup={FLOORPLAN_SVG_B}
          isFloorplan
          activeTool="array"
          onPlaceArray={onPlaceArray}
          onOpenFullscreen={vi.fn()}
        />,
      )
      rerender(
        <SvgSheetViewer
          id="floorplanSvg"
          title="E-100"
          svgMarkup={FLOORPLAN_SVG_A}
          isFloorplan
          activeTool="array"
          onPlaceArray={onPlaceArray}
          onOpenFullscreen={vi.fn()}
        />,
      )
      mockRect()
      fireEvent.click(vp, { clientX: 300, clientY: 300 })
      expect(onPlaceArray).not.toHaveBeenCalled()
    })

    it('preserves #floorplanSvg DOM identity, <svg> node, zoom & view mode across all 8 (cadDrawer, splitPlanSld, compareSource) states', () => {
      vi.spyOn(globalThis, 'fetch').mockImplementation(async () =>
        new Response('png', { status: 200, headers: { 'Content-Type': 'image/png' } }),
      )
      if (typeof URL.createObjectURL !== 'function') {
        Object.defineProperty(URL, 'createObjectURL', { value: () => 'blob:mock', configurable: true })
      } else {
        vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:mock')
      }
      if (typeof URL.revokeObjectURL !== 'function') {
        Object.defineProperty(URL, 'revokeObjectURL', { value: () => {}, configurable: true })
      }

      const data = makeSolveEnvelope(FLOORPLAN_SVG_A)
      const dict = getDict('en')
      const baseCrossCheck: BlueprintCrossCheckSnapshot = {
        sourcePdfName: 'villa.pdf',
        sourceFile: new File(['%PDF'], 'villa.pdf', { type: 'application/pdf' }),
        overallCoveragePct: 95,
        status: 'pass',
        detectedFeatures: [],
        notes: [],
        floors: [
          {
            pageNo: 1,
            floor: 'GF',
            titleHint: 'Ground Floor',
            roomCount: 1,
            areaM2: 40,
            crossCheck: null,
            thumbnailUrl: 'data:image/png;base64,iVBORw0KGgo=',
          },
        ],
      }

      function Harness({
        cadDrawer,
        splitPlanSld,
        crossCheck,
      }: {
        cadDrawer: CadDrawerMode
        splitPlanSld: boolean
        crossCheck: BlueprintCrossCheckSnapshot | null
      }) {
        const [, setDrawer] = useState<CadDrawerMode>(cadDrawer)
        return (
          <ResultsWorkspace
            config={TEST_CFG}
            dict={dict}
            uiLang="en"
            guideTabHtml="<p>Guide</p>"
            data={data}
            form={MINIMAL_FORM}
            isDirty={false}
            session={{ token: null, apiKey: '', tenantId: 'anonymous', user: null }}
            stage={{ kind: 'benchmark', template: 'apartment_3bed' }}
            benchmark="apartment_3bed"
            activeStage={2}
            activeTab="drawings"
            cadDrawer={cadDrawer}
            splitPlanSld={splitPlanSld}
            onToggleSplitPlanSld={vi.fn()}
            kbQuery=""
            onActiveTabChange={vi.fn()}
            onCadDrawerChange={setDrawer}
            planSheet="combined"
            onPlanSheetChange={vi.fn()}
            blueprintCrossCheck={crossCheck}
            overrides={EMPTY_CAD_OVERRIDES}
            pendingEditsCount={0}
            canUndo={false}
            canRedo={false}
            selection={{ kind: 'none' }}
            activeTool="select"
            placeDeviceType="socket_twin"
            anchorTarget="db"
            relocateMode={false}
            layerState={createInitialCadLayerState()}
            layerEntityCounts={{}}
            isDownloading={false}
            onSelect={vi.fn()}
            onToolChange={vi.fn()}
            onAnchorTargetChange={vi.fn()}
            onToggleRelocateMode={vi.fn()}
            onCancelCadMode={vi.fn()}
            onToggleHeatmap={vi.fn()}
            onDispatchLayer={vi.fn()}
            onOpenLayerManager={vi.fn()}
            onBlockedLockedLayer={vi.fn()}
            onSetDeviceLayer={vi.fn()}
            onResetLayers={vi.fn()}
            onSelectPlaceSymbol={vi.fn()}
            onStartRelocateAnchor={vi.fn()}
            onPatchCircuit={vi.fn()}
            onApplyOverrides={vi.fn()}
            onResetOverrides={vi.fn()}
            onUndo={vi.fn()}
            onRedo={vi.fn()}
            onPlaceAt={vi.fn()}
            onMoveAt={vi.fn()}
            onRelocateAnchor={vi.fn()}
            onCursorMm={vi.fn()}
            onFilesSelected={vi.fn()}
            onClearFiles={vi.fn()}
            onFloorRowChange={vi.fn()}
            onLayerChoiceChange={vi.fn()}
            onVectorPickChange={vi.fn()}
            onOpenBlueprintReview={vi.fn()}
            onExtractVectorFloors={vi.fn()}
            onCopyArchitectEmail={vi.fn()}
            onSelectDemo={vi.fn()}
            onTriggerFilePicker={vi.fn()}
            onDownloadZip={vi.fn()}
            onOpenHowToUse={vi.fn()}
            onOpenAuth={vi.fn()}
            onApiKeyChange={vi.fn()}
            onFormChange={vi.fn()}
            onOpenFullscreen={vi.fn()}
            onSearchKnowledge={vi.fn()}
            onStatus={vi.fn()}
          />
        )
      }

      const { rerender } = render(
        <Harness cadDrawer="none" splitPlanSld={false} crossCheck={baseCrossCheck} />,
      )

      const vp0 = document.getElementById('floorplanSvg') as HTMLElement
      const svg0 = vp0.querySelector('.svg-markup-host > svg') as SVGSVGElement
      expect(vp0).not.toBeNull()
      expect(svg0).not.toBeNull()

      // Switch to ISO Sheet + zoom to 125% to prove internal viewer state survives every toggle
      fireEvent.click(document.getElementById('btnViewIsoSheet') as HTMLButtonElement)
      fireEvent.click(document.querySelector('button[data-zoom="in"]') as HTMLButtonElement)
      expect(vp0.getAttribute('data-view-mode')).toBe('sheet')
      expect(document.getElementById('zoomLbl_floorplanSvg')?.textContent).toBe('125%')

      const setCompare = (want: boolean) => {
        const isOn = document.getElementById('sourceCompareSplit') !== null
        if (isOn !== want) {
          fireEvent.click(document.getElementById('btnToggleSourceCompare') as HTMLButtonElement)
        }
      }

      const transitions: Array<{ drawer: CadDrawerMode; split: boolean; compare: boolean }> = [
        { drawer: 'none', split: false, compare: false }, // 1
        { drawer: 'none', split: true, compare: false }, // 2
        { drawer: 'none', split: false, compare: true }, // 3
        { drawer: 'none', split: true, compare: true }, // 4 (compare takes precedence)
        { drawer: 'none', split: true, compare: false }, // direct compare+split -> split
        { drawer: 'tree', split: false, compare: false }, // 5
        { drawer: 'cad', split: false, compare: false }, // tree <-> cad
        { drawer: 'tree', split: true, compare: false }, // 6
        { drawer: 'tree', split: false, compare: true }, // 7
        { drawer: 'cad', split: true, compare: true }, // 8
        { drawer: 'none', split: false, compare: false }, // back to 1
      ]

      for (const t of transitions) {
        rerender(
          <Harness cadDrawer={t.drawer} splitPlanSld={t.split} crossCheck={baseCrossCheck} />,
        )
        setCompare(t.compare)

        const vpNow = document.getElementById('floorplanSvg')
        expect(vpNow).toBe(vp0)
        expect(vpNow?.querySelector('.svg-markup-host > svg')).toBe(svg0)
        expect(vpNow?.getAttribute('data-view-mode')).toBe('sheet')
        expect(document.getElementById('zoomLbl_floorplanSvg')?.textContent).toBe('125%')

        const outer = document.querySelector('.cad-workspace-split')
        expect(outer).not.toBeNull()
        expect(outer?.classList.contains('is-drawer-closed')).toBe(t.drawer === 'none')

        if (t.compare) {
          expect(document.getElementById('sourceCompareSplit')).toBeInTheDocument()
          expect(document.getElementById('splitPlanSldGrid')).toBeNull()
        } else if (t.split) {
          expect(document.getElementById('sourceCompareSplit')).toBeNull()
          expect(document.getElementById('splitPlanSldGrid')).toBeInTheDocument()
        } else {
          expect(document.getElementById('sourceCompareSplit')).toBeNull()
          expect(document.getElementById('splitPlanSldGrid')).toBeNull()
        }
      }

      // Empty floors edge case with compare toggled on does not crash or remount
      setCompare(true)
      rerender(
        <Harness
          cadDrawer="none"
          splitPlanSld={false}
          crossCheck={{ ...baseCrossCheck, floors: [] }}
        />,
      )
      expect(document.getElementById('sourceCompareSplit')).toBeNull()
      expect(document.getElementById('floorplanSvg')).toBe(vp0)
      expect(vp0.querySelector('.svg-markup-host > svg')).toBe(svg0)
    })
  })

  describe('P1-F7a: Upfront !orthoLocked wall skip & smart wall angle skip', () => {
    it('makes 0 wallSegments element reads when orthoLocked while keeping ALIGN, GRID, and anchorMm=null wall snap', () => {
      let elementReads = 0
      const rawWalls: WallSegmentMm[] = [{ x1: 1000, y1: 1000, x2: 4000, y2: 1000 }]
      const trackedWalls = new Proxy(rawWalls, {
        get(target, prop, receiver) {
          if (prop === '0' || prop === Symbol.iterator) {
            elementReads += 1
          }
          return Reflect.get(target, prop, receiver)
        },
      })

      // 1. shiftKey horizontal ortho lock: 0 wall reads, preserves device ALIGN on free axis (x)
      const resAlignH = resolveSnappedPoint(
        { xMm: 2480, yMm: 1040 },
        {
          aids: { ...DEFAULT_DRAFTING_AIDS, osnapEnabled: true, orthoEnabled: false, snapEnabled: true, gridStepMm: 100 },
          wallSegments: trackedWalls,
          devicePoints: [{ xMm: 2500, yMm: 3000 }],
          anchorMm: { xMm: 1000, yMm: 1000 },
          shiftKey: true,
        },
      )
      expect(elementReads).toBe(0)
      expect(resAlignH.kind).toBe('align')
      expect(resAlignH.orthoLocked).toBe('h')
      expect(resAlignH.xMm).toBe(2500)
      expect(resAlignH.yMm).toBe(1000)

      // 2. orthoEnabled vertical ortho lock: 0 wall reads, preserves GRID on free axis (y)
      const resGridV = resolveSnappedPoint(
        { xMm: 1020, yMm: 2470 },
        {
          aids: { ...DEFAULT_DRAFTING_AIDS, osnapEnabled: true, orthoEnabled: true, snapEnabled: true, gridStepMm: 100 },
          wallSegments: trackedWalls,
          devicePoints: [],
          anchorMm: { xMm: 1000, yMm: 1000 },
          shiftKey: false,
        },
      )
      expect(elementReads).toBe(0)
      expect(resGridV.kind).toBe('grid')
      expect(resGridV.label).toBe('ORTHO · 100')
      expect(resGridV.orthoLocked).toBe('v')
      expect(resGridV.xMm).toBe(1000)
      expect(resGridV.yMm).toBe(2500)

      // 3. Fallback none with ORTHO label when snapEnabled is false
      const resNone = resolveSnappedPoint(
        { xMm: 2433, yMm: 1015 },
        {
          aids: { ...DEFAULT_DRAFTING_AIDS, osnapEnabled: true, orthoEnabled: true, snapEnabled: false },
          wallSegments: trackedWalls,
          devicePoints: [],
          anchorMm: { xMm: 1000, yMm: 1000 },
        },
      )
      expect(elementReads).toBe(0)
      expect(resNone).toEqual({ xMm: 2433, yMm: 1000, kind: 'none', label: 'ORTHO', orthoLocked: 'h' })

      // 4. anchorMm === null: ortho is NOT locked, so wall OSNAP still scans & snaps to END!
      const resNoAnchor = resolveSnappedPoint(
        { xMm: 1030, yMm: 1020 },
        {
          aids: { ...DEFAULT_DRAFTING_AIDS, osnapEnabled: true, orthoEnabled: true, snapEnabled: true },
          wallSegments: trackedWalls,
          anchorMm: null,
          shiftKey: true,
        },
      )
      expect(elementReads).toBeGreaterThan(0)
      expect(resNoAnchor.kind).toBe('end')
      expect(resNoAnchor.xMm).toBe(1000)
      expect(resNoAnchor.yMm).toBe(1000)
    })

    it('skips computeSmartWallAngleMm during mousemove when placeAngleDeg !== null and recomputes when toggled back to null while stationary', () => {
      const { flushAll } = makeManualRaf()
      const angleSpy = vi.spyOn(cadGeometry, 'computeSmartWallAngleMm')

      const { rerender } = render(
        <SvgSheetViewer
          id="floorplanSvg"
          title="E-100"
          svgMarkup={FLOORPLAN_SVG_A}
          isFloorplan
          activeTool="place"
          placeAngleDeg={45}
          onOpenFullscreen={vi.fn()}
        />,
      )

      const vp = document.getElementById('floorplanSvg') as HTMLElement
      const svgEl = vp.querySelector('.svg-markup-host > svg') as SVGSVGElement
      vi.spyOn(svgEl, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 668, 548))

      // Moving pointer with manual angle locked (45 deg): 0 calls
      act(() => {
        fireEvent.mouseMove(vp, { clientX: 250, clientY: 180 })
        flushAll()
      })
      expect(angleSpy).toHaveBeenCalledTimes(0)

      // Pressing 'O' transitions placeAngleDeg 45 -> null while stationary: recomputes once immediately
      rerender(
        <SvgSheetViewer
          id="floorplanSvg"
          title="E-100"
          svgMarkup={FLOORPLAN_SVG_A}
          isFloorplan
          activeTool="place"
          placeAngleDeg={null}
          onOpenFullscreen={vi.fn()}
        />,
      )
      expect(angleSpy).toHaveBeenCalledTimes(1)

      // Moving pointer again with placeAngleDeg === null: runs exactly once (not doubled!)
      act(() => {
        fireEvent.mouseMove(vp, { clientX: 300, clientY: 220 })
        flushAll()
      })
      expect(angleSpy).toHaveBeenCalledTimes(2)
    })

    it('treats falsy placeAngleDeg={0} as locked manual angle and recomputes once on 0 -> null while stationary', () => {
      const { flushAll } = makeManualRaf()
      const angleSpy = vi.spyOn(cadGeometry, 'computeSmartWallAngleMm')

      const { rerender } = render(
        <SvgSheetViewer
          id="floorplanSvg"
          title="E-100"
          svgMarkup={FLOORPLAN_SVG_A}
          isFloorplan
          activeTool="place"
          placeAngleDeg={0}
          onOpenFullscreen={vi.fn()}
        />,
      )
      const vp = document.getElementById('floorplanSvg') as HTMLElement
      const svgEl = vp.querySelector('.svg-markup-host > svg') as SVGSVGElement
      vi.spyOn(svgEl, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 668, 548))

      act(() => {
        fireEvent.mouseMove(vp, { clientX: 250, clientY: 180 })
        flushAll()
      })
      expect(angleSpy).toHaveBeenCalledTimes(0)

      rerender(
        <SvgSheetViewer
          id="floorplanSvg"
          title="E-100"
          svgMarkup={FLOORPLAN_SVG_A}
          isFloorplan
          activeTool="place"
          placeAngleDeg={null}
          onOpenFullscreen={vi.fn()}
        />,
      )
      expect(angleSpy).toHaveBeenCalledTimes(1)
    })
  })
})
