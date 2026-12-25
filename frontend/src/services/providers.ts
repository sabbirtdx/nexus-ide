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
