import { useEffect, useState } from 'react'
import { checkRuntimeHealth } from '../services/runtime'

export type RuntimeConnectionState = 'checking' | 'connected' | 'offline'

export function useRuntimeHealth(): RuntimeConnectionState {
  const [state, setState] = useState<RuntimeConnectionState>('checking')

  useEffect(() => {
    let disposed = false
    let nextCheck: number | undefined
    let activeController: AbortController | undefined

    const check = async () => {
      activeController = new AbortController()
      const timeout = window.setTimeout(() => activeController?.abort(), 2500)

      try {
        await checkRuntimeHealth(activeController.signal)
        if (!disposed) setState('connected')
      } catch {
        if (!disposed) setState('offline')
      } finally {
        window.clearTimeout(timeout)
        if (!disposed) nextCheck = window.setTimeout(check, 10000)
      }
    }

    void check()

    return () => {
      disposed = true
      if (nextCheck !== undefined) window.clearTimeout(nextCheck)
      activeController?.abort()
    }
  }, [])

  return state
}
