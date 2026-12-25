export type ProposalStatus = 'pending' | 'approved' | 'applied' | 'rejected' | 'conflict'

export type CodeProposal = {
  id: string
  task_id: string | null
  run_id: string | null
  project_id: string
  path: string
  original_sha256: string | null
  original_content: string
  proposed_content: string
  status: ProposalStatus
  applied_sha256: string | null
  created_at: string
  updated_at: string
}

const API_BASE_URL = 'http://127.0.0.1:8765/api/v1'

async function readError(response: Response): Promise<string> {
  try {
    const body: unknown = await response.json()
    if (typeof body === 'object' && body !== null && 'detail' in body) return String(body.detail)
  } catch {
    // Fall through to the HTTP status.
  }
  return `Request failed with HTTP ${response.status}`
}

async function request<T>(path: string, method: 'GET' | 'POST' = 'GET'): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    method,
    headers: { Accept: 'application/json' },
    cache: 'no-store',
    credentials: 'omit',
  })
  if (!response.ok) throw new Error(await readError(response))
  return response.json() as Promise<T>
}

export function listProposals(taskId: string): Promise<CodeProposal[]> {
  return request(`/tasks/${encodeURIComponent(taskId)}/proposals`)
}

export function generateProposals(taskId: string): Promise<CodeProposal[]> {
  return request(`/tasks/${encodeURIComponent(taskId)}/proposals/generate`, 'POST')
}

export function approveProposal(proposalId: string): Promise<CodeProposal> {
  return request(`/proposals/${encodeURIComponent(proposalId)}/approve`, 'POST')
}

export function rejectProposal(proposalId: string): Promise<CodeProposal> {
  return request(`/proposals/${encodeURIComponent(proposalId)}/reject`, 'POST')
}

export function applyProposal(proposalId: string): Promise<CodeProposal> {
  return request(`/proposals/${encodeURIComponent(proposalId)}/apply`, 'POST')
}

export function listRunProposals(runId: string): Promise<CodeProposal[]> {
  return request('/orchestrator/runs/' + encodeURIComponent(runId) + '/proposals')
}

export function generateRunProposals(runId: string): Promise<CodeProposal[]> {
  return request('/orchestrator/runs/' + encodeURIComponent(runId) + '/proposals/generate', 'POST')
}
