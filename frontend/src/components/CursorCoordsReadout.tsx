import { useCallback, useLayoutEffect, useRef, useState } from 'react'
import type { CursorCoords, CursorEmitter } from '../utils/cursorEmitter'

interface CursorCoordsReadoutProps {
  emitter: CursorEmitter
}

function applyCoordsToDom(
  pill: HTMLSpanElement,
  textNodeRef: { current: Text | null },
  snapElRef: { current: HTMLSpanElement | null },
  coords: CursorCoords,
): void {
  const text = `X: ${coords.xMm} mm · Y: ${coords.yMm} mm`
  let textNode = textNodeRef.current
  if (!textNode || textNode.parentNode !== pill) {
    if (pill.firstChild && pill.firstChild.nodeType === 3) {
      textNode = pill.firstChild as Text
      if (textNode.nodeValue !== text) {
        textNode.nodeValue = text
      }
    } else {
      textNode = document.createTextNode(text)
      pill.prepend(textNode)
    }
    textNodeRef.current = textNode
  } else if (textNode.nodeValue !== text) {
    textNode.nodeValue = text
  }

  const label = coords.snapLabel
  let snapEl = snapElRef.current
  if (!snapEl || snapEl.parentNode !== pill) {
    const existing = pill.firstElementChild
    snapEl = existing && existing.tagName === 'SPAN' ? (existing as HTMLSpanElement) : null
    snapElRef.current = snapEl
  }
  if (label) {
    if (!snapEl) {
      snapEl = document.createElement('span')
      snapEl.className = 'sb-snap-tag'
      pill.append(snapEl)
      snapElRef.current = snapEl
    }
    if (snapEl.textContent !== label) {
      snapEl.textContent = label
    }
  } else if (snapEl) {
    snapEl.remove()
    snapElRef.current = null
  }
}

export function CursorCoordsReadout({ emitter }: CursorCoordsReadoutProps) {
  const [visible, setVisible] = useState<boolean>(() => emitter.get() !== null)
  const wantVisibleRef = useRef<boolean>(visible)
  const pillRef = useRef<HTMLSpanElement | null>(null)
  const textNodeRef = useRef<Text | null>(null)
  const snapElRef = useRef<HTMLSpanElement | null>(null)

  const setPillRef = useCallback((node: HTMLSpanElement | null) => {
    pillRef.current = node
    if (!node) {
      textNodeRef.current = null
      snapElRef.current = null
    }
  }, [])

  useLayoutEffect(() => {
    const pill = pillRef.current
    const latest = emitter.get()
    if (visible && pill && latest) {
      applyCoordsToDom(pill, textNodeRef, snapElRef, latest)
    } else if (!visible) {
      textNodeRef.current = null
      snapElRef.current = null
    }
  }, [emitter, visible])

  useLayoutEffect(() => {
    const sync = (coords: CursorCoords | null) => {
      if (coords === null) {
        // Keep textNodeRef/snapElRef intact while pill is still mounted so a
        // same-tick emit(null) + emit(coords) updates the existing nodes in place.
        if (wantVisibleRef.current) {
          wantVisibleRef.current = false
          setVisible(false)
        }
        return
      }
      const pill = pillRef.current
      if (pill && wantVisibleRef.current) {
        applyCoordsToDom(pill, textNodeRef, snapElRef, coords)
        return
      }
      wantVisibleRef.current = true
      if (pill) {
        applyCoordsToDom(pill, textNodeRef, snapElRef, coords)
      }
      setVisible(true)
    }

    sync(emitter.get())
    return emitter.subscribe(sync)
  }, [emitter])

  if (!visible) return null
  return <span ref={setPillRef} className="sb-pill mono" id="cursorCoordsReadout" />
}
