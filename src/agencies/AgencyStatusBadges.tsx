import type { Agency } from '../catalog'
import { SelectionBadges, StatusBadge } from '../ui/VerificationBadge'
import { hasOfficialAnnouncement } from './announcement'

export function AgencyStatusBadges({ agency, className = '' }: { agency: Agency; className?: string }) {
  return <span className={`flex min-w-0 max-w-full flex-wrap items-center gap-1.5 ${className}`}>
    {hasOfficialAnnouncement(agency)
      ? <StatusBadge tone="success" icon="fileCheck" label="Diumumkan di kanal resmi" />
      : <StatusBadge tone="warning" icon="clock" label="Pengumuman instansi belum terverifikasi" />}
    {agency.sscasnVisible === true
      ? <StatusBadge tone="success" icon="shieldCheck" label="Aktif di SSCASN" />
      : <StatusBadge icon="server" label={agency.sscasnVisible === false ? 'Belum tampil di SSCASN' : 'Status SSCASN belum terverifikasi'} />}
    <SelectionBadges selection={agency.selection} />
  </span>
}
