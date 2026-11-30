from __future__ import annotations

import asyncio
import logging
import os
from hmac import compare_digest
from math import ceil
from time import monotonic
from collections.abc import AsyncIterable
from contextlib import asynccontextmanager
from typing import Any, Literal

import uvicorn
from fastapi import FastAPI, Header, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.sse import EventSourceResponse, ServerSentEvent

from . import db
from .agencies import SourceFetchError, fetch_agency
from .parsers import now_wib_iso
from .registry import AGENCIES_BY_ID
from .sscasn import (
    SSCASN_CACHE_MAX_AGE_SECONDS,
    fetch_all_agencies,
    persist_official_fetches,
    probe_sscasn_connection,
    sync_sscasn,
)
from .store import (
    init_storage,
    load_catalog,
    load_catalog_index,
    load_catalog_summary,
    load_formasi_facets,
    load_formation,
    load_live_sync_report,
    query_formasi,
)

logger = logging.getLogger("cpns2026.server")

DEFAULT_CRON_HOURS = float(os.environ.get("CRON_INTERVAL_HOURS", "5"))

# Process-wide coordination primitives to prevent race conditions & duplicate stacked clicks
_catalog_write_lock = asyncio.Lock()
_inflight_agencies: dict[str, asyncio.Task[tuple[int, dict[str, Any]]]] = {}
_inflight_sscasn: asyncio.Task[tuple[int, dict[str, Any]]] | None = None
_inflight_cron: asyncio.Task[dict[str, Any]] | None = None
_sse_subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
_catalog_version: int = 0
_last_event_at: str | None = None
_sscasn_progress: dict[str, Any] | None = None
_FACETS_CACHE: dict[tuple[str, tuple[str, ...] | None], tuple[float, dict[str, Any]]] = {}
_public_refresh_after: dict[str, float] = {}
_INDEX_FORMATION_FIELDS = ("id", "agencyId", "title", "location", "qualifications", "allocations", "total", "verification")


def _catalog_index_view(catalog: dict[str, Any]) -> dict[str, Any]:
    rows = [{key: row[key] for key in _INDEX_FORMATION_FIELDS if key in row} for row in catalog.get("formasi", [])]
    return {**catalog, "formasi": rows}


def _broadcast_sse(payload: dict[str, Any]) -> None:
    for queue in list(_sse_subscribers):
        if queue.full():
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            queue.put_nowait(payload)
        except asyncio.QueueFull:
            pass


def _publish_catalog_event(reason: str, *, agency_id: str | None = None) -> dict[str, Any]:
    global _catalog_version, _last_event_at
    _catalog_version += 1
    _last_event_at = now_wib_iso()
    _FACETS_CACHE.clear()
    payload: dict[str, Any] = {
        "version": _catalog_version,
        "reason": reason,
        "checkedAtIso": _last_event_at,
    }
    if agency_id:
        payload["agencyId"] = agency_id
    _broadcast_sse(payload)
    return payload


def _publish_sscasn_progress(stage: str, message: str, **meta: Any) -> None:
    global _sscasn_progress
    payload: dict[str, Any] = {
        "stage": stage,
        "message": message,
        "updatedAtIso": now_wib_iso(),
    }
    for key in ("step", "totalSteps", "percent", "bytesDownloaded", "totalBytes", "speedBps", "isSlow"):
        if key in meta and meta[key] is not None:
            payload[key] = meta[key]
    _sscasn_progress = payload
    _broadcast_sse({"_event": "sscasn-progress", **_sscasn_progress})


async def _execute_agency_fetch(agency_id: str) -> tuple[int, dict[str, Any]]:
    if agency_id not in AGENCIES_BY_ID:
        return 404, {"ok": False, "error": f"Instansi '{agency_id}' tidak ditemukan."}

    try:
        fetched = await fetch_agency(agency_id)
        async with _catalog_write_lock:
            saved = await run_in_threadpool(persist_official_fetches, {agency_id: fetched})
        _publish_catalog_event("agency-fetch", agency_id=agency_id)
        return 200, {
            "ok": True,
            "agency": fetched["agency"],
            "formationsCount": len(fetched["formations"]),
            "status": fetched["status"],
            "checkedAt": fetched["checkedAt"],
            "checkedAtIso": now_wib_iso(),
            "message": fetched["message"],
            "catalog": _catalog_index_view(saved),
        }
    except SourceFetchError as exc:
        catalog = await run_in_threadpool(load_catalog)
        return 502, {
            "ok": False,
            "preserved": True,
            "error": str(exc),
            "message": f"Pengambilan gagal: {exc}. Data valid terakhir tetap dipertahankan.",
            "checkedAtIso": now_wib_iso(),
            "catalog": _catalog_index_view(catalog),
        }
    except Exception as exc:
        logger.exception("Unexpected error fetching %s", agency_id)
        catalog = await run_in_threadpool(load_catalog)
        return 500, {
            "ok": False,
            "preserved": True,
            "error": str(exc),
            "message": f"Kesalahan internal saat Fetch: {exc}. Data valid terakhir tetap dipertahankan.",
            "checkedAtIso": now_wib_iso(),
            "catalog": _catalog_index_view(catalog),
        }
    finally:
        _public_refresh_after[f"agency:{agency_id}"] = monotonic() + 60


async def _execute_sscasn_sync() -> tuple[int, dict[str, Any]]:
    global _sscasn_progress
    completed_report = None
    try:
        result = await sync_sscasn(
            max_cache_age=SSCASN_CACHE_MAX_AGE_SECONDS,
            write_lock=_catalog_write_lock,
            on_progress=_publish_sscasn_progress,
        )
        completed_report = result["report"]
        if result.get("unchanged"):
            return 200, {
                "ok": True,
                "unchanged": True,
                "report": result["report"],
            }
        _publish_catalog_event("sscasn-sync")
        return 200, {
            "ok": True,
            "unchanged": False,
            "report": result["report"],
            "catalog": _catalog_index_view(result["catalog"]),
        }
    except SourceFetchError as exc:
        catalog = await run_in_threadpool(load_catalog)
        return 502, {
            "ok": False,
            "preserved": True,
            "error": str(exc),
            "message": f"{exc} Silakan coba lagi beberapa saat lagi. Data valid terakhir tetap dipertahankan.",
            "catalog": _catalog_index_view(catalog),
        }
    except Exception as exc:
        logger.exception("Unexpected error during SSCASN sync")
        catalog = await run_in_threadpool(load_catalog)
        return 500, {
            "ok": False,
            "preserved": True,
            "error": str(exc),
            "message": f"Kesalahan internal saat sinkronisasi SSCASN: {exc}.",
            "catalog": _catalog_index_view(catalog),
        }
    finally:
        _public_refresh_after["sscasn"] = monotonic() + 60
        _sscasn_progress = None
        _broadcast_sse({"_event": "sscasn-finished", "report": completed_report})


async def run_scheduled_refresh() -> dict[str, Any]:
    """Fetch all 24 verified agencies concurrently via Scrapling/httpx, then sync SSCASN under write lock."""
    outcomes = await fetch_all_agencies(fetch_agency)
    updated = {aid: result for aid, result in outcomes.items() if not isinstance(result, Exception)}
    failed = [aid for aid, result in outcomes.items() if isinstance(result, Exception)]
    if updated:
        async with _catalog_write_lock:
            await run_in_threadpool(persist_official_fetches, updated)
        _publish_catalog_event("cron-refresh")

    sync_code, sync_payload = await _coalesced_sscasn_sync()
    summary = {
        "ok": sync_code == 200,
        "checkedAtIso": now_wib_iso(),
        "updatedAgencies": len(updated),
        "failedAgencies": failed,
        "sscasnOk": sync_code == 200,
        "catalog": sync_payload.get("catalog"),
        "report": sync_payload.get("report"),
    }
    logger.info("Scheduled refresh complete: updated=%d failed=%d sscasn=%s", len(updated), len(failed), sync_code)
    return summary


async def _coalesced_agency_fetch(agency_id: str) -> tuple[int, dict[str, Any]]:
    if agency_id not in AGENCIES_BY_ID:
        return 404, {"ok": False, "error": f"Instansi '{agency_id}' tidak ditemukan."}

    task = _inflight_agencies.get(agency_id)
    if task is None or task.done():
        task = asyncio.create_task(_execute_agency_fetch(agency_id))
        _inflight_agencies[agency_id] = task
        try:
            return await asyncio.shield(task)
        finally:
            if _inflight_agencies.get(agency_id) is task and task.done():
                _inflight_agencies.pop(agency_id, None)
    return await asyncio.shield(task)


async def _coalesced_sscasn_sync() -> tuple[int, dict[str, Any]]:
    global _inflight_sscasn
    if _inflight_sscasn is None or _inflight_sscasn.done():
        _inflight_sscasn = asyncio.create_task(_execute_sscasn_sync())
        try:
            return await asyncio.shield(_inflight_sscasn)
        finally:
            if _inflight_sscasn is not None and _inflight_sscasn.done():
                _inflight_sscasn = None
    return await asyncio.shield(_inflight_sscasn)


async def _coalesced_cron_refresh() -> dict[str, Any]:
    global _inflight_cron
    if _inflight_cron is None or _inflight_cron.done():
        _inflight_cron = asyncio.create_task(run_scheduled_refresh())
        try:
            return await asyncio.shield(_inflight_cron)
        finally:
            if _inflight_cron is not None and _inflight_cron.done():
                _inflight_cron = None
    return await asyncio.shield(_inflight_cron)


async def _cron_loop(interval_seconds: float, app: FastAPI) -> None:
    while True:
        try:
            await asyncio.sleep(interval_seconds)
            summary = await _coalesced_cron_refresh()
            app.state.last_cron_at = summary["checkedAtIso"]
        except asyncio.CancelledError:
            break
        except Exception:
            logger.exception("Error inside 5-hour cron refresh loop")


@asynccontextmanager
async def lifespan(app: FastAPI):
    backend = await run_in_threadpool(init_storage)
    app.state.storage_backend = backend
    app.state.last_cron_at = None
    app.state.shutdown_event = asyncio.Event()
    _FACETS_CACHE.clear()
    _public_refresh_after.clear()

    cron_hours = float(os.environ.get("CRON_INTERVAL_HOURS", str(DEFAULT_CRON_HOURS)))
    cron_task: asyncio.Task[None] | None = None
    if cron_hours > 0:
        cron_task = asyncio.create_task(_cron_loop(cron_hours * 3600, app))
    app.state.cron_interval_hours = cron_hours
    logger.info("CPNS 2026 API initialized storage=%s cron_hours=%s", backend, cron_hours)
    yield
    app.state.shutdown_event.set()
    for queue in list(_sse_subscribers):
        try:
            queue.put_nowait({"shutdown": True})
        except asyncio.QueueFull:
            pass
    if cron_task is not None:
        cron_task.cancel()
        try:
            await cron_task
        except asyncio.CancelledError:
            pass
    await run_in_threadpool(db.close_pool)


app = FastAPI(
    title="Formasi CPNS 2026 API",
    description="API backend FastAPI untuk katalog formasi, Fetch Scrapling AsyncFetcher + PyMuPDF, sinkronisasi SSCASN httpx.AsyncClient, single-flight lock, dan cron 5 jam.",
    version="1.1.0",
    lifespan=lifespan,
)

cors_env = os.environ.get("CORS_ORIGINS", "*").strip()
allow_origins = [o.strip() for o in cors_env.split(",") if o.strip()] or ["*"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allow_origins,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


@app.get("/")
async def root() -> dict[str, Any]:
    return {
        "service": "formasi-cpns-2026-api",
        "docs": "/docs",
        "health": "/api/health",
        "storage": getattr(app.state, "storage_backend", "neon" if db.is_postgres_enabled() else "unconfigured"),
        "cronIntervalHours": getattr(app.state, "cron_interval_hours", DEFAULT_CRON_HOURS),
    }


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {
        "ok": True,
        "service": "cpns2026-fastapi",
        "storage": getattr(app.state, "storage_backend", "neon" if db.is_postgres_enabled() else "unconfigured"),
        "cronIntervalHours": getattr(app.state, "cron_interval_hours", DEFAULT_CRON_HOURS),
        "lastCronAt": getattr(app.state, "last_cron_at", None),
        "time": now_wib_iso(),
    }


@app.get("/api/catalog")
async def get_catalog(view: str | None = None) -> JSONResponse:
    if view == "summary":
        catalog = await run_in_threadpool(load_catalog_summary)
        return JSONResponse(catalog)
    if view == "index":
        catalog = await run_in_threadpool(load_catalog_index)
        return JSONResponse(_catalog_index_view(catalog))
    catalog = await run_in_threadpool(load_catalog)
    return JSONResponse(catalog)


def _parse_agency_ids_param(agency_ids: str | None) -> list[str] | None:
    if agency_ids is None:
        return None
    parts = [part.strip() for part in agency_ids.split(",") if part.strip()]
    return parts


@app.get("/api/formations")
async def get_formations_page(
    page: int = 1,
    limit: int = 12,
    jabatan: str = "",
    instansi: str = "",
    agencyIds: str | None = None,
    lokasi: str = "",
    jenis: str = "",
    jenjang: str = "",
    jurusan: str = "",
    tahapan: Literal["full_cat", "cat_non_cat", "skb_tambahan"] | None = None,
) -> JSONResponse:
    parsed_ids = _parse_agency_ids_param(agencyIds)
    payload = await run_in_threadpool(
        query_formasi,
        page=page,
        limit=limit,
        jabatan=jabatan,
        instansi=instansi,
        agency_ids=parsed_ids,
        lokasi=lokasi,
        jenis=jenis,
        jenjang=jenjang,
        jurusan=jurusan,
        tahapan=tahapan or "",
    )
    return JSONResponse(payload)


@app.get("/api/formations/facets")
async def get_formations_facets(
    instansi: str = "",
    agencyIds: str | None = None,
) -> JSONResponse:
    parsed_ids = _parse_agency_ids_param(agencyIds)
    cache_key = (instansi, tuple(sorted(set(parsed_ids))) if parsed_ids is not None else None)
    cached = _FACETS_CACHE.get(cache_key)
    if cached and cached[0] > monotonic():
        return JSONResponse(cached[1])
    version = _catalog_version
    facets = await run_in_threadpool(
        load_formasi_facets,
        instansi=instansi,
        agency_ids=parsed_ids,
    )
    if version == _catalog_version:
        if len(_FACETS_CACHE) >= 128:
            _FACETS_CACHE.pop(next(iter(_FACETS_CACHE)))
        _FACETS_CACHE[cache_key] = (monotonic() + 60, facets)
    return JSONResponse(facets)


@app.get("/api/formations/{formation_id}")
async def get_formation_detail(formation_id: str) -> JSONResponse:
    row = await run_in_threadpool(load_formation, formation_id)
    if row is None:
        return JSONResponse({"error": "Formasi tidak ditemukan."}, status_code=404)
    return JSONResponse(row)


@app.get("/api/sscasn/status")
async def get_sscasn_status() -> dict[str, Any]:
    report = await run_in_threadpool(load_live_sync_report)
    in_flight = _inflight_sscasn is not None and not _inflight_sscasn.done()
    return {
        "ok": True,
        "report": report,
        "inFlight": in_flight,
        "progress": _sscasn_progress if in_flight else None,
    }


@app.get("/api/sscasn/probe")
async def get_sscasn_probe() -> dict[str, Any]:
    if _inflight_sscasn is not None and not _inflight_sscasn.done():
        return {
            "ok": True,
            "status": "in_flight",
            "cachedFresh": False,
            "message": "Sinkronisasi SSCASN sedang berjalan di server.",
        }
    remaining = ceil(_public_refresh_after.get("sscasn", 0) - monotonic())
    if remaining > 0:
        return {
            "ok": False,
            "status": "cooldown",
            "cachedFresh": False,
            "retryAfterSeconds": remaining,
            "message": f"Pembaruan baru saja dijalankan. Coba lagi dalam {remaining} detik.",
        }
    return await probe_sscasn_connection(max_age_seconds=SSCASN_CACHE_MAX_AGE_SECONDS)


@app.get("/api/events", response_class=EventSourceResponse)
async def stream_catalog_events(request: Request, once: bool = False) -> AsyncIterable[ServerSentEvent]:
    """Stream SSE UI invalidation events whenever cron, fetch, or sync updates catalog data."""
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=16)
    _sse_subscribers.add(queue)
    shutdown_event: asyncio.Event | None = getattr(request.app.state, "shutdown_event", None)
    try:
        in_flight = _inflight_sscasn is not None and not _inflight_sscasn.done()
        yield ServerSentEvent(
            event="ready",
            id=str(_catalog_version),
            retry=10000,
            data={
                "version": _catalog_version,
                "checkedAtIso": _last_event_at,
                "sscasnInFlight": in_flight,
                "sscasnProgress": _sscasn_progress if in_flight else None,
            },
        )
        if once:
            return
        while not (shutdown_event and shutdown_event.is_set()):
            if await request.is_disconnected():
                break
            try:
                payload = await asyncio.wait_for(queue.get(), timeout=25.0)
            except TimeoutError:
                yield ServerSentEvent(comment="keepalive")
                continue
            if payload.get("shutdown"):
                break
            event_name = payload.get("_event", "catalog-updated")
            event_data = {k: v for k, v in payload.items() if k != "_event"}
            event_id = str(event_data["version"]) if "version" in event_data else None
            yield ServerSentEvent(
                event=event_name,
                id=event_id,
                data=event_data,
            )
    finally:
        _sse_subscribers.discard(queue)


def _public_refresh_limit(key: str) -> JSONResponse | None:
    remaining = ceil(_public_refresh_after.get(key, 0) - monotonic())
    if remaining <= 0:
        return None
    return JSONResponse(
        {"ok": False, "message": f"Pembaruan baru saja dijalankan. Coba lagi dalam {remaining} detik."},
        status_code=429,
        headers={"Retry-After": str(remaining)},
    )


@app.post("/api/agencies/{agency_id}/fetch")
async def post_agency_fetch(agency_id: str) -> JSONResponse:
    limited = _public_refresh_limit(f"agency:{agency_id}")
    if limited is not None:
        return limited
    status_code, payload = await _coalesced_agency_fetch(agency_id)
    return JSONResponse(payload, status_code=status_code)


@app.post("/api/sscasn/sync")
async def post_sscasn_sync() -> JSONResponse:
    limited = _public_refresh_limit("sscasn")
    if limited is not None:
        return limited
    status_code, payload = await _coalesced_sscasn_sync()
    return JSONResponse(payload, status_code=status_code)


@app.post("/api/cron/refresh")
async def post_cron_refresh(authorization: str | None = Header(default=None)) -> JSONResponse:
    secret = (os.environ.get("CRON_SECRET") or "").strip()
    if not secret:
        return JSONResponse({"ok": False, "error": "Cron refresh belum dikonfigurasi."}, status_code=503)
    if not compare_digest((authorization or "").encode(), f"Bearer {secret}".encode()):
        return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
    summary = await _coalesced_cron_refresh()
    app.state.last_cron_at = summary["checkedAtIso"]
    return JSONResponse(
        {
            "ok": summary["ok"],
            "checkedAtIso": summary["checkedAtIso"],
            "updatedAgencies": summary["updatedAgencies"],
            "failedAgencies": summary["failedAgencies"],
            "sscasnOk": summary["sscasnOk"],
        },
        status_code=200 if summary["ok"] else 502,
    )


def main() -> None:
    port = int(os.environ.get("PORT", "8787"))
    uvicorn.run(app, host="0.0.0.0", port=port, log_level="info")


if __name__ == "__main__":
    main()
