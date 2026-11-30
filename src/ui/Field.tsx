import type { ReactNode } from 'react'

export function Field({ id, label, children }: { id: string; label: string; children: ReactNode }) {
  return <>
    <label className="mb-1.5 block text-label leading-control font-bold" htmlFor={id}>{label}</label>
    {children}
  </>
}

export function FieldControl({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <div className={`flex min-h-touch items-center gap-2 rounded-control border border-control-border bg-surface pl-2.75 text-accent focus-within:border-accent focus-within:outline-2 focus-within:outline-offset-1 focus-within:outline-accent ${className}`}>
    {children}
  </div>
}
