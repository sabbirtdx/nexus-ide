import { useEffect, useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { ArrowLeft, ChevronRight, File, Folder, RefreshCw } from 'lucide-react'
import {
  getProject,
  listProjectFiles,
  ProjectRecord,
  readProjectFile,
  WorkspaceEntry,
  WorkspaceListing,
} from '../../services/projects'

export default function ProjectWorkspacePage() {
  const { projectId = '' } = useParams()
  const [project, setProject] = useState<ProjectRecord | null>(null)
  const [listing, setListing] = useState<WorkspaceListing | null>(null)
  const [currentPath, setCurrentPath] = useState('')
  const [selectedFile, setSelectedFile] = useState('')
  const [fileContent, setFileContent] = useState('')
  const [loading, setLoading] = useState(true)
  const [loadingFile, setLoadingFile] = useState(false)
  const [error, setError] = useState('')
  const [fileError, setFileError] = useState('')
  const [refreshKey, setRefreshKey] = useState(0)

  useEffect(() => {
    if (!projectId) return
    const controller = new AbortController()
    getProject(projectId, controller.signal)
      .then(data => { if (!controller.signal.aborted) setProject(data) })
      .catch(reason => { if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : 'Could not load project.') })
    return () => controller.abort()
  }, [projectId])

  useEffect(() => {
    if (!projectId) return
    const controller = new AbortController()
    setLoading(true)
    setError('')
    listProjectFiles(projectId, currentPath, controller.signal)
      .then(data => { if (!controller.signal.aborted) setListing(data) })
      .catch(reason => { if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : 'Could not read workspace.') })
      .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [projectId, currentPath, refreshKey])

  useEffect(() => {
    if (!projectId || !selectedFile) {
      setFileContent('')
      return
    }
    const controller = new AbortController()
    setLoadingFile(true)
    setFileError('')
    readProjectFile(projectId, selectedFile, controller.signal)
      .then(data => { if (!controller.signal.aborted) setFileContent(data.content) })
      .catch(reason => { if (!controller.signal.aborted) setFileError(reason instanceof Error ? reason.message : 'Could not preview this file.') })
      .finally(() => { if (!controller.signal.aborted) setLoadingFile(false) })
    return () => controller.abort()
  }, [projectId, selectedFile])

  const breadcrumbs = useMemo(() => currentPath ? currentPath.split('/').filter(Boolean) : [], [currentPath])

  function openEntry(entry: WorkspaceEntry) {
    if (entry.kind === 'directory') {
      setCurrentPath(entry.path)
      setSelectedFile('')
      setFileError('')
    } else {
      setSelectedFile(entry.path)
      setFileError('')
    }
  }

  return (
    <section className="page-shell project-workspace-page">
      <div className="workspace-heading">
        <div>
          <Link to="/projects" className="back-link"><ArrowLeft size={14} /> All projects</Link>
          <p className="section-kicker">PROJECT WORKSPACE</p>
          <h1>{project?.name ?? 'Project workspace'}</h1>
          <p>{project?.description || 'Inspect project files in a read-only preview.'}</p>
        </div>
        <button className="secondary-button" onClick={() => setRefreshKey(value => value + 1)} disabled={loading}><RefreshCw size={14} /> Refresh files</button>
      </div>

      {error && <div className="project-error" role="alert"><strong>Workspace unavailable</strong><span>{error}</span><small>Check that the local runtime is running and the project workspace still exists.</small></div>}

      <div className="workspace-browser">
        <aside className="file-explorer">
          <div className="file-explorer-header"><strong>FILES</strong><span>{listing?.entries.length ?? 0} items</span></div>
          <div className="file-breadcrumbs">
            <button className={!currentPath ? 'current' : ''} onClick={() => { setCurrentPath(''); setSelectedFile('') }}>Root</button>
            {breadcrumbs.map((part, index) => {
              const path = breadcrumbs.slice(0, index + 1).join('/')
              return <span className="breadcrumb-part" key={path}><ChevronRight size={12} /><button className={index === breadcrumbs.length - 1 ? 'current' : ''} onClick={() => { setCurrentPath(path); setSelectedFile('') }}>{part}</button></span>
            })}
          </div>
          {listing?.parent_path !== null && listing?.parent_path !== undefined && (
            <button className="parent-folder" onClick={() => { setCurrentPath(listing.parent_path ?? ''); setSelectedFile('') }}><ArrowLeft size={13} /> Parent folder</button>
          )}
          {loading ? <p className="file-tree-message">Loading files…</p> : listing?.entries.length ? (
            <div className="file-list">
              {listing.entries.map(entry => (
                <button key={entry.path} className={`file-entry ${selectedFile === entry.path ? 'selected' : ''} ${entry.kind}`} onClick={() => openEntry(entry)} title={entry.path}>
                  {entry.kind === 'directory' ? <Folder size={15} /> : <File size={15} />}
                  <span>{entry.name}</span>
                  {entry.kind === 'directory' && <ChevronRight size={13} />}
                </button>
              ))}
              {listing.truncated && <p className="file-tree-message">Showing the first 250 entries in this folder.</p>}
            </div>
          ) : !error ? <p className="file-tree-message">This folder is empty.</p> : null}
        </aside>

        <section className="file-preview">
          <div className="file-preview-header"><span>{selectedFile || 'File preview'}</span><span>READ ONLY</span></div>
          {loadingFile ? <div className="file-preview-empty">Loading file…</div> : fileError ? <div className="file-preview-empty" role="alert">{fileError}</div> : selectedFile ? (
            <pre className="code-preview"><code>{fileContent}</code></pre>
          ) : (
            <div className="file-preview-empty"><File size={24} /><strong>Select a file</strong><span>Choose a text file from the explorer to preview its contents.</span></div>
          )}
        </section>
      </div>
      <p className="workspace-safety-note">File access is read-only in this milestone. Editing, deleting, terminal execution, and AI agent access are not enabled yet.</p>
    </section>
  )
}
