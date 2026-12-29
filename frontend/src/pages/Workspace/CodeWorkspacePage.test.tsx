import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import CodeWorkspacePage from './CodeWorkspacePage'

const PROJECT = {
  id: 'p1',
  name: 'Demo Project',
  description: '',
  workspace_path: '/tmp/demo',
  created_at: '2026-12-26T00:00:00+00:00',
  updated_at: '2026-12-26T00:00:00+00:00',
}

const FILES: Record<string, { content: string; sha256: string }> = {
  'main.py': { content: 'print("hello")\n', sha256: 'sha-main' },
  'notes.md': { content: '# Notes\n', sha256: 'sha-notes' },
  'index.html': { content: '<!doctype html><title>Demo</title>', sha256: 'sha-html' },
  'diagram.svg': { content: '<svg xmlns="http://www.w3.org/2000/svg"><circle r="4"/></svg>', sha256: 'sha-svg' },
}

function installFetchMock() {
  vi.stubGlobal(
    'fetch',
    vi.fn((input: RequestInfo | URL, _init?: RequestInit) => {
      const raw = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const url = new URL(raw, 'http://127.0.0.1:8765')
      const path = url.pathname.replace('/api/v1', '')
      if (path === '/projects/p1/files/preview/index.html') {
        return Promise.resolve(
          new Response('<!doctype html><html><head><title>Demo</title><meta http-equiv="refresh" content="0;url=https://evil.example"></head><body onload="window.parent.__pwned=true"><p>Preview body</p><img src="x" onerror="window.parent.__pwned=true"><script>window.parent.__pwned = true</script><a href="https://evil.example" ping="https://evil.example/ping">external</a><iframe srcdoc="<script>parent.pwned=true</script>" src="https://evil.example"></iframe><form action="https://evil.example"></form></body></html>', {
            status: 200,
            headers: { 'Content-Type': 'text/html' },
          }),
        )
      }
      if (path === '/projects/p1/files/preview/diagram.svg') {
        return Promise.resolve(
          new Response('<svg xmlns="http://www.w3.org/2000/svg"><circle r="4"/></svg>', {
            status: 200,
            headers: { 'Content-Type': 'image/svg+xml' },
          }),
        )
      }
      let payload: unknown = []
      if (path === '/projects') {
        payload = [PROJECT]
      } else if (path === '/projects/p1/files' && !url.searchParams.get('path')) {
        payload = {
          project_id: 'p1',
          current_path: '',
          parent_path: null,
          entries: [
            { name: 'main.py', path: 'main.py', kind: 'file', size_bytes: 14, modified_at: '2026-12-26T00:00:00+00:00' },
            { name: 'notes.md', path: 'notes.md', kind: 'file', size_bytes: 8, modified_at: '2026-12-26T00:00:00+00:00' },
            { name: 'index.html', path: 'index.html', kind: 'file', size_bytes: 35, modified_at: '2026-12-26T00:00:00+00:00' },
            { name: 'diagram.svg', path: 'diagram.svg', kind: 'file', size_bytes: 56, modified_at: '2026-12-26T00:00:00+00:00' },
          ],
          truncated: false,
        }
      } else if (path === '/projects/p1/files/content') {
        const filePath = url.searchParams.get('path') ?? ''
        const file = FILES[filePath]
        payload = file
          ? {
              project_id: 'p1',
              path: filePath,
              size_bytes: file.content.length,
              content: file.content,
              sha256: file.sha256,
              encoding: 'utf-8',
            }
          : { detail: 'Not found.' }
      }
      return Promise.resolve(
        new Response(JSON.stringify(payload), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      )
    }),
  )
}

function clickTab(name: string) {
  const tab = screen.getAllByRole('tab').find(element => element.textContent?.includes(name))
  if (!tab) throw new Error(`tab not found: ${name}`)
  fireEvent.click(tab)
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/workspace?project=p1']}>
      <CodeWorkspacePage />
    </MemoryRouter>,
  )
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  window.localStorage.clear()
})

describe('CodeWorkspacePage multi-tab editor', () => {
  it('opens files in tabs and keeps per-tab drafts when switching', async () => {
    installFetchMock()
    renderPage()

    const mainEntry = await screen.findByRole('button', { name: /main\.py/ }, { timeout: 15_000 })
    fireEvent.click(mainEntry)
    const mainTextarea = (await screen.findByLabelText('Edit main.py', undefined, { timeout: 15_000 })) as HTMLTextAreaElement
    expect(mainTextarea.value).toBe('print("hello")\n')

    fireEvent.click(screen.getByRole('button', { name: /notes\.md/ }))
    const notesTextarea = (await screen.findByLabelText('Edit notes.md', undefined, { timeout: 15_000 })) as HTMLTextAreaElement
    expect(notesTextarea.value).toBe('# Notes\n')

    fireEvent.change(notesTextarea, { target: { value: '# Notes\n\nUpdated.\n' } })

    clickTab('main.py')
    await screen.findByLabelText('Edit main.py')
    expect((screen.getByLabelText('Edit main.py') as HTMLTextAreaElement).value).toBe('print("hello")\n')

    clickTab('notes.md')
    await screen.findByLabelText('Edit notes.md')
    expect((screen.getByLabelText('Edit notes.md') as HTMLTextAreaElement).value).toBe('# Notes\n\nUpdated.\n')

    const tabs = screen.getAllByRole('tab')
    expect(tabs).toHaveLength(2)
  }, 30_000)

  it('re-activating an already open file does not refetch or reset the draft', async () => {
    installFetchMock()
    renderPage()

    const mainEntry = await screen.findByRole('button', { name: /main\.py/ }, { timeout: 15_000 })
    fireEvent.click(mainEntry)
    const mainTextarea = (await screen.findByLabelText('Edit main.py', undefined, { timeout: 15_000 })) as HTMLTextAreaElement
    fireEvent.change(mainTextarea, { target: { value: 'print("edited")\n' } })

    fireEvent.click(screen.getByRole('button', { name: /notes\.md/ }))
    await screen.findByLabelText('Edit notes.md')

    clickTab('main.py')
    await screen.findByLabelText('Edit main.py')
    expect((screen.getByLabelText('Edit main.py') as HTMLTextAreaElement).value).toBe('print("edited")\n')

    const contentCalls = vi.mocked(fetch).mock.calls.filter(call => String(call[0]).includes('/files/content'))
    expect(contentCalls).toHaveLength(2)
  }, 30_000)

  it('closes a tab and confirms before discarding unsaved changes', async () => {
    installFetchMock()
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true)
    renderPage()

    const mainEntry = await screen.findByRole('button', { name: /main\.py/ }, { timeout: 15_000 })
    fireEvent.click(mainEntry)
    const mainTextarea = (await screen.findByLabelText('Edit main.py', undefined, { timeout: 15_000 })) as HTMLTextAreaElement
    fireEvent.change(mainTextarea, { target: { value: 'print("dirty")\n' } })

    fireEvent.click(screen.getByRole('button', { name: /notes\.md/ }))
    await screen.findByLabelText('Edit notes.md')
    expect(screen.getAllByRole('tab')).toHaveLength(2)

    fireEvent.click(screen.getByLabelText('Close main.py'))
    await waitFor(() => expect(screen.getAllByRole('tab')).toHaveLength(1))
    expect(confirmSpy).toHaveBeenCalled()
    expect(screen.queryByLabelText('Edit main.py')).toBeNull()

    confirmSpy.mockRestore()
  }, 30_000)
})

describe('CodeWorkspacePage project isolation', () => {
  it('ignores a delayed file listing after switching to another project', async () => {
    let resolveOldListing!: (response: Response) => void
    const delayedOldListing = new Promise<Response>(resolve => {
      resolveOldListing = resolve
    })
    const secondProject = { ...PROJECT, id: 'p2', name: 'Second Project', workspace_path: '/tmp/second' }
    const jsonResponse = (payload: unknown) =>
      Promise.resolve(new Response(JSON.stringify(payload), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }))
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const raw = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const url = new URL(raw, 'http://127.0.0.1:8765')
      const path = url.pathname.replace('/api/v1', '')
      if (path === '/projects') return jsonResponse([PROJECT, secondProject])
      if (path === '/projects/p1/files') return delayedOldListing
      if (path === '/projects/p2/files') {
        return jsonResponse({
          project_id: 'p2',
          current_path: '',
          parent_path: null,
          entries: [
            { name: 'second.py', path: 'second.py', kind: 'file', size_bytes: 8, modified_at: '2026-12-26T00:00:00+00:00' },
          ],
          truncated: false,
        })
      }
      return jsonResponse([])
    })
    vi.stubGlobal('fetch', fetchMock)
    renderPage()

    await screen.findByRole('option', { name: 'Second Project' })
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(expect.stringContaining('/projects/p1/files'), expect.anything()),
    )

    fireEvent.change(screen.getByLabelText('Project'), { target: { value: 'p2' } })
    expect(await screen.findByRole('button', { name: /second\.py/ })).toBeTruthy()

    resolveOldListing(new Response(JSON.stringify({
      project_id: 'p1',
      current_path: '',
      parent_path: null,
      entries: [
        { name: 'old.py', path: 'old.py', kind: 'file', size_bytes: 4, modified_at: '2026-12-26T00:00:00+00:00' },
      ],
      truncated: false,
    }), { status: 200, headers: { 'Content-Type': 'application/json' } }))

    await waitFor(() => expect(screen.queryByRole('button', { name: /old\.py/ })).toBeNull())
    expect(screen.getByRole('button', { name: /second\.py/ })).toBeTruthy()
  }, 30_000)
})

function stubObjectUrl() {
  const originalCreate = URL.createObjectURL
  const originalRevoke = URL.revokeObjectURL
  const createObjectURL = vi.fn((_blob: Blob) => 'blob:nexus-preview')
  const revokeObjectURL = vi.fn()
  Object.defineProperty(URL, 'createObjectURL', { value: createObjectURL, configurable: true, writable: true })
  Object.defineProperty(URL, 'revokeObjectURL', { value: revokeObjectURL, configurable: true, writable: true })
  return {
    createObjectURL,
    revokeObjectURL,
    restore: () => {
      Object.defineProperty(URL, 'createObjectURL', { value: originalCreate, configurable: true, writable: true })
      Object.defineProperty(URL, 'revokeObjectURL', { value: originalRevoke, configurable: true, writable: true })
    },
  }
}

describe('CodeWorkspacePage sandboxed preview', () => {
  it('fetches HTML preview with the bearer token and renders it in a script-free blob iframe', async () => {
    installFetchMock()
    const objectUrls = stubObjectUrl()
    window.localStorage.setItem('nexus_access_token', 'remote-token-123')
    try {
      renderPage()

      const htmlEntry = await screen.findByRole('button', { name: /index\.html/ }, { timeout: 15_000 })
      fireEvent.click(htmlEntry)

      const previewButton = await screen.findByRole('button', { name: /Preview/ })
      expect((previewButton as HTMLButtonElement).disabled).toBe(false)
      fireEvent.click(previewButton)

      const frame = (await screen.findByTitle('File preview')) as HTMLIFrameElement
      expect(frame.tagName).toBe('IFRAME')
      expect(frame.getAttribute('sandbox')).toBe('')
      expect(frame.getAttribute('src')).toBe('blob:nexus-preview')
      expect(frame.getAttribute('src')).not.toContain('/api/v1/')

      const fetchMock = vi.mocked(globalThis.fetch)
      const previewCall = fetchMock.mock.calls.find(([input]) => {
        const raw = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
        return raw.includes('/api/v1/projects/p1/files/preview/index.html')
      })
      expect(previewCall).toBeTruthy()
      const headers = (previewCall?.[1] as RequestInit | undefined)?.headers as Record<string, string>
      expect(headers?.Authorization).toBe('Bearer remote-token-123')

      expect(objectUrls.createObjectURL).toHaveBeenCalledTimes(1)
      const blob = objectUrls.createObjectURL.mock.calls[0][0] as Blob
      expect(blob.type).toBe('text/html')
      if (typeof blob.text === 'function') {
        const text = await blob.text()
        expect(text).toContain('http-equiv="Content-Security-Policy"')
        expect(text).toContain("default-src 'none'")
        expect(text).toContain("navigate-to 'none'")
        expect(text).toContain('<title>Demo</title>')
        expect(text).toContain('Preview body')
        expect(text).not.toContain('<script')
        expect(text).not.toContain('http-equiv="refresh"')
        expect(text).not.toContain('href="https://evil.example"')
        expect(text).not.toContain('<iframe')
        expect(text).not.toContain('<form')
        expect(text).not.toContain('onload=')
        expect(text).not.toContain('onerror=')
        expect(text).not.toContain('ping=')
        expect(text).not.toContain('srcdoc=')
      }
    } finally {
      objectUrls.restore()
    }
  }, 30_000)

  it('renders SVG previews as script-free blob images', async () => {
    installFetchMock()
    const objectUrls = stubObjectUrl()
    try {
      renderPage()

      const svgEntry = await screen.findByRole('button', { name: /diagram\.svg/ }, { timeout: 15_000 })
      fireEvent.click(svgEntry)

      const previewButton = await screen.findByRole('button', { name: /Preview/ })
      fireEvent.click(previewButton)

      const image = (await screen.findByTitle('File preview')) as HTMLImageElement
      expect(image.tagName).toBe('IMG')
      expect(image.getAttribute('src')).toBe('blob:nexus-preview')
      expect(objectUrls.createObjectURL).toHaveBeenCalledTimes(1)
      expect((objectUrls.createObjectURL.mock.calls[0][0] as Blob).type).toBe('image/svg+xml')
    } finally {
      objectUrls.restore()
    }
  }, 30_000)

  it('keeps the preview segment disabled until an HTML or SVG file is open', async () => {
    installFetchMock()
    renderPage()

    const mainEntry = await screen.findByRole('button', { name: /main\.py/ }, { timeout: 15_000 })
    fireEvent.click(mainEntry)
    await screen.findByText('print("hello")', undefined, { timeout: 15_000 })

    const previewButton = await screen.findByRole('button', { name: /Preview/ })
    expect((previewButton as HTMLButtonElement).disabled).toBe(true)
  }, 30_000)
})


describe('CodeWorkspacePage proposal apply refresh', () => {
  it('refreshes the file tree after applying a proposal without reloading editor tabs', async () => {
    const proposal = {
      id: 'proposal-1',
      project_id: 'p1',
      run_id: null,
      task_id: null,
      title: 'Add generated file',
      summary: 'Creates generated.py',
      status: 'pending',
      created_at: '2026-12-26T00:00:00+00:00',
      updated_at: '2026-12-26T00:00:00+00:00',
      reviewed_at: null,
      changes: [{
        id: 'change-1',
        proposal_id: 'proposal-1',
        path: 'generated.py',
        action: 'write',
        base_sha256: null,
        rationale: 'Add file',
        status: 'pending',
        applied_sha256: null,
        content: 'print("generated")\\n',
        size_bytes: 19,
      }],
    }
    let listingCalls = 0
    let applied = false
    const jsonResponse = (payload: unknown) => Promise.resolve(new Response(JSON.stringify(payload), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    }))
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const raw = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const url = new URL(raw, 'http://127.0.0.1:8765')
      const path = url.pathname.replace('/api/v1', '')
      if (path === '/projects') return jsonResponse([PROJECT])
      if (path === '/projects/p1/files') {
        listingCalls += 1
        return jsonResponse({
          project_id: 'p1',
          current_path: '',
          parent_path: null,
          entries: [
            { name: 'main.py', path: 'main.py', kind: 'file', size_bytes: 14, modified_at: '2026-12-26T00:00:00+00:00' },
            ...(applied ? [{ name: 'generated.py', path: 'generated.py', kind: 'file', size_bytes: 19, modified_at: '2026-12-26T00:00:00+00:00' }] : []),
          ],
          truncated: false,
        })
      }
      if (path === '/proposals') return jsonResponse([{ ...proposal, change_count: 1, applied_count: applied ? 1 : 0 }])
      if (path === '/proposals/proposal-1') return jsonResponse({ ...proposal, status: applied ? 'applied' : 'pending' })
      if (path === '/proposals/proposal-1/preview') {
        return jsonResponse({
          proposal: { ...proposal, status: applied ? 'applied' : 'pending' },
          files: [{
            path: 'generated.py', action: 'write', rationale: 'Add file', status: 'pending',
            exists_now: false, current_sha256: null, base_sha256: null, conflicts: [],
            lines_added: 1, lines_removed: 0, unified_diff: '+print("generated")',
          }],
          has_conflicts: false,
        })
      }
      if (path === '/approvals' && init?.method === 'POST') {
        return jsonResponse({
          id: 'approval-1', kind: 'proposal_apply', subject_id: 'proposal-1', status: 'pending',
          requested_by: 'local-user', reason: 'Apply proposal', payload: {}, decision_note: '',
          created_at: '2026-12-26T00:00:00+00:00', decided_at: null,
        })
      }
      if (path === '/approvals/approval-1/decision') {
        return jsonResponse({
          id: 'approval-1', kind: 'proposal_apply', subject_id: 'proposal-1', status: 'approved',
          requested_by: 'local-user', reason: 'Apply proposal', payload: {}, decision_note: '',
          created_at: '2026-12-26T00:00:00+00:00', decided_at: '2026-12-26T00:01:00+00:00',
        })
      }
      if (path === '/proposals/proposal-1/apply') {
        applied = true
        return jsonResponse({ ...proposal, status: 'applied' })
      }
      return jsonResponse([])
    })
    vi.stubGlobal('fetch', fetchMock)
    renderPage()

    await screen.findByRole('button', { name: /main\.py/ }, { timeout: 15_000 })
    const initialListingCalls = listingCalls
    fireEvent.click(screen.getByRole('button', { name: /Proposals/ }))
    fireEvent.click(await screen.findByRole('button', { name: /Review/ }))
    fireEvent.click(await screen.findByRole('button', { name: /Request apply approval/ }))
    fireEvent.click(await screen.findByRole('button', { name: /Approve & apply/ }))

    expect(await screen.findByText(/Apply result:/)).toBeTruthy()
    await waitFor(() => expect(listingCalls).toBeGreaterThan(initialListingCalls))
    fireEvent.click(screen.getByRole('button', { name: /Files/ }))
    expect(await screen.findByRole('button', { name: /generated\.py/ })).toBeTruthy()
  }, 30_000)
})
