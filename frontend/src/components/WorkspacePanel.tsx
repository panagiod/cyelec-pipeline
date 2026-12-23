import { useEffect, useRef, useState } from 'react'
import { buildAuthHeaders } from '../api/client'
import type { I18nDict } from '../i18n'
import type { AuthSession, SolvePreviewEnvelope } from '../types/cyelec'

interface WorkspacePanelProps {
  dict: I18nDict
  uiLang?: 'en' | 'el'
  session: AuthSession
  stripeConfigured?: boolean
  emailConfigured?: boolean
  mailProvider?: string
  currentResultPresent: boolean
  currentBuilding?: Record<string, unknown> | null
  currentOverridesPayload?: Record<string, unknown>
  onApiKeyChange: (apiKey: string) => void
  onLoadRevisionPreview?: (meta: {
    projectId: string
    projectName: string
    revisionNumber: number
    envelope: SolvePreviewEnvelope
  }) => void
  onStatus: (msg: string, tone: '' | 'ok' | 'err') => void
}

interface ProjectRow {
  project_id: string
  name: string
  latest_revision_number?: number
}

interface RevisionRow {
  revision_id?: string
  revision_number: number
  created_at: string
  input_sha256: string
  supply_tier?: string
  diversified_kva?: number
  boq_grand_total_eur?: number
  notes?: string
}

export function WorkspacePanel({
  dict,
  uiLang = 'en',
  session,
  stripeConfigured = false,
  emailConfigured = false,
  mailProvider = 'console',
  currentResultPresent,
  currentBuilding = null,
  currentOverridesPayload,
  onApiKeyChange,
  onLoadRevisionPreview,
  onStatus,
}: WorkspacePanelProps) {
  const isEl = uiLang === 'el'
  const [projects, setProjects] = useState<ProjectRow[]>([])
  const [selectedPid, setSelectedPid] = useState<string>('')
  const [newProjName, setNewProjName] = useState<string>('')
  const [revNotes, setRevNotes] = useState<string>('')
  const [revisions, setRevisions] = useState<RevisionRow[]>([])
  const [diffSummary, setDiffSummary] = useState<string>('')
  const [isSavingRev, setIsSavingRev] = useState<boolean>(false)
  const [loadingRevNo, setLoadingRevNo] = useState<number | null>(null)

  const controllersRef = useRef<Set<AbortController>>(new Set())
  useEffect(() => {
    const controllers = controllersRef.current
    return () => {
      for (const ac of controllers) ac.abort()
      controllers.clear()
    }
  }, [])

  const withSignal = async <T,>(fn: (signal: AbortSignal) => Promise<T>): Promise<T> => {
    const ac = new AbortController()
    controllersRef.current.add(ac)
    try {
      return await fn(ac.signal)
    } finally {
      controllersRef.current.delete(ac)
    }
  }

  const isAbortErr = (err: unknown): boolean =>
    err instanceof DOMException && err.name === 'AbortError'

  const selectedProjectName =
    projects.find((p) => p.project_id === selectedPid)?.name ?? selectedPid

  const loadProjects = async (preferredPid?: string) => {
    try {
      await withSignal(async (signal) => {
        const resp = await fetch('/v1/projects', {
          headers: buildAuthHeaders(session, false),
          signal,
        })
        if (!resp.ok) throw new Error(await resp.text())
        const body = (await resp.json()) as { projects?: ProjectRow[] } | ProjectRow[]
        const list = Array.isArray(body) ? body : (body.projects ?? [])
        setProjects(list)
        setSelectedPid((prev) => {
          if (preferredPid) return preferredPid
          if (prev && list.some((p) => p.project_id === prev)) return prev
          return list[0]?.project_id ?? ''
        })
        onStatus(
          isEl ? `Φορτώθηκαν ${list.length} έργα χώρου εργασίας.` : `Loaded ${list.length} workspace project(s).`,
          'ok',
        )
      })
    } catch (err) {
      if (isAbortErr(err)) return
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
      await withSignal(async (signal) => {
        const resp = await fetch('/v1/projects', {
          method: 'POST',
          headers: buildAuthHeaders(session, true),
          body: JSON.stringify({ name: newProjName.trim() }),
          signal,
        })
        if (!resp.ok) throw new Error(await resp.text())
        const created = (await resp.json()) as ProjectRow
        setNewProjName('')
        setSelectedPid(created.project_id)
        await loadProjects(created.project_id)
        setRevisions([])
        setDiffSummary('')
      })
    } catch (err) {
      if (isAbortErr(err)) return
      onStatus(
        err instanceof Error ? err.message : isEl ? 'Αποτυχία δημιουργίας έργου' : 'Failed to create project',
        'err',
      )
    }
  }

  const loadRevisions = async (pid: string) => {
    if (!pid) return
    try {
      await withSignal(async (signal) => {
        const resp = await fetch(`/v1/projects/${encodeURIComponent(pid)}/revisions`, {
          headers: buildAuthHeaders(session, false),
          signal,
        })
        if (!resp.ok) throw new Error(await resp.text())
        const body = (await resp.json()) as { revisions?: RevisionRow[] } | RevisionRow[]
        const list = Array.isArray(body) ? body : (body.revisions ?? [])
        setRevisions(list)
        setDiffSummary('')
        const prevRev = list[list.length - 2]
        const latestRev = list[list.length - 1]
        if (prevRev && latestRev) {
          const a = prevRev.revision_number
          const b = latestRev.revision_number
          if (Number.isFinite(a) && Number.isFinite(b)) {
            const dResp = await fetch(
              `/v1/projects/${encodeURIComponent(pid)}/diff/${a}/${b}`,
              { headers: buildAuthHeaders(session, false), signal },
            )
            if (dResp.ok) {
              setDiffSummary(JSON.stringify(await dResp.json(), null, 2))
            }
          }
        }
      })
    } catch (err) {
      if (isAbortErr(err)) return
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

  const saveCurrentRevision = async () => {
    if (!selectedPid) {
      onStatus(
        isEl
          ? 'Επιλέξτε ή δημιουργήστε πρώτα ένα έργο για αποθήκευση αναθεώρησης.'
          : 'Select or create a workspace project first before saving a revision.',
        'err',
      )
      return
    }
    if (!currentBuilding) {
      onStatus(
        isEl
          ? 'Εκτελέστε πρώτα τη μελέτη πριν την αποθήκευση αναθεώρησης.'
          : 'Generate a design first before saving a revision.',
        'err',
      )
      return
    }
    setIsSavingRev(true)
    try {
      await withSignal(async (signal) => {
        const resp = await fetch(`/v1/projects/${encodeURIComponent(selectedPid)}/revisions`, {
          method: 'POST',
          headers: buildAuthHeaders(session, true),
          body: JSON.stringify({
            building: currentBuilding,
            overrides: currentOverridesPayload ?? null,
            carry_forward_overrides: false,
            notes: revNotes.trim(),
          }),
          signal,
        })
        if (!resp.ok) throw new Error(await resp.text())
        const saved = (await resp.json()) as { summary?: { revision_number?: number } }
        const revNo = saved.summary?.revision_number ?? revisions.length + 1
        setRevNotes('')
        await loadRevisions(selectedPid)
        onStatus(
          isEl
            ? `Αποθηκεύτηκε η αναθεώρηση v${revNo} στο έργο «${selectedProjectName}».`
            : `Saved revision v${revNo} to project "${selectedProjectName}".`,
          'ok',
        )
      })
    } catch (err) {
      if (isAbortErr(err)) return
      onStatus(
        err instanceof Error
          ? err.message
          : isEl
            ? 'Αποτυχία αποθήκευσης αναθεώρησης'
            : 'Failed to save revision',
        'err',
      )
    } finally {
      setIsSavingRev(false)
    }
  }

  const openRevisionInWorkbench = async (revNo: number) => {
    if (!selectedPid || !onLoadRevisionPreview) return
    setLoadingRevNo(revNo)
    try {
      await withSignal(async (signal) => {
        const resp = await fetch(
          `/v1/projects/${encodeURIComponent(selectedPid)}/revisions/${revNo}/preview`,
          { headers: buildAuthHeaders(session, false), signal },
        )
        if (!resp.ok) throw new Error(await resp.text())
        const envelope = (await resp.json()) as SolvePreviewEnvelope
        onLoadRevisionPreview({
          projectId: selectedPid,
          projectName: selectedProjectName,
          revisionNumber: revNo,
          envelope,
        })
      })
    } catch (err) {
      if (isAbortErr(err)) return
      onStatus(
        err instanceof Error
          ? err.message
          : isEl
            ? 'Αποτυχία ανοίγματος αναθεώρησης'
            : 'Failed to open revision',
        'err',
      )
    } finally {
      setLoadingRevNo(null)
    }
  }

  const downloadRevisionZip = async (revNo: number) => {
    if (!selectedPid) return
    setLoadingRevNo(revNo)
    try {
      await withSignal(async (signal) => {
        const resp = await fetch(
          `/v1/projects/${encodeURIComponent(selectedPid)}/revisions/${revNo}/bundle`,
          { headers: buildAuthHeaders(session, false), signal },
        )
        if (!resp.ok) throw new Error(await resp.text())
        const blob = await resp.blob()
        const url = URL.createObjectURL(blob)
        const a = document.createElement('a')
        a.href = url
        const cleanName = selectedProjectName.replace(/[^A-Za-z0-9_-]+/g, '_').replace(/^_+|_+$/g, '') || selectedPid
        a.download = `${cleanName}_v${revNo}_EAC_Pack.zip`
        document.body.appendChild(a)
        a.click()
        a.remove()
        window.setTimeout(() => URL.revokeObjectURL(url), 1000)
        onStatus(
          isEl
            ? `Ολοκληρώθηκε η λήψη του πακέτου ZIP για την έκδοση v${revNo}.`
            : `Downloaded EAC ZIP pack for revision v${revNo}.`,
          'ok',
        )
      })
    } catch (err) {
      if (isAbortErr(err)) return
      onStatus(
        err instanceof Error
          ? err.message
          : isEl
            ? 'Αποτυχία λήψης πακέτου αναθεώρησης'
            : 'Failed to download revision ZIP',
        'err',
      )
    } finally {
      setLoadingRevNo(null)
    }
  }

  const exportGdpr = async () => {
    try {
      await withSignal(async (signal) => {
        const resp = await fetch('/v1/tenants/me/export', {
          headers: buildAuthHeaders(session, false),
          signal,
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
        window.setTimeout(() => URL.revokeObjectURL(url), 1000)
        onStatus(
          isEl ? 'Εξήχθη το αρχείο δεδομένων GDPR (Άρθρο 20).' : 'Exported tenant GDPR Art. 20 archive.',
          'ok',
        )
      })
    } catch (err) {
      if (isAbortErr(err)) return
      onStatus(
        err instanceof Error ? err.message : isEl ? 'Αποτυχία εξαγωγής' : 'Export failed',
        'err',
      )
    }
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
      <div
        id="saasReadinessStrip"
        style={{
          display: 'flex',
          flexWrap: 'wrap',
          gap: '8px',
          alignItems: 'center',
          padding: '8px 10px',
          borderRadius: '8px',
          background: 'var(--slate-50, #f8fafc)',
          border: '1px solid var(--border, #e2e8f0)',
          fontSize: '11.5px',
        }}
      >
        <strong style={{ color: 'var(--navy-900)' }}>
          {isEl ? 'Ετοιμότητα SaaS:' : 'SaaS Readiness:'}
        </strong>
        <span
          className="badge"
          style={{
            background: stripeConfigured ? '#dcfce7' : '#fef3c7',
            color: stripeConfigured ? '#166534' : '#92400e',
          }}
        >
          {stripeConfigured
            ? isEl
              ? 'Stripe Χρεώσεις: Ενεργές'
              : 'Stripe Billing: Live'
            : isEl
              ? 'Χρεώσεις: Τιμολόγηση / Σε αναμονή Stripe'
              : 'Billing: Invoice / Stripe Pending'}
        </span>
        <span
          className="badge"
          style={{
            background: emailConfigured ? '#dcfce7' : '#fef3c7',
            color: emailConfigured ? '#166534' : '#92400e',
          }}
        >
          {emailConfigured
            ? isEl
              ? `Αποστολή Email: Ενεργή (${mailProvider.toUpperCase()})`
              : `Email Delivery: Live (${mailProvider.toUpperCase()})`
            : isEl
              ? 'Email Επαναφοράς: Λειτουργία Κονσόλας / Admin'
              : 'Reset Email: Console / Admin Mode'}
        </span>
      </div>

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
        <button
          type="button"
          className="btn btn-secondary btn-xs"
          onClick={() => void loadProjects()}
        >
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

      {currentResultPresent ? (
        <div
          id="saveRevisionBar"
          style={{
            display: 'flex',
            gap: '8px',
            alignItems: 'center',
            flexWrap: 'wrap',
            padding: '10px 12px',
            background: '#f8fafc',
            border: '1px solid var(--slate-200)',
            borderRadius: '6px',
          }}
        >
          <input
            id="revisionNotesInput"
            className="input"
            style={{ maxWidth: '320px' }}
            placeholder={
              isEl
                ? 'Σημείωση αναθεώρησης (π.χ. Προσθήκη EV + A3 1:50)'
                : 'Revision note (e.g. Added EV charger + ISO A3 1:50)'
            }
            value={revNotes}
            onChange={(e) => setRevNotes(e.target.value)}
          />
          <button
            id="btnSaveRevision"
            type="button"
            className="btn btn-primary btn-xs"
            style={{ width: 'auto' }}
            disabled={!selectedPid || !currentBuilding || isSavingRev}
            onClick={() => void saveCurrentRevision()}
          >
            {isSavingRev
              ? isEl
                ? 'Αποθήκευση…'
                : 'Saving…'
              : isEl
                ? '💾 Αποθήκευση Τρέχουσας Μελέτης ως Αναθεώρηση'
                : '💾 Save Current Study as Revision'}
          </button>
        </div>
      ) : (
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
                <th>{isEl ? 'Παροχή / BOQ' : 'Supply / BOQ'}</th>
                <th>{isEl ? 'Αποτύπωμα SHA-256' : 'Input SHA-256'}</th>
                <th>{isEl ? 'Ενέργειες' : 'Actions'}</th>
              </tr>
            </thead>
            <tbody>
              {revisions.map((r) => (
                <tr key={r.revision_number}>
                  <td className="mono">
                    v{r.revision_number}
                    {r.notes ? <div style={{ fontSize: '10.5px', color: 'var(--slate-600)' }}>{r.notes}</div> : null}
                  </td>
                  <td>{r.created_at}</td>
                  <td className="mono">
                    {r.supply_tier ?? '—'}
                    {r.boq_grand_total_eur !== undefined ? ` · €${Math.round(r.boq_grand_total_eur).toLocaleString()}` : ''}
                  </td>
                  <td style={{ fontFamily: 'var(--font-mono)' }}>{r.input_sha256.slice(0, 12)}</td>
                  <td>
                    <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap' }}>
                      {onLoadRevisionPreview && (
                        <button
                          type="button"
                          className="btn btn-secondary btn-xs"
                          disabled={loadingRevNo === r.revision_number}
                          onClick={() => void openRevisionInWorkbench(r.revision_number)}
                        >
                          {isEl ? 'Άνοιγμα στο CAD' : 'Open in CAD'}
                        </button>
                      )}
                      <button
                        type="button"
                        className="btn btn-secondary btn-xs"
                        disabled={loadingRevNo === r.revision_number}
                        onClick={() => void downloadRevisionZip(r.revision_number)}
                      >
                        ⬇ ZIP
                      </button>
                    </div>
                  </td>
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
