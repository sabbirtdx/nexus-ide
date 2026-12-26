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
