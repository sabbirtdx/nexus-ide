import { useCallback, useEffect, useState } from 'react'
import { AlertTriangle, GitBranch, RefreshCw } from 'lucide-react'
import { api, errorText } from '../../services/api'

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
type GitDiff = { diff: string; staged: boolean; truncated: boolean; note: string }

export default function GitInspectionPanel({ projectId }: { projectId: string }) {
  const [status, setStatus] = useState<GitStatus | null>(null)
  const [branches, setBranches] = useState<GitBranches | null>(null)
  const [diff, setDiff] = useState<GitDiff | null>(null)
  const [staged, setStaged] = useState(false)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [refreshKey, setRefreshKey] = useState(0)

  const load = useCallback(async (signal?: AbortSignal) => {
    setLoading(true)
    setError('')
    try {
      const [nextStatus, nextBranches] = await Promise.all([
        api.get<GitStatus>(`/git/projects/${encodeURIComponent(projectId)}/status`, signal),
        api.get<GitBranches>(`/git/projects/${encodeURIComponent(projectId)}/branches`, signal),
      ])
      if (!signal?.aborted) {
        setStatus(nextStatus)
        setBranches(nextBranches)
      }
    } catch (reason) {
      if (!signal?.aborted) {
        setStatus(null)
        setBranches(null)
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

  return (
    <section className="git-inspection-panel" aria-labelledby="git-inspection-title">
      <div className="git-inspection-heading">
        <div>
          <p className="section-kicker">LOCAL SOURCE CONTROL</p>
          <h2 id="git-inspection-title"><GitBranch size={17} /> Git</h2>
          <p>Read-only inspection. Commit and push are not enabled in this panel.</p>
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
        </>
      )}
      <p className="git-inspection-safety">Inspection does not modify Git state or contact a remote. Untracked files appear in status but not in the diff.</p>
    </section>
  )
}
