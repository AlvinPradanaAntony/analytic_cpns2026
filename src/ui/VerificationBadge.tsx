import { additionalSelectionLabel, selectionModeFor, selectionModeLabels } from '../catalog'
import type { FormationVerification, Selection } from '../catalog'
import { Icon } from './Icon'
import { Pill } from './Pill'

type PillTone = 'neutral' | 'success' | 'warning'
type IconName = Parameters<typeof Icon>[0]['name']

export function StatusBadge({
  tone = 'neutral',
  icon,
  label,
  title,
  className = '',
}: {
  tone?: PillTone
  icon: IconName
  label: string
  title?: string
  className?: string
}) {
  return (
    <Pill tone={tone} className={className}>
      <Icon name={icon} size={13} />
      <span title={title}>{label}</span>
    </Pill>
  )
}

export function FormationVerificationBadge({
  verification,
  className = '',
}: {
  verification?: FormationVerification
  className?: string
}) {
  if (!verification) {
    return <StatusBadge tone="neutral" icon="server" label="Data SSCASN" className={className} />
  }

  switch (verification.status) {
    case 'verified':
      return (
        <StatusBadge
          tone="success"
          icon="shieldCheck"
          label={verification.label || 'Terverifikasi Resmi'}
          title={verification.note || undefined}
          className={className}
        />
      )
    case 'title_matched':
      return (
        <StatusBadge
          tone="success"
          icon="fileCheck"
          label={verification.label || 'Cocok Dokumen Resmi'}
          title={verification.note || undefined}
          className={className}
        />
      )
    case 'quota_diff':
      return (
        <StatusBadge
          tone="warning"
          icon="alert"
          label={verification.label || 'Selisih Kuota Resmi'}
          title={verification.note || undefined}
          className={className}
        />
      )
    case 'official_only':
      return (
        <StatusBadge
          tone="success"
          icon="fileCheck"
          label={verification.label || 'Dokumen Resmi Instansi'}
          title={verification.note || undefined}
          className={className}
        />
      )
    default:
      return (
        <StatusBadge
          tone="neutral"
          icon="server"
          label={verification.label || 'Data SSCASN'}
          title={verification.note || undefined}
          className={className}
        />
      )
  }
}

export function SelectionModeBadge({
  selection,
  className = '',
}: {
  selection: Selection | null
  className?: string
}) {
  const mode = selectionModeFor(selection)

  if (mode === 'full_cat') {
    return (
      <StatusBadge
        tone="success"
        icon="shieldCheck"
        label={selectionModeLabels.full_cat}
        className={className}
      />
    )
  }
  if (mode === 'cat_non_cat') {
    return (
      <StatusBadge
        tone="warning"
        icon="layers"
        label={selectionModeLabels.cat_non_cat}
        className={className}
      />
    )
  }
  return (
    <StatusBadge
      tone="neutral"
      icon="clock"
      label={selectionModeLabels.pending}
      className={className}
    />
  )
}

export function SelectionBadges({
  selection,
  className = '',
}: {
  selection: Selection | null
  className?: string
}) {
  return (
    <>
      <SelectionModeBadge selection={selection} className={className} />
      {selection?.additional === true && (
        <StatusBadge icon="plus" label={additionalSelectionLabel} className={className} />
      )}
    </>
  )
}
