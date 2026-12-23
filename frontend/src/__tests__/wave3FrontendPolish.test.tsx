import { cleanup, fireEvent, render } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { buildScopedCadCss, layerOpacityVarName } from '../cad/layerCss'
import { createInitialCadLayerState } from '../cad/layers'
import { EditableLabelInput, NumericDraftInput } from '../components/EditableFieldInputs'
import { ModelTreePanel } from '../components/ModelTreePanel'
import { getDict } from '../i18n'
import { EMPTY_CAD_OVERRIDES } from '../state/useCadOverrides'
import type { SolvePreviewEnvelope } from '../types/cyelec'

afterEach(() => {
  cleanup()
})

describe('Wave 3 Frontend CAD Polish & UX Fixes', () => {
  it('EditableLabelInput pre-fills effective label, allows clearing while typing, and commits null on default/blank', () => {
    const onCommit = vi.fn()
    const { container } = render(
      <EditableLabelInput
        id="testRoomLbl"
        defaultValue="Living Room"
        overrideValue={undefined}
        onCommit={onCommit}
      />,
    )
    const inp = container.querySelector('#testRoomLbl') as HTMLInputElement
    // Pre-filled with current effective label (not blank!)
    expect(inp.value).toBe('Living Room')

    fireEvent.focus(inp)
    // Clearing to blank stays blank while focused and commits null
    fireEvent.change(inp, { target: { value: '' } })
    expect(inp.value).toBe('')
    expect(onCommit).toHaveBeenLastCalledWith(null)

    // Typing edited text commits custom label
    fireEvent.change(inp, { target: { value: 'Main Salon' } })
    expect(onCommit).toHaveBeenLastCalledWith('Main Salon')
  })

  it('NumericDraftInput permits empty backspace while focused and ignores out-of-range values', () => {
    const onCommit = vi.fn()
    const { container } = render(
      <NumericDraftInput
        id="testCeil"
        min={2000}
        max={12000}
        value={3000}
        onCommit={onCommit}
      />,
    )
    const inp = container.querySelector('#testCeil') as HTMLInputElement
    expect(inp.value).toBe('3000')

    fireEvent.focus(inp)
    fireEvent.change(inp, { target: { value: '' } })
    expect(inp.value).toBe('')
    expect(onCommit).not.toHaveBeenCalled()

    // Out of bounds value ignored
    fireEvent.change(inp, { target: { value: '500' } })
    expect(onCommit).not.toHaveBeenCalled()

    // Valid value committed
    fireEvent.change(inp, { target: { value: '3200' } })
    expect(onCommit).toHaveBeenCalledWith(3200)
  })

  it('buildScopedCadCss emits CSS custom property vars when useOpacityVars is true', () => {
    const st = createInitialCadLayerState()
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
      useOpacityVars: true,
    })
    expect(css).toContain(`var(${layerOpacityVarName('walls')}, 1)`)
    expect(css).toContain(`var(${layerOpacityVarName('e_sockets')}, 1)`)
  })

  it('ModelTreePanel adjusts room device counts for deleted/custom devices and protects secondary_pool board deletion', () => {
    const env = {
      result: {
        design: {
          building: {
            db_anchor: { id: 'MDB', location_mm: { x_mm: 0, y_mm: 0 } },
            sub_boards: [{ board_id: 'DB-POOL', floor: 'GF', location_mm: { x_mm: 1000, y_mm: 0 } }],
            rooms: [
              {
                id: 'R1',
                raw_label: 'Living Room',
                normalized_type: 'living_room',
                floor: 'GF',
                area_m2: 24.0,
                ceiling_height_mm: 3000,
                is_wet_room: false,
                is_outdoor: false,
              },
            ],
          },
          din_rail_boards: [
            { board_id: 'MDB', floor: 'GF', board_role: 'main' },
            { board_id: 'DB-POOL', floor: 'GF', board_role: 'secondary_pool' },
          ],
          circuits: [
            {
              spec: {
                circuit_id: 'C1',
                board_id: 'MDB',
                description: 'Living Lights',
                load_watts: 600,
              },
              phase: 'L1',
              breaker_in_a: 10,
              breaker_curve: 'B',
              cable_size_mm2: 1.5,
              voltage_drop_pct: 1.4,
              overall_pass: true,
            },
            {
              spec: {
                circuit_id: 'P1',
                board_id: 'DB-POOL',
                description: 'Pool Pump',
                load_watts: 1500,
              },
              phase: 'L1',
              breaker_in_a: 16,
              breaker_curve: 'C',
              cable_size_mm2: 2.5,
              voltage_drop_pct: 1.9,
              overall_pass: true,
            },
          ],
          lumen_checks: [],
        },
        spatial: {
          devices: [
            { device_id: 'D1', room_id: 'R1', device_type: 'socket_twin', circuit_id: 'C1' },
            { device_id: 'D2', room_id: 'R1', device_type: 'downlight', circuit_id: 'C1' },
          ],
        },
      },
    } as unknown as SolvePreviewEnvelope

    const overrides = {
      ...EMPTY_CAD_OVERRIDES,
      deletedDeviceIds: ['D1'],
      customDevices: [
        {
          device_id: 'CUST_1',
          device_type: 'socket_twin',
          room_id: 'R1',
          x_mm: 1000,
          y_mm: 1000,
        },
        {
          device_id: 'CUST_2',
          device_type: 'downlight',
          room_id: 'R1',
          x_mm: 2000,
          y_mm: 1000,
        },
      ],
    }

    const { container } = render(
      <ModelTreePanel
        dict={getDict('en')}
        uiLang="en"
        data={env}
        selection={{ kind: 'none' }}
        roomTypeOverrides={{}}
        overrides={overrides}
        onSelect={vi.fn()}
        onJumpToDrawings={vi.fn()}
        onJumpToSld={vi.fn()}
        onDeleteSubBoard={vi.fn()}
      />,
    )

    // 2 placed - 1 deleted + 2 custom = 3pt
    const roomRow = container.querySelector('[data-tree-room="R1"]')
    expect(roomRow?.textContent).toContain('3pt')

    // DB-POOL has board_role='secondary_pool' so delete button must NOT render
    expect(container.querySelector('[data-delete-board="DB-POOL"]')).toBeNull()
  })
})
