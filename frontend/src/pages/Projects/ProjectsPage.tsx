import { FormEvent, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { FolderKanban, Plus, RefreshCw, X } from 'lucide-react'
import { createProject, listProjects, ProjectRecord } from '../../services/projects'

export default function ProjectsPage() {
  const [projects, setProjects] = useState<ProjectRecord[]>([])
  const [loading, setLoading] = useState(true)
  const [creating, setCreating] = useState(false)
  const [saving, setSaving] = useState(false)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    listProjects(controller.signal)
      .then(data => { if (!controller.signal.aborted) { setProjects(data); setError('') } })
      .catch(reason => { if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : 'Could not load projects.') })
      .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [])

  async function handleCreate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!name.trim() || saving) return
    setSaving(true)
    setError('')
    setNotice('')
    try {
      const project = await createProject({ name: name.trim(), description: description.trim() })
      setProjects(current => [project, ...current])
      setName('')
      setDescription('')
      setCreating(false)
      setNotice(`Project “${project.name}” created in its own local workspace.`)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Project creation failed.')
    } finally {
      setSaving(false)
    }
  }

  async function refreshProjects() {
    setLoading(true)
    setError('')
    try {
      setProjects(await listProjects())
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not load projects.')
    } finally {
      setLoading(false)
    }
  }

  return (
    <section className="page-shell projects-page">
      <div className="page-heading projects-heading">
        <span className="page-icon"><FolderKanban size={21} /></span>
        <div><p className="section-kicker">DEVELOPMENT</p><h1>Projects</h1><p>Each project gets its own local workspace directory.</p></div>
        <div className="projects-heading-actions">
          <button className="secondary-button" onClick={refreshProjects} disabled={loading} aria-label="Refresh projects"><RefreshCw size={15} /> Refresh</button>
          <button className="primary-button" onClick={() => { setCreating(value => !value); setError(''); setNotice('') }}><Plus size={15} /> New project</button>
        </div>
      </div>

      {notice && <p className="project-notice" role="status">{notice}</p>}
      {error && <div className="project-error" role="alert"><strong>Project service unavailable</strong><span>{error}</span><small>Start the NEXUS local runtime and refresh this page. Project data is not stored in the browser.</small></div>}

      {creating && (
        <form className="project-form" onSubmit={handleCreate}>
          <div className="project-form-title"><div><h2>Create a project</h2><p>A new isolated workspace folder will be created locally.</p></div><button type="button" className="icon-button" onClick={() => setCreating(false)} aria-label="Close form"><X size={17} /></button></div>
          <label htmlFor="project-name">Project name</label>
          <input id="project-name" value={name} onChange={event => setName(event.target.value)} maxLength={80} required placeholder="e.g. My portfolio website" />
          <label htmlFor="project-description">Description <span>Optional</span></label>
          <textarea id="project-description" value={description} onChange={event => setDescription(event.target.value)} maxLength={500} rows={2} placeholder="What are you building?" />
          <div className="project-form-actions"><button type="button" className="secondary-button" onClick={() => setCreating(false)}>Cancel</button><button type="submit" className="primary-button" disabled={!name.trim() || saving}>{saving ? 'Creating…' : 'Create project'}</button></div>
        </form>
      )}

      {loading ? <div className="project-loading" role="status">Loading local projects…</div> : error ? null : projects.length === 0 ? (
        <div className="projects-empty"><FolderKanban size={25} /><h2>No projects yet</h2><p>Create your first project. NEXUS will create a dedicated local workspace for it.</p><button className="primary-button" onClick={() => setCreating(true)}><Plus size={15} /> Create first project</button></div>
      ) : (
        <div className="project-grid">
          {projects.map(project => (
            <Link className="project-card" key={project.id} to={`/projects/${project.id}`}>
              <div className="project-card-top"><span className="project-card-icon"><FolderKanban size={18} /></span><span className="project-local-label">LOCAL</span></div>
              <h2>{project.name}</h2>
              <p>{project.description || 'No description added.'}</p>
              <div className="project-card-footer"><span>Created {new Date(project.created_at).toLocaleDateString()}</span><code>{project.id.slice(0, 8)}</code></div>
            </article>
          ))}
        </div>
      )}
    </section>
  )
}
