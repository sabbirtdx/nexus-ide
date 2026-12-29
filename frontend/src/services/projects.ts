import { API_BASE, authHeaders } from './api'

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

export type WorkspaceEntry = {
  name: string
  path: string
  kind: 'directory' | 'file'
  size_bytes: number | null
  modified_at: string
}

export type WorkspaceListing = {
  project_id: string
  current_path: string
  parent_path: string | null
  entries: WorkspaceEntry[]
  truncated: boolean
}

export type WorkspaceFileContent = {
  project_id: string
  path: string
  size_bytes: number
  content: string
  sha256: string
  encoding: 'utf-8'
}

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
  const response = await fetch(`${API_BASE}/projects`, {
    method: 'GET',
    headers: { Accept: 'application/json', ...authHeaders() },
    cache: 'no-store',
    credentials: 'omit',
    signal,
  })
  if (!response.ok) throw new Error(await readError(response))
  return response.json() as Promise<ProjectRecord[]>
}

export async function getProject(projectId: string, signal?: AbortSignal): Promise<ProjectRecord> {
  const response = await fetch(`${API_BASE}/projects/${encodeURIComponent(projectId)}`, {
    method: 'GET',
    headers: { Accept: 'application/json', ...authHeaders() },
    cache: 'no-store',
    credentials: 'omit',
    signal,
  })
  if (!response.ok) throw new Error(await readError(response))
  return response.json() as Promise<ProjectRecord>
}

export async function createProject(input: CreateProjectInput): Promise<ProjectRecord> {
  const response = await fetch(`${API_BASE}/projects`, {
    method: 'POST',
    headers: { Accept: 'application/json', 'Content-Type': 'application/json', ...authHeaders() },
    credentials: 'omit',
    body: JSON.stringify(input),
  })
  if (!response.ok) throw new Error(await readError(response))
  return response.json() as Promise<ProjectRecord>
}

export async function listProjectFiles(projectId: string, path = '', signal?: AbortSignal): Promise<WorkspaceListing> {
  const query = path ? `?path=${encodeURIComponent(path)}` : ''
  const response = await fetch(`${API_BASE}/projects/${encodeURIComponent(projectId)}/files${query}`, {
    method: 'GET',
    headers: { Accept: 'application/json', ...authHeaders() },
    cache: 'no-store',
    credentials: 'omit',
    signal,
  })
  if (!response.ok) throw new Error(await readError(response))
  return response.json() as Promise<WorkspaceListing>
}

export async function readProjectFile(projectId: string, path: string, signal?: AbortSignal): Promise<WorkspaceFileContent> {
  const query = new URLSearchParams({ path })
  const response = await fetch(`${API_BASE}/projects/${encodeURIComponent(projectId)}/files/content?${query.toString()}`, {
    method: 'GET',
    headers: { Accept: 'application/json', ...authHeaders() },
    cache: 'no-store',
    credentials: 'omit',
    signal,
  })
  if (!response.ok) throw new Error(await readError(response))
  return response.json() as Promise<WorkspaceFileContent>
}

export type WorkspaceFileWriteResult = {
  project_id: string
  path: string
  size_bytes: number
  sha256: string
  created: boolean
}

export async function writeProjectFile(
  projectId: string,
  path: string,
  content: string,
  expectedSha256: string,
): Promise<WorkspaceFileWriteResult> {
  const response = await fetch(`${API_BASE}/projects/${encodeURIComponent(projectId)}/files/content`, {
    method: 'PUT',
    headers: { Accept: 'application/json', 'Content-Type': 'application/json', ...authHeaders() },
    credentials: 'omit',
    body: JSON.stringify({ path, content, expected_sha256: expectedSha256 }),
  })
  if (!response.ok) throw new Error(await readError(response))
  return response.json() as Promise<WorkspaceFileWriteResult>
}

export type WorkspaceFileDiff = {
  project_id: string
  from_path: string
  to_path: string
  lines_added: number
  lines_removed: number
  diff: string[]
}

export async function diffProjectFiles(
  projectId: string,
  fromPath: string,
  toPath: string,
  signal?: AbortSignal,
): Promise<WorkspaceFileDiff> {
  const query = new URLSearchParams({ from_path: fromPath, to_path: toPath })
  const response = await fetch(`${API_BASE}/projects/${encodeURIComponent(projectId)}/files/diff?${query.toString()}`, {
    method: 'GET',
    headers: { Accept: 'application/json', ...authHeaders() },
    cache: 'no-store',
    credentials: 'omit',
    signal,
  })
  if (!response.ok) throw new Error(await readError(response))
  return response.json() as Promise<WorkspaceFileDiff>
}
