import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  AlertTriangle,
  CheckCircle2,
  FileCode2,
  Loader2,
  Play,
  RefreshCw,
  ShieldCheck,
  Square,
} from 'lucide-react'
import {
  api,
  createApproval,
  decideApproval,
  errorText,
  streamOpenCodeSession,
  withQuery,
} from '../../services/api'
import type { ApprovalRecord } from '../../services/api'
import type { ProjectRecord } from '../../services/projects'
import { ErrorNotice, LoadingBlock, ProjectSelect, Section, StatusBadge } from '../../components/ui'
import { formatDate, shortId } from '../../lib/format'

type OpenCodeStatus = {
  available: boolean
  supported: boolean
  executable: string | null
  version: string | null
  reason: string
  status: string
  protocol_version: number
  approval_required: boolean
  approval_kind: string
  active_sessions: number
  max_active_sessions: number
  max_prompt_chars: number
  timeout_seconds: { default: number; min: number; max: number }
  capabilities: Record<string, boolean>
  policy: Record<string, string>
  limitations: string[]
}

type OpenCodeDiagnostic = {
  ok: boolean
  available?: boolean
  executable?: string
  version?: string | null
  checked_at?: string
  protocol_ok?: boolean
  protocol_version?: number | null
  agent_name?: string
  agent_version?: string
  auth_status?: string
  auth_required?: boolean
  auth_methods?: Array<{ id: string; name?: string; description?: string }>
  session_created?: boolean
  model?: string | null
  error?: string
  reason?: string
  summary?: string
}

type OpenCodeRequirement = {
  kind: string
  subject_id: string
  payload: Record<string, unknown>
  reason: string
  project_id: string
  project_name: string
  disclosures: string[]
}

type OpenCodeEvent = {
  id: number
  type: string
  created_at: string
  [key: string]: unknown
}

type OpenCodeProposal = {
  id: string
  title: string
  change_count: number
  paths: string[]
}

type OpenCodePathIssue = {
  path: string
  reason: string
}

type OpenCodeToolCall = {
  toolCallId: string
  title: string
  kind: string
  status: string
  paths?: string[]
}

type OpenCodeSession = {
  id: string
  agent_run_id: string
  project_id: string
  approval_id: string
  status: string
  active: boolean
  model: string
  provider_id: string
  answer: string
  stop_reason: string
  notice: string
  error: string
  cancel_reason: string
  proposals: OpenCodeProposal[]
  conflicts: OpenCodePathIssue[]
  skipped: OpenCodePathIssue[]
  tool_calls: OpenCodeToolCall[]
  protocol_version: number | null
  agent_name: string
  agent_version: string
  timeout_seconds: number
  usage: Record<string, number>
  isolated_workspace_copy: boolean
  last_event_id: number
  events: OpenCodeEvent[]
  events_truncated: boolean
  created_at: string
  started_at: string
  finished_at: string | null
  finalized: boolean
}

type PendingOpenCodeSession = {
  approval: ApprovalRecord
  requirement: OpenCodeRequirement
  projectId: string
  prompt: string
  timeoutSeconds: number
}

function textValue(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function numberValue(value: unknown): number | undefined {
  return typeof value === 'number' && Number.isFinite(value) ? value : undefined
}

function stringList(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : []
}

function eventSummary(event: OpenCodeEvent): string {
  const paths = stringList(event.paths)
  switch (event.type) {
    case 'message':
      return textValue(event.text) || 'Message chunk'
    case 'thought':
      return textValue(event.text) || 'Thought chunk'
    case 'status':
      return [textValue(event.status), textValue(event.message)].filter(Boolean).join(' — ') || 'Status update'
    case 'session_ready':
      return `Session ready · ${textValue(event.model) || 'configured model'}${event.protocol_version ? ` · protocol ${String(event.protocol_version)}` : ''}`
    case 'tool_call':
      return (
        [textValue(event.kind), textValue(event.title) || textValue(event.toolCallId), textValue(event.status)]
          .filter(Boolean)
          .join(' · ') + (paths.length ? ` · ${paths.join(', ')}` : '')
      )
    case 'permission':
      return (
        `${textValue(event.decision) || 'decision'} · ${textValue(event.kind) || 'permission'}` +
        (paths.length ? ` · ${paths.join(', ')}` : '') +
        (textValue(event.reason) ? ` — ${textValue(event.reason)}` : '')
      )
    case 'plan':
      return `Plan update${numberValue(event.entry_count) !== undefined ? ` · ${numberValue(event.entry_count)} entries` : ''}`
    case 'session_info':
      return `Session title · ${textValue(event.title) || 'updated'}`
    case 'finished':
      return (
        `Finished: ${textValue(event.status) || 'done'}` +
        (textValue(event.error) ? ` — ${textValue(event.error)}` : '') +
        (textValue(event.notice) ? ` — ${textValue(event.notice)}` : '') +
        (textValue(event.cancel_reason) ? ` — ${textValue(event.cancel_reason)}` : '')
      )
    default:
      return event.type
  }
}

function upsertSession(items: OpenCodeSession[], next: OpenCodeSession): OpenCodeSession[] {
  if (items.some(item => item.id === next.id)) {
    return items.map(item => (item.id === next.id ? { ...item, ...next } : item))
  }
  return [next, ...items]
}

export default function OpenCodePanel({
  projects,
  onSessionFinished,
}: {
  projects: ProjectRecord[]
  onSessionFinished?: () => void
}) {
  const [status, setStatus] = useState<OpenCodeStatus | null>(null)
  const [sessions, setSessions] = useState<OpenCodeSession[]>([])
  const [diagnostic, setDiagnostic] = useState<OpenCodeDiagnostic | null>(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [projectId, setProjectId] = useState('')
  const [prompt, setPrompt] = useState('')
  const [timeoutSeconds, setTimeoutSeconds] = useState('300')
  const [pending, setPending] = useState<PendingOpenCodeSession | null>(null)
  const [session, setSession] = useState<OpenCodeSession | null>(null)
  const [events, setEvents] = useState<OpenCodeEvent[]>([])
  const streamAbortRef = useRef<AbortController | null>(null)
  const onSessionFinishedRef = useRef(onSessionFinished)

  useEffect(() => {
    onSessionFinishedRef.current = onSessionFinished
  }, [onSessionFinished])

  async function refresh(manual = false) {
    if (manual) setBusy('refresh')
    try {
      const [nextStatus, nextSessions] = await Promise.all([
        api.get<OpenCodeStatus>('/opencode/status'),
        api.get<OpenCodeSession[]>('/opencode/sessions'),
      ])
      setStatus(nextStatus)
      setSessions(nextSessions)
    } catch (reason) {
      setError(errorText(reason, 'Could not load OpenCode status and sessions.'))
    } finally {
      setLoading(false)
      if (manual) setBusy('')
    }
  }

  useEffect(() => {
    void refresh()
    return () => streamAbortRef.current?.abort()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  function attachSessionStream(sessionId: string, afterId: number) {
    streamAbortRef.current?.abort()
    const controller = new AbortController()
    streamAbortRef.current = controller
    void streamOpenCodeSession(
      sessionId,
      afterId,
      event => {
        if (event.type === 'event' && event.event) {
          const item = event.event as OpenCodeEvent
          setEvents(previous => {
            if (previous.some(existing => existing.id === item.id)) return previous
            return [...previous, item].slice(-500)
          })
          setSession(previous => {
            if (!previous || previous.id !== sessionId) return previous
            const updated: OpenCodeSession = {
              ...previous,
              last_event_id: Math.max(previous.last_event_id, item.id),
            }
            if (item.type === 'message' && typeof item.text === 'string') {
              updated.answer = (previous.answer || '') + item.text
            }
            if (item.type === 'finished') {
              if (typeof item.status === 'string') updated.status = item.status
              updated.active = false
              if (typeof item.error === 'string') updated.error = item.error
              if (typeof item.notice === 'string') updated.notice = item.notice
              if (typeof item.cancel_reason === 'string') updated.cancel_reason = item.cancel_reason
            }
            return updated
          })
          return
        }
        if (event.type === 'complete' && event.session) {
          const completed = event.session as unknown as OpenCodeSession
          setSession(previous =>
            previous && previous.id === completed.id ? { ...previous, ...completed } : completed,
          )
          setSessions(previous => upsertSession(previous, completed))
          void refresh()
          onSessionFinishedRef.current?.()
        }
      },
      controller.signal,
    ).catch(reason => {
      if (!controller.signal.aborted) {
        setError(errorText(reason, 'The OpenCode session stream failed.'))
        void refresh()
      }
    })
  }

  async function diagnose() {
    setBusy('diagnose')
    setError('')
    setNotice('')
    try {
      const result = await api.post<OpenCodeDiagnostic>('/opencode/diagnose')
      setDiagnostic(result)
      if (result.ok) {
        setNotice('OpenCode diagnostics passed: protocol initialized and an empty session was accepted. No model call was made.')
      }
    } catch (reason) {
      setError(errorText(reason, 'OpenCode diagnostics failed.'))
    } finally {
      setBusy('')
    }
  }

  async function requestApproval() {
    if (!status?.available) {
      setError('OpenCode is not available on this runtime. Install the OpenCode CLI or set NEXUS_OPENCODE_BIN and refresh.')
      return
    }
    if (!projectId) {
      setError('Select a project before requesting an OpenCode approval.')
      return
    }
    const cleanPrompt = prompt.trim()
    if (!cleanPrompt) {
      setError('Describe what OpenCode should do.')
      return
    }
    if (status && cleanPrompt.length > status.max_prompt_chars) {
      setError(`OpenCode prompts must be ${status.max_prompt_chars} characters or fewer.`)
      return
    }
    const timeout = Number(timeoutSeconds)
    const min = status.timeout_seconds.min
    const max = status.timeout_seconds.max
    if (!Number.isSafeInteger(timeout) || timeout < min || timeout > max) {
      setError(`Timeout must be a whole number between ${min} and ${max} seconds.`)
      return
    }
    setBusy('request')
    setError('')
    setNotice('')
    try {
      const requirement = await api.post<OpenCodeRequirement>('/opencode/sessions/approval-requirements', {
        project_id: projectId,
        prompt: cleanPrompt,
      })
      const approval = await createApproval(
        requirement.kind,
        requirement.subject_id,
        requirement.payload,
        requirement.reason,
      )
      setPending({ approval, requirement, projectId, prompt: cleanPrompt, timeoutSeconds: timeout })
      setNotice(`Approval ${approval.id} created for kind ${requirement.kind}.`)
    } catch (reason) {
      setError(errorText(reason, 'Could not create the OpenCode approval.'))
    } finally {
      setBusy('')
    }
  }

  async function startSession(pendingAction: PendingOpenCodeSession, approveFirst: boolean) {
    setBusy('start')
    setError('')
    setNotice('')
    try {
      if (approveFirst) {
        await decideApproval(
          pendingAction.approval.id,
          true,
          'Approved on AI Agents page for one OpenCode ACP session.',
        )
      }
      const created = await api.post<OpenCodeSession>('/opencode/sessions', {
        project_id: pendingAction.projectId,
        prompt: pendingAction.prompt,
        approval_id: pendingAction.approval.id,
        timeout_seconds: pendingAction.timeoutSeconds,
      })
      setSession(created)
      setEvents(created.events || [])
      setPending(null)
      setSessions(previous => upsertSession(previous, created))
      setNotice('OpenCode session started in an isolated workspace copy. The approval was consumed; edits become proposals below.')
      attachSessionStream(created.id, created.last_event_id)
      void refresh()
    } catch (reason) {
      setError(errorText(reason, 'Could not start the OpenCode session.'))
      void refresh()
    } finally {
      setBusy('')
    }
  }

  async function openSession(sessionId: string) {
    setBusy('open')
    setError('')
    try {
      const detail = await api.get<OpenCodeSession>(`/opencode/sessions/${encodeURIComponent(sessionId)}`)
      streamAbortRef.current?.abort()
      setSession(detail)
      setEvents(detail.events || [])
      if (detail.active) attachSessionStream(detail.id, detail.last_event_id)
    } catch (reason) {
      setError(errorText(reason, 'Could not load the OpenCode session.'))
    } finally {
      setBusy('')
    }
  }

  async function cancelSession() {
    if (!session) return
    setBusy('cancel')
    setError('')
    setNotice('')
    try {
      const updated = await api.post<OpenCodeSession>(
        `/opencode/sessions/${encodeURIComponent(session.id)}/cancel`,
      )
      streamAbortRef.current?.abort()
      setSession(previous => (previous && previous.id === updated.id ? { ...previous, ...updated } : updated))
      setSessions(previous => upsertSession(previous, updated))
      setNotice('OpenCode session cancelled. No further edits are proposed and the consumed approval cannot be reused.')
      void refresh()
    } catch (reason) {
      setError(errorText(reason, 'Could not cancel the OpenCode session.'))
    } finally {
      setBusy('')
    }
  }

  const projectNames = new Map(projects.map(project => [project.id, project.name]))
  const blocked = !status?.available
  const atCapacity = Boolean(status && status.active_sessions >= status.max_active_sessions)
  const minTimeout = status?.timeout_seconds.min ?? 1
  const maxTimeout = status?.timeout_seconds.max ?? 900
  const visibleEvents = events.slice(-20)

  return (
    <Section
      title="OpenCode local coding agent"
      description="Run the host OpenCode CLI through the official ACP protocol inside a disposable isolated workspace copy. Every session consumes a fresh paid_usage approval and returns reviewable proposals instead of writing project files directly."
      actions={
        <div className="row-actions">
          <button
            className="ghost-button small-button"
            onClick={() => void refresh(true)}
            disabled={Boolean(busy) || loading}
          >
            {busy === 'refresh' ? <Loader2 size={13} className="spin" /> : <RefreshCw size={13} />} Refresh
          </button>
          <button
            className="secondary-button small-button"
            onClick={() => void diagnose()}
            disabled={Boolean(busy) || loading}
          >
            {busy === 'diagnose' ? <Loader2 size={13} className="spin" /> : <ShieldCheck size={13} />} Diagnose
          </button>
        </div>
      }
    >
      {error && <ErrorNotice message={error} onRetry={() => void refresh(true)} />}
      {notice && (
        <div className="notice notice-ok" role="status">
          <CheckCircle2 size={15} /> <span>{notice}</span>
        </div>
      )}

      {loading && !status ? (
        <LoadingBlock label="Checking OpenCode ACP status…" />
      ) : status ? (
        <>
          <div className={`result-block ${blocked ? 'sandbox-blocked' : ''}`}>
            <div className="result-title">
              <strong>
                OpenCode {status.version ? `v${status.version}` : 'CLI'}
                {status.status === 'warning' ? ' · version probe warning' : ''}
              </strong>
              <StatusBadge status={status.status} />
            </div>
            <p className="field-hint">
              {status.available
                ? `${status.executable || 'opencode'}${status.reason ? ` · ${status.reason}` : ' · executable found'}`
                : status.reason || 'The OpenCode executable could not be found. Install it or set NEXUS_OPENCODE_BIN.'}
            </p>
            <div className="chip-wrap">
              <span className="chip">ACP protocol v{status.protocol_version}</span>
              <span className="chip">
                active sessions: {status.active_sessions}/{status.max_active_sessions}
              </span>
              <span className="chip">approval: {status.approval_kind}</span>
              <span className="chip">prompt limit: {status.max_prompt_chars.toLocaleString()} chars</span>
              <span className="chip">
                timeout: {status.timeout_seconds.min}–{status.timeout_seconds.max}s
              </span>
              <span className="chip">isolated workspace copy</span>
              <span className="chip">shell/network tools: denied</span>
            </div>
            {atCapacity && (
              <div className="notice notice-warn">
                <AlertTriangle size={15} />
                <span>OpenCode is at its active-session limit. Wait for one to finish or cancel it before starting another.</span>
              </div>
            )}
            <details className="details-block">
              <summary>Policy and limitations</summary>
              <ul className="reason-list">
                {status.limitations.map(item => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
              <div className="chip-wrap">
                {Object.entries(status.policy).map(([key, value]) => (
                  <span className="chip" key={key}>
                    {key}: {value}
                  </span>
                ))}
              </div>
            </details>
          </div>

          {diagnostic && (
            <div className="result-block">
              <div className="result-title">
                <strong>ACP diagnostics</strong>
                <StatusBadge status={diagnostic.ok ? 'ready' : diagnostic.auth_required ? 'auth_required' : 'failed'} />
              </div>
              {diagnostic.error || diagnostic.reason ? (
                <div className={`notice ${diagnostic.ok ? 'notice-warn' : 'notice-error'}`}>
                  <AlertTriangle size={15} />
                  <span>{diagnostic.error || diagnostic.reason}</span>
                </div>
              ) : null}
              {diagnostic.summary && <p className="field-hint">{diagnostic.summary}</p>}
              <div className="chip-wrap">
                {diagnostic.version && <span className="chip">version: {diagnostic.version}</span>}
                {diagnostic.protocol_version != null && <span className="chip">protocol: {diagnostic.protocol_version}</span>}
                {diagnostic.auth_status && <span className="chip">auth: {diagnostic.auth_status}</span>}
                {diagnostic.model && <span className="chip">model: {diagnostic.model}</span>}
                {diagnostic.agent_name && (
                  <span className="chip">
                    agent: {diagnostic.agent_name}{diagnostic.agent_version ? ` ${diagnostic.agent_version}` : ''}
                  </span>
                )}
                {diagnostic.session_created != null && (
                  <span className="chip">empty session accepted: {diagnostic.session_created ? 'yes' : 'no'}</span>
                )}
              </div>
              {diagnostic.auth_required && (
                <div className="notice notice-warn">
                  <AlertTriangle size={15} />
                  <span>
                    OpenCode authentication is required. Run <span className="mono">opencode auth login</span> manually in a terminal, then diagnose again.
                  </span>
                </div>
              )}
              {diagnostic.auth_methods && diagnostic.auth_methods.length > 0 && (
                <p className="field-hint">
                  Auth methods: {diagnostic.auth_methods.map(method => method.name || method.id).join(', ')}
                </p>
              )}
            </div>
          )}

          <div className="form-grid two-col">
            <ProjectSelect projects={projects} value={projectId} onChange={setProjectId} label="Project workspace" />
            <label className="form-field">
              <span>
                Timeout (seconds, {minTimeout}–{maxTimeout})
              </span>
              <input
                className="input"
                type="number"
                min={minTimeout}
                max={maxTimeout}
                step={1}
                value={timeoutSeconds}
                onChange={event => setTimeoutSeconds(event.target.value)}
                disabled={blocked}
              />
            </label>
            <label className="form-field span-2">
              <span>Task prompt (sent to your configured OpenCode model)</span>
              <textarea
                className="textarea"
                rows={4}
                value={prompt}
                onChange={event => setPrompt(event.target.value)}
                placeholder="Inspect the project and propose a small, well-scoped change."
                maxLength={status.max_prompt_chars}
                disabled={blocked}
              />
            </label>
            <div className="form-actions span-2">
              <button
                className="primary-button"
                onClick={() => void requestApproval()}
                disabled={blocked || Boolean(busy) || Boolean(pending) || !projectId || !prompt.trim()}
              >
                {busy === 'request' ? <Loader2 size={14} className="spin" /> : <ShieldCheck size={14} />} Request paid_usage approval
              </button>
              {blocked && <span className="field-hint">Disabled: OpenCode is unavailable on this runtime.</span>}
              {atCapacity && <span className="field-hint">Active-session limit reached; starting will fail until a session finishes.</span>}
            </div>
          </div>

          {pending && (
            <div className="approval-inline">
              <div>
                <strong>
                  Pending approval {pending.approval.id} · {pending.requirement.kind}
                </strong>
                <p>
                  Project <span className="mono">{pending.requirement.project_name}</span> · subject{' '}
                  <span className="mono">{pending.approval.subject_id}</span> · timeout {pending.timeoutSeconds}s
                </p>
                <p>{pending.requirement.reason}</p>
                <ul className="reason-list">
                  {pending.requirement.disclosures.map(disclosure => (
                    <li key={disclosure}>{disclosure}</li>
                  ))}
                </ul>
                <p className="field-hint">
                  Payload <span className="mono">{JSON.stringify(pending.approval.payload)}</span>. Approve here to start
                  immediately, or approve it in Security Center and return with “I approved it in Security Center”. The
                  approval is single-use and bound to this exact project and prompt.
                </p>
              </div>
              <div className="approval-actions">
                <button
                  className="primary-button small-button"
                  onClick={() => void startSession(pending, true)}
                  disabled={Boolean(busy) || blocked}
                >
                  {busy === 'start' ? <Loader2 size={13} className="spin" /> : <Play size={13} />} Approve &amp; start session
                </button>
                <button
                  className="ghost-button small-button"
                  onClick={() => void startSession(pending, false)}
                  disabled={Boolean(busy) || blocked}
                >
                  I approved it in Security Center
                </button>
                <button
                  className="ghost-button small-button"
                  onClick={() => {
                    setPending(null)
                    setNotice('Pending approval discarded. The unused approval remains in Security Center until it expires or is rejected.')
                  }}
                  disabled={Boolean(busy)}
                >
                  Discard approval
                </button>
              </div>
            </div>
          )}

          {session && (
            <div className="result-block">
              <div className="result-title">
                <strong>
                  Session {shortId(session.id)} · {session.agent_name || 'OpenCode'}
                </strong>
                <StatusBadge status={session.status} />
                {session.active && (
                  <button
                    className="ghost-button small-button"
                    onClick={() => void cancelSession()}
                    disabled={Boolean(busy)}
                  >
                    {busy === 'cancel' ? <Loader2 size={13} className="spin" /> : <Square size={13} />} Cancel session
                  </button>
                )}
              </div>
              <div className="chip-wrap">
                <span className="chip">
                  project: {projectNames.get(session.project_id) ?? shortId(session.project_id)}
                </span>
                <span className="chip">approval: {shortId(session.approval_id)}</span>
                <span className="chip">model: {session.model}</span>
                {session.protocol_version != null && <span className="chip">ACP v{session.protocol_version}</span>}
                <span className="chip">timeout: {session.timeout_seconds}s</span>
                <span className="chip">
                  {session.isolated_workspace_copy ? 'isolated copy only' : 'isolation untracked'}
                </span>
                {session.finalized && <span className="chip">approval consumed</span>}
              </div>
              {session.error && (
                <div className="notice notice-error">
                  <AlertTriangle size={15} />
                  <span>{session.error}</span>
                </div>
              )}
              {session.notice && (
                <div className="notice notice-warn">
                  <AlertTriangle size={15} />
                  <span>{session.notice}</span>
                </div>
              )}
              {session.cancel_reason && !session.error && (
                <div className="notice notice-warn">
                  <AlertTriangle size={15} />
                  <span>{session.cancel_reason}</span>
                </div>
              )}
              <div className="result-title">
                <strong>OpenCode response</strong>
                {session.stop_reason && <span className="field-hint">stop reason: {session.stop_reason}</span>}
              </div>
              <pre className="code-block" aria-label="OpenCode answer" style={{ maxHeight: 320 }}>
                {session.answer || (session.active ? '(waiting for response…)' : '(no answer text)')}
              </pre>

              {session.proposals.length > 0 && (
                <div className="result-block">
                  <div className="result-title">
                    <strong>Reviewable proposals ({session.proposals.length})</strong>
                  </div>
                  <div className="list-stack">
                    {session.proposals.map(proposal => (
                      <article className="list-row" key={proposal.id}>
                        <div className="list-row-main">
                          <div className="list-row-title">
                            <strong>{proposal.title}</strong>
                            <span className="badge badge-neutral">{proposal.change_count} file(s)</span>
                          </div>
                          <p className="list-row-sub mono">{proposal.paths.join(', ')}</p>
                        </div>
                        <Link
                          className="secondary-button small-button"
                          to={withQuery('/workspace', {
                            project: session.project_id,
                            tab: 'proposals',
                            proposal: proposal.id,
                          })}
                        >
                          <FileCode2 size={13} /> Review proposal
                        </Link>
                      </article>
                    ))}
                  </div>
                </div>
              )}

              {session.conflicts.length > 0 && (
                <div className="notice notice-warn">
                  <AlertTriangle size={15} />
                  <span>
                    Project files changed while OpenCode was running; conflicting changes were not proposed:{' '}
                    {session.conflicts.map(item => `${item.path} (${item.reason})`).join('; ')}
                  </span>
                </div>
              )}

              {session.skipped.length > 0 && (
                <details className="details-block">
                  <summary>Skipped paths ({session.skipped.length})</summary>
                  <ul className="reason-list">
                    {session.skipped.map(item => (
                      <li key={`${item.path}-${item.reason}`}>
                        <span className="mono">{item.path}</span> — {item.reason}
                      </li>
                    ))}
                  </ul>
                </details>
              )}

              {session.tool_calls.length > 0 && (
                <details className="details-block">
                  <summary>Tool activity ({session.tool_calls.length})</summary>
                  <div className="check-list compact">
                    {session.tool_calls.map(tool => (
                      <div className="check-row" key={tool.toolCallId}>
                        <div>
                          <strong>
                            {tool.kind || 'tool'} · {tool.title || tool.toolCallId}
                          </strong>
                          <p>
                            {tool.status || 'unknown status'}
                            {tool.paths && tool.paths.length > 0 ? ` · ${tool.paths.join(', ')}` : ''}
                          </p>
                        </div>
                      </div>
                    ))}
                  </div>
                </details>
              )}

              {events.length > 0 && (
                <details className="details-block">
                  <summary>
                    Timeline ({events.length} event{events.length === 1 ? '' : 's'}
                    {session.events_truncated ? ', older events dropped' : ''})
                  </summary>
                  {events.length > visibleEvents.length && (
                    <p className="field-hint">Showing the latest {visibleEvents.length} events.</p>
                  )}
                  <div className="check-list compact">
                    {visibleEvents.map(event => (
                      <div className="check-row" key={`${event.id}-${event.type}`}>
                        <div>
                          <strong>
                            #{event.id} · {event.type}
                          </strong>
                          <p>{eventSummary(event)}</p>
                        </div>
                      </div>
                    ))}
                  </div>
                </details>
              )}

              {Object.keys(session.usage).length > 0 && (
                <p className="field-hint">
                  Usage: {Object.entries(session.usage).map(([key, value]) => `${key}=${value}`).join(' · ')}
                </p>
              )}
            </div>
          )}

          <div className="result-block">
            <div className="result-title">
              <strong>Recent OpenCode sessions</strong>
              <span className="field-hint">{sessions.length} shown</span>
            </div>
            {sessions.length === 0 ? (
              <p className="field-hint">No OpenCode sessions recorded since this runtime started.</p>
            ) : (
              <div className="list-stack">
                {sessions.map(item => (
                  <article className="list-row" key={item.id}>
                    <div className="list-row-main">
                      <div className="list-row-title">
                        <strong>{shortId(item.id)}</strong>
                        <StatusBadge status={item.status} />
                        <span className="badge badge-neutral">{item.model}</span>
                        {item.proposals.length > 0 && (
                          <span className="badge badge-unverified">{item.proposals.length} proposal(s)</span>
                        )}
                      </div>
                      <p className="list-row-sub">
                        {projectNames.get(item.project_id) ?? shortId(item.project_id)} · {formatDate(item.created_at)}
                        {item.active ? ' · active' : ''}
                      </p>
                    </div>
                    <button
                      className="secondary-button small-button"
                      onClick={() => void openSession(item.id)}
                      disabled={Boolean(busy)}
                    >
                      {busy === 'open' ? <Loader2 size={13} className="spin" /> : null} Open
                    </button>
                  </article>
                ))}
              </div>
            )}
          </div>
        </>
      ) : null}
    </Section>
  )
}
