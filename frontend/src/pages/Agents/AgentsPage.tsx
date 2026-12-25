import { useEffect, useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { Bot, CheckCircle2, CircleDot, GitBranch, LockKeyhole, LoaderCircle, Sparkles, History, Play, Square, Code2, RefreshCw } from 'lucide-react'
import {
  approveOrchestratorPlan, cancelOrchestratorPlan, createOrchestratorPlan,
  getOrchestratorPlan, listOrchestratorPlans, executeOrchestratorPlan,
  getPlanRun, getAgentRun, cancelAgentRun, retryAgentRun,
  type OrchestratorPlan, type PlanSummary, type AgentRun,
} from '../../services/orchestrator'
import { listProjects, type ProjectRecord } from '../../services/projects'

export default function AgentsPage() {
  const [prompt, setPrompt] = useState('')
  const [projectId, setProjectId] = useState('')
  const [projects, setProjects] = useState<ProjectRecord[]>([])
  const [projectListUnavailable, setProjectListUnavailable] = useState(false)
  const [plan, setPlan] = useState<OrchestratorPlan | null>(null)
  const [run, setRun] = useState<AgentRun | null>(null)
  const [history, setHistory] = useState<PlanSummary[]>([])
  const [loading, setLoading] = useState(false)
  const [actionLoading, setActionLoading] = useState(false)
  const [error, setError] = useState('')

  async function refreshHistory() {
    try { setHistory(await listOrchestratorPlans()) } catch { /* History is optional if runtime is unavailable. */ }
  }

  useEffect(() => {
    let active = true
    listOrchestratorPlans().then(items => { if (active) setHistory(items) }).catch(() => {})
    listProjects().then(items => { if (active) setProjects(items) }).catch(() => { if (active) setProjectListUnavailable(true) })
    return () => { active = false }
  }, [])

  useEffect(() => {
    if (!run || (run.status !== 'queued' && run.status !== 'running')) return
    const timer = window.setInterval(() => {
      getAgentRun(run.id).then(setRun).catch(cause => {
        setError(cause instanceof Error ? cause.message : 'Could not refresh agent run.')
      })
    }, 1200)
    return () => window.clearInterval(timer)
  }, [run?.id, run?.status])

  async function handlePlan(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!prompt.trim() || loading) return
    setLoading(true)
    setError('')
    setPlan(null)
    setRun(null)
    try {
      setPlan(await createOrchestratorPlan(prompt.trim(), projectId || undefined))
      await refreshHistory()
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not create a local plan.')
    } finally {
      setLoading(false)
    }
  }

  async function openPlan(id: string) {
    setError('')
    setRun(null)
    try {
      const selected = await getOrchestratorPlan(id)
      setPlan(selected)
      setProjectId(selected.project_id || '')
      try { setRun(await getPlanRun(id)) } catch { /* A saved plan may not have an execution run yet. */ }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not load this plan.')
    }
  }

  async function updatePlan(action: 'approve' | 'cancel') {
    if (!plan || actionLoading) return
    setActionLoading(true)
    setError('')
    try {
      setPlan(action === 'approve'
        ? await approveOrchestratorPlan(plan.id)
        : await cancelOrchestratorPlan(plan.id))
      await refreshHistory()
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Plan action failed.')
    } finally {
      setActionLoading(false)
    }
  }

  async function startAgents() {
    if (!plan || actionLoading) return
    setActionLoading(true)
    setError('')
    try { setRun(await executeOrchestratorPlan(plan.id)) }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not start local agents.') }
    finally { setActionLoading(false) }
  }

  async function retryAgents() {
    if (!run || actionLoading || !["failed", "cancelled"].includes(run.status)) return
    setActionLoading(true)
    setError('')
    try { setRun(await retryAgentRun(run.id)) }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not retry unsuccessful agents.') }
    finally { setActionLoading(false) }
  }

  async function stopAgents() {
    if (!run || actionLoading) return
    setActionLoading(true)
    setError('')
    try { setRun(await cancelAgentRun(run.id)) }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not cancel agent run.') }
    finally { setActionLoading(false) }
  }

  return (
    <section className="page-shell">
      <div className="page-heading">
        <span className="page-icon"><Bot size={21} /></span>
        <div><p className="section-kicker">DEVELOPMENT ORCHESTRATOR</p><h1>AI Agents</h1><p>Turn one goal into a dependency-aware plan using a local model.</p></div>
      </div>

      <form className="agent-plan-form" onSubmit={handlePlan}>
        <label htmlFor="agent-goal">What should the AI team plan?</label>
        <textarea id="agent-goal" value={prompt} onChange={event => setPrompt(event.target.value)} maxLength={12000} rows={5} placeholder="Describe the feature, bug fix, or development goal..." />
        <label htmlFor="agent-project">Project context (optional)</label>
        <select id="agent-project" value={projectId} onChange={event => setProjectId(event.target.value)}>
          <option value="">No project context</option>
          {projects.map(project => <option key={project.id} value={project.id}>{project.name}</option>)}
        </select>
        {projectListUnavailable && <small className="agent-project-note">Project list unavailable. You can still create a plan without project context.</small>}
        <div className="agent-plan-footer">
          <span>Local model only · Up to 12 tasks · Read-only agents</span>
          <button type="submit" disabled={!prompt.trim() || loading}>
            {loading ? <><LoaderCircle size={14} className="spin" /> Planning…</> : <><Sparkles size={14} /> Generate plan</>}
          </button>
        </div>
      </form>

      {error && <div className="agent-error" role="alert">{error}</div>}

      {plan && (
        <section className="agent-plan-result" aria-live="polite">
          <div className="agent-plan-title">
            <div><p className="section-kicker">SAVED PLAN · {plan.status.replace('_', ' ').toUpperCase()}</p><h2>{plan.summary}</h2></div>
            <span><CheckCircle2 size={13} /> {plan.status === 'awaiting_approval' ? 'Awaiting approval' : plan.status === 'approved' ? 'Approved' : 'Cancelled'}</span>
          </div>
          <div className="agent-plan-meta">
            <span><Bot size={13} /> {plan.model.provider} / {plan.model.name}</span>
            <span><GitBranch size={13} /> {plan.nodes.length} task nodes</span>
            <span><LockKeyhole size={13} /> {plan.project_id ? 'Project context' : 'No project context'}</span>
          </div>
          <div className="agent-plan-nodes">
            {plan.topological_order.map((id, index) => {
              const node = plan.nodes.find(item => item.id === id)
              if (!node) return null
              return (
                <article className="agent-plan-node" key={node.id}>
                  <div className="agent-node-index"><span>{index + 1}</span><i /></div>
                  <div className="agent-node-content">
                    <div className="agent-node-heading"><strong>{node.title}</strong><span>{node.role}</span></div>
                    <p>{node.description}</p>
                    {node.depends_on.length > 0 && <small>Depends on: {node.depends_on.join(', ')}</small>}
                  </div>
                  <span className="agent-node-state"><CircleDot size={12} /> Planned</span>
                </article>
              )
            })}
          </div>
          <div className="agent-plan-actions">
            {plan.status === 'awaiting_approval' && <button type="button" onClick={() => updatePlan('approve')} disabled={actionLoading}>Approve plan</button>}
            {plan.status === 'approved' && !run && <button type="button" onClick={startAgents} disabled={actionLoading}><Play size={13} /> Run approved agents</button>}
            {plan.status !== 'cancelled' && !run && <button type="button" className="secondary" onClick={() => updatePlan('cancel')} disabled={actionLoading}>Cancel plan</button>}
            {run && (run.status === 'queued' || run.status === 'running') && <button type="button" className="secondary" onClick={stopAgents} disabled={actionLoading}><Square size={12} /> Stop agents</button>}
          </div>
          <div className="agent-plan-safety"><LockKeyhole size={15} /><p><strong>Scoped, read-only agents.</strong> Agents use local inference and bounded project/dependency context only. They cannot access tools, edit files, or run terminal commands. Code changes remain a separate proposal and approval workflow.</p></div>
          <details className="agent-plan-events"><summary>Plan audit history ({plan.events.length})</summary>
            {plan.events.map(event => <p key={event.id}><strong>{event.event_type}</strong> · {event.message}</p>)}
          </details>
        </section>
      )}

      {run && (
        <section className="agent-run-panel">
          <div className="agent-run-heading"><div><p className="section-kicker">SPECIALIST AGENT RUN · ATTEMPT {run.attempt}</p><h2>{run.status.toUpperCase()}</h2></div><span>{run.execution_provider} / {run.execution_model}</span></div>
          {run.error && <p className="agent-run-error">{run.error}</p>}
          {run.nodes.map(node => (
            <article className="agent-run-node" key={node.node_id}>
              <div><strong>{node.title}</strong><small>{node.role}</small></div>
              <span className={'agent-run-state state-' + node.status}>{node.status}</span>
              {node.result && <pre>{node.result}</pre>}
              {node.error && <p>{node.error}</p>}
            </article>
          ))}
          {(run.status === 'failed' || run.status === 'cancelled') && <button type="button" className="secondary-button" onClick={retryAgents} disabled={actionLoading}><RefreshCw size={12} /> Retry unsuccessful agents</button>}
          {run.status === 'succeeded' && plan?.project_id && <Link className="agent-proposals-link" to={"/agents/runs/" + run.id + "/proposals"}><Code2 size={13} /> Review code proposals</Link>}
          <details className="agent-plan-events"><summary>Execution events ({run.events.length})</summary>
            {run.events.map(event => <p key={event.id}><strong>{event.event_type}</strong>{event.node_id ? ' · ' + event.node_id : ''} · {event.message}</p>)}
          </details>
        </section>
      )}

      <section className="agent-history">
        <div className="agent-history-heading"><History size={16} /><strong>Recent plans</strong><button type="button" onClick={refreshHistory}>Refresh</button></div>
        {history.length === 0 ? <p>No saved plans yet.</p> : history.map(item => (
          <button type="button" className="agent-history-item" key={item.id} onClick={() => openPlan(item.id)}>
            <span><strong>{item.summary}</strong><small>{item.model_provider} / {item.model_name} · {item.node_count} tasks</small></span>
            <em>{item.status.replace('_', ' ')}</em>
          </button>
        ))}
      </section>

      {!plan && !error && <div className="agent-planning-note"><Sparkles size={19} /><div><strong>Local specialist agents</strong><p>Planning, project context, approval, sequential agent reports, and cancellation are connected. Agents are read-only; code edits and terminal access remain disabled.</p></div></div>}
    </section>
  )
}
