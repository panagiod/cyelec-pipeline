import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { CadLayersSidePanel } from '../cad/CadLayersSidePanel'
import { LayerManagerModal } from '../cad/LayerManagerModal'
import { buildScopedCadCss } from '../cad/layerCss'
import {
  BUILTIN_CAD_LAYERS,
  buildCadLayersApiPayload,
  cadLayersReducer,
  computeLayerEntityCounts,
  createInitialCadLayerState,
  isDeviceLocked,
  isPlacementLayerLocked,
  resolveDefaultDeviceLayerId,
  resolveDeviceLayerId,
} from '../cad/layers'
import { bakeCadLayersIntoSvg } from '../cad/svgExport'
import { SvgSheetViewer } from '../components/SvgSheetViewer'
import type { PlacedDeviceModel } from '../types/cyelec'

const SAMPLE_LAYERED_SVG =
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 700" width="1000" height="700" ' +
  'data-minx="0.00" data-maxy="7000.00" data-scale="0.100000" ' +
  'data-pad-left="100.00" data-pad-top="100.00" ' +
  'data-plan-x0="80.00" data-plan-y0="80.00" data-plan-w="840.00" data-plan-h="540.00">' +
  '<g data-layer="walls" data-cad-layer="walls"><line x1="100" y1="100" x2="700" y2="100" stroke="#111" stroke-width="2" /></g>' +
  '<g data-layer="rooms" data-cad-layer="rooms"><polygon class="room-poly" data-room-id="R1" points="100,100 700,100 700,600 100,600" fill="#fff" /></g>' +
  '<g data-layer="power" data-cad-layer="e_sockets" class="device-symbol" data-device-id="DEV_SKT_1">' +
  '<circle cx="250" cy="250" r="14" stroke="#0c5ca8" fill="#fff" />' +
  '</g>' +
  '<g data-layer="lighting" data-cad-layer="e_lighting" class="device-symbol" data-device-id="DEV_LGT_1">' +
  '<circle cx="420" cy="300" r="14" stroke="#b45309" fill="#fff" />' +
  '</g>' +
  '</svg>'

const SAMPLE_DEVICES: PlacedDeviceModel[] = [
  {
    device_id: 'DEV_SKT_1',
    room_id: 'R1',
    device_type: 'socket_twin',
    circuit_id: 'P1',
    location_mm: { x_mm: 1500, y_mm: 5500 },
    mounting_height_mm: 300,
    wall_angle_deg: 0,
    ip_rating: 'IP20',
    label: 'S1',
  },
  {
    device_id: 'DEV_LGT_1',
    room_id: 'R1',
    device_type: 'luminaire',
    circuit_id: 'L1',
    location_mm: { x_mm: 3200, y_mm: 5000 },
    mounting_height_mm: 2700,
    wall_angle_deg: 0,
    ip_rating: 'IP20',
    label: 'L1',
  },
]

describe('AutoCAD-Style CAD Layer Engine', () => {
  it('initializes all 21 ISO built-in layers and resolves device layer parity', () => {
    const state = createInitialCadLayerState()
    expect(BUILTIN_CAD_LAYERS.length).toBe(21)
    expect(state.layers.length).toBe(21)
    expect(state.activeLayerId).toBe('auto')
    expect(state.applyToExports).toBe(true)

    expect(resolveDefaultDeviceLayerId('luminaire')).toBe('e_lighting')
    expect(resolveDefaultDeviceLayerId('exhaust_fan')).toBe('e_lighting')
    expect(resolveDefaultDeviceLayerId('switch')).toBe('e_switches')
    expect(resolveDefaultDeviceLayerId('socket_twin')).toBe('e_sockets')
    expect(resolveDefaultDeviceLayerId('split_ac')).toBe('e_hvac')
    expect(resolveDefaultDeviceLayerId('smoke_detector')).toBe('e_elv')
    expect(resolveDefaultDeviceLayerId('eac_meter_cabinet')).toBe('e_boards')
    expect(resolveDefaultDeviceLayerId('cooker_outlet')).toBe('e_appliances')

    expect(
      resolveDeviceLayerId('DEV_SKT_1', 'socket_twin', { DEV_SKT_1: 'custom_cctv' }),
    ).toBe('custom_cctv')
  })

  it('supports visibility, lock, printable, opacity clamp, color override, active auto-unhide, isolate/unisolate, fade arch, and custom layers CRUD', () => {
    let st = createInitialCadLayerState()

    // Hide e_sockets then set active -> AutoCAD auto-unhide behavior
    st = cadLayersReducer(st, { type: 'SET_VISIBLE', layerId: 'e_sockets', visible: false })
    expect(st.layers.find((l) => l.id === 'e_sockets')?.visible).toBe(false)
    st = cadLayersReducer(st, { type: 'SET_ACTIVE_LAYER', layerId: 'e_sockets' })
    expect(st.activeLayerId).toBe('e_sockets')
    expect(st.layers.find((l) => l.id === 'e_sockets')?.visible).toBe(true)

    // Lock + printable + opacity clamp + color override/reset
    st = cadLayersReducer(st, { type: 'TOGGLE_LOCK', layerId: 'e_sockets' })
    st = cadLayersReducer(st, { type: 'TOGGLE_PRINTABLE', layerId: 'e_sockets' })
    st = cadLayersReducer(st, { type: 'SET_OPACITY', layerId: 'e_sockets', opacity: 0.01 })
    st = cadLayersReducer(st, { type: 'SET_COLOR', layerId: 'e_sockets', color: '#ff00aa' })
    const skt = st.layers.find((l) => l.id === 'e_sockets')
    expect(skt?.locked).toBe(true)
    expect(skt?.printable).toBe(false)
    expect(skt?.opacity).toBe(0.05) // clamped min 5%
    expect(skt?.color).toBe('#ff00aa')

    st = cadLayersReducer(st, { type: 'RESET_COLOR', layerId: 'e_sockets' })
    expect(st.layers.find((l) => l.id === 'e_sockets')?.color).toBe(skt?.defaultColor)

    // Isolate (fade mode) + Unisolate restores exact pre-isolate snapshot
    st = cadLayersReducer(st, { type: 'SET_OPACITY', layerId: 'e_sockets', opacity: 0.8 })
    st = cadLayersReducer(st, { type: 'ISOLATE_LAYER', layerId: 'e_lighting', mode: 'fade' })
    expect(st.isolatedLayerId).toBe('e_lighting')
    expect(st.layers.find((l) => l.id === 'e_lighting')?.opacity).toBe(1)
    expect(st.layers.find((l) => l.id === 'e_sockets')?.opacity).toBeLessThan(0.25)

    // Clicking Isolate again on same layer unisolates cleanly
    st = cadLayersReducer(st, { type: 'ISOLATE_LAYER', layerId: 'e_lighting', mode: 'fade' })
    expect(st.isolatedLayerId).toBeNull()
    expect(st.layers.find((l) => l.id === 'e_sockets')?.opacity).toBe(0.8)

    // Fade Arch 35% toggle
    st = cadLayersReducer(st, { type: 'TOGGLE_FADE_ARCH' })
    expect(st.archFaded).toBe(true)
    expect(st.layers.find((l) => l.id === 'walls')?.opacity).toBe(0.35)
    st = cadLayersReducer(st, { type: 'TOGGLE_FADE_ARCH' })
    expect(st.archFaded).toBe(false)
    expect(st.layers.find((l) => l.id === 'walls')?.opacity).toBe(1)

    // Custom layers CRUD
    st = cadLayersReducer(st, {
      type: 'ADD_CUSTOM_LAYER',
      name: 'CCTV Cameras',
      code: 'E-CCTV',
      color: '#e11d48',
      setActive: true,
    })
    const custom = st.layers.find((l) => l.isCustom)
    expect(custom).toBeDefined()
    expect(custom?.code).toBe('E-CCTV')
    expect(st.activeLayerId).toBe(custom?.id)

    st = cadLayersReducer(st, { type: 'DELETE_CUSTOM_LAYER', layerId: custom!.id })
    expect(st.layers.some((l) => l.id === custom!.id)).toBe(false)
    expect(st.activeLayerId).toBe('auto')
  })

  it('builds scoped CSS, bakes export SVG cleanly, and serializes strict CadLayerConfig API payload', () => {
    const pristine = createInitialCadLayerState()
    expect(buildCadLayersApiPayload(pristine, {})).toBeUndefined()
    const pristineCss = buildScopedCadCss({
      id: 'floorplanSvg',
      isFloorplan: false,
      activeTool: 'select',
      relocateActive: false,
      brushCircuitId: '',
      selection: { kind: 'none' },
      selectedDeviceIds: [],
      deletedDeviceIds: [],
      hiddenLayers: {},
      layerState: pristine,
      deviceLayerOverrides: {},
    })
    expect(pristineCss).toBe('')

    let st = cadLayersReducer(pristine, { type: 'SET_VISIBLE', layerId: 'e_sockets', visible: false })
    st = cadLayersReducer(st, { type: 'TOGGLE_LOCK', layerId: 'e_lighting' })
    st = cadLayersReducer(st, { type: 'SET_OPACITY', layerId: 'walls', opacity: 0.35 })
    st = cadLayersReducer(st, { type: 'SET_COLOR', layerId: 'e_lighting', color: '#ff0066' })
    st = cadLayersReducer(st, { type: 'TOGGLE_PRINTABLE', layerId: 'rooms' })
    st = cadLayersReducer(st, {
      type: 'ADD_CUSTOM_LAYER',
      name: 'Garden Lighting',
      code: 'E-GARDEN',
      color: '#10b981',
      setActive: true,
    })
    const customId = st.layers.find((l) => l.isCustom)!.id

    const css = buildScopedCadCss({
      id: 'floorplanSvg',
      isFloorplan: true,
      activeTool: 'select',
      relocateActive: false,
      brushCircuitId: '',
      selection: { kind: 'none' },
      selectedDeviceIds: [],
      deletedDeviceIds: [],
      hiddenLayers: {},
      layerState: st,
      deviceLayerOverrides: { DEV_SKT_1: customId },
    })
    expect(css).toContain('[data-cad-layer="e_sockets"]')
    expect(css).toContain('display: none !important')
    expect(css).toContain('[data-cad-layer="e_lighting"]')
    expect(css).toContain('pointer-events: none !important')
    expect(css).toContain('opacity: 0.35')
    expect(css).toContain('#ff0066')
    // Overridden device DEV_SKT_1 moves onto custom visible green layer cleanly at 0ms
    expect(css).toContain('[data-device-id="DEV_SKT_1"]')
    expect(css).toContain('#10b981')

    // Export SVG baking respects both visible=false AND printable=false
    const baked = bakeCadLayersIntoSvg(SAMPLE_LAYERED_SVG, st, { DEV_SKT_1: customId })
    expect(baked).toContain('CyElec CAD Layer Export State')
    expect(baked).toContain('[data-cad-layer="e_sockets"]')
    expect(baked).toContain('[data-cad-layer="rooms"]')
    expect(baked).toContain('#10b981')

    // Export sync disabled -> untouched SVG
    const noSync = cadLayersReducer(st, { type: 'TOGGLE_APPLY_TO_EXPORTS', enabled: false })
    expect(bakeCadLayersIntoSvg(SAMPLE_LAYERED_SVG, noSync, {})).toBe(SAMPLE_LAYERED_SVG)

    // Strict wire payload matches backend CadLayerConfig
    const payload = buildCadLayersApiPayload(st, { DEV_SKT_1: customId })
    expect(payload).toBeDefined()
    expect(payload?.active_layer_id).toBe(customId)
    expect(payload?.layers.e_sockets?.visible).toBe(false)
    expect(payload?.layers.e_lighting?.locked).toBe(true)
    expect(payload?.layers.e_lighting?.color).toBe('#ff0066')
    expect(payload?.layers.rooms?.printable).toBe(false)
    expect(payload?.custom_layers).toHaveLength(1)
    expect(payload?.custom_layers[0]?.code).toBe('E-GARDEN')
    expect(payload?.device_layer_overrides).toEqual({ DEV_SKT_1: customId })
    expect(payload?.apply_to_exports).toBe(true)
  })

  it('computes entity counts and lock status accurately including custom layer reassignment', () => {
    let st = createInitialCadLayerState()
    st = cadLayersReducer(st, { type: 'TOGGLE_LOCK', layerId: 'e_sockets' })
    expect(isDeviceLocked(st, 'DEV_SKT_1', 'socket_twin', {})).toBe(true)
    expect(isDeviceLocked(st, 'DEV_LGT_1', 'luminaire', {})).toBe(false)
    expect(isPlacementLayerLocked(st, 'socket_twin').locked).toBe(true)
    expect(isPlacementLayerLocked(st, 'luminaire').locked).toBe(false)

    // Reassign socket to unlocked lighting layer -> unlocked
    expect(isDeviceLocked(st, 'DEV_SKT_1', 'socket_twin', { DEV_SKT_1: 'e_lighting' })).toBe(false)

    const counts = computeLayerEntityCounts(SAMPLE_DEVICES, [], [], { DEV_SKT_1: 'e_lighting' })
    expect(counts.e_lighting).toBe(2)
    expect(counts.e_sockets).toBeUndefined()
  })

  it('renders docked CadLayersSidePanel with inline properties/new-layer and LayerManagerModal workflow', () => {
    const dispatchSpy = vi.fn()
    const openMgrSpy = vi.fn()
    const deleteCustomSpy = vi.fn()
    const toggleHeatmapSpy = vi.fn()
    const resetSpy = vi.fn()
    const state = createInitialCadLayerState()

    const { unmount } = render(
      <CadLayersSidePanel
        uiLang="en"
        layerState={state}
        entityCounts={{ e_sockets: 6, e_lighting: 4 }}
        heatmapSheetActive={false}
        selectedDeviceLayerId="e_sockets"
        onToggleHeatmap={toggleHeatmapSpy}
        onDispatchLayer={dispatchSpy}
        onDeleteCustomLayer={deleteCustomSpy}
        onOpenLayerManager={openMgrSpy}
        onResetLayers={resetSpy}
      />,
    )

    expect(document.getElementById('cadLayersSidePanel')).not.toBeNull()

    // Eye checkbox toggles visibility
    const visChk = document.querySelector(
      'input[data-layer-toggle="e_sockets"]',
    ) as HTMLInputElement
    fireEvent.click(visChk)
    expect(dispatchSpy).toHaveBeenCalledWith({ type: 'TOGGLE_VISIBLE', layerId: 'e_sockets' })

    // Lock toggle
    fireEvent.click(document.querySelector('[data-side-lock="e_sockets"]') as HTMLButtonElement)
    expect(dispatchSpy).toHaveBeenCalledWith({ type: 'TOGGLE_LOCK', layerId: 'e_sockets' })

    // Expand inline layer properties drawer (color / opacity / plot)
    fireEvent.click(document.querySelector('[data-side-props="e_sockets"]') as HTMLButtonElement)
    expect(document.querySelector('[data-side-props-drawer="e_sockets"]')).not.toBeNull()
    fireEvent.click(document.querySelector('[data-side-print="e_sockets"]') as HTMLButtonElement)
    expect(dispatchSpy).toHaveBeenCalledWith({ type: 'TOGGLE_PRINTABLE', layerId: 'e_sockets' })

    // Inline + New Custom Layer directly inside side panel
    fireEvent.click(document.getElementById('btnSideNewLayer') as HTMLButtonElement)
    fireEvent.change(document.getElementById('sideNewLayerName') as HTMLInputElement, {
      target: { value: 'Security CCTV' },
    })
    fireEvent.change(document.getElementById('sideNewLayerCode') as HTMLInputElement, {
      target: { value: 'E-CCTV' },
    })
    fireEvent.click(document.getElementById('btnSideCreateLayer') as HTMLButtonElement)
    expect(dispatchSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        type: 'ADD_CUSTOM_LAYER',
        name: 'Security CCTV',
        code: 'E-CCTV',
        setActive: true,
      }),
    )

    // Fade Arch & Isolate quick CAD actions
    fireEvent.click(document.getElementById('btnFadeArchLayers') as HTMLButtonElement)
    expect(dispatchSpy).toHaveBeenCalledWith({ type: 'TOGGLE_FADE_ARCH' })

    fireEvent.click(document.getElementById('btnToggleLayerIsolate') as HTMLButtonElement)
    expect(dispatchSpy).toHaveBeenCalledWith({
      type: 'ISOLATE_LAYER',
      layerId: 'e_sockets',
      mode: 'fade',
    })

    // Table Manager button opens full modal
    fireEvent.click(document.getElementById('btnOpenLayerManager') as HTMLButtonElement)
    expect(openMgrSpy).toHaveBeenCalledTimes(1)
    unmount()

    // Render LayerManagerModal and create a custom layer
    render(
      <LayerManagerModal
        open={true}
        uiLang="en"
        layerState={state}
        entityCounts={{ e_sockets: 6 }}
        onDispatchLayer={dispatchSpy}
        onDeleteCustomLayer={deleteCustomSpy}
        onClose={vi.fn()}
      />,
    )
    expect(document.getElementById('cadLayerManagerModal')).not.toBeNull()
    fireEvent.change(document.getElementById('cadNewLayerName') as HTMLInputElement, {
      target: { value: 'Security CCTV' },
    })
    fireEvent.change(document.getElementById('cadNewLayerCode') as HTMLInputElement, {
      target: { value: 'E-CCTV' },
    })
    fireEvent.click(document.getElementById('btnCreateCustomLayer') as HTMLButtonElement)
    expect(dispatchSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        type: 'ADD_CUSTOM_LAYER',
        name: 'Security CCTV',
        code: 'E-CCTV',
        setActive: true,
      }),
    )

    // Toggle lock on e_sockets in modal table
    const lockBtn = document.querySelector('[data-mgr-lock="e_sockets"]') as HTMLButtonElement
    fireEvent.click(lockBtn)
    expect(dispatchSpy).toHaveBeenCalledWith({ type: 'TOGGLE_LOCK', layerId: 'e_sockets' })
    expect(screen.getByText('E-SOCK')).toBeDefined()
  })

  it('blocks selecting, erasing, and placing on locked layers inside SvgSheetViewer', () => {
    let lockedSockets = createInitialCadLayerState()
    lockedSockets = cadLayersReducer(lockedSockets, { type: 'TOGGLE_LOCK', layerId: 'e_sockets' })

    const onSelectEntity = vi.fn()
    const onErase = vi.fn()
    const onBlocked = vi.fn()

    const { rerender } = render(
      <SvgSheetViewer
        id="floorplanSvg"
        title="Floorplan"
        svgMarkup={SAMPLE_LAYERED_SVG}
        uiLang="en"
        isFloorplan={true}
        activeTool="select"
        placedDevices={SAMPLE_DEVICES}
        deviceLayerOverrides={{}}
        layerState={lockedSockets}
        onSelectEntity={onSelectEntity}
        onEraseOrRestoreDevice={onErase}
        onBlockedLockedLayer={onBlocked}
        onOpenFullscreen={vi.fn()}
      />,
    )

    const sktEl = document.querySelector('[data-device-id="DEV_SKT_1"]') as SVGGElement
    const lgtEl = document.querySelector('[data-device-id="DEV_LGT_1"]') as SVGGElement
    expect(sktEl).not.toBeNull()
    expect(lgtEl).not.toBeNull()

    // Clicking locked socket device triggers onBlockedLockedLayer and does NOT select it
    fireEvent.mouseDown(sktEl, { button: 0, clientX: 250, clientY: 250 })
    fireEvent.click(sktEl, { button: 0, clientX: 250, clientY: 250 })
    expect(onSelectEntity).not.toHaveBeenCalled()
    expect(onBlocked).toHaveBeenCalledWith('E-SOCK', expect.any(String))

    // Clicking unlocked luminaire device selects it normally
    fireEvent.click(lgtEl, { button: 0, clientX: 420, clientY: 300 })
    expect(onSelectEntity).toHaveBeenCalledWith({ kind: 'device', deviceId: 'DEV_LGT_1' })

    // Erase tool on locked socket is also blocked
    onBlocked.mockClear()
    rerender(
      <SvgSheetViewer
        id="floorplanSvg"
        title="Floorplan"
        svgMarkup={SAMPLE_LAYERED_SVG}
        uiLang="en"
        isFloorplan={true}
        activeTool="erase"
        placedDevices={SAMPLE_DEVICES}
        deviceLayerOverrides={{}}
        layerState={lockedSockets}
        onSelectEntity={onSelectEntity}
        onEraseOrRestoreDevice={onErase}
        onBlockedLockedLayer={onBlocked}
        onOpenFullscreen={vi.fn()}
      />,
    )
    fireEvent.click(sktEl, { button: 0, clientX: 250, clientY: 250 })
    expect(onErase).not.toHaveBeenCalled()
    expect(onBlocked).toHaveBeenCalledWith('E-SOCK', expect.any(String))
  })
})
