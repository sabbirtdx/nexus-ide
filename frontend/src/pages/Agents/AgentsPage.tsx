import { useEffect, useState, type FormEvent } from 'react'
import { Bot, CheckCircle2, CircleDot, GitBranch, LockKeyhole, LoaderCircle, Sparkles, History } from 'lucide-react'
import {
  approveOrchestratorPlan, cancelOrchestratorPlan, createOrchestratorPlan,
  getOrchestratorPlan, listOrchestratorPlans,
  type OrchestratorPlan, type PlanSummary,
} from '../../services/orchestrator'

export default function AgentsPage() {
  const [prompt, setPrompt] = useState('')
  const [plan, setPlan] = useState<OrchestratorPlan | null>(null)
  const [history, setHistory] = useState<PlanSummary[]>([])
  const [loading, setLoading] = useState(false)
  const [actionLoading, setActionLoading] = useState(false)
  const [error, setError] = useState('')

  async function refreshHistory() {
    try { setHistory(await listOrchestratorPlans()) } catch { /* The planner remains usable if history is unavailable. */ }
  }

  useEffect(() => {
    let active = true
    listOrchestratorPlans().then(items => { if (active) setHistory(items) }).catch(() => {})
    return () => { active = false }
  }, [])

  async function handlePlan(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!prompt.trim() || loading) return
    setLoading(true)
    setError('')
    setPlan(null)
    try {
      const created = await createOrchestratorPlan(prompt.trim())
      setPlan(created)
      await refreshHistory()
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not create a local plan.')
    } finally {
      setLoading(false)
    }
  }

  async function openPlan(id: string) {
    setError('')
    try { setPlan(await getOrchestratorPlan(id)) }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not load this plan.') }
  }

  async function updatePlan(action: 'approve' | 'cancel') {
    if (!plan || actionLoading) return
    setActionLoading(true)
    setError('')
    try {
      const updated = action === 'approve'
        ? await approveOrchestratorPlan(plan.id)
        : await cancelOrchestratorPlan(plan.id)
      setPlan(updated)
      await refreshHistory()
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Plan action failed.')
    } finally {
      setActionLoading(false)
    }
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
        <div className="agent-plan-footer">
          <span>Local model only · Up to 12 tasks · No files changed</span>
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
            <span><LockKeyhole size={13} /> Read-only plan</span>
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
            {plan.status === 'awaiting_approval' && <button type="button" onClick={() => updatePlan('approve')} disabled={actionLoading}>Approve for future execution</button>}
            {plan.status !== 'cancelled' && <button type="button" className="secondary" onClick={() => updatePlan('cancel')} disabled={actionLoading}>Cancel plan</button>}
          </div>
          <div className="agent-plan-safety"><LockKeyhole size={15} /><p><strong>Execution is disabled.</strong> Approval records consent only. It has not started agents, edited files, or run commands. A separate execution stage is not implemented.</p></div>
          <details className="agent-plan-events"><summary>Plan audit history ({plan.events.length})</summary>
            {plan.events.map(event => <p key={event.id}><strong>{event.event_type}</strong> · {event.message}</p>)}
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

      {!plan && !error && <div className="agent-planning-note"><Sparkles size={19} /><div><strong>Planning foundation</strong><p>Specialist roles and task dependencies are prepared here. Actual agent execution, file writes, and terminal access are not enabled yet.</p></div></div>}
    </section>
  )
}
