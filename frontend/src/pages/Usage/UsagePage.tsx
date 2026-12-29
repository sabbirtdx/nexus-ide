import { FormEvent, useCallback, useEffect, useMemo, useState } from 'react'
import { CheckCircle2, Database, Loader2, Pencil, Plus, RefreshCw, Trash2, X } from 'lucide-react'
import { api, errorText, withQuery } from '../../services/api'
import { useProjects } from '../../hooks/useProjects'
import { EmptyState, ErrorNotice, LoadingBlock, PageHeader, ProjectSelect, Section, StatusBadge } from '../../components/ui'
import { formatDate, shortId } from '../../lib/format'

type UsageTotals = {
  calls: number
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  estimated_token_calls: number
  cost_usd: number
  cost_note: string
}

type ProviderModelUsage = {
  provider_id: string
  model: string
  calls: number
  total_tokens: number
  cost_usd: number
}

type KindUsage = { kind: string; calls: number; total_tokens: number }

type DayUsage = { day: string; calls: number; total_tokens: number; cost_usd: number }

type UsageEvent = {
  id: number
  project_id: string | null
  provider_id: string
  model: string
  kind: string
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  tokens_estimated: boolean
  cost_usd: number
  cost_estimated: boolean
  reference_id: string | null
  created_at: string
}

type UsageSummary = {
  project_id: string | null
  totals: UsageTotals
  by_provider_model: ProviderModelUsage[]
  by_kind: KindUsage[]
  by_day: DayUsage[]
  recent: UsageEvent[]
}

type Budget = {
  scope: 'global' | 'project' | 'task'
  scope_id: string
  limit_usd: number | null
  limit_tokens: number | null
  updated_at: string | null
}

type BudgetCheck = {
  scope: string
  scope_id: string
  limit_usd: number | null
  spent_usd: number
  limit_tokens: number | null
  spent_tokens: number
}

type BudgetStatus = {
  allowed: boolean
  reason: string
  remaining_usd: number | null
  checks: BudgetCheck[]
}

function formatUsd(value?: number | null): string {
  if (value === undefined || value === null) return '—'
  if (value === 0) return '$0.00'
  if (Math.abs(value) < 0.01) return `$${value.toFixed(6)}`
  return `$${value.toFixed(4)}`
}

function formatNumber(value?: number | null): string {
  if (value === undefined || value === null) return '—'
  return Number(value).toLocaleString()
}

export default function UsagePage() {
  const { projects } = useProjects()
  const [projectFilter, setProjectFilter] = useState('')
  const [summary, setSummary] = useState<UsageSummary | null>(null)
  const [budgets, setBudgets] = useState<Budget[]>([])
  const [budgetCheck, setBudgetCheck] = useState<BudgetStatus | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [checkLoading, setCheckLoading] = useState(false)

  const [scope, setScope] = useState<'global' | 'project' | 'task'>('global')
  const [scopeId, setScopeId] = useState('global')
  const [limitUsd, setLimitUsd] = useState('')
  const [limitTokens, setLimitTokens] = useState('')
  const [editingKey, setEditingKey] = useState('')
  const [budgetBusy, setBudgetBusy] = useState('')
  const [budgetError, setBudgetError] = useState('')

  const projectNames = useMemo(() => new Map(projects.map(project => [project.id, project.name])), [projects])

  const loadUsage = useCallback(
    async (silent = false) => {
      if (!silent) setLoading(true)
      try {
        const data = await api.get<UsageSummary>(withQuery('/usage', { project_id: projectFilter || undefined }))
        setSummary(data)
        if (!silent) setError('')
      } catch (reason) {
        setError(errorText(reason, 'Could not load usage data.'))
      } finally {
        if (!silent) setLoading(false)
      }
    },
    [projectFilter],
  )

  const loadBudgets = useCallback(async () => {
    try {
      const data = await api.get<{ budgets: Budget[] }>('/usage/budgets')
      setBudgets(data.budgets)
    } catch (reason) {
      setError(errorText(reason, 'Could not load budgets.'))
    }
  }, [])

  const loadCheck = useCallback(async () => {
    setCheckLoading(true)
    try {
      const data = await api.get<BudgetStatus>(withQuery('/usage/check', { project_id: projectFilter || undefined }))
      setBudgetCheck(data)
    } catch (reason) {
      setBudgetError(errorText(reason, 'Could not evaluate budgets.'))
    } finally {
      setCheckLoading(false)
    }
  }, [projectFilter])

  useEffect(() => {
    void loadUsage()
    void loadBudgets()
    void loadCheck()
  }, [loadUsage, loadBudgets, loadCheck])

  function changeFilter(next: string) {
    setProjectFilter(next)
    setNotice('')
  }

  function changeScope(next: 'global' | 'project' | 'task') {
    setScope(next)
    setScopeId(next === 'global' ? 'global' : next === 'project' ? projectFilter || projects[0]?.id || '' : '')
  }

  function startEdit(budget: Budget) {
    setScope(budget.scope)
    setScopeId(budget.scope === 'global' ? 'global' : budget.scope_id)
    setLimitUsd(budget.limit_usd === null ? '' : String(budget.limit_usd))
    setLimitTokens(budget.limit_tokens === null ? '' : String(budget.limit_tokens))
    setEditingKey(`${budget.scope}:${budget.scope_id}`)
    setBudgetError('')
  }

  function resetForm() {
    setEditingKey('')
    setLimitUsd('')
    setLimitTokens('')
    setBudgetError('')
    setScope('global')
    setScopeId('global')
  }

  async function saveBudget(event: FormEvent) {
    event.preventDefault()
    if (budgetBusy) return
    setBudgetError('')
    const effectiveScopeId = scope === 'global' ? 'global' : scopeId.trim()
    if (scope !== 'global' && !effectiveScopeId) {
      setBudgetError(scope === 'project' ? 'Choose a project for this budget.' : 'Enter a task id for this budget.')
      return
    }
    if (effectiveScopeId.length > 120) {
      setBudgetError('Budget scope identifier must be 120 characters or fewer.')
      return
    }
    const usdText = limitUsd.trim()
    const tokensText = limitTokens.trim()
    const usd = usdText === '' ? null : Number(usdText)
    const tokens = tokensText === '' ? null : Number(tokensText)
    if (usd === null && tokens === null) {
      setBudgetError('Provide a USD limit, a token limit, or both.')
      return
    }
    if (usd !== null && (!Number.isFinite(usd) || usd < 0 || usd > 1_000_000)) {
      setBudgetError('USD limit must be between 0 and 1,000,000.')
      return
    }
    if (tokens !== null && (!Number.isSafeInteger(tokens) || tokens < 0 || tokens > 10_000_000_000)) {
      setBudgetError('Token limit must be a whole number between 0 and 10,000,000,000.')
      return
    }
    setBudgetBusy('save')
    try {
      await api.put<Budget>('/usage/budgets', {
        scope,
        scope_id: effectiveScopeId,
        limit_usd: usd,
        limit_tokens: tokens,
      })
      setNotice(`Budget saved for ${scope}${scope === 'global' ? '' : ` ${effectiveScopeId}`}. New model calls are checked against it.`)
      resetForm()
      await loadBudgets()
      await loadCheck()
    } catch (reason) {
      setBudgetError(errorText(reason, 'Could not save the budget.'))
    } finally {
      setBudgetBusy('')
    }
  }

  async function removeBudget(budget: Budget) {
    if (budgetBusy) return
    setBudgetBusy(`delete-${budget.scope}-${budget.scope_id}`)
    setBudgetError('')
    setNotice('')
    try {
      await api.delete(withQuery('/usage/budgets', { scope: budget.scope, scope_id: budget.scope_id === 'global' ? 'global' : budget.scope_id }))
      setNotice(`Removed ${budget.scope} budget${budget.scope === 'global' ? '' : ` for ${budget.scope_id}`}.`)
      await loadBudgets()
      await loadCheck()
    } catch (reason) {
      setBudgetError(errorText(reason, 'Could not remove the budget.'))
    } finally {
      setBudgetBusy('')
    }
  }

  const totals = summary?.totals
  const maxProviderTokens = Math.max(1, ...(summary?.by_provider_model ?? []).map(item => item.total_tokens))
  const maxDayTokens = Math.max(1, ...(summary?.by_day ?? []).map(item => item.total_tokens))
  const projectLabel = (id?: string | null) => (id ? projectNames.get(id) ?? shortId(id) : 'No project')

  return (
    <section className="page-shell">
      <PageHeader
        icon={<Database size={21} />}
        kicker="USAGE & BUDGETS"
        title="Usage & Budget"
        description="Measured token usage and estimated costs per provider, model, project, and day. Costs are estimates from discovered pricing; providers do not report billed amounts."
        actions={
          <button
            className="ghost-button small-button"
            onClick={() => {
              void loadUsage()
              void loadBudgets()
              void loadCheck()
            }}
            disabled={loading}
          >
            <RefreshCw size={13} /> Refresh
          </button>
        }
      />

      <div className="panel toolbar-panel">
        <div className="toolbar-row">
          <ProjectSelect projects={projects} value={projectFilter} onChange={changeFilter} allowAll label="Usage scope" />
          <span className="field-hint toolbar-note">
            Filters the summary below to one project. Usage is recorded for every routed model call, including autonomous runs and workflows.
          </span>
        </div>
      </div>

      {error && <ErrorNotice message={error} />}
      {notice && (
        <div className="notice notice-ok" role="status">
          <CheckCircle2 size={15} /> <span>{notice}</span>
        </div>
      )}

      {loading && !summary ? (
        <LoadingBlock label="Loading usage summary…" />
      ) : summary && totals ? (
        <>
          <div className="stat-grid">
            <div className="stat-card">
              <span>Model calls</span>
              <strong>{formatNumber(totals.calls)}</strong>
              <small>Recorded usage events</small>
            </div>
            <div className="stat-card">
              <span>Total tokens</span>
              <strong>{formatNumber(totals.total_tokens)}</strong>
              <small>
                {formatNumber(totals.prompt_tokens)} prompt · {formatNumber(totals.completion_tokens)} completion
              </small>
            </div>
            <div className="stat-card">
              <span>Estimated cost</span>
              <strong>{formatUsd(totals.cost_usd)}</strong>
              <small>{totals.cost_note}</small>
            </div>
            <div className="stat-card">
              <span>Estimated token counts</span>
              <strong>{formatNumber(totals.estimated_token_calls)}</strong>
              <small>calls where the provider did not report exact token usage</small>
            </div>
          </div>

          <Section
            title="Budget status"
            description="Budgets are enforced before each routed model call. Exhausting any global, project, or task limit blocks further calls until the limit is raised or removed."
            actions={
              <button className="ghost-button small-button" onClick={() => void loadCheck()} disabled={checkLoading}>
                {checkLoading ? <Loader2 size={13} className="spin" /> : <RefreshCw size={13} />} Re-check
              </button>
            }
          >
            {!budgetCheck ? (
              <LoadingBlock label="Evaluating budgets…" />
            ) : (
              <>
                <div className={`budget-verdict ${budgetCheck.allowed ? 'ok' : 'blocked'}`}>
                  <StatusBadge status={budgetCheck.allowed ? 'allowed' : 'blocked'} />
                  <div>
                    <strong>{budgetCheck.allowed ? 'Model calls are allowed within configured budgets.' : 'Model calls are blocked by a budget.'}</strong>
                    {!budgetCheck.allowed && budgetCheck.reason && <p>{budgetCheck.reason}</p>}
                    {budgetCheck.remaining_usd !== null && <p className="field-hint">Lowest remaining USD across applicable budgets: {formatUsd(budgetCheck.remaining_usd)}</p>}
                    {budgetCheck.checks.length === 0 && (
                      <p className="field-hint">No budgets limit this scope. Add a global, project, or task budget below to cap spending.</p>
                    )}
                  </div>
                </div>
                {budgetCheck.checks.length > 0 && (
                  <div className="budget-checks">
                    {budgetCheck.checks.map(check => {
                      const usdPercent = check.limit_usd && check.limit_usd > 0 ? Math.min(100, (check.spent_usd / check.limit_usd) * 100) : null
                      const tokenPercent =
                        check.limit_tokens && check.limit_tokens > 0 ? Math.min(100, (check.spent_tokens / check.limit_tokens) * 100) : null
                      return (
                        <article className="budget-check-card" key={`${check.scope}-${check.scope_id}`}>
                          <div className="mini-card-head">
                            <strong>
                              {check.scope} · {check.scope === 'global' ? 'all usage' : check.scope === 'project' ? projectNames.get(check.scope_id) ?? shortId(check.scope_id) : shortId(check.scope_id)}
                            </strong>
                            <span className="badge badge-neutral">{check.scope}</span>
                          </div>
                          {check.limit_usd !== null && (
                            <div className="bar-row">
                              <span className="bar-label">
                                {formatUsd(check.spent_usd)} of {formatUsd(check.limit_usd)}
                              </span>
                              <div className="bar-track">
                                <div className={`bar-fill ${usdPercent !== null && usdPercent >= 100 ? 'full' : ''}`} style={{ width: `${usdPercent ?? 0}%` }} />
                              </div>
                            </div>
                          )}
                          {check.limit_tokens !== null && (
                            <div className="bar-row">
                              <span className="bar-label">
                                {formatNumber(check.spent_tokens)} of {formatNumber(check.limit_tokens)} tokens
                              </span>
                              <div className="bar-track">
                                <div className={`bar-fill ${tokenPercent !== null && tokenPercent >= 100 ? 'full' : ''}`} style={{ width: `${tokenPercent ?? 0}%` }} />
                              </div>
                            </div>
                          )}
                        </article>
                      )
                    })}
                  </div>
                )}
              </>
            )}
          </Section>

          <Section
            title="Budgets"
            description="Set spending caps for all calls, a single project, or a single task. Zero is a valid hard cap; null/empty fields are unlimited."
          >
            {budgetError && (
              <div className="notice notice-error" role="alert">
                <span>{budgetError}</span>
              </div>
            )}
            <div className="budget-list">
              {budgets.map(budget => {
                const key = `${budget.scope}:${budget.scope_id}`
                const hasLimit = budget.limit_usd !== null || budget.limit_tokens !== null
                return (
                  <article className="list-row" key={key}>
                    <div className="list-row-main">
                      <div className="list-row-title">
                        <strong>
                          {budget.scope} · {budget.scope === 'global' ? 'all usage' : budget.scope === 'project' ? projectNames.get(budget.scope_id) ?? shortId(budget.scope_id) : budget.scope_id}
                        </strong>
                        {hasLimit ? <StatusBadge status="active" /> : <span className="badge badge-neutral">UNLIMITED</span>}
                      </div>
                      <p className="list-row-sub">
                        USD limit: {budget.limit_usd === null ? 'none' : formatUsd(budget.limit_usd)} · Token limit:{' '}
                        {budget.limit_tokens === null ? 'none' : formatNumber(budget.limit_tokens)}
                        {budget.updated_at ? ` · updated ${formatDate(budget.updated_at)}` : ' · default'}
                      </p>
                    </div>
                    <div className="row-actions">
                      <button className="secondary-button small-button" onClick={() => startEdit(budget)}>
                        <Pencil size={12} /> {hasLimit ? 'Edit' : 'Set'}
                      </button>
                      {hasLimit && (
                        <button
                          className="ghost-button small-button"
                          onClick={() => void removeBudget(budget)}
                          disabled={Boolean(budgetBusy)}
                        >
                          {budgetBusy === `delete-${budget.scope}-${budget.scope_id}` ? <Loader2 size={12} className="spin" /> : <Trash2 size={12} />} Remove
                        </button>
                      )}
                    </div>
                  </article>
                )
              })}
            </div>

            <form className="form-grid two-col budget-form" onSubmit={saveBudget}>
              <div className="span-2 form-section-head">
                <h3>{editingKey ? `Editing budget ${editingKey}` : 'Add or update a budget'}</h3>
                {editingKey && (
                  <button type="button" className="ghost-button small-button" onClick={resetForm}>
                    <X size={12} /> Cancel edit
                  </button>
                )}
              </div>
              <label className="form-field">
                <span>Scope</span>
                <select
                  className="select"
                  value={scope}
                  onChange={event => changeScope(event.target.value as 'global' | 'project' | 'task')}
                >
                  <option value="global">Global (all calls)</option>
                  <option value="project">Project</option>
                  <option value="task">Task (run / reference id)</option>
                </select>
              </label>
              {scope === 'global' ? (
                <div className="form-field">
                  <span>Scope id</span>
                  <div className="static-value mono">global</div>
                </div>
              ) : scope === 'project' ? (
                <label className="form-field">
                  <span>Project</span>
                  <select className="select" value={scopeId} onChange={event => setScopeId(event.target.value)}>
                    <option value="">Select a project…</option>
                    {projects.map(project => (
                      <option key={project.id} value={project.id}>
                        {project.name}
                      </option>
                    ))}
                  </select>
                </label>
              ) : (
                <label className="form-field">
                  <span>Task / run identifier</span>
                  <input
                    className="input mono"
                    value={scopeId}
                    onChange={event => setScopeId(event.target.value)}
                    placeholder="Task or run id used as usage reference"
                    maxLength={120}
                  />
                </label>
              )}
              <label className="form-field">
                <span>USD limit (optional)</span>
                <input
                  className="input"
                  type="number"
                  min="0"
                  step="0.01"
                  max="1000000"
                  value={limitUsd}
                  onChange={event => setLimitUsd(event.target.value)}
                  placeholder="e.g. 5.00"
                />
              </label>
              <label className="form-field">
                <span>Token limit (optional)</span>
                <input
                  className="input"
                  type="number"
                  min="0"
                  max="10000000000"
                  step="1"
                  value={limitTokens}
                  onChange={event => setLimitTokens(event.target.value)}
                  placeholder="e.g. 250000"
                />
              </label>
              <div className="form-actions span-2">
                <span className="field-hint">Saving replaces any existing budget for this scope and scope id.</span>
                <button className="primary-button" type="submit" disabled={Boolean(budgetBusy)}>
                  {budgetBusy === 'save' ? <Loader2 size={14} className="spin" /> : <Plus size={14} />} Save budget
                </button>
              </div>
            </form>
          </Section>

          <Section title="Usage by provider & model" description="Ordered by total tokens. Cost estimates use discovered model pricing when available.">
            {summary.by_provider_model.length === 0 ? (
              <EmptyState icon={<Database size={20} />} title="No usage recorded yet">
                Usage appears here after model calls complete through the Model Router. Failed calls before any tokens were used are not counted.
              </EmptyState>
            ) : (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Provider / model</th>
                      <th>Calls</th>
                      <th>Tokens</th>
                      <th>Share</th>
                      <th>Estimated cost</th>
                    </tr>
                  </thead>
                  <tbody>
                    {summary.by_provider_model.map(item => (
                      <tr key={`${item.provider_id}-${item.model}`}>
                        <td>
                          <strong>{item.provider_id}</strong>
                          <div className="field-hint mono">{item.model}</div>
                        </td>
                        <td>{formatNumber(item.calls)}</td>
                        <td>{formatNumber(item.total_tokens)}</td>
                        <td className="bar-cell">
                          <div className="bar-track">
                            <div className="bar-fill" style={{ width: `${(item.total_tokens / maxProviderTokens) * 100}%` }} />
                          </div>
                        </td>
                        <td>{formatUsd(item.cost_usd)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Section>

          <div className="two-col-grid">
            <Section title="Usage by kind" description="Chat, agent, workflow, or other internal calls.">
              {summary.by_kind.length === 0 ? (
                <p className="field-hint">No usage yet.</p>
              ) : (
                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Kind</th>
                        <th>Calls</th>
                        <th>Tokens</th>
                      </tr>
                    </thead>
                    <tbody>
                      {summary.by_kind.map(item => (
                        <tr key={item.kind}>
                          <td>
                            <span className="badge badge-neutral">{item.kind}</span>
                          </td>
                          <td>{formatNumber(item.calls)}</td>
                          <td>{formatNumber(item.total_tokens)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Section>

            <Section title="Daily usage (last 14 days)" description="Tokens recorded per day.">
              {summary.by_day.length === 0 ? (
                <p className="field-hint">No usage in the last 14 days.</p>
              ) : (
                <div className="day-bars">
                  {summary.by_day.map(day => (
                    <div className="bar-row" key={day.day}>
                      <span className="bar-label mono">{day.day}</span>
                      <div className="bar-track">
                        <div className="bar-fill" style={{ width: `${(day.total_tokens / maxDayTokens) * 100}%` }} />
                      </div>
                      <span className="bar-value">
                        {formatNumber(day.total_tokens)} tokens · {formatUsd(day.cost_usd)} · {day.calls} calls
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </Section>
          </div>

          <Section title="Recent usage events" description="The 50 most recent recorded model calls in the selected scope.">
            {summary.recent.length === 0 ? (
              <p className="field-hint">No events to show.</p>
            ) : (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>When</th>
                      <th>Kind</th>
                      <th>Project</th>
                      <th>Provider / model</th>
                      <th>Tokens</th>
                      <th>Est. cost</th>
                      <th>Reference</th>
                    </tr>
                  </thead>
                  <tbody>
                    {summary.recent.map(event => (
                      <tr key={event.id}>
                        <td>{formatDate(event.created_at)}</td>
                        <td>
                          <span className="badge badge-neutral">{event.kind}</span>
                        </td>
                        <td>{event.project_id ? projectLabel(event.project_id) : '—'}</td>
                        <td>
                          <strong>{event.provider_id}</strong>
                          <div className="field-hint mono">{event.model}</div>
                        </td>
                        <td>
                          {formatNumber(event.total_tokens)}
                          {event.tokens_estimated && <span className="badge badge-unverified">EST</span>}
                          <div className="field-hint">
                            {formatNumber(event.prompt_tokens)} in · {formatNumber(event.completion_tokens)} out
                          </div>
                        </td>
                        <td>{formatUsd(event.cost_usd)}</td>
                        <td className="mono">{event.reference_id ? shortId(event.reference_id) : '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Section>

          <p className="workspace-safety-note">
            <CheckCircle2 size={12} /> Usage and cost values are measured from provider responses or clearly marked estimates; pricing comes from provider
            model discovery. NEXUS does not process payments, and hosted providers are only called after explicit opt-in.
          </p>
        </>
      ) : null}
    </section>
  )
}
