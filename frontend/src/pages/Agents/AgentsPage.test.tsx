import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import AgentsPage from './AgentsPage'

const PROJECT = {
  id: 'p1',
  name: 'Demo Project',
  description: '',
  workspace_path: '/tmp/demo',
  created_at: '2026-12-26T00:00:00+00:00',
  updated_at: '2026-12-26T00:00:00+00:00',
}

const STATUS_AVAILABLE = {
  available: true,
  supported: true,
  executable: '/usr/bin/opencode',
  version: '1.19.3',
  reason: '',
  status: 'available',
  protocol_version: 1,
  approval_required: true,
  approval_kind: 'paid_usage',
  active_sessions: 0,
  max_active_sessions: 2,
  max_prompt_chars: 12000,
  timeout_seconds: { default: 300, min: 1, max: 900 },
  capabilities: {},
  policy: { paid: 'Every session consumes a single-use paid_usage approval.' },
  limitations: ['Live model execution and authentication completion are not assumed.'],
}

const STATUS_UNAVAILABLE = {
  ...STATUS_AVAILABLE,
  available: false,
  supported: false,
  executable: null,
  version: null,
  status: 'unavailable',
  reason: 'OpenCode CLI is not installed.',
}

const DIAGNOSTIC_OK = {
  ok: true,
  available: true,
  executable: '/usr/bin/opencode',
  version: '1.19.3',
  checked_at: '2026-12-26T00:00:00+00:00',
  protocol_ok: true,
  protocol_version: 1,
  agent_name: 'OpenCode',
  agent_version: '1.19.3',
  auth_status: 'ready',
  auth_required: false,
  auth_methods: [],
  session_created: true,
  model: '9router/Coding',
  error: '',
  summary: 'OpenCode ACP initialized and accepted an empty session. No model call was made.',
}

const REQUIREMENT = {
  kind: 'paid_usage',
  subject_id: 'p1',
  payload: {
    provider_id: 'opencode-acp',
    model: 'opencode-configured',
    task_type: 'opencode_session',
    project_id: 'p1',
    prompt_sha256: 'a'.repeat(64),
    pricing: { prompt_per_million_usd: null, completion_per_million_usd: null },
  },
  reason: 'Allow one OpenCode ACP session using your configured OpenCode model/provider.',
  project_id: 'p1',
  project_name: 'Demo Project',
  disclosures: [
    'OpenCode uses its own configured provider/model; NEXUS cannot verify its pricing, so treat this as potentially paid usage.',
    'File edits happen in a disposable isolated copy.',
  ],
}

const APPROVAL = {
  id: 'appr1',
  kind: 'paid_usage',
  subject_id: 'p1',
  status: 'pending',
  requested_by: 'cli',
  reason: REQUIREMENT.reason,
  payload: REQUIREMENT.payload,
  decision_note: '',
  created_at: '2026-12-26T00:00:00+00:00',
  decided_at: null as string | null,
}

const CREATED_SESSION = {
  id: 'oc1',
  agent_run_id: 'run1',
  project_id: 'p1',
  approval_id: 'appr1',
  status: 'running',
  active: true,
  model: '9router/Coding',
  provider_id: 'opencode-acp',
  answer: '',
  stop_reason: '',
  notice: '',
  error: '',
  cancel_reason: '',
  proposals: [],
  conflicts: [],
  skipped: [],
  tool_calls: [],
  protocol_version: null,
  agent_name: 'OpenCode',
  agent_version: '',
  timeout_seconds: 300,
  usage: {},
  isolated_workspace_copy: true,
  last_event_id: 0,
  events: [],
  events_truncated: false,
  created_at: '2026-12-26T00:00:00+00:00',
  started_at: '2026-12-26T00:00:00+00:00',
  finished_at: null as string | null,
  finalized: false,
}

const COMPLETED_SESSION = {
  ...CREATED_SESSION,
  status: 'completed',
  active: false,
  protocol_version: 1,
  agent_version: '1.19.3',
  answer: 'Finished editing the README.',
  stop_reason: 'end_turn',
  proposals: [{ id: 'prop1', title: 'OpenCode: Update README', change_count: 1, paths: ['README.md'] }],
  skipped: [{ path: 'binary.bin', reason: 'binary file' }],
  tool_calls: [{ toolCallId: 'tool1', title: 'Edit README', kind: 'edit', status: 'completed', paths: ['README.md'] }],
  usage: { inputTokens: 10, outputTokens: 5, totalTokens: 15 },
  events: [],
  last_event_id: 5,
  finished_at: '2026-12-26T00:00:05+00:00',
  finalized: true,
}

const ACTIVE_SESSION = {
  ...CREATED_SESSION,
  id: 'oc-active',
  status: 'running',
  active: true,
  last_event_id: 1,
  events: [
    {
      id: 1,
      type: 'status',
      status: 'running',
      message: 'OpenCode ACP process started.',
      created_at: '2026-12-26T00:00:00+00:00',
    },
  ],
}

const CANCELLED_SESSION = {
  ...ACTIVE_SESSION,
  status: 'cancelled',
  active: false,
  cancel_reason: 'Cancelled by user from the Agents page.',
  finished_at: '2026-12-26T00:00:02+00:00',
  finalized: true,
}

const COMPLETE_FRAMES = [
  {
    type: 'event',
    event: { id: 1, type: 'status', status: 'running', message: 'OpenCode ACP process started.', created_at: '2026-12-26T00:00:00+00:00' },
  },
  {
    type: 'event',
    event: { id: 2, type: 'message', text: 'Finished ', created_at: '2026-12-26T00:00:01+00:00' },
  },
  {
    type: 'event',
    event: { id: 3, type: 'message', text: 'editing the README.', created_at: '2026-12-26T00:00:02+00:00' },
  },
  {
    type: 'event',
    event: { id: 4, type: 'permission', decision: 'allowed', kind: 'edit', paths: ['README.md'], reason: 'Inside isolated copy', created_at: '2026-12-26T00:00:03+00:00' },
  },
  {
    type: 'event',
    event: { id: 5, type: 'finished', status: 'completed', error: '', notice: '', cancel_reason: '', created_at: '2026-12-26T00:00:05+00:00' },
  },
  { type: 'complete', session: COMPLETED_SESSION },
]

function json(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function sseResponse(frames: unknown[]): Response {
  const encoder = new TextEncoder()
  const stream = new ReadableStream({
    start(controller) {
      for (const frame of frames) {
        controller.enqueue(encoder.encode(`data: ${JSON.stringify(frame)}\n\n`))
      }
      controller.close()
    },
  })
  return new Response(stream, { status: 200, headers: { 'Content-Type': 'text/event-stream' } })
}

function installFetchMock(
  options: {
    status?: Record<string, unknown>
    sessions?: Record<string, unknown>[]
    diagnostic?: Record<string, unknown>
    streamFrames?: unknown[]
    detail?: Record<string, unknown>
  } = {},
) {
  const calls: { url: string; method: string; body: string | null }[] = []
  let created = false
  let cancelled = false
  vi.stubGlobal(
    'fetch',
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const raw = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const url = new URL(raw, 'http://127.0.0.1:8765')
      const path = url.pathname.replace('/api/v1', '')
      const method = init?.method ?? 'GET'
      const body = typeof init?.body === 'string' ? init.body : null
      calls.push({ url: raw, method, body })

      if (path === '/projects') return Promise.resolve(json([PROJECT]))
      if (path === '/agents/roles') return Promise.resolve(json([]))
      if (path === '/agents/runs') return Promise.resolve(json([]))
      if (path === '/opencode/status') return Promise.resolve(json(options.status ?? STATUS_AVAILABLE))
      if (path === '/opencode/diagnose') {
        return Promise.resolve(json(options.diagnostic ?? DIAGNOSTIC_OK))
      }
      if (path === '/opencode/sessions/approval-requirements' && method === 'POST') {
        return Promise.resolve(json(REQUIREMENT))
      }
      if (path === '/opencode/sessions' && method === 'GET') {
        if (cancelled) return Promise.resolve(json([CANCELLED_SESSION]))
        if (created) return Promise.resolve(json([COMPLETED_SESSION]))
        return Promise.resolve(json(options.sessions ?? []))
      }
      if (path === '/opencode/sessions' && method === 'POST') {
        created = true
        return Promise.resolve(json(CREATED_SESSION))
      }
      if (path === '/approvals' && method === 'POST') return Promise.resolve(json(APPROVAL, 201))
      if (path === '/approvals/appr1/decision' && method === 'POST') {
        return Promise.resolve(json({ ...APPROVAL, status: 'approved', decided_at: '2026-12-26T00:00:01+00:00' }))
      }
      if (path === '/opencode/sessions/oc-active' && method === 'GET') {
        return Promise.resolve(json(options.detail ?? ACTIVE_SESSION))
      }
      if (path === '/opencode/sessions/oc-active/cancel' && method === 'POST') {
        cancelled = true
        return Promise.resolve(json(CANCELLED_SESSION))
      }
      if (path.startsWith('/opencode/sessions/') && path.endsWith('/stream') && method === 'GET') {
        return Promise.resolve(sseResponse(options.streamFrames ?? COMPLETE_FRAMES))
      }
      return Promise.resolve(json({ detail: `Unhandled ${method} ${path}` }, 404))
    }),
  )
  return calls
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/agents']}>
      <AgentsPage />
    </MemoryRouter>,
  )
}

async function openCodeSection(): Promise<HTMLElement> {
  const heading = await screen.findByRole('heading', { name: 'OpenCode local coding agent' }, { timeout: 10_000 })
  const section = heading.closest('section')
  if (!section) throw new Error('OpenCode section not found')
  return section as HTMLElement
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('AgentsPage OpenCode ACP integration', () => {
  it('loads status, runs diagnostics, starts an approval-bound session, streams events, and links proposals', async () => {
    const calls = installFetchMock()
    renderPage()
    const section = await openCodeSection()

    await within(section).findByText('OpenCode v1.19.3')
    expect(await within(section).findByText(/\/usr\/bin\/opencode/)).toBeTruthy()
    expect(within(section).getByText('ACP protocol v1')).toBeTruthy()

    fireEvent.click(within(section).getByRole('button', { name: /Diagnose/i }))
    await within(section).findByText('ACP diagnostics')
    expect(await within(section).findByText('auth: ready')).toBeTruthy()
    expect(within(section).getAllByText(/9router\/Coding/).length).toBeGreaterThan(0)
    expect(calls.some(call => call.method === 'POST' && call.url.endsWith('/opencode/diagnose'))).toBe(true)

    fireEvent.change(within(section).getByLabelText('Project workspace'), { target: { value: 'p1' } })
    fireEvent.change(within(section).getByLabelText(/Task prompt/), { target: { value: 'Update README' } })
    fireEvent.click(within(section).getByRole('button', { name: /Request paid_usage approval/i }))

    await within(section).findByText(/Pending approval appr1/i)
    expect(within(section).getByText(/treat this as potentially paid usage/i)).toBeTruthy()

    const requirementCall = calls.find(call => call.url.endsWith('/opencode/sessions/approval-requirements'))
    expect(JSON.parse(requirementCall!.body!)).toEqual({ project_id: 'p1', prompt: 'Update README' })
    const approvalCall = calls.find(call => call.method === 'POST' && call.url.endsWith('/approvals'))
    expect(JSON.parse(approvalCall!.body!)).toEqual({
      kind: 'paid_usage',
      subject_id: 'p1',
      reason: REQUIREMENT.reason,
      payload: REQUIREMENT.payload,
    })

    fireEvent.click(within(section).getByRole('button', { name: /Approve & start session/i }))
    expect(await within(section).findByText('Finished editing the README.')).toBeTruthy()

    const decisionCall = calls.find(call => call.url.endsWith('/approvals/appr1/decision'))
    expect(JSON.parse(decisionCall!.body!)).toEqual({
      approved: true,
      note: 'Approved on AI Agents page for one OpenCode ACP session.',
    })
    const sessionCall = calls.find(call => call.method === 'POST' && call.url.endsWith('/opencode/sessions'))
    expect(JSON.parse(sessionCall!.body!)).toEqual({
      project_id: 'p1',
      prompt: 'Update README',
      approval_id: 'appr1',
      timeout_seconds: 300,
    })

    const proposalLink = await within(section).findByRole('link', { name: /Review proposal/i })
    const href = proposalLink.getAttribute('href') || ''
    expect(href).toContain('/workspace?')
    expect(href).toContain('project=p1')
    expect(href).toContain('tab=proposals')
    expect(href).toContain('proposal=prop1')
    expect(within(section).getByText(/1 proposal/)).toBeTruthy()
    expect(within(section).getByText(/Timeline \(5 events/)).toBeTruthy()
    expect(within(section).getByText(/allowed · edit · README\.md/)).toBeTruthy()
    await waitFor(() => {
      expect(calls.filter(call => call.method === 'GET' && call.url.includes('/agents/runs')).length).toBeGreaterThan(1)
    })
  }, 30_000)

  it('disables the approval request when OpenCode is unavailable', async () => {
    installFetchMock({ status: STATUS_UNAVAILABLE, sessions: [] })
    renderPage()
    const section = await openCodeSection()

    expect(await within(section).findByText(/OpenCode CLI is not installed/i)).toBeTruthy()
    const requestButton = within(section).getByRole('button', { name: /Request paid_usage approval/i }) as HTMLButtonElement
    expect(requestButton.disabled).toBe(true)
    expect(within(section).getByText('Disabled: OpenCode is unavailable on this runtime.')).toBeTruthy()
  })

  it('reports authentication-required diagnostics without starting a session', async () => {
    const calls = installFetchMock({
      diagnostic: {
        ...DIAGNOSTIC_OK,
        ok: false,
        protocol_ok: true,
        session_created: false,
        auth_status: 'required',
        auth_required: true,
        auth_methods: [{ id: 'oauth', name: 'OpenCode login' }],
        model: null,
        summary: '',
        error: 'OpenCode authentication is required. Run `opencode auth login` manually in a terminal, then run diagnostics again.',
      },
    })
    renderPage()
    const section = await openCodeSection()

    fireEvent.click(within(section).getByRole('button', { name: /Diagnose/i }))
    expect(await within(section).findByText('AUTH_REQUIRED')).toBeTruthy()
    expect(await within(section).findByText(/Auth methods: OpenCode login/)).toBeTruthy()
    expect(within(section).getAllByText(/opencode auth login/i).length).toBeGreaterThan(0)
    expect(calls.some(call => call.method === 'POST' && call.url.endsWith('/opencode/sessions'))).toBe(false)
  }, 30_000)

  it('opens an active session and cancels it through the API', async () => {
    const calls = installFetchMock({ sessions: [ACTIVE_SESSION], detail: ACTIVE_SESSION, streamFrames: [] })
    renderPage()
    const section = await openCodeSection()

    fireEvent.click(await within(section).findByRole('button', { name: 'Open' }))
    const cancelButton = await within(section).findByRole('button', { name: /Cancel session/i })
    expect(await within(section).findByText(/Session oc-activ/i)).toBeTruthy()

    fireEvent.click(cancelButton)
    expect(await within(section).findByText(/OpenCode session cancelled/i)).toBeTruthy()
    expect(calls.some(call => call.method === 'POST' && call.url.endsWith('/opencode/sessions/oc-active/cancel'))).toBe(true)
    await waitFor(() => {
      expect(within(section).queryByRole('button', { name: /Cancel session/i })).toBeNull()
    })
  }, 30_000)
})
