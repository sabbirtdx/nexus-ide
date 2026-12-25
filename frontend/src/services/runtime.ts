export type RuntimeHealthResponse = {
  status: string
  service: string
  version: string
  timestamp: string
}

const RUNTIME_BASE_URL = 'http://127.0.0.1:8765'

export async function checkRuntimeHealth(signal: AbortSignal): Promise<RuntimeHealthResponse> {
  const response = await fetch(`${RUNTIME_BASE_URL}/api/v1/health`, {
    method: 'GET',
    headers: { Accept: 'application/json' },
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
