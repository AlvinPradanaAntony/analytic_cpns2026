import type { ComponentProps, ReactNode } from 'react'
import { formatNumber } from '../catalog'
import { CountUp } from '../ui/CountUp'
import { Icon } from '../ui/Icon'

export function StatCard({ label, value, total, icon, featured = false, compact = false, children }: {
  label: string; value: number | null; total?: number; icon: ComponentProps<typeof Icon>['name']; featured?: boolean; compact?: boolean; children: ReactNode
}) {
  const tone = featured ? 'before:border-featured-border before:bg-featured' : 'before:border-line before:bg-surface'
  return <div className={`relative isolate flex min-h-33 min-w-0 flex-col items-start justify-center pt-4 pr-17 pb-2.5 pl-4.75 before:absolute before:inset-0 before:-z-1 before:rounded-panel before:border filters-stacked:pr-12 stacked:min-h-0 stacked:px-3 stacked:pt-3 stacked:pb-2 ${compact ? 'tablet:min-h-26' : ''} ${tone}`}>
    <dt className="text-caption font-bold text-muted">{label}</dt>
    <dd className={`mt-1 max-w-full font-display text-stat leading-none font-emphasis tracking-stat wrap-anywhere tabular-nums ${compact ? 'tablet:text-stat-dense' : 'compact:text-stat-compact'}`}>
      {value === null
        ? <span className="text-panel-title leading-tight">Belum tersedia</span>
        : <>
          <CountUp value={value} format={formatNumber} />
          {total !== undefined && <> <small className="inline-block text-stat-total font-label text-muted">/ {formatNumber(total)}</small></>}
        </>}
    </dd>
    <dd className="max-w-full wrap-anywhere stacked:pr-5">{children}
      <span className="pointer-events-none absolute right-0 bottom-0 grid h-12.25 w-13.75 place-items-center rounded-tl-2xl bg-background text-accent shadow-kpi-notch before:absolute before:-top-3.75 before:right-0 before:size-3.75 before:rounded-br-full before:shadow-kpi-corner after:absolute after:bottom-0 after:-left-3.75 after:size-3.75 after:rounded-br-full after:shadow-kpi-corner filters-stacked:h-9.5 filters-stacked:w-10 filters-stacked:rounded-tl-xl stacked:h-7.75 stacked:w-7.25" aria-hidden="true">
        <Icon name={icon} className="size-5.25 filters-stacked:size-4.25 stacked:size-3.75" />
      </span>
    </dd>
  </div>
}
