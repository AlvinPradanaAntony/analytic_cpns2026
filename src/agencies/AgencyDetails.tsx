import { useRef, useState } from 'react'
import { pathFor } from '../app/routes'
import type { Route } from '../app/routes'
import { fetchAgencySource, formatDate, formatDateTime, formatNumber } from '../catalog'
import type { Agency, AgencyFetchResult, Catalog } from '../catalog'
import { Documents, RequirementsPanel, SelectionPanel } from '../catalog/DetailPanels'
import { EmptyCatalog, State } from '../catalog/Status'
import { detailGrid, headingActions } from '../catalog/styles'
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
  const fetchResult = fetchState.phase === 'done' ? fetchState.result : null
  const fetchSummary = fetchResult && [
    /^Diekstrak\b/i.test(fetchResult.message ?? '') ? '' : fetchResult.message,
    fetchResult.formationsCount ? `${formatNumber(fetchResult.formationsCount)} formasi diperbarui` : '',
    fetchResult.checkedAtIso ? formatDateTime(fetchResult.checkedAtIso) : '',
  ].filter(Boolean).join(' · ')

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
      {fetchState.phase === 'loading' && <State title="Memeriksa sumber resmi…"><p>Kanal resmi dan lampiran {agency.short} sedang diperiksa.</p></State>}
      {fetchResult && (
        <State
          tone={fetchResult.status === 'published' ? 'success' : 'warning'}
          title={fetchResult.status === 'published' ? 'Sumber resmi sudah diperiksa' : 'Rincian instansi masih ditunggu'}
        >
          {fetchSummary && <p>{fetchSummary}</p>}
        </State>
      )}
      {fetchState.phase === 'error' && (
        <State tone="danger" title="Sumber instansi gagal diambil">
          <p>{fetchState.message}</p>
        </State>
      )}
    </div>
    <RequirementsPanel agency={agency} />
    <section className="my-6" aria-labelledby="agency-formation-summary">
      <SectionHeading
        id="agency-formation-summary"
        title="Ringkasan formasi"
        description={sscasnRowCount !== null && agency.sscasnCheckedAt
          ? 'Sinkronisasi SSCASN terakhir · ' + formatDateTime(agency.sscasnCheckedAt)
          : undefined}
      />
      <dl className="grid grid-cols-2 gap-3 compact:gap-1.75">
        <StatCard label="Baris dari SSCASN" value={sscasnRowCount} icon="server" featured compact>
          <span className="text-label text-muted stacked:text-badge">
            {sscasnRowCount === null ? 'Tersedia setelah sinkronisasi' : 'Data mentah API SSCASN'}
          </span>
        </StatCard>
        <StatCard label="Entri dalam katalog" value={rowsCount} icon="list" compact>
          <span className="text-label text-muted stacked:text-badge">
            {mergedRowCount > 0
              ? `${formatNumber(mergedRowCount)} baris serupa digabung`
              : 'Ditampilkan di tabel formasi'}
          </span>
        </StatCard>
      </dl>
    </section>
    <div className={detailGrid}><Documents agency={agency} showSourceNote /><SelectionPanel selection={agency.selection} url={agency.source} /></div>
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
