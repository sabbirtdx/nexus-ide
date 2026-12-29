import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  Loader2,
  Play,
  RefreshCw,
  ShieldCheck,
  Square,
  Terminal,
} from 'lucide-react'
import { api, createApproval, decideApproval, errorText, streamTerminalSession, withQuery } from '../../services/api'
import type { ApprovalRecord } from '../../services/api'
import { useProjects } from '../../hooks/useProjects'
import { ErrorNotice, JsonView, LoadingBlock, PageHeader, ProjectSelect, Section, StatusBadge } from '../../components/ui'
import { formatDate, shortId } from '../../lib/format'

type SandboxInfo = {
  tool: string
  available: boolean
  reason: string
  architecture: string
  network: string
  filesystem: string
  fallback_to_host: boolean
}

type ResourceControls = {
  cgroup_version: number | null
  available_controllers: string[]
  required_controllers: string[]
  missing_controllers: string[]
  cgroup_root_writable: boolean
  delegation_verified: boolean
  enforcement_ready: boolean
  status: string
}

type TerminalStatus = {
  resource_controls?: ResourceControls
  supported: boolean
  status: string
  approval_required: boolean
  fallback_to_host: boolean
  sandbox: SandboxInfo
  capabilities: { execute: boolean; streaming_output: boolean; interactive_shell: boolean; network_access: boolean }
  blocked_reason: string
  requirements: string[]
}

type TerminalRun = {
  id: string
  project_id: string
  command: string
  status: string
  approval_id: string | null
  sandbox: string
  exit_code: number | null
  stdout: string
  stderr: string
  timed_out: boolean
  duration_ms: number | null
  error: string
  created_at: string
  started_at: string | null
  finished_at: string | null
}

type PendingExecution = {
  approval: ApprovalRecord
  projectId: string
  command: string
  timeoutSeconds: number
}

type SessionSummary = {
  id: string
  project_id: string
  created_at: string
  closed: boolean
  exit_reason: string
  output: string
  cursor: number
  idle_timeout_seconds: number
  max_session_seconds: number
}

type PendingSession = {
  approval: ApprovalRecord
  projectId: string
}

export default function TerminalPage() {
  const { projects } = useProjects()
  const [status, setStatus] = useState<TerminalStatus | null>(null)
  const [runs, setRuns] = useState<TerminalRun[]>([])
  const [projectFilter, setProjectFilter] = useState('')
  const [loading, setLoading] = useState(true)
  const [probing, setProbing] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [projectId, setProjectId] = useState('')
  const [command, setCommand] = useState('')
  const [timeoutSeconds, setTimeoutSeconds] = useState('30')
  const [busy, setBusy] = useState('')
  const [pending, setPending] = useState<PendingExecution | null>(null)
  const [lastRun, setLastRun] = useState<TerminalRun | null>(null)
  const [expandedRun, setExpandedRun] = useState<string>('')
  const [session, setSession] = useState<SessionSummary | null>(null)
  const [sessionOutput, setSessionOutput] = useState('')
  const [sessionInput, setSessionInput] = useState('')
  const [sessionBusy, setSessionBusy] = useState('')
  const [pendingSession, setPendingSession] = useState<PendingSession | null>(null)
  const [openSessions, setOpenSessions] = useState<SessionSummary[]>([])
  const sessionAbortRef = useRef<AbortController | null>(null)

  async function loadStatus() {
    try {
      const data = await api.get<TerminalStatus>('/terminal/status')
      setStatus(data)
    } catch (reason) {
      setError(errorText(reason, 'Could not load terminal status.'))
    }
  }

  async function loadRuns() {
    try {
      const data = await api.get<TerminalRun[]>(
        withQuery('/terminal/runs', { project_id: projectFilter || undefined, limit: 50 }),
      )
      setRuns(data)
    } catch (reason) {
      setError(errorText(reason, 'Could not load terminal history.'))
    }
  }

  useEffect(() => {
    setLoading(true)
    Promise.all([loadStatus(), loadRuns()]).finally(() => setLoading(false))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectFilter])

  async function loadOpenSessions() {
    try {
      const data = await api.get<SessionSummary[]>('/terminal/sessions')
      setOpenSessions(data.filter(item => !item.closed))
    } catch {
      // The open-session list is informational; the banner already reports errors.
    }
  }

  useEffect(() => {
    void loadOpenSessions()
    return () => sessionAbortRef.current?.abort()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  function attachSessionStream(sessionId: string) {
    sessionAbortRef.current?.abort()
    const controller = new AbortController()
    sessionAbortRef.current = controller
    void streamTerminalSession(
      sessionId,
      event => {
        if (event.type === 'output' && event.text) {
          setSessionOutput(prev => (prev + event.text).slice(-200_000))
        } else if (event.type === 'closed') {
          setSession(prev => (prev ? { ...prev, closed: true, exit_reason: event.reason || prev.exit_reason } : prev))
          setOpenSessions(prev => prev.filter(item => item.id !== sessionId))
        }
      },
      controller.signal,
    ).catch(reason => {
      if (!controller.signal.aborted) setError(errorText(reason, 'The session stream failed.'))
    })
  }

  async function requestSessionApproval() {
    if (!status?.supported) {
      setError('Interactive sessions require the bubblewrap sandbox, which is unavailable on this host. No host shell fallback exists.')
      return
    }
    if (!projectId) return
    setSessionBusy('request')
    setError('')
    try {
      const approval = await createApproval(
        'terminal_interactive',
        projectId,
        { project_id: projectId },
        'Open an interactive sandboxed shell session.',
      )
      setPendingSession({ approval, projectId })
      setNotice(`Approval ${approval.id} created for kind terminal_interactive.`)
    } catch (reason) {
      setError(errorText(reason, 'Could not create the session approval.'))
    } finally {
      setSessionBusy('')
    }
  }

  async function startSession(pending: PendingSession, approveFirst: boolean) {
    setSessionBusy('start')
    setError('')
    try {
      if (approveFirst) {
        await decideApproval(pending.approval.id, true, 'Approved on Terminal page for an interactive sandboxed session.')
      }
      const created = await api.post<SessionSummary>('/terminal/sessions', {
        project_id: pending.projectId,
        approval_id: pending.approval.id,
      })
      setSession(created)
      setSessionOutput(created.output || '')
      setPendingSession(null)
      setOpenSessions(prev => [created, ...prev.filter(item => item.id !== created.id)])
      attachSessionStream(created.id)
      setNotice('Interactive session open. Output streams below; idle sessions close after 10 minutes.')
    } catch (reason) {
      setError(errorText(reason, 'Could not open the interactive session.'))
    } finally {
      setSessionBusy('')
    }
  }

  function attachExistingSession(item: SessionSummary) {
    setSession(item)
    setSessionOutput(item.output || '')
    attachSessionStream(item.id)
  }

  async function sendSessionInput() {
    if (!session || !sessionInput.trim()) return
    setSessionBusy('input')
    setError('')
    try {
      await api.post(`/terminal/sessions/${session.id}/input`, { data: sessionInput })
      setSessionInput('')
    } catch (reason) {
      setError(errorText(reason, 'Could not send input to the session.'))
    } finally {
      setSessionBusy('')
    }
  }

  async function closeActiveSession() {
    if (!session) return
    setSessionBusy('close')
    setError('')
    try {
      const updated = await api.delete<SessionSummary>(`/terminal/sessions/${session.id}`)
      setSession(updated)
      setOpenSessions(prev => prev.filter(item => item.id !== session.id))
      sessionAbortRef.current?.abort()
    } catch (reason) {
      setError(errorText(reason, 'Could not close the session.'))
    } finally {
      setSessionBusy('')
    }
  }

  async function probe() {
    setProbing(true)
    setError('')
    try {
      const data = await api.post<TerminalStatus>('/terminal/status/probe')
      setStatus(data)
      setNotice(
        data.supported
          ? 'Sandbox probe succeeded. Commands can run after explicit approval.'
          : 'Sandbox probe failed. Terminal execution stays blocked on this host.',
      )
    } catch (reason) {
      setError(errorText(reason, 'Sandbox probe failed.'))
    } finally {
      setProbing(false)
    }
  }

  async function requestApproval() {
    if (!status?.supported) {
      setError('Terminal execution is blocked on this host because the bubblewrap sandbox is unavailable. No host shell fallback exists.')
      return
    }
    if (!projectId || !command.trim()) return
    const timeout = Number(timeoutSeconds)
    if (!Number.isSafeInteger(timeout) || timeout < 1 || timeout > 300) {
      setError('Timeout must be a whole number between 1 and 300 seconds.')
      return
    }
    if (command.trim().length > 4000) {
      setError('Command must be 4000 characters or fewer.')
      return
    }
    setBusy('request')
    setError('')
    setNotice('')
    try {
      const approval = await createApproval(
        'terminal_command',
        projectId,
        { project_id: projectId, command: command.trim(), timeout_seconds: timeout },
        `Run a sandboxed terminal command in project ${projectId}.`,
      )
      setPending({ approval, projectId, command: command.trim(), timeoutSeconds: timeout })
      setNotice(`Approval ${approval.id} created for kind terminal_command.`)
    } catch (reason) {
      setError(errorText(reason, 'Could not create the terminal approval.'))
    } finally {
      setBusy('')
    }
  }

  async function execute(pendingAction: PendingExecution, approveFirst: boolean) {
    setBusy('execute')
    setError('')
    setLastRun(null)
    try {
      if (approveFirst) {
        await decideApproval(pendingAction.approval.id, true, 'Approved on Terminal page for one sandboxed command.')
      }
      const run = await api.post<TerminalRun>('/terminal/execute', {
        project_id: pendingAction.projectId,
        command: pendingAction.command,
        timeout_seconds: pendingAction.timeoutSeconds,
        approval_id: pendingAction.approval.id,
      })
      setLastRun(run)
      setPending(null)
      setExpandedRun(run.id)
      setNotice(
        run.status === 'completed'
          ? `Command finished with exit code ${run.exit_code ?? '?'} in ${run.duration_ms ?? '?'} ms. Approval consumed.`
          : `Command ${run.status}.${run.error ? ` ${run.error}` : ''}`,
      )
      await loadRuns()
    } catch (reason) {
      setError(errorText(reason, 'Terminal execution failed.'))
      await loadRuns()
    } finally {
      setBusy('')
    }
  }

  const projectNames = new Map(projects.map(project => [project.id, project.name]))
  const blocked = !status?.supported

  return (
    <section className="page-shell">
      <PageHeader
        icon={<Terminal size={21} />}
        title="Terminal"
        description="Terminal commands require bubblewrap isolation, a project-scoped filesystem, no network, a timeout, and a fresh single-use approval. If the sandbox is unavailable, commands are blocked — never run on the host."
        actions={
          <>
            <button className="ghost-button small-button" onClick={() => void loadRuns()} disabled={loading}>
              <RefreshCw size={13} /> Refresh runs
            </button>
            <button className="secondary-button small-button" onClick={() => void probe()} disabled={probing}>
              {probing ? <Loader2 size={13} className="spin" /> : <ShieldCheck size={13} />} Re-probe sandbox
            </button>
          </>
        }
      />

      {error && <ErrorNotice message={error} />}
      {notice && (
        <div className="notice notice-ok" role="status">
          <CheckCircle2 size={15} /> <span>{notice}</span>
        </div>
      )}

      {loading && !status ? (
        <LoadingBlock label="Checking sandbox capability…" />
      ) : (
        <>
          {status && (
            <section className={`panel sandbox-banner ${status.supported ? 'sandbox-ok' : 'sandbox-blocked'}`}>
              <div className="sandbox-head">
                <div>
                  <span className="section-kicker">SANDBOX STATUS</span>
                  <h2>{status.supported ? 'Sandbox available' : 'Blocked on this host'}</h2>
                  <p>
                    {status.supported
                      ? `${status.sandbox.tool} probe succeeded on ${status.sandbox.architecture}. Commands run with unshared namespaces, no network, and write access scoped to the project workspace.`
                      : status.blocked_reason || status.sandbox.reason}
                  </p>
                </div>
                <span className={`badge badge-${status.supported ? 'verified' : 'blocked'}`}>{status.supported ? 'AVAILABLE' : 'BLOCKED'}</span>
              </div>
              <div className="chip-wrap">
                <span className="chip">execute: {status.capabilities.execute ? 'available' : 'blocked'}</span>
                <span className="chip">streaming output: {status.capabilities.streaming_output ? 'available (sessions)' : 'blocked (no sandbox)'}</span>
                <span className="chip">interactive shell: {status.capabilities.interactive_shell ? 'available' : 'blocked (no sandbox)'}</span>
                <span className="chip">network access: {status.capabilities.network_access ? 'allowed' : 'denied'}</span>
                <span className="chip">host fallback: {status.fallback_to_host ? 'enabled' : 'never'}</span>
                {status.resource_controls && (
                  <span className="chip">
                    preview quotas: {status.resource_controls.enforcement_ready ? 'enforced' : 'not verified'}
                  </span>
                )}
                <span className="chip">sandbox: {status.sandbox.tool} ({status.sandbox.architecture})</span>
              </div>
              {status.resource_controls && (
                <div className="notice notice-warn" role="status">
                  <AlertTriangle size={15} />
                  <span>
                    Preview resource isolation: {status.resource_controls.status}. Required controllers:
                    {status.resource_controls.required_controllers.join(', ')}.
                    {status.resource_controls.missing_controllers.length
                      ? ` Missing: ${status.resource_controls.missing_controllers.join(', ')}.`
                      : ' Controller files are present, but delegated cgroup creation and limit enforcement are not verified.'}
                    Dynamic Preview remains disabled until CPU, memory, and PID limits are actively enforced.
                  </span>
                </div>
              )}
              {!status.supported && (
                <div className="notice notice-warn">
                  <AlertTriangle size={15} />
                  <span>
                    Requirements to enable terminal execution: {status.requirements.join(' and ')}. The runtime deliberately refuses to fall back to a
                    host shell. Install bubblewrap and enable user namespaces at the OS level, then re-probe.
                  </span>
                </div>
              )}
            </section>
          )}

          <Section
            title="Request a sandboxed command"
            description="Execution is a two-step approval: create an approval bound to the exact command, project, and timeout, approve it, then execute with the approval id. The approval is consumed once."
          >
            <div className="form-grid two-col">
              <ProjectSelect projects={projects} value={projectId} onChange={setProjectId} label="Project workspace" />
              <label className="form-field">
                <span>Timeout (seconds, 1–300)</span>
                <input
                  className="input"
                  type="number"
                  min={1}
                  max={300}
                  step={1}
                  value={timeoutSeconds}
                  onChange={event => setTimeoutSeconds(event.target.value)}
                  disabled={blocked}
                />
              </label>
              <label className="form-field span-2">
                <span>Command (run by the sandbox shell with project as working directory)</span>
                <textarea
                  className="textarea mono"
                  rows={3}
                  value={command}
                  onChange={event => setCommand(event.target.value)}
                  placeholder="python3 -c 'print(1 + 1)'"
                  maxLength={4000}
                  disabled={blocked}
                  spellCheck={false}
                />
              </label>
              <div className="form-actions span-2">
                <button
                  className="primary-button"
                  onClick={() => void requestApproval()}
                  disabled={blocked || Boolean(busy) || !projectId || !command.trim()}
                >
                  {busy === 'request' ? <Loader2 size={14} className="spin" /> : <ShieldCheck size={14} />} Create command approval
                </button>
                {blocked && <span className="field-hint">Disabled: the terminal sandbox is not available on this host.</span>}
              </div>
            </div>

            {pending && (
              <div className="approval-inline">
                <div>
                  <strong>Pending approval {pending.approval.id} · terminal_command</strong>
                  <p>
                    Subject <span className="mono">{pending.approval.subject_id}</span> · payload{' '}
                    <span className="mono">{JSON.stringify(pending.approval.payload)}</span>
                  </p>
                  <p className="field-hint">
                    Approve here to run immediately, or approve it in Security Center and return with “I approved it in Security Center”. Creation and
                    execution both fail cleanly if the sandbox becomes unavailable.
                  </p>
                </div>
                <div className="row-actions">
                  <button className="primary-button small-button" onClick={() => void execute(pending, true)} disabled={Boolean(busy) || blocked}>
                    {busy === 'execute' ? <Loader2 size={13} className="spin" /> : <Play size={13} />} Approve &amp; run
                  </button>
                  <button className="ghost-button small-button" onClick={() => void execute(pending, false)} disabled={Boolean(busy) || blocked}>
                    I approved it in Security Center
                  </button>
                </div>
              </div>
            )}

            {lastRun && (
              <div className="result-block">
                <div className="result-title">
                  <strong>Last execution</strong>
                  <StatusBadge status={lastRun.status} />
                </div>
                <p className="field-hint">
                  Exit code {lastRun.exit_code ?? '—'} · {lastRun.duration_ms ?? '—'} ms · timed out: {lastRun.timed_out ? 'yes' : 'no'} · sandbox{' '}
                  {lastRun.sandbox}
                </p>
                {lastRun.error && <div className="notice notice-error">{lastRun.error}</div>}
                <div className="output-grid">
                  <div>
                    <h4>stdout</h4>
                    <pre className="code-block">{lastRun.stdout || '(empty)'}</pre>
                  </div>
                  <div>
                    <h4>stderr</h4>
                    <pre className="code-block">{lastRun.stderr || '(empty)'}</pre>
                  </div>
                </div>
                <JsonView value={lastRun} maxHeight={220} />
              </div>
            )}
          </Section>

          <Section
            title="Interactive session"
            description="Approval-gated PTY shell inside the bubblewrap sandbox with SSE-streamed output. Input is capped at 4000 characters, output at 200 KB, idle sessions close after 10 minutes, and the sandbox is required — there is never a host shell."
          >
            {!session ? (
              <div className="form-grid">
                <ProjectSelect projects={projects} value={projectId} onChange={setProjectId} label="Project workspace" />
                <div className="form-actions span-2">
                  <button
                    className="primary-button"
                    onClick={() => void requestSessionApproval()}
                    disabled={blocked || Boolean(sessionBusy) || !projectId}
                  >
                    {sessionBusy === 'request' ? <Loader2 size={14} className="spin" /> : <ShieldCheck size={14} />} Create session approval
                  </button>
                  {blocked && <span className="field-hint">Disabled: the terminal sandbox is not available on this host.</span>}
                </div>

                {pendingSession && (
                  <div className="approval-inline span-2">
                    <div>
                      <strong>Pending approval {pendingSession.approval.id} · terminal_interactive</strong>
                      <p>
                        Subject <span className="mono">{pendingSession.approval.subject_id}</span> · payload{' '}
                        <span className="mono">{JSON.stringify(pendingSession.approval.payload)}</span>
                      </p>
                      <p className="field-hint">The approval is single-use and consumed when the session opens.</p>
                    </div>
                    <div className="row-actions">
                      <button
                        className="primary-button small-button"
                        onClick={() => void startSession(pendingSession, true)}
                        disabled={Boolean(sessionBusy)}
                      >
                        {sessionBusy === 'start' ? <Loader2 size={13} className="spin" /> : <Play size={13} />} Approve &amp; open
                      </button>
                      <button
                        className="ghost-button small-button"
                        onClick={() => void startSession(pendingSession, false)}
                        disabled={Boolean(sessionBusy)}
                      >
                        I approved it in Security Center
                      </button>
                    </div>
                  </div>
                )}

                {openSessions.length > 0 && (
                  <div className="span-2">
                    <p className="field-hint">Open sessions on the runtime (they keep running while you navigate):</p>
                    <div className="list-stack">
                      {openSessions.map(item => (
                        <article className="list-row" key={item.id}>
                          <div className="list-row-main">
                            <div className="list-row-title">
                              <strong>{shortId(item.id)}</strong> <span className="field-hint">project {shortId(item.project_id)}</span>
                            </div>
                            <span className="field-hint">opened {formatDate(item.created_at)}</span>
                          </div>
                          <button className="secondary-button small-button" onClick={() => attachExistingSession(item)}>
                            Reattach
                          </button>
                        </article>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            ) : (
              <div className="session-panel">
                <div className="result-title">
                  <strong>Session {shortId(session.id)}</strong>
                  <StatusBadge status={session.closed ? 'closed' : 'open'} />
                  <span className="field-hint">project {shortId(session.project_id)}</span>
                  <button
                    className="ghost-button small-button"
                    onClick={() => void closeActiveSession()}
                    disabled={session.closed || Boolean(sessionBusy)}
                  >
                    <Square size={13} /> Close session
                  </button>
                </div>
                <pre className="code-block" aria-label="Session output" style={{ maxHeight: 320 }}>
                  {sessionOutput || '(waiting for output…)'}
                </pre>
                {session.closed && (
                  <div className="notice notice-warn">
                    <AlertTriangle size={15} />
                    <span>Session closed ({session.exit_reason}). Open a new session to continue.</span>
                  </div>
                )}
                <div className="form-actions">
                  <input
                    className="input mono"
                    value={sessionInput}
                    onChange={event => setSessionInput(event.target.value)}
                    onKeyDown={event => {
                      if (event.key === 'Enter') {
                        event.preventDefault()
                        void sendSessionInput()
                      }
                    }}
                    placeholder="type a command, press Send"
                    aria-label="Session input"
                    disabled={session.closed || Boolean(sessionBusy)}
                    spellCheck={false}
                  />
                  <button
                    className="primary-button"
                    onClick={() => void sendSessionInput()}
                    disabled={session.closed || Boolean(sessionBusy) || !sessionInput.trim()}
                  >
                    {sessionBusy === 'input' ? <Loader2 size={14} className="spin" /> : <Play size={14} />} Send
                  </button>
                </div>
                <p className="field-hint">
                  Streams over SSE · idle timeout {session.idle_timeout_seconds}s · max duration {session.max_session_seconds}s · output capped at 200 KB.
                </p>
              </div>
            )}
          </Section>

          <Section
            title="Terminal history"
            description="Persisted sandboxed executions with captured output, exit codes, and the approval that authorized each run."
            actions={
              <ProjectSelect projects={projects} value={projectFilter} onChange={setProjectFilter} allowAll label="" />
            }
          >
            {runs.length === 0 ? (
              <p className="field-hint">No terminal runs recorded{runs.length === 0 && projectFilter ? ' for this project' : ''}.</p>
            ) : (
              <div className="list-stack">
                {runs.map(run => {
                  const open = expandedRun === run.id
                  return (
                    <article className="list-row terminal-run" key={run.id}>
                      <div className="list-row-main">
                        <div className="list-row-title">
                          <StatusBadge status={run.status} />
                          <code className="command-preview">{run.command}</code>
                        </div>
                        <p className="list-row-sub">
                          {projectNames.get(run.project_id) ?? shortId(run.project_id)} · {formatDate(run.created_at)} · exit {run.exit_code ?? '—'} ·{' '}
                          {run.duration_ms ?? '—'} ms{run.timed_out ? ' · timed out' : ''}
                        </p>
                        {run.error && <p className="list-row-snippet error-text">{run.error}</p>}
                      </div>
                      <button className="ghost-button small-button" onClick={() => setExpandedRun(open ? '' : run.id)}>
                        {open ? <ChevronUp size={13} /> : <ChevronDown size={13} />} {open ? 'Hide' : 'Inspect'}
                      </button>
                      {open && (
                        <div className="terminal-run-detail">
                          <div className="chip-wrap">
                            <span className="chip">run {shortId(run.id)}</span>
                            <span className="chip">sandbox {run.sandbox}</span>
                            {run.approval_id && (
                              <Link className="chip" to="/security">
                                approval {shortId(run.approval_id)}
                              </Link>
                            )}
                            {run.started_at && <span className="chip">started {formatDate(run.started_at)}</span>}
                            {run.finished_at && <span className="chip">finished {formatDate(run.finished_at)}</span>}
                          </div>
                          <div className="output-grid">
                            <div>
                              <h4>stdout</h4>
                              <pre className="code-block">{run.stdout || '(empty)'}</pre>
                            </div>
                            <div>
                              <h4>stderr</h4>
                              <pre className="code-block">{run.stderr || '(empty)'}</pre>
                            </div>
                          </div>
                        </div>
                      )}
                    </article>
                  )
                })}
              </div>
            )}
            <p className="field-hint">
              <Clock size={12} /> One-shot commands return their full output at completion; interactive sessions stream over SSE while the sandbox is available.
            </p>
          </Section>
        </>
      )}
    </section>
  )
}
