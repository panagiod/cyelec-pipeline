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
}

const DEVICE_TYPE_EL: Record<string, string> = {
  luminaire: 'Φωτιστικό LED',
  pendant_light: 'Κρεμαστό Φωτιστικό',
  wall_sconce: 'Φωτιστικό Τοίχου (Απλίκα)',
  mirror_light: 'Φωτιστικό Καθρέφτη IP44',
  outdoor_pir_light: 'Εξωτερικός Προβολέας PIR IP65',
  garden_bollard: 'Φωτιστικό Κήπου IP65',
  emergency_luminaire: 'Φωτιστικό Ασφαλείας EM',
  exit_sign: 'Πινακίδα Εξόδου EXIT',
  pir_occupancy_sensor: 'Αισθητήρας Παρουσίας PIR',
  switch: 'Διακόπτης Φωτισμού',
  dimmer_switch: 'Ρυθμιστής Έντασης (Dimmer)',
  fan_isolator: 'Απομονωτής Εξαεριστήρα 3P',
  exhaust_fan: 'Εξαεριστήρας Λουτρού IP44',
  socket_twin: 'Διπλός Ρευματοδότης 13A',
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
  vrv_indoor_fcu: 'Εσωτερική Μονάδα FCU',
  heat_pump_outdoor: 'Αντλία Θερμότητας (Εξωτ.)',
  shutter_switch: 'Διακόπτης Ηλεκτρικού Ρολού',
  water_booster_pump: 'Πιεστικό Νερού / Κυκλοφορητής',
  gate_motor: 'Μοτέρ Αυλόπορτας',
  pool_sub_db: 'Υποπίνακας Πισίνας IP65',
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
  cctv_camera: 'Κάμερα CCTV IP67 PoE',
  smoke_detector: 'Ανιχνευτής Καπνού',
  heat_detector: 'Ανιχνευτής Θερμότητας',
  fire_alarm_panel: 'Πίνακας Πυρανίχνευσης FACP',
  fire_call_point: 'Κομβίο Πυρκαγιάς MCP',
  fire_sounder: 'Σειρήνα / Φάρος Πυρκαγιάς',
  knx_keypad: 'Πληκτρολόγιο KNX',
  db_panel: 'Πίνακας Διανομής',
  eac_meter: 'Ερμάριο Μετρητή ΑΗΚ',
  earth_pit: 'Φρεάτιο Γείωσης EP',
}

const BENCHMARK_NAME_EL: Array<[RegExp, string]> = [
  [/Cyprus 3-Bedroom Apartment/i, 'Διαμέρισμα 3 Υπνοδωματίων Κύπρου (120 m²)'],
  [/Detached.*Villa.*PV.*EV|3-Bed Detached Villa.*216/i, 'Μονοκατοικία + 7.5 kVA Φ/Β + 7.4 kW EV (216 m²)'],
  [/2-Storey.*Villa|Two-Storey.*Villa/i, 'Διώροφη Κατοικία 228 m² (MDB → DB-GF & DB-1F)'],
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
  if (u === 'm') return 'μ.'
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
  if (!isEl) return tool.toUpperCase()
  switch (tool) {
    case 'select':
      return 'ΕΠΙΛΟΓΗ'
    case 'pan':
      return 'ΜΕΤΑΤΟΠΙΣΗ'
    case 'place':
      return 'ΠΡΟΣΘΗΚΗ'
    case 'move':
      return 'ΜΕΤΑΚΙΝΗΣΗ'
    case 'measure':
      return 'ΜΕΤΡΗΣΗ'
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
        'Ξεχωριστές εντοιχισμένες σωλήνες PVC σε απόσταση ≥ 2×D διατηρούν Cg=1.00· αν τοποθετηθούν σε κοινό κανάλι ή σχάρα, ' +
        'ενεργοποιήστε την επιλογή «Συντελεστής Ομαδοποίησης Cg Διαδρόμου» (Πίνακας 4C1).'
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
    default:
      return message
  }
}
