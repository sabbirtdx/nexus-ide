const API_BASE_URL = 'http://127.0.0.1:8765/api/v1'

export type TerminalCapability = {
  available: boolean
  sandbox: string
  reason: string | null
}
export type TerminalStatus = 'pending' | 'approved' | 'running' | 'succeeded' | 'failed' | 'cancelled' | 'blocked'
export type TerminalEvent = { id: number; event_type: string; message: string; created_at: string }
export type TerminalExecution = {
  id: string
  project_id: string
  proposal_id: string | null
  command_argv: string[]
  display_command: string
  status: TerminalStatus
  exit_code: number | null
  output: string | null
  error: string | null
  created_at: string
  updated_at: string
  started_at: string | null
  completed_at: string | null
  events?: TerminalEvent[]
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(API_BASE_URL + path, {
    ...init,
    headers: { Accept: 'application/json', ...(init?.body ? { 'Content-Type': 'application/json' } : {}), ...init?.headers },
    credentials: 'omit',
    cache: 'no-store',
  })
  if (!response.ok) {
    let message = 'Request failed with HTTP ' + response.status
    try {
      const body: unknown = await response.json()
      if (typeof body === 'object' && body !== null && 'detail' in body) message = String(body.detail)
    } catch { /* Keep the HTTP fallback. */ }
    throw new Error(message)
  }
  return response.json() as Promise<T>
}

export function getTerminalCapability(): Promise<TerminalCapability> {
  return request<TerminalCapability>('/terminal/capabilities')
}
export function listTerminalCommands(projectId: string): Promise<TerminalExecution[]> {
  return request<TerminalExecution[]>('/terminal/commands?project_id=' + encodeURIComponent(projectId))
}
export function createTerminalCommand(projectId: string, command: string, proposalId?: string): Promise<TerminalExecution> {
  return request<TerminalExecution>('/projects/' + encodeURIComponent(projectId) + '/terminal/commands', {
    method: 'POST', body: JSON.stringify({ command, proposal_id: proposalId || null }),
  })
}
export function getTerminalCommand(id: string): Promise<TerminalExecution> {
  return request<TerminalExecution>('/terminal/commands/' + encodeURIComponent(id))
}
export function approveTerminalCommand(id: string): Promise<TerminalExecution> {
  return request<TerminalExecution>('/terminal/commands/' + encodeURIComponent(id) + '/approve', { method: 'POST' })
}
export function executeTerminalCommand(id: string): Promise<TerminalExecution> {
  return request<TerminalExecution>('/terminal/commands/' + encodeURIComponent(id) + '/execute', { method: 'POST' })
}
export function cancelTerminalCommand(id: string): Promise<TerminalExecution> {
  return request<TerminalExecution>('/terminal/commands/' + encodeURIComponent(id) + '/cancel', { method: 'POST' })
}
