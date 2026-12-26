import { FormEvent, useEffect, useState } from 'react'
import {
  AlertTriangle,
  Cable,
  CheckCircle2,
  ExternalLink,
  GitBranch,
  KeyRound,
  Loader2,
  Lock,
  RefreshCw,
  ShieldCheck,
  Unlink,
} from 'lucide-react'
import { api, createApproval, decideApproval, errorText, withQuery } from '../../services/api'
import type { ApprovalRecord } from '../../services/api'
import { ErrorNotice, LoadingBlock, PageHeader, Section, StateBadge } from '../../components/ui'
import { formatDate } from '../../lib/format'

type ConnectionItem = {
  id: string
  name: string
  category: string
  state: string
  summary: string
  requires_key: boolean
  connected: boolean
}

type GithubState = {
  connected: boolean
  key_hint: string
  last_test: null | {
    ok?: boolean
    login?: string
    name?: string
    html_url?: string
    public_repos?: number | null
    tested_at?: string
  }
  requires_network: boolean
  read_only: boolean
  requirements: { kind: string; subject_id: string; payload: Record<string, unknown> }
}

type ConnectionsOverview = {
  connections: ConnectionItem[]
  github: GithubState
  notes: string[]
}

type GithubRepo = {
  full_name: string
  description: string
  private: boolean
  html_url: string
  default_branch: string
  updated_at: string
}

export default function ConnectionsPage() {
  const [overview, setOverview] = useState<ConnectionsOverview | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [token, setToken] = useState('')
  const [busy, setBusy] = useState('')
  const [repos, setRepos] = useState<GithubRepo[] | null>(null)
  const [pendingApproval, setPendingApproval] = useState<ApprovalRecord | null>(null)

  async function load() {
    setLoading(true)
    try {
      const data = await api.get<ConnectionsOverview>('/connections')
      setOverview(data)
      setError('')
    } catch (reason) {
      setError(errorText(reason, 'Could not load connections.'))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void load()
  }, [])

  async function connect(event: FormEvent) {
    event.preventDefault()
    if (!token.trim() || busy) return
    setBusy('connect')
    setError('')
    setNotice('')
    try {
      const result = await api.post<{ login: string; key_hint: string; public_repos?: number | null }>('/connections/github/connect', {
        token: token.trim(),
      })
      setToken('')
      setNotice(
        `GitHub connected as ${result.login}${typeof result.public_repos === 'number' ? ` · ${result.public_repos} public repositories` : ''}. Token stored encrypted as ${result.key_hint}. Access is read-only.`,
      )
      setRepos(null)
      await load()
    } catch (reason) {
      setError(errorText(reason, 'GitHub connection failed.'))
    } finally {
      setBusy('')
    }
  }

  async function testConnection() {
    setBusy('test')
    setError('')
    setNotice('')
    try {
      const result = await api.post<{ login: string; name?: string; public_repos?: number | null; tested_at?: string }>(
        '/connections/github/test',
      )
      setNotice(
        `GitHub token valid for ${result.login}${result.name ? ` (${result.name})` : ''}${typeof result.public_repos === 'number' ? ` · ${result.public_repos} public repos` : ''}.`,
      )
      await load()
    } catch (reason) {
      setError(errorText(reason, 'GitHub connection test failed.'))
    } finally {
      setBusy('')
    }
  }

  async function loadRepos() {
    setBusy('repos')
    setError('')
    try {
      const result = await api.get<{ repos: GithubRepo[]; count: number }>(withQuery('/connections/github/repos', { limit: 30 }))
      setRepos(result.repos)
    } catch (reason) {
      setError(errorText(reason, 'Could not load GitHub repositories.'))
    } finally {
      setBusy('')
    }
  }

  async function requestDisconnect() {
    if (!overview) return
    setBusy('request-disconnect')
    setError('')
    setNotice('')
    try {
      const approval = await createApproval(
        overview.github.requirements.kind,
        overview.github.requirements.subject_id,
        overview.github.requirements.payload,
        'Disconnect GitHub and delete its stored token.',
      )
      setPendingApproval(approval)
      setNotice(`Approval ${approval.id} created. You can approve it here or from Security Center, then complete the disconnect.`)
    } catch (reason) {
      setError(errorText(reason, 'Could not create the disconnect approval.'))
    } finally {
      setBusy('')
    }
  }

  async function completeDisconnect(approvalId: string, approveFirst: boolean) {
    setBusy('disconnect')
    setError('')
    try {
      if (approveFirst) {
        await decideApproval(approvalId, true, 'Approved from Connections page to disconnect GitHub.')
      }
      await api.delete<{ disconnected: boolean }>(withQuery('/connections/github', { approval_id: approvalId }))
      setPendingApproval(null)
      setRepos(null)
      setNotice('GitHub disconnected and the stored token was deleted.')
      await load()
    } catch (reason) {
      setError(errorText(reason, 'Could not disconnect GitHub.'))
      await load()
    } finally {
      setBusy('')
    }
  }

  const github = overview?.github
  const catalog = (overview?.connections ?? []).filter(item => item.id !== 'github')

  return (
    <section className="page-shell">
      <PageHeader
        icon={<Cable size={21} />}
        title="Connections"
        description="Manage developer integrations. Only GitHub read-only access is implemented; everything else is listed honestly as not implemented. NEXUS IDE never pushes, deploys, or releases."
        actions={
          <button className="ghost-button" onClick={() => void load()} disabled={loading}>
            <RefreshCw size={14} /> Refresh
          </button>
        }
      />

      {error && <ErrorNotice message={error} onRetry={() => void load()} />}
      {notice && (
        <div className="notice notice-ok" role="status">
          <CheckCircle2 size={15} /> <span>{notice}</span>
        </div>
      )}
      {loading && !overview ? (
        <LoadingBlock label="Loading connections…" />
      ) : (
        <>
          <Section
            title="GitHub (read-only)"
            description="Validate a personal access token, view your profile, and list repositories. Cloning, pushing, pull requests, and file writes are not implemented."
            actions={
              github?.connected ? (
                <button className="ghost-button small-button" onClick={() => void testConnection()} disabled={Boolean(busy)}>
                  {busy === 'test' ? <Loader2 size={13} className="spin" /> : <ShieldCheck size={13} />} Test token
                </button>
              ) : undefined
            }
          >
            {github?.connected ? (
              <div className="connection-connected">
                <div className="connection-status-card">
                  <div className="connection-status-head">
                    <GitBranch size={17} />
                    <div>
                      <strong>Connected · read-only</strong>
                      <p>
                        {github.last_test?.login ? (
                          <>
                            Account <span className="mono">{github.last_test.login}</span>
                            {github.last_test.name ? ` · ${github.last_test.name}` : ''}
                            {github.last_test.tested_at ? ` · tested ${formatDate(github.last_test.tested_at)}` : ''}
                          </>
                        ) : (
                          'Token is stored. Run a test to verify the current account.'
                        )}
                      </p>
                    </div>
                    <span className="badge badge-verified">CONNECTED</span>
                  </div>
                  <p className="field-hint">
                    Stored token hint: <span className="mono">{github.key_hint || 'hidden'}</span> · Requires network access to api.github.com ·
                    Tokens are encrypted at rest and never returned by the API.
                  </p>
                  <div className="form-actions">
                    <button className="secondary-button" onClick={() => void loadRepos()} disabled={Boolean(busy)}>
                      {busy === 'repos' ? <Loader2 size={14} className="spin" /> : <GitBranch size={14} />} Load repositories
                    </button>
                    <button className="ghost-button" onClick={() => void requestDisconnect()} disabled={Boolean(busy)}>
                      <Unlink size={14} /> Request disconnect approval
                    </button>
                  </div>
                  {pendingApproval && pendingApproval.status === 'pending' && (
                    <div className="approval-inline">
                      <div>
                        <strong>Pending approval {pendingApproval.id}</strong>
                        <p>
                          Kind <span className="mono">{pendingApproval.kind}</span> · subject <span className="mono">{pendingApproval.subject_id}</span>{' '}
                          · payload <span className="mono">{JSON.stringify(pendingApproval.payload)}</span>
                        </p>
                        <p className="field-hint">
                          Deleting the stored credential is irreversible. Approve here or in Security Center, then disconnect.
                        </p>
                      </div>
                      <div className="row-actions">
                        <button className="primary-button small-button" onClick={() => void completeDisconnect(pendingApproval.id, true)} disabled={Boolean(busy)}>
                          {busy === 'disconnect' ? <Loader2 size={13} className="spin" /> : <Lock size={13} />} Approve &amp; disconnect
                        </button>
                        <button className="ghost-button small-button" onClick={() => void completeDisconnect(pendingApproval.id, false)} disabled={Boolean(busy)}>
                          I approved it in Security Center
                        </button>
                      </div>
                    </div>
                  )}
                </div>
                {repos && (
                  <div className="repo-list">
                    <h3>Repositories ({repos.length})</h3>
                    {repos.length === 0 ? (
                      <p className="field-hint">No repositories returned for this token.</p>
                    ) : (
                      repos.map(repo => (
                        <article className="list-row" key={repo.full_name}>
                          <div className="list-row-main">
                            <div className="list-row-title">
                              <strong className="mono">{repo.full_name}</strong>
                              {repo.private && <span className="badge badge-neutral">PRIVATE</span>}
                              <span className="badge badge-neutral">READ ONLY</span>
                            </div>
                            <p className="list-row-sub">
                              Default branch <span className="mono">{repo.default_branch}</span> · Updated {formatDate(repo.updated_at)}
                            </p>
                            {repo.description && <p className="list-row-snippet">{repo.description}</p>}
                          </div>
                          {repo.html_url && (
                            <a className="ghost-button small-button" href={repo.html_url} target="_blank" rel="noreferrer">
                              GitHub <ExternalLink size={12} />
                            </a>
                          )}
                        </article>
                      ))
                    )}
                  </div>
                )}
              </div>
            ) : (
              <form className="github-connect-form" onSubmit={connect}>
                <label className="form-field">
                  <span>GitHub personal access token</span>
                  <div className="secret-input">
                    <input
                      className="input mono"
                      type="password"
                      value={token}
                      onChange={event => setToken(event.target.value)}
                      placeholder="github_pat_… or ghp_…"
                      autoComplete="off"
                      spellCheck={false}
                    />
                  </div>
                  <small className="field-hint">
                    The token is validated by calling <span className="mono">GET /user</span> on api.github.com, then encrypted in the local vault. Use
                    a fine-grained token with read-only repository access. Network errors are reported verbatim.
                  </small>
                </label>
                <div className="form-actions">
                  <button className="primary-button" type="submit" disabled={!token.trim() || Boolean(busy)}>
                    {busy === 'connect' ? <Loader2 size={14} className="spin" /> : <KeyRound size={14} />} Connect GitHub
                  </button>
                </div>
              </form>
            )}
            {github && (
              <p className="field-hint">
                Disconnect approval requirement: kind <span className="mono">{github.requirements.kind}</span>, subject{' '}
                <span className="mono">{github.requirements.subject_id}</span>, payload{' '}
                <span className="mono">{JSON.stringify(github.requirements.payload)}</span>.
              </p>
            )}
          </Section>

          <Section title="Integration catalog" description="Every integration known to the runtime, with its actual state.">
            {catalog.length === 0 ? (
              <p className="field-hint">No catalog entries available.</p>
            ) : (
              <div className="card-grid">
                {catalog.map(item => (
                  <article className="mini-card" key={item.id}>
                    <div className="mini-card-head">
                      <strong>{item.name}</strong>
                      <StateBadge state={item.state} />
                    </div>
                    <p className="field-hint">{item.category}</p>
                    <p>{item.summary}</p>
                  </article>
                ))}
              </div>
            )}
            {overview?.notes && overview.notes.length > 0 && (
              <ul className="plain-list notes-list">
                {overview.notes.map(note => (
                  <li key={note}>
                    <AlertTriangle size={12} /> {note}
                  </li>
                ))}
              </ul>
            )}
          </Section>
        </>
      )}
    </section>
  )
}
