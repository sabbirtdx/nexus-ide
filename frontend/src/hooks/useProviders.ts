import { useEffect, useState } from 'react'
import { api } from '../services/api'

export type ProviderModel = {
  id: string
  name?: string
  capabilities?: string[]
  context_window?: number | null
  pricing?: {
    prompt_per_million_usd?: number
    completion_per_million_usd?: number
    all_listed_prices_zero?: boolean
  } | null
  [key: string]: unknown
}

export type ProviderRecord = {
  id: string
  name: string
  description: string
  docs_url?: string
  adapter?: string
  classification: string
  base_classification?: string
  requires_api_key: boolean
  requires_paid_opt_in: boolean
  has_api_key: boolean
  key_hint: string
  configured: boolean
  reasons: string[]
  config: {
    enabled: boolean
    base_url: string
    effective_base_url: string
    fixed_base_url?: boolean
    default_model: string
    paid_opt_in: boolean
    priority: number
    models: ProviderModel[]
    models_discovered_at?: string | null
    last_test_status: string
    last_test_at?: string | null
    last_latency_ms?: number | null
    last_error?: string
    last_generation?: {
      status: string
      model: string
      latency_ms?: number
      error?: string
      source?: string
      tested_at?: string
    } | null
    updated_at?: string | null
  }
}

export function useProviders() {
  const [providers, setProviders] = useState<ProviderRecord[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [reloadToken, setReloadToken] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    api
      .get<ProviderRecord[]>('/providers', controller.signal)
      .then(data => {
        if (controller.signal.aborted) return
        setProviders(data)
        setError('')
      })
      .catch(reason => {
        if (controller.signal.aborted) return
        setError(reason instanceof Error ? reason.message : 'Could not load providers.')
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false)
      })
    return () => controller.abort()
  }, [reloadToken])

  return { providers, loading, error, reload: () => setReloadToken(value => value + 1) }
}
