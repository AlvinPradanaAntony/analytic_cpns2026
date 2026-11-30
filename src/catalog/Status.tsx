import type { ReactNode } from 'react'
import { Icon } from '../ui/Icon'
import { EmptyState } from '../ui/Feedback'
import { Panel } from '../ui/Panel'
import { statusIcon } from './styles'

const feedbackTones = {
  neutral: 'border-line bg-surface',
  success: 'mb-4 border-success-border bg-success',
  warning: 'mb-4 border-warning-border bg-warning',
  danger: 'mb-4 border-danger-border bg-danger-surface text-danger',
}

export function State({ title, children, tone = 'neutral', className = '' }: {
  title: string; children?: ReactNode; tone?: keyof typeof feedbackTones; className?: string
}) {
  return <div className={`flex min-w-0 items-start gap-3 rounded-panel border p-3.75 text-note ${feedbackTones[tone]} ${className}`} role="status">
    <span className={statusIcon}><Icon name="info" /></span>
    <div><strong>{title}</strong>{children && <div className="mt-1 text-muted">{children}</div>}</div>
  </div>
}

export function EmptyCatalog({ title, description, className = '', children }: { title: string; description: string; className?: string; children?: ReactNode }) {
  return <Panel className={className}><EmptyState title={title} description={description}>{children}</EmptyState></Panel>
}
