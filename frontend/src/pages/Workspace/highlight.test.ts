import { describe, expect, it } from 'vitest'
import { findMatches, highlightHtml, languageForPath } from './highlight'

describe('languageForPath', () => {
  it('maps common extensions to highlight languages', () => {
    expect(languageForPath('src/App.tsx')).toBe('javascript')
    expect(languageForPath('src/util.js')).toBe('javascript')
    expect(languageForPath('scripts/run.py')).toBe('python')
    expect(languageForPath('data/config.json')).toBe('json')
    expect(languageForPath('styles/site.css')).toBe('css')
    expect(languageForPath('public/index.html')).toBe('html')
    expect(languageForPath('deploy.sh')).toBe('shell')
    expect(languageForPath('query.sql')).toBe('sql')
    expect(languageForPath('config.yaml')).toBe('yaml')
    expect(languageForPath('README.md')).toBe('markdown')
  })

  it('falls back to plain for unknown or extensionless files', () => {
    expect(languageForPath('LICENSE')).toBe('plain')
    expect(languageForPath('archive.bin')).toBe('plain')
    expect(languageForPath('Dockerfile')).toBe('shell')
  })
})

describe('highlightHtml', () => {
  it('wraps keywords, strings, and comments in token spans', () => {
    const html = highlightHtml('const x = "hi" // note', 'javascript')
    expect(html).toContain('<span class="tok-keyword">const</span>')
    expect(html).toContain('<span class="tok-string">"hi"</span>')
    expect(html).toContain('<span class="tok-comment">// note</span>')
  })

  it('escapes HTML in source text', () => {
    const html = highlightHtml('a <script>alert(1)</script> b', 'plain')
    expect(html).toContain('&lt;script&gt;')
    expect(html).not.toContain('<script>')
  })

  it('marks JSON object keys distinctly from values', () => {
    const html = highlightHtml('{"name": "nexus"}', 'json')
    expect(html).toContain('<span class="tok-key">"name"</span>')
    expect(html).toContain('<span class="tok-string">"nexus"</span>')
  })

  it('does not tokenize keywords inside strings', () => {
    const html = highlightHtml('const s = "const not keyword"', 'javascript')
    const stringSpan = html.indexOf('tok-string')
    const keywordSpans = html.split('tok-keyword').length - 1
    expect(stringSpan).toBeGreaterThan(-1)
    expect(keywordSpans).toBe(1)
  })

  it('wraps find matches and marks the active one', () => {
    const html = highlightHtml('foo bar foo', 'plain', [
      { start: 0, end: 3 },
      { start: 8, end: 11 },
    ], 1)
    expect(html).toContain('class="find-hit active"')
    expect(html.match(/find-hit/g)?.length).toBe(2)
  })

  it('highlights python comments and def keywords', () => {
    const html = highlightHtml('# header\ndef build():', 'python')
    expect(html).toContain('<span class="tok-comment"># header</span>')
    expect(html).toContain('<span class="tok-keyword">def</span>')
  })
})

describe('findMatches', () => {
  it('returns an empty list for an empty query', () => {
    expect(findMatches('abc', '', false)).toEqual([])
  })

  it('finds non-overlapping matches in order', () => {
    expect(findMatches('aaaa', 'aa', true)).toEqual([
      { start: 0, end: 2 },
      { start: 2, end: 4 },
    ])
  })

  it('honors case sensitivity', () => {
    expect(findMatches('Foo foo', 'foo', true)).toEqual([{ start: 4, end: 7 }])
    expect(findMatches('Foo foo', 'foo', false)).toHaveLength(2)
  })
})
