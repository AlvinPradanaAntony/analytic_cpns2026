import type { ReactNode } from 'react'

const pillTones = {
  neutral: 'bg-neutral text-on-neutral',
  success: 'bg-success text-on-success',
  warning: 'bg-warning text-on-warning',
} as const

export function Pill({ children, tone = 'neutral', className = '' }: {
  children: ReactNode
  tone?: keyof typeof pillTones
  className?: string
}) {
  return <span className={`inline-flex max-w-full items-center gap-1 rounded-full px-2 py-1 text-badge leading-data font-bold wrap-anywhere ${pillTones[tone]} ${className}`}>{children}</span>
}
