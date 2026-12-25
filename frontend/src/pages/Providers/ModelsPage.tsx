import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { Activity, Cpu, MessageSquare, RefreshCw, Send, ShieldCheck, Wifi, WifiOff } from 'lucide-react'
import {
  CompatibleStatus,
  getCompatibleModels,
  getCompatibleStatus,
  getOllamaModels,
  getOllamaStatus,
  LocalProvider,
  OllamaModel,
  OllamaStatus,
  sendCompatiblePrompt,
  sendOllamaPrompt,
  recommendLocalModel,
  LocalModelRoute,
  LocalRouteTask,
} from '../../services/providers'

type AvailableModel = { name: string; size: number | null }
type ProviderStatus = OllamaStatus | CompatibleStatus

function formatBytes(bytes: number | null): string {
  if (bytes === null) return 'Size unavailable'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let value = bytes
  let unit = 0
  while (value >= 1024 && unit < units.length - 1) { value /= 1024; unit += 1 }
  return `${value.toFixed(value >= 10 || unit === 0 ? 0 : 1)} ${units[unit]}`
}

export default function ModelsPage() {
  const [provider, setProvider] = useState<LocalProvider>('ollama')
  const [status, setStatus] = useState<ProviderStatus | null>(null)
  const [models, setModels] = useState<AvailableModel[]>([])
  const [selectedModel, setSelectedModel] = useState('')
  const [prompt, setPrompt] = useState('')
  const [reply, setReply] = useState('')
  const [loading, setLoading] = useState(true)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  const [duration, setDuration] = useState<number | null>(null)
  const [tokens, setTokens] = useState<number | null>(null)
  const [routeTask, setRouteTask] = useState<LocalRouteTask>('chat')
  const [routeLoading, setRouteLoading] = useState(false)
  const [routeResult, setRouteResult] = useState<LocalModelRoute | null>(null)

  const refresh = useCallback(async (selectedProvider: LocalProvider, signal?: AbortSignal) => {
    setError('')
    setReply('')
    setTokens(null)
    try {
      const nextStatus = selectedProvider === 'ollama'
        ? await getOllamaStatus(signal)
        : await getCompatibleStatus(signal)
      if (signal?.aborted) return
      setStatus(nextStatus)
      if (nextStatus.status === 'connected') {
        const available = selectedProvider === 'ollama'
          ? await getOllamaModels(signal)
          : await getCompatibleModels(signal)
        if (signal?.aborted) return
        const normalized = available.map((model: OllamaModel | { name: string }) => ({
          name: model.name,
          size: 'size' in model && typeof model.size === 'number' ? model.size : null,
        }))
        setModels(normalized)
        const preferredModel = routeResult?.model
        setSelectedModel(current => preferredModel && normalized.some(model => model.name === preferredModel) ? preferredModel : normalized.some(model => model.name === current) ? current : normalized[0]?.name ?? '')
      } else {
        setModels([])
        setSelectedModel('')
      }
    } catch (reason) {
      if (!signal?.aborted) {
        setStatus(null)
        setModels([])
        setSelectedModel('')
        setError(reason instanceof Error ? reason.message : 'Could not inspect the local provider.')
      }
    } finally {
      if (!signal?.aborted) setLoading(false)
    }
  }, [routeResult])

  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    void refresh(provider, controller.signal)
    return () => controller.abort()
  }, [provider, refresh])

  async function chooseLocalRoute() {
    setRouteLoading(true)
    setError('')
    try {
      const recommendation = await recommendLocalModel(routeTask)
      setRouteResult(recommendation)
      setProvider(recommendation.provider)
      setSelectedModel(recommendation.model)
    } catch (reason) {
      setRouteResult(null)
      setError(reason instanceof Error ? reason.message : 'No local model route is available.')
    } finally {
      setRouteLoading(false)
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!selectedModel || !prompt.trim() || sending) return
    setSending(true)
    setError('')
    setReply('')
    setDuration(null)
    setTokens(null)
    try {
      if (provider === 'ollama') {
        const result = await sendOllamaPrompt(selectedModel, prompt.trim())
        setReply(result.response)
        setDuration(result.total_duration)
      } else {
        const result = await sendCompatiblePrompt(selectedModel, prompt.trim())
        setReply(result.response)
        setTokens(result.total_tokens)
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Local model request failed.')
    } finally {
      setSending(false)
    }
  }

  const providerName = provider === 'ollama' ? 'Ollama' : 'LM Studio / llama.cpp'
  const endpoint = provider === 'ollama' ? 'http://127.0.0.1:11434' : 'http://127.0.0.1:1234/v1'

  return (
    <section className="page-shell">
      <div className="page-heading">
        <span className="page-icon"><Cpu size={21} /></span>
        <div><p className="section-kicker">AI ECOSYSTEM · LOCAL INFERENCE</p><h1>AI APIs & Models</h1><p>Connect to local inference servers. Hosted AI providers are not called.</p></div>
      </div>

      <section className="settings-panel provider-panel">
        <div className="settings-heading"><div><h2>Local provider</h2><p>Choose the inference server running on this device.</p></div><Activity size={18} /></div>
        <div className="route-recommendation">
          <div className="route-controls">
            <label htmlFor="route-task-type">Task type</label>
            <select id="route-task-type" value={routeTask} onChange={event => setRouteTask(event.target.value as LocalRouteTask)}>
              <option value="chat">Chat</option><option value="coding">Coding</option><option value="reasoning">Reasoning</option>
            </select>
            <button className="secondary-button" type="button" onClick={() => void chooseLocalRoute()} disabled={routeLoading}>{routeLoading ? 'Routing…' : 'Auto-select local model'}</button>
          </div>
          {routeResult && <div className="route-result"><strong>{routeResult.provider_label} · {routeResult.model}</strong><p>{routeResult.reason}</p><small>Local-only · Hosted fallback disabled</small></div>}
        </div>
        <div className="provider-switch" role="group" aria-label="Local AI provider">
          <button className={provider === 'ollama' ? 'active' : ''} onClick={() => { setRouteResult(null); setProvider('ollama') }} aria-pressed={provider === 'ollama'}>Ollama</button>
          <button className={provider === 'openai_compatible' ? 'active' : ''} onClick={() => { setRouteResult(null); setProvider('openai_compatible') }} aria-pressed={provider === 'openai_compatible'}>LM Studio / llama.cpp</button>
        </div>
        <div className="settings-heading provider-status-heading">
          <div><h2>{providerName}</h2><p>Default endpoint: {endpoint}</p></div>
          <span className={`provider-state ${status?.status === 'connected' ? 'is-connected' : 'is-offline'}`}>{status?.status === 'connected' ? <Wifi size={13} /> : <WifiOff size={13} />}{loading ? 'Checking' : status?.status === 'connected' ? 'Connected' : 'Offline'}</span>
        </div>
        <div className="provider-metrics">
          <div><span>Provider</span><strong>{providerName}</strong></div>
          <div><span>Available models</span><strong>{status?.model_count ?? 0}</strong></div>
          <div><span>Inference</span><strong>Local device</strong></div>
        </div>
        <div className="provider-actions"><button className="secondary-button" onClick={() => { setLoading(true); void refresh(provider) }} disabled={loading}><RefreshCw size={14} /> Refresh connection</button></div>
        {error && <p className="inline-notice" role="alert">{error}</p>}
        {!loading && status?.status !== 'connected' && <p className="provider-help">{provider === 'ollama'
          ? 'Ollama is not reachable. Install Ollama, start its local service, and download a model before testing local inference.'
          : 'No compatible local server found. Start LM Studio local server or llama.cpp server with its OpenAI-compatible API enabled.'}</p>}
      </section>

      <section className="settings-panel provider-panel">
        <div className="settings-heading"><div><h2>Installed local models</h2><p>Models discovered from {providerName}.</p></div><Cpu size={18} /></div>
        {models.length === 0 ? <p className="task-empty">No local models discovered.</p> : <div className="model-list">{models.map(model => <button key={model.name} className={`model-row ${selectedModel === model.name ? 'selected' : ''}`} onClick={() => setSelectedModel(model.name)}><span className="model-symbol"><Cpu size={16} /></span><span className="model-name"><strong>{model.name}</strong><small>{formatBytes(model.size)}</small></span><span className="model-choice">{selectedModel === model.name ? 'Selected' : 'Select'}</span></button>)}</div>}
      </section>

      <section className="settings-panel provider-panel">
        <div className="settings-heading"><div><h2>Test local inference</h2><p>Send a direct prompt to the selected local model.</p></div><MessageSquare size={18} /></div>
        <form className="provider-chat" onSubmit={submit}>
          <label className="field-label" htmlFor="local-model-prompt">Prompt</label>
          <textarea id="local-model-prompt" rows={4} maxLength={20000} value={prompt} onChange={event => setPrompt(event.target.value)} placeholder="Ask your local model something..." />
          <div className="provider-actions"><span>{selectedModel || 'Select an installed model first'}</span><button className="primary-button" type="submit" disabled={!selectedModel || !prompt.trim() || sending}>{sending ? 'Generating…' : 'Send prompt'} <Send size={13} /></button></div>
        </form>
        {reply && <div className="provider-reply"><div><strong>Local model response</strong>{duration !== null && <small>{(duration / 1_000_000_000).toFixed(2)}s total duration</small>}{tokens !== null && <small>{tokens} tokens</small>}</div><p>{reply}</p></div>}
        <p className="privacy-note"><ShieldCheck size={14} /> Prompt is sent only to the selected loopback provider endpoint. This test does not execute a project task or edit files.</p>
      </section>
    </section>
  )
}
