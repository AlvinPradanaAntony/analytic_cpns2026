import { useEffect, useState } from 'react'
import { pathFor } from '../app/routes'
import type { Route } from '../app/routes'
import { formatDate, formatNumber, isFormationDetail, loadFormationDetail, unknown } from '../catalog'
import type { Agency, Formation, FormationSummary } from '../catalog'
import { DetailPanel, DetailRow, Documents, RequirementsPanel, SelectionPanel } from '../catalog/DetailPanels'
import { EmptyCatalog } from '../catalog/Status'
import { detailGrid, detailNote, detailStack, rowMeta, sourceLink } from '../catalog/styles'
import { ActionLink, Button } from '../ui/Button'
import { PageHeading } from '../ui/Headings'
import { Icon } from '../ui/Icon'
import { Back, External } from '../ui/Links'
import { Panel } from '../ui/Panel'
import { Pill } from '../ui/Pill'
import { TableSkeleton } from '../ui/TableSkeleton'
import { FormationVerificationBadge } from '../ui/VerificationBadge'

export function FormationDetailRoute({
  formationId,
  summary,
  agencies,
  location,
}: {
  formationId: string
  summary?: FormationSummary
  agencies: readonly Agency[]
  location: Route
}) {
  const [detail, setDetail] = useState<Formation | null>(null)
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    if (summary && isFormationDetail(summary)) return
    let active = true
    loadFormationDetail(summary ?? formationId).then((result) => {
      if (active) {
        setDetail(result)
        setFailed(false)
      }
    }).catch(() => {
      if (active) setFailed(true)
    })
    return () => {
      active = false
    }
  }, [attempt, formationId, summary])

  const formation = summary && isFormationDetail(summary) ? summary : detail
  const agency = formation ? agencies.find((item) => item.id === formation.agencyId) : undefined
  if (formation && agency) return <FormationDetails row={formation} agency={agency} location={location} />

  const summaryAgency = summary ? agencies.find((item) => item.id === summary.agencyId) : undefined
  return <>
    <PageHeading title={summary?.title ?? 'Memuat rincian formasi…'} description={summaryAgency?.name ?? 'Mengambil rincian jabatan dari database'} />
    {failed ? <EmptyCatalog title="Rincian formasi gagal dimuat" description="Formasi tidak ditemukan atau koneksi ke server terganggu.">
      <div className="flex flex-wrap justify-center gap-2">
        <Button onClick={() => { setFailed(false); setAttempt((value) => value + 1) }}>Muat ulang rincian</Button>
        <Back to={pathFor('formasi')}>Kembali ke daftar formasi</Back>
      </div>
    </EmptyCatalog> : <Panel role="status" aria-busy="true">
      <span className="sr-only">Memuat rincian formasi</span><TableSkeleton />
    </Panel>}
  </>
}

function FormationDetails({ row, agency, location }: { row: Formation; agency: Agency; location: Route }) {
  const params = new URLSearchParams(location.params)
  const origin = params.get('asal')
  const fromAgency = params.get('instansiAsal')
  params.delete('asal')
  params.delete('instansiAsal')
  const back = origin === 'sscasn' ? pathFor('sscasn', params) : origin === 'instansi' ? pathFor('instansi/' + encodeURIComponent(fromAgency || agency.id), params) : pathFor('formasi', params)
  const selection = row.selection ?? agency.selection
  const q = row.qualifications
  const hasSalary = row.salaryMin != null || row.salaryMax != null
  const hasAge = row.ageMin != null || row.ageMax != null
  const formatSalary = () => {
    if (row.salaryMin != null && row.salaryMax != null) return `Rp ${formatNumber(row.salaryMin)} – Rp ${formatNumber(row.salaryMax)}`
    const val = row.salaryMin ?? row.salaryMax
    return val != null ? `Rp ${formatNumber(val)}` : unknown
  }
  const formatAge = () => {
    if (row.ageMin != null && row.ageMax != null) return `${row.ageMin} – ${row.ageMax} tahun`
    const val = row.ageMin ?? row.ageMax
    return val != null ? `${val} tahun` : unknown
  }
  return <>
    <Back to={back}>{origin === 'sscasn' ? 'Sinkronisasi SSCASN' : origin === 'instansi' ? 'Detail instansi' : 'Hasil formasi'}</Back>
    <PageHeading title={row.title} description={agency.name}>
      <div className="flex flex-wrap items-center gap-2">
        <FormationVerificationBadge verification={row.verification} />
        <ActionLink tone="quiet" href={pathFor('instansi/' + encodeURIComponent(agency.id))}><Icon name="building" /> Lihat instansi</ActionLink>
      </div>
    </PageHeading>
    <div className={detailGrid}>
      <div className={detailStack}>
        <DetailPanel title="Penempatan dan kuota">
          <div className="mb-1.5 flex items-start gap-1.75"><Icon className="text-accent" name="pin" />{row.location || unknown}</div>
          {row.placementNote && <p className={detailNote}>{row.placementNote}</p>}
          <dl>{row.allocations.map(({ type, quota }) => <DetailRow key={type} label={type}>{formatNumber(quota)}</DetailRow>)}
            <DetailRow label="Total kebutuhan">{row.total === null ? unknown : formatNumber(row.total)}</DetailRow>
            {hasSalary && <DetailRow label="Rentang penghasilan">{formatSalary()}</DetailRow>}
            {hasAge && <DetailRow label="Batas usia">{formatAge()}</DetailRow>}
          </dl>
          {row.verification?.note && <p className={detailNote}>{row.verification.note}</p>}
          <External className={`mt-1.5 ${sourceLink}`} url={row.source} page={row.page}>{row.section}{row.page ? ' · Halaman ' + row.page : ''}</External>
          <p className={rowMeta}>Diperiksa {formatDate(row.checkedAt)}</p>
        </DetailPanel>
        <DetailPanel title="Kualifikasi pendidikan">
          {q.length ? <ul role="list" className="@container mt-3.5 divide-y divide-line">
            {q.map(({ degree, majors }) => <li key={degree} className="py-3.5 first:pt-0 last:pb-0">
              <h3><Pill tone="success">{degree}</Pill></h3>
              {majors.length > 0 && <ul className="mt-2.5 grid list-disc grid-cols-1 gap-x-7 gap-y-1.5 ps-4 text-control text-muted @min-[30rem]:grid-cols-2">
                {majors.map((major) => <li className="marker:text-accent only:col-span-full" key={major}>{major}</li>)}
              </ul>}
            </li>)}
          </ul> : <p className={detailNote}>{unknown}</p>}
        </DetailPanel>
        <RequirementsPanel agency={agency} title="Ringkasan persyaratan instansi" />
      </div>
      <div className={detailStack}><SelectionPanel selection={selection} url={agency.source} /><Documents agency={agency} /></div>
    </div>
  </>
}
