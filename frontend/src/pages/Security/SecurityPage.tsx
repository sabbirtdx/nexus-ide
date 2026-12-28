import { FormEvent, useCallback, useEffect, useState } from 'react'
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Download,
  FileClock,
  ListChecks,
  Loader2,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
  Square,
  Terminal,
  X,
} from 'lucide-react'
import { api, decideApproval, errorText, withQuery } from '../../services/api'
import type { ApprovalRecord } from '../../services/api'
import { EmptyState, ErrorNotice, JsonView, LoadingBlock, Modal, PageHeader, Section, StateBadge, StateBadge as StatePill, StatusBadge } from '../../components/ui'
import { formatBytes, formatDate, shortId } from '../../lib/format'

type SecurityOverview = {
  global_stop: { active: boolean; reason: string; set_at: string | null; cleared_at: string | null }
  active: { agent_runs: string[]; workflow_runs: string[] }
  counts: {
    pending_approvals: number
    pending_proposals: number
    audit_entries: number
    failed_runs_last_7d: number
    failed_workflow_runs_last_7d: number
    enabled_providers: number
  }
  controls: { id: string; name: string; state: string; detail: string }[]
  notes: string[]
}

type AuditLog = {
  id: number
  actor: string
  action: string
  target: string
  detail: string
  created_at: string
}

type AuditResponse = { logs: AuditLog[]; count: number; limit: number }

type Diagnostics = {
  generated_at: string
  runtime: { app_version: string; python: string; platform: string; machine: string }
  paths: { data_dir: string; database: string; database_bytes: number }
  checks: { name: string; ok: boolean; detail: string }[]
  summary: {
    projects: number
    enabled_providers: number
    stored_credentials: number
    sandbox_available: boolean
    global_stop: boolean
  }
}

type StopResult = {
  stopped: {
    agent_runs: number
    workflow_runs: number
    chat_streams: number
    terminal_processes: number
    interactive_sessions: number
  }
  overview: SecurityOverview
}

const AUDIT_PAGE_SIZE = 200

export default function SecurityPage() {
  const [overview, setOverview] = useState<SecurityOverview | null>(null)
  const [approvals, setApprovals] = useState<ApprovalRecord[]>([])
  const [diagnostics, setDiagnostics] = useState<Diagnostics | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  const [notes, setNotes] = useState<Record<string, string>>({})
  const [deciding, setDeciding] = useState('')

  const [stopOpen, setStopOpen] = useState(false)
  const [stopReason, setStopReason] = useState('')
  const [stopBusy, setStopBusy] = useState(false)
  const [resumeBusy, setResumeBusy] = useState(false)

  const [auditInput, setAuditInput] = useState('')
  const [auditQuery, setAuditQuery] = useState('')
  const [auditLogs, setAuditLogs] = useState<AuditLog[]>([])
  const [auditLoading, setAuditLoading] = useState(true)
  const [auditError, setAuditError] = useState('')
  const [auditHasMore, setAuditHasMore] = useState(false)
  const [auditMoreBusy, setAuditMoreBusy] = useState(false)
  const [exportBusy, setExportBusy] = useState(false)
  const [diagnosticsBusy, setDiagnosticsBusy] = useState(false)

  const loadOverview = useCallback(async (silent = false) => {
    try {
      const data = await api.get<SecurityOverview>('/security/overview')
      setOverview(data)
      if (!silent) setError('')
    } catch (reason) {
      if (!silent) setError(errorText(reason, 'Could not load the security overview.'))
    }
  }, [])

  const loadApprovals = useCallback(async () => {
    try {
      const data = await api.get<ApprovalRecord[]>(withQuery('/approvals', { status: 'pending', limit: 200 }))
      setApprovals(data)
    } catch (reason) {
      setError(errorText(reason, 'Could not load pending approvals.'))
    }
  }, [])

  const loadDiagnostics = useCallback(async () => {
    try {
      const data = await api.get<Diagnostics>('/security/diagnostics')
      setDiagnostics(data)
    } catch (reason) {
      setError(errorText(reason, 'Could not load diagnostics.'))
    }
  }, [])

  const loadAudit = useCallback(
    async (action: string, beforeId?: number) => {
      if (beforeId === undefined) setAuditLoading(true)
      else setAuditMoreBusy(true)
      setAuditError('')
      try {
        const data = await api.get<AuditResponse>(
          withQuery('/security/audit', { action: action || undefined, limit: AUDIT_PAGE_SIZE, before_id: beforeId }),
        )
        setAuditLogs(current => {
          if (beforeId === undefined) return data.logs
          const existing = new Set(current.map(log => log.id))
          return [...current, ...data.logs.filter(log => !existing.has(log.id))]
        })
        setAuditHasMore(data.logs.length >= AUDIT_PAGE_SIZE)
      } catch (reason) {
        setAuditError(errorText(reason, 'Could not load audit logs.'))
      } finally {
        setAuditLoading(false)
        setAuditMoreBusy(false)
      }
    },
    [],
  )

  useEffect(() => {
    void (async () => {
      setLoading(true)
      await Promise.all([loadOverview(), loadApprovals(), loadDiagnostics(), loadAudit('')])
      setLoading(false)
    })()
  }, [loadOverview, loadApprovals, loadDiagnostics, loadAudit])

  useEffect(() => {
    const timer = window.setInterval(() => {
      void loadOverview(true)
      void loadApprovals()
    }, 5000)
    return () => window.clearInterval(timer)
  }, [loadOverview, loadApprovals])

  async function refreshAll() {
    setLoading(true)
    setNotice('')
    await Promise.all([loadOverview(), loadApprovals(), loadDiagnostics(), loadAudit(auditQuery)])
    setLoading(false)
  }

  async function decide(approval: ApprovalRecord, approved: boolean) {
    if (deciding) return
    setDeciding(approval.id)
    setError('')
    setNotice('')
    try {
      const note = (notes[approval.id] ?? '').trim() || (approved ? 'Approved from Security Center.' : 'Denied from Security Center.')
      await decideApproval(approval.id, approved, note)
      setNotes(current => {
        const next = { ...current }
        delete next[approval.id]
        return next
      })
      setNotice(
        approved
          ? `Approval ${shortId(approval.id)} approved. The requesting action can now consume it once; approving here does not execute the action by itself.`
          : `Approval ${shortId(approval.id)} denied. The requesting action can no longer run.`,
      )
      await Promise.all([loadApprovals(), loadOverview(true)])
      void loadAudit(auditQuery)
    } catch (reason) {
      setError(errorText(reason, 'Could not record the approval decision.'))
      await Promise.all([loadApprovals(), loadOverview(true)])
    } finally {
      setDeciding('')
    }
  }

  async function stopEverything(event: FormEvent) {
    event.preventDefault()
    if (stopBusy) return
    setStopBusy(true)
    setError('')
    try {
      const result = await api.post<StopResult>('/security/stop-all', { reason: stopReason.trim() })
      setOverview(result.overview)
      setStopOpen(false)
      setStopReason('')
      setNotice(
        `Emergency stop active. Cancelled ${result.stopped.agent_runs} agent run(s), ${result.stopped.workflow_runs} workflow run(s), ${result.stopped.chat_streams} chat stream(s), terminated ${result.stopped.terminal_processes} terminal process(es), and closed ${result.stopped.interactive_sessions} interactive terminal session(s). New model calls, runs, workflows, terminal commands, and auto-backups are blocked until you resume.`,
      )
      await loadApprovals()
      void loadAudit(auditQuery)
    } catch (reason) {
      setError(errorText(reason, 'Could not activate the emergency stop.'))
    } finally {
      setStopBusy(false)
    }
  }

  async function resumeEverything() {
    if (resumeBusy) return
    setResumeBusy(true)
    setError('')
    try {
      const data = await api.post<SecurityOverview>('/security/resume-all')
      setOverview(data)
      setNotice('Global emergency stop cleared. New model calls and runs are allowed again; previously cancelled work is not resumed automatically.')
      void loadAudit(auditQuery)
    } catch (reason) {
      setError(errorText(reason, 'Could not clear the emergency stop.'))
    } finally {
      setResumeBusy(false)
    }
  }

  async function submitAuditFilter(event: FormEvent) {
    event.preventDefault()
    const next = auditInput.trim()
    setAuditQuery(next)
    await loadAudit(next)
  }

  async function clearAuditFilter() {
    setAuditInput('')
    setAuditQuery('')
    await loadAudit('')
  }

  async function loadMoreAudit() {
    if (auditLogs.length === 0 || auditMoreBusy) return
    await loadAudit(auditQuery, auditLogs[auditLogs.length - 1].id)
  }

  async function exportAudit() {
    if (exportBusy) return
    setExportBusy(true)
    setError('')
    try {
      const data = await api.get<{ exported_at: string | null; format: string; count: number; logs: AuditLog[] }>(
        withQuery('/security/audit/export', { action: auditQuery || undefined, limit: 5000 }),
      )
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' })
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = `nexus-audit-${new Date().toISOString().slice(0, 10)}.json`
      document.body.appendChild(link)
      link.click()
      link.remove()
      URL.revokeObjectURL(url)
      setNotice(`Audit export downloaded (${data.count} entries, format ${data.format}).`)
    } catch (reason) {
      setError(errorText(reason, 'Could not export audit logs.'))
    } finally {
      setExportBusy(false)
    }
  }

  async function refreshDiagnostics() {
    setDiagnosticsBusy(true)
    await loadDiagnostics()
    setDiagnosticsBusy(false)
  }

  const counts = overview?.counts
  const stopActive = Boolean(overview?.global_stop.active)

  return (
    <section className="page-shell">
      <PageHeader
        icon={<ShieldCheck size={21} />}
        kicker="SECURITY & GOVERNANCE"
        title="Security Center"
        description="Approve or deny pending actions, trigger the global emergency stop, inspect the local audit trail, and review runtime diagnostics and implemented controls."
        actions={
          <button className="ghost-button small-button" onClick={() => void refreshAll()} disabled={loading}>
            <RefreshCw size={13} /> Refresh all
          </button>
        }
      />

      {error && <ErrorNotice message={error} />}
      {notice && (
        <div className={`notice ${stopActive && notice.startsWith('Emergency') ? 'notice-warn' : 'notice-ok'}`} role="status">
          {stopActive && notice.startsWith('Emergency') ? <AlertTriangle size={15} /> : <CheckCircle2 size={15} />} <span>{notice}</span>
        </div>
      )}

      {loading && !overview ? (
        <LoadingBlock label="Loading security overview…" />
      ) : overview ? (
        <>
          {stopActive ? (
            <section className="stop-banner active" role="alert">
              <div className="stop-banner-icon">
                <ShieldAlert size={22} />
              </div>
              <div className="stop-banner-copy">
                <p className="section-kicker">GLOBAL EMERGENCY STOP · ACTIVE</p>
                <h2>Execution is paused across NEXUS IDE</h2>
                <p>
                  {overview.global_stop.reason || 'Emergency stop activated.'} · activated {formatDate(overview.global_stop.set_at)}
                </p>
                <p className="field-hint">
                  New model calls, agent runs, workflow runs, chat streaming, terminal commands, and automatic backups are blocked. Chat streams, runs,
                  workflows, and sandboxed terminals were cancelled when the stop was activated.
                </p>
              </div>
              <button className="primary-button" onClick={() => void resumeEverything()} disabled={resumeBusy}>
                {resumeBusy ? <Loader2 size={14} className="spin" /> : <CheckCircle2 size={14} />} Resume everything
              </button>
            </section>
          ) : (
            <Section
              title="Global emergency stop"
              description="Immediately cancels all active chat streams, agent runs, workflow runs, and terminal processes, and blocks new execution and model calls."
              actions={
                <button className="primary-button danger-button" onClick={() => { setStopOpen(true); setStopReason('') }}>
                  <Square size={13} /> Stop everything
                </button>
              }
            >
              <p className="field-hint">
                Use this if an agent or workflow behaves unexpectedly. The stop stays active across restarts until you explicitly resume. Cancelled work
                is not resumed automatically.
              </p>
            </Section>
          )}

          {counts && (
            <div className="stat-grid stat-grid-6">
              <div className="stat-card">
                <span>Pending approvals</span>
                <strong>{counts.pending_approvals}</strong>
              </div>
              <div className="stat-card">
                <span>Pending proposals</span>
                <strong>{counts.pending_proposals}</strong>
              </div>
              <div className="stat-card">
                <span>Audit entries</span>
                <strong>{counts.audit_entries.toLocaleString()}</strong>
              </div>
              <div className="stat-card">
                <span>Failed runs · 7d</span>
                <strong>{counts.failed_runs_last_7d}</strong>
              </div>
              <div className="stat-card">
                <span>Failed workflows · 7d</span>
                <strong>{counts.failed_workflow_runs_last_7d}</strong>
              </div>
              <div className="stat-card">
                <span>Enabled providers</span>
                <strong>{counts.enabled_providers}</strong>
              </div>
            </div>
          )}

          <Section
            title={`Pending approvals (${approvals.length})`}
            description="Each approval is single-use and matches an exact action kind, subject, and payload. Approving here authorizes the action; the requesting page or API then consumes the approval to execute it. Denying blocks it."
            actions={
              <button className="ghost-button small-button" onClick={() => void loadApprovals()}>
                <RefreshCw size={13} /> Refresh
              </button>
            }
          >
            {approvals.length === 0 ? (
              <EmptyState icon={<ShieldCheck size={20} />} title="No pending approvals">
                Approval requests appear here when the runtime or a page needs explicit permission for a destructive, terminal, paid, MCP, or backup
                action. Create one from the relevant page or API.
              </EmptyState>
            ) : (
              <div className="list-stack">
                {approvals.map(approval => (
                  <article className="approval-card" key={approval.id}>
                    <div className="approval-card-head">
                      <div>
                        <div className="list-row-title">
                          <strong>{approval.kind.replace(/_/g, ' ')}</strong>
                          <StatusBadge status="pending" />
                          <span className="mono field-hint">{shortId(approval.id)}</span>
                        </div>
                        <p className="list-row-sub">
                          Requested by {approval.requested_by} · {formatDate(approval.created_at)} · subject <span className="mono">{approval.subject_id}</span>
                        </p>
                      </div>
                    </div>
                    {approval.reason && <p className="modal-text">{approval.reason}</p>}
                    <details className="details-block">
                      <summary>Exact payload (required to match when consumed)</summary>
                      <JsonView value={approval.payload} maxHeight={180} />
                    </details>
                    <div className="approval-decision-row">
                      <input
                        className="input"
                        value={notes[approval.id] ?? ''}
                        onChange={event => setNotes(current => ({ ...current, [approval.id]: event.target.value }))}
                        placeholder="Optional decision note for the audit log"
                        maxLength={500}
                        aria-label={`Decision note for approval ${approval.id}`}
                      />
                      <div className="row-actions">
                        <button className="secondary-button small-button" onClick={() => void decide(approval, true)} disabled={Boolean(deciding)}>
                          {deciding === approval.id ? <Loader2 size={13} className="spin" /> : <CheckCircle2 size={13} />} Approve
                        </button>
                        <button className="ghost-button small-button" onClick={() => void decide(approval, false)} disabled={Boolean(deciding)}>
                          <X size={13} /> Deny
                        </button>
                      </div>
                    </div>
                  </article>
                ))}
              </div>
            )}
          </Section>

          <Section
            title="Audit log"
            description="Local audit trail of sensitive operations with automatic secret redaction. Newest entries first. Export downloads up to 5,000 matching entries as JSON."
            actions={
              <>
                <button className="ghost-button small-button" onClick={() => void loadAudit(auditQuery)} disabled={auditLoading}>
                  <RefreshCw size={13} /> Refresh
                </button>
                <button className="secondary-button small-button" onClick={() => void exportAudit()} disabled={exportBusy}>
                  {exportBusy ? <Loader2 size={13} className="spin" /> : <Download size={13} />} Export JSON
                </button>
              </>
            }
          >
            <form className="search-bar compact" onSubmit={submitAuditFilter}>
              <div className="search-input-wrap">
                <Search size={15} />
                <input
                  className="input"
                  value={auditInput}
                  onChange={event => setAuditInput(event.target.value)}
                  placeholder="Filter by action, e.g. proposal, approval, backup, security…"
                  aria-label="Filter audit logs by action"
                />
              </div>
              <button className="secondary-button" type="submit" disabled={auditLoading}>
                Filter
              </button>
              {auditQuery && (
                <button className="ghost-button" type="button" onClick={() => void clearAuditFilter()}>
                  <X size={13} /> Clear
                </button>
              )}
            </form>
            {auditError && <ErrorNotice message={auditError} onRetry={() => void loadAudit(auditQuery)} />}
            {auditLoading ? (
              <LoadingBlock label="Loading audit logs…" />
            ) : auditLogs.length === 0 ? (
              <EmptyState icon={<FileClock size={20} />} title="No audit entries">
                {auditQuery ? `No audit entries match “${auditQuery}”.` : 'Audit entries are written as you use projects, providers, tools, backups, and approvals.'}
              </EmptyState>
            ) : (
              <>
                <div className="audit-list">
                  {auditLogs.map(log => (
                    <article className="audit-row" key={log.id}>
                      <div className="audit-meta">
                        <span className="mono audit-id">#{log.id}</span>
                        <time>{formatDate(log.created_at)}</time>
                        <span className="badge badge-neutral">{log.actor}</span>
                      </div>
                      <div className="audit-body">
                        <strong className="mono">{log.action}</strong>
                        {log.target && <span className="mono audit-target">{log.target}</span>}
                        {log.detail && <p>{log.detail}</p>}
                      </div>
                    </article>
                  ))}
                </div>
                {auditHasMore && (
                  <div className="load-more-row">
                    <button className="secondary-button" onClick={() => void loadMoreAudit()} disabled={auditMoreBusy}>
                      {auditMoreBusy ? <Loader2 size={14} className="spin" /> : <ListChecks size={14} />} Load older entries
                    </button>
                    <span className="field-hint">Showing {auditLogs.length} entries · cursor before #{auditLogs[auditLogs.length - 1].id}</span>
                  </div>
                )}
              </>
            )}
          </Section>

          <Section
            title="Runtime diagnostics"
            description="Safe, read-only checks of storage, database, vault permissions, sandbox availability, and runtime versions."
            actions={
              <button className="ghost-button small-button" onClick={() => void refreshDiagnostics()} disabled={diagnosticsBusy}>
                {diagnosticsBusy ? <Loader2 size={13} className="spin" /> : <RefreshCw size={13} />} Re-run checks
              </button>
            }
          >
            {!diagnostics ? (
              <LoadingBlock label="Running diagnostics…" />
            ) : (
              <>
                <div className="diag-summary">
                  <div className="kv-row">
                    <span>App version</span>
                    <strong>{diagnostics.runtime.app_version}</strong>
                  </div>
                  <div className="kv-row">
                    <span>Python</span>
                    <strong>
                      {diagnostics.runtime.python} · {diagnostics.runtime.platform}/{diagnostics.runtime.machine}
                    </strong>
                  </div>
                  <div className="kv-row">
                    <span>Data directory</span>
                    <strong className="mono wrap">{diagnostics.paths.data_dir}</strong>
                  </div>
                  <div className="kv-row">
                    <span>Database</span>
                    <strong className="mono wrap">
                      {diagnostics.paths.database} ({formatBytes(diagnostics.paths.database_bytes)})
                    </strong>
                  </div>
                  <div className="kv-row">
                    <span>Projects · providers · credentials</span>
                    <strong>
                      {diagnostics.summary.projects} projects · {diagnostics.summary.enabled_providers} enabled providers · {diagnostics.summary.stored_credentials}{' '}
                      credentials
                    </strong>
                  </div>
                  <div className="kv-row">
                    <span>Terminal sandbox</span>
                    <strong>{diagnostics.summary.sandbox_available ? 'Available on this host' : 'Unavailable on this host'}</strong>
                  </div>
                  <p className="field-hint">Generated {formatDate(diagnostics.generated_at)}</p>
                </div>
                <div className="check-list">
                  {diagnostics.checks.map(check => (
                    <div className={`check-row ${check.ok ? 'ok' : 'bad'}`} key={check.name}>
                      <span className="badge badge-neutral">{check.ok ? 'PASS' : 'ATTENTION'}</span>
                      <div>
                        <strong className="mono">{check.name}</strong>
                        <p>{check.detail}</p>
                      </div>
                    </div>
                  ))}
                </div>
              </>
            )}
          </Section>

          <Section
            title="Security controls & honest capability states"
            description="What is actually implemented and verified versus what is blocked or intentionally not built. Nothing is hidden behind a green check."
          >
            <div className="control-list">
              {overview.controls.map(control => (
                <article className="control-row" key={control.id}>
                  <div className="control-head">
                    <strong>{control.name}</strong>
                    <StatePill state={control.state} />
                  </div>
                  <p>{control.detail}</p>
                </article>
              ))}
            </div>
            {overview.notes.length > 0 && (
              <ul className="plain-list field-list">
                {overview.notes.map((note, index) => (
                  <li key={index}>{note}</li>
                ))}
              </ul>
            )}
          </Section>
        </>
      ) : null}

      {stopOpen && (
        <Modal
          title="Activate global emergency stop"
          subtitle="This immediately halts all active execution and blocks new model calls and runs across the entire local runtime."
          onClose={() => setStopOpen(false)}
          footer={
            <>
              <button className="ghost-button" onClick={() => setStopOpen(false)} disabled={stopBusy}>
                Cancel
              </button>
              <button className="primary-button danger-button" type="submit" form="stop-form" disabled={stopBusy}>
                {stopBusy ? <Loader2 size={14} className="spin" /> : <Square size={14} />} Activate emergency stop
              </button>
            </>
          }
        >
          <form id="stop-form" className="form-grid" onSubmit={stopEverything}>
            <div className="notice notice-warn">
              <AlertTriangle size={16} />
              <span>
                Active chat streams, agent runs, workflow runs, and sandboxed terminal processes are cancelled immediately. The stop persists until you press
                “Resume everything”. Cancelled work is not resumed automatically.
              </span>
            </div>
            <label className="form-field">
              <span>Reason (shown in the UI and audit log)</span>
              <textarea
                className="textarea"
                rows={3}
                value={stopReason}
                onChange={event => setStopReason(event.target.value)}
                placeholder="Why are you stopping all execution?"
                maxLength={300}
                autoFocus
              />
            </label>
          </form>
        </Modal>
      )}
    </section>
  )
}
