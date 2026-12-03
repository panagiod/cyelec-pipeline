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
    zeOhm: '',
    ambientC: '',
    reportLanguage: 'en',
    paperSize: 'auto',
    drawingScale: 'auto',
    pvKva: '0',
    supplyHeadroomPct: '0',
    applyCorridorCg: false,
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
      { ...sampleForm(), paperSize: 'A3', drawingScale: '1:50' },
      h.present,
    )
    expect(payload.paper_size).toBe('A3')
    expect(payload.drawing_scale).toBe('1:50')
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
