export type TaskStatus =
  | 'awaiting_approval'
  | 'queued'
  | 'running'
  | 'succeeded'
  | 'failed'
  | 'cancelled'

export type TaskRecord = {
  id: string
  title: string
  prompt: string
  status: TaskStatus
  project_id: string | null
  created_at: string
  updated_at: string
  result?: string | null
  execution_provider?: string | null
  execution_model?: string | null
  error?: string | null
  started_at?: string | null
  completed_at?: string | null
}

export type TaskEvent = {
  id: number
  event_type: string
  from_status: string | null
  to_status: string
  message: string
  created_at: string
}

export type TaskDetail = TaskRecord & { events: TaskEvent[] }

const API_BASE_URL = 'http://127.0.0.1:8765/api/v1'

async function readError(response: Response): Promise<string> {
  try {
    const body: unknown = await response.json()
    if (typeof body === 'object' && body !== null && 'detail' in body) {
      return String(body.detail)
    }
  } catch {
    // Fall through to the HTTP status.
  }
  return `Request failed with HTTP ${response.status}`
}

export async function listTasks(signal?: AbortSignal): Promise<TaskRecord[]> {
  const response = await fetch(`${API_BASE_URL}/tasks?limit=100`, {
    headers: { Accept: 'application/json' },
    cache: 'no-store',
    credentials: 'omit',
    signal,
  })
  if (!response.ok) throw new Error(await readError(response))
  return response.json() as Promise<TaskRecord[]>
}

export async function createTask(title: string, prompt: string, projectId?: string): Promise<TaskRecord> {
  const response = await fetch(`${API_BASE_URL}/tasks`, {
    method: 'POST',
    headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
    credentials: 'omit',
    body: JSON.stringify({ title, prompt, project_id: projectId || null }),
  })
  if (!response.ok) throw new Error(await readError(response))
  return response.json() as Promise<TaskRecord>
}

export async function approveTask(taskId: string): Promise<TaskRecord> {
  const response = await fetch(`${API_BASE_URL}/tasks/${encodeURIComponent(taskId)}/approve`, {
    method: 'POST',
    headers: { Accept: 'application/json' },
    credentials: 'omit',
  })
  if (!response.ok) throw new Error(await readError(response))
  return response.json() as Promise<TaskRecord>
}

export async function cancelTask(taskId: string): Promise<TaskRecord> {
  const response = await fetch(`${API_BASE_URL}/tasks/${encodeURIComponent(taskId)}/cancel`, {
    method: 'POST',
    headers: { Accept: 'application/json' },
    credentials: 'omit',
  })
  if (!response.ok) throw new Error(await readError(response))
  return response.json() as Promise<TaskRecord>
}

export async function getTask(taskId: string, signal?: AbortSignal): Promise<TaskDetail> {
  const response = await fetch(`${API_BASE_URL}/tasks/${encodeURIComponent(taskId)}`, {
    headers: { Accept: 'application/json' },
    cache: 'no-store',
    credentials: 'omit',
    signal,
  })
  if (!response.ok) throw new Error(await readError(response))
  return response.json() as Promise<TaskDetail>
}


export async function executeTask(taskId: string): Promise<TaskRecord> {
  const response = await fetch(`${API_BASE_URL}/tasks/${encodeURIComponent(taskId)}/execute`, {
    method: 'POST',
    headers: { Accept: 'application/json' },
    credentials: 'omit',
  })
  if (!response.ok) throw new Error(await readError(response))
  return response.json() as Promise<TaskRecord>
}
