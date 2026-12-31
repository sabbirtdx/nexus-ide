import { FormEvent, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  Bot,
  Check,
  Code2,
  GitBranch,
  Loader2,
  MessageSquare,
  RefreshCw,
  Send,
  ShieldCheck,
  Sparkles,
  Square,
  X,
} from 'lucide-react'
import { api, ApiError, decideApproval, errorText, streamChat } from '../../services/api'
import type { ApprovalRecord, ChatStreamEvent } from '../../services/api'
import { useProjects } from '../../hooks/useProjects'
import { useProviders } from '../../hooks/useProviders'
import type { ProviderModel, ProviderRecord } from '../../hooks/useProviders'
import { PageHeader, Section } from '../../components/ui'
import { formatDate, shortId } from '../../lib/format'

type ChatMessage = {
  id: string
  chat_id: string
  role: string
  content: string
  provider_id?: string | null
  model?: string | null
  status: string
  error?: string
  usage?: Record<string, unknown>
  created_at: string
}

type ChatRecord = {
  id: string
  project_id: string | null
  title: string
  created_at: string
  updated_at: string
  messages?: ChatMessage[]
}

type ChatListItem = ChatRecord & {
  message_count: number
  last_message?: string
  project_name?: string
}

const QUICK_PROMPTS = [
  { title: 'Build a feature', description: 'Plan and implement a scoped change', prompt: 'Help me plan a small, well-scoped feature for this project. Include acceptance criteria and the files that would change.' },
  { title: 'Review code', description: 'Inspect code quality and risks', prompt: 'Review the current project structure and point out the highest-risk issues with concrete recommendations.' },
  { title: 'Fix an issue', description: 'Diagnose with evidence, not guesses', prompt: 'I want to diagnose a bug in this project. Ask for the specific files or logs you need, or list the checks I should run first.' },
]

function manualChoices(providers: ProviderRecord[]): ProviderRecord[] {
  return providers.filter(
    provider =>
      provider.config.enabled &&
      (provider.config.models.length > 0 || Boolean(provider.config.default_model.trim())),
  )
}

function modelPricingLabel(provider: ProviderRecord, model: ProviderModel): string {
  if (provider.classification === 'local') return 'LOCAL'
  if (provider.classification === 'paid') return 'PAID'
  if (provider.classification === 'free') return 'FREE'
  const pricing = model.pricing
  if (
    pricing &&
    pricing.prompt_per_million_usd === 0 &&
    pricing.completion_per_million_usd === 0 &&
    pricing.all_listed_prices_zero === true
  ) return 'VERIFIED FREE'
  if (
    pricing &&
    ((typeof pricing.prompt_per_million_usd === 'number' && pricing.prompt_per_million_usd > 0) ||
      (typeof pricing.completion_per_million_usd === 'number' && pricing.completion_per_million_usd > 0))
  ) return 'PAID'
  return 'UNVERIFIED PRICE'
}

function modelOptions(provider: ProviderRecord | undefined): Array<{ id: string; label: string }> {
  if (!provider) return []
  const choices = provider.config.models.map(model => ({
    id: model.id,
    label: `${model.id} · ${modelPricingLabel(provider, model)}`,
  }))
  if (provider.config.default_model && !choices.some(model => model.id === provider.config.default_model)) {
    choices.unshift({ id: provider.config.default_model, label: `${provider.config.default_model} · UNVERIFIED PRICE` })
  }
  return choices
}

function RouteSelectors({
  providers,
  providerId,
  setProviderId,
  modelId,
  setModelId,
}: {
  providers: ProviderRecord[]
  providerId: string
  setProviderId: (value: string) => void
  modelId: string
  setModelId: (value: string) => void
}) {
  const choices = manualChoices(providers)
  const selected = choices.find(provider => provider.id === providerId)
  const models = modelOptions(selected)
  useEffect(() => {
    if (providerId && models.length > 0 && !models.some(model => model.id === modelId)) {
      setModelId(models[0].id)
    }
    if (!providerId && modelId) setModelId('')
  }, [providerId, modelId, models, setModelId])
  return (
    <div className="routing-row">
      <label className="form-field compact-field">
        <span>Routing</span>
        <select
          className="select"
          value={providerId}
          onChange={event => setProviderId(event.target.value)}
          aria-label="Model routing mode"
        >
          <option value="">Automatic (Model Router)</option>
          {choices.map(provider => (
            <option key={provider.id} value={provider.id}>
              {provider.name} · manual
            </option>
          ))}
        </select>
      </label>
      {selected && (
        <label className="form-field compact-field">
          <span>Model</span>
          <select className="select" value={modelId} onChange={event => setModelId(event.target.value)} aria-label="Manual model">
            {models.map(model => (
              <option key={model.id} value={model.id}>
                {model.label}
              </option>
            ))}
          </select>
        </label>
      )}
    </div>
  )
}

type ManualRoute = { providerId: string; modelId: string }
type ModelMode = 'free' | 'pro'

function ModelModeSelector({ mode, onChange }: { mode: ModelMode; onChange: (mode: ModelMode) => void }) {
  return (
    <label className="form-field compact-field">
      <span>Model mode</span>
      <select className="select" value={mode} onChange={event => onChange(event.target.value as ModelMode)} aria-label="Model mode">
        <option value="free">Free · free/local models only</option>
        <option value="pro">Pro · best eligible models</option>
      </select>
    </label>
  )
}

export default function NewChatPage() {
  const [params, setParams] = useSearchParams()
  const chatId = params.get('chat') ?? ''
  const [seedPrompt, setSeedPrompt] = useState('')
  const [seedRoute, setSeedRoute] = useState<ManualRoute | null>(null)
  const [seedMode, setSeedMode] = useState<ModelMode>('free')
  return chatId ? (
    <ChatThread
      key={chatId}
      chatId={chatId}
      initialPrompt={seedPrompt}
      initialProviderId={seedRoute?.providerId ?? ''}
      initialModelId={seedRoute?.modelId ?? ''}
      initialMode={seedMode}
    />
  ) : (
    <ChatLanding
      onCreated={(id, prompt, route, mode) => {
        setSeedPrompt(prompt)
        setSeedRoute(route)
        setSeedMode(mode)
        setParams({ chat: id })
      }}
    />
  )
}

function ChatLanding({ onCreated }: { onCreated: (chatId: string, prompt: string, route: ManualRoute | null, mode: ModelMode) => void }) {
  const { projects, loading: projectsLoading, error: projectsError } = useProjects()
  const { providers } = useProviders()
  const [prompt, setPrompt] = useState('')
  const [projectId, setProjectId] = useState('')
  const [providerId, setProviderId] = useState('')
  const [modelId, setModelId] = useState('')
  const [mode, setMode] = useState<ModelMode>('free')
  const [creating, setCreating] = useState(false)
  const [error, setError] = useState('')

  async function start(event?: FormEvent) {
    event?.preventDefault()
    const content = prompt.trim()
    if (!content || creating) return
    if (providerId && !modelId) {
      setError('Choose a model for the manually selected provider, or switch back to automatic routing.')
      return
    }
    setCreating(true)
    setError('')
    try {
      const chat = await api.post<ChatRecord>('/chats', {
        title: content.slice(0, 60),
        project_id: projectId || null,
      })
      onCreated(chat.id, content, manualProvider, mode)
    } catch (reason) {
      setError(errorText(reason, 'Could not create the chat.'))
    } finally {
      setCreating(false)
    }
  }

  const manualProvider = providerId ? { providerId, modelId } : null
  return (
    <section className="home-page">
      <div className="hero-mark">
        <span>
          <Sparkles size={24} strokeWidth={1.5} />
        </span>
      </div>
      <p className="eyebrow">
        <span /> YOUR LOCAL AI DEVELOPMENT WORKSPACE
      </p>
      <h1>
        Build something
        <br />
        <em>extraordinary.</em>
      </h1>
      <p className="hero-description">
        One prompt. A whole AI team.
        <br />
        Your code stays in your control.
      </p>
      <form className="prompt-composer" onSubmit={start}>
        <textarea
          value={prompt}
          onChange={event => {
            setPrompt(event.target.value)
            setError('')
          }}
          rows={3}
          placeholder="Describe what you want to build..."
          aria-label="Describe your development task"
        />
        <div className="composer-context">
          <label className="form-field compact-field">
            <span>Project context</span>
            <select
              className="select"
              value={projectId}
              onChange={event => setProjectId(event.target.value)}
              disabled={projectsLoading}
              aria-label="Chat project context"
            >
              <option value="">No project (general chat)</option>
              {projects.map(project => (
                <option key={project.id} value={project.id}>
                  {project.name}
                </option>
              ))}
            </select>
          </label>
          <ModelModeSelector mode={mode} onChange={setMode} />
          <RouteSelectors
            providers={providers}
            providerId={providerId}
            setProviderId={setProviderId}
            modelId={modelId}
            setModelId={setModelId}
          />
        </div>
        {projectsError && <p className="inline-error">Projects could not be loaded: {projectsError}</p>}
        <div className="composer-footer">
          <span>
            Routed locally through the Model Router. Paid providers require opt-in in{' '}
            <Link to="/models" className="text-link">
              AI APIs &amp; Models
            </Link>
            .
          </span>
          <button type="submit" disabled={!prompt.trim() || creating || Boolean(manualProvider && !modelId)}>
            {creating ? <Loader2 size={14} className="spin" /> : <Send size={14} />} Start chat
          </button>
        </div>
      </form>
      {error && <p className="inline-notice error-text" role="alert">{error}</p>}
      <div className="quick-actions">
        {QUICK_PROMPTS.map((item, index) => {
          const Icon = index === 0 ? Code2 : index === 1 ? GitBranch : ShieldCheck
          return (
            <button
              type="button"
              className="quick-card"
              key={item.title}
              onClick={() => setPrompt(item.prompt)}
            >
              <Icon size={17} />
              <strong>{item.title}</strong>
              <span>{item.description}</span>
            </button>
          )
        })}
      </div>
      <p className="privacy-note">
        <ShieldCheck size={14} /> Local-first workspace · Hosted AI requests remain optional
      </p>
    </section>
  )
}

function ChatThread({ chatId, initialPrompt, initialProviderId, initialModelId, initialMode }: { chatId: string; initialPrompt: string; initialProviderId: string; initialModelId: string; initialMode: ModelMode }) {
  const { projects } = useProjects()
  const { providers } = useProviders()
  const [chat, setChat] = useState<ChatRecord | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [draft, setDraft] = useState('')
  const [sending, setSending] = useState(false)
  const [stopping, setStopping] = useState(false)
  const [streamText, setStreamText] = useState('')
  const [streamMeta, setStreamMeta] = useState<{ provider?: string; model?: string }>({})
  const [providerId, setProviderId] = useState(initialProviderId)
  const [modelId, setModelId] = useState(initialModelId)
  const [mode, setMode] = useState<ModelMode>(initialMode)
  const [editingTitle, setEditingTitle] = useState(false)
  const [titleDraft, setTitleDraft] = useState('')
  const [showRunPanel, setShowRunPanel] = useState(false)
  const [runMode, setRunMode] = useState<'quick' | 'full'>('quick')
  const [runGoal, setRunGoal] = useState('')
  const [runBusy, setRunBusy] = useState(false)
  const [paidApproval, setPaidApproval] = useState<ApprovalRecord | null>(null)
  const [paidApprovalBusy, setPaidApprovalBusy] = useState(false)
  const [paidRetryPrompt, setPaidRetryPrompt] = useState('')
  const abortRef = useRef<AbortController | null>(null)
  const seedSentRef = useRef(false)
  const scrollRef = useRef<HTMLDivElement | null>(null)

  async function loadChat(signal?: AbortSignal) {
    const data = await api.get<ChatRecord>(`/chats/${encodeURIComponent(chatId)}`, signal)
    setChat(data)
    setTitleDraft(data.title)
    return data
  }

  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    loadChat(controller.signal)
      .then(data => {
        if (controller.signal.aborted) return
        setError('')
        if (!chat?.project_id && data.project_id) setRunGoal('')
      })
      .catch(reason => {
        if (controller.signal.aborted) return
        if (reason instanceof DOMException && reason.name === 'AbortError') return
        setError(errorText(reason, 'Could not load this chat.'))
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false)
      })
    return () => controller.abort()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chatId])

  useEffect(() => {
    return () => {
      abortRef.current?.abort()
    }
  }, [])

  useEffect(() => {
    if (!loading && chat && initialPrompt && !seedSentRef.current && (chat.messages?.length ?? 0) === 0) {
      seedSentRef.current = true
      void sendMessage(initialPrompt)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loading, chat])

  useEffect(() => {
    const node = scrollRef.current
    if (node) node.scrollTop = node.scrollHeight
  }, [chat?.messages?.length, streamText])

  const projectName = useMemo(() => {
    if (!chat?.project_id) return 'General chat'
    return projects.find(project => project.id === chat.project_id)?.name ?? shortId(chat.project_id)
  }, [chat?.project_id, projects])

  const lastUserPrompt = useMemo(() => {
    const messages = chat?.messages ?? []
    for (let index = messages.length - 1; index >= 0; index -= 1) {
      if (messages[index].role === 'user') return messages[index].content
    }
    return ''
  }, [chat?.messages])

  async function sendMessage(contentOverride?: string, approvalId?: string, approvalRetry = false) {
    const content = (contentOverride ?? draft).trim()
    if (!content || sending) return
    if (providerId && !modelId) {
      setError('Choose a model for the manually selected provider, or switch back to automatic routing.')
      return
    }
    setSending(true)
    setStopping(false)
    setError('')
    setNotice('')
    setPaidApproval(null)
    setStreamText('')
    setStreamMeta({})
    if (contentOverride === undefined) setDraft('')
    const optimistic: ChatMessage = {
      id: `local-user-${Date.now()}`,
      chat_id: chatId,
      role: 'user',
      content,
      status: 'complete',
      created_at: new Date().toISOString(),
    }
    if (!approvalRetry) setChat(current => (current ? { ...current, messages: [...(current.messages ?? []), optimistic] } : current))
    const controller = new AbortController()
    abortRef.current = controller
    let streamError = ''
    try {
      await streamChat(chatId, content, {
        providerId: providerId || undefined,
        model: providerId ? modelId : undefined,
        mode,
        approvalId,
        signal: controller.signal,
        onEvent: (event: ChatStreamEvent) => {
          if (event.type === 'start' || event.type === 'done') {
            if (event.type === 'done') {
              setStreamMeta(meta => ({
                provider: typeof event.provider_id === 'string' ? event.provider_id : meta.provider,
                model: typeof event.model === 'string' ? event.model : meta.model,
              }))
            }
            return
          }
          if (event.type === 'meta') {
            setStreamMeta({
              provider: typeof event.provider_id === 'string' ? event.provider_id : '',
              model: typeof event.model === 'string' ? event.model : '',
            })
            return
          }
          if (event.type === 'delta') {
            const text = typeof event.text === 'string' ? event.text : ''
            if (text) setStreamText(current => current + text)
            return
          }
          if (event.type === 'error') {
            streamError = typeof event.message === 'string' ? event.message : 'The model request failed.'
            const requestId = streamError.match(/request ([0-9a-f-]{36})/i)?.[1]
            if (event.code === 'paid_approval_required' && requestId) {
              setPaidRetryPrompt(content)
              void api.get<ApprovalRecord>(`/approvals/${encodeURIComponent(requestId)}`)
                .then(setPaidApproval)
                .catch(() => setNotice('Paid model approval was requested. Open Security Center to review it.'))
            }
            return
          }
          if (event.type === 'cancelled') {
            setNotice('Generation cancelled by user.')
          }
        },
      })
    } catch (reason) {
      if (!(reason instanceof DOMException && reason.name === 'AbortError')) {
        streamError = errorText(reason, 'The message could not be sent.')
      }
    } finally {
      abortRef.current = null
      setSending(false)
      setStopping(false)
      setStreamText('')
      if (streamError) setError(streamError)
      try {
        await loadChat()
      } catch {
        // The stream error is already surfaced; keep the optimistic view.
      }
    }
  }

  async function approveAndRetryPaidModel() {
    if (!paidApproval || paidApprovalBusy || !paidRetryPrompt) return
    setPaidApprovalBusy(true)
    setError('')
    try {
      const approved = await decideApproval(paidApproval.id, true, 'Approved for this exact chat, provider, model, and task.')
      setPaidApproval(approved)
      setNotice('Paid model approved once. Retrying the same chat request.')
      await sendMessage(paidRetryPrompt, paidApproval.id, true)
    } catch (reason) {
      setError(errorText(reason, 'Could not approve and retry the paid model request.'))
    } finally {
      setPaidApprovalBusy(false)
    }
  }

  async function denyPaidModel() {
    if (!paidApproval || paidApprovalBusy) return
    setPaidApprovalBusy(true)
    try {
      await decideApproval(paidApproval.id, false, 'Denied by user from chat.')
      setPaidApproval(null)
      setPaidRetryPrompt('')
      setNotice('Paid model denied. No paid API call was made.')
    } catch (reason) {
      setError(errorText(reason, 'Could not deny the paid model request.'))
    } finally {
      setPaidApprovalBusy(false)
    }
  }

  async function stopGeneration() {
    if (!sending || stopping) return
    setStopping(true)
    try {
      await api.post(`/chats/${encodeURIComponent(chatId)}/cancel`)
    } catch (reason) {
      setError(errorText(reason, 'Could not cancel generation.'))
      setStopping(false)
    }
  }

  async function saveTitle() {
    const next = titleDraft.trim()
    if (!next) return
    try {
      const updated = await api.patch<ChatRecord>(`/chats/${encodeURIComponent(chatId)}`, { title: next })
      setChat(current => (current ? { ...current, title: updated.title } : current))
      setEditingTitle(false)
      setError('')
    } catch (reason) {
      setError(errorText(reason, 'Could not rename the chat.'))
    }
  }

  async function startAutonomousRun() {
    if (!chat?.project_id) {
      setError('Autonomous runs require a project. Open a new chat and select a project, or start a run from Task History.')
      return
    }
    const goal = runGoal.trim() || lastUserPrompt.trim()
    if (goal.length < 4) {
      setError('Enter a goal of at least 4 characters for the autonomous run.')
      return
    }
    setRunBusy(true)
    setError('')
    try {
      const result = await api.post<{ id: string }>('/runs', {
        project_id: chat.project_id,
        goal,
        mode: runMode,
        chat_id: chatId,
      })
      setNotice(`Autonomous run ${result.id} started in the background. Track progress in Task History.`)
      setShowRunPanel(false)
    } catch (reason) {
      setError(reason instanceof ApiError && reason.status === 409 ? reason.message : errorText(reason, 'Could not start the run.'))
    } finally {
      setRunBusy(false)
    }
  }

  if (loading) {
    return (
      <section className="page-shell">
        <div className="loading-block">
          <Loader2 size={16} className="spin" /> Loading conversation…
        </div>
      </section>
    )
  }

  if (!chat) {
    return (
      <section className="page-shell">
        <PageHeader icon={<MessageSquare size={21} />} title="Chat unavailable" description="This conversation could not be loaded from the local runtime." />
        <div className="notice notice-error">{error || 'Chat not found.'}</div>
        <Link to="/history" className="ghost-button">
          Back to chat history
        </Link>
      </section>
    )
  }

  const providerChoices = manualChoices(providers)
  const selectedProvider = providerChoices.find(provider => provider.id === providerId)
  const models = modelOptions(selectedProvider)
  const paidPricing = paidApproval?.payload.pricing && typeof paidApproval.payload.pricing === 'object'
    ? paidApproval.payload.pricing as Record<string, unknown>
    : null

  return (
    <section className="page-shell chat-page">
      <div className="chat-header">
        <div className="chat-title-block">
          {editingTitle ? (
            <div className="inline-edit">
              <input
                className="input"
                value={titleDraft}
                onChange={event => setTitleDraft(event.target.value)}
                maxLength={80}
                aria-label="Chat title"
              />
              <button className="primary-button small-button" onClick={() => void saveTitle()}>
                <Check size={13} /> Save
              </button>
              <button className="ghost-button small-button" onClick={() => { setEditingTitle(false); setTitleDraft(chat.title) }}>
                <X size={13} />
              </button>
            </div>
          ) : (
            <div className="chat-title-row">
              <h1>{chat.title}</h1>
              <button className="ghost-button small-button" onClick={() => { setTitleDraft(chat.title); setEditingTitle(true) }}>
                Rename
              </button>
            </div>
          )}
          <p className="chat-meta-line">
            <span>{projectName}</span>
            <span>·</span>
            <span>Updated {formatDate(chat.updated_at)}</span>
            <span>·</span>
            <span className="mono">{shortId(chat.id)}</span>
          </p>
        </div>
        <div className="panel-actions">
          <Link to="/history" className="ghost-button small-button">
            History
          </Link>
          <button className="secondary-button small-button" onClick={() => { setRunGoal(lastUserPrompt); setShowRunPanel(value => !value) }}>
            <Activity size={14} /> Run autonomous
          </button>
        </div>
      </div>

      {paidApproval && paidApproval.status === 'pending' && (
        <section className="panel" aria-label="Paid model approval">
          <div className="panel-head">
            <div>
              <h2>Paid model approval required</h2>
              <p>This request is paused. No paid API call has been made.</p>
            </div>
            <span className="badge badge-unverified">APPROVAL REQUIRED</span>
          </div>
          <div className="panel-body">
            <p><strong>Provider:</strong> {String(paidApproval.payload.provider_id ?? 'Unknown')}</p>
            <p><strong>Model:</strong> <span className="mono">{String(paidApproval.payload.model ?? 'Unknown')}</span></p>
            <p><strong>Task:</strong> {String(paidApproval.payload.task_type ?? 'chat')}</p>
            <p><strong>Published price:</strong> {paidPricing && (typeof paidPricing.prompt_per_million_usd === 'number' || typeof paidPricing.completion_per_million_usd === 'number')
              ? `$ ${String(paidPricing.prompt_per_million_usd ?? 'unknown')} input / $ ${String(paidPricing.completion_per_million_usd ?? 'unknown')} output per 1M tokens`
              : 'Not available from provider metadata'}</p>
            <p className="field-hint">Approval is one-time and bound to this chat, provider, model, and task. Approving does not authorize other runs.</p>
            <div className="form-actions">
              <button className="primary-button" onClick={() => void approveAndRetryPaidModel()} disabled={paidApprovalBusy}>
                {paidApprovalBusy ? <Loader2 size={14} className="spin" /> : <ShieldCheck size={14} />} Approve &amp; retry once
              </button>
              <button className="secondary-button" onClick={() => void denyPaidModel()} disabled={paidApprovalBusy}>
                <X size={14} /> Deny
              </button>
              <Link to="/security" className="text-link">Review in Security Center</Link>
            </div>
          </div>
        </section>
      )}
      {showRunPanel && (
        <div className="panel run-panel">
          <div className="panel-head">
            <div>
              <h2>Start an autonomous multi-agent run</h2>
              <p>
                The deterministic planner will create specialist tasks for this project. File changes arrive as reviewable proposals only;
                nothing is written automatically.
              </p>
            </div>
            <button className="icon-button" onClick={() => setShowRunPanel(false)} aria-label="Close run panel">
              <X size={15} />
            </button>
          </div>
          <div className="panel-body form-grid two-col">
            <label className="form-field">
              <span>Goal</span>
              <textarea
                className="textarea"
                rows={3}
                value={runGoal}
                onChange={event => setRunGoal(event.target.value)}
                placeholder="What should the agent team accomplish?"
              />
            </label>
            <div className="form-field">
              <span>Plan depth</span>
              <div className="segmented">
                <button type="button" className={runMode === 'quick' ? 'chosen' : ''} onClick={() => setRunMode('quick')}>
                  Quick plan
                </button>
                <button type="button" className={runMode === 'full' ? 'chosen' : ''} onClick={() => setRunMode('full')}>
                  Full plan
                </button>
              </div>
              <p className="field-hint">
                {runMode === 'quick'
                  ? 'Planning, implementation, and review tasks.'
                  : 'Architecture, planning, implementation, security, QA, review, and documentation tasks.'}
              </p>
            </div>
            <div className="form-actions span-2">
              {!chat.project_id && <span className="field-hint">This chat has no project assigned, so autonomous runs are unavailable here.</span>}
              <button className="primary-button" onClick={() => void startAutonomousRun()} disabled={runBusy || !chat.project_id}>
                {runBusy ? <Loader2 size={14} className="spin" /> : <Bot size={14} />} Start run
              </button>
            </div>
          </div>
        </div>
      )}

      {error && (
        <div className="notice notice-error" role="alert">
          <AlertTriangle size={15} /> <span>{error}</span>
          {error.toLowerCase().includes('goal') || error.toLowerCase().includes('project') ? null : (
            <button className="ghost-button small-button" onClick={() => void loadChat().catch(reason => setError(errorText(reason)))}>
              <RefreshCw size={12} /> Reload chat
            </button>
          )}
        </div>
      )}
      {notice && (
        <div className="notice notice-info" role="status">
          <Activity size={15} /> <span>{notice}</span>
          {notice.includes('Autonomous run') && (
            <Link to="/tasks" className="text-link">
              Open Task History <ArrowRight size={12} />
            </Link>
          )}
        </div>
      )}

      <div className="chat-messages" ref={scrollRef}>
        {(chat.messages ?? []).length === 0 && !sending && (
          <div className="chat-empty">
            <Sparkles size={20} />
            <strong>Start the conversation</strong>
            <span>
              Ask a question or describe a task. Replies come from the provider chosen by your Model Router, or from the provider and
              model you select below.
            </span>
          </div>
        )}
        {(chat.messages ?? []).map(message => (
          <article key={message.id} className={`chat-bubble ${message.role === 'user' ? 'from-user' : 'from-assistant'} status-${message.status}`}>
            <header>
              <strong>{message.role === 'user' ? 'You' : 'NEXUS'}</strong>
              {message.role === 'assistant' && message.provider_id && (
                <span className="mono">
                  {message.provider_id}
                  {message.model ? ` · ${message.model}` : ''}
                </span>
              )}
              <time>{formatDate(message.created_at)}</time>
            </header>
            {message.status === 'error' ? (
              <p className="error-text">{message.error || 'The model request failed.'}</p>
            ) : (
              <div className="chat-content">{message.content || (message.status === 'streaming' ? '…' : '')}</div>
            )}
            {message.usage && typeof message.usage === 'object' && 'total_tokens' in message.usage && (
              <footer>
                <span>
                  {(message.usage as { total_tokens?: number }).total_tokens ?? 0} tokens
                  {(message.usage as { tokens_estimated?: boolean }).tokens_estimated ? ' (estimated)' : ''}
                </span>
              </footer>
            )}
          </article>
        ))}
        {sending && (
          <article className="chat-bubble from-assistant streaming">
            <header>
              <strong>NEXUS</strong>
              <span className="mono">
                {streamMeta.provider ? `${streamMeta.provider}${streamMeta.model ? ` · ${streamMeta.model}` : ''}` : 'Waiting for route…'}
              </span>
            </header>
            <div className="chat-content">
              {streamText || <span className="typing-indicator"><Loader2 size={14} className="spin" /> Generating…</span>}
            </div>
          </article>
        )}
      </div>

      <form
        className="chat-composer"
        onSubmit={event => {
          event.preventDefault()
          void sendMessage()
        }}
      >
        <textarea
          className="chat-input"
          value={draft}
          onChange={event => setDraft(event.target.value)}
          onKeyDown={event => {
            if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault()
              void sendMessage()
            }
          }}
          rows={3}
          placeholder="Message NEXUS… (Enter to send, Shift+Enter for a new line)"
          aria-label="Message"
          disabled={sending}
        />
        <div className="composer-context">
          <ModelModeSelector mode={mode} onChange={setMode} />
          <RouteSelectors
            providers={providers}
            providerId={providerId}
            setProviderId={setProviderId}
            modelId={modelId}
            setModelId={setModelId}
          />
          <div className="composer-actions">
            {sending ? (
              <button type="button" className="secondary-button" onClick={() => void stopGeneration()} disabled={stopping}>
                {stopping ? <Loader2 size={14} className="spin" /> : <Square size={14} />} Stop
              </button>
            ) : (
              <button type="submit" className="primary-button" disabled={!draft.trim()}>
                <Send size={14} /> Send
              </button>
            )}
          </div>
        </div>
      </form>
      <p className="chat-footnote">
        Responses are generated by the model you route to and may be inaccurate. {models.length === 0 && providerId ? 'No models found for the selected provider.' : ''}
      </p>
    </section>
  )
}
