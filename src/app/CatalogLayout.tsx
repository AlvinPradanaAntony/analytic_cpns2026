import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { Icon } from '../ui/Icon'
import { External } from '../ui/Links'
import { contentWidth, controlMotion } from '../ui/styles'
import { pathFor } from './routes'

const navPill = [
  'fixed z-8 grid rounded-full border border-nav-border bg-dark shadow-navigation',
  'desktop:top-1/2 desktop:left-4.75 desktop:w-14.5 desktop:-translate-y-1/2 desktop:gap-1 desktop:p-1.5',
  'tablet:top-2 tablet:left-1/2 tablet:w-catalog-width-tablet tablet:max-w-nav tablet:-translate-x-1/2 tablet:grid-cols-3 tablet:gap-0.75 tablet:p-1',
].join(' ')

const navLink = [
  'group relative flex min-h-touch items-center justify-center gap-1.25 rounded-full font-label text-on-dark tablet:px-1 tablet:text-control narrow:gap-1 narrow:text-label',
  'hover:bg-nav-hover focus-visible:outline-offset-2 focus-visible:outline-lime',
  'aria-[current=page]:bg-lime aria-[current=page]:text-dark aria-[current=page]:hover:bg-lime aria-[current=page]:[&_rect]:fill-current/34',
  'motion-safe:transition-colors',
  controlMotion,
].join(' ')

const navTooltip = [
  'desktop:invisible desktop:absolute desktop:top-1/2 desktop:left-tooltip-gap desktop:z-1 desktop:-translate-x-1 desktop:-translate-y-1/2 desktop:opacity-0',
  'desktop:rounded-lg desktop:bg-dark desktop:px-2.5 desktop:py-1.5 desktop:text-caption desktop:whitespace-nowrap desktop:text-on-dark desktop:shadow-tooltip',
  'desktop:before:absolute desktop:before:inset-y-0 desktop:before:right-full desktop:before:w-4',
  'desktop:after:absolute desktop:after:top-1/2 desktop:after:right-tooltip-tip desktop:after:-translate-y-1/2 desktop:after:border-5 desktop:after:border-transparent desktop:after:border-r-dark desktop:after:border-l-0',
  'desktop:motion-safe:transition',
  controlMotion,
].join(' ')
const showNavTooltip = 'desktop:group-hover:visible desktop:group-hover:translate-x-0 desktop:group-hover:opacity-100 desktop:group-focus-visible:visible desktop:group-focus-visible:translate-x-0 desktop:group-focus-visible:opacity-100'

function Header({ section }: { section: string }) {
  const nav = useRef<HTMLElement>(null)
  const [tooltipDismissed, setTooltipDismissed] = useState(false)
  useEffect(() => {
    function dismissTooltip(event: KeyboardEvent) {
      if (event.key === 'Escape' && nav.current?.querySelector('a:hover, a:focus-visible')) {
        setTooltipDismissed(true)
      }
    }
    window.addEventListener('keydown', dismissTooltip)
    return () => window.removeEventListener('keydown', dismissTooltip)
  }, [])

  const links = [
    { route: 'formasi', label: 'Formasi', icon: 'briefcase' },
    { route: 'instansi', label: 'Instansi', icon: 'building' },
    { route: 'sscasn', label: 'SSCASN', icon: 'server' },
  ] as const
  return <header className={`${contentWidth} flex min-h-20.25 items-center justify-between gap-3 tablet:flex-wrap tablet:gap-y-1 tablet:pt-19.5 tablet:pb-2 narrow:gap-x-1.5`}>
    <a className="inline-flex min-h-touch min-w-0 items-center gap-2.5 font-display text-xl leading-tight font-semibold compact:flex-1 compact:gap-1.5 compact:text-base narrow:text-body"
      href={pathFor('formasi')} aria-label="Formasi CPNS 2026">
      <span className="grid size-9.5 shrink-0 place-items-center rounded-control rounded-br-sm bg-primary text-lime compact:size-7.75 compact:rounded-lg compact:rounded-br-xs">
        <Icon name="archive" className="size-4.75 compact:size-3.75" />
      </span>
      <span>Formasi <strong className="font-extrabold text-accent">CPNS 2026</strong></span>
    </a>
    <nav className={navPill} ref={nav} aria-label="Navigasi utama">
      {links.map(({ route, label, icon }) => <a className={navLink} key={route} href={pathFor(route)} aria-label={label}
        aria-current={section === route ? 'page' : undefined}
        onPointerEnter={() => setTooltipDismissed(false)} onFocus={() => setTooltipDismissed(false)}>
        <Icon name={icon} className="tablet:size-4.25" />
        <span className={tooltipDismissed ? navTooltip : `${navTooltip} ${showNavTooltip}`} aria-hidden="true">{label}</span>
      </a>)}
    </nav>
    <External className="inline-flex min-h-touch shrink-0 items-center justify-center gap-1.75 rounded-full border border-line bg-surface px-3.25 text-caption font-bold whitespace-nowrap hover:border-control-border hover:bg-tint [&>svg]:text-accent compact:px-2 compact:text-badge narrow:gap-1 narrow:px-1.5 narrow:[&>svg]:size-3.25" url="https://sscasn.bkn.go.id/">Portal SSCASN</External>
  </header>
}

export function CatalogLayout({ section, children }: { section: string; children: ReactNode }) {
  return <>
    <a className="fixed top-3 left-3 z-15 -mt-4 -translate-y-full rounded-control bg-surface px-4 py-3 font-bold text-accent focus:mt-0 focus:translate-y-0"
      href="#main-content" onClick={(event) => { event.preventDefault(); document.getElementById('main-content')?.focus() }}>Lewati ke konten</a>
    <Header section={section} />
    <main className={`${contentWidth} min-w-0 flex-1 pt-0.5 pb-16 focus:outline-none stacked:pb-10`} id="main-content" tabIndex={-1}>{children}</main>
    <footer className="border-t border-line text-muted">
      <div className={`${contentWidth} flex min-h-15.75 flex-wrap items-center justify-between gap-x-3.5 text-caption`}>
        <span>Katalog independen Formasi CPNS 2026</span>
        <External className="inline-flex min-h-touch items-center gap-1.25 font-bold hover:underline hover:underline-offset-4" url="https://sscasn.bkn.go.id/">Portal resmi SSCASN</External>
      </div>
    </footer>
  </>
}
