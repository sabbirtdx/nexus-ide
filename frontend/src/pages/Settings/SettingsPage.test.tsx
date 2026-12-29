import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import SettingsPage from './SettingsPage'

function renderSettings() {
  return render(
    <MemoryRouter>
      <SettingsPage theme="system" setTheme={() => undefined} runtimeState="connected" />
    </MemoryRouter>,
  )
}

const OBJECTS: Record<string, unknown> = {
  '/api/v1/health': {
    status: 'ok',
    service: 'nexus-ide-runtime',
    version: '0.1.0',
    timestamp: '2026-12-26T00:00:00+00:00',
  },
  '/api/v1/security/diagnostics': {
    generated_at: '2026-12-26T00:00:00+00:00',
    runtime: { app_version: '0.1.0', python: '3.14', platform: 'linux', machine: 'aarch64' },
    paths: { data_dir: '/data', database: '/data/nexus.db', database_bytes: 1024 },
    checks: [],
    summary: { projects: 0, enabled_providers: 0, stored_credentials: 0, sandbox_available: false, global_stop: false },
  },
  '/api/v1/capabilities': {
    api_version: '2026.12-local',
    version: '0.1.0',
    implemented: [],
    blocked: [],
    not_implemented: [],
    capabilities: [],
    legacy_lists_note: '',
  },
  '/api/v1/auth/status': {
    accounts_enabled: false,
    user_count: 0,
    roles: ['admin', 'editor', 'viewer'],
    session_ttl_hours: 12,
  },
  '/api/v1/auth/me': {
    kind: 'local',
    role: 'admin',
    user_id: null,
    username: 'local-user',
    can_write: true,
  },
  '/api/v1/backups': {
    backups: [],
    settings: { auto_enabled: false, interval_hours: 24, retention_count: 7 },
    status: {
      ready_count: 0,
      backup_count: 0,
      total_bytes: 0,
      last_backup_at: null,
      last_auto_backup_at: null,
      next_auto_backup_at: null,
      settings: { auto_enabled: false },
      disk: { free_bytes: 1, total_bytes: 2 },
      limits: { min_free_bytes: 1, max_files: 100 },
      secrets_policy: 'excluded',
      last_failed: null,
    },
  },
}

function installFetchMock() {
  vi.stubGlobal(
    'fetch',
    vi.fn((input: RequestInfo | URL) => {
      const raw = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const path = raw.replace(/^https?:\/\/[^/]+/, '').split('?')[0]
      const payload = path in OBJECTS ? OBJECTS[path] : []
      return Promise.resolve(
        new Response(JSON.stringify(payload), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      )
    }),
  )
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  window.localStorage.clear()
})

describe('Settings remote access token', () => {
  it('saves the token to browser storage and clears it on demand', async () => {
    installFetchMock()
    renderSettings()

    const input = (await screen.findByPlaceholderText(/NEXUS_ACCESS_TOKEN/, undefined, {
      timeout: 15_000,
    })) as HTMLInputElement
    fireEvent.change(input, { target: { value: 'a-strong-token-value' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save token' }))

    expect(window.localStorage.getItem('nexus_access_token')).toBe('a-strong-token-value')
    expect(screen.getByText(/saved for this browser/).textContent).toContain('saved for this browser')

    fireEvent.click(screen.getByRole('button', { name: 'Clear token' }))
    expect(window.localStorage.getItem('nexus_access_token')).toBeNull()
    expect(screen.getByText(/cleared from this browser/).textContent).toContain('cleared from this browser')
  }, 20_000)

  it('keeps save disabled until the token is at least 16 characters', async () => {
    installFetchMock()
    renderSettings()

    const input = (await screen.findByPlaceholderText(/NEXUS_ACCESS_TOKEN/, undefined, {
      timeout: 15_000,
    })) as HTMLInputElement
    const save = screen.getByRole('button', { name: 'Save token' }) as HTMLButtonElement
    expect(save.disabled).toBe(true)

    fireEvent.change(input, { target: { value: 'too-short' } })
    expect(save.disabled).toBe(true)

    fireEvent.change(input, { target: { value: 'a-strong-token-value' } })
    expect(save.disabled).toBe(false)
  }, 20_000)
})

describe('Settings accounts and roles', () => {
  function jsonResponse(body: unknown, status = 200) {
    return Promise.resolve(
      new Response(JSON.stringify(body), {
        status,
        headers: { 'Content-Type': 'application/json' },
      }),
    )
  }

  function installAccountsFetchMock() {
    let signedIn = false
    const users: Array<Record<string, unknown>> = [
      {
        id: 'u1',
        username: 'editor1',
        display_name: 'Editor One',
        role: 'editor',
        disabled: false,
        created_at: '2026-12-26T00:00:00+00:00',
        updated_at: '2026-12-26T00:00:00+00:00',
      },
    ]
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const raw = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const path = raw.replace(/^https?:\/\/[^/]+/, '').split('?')[0]
      const method = (init?.method ?? 'GET').toUpperCase()
      if (path === '/api/v1/auth/login' && method === 'POST') {
        const body = JSON.parse(String(init?.body ?? '{}')) as { username: string; password: string }
        if (body.username === 'editor1' && body.password === 'secret-pass-123') {
          signedIn = true
          return jsonResponse({
            token: 'session-token-value-1234567890',
            token_type: 'bearer',
            expires_at: '2026-12-27T00:00:00+00:00',
            user: users[0],
          })
        }
        return jsonResponse({ detail: 'Invalid username or password.' }, 401)
      }
      if (path === '/api/v1/auth/logout') {
        signedIn = false
        return jsonResponse({ revoked: true })
      }
      if (path === '/api/v1/auth/status') {
        return jsonResponse({ accounts_enabled: true, user_count: users.length, roles: ['admin', 'editor', 'viewer'], session_ttl_hours: 12 })
      }
      if (path === '/api/v1/auth/me') {
        return jsonResponse(
          signedIn
            ? { kind: 'user', role: 'editor', user_id: 'u1', username: 'editor1', can_write: true }
            : { kind: 'local', role: 'admin', user_id: null, username: 'local-user', can_write: true },
        )
      }
      if (path === '/api/v1/auth/users' && method === 'GET') return jsonResponse(users)
      if (path === '/api/v1/auth/users' && method === 'POST') {
        const body = JSON.parse(String(init?.body ?? '{}')) as Record<string, string>
        const created = {
          id: 'u2',
          username: body.username,
          display_name: body.display_name ?? '',
          role: body.role,
          disabled: false,
          created_at: '2026-12-26T00:00:00+00:00',
          updated_at: '2026-12-26T00:00:00+00:00',
        }
        users.push(created)
        return jsonResponse(created, 201)
      }
      if (path.startsWith('/api/v1/auth/users/') && method === 'DELETE') {
        const id = path.split('/').pop() ?? ''
        const index = users.findIndex(user => user.id === id)
        if (index >= 0) users.splice(index, 1)
        return jsonResponse({ deleted: true, id })
      }
      if (path in OBJECTS) return jsonResponse(OBJECTS[path])
      return jsonResponse([])
    })
    vi.stubGlobal('fetch', fetchMock)
    return fetchMock
  }

  it('signs in with an account, stores the session token, and signs out', async () => {
    const fetchMock = installAccountsFetchMock()
    renderSettings()

    const username = (await screen.findByLabelText('Account username', undefined, { timeout: 15_000 })) as HTMLInputElement
    const password = screen.getByLabelText('Account password') as HTMLInputElement
    fireEvent.change(username, { target: { value: 'editor1' } })
    fireEvent.change(password, { target: { value: 'secret-pass-123' } })
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))

    await vi.waitFor(() => expect(window.localStorage.getItem('nexus_access_token')).toBe('session-token-value-1234567890'), { timeout: 10_000 })
    expect((await screen.findAllByText(/Signed in as editor1/)).length).toBeGreaterThan(0)
    expect(screen.getByRole('button', { name: 'Sign out' })).toBeTruthy()
    // A signed-in editor does not get the admin user-management table.
    expect(screen.queryByRole('button', { name: 'Delete editor1' })).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }))
    await vi.waitFor(() => expect(window.localStorage.getItem('nexus_access_token')).toBeNull(), { timeout: 10_000 })
    expect((await screen.findByText(/Signed out/)).textContent).toContain('Signed out')
    expect(fetchMock).toHaveBeenCalled()
  }, 30_000)

  it('lets an admin create and delete accounts from Settings', async () => {
    installAccountsFetchMock()
    renderSettings()

    const newUsername = (await screen.findByLabelText('New username', undefined, { timeout: 15_000 })) as HTMLInputElement
    expect(await screen.findByText('editor1')).toBeTruthy()
    fireEvent.change(newUsername, { target: { value: 'bob' } })
    fireEvent.change(screen.getByLabelText('Display name'), { target: { value: 'Bob Builder' } })
    fireEvent.change(screen.getByLabelText('New password'), { target: { value: 'long-enough-password' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create user' }))

    expect((await screen.findByText(/Created bob/)).textContent).toContain('Created bob')
    expect(await screen.findByText('bob')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Delete editor1' }))
    expect((await screen.findByText(/Deleted editor1/)).textContent).toContain('Deleted editor1')
    await vi.waitFor(() => expect(screen.queryByRole('button', { name: 'Delete editor1' })).toBeNull(), { timeout: 10_000 })
  }, 30_000)
})
