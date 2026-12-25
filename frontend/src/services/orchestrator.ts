const API_BASE_URL = 'http://127.0.0.1:8765/api/v1'

export type PlanNode = {
  id: string
  role: 'planner' | 'architect' | 'frontend' | 'backend' | 'database' | 'security' | 'qa' | 'reviewer'
  title: string
  description: string
  depends_on: string[]
  status: 'planned'
  execution_enabled: false
}
export type PlanEvent = { id: number; event_type: string; message: string; created_at: string }
export type PlanSummary = {
  id: string; summary: string; status: 'awaiting_approval' | 'approved' | 'cancelled'
  model_provider: string; model_name: string; project_id: string | null; node_count: number; created_at: string; updated_at: string
}
export type OrchestratorPlan = {
  id: string; summary: string; user_prompt: string; project_id: string | null; nodes: PlanNode[]
  execution_policy: 'read_only_plan'
  status: 'awaiting_approval' | 'approved' | 'cancelled'
  requires_approval_before_execution: boolean
  topological_order: string[]; execution_started: false
  model: { provider: string; name: string; scope: 'local_device' }
  events: PlanEvent[]; created_at: string; updated_at: string
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(API_BASE_URL + path, {
    ...init,
    headers: { Accept: 'application/json', ...(init?.body ? { 'Content-Type': 'application/json' } : {}), ...init?.headers },
    credentials: 'omit',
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

export function createOrchestratorPlan(prompt: string, projectId?: string): Promise<OrchestratorPlan> {
  return request<OrchestratorPlan>('/orchestrator/plan', {
    method: 'POST', body: JSON.stringify({ prompt, project_id: projectId || null }),
  })
}
export function listOrchestratorPlans(): Promise<PlanSummary[]> {
  return request<PlanSummary[]>('/orchestrator/plans?limit=30')
}
export function getOrchestratorPlan(id: string): Promise<OrchestratorPlan> {
  return request<OrchestratorPlan>('/orchestrator/plans/' + encodeURIComponent(id))
}
export function approveOrchestratorPlan(id: string): Promise<OrchestratorPlan> {
  return request<OrchestratorPlan>('/orchestrator/plans/' + encodeURIComponent(id) + '/approve', { method: 'POST' })
}
export function cancelOrchestratorPlan(id: string): Promise<OrchestratorPlan> {
  return request<OrchestratorPlan>('/orchestrator/plans/' + encodeURIComponent(id) + '/cancel', { method: 'POST' })
}


export type AgentNodeRun = {
  node_id: string
  role: string
  title: string
  description: string
  depends_on: string
  status: 'queued' | 'running' | 'succeeded' | 'failed' | 'blocked' | 'cancelled'
  result: string | null
  error: string | null
  sequence_index: number
}
export type AgentRun = {
  id: string
  plan_id: string
  attempt: number
  status: 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled'
  execution_provider: string
  execution_model: string
  error: string | null
  nodes: AgentNodeRun[]
  events: { id: number; node_id: string | null; event_type: string; message: string; created_at: string }[]
}

export function executeOrchestratorPlan(id: string): Promise<AgentRun> {
  return request<AgentRun>('/orchestrator/plans/' + encodeURIComponent(id) + '/execute', { method: 'POST' })
}
export function getAgentRun(id: string): Promise<AgentRun> {
  return request<AgentRun>('/orchestrator/runs/' + encodeURIComponent(id))
}
export function getPlanRun(id: string): Promise<AgentRun> {
  return request<AgentRun>('/orchestrator/plans/' + encodeURIComponent(id) + '/run')
}
export function cancelAgentRun(id: string): Promise<AgentRun> {
  return request<AgentRun>('/orchestrator/runs/' + encodeURIComponent(id) + '/cancel', { method: 'POST' })
}

export function retryAgentRun(id: string): Promise<AgentRun> {
  return request<AgentRun>('/orchestrator/runs/' + encodeURIComponent(id) + '/retry', { method: 'POST' })
}
