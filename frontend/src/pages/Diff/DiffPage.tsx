import { useState } from 'react'
import { Diff as DiffIcon } from 'lucide-react'
import { diffProjectFiles, WorkspaceFileDiff } from '../../services/projects'
import { useProjects } from '../../hooks/useProjects'
import { ErrorNotice, PageHeader, ProjectSelect } from '../../components/ui'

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
    if (!projectId || !fromPath || !toPath) {
      setError('Choose a project and two file paths.')
      return
    }
    setBusy(true)
    try {
      const data = await diffProjectFiles(projectId, fromPath, toPath)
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
        description="Compare two workspace files with a unified diff."
      />
      <ProjectSelect projects={projects} value={projectId} onChange={setProjectId} />
      <label className="form-field">
        From path
        <input value={fromPath} onChange={event => setFromPath(event.target.value)} placeholder="e.g. src/a.py" />
      </label>
      <label className="form-field">
        To path
        <input value={toPath} onChange={event => setToPath(event.target.value)} placeholder="e.g. src/b.py" />
      </label>
      <button onClick={compare} disabled={busy}>Compare</button>
      {error ? <ErrorNotice message={error} /> : null}
      {result ? (
        <div>
          <p>
            {result.lines_added} additions · {result.lines_removed} deletions
          </p>
          <pre>{result.diff.join('\n')}</pre>
        </div>
      ) : null}
    </section>
  )
}
