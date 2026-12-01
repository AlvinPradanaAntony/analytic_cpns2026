import { useState } from 'react'
import assets from '../agency-logos.json'
import type { Agency } from '../catalog'

const logoSizes = {
  directory: { frame: 'size-14.5 rounded-xl compact:size-11', image: 'size-touch compact:size-8' },
  heading: { frame: 'size-18 rounded-xl stacked:size-14 compact:size-12', image: 'size-13 stacked:size-10.5 compact:size-9' },
  compact: { frame: 'size-9 rounded-lg', image: 'size-6.75' },
}

export function AgencyLogo({ agency, size = 'directory', className = '' }: {
  agency: Pick<Agency, 'id' | 'short'>
  size?: keyof typeof logoSizes
  className?: string
}) {
  const [brokenId, setBrokenId] = useState<string>()
  const hasLogo = Object.hasOwn(assets, agency.id) && brokenId !== agency.id
  return <span className={`grid shrink-0 place-items-center border border-line bg-white ${logoSizes[size].frame} ${className}`} aria-hidden="true">
    {hasLogo
      ? <img className={`object-contain ${logoSizes[size].image}`} src={import.meta.env.BASE_URL + 'logos/' + agency.id + '.webp'} alt="" width="44" height="44"
        loading="lazy" decoding="async" onError={() => setBrokenId(agency.id)} />
      : <span className="font-display text-caption font-emphasis text-accent">{agency.short.replace(/[^A-Z]/g, '').slice(0, 5) || agency.short.slice(0, 4)}</span>}
  </span>
}
