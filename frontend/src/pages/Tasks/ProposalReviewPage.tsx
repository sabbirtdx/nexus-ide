import { useEffect, useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { ArrowLeft, Check, Code2, FilePlus2, RefreshCw, ShieldCheck, X, Terminal } from 'lucide-react'
import { getTask, TaskDetail } from '../../services/tasks'
import { getAgentRun, getOrchestratorPlan, type AgentRun, type OrchestratorPlan } from '../../services/orchestrator'
import {
  applyProposal,
  approveProposal,
  CodeProposal,
  generateProposals,
  listProposals,
  rejectProposal,
  listRunProposals,
  generateRunProposals,
} from '../../services/proposals'

type DiffLine = { kind: 'context' | 'add' | 'remove'; oldLine: number | null; newLine: number | null; value: string }

function diffLines(before: string, after: string): DiffLine[] | null {
  const oldLines = before.split('\n')
  const newLines = after.split('\n')
  if (oldLines.length > 300 || newLines.length > 300) return null
  const rows = oldLines.length + 1
  const cols = newLines.length + 1
  const dp = Array.from({ length: rows }, () => new Uint16Array(cols))
  for (let i = oldLines.length - 1; i >= 0; i -= 1) {
    for (let j = newLines.length - 1; j >= 0; j -= 1) {
      dp[i][j] = oldLines[i] === newLines[j]
        ? dp[i + 1][j + 1] + 1
        : Math.max(dp[i + 1][j], dp[i][j + 1])
    }
  }
  const result: DiffLine[] = []
  let i = 0
  let j = 0
  while (i < oldLines.length || j < newLines.length) {
    if (i < oldLines.length && j < newLines.length && oldLines[i] === newLines[j]) {
      result.push({ kind: 'context', oldLine: i + 1, newLine: j + 1, value: oldLines[i] })
      i += 1
      j += 1
    } else if (i < oldLines.length && (j >= newLines.length || dp[i + 1][j] >= dp[i][j + 1])) {
      result.push({ kind: 'remove', oldLine: i + 1, newLine: null, value: oldLines[i] })
      i += 1
    } else {
      result.push({ kind: 'add', oldLine: null, newLine: j + 1, value: newLines[j] })
      j += 1
    }
  }
  return result
}

const statusLabel: Record<CodeProposal['status'], string> = {
  pending: 'Awaiting review',
  approved: 'Approved · not applied',
  applied: 'Applied',
  rejected: 'Rejected',
  conflict: 'Conflict · reload required',
}

export default function ProposalReviewPage() {
  const { taskId = '', runId = '' } = useParams()
  const [task, setTask] = useState<TaskDetail | null>(null)
  const [run, setRun] = useState<AgentRun | null>(null)
  const [plan, setPlan] = useState<OrchestratorPlan | null>(null)
  const [proposals, setProposals] = useState<CodeProposal[]>([])
  const [loading, setLoading] = useState(true)
  const [generating, setGenerating] = useState(false)
  const [busyId, setBusyId] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  async function refresh() {
    if (!taskId && !runId) return
    setError('')
    try {
      if (taskId) {
        const [taskData, proposalData] = await Promise.all([getTask(taskId), listProposals(taskId)])
        setTask(taskData)
        setRun(null)
        setPlan(null)
        setProposals(proposalData)
      } else {
        const runData = await getAgentRun(runId)
        const planData = await getOrchestratorPlan(runData.plan_id)
        const proposalData = await listRunProposals(runId)
        setTask(null)
        setRun(runData)
        setPlan(planData)
        setProposals(proposalData)
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not load proposal review.')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { void refresh() }, [taskId, runId])

  async function generate() {
    setGenerating(true)
    setError('')
    setNotice('')
    try {
      const created = taskId ? await generateProposals(taskId) : await generateRunProposals(runId)
      setProposals(current => [...current, ...created])
      setNotice(`${created.length} proposal file(s) generated. Review each change before approval.`)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Proposal generation failed.')
    } finally {
      setGenerating(false)
    }
  }

  async function act(proposalId: string, action: 'approve' | 'reject' | 'apply') {
    setBusyId(proposalId)
    setError('')
    setNotice('')
    try {
      const updated = action === 'approve'
        ? await approveProposal(proposalId)
        : action === 'reject'
          ? await rejectProposal(proposalId)
          : await applyProposal(proposalId)
      setProposals(current => current.map(item => item.id === proposalId ? updated : item))
      setNotice(action === 'approve' ? 'Proposal approved. It has not been applied yet.' : action === 'apply' ? 'Approved change applied to the local project.' : 'Proposal rejected. No file was changed.')
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Proposal action failed.')
      await refresh()
    } finally {
      setBusyId('')
    }
  }

  const canGenerate = (task?.status === 'succeeded' && Boolean(task.project_id)) || (run?.status === 'succeeded' && Boolean(plan?.project_id))
  const pendingCount = useMemo(() => proposals.filter(item => item.status === 'pending').length, [proposals])

  return (
    <section className="page-shell proposal-page">
      <div className="workspace-heading">
        <div>
          <Link to={runId ? "/agents" : "/tasks"} className="back-link"><ArrowLeft size={14} /> {runId ? "AI Agents" : "Task history"}</Link>
          <p className="section-kicker">CODE CHANGE REVIEW</p>
          <h1>{runId ? 'Agent code proposals' : 'Proposal review'}</h1>
          <p>{task?.title ?? plan?.summary ?? 'Review AI-generated changes'} · {proposals.length} file proposal(s)</p>
        </div>
        <div className="proposal-heading-actions">
          <button className="secondary-button" onClick={() => { setLoading(true); void refresh() }} disabled={loading}><RefreshCw size={14} /> Refresh</button>
          <button className="primary-button" onClick={() => void generate()} disabled={!canGenerate || generating}><Code2 size={14} /> {generating ? 'Generating…' : 'Generate proposals'}</button>
        </div>
      </div>

      {task && <div className="proposal-task-prompt"><strong>Original task</strong><p>{task.prompt}</p></div>}
      {plan && <div className="proposal-task-prompt"><strong>Original agent goal</strong><p>{plan.user_prompt}</p></div>}
      {notice && <p className="inline-notice" role="status">{notice}</p>}
      {error && <p className="inline-notice" role="alert">{error}</p>}
      {loading ? <p className="task-empty">Loading proposals…</p> : proposals.length === 0 ? (
        <div className="implementation-state proposal-empty">
          <FilePlus2 size={22} />
          <h2>No code proposals yet</h2>
          <p>Generate changes from the completed task or successful agent run. NEXUS stores them as pending proposals without modifying project files.</p>
          <button className="primary-button" onClick={() => void generate()} disabled={!canGenerate || generating}>{generating ? 'Generating…' : 'Generate code proposals'}</button>
          {!canGenerate && <small>Complete a task or successful agent run linked to a project before generating code proposals.</small>}
        </div>
      ) : (
        <>
          <div className="proposal-summary"><span><ShieldCheck size={14} /> {pendingCount} awaiting your review</span><span>Nothing is applied automatically.</span></div>
          <div className="proposal-list">
            {proposals.map(proposal => {
              const diff = diffLines(proposal.original_content, proposal.proposed_content)
              return (
                <article className="proposal-card" key={proposal.id}>
                  <header className="proposal-card-heading">
                    <div><Code2 size={15} /><strong>{proposal.path}</strong></div>
                    <span className={`proposal-status proposal-${proposal.status}`}>{statusLabel[proposal.status]}</span>
                  </header>
                  {diff ? (
                    <div className="proposal-diff" role="table" aria-label={`Diff for ${proposal.path}`}>
                      {diff.map((line, index) => (
                        <div className={`proposal-diff-line diff-${line.kind}`} key={`${proposal.id}-${index}`}>
                          <span>{line.oldLine ?? ''}</span><span>{line.newLine ?? ''}</span><code>{line.kind === 'add' ? '+' : line.kind === 'remove' ? '−' : ' '}</code><pre>{line.value || ' '}</pre>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <div className="proposal-large-diff">
                      <div><strong>Original</strong><pre>{proposal.original_content}</pre></div>
                      <div><strong>Proposed</strong><pre>{proposal.proposed_content}</pre></div>
                      <small>Large file: full original and proposed contents are available in the scrollable panes.</small>
                    </div>
                  )}
                  <footer className="proposal-card-footer">
                    <span>{proposal.original_sha256 ? 'Existing file · hash guarded' : 'New file · create only if path is still free'}</span>
                    <div>
                      {proposal.status === 'pending' && <>
                        <button className="secondary-button" onClick={() => void act(proposal.id, 'reject')} disabled={busyId === proposal.id}><X size={13} /> Reject</button>
                        <button className="primary-button" onClick={() => void act(proposal.id, 'approve')} disabled={busyId === proposal.id}><Check size={13} /> Approve</button>
                      </>}
                      {proposal.status === 'approved' && <button className="primary-button" onClick={() => void act(proposal.id, 'apply')} disabled={busyId === proposal.id}>{busyId === proposal.id ? 'Applying…' : 'Apply approved change'}</button>}
                      {proposal.status === 'applied' && <Link className="secondary-button" to={"/terminal?projectId=" + encodeURIComponent(proposal.project_id) + "&proposalId=" + encodeURIComponent(proposal.id)}><Terminal size={13} /> Verify with Terminal</Link>}
                    </div>
                  </footer>
                </article>
              )
            })}
          </div>
        </>
      )}
      <p className="workspace-safety-note">AI proposals are untrusted until reviewed. Apply requires a separate approval and verifies the original file hash. Terminal verification requires its own explicit command approval; file deletion remains unavailable.</p>
    </section>
  )
}
