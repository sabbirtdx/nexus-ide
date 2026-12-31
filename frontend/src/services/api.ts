import { API_BASE, RUNTIME_ORIGIN, runtimeOriginLabel } from './runtimeOrigin'

export { API_BASE, RUNTIME_ORIGIN, runtimeOriginLabel }

const TOKEN_STORAGE_KEY = 'nexus_access_token'

/** Bearer token for remote runtimes; stored per browser, never sent to loggers. */
export function getAccessToken(): string {
  try {
    return window.localStorage.getItem(TOKEN_STORAGE_KEY) ?? ''
  } catch {
    return ''
  }
}

/** Save (non-empty) or clear (empty) the remote-access token for this browser. */
export function setAccessToken(token: string): void {
  try {
    if (token) window.localStorage.setItem(TOKEN_STORAGE_KEY, token)
    else window.localStorage.removeItem(TOKEN_STORAGE_KEY)
  } catch {
    // Storage unavailable (private mode): tokens simply are not persisted.
  }
}

export function clearAccessToken(): void {
  setAccessToken('')
}

export function authHeaders(): Record<string, string> {
  const token = getAccessToken()
  return token ? { Authorization: `Bearer ${token}` } : {}
}

export class ApiError extends Error {
  status: number

  constructor(message: string, status: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

type QueryValue = string | number | boolean | null | undefined

export function withQuery(path: string, params: Record<string, QueryValue>): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== '') search.set(key, String(value))
  }
  const query = search.toString()
  return query ? `${path}?${query}` : path
}

function detailMessage(body: unknown, status: number): string {
  if (typeof body === 'object' && body !== null && 'detail' in body) {
    const detail = (body as { detail: unknown }).detail
    if (typeof detail === 'string') return detail
    if (Array.isArray(detail)) {
      return detail
        .map(item => {
          if (typeof item === 'object' && item !== null && 'msg' in item) return String((item as { msg: unknown }).msg)
          return JSON.stringify(item)
        })
        .join('; ')
    }
    try {
      return JSON.stringify(detail)
    } catch {
      return `Request failed with HTTP ${status}`
    }
  }
  return `Request failed with HTTP ${status}`
}

type RequestOptions = {
  method?: string
  body?: unknown
  signal?: AbortSignal
}

export async function apiRequest<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = 'GET', body, signal } = options
  const headers: Record<string, string> = { Accept: 'application/json', ...authHeaders() }
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  let response: Response
  try {
    response = await fetch(path.startsWith('http') ? path : `${API_BASE}${path}`, {
      method,
      headers,
      credentials: 'omit',
      cache: 'no-store',
      signal,
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    throw new ApiError(`Cannot reach the local runtime at ${runtimeOriginLabel()}. Is it running?`, 0)
  }
  if (!response.ok) {
    let payload: unknown = null
    try {
      payload = await response.json()
    } catch {
      payload = null
    }
    throw new ApiError(detailMessage(payload, response.status), response.status)
  }
  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}

export const api = {
  get: <T>(path: string, signal?: AbortSignal) => apiRequest<T>(path, { signal }),
  post: <T>(path: string, body?: unknown, signal?: AbortSignal) => apiRequest<T>(path, { method: 'POST', body, signal }),
  put: <T>(path: string, body?: unknown) => apiRequest<T>(path, { method: 'PUT', body }),
  patch: <T>(path: string, body?: unknown) => apiRequest<T>(path, { method: 'PATCH', body }),
  delete: <T>(path: string) => apiRequest<T>(path, { method: 'DELETE' }),
}

export type ApprovalRecord = {
  id: string
  kind: string
  subject_id: string
  status: string
  requested_by: string
  reason: string
  payload: Record<string, unknown>
  decision_note: string
  created_at: string
  decided_at: string | null
}

export async function createApproval(
  kind: string,
  subjectId: string,
  payload: Record<string, unknown>,
  reason = '',
): Promise<ApprovalRecord> {
  return api.post<ApprovalRecord>('/approvals', { kind, subject_id: subjectId, reason, payload })
}

export async function decideApproval(approvalId: string, approved: boolean, note = ''): Promise<ApprovalRecord> {
  return api.post<ApprovalRecord>(`/approvals/${encodeURIComponent(approvalId)}/decision`, { approved, note })
}

export function errorText(error: unknown, fallback = 'The request failed.'): string {
  if (error instanceof Error && error.message) return error.message
  return fallback
}

export type ChatStreamEvent = { type: string; [key: string]: unknown }

export async function streamChat(
  chatId: string,
  content: string,
  options: {
    providerId?: string
    model?: string
    mode?: 'free' | 'pro'
    approvalId?: string
    signal?: AbortSignal
    onEvent: (event: ChatStreamEvent) => void
  },
): Promise<void> {
  const body: Record<string, unknown> = { content }
  if (options.providerId) body.provider_id = options.providerId
  if (options.model) body.model = options.model
  if (options.mode) body.mode = options.mode
  if (options.approvalId) body.approval_id = options.approvalId
  let response: Response
  try {
    response = await fetch(`${API_BASE}/chats/${encodeURIComponent(chatId)}/messages/stream`, {
      method: 'POST',
      headers: { Accept: 'text/event-stream', 'Content-Type': 'application/json', ...authHeaders() },
      credentials: 'omit',
      body: JSON.stringify(body),
      signal: options.signal,
    })
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') return
    throw new ApiError(`Cannot reach the local runtime at ${runtimeOriginLabel()}. Is it running?`, 0)
  }
  if (!response.ok || !response.body) {
    let payload: unknown = null
    try {
      payload = await response.json()
    } catch {
      payload = null
    }
    throw new ApiError(detailMessage(payload, response.status), response.status)
  }
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  const flush = (frame: string) => {
    for (const line of frame.split('\n')) {
      if (!line.startsWith('data:')) continue
      const raw = line.slice(5).trim()
      if (!raw) continue
      try {
        options.onEvent(JSON.parse(raw) as ChatStreamEvent)
      } catch {
        // Ignore malformed frames rather than aborting the stream.
      }
    }
  }
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buffer = (buffer + decoder.decode(value, { stream: true })).replace(/\r\n?/g, '\n')
    let boundary = buffer.indexOf('\n\n')
    while (boundary !== -1) {
      flush(buffer.slice(0, boundary))
      buffer = buffer.slice(boundary + 2)
      boundary = buffer.indexOf('\n\n')
    }
  }
  buffer = (buffer + decoder.decode()).replace(/\r\n?/g, '\n')
  if (buffer.trim()) flush(buffer)
}

export type OpenCodeStreamEvent = {
  type: string
  event?: Record<string, unknown>
  session?: Record<string, unknown>
}

/** Consume the SSE stream of an OpenCode ACP session until it completes or closes. */
export async function streamOpenCodeSession(
  sessionId: string,
  afterId: number,
  onEvent: (event: OpenCodeStreamEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const path = `/opencode/sessions/${encodeURIComponent(sessionId)}/stream`
  let response: Response
  try {
    response = await fetch(`${API_BASE}${withQuery(path, { after_id: afterId || undefined })}`, {
      method: 'GET',
      headers: { Accept: 'text/event-stream', ...authHeaders() },
      credentials: 'omit',
      cache: 'no-store',
      signal,
    })
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') return
    throw new ApiError(`Cannot reach the local runtime at ${runtimeOriginLabel()}. Is it running?`, 0)
  }
  if (!response.ok || !response.body) {
    let payload: unknown = null
    try {
      payload = await response.json()
    } catch {
      payload = null
    }
    throw new ApiError(detailMessage(payload, response.status), response.status)
  }
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  const flush = (frame: string) => {
    for (const line of frame.split('\n')) {
      if (!line.startsWith('data:')) continue
      const raw = line.slice(5).trim()
      if (!raw) continue
      try {
        onEvent(JSON.parse(raw) as OpenCodeStreamEvent)
      } catch {
        // Ignore malformed frames rather than aborting the stream.
      }
    }
  }
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buffer = (buffer + decoder.decode(value, { stream: true })).replace(/\r\n?/g, '\n')
    let boundary = buffer.indexOf('\n\n')
    while (boundary !== -1) {
      flush(buffer.slice(0, boundary))
      buffer = buffer.slice(boundary + 2)
      boundary = buffer.indexOf('\n\n')
    }
  }
  buffer = (buffer + decoder.decode()).replace(/\r\n?/g, '\n')
  if (buffer.trim()) flush(buffer)
}

export type TerminalStreamEvent = { type: string; text?: string; reason?: string }

/** Consume the SSE stream of an interactive terminal session until it closes. */
export async function streamTerminalSession(
  sessionId: string,
  onEvent: (event: TerminalStreamEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  let response: Response
  try {
    response = await fetch(`${API_BASE}/terminal/sessions/${encodeURIComponent(sessionId)}/stream`, {
      method: 'GET',
      headers: { Accept: 'text/event-stream', ...authHeaders() },
      credentials: 'omit',
      cache: 'no-store',
      signal,
    })
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') return
    throw new ApiError(`Cannot reach the local runtime at ${runtimeOriginLabel()}. Is it running?`, 0)
  }
  if (!response.ok || !response.body) {
    let payload: unknown = null
    try {
      payload = await response.json()
    } catch {
      payload = null
    }
    throw new ApiError(detailMessage(payload, response.status), response.status)
  }
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  const flush = (frame: string) => {
    for (const line of frame.split('\n')) {
      if (!line.startsWith('data:')) continue
      const raw = line.slice(5).trim()
      if (!raw) continue
      try {
        onEvent(JSON.parse(raw) as TerminalStreamEvent)
      } catch {
        // Ignore malformed frames rather than aborting the stream.
      }
    }
  }
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buffer = (buffer + decoder.decode(value, { stream: true })).replace(/\r\n?/g, '\n')
    let boundary = buffer.indexOf('\n\n')
    while (boundary !== -1) {
      flush(buffer.slice(0, boundary))
      buffer = buffer.slice(boundary + 2)
      boundary = buffer.indexOf('\n\n')
    }
  }
  buffer = (buffer + decoder.decode()).replace(/\r\n?/g, '\n')
  if (buffer.trim()) flush(buffer)
}
