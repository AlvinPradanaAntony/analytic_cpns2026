import type { ReactNode } from 'react'
import { additionalSelectionLabel, formatDate, unknown } from '../catalog'
import type { Agency, DocumentCategory, SelectionStage } from '../catalog'
import { Icon } from '../ui/Icon'
import { External } from '../ui/Links'
import { Panel } from '../ui/Panel'
import { SelectionModeBadge, StatusBadge } from '../ui/VerificationBadge'
import { displayHeading } from '../ui/styles'
import { detailInset, detailNote, rowMeta, sourceLink } from './styles'

const docCategoryLabels: Record<DocumentCategory, string> = {
  pengumuman: 'Surat Pengumuman',
  formasi: 'Dokumen Formasi',
  format_surat: 'Format Surat',
  lainnya: 'Dokumen Lainnya',
}

function formatStageRange(stage: SelectionStage) {
  if (!stage.startsAt && !stage.endsAt) return unknown
  const start = stage.startsAt ? formatDate(stage.startsAt.replace(' ', 'T') + '+07:00') : ''
  const end = stage.endsAt ? formatDate(stage.endsAt.replace(' ', 'T') + '+07:00') : ''
  if (start && end && start !== end) return `${start} – ${end}`
  return start || end || unknown
}

export function DetailPanel({ title, children }: { title: string; children: ReactNode }) {
  return <Panel as="section" className={detailInset}>
    <h2 className={`${displayHeading} mb-2 text-panel-title`}>{title}</h2>
    {children}
  </Panel>
}

export function DetailRow({ label, children }: { label: string; children: ReactNode }) {
  return <div className="grid grid-cols-2 gap-2 border-b border-line py-2.25 text-note">
    <dt className="text-muted">{label}</dt>
    <dd className="text-right font-bold tabular-nums">{children}</dd>
  </div>
}

export function SelectionPanel({ selection, url }: { selection: Agency['selection']; url: string }) {
  const additional = selection?.additional
  const schedule = selection?.schedule ?? []
  return <DetailPanel title="Tahapan seleksi">
    <div className="mb-2.5 flex flex-wrap gap-1.5">
      <SelectionModeBadge selection={selection} />
      {additional === true && <StatusBadge icon="plus" label={additionalSelectionLabel} />}
    </div>
    <dl>
      <DetailRow label="SKD">{selection?.skd ?? unknown}</DetailRow>
      <DetailRow label="Metode SKB">{selection?.skb ?? unknown}</DetailRow>
      <DetailRow label="SKB tambahan">{additional == null ? unknown : additional ? 'Ada' : 'Tidak ada'}</DetailRow>
    </dl>
    {selection?.note && <p className={detailNote}>{selection.note}</p>}
    {selection?.page && <External className={`mt-1.5 ${sourceLink}`} url={url} page={selection.page}>Ketentuan tahapan · Halaman {selection.page}</External>}
    {schedule.length > 0 && (
      <details className="mt-3 border-t border-line pt-2.5">
        <summary className="flex cursor-pointer items-center gap-1.5 text-control font-bold text-accent select-none hover:underline">
          <Icon name="calendar" size={15} />
          <span>Jadwal seleksi SSCASN ({schedule.length} tahap)</span>
        </summary>
        <ul className="mt-2 space-y-1.5 text-caption" role="list">
          {schedule.map((stage, idx) => (
            <li key={`${stage.name}-${idx}`} className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5 border-b border-line/70 py-1 last:border-b-0">
              <span className="font-medium text-ink">{stage.name}</span>
              <span className="text-muted tabular-nums">{formatStageRange(stage)}</span>
            </li>
          ))}
        </ul>
      </details>
    )}
  </DetailPanel>
}

export function Documents({ agency }: { agency: Agency }) {
  return <DetailPanel title="Dokumen resmi">
    {agency.docs.length ? <ul role="list">{agency.docs.map((doc) => <li className="flex items-start gap-2.25 border-b border-line py-1.5" key={doc.label + doc.url + (doc.page ?? '')}>
      <Icon className="mt-2.5 text-accent" name="document" size={18} />
      <div><External className={sourceLink} url={doc.url} page={doc.page}>{doc.label}</External>
        <span className={rowMeta}>{doc.category ? `${docCategoryLabels[doc.category]} · ` : ''}{doc.format}{doc.page ? ' · Halaman ' + doc.page : ''}</span>
        {doc.note && <p className="mt-1.25 text-control text-muted">{doc.note}</p>}
      </div>
    </li>)}</ul> : <p className={detailNote}>Dokumen pengadaan belum ditemukan di kanal resmi instansi.</p>}
    <External className={`mt-1.5 ${sourceLink}`} url={agency.url}>Buka kanal resmi {agency.short}</External>
  </DetailPanel>
}
