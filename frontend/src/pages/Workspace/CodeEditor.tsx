import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Loader2,
  Redo2,
  Replace,
  Save,
  Search,
  Undo2,
  X,
} from 'lucide-react'
import { formatBytes } from '../../lib/format'
import { findMatches, highlightHtml, languageForPath } from './highlight'

export type EditorTabInfo = {
  path: string
  dirty: boolean
}

type Props = {
  tabs: EditorTabInfo[]
  activePath: string
  value: string
  baseline: string
  sha: string
  size: number
  loading: boolean
  saving: boolean
  loadError: string
  saveError: string
  saveNotice: string
  onActivate: (path: string) => void
  onClose: (path: string) => void
  onChange: (next: string) => void
  onSave: () => void
  onReload: () => void
  onRename: () => void
  onDelete: () => void
}

type HistoryEntry = { past: string[]; future: string[] }

const HISTORY_LIMIT = 200
const LARGE_FILE_LIMIT = 200_000

function baseName(path: string): string {
  const parts = path.split('/').filter(Boolean)
  return parts[parts.length - 1] ?? path
}

export default function CodeEditor(props: Props) {
  const {
    tabs,
    activePath,
    value,
    baseline,
    sha,
    size,
    loading,
    saving,
    loadError,
    saveError,
    saveNotice,
    onActivate,
    onClose,
    onChange,
    onSave,
    onReload,
    onRename,
    onDelete,
  } = props

  const textareaRef = useRef<HTMLTextAreaElement | null>(null)
  const highlightRef = useRef<HTMLPreElement | null>(null)
  const gutterRef = useRef<HTMLDivElement | null>(null)
  const findInputRef = useRef<HTMLInputElement | null>(null)
  const historyRef = useRef<Map<string, HistoryEntry>>(new Map())
  const [, setHistoryTick] = useState(0)

  const [findOpen, setFindOpen] = useState(false)
  const [replaceOpen, setReplaceOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [replacement, setReplacement] = useState('')
  const [caseSensitive, setCaseSensitive] = useState(false)
  const [matchIndex, setMatchIndex] = useState(0)

  const matches = useMemo(
    () => findMatches(value, query, caseSensitive),
    [value, query, caseSensitive],
  )
  const activeIndex = matches.length > 0 ? ((matchIndex % matches.length) + matches.length) % matches.length : -1

  const language = languageForPath(activePath)
  const highlighted = useMemo(() => {
    if (!activePath) return ''
    const code = value.length > LARGE_FILE_LIMIT ? highlightHtml(value, 'plain') : highlightHtml(value, language, matches, activeIndex)
    return code
  }, [activePath, value, language, matches, activeIndex])

  const historyFor = useCallback((path: string): HistoryEntry => {
    let entry = historyRef.current.get(path)
    if (!entry) {
      entry = { past: [], future: [] }
      historyRef.current.set(path, entry)
    }
    return entry
  }, [])

  const applyEdit = useCallback(
    (next: string) => {
      if (!activePath || next === value) return
      const entry = historyFor(activePath)
      entry.past.push(value)
      if (entry.past.length > HISTORY_LIMIT) entry.past.splice(0, entry.past.length - HISTORY_LIMIT)
      entry.future = []
      setHistoryTick(tick => tick + 1)
      onChange(next)
    },
    [activePath, value, onChange, historyFor],
  )

  const undo = useCallback(() => {
    if (!activePath) return
    const entry = historyFor(activePath)
    const previous = entry.past.pop()
    if (previous === undefined) return
    entry.future.push(value)
    setHistoryTick(tick => tick + 1)
    onChange(previous)
    requestAnimationFrame(() => {
      const textarea = textareaRef.current
      if (textarea) {
        textarea.focus()
        textarea.setSelectionRange(previous.length, previous.length)
      }
    })
  }, [activePath, value, onChange, historyFor])

  const redo = useCallback(() => {
    if (!activePath) return
    const entry = historyFor(activePath)
    const next = entry.future.pop()
    if (next === undefined) return
    entry.past.push(value)
    setHistoryTick(tick => tick + 1)
    onChange(next)
    requestAnimationFrame(() => {
      const textarea = textareaRef.current
      if (textarea) {
        textarea.focus()
        textarea.setSelectionRange(next.length, next.length)
      }
    })
  }, [activePath, value, onChange, historyFor])

  const activeHistory = activePath ? historyFor(activePath) : null
  const canUndo = (activeHistory?.past.length ?? 0) > 0
  const canRedo = (activeHistory?.future.length ?? 0) > 0

  useEffect(() => {
    setMatchIndex(0)
  }, [query, caseSensitive, activePath])

  useEffect(() => {
    const open = new Set(tabs.map(tab => tab.path))
    for (const key of [...historyRef.current.keys()]) {
      if (!open.has(key)) historyRef.current.delete(key)
    }
  }, [tabs])

  const openFind = useCallback((withReplace: boolean) => {
    setFindOpen(true)
    if (withReplace) setReplaceOpen(true)
    requestAnimationFrame(() => findInputRef.current?.focus())
  }, [])

  const closeFind = useCallback(() => {
    setFindOpen(false)
    setReplaceOpen(false)
    textareaRef.current?.focus()
  }, [])

  const goToMatch = useCallback(
    (delta: number) => {
      if (matches.length === 0) return
      const next = (activeIndex + delta + matches.length) % matches.length
      setMatchIndex(next)
      const match = matches[next]
      const textarea = textareaRef.current
      if (textarea) {
        textarea.focus()
        textarea.setSelectionRange(match.start, match.end)
      }
    },
    [matches, activeIndex],
  )

  function handleFindKeyDown(event: React.KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'Enter') {
      event.preventDefault()
      goToMatch(event.shiftKey ? -1 : 1)
    } else if (event.key === 'Escape') {
      event.preventDefault()
      closeFind()
    }
  }

  function handleTextareaKeyDown(event: React.KeyboardEvent<HTMLTextAreaElement>) {
    const mod = event.ctrlKey || event.metaKey
    if (event.key === 'Escape' && findOpen) {
      event.preventDefault()
      closeFind()
      return
    }
    if (!mod) return
    const key = event.key.toLowerCase()
    if (key === 'f') {
      event.preventDefault()
      openFind(false)
    } else if (key === 'h') {
      event.preventDefault()
      openFind(true)
    } else if (key === 's') {
      event.preventDefault()
      onSave()
    } else if (key === 'z' && !event.shiftKey) {
      event.preventDefault()
      undo()
    } else if ((key === 'z' && event.shiftKey) || key === 'y') {
      event.preventDefault()
      redo()
    }
  }

  function replaceCurrent() {
    if (matches.length === 0 || activeIndex < 0) return
    const match = matches[activeIndex]
    applyEdit(value.slice(0, match.start) + replacement + value.slice(match.end))
  }

  function replaceAll() {
    if (matches.length === 0) return
    let next = ''
    let cursor = 0
    for (const match of matches) {
      next += value.slice(cursor, match.start) + replacement
      cursor = match.end
    }
    next += value.slice(cursor)
    applyEdit(next)
  }

  function handleDiscard() {
    if (value === baseline) return
    applyEdit(baseline)
  }

  function handleTabClose(event: React.MouseEvent, path: string) {
    event.stopPropagation()
    onClose(path)
  }

  function syncScroll() {
    const textarea = textareaRef.current
    const highlight = highlightRef.current
    if (!textarea || !highlight) return
    highlight.scrollTop = textarea.scrollTop
    highlight.scrollLeft = textarea.scrollLeft
    if (gutterRef.current) {
      gutterRef.current.scrollTop = textarea.scrollTop
    }
  }

  const lineCount = useMemo(() => value.split('\n').length, [value])

  const activeDirty = activePath !== '' && value !== baseline
  const showEditor = activePath !== ''

  return (
    <section className="file-preview">
      <div className="file-preview-header">
        <span>{activePath || 'Code editor'}</span>
        <span>{showEditor ? `${formatBytes(size)} · HASH-GUARDED` : 'NO FILE SELECTED'}</span>
      </div>

      {tabs.length > 0 && (
        <div className="editor-tabs" role="tablist" aria-label="Open files">
          {tabs.map(tab => (
            <div
              key={tab.path}
              role="tab"
              aria-selected={tab.path === activePath}
              tabIndex={tab.path === activePath ? 0 : -1}
              className={`editor-tab ${tab.path === activePath ? 'active' : ''}`}
              onClick={() => onActivate(tab.path)}
              onKeyDown={event => {
                if (event.key === 'Enter' || event.key === ' ') {
                  event.preventDefault()
                  onActivate(tab.path)
                }
              }}
              title={tab.path}
            >
              <span className="tab-name">{baseName(tab.path)}</span>
              {tab.dirty && <span className="tab-dirty" aria-label="Unsaved changes" />}
              <button
                type="button"
                className="tab-close"
                aria-label={`Close ${tab.path}`}
                onClick={event => handleTabClose(event, tab.path)}
              >
                <X size={11} />
              </button>
            </div>
          ))}
        </div>
      )}

      {showEditor && (
        <div className="editor-toolbar">
          <span className="editor-status">
            {loading ? (
              <>
                <Loader2 size={12} className="spin" /> Loading…
              </>
            ) : activeDirty ? (
              'Unsaved changes'
            ) : (
              'Saved version'
            )}
          </span>
          <div className="editor-actions">
            <button className="ghost-button small-button" onClick={() => openFind(false)} title="Find in file (Ctrl+F)">
              <Search size={13} /> Find
            </button>
            <button className="ghost-button small-button" onClick={undo} disabled={!canUndo} title="Undo (Ctrl+Z)">
              <Undo2 size={13} /> Undo
            </button>
            <button className="ghost-button small-button" onClick={redo} disabled={!canRedo} title="Redo (Ctrl+Shift+Z)">
              <Redo2 size={13} /> Redo
            </button>
            <button
              className="ghost-button small-button"
              onClick={onRename}
              disabled={!sha || loading || activeDirty}
              title={activeDirty ? 'Save or discard changes before renaming' : 'Rename file (requires approval)'}
            >
              Rename
            </button>
            <button
              className="ghost-button small-button danger"
              onClick={onDelete}
              disabled={!sha || loading || activeDirty}
              title={activeDirty ? 'Save or discard changes before deleting' : 'Delete file (requires approval)'}
            >
              Delete
            </button>
            <button className="secondary-button small-button" onClick={onReload} disabled={loading || saving}>
              Reload
            </button>
            <button className="secondary-button small-button" onClick={handleDiscard} disabled={!activeDirty || saving}>
              <Undo2 size={13} /> Discard
            </button>
            <button
              className="primary-button small-button"
              onClick={onSave}
              disabled={!activeDirty || saving || loading || !sha}
            >
              {saving ? <Loader2 size={13} className="spin" /> : <Save size={13} />} Save
            </button>
          </div>
        </div>
      )}

      {showEditor && findOpen && (
        <div className="editor-find" role="search" aria-label="Find and replace">
          <div className="editor-find-row">
            <Search size={13} />
            <input
              ref={findInputRef}
              className="input editor-find-input"
              value={query}
              onChange={event => setQuery(event.target.value)}
              onKeyDown={handleFindKeyDown}
              placeholder="Find"
              aria-label="Find query"
              spellCheck={false}
            />
            <button
              type="button"
              className="ghost-button small-button"
              onClick={() => setCaseSensitive(flag => !flag)}
              aria-pressed={caseSensitive}
              title="Match case"
            >
              Aa
            </button>
            <span className="editor-find-count" aria-live="polite">
              {query ? (matches.length > 0 ? `${activeIndex + 1}/${matches.length}` : '0/0') : ''}
            </span>
            <button
              type="button"
              className="ghost-button small-button"
              onClick={() => goToMatch(-1)}
              disabled={matches.length === 0}
              aria-label="Previous match"
            >
              <ChevronUp size={13} />
            </button>
            <button
              type="button"
              className="ghost-button small-button"
              onClick={() => goToMatch(1)}
              disabled={matches.length === 0}
              aria-label="Next match"
            >
              <ChevronDown size={13} />
            </button>
            <button
              type="button"
              className="ghost-button small-button"
              onClick={() => setReplaceOpen(flag => !flag)}
              aria-expanded={replaceOpen}
              title="Toggle replace"
            >
              <Replace size={13} />
            </button>
            <button type="button" className="ghost-button small-button" onClick={closeFind} aria-label="Close find">
              <X size={13} />
            </button>
          </div>
          {replaceOpen && (
            <div className="editor-find-row">
              <Replace size={13} />
              <input
                className="input editor-find-input"
                value={replacement}
                onChange={event => setReplacement(event.target.value)}
                onKeyDown={event => {
                  if (event.key === 'Enter') {
                    event.preventDefault()
                    replaceCurrent()
                  } else if (event.key === 'Escape') {
                    event.preventDefault()
                    closeFind()
                  }
                }}
                placeholder="Replace with"
                aria-label="Replacement text"
                spellCheck={false}
              />
              <button
                type="button"
                className="secondary-button small-button"
                onClick={replaceCurrent}
                disabled={matches.length === 0}
              >
                Replace
              </button>
              <button
                type="button"
                className="secondary-button small-button"
                onClick={replaceAll}
                disabled={matches.length === 0}
              >
                Replace all
              </button>
            </div>
          )}
        </div>
      )}

      {loading ? (
        <div className="file-preview-empty">
          <Loader2 size={18} className="spin" /> Loading file…
        </div>
      ) : loadError ? (
        <div className="file-preview-empty" role="alert">
          <AlertTriangle size={22} />
          <strong>Cannot open this file</strong>
          <span>{loadError}</span>
        </div>
      ) : showEditor ? (
        <>
          {saveNotice && (
            <div className="save-notice" role="status">
              <CheckCircle2 size={13} /> {saveNotice}
            </div>
          )}
          {saveError && (
            <div className="save-error" role="alert">
              <span>{saveError}</span>
              {saveError.toLowerCase().includes('changed') && (
                <button className="secondary-button small-button" onClick={onReload}>
                  Reload latest file
                </button>
              )}
            </div>
          )}
          <div className="editor-surface">
            <div className="code-editor-gutter" ref={gutterRef} aria-hidden="true">
              {Array.from({ length: lineCount }, (_, index) => (
                <div key={index}>{index + 1}</div>
              ))}
            </div>
            <pre className="code-editor-highlight" ref={highlightRef} aria-hidden="true" dangerouslySetInnerHTML={{ __html: highlighted }} />
            <textarea
              ref={textareaRef}
              className="code-editor"
              value={value}
              onChange={event => applyEdit(event.target.value)}
              onKeyDown={handleTextareaKeyDown}
              onScroll={syncScroll}
              spellCheck={false}
              aria-label={`Edit ${activePath}`}
            />
          </div>
          <div className="editor-foot">
            <span>
              {value.length.toLocaleString()} chars · {value.split('\n').length} lines · {language}
            </span>
            <span>Save checks SHA-256 before replacing the file · text files up to 1 MB</span>
          </div>
        </>
      ) : (
        <div className="file-preview-empty">
          <strong>Select a file</strong>
          <span>
            Choose a text file from the explorer to view and edit it. Opened files stay in tabs. Direct edits are saved with a hash check; AI changes arrive as
            proposals.
          </span>
        </div>
      )}
    </section>
  )
}
