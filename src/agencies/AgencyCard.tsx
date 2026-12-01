import { pathFor } from '../app/routes'
import { formatNumber } from '../catalog'
import type { Agency } from '../catalog'
import { Icon } from '../ui/Icon'
import { controlMotion, panelSurface } from '../ui/styles'
import { AgencyLogo } from './AgencyLogo'
import { AgencyStatusBadges } from './AgencyStatusBadges'

export function AgencyCard({ agency }: { agency: Agency }) {
  return <a className={`${panelSurface} grid h-full grid-cols-agency-row items-center gap-x-3.25 gap-y-1 p-3.25 hover:border-control-border hover:bg-agency-hover motion-safe:transition-colors compact:gap-x-2.5 compact:p-3 ${controlMotion}`}
    href={pathFor('instansi/' + encodeURIComponent(agency.id))}>
    <AgencyLogo agency={agency} className="col-start-1 row-span-3 row-start-1" />
    <span className="col-start-2 row-start-1 min-w-0 wrap-anywhere">
      <strong className="block">{agency.name}</strong><span className="block text-caption text-muted">{agency.group} · {agency.short}</span>
    </span>
    <AgencyStatusBadges agency={agency} className="col-start-2 row-start-2" />
    <span className="col-start-2 row-start-3 text-caption text-muted wrap-anywhere tabular-nums">{agency.quota === null ? 'Kuota belum terverifikasi' : formatNumber(agency.quota) + ' kebutuhan resmi'}</span>
    <Icon className="col-start-3 row-span-3 row-start-1 text-accent" name="right" size={18} />
  </a>
}
