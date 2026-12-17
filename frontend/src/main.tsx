import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import '@fontsource/ibm-plex-sans/latin-400.css'
import '@fontsource/ibm-plex-sans/latin-500.css'
import '@fontsource/ibm-plex-sans/latin-600.css'
import '@fontsource/ibm-plex-sans/latin-700.css'
import '@fontsource/ibm-plex-sans/latin-ext-400.css'
import '@fontsource/ibm-plex-sans/latin-ext-500.css'
import '@fontsource/ibm-plex-sans/latin-ext-600.css'
import '@fontsource/ibm-plex-sans/latin-ext-700.css'
import '@fontsource/ibm-plex-sans/greek-400.css'
import '@fontsource/ibm-plex-sans/greek-500.css'
import '@fontsource/ibm-plex-sans/greek-600.css'
import '@fontsource/ibm-plex-sans/greek-700.css'
import '@fontsource/ibm-plex-mono/latin-400.css'
import '@fontsource/ibm-plex-mono/latin-500.css'
import '@fontsource/ibm-plex-mono/latin-600.css'
import '@fontsource/ibm-plex-mono/latin-ext-400.css'
import '@fontsource/ibm-plex-mono/latin-ext-500.css'
import '@fontsource/ibm-plex-mono/latin-ext-600.css'
import './styles/tokens.css'
import './styles/layout.css'
import './styles/components.css'
import './styles/blueprint.css'
import './styles/studio-theme.css'
import { App } from './App'
import { ErrorBoundary } from './components/ErrorBoundary'
import { loadDict } from './i18n'
import type { UiLang } from './types/cyelec'

function detectInitialLang(): UiLang {
  try {
    const el = document.getElementById('cyelec-config')
    const raw = el?.textContent?.trim() ?? ''
    if (raw.startsWith('{')) {
      const parsed = JSON.parse(raw) as { uiLang?: string }
      if (parsed.uiLang === 'el') return 'el'
    }
  } catch {
    // Ignore malformed placeholder config tag in Vite dev mode
  }
  if (window.__CYELEC_CONFIG__?.uiLang === 'el') return 'el'
  if (window.location.pathname.startsWith('/el') || window.location.search.includes('lang=el')) {
    return 'el'
  }
  return 'en'
}

async function mountApp() {
  const lang = detectInitialLang()
  if (lang !== 'en') {
    await loadDict(lang)
  }
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <ErrorBoundary>
        <App />
      </ErrorBoundary>
    </StrictMode>,
  )
}

void mountApp()
