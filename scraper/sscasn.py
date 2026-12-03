from __future__ import annotations

import asyncio
import contextvars
import hashlib
import importlib.util
import inspect
import json
import re
import time
from collections import Counter
from collections.abc import Callable, Sequence
from typing import Any, Awaitable

import httpx
from scrapling.fetchers import AsyncFetcher

try:
    import orjson
except ImportError:  # pragma: no cover - optional speedup bundled with scrapling
    orjson = None  # type: ignore[assignment]

from . import db
from .agencies import SourceFetchError, fetch_agency
from .parsers import (
    clean_ws,
    now_wib_date,
    now_wib_iso,
    parse_int_id,
    parse_qualifications,
    slugify,
)
from .registry import AGENCIES_BY_ID, AGENCY_REGISTRY, resolve_sscasn_agency
from .store import (
    is_cache_fresh,
    load_agencies,
    load_all_official_formations,
    load_cache_entry,
    load_cache_meta,
    load_catalog,
    load_catalog_meta,
    load_live_sync_report,
    save_all_official_formations,
    save_cache_entry,
    save_cache_meta,
    save_catalog,
    save_live_sync_report,
    upsert_agency_result,
)

SSCASN_EVENT_URL = "https://api-rekrutmen.bkn.go.id/portal/api/event"
SSCASN_SPF_BASE_URL = "https://api-rekrutmen.bkn.go.id/portal/api/spf"
SSCASN_DEFAULT_EVENT_ID = "01a1f6d0-b9de-7098-8ffc-ea929f5ad285"
SSCASN_SPF_URL = f"{SSCASN_SPF_BASE_URL}/{SSCASN_DEFAULT_EVENT_ID}"
SSCASN_TAHAPAN_URL = "https://api-rekrutmen.bkn.go.id/portal/api/tahapan"
_HAS_BROTLI = bool(importlib.util.find_spec("brotli") or importlib.util.find_spec("brotlicffi"))
_ACCEPT_ENCODING_BR = "br, gzip, deflate"
_ACCEPT_ENCODING_GZIP = "gzip, deflate"
SSCASN_HEADERS = {
    "Origin": "https://sscasn.bkn.go.id",
    "Referer": "https://sscasn.bkn.go.id/",
    "Accept": "application/json",
    "Accept-Encoding": _ACCEPT_ENCODING_BR if _HAS_BROTLI else _ACCEPT_ENCODING_GZIP,
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
}
_SSCASN_TIMEOUT = httpx.Timeout(connect=15.0, read=30.0, write=10.0, pool=10.0)
_SSCASN_PROBE_TIMEOUT = httpx.Timeout(connect=8.0, read=6.0, write=5.0, pool=5.0)
SSCASN_CACHE_MAX_AGE_SECONDS = 300
_SLOW_SERVER_BPS = 30 * 1024
_AGENCY_PROBE_COOLDOWN_SECONDS = 3 * 3600
_AGENCY_FETCH_TIMEOUT_SECONDS = 35.0

_SPF_KEEP_KEYS = (
    "instansi",
    "rekrutmen_id",
    "jenis_pengadaan",
    "nama_event",
    "nama_jabatan",
    "lokasi_formasi",
    "nama_pendidikan",
    "jenis_formasi",
    "jumlah",
    "penghasilan_min",
    "penghasilan_max",
    "usia_min",
    "usia_max",
    "jobdesc",
)
_MEM_CACHE: dict[str, tuple[dict[str, Any], dict[str, Any], float]] = {}
_SYNC_CLIENT: contextvars.ContextVar[httpx.AsyncClient | None] = contextvars.ContextVar("_SYNC_CLIENT", default=None)
_PROGRESS_CB: contextvars.ContextVar[Callable[..., None] | None] = contextvars.ContextVar(
    "_PROGRESS_CB", default=None
)


def _is_cpns_row(row: dict[str, Any]) -> bool:
    return row.get("jenis_pengadaan") == "CPNS" or "casn nasional" in (row.get("nama_event") or "").lower()


def _parse_json_bytes(raw_body: bytes) -> Any:
    if orjson is not None:
        return orjson.loads(raw_body)
    return json.loads(raw_body.decode("utf-8"))


def _format_bytes_id(num_bytes: int) -> str:
    if num_bytes >= 1024 * 1024:
        return f"{num_bytes / (1024 * 1024):.2f} MB".replace(".", ",")
    return f"{max(1, num_bytes // 1024)} KB"


def _format_speed_id(bps: float) -> str:
    if bps >= 1024 * 1024:
        return f"{bps / (1024 * 1024):.2f} MB/dtk".replace(".", ",")
    return f"{max(1, round(bps / 1024))} KB/dtk"


_FALLBACK_WARNING_PREFIXES = (
    "Gagal menghubungi SSCASN",
    "SSCASN mengembalikan HTTP 429",
    "SSCASN membatasi permintaan",
    "Server SSCASN BKN",
    "Tidak dapat terhubung ke server API SSCASN",
    "Akses ke API SSCASN",
    "Respon SSCASN",
)


def _merge_warnings(new_warnings: Sequence[str], old_warnings: Sequence[str]) -> list[str]:
    """Combine new and previous warnings without stacking duplicate SSCASN fallback messages."""
    has_live_fallback = any(w.startswith(_FALLBACK_WARNING_PREFIXES) for w in new_warnings)
    merged: list[str] = []
    seen: set[str] = set()
    for w in new_warnings:
        if w and w not in seen:
            seen.add(w)
            merged.append(w)
    for w in old_warnings:
        if not w or w in seen:
            continue
        if has_live_fallback and w.startswith(_FALLBACK_WARNING_PREFIXES):
            continue
        seen.add(w)
        merged.append(w)
    return merged


def _compact_spf_payload(parsed: dict[str, Any]) -> dict[str, Any]:
    """Strip unused fields (such as multi-KB persyaratan arrays) and non-CPNS rows before caching."""
    rows = parsed.get("data") or []
    compact_rows = [
        {k: row[k] for k in _SPF_KEEP_KEYS if k in row and row[k] is not None}
        for row in rows
        if _is_cpns_row(row)
    ]
    return {"error": False, "data": compact_rows}


def _describe_httpx_error(exc: Exception, downloaded: int, total_wire_bytes: int) -> str:
    """Format an intuitive Indonesian explanation when httpx fails against BKN's SSCASN API."""
    progress_note = ""
    if downloaded > 0:
        if total_wire_bytes > 0:
            progress_note = f" ({_format_bytes_id(downloaded)} / {_format_bytes_id(total_wire_bytes)} diterima)"
        else:
            progress_note = f" ({_format_bytes_id(downloaded)} diterima)"

    if isinstance(exc, (httpx.ConnectTimeout, httpx.ConnectError)):
        return "Tidak dapat terhubung ke server API SSCASN BKN (server kemungkinan sedang sibuk atau overload)."
    if isinstance(exc, (httpx.ReadTimeout, TimeoutError)):
        return f"Server SSCASN BKN terlalu lambat merespons hingga batas waktu tunggu tercapai{progress_note}."
    if isinstance(exc, (httpx.RemoteProtocolError, httpx.ReadError)):
        return f"Server SSCASN BKN sedang overload atau memutus koneksi di tengah unduhan{progress_note}."
    return f"Server SSCASN BKN mengalami gangguan koneksi{progress_note}."


async def _stream_httpx_get(
    http_client: httpx.AsyncClient,
    url: str,
    *,
    is_spf: bool,
    started_at: float,
    total_budget: float,
    progress_state: dict[str, int] | None = None,
) -> tuple[int, bytes]:
    """Stream an SSCASN response via httpx and emit real-time download speed & progress."""
    progress_cb = _PROGRESS_CB.get() if is_spf else None
    last_report_at = 0.0
    chunks: list[bytes] = []

    async with http_client.stream("GET", url) as resp:
        if resp.status_code == 403:
            return 403, b""
        if resp.status_code != 200:
            await resp.aread()
            return resp.status_code, resp.content

        raw_cl = resp.headers.get("content-length")
        total_wire_bytes = int(raw_cl) if raw_cl and raw_cl.isdigit() and int(raw_cl) > 0 else 0
        if progress_state is not None:
            progress_state["total"] = total_wire_bytes
        stream_started_at = time.monotonic()

        async for chunk in resp.aiter_bytes(chunk_size=65536):
            chunks.append(chunk)
            now = time.monotonic()
            downloaded = resp.num_bytes_downloaded
            if progress_state is not None:
                progress_state["downloaded"] = downloaded
            if now - started_at > total_budget:
                raise TimeoutError(f"Transfer SSCASN melebihi batas {int(total_budget)} detik.")
            if progress_cb is not None and (now - last_report_at) >= 1.0:
                last_report_at = now
                elapsed_stream = max(0.25, now - stream_started_at)
                speed_bps = int(downloaded / elapsed_stream)
                is_slow = elapsed_stream >= 3.0 and speed_bps < _SLOW_SERVER_BPS
                pct = min(99, int((downloaded / total_wire_bytes) * 100)) if total_wire_bytes > 0 else None
                if total_wire_bytes > 0:
                    msg = (
                        f"Mengunduh data SSCASN ({_format_bytes_id(downloaded)} / {_format_bytes_id(total_wire_bytes)}) "
                        f"· Kecepatan server BKN: {_format_speed_id(speed_bps)}"
                    )
                else:
                    msg = f"Mengunduh data SSCASN ({_format_bytes_id(downloaded)}) · Kecepatan server BKN: {_format_speed_id(speed_bps)}"
                progress_cb(
                    "fetching_sscasn",
                    msg,
                    step=1,
                    totalSteps=4,
                    percent=pct,
                    bytesDownloaded=downloaded,
                    totalBytes=total_wire_bytes or None,
                    speedBps=speed_bps,
                    isSlow=is_slow,
                )

    return 200, b"".join(chunks)


async def _http_get_sscasn(url: str, *, client: httpx.AsyncClient | None = None) -> tuple[int, bytes]:
    """
    Fetch SSCASN JSON via streaming HTTP/1.1 httpx (with Brotli).
    Falls back to Scrapling AsyncFetcher ONLY on HTTP 403 (WAF block); other network errors
    fail with an intuitive Indonesian server status message.
    """
    is_spf = "portal/api/spf" in url
    total_budget = 180.0 if is_spf else 45.0
    started_at = time.monotonic()
    waf_blocked = False
    last_exc: Exception | None = None
    progress_state = {"downloaded": 0, "total": 0}

    for attempt in range(2):
        progress_state["downloaded"] = 0
        try:
            if client is not None:
                status, body = await _stream_httpx_get(
                    client,
                    url,
                    is_spf=is_spf,
                    started_at=started_at,
                    total_budget=total_budget,
                    progress_state=progress_state,
                )
            else:
                async with httpx.AsyncClient(
                    http2=False,
                    headers=SSCASN_HEADERS,
                    timeout=_SSCASN_TIMEOUT,
                    follow_redirects=True,
                ) as owned_client:
                    status, body = await _stream_httpx_get(
                        owned_client,
                        url,
                        is_spf=is_spf,
                        started_at=started_at,
                        total_budget=total_budget,
                        progress_state=progress_state,
                    )
            if status == 403:
                waf_blocked = True
                break
            return status, body
        except (httpx.HTTPError, TimeoutError) as exc:
            last_exc = exc
            if (time.monotonic() - started_at) >= total_budget * 0.65:
                break
            if attempt == 0:
                await asyncio.sleep(0.5)

    if not waf_blocked:
        raise SourceFetchError(
            _describe_httpx_error(
                last_exc or TimeoutError("timeout"),
                progress_state["downloaded"],
                progress_state["total"],
            )
        ) from last_exc

    try:
        sresp = await AsyncFetcher.get(
            url,
            headers={**SSCASN_HEADERS, "Accept-Encoding": _ACCEPT_ENCODING_BR},
            timeout=int(total_budget),
            retries=1,
            retry_delay=1,
        )
        return sresp.status, sresp.body
    except Exception as exc:
        raise SourceFetchError(
            "Akses ke server SSCASN BKN dibatasi proteksi anti-bot (HTTP 403) dan jalur cadangan gagal merespons."
        ) from exc


def _select_cpns_event_id(event_payload: dict[str, Any]) -> str | None:
    """Pick the active CPNS Nasional event_id from /portal/api/event response."""
    rows = event_payload.get("data") if isinstance(event_payload, dict) else None
    if not isinstance(rows, list):
        return None
    fallback_id: str | None = None
    for row in rows:
        if not isinstance(row, dict):
            continue
        eid = clean_ws(row.get("event_id"))
        name = clean_ws(row.get("nama_event")).lower()
        if not eid or not name:
            continue
        if "casn nasional" in name:
            return eid
        if (
            fallback_id is None
            and "cpns" in name
            and not any(skip in name for skip in ("sekolah kedinasan", "sekdin", "pppk", "sekolah rakyat"))
        ):
            fallback_id = eid
    return fallback_id


def _build_spf_url(event_id: str | None) -> str:
    return f"{SSCASN_SPF_BASE_URL}/{event_id}" if event_id else SSCASN_SPF_URL


async def resolve_sscasn_spf_url(*, max_age_seconds: int = SSCASN_CACHE_MAX_AGE_SECONDS) -> str:
    """Resolve the live /portal/api/spf/{event_id} URL via /portal/api/event."""
    try:
        event_payload, _, _ = await _fetch_sscasn_json(
            SSCASN_EVENT_URL,
            "sscasn_event",
            max_age_seconds=max_age_seconds,
        )
    except SourceFetchError:
        has_cached_spf = "sscasn_spf" in _MEM_CACHE
        if not has_cached_spf:
            _, spf_mtime = await asyncio.to_thread(load_cache_meta, "sscasn_spf")
            has_cached_spf = spf_mtime is not None
        if has_cached_spf:
            return SSCASN_SPF_URL
        raise

    rows = event_payload.get("data") if isinstance(event_payload, dict) else None
    event_id = _select_cpns_event_id(event_payload)
    if event_id:
        return _build_spf_url(event_id)
    if isinstance(rows, list) and not rows:
        return SSCASN_SPF_URL
    raise SourceFetchError("Daftar event SSCASN tidak memuat event seleksi CPNS Nasional.")


async def _probe_http_error_result(
    status_code: int,
    ttfb: float,
    *,
    read_body: Callable[[], Awaitable[bytes]],
    cache_key: str = "sscasn_spf",
) -> dict[str, Any] | None:
    """Build a standardized probe error payload for HTTP >= 400 responses, or None when < 400."""
    if status_code == 403:
        return {
            "ok": True,
            "status": "unstable",
            "cachedFresh": False,
            "wafBlocked": True,
            "ttfbMs": int(ttfb * 1000),
            "message": "Server SSCASN BKN membatasi permintaan standar (HTTP 403). Sistem akan memakai jalur cadangan anti-bot yang mungkin lebih lama.",
        }
    if status_code == 429:
        raw = await read_body()
        retry_after = 60
        try:
            body = _parse_json_bytes(raw)
            retry_after = int(body.get("retry_after") or 60)
        except Exception:
            pass
        rate_meta = {"retry_until": time.time() + retry_after, "last_429_at": now_wib_iso()}
        await asyncio.to_thread(save_cache_meta, cache_key, rate_meta)
        return {
            "ok": False,
            "status": "rate_limited",
            "cachedFresh": False,
            "retryAfterSeconds": retry_after,
            "message": f"Server SSCASN BKN membatasi permintaan (HTTP 429). Coba lagi dalam {retry_after} detik.",
        }
    if status_code >= 400:
        return {
            "ok": False,
            "status": "unstable",
            "cachedFresh": False,
            "ttfbMs": int(ttfb * 1000),
            "message": f"Server SSCASN BKN merespons dengan status error HTTP {status_code} (kemungkinan sedang overload).",
        }
    return None


async def _resolve_probe_spf_url(client: httpx.AsyncClient) -> tuple[str | None, dict[str, Any] | None]:
    """Resolve /portal/api/spf/{event_id} for probe_sscasn_connection using cache or a quick event lookup."""
    mem_event = _MEM_CACHE.get("sscasn_event")
    if mem_event is not None and is_cache_fresh(mem_event[2], SSCASN_CACHE_MAX_AGE_SECONDS):
        event_id = _select_cpns_event_id(mem_event[0])
        if event_id:
            return _build_spf_url(event_id), None

    ev_t0 = time.monotonic()
    ev_resp = await client.get(SSCASN_EVENT_URL)
    ev_ttfb = time.monotonic() - ev_t0
    err_result = await _probe_http_error_result(
        ev_resp.status_code,
        ev_ttfb,
        read_body=lambda: asyncio.sleep(0, result=ev_resp.content),
        cache_key="sscasn_event",
    )
    if err_result is not None:
        return None, err_result

    try:
        ev_parsed = _parse_json_bytes(ev_resp.content)
        if isinstance(ev_parsed, dict) and ev_parsed.get("error") is False and isinstance(ev_parsed.get("data"), list):
            event_id = _select_cpns_event_id(ev_parsed)
            if event_id:
                new_meta = {"retry_until": 0, "last_live_at": now_wib_iso()}
                await asyncio.to_thread(save_cache_entry, "sscasn_event", ev_parsed, new_meta)
                _MEM_CACHE["sscasn_event"] = (ev_parsed, new_meta, time.time())
                return _build_spf_url(event_id), None
    except Exception:
        pass
    return SSCASN_SPF_URL, None


async def probe_sscasn_connection(*, max_age_seconds: int = SSCASN_CACHE_MAX_AGE_SECONDS) -> dict[str, Any]:
    """
    Quickly inspect SSCASN BKN API availability & transfer speed before starting full sync.
    If fresh cache (< max_age_seconds) exists, returns immediately without hitting BKN.
    If the full SPF payload finishes within the 2.5s sample window, caches it immediately.
    """
    now = time.time()
    mem_entry = _MEM_CACHE.get("sscasn_spf")
    if mem_entry is not None:
        _, mem_meta, mem_ts = mem_entry
        if is_cache_fresh(mem_ts, max_age_seconds):
            return {
                "ok": True,
                "status": "cached_fresh",
                "cachedFresh": True,
                "cacheAgeSeconds": max(0, int(now - mem_ts)),
                "speedBps": None,
                "estimatedSeconds": 0,
                "message": "Salinan segar SSCASN (< 5 menit) tersedia; sinkronisasi dapat langsung dijalankan.",
            }
        retry_until = float(mem_meta.get("retry_until", 0))
        if now < retry_until:
            wait_s = int(retry_until - now) + 1
            return {
                "ok": False,
                "status": "rate_limited",
                "cachedFresh": False,
                "retryAfterSeconds": wait_s,
                "message": f"Server SSCASN BKN membatasi permintaan sementara (HTTP 429). Coba lagi dalam {wait_s} detik.",
            }

    meta, mtime = await asyncio.to_thread(load_cache_meta, "sscasn_spf")
    retry_until = float(meta.get("retry_until", 0))
    if mtime is not None and is_cache_fresh(mtime, max_age_seconds):
        return {
            "ok": True,
            "status": "cached_fresh",
            "cachedFresh": True,
            "cacheAgeSeconds": max(0, int(now - mtime)),
            "speedBps": None,
            "estimatedSeconds": 0,
            "message": "Salinan segar SSCASN (< 5 menit) tersedia; sinkronisasi dapat langsung dijalankan.",
        }
    if now < retry_until:
        wait_s = int(retry_until - now) + 1
        return {
            "ok": False,
            "status": "rate_limited",
            "cachedFresh": False,
            "retryAfterSeconds": wait_s,
            "message": f"Server SSCASN BKN membatasi permintaan sementara (HTTP 429). Coba lagi dalam {wait_s} detik.",
        }

    try:
        async with httpx.AsyncClient(
            http2=False,
            headers=SSCASN_HEADERS,
            timeout=_SSCASN_PROBE_TIMEOUT,
            follow_redirects=True,
        ) as client:
            spf_url, ev_error = await _resolve_probe_spf_url(client)
            if ev_error is not None:
                return ev_error
            assert spf_url is not None
            t0 = time.monotonic()
            async with client.stream("GET", spf_url) as resp:
                ttfb = time.monotonic() - t0
                async def _read_resp_body() -> bytes:
                    await resp.aread()
                    return resp.content

                err_result = await _probe_http_error_result(
                    resp.status_code,
                    ttfb,
                    read_body=_read_resp_body,
                    cache_key="sscasn_spf",
                )
                if err_result is not None:
                    return err_result

                raw_cl = resp.headers.get("content-length")
                total_wire_bytes = int(raw_cl) if raw_cl and raw_cl.isdigit() and int(raw_cl) > 0 else 0
                stream_t0 = time.monotonic()
                chunks: list[bytes] = []
                completed = True
                async for chunk in resp.aiter_bytes(chunk_size=65536):
                    chunks.append(chunk)
                    elapsed_stream = time.monotonic() - stream_t0
                    if elapsed_stream >= 2.5 or resp.num_bytes_downloaded >= 256 * 1024:
                        completed = False
                        break

                elapsed_stream = max(0.25, time.monotonic() - stream_t0)
                downloaded = resp.num_bytes_downloaded
                speed_bps = int(downloaded / elapsed_stream) if downloaded > 0 else 0

                if completed and chunks:
                    try:
                        parsed = _parse_json_bytes(b"".join(chunks))
                        if isinstance(parsed, dict) and parsed.get("error") is False and isinstance(parsed.get("data"), list):
                            to_cache = _compact_spf_payload(parsed)
                            if any(
                                clean_ws(row.get("nama_jabatan")) and resolve_sscasn_agency(row.get("instansi", ""))
                                for row in to_cache["data"]
                            ):
                                new_meta = {"retry_until": 0, "last_live_at": now_wib_iso()}
                                await asyncio.to_thread(save_cache_entry, "sscasn_spf", to_cache, new_meta)
                                _MEM_CACHE["sscasn_spf"] = (to_cache, new_meta, time.time())
                                return {
                                    "ok": True,
                                    "status": "ok",
                                    "cachedFresh": True,
                                    "speedBps": speed_bps,
                                    "totalBytes": total_wire_bytes or downloaded,
                                    "estimatedSeconds": 0,
                                    "ttfbMs": int(ttfb * 1000),
                                    "message": f"Server SSCASN BKN cepat ({_format_speed_id(speed_bps)}); data sudah siap dipadankan.",
                                }
                    except Exception:
                        pass

                estimated_seconds = (
                    max(1, round(total_wire_bytes / speed_bps))
                    if total_wire_bytes > 0 and speed_bps > 0
                    else None
                )
                is_slow = (
                    speed_bps < _SLOW_SERVER_BPS
                    or ttfb > 3.5
                    or (estimated_seconds is not None and estimated_seconds > 45)
                )
                if is_slow:
                    est_text = f", perkiraan durasi ~{estimated_seconds} detik" if estimated_seconds else ""
                    return {
                        "ok": True,
                        "status": "slow",
                        "cachedFresh": False,
                        "speedBps": speed_bps,
                        "totalBytes": total_wire_bytes or None,
                        "estimatedSeconds": estimated_seconds,
                        "ttfbMs": int(ttfb * 1000),
                        "message": f"Kecepatan server SSCASN BKN saat ini lambat ({_format_speed_id(speed_bps)}{est_text}) sehingga unduhan berisiko terputus di tengah jalan.",
                    }

                return {
                    "ok": True,
                    "status": "ok",
                    "cachedFresh": False,
                    "speedBps": speed_bps,
                    "totalBytes": total_wire_bytes or None,
                    "estimatedSeconds": estimated_seconds,
                    "ttfbMs": int(ttfb * 1000),
                    "message": f"Koneksi server SSCASN BKN stabil ({_format_speed_id(speed_bps)}).",
                }
    except (httpx.HTTPError, TimeoutError):
        return {
            "ok": False,
            "status": "unstable",
            "cachedFresh": False,
            "speedBps": None,
            "estimatedSeconds": None,
            "message": "Koneksi ke server SSCASN BKN saat ini sangat lambat atau tidak stabil (kemungkinan sedang overload).",
        }


async def _fetch_sscasn_json(
    url: str,
    cache_key: str,
    *,
    max_age_seconds: int = SSCASN_CACHE_MAX_AGE_SECONDS,
) -> tuple[dict[str, Any], str, str | None]:
    """
    Fetch an SSCASN public endpoint via httpx.AsyncClient with in-memory + DB cache and rate-limit awareness.
    Checks lightweight cache metadata before transferring multi-MB payloads from PostgreSQL.
    """
    client = _SYNC_CLIENT.get()
    now = time.time()

    mem_entry = _MEM_CACHE.get(cache_key)
    if mem_entry is not None:
        mem_payload, mem_meta, mem_ts = mem_entry
        if is_cache_fresh(mem_ts, max_age_seconds):
            return mem_payload, "cached_fresh", None
        retry_until = float(mem_meta.get("retry_until", 0))
        if now < retry_until:
            wait_s = int(retry_until - now) + 1
            return (
                mem_payload,
                "cached_rate_limited",
                f"SSCASN membatasi permintaan (HTTP 429, coba lagi dalam {wait_s} dtk). Menampilkan salinan terverifikasi terakhir.",
            )

    meta, mtime = await asyncio.to_thread(load_cache_meta, cache_key)
    retry_until = float(meta.get("retry_until", 0))

    async def _load_fallback_payload() -> dict[str, Any] | None:
        if mem_entry is not None and (mtime is None or mem_entry[2] >= mtime):
            return mem_entry[0]
        cached_payload, loaded_meta, loaded_ts = await asyncio.to_thread(load_cache_entry, cache_key)
        if isinstance(cached_payload, dict) and isinstance(cached_payload.get("data"), list):
            if loaded_ts is not None:
                _MEM_CACHE[cache_key] = (cached_payload, loaded_meta, loaded_ts)
            return cached_payload
        return None

    if mtime is not None and is_cache_fresh(mtime, max_age_seconds):
        cached_payload = await _load_fallback_payload()
        if cached_payload is not None:
            return cached_payload, "cached_fresh", None

    if now < retry_until:
        cached_payload = await _load_fallback_payload()
        if cached_payload is not None:
            wait_s = int(retry_until - now) + 1
            return (
                cached_payload,
                "cached_rate_limited",
                f"SSCASN membatasi permintaan (HTTP 429, coba lagi dalam {wait_s} dtk). Menampilkan salinan terverifikasi terakhir.",
            )

    try:
        status_code, raw_body = await _http_get_sscasn(url, client=client)
        if status_code == 200:
            parsed = _parse_json_bytes(raw_body)
            if isinstance(parsed, dict) and parsed.get("error") is False and isinstance(parsed.get("data"), list):
                if cache_key == "sscasn_event" and not any(
                    clean_ws(row.get("event_id")) and clean_ws(row.get("nama_event"))
                    for row in parsed["data"]
                ):
                    raise SourceFetchError("Daftar event SSCASN tidak memuat event yang valid.")
                to_cache = _compact_spf_payload(parsed) if cache_key == "sscasn_spf" else parsed
                if cache_key == "sscasn_spf" and not any(
                    clean_ws(row.get("nama_jabatan")) and resolve_sscasn_agency(row.get("instansi", ""))
                    for row in to_cache["data"]
                ):
                    raise SourceFetchError("Daftar SSCASN tidak memuat formasi CPNS yang dapat dipetakan.")
                new_meta = {"retry_until": 0, "last_live_at": now_wib_iso()}
                await asyncio.to_thread(save_cache_entry, cache_key, to_cache, new_meta)
                _MEM_CACHE[cache_key] = (to_cache, new_meta, time.time())
                return to_cache, "live", None
            raise SourceFetchError(f"Respon SSCASN tidak valid: {str(parsed)[:160]}")

        if status_code == 429:
            retry_after = 60
            try:
                body = _parse_json_bytes(raw_body)
                retry_after = int(body.get("retry_after") or 60)
            except Exception:
                pass
            rate_meta = {"retry_until": time.time() + retry_after, "last_429_at": now_wib_iso()}
            if mem_entry is not None:
                _MEM_CACHE[cache_key] = (mem_entry[0], rate_meta, mem_entry[2])
            await asyncio.to_thread(save_cache_meta, cache_key, rate_meta)
            cached_payload = await _load_fallback_payload()
            if cached_payload is not None:
                return (
                    cached_payload,
                    "cached_rate_limited",
                    f"Server SSCASN BKN membatasi permintaan sementara (HTTP 429, coba lagi dalam {retry_after} detik). Menampilkan salinan sinkronisasi terakhir.",
                )
            raise SourceFetchError(
                f"Server SSCASN BKN membatasi permintaan sementara (HTTP 429, coba lagi dalam {retry_after} detik)."
            )

        if status_code == 403:
            raise SourceFetchError("Akses ke API SSCASN BKN ditolak sementara oleh proteksi server (HTTP 403).")
        if status_code >= 500:
            raise SourceFetchError(f"Server SSCASN BKN sedang overload atau mengalami gangguan (HTTP {status_code}).")
        raise SourceFetchError(f"Server SSCASN BKN mengembalikan status HTTP {status_code}.")
    except Exception as exc:
        cached_payload = await _load_fallback_payload()
        if cached_payload is not None:
            detail = str(exc)
            prefix = "" if detail.startswith(_FALLBACK_WARNING_PREFIXES) else "Gagal menghubungi server SSCASN BKN: "
            return (
                cached_payload,
                "cached_fallback",
                f"{prefix}{detail} Menampilkan salinan sinkronisasi terakhir.",
            )
        raise SourceFetchError(str(exc)) from exc


def _normalize_jenis(raw: str) -> str:
    low = clean_ws(raw).lower()
    if "cum" in low or "terbaik" in low:
        return "Lulusan terbaik"
    if "disabilitas" in low:
        return "Penyandang disabilitas"
    if "papua" in low:
        return "Putra/Putri Papua"
    if "kalimantan" in low:
        return "Putra/Putri Kalimantan"
    if "diaspora" in low:
        return "Diaspora"
    if "umum" in low:
        return "Umum"
    return clean_ws(raw).title() or "Umum"


def _aggregate_sscasn_formations(
    agency_id: str,
    rows: list[dict[str, Any]],
    checked_at: str,
    source_url: str,
    previous_rows: Sequence[dict[str, Any]] = (),
) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str, str], dict[str, Any]] = {}

    for row in rows:
        title = clean_ws(row.get("nama_jabatan"))
        if not title:
            continue
        loc = clean_ws(row.get("lokasi_formasi"))
        edu = clean_ws(row.get("nama_pendidikan"))
        key = (title.lower(), loc.lower(), edu.lower())

        entry = grouped.get(key)
        if entry is None:
            entry = {
                "title": title,
                "location": loc or None,
                "edu": edu,
                "allocs": {},
                "total": 0,
                "salary_min": row.get("penghasilan_min"),
                "salary_max": row.get("penghasilan_max"),
                "age_min": row.get("usia_min"),
                "age_max": row.get("usia_max"),
                "jobdesc": clean_ws(row.get("jobdesc")),
            }
            grouped[key] = entry

        jenis = _normalize_jenis(row.get("jenis_formasi", "UMUM"))
        qty = parse_int_id(row.get("jumlah"))
        entry["allocs"][jenis] = entry["allocs"].get(jenis, 0) + qty
        entry["total"] += qty

    def identity(title: str, location: str | None, qualifications: list[dict[str, Any]]) -> tuple[str, str, str]:
        return title.lower(), (location or "").lower(), json.dumps(qualifications, sort_keys=True)

    qualifications = {key: parse_qualifications(entry["edu"]) for key, entry in grouped.items()}
    identities = {key: identity(entry["title"], entry["location"], qualifications[key]) for key, entry in grouped.items()}
    counts = Counter(identities.values())
    previous_ids: dict[tuple[str, str, str], list[str]] = {}
    for row in previous_rows:
        key = identity(row["title"], row.get("location"), row.get("qualifications") or [])
        previous_ids.setdefault(key, []).append(row["id"])

    formations: list[dict[str, Any]] = []
    for key, entry in sorted(grouped.items(), key=lambda item: (-item[1]["total"], item[0])):
        base_id = slugify(f"{agency_id}-sscasn-{entry['title']}-{entry['location'] or ''}", 48)
        suffix = hashlib.sha256(json.dumps(key).encode()).hexdigest()[:16]
        fid = f"{base_id}-{suffix}"
        old_ids = previous_ids.get(identities[key], [])
        if len(old_ids) == 1 and counts[identities[key]] == 1:
            fid = old_ids[0]

        alloc_list = [{"type": k, "quota": v} for k, v in entry["allocs"].items() if v > 0]
        item: dict[str, Any] = {
            "id": fid,
            "agencyId": agency_id,
            "title": entry["title"],
            "location": entry["location"],
            "qualifications": qualifications[key],
            "allocations": alloc_list,
            "total": entry["total"],
            "year": 2026,
            "checkedAt": checked_at,
            "source": source_url,
            "section": "Data langsung SSCASN",
            "page": None,
            "origin": "sscasn",
        }
        if entry["jobdesc"]:
            item["placementNote"] = entry["jobdesc"]
        if entry["salary_min"] is not None:
            item["salaryMin"] = entry["salary_min"]
        if entry["salary_max"] is not None:
            item["salaryMax"] = entry["salary_max"]
        if entry["age_min"] is not None:
            item["ageMin"] = entry["age_min"]
        if entry["age_max"] is not None:
            item["ageMax"] = entry["age_max"]
        formations.append(item)

    return formations


def _norm_match_key(value: str | None) -> str:
    text = clean_ws(value or "").lower()
    text = re.sub(r"^(?:jf|jabatan fungsional)\s+", "", text)
    m = re.match(
        r"^(ahli pertama|ahli muda|ahli madya|ahli utama|terampil|mahir|penyelia|pemula)\s*[-–—:]\s*(.+)$",
        text,
    )
    if m:
        text = f"{m.group(2)} {m.group(1)}"
    text = re.sub(r"\basisten\s+(apoteker|statistisi)\s+terampil\b", r"\1 terampil", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return text.strip()


def extract_sscasn_schedule(tah_item: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Extract named recruitment timeline stages from SSCASN /portal/api/tahapan item."""
    if not tah_item:
        return []
    stages: list[dict[str, Any]] = []
    seen: set[tuple[str, str | None, str | None]] = set()
    raw_stages = sorted(
        tah_item.get("rekrutmen_tahapan") or [],
        key=lambda st: (st.get("urutan") or 999, st.get("tanggal_mulai") or ""),
    )
    for st in raw_stages:
        name = clean_ws(st.get("nama"))
        if not name:
            continue
        starts_at = clean_ws(st.get("tanggal_mulai")) or None
        ends_at = clean_ws(st.get("tanggal_akhir")) or None
        link = clean_ws(st.get("link"))
        key = (name.lower(), starts_at, ends_at)
        if key in seen:
            continue
        seen.add(key)
        entry: dict[str, Any] = {"name": name, "startsAt": starts_at, "endsAt": ends_at}
        if link.startswith("https://"):
            entry["link"] = link
        stages.append(entry)
    return stages


def normalize_selection_mode(selection: dict[str, Any] | None) -> dict[str, Any]:
    sel = dict(selection) if selection else {"skd": "CAT BKN", "skb": None, "additional": None}
    if not sel.get("mode"):
        if re.search(r"\bnon[- ]cat\b", sel.get("skb") or "", re.I):
            sel["mode"] = "cat_non_cat"
        elif sel.get("skb") == "CAT BKN":
            sel["mode"] = "full_cat"
        else:
            sel["mode"] = "pending"
    return sel


def cross_verify_sscasn_formations(
    sscasn_rows: list[dict[str, Any]],
    official_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """
    Enrich aggregated SSCASN formations by cross-verifying against official agency formations.
    Keeps SSCASN placements/quotas/allocations as the live baseline while attaching verification
    status and preserving official PDF/source citations (section & page).
    """
    if not official_rows:
        verified: list[dict[str, Any]] = []
        for row in sscasn_rows:
            item = dict(row)
            item["verification"] = {
                "status": "sscasn_only",
                "label": "Data SSCASN",
                "note": "Diambil langsung dari API SSCASN; rincian tabel formasi resmi instansi belum tersedia untuk pemadanan.",
            }
            verified.append(item)
        return verified

    by_title_loc: dict[tuple[str, str], list[dict[str, Any]]] = {}
    by_title: dict[str, list[dict[str, Any]]] = {}
    for off in official_rows:
        t_key = _norm_match_key(off.get("title"))
        if not t_key:
            continue
        by_title.setdefault(t_key, []).append(off)
        l_key = _norm_match_key(off.get("location"))
        if l_key:
            by_title_loc.setdefault((t_key, l_key), []).append(off)

    # Precompute SSCASN group totals so multi-education splits compare fairly against grouped official rows
    sscasn_tl_totals: dict[tuple[str, str], int] = {}
    sscasn_t_totals: dict[str, int] = {}
    for row in sscasn_rows:
        t_key = _norm_match_key(row.get("title"))
        l_key = _norm_match_key(row.get("location"))
        qty = row.get("total") or 0
        sscasn_t_totals[t_key] = sscasn_t_totals.get(t_key, 0) + qty
        if l_key:
            sscasn_tl_totals[(t_key, l_key)] = sscasn_tl_totals.get((t_key, l_key), 0) + qty

    verified = []
    for row in sscasn_rows:
        item = dict(row)
        t_key = _norm_match_key(item.get("title"))
        l_key = _norm_match_key(item.get("location"))

        tl_matches = by_title_loc.get((t_key, l_key)) if l_key else None
        t_matches = by_title.get(t_key)
        matches = tl_matches or t_matches

        if not matches:
            item["verification"] = {
                "status": "sscasn_only",
                "label": "Data SSCASN",
                "note": "Terdaftar di portal SSCASN; tidak ditemukan padanan jabatan pada tabel dokumen resmi yang diekstrak.",
            }
            verified.append(item)
            continue

        matched_by_location = bool(tl_matches)
        official_group_total = sum(m.get("total") or 0 for m in matches)
        sscasn_group_total = sscasn_tl_totals.get((t_key, l_key), 0) if matched_by_location else sscasn_t_totals.get(t_key, 0)
        ref = next((m for m in matches if m.get("page") is not None), matches[0])

        off_source = ref.get("source")
        off_section = ref.get("section")
        off_page = ref.get("page")

        if off_source and "sscasn.bkn.go.id" not in off_source:
            item["source"] = off_source
            if off_section:
                item["section"] = off_section
            if off_page is not None:
                item["page"] = off_page
            item["origin"] = "merged"

        if official_group_total == sscasn_group_total:
            status = "verified" if matched_by_location else "title_matched"
            label = "Terverifikasi Resmi" if matched_by_location else "Cocok Dokumen Resmi"
            note = (
                f"Cocok dengan dokumen resmi instansi ({sscasn_group_total:,} kebutuhan).".replace(",", ".")
                if matched_by_location
                else f"Nama jabatan dan total kebutuhan ({sscasn_group_total:,}) cocok dengan rekap dokumen resmi instansi.".replace(",", ".")
            )
        else:
            status = "quota_diff"
            label = "Selisih Kuota Resmi"
            note = (
                f"SSCASN mencatat {sscasn_group_total:,} kebutuhan, sedangkan dokumen resmi instansi mencatat {official_group_total:,} kebutuhan."
            ).replace(",", ".")

        ver_obj: dict[str, Any] = {
            "status": status,
            "label": label,
            "officialTotal": official_group_total,
            "sscasnGroupTotal": sscasn_group_total,
            "officialTitle": ref.get("title"),
            "note": note,
        }
        if off_source:
            ver_obj["officialSource"] = off_source
        if off_section:
            ver_obj["officialSection"] = off_section
        if off_page is not None:
            ver_obj["officialPage"] = off_page
        item["verification"] = ver_obj
        verified.append(item)

    return verified


def tag_official_only_formations(official_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Attach official-only verification metadata to formations extracted from agency docs."""
    tagged: list[dict[str, Any]] = []
    for item in official_rows:
        row = dict(item)
        if not row.get("verification"):
            row["verification"] = {
                "status": "official_only",
                "label": "Dokumen Resmi Instansi",
                "officialTotal": row.get("total"),
                "officialTitle": row.get("title"),
                "officialSource": row.get("source"),
                "officialSection": row.get("section"),
                "officialPage": row.get("page"),
                "note": "Sumber langsung dari pengumuman/portal resmi instansi.",
            }
        tagged.append(row)
    return tagged


def _has_verified_official_docs(agency: dict[str, Any] | None) -> bool:
    return bool(agency) and any(
        (
            d.get("category") in ("pengumuman", "formasi")
            or (d.get("category") is None and d.get("format") != "Portal")
        )
        and "sscasn.bkn.go.id" not in (d.get("url") or "")
        for d in (agency.get("docs") or [])
    )


def _apply_official_fetch_to_catalog(
    catalog: dict[str, Any],
    agency_id: str,
    fetched_agency: dict[str, Any],
    official_formations: list[dict[str, Any]],
) -> None:
    existing_agency = next((a for a in catalog.get("agencies", []) if a.get("id") == agency_id), None)
    merged_agency = dict(fetched_agency)
    merged_agency["selection"] = normalize_selection_mode(merged_agency.get("selection"))

    if existing_agency:
        for key in ("sscasnId", "sscasnVisible", "sscasnCheckedAt", "sscasnRowCount"):
            if key in existing_agency and existing_agency[key] is not None:
                merged_agency[key] = existing_agency[key]
        if existing_agency.get("sscasnVisible") and existing_agency.get("quota") is not None:
            merged_agency["quota"] = existing_agency["quota"]
        old_schedule = (existing_agency.get("selection") or {}).get("schedule")
        if old_schedule and not merged_agency["selection"].get("schedule"):
            merged_agency["selection"]["schedule"] = old_schedule

    existing_sscasn = [
        f
        for f in catalog.get("formasi", [])
        if f.get("agencyId") == agency_id and f.get("origin") in ("sscasn", "merged")
    ]
    if existing_sscasn:
        verified = cross_verify_sscasn_formations(existing_sscasn, official_formations)
        upsert_agency_result(catalog, merged_agency, verified)
        return

    upsert_agency_result(catalog, merged_agency, tag_official_only_formations(official_formations))


def _save_agency_source(agency_id: str, fetched: dict[str, Any]) -> None:
    source = fetched.get("sourceCache")
    if source:
        save_cache_entry(
            f"agency_source:{agency_id}",
            source,
            {"checked_at": source["checkedAt"], "resource_count": len(source["resources"])},
        )


def persist_official_fetches(results: dict[str, dict[str, Any]]) -> dict[str, Any]:
    with db.catalog_transaction():
        catalog = load_catalog()
        official: dict[str, list[dict[str, Any]]] = {}
        previous_official = None
        any_updated = False
        for aid, fetched in results.items():
            rows = fetched["formations"]
            if not rows:
                # A fetch without parsed rows cannot replace a valid official table,
                # but should still refresh the agency metadata (selection, docs, notes).
                if previous_official is None:
                    previous_official = load_all_official_formations()
                preserved_rows = previous_official.get(aid) or [
                    row
                    for row in catalog["formasi"]
                    if row["agencyId"] == aid and row.get("origin", "official") == "official"
                ]
                if preserved_rows:
                    _apply_official_fetch_to_catalog(catalog, aid, fetched["agency"], preserved_rows)
                    source_cache = fetched.get("sourceCache")
                    if source_cache:
                        _save_agency_source(
                            aid,
                            {**fetched, "sourceCache": {**source_cache, "has_formations": True}},
                        )
                    any_updated = True
                    continue
            official[aid] = rows
            _apply_official_fetch_to_catalog(catalog, aid, fetched["agency"], rows)
            _save_agency_source(aid, fetched)
            any_updated = True
        if not any_updated:
            return catalog
        if official:
            save_all_official_formations(official)
        return save_catalog(catalog)


async def fetch_all_agencies(
    fetch: Callable[[str], Awaitable[dict[str, Any]]],
) -> dict[str, dict[str, Any] | Exception]:
    sem = asyncio.Semaphore(6)

    async def fetch_one(agency_id: str) -> tuple[str, dict[str, Any] | Exception]:
        async with sem:
            try:
                return agency_id, await fetch(agency_id)
            except Exception as exc:
                return agency_id, exc

    return dict(await asyncio.gather(*(fetch_one(spec.id) for spec in AGENCY_REGISTRY)))


async def sync_sscasn(
    *,
    max_cache_age: int = SSCASN_CACHE_MAX_AGE_SECONDS,
    write_lock: asyncio.Lock | None = None,
    on_progress: Callable[..., None] | None = None,
) -> dict[str, Any]:
    """
    Synchronize live SSCASN CPNS 2026 listing via httpx.AsyncClient with saved agency details.
    Falls back to Scrapling AsyncFetcher only on HTTP 403 WAF blocks, and probes missing
    agencies only outside the per-agency cooldown window.
    """
    accepts_meta = (
        on_progress is not None
        and any(p.kind == inspect.Parameter.VAR_KEYWORD for p in inspect.signature(on_progress).parameters.values())
    )

    def _report_progress(stage: str, message: str, **meta: Any) -> None:
        if on_progress is not None:
            if accepts_meta and meta:
                on_progress(stage, message, **meta)
            else:
                on_progress(stage, message)

    snapshot_started_at = time.time()
    checked_at = now_wib_date()
    checked_iso = now_wib_iso()
    warnings: list[str] = []

    _report_progress(
        "fetching_sscasn",
        "Menghubungi API resmi SSCASN BKN…",
        step=1,
        totalSteps=4,
        percent=5,
    )

    async with httpx.AsyncClient(
        http2=False,
        headers=SSCASN_HEADERS,
        timeout=_SSCASN_TIMEOUT,
        follow_redirects=True,
    ) as shared_client:
        client_token = _SYNC_CLIENT.set(shared_client)
        progress_token = _PROGRESS_CB.set(_report_progress)
        try:
            spf_url = await resolve_sscasn_spf_url(max_age_seconds=max_cache_age)
            spf_res, tah_res = await asyncio.gather(
                _fetch_sscasn_json(spf_url, "sscasn_spf", max_age_seconds=max_cache_age),
                _fetch_sscasn_json(SSCASN_TAHAPAN_URL, "sscasn_tahapan", max_age_seconds=300),
                return_exceptions=True,
            )
        finally:
            _PROGRESS_CB.reset(progress_token)
            _SYNC_CLIENT.reset(client_token)

    if isinstance(spf_res, Exception):
        raise spf_res
    spf_payload, spf_state, spf_warn = spf_res
    if spf_warn:
        warnings.append(spf_warn)

    tahapan_by_inst: dict[str, dict[str, Any]] = {}
    if isinstance(tah_res, Exception):
        warnings.append(f"Tahapan SSCASN belum tersedia: {tah_res}")
    else:
        tahapan_payload, _, tah_warn = tah_res
        if tah_warn:
            warnings.append(tah_warn)
        for item in tahapan_payload.get("data", []):
            ev = (item.get("event_nama") or "").lower()
            if "sekolah kedinasan" in ev or "sekdin" in ev or "pppk" in ev:
                continue
            if "nasional" in ev or "cpns" in ev or item.get("jenis_pengadaan_id") == 5:
                spec = resolve_sscasn_agency(item.get("rekrutmen_instansi_nama", ""))
                if spec:
                    existing_tah = tahapan_by_inst.get(spec.id)
                    if existing_tah is None or "nasional" in ev:
                        tahapan_by_inst[spec.id] = item

    cpns_rows = [row for row in spf_payload.get("data", []) if _is_cpns_row(row)]

    by_agency: dict[str, list[dict[str, Any]]] = {}
    unmapped: set[str] = set()
    for row in cpns_rows:
        spec = resolve_sscasn_agency(row.get("instansi", ""))
        if not clean_ws(row.get("nama_jabatan")):
            continue
        if spec is None:
            unmapped.add(row.get("instansi") or "(tanpa nama)")
            continue
        by_agency.setdefault(spec.id, []).append(row)

    if not by_agency:
        raise SourceFetchError("Daftar SSCASN tidak memuat formasi CPNS yang dapat dipetakan.")

    if unmapped:
        warnings.append("Instansi SSCASN belum terpetakan: " + ", ".join(sorted(unmapped)))

    _report_progress(
        "matching",
        f"Ditemukan {len(cpns_rows):,} entri CPNS dari SSCASN. Memeriksa data instansi…".replace(",", "."),
        step=2,
        totalSteps=4,
        percent=55,
    )

    # Read lightweight agency list (without loading 6k+ formasi rows) to identify missing details
    existing_agencies = {a["id"]: a for a in await asyncio.to_thread(load_agencies)}

    missing_ids: list[str] = []
    used_saved: list[str] = []
    probe_candidates: list[str] = []
    for agency_id in sorted(by_agency):
        saved = existing_agencies.get(agency_id)
        has_verified_official = _has_verified_official_docs(saved)
        needs_fetch = (
            saved is None
            or saved.get("status") == "pending"
            or not has_verified_official
            or saved.get("selection") is None
        )
        if not needs_fetch:
            used_saved.append(agency_id)
        elif saved is not None and saved.get("checkedAt") == checked_at:
            probe_candidates.append(agency_id)
        else:
            missing_ids.append(agency_id)

    if probe_candidates:
        probe_metas = await asyncio.gather(
            *(asyncio.to_thread(load_cache_meta, f"agency_sync_probe:{aid}") for aid in probe_candidates)
        )
        for aid, (_, probe_ts) in zip(probe_candidates, probe_metas):
            if is_cache_fresh(probe_ts, _AGENCY_PROBE_COOLDOWN_SECONDS):
                used_saved.append(aid)
            else:
                missing_ids.append(aid)
        missing_ids.sort()
        used_saved.sort()

    snapshot_payload = {
        "rows": [{k: r[k] for k in _SPF_KEEP_KEYS if k in r and r[k] is not None} for r in cpns_rows],
        "tahapan": tahapan_by_inst,
    }
    snapshot_bytes = (
        orjson.dumps(snapshot_payload, option=orjson.OPT_SORT_KEYS)
        if orjson is not None
        else json.dumps(snapshot_payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )
    snapshot_hash = hashlib.sha256(snapshot_bytes).hexdigest()

    fetched_results: dict[str, dict[str, Any]] = {}
    fetched_missing: list[str] = []
    if missing_ids:
        _report_progress(
            "fetching_agencies",
            f"Memeriksa dokumen resmi {len(missing_ids)} instansi ({len(cpns_rows)} entri SSCASN ditemukan)…",
            step=3,
            totalSteps=4,
            percent=65,
        )
        sem = asyncio.Semaphore(6)
        done_count = 0

        async def _fetch_missing(aid: str) -> tuple[str, dict[str, Any] | Exception]:
            nonlocal done_count
            async with sem:
                try:
                    res = await asyncio.wait_for(fetch_agency(aid), timeout=_AGENCY_FETCH_TIMEOUT_SECONDS)
                    return aid, res
                except Exception as exc:
                    return aid, exc
                finally:
                    done_count += 1
                    pct = 65 + int((done_count / max(1, len(missing_ids))) * 20)
                    _report_progress(
                        "fetching_agencies",
                        f"Memeriksa dokumen resmi instansi ({done_count}/{len(missing_ids)})…",
                        step=3,
                        totalSteps=4,
                        percent=pct,
                    )

        outcomes = await asyncio.gather(*(_fetch_missing(i) for i in missing_ids))
        for aid, outcome in outcomes:
            if isinstance(outcome, Exception):
                warnings.append(f"Fetch {aid} saat sinkronisasi gagal ({outcome}); memakai rincian SSCASN.")
            else:
                fetched_results[aid] = outcome
                fetched_missing.append(aid)

        await asyncio.gather(
            *(
                asyncio.to_thread(
                    save_cache_meta,
                    f"agency_sync_probe:{aid}",
                    {"checked_at": checked_at, "ok": aid in fetched_results},
                )
                for aid in missing_ids
            )
        )

    _report_progress(
        "saving",
        f"Memadankan {len(by_agency)} instansi dan {len(cpns_rows)} entri SSCASN ke dalam katalog…",
        step=4,
        totalSteps=4,
        percent=92,
    )

    def _commit_sync() -> dict[str, Any]:
        last_report = load_live_sync_report() or {}
        meta_checked_at, meta_updated_at = load_catalog_meta()
        current_report = last_report.get("catalogUpdatedAt") == meta_updated_at
        if last_report and (
            last_report.get("snapshotStartedAt", 0) > snapshot_started_at
            or (current_report and spf_state in ("cached_fallback", "cached_rate_limited"))
        ):
            return {
                "report": {
                    **last_report,
                    "sscasnState": spf_state,
                    "warnings": _merge_warnings(warnings, last_report.get("warnings", [])),
                    "unchanged": True,
                },
                "catalog": None,
                "unchanged": True,
            }

        agencies = {a["id"]: a for a in load_agencies()}
        missing_visible = {
            aid for aid, agency in agencies.items()
            if aid not in by_agency and agency.get("sscasnVisible")
        }
        prior_missing = set(last_report.get("unconfirmedSscasnAbsences", []))
        confirmed_missing = missing_visible & prior_missing if spf_state == "live" else set()
        unconfirmed_missing = missing_visible - confirmed_missing
        if unconfirmed_missing:
            warnings.append("Data terakhir dipertahankan untuk instansi yang belum muncul: " + ", ".join(sorted(unconfirmed_missing)))

        if (
            current_report and not missing_ids and not missing_visible
            and len(agencies) >= len(AGENCY_REGISTRY)
            and all(agencies.get(aid, {}).get("sscasnVisible") for aid in by_agency)
            and last_report.get("snapshotHash") == snapshot_hash
            and last_report.get("checkedAt") == meta_checked_at == checked_at
        ):
            return {
                "report": {**last_report, "sscasnState": spf_state, "checkedAtIso": checked_iso, "warnings": warnings, "unchanged": True},
                "catalog": None,
                "unchanged": True,
            }

        catalog = load_catalog()
        official_map = load_all_official_formations()
        rows_by_agency: dict[str, list[dict[str, Any]]] = {}
        for row in catalog["formasi"]:
            rows_by_agency.setdefault(row["agencyId"], []).append(row)
        pending_official_saves: dict[str, list[dict[str, Any]]] = {}
        highlighted: list[str] = []

        for agency_id, rows in sorted(by_agency.items()):
            sscasn_total = sum(parse_int_id(r.get("jumlah")) for r in rows)
            rek_id = rows[0].get("rekrutmen_id")
            previous_rows = rows_by_agency.get(agency_id, [])
            legacy_official = [row for row in previous_rows if row.get("origin", "official") == "official"]
            official_formations = official_map.get(agency_id) or legacy_official
            saved = agencies.get(agency_id)
            fetched = fetched_results.get(agency_id)
            if fetched and (fetched["formations"] or not official_formations):
                official_formations = fetched["formations"]
                pending_official_saves[agency_id] = official_formations
                saved = fetched["agency"]
                _save_agency_source(agency_id, fetched)
            elif legacy_official and not official_map.get(agency_id):
                pending_official_saves[agency_id] = legacy_official

            agency_obj = dict(saved) if saved else {}
            spec = AGENCIES_BY_ID[agency_id]
            if not agency_obj:
                agency_obj = {
                    "id": spec.id,
                    "name": spec.name,
                    "short": spec.short,
                    "group": spec.group,
                    "url": spec.url,
                    "quota": sscasn_total,
                    "checkedAt": checked_at,
                    "year": 2026,
                    "status": "published",
                    "source": "https://sscasn.bkn.go.id/daftar-formasi",
                    "docs": [],
                    "selection": {"skd": "CAT BKN", "skb": None, "additional": None, "mode": "pending"},
                }

            agency_obj["url"] = spec.url
            agency_obj["status"] = "published"
            if agency_obj.get("quota") is None or sscasn_total > 0:
                agency_obj["quota"] = sscasn_total
            agency_obj["selection"] = normalize_selection_mode(agency_obj.get("selection"))
            agency_obj["sscasnId"] = rek_id
            agency_obj["sscasnVisible"] = True
            agency_obj["sscasnCheckedAt"] = checked_iso
            agency_obj["sscasnRowCount"] = len(rows)

            tah = tahapan_by_inst.get(agency_id)
            if tah:
                schedule = extract_sscasn_schedule(tah)
                if schedule:
                    agency_obj["selection"]["schedule"] = schedule
                if not agency_obj.get("docs"):
                    for st in tah.get("rekrutmen_tahapan") or []:
                        link = clean_ws(st.get("link"))
                        if link.startswith("https://"):
                            agency_obj["docs"] = [{"label": "Kanal resmi pendaftaran instansi", "url": link, "format": "Portal", "category": "lainnya"}]
                            break
            if not agency_obj.get("docs"):
                agency_obj["docs"] = [
                    {"label": "Daftar formasi di portal SSCASN", "url": "https://sscasn.bkn.go.id/daftar-formasi", "format": "Portal", "category": "lainnya"}
                ]

            # Build 100% SSCASN aggregated entries and cross-verify against official agency formations
            sscasn_formasi = _aggregate_sscasn_formations(
                agency_id,
                rows,
                checked_at,
                "https://sscasn.bkn.go.id/daftar-formasi",
                [row for row in previous_rows if row.get("origin") in ("sscasn", "merged")],
            )
            verified_formasi = cross_verify_sscasn_formations(sscasn_formasi, official_formations)
            upsert_agency_result(catalog, agency_obj, verified_formasi)
            highlighted.extend(f["id"] for f in verified_formasi[:2])

        for agency_id, saved in agencies.items():
            if agency_id in by_agency or agency_id in unconfirmed_missing:
                continue
            spec = AGENCIES_BY_ID.get(agency_id)
            reconciled = dict(saved)
            if spec:
                reconciled["url"] = spec.url
            had_sscasn_rows = any(
                f.get("agencyId") == agency_id and f.get("origin") in ("sscasn", "merged")
                for f in rows_by_agency.get(agency_id, [])
            )
            reconciled["sscasnVisible"] = False
            reconciled.pop("sscasnId", None)
            reconciled.pop("sscasnRowCount", None)
            reconciled["sscasnCheckedAt"] = checked_iso

            if had_sscasn_rows:
                official_formations = official_map.get(agency_id, [])
                if official_formations:
                    upsert_agency_result(
                        catalog,
                        {**reconciled, "quota": sum(row.get("total") or 0 for row in official_formations) or None},
                        tag_official_only_formations(official_formations),
                    )
                else:
                    if not _has_verified_official_docs(reconciled):
                        reconciled["status"] = "pending"
                        reconciled["quota"] = None
                        reconciled["docs"] = []
                        if spec:
                            reconciled["source"] = spec.url
                            reconciled["lastFetchNote"] = (
                                "Terkonfirmasi dalam daftar 24 instansi CPNS 2026; rincian SSCASN dan instansi masih ditunggu."
                            )
                    upsert_agency_result(catalog, reconciled, [])
            else:
                catalog["agencies"] = [
                    reconciled if a.get("id") == agency_id else a
                    for a in catalog.get("agencies", [])
                ]

        present_ids = {a["id"] for a in catalog.get("agencies", [])}
        for spec in AGENCY_REGISTRY:
            if spec.id not in present_ids:
                catalog["agencies"].append({
                    "id": spec.id,
                    "name": spec.name,
                    "short": spec.short,
                    "group": spec.group,
                    "url": spec.url,
                    "quota": None,
                    "checkedAt": checked_at,
                    "year": 2026,
                    "status": "pending",
                    "source": spec.url,
                    "docs": [],
                    "selection": None,
                    "sscasnVisible": False,
                    "lastFetchNote": "Terkonfirmasi dalam daftar 24 instansi CPNS 2026; rincian SSCASN dan instansi masih ditunggu.",
                })

        catalog["checkedAt"] = checked_at
        if pending_official_saves:
            save_all_official_formations(pending_official_saves)
        saved_catalog = save_catalog(catalog)
        report = {
            "schemaVersion": 1,
            "year": 2026,
            "mode": "live",
            "sscasnState": spf_state,
            "checkedAt": checked_at,
            "checkedAtIso": checked_iso,
            "agencyIds": sorted(by_agency.keys()),
            "formationIds": highlighted,
            "totalSscasnRows": len(cpns_rows),
            "matchedAgencies": len(by_agency),
            "usedSavedDetails": sorted(used_saved),
            "fetchedMissing": sorted(fetched_missing),
            "warnings": warnings,
            "snapshotHash": snapshot_hash,
            "snapshotStartedAt": snapshot_started_at,
            "unconfirmedSscasnAbsences": sorted(unconfirmed_missing if spf_state == "live" else unconfirmed_missing & prior_missing),
            "catalogUpdatedAt": (saved_catalog.get("coverage") or {}).get("updatedAt"),
            "unchanged": False,
        }
        save_live_sync_report(report)
        return {"report": report, "catalog": saved_catalog, "unchanged": False}

    def write_sync() -> dict[str, Any]:
        with db.catalog_transaction():
            return _commit_sync()

    if write_lock is not None:
        async with write_lock:
            return await asyncio.to_thread(write_sync)
    return await asyncio.to_thread(write_sync)
