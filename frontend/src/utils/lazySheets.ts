import type { PlanSheet, SolvePreviewEnvelope, WorkbenchTabId } from '../types/cyelec'

export interface SheetPaperMeta {
  code: string
  wMm: number
  hMm: number
  scaleDenom: number
}

/**
 * Parse ISO paper size & scale metadata strictly from the opening `<svg ...>` tag (P2-F5),
 * avoiding regex scans over multi-hundred-kilobyte SVG bodies.
 */
export function extractSheetPaperMeta(svgMarkup: string): SheetPaperMeta | null {
  if (!svgMarkup) return null
  const svgStart = svgMarkup.indexOf('<svg')
  if (svgStart < 0) return null
  const tagEnd = svgMarkup.indexOf('>', svgStart)
  const openTag = tagEnd >= 0 ? svgMarkup.slice(svgStart, tagEnd + 1) : svgMarkup.slice(svgStart, svgStart + 1024)
  const sizeMatch = openTag.match(/data-paper-size="([^"]+)"/)
  const paperCode = sizeMatch?.[1]
  if (!paperCode) return null
  const wMatch = openTag.match(/data-paper-w-mm="([^"]+)"/)
  const hMatch = openTag.match(/data-paper-h-mm="([^"]+)"/)
  const scaleMatch = openTag.match(/data-scale-denom="([^"]+)"/)
  return {
    code: paperCode,
    wMm: wMatch?.[1] ? Math.round(Number(wMatch[1])) : 420,
    hMm: hMatch?.[1] ? Math.round(Number(hMatch[1])) : 297,
    scaleDenom: scaleMatch?.[1] ? Math.round(Number(scaleMatch[1])) : 50,
  }
}

interface ParsedSvgParts {
  openTag: string
  inner: string
  vx: number
  vy: number
  vw: number
  vh: number
}

function parseSvgParts(svg: string): ParsedSvgParts | null {
  const start = svg.indexOf('<svg')
  if (start < 0) return null
  const openEnd = svg.indexOf('>', start)
  const closeIdx = svg.lastIndexOf('</svg>')
  if (openEnd < 0 || closeIdx <= openEnd) return null
  const openTag = svg.slice(start, openEnd + 1)
  const inner = svg.slice(openEnd + 1, closeIdx)
  const vbMatch = openTag.match(/viewBox="([^"]+)"/)
  let vx = 0
  let vy = 0
  let vw = 1200
  let vh = 850
  const vbRaw = vbMatch?.[1]
  if (vbRaw) {
    const nums = vbRaw
      .trim()
      .split(/[\s,]+/)
      .map((n) => Number.parseFloat(n))
    const [n0, n1, n2, n3] = nums
    if (
      nums.length === 4 &&
      n0 !== undefined &&
      n1 !== undefined &&
      n2 !== undefined &&
      n3 !== undefined &&
      Number.isFinite(n0) &&
      Number.isFinite(n1) &&
      Number.isFinite(n2) &&
      Number.isFinite(n3) &&
      n2 > 0 &&
      n3 > 0
    ) {
      vx = n0
      vy = n1
      vw = n2
      vh = n3
    }
  }
  return { openTag, inner, vx, vy, vw, vh }
}

function scopeSvgIds(inner: string, prefix: string): string {
  const ids = new Set<string>()
  inner.replace(/\bid="([^"]+)"/g, (_m, id: string) => {
    ids.add(id)
    return _m
  })
  if (ids.size === 0) return inner
  let out = inner.replace(/\bid="([^"]+)"/g, (_m, id: string) => `id="${prefix}${id}"`)
  out = out.replace(/url\(#([^)]+)\)/g, (_m, id: string) =>
    ids.has(id) ? `url(#${prefix}${id})` : _m,
  )
  out = out.replace(/(?:xlink:)?href="#([^"]+)"/g, (m, id: string) =>
    ids.has(id) ? m.replace(`#${id}`, `#${prefix}${id}`) : m,
  )
  return out
}

/**
 * Client-side side-by-side E-105 Paired Lighting & Power composition (P2-LS).
 * Used instantaneously when both E-101 Lighting and E-102 Power SVGs are already cached
 * locally, avoiding an extra network roundtrip to `/v1/preview/{token}/sheets/paired_lp`.
 */
export function composePairedLpSvg(lightingSvg: string, powerSvg: string): string {
  const left = parseSvgParts(lightingSvg)
  const right = parseSvgParts(powerSvg)
  if (!left || !right) return ''
  const gap = Math.round(Math.max(left.vw, right.vw) * 0.02)
  const totalW = Number((left.vw + right.vw + gap).toFixed(2))
  const totalH = Number(Math.max(left.vh, right.vh).toFixed(2))
  const paperMeta = extractSheetPaperMeta(lightingSvg)
  const paperAttrs = paperMeta
    ? ` data-paper-size="${paperMeta.code}" data-paper-w-mm="${paperMeta.wMm}" data-paper-h-mm="${paperMeta.hMm}" data-scale-denom="${paperMeta.scaleDenom}"`
    : ' data-paper-size="A3" data-paper-w-mm="420" data-paper-h-mm="297" data-scale-denom="100"'
  const leftInner = scopeSvgIds(left.inner, 'lpl-')
  const rightInner = scopeSvgIds(right.inner, 'lpp-')
  const rightX = Number((left.vw + gap).toFixed(2))
  return (
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${totalW} ${totalH}"${paperAttrs} data-paired-client="1">` +
    `<rect x="0" y="0" width="${totalW}" height="${totalH}" fill="#ffffff"/>` +
    `<svg x="0" y="0" width="${left.vw}" height="${left.vh}" viewBox="${left.vx} ${left.vy} ${left.vw} ${left.vh}">${leftInner}</svg>` +
    `<line x1="${Number((left.vw + gap / 2).toFixed(2))}" y1="0" x2="${Number((left.vw + gap / 2).toFixed(2))}" y2="${totalH}" stroke="#cbd5e1" stroke-width="2" stroke-dasharray="8 6"/>` +
    `<svg x="${rightX}" y="0" width="${right.vw}" height="${right.vh}" viewBox="${right.vx} ${right.vy} ${right.vw} ${right.vh}">${rightInner}</svg>` +
    `</svg>`
  )
}

/** Resolve active_sheet parameter for `?sheets=active` requests based on current UI tab & planSheet. */
export function resolveActiveSheetId(tab: WorkbenchTabId, planSheet: PlanSheet): string {
  switch (tab) {
    case 'site':
      return 'site'
    case 'sld':
      return 'sld'
    case 'riser':
      return 'riser'
    case 'selectivity':
      return 'selectivity'
    case 'boards':
      return 'boards'
    case 'details':
      return 'details'
    default:
      return planSheet
  }
}

/** Merge a lazily fetched SVG sheet into an immutable SolvePreviewEnvelope copy. */
export function mergeLazySheetIntoEnvelope(
  prev: SolvePreviewEnvelope,
  req: { sheetId: string; floor?: string; board?: string },
  svg: string,
): SolvePreviewEnvelope {
  if (req.board && req.sheetId === 'sld') {
    return {
      ...prev,
      board_sld_svgs: {
        ...(prev.board_sld_svgs ?? {}),
        [req.board]: svg,
      },
    }
  }
  if (
    req.floor &&
    req.floor !== 'ALL' &&
    (req.sheetId === 'combined' ||
      req.sheetId === 'lighting' ||
      req.sheetId === 'heatmap' ||
      req.sheetId === 'power' ||
      req.sheetId === 'elv')
  ) {
    const prevFloorSheets = prev.floor_sheets ?? {}
    const existingFloor = prevFloorSheets[req.floor] ?? {
      combined: '',
      lighting: '',
      heatmap: '',
      power: '',
      elv: '',
    }
    return {
      ...prev,
      floor_sheets: {
        ...prevFloorSheets,
        [req.floor]: {
          ...existingFloor,
          [req.sheetId]: svg,
        },
      },
    }
  }
  switch (req.sheetId) {
    case 'combined':
    case 'floorplan':
      return { ...prev, floorplan_svg: svg }
    case 'lighting':
      return { ...prev, lighting_svg: svg }
    case 'heatmap':
      return { ...prev, lighting_heatmap_svg: svg }
    case 'power':
      return { ...prev, power_svg: svg }
    case 'elv':
      return { ...prev, elv_svg: svg }
    case 'paired_lp':
      return { ...prev, paired_lp_svg: svg }
    case 'roof_solar':
      return { ...prev, roof_solar_svg: svg }
    case 'site':
      return { ...prev, site_svg: svg }
    case 'sld':
      return { ...prev, sld_svg: svg }
    case 'riser':
      return { ...prev, riser_svg: svg }
    case 'selectivity':
      return { ...prev, selectivity_svg: svg }
    case 'boards':
      return { ...prev, boards_svg: svg }
    case 'details':
      return { ...prev, details_svg: svg }
    default:
      return prev
  }
}
