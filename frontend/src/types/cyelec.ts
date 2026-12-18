export type UiLang = 'en' | 'el'

export type BenchmarkId =
  | 'apartment_3bed'
  | 'villa_pv_ev'
  | 'villa_2storey'
  | 'apartment_block_cyprus'
  | 'commercial_office'

export type RoomType =
  | 'living_room'
  | 'kitchen'
  | 'kitchen_living'
  | 'master_bedroom'
  | 'bedroom'
  | 'bathroom'
  | 'ensuite'
  | 'wc'
  | 'corridor'
  | 'utility'
  | 'veranda'
  | 'storage'
  | 'open_office'
  | 'meeting_room'
  | 'server_room'
  | 'retail_floor'
  | 'warehouse'
  | 'plant_room'
  | 'stairwell'
  | 'lift_shaft'
  | 'common_lobby'
  | 'parking_pilotis'
  | 'underground_garage'
  | 'meter_room'

export const ALL_ROOM_TYPES: RoomType[] = [
  'living_room',
  'kitchen',
  'kitchen_living',
  'master_bedroom',
  'bedroom',
  'bathroom',
  'ensuite',
  'wc',
  'corridor',
  'common_lobby',
  'stairwell',
  'utility',
  'veranda',
  'storage',
  'parking_pilotis',
  'underground_garage',
  'meter_room',
  'plant_room',
  'lift_shaft',
  'open_office',
  'meeting_room',
  'server_room',
  'retail_floor',
  'warehouse',
]

export interface CyElecBootstrapConfig {
  uiLang: UiLang
  version: string
  showApiDocs: boolean
  ifcAvailable: boolean
  dwgAvailable: boolean
  ocrAvailable: boolean
  authRequired: boolean
  inviteCodeRequired: boolean
  stripeConfigured?: boolean
  emailConfigured?: boolean
  mailProvider?: string
  agentIngestAvailable?: boolean
  agentIngestMode?: 'off' | 'opt_in' | 'auto' | 'force'
  guideTabHtml: string
}

export interface DxfLayerInfo {
  layer_name: string
  entity_count: number
  inferred_role: string
}

export interface PdfPagePreflight {
  page_no: number
  width_pt: number
  height_pt: number
  vector_segments: number
  text_words: number
  is_vector: boolean
  detected_scale: number | null
  title_hint: string
  suggested_role: 'floor_plan' | 'site_plan' | 'elevation_section' | 'unknown'
  suggested_floor: string
  thumbnail_data_url: string
}

export interface PdfPreflightResult {
  filename: string
  page_count: number
  inspected_pages: number
  classification: 'vector_single' | 'vector_multipage' | 'scanned_raster'
  vector_floor_pages: number[]
  scanned_floor_pages: number[]
  ocr_available: boolean
  pages: PdfPagePreflight[]
  recommended_action: string
}

export type RoomDetectionSource =
  | 'ocr_wall'
  | 'ocr_openplan'
  | 'ocr_semiopen'
  | 'wall_inferred'
  | 'ocr_auto'
  | 'manual'

export interface UnassignedChamber {
  x0_px: number
  y0_px: number
  x1_px: number
  y1_px: number
  area_m2: number
}

export interface FloorCrossCheck {
  source_footprint_m2: number
  extracted_rooms_m2: number
  footprint_coverage_pct: number
  ocr_confirmed_count: number
  wall_inferred_count: number
  voids_excluded_count: number
  voids_excluded_m2: number
  doors_detected_count: number
  unassigned_chambers: UnassignedChamber[]
  detected_features: string[]
  printed_max_span_m: number | null
  measured_footprint_span_m: number | null
  scale_deviation_pct: number | null
  scale_verified: boolean
  status: 'pass' | 'review' | 'incomplete'
  notes: string[]
}

export interface AutoDetectedRoom {
  label: string
  room_type: RoomType
  x0_px: number
  y0_px: number
  x1_px: number
  y1_px: number
  polygon_px?: Array<[number, number]>
  source?: Exclude<RoomDetectionSource, 'manual'>
  area_m2: number
  confidence: number
}

export interface AutoDetectedFloor {
  page_no: number
  floor: string
  title_hint: string
  submain_m: number
  detected_scale: number
  mm_per_px: number
  image_width_px: number
  image_height_px: number
  db_px: [number, number] | null
  doors_px?: Array<[number, number]>
  underlay_segments_px?: Array<[number, number, number, number]>
  void_polygons_px?: Array<Array<[number, number]>>
  rooms: AutoDetectedRoom[]
  cross_check?: FloorCrossCheck | null
}

export interface AutoDetectedBlueprintResponse {
  ocr_available: boolean
  detected_floors: AutoDetectedFloor[]
  overall_coverage_pct?: number
  cross_check_status?: 'pass' | 'review' | 'incomplete'
  detected_features?: string[]
  cross_check_notes?: string[]
  summary: string
}

export interface PdfPageImageResponse {
  page_no: number
  width_px: number
  height_px: number
  image_data_url: string
}

export interface ExportedFloorDxf {
  floor: string
  filename: string
  submain_m: number
  room_count: number
  total_area_m2: number
  dxf_text: string
}

export interface TracedRoomBox {
  id: string
  label: string
  roomType: RoomType
  x0Px: number
  y0Px: number
  x1Px: number
  y1Px: number
  polygonPx?: Array<[number, number]>
  areaM2?: number
  source: RoomDetectionSource
  confidence?: number
}

export interface TracedFloorState {
  pageNo: number
  floor: string
  titleHint: string
  submainM: number
  widthPt: number
  imageWidthPx?: number
  imageHeightPx?: number
  mmPerPx: number | null
  calLine: { x1: number; y1: number; x2: number; y2: number; meters: number } | null
  dbPx: { x: number; y: number } | null
  doorsPx: Array<[number, number]>
  voidPolygonsPx: Array<Array<[number, number]>>
  crossCheck: FloorCrossCheck | null
  rooms: TracedRoomBox[]
}

export interface BlueprintCrossCheckFloorSnapshot {
  pageNo: number
  floor: string
  titleHint: string
  roomCount: number
  areaM2: number
  crossCheck: FloorCrossCheck | null
  thumbnailUrl: string
}

export interface BlueprintCrossCheckSnapshot {
  sourcePdfName: string
  sourceFile: File
  overallCoveragePct: number
  status: 'pass' | 'review' | 'incomplete'
  detectedFeatures: string[]
  notes: string[]
  floors: BlueprintCrossCheckFloorSnapshot[]
}

export interface FloorRowSpec {
  filename: string
  floor: string
  submainM: number
}

export interface VectorPagePick {
  pageNo: number
  selected: boolean
  floor: string
  submainM: number
}

export interface BuildingRoom {
  id: string
  raw_label: string
  label_is_custom?: boolean
  normalized_type: RoomType
  floor: string
  area_m2: number
  ceiling_height_mm: number
  is_wet_room?: boolean
  is_outdoor?: boolean
}

export type InstallationMethod = 'A' | 'B' | 'C' | 'D' | 'E' | 'F'
export type InsulationType = 'pvc_70c' | 'xlpe_90c' | 'fp_cwz'
export type ConductorMaterial = 'copper' | 'aluminium'
export type MotorStartingMode = 'none' | 'dol' | 'soft_start' | 'vfd_inverter' | 'vvvf_lift'

export interface PlacedDeviceModel {
  device_id: string
  room_id: string
  device_type: string
  label: string
  label_is_custom?: boolean
  location_mm: { x_mm: number; y_mm: number }
  mounting_height_mm: number
  wall_angle_deg?: number
  rotation_is_manual?: boolean
  ip_rating: string
  circuit_id?: string | null
  switch_group?: string | null
  switch_type?: string | null
  luminaire_wattage_w?: number | null
  luminaire_fixture_type?: string | null
  lumens?: number | null
}

export interface CircuitResult {
  spec: {
    circuit_id: string
    board_id?: string
    description: string
    description_is_custom?: boolean
    category?: string
    topology?: 'radial' | 'ring_final'
    room_ids?: string[]
    connected_load_w?: number
    diversified_load_w?: number
    diversity_factor?: number
    power_factor?: number
    design_current_ib_a: number
    length_m: number
    installation_method?: InstallationMethod
    insulation_type?: InsulationType
    conductor_material?: ConductorMaterial
    parallel_runs?: number
    motor_starting_mode?: MotorStartingMode
    harmonic_3rd_pct?: number
    grouping_count: number
    ambient_temp_c?: number
    vd_limit_pct?: number
    is_three_phase?: boolean
    rcd_protected?: boolean
    rcd_idn_ma?: number | null
  }
  phase: 'L1' | 'L2' | 'L3' | '3P'
  board_way_ref?: string
  custom_tag?: string | null
  cyprus_tag?: string
  cyprus_short_tag?: string
  point_count?: number
  breaker_in_a: number
  breaker_curve: string
  device_label: string
  vendor_catalog_ref?: string
  cable_mm2: number
  cpc_mm2: number
  conductor_material?: ConductorMaterial
  insulation_type?: InsulationType
  parallel_runs?: number
  cable_spec_label?: string
  ca?: number
  cg?: number
  ci?: number
  cs?: number
  ch_harmonic?: number
  neutral_sizing_governing?: boolean
  effective_derating?: number
  it_tabulated_a?: number
  iz_derated_a: number
  required_iz_a: number
  thermal_pass?: boolean
  mv_per_a_per_m?: number
  voltage_drop_v?: number
  voltage_drop_pct: number
  voltage_drop_pass?: boolean
  starting_vd_pct?: number | null
  starting_vd_pass?: boolean
  r1_plus_r2_ohm?: number
  zs_ohm?: number
  zs_max_ohm?: number
  earth_fault_pass?: boolean
  earth_fault_method?: 'TT_RCD' | 'TN_ZS'
  tt_touch_voltage_v?: number | null
  cpc_min_mm2?: number
  cpc_adiabatic_pass?: boolean
  recommended_containment?: string
  overall_pass: boolean
  upsize_reasons?: string[]
}

export interface ReviewFlag {
  code: string
  severity: 'blocker' | 'warning' | 'info'
  category?: string
  message: string
  circuit_id?: string | null
  regulation_ref?: string | null
  standard_ref?: string | null
}

export interface BoqItem {
  item_no: string
  category: string
  description_en: string
  description_el: string
  unit: string
  quantity: number
  unit_rate_eur: number
  total_eur: number
}

export interface DinRailRowSummary {
  row_no: number
  rail_label?: string
  rail_phase?: string
  modules_used: number
  modules_capacity: number
  slots?: Array<{
    slot_start_m: number
    width_m: number
    kind: string
    code: string
    label: string
    phase: string
    circuit_id?: string | null
    rating_a?: number | null
  }>
}

export interface DinRailBoardSummary {
  board_id: string
  short_label?: string | null
  display_name?: string | null
  floor: string
  board_role?: string
  parent_board_id?: string | null
  eac_meter_id?: string | null
  standard_ref?: string
  ip_rating?: string
  busbar_rating_a?: number
  incoming_supply_spec?: string
  enclosure_dims_mm?: string
  power_dissipation_w?: number
  max_enclosure_dissipation_w?: number
  phase_loads_a?: Record<string, number>
  incoming_ipf_ka?: number
  min_device_icu_ka?: number
  selectivity_note?: string
  total_modules_used: number
  spare_modules?: number
  total_modules_capacity: number
  spare_pct: number
  enclosure_spec?: string
  rows?: DinRailRowSummary[]
  selectivity_pass: boolean
  thermal_pass: boolean
}

export interface SolvedSubMainSummary {
  board_id: string
  parent_board_id: string
  floor: string
  design_current_ib_a: number
  is_three_phase: boolean
  breaker_in_a: number
  breaker_curve: string
  device_label: string
  cable_mm2: number
  cpc_mm2: number
  conductor_material: ConductorMaterial
  insulation_type: InsulationType
  parallel_runs: number
  cable_spec_label?: string
  length_m: number
  installation_method: InstallationMethod
  voltage_drop_pct: number
  cumulative_lighting_vd_pct?: number
  cumulative_power_vd_pct?: number
  thermal_pass: boolean
  earth_fault_pass: boolean
  overall_pass: boolean
  flags?: ReviewFlag[]
}

export interface RoomLumenCheckModel {
  room_id: string
  room_label: string
  floor?: string
  area_m2?: number
  target_lux: number
  achieved_lux: number
  min_lux?: number | null
  uniformity_u0?: number | null
  u0_target?: number
  ugr_estimated?: number | null
  ugr_target?: number | null
  ugr_pass?: boolean
  lpd_w_per_m2?: number | null
  lpd_target_w_per_m2?: number | null
  lpd_pass?: boolean
  polar_profile_name?: string
  luminaire_count: number
  compliant: boolean
}

export interface SolvePreviewEnvelope {
  tenant_id: string
  result: {
    design: {
      building: {
        project_name: string
        building_type: string
        total_floor_area_m2: number
        db_anchor?: { id: string; location_mm: { x_mm: number; y_mm: number } }
        sub_boards?: Array<{
          board_id: string
          floor: string
          parent_board_id: string
          location_mm?: { x_mm: number; y_mm: number }
          submain_length_m?: number
          is_three_phase?: boolean
          installation_method?: InstallationMethod
          conductor_material?: ConductorMaterial
          insulation_type?: InsulationType | null
        }>
        rooms: BuildingRoom[]
      }
      provenance: {
        input_sha256: string
      }
      eac_compliance: {
        recommended_supply_tier: string
        recommended_main_breaker_a?: number
        supply_phases?: 1 | 3
        supply_tier_utilization_pct?: number
        total_diversified_kva: number
        total_connected_kva: number
        bathroom_socket_exclusion_m?: number
      }
      phase_balance?: {
        imbalance_pct: number
        phase_currents_a: { L1: number; L2: number; L3: number }
      } | null
      circuits: CircuitResult[]
      sub_mains?: SolvedSubMainSummary[]
      review_flags: ReviewFlag[]
      boq?: {
        items: BoqItem[]
        subtotal_eur: number
        vat_rate: number
        vat_eur: number
        grand_total_eur: number
        pricing_mode?: 'itemized' | 'cyprus_per_point'
        is_tender_blank_rates?: boolean
        tender_blank_rates?: boolean
      } | null
      lightning_risk?: {
        lps_required: boolean
        recommended_lps_class: string
        risk_r1: number
        spd_requirement: string
      } | null
      din_rail_boards?: DinRailBoardSummary[]
      lumen_checks?: RoomLumenCheckModel[]
    }
    spatial: {
      total_conduit_m: number
      devices: PlacedDeviceModel[]
    }
  }
  floorplan_svg: string
  lighting_svg: string
  lighting_heatmap_svg: string
  heatmap_svg?: string
  power_svg: string
  elv_svg: string
  site_svg: string
  sld_svg: string
  riser_svg: string
  selectivity_svg: string
  boards_svg: string
  details_svg: string
  floors?: string[]
  floor_sheets?: Record<string, Record<string, string>>
  paired_lp_svg?: string
  roof_solar_svg?: string
  board_sld_svgs?: Record<string, string>
  preview_token?: string
  available_sheets?: string[]
  available_board_slds?: string[]
}

export type PlanSheet =
  | 'combined'
  | 'lighting'
  | 'heatmap'
  | 'power'
  | 'elv'
  | 'paired_lp'
  | 'roof_solar'

export type AnchorTarget = 'db' | 'meter' | 'earth' | 'telecom'

export type AnchorOverrides = Partial<Record<AnchorTarget, [number, number]>>

export interface CircuitOverrideDraft {
  board_id?: string
  custom_tag?: string
  description?: string
  connected_load_w?: number
  power_factor?: number
  phase?: 'L1' | 'L2' | 'L3' | '3P'
  grouping_count?: number
  breaker_in_a?: number
  breaker_curve?: 'B' | 'C' | 'D'
  cable_mm2?: number
  length_m?: number
  installation_method?: InstallationMethod
  insulation_type?: InsulationType
  conductor_material?: ConductorMaterial
  parallel_runs?: number
  motor_starting_mode?: MotorStartingMode
  harmonic_3rd_pct?: number
}

export type BoardIpRating = 'IP40' | 'IP41' | 'IP55' | 'IP65'
export type BoardMountingMode = 'flush' | 'surface' | 'floor_standing'
export type BoardSpdMode = 'auto' | 'type_1_2' | 'type_2' | 'none'

export interface BoardOverrideDraft {
  short_label?: string
  display_name?: string
  floor?: string
  parent_board_id?: string
  modules_per_row?: 12 | 18 | 24
  min_rows?: number
  ip_rating?: BoardIpRating
  mounting?: BoardMountingMode
  min_spare_pct?: number
  protection_mode?: 'rcbo' | 'rccb_mcb'
  main_isolator_a?: number
  spd_mode?: BoardSpdMode
  is_three_phase?: boolean
  submain_length_m?: number
  installation_method?: InstallationMethod
  conductor_material?: ConductorMaterial
  insulation_type?: InsulationType
  submain_breaker_in_a?: number
  submain_cable_mm2?: number
  circuit_order?: string[]
  location_mm?: [number, number]
}

export interface CustomSubBoardDraft {
  board_id: string
  floor: string
  parent_board_id: string
  submain_length_m: number
  is_three_phase: boolean
  installation_method: InstallationMethod
  conductor_material: ConductorMaterial
}

export interface CustomCircuitDraft {
  circuit_id: string
  board_id: string
  description: string
  category: string
  topology: 'radial' | 'ring_final'
  connected_load_w: number
  diversity_factor: number
  power_factor: number
  is_three_phase: boolean
  length_m: number
  installation_method: InstallationMethod
  insulation_type: InsulationType
  conductor_material: ConductorMaterial
  parallel_runs: number
  motor_starting_mode: MotorStartingMode
  harmonic_3rd_pct: number
  preferred_curve: 'B' | 'C' | 'D'
  rcd_protected: boolean
  rcd_idn_ma: number | null
}

export interface CustomDeviceDraft {
  device_id: string
  room_id: string
  floor?: string
  device_type: string
  x_mm: number
  y_mm: number
  mounting_height_mm?: number
  wall_angle_deg?: number
  circuit_id?: string
  label?: string
}

export interface CadOverridesState {
  circuitOverrides: Record<string, CircuitOverrideDraft>
  boardOverrides: Record<string, BoardOverrideDraft>
  customSubBoards: CustomSubBoardDraft[]
  deletedSubBoardIds: string[]
  customCircuits: CustomCircuitDraft[]
  deletedCircuitIds: string[]
  roomTypeOverrides: Record<string, RoomType>
  roomCeilingOverridesMm: Record<string, number>
  roomLabelOverrides: Record<string, string>
  anchorOverrides: AnchorOverrides
  customDevices: CustomDeviceDraft[]
  movedDevicesMm: Record<string, [number, number]>
  deletedDeviceIds: string[]
  deviceCircuitOverrides: Record<string, string>
  deviceRotationOverridesDeg: Record<string, number>
  deviceLabelOverrides: Record<string, string>
  switchGroupOverrides: Record<string, string>
  deviceLayerOverrides: Record<string, string>
}

export type CadSelection =
  | { kind: 'none' }
  | { kind: 'room'; roomId: string }
  | { kind: 'device'; deviceId: string }
  | { kind: 'circuit'; circuitId: string }
  | { kind: 'board'; boardId: string }

export type CadTool =
  | 'select'
  | 'pan'
  | 'place'
  | 'array'
  | 'move'
  | 'copy'
  | 'erase'
  | 'circuit_brush'
  | 'switch_link'
  | 'measure'

export type MeasureMode = 'distance' | 'polyline' | 'clearance'
export type ArrayMode = 'linear' | 'grid'
export type AlignMode = 'align_h' | 'align_v' | 'dist_h' | 'dist_v'

export interface DraftingAids {
  gridVisible: boolean
  snapEnabled: boolean
  gridStepMm: 50 | 100 | 250 | 500
  orthoEnabled: boolean
  osnapEnabled: boolean
  crosshairEnabled: boolean
}

export type CadLayerKey =
  | 'rooms'
  | 'walls'
  | 'openings'
  | 'furniture'
  | 'wet_zones'
  | 'heatmap'
  | 'conduits'
  | 'lighting'
  | 'power'
  | 'elv'
  | 'labels'
  | 'legend'

export type GranularCadLayerId =
  | 'arch_underlay'
  | 'rooms'
  | 'walls'
  | 'openings'
  | 'furniture'
  | 'labels_rooms'
  | 'e_lighting'
  | 'e_switches'
  | 'e_sockets'
  | 'e_hvac'
  | 'e_appliances'
  | 'e_boards'
  | 'e_elv'
  | 'e_cond_lighting'
  | 'e_cond_power'
  | 'e_cond_hvac_appl'
  | 'e_cond_elv'
  | 'labels_circuits'
  | 'wet_zones'
  | 'heatmap'
  | 'legend'

export type CadLayerGroup = 'arch' | 'devices' | 'wiring' | 'sheet' | 'custom'

export interface CadLayerRecord {
  id: string
  code: string
  labelEn: string
  labelEl: string
  descEn: string
  descEl: string
  group: CadLayerGroup
  legacyKey: CadLayerKey | 'arch_underlay'
  defaultColor: string
  color: string
  visible: boolean
  locked: boolean
  opacity: number
  printable: boolean
  isCustom: boolean
}

export interface CadLayerManagerState {
  activeLayerId: string
  layers: CadLayerRecord[]
  isolatedLayerId: string | null
  isolatedMode: 'fade' | 'hide'
  preIsolateSnapshot: Record<string, { visible: boolean; opacity: number }> | null
  archFaded: boolean
  applyToExports: boolean
}

export interface CadLayerStylePayload {
  visible: boolean
  locked: boolean
  opacity: number
  color?: string | null
  printable: boolean
}

export interface CustomCadLayerPayload {
  id: string
  name: string
  code: string
  color: string
  visible: boolean
  locked: boolean
  opacity: number
  printable: boolean
}

export interface CadLayerConfigPayload {
  active_layer_id?: string | null
  layers: Record<string, CadLayerStylePayload>
  custom_layers: CustomCadLayerPayload[]
  device_layer_overrides: Record<string, string>
  apply_to_exports: boolean
}

export type LeftRailTab = 'spec' | 'tree' | 'cad' | 'kb'

export type CadDrawerMode = 'none' | 'tree' | 'cad'

export type WorkbenchTabId =
  | 'setup'
  | 'supply'
  | 'systems'
  | 'drawings'
  | 'site'
  | 'circuits'
  | 'sld'
  | 'riser'
  | 'selectivity'
  | 'boards'
  | 'flags'
  | 'details'
  | 'boq'
  | 'eac_form'
  | 'export'
  | 'workspace'
  | 'knowledge'
  | 'guide'

export interface KnowledgeReferenceModel {
  ref_id: string
  title: string
  author_or_body: string
  edition: string
  category: string
  scope: string
  key_clauses: string[]
}

export interface KnowledgeSearchHitModel {
  entry_id: string
  domain: string
  title: string
  snippet: string
  ref_ids: string[]
}

export interface KnowledgeSearchResponse {
  query: string
  total: number
  hits: KnowledgeSearchHitModel[]
  references: Record<string, KnowledgeReferenceModel>
}

export interface KnowledgeRoomProvisionModel {
  target_lux: number
  u0_min: number
  ugr_max: number
  cri_min: number
  socket_res_min: number
  socket_res_max: number
  socket_comm_min: number
  socket_comm_max: number
  shaver_socket_required: boolean
  emergency_luminaire_mode: string
  exit_sign_commercial: boolean
  fire_detector_type: string
  pir_occupancy_commercial: boolean
  two_way_switch_preferred: boolean
  ref_ids: string[]
}

export interface KnowledgeRoomResponse {
  room_type: string
  provision: KnowledgeRoomProvisionModel
  references: KnowledgeReferenceModel[]
}

export interface KnowledgeReferencesResponse {
  version: string
  references: KnowledgeReferenceModel[]
}

export interface EngineeringFormState {
  eacProfile: 'cyprus_eac_17th_a3' | 'cyprus_eac_18th_a2'
  earthingSystem: 'TT' | 'TN-S' | 'TN-C-S'
  includeTtMainRcdS: boolean
  ttMainRcdMa: 100 | 300
  zeOhm: string
  ambientC: string
  reportLanguage: 'en' | 'el' | 'bilingual'
  paperSize: 'auto' | 'A3' | 'A2' | 'A1'
  drawingScale: 'auto' | '1:50' | '1:100' | '1:200'
  circuitTagStyle: 'cyprus_lsp' | 'sequential'
  cpcSizingMode: 'standard' | 'cyprus_reduced'
  conduitDraftingStyle: 'cyprus_clean' | 'homerun_arcs' | 'full_routed'
  pvKva: string
  supplyHeadroomPct: string
  containmentGroupingMode: 'auto' | 'separate_conduits' | 'perforated_tray' | 'enclosed_trunking'
  finalCircuitProtection: 'rcbo' | 'rccb_mcb'
  hvacMode: 'split_ac' | 'vrv' | 'heat_pump_ufh'
  heatingProvision: 'electric_heaters' | 'central_boiler' | 'none'
  vrvOutdoorKw: string
  evChargerKw: string
  batteryStorageKwh: string
  includeEpsBackup: boolean
  includePool: boolean
  includeKnx: boolean
  includeElectricShutters: boolean
  includeElv: boolean
  includeTvSatAntenna: boolean
  includeBathroomTowelRails: boolean
  includeSmokeDetectors: boolean
  includeKitchenFcus: boolean
  includeWaterPumps: boolean
  includeMicrowave: boolean
  includeWasteDisposal: boolean
  includeWaterSoftener: boolean
  includeDoorbell: boolean
  includeRoofGardenDb: boolean
  includeGateMotor: boolean
  includeSiteWorks: boolean
  includeExteriorPowerLighting: boolean
  includeEvParkingProvision: boolean
  includeStaircaseTimer: boolean
  apartmentCount: string
  apartmentSupplyTier: '1x40A' | '3x30A' | '3x40A'
  includeWallSconces: boolean
  buildingHeightM: string
  plotWidthM: string
  plotLengthM: string
  boqPricingMode: 'itemized' | 'cyprus_per_point'
  tenderBlankRates: boolean
  vatRate: number
  firmName: string
  engineerName: string
  etekRegNo: string
  eacDistrict: string
  eacMunicipality: string
  eacPermitNo: string
  eacOwnerName: string
  eacPremisesNo: string
  eacSupplyConn: 'underground' | 'overhead'
  measMainBond: string
  measRcd5x: string
}

export interface AuthUser {
  user_id: string
  email: string
  display_name: string
  role: string
  tenant_id: string
}

export interface AuthSession {
  token: string | null
  apiKey: string
  tenantId: string
  user: AuthUser | null
}

export interface AgentProgressEvent {
  stage: string
  message: string
  progress_pct: number
  floor?: string
  round?: number
}

export interface FloorOverlayArtifact {
  floor: string
  page_index: number
  original_data_url: string
  overlay_data_url: string
  clean_cad_data_url: string
  room_count: number
  area_m2: number
  wall_alignment_pct: number
  scale_residual_pct: number
  low_confidence_rooms: string[]
  critic_defects: string[]
}

export interface AgentTokenUsageRecord {
  stage: string
  model: string
  input_tokens: number
  output_tokens: number
  est_usd: number
}

export interface AgentIngestProvenance {
  provider: string
  models_used: string[]
  escalated: boolean
  critic_rounds_run: number
  mean_wall_alignment_pct: number
  total_input_tokens: number
  total_output_tokens: number
  est_cost_usd: number
  elapsed_ms: number
  usage: AgentTokenUsageRecord[]
  rejected_views: string[]
}

export interface AgentSemanticRoomSpec {
  id: string
  raw_label: string
  room_type: RoomType
  poly: Array<[number, number]>
  is_open_plan_zone?: boolean
  is_outdoor?: boolean
  confidence: 'high' | 'medium' | 'low'
}

export interface AgentSemanticFloorSpec {
  floor: string
  page_index: number
  crop_norm: [number, number, number, number]
  rooms: AgentSemanticRoomSpec[]
  [key: string]: unknown
}

export interface AgentSemanticBuildingSpec {
  project_name: string
  building_type: string
  floors: AgentSemanticFloorSpec[]
}

export interface AgentCriticPatchOp {
  op:
    | 'update_room_poly'
    | 'add_room'
    | 'delete_room'
    | 'reclassify_room'
    | 'add_fixture'
    | 'add_door'
    | 'add_window'
    | 'scale_multiplier'
  floor: string
  room_id?: string
  room_type?: RoomType
  raw_label?: string
  poly?: Array<[number, number]>
  factor?: number
}

export interface AgentIngestResult {
  building: Record<string, unknown> & {
    project_name?: string
    total_floor_area_m2?: number
    rooms?: Array<{ id: string; raw_label: string; normalized_type: RoomType; floor: string; area_m2: number }>
  }
  semantic_spec: AgentSemanticBuildingSpec
  flags: Array<{
    code: string
    severity: string
    category: string
    message: string
  }>
  overlays: FloorOverlayArtifact[]
  recreated_dxf_text: string
  recreated_dxf_filename: string
  needs_review: boolean
  provenance: AgentIngestProvenance
}

declare global {
  interface Window {
    __CYELEC_CONFIG__?: CyElecBootstrapConfig
  }
}
