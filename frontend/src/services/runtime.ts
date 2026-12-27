import { API_BASE, authHeaders } from './api'

export type RuntimeHealthResponse = {
  status: string
  service: string
  version: string
  timestamp: string
}

export async function checkRuntimeHealth(signal: AbortSignal): Promise<RuntimeHealthResponse> {
  const response = await fetch(`${API_BASE}/health`, {
    method: 'GET',
    headers: { Accept: 'application/json', ...authHeaders() },
    cache: 'no-store',
    credentials: 'omit',
    signal,
  })

  if (!response.ok) {
    throw new Error(`Runtime health check failed with HTTP ${response.status}`)
  }

  const payload: unknown = await response.json()
  if (
    typeof payload !== 'object' ||
    payload === null ||
    !('status' in payload) ||
    !('service' in payload) ||
    !('version' in payload) ||
    payload.status !== 'ok' ||
    payload.service !== 'nexus-ide-runtime' ||
    typeof payload.version !== 'string'
  ) {
    throw new Error('Runtime returned an invalid health response')
  }

  return payload as RuntimeHealthResponse
}
