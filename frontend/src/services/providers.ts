export type OllamaStatus = {
  provider: 'ollama'
  status: 'connected' | 'offline'
  model_count: number
  endpoint: string
}

export type OllamaModel = {
  name: string
  size: number | null
  modified_at: string | null
}

export type OllamaReply = {
  provider: 'ollama'
  model: string
  response: string
  done: boolean
  total_duration: number | null
}

const API_BASE_URL = 'http://127.0.0.1:8765/api/v1'

async function parseResponse<T>(response: Response): Promise<T> {
  if (!response.ok) {
    let message = `Request failed with HTTP ${response.status}`
    try {
      const body: unknown = await response.json()
      if (typeof body === 'object' && body !== null && 'detail' in body) message = String(body.detail)
    } catch { /* Keep HTTP fallback. */ }
    throw new Error(message)
  }
  return response.json() as Promise<T>
}

export async function getOllamaStatus(signal?: AbortSignal): Promise<OllamaStatus> {
  const response = await fetch(`${API_BASE_URL}/providers/ollama/status`, {
    headers: { Accept: 'application/json' }, cache: 'no-store', credentials: 'omit', signal,
  })
  return parseResponse<OllamaStatus>(response)
}

export async function getOllamaModels(signal?: AbortSignal): Promise<OllamaModel[]> {
  const response = await fetch(`${API_BASE_URL}/providers/ollama/models`, {
    headers: { Accept: 'application/json' }, cache: 'no-store', credentials: 'omit', signal,
  })
  const body = await parseResponse<{ provider: string; models: OllamaModel[] }>(response)
  return body.models
}

export async function sendOllamaPrompt(model: string, prompt: string): Promise<OllamaReply> {
  const response = await fetch(`${API_BASE_URL}/providers/ollama/chat`, {
    method: 'POST',
    headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
    credentials: 'omit',
    body: JSON.stringify({ model, prompt }),
  })
  return parseResponse<OllamaReply>(response)
}

export type LocalProvider = 'ollama' | 'openai_compatible'
export type CompatibleStatus = {
  provider: 'openai_compatible'
  status: 'connected' | 'offline'
  model_count: number
  endpoint: string
}
export type CompatibleReply = {
  provider: 'openai_compatible'
  model: string
  response: string
  done: boolean
  total_duration: number | null
  total_tokens: number | null
}

export async function getCompatibleStatus(signal?: AbortSignal): Promise<CompatibleStatus> {
  const response = await fetch(`${API_BASE_URL}/providers/openai-compatible/status`, {
    headers: { Accept: 'application/json' }, cache: 'no-store', credentials: 'omit', signal,
  })
  return parseResponse<CompatibleStatus>(response)
}

export async function getCompatibleModels(signal?: AbortSignal): Promise<{ name: string }[]> {
  const response = await fetch(`${API_BASE_URL}/providers/openai-compatible/models`, {
    headers: { Accept: 'application/json' }, cache: 'no-store', credentials: 'omit', signal,
  })
  const body = await parseResponse<{ provider: string; models: { name: string }[] }>(response)
  return body.models
}

export async function sendCompatiblePrompt(model: string, prompt: string): Promise<CompatibleReply> {
  const response = await fetch(`${API_BASE_URL}/providers/openai-compatible/chat`, {
    method: 'POST',
    headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
    credentials: 'omit',
    body: JSON.stringify({ model, prompt }),
  })
  return parseResponse<CompatibleReply>(response)
}

export type LocalRouteTask = 'chat' | 'coding' | 'reasoning'
export type LocalModelRoute = {
  policy: 'local_only'
  task_type: LocalRouteTask
  provider: LocalProvider
  provider_label: string
  model: string
  endpoint: string
  execution_scope: 'local_device'
  reason: string
  hosted_fallback: false
}

export async function recommendLocalModel(
  taskType: LocalRouteTask,
  preferredProvider?: LocalProvider,
): Promise<LocalModelRoute> {
  const response = await fetch(`${API_BASE_URL}/models/route`, {
    method: 'POST',
    headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
    credentials: 'omit',
    body: JSON.stringify({ task_type: taskType, preferred_provider: preferredProvider }),
  })
  return parseResponse<LocalModelRoute>(response)
}
