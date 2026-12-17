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

describe('TopMenuBar lean 4-tab CAD ribbon (zero dropdowns, zero duplicates)', () => {
  it('opens CAD by default with 4 lean top tabs, zero dropdown overlays, and supports minimize/expand', () => {
    renderBar()
    const projectBtn = document.getElementById('topMenu_project') as HTMLButtonElement
    const toolsBtn = document.getElementById('topMenu_tools') as HTMLButtonElement
    const sheetsBtn = document.getElementById('topMenu_sheets') as HTMLButtonElement
    const calcsBtn = document.getElementById('topMenu_calcs') as HTMLButtonElement
    const collapseBtn = document.getElementById('btnToggleRibbon') as HTMLButtonElement

    expect(projectBtn).not.toBeNull()
    expect(toolsBtn).not.toBeNull()
    expect(sheetsBtn).not.toBeNull()
    expect(calcsBtn).not.toBeNull()
    expect(document.querySelectorAll('.menubar-trigger')).toHaveLength(4)
    expect(toolsBtn.getAttribute('aria-selected')).toBe('true')
    expect(document.querySelectorAll('.menu-dropdown').length).toBe(0)
    expect(document.getElementById('cadToolStrip')).not.toBeNull()
    expect(document.querySelectorAll('#cadRibbonDeck .rb-tile').length).toBeGreaterThanOrEqual(12)

    // Switch to Project ribbon tab -> upload, files, compact sample selector, specs & cloud
    fireEvent.click(projectBtn)
    expect(projectBtn.getAttribute('aria-selected')).toBe('true')
    expect(document.querySelectorAll('.menu-dropdown').length).toBe(0)
    expect(document.getElementById('menuUploadPlan')).not.toBeNull()
    expect(document.getElementById('rbSampleSel')).not.toBeNull()
    expect(document.getElementById('rbNav_supply')).not.toBeNull()
    expect(document.getElementById('rbNav_systems')).not.toBeNull()

    // Switch to Sheets ribbon tab -> all 13 floorplans & schematics cleanly organized
    fireEvent.click(sheetsBtn)
    expect(sheetsBtn.getAttribute('aria-selected')).toBe('true')
    expect(document.querySelectorAll('.menu-dropdown').length).toBe(0)
    expect(document.querySelectorAll('#cadRibbonDeck .rb-panel-cap')).toHaveLength(2)
    expect(document.querySelectorAll('#cadRibbonDeck .rb-tile-ico svg')).toHaveLength(13)

    // Switch to Calcs & Export ribbon tab -> circuits, audit, deliverables & reference
    fireEvent.click(calcsBtn)
    expect(calcsBtn.getAttribute('aria-selected')).toBe('true')
    expect(document.getElementById('rbNav_circuits')).not.toBeNull()
    expect(document.getElementById('rbNav_boq')).not.toBeNull()
    expect(document.getElementById('rbNav_eac_form')).not.toBeNull()
    expect(document.getElementById('rbNav_export')).not.toBeNull()
    expect(document.getElementById('rbNav_knowledge')).not.toBeNull()

    // Minimize & re-expand ribbon deck
    fireEvent.click(collapseBtn)
    expect(document.getElementById('cadRibbonDeck')).toBeNull()
    fireEvent.click(sheetsBtn)
    expect(document.getElementById('cadRibbonDeck')).not.toBeNull()
  })

  it('returns to CAD ribbon tab on Escape when browsing another tab', () => {
    renderBar()
    const sheetsBtn = document.getElementById('topMenu_sheets') as HTMLButtonElement
    const toolsBtn = document.getElementById('topMenu_tools') as HTMLButtonElement
    fireEvent.click(sheetsBtn)
    expect(sheetsBtn.getAttribute('aria-selected')).toBe('true')
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(toolsBtn.getAttribute('aria-selected')).toBe('true')
    expect(document.getElementById('cadToolStrip')).not.toBeNull()
  })
})
