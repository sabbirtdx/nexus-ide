import { FormEvent, useEffect, useState } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Command,
  Loader2,
  Play,
  Plus,
  RefreshCw,
  Server,
  ShieldCheck,
  Trash2,
  Wrench,
} from 'lucide-react'
import { api, createApproval, decideApproval, errorText } from '../../services/api'
import type { ApprovalRecord } from '../../services/api'
import { useProjects } from '../../hooks/useProjects'
import { Checkbox, ErrorNotice, JsonView, LoadingBlock, PageHeader, Section, StateBadge } from '../../components/ui'
import { formatDate, shortId } from '../../lib/format'

type ToolManifest = {
  id: string
  name: string
  category: string
  description: string
  risk: string
  requires_approval: boolean
  implemented: boolean
}

type ToolPermission = {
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

type ToolsData = {
  tools: ToolManifest[]
  permissions: ToolPermission[]
  defaults: Record<string, string[]>
  default_roles: Record<string, string[]>
  approval_gated: string[]
  mcp_note: string
}

type McpTool = {
  name: string
  description?: string
  inputSchema?: Record<string, unknown>
}

type McpServer = {
  id: string
  name: string
  transport: string
  command: string
  args: string[]
  url: string
  enabled: boolean
  tools: McpTool[]
  last_status: string
  last_error: string
  created_at: string
  updated_at: string
}

type McpData = {
  status: {
    transports: Record<string, { supported: boolean; security?: string; note?: string }>
    approval_required: boolean
    tool_calls: { supported: boolean; note: string }
    agent_direct_access: boolean
    notes: string[]
  }
  servers: McpServer[]
}

type RoleItem = { id: string; name: string }

type PendingAction = {
  approval: ApprovalRecord
  action: 'connect' | 'call'
  toolName?: string
  args?: Record<string, unknown>
}

export default function ToolsPage() {
  const { projects } = useProjects()
  const [toolsData, setToolsData] = useState<ToolsData | null>(null)
  const [mcp, setMcp] = useState<McpData | null>(null)
  const [roles, setRoles] = useState<RoleItem[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  const [subjectType, setSubjectType] = useState<'agent_role' | 'project'>('agent_role')
  const [subjectId, setSubjectId] = useState('')
  const [toolName, setToolName] = useState('')
  const [permission, setPermission] = useState<'allow' | 'deny'>('allow')
  const [permBusy, setPermBusy] = useState(false)

  const [serverName, setServerName] = useState('')
  const [serverTransport, setServerTransport] = useState<'stdio' | 'http'>('stdio')
  const [serverCommand, setServerCommand] = useState('')
  const [serverArgs, setServerArgs] = useState('[]')
  const [serverUrl, setServerUrl] = useState('')
  const [serverEnabled, setServerEnabled] = useState(false)
  const [serverBusy, setServerBusy] = useState(false)

  async function loadAll() {
    setLoading(true)
    try {
      const [toolsResult, mcpResult, rolesResult] = await Promise.allSettled([
        api.get<ToolsData>('/tools'),
        api.get<McpData>('/mcp'),
        api.get<RoleItem[]>('/agents/roles'),
      ])
      if (toolsResult.status === 'rejected') throw toolsResult.reason
      if (mcpResult.status === 'rejected') throw mcpResult.reason
      setToolsData(toolsResult.value)
      setMcp(mcpResult.value)
      const availableRoles = rolesResult.status === 'fulfilled' && Array.isArray(rolesResult.value)
        ? rolesResult.value
        : []
      setRoles(availableRoles)
      setToolName(current => current || toolsResult.value.tools.find(tool => tool.implemented)?.id || '')
      if (availableRoles.length > 0) setSubjectId(current => current || availableRoles[0].id)
      setError('')
    } catch (reason) {
      setError(errorText(reason, 'Could not load tools and MCP configuration.'))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void loadAll()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    if (subjectType === 'agent_role') {
      if (!roles.some(role => role.id === subjectId)) setSubjectId(roles[0]?.id ?? '')
    } else if (!projects.some(project => project.id === subjectId)) {
      setSubjectId(projects[0]?.id ?? '')
    }
  }, [subjectType, roles, projects, subjectId])

  async function addPermission(event: FormEvent) {
    event.preventDefault()
    if (!subjectId || !toolName) return
    const selectedTool = toolsData?.tools.find(tool => tool.id === toolName)
    if (selectedTool && !selectedTool.implemented) {
      setError('This tool is not implemented. Permission overrides are unavailable until the tool is implemented.')
      return
    }
    setPermBusy(true)
    setError('')
    setNotice('')
    try {
      await api.post('/tools/permissions', {
        subject_type: subjectType,
        subject_id: subjectId,
        tool_name: toolName,
        permission,
        scope: {},
      })
      setNotice(`Saved ${permission} override for ${subjectType} ${subjectId} on ${toolName}.`)
      const toolsResult = await api.get<ToolsData>('/tools')
      setToolsData(toolsResult)
    } catch (reason) {
      setError(errorText(reason, 'Could not save tool permission.'))
    } finally {
      setPermBusy(false)
    }
  }

  async function revokePermission(id: string) {
    setError('')
    setNotice('')
    try {
      await api.delete(`/tools/permissions/${encodeURIComponent(id)}`)
      setNotice('Permission override revoked. Role defaults apply again.')
      const toolsResult = await api.get<ToolsData>('/tools')
      setToolsData(toolsResult)
    } catch (reason) {
      setError(errorText(reason, 'Could not revoke tool permission.'))
    }
  }

  async function createServer(event: FormEvent) {
    event.preventDefault()
    if (!serverName.trim()) return
    if (serverTransport === 'stdio' && !serverCommand.trim()) return
    if (serverTransport === 'http' && !serverUrl.trim()) return
    let parsedArgs: string[] = []
    if (serverTransport === 'stdio') {
      try {
        const parsed: unknown = JSON.parse(serverArgs.trim() || '[]')
        if (!Array.isArray(parsed) || parsed.some(item => typeof item !== 'string')) {
          throw new Error('Arguments must be a JSON array of strings, for example ["-y", "server-name"].')
        }
        parsedArgs = parsed as string[]
      } catch (reason) {
        setError(reason instanceof Error && reason.message.includes('JSON') ? reason.message : errorText(reason, 'Invalid argument list.'))
        return
      }
    }
    setServerBusy(true)
    setError('')
    setNotice('')
    try {
      await api.post('/mcp/servers', {
        name: serverName.trim(),
        transport: serverTransport,
        command: serverTransport === 'stdio' ? serverCommand.trim() : '',
        args: parsedArgs,
        url: serverTransport === 'http' ? serverUrl.trim() : '',
        enabled: serverEnabled,
      })
      setServerName('')
      setServerCommand('')
      setServerArgs('[]')
      setServerUrl('')
      setServerEnabled(false)
      setNotice('MCP server saved. Enable it and connect with explicit approval to discover tools.')
      const mcpResult = await api.get<McpData>('/mcp')
      setMcp(mcpResult)
    } catch (reason) {
      setError(errorText(reason, 'Could not create MCP server.'))
    } finally {
      setServerBusy(false)
    }
  }

  async function refreshMcp() {
    try {
      const mcpResult = await api.get<McpData>('/mcp')
      setMcp(mcpResult)
    } catch (reason) {
      setError(errorText(reason, 'Could not refresh MCP servers.'))
    }
  }

  const subjectOptions = subjectType === 'agent_role' ? roles.map(role => ({ id: role.id, label: role.name })) : projects.map(project => ({ id: project.id, label: project.name }))

  return (
    <section className="page-shell">
      <PageHeader
        icon={<Command size={21} />}
        title="Tools & MCP Servers"
        description="Review the tool manifest and permission overrides, and manage local stdio MCP servers. Agents can only propose changes; every MCP connection and tool call requires a fresh explicit approval."
        actions={
          <button className="ghost-button" onClick={() => void loadAll()} disabled={loading}>
            <RefreshCw size={14} /> Refresh
          </button>
        }
      />
      {error && <ErrorNotice message={error} onRetry={() => void loadAll()} />}
      {notice && (
        <div className="notice notice-ok" role="status">
          <CheckCircle2 size={15} /> <span>{notice}</span>
        </div>
      )}

      {loading && !toolsData ? (
        <LoadingBlock label="Loading tools and MCP…" />
      ) : (
        <>
          <Section
            title="Tool manifest"
            description="Read-only tools are allowed by default for agent roles. Builders may additionally propose file changes. Unimplemented tools cannot be granted."
          >
            <div className="card-grid">
              {(toolsData?.tools ?? []).map(tool => (
                <article className="mini-card" key={tool.id}>
                  <div className="mini-card-head">
                    <strong className="mono">{tool.id}</strong>
                    <StateBadge state={tool.implemented ? 'IMPLEMENTED' : 'NOT IMPLEMENTED'} />
                  </div>
                  <p className="mini-card-title">{tool.name}</p>
                  <p>{tool.description}</p>
                  <div className="chip-wrap compact">
                    <span className="chip">risk: {tool.risk}</span>
                    {tool.requires_approval && <span className="chip">approval required</span>}
                    <span className="chip">{tool.category}</span>
                  </div>
                  <p className="field-hint">
                    Default roles: <span className="mono">{(toolsData?.default_roles[tool.id] ?? []).join(', ') || 'none'}</span>
                  </p>
                </article>
              ))}
            </div>
            <div className="notice notice-info">
              <Wrench size={15} />
              <span>{toolsData?.mcp_note}</span>
            </div>
          </Section>

          <Section
            title="Permission overrides"
            description="Per-role and per-project allow/deny overrides applied by the permission broker. Deny overrides take precedence over allow overrides."
          >
            <form className="form-grid four-col" onSubmit={addPermission}>
              <label className="form-field">
                <span>Subject type</span>
                <select className="select" value={subjectType} onChange={event => setSubjectType(event.target.value as 'agent_role' | 'project')}>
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
                <span>Tool</span>
                <select className="select" value={toolName} onChange={event => setToolName(event.target.value)}>
                  {(toolsData?.tools ?? []).map(tool => (
                    <option key={tool.id} value={tool.id} disabled={!tool.implemented}>
                      {tool.id} {tool.implemented ? '' : '(not implemented — unavailable)'}
                    </option>
                  ))}
                </select>
              </label>
              <label className="form-field">
                <span>Permission</span>
                <select className="select" value={permission} onChange={event => setPermission(event.target.value as 'allow' | 'deny')}>
                  <option value="allow">Allow</option>
                  <option value="deny">Deny</option>
                </select>
              </label>
              <div className="form-actions span-4">
                <button
                  className="primary-button"
                  type="submit"
                  disabled={permBusy || !subjectId || !toolName || Boolean(toolsData?.tools.find(tool => tool.id === toolName && !tool.implemented))}
                >
                  {permBusy ? <Loader2 size={14} className="spin" /> : <Plus size={14} />} Save override
                </button>
              </div>
            </form>

            {(toolsData?.permissions ?? []).filter(item => item.active).length === 0 ? (
              <p className="field-hint">No active overrides. Default role permissions apply.</p>
            ) : (
              <div className="list-stack">
                {(toolsData?.permissions ?? []).map(item => (
                  <article className={`list-row ${item.active ? '' : 'is-muted'}`} key={item.id}>
                    <div className="list-row-main">
                      <div className="list-row-title">
                        <strong className="mono">{item.tool_name}</strong>
                        <span className={`badge badge-${item.permission === 'allow' ? 'verified' : 'blocked'}`}>{item.permission.toUpperCase()}</span>
                        <span className="badge badge-neutral">{item.subject_type}</span>
                        <span className="badge badge-neutral">{item.subject_id}</span>
                        {!item.active && <span className="badge badge-neutral">REVOKED</span>}
                      </div>
                      <p className="list-row-sub">
                        Created {formatDate(item.created_at)} · scope <span className="mono">{JSON.stringify(item.scope)}</span>
                      </p>
                    </div>
                    {item.active && (
                      <button className="ghost-button small-button" onClick={() => void revokePermission(item.id)}>
                        <Trash2 size={13} /> Revoke
                      </button>
                    )}
                  </article>
                ))}
              </div>
            )}
          </Section>

          <Section
            title="MCP servers"
            description="stdio servers spawn the configured command on this device; HTTP servers receive JSON-RPC POSTs at the configured URL. Both require approval for discovery and for every tool call. Treat MCP servers as trusted software."
          >
            <div className="notice notice-warn">
              <AlertTriangle size={15} />
              <span>
                Approval model: connecting runs <span className="mono">mcp_connect</span>; each tool call runs <span className="mono">mcp_tool_call</span>{' '}
                with an exact payload match. Agents never call MCP tools automatically. {mcp?.status.notes.join(' ')}
              </span>
            </div>
            <div className="chip-wrap">
              <span className="chip">stdio: {mcp?.status.transports.stdio.supported ? 'supported' : 'unavailable'}</span>
              <span className="chip">http: {mcp?.status.transports.http.supported ? 'supported' : 'unavailable'}</span>
              <span className="chip">agent direct access: {mcp?.status.agent_direct_access ? 'yes' : 'no'}</span>
            </div>

            <form className="form-grid two-col mcp-create-form" onSubmit={createServer}>
              <label className="form-field">
                <span>Server name</span>
                <input className="input" value={serverName} onChange={event => setServerName(event.target.value)} placeholder="Local filesystem tools" maxLength={80} />
              </label>
              <label className="form-field">
                <span>Transport</span>
                <select
                  className="select"
                  value={serverTransport}
                  onChange={event => setServerTransport(event.target.value === 'http' ? 'http' : 'stdio')}
                >
                  <option value="stdio">stdio (local command)</option>
                  <option value="http">http (remote endpoint)</option>
                </select>
              </label>
              {serverTransport === 'stdio' ? (
                <>
                  <label className="form-field">
                    <span>Command</span>
                    <input className="input mono" value={serverCommand} onChange={event => setServerCommand(event.target.value)} placeholder="npx or /path/to/server" maxLength={400} />
                  </label>
                  <label className="form-field">
                    <span>Arguments (JSON array of strings)</span>
                    <input className="input mono" value={serverArgs} onChange={event => setServerArgs(event.target.value)} placeholder='["-y", "@modelcontextprotocol/server-filesystem", "/path"]' />
                  </label>
                </>
              ) : (
                <label className="form-field span-2">
                  <span>Server URL</span>
                  <input
                    className="input mono"
                    value={serverUrl}
                    onChange={event => setServerUrl(event.target.value)}
                    placeholder="https://example.com/mcp"
                    maxLength={500}
                  />
                  <p className="field-hint">HTTPS is required for non-local hosts. Link-local and cloud-metadata addresses are blocked.</p>
                </label>
              )}
              <div className="form-field">
                <Checkbox checked={serverEnabled} onChange={setServerEnabled} label="Enabled (required before connecting)" />
                <p className="field-hint">
                  {serverTransport === 'stdio'
                    ? 'The command is only executed when enabled and an approved connect or tool call runs.'
                    : 'HTTP requests are only sent when enabled and an approved connect or tool call runs.'}
                </p>
              </div>
              <div className="form-actions span-2">
                <button
                  className="primary-button"
                  type="submit"
                  disabled={
                    serverBusy ||
                    !serverName.trim() ||
                    (serverTransport === 'stdio' ? !serverCommand.trim() : !serverUrl.trim())
                  }
                >
                  {serverBusy ? <Loader2 size={14} className="spin" /> : <Plus size={14} />} Add MCP server
                </button>
              </div>
            </form>

            {(mcp?.servers ?? []).length === 0 ? (
              <p className="field-hint">No MCP servers configured.</p>
            ) : (
              <div className="server-stack">
                {(mcp?.servers ?? []).map(server => (
                  <ServerCard key={server.id} server={server} onChanged={() => void refreshMcp()} />
                ))}
              </div>
            )}
          </Section>
        </>
      )}
    </section>
  )
}

function ServerCard({ server, onChanged }: { server: McpServer; onChanged: () => void }) {
  const [expanded, setExpanded] = useState(true)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [pending, setPending] = useState<PendingAction | null>(null)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [toolName, setToolName] = useState(server.tools[0]?.name ?? '')
  const [argsText, setArgsText] = useState('{}')
  const [callResult, setCallResult] = useState<unknown>(null)

  useEffect(() => {
    if (server.tools.length > 0 && !server.tools.some(tool => tool.name === toolName)) {
      setToolName(server.tools[0].name)
    }
  }, [server.tools, toolName])

  const isHttp = server.transport === 'http'

  async function toggleEnabled() {
    setBusy('toggle')
    setError('')
    try {
      await api.patch(`/mcp/servers/${encodeURIComponent(server.id)}`, { enabled: !server.enabled })
      setNotice(!server.enabled ? 'Server enabled. Connect with approval to discover tools.' : 'Server disabled.')
      onChanged()
    } catch (reason) {
      setError(errorText(reason, 'Could not update the server.'))
    } finally {
      setBusy('')
    }
  }

  async function removeServer() {
    setBusy('delete')
    setError('')
    try {
      await api.delete(`/mcp/servers/${encodeURIComponent(server.id)}`)
      setConfirmDelete(false)
      onChanged()
    } catch (reason) {
      setError(errorText(reason, 'Could not delete the server.'))
    } finally {
      setBusy('')
    }
  }

  const connectPayload =
    server.transport === 'http'
      ? { server_id: server.id, transport: 'http', url: server.url }
      : { server_id: server.id, transport: 'stdio', command: server.command, args: server.args }

  async function requestConnectApproval() {
    setBusy('request-connect')
    setError('')
    setNotice('')
    try {
      const approval = await createApproval(
        'mcp_connect',
        server.id,
        connectPayload,
        server.transport === 'http'
          ? `Connect MCP server "${server.name}" and send JSON-RPC requests to ${server.url} to discover tools.`
          : `Connect MCP server "${server.name}" and run its configured command to discover tools.`,
      )
      setPending({ approval, action: 'connect' })
      setNotice(`Approval ${approval.id} created for kind mcp_connect.`)
    } catch (reason) {
      setError(errorText(reason, 'Could not create the connect approval.'))
    } finally {
      setBusy('')
    }
  }

  async function executeConnect(approvalId: string, approveFirst: boolean) {
    setBusy('connect')
    setError('')
    try {
      if (approveFirst) await decideApproval(approvalId, true, 'Approved on Tools & MCP page to connect MCP server.')
      const result = await api.post<McpServer & { server_info?: Record<string, unknown> }>(
        `/mcp/servers/${encodeURIComponent(server.id)}/connect`,
        { approval_id: approvalId },
      )
      setPending(null)
      setNotice(
        `Connected to ${String(result.server_info?.name ?? server.name)} · discovered ${result.tools.length} tool(s). Approval consumed.`,
      )
      onChanged()
    } catch (reason) {
      setError(errorText(reason, 'MCP connection failed.'))
      onChanged()
    } finally {
      setBusy('')
    }
  }

  function parseArgs(): Record<string, unknown> | null {
    try {
      const parsed: unknown = JSON.parse(argsText.trim() || '{}')
      if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
        setError('Tool arguments must be a JSON object, for example {"path": "."}.')
        return null
      }
      return parsed as Record<string, unknown>
    } catch {
      setError('Tool arguments are not valid JSON.')
      return null
    }
  }

  async function requestCallApproval(event: FormEvent) {
    event.preventDefault()
    if (!toolName) return
    const args = parseArgs()
    if (!args) return
    setBusy('request-call')
    setError('')
    setNotice('')
    try {
      const approval = await createApproval(
        'mcp_tool_call',
        server.id,
        {
          server_id: server.id,
          transport: server.transport,
          ...(server.transport === 'http'
            ? { url: server.url }
            : { command: server.command, args: server.args }),
          tool_name: toolName,
          arguments: args,
        },
        `Invoke MCP tool "${toolName}" on server "${server.name}".`,
      )
      setPending({ approval, action: 'call', toolName, args })
      setNotice(`Approval ${approval.id} created for kind mcp_tool_call.`)
    } catch (reason) {
      setError(errorText(reason, 'Could not create the tool-call approval.'))
    } finally {
      setBusy('')
    }
  }

  async function executeCall(action: PendingAction, approveFirst: boolean) {
    setBusy('call')
    setError('')
    setCallResult(null)
    try {
      if (approveFirst) await decideApproval(action.approval.id, true, 'Approved on Tools & MCP page for a single MCP tool call.')
      const result = await api.post<unknown>(`/mcp/servers/${encodeURIComponent(server.id)}/tools/call`, {
        approval_id: action.approval.id,
        tool_name: action.toolName,
        arguments: action.args ?? {},
      })
      setCallResult(result)
      setPending(null)
      setNotice(`Tool "${action.toolName}" executed. Approval consumed.`)
    } catch (reason) {
      setError(errorText(reason, 'MCP tool call failed.'))
    } finally {
      setBusy('')
    }
  }

  return (
    <article className="panel server-card">
      <div className="server-head">
        <div>
          <div className="list-row-title">
            <Server size={15} />
            <strong>{server.name}</strong>
            <span className={`badge badge-${server.enabled ? 'verified' : 'neutral'}`}>{server.enabled ? 'ENABLED' : 'DISABLED'}</span>
            <span className="badge badge-neutral">{server.transport.toUpperCase()}</span>
            {server.last_status && <span className={`badge badge-${server.last_status === 'connected' ? 'verified' : server.last_status === 'error' ? 'blocked' : 'neutral'}`}>{server.last_status.toUpperCase()}</span>}
            <span className="mono field-hint">{shortId(server.id)}</span>
          </div>
          <p className="provider-endpoint mono">
            {isHttp ? server.url || '(no URL)' : `${server.command} ${server.args.join(' ')}`}
          </p>
        </div>
        <div className="row-actions">
          <button className="ghost-button small-button" onClick={() => void toggleEnabled()} disabled={Boolean(busy)}>
            {busy === 'toggle' ? <Loader2 size={12} className="spin" /> : null}
            {server.enabled ? 'Disable' : 'Enable'}
          </button>
          <button className="ghost-button small-button" onClick={() => setExpanded(value => !value)}>
            {expanded ? <ChevronUp size={13} /> : <ChevronDown size={13} />} {expanded ? 'Collapse' : 'Expand'}
          </button>
        </div>
      </div>
      {server.last_error && (
        <div className="notice notice-error" role="alert">
          <span>{server.last_error}</span>
        </div>
      )}
      {error && (
        <div className="notice notice-error" role="alert">
          <span>{error}</span>
        </div>
      )}
      {notice && (
        <div className="notice notice-info" role="status">
          <span>{notice}</span>
        </div>
      )}

      {expanded && (
        <div className="server-body">
          {!server.enabled && <p className="field-hint">Enable this server before requesting a connection.</p>}
          <div className="form-actions">
            <button className="secondary-button" onClick={() => void requestConnectApproval()} disabled={Boolean(busy) || !server.enabled || server.tools.length > 0}>
              {busy === 'request-connect' ? <Loader2 size={14} className="spin" /> : <ShieldCheck size={14} />} Request connect approval
            </button>
            {server.tools.length > 0 && (
              <span className="field-hint">
                Tools already discovered. Reconnect is only needed after changing the {server.transport === 'http' ? 'URL' : 'command'}.
              </span>
            )}
                {confirmDelete ? (
                  <>
                    <span className="field-hint">Delete this MCP server configuration?</span>
                    <button className="primary-button" onClick={() => void removeServer()} disabled={Boolean(busy)}>
                      {busy === 'delete' ? 'Deleting…' : 'Confirm delete'}
                    </button>
                    <button className="ghost-button" onClick={() => setConfirmDelete(false)}>
                      Cancel
                    </button>
                  </>
                ) : (
                  <button className="ghost-button" onClick={() => setConfirmDelete(true)} disabled={Boolean(busy)}>
                    <Trash2 size={14} /> Delete server
                  </button>
                )}
              </div>

              {pending?.action === 'connect' && (
                <div className="approval-inline">
                  <div>
                    <strong>Pending approval {pending.approval.id} · mcp_connect</strong>
                    <p>
                      Payload: <span className="mono">{JSON.stringify(pending.approval.payload)}</span>
                    </p>
                    <p className="field-hint">
                      Approving allows the runtime to {server.transport === 'http' ? `contact ${server.url} once` : 'run this command once'} to discover
                      tools. You can also approve it in Security Center and return here with “I approved it in Security Center”.
                    </p>
                  </div>
                  <div className="row-actions">
                    <button className="primary-button small-button" onClick={() => void executeConnect(pending.approval.id, true)} disabled={Boolean(busy)}>
                      {busy === 'connect' ? <Loader2 size={13} className="spin" /> : <Play size={13} />} Approve &amp; connect
                    </button>
                    <button className="ghost-button small-button" onClick={() => void executeConnect(pending.approval.id, false)} disabled={Boolean(busy)}>
                      I approved it in Security Center
                    </button>
                  </div>
                </div>
              )}

              <div className="mcp-tools">
                <h3>Discovered tools ({server.tools.length})</h3>
                {server.tools.length === 0 ? (
                  <p className="field-hint">No tools discovered yet. Enable the server and connect with approval.</p>
                ) : (
                  <>
                    <div className="card-grid">
                      {server.tools.map(tool => (
                        <div className="mini-card" key={tool.name}>
                          <strong className="mono">{tool.name}</strong>
                          <p>{tool.description || 'No description provided.'}</p>
                        </div>
                      ))}
                    </div>
                    <form className="form-grid two-col" onSubmit={requestCallApproval}>
                      <label className="form-field">
                        <span>Tool</span>
                        <select className="select" value={toolName} onChange={event => setToolName(event.target.value)}>
                          {server.tools.map(tool => (
                            <option key={tool.name} value={tool.name}>
                              {tool.name}
                            </option>
                          ))}
                        </select>
                      </label>
                      <label className="form-field">
                        <span>Arguments (JSON object)</span>
                        <textarea className="textarea mono" rows={3} value={argsText} onChange={event => setArgsText(event.target.value)} spellCheck={false} />
                      </label>
                      <div className="form-actions span-2">
                        <button className="secondary-button" type="submit" disabled={Boolean(busy) || !server.enabled || !toolName}>
                          {busy === 'request-call' ? <Loader2 size={14} className="spin" /> : <ShieldCheck size={14} />} Request tool-call approval
                        </button>
                      </div>
                    </form>
                  </>
                )}
              </div>

              {pending?.action === 'call' && (
                <div className="approval-inline">
                  <div>
                    <strong>Pending approval {pending.approval.id} · mcp_tool_call</strong>
                    <p>
                      Tool <span className="mono">{pending.toolName}</span> · payload{' '}
                      <span className="mono">{JSON.stringify(pending.approval.payload)}</span>
                    </p>
                    <p className="field-hint">Approving invokes this tool once in a short-lived session. The approval is consumed immediately.</p>
                  </div>
                  <div className="row-actions">
                    <button className="primary-button small-button" onClick={() => void executeCall(pending, true)} disabled={Boolean(busy)}>
                      {busy === 'call' ? <Loader2 size={13} className="spin" /> : <Play size={13} />} Approve &amp; run tool
                    </button>
                    <button className="ghost-button small-button" onClick={() => void executeCall(pending, false)} disabled={Boolean(busy)}>
                      I approved it in Security Center
                    </button>
                  </div>
                </div>
              )}
              {callResult !== null && (
                <div className="result-block">
                  <h3>Tool result</h3>
                  <JsonView value={callResult} maxHeight={320} />
                </div>
              )}
        </div>
      )}
    </article>
  )
}
