import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ModelsPage from './ModelsPage'

const PROVIDER = {
  id: 'openai',
  name: 'OpenAI',
  description: 'Hosted OpenAI-compatible models.',
  docs_url: 'https://platform.openai.com/docs',
  adapter: 'openai_compatible',
  classification: 'paid',
  base_classification: 'paid',
  requires_api_key: true,
  requires_paid_opt_in: true,
  has_api_key: true,
  key_hint: 'sk-…test',
  configured: true,
  reasons: [],
  config: {
    enabled: true,
    base_url: '',
    effective_base_url: 'https://api.openai.com/v1',
    fixed_base_url: 'https://api.openai.com/v1',
    default_model: 'gpt-test',
    paid_opt_in: true,
    priority: 100,
    models: [
      {
        id: 'gpt-test',
        name: 'GPT Test',
        context_window: 128000,
        capabilities: ['chat', 'coding'],
        pricing: { prompt_per_million_usd: 1, completion_per_million_usd: 2 },
      },
    ],
    models_discovered_at: '2026-12-26T00:00:00+00:00',
    last_test_status: 'connected',
    last_test_at: '2026-12-26T00:00:00+00:00',
    last_latency_ms: 10,
    last_error: '',
    last_generation: null,
    updated_at: '2026-12-26T00:00:00+00:00',
  },
}

function json(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('ModelsPage generation test', () => {
  it('requests paid approval, approves it, and retries with the returned approval id', async () => {
    const calls: { url: string; method: string; body: string | null }[] = []
    let generationAttempts = 0
    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const raw = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
        const url = new URL(raw, 'http://127.0.0.1:8765')
        const path = url.pathname.replace('/api/v1', '')
        const method = init?.method ?? 'GET'
        const body = typeof init?.body === 'string' ? init.body : null
        calls.push({ url: raw, method, body })

        if (path === '/providers' && method === 'GET') return Promise.resolve(json([PROVIDER]))
        if (path === '/providers/openai/test-generation' && method === 'POST') {
          generationAttempts += 1
          if (generationAttempts === 1) {
            return Promise.resolve(
              json({
                ok: false,
                status: 'approval_required',
                code: 'paid_approval_required',
                error: 'Paid model use is paused. Review and approve request appr1 in Approvals, then retry this exact task.',
                approval_id: 'appr1',
                latency_ms: 0,
                model: 'gpt-test',
                reply: '',
              }),
            )
          }
          return Promise.resolve(
            json({
              ok: true,
              status: 'connected',
              latency_ms: 42,
              model: 'gpt-test',
              reply: 'OK',
            }),
          )
        }
        if (path === '/approvals/appr1/decision' && method === 'POST') {
          return Promise.resolve(
            json({
              id: 'appr1',
              kind: 'paid_usage',
              subject_id: 'provider-test:openai:gpt-test',
              status: 'approved',
              requested_by: 'cli',
              reason: 'Paid or unpriced hosted model requested: OpenAI / gpt-test (pricing unknown)',
              payload: {},
              decision_note: '',
              created_at: '2026-12-26T00:00:00+00:00',
              decided_at: '2026-12-26T00:00:01+00:00',
            }),
          )
        }
        return Promise.resolve(json({ detail: `Unhandled ${method} ${path}` }, 404))
      }),
    )

    render(<ModelsPage />)

    fireEvent.click(await screen.findByRole('button', { name: /Test chat/i }))
    expect(await screen.findByText(/Paid approval required/i)).toBeTruthy()
    fireEvent.click(await screen.findByRole('button', { name: /Approve & retry/i }))
    expect(await screen.findByText(/Generation OK in 42 ms — gpt-test: OK/i)).toBeTruthy()

    const generationCalls = calls.filter(call => call.url.endsWith('/providers/openai/test-generation'))
    expect(generationCalls).toHaveLength(2)
    expect(JSON.parse(generationCalls[0].body!)).toEqual({ model: 'gpt-test' })
    expect(JSON.parse(generationCalls[1].body!)).toEqual({ model: 'gpt-test', approval_id: 'appr1' })

    await waitFor(() => {
      const decision = calls.find(call => call.url.endsWith('/approvals/appr1/decision'))
      expect(decision).toBeTruthy()
      expect(JSON.parse(decision!.body!)).toEqual({
        approved: true,
        note: 'Approved on Models page for one provider generation test.',
      })
    })
  }, 30_000)
})
