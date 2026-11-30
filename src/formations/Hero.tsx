import { useEffect, useState } from 'react'
import { useReducedMotion } from 'motion/react'
import * as m from 'motion/react-m'
import { focusResults } from '../app/routes'
import { formatDate } from '../catalog'
import type { Catalog } from '../catalog'
import { Button } from '../ui/Button'
import { External } from '../ui/Links'
import { Icon } from '../ui/Icon'
import { motionDuration } from '../ui/styles'

const scheduleDay = new Intl.DateTimeFormat('id-ID', { day: '2-digit', timeZone: 'Asia/Jakarta' })
const scheduleMonth = new Intl.DateTimeFormat('id-ID', { month: 'short', timeZone: 'Asia/Jakarta' })
const dateKey = new Intl.DateTimeFormat('sv-SE', { year: 'numeric', month: '2-digit', day: '2-digit', timeZone: 'Asia/Jakarta' })

const ticket = [
  'relative isolate z-0 rounded-ticket bg-ticket px-5.25 pt-4.75 pb-1.75 text-dark mask-(--mask-image-ticket) mask-intersect',
  'before:pointer-events-none before:absolute before:-top-36.25 before:-right-16.25 before:-z-1 before:size-71.25 before:rounded-full before:bg-ticket-pattern',
  'after:pointer-events-none after:absolute after:inset-x-3 after:top-ticket-tear after:border-t after:border-dashed after:border-ticket-perforation',
  'stacked:rounded-ticket-stacked stacked:px-3.75 stacked:pt-3 stacked:pb-1 stacked:mask-(--mask-image-ticket-stacked) stacked:before:-right-11.5 stacked:after:top-ticket-tear-stacked',
].join(' ')

export function Hero({ data }: { data: Catalog }) {
  const reduced = useReducedMotion()
  const { national, year } = data
  const [today, setToday] = useState(() => dateKey.format(new Date()))
  useEffect(() => {
    const timer = window.setInterval(() => setToday(dateKey.format(new Date())), 60_000)
    return () => window.clearInterval(timer)
  }, [])
  if (!national) return null
  const status = today < national.opens ? 'Belum dibuka' : today > national.closes ? 'Pendaftaran ditutup' : 'Pendaftaran dibuka'
  return <m.section className="relative isolate grid min-h-hero-height grid-cols-hero items-center gap-hero-gap overflow-hidden rounded-hero bg-dark px-hero-inset py-9.5 text-surface before:absolute before:inset-0 before:-z-1 before:bg-hero-glow tablet:min-h-hero-height-tablet tablet:gap-7 stacked:grid-cols-1 stacked:gap-5.25 stacked:rounded-hero-stacked stacked:p-5.75 compact:p-4.25"
    aria-labelledby="home-title" initial={reduced ? false : { opacity: .8, y: 6 }} animate={{ opacity: 1, y: 0 }}
    transition={{ duration: reduced ? 0 : motionDuration.entrance }}>
    <div>
      <h1 className="font-display text-hero leading-hero font-bold tracking-display stacked:text-hero-stacked compact:text-hero-compact" id="home-title">
        Temukan formasi<br /><span className="text-lime">CPNS {year}.</span>
      </h1>
      <p className="mt-4 mb-5.5 max-w-hero-copy text-hero-copy text-on-dark stacked:mt-3 stacked:mb-3.75 stacked:text-hero-copy-stacked">Cari jabatan yang sesuai dengan pendidikan dan lokasi yang kamu inginkan.</p>
      <Button tone="lime" onClick={() => focusResults('job-search')}>
        Jelajahi formasi <Icon name="arrowDown" />
      </Button>
    </div>
    <div className={ticket}>
      <div className="flex flex-wrap items-center justify-between gap-1.75 text-control font-bold narrow:text-label">
        <span className="flex items-center gap-1.75"><Icon name="calendar" size={17} /> Jadwal pendaftaran</span>
        <span className="rounded-full bg-ticket-status px-2 py-1 text-ticket-badge font-emphasis text-on-ticket-status narrow:text-ticket-badge-narrow">{status}</span>
      </div>
      <dl className="mt-5 grid min-h-22.5 grid-cols-2 stacked:mt-3 stacked:min-h-18.75">
        {[[national.opens, 'Mulai'], [national.closes, 'Berakhir']].map(([date, label]) => <div className="self-start not-first:border-l not-first:border-ticket-line not-first:pl-4.25" key={label}>
          <dt className="text-label font-label text-ticket-muted">{label}</dt>
          <dd className="font-display text-base leading-ticket font-label whitespace-nowrap tabular-nums"><time dateTime={date} aria-label={formatDate(date)}>
            <strong className="text-5xl leading-none font-emphasis tracking-display stacked:text-4xl">{scheduleDay.format(new Date(date))}</strong> {scheduleMonth.format(new Date(date))}
          </time></dd>
        </div>)}
      </dl>
      <External className="inline-flex min-h-touch items-center gap-1.5 pt-1.5 text-caption font-bold hover:underline hover:underline-offset-4" url={national.scheduleSource} iconSize={14}>Jadwal di SSCASN</External>
    </div>
  </m.section>
}
