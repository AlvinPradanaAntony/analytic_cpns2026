import { pathFor } from '../app/routes'
import { formatDate, formatNumber, unknown } from '../catalog'
import type { Catalog } from '../catalog'
import { Icon } from '../ui/Icon'
import { External } from '../ui/Links'
import { formationStatsGrid } from '../catalog/styles'
import { StatCard } from './StatCard'

const statLink = 'inline-flex min-h-touch w-fit items-center gap-1.25 text-label font-label text-accent hover:underline hover:underline-offset-4 stacked:text-badge'
const statDetail = 'inline-flex min-h-touch items-center text-label font-medium text-muted stacked:text-badge'

export function CatalogStats({ data, sscasnRowCount }: { data: Catalog; sscasnRowCount: number | null }) {
  if (!data.national) return null
  const sscasnAvailable = data.agencies.filter((agency) => agency.sscasnVisible === true).length
  const confirmed = data.coverage?.confirmedAgencies ?? data.agencies.length
  const formationsCount = data.coverage?.formationsCount ?? data.formasi.length
  const officialOnlyCount = data.coverage?.officialOnlyCount ?? data.formasi.filter((row) => row.verification?.status === 'official_only').length
  const sscasnCatalogCount = data.coverage?.sscasnCatalogCount ?? (formationsCount - officialOnlyCount)
  const derivedSscasnRows = data.agencies
    .filter((agency) => agency.sscasnVisible === true && agency.sscasnRowCount != null)
    .reduce((sum, agency) => sum + (agency.sscasnRowCount ?? 0), 0)
  const resolvedSscasnRowCount = sscasnRowCount ?? (sscasnAvailable > 0 && derivedSscasnRows > 0 ? derivedSscasnRows : null)
  return <section className="mt-7 mb-9 stacked:mt-5.25 stacked:mb-6.5" aria-labelledby="overview-title">
    <div className="mb-2.75 flex flex-wrap items-center justify-between gap-x-3.5 gap-y-1.5">
      <h2 className="font-display text-overview leading-heading font-bold tracking-overview" id="overview-title">Ringkasan katalog</h2>
      <p className="inline-flex items-center gap-1.5 text-caption text-muted"><Icon name="clock" size={15} /> Diperiksa {data.checkedAt ? formatDate(data.checkedAt) : unknown}</p>
    </div>
    <dl className={formationStatsGrid}>
      <StatCard label="Kuota nasional" value={data.national.quota} icon="briefcase" featured>
        <External className={statLink} url={data.national.source} iconSize={13}>Pengumuman pembukaan</External>
      </StatCard>
      <StatCard label="Instansi tersedia di SSCASN" value={sscasnAvailable} total={confirmed} icon="building">
        <a className={statLink} href={pathFor('sscasn')}>Lihat data SSCASN <Icon name="forward" size={13} /></a>
      </StatCard>
      <StatCard label="Baris dari SSCASN" value={resolvedSscasnRowCount} icon="server">
        <span className={statDetail}>Sebelum pengelompokan</span>
      </StatCard>
      <StatCard label="Formasi di katalog" value={formationsCount} icon="list">
        <span className={statDetail}>
          {officialOnlyCount > 0
            ? `${formatNumber(sscasnCatalogCount)} SSCASN · ${formatNumber(officialOnlyCount)} dokumen instansi`
            : 'Entri dari instansi dan SSCASN'}
        </span>
      </StatCard>
    </dl>
  </section>
}
