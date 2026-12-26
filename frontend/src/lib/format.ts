export function formatDate(value?: string | null): string {
  if (!value) return '—'
  const normalized = /[zZ]|[+-]\d\d:?\d\d$/.test(value) ? value : `${value}Z`
  const date = new Date(normalized)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export function formatBytes(value?: number | null): string {
  if (value === undefined || value === null || Number.isNaN(value)) return '—'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let amount = Math.max(0, Number(value))
  let unit = 0
  while (amount >= 1024 && unit < units.length - 1) {
    amount /= 1024
    unit += 1
  }
  return `${amount >= 10 || unit === 0 ? amount.toFixed(0) : amount.toFixed(1)} ${units[unit]}`
}

export function shortId(value?: string | null, length = 8): string {
  if (!value) return '—'
  return value.length > length ? value.slice(0, length) : value
}

export function jsonText(value: unknown): string {
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return String(value)
  }
}

export function truncate(value: unknown, max = 140): string {
  const text = typeof value === 'string' ? value : String(value ?? '')
  return text.length > max ? `${text.slice(0, max - 1)}…` : text
}

export function stateClass(state: string): string {
  const upper = state.toUpperCase()
  if (upper.includes('BLOCKED')) return 'blocked'
  if (upper.includes('NOT IMPLEMENTED')) return 'missing'
  if (upper.includes('UNVERIFIED')) return 'unverified'
  if (upper.includes('PARTIAL')) return 'partial'
  if (upper.includes('VERIFIED')) return 'verified'
  if (upper.includes('IMPLEMENTED') || upper.includes('AVAILABLE')) return 'implemented'
  return 'neutral'
}

export function statusClass(status: string): string {
  const lowered = status.toLowerCase()
  if (['completed', 'complete', 'ready', 'connected', 'approved', 'applied', 'ok', 'success', 'available', 'allow', 'active', 'enabled'].includes(lowered)) return 'verified'
  if (['failed', 'error', 'denied', 'rejected', 'blocked', 'conflict', 'unavailable', 'deny', 'disabled'].includes(lowered)) return 'blocked'
  if (['queued', 'running', 'pending', 'streaming', 'awaiting_approval', 'creating', 'checking'].includes(lowered)) return 'unverified'
  if (['cancelled', 'skipped', 'revoked', 'consumed'].includes(lowered)) return 'neutral'
  return 'neutral'
}
