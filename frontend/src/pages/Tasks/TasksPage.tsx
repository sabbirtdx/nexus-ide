import { FormEvent, useCallback, useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import {
  Activity,
  AlertTriangle,
  Bot,
  CheckCircle2,
  Clock,
  ListChecks,
  Loader2,
  Plus,
  RefreshCw,
  Square,
  Trash2,
} from 'lucide-react'
import { api, errorText, withQuery } from '../../services/api'
import { useProjects } from '../../hooks/useProjects'
import { Checkbox, EmptyState, ErrorNotice, JsonView, LoadingBlock, Modal, PageHeader, ProjectSelect, Section, StatusBadge } from '../../components/ui'
import { formatDate, shortId } from '../../lib/format'

type TaskRun = {
  id: string
  project_id: string
  chat_id: string | null
  goal: string
  title: string
  status: string
  summary: string
  report: Record<string, any>
  error: string
  created_at: string
  updated_at: string
  started_at: string | null
  finished_at: string | null
  active: boolean
  tasks?: TaskRecord[]
  events?: TaskEvent[]
}

type TaskRecord = {
  id: string
  run_id: string
  seq: number
  key: string | null
  title: string
  description: string
  role: string
  status: string
  dependencies: string[]
  assigned_provider: string | null
  assigned_model: string | null
  attempt: number
  max_attempts: number
  acceptance_criteria: string[]
  result: Record<string, any>
  error: string
  created_at: string
  updated_at: string
  started_at: string | null
  finished_at: string | null
}

type TaskEvent = {
  id: number
  run_id: string
  task_id: string | null
  type: string
  message: string
  data: Record<string, unknown>
  created_at: string
}

type AgentRole = { id: string; name: string }

const FINAL_RUN_STATUSES = ['completed', 'failed', 'cancelled']

export default function TasksPage() {
  const { projects } = useProjects()
  const [params, setParams] = useSearchParams()
  const initialRun = params.get('run') ?? ''
  const [runs, setRuns] = useState<TaskRun[]>([])
  const [projectFilter, setProjectFilter] = useState(params.get('project') ?? '')
  const [statusFilter, setStatusFilter] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [detail, setDetail] = useState<TaskRun | null>(null)
  const [detailLoading, setDetailLoading] = useState(Boolean(initialRun))
  const [actionBusy, setActionBusy] = useState('')
  const [roles, setRoles] = useState<AgentRole[]>([])

  const [showForm, setShowForm] = useState(false)
  const [formProjectId, setFormProjectId] = useState('')
  const [goal, setGoal] = useState('')
  const [mode, setMode] = useState<'quick' | 'full'>('full')
  const [modelMode, setModelMode] = useState<'free' | 'pro'>('free')
  const [creating, setCreating] = useState(false)
  const [formError, setFormError] = useState('')

  const loadRuns = useCallback(
    async (silent = false) => {
      if (!silent) setLoading(true)
      try {
        const data = await api.get<TaskRun[]>(
          withQuery('/runs', { project_id: projectFilter || undefined, status: statusFilter || undefined, limit: 100 }),
        )
        setRuns(data)
        if (!silent) setError('')
      } catch (reason) {
        setError(errorText(reason, 'Could not load task runs.'))
      } finally {
        if (!silent) setLoading(false)
      }
    },
    [projectFilter, statusFilter],
  )

  const loadDetail = useCallback(async (runId: string, silent = false) => {
    if (!silent) setDetailLoading(true)
    try {
      const data = await api.get<TaskRun>(`/runs/${encodeURIComponent(runId)}`)
      setDetail(current => (current && current.id !== runId && silent ? current : data))
    } catch (reason) {
      if (!silent) setError(errorText(reason, 'Could not load the run detail.'))
    } finally {
      if (!silent) setDetailLoading(false)
    }
  }, [])

  useEffect(() => {
    api
      .get<AgentRole[]>('/agents/roles')
      .then(setRoles)
      .catch(() => undefined)
  }, [])

  useEffect(() => {
    setProjectFilter(params.get('project') ?? '')
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    void loadRuns()
  }, [loadRuns])

  useEffect(() => {
    if (initialRun) {
      setDetail(null)
      void loadDetail(initialRun)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    const timer = window.setInterval(() => {
      void loadRuns(true)
      if (detail && !FINAL_RUN_STATUSES.includes(detail.status)) void loadDetail(detail.id, true)
    }, 3000)
    return () => window.clearInterval(timer)
  }, [loadRuns, loadDetail, detail])

  function openRun(runId: string) {
    setDetail(null)
    setParams({ run: runId }, { replace: true })
    void loadDetail(runId)
  }

  function closeRun() {
    setDetail(null)
    setDetailLoading(false)
    if (params.get('run')) {
      const next: Record<string, string> = {}
      if (projectFilter) next.project = projectFilter
      setParams(next, { replace: true })
    }
  }

  async function createRun(event: FormEvent) {
    event.preventDefault()
    if (creating) return
    setFormError('')
    if (!formProjectId) {
      setFormError('Select a project for the autonomous run.')
      return
    }
    if (goal.trim().length < 4) {
      setFormError('Describe a goal of at least 4 characters.')
      return
    }
    setCreating(true)
    try {
      const run = await api.post<TaskRun>('/runs', { project_id: formProjectId, goal: goal.trim(), mode, model_mode: modelMode })
      setShowForm(false)
      setGoal('')
      setNotice(
        `Autonomous run ${run.id} started (${mode} plan). Agents run in the background; file changes appear as proposals for review.`,
      )
      await loadRuns()
      openRun(run.id)
    } catch (reason) {
      setFormError(errorText(reason, 'Could not start the run.'))
    } finally {
      setCreating(false)
    }
  }

  async function cancelRun(runId: string) {
    setActionBusy('cancel')
    setError('')
    try {
      const updated = await api.post<TaskRun>(`/runs/${encodeURIComponent(runId)}/cancel`)
      setDetail(updated)
      setNotice(`Run ${shortId(runId)} cancelled. No further agent tasks will execute.`)
      await loadRuns()
    } catch (reason) {
      setError(errorText(reason, 'Could not cancel the run.'))
    } finally {
      setActionBusy('')
    }
  }

  async function deleteRun(runId: string) {
    setActionBusy('delete')
    setError('')
    try {
      await api.delete(`/runs/${encodeURIComponent(runId)}`)
      setNotice(`Run ${shortId(runId)} deleted from history.`)
      closeRun()
      await loadRuns()
    } catch (reason) {
      setError(errorText(reason, 'Could not delete the run.'))
    } finally {
      setActionBusy('')
    }
  }

  const projectNames = new Map(projects.map(project => [project.id, project.name]))
  const roleNames = new Map(roles.map(role => [role.id, role.name]))

  return (
    <section className="page-shell">
      <PageHeader
        icon={<Activity size={21} />}
        title="Task History"
        description="Inspect autonomous multi-agent runs: planned tasks, dependencies, assigned models, execution events, results, and validation evidence. File changes are proposals only."
        actions={
          <>
            <button className="ghost-button small-button" onClick={() => void loadRuns()} disabled={loading}>
              <RefreshCw size={13} /> Refresh
            </button>
            <button className="primary-button small-button" onClick={() => { setShowForm(value => !value); setFormError('') }}>
              <Plus size={14} /> New autonomous run
            </button>
          </>
        }
      />

      {error && <ErrorNotice message={error} onRetry={() => void loadRuns()} />}
      {notice && (
        <div className="notice notice-ok" role="status">
          <CheckCircle2 size={15} /> <span>{notice}</span>
        </div>
      )}

      {showForm && (
        <form className="panel" onSubmit={createRun}>
          <div className="panel-head">
            <div>
              <h2>Start an autonomous run</h2>
              <p>
                The planner assigns specialist tasks and coordinates dependency-aware execution through the Model Router. Nothing is written to
                project files automatically; builder agents produce proposals.
              </p>
            </div>
          </div>
          <div className="panel-body form-grid two-col">
            {formError && (
              <div className="notice notice-error span-2" role="alert">
                <span>{formError}</span>
              </div>
            )}
            <ProjectSelect projects={projects} value={formProjectId} onChange={setFormProjectId} label="Project" />
            <div className="form-field">
              <span>Plan depth</span>
              <div className="segmented">
                <button type="button" className={mode === 'quick' ? 'chosen' : ''} onClick={() => setMode('quick')}>
                  Quick plan
                </button>
                <button type="button" className={mode === 'full' ? 'chosen' : ''} onClick={() => setMode('full')}>
                  Full plan
                </button>
              </div>
              <p className="field-hint">
                {mode === 'quick'
                  ? 'Planner, implementation, and review tasks.'
                  : 'Architecture, planning, implementation, security, QA, review, and documentation tasks.'}
              </p>
            </div>
            <label className="form-field">
              <span>AI model policy</span>
              <select className="select" value={modelMode} onChange={event => setModelMode(event.target.value as 'free' | 'pro')}>
                <option value="free">Free · verified free/local models only</option>
                <option value="pro">Pro · eligible paid models with approval</option>
              </select>
              <p className="field-hint">Free is the default. Pro never bypasses provider paid-use approval.</p>
            </label>
            <label className="form-field span-2">
              <span>Goal</span>
              <textarea
                className="textarea"
                rows={3}
                value={goal}
                onChange={event => setGoal(event.target.value)}
                placeholder="Describe the outcome you want, constraints, and how success should be verified."
                maxLength={4000}
              />
            </label>
            <div className="form-actions span-2">
              <span className="field-hint">Runs can be cancelled at any time. Global emergency stop blocks new runs.</span>
              <button type="submit" className="primary-button" disabled={creating}>
                {creating ? <Loader2 size={14} className="spin" /> : <Bot size={14} />} Start run
              </button>
            </div>
          </div>
        </form>
      )}

      <div className="panel toolbar-panel">
        <div className="toolbar-row">
          <ProjectSelect projects={projects} value={projectFilter} onChange={setProjectFilter} allowAll label="Project" />
          <label className="form-field">
            <span>Status</span>
            <select className="select" value={statusFilter} onChange={event => setStatusFilter(event.target.value)}>
              <option value="">All statuses</option>
              <option value="queued">Queued</option>
              <option value="running">Running</option>
              <option value="completed">Completed</option>
              <option value="failed">Failed</option>
              <option value="cancelled">Cancelled</option>
            </select>
          </label>
        </div>
      </div>

      <Section title="Runs" description="Most recent runs first. Select a run to inspect its tasks, events, and report.">
        {loading && runs.length === 0 ? (
          <LoadingBlock label="Loading runs…" />
        ) : runs.length === 0 ? (
          <EmptyState
            icon={<Activity size={20} />}
            title="No autonomous runs yet"
            action={
              <button className="primary-button small-button" onClick={() => setShowForm(true)}>
                <Plus size={14} /> Start a run
              </button>
            }
          >
            Start a run here, or from any chat that has a project assigned. Runs persist their plan, model choices, and outputs as evidence.
          </EmptyState>
        ) : (
          <div className="list-stack">
            {runs.map(run => (
              <article className="list-row" key={run.id}>
                <div className="list-row-main">
                  <div className="list-row-title">
                    <strong>{run.title || 'Untitled run'}</strong>
                    <StatusBadge status={run.status} />
                    {run.active && <span className="badge badge-unverified">EXECUTING</span>}
                    <span className="mono field-hint">{shortId(run.id)}</span>
                  </div>
                  <p className="list-row-sub">
                    {projectNames.get(run.project_id) ?? shortId(run.project_id)} · Created {formatDate(run.created_at)}
                    {run.chat_id ? ` · From chat ${shortId(run.chat_id)}` : ''}
                  </p>
                  {run.error && <p className="list-row-snippet error-text">{run.error}</p>}
                  {!run.error && (run.summary || run.goal) && <p className="list-row-snippet">{run.summary || run.goal}</p>}
                </div>
                <div className="row-actions">
                  <button className="secondary-button small-button" onClick={() => openRun(run.id)}>
                    Inspect
                  </button>
                  {run.chat_id && (
                    <Link className="ghost-button small-button" to={`/?chat=${encodeURIComponent(run.chat_id)}`}>
                      Chat
                    </Link>
                  )}
                  {!FINAL_RUN_STATUSES.includes(run.status) && (
                    <button className="ghost-button small-button" onClick={() => void cancelRun(run.id)} disabled={actionBusy === 'cancel'}>
                      <Square size={12} /> Cancel
                    </button>
                  )}
                </div>
              </article>
            ))}
          </div>
        )}
      </Section>

      {detailLoading && !detail && (
        <Modal title="Loading run" onClose={closeRun}>
          <LoadingBlock label="Loading tasks and events…" />
        </Modal>
      )}

      {detail && (
        <Modal
          title={detail.title || 'Autonomous run'}
          subtitle={`${shortId(detail.id)} · ${projectNames.get(detail.project_id) ?? detail.project_id} · created ${formatDate(detail.created_at)}`}
          onClose={closeRun}
          wide
          footer={
            <>
              {!FINAL_RUN_STATUSES.includes(detail.status) && (
                <button className="ghost-button" onClick={() => void cancelRun(detail.id)} disabled={Boolean(actionBusy)}>
                  {actionBusy === 'cancel' ? <Loader2 size={14} className="spin" /> : <Square size={14} />} Cancel run
                </button>
              )}
              {FINAL_RUN_STATUSES.includes(detail.status) && (
                <button className="ghost-button" onClick={() => void deleteRun(detail.id)} disabled={Boolean(actionBusy)}>
                  {actionBusy === 'delete' ? <Loader2 size={14} className="spin" /> : <Trash2 size={14} />} Delete from history
                </button>
              )}
              <button className="ghost-button" onClick={() => void loadDetail(detail.id)}>
                <RefreshCw size={14} /> Refresh
              </button>
              <button className="primary-button" onClick={closeRun}>
                Close
              </button>
            </>
          }
        >
          <div className="detail-stack">
            <div className="detail-top">
              <StatusBadge status={detail.status} />
              {detail.active && <span className="badge badge-unverified">EXECUTING</span>}
              {detail.chat_id && (
                <Link className="ghost-button small-button" to={`/?chat=${encodeURIComponent(detail.chat_id)}`} onClick={closeRun}>
                  Open source chat
                </Link>
              )}
              {detail.report?.proposals && Array.isArray(detail.report.proposals) && detail.report.proposals.length > 0 && (
                <Link
                  className="ghost-button small-button"
                  to={`/workspace?project=${encodeURIComponent(detail.project_id)}&tab=proposals`}
                  onClick={closeRun}
                >
                  Review {detail.report.proposals.length} proposal(s)
                </Link>
              )}
            </div>
            <div className="goal-box">
              <span className="section-kicker">GOAL</span>
              <p>{detail.goal}</p>
            </div>
            {detail.summary && <p className="modal-text">{detail.summary}</p>}
            {detail.error && (
              <div className="notice notice-error">
                <AlertTriangle size={15} /> <span>{detail.error}</span>
              </div>
            )}
            {detail.status === 'running' && (
              <p className="field-hint">
                <Loader2 size={12} className="spin" /> Running in the background. Tasks are executed sequentially by dependency order; this dialog
                refreshes while the run is active.
              </p>
            )}

            <h3>
              <ListChecks size={15} /> Tasks ({detail.tasks?.length ?? 0})
            </h3>
            <div className="task-list">
              {(detail.tasks ?? []).map(task => (
                <article className={`task-card status-${task.status}`} key={task.id}>
                  <div className="task-head">
                    <span className="task-seq">{task.seq}</span>
                    <div className="task-title">
                      <strong>{task.title}</strong>
                      <p className="field-hint">
                        {roleNames.get(task.role) ?? task.role}
                        {task.key ? ` · ${task.key}` : ''} · attempt {task.attempt}/{task.max_attempts}
                        {task.assigned_provider ? ` · ${task.assigned_provider} / ${task.assigned_model ?? 'auto'}` : ' · no model assigned yet'}
                      </p>
                    </div>
                    <StatusBadge status={task.status} />
                  </div>
                  {task.description && <p className="task-desc">{task.description}</p>}
                  {task.dependencies.length > 0 && (
                    <p className="field-hint">
                      Depends on:{' '}
                      {task.dependencies
                        .map(dep => {
                          const target = (detail.tasks ?? []).find(item => item.id === dep || item.key === dep)
                          return target?.title ?? shortId(dep)
                        })
                        .join(', ')}
                    </p>
                  )}
                  {task.acceptance_criteria.length > 0 && (
                    <details className="details-block">
                      <summary>Acceptance criteria ({task.acceptance_criteria.length})</summary>
                      <ul className="plain-list">
                        {task.acceptance_criteria.map((item, index) => (
                          <li key={index}>{item}</li>
                        ))}
                      </ul>
                    </details>
                  )}
                  {task.error && (
                    <div className="notice notice-error">
                      <span>{task.error}</span>
                    </div>
                  )}
                  {task.result && Object.keys(task.result).length > 0 && (
                    <div className="task-result">
                      {typeof task.result.summary === 'string' && <p className="task-desc">{task.result.summary}</p>}
                      <div className="chip-wrap compact">
                        {task.result.verdict && <span className="chip">verdict: {String(task.result.verdict)}</span>}
                        {task.result.verification && <span className="chip">verification: {String(task.result.verification)}</span>}
                        {task.result.proposal_id && (
                          <Link
                            className="chip"
                            to={`/workspace?project=${encodeURIComponent(detail.project_id)}&tab=proposals&proposal=${encodeURIComponent(String(task.result.proposal_id))}`}
                            onClick={closeRun}
                          >
                            proposal {shortId(String(task.result.proposal_id))}
                          </Link>
                        )}
                      </div>
                      <details className="details-block">
                        <summary>Task output JSON</summary>
                        <JsonView value={task.result} maxHeight={220} />
                      </details>
                    </div>
                  )}
                  <p className="field-hint">
                    {task.started_at ? `Started ${formatDate(task.started_at)}` : 'Not started'}
                    {task.finished_at ? ` · Finished ${formatDate(task.finished_at)}` : ''}
                  </p>
                </article>
              ))}
            </div>

            <h3>
              <Clock size={15} /> Events ({detail.events?.length ?? 0})
            </h3>
            <div className="event-list">
              {(detail.events ?? []).map(event => (
                <div className="event-row" key={event.id}>
                  <time>{formatDate(event.created_at)}</time>
                  <span className="badge badge-neutral">{event.type.replace(/_/g, ' ')}</span>
                  <span>{event.message}</span>
                </div>
              ))}
            </div>

            <details className="details-block">
              <summary>Run report JSON</summary>
              <JsonView value={detail.report} maxHeight={280} />
            </details>
            <p className="field-hint">
              Execution evidence is real: statuses reflect actual runtime calls. Failed provider calls are surfaced as errors, not fabrications. The
              runtime does not resume stale in-flight runs after a crash.
            </p>
          </div>
        </Modal>
      )}
    </section>
  )
}
