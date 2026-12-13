import { useEffect, useRef, useState } from 'react'
import type { AuthSession } from '../types/cyelec'

interface AuthModalProps {
  open: boolean
  uiLang?: 'en' | 'el'
  inviteRequired: boolean
  emailConfigured?: boolean
  initialResetToken?: string
  onClose: () => void
  onAuthenticated: (token: string, user: NonNullable<AuthSession['user']>) => void
}

type AuthMode = 'login' | 'register' | 'forgot' | 'reset'

export function AuthModal({
  open,
  uiLang = 'en',
  inviteRequired,
  emailConfigured = false,
  initialResetToken = '',
  onClose,
  onAuthenticated,
}: AuthModalProps) {
  const isEl = uiLang === 'el'
  const [mode, setMode] = useState<AuthMode>(initialResetToken ? 'reset' : 'login')
  const [firmName, setFirmName] = useState('')
  const [fullName, setFullName] = useState('')
  const [inviteCode, setInviteCode] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [resetToken, setResetToken] = useState(initialResetToken)
  const [errMsg, setErrMsg] = useState('')
  const [infoMsg, setInfoMsg] = useState('')
  const [busy, setBusy] = useState(false)
  const submitAbortRef = useRef<AbortController | null>(null)

  useEffect(() => {
    if (!open && submitAbortRef.current) {
      submitAbortRef.current.abort()
      submitAbortRef.current = null
    }
    return () => {
      submitAbortRef.current?.abort()
      submitAbortRef.current = null
    }
  }, [open])

  if (!open) return null

  const switchMode = (next: AuthMode) => {
    setMode(next)
    setErrMsg('')
    setInfoMsg('')
  }

  const handleClose = () => {
    submitAbortRef.current?.abort()
    submitAbortRef.current = null
    setPassword('')
    setErrMsg('')
    setInfoMsg('')
    onClose()
  }

  const extractDetail = async (resp: Response): Promise<string> => {
    const txt = await resp.text()
    let detail = txt
    try {
      const parsed = JSON.parse(txt) as { detail?: unknown }
      if (typeof parsed.detail === 'string' && parsed.detail) {
        detail = parsed.detail
      } else if (Array.isArray(parsed.detail)) {
        detail = parsed.detail
          .map((item) =>
            typeof item === 'object' && item !== null && 'msg' in item
              ? String((item as { msg: unknown }).msg)
              : JSON.stringify(item),
          )
          .join('; ')
      }
    } catch {
      // Response body was plain text
    }
    return detail || `HTTP ${resp.status}`
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    submitAbortRef.current?.abort()
    const ac = new AbortController()
    submitAbortRef.current = ac
    setBusy(true)
    setErrMsg('')
    setInfoMsg('')
    try {
      if (mode === 'forgot') {
        const resp = await fetch('/v1/auth/forgot-password', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ email: email.trim() }),
          signal: ac.signal,
        })
        if (!resp.ok) throw new Error(await extractDetail(resp))
        const body = (await resp.json()) as { message?: string; email_configured?: boolean }
        setInfoMsg(
          isEl
            ? body.email_configured
              ? 'Εάν υπάρχει λογαριασμός με αυτό το email, έχει αποσταλεί σύνδεσμος επαναφοράς κωδικού (ισχύς 30 λεπτά).'
              : 'Το αίτημα καταχωρήθηκε. Η αποστολή email δεν είναι ενεργή σε αυτό το περιβάλλον — επικοινωνήστε με τον διαχειριστή του γραφείου σας.'
            : body.message ||
                'If an account exists for that email, a password reset link has been sent.',
        )
        return
      }

      if (mode === 'reset') {
        const resp = await fetch('/v1/auth/reset-password', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ token: resetToken.trim(), new_password: password }),
          signal: ac.signal,
        })
        if (!resp.ok) throw new Error(await extractDetail(resp))
        const body = (await resp.json()) as { email?: string }
        if (body.email) setEmail(body.email)
        setPassword('')
        setResetToken('')
        setMode('login')
        setInfoMsg(
          isEl
            ? 'Ο κωδικός πρόσβασης ενημερώθηκε επιτυχώς. Μπορείτε τώρα να συνδεθείτε.'
            : 'Password updated successfully. You can now sign in with your new password.',
        )
        return
      }

      const endpoint = mode === 'login' ? '/v1/auth/login' : '/v1/auth/register'
      const body =
        mode === 'login'
          ? { email: email.trim(), password }
          : {
              firm_name: firmName.trim(),
              display_name: fullName.trim(),
              email: email.trim(),
              password,
              invite_code: inviteCode.trim(),
            }
      const resp = await fetch(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
        signal: ac.signal,
      })
      if (!resp.ok) throw new Error(await extractDetail(resp))
      const data = (await resp.json()) as {
        access_token: string
        user: NonNullable<AuthSession['user']>
      }
      setPassword('')
      setErrMsg('')
      onAuthenticated(data.access_token, data.user)
      onClose()
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') return
      setErrMsg(
        err instanceof Error
          ? err.message
          : isEl
            ? 'Αποτυχία ταυτοποίησης'
            : 'Authentication failed',
      )
    } finally {
      if (submitAbortRef.current === ac) {
        submitAbortRef.current = null
        setBusy(false)
      }
    }
  }

  return (
    <div
      id="authModal"
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="authModalTitle"
      onClick={(e) => {
        if (e.target === e.currentTarget) handleClose()
      }}
    >
      <form className="modal-card" onSubmit={handleSubmit}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
          <img src="/logo.png" alt="CyElec" width={30} height={30} style={{ borderRadius: '6px' }} />
          <div>
            <h2
              id="authModalTitle"
              style={{ margin: 0, fontSize: '15px', color: 'var(--navy-900)' }}
            >
              {isEl ? 'CyElec — Πύλη Μηχανικών ΕΤΕΚ' : 'CyElec — ETEK Engineer Portal'}
            </h2>
            <div style={{ fontSize: '11px', color: 'var(--slate-500)' }}>
              {mode === 'forgot' || mode === 'reset'
                ? isEl
                  ? 'Επαναφορά κωδικού πρόσβασης με ασφαλή κωδικό μίας χρήσης'
                  : 'Self-serve password recovery with single-use reset token'
                : isEl
                  ? 'Συνδεθείτε ή εγγράψτε το ηλεκτρολογικό μελετητικό σας γραφείο'
                  : 'Sign in or register your Cyprus electrical engineering firm'}
            </div>
          </div>
        </div>

        <div style={{ display: 'flex', gap: '6px' }}>
          <button
            type="button"
            className={`btn btn-xs ${mode === 'login' ? 'btn-accent' : 'btn-secondary'}`}
            style={{ flex: 1 }}
            onClick={() => switchMode('login')}
          >
            {isEl ? 'Είσοδος' : 'Sign In'}
          </button>
          <button
            type="button"
            className={`btn btn-xs ${mode === 'register' ? 'btn-accent' : 'btn-secondary'}`}
            style={{ flex: 1 }}
            onClick={() => switchMode('register')}
          >
            {isEl ? 'Εγγραφή Γραφείου' : 'Create Firm Account'}
          </button>
        </div>

        {mode === 'register' && (
          <>
            <label className="field-label" htmlFor="mFirm">
              {isEl ? 'Επωνυμία Μελετητικού Γραφείου' : 'Consulting Firm Name'}
            </label>
            <input
              id="mFirm"
              className="input"
              required
              value={firmName}
              onChange={(e) => setFirmName(e.target.value)}
            />
            <label className="field-label" htmlFor="mName">
              {isEl ? 'Ονοματεπώνυμο Υπεύθυνου Μηχανικού' : 'Lead Engineer Full Name'}
            </label>
            <input
              id="mName"
              className="input"
              required
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
            />
            {inviteRequired && (
              <>
                <label className="field-label" htmlFor="mInvite">
                  {isEl ? 'Κωδικός Πρόσκλησης Πιλοτικού' : 'Pilot Invite Code'}
                </label>
                <input
                  id="mInvite"
                  className="input"
                  required={inviteRequired}
                  value={inviteCode}
                  onChange={(e) => setInviteCode(e.target.value)}
                />
              </>
            )}
          </>
        )}

        {(mode === 'login' || mode === 'register' || mode === 'forgot') && (
          <>
            <label className="field-label" htmlFor="mEmail">
              {isEl ? 'Επαγγελματικό Email' : 'Work Email'}
            </label>
            <input
              id="mEmail"
              className="input"
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </>
        )}

        {mode === 'reset' && (
          <>
            <label className="field-label" htmlFor="mResetToken">
              {isEl ? 'Κωδικός Επαναφοράς (Token)' : 'Password Reset Token'}
            </label>
            <input
              id="mResetToken"
              className="input mono"
              required
              minLength={16}
              placeholder={isEl ? 'Επικολλήστε τον κωδικό από το email' : 'Paste token from reset email'}
              value={resetToken}
              onChange={(e) => setResetToken(e.target.value)}
            />
          </>
        )}

        {(mode === 'login' || mode === 'register' || mode === 'reset') && (
          <>
            <label className="field-label" htmlFor="mPass">
              {mode === 'reset'
                ? isEl
                  ? 'Νέος Κωδικός Πρόσβασης (τουλ. 8 χαρακτήρες)'
                  : 'New Password (min. 8 characters)'
                : isEl
                  ? 'Κωδικός Πρόσβασης'
                  : 'Password'}
            </label>
            <input
              id="mPass"
              className="input"
              type="password"
              required
              minLength={8}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </>
        )}

        {mode === 'login' && (
          <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '11px' }}>
            <button
              id="forgotPasswordBtn"
              type="button"
              style={{
                background: 'none',
                border: 'none',
                padding: 0,
                color: 'var(--accent-600, #1d4ed8)',
                cursor: 'pointer',
                textDecoration: 'underline',
                fontSize: '11px',
              }}
              onClick={() => switchMode('forgot')}
            >
              {isEl ? 'Ξεχάσατε τον κωδικό;' : 'Forgot password?'}
            </button>
            <button
              id="enterResetTokenBtn"
              type="button"
              style={{
                background: 'none',
                border: 'none',
                padding: 0,
                color: 'var(--slate-500)',
                cursor: 'pointer',
                fontSize: '11px',
              }}
              onClick={() => switchMode('reset')}
            >
              {isEl ? 'Έχω κωδικό επαναφοράς' : 'Have a reset token?'}
            </button>
          </div>
        )}

        {mode === 'forgot' && (
          <div style={{ fontSize: '11px', color: 'var(--slate-500)' }}>
            {!emailConfigured && (
              <div style={{ marginBottom: '4px', color: '#92400e' }}>
                {isEl
                  ? 'Σημείωση: Η αυτόματη αποστολή email (SMTP/Resend) είναι σε κατάσταση προετοιμασίας.'
                  : 'Note: Automated email delivery (SMTP/Resend) is pending configuration on this host.'}
              </div>
            )}
            <button
              type="button"
              style={{
                background: 'none',
                border: 'none',
                padding: 0,
                color: 'var(--accent-600, #1d4ed8)',
                cursor: 'pointer',
                textDecoration: 'underline',
                fontSize: '11px',
              }}
              onClick={() => switchMode('reset')}
            >
              {isEl ? 'Εισαγωγή κωδικού επαναφοράς →' : 'Already have a reset token? Enter it →'}
            </button>
          </div>
        )}

        {infoMsg && (
          <div
            id="authInfoMsg"
            style={{
              color: '#065f46',
              background: '#ecfdf5',
              border: '1px solid #a7f3d0',
              borderRadius: '6px',
              padding: '7px 9px',
              fontSize: '11.5px',
            }}
          >
            {infoMsg}
          </div>
        )}

        {errMsg && <div style={{ color: 'var(--err-text)', fontSize: '11.5px' }}>{errMsg}</div>}

        <div style={{ display: 'flex', gap: '8px', marginTop: '6px' }}>
          <button type="submit" className="btn btn-primary" disabled={busy} style={{ flex: 1 }}>
            {busy
              ? '...'
              : mode === 'login'
                ? isEl
                  ? 'Είσοδος'
                  : 'Sign In'
                : mode === 'register'
                  ? isEl
                    ? 'Δημιουργία Λογαριασμού'
                    : 'Create Account'
                  : mode === 'forgot'
                    ? isEl
                      ? 'Αποστολή Συνδέσμου Επαναφοράς'
                      : 'Send Reset Link'
                    : isEl
                      ? 'Ενημέρωση Κωδικού'
                      : 'Update Password'}
          </button>
          <button type="button" className="btn btn-secondary" onClick={handleClose}>
            {isEl ? 'Κλείσιμο' : 'Close'}
          </button>
        </div>
      </form>
    </div>
  )
}
