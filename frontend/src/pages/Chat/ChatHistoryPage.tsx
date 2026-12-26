import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { History, MessageSquare, Pencil, RefreshCw, Search, Trash2 } from 'lucide-react'
import { api, errorText, withQuery } from '../../services/api'
import { useProjects } from '../../hooks/useProjects'
import { EmptyState, ErrorNotice, LoadingBlock, Modal, PageHeader, ProjectSelect } from '../../components/ui'
import { formatDate, shortId } from '../../lib/format'

type ChatHistoryItem = {
  id: string
  project_id: string | null
  title: string
  created_at: string
  updated_at: string
  message_count: number
  last_message?: string
}

export default function ChatHistoryPage() {
  const { projects } = useProjects()
  const [chats, setChats] = useState<ChatHistoryItem[]>([])
  const [projectFilter, setProjectFilter] = useState('')
  const [textFilter, setTextFilter] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [reloadToken, setReloadToken] = useState(0)
  const [renameTarget, setRenameTarget] = useState<ChatHistoryItem | null>(null)
  const [renameValue, setRenameValue] = useState('')
  const [deleteTarget, setDeleteTarget] = useState<ChatHistoryItem | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    api
      .get<ChatHistoryItem[]>(withQuery('/chats', { project_id: projectFilter || undefined, limit: 200 }), controller.signal)
      .then(data => {
        if (controller.signal.aborted) return
        setChats(data)
        setError('')
      })
      .catch(reason => {
        if (controller.signal.aborted) return
        if (reason instanceof DOMException && reason.name === 'AbortError') return
        setError(errorText(reason, 'Could not load chat history.'))
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false)
      })
    return () => controller.abort()
  }, [projectFilter, reloadToken])

  const projectNames = useMemo(() => new Map(projects.map(project => [project.id, project.name])), [projects])
  const visible = useMemo(() => {
    const needle = textFilter.trim().toLowerCase()
    if (!needle) return chats
    return chats.filter(
      chat =>
        chat.title.toLowerCase().includes(needle) ||
        (chat.last_message ?? '').toLowerCase().includes(needle),
    )
  }, [chats, textFilter])

  async function saveRename() {
    if (!renameTarget) return
    const title = renameValue.trim()
    if (!title) return
    setBusy(true)
    setError('')
    try {
      await api.patch(`/chats/${encodeURIComponent(renameTarget.id)}`, { title })
      setNotice(`Renamed conversation to “${title}”.`)
      setRenameTarget(null)
      setReloadToken(value => value + 1)
    } catch (reason) {
      setError(errorText(reason, 'Could not rename the conversation.'))
    } finally {
      setBusy(false)
    }
  }

  async function confirmDelete() {
    if (!deleteTarget) return
    setBusy(true)
    setError('')
    try {
      await api.delete(`/chats/${encodeURIComponent(deleteTarget.id)}`)
      setNotice(`Deleted conversation “${deleteTarget.title}” and its messages.`)
      setDeleteTarget(null)
      setReloadToken(value => value + 1)
    } catch (reason) {
      setError(errorText(reason, 'Could not delete the conversation.'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="page-shell">
      <PageHeader
        icon={<History size={21} />}
        title="Chat History"
        description="Review, reopen, rename, or delete conversations stored locally. Deleting a conversation removes its messages from the local database."
      />
      <div className="panel toolbar-panel">
        <div className="toolbar-row">
          <label className="form-field grow">
            <span>Filter by text</span>
            <input
              className="input"
              value={textFilter}
              onChange={event => setTextFilter(event.target.value)}
              placeholder="Title or last message…"
              aria-label="Filter conversations"
            />
          </label>
          <ProjectSelect projects={projects} value={projectFilter} onChange={setProjectFilter} allowAll label="Project" />
          <button className="ghost-button" onClick={() => setReloadToken(value => value + 1)} disabled={loading}>
            <RefreshCw size={14} /> Refresh
          </button>
        </div>
      </div>

      {notice && (
        <div className="notice notice-info" role="status">
          <span>{notice}</span>
        </div>
      )}
      <ErrorNotice message={error} onRetry={() => setReloadToken(value => value + 1)} />

      {loading ? (
        <LoadingBlock label="Loading conversations…" />
      ) : visible.length === 0 ? (
        <EmptyState
          icon={<MessageSquare size={20} />}
          title={chats.length === 0 ? 'No conversations yet' : 'No conversations match this filter'}
          action={
            <Link to="/" className="primary-button small-button">
              Start a new chat
            </Link>
          }
        >
          {chats.length === 0
            ? 'Conversations you start appear here with their message counts and last reply.'
            : 'Clear the text filter or choose another project.'}
        </EmptyState>
      ) : (
        <div className="list-stack">
          <div className="list-summary">
            <span>
              {visible.length} of {chats.length} conversation{chats.length === 1 ? '' : 's'}
            </span>
          </div>
          {visible.map(chat => (
            <article className="list-row" key={chat.id}>
              <div className="list-row-main">
                <div className="list-row-title">
                  <strong>{chat.title}</strong>
                  <span className="badge badge-neutral">{chat.message_count} message{chat.message_count === 1 ? '' : 's'}</span>
                </div>
                <p className="list-row-sub">
                  {projectNames.get(chat.project_id ?? '') ?? (chat.project_id ? shortId(chat.project_id) : 'General chat')} · Created{' '}
                  {formatDate(chat.created_at)} · Updated {formatDate(chat.updated_at)}
                </p>
                {chat.last_message && <p className="list-row-snippet">{chat.last_message}</p>}
              </div>
              <div className="row-actions">
                <Link className="secondary-button small-button" to={`/?chat=${encodeURIComponent(chat.id)}`}>
                  <MessageSquare size={13} /> Open
                </Link>
                <button
                  className="ghost-button small-button"
                  onClick={() => {
                    setRenameTarget(chat)
                    setRenameValue(chat.title)
                  }}
                >
                  <Pencil size={13} /> Rename
                </button>
                <button className="ghost-button small-button" onClick={() => setDeleteTarget(chat)}>
                  <Trash2 size={13} /> Delete
                </button>
              </div>
            </article>
          ))}
        </div>
      )}

      {renameTarget && (
        <Modal
          title="Rename conversation"
          subtitle={renameTarget.title}
          onClose={() => setRenameTarget(null)}
          footer={
            <>
              <button className="ghost-button" onClick={() => setRenameTarget(null)} disabled={busy}>
                Cancel
              </button>
              <button className="primary-button" onClick={() => void saveRename()} disabled={busy || !renameValue.trim()}>
                {busy ? 'Saving…' : 'Save title'}
              </button>
            </>
          }
        >
          <label className="form-field">
            <span>Conversation title</span>
            <input
              className="input"
              value={renameValue}
              onChange={event => setRenameValue(event.target.value)}
              maxLength={80}
              autoFocus
            />
          </label>
        </Modal>
      )}

      {deleteTarget && (
        <Modal
          title="Delete conversation"
          subtitle="This action removes the chat and all of its messages from your local database."
          onClose={() => setDeleteTarget(null)}
          footer={
            <>
              <button className="ghost-button" onClick={() => setDeleteTarget(null)} disabled={busy}>
                Cancel
              </button>
              <button className="primary-button" onClick={() => void confirmDelete()} disabled={busy}>
                {busy ? 'Deleting…' : 'Delete conversation'}
              </button>
            </>
          }
        >
          <p className="modal-text">
            Delete “{deleteTarget.title}” ({deleteTarget.message_count} message{deleteTarget.message_count === 1 ? '' : 's'})? This cannot be
            undone.
          </p>
        </Modal>
      )}
    </section>
  )
}
