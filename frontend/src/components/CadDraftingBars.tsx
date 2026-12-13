import { memo, useState } from 'react'
import { SYMBOL_BY_TYPE } from '../data/symbolCatalog'
import type { I18nDict } from '../i18n'
import { formatDeviceType } from '../i18n/labels'
import type {
  AlignMode,
  AnchorTarget,
  ArrayMode,
  CadTool,
  CircuitResult,
  MeasureMode,
} from '../types/cyelec'
import {
  IconAlignH,
  IconAlignV,
  IconArrayGrid,
  IconCircuitBrush,
  IconClearanceRing,
  IconCopyClone,
  IconCursorSelect,
  IconDistributeH,
  IconDistributeV,
  IconEraser,
  IconFlip180,
  IconHandPan,
  IconMoveAxes,
  IconPolyline,
  IconRotateCcw,
  IconRotateCw,
  IconRuler,
  IconSnapMagnet,
  IconStampAdd,
  IconSwitchLink,
} from './CadIcons'
import { RichTooltip } from './RichTooltip'

const SWITCH_GROUP_PRESETS = ['a', 'b', 'c', 'd', 'e', 'f'] as const

interface CadToolStripProps {
  dict: I18nDict
  isEl: boolean
  activeTool: CadTool
  relocateMode: boolean
  anchorTarget: AnchorTarget
  anchorLabelMap: Record<AnchorTarget, string>
  showBlueprintRoomsBtn: boolean
  onToolChange: (tool: CadTool) => void
  onOpenCadDrawer: () => void
  onAnchorTargetChange: (anchor: AnchorTarget) => void
  onToggleRelocateMode: (next?: boolean) => void
  onOpenBlueprintReview: () => void
}

function CadToolStripImpl({
  dict,
  isEl,
  activeTool,
  relocateMode,
  anchorTarget,
  anchorLabelMap,
  showBlueprintRoomsBtn,
  onToolChange,
  onOpenCadDrawer,
  onAnchorTargetChange,
  onToggleRelocateMode,
  onOpenBlueprintReview,
}: CadToolStripProps) {
  const activate = (tool: CadTool, openPalette = false) => {
    onToggleRelocateMode(false)
    onToolChange(tool)
    if (openPalette) onOpenCadDrawer()
  }

  return (
    <div
      className="cad-tool-group"
      id="cadToolStrip"
      role="group"
      aria-label={isEl ? 'Εργαλεία CAD' : 'CAD Tools'}
    >
      {/* Navigate */}
      <RichTooltip
        title={dict.toolSelect}
        badge="V"
        description={
          isEl
            ? 'Κλικ για επιλογή. Shift+κλικ ή Shift+σύρσιμο για πολλαπλή επιλογή (ευθυγράμμιση, διαγραφή, αλλαγή κυκλώματος). Δεξί κλικ για μενού.'
            : 'Click to inspect. Shift+click or Shift+drag box for multi-select (align, distribute, batch circuit/delete). Right-click for context menu.'
        }
        side="bottom"
      >
        <button
          id="cadToolSelect"
          type="button"
          className={`btn btn-xs ${activeTool === 'select' && !relocateMode ? 'btn-accent' : 'btn-secondary'}`}
          onClick={() => activate('select')}
        >
          <IconCursorSelect size={12} /> {isEl ? 'Επιλογή' : 'Select'}
        </button>
      </RichTooltip>

      <RichTooltip
        title={dict.toolPan}
        badge="H / Space"
        description={
          isEl
            ? 'Κύλιση τροχού για ζουμ (50%–600%) και σύρσιμο για μετατόπιση.'
            : 'Scroll mouse wheel to zoom (50%–600%); drag to pan (or hold Space in any tool).'
        }
        side="bottom"
      >
        <button
          id="cadToolPan"
          type="button"
          className={`btn btn-xs ${activeTool === 'pan' && !relocateMode ? 'btn-accent' : 'btn-secondary'}`}
          onClick={() => activate('pan')}
        >
          <IconHandPan size={12} /> {isEl ? 'Χέρι' : 'Pan'}
        </button>
      </RichTooltip>

      <span className="tb-sep" aria-hidden="true" />

      {/* Draft / Place */}
      <RichTooltip
        title={dict.toolPlace}
        badge="A"
        description={
          isEl
            ? 'Παλέτα 42 συμβόλων IEC 60617 με έλξη σε τοίχους (OSNAP), πλέγμα και προεπιλογή κυκλώματος / ύψους.'
            : '42-symbol IEC 60617 palette with wall OSNAP, grid snap, target circuit & AFFL mounting height.'
        }
        side="bottom"
      >
        <button
          id="cadToolPlace"
          type="button"
          className={`btn btn-xs ${activeTool === 'place' ? 'btn-accent' : 'btn-secondary'}`}
          onClick={() => activate('place', true)}
        >
          <IconStampAdd size={12} /> {isEl ? 'Προσθήκη' : 'Add'}
        </button>
      </RichTooltip>

      <RichTooltip
        title={isEl ? 'Σειρά / Πλέγμα Συμβόλων' : 'Linear / Grid Array'}
        badge="G"
        description={
          isEl
            ? '2 κλικ για τοποθέτηση N ισαπεχόντων συμβόλων σε ευθεία (π.χ. σποτ διαδρόμου) ή πλέγμα (στήλες×γραμμές).'
            : 'Click start & end points to stamp N evenly spaced symbols along a wall/row or symmetrical 2D luminaire grid.'
        }
        side="bottom"
      >
        <button
          id="cadToolArray"
          type="button"
          className={`btn btn-xs ${activeTool === 'array' ? 'btn-accent' : 'btn-secondary'}`}
          onClick={() => activate('array', true)}
        >
          <IconArrayGrid size={12} /> {isEl ? 'Σειρά' : 'Array'}
        </button>
      </RichTooltip>

      <span className="tb-sep" aria-hidden="true" />

      {/* Modify */}
      <RichTooltip
        title={dict.toolMove}
        badge="M"
        description={
          isEl
            ? 'Σύρετε απευθείας οποιαδήποτε συσκευή (ή κλικ-κλικ) με ζωντανή απόσταση ΔX/ΔY, έλξη τοίχου & Ortho (Shift/F8).'
            : 'Drag any device directly (or click-pick then click-drop) with live ΔX/ΔY readout, wall OSNAP & Ortho (Shift/F8). Supports multi-select & exact nudge.'
        }
        side="bottom"
      >
        <button
          id="cadToolMove"
          type="button"
          className={`btn btn-xs ${activeTool === 'move' ? 'btn-accent' : 'btn-secondary'}`}
          onClick={() => activate('move')}
        >
          <IconMoveAxes size={12} /> {isEl ? 'Μετακ.' : 'Move'}
        </button>
      </RichTooltip>

      <RichTooltip
        title={isEl ? 'Αντιγραφή / Κλώνος (CO)' : 'Copy / Stamp Clone (CO)'}
        badge="C"
        description={
          isEl
            ? 'Κάντε κλικ σε υπάρχουσα συσκευή και σφραγίστε πανομοιότυπα αντίγραφα (ίδιος τύπος, κύκλωμα & ύψος).'
            : 'Pick any existing device and stamp exact clones (same type, circuit & AFFL height) repeatedly until Esc.'
        }
        side="bottom"
      >
        <button
          id="cadToolCopy"
          type="button"
          className={`btn btn-xs ${activeTool === 'copy' ? 'btn-accent' : 'btn-secondary'}`}
          onClick={() => activate('copy')}
        >
          <IconCopyClone size={12} /> {isEl ? 'Αντιγρ.' : 'Copy'}
        </button>
      </RichTooltip>

      <RichTooltip
        title={isEl ? 'Διαγραφή / Επαναφορά' : 'Erase / Restore Device'}
        badge="X / Del"
        description={
          isEl
            ? 'Κλικ σε συσκευή για γρήγορη διαγραφή. Κλικ σε διαγραμμένη συσκευή (×) για άμεση επαναφορά.'
            : 'Click any symbol to mark deleted; click a faded deleted symbol (×) again to restore. Undoable with Ctrl+Z.'
        }
        side="bottom"
      >
        <button
          id="cadToolErase"
          type="button"
          className={`btn btn-xs ${activeTool === 'erase' ? 'btn-danger-active' : 'btn-secondary'}`}
          onClick={() => activate('erase')}
        >
          <IconEraser size={12} /> {isEl ? 'Σβήσ.' : 'Erase'}
        </button>
      </RichTooltip>

      <span className="tb-sep" aria-hidden="true" />

      {/* Electrical Wiring */}
      <RichTooltip
        title={isEl ? 'Πινέλο Κυκλώματος' : 'Assign Circuit Brush'}
        badge="K"
        description={
          isEl
            ? 'Επιλέξτε κύκλωμα και κάντε κλικ σε συσκευές για άμεση εκχώρηση (Alt+κλικ για αντιγραφή κυκλώματος).'
            : 'Pick a target circuit and click devices to reassign them rapidly. Alt+click any device to sample its circuit.'
        }
        side="bottom"
      >
        <button
          id="cadToolCircuitBrush"
          type="button"
          className={`btn btn-xs ${activeTool === 'circuit_brush' ? 'btn-accent' : 'btn-secondary'}`}
          onClick={() => activate('circuit_brush')}
        >
          <IconCircuitBrush size={12} /> {isEl ? 'Κύκλ.' : 'Circuit'}
        </button>
      </RichTooltip>

      <RichTooltip
        title={isEl ? 'Σύνδεση Ομάδας Διακόπτη' : 'Link Switch Group'}
        badge="L"
        description={
          isEl
            ? 'Επιλέξτε γράμμα ομάδας (a, b, c…) και κάντε κλικ στον διακόπτη & στα φωτιστικά που ελέγχει.'
            : 'Choose a switch-group letter (a, b, c…) and click switches + luminaires to bind switching arcs.'
        }
        side="bottom"
      >
        <button
          id="cadToolSwitchLink"
          type="button"
          className={`btn btn-xs ${activeTool === 'switch_link' ? 'btn-accent' : 'btn-secondary'}`}
          onClick={() => activate('switch_link')}
        >
          <IconSwitchLink size={12} /> {isEl ? 'Διακ.' : 'Switch'}
        </button>
      </RichTooltip>

      <span className="tb-sep" aria-hidden="true" />

      {/* Measure */}
      <RichTooltip
        title={dict.toolMeasure}
        badge="R"
        description={
          isEl
            ? 'Απόσταση 2 σημείων, πολυγωνική όδευση καλωδίου (m) ή κύκλος αποκλεισμού λουτρού 3.0m / 2.5m.'
            : '2-point distance (with pin), multi-segment polyline cable run (m), or 3.0 m / 2.5 m wet-zone clearance ring.'
        }
        side="bottom"
      >
        <button
          id="cadToolMeasure"
          type="button"
          className={`btn btn-xs ${activeTool === 'measure' ? 'btn-accent' : 'btn-secondary'}`}
          onClick={() => activate('measure')}
        >
          <IconRuler size={12} /> {isEl ? 'Μέτρ.' : 'Ruler'}
        </button>
      </RichTooltip>

      <span className="tb-sep" aria-hidden="true" />

      {/* Key building anchor relocator */}
      <select
        id="anchorTargetSel"
        className="select cad-anchor-sel"
        value={anchorTarget}
        aria-label={isEl ? 'Επιλογή σημείου μετακίνησης' : 'Relocate anchor target'}
        onChange={(e) => onAnchorTargetChange(e.target.value as AnchorTarget)}
      >
        <option value="db">{dict.anchorDb}</option>
        <option value="meter">{dict.anchorMeter}</option>
        <option value="earth">{dict.anchorEarth}</option>
        <option value="telecom">{dict.anchorTelecom}</option>
      </select>

      <RichTooltip
        title={isEl ? 'Μετακίνηση Κύριου Σημείου Εγκατάστασης' : 'Relocate Key Building Anchor'}
        badge={isEl ? 'ΑΥΤΟΜ. ΟΔΕΥΣΗ' : 'AUTO-ROUTE'}
        description={
          isEl
            ? 'Ενεργοποιήστε το και κάντε κλικ στη νέα θέση στην κάτοψη. Όλα τα καλώδια και η πτώση τάσης επανυπολογίζονται αυτόματα.'
            : 'Click to arm, then click a new point on the floorplan. All home-run cable lengths & voltage drops re-solve automatically.'
        }
        side="bottom"
      >
        <button
          id="btnDbMode"
          type="button"
          className={`btn btn-xs ${relocateMode ? 'btn-active' : 'btn-secondary'}`}
          onClick={() => {
            onToggleRelocateMode()
            onToolChange('select')
          }}
        >
          {relocateMode
            ? `${dict.relocateCancel}: ${anchorLabelMap[anchorTarget]}`
            : anchorTarget === 'db'
              ? dict.relocateDbBtn
              : isEl
                ? `Μετακίνηση: ${anchorLabelMap[anchorTarget]}`
                : `Move ${anchorLabelMap[anchorTarget]}`}
        </button>
      </RichTooltip>

      {showBlueprintRoomsBtn && (
        <>
          <span className="tb-sep" aria-hidden="true" />
          <button
            id="btnEditBlueprintRoomsFromPlan"
            type="button"
            className="btn btn-xs btn-secondary"
            onClick={onOpenBlueprintReview}
          >
            {isEl ? 'Χώροι Κάτοψης' : 'Blueprint Rooms'}
          </button>
        </>
      )}
    </div>
  )
}

interface CadContextOptionsBarProps {
  isEl: boolean
  activeTool: CadTool
  placeDeviceType: string
  placeCircuitId: string
  placeHeightMm: string
  copySourceDeviceId: string | null
  arrayMode: ArrayMode
  arrayCount: number
  arrayCols: number
  arrayRows: number
  brushCircuitId: string
  switchGroupTag: string
  measureMode: MeasureMode
  clearanceRadiusMm: number
  clearanceCount: number
  selectedDeviceIds: string[]
  singleSelectedDeviceId: string | null
  circuits: CircuitResult[]
  onPlaceCircuitChange: (cid: string) => void
  onPlaceHeightChange: (h: string) => void
  onArrayModeChange: (m: ArrayMode) => void
  onArrayCountChange: (n: number) => void
  onArrayColsChange: (n: number) => void
  onArrayRowsChange: (n: number) => void
  onBrushCircuitChange: (cid: string) => void
  onSwitchGroupChange: (tag: string) => void
  onMeasureModeChange: (m: MeasureMode) => void
  onClearanceRadiusChange: (rMm: number) => void
  onClearClearanceCircles: () => void
  onClearCopySource: () => void
  onNudgeSelected: (dxMm: number, dyMm: number) => void
  onAlignSelected: (mode: AlignMode) => void
  onBatchAssignCircuit: (cid: string) => void
  onBatchDeleteSelected: () => void
  onStartMoveSelected: () => void
  onClearMultiSelect: () => void
  placeAngleDeg?: number | null
  onPlaceAngleChange?: (angleDeg: number | null) => void
  selectedDeviceAngleDeg?: number | null
  selectedDeviceAngleManual?: boolean
  onRotateSelected?: (deltaDeg: number) => void
  onAutoOrientSelected?: () => void
  onSetSelectedAngle?: (angleDeg: number | null) => void
}

export const CadToolStrip = memo(CadToolStripImpl)

function CadContextOptionsBarImpl({
  isEl,
  activeTool,
  placeDeviceType,
  placeCircuitId,
  placeHeightMm,
  copySourceDeviceId,
  arrayMode,
  arrayCount,
  arrayCols,
  arrayRows,
  brushCircuitId,
  switchGroupTag,
  measureMode,
  clearanceRadiusMm,
  clearanceCount,
  selectedDeviceIds,
  singleSelectedDeviceId,
  circuits,
  onPlaceCircuitChange,
  onPlaceHeightChange,
  onArrayModeChange,
  onArrayCountChange,
  onArrayColsChange,
  onArrayRowsChange,
  onBrushCircuitChange,
  onSwitchGroupChange,
  onMeasureModeChange,
  onClearanceRadiusChange,
  onClearClearanceCircles,
  onClearCopySource,
  onNudgeSelected,
  onAlignSelected,
  onBatchAssignCircuit,
  onBatchDeleteSelected,
  onStartMoveSelected,
  onClearMultiSelect,
  placeAngleDeg = null,
  onPlaceAngleChange,
  selectedDeviceAngleDeg = null,
  selectedDeviceAngleManual = false,
  onRotateSelected,
  onAutoOrientSelected,
  onSetSelectedAngle,
}: CadContextOptionsBarProps) {
  const [nudgeDx, setNudgeDx] = useState('0')
  const [nudgeDy, setNudgeDy] = useState('0')
  const [batchCct, setBatchCct] = useState('')

  const showMulti = selectedDeviceIds.length >= 2 && activeTool === 'select'
  const showSingleSel =
    !showMulti &&
    activeTool === 'select' &&
    singleSelectedDeviceId !== null &&
    Boolean(onRotateSelected)
  const showToolOpts =
    activeTool === 'place' ||
    activeTool === 'array' ||
    activeTool === 'copy' ||
    activeTool === 'circuit_brush' ||
    activeTool === 'switch_link' ||
    activeTool === 'measure' ||
    activeTool === 'erase' ||
    (activeTool === 'move' && (singleSelectedDeviceId !== null || selectedDeviceIds.length > 0))

  if (!showMulti && !showSingleSel && !showToolOpts) return null

  const activeSymMeta = SYMBOL_BY_TYPE[placeDeviceType]

  const normAng = (d: number) => {
    const n = ((d % 360) + 360) % 360
    const r = Math.round(n * 10) / 10
    return r >= 360 ? 0 : r
  }

  const renderPlaceAngleControls = () => {
    if (!onPlaceAngleChange) return null
    const base = placeAngleDeg ?? 0
    return (
      <div
        className="cad-rot-group"
        role="group"
        aria-label={isEl ? 'Προσανατολισμός συμβόλου' : 'Symbol orientation'}
      >
        <button
          type="button"
          id="btnPlaceAngleAuto"
          className={`btn btn-xs ${placeAngleDeg === null ? 'btn-accent' : 'btn-secondary'}`}
          title={
            isEl
              ? 'Αυτόματος προσανατολισμός σε τοίχο (O)'
              : 'Auto-orient perpendicular to nearest wall (O)'
          }
          onClick={() => onPlaceAngleChange(null)}
        >
          <IconSnapMagnet size={11} /> {isEl ? 'Αυτ.' : 'Auto'}
        </button>
        <button
          type="button"
          id="btnPlaceAngleCcw"
          className="btn btn-secondary btn-xs"
          title={isEl ? 'Περιστροφή 90° αριστερά (Q)' : 'Rotate 90° CCW (Q · Shift+Q 45°)'}
          onClick={() => onPlaceAngleChange(normAng(base + 90))}
        >
          <IconRotateCcw size={11} />
        </button>
        <button
          type="button"
          id="btnPlaceAngleCw"
          className="btn btn-secondary btn-xs"
          title={isEl ? 'Περιστροφή 90° δεξιά (E)' : 'Rotate 90° CW (E · Shift+E 45°)'}
          onClick={() => onPlaceAngleChange(normAng(base - 90))}
        >
          <IconRotateCw size={11} />
        </button>
        <button
          type="button"
          id="btnPlaceAngleFlip"
          className="btn btn-secondary btn-xs"
          title={isEl ? 'Αναστροφή 180° (F)' : 'Flip 180° (F)'}
          onClick={() => onPlaceAngleChange(normAng(base + 180))}
        >
          <IconFlip180 size={11} />
        </button>
        <input
          id="placeAngleInput"
          type="number"
          className="input cad-ctx-num cad-ang-num mono"
          min={0}
          max={359}
          step={15}
          value={placeAngleDeg === null ? '' : String(Math.round(placeAngleDeg))}
          placeholder={isEl ? 'Τοίχος' : 'Wall'}
          aria-label={isEl ? 'Γωνία τοποθέτησης (°)' : 'Placement angle (°)'}
          onChange={(e) => {
            const raw = e.target.value.trim()
            if (!raw) {
              onPlaceAngleChange(null)
              return
            }
            const parsed = Number.parseFloat(raw)
            if (Number.isFinite(parsed)) onPlaceAngleChange(normAng(parsed))
          }}
        />
        <span className="cad-ctx-unit">°</span>
      </div>
    )
  }

  const renderSelectedAngleControls = (compact = false) => {
    if (!onRotateSelected) return null
    return (
      <div
        className="cad-rot-group"
        role="group"
        aria-label={isEl ? 'Περιστροφή επιλογής' : 'Rotate selection'}
      >
        <button
          type="button"
          id="btnRotSelCcw"
          className="btn btn-secondary btn-xs"
          title={isEl ? 'Περιστροφή 90° αριστερά (Q)' : 'Rotate 90° CCW (Q · Shift+Q 45°)'}
          onClick={() => onRotateSelected(90)}
        >
          <IconRotateCcw size={11} />
          {!compact && <span>90°</span>}
        </button>
        <button
          type="button"
          id="btnRotSelCw"
          className="btn btn-secondary btn-xs"
          title={isEl ? 'Περιστροφή 90° δεξιά (E)' : 'Rotate 90° CW (E · Shift+E 45°)'}
          onClick={() => onRotateSelected(-90)}
        >
          <IconRotateCw size={11} />
          {!compact && <span>90°</span>}
        </button>
        <button
          type="button"
          id="btnRotSelFlip"
          className="btn btn-secondary btn-xs"
          title={isEl ? 'Αναστροφή 180° (F)' : 'Flip 180° (F)'}
          onClick={() => onRotateSelected(180)}
        >
          <IconFlip180 size={11} />
        </button>
        {onAutoOrientSelected && (
          <button
            type="button"
            id="btnRotSelAuto"
            className={`btn btn-xs ${!compact && !selectedDeviceAngleManual ? 'btn-accent' : 'btn-secondary'}`}
            title={
              isEl
                ? 'Αυτόματος προσανατολισμός σε πλησιέστερο τοίχο (O)'
                : 'Auto-orient to nearest wall (O)'
            }
            onClick={onAutoOrientSelected}
          >
            <IconSnapMagnet size={11} /> {isEl ? 'Αυτ.' : 'Auto'}
          </button>
        )}
        {!compact && onSetSelectedAngle && selectedDeviceAngleDeg !== null && (
          <>
            <input
              id="selAngleInput"
              type="number"
              className="input cad-ctx-num cad-ang-num mono"
              min={0}
              max={359}
              step={15}
              value={String(Math.round(selectedDeviceAngleDeg))}
              aria-label={isEl ? 'Γωνία συμβόλου (°)' : 'Symbol angle (°)'}
              onChange={(e) => {
                const parsed = Number.parseFloat(e.target.value)
                if (Number.isFinite(parsed)) onSetSelectedAngle(normAng(parsed))
              }}
            />
            <span className="cad-ctx-unit">°</span>
          </>
        )}
      </div>
    )
  }

  return (
    <div className="cad-ctx-bar" id="cadContextBar" role="region" aria-label="Tool Options">
      {showSingleSel && (
        <>
          <span className="cad-ctx-pill mono">
            <strong>{singleSelectedDeviceId}</strong>
          </span>
          <span className="tb-sep" aria-hidden="true" />
          <span className="cad-ctx-lbl">
            <span>{isEl ? 'Γωνία' : 'Orient'}</span>
          </span>
          {renderSelectedAngleControls(false)}
          <span className="tb-sep" aria-hidden="true" />
          <button type="button" className="btn btn-secondary btn-xs" onClick={onStartMoveSelected}>
            <IconMoveAxes size={11} /> {isEl ? 'Μετακ.' : 'Move'}
          </button>
          <span className="cad-ctx-hint">
            {isEl
              ? 'Q/E ±90° · Shift ±45° · F αναστροφή · O τοίχος · Βελάκια μετατόπιση · Del διαγραφή'
              : 'Q/E ±90° · Shift ±45° · F flip · O auto wall · Arrows nudge · Del delete'}
          </span>
        </>
      )}

      {showMulti && (
        <>
          <span className="cad-ctx-pill mono">
            <strong>{selectedDeviceIds.length}</strong> {isEl ? 'επιλεγμ.' : 'selected'}
          </span>
          <span className="tb-sep" aria-hidden="true" />
          <button
            type="button"
            className="btn btn-secondary btn-xs"
            id="btnAlignH"
            title={isEl ? 'Οριζόντια ευθυγράμμιση (ίδιο Y)' : 'Align horizontally (same Y row)'}
            onClick={() => onAlignSelected('align_h')}
          >
            <IconAlignH size={12} /> {isEl ? 'Ευθ. Y' : 'Align H'}
          </button>
          <button
            type="button"
            className="btn btn-secondary btn-xs"
            id="btnAlignV"
            title={isEl ? 'Κάθετη ευθυγράμμιση (ίδιο X)' : 'Align vertically (same X column)'}
            onClick={() => onAlignSelected('align_v')}
          >
            <IconAlignV size={12} /> {isEl ? 'Ευθ. X' : 'Align V'}
          </button>
          <button
            type="button"
            className="btn btn-secondary btn-xs"
            id="btnDistH"
            disabled={selectedDeviceIds.length < 3}
            title={isEl ? 'Ισαπέχουσα οριζόντια κατανομή (≥3)' : 'Distribute evenly horizontally (≥3)'}
            onClick={() => onAlignSelected('dist_h')}
          >
            <IconDistributeH size={12} /> {isEl ? 'Κατ. H' : 'Dist H'}
          </button>
          <button
            type="button"
            className="btn btn-secondary btn-xs"
            id="btnDistV"
            disabled={selectedDeviceIds.length < 3}
            title={isEl ? 'Ισαπέχουσα κάθετη κατανομή (≥3)' : 'Distribute evenly vertically (≥3)'}
            onClick={() => onAlignSelected('dist_v')}
          >
            <IconDistributeV size={12} /> {isEl ? 'Κατ. V' : 'Dist V'}
          </button>
          <span className="tb-sep" aria-hidden="true" />
          {renderSelectedAngleControls(true)}
          <span className="tb-sep" aria-hidden="true" />
          <select
            className="select cad-ctx-sel"
            value={batchCct}
            aria-label={isEl ? 'Μαζική εκχώρηση κυκλώματος' : 'Batch assign circuit'}
            onChange={(e) => {
              const v = e.target.value
              setBatchCct(v)
              if (v) {
                onBatchAssignCircuit(v)
                setBatchCct('')
              }
            }}
          >
            <option value="">{isEl ? 'Κύκλωμα…' : 'Assign circuit…'}</option>
            {circuits.map((c) => (
              <option key={c.spec.circuit_id} value={c.spec.circuit_id}>
                {c.cyprus_tag || c.spec.circuit_id} — {c.spec.description.slice(0, 26)}
              </option>
            ))}
          </select>
          <button type="button" className="btn btn-secondary btn-xs" onClick={onStartMoveSelected}>
            <IconMoveAxes size={11} /> {isEl ? 'Μετακ.' : 'Move'}
          </button>
          <button
            type="button"
            className="btn btn-xs btn-danger-outline"
            onClick={onBatchDeleteSelected}
          >
            <IconEraser size={11} /> {isEl ? 'Διαγραφή' : 'Delete'}
          </button>
          <button type="button" className="btn btn-secondary btn-xs" onClick={onClearMultiSelect}>
            ✕
          </button>
        </>
      )}

      {!showMulti && activeTool === 'place' && (
        <>
          <span className="cad-ctx-pill">
            {isEl ? 'Σύμβολο:' : 'Symbol:'}{' '}
            <strong>{formatDeviceType(placeDeviceType, isEl)}</strong>
          </span>
          <label className="cad-ctx-lbl">
            <span>{isEl ? 'Κύκλ.' : 'Circuit'}</span>
            <select
              className="select cad-ctx-sel"
              value={placeCircuitId}
              onChange={(e) => onPlaceCircuitChange(e.target.value)}
            >
              <option value="">{isEl ? 'Αυτόματο' : 'Auto'}</option>
              {circuits.map((c) => (
                <option key={c.spec.circuit_id} value={c.spec.circuit_id}>
                  {c.cyprus_tag || c.spec.circuit_id}
                </option>
              ))}
            </select>
          </label>
          <label className="cad-ctx-lbl">
            <span>AFFL</span>
            <input
              type="number"
              className="input cad-ctx-num mono"
              min={0}
              max={6000}
              step={50}
              value={placeHeightMm}
              placeholder={String(activeSymMeta?.defaultHeightMm ?? 1200)}
              onChange={(e) => onPlaceHeightChange(e.target.value)}
            />
            <span className="cad-ctx-unit">mm</span>
          </label>
          <span className="tb-sep" aria-hidden="true" />
          {renderPlaceAngleControls()}
          <span className="cad-ctx-hint">
            {isEl
              ? 'Q/E ±90° · F αναστρ. · O αυτόμ. τοίχος · Shift Ortho'
              : 'Q/E ±90° · F flip · O auto wall · Shift Ortho'}
          </span>
        </>
      )}

      {!showMulti && activeTool === 'array' && (
        <>
          <span className="cad-ctx-pill">
            <strong>{formatDeviceType(placeDeviceType, isEl)}</strong>
          </span>
          <div className="cad-seg-mini" role="group">
            <button
              type="button"
              id="btnArrayLinear"
              className={`btn btn-xs ${arrayMode === 'linear' ? 'btn-accent' : 'btn-secondary'}`}
              onClick={() => onArrayModeChange('linear')}
            >
              {isEl ? 'Ευθεία' : 'Linear Row'}
            </button>
            <button
              type="button"
              id="btnArrayGrid"
              className={`btn btn-xs ${arrayMode === 'grid' ? 'btn-accent' : 'btn-secondary'}`}
              onClick={() => onArrayModeChange('grid')}
            >
              {isEl ? 'Πλέγμα 2D' : '2D Grid'}
            </button>
          </div>
          {arrayMode === 'linear' ? (
            <label className="cad-ctx-lbl">
              <span>{isEl ? 'Πλήθος' : 'Count'}</span>
              <input
                id="arrayCountInput"
                type="number"
                className="input cad-ctx-num mono"
                min={2}
                max={12}
                value={arrayCount}
                onChange={(e) =>
                  onArrayCountChange(Math.max(2, Math.min(12, Number(e.target.value) || 2)))
                }
              />
            </label>
          ) : (
            <>
              <label className="cad-ctx-lbl">
                <span>{isEl ? 'Στήλ.' : 'Cols'}</span>
                <input
                  id="arrayColsInput"
                  type="number"
                  className="input cad-ctx-num mono"
                  min={1}
                  max={6}
                  value={arrayCols}
                  onChange={(e) =>
                    onArrayColsChange(Math.max(1, Math.min(6, Number(e.target.value) || 1)))
                  }
                />
              </label>
              <label className="cad-ctx-lbl">
                <span>{isEl ? 'Γραμμ.' : 'Rows'}</span>
                <input
                  id="arrayRowsInput"
                  type="number"
                  className="input cad-ctx-num mono"
                  min={1}
                  max={6}
                  value={arrayRows}
                  onChange={(e) =>
                    onArrayRowsChange(Math.max(1, Math.min(6, Number(e.target.value) || 1)))
                  }
                />
              </label>
            </>
          )}
          <span className="tb-sep" aria-hidden="true" />
          {renderPlaceAngleControls()}
          <span className="cad-ctx-hint">
            {isEl
              ? 'Κλικ 1ο → 2ο σημείο · [ / ] πλήθος · Q/E γωνία'
              : 'Click start → end · [ / ] count · Q/E rotate'}
          </span>
        </>
      )}

      {!showMulti && activeTool === 'move' && (
        <>
          <span className="cad-ctx-pill mono">
            {selectedDeviceIds.length > 1
              ? `${selectedDeviceIds.length} ${isEl ? 'συσκευές' : 'devices'}`
              : singleSelectedDeviceId}
          </span>
          <label className="cad-ctx-lbl">
            <span>ΔX</span>
            <input
              id="moveNudgeDx"
              type="number"
              step={50}
              className="input cad-ctx-num mono"
              value={nudgeDx}
              onChange={(e) => setNudgeDx(e.target.value)}
            />
          </label>
          <label className="cad-ctx-lbl">
            <span>ΔY</span>
            <input
              id="moveNudgeDy"
              type="number"
              step={50}
              className="input cad-ctx-num mono"
              value={nudgeDy}
              onChange={(e) => setNudgeDy(e.target.value)}
            />
            <span className="cad-ctx-unit">mm</span>
          </label>
          <button
            type="button"
            id="btnApplyNudge"
            className="btn btn-accent btn-xs"
            onClick={() => {
              const dx = Number.parseFloat(nudgeDx) || 0
              const dy = Number.parseFloat(nudgeDy) || 0
              if (dx !== 0 || dy !== 0) onNudgeSelected(Math.round(dx), Math.round(dy))
            }}
          >
            {isEl ? 'Μετατόπιση' : 'Apply Δ'}
          </button>
          <span className="tb-sep" aria-hidden="true" />
          {renderSelectedAngleControls(true)}
          <span className="cad-ctx-hint">
            {isEl
              ? 'Σύρετε, βελάκια (Shift×5) ή Q/E περιστροφή'
              : 'Drag, Arrows (Shift×5), or Q/E rotate'}
          </span>
        </>
      )}

      {!showMulti && activeTool === 'copy' && (
        <>
          <span className="cad-ctx-pill">
            {copySourceDeviceId ? (
              <>
                {isEl ? 'Πηγή:' : 'Source:'} <strong className="mono">{copySourceDeviceId}</strong>
              </>
            ) : isEl ? (
              'Κλικ σε συσκευή για επιλογή πηγής αντιγραφής'
            ) : (
              'Click any device on plan to pick copy source'
            )}
          </span>
          {copySourceDeviceId && (
            <>
              <button
                type="button"
                className="btn btn-secondary btn-xs"
                onClick={onClearCopySource}
              >
                {isEl ? 'Αλλαγή πηγής' : 'Pick other'}
              </button>
              <span className="tb-sep" aria-hidden="true" />
              {renderPlaceAngleControls()}
              <span className="cad-ctx-hint">
                {isEl
                  ? 'Κλικ για αντίγραφα · Q/E γωνία · Esc έξοδος'
                  : 'Click to stamp clones · Q/E rotate · Esc done'}
              </span>
            </>
          )}
        </>
      )}

      {!showMulti && activeTool === 'erase' && (
        <span className="cad-ctx-hint">
          {isEl
            ? 'Γρήγορη διαγραφή: κλικ σε συσκευή για αφαίρεση · ξανά κλικ σε διαγραμμένη (×) για επαναφορά · Ctrl+Z αναίρεση.'
            : 'Rapid erase: click any symbol to remove · click a faded deleted symbol (×) to restore · Ctrl+Z to undo.'}
        </span>
      )}

      {!showMulti && activeTool === 'circuit_brush' && (
        <>
          <label className="cad-ctx-lbl">
            <span>{isEl ? 'Κύκλωμα στόχος:' : 'Target circuit:'}</span>
            <select
              id="brushCircuitSel"
              className="select cad-ctx-sel"
              value={brushCircuitId}
              onChange={(e) => onBrushCircuitChange(e.target.value)}
            >
              <option value="">{isEl ? '— Επιλογή κυκλώματος —' : '— Select circuit —'}</option>
              {circuits.map((c) => (
                <option key={c.spec.circuit_id} value={c.spec.circuit_id}>
                  {c.cyprus_tag || c.spec.circuit_id} ({c.breaker_in_a}A) —{' '}
                  {c.spec.description.slice(0, 28)}
                </option>
              ))}
            </select>
          </label>
          <span className="cad-ctx-hint">
            {isEl
              ? 'Κλικ σε συσκευές για εκχώρηση · Alt+κλικ για αντιγραφή κυκλώματος από συσκευή'
              : 'Click devices to assign · Alt+click a device to sample its circuit'}
          </span>
        </>
      )}

      {!showMulti && activeTool === 'switch_link' && (
        <>
          <span className="cad-ctx-pill">{isEl ? 'Ομάδα:' : 'Group:'}</span>
          <div className="cad-seg-mini" role="group">
            {SWITCH_GROUP_PRESETS.map((g) => (
              <button
                key={g}
                type="button"
                className={`btn btn-xs mono ${switchGroupTag === g ? 'btn-accent' : 'btn-secondary'}`}
                onClick={() => onSwitchGroupChange(g)}
              >
                {g}
              </button>
            ))}
          </div>
          <input
            id="switchGroupInput"
            type="text"
            maxLength={12}
            className="input cad-ctx-num mono"
            value={switchGroupTag}
            aria-label={isEl ? 'Κωδικός ομάδας διακόπτη' : 'Switch group tag'}
            onChange={(e) => onSwitchGroupChange(e.target.value.trim() || 'a')}
          />
          <span className="cad-ctx-hint">
            {isEl
              ? 'Κλικ σε διακόπτη & φωτιστικά για ομαδοποίηση ελέγχου'
              : 'Click switch & luminaires to link under the same switching group'}
          </span>
        </>
      )}

      {!showMulti && activeTool === 'measure' && (
        <>
          <div className="cad-seg-mini" role="group">
            <button
              type="button"
              id="btnMeasureDist"
              className={`btn btn-xs ${measureMode === 'distance' ? 'btn-accent' : 'btn-secondary'}`}
              onClick={() => onMeasureModeChange('distance')}
            >
              <IconRuler size={11} /> {isEl ? 'Απόσταση' : 'Distance'}
            </button>
            <button
              type="button"
              id="btnMeasurePoly"
              className={`btn btn-xs ${measureMode === 'polyline' ? 'btn-accent' : 'btn-secondary'}`}
              onClick={() => onMeasureModeChange('polyline')}
            >
              <IconPolyline size={11} /> {isEl ? 'Όδευση Καλωδίου' : 'Cable Run'}
            </button>
            <button
              type="button"
              id="btnMeasureZone"
              className={`btn btn-xs ${measureMode === 'clearance' ? 'btn-accent' : 'btn-secondary'}`}
              onClick={() => onMeasureModeChange('clearance')}
            >
              <IconClearanceRing size={11} /> {isEl ? 'Κύκλος Ζώνης' : 'Wet Zone'}
            </button>
          </div>
          {measureMode === 'clearance' && (
            <>
              <div className="cad-seg-mini" role="group">
                {[
                  { mm: 600, lbl: '0.6m Z1' },
                  { mm: 2500, lbl: '2.5m (18th)' },
                  { mm: 3000, lbl: '3.0m (EAC)' },
                ].map((opt) => (
                  <button
                    key={opt.mm}
                    type="button"
                    className={`btn btn-xs mono ${clearanceRadiusMm === opt.mm ? 'btn-danger-active' : 'btn-secondary'}`}
                    onClick={() => onClearanceRadiusChange(opt.mm)}
                  >
                    {opt.lbl}
                  </button>
                ))}
              </div>
              {clearanceCount > 0 && (
                <button
                  type="button"
                  className="btn btn-secondary btn-xs"
                  onClick={onClearClearanceCircles}
                >
                  {isEl ? `Καθαρ. (${clearanceCount})` : `Clear (${clearanceCount})`}
                </button>
              )}
            </>
          )}
          {measureMode === 'polyline' && (
            <span className="cad-ctx-hint">
              {isEl
                ? 'Κλικ κορυφές · Shift/F8 για ορθή γωνία · Διπλό κλικ ή Enter για τέλος · Backspace αναίρεση'
                : 'Click vertices · Shift/F8 for Ortho · Double-click or Enter to finish · Backspace removes last'}
            </span>
          )}
        </>
      )}
    </div>
  )
}

export const CadContextOptionsBar = memo(CadContextOptionsBarImpl)
