import { useCallback, useEffect, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { Activity, Check, Clock3, RefreshCw, ShieldCheck, X, Code2 } from 'lucide-react'
import { approveTask, cancelTask, executeTask, listTasks, TaskRecord, TaskStatus } from '../../services/tasks'
import { generateProposals } from '../../services/proposals'

const statusLabels: Record<TaskStatus, string> = {
  awaiting_approval: 'Awaiting approval',
  queued: 'Queued · not running',
  running: 'Running',
  succeeded: 'Succeeded',
  failed: 'Failed',
  cancelled: 'Cancelled',
}

export default function TaskHistoryPage() {
  const [tasks, setTasks] = useState<TaskRecord[]>([])
  const [loading, setLoading] = useState(true)
  const [busyId, setBusyId] = useState('')
  const [error, setError] = useState('')
  const [actionNotice, setActionNotice] = useState('')
  const location = useLocation()
  const navigate = useNavigate()
  const [proposalBusyId, setProposalBusyId] = useState('')
  const notice = (location.state as { notice?: string } | null)?.notice

  const refresh = useCallback(async (signal?: AbortSignal) => {
    setError('')
    try {
      setTasks(await listTasks(signal))
    } catch (reason) {
      if (!signal?.aborted) setError(reason instanceof Error ? reason.message : 'Could not load tasks.')
    } finally {
      if (!signal?.aborted) setLoading(false)
    }
  }, [])

  useEffect(() => {
    if (!tasks.some(task => task.status === 'running')) return
    const timer = window.setInterval(() => { void refresh() }, 1500)
    return () => window.clearInterval(timer)
  }, [tasks, refresh])

  useEffect(() => {
    const controller = new AbortController()
    void refresh(controller.signal)
    return () => controller.abort()
  }, [refresh])

  async function startProposalReview(task: TaskRecord) {
    setProposalBusyId(task.id)
    setError('')
    setActionNotice('')
    try {
      await generateProposals(task.id)
      navigate(`/tasks/${task.id}/proposals`)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Code proposal generation failed.')
    } finally {
      setProposalBusyId('')
    }
  }

  async function runAction(taskId: string, action: 'approve' | 'cancel' | 'execute') {
    setBusyId(taskId)
    setError('')
    try {
      const updated = action === 'approve' ? await approveTask(taskId) : action === 'cancel' ? await cancelTask(taskId) : await executeTask(taskId)
      setTasks(current => current.map(task => task.id === taskId ? updated : task))
      setActionNotice(action === 'approve' ? 'Task approved and queued. Run it locally when ready.' : action === 'execute' ? 'Task execution started on the local model.' : 'Task cancelled.')
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Task update failed.')
      setActionNotice('')
      await refresh()
    } finally {
      setBusyId('')
    }
  }

  return (
    <section className="page-shell">
      <div className="page-heading">
        <span className="page-icon"><Activity size={21} /></span>
        <div><p className="section-kicker">MANAGEMENT</p><h1>Task History</h1><p>Approve a task, then explicitly run it using an installed local model.</p></div>
      </div>
      {notice && <p className="inline-notice" role="status">{notice}</p>}
      {actionNotice && <p className="inline-notice" role="status">{actionNotice}</p>}
      <section className="settings-panel task-history-panel">
        <div className="settings-heading">
          <div><h2>Local tasks</h2><p>{tasks.length} task{tasks.length === 1 ? '' : 's'} stored in this runtime.</p></div>
          <button className="icon-button" onClick={() => { setLoading(true); void refresh() }} aria-label="Refresh tasks" title="Refresh"><RefreshCw size={17} /></button>
        </div>
        {error && <p className="inline-notice" role="alert">{error}</p>}
        {loading ? <p className="task-empty">Loading local tasks…</p> : tasks.length === 0 ? (
          <p className="task-empty">No tasks yet. Create one from New Chat.</p>
        ) : tasks.map(task => (
          <article className="task-row" key={task.id}>
            <div className="task-row-main">
              <div className="task-row-title"><strong>{task.title}</strong><span className={`task-status status-${task.status}`}><Clock3 size={12} />{statusLabels[task.status]}</span></div>
              <p>{task.prompt}</p>
              <small>Created {new Date(task.created_at).toLocaleString()}</small>
            </div>
            <div className="task-row-actions">
              {task.status === 'awaiting_approval' && <button onClick={() => void runAction(task.id, 'approve')} disabled={busyId === task.id}><Check size={14} /> Approve</button>}
              {task.status === 'queued' && <button onClick={() => void runAction(task.id, 'execute')} disabled={busyId === task.id}><Activity size={14} /> Run locally</button>}
              {(task.status === 'awaiting_approval' || task.status === 'queued' || task.status === 'running') && <button className="secondary-action" onClick={() => void runAction(task.id, 'cancel')} disabled={busyId === task.id}><X size={14} /> Cancel</button>}
              {task.status === 'succeeded' && task.project_id && <button onClick={() => void startProposalReview(task)} disabled={proposalBusyId === task.id}><Code2 size={14} /> {proposalBusyId === task.id ? 'Generating…' : 'Review code changes'}</button>}
            </div>
            {(task.result || task.error) && <div className="task-output"><strong>{task.error ? 'Execution error' : 'Result · ' + (task.execution_provider || 'local') + ' / ' + (task.execution_model || 'model')}</strong><p>{task.error || task.result}</p></div>}
          </article>
        ))}
      </section>
      <p className="privacy-note"><ShieldCheck size={14} /> Tasks require explicit approval and a separate Run locally action. Prompts go only to an installed loopback model. This execution milestone returns text results; it does not edit project files or run terminal commands.</p>
    </section>
  )
}
