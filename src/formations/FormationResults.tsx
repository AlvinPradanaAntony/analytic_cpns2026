import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useReducedMotion } from 'motion/react'
import * as m from 'motion/react-m'
import { detailLink, focusResults } from '../app/routes'
import type { Route } from '../app/routes'
import { useDebouncedValue } from '../app/useDebouncedValue'
import { additionalSelectionLabel, formatNumber, loadFormationFacets, loadFormationsPage, selectionModeLabels } from '../catalog'
import type { Agency, FormationFacets, FormationPage } from '../catalog'
import { resultsToolbar } from '../catalog/styles'
import { Button } from '../ui/Button'
import { ComboBox } from '../ui/ComboBox'
import { EmptyState } from '../ui/Feedback'
import { SectionHeading } from '../ui/Headings'
import { Icon } from '../ui/Icon'
import { Pagination } from '../ui/Pagination'
import { Panel } from '../ui/Panel'
import { TableSkeleton } from '../ui/TableSkeleton'
import { controlMotion, motionDuration } from '../ui/styles'
import { FormationTable } from './FormationTable'

const PAGE_SIZE = 12
const toOptions = (items: readonly string[]) => items.map((value) => ({ value, label: value }))
const selectionOptions = [
  { value: 'full_cat', label: selectionModeLabels.full_cat },
  { value: 'cat_non_cat', label: selectionModeLabels.cat_non_cat },
  { value: 'skb_tambahan', label: 'Dengan ' + additionalSelectionLabel },
]

export function FormationResults({
  agencies,
  agencyIds,
  fixedAgencyId,
  catalogTotal,
  catalogVersion,
  location,
  setParams,
  headingId = 'result-heading',
  title,
  description,
  empty,
}: {
  agencies: readonly Pick<Agency, 'id' | 'short'>[]
  agencyIds?: readonly string[]
  fixedAgencyId?: string
  catalogTotal: number
  catalogVersion: string
  location: Route
  setParams: (params: URLSearchParams) => void
  headingId?: string
  title: string
  description?: string
  empty: ReactNode
}) {
  const { params } = location
  const [filtersOpen, setFiltersOpen] = useState(() =>
    ['lokasi', 'jenis', 'jenjang', 'jurusan'].some((key) => params.has(key))
    || (!fixedAgencyId && (params.has('instansi') || params.has('tahapan'))),
  )
  const searchId = fixedAgencyId ? headingId + '-search' : 'job-search'
  const emptyAgency = Boolean(fixedAgencyId) && catalogTotal === 0
  const reduced = useReducedMotion()

  const urlJabatan = params.get('jabatan') || ''
  const [searchInput, setSearchInput] = useState(urlJabatan)
  const lastAppliedJabatan = useRef(urlJabatan)
  const debouncedSearch = useDebouncedValue(searchInput, 320)

  const [facets, setFacets] = useState<FormationFacets>({
    titles: [],
    locations: [],
    types: [],
    degrees: [],
    allMajors: [],
    majorsByDegree: {},
  })
  const [pageState, setPageState] = useState<{
    key: string
    data: FormationPage | null
    error: boolean
  }>({ key: '', data: null, error: false })
  const [retryTick, setRetryTick] = useState(0)

  const agencyIdsKey = agencyIds ? agencyIds.join(',') : ''
  const stableAgencyIds = useMemo(
    () => (agencyIds ? [...agencyIds] : undefined),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [agencyIdsKey],
  )

  useEffect(() => {
    if (urlJabatan !== lastAppliedJabatan.current) {
      lastAppliedJabatan.current = urlJabatan
      setSearchInput(urlJabatan)
    }
  }, [urlJabatan])

  const setFilter = useCallback((key: string, value: string) => {
    const next = new URLSearchParams(params)
    if ((next.get(key) || '') === value) return
    next.delete('halaman')
    if (value) next.set(key, value)
    else next.delete(key)
    if (key === 'jabatan') {
      lastAppliedJabatan.current = value
    }
    const major = next.get('jurusan')
    if (key === 'jenjang' && value && major) {
      const allowedMajors = facets.majorsByDegree[value]
      if (allowedMajors && !allowedMajors.includes(major)) {
        next.delete('jurusan')
      }
    }
    setParams(next)
  }, [facets.majorsByDegree, params, setParams])

  useEffect(() => {
    if (debouncedSearch === searchInput && debouncedSearch !== urlJabatan) {
      setFilter('jabatan', debouncedSearch)
    }
  }, [debouncedSearch, searchInput, setFilter, urlJabatan])

  useEffect(() => {
    if (emptyAgency) return
    let active = true
    loadFormationFacets({ instansi: fixedAgencyId, agencyIds: stableAgencyIds })
      .then((result) => {
        if (active) setFacets(result)
      })
      .catch(() => {
        // Ignore transient facets failures; table queries still work
      })
    return () => {
      active = false
    }
  }, [catalogVersion, emptyAgency, fixedAgencyId, stableAgencyIds])

  const requestedPage = Number(params.get('halaman')) || 1
  const instansi = fixedAgencyId ?? (params.get('instansi') || '')
  const lokasi = params.get('lokasi') || ''
  const jenis = params.get('jenis') || ''
  const jenjang = params.get('jenjang') || ''
  const jurusan = params.get('jurusan') || ''
  const tahapan = fixedAgencyId ? '' : (selectionOptions.find(({ value }) => value === params.get('tahapan'))?.value ?? '')
  const queryKey = `${requestedPage}|${urlJabatan}|${instansi}|${agencyIdsKey}|${lokasi}|${jenis}|${jenjang}|${jurusan}|${tahapan}|${catalogVersion}|${retryTick}`

  useEffect(() => {
    if (emptyAgency) return
    let active = true
    loadFormationsPage({
      page: requestedPage,
      limit: PAGE_SIZE,
      jabatan: urlJabatan,
      instansi,
      agencyIds: stableAgencyIds,
      lokasi,
      jenis,
      jenjang,
      jurusan,
      tahapan,
    })
      .then((result) => {
        if (active) {
          setPageState({ key: queryKey, data: result, error: false })
        }
      })
      .catch(() => {
        if (active) {
          setPageState((prev) => ({ key: queryKey, data: prev.data, error: true }))
        }
      })
    return () => {
      active = false
    }
  }, [catalogVersion, emptyAgency, instansi, jenis, jenjang, jurusan, lokasi, queryKey, requestedPage, retryTick, stableAgencyIds, tahapan, urlJabatan])

  const loadingPage = pageState.key !== queryKey
  const pageData = pageState.data
  const pageError = pageState.key === queryKey && pageState.error

  const titles = useMemo(() => toOptions(facets.titles), [facets.titles])
  const majors = useMemo(() => {
    const list = jenjang ? (facets.majorsByDegree[jenjang] ?? []) : facets.allMajors
    return toOptions(list)
  }, [facets.allMajors, facets.majorsByDegree, jenjang])

  const filters = useMemo(() => [
    ['instansi', 'Instansi', 'Semua instansi', agencies.map((agency) => ({ value: agency.id, label: agency.short })).sort((a, b) => a.label.localeCompare(b.label, 'id'))],
    ['lokasi', 'Penempatan', 'Semua penempatan', toOptions(facets.locations)],
    ['jenis', 'Jenis kebutuhan', 'Semua jenis', toOptions(facets.types)],
    ['jenjang', 'Jenjang pendidikan', 'Semua jenjang', toOptions(facets.degrees)],
  ] as const, [agencies, facets.degrees, facets.locations, facets.types])

  const fields = ([
    ...filters,
    ['jurusan', 'Jurusan', 'Semua jurusan', majors],
    ['tahapan', 'Tahapan seleksi', 'Semua tahapan', selectionOptions],
  ] as const).filter(([key]) => !fixedAgencyId || (key !== 'instansi' && key !== 'tahapan'))
  const active = ([['jabatan', 'Nama jabatan', '', titles], ...fields] as const).flatMap(([key, label, , options]) => {
    const value = key === 'tahapan' ? tahapan : params.get(key)
    return value ? [{ key, label, value: options.find((option) => option.value === value)?.label ?? value }] : []
  })
  const detailFilterCount = active.filter(({ key }) => key !== 'jabatan').length

  function changePage(nextPage: number) {
    const next = new URLSearchParams(params)
    if (nextPage === 1) next.delete('halaman')
    else next.set('halaman', String(nextPage))
    setParams(next)
    focusResults(headingId)
  }

  function reset() {
    lastAppliedJabatan.current = ''
    setSearchInput('')
    setParams(new URLSearchParams())
    focusResults(searchId)
  }

  const totalResults = pageData?.total ?? (active.length === 0 ? catalogTotal : 0)
  const visible = pageData?.rows ?? []
  const page = pageData?.page ?? requestedPage
  const pageCount = pageData?.pageCount ?? 1
  const offset = (page - 1) * PAGE_SIZE
  const isSearching = loadingPage || searchInput !== urlJabatan

  return (
    <section aria-labelledby={headingId} id={headingId + '-results'}>
      <SectionHeading id={headingId} title={title} description={description}>
        <span className="mt-0.75 rounded-full bg-success px-2.5 py-1.25 text-label font-bold whitespace-nowrap text-primary tabular-nums" role="status">
          {formatNumber(emptyAgency ? 0 : totalResults)} hasil
        </span>
      </SectionHeading>
      {emptyAgency ? empty : <Panel>
        <div className={resultsToolbar} role="search" aria-label="Cari dan filter formasi">
          <div className="flex items-end gap-2.5 compact:gap-1.75">
            <ComboBox
              className="flex-1"
              id={searchId}
              label="Nama jabatan"
              all="Contoh: Auditor"
              options={titles}
              value={searchInput}
              onChange={(value) => setSearchInput(value)}
              onSubmit={() => {
                if (searchInput !== urlJabatan) setFilter('jabatan', searchInput)
                focusResults(headingId)
              }}
              freeText
            />
            <Button className="group whitespace-nowrap compact:gap-1 compact:px-2" tone="quiet" aria-expanded={filtersOpen} aria-controls="formation-filters"
              onClick={() => setFiltersOpen(!filtersOpen)}>
              <Icon name="filter" /> Filter
              {detailFilterCount > 0 && <span className="grid min-w-5 place-items-center rounded-full bg-success px-1.5 py-0.5 tabular-nums compact:min-w-4 compact:px-0.75">{detailFilterCount}</span>}
              <Icon name="down" className={`group-aria-expanded:rotate-180 motion-safe:transition-transform compact:hidden ${controlMotion}`} />
            </Button>
          </div>
          <div id="formation-filters" hidden={!filtersOpen}>
            {filtersOpen && <m.div className={`mt-3.25 grid gap-2.75 border-t border-line pt-3.25 ${fixedAgencyId ? 'grid-cols-4 filters-stacked:grid-cols-2 compact:grid-cols-1' : 'grid-cols-3 compact:grid-cols-2'}`}
              initial={reduced ? false : { opacity: 0, y: -4 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: reduced ? 0 : motionDuration.control }}>
              {fields.map(([field, label, all, options]) => <ComboBox key={field} label={label} all={all} options={options}
                className={!fixedAgencyId && (field === 'jurusan' || field === 'tahapan') ? 'compact:col-span-2' : undefined}
                value={field === 'tahapan' ? tahapan : params.get(field) || ''} onChange={(value) => setFilter(field, value)} />)}
            </m.div>}
          </div>
          {active.length > 0 && <div className="mt-2.75 flex flex-wrap items-center gap-x-1.75 gap-y-1" aria-label="Filter aktif">
            {active.map(({ key, label, value }) => <button
              className="inline-flex min-h-touch max-w-full cursor-pointer items-center gap-1.75 rounded-full border border-chip-border bg-tint px-2.75 py-1.25 text-left text-label font-bold text-accent wrap-anywhere hover:border-accent hover:bg-success"
              type="button" key={key} onClick={() => {
                if (key === 'jabatan') {
                  lastAppliedJabatan.current = ''
                  setSearchInput('')
                }
                setFilter(key, '')
                focusResults(headingId)
              }} aria-label={'Hapus filter ' + label + ': ' + value}
            ><span>{value}</span><Icon name="close" size={14} /></button>)}
            <button className="min-h-touch cursor-pointer rounded-full px-2.75 text-label font-bold text-accent hover:underline hover:underline-offset-3" type="button" onClick={reset}>Reset filter</button>
          </div>}
        </div>
        <div aria-busy={isSearching}>
          {pageError ? (
            <EmptyState title="Daftar formasi gagal dimuat" description="Periksa koneksi ke server API lalu coba muat ulang.">
              <Button onClick={() => setRetryTick((value) => value + 1)}>Muat ulang daftar</Button>
            </EmptyState>
          ) : loadingPage && !pageData ? (
            <div className="border-t border-line px-4 py-3"><TableSkeleton /></div>
          ) : totalResults > 0 ? (
            <div className={loadingPage ? 'opacity-65 motion-safe:transition-opacity' : undefined}>
              <FormationTable
                rows={visible}
                agencies={agencies}
                formationHref={(id) => detailLink(id, location)}
                type={jenis}
              />
              <Pagination page={page} pageCount={pageCount} from={offset + 1} to={offset + visible.length} total={totalResults} onChange={changePage} divided />
            </div>
          ) : catalogTotal === 0 ? empty : (
            <EmptyState title="Formasi tidak ditemukan" description="Coba kata kunci lain, atau hapus filter untuk melihat lebih banyak formasi.">
              <Button onClick={reset}>Reset pencarian</Button>
            </EmptyState>
          )}
        </div>
      </Panel>}
    </section>
  )
}
