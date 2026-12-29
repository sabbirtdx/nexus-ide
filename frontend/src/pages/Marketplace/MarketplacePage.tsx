import { useEffect, useState } from 'react'
import { AlertTriangle, CheckCircle2, Loader2, Plus, RefreshCw, ShieldCheck, Store, Trash2 } from 'lucide-react'
import { api, createApproval, decideApproval, errorText } from '../../services/api'
import type { ApprovalRecord } from '../../services/api'
import { useProjects } from '../../hooks/useProjects'
import { ErrorNotice, LoadingBlock, PageHeader, Section, StatusBadge } from '../../components/ui'
import { formatDate } from '../../lib/format'

type PluginPermission = { tool_name: string; permission: string }
type McpBlock = { name: string; transport: string; command: string; args: string[]; url: string } | null

type CatalogItem = {
  id: string
  name: string
  version: string
  description: string
  author: string
  source: string
  permissions: PluginPermission[]
  mcp: McpBlock
  installed: boolean
  status: string
  mcp_server_id: string | null
  approval_payload: { plugin_id: string; version: string; manifest_sha256: string }
}

type CatalogIssue = { source: string; error: string }

type CatalogResponse = {
  plugin_dir: string
  catalog: CatalogItem[]
  issues: CatalogIssue[]
  installed_count: number
  trust_note: string
}

type RequestedPermission = PluginPermission & {
  grants: { subject_type: string; subject_id: string; permission: string }[]
}

type Grant = {
  id: string
  subject_type: string
  subject_id: string
  tool_name: string
  permission: string
  scope: Record<string, unknown>
  created_at: string
  revoked_at: string | null
  active: boolean
}

type PermissionReport = {
  plugin_id: string
  requested: RequestedPermission[]
  grants: Grant[]
  note: string
}

type RoleItem = { id: string; name: string }
type ToolCatalog = { tools: { id: string; implemented: boolean }[] }

type PendingInstall = { approval: ApprovalRecord; item: CatalogItem }

export default function MarketplacePage() {
  const { projects } = useProjects()
  const [catalog, setCatalog] = useState<CatalogResponse | null>(null)
  const [roles, setRoles] = useState<RoleItem[]>([])
  const [implementedTools, setImplementedTools] = useState<string[] | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState('')
  const [pending, setPending] = useState<PendingInstall | null>(null)

  const [selectedId, setSelectedId] = useState('')
  const [report, setReport] = useState<PermissionReport | null>(null)
  const [subjectType, setSubjectType] = useState<'agent_role' | 'project'>('agent_role')
  const [subjectId, setSubjectId] = useState('')
  const [requestedIndex, setRequestedIndex] = useState(0)

  async function loadCatalog() {
    setError('')
    try {
      const [catalogResult, rolesResult] = await Promise.allSettled([
        api.get<CatalogResponse>('/marketplace'),
        api.get<RoleItem[]>('/agents/roles'),
      ])
      if (catalogResult.status === 'rejected') throw catalogResult.reason
      setCatalog({
        plugin_dir: catalogResult.value?.plugin_dir ?? '',
        catalog: Array.isArray(catalogResult.value?.catalog) ? catalogResult.value.catalog : [],
        issues: Array.isArray(catalogResult.value?.issues) ? catalogResult.value.issues : [],
        installed_count: catalogResult.value?.installed_count ?? 0,
        trust_note: catalogResult.value?.trust_note ?? '',
      })
      if (rolesResult.status === 'fulfilled') {
        setRoles(Array.isArray(rolesResult.value) ? rolesResult.value : [])
      } else {
        setRoles([])
      }
      try {
        const toolCatalog = await api.get<ToolCatalog>('/tools')
        setImplementedTools(
          Array.isArray(toolCatalog?.tools)
            ? toolCatalog.tools.filter(tool => tool.implemented).map(tool => tool.id)
            : null,
        )
      } catch {
        // Keep the backend as the final permission validator if the tool catalog is unavailable.
        setImplementedTools(null)
      }
    } catch (reason) {
      setError(errorText(reason, 'Could not load the local plugin catalog.'))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void loadCatalog()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    if (subjectType === 'agent_role') {
      if (!roles.some(role => role.id === subjectId)) setSubjectId(roles[0]?.id ?? '')
    } else if (!projects.some(project => project.id === subjectId)) {
      setSubjectId(projects[0]?.id ?? '')
    }
  }, [subjectType, roles, projects, subjectId])

  async function loadReport(pluginId: string) {
    setError('')
    try {
      const result = await api.get<PermissionReport>(`/marketplace/plugins/${encodeURIComponent(pluginId)}/permissions`)
      setSelectedId(pluginId)
      setReport(result)
      setRequestedIndex(0)
    } catch (reason) {
      setError(errorText(reason, 'Could not load plugin permissions.'))
    }
  }

  async function requestInstall(item: CatalogItem) {
    setBusy(`install-${item.id}`)
    setError('')
    setNotice('')
    try {
      const approval = await createApproval(
        'plugin_install',
        item.id,
        item.approval_payload,
        `Install plugin ${item.name} v${item.version} from the local catalog.`,
      )
      setPending({ approval, item })
      setNotice(`Approval ${approval.id} created for kind plugin_install.`)
    } catch (reason) {
      setError(errorText(reason, 'Could not create the plugin install approval.'))
    } finally {
      setBusy('')
    }
  }

  async function executeInstall(target: PendingInstall, approveFirst: boolean) {
    setBusy(`install-${target.item.id}`)
    setError('')
    setNotice('')
    try {
      if (approveFirst) {
        await decideApproval(target.approval.id, true, 'Approved on Marketplace page for plugin install.')
      }
      const installed = await api.post<{ id: string; mcp_server_id: string | null }>(
        `/marketplace/plugins/${encodeURIComponent(target.item.id)}/install`,
        { approval_id: target.approval.id },
      )
      setPending(null)
      setNotice(
        installed.mcp_server_id
          ? `Plugin ${target.item.name} installed. Its MCP server is registered disabled — enable it here, then approve mcp_connect on Tools & MCP before it starts.`
          : `Plugin ${target.item.name} installed. Requested permissions still need explicit grants.`,
      )
      await loadCatalog()
      await loadReport(target.item.id)
    } catch (reason) {
      setError(errorText(reason, 'Could not install the plugin.'))
    } finally {
      setBusy('')
    }
  }

  async function toggleEnabled(item: CatalogItem, enable: boolean) {
    setBusy(`toggle-${item.id}`)
    setError('')
    setNotice('')
    try {
      const updated = await api.post<{ status: string }>(
        `/marketplace/plugins/${encodeURIComponent(item.id)}/${enable ? 'enable' : 'disable'}`,
      )
      setNotice(
        enable
          ? `Plugin ${item.name} enabled (${updated.status}). Starting its MCP server still requires an approved mcp_connect request.`
          : `Plugin ${item.name} disabled (${updated.status}).`,
      )
      await loadCatalog()
      if (selectedId === item.id) await loadReport(item.id)
    } catch (reason) {
      setError(errorText(reason, 'Could not update the plugin state.'))
    } finally {
      setBusy('')
    }
  }

  async function uninstall(item: CatalogItem) {
    setBusy(`remove-${item.id}`)
    setError('')
    setNotice('')
    try {
      const result = await api.delete<{ mcp_server_preserved: boolean; note: string }>(
        `/marketplace/plugins/${encodeURIComponent(item.id)}`,
      )
      setNotice(
        `Plugin ${item.name} uninstalled.${result.mcp_server_preserved ? ' Its MCP server record was kept disabled, so the configuration is not silently destroyed.' : ''}`,
      )
      if (selectedId === item.id) {
        setSelectedId('')
        setReport(null)
      }
      await loadCatalog()
    } catch (reason) {
      setError(errorText(reason, 'Could not uninstall the plugin.'))
    } finally {
      setBusy('')
    }
  }

  async function grantPermission() {
    if (!selectedId || !report || report.requested.length === 0 || !subjectId) return
    const requested = report.requested[Math.min(requestedIndex, report.requested.length - 1)]
    if (implementedTools && !implementedTools.includes(requested.tool_name)) {
      setError('This tool is not implemented. Permission grants are unavailable until it is implemented.')
      return
    }
    setBusy('grant')
    setError('')
    setNotice('')
    try {
      const granted = await api.post<Grant>(`/marketplace/plugins/${encodeURIComponent(selectedId)}/permissions`, {
        subject_type: subjectType,
        subject_id: subjectId,
        tool_name: requested.tool_name,
        permission: requested.permission,
      })
      setNotice(`Granted ${granted.permission} on ${granted.tool_name} to ${granted.subject_type} ${granted.subject_id}.`)
      await loadReport(selectedId)
    } catch (reason) {
      setError(errorText(reason, 'Could not grant the plugin permission.'))
    } finally {
      setBusy('')
    }
  }

  async function revokeGrant(permissionId: string) {
    if (!selectedId) return
    setBusy(`revoke-${permissionId}`)
    setError('')
    setNotice('')
    try {
      await api.delete(
        `/marketplace/plugins/${encodeURIComponent(selectedId)}/permissions/${encodeURIComponent(permissionId)}`,
      )
      setNotice('Plugin permission grant revoked.')
      await loadReport(selectedId)
    } catch (reason) {
      setError(errorText(reason, 'Could not revoke the plugin permission.'))
    } finally {
      setBusy('')
    }
  }

  const subjectOptions = subjectType === 'agent_role'
    ? roles.map(role => ({ id: role.id, label: role.name }))
    : projects.map(project => ({ id: project.id, label: project.name }))

  return (
    <section className="page-shell">
      <PageHeader
        icon={<Store size={21} />}
        title="Marketplace"
        description="Local plugin catalog. Installing consumes a single-use plugin_install approval and never executes plugin code: an MCP declaration registers a disabled server (connect and tool calls keep their own approvals), and requested permissions are granted explicitly per subject."
        actions={
          <button className="ghost-button small-button" onClick={() => void loadCatalog()}>
            <RefreshCw size={13} /> Rescan catalog
          </button>
        }
      />

      {error && <ErrorNotice message={error} />}
      {notice && (
        <div className="notice notice-ok" role="status">
          <CheckCircle2 size={15} />
          <span>{notice}</span>
        </div>
      )}

      {loading && !catalog ? (
        <LoadingBlock label="Scanning the local plugin catalog…" />
      ) : catalog && (
        <>
          <Section
            title="Local catalog"
            description={`${catalog.trust_note} Catalog directory: ${catalog.plugin_dir} (override with NEXUS_PLUGIN_DIR).`}
          >
            <p className="field-hint">
              {catalog.catalog.length} plugin{catalog.catalog.length === 1 ? '' : 's'} · {catalog.installed_count} installed · no remote registry
            </p>

            {catalog.catalog.length === 0 ? (
              <p className="field-hint">No valid plugin manifests found in the catalog directory.</p>
            ) : (
              <div className="list-stack">
                {catalog.catalog.map(item => (
                  <article className="list-row" key={item.id}>
                    <div className="list-row-main">
                      <div className="list-row-title">
                        <strong>{item.name}</strong>
                        <span className="field-hint mono">{item.id} · v{item.version}</span>
                        <StatusBadge status={item.installed ? item.status : 'available'} />
                      </div>
                      <p>{item.description || 'No description.'}</p>
                      <div className="chip-wrap">
                        <span className="chip">author: {item.author || 'unknown'}</span>
                        {item.mcp ? (
                          <span className="chip">mcp: {item.mcp.transport} · {item.mcp.name}</span>
                        ) : (
                          <span className="chip">no executable payload</span>
                        )}
                        <span className="chip">permissions requested: {item.permissions.length}</span>
                        {item.mcp_server_id && <span className="chip">mcp server: {item.mcp_server_id.slice(0, 8)}</span>}
                        <span className="chip">source: {item.source}</span>
                      </div>
                    </div>
                    <div className="row-actions">
                      {!item.installed ? (
                        <button
                          className="primary-button small-button"
                          onClick={() => void requestInstall(item)}
                          disabled={Boolean(busy)}
                        >
                          {busy === `install-${item.id}` ? <Loader2 size={13} className="spin" /> : <ShieldCheck size={13} />} Install
                        </button>
                      ) : (
                        <>
                          {item.status === 'installed' ? (
                            <button
                              className="ghost-button small-button"
                              onClick={() => void toggleEnabled(item, false)}
                              disabled={Boolean(busy)}
                            >
                              Disable
                            </button>
                          ) : (
                            <button
                              className="secondary-button small-button"
                              onClick={() => void toggleEnabled(item, true)}
                              disabled={Boolean(busy)}
                            >
                              Enable
                            </button>
                          )}
                          <button
                            className="ghost-button small-button"
                            onClick={() => void loadReport(item.id)}
                            disabled={Boolean(busy)}
                          >
                            <ShieldCheck size={13} /> Permissions
                          </button>
                          <button
                            className="ghost-button small-button"
                            onClick={() => void uninstall(item)}
                            disabled={Boolean(busy)}
                          >
                            <Trash2 size={13} /> Uninstall
                          </button>
                        </>
                      )}
                    </div>
                  </article>
                ))}
              </div>
            )}

            {pending && (
              <div className="approval-inline">
                <div>
                  <strong>Pending approval {pending.approval.id} · plugin_install</strong>
                  <p>
                    Subject <span className="mono">{pending.approval.subject_id}</span> · payload{' '}
                    <span className="mono">{JSON.stringify(pending.approval.payload)}</span>
                  </p>
                  <p className="field-hint">The approval is single-use and consumed when the install runs.</p>
                </div>
                <div className="row-actions">
                  <button
                    className="primary-button small-button"
                    onClick={() => void executeInstall(pending, true)}
                    disabled={Boolean(busy)}
                  >
                    {busy === `install-${pending.item.id}` ? <Loader2 size={13} className="spin" /> : <CheckCircle2 size={13} />} Approve &amp; install
                  </button>
                  <button
                    className="ghost-button small-button"
                    onClick={() => void executeInstall(pending, false)}
                    disabled={Boolean(busy)}
                  >
                    I approved it in Security Center
                  </button>
                  <button className="ghost-button small-button" onClick={() => setPending(null)} disabled={Boolean(busy)}>
                    Cancel
                  </button>
                </div>
              </div>
            )}

            {catalog.issues.length > 0 && (
              <div className="notice notice-warn">
                <AlertTriangle size={15} />
                <div>
                  <strong>Invalid manifests skipped (not installable):</strong>
                  <ul>
                    {catalog.issues.map(issue => (
                      <li key={issue.source}>
                        <span className="mono">{issue.source}</span> — {issue.error}
                      </li>
                    ))}
                  </ul>
                </div>
              </div>
            )}
          </Section>

          {selectedId && report && (
            <Section
              title={`Permissions · ${selectedId}`}
              description={report.note}
              actions={
                <button className="ghost-button small-button" onClick={() => { setSelectedId(''); setReport(null) }}>
                  Close
                </button>
              }
            >
              <div className="list-stack">
                {report.requested.length === 0 ? (
                  <p className="field-hint">This plugin declares no permission requests.</p>
                ) : (
                  report.requested.map(entry => (
                    <article className="list-row" key={`${entry.tool_name}-${entry.permission}`}>
                      <div className="list-row-main">
                        <div className="list-row-title">
                          <strong className="mono">{entry.tool_name}</strong>
                          <span className={`badge badge-${entry.permission === 'allow' ? 'verified' : 'blocked'}`}>
                            {entry.permission.toUpperCase()}
                          </span>
                          {entry.grants.length === 0 ? (
                            <span className="badge badge-neutral">NOT GRANTED</span>
                          ) : (
                            <span className="badge badge-verified">GRANTED ×{entry.grants.length}</span>
                          )}
                        </div>
                        <p className="list-row-sub">
                          {entry.grants.length === 0
                            ? 'No grants yet.'
                            : `Granted to ${entry.grants.map(grant => `${grant.subject_type} ${grant.subject_id}`).join(', ')}.`}
                        </p>
                      </div>
                    </article>
                  ))
                )}
              </div>

              {report.requested.length > 0 && (
                <form
                  className="form-grid four-col"
                  onSubmit={event => {
                    event.preventDefault()
                    void grantPermission()
                  }}
                >
                  <label className="form-field">
                    <span>Subject type</span>
                    <select
                      className="select"
                      value={subjectType}
                      onChange={event => setSubjectType(event.target.value as 'agent_role' | 'project')}
                    >
                      <option value="agent_role">Agent role</option>
                      <option value="project">Project</option>
                    </select>
                  </label>
                  <label className="form-field">
                    <span>Subject</span>
                    <select className="select" value={subjectId} onChange={event => setSubjectId(event.target.value)}>
                      {subjectOptions.length === 0 && <option value="">None available</option>}
                      {subjectOptions.map(option => (
                        <option key={option.id} value={option.id}>
                          {option.label}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="form-field">
                    <span>Requested permission</span>
                    <select
                      className="select"
                      value={requestedIndex}
                      onChange={event => setRequestedIndex(Number(event.target.value))}
                    >
                      {report.requested.map((entry, index) => {
                        const unavailable = implementedTools !== null && !implementedTools.includes(entry.tool_name)
                        return (
                          <option key={`${entry.tool_name}-${entry.permission}`} value={index} disabled={unavailable}>
                            {entry.tool_name} → {entry.permission}{unavailable ? ' (not implemented — unavailable)' : ''}
                          </option>
                        )
                      })}
                    </select>
                  </label>
                  <div className="form-actions">
                    <button
                      className="primary-button"
                      type="submit"
                      disabled={
                        busy === 'grant' ||
                        !subjectId ||
                        Boolean(report.requested[Math.min(requestedIndex, report.requested.length - 1)] && implementedTools && !implementedTools.includes(report.requested[Math.min(requestedIndex, report.requested.length - 1)].tool_name))
                      }
                    >
                      {busy === 'grant' ? <Loader2 size={14} className="spin" /> : <Plus size={14} />} Grant
                    </button>
                  </div>
                </form>
              )}

              {report.grants.length > 0 && (
                <div className="list-stack">
                  {report.grants.map(grant => (
                    <article className="list-row" key={grant.id}>
                      <div className="list-row-main">
                        <div className="list-row-title">
                          <strong className="mono">{grant.tool_name}</strong>
                          <span className={`badge badge-${grant.permission === 'allow' ? 'verified' : 'blocked'}`}>
                            {grant.permission.toUpperCase()}
                          </span>
                          <span className="badge badge-neutral">{grant.subject_type}</span>
                          <span className="badge badge-neutral">{grant.subject_id}</span>
                        </div>
                        <p className="list-row-sub">
                          Created {formatDate(grant.created_at)} · scope <span className="mono">{JSON.stringify(grant.scope)}</span>
                        </p>
                      </div>
                      <button
                        className="ghost-button small-button"
                        onClick={() => void revokeGrant(grant.id)}
                        disabled={busy === `revoke-${grant.id}`}
                      >
                        <Trash2 size={13} /> Revoke
                      </button>
                    </article>
                  ))}
                </div>
              )}
            </Section>
          )}
        </>
      )}
    </section>
  )
}
