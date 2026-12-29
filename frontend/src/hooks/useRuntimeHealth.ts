import { useEffect, useState } from 'react'
import { checkRuntimeHealth } from '../services/runtime'

export type RuntimeConnectionState = 'checking' | 'connected' | 'offline'

const CHECK_INTERVAL_MS = 10000
const CHECK_TIMEOUT_MS = 2500

export function useRuntimeHealth(): RuntimeConnectionState {
  const [state, setState] = useState<RuntimeConnectionState>('checking')

  useEffect(() => {
    let disposed = false
    let nextCheck: number | undefined
    let activeController: AbortController | undefined

    const clearScheduledCheck = () => {
      if (nextCheck !== undefined) {
        window.clearTimeout(nextCheck)
        nextCheck = undefined
      }
    }

    const scheduleCheck = () => {
      clearScheduledCheck()
      if (!disposed && document.visibilityState === 'visible') {
        nextCheck = window.setTimeout(() => void check(), CHECK_INTERVAL_MS)
      }
    }

    const check = async () => {
      if (disposed || document.visibilityState !== 'visible') return
      activeController?.abort()
      const controller = new AbortController()
      activeController = controller
      const timeout = window.setTimeout(() => controller.abort(), CHECK_TIMEOUT_MS)

      try {
        await checkRuntimeHealth(controller.signal)
        if (!disposed && activeController === controller) setState('connected')
      } catch {
        if (!disposed && activeController === controller) setState('offline')
      } finally {
        window.clearTimeout(timeout)
        if (activeController === controller) activeController = undefined
        scheduleCheck()
      }
    }

    const onOnline = () => {
      if (!disposed) {
        setState('checking')
        void check()
      }
    }

    const onOffline = () => {
      clearScheduledCheck()
      activeController?.abort()
      activeController = undefined
      if (!disposed) setState('offline')
    }

    const onVisibilityChange = () => {
      if (document.visibilityState === 'visible') {
        setState('checking')
        void check()
      } else {
        clearScheduledCheck()
        activeController?.abort()
        activeController = undefined
      }
    }

    window.addEventListener('online', onOnline)
    window.addEventListener('offline', onOffline)
    document.addEventListener('visibilitychange', onVisibilityChange)
    void check()

    return () => {
      disposed = true
      clearScheduledCheck()
      activeController?.abort()
      window.removeEventListener('online', onOnline)
      window.removeEventListener('offline', onOffline)
      document.removeEventListener('visibilitychange', onVisibilityChange)
    }
  }, [])

  return state
}
