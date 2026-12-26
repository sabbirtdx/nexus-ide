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
}

function installFetchMock() {
  vi.stubGlobal(
    'fetch',
    vi.fn((input: RequestInfo | URL) => {
      const raw = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const url = new URL(raw, 'http://127.0.0.1:8765')
      const path = url.pathname.replace('/api/v1', '')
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

describe('CodeWorkspacePage sandboxed preview', () => {
  it('previews an HTML file in a sandboxed iframe with the saved content URL', async () => {
    installFetchMock()
    renderPage()

    const htmlEntry = await screen.findByRole('button', { name: /index\.html/ }, { timeout: 15_000 })
    fireEvent.click(htmlEntry)

    const previewButton = await screen.findByRole('button', { name: /Preview/ })
    expect((previewButton as HTMLButtonElement).disabled).toBe(false)
    fireEvent.click(previewButton)

    const frame = (await screen.findByTitle('File preview')) as HTMLIFrameElement
    expect(frame.getAttribute('sandbox')).toBe('allow-same-origin')
    expect(frame.getAttribute('src')).toContain('/api/v1/projects/p1/files/preview/index.html')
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
