import { useRef, useState } from 'react'
import { pathFor } from '../app/routes'
import type { Route } from '../app/routes'
import { fetchAgencySource, formatDate, formatDateTime, formatNumber } from '../catalog'
import type { Agency, AgencyFetchResult, Catalog } from '../catalog'
import { Documents, SelectionPanel } from '../catalog/DetailPanels'
import { EmptyCatalog, State } from '../catalog/Status'
import { detailGrid, detailNote, headingActions } from '../catalog/styles'
import { FormationResults } from '../formations/FormationResults'
import { StatCard } from '../formations/StatCard'
import { Button } from '../ui/Button'
import { Spinner } from '../ui/Feedback'
import { PageHeading, SectionHeading } from '../ui/Headings'
import { Icon } from '../ui/Icon'
import { Back, External } from '../ui/Links'
import { actionClasses } from '../ui/styles'
import { AgencyLogo } from './AgencyLogo'
import { AgencyStatusBadges } from './AgencyStatusBadges'

type FetchUiState =
  | { phase: 'idle' }
  | { phase: 'loading' }
  | { phase: 'done'; result: AgencyFetchResult }
  | { phase: 'error'; message: string }

export function AgencyDetails({
  agency,
  data,
  location,
  setParams,
  onCatalogUpdate,
}: {
  agency: Agency
  data: Catalog
  location: Route
  setParams: (params: URLSearchParams) => void
  onCatalogUpdate: (next: Catalog) => void
}) {
  const [fetchState, setFetchState] = useState<FetchUiState>({ phase: 'idle' })
  const fetchInFlight = useRef(false)
  const rowsCount = data.coverage?.agencyCounts?.[agency.id]
    ?? data.formasi.filter((row) => row.agencyId === agency.id).length
  const sscasnRowCount = agency.sscasnRowCount ?? null
  const mergedRowCount = sscasnRowCount !== null && sscasnRowCount > rowsCount
    ? sscasnRowCount - rowsCount
    : 0
  const catalogVersion = data.coverage?.updatedAt || data.checkedAt || ''

  async function runFetch() {
    if (fetchInFlight.current) return
    fetchInFlight.current = true
    setFetchState({ phase: 'loading' })
    try {
      const result = await fetchAgencySource(agency.id)
      if (result.catalog) {
        onCatalogUpdate(result.catalog)
      }
      if (result.ok) {
        setFetchState({ phase: 'done', result })
      } else {
        setFetchState({ phase: 'error', message: result.message || result.error || 'Sumber gagal diambil.' })
      }
    } catch (error) {
      setFetchState({
        phase: 'error',
        message: error instanceof Error ? error.message : 'Layanan Scrapling belum tersedia.',
      })
    } finally {
      fetchInFlight.current = false
    }
  }

  return <>
    <Back to={pathFor('instansi')}>Semua instansi</Back>
    <PageHeading
      title={agency.name}
      description={agency.quota === null ? 'Data diperiksa ' + formatDate(agency.checkedAt) : formatNumber(agency.quota) + ' kebutuhan resmi · Diperiksa ' + formatDate(agency.checkedAt)}
      logo={<AgencyLogo agency={agency} size="heading" />}
    >
      <div className={headingActions}>
        <AgencyStatusBadges agency={agency} />
        <Button disabled={fetchState.phase === 'loading'} aria-busy={fetchState.phase === 'loading'} onClick={runFetch}>
          {fetchState.phase === 'loading' ? <Spinner /> : <Icon name="sync" />}{fetchState.phase === 'loading' ? 'Memeriksa sumber…' : 'Periksa sumber resmi'}
        </Button>
      </div>
    </PageHeading>
    <div aria-live="polite">
      {fetchState.phase === 'loading' && <State title="Mengambil data resmi melalui Scrapling…"><p>Memeriksa kanal resmi {agency.short} dan mengekstrak lampiran jika tersedia.</p></State>}
      {fetchState.phase === 'done' && (
        <State
          tone={fetchState.result.status === 'published' ? 'success' : 'warning'}
          title={fetchState.result.status === 'published' ? 'Sumber resmi sudah diperiksa' : 'Rincian instansi masih ditunggu'}
        >
          <p>
            {fetchState.result.message}
            {fetchState.result.formationsCount ? ` (${formatNumber(fetchState.result.formationsCount)} formasi diperbarui)` : ''}
            {fetchState.result.checkedAtIso ? ` · ${formatDateTime(fetchState.result.checkedAtIso)}` : ''}
          </p>
        </State>
      )}
      {fetchState.phase === 'error' && (
        <State tone="danger" title="Sumber instansi gagal diambil">
          <p>{fetchState.message}</p>
        </State>
      )}
      {fetchState.phase === 'idle' && agency.lastFetchNote && (
        <p className={`mb-3.5 ${detailNote}`}>{agency.lastFetchNote}</p>
      )}
    </div>
    {agency.educationNote && (
      <p className={`mb-3.5 ${detailNote}`}>
        <strong className="text-ink">Persyaratan &amp; kualifikasi:</strong> {agency.educationNote}
      </p>
    )}
    <section className="my-6" aria-labelledby="agency-formation-summary">
      <SectionHeading
        id="agency-formation-summary"
        title="Ringkasan formasi"
        description={sscasnRowCount !== null && agency.sscasnCheckedAt
          ? 'Sinkronisasi SSCASN terakhir · ' + formatDateTime(agency.sscasnCheckedAt)
          : undefined}
      />
      <dl className="grid grid-cols-2 gap-3 compact:gap-1.75">
        <StatCard label="Baris dari SSCASN" value={sscasnRowCount} icon="server" featured>
          <span className="text-label text-muted stacked:text-badge">
            {sscasnRowCount === null ? 'Tersedia setelah sinkronisasi' : 'Data mentah API SSCASN'}
          </span>
        </StatCard>
        <StatCard label="Entri dalam katalog" value={rowsCount} icon="list">
          <span className="text-label text-muted stacked:text-badge">
            {mergedRowCount > 0
              ? `${formatNumber(mergedRowCount)} baris identik digabung`
              : sscasnRowCount !== null && rowsCount > 0
                ? 'Semua entri sudah unik'
                : 'Baris yang ditampilkan di tabel'}
          </span>
        </StatCard>
      </dl>
      {sscasnRowCount !== null && (
        <p className={detailNote}>
          {mergedRowCount > 0
            ? `Anti-redundansi katalog menggabungkan ${formatNumber(mergedRowCount)} baris API SSCASN dengan jabatan, lokasi, dan pendidikan yang sama menjadi ${formatNumber(rowsCount)} entri.`
            : 'Pemeriksaan anti-redundansi memastikan tidak ada entri ganda pada jabatan, lokasi, dan pendidikan yang sama.'}
        </p>
      )}
    </section>
    <div className={detailGrid}><Documents agency={agency} /><SelectionPanel selection={agency.selection} url={agency.source} /></div>
    <div className="mt-6">
      <FormationResults
        agencies={data.agencies}
        fixedAgencyId={agency.id}
        catalogTotal={rowsCount}
        catalogVersion={catalogVersion}
        location={location}
        setParams={setParams}
        headingId="agency-formations"
        title="Formasi dalam katalog"
        empty={
          <EmptyCatalog title="Rincian formasi belum tersedia" description="Buka kanal instansi untuk melihat pengumuman terbaru.">
            <External className={actionClasses('quiet')} url={agency.url}>Buka kanal resmi {agency.short}</External>
          </EmptyCatalog>
        }
      />
    </div>
  </>
}
