import { useEffect, useState } from 'react'
import {
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  ExternalLink,
  Eye,
  EyeOff,
  KeyRound,
  Loader2,
  MessageSquare,
  PlugZap,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
  Trash2,
  Zap,
} from 'lucide-react'
import { api, decideApproval, errorText } from '../../services/api'
import { useProviders } from '../../hooks/useProviders'
import type { ProviderRecord } from '../../hooks/useProviders'
import { Checkbox, ErrorNotice, LoadingBlock, PageHeader, StateBadge } from '../../components/ui'
import { formatDate } from '../../lib/format'

type ProviderDraft = {
  base_url: string
  default_model: string
  api_key: string
  paid_opt_in: boolean
  priority: string
  enabled: boolean
}

type TestResult = { ok: boolean; text: string; approvalId?: string; retryModel?: string }

const CLASSIFICATION_HELP: Record<string, string> = {
  local: 'Runs on a local or loopback endpoint. No paid usage is expected.',
  free: 'Free hosted service. Rate limits and availability depend on the provider.',
  free_tier: 'Offers a free tier. Only models with verified $0 input and output pricing are automatically eligible; paid or unknown models require explicit opt-in and manual selection.',
  paid: 'Paid usage. Explicit opt-in is required and budgets are enforced before calls.',
  unknown: 'Billing classification is unknown. Treated as paid-risk and requires explicit opt-in.',
}

function modelPricingLabel(
  provider: ProviderRecord,
  model: ProviderRecord['config']['models'][number],
): string {
  if (provider.classification === 'local') return 'LOCAL · NO API BILLING'
  if (provider.classification === 'paid') return 'PAID PROVIDER'
  if (provider.classification === 'free') return 'FREE PROVIDER'
  const pricing = model.pricing
  if (!pricing) return 'PRICING UNVERIFIED'
  if (
    pricing.prompt_per_million_usd === 0 &&
    pricing.completion_per_million_usd === 0 &&
    pricing.all_listed_prices_zero === true
  ) {
    return 'FREE · VERIFIED $0'
  }
  if (
    (typeof pricing.prompt_per_million_usd === 'number' && pricing.prompt_per_million_usd > 0) ||
    (typeof pricing.completion_per_million_usd === 'number' && pricing.completion_per_million_usd > 0)
  ) {
    return 'PAID'
  }
  return 'PRICING UNVERIFIED'
}

function draftFrom(provider: ProviderRecord): ProviderDraft {
  return {
    base_url: provider.config.base_url,
    default_model: provider.config.default_model,
    api_key: '',
    paid_opt_in: provider.config.paid_opt_in,
    priority: String(provider.config.priority),
    enabled: provider.config.enabled,
  }
}

export default function ModelsPage() {
  const { providers, loading, error, reload } = useProviders()
  const [drafts, setDrafts] = useState<Record<string, ProviderDraft>>({})
  const [expanded, setExpanded] = useState<Record<string, boolean>>({})
  const [showKey, setShowKey] = useState<Record<string, boolean>>({})
  const [busy, setBusy] = useState<Record<string, string>>({})
  const [results, setResults] = useState<Record<string, TestResult>>({})
  const [errorById, setErrorById] = useState<Record<string, string>>({})
  const [notice, setNotice] = useState('')

  useEffect(() => {
    setDrafts(prev => {
      const next = { ...prev }
      for (const provider of providers) {
        if (!next[provider.id]) next[provider.id] = draftFrom(provider)
      }
      return next
    })
  }, [providers])

  function patchDraft(id: string, patch: Partial<ProviderDraft>) {
    setDrafts(prev => ({ ...prev, [id]: { ...prev[id], ...patch } }))
  }

  function setBusyFor(id: string, action: string) {
    setBusy(prev => {
      if (!action) {
        const next = { ...prev }
        delete next[id]
        return next
      }
      return { ...prev, [id]: action }
    })
  }

  function setErrorFor(id: string, message: string) {
    setErrorById(prev => {
      const next = { ...prev }
      if (message) next[id] = message
      else delete next[id]
      return next
    })
  }

  function applyUpdated(provider: ProviderRecord) {
    setDrafts(prev => ({ ...prev, [provider.id]: draftFrom(provider) }))
  }

  async function saveProvider(provider: ProviderRecord, override?: Partial<ProviderDraft>) {
    const draft = { ...drafts[provider.id], ...override }
    const priority = Number(draft.priority)
    if (!Number.isInteger(priority) || priority < 1 || priority > 1000) {
      setErrorFor(provider.id, 'Priority must be a whole number between 1 and 1000.')
      return
    }
    setBusyFor(provider.id, 'save')
    setErrorFor(provider.id, '')
    setNotice('')
    try {
      const payload: Record<string, unknown> = {
        enabled: draft.enabled,
        default_model: draft.default_model.trim(),
        paid_opt_in: draft.paid_opt_in,
        priority,
      }
      if (!provider.config.fixed_base_url) payload.base_url = draft.base_url.trim()
      if (draft.api_key.trim()) payload.api_key = draft.api_key.trim()
      const updated = await api.put<ProviderRecord>(`/providers/${encodeURIComponent(provider.id)}`, payload)
      applyUpdated(updated)
      setResults(prev => {
        const next = { ...prev }
        delete next[provider.id]
        return next
      })
      setNotice(`${provider.name} configuration saved.${payload.api_key ? ' The API key is stored encrypted and only a masked hint is shown.' : ''}`)
      reload()
    } catch (reason) {
      setErrorFor(provider.id, errorText(reason, 'Could not save provider configuration.'))
    } finally {
      setBusyFor(provider.id, '')
    }
  }

  async function clearKey(provider: ProviderRecord) {
    setBusyFor(provider.id, 'clear')
    setErrorFor(provider.id, '')
    try {
      const updated = await api.put<ProviderRecord>(`/providers/${encodeURIComponent(provider.id)}`, { clear_api_key: true })
      applyUpdated(updated)
      setNotice(`Stored API key for ${provider.name} was removed.`)
      reload()
    } catch (reason) {
      setErrorFor(provider.id, errorText(reason, 'Could not clear the API key.'))
    } finally {
      setBusyFor(provider.id, '')
    }
  }

  async function testProvider(provider: ProviderRecord) {
    setBusyFor(provider.id, 'test')
    setErrorFor(provider.id, '')
    try {
      const result = await api.post<{
        ok: boolean
        status: string
        error?: string
        latency_ms?: number
        model_count?: number
      }>(`/providers/${encodeURIComponent(provider.id)}/test`)
      setResults(prev => ({
        ...prev,
        [provider.id]: {
          ok: Boolean(result.ok),
          text: result.ok
            ? `API reachable in ${result.latency_ms ?? '?'} ms — discovered ${result.model_count ?? 0} model(s). Chat generation is verified only after a successful chat request.`
            : `Connection failed: ${result.error || result.status || 'unknown error'}`,
        },
      }))
      reload()
    } catch (reason) {
      setResults(prev => ({
        ...prev,
        [provider.id]: { ok: false, text: errorText(reason, 'Connection test failed.') },
      }))
    } finally {
      setBusyFor(provider.id, '')
    }
  }

  async function testGeneration(provider: ProviderRecord, retry?: { model: string; approvalId: string }) {
    const model = (retry?.model ?? drafts[provider.id]?.default_model ?? provider.config.default_model ?? '').trim()
    if (!model) {
      setErrorFor(provider.id, 'Set a default model first so NEXUS can run a minimal generation check.')
      return
    }
    setBusyFor(provider.id, retry ? 'approve-generate' : 'generate')
    setErrorFor(provider.id, '')
    try {
      const result = await api.post<{
        ok: boolean
        status: string
        code?: string
        error?: string
        latency_ms?: number
        model?: string
        reply?: string
        approval_id?: string
      }>(
        `/providers/${encodeURIComponent(provider.id)}/test-generation`,
        retry ? { model, approval_id: retry.approvalId } : { model },
      )
      setResults(prev => ({
        ...prev,
        [provider.id]: {
          ok: Boolean(result.ok),
          text: result.ok
            ? `Generation OK in ${result.latency_ms ?? '?'} ms — ${result.model || model}: ${result.reply || '(empty reply)'}`
            : result.status === 'approval_required'
              ? `Paid approval required: ${result.error || 'Approve the request in Approvals, then retry.'}`
              : `Generation failed: ${result.error || result.status || 'unknown error'}`,
          approvalId: result.status === 'approval_required' ? result.approval_id : undefined,
          retryModel: result.status === 'approval_required' ? model : undefined,
        },
      }))
      reload()
    } catch (reason) {
      setResults(prev => ({
        ...prev,
        [provider.id]: { ok: false, text: errorText(reason, 'Generation test failed.') },
      }))
    } finally {
      setBusyFor(provider.id, '')
    }
  }

  async function approveAndRetryGeneration(provider: ProviderRecord, approvalId: string, model: string) {
    setBusyFor(provider.id, 'approve-generate')
    setErrorFor(provider.id, '')
    try {
      await decideApproval(approvalId, true, 'Approved on Models page for one provider generation test.')
      await testGeneration(provider, { model, approvalId })
    } catch (reason) {
      setErrorFor(provider.id, errorText(reason, 'Could not approve the generation request.'))
      setBusyFor(provider.id, '')
    }
  }
  async function discoverModels(provider: ProviderRecord) {
    setBusyFor(provider.id, 'discover')
    setErrorFor(provider.id, '')
    try {
      const result = await api.post<{ count: number; models: Array<{ id: string }> }>(
        `/providers/${encodeURIComponent(provider.id)}/discover`,
      )
      setNotice(`${provider.name}: discovered and stored ${result.count} model(s).`)
      reload()
    } catch (reason) {
      setErrorFor(provider.id, errorText(reason, 'Model discovery failed.'))
    } finally {
      setBusyFor(provider.id, '')
    }
  }

  return (
    <section className="page-shell">
      <PageHeader
        icon={<Zap size={21} />}
        title="AI APIs & Models"
        description="Configure local model servers and optional hosted providers. Credentials are encrypted at rest; only masked hints are ever returned. Live hosted connections depend on your keys and network."
        actions={
          <button className="ghost-button" onClick={reload} disabled={loading}>
            <RefreshCw size={14} /> Refresh
          </button>
        }
      />

      <div className="notice notice-info">
        <ShieldAlert size={15} />
        <span>
          Free-first routing uses a free_tier model automatically only when its input and output prices are both explicitly $0.
          Paid or unknown models require the provider paid-usage opt-in and manual provider/model selection; automatic routing never
          chooses paid or unknown models. Gemini and Groq do not expose per-model prices through their model-list APIs; only the
          explicitly verified free-tier Gemini models are treated as $0, while other Gemini and Groq models remain unverified until
          you explicitly opt in. After updating NEXUS, use Discover models again so cached models receive the complete pricing
          metadata required for verified-free routing.
        </span>
      </div>
      {notice && (
        <div className="notice notice-ok" role="status">
          <CheckCircle2 size={15} /> <span>{notice}</span>
        </div>
      )}
      <ErrorNotice message={error} onRetry={reload} />
      {loading && providers.length === 0 ? (
        <LoadingBlock label="Loading provider configurations…" />
      ) : (
        <div className="provider-stack">
          {providers.map(provider => {
            const draft = drafts[provider.id] ?? draftFrom(provider)
            const isOpen = Boolean(expanded[provider.id])
            const providerBusy = busy[provider.id] ?? ''
            const test = results[provider.id]
            const models = provider.config.models
            return (
              <article className="panel provider-card" key={provider.id}>
                <div className="provider-head">
                  <div className="provider-title">
                    <div className="provider-name-row">
                      <h2>{provider.name}</h2>
                      <span className={`badge badge-${provider.classification === 'local' || provider.classification === 'free' ? 'verified' : provider.classification === 'paid' ? 'blocked' : 'unverified'}`}>
                        {provider.classification.replace('_', ' ').toUpperCase()}
                      </span>
                      {provider.configured ? (
                        <span className="badge badge-verified">READY</span>
                      ) : (
                        <span className="badge badge-neutral">NOT READY</span>
                      )}
                      <span className="badge badge-neutral">{provider.config.enabled ? 'ENABLED' : 'DISABLED'}</span>
                    </div>
                    <p className="provider-desc">{provider.description}</p>
                    <p className="provider-endpoint mono">{provider.config.effective_base_url || '—'}</p>
                  </div>
                  <div className="provider-head-actions">
                    <button
                      className="secondary-button small-button"
                      onClick={() => void saveProvider(provider, { enabled: !provider.config.enabled })}
                      disabled={Boolean(providerBusy)}
                    >
                      {providerBusy === 'save' ? <Loader2 size={13} className="spin" /> : <PlugZap size={13} />}
                      {provider.config.enabled ? 'Disable' : 'Enable'}
                    </button>
                    <button
                      className="secondary-button small-button"
                      onClick={() => void testProvider(provider)}
                      disabled={Boolean(providerBusy)}
                    >
                      {providerBusy === 'test' ? <Loader2 size={13} className="spin" /> : <CheckCircle2 size={13} />} Test
                    </button>
                    <button
                      className="secondary-button small-button"
                      onClick={() => void testGeneration(provider)}
                      disabled={Boolean(providerBusy)}
                    >
                      {providerBusy === 'generate' ? <Loader2 size={13} className="spin" /> : <MessageSquare size={13} />} Test chat
                    </button>
                    <button
                      className="ghost-button small-button"
                      onClick={() => setExpanded(prev => ({ ...prev, [provider.id]: !isOpen }))}
                      aria-expanded={isOpen}
                    >
                      {isOpen ? <ChevronUp size={14} /> : <ChevronDown size={14} />} {isOpen ? 'Hide' : 'Configure'}
                    </button>
                  </div>
                </div>

                <div className="provider-status-row">
                  <span>
                    Key:{' '}
                    <strong>{provider.has_api_key ? provider.key_hint || 'stored' : provider.requires_api_key ? 'missing' : 'not required'}</strong>
                  </span>
                  <span>
                    Last test:{' '}
                    <strong>
                      {provider.config.last_test_status}
                      {provider.config.last_test_at ? ` · ${formatDate(provider.config.last_test_at)}` : ''}
                      {provider.config.last_latency_ms ? ` · ${provider.config.last_latency_ms} ms` : ''}
                    </strong>
                  </span>
                  <span>
                    Models: <strong>{models.length}</strong>
                  </span>
                  {provider.config.default_model && (
                    <span>
                      Default: <strong className="mono">{provider.config.default_model}</strong>
                    </span>
                  )}
                  {provider.config.last_generation && (
                    <span>
                      Last generation:{' '}
                      <strong>
                        {provider.config.last_generation.status} · {provider.config.last_generation.model}
                        {provider.config.last_generation.tested_at ? ` · ${formatDate(provider.config.last_generation.tested_at)}` : ''}
                      </strong>
                    </span>
                  )}
                </div>
                {provider.reasons.length > 0 && (
                  <ul className="reason-list">
                    {provider.reasons.map(reason => (
                      <li key={reason}>{reason}</li>
                    ))}
                  </ul>
                )}
                {provider.config.last_error && !test && (
                  <div className="notice notice-warn">
                    <span>Last provider error: {provider.config.last_error}</span>
                  </div>
                )}
                {errorById[provider.id] && (
                  <div className="notice notice-error" role="alert">
                    <span>{errorById[provider.id]}</span>
                  </div>
                )}
                {test && (
                  <div className={`notice ${test.ok ? 'notice-ok' : 'notice-error'}`} role="status">
                    <span>{test.text}</span>
                    {!test.ok && test.approvalId && test.retryModel && (
                      <button
                        className="ghost-button small-button"
                        onClick={() => void approveAndRetryGeneration(provider, test.approvalId!, test.retryModel!)}
                        disabled={Boolean(providerBusy)}
                      >
                        {providerBusy === 'approve-generate' ? <Loader2 size={13} className="spin" /> : <ShieldCheck size={13} />} Approve &amp; retry
                      </button>
                    )}
                  </div>
                )}

                {isOpen && (
                  <div className="provider-config">
                    <div className="form-grid two-col">
                      <label className="form-field">
                        <span>
                          Base URL {provider.config.fixed_base_url ? '(fixed by adapter)' : '(optional override)'}
                        </span>
                        <input
                          className="input mono"
                          value={provider.config.fixed_base_url ? provider.config.effective_base_url : draft.base_url}
                          onChange={event => patchDraft(provider.id, { base_url: event.target.value })}
                          disabled={Boolean(provider.config.fixed_base_url)}
                          placeholder={provider.config.fixed_base_url ? '' : 'https://… or http://127.0.0.1:…'}
                        />
                        <small className="field-hint">
                          Remote endpoints must use HTTPS without embedded credentials. Loopback HTTP is allowed for local servers.
                        </small>
                      </label>
                      <label className="form-field">
                        <span>Default model</span>
                        <input
                          className="input mono"
                          value={draft.default_model}
                          onChange={event => patchDraft(provider.id, { default_model: event.target.value })}
                          list={`models-${provider.id}`}
                          placeholder="e.g. discovered model id"
                        />
                        <datalist id={`models-${provider.id}`}>
                          {models.map(model => (
                            <option key={model.id} value={model.id} />
                          ))}
                        </datalist>
                      </label>
                      <label className="form-field">
                        <span>API key {provider.has_api_key ? `(stored: ${provider.key_hint || 'yes'})` : ''}</span>
                        <div className="secret-input">
                          <input
                            className="input mono"
                            type={showKey[provider.id] ? 'text' : 'password'}
                            value={draft.api_key}
                            onChange={event => patchDraft(provider.id, { api_key: event.target.value })}
                            placeholder={provider.requires_api_key ? 'Paste a new key to store or replace' : 'Optional for local providers'}
                            autoComplete="off"
                            spellCheck={false}
                          />
                          <button
                            type="button"
                            className="icon-button"
                            onClick={() => setShowKey(prev => ({ ...prev, [provider.id]: !prev[provider.id] }))}
                            aria-label={showKey[provider.id] ? 'Hide API key input' : 'Show API key input'}
                          >
                            {showKey[provider.id] ? <EyeOff size={15} /> : <Eye size={15} />}
                          </button>
                        </div>
                        <small className="field-hint">Keys are encrypted before storage and are never returned by the API.</small>
                      </label>
                      <label className="form-field">
                        <span>Priority (1–1000, lower is favored)</span>
                        <input
                          className="input"
                          type="number"
                          min={1}
                          max={1000}
                          step={1}
                          required
                          value={draft.priority}
                          onChange={event => patchDraft(provider.id, { priority: event.target.value })}
                        />
                        <small className="field-hint">Providers with priority 20 or lower receive a router score bonus.</small>
                      </label>
                      <div className="form-field span-2">
                        <Checkbox
                          checked={draft.enabled}
                          onChange={value => patchDraft(provider.id, { enabled: value })}
                          label="Enabled for routing and manual selection"
                        />
                        <Checkbox
                          checked={draft.paid_opt_in}
                          onChange={value => patchDraft(provider.id, { paid_opt_in: value })}
                          label="I explicitly opt in to paid or unverified models for this provider (manual selection still required)"
                        />
                        <p className="field-hint">{CLASSIFICATION_HELP[provider.classification] ?? 'Unknown billing class.'}</p>
                      </div>
                    </div>
                    <div className="form-actions">
                      {provider.has_api_key && (
                        <button
                          className="ghost-button"
                          onClick={() => void clearKey(provider)}
                          disabled={Boolean(providerBusy)}
                        >
                          {providerBusy === 'clear' ? <Loader2 size={13} className="spin" /> : <Trash2 size={13} />} Clear stored key
                        </button>
                      )}
                      <button
                        className="ghost-button"
                        onClick={() => void discoverModels(provider)}
                        disabled={Boolean(providerBusy)}
                      >
                        {providerBusy === 'discover' ? <Loader2 size={13} className="spin" /> : <Search size={13} />} Discover models
                      </button>
                      <button className="primary-button" onClick={() => void saveProvider(provider)} disabled={Boolean(providerBusy)}>
                        {providerBusy === 'save' ? <Loader2 size={14} className="spin" /> : <KeyRound size={14} />} Save configuration
                      </button>
                    </div>
                    <div className="provider-models">
                      <h3>Stored models ({models.length})</h3>
                      {models.length === 0 ? (
                        <p className="field-hint">
                          No models discovered yet. Save a key and base URL, then use Test or Discover models. You can also type a default model id
                          manually.
                        </p>
                      ) : (
                        <div className="chip-wrap">
                          {models.map(model => (
                            <span className="chip" key={model.id} title={(model.capabilities ?? []).join(', ')}>
                              <strong className="mono">{model.id}</strong>
                              <em>{modelPricingLabel(provider, model)}</em>
                              {(model.capabilities ?? []).length > 0 && <em>{(model.capabilities ?? []).join(' · ')}</em>}
                              {typeof model.context_window === 'number' && <em>{model.context_window.toLocaleString()} ctx</em>}
                            </span>
                          ))}
                        </div>
                      )}
                      {provider.config.models_discovered_at && (
                        <p className="field-hint">Discovered {formatDate(provider.config.models_discovered_at)}</p>
                      )}
                    </div>
                    {provider.docs_url && (
                      <p className="field-hint">
                        Provider documentation:{' '}
                        <a className="text-link" href={provider.docs_url} target="_blank" rel="noreferrer">
                          {provider.docs_url} <ExternalLink size={11} />
                        </a>
                      </p>
                    )}
                  </div>
                )}
              </article>
            )
          })}
        </div>
      )}
      {!loading && providers.length === 0 && !error && <StateBadge state="NO PROVIDERS CONFIGURED" />}
    </section>
  )
}
