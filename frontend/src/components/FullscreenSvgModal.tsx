import { useMemo, useState } from 'react'
import { sanitizeSvgMarkup } from '../utils/sanitize'

interface FullscreenSvgModalProps {
  uiLang?: 'en' | 'el'
  title: string
  svgMarkup: string | null
  onClose: () => void
}

export function FullscreenSvgModal({
  uiLang = 'en',
  title,
  svgMarkup,
  onClose,
}: FullscreenSvgModalProps) {
  const isEl = uiLang === 'el'
  const [zoomPct, setZoomPct] = useState<number>(100)
  const safeSvgMarkup = useMemo(
    () => (svgMarkup ? sanitizeSvgMarkup(svgMarkup) : ''),
    [svgMarkup],
  )
  if (!svgMarkup) return null

  const saveSvg = () => {
    const blob = new Blob([svgMarkup], { type: 'image/svg+xml;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `${title.replace(/[^A-Za-z0-9_-]+/g, '_')}.svg`
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(url)
  }

  return (
    <div
      id="fsModal"
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label={title}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
    >
      <div className="fs-modal">
        <div className="fs-hdr">
          <strong>{title}</strong>
          <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
            <button
              type="button"
              className="btn btn-secondary btn-xs"
              title={isEl ? 'Σμίκρυνση' : 'Zoom Out'}
              onClick={() => setZoomPct((z) => Math.max(50, z - 25))}
            >
              −
            </button>
            <span style={{ fontSize: '11.5px' }}>{zoomPct}%</span>
            <button
              type="button"
              className="btn btn-secondary btn-xs"
              title={isEl ? 'Μεγέθυνση' : 'Zoom In'}
              onClick={() => setZoomPct((z) => Math.min(350, z + 25))}
            >
              +
            </button>
            <button
              type="button"
              className="btn btn-secondary btn-xs"
              onClick={() => setZoomPct(100)}
            >
              {isEl ? 'Προσαρμογή' : 'Fit'}
            </button>
            <button type="button" className="btn btn-secondary btn-xs" onClick={saveSvg}>
              {isEl ? 'Αποθήκευση SVG' : 'Save SVG'}
            </button>
            <button type="button" className="btn btn-active btn-xs" onClick={onClose}>
              {isEl ? 'Κλείσιμο (Esc)' : 'Close (Esc)'}
            </button>
          </div>
        </div>
        <div className="fs-body">
          <div
            style={{ width: `${zoomPct}%`, minWidth: '100%' }}
            dangerouslySetInnerHTML={{ __html: safeSvgMarkup }}
          />
        </div>
      </div>
    </div>
  )
}
