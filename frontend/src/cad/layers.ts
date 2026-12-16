import type {
  CadLayerConfigPayload,
  CadLayerGroup,
  CadLayerKey,
  CadLayerManagerState,
  CadLayerRecord,
  CadLayerStylePayload,
  CustomCadLayerPayload,
  CustomDeviceDraft,
  GranularCadLayerId,
  PlacedDeviceModel,
} from '../types/cyelec'

export interface BuiltinLayerDef {
  id: GranularCadLayerId
  code: string
  labelEn: string
  labelEl: string
  descEn: string
  descEl: string
  group: Exclude<CadLayerGroup, 'custom'>
  legacyKey: CadLayerKey | 'arch_underlay'
  defaultColor: string
}

export const BUILTIN_CAD_LAYERS: readonly BuiltinLayerDef[] = [
  // Architecture
  {
    id: 'arch_underlay',
    code: 'A-UNDERLAY',
    labelEn: 'Arch CAD Underlay',
    labelEl: 'Αρχιτ. Υπόβαθρο CAD',
    descEn: 'Original imported DXF/DWG/PDF architectural linework underlay.',
    descEl: 'Αρχικές αρχιτεκτονικές γραμμές από το εισαγόμενο αρχείο DXF/DWG/PDF.',
    group: 'arch',
    legacyKey: 'arch_underlay',
    defaultColor: '#94a3b8',
  },
  {
    id: 'rooms',
    code: 'A-AREA',
    labelEn: 'Room Fills',
    labelEl: 'Πολύγωνα Χώρων',
    descEn: 'Subtle room area fills by architectural room type (living, wet, circulation).',
    descEl: 'Χρωματική επισήμανση των αναγνωρισμένων χώρων ανά χρήση.',
    group: 'arch',
    legacyKey: 'rooms',
    defaultColor: '#cbd5e1',
  },
  {
    id: 'walls',
    code: 'A-WALL',
    labelEn: 'Walls & Structure',
    labelEl: 'Τοιχοποιία',
    descEn: 'Architectural exterior & interior load-bearing/partition walls.',
    descEl: 'Εξωτερικοί και εσωτερικοί τοίχοι της αρχιτεκτονικής κάτοψης.',
    group: 'arch',
    legacyKey: 'walls',
    defaultColor: '#1e293b',
  },
  {
    id: 'openings',
    code: 'A-DOOR-WIN',
    labelEn: 'Doors & Windows',
    labelEl: 'Θύρες & Παράθυρα',
    descEn: 'Door swings, sliding patio doors, and window openings.',
    descEl: 'Ανοίγματα θυρών και παραθύρων που καθοδηγούν τη θέση διακοπτών.',
    group: 'arch',
    legacyKey: 'openings',
    defaultColor: '#0284c7',
  },
  {
    id: 'furniture',
    code: 'A-FURN-FIXT',
    labelEn: 'Fixtures & Furniture',
    labelEl: 'Είδη Υγιεινής',
    descEn: 'Sanitary ware, tubs/showers, kitchen counters & architectural context.',
    descEl: 'Είδη υγιεινής, ντουζιέρες, πάγκοι κουζίνας και σταθερός εξοπλισμός.',
    group: 'arch',
    legacyKey: 'furniture',
    defaultColor: '#94a3b8',
  },
  {
    id: 'labels_rooms',
    code: 'A-ANNO-ROOM',
    labelEn: 'Room Titles & Areas',
    labelEl: 'Ονόματα & m² Χώρων',
    descEn: 'Room titles and floor area annotations (m²).',
    descEl: 'Ετικέτες ονομάτων χώρων και εμβαδών m² πάνω στην κάτοψη.',
    group: 'arch',
    legacyKey: 'labels',
    defaultColor: '#334155',
  },
  // Electrical Devices
  {
    id: 'e_lighting',
    code: 'E-LITE',
    labelEn: 'Luminaires & Emergency',
    labelEl: 'Φωτιστικά & Ασφαλείας',
    descEn: 'LED luminaires, sconces, pendants, mirror lights, PIR & emergency fittings.',
    descEl: 'Φωτιστικά LED, απλίκες, φωτιστικά ασφαλείας & αισθητήρες κίνησης.',
    group: 'devices',
    legacyKey: 'lighting',
    defaultColor: '#b7791f',
  },
  {
    id: 'e_switches',
    code: 'E-SWIT',
    labelEn: 'Switches & Dimmers',
    labelEl: 'Διακόπτες & Dimmers',
    descEn: 'Wall switches, dimmers, fan isolators & staircase pushbuttons.',
    descEl: 'Διακόπτες φωτισμού, dimmers, αποζεύκτες ανεμιστήρα & μπουτόν κλιμακοστασίου.',
    group: 'devices',
    legacyKey: 'lighting',
    defaultColor: '#15803d',
  },
  {
    id: 'e_sockets',
    code: 'E-SOCK',
    labelEn: '13A Sockets & Shaver',
    labelEl: 'Ρευματοδότες 13A',
    descEn: 'Twin 13A sockets, weatherproof IP65 exterior outlets & bathroom shaver units.',
    descEl: 'Διπλοί ρευματοδότες 13A, στεγανοί IP65 εξωτερικοί & ξυριστικές λουτρού.',
    group: 'devices',
    legacyKey: 'power',
    defaultColor: '#0f766e',
  },
  {
    id: 'e_hvac',
    code: 'E-AC',
    labelEn: 'HVAC, A/C & Heat Pumps',
    labelEl: 'Κλιματισμός & Θέρμανση',
    descEn: 'Split A/C isolators, VRV units, heat pumps, UFH manifolds & thermostats.',
    descEl: 'Αποζεύκτες A/C, μονάδες VRV, αντλίες θερμότητας, ενδοδαπέδια & θερμοστάτες.',
    group: 'devices',
    legacyKey: 'power',
    defaultColor: '#1d4ed8',
  },
  {
    id: 'e_appliances',
    code: 'E-APPL',
    labelEn: 'Kitchen, EV & Appliances',
    labelEl: 'Κουζίνα, EV & Συσκευές',
    descEn: 'Kitchen FCUs, cooker/oven outlets, water heaters, shutters, EV wallbox & pumps.',
    descEl: 'Διακόπτες κουζίνας, φούρνοι, θερμοσίφωνες, ρολά, φορτιστής EV & αντλίες.',
    group: 'devices',
    legacyKey: 'power',
    defaultColor: '#7e22ce',
  },
  {
    id: 'e_boards',
    code: 'E-DB-EARTHING',
    labelEn: 'Boards, Meter & Earth',
    labelEl: 'Πίνακες, Μετρητής & Γείωση',
    descEn: 'Main DB/MDB, Sub-DBs, risers, EAC meter cabinet & TT earth pit.',
    descEl: 'Κύριος πίνακας, υποπίνακες, στήλες, ερμάριο ΑΗΚ & φρεάτιο γείωσης TT.',
    group: 'devices',
    legacyKey: 'power',
    defaultColor: '#dc2626',
  },
  {
    id: 'e_elv',
    code: 'E-ELV-FIRE',
    labelEn: 'ELV, Data, Fire & KNX',
    labelEl: 'Ασθενή, Πυρανίχνευση & KNX',
    descEn: 'Cat6 RJ45, Wi-Fi APs, TV, intercom, CCTV, alarm, smoke/heat detectors & KNX.',
    descEl: 'Cat6 RJ45, Wi-Fi APs, TV, θυροτηλ., CCTV, συναγερμός, πυρανίχνευση & KNX.',
    group: 'devices',
    legacyKey: 'elv',
    defaultColor: '#4f46e5',
  },
  // Conduits, Wiring & Circuit Labels
  {
    id: 'e_cond_lighting',
    code: 'E-COND-LITE',
    labelEn: 'Lighting Conduits & Arcs',
    labelEl: 'Γραμμές & Τόξα Φωτισμού',
    descEn: 'Lighting home-run arrows, switch-to-luminaire arcs & stairwell strappers.',
    descEl: 'Βέλη φωτισμού, τόξα διακοπτών και επαφές κλιμακοστασίου.',
    group: 'wiring',
    legacyKey: 'conduits',
    defaultColor: '#16a34a',
  },
  {
    id: 'e_cond_power',
    code: 'E-COND-PWR',
    labelEn: 'Socket Power Conduits',
    labelEl: 'Γραμμές Ρευματοδοτών',
    descEn: 'Ring final & radial socket circuit conduits and wall perimeter loops.',
    descEl: 'Οδεύσεις δακτυλίων και ακτινικών κυκλωμάτων ρευματοδοτών.',
    group: 'wiring',
    legacyKey: 'conduits',
    defaultColor: '#0284c7',
  },
  {
    id: 'e_cond_hvac_appl',
    code: 'E-COND-DED',
    labelEn: 'HVAC & Dedicated Feeds',
    labelEl: 'Γραμμές A/C & Αποκλειστικών',
    descEn: 'Dedicated A/C, cooker, EV, heating circuits & kitchen DP grid arcs.',
    descEl: 'Αποκλειστικές γραμμές A/C, κουζίνας, EV και τόξα διακοπτών κουζίνας.',
    group: 'wiring',
    legacyKey: 'conduits',
    defaultColor: '#7c3aed',
  },
  {
    id: 'e_cond_elv',
    code: 'E-COND-ELV',
    labelEn: 'ELV & Fire Loops',
    labelEl: 'Βρόχοι Ασθενών & Πυρ/σης',
    descEn: 'Smoke detector loops, KNX bus chains and Cat6/Wi-Fi star runs.',
    descEl: 'Βρόχοι πυρανίχνευσης, δίαυλος KNX και οδεύσεις Cat6 προς το rack.',
    group: 'wiring',
    legacyKey: 'conduits',
    defaultColor: '#4f46e5',
  },
  {
    id: 'labels_circuits',
    code: 'E-ANNO-CKT',
    labelEn: 'Circuit & Device Tags',
    labelEl: 'Κωδικοί Κυκλωμάτων (L/S/P)',
    descEn: 'Circuit tags (L1, S1, AC1, P1…) and home-run callouts.',
    descEl: 'Ετικέτες κυκλωμάτων (L1, S1, AC1…) και βέλη προς πίνακα.',
    group: 'wiring',
    legacyKey: 'labels',
    defaultColor: '#1e293b',
  },
  // Compliance, Photometrics & Sheet
  {
    id: 'wet_zones',
    code: 'E-WETZONE',
    labelEn: 'Wet Zones (Sec 701)',
    labelEl: 'Ζώνες Λουτρού 701',
    descEn: 'BS 7671 Section 701 / Cyprus EAC 3.0 m or 2.5 m bathroom socket exclusion zones.',
    descEl: 'Ζώνες αποκλεισμού ρευματοδοτών 3.0 m / 2.5 m σε λουτρά (Τμ. 701).',
    group: 'sheet',
    legacyKey: 'wet_zones',
    defaultColor: '#dc2626',
  },
  {
    id: 'heatmap',
    code: 'E-LUX-MAP',
    labelEn: '2D Lux Heatmap',
    labelEl: 'Χάρτης Φωτισμού (Lux)',
    descEn: 'EN 12464-1 photometric 2D illuminance contours & Lux scale.',
    descEl: 'Φωτομετρικός χάρτης 2D Lux (50–500+ lx) και κλίμακα φωτεινότητας.',
    group: 'sheet',
    legacyKey: 'heatmap',
    defaultColor: '#22c55e',
  },
  {
    id: 'legend',
    code: 'E-TITLE',
    labelEn: 'Sheet Legend & Title Block',
    labelEl: 'Υπόμνημα & Πινακίδιο',
    descEn: 'Right-hand IEC 60617 symbol legend and ISO 5457 / ETEK title block.',
    descEl: 'Δεξί υπόμνημα συμβόλων IEC 60617 και πινακίδιο τίτλου ΕΤΕΚ.',
    group: 'sheet',
    legacyKey: 'legend',
    defaultColor: '#64748b',
  },
]

export const BUILTIN_LAYER_MAP: Record<string, BuiltinLayerDef> = Object.fromEntries(
  BUILTIN_CAD_LAYERS.map((l) => [l.id, l]),
)

export const LAYER_GROUP_LABELS: Record<CadLayerGroup, { en: string; el: string }> = {
  arch: { en: 'Architecture', el: 'Αρχιτεκτονικά' },
  devices: { en: 'Electrical Devices', el: 'Ηλεκτρ. Συσκευές' },
  wiring: { en: 'Conduits & Tags', el: 'Γραμμές & Ετικέτες' },
  sheet: { en: 'Compliance & Sheet', el: 'Ζώνες & Φύλλο' },
  custom: { en: 'Custom Layers', el: 'Προσαρμοσμένα' },
}

export interface CadLayerDisciplinePreset {
  id: string
  labelEn: string
  labelEl: string
  hiddenIds: GranularCadLayerId[]
}

export const CAD_LAYER_PRESETS: readonly CadLayerDisciplinePreset[] = [
  { id: 'all', labelEn: 'All', labelEl: 'Όλα', hiddenIds: [] },
  {
    id: 'lighting',
    labelEn: 'Lighting',
    labelEl: 'Φωτισμός',
    hiddenIds: [
      'e_sockets',
      'e_hvac',
      'e_appliances',
      'e_elv',
      'e_cond_power',
      'e_cond_hvac_appl',
      'e_cond_elv',
      'wet_zones',
    ],
  },
  {
    id: 'power',
    labelEn: 'Power',
    labelEl: 'Ισχύς',
    hiddenIds: ['e_lighting', 'e_switches', 'e_elv', 'e_cond_lighting', 'e_cond_elv'],
  },
  {
    id: 'hvac',
    labelEn: 'HVAC',
    labelEl: 'A/C',
    hiddenIds: [
      'e_lighting',
      'e_switches',
      'e_sockets',
      'e_elv',
      'e_cond_lighting',
      'e_cond_power',
      'e_cond_elv',
      'wet_zones',
    ],
  },
  {
    id: 'elv',
    labelEn: 'ELV / Fire',
    labelEl: 'Ασθενή',
    hiddenIds: [
      'e_lighting',
      'e_switches',
      'e_sockets',
      'e_hvac',
      'e_appliances',
      'e_cond_lighting',
      'e_cond_power',
      'e_cond_hvac_appl',
      'wet_zones',
    ],
  },
  {
    id: 'clean',
    labelEn: 'Clean Plan',
    labelEl: 'Καθαρό',
    hiddenIds: [
      'e_cond_lighting',
      'e_cond_power',
      'e_cond_hvac_appl',
      'e_cond_elv',
      'wet_zones',
      'furniture',
    ],
  },
]

const SWITCH_DEVICE_TYPES = new Set([
  'switch',
  'dimmer_switch',
  'fan_isolator_3p',
  'staircase_pushbutton',
])

const BOARD_DEVICE_TYPES = new Set([
  'eac_meter_cabinet',
  'earth_pit',
  'ev_sub_db',
  'pool_sub_db',
])

const ELV_DEVICE_TYPES = new Set([
  'telecom_cabinet',
  'data_rj45',
  'tv_outlet',
  'tv_antenna_riser',
  'wifi_ap',
  'intercom_outdoor',
  'intercom_indoor',
  'alarm_panel',
  'alarm_pir',
  'alarm_keypad',
  'alarm_siren',
  'cctv_camera',
  'smoke_detector',
  'heat_detector',
  'fire_alarm_panel',
  'fire_call_point',
  'fire_sounder',
  'knx_keypad',
])

const LIGHTING_DEVICE_TYPES = new Set([
  'luminaire',
  'pendant_light',
  'wall_sconce',
  'linear_cove',
  'outdoor_pir_light',
  'garden_bollard',
  'exterior_facade_light',
  'mirror_light',
  'exhaust_fan',
  'switch',
  'dimmer_switch',
  'staircase_pushbutton',
  'doorbell_pushbutton',
  'fan_isolator_3p',
  'emergency_luminaire',
  'exit_sign',
  'pir_occupancy_sensor',
])

const SOCKET_DEVICE_TYPES = new Set([
  'socket_twin',
  'shaver_socket',
  'exterior_socket_ip65',
])

const HVAC_DEVICE_TYPES = new Set([
  'split_ac',
  'room_thermostat',
  'heat_pump_outdoor',
  'heat_pump_hydrobox',
  'ufh_manifold',
  'vrv_outdoor',
  'vrv_indoor_isolator',
  'exhaust_fan',
  'co_jet_fan',
])

/** Mirrors Python `resolve_device_cad_layer` 1:1. */
export function resolveDefaultDeviceLayerId(deviceType: string): GranularCadLayerId {
  const dt = deviceType.trim().toLowerCase()
  if (SWITCH_DEVICE_TYPES.has(dt)) return 'e_switches'
  if (BOARD_DEVICE_TYPES.has(dt)) return 'e_boards'
  if (ELV_DEVICE_TYPES.has(dt)) return 'e_elv'
  if (LIGHTING_DEVICE_TYPES.has(dt)) return 'e_lighting'
  if (SOCKET_DEVICE_TYPES.has(dt)) return 'e_sockets'
  if (HVAC_DEVICE_TYPES.has(dt)) return 'e_hvac'
  return 'e_appliances'
}

export function resolveDeviceLayerId(
  deviceId: string,
  deviceType: string,
  deviceLayerOverrides: Record<string, string>,
): string {
  const ovr = deviceLayerOverrides[deviceId]
  if (ovr && ovr !== 'auto') return ovr
  return resolveDefaultDeviceLayerId(deviceType)
}

export function sanitizeCustomLayerId(raw: string, existingIds: Set<string>): string {
  const slug = raw
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, '_')
    .replace(/^_+|_+$/g, '')
    .slice(0, 32)
  const base = `custom_${slug || 'layer'}`
  if (!existingIds.has(base)) return base
  let n = 2
  while (existingIds.has(`${base}_${n}`)) n += 1
  return `${base}_${n}`
}

export function createInitialCadLayerState(): CadLayerManagerState {
  return {
    activeLayerId: 'auto',
    layers: BUILTIN_CAD_LAYERS.map((d) => ({
      ...d,
      color: d.defaultColor,
      visible: true,
      locked: false,
      opacity: 1,
      printable: true,
      isCustom: false,
    })),
    isolatedLayerId: null,
    isolatedMode: 'fade',
    preIsolateSnapshot: null,
    archFaded: false,
    applyToExports: true,
  }
}

export type CadLayerAction =
  | { type: 'TOGGLE_VISIBLE'; layerId: string }
  | { type: 'SET_VISIBLE'; layerId: string; visible: boolean }
  | { type: 'TOGGLE_LOCK'; layerId: string }
  | { type: 'SET_LOCK'; layerId: string; locked: boolean }
  | { type: 'TOGGLE_PRINTABLE'; layerId: string }
  | { type: 'SET_OPACITY'; layerId: string; opacity: number }
  | { type: 'SET_COLOR'; layerId: string; color: string }
  | { type: 'RESET_COLOR'; layerId: string }
  | { type: 'SET_ACTIVE_LAYER'; layerId: string }
  | { type: 'ISOLATE_LAYER'; layerId: string; mode?: 'fade' | 'hide' }
  | { type: 'UNISOLATE' }
  | { type: 'TOGGLE_FADE_ARCH' }
  | { type: 'APPLY_PRESET'; presetId: string }
  | { type: 'APPLY_LEGACY_HIDDEN'; hidden: Partial<Record<CadLayerKey, boolean>> }
  | { type: 'TOGGLE_LEGACY_LAYER'; legacyKey: CadLayerKey }
  | { type: 'SHOW_ALL' }
  | { type: 'UNLOCK_ALL' }
  | { type: 'RESET_ALL' }
  | { type: 'ADD_CUSTOM_LAYER'; name: string; code?: string; color?: string; setActive?: boolean }
  | {
      type: 'UPDATE_CUSTOM_LAYER'
      layerId: string
      patch: Partial<Pick<CadLayerRecord, 'labelEn' | 'labelEl' | 'code' | 'color'>>
    }
  | { type: 'DELETE_CUSTOM_LAYER'; layerId: string }
  | { type: 'TOGGLE_APPLY_TO_EXPORTS'; enabled?: boolean }

function clampOpacity(val: number): number {
  if (!Number.isFinite(val)) return 1
  return Math.round(Math.min(1, Math.max(0.05, val)) * 100) / 100
}

const ARCH_KEEP_VISIBLE_ON_FADE = new Set<string>(['walls', 'rooms', 'openings', 'arch_underlay'])

export function cadLayersReducer(
  state: CadLayerManagerState,
  action: CadLayerAction,
): CadLayerManagerState {
  switch (action.type) {
    case 'TOGGLE_VISIBLE': {
      return {
        ...state,
        layers: state.layers.map((l) =>
          l.id === action.layerId ? { ...l, visible: !l.visible } : l,
        ),
      }
    }
    case 'SET_VISIBLE': {
      return {
        ...state,
        layers: state.layers.map((l) =>
          l.id === action.layerId ? { ...l, visible: action.visible } : l,
        ),
      }
    }
    case 'TOGGLE_LOCK': {
      return {
        ...state,
        layers: state.layers.map((l) =>
          l.id === action.layerId ? { ...l, locked: !l.locked } : l,
        ),
      }
    }
    case 'SET_LOCK': {
      return {
        ...state,
        layers: state.layers.map((l) =>
          l.id === action.layerId ? { ...l, locked: action.locked } : l,
        ),
      }
    }
    case 'TOGGLE_PRINTABLE': {
      return {
        ...state,
        layers: state.layers.map((l) =>
          l.id === action.layerId ? { ...l, printable: !l.printable } : l,
        ),
      }
    }
    case 'SET_OPACITY': {
      const nextOp = clampOpacity(action.opacity)
      return {
        ...state,
        layers: state.layers.map((l) =>
          l.id === action.layerId ? { ...l, opacity: nextOp } : l,
        ),
      }
    }
    case 'SET_COLOR': {
      if (!/^#[0-9A-Fa-f]{6}$/.test(action.color)) return state
      return {
        ...state,
        layers: state.layers.map((l) =>
          l.id === action.layerId ? { ...l, color: action.color } : l,
        ),
      }
    }
    case 'RESET_COLOR': {
      return {
        ...state,
        layers: state.layers.map((l) =>
          l.id === action.layerId ? { ...l, color: l.defaultColor } : l,
        ),
      }
    }
    case 'SET_ACTIVE_LAYER': {
      if (action.layerId === 'auto') {
        return { ...state, activeLayerId: 'auto' }
      }
      const target = state.layers.find((l) => l.id === action.layerId)
      if (!target) return state
      return {
        ...state,
        activeLayerId: action.layerId,
        // AutoCAD behavior: making a hidden layer current automatically turns it ON
        layers: target.visible
          ? state.layers
          : state.layers.map((l) => (l.id === action.layerId ? { ...l, visible: true } : l)),
      }
    }
    case 'ISOLATE_LAYER': {
      const target = state.layers.find((l) => l.id === action.layerId)
      if (!target) return state
      const mode = action.mode ?? state.isolatedMode
      // Clicking isolate on the already-isolated layer in the same mode toggles Unisolate
      if (state.isolatedLayerId === action.layerId && state.isolatedMode === mode) {
        return cadLayersReducer(state, { type: 'UNISOLATE' })
      }
      const snapshot =
        state.preIsolateSnapshot ??
        Object.fromEntries(
          state.layers.map((l) => [l.id, { visible: l.visible, opacity: l.opacity }]),
        )
      return {
        ...state,
        isolatedLayerId: action.layerId,
        isolatedMode: mode,
        preIsolateSnapshot: snapshot,
        layers: state.layers.map((l) => {
          if (l.id === action.layerId) {
            return { ...l, visible: true, opacity: 1 }
          }
          if (mode === 'hide') {
            return { ...l, visible: false }
          }
          // AutoCAD LAYISO fade mode: keep architectural base softly visible at 22%, dim other electrical layers to 12%
          const baseVis = snapshot[l.id]?.visible ?? l.visible
          return {
            ...l,
            visible: baseVis,
            opacity: ARCH_KEEP_VISIBLE_ON_FADE.has(l.id) ? 0.25 : 0.12,
          }
        }),
      }
    }
    case 'UNISOLATE': {
      if (!state.isolatedLayerId) return state
      const snap = state.preIsolateSnapshot
      return {
        ...state,
        isolatedLayerId: null,
        preIsolateSnapshot: null,
        layers: state.layers.map((l) => {
          const prev = snap?.[l.id]
          if (!prev) return { ...l, visible: true, opacity: 1 }
          return { ...l, visible: prev.visible, opacity: prev.opacity }
        }),
      }
    }
    case 'TOGGLE_FADE_ARCH': {
      const nextFaded = !state.archFaded
      return {
        ...state,
        archFaded: nextFaded,
        layers: state.layers.map((l) =>
          l.group === 'arch' ? { ...l, opacity: nextFaded ? 0.35 : 1 } : l,
        ),
      }
    }
    case 'APPLY_PRESET': {
      const preset = CAD_LAYER_PRESETS.find((p) => p.id === action.presetId)
      if (!preset) return state
      const hiddenSet = new Set<string>(preset.hiddenIds)
      return {
        ...state,
        isolatedLayerId: null,
        preIsolateSnapshot: null,
        layers: state.layers.map((l) => ({
          ...l,
          visible: !hiddenSet.has(l.id),
          opacity: l.group === 'arch' && state.archFaded ? 0.35 : 1,
        })),
      }
    }
    case 'APPLY_LEGACY_HIDDEN': {
      return {
        ...state,
        isolatedLayerId: null,
        preIsolateSnapshot: null,
        layers: state.layers.map((l) => {
          if (l.isCustom || l.legacyKey === 'arch_underlay') return { ...l, visible: true }
          return { ...l, visible: !action.hidden[l.legacyKey] }
        }),
      }
    }
    case 'TOGGLE_LEGACY_LAYER': {
      const matching = state.layers.filter((l) => l.legacyKey === action.legacyKey)
      if (matching.length === 0) return state
      const anyVisible = matching.some((l) => l.visible)
      const nextVis = !anyVisible
      return {
        ...state,
        layers: state.layers.map((l) =>
          l.legacyKey === action.legacyKey ? { ...l, visible: nextVis } : l,
        ),
      }
    }
    case 'SHOW_ALL': {
      return {
        ...state,
        isolatedLayerId: null,
        preIsolateSnapshot: null,
        archFaded: false,
        layers: state.layers.map((l) => ({ ...l, visible: true, opacity: 1 })),
      }
    }
    case 'UNLOCK_ALL': {
      return {
        ...state,
        layers: state.layers.map((l) => (l.locked ? { ...l, locked: false } : l)),
      }
    }
    case 'RESET_ALL': {
      return createInitialCadLayerState()
    }
    case 'ADD_CUSTOM_LAYER': {
      const cleanName = action.name.trim().slice(0, 64)
      if (!cleanName) return state
      const customCount = state.layers.filter((l) => l.isCustom).length
      if (customCount >= 48) return state
      const existingIds = new Set(state.layers.map((l) => l.id))
      const id = sanitizeCustomLayerId(cleanName, existingIds)
      const rawCode = (action.code?.trim() || `E-USER-${customCount + 1}`)
        .toUpperCase()
        .replace(/[^A-Z0-9_-]+/g, '-')
        .slice(0, 31)
      const code = rawCode || `E-USER-${customCount + 1}`
      const color = action.color && /^#[0-9A-Fa-f]{6}$/.test(action.color) ? action.color : '#0ea5e9'
      const record: CadLayerRecord = {
        id,
        code,
        labelEn: cleanName,
        labelEl: cleanName,
        descEn: `Custom engineer CAD layer (${code}). Exported to SVG, PDF & AutoCAD DXF.`,
        descEl: `Προσαρμοσμένο επίπεδο CAD (${code}). Εξάγεται σε SVG, PDF & AutoCAD DXF.`,
        group: 'custom',
        legacyKey: 'power',
        defaultColor: color,
        color,
        visible: true,
        locked: false,
        opacity: 1,
        printable: true,
        isCustom: true,
      }
      return {
        ...state,
        activeLayerId: action.setActive ? id : state.activeLayerId,
        layers: [...state.layers, record],
      }
    }
    case 'UPDATE_CUSTOM_LAYER': {
      return {
        ...state,
        layers: state.layers.map((l) => {
          if (l.id !== action.layerId || !l.isCustom) return l
          return { ...l, ...action.patch }
        }),
      }
    }
    case 'DELETE_CUSTOM_LAYER': {
      const target = state.layers.find((l) => l.id === action.layerId)
      if (!target || !target.isCustom) return state
      return {
        ...state,
        activeLayerId: state.activeLayerId === action.layerId ? 'auto' : state.activeLayerId,
        isolatedLayerId: state.isolatedLayerId === action.layerId ? null : state.isolatedLayerId,
        layers: state.layers.filter((l) => l.id !== action.layerId),
      }
    }
    case 'TOGGLE_APPLY_TO_EXPORTS': {
      return {
        ...state,
        applyToExports:
          action.enabled !== undefined ? action.enabled : !state.applyToExports,
      }
    }
  }
}

export function getLayerById(
  state: CadLayerManagerState,
  layerId: string,
): CadLayerRecord | undefined {
  return state.layers.find((l) => l.id === layerId)
}

export function isLayerLocked(state: CadLayerManagerState, layerId: string): boolean {
  return Boolean(state.layers.find((l) => l.id === layerId)?.locked)
}

export function isLayerVisible(state: CadLayerManagerState, layerId: string): boolean {
  const lyr = state.layers.find((l) => l.id === layerId)
  return lyr ? lyr.visible : true
}

export function isDeviceLocked(
  state: CadLayerManagerState | undefined,
  deviceId: string,
  deviceType: string | undefined,
  deviceLayerOverrides: Record<string, string>,
): boolean {
  if (!state) return false
  const lid = deviceType
    ? resolveDeviceLayerId(deviceId, deviceType, deviceLayerOverrides)
    : deviceLayerOverrides[deviceId]
  if (!lid) return false
  return isLayerLocked(state, lid)
}

export function isPlacementLayerLocked(
  state: CadLayerManagerState | undefined,
  placeDeviceType: string,
): { locked: boolean; layer: CadLayerRecord | undefined } {
  if (!state) return { locked: false, layer: undefined }
  const targetId =
    state.activeLayerId !== 'auto'
      ? state.activeLayerId
      : resolveDefaultDeviceLayerId(placeDeviceType)
  const layer = getLayerById(state, targetId)
  return { locked: Boolean(layer?.locked), layer }
}

export function computeLayerEntityCounts(
  placedDevices: PlacedDeviceModel[],
  customDevices: CustomDeviceDraft[],
  deletedDeviceIds: string[],
  deviceLayerOverrides: Record<string, string>,
): Record<string, number> {
  const deletedSet = new Set(deletedDeviceIds)
  const counts: Record<string, number> = {}
  const bump = (lid: string) => {
    counts[lid] = (counts[lid] ?? 0) + 1
  }
  for (const d of placedDevices) {
    if (deletedSet.has(d.device_id)) continue
    bump(resolveDeviceLayerId(d.device_id, d.device_type, deviceLayerOverrides))
  }
  for (const c of customDevices) {
    bump(resolveDeviceLayerId(c.device_id, c.device_type, deviceLayerOverrides))
  }
  return counts
}

export function computeLegacyHiddenLayers(
  state: CadLayerManagerState,
): Partial<Record<CadLayerKey, boolean>> {
  const legacyKeys: CadLayerKey[] = [
    'rooms',
    'walls',
    'openings',
    'furniture',
    'wet_zones',
    'heatmap',
    'conduits',
    'lighting',
    'power',
    'elv',
    'labels',
    'legend',
  ]
  const out: Partial<Record<CadLayerKey, boolean>> = {}
  for (const key of legacyKeys) {
    const group = state.layers.filter((l) => !l.isCustom && l.legacyKey === key)
    if (group.length > 0 && group.every((l) => !l.visible)) {
      out[key] = true
    }
  }
  return out
}

export function countModifiedLayers(state: CadLayerManagerState): number {
  let count = 0
  for (const l of state.layers) {
    if (
      l.isCustom ||
      !l.visible ||
      l.locked ||
      !l.printable ||
      l.opacity < 0.995 ||
      l.color.toLowerCase() !== l.defaultColor.toLowerCase()
    ) {
      count += 1
    }
  }
  return count
}

/**
 * Serialize CAD layer state into the strict Pydantic `CadLayerConfig` wire payload.
 * Returns `undefined` when all layers are at pristine defaults with no custom layers or overrides.
 */
export function buildCadLayersApiPayload(
  state: CadLayerManagerState | undefined,
  deviceLayerOverrides: Record<string, string>,
): CadLayerConfigPayload | undefined {
  const devOverrides = Object.fromEntries(
    Object.entries(deviceLayerOverrides).filter(([, v]) => Boolean(v) && v !== 'auto'),
  )
  const hasDevOverrides = Object.keys(devOverrides).length > 0

  if (!state) {
    if (!hasDevOverrides) return undefined
    return {
      active_layer_id: null,
      layers: {},
      custom_layers: [],
      device_layer_overrides: devOverrides,
      apply_to_exports: true,
    }
  }

  const layersPayload: Record<string, CadLayerStylePayload> = {}
  const customLayersPayload: CustomCadLayerPayload[] = []

  for (const l of state.layers) {
    if (l.isCustom) {
      customLayersPayload.push({
        id: l.id,
        name: l.labelEn,
        code: l.code,
        color: l.color,
        visible: l.visible,
        locked: l.locked,
        opacity: l.opacity,
        printable: l.printable,
      })
      continue
    }
    const colorModified = l.color.toLowerCase() !== l.defaultColor.toLowerCase()
    const isModified =
      !l.visible || l.locked || !l.printable || l.opacity < 0.995 || colorModified
    if (isModified) {
      layersPayload[l.id] = {
        visible: l.visible,
        locked: l.locked,
        opacity: l.opacity,
        color: colorModified ? l.color : null,
        printable: l.printable,
      }
    }
  }

  const hasChanges =
    Object.keys(layersPayload).length > 0 ||
    customLayersPayload.length > 0 ||
    hasDevOverrides ||
    state.activeLayerId !== 'auto' ||
    !state.applyToExports

  if (!hasChanges) return undefined

  return {
    active_layer_id: state.activeLayerId !== 'auto' ? state.activeLayerId : null,
    layers: layersPayload,
    custom_layers: customLayersPayload,
    device_layer_overrides: devOverrides,
    apply_to_exports: state.applyToExports,
  }
}
