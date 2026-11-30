import { Skeleton } from './Skeleton'

export function TableSkeleton() {
  return <div className="min-h-84 border-t border-line px-4.5 py-4.25" aria-hidden="true">
    <Skeleton className="mb-1.75 h-6" />
    {Array.from({ length: 5 }, (_, index) => <div className="grid min-h-13.75 grid-cols-skeleton items-center gap-skeleton-gap border-b border-line" key={index}>
      <div className="grid gap-1.5"><Skeleton className="h-2.5" /><Skeleton className="h-2.5 w-9/20" /></div>
      <Skeleton className="h-2.5" /><Skeleton className="h-2.5" /><Skeleton className="h-2.5" />
    </div>)}
  </div>
}
