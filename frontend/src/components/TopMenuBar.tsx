import type { ReactNode } from 'react'
import { memo, useEffect, useLayoutEffect, useRef, useState } from 'react'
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
  PlanSheet,
  WorkbenchTabId,
} from '../types/cyelec'
import {
  IconAnchorPin,
  IconArrayGrid,
  IconBoq,
  IconBuilding,
  IconChevronDown,
  IconCircuitBrush,
  IconCircuitTable,
  IconCopyClone,
  IconCursorSelect,
  IconCyElecMark,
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
  IconHandPan,
  IconHelpCircle,
  IconInspector,
  IconLayers,
  IconLuminaire,
  IconLuxHeatmap,
  IconModelTree,
  IconMoveAxes,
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

export type RibbonTabKey = 'project' | 'tools' | 'sheets' | 'calcs'

interface TopMenuBarProps {
  config: CyElecBootstrapConfig
  dict: I18nDict
  session: AuthSession
  activeProjectLabel: string
  benchmark?: BenchmarkId
  hasUploadedFile: boolean
  hasSolvedUpload?: boolean
  canUndo: boolean
  canRedo: boolean
  pendingCount: number
  blockers?: number
  warnings?: number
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
  onSwitchUiLang?: (lang: 'en' | 'el') => void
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
  benchmark = 'apartment_3bed',
  hasUploadedFile,
  hasSolvedUpload = false,
  canUndo,
  canRedo,
  pendingCount,
  blockers = 0,
  warnings = 0,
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
  onSwitchUiLang,
}: TopMenuBarProps) {
  const isEl = config.uiLang === 'el'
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

  // Pressing Escape on a secondary ribbon tab snaps cleanly back to CAD tools.
  // Keep callback in a ref so sibling keydown re-renders never tear down the listener mid-dispatch.
  const onRibbonTabChangeRef = useRef(onRibbonTabChange)
  useLayoutEffect(() => {
    onRibbonTabChangeRef.current = onRibbonTabChange
  }, [onRibbonTabChange])

  useEffect(() => {
    if (currentTab === 'tools') return
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      const tag = (document.activeElement?.tagName || '').toLowerCase()
      if (tag === 'input' || tag === 'textarea' || tag === 'select') return
      if (document.querySelector('.modal-backdrop, #howToUseModal, #authModal')) return
      if (onRibbonTabChangeRef.current) onRibbonTabChangeRef.current('tools')
      else setInternalTab('tools')
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [currentTab])

  const resolvedAnchorLabels: Record<AnchorTarget, string> = anchorLabelMap ?? {
    db: dict.anchorDb,
    meter: dict.anchorMeter,
    earth: dict.anchorEarth,
    telecom: dict.anchorTelecom,
  }

  const needsFirstSolve = hasUploadedFile && !hasSolvedUpload && !primaryDisabled
  const resolvedPrimaryText =
    primaryButtonText ?? (isEl ? 'Επανυπολογισμός' : 'Recalculate')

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
    { key: 'project', label: isEl ? 'Έργο' : 'Project' },
    { key: 'tools', label: 'CAD' },
    { key: 'sheets', label: isEl ? 'Σχέδια' : 'Sheets' },
    { key: 'calcs', label: isEl ? 'Μελέτη & Εξαγωγή' : 'Calcs & Export' },
  ]

  const auditBadge = isEl ? `${blockers}Κ/${warnings}Π` : `${blockers}B/${warnings}W`

  return (
    <div className={`cad-top-chrome ${isCollapsed ? 'is-collapsed' : ''}`}>
      {/* Row 1: Lean Graphite Titlebar, QAT, 4 Zero-Duplicate Ribbon Tabs & Essential Actions */}
      <div
        className="app-menubar"
        role="banner"
        aria-label={isEl ? 'Κύρια Γραμμή Εφαρμογής' : 'Application Bar'}
      >
        <div className="menubar-left">
          <button
            type="button"
            className="menubar-brand wb-brand"
            title={dict.appTitle}
            onClick={() => onNavigate('setup')}
          >
            <IconCyElecMark size={18} />
            <strong>CyElec</strong>
          </button>

          {/* Quick Access Toolbar (Undo / Redo always 1 click away) */}
          <div
            className="qat-group"
            role="group"
            aria-label={isEl ? 'Γρήγορη Πρόσβαση' : 'Quick Access'}
          >
            <RichTooltip
              title={dict.undoBtn}
              badge="Ctrl+Z"
              description={
                isEl
                  ? 'Αναίρεση τελευταίας αλλαγής CAD ή κυκλώματος.'
                  : 'Revert the last CAD or circuit edit.'
              }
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
              description={
                isEl ? 'Επανάληψη αναιρεμένης αλλαγής.' : 'Re-apply the last undone edit.'
              }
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

          {/* 4 Zero-Duplicate Top Ribbon Tabs */}
          <nav
            className="menubar-menus"
            role="tablist"
            aria-label={isEl ? 'Καρτέλες Κορδέλας CAD' : 'CAD Ribbon Tabs'}
          >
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
                  ? 'Εμφάνιση ή απόκρυψη ιδιοτήτων χώρου, συσκευής, πίνακα & κυκλώματος.'
                  : 'Show or hide the right-hand Properties panel.'
              }
              side="bottom"
            >
              <button
                id="btnToggleInspector"
                type="button"
                className={`qat-btn ${showInspector ? 'is-on' : ''}`}
                aria-pressed={showInspector}
                aria-label={dict.toggleInspector}
                onClick={onToggleInspector}
              >
                <IconInspector size={13} />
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
            <a
              href="/"
              className={config.uiLang === 'en' ? 'active' : ''}
              title="English"
              onClick={(e) => {
                if (
                  !onSwitchUiLang ||
                  e.metaKey ||
                  e.ctrlKey ||
                  e.shiftKey ||
                  e.altKey ||
                  e.button !== 0
                ) {
                  return
                }
                e.preventDefault()
                onSwitchUiLang('en')
              }}
            >
              EN
            </a>
            <a
              href="/el"
              className={config.uiLang === 'el' ? 'active' : ''}
              title="Ελληνικά"
              onClick={(e) => {
                if (
                  !onSwitchUiLang ||
                  e.metaKey ||
                  e.ctrlKey ||
                  e.shiftKey ||
                  e.altKey ||
                  e.button !== 0
                ) {
                  return
                }
                e.preventDefault()
                onSwitchUiLang('el')
              }}
            >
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

      {/* Row 2: Docked Vertical-Tile CAD Ribbon (Zero Duplicate Controls) */}
      {!isCollapsed && (
        <div
          id="cadRibbonDeck"
          className="cad-ribbon-deck"
          role="tabpanel"
          aria-labelledby={`topMenu_${currentTab}`}
          data-ribbon-tab={currentTab}
        >
          {currentTab === 'project' && (
            <div className="rb-deck-row">
              <RibbonPanel title={isEl ? 'Κάτοψη & Δείγματα' : 'Plan & Input'}>
                <RibbonTile
                  id="menuUploadPlan"
                  icon={<IconUpload size={18} />}
                  label={isEl ? 'Άνοιγμα' : 'Upload'}
                  sub="DWG·IFC·PDF"
                  tone="accent"
                  tipTitle={isEl ? 'Άνοιγμα Κάτοψης...' : 'Upload Architectural Plan...'}
                  tipDesc={
                    isEl
                      ? 'Εισαγωγή .dwg, .dxf, .ifc, διανυσματικού ή σαρωμένου .pdf (OCR).'
                      : 'Import .dwg, .dxf, .ifc, vector or scanned .pdf (OCR).'
                  }
                  onClick={onTriggerUpload}
                />
                <RibbonTile
                  id="rbNav_setup"
                  icon={<IconFolderPlan size={18} />}
                  label={isEl ? 'Αρχεία' : 'Files'}
                  active={activeTab === 'setup'}
                  tipTitle={isEl ? 'Αρχεία, Όροφοι & Δείγματα' : 'Files, Floors & Samples'}
                  tipDesc={
                    isEl
                      ? 'Πολυώροφα αρχεία, αντιστοίχιση επιπέδων CAD και κάρτες δειγμάτων.'
                      : 'Multi-floor uploads, CAD layer mapping & sample building cards.'
                  }
                  onClick={() => onNavigate('setup')}
                />
                {hasUploadedFile && (
                  <RibbonTile
                    id="rbClearPlan"
                    icon={<IconDiscard size={18} />}
                    label={isEl ? 'Καθαρ.' : 'Clear'}
                    tone="warn"
                    tipTitle={isEl ? 'Καθαρισμός Αρχείου' : 'Clear Uploaded Plan'}
                    tipDesc={
                      isEl ? 'Επιστροφή σε δείγμα έργου.' : 'Return to sample demo building.'
                    }
                    onClick={onClearUpload}
                  />
                )}
                <div className="rb-stack rb-sample-stack">
                  <label htmlFor="rbSampleSel" className="rb-mini-lbl">
                    {isEl ? 'Δείγμα Κύπρου' : 'Cyprus Sample'}
                  </label>
                  <select
                    id="rbSampleSel"
                    className="select rb-anchor-sel"
                    value={benchmark}
                    aria-label={isEl ? 'Επιλογή δείγματος κτιρίου Κύπρου' : 'Select Cyprus sample building'}
                    onChange={(e) => onSelectDemo(e.target.value as BenchmarkId)}
                  >
                    <option value="apartment_3bed">
                      {isEl ? 'Διαμ. 3 Υ/Δ (120 m²)' : '3-Bed Apt (120 m²)'}
                    </option>
                    <option value="villa_pv_ev">
                      {isEl ? 'Βίλα + Φ/Β & EV (216 m²)' : 'Villa + PV & EV (216 m²)'}
                    </option>
                    <option value="villa_2storey">
                      {isEl ? 'Διώροφη Βίλα (228 m²)' : '2-Storey Villa (228 m²)'}
                    </option>
                    <option value="apartment_block_cyprus">
                      {isEl ? 'Πολυκατοικία (336 m²)' : 'Apt Block (336 m²)'}
                    </option>
                    <option value="commercial_office">
                      {isEl ? 'Γραφείο 200A (450 m²)' : 'Office 200A (450 m²)'}
                    </option>
                  </select>
                </div>
              </RibbonPanel>

              <span className="rb-sep" aria-hidden="true" />

              <RibbonPanel title={isEl ? 'Προδιαγραφές' : 'Design Specs'}>
                <RibbonTile
                  id="rbNav_supply"
                  icon={<IconSupply size={18} />}
                  label={isEl ? 'Παροχή' : 'Supply'}
                  sub="BS 7671"
                  active={activeTab === 'supply'}
                  tipTitle={isEl ? 'Παροχή & Κανονισμοί' : 'Supply & Standards'}
                  tipDesc={
                    isEl
                      ? 'Προφίλ ΑΗΚ 17ης/BS 7671 18ης, γείωση TT/TN-S, Φ/Β, Cg & κλίμακα.'
                      : 'Cyprus EAC / BS 7671 profile, TT/TN-S earthing, PV kVA, Cg & scale.'
                  }
                  onClick={() => onNavigate('supply')}
                />
                <RibbonTile
                  id="rbNav_systems"
                  icon={<IconSystems size={18} />}
                  label={isEl ? 'Συστήματα' : 'Systems'}
                  sub="MEP"
                  active={activeTab === 'systems'}
                  tipTitle={isEl ? 'Συστήματα Κτιρίου & Πίνακες' : 'Building Systems & Boards'}
                  tipDesc={
                    isEl
                      ? 'RCBO vs RCCB+MCB, HVAC, φορτιστής EV, BESS, KNX & πυρανίχνευση.'
                      : 'RCBO vs RCCB+MCB, HVAC, EV charger, BESS, KNX & fire safety.'
                  }
                  onClick={() => onNavigate('systems')}
                />
              </RibbonPanel>

              <span className="rb-sep" aria-hidden="true" />

              <RibbonPanel title={isEl ? 'Αναθεωρήσεις & Αλλαγές' : 'Workspace'}>
                <RibbonTile
                  id="rbNav_workspace"
                  icon={<IconRevision size={18} />}
                  label={isEl ? 'Cloud' : 'Revisions'}
                  active={activeTab === 'workspace'}
                  tipTitle={isEl ? 'Αναθεωρήσεις Cloud' : 'Saved Cloud Revisions'}
                  tipDesc={
                    isEl
                      ? 'Αποθήκευση στιγμιοτύπων έργου & σύγκριση εκδόσεων στο Cloud.'
                      : 'Save project snapshots, reload, and diff revisions in Cloud.'
                  }
                  onClick={() => onNavigate('workspace')}
                />
                {pendingCount > 0 && (
                  <RibbonTile
                    id="rbDiscardEdits"
                    icon={<IconDiscard size={18} />}
                    label={isEl ? 'Απόρριψη' : 'Discard'}
                    tone="warn"
                    tipTitle={isEl ? 'Απόρριψη Εκκρεμών Αλλαγών' : 'Discard Pending Edits'}
                    tipDesc={
                      isEl
                        ? 'Επαναφορά μη εφαρμοσμένων αλλαγών CAD.'
                        : 'Revert unapplied CAD device & circuit overrides.'
                    }
                    onClick={onResetOverrides}
                  />
                )}
              </RibbonPanel>
            </div>
          )}

          {currentTab === 'tools' && (
            <div
              className="rb-deck-row"
              id="cadToolStrip"
              role="toolbar"
              aria-label={isEl ? 'Εργαλεία CAD' : 'CAD Drafting Tools'}
            >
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
                      ? 'Κλικ για ιδιότητες, Shift+κλικ ή πλαίσιο για πολλαπλή επιλογή, βελάκια για μετατόπιση.'
                      : 'Click to inspect, Shift+click or drag box to multi-select, arrows to nudge.'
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
                      : 'Scroll wheel to zoom (50%–600%); drag to pan (or hold Space).'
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
                      : '42-symbol IEC 60617 palette with wall OSNAP & automatic inward orientation.'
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
                  icon={<IconSystems size={18} />}
                  label={isEl ? 'Σύμβολα' : 'Symbols'}
                  active={activeTab === 'drawings' && cadDrawer === 'cad'}
                  tipTitle={isEl ? 'Παλέτα 42 Συμβόλων IEC 60617' : '42 IEC 60617 Symbols Library'}
                  tipBadge="IEC 60617"
                  tipDesc={
                    isEl
                      ? 'Άνοιγμα/κλείσιμο βιβλιοθήκης 42 συμβόλων IEC 60617 και κύριων σημείων.'
                      : 'Toggle searchable 42 IEC 60617 electrical symbols & key anchors drawer.'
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
                      : 'Click devices to assign to target circuit (Alt+click any device to sample).'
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
                      : 'Click switches & luminaires to bind into lighting group a, b, c… with arcs.'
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
                      ? 'Άνοιγμα/κλείσιμο πλαϊνού πάνελ επιπέδων (ορατότητα, κλείδωμα, απομόνωση, διαφάνεια, προσαρμοσμένα επίπεδα).'
                      : 'Show/hide the docked side Layers panel (visibility, lock, isolate, opacity, colors & custom layers).'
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

          {currentTab === 'sheets' && (
            <div className="rb-deck-row">
              <RibbonPanel title={isEl ? 'Κατόψεις (E-100 – E-106)' : 'Floorplans (E-100 – E-106)'}>
                <RibbonTile
                  id="rbSheet_combined"
                  icon={<IconFloorplan size={18} />}
                  label={isEl ? 'Συνδυασμ.' : 'Combined'}
                  sub="E-100"
                  active={activeTab === 'drawings' && planSheet === 'combined'}
                  tipTitle={isEl ? 'E-100 Συνδυασμένη Κάτοψη' : 'E-100 Combined Layout'}
                  tipDesc={
                    isEl
                      ? 'Φωτισμός, ισχύς, HVAC, ασθενή & υγρές ζώνες.'
                      : 'Lighting, power, HVAC, ELV & wet zones.'
                  }
                  onClick={() => onOpenPlanSheet('combined')}
                />
                <RibbonTile
                  id="rbSheet_lighting"
                  icon={<IconLuminaire size={18} />}
                  label={isEl ? 'Φωτισμός' : 'Lighting'}
                  sub="E-101"
                  active={activeTab === 'drawings' && planSheet === 'lighting'}
                  tipTitle={isEl ? 'E-101 Φωτισμός & Διακόπτες' : 'E-101 Lighting & Switching'}
                  tipDesc={
                    isEl
                      ? 'Φωτιστικά, τόξα διακοπτών & βρόχοι φωτισμού.'
                      : 'Luminaires, switch arcs & lighting loops.'
                  }
                  onClick={() => onOpenPlanSheet('lighting')}
                />
                <RibbonTile
                  id="rbSheet_heatmap"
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
                    isEl
                      ? 'Κατανομή φωτεινότητας EN 12464-1 (50–500+ lx).'
                      : 'EN 12464-1 illuminance grid (50–500+ lx).'
                  }
                  onClick={() => onOpenPlanSheet('heatmap')}
                />
                <RibbonTile
                  id="rbSheet_power"
                  icon={<IconPowerSocket size={18} />}
                  label={isEl ? 'Ισχύς' : 'Power'}
                  sub="E-102"
                  active={activeTab === 'drawings' && planSheet === 'power'}
                  tipTitle={isEl ? 'E-102 Ισχύς & Κλιματισμός' : 'E-102 Power & HVAC Layout'}
                  tipDesc={
                    isEl
                      ? 'Ρευματοδότες 13A, συσκευές & αποζεύκτες A/C.'
                      : '13A sockets, appliances & A/C isolators.'
                  }
                  onClick={() => onOpenPlanSheet('power')}
                />
                <RibbonTile
                  id="rbSheet_elv"
                  icon={<IconDataElv size={18} />}
                  label={isEl ? 'Ασθενή' : 'ELV / Fire'}
                  sub="E-103"
                  active={activeTab === 'drawings' && planSheet === 'elv'}
                  tipTitle={isEl ? 'E-103 Ασθενή & Πυρανίχνευση' : 'E-103 ELV, Data & Fire Safety'}
                  tipDesc={
                    isEl
                      ? 'RJ45 Cat6, Wi-Fi, ανιχνευτές καπνού & θυροτηλ.'
                      : 'Data, Wi-Fi APs, BS 5839 fire & intercom.'
                  }
                  onClick={() => onOpenPlanSheet('elv')}
                />
                <RibbonTile
                  id="rbSheet_site"
                  icon={<IconSiteEarth size={18} />}
                  label={isEl ? 'Χωροταξ.' : 'Site Plan'}
                  sub="E-104"
                  active={activeTab === 'site'}
                  tipTitle={isEl ? 'E-104 Χωροταξικό & Γείωση' : 'E-104 Site & Earthing Plan'}
                  tipDesc={
                    isEl
                      ? 'Υπόγεια παροχή ΑΗΚ, φρεάτιο TT & εξωτερικά.'
                      : 'Incoming trench, TT earth pit & externals.'
                  }
                  onClick={() => onNavigate('site')}
                />
                <RibbonTile
                  id="rbSheet_paired_lp"
                  icon={<IconPairedSheet size={18} />}
                  label={isEl ? 'Διπλό Φ+Ι' : 'Pair L+P'}
                  sub="E-105"
                  active={activeTab === 'drawings' && planSheet === 'paired_lp'}
                  tipTitle={
                    isEl ? 'E-105 Διπλό A3 (Φωτισμός + Ισχύς)' : 'E-105 Paired A3 (Lighting + Power)'
                  }
                  tipDesc={
                    isEl
                      ? 'E-101 & E-102 δίπλα-δίπλα σε ένα φύλλο A3.'
                      : 'Side-by-side full-colour E-101 & E-102 A3.'
                  }
                  onClick={() => onOpenPlanSheet('paired_lp')}
                />
                <RibbonTile
                  id="rbSheet_roof_solar"
                  icon={<IconRoofSolar size={18} />}
                  label={isEl ? 'Δώμα/ΦΒ' : 'Roof / PV'}
                  sub="E-106"
                  active={activeTab === 'drawings' && planSheet === 'roof_solar'}
                  tipTitle={isEl ? 'E-106 Δώμα, Ηλιακά & Ντεπόζιτα' : 'E-106 Roof, Solar Tanks & PV'}
                  tipDesc={
                    isEl
                      ? 'Ηλιακά ανά διαμέρισμα (P/WH, P/PP) & DB-ROOF.'
                      : 'Solar tanks (P/WH, P/PP), PV & DB-ROOF.'
                  }
                  onClick={() => onOpenPlanSheet('roof_solar')}
                />
              </RibbonPanel>

              <span className="rb-sep" aria-hidden="true" />

              <RibbonPanel title={isEl ? 'Διαγράμματα & Πίνακες (E-201 – E-301)' : 'Schematics & Boards (E-201 – E-301)'}>
                <RibbonTile
                  id="rbNav_sld"
                  icon={<IconSld size={18} />}
                  label={isEl ? 'Μονογραμμ.' : 'SLD'}
                  sub="E-201"
                  active={activeTab === 'sld'}
                  tipTitle={isEl ? 'E-201 Μονογραμμικό Διάγραμμα' : 'E-201 Single-Line Diagram'}
                  tipDesc={
                    isEl
                      ? 'Παροχή ΑΗΚ, SPD, ΔΔΕ/RCBO & αναχωρήσεις.'
                      : 'Incoming supply, SPD, RCDs & feeders.'
                  }
                  onClick={() => onNavigate('sld')}
                />
                <RibbonTile
                  id="rbNav_riser"
                  icon={<IconRiser size={18} />}
                  label={isEl ? 'Στήλη' : 'Riser'}
                  sub="E-202"
                  active={activeTab === 'riser'}
                  tipTitle={isEl ? 'E-202 Κατακόρυφη Στήλη' : 'E-202 Riser & DB Schedule'}
                  tipDesc={
                    isEl
                      ? 'Κεντρική διανομή & γραμμές υποπινάκων.'
                      : 'Vertical riser & sub-main feeder cables.'
                  }
                  onClick={() => onNavigate('riser')}
                />
                <RibbonTile
                  id="rbNav_selectivity"
                  icon={<IconSelectivity size={18} />}
                  label={isEl ? 'Επιλεκτ. I-t' : 'Curves I-t'}
                  sub="E-203"
                  active={activeTab === 'selectivity'}
                  tipTitle={isEl ? 'E-203 Επιλεκτικότητα I-t' : 'E-203 I-t Selectivity Curves'}
                  tipDesc={
                    isEl
                      ? 'Συντονισμός ασφαλειών & καμπύλες ΔΔΕ.'
                      : 'Breaker & RCD time-current coordination.'
                  }
                  onClick={() => onNavigate('selectivity')}
                />
                <RibbonTile
                  id="rbNav_boards"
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
                  tipDesc={
                    isEl
                      ? 'Διαδραστική επεξεργασία πινάκων DIN, ράγες & ευρετήριο.'
                      : 'Interactive DIN-rail board editor, rails & circuit directory.'
                  }
                  onClick={() => onNavigate('boards')}
                />
                <RibbonTile
                  id="rbNav_details"
                  icon={<IconDetails size={18} />}
                  label={isEl ? 'Λεπτομ.' : 'Details'}
                  sub="E-301"
                  active={activeTab === 'details'}
                  tipTitle={isEl ? 'E-301 Λεπτομέρειες Κατασκευής' : 'E-301 Construction Details'}
                  tipDesc={
                    isEl
                      ? 'Τυπικές λεπτομέρειες γείωσης & σημειώσεις ΑΗΚ.'
                      : 'Earthing details & Cyprus EAC notes.'
                  }
                  onClick={() => onNavigate('details')}
                />
              </RibbonPanel>
            </div>
          )}

          {currentTab === 'calcs' && (
            <div className="rb-deck-row">
              <RibbonPanel title={isEl ? 'Υπολογισμοί & Έλεγχος' : 'Engineering'}>
                <RibbonTile
                  id="rbNav_circuits"
                  icon={<IconCircuitTable size={18} />}
                  label={isEl ? 'Κυκλώματα' : 'Circuits'}
                  sub="BS 7671"
                  active={activeTab === 'circuits'}
                  tipTitle={dict.tabCircuits}
                  tipDesc={
                    isEl
                      ? 'Πίνακας κυκλωμάτων, Ib/In, ΔV%, φωτοτεχνία & ισορροπία φάσεων.'
                      : 'Circuit schedule, Ib/In, VD%, photometrics & phase balance.'
                  }
                  onClick={() => onNavigate('circuits')}
                />
                <RibbonTile
                  id="rbNav_flags"
                  icon={<IconShieldCheck size={18} />}
                  label={isEl ? 'Έλεγχος ΕΤΕΚ' : 'ETEK Audit'}
                  sub={auditBadge}
                  active={activeTab === 'flags'}
                  tone={blockers > 0 ? 'danger' : warnings > 0 ? 'warn' : 'default'}
                  tipTitle={dict.tabFlags}
                  tipDesc={
                    isEl
                      ? 'Σφάλματα, προειδοποιήσεις & σημειώσεις BS 7671 / ΑΗΚ.'
                      : 'Blockers, warnings & regulatory audit flags.'
                  }
                  onClick={() => onNavigate('flags')}
                />
              </RibbonPanel>

              <span className="rb-sep" aria-hidden="true" />

              <RibbonPanel title={isEl ? 'Κόστος & Υποβολή' : 'Deliverables'}>
                <RibbonTile
                  id="rbNav_boq"
                  icon={<IconBoq size={18} />}
                  label="BOQ"
                  sub="EUR"
                  active={activeTab === 'boq'}
                  tipTitle={dict.tabBoq}
                  tipDesc={
                    isEl
                      ? 'Προμέτρηση EUR (Ενότητες 01–10) με ΦΠΑ ή κενές τιμές.'
                      : 'Cyprus EUR tender schedule (SEC 01–10) with VAT or blank rates.'
                  }
                  onClick={() => onNavigate('boq')}
                />
                <RibbonTile
                  id="rbNav_eac_form"
                  icon={<IconFormStamp size={18} />}
                  label={isEl ? 'Έντυπο ΑΗΚ' : 'EAC Form'}
                  sub="58.18-1"
                  active={activeTab === 'eac_form'}
                  tipTitle={isEl ? 'Έντυπο ΑΗΚ Η.Μ.Υ. 58.18-1' : 'EAC Form HMY 58.18-1'}
                  tipDesc={
                    isEl
                      ? 'Στοιχεία ακινήτου, μετρήσεις Μέρους 6 & σφραγίδα ΕΤΕΚ.'
                      : 'Statutory Cyprus EAC submission form & firm title block.'
                  }
                  onClick={() => onNavigate('eac_form')}
                />
                <RibbonTile
                  id="rbNav_export"
                  icon={<IconFolderPlan size={18} />}
                  label={isEl ? 'Εξαγωγές' : 'Export Pack'}
                  sub="ISO·PDF"
                  active={activeTab === 'export'}
                  tipTitle={dict.tabExportPack}
                  tipDesc={
                    isEl
                      ? 'Ρυθμίσεις χαρτιού/κλίμακας ISO και λήψη φακέλου υποβολής.'
                      : 'ISO print paper/scale settings & deliverables pack preview.'
                  }
                  onClick={() => onNavigate('export')}
                />
              </RibbonPanel>

              <span className="rb-sep" aria-hidden="true" />

              <RibbonPanel title={isEl ? 'Αναφορά & Πρότυπα' : 'Reference'}>
                <RibbonTile
                  id="rbNav_knowledge"
                  icon={<IconStandardsBook size={18} />}
                  label={isEl ? 'Κανονισμοί' : 'Standards'}
                  sub="KDB"
                  active={activeTab === 'knowledge'}
                  tipTitle={dict.kbTitle}
                  tipDesc={
                    isEl
                      ? 'Αναζήτηση σε 12 πρότυπα BS 7671, EN 12464, BS 5266 & BS 5839.'
                      : 'Search 12 cited electrical standards & regulatory clauses.'
                  }
                  onClick={() => onNavigate('knowledge')}
                />
                <RibbonTile
                  id="rbNav_guide"
                  icon={<IconHelpCircle size={18} />}
                  label={isEl ? 'Οδηγός ΑΗΚ' : 'Guide'}
                  active={activeTab === 'guide'}
                  tipTitle={isEl ? 'Οδηγός Μελέτης ΕΤΕΚ / ΑΗΚ' : 'ETEK / Cyprus EAC Guide'}
                  tipDesc={
                    isEl
                      ? 'Πτώση τάσης, γείωση TT, ζώνες 701 & ονοματολογία DXF.'
                      : 'Voltage drop, TT earthing, Sec 701 & DXF layer reference.'
                  }
                  onClick={() => onNavigate('guide')}
                />
                {config.showApiDocs && (
                  <RibbonTile
                    id="rbNav_api"
                    icon={<IconExternal size={18} />}
                    label="API"
                    sub="/docs"
                    tipTitle={`${dict.apiDocs} (/docs)`}
                    tipDesc={
                      isEl ? 'Τεκμηρίωση REST API (OpenAPI).' : 'Open interactive OpenAPI docs.'
                    }
                    onClick={() => window.open('/docs', '_blank', 'noopener,noreferrer')}
                  />
                )}
              </RibbonPanel>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

export const TopMenuBar = memo(TopMenuBarImpl)
