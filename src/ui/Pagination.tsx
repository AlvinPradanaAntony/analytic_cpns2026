import { Icon } from './Icon'
import { formatNumber } from '../catalog'
import { buttonState } from './styles'

const pageButton = `grid min-h-touch min-w-touch place-items-center rounded-lg px-1.5 font-bold text-ink tabular-nums not-disabled:hover:bg-tint aria-[current=page]:bg-primary aria-[current=page]:text-surface aria-[current=page]:hover:bg-primary ${buttonState}`

export function Pagination({ page, pageCount, from, to, total, onChange, divided = false }: {
  page: number; pageCount: number; from: number; to: number; total: number; onChange: (value: number) => void
  divided?: boolean
}) {
  if (!total) return null
  const first = Math.min(Math.max(1, page - 1), Math.max(1, pageCount - 2))
  const pages = Array.from({ length: Math.min(3, pageCount) }, (_, index) => first + index)
  return <nav className={`flex flex-wrap items-center justify-between gap-x-3 gap-y-2.25 px-4.75 py-3 text-caption text-muted compact:px-3 ${divided ? 'border-t border-line' : ''}`} aria-label="Halaman hasil">
    <p className="tabular-nums">Menampilkan <strong className="text-ink">{formatNumber(from)}–{formatNumber(to)}</strong> dari {formatNumber(total)} hasil</p>
    {pageCount > 1 && <div className="flex flex-wrap gap-1">
      <button type="button" className={pageButton} aria-label="Halaman sebelumnya" disabled={page === 1} onClick={() => onChange(page - 1)}><Icon name="left" size={15} /></button>
      {pages.map((number) => <button type="button" key={number} className={pageButton} aria-label={'Halaman ' + number} aria-current={number === page ? 'page' : undefined} onClick={() => { if (number !== page) onChange(number) }}>{formatNumber(number)}</button>)}
      <button type="button" className={pageButton} aria-label="Halaman berikutnya" disabled={page === pageCount} onClick={() => onChange(page + 1)}><Icon name="right" size={15} /></button>
    </div>}
  </nav>
}
