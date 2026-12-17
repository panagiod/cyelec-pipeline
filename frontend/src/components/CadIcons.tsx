import type { SVGProps } from 'react'

export interface CadIconProps extends SVGProps<SVGSVGElement> {
  size?: number
}

function SvgBase({ size = 15, className, children, ...rest }: CadIconProps) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      width={size}
      height={size}
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.4}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className={className ? `cad-ico ${className}` : 'cad-ico'}
      {...rest}
    >
      {children}
    </svg>
  )
}

/** Architectural folder / plan sheet */
export function IconFolderPlan(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M1.75 4.25a1 1 0 0 1 1-1h3.1l1.3 1.4h6.1a1 1 0 0 1 1 1v6.6a1 1 0 0 1-1 1h-10.5a1 1 0 0 1-1-1v-8z" />
      <path d="M1.75 6.5h12.5" />
    </SvgBase>
  )
}

/** Upload CAD file arrow into tray */
export function IconUpload(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M8 10.75V2.75" />
      <path d="M4.75 5.75L8 2.5l3.25 3.25" />
      <path d="M2.25 11.25v1.5a1 1 0 0 0 1 1h9.5a1 1 0 0 0 1-1v-1.5" />
    </SvgBase>
  )
}

/** Sample building elevation */
export function IconBuilding(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <rect x="2.75" y="2.25" width="10.5" height="11.5" rx="0.75" />
      <path d="M5.5 5h1.25M9.25 5h1.25M5.5 7.75h1.25M9.25 7.75h1.25" />
      <path d="M6.75 13.75v-3h2.5v3" />
    </SvgBase>
  )
}

/** Electrical supply bolt + earth reference */
export function IconSupply(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M9 1.75L4 8.5h3.75L7 14.25 12 7.5H8.25L9 1.75z" />
    </SvgBase>
  )
}

/** Building MEP systems modular grid */
export function IconSystems(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <rect x="2" y="2" width="5" height="5" rx="0.75" />
      <rect x="9" y="2" width="5" height="5" rx="0.75" />
      <rect x="2" y="9" width="5" height="5" rx="0.75" />
      <circle cx="11.5" cy="11.5" r="2.5" />
    </SvgBase>
  )
}

/** Architectural floorplan partition walls */
export function IconFloorplan(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <rect x="1.75" y="2.25" width="12.5" height="11.5" rx="0.6" />
      <path d="M7.25 2.25v5.5M7.25 10.5v3.25" />
      <path d="M1.75 8h3M7.25 7.75h7" />
    </SvgBase>
  )
}

/** IEC 60617 luminaire cross-in-circle */
export function IconLuminaire(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <circle cx="8" cy="8" r="5" />
      <path d="M4.5 4.5l7 7M11.5 4.5l-7 7" />
    </SvgBase>
  )
}

/** 2D photometric lux heatmap contours */
export function IconLuxHeatmap(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <rect x="2" y="2" width="12" height="12" rx="0.75" />
      <circle cx="8" cy="8" r="3.6" />
      <circle cx="8" cy="8" r="1.2" fill="currentColor" stroke="none" />
    </SvgBase>
  )
}

/** IEC power socket outlet symbol */
export function IconPowerSocket(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M3.25 9.25a4.75 4.75 0 0 1 9.5 0" />
      <path d="M8 4.5V1.75" />
      <path d="M2.25 9.25h11.5" />
      <path d="M6.25 12v1.75M9.75 12v1.75" />
    </SvgBase>
  )
}

/** ELV / structured data network */
export function IconDataElv(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <circle cx="8" cy="3.25" r="1.5" />
      <circle cx="3.25" cy="12.25" r="1.5" />
      <circle cx="12.75" cy="12.25" r="1.5" />
      <path d="M8 4.75v3M8 7.75H3.25v3M8 7.75h4.75v3" />
    </SvgBase>
  )
}

/** Site & earthing electrode symbol */
export function IconSiteEarth(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M8 2v6.5" />
      <path d="M3 8.5h10M4.75 11h6.5M6.5 13.5h3" />
    </SvgBase>
  )
}

/** E-105 paired dual A3 sheet (L + P) */
export function IconPairedSheet(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <rect x="1.5" y="3" width="13" height="10" rx="0.75" />
      <path d="M8 3v10" />
      <circle cx="4.75" cy="8" r="1.4" />
      <path d="M10.25 8h2M11.25 6.75v2.5" />
    </SvgBase>
  )
}

/** E-106 roof solar array & water tanks */
export function IconRoofSolar(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M2 12.25l2.2-6.5h7.6l2.2 6.5H2z" />
      <path d="M5.6 5.75l-.7 6.5M10.4 5.75l.7 6.5M3.1 9h9.8" />
      <path d="M8 2v1.5M4.5 2.75l.8 1.2M11.5 2.75l-.8 1.2" />
    </SvgBase>
  )
}

/** Revit hierarchical Model Tree */
export function IconModelTree(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <rect x="2" y="2" width="4" height="2.75" rx="0.4" />
      <rect x="8.5" y="6.6" width="5.5" height="2.75" rx="0.4" />
      <rect x="8.5" y="11.25" width="5.5" height="2.75" rx="0.4" />
      <path d="M4 4.75v7.85h4.5M4 8h4.5" />
    </SvgBase>
  )
}

/** Stacked CAD Layers diamond */
export function IconLayers(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M8 2.25L14 5.5 8 8.75 2 5.5 8 2.25z" />
      <path d="M2 8.25L8 11.5l6-3.25" />
      <path d="M2 10.85L8 14.1l6-3.25" />
    </SvgBase>
  )
}

/** BS 7671 Circuit Schedule table */
export function IconCircuitTable(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <rect x="1.75" y="2.5" width="12.5" height="11" rx="0.75" />
      <path d="M1.75 6h12.5M1.75 9.75h12.5M6 6v7.5" />
    </SvgBase>
  )
}

/** IEC Single-Line Diagram (busbar + breaker + outgoing feeders) */
export function IconSld(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M8 1.75v2.5l-1.5 2" />
      <path d="M8 6.25V8.5" />
      <path d="M2.25 8.5h11.5" strokeWidth={1.75} />
      <path d="M3.75 8.5v5.5M8 8.5v5.5M12.25 8.5v5.5" />
      <circle cx="8" cy="4.25" r="0.65" fill="currentColor" stroke="none" />
    </SvgBase>
  )
}

/** Multi-floor vertical riser schematic */
export function IconRiser(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M4.5 2v12" strokeWidth={1.6} />
      <path d="M4.5 4h5M4.5 8h5M4.5 12h5" />
      <rect x="9.5" y="2.75" width="4" height="2.5" rx="0.4" />
      <rect x="9.5" y="6.75" width="4" height="2.5" rx="0.4" />
      <rect x="9.5" y="10.75" width="4" height="2.5" rx="0.4" />
    </SvgBase>
  )
}

/** I-t selectivity trip curve */
export function IconSelectivity(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M2.25 2v11.75H14" />
      <path d="M4.5 3.5c0 4.5 1.8 6.2 4.5 6.2v2.3" />
      <path d="M7.5 2.75c0 3.2 1.6 4.7 4.75 4.7v4.55" strokeDasharray="1.8 1.5" />
    </SvgBase>
  )
}

/** DIN-rail distribution board elevation */
export function IconDinBoard(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <rect x="2" y="2" width="12" height="12" rx="0.75" />
      <path d="M4 5.5h8M4 10.5h8" />
      <path d="M5.5 4v3M8 4v3M10.5 4v3M5.5 9v3M8 9v3M10.5 9v3" />
    </SvgBase>
  )
}

/** E-301 drafting construction details */
export function IconDetails(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M2.25 13.5L13.5 2.25v11.25H2.25z" />
      <path d="M7.5 11.25h3.75V7.5" />
    </SvgBase>
  )
}

/** ETEK compliance audit shield-check */
export function IconShieldCheck(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M8 1.75l5.25 2v4.1c0 3.1-2.1 5.35-5.25 6.4-3.15-1.05-5.25-3.3-5.25-6.4v-4.1l5.25-2z" />
      <path d="M5.5 8.1l1.75 1.75 3.35-3.5" />
    </SvgBase>
  )
}

/** Bill of Quantities (EUR cost sheet) */
export function IconBoq(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M3.25 2h6.5l3 3v9h-9.5V2z" />
      <path d="M9.75 2v3h3" />
      <path d="M9.6 7.4a2.2 2.2 0 1 0 0 3.4M5.4 8.55h3M5.4 9.75h2.6" />
    </SvgBase>
  )
}

/** EAC statutory form & engineer stamp */
export function IconFormStamp(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <rect x="2.5" y="2" width="11" height="12" rx="0.75" />
      <path d="M5 5h6M5 7.75h6M5 10.5h3" />
      <rect x="9.25" y="9.5" width="2.5" height="2.25" rx="0.3" />
    </SvgBase>
  )
}

/** Export ZIP submission archive */
export function IconExportZip(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M8 2.25v7.5" />
      <path d="M4.75 6.75L8 10l3.25-3.25" />
      <path d="M2.25 10.75v2a1 1 0 0 0 1 1h9.5a1 1 0 0 0 1-1v-2" />
    </SvgBase>
  )
}

/** Cloud revision history */
export function IconRevision(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M2.5 8a5.5 5.5 0 1 0 1.4-3.7L2.25 6" />
      <path d="M2.25 2.75V6h3.25" />
      <path d="M8 5v3.25l2.25 1.35" />
    </SvgBase>
  )
}

/** Standards Knowledge DB book */
export function IconStandardsBook(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M2.5 3a1 1 0 0 1 1-1H13v11H3.5a1 1 0 0 0-1 1V3z" />
      <path d="M2.5 12.25A1.25 1.25 0 0 1 3.75 11H13" />
      <path d="M5.5 5.25h4.75M5.5 7.75h3.5" />
    </SvgBase>
  )
}

/** Help / Engineering Guide circle */
export function IconHelpCircle(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <circle cx="8" cy="8" r="6" />
      <path d="M6.25 6.1a1.85 1.85 0 1 1 2.55 1.72c-.58.24-.8.58-.8 1.18" />
      <circle cx="8" cy="11.55" r="0.55" fill="currentColor" stroke="none" />
    </SvgBase>
  )
}

/** CAD Select cursor */
export function IconCursorSelect(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M3.25 2.25l9 5.5-4.15 1.15-1.5 4.35-3.35-11z" />
    </SvgBase>
  )
}

/** CAD Pan hand / viewport drag */
export function IconHandPan(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M6.25 8V3.75a.85.85 0 0 1 1.7 0V7.2" />
      <path d="M7.95 7.2V3a.85.85 0 0 1 1.7 0v4.3" />
      <path d="M9.65 7.3V4.1a.85.85 0 0 1 1.7 0v3.7" />
      <path d="M11.35 6.4a.85.85 0 0 1 1.65.25v2.8a4.2 4.2 0 0 1-4.2 4.3H7.4a3.6 3.6 0 0 1-3.1-1.75L2.7 9.1a.85.85 0 0 1 1.45-.9L6.25 10" />
    </SvgBase>
  )
}

/** Place IEC symbol crosshair + plus */
export function IconStampAdd(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <circle cx="8" cy="8" r="4.75" />
      <path d="M8 5.25v5.5M5.25 8h5.5" />
    </SvgBase>
  )
}

/** Orthogonal 4-way CAD move arrows */
export function IconMoveAxes(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M8 2v12M2 8h12" />
      <path d="M6.25 3.75L8 2l1.75 1.75M6.25 12.25L8 14l1.75-1.75M3.75 6.25L2 8l1.75 1.75M12.25 6.25L14 8l-1.75 1.75" />
    </SvgBase>
  )
}

/** Drafting measurement ruler */
export function IconRuler(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M2.25 10.75l8.5-8.5 3 3-8.5 8.5-3-3z" />
      <path d="M5.5 7.5l1.25 1.25M8 5l1.25 1.25M3.8 9.2l.95.95" />
    </SvgBase>
  )
}

/** Anchor relocate pin (DB / Meter / Earth) */
export function IconAnchorPin(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <circle cx="8" cy="8" r="2.25" />
      <path d="M8 2v2.5M8 11.5V14M2 8h2.5M11.5 8H14" />
    </SvgBase>
  )
}

/** Undo curved arrow */
export function IconUndo(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M5.5 4.25L2.25 7.25 5.5 10.25" />
      <path d="M2.5 7.25h6.75a3.5 3.5 0 1 1 0 7H7.5" />
    </SvgBase>
  )
}

/** Redo curved arrow */
export function IconRedo(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M10.5 4.25l3.25 3-3.25 3" />
      <path d="M13.5 7.25H6.75a3.5 3.5 0 1 0 0 7H8.5" />
    </SvgBase>
  )
}

/** Recalculate / Run Solver */
export function IconRecalc(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M13.25 8a5.25 5.25 0 1 1-1.35-3.52L13.5 6" />
      <path d="M13.5 2.75V6h-3.25" />
    </SvgBase>
  )
}

/** Right docked Properties Inspector layout */
export function IconInspector(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <rect x="1.75" y="2.5" width="12.5" height="11" rx="0.75" />
      <path d="M9.75 2.5v11" />
      <path d="M11.5 5.5h1M11.5 8h1" />
    </SvgBase>
  )
}

/** Split dual vertical view (Plan + SLD) */
export function IconSplitView(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <rect x="1.75" y="2.5" width="12.5" height="11" rx="0.75" />
      <path d="M8 2.5v11" />
    </SvgBase>
  )
}

/** Plan Focus crop corners */
export function IconPlanCrop(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M2.25 5.5V2.25H5.5M10.5 2.25h3.25V5.5M13.75 10.5v3.25H10.5M5.5 13.75H2.25V10.5" />
      <rect x="5.25" y="5.25" width="5.5" height="5.5" rx="0.3" />
    </SvgBase>
  )
}

/** ISO 5457 print sheet with title block */
export function IconIsoSheet(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <rect x="1.75" y="2.75" width="12.5" height="10.5" rx="0.6" />
      <rect x="9" y="9.25" width="5.25" height="4" />
    </SvgBase>
  )
}

/** Plotter / paper size spec */
export function IconPrinter(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M4.25 5.25V2.25h7.5v3" />
      <rect x="2" y="5.25" width="12" height="5.25" rx="0.75" />
      <path d="M4.5 9h7v4.75h-7V9z" />
    </SvgBase>
  )
}

/** Tree collapse chevron down / right */
export function IconChevronDown(props: CadIconProps) {
  return (
    <SvgBase size={12} {...props}>
      <path d="M4.25 6.25L8 10l3.75-3.75" />
    </SvgBase>
  )
}

export function IconChevronRight(props: CadIconProps) {
  return (
    <SvgBase size={12} {...props}>
      <path d="M6.25 4.25L10 8l-3.75 3.75" />
    </SvgBase>
  )
}

/** Sidebar dock collapse / expand */
export function IconDockCollapse(props: CadIconProps) {
  return (
    <SvgBase size={14} {...props}>
      <rect x="1.75" y="2.5" width="12.5" height="11" rx="0.75" />
      <path d="M5.75 2.5v11" />
      <path d="M10.75 6L8.75 8l2 2" />
    </SvgBase>
  )
}

export function IconDockExpand(props: CadIconProps) {
  return (
    <SvgBase size={14} {...props}>
      <rect x="1.75" y="2.5" width="12.5" height="11" rx="0.75" />
      <path d="M5.75 2.5v11" />
      <path d="M8.75 6l2 2-2 2" />
    </SvgBase>
  )
}

/** Discard / clear changes */
export function IconDiscard(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M3.5 4.5h9M6.25 4.5V3h3.5v1.5M4.75 4.5l.6 8.5h5.3l.6-8.5" />
    </SvgBase>
  )
}

/** Minimal user profile */
export function IconUser(props: CadIconProps) {
  return (
    <SvgBase size={13} {...props}>
      <circle cx="8" cy="5.5" r="2.4" />
      <path d="M3.25 13.5a4.75 4.75 0 0 1 9.5 0" />
    </SvgBase>
  )
}

/** External link arrow */
export function IconExternal(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M9.5 2.5h4v4M13.5 2.5L7.5 8.5" />
      <path d="M12 9.25v3.5a.75.75 0 0 1-.75.75h-8a.75.75 0 0 1-.75-.75v-8a.75.75 0 0 1 .75-.75h3.5" />
    </SvgBase>
  )
}

/** Linear / grid symbol array */
export function IconArrayGrid(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <circle cx="4" cy="4" r="1.6" />
      <circle cx="8" cy="4" r="1.6" />
      <circle cx="12" cy="4" r="1.6" />
      <circle cx="4" cy="12" r="1.6" />
      <circle cx="8" cy="12" r="1.6" />
      <circle cx="12" cy="12" r="1.6" />
      <path d="M4 7.25v1.5M8 7.25v1.5M12 7.25v1.5" strokeDasharray="1.5 1.5" />
    </SvgBase>
  )
}

/** Copy / clone device */
export function IconCopyClone(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <rect x="5.5" y="5.5" width="8.25" height="8.25" rx="0.9" />
      <path d="M10.5 5.5V3a.75.75 0 0 0-.75-.75H3a.75.75 0 0 0-.75.75v6.75a.75.75 0 0 0 .75.75h2.5" />
    </SvgBase>
  )
}

/** Erase / delete device */
export function IconEraser(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M2.5 13.5h11" />
      <path d="M6.2 13.5l7-7a1.1 1.1 0 0 0 0-1.6L10.6 2.3a1.1 1.1 0 0 0-1.6 0l-6.6 6.6a1.1 1.1 0 0 0 0 1.6l2.8 3z" />
      <path d="M6.4 5.9l4.2 4.2" />
    </SvgBase>
  )
}

/** Assign circuit painter / brush */
export function IconCircuitBrush(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M2.5 11.5c2-4 5.5-7 11-7" />
      <circle cx="3.2" cy="12" r="1.5" />
      <path d="M11.75 2.5L9.5 6.25h2l-.75 3 2.75-3.75h-2l.25-3z" />
    </SvgBase>
  )
}

/** Switch-to-luminaire link arc */
export function IconSwitchLink(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <circle cx="3.5" cy="11.75" r="1.75" />
      <path d="M4.75 10.5l2-2" />
      <path d="M5.25 10.25Q7.5 3 12 4.25" strokeDasharray="1.8 1.4" />
      <circle cx="12.25" cy="4.75" r="2.1" />
      <path d="M10.9 3.4l2.7 2.7M13.6 3.4l-2.7 2.7" />
    </SvgBase>
  )
}

/** Align horizontally (same Y row) */
export function IconAlignH(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M1.75 8h12.5" strokeDasharray="2 1.4" />
      <rect x="3" y="4.5" width="3.5" height="7" rx="0.6" />
      <rect x="9.5" y="5.5" width="3.5" height="5" rx="0.6" />
    </SvgBase>
  )
}

/** Align vertically (same X column) */
export function IconAlignV(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M8 1.75v12.5" strokeDasharray="2 1.4" />
      <rect x="4.5" y="3" width="7" height="3.5" rx="0.6" />
      <rect x="5.5" y="9.5" width="5" height="3.5" rx="0.6" />
    </SvgBase>
  )
}

/** Distribute evenly horizontally */
export function IconDistributeH(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M2.5 2.5v11M13.5 2.5v11" />
      <rect x="6.25" y="4.5" width="3.5" height="7" rx="0.6" />
    </SvgBase>
  )
}

/** Distribute evenly vertically */
export function IconDistributeV(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M2.5 2.5h11M2.5 13.5h11" />
      <rect x="4.5" y="6.25" width="7" height="3.5" rx="0.6" />
    </SvgBase>
  )
}

/** Polyline cable route measure */
export function IconPolyline(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M2.75 12.25L6.5 5.25L10.25 9.75L13.25 3.75" />
      <circle cx="2.75" cy="12.25" r="1.2" fill="currentColor" stroke="none" />
      <circle cx="6.5" cy="5.25" r="1.2" fill="currentColor" stroke="none" />
      <circle cx="10.25" cy="9.75" r="1.2" fill="currentColor" stroke="none" />
      <circle cx="13.25" cy="3.75" r="1.2" fill="currentColor" stroke="none" />
    </SvgBase>
  )
}

/** Dashed wet-zone clearance circle */
export function IconClearanceRing(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <circle cx="8" cy="8" r="5.75" strokeDasharray="2.2 1.6" />
      <path d="M8 8l4-4" />
      <circle cx="8" cy="8" r="1.2" fill="currentColor" stroke="none" />
    </SvgBase>
  )
}

/** AutoCAD OSNAP corner snap glyph */
export function IconSnapMagnet(props: CadIconProps) {
  return (
    <SvgBase size={12} {...props}>
      <rect x="2.5" y="2.5" width="5" height="5" />
      <path d="M5 7.5v6h8.5" />
    </SvgBase>
  )
}

/** Metric drafting grid */
export function IconGridDots(props: CadIconProps) {
  return (
    <SvgBase size={12} {...props}>
      <path d="M2 5.5h12M2 10.5h12M5.5 2v12M10.5 2v12" />
    </SvgBase>
  )
}

/** Ortho 90-degree lock */
export function IconOrthoAngle(props: CadIconProps) {
  return (
    <SvgBase size={12} {...props}>
      <path d="M3 2.5v10.5h10.5" />
      <path d="M3 8.5h4.5v4.5" />
    </SvgBase>
  )
}

/** CAD Crosshair reticle */
export function IconCrosshair(props: CadIconProps) {
  return (
    <SvgBase size={12} {...props}>
      <path d="M8 1.5v13M1.5 8h13" />
      <circle cx="8" cy="8" r="2.25" />
    </SvgBase>
  )
}

/** Compact search lens */
export function IconSearch(props: CadIconProps) {
  return (
    <SvgBase size={12} {...props}>
      <circle cx="7" cy="7" r="4.5" />
      <path d="M10.4 10.4L14 14" />
    </SvgBase>
  )
}

/** Restore / undo single delete */
export function IconRestore(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M3.5 7.5A4.75 4.75 0 1 1 5 11.5" />
      <path d="M2.25 4.75L3.5 7.75l3-1.25" />
    </SvgBase>
  )
}

/** Rotate symbol counter-clockwise (-90°) */
export function IconRotateCcw(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M3.5 6.5A4.75 4.75 0 1 1 3.7 10" />
      <path d="M3.2 3.2v3.6h3.6" />
    </SvgBase>
  )
}

/** Rotate symbol clockwise (+90°) */
export function IconRotateCw(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M12.5 6.5A4.75 4.75 0 1 0 12.3 10" />
      <path d="M12.8 3.2v3.6H9.2" />
    </SvgBase>
  )
}

/** Flip symbol 180° */
export function IconFlip180(props: CadIconProps) {
  return (
    <SvgBase {...props}>
      <path d="M8 2.5v11" strokeDasharray="1.6 1.6" />
      <path d="M2.5 5.5L6 8l-3.5 2.5z" />
      <path d="M13.5 5.5L10 8l3.5 2.5z" />
    </SvgBase>
  )
}

/** Live auto-sync bolt / refresh ring */
export function IconAutoSync(props: CadIconProps) {
  return (
    <SvgBase size={12} {...props}>
      <path d="M9.2 1.8L4.2 8.5h3.5l-.9 5.7 5-6.7H8.3l.9-5.7z" />
    </SvgBase>
  )
}

/** Precision architectural geometric CyElec brand monogram (drafting frame + circuit bus) */
export function IconCyElecMark({ size = 18, className, ...rest }: CadIconProps) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      width={size}
      height={size}
      viewBox="0 0 20 20"
      fill="none"
      aria-hidden="true"
      className={className ? `cad-ico ${className}` : 'cad-ico'}
      {...rest}
    >
      <rect
        x="1.5"
        y="1.5"
        width="17"
        height="17"
        rx="3.5"
        fill="#1b1f26"
        stroke="rgba(255,255,255,0.22)"
        strokeWidth="1.2"
      />
      <path
        d="M11.6 4.4L6.7 10.6h3.5l-1.1 5 4.9-6.2h-3.5l1.1-5z"
        fill="#f4f5f7"
      />
    </svg>
  )
}

/** Room focus viewfinder crop frame */
export function IconRoomFocus(props: CadIconProps) {
  return (
    <SvgBase size={13} {...props}>
      <path d="M2.25 5.25V3a.75.75 0 0 1 .75-.75h2.25" />
      <path d="M10.75 2.25H13a.75.75 0 0 1 .75.75v2.25" />
      <path d="M13.75 10.75V13a.75.75 0 0 1-.75.75h-2.25" />
      <path d="M5.25 13.75H3a.75.75 0 0 1-.75-.75v-2.25" />
      <rect x="5.25" y="5.25" width="5.5" height="5.5" rx="0.5" />
    </SvgBase>
  )
}

/** Compact left chevron for room stepping */
export function IconChevronLeft(props: CadIconProps) {
  return (
    <SvgBase size={12} {...props}>
      <path d="M9.75 3.5L5.25 8l4.5 4.5" />
    </SvgBase>
  )
}

/** Clean engineering sign-off check mark */
export function IconCheck(props: CadIconProps) {
  return (
    <SvgBase size={12} {...props}>
      <path d="M3.25 8.5L6.5 11.75 12.75 4.75" />
    </SvgBase>
  )
}
