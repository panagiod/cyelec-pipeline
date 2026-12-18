import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { buildOverridesPayload } from '../api/client'
import { BoardInspectorPanel } from '../components/BoardInspectorPanel'
import { BoardsManageBar } from '../components/BoardsManageBar'
import {
  cadOverridesReducer,
  countPendingOverrides,
  EMPTY_CAD_OVERRIDES,
  INITIAL_CAD_HISTORY,
} from '../state/useCadOverrides'
import type { EngineeringFormState, SolvePreviewEnvelope } from '../types/cyelec'

afterEach(() => {
  cleanup()
})

function sampleForm(): EngineeringFormState {
  return {
    eacProfile: 'cyprus_eac_17th_a3',
    earthingSystem: 'TT',
    includeTtMainRcdS: true,
    ttMainRcdMa: 100,
    zeOhm: '',
    ambientC: '',
    reportLanguage: 'en',
    paperSize: 'auto',
    drawingScale: 'auto',
    circuitTagStyle: 'cyprus_lsp',
    cpcSizingMode: 'standard',
    conduitDraftingStyle: 'cyprus_clean',
    pvKva: '0',
    supplyHeadroomPct: '0',
    containmentGroupingMode: 'auto',
    finalCircuitProtection: 'rcbo',
    hvacMode: 'split_ac',
    heatingProvision: 'electric_heaters',
    vrvOutdoorKw: '5.5',
    evChargerKw: '0',
    batteryStorageKwh: '0',
    includeEpsBackup: false,
    includePool: false,
    includeKnx: false,
    includeElectricShutters: true,
    includeElv: true,
    includeTvSatAntenna: true,
    includeBathroomTowelRails: false,
    includeSmokeDetectors: true,
    includeKitchenFcus: true,
    includeWaterPumps: true,
    includeMicrowave: false,
    includeWasteDisposal: false,
    includeWaterSoftener: false,
    includeDoorbell: false,
    includeRoofGardenDb: false,
    includeGateMotor: false,
    includeSiteWorks: true,
    includeExteriorPowerLighting: true,
    includeEvParkingProvision: true,
    includeStaircaseTimer: true,
    apartmentCount: '6',
    apartmentSupplyTier: '3x30A',
    includeWallSconces: false,
    buildingHeightM: '6.5',
    plotWidthM: '22',
    plotLengthM: '26',
    boqPricingMode: 'itemized',
    tenderBlankRates: false,
    vatRate: 0.19,
    firmName: '',
    engineerName: '',
    etekRegNo: '',
    eacDistrict: '',
    eacMunicipality: '',
    eacPermitNo: '',
    eacOwnerName: '',
    eacPremisesNo: '',
    eacSupplyConn: 'underground',
    measMainBond: '',
    measRcd5x: '',
  }
}

function makeMockDesign(): SolvePreviewEnvelope['result']['design'] {
  return {
    building: {
      name: 'Villa Test',
      building_type: 'residential',
      rooms: [],
      db_anchor: { id: 'MDB', location_mm: { x_mm: 2000, y_mm: 1500 } },
      sub_boards: [
        {
          board_id: 'DB-1F',
          floor: '1F',
          parent_board_id: 'MDB',
          location_mm: { x_mm: 4000, y_mm: 2000 },
          submain_length_m: 14,
          is_three_phase: true,
          installation_method: 'C',
          conductor_material: 'copper',
        },
      ],
    },
    circuits: [
      {
        spec: {
          circuit_id: 'C1',
          board_id: 'DB-1F',
          description: '1F Lighting',
          category: 'lighting',
          connected_load_w: 800,
          is_three_phase: false,
          length_m: 14,
          installation_method: 'B',
          insulation_type: 'pvc_70c',
          conductor_material: 'copper',
        },
        phase: 'L1',
        design_current_a: 3.5,
        breaker_in_a: 10,
        breaker_curve: 'B',
        cable_mm2: 1.5,
        cpc_mm2: 1.5,
        voltage_drop_pct: 1.1,
        zs_ohm: 0.45,
        overall_pass: true,
        flags: [],
      },
      {
        spec: {
          circuit_id: 'C2',
          board_id: 'DB-1F',
          description: '1F Sockets',
          category: 'socket_radial',
          connected_load_w: 2500,
          is_three_phase: false,
          length_m: 18,
          installation_method: 'B',
          insulation_type: 'pvc_70c',
          conductor_material: 'copper',
        },
        phase: 'L2',
        design_current_a: 10.9,
        breaker_in_a: 20,
        breaker_curve: 'B',
        cable_mm2: 2.5,
        cpc_mm2: 2.5,
        voltage_drop_pct: 1.8,
        zs_ohm: 0.55,
        overall_pass: true,
        flags: [],
      },
    ],
    devices: [],
    din_rail_boards: [
      {
        board_id: 'MDB',
        board_role: 'main',
        floor: 'GF',
        total_modules_used: 18,
        total_modules_capacity: 36,
        spare_pct: 50,
        thermal_pass: true,
        selectivity_pass: true,
        ip_rating: 'IP40 / IK07',
        busbar_rating_a: 100,
        power_dissipation_w: 24,
        max_enclosure_dissipation_w: 80,
        enclosure_spec: '2×18M (36M) Flush Metal Consumer Unit',
      },
      {
        board_id: 'DB-1F',
        board_role: 'secondary_floor',
        floor: '1F',
        parent_board_id: 'MDB',
        total_modules_used: 12,
        total_modules_capacity: 18,
        spare_pct: 33.3,
        thermal_pass: true,
        selectivity_pass: true,
        ip_rating: 'IP41 / IK08',
        busbar_rating_a: 63,
        power_dissipation_w: 18,
        max_enclosure_dissipation_w: 60,
        phase_loads_a: { L1: 8.5, L2: 10.9, L3: 4.0 },
        enclosure_spec: '1×18M (18M) Surface-Mounted Enclosure',
      },
    ],
    sub_mains: [
      {
        board_id: 'DB-1F',
        parent_board_id: 'MDB',
        floor: '1F',
        is_three_phase: true,
        length_m: 14,
        installation_method: 'C',
        conductor_material: 'copper',
        insulation_type: 'xlpe_90c',
        design_current_a: 22.0,
        breaker_in_a: 32,
        cable_mm2: 6,
        cpc_mm2: 6,
        voltage_drop_pct: 0.92,
        overall_pass: true,
        flags: [],
      },
    ],
    flags: [],
  } as unknown as SolvePreviewEnvelope['result']['design']
}

describe('board overrides state & API payload serialization', () => {
  it('handles PATCH_BOARD, REORDER_BOARD_CIRCUITS, RESET_BOARD, DELETE_SUB_BOARD & undo/redo', () => {
    let h = INITIAL_CAD_HISTORY

    h = cadOverridesReducer(h, {
      type: 'PATCH_BOARD',
      boardId: 'DB-1F',
      patch: {
        display_name: 'First Floor Panel',
        ip_rating: 'IP55',
        mounting: 'surface',
        modules_per_row: 24,
        min_rows: 2,
        protection_mode: 'rccb_mcb',
        main_isolator_a: 80,
        spd_mode: 'type_2',
        submain_length_m: 22,
        submain_breaker_in_a: 40,
        submain_cable_mm2: 10,
        location_mm: [4500, 2600],
      },
    })

    expect(h.present.boardOverrides['DB-1F']).toMatchObject({
      display_name: 'First Floor Panel',
      ip_rating: 'IP55',
      modules_per_row: 24,
      main_isolator_a: 80,
      submain_cable_mm2: 10,
      location_mm: [4500, 2600],
    })
    expect(countPendingOverrides(h.present)).toBe(12)

    h = cadOverridesReducer(h, {
      type: 'REORDER_BOARD_CIRCUITS',
      boardId: 'DB-1F',
      circuitOrder: ['C2', 'C1'],
    })
    expect(h.present.boardOverrides['DB-1F']?.circuit_order).toEqual(['C2', 'C1'])
    expect(countPendingOverrides(h.present)).toBe(13)

    // Serialize into API payload
    const payload = buildOverridesPayload(sampleForm(), h.present)
    const bo = payload.board_overrides as Record<string, Record<string, unknown>>
    expect(bo['DB-1F']).toBeDefined()
    expect(bo['DB-1F']?.display_name).toBe('First Floor Panel')
    expect(bo['DB-1F']?.ip_rating).toBe('IP55')
    expect(bo['DB-1F']?.protection_mode).toBe('rccb_mcb')
    expect(bo['DB-1F']?.circuit_order).toEqual(['C2', 'C1'])
    expect(bo['DB-1F']?.location_mm).toEqual({ x_mm: 4500, y_mm: 2600 })

    // Undo circuit reorder
    h = cadOverridesReducer(h, { type: 'UNDO' })
    expect(h.present.boardOverrides['DB-1F']?.circuit_order).toBeUndefined()

    // Reset board clears all overrides for DB-1F
    h = cadOverridesReducer(h, { type: 'RESET_BOARD', boardId: 'DB-1F' })
    expect(h.present.boardOverrides['DB-1F']).toBeUndefined()
    expect(countPendingOverrides(h.present)).toBe(0)

    // Undo restores DB-1F overrides, then DELETE_SUB_BOARD prunes boardOverrides entry
    h = cadOverridesReducer(h, { type: 'UNDO' })
    expect(h.present.boardOverrides['DB-1F']).toBeDefined()
    h = cadOverridesReducer(h, { type: 'DELETE_SUB_BOARD', boardId: 'DB-1F' })
    expect(h.present.boardOverrides['DB-1F']).toBeUndefined()
    expect(h.present.deletedSubBoardIds).toContain('DB-1F')
  })
})

describe('BoardInspectorPanel interactive controls', () => {
  it('edits enclosure, protection, sub-main, circuit order, and inline circuit addition', () => {
    const design = makeMockDesign()
    const onSelect = vi.fn()
    const onPatchBoard = vi.fn()
    const onResetBoard = vi.fn()
    const onReorderBoardCircuits = vi.fn()
    const onDeleteSubBoard = vi.fn()
    const onAddCustomCircuit = vi.fn()
    const onRelocateBoard = vi.fn()
    const onOpenBoardSld = vi.fn()

    render(
      <BoardInspectorPanel
        boardId="DB-1F"
        isEl={false}
        design={design}
        overrides={{
          ...EMPTY_CAD_OVERRIDES,
          boardOverrides: { 'DB-1F': { ip_rating: 'IP55' } },
        }}
        onSelect={onSelect}
        onPatchBoard={onPatchBoard}
        onResetBoard={onResetBoard}
        onReorderBoardCircuits={onReorderBoardCircuits}
        onDeleteSubBoard={onDeleteSubBoard}
        onAddCustomCircuit={onAddCustomCircuit}
        onRelocateBoard={onRelocateBoard}
        onOpenBoardSld={onOpenBoardSld}
      />,
    )

    // Display name edit
    fireEvent.change(screen.getByLabelText('Board Display Name'), {
      target: { value: 'Upper Floor Panel' },
    })
    expect(onPatchBoard).toHaveBeenCalledWith(
      'DB-1F',
      { display_name: 'Upper Floor Panel' },
      expect.objectContaining({ coalesceKey: 'text:board-name:DB-1F' }),
    )

    // Enclosure Modules/Row & Mounting
    fireEvent.change(screen.getByLabelText('Modules / Row'), { target: { value: '24' } })
    expect(onPatchBoard).toHaveBeenCalledWith('DB-1F', { modules_per_row: 24 })

    fireEvent.change(screen.getByLabelText('Mounting'), { target: { value: 'surface' } })
    expect(onPatchBoard).toHaveBeenCalledWith('DB-1F', { mounting: 'surface' })

    // Protection & Isolator & SPD
    fireEvent.change(screen.getByLabelText('Final Circuit Protection'), {
      target: { value: 'rccb_mcb' },
    })
    expect(onPatchBoard).toHaveBeenCalledWith('DB-1F', { protection_mode: 'rccb_mcb' })

    fireEvent.change(screen.getByLabelText('Main Isolator (A)'), { target: { value: '100' } })
    expect(onPatchBoard).toHaveBeenCalledWith('DB-1F', { main_isolator_a: 100 })

    fireEvent.change(screen.getByLabelText('Surge Protection (SPD)'), {
      target: { value: 'type_1_2' },
    })
    expect(onPatchBoard).toHaveBeenCalledWith('DB-1F', { spd_mode: 'type_1_2' })

    // Sub-main feeder breaker & cable override
    fireEvent.change(screen.getByLabelText('Feeder Breaker In'), { target: { value: '50' } })
    expect(onPatchBoard).toHaveBeenCalledWith('DB-1F', { submain_breaker_in_a: 50 })

    fireEvent.change(screen.getByLabelText('Feeder Cable mm²'), { target: { value: '10' } })
    expect(onPatchBoard).toHaveBeenCalledWith('DB-1F', { submain_cable_mm2: 10 })

    // Move C1 down → swaps C1 and C2
    const moveDownC1 = document.querySelector<HTMLButtonElement>('[data-move-down="C1"]')
    expect(moveDownC1).not.toBeNull()
    fireEvent.click(moveDownC1!)
    expect(onReorderBoardCircuits).toHaveBeenCalledWith('DB-1F', ['C2', 'C1'])

    // Quick actions: Relocate, SLD, Reset
    fireEvent.click(document.getElementById('btnInspRelocateBoard')!)
    expect(onRelocateBoard).toHaveBeenCalledWith('DB-1F')

    fireEvent.click(document.getElementById('btnInspBoardSld')!)
    expect(onOpenBoardSld).toHaveBeenCalledWith('DB-1F')

    fireEvent.click(document.getElementById('btnInspResetBoard')!)
    expect(onResetBoard).toHaveBeenCalledWith('DB-1F')

    // Inline + Circuit creation onto this board
    fireEvent.click(document.getElementById('btnInspBoardAddCircuit')!)
    fireEvent.click(document.getElementById('btnInspBoardConfirmAddCircuit')!)
    expect(onAddCustomCircuit).toHaveBeenCalledWith(
      expect.objectContaining({ board_id: 'DB-1F', connected_load_w: 2000 }),
    )

    // Delete sub-board
    fireEvent.click(document.getElementById('btnInspDeleteBoard')!)
    expect(onDeleteSubBoard).toHaveBeenCalledWith('DB-1F')
    expect(onSelect).toHaveBeenCalledWith({ kind: 'none' })
  })
})

describe('BoardsManageBar E-204 Studio toolbar', () => {
  it('renders board chips, selects boards, and creates a new sub-board inline', () => {
    const design = makeMockDesign()
    const onSelect = vi.fn()
    const onAddCustomSubBoard = vi.fn()

    render(
      <BoardsManageBar
        isEl={false}
        design={design}
        selection={{ kind: 'board', boardId: 'MDB' }}
        overrides={{
          ...EMPTY_CAD_OVERRIDES,
          boardOverrides: { MDB: { display_name: 'Main Villa Panel' } },
        }}
        onSelect={onSelect}
        onAddCustomSubBoard={onAddCustomSubBoard}
      />,
    )

    // Board chips rendered with custom display name and modified indicator
    const mdbChip = document.querySelector<HTMLButtonElement>('[data-board-chip="MDB"]')
    const subChip = document.querySelector<HTMLButtonElement>('[data-board-chip="DB-1F"]')
    expect(mdbChip?.textContent).toContain('Main Villa Panel')
    expect(mdbChip?.classList.contains('is-active')).toBe(true)
    expect(mdbChip?.classList.contains('is-modified')).toBe(true)

    fireEvent.click(subChip!)
    expect(onSelect).toHaveBeenCalledWith({ kind: 'board', boardId: 'DB-1F' })

    // Open inline Add Sub-Board form and create DB-GARAGE
    fireEvent.click(document.getElementById('btnBoardsTabAddSubBoard')!)
    const idInput = document.getElementById('boardsNewSubId') as HTMLInputElement
    fireEvent.change(idInput, { target: { value: 'DB-GARAGE' } })
    fireEvent.change(document.getElementById('boardsNewSubFloor')!, {
      target: { value: 'GF' },
    })
    fireEvent.change(document.getElementById('boardsNewSubLen')!, {
      target: { value: '20' },
    })
    fireEvent.click(document.getElementById('btnBoardsConfirmAddSubBoard')!)

    expect(onAddCustomSubBoard).toHaveBeenCalledWith({
      board_id: 'DB-GARAGE',
      floor: 'GF',
      parent_board_id: 'MDB',
      submain_length_m: 20,
      is_three_phase: true,
      installation_method: 'C',
      conductor_material: 'copper',
    })
    expect(onSelect).toHaveBeenCalledWith({ kind: 'board', boardId: 'DB-GARAGE' })
  })
})
