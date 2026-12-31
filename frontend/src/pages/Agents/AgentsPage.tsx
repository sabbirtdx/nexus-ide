import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { Bot, FileCode2, Loader2, RefreshCw } from 'lucide-react'
import { api, errorText, withQuery } from '../../services/api'
import { useProjects } from '../../hooks/useProjects'
import { EmptyState, ErrorNotice, JsonView, LoadingBlock, Modal, PageHeader, ProjectSelect, Section, StatusBadge } from '../../components/ui'
import { formatDate, shortId } from '../../lib/format'
import OpenCodePanel from './OpenCodePanel'

type RoleInfo = {
  id: string
  name: string
  description: string
  task_type: string
  can_propose_files: boolean
  focus: string
}

type AgentRun = {
  id: string
  run_id: string | null
  task_id: string | null
  workflow_run_id: string | null
  project_id: string | null
  role: string
  provider_id: string
  model: string
  status: string
  error: string
  output: Record<string, unknown>
  created_at: string
  started_at: string | null
  finished_at: string | null
}

type AgentRunDetail = AgentRun & {
  contract: Record<string, unknown>
}

export default function AgentsPage() {
  const { projects } = useProjects()
  const [roles, setRoles] = useState<RoleInfo[]>([])
  const [runs, setRuns] = useState<AgentRun[]>([])
  const [projectId, setProjectId] = useState('')
  const [roleFilter, setRoleFilter] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [detail, setDetail] = useState<AgentRunDetail | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)

  const loadRuns = useCallback(async () => {
    setLoading(true)
    try {
      const data = await api.get<AgentRun[]>(
        withQuery('/agents/runs', { project_id: projectId || undefined, role: roleFilter || undefined, limit: 100 }),
      )
      setRuns(data)
      setError('')
    } catch (reason) {
      setError(errorText(reason, 'Could not load agent runs.'))
    } finally {
      setLoading(false)
    }
  }, [projectId, roleFilter])

  useEffect(() => {
    let cancelled = false
    api
      .get<RoleInfo[]>('/agents/roles')
      .then(data => {
        if (!cancelled) setRoles(data)
      })
      .catch(reason => {
        if (!cancelled) setError(errorText(reason, 'Could not load agent roles.'))
      })
    return () => {
      cancelled = true
    }
  }, [])

  useEffect(() => {
    void loadRuns()
  }, [loadRuns])

  async function openRun(id: string) {
    setDetailLoading(true)
    try {
      const data = await api.get<AgentRunDetail>(`/agents/runs/${encodeURIComponent(id)}`)
      setDetail(data)
    } catch (reason) {
      setError(errorText(reason, 'Could not load the agent run detail.'))
    } finally {
      setDetailLoading(false)
    }
  }

  const projectNames = new Map(projects.map(project => [project.id, project.name]))
  const roleNames = new Map(roles.map(role => [role.id, role.name]))

  return (
    <section className="page-shell">
      <PageHeader
        icon={<Bot size={21} />}
        title="AI Agents"
        description="Ten specialist roles run inside autonomous task runs or workflows through the routed model runtime. The local OpenCode ACP integration runs coding sessions in isolated workspace copies behind paid_usage approvals and returns reviewable proposals."
        actions={
          <Link to="/tasks" className="secondary-button small-button">
            Open Task History
          </Link>
        }
      />

      <Section
        title="Specialist roles"
        description="Builder roles may propose file changes, which always arrive as reviewable proposals. Non-builder roles are read-only advisors."
      >
        <div className="card-grid role-grid">
          {roles.map(role => (
            <article className="mini-card" key={role.id}>
              <div className="mini-card-head">
                <strong>{role.name}</strong>
                <span className={`badge badge-${role.can_propose_files ? 'unverified' : 'neutral'}`}>
                  {role.can_propose_files ? 'CAN PROPOSE FILES' : 'ADVISORY ONLY'}
                </span>
              </div>
              <p>{role.description}</p>
              <p className="field-hint">Task type: {role.task_type}</p>
              <p className="field-hint">Focus: {role.focus}</p>
            </article>
          ))}
        </div>
      </Section>

      <OpenCodePanel projects={projects} onSessionFinished={() => void loadRuns()} />

      <Section
        title="Agent run history"
        description="All persisted agent executions, including completed, failed, and cancelled runs from mocked or live providers. Output is redacted before saving."
        actions={
          <div className="row-actions">
            <ProjectSelect projects={projects} value={projectId} onChange={setProjectId} allowAll label="" />
            <label className="form-field">
              <span className="sr-only">Role filter</span>
              <select className="select" value={roleFilter} onChange={event => setRoleFilter(event.target.value)} aria-label="Role filter">
                <option value="">All roles</option>
                {roles.map(role => (
                  <option key={role.id} value={role.id}>
                    {role.name}
                  </option>
                ))}
              </select>
            </label>
            <button className="ghost-button small-button" onClick={() => void loadRuns()} disabled={loading}>
              <RefreshCw size={13} /> Refresh
            </button>
          </div>
        }
      >
        {error && <ErrorNotice message={error} onRetry={() => void loadRuns()} />}
        {loading && runs.length === 0 ? (
          <LoadingBlock label="Loading agent runs…" />
        ) : runs.length === 0 ? (
          <EmptyState icon={<Bot size={20} />} title="No agent runs yet">
            Start an autonomous run from a chat or Task History, or execute a workflow. Each specialist task creates an agent run here.
          </EmptyState>
        ) : (
          <div className="list-stack">
            {runs.map(run => (
              <article className="list-row" key={run.id}>
                <div className="list-row-main">
                  <div className="list-row-title">
                    <strong>{roleNames.get(run.role) ?? run.role}</strong>
                    <StatusBadge status={run.status} />
                    <span className="badge badge-neutral">
                      {run.provider_id} · {run.model}
                    </span>
                    {run.output && typeof run.output.summary === 'string' && (
                      <span className={`badge badge-${typeof run.output.verdict === 'string' ? 'neutral' : 'neutral'}`}>
                        {run.output.verdict ? String(run.output.verdict).toUpperCase() : 'NO VERDICT'}
                      </span>
                    )}
                  </div>
                  <p className="list-row-sub">
                    {projectNames.get(run.project_id ?? '') ?? (run.project_id ? shortId(run.project_id) : 'No project')} · {formatDate(run.created_at)}
                    {run.run_id ? ` · Run ${shortId(run.run_id)}` : run.workflow_run_id ? ` · Workflow run ${shortId(run.workflow_run_id)}` : ''}
                  </p>
                  {run.error && <p className="list-row-snippet error-text">{run.error}</p>}
                  {!run.error && typeof run.output?.summary === 'string' && <p className="list-row-snippet">{run.output.summary}</p>}
                </div>
                <div className="row-actions">
                  {run.run_id && (
                    <Link className="ghost-button small-button" to={`/tasks?run=${encodeURIComponent(run.run_id)}`}>
                      Open task run
                    </Link>
                  )}
                  <button className="secondary-button small-button" onClick={() => void openRun(run.id)} disabled={detailLoading}>
                    {detailLoading ? <Loader2 size={13} className="spin" /> : <FileCode2 size={13} />} Output
                  </button>
                </div>
              </article>
            ))}
          </div>
        )}
      </Section>

      {detail && (
        <Modal
          title={`${roleNames.get(detail.role) ?? detail.role} · agent run`}
          subtitle={`${detail.id} · ${formatDate(detail.created_at)} · ${detail.provider_id} / ${detail.model}`}
          onClose={() => setDetail(null)}
          wide
          footer={
            <>
              {detail.run_id && (
                <Link className="ghost-button" to={`/tasks?run=${encodeURIComponent(detail.run_id)}`} onClick={() => setDetail(null)}>
                  Open parent task run
                </Link>
              )}
              <button className="secondary-button" onClick={() => setDetail(null)}>
                Close
              </button>
            </>
          }
        >
          <div className="detail-stack">
            <div className="chip-wrap">
              <StatusBadge status={detail.status} />
              {detail.task_id && <span className="chip">task {shortId(detail.task_id)}</span>}
              {detail.workflow_run_id && <span className="chip">workflow run {shortId(detail.workflow_run_id)}</span>}
            </div>
            {detail.error && <div className="notice notice-error">{detail.error}</div>}
            <h3>Output</h3>
            <JsonView value={detail.output} maxHeight={360} />
            <h3>Contract</h3>
            <JsonView value={detail.contract} maxHeight={260} />
          </div>
        </Modal>
      )}
    </section>
  )
}
