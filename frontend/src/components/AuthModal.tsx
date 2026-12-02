import { useState } from 'react'
import type { AuthSession } from '../types/cyelec'

interface AuthModalProps {
  open: boolean
  uiLang?: 'en' | 'el'
  inviteRequired: boolean
  onClose: () => void
  onAuthenticated: (token: string, user: NonNullable<AuthSession['user']>) => void
}

export function AuthModal({
  open,
  uiLang = 'en',
  inviteRequired,
  onClose,
  onAuthenticated,
}: AuthModalProps) {
  const isEl = uiLang === 'el'
  const [mode, setMode] = useState<'login' | 'register'>('login')
  const [firmName, setFirmName] = useState('')
  const [fullName, setFullName] = useState('')
  const [inviteCode, setInviteCode] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [errMsg, setErrMsg] = useState('')
  const [busy, setBusy] = useState(false)

  if (!open) return null

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setBusy(true)
    setErrMsg('')
    try {
      const endpoint = mode === 'login' ? '/v1/auth/login' : '/v1/auth/register'
      const body =
        mode === 'login'
          ? { email: email.trim(), password }
          : {
              firm_name: firmName.trim(),
              full_name: fullName.trim(),
              email: email.trim(),
              password,
              invite_code: inviteCode.trim() || undefined,
            }
      const resp = await fetch(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      })
      if (!resp.ok) {
        const txt = await resp.text()
        try {
          const parsed = JSON.parse(txt) as { detail?: string }
          throw new Error(parsed.detail || txt)
        } catch {
          throw new Error(txt)
        }
      }
      const data = (await resp.json()) as {
        access_token: string
        user: NonNullable<AuthSession['user']>
      }
      onAuthenticated(data.access_token, data.user)
      onClose()
    } catch (err) {
      setErrMsg(
        err instanceof Error
          ? err.message
          : isEl
            ? 'Αποτυχία ταυτοποίησης'
            : 'Authentication failed',
      )
    } finally {
      setBusy(false)
    }
  }

  return (
    <div
      id="authModal"
      className="modal-backdrop"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
    >
      <form className="modal-card" onSubmit={handleSubmit}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
          <img src="/logo.png" alt="CyElec" width={30} height={30} style={{ borderRadius: '6px' }} />
          <div>
            <h2 style={{ margin: 0, fontSize: '15px', color: 'var(--navy-900)' }}>
              {isEl ? 'CyElec — Πύλη Μηχανικών ΕΤΕΚ' : 'CyElec — ETEK Engineer Portal'}
            </h2>
            <div style={{ fontSize: '11px', color: 'var(--slate-500)' }}>
              {isEl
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
            onClick={() => setMode('login')}
          >
            {isEl ? 'Είσοδος' : 'Sign In'}
          </button>
          <button
            type="button"
            className={`btn btn-xs ${mode === 'register' ? 'btn-accent' : 'btn-secondary'}`}
            style={{ flex: 1 }}
            onClick={() => setMode('register')}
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
                  value={inviteCode}
                  onChange={(e) => setInviteCode(e.target.value)}
                />
              </>
            )}
          </>
        )}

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

        <label className="field-label" htmlFor="mPass">
          {isEl ? 'Κωδικός Πρόσβασης' : 'Password'}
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

        {errMsg && <div style={{ color: 'var(--err-text)', fontSize: '11.5px' }}>{errMsg}</div>}

        <div style={{ display: 'flex', gap: '8px', marginTop: '6px' }}>
          <button type="submit" className="btn btn-primary" disabled={busy} style={{ flex: 1 }}>
            {busy
              ? '...'
              : mode === 'login'
                ? isEl
                  ? 'Είσοδος'
                  : 'Sign In'
                : isEl
                  ? 'Δημιουργία Λογαριασμού'
                  : 'Create Account'}
          </button>
          <button type="button" className="btn btn-secondary" onClick={onClose}>
            {isEl ? 'Κλείσιμο' : 'Close'}
          </button>
        </div>
      </form>
    </div>
  )
}
