import { useEffect, useState, type FormEvent } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { AlertTriangle, CheckCircle2, Clock3, Command, LoaderCircle, Play, RefreshCw, ShieldCheck, Square, Terminal as TerminalIcon } from 'lucide-react'
import { listProjects, type ProjectRecord } from '../../services/projects'
import {
  approveTerminalCommand, cancelTerminalCommand, createTerminalCommand,
  executeTerminalCommand, getTerminalCapability, getTerminalCommand,
  listTerminalCommands, type TerminalCapability, type TerminalExecution,
} from '../../services/terminal'

function statusLabel(status: TerminalExecution['status']) {
  return status.replaceAll('_', ' ')
}

export default function TerminalPage() {
  const [searchParams] = useSearchParams()
  const requestedProjectId = searchParams.get('projectId') || ''
  const requestedProposalId = searchParams.get('proposalId') || ''
  const [proposalId, setProposalId] = useState(requestedProposalId)
  const [projects, setProjects] = useState<ProjectRecord[]>([])
  const [projectId, setProjectId] = useState('')
  const [capability, setCapability] = useState<TerminalCapability | null>(null)
  const [commands, setCommands] = useState<TerminalExecution[]>([])
  const [selected, setSelected] = useState<TerminalExecution | null>(null)
  const [command, setCommand] = useState('python -m pytest')
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  useEffect(() => {
    let active = true
    Promise.all([getTerminalCapability(), listProjects()])
      .then(([available, items]) => {
        if (!active) return
        setCapability(available)
        setProjects(items)
        setProjectId(current => current || items.find(item => item.id === requestedProjectId)?.id || items[0]?.id || '')
      })
      .catch(reason => {
        if (active) setError(reason instanceof Error ? reason.message : 'Could not connect to the local runtime.')
      })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [])

  useEffect(() => {
    if (!projectId) { setCommands([]); setSelected(null); return }
    let active = true
    listTerminalCommands(projectId)
      .then(items => { if (active) setCommands(items) })
      .catch(reason => { if (active) setError(reason instanceof Error ? reason.message : 'Could not load command history.') })
    return () => { active = false }
  }, [projectId])

  useEffect(() => {
    if (!selected || selected.status !== 'running') return
    const timer = window.setInterval(() => {
      getTerminalCommand(selected.id).then(latest => {
        setSelected(latest)
        setCommands(current => current.map(item => item.id === latest.id ? latest : item))
      }).catch(reason => setError(reason instanceof Error ? reason.message : 'Could not refresh command status.'))
    }, 1000)
    return () => window.clearInterval(timer)
  }, [selected?.id, selected?.status])

  async function refresh() {
    if (!projectId) return
    setError('')
    try {
      const items = await listTerminalCommands(projectId)
      setCommands(items)
      if (selected) setSelected(await getTerminalCommand(selected.id))
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not refresh terminal history.')
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!projectId || !capability?.available || !command.trim() || saving) return
    setSaving(true)
    setError('')
    setNotice('')
    try {
      const created = await createTerminalCommand(projectId, command.trim(), proposalId || undefined)
      setSelected(created)
      setCommands(current => [created, ...current.filter(item => item.id !== created.id)])
      setNotice('Command saved as pending. It has not run.')
      setCommand('')
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not submit this command.')
    } finally {
      setSaving(false)
    }
  }

  async function approve() {
    if (!selected || selected.status !== 'pending') return
    setSaving(true); setError(''); setNotice('')
    try {
      const updated = await approveTerminalCommand(selected.id)
      setSelected(updated)
      setCommands(current => current.map(item => item.id === updated.id ? updated : item))
      setNotice('This exact command is approved. Press Run command to execute it.')
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Approval failed.') }
    finally { setSaving(false) }
  }

  async function run() {
    if (!selected || selected.status !== 'approved') return
    setSaving(true); setError(''); setNotice('')
    try {
      const updated = await executeTerminalCommand(selected.id)
      setSelected(updated)
      setCommands(current => current.map(item => item.id === updated.id ? updated : item))
      setNotice('Execution request started. Status and output will refresh automatically.')
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Execution failed.') }
    finally { setSaving(false) }
  }

  async function cancel() {
    if (!selected || !['pending', 'approved', 'running'].includes(selected.status)) return
    setSaving(true); setError('')
    try {
      const updated = await cancelTerminalCommand(selected.id)
      setSelected(updated)
      setCommands(current => current.map(item => item.id === updated.id ? updated : item))
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Cancellation failed.') }
    finally { setSaving(false) }
  }

  return (
    <section className="page-shell terminal-page">
      <div className="page-heading">
        <span className="page-icon"><TerminalIcon size={21} /></span>
        <div><p className="section-kicker">DEVELOPMENT · EXECUTION</p><h1>Terminal</h1><p>Run approved build and test commands inside an isolated project workspace.</p></div>
        <button className="secondary-button terminal-refresh" onClick={refresh} disabled={!projectId}><RefreshCw size={14} /> Refresh</button>
      </div>

      <div className="terminal-security-note">
        <ShieldCheck size={19} />
        <div><strong>Restricted execution · Network disabled</strong><p>The selected project is the only persistent writable host path; /tmp is disposable. System mounts are read-only, direct shell commands are not accepted, and each exact command requires separate approval.</p></div>
      </div>

      {error && <div className="project-error" role="alert"><strong>Terminal request failed</strong><span>{error}</span></div>}
      {notice && <p className="project-notice" role="status">{notice}</p>}

      {loading ? <div className="project-loading">Checking local sandbox…</div> : (
        <>
          <section className="terminal-capability">
            <div className="terminal-capability-heading"><span className="field-label">Sandbox capability</span><strong className={capability?.available ? 'terminal-enabled' : 'terminal-disabled'}>{capability?.available ? 'AVAILABLE' : 'UNAVAILABLE'}</strong></div>
            <p>{capability?.reason || 'Bubblewrap is available. Commands will run without network access and outside the host home directory.'}</p>
            {!capability?.available && <small>Command execution is fail-closed. NEXUS will not fall back to an unrestricted host shell.</small>}
          </section>

          {projects.length === 0 ? (
            <div className="projects-empty"><Command size={24} /><h2>No local project</h2><p>Create a project before submitting a terminal command.</p><Link className="primary-button" to="/projects">Open Projects</Link></div>
          ) : (
            <div className="terminal-layout">
              <div className="terminal-main-column">
                <form className="terminal-command-form" onSubmit={submit}>
                  <div className="terminal-form-title"><div><h2>New command request</h2><p>Submission only creates a pending request. Nothing runs automatically.</p></div><span className="terminal-pending-label">APPROVAL REQUIRED</span></div>
                  {proposalId && <p className="terminal-linked-proposal"><ShieldCheck size={13} /> This command will be recorded as verification evidence for applied proposal <code>{proposalId.slice(0, 8)}</code>.</p>}
                  <label htmlFor="terminal-project">Project workspace</label>
                  <select id="terminal-project" value={projectId} onChange={event => { setProjectId(event.target.value); setSelected(null); setNotice(''); setError('') }}>
                    {projects.map(project => <option key={project.id} value={project.id}>{project.name}</option>)}
                  </select>
                  <label htmlFor="terminal-command">Command</label>
                  <input id="terminal-command" value={command} onChange={event => setCommand(event.target.value)} maxLength={4096} placeholder="python -m pytest" autoComplete="off" spellCheck={false} />
                  <p className="terminal-command-hint">Examples: <code>python -m pytest</code>, <code>npm run build</code>, <code>node --version</code>. No shell pipes, redirects, or shell scripts.</p>
                  <button className="primary-button" type="submit" disabled={!capability?.available || !command.trim() || saving}><Command size={14} /> {saving ? 'Submitting…' : 'Submit for approval'}</button>
                </form>

                {selected && (
                  <section className="terminal-selected">
                    <div className="terminal-selected-heading"><div><p className="section-kicker">SELECTED REQUEST</p><h2>Command details</h2></div><span className={'terminal-status status-' + selected.status}>{statusLabel(selected.status)}</span></div>
                    <pre className="terminal-command-display"><code>{selected.display_command}</code></pre>
                    <div className="terminal-command-meta"><span>Project: {projects.find(item => item.id === selected.project_id)?.name || selected.project_id.slice(0, 8)}</span><span>Created {new Date(selected.created_at).toLocaleString()}</span></div>
                    {selected.proposal_id && <p className="terminal-linked-proposal"><ShieldCheck size={13} /> Verification evidence for applied proposal <code>{selected.proposal_id.slice(0, 8)}</code></p>}
                    {selected.status === 'pending' && <p className="terminal-approval-copy"><AlertTriangle size={14} /> Review the exact command above. Approval does not execute it.</p>}
                    <div className="terminal-action-row">
                      {selected.status === 'pending' && <button className="primary-button" onClick={approve} disabled={saving}><CheckCircle2 size={14} /> Approve exact command</button>}
                      {selected.status === 'approved' && <button className="primary-button" onClick={run} disabled={saving || !capability?.available}><Play size={14} /> Run command</button>}
                      {selected.status === 'running' && <span className="terminal-running"><LoaderCircle size={14} /> Running in sandbox…</span>}
                      {['pending', 'approved', 'running'].includes(selected.status) && <button className="secondary-button" onClick={cancel} disabled={saving}><Square size={13} /> Cancel</button>}
                    </div>
                    {(selected.output || selected.error) && <div className="terminal-output-section"><h3>Execution output</h3>{selected.error && <p className="terminal-error-text">{selected.error}</p>}<pre className="terminal-output"><code>{selected.output || '(No output)'}</code></pre>{selected.exit_code !== null && <small>Exit code: {selected.exit_code}</small>}</div>}
                    {selected.events && selected.events.length > 0 && <details className="terminal-events"><summary>Execution events ({selected.events.length})</summary>{selected.events.map(event => <div key={event.id}><time>{new Date(event.created_at).toLocaleTimeString()}</time><span>{event.message}</span></div>)}</details>}
                  </section>
                )}
              </div>

              <aside className="terminal-history">
                <div className="terminal-history-heading"><div><h2>Command history</h2><p>Current project</p></div><Clock3 size={17} /></div>
                {commands.length === 0 ? <p className="terminal-empty-history">No command requests for this project.</p> : commands.map(item => (
                  <button key={item.id} className={'terminal-history-item ' + (selected?.id === item.id ? 'selected' : '')} onClick={() => getTerminalCommand(item.id).then(setSelected).catch(reason => setError(reason instanceof Error ? reason.message : 'Could not load command.'))}>
                    <span className="terminal-history-command">{item.display_command}</span><span className={'terminal-status status-' + item.status}>{statusLabel(item.status)}</span><time>{new Date(item.created_at).toLocaleString()}</time>
                  </button>
                ))}
              </aside>
            </div>
          )}
        </>
      )}
    </section>
  )
}
