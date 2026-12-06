export interface CursorCoords {
  xMm: number
  yMm: number
  snapLabel?: string
}

export type CursorListener = (coords: CursorCoords | null) => void

export interface CursorEmitter {
  emit: (coords: CursorCoords | null) => void
  get: () => CursorCoords | null
  subscribe: (listener: CursorListener) => () => void
}

const sameNum = (a: number, b: number): boolean => a === b || (Number.isNaN(a) && Number.isNaN(b))

export function createCursorEmitter(): CursorEmitter {
  let current: CursorCoords | null = null
  const listeners = new Set<CursorListener>()

  const emit = (coords: CursorCoords | null): void => {
    if (
      coords === current ||
      (coords !== null &&
        current !== null &&
        sameNum(coords.xMm, current.xMm) &&
        sameNum(coords.yMm, current.yMm) &&
        (coords.snapLabel ?? '') === (current.snapLabel ?? ''))
    ) {
      return
    }
    current = coords
    for (const listener of listeners) {
      listener(current)
    }
  }

  const get = (): CursorCoords | null => current

  const subscribe = (listener: CursorListener): (() => void) => {
    listeners.add(listener)
    return () => {
      listeners.delete(listener)
    }
  }

  return { emit, get, subscribe }
}
