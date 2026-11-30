import type { ComponentProps, ReactNode } from 'react'
import { formatNumber } from '../catalog'
import { CountUp } from '../ui/CountUp'
import { Icon } from '../ui/Icon'

export function StatCard({ label, value, total, icon, featured = false, children }: {
  label: string; value: number | null; total?: number; icon: ComponentProps<typeof Icon>['name']; featured?: boolean; children: ReactNode
}) {
  const tone = featured ? 'before:border-featured-border before:bg-featured compact:min-h-26' : 'before:border-line before:bg-surface'
  return <div className={`relative isolate flex min-h-33 min-w-0 flex-col items-start justify-center pt-4 pr-17 pb-2.5 pl-4.75 before:absolute before:inset-0 before:-z-1 before:rounded-panel before:border filters-stacked:pr-12 stacked:min-h-29.75 stacked:pt-2.75 stacked:pr-7.5 stacked:pb-1.75 stacked:pl-2.5 compact:pl-3 narrow:pr-6.25 ${tone}`}>
    <dt className="text-caption font-bold text-muted stacked:text-badge">{label}</dt>
    <dd className="mt-1 font-display text-stat leading-none font-emphasis tracking-stat tabular-nums narrow:text-stat-narrow">
      {value === null
        ? <span className="text-panel-title leading-tight">Belum tersedia</span>
        : <>
          <CountUp value={value} format={formatNumber} />
          {total !== undefined && <small className="text-stat-total font-label whitespace-nowrap text-muted"> / {formatNumber(total)}</small>}
        </>}
    </dd>
    <dd>{children}
      <span className="absolute right-0 bottom-0 grid h-12.25 w-13.75 place-items-center rounded-tl-2xl bg-background text-accent shadow-kpi-notch before:pointer-events-none before:absolute before:-top-3.75 before:right-0 before:size-3.75 before:rounded-br-full before:shadow-kpi-corner after:pointer-events-none after:absolute after:bottom-0 after:-left-3.75 after:size-3.75 after:rounded-br-full after:shadow-kpi-corner filters-stacked:h-9.5 filters-stacked:w-10 filters-stacked:rounded-tl-xl stacked:h-7.75 stacked:w-7.25">
        <Icon name={icon} className="size-5.25 filters-stacked:size-4.25 stacked:size-3.75" />
      </span>
    </dd>
  </div>
}
