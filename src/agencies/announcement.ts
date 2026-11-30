import type { Agency } from '../catalog'

function officialSource(value: string) {
  let url: URL
  try {
    url = new URL(value)
  } catch {
    return null
  }
  return url.protocol === 'https:' && !/(^|\.)sscasn\.bkn\.go\.id$/.test(url.hostname)
    ? url.href
    : null
}

export function hasOfficialAnnouncement(agency: Agency) {
  if (agency.status !== 'published') return false

  const source = officialSource(agency.source)
  if (source && source !== officialSource(agency.url)) return true

  return agency.docs.some((doc) =>
    (doc.category === 'pengumuman' || doc.category === 'formasi' || (doc.category === undefined && doc.format !== 'Portal'))
    && officialSource(doc.url) !== null,
  )
}
