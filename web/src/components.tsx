import type { PropsWithChildren, ReactNode } from "react"
import { AlertCircle, LoaderCircle, SearchX } from "lucide-react"

export function PageHeader({
  eyebrow,
  title,
  description,
  actions,
}: {
  eyebrow?: string
  title: string
  description?: string
  actions?: ReactNode
}) {
  return (
    <header className="page-header">
      <div>
        {eyebrow && <div className="eyebrow">{eyebrow}</div>}
        <h1>{title}</h1>
        {description && <p>{description}</p>}
      </div>
      {actions && <div className="page-actions">{actions}</div>}
    </header>
  )
}

export function StatusBadge({ value }: { value: string }) {
  const tone = ["failed", "missing", "blocked", "contradicted", "challenged"].includes(value)
    ? "danger"
    : ["partial", "planning", "queued", "running", "warning"].includes(value)
      ? "warning"
      : ["supported", "completed", "active", "ready", "succeeded"].includes(value)
        ? "success"
        : "neutral"
  return <span className={`status-badge ${tone}`}>{value.replaceAll("_", " ")}</span>
}

export function EmptyState({
  title,
  detail,
  action,
}: {
  title: string
  detail: string
  action?: ReactNode
}) {
  return (
    <div className="empty-state">
      <SearchX size={22} aria-hidden="true" />
      <strong>{title}</strong>
      <p>{detail}</p>
      {action}
    </div>
  )
}

export function LoadingState({ label = "Loading research state" }: { label?: string }) {
  return (
    <div className="loading-state" role="status">
      <LoaderCircle className="spin" size={18} aria-hidden="true" />
      {label}
    </div>
  )
}

export function ErrorState({ error, retry }: { error: Error; retry?: () => void }) {
  return (
    <div className="error-state" role="alert">
      <AlertCircle size={20} aria-hidden="true" />
      <div>
        <strong>Could not load this research state</strong>
        <p>{error.message}</p>
        {retry && (
          <button className="button secondary" onClick={retry}>
            Try again
          </button>
        )}
      </div>
    </div>
  )
}

export function Panel({
  title,
  subtitle,
  children,
  className = "",
}: PropsWithChildren<{ title?: string; subtitle?: string; className?: string }>) {
  return (
    <section className={`panel ${className}`}>
      {(title || subtitle) && (
        <header className="panel-header">
          {title && <h2>{title}</h2>}
          {subtitle && <p>{subtitle}</p>}
        </header>
      )}
      {children}
    </section>
  )
}

export function WarningList({ warnings }: { warnings: Array<string | { message: string }> }) {
  if (!warnings.length) return null
  return (
    <div className="warning-list">
      {warnings.map((warning, index) => (
        <div className="warning-item" key={`${typeof warning === "string" ? warning : warning.message}-${index}`}>
          <AlertCircle size={15} aria-hidden="true" />
          <span>{typeof warning === "string" ? warning : warning.message}</span>
        </div>
      ))}
    </div>
  )
}
