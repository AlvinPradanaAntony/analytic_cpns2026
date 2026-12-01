import type { ReactNode } from 'react'
import { displayHeading } from './styles'

export function SectionHeading({ id, title, description, children }: {
  id?: string; title: string; description?: ReactNode; children?: ReactNode
}) {
  return <div className="mb-3.5 flex flex-wrap items-start justify-between gap-x-4 gap-y-2.25">
    <div className="min-w-0 flex-[1_1_13rem]">
      <h2 className={`${displayHeading} text-section`} id={id} tabIndex={id ? -1 : undefined}>{title}</h2>
      {description && <p className="mt-1.25 text-note text-muted">{description}</p>}
    </div>
    {children}
  </div>
}

export function PageHeading({ title, description, children, logo }: { title: string; description: string; children?: ReactNode; logo?: ReactNode }) {
  return <div className="mt-2.25 mb-5.5 flex flex-wrap items-center justify-between gap-4.25 rounded-heading border border-line bg-tint p-heading-inset compact:mb-4 compact:gap-3">
    <div className="flex min-w-0 items-center gap-3.5 compact:gap-2.5">
      {logo}
      <div className="min-w-0">
        <h1 className={`${displayHeading} max-w-page-title text-page-title wrap-anywhere`}>{title}</h1>
        <p className="mt-2.25 max-w-page-copy text-muted">{description}</p>
      </div>
    </div>
    {children}
  </div>
}
