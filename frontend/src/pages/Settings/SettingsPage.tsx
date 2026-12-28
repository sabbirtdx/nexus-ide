import { FormEvent, useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  AlertTriangle,
  Archive,
  CheckCircle2,
  Database,
  Download,
  HardDrive,
  Info,
  Loader2,
  Moon,
  RefreshCw,
  RotateCcw,
  Save,
  Settings as SettingsIcon,
  ShieldCheck,
  Sun,
  Trash2,
  X,
} from 'lucide-react'
import { api, clearAccessToken, createApproval, decideApproval, errorText, getAccessToken, setAccessToken, withQuery } from '../../services/api'
import { runtimeOriginLabel } from '../../services/runtimeOrigin'
import type { ApprovalRecord } from '../../services/api'
import { useProjects } from '../../hooks/useProjects'
import { useProviders } from '../../hooks/useProviders'
import { Checkbox, EmptyState, ErrorNotice, JsonView, LoadingBlock, Modal, PageHeader, ProjectSelect, Section, StateBadge, StatusBadge } from '../../components/ui'
import { formatBytes, formatDate, shortId } from '../../lib/format'
import AccountsSection from './AccountsSection'

type Theme = 'light' | 'dark' | 'system'

type BackupSettings = { auto_enabled: boolean; interval_hours: number; retention_count: number }

type BackupRecord = {
  id: string
  filename: string
  size_bytes: number
  sha256: string
  status: string
  encrypted: boolean
  includes_secrets: boolean
  trigger: string
  manifest: Record<string, any>
  error: string
  created_at: string
  file_exists: boolean
}

type BackupStatus = {
  settings: BackupSettings
  backup_count: number
  ready_count: number
  total_bytes: number
  last_backup_at: string | null
  last_auto_backup_at: string | null
  next_auto_backup_at: string | null
  last_failed: { error: string; created_at: string } | null
  disk: { free_bytes: number; total_bytes: number }
  limits: { max_source_bytes: number; max_single_file_bytes: number; max_files: number; min_free_bytes: number }
  restore_requires_approval: boolean
  secrets_policy: string
  blocked_on_device: boolean
}

type BackupIndex = { backups: BackupRecord[]; settings: BackupSettings; status: BackupStatus }

type VerifyCheck = { name: string; ok: boolean; detail: string }

type VerifyResult = {
  backup_id: string
  ok: boolean
  checked_at?: string
  checks: VerifyCheck[]
  errors: string[]
  manifest?: Record<string, any> | null
}

type RestorePreview = {
  backup: { id: string; filename: string; created_at: string; encrypted: boolean; includes_secrets: boolean }
  manifest: Record<string, any>
  current: { projects: number; memory_entries: number; chat_messages: number }
  warnings: string[]
  requires_approval: boolean
  approval: { kind: string; subject_id: string; payload: Record<string, unknown> }
  scopes: string[]
}

type RestoreResult = {
  restored: boolean
  backup_id: string
  scope: string
  project_id: string | null
  database_restored: boolean
  vault_key_restored: boolean
  safety_backup_id: string
  files_written: number
  files_removed: number
  projects_restored: number
  restored_at: string
}

type Diagnostics = {
  generated_at: string
  runtime: { app_version: string; python: string; platform: string; machine: string }
  paths: { data_dir: string; database: string; database_bytes: number }
  checks: VerifyCheck[]
  summary: { projects: number; enabled_providers: number; stored_credentials: number; sandbox_available: boolean; global_stop: boolean }
}

type Capabilities = {
  api_version: string
  version: string
  implemented: string[]
  blocked: string[]
  not_implemented: string[]
  capabilities: { id: string; name: string; state: string; group: string; detail: string }[]
  legacy_lists_note: string
}

type BackupModalState = { backup: BackupRecord; mode: 'verify' | 'restore' }

export default function SettingsPage({
  theme,
  setTheme,
  runtimeState,
}: {
  theme: Theme
  setTheme: (value: Theme) => void
  runtimeState: 'checking' | 'connected' | 'offline'
}) {
  const { projects } = useProjects()
  const { providers, reload: reloadProviders } = useProviders()

  const [diagnostics, setDiagnostics] = useState<Diagnostics | null>(null)
  const [capabilities, setCapabilities] = useState<Capabilities | null>(null)
  const [runtimeError, setRuntimeError] = useState('')

  const [backupIndex, setBackupIndex] = useState<BackupIndex | null>(null)
  const [backupsLoading, setBackupsLoading] = useState(true)
  const [backupsError, setBackupsError] = useState('')
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')

  const [settingsForm, setSettingsForm] = useState<BackupSettings>({ auto_enabled: false, interval_hours: 24, retention_count: 7 })
  const [settingsDirty, setSettingsDirty] = useState(false)
  const [settingsBusy, setSettingsBusy] = useState(false)
  const [tokenDraft, setTokenDraft] = useState('')
  const [storedToken, setStoredToken] = useState(() => getAccessToken())
  const [settingsError, setSettingsError] = useState('')

  const [includeSecrets, setIncludeSecrets] = useState(false)
  const [backupPassphrase, setBackupPassphrase] = useState('')
  const [createBusy, setCreateBusy] = useState(false)
  const [createError, setCreateError] = useState('')

  const [backupModal, setBackupModal] = useState<BackupModalState | null>(null)
  const [modalPassphrase, setModalPassphrase] = useState('')
  const [verifyResult, setVerifyResult] = useState<VerifyResult | null>(null)
  const [preview, setPreview] = useState<RestorePreview | null>(null)
  const [restoreScope, setRestoreScope] = useState<'all' | 'project'>('all')
  const [restoreProjectId, setRestoreProjectId] = useState('')
  const [restoreApproval, setRestoreApproval] = useState<ApprovalRecord | null>(null)
  const [restoreResult, setRestoreResult] = useState<RestoreResult | null>(null)
  const [modalBusy, setModalBusy] = useState('')
  const [modalError, setModalError] = useState('')

  const [deleteTarget, setDeleteTarget] = useState<BackupRecord | null>(null)
  const [deleteApproval, setDeleteApproval] = useState<ApprovalRecord | null>(null)
  const [deleteBusy, setDeleteBusy] = useState('')
  const [deleteError, setDeleteError] = useState('')

  const loadDiagnostics = useCallback(async () => {
    try {
      const data = await api.get<Diagnostics>('/security/diagnostics')
      setDiagnostics(data)
      setRuntimeError('')
    } catch (reason) {
      setRuntimeError(errorText(reason, 'Could not load runtime diagnostics.'))
    }
  }, [])

  const loadCapabilities = useCallback(async () => {
    try {
      const data = await api.get<Capabilities>('/capabilities')
      setCapabilities(data)
    } catch {
      // Capability matrix is informational; diagnostics show runtime errors.
    }
  }, [])

  const loadBackups = useCallback(async (silent = false) => {
    if (!silent) setBackupsLoading(true)
    try {
      const data = await api.get<BackupIndex>('/backups')
      setBackupIndex(data)
      setBackupsError('')
    } catch (reason) {
      setBackupsError(errorText(reason, 'Could not load backups.'))
    } finally {
      if (!silent) setBackupsLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadDiagnostics()
    void loadCapabilities()
    void loadBackups()
  }, [loadDiagnostics, loadCapabilities, loadBackups])

  useEffect(() => {
    if (backupIndex && !settingsDirty) setSettingsForm(backupIndex.settings)
  }, [backupIndex, settingsDirty])

  function saveAccessToken(event: FormEvent) {
    event.preventDefault()
    const token = tokenDraft.trim()
    if (token.length < 16) {
      setError('Access tokens must be at least 16 characters (the runtime enforces the same rule).')
      return
    }
    setAccessToken(token)
    setStoredToken(token)
    setTokenDraft('')
    setError('')
    setNotice('Access token saved for this browser. It is attached as an Authorization header to runtime requests.')
  }

  function forgetAccessToken() {
    clearAccessToken()
    setStoredToken('')
    setTokenDraft('')
    setNotice('Access token cleared from this browser. Remote requests will be rejected until a token is saved again.')
  }

  function refreshRuntime() {
    void loadDiagnostics()
    void loadCapabilities()
    reloadProviders()
  }

  async function saveSettings(event: FormEvent) {
    event.preventDefault()
    if (settingsBusy) return
    const intervalHours = Number(settingsForm.interval_hours)
    const retentionCount = Number(settingsForm.retention_count)
    if (!Number.isInteger(intervalHours) || intervalHours < 1 || intervalHours > 168) {
      setSettingsError('Backup interval must be a whole number between 1 and 168 hours.')
      return
    }
    if (!Number.isInteger(retentionCount) || retentionCount < 1 || retentionCount > 50) {
      setSettingsError('Backup retention must be a whole number between 1 and 50 archives.')
      return
    }
    setSettingsBusy(true)
    setSettingsError('')
    setError('')
    try {
      await api.put<BackupSettings>('/backups/settings', {
        auto_enabled: settingsForm.auto_enabled,
        interval_hours: intervalHours,
        retention_count: retentionCount,
      })
      setSettingsDirty(false)
      setNotice('Backup settings saved.')
      await loadBackups(true)
    } catch (reason) {
      setSettingsError(errorText(reason, 'Could not save backup settings.'))
    } finally {
      setSettingsBusy(false)
    }
  }

  async function createBackup(event: FormEvent) {
    event.preventDefault()
    if (createBusy) return
    setCreateError('')
    setError('')
    setNotice('')
    if (includeSecrets && backupPassphrase.length < 10) {
      setCreateError('Backups that include secrets must be encrypted with a passphrase of at least 10 characters.')
      return
    }
    if (backupPassphrase && backupPassphrase.length < 10) {
      setCreateError('The encryption passphrase must be at least 10 characters (or leave it empty for an unencrypted backup).')
      return
    }
    setCreateBusy(true)
    try {
      const backup = await api.post<BackupRecord>('/backups', {
        include_secrets: includeSecrets,
        passphrase: backupPassphrase || null,
      })
      setNotice(
        `Backup created: ${backup.filename} (${formatBytes(backup.size_bytes)}${backup.encrypted ? ', AES-GCM encrypted' : ', unencrypted'}${backup.includes_secrets ? ', includes secrets' : ''}). Store the passphrase if you used one — it is never saved.`,
      )
      setBackupPassphrase('')
      setIncludeSecrets(false)
      await loadBackups(true)
    } catch (reason) {
      setCreateError(errorText(reason, 'Backup creation failed.'))
    } finally {
      setCreateBusy(false)
    }
  }

  function openBackupModal(backup: BackupRecord, mode: 'verify' | 'restore') {
    setBackupModal({ backup, mode })
    setModalPassphrase('')
    setVerifyResult(null)
    setPreview(null)
    setRestoreScope('all')
    setRestoreProjectId('')
    setRestoreApproval(null)
    setRestoreResult(null)
    setModalBusy('')
    setModalError('')
  }

  function closeBackupModal() {
    if (modalBusy) return
    setBackupModal(null)
    setModalPassphrase('')
    setVerifyResult(null)
    setPreview(null)
    setRestoreApproval(null)
    setRestoreResult(null)
    setModalError('')
  }

  async function runVerify() {
    if (!backupModal || modalBusy) return
    setModalBusy('verify')
    setModalError('')
    try {
      const result = await api.post<VerifyResult>(`/backups/${encodeURIComponent(backupModal.backup.id)}/verify`, {
        passphrase: modalPassphrase || null,
      })
      setVerifyResult(result)
    } catch (reason) {
      setModalError(errorText(reason, 'Verification failed.'))
    } finally {
      setModalBusy('')
    }
  }

  async function runRestorePreview() {
    if (!backupModal || modalBusy) return
    setModalBusy('preview')
    setModalError('')
    setRestoreApproval(null)
    setRestoreResult(null)
    try {
      const data = await api.post<RestorePreview>(`/backups/${encodeURIComponent(backupModal.backup.id)}/restore/preview`, {
        passphrase: modalPassphrase || null,
      })
      setPreview(data)
      setRestoreScope('all')
      const backupProjects = Array.isArray(data.manifest?.projects) ? data.manifest.projects : []
      const firstProject = backupProjects[0]?.id ?? projects[0]?.id ?? ''
      setRestoreProjectId(firstProject)
    } catch (reason) {
      setPreview(null)
      setModalError(errorText(reason, 'Restore preview failed.'))
    } finally {
      setModalBusy('')
    }
  }

  async function requestRestoreApproval() {
    if (!backupModal || !preview || modalBusy) return
    if (restoreScope === 'project' && !restoreProjectId) {
      setModalError('Select a project for a project-scoped restore.')
      return
    }
    setModalBusy('request-approval')
    setModalError('')
    try {
      const payload: Record<string, unknown> = { ...preview.approval.payload, scope: restoreScope }
      if (restoreScope === 'project') payload.project_id = restoreProjectId
      else delete payload.project_id
      const approval = await createApproval(
        'backup_restore',
        backupModal.backup.id,
        payload,
        `Restore ${restoreScope === 'project' ? `project ${restoreProjectId}` : 'all data'} from backup ${backupModal.backup.filename}.`,
      )
      setRestoreApproval(approval)
    } catch (reason) {
      setModalError(errorText(reason, 'Could not create the restore approval.'))
    } finally {
      setModalBusy('')
    }
  }

  async function executeRestore(approveFirst: boolean) {
    if (!backupModal || !restoreApproval || modalBusy) return
    if (restoreScope === 'project' && !restoreProjectId) {
      setModalError('Select a project for a project-scoped restore.')
      return
    }
    setModalBusy('restore')
    setModalError('')
    setError('')
    try {
      if (approveFirst) await decideApproval(restoreApproval.id, true, 'Approved in Settings to restore a backup.')
      const result = await api.post<RestoreResult>(`/backups/${encodeURIComponent(backupModal.backup.id)}/restore`, {
        approval_id: restoreApproval.id,
        scope: restoreScope,
        project_id: restoreScope === 'project' ? restoreProjectId : null,
        passphrase: modalPassphrase || null,
      })
      setRestoreResult(result)
      setRestoreApproval(null)
      setNotice(
        `Restore complete (${result.scope}${result.project_id ? ` ${shortId(result.project_id)}` : ''}): ${result.files_written} file(s) written${
          result.files_removed ? `, ${result.files_removed} removed` : ''
        }${result.database_restored ? ', database restored' : ''}${result.vault_key_restored ? ', vault key restored' : ''}. Safety backup: ${shortId(result.safety_backup_id)}.`,
      )
      await loadBackups(true)
      void loadDiagnostics()
      void loadCapabilities()
      reloadProviders()
    } catch (reason) {
      setModalError(errorText(reason, 'Restore failed.'))
      await loadBackups(true)
    } finally {
      setModalBusy('')
    }
  }

  function openDeleteModal(backup: BackupRecord) {
    setDeleteTarget(backup)
    setDeleteApproval(null)
    setDeleteBusy('')
    setDeleteError('')
  }

  async function requestDeleteApproval() {
    if (!deleteTarget || deleteBusy) return
    setDeleteBusy('request')
    setDeleteError('')
    try {
      const approval = await createApproval(
        'backup_delete',
        deleteTarget.id,
        { backup_id: deleteTarget.id, filename: deleteTarget.filename },
        `Permanently delete backup ${deleteTarget.filename} from local storage.`,
      )
      setDeleteApproval(approval)
    } catch (reason) {
      setDeleteError(errorText(reason, 'Could not create the delete approval.'))
    } finally {
      setDeleteBusy('')
    }
  }

  async function executeDelete(approveFirst: boolean) {
    if (!deleteTarget || !deleteApproval || deleteBusy) return
    setDeleteBusy('delete')
    setDeleteError('')
    setError('')
    try {
      if (approveFirst) await decideApproval(deleteApproval.id, true, 'Approved in Settings to delete a backup archive.')
      const result = await api.delete<{ deleted: boolean; file_removed: boolean }>(
        withQuery(`/backups/${encodeURIComponent(deleteTarget.id)}`, { approval_id: deleteApproval.id }),
      )
      setNotice(`Backup ${deleteTarget.filename} deleted${result.file_removed ? ' and its archive removed' : ''}. Approval consumed.`)
      setDeleteTarget(null)
      setDeleteApproval(null)
      await loadBackups(true)
    } catch (reason) {
      setDeleteError(errorText(reason, 'Could not delete the backup.'))
      await loadBackups(true)
    } finally {
      setDeleteBusy('')
    }
  }

  const backupProjects: { id: string; name: string }[] = Array.isArray(preview?.manifest?.projects) && preview!.manifest.projects.length > 0
    ? preview!.manifest.projects
    : projects.map(project => ({ id: project.id, name: project.name }))
  const capabilityGroups = Array.from(new Set((capabilities?.capabilities ?? []).map(item => item.group)))
  const status = backupIndex?.status

  return (
    <section className="page-shell">
      <PageHeader
        icon={<SettingsIcon size={21} />}
        kicker="PREFERENCES"
        title="Settings"
        description="Configure appearance, inspect local runtime health, check AI provider status, and manage encrypted local backups and restore."
        actions={
          <button className="ghost-button small-button" onClick={() => { refreshRuntime(); void loadBackups() }} disabled={backupsLoading}>
            <RefreshCw size={13} /> Refresh runtime
          </button>
        }
      />

      {error && <ErrorNotice message={error} />}
      {notice && (
        <div className="notice notice-ok" role="status">
          <CheckCircle2 size={15} /> <span>{notice}</span>
        </div>
      )}

      <Section title="Appearance" description="Choose the monochrome theme used across NEXUS IDE. The preference is stored in this browser.">
        <div className="theme-options">
          {(['light', 'dark', 'system'] as Theme[]).map(value => (
            <button key={value} className={theme === value ? 'chosen' : ''} onClick={() => setTheme(value)} aria-pressed={theme === value}>
              {value === 'light' ? <Sun size={14} /> : value === 'dark' ? <Moon size={14} /> : <SettingsIcon size={14} />}
              {value[0].toUpperCase() + value.slice(1)}
              {theme === value ? ' · Active' : ''}
            </button>
          ))}
        </div>
        <p className="field-hint">System follows your operating system appearance. No color accents are used by design: white, black, and gray only.</p>
      </Section>

      <Section
        title="Runtime & diagnostics"
        description="Truthful runtime health from the local loopback backend. Diagnostics are read-only and never return secrets."
        actions={
          <Link className="ghost-button small-button" to="/security">
            <ShieldCheck size={13} /> Open Security Center
          </Link>
        }
      >
        {runtimeError && <ErrorNotice message={runtimeError} onRetry={refreshRuntime} />}
        <div className="kv-grid">
          <div className="kv-row">
            <span>Runtime connection</span>
            <strong>
              <StatusBadge status={runtimeState === 'connected' ? 'connected' : runtimeState === 'checking' ? 'checking' : 'offline'} /> {runtimeOriginLabel()}
            </strong>
          </div>
          <div className="kv-row">
            <span>Architecture</span>
            <strong>Full local runtime · loopback by default (remote access is opt-in)</strong>
          </div>
          {diagnostics ? (
            <>
              <div className="kv-row">
                <span>Version</span>
                <strong>
                  app {diagnostics.runtime.app_version}
                  {capabilities ? ` · API ${capabilities.api_version}` : ''}
                </strong>
              </div>
              <div className="kv-row">
                <span>Python · platform</span>
                <strong>
                  {diagnostics.runtime.python} · {diagnostics.runtime.platform}/{diagnostics.runtime.machine}
                </strong>
              </div>
              <div className="kv-row">
                <span>Data directory</span>
                <strong className="mono wrap">{diagnostics.paths.data_dir}</strong>
              </div>
              <div className="kv-row">
                <span>Database</span>
                <strong className="mono wrap">
                  {diagnostics.paths.database} ({formatBytes(diagnostics.paths.database_bytes)})
                </strong>
              </div>
              <div className="kv-row">
                <span>Workspace objects</span>
                <strong>
                  {diagnostics.summary.projects} project(s) · {diagnostics.summary.enabled_providers} enabled provider(s) · {diagnostics.summary.stored_credentials}{' '}
                  stored credential(s)
                </strong>
              </div>
              <div className="kv-row">
                <span>Terminal sandbox</span>
                <strong>{diagnostics.summary.sandbox_available ? 'Available on this host' : 'Unavailable on this host (commands blocked)'}</strong>
              </div>
              <div className="kv-row">
                <span>Emergency stop</span>
                <strong>{diagnostics.summary.global_stop ? 'ACTIVE — execution paused' : 'Not active'}</strong>
              </div>
              <div className="kv-row">
                <span>Diagnostic checks</span>
                <strong>
                  {diagnostics.checks.filter(check => check.ok).length} of {diagnostics.checks.length} passed
                  {diagnostics.checks.some(check => !check.ok) ? ' · attention needed (see Security Center)' : ''}
                </strong>
              </div>
            </>
          ) : (
            <p className="field-hint">{runtimeState === 'offline' ? 'Start the local runtime to load diagnostics.' : 'Loading diagnostics…'}</p>
          )}
        </div>
        <p className="field-hint">
          Cloud project storage is disabled. NEXUS runs no telemetry, no automatic commit/push, and no deployment. Checked {formatDate(diagnostics?.generated_at)}
        </p>
      </Section>

      <Section
        title="Remote access"
        description="Expose the runtime beyond loopback only when you explicitly opt in on the host. This browser stores the bearer token it attaches to runtime requests."
      >
        <form className="form-grid" onSubmit={saveAccessToken}>
          <label className="form-field">
            <span>Access token (this browser)</span>
            <input
              className="input"
              type="password"
              autoComplete="off"
              spellCheck={false}
              value={tokenDraft}
              onChange={event => setTokenDraft(event.target.value)}
              placeholder={storedToken ? '•••••••• (token stored)' : 'Paste the NEXUS_ACCESS_TOKEN value'}
            />
          </label>
          <div className="button-row">
            <button className="button" type="submit" disabled={tokenDraft.trim().length < 16}>
              Save token
            </button>
            <button className="secondary-button" type="button" onClick={forgetAccessToken} disabled={!storedToken}>
              Clear token
            </button>
          </div>
        </form>
        <p className="field-hint">
          On the runtime host, set <code>NEXUS_REMOTE_ACCESS=1</code> and <code>NEXUS_ACCESS_TOKEN</code> (min 16 characters) before binding
          <code> NEXUS_HOST</code> outside loopback; non-loopback peers get 401 without it. An optional <code>NEXUS_READ_TOKEN</code> grants read-only
          access (mutations return 403). Direct loopback requests stay token-free for the local UI, but loopback requests carrying proxy forwarding
          headers are treated as remote; behind a same-host reverse proxy also set <code>NEXUS_DISABLE_LOOPBACK_BYPASS=1</code> so every request needs a
          token. No TLS is terminated by the runtime — use a firewall, VPN, or HTTPS reverse proxy (see <code>docs/REMOTE-ACCESS.md</code>). Local user
          accounts with roles (admin / editor / viewer) are managed in <strong>Accounts &amp; roles</strong> below; anyone holding the admin token or a
          direct loopback session still has full control.
        </p>
      </Section>

      <AccountsSection />

      <Section
        title="AI providers — quick status"
        description="Read-only summary of configured providers. Manage keys, testing, and discovery on the AI APIs & Models page."
        actions={
          <Link className="ghost-button small-button" to="/models">
            Manage providers
          </Link>
        }
      >
        {providers.length === 0 ? (
          <p className="field-hint">No providers reported. Start the runtime or visit AI APIs & Models.</p>
        ) : (
          <div className="provider-status-grid">
            {providers.map(provider => (
              <div className="provider-status-row" key={provider.id}>
                <div>
                  <strong>{provider.name}</strong>
                  <p className="field-hint">
                    {provider.classification.replace(/_/g, ' ')}
                    {provider.config.default_model ? ` · ${provider.config.default_model}` : ''}
                  </p>
                </div>
                <div className="chip-wrap compact">
                  {provider.config.enabled ? <StatusBadge status="enabled" /> : <StatusBadge status="disabled" />}
                  {provider.requires_api_key && (provider.has_api_key ? <span className="chip">key saved {provider.key_hint}</span> : <span className="chip">key missing</span>)}
                  <span className="chip">test: {provider.config.last_test_status || 'not tested'}</span>
                </div>
              </div>
            ))}
          </div>
        )}
      </Section>

      {backupsError && <ErrorNotice message={backupsError} onRetry={() => void loadBackups()} />}
      <Section
        title="Local backups"
        description="Consistent snapshots of the SQLite database and project workspaces, stored in the local data directory. Secrets are excluded by default."
        actions={
          <button className="ghost-button small-button" onClick={() => void loadBackups()} disabled={backupsLoading}>
            <RefreshCw size={13} /> Refresh backups
          </button>
        }
      >
        {backupsLoading && !backupIndex ? (
          <LoadingBlock label="Loading backups…" />
        ) : backupIndex && status ? (
          <>
            <div className="stat-grid">
              <div className="stat-card">
                <span>Ready backups</span>
                <strong>
                  {status.ready_count} / {status.backup_count}
                </strong>
                <small>total {formatBytes(status.total_bytes)}</small>
              </div>
              <div className="stat-card">
                <span>Last backup</span>
                <strong className="stat-date">{status.last_backup_at ? formatDate(status.last_backup_at) : 'Never'}</strong>
                <small>last auto: {status.last_auto_backup_at ? formatDate(status.last_auto_backup_at) : 'never'}</small>
              </div>
              <div className="stat-card">
                <span>Next automatic backup</span>
                <strong className="stat-date">
                  {status.settings.auto_enabled ? (status.next_auto_backup_at ? formatDate(status.next_auto_backup_at) : 'Scheduled') : 'Automatic off'}
                </strong>
                <small>only when the runtime is running</small>
              </div>
              <div className="stat-card">
                <span>Free storage</span>
                <strong>{formatBytes(status.disk.free_bytes)}</strong>
                <small>of {formatBytes(status.disk.total_bytes)} · minimum {formatBytes(status.limits.min_free_bytes)} required</small>
              </div>
            </div>
            {status.last_failed && (
              <div className="notice notice-error" role="alert">
                <AlertTriangle size={15} />{' '}
                <span>
                  Last failed backup ({formatDate(status.last_failed.created_at)}): {status.last_failed.error}
                </span>
              </div>
            )}
            <p className="field-hint">
              {status.secrets_policy} Restore always requires a fresh approval and creates a pre-restore safety backup first. Limits: {status.limits.max_files}{' '}
              files, {formatBytes(status.limits.max_single_file_bytes)} per file, {formatBytes(status.limits.max_source_bytes)} total source.
            </p>

            <div className="settings-subgrid">
              <form className="subpanel" onSubmit={saveSettings}>
                <div className="subpanel-head">
                  <div>
                    <h3>Automatic backup schedule</h3>
                    <p className="field-hint">The runtime checks periodically and creates an unencrypted, secrets-free automatic backup when due.</p>
                  </div>
                </div>
                {settingsError && (
                  <div className="notice notice-error" role="alert">
                    <span>{settingsError}</span>
                  </div>
                )}
                <div className="form-grid two-col">
                  <div className="span-2">
                    <Checkbox
                      checked={settingsForm.auto_enabled}
                      onChange={value => {
                        setSettingsForm(current => ({ ...current, auto_enabled: value }))
                        setSettingsDirty(true)
                      }}
                      label="Enable automatic backups (skipped while global emergency stop is active)"
                    />
                  </div>
                  <label className="form-field">
                    <span>Interval (hours, 1–168)</span>
                    <input
                      className="input"
                      type="number"
                      min={1}
                      max={168}
                      value={settingsForm.interval_hours}
                      onChange={event => {
                        setSettingsForm(current => ({ ...current, interval_hours: Number(event.target.value) }))
                        setSettingsDirty(true)
                      }}
                    />
                  </label>
                  <label className="form-field">
                    <span>Automatic retention count (1–50)</span>
                    <input
                      className="input"
                      type="number"
                      min={1}
                      max={50}
                      value={settingsForm.retention_count}
                      onChange={event => {
                        setSettingsForm(current => ({ ...current, retention_count: Number(event.target.value) }))
                        setSettingsDirty(true)
                      }}
                    />
                  </label>
                  <div className="form-actions span-2">
                    <span className="field-hint">Retention prunes only automatic backups; manual and pre-restore backups are kept.</span>
                    <button className="primary-button small-button" type="submit" disabled={settingsBusy || !settingsDirty}>
                      {settingsBusy ? <Loader2 size={13} className="spin" /> : <Save size={13} />} Save schedule
                    </button>
                  </div>
                </div>
              </form>

              <form className="subpanel" onSubmit={createBackup}>
                <div className="subpanel-head">
                  <div>
                    <h3>Create a backup now</h3>
                    <p className="field-hint">Passphrases are never stored. An encrypted backup needs the same passphrase to verify, restore, or preview.</p>
                  </div>
                </div>
                {createError && (
                  <div className="notice notice-error" role="alert">
                    <span>{createError}</span>
                  </div>
                )}
                <div className="form-grid">
                  <Checkbox
                    checked={includeSecrets}
                    onChange={setIncludeSecrets}
                    label="Include API keys and vault key (requires encryption passphrase)"
                  />
                  <label className="form-field">
                    <span>Encryption passphrase (optional, min 10 characters)</span>
                    <input
                      className="input"
                      type="password"
                      value={backupPassphrase}
                      onChange={event => setBackupPassphrase(event.target.value)}
                      placeholder={includeSecrets ? 'Required when including secrets' : 'Leave empty for an unencrypted archive'}
                      autoComplete="new-password"
                      maxLength={200}
                    />
                  </label>
                  <div className="form-actions">
                    <span className="field-hint">Large workspaces are capped; creation fails cleanly if the limits or free-space check are not met.</span>
                    <button className="primary-button small-button" type="submit" disabled={createBusy}>
                      {createBusy ? <Loader2 size={13} className="spin" /> : <Archive size={13} />} Create backup
                    </button>
                  </div>
                </div>
              </form>
            </div>

            <h3 className="subheading">Backup archives</h3>
            {backupIndex.backups.length === 0 ? (
              <EmptyState icon={<Archive size={20} />} title="No backups yet">
                Create a manual backup above or enable automatic backups. Backups contain the local database plus project workspace files.
              </EmptyState>
            ) : (
              <div className="list-stack">
                {backupIndex.backups.map(backup => (
                  <article className="list-row" key={backup.id}>
                    <div className="list-row-main">
                      <div className="list-row-title">
                        <strong className="mono">{backup.filename}</strong>
                        <StatusBadge status={backup.status} />
                        <span className="badge badge-neutral">{backup.trigger}</span>
                        {backup.encrypted && <span className="chip">encrypted</span>}
                        {backup.includes_secrets && <span className="chip">includes secrets</span>}
                        {!backup.file_exists && <span className="badge badge-blocked">FILE MISSING</span>}
                      </div>
                      <p className="list-row-sub">
                        {shortId(backup.id)} · created {formatDate(backup.created_at)} · {formatBytes(backup.size_bytes)}
                        {backup.manifest?.workspace_file_count !== undefined ? ` · ${backup.manifest.workspace_file_count} workspace file(s)` : ''}
                        {backup.manifest?.projects?.length ? ` · ${backup.manifest.projects.length} project(s)` : ''}
                      </p>
                      <p className="field-hint mono wrap">sha256: {backup.sha256 || '—'}</p>
                      {backup.error && <p className="error-text">{backup.error}</p>}
                    </div>
                    <div className="row-actions">
                      <button className="secondary-button small-button" onClick={() => openBackupModal(backup, 'verify')} disabled={!backup.file_exists || backup.status !== 'ready'}>
                        <ShieldCheck size={12} /> Verify
                      </button>
                      <button className="secondary-button small-button" onClick={() => openBackupModal(backup, 'restore')} disabled={!backup.file_exists || backup.status !== 'ready'}>
                        <RotateCcw size={12} /> Restore
                      </button>
                      <button className="ghost-button small-button danger" onClick={() => openDeleteModal(backup)}>
                        <Trash2 size={12} /> Delete
                      </button>
                    </div>
                  </article>
                ))}
              </div>
            )}
          </>
        ) : !backupsError ? (
          <EmptyState icon={<Archive size={20} />} title="Backups unavailable">
            The local runtime did not return backup information. Check that it is running.
          </EmptyState>
        ) : null}
      </Section>

      <Section
        title="Capability matrix"
        description="Every runtime capability with its honest verification state. Blocked and unimplemented items are included, not hidden."
        actions={
          <Link className="ghost-button small-button" to="/help">
            Help & limitations
          </Link>
        }
      >
        {!capabilities ? (
          <p className="field-hint">Capability matrix unavailable while the runtime is offline.</p>
        ) : (
          <>
            <div className="chip-wrap">
              <span className="chip">runtime v{capabilities.version}</span>
              <span className="chip">API {capabilities.api_version}</span>
              <span className="chip">{capabilities.capabilities.length} capabilities</span>
              <span className="chip">{capabilities.blocked.length} blocked on this host</span>
              <span className="chip">{capabilities.not_implemented.length} not implemented</span>
            </div>
            {capabilityGroups.map(group => (
              <details className="details-block capability-group" key={group} open={group === 'Runtime' || group === 'Security'}>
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
              <summary>Intentionally not implemented ({capabilities.not_implemented.length})</summary>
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

      <Section title="Privacy & data">
        <div className="kv-grid">
          <div className="kv-row">
            <span>Cloud project storage</span>
            <strong>Disabled — projects are local folders</strong>
          </div>
          <div className="kv-row">
            <span>Telemetry / analytics</span>
            <strong>None</strong>
          </div>
          <div className="kv-row">
            <span>Hosted AI calls</span>
            <strong>Only after you add a key, enable the provider, and opt in to paid usage</strong>
          </div>
          <div className="kv-row">
            <span>Automatic git commit / push / deploy</span>
            <strong>Not implemented</strong>
          </div>
          <div className="kv-row">
            <span>Database encryption</span>
            <strong>Only the credential vault is encrypted at rest; other data relies on device storage encryption</strong>
          </div>
        </div>
      </Section>

      {backupModal && (
        <Modal
          title={backupModal.mode === 'verify' ? 'Verify backup' : 'Restore backup'}
          subtitle={`${backupModal.backup.filename} · ${formatBytes(backupModal.backup.size_bytes)} · ${backupModal.backup.encrypted ? 'AES-GCM encrypted' : 'unencrypted'}${backupModal.backup.includes_secrets ? ' · includes secrets' : ''}`}
          onClose={closeBackupModal}
          wide
          footer={
            <button className="primary-button" onClick={closeBackupModal} disabled={Boolean(modalBusy)}>
              Close
            </button>
          }
        >
          <div className="detail-stack">
            {modalError && <ErrorNotice message={modalError} />}
            <div className="form-grid">
              <label className="form-field">
                <span>Backup passphrase {backupModal.backup.encrypted ? '(required for this encrypted archive)' : '(not needed for unencrypted archives)'}</span>
                <input
                  className="input"
                  type="password"
                  value={modalPassphrase}
                  onChange={event => setModalPassphrase(event.target.value)}
                  placeholder={backupModal.backup.encrypted ? 'Enter the passphrase used when creating this backup' : 'Leave empty'}
                  autoComplete="off"
                  maxLength={200}
                />
                <p className="field-hint">
                  The passphrase is sent only to this runtime for this operation. It is never stored or included in approval payloads.
                </p>
              </label>
              <div className="button-row">
                <button className="secondary-button" onClick={() => void runVerify()} disabled={Boolean(modalBusy)}>
                  {modalBusy === 'verify' ? <Loader2 size={14} className="spin" /> : <ShieldCheck size={14} />} Run verification
                </button>
                <button className="secondary-button" onClick={() => void runRestorePreview()} disabled={Boolean(modalBusy)}>
                  {modalBusy === 'preview' ? <Loader2 size={14} className="spin" /> : <RotateCcw size={14} />} Preview restore
                </button>
              </div>
            </div>

            {verifyResult && (
              <div className="verify-result">
                <div className={`notice ${verifyResult.ok ? 'notice-ok' : 'notice-error'}`}>
                  {verifyResult.ok ? <CheckCircle2 size={15} /> : <AlertTriangle size={15} />}
                  <span>
                    {verifyResult.ok
                      ? `Verification passed${verifyResult.checked_at ? ` at ${formatDate(verifyResult.checked_at)}` : ''}. Checksum, archive structure, database integrity, and workspace file hashes match the manifest.`
                      : `Verification failed: ${verifyResult.errors.join('; ') || 'see checks below'}`}
                  </span>
                </div>
                <div className="check-list compact">
                  {verifyResult.checks.map(check => (
                    <div className={`check-row ${check.ok ? 'ok' : 'bad'}`} key={check.name}>
                      <span className="badge badge-neutral">{check.ok ? 'PASS' : 'FAIL'}</span>
                      <div>
                        <strong className="mono">{check.name}</strong>
                        <p>{check.detail}</p>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {preview && (
              <div className="restore-preview">
                <div className="notice notice-warn">
                  <AlertTriangle size={15} />
                  <span>Restoring replaces data. A safety backup is created first, but review the scope and warnings carefully.</span>
                </div>
                <ul className="plain-list field-list">
                  {preview.warnings.map((warning, index) => (
                    <li key={index}>{warning}</li>
                  ))}
                </ul>
                <div className="kv-grid">
                  <div className="kv-row">
                    <span>Backup created</span>
                    <strong>{formatDate(preview.backup.created_at)}</strong>
                  </div>
                  <div className="kv-row">
                    <span>Current local data</span>
                    <strong>
                      {preview.current.projects} project(s) · {preview.current.memory_entries} memory entr{preview.current.memory_entries === 1 ? 'y' : 'ies'} ·{' '}
                      {preview.current.chat_messages} chat message(s)
                    </strong>
                  </div>
                  <div className="kv-row">
                    <span>Backup contents</span>
                    <strong>
                      {preview.manifest?.workspace_file_count ?? 0} workspace file(s) ({formatBytes(preview.manifest?.workspace_bytes ?? 0)}) · database{' '}
                      {formatBytes(preview.manifest?.database_bytes ?? 0)} · {preview.manifest?.projects?.length ?? 0} project(s)
                      {preview.manifest?.vault_key_included ? ' · vault key included' : ''}
                    </strong>
                  </div>
                </div>
                <details className="details-block">
                  <summary>Backup manifest summary</summary>
                  <JsonView value={preview.manifest} maxHeight={200} />
                </details>

                {!restoreResult && (
                  <>
                    <div className="form-field">
                      <span>Restore scope</span>
                      <div className="segmented">
                        <button type="button" className={restoreScope === 'all' ? 'chosen' : ''} onClick={() => { setRestoreScope('all'); setRestoreApproval(null) }}>
                          All data (database + all workspaces)
                        </button>
                        <button
                          type="button"
                          className={restoreScope === 'project' ? 'chosen' : ''}
                          onClick={() => { setRestoreScope('project'); setRestoreApproval(null) }}
                        >
                          One project&apos;s workspace files
                        </button>
                      </div>
                      <p className="field-hint">
                        {restoreScope === 'all'
                          ? 'Replaces the entire local database (projects, chats, memory, providers, approvals, settings) and every workspace folder. The vault key is restored only if it was included in the backup.'
                          : 'Replaces only that project’s workspace files with the backup copies; files not present in the backup are removed. Database, chats, and settings are untouched.'}
                      </p>
                    </div>
                    {restoreScope === 'project' && (
                      <label className="form-field">
                        <span>Project to restore</span>
                        <select className="select" value={restoreProjectId} onChange={event => { setRestoreProjectId(event.target.value); setRestoreApproval(null) }}>
                          <option value="">Select a project…</option>
                          {backupProjects.map(project => (
                            <option key={project.id} value={project.id}>
                              {project.name} ({shortId(project.id)})
                            </option>
                          ))}
                        </select>
                        <p className="field-hint">The backup must contain workspace files for this project id, otherwise the restore is refused.</p>
                      </label>
                    )}
                    {backupProjects.length === 0 && (
                      <p className="field-hint">
                        No projects are listed in the backup. Project-scoped restore needs an existing project workspace in the archive.
                      </p>
                    )}
                  </>
                )}

                {!restoreResult && !restoreApproval && (
                  <div className="button-row">
                    <button className="primary-button" onClick={() => void requestRestoreApproval()} disabled={Boolean(modalBusy)}>
                      {modalBusy === 'request-approval' ? <Loader2 size={14} className="spin" /> : <ShieldCheck size={14} />} Request restore approval
                    </button>
                    <span className="field-hint">
                      Approval kind backup_restore · payload <span className="mono">{JSON.stringify(preview.approval.payload)}</span>
                    </span>
                  </div>
                )}
                {restoreApproval && !restoreResult && (
                  <div className="approval-inline">
                    <div>
                      <ShieldCheck size={15} />
                      <div>
                        <strong>
                          Pending approval {restoreApproval.id} · backup_restore
                        </strong>
                        <p className="field-hint">
                          Payload: <span className="mono">{JSON.stringify(restoreApproval.payload)}</span>
                        </p>
                        <p className="field-hint">
                          Approving here consumes the single-use approval and executes the restore immediately. The passphrase above is used for the
                          restore but never stored in the approval.
                        </p>
                      </div>
                    </div>
                    <div className="approval-actions">
                      <button className="primary-button small-button" onClick={() => void executeRestore(true)} disabled={Boolean(modalBusy)}>
                        {modalBusy === 'restore' ? <Loader2 size={13} className="spin" /> : <ShieldCheck size={13} />} Approve &amp; restore
                      </button>
                      <button className="secondary-button small-button" onClick={() => void executeRestore(false)} disabled={Boolean(modalBusy)}>
                        Restore with already-approved request
                      </button>
                    </div>
                  </div>
                )}
                {restoreResult && (
                  <div className="notice notice-ok" role="status">
                    <CheckCircle2 size={15} />
                    <span>
                      Restore complete at {formatDate(restoreResult.restored_at)} · scope {restoreResult.scope}
                      {restoreResult.project_id ? ` (${shortId(restoreResult.project_id)})` : ''} · {restoreResult.files_written} file(s) written
                      {restoreResult.files_removed ? `, ${restoreResult.files_removed} removed` : ''} · {restoreResult.projects_restored} project(s) · database{' '}
                      {restoreResult.database_restored ? 'restored' : 'unchanged'} · vault key {restoreResult.vault_key_restored ? 'restored' : 'unchanged'} · safety
                      backup {shortId(restoreResult.safety_backup_id)}
                    </span>
                  </div>
                )}
                {restoreResult && (
                  <p className="field-hint">
                    Refresh pages to see restored data. If the database was restored, providers, projects, chats, and settings now reflect the backup; the
                    safety backup listed above can be restored to roll back.
                  </p>
                )}
              </div>
            )}

            {!verifyResult && !preview && (
              <p className="field-hint">
                <Info size={12} /> Run verification to check the archive checksum, manifest, SQLite integrity, and workspace file hashes. Preview restore
                verifies the archive and lists what would change before any approval is requested.
              </p>
            )}
          </div>
        </Modal>
      )}

      {deleteTarget && (
        <Modal
          title="Delete backup"
          subtitle={`${deleteTarget.filename} · ${formatBytes(deleteTarget.size_bytes)}`}
          onClose={() => { if (!deleteBusy) { setDeleteTarget(null); setDeleteApproval(null) } }}
          footer={
            <button className="ghost-button" onClick={() => { setDeleteTarget(null); setDeleteApproval(null) }} disabled={Boolean(deleteBusy)}>
              Cancel
            </button>
          }
        >
          <div className="detail-stack">
            {deleteError && <ErrorNotice message={deleteError} />}
            <div className="notice notice-warn">
              <AlertTriangle size={15} />
              <span>Deleting removes the archive file from local storage and its metadata record. This cannot be undone.</span>
            </div>
            {!deleteApproval ? (
              <div className="button-row">
                <button className="primary-button danger-button" onClick={() => void requestDeleteApproval()} disabled={Boolean(deleteBusy)}>
                  {deleteBusy === 'request' ? <Loader2 size={14} className="spin" /> : <ShieldCheck size={14} />} Request delete approval
                </button>
                <span className="field-hint">
                  Approval kind backup_delete · payload <span className="mono">{JSON.stringify({ backup_id: deleteTarget.id, filename: deleteTarget.filename })}</span>
                </span>
              </div>
            ) : (
              <div className="approval-inline">
                <div>
                  <ShieldCheck size={15} />
                  <div>
                    <strong>
                      Pending approval {deleteApproval.id} · backup_delete
                    </strong>
                    <p className="field-hint">
                      Payload: <span className="mono">{JSON.stringify(deleteApproval.payload)}</span>
                    </p>
                  </div>
                </div>
                <div className="approval-actions">
                  <button className="primary-button danger-button small-button" onClick={() => void executeDelete(true)} disabled={Boolean(deleteBusy)}>
                    {deleteBusy === 'delete' ? <Loader2 size={13} className="spin" /> : <Trash2 size={13} />} Approve &amp; delete
                  </button>
                  <button className="secondary-button small-button" onClick={() => void executeDelete(false)} disabled={Boolean(deleteBusy)}>
                    Delete with already-approved request
                  </button>
                  <button className="ghost-button small-button" onClick={() => setDeleteTarget(null)} disabled={Boolean(deleteBusy)}>
                    <X size={12} /> Dismiss
                  </button>
                </div>
              </div>
            )}
          </div>
        </Modal>
      )}

      <p className="workspace-safety-note">
        <HardDrive size={12} /> Backups stay on this device inside the local data directory. Download or copy archives separately if you need off-device
        copies; NEXUS never uploads them. <Database size={12} /> Restores are approval-gated and always create a safety backup first.
      </p>
    </section>
  )
}
