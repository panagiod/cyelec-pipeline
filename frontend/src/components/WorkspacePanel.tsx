import { useState } from 'react'
import { buildAuthHeaders } from '../api/client'
import type { I18nDict } from '../i18n'
import type { AuthSession } from '../types/cyelec'

interface WorkspacePanelProps {
  dict: I18nDict
  uiLang?: 'en' | 'el'
  session: AuthSession
  currentResultPresent: boolean
  onApiKeyChange: (apiKey: string) => void
  onStatus: (msg: string, tone: '' | 'ok' | 'err') => void
}

interface ProjectRow {
  project_id: string
  name: string
  latest_revision_no?: number
}

interface RevisionRow {
  revision_no: number
  created_at: string
  input_sha256: string
  supply_tier?: string
}

export function WorkspacePanel({
  dict,
  uiLang = 'en',
  session,
  currentResultPresent,
  onApiKeyChange,
  onStatus,
}: WorkspacePanelProps) {
  const isEl = uiLang === 'el'
  const [projects, setProjects] = useState<ProjectRow[]>([])
  const [selectedPid, setSelectedPid] = useState<string>('')
  const [newProjName, setNewProjName] = useState<string>('')
  const [revisions, setRevisions] = useState<RevisionRow[]>([])
  const [diffSummary, setDiffSummary] = useState<string>('')

  const loadProjects = async () => {
    try {
      const resp = await fetch('/v1/projects', { headers: buildAuthHeaders(session, false) })
      if (!resp.ok) throw new Error(await resp.text())
      const body = (await resp.json()) as { projects?: ProjectRow[] } | ProjectRow[]
      const list = Array.isArray(body) ? body : (body.projects ?? [])
      setProjects(list)
      if (list.length > 0 && !selectedPid) setSelectedPid(list[0].project_id)
      onStatus(
        isEl ? `Φορτώθηκαν ${list.length} έργα χώρου εργασίας.` : `Loaded ${list.length} workspace project(s).`,
        'ok',
      )
    } catch (err) {
      onStatus(
        err instanceof Error ? err.message : isEl ? 'Αποτυχία φόρτωσης έργων' : 'Failed to load projects',
        'err',
      )
    }
  }

  const createProject = async () => {
    if (!newProjName.trim()) {
      onStatus(
        isEl
          ? 'Εισάγετε πρώτα ένα όνομα έργου πριν πατήσετε «Δημιουργία Έργου».'
          : 'Enter a project name first before clicking Create Project.',
        'err',
      )
      document.getElementById('newProjectNameInput')?.focus()
      return
    }
    try {
      const resp = await fetch('/v1/projects', {
        method: 'POST',
        headers: buildAuthHeaders(session, true),
        body: JSON.stringify({ name: newProjName.trim() }),
      })
      if (!resp.ok) throw new Error(await resp.text())
      setNewProjName('')
      await loadProjects()
    } catch (err) {
      onStatus(
        err instanceof Error ? err.message : isEl ? 'Αποτυχία δημιουργίας έργου' : 'Failed to create project',
        'err',
      )
    }
  }

  const loadRevisions = async (pid: string) => {
    if (!pid) return
    try {
      const resp = await fetch(`/v1/projects/${encodeURIComponent(pid)}/revisions`, {
        headers: buildAuthHeaders(session, false),
      })
      if (!resp.ok) throw new Error(await resp.text())
      const body = (await resp.json()) as { revisions?: RevisionRow[] } | RevisionRow[]
      const list = Array.isArray(body) ? body : (body.revisions ?? [])
      setRevisions(list)
      if (list.length >= 2) {
        const a = list[list.length - 2].revision_no
        const b = list[list.length - 1].revision_no
        const dResp = await fetch(
          `/v1/projects/${encodeURIComponent(pid)}/diff?from_rev=${a}&to_rev=${b}`,
          { headers: buildAuthHeaders(session, false) },
        )
        if (dResp.ok) {
          setDiffSummary(JSON.stringify(await dResp.json(), null, 2))
        }
      }
    } catch (err) {
      onStatus(
        err instanceof Error
          ? err.message
          : isEl
            ? 'Αποτυχία φόρτωσης αναθεωρήσεων'
            : 'Failed to load revisions',
        'err',
      )
    }
  }

  const exportGdpr = async () => {
    try {
      const resp = await fetch('/v1/tenants/me/export', {
        headers: buildAuthHeaders(session, false),
      })
      if (!resp.ok) throw new Error(await resp.text())
      const blob = await resp.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = 'cyelec_gdpr_export.json'
      document.body.appendChild(a)
      a.click()
      a.remove()
      URL.revokeObjectURL(url)
      onStatus(
        isEl ? 'Εξήχθη το αρχείο δεδομένων GDPR (Άρθρο 20).' : 'Exported tenant GDPR Art. 20 archive.',
        'ok',
      )
    } catch (err) {
      onStatus(
        err instanceof Error ? err.message : isEl ? 'Αποτυχία εξαγωγής' : 'Export failed',
        'err',
      )
    }
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
      <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap', alignItems: 'center' }}>
        <label htmlFor="apiKeyInput" style={{ fontSize: '11.5px', fontWeight: 600 }}>
          {dict.apiKeyLabel}:
        </label>
        <input
          id="apiKeyInput"
          type="password"
          className="input"
          autoComplete="off"
          style={{ maxWidth: '280px' }}
          placeholder="cyk_..."
          value={session.apiKey}
          onChange={(e) => onApiKeyChange(e.target.value)}
        />
      </div>

      <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap', alignItems: 'center' }}>
        <input
          id="newProjectNameInput"
          className="input"
          style={{ maxWidth: '280px' }}
          placeholder={isEl ? 'Όνομα Νέου Έργου (π.χ. Κατοικία Πέγειας)' : 'New Project Name (e.g., Villa Avyana)'}
          value={newProjName}
          onChange={(e) => setNewProjName(e.target.value)}
        />
        <button type="button" className="btn btn-accent btn-xs" onClick={createProject}>
          {isEl ? 'Δημιουργία Έργου' : 'Create Project'}
        </button>
        <button type="button" className="btn btn-secondary btn-xs" onClick={loadProjects}>
          {isEl ? 'Ανανέωση Έργων' : 'Refresh Projects'}
        </button>
        <button type="button" className="btn btn-secondary btn-xs" onClick={exportGdpr}>
          {isEl ? 'Εξαγωγή GDPR (JSON)' : 'GDPR Export (JSON)'}
        </button>
      </div>

      <div style={{ display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap' }}>
        <select
          id="projectSel"
          className="select"
          style={{ maxWidth: '300px' }}
          value={selectedPid}
          onChange={(e) => {
            setSelectedPid(e.target.value)
            void loadRevisions(e.target.value)
          }}
        >
          {projects.length === 0 ? (
            <option value="">{dict.noProjectsOpt}</option>
          ) : (
            projects.map((p) => (
              <option key={p.project_id} value={p.project_id}>
                {p.name} ({p.project_id})
              </option>
            ))
          )}
        </select>
        <button
          type="button"
          className="btn btn-secondary btn-xs"
          disabled={!selectedPid}
          onClick={() => void loadRevisions(selectedPid)}
        >
          {isEl ? 'Φόρτωση Αναθεωρήσεων & Διαφορών' : 'Load Revisions & Diff'}
        </button>
      </div>

      {!currentResultPresent && (
        <div className="alert-card alert-info">
          {isEl
            ? 'Εκτελέστε πρώτα έναν υπολογισμό μελέτης για αρχειοθέτηση και σύγκριση αναθεωρήσεων.'
            : 'Run a solve first to inspect and archive revisions.'}
        </div>
      )}

      {revisions.length > 0 && (
        <div className="data-table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>{isEl ? 'Έκδοση' : 'Rev'}</th>
                <th>{isEl ? 'Ημερομηνία' : 'Created'}</th>
                <th>{isEl ? 'Αποτύπωμα SHA-256' : 'Input SHA-256'}</th>
              </tr>
            </thead>
            <tbody>
              {revisions.map((r) => (
                <tr key={r.revision_no}>
                  <td>v{r.revision_no}</td>
                  <td>{r.created_at}</td>
                  <td style={{ fontFamily: 'var(--font-mono)' }}>{r.input_sha256.slice(0, 12)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {diffSummary && (
        <pre
          style={{
            background: '#0f172a',
            color: '#e2e8f0',
            padding: '10px',
            borderRadius: '6px',
            fontSize: '11px',
            overflow: 'auto',
            maxHeight: '260px',
          }}
        >
          {diffSummary}
        </pre>
      )}
    </div>
  )
}
