import { fireEvent, render } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { buildScopedCadCss } from '../cad/layerCss'
import { extractRoomFocusBox, type ParsedSvgGeom } from '../cad/useSvgViewport'
import { SvgSheetViewer } from '../components/SvgSheetViewer'

const MULTI_ROOM_SVG =
  '<svg xmlns="http://www.w3.org/2000/svg" class="cy-plan" ' +
  'viewBox="0 0 1260 891" width="1260" height="891" ' +
  'data-minx="0.00" data-maxy="8000.00" data-scale="0.060000" ' +
  'data-pad-left="200.00" data-pad-top="150.00" ' +
  'data-plan-x0="166.00" data-plan-y0="116.00" ' +
  'data-plan-w="668.00" data-plan-h="548.00">' +
  '<polygon class="room-poly" data-layer="rooms" data-cad-layer="rooms" data-room-id="R1" ' +
  'points="200.0,150.0 500.0,150.0 500.0,450.0 200.0,450.0" fill="#fafbfc" />' +
  '<polygon class="room-poly" data-layer="rooms" data-cad-layer="rooms" data-room-id="R2" ' +
  'points="500.0,150.0 740.0,150.0 740.0,390.0 500.0,390.0" fill="#fafbfc" />' +
  '<polygon class="room-poly" data-layer="rooms" data-cad-layer="rooms" data-room-id="R3" ' +
  'points="200.0,450.0 260.0,450.0 260.0,510.0 200.0,510.0" fill="#f1f5f9" />' +
  '<g data-device-id="DEV_R1" data-room-id="R1" data-cad-layer="e_sockets"><circle cx="300" cy="250" r="6" /></g>' +
  '<g data-device-id="DEV_R2" data-room-id="R2" data-cad-layer="e_sockets"><circle cx="620" cy="270" r="6" /></g>' +
  '</svg>'

const SAMPLE_GEOM: ParsedSvgGeom = {
  fullVb: { x: 0, y: 0, w: 1260, h: 891 },
  planBox: { x: 166, y: 116, w: 668, h: 548 },
  archMeta: { minx: 0, maxy: 8000, scale: 0.06, padLeft: 200, padTop: 150 },
}

describe('Per-Room Floorplan Mode', () => {
  it('extractRoomFocusBox crops tightly to the target room polygon with architectural wall margin and min span for micro rooms', () => {
    // R2 spans x:[500, 740] (240px), y:[150, 390] (240px); 850 * 0.06 = 51.0px margin
    const boxR2 = extractRoomFocusBox(MULTI_ROOM_SVG, 'R2', SAMPLE_GEOM)
    expect(boxR2).not.toBeNull()
    expect(boxR2!.x).toBeCloseTo(500 - 51.0, 1)
    expect(boxR2!.y).toBeCloseTo(150 - 51.0, 1)
    expect(boxR2!.w).toBeCloseTo(240 + 102.0, 1)
    expect(boxR2!.h).toBeCloseTo(240 + 102.0, 1)
    // Strictly smaller than the full floorplan crop
    expect(boxR2!.w).toBeLessThan(SAMPLE_GEOM.planBox!.w * 0.6)

    // Micro WC R3 (60x60px = 1m x 1m) respects minimum span (2400 * 0.06 = 144px)
    const boxR3 = extractRoomFocusBox(MULTI_ROOM_SVG, 'R3', SAMPLE_GEOM)
    expect(boxR3).not.toBeNull()
    expect(boxR3!.w).toBeGreaterThanOrEqual(144)
    expect(boxR3!.h).toBeGreaterThanOrEqual(144)

    // Unknown room falls back cleanly to null
    expect(extractRoomFocusBox(MULTI_ROOM_SVG, 'NON_EXISTENT', SAMPLE_GEOM)).toBeNull()
  })

  it('buildScopedCadCss isolates the focused room cleanly in both dim and hide modes without flooding fill', () => {
    const dimCss = buildScopedCadCss({
      id: 'floorplanSvg',
      isFloorplan: true,
      activeTool: 'select',
      relocateActive: false,
      brushCircuitId: '',
      selection: { kind: 'room', roomId: 'R2' },
      selectedDeviceIds: [],
      deletedDeviceIds: [],
      hiddenLayers: {},
      focusedRoomId: 'R2',
      roomContextMode: 'dim',
    })
    expect(dimCss).toContain('[data-room-id]:not([data-room-id="R2"]):not(.room-poly) { opacity: 0.14 !important; pointer-events: none !important; }')
    expect(dimCss).toContain('.room-poly[data-room-id="R2"] { stroke: #0f4c81 !important; stroke-width: 2.2 !important; }')
    // Must NOT flood the active focused room with solid blue fill
    expect(dimCss).not.toContain('fill: #dbeafe')

    const hideCss = buildScopedCadCss({
      id: 'floorplanSvg',
      isFloorplan: true,
      activeTool: 'select',
      relocateActive: false,
      brushCircuitId: '',
      selection: { kind: 'none' },
      selectedDeviceIds: [],
      deletedDeviceIds: [],
      hiddenLayers: {},
      focusedRoomId: 'R2',
      roomContextMode: 'hide',
    })
    expect(hideCss).toContain('[data-room-id]:not([data-room-id="R2"]):not(.room-poly) { display: none !important; }')
    expect(hideCss).toContain('[data-layer="conduits"]:not([data-room-id="R2"]) { display: none !important; }')
  })

  it('SvgSheetViewer frames the focused room, filters non-room ghost pins, blocks clicks on outside-room devices, supports double-click focus, and keeps zoom across Auto-Sync', () => {
    const onFocusRoom = vi.fn()
    const onSelectEntity = vi.fn()
    const placedDevices = [
      {
        device_id: 'DEV_R1',
        room_id: 'R1',
        device_type: 'socket_twin',
        label: 'S1',
        location_mm: { x_mm: 1667, y_mm: 6333 },
        mounting_height_mm: 300,
        ip_rating: 'IP20',
      },
      {
        device_id: 'DEV_R2',
        room_id: 'R2',
        device_type: 'socket_twin',
        label: 'S2',
        location_mm: { x_mm: 7000, y_mm: 6000 },
        mounting_height_mm: 300,
        ip_rating: 'IP20',
      },
    ]

    const { rerender } = render(
      <SvgSheetViewer
        id="roomPlan"
        title=""
        svgMarkup={MULTI_ROOM_SVG}
        isFloorplan
        placedDevices={placedDevices}
        pendingCustomDevices={[
          { device_id: 'CUST_R1', device_type: 'luminaire', x_mm: 2000, y_mm: 6000, room_id: 'R1' },
          { device_id: 'CUST_R2', device_type: 'socket_twin', x_mm: 7000, y_mm: 6000, room_id: 'R2' },
        ]}
        onSelectEntity={onSelectEntity}
        onFocusRoom={onFocusRoom}
        onOpenFullscreen={vi.fn()}
      />,
    )

    // Double-clicking room R1 enters room focus
    const r1Poly = document.querySelector('#roomPlan polygon[data-room-id="R1"]') as Element
    fireEvent.doubleClick(r1Poly)
    expect(onFocusRoom).toHaveBeenCalledWith('R1')

    // Re-render focused on R2
    rerender(
      <SvgSheetViewer
        id="roomPlan"
        title=""
        svgMarkup={MULTI_ROOM_SVG}
        isFloorplan
        focusedRoomId="R2"
        roomContextMode="dim"
        placedDevices={placedDevices}
        pendingCustomDevices={[
          { device_id: 'CUST_R1', device_type: 'luminaire', x_mm: 2000, y_mm: 6000, room_id: 'R1' },
          { device_id: 'CUST_R2', device_type: 'socket_twin', x_mm: 7000, y_mm: 6000, room_id: 'R2' },
        ]}
        onSelectEntity={onSelectEntity}
        onFocusRoom={onFocusRoom}
        onOpenFullscreen={vi.fn()}
      />,
    )

    const vp = document.getElementById('roomPlan') as HTMLElement
    expect(vp.getAttribute('data-focused-room')).toBe('R2')
    expect(vp.getAttribute('data-room-context')).toBe('dim')

    // Root SVG viewBox is tightly cropped onto R2 (width ~342.0 vs full plan 668)
    const vbAttr = vp.querySelector('svg')?.getAttribute('viewBox') ?? ''
    const parts = vbAttr.split(/\s+/).map(Number)
    expect(parts[2]).toBeCloseTo(342.0, 0)
    expect(parts[3]).toBeCloseTo(342.0, 0)

    // Only R2's pending ghost pin is visible (R1's ghost pin is filtered out)
    const ghostPins = document.querySelectorAll('#roomPlan .cad-ghost-pin')
    expect(ghostPins.length).toBe(1)

    // Clicking DEV_R1 (outside focused room R2) is blocked; clicking DEV_R2 succeeds
    onSelectEntity.mockClear()
    const devR1 = document.querySelector('#roomPlan [data-device-id="DEV_R1"]') as Element
    fireEvent.click(devR1)
    expect(onSelectEntity).not.toHaveBeenCalled()

    const devR2 = document.querySelector('#roomPlan [data-device-id="DEV_R2"]') as Element
    fireEvent.click(devR2)
    expect(onSelectEntity).toHaveBeenCalledWith({ kind: 'device', deviceId: 'DEV_R2' })

    // Zoom in inside R2, then simulate an Auto-Sync SVG refresh for the SAME focused room -> zoom preserved!
    fireEvent.click(document.querySelector('button[data-zoom="in"]') as HTMLButtonElement)
    const zoomLbl = document.getElementById('zoomLbl_roomPlan') as HTMLElement
    expect(zoomLbl.textContent).toBe('125%')

    const refreshedSvg = MULTI_ROOM_SVG.replace('r="6" /></g></svg>', 'r="6.1" /></g></svg>')
    rerender(
      <SvgSheetViewer
        id="roomPlan"
        title=""
        svgMarkup={refreshedSvg}
        isFloorplan
        focusedRoomId="R2"
        roomContextMode="dim"
        placedDevices={placedDevices}
        onSelectEntity={onSelectEntity}
        onFocusRoom={onFocusRoom}
        onOpenFullscreen={vi.fn()}
      />,
    )
    expect(zoomLbl.textContent).toBe('125%')

    // Switching to another room resets zoom cleanly to 100% Fit
    rerender(
      <SvgSheetViewer
        id="roomPlan"
        title=""
        svgMarkup={refreshedSvg}
        isFloorplan
        focusedRoomId="R1"
        roomContextMode="dim"
        placedDevices={placedDevices}
        onSelectEntity={onSelectEntity}
        onFocusRoom={onFocusRoom}
        onOpenFullscreen={vi.fn()}
      />,
    )
    expect(zoomLbl.textContent).toBe('100%')
    expect(vp.getAttribute('data-focused-room')).toBe('R1')
  })
})
