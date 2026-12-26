import { FormEvent, useCallback, useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { MessageSquare, RefreshCw, Search } from 'lucide-react'
import { api, errorText, withQuery } from '../../services/api'
import { useProjects } from '../../hooks/useProjects'
import { EmptyState, ErrorNotice, LoadingBlock, PageHeader, ProjectSelect } from '../../components/ui'
import { formatDate, shortId } from '../../lib/format'

type ChatSearchItem = {
  id: string
  project_id: string | null
  title: string
  created_at: string
  updated_at: string
  message_count: number
  last_message?: string
}

export default function SearchChatsPage() {
  const { projects } = useProjects()
  const [params, setParams] = useSearchParams()
  const initialQuery = params.get('q') ?? ''
  const initialProject = params.get('project') ?? ''
  const [query, setQuery] = useState(initialQuery)
  const [projectId, setProjectId] = useState(initialProject)
  const [results, setResults] = useState<ChatSearchItem[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [searched, setSearched] = useState(false)

  const runSearch = useCallback(
    async (q: string, project: string) => {
      setLoading(true)
      setError('')
      try {
        const path = withQuery('/chats', { q: q.trim() || undefined, project_id: project || undefined, limit: 100 })
        const data = await api.get<ChatSearchItem[]>(path)
        setResults(data)
        setSearched(true)
      } catch (reason) {
        setError(errorText(reason, 'Search failed.'))
        setResults([])
      } finally {
        setLoading(false)
      }
    },
    [],
  )

  useEffect(() => {
    void runSearch(initialQuery, initialProject)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  function submit(event: FormEvent) {
    event.preventDefault()
    const next: Record<string, string> = {}
    if (query.trim()) next.q = query.trim()
    if (projectId) next.project = projectId
    setParams(next)
    void runSearch(query, projectId)
  }

  const projectNames = new Map(projects.map(project => [project.id, project.name]))

  return (
    <section className="page-shell">
      <PageHeader
        icon={<Search size={21} />}
        title="Search Chats"
        description="Find local conversations by title or message content. Search runs against stored chat messages in SQLite."
      />
      <form className="panel search-panel" onSubmit={submit}>
        <div className="search-row">
          <label className="form-field grow">
            <span>Search query</span>
            <input
              className="input"
              value={query}
              onChange={event => setQuery(event.target.value)}
              placeholder="Title or message text…"
              maxLength={120}
              aria-label="Search chats"
            />
          </label>
          <div className="search-project">
            <ProjectSelect projects={projects} value={projectId} onChange={setProjectId} allowAll label="Project" />
          </div>
          <button className="primary-button" type="submit" disabled={loading}>
            <Search size={14} /> Search
          </button>
        </div>
        <p className="field-hint">Leave the query empty to list recent conversations. Matching is case-insensitive substring search.</p>
      </form>

      <ErrorNotice message={error} onRetry={() => void runSearch(initialQuery, initialProject)} />

      {loading ? (
        <LoadingBlock label="Searching chats…" />
      ) : results.length === 0 ? (
        <EmptyState
          icon={<MessageSquare size={20} />}
          title={searched && (query.trim() || projectId) ? 'No matching conversations' : 'No conversations yet'}
        >
          {searched && (query.trim() || projectId)
            ? 'Try a shorter query, or clear the project filter.'
            : 'Start a chat and messages will become searchable here.'}
        </EmptyState>
      ) : (
        <div className="list-stack">
          <div className="list-summary">
            <span>
              {results.length} conversation{results.length === 1 ? '' : 's'}
              {query.trim() ? ` matching “${query.trim()}”` : ''}
            </span>
            <button className="ghost-button small-button" onClick={() => void runSearch(query, projectId)}>
              <RefreshCw size={12} /> Refresh
            </button>
          </div>
          {results.map(item => (
            <article className="list-row" key={item.id}>
              <div className="list-row-main">
                <div className="list-row-title">
                  <strong>{item.title}</strong>
                  <span className="badge badge-neutral">{item.message_count} message{item.message_count === 1 ? '' : 's'}</span>
                </div>
                <p className="list-row-sub">
                  {projectNames.get(item.project_id ?? '') ?? (item.project_id ? shortId(item.project_id) : 'General chat')} · Updated {formatDate(item.updated_at)}
                </p>
                {item.last_message && <p className="list-row-snippet">{item.last_message}</p>}
              </div>
              <Link className="secondary-button small-button" to={`/?chat=${encodeURIComponent(item.id)}`}>
                Open chat
              </Link>
            </article>
          ))}
        </div>
      )}
    </section>
  )
}
