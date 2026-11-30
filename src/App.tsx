import type { ReactNode } from 'react'
import { AgencyDetails } from './agencies/AgencyDetails'
import { AgencyDirectory } from './agencies/AgencyDirectory'
import { CatalogLayout } from './app/CatalogLayout'
import { pathFor, useCatalogRoute } from './app/routes'
import { useCatalogSession } from './app/useCatalogSession'
import { CatalogSkeleton } from './catalog/CatalogSkeleton'
import { EmptyCatalog } from './catalog/Status'
import { FormationBrowse } from './formations/FormationBrowse'
import { FormationDetailRoute } from './formations/FormationDetail'
import { SyncPage } from './sscasn/SyncPage'
import { ActionLink, Button } from './ui/Button'
import { PageHeading } from './ui/Headings'
import { Back } from './ui/Links'

export default function App() {
  const { location, setParams } = useCatalogRoute()
  const { data, setData, failed, retryCatalog, syncState, runLiveSync, confirmSlowSync, cancelSlowSync } = useCatalogSession()

  let content: ReactNode
  if (failed && !data) {
    content = <><PageHeading title="Formasi CPNS 2026" description="Katalog formasi, instansi, dan dokumen seleksi langsung dari database Neon." />
      <EmptyCatalog title="Katalog gagal dimuat" description="Pastikan VITE_API_BASE terkonfigurasi dan server backend serta database Neon aktif, lalu coba muat ulang.">
        <Button onClick={retryCatalog}>Muat ulang katalog</Button>
      </EmptyCatalog></>
  } else if (!data) {
    content = <CatalogSkeleton showOverview={location.section === 'formasi' && !location.id} />
  } else if (location.section === 'formasi' && !location.id) {
    const formationsCount = data.coverage?.formationsCount ?? data.formasi.length
    const isEmptyDb = !data.national || (data.agencies.length === 0 && formationsCount === 0)
    content = isEmptyDb
      ? <><PageHeading title="Formasi CPNS 2026" description="Katalog formasi, instansi, dan dokumen seleksi dari database Neon." />
        <EmptyCatalog title="Belum ada data di database" description="Database Neon belum memiliki data katalog. Jalankan sinkronisasi SSCASN untuk mengambil data aktual.">
          <div className="flex flex-wrap justify-center gap-2">
            <ActionLink href={pathFor('sscasn')}>Buka sinkronisasi SSCASN</ActionLink>
            <Button tone="quiet" onClick={retryCatalog}>Muat ulang</Button>
          </div>
        </EmptyCatalog></>
      : <FormationBrowse {...{ data, location, setParams }}
          sscasnRowCount={syncState.phase === 'ready' ? syncState.report.totalSscasnRows : null} />
  } else if (location.section === 'instansi' && !location.id) {
    content = data.agencies.length === 0
      ? <><PageHeading title="Direktori instansi" description="Telusuri kanal, pengumuman, dan rincian formasi instansi dari database Neon." />
        <EmptyCatalog title="Belum ada instansi di database" description="Database Neon belum memiliki data instansi. Jalankan sinkronisasi SSCASN untuk mengambil data aktual.">
          <div className="flex flex-wrap justify-center gap-2">
            <ActionLink href={pathFor('sscasn')}>Buka sinkronisasi SSCASN</ActionLink>
            <Button tone="quiet" onClick={retryCatalog}>Muat ulang</Button>
          </div>
        </EmptyCatalog></>
      : <AgencyDirectory data={data} />
  } else if (location.section === 'sscasn' && !location.id) {
    content = <SyncPage {...{ data, syncState, runLiveSync, confirmSlowSync, cancelSlowSync, location, setParams }} />
  } else {
    const row = location.section === 'formasi' ? data.formasi.find((item) => item.id === location.id) : undefined
    const agency = location.section === 'instansi' ? data.agencies.find((item) => item.id === location.id) : undefined
    const version = data.coverage?.updatedAt || data.checkedAt || ''
    content = location.section === 'formasi' && location.id
      ? <FormationDetailRoute key={location.id + ':' + version} formationId={location.id} summary={row} agencies={data.agencies} location={location} />
      : agency
        ? <AgencyDetails key={agency.id} {...{ agency, data, location, setParams, onCatalogUpdate: setData }} />
        : <><PageHeading title="Halaman tidak ditemukan" description="Periksa tautan atau kembali ke daftar formasi." /><Back to={pathFor('formasi')}>Kembali ke formasi</Back></>
  }

  return <CatalogLayout section={location.section}>{content}</CatalogLayout>
}
