import { useMemo } from 'react'
import type { ReactNode } from 'react'
import { formatNumber, unique, unknown } from '../catalog'
import type { Agency, FormationSummary } from '../catalog'
import { rowMeta } from '../catalog/styles'
import { Icon } from '../ui/Icon'
import { Pill } from '../ui/Pill'
import { FormationVerificationBadge } from '../ui/VerificationBadge'

const formationColumns = [
  { label: 'Jabatan dan instansi', width: 'w-32/100 pl-5' },
  { label: 'Penempatan', width: 'w-26/100' },
  { label: 'Jenis kebutuhan', width: 'w-18/100' },
  { label: 'Jenjang', width: 'w-15/100' },
  { label: 'Kuota', width: 'w-9/100 pr-5 text-right' },
]
const formationCell = 'border-t border-line px-4 py-2 align-middle wrap-anywhere stacked:border-0 stacked:p-0'

function MobileColumnLabel({ children }: { children: ReactNode }) {
  return <span className="hidden text-badge font-label text-muted stacked:block" aria-hidden="true">{children}</span>
}

export function FormationTable({ rows, agencies, formationHref, type }: {
  rows: readonly FormationSummary[]
  agencies: readonly Pick<Agency, 'id' | 'short'>[]
  formationHref: (id: string) => string
  type?: string
}) {
  const agencyNames = useMemo(() => new Map(agencies.map((agency) => [agency.id, agency.short])), [agencies])
  return <div className="border-t border-line">
    <table className="w-full table-fixed border-collapse text-control stacked:block" role="table">
      <caption className="sr-only">Daftar formasi dengan lokasi, jenis kebutuhan, pendidikan, dan kuota</caption>
      <thead className="text-left stacked:sr-only" role="rowgroup"><tr role="row">
        {formationColumns.map(({ label, width }) => <th className={`bg-table-heading px-4 py-3 text-label font-bold text-muted ${width}`} key={label} scope="col" role="columnheader">{label}</th>)}
      </tr></thead>
      <tbody className="stacked:block" role="rowgroup">{rows.map((row) => {
        const selected = row.allocations.find((item) => item.type === type)
        const allocationTypes = selected ? [selected.type] : [...new Set(row.allocations.map((item) => item.type))]
        const quota = selected?.quota ?? row.total
        return <tr className="focus-within:bg-row-hover hover:bg-row-hover stacked:grid stacked:grid-cols-2 stacked:gap-x-2.5 stacked:gap-y-1.75 stacked:border-t stacked:border-line stacked:px-3 stacked:pt-2 stacked:pb-3.25 stacked:first:border-t-0 stacked:focus-within:bg-transparent stacked:hover:bg-transparent" key={row.id} role="row">
          <td className={`${formationCell} pl-5 stacked:col-span-full`} role="cell">
            <a className="flex min-h-touch w-fit max-w-full items-center justify-between gap-1.5 rounded-sm leading-data font-emphasis focus-visible:outline-offset-2 hover:text-accent hover:underline hover:underline-offset-4 stacked:w-full" href={formationHref(row.id)}>
              <span>{row.title}</span><Icon name="right" size={14} className="text-accent" />
            </a>
            <div className="mb-1 flex flex-wrap items-center gap-1.5">
              <span className="text-label text-muted">{agencyNames.get(row.agencyId)}</span>
              {row.verification && <FormationVerificationBadge verification={row.verification} />}
            </div>
          </td>
          <td className={formationCell} role="cell"><MobileColumnLabel>Penempatan</MobileColumnLabel>{row.location || unknown}</td>
          <td className={`${formationCell} stacked:col-start-2 stacked:row-start-2 stacked:text-right`} role="cell">
            <MobileColumnLabel>Jenis kebutuhan</MobileColumnLabel>
            {allocationTypes.length > 0 ? <div className="flex flex-wrap gap-1 stacked:mt-0.75 stacked:justify-end">
              {allocationTypes.map((label) => <Pill key={label} tone={label === 'Umum' ? 'success' : 'neutral'}>{label}</Pill>)}
            </div> : <span className={rowMeta}>{unknown}</span>}
          </td>
          <td className={formationCell} role="cell"><MobileColumnLabel>Jenjang</MobileColumnLabel>{unique(row.qualifications.map((item) => item.degree)).join(', ') || unknown}</td>
          <td className={`${formationCell} pr-5 text-right font-emphasis tabular-nums`} role="cell"><MobileColumnLabel>Kuota</MobileColumnLabel>{quota === null ? <span aria-label={unknown}>–</span> : formatNumber(quota)}</td>
        </tr>
      })}</tbody>
    </table>
  </div>
}
