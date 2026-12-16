import type { ReactNode } from 'react'
import { memo, useEffect, useState } from 'react'
import { countModifiedLayers } from '../cad/layers'
import type { I18nDict } from '../i18n'
import type {
  AnchorTarget,
  AuthSession,
  BenchmarkId,
  CadDrawerMode,
  CadLayerManagerState,
  CadTool,
  CyElecBootstrapConfig,
  DraftingAids,
  PlanSheet,
  WorkbenchTabId,
} from '../types/cyelec'
import {
  IconAnchorPin,
  IconArrayGrid,
  IconAutoSync,
  IconBoq,
  IconBuilding,
  IconChevronDown,
  IconCircuitBrush,
  IconCircuitTable,
  IconCopyClone,
  IconCursorSelect,
  IconDataElv,
  IconDetails,
  IconDinBoard,
  IconDiscard,
  IconEraser,
  IconExportZip,
  IconExternal,
  IconFlip180,
  IconFloorplan,
  IconFolderPlan,
  IconFormStamp,
  IconGridDots,
  IconHandPan,
  IconHelpCircle,
  IconInspector,
  IconLayers,
  IconLuminaire,
  IconLuxHeatmap,
  IconModelTree,
  IconMoveAxes,
  IconOrthoAngle,
  IconPairedSheet,
  IconPowerSocket,
  IconRecalc,
  IconRedo,
  IconRevision,
  IconRiser,
  IconRoofSolar,
  IconRotateCcw,
  IconRotateCw,
  IconRuler,
  IconSelectivity,
  IconShieldCheck,
  IconSiteEarth,
  IconSld,
  IconSnapMagnet,
  IconSplitView,
  IconStampAdd,
  IconStandardsBook,
  IconSupply,
  IconSwitchLink,
  IconSystems,
  IconUndo,
  IconUpload,
  IconUser,
} from './CadIcons'
import { RichTooltip } from './RichTooltip'

export type RibbonTabKey = 'file' | 'design' | 'drawings' | 'tools' | 'verify' | 'help'

interface TopMenuBarProps {
  config: CyElecBootstrapConfig
  dict: I18nDict
  session: AuthSession
  activeProjectLabel: string
  hasUploadedFile: boolean
  hasSolvedUpload?: boolean
  canUndo: boolean
  canRedo: boolean
  pendingCount: number
  isDownloading: boolean
  downloadDisabled: boolean
  primaryButtonText?: string
  primaryDisabled?: boolean
  showInspector?: boolean
  activeRibbonTab?: RibbonTabKey
  onRibbonTabChange?: (tab: RibbonTabKey) => void
  ribbonCollapsed?: boolean
  onToggleRibbonCollapsed?: () => void
  activeTab?: WorkbenchTabId
  planSheet?: PlanSheet
  cadDrawer?: CadDrawerMode
  splitPlanSld?: boolean
  activeTool?: CadTool
  relocateMode?: boolean
  anchorTarget?: AnchorTarget
  anchorLabelMap?: Record<AnchorTarget, string>
  showBlueprintRoomsBtn?: boolean
  hasDeviceSelection?: boolean
  placeAngleDeg?: number | null
  selectedDeviceAngleDeg?: number | null
  selectedDeviceAngleManual?: boolean
  draftingAids?: DraftingAids
  onToggleDraftingAid?: (key: 'gridVisible' | 'snapEnabled' | 'orthoEnabled' | 'osnapEnabled') => void
  autoSyncEnabled?: boolean
  onToggleAutoSync?: () => void
  layerState?: CadLayerManagerState
  layersDockOpen?: boolean
  onToggleLayersDock?: () => void
  onOpenLayerManager?: () => void
  onTriggerUpload: () => void
  onSelectDemo: (id: BenchmarkId) => void
  onClearUpload: () => void
  onNavigate: (tab: WorkbenchTabId) => void
  onOpenPlanSheet: (sheet: PlanSheet) => void
  onOpenCadDrawer: (mode: CadDrawerMode) => void
  onSelectTool: (tool: CadTool) => void
  onStartRelocate: (anchor: AnchorTarget) => void
  onAnchorTargetChange?: (anchor: AnchorTarget) => void
  onToggleRelocateMode?: (next?: boolean) => void
  onOpenBlueprintReview?: () => void
  onToggleSplitPlanSld?: () => void
  onRotateAction?: (deltaDeg: number) => void
  onAutoOrientAction?: () => void
  onToggleInspector?: () => void
  onUndo: () => void
  onRedo: () => void
  onRecalculate: () => void
  onResetOverrides: () => void
  onDownloadZip: () => void
  onOpenHowToUse: () => void
  onOpenAuth: () => void
  onLogout: () => void
}

interface RibbonTileProps {
  id?: string
  icon: ReactNode
  label: string
  sub?: string
  active?: boolean
  disabled?: boolean
  tone?: 'default' | 'accent' | 'warn' | 'danger'
  tipTitle: string
  tipDesc: string
  tipBadge?: string
  ariaLabel?: string
  onClick: () => void
}

function RibbonTile({
  id,
  icon,
  label,
  sub,
  active = false,
  disabled = false,
  tone = 'default',
  tipTitle,
  tipDesc,
  tipBadge,
  ariaLabel,
  onClick,
}: RibbonTileProps) {
  return (
    <RichTooltip title={tipTitle} badge={tipBadge} description={tipDesc} side="bottom">
      <button
        id={id}
        type="button"
        disabled={disabled}
        aria-pressed={active ? true : undefined}
        aria-label={ariaLabel ?? tipTitle}
        className={`rb-tile ${active ? 'is-active' : ''} ${tone !== 'default' ? `tone-${tone}` : ''}`}
        onClick={onClick}
      >
        <span className="rb-tile-ico" aria-hidden="true">
          {icon}
        </span>
        <span className="rb-tile-lbl">{label}</span>
        {sub && <span className="rb-tile-sub mono">{sub}</span>}
      </button>
    </RichTooltip>
  )
}

function RibbonPanel({ title, id, children }: { title: string; id?: string; children: ReactNode }) {
  return (
    <div id={id} className="rb-panel" role="group" aria-label={title}>
      <div className="rb-panel-body">{children}</div>
      <span className="rb-panel-cap">{title}</span>
    </div>
  )
}

function TopMenuBarImpl({
  config,
  dict,
  session,
  activeProjectLabel,
  hasUploadedFile,
  hasSolvedUpload = false,
  canUndo,
  canRedo,
  pendingCount,
  isDownloading,
  downloadDisabled,
  primaryButtonText,
  primaryDisabled = false,
  showInspector = false,
  activeRibbonTab,
  onRibbonTabChange,
  ribbonCollapsed: controlledCollapsed,
  onToggleRibbonCollapsed,
  activeTab = 'drawings',
  planSheet = 'combined',
  cadDrawer = 'none',
  splitPlanSld = false,
  activeTool = 'select',
  relocateMode = false,
  anchorTarget = 'db',
  anchorLabelMap,
  showBlueprintRoomsBtn = false,
  hasDeviceSelection = false,
  placeAngleDeg = null,
  selectedDeviceAngleDeg = null,
  selectedDeviceAngleManual = false,
  draftingAids,
  onToggleDraftingAid,
  autoSyncEnabled = true,
  onToggleAutoSync,
  layerState,
  layersDockOpen = false,
  onToggleLayersDock,
  onOpenLayerManager,
  onTriggerUpload,
  onSelectDemo,
  onClearUpload,
  onNavigate,
  onOpenPlanSheet,
  onOpenCadDrawer,
  onSelectTool,
  onStartRelocate,
  onAnchorTargetChange,
  onToggleRelocateMode,
  onOpenBlueprintReview,
  onToggleSplitPlanSld,
  onRotateAction,
  onAutoOrientAction,
  onToggleInspector,
  onUndo,
  onRedo,
  onRecalculate,
  onResetOverrides,
  onDownloadZip,
  onOpenHowToUse,
  onOpenAuth,
  onLogout,
}: TopMenuBarProps) {
  const isEl = uiLangIsEl(config.uiLang)
  const [internalTab, setInternalTab] = useState<RibbonTabKey>('tools')
  const [internalCollapsed, setInternalCollapsed] = useState<boolean>(false)

  const currentTab = activeRibbonTab ?? internalTab
  const isCollapsed = controlledCollapsed ?? internalCollapsed

  const selectRibbonTab = (next: RibbonTabKey) => {
    if (onRibbonTabChange) onRibbonTabChange(next)
    else setInternalTab(next)
    if (isCollapsed) {
      if (onToggleRibbonCollapsed) onToggleRibbonCollapsed()
      else setInternalCollapsed(false)
    }
  }

  const toggleCollapse = () => {
    if (onToggleRibbonCollapsed) onToggleRibbonCollapsed()
    else setInternalCollapsed((v) => !v)
  }

  // Pressing Escape on a secondary ribbon tab snaps cleanly back to CAD Tools
  useEffect(() => {
    if (currentTab === 'tools') return
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      const tag = (document.activeElement?.tagName || '').toLowerCase()
      if (tag === 'input' || tag === 'textarea' || tag === 'select') return
      if (document.querySelector('.modal-backdrop, #howToUseModal, #authModal')) return
      if (onRibbonTabChange) onRibbonTabChange('tools')
      else setInternalTab('tools')
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [currentTab, onRibbonTabChange])

  const resolvedAnchorLabels: Record<AnchorTarget, string> = anchorLabelMap ?? {
    db: dict.anchorDb,
    meter: dict.anchorMeter,
    earth: dict.anchorEarth,
    telecom: dict.anchorTelecom,
  }

  const needsFirstSolve = hasUploadedFile && !hasSolvedUpload && !primaryDisabled
  const resolvedPrimaryText =
    primaryButtonText ?? (isEl ? 'Επανυπολογισμός' : 'Recalculate Plan')

  const isOrientAuto = hasDeviceSelection ? !selectedDeviceAngleManual : placeAngleDeg === null
  const activeOrientSub = hasDeviceSelection
    ? selectedDeviceAngleDeg !== null
      ? `${Math.round(selectedDeviceAngleDeg)}°`
      : undefined
    : placeAngleDeg !== null
      ? `${Math.round(placeAngleDeg)}°`
      : isEl
        ? 'Τοίχος'
        : 'Wall'

  const activateTool = (tool: CadTool, openPalette = false) => {
    onSelectTool(tool)
    if (openPalette) onOpenCadDrawer('cad')
  }

  const tabs: Array<{ key: RibbonTabKey; label: string }> = [
    { key: 'file', label: isEl ? 'Αρχείο' : 'File' },
    { key: 'design', label: isEl ? 'Μελέτη' : 'Design' },
    { key: 'drawings', label: isEl ? 'Σχέδια' : 'Drawings' },
    { key: 'tools', label: isEl ? 'Εργαλεία CAD' : 'CAD Tools' },
    { key: 'verify', label: isEl ? 'Έλεγχος & BOQ' : 'Verify & Export' },
    { key: 'help', label: isEl ? 'Βοήθεια' : 'Help' },
  ]

  return (
    <div className={`cad-top-chrome ${isCollapsed ? 'is-collapsed' : ''}`}>
      {/* Row 1: AutoCAD / Revit Graphite Title, QAT, Connected Ribbon Tabs & Quick Actions */}
      <div className="app-menubar" role="banner" aria-label={isEl ? 'Κύρια Γραμμή Εφαρμογής' : 'Application Bar'}>
        <div className="menubar-left">
          <button
            type="button"
            className="menubar-brand wb-brand"
            title={dict.appTitle}
            onClick={() => onNavigate('setup')}
          >
            <img src="/logo.png" alt="CyElec" width={17} height={17} />
            <strong>CyElec</strong>
            <span className="menubar-brand-tag">CAD</span>
          </button>

          {/* Quick Access Toolbar (Undo / Redo always 1 click away) */}
          <div className="qat-group" role="group" aria-label={isEl ? 'Γρήγορη Πρόσβαση' : 'Quick Access'}>
            <RichTooltip
              title={dict.undoBtn}
              badge="Ctrl+Z"
              description={isEl ? 'Αναίρεση τελευταίας αλλαγής CAD ή κυκλώματος.' : 'Revert the last CAD or circuit edit.'}
              side="bottom"
            >
              <button
                id="btnUndo"
                type="button"
                className="qat-btn"
                disabled={!canUndo}
                aria-label={dict.undoBtn}
                onClick={onUndo}
              >
                <IconUndo size={13} />
              </button>
            </RichTooltip>
            <RichTooltip
              title={dict.redoBtn}
              badge="Ctrl+Y"
              description={isEl ? 'Επανάληψη αναιρεμένης αλλαγής.' : 'Re-apply the last undone edit.'}
              side="bottom"
            >
              <button
                id="btnRedo"
                type="button"
                className="qat-btn"
                disabled={!canRedo}
                aria-label={dict.redoBtn}
                onClick={onRedo}
              >
                <IconRedo size={13} />
              </button>
            </RichTooltip>
          </div>

          <span className="menubar-sep" aria-hidden="true" />

          {/* Connected AutoCAD / Revit Ribbon Tabs (ZERO dropdown overlays) */}
          <nav className="menubar-menus" role="tablist" aria-label={isEl ? 'Καρτέλες Κορδέλας CAD' : 'CAD Ribbon Tabs'}>
            {tabs.map((t) => {
              const isActive = currentTab === t.key && !isCollapsed
              return (
                <button
                  key={t.key}
                  id={`topMenu_${t.key}`}
                  type="button"
                  role="tab"
                  aria-selected={isActive}
                  aria-controls="cadRibbonDeck"
                  className={`menubar-trigger ${isActive ? 'open' : ''}`}
                  onClick={() => selectRibbonTab(t.key)}
                  onDoubleClick={toggleCollapse}
                >
                  {t.label}
                </button>
              )
            })}
          </nav>
        </div>

        <div className="menubar-right">
          {activeProjectLabel && (
            <button
              id="menubarProjectChip"
              type="button"
              className={`menubar-project-chip ${hasUploadedFile ? 'is-user-plan' : 'is-demo-plan'}`}
              onClick={() => onNavigate('setup')}
              title={
                hasUploadedFile
                  ? isEl
                    ? 'Ενεργό έργο — κλικ για διαχείριση αρχείων'
                    : 'Active uploaded plan — click to manage files'
                  : isEl
                    ? 'Δείγμα έργου — κλικ για μεταφόρτωση κάτοψης'
                    : 'Sample demo — click to upload your own plan'
              }
            >
              <span className="menubar-doc-dot" aria-hidden="true" />
              <span className="menubar-doc-name">{activeProjectLabel}</span>
            </button>
          )}

          <RichTooltip
            title={
              needsFirstSolve
                ? isEl
                  ? 'Δημιουργία Ηλεκτρολογικών Σχεδίων'
                  : 'Generate Electrical Plans'
                : isEl
                  ? 'Επανυπολογισμός Μελέτης'
                  : 'Recalculate Design'
            }
            badge="BS 7671"
            description={
              isEl
                ? 'Εκτελεί τον αλγόριθμο BS 7671 και ενημερώνει όλα τα σχέδια, καλώδια & BOQ.'
                : 'Runs the deterministic BS 7671 solver and refreshes all sheets, sizing & BOQ.'
            }
            side="bottom"
          >
            <button
              id="btnRunSolve"
              type="button"
              className={`menubar-cta ${pendingCount > 0 || needsFirstSolve ? 'has-pending' : ''}`}
              disabled={primaryDisabled}
              onClick={onRecalculate}
            >
              <IconRecalc size={12} />
              <span>{resolvedPrimaryText}</span>
            </button>
          </RichTooltip>

          <RichTooltip
            title={isEl ? 'Εξαγωγή Πακέτου Υποβολής (.ZIP)' : 'Export Submission Pack (.ZIP)'}
            badge="PDF · DXF · XLSX"
            description={
              isEl
                ? 'Κατεβάζει όλα τα σχέδια A3 PDF, .dxf, Excel BOQ & έντυπο ΑΗΚ Η.Μ.Υ. 58.18-1.'
                : 'Downloads all A3 PDFs, editable .dxf, Excel BOQ & EAC Form HMY 58.18-1.'
            }
            side="bottom"
          >
            <button
              id="btnDownloadZip"
              type="button"
              className="menubar-util-btn"
              disabled={downloadDisabled}
              onClick={onDownloadZip}
            >
              <IconExportZip size={12} />
              <span className="menubar-util-lbl">
                {isDownloading ? dict.downloadingZipBtn : 'ZIP'}
              </span>
            </button>
          </RichTooltip>

          {onToggleInspector && (
            <RichTooltip
              title={isEl ? 'Πάνελ Ιδιοτήτων' : 'Properties Inspector'}
              description={
                isEl
                  ? 'Εμφάνιση ή απόκρυψη ιδιοτήτων χώρου, συσκευής & κυκλώματος.'
                  : 'Show or hide the right-hand contextual Properties panel.'
              }
              side="bottom"
            >
              <button
                id="btnToggleInspector"
                type="button"
                className={`menubar-util-btn ${showInspector ? 'is-on' : ''}`}
                aria-pressed={showInspector}
                onClick={onToggleInspector}
              >
                <IconInspector size={12} />
                <span className="menubar-util-lbl">{dict.toggleInspector}</span>
              </button>
            </RichTooltip>
          )}

          <RichTooltip
            title={isEl ? 'Γρήγορος Οδηγός & Συντομεύσεις' : 'Quick Start & Shortcuts'}
            description={
              isEl
                ? 'Σύνοψη 4 βημάτων και συντομεύσεις CAD (V, H, A, G, M, C, X, Q/E/F/O, R).'
                : '4-step workflow overview and CAD shortcuts (V, H, A, G, M, C, X, Q/E/F/O, R).'
            }
            side="bottom"
          >
            <button
              id="btnHowToUse"
              type="button"
              className="qat-btn"
              aria-label={dict.howToUseBtn}
              onClick={onOpenHowToUse}
            >
              <IconHelpCircle size={13} />
            </button>
          </RichTooltip>

          <div id="langSwitch" className="lang-switch" role="group" aria-label="Language">
            <a href="/" className={config.uiLang === 'en' ? 'active' : ''} title="English">
              EN
            </a>
            <a href="/el" className={config.uiLang === 'el' ? 'active' : ''} title="Ελληνικά">
              ΕΛ
            </a>
          </div>

          {session.user ? (
            <button
              id="hdrAccountBtn"
              type="button"
              className="acct-pill"
              onClick={onLogout}
              title={session.user.email}
            >
              <IconUser size={12} />
              <span>
                {session.user.display_name || session.user.email} ({dict.signOut})
              </span>
            </button>
          ) : (
            <button id="hdrAccountBtn" type="button" className="acct-pill" onClick={onOpenAuth}>
              <IconUser size={12} />
              <span>{dict.signInRegister}</span>
            </button>
          )}

          <button
            id="btnToggleRibbon"
            type="button"
            className={`qat-btn rb-collapse-btn ${isCollapsed ? 'is-min' : ''}`}
            aria-expanded={!isCollapsed}
            aria-controls="cadRibbonDeck"
            title={
              isCollapsed
                ? isEl
                  ? 'Εμφάνιση κορδέλας εργαλείων'
                  : 'Expand CAD Ribbon'
                : isEl
                  ? 'Ελαχιστοποίηση κορδέλας για μεγαλύτερη κάτοψη'
                  : 'Minimize Ribbon for maximum drawing space'
            }
            onClick={toggleCollapse}
          >
            <IconChevronDown size={12} />
          </button>
        </div>
      </div>

      {/* Row 2: Docked AutoCAD / Revit Horizontal Ribbon Deck with Vertical Icon-Over-Label Tiles */}
      {!isCollapsed && (
        <div
          id="cadRibbonDeck"
          className="cad-ribbon-deck"
          role="tabpanel"
          aria-labelledby={`topMenu_${currentTab}`}
          data-ribbon-tab={currentTab}
        >
          {currentTab === 'tools' && (
            <div className="rb-deck-row" id="cadToolStrip" role="toolbar" aria-label={isEl ? 'Εργαλεία CAD' : 'CAD Drafting Tools'}>
              <RibbonPanel title={isEl ? 'Επιλογή' : 'Select'}>
                <RibbonTile
                  id="cadToolSelect"
                  icon={<IconCursorSelect size={18} />}
                  label={isEl ? 'Επιλογή' : 'Select'}
                  active={activeTab === 'drawings' && activeTool === 'select' && !relocateMode}
                  tipTitle={dict.toolSelect}
                  tipBadge="V"
                  tipDesc={
                    isEl
                      ? 'Κλικ για ιδιότητες, Shift+κλικ ή Shift+πλαίσιο για πολλαπλή επιλογή, βελάκια για μετατόπιση.'
                      : 'Click to inspect, Shift+click or Shift+drag box to multi-select, arrow keys to nudge.'
                  }
                  onClick={() => activateTool('select')}
                />
                <RibbonTile
                  id="cadToolPan"
                  icon={<IconHandPan size={18} />}
                  label={isEl ? 'Χέρι' : 'Pan'}
                  active={activeTab === 'drawings' && activeTool === 'pan' && !relocateMode}
                  tipTitle={dict.toolPan}
                  tipBadge="H / Space"
                  tipDesc={
                    isEl
                      ? 'Κύλιση τροχού για ζουμ (50%–600%) και σύρσιμο για μετατόπιση.'
                      : 'Scroll mouse wheel to zoom (50%–600%); drag to pan (or hold Space in any tool).'
                  }
                  onClick={() => activateTool('pan')}
                />
              </RibbonPanel>

              <span className="rb-sep" aria-hidden="true" />

              <RibbonPanel title={isEl ? 'Σχεδίαση' : 'Draft'}>
                <RibbonTile
                  id="cadToolPlace"
                  icon={<IconStampAdd size={18} />}
                  label={isEl ? 'Προσθήκη' : 'Add'}
                  active={activeTab === 'drawings' && activeTool === 'place'}
                  tipTitle={dict.toolPlace}
                  tipBadge="A"
                  tipDesc={
                    isEl
                      ? 'Παλέτα 42 συμβόλων IEC 60617 με έλξη σε τοίχους (OSNAP) & αυτόματο προσανατολισμό.'
                      : '42-symbol IEC 60617 palette with wall OSNAP & automatic inward wall orientation.'
                  }
                  onClick={() => activateTool('place', true)}
                />
                <RibbonTile
                  id="cadToolArray"
                  icon={<IconArrayGrid size={18} />}
                  label={isEl ? 'Σειρά' : 'Array'}
                  active={activeTab === 'drawings' && activeTool === 'array'}
                  tipTitle={isEl ? 'Σειρά / Πλέγμα Συμβόλων' : 'Linear / Grid Array'}
                  tipBadge="G"
                  tipDesc={
                    isEl
                      ? '2 κλικ για τοποθέτηση N ισαπεχόντων συμβόλων σε ευθεία ή 2D πλέγμα.'
                      : 'Click start & end points to stamp N evenly spaced symbols in a row or 2D grid.'
                  }
                  onClick={() => activateTool('array', true)}
                />
                <RibbonTile
                  id="btnDrawerCad"
                  icon={<IconLayers size={18} />}
                  label={isEl ? 'Σύμβολα' : 'Symbols'}
                  active={activeTab === 'drawings' && cadDrawer === 'cad'}
                  tipTitle={isEl ? 'Παλέτα 42 Συμβόλων IEC & Επίπεδα' : '42 IEC Symbols & Layers Palette'}
                  tipBadge="21+ · 42"
                  tipDesc={
                    isEl
                      ? 'Άνοιγμα/κλείσιμο παλέτας 42 συμβόλων IEC 60617 και γρήγορων επιπέδων CAD.'
                      : 'Toggle searchable 42 IEC 60617 symbol library & quick CAD layer toggles.'
                  }
                  onClick={() => onOpenCadDrawer(cadDrawer === 'cad' ? 'none' : 'cad')}
                />
              </RibbonPanel>

              <span className="rb-sep" aria-hidden="true" />

              <RibbonPanel title={isEl ? 'Τροποπ.' : 'Modify'}>
                <RibbonTile
                  id="cadToolMove"
                  icon={<IconMoveAxes size={18} />}
                  label={isEl ? 'Μετακ.' : 'Move'}
                  active={activeTab === 'drawings' && activeTool === 'move'}
                  tipTitle={dict.toolMove}
                  tipBadge="M"
                  tipDesc={
                    isEl
                      ? 'Σύρετε ή κάντε κλικ στη νέα θέση· τα σύμβολα προσανατολίζονται αυτόματα στον τοίχο.'
                      : 'Drag or click target point; auto-oriented symbols snap inward to the new wall.'
                  }
                  onClick={() => activateTool('move')}
                />
                <RibbonTile
                  id="cadToolCopy"
                  icon={<IconCopyClone size={18} />}
                  label={isEl ? 'Αντιγρ.' : 'Copy'}
                  active={activeTab === 'drawings' && activeTool === 'copy'}
                  tipTitle={isEl ? 'Αντιγραφή / Κλωνοποίηση (CO)' : 'Copy / Stamp Clones (CO)'}
                  tipBadge="C"
                  tipDesc={
                    isEl
                      ? 'Επιλέξτε συσκευή και κάντε κλικ για αλλεπάλληλα αντίγραφα με ίδιο κύκλωμα & ύψος.'
                      : 'Pick a source device and click repeatedly to stamp clones with matching circuit & AFFL.'
                  }
                  onClick={() => activateTool('copy')}
                />
                <RibbonTile
                  id="cadToolErase"
                  icon={<IconEraser size={18} />}
                  label={isEl ? 'Σβήσ.' : 'Erase'}
                  active={activeTab === 'drawings' && activeTool === 'erase'}
                  tone={activeTool === 'erase' ? 'danger' : 'default'}
                  tipTitle={isEl ? 'Διαγραφή / Επαναφορά' : 'Erase / Restore Device'}
                  tipBadge="X / Del"
                  tipDesc={
                    isEl
                      ? 'Κλικ σε συσκευή για άμεση διαγραφή (με αυτόματο επανυπολογισμό). Ctrl+Z για αναίρεση.'
                      : 'Click a device to remove it immediately (auto-recalculates). Ctrl+Z to restore.'
                  }
                  onClick={() => activateTool('erase')}
                />
              </RibbonPanel>

              <span className="rb-sep" aria-hidden="true" />

              <RibbonPanel title={isEl ? 'Γωνία' : 'Orient'}>
                <RibbonTile
                  id="rbRotAuto"
                  icon={<IconSnapMagnet size={17} />}
                  label={isEl ? 'Αυτ.' : 'Auto'}
                  sub={activeOrientSub}
                  active={isOrientAuto}
                  disabled={!onAutoOrientAction}
                  tipTitle={isEl ? 'Αυτόματος Προσανατολισμός Τοίχου' : 'Auto-Orient to Nearest Wall'}
                  tipBadge="O"
                  tipDesc={
                    hasDeviceSelection
                      ? isEl
                        ? 'Επαναφέρει τα επιλεγμένα σύμβολα κάθετα στον πλησιέστερο εσωτερικό τοίχο.'
                        : 'Resets selected symbol(s) perpendicular to the nearest host wall facing inward.'
                      : isEl
                        ? 'Κάθε νέο σύμβολο προσανατολίζεται αυτόματα προς το εσωτερικό του χώρου.'
                        : 'New symbols automatically orient perpendicular to the host wall facing inward.'
                  }
                  onClick={() => onAutoOrientAction?.()}
                />
                <RibbonTile
                  id="rbRotCcw"
                  icon={<IconRotateCcw size={17} />}
                  label={isEl ? 'Αρ. 90°' : '90° CCW'}
                  disabled={!onRotateAction}
                  tipTitle={isEl ? 'Περιστροφή 90° Αριστερά' : 'Rotate 90° CCW'}
                  tipBadge="Q · ⇧Q 45°"
                  tipDesc={
                    isEl
                      ? 'Περιστρέφει την επιλογή (ή τη γωνία τοποθέτησης) κατά +90° (Shift+Q για +45°).'
                      : 'Rotate selected device(s) or next placement angle by +90° CCW (Shift+Q for +45°).'
                  }
                  onClick={() => onRotateAction?.(90)}
                />
                <RibbonTile
                  id="rbRotCw"
                  icon={<IconRotateCw size={17} />}
                  label={isEl ? 'Δεξ. 90°' : '90° CW'}
                  disabled={!onRotateAction}
                  tipTitle={isEl ? 'Περιστροφή 90° Δεξιά' : 'Rotate 90° CW'}
                  tipBadge="E · ⇧E 45°"
                  tipDesc={
                    isEl
                      ? 'Περιστρέφει την επιλογή (ή τη γωνία τοποθέτησης) κατά −90° (Shift+E για −45°).'
                      : 'Rotate selected device(s) or next placement angle by −90° CW (Shift+E for −45°).'
                  }
                  onClick={() => onRotateAction?.(-90)}
                />
                <RibbonTile
                  id="rbRotFlip"
                  icon={<IconFlip180 size={17} />}
                  label={isEl ? '180°' : 'Flip'}
                  disabled={!onRotateAction}
                  tipTitle={isEl ? 'Αναστροφή 180°' : 'Flip 180°'}
                  tipBadge="F"
                  tipDesc={
                    isEl
                      ? 'Αντιστρέφει τη φορά του συμβόλου κατά 180°.'
                      : 'Flip symbol facing direction by 180°.'
                  }
                  onClick={() => onRotateAction?.(180)}
                />
              </RibbonPanel>

              <span className="rb-sep" aria-hidden="true" />

              <RibbonPanel title={isEl ? 'Όδευση' : 'Wiring'}>
                <RibbonTile
                  id="cadToolCircuitBrush"
                  icon={<IconCircuitBrush size={18} />}
                  label={isEl ? 'Κύκλ.' : 'Circuit'}
                  active={activeTab === 'drawings' && activeTool === 'circuit_brush'}
                  tipTitle={isEl ? 'Πινέλο Ανάθεσης Κυκλώματος' : 'Assign Circuit Brush'}
                  tipBadge="K"
                  tipDesc={
                    isEl
                      ? 'Κλικ σε συσκευές για γρήγορη ανάθεση στο επιλεγμένο κύκλωμα (Alt+κλικ δειγματοληψία).'
                      : 'Click devices to assign to target circuit (Alt+click any device to sample its circuit).'
                  }
                  onClick={() => activateTool('circuit_brush')}
                />
                <RibbonTile
                  id="cadToolSwitchLink"
                  icon={<IconSwitchLink size={18} />}
                  label={isEl ? 'Διακ.' : 'Switch'}
                  active={activeTab === 'drawings' && activeTool === 'switch_link'}
                  tipTitle={isEl ? 'Σύνδεση Ομάδας Διακοπτών' : 'Link Switch Group'}
                  tipBadge="L"
                  tipDesc={
                    isEl
                      ? 'Κλικ σε διακόπτες & φωτιστικά για ομαδοποίηση (a, b, c…) και σχεδίαση τόξων.'
                      : 'Click switches & luminaires to bind them into lighting group a, b, c… with switch arcs.'
                  }
                  onClick={() => activateTool('switch_link')}
                />
                <RibbonTile
                  id="cadToolMeasure"
                  icon={<IconRuler size={18} />}
                  label={isEl ? 'Μέτρ.' : 'Ruler'}
                  active={activeTab === 'drawings' && activeTool === 'measure'}
                  tipTitle={dict.toolMeasure}
                  tipBadge="R"
                  tipDesc={
                    isEl
                      ? 'Απόσταση 2 σημείων, πολυγωνική όδευση καλωδίου (m) ή κύκλος λουτρού 3.0 m.'
                      : '2-point distance (+pin), polyline cable run (m), or 3.0 m / 2.5 m wet-zone ring.'
                  }
                  onClick={() => activateTool('measure')}
                />
              </RibbonPanel>

              <span className="rb-sep" aria-hidden="true" />

              <RibbonPanel title={isEl ? 'Κύρια Σημ.' : 'Anchors'}>
                <div className="rb-stack rb-anchor-stack">
                  <select
                    id="anchorTargetSel"
                    className="select rb-anchor-sel"
                    value={anchorTarget}
                    aria-label={isEl ? 'Επιλογή σημείου μετακίνησης' : 'Relocate anchor target'}
                    onChange={(e) => {
                      const val = e.target.value as AnchorTarget
                      if (onAnchorTargetChange) onAnchorTargetChange(val)
                      else onStartRelocate(val)
                    }}
                  >
                    <option value="db">{dict.anchorDb}</option>
                    <option value="meter">{dict.anchorMeter}</option>
                    <option value="earth">{dict.anchorEarth}</option>
                    <option value="telecom">{dict.anchorTelecom}</option>
                  </select>
                  <RichTooltip
                    title={isEl ? 'Μετακίνηση Κύριου Σημείου' : 'Relocate Key Building Anchor'}
                    badge={isEl ? 'ΑΥΤΟΜ. ΟΔΕΥΣΗ' : 'AUTO-ROUTE'}
                    description={
                      isEl
                        ? 'Κάντε κλικ και επιλέξτε νέα θέση στην κάτοψη. Όλα τα καλώδια & πτώσεις τάσης ενημερώνονται αυτόματα.'
                        : 'Arm and click a new spot on the plan. Home-run cable lengths & voltage drops update automatically.'
                    }
                    side="bottom"
                  >
                    <button
                      id="btnDbMode"
                      type="button"
                      className={`rb-mini-btn ${relocateMode ? 'is-active' : ''}`}
                      onClick={() => {
                        if (onToggleRelocateMode) {
                          const nextArm = !relocateMode
                          onSelectTool('select')
                          onToggleRelocateMode(nextArm)
                        } else {
                          onStartRelocate(anchorTarget)
                        }
                      }}
                    >
                      <IconAnchorPin size={11} />
                      <span>
                        {relocateMode
                          ? `${dict.relocateCancel}: ${resolvedAnchorLabels[anchorTarget]}`
                          : anchorTarget === 'db'
                            ? dict.relocateDbBtn
                            : isEl
                              ? `Μετακίνηση: ${resolvedAnchorLabels[anchorTarget]}`
                              : `Move ${resolvedAnchorLabels[anchorTarget]}`}
                      </span>
                    </button>
                  </RichTooltip>
                </div>
                {showBlueprintRoomsBtn && onOpenBlueprintReview && (
                  <RibbonTile
                    id="btnEditBlueprintRoomsFromPlan"
                    icon={<IconBuilding size={17} />}
                    label={isEl ? 'Χώροι' : 'Rooms'}
                    tipTitle={isEl ? 'Επεξεργασία Χώρων Κάτοψης' : 'Edit Traced Blueprint Rooms'}
                    tipDesc={
                      isEl
                        ? 'Άνοιγμα επιβεβαίωσης OCR/ιχνηλάτησης δωματίων.'
                        : 'Re-open scanned PDF room tracer & labels review.'
                    }
                    onClick={onOpenBlueprintReview}
                  />
                )}
              </RibbonPanel>

              <span className="rb-sep" aria-hidden="true" />

              <RibbonPanel title={isEl ? 'Ακρίβεια' : 'Precision'}>
                <div className="rb-prec-grid">
                  <button
                    type="button"
                    className={`rb-mini-btn ${autoSyncEnabled ? 'is-auto-on' : ''}`}
                    aria-pressed={autoSyncEnabled}
                    title={
                      isEl
                        ? 'Αυτόματος ζωντανός επανυπολογισμός μετά από κάθε αλλαγή CAD'
                        : 'Automatic live recalculation on every CAD edit'
                    }
                    onClick={() => onToggleAutoSync?.()}
                  >
                    <IconAutoSync size={11} />
                    <span>{isEl ? 'ΑΥΤ.' : 'AUTO'}</span>
                  </button>
                  <button
                    type="button"
                    className={`rb-mini-btn ${draftingAids?.osnapEnabled ? 'is-active' : ''}`}
                    aria-pressed={Boolean(draftingAids?.osnapEnabled)}
                    title={isEl ? 'Έλξη σε τοίχους & γωνίες (F3)' : 'Wall & corner OSNAP (F3)'}
                    onClick={() => onToggleDraftingAid?.('osnapEnabled')}
                  >
                    <IconSnapMagnet size={11} />
                    <span>OSNAP</span>
                  </button>
                  <button
                    type="button"
                    className={`rb-mini-btn ${draftingAids?.orthoEnabled ? 'is-active' : ''}`}
                    aria-pressed={Boolean(draftingAids?.orthoEnabled)}
                    title={isEl ? 'Ορθογωνικό κλείδωμα 0°/90° (F8)' : 'Ortho 0°/90° lock (F8)'}
                    onClick={() => onToggleDraftingAid?.('orthoEnabled')}
                  >
                    <IconOrthoAngle size={11} />
                    <span>ORTHO</span>
                  </button>
                  <button
                    type="button"
                    className={`rb-mini-btn ${draftingAids?.gridVisible ? 'is-active' : ''}`}
                    aria-pressed={Boolean(draftingAids?.gridVisible)}
                    title={isEl ? 'Μετρικό πλέγμα σχεδίασης (F7)' : 'Metric drafting grid (F7)'}
                    onClick={() => onToggleDraftingAid?.('gridVisible')}
                  >
                    <IconGridDots size={11} />
                    <span>GRID</span>
                  </button>
                </div>
              </RibbonPanel>

              <span className="rb-sep" aria-hidden="true" />

              <RibbonPanel title={isEl ? 'Προβολή' : 'Panels'}>
                <RibbonTile
                  id="btnToggleLayersSide"
                  icon={<IconLayers size={18} />}
                  label={isEl ? 'Επίπεδα' : 'Layers'}
                  sub={
                    layerState
                      ? (() => {
                          const mod = countModifiedLayers(layerState)
                          return mod > 0 ? `${mod} mod` : `${layerState.layers.length}`
                        })()
                      : undefined
                  }
                  active={activeTab === 'drawings' && layersDockOpen}
                  tipTitle={isEl ? 'Πλαϊνό Πάνελ Επιπέδων CAD' : 'CAD Layers Side Panel'}
                  tipBadge="ISO 13567"
                  tipDesc={
                    isEl
                      ? 'Άνοιγμα ή κλείσιμο του πλαϊνού πάνελ επιπέδων (ορατότητα, κλείδωμα, απομόνωση, διαφάνεια, προσαρμοσμένα επίπεδα).'
                      : 'Show or hide the docked side Layers panel (visibility, lock, isolate, opacity, colors & custom layers).'
                  }
                  onClick={() => {
                    if (onToggleLayersDock) onToggleLayersDock()
                    else onOpenLayerManager?.()
                  }}
                />
                <RibbonTile
                  id="btnDrawerTree"
                  icon={<IconModelTree size={18} />}
                  label={dict.railTree}
                  active={activeTab === 'drawings' && cadDrawer === 'tree'}
                  tipTitle={isEl ? 'Δέντρο Χώρων & Κυκλωμάτων' : 'Model Tree Drawer'}
                  tipBadge={isEl ? 'ΔΕΝΤΡΟ' : 'TREE'}
                  tipDesc={
                    isEl
                      ? 'Άνοιγμα/κλείσιμο δέντρου ορόφων, χώρων, πινάκων και κυκλωμάτων.'
                      : 'Open or close searchable Floors/Rooms & Boards/Circuits tree.'
                  }
                  onClick={() => onOpenCadDrawer(cadDrawer === 'tree' ? 'none' : 'tree')}
                />
                <RibbonTile
                  id="btnSplitPlanSld"
                  icon={<IconSplitView size={18} />}
                  label={isEl ? 'Διπλή SLD' : 'Split SLD'}
                  active={activeTab === 'drawings' && splitPlanSld}
                  tipTitle={isEl ? 'Διπλή Προβολή Κάτοψης + E-201' : 'Split View: Floorplan + E-201 SLD'}
                  tipBadge="E-100 + E-201"
                  tipDesc={
                    isEl
                      ? 'Κάτοψη και Μονογραμμικό E-201 δίπλα-δίπλα με ζωντανή διασύνδεση.'
                      : 'View Floorplan and E-201 Single-Line Diagram side-by-side with cross-highlighting.'
                  }
                  onClick={() => {
                    if (activeTab !== 'drawings') onNavigate('drawings')
                    onToggleSplitPlanSld?.()
                  }}
                />
              </RibbonPanel>
            </div>
          )}

          {currentTab === 'drawings' && (
            <div className="rb-deck-row">
              <RibbonPanel title={isEl ? 'Κατόψεις (E-100 – E-106)' : 'Plans (E-100 – E-106)'}>
                <RibbonTile
                  icon={<IconFloorplan size={18} />}
                  label={isEl ? 'Συνδυασμ.' : 'Combined'}
                  sub="E-100"
                  active={activeTab === 'drawings' && planSheet === 'combined'}
                  tipTitle={isEl ? 'E-100 Συνδυασμένη Κάτοψη' : 'E-100 Combined Layout'}
                  tipDesc={isEl ? 'Φωτισμός, ισχύς, HVAC, ασθενή & υγρές ζώνες.' : 'Lighting, power, HVAC, ELV & wet zones.'}
                  onClick={() => onOpenPlanSheet('combined')}
                />
                <RibbonTile
                  icon={<IconLuminaire size={18} />}
                  label={isEl ? 'Φωτισμός' : 'Lighting'}
                  sub="E-101"
                  active={activeTab === 'drawings' && planSheet === 'lighting'}
                  tipTitle={isEl ? 'E-101 Φωτισμός & Διακόπτες' : 'E-101 Lighting & Switching'}
                  tipDesc={isEl ? 'Φωτιστικά, τόξα διακοπτών & βρόχοι φωτισμού.' : 'Luminaires, switch arcs & lighting loops.'}
                  onClick={() => onOpenPlanSheet('lighting')}
                />
                <RibbonTile
                  icon={<IconLuxHeatmap size={18} />}
                  label={isEl ? 'Χάρτης Lux' : 'Lux Map'}
                  sub="E-101 2D"
                  active={activeTab === 'drawings' && planSheet === 'heatmap'}
                  ariaLabel={
                    isEl ? 'E-101 Χάρτης Φωτισμού 2D (Lux)' : 'E-101 2D Photometric Lux Heatmap'
                  }
                  tipTitle={
                    isEl ? 'E-101 Χάρτης Φωτισμού 2D (Lux)' : 'E-101 2D Photometric Lux Heatmap'
                  }
                  tipDesc={
                    isEl ? 'Κατανομή φωτεινότητας EN 12464-1 (50–500+ lx).' : 'EN 12464-1 illuminance grid (50–500+ lx).'
                  }
                  onClick={() => onOpenPlanSheet('heatmap')}
                />
                <RibbonTile
                  icon={<IconPowerSocket size={18} />}
                  label={isEl ? 'Ισχύς' : 'Power'}
                  sub="E-102"
                  active={activeTab === 'drawings' && planSheet === 'power'}
                  tipTitle={isEl ? 'E-102 Ισχύς & Κλιματισμός' : 'E-102 Power & HVAC Layout'}
                  tipDesc={
                    isEl ? 'Ρευματοδότες 13A, συσκευές & αποζεύκτες A/C.' : '13A sockets, appliances & A/C isolators.'
                  }
                  onClick={() => onOpenPlanSheet('power')}
                />
                <RibbonTile
                  icon={<IconDataElv size={18} />}
                  label={isEl ? 'Ασθενή' : 'ELV / Fire'}
                  sub="E-103"
                  active={activeTab === 'drawings' && planSheet === 'elv'}
                  tipTitle={isEl ? 'E-103 Ασθενή & Πυρανίχνευση' : 'E-103 ELV, Data & Fire Safety'}
                  tipDesc={isEl ? 'RJ45 Cat6, Wi-Fi, ανιχνευτές καπνού & θυροτηλ.' : 'Data, Wi-Fi APs, BS 5839 fire & intercom.'}
                  onClick={() => onOpenPlanSheet('elv')}
                />
                <RibbonTile
                  icon={<IconSiteEarth size={18} />}
                  label={isEl ? 'Χωροταξ.' : 'Site Plan'}
                  sub="E-104"
                  active={activeTab === 'site'}
                  tipTitle={isEl ? 'E-104 Χωροταξικό & Γείωση' : 'E-104 Site & Earthing Plan'}
                  tipDesc={isEl ? 'Υπόγεια παροχή ΑΗΚ, φρεάτιο TT & εξωτερικά.' : 'Incoming trench, TT earth pit & externals.'}
                  onClick={() => onNavigate('site')}
                />
                <RibbonTile
                  icon={<IconPairedSheet size={18} />}
                  label={isEl ? 'Διπλό Φ+Ι' : 'Pair L+P'}
                  sub="E-105"
                  active={activeTab === 'drawings' && planSheet === 'paired_lp'}
                  tipTitle={isEl ? 'E-105 Διπλό A3 (Φωτισμός + Ισχύς)' : 'E-105 Paired A3 (Lighting + Power)'}
                  tipDesc={isEl ? 'E-101 & E-102 δίπλα-δίπλα σε ένα φύλλο A3.' : 'Side-by-side full-colour E-101 & E-102 A3.'}
                  onClick={() => onOpenPlanSheet('paired_lp')}
                />
                <RibbonTile
                  icon={<IconRoofSolar size={18} />}
                  label={isEl ? 'Δώμα/ΦΒ' : 'Roof / PV'}
                  sub="E-106"
                  active={activeTab === 'drawings' && planSheet === 'roof_solar'}
                  tipTitle={isEl ? 'E-106 Δώμα, Ηλιακά & Ντεπόζιτα' : 'E-106 Roof, Solar Tanks & PV Plan'}
                  tipDesc={isEl ? 'Ηλιακά ανά διαμέρισμα (P/WH, P/PP) & DB-ROOF.' : 'Solar tanks (P/WH, P/PP), PV & DB-ROOF.'}
                  onClick={() => onOpenPlanSheet('roof_solar')}
                />
              </RibbonPanel>

              <span className="rb-sep" aria-hidden="true" />

              <RibbonPanel title={isEl ? 'Διαγράμματα (E-201 – E-301)' : 'Schematics (E-201 – E-301)'}>
                <RibbonTile
                  icon={<IconSld size={18} />}
                  label={isEl ? 'Μονογραμμ.' : 'SLD'}
                  sub="E-201"
                  active={activeTab === 'sld'}
                  tipTitle={isEl ? 'E-201 Μονογραμμικό Διάγραμμα' : 'E-201 Single-Line Diagram (SLD)'}
                  tipDesc={isEl ? 'Παροχή ΑΗΚ, SPD, ΔΔΕ/RCBO & αναχωρήσεις.' : 'Incoming supply, SPD, RCDs & feeders.'}
                  onClick={() => onNavigate('sld')}
                />
                <RibbonTile
                  icon={<IconRiser size={18} />}
                  label={isEl ? 'Στήλη' : 'Riser'}
                  sub="E-202"
                  active={activeTab === 'riser'}
                  tipTitle={isEl ? 'E-202 Κατακόρυφη Στήλη' : 'E-202 Riser & DB Schedule'}
                  tipDesc={isEl ? 'Κεντρική διανομή & γραμμές υποπινάκων.' : 'Vertical riser & sub-main feeder cables.'}
                  onClick={() => onNavigate('riser')}
                />
                <RibbonTile
                  icon={<IconSelectivity size={18} />}
                  label={isEl ? 'Επιλεκτ. I-t' : 'Curves I-t'}
                  sub="E-203"
                  active={activeTab === 'selectivity'}
                  tipTitle={isEl ? 'E-203 Επιλεκτικότητα I-t' : 'E-203 I-t Selectivity Curves'}
                  tipDesc={isEl ? 'Συντονισμός ασφαλειών & καμπύλες ΔΔΕ.' : 'Breaker & RCD time-current coordination.'}
                  onClick={() => onNavigate('selectivity')}
                />
                <RibbonTile
                  icon={<IconDinBoard size={18} />}
                  label={isEl ? 'Πίνακες DIN' : 'DIN Boards'}
                  sub="E-204"
                  active={activeTab === 'boards'}
                  ariaLabel={
                    isEl ? 'E-204 Όψεις Πινάκων DIN 18mm' : 'E-204 DIN-Rail Board Elevations'
                  }
                  tipTitle={
                    isEl ? 'E-204 Όψεις Πινάκων DIN 18mm' : 'E-204 DIN-Rail Board Elevations'
                  }
                  tipDesc={isEl ? 'Κλίμακα 18 mm & ευρετήριο θύρας πίνακα.' : '18 mm DIN layouts & circuit directory.'}
                  onClick={() => onNavigate('boards')}
                />
                <RibbonTile
                  icon={<IconDetails size={18} />}
                  label={isEl ? 'Λεπτομ.' : 'Details'}
                  sub="E-301"
                  active={activeTab === 'details'}
                  tipTitle={isEl ? 'E-301 Λεπτομέρειες Κατασκευής' : 'E-301 Construction Details & Notes'}
                  tipDesc={isEl ? 'Τυπικές λεπτομέρειες γείωσης & σημειώσεις ΑΗΚ.' : 'Earthing details & Cyprus EAC notes.'}
                  onClick={() => onNavigate('details')}
                />
              </RibbonPanel>

              <span className="rb-sep" aria-hidden="true" />

              <RibbonPanel title={isEl ? 'Παράθυρα' : 'Panels'}>
                <RibbonTile
                  icon={<IconModelTree size={18} />}
                  label={dict.railTree}
                  active={cadDrawer === 'tree'}
                  tipTitle={isEl ? 'Δέντρο Χώρων & Κυκλωμάτων' : 'Model Tree Drawer'}
                  tipDesc={isEl ? 'Όροφοι, χώροι, πίνακες & κυκλώματα.' : 'Floors, rooms, boards & circuits tree.'}
                  onClick={() => onOpenCadDrawer(cadDrawer === 'tree' ? 'none' : 'tree')}
                />
                <RibbonTile
                  icon={<IconLayers size={18} />}
                  label={isEl ? 'Επίπεδα' : 'Layers'}
                  sub="ISO"
                  active={activeTab === 'drawings' && layersDockOpen}
                  tipTitle={isEl ? 'Πλαϊνό Πάνελ Επιπέδων CAD' : 'CAD Layers Side Panel'}
                  tipDesc={
                    isEl
                      ? 'Άνοιγμα/κλείσιμο πλαϊνού πάνελ 21+ επιπέδων ISO, κλείδωμα, απομόνωση, διαφάνεια & εξαγωγή.'
                      : 'Show/hide docked side panel with 21+ ISO layers, lock, isolate, opacity & PDF/SVG/DXF export.'
                  }
                  onClick={() =>
                    onToggleLayersDock
                      ? onToggleLayersDock()
                      : onOpenLayerManager
                        ? onOpenLayerManager()
                        : onOpenCadDrawer(cadDrawer === 'cad' ? 'none' : 'cad')
                  }
                />
                <RibbonTile
                  icon={<IconSplitView size={18} />}
                  label={isEl ? 'Διπλή SLD' : 'Split SLD'}
                  active={splitPlanSld}
                  tipTitle={isEl ? 'Κάτοψη + Μονογραμμικό' : 'Split Plan + E-201 SLD'}
                  tipDesc={isEl ? 'Ταυτόχρονη προβολή με διασύνδεση.' : 'Side-by-side linked view.'}
                  onClick={() => {
                    if (activeTab !== 'drawings') onNavigate('drawings')
                    onToggleSplitPlanSld?.()
                  }}
                />
              </RibbonPanel>
            </div>
          )}

          {currentTab === 'file' && (
            <div className="rb-deck-row">
              <RibbonPanel title={isEl ? 'Εισαγωγή' : 'Import'}>
                <RibbonTile
                  id="menuUploadPlan"
                  icon={<IconUpload size={18} />}
                  label={isEl ? 'Άνοιγμα' : 'Upload Plan'}
                  sub="DWG·IFC·PDF"
                  tone="accent"
                  tipTitle={isEl ? 'Άνοιγμα Κάτοψης...' : 'Upload Architectural Plan...'}
                  tipDesc={isEl ? 'Εισαγωγή .dwg, .dxf, .ifc, διανυσματικού ή σαρωμένου .pdf (OCR).' : 'Import .dwg, .dxf, .ifc, vector or scanned .pdf (OCR).'}
                  onClick={onTriggerUpload}
                />
                <RibbonTile
                  icon={<IconFolderPlan size={18} />}
                  label={isEl ? 'Αρχεία' : 'Files'}
                  active={activeTab === 'setup'}
                  tipTitle={isEl ? 'Διαχείριση Αρχείων & Ορόφων' : 'Files & Sample Projects'}
                  tipDesc={isEl ? 'Πολυώροφα αρχεία, επίπεδα CAD και δείγματα.' : 'Multi-floor files, CAD layers & sample plans.'}
                  onClick={() => onNavigate('setup')}
                />
                {hasUploadedFile && (
                  <RibbonTile
                    icon={<IconDiscard size={18} />}
                    label={isEl ? 'Καθαρ.' : 'Clear Plan'}
                    tone="warn"
                    tipTitle={isEl ? 'Καθαρισμός Αρχείου' : 'Clear Uploaded Plan'}
                    tipDesc={isEl ? 'Επιστροφή σε δείγμα έργου.' : 'Return to sample demo building.'}
                    onClick={onClearUpload}
                  />
                )}
              </RibbonPanel>

              <span className="rb-sep" aria-hidden="true" />

              <RibbonPanel title={isEl ? 'Δείγματα Κύπρου' : 'Cyprus Sample Buildings'}>
                <RibbonTile
                  icon={<IconBuilding size={18} />}
                  label={isEl ? 'Διαμ. 3 Υ/Δ' : '3-Bed Apt'}
                  sub="120 m²"
                  tipTitle={isEl ? 'Διαμέρισμα 3 Υ/Δ (120 m²)' : '3-Bed Cyprus Apartment (120 m²)'}
                  tipDesc={isEl ? 'TT · 3×60A · μονός πίνακας DB1.' : 'Residential TT · 3×60A · single DB1.'}
                  onClick={() => onSelectDemo('apartment_3bed')}
                />
                <RibbonTile
                  icon={<IconBuilding size={18} />}
                  label={isEl ? 'Βίλα Φ/Β+EV' : 'Villa PV+EV'}
                  sub="216 m²"
                  tipTitle={isEl ? 'Μονοκατοικία + Φ/Β & EV (216 m²)' : 'Detached Villa + PV & EV (216 m²)'}
                  tipDesc={isEl ? 'Φ/Β 7.5 kVA (ιδιοκατανάλωση ΑΠΕ) · EV 7.4 kW.' : '7.5 kVA RES own-consumption PV · 7.4 kW EV wallbox.'}
                  onClick={() => onSelectDemo('villa_pv_ev')}
                />
                <RibbonTile
                  icon={<IconBuilding size={18} />}
                  label={isEl ? 'Διώροφη' : '2-Storey'}
                  sub="228 m²"
                  tipTitle={isEl ? 'Διώροφη Κατοικία (228 m²)' : '2-Storey Luxury Villa (228 m²)'}
                  tipDesc={isEl ? 'Πολυώροφη MDB → DB-GF & DB-1F.' : 'Multi-floor MDB → DB-GF & DB-1F.'}
                  onClick={() => onSelectDemo('villa_2storey')}
                />
                <RibbonTile
                  icon={<IconBuilding size={18} />}
                  label={isEl ? 'Πολυκατ.' : 'Apt Block'}
                  sub="336 m²"
                  tipTitle={isEl ? 'Πολυκατοικία Κύπρου (336 m²)' : 'Cyprus Apartment Block (336 m²)'}
                  tipDesc={isEl ? 'Πυλωτή, ανελκυστήρας, DB-COM & DB-EV.' : 'Pilotis, lift, meter bank, DB-COM & DB-EV.'}
                  onClick={() => onSelectDemo('apartment_block_cyprus')}
                />
                <RibbonTile
                  icon={<IconBuilding size={18} />}
                  label={isEl ? 'Γραφείο' : 'Office 200A'}
                  sub="450 m²"
                  tipTitle={isEl ? 'Εμπορικό Γραφείο (450 m²)' : 'Commercial Office (450 m²)'}
                  tipDesc={isEl ? '3×200A CT · BS 5266 / BS 5839.' : '3×200A CT metering · emergency & fire.'}
                  onClick={() => onSelectDemo('commercial_office')}
                />
              </RibbonPanel>

              <span className="rb-sep" aria-hidden="true" />

              <RibbonPanel title={isEl ? 'Cloud & Εξαγωγή' : 'Cloud & Export'}>
                <RibbonTile
                  icon={<IconRevision size={18} />}
                  label={isEl ? 'Αναθεωρήσεις Cloud' : 'Saved Cloud Revisions'}
                  active={activeTab === 'workspace'}
                  tipTitle={isEl ? 'Αναθεωρήσεις Cloud' : 'Saved Cloud Revisions'}
                  tipDesc={isEl ? 'Αποθήκευση στιγμιοτύπων & σύγκριση εκδόσεων.' : 'Save snapshots and compare revisions.'}
                  onClick={() => onNavigate('workspace')}
                />
                <RibbonTile
                  icon={<IconExportZip size={18} />}
                  label={isDownloading ? dict.downloadingZipBtn : isEl ? 'Εξαγωγή ZIP' : 'Export ZIP'}
                  sub="PDF·DXF"
                  disabled={downloadDisabled}
                  tipTitle={isEl ? 'Εξαγωγή Πακέτου ΑΗΚ (.ZIP)' : 'Export EAC Submission Pack (.ZIP)'}
                  tipDesc={isEl ? 'PDF A3, .dxf, Excel BOQ & έντυπο Η.Μ.Υ. 58.18-1.' : 'A3 PDFs, layered .dxf, BOQ & EAC form.'}
                  onClick={onDownloadZip}
                />
              </RibbonPanel>
            </div>
          )}

          {currentTab === 'design' && (
            <div className="rb-deck-row">
              <RibbonPanel title={isEl ? 'Προδιαγραφές Μελέτης' : 'Project Parameters'}>
                <RibbonTile
                  icon={<IconFolderPlan size={18} />}
                  label={isEl ? 'Αρχεία' : 'Files & Plans'}
                  sub="1A"
                  active={activeTab === 'setup'}
                  tipTitle={isEl ? 'Αρχεία & Κατόψεις' : 'Files & Architectural Plans'}
                  tipDesc={isEl ? 'Εισαγωγή σχεδίων, όροφοι & επίπεδα CAD.' : 'Upload CAD/BIM/PDF plans, floors & layer map.'}
                  onClick={() => onNavigate('setup')}
                />
                <RibbonTile
                  icon={<IconSupply size={18} />}
                  label={isEl ? 'Παροχή' : 'Supply'}
                  sub="1B"
                  active={activeTab === 'supply'}
                  tipTitle={isEl ? 'Παροχή & Κανονισμοί' : 'Supply & Standards'}
                  tipDesc={isEl ? 'BS 7671, προφίλ ΑΗΚ, γείωση TT/TN-S, Φ/Β & Cg.' : 'EAC profile, TT/TN-S earthing, PV & Cg.'}
                  onClick={() => onNavigate('supply')}
                />
                <RibbonTile
                  icon={<IconSystems size={18} />}
                  label={isEl ? 'Συστήματα' : 'Systems'}
                  sub="1C"
                  active={activeTab === 'systems'}
                  tipTitle={isEl ? 'Συστήματα Κτιρίου' : 'Building Systems & Boards'}
                  tipDesc={isEl ? 'RCBO/MCB, HVAC, EV, BESS, KNX & ασφάλεια.' : 'RCBO/MCB rails, HVAC, EV, BESS & KNX.'}
                  onClick={() => onNavigate('systems')}
                />
                <RibbonTile
                  icon={<IconFormStamp size={18} />}
                  label={isEl ? 'Έντυπο ΑΗΚ' : 'EAC Form'}
                  sub="HMY 58.18"
                  active={activeTab === 'eac_form'}
                  tipTitle={isEl ? 'Έντυπο ΑΗΚ & Σφραγίδα' : 'EAC Form HMY 58.18-1 & Stamp'}
                  tipDesc={isEl ? 'Στοιχεία ακινήτου, μετρήσεις & πινακίδα ΕΤΕΚ.' : 'Premises metadata, tests & ETEK title block.'}
                  onClick={() => onNavigate('eac_form')}
                />
              </RibbonPanel>

              <span className="rb-sep" aria-hidden="true" />

              <RibbonPanel title={isEl ? 'Επίλυση' : 'Solver'}>
                <RibbonTile
                  icon={<IconRecalc size={18} />}
                  label={isEl ? 'Επίλυση' : 'Recalculate'}
                  tone="accent"
                  disabled={primaryDisabled}
                  tipTitle={isEl ? 'Επανυπολογισμός Μελέτης' : 'Recalculate Design'}
                  tipDesc={isEl ? 'Εκτελεί τον αλγόριθμο BS 7671 με όλες τις αλλαγές.' : 'Re-run BS 7671 solver with latest edits.'}
                  onClick={onRecalculate}
                />
                <RibbonTile
                  icon={<IconDiscard size={18} />}
                  label={isEl ? 'Απόρριψη' : 'Discard'}
                  disabled={pendingCount === 0}
                  tone={pendingCount > 0 ? 'warn' : 'default'}
                  tipTitle={isEl ? 'Απόρριψη Εκκρεμών Αλλαγών' : 'Discard Pending CAD Edits'}
                  tipDesc={isEl ? 'Επαναφορά μη αποθηκευμένων αλλαγών CAD.' : 'Revert unsaved device & circuit edits.'}
                  onClick={onResetOverrides}
                />
              </RibbonPanel>

              <span className="rb-sep" aria-hidden="true" />

              <RibbonPanel title={isEl ? 'Ιστορικό' : 'History'}>
                <RibbonTile
                  icon={<IconUndo size={18} />}
                  label={dict.undoBtn}
                  disabled={!canUndo}
                  tipTitle={dict.undoBtn}
                  tipBadge="Ctrl+Z"
                  tipDesc={isEl ? 'Αναίρεση τελευταίας αλλαγής.' : 'Revert last edit.'}
                  onClick={onUndo}
                />
                <RibbonTile
                  icon={<IconRedo size={18} />}
                  label={dict.redoBtn}
                  disabled={!canRedo}
                  tipTitle={dict.redoBtn}
                  tipBadge="Ctrl+Y"
                  tipDesc={isEl ? 'Επανάληψη αναιρεμένης αλλαγής.' : 'Re-apply last undone edit.'}
                  onClick={onRedo}
                />
              </RibbonPanel>
            </div>
          )}

          {currentTab === 'verify' && (
            <div className="rb-deck-row">
              <RibbonPanel title={isEl ? 'Υπολογισμοί & Έλεγχος' : 'Calculations & Audit'}>
                <RibbonTile
                  icon={<IconCircuitTable size={18} />}
                  label={isEl ? 'Κυκλώματα' : 'Circuits'}
                  sub="BS 7671"
                  active={activeTab === 'circuits'}
                  tipTitle={dict.tabCircuits}
                  tipDesc={isEl ? 'Πίνακας κυκλωμάτων, Ib/In, ΔV% & ισορροπία φάσεων.' : 'Circuit schedule, Ib/In, VD% & phase balance.'}
                  onClick={() => onNavigate('circuits')}
                />
                <RibbonTile
                  icon={<IconSld size={18} />}
                  label={isEl ? 'Μονογραμμ.' : 'SLD'}
                  sub="E-201"
                  active={activeTab === 'sld'}
                  tipTitle={dict.tabSld}
                  tipDesc={isEl ? 'Μονογραμμικό διάγραμμα παροχής & κυκλωμάτων.' : 'Single-line diagram of incoming supply & circuits.'}
                  onClick={() => onNavigate('sld')}
                />
                <RibbonTile
                  icon={<IconRiser size={18} />}
                  label={isEl ? 'Στήλη' : 'Riser'}
                  sub="E-202"
                  active={activeTab === 'riser'}
                  tipTitle={dict.tabRiser}
                  tipDesc={isEl ? 'Κατακόρυφη στήλη & παροχές υποπινάκων.' : 'Vertical riser & sub-main feeder cables.'}
                  onClick={() => onNavigate('riser')}
                />
                <RibbonTile
                  icon={<IconSelectivity size={18} />}
                  label={isEl ? 'Επιλεκτ.' : 'Selectivity'}
                  sub="E-203"
                  active={activeTab === 'selectivity'}
                  tipTitle={dict.tabSelectivity}
                  tipDesc={isEl ? 'Καμπύλες επιλεκτικότητας I-t.' : 'Breaker & RCD time-current curves.'}
                  onClick={() => onNavigate('selectivity')}
                />
                <RibbonTile
                  icon={<IconDinBoard size={18} />}
                  label={isEl ? 'Πίνακες' : 'Boards'}
                  sub="E-204"
                  active={activeTab === 'boards'}
                  tipTitle={dict.tabBoards}
                  tipDesc={isEl ? 'Όψεις ηλεκτρικών πινάκων DIN 18 mm.' : '18 mm DIN-rail board elevations.'}
                  onClick={() => onNavigate('boards')}
                />
                <RibbonTile
                  icon={<IconShieldCheck size={18} />}
                  label={isEl ? 'Έλεγχος' : 'ETEK Audit'}
                  active={activeTab === 'flags'}
                  tipTitle={dict.tabFlags}
                  tipDesc={isEl ? 'Σφάλματα, προειδοποιήσεις & σημειώσεις BS 7671 / ΑΗΚ.' : 'Blockers, warnings & regulatory audit flags.'}
                  onClick={() => onNavigate('flags')}
                />
              </RibbonPanel>

              <span className="rb-sep" aria-hidden="true" />

              <RibbonPanel title={isEl ? 'Κόστος & Υποβολή' : 'Deliverables'}>
                <RibbonTile
                  icon={<IconBoq size={18} />}
                  label={isEl ? 'BOQ (EUR)' : 'BOQ (EUR)'}
                  active={activeTab === 'boq'}
                  tipTitle={dict.tabBoq}
                  tipDesc={isEl ? 'Προμέτρηση EUR (10 ενότητες).' : 'Cyprus EUR tender schedule (SEC 01–10).'}
                  onClick={() => onNavigate('boq')}
                />
                <RibbonTile
                  icon={<IconFormStamp size={18} />}
                  label={isEl ? 'Έντυπο ΑΗΚ' : 'EAC Form'}
                  active={activeTab === 'eac_form'}
                  tipTitle={isEl ? 'Έντυπο ΑΗΚ Η.Μ.Υ. 58.18-1' : 'EAC Form HMY 58.18-1'}
                  tipDesc={isEl ? 'Στοιχεία ακινήτου & πιστοποιητικό καταλληλότητας.' : 'Statutory Cyprus EAC submission form.'}
                  onClick={() => onNavigate('eac_form')}
                />
                <RibbonTile
                  icon={<IconFolderPlan size={18} />}
                  label={isEl ? 'Εξαγωγές' : 'Export Pack'}
                  active={activeTab === 'export'}
                  tipTitle={dict.tabExportPack}
                  tipDesc={isEl ? 'Προεπισκόπηση παραδοτέων & ρυθμίσεις εκτύπωσης.' : 'Inspect deliverables & ISO paper print settings.'}
                  onClick={() => onNavigate('export')}
                />
                <RibbonTile
                  icon={<IconExportZip size={18} />}
                  label={isEl ? 'Λήψη ZIP' : 'Export ZIP'}
                  disabled={downloadDisabled}
                  tone="accent"
                  tipTitle={isEl ? 'Λήψη Πακέτου ZIP' : 'Download Full ZIP Pack'}
                  tipDesc={isEl ? 'PDF A3, .dxf, Excel BOQ & έντυπα ΑΗΚ.' : 'All A3 PDFs, .dxf, Excel BOQ & EAC forms.'}
                  onClick={onDownloadZip}
                />
                <RibbonTile
                  icon={<IconStandardsBook size={18} />}
                  label={isEl ? 'Πρότυπα' : 'Standards'}
                  active={activeTab === 'knowledge'}
                  tipTitle={dict.kbTitle}
                  tipDesc={isEl ? 'Αναζήτηση σε 12 πρότυπα BS 7671 & EN 12464.' : 'Search 12 cited electrical standards & clauses.'}
                  onClick={() => onNavigate('knowledge')}
                />
              </RibbonPanel>
            </div>
          )}

          {currentTab === 'help' && (
            <div className="rb-deck-row">
              <RibbonPanel title={isEl ? 'Τεκμηρίωση' : 'Guidance'}>
                <RibbonTile
                  icon={<IconHelpCircle size={18} />}
                  label={isEl ? 'Οδηγός' : 'How to Use'}
                  tipTitle={isEl ? 'Γρήγορος Οδηγός & Συντομεύσεις' : 'Quick Start & How to Use'}
                  tipDesc={isEl ? 'Ροή 4 βημάτων και συντομεύσεις πληκτρολογίου CAD.' : '4-step workflow tour & CAD keyboard shortcuts.'}
                  onClick={onOpenHowToUse}
                />
                <RibbonTile
                  icon={<IconStandardsBook size={18} />}
                  label={isEl ? 'Κανονισμοί' : 'Standards DB'}
                  active={activeTab === 'knowledge'}
                  tipTitle={isEl ? 'Βάση Κανονισμών' : 'Standards Knowledge Database'}
                  tipDesc={isEl ? '12 τεχνικά πρότυπα με άμεση αναζήτηση.' : '12 cited electrical standards & clauses.'}
                  onClick={() => onNavigate('knowledge')}
                />
                <RibbonTile
                  icon={<IconFormStamp size={18} />}
                  label={isEl ? 'Οδηγός ΑΗΚ' : 'ETEK Guide'}
                  active={activeTab === 'guide'}
                  tipTitle={isEl ? 'Οδηγός Μελέτης ΕΤΕΚ / ΑΗΚ' : 'ETEK / Cyprus EAC Guide'}
                  tipDesc={isEl ? 'Πτώση τάσης, γείωση TT, ζώνες 701 & ΑΗΚ 2026.' : 'Voltage drop, TT earthing, Sec 701 & EAC 2026.'}
                  onClick={() => onNavigate('guide')}
                />
              </RibbonPanel>

              {config.showApiDocs && (
                <>
                  <span className="rb-sep" aria-hidden="true" />
                  <RibbonPanel title="API">
                    <RibbonTile
                      icon={<IconExternal size={18} />}
                      label="OpenAPI"
                      sub="/docs"
                      tipTitle={`${dict.apiDocs} (/docs)`}
                      tipDesc={isEl ? 'Τεκμηρίωση REST API (OpenAPI).' : 'Open interactive OpenAPI docs.'}
                      onClick={() => window.open('/docs', '_blank', 'noopener,noreferrer')}
                    />
                  </RibbonPanel>
                </>
              )}

              <span className="rb-sep" aria-hidden="true" />
              <div className="rb-info-pill mono">
                <span>BS 7671:2018 · Cyprus EAC · EN 12464-1 · IEC 60617</span>
                <span>
                  {isEl
                    ? 'V Επιλ. · H Χέρι · A Προσθ. · G Σειρά · M Μετακ. · C Αντιγρ. · X Σβήσ. · Q/E/F/O Γωνία · R Μέτρ.'
                    : 'V Select · H Pan · A Add · G Array · M Move · C Copy · X Erase · Q/E/F/O Orient · R Ruler'}
                </span>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

export const TopMenuBar = memo(TopMenuBarImpl)

function uiLangIsEl(lang: 'en' | 'el'): boolean {
  return lang === 'el'
}
