export type HighlightLanguage =
  | 'javascript'
  | 'python'
  | 'json'
  | 'css'
  | 'html'
  | 'shell'
  | 'sql'
  | 'yaml'
  | 'markdown'
  | 'plain'

const EXTENSION_LANGUAGES: Record<string, HighlightLanguage> = {
  js: 'javascript',
  jsx: 'javascript',
  mjs: 'javascript',
  cjs: 'javascript',
  ts: 'javascript',
  tsx: 'javascript',
  json: 'json',
  jsonc: 'json',
  py: 'python',
  pyw: 'python',
  css: 'css',
  scss: 'css',
  html: 'html',
  htm: 'html',
  svg: 'html',
  xml: 'html',
  sh: 'shell',
  bash: 'shell',
  zsh: 'shell',
  sql: 'sql',
  yml: 'yaml',
  yaml: 'yaml',
  md: 'markdown',
  markdown: 'markdown',
}

const FILENAME_LANGUAGES: Record<string, HighlightLanguage> = {
  dockerfile: 'shell',
  '.bashrc': 'shell',
  '.zshrc': 'shell',
  '.profile': 'shell',
}

export function languageForPath(path: string): HighlightLanguage {
  const name = path.split('/').pop() ?? path
  const lower = name.toLowerCase()
  const byName = FILENAME_LANGUAGES[lower]
  if (byName) return byName
  const dot = lower.lastIndexOf('.')
  if (dot <= 0) return 'plain'
  return EXTENSION_LANGUAGES[lower.slice(dot + 1)] ?? 'plain'
}

const JS_KEYWORDS =
  'const|let|var|function|return|if|else|for|while|do|break|continue|new|delete|typeof|instanceof|in|of|class|extends|super|this|import|from|export|default|async|await|yield|try|catch|finally|throw|switch|case|default|void|enum|interface|type|implements|public|private|protected|readonly|static|as|satisfies|null|undefined|true|false'

const PYTHON_KEYWORDS =
  'def|class|return|if|elif|else|for|while|import|from|as|with|try|except|finally|raise|pass|break|continue|in|not|and|or|is|lambda|global|nonlocal|None|True|False|async|await|yield|del|assert'

const SQL_KEYWORDS =
  'select|from|where|insert|into|values|update|set|delete|create|table|drop|alter|add|primary|key|foreign|references|unique|index|join|left|right|inner|outer|on|group|by|order|having|limit|offset|and|or|not|null|as|distinct|case|when|then|else|end|exists|in|like|between|union|all|with|returning'

const SHELL_KEYWORDS =
  'if|then|elif|else|fi|for|in|do|done|while|until|case|esac|function|select|time|export|local|declare|readonly|return|exit|echo|printf|read|cd|set|unset|trap|source'

type PatternSpec = { regex: RegExp; classes: string[] }

const PATTERNS: Record<Exclude<HighlightLanguage, 'plain'>, PatternSpec> = {
  javascript: {
    regex: new RegExp(
      '(/\\*[\\s\\S]*?\\*/|//[^\\n]*)' +
        '|(`(?:\\\\.|[^`\\\\])*`|"(?:\\\\.|[^"\\\\\\n])*"|\'(?:\\\\.|[^\'\\\\\\n])*\')' +
        '|\\b(0[xX][0-9a-fA-F]+|\\d+\\.?\\d*(?:[eE][+-]?\\d+)?)\\b' +
        `|\\b(${JS_KEYWORDS})\\b`,
      'g',
    ),
    classes: ['tok-comment', 'tok-string', 'tok-number', 'tok-keyword'],
  },
  python: {
    regex: new RegExp(
      '(#[^\\n]*)' +
        '|("""[\\s\\S]*?"""|\'\'\'[\\s\\S]*?\'\'\'|"(?:\\\\.|[^"\\\\\\n])*"|\'(?:\\\\.|[^\'\\\\\\n])*\')' +
        '|\\b(\\d+\\.?\\d*)\\b' +
        `|\\b(${PYTHON_KEYWORDS})\\b`,
      'g',
    ),
    classes: ['tok-comment', 'tok-string', 'tok-number', 'tok-keyword'],
  },
  json: {
    regex: /("(?:\\.|[^"\\])*")(?=\s*:)|("(?:\\.|[^"\\])*")|\b(-?\d+\.?\d*(?:[eE][+-]?\d+)?)\b|\b(true|false|null)\b/g,
    classes: ['tok-key', 'tok-string', 'tok-number', 'tok-keyword'],
  },
  css: {
    regex: new RegExp(
      '(/\\*[\\s\\S]*?\\*/)' +
        '|("(?:\\\\.|[^"\\\\])*"|\'(?:\\\\.|[^\'\\\\])*\')' +
        '|(@[a-zA-Z-]+)' +
        '|(#[0-9a-fA-F]{3,8}\\b)' +
        '|(\\b\\d+\\.?\\d*(?:px|em|rem|%|vh|vw|vmin|vmax|s|ms|deg|fr)?\\b)',
      'g',
    ),
    classes: ['tok-comment', 'tok-string', 'tok-keyword', 'tok-number', 'tok-number'],
  },
  html: {
    regex: /(<!--[\s\S]*?-->)|(<\/?[a-zA-Z][\w:.-]*|\/?>)|("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')/g,
    classes: ['tok-comment', 'tok-tag', 'tok-string'],
  },
  shell: {
    regex: new RegExp(
      '(#[^\\n]*)' +
        '|("(?:\\\\.|[^"\\\\])*"|\'(?:[^\']*)\')' +
        '|\\b(\\d+\\.?\\d*)\\b' +
        `|\\b(${SHELL_KEYWORDS})\\b`,
      'g',
    ),
    classes: ['tok-comment', 'tok-string', 'tok-number', 'tok-keyword'],
  },
  sql: {
    regex: new RegExp(
      '(--[^\\n]*|/\\*[\\s\\S]*?\\*/)' +
        "|('(?:''|[^'])*')" +
        `|\\b(${SQL_KEYWORDS})\\b`,
      'gi',
    ),
    classes: ['tok-comment', 'tok-string', 'tok-keyword'],
  },
  yaml: {
    regex: new RegExp(
      '(#[^\\n]*)' +
        '|("(?:\\\\.|[^"\\\\])*"|\'(?:[^\']*)\')' +
        '|^(\\s*[\\w.\\-]+)(?=:)' +
        '|\\b(true|false|null|~)\\b' +
        '|\\b(\\d+\\.?\\d*)\\b',
      'gm',
    ),
    classes: ['tok-comment', 'tok-string', 'tok-key', 'tok-keyword', 'tok-number'],
  },
  markdown: {
    regex: new RegExp(
      '(^#{1,6} [^\\n]*)' +
        '|(`[^`\\n]+`)' +
        '|(\\*\\*[^*\\n]+\\*\\*|__[^_\\n]+__)' +
        '|(\\[[^\\]\\n]+\\]\\([^)\\n]+\\))' +
        '|(^\\s*>[^\\n]*)',
      'gm',
    ),
    classes: ['tok-keyword', 'tok-string', 'tok-keyword', 'tok-tag', 'tok-comment'],
  },
}

function escapeHtml(text: string): string {
  return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
}

type Segment = { start: number; end: number; classes: string[] }

function tokenize(code: string, language: HighlightLanguage): Segment[] {
  if (language === 'plain') return []
  const spec = PATTERNS[language]
  const segments: Segment[] = []
  const regex = new RegExp(spec.regex.source, spec.regex.flags)
  let match: RegExpExecArray | null
  while ((match = regex.exec(code)) !== null) {
    if (match[0].length === 0) {
      regex.lastIndex += 1
      continue
    }
    let groupIndex = 1
    for (let group = 1; group < match.length; group += 1) {
      if (match[group] !== undefined) {
        groupIndex = group
        break
      }
    }
    const classes = spec.classes[groupIndex - 1]
    if (classes) segments.push({ start: match.index, end: match.index + match[0].length, classes: [classes] })
  }
  return segments
}

export type FindMatch = { start: number; end: number }

export function findMatches(value: string, query: string, caseSensitive: boolean): FindMatch[] {
  if (!query) return []
  const haystack = caseSensitive ? value : value.toLowerCase()
  const needle = caseSensitive ? query : query.toLowerCase()
  const matches: FindMatch[] = []
  let index = haystack.indexOf(needle)
  while (index !== -1 && matches.length < 5000) {
    matches.push({ start: index, end: index + needle.length })
    index = haystack.indexOf(needle, index + Math.max(needle.length, 1))
  }
  return matches
}

/**
 * Render highlighted HTML for the editor's background layer, optionally
 * wrapping find matches (including the active match) in <mark> spans.
 */
export function highlightHtml(
  code: string,
  language: HighlightLanguage,
  matches: FindMatch[] = [],
  activeIndex = -1,
): string {
  const tokens = tokenize(code, language)
  const boundaries = new Set<number>([0, code.length])
  for (const segment of tokens) {
    boundaries.add(segment.start)
    boundaries.add(segment.end)
  }
  matches.forEach(match => {
    boundaries.add(match.start)
    boundaries.add(match.end)
  })
  const points = [...boundaries].sort((a, b) => a - b)
  const parts: string[] = []
  for (let i = 0; i < points.length - 1; i += 1) {
    const start = points[i]
    const end = points[i + 1]
    if (end <= start) continue
    const text = code.slice(start, end)
    const classes: string[] = []
    for (const token of tokens) {
      if (token.start <= start && token.end >= end) {
        classes.push(...token.classes)
        break
      }
    }
    const matchIndex = matches.findIndex(match => match.start <= start && match.end >= end)
    if (matchIndex !== -1) {
      classes.push(matchIndex === activeIndex ? 'find-hit active' : 'find-hit')
    }
    const escaped = escapeHtml(text)
    parts.push(classes.length > 0 ? `<span class="${classes.join(' ')}">${escaped}</span>` : escaped)
  }
  return parts.join('')
}
