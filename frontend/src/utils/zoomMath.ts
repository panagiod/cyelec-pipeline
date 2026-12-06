export interface ZoomAnchor {
  fx: number
  fy: number
  cursorX: number
  cursorY: number
}

/**
 * Compute smooth multiplicative zoom percentage from a wheel/trackpad event.
 * Supports discrete mouse wheels, continuous laptop trackpads, and ctrl+pinch.
 */
export function computeWheelZoomPct(
  currentPct: number,
  e: Pick<WheelEvent, 'deltaY' | 'deltaMode' | 'ctrlKey'>,
  minPct = 50,
  maxPct = 600,
): number {
  const rawDelta =
    e.deltaMode === 1 ? e.deltaY * 16 : e.deltaMode === 2 ? e.deltaY * 120 : e.deltaY
  if (Math.abs(rawDelta) < 0.01) return currentPct
  const clamped = Math.max(-160, Math.min(160, rawDelta))
  const sensitivity = e.ctrlKey ? 0.008 : 0.0018
  const factor = Math.exp(-clamped * sensitivity)
  let next = Math.round(currentPct * factor)
  if (next === currentPct) {
    next = currentPct + (clamped < 0 ? 1 : -1)
  }
  return Math.min(maxPct, Math.max(minPct, next))
}

/** Capture normalized position inside `stage` directly underneath `(clientX, clientY)`. */
export function captureZoomAnchor(
  viewport: HTMLElement,
  stage: HTMLElement,
  clientX: number,
  clientY: number,
): ZoomAnchor {
  const vpRect = viewport.getBoundingClientRect()
  const stageRect = stage.getBoundingClientRect()
  return {
    fx: (clientX - stageRect.left) / Math.max(stageRect.width, 1),
    fy: (clientY - stageRect.top) / Math.max(stageRect.height, 1),
    cursorX: clientX - vpRect.left,
    cursorY: clientY - vpRect.top,
  }
}

/** Capture viewport center as a zoom anchor for toolbar +/- zoom controls. */
export function captureViewportCenterAnchor(
  viewport: HTMLElement,
  stage: HTMLElement,
): ZoomAnchor {
  const vpRect = viewport.getBoundingClientRect()
  const stageRect = stage.getBoundingClientRect()
  const halfW = viewport.clientWidth / 2
  const halfH = viewport.clientHeight / 2
  return {
    fx: (vpRect.left + halfW - stageRect.left) / Math.max(stageRect.width, 1),
    fy: (vpRect.top + halfH - stageRect.top) / Math.max(stageRect.height, 1),
    cursorX: halfW,
    cursorY: halfH,
  }
}

/** Adjust scrollLeft/scrollTop after layout resize so the anchored point stays under the cursor. */
export function applyZoomAnchor(
  viewport: HTMLElement,
  stage: HTMLElement,
  anchor: ZoomAnchor,
): void {
  const vpRect = viewport.getBoundingClientRect()
  const stageRect = stage.getBoundingClientRect()
  const stageContentLeft = stageRect.left - vpRect.left + viewport.scrollLeft
  const stageContentTop = stageRect.top - vpRect.top + viewport.scrollTop
  const targetX = stageContentLeft + anchor.fx * stageRect.width
  const targetY = stageContentTop + anchor.fy * stageRect.height
  viewport.scrollLeft = Math.max(0, Math.round(targetX - anchor.cursorX))
  viewport.scrollTop = Math.max(0, Math.round(targetY - anchor.cursorY))
}
