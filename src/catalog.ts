export type Qualification = { degree: string; majors: string[] }
export type Allocation = { type: string; quota: number }
export type SelectionStage = { name: string; startsAt: string | null; endsAt: string | null; link?: string | null }
export type Selection = {
  skd: string | null
  skb: string | null
  additional: boolean | null
  mode?: 'full_cat' | 'cat_non_cat' | 'pending'
  note?: string
  page?: number
  schedule?: SelectionStage[]
}
export const selectionModeLabels = {
  full_cat: 'Full CAT (SKD & SKB CAT BKN)',
  cat_non_cat: 'CAT + SKB Non-CAT',
  pending: 'Rincian SKB Menunggu Dokumen',
} satisfies Record<NonNullable<Selection['mode']>, string>
export const additionalSelectionLabel = 'SKB Tambahan'
export const selectionFilterOptions = [
  { value: 'full_cat', label: selectionModeLabels.full_cat },
  { value: 'cat_non_cat', label: selectionModeLabels.cat_non_cat },
  { value: 'skb_tambahan', label: 'Dengan ' + additionalSelectionLabel },
]
export function selectionModeFor(selection: Selection | null | undefined): NonNullable<Selection['mode']> {
  if (selection?.mode) return selection.mode
  if (/\bnon[- ]cat\b/i.test(selection?.skb ?? '')) return 'cat_non_cat'
  if (selection?.skb === 'CAT BKN') return 'full_cat'
  return 'pending'
}
export type DocumentCategory = 'pengumuman' | 'formasi' | 'format_surat' | 'lainnya'
export type Document = { label: string; url: string; format: string; page?: number; note?: string; category?: DocumentCategory }
export type VerificationStatus = 'verified' | 'title_matched' | 'quota_diff' | 'sscasn_only' | 'official_only'
export type FormationVerification = {
  status: VerificationStatus
  label: string
  officialTotal?: number | null
  sscasnGroupTotal?: number | null
  officialTitle?: string | null
  officialSource?: string | null
  officialSection?: string | null
  officialPage?: number | null
  note?: string | null
}

export type Agency = {
  id: string
  name: string
  short: string
  group: string
  url: string
  quota: number | null
  status: 'published' | 'pending'
  source: string
  checkedAt: string
  docs: Document[]
  selection: Selection | null
  educationNote?: string
  lastFetchNote?: string
  sscasnId?: string
  sscasnVisible?: boolean
  sscasnCheckedAt?: string
  sscasnRowCount?: number
}

export type FormationSummary = {
  id: string
  agencyId: string
  title: string
  location: string | null
  qualifications: Qualification[]
  allocations: Allocation[]
  total: number | null
  verification?: FormationVerification
}

export type Formation = FormationSummary & {
  source: string
  section: string
  page: number | null
  checkedAt: string
  selection?: Selection
  placementNote?: string
  origin?: 'official' | 'sscasn' | 'merged'
  salaryMin?: number
  salaryMax?: number
  ageMin?: number
  ageMax?: number
}

export type Coverage = {
  confirmedAgencies: number
  publishedAgencies: number
  formationsCount: number
  officialOnlyCount?: number
  sscasnCatalogCount?: number
  agencyCounts?: Record<string, number>
  updatedAt?: string | null
  sourceNote?: string
}

export type FormationPage = {
  rows: FormationSummary[]
  total: number
  page: number
  pageCount: number
  limit: number
}

export type FormationFacets = {
  titles: string[]
  locations: string[]
  types: string[]
  degrees: string[]
  allMajors: string[]
  majorsByDegree: Record<string, string[]>
}

export type FormationQueryParams = {
  page?: number
  limit?: number
  jabatan?: string
  instansi?: string
  agencyIds?: readonly string[]
  lokasi?: string
  jenis?: string
  jenjang?: string
  jurusan?: string
  tahapan?: string
}

export type NationalSchedule = {
  quota: number
  opens: string
  closes: string
  source: string
  scheduleSource: string
}

export type Catalog = {
  schemaVersion: number
  year: number
  checkedAt: string | null
  national: NationalSchedule | null
  coverage?: Coverage
  agencies: Agency[]
  formasi: FormationSummary[]
}

export type LiveSyncReport = {
  schemaVersion: number
  year: number
  mode: 'live'
  sscasnState: string
  checkedAt: string
  checkedAtIso: string
  agencyIds: string[]
  formationIds: string[]
  totalSscasnRows: number
  matchedAgencies: number
  usedSavedDetails: string[]
  fetchedMissing: string[]
  warnings: string[]
  unchanged?: boolean
}

export type SscasnProgress = {
  stage: string
  message: string
  updatedAtIso?: string
  step?: number
  totalSteps?: number
  percent?: number | null
  bytesDownloaded?: number | null
  totalBytes?: number | null
  speedBps?: number | null
  isSlow?: boolean
}

export type SscasnProbeResult = {
  ok: boolean
  status: 'ok' | 'cached_fresh' | 'slow' | 'unstable' | 'rate_limited' | 'cooldown' | 'in_flight'
  cachedFresh: boolean
  cacheAgeSeconds?: number
  speedBps?: number | null
  totalBytes?: number | null
  estimatedSeconds?: number | null
  ttfbMs?: number
  retryAfterSeconds?: number
  wafBlocked?: boolean
  message: string
}

export type SscasnStatus = {
  report: LiveSyncReport | null
  inFlight: boolean
  progress: SscasnProgress | null
}

export type AgencyFetchResult = {
  ok: boolean
  preserved?: boolean
  agency?: Agency
  formationsCount?: number
  status?: 'published' | 'pending'
  checkedAt?: string
  checkedAtIso?: string
  message: string
  error?: string
  catalog?: Catalog
}

export const unknown = 'Belum terverifikasi'
const apiBase = (import.meta.env.VITE_API_BASE || '').trim().replace(/\/+$/, '')
function apiUrl(path: string) {
  if (!apiBase) throw new Error('VITE_API_BASE belum dikonfigurasi')
  return `${apiBase}${path}`
}
const dateFormat = new Intl.DateTimeFormat('id-ID', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'Asia/Jakarta' })
const dateTimeFormat = new Intl.DateTimeFormat('id-ID', { day: 'numeric', month: 'long', year: 'numeric', hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Jakarta' })
const numberFormat = new Intl.NumberFormat('id-ID')
export const formatDate = (value: string) => dateFormat.format(new Date(value))
export const formatDateTime = (value: string) => `${dateTimeFormat.format(new Date(value))} WIB`
export const formatNumber = (value: number) => numberFormat.format(value)
export const formatBytes = (bytes: number) => {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2).replace('.', ',')} MB`
  return `${Math.max(1, Math.round(bytes / 1024))} KB`
}
export const formatSpeed = (bps: number) => {
  if (bps >= 1024 * 1024) return `${(bps / (1024 * 1024)).toFixed(2).replace('.', ',')} MB/dtk`
  return `${Math.max(1, Math.round(bps / 1024))} KB/dtk`
}
export const normalize = (value: string) => value.trim().toLocaleLowerCase('id-ID')
export const unique = (items: string[]) => [...new Set(items)].sort((a, b) => a.localeCompare(b, 'id'))

function isValidPayload(value: unknown, fields: string[]): boolean {
  if (!value || typeof value !== 'object') return false
  const record = value as Record<string, unknown>
  return record.schemaVersion === 1 && record.year === 2026 && fields.every((key) => Array.isArray(record[key]))
}

const formationDetailCache = new Map<string, Formation>()
const formationPageCache = new Map<string, FormationPage>()
const formationFacetsCache = new Map<string, FormationFacets>()
const inFlightRequests = new Map<string, Promise<unknown>>()
let cacheGeneration = 0

function clearClientCaches() {
  cacheGeneration += 1
  formationDetailCache.clear()
  formationPageCache.clear()
  formationFacetsCache.clear()
  inFlightRequests.clear()
}

function coalesceRequest<T>(
  flightKey: string,
  cache: Map<string, T> | null,
  cacheKey: string,
  loader: () => Promise<T>,
  bypassInFlight = false,
): Promise<T> {
  if (!bypassInFlight) {
    const cached = cache?.get(cacheKey)
    if (cached !== undefined) return Promise.resolve(cached)
    const pending = inFlightRequests.get(flightKey) as Promise<T> | undefined
    if (pending) return pending
  }

  const generation = cacheGeneration
  const request = loader()
    .then((result) => {
      if (cache && generation === cacheGeneration) {
        cache.set(cacheKey, result)
      }
      return result
    })
    .finally(() => {
      if (inFlightRequests.get(flightKey) === request) {
        inFlightRequests.delete(flightKey)
      }
    })

  inFlightRequests.set(flightKey, request)
  return request
}

export function loadLiveCatalog(signal?: AbortSignal, fresh = false): Promise<Catalog> {
  return coalesceRequest(
    'catalog:summary',
    null,
    '',
    async () => {
      const apiResponse = await fetch(apiUrl('/api/catalog?view=summary'), signal ? { signal } : undefined)
      if (!apiResponse.ok) {
        throw new Error('Katalog gagal dimuat dari server API')
      }
      const value = (await apiResponse.json()) as Catalog
      if (!isValidPayload(value, ['agencies', 'formasi'])) {
        throw new Error('Format data katalog tidak sesuai')
      }
      clearClientCaches()
      return value
    },
    fresh || Boolean(signal),
  )
}

export function loadFormationsPage(query: FormationQueryParams, signal?: AbortSignal): Promise<FormationPage> {
  const sp = new URLSearchParams()
  sp.set('page', String(Math.max(1, query.page ?? 1)))
  sp.set('limit', String(query.limit ?? 12))
  if (query.jabatan?.trim()) sp.set('jabatan', query.jabatan.trim())
  if (query.instansi) sp.set('instansi', query.instansi)
  if (query.agencyIds !== undefined) sp.set('agencyIds', query.agencyIds.join(','))
  if (query.lokasi) sp.set('lokasi', query.lokasi)
  if (query.jenis) sp.set('jenis', query.jenis)
  if (query.jenjang) sp.set('jenjang', query.jenjang)
  if (query.jurusan) sp.set('jurusan', query.jurusan)
  if (query.tahapan) sp.set('tahapan', query.tahapan)

  const key = sp.toString()
  return coalesceRequest(
    `page:${key}`,
    formationPageCache,
    key,
    async () => {
      const response = await fetch(apiUrl('/api/formations?' + key), signal ? { signal } : undefined)
      if (!response.ok) throw new Error('Daftar formasi gagal dimuat.')
      return (await response.json()) as FormationPage
    },
    Boolean(signal),
  )
}

export function loadFormationFacets(
  scope: { instansi?: string; agencyIds?: readonly string[] },
  signal?: AbortSignal,
): Promise<FormationFacets> {
  const sp = new URLSearchParams()
  if (scope.instansi) sp.set('instansi', scope.instansi)
  if (scope.agencyIds !== undefined) sp.set('agencyIds', scope.agencyIds.join(','))

  const key = sp.toString()
  const suffix = key ? '?' + key : ''
  return coalesceRequest(
    `facets:${key}`,
    formationFacetsCache,
    key,
    async () => {
      const response = await fetch(apiUrl('/api/formations/facets' + suffix), signal ? { signal } : undefined)
      if (!response.ok) throw new Error('Opsi filter formasi gagal dimuat.')
      return (await response.json()) as FormationFacets
    },
    Boolean(signal),
  )
}

export function isFormationDetail(row: FormationSummary): row is Formation {
  return 'source' in row && typeof row.source === 'string' && 'checkedAt' in row
}

export function loadFormationDetail(rowOrId: FormationSummary | string, signal?: AbortSignal): Promise<Formation> {
  const id = typeof rowOrId === 'string' ? rowOrId : rowOrId.id
  return coalesceRequest(
    `detail:${id}`,
    formationDetailCache,
    id,
    async () => {
      const response = await fetch(apiUrl('/api/formations/' + encodeURIComponent(id)), signal ? { signal } : undefined)
      if (!response.ok) throw new Error('Rincian formasi gagal dimuat.')
      const detail = await response.json()
      if (!detail || detail.id !== id || !isFormationDetail(detail)) {
        throw new Error('Rincian formasi tidak ditemukan.')
      }
      return detail
    },
    Boolean(signal),
  )
}

export async function fetchAgencySource(agencyId: string): Promise<AgencyFetchResult> {
  const response = await fetch(apiUrl(`/api/agencies/${encodeURIComponent(agencyId)}/fetch`), { method: 'POST' })
  const payload = (await response.json()) as AgencyFetchResult
  if (!response.ok && !payload.message) {
    throw new Error(payload.error || 'Pengambilan sumber gagal')
  }
  if (payload.catalog) clearClientCaches()
  return payload
}

export async function probeSscasnConnection(): Promise<SscasnProbeResult> {
  const response = await fetch(apiUrl('/api/sscasn/probe'))
  if (!response.ok) {
    throw new Error('Gagal memeriksa status koneksi server SSCASN BKN.')
  }
  return (await response.json()) as SscasnProbeResult
}

export async function triggerSscasnSync(): Promise<{ ok: boolean; report?: LiveSyncReport; catalog?: Catalog; message?: string; error?: string }> {
  const response = await fetch(apiUrl('/api/sscasn/sync'), { method: 'POST' })
  const payload = (await response.json()) as { ok: boolean; report?: LiveSyncReport; catalog?: Catalog; message?: string; error?: string }
  if (!response.ok && !payload.message) {
    throw new Error(payload.error || 'Sinkronisasi SSCASN gagal')
  }
  if (payload.catalog) clearClientCaches()
  return payload
}

export function readSscasnStatus(signal?: AbortSignal, fresh = false): Promise<SscasnStatus> {
  return coalesceRequest(
    'sscasn:status',
    null,
    '',
    async () => {
      const response = await fetch(apiUrl('/api/sscasn/status'), signal ? { signal } : undefined)
      if (!response.ok) {
        throw new Error('Status sinkronisasi SSCASN gagal dimuat')
      }
      const payload = await response.json()
      return {
        report: (payload?.report as LiveSyncReport) ?? null,
        inFlight: Boolean(payload?.inFlight),
        progress: (payload?.progress as SscasnProgress) ?? null,
      }
    },
    fresh || Boolean(signal),
  )
}

export function subscribeCatalogUpdates(
  onUpdate: (payload: { version: number; reason?: string; checkedAtIso?: string | null }) => void,
  onProgress?: (progress: SscasnProgress) => void,
  onSyncFinished?: (report: LiveSyncReport | null) => void,
): () => void {
  if (typeof EventSource === 'undefined' || !apiBase) return () => {}
  let knownVersion: number | null = null
  const source = new EventSource(apiUrl('/api/events'))

  source.addEventListener('ready', (event) => {
    try {
      const payload = JSON.parse((event as MessageEvent).data) as {
        version: number
        checkedAtIso?: string | null
        sscasnInFlight?: boolean
        sscasnProgress?: SscasnProgress | null
      }
      if (knownVersion !== null && payload.version > knownVersion) {
        onUpdate(payload)
      }
      knownVersion = payload.version
      if (payload.sscasnInFlight && payload.sscasnProgress) {
        onProgress?.(payload.sscasnProgress)
      }
    } catch {
      // Ignore malformed SSE payload
    }
  })

  source.addEventListener('sscasn-progress', (event) => {
    try {
      const payload = JSON.parse((event as MessageEvent).data) as SscasnProgress
      if (payload?.message) {
        onProgress?.(payload)
      }
    } catch {
      // Ignore malformed SSE payload
    }
  })

  source.addEventListener('catalog-updated', (event) => {
    try {
      const payload = JSON.parse((event as MessageEvent).data) as { version: number; reason?: string; checkedAtIso?: string | null }
      knownVersion = payload.version
      onUpdate(payload)
    } catch {
      // Ignore malformed SSE payload
    }
  })

  source.addEventListener('sscasn-finished', (event) => {
    try {
      const { report } = JSON.parse((event as MessageEvent).data) as { report: LiveSyncReport | null }
      onSyncFinished?.(report)
    } catch {
      // Ignore malformed SSE payload.
    }
  })

  return () => source.close()
}

export function sourceHref(url: string, page?: number | null) {
  try {
    const source = new URL(url)
    if (source.protocol !== 'https:') return null
    if (page) source.hash = 'page=' + page
    return source.toString()
  } catch {
    return null
  }
}
