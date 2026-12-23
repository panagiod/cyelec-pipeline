import { describe, expect, it } from 'vitest'
import { buildOverridesPayload } from '../api/client'
import {
  cadOverridesReducer,
  countPendingOverrides,
  INITIAL_CAD_HISTORY,
  measureDistanceMm,
} from '../state/useCadOverrides'
import type { EngineeringFormState } from '../types/cyelec'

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

describe('cadOverridesReducer & Undo/Redo history', () => {
  it('supports room reclassify, ceiling, custom device, move, delete, circuit overrides, undo & redo', () => {
    let h = INITIAL_CAD_HISTORY
    h = cadOverridesReducer(h, { type: 'SET_ROOM_TYPE', roomId: 'R1', roomType: 'kitchen' })
    h = cadOverridesReducer(h, { type: 'SET_ROOM_CEILING', roomId: 'R1', ceilingMm: 3200 })
    h = cadOverridesReducer(h, {
      type: 'PATCH_CIRCUIT',
      circuitId: 'C1',
      patch: { phase: 'L2', breaker_in_a: 16, breaker_curve: 'C', cable_mm2: 2.5 },
    })
    h = cadOverridesReducer(h, {
      type: 'ADD_CUSTOM_DEVICE',
      device: {
        device_id: 'CUST_1',
        room_id: 'R1',
        device_type: 'socket_twin',
        x_mm: 1500,
        y_mm: 2400,
      },
    })
    h = cadOverridesReducer(h, { type: 'MOVE_DEVICE', deviceId: 'D1', coords: [3100, 1200] })
    h = cadOverridesReducer(h, { type: 'DELETE_DEVICE', deviceId: 'D2' })
    h = cadOverridesReducer(h, {
      type: 'REASSIGN_DEVICE_CIRCUIT',
      deviceId: 'D1',
      circuitId: 'C3',
    })

    expect(countPendingOverrides(h.present)).toBe(10)
    expect(h.past.length).toBe(7)

    // Undo last reassignment
    h = cadOverridesReducer(h, { type: 'UNDO' })
    expect(h.present.deviceCircuitOverrides['D1']).toBeUndefined()
    expect(h.future.length).toBe(1)

    // Redo brings it back
    h = cadOverridesReducer(h, { type: 'REDO' })
    expect(h.present.deviceCircuitOverrides['D1']).toBe('C3')

    // Serialize into backend DesignOverrides payload
    const payload = buildOverridesPayload(
      { ...sampleForm(), paperSize: 'A3', drawingScale: '1:50', containmentGroupingMode: 'perforated_tray' },
      h.present,
    )
    expect(payload.paper_size).toBe('A3')
    expect(payload.drawing_scale).toBe('1:50')
    expect(payload.containment_grouping_mode).toBe('perforated_tray')
    expect(payload.apply_corridor_grouping).toBe(false)
    expect(payload.room_type_overrides).toEqual({ R1: 'kitchen' })
    expect(payload.room_ceiling_overrides_mm).toEqual({ R1: 3200 })
    expect(payload.deleted_device_ids).toEqual(['D2'])
    expect(payload.moved_devices_mm).toEqual({ D1: { x_mm: 3100, y_mm: 1200 } })
    expect(payload.device_circuit_overrides).toEqual({ D1: 'C3' })
    expect(payload.circuit_overrides).toEqual({
      C1: {
        circuit_id: 'C1',
        phase: 'L2',
        breaker_in_a: 16,
        breaker_curve: 'C',
        cable_mm2: 2.5,
      },
    })

    const trunkPayload = buildOverridesPayload(
      { ...sampleForm(), containmentGroupingMode: 'enclosed_trunking' },
      h.present,
    )
    expect(trunkPayload.containment_grouping_mode).toBe('enclosed_trunking')
    expect(trunkPayload.apply_corridor_grouping).toBe(true)
  })
  it('supports custom sub-boards, custom/deleted circuits, extended BS 7671 overrides & switch groups', () => {
    let h = INITIAL_CAD_HISTORY
    h = cadOverridesReducer(h, {
      type: 'ADD_CUSTOM_SUB_BOARD',
      subBoard: {
        board_id: 'SDB-SPA',
        floor: 'GF',
        parent_board_id: 'DB1',
        submain_length_m: 18,
        is_three_phase: true,
        installation_method: 'D',
        conductor_material: 'copper',
      },
    })
    h = cadOverridesReducer(h, {
      type: 'ADD_CUSTOM_CIRCUIT',
      circuit: {
        circuit_id: 'C-SPA1',
        board_id: 'SDB-SPA',
        description: 'Outdoor Spa 3P',
        category: 'other',
        topology: 'radial',
        connected_load_w: 7200,
        diversity_factor: 1.0,
        power_factor: 0.92,
        is_three_phase: true,
        length_m: 22,
        installation_method: 'D',
        insulation_type: 'xlpe_90c',
        conductor_material: 'copper',
        parallel_runs: 1,
        motor_starting_mode: 'soft_start',
        harmonic_3rd_pct: 0,
        preferred_curve: 'C',
        rcd_protected: true,
        rcd_idn_ma: 30,
      },
    })
    h = cadOverridesReducer(h, { type: 'DELETE_CIRCUIT', circuitId: 'C14' })
    h = cadOverridesReducer(h, {
      type: 'PATCH_CIRCUIT',
      circuitId: 'C1',
      patch: {
        board_id: 'SDB-SPA',
        installation_method: 'E',
        insulation_type: 'fp_cwz',
        conductor_material: 'aluminium',
        parallel_runs: 2,
        motor_starting_mode: 'vfd_inverter',
        harmonic_3rd_pct: 25,
      },
    })
    h = cadOverridesReducer(h, { type: 'SET_SWITCH_GROUP', deviceId: 'DEV-L1', switchGroup: 'c' })

    const payload = buildOverridesPayload(sampleForm(), h.present)
    expect(payload.custom_sub_boards).toHaveLength(1)
    expect(payload.custom_circuits).toHaveLength(1)
    expect(payload.deleted_circuit_ids).toEqual(['C14'])
    expect(payload.switch_group_overrides).toEqual({ 'DEV-L1': 'c' })
    expect((payload.circuit_overrides as Record<string, Record<string, unknown>>).C1).toMatchObject(
      {
        board_id: 'SDB-SPA',
        installation_method: 'E',
        insulation_type: 'fp_cwz',
        conductor_material: 'aluminium',
        parallel_runs: 2,
        motor_starting_mode: 'vfd_inverter',
        harmonic_3rd_pct: 25,
      },
    )

    // Undo switch group change & verify
    h = cadOverridesReducer(h, { type: 'UNDO' })
    expect(h.present.switchGroupOverrides['DEV-L1']).toBeUndefined()
  })

  it('serializes Cyprus L/S/P tagging, clean drafting, reduced CPC, 300mA RCD & roof-garden DB', () => {
    const f = {
      ...sampleForm(),
      circuitTagStyle: 'cyprus_lsp' as const,
      cpcSizingMode: 'cyprus_reduced' as const,
      ttMainRcdMa: 300 as const,
      conduitDraftingStyle: 'cyprus_clean' as const,
      includeMicrowave: true,
      includeWasteDisposal: true,
      includeWaterSoftener: true,
      includeDoorbell: true,
      includeRoofGardenDb: true,
    }
    const payload = buildOverridesPayload(f, INITIAL_CAD_HISTORY.present)
    expect(payload.circuit_tag_style).toBe('cyprus_lsp')
    expect(payload.cpc_sizing_mode).toBe('cyprus_reduced')
    expect(payload.tt_main_rcd_ma).toBe(300)
    const brief = payload.residential_brief as Record<string, unknown>
    expect(brief.conduit_drafting_style).toBe('cyprus_clean')
    expect(brief.include_microwave_circuit).toBe(true)
    expect(brief.include_waste_disposal).toBe(true)
    expect(brief.include_water_softener).toBe(true)
    expect(brief.include_doorbell).toBe(true)
    expect(brief.include_roof_garden_db).toBe(true)
  })
})

describe('measureDistanceMm ruler geometry', () => {
  it('computes Euclidean distance and EAC 3.0m / BS 18th 2.5m bathroom socket clearance flags', () => {
    const close = measureDistanceMm({ xMm: 0, yMm: 0 }, { xMm: 2200, yMm: 0 })
    expect(close.mm).toBe(2200)
    expect(close.m).toBe(2.2)
    expect(close.passesBs18th25m).toBe(false)
    expect(close.passesEac3m).toBe(false)

    const ok = measureDistanceMm({ xMm: 1000, yMm: 1000 }, { xMm: 4000, yMm: 5000 })
    expect(ok.mm).toBe(5000)
    expect(ok.m).toBe(5.0)
    expect(ok.passesBs18th25m).toBe(true)
    expect(ok.passesEac3m).toBe(true)
  })
})

describe('cadOverridesReducer atomic batch actions', () => {
  it('applies batch add, move, circuit assign, delete & restore as single Undo/Redo steps', () => {
    let h = INITIAL_CAD_HISTORY
    h = cadOverridesReducer(h, {
      type: 'ADD_CUSTOM_DEVICES_BATCH',
      devices: [
        { device_id: 'ARR_1', room_id: 'R1', device_type: 'downlight_led', x_mm: 1000, y_mm: 1000 },
        { device_id: 'ARR_2', room_id: 'R1', device_type: 'downlight_led', x_mm: 2000, y_mm: 1000 },
        { device_id: 'ARR_3', room_id: 'R1', device_type: 'downlight_led', x_mm: 3000, y_mm: 1000 },
      ],
    })
    expect(h.present.customDevices).toHaveLength(3)
    expect(h.past).toHaveLength(1)

    h = cadOverridesReducer(h, {
      type: 'MOVE_DEVICES_BATCH',
      moves: { D1: [1100, 1200], ARR_1: [1500, 1000] },
    })
    expect(h.present.movedDevicesMm['D1']).toEqual([1100, 1200])
    expect(h.past).toHaveLength(2)

    h = cadOverridesReducer(h, {
      type: 'REASSIGN_DEVICES_CIRCUIT_BATCH',
      deviceIds: ['D1', 'D2', 'ARR_2'],
      circuitId: 'L1',
    })
    expect(h.present.deviceCircuitOverrides['D1']).toBe('L1')
    expect(h.present.deviceCircuitOverrides['D2']).toBe('L1')
    expect(h.past).toHaveLength(3)

    h = cadOverridesReducer(h, {
      type: 'DELETE_DEVICES_BATCH',
      deviceIds: ['D1', 'D2', 'ARR_3'],
    })
    expect(h.present.deletedDeviceIds).toEqual(expect.arrayContaining(['D1', 'D2']))
    expect(h.present.customDevices.map((d) => d.device_id)).not.toContain('ARR_3')
    expect(h.past).toHaveLength(4)

    h = cadOverridesReducer(h, { type: 'RESTORE_DEVICE', deviceId: 'D1' })
    expect(h.present.deletedDeviceIds).not.toContain('D1')
    expect(h.present.deletedDeviceIds).toContain('D2')

    // Undo back to initial state in exact atomic steps
    for (let i = 0; i < 5; i += 1) {
      h = cadOverridesReducer(h, { type: 'UNDO' })
    }
    expect(h.present.customDevices).toHaveLength(0)
    expect(h.present.deletedDeviceIds).toHaveLength(0)
    expect(h.present.movedDevicesMm).toEqual({})

    // Single Redo restores the entire 3-device array atomically
    h = cadOverridesReducer(h, { type: 'REDO' })
    expect(h.present.customDevices).toHaveLength(3)
  })

  it('handles single & batch device rotation overrides, Auto reset & serialization', () => {
    let h = INITIAL_CAD_HISTORY
    h = cadOverridesReducer(h, {
      type: 'ADD_CUSTOM_DEVICE',
      device: {
        device_id: 'CUST_SOCK_1',
        room_id: 'R1',
        device_type: 'socket_twin',
        x_mm: 1000,
        y_mm: 50,
        wall_angle_deg: 90,
      },
    })
    h = cadOverridesReducer(h, {
      type: 'SET_DEVICE_ROTATION',
      deviceId: 'DEV-S1',
      angleDeg: -90,
    })
    expect(h.present.deviceRotationOverridesDeg['DEV-S1']).toBe(270)

    h = cadOverridesReducer(h, {
      type: 'SET_DEVICES_ROTATION_BATCH',
      rotations: { 'DEV-S1': 450, CUST_SOCK_1: 180 },
    })
    expect(h.present.deviceRotationOverridesDeg).toEqual({
      'DEV-S1': 90,
      CUST_SOCK_1: 180,
    })

    const payload = buildOverridesPayload(sampleForm(), h.present)
    expect(payload.device_rotation_overrides_deg).toEqual({
      'DEV-S1': 90,
      CUST_SOCK_1: 180,
    })

    // Resetting custom device to Auto (null) also clears its initial locked wall_angle_deg
    h = cadOverridesReducer(h, {
      type: 'SET_DEVICE_ROTATION',
      deviceId: 'CUST_SOCK_1',
      angleDeg: null,
    })
    expect(h.present.deviceRotationOverridesDeg['CUST_SOCK_1']).toBeUndefined()
    expect(h.present.customDevices[0]?.wall_angle_deg).toBeUndefined()

    // Single Undo restores locked rotation
    h = cadOverridesReducer(h, { type: 'UNDO' })
    expect(h.present.deviceRotationOverridesDeg['CUST_SOCK_1']).toBe(180)
  })
})


