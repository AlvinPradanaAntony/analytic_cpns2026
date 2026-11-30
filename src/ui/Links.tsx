import type { ReactNode } from 'react'
import { sourceHref } from '../catalog'
import { Icon } from './Icon'

export function External({ url, page, children, className, iconSize = 15 }: { url: string; page?: number | null; children: ReactNode; className?: string; iconSize?: number }) {
  const href = sourceHref(url, page)
  if (!href) return <span>{children}</span>
  return <a className={className} href={href} target="_blank" rel="noopener noreferrer">
    {children}<Icon name="external" size={iconSize} />
  </a>
}

export function Back({ to, children }: { to: string; children: ReactNode }) {
  return <a className="inline-flex min-h-touch items-center gap-1.75 text-control font-bold text-accent hover:underline hover:underline-offset-4" href={to}>
    <Icon name="back" size={17} />{children}
  </a>
}
