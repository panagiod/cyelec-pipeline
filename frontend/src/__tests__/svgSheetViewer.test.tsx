import { fireEvent, render } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { SvgSheetViewer } from '../components/SvgSheetViewer'

const SAMPLE_FLOORPLAN_SVG =
  '<svg xmlns="http://www.w3.org/2000/svg" class="cy-plan" ' +
  'viewBox="0 0 1260 891" width="1260" height="891" ' +
  'data-minx="0.00" data-maxy="8000.00" data-scale="0.060000" ' +
  'data-pad-left="200.00" data-pad-top="150.00" ' +
  'data-plan-x0="166.00" data-plan-y0="116.00" ' +
  'data-plan-w="668.00" data-plan-h="548.00">' +
  '<rect x="200" y="150" width="600" height="480" fill="#fff" />' +
  '</svg>'

describe('SvgSheetViewer Plan Focus vs ISO Sheet framing', () => {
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
})
