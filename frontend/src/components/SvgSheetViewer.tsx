import { useRef, useState } from 'react'

interface SvgSheetViewerProps {
  id: string
  title: string
  svgMarkup: string
  extraToolbar?: React.ReactNode
  relocateActive?: boolean
  onRelocateClick?: (xMm: number, yMm: number) => void
  onOpenFullscreen: (title: string, svgMarkup: string) => void
}

export function SvgSheetViewer({
  id,
  title,
  svgMarkup,
  extraToolbar,
  relocateActive = false,
  onRelocateClick,
  onOpenFullscreen,
}: SvgSheetViewerProps) {
  const [zoomPct, setZoomPct] = useState<number>(100)
  const containerRef = useRef<HTMLDivElement | null>(null)

  const handleDownloadSvg = () => {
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

  const handleViewportClick = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!relocateActive || !onRelocateClick || !containerRef.current) return
    const svgEl = containerRef.current.querySelector('svg')
    if (!svgEl) return
    const minx = Number.parseFloat(svgEl.getAttribute('data-minx') ?? '')
    const maxy = Number.parseFloat(svgEl.getAttribute('data-maxy') ?? '')
    const scale = Number.parseFloat(svgEl.getAttribute('data-scale') ?? '')
    const padLeft = Number.parseFloat(svgEl.getAttribute('data-pad-left') ?? '40')
    const padTop = Number.parseFloat(svgEl.getAttribute('data-pad-top') ?? '40')
    if (!Number.isFinite(minx) || !Number.isFinite(maxy) || !Number.isFinite(scale) || scale <= 0) {
      return
    }

    const rect = svgEl.getBoundingClientRect()
    const vb = svgEl.viewBox?.baseVal
    const vbW = vb && vb.width > 0 ? vb.width : rect.width
    const vbH = vb && vb.height > 0 ? vb.height : rect.height
    const sx = ((e.clientX - rect.left) / Math.max(rect.width, 1)) * vbW
    const sy = ((e.clientY - rect.top) / Math.max(rect.height, 1)) * vbH
    const xMm = Math.round(minx + (sx - padLeft) / scale)
    const yMm = Math.round(maxy - (sy - padTop) / scale)
    onRelocateClick(xMm, yMm)
  }

  return (
    <div>
      <div className="svg-toolbar">
        <div style={{ display: 'flex', alignItems: 'center', gap: '6px', flexWrap: 'wrap' }}>
          <strong style={{ fontSize: '12px', color: 'var(--navy-800)' }}>{title}</strong>
          {extraToolbar}
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: '4px', flexWrap: 'wrap' }}>
          <button
            type="button"
            className="btn btn-secondary btn-xs"
            data-zoom="out"
            onClick={() => setZoomPct((z) => Math.max(50, z - 25))}
          >
            −
          </button>
          <span
            id={`zoomLbl_${id}`}
            style={{ fontSize: '11px', minWidth: '38px', textAlign: 'center' }}
          >
            {zoomPct}%
          </span>
          <button
            type="button"
            className="btn btn-secondary btn-xs"
            data-zoom="in"
            onClick={() => setZoomPct((z) => Math.min(300, z + 25))}
          >
            +
          </button>
          <button
            type="button"
            className="btn btn-secondary btn-xs"
            data-zoom="fit"
            onClick={() => setZoomPct(100)}
          >
            Fit
          </button>
          <button
            type="button"
            className="btn btn-secondary btn-xs"
            onClick={() => onOpenFullscreen(title, svgMarkup)}
          >
            Fullscreen
          </button>
          <button type="button" className="btn btn-secondary btn-xs" onClick={handleDownloadSvg}>
            Save SVG
          </button>
        </div>
      </div>

      <div
        id={id}
        ref={containerRef}
        className="svg-viewport"
        style={{ cursor: relocateActive ? 'crosshair' : 'default' }}
        onClick={handleViewportClick}
      >
        <div
          style={{
            width: `${zoomPct}%`,
            minWidth: '100%',
            transformOrigin: 'top left',
          }}
          // Server-generated deterministic SVG from trusted FastAPI backend
          dangerouslySetInnerHTML={{ __html: svgMarkup }}
        />
      </div>
    </div>
  )
}
