export type ProjectRecord = {
  id: string
  name: string
  description: string
  workspace_path: string
  created_at: string
  updated_at: string
}

export type CreateProjectInput = {
  name: string
  description: string
}

const API_BASE_URL = 'http://127.0.0.1:8765/api/v1'

async function readError(response: Response): Promise<string> {
  try {
    const body: unknown = await response.json()
    if (typeof body === 'object' && body !== null && 'detail' in body) {
      return String(body.detail)
    }
  } catch {
    // Fall through to a generic HTTP error.
  }
  return `Request failed with HTTP ${response.status}`
}

export async function listProjects(signal?: AbortSignal): Promise<ProjectRecord[]> {
  const response = await fetch(`${API_BASE_URL}/projects`, {
    method: 'GET',
    headers: { Accept: 'application/json' },
    cache: 'no-store',
    credentials: 'omit',
    signal,
  })
  if (!response.ok) throw new Error(await readError(response))
  return response.json() as Promise<ProjectRecord[]>
}

export async function createProject(input: CreateProjectInput): Promise<ProjectRecord> {
  const response = await fetch(`${API_BASE_URL}/projects`, {
    method: 'POST',
    headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
    credentials: 'omit',
    body: JSON.stringify(input),
  })
  if (!response.ok) throw new Error(await readError(response))
  return response.json() as Promise<ProjectRecord>
}
