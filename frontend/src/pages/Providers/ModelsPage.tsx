import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { Activity, Cpu, MessageSquare, RefreshCw, Send, ShieldCheck, Wifi, WifiOff } from 'lucide-react'
import { getOllamaModels, getOllamaStatus, OllamaModel, OllamaStatus, sendOllamaPrompt } from '../../services/providers'

function formatBytes(bytes: number | null): string {
  if (bytes === null) return 'Size unavailable'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let value = bytes
  let unit = 0
  while (value >= 1024 && unit < units.length - 1) { value /= 1024; unit += 1 }
  return `${value.toFixed(value >= 10 || unit === 0 ? 0 : 1)} ${units[unit]}`
}

export default function ModelsPage() {
  const [status, setStatus] = useState<OllamaStatus | null>(null)
  const [models, setModels] = useState<OllamaModel[]>([])
  const [selectedModel, setSelectedModel] = useState('')
  const [prompt, setPrompt] = useState('')
  const [reply, setReply] = useState('')
  const [loading, setLoading] = useState(true)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  const [duration, setDuration] = useState<number | null>(null)

  const refresh = useCallback(async (signal?: AbortSignal) => {
    setError('')
    try {
      const nextStatus = await getOllamaStatus(signal)
      if (signal?.aborted) return
      setStatus(nextStatus)
      if (nextStatus.status === 'connected') {
        const available = await getOllamaModels(signal)
        if (signal?.aborted) return
        setModels(available)
        setSelectedModel(current => available.some(model => model.name === current) ? current : available[0]?.name ?? '')
      } else {
        setModels([])
        setSelectedModel('')
      }
    } catch (reason) {
      if (!signal?.aborted) {
        setStatus(null)
        setModels([])
        setError(reason instanceof Error ? reason.message : 'Could not inspect Ollama.')
      }
    } finally {
      if (!signal?.aborted) setLoading(false)
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    void refresh(controller.signal)
    return () => controller.abort()
  }, [refresh])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!selectedModel || !prompt.trim() || sending) return
    setSending(true)
    setError('')
    setReply('')
    setDuration(null)
    try {
      const result = await sendOllamaPrompt(selectedModel, prompt.trim())
      setReply(result.response)
      setDuration(result.total_duration)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Local model request failed.')
    } finally {
      setSending(false)
    }
  }

  return (
    <section className="page-shell">
      <div className="page-heading">
        <span className="page-icon"><Cpu size={21} /></span>
        <div><p className="section-kicker">AI ECOSYSTEM · LOCAL INFERENCE</p><h1>AI APIs & Models</h1><p>Connect to Ollama running on this device. No hosted AI provider is called.</p></div>
      </div>

      <section className="settings-panel provider-panel">
        <div className="settings-heading">
          <div><h2>Ollama · Local Provider</h2><p>Default endpoint: http://127.0.0.1:11434</p></div>
          <span className={`provider-state ${status?.status === 'connected' ? 'is-connected' : 'is-offline'}`}>{status?.status === 'connected' ? <Wifi size={13} /> : <WifiOff size={13} />}{loading ? 'Checking' : status?.status === 'connected' ? 'Connected' : 'Offline'}</span>
        </div>
        <div className="provider-metrics">
          <div><span>Provider</span><strong>Ollama</strong></div>
          <div><span>Available models</span><strong>{status?.model_count ?? 0}</strong></div>
          <div><span>Inference</span><strong>Local device</strong></div>
        </div>
        <div className="provider-actions"><button className="secondary-button" onClick={() => { setLoading(true); void refresh() }} disabled={loading}><RefreshCw size={14} /> Refresh connection</button></div>
        {error && <p className="inline-notice" role="alert">{error}</p>}
        {!loading && status?.status !== 'connected' && <p className="provider-help">Ollama is not reachable. Install Ollama, start its local service, and download a model before testing local inference. On Android, Ollama desktop support is not assumed.</p>}
      </section>

      <section className="settings-panel provider-panel">
        <div className="settings-heading"><div><h2>Installed local models</h2><p>Models discovered from the local Ollama service.</p></div><Activity size={18} /></div>
        {models.length === 0 ? <p className="task-empty">No local models discovered.</p> : <div className="model-list">{models.map(model => <button key={model.name} className={`model-row ${selectedModel === model.name ? 'selected' : ''}`} onClick={() => setSelectedModel(model.name)}><span className="model-symbol"><Cpu size={16} /></span><span className="model-name"><strong>{model.name}</strong><small>{formatBytes(model.size)}</small></span><span className="model-choice">{selectedModel === model.name ? 'Selected' : 'Select'}</span></button>)}</div>}
      </section>

      <section className="settings-panel provider-panel">
        <div className="settings-heading"><div><h2>Test local inference</h2><p>Send a direct prompt to the selected local model.</p></div><MessageSquare size={18} /></div>
        <form className="provider-chat" onSubmit={submit}>
          <label className="field-label" htmlFor="ollama-prompt">Prompt</label>
          <textarea id="ollama-prompt" rows={4} maxLength={20000} value={prompt} onChange={event => setPrompt(event.target.value)} placeholder="Ask your local model something..." />
          <div className="provider-actions"><span>{selectedModel || 'Select an installed model first'}</span><button className="primary-button" type="submit" disabled={!selectedModel || !prompt.trim() || sending}>{sending ? 'Generating…' : 'Send prompt'} <Send size={13} /></button></div>
        </form>
        {reply && <div className="provider-reply"><div><strong>Local model response</strong>{duration !== null && <small>{(duration / 1_000_000_000).toFixed(2)}s total duration</small>}</div><p>{reply}</p></div>}
        <p className="privacy-note"><ShieldCheck size={14} /> Prompt is sent only to the configured loopback Ollama endpoint. This test does not execute a project task or edit files.</p>
      </section>
    </section>
  )
}
