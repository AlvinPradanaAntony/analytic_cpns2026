import { useEffect, useId, useMemo, useRef, useState } from 'react'
import type { KeyboardEvent, ReactNode } from 'react'
import { AnimatePresence, useIsPresent, useReducedMotion } from 'motion/react'
import * as m from 'motion/react-m'
import { Icon } from './Icon'
import { normalize } from '../catalog'
import { controlMotion, fieldInput, motionDuration } from './styles'
import { Field, FieldControl } from './Field'

export type Option = { value: string; label: string }

function OptionPanel({ children, id, label }: {
  children: ReactNode; id: string; label: string
}) {
  const reduced = useReducedMotion()
  const present = useIsPresent()
  return <m.div
    className="absolute inset-x-0 top-full z-6 mt-1.5 max-h-66.25 overflow-y-auto overscroll-contain rounded-xl border border-line bg-surface p-1.25 shadow-dropdown"
    id={present ? id : undefined}
    role="listbox"
    aria-label={label}
    inert={!present}
    initial={reduced ? false : { opacity: 0, y: -4 }}
    animate={{ opacity: 1, y: 0 }}
    exit={reduced ? undefined : { opacity: 0, y: -4 }}
    transition={{ duration: reduced ? 0 : motionDuration.dropdown }}
  >{children}</m.div>
}

export function ComboBox({ label, all, options, value, onChange, freeText = false, id: providedId, onSubmit, className = '' }: {
  label: string
  all: string
  options: Option[]
  value: string
  onChange: (value: string) => void
  freeText?: boolean
  id?: string
  onSubmit?: () => void
  className?: string
}) {
  const generatedId = useId()
  const id = providedId ?? generatedId
  const listId = id + '-options'
  const input = useRef<HTMLInputElement>(null)
  const root = useRef<HTMLDivElement>(null)
  const [open, setOpen] = useState(false)
  const [draft, setDraft] = useState('')
  const [active, setActive] = useState(-1)
  const selected = options.find((option) => option.value === value)?.label ?? value
  const displayedValue = freeText ? value : open ? draft : selected
  const search = freeText ? value : open ? draft : ''
  const filtered = useMemo(() => {
    const terms = normalize(search).split(/\s+/)
    return options.filter(({ label }) => terms.every((term) => normalize(label).includes(term)))
  }, [options, search])
  const shown = freeText ? filtered.slice(0, 10) : [{ value: '', label: all }, ...filtered.slice(0, 60)]

  useEffect(() => {
    if (!open) return
    function closeOutside(event: PointerEvent) {
      if (root.current && event.target instanceof Node && !root.current.contains(event.target)) setOpen(false)
    }
    document.addEventListener('pointerdown', closeOutside)
    return () => document.removeEventListener('pointerdown', closeOutside)
  }, [open])

  useEffect(() => {
    if (open && active >= 0) document.getElementById(listId + '-' + active)?.scrollIntoView({ block: 'nearest' })
  }, [active, listId, open])

  function showOptions() {
    setDraft('')
    setActive(-1)
    setOpen(true)
  }

  function choose(option: Option) {
    onChange(option.value)
    setOpen(false)
    setActive(-1)
    input.current?.focus({ preventScroll: true })
  }

  function handleKey(event: KeyboardEvent<HTMLInputElement>) {
    if (event.nativeEvent.isComposing) return
    if (event.key === 'Escape' && open) {
      event.preventDefault()
      setOpen(false)
      return
    }
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      const direction = event.key === 'ArrowDown' ? 1 : -1
      if (!open) showOptions()
      if (!shown.length) return
      const current = open ? active : -1
      setActive(current < 0 ? (direction === 1 ? 0 : shown.length - 1) : (current + direction + shown.length) % shown.length)
    }
    if (event.key === 'Enter') {
      if (open && shown[active]) {
        event.preventDefault()
        choose(shown[active])
      } else if (freeText) {
        event.preventDefault()
        setOpen(false)
        onSubmit?.()
      } else if (!open) {
        event.preventDefault()
        showOptions()
      }
    }
  }

  return <div className={`relative min-w-0 ${className}`} ref={root} onBlur={(event) => {
    if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false)
  }}>
    <Field id={id} label={label}><FieldControl>
      {freeText && <Icon name="search" size={17} />}
      <input
        className={`${fieldInput} text-ellipsis`}
        ref={input}
        id={id}
        role="combobox"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        aria-autocomplete="list"
        aria-activedescendant={open && shown[active] ? listId + '-' + active : undefined}
        autoComplete="off"
        placeholder={freeText ? all : open ? 'Cari pilihan…' : all}
        value={displayedValue}
        onFocus={(event) => { if (!freeText && !open) event.target.select() }}
        onClick={() => { if (!open) showOptions() }}
        onKeyDown={handleKey}
        onChange={(event) => {
          setOpen(true)
          setActive(-1)
          if (freeText) onChange(event.target.value)
          else setDraft(event.target.value)
        }}
      />
      <button className="group grid min-h-10.5 w-9.75 shrink-0 cursor-pointer place-items-center rounded-r-lg hover:bg-tint tablet:min-h-touch tablet:w-touch"
        type="button" tabIndex={-1} aria-expanded={open} aria-label={open ? 'Tutup pilihan ' + label : 'Buka pilihan ' + label}
        onMouseDown={(event) => event.preventDefault()}
        onClick={() => {
          input.current?.focus({ preventScroll: true })
          if (open) setOpen(false)
          else showOptions()
        }}><Icon name="down" size={15} className={`group-aria-expanded:rotate-180 motion-safe:transition-transform ${controlMotion}`} /></button>
    </FieldControl></Field>
    <AnimatePresence initial={false}>
      {open && <OptionPanel key="choices" id={listId} label={label}>
        {shown.map((option, index) => <div
          id={listId + '-' + index}
          key={option.value}
          role="option"
          aria-selected={option.value === value}
          data-active={active === index ? '' : undefined}
          className="flex min-h-touch cursor-pointer items-center justify-between gap-2 rounded-lg px-2.25 py-1.5 text-note wrap-anywhere aria-selected:bg-success aria-selected:font-bold aria-selected:text-primary hover:bg-tint hover:inset-shadow-option data-active:bg-tint data-active:inset-shadow-option"
          onMouseDown={(event) => event.preventDefault()}
          onClick={() => choose(option)}
        ><span>{option.label}</span>{option.value === value && <Icon name="check" size={15} />}</div>)}
        {!filtered.length && <div className="p-2.5 text-control text-muted" role="presentation">{freeText ? 'Tidak ada saran jabatan.' : 'Tidak ada pilihan yang cocok.'}</div>}
        {!freeText && filtered.length > 60 && <div className="p-2.5 text-control text-muted" role="presentation">Ketik untuk mencari pilihan lainnya.</div>}
      </OptionPanel>}
    </AnimatePresence>
  </div>
}
