import { useEffect, useId, useRef } from 'react'
import type { ReactNode } from 'react'
import { Button } from './Button'
import { Icon } from './Icon'
import { controlMotion, displayHeading } from './styles'

export function ConfirmModal({
  open,
  title,
  description,
  confirmLabel,
  cancelLabel,
  onConfirm,
  onCancel,
  children,
}: {
  open: boolean
  title: string
  description: string
  confirmLabel: string
  cancelLabel: string
  onConfirm: () => void
  onCancel: () => void
  children?: ReactNode
}) {
  const titleId = useId()
  const descId = useId()
  const cancelRef = useRef<HTMLButtonElement | null>(null)

  useEffect(() => {
    if (!open) return
    const previousFocus = document.activeElement as HTMLElement | null
    cancelRef.current?.focus()

    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        event.preventDefault()
        onCancel()
      }
    }

    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('keydown', onKeyDown)
      previousFocus?.focus()
    }
  }, [open, onCancel])

  if (!open) return null

  return (
    <div
      className="fixed inset-0 z-50 grid place-items-center bg-dark/45 p-4 backdrop-blur-[2px]"
      role="presentation"
      onClick={(event) => {
        if (event.target === event.currentTarget) onCancel()
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={descId}
        className={`w-full max-w-lg rounded-panel border border-line bg-surface p-5 shadow-xl motion-safe:transition ${controlMotion}`}
      >
        <div className="flex items-start gap-3">
          <span className="grid size-10.5 shrink-0 place-items-center rounded-control bg-warning text-on-warning">
            <Icon name="alert" />
          </span>
          <div className="min-w-0 flex-1">
            <h2 id={titleId} className={`${displayHeading} text-panel-title text-ink`}>
              {title}
            </h2>
            <p id={descId} className="mt-1.5 text-note text-muted">
              {description}
            </p>
          </div>
          <button
            type="button"
            aria-label="Tutup dialog"
            onClick={onCancel}
            className={`grid size-9 shrink-0 cursor-pointer place-items-center rounded-control text-muted hover:bg-tint hover:text-ink ${controlMotion}`}
          >
            <Icon name="close" size={18} />
          </button>
        </div>

        {children && <div className="mt-3.5">{children}</div>}

        <div className="mt-5 flex flex-wrap justify-end gap-2">
          <Button ref={cancelRef} tone="quiet" onClick={onCancel}>
            {cancelLabel}
          </Button>
          <Button tone="primary" onClick={onConfirm}>
            {confirmLabel}
          </Button>
        </div>
      </div>
    </div>
  )
}
