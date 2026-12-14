import { fireEvent, render } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { SvgSheetViewer } from '../components/SvgSheetViewer'
import { applyZoomAnchor, captureZoomAnchor, computeWheelZoomPct } from '../utils/zoomMath'

const SAMPLE_FLOORPLAN_SVG =
  '<svg xmlns="http://www.w3.org/2000/svg" class="cy-plan" ' +
  'viewBox="0 0 1260 891" width="1260" height="891" ' +
  'data-minx="0.00" data-maxy="8000.00" data-scale="0.060000" ' +
  'data-pad-left="200.00" data-pad-top="150.00" ' +
  'data-plan-x0="166.00" data-plan-y0="116.00" ' +
  'data-plan-w="668.00" data-plan-h="548.00">' +
  '<rect class="room-poly" data-room-id="R1" x="200" y="150" width="600" height="480" fill="#fff" />' +
  '</svg>'

describe('SvgSheetViewer Plan Focus, Scroll-to-Zoom & Drag-Pan', () => {
  it('defaults floorplans to cropped Plan Focus, switches cleanly to full ISO Sheet, preserves full ISO markup for Fullscreen, and projects ghost pins accurately', () => {
    const onOpenFullscreen = vi.fn()
    render(
      <SvgSheetViewer
        id="floorplanSvg"
        title=""
        exportTitle="E-100 Combined Layout"
        svgMarkup={SAMPLE_FLOORPLAN_SVG}
        isFloorplan
        pendingCustomDevices={[
          {
            device_id: 'CUSTOM-1',
            device_type: 'luminaire',
            x_mm: 5000,
            y_mm: 4000,
            room_id: 'R1',
          },
        ]}
        onOpenFullscreen={onOpenFullscreen}
      />,
    )

    const vp = document.getElementById('floorplanSvg')
    expect(vp?.getAttribute('data-view-mode')).toBe('plan')

    // In Plan Focus mode, root viewBox is tightly cropped to data-plan-*
    const planSvg = vp?.querySelector('svg')
    expect(planSvg?.getAttribute('viewBox')).toBe('166.00 116.00 668.00 548.00')

    // Ghost pin at (5000, 4000) -> sx = 200 + 300 = 500, sy = 150 + 240 = 390
    // Relative to plan viewBox (166, 116, 668, 548) -> left = 50.0%, top = 50.0%
    const pin = document.querySelector('.cad-ghost-pin') as HTMLElement | null
    expect(pin).not.toBeNull()
    expect(Number.parseFloat(pin?.style.left ?? '0')).toBeCloseTo(50.0, 1)
    expect(Number.parseFloat(pin?.style.top ?? '0')).toBeCloseTo(50.0, 1)

    // Opening Fullscreen always passes the untouched full ISO 5457 SVG
    fireEvent.click(
      Array.from(document.querySelectorAll('button')).find(
        (b) => b.textContent === 'Fullscreen',
      ) as HTMLButtonElement,
    )
    expect(onOpenFullscreen).toHaveBeenCalledWith('E-100 Combined Layout', SAMPLE_FLOORPLAN_SVG)

    // Toggle to ISO Sheet restores the full 0 0 1260 891 paper viewBox & updates pin projection
    fireEvent.click(document.getElementById('btnViewIsoSheet') as HTMLButtonElement)
    expect(vp?.getAttribute('data-view-mode')).toBe('sheet')
    expect(vp?.querySelector('svg')?.getAttribute('viewBox')).toBe('0 0 1260 891')
    const pinSheet = document.querySelector('.cad-ghost-pin') as HTMLElement | null
    expect(Number.parseFloat(pinSheet?.style.left ?? '0')).toBeCloseTo((500 / 1260) * 100, 1)
    expect(Number.parseFloat(pinSheet?.style.top ?? '0')).toBeCloseTo((390 / 891) * 100, 1)
  })

  it('zooms directly with plain mouse wheel (no Ctrl required) up to 600% and resets cleanly on Fit', () => {
    render(
      <SvgSheetViewer
        id="wheelPlan"
        title="E-100"
        svgMarkup={SAMPLE_FLOORPLAN_SVG}
        isFloorplan
        onOpenFullscreen={vi.fn()}
      />,
    )

    const vp = document.getElementById('wheelPlan') as HTMLElement
    const zoomLbl = document.getElementById('zoomLbl_wheelPlan') as HTMLElement
    expect(zoomLbl.textContent).toBe('100%')

    // Plain scroll UP zooms IN immediately without holding Ctrl/Meta
    fireEvent.wheel(vp, { deltaY: -100, clientX: 400, clientY: 300 })
    const afterOne = Number.parseInt(zoomLbl.textContent ?? '0', 10)
    expect(afterOne).toBeGreaterThan(110)
    expect(vp.classList.contains('is-fit')).toBe(false)

    // Repeated wheel scroll reaches 600% ceiling (past legacy 350% cap)
    for (let i = 0; i < 16; i += 1) {
      fireEvent.wheel(vp, { deltaY: -120, clientX: 400, clientY: 300 })
    }
    expect(zoomLbl.textContent).toBe('600%')

    // Scrolling DOWN zooms back out
    fireEvent.wheel(vp, { deltaY: 120, clientX: 400, clientY: 300 })
    expect(Number.parseInt(zoomLbl.textContent ?? '0', 10)).toBeLessThan(600)

    // Fit restores 100% and fit mode
    fireEvent.click(document.querySelector('button[data-zoom="fit"]') as HTMLButtonElement)
    expect(zoomLbl.textContent).toBe('100%')
    expect(vp.classList.contains('is-fit')).toBe(true)
  })

  it('anchors cursor position accurately during zoom and scales trackpad/pinch deltas smoothly', () => {
    expect(computeWheelZoomPct(100, { deltaY: -100, deltaMode: 0, ctrlKey: false })).toBe(120)
    expect(computeWheelZoomPct(100, { deltaY: -6, deltaMode: 0, ctrlKey: false })).toBe(101)
    expect(computeWheelZoomPct(100, { deltaY: -10, deltaMode: 0, ctrlKey: true })).toBe(108)
    expect(computeWheelZoomPct(600, { deltaY: -100, deltaMode: 0, ctrlKey: false })).toBe(600)
    expect(computeWheelZoomPct(50, { deltaY: 100, deltaMode: 0, ctrlKey: false })).toBe(50)

    const vp = document.createElement('div')
    const stage = document.createElement('div')
    vp.scrollLeft = 0
    vp.scrollTop = 0
    vp.getBoundingClientRect = () => new DOMRect(0, 0, 1000, 700)
    // Before zoom: 800x600 stage centered at (100, 50)
    stage.getBoundingClientRect = () => new DOMRect(100, 50, 800, 600)
    const anchor = captureZoomAnchor(vp, stage, 700, 350)
    expect(anchor.fx).toBeCloseTo(0.75, 4)
    expect(anchor.fy).toBeCloseTo(0.5, 4)

    // After 200% zoom: 1600x1200 stage starting at (2, 2)
    stage.getBoundingClientRect = () => new DOMRect(2, 2, 1600, 1200)
    applyZoomAnchor(vp, stage, anchor)
    // targetX = 2 + 0.75 * 1600 = 1202; cursorX = 700 -> scrollLeft = 502
    expect(vp.scrollLeft).toBe(502)
    // targetY = 2 + 0.50 * 1200 = 602; cursorY = 350 -> scrollTop = 252
    expect(vp.scrollTop).toBe(252)
  })

  it('renders zoomed floorplans as native vectors without CSS transform scale() or will-change bitmap upscaling', () => {
    const origClientW = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'clientWidth')
    const origClientH = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'clientHeight')
    Object.defineProperty(HTMLElement.prototype, 'clientWidth', {
      configurable: true,
      get() {
        return (this as HTMLElement).id === 'crispZoomPlan' ? 1004 : 0
      },
    })
    Object.defineProperty(HTMLElement.prototype, 'clientHeight', {
      configurable: true,
      get() {
        return (this as HTMLElement).id === 'crispZoomPlan' ? 704 : 0
      },
    })

    try {
      render(
        <SvgSheetViewer
          id="crispZoomPlan"
          title="E-100"
          svgMarkup={SAMPLE_FLOORPLAN_SVG}
          isFloorplan
          onOpenFullscreen={vi.fn()}
        />,
      )

      const vp = document.getElementById('crispZoomPlan') as HTMLElement
      const stage = vp.querySelector('.svg-canvas-stage') as HTMLElement
      const innerStage = vp.querySelector('.svg-gpu-stage') as HTMLElement
      expect(stage).not.toBeNull()
      expect(innerStage).not.toBeNull()
      expect(stage.classList.contains('has-fixed-size')).toBe(true)

      const baseW = Number.parseFloat(stage.style.width)
      const baseH = Number.parseFloat(stage.style.height)
      expect(baseW).toBeGreaterThan(120)
      expect(baseH).toBeGreaterThan(120)

      // Zoom in to 300% (+25% eight times from 100%)
      const zoomInBtn = document.querySelector('button[data-zoom="in"]') as HTMLButtonElement
      for (let i = 0; i < 8; i += 1) {
        fireEvent.click(zoomInBtn)
      }
      expect(document.getElementById('zoomLbl_crispZoomPlan')?.textContent).toBe('300%')

      // Outer stage grows to 3x native pixel dimensions
      expect(Number.parseFloat(stage.style.width)).toBeCloseTo(baseW * 3, 0)
      expect(Number.parseFloat(stage.style.height)).toBeCloseTo(baseH * 3, 0)

      // Inner stage fills 100% natively — NEVER CSS transform: scale() or will-change: transform
      expect(innerStage.style.width).toBe('100%')
      expect(innerStage.style.height).toBe('100%')
      expect(innerStage.style.transform).toBe('')
      expect(innerStage.style.willChange).toBe('')
    } finally {
      if (origClientW) {
        Object.defineProperty(HTMLElement.prototype, 'clientWidth', origClientW)
      } else {
        delete (HTMLElement.prototype as { clientWidth?: number }).clientWidth
      }
      if (origClientH) {
        Object.defineProperty(HTMLElement.prototype, 'clientHeight', origClientH)
      } else {
        delete (HTMLElement.prototype as { clientHeight?: number }).clientHeight
      }
    }
  })

  it('translates the dragged SVG device live under the cursor, sizes the overlay 100%x100%, and leaves no blue circle after move is applied', () => {
    const svgWithDev =
      '<svg xmlns="http://www.w3.org/2000/svg" class="cy-plan" ' +
      'viewBox="0 0 1260 891" width="1260" height="891" ' +
      'data-minx="0.00" data-maxy="8000.00" data-scale="0.060000" ' +
      'data-pad-left="200.00" data-pad-top="150.00" ' +
      'data-plan-x0="166.00" data-plan-y0="116.00" ' +
      'data-plan-w="668.00" data-plan-h="548.00">' +
      '<rect class="room-poly" data-room-id="R1" x="200" y="150" width="600" height="480" fill="#fff" />' +
      '<circle data-device-id="DEV-L1" cx="500" cy="390" r="6" fill="#fff" stroke="#92400e" />' +
      '</svg>'
    const initialDev = {
      device_id: 'DEV-L1',
      device_type: 'luminaire',
      label: 'L1',
      ip_rating: 'IP20',
      room_id: 'R1',
      floor: 'GF',
      location_mm: { x_mm: 5000, y_mm: 4000 },
      mounting_height_mm: 2900,
      wall_angle_deg: 0,
    }
    const onMoveDeviceTo = vi.fn()
    const origRaf = window.requestAnimationFrame
    window.requestAnimationFrame = ((cb: FrameRequestCallback) => {
      cb(0)
      return 1
    }) as typeof window.requestAnimationFrame

    try {
      const { rerender } = render(
        <SvgSheetViewer
          id="moveFixPlan"
          title="E-100"
          svgMarkup={svgWithDev}
          isFloorplan
          activeTool="move"
          selection={{ kind: 'device', deviceId: 'DEV-L1' }}
          placedDevices={[initialDev]}
          onMoveDeviceTo={onMoveDeviceTo}
          onOpenFullscreen={vi.fn()}
        />,
      )

      const vp = document.getElementById('moveFixPlan') as HTMLElement
      const svgEl = vp.querySelector('.svg-markup-host > svg') as SVGSVGElement
      vi.spyOn(svgEl, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 668, 548))
      const devEl = svgEl.querySelector('[data-device-id="DEV-L1"]') as Element

      // Press and drag DEV-L1 right by +60px (+1000mm) and up by -60px (+1000mm)
      fireEvent.mouseDown(devEl, { button: 0, clientX: 334, clientY: 274 })
      fireEvent.mouseMove(vp, { clientX: 394, clientY: 214 })

      // 1. Actual SVG symbol translates live during drag
      expect(devEl.getAttribute('transform')).toContain('translate(60.0 -60.0)')

      // 2. Vector overlay SVG explicitly declares 100%x100% and never draws solid filled blue blobs
      const ovSvg = vp.querySelector('svg.cad-ruler-overlay') as SVGSVGElement | null
      expect(ovSvg).not.toBeNull()
      expect(ovSvg?.getAttribute('width')).toBe('100%')
      expect(ovSvg?.getAttribute('height')).toBe('100%')
      const filledCircles = Array.from(ovSvg?.querySelectorAll('circle') ?? []).filter(
        (c) => c.getAttribute('fill') && c.getAttribute('fill') !== 'none',
      )
      expect(filledCircles).toHaveLength(0)

      fireEvent.mouseUp(vp, { button: 0, clientX: 394, clientY: 214 })
      expect(onMoveDeviceTo).toHaveBeenCalledWith('DEV-L1', 6000, 5000)

      // 3. Once Auto-Sync updates placedDevices to the new coordinate, NO leftover move overlay remains
      rerender(
        <SvgSheetViewer
          id="moveFixPlan"
          title="E-100"
          svgMarkup={svgWithDev}
          isFloorplan
          activeTool="select"
          selection={{ kind: 'device', deviceId: 'DEV-L1' }}
          movedDevicesMm={{ 'DEV-L1': [6000, 5000] }}
          placedDevices={[{ ...initialDev, location_mm: { x_mm: 6000, y_mm: 5000 } }]}
          onMoveDeviceTo={onMoveDeviceTo}
          onOpenFullscreen={vi.fn()}
        />,
      )
      expect(vp.querySelector('svg.cad-ruler-overlay')).toBeNull()
    } finally {
      window.requestAnimationFrame = origRaf
    }
  })
})


