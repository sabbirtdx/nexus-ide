import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import CodeEditor, { EditorTabInfo } from './CodeEditor'

type Overrides = Partial<Parameters<typeof CodeEditor>[0]>

const DEFAULT_TABS: EditorTabInfo[] = [{ path: 'src/App.tsx', dirty: false }]

function makeProps(overrides: Overrides = {}) {
  return {
    tabs: DEFAULT_TABS,
    activePath: 'src/App.tsx',
    value: 'const greeting = "hello"\n',
    baseline: 'const greeting = "hello"\n',
    sha: 'abc123',
    size: 24,
    loading: false,
    saving: false,
    loadError: '',
    saveError: '',
    saveNotice: '',
    onActivate: vi.fn(),
    onClose: vi.fn(),
    onChange: vi.fn(),
    onSave: vi.fn(),
    onReload: vi.fn(),
    onRename: vi.fn(),
    onDelete: vi.fn(),
    ...overrides,
  }
}

describe('CodeEditor', () => {
  afterEach(() => {
    cleanup()
  })

  it('renders open tabs with the active tab selected and dirty marker', () => {
    const props = makeProps({
      tabs: [
        { path: 'src/App.tsx', dirty: true },
        { path: 'README.md', dirty: false },
      ],
      activePath: 'src/App.tsx',
    })
    render(<CodeEditor {...props} />)
    const tabs = screen.getAllByRole('tab')
    expect(tabs).toHaveLength(2)
    expect(tabs[0].getAttribute('aria-selected')).toBe('true')
    expect(tabs[1].getAttribute('aria-selected')).toBe('false')
    expect(screen.getByLabelText('Unsaved changes')).toBeTruthy()
    expect(screen.getByLabelText('Close src/App.tsx')).toBeTruthy()
  })

  it('activates a tab and closes it through callbacks', () => {
    const props = makeProps({
      tabs: [
        { path: 'src/App.tsx', dirty: false },
        { path: 'README.md', dirty: false },
      ],
    })
    render(<CodeEditor {...props} />)
    fireEvent.click(screen.getByText('README.md'))
    expect(props.onActivate).toHaveBeenCalledWith('README.md')
    fireEvent.click(screen.getByLabelText('Close src/App.tsx'))
    expect(props.onClose).toHaveBeenCalledWith('src/App.tsx')
  })

  it('reports edits through onChange', () => {
    const props = makeProps()
    render(<CodeEditor {...props} />)
    const textarea = screen.getByLabelText('Edit src/App.tsx') as HTMLTextAreaElement
    fireEvent.change(textarea, { target: { value: 'const greeting = "hi"\n' } })
    expect(props.onChange).toHaveBeenCalledWith('const greeting = "hi"\n')
  })

  it('renders a syntax-highlighted background layer for the active file', () => {
    const props = makeProps()
    const { container } = render(<CodeEditor {...props} />)
    const highlight = container.querySelector('.code-editor-highlight')
    expect(highlight).toBeTruthy()
    expect(highlight?.innerHTML).toContain('tok-keyword')
    expect(highlight?.innerHTML).toContain('tok-string')
  })

  it('finds matches with a counter and replaces all through onChange', () => {
    const props = makeProps({ value: 'foo bar foo\n', baseline: 'foo bar foo\n' })
    render(<CodeEditor {...props} />)
    fireEvent.click(screen.getByRole('button', { name: /Find/ }))
    const findInput = screen.getByLabelText('Find query')
    fireEvent.change(findInput, { target: { value: 'foo' } })
    expect(screen.getByText('1/2')).toBeTruthy()
    fireEvent.click(screen.getByTitle('Toggle replace'))
    fireEvent.change(screen.getByLabelText('Replacement text'), { target: { value: 'baz' } })
    fireEvent.click(screen.getByRole('button', { name: 'Replace all' }))
    expect(props.onChange).toHaveBeenCalledWith('baz bar baz\n')
  })

  it('navigates between matches with next and previous controls', () => {
    const props = makeProps({ value: 'foo bar foo\n', baseline: 'foo bar foo\n' })
    render(<CodeEditor {...props} />)
    fireEvent.click(screen.getByRole('button', { name: /Find/ }))
    fireEvent.change(screen.getByLabelText('Find query'), { target: { value: 'foo' } })
    expect(screen.getByText('1/2')).toBeTruthy()
    fireEvent.click(screen.getByLabelText('Next match'))
    expect(screen.getByText('2/2')).toBeTruthy()
    fireEvent.click(screen.getByLabelText('Previous match'))
    expect(screen.getByText('1/2')).toBeTruthy()
  })

  it('supports undo and redo through explicit history', () => {
    const props = makeProps()
    const { rerender } = render(<CodeEditor {...props} />)
    const textarea = screen.getByLabelText('Edit src/App.tsx') as HTMLTextAreaElement

    fireEvent.change(textarea, { target: { value: 'const greeting = "edited"\n' } })
    expect(props.onChange).toHaveBeenCalledWith('const greeting = "edited"\n')

    rerender(<CodeEditor {...props} value={'const greeting = "edited"\n'} />)
    fireEvent.click(screen.getByRole('button', { name: /Undo/ }))
    expect(props.onChange).toHaveBeenLastCalledWith('const greeting = "hello"\n')

    rerender(<CodeEditor {...props} value={'const greeting = "hello"\n'} />)
    fireEvent.click(screen.getByRole('button', { name: /Redo/ }))
    expect(props.onChange).toHaveBeenLastCalledWith('const greeting = "edited"\n')
  })

  it('opens find and saves with keyboard shortcuts', () => {
    const props = makeProps()
    render(<CodeEditor {...props} />)
    const textarea = screen.getByLabelText('Edit src/App.tsx')

    fireEvent.keyDown(textarea, { key: 'f', ctrlKey: true })
    expect(screen.getByLabelText('Find query')).toBeTruthy()

    fireEvent.keyDown(textarea, { key: 's', ctrlKey: true })
    expect(props.onSave).toHaveBeenCalled()
  })

  it('shows load errors honestly when a file cannot be opened', () => {
    const props = makeProps({ loadError: 'Binary file detected.' })
    render(<CodeEditor {...props} />)
    expect(screen.getByRole('alert').textContent).toContain('Cannot open this file')
    expect(screen.getByRole('alert').textContent).toContain('Binary file detected.')
  })

  it('renders line numbers for the active file content', () => {
    const props = makeProps({ value: 'one\ntwo\nthree\n' })
    const { container } = render(<CodeEditor {...props} />)
    const gutter = container.querySelector('.code-editor-gutter')
    expect(gutter).toBeTruthy()
    const numbers = Array.from(gutter!.querySelectorAll('div')).map(node => node.textContent)
    expect(numbers).toEqual(['1', '2', '3', '4'])
  })
})
