import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import TerminalPage from './TerminalPage'

const PROJECT = {
  id: 'p1',
  name: 'Demo Project',
  description: '',
  workspace_path: '/tmp/demo',
  created_at: '2026-12-26T00:00:00+00:00',
  updated_at: '2026-12-26T00:00:00+00:00',
}

const STATUS_AVAILABLE = {
  supported: true,
  status: 'available',
  approval_required: true,
  fallback_to_host: false,
  sandbox: {
    tool: 'bwrap',
    available: true,
    reason: '',
    architecture: 'x86_64',
    network: 'denied',
    filesystem: 'bind-project',
    fallback_to_host: false,
  },
  capabilities: { execute: true, streaming_output: true, interactive_shell: true, network_access: false },
  blocked_reason: '',
  requirements: ['bubblewrap (bwrap) binary', 'Linux user namespaces enabled'],
}

const STATUS_BLOCKED = {
  ...STATUS_AVAILABLE,
  supported: false,
  status: 'blocked',
  sandbox: { ...STATUS_AVAILABLE.sandbox, available: false, reason: 'user namespaces unavailable' },
  capabilities: { execute: false, streaming_output: false, interactive_shell: false, network_access: false },
  blocked_reason: 'user namespaces unavailable',
}

const APPROVAL = {
  id: 'appr1',
  kind: 'terminal_interactive',
  subject_id: 'p1',
  status: 'pending',
  requested_by: 'cli',
  reason: 'Open an interactive sandboxed shell session.',
  payload: { project_id: 'p1' },
  decision_note: '',
  created_at: '2026-12-26T00:00:00+00:00',
  decided_at: null as string | null,
}

const SESSION = {
  id: 'sess1',
  project_id: 'p1',
  created_at: '2026-12-26T00:00:00+00:00',
  closed: false,
  exit_reason: '',
  output: 'NEXUS fake shell ready\n',
  cursor: 0,
  idle_timeout_seconds: 600,
  max_session_seconds: 3600,
}

function json(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function sseResponse(): Response {
  const encoder = new TextEncoder()
  const stream = new ReadableStream({
    start(controller) {
      controller.enqueue(encoder.encode('data: {"type":"output","text":"echo> ls\\n"}\n\n'))
      // Keep the stream open: the test closes the session through the API.
    },
  })
  return new Response(stream, { status: 200, headers: { 'Content-Type': 'text/event-stream' } })
}

function installFetchMock(status: Record<string, unknown> = STATUS_AVAILABLE) {
  const calls: { url: string; method: string; body: string | null }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const raw = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const url = new URL(raw, 'http://127.0.0.1:8765')
      const path = url.pathname.replace('/api/v1', '')
      const method = init?.method ?? 'GET'
      const body = typeof init?.body === 'string' ? init.body : null
      calls.push({ url: raw, method, body })

      if (path === '/terminal/status') return Promise.resolve(json(status))
      if (path === '/terminal/runs') return Promise.resolve(json([]))
      if (path === '/projects') return Promise.resolve(json([PROJECT]))
      if (path === '/terminal/sessions' && method === 'GET') return Promise.resolve(json([]))
      if (path === '/terminal/sessions' && method === 'POST') return Promise.resolve(json(SESSION))
      if (path === '/terminal/sessions/sess1/input') return Promise.resolve(json(SESSION))
      if (path === '/terminal/sessions/sess1' && method === 'DELETE') {
        return Promise.resolve(json({ ...SESSION, closed: true, exit_reason: 'closed' }))
      }
      if (path.endsWith('/stream')) return Promise.resolve(sseResponse())
      if (path === '/approvals' && method === 'POST') return Promise.resolve(json(APPROVAL))
      if (path === '/approvals/appr1/decision') {
        return Promise.resolve(json({ ...APPROVAL, status: 'approved', decided_at: '2026-12-26T00:00:01+00:00' }))
      }
      return Promise.resolve(json({ detail: `Unhandled ${method} ${path}` }, 404))
    }),
  )
  return calls
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/terminal']}>
      <TerminalPage />
    </MemoryRouter>,
  )
}

async function interactiveSection(): Promise<HTMLElement> {
  const heading = await screen.findByRole('heading', { name: 'Interactive session' }, { timeout: 10_000 })
  const section = heading.closest('section')
  if (!section) throw new Error('Interactive session section not found')
  return section as HTMLElement
}

async function openSessionViaApproval() {
  const section = await interactiveSection()
  const projectSelect = within(section).getByLabelText('Project workspace')
  fireEvent.change(projectSelect, { target: { value: 'p1' } })
  fireEvent.click(within(section).getByRole('button', { name: /Create session approval/i }))
  fireEvent.click(await within(section).findByRole('button', { name: /Approve & open/i }))
  await within(section).findByText(/Session sess1/i)
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('TerminalPage interactive session', () => {
  it('creates an approval, opens a session, streams output, sends input, and closes', async () => {
    const calls = installFetchMock()
    renderPage()

    await openSessionViaApproval()

    await screen.findByText(/Interactive session open/i)
    expect(await screen.findByText(/NEXUS fake shell ready/)).toBeTruthy()
    expect(await screen.findByText(/echo> ls/)).toBeTruthy()

    const approvalCall = calls.find(call => call.method === 'POST' && call.url.includes('/approvals') && !call.url.includes('decision'))
    expect(approvalCall).toBeTruthy()
    expect(JSON.parse(approvalCall!.body!)).toMatchObject({ kind: 'terminal_interactive', subject_id: 'p1' })

    const sessionCall = calls.find(call => call.method === 'POST' && call.url.endsWith('/terminal/sessions'))
    expect(sessionCall).toBeTruthy()
    expect(JSON.parse(sessionCall!.body!)).toEqual({ project_id: 'p1', approval_id: 'appr1' })

    const inputField = await screen.findByLabelText('Session input')
    fireEvent.change(inputField, { target: { value: 'ls\n' } })
    fireEvent.click(within(await interactiveSection()).getByRole('button', { name: /^Send$/i }))
    await waitFor(() => {
      expect(calls.some(call => call.method === 'POST' && call.url.includes('/input') && call.body?.includes('ls'))).toBe(true)
    }, { timeout: 10_000 })

    fireEvent.click(within(await interactiveSection()).getByRole('button', { name: /Close session/i }))
    await screen.findByText(/Session closed \(closed\)/i)
    expect(calls.some(call => call.method === 'DELETE' && call.url.includes('/terminal/sessions/sess1'))).toBe(true)
  }, 30_000)

  it('keeps the session button disabled when the sandbox is unavailable', async () => {
    installFetchMock(STATUS_BLOCKED)
    renderPage()

    const section = await interactiveSection()
    const button = within(section).getByRole('button', { name: /Create session approval/i })
    expect((button as HTMLButtonElement).disabled).toBe(true)
    expect(within(section).getByText(/terminal sandbox is not available on this host/i)).toBeTruthy()
  }, 20_000)
})
