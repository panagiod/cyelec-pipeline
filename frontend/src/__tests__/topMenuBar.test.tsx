import { fireEvent, render } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { AppNavSidebar } from '../components/AppNavSidebar'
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

describe('TopMenuBar AutoCAD/Revit tabbed top ribbon (zero dropdowns)', () => {
  it('opens CAD Tools by default as vertical icon-over-label tiles, switches tabs with zero dropdown overlays, and supports minimize/expand', () => {
    renderBar()
    const fileBtn = document.getElementById('topMenu_file') as HTMLButtonElement
    const drawingsBtn = document.getElementById('topMenu_drawings') as HTMLButtonElement
    const toolsBtn = document.getElementById('topMenu_tools') as HTMLButtonElement
    const collapseBtn = document.getElementById('btnToggleRibbon') as HTMLButtonElement
    expect(fileBtn).not.toBeNull()
    expect(drawingsBtn).not.toBeNull()
    expect(toolsBtn.getAttribute('aria-selected')).toBe('true')
    expect(document.querySelectorAll('.menu-dropdown').length).toBe(0)
    expect(document.getElementById('cadToolStrip')).not.toBeNull()
    expect(document.querySelectorAll('#cadRibbonDeck .rb-tile').length).toBeGreaterThanOrEqual(12)

    // Switch to File ribbon tab -> displays vertical tiles in top deck with NO dropdown popup
    fireEvent.click(fileBtn)
    expect(fileBtn.getAttribute('aria-selected')).toBe('true')
    expect(document.querySelectorAll('.menu-dropdown').length).toBe(0)
    expect(document.getElementById('menuUploadPlan')).not.toBeNull()

    // Switch to Drawings ribbon tab -> shows sectioned panels & crisp vector icons across the top
    fireEvent.click(drawingsBtn)
    expect(drawingsBtn.getAttribute('aria-selected')).toBe('true')
    expect(document.querySelectorAll('.menu-dropdown').length).toBe(0)
    expect(document.querySelectorAll('#cadRibbonDeck .rb-panel-cap').length).toBeGreaterThanOrEqual(2)
    expect(document.querySelectorAll('#cadRibbonDeck .rb-tile-ico svg').length).toBeGreaterThanOrEqual(12)

    // Minimize & re-expand ribbon deck
    fireEvent.click(collapseBtn)
    expect(document.getElementById('cadRibbonDeck')).toBeNull()
    fireEvent.click(drawingsBtn)
    expect(document.getElementById('cadRibbonDeck')).not.toBeNull()
  })

  it('returns to CAD Tools ribbon tab on Escape when browsing another tab', () => {
    renderBar()
    const drawingsBtn = document.getElementById('topMenu_drawings') as HTMLButtonElement
    const toolsBtn = document.getElementById('topMenu_tools') as HTMLButtonElement
    fireEvent.click(drawingsBtn)
    expect(drawingsBtn.getAttribute('aria-selected')).toBe('true')
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(toolsBtn.getAttribute('aria-selected')).toBe('true')
    expect(document.getElementById('cadToolStrip')).not.toBeNull()
  })
})

describe('AppNavSidebar Revit Project Browser', () => {
  it('renders crisp SVG symbols, collapses tree branches, updates hover hint, and supports icon-rail collapse', () => {
    const onNavigate = vi.fn()
    const onToggleCollapse = vi.fn()
    render(
      <AppNavSidebar
        uiLang="en"
        collapsed={false}
        activeTab="drawings"
        cadDrawer="none"
        roomCount={11}
        circuitCount={21}
        blockers={0}
        warnings={1}
        hasUploadedFile={false}
        onNavigate={onNavigate}
        onToggleCollapse={onToggleCollapse}
      />,
    )

    // Vector SVG icons on every navigation button
    expect(document.querySelectorAll('.nav-item-icon svg').length).toBeGreaterThanOrEqual(14)

    // Hovering updates the bottom quiet 1-line explanation hint
    const supplyBtn = document.getElementById('nav_supply') as HTMLButtonElement
    fireEvent.mouseEnter(supplyBtn)
    expect(document.querySelector('.nav-browser-hint')?.textContent).toContain('earthing')

    // Collapsing a Revit discipline group hides its child items and re-expanding restores them
    const firstGroupHdr = document.querySelector('.nav-group-hdr') as HTMLButtonElement
    expect(firstGroupHdr.getAttribute('aria-expanded')).toBe('true')
    fireEvent.click(firstGroupHdr)
    expect(firstGroupHdr.getAttribute('aria-expanded')).toBe('false')
    expect(document.getElementById('nav_supply')).toBeNull()
    fireEvent.click(firstGroupHdr)
    expect(document.getElementById('nav_supply')).not.toBeNull()

    // Collapse dock toggle button calls callback
    fireEvent.click(document.getElementById('btnCollapseNav') as HTMLButtonElement)
    expect(onToggleCollapse).toHaveBeenCalledTimes(1)
  })
})
