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
  write_actions?: string[]
  requirements: { kind: string; subject_id: string; payload: Record<string, unknown> } | null
  managed_by_admin?: boolean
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

type WriteAction = 'create_branch' | 'commit_file' | 'create_pull_request'

async function sha256Hex(text: string): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text))
  return Array.from(new Uint8Array(digest)).map(byte => byte.toString(16).padStart(2, '0')).join('')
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
  const [writeAction, setWriteAction] = useState<WriteAction>('create_branch')
  const [writeRepo, setWriteRepo] = useState('')
  const [writeBranch, setWriteBranch] = useState('')
  const [writeBase, setWriteBase] = useState('')
  const [writePath, setWritePath] = useState('')
  const [writeMessage, setWriteMessage] = useState('')
  const [writeContent, setWriteContent] = useState('')
  const [writeTitle, setWriteTitle] = useState('')
  const [writeBody, setWriteBody] = useState('')
  const [writeBusy, setWriteBusy] = useState('')
  const [writeError, setWriteError] = useState('')
  const [writeNotice, setWriteNotice] = useState('')
  const [writePending, setWritePending] = useState<{
    approval: ApprovalRecord
    fields: Record<string, string>
    action: WriteAction
    content: string
  } | null>(null)
  const [writeResult, setWriteResult] = useState<unknown>(null)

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
        `GitHub connected as ${result.login}${typeof result.public_repos === 'number' ? ` · ${result.public_repos} public repositories` : ''}. Token stored encrypted as ${result.key_hint}. Reads are available immediately; writes require a fresh approval each time.`,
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
    const requirements = overview.github.requirements
    if (!requirements) {
      setError('GitHub connection is managed by an administrator.')
      return
    }
    setBusy('request-disconnect')
    setError('')
    setNotice('')
    try {
      const approval = await createApproval(
        requirements.kind,
        requirements.subject_id,
        requirements.payload,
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
  const githubManagedByAdmin = Boolean(github?.managed_by_admin)
  const catalog = (overview?.connections ?? []).filter(item => item.id !== 'github')

  async function buildWritePayload(): Promise<{ payload: Record<string, unknown>; fields: Record<string, string> }> {
    const repo = writeRepo.trim()
    if (writeAction === 'create_branch') {
      const fields = { repo, branch: writeBranch.trim(), base: writeBase.trim() }
      return { payload: { action: 'create_branch', ...fields }, fields }
    }
    if (writeAction === 'commit_file') {
      const fields = { repo, path: writePath.trim(), branch: writeBranch.trim(), message: writeMessage.trim() }
      const contentSha = await sha256Hex(writeContent)
      return { payload: { action: 'commit_file', ...fields, content_sha256: contentSha, sha: null }, fields }
    }
    const fields = { repo, title: writeTitle.trim(), head: writeBranch.trim(), base: writeBase.trim(), body: writeBody.trim() }
    return { payload: { action: 'create_pull_request', ...fields }, fields }
  }

  async function requestWriteApproval() {
    if (writeBusy) return
    setWriteBusy('request-write')
    setWriteError('')
    setWriteNotice('')
    setWriteResult(null)
    try {
      const { payload, fields } = await buildWritePayload()
      const approval = await createApproval(
        'github_write',
        String(payload.repo),
        payload,
        `GitHub ${String(payload.action)} on ${String(payload.repo)}: ${JSON.stringify(payload)}`,
      )
      setWritePending({ approval, fields, action: writeAction, content: writeContent })
      setWriteNotice(`Approval ${approval.id} created for github_write. Review the exact payload before approving.`)
    } catch (reason) {
      setWriteError(errorText(reason, 'Could not create the write approval.'))
    } finally {
      setWriteBusy('')
    }
  }

  async function executeWrite(approvalId: string, approveFirst: boolean) {
    if (!writePending || writeBusy) return
    setWriteBusy('write')
    setWriteError('')
    try {
      if (approveFirst) {
        await decideApproval(approvalId, true, 'Approved from Connections page to run this GitHub write once.')
      }
      const { fields, action, content } = writePending
      let result: unknown
      if (action === 'create_branch') {
        result = await api.post<Record<string, unknown>>('/connections/github/branches', {
          repo: fields.repo,
          branch: fields.branch,
          base: fields.base,
          approval_id: approvalId,
        })
      } else if (action === 'commit_file') {
        result = await api.post<Record<string, unknown>>('/connections/github/commits', {
          repo: fields.repo,
          path: fields.path,
          message: fields.message,
          content,
          branch: fields.branch,
          approval_id: approvalId,
        })
      } else {
        result = await api.post<Record<string, unknown>>('/connections/github/pulls', {
          repo: fields.repo,
          title: fields.title,
          head: fields.head,
          base: fields.base,
          body: fields.body,
          approval_id: approvalId,
        })
      }
      setWritePending(null)
      setWriteResult(result)
      setWriteNotice(`GitHub ${action} completed. Approval consumed. Check the audit log for the recorded write.`)
    } catch (reason) {
      setWriteError(errorText(reason, 'GitHub write failed.'))
    } finally {
      setWriteBusy('')
    }
  }

  return (
    <section className="page-shell">
      <PageHeader
        icon={<Cable size={21} />}
        title="Connections"
        description="Manage developer integrations. GitHub supports reads plus explicit approval-gated repository writes (branch, file commit, pull request). Everything else is listed honestly as not implemented, and nothing deploys or releases."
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
            title="GitHub"
            description="Validate a personal access token, view your profile, and list repositories. Repository writes (create branch, commit file, open pull request) each require a fresh explicit approval bound to the exact payload."
            actions={
              github?.connected && !githubManagedByAdmin ? (
                <button className="ghost-button small-button" onClick={() => void testConnection()} disabled={Boolean(busy)}>
                  {busy === 'test' ? <Loader2 size={13} className="spin" /> : <ShieldCheck size={13} />} Test token
                </button>
              ) : undefined
            }
          >
            {githubManagedByAdmin ? (
              <div className="notice notice-info" role="status">
                <ShieldCheck size={15} />
                <span>GitHub connection is managed by an administrator on this runtime. Sign in with an admin account to connect, test, or disconnect GitHub.</span>
              </div>
            ) : github?.connected ? (
              <div className="connection-connected">
                <div className="connection-status-card">
                  <div className="connection-status-head">
                    <GitBranch size={17} />
                    <div>
                      <strong>Connected</strong>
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
                    The token is validated by calling <span className="mono">GET /user</span> on api.github.com, then encrypted in the local vault. Grant
                    read access for browsing; grant repository contents write access only if you plan to use approval-gated writes. Network errors are
                    reported verbatim.
                  </small>
                </label>
                <div className="form-actions">
                  <button className="primary-button" type="submit" disabled={!token.trim() || Boolean(busy)}>
                    {busy === 'connect' ? <Loader2 size={14} className="spin" /> : <KeyRound size={14} />} Connect GitHub
                  </button>
                </div>
              </form>
            )}
            {github?.requirements && (
              <p className="field-hint">
                Disconnect approval requirement: kind <span className="mono">{github.requirements.kind}</span>, subject{' '}
                <span className="mono">{github.requirements.subject_id}</span>, payload{' '}
                <span className="mono">{JSON.stringify(github.requirements.payload)}</span>.
              </p>
            )}
          </Section>

          {github?.connected && !githubManagedByAdmin && (
            <Section
              title="Repository writes (approval-gated)"
              description="Every write is a two-step action: create a github_write approval bound to the exact payload, approve it (here or in Security Center), then execute once. Nothing is committed or pushed automatically."
            >
              <div className="notice notice-warn">
                <AlertTriangle size={15} />
                <span>
                  Approval kind <span className="mono">github_write</span> · subject <span className="mono">owner/repo</span> · single use, exact payload
                  match (commit writes also bind the SHA-256 of the file content).
                </span>
              </div>
              {writeError && (
                <div className="notice notice-error" role="alert">
                  <span>{writeError}</span>
                </div>
              )}
              {writeNotice && (
                <div className="notice notice-info" role="status">
                  <span>{writeNotice}</span>
                </div>
              )}
              <form
                className="form-grid two-col"
                onSubmit={event => {
                  event.preventDefault()
                  void requestWriteApproval()
                }}
              >
                <label className="form-field">
                  <span>Action</span>
                  <select
                    className="select"
                    value={writeAction}
                    onChange={event => {
                      setWriteAction(event.target.value as WriteAction)
                      setWritePending(null)
                      setWriteError('')
                      setWriteNotice('')
                    }}
                  >
                    <option value="create_branch">Create branch</option>
                    <option value="commit_file">Commit file</option>
                    <option value="create_pull_request">Open pull request</option>
                  </select>
                </label>
                <label className="form-field">
                  <span>Repository (owner/name)</span>
                  <input
                    className="input mono"
                    value={writeRepo}
                    onChange={event => setWriteRepo(event.target.value)}
                    placeholder="octocat/hello-world"
                    maxLength={200}
                  />
                </label>
                {writeAction === 'commit_file' && (
                  <>
                    <label className="form-field">
                      <span>File path</span>
                      <input
                        className="input mono"
                        value={writePath}
                        onChange={event => setWritePath(event.target.value)}
                        placeholder="docs/notes.md"
                        maxLength={500}
                      />
                    </label>
                    <label className="form-field">
                      <span>Commit message</span>
                      <input
                        className="input"
                        value={writeMessage}
                        onChange={event => setWriteMessage(event.target.value)}
                        placeholder="Add release notes"
                        maxLength={1000}
                      />
                    </label>
                  </>
                )}
                {writeAction === 'create_pull_request' && (
                  <label className="form-field span-2">
                    <span>Pull request title</span>
                    <input
                      className="input"
                      value={writeTitle}
                      onChange={event => setWriteTitle(event.target.value)}
                      placeholder="Add release notes"
                      maxLength={200}
                    />
                  </label>
                )}
                <label className="form-field">
                  <span>{writeAction === 'create_branch' ? 'New branch name' : writeAction === 'commit_file' ? 'Target branch' : 'Head branch'}</span>
                  <input
                    className="input mono"
                    value={writeBranch}
                    onChange={event => setWriteBranch(event.target.value)}
                    placeholder="feature/my-change"
                    maxLength={200}
                  />
                </label>
                {writeAction !== 'commit_file' && (
                  <label className="form-field">
                    <span>Base branch</span>
                    <input
                      className="input mono"
                      value={writeBase}
                      onChange={event => setWriteBase(event.target.value)}
                      placeholder="main"
                      maxLength={200}
                    />
                  </label>
                )}
                {writeAction === 'commit_file' && (
                  <label className="form-field span-2">
                    <span>File content</span>
                    <textarea
                      className="textarea mono"
                      rows={5}
                      value={writeContent}
                      onChange={event => setWriteContent(event.target.value)}
                      spellCheck={false}
                      placeholder="# Notes"
                    />
                  </label>
                )}
                {writeAction === 'create_pull_request' && (
                  <label className="form-field span-2">
                    <span>Body (optional)</span>
                    <textarea
                      className="textarea"
                      rows={4}
                      value={writeBody}
                      onChange={event => setWriteBody(event.target.value)}
                      placeholder="What does this change do?"
                      maxLength={4000}
                    />
                  </label>
                )}
                <div className="form-actions span-2">
                  <button
                    className="secondary-button"
                    type="submit"
                    disabled={
                      Boolean(writeBusy) ||
                      !writeRepo.trim() ||
                      !writeBranch.trim() ||
                      (writeAction === 'create_pull_request' || writeAction === 'create_branch' ? !writeBase.trim() : false) ||
                      (writeAction === 'commit_file' && (!writePath.trim() || !writeMessage.trim())) ||
                      (writeAction === 'create_pull_request' && !writeTitle.trim())
                    }
                  >
                    {writeBusy === 'request-write' ? <Loader2 size={14} className="spin" /> : <ShieldCheck size={14} />} Request write approval
                  </button>
                  <span className="field-hint">The approval payload must match the executed request exactly, including the content hash for commits.</span>
                </div>
              </form>

              {writePending && (
                <div className="approval-inline">
                  <div>
                    <strong>
                      Pending approval {writePending.approval.id} · github_write · {writePending.action}
                    </strong>
                    <p>
                      Payload <span className="mono">{JSON.stringify(writePending.approval.payload)}</span>
                    </p>
                    <p className="field-hint">
                      Approving allows exactly this one GitHub write. The approval is consumed on execution and cannot be reused.
                    </p>
                  </div>
                  <div className="row-actions">
                    <button
                      className="primary-button small-button"
                      onClick={() => void executeWrite(writePending.approval.id, true)}
                      disabled={Boolean(writeBusy)}
                    >
                      {writeBusy === 'write' ? <Loader2 size={13} className="spin" /> : <GitBranch size={13} />} Approve &amp; execute
                    </button>
                    <button
                      className="ghost-button small-button"
                      onClick={() => void executeWrite(writePending.approval.id, false)}
                      disabled={Boolean(writeBusy)}
                    >
                      I approved it in Security Center
                    </button>
                  </div>
                </div>
              )}

              {writeResult !== null && (
                <div className="result-block">
                  <h3>Write result</h3>
                  <pre className="mono result-pre">{JSON.stringify(writeResult, null, 2)}</pre>
                </div>
              )}
            </Section>
          )}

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
