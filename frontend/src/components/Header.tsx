import type { I18nDict } from '../i18n'
import type { AuthSession, CyElecBootstrapConfig } from '../types/cyelec'

export type WorkflowStage = 1 | 2 | 3 | 4

interface HeaderProps {
  config: CyElecBootstrapConfig
  dict: I18nDict
  session: AuthSession
  activeStage: WorkflowStage
  activeProjectLabel: string
  canUndo: boolean
  canRedo: boolean
  primaryButtonText: string
  primaryDisabled: boolean
  pendingCount: number
  isDownloading: boolean
  downloadDisabled: boolean
  showInspector: boolean
  onSelectStage: (stage: WorkflowStage) => void
  onUndo: () => void
  onRedo: () => void
  onPrimaryAction: () => void
  onDownloadZip: () => void
  onToggleInspector: () => void
  onOpenHowToUse: () => void
  onOpenAuth: () => void
  onLogout: () => void
}

export function Header({
  config,
  dict,
  session,
  activeStage,
  activeProjectLabel,
  canUndo,
  canRedo,
  primaryButtonText,
  primaryDisabled,
  pendingCount,
  isDownloading,
  downloadDisabled,
  showInspector,
  onSelectStage,
  onUndo,
  onRedo,
  onPrimaryAction,
  onDownloadZip,
  onToggleInspector,
  onOpenHowToUse,
  onOpenAuth,
  onLogout,
}: HeaderProps) {
  return (
    <header className="wb-header">
      <div className="wb-hdr-left">
        <button
          type="button"
          className="wb-brand wb-brand-btn"
          title={dict.appTitle}
          onClick={() => onSelectStage(1)}
        >
          <img src="/logo.png" alt="CyElec" width={26} height={26} />
          <div className="wb-brand-txt">
            <h1>CyElec</h1>
            {activeProjectLabel && <span className="wb-project-pill">{activeProjectLabel}</span>}
          </div>
        </button>

        <nav className="wb-stepper" aria-label="Workspaces">
          {(
            [
              [1, dict.stage1],
              [2, dict.stage2],
              [3, dict.stage3],
              [4, dict.stage4],
            ] as Array<[WorkflowStage, string]>
          ).map(([num, lbl]) => (
            <button
              key={num}
              id={`stageBtn_${num}`}
              type="button"
              className={`step-pill ${activeStage === num ? 'active' : ''}`}
              onClick={() => onSelectStage(num)}
            >
              {lbl}
            </button>
          ))}
        </nav>
      </div>

      <div className="wb-hdr-right">
        <div className="hdr-undo-group" role="group" aria-label="History">
          <button
            id="btnUndo"
            type="button"
            className="hdr-icon-btn"
            disabled={!canUndo}
            title={`${dict.undoBtn} (Ctrl+Z)`}
            onClick={onUndo}
          >
            ↶
          </button>
          <button
            id="btnRedo"
            type="button"
            className="hdr-icon-btn"
            disabled={!canRedo}
            title={`${dict.redoBtn} (Ctrl+Y)`}
            onClick={onRedo}
          >
            ↷
          </button>
        </div>

        <button
          id="btnRunSolve"
          type="button"
          className={`hdr-cta-primary ${pendingCount > 0 ? 'has-pending' : ''}`}
          disabled={primaryDisabled}
          onClick={onPrimaryAction}
        >
          {primaryButtonText}
        </button>

        <button
          id="btnDownloadZip"
          type="button"
          className="hdr-link"
          disabled={downloadDisabled}
          onClick={onDownloadZip}
        >
          {isDownloading ? dict.downloadingZipBtn : dict.downloadZipBtn}
        </button>

        <button
          id="btnHowToUse"
          type="button"
          className="hdr-link"
          onClick={onOpenHowToUse}
          title={dict.howToUseBtn}
        >
          ? {dict.howToUseBtn}
        </button>

        <button
          id="btnToggleInspector"
          type="button"
          className={`hdr-link ${showInspector ? 'is-on' : ''}`}
          onClick={onToggleInspector}
          title={dict.inspectorTitle}
        >
          ◧ {dict.toggleInspector}
        </button>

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
      </div>
    </header>
  )
}
