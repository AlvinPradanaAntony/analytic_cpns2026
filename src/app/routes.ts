import { useEffect, useState } from 'react'

const BASE_PATH = import.meta.env.BASE_URL.replace(/\/+$/, '')

function decodeSegment(segment: string) {
  try {
    return decodeURIComponent(segment)
  } catch {
    return segment
  }
}

function route() {
  let pathname = window.location.pathname
  let search = window.location.search

  if (window.location.hash.startsWith('#/')) {
    const [hashPath = '/formasi', hashQuery = ''] = window.location.hash.slice(1).split('?')
    pathname = hashPath
    search = hashQuery ? '?' + hashQuery : ''
  } else if (BASE_PATH && pathname.startsWith(BASE_PATH)) {
    pathname = pathname.slice(BASE_PATH.length) || '/'
  }

  const segments = pathname.split('/').filter(Boolean)
  if (segments.length > 2) {
    return { section: 'not-found', id: undefined, params: new URLSearchParams(search) }
  }

  const [section = '', id] = segments
  return {
    section: section ? decodeSegment(section) : 'formasi',
    id: id ? decodeSegment(id) : undefined,
    params: new URLSearchParams(search),
  }
}

export type Route = ReturnType<typeof route>

export function pathFor(path: string, params?: URLSearchParams) {
  const cleanPath = path.replace(/^\/+/, '')
  const pathname = cleanPath ? `${BASE_PATH}/${cleanPath}` : `${BASE_PATH}/`
  return pathname + (params?.size ? '?' + params.toString() : '')
}

export function detailLink(id: string, location: Route) {
  const params = new URLSearchParams(location.params)
  if (location.section !== 'formasi') {
    params.set('asal', location.section)
    if (location.id) params.set('instansiAsal', location.id)
  }
  return pathFor('formasi/' + encodeURIComponent(id), params)
}

export function focusResults(id = 'result-heading') {
  const target = document.getElementById(id)
  target?.focus({ preventScroll: true })
  target?.scrollIntoView({ block: 'start' })
}

export function useCatalogRoute() {
  const [location, setLocation] = useState(route)

  useEffect(() => {
    const syncRoute = (resetScroll: boolean) => {
      setLocation(route())
      if (resetScroll) {
        document.getElementById('main-content')?.focus({ preventScroll: true })
        window.scrollTo(0, 0)
      }
    }

    if (window.location.hash.startsWith('#/')) {
      window.history.replaceState(null, '', `${BASE_PATH}${window.location.hash.slice(1)}`)
    }

    const handlePopState = () => syncRoute(true)

    const handleDocumentClick = (event: MouseEvent) => {
      if (
        event.defaultPrevented ||
        event.button !== 0 ||
        event.metaKey ||
        event.ctrlKey ||
        event.shiftKey ||
        event.altKey
      ) {
        return
      }
      const target = event.target
      if (!(target instanceof Element)) return
      const anchor = target.closest('a[href]')
      if (!(anchor instanceof HTMLAnchorElement)) return
      if (anchor.target && anchor.target !== '_self') return
      if (anchor.hasAttribute('download')) return

      const rawHref = anchor.getAttribute('href')
      if (!rawHref || rawHref.startsWith('#')) return

      let url: URL
      try {
        url = new URL(anchor.href, window.location.origin)
      } catch {
        return
      }
      if (url.origin !== window.location.origin || url.pathname.startsWith('/api/')) return

      const next = url.pathname + url.search + url.hash
      const current = window.location.pathname + window.location.search + window.location.hash
      event.preventDefault()
      if (next === current) {
        window.scrollTo(0, 0)
        return
      }
      window.history.pushState(null, '', next)
      syncRoute(true)
    }

    window.addEventListener('popstate', handlePopState)
    document.addEventListener('click', handleDocumentClick)
    return () => {
      window.removeEventListener('popstate', handlePopState)
      document.removeEventListener('click', handleDocumentClick)
    }
  }, [])

  function setParams(params: URLSearchParams) {
    const path = location.id ? `${location.section}/${encodeURIComponent(location.id)}` : location.section
    window.history.replaceState(null, '', pathFor(path, params))
    setLocation(route())
  }

  return { location, setParams }
}
