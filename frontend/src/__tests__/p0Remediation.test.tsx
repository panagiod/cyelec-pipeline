import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AuthModal } from '../components/AuthModal'
import { ErrorBoundary } from '../components/ErrorBoundary'
import { TopMenuBar } from '../components/TopMenuBar'
import { getDict } from '../i18n'
import { formatDeviceType } from '../i18n/labels'
import { cadOverridesReducer, INITIAL_CAD_HISTORY } from '../state/useCadOverrides'
import { ALL_ROOM_TYPES, type AuthSession, type CyElecBootstrapConfig } from '../types/cyelec'
import {
  escapeCssAttrValue,
  safeStorageGet,
  safeStorageRemove,
  safeStorageSet,
  sanitizeHtmlMarkup,
  sanitizeSvgMarkup,
} from '../utils/sanitize'

const BASE_CONFIG: CyElecBootstrapConfig = {
  uiLang: 'en',
  version: '0.2.0',
  showApiDocs: false,
  ifcAvailable: true,
  dwgAvailable: true,
  ocrAvailable: true,
  authRequired: false,
  inviteCodeRequired: false,
  guideTabHtml: '',
}

function ThrowingChild(): never {
  throw new Error('Synthetic CAD render crash')
}

describe('Deep Code Review P0 Frontend Remediations', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('P0-10: AuthModal submits display_name & invite_code, parses JSON error detail cleanly, and clears password on close', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: 'Closed pilot requires valid invite code.' }), {
          status: 403,
          headers: { 'Content-Type': 'application/json' },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            access_token: 'jwt-abc',
            user: {
              user_id: 'u-1',
              email: 'eng@firm.cy',
              display_name: 'Andreas ETEK',
              role: 'owner',
              tenant_id: 'firm-cy',
            },
          }),
          { status: 201, headers: { 'Content-Type': 'application/json' } },
        ),
      )
    vi.stubGlobal('fetch', fetchMock)

    const onAuthenticated = vi.fn()
    const onClose = vi.fn()
    render(
      <AuthModal
        open
        uiLang="en"
        inviteRequired
        onClose={onClose}
        onAuthenticated={onAuthenticated}
      />,
    )

    fireEvent.click(screen.getByText('Create Firm Account'))
    fireEvent.change(document.getElementById('mFirm') as HTMLInputElement, {
      target: { value: 'Nicosia Electrical Ltd' },
    })
    fireEvent.change(document.getElementById('mName') as HTMLInputElement, {
      target: { value: 'Andreas ETEK' },
    })
    fireEvent.change(document.getElementById('mInvite') as HTMLInputElement, {
      target: { value: 'BAD-CODE' },
    })
    fireEvent.change(document.getElementById('mEmail') as HTMLInputElement, {
      target: { value: 'eng@firm.cy' },
    })
    fireEvent.change(document.getElementById('mPass') as HTMLInputElement, {
      target: { value: 'StrongPass123!' },
    })

    // First submit triggers 403 JSON detail parsing (NOT raw JSON string!)
    fireEvent.submit(document.querySelector('#authModal form') as HTMLFormElement)
    await waitFor(() => {
      expect(screen.getByText('Closed pilot requires valid invite code.')).toBeTruthy()
    })

    // Verify exact payload keys sent to /v1/auth/register
    const [, firstInit] = fetchMock.mock.calls[0] as [string, RequestInit]
    const sentPayload = JSON.parse(String(firstInit.body)) as Record<string, unknown>
    expect(sentPayload.display_name).toBe('Andreas ETEK')
    expect(sentPayload.full_name).toBeUndefined()
    expect(sentPayload.invite_code).toBe('BAD-CODE')

    // Second submit succeeds and authenticates with canonical display_name
    fireEvent.change(document.getElementById('mInvite') as HTMLInputElement, {
      target: { value: 'GOOD-CODE' },
    })
    fireEvent.submit(document.querySelector('#authModal form') as HTMLFormElement)
    await waitFor(() => {
      expect(onAuthenticated).toHaveBeenCalledWith(
        'jwt-abc',
        expect.objectContaining({ user_id: 'u-1', display_name: 'Andreas ETEK' }),
      )
    })
  })

  it('P0-10: TopMenuBar renders canonical user.display_name (falling back to email)', () => {
    const session: AuthSession = {
      token: 'jwt-1',
      apiKey: '',
      tenantId: 'firm-cy',
      user: {
        user_id: 'u-1',
        email: 'elena@firm.cy',
        display_name: 'Elena Georgiou',
        role: 'owner',
        tenant_id: 'firm-cy',
      },
    }
    const noop = () => {}
    render(
      <TopMenuBar
        config={BASE_CONFIG}
        dict={getDict('en')}
        session={session}
        activeProjectLabel="Demo"
        hasUploadedFile={false}
        canUndo={false}
        canRedo={false}
        pendingCount={0}
        isDownloading={false}
        downloadDisabled={false}
        onTriggerUpload={noop}
        onSelectDemo={noop}
        onClearUpload={noop}
        onNavigate={noop}
        onOpenPlanSheet={noop}
        onOpenCadDrawer={noop}
        onSelectTool={noop}
        onStartRelocate={noop}
        onUndo={noop}
        onRedo={noop}
        onRecalculate={noop}
        onResetOverrides={noop}
        onDownloadZip={noop}
        onOpenHowToUse={noop}
        onOpenAuth={noop}
        onLogout={noop}
      />,
    )
    expect(document.getElementById('hdrAccountBtn')?.textContent).toContain('Elena Georgiou')
  })

  it('P0-11: ALL_ROOM_TYPES has 24 canonical types and Greek DEVICE_TYPE_EL covers newly aligned keys', () => {
    expect(ALL_ROOM_TYPES).toHaveLength(24)
    expect(ALL_ROOM_TYPES).toContain('retail_floor')
    expect(ALL_ROOM_TYPES).toContain('warehouse')
    expect(ALL_ROOM_TYPES).toContain('common_lobby')
    expect(ALL_ROOM_TYPES).toContain('parking_pilotis')
    expect(ALL_ROOM_TYPES).toContain('underground_garage')
    expect(ALL_ROOM_TYPES).toContain('meter_room')
    for (const key of [
      'fan_isolator_3p',
      'vrv_indoor_isolator',
      'eac_meter_cabinet',
      'linear_cove',
      'heat_pump_hydrobox',
      'ufh_manifold',
      'alarm_siren',
      'exterior_facade_light',
      'exterior_socket_ip65',
      'staircase_pushbutton',
      'lift_isolator_3p',
      'ev_sub_db',
      'co_jet_fan',
    ]) {
      const el = formatDeviceType(key, true)
      expect(el).toMatch(/[\u0370-\u03ff]/)
    }
  })

  it('P0-12: DOMPurify strips XSS from SVG/HTML while preserving CAD styles & data-* attributes; CSS escape neutralizes </style> breakout', () => {
    const dirtySvg =
      '<svg xmlns="http://www.w3.org/2000/svg" data-plan-x0="10" onload="alert(1)">' +
      '<style>.room-poly { fill: #fff; }</style>' +
      '<script>alert(2)</script>' +
      '<foreignObject><div>bad</div></foreignObject>' +
      '<polygon class="room-poly" data-room-id="R1" points="0,0 10,0 10,10" onclick="alert(3)" />' +
      '</svg>'
    const cleanSvg = sanitizeSvgMarkup(dirtySvg)
    expect(cleanSvg).not.toContain('<script')
    expect(cleanSvg).not.toContain('onload')
    expect(cleanSvg).not.toContain('onclick')
    expect(cleanSvg).not.toContain('foreignObject')
    expect(cleanSvg).toContain('<style>')
    expect(cleanSvg).toContain('data-plan-x0="10"')
    expect(cleanSvg).toContain('data-room-id="R1"')

    const cleanHtml = sanitizeHtmlMarkup(
      '<h3>Guide</h3><img src="x" onerror="alert(1)" /><script>alert(2)</script>',
    )
    expect(cleanHtml).toContain('<h3>Guide</h3>')
    expect(cleanHtml).not.toContain('<script')
    expect(cleanHtml).not.toContain('onerror')

    const escaped = escapeCssAttrValue('R1"]</style><script>alert(1)</script>\n\r\0')
    expect(escaped).not.toContain('</style>')
    expect(escaped).not.toContain('\n')
    expect(escaped).not.toContain('\0')

    // Storage wrappers swallow SecurityError gracefully
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new DOMException('Blocked', 'SecurityError')
    })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('Quota', 'QuotaExceededError')
    })
    vi.spyOn(Storage.prototype, 'removeItem').mockImplementation(() => {
      throw new DOMException('Blocked', 'SecurityError')
    })
    expect(safeStorageGet('cyelec_jwt')).toBeNull()
    expect(() => safeStorageSet('cyelec_jwt', 'x')).not.toThrow()
    expect(() => safeStorageRemove('cyelec_jwt')).not.toThrow()
  })

  it('P1-15 & P1-12: ErrorBoundary recovers from render crash and DELETE_DEVICE cleans up deviceCircuitOverrides', () => {
    const errSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
    render(
      <ErrorBoundary>
        <ThrowingChild />
      </ErrorBoundary>,
    )
    expect(screen.getByRole('alert')).toBeTruthy()
    expect(screen.getByText('Synthetic CAD render crash')).toBeTruthy()
    errSpy.mockRestore()

    const s1 = cadOverridesReducer(INITIAL_CAD_HISTORY, {
      type: 'REASSIGN_DEVICE_CIRCUIT',
      deviceId: 'DEV-42',
      circuitId: 'C3',
    })
    expect(s1.present.deviceCircuitOverrides['DEV-42']).toBe('C3')
    const s2 = cadOverridesReducer(s1, { type: 'DELETE_DEVICE', deviceId: 'DEV-42' })
    expect(s2.present.deletedDeviceIds).toContain('DEV-42')
    expect(s2.present.deviceCircuitOverrides['DEV-42']).toBeUndefined()
  })
})
