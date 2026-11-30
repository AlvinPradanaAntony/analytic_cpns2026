import type { ReactNode } from 'react'

export function Spinner() {
  return <span className="inline-block size-4 shrink-0 rounded-full border-2 border-r-transparent motion-safe:animate-spinner" aria-hidden="true" />
}

export function EmptyState({ title, description, children }: { title: string; description: string; children?: ReactNode }) {
  return <div className="grid min-h-72.5 content-center justify-items-center gap-2 px-4.25 pt-6 pb-7.25 text-center" role="status">
    <svg className="mb-0.75 max-w-full" viewBox="0 0 160 106" width="160" height="106" fill="none" aria-hidden="true">
      <path className="fill-archive-paper stroke-archive-outline" d="M17 91h127M29 82V21a9 9 0 0 1 9-9h30l12 12h34a9 9 0 0 1 9 9v49H29Z" strokeWidth="1.5" />
      <path className="fill-surface stroke-archive-line" d="M43 35h66v48H43z" strokeWidth="1.5" />
      <path className="stroke-archive-rule" d="M54 47h44M54 56h35M54 65h24" strokeLinecap="round" strokeWidth="2" />
      <path className="fill-archive-flap stroke-archive-line" d="M23 82 29 67h78l13 15v9H29a6 6 0 0 1-6-6v-3Z" strokeWidth="1.5" />
      <circle className="fill-archive-lens stroke-archive-ink" cx="112" cy="60" r="18" strokeWidth="2" />
      <path className="stroke-archive-ink" d="m126 73 16 16M105 60h14" strokeWidth="3" strokeLinecap="round" />
    </svg>
    <strong className="font-display text-panel-title leading-tight font-bold">{title}</strong>
    <p className="max-w-empty-copy text-note text-muted">{description}</p>
    {children && <div className="mt-2">{children}</div>}
  </div>
}
