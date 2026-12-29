import { ReactNode } from 'react'
import { AlertTriangle, Inbox, Loader2, RefreshCw, X } from 'lucide-react'
import type { ProjectRecord } from '../services/projects'

export function PageHeader({
  icon,
  kicker = 'NEXUS WORKSPACE',
  title,
  description,
  actions,
}: {
  icon: ReactNode
  kicker?: string
  title: string
  description: string
  actions?: ReactNode
}) {
  return (
    <div className="page-heading">
      <span className="page-icon">{icon}</span>
      <div className="page-heading-copy">
        <p className="section-kicker">{kicker}</p>
        <h1>{title}</h1>
        <p>{description}</p>
      </div>
      {actions && <div className="page-heading-actions">{actions}</div>}
    </div>
  )
}

export function StateBadge({ state }: { state: string }) {
  const upper = (state || 'UNKNOWN').toUpperCase()
  const kind = upper.includes('BLOCKED')
    ? 'blocked'
    : upper.includes('NOT IMPLEMENTED')
      ? 'missing'
      : upper.includes('UNVERIFIED')
        ? 'unverified'
        : upper.includes('PARTIAL')
          ? 'partial'
          : upper.includes('VERIFIED')
            ? 'verified'
            : upper.includes('IMPLEMENTED') || upper.includes('AVAILABLE')
              ? 'implemented'
              : 'neutral'
  return <span className={`badge badge-${kind}`}>{upper}</span>
}

export function StatusBadge({ status }: { status: string }) {
  const lowered = status.toLowerCase()
  const kind = ['completed', 'complete', 'ready', 'connected', 'approved', 'applied', 'ok', 'success', 'available', 'allow', 'active', 'enabled'].includes(lowered)
    ? 'verified'
    : ['failed', 'error', 'denied', 'rejected', 'blocked', 'conflict', 'unavailable', 'deny', 'disabled'].includes(lowered)
      ? 'blocked'
      : ['queued', 'running', 'pending', 'streaming', 'awaiting_approval', 'creating', 'checking'].includes(lowered)
        ? 'unverified'
        : 'neutral'
  return <span className={`badge badge-${kind}`}>{(status || 'unknown').toUpperCase()}</span>
}

export function Notice({
  kind = 'info',
  children,
}: {
  kind?: 'info' | 'ok' | 'warn' | 'error'
  children: ReactNode
}) {
  return (
    <div className={`notice notice-${kind}`} role={kind === 'error' ? 'alert' : 'status'}>
      {children}
    </div>
  )
}

export function ErrorNotice({ message, onRetry }: { message: string; onRetry?: () => void }) {
  if (!message) return null
  return (
    <div className="notice notice-error" role="alert">
      <AlertTriangle size={15} />
      <span>{message}</span>
      {onRetry && (
        <button className="ghost-button small-button" onClick={onRetry}>
          <RefreshCw size={12} /> Retry
        </button>
      )}
    </div>
  )
}

export function LoadingBlock({ label = 'Loading…' }: { label?: string }) {
  return (
    <div className="loading-block">
      <Loader2 size={16} className="spin" /> {label}
    </div>
  )
}

export function EmptyState({
  icon,
  title,
  children,
  action,
}: {
  icon?: ReactNode
  title: string
  children?: ReactNode
  action?: ReactNode
}) {
  return (
    <div className="empty-state">
      <span className="empty-icon">{icon ?? <Inbox size={20} />}</span>
      <h3>{title}</h3>
      {children && <p>{children}</p>}
      {action && <div className="empty-action">{action}</div>}
    </div>
  )
}

export function Modal({
  title,
  subtitle,
  onClose,
  children,
  footer,
  wide = false,
}: {
  title: string
  subtitle?: string
  onClose: () => void
  children: ReactNode
  footer?: ReactNode
  wide?: boolean
}) {
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className={`modal-panel ${wide ? 'modal-wide' : ''}`}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        onClick={event => event.stopPropagation()}
      >
        <div className="modal-head">
          <div>
            <h2>{title}</h2>
            {subtitle && <p>{subtitle}</p>}
          </div>
          <button className="icon-button" onClick={onClose} aria-label="Close dialog">
            <X size={17} />
          </button>
        </div>
        <div className="modal-body">{children}</div>
        {footer && <div className="modal-foot">{footer}</div>}
      </div>
    </div>
  )
}

export function JsonView({ value, maxHeight }: { value: unknown; maxHeight?: number }) {
  let text: string
  try {
    text = JSON.stringify(value, null, 2)
  } catch {
    text = String(value)
  }
  return (
    <pre className="code-block json-view" style={maxHeight ? { maxHeight } : undefined}>
      {text}
    </pre>
  )
}

export function ProjectSelect({
  projects,
  value,
  onChange,
  label = 'Project',
  allowAll = false,
  allowNone = false,
  id,
}: {
  projects: ProjectRecord[]
  value: string
  onChange: (value: string) => void
  label?: string
  allowAll?: boolean
  allowNone?: boolean
  id?: string
}) {
  return (
    <label className="form-field">
      <span>{label}</span>
      <select id={id} className="select" value={value} onChange={event => onChange(event.target.value)}>
        {allowAll && <option value="">All projects</option>}
        {allowNone && <option value="">No project (chat only)</option>}
        {!allowAll && !allowNone && <option value="">Select a project…</option>}
        {projects.map(project => (
          <option key={project.id} value={project.id}>
            {project.name}
          </option>
        ))}
      </select>
    </label>
  )
}

export function Section({
  title,
  description,
  actions,
  children,
}: {
  title: string
  description?: string
  actions?: ReactNode
  children: ReactNode
}) {
  return (
    <section className="panel">
      <div className="panel-head">
        <div>
          <h2>{title}</h2>
          {description && <p>{description}</p>}
        </div>
        {actions && <div className="panel-actions">{actions}</div>}
      </div>
      <div className="panel-body">{children}</div>
    </section>
  )
}

export function KeyValue({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="kv-row">
      <span>{label}</span>
      <strong>{children}</strong>
    </div>
  )
}

export function Checkbox({
  checked,
  onChange,
  label,
  disabled = false,
}: {
  checked: boolean
  onChange: (value: boolean) => void
  label: string
  disabled?: boolean
}) {
  return (
    <label className={`checkbox-row ${disabled ? 'is-disabled' : ''}`}>
      <input type="checkbox" checked={checked} disabled={disabled} onChange={event => onChange(event.target.checked)} />
      <span>{label}</span>
    </label>
  )
}

export type { ProjectRecord }
