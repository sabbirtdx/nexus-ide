import { useEffect, useState } from 'react'
import { listProjects, ProjectRecord } from '../services/projects'

export function useProjects() {
  const [projects, setProjects] = useState<ProjectRecord[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [reloadToken, setReloadToken] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    listProjects(controller.signal)
      .then(data => {
        if (controller.signal.aborted) return
        setProjects(data)
        setError('')
      })
      .catch(reason => {
        if (controller.signal.aborted) return
        setError(reason instanceof Error ? reason.message : 'Could not load projects.')
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false)
      })
    return () => controller.abort()
  }, [reloadToken])

  return { projects, loading, error, reload: () => setReloadToken(value => value + 1) }
}
