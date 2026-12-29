import { FormEvent, useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  CheckCircle2,
  Clock,
  Loader2,
  Pencil,
  Play,
  Plus,
  RefreshCw,
  ShieldCheck,
  Square,
  Trash2,
  Workflow,
  X,
} from 'lucide-react'
import { api, errorText, withQuery } from '../../services/api'
import { useProjects } from '../../hooks/useProjects'
import { Checkbox, EmptyState, ErrorNotice, JsonView, LoadingBlock, Modal, PageHeader, ProjectSelect, Section, StatusBadge } from '../../components/ui'
import { formatDate, shortId } from '../../lib/format'

type RoleInfo = { id: string; name: string }

type Schedule = { enabled: boolean; interval_minutes: number }

type WorkflowRecord = {
  id: string
  project_id: string | null
  name: string
  description: string
  step_count: number
  schedule: Schedule
  created_at: string
  updated_at: string
  steps?: Array<Record<string, unknown>>
}

type WorkflowRun = {
  id: string
  workflow_id: string
  project_id: string | null
  status: string
  context: Record<string, unknown>
  steps_state: Array<Record<string, any>>
  report: Record<string, any>
  summary: string
  error: string
  created_at: string
  started_at: string | null
  finished_at: string | null
  active: boolean
  workflow?: { id: string; name: string; step_count: number }
}

type StepType = 'agent' | 'condition' | 'approval_gate' | 'command'

type DraftStep = {
  type: StepType
  key: string
  title: string
  role: string
  instructions: string
  max_tokens: string
  rulePath: string
  operator: string
  value: string
  on_false: string
  message: string
  command: string
  timeout_seconds: string
  allow_failure: boolean
}

const STEP_TYPES: Array<{ value: StepType; label: string }> = [
  { value: 'agent', label: 'Agent task' },
  { value: 'condition', label: 'Condition' },
  { value: 'approval_gate', label: 'Approval gate' },
  { value: 'command', label: 'Sandboxed command' },
]

const OPERATORS = ['equals', 'not_equals', 'contains', 'not_contains', 'starts_with', 'ends_with', 'greater_than', 'less_than', 'exists', 'not_exists']
const VALUE_OPERATORS = new Set(['equals', 'not_equals', 'contains', 'not_contains', 'starts_with', 'ends_with', 'greater_than', 'less_than'])
const ON_FALSE_OPTIONS = ['stop', 'fail', 'continue']
const FINAL_RUN_STATUSES = ['completed', 'failed', 'cancelled']

function makeStep(index: number, type: StepType, existing: DraftStep[], role = 'architect'): DraftStep {
  let suffix = existing.length + 1
  let key = `step_${suffix}`
  while (existing.some(step => step.key === key)) {
    suffix += 1
    key = `step_${suffix}`
  }
  return {
    type,
    key,
    title: `${type.replace('_', ' ').replace(/\b\w/g, char => char.toUpperCase())} ${index}`,
    role,
    instructions: '',
    max_tokens: '1400',
    rulePath: 'last.verdict',
    operator: 'equals',
    value: 'approve',
    on_false: 'stop',
    message: '',
    command: '',
    timeout_seconds: '30',
    allow_failure: false,
  }
}

function coerceConditionValue(raw: string): unknown {
  const trimmed = raw.trim()
  if (trimmed === 'true') return true
  if (trimmed === 'false') return false
  if (/^-?\d+(\.\d+)?$/.test(trimmed)) return Number(trimmed)
  return raw
}

function stepToPayload(step: DraftStep): Record<string, unknown> {
  const base: Record<string, unknown> = { type: step.type, key: step.key.trim(), title: step.title.trim() }
  if (step.type === 'agent') {
    base.role = step.role
    base.instructions = step.instructions.trim()
    base.max_tokens = Number(step.max_tokens) || 1400
  } else if (step.type === 'condition') {
    const rule: Record<string, unknown> = {
      path: step.rulePath.trim(),
      operator: step.operator,
      on_false: step.on_false,
    }
    if (VALUE_OPERATORS.has(step.operator)) {
      rule.value = step.operator === 'greater_than' || step.operator === 'less_than' ? Number(step.value) : coerceConditionValue(step.value)
    }
    base.rule = rule
  } else if (step.type === 'approval_gate') {
    base.message = step.message.trim()
  } else {
    base.command = step.command.trim()
    base.timeout_seconds = Number(step.timeout_seconds) || 30
    base.allow_failure = step.allow_failure
    base.message = step.message.trim()
  }
  return base
}

function stepFromPayload(raw: Record<string, any>, existing: DraftStep[]): DraftStep {
  const type = (['agent', 'condition', 'approval_gate', 'command'].includes(raw.type) ? raw.type : 'agent') as StepType
  const base = makeStep(existing.length + 1, type, existing, raw.role ?? 'architect')
  const rule = raw.rule ?? {}
  return {
    ...base,
    type,
    key: raw.key ?? base.key,
    title: raw.title ?? base.title,
    role: raw.role ?? base.role,
    instructions: raw.instructions ?? '',
    max_tokens: String(raw.max_tokens ?? 1400),
    rulePath: rule.path ?? 'last.verdict',
    operator: rule.operator ?? 'equals',
    value: rule.value === undefined || rule.value === null ? '' : String(rule.value),
    on_false: rule.on_false ?? 'stop',
    message: raw.message ?? '',
    command: raw.command ?? '',
    timeout_seconds: String(raw.timeout_seconds ?? 30),
    allow_failure: Boolean(raw.allow_failure),
  }
}

function blankForm(roles: RoleInfo[]): { steps: DraftStep[] } {
  return { steps: [makeStep(1, 'agent', [], roles[0]?.id ?? 'architect')] }
}

export default function WorkflowsPage() {
  const { projects } = useProjects()
  const [roles, setRoles] = useState<RoleInfo[]>([])
  const [workflows, setWorkflows] = useState<WorkflowRecord[]>([])
  const [runs, setRuns] = useState<WorkflowRun[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  const [showBuilder, setShowBuilder] = useState(false)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [wfProjectId, setWfProjectId] = useState('')
  const [scheduleEnabled, setScheduleEnabled] = useState(false)
  const [intervalMinutes, setIntervalMinutes] = useState('60')
  const [steps, setSteps] = useState<DraftStep[]>([])
  const [formError, setFormError] = useState('')
  const [saving, setSaving] = useState(false)

  const [deleteTarget, setDeleteTarget] = useState<WorkflowRecord | null>(null)
  const [runTarget, setRunTarget] = useState<WorkflowRecord | null>(null)
  const [runContext, setRunContext] = useState('{}')
  const [runError, setRunError] = useState('')
  const [runBusy, setRunBusy] = useState(false)
  const [detail, setDetail] = useState<WorkflowRun | null>(null)
  const [actionBusy, setActionBusy] = useState('')

  const loadRuns = useCallback(async (silent = false) => {
    try {
      const data = await api.get<WorkflowRun[]>(withQuery('/workflow-runs', { limit: 50 }))
      setRuns(data)
    } catch (reason) {
      if (!silent) setError(errorText(reason, 'Could not load workflow runs.'))
    }
  }, [])

  const loadWorkflows = useCallback(async (silent = false) => {
    try {
      const data = await api.get<WorkflowRecord[]>('/workflows')
      setWorkflows(data)
    } catch (reason) {
      if (!silent) setError(errorText(reason, 'Could not load workflows.'))
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    let cancelled = false
    setLoading(true)
    Promise.all([
      api.get<WorkflowRecord[]>('/workflows', controller.signal),
      api.get<WorkflowRun[]>(withQuery('/workflow-runs', { limit: 50 }), controller.signal),
      api.get<RoleInfo[]>('/agents/roles', controller.signal),
    ])
      .then(([workflowData, runData, roleData]) => {
        if (cancelled) return
        setWorkflows(workflowData)
        setRuns(runData)
        setRoles(roleData)
      })
      .catch(reason => {
        if (cancelled || (reason instanceof DOMException && reason.name === 'AbortError')) return
        setError(errorText(reason, 'Could not load workflows.'))
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
      controller.abort()
    }
  }, [])

  useEffect(() => {
    const timer = window.setInterval(() => {
      void loadRuns(true)
      void loadWorkflows(true)
    }, 5000)
    return () => window.clearInterval(timer)
  }, [loadRuns, loadWorkflows])

  function resetBuilder() {
    const blank = blankForm(roles)
    setEditingId(null)
    setName('')
    setDescription('')
    setWfProjectId('')
    setScheduleEnabled(false)
    setIntervalMinutes('60')
    setSteps(blank.steps)
    setFormError('')
    setShowBuilder(false)
  }

  function openCreate() {
    resetBuilder()
    const blank = blankForm(roles)
    setSteps(blank.steps)
    setShowBuilder(true)
    setNotice('')
  }

  async function openEdit(workflow: WorkflowRecord) {
    setError('')
    try {
      const detailData = await api.get<WorkflowRecord>(`/workflows/${encodeURIComponent(workflow.id)}`)
      const built: DraftStep[] = []
      for (const raw of detailData.steps ?? []) {
        built.push(stepFromPayload(raw, built))
      }
      setEditingId(workflow.id)
      setName(detailData.name)
      setDescription(detailData.description)
      setWfProjectId(detailData.project_id ?? '')
      setScheduleEnabled(Boolean(detailData.schedule?.enabled))
      setIntervalMinutes(String(detailData.schedule?.interval_minutes ?? 60))
      setSteps(built.length > 0 ? built : blankForm(roles).steps)
      setFormError('')
      setShowBuilder(true)
      window.scrollTo({ top: 0, behavior: 'smooth' })
    } catch (reason) {
      setError(errorText(reason, 'Could not load workflow for editing.'))
    }
  }

  function updateStep(index: number, patch: Partial<DraftStep>) {
    setSteps(current => current.map((step, position) => (position === index ? { ...step, ...patch } : step)))
  }

  function addStep(type: StepType) {
    setSteps(current => [...current, makeStep(current.length + 1, type, current, roles[0]?.id ?? 'architect')])
  }

  function removeStep(index: number) {
    setSteps(current => current.filter((_, position) => position !== index))
  }

  function moveStep(index: number, direction: -1 | 1) {
    setSteps(current => {
      const target = index + direction
      if (target < 0 || target >= current.length) return current
      const next = [...current]
      ;[next[index], next[target]] = [next[target], next[index]]
      return next
    })
  }

  async function saveWorkflow(event: FormEvent) {
    event.preventDefault()
    if (saving) return
    setFormError('')
    if (!name.trim()) {
      setFormError('Workflow name is required.')
      return
    }
    if (steps.length === 0) {
      setFormError('Add at least one step.')
      return
    }
    if (steps.length > 30) {
      setFormError('A workflow can contain at most 30 steps.')
      return
    }
    if (name.trim().length > 120 || description.trim().length > 2000) {
      setFormError('Workflow name must be 120 characters or fewer and description 2000 characters or fewer.')
      return
    }
    const seenKeys = new Set<string>()
    for (let index = 0; index < steps.length; index += 1) {
      const step = steps[index]
      const key = step.key.trim()
      if (!/^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$/.test(key)) {
        setFormError(`Step ${index + 1}: key must start with a letter or number and use only letters, numbers, dashes, or underscores (max 40 characters).`)
        return
      }
      if (seenKeys.has(key)) {
        setFormError(`Duplicate step key: ${key}`)
        return
      }
      seenKeys.add(key)
      if (step.type === 'agent') {
        const maxTokens = Number(step.max_tokens)
        if (!wfProjectId) {
          setFormError(`Step ${index + 1}: agent steps require a project.`)
          return
        }
        if (step.instructions.trim().length < 3) {
          setFormError(`Step ${index + 1}: add instructions of at least 3 characters.`)
          return
        }
        if (!Number.isSafeInteger(maxTokens) || maxTokens < 128 || maxTokens > 8000) {
          setFormError(`Step ${index + 1}: max output tokens must be a whole number between 128 and 8000.`)
          return
        }
      } else if (step.type === 'condition') {
        if (!/^[A-Za-z0-9_.-]+$/.test(step.rulePath.trim())) {
          setFormError(`Step ${index + 1}: enter a valid condition value path.`)
          return
        }
        if (VALUE_OPERATORS.has(step.operator) && !step.value.trim()) {
          setFormError(`Step ${index + 1}: enter a value for the selected condition operator.`)
          return
        }
        if ((step.operator === 'greater_than' || step.operator === 'less_than') && !Number.isFinite(Number(step.value))) {
          setFormError(`Step ${index + 1}: numeric comparisons require a valid number.`)
          return
        }
      } else if (step.type === 'command') {
        const timeout = Number(step.timeout_seconds)
        if (!wfProjectId) {
          setFormError(`Step ${index + 1}: command steps require a project.`)
          return
        }
        if (!step.command.trim() || step.command.trim().length > 4000) {
          setFormError(`Step ${index + 1}: command must contain 1–4000 characters.`)
          return
        }
        if (!Number.isSafeInteger(timeout) || timeout < 1 || timeout > 300) {
          setFormError(`Step ${index + 1}: command timeout must be a whole number between 1 and 300 seconds.`)
          return
        }
      }
    }
    const interval = scheduleEnabled ? Number(intervalMinutes) : 60
    if (scheduleEnabled && (!Number.isInteger(interval) || interval < 5 || interval > 10080)) {
      setFormError('Schedule interval must be a whole number between 5 and 10080 minutes.')
      return
    }
    const payload = {
      name: name.trim(),
      description: description.trim(),
      project_id: wfProjectId || null,
      schedule: { enabled: scheduleEnabled, interval_minutes: interval },
      steps: steps.map(stepToPayload),
    }
    setSaving(true)
    try {
      if (editingId) {
        await api.patch(`/workflows/${encodeURIComponent(editingId)}`, payload)
        setNotice(`Workflow “${payload.name}” updated.`)
      } else {
        const created = await api.post<WorkflowRecord>('/workflows', payload)
        setNotice(`Workflow “${created.name}” created with ${created.step_count} step(s).`)
      }
      resetBuilder()
      await loadWorkflows()
    } catch (reason) {
      setFormError(errorText(reason, 'Could not save the workflow.'))
    } finally {
      setSaving(false)
    }
  }

  async function confirmDelete() {
    if (!deleteTarget) return
    setError('')
    try {
      await api.delete(`/workflows/${encodeURIComponent(deleteTarget.id)}`)
      setNotice(`Workflow “${deleteTarget.name}” deleted.`)
      setDeleteTarget(null)
      await loadWorkflows()
    } catch (reason) {
      setError(errorText(reason, 'Could not delete the workflow.'))
      setDeleteTarget(null)
    }
  }

  async function startRun(event?: { preventDefault: () => void }) {
    event?.preventDefault()
    if (!runTarget || runBusy) return
    let context: Record<string, unknown>
    try {
      const parsed: unknown = JSON.parse(runContext.trim() || '{}')
      if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
        throw new Error('Context must be a JSON object.')
      }
      context = parsed as Record<string, unknown>
    } catch (reason) {
      setRunError(reason instanceof Error ? reason.message : 'Context must be valid JSON.')
      return
    }
    setRunBusy(true)
    setRunError('')
    try {
      const run = await api.post<WorkflowRun>(`/workflows/${encodeURIComponent(runTarget.id)}/run`, { context })
      setRunTarget(null)
      setNotice(`Workflow run ${run.id} started. Track steps below; approval gates pause the run until approved.`)
      await loadRuns()
      const full = await api.get<WorkflowRun>(`/workflow-runs/${encodeURIComponent(run.id)}`)
      setDetail(full)
    } catch (reason) {
      setRunError(errorText(reason, 'Could not start the workflow.'))
    } finally {
      setRunBusy(false)
    }
  }

  async function refreshDetail(runId: string) {
    try {
      const fresh = await api.get<WorkflowRun>(`/workflow-runs/${encodeURIComponent(runId)}`)
      setDetail(current => (current && current.id === runId ? fresh : current))
    } catch {
      // Polling is best-effort.
    }
  }

  useEffect(() => {
    if (!detail) return
    if (FINAL_RUN_STATUSES.includes(detail.status)) return
    const timer = window.setInterval(() => void refreshDetail(detail.id), 3500)
    return () => window.clearInterval(timer)
  }, [detail])

  async function cancelRun(runId: string) {
    setActionBusy('cancel')
    setError('')
    try {
      const updated = await api.post<WorkflowRun>(`/workflow-runs/${encodeURIComponent(runId)}/cancel`)
      setDetail(updated)
      setNotice('Workflow run cancelled. No further steps will execute.')
      await loadRuns()
    } catch (reason) {
      setError(errorText(reason, 'Could not cancel the workflow run.'))
    } finally {
      setActionBusy('')
    }
  }

  async function resumeRun(runId: string) {
    setActionBusy('resume')
    setError('')
    try {
      const updated = await api.post<WorkflowRun>(`/workflow-runs/${encodeURIComponent(runId)}/resume`, {})
      setDetail(updated)
      setNotice('Checked approval gates. Approved gates resume execution; pending gates keep the run paused.')
      await loadRuns()
    } catch (reason) {
      setError(errorText(reason, 'Could not resume the workflow run.'))
    } finally {
      setActionBusy('')
    }
  }

  const projectNames = new Map(projects.map(project => [project.id, project.name]))
  const workflowNames = new Map(workflows.map(workflow => [workflow.id, workflow.name]))

  return (
    <section className="page-shell">
      <PageHeader
        icon={<Workflow size={21} />}
        title="Workflows"
        description="Compose reusable agent, condition, approval-gate, and command steps. Runs persist step state, pause at approval gates, and can run on an interval schedule while the runtime is running."
        actions={
          <>
            <button className="ghost-button small-button" onClick={() => { void loadWorkflows(); void loadRuns() }}>
              <RefreshCw size={13} /> Refresh
            </button>
            <button className="primary-button small-button" onClick={openCreate}>
              <Plus size={14} /> New workflow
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

      {showBuilder && (
        <form className="panel builder-panel" onSubmit={saveWorkflow}>
          <div className="panel-head">
            <div>
              <h2>{editingId ? 'Edit workflow' : 'New workflow'}</h2>
              <p>
                Steps run in order. Agent steps call the routed model runtime and can only propose file changes. Command steps require the bubblewrap
                sandbox and still require approval.
              </p>
            </div>
            <button type="button" className="icon-button" onClick={resetBuilder} aria-label="Close builder">
              <X size={16} />
            </button>
          </div>
          <div className="panel-body">
            {formError && (
              <div className="notice notice-error" role="alert">
                <AlertTriangle size={15} /> <span>{formError}</span>
              </div>
            )}
            <div className="form-grid two-col">
              <label className="form-field">
                <span>Workflow name</span>
                <input className="input" value={name} onChange={event => setName(event.target.value)} maxLength={120} placeholder="Review changed files" />
              </label>
              <ProjectSelect projects={projects} value={wfProjectId} onChange={setWfProjectId} allowNone label="Project (required for agent and command steps)" />
              <label className="form-field span-2">
                <span>Description</span>
                <textarea className="textarea" rows={2} value={description} onChange={event => setDescription(event.target.value)} maxLength={2000} />
              </label>
              <div className="form-field">
                <Checkbox checked={scheduleEnabled} onChange={setScheduleEnabled} label="Run automatically on an interval while the runtime is running" />
                <p className="field-hint">Scheduled runs use an empty context. Overlapping runs of the same workflow are skipped.</p>
              </div>
              <label className="form-field">
                <span>Interval (minutes, 5–10080)</span>
                <input
                  className="input"
                  type="number"
                  min={5}
                  max={10080}
                  step={1}
                  required
                  value={intervalMinutes}
                  onChange={event => setIntervalMinutes(event.target.value)}
                  disabled={!scheduleEnabled}
                />
              </label>
            </div>

            <div className="step-builder">
              <div className="step-builder-head">
                <h3>Steps ({steps.length}/30)</h3>
                <div className="row-actions wrap">
                  {STEP_TYPES.map(item => (
                    <button
                      key={item.value}
                      type="button"
                      className="ghost-button small-button"
                      onClick={() => addStep(item.value)}
                      disabled={steps.length >= 30}
                    >
                      <Plus size={12} /> {item.label}
                    </button>
                  ))}
                </div>
              </div>
              {steps.map((step, index) => (
                <article className="step-editor" key={`${index}-${step.key}`}>
                  <div className="step-editor-head">
                    <strong>Step {index + 1}</strong>
                    <div className="row-actions">
                      <button type="button" className="icon-button" onClick={() => moveStep(index, -1)} disabled={index === 0} aria-label="Move step up">
                        <ArrowUp size={14} />
                      </button>
                      <button type="button" className="icon-button" onClick={() => moveStep(index, 1)} disabled={index === steps.length - 1} aria-label="Move step down">
                        <ArrowDown size={14} />
                      </button>
                      <button type="button" className="icon-button" onClick={() => removeStep(index)} disabled={steps.length <= 1} aria-label="Remove step">
                        <Trash2 size={14} />
                      </button>
                    </div>
                  </div>
                  <div className="form-grid three-col">
                    <label className="form-field">
                      <span>Type</span>
                      <select
                        className="select"
                        value={step.type}
                        onChange={event => updateStep(index, { type: event.target.value as StepType })}
                      >
                        {STEP_TYPES.map(item => (
                          <option key={item.value} value={item.value}>
                            {item.label}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label className="form-field">
                      <span>Key (results reference: {step.key})</span>
                      <input
                        className="input mono"
                        value={step.key}
                        onChange={event => updateStep(index, { key: event.target.value })}
                        maxLength={40}
                        pattern="[A-Za-z0-9][A-Za-z0-9_-]*"
                      />
                    </label>
                    <label className="form-field">
                      <span>Title</span>
                      <input className="input" value={step.title} onChange={event => updateStep(index, { title: event.target.value })} maxLength={160} />
                    </label>
                  </div>

                  {step.type === 'agent' && (
                    <div className="form-grid three-col">
                      <label className="form-field">
                        <span>Agent role</span>
                        <select className="select" value={step.role} onChange={event => updateStep(index, { role: event.target.value })}>
                          {roles.map(role => (
                            <option key={role.id} value={role.id}>
                              {role.name}
                            </option>
                          ))}
                        </select>
                      </label>
                      <label className="form-field">
                        <span>Max output tokens</span>
                        <input
                          className="input"
                          type="number"
                          min={128}
                          max={8000}
                          step={1}
                          value={step.max_tokens}
                          onChange={event => updateStep(index, { max_tokens: event.target.value })}
                        />
                      </label>
                      <label className="form-field span-3">
                        <span>Instructions</span>
                        <textarea
                          className="textarea"
                          rows={3}
                          value={step.instructions}
                          onChange={event => updateStep(index, { instructions: event.target.value })}
                          placeholder="What should this agent do? Reference run context with {{context.field}} if useful."
                          maxLength={8000}
                        />
                      </label>
                    </div>
                  )}

                  {step.type === 'condition' && (
                    <div className="form-grid four-col">
                      <label className="form-field">
                        <span>Value path</span>
                        <input
                          className="input mono"
                          value={step.rulePath}
                          onChange={event => updateStep(index, { rulePath: event.target.value })}
                          placeholder="last.verdict"
                        />
                        <small className="field-hint">Examples: last.verdict, steps.review.status, context.env</small>
                      </label>
                      <label className="form-field">
                        <span>Operator</span>
                        <select className="select" value={step.operator} onChange={event => updateStep(index, { operator: event.target.value })}>
                          {OPERATORS.map(operator => (
                            <option key={operator} value={operator}>
                              {operator.replace('_', ' ')}
                            </option>
                          ))}
                        </select>
                      </label>
                      <label className="form-field">
                        <span>Compare value</span>
                        <input
                          className="input mono"
                          value={step.value}
                          onChange={event => updateStep(index, { value: event.target.value })}
                          disabled={!VALUE_OPERATORS.has(step.operator)}
                          placeholder={VALUE_OPERATORS.has(step.operator) ? 'approve' : 'not used'}
                        />
                      </label>
                      <label className="form-field">
                        <span>If false</span>
                        <select className="select" value={step.on_false} onChange={event => updateStep(index, { on_false: event.target.value })}>
                          {ON_FALSE_OPTIONS.map(option => (
                            <option key={option} value={option}>
                              {option === 'stop' ? 'Stop run as completed' : option === 'fail' ? 'Fail run' : 'Continue to next step'}
                            </option>
                          ))}
                        </select>
                      </label>
                    </div>
                  )}

                  {step.type === 'approval_gate' && (
                    <label className="form-field">
                      <span>Message shown to the approver</span>
                      <input
                        className="input"
                        value={step.message}
                        onChange={event => updateStep(index, { message: event.target.value })}
                        placeholder="Approve continuing to the next step."
                        maxLength={500}
                      />
                    </label>
                  )}

                  {step.type === 'command' && (
                    <div className="form-grid two-col">
                      <label className="form-field span-2">
                        <span>Command (requires bubblewrap sandbox and approval)</span>
                        <textarea
                          className="textarea mono"
                          rows={2}
                          value={step.command}
                          onChange={event => updateStep(index, { command: event.target.value })}
                          placeholder="python3 -m pytest -q"
                          maxLength={4000}
                          spellCheck={false}
                        />
                      </label>
                      <label className="form-field">
                        <span>Timeout (seconds, 1–300)</span>
                        <input
                          className="input"
                          type="number"
                          min={1}
                          max={300}
                          step={1}
                          value={step.timeout_seconds}
                          onChange={event => updateStep(index, { timeout_seconds: event.target.value })}
                        />
                      </label>
                      <div className="form-field">
                        <Checkbox checked={step.allow_failure} onChange={value => updateStep(index, { allow_failure: value })} label="Allow non-zero exit without failing the run" />
                        <input
                          className="input"
                          value={step.message}
                          onChange={event => updateStep(index, { message: event.target.value })}
                          placeholder="Reason shown for command approval"
                          maxLength={500}
                        />
                      </div>
                    </div>
                  )}
                </article>
              ))}
            </div>

            <div className="form-actions">
              <button type="button" className="ghost-button" onClick={resetBuilder} disabled={saving}>
                Cancel
              </button>
              <button type="submit" className="primary-button" disabled={saving}>
                {saving ? <Loader2 size={14} className="spin" /> : <CheckCircle2 size={14} />} {editingId ? 'Save workflow' : 'Create workflow'}
              </button>
            </div>
          </div>
        </form>
      )}

      <Section
        title="Saved workflows"
        description="Reusable definitions. Agent and command steps need an assigned project; workflows without a project can still use approval gates and conditions."
      >
        {loading && workflows.length === 0 ? (
          <LoadingBlock label="Loading workflows…" />
        ) : workflows.length === 0 ? (
          <EmptyState icon={<Workflow size={20} />} title="No workflows yet" action={<button className="primary-button small-button" onClick={openCreate}><Plus size={14} /> New workflow</button>}>
            Create a workflow to chain specialist agents, condition checks, approval gates, and sandboxed commands.
          </EmptyState>
        ) : (
          <div className="card-grid">
            {workflows.map(workflow => (
              <article className="mini-card workflow-card" key={workflow.id}>
                <div className="mini-card-head">
                  <strong>{workflow.name}</strong>
                  <span className="badge badge-neutral">{workflow.step_count} STEP{workflow.step_count === 1 ? '' : 'S'}</span>
                </div>
                <p>{workflow.description || 'No description.'}</p>
                <div className="chip-wrap compact">
                  <span className="chip">{workflow.project_id ? projectNames.get(workflow.project_id) ?? shortId(workflow.project_id) : 'No project'}</span>
                  <span className="chip">
                    {workflow.schedule?.enabled ? `Every ${workflow.schedule.interval_minutes} min` : 'Manual only'}
                  </span>
                  <span className="chip">Updated {formatDate(workflow.updated_at)}</span>
                </div>
                <div className="form-actions">
                  <button className="primary-button small-button" onClick={() => { setRunTarget(workflow); setRunContext('{}'); setRunError('') }}>
                    <Play size={13} /> Run
                  </button>
                  <button className="ghost-button small-button" onClick={() => void openEdit(workflow)}>
                    <Pencil size={13} /> Edit
                  </button>
                  <button className="ghost-button small-button" onClick={() => setDeleteTarget(workflow)}>
                    <Trash2 size={13} /> Delete
                  </button>
                </div>
              </article>
            ))}
          </div>
        )}
      </Section>

      <Section
        title="Workflow runs"
        description="Recent executions. Runs pause at approval gates and are resumed automatically by the runtime poller once the gate approval is approved."
        actions={
          <button className="ghost-button small-button" onClick={() => void loadRuns()}>
            <RefreshCw size={13} /> Refresh runs
          </button>
        }
      >
        {runs.length === 0 ? (
          <p className="field-hint">No workflow runs yet.</p>
        ) : (
          <div className="list-stack">
            {runs.map(run => {
              const summary = run.report?.summary || run.summary || run.error
              return (
                <article className="list-row" key={run.id}>
                  <div className="list-row-main">
                    <div className="list-row-title">
                      <strong>{workflowNames.get(run.workflow_id) ?? run.workflow?.name ?? shortId(run.workflow_id)}</strong>
                      <StatusBadge status={run.status} />
                      <span className="mono field-hint">{shortId(run.id)}</span>
                    </div>
                    <p className="list-row-sub">
                      {run.project_id ? projectNames.get(run.project_id) ?? shortId(run.project_id) : 'No project'} · Started {formatDate(run.created_at)}
                      {run.finished_at ? ` · Finished ${formatDate(run.finished_at)}` : ''}
                    </p>
                    {summary && <p className="list-row-snippet">{summary}</p>}
                  </div>
                  <div className="row-actions">
                    <button
                      className="secondary-button small-button"
                      onClick={async () => {
                        try {
                          setDetail(await api.get<WorkflowRun>(`/workflow-runs/${encodeURIComponent(run.id)}`))
                        } catch (reason) {
                          setError(errorText(reason, 'Could not load the workflow run.'))
                        }
                      }}
                    >
                      Inspect
                    </button>
                    {!FINAL_RUN_STATUSES.includes(run.status) && (
                      <button className="ghost-button small-button" onClick={() => void cancelRun(run.id)} disabled={actionBusy === 'cancel'}>
                        <Square size={12} /> Cancel
                      </button>
                    )}
                  </div>
                </article>
              )
            })}
          </div>
        )}
      </Section>

      {deleteTarget && (
        <Modal
          title="Delete workflow"
          subtitle="The workflow definition is removed. Existing workflow runs and their reports remain in history."
          onClose={() => setDeleteTarget(null)}
          footer={
            <>
              <button className="ghost-button" onClick={() => setDeleteTarget(null)}>
                Cancel
              </button>
              <button className="primary-button" onClick={() => void confirmDelete()}>
                Delete workflow
              </button>
            </>
          }
        >
          <p className="modal-text">
            Delete “{deleteTarget.name}”? Scheduled runs for this workflow will stop being created. The backend refuses deletion while active runs exist.
          </p>
        </Modal>
      )}

      {runTarget && (
        <Modal
          title={`Run “${runTarget.name}”`}
          subtitle="Context is available to steps as {{context.key}}. Leave as {} when no extra input is needed."
          onClose={() => setRunTarget(null)}
          footer={
            <>
              <button className="ghost-button" onClick={() => setRunTarget(null)} disabled={runBusy}>
                Cancel
              </button>
              <button className="primary-button" onClick={event => void startRun(event)} disabled={runBusy}>
                {runBusy ? <Loader2 size={14} className="spin" /> : <Play size={14} />} Start run
              </button>
            </>
          }
        >
          {runError && (
            <div className="notice notice-error" role="alert">
              <span>{runError}</span>
            </div>
          )}
          <label className="form-field">
            <span>Run context (JSON object)</span>
            <textarea className="textarea mono" rows={6} value={runContext} onChange={event => setRunContext(event.target.value)} spellCheck={false} />
          </label>
          <p className="field-hint">At most 3 workflow runs can be active at once. Global emergency stop blocks new runs.</p>
        </Modal>
      )}

      {detail && (
        <Modal
          title={`Workflow run ${shortId(detail.id)}`}
          subtitle={`${detail.workflow?.name ?? workflowNames.get(detail.workflow_id) ?? detail.workflow_id} · started ${formatDate(detail.created_at)}`}
          onClose={() => setDetail(null)}
          wide
          footer={
            <>
              {!FINAL_RUN_STATUSES.includes(detail.status) && (
                <button className="ghost-button" onClick={() => void cancelRun(detail.id)} disabled={Boolean(actionBusy)}>
                  {actionBusy === 'cancel' ? <Loader2 size={14} className="spin" /> : <Square size={14} />} Cancel run
                </button>
              )}
              {(detail.status === 'awaiting_approval' || detail.status === 'running' || detail.status === 'queued') && (
                <button className="secondary-button" onClick={() => void resumeRun(detail.id)} disabled={Boolean(actionBusy)}>
                  {actionBusy === 'resume' ? <Loader2 size={14} className="spin" /> : <ShieldCheck size={14} />} Check approval gates
                </button>
              )}
              <button className="primary-button" onClick={() => setDetail(null)}>
                Close
              </button>
            </>
          }
        >
          <div className="detail-stack">
            <div className="detail-top">
              <StatusBadge status={detail.status} />
              {detail.active && <span className="badge badge-unverified">EXECUTING</span>}
              {detail.project_id && (
                <Link className="ghost-button small-button" to={`/workspace?project=${encodeURIComponent(detail.project_id)}&tab=proposals`} onClick={() => setDetail(null)}>
                  Open proposals
                </Link>
              )}
              <button className="ghost-button small-button" onClick={() => void refreshDetail(detail.id)}>
                <RefreshCw size={12} /> Refresh
              </button>
            </div>
            {detail.error && (
              <div className="notice notice-error">
                <span>{detail.error}</span>
              </div>
            )}
            {detail.report?.summary && <p className="modal-text">{detail.report.summary}</p>}
            {detail.status === 'awaiting_approval' && (
              <div className="notice notice-warn">
                <AlertTriangle size={15} />
                <span>
                  This run is paused at an approval gate. Approve the pending workflow approval in Security Center, then press “Check approval gates”
                  (the scheduler also polls every few seconds and resumes automatically).
                </span>
              </div>
            )}
            <div className="step-state-list">
              {detail.steps_state.map((stepState, index) => {
                const output = stepState.output ?? {}
                const approvalId = output.approval_id
                const proposalId = output.proposal_id
                return (
                  <article className={`step-state status-${String(stepState.status ?? 'pending')}`} key={`${stepState.key ?? index}`}>
                    <div className="step-state-head">
                      <strong>
                        {index + 1}. {stepState.title || stepState.key}
                      </strong>
                      <span className="badge badge-neutral">{stepState.step_type || stepState.type || 'step'}</span>
                      <StatusBadge status={String(stepState.status ?? 'pending')} />
                      {stepState.attempts ? <span className="chip">attempts {stepState.attempts}</span> : null}
                    </div>
                    {stepState.error && <p className="error-text">{stepState.error}</p>}
                    {output.summary && <p className="step-summary">{output.summary}</p>}
                    {output.verdict && <p className="field-hint">Verdict: {String(output.verdict)}</p>}
                    <div className="row-actions wrap">
                      {approvalId && (
                        <Link className="chip" to="/security" onClick={() => setDetail(null)}>
                          gate approval {shortId(String(approvalId))} — review in Security Center
                        </Link>
                      )}
                      {proposalId && detail.project_id && (
                        <Link
                          className="chip"
                          to={`/workspace?project=${encodeURIComponent(detail.project_id)}&tab=proposals&proposal=${encodeURIComponent(String(proposalId))}`}
                          onClick={() => setDetail(null)}
                        >
                          review proposal {shortId(String(proposalId))}
                        </Link>
                      )}
                      {output.command && <code className="command-preview">{String(output.command)}</code>}
                    </div>
                    {(output.stdout || output.stderr) && (
                      <details className="details-block">
                        <summary>Command output</summary>
                        <div className="output-grid">
                          <div>
                            <h4>stdout</h4>
                            <pre className="code-block">{String(output.stdout || '(empty)')}</pre>
                          </div>
                          <div>
                            <h4>stderr</h4>
                            <pre className="code-block">{String(output.stderr || '(empty)')}</pre>
                          </div>
                        </div>
                      </details>
                    )}
                    {output && Object.keys(output).length > 0 && (
                      <details className="details-block">
                        <summary>Raw step output</summary>
                        <JsonView value={output} maxHeight={220} />
                      </details>
                    )}
                  </article>
                )
              })}
            </div>
            {detail.report && Object.keys(detail.report).length > 0 && (
              <details className="details-block">
                <summary>Run report</summary>
                <JsonView value={detail.report} maxHeight={260} />
              </details>
            )}
            <p className="field-hint">
              <Clock size={12} /> Runs execute sequentially in the runtime. A crash does not auto-resume in-flight runs; inspect stale runs and start
              again if needed.
            </p>
          </div>
        </Modal>
      )}
    </section>
  )
}
