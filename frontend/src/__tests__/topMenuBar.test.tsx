import { fireEvent, render } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { TopMenuBar } from '../components/TopMenuBar'
import { getDict } from '../i18n'
import type { AuthSession, CyElecBootstrapConfig } from '../types/cyelec'

const BASE_CONFIG: CyElecBootstrapConfig = {
  uiLang: 'en',
  version: '0.1.0',
  showApiDocs: false,
  ifcAvailable: true,
  dwgAvailable: true,
  ocrAvailable: true,
  authRequired: false,
  inviteCodeRequired: false,
  guideTabHtml: '',
}

const ANON_SESSION: AuthSession = {
  token: null,
  apiKey: '',
  tenantId: '',
  user: null,
}

function renderBar() {
  return render(
    <TopMenuBar
      config={BASE_CONFIG}
      dict={getDict('en')}
      session={ANON_SESSION}
      activeProjectLabel="3-Bed Cyprus Apartment"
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
    />,
  )
}

describe('TopMenuBar hover-then-click dropdown behavior', () => {
  it('keeps an adjacent menu open when clicked right after hover-switching, then closes on second click', () => {
    renderBar()
    const fileBtn = document.getElementById('topMenu_file') as HTMLButtonElement
    const drawingsBtn = document.getElementById('topMenu_drawings') as HTMLButtonElement
    expect(fileBtn).not.toBeNull()
    expect(drawingsBtn).not.toBeNull()

    // Click File -> opens
    fireEvent.click(fileBtn)
    expect(fileBtn.getAttribute('aria-expanded')).toBe('true')

    // Click File again immediately -> closes (was click-opened, not hover-opened)
    fireEvent.click(fileBtn)
    expect(fileBtn.getAttribute('aria-expanded')).toBe('false')

    // Re-open File, hover onto Drawings, then click Drawings immediately (desktop user / Playwright sequence)
    fireEvent.click(fileBtn)
    expect(fileBtn.getAttribute('aria-expanded')).toBe('true')
    fireEvent.mouseEnter(drawingsBtn)
    expect(drawingsBtn.getAttribute('aria-expanded')).toBe('true')

    fireEvent.click(drawingsBtn)
    expect(drawingsBtn.getAttribute('aria-expanded')).toBe('true')
    const menuItems = document.querySelectorAll('.menu-dropdown .menu-item-btn')
    expect(menuItems.length).toBeGreaterThanOrEqual(4)

    // Subsequent click on Drawings closes it
    fireEvent.click(drawingsBtn)
    expect(drawingsBtn.getAttribute('aria-expanded')).toBe('false')
  })

  it('closes an open menu on Escape', () => {
    renderBar()
    const drawingsBtn = document.getElementById('topMenu_drawings') as HTMLButtonElement
    fireEvent.click(drawingsBtn)
    expect(drawingsBtn.getAttribute('aria-expanded')).toBe('true')
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(drawingsBtn.getAttribute('aria-expanded')).toBe('false')
  })
})
