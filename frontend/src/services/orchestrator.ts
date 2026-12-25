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

export type OrchestratorPlan = {
  id: string
  summary: string
  user_prompt: string
  nodes: PlanNode[]
  execution_policy: 'read_only_plan'
  requires_approval_before_execution: true
  topological_order: string[]
  execution_started: false
  model: { provider: string; name: string; scope: 'local_device' }
}

async function readError(response: Response): Promise<string> {
  try {
    const body: unknown = await response.json()
    if (typeof body === 'object' && body !== null && 'detail' in body) return String(body.detail)
  } catch {
    // Use the HTTP status when the response is not JSON.
  }
  return \`Planning request failed with HTTP \${response.status}\`
}

export async function createOrchestratorPlan(prompt: string): Promise<OrchestratorPlan> {
  const response = await fetch(\`\${API_BASE_URL}/orchestrator/plan\`, {
    method: 'POST',
    headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
    credentials: 'omit',
    body: JSON.stringify({ prompt }),
  })
  if (!response.ok) throw new Error(await readError(response))
  return response.json() as Promise<OrchestratorPlan>
}
