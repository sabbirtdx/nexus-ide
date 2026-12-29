import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, apiRequest, clearAccessToken, errorText, setAccessToken, streamChat, withQuery } from './api'

afterEach(() => {
  vi.restoreAllMocks()
})

describe('withQuery', () => {
  it('returns the path unchanged when no params are set', () => {
    expect(withQuery('/projects', {})).toBe('/projects')
    expect(withQuery('/projects', { a: undefined, b: null, c: '' })).toBe('/projects')
  })

  it('serializes defined params and skips empty ones', () => {
    expect(withQuery('/projects', { limit: 10, status: 'ready', q: undefined, flag: false })).toBe(
      '/projects?limit=10&status=ready&flag=false',
    )
  })
})

describe('apiRequest', () => {
  it('performs JSON requests against the local runtime API', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ id: 'p1' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    )
    vi.stubGlobal('fetch', fetchMock)

    const result = await apiRequest<{ id: string }>('/projects', { method: 'POST', body: { name: 'Demo' } })

    expect(result).toEqual({ id: 'p1' })
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toContain('/api/v1/projects')
    expect(init.method).toBe('POST')
    expect(init.body).toBe(JSON.stringify({ name: 'Demo' }))
  })

  it('surfaces string error details with the HTTP status', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ detail: 'Project not found: 42' }), { status: 404 }),
      ),
    )

    await expect(apiRequest('/projects/42')).rejects.toThrow('Project not found: 42')
    await expect(apiRequest('/projects/42')).rejects.toMatchObject({ name: 'ApiError', status: 404 })
  })

  it('joins FastAPI validation arrays into a readable message', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ detail: [{ msg: 'Field required' }, { msg: 'Input should be valid' }] }), {
          status: 422,
        }),
      ),
    )

    await expect(apiRequest('/runs')).rejects.toThrow('Field required; Input should be valid')
  })

  it('reports unreachable runtime as status 0 with a helpful message', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockRejectedValue(new TypeError('Failed to fetch')),
    )

    await expect(apiRequest('/projects')).rejects.toThrow('Cannot reach the local runtime')
    await expect(apiRequest('/projects')).rejects.toMatchObject({ status: 0 })
  })

  it('re-throws abort errors untouched', async () => {
    const abort = new DOMException('Aborted', 'AbortError')
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(abort))

    await expect(apiRequest('/projects')).rejects.toBe(abort)
  })

  it('returns undefined for 204 responses', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 204 })))

    await expect(apiRequest('/approvals/x/decision')).resolves.toBeUndefined()
  })
})

describe('errorText', () => {
  it('prefers the error message and falls back otherwise', () => {
    expect(errorText(new Error('boom'))).toBe('boom')
    expect(errorText('plain string')).toBe('The request failed.')
    expect(errorText(new Error(''), 'fallback')).toBe('fallback')
  })

  it('ApiError instances are Errors', () => {
    const err = new ApiError('nope', 500)
    expect(err).toBeInstanceOf(Error)
    expect(err.status).toBe(500)
  })
})

describe('remote access tokens', () => {
  it('attaches a stored bearer token and stops after clearing it', async () => {
    const fetchMock = vi.fn(() =>
      Promise.resolve(
        new Response(JSON.stringify({ status: 'ok' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    )
    vi.stubGlobal('fetch', fetchMock)
    setAccessToken('remote-token-abcdef')

    await apiRequest('/health')
    const [, first] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect((first.headers as Record<string, string>).Authorization).toBe('Bearer remote-token-abcdef')

    clearAccessToken()
    await apiRequest('/health')
    const [, second] = fetchMock.mock.calls[1] as unknown as [string, RequestInit]
    expect((second.headers as Record<string, string>).Authorization).toBeUndefined()
    expect(window.localStorage.getItem('nexus_access_token')).toBeNull()
    vi.unstubAllGlobals()
  })

  it('sends no Authorization header when no token is stored', async () => {
    const fetchMock = vi.fn(() =>
      Promise.resolve(
        new Response(JSON.stringify({ status: 'ok' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    )
    vi.stubGlobal('fetch', fetchMock)
    clearAccessToken()

    await apiRequest('/health')
    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect((init.headers as Record<string, string>).Authorization).toBeUndefined()
    vi.unstubAllGlobals()
  })
})


describe('streamChat', () => {
  it('parses CRLF-delimited SSE frames', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response('data: {"type":"delta","text":"hello"}\\r\\n\\r\\ndata: {"type":"done"}\\r\\n\\r\\n', {
        status: 200,
        headers: { 'Content-Type': 'text/event-stream' },
      }),
    )
    vi.stubGlobal('fetch', fetchMock)
    const events: Array<{ type: string; text?: string }> = []

    await streamChat('chat-1', 'prompt', {
      onEvent: event => events.push(event as { type: string; text?: string }),
    })

    expect(events).toEqual([
      { type: 'delta', text: 'hello' },
      { type: 'done' },
    ])
  })
})
