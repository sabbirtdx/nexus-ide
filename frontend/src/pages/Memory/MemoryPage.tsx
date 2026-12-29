import { FormEvent, useCallback, useEffect, useRef, useState } from 'react'
import {
  Brain,
  CheckCircle2,
  Database,
  Download,
  FileCode2,
  Loader2,
  Pencil,
  Plus,
  RefreshCw,
  Search,
  Trash2,
} from 'lucide-react'
import { api, errorText, withQuery } from '../../services/api'
import { useProjects } from '../../hooks/useProjects'
import { EmptyState, ErrorNotice, LoadingBlock, Modal, PageHeader, ProjectSelect, Section, StatusBadge } from '../../components/ui'
import { formatBytes, formatDate, shortId } from '../../lib/format'

type MemoryEntry = {
  id: string
  project_id: string
  kind: string
  title: string
  content: string
  source: string
  tags: string[]
  created_at: string
  updated_at: string
  score?: number
}

type IndexStatus = {
  project_id: string
  indexed_files: number
  indexed_bytes: number
  chunks: number
  last_indexed_at: string | null
  memory_entries: number
}

type IndexStats = {
  scanned: number
  indexed: number
  updated: number
  unchanged: number
  removed: number
  skipped_ignored: number
  skipped_binary: number
  skipped_large: number
  skipped_unsupported: number
  chunks_written: number
  truncated: boolean
  status: IndexStatus
}

type CodeHit = {
  path: string
  start_line: number
  end_line: number
  content: string
  score: number
}

type SearchResponse = {
  project_id: string
  query: string
  scope: 'memory' | 'code' | 'all'
  memory: MemoryEntry[]
  code: CodeHit[]
}

type ExportPayload = {
  format: string
  exported_at: string
  entry_count: number
  entries: MemoryEntry[]
  note: string
}

const MEMORY_KINDS = ['note', 'decision', 'task_summary', 'agent_report', 'architecture', 'review', 'other']

type ConfirmState =
  | { kind: 'entry'; entry: MemoryEntry }
  | { kind: 'index' }
  | { kind: 'project' }
  | null

export default function MemoryPage() {
  const { projects } = useProjects()
  const [projectId, setProjectId] = useState('')
  const [entries, setEntries] = useState<MemoryEntry[]>([])
  const [kindFilter, setKindFilter] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  const [indexStatus, setIndexStatus] = useState<IndexStatus | null>(null)
  const [indexError, setIndexError] = useState('')
  const [indexBusy, setIndexBusy] = useState('')
  const [indexStats, setIndexStats] = useState<IndexStats | null>(null)

  const [searchQuery, setSearchQuery] = useState('')
  const [searchScope, setSearchScope] = useState<'all' | 'memory' | 'code'>('all')
  const [searchBusy, setSearchBusy] = useState(false)
  const [searchError, setSearchError] = useState('')
  const [searchResult, setSearchResult] = useState<SearchResponse | null>(null)

  const [exportBusy, setExportBusy] = useState(false)

  const [formOpen, setFormOpen] = useState(false)
  const [editing, setEditing] = useState<MemoryEntry | null>(null)
  const [formTitle, setFormTitle] = useState('')
  const [formKind, setFormKind] = useState('note')
  const [formTags, setFormTags] = useState('')
  const [formSource, setFormSource] = useState('')
  const [formContent, setFormContent] = useState('')
  const [formError, setFormError] = useState('')
  const [formBusy, setFormBusy] = useState(false)

  const [confirm, setConfirm] = useState<ConfirmState>(null)
  const [confirmBusy, setConfirmBusy] = useState(false)
  const activeProjectRef = useRef(projectId)
  const entriesRequestRef = useRef(0)
  const statusRequestRef = useRef(0)
  const searchRequestRef = useRef(0)
  activeProjectRef.current = projectId

  const loadStatus = useCallback(async (project: string) => {
    const requestId = ++statusRequestRef.current
    if (!project) {
      setIndexStatus(null)
      setIndexError('')
      return
    }
    try {
      const data = await api.get<IndexStatus>(withQuery('/memory/status', { project_id: project }))
      if (requestId !== statusRequestRef.current || activeProjectRef.current !== project) return
      setIndexStatus(data)
      setIndexError('')
    } catch (reason) {
      if (requestId === statusRequestRef.current && activeProjectRef.current === project) {
        setIndexError(errorText(reason, 'Could not read code index status.'))
      }
    }
  }, [])

  const loadEntries = useCallback(
    async (project: string, kind: string, silent = false) => {
      const requestId = ++entriesRequestRef.current
      if (!project) {
        setEntries([])
        setLoading(false)
        return
      }
      if (!silent) setLoading(true)
      try {
        const data = await api.get<MemoryEntry[]>(
          withQuery('/memory', { project_id: project, kind: kind || undefined, limit: 200 }),
        )
        if (requestId !== entriesRequestRef.current || activeProjectRef.current !== project) return
        setEntries(data)
        if (!silent) setError('')
      } catch (reason) {
        if (requestId === entriesRequestRef.current && activeProjectRef.current === project) {
          setError(errorText(reason, 'Could not load memory entries.'))
        }
      } finally {
        if (requestId === entriesRequestRef.current && !silent) setLoading(false)
      }
    },
    [],
  )

  useEffect(() => {
    if (!projectId) {
      setEntries([])
      setIndexStatus(null)
      setSearchResult(null)
      return
    }
    setNotice('')
    setSearchResult(null)
    setIndexStats(null)
    setSearchError('')
    setSearchQuery('')
    void loadEntries(projectId, kindFilter)
    void loadStatus(projectId)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId])

  useEffect(() => {
    if (projectId) void loadEntries(projectId, kindFilter)
  }, [kindFilter, loadEntries, projectId])

  function changeProject(next: string) {
    activeProjectRef.current = next
    entriesRequestRef.current += 1
    statusRequestRef.current += 1
    searchRequestRef.current += 1
    setKindFilter('')
    setIndexError('')
    setError('')
    setEntries([])
    setIndexStatus(null)
    setSearchResult(null)
    setSearchError('')
    setSearchBusy(false)
    setIndexStats(null)
    setFormOpen(false)
    setEditing(null)
    setFormError('')
    setConfirm(null)
    setProjectId(next)
  }

  function openCreate() {
    setEditing(null)
    setFormTitle('')
    setFormKind('note')
    setFormTags('')
    setFormSource('')
    setFormContent('')
    setFormError('')
    setFormOpen(true)
  }

  function openEdit(entry: MemoryEntry) {
    setEditing(entry)
    setFormTitle(entry.title)
    setFormKind(entry.kind)
    setFormTags(entry.tags.join(', '))
    setFormSource(entry.source)
    setFormContent(entry.content)
    setFormError('')
    setFormOpen(true)
  }

  async function saveEntry(event: FormEvent) {
    event.preventDefault()
    if (formBusy || !projectId) return
    if (!formTitle.trim()) {
      setFormError('A title is required.')
      return
    }
    if (!formContent.trim()) {
      setFormError('Content is required.')
      return
    }
    setFormBusy(true)
    setFormError('')
    const tags = formTags
      .split(',')
      .map(tag => tag.trim())
      .filter(Boolean)
      .slice(0, 20)
    try {
      if (editing) {
        await api.patch<MemoryEntry>(`/memory/${encodeURIComponent(editing.id)}`, {
          title: formTitle.trim(),
          kind: formKind,
          content: formContent,
          tags,
          source: formSource.trim(),
        })
        setNotice(`Updated memory entry “${formTitle.trim()}”.`)
      } else {
        await api.post<MemoryEntry>('/memory', {
          project_id: projectId,
          title: formTitle.trim(),
          kind: formKind,
          content: formContent,
          tags,
          source: formSource.trim(),
        })
        setNotice(`Added memory entry “${formTitle.trim()}”.`)
      }
      setFormOpen(false)
      await loadEntries(projectId, kindFilter)
      await loadStatus(projectId)
    } catch (reason) {
      setFormError(errorText(reason, 'Could not save the memory entry.'))
    } finally {
      setFormBusy(false)
    }
  }

  async function runSearch(event: FormEvent) {
    event.preventDefault()
    if (!projectId || searchBusy) return
    const query = searchQuery.trim()
    if (!query) {
      setSearchError('Enter a search query.')
      return
    }
    const targetProject = projectId
    const requestId = ++searchRequestRef.current
    setSearchBusy(true)
    setSearchError('')
    try {
      const data = await api.get<SearchResponse>(
        withQuery('/memory/search', { project_id: targetProject, q: query, scope: searchScope, limit: 20 }),
      )
      if (requestId === searchRequestRef.current && activeProjectRef.current === targetProject) setSearchResult(data)
    } catch (reason) {
      if (requestId === searchRequestRef.current && activeProjectRef.current === targetProject) {
        setSearchError(errorText(reason, 'Knowledge search failed.'))
      }
    } finally {
      if (requestId === searchRequestRef.current) setSearchBusy(false)
    }
  }

  async function buildIndex() {
    if (!projectId || indexBusy) return
    setIndexBusy('index')
    setIndexError('')
    setNotice('')
    const targetProject = projectId
    try {
      const stats = await api.post<IndexStats>('/memory/index', { project_id: targetProject })
      if (activeProjectRef.current !== targetProject) return
      setIndexStats(stats)
      setIndexStatus(stats.status)
      setNotice(
        `Index updated: ${stats.indexed} added, ${stats.updated} updated, ${stats.removed} removed, ${stats.unchanged} unchanged (${stats.chunks_written} chunks written).`,
      )
      await loadStatus(targetProject)
    } catch (reason) {
      if (activeProjectRef.current === targetProject) setIndexError(errorText(reason, 'Could not build the code index.'))
    } finally {
      setIndexBusy('')
    }
  }

  async function exportMemory() {
    if (!projectId || exportBusy) return
    setExportBusy(true)
    setError('')
    try {
      const payload = await api.get<ExportPayload>(withQuery('/memory/export', { project_id: projectId }))
      const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' })
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = `nexus-memory-${projectId.slice(0, 8)}-${new Date().toISOString().slice(0, 10)}.json`
      document.body.appendChild(link)
      link.click()
      link.remove()
      URL.revokeObjectURL(url)
      setNotice(`Exported ${payload.entry_count} memory entries (${payload.format}). Code index chunks are derived and not exported.`)
    } catch (reason) {
      setError(errorText(reason, 'Could not export project memory.'))
    } finally {
      setExportBusy(false)
    }
  }

  async function executeConfirm() {
    if (!confirm || !projectId || confirmBusy) return
    setConfirmBusy(true)
    setError('')
    setNotice('')
    try {
      if (confirm.kind === 'entry') {
        await api.delete(withQuery(`/memory/${encodeURIComponent(confirm.entry.id)}`, {}))
        setNotice(`Deleted memory entry “${confirm.entry.title}”.`)
        await loadEntries(projectId, kindFilter)
        await loadStatus(projectId)
      } else if (confirm.kind === 'index') {
        const result = await api.delete<{ removed_chunks: number; removed_files: number }>(
          withQuery('/memory/index', { project_id: projectId }),
        )
        setIndexStats(null)
        setSearchResult(current => (current ? { ...current, code: [] } : current))
        setNotice(`Cleared code index: ${result.removed_files} file record(s) and ${result.removed_chunks} chunk(s) removed. Memory entries are untouched.`)
        await loadStatus(projectId)
      } else {
        const result = await api.delete<{ removed_entries: number; index: { removed_chunks: number; removed_files: number } | null }>(
          withQuery(`/memory/project/${encodeURIComponent(projectId)}`, { include_index: true }),
        )
        setEntries([])
        setSearchResult(null)
        setIndexStats(null)
        setIndexStatus(null)
        setNotice(
          `Deleted project memory: ${result.removed_entries} entr${result.removed_entries === 1 ? 'y' : 'ies'} removed${
            result.index ? `, ${result.index.removed_chunks} index chunk(s) cleared` : ''
          }. Project files were not changed.`,
        )
        await loadStatus(projectId)
      }
      setConfirm(null)
    } catch (reason) {
      setError(errorText(reason, 'The operation failed.'))
    } finally {
      setConfirmBusy(false)
    }
  }

  const projectName = projects.find(project => project.id === projectId)?.name

  return (
    <section className="page-shell">
      <PageHeader
        icon={<Brain size={21} />}
        kicker="PROJECT KNOWLEDGE"
        title="Memory & Knowledge"
        description="Store project-scoped notes, decisions, and reports, and search across them and the indexed codebase. Knowledge is local and isolated per project."
        actions={
          projectId ? (
            <>
              <button className="secondary-button small-button" onClick={() => void exportMemory()} disabled={exportBusy}>
                {exportBusy ? <Loader2 size={13} className="spin" /> : <Download size={13} />} Export memory
              </button>
              <button className="primary-button small-button" onClick={openCreate}>
                <Plus size={14} /> New memory
              </button>
            </>
          ) : undefined
        }
      />

      <div className="panel toolbar-panel">
        <div className="toolbar-row">
          <ProjectSelect projects={projects} value={projectId} onChange={changeProject} label="Project" />
          <label className="form-field">
            <span>Kind filter</span>
            <select className="select" value={kindFilter} onChange={event => setKindFilter(event.target.value)} disabled={!projectId}>
              <option value="">All kinds</option>
              {MEMORY_KINDS.map(kind => (
                <option key={kind} value={kind}>
                  {kind.replace(/_/g, ' ')}
                </option>
              ))}
            </select>
          </label>
          {projectName && <span className="field-hint toolbar-note">Knowledge scope: {projectName}</span>}
        </div>
      </div>

      {error && <ErrorNotice message={error} />}
      {notice && (
        <div className="notice notice-ok" role="status">
          <CheckCircle2 size={15} /> <span>{notice}</span>
        </div>
      )}

      {!projectId ? (
        <EmptyState icon={<Brain size={20} />} title="Choose a project">
          Memory entries and the code index are scoped to a project. Select a project above to view its knowledge, run searches, or add a note.
        </EmptyState>
      ) : (
        <>
          <Section
            title="Knowledge search"
            description="Full-text search across saved memory entries and indexed code chunks (BM25 ranking with substring fallback for memory)."
          >
            <form className="search-bar" onSubmit={runSearch}>
              <div className="search-input-wrap">
                <Search size={15} />
                <input
                  className="input"
                  value={searchQuery}
                  onChange={event => setSearchQuery(event.target.value)}
                  placeholder="Search decisions, patterns, symbols, file content…"
                  aria-label="Search project knowledge"
                />
              </div>
              <select className="select" value={searchScope} onChange={event => setSearchScope(event.target.value as 'all' | 'memory' | 'code')} aria-label="Search scope">
                <option value="all">Memory + code</option>
                <option value="memory">Memory only</option>
                <option value="code">Code index only</option>
              </select>
              <button className="primary-button" type="submit" disabled={searchBusy}>
                {searchBusy ? <Loader2 size={14} className="spin" /> : <Search size={14} />} Search
              </button>
            </form>
            {searchError && (
              <p className="error-text" role="alert">
                {searchError}
              </p>
            )}
            {searchResult && (
              <div className="search-output">
                <p className="field-hint">
                  Results for “{searchResult.query}” in {searchResult.scope === 'all' ? 'memory and code' : searchResult.scope} ·{' '}
                  {searchResult.memory.length} memory hit(s), {searchResult.code.length} code hit(s). Search is local.
                </p>
                <div className="search-columns">
                  <div>
                    <h3>Memory hits</h3>
                    {searchResult.memory.length === 0 ? (
                      <p className="field-hint">No matching memory entries.</p>
                    ) : (
                      <div className="list-stack compact">
                        {searchResult.memory.map(hit => (
                          <article className="mini-card" key={hit.id}>
                            <div className="mini-card-head">
                              <strong>{hit.title}</strong>
                              <span className="badge badge-neutral">{hit.kind}</span>
                            </div>
                            <p className="mini-card-text">{hit.content}</p>
                            <p className="field-hint">
                              {hit.tags.length > 0 ? `tags: ${hit.tags.join(', ')} · ` : ''}
                              {hit.score !== undefined ? `score ${hit.score} · ` : ''}
                              updated {formatDate(hit.updated_at)}
                            </p>
                          </article>
                        ))}
                      </div>
                    )}
                  </div>
                  <div>
                    <h3>Code hits</h3>
                    {searchResult.code.length === 0 ? (
                      <p className="field-hint">
                        No indexed code hits. Build or refresh the code index below if the workspace has not been indexed yet.
                      </p>
                    ) : (
                      <div className="list-stack compact">
                        {searchResult.code.map((hit, index) => (
                          <article className="mini-card" key={`${hit.path}-${hit.start_line}-${index}`}>
                            <div className="mini-card-head">
                              <strong className="mono">
                                {hit.path}:{hit.start_line}–{hit.end_line}
                              </strong>
                              <span className="field-hint">score {hit.score}</span>
                            </div>
                            <pre className="code-block code-hit">{hit.content}</pre>
                          </article>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              </div>
            )}
          </Section>

          {indexError && <ErrorNotice message={indexError} onRetry={() => void loadStatus(projectId)} />}
          <Section
            title="Codebase index"
            description="Incremental index of text files in the project workspace. Ignored folders (.git, node_modules, secrets) and files above 256 KB are skipped."
            actions={
              <>
                <button className="secondary-button small-button" onClick={() => void loadStatus(projectId)}>
                  <RefreshCw size={13} /> Refresh
                </button>
                <button className="ghost-button small-button" onClick={() => setConfirm({ kind: 'index' })} disabled={Boolean(indexBusy)}>
                  Clear index
                </button>
                <button className="primary-button small-button" onClick={() => void buildIndex()} disabled={Boolean(indexBusy)}>
                  {indexBusy === 'index' ? <Loader2 size={13} className="spin" /> : <Database size={13} />} Build / update index
                </button>
              </>
            }
          >
            {!indexStatus ? (
              <LoadingBlock label="Loading index status…" />
            ) : (
              <>
                <div className="stat-grid">
                  <div className="stat-card">
                    <span>Indexed files</span>
                    <strong>{indexStatus.indexed_files}</strong>
                  </div>
                  <div className="stat-card">
                    <span>Indexed size</span>
                    <strong>{formatBytes(indexStatus.indexed_bytes)}</strong>
                  </div>
                  <div className="stat-card">
                    <span>Code chunks</span>
                    <strong>{indexStatus.chunks}</strong>
                  </div>
                  <div className="stat-card">
                    <span>Memory entries</span>
                    <strong>{indexStatus.memory_entries}</strong>
                  </div>
                </div>
                <p className="field-hint">
                  Last indexed: {indexStatus.last_indexed_at ? formatDate(indexStatus.last_indexed_at) : 'never'} · project {shortId(indexStatus.project_id)}
                </p>
                {indexStats && (
                  <div className="notice notice-info">
                    <span>
                      Last run: scanned {indexStats.scanned}, added {indexStats.indexed}, updated {indexStats.updated}, removed {indexStats.removed}, unchanged{' '}
                      {indexStats.unchanged}, skipped {indexStats.skipped_ignored} ignored / {indexStats.skipped_binary} binary / {indexStats.skipped_large} large /{' '}
                      {indexStats.skipped_unsupported} unsupported
                      {indexStats.truncated ? ' · file limit reached, index truncated' : ''}.
                    </span>
                  </div>
                )}
              </>
            )}
          </Section>

          <Section
            title={`Memory entries (${entries.length})`}
            description="Notes, architecture decisions, agent reports, and reviews are injected as project context where relevant. Edit or delete entries at any time."
            actions={
              <button className="ghost-button small-button" onClick={() => void loadEntries(projectId, kindFilter)} disabled={loading}>
                <RefreshCw size={13} /> Refresh
              </button>
            }
          >
            {loading && entries.length === 0 ? (
              <LoadingBlock label="Loading memory entries…" />
            ) : entries.length === 0 ? (
              <EmptyState
                icon={<Brain size={20} />}
                title={kindFilter ? 'No entries of this kind' : 'No memory entries yet'}
                action={
                  <button className="primary-button small-button" onClick={openCreate}>
                    <Plus size={14} /> Add memory
                  </button>
                }
              >
                {kindFilter
                  ? 'Choose another kind filter or add a new entry of this kind.'
                  : 'Save project decisions, conventions, architecture notes, and agent reports here so agents and chats can reuse them.'}
              </EmptyState>
            ) : (
              <div className="list-stack">
                {entries.map(entry => (
                  <article className="list-row memory-row" key={entry.id}>
                    <div className="list-row-main">
                      <div className="list-row-title">
                        <strong>{entry.title}</strong>
                        <span className="badge badge-neutral">{entry.kind.replace(/_/g, ' ')}</span>
                        <span className="mono field-hint">{shortId(entry.id)}</span>
                      </div>
                      <p className="list-row-sub">
                        Updated {formatDate(entry.updated_at)} · created {formatDate(entry.created_at)}
                        {entry.source ? ` · source: ${entry.source}` : ''}
                      </p>
                      <p className="memory-content-preview">{entry.content}</p>
                      {entry.tags.length > 0 && (
                        <div className="chip-wrap compact">
                          {entry.tags.map(tag => (
                            <span className="chip" key={tag}>
                              {tag}
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                    <div className="row-actions">
                      <button className="secondary-button small-button" onClick={() => openEdit(entry)}>
                        <Pencil size={12} /> Edit
                      </button>
                      <button className="ghost-button small-button" onClick={() => setConfirm({ kind: 'entry', entry })}>
                        <Trash2 size={12} /> Delete
                      </button>
                    </div>
                  </article>
                ))}
              </div>
            )}
          </Section>

          <Section
            title="Danger zone"
            description="Remove all knowledge stored for this project. Project files are never touched."
          >
            <div className="danger-row">
              <div>
                <strong>Delete all project memory</strong>
                <p className="field-hint">Deletes every memory entry and clears the derived code index for {projectName ?? 'this project'}. This cannot be undone.</p>
              </div>
              <button className="secondary-button small-button danger" onClick={() => setConfirm({ kind: 'project' })}>
                <Trash2 size={13} /> Delete project memory
              </button>
            </div>
          </Section>
        </>
      )}

      {formOpen && (
        <Modal
          title={editing ? 'Edit memory entry' : 'New memory entry'}
          subtitle={editing ? `Entry ${shortId(editing.id)} · project ${projectName ?? shortId(projectId)}` : `Saved under project ${projectName ?? shortId(projectId)}`}
          onClose={() => setFormOpen(false)}
          wide
          footer={
            <>
              <button className="ghost-button" onClick={() => setFormOpen(false)} disabled={formBusy}>
                Cancel
              </button>
              <button className="primary-button" type="submit" form="memory-form" disabled={formBusy}>
                {formBusy ? <Loader2 size={14} className="spin" /> : <CheckCircle2 size={14} />} {editing ? 'Save changes' : 'Add entry'}
              </button>
            </>
          }
        >
          <form id="memory-form" className="form-grid two-col" onSubmit={saveEntry}>
            {formError && (
              <div className="notice notice-error span-2" role="alert">
                <span>{formError}</span>
              </div>
            )}
            <label className="form-field span-2">
              <span>Title</span>
              <input className="input" value={formTitle} onChange={event => setFormTitle(event.target.value)} maxLength={200} autoFocus />
            </label>
            <label className="form-field">
              <span>Kind</span>
              <select className="select" value={formKind} onChange={event => setFormKind(event.target.value)}>
                {MEMORY_KINDS.map(kind => (
                  <option key={kind} value={kind}>
                    {kind.replace(/_/g, ' ')}
                  </option>
                ))}
              </select>
              <p className="field-hint">Unknown kinds are stored as “other” by the runtime.</p>
            </label>
            <label className="form-field">
              <span>Tags (comma separated)</span>
              <input className="input" value={formTags} onChange={event => setFormTags(event.target.value)} placeholder="auth, architecture, decision" />
            </label>
            <label className="form-field span-2">
              <span>Source</span>
              <input className="input" value={formSource} onChange={event => setFormSource(event.target.value)} placeholder="chat, run id, manual note, file path…" maxLength={300} />
            </label>
            <label className="form-field span-2">
              <span>Content</span>
              <textarea
                className="textarea"
                rows={10}
                value={formContent}
                onChange={event => setFormContent(event.target.value)}
                placeholder="What should future agents and chats know about this project?"
              />
            </label>
          </form>
        </Modal>
      )}

      {confirm && (
        <Modal
          title={confirm.kind === 'entry' ? 'Delete memory entry' : confirm.kind === 'index' ? 'Clear code index' : 'Delete all project memory'}
          onClose={() => setConfirm(null)}
          footer={
            <>
              <button className="ghost-button" onClick={() => setConfirm(null)} disabled={confirmBusy}>
                Cancel
              </button>
              <button className="primary-button danger-button" onClick={() => void executeConfirm()} disabled={confirmBusy}>
                {confirmBusy ? <Loader2 size={14} className="spin" /> : <Trash2 size={14} />} Confirm
              </button>
            </>
          }
        >
          <div className="detail-stack">
            {confirm.kind === 'entry' && (
              <p className="modal-text">
                Delete memory entry <strong>“{confirm.entry.title}”</strong>? It is removed from search immediately and cannot be recovered.
              </p>
            )}
            {confirm.kind === 'index' && (
              <p className="modal-text">
                Clear the derived code index for <strong>{projectName ?? 'this project'}</strong>? Saved memory entries are kept; rebuild the index later by
                indexing again.
              </p>
            )}
            {confirm.kind === 'project' && (
              <>
                <div className="notice notice-error">
                  <span>This deletes every memory entry and the code index for {projectName ?? 'this project'}. Project workspace files are not changed.</span>
                </div>
                <p className="field-hint">Export memory first if you want a backup of your notes.</p>
              </>
            )}
          </div>
        </Modal>
      )}
    </section>
  )
}
