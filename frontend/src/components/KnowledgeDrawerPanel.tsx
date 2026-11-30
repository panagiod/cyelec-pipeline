import { useEffect, useState } from 'react'
import { knowledgeReferencesApi, knowledgeSearchApi } from '../api/client'
import type { I18nDict } from '../i18n'
import type {
  AuthSession,
  KnowledgeReferenceModel,
  KnowledgeSearchResponse,
} from '../types/cyelec'

interface KnowledgeDrawerPanelProps {
  dict: I18nDict
  session: AuthSession
  initialQuery?: string
}

const QUICK_TOPICS = [
  'bathroom shaver',
  'stairwell emergency',
  'smoke detector spacing',
  'socket DIN 18015',
  'commercial HVAC',
  'mounting heights',
]

export function KnowledgeDrawerPanel({
  dict,
  session,
  initialQuery = '',
}: KnowledgeDrawerPanelProps) {
  const [query, setQuery] = useState(initialQuery || 'bathroom shaver')
  const [searchState, setSearchState] = useState<{
    query: string
    data: KnowledgeSearchResponse
  } | null>(null)
  const [references, setReferences] = useState<KnowledgeReferenceModel[]>([])
  const [dbVersion, setDbVersion] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    const ac = new AbortController()
    knowledgeReferencesApi(session, ac.signal)
      .then((res) => {
        setReferences(res.references)
        setDbVersion(res.version)
      })
      .catch(() => {
        // Optional catalog metadata
      })
    return () => ac.abort()
  }, [session])

  const trimmedQuery = query.trim()
  const results = searchState && searchState.query === trimmedQuery ? searchState.data : null

  useEffect(() => {
    if (!trimmedQuery) return
    const ac = new AbortController()
    const timer = window.setTimeout(() => {
      setLoading(true)
      setError('')
      knowledgeSearchApi(trimmedQuery, session, 10, ac.signal)
        .then((res) => {
          setSearchState({ query: trimmedQuery, data: res })
          setLoading(false)
        })
        .catch((err) => {
          if (err instanceof DOMException && err.name === 'AbortError') return
          setError(err instanceof Error ? err.message : 'Search failed')
          setLoading(false)
        })
    }, 180)
    return () => {
      window.clearTimeout(timer)
      ac.abort()
    }
  }, [trimmedQuery, session])

  return (
    <div className="cad-panel-stack" id="knowledgeDrawerPanel">
      <div className="tree-sec-hdr">
        <span>{dict.kbTitle}</span>
        {dbVersion && <span className="tree-count mono">{dbVersion}</span>}
      </div>

      <input
        id="kbSearchInput"
        type="search"
        className="input"
        placeholder={dict.kbPlaceholder}
        value={query}
        onChange={(e) => setQuery(e.target.value)}
      />

      <div className="kb-topic-chips">
        {QUICK_TOPICS.map((topic) => (
          <button
            key={topic}
            type="button"
            className={`kb-chip ${query.toLowerCase() === topic ? 'active' : ''}`}
            onClick={() => setQuery(topic)}
          >
            {topic}
          </button>
        ))}
      </div>

      {loading && <div className="kb-status">Searching Knowledge DB...</div>}
      {error && <div className="alert-card alert-err">{error}</div>}

      {results && !loading && (
        <div className="kb-hits" id="kbSearchResults">
          {results.hits.length === 0 ? (
            <div className="kb-status">No matching clauses found.</div>
          ) : (
            results.hits.map((hit) => (
              <article key={hit.entry_id} className="kb-hit-card">
                <div className="kb-hit-top">
                  <span className="badge b-info">{hit.domain}</span>
                  <strong>{hit.title}</strong>
                </div>
                <p className="kb-hit-snippet">{hit.snippet}</p>
                {hit.ref_ids.length > 0 && (
                  <div className="kb-ref-tags">
                    {hit.ref_ids.map((rid) => (
                      <span
                        key={rid}
                        className="kb-ref-pill"
                        title={results.references[rid]?.title ?? rid}
                      >
                        {rid}
                      </span>
                    ))}
                  </div>
                )}
              </article>
            ))
          )}
        </div>
      )}

      {references.length > 0 && (
        <details className="collapsible-box">
          <summary>
            {dict.kbReferences} ({references.length})
          </summary>
          <div className="kb-ref-list">
            {references.map((ref) => (
              <div key={ref.ref_id} className="kb-ref-item">
                <strong>{ref.title}</strong>
                <div className="kb-ref-meta">
                  {ref.author_or_body} · {ref.edition}
                </div>
                <div className="kb-ref-scope">{ref.scope}</div>
              </div>
            ))}
          </div>
        </details>
      )}
    </div>
  )
}
