import type { CadLayerManagerState } from '../types/cyelec'
import { escapeCssAttrValue } from '../utils/sanitize'

const HEX_COLOR_RE = /^#[0-9A-Fa-f]{6}$/

/**
 * Bakes active CAD layer visibility, printable flags, opacity, and color overrides
 * into an exported standalone SVG string (mirroring backend `apply_cad_layers_to_svg`).
 */
export function bakeCadLayersIntoSvg(
  svgMarkup: string,
  layerState?: CadLayerManagerState,
  deviceLayerOverrides?: Record<string, string>,
): string {
  if (!layerState || !layerState.applyToExports) return svgMarkup
  const rules: string[] = []
  const layerMap = new Map(layerState.layers.map((l) => [l.id, l]))

  for (const lyr of layerState.layers) {
    const lid = escapeCssAttrValue(lyr.id)
    if (!lyr.visible || !lyr.printable) {
      rules.push(`    [data-cad-layer="${lid}"] { display: none !important; }`)
      continue
    }
    if (lyr.opacity < 0.995) {
      rules.push(`    [data-cad-layer="${lid}"] { opacity: ${lyr.opacity.toFixed(2)} !important; }`)
    }
    const colorOverride =
      HEX_COLOR_RE.test(lyr.color) &&
      (lyr.isCustom || lyr.color.toLowerCase() !== lyr.defaultColor.toLowerCase())
    if (colorOverride) {
      rules.push(
        `    [data-cad-layer="${lid}"], [data-cad-layer="${lid}"] * { stroke: ${lyr.color} !important; }`,
      )
      rules.push(
        `    text[data-cad-layer="${lid}"], [data-cad-layer="${lid}"] text { fill: ${lyr.color} !important; stroke: #ffffff !important; }`,
      )
    }
  }

  if (deviceLayerOverrides) {
    for (const [devId, targetLayerId] of Object.entries(deviceLayerOverrides)) {
      const target = layerMap.get(targetLayerId)
      if (!target) continue
      const safeDev = escapeCssAttrValue(devId)
      if (!target.visible || !target.printable) {
        rules.push(`    [data-device-id="${safeDev}"] { display: none !important; }`)
        continue
      }
      if (target.opacity < 0.995) {
        rules.push(
          `    [data-device-id="${safeDev}"] { opacity: ${target.opacity.toFixed(2)} !important; }`,
        )
      }
      if (
        HEX_COLOR_RE.test(target.color) &&
        (target.isCustom || target.color.toLowerCase() !== target.defaultColor.toLowerCase())
      ) {
        rules.push(
          `    [data-device-id="${safeDev}"], [data-device-id="${safeDev}"] * { stroke: ${target.color} !important; }`,
        )
      }
    }
  }

  if (rules.length === 0) return svgMarkup
  const block = `\n    /* CyElec CAD Layer Export State */\n${rules.join('\n')}\n  </style>`
  if (svgMarkup.includes('</style>')) {
    return svgMarkup.replace('</style>', block)
  }
  const idx = svgMarkup.indexOf('>')
  if (idx !== -1) {
    return `${svgMarkup.slice(0, idx + 1)}\n  <style>${block}\n${svgMarkup.slice(idx + 1)}`
  }
  return svgMarkup
}
