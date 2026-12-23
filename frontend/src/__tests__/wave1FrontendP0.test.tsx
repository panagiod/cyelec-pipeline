import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { resolveShortcutKey } from '../utils/shortcuts'
import { agentReconstructApi } from '../api/client'
import { createInitialCadLayerState } from '../cad/layers'
import { FullscreenSvgModal } from '../components/FullscreenSvgModal'
import { TopMenuBar } from '../components/TopMenuBar'
import { getDict } from '../i18n'
import type { AuthSession, CyElecBootstrapConfig } from '../types/cyelec'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

const BASE_CONFIG: CyElecBootstrapConfig = {
  uiLang: 'en',
  version: '1.0.0',
  authRequired: false,
  stripeConfigured: false,
  inviteCodeRequired: false,
  emailConfigured: false,
  agentIngestAvailable: true,
  showApiDocs: false,
  ifcAvailable: true,
  dwgAvailable: true,
  ocrAvailable: true,
  guideTabHtml: '',
}

const ANON_SESSION: AuthSession = {
  token: null,
  apiKey: '',
  tenantId: 'anonymous',
  user: null,
}

describe('Wave 1 Frontend P0 regressions', () => {
  it('resolveShortcutKey maps Greek EL keyboard events via e.code and falls back to e.key', () => {
    expect(resolveShortcutKey({ code: 'KeyZ', key: 'ζ' })).toBe('z')
    expect(resolveShortcutKey({ code: 'KeyV', key: 'ω' })).toBe('v')
    expect(resolveShortcutKey({ code: 'KeyH', key: 'η' })).toBe('h')
    expect(resolveShortcutKey({ code: 'KeyM', key: 'μ' })).toBe('m')
    expect(resolveShortcutKey({ code: 'BracketLeft', key: '[' })).toBe('[')
    expect(resolveShortcutKey({ code: 'BracketRight', key: ']' })).toBe(']')
    // Fallback when synthetic events omit e.code
    expect(resolveShortcutKey({ code: '', key: 'R' })).toBe('r')
  })

  it('TopMenuBar #langSwitch intercepts plain click for reload-free EN/EL toggle', () => {
    const onSwitchUiLang = vi.fn()
    render(
      <TopMenuBar
        config={BASE_CONFIG}
        dict={getDict('en')}
        session={ANON_SESSION}
        activeProjectLabel="Demo"
        hasUploadedFile={false}
        canUndo={false}
        canRedo={false}
        pendingCount={0}
        isDownloading={false}
        downloadDisabled={false}
        onTriggerUpload={vi.fn()}
        onSelectDemo={vi.fn()}
        onClearUpload={vi.fn()}
        onNavigate={vi.fn()}
        onOpenPlanSheet={vi.fn()}
        onOpenCadDrawer={vi.fn()}
        onSelectTool={vi.fn()}
        onStartRelocate={vi.fn()}
        onUndo={vi.fn()}
        onRedo={vi.fn()}
        onRecalculate={vi.fn()}
        onResetOverrides={vi.fn()}
        onDownloadZip={vi.fn()}
        onOpenHowToUse={vi.fn()}
        onOpenAuth={vi.fn()}
        onLogout={vi.fn()}
        onSwitchUiLang={onSwitchUiLang}
      />,
    )

    const elLink = screen.getByTitle('Ελληνικά')
    const ev = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 })
    elLink.dispatchEvent(ev)
    expect(ev.defaultPrevented).toBe(true)
    expect(onSwitchUiLang).toHaveBeenCalledWith('el')

    // Ctrl+click keeps native open-in-new-tab behavior
    const ctrlEv = new MouseEvent('click', {
      bubbles: true,
      cancelable: true,
      button: 0,
      ctrlKey: true,
    })
    elLink.dispatchEvent(ctrlEv)
    expect(ctrlEv.defaultPrevented).toBe(false)
    expect(onSwitchUiLang).toHaveBeenCalledTimes(1)
  })

  it('FullscreenSvgModal bakes active CAD layers into saved SVG and defers URL revocation', async () => {
    const blobs: Blob[] = []
    const revokeSpy = vi.fn()
    const origCreate = URL.createObjectURL
    const origRevoke = URL.revokeObjectURL
    Object.defineProperty(URL, 'createObjectURL', {
      configurable: true,
      value: (b: Blob) => {
        blobs.push(b)
        return 'blob:cyelec-fs-test'
      },
    })
    Object.defineProperty(URL, 'revokeObjectURL', {
      configurable: true,
      value: revokeSpy,
    })
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    const timeoutSpy = vi.spyOn(window, 'setTimeout')

    try {
      const layerState = createInitialCadLayerState()
      const hiddenSockets = {
        ...layerState,
        layers: layerState.layers.map((l) => (l.id === 'e_sockets' ? { ...l, visible: false } : l)),
      }
      render(
        <FullscreenSvgModal
          title="E100_GF"
          svgMarkup='<svg xmlns="http://www.w3.org/2000/svg"><style></style><g data-cad-layer="e_sockets"></g></svg>'
          layerState={hiddenSockets}
          onClose={vi.fn()}
        />,
      )
      fireEvent.click(screen.getByText('Save SVG'))
      expect(clickSpy).toHaveBeenCalledTimes(1)
      expect(blobs).toHaveLength(1)
      const text = (await blobs[0]?.text()) ?? ''
      expect(text).toContain('CyElec CAD Layer Export State')
      expect(text).toContain('[data-cad-layer="e_sockets"]')
      // Deferred revocation (not revoked synchronously during click)
      expect(revokeSpy).not.toHaveBeenCalled()
      expect(timeoutSpy).toHaveBeenCalled()
    } finally {
      Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: origCreate })
      Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: origRevoke })
    }
  })

  it('agentReconstructApi stages files > 20 MiB via /v1/uploads/init instead of direct multipart upload', async () => {
    const seenUrls: string[] = []
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input.toString()
      seenUrls.push(url)
      if (url === '/v1/uploads/init') {
        return new Response(
          JSON.stringify({
            upload_id: 'upl_big_agent_1',
            mode: 'gcs_signed_put',
            upload_url: 'https://storage.googleapis.com/cyelec-bucket/upl_big_agent_1',
            headers: {
              'Content-Type': 'application/pdf',
              'x-goog-content-length-range': '1,25065536',
            },
            max_bytes: 25065536,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      if (url.startsWith('https://storage.googleapis.com/')) {
        const hdrs = init?.headers as Record<string, string> | undefined
        expect(hdrs?.['x-goog-content-length-range']).toBe('1,25065536')
        return new Response('', { status: 200 })
      }
      if (url === '/v1/ingest/agent/reconstruct') {
        const fd = init?.body as FormData
        expect(fd.get('upload_id')).toBe('upl_big_agent_1')
        expect(fd.get('file')).toBeNull()
        return new Response(
          JSON.stringify({
            model_used: 'gemini-2.5-flash-lite',
            cost_usd: 0.01,
            floors: [],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      return new Response('not found', { status: 404 })
    })
    vi.stubGlobal('fetch', fetchMock)

    const bigFile = new File(['x'], 'large_plan.pdf', { type: 'application/pdf' })
    Object.defineProperty(bigFile, 'size', { value: 25 * 1024 * 1024 })

    await agentReconstructApi(bigFile, ANON_SESSION)
    expect(seenUrls).toEqual([
      '/v1/uploads/init',
      'https://storage.googleapis.com/cyelec-bucket/upl_big_agent_1',
      '/v1/ingest/agent/reconstruct',
    ])
  })
})
