import { useMemo } from 'react'
import { AgencyLogo } from '../agencies/AgencyLogo'
import { pathFor } from '../app/routes'
import type { Route } from '../app/routes'
import type { SyncState } from '../app/useCatalogSession'
import { formatBytes, formatDateTime, formatNumber, formatSpeed } from '../catalog'
import type { Catalog } from '../catalog'
import { EmptyCatalog, State } from '../catalog/Status'
import { detailInset, detailNote, headingActions, rowMeta, statsGrid, statusIcon } from '../catalog/styles'
import { FormationResults } from '../formations/FormationResults'
import { StatCard } from '../formations/StatCard'
import { ActionLink, Button } from '../ui/Button'
import { ConfirmModal } from '../ui/ConfirmModal'
import { EmptyState, Spinner } from '../ui/Feedback'
import { PageHeading, SectionHeading } from '../ui/Headings'
import { Icon } from '../ui/Icon'
import { Panel } from '../ui/Panel'
import { TableSkeleton } from '../ui/TableSkeleton'
import { StatusBadge } from '../ui/VerificationBadge'
import { controlMotion, displayHeading, panelSurface } from '../ui/styles'

const statDetail = 'inline-flex min-h-touch items-center text-label font-medium text-muted tablet:mt-2 tablet:min-h-0 tablet:pb-2'
const formationsHeading = 'sync-formations'

const phaseTitles: Record<string, string> = {
  fetching_sscasn: 'Mengunduh data dari API resmi SSCASN',
  matching: 'Memetakan formasi & memeriksa kelengkapan instansi',
  fetching_agencies: 'Memeriksa dokumen portal resmi instansi',
  saving: 'Memadankan & menyimpan katalog',
}

export function SyncPage({
  data,
  syncState,
  runLiveSync,
  confirmSlowSync,
  cancelSlowSync,
  location,
  setParams,
}: {
  data: Catalog
  syncState: SyncState
  runLiveSync: () => void
  confirmSlowSync: () => void
  cancelSlowSync: () => void
  location: Route
  setParams: (params: URLSearchParams) => void
}) {
  const activeReport = 'report' in syncState ? syncState.report : undefined
  const isLive = Boolean(activeReport)
  const activeAgencyIds = activeReport?.agencyIds
  const { agencies, totalRows, countsByAgency } = useMemo(() => {
    const ids = new Set(activeAgencyIds)
    const agencies = data.agencies.filter((agency) => ids.has(agency.id))
    const countsByAgency = new Map<string, number>()
    let totalRows = 0
    const summaryCounts = data.coverage?.agencyCounts
    if (summaryCounts) {
      for (const agency of agencies) {
        const cnt = summaryCounts[agency.id] ?? 0
        countsByAgency.set(agency.id, cnt)
        totalRows += cnt
      }
    } else {
      for (const row of data.formasi) {
        if (ids.has(row.agencyId)) {
          countsByAgency.set(row.agencyId, (countsByAgency.get(row.agencyId) ?? 0) + 1)
          totalRows += 1
        }
      }
    }
    return { agencies, totalRows, countsByAgency }
  }, [activeAgencyIds, data.agencies, data.coverage?.agencyCounts, data.formasi])

  const catalogVersion = data.coverage?.updatedAt || data.checkedAt || ''
  const selectedAgency = agencies.find((agency) => agency.id === location.params.get('instansi'))

  function selectAgency(id: string) {
    const next = new URLSearchParams(location.params)
    next.delete('halaman')
    if (id !== selectedAgency?.id) next.set('instansi', id)
    else next.delete('instansi')
    setParams(next)
  }

  const probing = syncState.phase === 'probing'
  const loading = syncState.phase === 'loading'
  const busy = probing || loading
  const progress = syncState.phase === 'loading' ? syncState.progress : null
  const progressStep = progress?.step ?? 1
  const progressTotalSteps = progress?.totalSteps ?? 4
  const progressStage = progress?.stage || (syncState.phase === 'loading' ? syncState.stage : '') || 'fetching_sscasn'
  const progressPercent = progress?.percent ?? null
  const isSlowServer = Boolean(progress?.isSlow)
  const fallbackFailure =
    activeReport && (activeReport.sscasnState === 'cached_fallback' || activeReport.sscasnState === 'cached_rate_limited')

  const sscasnStatusLabel = activeReport
    ? activeReport.sscasnState === 'live'
      ? { pill: 'Aktual', tone: 'success' as const, icon: 'shieldCheck' as const, text: 'Langsung dari API SSCASN' }
      : activeReport.sscasnState === 'cached_fresh'
        ? { pill: 'Aktual', tone: 'success' as const, icon: 'shieldCheck' as const, text: 'Salinan segar server (< 5 menit)' }
        : { pill: 'Salinan SSCASN', tone: 'warning' as const, icon: 'alert' as const, text: 'Salinan terakhir (server BKN terganggu/terbatas)' }
    : null

  return <>
    <PageHeading
      title="Sinkronisasi SSCASN"
      description="Lihat instansi dan formasi CPNS 2026 dari hasil sinkronisasi SSCASN."
    />
    <Panel as="section" className="grid grid-cols-sync items-start gap-x-3.5 gap-y-2.75 p-panel-inset tablet:gap-x-3">
      <span className={`${statusIcon} tablet:size-9 compact:size-8`}><Icon name="sync" className="compact:size-4.5" /></span>
      <div className="min-w-0">
        <h2 className={`${displayHeading} mb-2 text-panel-title tablet:mb-1.5 tablet:text-sync-title tablet:leading-tight`}>Sinkronisasi langsung SSCASN</h2>
        <p className="max-w-page-copy text-muted tablet:text-[0.95rem]">Periksa kecepatan server SSCASN BKN, perbarui daftar formasi dari API resmi, dan padankan dengan pengumuman resmi instansi.</p>
      </div>
      <div className="col-start-2 flex flex-wrap gap-2 compact:col-span-full">
        <Button disabled={busy} aria-busy={busy} onClick={runLiveSync}>
          {busy ? <Spinner /> : <Icon name="sync" />}
          {probing ? 'Memeriksa server BKN…' : loading ? 'Menyinkronkan…' : 'Sinkronkan SSCASN'}
        </Button>
      </div>
    </Panel>

    <div aria-live="polite">
      {probing && (
        <State className="mt-3.5" title="Memeriksa koneksi server SSCASN BKN…">
          <p>{syncState.message}</p>
        </State>
      )}

      {loading && (
        <Panel className="mt-3.5 p-panel-inset" role="status" aria-busy="true">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex min-w-0 items-center gap-2.5">
              <Spinner />
              <div className="min-w-0">
                <span className="block text-caption font-bold uppercase tracking-wide text-muted tabular-nums">
                  Fase {progressStep}/{progressTotalSteps}
                </span>
                <strong className="block text-note text-ink">
                  {phaseTitles[progressStage] || 'Menyinkronkan data SSCASN'}
                </strong>
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {isSlowServer && (
                <StatusBadge
                  tone="warning"
                  icon="alert"
                  label={progress?.speedBps ? `Server BKN lambat (${formatSpeed(progress.speedBps)})` : 'Server BKN lambat'}
                />
              )}
              {progressPercent !== null && (
                <span className="text-control font-bold text-primary tabular-nums">{progressPercent}%</span>
              )}
            </div>
          </div>

          <div
            className="mt-3 h-2.5 w-full overflow-hidden rounded-full bg-tint"
            role="progressbar"
            aria-label="Progres sinkronisasi SSCASN"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={progressPercent ?? undefined}
          >
            <div
              className={`h-full rounded-full motion-safe:transition-all motion-safe:duration-300 ${
                isSlowServer ? 'bg-on-warning' : 'bg-accent'
              } ${progressPercent === null ? 'w-1/3 motion-safe:animate-pulse' : ''}`}
              style={progressPercent !== null ? { width: `${Math.max(4, Math.min(100, progressPercent))}%` } : undefined}
            />
          </div>

          <p className="mt-2.5 text-note text-muted">
            {progress?.message || syncState.message || 'Menghubungi layanan sinkronisasi SSCASN dan memadankan data instansi.'}
          </p>

          {(progress?.bytesDownloaded || progress?.speedBps) && (
            <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-caption text-muted tabular-nums">
              {progress.bytesDownloaded ? (
                <span>
                  Terunduh: {formatBytes(progress.bytesDownloaded)}
                  {progress.totalBytes ? ` / ${formatBytes(progress.totalBytes)}` : ''}
                </span>
              ) : null}
              {progress.speedBps ? (
                <span>
                  Kecepatan server BKN: <strong className="text-ink">{formatSpeed(progress.speedBps)}</strong> (bukan kecepatan internet Anda)
                </span>
              ) : null}
            </div>
          )}
        </Panel>
      )}

      {syncState.phase === 'error' && (
        <State className="mt-3.5" tone="danger" title="Sinkronisasi gagal dijalankan — Server SSCASN BKN bermasalah">
          <p>{syncState.message}</p>
          <p className="mt-1">Server SSCASN BKN kemungkinan sedang overload atau membatasi permintaan. Data valid terakhir tetap dipertahankan.</p>
          <div className="mt-2.5">
            <Button tone="quiet" disabled={busy} onClick={runLiveSync}>
              <Icon name="sync" /> Coba sinkronkan lagi
            </Button>
          </div>
        </State>
      )}

      {syncState.phase !== 'error' && fallbackFailure && activeReport && (
        <State className="mt-3.5" tone="danger" title="Server SSCASN BKN sedang overload atau gagal dihubungi">
          <p>{activeReport.warnings[0] || 'Unduhan langsung dari server SSCASN BKN terputus. Menampilkan salinan sinkronisasi terakhir.'}</p>
          <div className="mt-2.5">
            <Button tone="quiet" disabled={busy} onClick={runLiveSync}>
              <Icon name="sync" /> Coba lagi nanti
            </Button>
          </div>
        </State>
      )}

      {isLive && activeReport && sscasnStatusLabel && (
        <section className="mt-6" aria-labelledby="sscasn-summary">
          <div className={`mb-2.75 justify-between ${headingActions}`}>
            <h2 id="sscasn-summary" className={`${displayHeading} text-panel-title tablet:text-sync-title`}>Ringkasan sinkronisasi</h2>
            <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1.5">
              <StatusBadge tone={sscasnStatusLabel.tone} icon={sscasnStatusLabel.icon} label={sscasnStatusLabel.pill} />
              <span className={rowMeta}>Diperiksa {formatDateTime(activeReport.checkedAtIso)}</span>
            </div>
          </div>
          <dl className={statsGrid}>
            <StatCard label="Instansi aktif di SSCASN" value={agencies.length} icon="building" featured compact>
              <span className={statDetail}>Ditemukan di katalog</span>
            </StatCard>
            <StatCard label="Formasi hasil sinkronisasi" value={totalRows} icon="list" compact>
              <span className={statDetail}>Entri di katalog</span>
            </StatCard>
            <StatCard label="Baris dari SSCASN" value={activeReport.totalSscasnRows} icon="server" compact>
              <span className={statDetail}>Sebelum dipadankan</span>
            </StatCard>
          </dl>
          <Panel className={`mt-3.5 ${detailInset}`}>
            <div className="flex flex-wrap gap-x-4.5 gap-y-2 text-control text-muted tabular-nums">
              <span>Detail tersimpan digunakan: {activeReport.usedSavedDetails.length} instansi</span>
              <span>Fetch otomatis: {activeReport.fetchedMissing.length ? activeReport.fetchedMissing.join(', ') : 'Tidak ada instansi baru yang perlu di-fetch'}</span>
              <span>Status SSCASN: {sscasnStatusLabel.text}{activeReport.unchanged ? ' · Tidak ada perubahan data, pemindaian ulang dilewati' : ''}</span>
            </div>
            {activeReport.warnings.length > 0 && (
              <p className={detailNote}>{activeReport.warnings.join(' · ')}</p>
            )}
          </Panel>
        </section>
      )}
    </div>

    {loading && !isLive && <Panel className="mt-6" role="status" aria-busy="true"><span className="sr-only">Memuat hasil sinkronisasi</span><TableSkeleton /></Panel>}
    {syncState.phase === 'idle' && (
      <EmptyCatalog
        className="mt-6"
        title="Belum ada riwayat sinkronisasi SSCASN"
        description="Database Neon belum memiliki laporan sinkronisasi SSCASN. Klik Sinkronkan SSCASN di atas untuk mengambil data aktual."
      />
    )}

    {isLive && activeReport && <>
      {agencies.length > 0 && <section className="mt-6" aria-labelledby="sync-agencies">
        <SectionHeading id="sync-agencies" title="Instansi aktif di SSCASN" description="Pilih instansi untuk memfilter formasi.">
          <ActionLink tone="quiet" className="shrink-0 compact:px-2" href={'#' + formationsHeading}>Ke tabel <Icon name="arrowDown" /></ActionLink>
        </SectionHeading>
        <ul className="grid grid-cols-3 gap-2.75 filters-stacked:grid-cols-2 compact:grid-cols-1">
          {agencies.map((agency) => {
            const active = agency.id === selectedAgency?.id
            return <li key={agency.id} className={`${panelSurface} flex items-stretch has-aria-pressed:border-accent has-aria-pressed:bg-success`}>
              <button type="button" aria-pressed={active} aria-controls={formationsHeading + '-results'}
                aria-label={`${agency.short}, filter formasi ${agency.name}`}
                className={`flex min-w-0 flex-1 cursor-pointer items-center gap-2.75 rounded-l-panel p-2.75 text-left hover:bg-tint focus-visible:z-10 aria-pressed:text-primary motion-safe:transition-colors ${controlMotion}`}
                onClick={() => selectAgency(agency.id)}>
                <AgencyLogo agency={agency} size="compact" />
                <span className="min-w-0 flex-1 wrap-anywhere">
                  <strong className="block text-control">{agency.short}</strong>
                  <span className="block text-caption text-muted tabular-nums">{formatNumber(countsByAgency.get(agency.id) ?? 0)} formasi</span>
                </span>
                {active && <Icon name="check" size={16} className="text-accent" />}
              </button>
              <a href={pathFor('instansi/' + encodeURIComponent(agency.id))} aria-label={'Detail ' + agency.name}
                className={`flex min-h-touch shrink-0 items-center gap-1 rounded-r-panel border-l border-line px-2.75 text-label font-bold text-accent hover:bg-tint hover:underline focus-visible:z-10 motion-safe:transition-colors ${controlMotion}`}>
                Detail <Icon name="right" size={14} />
              </a>
            </li>
          })}
        </ul>
      </section>}
      <div className="mt-6">
        <FormationResults
          agencies={agencies}
          agencyIds={activeAgencyIds}
          catalogTotal={totalRows}
          catalogVersion={catalogVersion}
          location={location}
          setParams={setParams}
          headingId={formationsHeading}
          title="Formasi hasil sinkronisasi"
          description="Telusuri jabatan, penempatan, dan kuota dari hasil sinkronisasi SSCASN."
          empty={
            <EmptyState title="Belum ada formasi dalam hasil sinkronisasi" description="Telusuri entri dari instansi dan SSCASN di katalog.">
              <ActionLink href={pathFor('formasi')}>Buka daftar formasi</ActionLink>
            </EmptyState>
          }
        />
      </div>
    </>}

    <ConfirmModal
      open={syncState.phase === 'confirmSlow'}
      title={syncState.phase === 'confirmSlow' && syncState.probe.status === 'unstable'
        ? 'Server SSCASN BKN sedang tidak stabil'
        : 'Server SSCASN BKN terdeteksi lambat'}
      description={syncState.phase === 'confirmSlow' ? syncState.probe.message : ''}
      confirmLabel="Tetap lanjutkan sinkronisasi"
      cancelLabel="Gunakan data terakhir"
      onConfirm={confirmSlowSync}
      onCancel={cancelSlowSync}
    >
      {syncState.phase === 'confirmSlow' && (
        <div className="rounded-control border border-warning-border bg-warning/45 p-3 text-control text-ink tabular-nums">
          <div className="flex flex-wrap gap-x-4 gap-y-1">
            {syncState.probe.speedBps != null && (
              <span>Kecepatan server BKN: <strong>{formatSpeed(syncState.probe.speedBps)}</strong></span>
            )}
            {syncState.probe.totalBytes != null && (
              <span>Ukuran berkas: <strong>{formatBytes(syncState.probe.totalBytes)}</strong></span>
            )}
            {syncState.probe.estimatedSeconds != null && (
              <span>Estimasi unduh: <strong>~{syncState.probe.estimatedSeconds} detik</strong></span>
            )}
          </div>
          <p className="mt-1.5 text-caption text-muted">
            Kecepatan di atas berasal dari pembatasan server BKN (bukan koneksi internet Anda). Jika dilanjutkan dan server memutus koneksi, data katalog terakhir tetap aman.
          </p>
        </div>
      )}
    </ConfirmModal>
  </>
}
