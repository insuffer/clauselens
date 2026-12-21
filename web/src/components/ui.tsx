import type { ReactNode } from 'react'
import { AlertTriangle, Loader2 } from 'lucide-react'
import type { RiskLevel, TaskStatus } from '../types'

export const RISK_LABELS: Record<RiskLevel, string> = {
  high: '高风险',
  medium: '中风险',
  low: '低风险',
}

export const STATUS_LABELS: Record<TaskStatus, string> = {
  completed: '已完成',
  reviewing: '审查中',
  pending: '待审查',
}

export function RiskPill({ level, className = '' }: { level: RiskLevel; className?: string }) {
  return (
    <span className={`risk-pill risk-${level} ${className}`.trim()}>
      <i aria-hidden="true" />
      {RISK_LABELS[level] || level}
    </span>
  )
}

export function StatusBadge({ status, className = '' }: { status: TaskStatus; className?: string }) {
  return (
    <span className={`status-badge status-${status} ${className}`.trim()}>
      <i aria-hidden="true" />
      {STATUS_LABELS[status] || status}
    </span>
  )
}

export function Spinner({ size = 18, className = '' }: { size?: number; className?: string }) {
  return <Loader2 size={size} className={`spin ${className}`.trim()} aria-hidden="true" />
}

export function PageHeader({
  title,
  subtitle,
  actions,
  eyebrow,
}: {
  title: string
  subtitle?: ReactNode
  actions?: ReactNode
  eyebrow?: ReactNode
}) {
  return (
    <header className="page-head">
      <div className="page-head-text">
        {eyebrow && <div className="page-eyebrow">{eyebrow}</div>}
        <h1>{title}</h1>
        {subtitle && <p>{subtitle}</p>}
      </div>
      {actions && <div className="head-actions">{actions}</div>}
    </header>
  )
}

export function EmptyState({
  icon,
  title,
  description,
  action,
}: {
  icon?: ReactNode
  title: string
  description?: string
  action?: ReactNode
}) {
  return (
    <div className="empty-state">
      <div className="empty-icon">{icon || <AlertTriangle size={24} />}</div>
      <h3>{title}</h3>
      {description && <p>{description}</p>}
      {action}
    </div>
  )
}

export function Toggle({
  checked,
  onChange,
  disabled = false,
  label,
}: {
  checked: boolean
  onChange: (value: boolean) => void
  disabled?: boolean
  label?: string
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      className={`toggle ${checked ? 'is-on' : ''}`}
      onClick={() => onChange(!checked)}
    >
      <span />
    </button>
  )
}
