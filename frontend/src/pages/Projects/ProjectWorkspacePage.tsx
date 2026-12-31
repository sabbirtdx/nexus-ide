import { useEffect, useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { ArrowLeft, ChevronRight, Eye, File, Folder, RefreshCw, Save, RotateCcw } from 'lucide-react'
import GitInspectionPanel from './GitInspectionPanel'
import {
  getProject,
  listProjectFiles,
  ProjectRecord,
  readProjectFile,
  WorkspaceEntry,
  WorkspaceListing,
  writeProjectFile,
} from '../../services/projects'

export default function ProjectWorkspacePage() {
  const { projectId = '' } = useParams()
  const [project, setProject] = useState<ProjectRecord | null>(null)
  const [listing, setListing] = useState<WorkspaceListing | null>(null)
  const [currentPath, setCurrentPath] = useState('')
  const [selectedFile, setSelectedFile] = useState('')
  const [fileContent, setFileContent] = useState('')
  const [draftContent, setDraftContent] = useState('')
  const [fileSha256, setFileSha256] = useState('')
  const [loading, setLoading] = useState(true)
  const [loadingFile, setLoadingFile] = useState(false)
  const [saving, setSaving] = useState(false)
  const [confirmSave, setConfirmSave] = useState(false)
  const [error, setError] = useState('')
  const [fileError, setFileError] = useState('')
  const [saveError, setSaveError] = useState('')
  const [saveNotice, setSaveNotice] = useState('')
  const [refreshKey, setRefreshKey] = useState(0)
  const [fileReloadKey, setFileReloadKey] = useState(0)

  const hasUnsavedChanges = draftContent !== fileContent
  const breadcrumbs = useMemo(() => currentPath ? currentPath.split('/').filter(Boolean) : [], [currentPath])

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
      setDraftContent('')
      setFileSha256('')
      return
    }
    const controller = new AbortController()
    setLoadingFile(true)
    setFileError('')
    setSaveError('')
    setSaveNotice('')
    setConfirmSave(false)
    readProjectFile(projectId, selectedFile, controller.signal)
      .then(data => {
        if (!controller.signal.aborted) {
          setFileContent(data.content)
          setDraftContent(data.content)
          setFileSha256(data.sha256)
        }
      })
      .catch(reason => { if (!controller.signal.aborted) setFileError(reason instanceof Error ? reason.message : 'Could not preview this file.') })
      .finally(() => { if (!controller.signal.aborted) setLoadingFile(false) })
    return () => controller.abort()
  }, [projectId, selectedFile, fileReloadKey])

  function openEntry(entry: WorkspaceEntry) {
    if (entry.kind === 'directory') {
      if (hasUnsavedChanges && !window.confirm('Discard unsaved changes and open this folder?')) return
      setCurrentPath(entry.path)
      setSelectedFile('')
      setFileError('')
      setSaveError('')
      setSaveNotice('')
    } else {
      if (hasUnsavedChanges && !window.confirm('Discard unsaved changes and open another file?')) return
      setSelectedFile(entry.path)
      setFileError('')
      setSaveError('')
      setSaveNotice('')
    }
  }

  function navigateFolder(path: string) {
    if (hasUnsavedChanges && !window.confirm('Discard unsaved changes and change folders?')) return
    setCurrentPath(path)
    setSelectedFile('')
    setSaveError('')
    setSaveNotice('')
  }

  async function applySave() {
    if (!projectId || !selectedFile || !fileSha256 || !hasUnsavedChanges || saving) return
    setSaving(true)
    setSaveError('')
    setSaveNotice('')
    try {
      const result = await writeProjectFile(projectId, selectedFile, draftContent, fileSha256)
      setFileContent(draftContent)
      setFileSha256(result.sha256)
      setConfirmSave(false)
      setSaveNotice('File saved locally. The previous version was checked before replacement.')
      setRefreshKey(value => value + 1)
    } catch (reason) {
      setSaveError(reason instanceof Error ? reason.message : 'File save failed.')
    } finally {
      setSaving(false)
    }
  }

  const hasConflict = saveError.toLowerCase().includes('changed') || saveError.toLowerCase().includes('no longer exists')

  return (
    <section className="page-shell project-workspace-page">
      <div className="workspace-heading">
        <div>
          <Link to="/projects" className="back-link"><ArrowLeft size={14} /> All projects</Link>
          <p className="section-kicker">PROJECT WORKSPACE</p>
          <h1>{project?.name ?? 'Project workspace'}</h1>
          <p>{project?.description || 'Browse and edit files in this local project.'}</p>
        </div>
        <div className="projects-heading-actions"><Link to={`/workspace?project=${encodeURIComponent(projectId)}${selectedFile ? `&file=${encodeURIComponent(selectedFile)}` : ""}`} className="secondary-button"><File size={14} /> Open full code workspace</Link><button className="secondary-button" onClick={() => setRefreshKey(value => value + 1)} disabled={loading}><RefreshCw size={14} /> Refresh files</button></div>
      </div>

      {error && <div className="project-error" role="alert"><strong>Workspace unavailable</strong><span>{error}</span><small>Check that the local runtime is running and the project workspace still exists.</small></div>}

      {project && <GitInspectionPanel projectId={project.id} />}

      <div className="workspace-browser">
        <aside className="file-explorer">
          <div className="file-explorer-header"><strong>FILES</strong><span>{listing?.entries.length ?? 0} items</span></div>
          <div className="file-breadcrumbs">
            <button className={!currentPath ? 'current' : ''} onClick={() => navigateFolder('')}>Root</button>
            {breadcrumbs.map((part, index) => {
              const path = breadcrumbs.slice(0, index + 1).join('/')
              return <span className="breadcrumb-part" key={path}><ChevronRight size={12} /><button className={index === breadcrumbs.length - 1 ? 'current' : ''} onClick={() => navigateFolder(path)}>{part}</button></span>
            })}
          </div>
          {currentPath !== '' && (
            <button className="parent-folder" onClick={() => navigateFolder(listing?.parent_path ?? '')}><ArrowLeft size={13} /> Parent folder</button>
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
          <div className="file-preview-header"><span>{selectedFile || 'Code editor'}</span><span>{selectedFile ? 'LOCAL FILE' : 'NO FILE SELECTED'}</span></div>
          {selectedFile && (
            <div className="editor-toolbar">
              <span>{hasUnsavedChanges ? 'Unsaved changes' : 'Saved version'}</span>
              <div>
                {/\.(html?|svg)$/i.test(selectedFile) && <Link className="secondary-button" to={`/workspace?project=${encodeURIComponent(projectId)}&tab=preview&file=${encodeURIComponent(selectedFile)}`}><Eye size={13} /> Preview saved version</Link>}
                <button className="secondary-button" onClick={() => setDraftContent(fileContent)} disabled={!hasUnsavedChanges || saving}><RotateCcw size={13} /> Discard</button>
                <button className="primary-button" onClick={() => setConfirmSave(true)} disabled={!hasUnsavedChanges || saving || loadingFile}><Save size={13} /> Review save</button>
              </div>
            </div>
          )}
          {loadingFile ? <div className="file-preview-empty">Loading file…</div> : fileError ? <div className="file-preview-empty" role="alert">{fileError}</div> : selectedFile ? (
            <textarea className="code-editor" value={draftContent} onChange={event => { setDraftContent(event.target.value); setSaveError(''); setSaveNotice('') }} spellCheck={false} aria-label={`Edit ${selectedFile}`} />
          ) : (
            <div className="file-preview-empty"><File size={24} /><strong>Select a file</strong><span>Choose a text file from the explorer to open it in the editor.</span></div>
          )}
          {saveNotice && <p className="save-notice" role="status">{saveNotice}</p>}
          {saveError && <div className="save-error" role="alert"><span>{saveError}</span>{hasConflict && <button className="secondary-button" onClick={() => setFileReloadKey(value => value + 1)}>Reload latest file</button>}</div>}
        </section>
      </div>

      {confirmSave && (
        <div className="save-review-backdrop" role="presentation">
          <section className="save-review-panel" role="dialog" aria-modal="true" aria-labelledby="save-review-title">
            <div className="save-review-heading"><div><p className="section-kicker">EXPLICIT SAVE APPROVAL</p><h2 id="save-review-title">Review file changes</h2><p>{selectedFile}</p></div><span>LOCAL WRITE</span></div>
            <div className="save-review-grid">
              <div><strong>Current version</strong><pre>{fileContent.slice(0, 4000)}{fileContent.length > 4000 ? '\n… preview truncated' : ''}</pre></div>
              <div><strong>Proposed version</strong><pre>{draftContent.slice(0, 4000)}{draftContent.length > 4000 ? '\n… preview truncated' : ''}</pre></div>
            </div>
            <p className="save-review-warning">The save is applied only after you select “Apply changes”. NEXUS checks the original file hash first and refuses to overwrite a newer external change.</p>
            <div className="save-review-actions"><button className="secondary-button" onClick={() => setConfirmSave(false)} disabled={saving}>Cancel</button><button className="primary-button" onClick={applySave} disabled={saving}>{saving ? 'Saving…' : 'Apply changes'}</button></div>
          </section>
        </div>
      )}
      <p className="workspace-safety-note">File editing is user-approved and hash-guarded. AI agent writes, file deletion, and terminal execution are not enabled yet.</p>
    </section>
  )
}
