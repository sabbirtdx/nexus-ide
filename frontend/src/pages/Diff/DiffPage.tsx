import { useState } from 'react'
import { Diff as DiffIcon, FileCode2, Minus, Plus } from 'lucide-react'
import { diffProjectFiles, WorkspaceFileDiff } from '../../services/projects'
import { useProjects } from '../../hooks/useProjects'
import { ErrorNotice, PageHeader, ProjectSelect } from '../../components/ui'

function diffLineClass(line: string): string {
  if (line.startsWith('+++') || line.startsWith('---')) return 'diff-line diff-file'
  if (line.startsWith('+')) return 'diff-line diff-added'
  if (line.startsWith('-')) return 'diff-line diff-removed'
  if (line.startsWith('@@')) return 'diff-line diff-hunk'
  return 'diff-line diff-context'
}

export default function DiffPage() {
  const { projects, loading } = useProjects()
  const [projectId, setProjectId] = useState('')
  const [fromPath, setFromPath] = useState('')
  const [toPath, setToPath] = useState('')
  const [result, setResult] = useState<WorkspaceFileDiff | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function compare() {
    setError('')
    setResult(null)
    if (!projectId || !fromPath.trim() || !toPath.trim()) {
      setError('Choose a project and enter both file paths.')
      return
    }
    if (fromPath.trim() === toPath.trim()) {
      setError('Choose two different file paths to compare.')
      return
    }
    setBusy(true)
    try {
      const data = await diffProjectFiles(projectId, fromPath.trim(), toPath.trim())
      setResult(data)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Diff failed')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="page-shell">
      <PageHeader
        icon={<DiffIcon size={16} />}
        title="Diff Files"
        description="Compare two text files in a project workspace. Changes are shown as a readable unified diff."
      />
      <div className="panel diff-controls">
        <ProjectSelect projects={projects} value={projectId} onChange={value => { setProjectId(value); setResult(null); setError('') }} />
        <div className="diff-path-grid">
          <label className="form-field">
            <span>Original file</span>
            <input value={fromPath} onChange={event => setFromPath(event.target.value)} placeholder="e.g. src/original.ts" aria-label="Original file path" />
          </label>
          <label className="form-field">
            <span>Changed file</span>
            <input value={toPath} onChange={event => setToPath(event.target.value)} placeholder="e.g. src/updated.ts" aria-label="Changed file path" />
          </label>
        </div>
        <div className="diff-actions">
          <p>Paths are relative to the selected project workspace.</p>
          <button className="primary-button" onClick={() => void compare()} disabled={busy || loading || !projectId || !fromPath.trim() || !toPath.trim()}>
            {busy ? 'Comparing…' : 'Compare files'}
          </button>
        </div>
      </div>
      {error ? <ErrorNotice message={error} /> : null}
      {result ? (
        <section className="diff-result" aria-live="polite" aria-label="File comparison result">
          <header className="diff-result-header">
            <div className="diff-result-title">
              <FileCode2 size={16} />
              <div>
                <strong>Comparison result</strong>
                <span>{result.from_path} → {result.to_path}</span>
              </div>
            </div>
            <div className="diff-stats" aria-label={String(result.lines_added) + ' additions and ' + String(result.lines_removed) + ' deletions'}>
              <span className="diff-stat-added"><Plus size={13} /> {result.lines_added}</span>
              <span className="diff-stat-removed"><Minus size={13} /> {result.lines_removed}</span>
            </div>
          </header>
          {result.diff.length ? (
            <div className="diff-code" role="region" aria-label="Unified diff" tabIndex={0}>
              {result.diff.map((line, index) => (
                <div className={diffLineClass(line)} key={index}>
                  <span className="diff-line-number" aria-hidden="true">{index + 1}</span>
                  <code>{line || ' '}</code>
                </div>
              ))}
            </div>
          ) : (
            <div className="diff-identical">
              <FileCode2 size={20} />
              <strong>No differences found</strong>
              <span>The two files contain identical text.</span>
            </div>
          )}
        </section>
      ) : null}
    </section>
  )
}
