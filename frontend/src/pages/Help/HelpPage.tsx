import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  AlertTriangle,
  Archive,
  BookOpen,
  Bot,
  Brain,
  CheckCircle2,
  CircleHelp,
  Code2,
  Database,
  ExternalLink,
  FileDiff,
  FolderKanban,
  KeyRound,
  MessageSquare,
  Plug,
  RefreshCw,
  Rocket,
  ShieldCheck,
  SlidersHorizontal,
  Terminal,
  Workflow,
  Wrench,
  Zap,
} from 'lucide-react'
import { api, errorText } from '../../services/api'
import { ErrorNotice, LoadingBlock, PageHeader, Section, StateBadge } from '../../components/ui'
import { formatDate } from '../../lib/format'

type CapabilityItem = { id: string; name: string; state: string; group: string; detail: string }

type Capabilities = {
  api_version: string
  version: string
  implemented: string[]
  blocked: string[]
  not_implemented: string[]
  capabilities: CapabilityItem[]
  legacy_lists_note: string
}

type Health = { status: string; service: string; version: string; timestamp: string }

type RuntimeStatus = {
  status: string
  mode: string
  host: string
  port: number
  version: string
  uptime_seconds: number | null
  recovered?: { runs: number; workflow_runs: number }
}

const APPROVAL_GUIDE: { kind: string; label: string; description: string }[] = [
  { kind: 'proposal_apply', label: 'Apply a code proposal', description: 'Subject: proposal id. Payload: {} (empty). Applying a proposal whose base files changed is refused; nothing is overwritten.' },
  { kind: 'file_delete', label: 'Delete a workspace file', description: 'Subject: project id. Payload: { path, expected_sha256 }. The file must still match the approved hash.' },
  { kind: 'file_rename', label: 'Rename a workspace file', description: 'Subject: project id. Payload: { from_path, to_path, expected_sha256 }.' },
  { kind: 'terminal_command', label: 'Run a terminal command', description: 'Subject: project id. Payload: { project_id, command, timeout_seconds }. Requires a working bubblewrap sandbox on the host.' },
  { kind: 'backup_restore', label: 'Restore a local backup', description: 'Subject: backup id. Payload: { backup_id, scope } plus project_id when scope is project. A safety backup is created first.' },
  { kind: 'backup_delete', label: 'Delete a backup archive', description: 'Subject: backup id. Payload: { backup_id, filename }.' },
  { kind: 'workflow_gate', label: 'Pass a workflow approval gate', description: 'Subject: workflow run id. Payload identifies the gate step; a paused run resumes only after the approval is consumed.' },
  { kind: 'mcp_connect', label: 'Start an MCP stdio server', description: 'Subject: server id. Payload: { server_id, transport, command, args }. The command starts briefly to discover tools and is then stopped.' },
  { kind: 'mcp_tool_call', label: 'Invoke an MCP tool', description: 'Subject: server id. Payload: { server_id, tool_name, arguments }. Approval is consumed by one tool call.' },
  { kind: 'credential_delete', label: 'Delete a stored credential', description: 'Subject: github. Payload: { integration: "github" }. Deletes the stored GitHub token from the encrypted vault.' },
]

const QUICK_START: { icon: typeof FolderKanban; title: string; body: string; to: string; cta: string }[] = [
  {
    icon: FolderKanban,
    title: '1 · Create a project',
    body: 'Projects are local folders under the runtime workspace root. Every file, chat, memory entry, proposal, and run is scoped to a project.',
    to: '/projects',
    cta: 'Open Projects',
  },
  {
    icon: Zap,
    title: '2 · Connect a model',
    body: 'Add a local Ollama server or a hosted OpenAI-compatible, Anthropic, or Gemini key. Keys are encrypted at rest and never returned by the API. Paid providers need explicit opt-in.',
    to: '/models',
    cta: 'AI APIs & Models',
  },
  {
    icon: SlidersHorizontal,
    title: '3 · Check the router',
    body: 'The router is deterministic: it scores providers by task type, capability, local/free preference, allow/deny lists, budgets, and paid opt-in. Test routing before relying on it.',
    to: '/router',
    cta: 'Model Router',
  },
  {
    icon: MessageSquare,
    title: '4 · Chat or launch a run',
    body: 'Use a normal chat for questions and small edits, or start an autonomous run with a project goal. Runs plan specialist tasks, execute dependency-aware waves in parallel (with bounded retries on transient provider errors) via the router, and record evidence.',
    to: '/',
    cta: 'New Chat',
  },
  {
    icon: FileDiff,
    title: '5 · Review proposals',
    body: 'Agents never write files directly. Their changes appear as proposals in Code Workspace with unified diffs and base-hash conflict checks. Apply only after explicit approval.',
    to: '/workspace',
    cta: 'Code Workspace',
  },
  {
    icon: ShieldCheck,
    title: '6 · Stay in control',
    body: 'Approve or deny pending actions, inspect the redacted audit log, run diagnostics, and use the global emergency stop from Security Center. Create backups in Settings.',
    to: '/security',
    cta: 'Security Center',
  },
]

const LIMITATIONS: { title: string; body: string }[] = [
  {
    title: 'Hosted providers, MCP servers, and GitHub are unverified live',
    body: 'Provider adapters, MCP stdio and MCP HTTP transports, and GitHub reads plus approval-gated writes are implemented and exercised in automated tests with mocked HTTP transports and mock MCP servers. The developer has not exercised live third-party accounts, and live behavior can change with external APIs.',
  },
  {
    title: 'Terminal execution needs bubblewrap on the host',
    body: 'Commands run only inside a bubblewrap sandbox with no network, read-only runtime prefixes, and write access limited to the project workspace. On hosts without a working bwrap probe (including many Android/Termux devices), terminal execution is BLOCKED and NEXUS never falls back to a host shell.',
  },
  {
    title: 'Agents use bounded read tools and reviewable proposals',
    body: 'The autonomous agent loop can call a small allowlisted set of permission-checked, read-only tools (workspace listing/reading/search, project-memory search, Git status/branches/diffs). Tool calls are bounded, owner-scoped, secret-redacted, and stopped by the global Emergency Stop. Agents do not directly write files or run terminal/MCP commands: builder changes are returned as proposals, and privileged actions require their own approval.',
  },
  {
    title: 'Approval kinds have different enforcement boundaries',
    body: 'Do not assume every registered approval kind is enforced by every workflow. Paid-provider usage is controlled by the explicit paid opt-in and budget gates; it is not a per-call approval. Run creation and execution are separate from approval-gated file proposals, terminal commands, MCP actions, and Git writes. Check the exact endpoint requirements before approving or automating an action.',
  },
  {
    title: 'Not implemented by design',
    body: 'No TLS tunnels or relays, no full database/disk encryption, no automatic (unapproved) git commit/push/PR, no automatic deployment to hosting providers, no host-shell terminal fallback (approval-gated sandboxed commands and interactive SSE sessions are implemented, but the sandbox is BLOCKED ON THIS HOST), no full JavaScript/dev-server browser preview sandbox (a static sandboxed HTML/SVG preview is implemented), no desktop installer, and no untrusted extension runtime (a local plugin marketplace ships: catalog manifests only, approval-gated install, MCP registrations stay disabled until mcp_connect approval, permissions granted per subject — plugins never run arbitrary NEXUS code). Remote access exists but is opt-in and token-guarded (Settings → Remote access).',
  },
  {
    title: 'Costs are estimates and budgets are hard gates',
    body: 'Token counts come from provider responses; when providers omit usage, NEXUS marks the count as estimated. Cost is derived from discovered model pricing and is not a billed amount. Budgets block new routed calls before they exceed global, project, or task limits.',
  },
  {
    title: 'Crash recovery is honest, not magical',
    body: 'If the runtime stops mid-run, runs, workflow runs, or terminal records left in an active state are not silently resumed. Cancelled work stays cancelled. Use the audit log and task history to see exactly what happened.',
  },
  {
    title: 'Single-device data, local-only binding',
    body: 'The runtime binds to loopback by default (remote access requires an explicit token-guarded opt-in) and the database lives in the local data directory (~/.nexus-ide by default). Only the credential vault is encrypted at rest with AES-256-GCM; other data relies on your device storage encryption.',
  },
]

const TROUBLESHOOTING: { question: string; answer: string }[] = [
  {
    question: 'The UI shows “Cannot reach the local runtime at …”.',
    answer:
      'Start the runtime from the runtime directory: install dependencies once (python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"), then run .venv/bin/nexus-runtime start. Verify with .venv/bin/nexus-runtime status or curl http://127.0.0.1:8765/api/v1/health. When the runtime serves the built frontend (single-port hosting) the page calls its own origin; under the Vite dev server it calls port 8765 on the same host. Set VITE_NEXUS_RUNTIME_ORIGIN at build time to point a separately hosted frontend elsewhere. Binding the runtime outside loopback additionally requires NEXUS_REMOTE_ACCESS=1 and NEXUS_ACCESS_TOKEN.',
  },
  {
    question: 'Why is the Terminal page blocked even though the page loaded?',
    answer:
      'The runtime probes bubblewrap (bwrap) with user namespaces and filesystem isolation before enabling commands. If the probe fails, the Terminal page shows the exact host reason and refuses to run commands. There is intentionally no host-shell fallback.',
  },
  {
    question: 'A proposal refuses to apply or becomes conflicted.',
    answer:
      'Proposals record the SHA-256 of each file when prepared. If the file changed since then (manual edit, another applied proposal), applying writes nothing and marks the proposal conflicted. Regenerate the change with a new agent task or apply against the updated base.',
  },
  {
    question: 'A backup restore failed midway — am I safe?',
    answer:
      'Before replacing anything, restore creates a pre_restore safety backup and consumes the approval first. If workspace staging or database replacement fails, the error is reported and the safety backup id is shown where available. You can preview a restore before approving to see exactly what would change.',
  },
  {
    question: 'I forgot the passphrase for an encrypted backup.',
    answer:
      'NEXUS never stores backup passphrases, so an encrypted archive cannot be verified or restored without the same passphrase. Create a new backup with a passphrase you can keep safe, or choose an unencrypted backup if the data is not sensitive.',
  },
  {
    question: 'Where are my projects, keys, and backups stored?',
    answer:
      'By default under ~/.nexus-ide: nexus.sqlite3 (database), vault.key (AES vault key, owner-only permissions), workspaces/<project-id>/ (project files), backups/ (archives). Override with NEXUS_DATA_DIR and NEXUS_WORKSPACE_ROOT. Security Center → Diagnostics shows the exact paths on this device.',
  },
]

export default function HelpPage() {
  const [capabilities, setCapabilities] = useState<Capabilities | null>(null)
  const [health, setHealth] = useState<Health | null>(null)
  const [runtime, setRuntime] = useState<RuntimeStatus | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const [caps, healthData, runtimeData] = await Promise.all([
        api.get<Capabilities>('/capabilities'),
        api.get<Health>('/health'),
        api.get<RuntimeStatus>('/runtime/status'),
      ])
      setCapabilities(caps)
      setHealth(healthData)
      setRuntime(runtimeData)
    } catch (reason) {
      setError(errorText(reason, 'Could not reach the local runtime to load live capabilities.'))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const groups = Array.from(new Set((capabilities?.capabilities ?? []).map(item => item.group)))
  const blockedItems = (capabilities?.capabilities ?? []).filter(item => item.state.includes('BLOCKED'))
  const unverifiedItems = (capabilities?.capabilities ?? []).filter(item => item.state.includes('UNVERIFIED'))

  return (
    <section className="page-shell">
      <PageHeader
        icon={<CircleHelp size={21} />}
        kicker="DOCUMENTATION"
        title="Help & Documentation"
        description="How NEXUS IDE actually works: setup, approvals, the live capability matrix, honest limitations, and troubleshooting. No marketing claims."
        actions={
          <button className="ghost-button small-button" onClick={() => void load()} disabled={loading}>
            <RefreshCw size={13} /> Refresh live status
          </button>
        }
      />

      {error && <ErrorNotice message={error} onRetry={() => void load()} />}

      <Section title="Live runtime" description="Read directly from the local backend. Capability states below reflect the current host, including blockers.">
        {loading ? (
          <LoadingBlock label="Contacting local runtime…" />
        ) : capabilities && health && runtime ? (
          <div className="kv-grid">
            <div className="kv-row">
              <span>Health</span>
              <strong>
                <CheckCircle2 size={13} /> {health.status} · {health.service} v{health.version}
              </strong>
            </div>
            <div className="kv-row">
              <span>Runtime status</span>
              <strong>
                {runtime.status} · {runtime.mode} · {runtime.host}:{runtime.port}
              </strong>
            </div>
            <div className="kv-row">
              <span>API version</span>
              <strong>{capabilities.api_version}</strong>
            </div>
            <div className="kv-row">
              <span>Uptime</span>
              <strong>{runtime.uptime_seconds !== null ? `${Math.round(runtime.uptime_seconds)}s` : '—'}</strong>
            </div>
            {runtime.recovered && (
              <div className="kv-row">
                <span>Recovered after last restart</span>
                <strong>
                  {runtime.recovered.runs} run(s) · {runtime.recovered.workflow_runs} workflow run(s) failed honestly
                </strong>
              </div>
            )}
            <div className="kv-row">
              <span>Capability snapshot</span>
              <strong>
                {capabilities.capabilities.length} total · {capabilities.blocked.length} blocked on this host · {unverifiedItems.length} implemented but unverified ·{' '}
                {capabilities.not_implemented.length} not implemented
              </strong>
            </div>
            <p className="field-hint">Checked {formatDate(health.timestamp)} · runtime answers on loopback by default (127.0.0.1) unless remote access is explicitly enabled.</p>
          </div>
        ) : (
          <p className="field-hint">Start the local runtime to see live status and host-specific blockers.</p>
        )}
      </Section>

      <Section title="Quick start" description="The full local workflow, from an empty workspace to an approved change.">
        <div className="quick-grid">
          {QUICK_START.map(step => {
            const Icon = step.icon
            return (
              <article className="quick-card" key={step.title}>
                <span className="quick-card-icon">
                  <Icon size={17} />
                </span>
                <h3>{step.title}</h3>
                <p>{step.body}</p>
                <Link className="ghost-button small-button" to={step.to}>
                  {step.cta} <ExternalLink size={12} />
                </Link>
              </article>
            )
          })}
        </div>
      </Section>

      <Section
        title="How approvals work"
        description="Every privileged action follows the same three-step protocol: create a pending request, decide it, then consume it exactly once."
      >
        <ol className="plain-list numbered approval-steps">
          <li>
            <strong>Create</strong> — the page or API posts <span className="mono">POST /api/v1/approvals</span> with kind, subject_id, reason, and an exact payload
            describing the action.
          </li>
          <li>
            <strong>Decide</strong> — approve or deny from the page that requested it or from Security Center (<span className="mono">POST /approvals/{'{id}'}/decision</span>).
            Approving only authorizes the action; the requesting flow still executes it.
          </li>
          <li>
            <strong>Consume</strong> — the privileged endpoint checks that the approval is approved, unused, and that kind, subject, and canonical payload match
            exactly, then marks it consumed. A changed file hash, command, or scope requires a new approval.
          </li>
        </ol>
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Approval kind</th>
                <th>Authorizes</th>
                <th>Payload binding</th>
              </tr>
            </thead>
            <tbody>
              {APPROVAL_GUIDE.map(item => (
                <tr key={item.kind}>
                  <td>
                    <span className="badge badge-neutral mono">{item.kind}</span>
                    <div className="field-hint">{item.label}</div>
                  </td>
                  <td colSpan={2}>{item.description}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="field-hint">
          Pending approvals also appear in Security Center, where you can see the exact payload before approving. Denied or consumed approvals cannot be reused.
          Two defined kinds (run_execute, paid_usage) currently have no enforcing consumer; see Limitations below.
        </p>
      </Section>

      <Section
        title="Live capability matrix"
        description="Fetched from /api/v1/capabilities. States: IMPLEMENTED AND VERIFIED, IMPLEMENTED BUT UNVERIFIED, IMPLEMENTED, PARTIALLY IMPLEMENTED, BLOCKED ON THIS HOST, NOT IMPLEMENTED."
      >
        {loading ? (
          <LoadingBlock label="Loading capabilities…" />
        ) : !capabilities ? (
          <p className="field-hint">Capability data is unavailable while the runtime is offline.</p>
        ) : (
          <>
            {blockedItems.length > 0 && (
              <div className="notice notice-warn">
                <AlertTriangle size={15} />
                <span>
                  Blocked on this host: {blockedItems.map(item => item.name).join(', ')}. These stay visible so gaps are not hidden.
                </span>
              </div>
            )}
            {unverifiedItems.length > 0 && (
              <div className="notice notice-info">
                <span>
                  Implemented but unverified live: {unverifiedItems.map(item => item.name).join(', ')}. Mocked in automated tests; live accounts and networks are
                  untested.
                </span>
              </div>
            )}
            {groups.map(group => (
              <details className="details-block capability-group" key={group} open>
                <summary>
                  {group} ({capabilities.capabilities.filter(item => item.group === group).length})
                </summary>
                <div className="capability-list">
                  {capabilities.capabilities
                    .filter(item => item.group === group)
                    .map(item => (
                      <div className="capability-row" key={item.id}>
                        <div className="capability-head">
                          <strong>{item.name}</strong>
                          <StateBadge state={item.state} />
                        </div>
                        <p>{item.detail}</p>
                      </div>
                    ))}
                </div>
              </details>
            ))}
            <details className="details-block">
              <summary>Not implemented ({capabilities.not_implemented.length})</summary>
              <div className="chip-wrap compact capability-missing">
                {capabilities.not_implemented.map(item => (
                  <span className="chip" key={item}>
                    {item.replace(/_/g, ' ')}
                  </span>
                ))}
              </div>
              <p className="field-hint">{capabilities.legacy_lists_note}</p>
            </details>
          </>
        )}
      </Section>

      <Section title="Honest limitations" description="What does not work yet, what is untested live, and what is intentionally out of scope.">
        <div className="limitation-grid">
          {LIMITATIONS.map(item => (
            <article className="limitation-card" key={item.title}>
              <div className="limitation-head">
                <AlertTriangle size={14} />
                <strong>{item.title}</strong>
              </div>
              <p>{item.body}</p>
            </article>
          ))}
        </div>
      </Section>

      <Section title="Architecture at a glance" description="What runs where, and which component owns each guarantee.">
        <div className="architecture-grid">
          <div className="mini-card">
            <div className="mini-card-head">
              <strong>
                <Code2 size={14} /> Frontend
              </strong>
              <span className="chip">React + Vite + TypeScript</span>
            </div>
            <p className="mini-card-text">
              Monochrome responsive workspace with separate pages for chat, agents, workflows, code, terminal, models, router, tools, memory, tasks, usage,
              security, and settings. All state comes from the local runtime API at /api/v1; nothing is mocked in the UI.
            </p>
          </div>
          <div className="mini-card">
            <div className="mini-card-head">
              <strong>
                <Database size={14} /> Local runtime
              </strong>
              <span className="chip">FastAPI + SQLite + FTS5</span>
            </div>
            <p className="mini-card-text">
              Loopback-only FastAPI app with ordered SQL migrations, SQLite WAL data store, FTS5 search for memory and code chunks, and a CLI (nexus-runtime
              start/status/stop/doctor/init/update/uninstall). Data and workspaces live under ~/.nexus-ide by default.
            </p>
          </div>
          <div className="mini-card">
            <div className="mini-card-head">
              <strong>
                <SlidersHorizontal size={14} /> Model Router &amp; Providers
              </strong>
              <span className="chip">deterministic scoring</span>
            </div>
            <p className="mini-card-text">
              Providers are configured individually (enabled, key, base URL, default model, paid opt-in, priority). Routing filters by allow/deny rules,
              required capabilities, budgets, tested-provider policy, then scores local/free/paid preferences. Every call is recorded in usage with estimated
              cost flags.
            </p>
          </div>
          <div className="mini-card">
            <div className="mini-card-head">
              <strong>
                <Bot size={14} /> Agents &amp; Orchestrator
              </strong>
              <span className="chip">persisted evidence</span>
            </div>
            <p className="mini-card-text">
              Ten specialist roles run structured JSON contracts through the router. The orchestrator plans deterministic task waves, executes them
              dependency-aware, stores events and reports, saves run memory, and turns builder output into reviewable proposals.
            </p>
          </div>
          <div className="mini-card">
            <div className="mini-card-head">
              <strong>
                <Workflow size={14} /> Workflows
              </strong>
              <span className="chip">agent · condition · approval · command</span>
            </div>
            <p className="mini-card-text">
              Reusable multi-step workflows with persisted step state, approval gates that pause and resume, interval schedules, and command steps that use
              the same sandbox and approval policy as the Terminal page.
            </p>
          </div>
          <div className="mini-card">
            <div className="mini-card-head">
              <strong>
                <Archive size={14} /> Backups &amp; Security
              </strong>
              <span className="chip">AES-GCM · audit · stop switch</span>
            </div>
            <p className="mini-card-text">
              Consistent SQLite + workspace archives with checksum and integrity verification, optional passphrase encryption, automatic schedules with
              retention, approval-gated scoped restore with a pre-restore safety backup, secret-redacted audit log, and a persistent global emergency stop.
            </p>
          </div>
        </div>
        <div className="chip-wrap compact help-links">
          <Link className="chip" to="/projects">
            <FolderKanban size={12} /> Projects
          </Link>
          <Link className="chip" to="/workspace">
            <Code2 size={12} /> Code Workspace
          </Link>
          <Link className="chip" to="/tasks">
            <Bot size={12} /> Task History
          </Link>
          <Link className="chip" to="/workflows">
            <Workflow size={12} /> Workflows
          </Link>
          <Link className="chip" to="/terminal">
            <Terminal size={12} /> Terminal
          </Link>
          <Link className="chip" to="/models">
            <KeyRound size={12} /> Models
          </Link>
          <Link className="chip" to="/connections">
            <Plug size={12} /> Connections
          </Link>
          <Link className="chip" to="/tools">
            <Wrench size={12} /> Tools &amp; MCP
          </Link>
          <Link className="chip" to="/router">
            <SlidersHorizontal size={12} /> Router
          </Link>
          <Link className="chip" to="/memory">
            <Brain size={12} /> Memory
          </Link>
          <Link className="chip" to="/usage">
            <Database size={12} /> Usage &amp; Budget
          </Link>
          <Link className="chip" to="/security">
            <ShieldCheck size={12} /> Security Center
          </Link>
          <Link className="chip" to="/settings">
            <Archive size={12} /> Settings &amp; Backups
          </Link>
        </div>
      </Section>

      <Section title="Troubleshooting" description="Common questions with concrete answers and commands.">
        <div className="faq-list">
          {TROUBLESHOOTING.map(item => (
            <details className="details-block" key={item.question}>
              <summary>{item.question}</summary>
              <p className="faq-answer">{item.answer}</p>
            </details>
          ))}
        </div>
      </Section>

      <Section title="Shortcuts & daily tips" description="Small conveniences built into the workspace.">
        <ul className="plain-list field-list">
          <li>
            <strong>Ctrl/⌘ + K</strong> jumps to New Chat from anywhere in the workspace.
          </li>
          <li>
            <strong>Esc</strong> closes the mobile navigation drawer and modal dialogs.
          </li>
          <li>
            <strong>Editor</strong>: in the code editor, Ctrl/⌘ + F opens find, Ctrl/⌘ + H opens find & replace, Ctrl/⌘ + S saves the active file, and
            Ctrl/⌘ + Z / Ctrl/⌘ + Shift + Z undo and redo.
          </li>
          <li>
            <strong>Theme</strong> cycles between Light, Dark, and System in the top bar; the choice is saved in this browser only.
          </li>
          <li>
            <strong>Downloads</strong> (memory export, audit export) are generated in the browser from runtime API responses. If nothing downloads, check that
            your browser is not blocking downloads from 127.0.0.1.
          </li>
          <li>
            <strong>Approvals</strong> created on one page remain pending until decided; review them in Security Center, where every payload is shown before
            approval.
          </li>
          <li>
            <strong>Backups</strong>: the passphrase for an encrypted backup is never stored. Keep it somewhere safe; without it the archive cannot be verified
            or restored.
          </li>
        </ul>
      </Section>

      <p className="workspace-safety-note">
        <BookOpen size={12} /> NEXUS IDE is open source under Apache-2.0. This page reads live data from the runtime rather than hard-coding claims; if a
        feature is blocked or unverified, it says so here. <Rocket size={12} /> Built to be inspected, not trusted blindly.
      </p>
    </section>
  )
}
