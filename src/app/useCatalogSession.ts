import { useEffect, useRef, useState } from 'react'
import {
  loadLiveCatalog,
  probeSscasnConnection,
  readSscasnStatus,
  subscribeCatalogUpdates,
  triggerSscasnSync,
} from '../catalog'
import type { Catalog, LiveSyncReport, SscasnProbeResult, SscasnProgress } from '../catalog'

export type SyncState =
  | { phase: 'idle' }
  | { phase: 'probing'; message: string; report?: LiveSyncReport }
  | { phase: 'confirmSlow'; probe: SscasnProbeResult; report?: LiveSyncReport }
  | { phase: 'loading'; stage?: string; message?: string; progress?: SscasnProgress | null; report?: LiveSyncReport }
  | { phase: 'error'; message: string; retryAfterSeconds?: number; report?: LiveSyncReport }
  | { phase: 'ready'; report: LiveSyncReport }

export function useCatalogSession() {
  const [data, setData] = useState<Catalog | null>(null)
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [syncState, setSyncState] = useState<SyncState>({ phase: 'idle' })
  const syncInFlight = useRef(false)
  const lastPollAt = useRef(0)
  const lastReportRef = useRef<LiveSyncReport | null>(null)

  useEffect(() => {
    let active = true
    let syncEventVersion = 0
    const STALE_VISIBLE_MS = 5 * 60 * 1000

    async function refreshFromBackend() {
      if (syncInFlight.current) return
      if (Date.now() - lastPollAt.current < 1500) return
      lastPollAt.current = Date.now()
      try {
        const catalog = await loadLiveCatalog(undefined, true)
        if (active && !syncInFlight.current) {
          setData(catalog)
          setFailed(false)
        }
      } catch {
        // Keep the current catalog if a background refresh fails.
      }
      const statusVersion = syncEventVersion
      try {
        const status = await readSscasnStatus(undefined, true)
        if (status.report) lastReportRef.current = status.report
        if (active && !syncInFlight.current && statusVersion === syncEventVersion) {
          setSyncState((prev) => {
            if (status.inFlight) {
              return {
                phase: 'loading',
                stage: status.progress?.stage,
                message: status.progress?.message,
                progress: status.progress,
                report: lastReportRef.current ?? undefined,
              }
            }
            if (prev.phase === 'loading' || prev.phase === 'probing') {
              return status.report ? { phase: 'ready', report: status.report } : { phase: 'idle' }
            }
            return status.report ? { phase: 'ready', report: status.report } : prev
          })
        }
      } catch {
        // Ignore background status refresh failure
      }
    }

    lastPollAt.current = Date.now()
    loadLiveCatalog()
      .then((catalog) => {
        if (active) {
          setData(catalog)
          setFailed(false)
        }
      })
      .catch(() => {
        if (active) setFailed(true)
      })
    readSscasnStatus()
      .then((status) => {
        if (!active) return
        if (status.report) lastReportRef.current = status.report
        setSyncState((prev) => {
          if (prev.phase !== 'idle') return prev
          if (status.inFlight) {
            return {
              phase: 'loading',
              stage: status.progress?.stage,
              message: status.progress?.message,
              progress: status.progress,
              report: lastReportRef.current ?? undefined,
            }
          }
          return status.report ? { phase: 'ready', report: status.report } : prev
        })
      })
      .catch((error) => {
        if (!active) return
        setSyncState((prev) => (prev.phase === 'idle'
          ? { phase: 'error', message: error instanceof Error ? error.message : 'Status sinkronisasi SSCASN gagal dimuat.' }
          : prev))
      })

    const unsubscribe = subscribeCatalogUpdates(
      () => {
        if (active) {
          void refreshFromBackend()
        }
      },
      (progress) => {
        if (!active) return
        syncEventVersion += 1
        setSyncState({
          phase: 'loading',
          stage: progress.stage,
          message: progress.message,
          progress,
          report: lastReportRef.current ?? undefined,
        })
      },
      (report) => {
        if (!active) return
        syncEventVersion += 1
        if (report) lastReportRef.current = report
        if (syncInFlight.current) return
        setSyncState(report
          ? { phase: 'ready', report }
          : {
              phase: 'error',
              message: 'Server SSCASN BKN gagal merespons atau overload. Data terakhir tetap dipertahankan.',
              report: lastReportRef.current ?? undefined,
            })
      },
    )

    const onVisible = () => {
      if (active && document.visibilityState === 'visible' && Date.now() - lastPollAt.current >= STALE_VISIBLE_MS) {
        void refreshFromBackend()
      }
    }
    document.addEventListener('visibilitychange', onVisible)

    return () => {
      active = false
      unsubscribe()
      document.removeEventListener('visibilitychange', onVisible)
    }
  }, [attempt])

  async function executeLiveSync() {
    if (syncInFlight.current) return
    syncInFlight.current = true
    setSyncState({
      phase: 'loading',
      stage: 'fetching_sscasn',
      message: 'Menghubungi layanan sinkronisasi SSCASN…',
      progress: {
        stage: 'fetching_sscasn',
        message: 'Menghubungi API resmi SSCASN BKN…',
        step: 1,
        totalSteps: 4,
        percent: 5,
      },
      report: lastReportRef.current ?? undefined,
    })
    try {
      const payload = await triggerSscasnSync()
      lastPollAt.current = Date.now()
      if (payload.catalog) {
        setData(payload.catalog)
      }
      if (payload.ok && payload.report) {
        lastReportRef.current = payload.report
        setSyncState({ phase: 'ready', report: payload.report })
      } else {
        setSyncState({
          phase: 'error',
          message: payload.message || payload.error || 'Server SSCASN BKN sedang overload atau gagal merespons.',
          report: lastReportRef.current ?? undefined,
        })
      }
    } catch (error) {
      setSyncState({
        phase: 'error',
        message: error instanceof Error ? error.message : 'Layanan sinkronisasi belum tersedia.',
        report: lastReportRef.current ?? undefined,
      })
    } finally {
      syncInFlight.current = false
    }
  }

  async function runLiveSync() {
    if (syncInFlight.current) return
    syncInFlight.current = true
    setSyncState({
      phase: 'probing',
      message: 'Memeriksa kecepatan & stabilitas server SSCASN BKN…',
      report: lastReportRef.current ?? undefined,
    })
    try {
      const probe = await probeSscasnConnection()
      syncInFlight.current = false
      if (probe.status === 'cooldown' || probe.status === 'rate_limited') {
        setSyncState({
          phase: 'error',
          message: probe.message,
          retryAfterSeconds: probe.retryAfterSeconds,
          report: lastReportRef.current ?? undefined,
        })
        return
      }
      if (probe.status === 'slow' || probe.status === 'unstable') {
        setSyncState({
          phase: 'confirmSlow',
          probe,
          report: lastReportRef.current ?? undefined,
        })
        return
      }
      await executeLiveSync()
    } catch {
      syncInFlight.current = false
      await executeLiveSync()
    }
  }

  function confirmSlowSync() {
    void executeLiveSync()
  }

  function cancelSlowSync() {
    if (lastReportRef.current) {
      setSyncState({ phase: 'ready', report: lastReportRef.current })
    } else {
      setSyncState({ phase: 'idle' })
    }
  }

  function retryCatalog() {
    setFailed(false)
    setAttempt((value) => value + 1)
  }

  return { data, setData, failed, retryCatalog, syncState, runLiveSync, confirmSlowSync, cancelSlowSync }
}
