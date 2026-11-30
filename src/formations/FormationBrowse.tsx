import type { Route } from '../app/routes'
import type { Catalog } from '../catalog'
import { EmptyState } from '../ui/Feedback'
import { CatalogStats } from './CatalogStats'
import { FormationResults } from './FormationResults'
import { Hero } from './Hero'

export function FormationBrowse({ data, location, setParams, sscasnRowCount }: {
  data: Catalog
  location: Route
  setParams: (params: URLSearchParams) => void
  sscasnRowCount: number | null
}) {
  const catalogTotal = data.coverage?.formationsCount ?? data.formasi.length
  const catalogVersion = data.coverage?.updatedAt || data.checkedAt || ''
  return <>
    <Hero data={data} />
    <CatalogStats data={data} sscasnRowCount={sscasnRowCount} />
    <FormationResults
      agencies={data.agencies}
      catalogTotal={catalogTotal}
      catalogVersion={catalogVersion}
      location={location}
      setParams={setParams}
      title="Daftar formasi"
      description="Telusuri jabatan, penempatan, dan kuota di setiap instansi."
      empty={<EmptyState title="Belum ada formasi di database" description="Instansi sudah tercatat di database Neon, namun rincian formasi belum tersedia atau belum diumumkan." />}
    />
  </>
}
