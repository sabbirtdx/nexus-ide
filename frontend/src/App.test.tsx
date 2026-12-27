import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'

const OBJECT_ROUTES: Record<string, unknown> = {
  '/api/v1/health': {
    status: 'ok',
    service: 'nexus-ide-runtime',
    version: '0.1.0',
    timestamp: '2026-12-25T00:00:00+00:00',
  },
  '/api/v1/runtime/status': {
    status: 'running',
    mode: 'local',
    host: '127.0.0.1',
    port: 8765,
    version: '0.1.0',
    uptime_seconds: 1,
    recovered: { runs: 0, workflow_runs: 0 },
    integrity: { ok: true, detail: 'ok', schema_version: 5 },
  },
  '/api/v1/capabilities': {
    api_version: '2026.12-local',
    version: '0.1.0',
    implemented: ['health_check'],
    blocked: [],
    not_implemented: ['computer_use'],
    capabilities: [
      {
        id: 'health_check',
        name: 'Health check',
        state: 'IMPLEMENTED AND VERIFIED',
        group: 'Runtime',
        detail: 'GET /api/v1/health reports liveness and version.',
      },
    ],
    legacy_lists_note: '',
  },
  '/api/v1/router/settings': {
    local_first: true,
    preferred_providers: [],
    allowed_providers: null,
    blocked_providers: [],
    allowed_models: null,
    blocked_models: [],
    require_tested_providers: false,
  },
  '/api/v1/usage': {
    project_id: null,
    totals: {
      calls: 0,
      prompt_tokens: 0,
      completion_tokens: 0,
      total_tokens: 0,
      estimated_token_calls: 0,
      estimated_cost_usd: 0,
      actual_cost_usd: 0,
    },
    by_provider_model: [],
    by_kind: [],
    by_day: [],
    recent: [],
  },
  '/api/v1/usage/budgets': { budgets: [] },
  '/api/v1/usage/check': {
    allowed: true,
    reason: '',
    remaining_usd: null,
    checks: [],
  },
  '/api/v1/security/overview': {
    global_stop: { active: false, reason: '', set_at: null, cleared_at: null },
    active: { agent_runs: [], workflow_runs: [] },
    counts: {
      pending_approvals: 0,
      pending_proposals: 0,
      audit_entries: 0,
      failed_runs_last_7d: 0,
      failed_workflow_runs_last_7d: 0,
      enabled_providers: 0,
    },
    controls: [],
    notes: [],
  },
  '/api/v1/security/audit': { logs: [], count: 0, limit: 50 },
  '/api/v1/security/diagnostics': {
    generated_at: '2026-12-25T00:00:00+00:00',
    runtime: { app_version: '0.1.0', python: '3.14.0', platform: 'test', machine: 'test' },
    paths: { data_dir: '/tmp/nexus', database: '/tmp/nexus/nexus.sqlite3', database_bytes: 0 },
    checks: [{ name: 'database_integrity', ok: true, detail: 'ok' }],
    summary: {
      projects: 0,
      enabled_providers: 0,
      stored_credentials: 0,
      sandbox_available: false,
      global_stop: false,
    },
  },
  '/api/v1/memory/status': {
    project_id: '',
    indexed_files: 0,
    indexed_bytes: 0,
    chunks: 0,
    last_indexed_at: null,
    memory_entries: 0,
  },
  '/api/v1/terminal/status': {
    supported: false,
    status: 'blocked',
    approval_required: true,
    fallback_to_host: false,
    sandbox: {
      tool: 'bwrap',
      available: false,
      reason: 'bubblewrap (bwrap) was not found on PATH.',
      architecture: 'unknown',
      network: 'denied',
      filesystem: 'project-scoped when available',
      fallback_to_host: false,
    },
    capabilities: {
      execute: false,
      streaming_output: false,
      interactive_shell: false,
      network_access: false,
    },
    blocked_reason: 'bubblewrap (bwrap) was not found on PATH.',
    requirements: ['bubblewrap (bwrap) binary', 'Linux user namespaces enabled'],
  },
  '/api/v1/tools': {
    tools: [],
    permissions: [],
    defaults: {},
    default_roles: {},
    approval_gated: [],
    mcp_note: '',
  },
  '/api/v1/mcp': {
    status: {
      transports: {
        stdio: { supported: true, security: 'Spawns the configured local command on the host.' },
        http: { supported: true, security: 'Stateless JSON-RPC POSTs to the configured URL. HTTPS is required for non-local hosts.' },
      },
      approval_required: true,
      tool_calls: { supported: true, note: 'Each call requires a fresh approval.' },
      agent_direct_access: false,
      notes: ['Agents cannot call MCP tools automatically.'],
    },
    servers: [],
  },
  '/api/v1/marketplace': {
    plugin_dir: '/tmp/plugins',
    catalog: [],
    issues: [],
    installed_count: 0,
    trust_note: 'Local catalog only: no remote registry.',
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
  '/api/v1/auth/users': [],
  '/api/v1/connections': {
    connections: [{ id: 'github', name: 'GitHub' }],
    github: {
      connected: false,
      key_hint: '',
      last_test: null,
      requires_network: true,
      read_only: false,
      write_actions: ['create_branch', 'commit_file', 'create_pull_request'],
      requirements: { kind: 'credential_delete', subject_id: 'github', payload: { integration: 'github' } },
    },
    notes: ['GitHub supports read browsing plus approval-gated repository writes.'],
  },
  '/api/v1/backups': {
    backups: [],
    settings: { auto_enabled: true, interval_hours: 24, retention_count: 5 },
    status: {
      settings: { auto_enabled: true, interval_hours: 24, retention_count: 5 },
      backup_count: 0,
      ready_count: 0,
      total_bytes: 0,
      last_backup_at: null,
      last_auto_backup_at: null,
      next_auto_backup_at: null,
      last_failed: null,
      disk: { free_bytes: 1_000_000_000, total_bytes: 2_000_000_000 },
      limits: { max_source_bytes: 0, max_single_file_bytes: 0, max_files: 0, min_free_bytes: 0 },
      restore_requires_approval: true,
      secrets_policy: '',
      blocked_on_device: false,
    },
  },
  '/api/v1/backups/settings': { auto_enabled: true, interval_hours: 24, retention_count: 5 },
  '/api/v1/backups/status': {
    settings: { auto_enabled: true, interval_hours: 24, retention_count: 5 },
    backup_count: 0,
    ready_count: 0,
    total_bytes: 0,
    last_backup_at: null,
    last_auto_backup_at: null,
    next_auto_backup_at: null,
    last_failed: null,
    disk: { free_bytes: 1_000_000_000, total_bytes: 2_000_000_000 },
    limits: { max_source_bytes: 0, max_single_file_bytes: 0, max_files: 0, min_free_bytes: 0 },
    restore_requires_approval: true,
    secrets_policy: '',
    blocked_on_device: false,
  },
}

function installFetchMock() {
  vi.stubGlobal(
    'fetch',
    vi.fn((input: RequestInfo | URL) => {
      const raw = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const path = raw.replace(/^https?:\/\/[^/]+/, '').split('?')[0]
      const payload = path in OBJECT_ROUTES ? OBJECT_ROUTES[path] : []
      return Promise.resolve(
        new Response(JSON.stringify(payload), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      )
    }),
  )
}

const ROUTE_HEADINGS: Array<[string, RegExp | string]> = [
  ['/', /Build something/],
  ['/search', 'Search Chats'],
  ['/history', 'Chat History'],
  ['/projects', 'Projects'],
  ['/agents', 'AI Agents'],
  ['/workflows', 'Workflows'],
  ['/workspace', 'Code Workspace'],
  ['/diff', 'Diff Files'],
  ['/terminal', 'Terminal'],
  ['/models', 'AI APIs & Models'],
  ['/connections', 'Connections'],
  ['/tools', 'Tools & MCP Servers'],
  ['/marketplace', 'Marketplace'],
  ['/router', 'Model Router'],
  ['/tasks', 'Task History'],
  ['/usage', 'Usage & Budget'],
  ['/memory', 'Memory & Knowledge'],
  ['/security', 'Security Center'],
  ['/settings', 'Settings'],
  ['/help', 'Help & Documentation'],
]

afterEach(() => {
  vi.unstubAllGlobals()
  window.localStorage.clear()
})

describe('App route smoke tests', () => {
  it('renders every top-level route with its page heading', async () => {
    installFetchMock()
    for (const [route, heading] of ROUTE_HEADINGS) {
      const view = render(
        <MemoryRouter initialEntries={[route]}>
          <App />
        </MemoryRouter>,
      )
      const expected = typeof heading === 'string' ? heading : heading
      await screen.findByRole('heading', { name: expected }, { timeout: 20_000 })
      view.unmount()
    }
  }, 120_000)

  it('shows an honest not-found page for unknown routes', async () => {
    installFetchMock()
    render(
      <MemoryRouter initialEntries={['/definitely-not-a-page']}>
        <App />
      </MemoryRouter>,
    )
    await screen.findByRole('heading', { name: 'Page not found' })
    expect(screen.getByText(/does not match a NEXUS IDE page/)).toBeTruthy()
  })
})
