import { useMemo, useState } from 'react'
import { focusResults } from '../app/routes'
import { formatDate, formatNumber, normalize, unknown } from '../catalog'
import type { Catalog } from '../catalog'
import { pageFor } from '../catalog/pagination'
import { EmptyCatalog } from '../catalog/Status'
import { Button } from '../ui/Button'
import { ComboBox } from '../ui/ComboBox'
import { PageHeading } from '../ui/Headings'
import { Pagination } from '../ui/Pagination'
import { Panel } from '../ui/Panel'
import { SearchField } from '../ui/SearchField'
import { toolbarColumns } from '../ui/styles'
import { AgencyCard } from './AgencyCard'
import { hasOfficialAnnouncement } from './announcement'

const agencyStatuses = [
  { value: 'published', label: 'Diumumkan di kanal resmi' },
  { value: 'pending', label: 'Pengumuman belum terverifikasi' },
]

export function AgencyDirectory({ data }: { data: Catalog }) {
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState('')
  const [requestedPage, setPage] = useState(1)
  const results = useMemo(() => data.agencies.filter((agency) =>
    (!status || hasOfficialAnnouncement(agency) === (status === 'published')) && normalize(agency.name + ' ' + agency.short).includes(normalize(query)))
    .sort((a, b) => a.name.localeCompare(b.name, 'id')), [data.agencies, query, status])
  const { count, page, offset, visible } = pageFor(results, requestedPage)
  const published = data.agencies.filter(hasOfficialAnnouncement).length
  return <>
    <PageHeading title="Direktori instansi" description={'Telusuri kanal, pengumuman, dan rincian formasi dari ' + formatNumber(data.agencies.length) + ' instansi di katalog.'} />
    <Panel className={`${toolbarColumns} px-4.5 py-3.75`} role="search" aria-label="Cari instansi">
      <SearchField id="agency-search" label="Nama instansi" placeholder="Contoh: BPK" value={query} onChange={(value) => { setQuery(value); setPage(1) }} />
      <ComboBox label="Status pengumuman" all="Semua status" options={agencyStatuses} value={status} onChange={(value) => { setStatus(value); setPage(1) }} />
    </Panel>
    <div className="mt-4 mb-2.5 flex flex-wrap justify-between gap-x-3.5 gap-y-1.5 text-control text-muted" id="directory-results" tabIndex={-1}>
      <span className="tabular-nums" role="status"><strong className="text-ink">{formatNumber(results.length)} instansi ditemukan</strong> · {formatNumber(published)} diumumkan di kanal resmi</span>
      <span>Diperiksa {data.checkedAt ? formatDate(data.checkedAt) : unknown}</span>
    </div>
    {results.length === 0 ? <EmptyCatalog title="Instansi tidak ditemukan" description="Periksa nama, singkatan, atau status pengumuman yang dipilih.">
      <Button onClick={() => { setQuery(''); setStatus(''); setPage(1); focusResults('agency-search') }}>Reset pencarian</Button>
    </EmptyCatalog> : <>
      <ul className="grid grid-cols-2 gap-3 stacked:grid-cols-1" role="list">{visible.map((agency) => <li key={agency.id}>
        <AgencyCard agency={agency} />
      </li>)}</ul>
      <Pagination page={page} pageCount={count} from={offset + 1} to={offset + visible.length} total={results.length}
        onChange={(next) => { setPage(next); focusResults('directory-results') }} />
    </>}
  </>
}
