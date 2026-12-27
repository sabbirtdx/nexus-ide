const configuredOrigin = ((import.meta.env.VITE_NEXUS_RUNTIME_ORIGIN as string | undefined) || '')
  .trim()
  .replace(/\/+$/, '')

function defaultRuntimeOrigin(): string {
  if (typeof window === 'undefined') return 'http://127.0.0.1:8765'
  const { protocol, hostname } = window.location
  if (import.meta.env.DEV) {
    // Vite dev server (HMR) runs on its own port: the local runtime stays on 8765 on the same host.
    return `${protocol}//${hostname || '127.0.0.1'}:8765`
  }
  // Production builds are served by the runtime itself (single-port hosting) or a
  // same-origin HTTPS proxy in front of it, so relative /api/v1 URLs are correct.
  return ''
}

export const RUNTIME_ORIGIN = configuredOrigin || defaultRuntimeOrigin()
export const API_BASE = `${RUNTIME_ORIGIN}/api/v1`

export function runtimeOriginLabel(): string {
  if (RUNTIME_ORIGIN) return RUNTIME_ORIGIN
  if (typeof window === 'undefined') return 'http://127.0.0.1:8765'
  return window.location.origin
}
