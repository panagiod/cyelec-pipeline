import type { AnchorTarget, CadTool } from '../types/cyelec'

/**
 * Authoritative Cyprus ETEK / ΑΗΚ (EAC) Greek engineering label mappers.
 * Keeps every component (PropertyInspector, ModelTreePanel, ResultsWorkspace,
 * BlueprintReviewModal, App) 100% consistent with native Cyprus electrical
 * engineering terminology and zero untranslated English leaks on `/el`.
 */

const ROOM_TYPE_EL: Record<string, string> = {
  living_room: 'Σαλόνι',
  kitchen: 'Κουζίνα',
  kitchen_living: 'Σαλονοκουζίνα',
  master_bedroom: 'Κύριο Υπνοδωμάτιο',
  bedroom: 'Υπνοδωμάτιο',
  bathroom: 'Μπάνιο',
  ensuite: 'Ιδιωτικό Μπάνιο',
  wc: 'WC / Τουαλέτα',
  corridor: 'Διάδρομος',
  utility: 'Πλυσταριό',
  veranda: 'Βεράντα',
  storage: 'Αποθήκη',
  open_office: 'Χώρος Γραφείων',
  meeting_room: 'Αίθουσα Συσκέψεων',
  server_room: 'Χώρος Διακομιστών',
  retail_floor: 'Χώρος Καταστήματος',
  warehouse: 'Αποθήκη Εμπορευμάτων',
  plant_room: 'Μηχανοστάσιο',
  stairwell: 'Κλιμακοστάσιο',
  lift_shaft: 'Φρέαρ Ανελκυστήρα',
  common_lobby: 'Κοινόχρηστη Είσοδος / Λόμπι',
  parking_pilotis: 'Πυλωτή / Καλυμμένο Πάρκινγκ',
  underground_garage: 'Υπόγειο Γκαράζ / Πάρκινγκ',
  meter_room: 'Χώρος Μετρητών ΑΗΚ',
}

const DEVICE_TYPE_EL: Record<string, string> = {
  luminaire: 'Φωτιστικό LED',
  pendant_light: 'Κρεμαστό Φωτιστικό',
  wall_sconce: 'Φωτιστικό Τοίχου (Απλίκα)',
  linear_cove: 'Γραμμικός Κρυφός Φωτισμός LED',
  mirror_light: 'Φωτιστικό Καθρέφτη IP44',
  outdoor_pir_light: 'Εξωτερικός Προβολέας PIR IP65',
  exterior_facade_light: 'Εξωτερικό Φωτιστικό Όψης IP65',
  garden_bollard: 'Φωτιστικό Κήπου IP65',
  emergency_luminaire: 'Φωτιστικό Ασφαλείας EM',
  exit_sign: 'Πινακίδα Εξόδου EXIT',
  pir_occupancy_sensor: 'Αισθητήρας Παρουσίας PIR',
  switch: 'Διακόπτης Φωτισμού',
  dimmer_switch: 'Ρυθμιστής Έντασης (Dimmer)',
  staircase_pushbutton: 'Μπουτόν Χρονοδιακόπτη Κλιμακοστασίου (PB-T)',
  doorbell_pushbutton: 'Μπουτόν Κουδουνιού Εισόδου (B)',
  fan_isolator_3p: 'Απομονωτής Εξαεριστήρα 3P',
  exhaust_fan: 'Εξαεριστήρας Λουτρού IP44',
  socket_twin: 'Διπλός Ρευματοδότης 13A',
  exterior_socket_ip65: 'Εξωτερικός Ρευματοδότης IP65 13A',
  shaver_socket: 'Ρευματοδότης Ξυριστικής SHV',
  kitchen_fcu: 'Ασφαλειοδιακόπτης SFCU 13A',
  cooker_control_unit: 'Διακόπτης Κουζίνας 45A (CCU)',
  cooker_outlet: 'Έξοδος Ηλεκτρικής Κουζίνας',
  oven_outlet: 'Έξοδος Φούρνου',
  appliance_outlet: 'Παροχή Σταθερής Συσκευής',
  water_heater_dp_switch: 'Διακόπτης Θερμοσίφωνα 20A',
  water_heater_isolator: 'Έξοδος Θερμοσίφωνα',
  heater_dp_switch: 'Διακόπτης Θέρμανσης 20A (HTR)',
  towel_rail_fcu: 'Πετσετοκρεμάστρα Λουτρού SFCU',
  boiler_isolator: 'Απομονωτής Λέβητα 20A',
  room_thermostat: 'Θερμοστάτης Χώρου',
  split_ac: 'Απομονωτής Κλιματιστικού 20A',
  vrv_outdoor: 'Εξωτερική Μονάδα VRV',
  vrv_indoor_isolator: 'Απομονωτής Εσωτ. Μονάδας VRV (FCU)',
  heat_pump_outdoor: 'Αντλία Θερμότητας (Εξωτ.)',
  heat_pump_hydrobox: 'Εσωτερική Μονάδα Αντλίας Θερμότητας (Hydrobox)',
  ufh_manifold: 'Συλλέκτης Ενδοδαπέδιας Θέρμανσης (UFH)',
  shutter_switch: 'Διακόπτης Ηλεκτρικού Ρολού',
  water_booster_pump: 'Πιεστικό Νερού / Κυκλοφορητής',
  gate_motor: 'Μοτέρ Αυλόπορτας / Μπάρας',
  lift_isolator_3p: 'Απομονωτής Ανελκυστήρα 3P (Q-LIFT)',
  co_jet_fan: 'Ανεμιστήρας Εξαερισμού CO Jet-Fan',
  pool_sub_db: 'Υποπίνακας Πισίνας IP65',
  ev_sub_db: 'Υποπίνακας Φόρτισης EV Στάθμευσης (DB-EV)',
  ev_wallbox: 'Φορτιστής EV',
  telecom_cabinet: 'Ερμάριο Τηλεπικοινωνιών 9U',
  tv_antenna_riser: 'Άνοδος Κεραίας TV/SAT Δώματος',
  data_rj45: 'Διπλή Έξοδος Δικτύου Cat6',
  tv_outlet: 'Έξοδος TV / Δορυφορικής',
  wifi_ap: 'Σημείο Wi-Fi 6 AP Οροφής',
  intercom_outdoor: 'Θυροτηλεόραση (Εξωτ. Μονάδα)',
  intercom_indoor: 'Οθόνη Θυροτηλεόρασης',
  alarm_panel: 'Πίνακας Συναγερμού',
  alarm_keypad: 'Πληκτρολόγιο Συναγερμού',
  alarm_pir: 'Αισθητήρας Συναγερμού PIR',
  alarm_siren: 'Σειρήνα Συναγερμού',
  cctv_camera: 'Κάμερα CCTV IP67 PoE',
  smoke_detector: 'Ανιχνευτής Καπνού',
  heat_detector: 'Ανιχνευτής Θερμότητας',
  fire_alarm_panel: 'Πίνακας Πυρανίχνευσης FACP',
  fire_call_point: 'Κομβίο Πυρκαγιάς MCP',
  fire_sounder: 'Σειρήνα / Φάρος Πυρκαγιάς',
  knx_keypad: 'Πληκτρολόγιο KNX',
  db_panel: 'Πίνακας Διανομής',
  eac_meter_cabinet: 'Ερμάριο Μετρητή ΑΗΚ',
  earth_pit: 'Φρεάτιο Γείωσης EP',
}

const BENCHMARK_NAME_EL: Array<[RegExp, string]> = [
  [/Cyprus 3-Bedroom Apartment/i, 'Διαμέρισμα 3 Υπνοδωματίων Κύπρου (120 m²)'],
  [/Detached.*Villa.*PV.*EV|3-Bed Detached Villa.*216/i, 'Μονοκατοικία + 7.5 kVA Φ/Β + 7.4 kW EV (216 m²)'],
  [/2-Storey.*Villa|Two-Storey.*Villa/i, 'Διώροφη Κατοικία 228 m² (MDB → DB-GF & DB-1F)'],
  [/Multi-Unit Apartment Block|Apartment Block/i, 'Πολυκατοικία Κύπρου 336 m² (Πυλωτή, Κοινόχρηστα & Τυπικό 1ου)'],
  [/Commercial Office/i, 'Εμπορικό Γραφείο 450 m² (Μετρητές CT & Υποσταθμός)'],
]

const FLAG_CATEGORY_EL: Record<string, string> = {
  bs7671: 'BS 7671',
  eac: 'ΑΗΚ Κύπρου',
  geometry: 'Γεωμετρία',
  governance: 'Έγκριση ΕΤΕΚ',
  photometrics: 'Φωτοτεχνία',
  ingest: 'Εισαγωγή CAD',
  selectivity: 'Επιλεκτικότητα',
  boq: 'Προμέτρηση',
}

const LAYER_ROLE_EL: Record<string, string> = {
  auto: 'Αυτόματο',
  rooms: 'Χώροι',
  walls: 'Τοίχοι',
  doors: 'Θύρες',
  windows: 'Παράθυρα',
  fixtures: 'Είδη Υγιεινής',
  text: 'Κείμενα',
  db: 'Πίνακας DB',
}

export function formatRoomType(roomType: string, isEl: boolean): string {
  if (isEl) return ROOM_TYPE_EL[roomType] ?? roomType.replace(/_/g, ' ')
  return roomType.replace(/_/g, ' ')
}

export function formatDeviceType(deviceType: string, isEl: boolean): string {
  if (isEl) return DEVICE_TYPE_EL[deviceType] ?? deviceType.replace(/_/g, ' ')
  return deviceType.replace(/_/g, ' ')
}

export function formatBoqUnit(unit: string, isEl: boolean): string {
  if (!isEl) return unit
  const u = unit.trim().toLowerCase()
  if (u === 'no.' || u === 'no' || u === 'pcs') return 'τεμ.'
  if (u === 'pt') return 'σημ.'
  if (u === 'm') return 'μ.'
  if (u === 'm²' || u === 'm2') return 'τ.μ.'
  if (u === 'set') return 'σετ'
  if (u === 'item' || u === 'lot') return "κατ' αποκοπή"
  return unit
}

export function formatSeverity(severity: string, isEl: boolean): string {
  const s = severity.toLowerCase()
  if (!isEl) return s.toUpperCase()
  if (s === 'blocker') return 'ΚΡΙΣΙΜΟ'
  if (s === 'warning') return 'ΠΡΟΕΙΔΟΠΟΙΗΣΗ'
  return 'ΠΛΗΡΟΦΟΡΙΑ'
}

export function formatSeverityShort(severity: string, isEl: boolean): string {
  const s = severity.toLowerCase()
  if (!isEl) {
    if (s === 'blocker') return 'B'
    if (s === 'warning') return 'W'
    return 'I'
  }
  if (s === 'blocker') return 'Κρ.'
  if (s === 'warning') return 'Πρ.'
  return 'Πλ.'
}

export function formatCadTool(tool: CadTool, isEl: boolean): string {
  switch (tool) {
    case 'select':
      return isEl ? 'ΕΠΙΛΟΓΗ' : 'SELECT'
    case 'pan':
      return isEl ? 'ΜΕΤΑΤΟΠΙΣΗ' : 'PAN'
    case 'place':
      return isEl ? 'ΠΡΟΣΘΗΚΗ' : 'PLACE'
    case 'array':
      return isEl ? 'ΣΕΙΡΑ / ΠΛΕΓΜΑ' : 'ARRAY'
    case 'move':
      return isEl ? 'ΜΕΤΑΚΙΝΗΣΗ' : 'MOVE'
    case 'copy':
      return isEl ? 'ΑΝΤΙΓΡΑΦΗ' : 'COPY'
    case 'erase':
      return isEl ? 'ΔΙΑΓΡΑΦΗ' : 'ERASE'
    case 'circuit_brush':
      return isEl ? 'ΕΚΧΩΡΗΣΗ ΚΥΚΛ.' : 'CIRCUIT'
    case 'switch_link':
      return isEl ? 'ΟΜΑΔΑ ΔΙΑΚ.' : 'SWITCH'
    case 'measure':
      return isEl ? 'ΜΕΤΡΗΣΗ' : 'MEASURE'
  }
}

export function formatAnchorShort(target: AnchorTarget, isEl: boolean): string {
  if (!isEl) {
    return target === 'db'
      ? 'DB1'
      : target === 'meter'
        ? 'EAC Meter'
        : target === 'earth'
          ? 'Earth Pit'
          : 'Telecom ONT'
  }
  return target === 'db'
    ? 'Κύριος Πίνακας DB1'
    : target === 'meter'
      ? 'Ερμάριο Μετρητή ΑΗΚ'
      : target === 'earth'
        ? 'Φρεάτιο Γείωσης'
        : 'Ερμάριο Οπτικής Ίνας ONT'
}

export function formatLayerRole(role: string, isEl: boolean): string {
  if (!isEl) return role
  return LAYER_ROLE_EL[role] ?? role
}

export function formatProjectTitle(rawName: string, isEl: boolean): string {
  if (!isEl) return rawName
  for (const [pat, elTitle] of BENCHMARK_NAME_EL) {
    if (pat.test(rawName)) return elTitle
  }
  return rawName
}

export function formatFlagCategory(category: string, isEl: boolean): string {
  if (!isEl) return category
  return FLAG_CATEGORY_EL[category.toLowerCase()] ?? category
}

export function formatFloorName(floorCode: string, isEl: boolean): string {
  const code = (floorCode || 'GF').trim().toUpperCase()
  if (!isEl) return code
  if (code === 'GF' || code === 'G' || code === '0F') return `Ισόγειο (${code})`
  if (code === 'M' || code === 'MZ') return `Μεσοπάτωμα (${code})`
  if (code === 'RF' || code === 'ROOF') return `Δώμα (${code})`
  const bm = /^B(\d*)$/.exec(code)
  if (bm) return bm[1] ? `Υπόγειο ${bm[1]} (${code})` : `Υπόγειο (${code})`
  const fm = /^(\d+)F$/.exec(code)
  if (fm) return `${fm[1]}ος Όροφος (${code})`
  return code
}

export function formatReviewFlagMessage(code: string, message: string, isEl: boolean): string {
  if (!isEl) return message
  switch (code) {
    case 'CONDUIT_CORRIDOR_GROUPING_CHECK': {
      const m = /Peak (\d+) circuits/.exec(message)
      const n = m ? m[1] : ''
      return (
        `Μέγιστο ${n ? `${n} κυκλώματα` : 'αρκετά κυκλώματα'} διέρχονται από κοινή όδευση διαδρόμου/πίνακα. ` +
        'Ξεχωριστές εντοιχισμένες σωλήνες PVC σε απόσταση ≥ 2×D διατηρούν Cg=1.00· αν οδεύουν σε διάτρητη σχάρα (Πίν. 4C1 Περίπτ. 4, Cg≈0.72) ' +
        'ή κλειστό κανάλι (Περίπτ. 1, Cg≈0.57), επιλέξτε την αντίστοιχη «Κύρια Όδευση & Ομαδοποίηση Cg».'
      )
    }
    case 'CORRIDOR_CG_GROUPING_APPLIED': {
      const mCg = /Cg=([\d.]+)/.exec(message)
      const mCnt = /to (\d+) co-routed/.exec(message)
      const cg = mCg ? mCg[1] : ''
      const cnt = mCnt ? mCnt[1] : ''
      if (message.includes('Perforated cable tray')) {
        return (
          `Ενεργή λειτουργία Διάτρητης Σχάρας (BS 7671 Πίν. 4C1 Περίπτ. 4, Μέθοδος E): ` +
          `εφαρμόστηκε συντελεστής Cg=${cg || '0.72'} σε ${cnt || ''} ομαδοποιημένα κυκλώματα.`
        )
      }
      return (
        `Ενεργή λειτουργία Κλειστού Καναλιού (BS 7671 Πίν. 4C1 Περίπτ. 1, Μέθοδος B): ` +
        `εφαρμόστηκε συντελεστής Cg=${cg || '0.57'} σε ${cnt || ''} ομαδοποιημένα κυκλώματα.`
      )
    }
    case 'CONDUIT_TRUNK_GROUPING_ADVISORY': {
      const m = /Up to (\d+) circuits share (\d+)/.exec(message)
      if (m) {
        return `Έως ${m[1]} κυκλώματα μοιράζονται ${m[2]} τμήματα κύριας όδευσης διαδρόμου/πίνακα. Διατηρήστε απόσταση σωλήνων ≥ 2×D στην τοιχοποιία ή εφαρμόστε συντελεστή ομαδοποίησης Cg.`
      }
      return 'Κύκλωματα μοιράζονται κύρια όδευση διαδρόμου/πίνακα — ελέγξτε την απόσταση σωλήνων (≥ 2×D) ή εφαρμόστε Cg.'
    }
    case 'ETEK_SIGN_OFF_REQUIRED':
      return 'Η αυτοματοποιημένη μελέτη απαιτεί έλεγχο, επαλήθευση επί τόπου και υπογραφή/σφραγίδα αδειούχου Ηλεκτρολόγου Μηχανικού ΕΤΕΚ πριν την υποβολή στην ΑΗΚ.'
    case 'EAC_METER_AND_EARTH_PIT_SITE_VERIFY':
      return 'Το ερμάριο μετρητή ΑΗΚ (EAC-MC) και το φρεάτιο γείωσης TT (EP) τοποθετήθηκαν ενδεικτικά στον πλησιέστερο εξωτερικό τοίχο· επιβεβαιώστε την ακριβή θέση στο κτηματολογικό σχέδιο.'
    case 'EAC_PROFILE_ACTIVE': {
      const excl = /exclusion ([0-9.]+ m)/.exec(message)?.[1] ?? '3.0 m'
      const tier = /supply ([^,)]+(?:\([^)]+\))?)/.exec(message)?.[1] ?? ''
      const util = /utilization ([0-9.]+%)/.exec(message)?.[1] ?? ''
      const is18 = message.includes('18th')
      const prof = is18 ? 'BS 7671 18η Έκδ. A2' : 'BS 7671 17η Έκδ. (Κ.Δ.Π. 168/2017)'
      return `Ενεργό προφίλ ΑΗΚ: ${prof} (ζώνη αποκλεισμού λουτρού ${excl}${tier ? ` · προτεινόμενη παροχή ${tier}` : ''}${util ? `, αξιοποίηση ${util}` : ''}).`
    }
    case 'EAC_SUPPLY_LOW_HEADROOM': {
      const pct = /utilizes ([0-9.]+%)/.exec(message)?.[1] ?? ''
      const nextTier = /upgrading to ([^\s]+ \([^)]+\))/.exec(message)?.[1] ?? ''
      return `Το ταυτόχρονο φορτίο αξιοποιεί το ${pct} της επιλεγμένης παροχής ΑΗΚ. Συνιστάται αναβάθμιση σε ${nextTier || 'επόμενη βαθμίδα ΑΗΚ'} για μελλοντική επέκταση (EV / Φ/Β / HVAC).`
    }
    case 'EAC_SUPPLY_MODERATE_HEADROOM': {
      const pct = /at ([0-9.]+%) utilization/.exec(message)?.[1] ?? ''
      const nextTier = /Next EAC tier is ([^.]+)/.exec(message)?.[1] ?? ''
      return `Η παροχή ΑΗΚ βρίσκεται στο ${pct} αξιοποίησης. Επόμενη διαθέσιμη βαθμίδα ΑΗΚ: ${nextTier || 'ανώτερη βαθμίδα'}.`
    }
    case 'SEASONAL_HVAC_NON_COINCIDENCE': {
      const cool = /cooling \(([0-9.]+ kVA)\)/.exec(message)?.[1]
      const heat = /heating \(([0-9.]+ kVA)\)/.exec(message)?.[1]
      return `Η θερινή ψύξη${cool ? ` (${cool})` : ''} και η χειμερινή θέρμανση${heat ? ` (${heat})` : ''} δεν συμπίπτουν εποχικά· η μέγιστη ζήτηση υπολογίστηκε με το δυσμενέστερο φορτίο.`
    }
    case 'SUBMAIN_TT_SELECTIVE_RCD':
      return 'Η υποπαροχή TT προστατεύεται από επιλεκτικό ΔΔΕ 100 mA Τύπου S (χρονοκαθυστέρησης) για πλήρη κάθετη επιλεκτικότητα με τους κατάντη RCBO 30 mA.'
    case 'BS7671_IPF_10KA_SWITCHGEAR_REQUIRED':
      return 'Το προσδοκώμενο ρεύμα βραχυκυκλώματος υπερβαίνει τα 6 kA: απαιτούνται αυτόματοι διακόπτες MCB/RCBO ικανότητας διακοπής τουλάχιστον 10 kA σε όλους τους πίνακες.'
    case 'BS7671_IPF_EXCEEDS_10KA':
      return 'Το προσδοκώμενο ρεύμα βραχυκυκλώματος υπερβαίνει τα 10 kA: απαιτείται επαλήθευση βιομηχανικού υλικού (MCCB / 15–25 kA) και μελέτη επιλεκτικότητας.'
    case 'EAC_CT_METERING_REQUIRED':
      return 'Το ρεύμα φάσης υπερβαίνει τα 100 A: απαιτείται θάλαμος / ερμάριο μετρητών ΑΗΚ με μετασχηματιστές έντασης (CT).'
    case 'EAC_SUBSTATION_CONSULTATION_BLOCKER':
      return 'Η ταυτόχρονη ισχύς ≥ 150 kVA απαιτεί υποχρεωτική διαβούλευση με την ΑΗΚ για πρόνοια ιδιόκτητου υποσταθμού ΜΤ/ΧΤ.'
    case 'EAC_SUBSTATION_WARNING':
      return 'Η ταυτόχρονη ισχύς ≥ 100 kVA προσεγγίζει το όριο υποσταθμού ΑΗΚ — συνιστάται έγκαιρη επιβεβαίωση με την ΑΗΚ.'
    case 'EAC_PV_THREE_PHASE_MANDATORY':
      return 'Φωτοβολταϊκό σύστημα > 4.16 kVA απαιτεί υποχρεωτικά τριφασική παροχή ΑΗΚ.'
    case 'EAC_TNS_PRIVATE_SUBSTATION_ONLY':
      return 'Το σύστημα γείωσης TN-S στην Κύπρο επιτρέπεται μόνο σε ιδιόκτητο υποσταθμό ΜΤ/ΧΤ. Για κοινή παροχή ΧΤ ΑΗΚ χρησιμοποιήστε TT.'
    case 'BS7671_SECTION_702_SWIMMING_POOL':
      return 'Ενεργοποιήθηκε υποπίνακας πισίνας DB-POOL IP65 με προστασία 30 mA RCBO και φωτισμό SELV 12 V (BS 7671 Τμήμα 702).'
    case 'STAIRWELL_SHARED_CROSS_FLOOR_CIRCUIT':
      return 'Το πολυώροφο κλιμακοστάσιο εξυπηρετείται από ενιαίο κύκλωμα φωτισμού με διακόπτες δύο κατευθύνσεων (2-Way) / ενδιάμεσο (Intermediate) σε όλους τους ορόφους.'
    case 'CIRCUIT_AUTO_SPLIT_FOR_PRACTICABILITY':
      return 'Εκτεταμένο κύκλωμα φωτισμού διαχωρίστηκε αυτόματα σε 2 συμπαγή κυκλώματα για συμμόρφωση με την πτώση τάσης και πρακτική εγκατάσταση.'
    case 'PHOTOMETRIC_UNIFORMITY_FILL_ADDED':
      return 'Προστέθηκαν συμπληρωματικά φωτιστικά οροφής για επίτευξη της απαιτούμενης φωτομετρικής ομοιομορφίας U0 κατά BS EN 12464-1.'
    case 'PHOTOMETRIC_UNIFORMITY_LOW':
      return 'Η φωτομετρική ομοιομορφία U0 στο επίπεδο εργασίας είναι κάτω από τον στόχο EN 12464-1 — εξετάστε ευρύτερη δέσμη ή επιπλέον φωτιστικά.'
    case 'PHOTOMETRIC_LUX_BELOW_TARGET':
      return 'Η μέση φωτεινότητα (Lux) του χώρου υπολείπεται του στόχου BS EN 12464-1 — εξετάστε αύξηση ισχύος ή αριθμού φωτιστικών.'
    case 'EAC_2026_BESS_STORAGE_ENGINEERED':
      return 'Υπολογίστηκε σύστημα αποθήκευσης ενέργειας (BESS) με προστασία DC και συμμόρφωση ΑΗΚ 2026 Παράρτημα 2.'
    case 'EAC_MULTI_UNIT_CENTRAL_METER_BANK':
      return 'Απαιτείται κεντρικός πίνακας μετρητών ΑΗΚ σε προσβάσιμο ισόγειο χώρο (μετρητές διαμερισμάτων + κοινόχρηστος M-COM προς DB-COM).'
    case 'EAC_METER_ROOM_DRY_SEPARATION':
      return 'Ο χώρος μετρητών ΑΗΚ πρέπει να είναι ξηρός, αεριζόμενος και απομονωμένος από σωληνώσεις ύδρευσης και αντλιοστάσια.'
    case 'EN81_20_LIFT_INDEPENDENT_CIRCUITS':
      return 'Η εγκατάσταση ανελκυστήρα περιλαμβάνει 3 ανεξάρτητα κυκλώματα EN 81-20 (κινητήρας 3Φ Τύπου D με ασφαλιζόμενο απομονωτή Q-LIFT, φωτισμός φρεατίου/πυθμένα & φωτισμός/συναγερμός θαλάμου).'
    case 'EPBD_EV_PARKING_AND_EN12464_2':
      return 'Ενεργοποιήθηκε υποδομή φόρτισης EV στάθμευσης (DB-EV με Δυναμική Διαχείριση DLM, ΕΕ EPBD) και εξωτερικός φωτισμός κατά EN 12464-2.'
    default:
      return message
  }
}

const HAS_GREEK_RE = /[\u0370-\u03ff\u1f00-\u1fff]/

export function formatRoomLabel(
  rawLabel: string,
  isEl: boolean,
  isCustom = false,
): string {
  if (isCustom || !isEl || !rawLabel) return rawLabel
  if (rawLabel.includes(' / ') && HAS_GREEK_RE.test(rawLabel)) {
    const greekParts = rawLabel
      .split(' / ')
      .map((p) => p.trim())
      .filter((p) => HAS_GREEK_RE.test(p))
    if (greekParts.length > 0) return greekParts.join(' / ')
  }
  return rawLabel
}

function stripBilingualEnglish(text: string): string {
  if (!text.includes(' / ') || !HAS_GREEK_RE.test(text)) return text
  const parenMatch = /^([^(]*)\(([^)]+)\)(.*)$/.exec(text)
  const innerParen = parenMatch?.[2]
  if (parenMatch && innerParen && innerParen.includes(' / ') && HAS_GREEK_RE.test(innerParen)) {
    const g = innerParen
      .split(' / ')
      .map((p) => p.trim())
      .filter((p) => HAS_GREEK_RE.test(p))
    if (g.length > 0) return `${parenMatch[1] ?? ''}(${g.join(' / ')})${parenMatch[3] ?? ''}`
  }
  for (const dash of [' — ', ' - ']) {
    const idx = text.indexOf(dash)
    if (idx !== -1) {
      const tail = text.slice(idx + dash.length)
      if (tail.includes(' / ') && HAS_GREEK_RE.test(tail)) {
        const g = tail
          .split(' / ')
          .map((p) => p.trim())
          .filter((p) => HAS_GREEK_RE.test(p))
        if (g.length > 0) return `${text.slice(0, idx)}${dash}${g.join(' / ')}`
      }
    }
  }
  const g = text
    .split(' / ')
    .map((p) => p.trim())
    .filter((p) => HAS_GREEK_RE.test(p))
  return g.length > 0 ? g.join(' / ') : text
}

const FLOOR_PREFIX_EL: Array<[string, string]> = [
  ['[GF] ', '[ΙΣ.] '],
  ['[1F] ', '[1ος] '],
  ['[2F] ', '[2ος] '],
  ['[3F] ', '[3ος] '],
  ['[4F] ', '[4ος] '],
  ['[B1] ', '[ΥΠ.] '],
  ['[B2] ', '[ΥΠ.2] '],
  ['[RF] ', '[ΔΩΜΑ] '],
]

const CIRCUIT_DESC_EL: Array<[string, string]> = [
  ['Lighting - Day / Living Zone', 'Φωτισμός — Ζώνη Ημέρας / Σαλονιού'],
  ['Lighting - Night / Sleeping Zone', 'Φωτισμός — Ζώνη Ύπνου'],
  ['Lighting - General / Task Zone', 'Φωτισμός — Γενικός / Εργασίας'],
  ['Lighting - Circulation / Perimeter Zone', 'Φωτισμός — Κυκλοφορίας / Περιμέτρου'],
  ['Socket Ring Final - Kitchen & Utility', 'Δακτύλιος Ρευματοδοτών — Κουζίνα & Πλυσταριό'],
  ['Socket Ring Final - General', 'Δακτύλιος Ρευματοδοτών — Γενικός'],
  ['Socket Radial - Kitchen & Utility', 'Ακτινικό Ρευματοδοτών — Κουζίνα & Πλυσταριό'],
  ['Socket Radial - General', 'Ακτινικό Ρευματοδοτών — Γενικό'],
  ['Outdoor / Veranda IP65 Socket Radial', 'Εξωτερικοί Ρευματοδότες Βεράντας IP65'],
  ['Motorized Window Shutters / Blinds', 'Ηλεκτρικά Ρολά / Περσίδες'],
  ['Space Heating Provision — 20A DP Heater Switches', 'Πρόνοια Θέρμανσης — Διακόπτες 20A DP'],
  ['Bathroom Heated Towel Rails (13A SFCU, Outside Zone 2)', 'Πετσετοκρεμάστρες Λουτρού (SFCU 13A)'],
  [
    'Interlinked Smoke & Kitchen Heat Detectors (BS 5839-6 Grade D1)',
    'Ανιχνευτές Καπνού & Θερμότητας (BS 5839-6)',
  ],
  [
    'ELV Telecom Rack, PoE Switch, Intercom, Alarm & CCTV Spur',
    'Ερμάριο Τηλεπικοινωνιών, PoE, Θυροτηλεόραση & CCTV',
  ],
  ['Water Pressure Booster & Hot-Water Recirculation Pumps', 'Πιεστικό Νερού & Κυκλοφορητής Ζεστού Νερού'],
  ['Sliding Yard Gate / Garage Door Motor & Photocells', 'Μοτέρ Αυλόπορτας / Γκαραζόπορτας & Φωτοκύτταρα'],
  [
    'External Garden, Facade & Perimeter Lighting (Photocell / Astro Timer)',
    'Εξωτερικός Φωτισμός Κήπου, Όψης & Περιμέτρου (Φωτοκύτταρο / Αστρον.)',
  ],
  [
    'External Facade, Entrance & Perimeter Lighting (Photocell / Astro Timer, BS 7671 Sec. 714)',
    'Εξωτερικός Φωτισμός Όψης, Εισόδου & Περιμέτρου (Τμ. 714)',
  ],
  [
    'External Weatherproof IP65 Power Sockets (Dedicated 30 mA RCBO, BS 7671 Reg. 411.3.3)',
    'Εξωτερικοί Στεγανοί Ρευματοδότες IP65 (Ανεξ. 30 mA RCBO)',
  ],
  ['External Garden & Perimeter Lighting (Photocell / Astro Timer)', 'Εξωτερικός Φωτισμός Κήπου & Περιμέτρου'],
  [
    'Vehicular Parking Barrier / Garage Roller-Shutter Motor & Beacon (IP65)',
    'Μπάρα / Ρολό Εισόδου Στάθμευσης & Φάρος Ασφαλείας (IP65)',
  ],
  [
    'Underground Garage CO/NO2 Detection & Jet-Fan Smoke Extraction Feeder',
    'Εξαερισμός Υπόγειου Γκαράζ — Ανίχνευση CO/NO2 & Jet-Fan',
  ],
  [
    'Underground Garage Stormwater / Sewage Sump Pump Set (Duty/Standby)',
    'Αντλιοστάσιο Ομβρίων / Αποστράγγισης Υπόγειου Γκαράζ',
  ],
  ['Communal Duty/Standby Cold-Water Booster Pump Set', 'Κοινόχρηστο Πιεστικό Συγκρότημα Νερού (Duty/Standby)'],
  ['Domestic Water Booster & Plant Circulation Pump Set', 'Πιεστικό Νερού & Κυκλοφορητής Μηχανοστασίου'],
  [
    'Fire-Fighting Booster & Jockey Pump Feeder (FP200 Fire-Rated, ',
    'Πυροσβεστικό Συγκρότημα & Jockey (Πυράντοχο FP200, ',
  ],
  ['EV-Ready Parking Sub-DB Feeder (DB-EV, ', 'Υποπαροχή Πίνακα Φόρτισης EV Στάθμευσης (DB-EV, '],
  ['Bays Dynamic Load Managed, BS 7671 Sec. 722)', 'Θέσεις Δυναμικής Διαχείρισης DLM, Τμ. 722)'],
  [
    'Communal Fire Alarm Panel & Lift Fire Recall Spur (BS 5839-1 — Dedicated RCBO)',
    'Κοινόχρηστος Πίνακας Πυρανίχνευσης & Ανάκληση Ανελκυστήρα (BS 5839-1)',
  ],
  ['Communal Stairwell Lighting', 'Κοινόχρηστος Φωτισμός Κλιμακοστασίου'],
  ['Staircase Timer / PIR Push-Buttons', 'Χρονοδιακόπτης Κλιμακοστασίου / Μπουτόν PIR'],
  [
    '3-Phase Passenger Lift Motor Feeder (EN 81-20, Lockable 3P Isolator, Type D)',
    'Τριφασική Παροχή Κινητήρα Ανελκυστήρα (EN 81-20, Απομονωτής 3Π, Τύπου D)',
  ],
  [
    'Lift Shaft Lighting & Pit / Car-Top 13A Socket (Independent 1P, EN 81-20 Cl. 5.2.1.4)',
    'Φωτισμός Φρεατίου & Ρευματοδότης 13A Πυθμένα Ανελκυστήρα (EN 81-20)',
  ],
  [
    'Lift Car Lighting, Ventilation & Emergency Alarm (Independent 1P, EN 81-20 Cl. 5.4.10)',
    'Φωτισμός, Εξαερισμός & Συναγερμός Θαλάμου Ανελκυστήρα (EN 81-20)',
  ],
  [
    'Swimming Pool Sub-DB Feeder (BS 7671 Sec. 702, Pump + SELV 12V)',
    'Υποπαροχή Πισίνας DB-POOL (Τμ. 702, Αντλία + SELV 12V)',
  ],
  [
    'KNX Bus Power Supply (640mA), Actuators & DALI Gateway',
    'Αυτοματισμός KNX (Τροφοδοτικό 640mA, Ενεργοποιητές & DALI)',
  ],
  [
    'Heat Pump Hydrobox, UFH Manifolds & Room Thermostats',
    'Αντλία Θερμότητας (Hydrobox), Ενδοδαπέδια & Θερμοστάτες',
  ],
  ['VRV Concealed Indoor Fan-Coil Units & Controllers', 'Εσωτερικές Μονάδες VRV Fan-Coil & Χειριστήρια'],
  [
    'Central Heating Boiler, Circulation Pump & Room Thermostats (20A DP)',
    'Λέβητας Κεντρικής Θέρμανσης, Κυκλοφορητής & Θερμοστάτες',
  ],
  ['Immersion / Solar Water Heater Booster (Roof Tank, 20A DP)', 'Αντίσταση Ηλιακού Θερμοσίφωνα (20A DP)'],
  ['Emergency Lighting (BS 5266 / EN 1838)', 'Φωτισμός Ασφαλείας (BS 5266 / EN 1838)'],
  [
    'Fire Alarm Panel Dedicated Spur (BS 5839 — Dedicated RCBO)',
    'Ανεξάρτητη Παροχή Πίνακα Πυρανίχνευσης (BS 5839)',
  ],
  ['Electric Cooker / Induction Hob', 'Ηλεκτρική Κουζίνα / Εστίες'],
  ['Built-in Electric Oven', 'Εντοιχισμένος Φούρνος'],
  ['Dishwasher', 'Πλυντήριο Πιάτων'],
  ['Washing Machine', 'Πλυντήριο Ρούχων'],
  ['Immersion / Solar Water Heater Booster', 'Αντίσταση Ηλιακού Θερμοσίφωνα'],
  ['Server Rack UPS / Clean Power Feeder', 'Παροχή UPS / Καθαρού Ρεύματος Server Rack'],
  ['3-Phase 32A CEE Industrial Socket Radial', 'Τριφασικός Βιομηχανικός Ρευματοδότης 32A CEE'],
  ['3-Phase Central HVAC / Chiller Plant Feeder', 'Τριφασική Παροχή Κεντρικού Κλιματισμού / Ψύκτη'],
  ['3-Phase Passenger Lift Motor Feeder (Type D)', 'Τριφασική Παροχή Ανελκυστήρα (Τύπου D)'],
  ['Kitchenette Water Boiler / Coffee Radial', 'Παροχή Βραστήρα / Κουζινάκι Γραφείου'],
  ['Split A/C Unit - ', 'Κλιματιστικό Split A/C — '],
  ['EV Charger Mode 3', 'Φορτιστής EV Mode 3'],
  ['Air-to-Water Heat Pump 3P Outdoor Unit', 'Αντλία Θερμότητας 3Φ Εξωτ. Μονάδα'],
  ['VRV / VRF 3P Outdoor Condenser', 'Εξωτερική Μονάδα VRV / VRF 3Φ'],
  ['3-Phase Commercial HVAC / VRF Feeder', 'Τριφασική Παροχή Εμπορικού HVAC / VRF'],
  ['Stairwell Lighting', 'Φωτισμός Κλιμακοστασίου'],
]

export function formatCircuitDescription(
  desc: string,
  isEl: boolean,
  isCustom = false,
): string {
  if (isCustom || !isEl || !desc) return desc
  let out = desc
  for (const [enPre, elPre] of FLOOR_PREFIX_EL) {
    if (out.startsWith(enPre)) {
      out = elPre + out.slice(enPre.length)
      break
    }
  }
  for (const [enPat, elPat] of CIRCUIT_DESC_EL) {
    if (out.includes(enPat)) {
      out = out.replace(enPat, elPat)
    }
  }
  out = out
    .replaceAll('(Split ', '(Τμήμα ')
    .replaceAll('Cross-Floor 2-Way + Intermediate', 'Διαώροφος 2-Way + Ενδιάμεσος')
    .replaceAll('Cross-Floor 2-Way', 'Διαώροφος 2-Way')
    .replaceAll('Shared from ', 'Κοινό από ')
    .replaceAll('Sub-DB Feeder to ', 'Υποπαροχή προς ')
  return stripBilingualEnglish(out)
}

export function formatDeviceProtection(label: string, isEl: boolean): string {
  if (!isEl || !label) return label
  return label
    .replaceAll('Type B', 'Τύπου B')
    .replaceAll('Type C', 'Τύπου C')
    .replaceAll('Type D', 'Τύπου D')
    .replaceAll('Type A', 'Τύπου A')
    .replaceAll('Type S', 'Τύπου S')
    .replaceAll('Type-A', 'Τύπου A')
    .replaceAll('Type-S', 'Τύπου S')
}

export function formatSpdRequirement(req: string, isEl: boolean): string {
  if (!isEl || !req) return req
  return req
    .replace('Type 1+2 SPD', 'SPD Τύπου 1+2')
    .replace('Type 2 SPD', 'SPD Τύπου 2')
    .replace('at MDB', 'στον Κύριο Πίνακα')
    .replace('at Origin', 'στην Αφετηρία')
    .replace('BS 7671 Reg ', 'BS 7671 Καν. ')
}

const SPATIAL_LABEL_EL: Array<[RegExp, string]> = [
  [/^Luminaire\b/, 'Φωτιστικό'],
  [/^Pendant Light\b/, 'Κρεμαστό Φωτιστικό'],
  [/^Wall Sconce\b/, 'Απλίκα Τοίχου'],
  [/^Mirror Light\b/, 'Φωτιστικό Καθρέφτη'],
  [/^Exterior Facade\b/, 'Φωτιστικό Όψης IP65'],
  [/^Exterior IP65 Socket\b/, 'Εξωτ. Ρευματοδότης IP65'],
  [/^Staircase Push-?Button\b/, 'Μπουτόν Κλιμακοστασίου'],
  [/^Lift 3P Isolator\b/, 'Απομονωτής Ανελκυστήρα Q-LIFT'],
  [/^EV Parking Sub-DB\b/, 'Υποπίνακας Φόρτισης DB-EV'],
  [/^CO\/NO2 Jet-Fan\b/, 'Ανεμιστήρας CO Jet-Fan'],
  [/^Emergency Luminaire\b/, 'Φωτιστικό Ασφαλείας'],
  [/^Exit Sign\b/, 'Πινακίδα Εξόδου'],
  [/^Switch\b/, 'Διακόπτης'],
  [/^Dimmer\b/, 'Ρυθμιστής Dimmer'],
  [/^Twin Socket\b/, 'Διπλός Ρευματοδότης'],
  [/^Socket\b/, 'Ρευματοδότης'],
  [/^Shaver Socket\b/, 'Ρευματοδότης Ξυριστικής'],
  [/^Kitchen FCU\b/, 'Ασφαλειοδιακόπτης SFCU'],
  [/^Cooker Control Unit\b/, 'Διακόπτης Κουζίνας CCU'],
  [/^Cooker Outlet\b/, 'Έξοδος Κουζίνας'],
  [/^Oven Outlet\b/, 'Έξοδος Φούρνου'],
  [/^Split A\/C\b/, 'Κλιματιστικό A/C'],
  [/^Heater Switch\b/, 'Διακόπτης Θέρμανσης'],
  [/^Water Heater\b/, 'Θερμοσίφωνας'],
  [/^Towel Rail\b/, 'Πετσετοκρεμάστρα'],
  [/^Shutter Switch\b/, 'Διακόπτης Ρολού'],
  [/^Smoke Detector\b/, 'Ανιχνευτής Καπνού'],
  [/^Heat Detector\b/, 'Ανιχνευτής Θερμότητας'],
  [/^Data RJ45\b/, 'Έξοδος Δικτύου Cat6'],
  [/^TV Outlet\b/, 'Έξοδος TV/SAT'],
  [/^Wi-?Fi AP\b/, 'Σημείο Wi-Fi AP'],
  [/^Exhaust Fan\b/, 'Εξαεριστήρας'],
  [/^Fan Isolator\b/, 'Απομονωτής Εξαεριστήρα'],
]

export function formatSpatialDeviceLabel(
  label: string,
  isEl: boolean,
  isCustom = false,
): string {
  if (isCustom || !isEl || !label) return label
  let out = label
  for (const [re, elHead] of SPATIAL_LABEL_EL) {
    if (re.test(out)) {
      out = out.replace(re, elHead)
      break
    }
  }
  return stripBilingualEnglish(out)
}

export function getEffectiveBoardCode(
  boardId: string,
  boards?: ReadonlyArray<{ board_id: string; short_label?: string | null }>,
  overrides?: { boardOverrides?: Record<string, { short_label?: string }> },
): string {
  const ov = overrides?.boardOverrides?.[boardId]?.short_label?.trim()
  if (ov) return ov
  const brd = boards?.find((b) => b.board_id === boardId)
  if (brd?.short_label?.trim()) return brd.short_label.trim()
  return boardId
}

export function getEffectiveBoardName(
  boardId: string,
  boards?: ReadonlyArray<{ board_id: string; display_name?: string | null }>,
  overrides?: { boardOverrides?: Record<string, { display_name?: string }> },
): string {
  const ov = overrides?.boardOverrides?.[boardId]?.display_name?.trim()
  if (ov) return ov
  const brd = boards?.find((b) => b.board_id === boardId)
  return brd?.display_name?.trim() ?? ''
}

export function getEffectiveCircuitTag(
  circ: {
    spec: { circuit_id: string }
    custom_tag?: string | null
    cyprus_short_tag?: string
  },
  overrides?: { circuitOverrides?: Record<string, { custom_tag?: string }> },
): string {
  const ov = overrides?.circuitOverrides?.[circ.spec.circuit_id]?.custom_tag?.trim()
  if (ov) return ov
  if (circ.custom_tag?.trim()) return circ.custom_tag.trim()
  return circ.spec.circuit_id
}

export function getEffectiveCircuitDesc(
  circ: {
    spec: { circuit_id: string; description: string; description_is_custom?: boolean }
  },
  overrides: { circuitOverrides?: Record<string, { description?: string }> } | undefined,
  isEl: boolean,
): string {
  const ov = overrides?.circuitOverrides?.[circ.spec.circuit_id]?.description?.trim()
  if (ov) return ov
  return formatCircuitDescription(
    circ.spec.description,
    isEl,
    Boolean(circ.spec.description_is_custom),
  )
}

export function getEffectiveRoomLabel(
  room: { id: string; raw_label: string; label_is_custom?: boolean },
  overrides: { roomLabelOverrides?: Record<string, string> } | undefined,
  isEl: boolean,
): string {
  const ov = overrides?.roomLabelOverrides?.[room.id]?.trim()
  if (ov) return ov
  return formatRoomLabel(room.raw_label, isEl, Boolean(room.label_is_custom))
}

export function getEffectiveDeviceLabel(
  dev: { device_id: string; label: string; label_is_custom?: boolean },
  overrides: { deviceLabelOverrides?: Record<string, string> } | undefined,
  isEl: boolean,
): string {
  const ov = overrides?.deviceLabelOverrides?.[dev.device_id]?.trim()
  if (ov) return ov
  return formatSpatialDeviceLabel(dev.label, isEl, Boolean(dev.label_is_custom))
}
