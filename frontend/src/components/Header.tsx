import type { I18nDict } from '../i18n'
import type { AuthSession, CyElecBootstrapConfig } from '../types/cyelec'

interface HeaderProps {
  config: CyElecBootstrapConfig
  dict: I18nDict
  session: AuthSession
  onOpenAuth: () => void
  onLogout: () => void
}

export function Header({ config, dict, session, onOpenAuth, onLogout }: HeaderProps) {
  const guideHref = config.uiLang === 'el' ? '/el/guide' : '/guide'
  return (
    <header className="wb-header">
      <div className="wb-brand">
        <img src="/logo.png" alt="CyElec" width={32} height={32} />
        <h1>{dict.appTitle}</h1>
      </div>
      <div className="wb-hdr-right">
        <div id="langSwitch" className="lang-switch" role="group" aria-label="Language">
          <a href="/" className={config.uiLang === 'en' ? 'active' : ''} title="English">
            EN
          </a>
          <a href="/el" className={config.uiLang === 'el' ? 'active' : ''} title="Ελληνικά">
            ΕΛ
          </a>
        </div>
        {session.user ? (
          <button
            id="hdrAccountBtn"
            type="button"
            className="acct-pill"
            onClick={onLogout}
            title={session.user.email}
          >
            {session.user.full_name} ({dict.signOut})
          </button>
        ) : (
          <button id="hdrAccountBtn" type="button" className="acct-pill" onClick={onOpenAuth}>
            {dict.signInRegister}
          </button>
        )}
        <a className="hdr-link" href={guideHref} target="_blank" rel="noopener noreferrer">
          {dict.userGuide}
        </a>
        {config.showApiDocs && (
          <a className="hdr-link" href="/docs" target="_blank" rel="noopener noreferrer">
            {dict.apiDocs}
          </a>
        )}
        <div className="hdr-meta">
          v{config.version} | {dict.metaStandard}
        </div>
      </div>
    </header>
  )
}
