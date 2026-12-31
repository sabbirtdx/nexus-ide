import { useCallback, useEffect, useState } from 'react'
import { AlertTriangle, GitBranch, GitCommit, Lock, RefreshCw, ShieldCheck } from 'lucide-react'
import { api, createApproval, decideApproval, errorText } from '../../services/api'
import type { ApprovalRecord } from '../../services/api'

type GitChange = { index_status: string; worktree_status: string; path: string }
type GitStatus = {
  project_id: string
  project_name: string
  branch: string
  changes: GitChange[]
  change_count: number
  truncated: boolean
  read_only: boolean
  writes_require_approval: boolean
}
type GitBranches = { current: string; branches: string[] }
type GitRemotes = { remotes: { name: string; host: string; push_supported: boolean }[] }
type GitPushPreview = { remote: string; host: string; branch: string; head_sha: string; refspec: string; approval_payload: Record<string, unknown>; requires_approval: boolean }
type GitPushResult = { pushed: boolean; remote: string; host: string; branch: string; commit_sha: string; force: boolean; note: string }
type GitDiff = { diff: string; staged: boolean; truncated: boolean; note: string }
type GitCommitPreview = { branch: string; head_sha: string; message: string; staged_paths: string[]; staged_diff_sha256: string; diff: string; approval_kind: string; approval_payload: Record<string, unknown>; requires_approval: boolean }
type GitCommitResult = { committed: boolean; pushed: boolean; branch: string; commit_sha: string; committed_paths: string[]; index_refreshed: boolean; note: string }

export default function GitInspectionPanel({ projectId }: { projectId: string }) {
  const [status, setStatus] = useState<GitStatus | null>(null)
  const [branches, setBranches] = useState<GitBranches | null>(null)
  const [remotes, setRemotes] = useState<GitRemotes['remotes']>([])
  const [selectedRemote, setSelectedRemote] = useState('')
  const [pushPreview, setPushPreview] = useState<GitPushPreview | null>(null)
  const [pushApproval, setPushApproval] = useState<ApprovalRecord | null>(null)
  const [pushBusy, setPushBusy] = useState('')
  const [pushError, setPushError] = useState('')
  const [pushNotice, setPushNotice] = useState('')
  const [diff, setDiff] = useState<GitDiff | null>(null)
  const [staged, setStaged] = useState(false)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [refreshKey, setRefreshKey] = useState(0)
  const [commitMessage, setCommitMessage] = useState('')
  const [commitPreview, setCommitPreview] = useState<GitCommitPreview | null>(null)
  const [commitApproval, setCommitApproval] = useState<ApprovalRecord | null>(null)
  const [commitBusy, setCommitBusy] = useState('')
  const [commitError, setCommitError] = useState('')
  const [commitNotice, setCommitNotice] = useState('')

  const load = useCallback(async (signal?: AbortSignal) => {
    setLoading(true)
    setError('')
    try {
      const [nextStatus, nextBranches, nextRemotes] = await Promise.all([
        api.get<GitStatus>(`/git/projects/${encodeURIComponent(projectId)}/status`, signal),
        api.get<GitBranches>(`/git/projects/${encodeURIComponent(projectId)}/branches`, signal),
        api.get<GitRemotes>(`/git/projects/${encodeURIComponent(projectId)}/remotes`, signal),
      ])
      if (!signal?.aborted) {
        setStatus(nextStatus)
        setBranches(nextBranches)
        setRemotes(nextRemotes.remotes)
        setSelectedRemote(current => nextRemotes.remotes.some(remote => remote.name === current && remote.push_supported)
          ? current
          : nextRemotes.remotes.find(remote => remote.push_supported)?.name ?? '')
      }
    } catch (reason) {
      if (!signal?.aborted) {
        setStatus(null)
        setBranches(null)
        setRemotes([])
        setSelectedRemote('')
        setError(errorText(reason, 'Could not inspect this project Git repository.'))
      }
    } finally {
      if (!signal?.aborted) setLoading(false)
    }
  }, [projectId])

  useEffect(() => {
    const controller = new AbortController()
    void load(controller.signal)
    return () => controller.abort()
  }, [load, refreshKey])

  async function loadDiff() {
    setLoading(true)
    setError('')
    try {
      const result = await api.get<GitDiff>(
        `/git/projects/${encodeURIComponent(projectId)}/diff?staged=${staged ? 'true' : 'false'}`,
      )
      setDiff(result)
    } catch (reason) {
      setError(errorText(reason, 'Could not load the Git diff.'))
    } finally {
      setLoading(false)
    }
  }

  async function requestCommitApproval() {
    if (!commitMessage.trim() || commitBusy) return
    setCommitBusy('preview')
    setCommitError('')
    setCommitNotice('')
    try {
      const preview = await api.post<GitCommitPreview>(
        `/git/projects/${encodeURIComponent(projectId)}/commit/preview`,
        { message: commitMessage.trim() },
      )
      const approval = await createApproval(
        'git_write',
        projectId,
        preview.approval_payload,
        `Local Git commit on ${preview.branch}: ${preview.staged_paths.join(', ')}`,
      )
      setCommitPreview(preview)
      setCommitApproval(approval)
      setCommitNotice(`Approval ${approval.id} created. Review the exact staged snapshot before committing.`)
    } catch (reason) {
      setCommitError(errorText(reason, 'Could not prepare the local commit approval.'))
    } finally {
      setCommitBusy('')
    }
  }

  async function completeCommit(approveFirst: boolean) {
    if (!commitPreview || !commitApproval || commitBusy) return
    setCommitBusy('commit')
    setCommitError('')
    setCommitNotice('')
    try {
      if (approveFirst) {
        await decideApproval(commitApproval.id, true, 'Approved this exact local Git commit from Project Workspace.')
      }
      const result = await api.post<GitCommitResult>(
        `/git/projects/${encodeURIComponent(projectId)}/commit`,
        { message: commitPreview.message, approval_id: commitApproval.id },
      )
      setCommitNotice(`Committed ${result.commit_sha.slice(0, 12)} on ${result.branch}. No remote push was performed.`)
      setCommitPreview(null)
      setCommitApproval(null)
      setCommitMessage('')
      setDiff(null)
      setRefreshKey(value => value + 1)
    } catch (reason) {
      setCommitError(errorText(reason, 'Local Git commit failed.'))
    } finally {
      setCommitBusy('')
    }
  }

  async function denyCommit() {
    if (!commitApproval || commitBusy || commitApproval.status !== 'pending') return
    setCommitBusy('deny')
    setCommitError('')
    try {
      await decideApproval(commitApproval.id, false, 'Denied local Git commit from Project Workspace.')
      setCommitApproval(null)
      setCommitPreview(null)
      setCommitNotice('Local Git commit approval denied. No commit was created.')
    } catch (reason) {
      setCommitError(errorText(reason, 'Could not deny the commit approval.'))
    } finally {
      setCommitBusy('')
    }
  }

  async function requestPushApproval() {
    if (!selectedRemote || pushBusy) return
    setPushBusy('preview')
    setPushError('')
    setPushNotice('')
    try {
      const preview = await api.post<GitPushPreview>(
        `/git/projects/${encodeURIComponent(projectId)}/push/preview`,
        { remote: selectedRemote },
      )
      const approval = await createApproval(
        'git_write',
        projectId,
        preview.approval_payload,
        `Push ${preview.branch} to ${preview.remote} (${preview.host})`,
      )
      setPushPreview(preview)
      setPushApproval(approval)
      setPushNotice(`Approval ${approval.id} created for ${preview.branch} → ${preview.remote}.`)
    } catch (reason) {
      setPushError(errorText(reason, 'Could not prepare the remote push approval.'))
    } finally {
      setPushBusy('')
    }
  }

  async function completePush(approveFirst: boolean) {
    if (!pushPreview || !pushApproval || pushBusy) return
    setPushBusy('push')
    setPushError('')
    setPushNotice('')
    try {
      if (approveFirst) {
        await decideApproval(pushApproval.id, true, 'Approved this exact Git branch push from Project Workspace.')
      }
      const result = await api.post<GitPushResult>(
        `/git/projects/${encodeURIComponent(projectId)}/push`,
        { remote: pushPreview.remote, approval_id: pushApproval.id },
      )
      setPushNotice(`Pushed ${result.commit_sha.slice(0, 12)} to ${result.remote}/${result.branch}. No tags or force update.`)
      setPushPreview(null)
      setPushApproval(null)
      setRefreshKey(value => value + 1)
    } catch (reason) {
      setPushError(errorText(reason, 'Remote Git push failed.'))
    } finally {
      setPushBusy('')
    }
  }

  async function denyPush() {
    if (!pushApproval || pushBusy || pushApproval.status !== 'pending') return
    setPushBusy('deny')
    setPushError('')
    try {
      await decideApproval(pushApproval.id, false, 'Denied remote Git push from Project Workspace.')
      setPushApproval(null)
      setPushPreview(null)
      setPushNotice('Remote Git push approval denied. No push was performed.')
    } catch (reason) {
      setPushError(errorText(reason, 'Could not deny the push approval.'))
    } finally {
      setPushBusy('')
    }
  }

  return (
    <section className="git-inspection-panel" aria-labelledby="git-inspection-title">
      <div className="git-inspection-heading">
        <div>
          <p className="section-kicker">LOCAL SOURCE CONTROL</p>
          <h2 id="git-inspection-title"><GitBranch size={17} /> Git</h2>
          <p>Inspect local Git state and create approval-bound local commits. Push remains separate.</p>
        </div>
        <button className="secondary-button" onClick={() => { setDiff(null); setRefreshKey(value => value + 1) }} disabled={loading}>
          <RefreshCw size={14} /> Refresh
        </button>
      </div>

      {error && <div className="git-inspection-error" role="alert"><AlertTriangle size={15} /><span>{error}</span></div>}
      {loading && !status && <p className="git-inspection-muted" role="status">Checking local Git repository…</p>}

      {status && (
        <>
          <div className="git-inspection-summary">
            <div><span>Current branch</span><strong><GitBranch size={14} /> {status.branch || '(detached HEAD)'}</strong></div>
            <div><span>Changed files</span><strong>{status.change_count}{status.truncated ? '+' : ''}</strong></div>
            <div><span>Branches</span><strong>{branches?.branches.length ?? 0}</strong></div>
          </div>
          <div className="git-inspection-columns">
            <div className="git-inspection-list">
              <strong>Working tree</strong>
              {status.changes.length ? status.changes.map((change, index) => (
                <div className="git-inspection-file" key={`${change.path}-${index}`}>
                  <code>{change.path}</code>
                  <span>{change.index_status}{change.worktree_status}</span>
                </div>
              )) : <p className="git-inspection-muted">Working tree clean.</p>}
              {status.truncated && <p className="git-inspection-muted">Showing the first 100 changes.</p>}
            </div>
            <div className="git-inspection-list">
              <strong>Local branches</strong>
              {branches?.branches.length ? branches.branches.map(name => (
                <div className="git-inspection-file" key={name}><code>{name}</code>{name === branches.current && <span>CURRENT</span>}</div>
              )) : <p className="git-inspection-muted">No local branches found.</p>}
            </div>
          </div>
          <div className="git-inspection-diff-controls">
            <label><input type="checkbox" checked={staged} onChange={event => { setStaged(event.target.checked); setDiff(null) }} /> Show staged diff</label>
            <button className="secondary-button" onClick={() => void loadDiff()} disabled={loading}>View diff</button>
          </div>
          {diff && (
            <div className="git-inspection-diff">
              <pre>{diff.diff || 'No diff for this selection.'}</pre>
              {diff.truncated && <p className="git-inspection-muted">Diff preview truncated at 128 KiB.</p>}
              <p className="git-inspection-muted">{diff.note}</p>
            </div>
          )}
          <div className="git-commit-box">
            <div>
              <strong><GitCommit size={15} /> Local commit</strong>
              <p>Only staged changes can be committed. A one-time approval is required; push is separate and is not available yet.</p>
            </div>
            <label htmlFor={`git-commit-message-${projectId}`}>Commit message</label>
            <input
              id={`git-commit-message-${projectId}`}
              value={commitMessage}
              onChange={event => { setCommitMessage(event.target.value); setCommitError(''); setCommitNotice('') }}
              maxLength={500}
              placeholder="Describe the staged changes"
            />
            <button className="secondary-button" onClick={() => void requestCommitApproval()} disabled={!commitMessage.trim() || Boolean(commitBusy)}>
              {commitBusy === 'preview' ? 'Preparing review…' : <><ShieldCheck size={14} /> Review staged commit</>}
            </button>
            {commitNotice && <p className="git-commit-notice" role="status">{commitNotice}</p>}
            {commitError && <p className="git-commit-error" role="alert">{commitError}</p>}
            {commitPreview && commitApproval && (
              <div className="git-commit-review">
                <div className="git-commit-review-head">
                  <strong>Approval review</strong>
                  <span>{commitApproval.status.toUpperCase()}</span>
                </div>
                <p>Branch <code>{commitPreview.branch}</code> · {commitPreview.staged_paths.length} staged file(s)</p>
                <p>Snapshot <code>{commitPreview.staged_diff_sha256.slice(0, 20)}…</code></p>
                <ul>{commitPreview.staged_paths.map(file => <li key={file}><code>{file}</code></li>)}</ul>
                <pre>{commitPreview.diff}</pre>
                <p className="git-inspection-muted">The approval is bound to the exact branch, HEAD, index, staged diff and commit message. Any staged change invalidates it.</p>
                <div className="git-commit-actions">
                  <button className="secondary-button" onClick={() => void denyCommit()} disabled={Boolean(commitBusy) || commitApproval.status !== 'pending'}>Deny</button>
                  <button className="primary-button" onClick={() => void completeCommit(true)} disabled={Boolean(commitBusy) || commitApproval.status !== 'pending'}>
                    {commitBusy === 'commit' ? 'Committing…' : <><Lock size={13} /> Approve &amp; commit</>}
                  </button>
                  <button className="secondary-button" onClick={() => void completeCommit(false)} disabled={Boolean(commitBusy)}>
                    I approved it in Security Center — commit
                  </button>
                </div>
              </div>
            )}
          </div>
          <div className="git-push-box">
            <div>
              <strong>Remote push</strong>
              <p>Push is HTTPS-only for GitHub, GitLab and Bitbucket. Configure your own global Git credential helper first. It requires a separate one-time approval and never force-pushes or sends tags.</p>
            </div>
            <label htmlFor={`git-push-remote-${projectId}`}>Remote</label>
            <select
              id={`git-push-remote-${projectId}`}
              value={selectedRemote}
              onChange={event => { setSelectedRemote(event.target.value); setPushPreview(null); setPushApproval(null); setPushError(''); setPushNotice('') }}
              disabled={!remotes.some(remote => remote.push_supported) || Boolean(pushBusy)}
            >
              <option value="">Choose a supported remote</option>
              {remotes.map(remote => <option key={remote.name} value={remote.name} disabled={!remote.push_supported}>
                {remote.name}{remote.host ? ` · ${remote.host}` : ' · unsupported URL'}
              </option>)}
            </select>
            {!remotes.length && <p className="git-inspection-muted">No Git remote configured. Add an HTTPS remote named origin before pushing.</p>}
            {remotes.length > 0 && !remotes.some(remote => remote.push_supported) && <p className="git-inspection-muted">Configured remotes are not supported. Use a credential-free HTTPS GitHub, GitLab or Bitbucket URL.</p>}
            <button className="secondary-button" onClick={() => void requestPushApproval()} disabled={!selectedRemote || Boolean(pushBusy)}>
              {pushBusy === 'preview' ? 'Preparing push review…' : 'Review remote push'}
            </button>
            {pushNotice && <p className="git-commit-notice" role="status">{pushNotice}</p>}
            {pushError && <p className="git-commit-error" role="alert">{pushError}</p>}
            {pushPreview && pushApproval && (
              <div className="git-commit-review">
                <div className="git-commit-review-head"><strong>Push approval review</strong><span>{pushApproval.status.toUpperCase()}</span></div>
                <p>Remote <code>{pushPreview.remote}</code> · Host <code>{pushPreview.host}</code></p>
                <p>Branch <code>{pushPreview.branch}</code> · Commit <code>{pushPreview.head_sha.slice(0, 16)}…</code></p>
                <p>Refspec <code>{pushPreview.refspec}</code></p>
                <p className="git-inspection-muted">Approval binds the exact remote URL fingerprint, local HEAD and target branch. Non-fast-forward updates are rejected; force push is unavailable.</p>
                <div className="git-commit-actions">
                  <button className="secondary-button" onClick={() => void denyPush()} disabled={Boolean(pushBusy) || pushApproval.status !== 'pending'}>Deny</button>
                  <button className="primary-button" onClick={() => void completePush(true)} disabled={Boolean(pushBusy) || pushApproval.status !== 'pending'}>
                    {pushBusy === 'push' ? 'Pushing…' : 'Approve &amp; push'}
                  </button>
                  <button className="secondary-button" onClick={() => void completePush(false)} disabled={Boolean(pushBusy)}>
                    I approved it in Security Center — push
                  </button>
                </div>
              </div>
            )}
          </div>
        </>
      )}
      <p className="git-inspection-safety">Git inspection is read-only. Local commits and remote pushes each require separate approvals. Push is limited to one explicit branch on supported HTTPS hosts; no force push, tags, or deployment.</p>
    </section>
  )
}
