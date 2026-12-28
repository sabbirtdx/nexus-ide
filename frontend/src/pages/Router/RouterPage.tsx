import { FormEvent, useEffect, useState } from 'react'
import { CheckCircle2, FlaskConical, Loader2, RefreshCw, Route as RouteIcon, SlidersHorizontal } from 'lucide-react'
import { api, errorText } from '../../services/api'
import { useProjects } from '../../hooks/useProjects'
import { useProviders } from '../../hooks/useProviders'
import { Checkbox, ErrorNotice, LoadingBlock, PageHeader, ProjectSelect, Section } from '../../components/ui'

type RouterSettings = {
  local_first: boolean
  preferred_providers: string[]
  allowed_providers: string[] | null
  blocked_providers: string[]
  allowed_models: string[] | null
  blocked_models: string[]
  require_tested_providers: boolean
}

type Candidate = {
  provider_id: string
  provider_name: string
  model: string
  model_name?: string
  classification: string
  score: number
  reasons: string[]
  capabilities: string[]
  context_window?: number | null
  requires_paid_opt_in?: boolean
}

type SelectResponse = {
  selected: Candidate | null
  candidates: Candidate[]
  rejected: Array<{ provider_id: string; model: string; reason: string }>
  budget?: Record<string, unknown>
  manual: boolean
  error: string
  requirement?: Record<string, unknown>
}

const TASK_TYPES = ['chat', 'general', 'coding', 'review', 'planning', 'architecture', 'research', 'qa', 'security']

function splitList(value: string): string[] {
  return value
    .split(/[,\n]/)
    .map(item => item.trim())
    .filter(Boolean)
}

export default function RouterPage() {
  const { projects } = useProjects()
  const { providers } = useProviders()
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [saving, setSaving] = useState(false)
  const [localFirst, setLocalFirst] = useState(true)
  const [requireTested, setRequireTested] = useState(false)
  const [preferred, setPreferred] = useState('')
  const [blockedProviders, setBlockedProviders] = useState('')
  const [restrictProviders, setRestrictProviders] = useState(false)
  const [allowedProviders, setAllowedProviders] = useState('')
  const [blockedModels, setBlockedModels] = useState('')
  const [restrictModels, setRestrictModels] = useState(false)
  const [allowedModels, setAllowedModels] = useState('')

  const [taskType, setTaskType] = useState('chat')
  const [projectId, setProjectId] = useState('')
  const [requiredContext, setRequiredContext] = useState('0')
  const [requiresTools, setRequiresTools] = useState(false)
  const [manualProvider, setManualProvider] = useState('')
  const [manualModel, setManualModel] = useState('')
  const [testing, setTesting] = useState(false)
  const [testError, setTestError] = useState('')
  const [result, setResult] = useState<SelectResponse | null>(null)

  function applySettings(settings: RouterSettings) {
    setLocalFirst(Boolean(settings.local_first))
    setRequireTested(Boolean(settings.require_tested_providers))
    setPreferred((settings.preferred_providers ?? []).join(', '))
    setBlockedProviders((settings.blocked_providers ?? []).join(', '))
    setRestrictProviders(settings.allowed_providers !== null)
    setAllowedProviders((settings.allowed_providers ?? []).join(', '))
    setBlockedModels((settings.blocked_models ?? []).join(', '))
    setRestrictModels(settings.allowed_models !== null)
    setAllowedModels((settings.allowed_models ?? []).join(', '))
  }

  async function loadSettings() {
    setLoading(true)
    setError('')
    try {
      const settings = await api.get<RouterSettings>('/router/settings')
      applySettings(settings)
    } catch (reason) {
      setError(errorText(reason, 'Could not load router settings.'))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void loadSettings()
  }, [])

  async function save(event: FormEvent) {
    event.preventDefault()
    setSaving(true)
    setError('')
    setNotice('')
    try {
      const updated = await api.put<RouterSettings>('/router/settings', {
        local_first: localFirst,
        require_tested_providers: requireTested,
        preferred_providers: splitList(preferred),
        blocked_providers: splitList(blockedProviders),
        allowed_providers: restrictProviders ? splitList(allowedProviders) : null,
        blocked_models: splitList(blockedModels),
        allowed_models: restrictModels ? splitList(allowedModels) : null,
      })
      applySettings(updated)
      setNotice('Router policy saved. New model calls use these rules immediately.')
    } catch (reason) {
      setError(errorText(reason, 'Could not save router settings.'))
    } finally {
      setSaving(false)
    }
  }

  async function testSelection(event: FormEvent) {
    event.preventDefault()
    const contextTokens = Number(requiredContext)
    if (!Number.isSafeInteger(contextTokens) || contextTokens < 0 || contextTokens > 10_000_000) {
      setTestError('Required context must be a whole number between 0 and 10,000,000 tokens.')
      setResult(null)
      return
    }
    setTesting(true)
    setTestError('')
    setResult(null)
    try {
      const data = await api.post<SelectResponse>('/router/select', {
        task_type: taskType,
        project_id: projectId || null,
        required_context: contextTokens,
        requires_tools: requiresTools,
        manual_provider: manualProvider.trim() || null,
        manual_model: manualModel.trim() || null,
      })
      setResult(data)
    } catch (reason) {
      setTestError(errorText(reason, 'Could not evaluate routing.'))
    } finally {
      setTesting(false)
    }
  }

  return (
    <section className="page-shell">
      <PageHeader
        icon={<SlidersHorizontal size={21} />}
        title="Model Router"
        description="The router is deterministic and local: it scores eligible models by task capability, classification, provider priority, health, and budgets. No hidden model decides routing."
        actions={
          <button className="ghost-button" onClick={() => void loadSettings()} disabled={loading}>
            <RefreshCw size={14} /> Reload
          </button>
        }
      />

      {error && <ErrorNotice message={error} />}
      {notice && (
        <div className="notice notice-ok" role="status">
          <CheckCircle2 size={15} /> <span>{notice}</span>
        </div>
      )}

      {loading ? (
        <LoadingBlock label="Loading router policy…" />
      ) : (
        <form className="panel" onSubmit={save}>
          <div className="panel-head">
            <div>
              <h2>Routing policy</h2>
              <p>
                Provider IDs available: <span className="mono">{providers.map(provider => provider.id).join(', ') || 'none loaded'}</span>. Lists accept
                comma-separated provider IDs; models accept wildcard patterns such as <span className="mono">*embed*</span>.
              </p>
            </div>
          </div>
          <div className="panel-body form-grid two-col">
            <div className="form-field">
              <Checkbox checked={localFirst} onChange={setLocalFirst} label="Prefer local providers (local-first scoring)" />
              <Checkbox checked={requireTested} onChange={setRequireTested} label="Only route to providers whose last connection test succeeded" />
              <p className="field-hint">
                Local providers receive a +50 classification score; free +40; free_tier +20; unknown 0; paid −10. Manual selection still enforces
                allow/deny, readiness, and budgets.
              </p>
            </div>
            <div className="form-field">
              <span>Preferred provider order</span>
              <input className="input mono" value={preferred} onChange={event => setPreferred(event.target.value)} placeholder="ollama, lm_studio" />
              <span>Blocked providers</span>
              <input className="input mono" value={blockedProviders} onChange={event => setBlockedProviders(event.target.value)} placeholder="paid_provider_id" />
              <span>Blocked model patterns</span>
              <input className="input mono" value={blockedModels} onChange={event => setBlockedModels(event.target.value)} placeholder="*preview*, gpt-4*" />
            </div>
            <div className="form-field">
              <Checkbox checked={restrictProviders} onChange={setRestrictProviders} label="Restrict to an explicit provider allowlist" />
              <input
                className="input mono"
                value={allowedProviders}
                onChange={event => setAllowedProviders(event.target.value)}
                disabled={!restrictProviders}
                placeholder="ollama, openai_compatible"
              />
            </div>
            <div className="form-field">
              <Checkbox checked={restrictModels} onChange={setRestrictModels} label="Restrict to an explicit model allowlist" />
              <input
                className="input mono"
                value={allowedModels}
                onChange={event => setAllowedModels(event.target.value)}
                disabled={!restrictModels}
                placeholder="qwen*, llama*"
              />
            </div>
            <div className="form-actions span-2">
              <button className="primary-button" type="submit" disabled={saving}>
                {saving ? <Loader2 size={14} className="spin" /> : <CheckCircle2 size={14} />} Save router policy
              </button>
            </div>
          </div>
        </form>
      )}

      <Section
        title="Route tester"
        description="Evaluate which model the router would choose for a hypothetical request, without sending any prompt or spending tokens."
      >
        <form className="form-grid two-col" onSubmit={testSelection}>
          <label className="form-field">
            <span>Task type</span>
            <select className="select" value={taskType} onChange={event => setTaskType(event.target.value)}>
              {TASK_TYPES.map(type => (
                <option key={type} value={type}>
                  {type}
                </option>
              ))}
            </select>
          </label>
          <ProjectSelect projects={projects} value={projectId} onChange={setProjectId} allowNone label="Project budget scope" />
          <label className="form-field">
            <span>Required context tokens</span>
            <input
              className="input"
              type="number"
              min={0}
              max={10000000}
              step={1}
              value={requiredContext}
              onChange={event => setRequiredContext(event.target.value)}
            />
          </label>
          <div className="form-field">
            <Checkbox checked={requiresTools} onChange={setRequiresTools} label="Require tool-calling capability" />
          </div>
          <label className="form-field">
            <span>Manual provider (optional)</span>
            <input
              className="input mono"
              value={manualProvider}
              onChange={event => setManualProvider(event.target.value)}
              list="router-provider-ids"
              placeholder="automatic"
            />
            <datalist id="router-provider-ids">
              {providers.map(provider => (
                <option key={provider.id} value={provider.id} />
              ))}
            </datalist>
          </label>
          <label className="form-field">
            <span>Manual model (optional)</span>
            <input className="input mono" value={manualModel} onChange={event => setManualModel(event.target.value)} placeholder="automatic" />
          </label>
          <div className="form-actions span-2">
            <button className="primary-button" type="submit" disabled={testing}>
              {testing ? <Loader2 size={14} className="spin" /> : <FlaskConical size={14} />} Test routing
            </button>
          </div>
        </form>

        {testError && <ErrorNotice message={testError} />}
        {result && (
          <div className="result-stack">
            {result.selected ? (
              <div className="result-card selected-card">
                <div className="result-card-head">
                  <RouteIcon size={16} />
                  <div>
                    <strong>
                      {result.selected.provider_name} · <span className="mono">{result.selected.model}</span>
                    </strong>
                    <p>
                      Score {result.selected.score} · {result.selected.classification} · {result.manual ? 'manual selection' : 'automatic selection'}
                    </p>
                  </div>
                </div>
                <ul className="score-reasons">
                  {result.selected.reasons.map(reason => (
                    <li key={reason}>{reason}</li>
                  ))}
                </ul>
              </div>
            ) : (
              <div className="notice notice-error">
                <span>{result.error || 'No eligible model matched the request.'}</span>
              </div>
            )}
            {result.candidates.length > 0 && (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Provider</th>
                      <th>Model</th>
                      <th>Class</th>
                      <th>Score</th>
                      <th>Capabilities</th>
                    </tr>
                  </thead>
                  <tbody>
                    {result.candidates.map(candidate => (
                      <tr key={`${candidate.provider_id}:${candidate.model}`}>
                        <td>{candidate.provider_id}</td>
                        <td className="mono">{candidate.model}</td>
                        <td>{candidate.classification}</td>
                        <td>{candidate.score}</td>
                        <td>{candidate.capabilities.join(', ') || '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {result.rejected.length > 0 && (
              <details className="details-block">
                <summary>Rejected candidates ({result.rejected.length})</summary>
                <ul className="plain-list">
                  {result.rejected.map((item, index) => (
                    <li key={`${item.provider_id}:${item.model}:${index}`}>
                      <span className="mono">{item.provider_id || 'policy'}</span> {item.model ? `· ${item.model}` : ''} — {item.reason}
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </div>
        )}
      </Section>
    </section>
  )
}
