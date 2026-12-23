import { useCallback, useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'

export interface RichTooltipProps {
  title: string
  description: string
  badge?: string
  impact?: string
  side?: 'top' | 'bottom' | 'right' | 'left'
  children: React.ReactNode
}

interface PopoverPos {
  top: number
  left: number
  placement: 'top' | 'bottom' | 'right' | 'left'
}

const POPOVER_W = 264
const POPOVER_EST_H = 112
const MARGIN = 10

export function RichTooltip({
  title,
  description,
  badge,
  impact,
  side = 'bottom',
  children,
}: RichTooltipProps) {
  const triggerRef = useRef<HTMLSpanElement | null>(null)
  const timerRef = useRef<number | null>(null)
  const [pos, setPos] = useState<PopoverPos | null>(null)

  const computeAndShow = useCallback(() => {
    const el = triggerRef.current
    if (!el) return
    const rect = el.getBoundingClientRect()
    const vw = window.innerWidth
    const vh = window.innerHeight

    let placement = side
    if (side === 'right' && rect.right + POPOVER_W + MARGIN > vw) placement = 'bottom'
    if (side === 'left' && rect.left - POPOVER_W - MARGIN < 0) placement = 'right'
    if (side === 'bottom' && rect.bottom + POPOVER_EST_H + MARGIN > vh) placement = 'top'
    if (side === 'top' && rect.top - POPOVER_EST_H - MARGIN < 0) placement = 'bottom'

    let top = 0
    let left = 0
    if (placement === 'right') {
      top = Math.max(MARGIN, Math.min(vh - POPOVER_EST_H - MARGIN, rect.top - 4))
      left = Math.min(vw - POPOVER_W - MARGIN, rect.right + 10)
    } else if (placement === 'left') {
      top = Math.max(MARGIN, Math.min(vh - POPOVER_EST_H - MARGIN, rect.top - 4))
      left = Math.max(MARGIN, rect.left - POPOVER_W - 10)
    } else if (placement === 'top') {
      top = Math.max(MARGIN, rect.top - POPOVER_EST_H - 8)
      left = Math.max(MARGIN, Math.min(vw - POPOVER_W - MARGIN, rect.left + rect.width / 2 - POPOVER_W / 2))
    } else {
      top = Math.min(vh - POPOVER_EST_H - MARGIN, rect.bottom + 8)
      left = Math.max(MARGIN, Math.min(vw - POPOVER_W - MARGIN, rect.left + rect.width / 2 - POPOVER_W / 2))
    }
    setPos({ top, left, placement })
  }, [side])

  const scheduleShow = () => {
    if (timerRef.current !== null) window.clearTimeout(timerRef.current)
    timerRef.current = window.setTimeout(computeAndShow, 120)
  }

  const hideNow = () => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current)
      timerRef.current = null
    }
    setPos(null)
  }

  useEffect(() => {
    return () => {
      if (timerRef.current !== null) window.clearTimeout(timerRef.current)
    }
  }, [])

  return (
    <span
      ref={triggerRef}
      className="rtip-trigger"
      onMouseEnter={scheduleShow}
      onMouseLeave={hideNow}
      onFocus={scheduleShow}
      onBlur={hideNow}
      onClick={hideNow}
    >
      {children}
      {pos &&
        createPortal(
          <div
            className="rtip-popover"
            role="tooltip"
            style={{ top: `${pos.top}px`, left: `${pos.left}px`, width: `${POPOVER_W}px` }}
          >
            <div className="rtip-hdr">
              <strong>{title}</strong>
              {badge && <span className="rtip-badge mono">{badge}</span>}
            </div>
            <p className="rtip-desc">{description}</p>
            {impact && <div className="rtip-impact">→ {impact}</div>}
          </div>,
          document.body,
        )}
    </span>
  )
}

export function InfoBadge({
  title,
  description,
  badge,
  impact,
  side = 'top',
}: Omit<RichTooltipProps, 'children'>) {
  return (
    <RichTooltip title={title} description={description} badge={badge} impact={impact} side={side}>
      <span className="info-badge-dot" role="button" tabIndex={0} aria-label={title}>
        i
      </span>
    </RichTooltip>
  )
}
