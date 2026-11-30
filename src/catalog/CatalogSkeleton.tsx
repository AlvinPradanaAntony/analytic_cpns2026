import { Panel } from '../ui/Panel'
import { Skeleton } from '../ui/Skeleton'
import { TableSkeleton } from '../ui/TableSkeleton'
import { formationStatsGrid } from './styles'

export function CatalogSkeleton({ showOverview }: { showOverview: boolean }) {
  return <div className="grid gap-4.5" role="status" aria-busy="true">
    <span className="sr-only">Memuat katalog formasi</span>
    {showOverview && <>
      <Skeleton shape="hero" />
      <div className={formationStatsGrid} aria-hidden="true">{[1, 2, 3, 4].map((item) => <Skeleton key={item} shape="stat" />)}</div>
    </>}
    <Panel><TableSkeleton /></Panel>
  </div>
}
