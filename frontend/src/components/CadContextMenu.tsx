import { useEffect, useRef } from 'react'
import { IconIsolate, IconLock } from '../cad/LayerIcons'
import {
  IconAnchorPin,
  IconArrayGrid,
  IconCircuitBrush,
  IconClearanceRing,
  IconCopyClone,
  IconCursorSelect,
  IconEraser,
  IconFlip180,
  IconLayers,
  IconMoveAxes,
  IconRestore,
  IconRoomFocus,
  IconRotateCcw,
  IconRotateCw,
  IconRuler,
  IconSnapMagnet,
  IconStampAdd,
  IconSwitchLink,
} from './CadIcons'

export interface CadContextMenuTarget {
  clientX: number
  clientY: number
  xMm: number
  yMm: number
  roomId: string
  deviceId: string | null
  deviceLabel?: string
  deviceType?: string
  layerId?: string
  circuitId?: string | null
  isDeleted?: boolean
}

interface CadContextMenuProps {
  target: CadContextMenuTarget | null
  uiLang: 'en' | 'el'
  selectedCount: number
  targetInSelection?: boolean
  activeLayerCode?: string | null
  activeLayerId?: string
  isLayerIsolated?: boolean
  focusedRoomId?: string | null
  onFocusRoom?: (roomId: string | null) => void
  onClose: () => void
  onInspectDevice: (deviceId: string) => void
  onRenameDevice?: (deviceId: string) => void
  onMoveDevice: (deviceId: string) => void
  onRotateDevice?: (deviceId: string, deltaDeg: number) => void
  onAutoOrientDevice?: (deviceId: string) => void
  onCopyDevice: (deviceId: string) => void
  onDuplicateOffset: (deviceId: string, dxMm: number, dyMm: number) => void
  onStartCircuitBrush: (circuitId: string | null) => void
  onStartSwitchLink: (deviceId: string) => void
  onSelectSameType: (deviceType: string) => void
  onSelectSameCircuit: (circuitId: string) => void
  onIsolateLayer?: (layerId: string) => void
  onUnisolateLayers?: () => void
  onLockLayer?: (layerId: string) => void
  onMoveDeviceToActiveLayer?: (deviceId: string) => void
  onOpenLayerManager?: () => void
  onDeleteDevice: (deviceId: string) => void
  onRestoreDevice: (deviceId: string) => void
  onPlaceHere: (xMm: number, yMm: number, roomId: string) => void
  onStartArray: () => void
  onStartMeasure: () => void
  onDropClearance: (xMm: number, yMm: number) => void
  onRelocateAnchorHere: (anchor: 'db' | 'meter', xMm: number, yMm: number) => void
  onResetLayers: () => void
  onClearSelection: () => void
}

export function CadContextMenu({
  target,
  uiLang,
  selectedCount,
  targetInSelection = true,
  activeLayerCode = null,
  activeLayerId = 'auto',
  isLayerIsolated = false,
  focusedRoomId = null,
  onFocusRoom,
  onClose,
  onInspectDevice,
  onRenameDevice,
  onMoveDevice,
  onRotateDevice,
  onAutoOrientDevice,
  onCopyDevice,
  onDuplicateOffset,
  onStartCircuitBrush,
  onStartSwitchLink,
  onSelectSameType,
  onSelectSameCircuit,
  onIsolateLayer,
  onUnisolateLayers,
  onLockLayer,
  onMoveDeviceToActiveLayer,
  onOpenLayerManager,
  onDeleteDevice,
  onRestoreDevice,
  onPlaceHere,
  onStartArray,
  onStartMeasure,
  onDropClearance,
  onRelocateAnchorHere,
  onResetLayers,
  onClearSelection,
}: CadContextMenuProps) {
  const isEl = uiLang === 'el'
  const menuRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    if (!target) return
    const onDown = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        onClose()
      }
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    const onScroll = () => onClose()
    window.addEventListener('mousedown', onDown)
    window.addEventListener('keydown', onKey)
    window.addEventListener('scroll', onScroll, true)
    return () => {
      window.removeEventListener('mousedown', onDown)
      window.removeEventListener('keydown', onKey)
      window.removeEventListener('scroll', onScroll, true)
    }
  }, [target, onClose])

  if (!target) return null

  const vw = typeof window !== 'undefined' ? window.innerWidth : 1280
  const vh = typeof window !== 'undefined' ? window.innerHeight : 800
  const estW = 248
  const estH = target.deviceId ? 420 : 290
  const left = Math.max(8, Math.min(target.clientX, vw - estW - 8))
  const top = Math.max(8, Math.min(target.clientY, vh - estH - 8))

  const run = (fn: () => void) => {
    fn()
    onClose()
  }

  return (
    <div
      ref={menuRef}
      id="cadContextMenu"
      className="cad-ctx-menu"
      role="menu"
      tabIndex={-1}
      style={{ left: `${left}px`, top: `${top}px` }}
      onContextMenu={(e) => e.preventDefault()}
    >
      <div className="cad-ctx-hdr">
        <span className="cad-ctx-title">
          {target.deviceId
            ? target.deviceLabel || target.deviceId
            : isEl
              ? 'Κάτοψη CAD'
              : 'Floorplan Canvas'}
        </span>
        <span className="cad-ctx-coords mono">
          {target.xMm}, {target.yMm}
        </span>
      </div>

      {target.deviceId ? (
        <>
          <button
            type="button"
            className="cad-ctx-item"
            role="menuitem"
            onClick={() => run(() => onInspectDevice(target.deviceId!))}
          >
            <IconCursorSelect size={13} />
            <span>{isEl ? 'Επιθεώρηση Ιδιοτήτων' : 'Inspect Properties'}</span>
            <kbd>V</kbd>
          </button>
          {onRenameDevice && (
            <button
              type="button"
              className="cad-ctx-item"
              role="menuitem"
              data-ctx-action="rename-device"
              onClick={() => run(() => onRenameDevice(target.deviceId!))}
            >
              <span style={{ width: 13, textAlign: 'center', fontSize: '11px' }}>✎</span>
              <span>{isEl ? 'Μετονομασία Στοιχείου…' : 'Rename Item…'}</span>
            </button>
          )}
          <button
            type="button"
            className="cad-ctx-item"
            role="menuitem"
            onClick={() => run(() => onMoveDevice(target.deviceId!))}
          >
            <IconMoveAxes size={13} />
            <span>{isEl ? 'Μετακίνηση' : 'Move Device'}</span>
            <kbd>M</kbd>
          </button>
          <button
            type="button"
            className="cad-ctx-item"
            role="menuitem"
            onClick={() => run(() => onCopyDevice(target.deviceId!))}
          >
            <IconCopyClone size={13} />
            <span>{isEl ? 'Αντιγραφή / Κλώνος' : 'Copy / Stamp Clones'}</span>
            <kbd>C</kbd>
          </button>
          <button
            type="button"
            className="cad-ctx-item"
            role="menuitem"
            onClick={() => run(() => onDuplicateOffset(target.deviceId!, 300, 0))}
          >
            <IconCopyClone size={13} />
            <span>{isEl ? 'Διπλασιασμός +300 mm δεξιά' : 'Duplicate +300 mm Right'}</span>
          </button>
          {onRotateDevice && (
            <>
              <div className="cad-ctx-sep" />
              <button
                type="button"
                className="cad-ctx-item"
                role="menuitem"
                onClick={() => run(() => onRotateDevice(target.deviceId!, -90))}
              >
                <IconRotateCw size={13} />
                <span>{isEl ? 'Περιστροφή +90° Δεξιά' : 'Rotate 90° CW'}</span>
                <kbd>E</kbd>
              </button>
              <button
                type="button"
                className="cad-ctx-item"
                role="menuitem"
                onClick={() => run(() => onRotateDevice(target.deviceId!, 90))}
              >
                <IconRotateCcw size={13} />
                <span>{isEl ? 'Περιστροφή 90° Αριστερά' : 'Rotate 90° CCW'}</span>
                <kbd>Q</kbd>
              </button>
              <button
                type="button"
                className="cad-ctx-item"
                role="menuitem"
                onClick={() => run(() => onRotateDevice(target.deviceId!, 180))}
              >
                <IconFlip180 size={13} />
                <span>{isEl ? 'Αναστροφή 180°' : 'Flip 180°'}</span>
                <kbd>F</kbd>
              </button>
              {onAutoOrientDevice && (
                <button
                  type="button"
                  className="cad-ctx-item"
                  role="menuitem"
                  onClick={() => run(() => onAutoOrientDevice(target.deviceId!))}
                >
                  <IconSnapMagnet size={13} />
                  <span>{isEl ? 'Αυτόματος Προσανατ. σε Τοίχο' : 'Auto-Orient to Wall'}</span>
                  <kbd>O</kbd>
                </button>
              )}
            </>
          )}
          <div className="cad-ctx-sep" />
          <button
            type="button"
            className="cad-ctx-item"
            role="menuitem"
            onClick={() => run(() => onStartCircuitBrush(target.circuitId ?? null))}
          >
            <IconCircuitBrush size={13} />
            <span>
              {target.circuitId
                ? isEl
                  ? `Εκχώρηση Κυκλ. (${target.circuitId})`
                  : `Paint Circuit (${target.circuitId})`
                : isEl
                  ? 'Εκχώρηση Κυκλώματος…'
                  : 'Assign Circuit…'}
            </span>
            <kbd>K</kbd>
          </button>
          <button
            type="button"
            className="cad-ctx-item"
            role="menuitem"
            onClick={() => run(() => onStartSwitchLink(target.deviceId!))}
          >
            <IconSwitchLink size={13} />
            <span>{isEl ? 'Σύνδεση Ομάδας Διακόπτη' : 'Link Switch Group'}</span>
            <kbd>L</kbd>
          </button>
          {target.deviceType && (
            <button
              type="button"
              className="cad-ctx-item"
              role="menuitem"
              onClick={() => run(() => onSelectSameType(target.deviceType!))}
            >
              <IconArrayGrid size={13} />
              <span>{isEl ? 'Επιλογή Όλων Ίδιου Τύπου' : 'Select All Same Type'}</span>
            </button>
          )}
          {target.circuitId && (
            <button
              type="button"
              className="cad-ctx-item"
              role="menuitem"
              onClick={() => run(() => onSelectSameCircuit(target.circuitId!))}
            >
              <IconLayers size={13} />
              <span>
                {isEl
                  ? `Επιλογή Κυκλώματος ${target.circuitId}`
                  : `Select Circuit ${target.circuitId}`}
              </span>
            </button>
          )}
          {target.layerId && (onIsolateLayer || onLockLayer || onMoveDeviceToActiveLayer) && (
            <>
              <div className="cad-ctx-sep" />
              {onIsolateLayer && (
                <button
                  type="button"
                  className="cad-ctx-item"
                  role="menuitem"
                  onClick={() => run(() => onIsolateLayer(target.layerId!))}
                >
                  <IconIsolate size={13} />
                  <span>{isEl ? 'Απομόνωση Επιπέδου (LAYISO)' : 'Isolate Device Layer'}</span>
                </button>
              )}
              {onLockLayer && (
                <button
                  type="button"
                  className="cad-ctx-item"
                  role="menuitem"
                  onClick={() => run(() => onLockLayer(target.layerId!))}
                >
                  <IconLock size={13} />
                  <span>{isEl ? 'Κλείδωμα Επιπέδου' : 'Lock Device Layer'}</span>
                </button>
              )}
              {onMoveDeviceToActiveLayer &&
                activeLayerId !== 'auto' &&
                activeLayerCode &&
                activeLayerId !== target.layerId && (
                  <button
                    type="button"
                    className="cad-ctx-item"
                    role="menuitem"
                    onClick={() => run(() => onMoveDeviceToActiveLayer(target.deviceId!))}
                  >
                    <IconLayers size={13} />
                    <span>
                      {isEl
                        ? `Μεταφορά στο ${activeLayerCode}`
                        : `Move to Layer ${activeLayerCode}`}
                    </span>
                  </button>
                )}
            </>
          )}
          <div className="cad-ctx-sep" />
          {target.isDeleted ? (
            <button
              type="button"
              className="cad-ctx-item is-ok"
              role="menuitem"
              onClick={() => run(() => onRestoreDevice(target.deviceId!))}
            >
              <IconRestore size={13} />
              <span>{isEl ? 'Επαναφορά Συσκευής' : 'Restore Device'}</span>
            </button>
          ) : (
            <button
              type="button"
              className="cad-ctx-item is-danger"
              role="menuitem"
              onClick={() => run(() => onDeleteDevice(target.deviceId!))}
            >
              <IconEraser size={13} />
              <span>
                {selectedCount > 1 && targetInSelection
                  ? isEl
                    ? `Διαγραφή (${selectedCount})`
                    : `Delete Selected (${selectedCount})`
                  : isEl
                    ? 'Διαγραφή Συσκευής'
                    : 'Delete Device'}
              </span>
              <kbd>Del</kbd>
            </button>
          )}
        </>
      ) : (
        <>
          {onFocusRoom && (target.roomId || focusedRoomId) && (
            <>
              {focusedRoomId && (!target.roomId || target.roomId === focusedRoomId) ? (
                <button
                  type="button"
                  className="cad-ctx-item"
                  role="menuitem"
                  onClick={() => run(() => onFocusRoom(null))}
                >
                  <IconRoomFocus size={13} />
                  <span>{isEl ? 'Έξοδος από Χώρο (Όλοι οι Χώροι)' : 'Exit Room Focus (All Rooms)'}</span>
                </button>
              ) : target.roomId ? (
                <button
                  type="button"
                  className="cad-ctx-item"
                  role="menuitem"
                  onClick={() => run(() => onFocusRoom(target.roomId))}
                >
                  <IconRoomFocus size={13} />
                  <span>{isEl ? 'Εστίαση σε αυτόν τον Χώρο' : 'Focus This Room'}</span>
                </button>
              ) : null}
              <div className="cad-ctx-sep" />
            </>
          )}
          <button
            type="button"
            className="cad-ctx-item"
            role="menuitem"
            onClick={() => run(() => onPlaceHere(target.xMm, target.yMm, target.roomId))}
          >
            <IconStampAdd size={13} />
            <span>{isEl ? 'Τοποθέτηση Συμβόλου Εδώ' : 'Stamp Active Symbol Here'}</span>
            <kbd>A</kbd>
          </button>
          <button
            type="button"
            className="cad-ctx-item"
            role="menuitem"
            onClick={() => run(onStartArray)}
          >
            <IconArrayGrid size={13} />
            <span>{isEl ? 'Σειρά / Πλέγμα Συμβόλων' : 'Row / Grid Array Tool'}</span>
            <kbd>G</kbd>
          </button>
          <div className="cad-ctx-sep" />
          <button
            type="button"
            className="cad-ctx-item"
            role="menuitem"
            onClick={() => run(onStartMeasure)}
          >
            <IconRuler size={13} />
            <span>{isEl ? 'Μέτρηση Απόστασης / Όδευσης' : 'Measure Distance / Route'}</span>
            <kbd>R</kbd>
          </button>
          <button
            type="button"
            className="cad-ctx-item"
            role="menuitem"
            onClick={() => run(() => onDropClearance(target.xMm, target.yMm))}
          >
            <IconClearanceRing size={13} />
            <span>{isEl ? 'Κύκλος Αποκλ. 3.0 m Εδώ' : 'Drop 3.0 m Wet-Zone Ring Here'}</span>
          </button>
          <div className="cad-ctx-sep" />
          <button
            type="button"
            className="cad-ctx-item"
            role="menuitem"
            onClick={() => run(() => onRelocateAnchorHere('db', target.xMm, target.yMm))}
          >
            <IconAnchorPin size={13} />
            <span>{isEl ? 'Μετακίνηση Πίνακα DB1 Εδώ' : 'Move DB1 Main Board Here'}</span>
          </button>
          <button
            type="button"
            className="cad-ctx-item"
            role="menuitem"
            onClick={() => run(() => onRelocateAnchorHere('meter', target.xMm, target.yMm))}
          >
            <IconAnchorPin size={13} />
            <span>{isEl ? 'Μετακίνηση Μετρητή ΑΗΚ Εδώ' : 'Move EAC Meter Cabinet Here'}</span>
          </button>
          <div className="cad-ctx-sep" />
          {isLayerIsolated && onUnisolateLayers && (
            <button
              type="button"
              className="cad-ctx-item is-ok"
              role="menuitem"
              onClick={() => run(onUnisolateLayers)}
            >
              <IconIsolate size={13} />
              <span>{isEl ? 'Επαναφορά Απομόνωσης (LAYUNISO)' : 'Unisolate Layers (LAYUNISO)'}</span>
            </button>
          )}
          {onOpenLayerManager && (
            <button
              type="button"
              className="cad-ctx-item"
              role="menuitem"
              onClick={() => run(onOpenLayerManager)}
            >
              <IconLayers size={13} />
              <span>{isEl ? 'Διαχειριστής Επιπέδων CAD…' : 'Layer Properties Manager…'}</span>
            </button>
          )}
          <button
            type="button"
            className="cad-ctx-item"
            role="menuitem"
            onClick={() => run(onResetLayers)}
          >
            <IconLayers size={13} />
            <span>{isEl ? 'Εμφάνιση Όλων Επιπέδων' : 'Show All CAD Layers'}</span>
          </button>
          {selectedCount > 0 && (
            <button
              type="button"
              className="cad-ctx-item"
              role="menuitem"
              onClick={() => run(onClearSelection)}
            >
              <IconCursorSelect size={13} />
              <span>{isEl ? 'Καθαρισμός Επιλογής' : 'Clear Selection'}</span>
              <kbd>Esc</kbd>
            </button>
          )}
        </>
      )}
    </div>
  )
}
