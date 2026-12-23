import { cleanup, fireEvent, render } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { buildOverridesPayload } from '../api/client'
import { BoardInspectorPanel } from '../components/BoardInspectorPanel'
import { BoardsManageBar } from '../components/BoardsManageBar'
import {
  formatCircuitDescription,
  formatRoomLabel,
  formatSpatialDeviceLabel,
  getEffectiveBoardCode,
  getEffectiveCircuitTag,
} from '../i18n/labels'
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

function sampleDesign(): SolvePreviewEnvelope['result']['design'] {
  return {
    building: {
      project_name: 'Editable Labels Test',
      building_type: 'residential',
      total_floor_area_m2: 120,
      db_anchor: { id: 'DB1', x_mm: 500, y_mm: 500, floor: 'GF' },
      rooms: [
        {
          id: 'R1',
          raw_label: 'Living Room / Σαλόνι',
          normalized_type: 'living_room',
          floor: 'GF',
          area_m2: 28,
          ceiling_height_mm: 2800,
        },
      ],
      sub_boards: [],
    },
    circuits: [
      {
        spec: {
          circuit_id: 'C1',
          board_id: 'DB1',
          description: 'Lighting - Day / Living Zone',
          design_current_ib_a: 4.5,
          length_m: 14,
          grouping_count: 1,
        },
        phase: 'L1',
        cyprus_short_tag: 'L1',
        breaker_in_a: 10,
        breaker_curve: 'B',
        device_label: '10A Type B RCBO',
        cable_mm2: 1.5,
        cpc_mm2: 1.5,
        iz_derated_a: 17.5,
        required_iz_a: 10,
        voltage_drop_pct: 1.1,
        overall_pass: true,
      },
    ],
    din_rail_boards: [
      {
        board_id: 'DB1',
        floor: 'GF',
        board_role: 'main',
        total_modules_used: 12,
        total_modules_capacity: 24,
        spare_pct: 50,
        thermal_pass: true,
        selectivity_pass: true,
        busbar_rating_a: 100,
        ip_rating: 'IP40',
        rows: [],
      },
    ],
    sub_mains: [],
    review_flags: [],
    earthing_system: 'TT',
    ze_or_ra_ohm: 12,
    total_connected_kw: 12,
    total_diversified_kw: 8,
    total_diversified_kva: 8.5,
    eac_compliance: {
      eac_profile: 'cyprus_eac_17th_a3',
      recommended_supply_tier: '3x40A',
      recommended_main_breaker_a: 40,
      supply_utilization_pct: 42,
    },
  } as unknown as SolvePreviewEnvelope['result']['design']
}

describe('Editable labels on boards, circuits, items, and rooms', () => {
  it('supports coalesced multi-word text edits, Undo/Redo, and API payload serialization', () => {
    let h = INITIAL_CAD_HISTORY
    // Simulate typing "Villa " then "Villa Master" within 700ms text coalesce window
    h = cadOverridesReducer(h, {
      type: 'PATCH_BOARD',
      boardId: 'DB1',
      patch: { short_label: 'MDB-GF', display_name: 'Villa ' },
      coalesceKey: 'text:board-name:DB1',
      timestampMs: 1000,
    })
    expect(h.present.boardOverrides.DB1?.display_name).toBe('Villa ')
    h = cadOverridesReducer(h, {
      type: 'PATCH_BOARD',
      boardId: 'DB1',
      patch: { display_name: 'Villa Master' },
      coalesceKey: 'text:board-name:DB1',
      timestampMs: 1350,
    })
    expect(h.present.boardOverrides.DB1?.display_name).toBe('Villa Master')
    expect(h.past.length).toBe(1)

    // Rename circuit way tag + description
    h = cadOverridesReducer(h, {
      type: 'PATCH_CIRCUIT',
      circuitId: 'C1',
      patch: { custom_tag: 'L1-DAY', description: 'Living Feature Lights' },
    })
    // Rename room + floorplan device
    h = cadOverridesReducer(h, {
      type: 'SET_ROOM_LABEL',
      roomId: 'R1',
      label: 'Master Lounge ',
      coalesceKey: 'text:room-lbl:R1',
      timestampMs: 2000,
    })
    h = cadOverridesReducer(h, {
      type: 'SET_DEVICE_LABEL',
      deviceId: 'D1',
      label: 'TV-SKT-1 ',
      coalesceKey: 'text:dev-lbl:D1',
      timestampMs: 3000,
    })

    expect(countPendingOverrides(h.present)).toBe(6)

    // Payload trims trailing spaces and sends all 4 custom label override channels
    const payload = buildOverridesPayload(sampleForm(), h.present) as Record<string, unknown>
    expect((payload.board_overrides as Record<string, Record<string, unknown>>).DB1).toEqual({
      short_label: 'MDB-GF',
      display_name: 'Villa Master',
    })
    expect((payload.circuit_overrides as Record<string, Record<string, unknown>>).C1).toEqual({
      circuit_id: 'C1',
      custom_tag: 'L1-DAY',
      description: 'Living Feature Lights',
    })
    expect(payload.room_label_overrides).toEqual({ R1: 'Master Lounge' })
    expect(payload.device_label_overrides).toEqual({ D1: 'TV-SKT-1' })

    // Undo removes device label cleanly; Redo restores it
    h = cadOverridesReducer(h, { type: 'UNDO' })
    expect(h.present.deviceLabelOverrides.D1).toBeUndefined()
    h = cadOverridesReducer(h, { type: 'REDO' })
    expect(h.present.deviceLabelOverrides.D1).toBe('TV-SKT-1 ')
  })

  it('preserves user-entered custom labels verbatim in Greek (EL) mode', () => {
    expect(formatRoomLabel('Master Lounge / Custom', true, true)).toBe('Master Lounge / Custom')
    expect(formatCircuitDescription('Lighting - Day / Living Zone', true, true)).toBe(
      'Lighting - Day / Living Zone',
    )
    expect(formatSpatialDeviceLabel('Twin Socket TV Wall', true, true)).toBe('Twin Socket TV Wall')
  })

  it('renders Board Tag/Name inputs and inline circuit rename controls in BoardInspectorPanel & BoardsManageBar', () => {
    const design = sampleDesign()
    const onPatchBoard = vi.fn()
    const onPatchCircuit = vi.fn()
    const overrides = {
      ...EMPTY_CAD_OVERRIDES,
      boardOverrides: {
        DB1: { short_label: 'MDB-GF', display_name: 'Villa Main Panel' },
      },
      circuitOverrides: {
        C1: { custom_tag: 'L1-DAY', description: 'Living Feature Lights' },
      },
    }

    expect(getEffectiveBoardCode('DB1', design.din_rail_boards, overrides)).toBe('MDB-GF')
    const firstCircuit = design.circuits[0]
    expect(firstCircuit).toBeDefined()
    if (firstCircuit) expect(getEffectiveCircuitTag(firstCircuit, overrides)).toBe('L1-DAY')

    const { container } = render(
      <>
        <BoardsManageBar
          isEl={false}
          design={design}
          selection={{ kind: 'board', boardId: 'DB1' }}
          overrides={overrides}
          onSelect={vi.fn()}
        />
        <BoardInspectorPanel
          boardId="DB1"
          isEl={false}
          design={design}
          overrides={overrides}
          onSelect={vi.fn()}
          onPatchBoard={onPatchBoard}
          onPatchCircuit={onPatchCircuit}
        />
      </>,
    )

    // BoardsManageBar displays custom short_label + display_name while keeping canonical data-board-chip
    const chip = container.querySelector('[data-board-chip="DB1"]')
    expect(chip?.textContent).toContain('MDB-GF')
    expect(chip?.textContent).toContain('Villa Main Panel')

    // Editing Board Tag fires onPatchBoard with coalescing metadata
    const shortInput = container.querySelector('#inspBoardShortLabel') as HTMLInputElement
    fireEvent.change(shortInput, { target: { value: 'KP-01' } })
    expect(onPatchBoard).toHaveBeenCalledWith(
      'DB1',
      { short_label: 'KP-01' },
      expect.objectContaining({ coalesceKey: 'text:board-short:DB1' }),
    )

    // Clicking pencil button opens inline circuit rename box & edits Way Tag / Description
    const editBtn = container.querySelector('[data-edit-circuit-label="C1"]') as HTMLButtonElement
    fireEvent.click(editBtn)
    const tagInput = container.querySelector('[data-board-circuit-tag="C1"]') as HTMLInputElement
    expect(tagInput).toBeTruthy()
    fireEvent.change(tagInput, { target: { value: 'L1-MAIN' } })
    expect(onPatchCircuit).toHaveBeenCalledWith(
      'C1',
      { custom_tag: 'L1-MAIN' },
      expect.objectContaining({ coalesceKey: 'text:ckt-tag:C1' }),
    )
  })
})
