import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import MarketplacePage from './MarketplacePage'

const PROJECT = {
  id: 'p1',
  name: 'Demo Project',
  description: '',
  workspace_path: '/tmp/demo',
  created_at: '2026-12-26T00:00:00+00:00',
  updated_at: '2026-12-26T00:00:00+00:00',
}

const INSTALL_APPROVAL_PAYLOAD = {
  plugin_id: 'perm-plugin',
  version: '0.1.0',
  manifest_sha256: 'a'.repeat(64),
}

const APPROVAL = {
  id: 'appr1',
  kind: 'plugin_install',
  subject_id: 'perm-plugin',
  status: 'pending',
  requested_by: 'local-user',
  reason: 'Install plugin Perm Plugin from the local catalog.',
  payload: INSTALL_APPROVAL_PAYLOAD,
  decision_note: '',
  created_at: '2026-12-26T00:00:00+00:00',
  decided_at: null as string | null,
}

type Grant = {
  id: string
  subject_type: string
  subject_id: string
  tool_name: string
  permission: string
  scope: Record<string, unknown>
  created_at: string
  revoked_at: string | null
  active: boolean
}

function json(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function installFetchMock() {
  const calls: { url: string; method: string; body: string | null }[] = []
  let installed = false
  let grants: Grant[] = []

  const catalogItem = (isInstalled: boolean) => ({
    id: 'perm-plugin',
    name: 'Perm Plugin',
    version: '0.1.0',
    description: 'Permission-only plugin.',
    author: 'NEXUS',
    source: 'perm-plugin.json',
    permissions: [{ tool_name: 'memory.search', permission: 'allow' }],
    mcp: null,
    approval_payload: INSTALL_APPROVAL_PAYLOAD,
    installed: isInstalled,
    status: isInstalled ? 'installed' : 'available',
    mcp_server_id: null,
  })

  const report = () => ({
    plugin_id: 'perm-plugin',
    requested: [
      {
        tool_name: 'memory.search',
        permission: 'allow',
        grants: grants
          .filter(grant => grant.active)
          .map(grant => ({
            subject_type: grant.subject_type,
            subject_id: grant.subject_id,
            permission: grant.permission,
          })),
      },
    ],
    grants: grants.filter(grant => grant.active),
    note: 'Grants are subject-scoped (agent role or project), enforced by the tool permission broker.',
  })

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
      if (path === '/agents/roles') {
        return Promise.resolve(
          json([
            { id: 'backend', name: 'Backend' },
            { id: 'frontend', name: 'Frontend' },
          ]),
        )
      }
      if (path === '/marketplace' && method === 'GET') {
        return Promise.resolve(
          json({
            plugin_dir: '/repo/plugins',
            catalog: [catalogItem(installed)],
            issues: [{ source: 'bad-id.json', error: 'id must match ^[a-z0-9][a-z0-9-]{1,40}$.' }],
            installed_count: installed ? 1 : 0,
            trust_note: 'Local catalog only: no remote registry.',
          }),
        )
      }
      if (path === '/approvals' && method === 'POST') return Promise.resolve(json(APPROVAL, 201))
      if (path === '/approvals/appr1/decision') {
        return Promise.resolve(json({ ...APPROVAL, status: 'approved', decided_at: '2026-12-26T00:00:01+00:00' }))
      }
      if (path === '/marketplace/plugins/perm-plugin/install' && method === 'POST') {
        installed = true
        return Promise.resolve(json(catalogItem(true), 201))
      }
      if (path === '/marketplace/plugins/perm-plugin/permissions' && method === 'GET') {
        return Promise.resolve(json(report()))
      }
      if (path === '/marketplace/plugins/perm-plugin/permissions' && method === 'POST') {
        const payload = JSON.parse(body!) as Record<string, string>
        const grant: Grant = {
          id: `grant-${grants.length + 1}`,
          subject_type: payload.subject_type,
          subject_id: payload.subject_id,
          tool_name: payload.tool_name,
          permission: payload.permission,
          scope: { plugin: 'perm-plugin' },
          created_at: '2026-12-26T00:00:02+00:00',
          revoked_at: null,
          active: true,
        }
        grants = [...grants, grant]
        return Promise.resolve(json(grant, 201))
      }
      if (path.startsWith('/marketplace/plugins/perm-plugin/permissions/') && method === 'DELETE') {
        const id = path.split('/').pop()
        grants = grants.map(grant => (grant.id === id ? { ...grant, active: false } : grant))
        return Promise.resolve(json({ revoked: true }))
      }
      return Promise.resolve(json({ detail: `Unhandled ${method} ${path}` }, 404))
    }),
  )
  return calls
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/marketplace']}>
      <MarketplacePage />
    </MemoryRouter>,
  )
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('MarketplacePage', () => {
  it('installs a plugin only after a plugin_install approval and surfaces invalid manifests', async () => {
    const calls = installFetchMock()
    renderPage()

    const card = (await screen.findByText('Perm Plugin')).closest('article') as HTMLElement
    expect(screen.getByText(/bad-id\.json/)).toBeTruthy()
    expect(screen.getByText(/Invalid manifests skipped/)).toBeTruthy()

    fireEvent.click(within(card).getByRole('button', { name: /Install/i }))
    await screen.findByText(/Pending approval appr1 · plugin_install/i)

    const approvalCall = calls.find(call => call.method === 'POST' && call.url.endsWith('/approvals'))
    expect(approvalCall).toBeTruthy()
    expect(JSON.parse(approvalCall!.body!)).toMatchObject({
      kind: 'plugin_install',
      subject_id: 'perm-plugin',
      payload: INSTALL_APPROVAL_PAYLOAD,
    })

    fireEvent.click(screen.getByRole('button', { name: /Approve & install/i }))
    await screen.findByText(/Plugin Perm Plugin installed/i)

    const installCall = calls.find(call => call.method === 'POST' && call.url.endsWith('/marketplace/plugins/perm-plugin/install'))
    expect(installCall).toBeTruthy()
    expect(JSON.parse(installCall!.body!)).toEqual({ approval_id: 'appr1' })

    await screen.findByText(/Permissions · perm-plugin/i)
    await screen.findByText(/NOT GRANTED/i)
  }, 30_000)

  it('grants and revokes a plugin-scoped permission per subject', async () => {
    const calls = installFetchMock()
    renderPage()

    await screen.findByText('Perm Plugin')
    fireEvent.click(screen.getByRole('button', { name: /Install/i }))
    fireEvent.click(await screen.findByRole('button', { name: /Approve & install/i }))
    await screen.findByText(/Permissions · perm-plugin/i)

    const reportSection = (await screen.findByRole('heading', { name: /Permissions · perm-plugin/i })).closest('section') as HTMLElement
    await within(reportSection).findByText(/NOT GRANTED/i)
    expect(within(reportSection).getAllByText(/memory\.search/).length).toBeGreaterThan(0)

    fireEvent.click(within(reportSection).getByRole('button', { name: /Grant/i }))
    await waitFor(() => {
      const grantCall = calls.find(
        call => call.method === 'POST' && call.url.endsWith('/marketplace/plugins/perm-plugin/permissions'),
      )
      expect(grantCall).toBeTruthy()
      expect(JSON.parse(grantCall!.body!)).toEqual({
        subject_type: 'agent_role',
        subject_id: 'backend',
        tool_name: 'memory.search',
        permission: 'allow',
      })
    }, { timeout: 10_000 })

    await within(reportSection).findByText(/GRANTED ×1/i)
    expect(within(reportSection).getByText(/Granted to agent_role backend\./)).toBeTruthy()

    fireEvent.click(within(reportSection).getByRole('button', { name: /Revoke/i }))
    await screen.findByText(/Plugin permission grant revoked/i)
    await within(reportSection).findByText(/NOT GRANTED/i)
  }, 30_000)
  it('tolerates a malformed catalog payload without crashing', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL) => {
        const raw = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
        const path = new URL(raw, 'http://127.0.0.1:8765').pathname.replace('/api/v1', '')
        if (path === '/marketplace') return Promise.resolve(json({ unexpected: true }))
        if (path === '/projects' || path === '/agents/roles') return Promise.resolve(json([]))
        return Promise.resolve(json({ detail: `Unhandled ${path}` }, 404))
      }),
    )
    renderPage()
    await screen.findByRole('heading', { name: 'Marketplace' })
    await waitFor(() => expect(screen.getByText(/0 plugins/)).toBeTruthy())
    expect(screen.getByText('No valid plugin manifests found in the catalog directory.')).toBeTruthy()
  })

})
