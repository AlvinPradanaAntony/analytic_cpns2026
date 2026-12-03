from __future__ import annotations

import asyncio
import hashlib
import time
from argparse import Namespace
from contextlib import nullcontext
from copy import deepcopy
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from scrapling.parser import Selector
from scraper import agencies, cli, db, parsers, server, sscasn, store
from scraper.agencies import SourceFetchError
from scraper.parsers import (
    detect_selection_from_pages,
    extract_pdf_pages_text,
    extract_requirements_summary,
    make_allocations,
    parse_dynamic_formation_tables,
    parse_qualifications,
    select_formation_table_pages,
)
from scraper.registry import AGENCIES_BY_ID
from scraper.sscasn import cross_verify_sscasn_formations, extract_sscasn_schedule


class _InMemoryStore:
    def __init__(self, initial_catalog: dict | None = None):
        self.catalog = deepcopy(initial_catalog) if initial_catalog else None
        self.sync_report = None
        self.cache: dict[str, tuple[dict, dict, float]] = {}


def _install_fake_db(monkeypatch, mem: _InMemoryStore):
    monkeypatch.setenv("DATABASE_URL", "postgresql://test:test@localhost:5432/test")
    monkeypatch.setattr(db, "init_schema", lambda: None)
    monkeypatch.setattr(db, "close_pool", lambda: None)
    monkeypatch.setattr(db, "catalog_transaction", nullcontext)
    monkeypatch.setattr(db, "pg_load_catalog", lambda: deepcopy(mem.catalog))
    monkeypatch.setattr(db, "pg_load_catalog_index", db.pg_load_catalog)
    monkeypatch.setattr(db, "pg_load_agencies", lambda: deepcopy((mem.catalog or {}).get("agencies", [])))
    monkeypatch.setattr(db, "pg_load_catalog_meta", lambda: (
        (mem.catalog or {}).get("checkedAt"),
        ((mem.catalog or {}).get("coverage") or {}).get("updatedAt"),
    ))
    monkeypatch.setattr(sscasn, "_MEM_CACHE", {})
    monkeypatch.setattr(agencies, "_TAHAPAN_MEM_CACHE", (None, 0.0))

    def _save_catalog(cat: dict):
        mem.catalog = deepcopy(cat)

    monkeypatch.setattr(db, "pg_save_catalog", _save_catalog)
    monkeypatch.setattr(db, "pg_load_latest_sync_report", lambda: deepcopy(mem.sync_report))

    def _save_report(rep: dict):
        mem.sync_report = deepcopy(rep)

    monkeypatch.setattr(db, "pg_save_sync_report", _save_report)
    monkeypatch.setattr(
        db,
        "pg_load_cache",
        lambda key: mem.cache.get(key, (None, {}, None)),
    )

    def _save_cache(key: str, payload: dict, meta: dict | None = None):
        mem.cache[key] = (deepcopy(payload), deepcopy(meta or {}), time.time())

    monkeypatch.setattr(db, "pg_save_cache", _save_cache)
    monkeypatch.setattr(db, "pg_load_cache_meta", lambda key: db.pg_load_cache(key)[1:])
    monkeypatch.setattr(db, "pg_save_cache_meta", lambda key, meta: _save_cache(key, db.pg_load_cache(key)[0] or {}, meta))
    monkeypatch.setattr(db, "pg_load_cache_prefix", lambda prefix: {
        key: deepcopy(payload) for key, (payload, _, _) in mem.cache.items() if key.startswith(prefix)
    })

    def save_cache_batch(entries):
        for key, payload, meta in entries:
            _save_cache(key, payload, meta)

    monkeypatch.setattr(db, "pg_save_cache_batch", save_cache_batch)


def test_parse_qualifications_and_allocations():
    quals = parse_qualifications(
        "D-IV Sistem Informasi | S-1 Teknik Informatika | S-1 Ilmu Komputer\n- SLTA sederajat"
    )
    degrees = [q["degree"] for q in quals]
    assert degrees == ["D-IV", "S-1", "SLTA sederajat"]
    assert quals[0]["majors"] == ["Sistem Informasi"]
    assert quals[1]["majors"] == ["Teknik Informatika", "Ilmu Komputer"]

    allocs = make_allocations(umum=10, cum_laude=2, disabilitas=0, papua=1)
    assert allocs == [
        {"type": "Umum", "quota": 10},
        {"type": "Lulusan terbaik", "quota": 2},
        {"type": "Putra/Putri Papua", "quota": 1},
    ]


def test_upsert_idempotent_no_duplicates():
    cat = {
        "schemaVersion": 1,
        "year": 2026,
        "checkedAt": "2026-11-28",
        "national": dict(store.DEFAULT_NATIONAL),
        "agencies": [],
        "formasi": [],
    }
    agency = {
        "id": "kemenkum",
        "name": "Kementerian Hukum",
        "short": "Kemenkum",
        "group": "Kementerian",
        "url": "https://casn.kemenkum.go.id/",
        "quota": 20,
        "status": "published",
        "source": "https://casn.kemenkum.go.id/download/1",
        "checkedAt": "2026-11-28",
        "docs": [],
        "selection": {"skd": "CAT BKN", "skb": "CAT BKN", "additional": None},
    }
    rows = [
        {
            "id": "kemenkum-test",
            "agencyId": "kemenkum",
            "title": "Pemeriksa Merek Ahli Pertama",
            "location": "Unit Pusat",
            "qualifications": [{"degree": "S-1", "majors": ["Hukum"]}],
            "allocations": [{"type": "Umum", "quota": 20}],
            "total": 20,
            "source": "https://casn.kemenkum.go.id/download/1",
            "section": "Lampiran",
            "page": 13,
            "checkedAt": "2026-11-28",
        }
    ]
    store.upsert_agency_result(cat, agency, rows)
    store.upsert_agency_result(cat, agency, rows)
    assert len(cat["agencies"]) == 1
    assert len(cat["formasi"]) == 1


def test_empty_db_returns_empty_catalog_without_fallback(monkeypatch):
    mem = _InMemoryStore(initial_catalog=None)
    _install_fake_db(monkeypatch, mem)

    loaded = store.load_catalog()
    assert loaded["schemaVersion"] == 1
    assert loaded["year"] == 2026
    assert loaded["agencies"] == []
    assert loaded["formasi"] == []
    assert loaded["national"] is None
    assert loaded["checkedAt"] is None
    assert store.load_live_sync_report() is None


def test_source_failure_preserves_last_valid_catalog(monkeypatch):
    mem = _InMemoryStore(
        initial_catalog={
            "schemaVersion": 1,
            "year": 2026,
            "checkedAt": "2026-11-28",
            "national": dict(store.DEFAULT_NATIONAL),
            "agencies": [
                {
                    "id": "kemenkum",
                    "name": "Kementerian Hukum",
                    "short": "Kemenkum",
                    "group": "Kementerian",
                    "url": "https://casn.kemenkum.go.id/",
                    "quota": 1297,
                    "status": "published",
                    "source": "https://casn.kemenkum.go.id/download/1",
                    "checkedAt": "2026-11-28",
                    "docs": [],
                    "selection": {"skd": "CAT BKN", "skb": "CAT BKN", "additional": None},
                }
            ],
            "formasi": [],
        }
    )
    _install_fake_db(monkeypatch, mem)

    with patch.object(server, "fetch_agency", new=AsyncMock(side_effect=SourceFetchError("Timeout"))):
        code, payload = asyncio.run(server._execute_agency_fetch("kemenkum"))

    assert code == 502
    assert payload["ok"] is False
    assert payload["preserved"] is True
    assert payload["catalog"]["agencies"][0]["quota"] == 1297


def test_single_flight_coalescing_deduplicates_concurrent_fetch(monkeypatch):
    mem = _InMemoryStore(
        initial_catalog={
            "schemaVersion": 1,
            "year": 2026,
            "checkedAt": "2026-11-28",
            "national": dict(store.DEFAULT_NATIONAL),
            "agencies": [],
            "formasi": [],
        }
    )
    _install_fake_db(monkeypatch, mem)

    calls = 0

    async def slow_fetch(agency_id: str, include_formations: bool = True):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)
        return {
            "agency": {
                "id": agency_id,
                "name": "Kementerian Hukum",
                "short": "Kemenkum",
                "group": "Kementerian",
                "url": "https://casn.kemenkum.go.id/",
                "quota": 1297,
                "status": "published",
                "source": "https://casn.kemenkum.go.id/",
                "checkedAt": "2026-11-29",
                "docs": [],
                "selection": {"skd": "CAT BKN", "skb": "CAT BKN", "additional": None},
            },
            "formations": [],
            "status": "published",
            "checkedAt": "2026-11-29",
            "message": "OK",
        }

    async def run_three():
        return await asyncio.gather(
            server._coalesced_agency_fetch("kemenkum"),
            server._coalesced_agency_fetch("kemenkum"),
            server._coalesced_agency_fetch("kemenkum"),
        )

    with patch.object(server, "fetch_agency", new=slow_fetch):
        results = asyncio.run(run_three())

    assert calls == 1
    assert [code for code, _ in results] == [200, 200, 200]


def test_fastapi_endpoints_and_404(monkeypatch):
    mem = _InMemoryStore(initial_catalog=None)
    _install_fake_db(monkeypatch, mem)

    with TestClient(server.app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        body = health.json()
        assert body["ok"] is True
        assert body["storage"] == "neon"

        catalog = client.get("/api/catalog")
        assert catalog.status_code == 200
        assert catalog.json()["schemaVersion"] == 1
        assert catalog.json()["agencies"] == []
        assert catalog.json()["formasi"] == []

        missing = client.post("/api/agencies/tidak-ada/fetch")
        assert missing.status_code == 404


def test_cron_refresh_endpoint_and_secret(monkeypatch):
    mem = _InMemoryStore(initial_catalog=None)
    _install_fake_db(monkeypatch, mem)
    monkeypatch.setenv("CRON_SECRET", "rahasia-2026")

    fake_summary = {
        "ok": True,
        "checkedAtIso": "2026-11-29 02:00 WIB",
        "updatedAgencies": 2,
        "failedAgencies": [],
        "sscasnOk": True,
    }
    with patch.object(server, "_coalesced_cron_refresh", new=AsyncMock(return_value=fake_summary)):
        with TestClient(server.app) as client:
            monkeypatch.delenv("CRON_SECRET")
            assert client.post("/api/cron/refresh").status_code == 503
            monkeypatch.setenv("CRON_SECRET", "rahasia-2026")
            unauth = client.post("/api/cron/refresh")
            assert unauth.status_code == 401

            bad = client.post("/api/cron/refresh", headers={"Authorization": "Bearer salah"})
            assert bad.status_code == 401

            ok = client.post("/api/cron/refresh", headers={"Authorization": "Bearer rahasia-2026"})
            assert ok.status_code == 200
            body = ok.json()
            assert body["ok"] is True
            assert body["updatedAgencies"] == 2


def test_sse_events_endpoint_and_publish(monkeypatch):
    mem = _InMemoryStore(initial_catalog=None)
    _install_fake_db(monkeypatch, mem)

    queue: asyncio.Queue = asyncio.Queue(maxsize=4)
    server._sse_subscribers.add(queue)
    try:
        published = server._publish_catalog_event("cron-refresh")
        assert published["reason"] == "cron-refresh"
        delivered = queue.get_nowait()
        assert delivered["version"] == published["version"]
    finally:
        server._sse_subscribers.discard(queue)

    with TestClient(server.app) as client:
        with client.stream("GET", "/api/events?once=true") as resp:
            assert resp.status_code == 200
            assert resp.headers["content-type"].startswith("text/event-stream")
            body = "".join(resp.iter_text())
            assert "event: ready" in body
            assert f'"version":{server._catalog_version}' in body or f'"version": {server._catalog_version}' in body


def test_sscasn_sync_progress_and_status(monkeypatch):
    mem = _InMemoryStore(initial_catalog=None)
    _install_fake_db(monkeypatch, mem)

    queue: asyncio.Queue = asyncio.Queue(maxsize=4)
    server._sse_subscribers.add(queue)
    try:
        async def fake_sync_sscasn(*, max_cache_age: int = 60, write_lock=None, on_progress=None):
            assert on_progress is not None
            on_progress("fetching_sscasn", "Mengambil daftar SSCASN...")
            on_progress("saving", "Menyimpan katalog...")
            return {
                "report": {
                    "schemaVersion": 1,
                    "year": 2026,
                    "mode": "live",
                    "sscasnState": "live",
                    "checkedAt": "2026-11-29",
                    "checkedAtIso": "2026-11-29T13:30:00+07:00",
                    "agencyIds": ["kemenkum"],
                    "formationIds": ["f-1"],
                    "totalSscasnRows": 10,
                    "matchedAgencies": 1,
                    "usedSavedDetails": ["kemenkum"],
                    "fetchedMissing": [],
                    "warnings": [],
                },
                "catalog": {
                    "schemaVersion": 1,
                    "year": 2026,
                    "checkedAt": "2026-11-29",
                    "national": dict(store.DEFAULT_NATIONAL),
                    "agencies": [],
                    "formasi": [
                        {
                            "id": "f-1",
                            "agencyId": "kemenkum",
                            "title": "Analis Hukum",
                            "location": "Pusat",
                            "qualifications": [],
                            "allocations": [],
                            "total": 5,
                            "source": "https://sscasn.bkn.go.id/",
                            "section": "Data langsung SSCASN",
                            "checkedAt": "2026-11-29",
                        }
                    ],
                },
            }

        with patch.object(server, "sync_sscasn", new=fake_sync_sscasn):
            code, payload = asyncio.run(server._execute_sscasn_sync())

        assert code == 200
        assert payload["ok"] is True
        assert "source" not in payload["catalog"]["formasi"][0]
        assert server._sscasn_progress is None

        events = []
        while not queue.empty():
            events.append(queue.get_nowait())
        progress_events = [e for e in events if e.get("_event") == "sscasn-progress"]
        assert [e["stage"] for e in progress_events] == ["fetching_sscasn", "saving"]
        assert any(e.get("reason") == "sscasn-sync" for e in events)
    finally:
        server._sse_subscribers.discard(queue)

    with TestClient(server.app) as client:
        status = client.get("/api/sscasn/status")
        assert status.status_code == 200
        body = status.json()
        assert body["ok"] is True
        assert body["inFlight"] is False
        assert body["progress"] is None


def test_detect_selection_mode_full_cat_and_non_cat():
    full_cat = detect_selection_from_pages([
        "Seleksi Kompetensi Dasar (SKD) menggunakan Computer Assisted Test (CAT) BKN.",
        "Seleksi Kompetensi Bidang (SKB) dilaksanakan dengan CAT BKN dan tidak menyelenggarakan SKB tambahan.",
    ])
    assert full_cat["mode"] == "full_cat"
    assert full_cat["skd"] == "CAT BKN"
    assert full_cat["skb"] == "CAT BKN"
    assert full_cat["additional"] is False
    assert full_cat["page"] == 2

    non_cat = detect_selection_from_pages([
        "SKD menggunakan CAT BKN.",
        "SKB meliputi CAT BKN serta wawancara dan psikotes.",
    ])
    assert non_cat["mode"] == "cat_non_cat"
    assert non_cat["skb"] == "CAT dan non-CAT"
    assert non_cat["additional"] is False
    assert "wawancara" in non_cat["note"]
    assert "psikologi/psikotes" in non_cat["note"]

    without_additional = detect_selection_from_pages([
        "SKB terdiri dari CAT BKN dan non-CAT. Seleksi Kompetensi Bidang (SKB) Tambahan tidak dilaksanakan.",
    ])
    assert without_additional["mode"] == "cat_non_cat"
    assert without_additional["additional"] is False

    with_additional = detect_selection_from_pages([
        "SKB terdiri dari CAT BKN dan non-CAT. Seleksi Kompetensi Bidang (SKB) Tambahan meliputi tes bahasa Inggris.",
    ])
    assert with_additional["mode"] == "cat_non_cat"
    assert with_additional["additional"] is True

    assert sscasn.normalize_selection_mode({"skb": "CAT BKN", "additional": True})["mode"] == "full_cat"


def test_cross_verify_sscasn_formations_and_schedule():
    sscasn_rows = [
        {
            "id": "f-exact",
            "agencyId": "bpk",
            "title": "Pemeriksa Ahli Pertama",
            "location": "Kantor Pusat",
            "qualifications": [{"degree": "S-1", "majors": ["Akuntansi"]}],
            "allocations": [{"type": "Umum", "quota": 10}],
            "total": 10,
            "source": "https://sscasn.bkn.go.id/daftar-formasi",
            "section": "Data langsung SSCASN",
            "page": None,
            "origin": "sscasn",
        },
        {
            "id": "f-title-only",
            "agencyId": "bpk",
            "title": "Analis SDM Aparatur Ahli Pertama",
            "location": "Unit Regional Kalimantan",
            "qualifications": [{"degree": "S-1", "majors": ["Manajemen"]}],
            "allocations": [{"type": "Umum", "quota": 4}],
            "total": 4,
            "source": "https://sscasn.bkn.go.id/daftar-formasi",
            "section": "Data langsung SSCASN",
            "page": None,
            "origin": "sscasn",
        },
        {
            "id": "f-diff",
            "agencyId": "bpk",
            "title": "Auditor Ahli Pertama",
            "location": "Unit Pusat",
            "qualifications": [],
            "allocations": [{"type": "Umum", "quota": 5}],
            "total": 5,
            "source": "https://sscasn.bkn.go.id/daftar-formasi",
            "section": "Data langsung SSCASN",
            "page": None,
            "origin": "sscasn",
        },
        {
            "id": "f-only-sscasn",
            "agencyId": "bpk",
            "title": "Pranata Komputer Terampil",
            "location": "Unit Pusat",
            "qualifications": [],
            "allocations": [{"type": "Umum", "quota": 2}],
            "total": 2,
            "source": "https://sscasn.bkn.go.id/daftar-formasi",
            "section": "Data langsung SSCASN",
            "page": None,
            "origin": "sscasn",
        },
    ]
    official_rows = [
        {
            "id": "off-1",
            "agencyId": "bpk",
            "title": "JF Pemeriksa Ahli Pertama",
            "location": "Kantor Pusat",
            "total": 10,
            "source": "https://rekrutmen-asn.bpk.go.id/pengumuman.pdf",
            "section": "Lampiran I",
            "page": 5,
        },
        {
            "id": "off-2",
            "agencyId": "bpk",
            "title": "Analis SDM Aparatur Ahli Pertama",
            "location": None,
            "total": 4,
            "source": "https://rekrutmen-asn.bpk.go.id/pengumuman.pdf",
            "section": "Lampiran II",
            "page": 8,
        },
        {
            "id": "off-3",
            "agencyId": "bpk",
            "title": "Auditor Ahli Pertama",
            "location": "Unit Pusat",
            "total": 8,
            "source": "https://rekrutmen-asn.bpk.go.id/pengumuman.pdf",
            "section": "Lampiran I",
            "page": 6,
        },
    ]

    verified = cross_verify_sscasn_formations(sscasn_rows, official_rows)
    by_id = {row["id"]: row for row in verified}

    assert by_id["f-exact"]["verification"]["status"] == "verified"
    assert by_id["f-exact"]["origin"] == "merged"
    assert by_id["f-exact"]["page"] == 5
    assert by_id["f-exact"]["source"] == "https://rekrutmen-asn.bpk.go.id/pengumuman.pdf"

    assert by_id["f-title-only"]["verification"]["status"] == "title_matched"
    assert by_id["f-title-only"]["page"] == 8

    assert by_id["f-diff"]["verification"]["status"] == "quota_diff"
    assert by_id["f-diff"]["verification"]["officialTotal"] == 8

    assert by_id["f-only-sscasn"]["verification"]["status"] == "sscasn_only"
    assert by_id["f-only-sscasn"]["source"] == "https://sscasn.bkn.go.id/daftar-formasi"

    schedule = extract_sscasn_schedule({
        "rekrutmen_tahapan": [
            {"urutan": 2, "nama": "Pendaftaran", "tanggal_mulai": "2026-11-27 00:00:00", "tanggal_akhir": "2026-12-21 23:59:00", "link": "https://sscasn.bkn.go.id/"},
            {"urutan": 1, "nama": None, "tanggal_mulai": "2026-11-25 00:00:00", "tanggal_akhir": "2026-11-26 00:00:00", "link": ""},
        ]
    })
    assert schedule == [
        {"name": "Pendaftaran", "startsAt": "2026-11-27 00:00:00", "endsAt": "2026-12-21 23:59:00", "link": "https://sscasn.bkn.go.id/"}
    ]


def test_dynamic_table_parser_and_requirements_summary():
    pages = [
        "PENGUMUMAN CPNS 2026\nPersyaratan: Usia paling rendah 18 tahun dan paling tinggi 35 tahun. Ijazah S-1/D-IV dari perguruan tinggi terakreditasi minimal B dengan IPK minimal 3,00. Bersedia tidak mengajukan pindah paling singkat 5 tahun.",
        "No Nama Jabatan Kualifikasi Pendidikan Jenis Kebutuhan Jumlah Formasi Umum Disabilitas Putra/Putri Papua cum laude",
    ]
    summary = extract_requirements_summary(pages)
    assert summary is not None
    assert "IPK minimal 3,00" in summary
    assert "akreditasi minimal B" in summary
    assert "usia 18–35 tahun" in summary
    assert "S-1/D-IV" in summary
    assert "tidak pindah minimal 5 tahun" in summary

    summary_pages, detail_pages = select_formation_table_pages(pages)
    assert summary_pages == [2]
    assert detail_pages == []

    tables = [
        (
            2,
            [
                ["", "Nama Jabatan", "Kualifikasi Pendidikan", "Jenis Kebutuhan", "", "", "", "", "Jumlah Formasi"],
                ["", "", "", "Umum", "Disabilitas", "Putra/Putri", "Papua", "cum laude", ""],
                ["No", "", "", "", "", "", "", "", ""],
                ["1", "Analis Kebijakan Ahli Pertama", "S-1 Hukum | S-1 Manajemen", "44", "-", "-", "6", "50"],
            ],
        )
    ]
    entries = parse_dynamic_formation_tables(tables, pages)
    assert len(entries) == 1
    assert entries[0]["title"] == "Analis Kebijakan Ahli Pertama"
    assert entries[0]["umum"] == 44
    assert entries[0]["cum"] == 6
    assert entries[0]["total"] == 50


def test_smart_portal_crawls_subpage_and_rejects_non_cpns(monkeypatch):
    class _FakeResp:
        def __init__(self, html: str, status: int = 200):
            self.status = status
            self.body = html.encode("utf-8")
            self._sel = Selector(html)

        def css(self, query: str):
            return self._sel.css(query)

    bgn_listing = """
    <html><body>
      <a href="/news/pengumuman/perbaikan-pengumuman-seleksi-terbuka-jpt-pratama">Perbaikan Pengumuman JPT Pratama</a>
      <a href="/news/pengumuman/pengumuman-seleksi-cpns-badan-gizi-nasional-tahun-anggaran-2026">
        <script>(() => { const x = 1; })();</script>
        Pengumuman Seleksi CPNS Badan Gizi Nasional Tahun Anggaran 2026
      </a>
    </body></html>
    """
    bgn_detail = """
    <html><body><main>
      <h1>Pengumuman Seleksi CPNS BGN 2026</h1>
      <p>Persyaratan utama: Usia 18-35 tahun, ijazah S-1/D-IV terakreditasi minimal B, IPK minimal 3,00.</p>
      <a href="https://drive.google.com/file/d/15rhLSxg2MdqSynsw23b4m_PRjCuQHhyz/view?usp=sharing">Unduh Pengumuman Seleksi CPNS BGN 2026</a>
      <a href="https://drive.google.com/file/d/1kDb4n_ZkALVU-IbIPegICkeD9uHYOC2a/view?usp=sharing">Format Surat Pernyataan Penempatan</a>
    </main></body></html>
    """
    jpt_only = """
    <html><body>
      <a href="https://example.go.id/jpt-2026.pdf">Pengumuman Hasil Seleksi Terbuka Jabatan Pimpinan Tinggi Pratama Tahun 2026</a>
    </body></html>
    """

    async def fake_fetch_http(url: str, **kwargs):
        if url == "https://www.bgn.go.id/news/pengumuman/":
            return _FakeResp(bgn_listing)
        if url.endswith("pengumuman-seleksi-cpns-badan-gizi-nasional-tahun-anggaran-2026"):
            return _FakeResp(bgn_detail)
        if url == "https://www.kemenpora.go.id/pengumuman":
            return _FakeResp(jpt_only)
        raise SourceFetchError(f"Unexpected URL {url}")

    monkeypatch.setattr(agencies, "_fetch_http", fake_fetch_http)
    monkeypatch.setattr(agencies, "_fetch_browser", fake_fetch_http)
    monkeypatch.setattr(agencies, "_get_cached_tahapan_urls", lambda aid: [])
    _install_fake_db(monkeypatch, _InMemoryStore())
    monkeypatch.setattr(agencies, "_download_pdf_bytes_with_meta", AsyncMock(return_value=(b"%PDF-1.7 fake", {})))
    monkeypatch.setattr(
        agencies,
        "extract_pdf_pages_text",
        lambda b: [
            "PENGUMUMAN CPNS BGN 2026. IPK minimal 3,00. Terakreditasi minimal B. Usia 18-35 tahun.",
            "Seleksi Kompetensi Dasar (SKD) menggunakan CAT BKN. Seleksi Kompetensi Bidang (SKB) CAT BKN dan wawancara.",
        ],
    )
    monkeypatch.setattr(agencies, "extract_pdf_tables_for_pages", lambda b, p: [])

    bgn_res = asyncio.run(agencies.fetch_agency("bgn"))
    assert bgn_res["status"] == "published"
    assert len(bgn_res["agency"]["docs"]) == 2
    assert any(d["category"] == "pengumuman" for d in bgn_res["agency"]["docs"])
    assert any(d["category"] == "format_surat" for d in bgn_res["agency"]["docs"])
    assert bgn_res["agency"]["selection"]["mode"] == "cat_non_cat"
    assert bgn_res["agency"]["selection"]["additional"] is False
    assert "IPK minimal 3,00" in bgn_res["agency"]["educationNote"]

    pora_res = asyncio.run(agencies.fetch_agency("kemenpora"))
    assert pora_res["status"] == "pending"
    assert pora_res["agency"]["docs"] == []


def test_kemenkeu_api_pascal_case_and_sscasn_refetch(monkeypatch):
    mem = _InMemoryStore(
        initial_catalog={
            "schemaVersion": 1,
            "year": 2026,
            "checkedAt": "2026-11-29",
            "national": dict(store.DEFAULT_NATIONAL),
            "agencies": [
                {
                    "id": "bgn",
                    "name": "Badan Gizi Nasional",
                    "short": "BGN",
                    "group": "Lembaga",
                    "url": "https://www.bgn.go.id/news/pengumuman/",
                    "quota": 1618,
                    "status": "published",
                    "source": "https://sscasn.bkn.go.id/daftar-formasi",
                    "checkedAt": "2026-11-29",
                    "docs": [
                        {
                            "label": "Kanal resmi pendaftaran instansi",
                            "url": "https://www.bgn.go.id/news/pengumuman/x",
                            "format": "Portal",
                            "category": "lainnya",
                        }
                    ],
                    "selection": {"skd": "CAT BKN", "skb": None, "additional": None, "mode": "pending"},
                }
            ],
            "formasi": [],
        }
    )
    _install_fake_db(monkeypatch, mem)

    monkeypatch.setattr(
        agencies,
        "_fetch_json_api",
        AsyncMock(
            return_value={
                "data": [
                    {
                        "Id": "abc-123",
                        "Judul": "PENGUMUMAN REKRUTMEN CALON PEGAWAI NEGERI SIPIL KEMENTERIAN KEUANGAN TAHUN 2026",
                    }
                ]
            }
        ),
    )
    monkeypatch.setattr(agencies, "_download_pdf_bytes_with_meta", AsyncMock(return_value=(b"%PDF-1.4 fake", {})))
    monkeypatch.setattr(
        agencies,
        "extract_pdf_pages_text",
        lambda b: ["PENGUMUMAN CPNS 2026. IPK minimal 3,00. SKD CAT BKN. SKB CAT BKN tanpa SKB tambahan."],
    )
    monkeypatch.setattr(agencies, "extract_pdf_tables_for_pages", lambda b, p: [])

    kemenkeu_res = asyncio.run(agencies.fetch_agency("kemenkeu"))
    assert kemenkeu_res["status"] == "published"
    assert kemenkeu_res["agency"]["docs"][0]["url"].endswith("/DokumenPengumuman/abc-123")
    assert "REKRUTMEN" in kemenkeu_res["agency"]["docs"][0]["label"]
    assert kemenkeu_res["agency"]["selection"]["mode"] == "full_cat"

    # Verify sync_sscasn triggers fetch_agency when saved agency lacks verified official docs
    spf_payload = {
        "error": False,
        "data": [
            {
                "instansi": "Badan Gizi Nasional",
                "rekrutmen_id": "rek-bgn",
                "jenis_pengadaan": "CPNS",
                "nama_jabatan": "Analis Kebijakan Ahli Pertama",
                "lokasi_formasi": "Biro Hukum",
                "nama_pendidikan": "S-1 Hukum",
                "jenis_formasi": "UMUM",
                "jumlah": 5,
            }
        ],
    }
    spf_payload["data"].append({**spf_payload["data"][0], "jenis_formasi": "DISABILITAS", "jumlah": 1})
    tah_payload = {"error": False, "data": []}

    async def fake_fetch_sscasn(url: str, cache_key: str, *, max_age_seconds: int = 120):
        return (spf_payload if cache_key == "sscasn_spf" else tah_payload), "live", None

    fetch_mock = AsyncMock(
        return_value={
            "agency": {
                **AGENCIES_BY_ID["bgn"].__dict__,
                "quota": 1618,
                "checkedAt": "2026-11-30",
                "year": 2026,
                "status": "published",
                "source": "https://drive.google.com/file/d/xyz/view",
                "docs": [
                    {
                        "label": "Pengumuman CPNS BGN 2026",
                        "url": "https://drive.google.com/file/d/xyz/view",
                        "format": "PDF (Drive)",
                        "category": "pengumuman",
                    }
                ],
                "selection": {"skd": "CAT BKN", "skb": "CAT dan non-CAT", "additional": True, "mode": "cat_non_cat"},
            },
            "formations": [],
            "checkedAt": "2026-11-30",
            "status": "published",
            "message": "OK",
        }
    )

    monkeypatch.setattr(sscasn, "_fetch_sscasn_json", fake_fetch_sscasn)
    monkeypatch.setattr(sscasn, "fetch_agency", fetch_mock)

    sync_out = asyncio.run(sscasn.sync_sscasn())
    assert "bgn" in sync_out["report"]["fetchedMissing"]
    fetch_mock.assert_awaited_once_with("bgn")
    catalog = store.load_catalog()
    bgn = next(agency for agency in catalog["agencies"] if agency["id"] == "bgn")
    bgn_formations = [row for row in catalog["formasi"] if row["agencyId"] == "bgn"]
    assert bgn["sscasnRowCount"] == 2
    assert len(bgn_formations) == 1
    assert bgn_formations[0]["total"] == 6

    catalog = sscasn.persist_official_fetches({"bgn": fetch_mock.return_value})
    refreshed_bgn = next(agency for agency in catalog["agencies"] if agency["id"] == "bgn")
    assert refreshed_bgn["sscasnRowCount"] == 2


def test_backfill_sscasn_row_counts_from_cache_and_fallback():
    updates: list[tuple[int, str]] = []

    class _Result:
        def __init__(self, rows):
            self._rows = rows

        def fetchall(self):
            return self._rows

        def fetchone(self):
            return self._rows[0] if self._rows else None

    class _FakeConn:
        def execute(self, sql, params=None):
            if "FROM agencies WHERE sscasn_visible IS TRUE" in sql:
                return _Result([{"id": "bgn"}, {"id": "kemendukbangga"}])
            if "FROM sscasn_cache" in sql:
                return _Result(
                    [
                        {
                            "payload": {
                                "data": [
                                    {"instansi": "Badan Gizi Nasional", "jenis_pengadaan": "CPNS"},
                                    {"instansi": "Badan Gizi Nasional", "jenis_pengadaan": "CPNS"},
                                    {"instansi": "Badan Gizi Nasional", "jenis_pengadaan": "PPPK"},
                                ]
                            }
                        }
                    ]
                )
            if "FROM formasi" in sql:
                return _Result([{"agency_id": "kemendukbangga", "cnt": 173}])
            if "UPDATE agencies" in sql and "FROM UNNEST" in sql:
                updates.append(params)
                return _Result([])
            raise AssertionError(f"Unexpected SQL: {sql}")

    db._backfill_sscasn_row_counts(_FakeConn())
    assert updates == [(["bgn", "kemendukbangga"], [2, 173])]


def test_sync_sscasn_reconciles_disappeared_agency(monkeypatch):
    mem = _InMemoryStore(
        initial_catalog={
            "schemaVersion": 1,
            "year": 2026,
            "checkedAt": "2026-11-30",
            "national": dict(store.DEFAULT_NATIONAL),
            "agencies": [
                {
                    **AGENCIES_BY_ID["bgn"].__dict__,
                    "quota": 6,
                    "checkedAt": "2026-11-30",
                    "year": 2026,
                    "status": "published",
                    "docs": [
                        {
                            "label": "Pengumuman BGN",
                            "url": "https://bgn.go.id/pengumuman.pdf",
                            "format": "PDF",
                            "category": "pengumuman",
                        }
                    ],
                    "selection": {"skd": "CAT BKN", "skb": "CAT BKN", "additional": False, "mode": "full_cat"},
                    "sscasnVisible": True,
                    "sscasnRowCount": 2,
                    "sscasnCheckedAt": "2026-11-30T11:00:00+07:00",
                },
                {
                    **AGENCIES_BY_ID["kemendukbangga"].__dict__,
                    "quota": 100,
                    "checkedAt": "2026-11-30",
                    "year": 2026,
                    "status": "published",
                    "docs": [
                        {
                            "label": "Pengumuman Kemendukbangga",
                            "url": "https://drive.google.com/file/d/test/view",
                            "format": "PDF (Drive)",
                            "category": "pengumuman",
                        }
                    ],
                    "selection": {"skd": "CAT BKN", "skb": "CAT BKN", "additional": False, "mode": "full_cat"},
                    "sscasnVisible": True,
                    "sscasnRowCount": 173,
                    "sscasnCheckedAt": "2026-11-30T11:00:00+07:00",
                },
            ],
            "formasi": [
                {
                    "id": "kemendukbangga-sscasn-old",
                    "agencyId": "kemendukbangga",
                    "title": "Jabatan Lama SSCASN",
                    "location": "Pusat",
                    "qualifications": [],
                    "allocations": [{"type": "Umum", "quota": 1}],
                    "total": 1,
                    "year": 2026,
                    "checkedAt": "2026-11-30",
                    "source": "https://sscasn.bkn.go.id/daftar-formasi",
                    "section": "Data langsung SSCASN",
                    "page": None,
                    "origin": "sscasn",
                }
            ],
        }
    )
    _install_fake_db(monkeypatch, mem)
    store.save_official_formations(
        "kemendukbangga",
        [
            {
                "id": "kemendukbangga-off-1",
                "agencyId": "kemendukbangga",
                "title": "Penata Kelola Pemerintahan",
                "location": "Pusat",
                "qualifications": [],
                "allocations": [{"type": "Umum", "quota": 2}],
                "total": 2,
                "year": 2026,
                "checkedAt": "2026-11-30",
                "source": "https://drive.google.com/file/d/test/view",
                "section": "Lampiran",
                "page": 1,
                "origin": "official",
            }
        ],
    )

    spf_payload = {
        "error": False,
        "data": [
            {
                "instansi": "Badan Gizi Nasional",
                "rekrutmen_id": "rek-bgn",
                "jenis_pengadaan": "CPNS",
                "nama_jabatan": "Auditor Ahli Pertama",
                "lokasi_formasi": "Pusat",
                "nama_pendidikan": "S-1 Akuntansi",
                "jenis_formasi": "UMUM",
                "jumlah": 3,
            }
        ],
    }

    async def fake_fetch(url: str, cache_key: str, *, max_age_seconds: int = 120):
        return (spf_payload if cache_key == "sscasn_spf" else {"error": False, "data": []}), "live", None

    monkeypatch.setattr(sscasn, "_fetch_sscasn_json", fake_fetch)
    first = asyncio.run(sscasn.sync_sscasn())
    assert first["report"]["unconfirmedSscasnAbsences"] == ["kemendukbangga"]
    assert any(row["id"] == "kemendukbangga-sscasn-old" for row in first["catalog"]["formasi"])

    async def cached_fetch(url: str, cache_key: str, *, max_age_seconds: int = 120):
        payload, _, warning = await fake_fetch(url, cache_key)
        return payload, "cached_fresh", warning

    monkeypatch.setattr(sscasn, "_fetch_sscasn_json", cached_fetch)
    cached = asyncio.run(sscasn.sync_sscasn())
    assert cached["report"]["unconfirmedSscasnAbsences"] == ["kemendukbangga"]
    assert any(row["id"] == "kemendukbangga-sscasn-old" for row in cached["catalog"]["formasi"])

    monkeypatch.setattr(sscasn, "_fetch_sscasn_json", fake_fetch)
    out = asyncio.run(sscasn.sync_sscasn())
    cat = out["catalog"]

    visible = [a["id"] for a in cat["agencies"] if a.get("sscasnVisible") is True]
    assert visible == ["bgn"]
    kemenduk = next(a for a in cat["agencies"] if a["id"] == "kemendukbangga")
    assert kemenduk["sscasnVisible"] is False
    assert "sscasnRowCount" not in kemenduk
    kemenduk_rows = [f for f in cat["formasi"] if f["agencyId"] == "kemendukbangga"]
    assert [f["id"] for f in kemenduk_rows] == ["kemendukbangga-off-1"]
    assert kemenduk_rows[0]["verification"]["status"] == "official_only"


def test_compact_spf_payload_strips_unused_fields_and_non_cpns():
    raw = {
        "error": False,
        "data": [
            {
                "instansi": "Badan Gizi Nasional",
                "rekrutmen_id": "rek-1",
                "jenis_pengadaan": "CPNS",
                "nama_event": "Seleksi CASN Nasional 2026",
                "nama_jabatan": "Auditor",
                "lokasi_formasi": "Pusat",
                "nama_pendidikan": "S-1 Akuntansi",
                "jenis_formasi": "UMUM",
                "jumlah": 2,
                "persyaratan": [{"id": "1", "nama": "KTP"}] * 20,
                "jabatan_kode": "JF001",
            },
            {
                "instansi": "Kementerian Sosial",
                "jenis_pengadaan": "PPPK Guru",
                "nama_event": "Seleksi PPPK",
                "nama_jabatan": "Guru",
                "jumlah": 5,
            },
        ],
    }
    compact = sscasn._compact_spf_payload(raw)
    assert compact["error"] is False
    assert len(compact["data"]) == 1
    row = compact["data"][0]
    assert row["instansi"] == "Badan Gizi Nasional"
    assert row["jumlah"] == 2
    assert "persyaratan" not in row
    assert "jabatan_kode" not in row


def test_sync_sscasn_skips_recompute_when_snapshot_unchanged(monkeypatch):
    mem = _InMemoryStore(
        initial_catalog={
            "schemaVersion": 1,
            "year": 2026,
            "checkedAt": "2026-11-30",
            "national": dict(store.DEFAULT_NATIONAL),
            "agencies": [
                {
                    **AGENCIES_BY_ID["bgn"].__dict__,
                    "quota": 5,
                    "checkedAt": "2026-11-30",
                    "year": 2026,
                    "status": "published",
                    "docs": [
                        {
                            "label": "Pengumuman BGN",
                            "url": "https://bgn.go.id/pengumuman.pdf",
                            "format": "PDF",
                            "category": "pengumuman",
                        }
                    ],
                    "selection": {"skd": "CAT BKN", "skb": "CAT BKN", "additional": False, "mode": "full_cat"},
                }
            ],
            "formasi": [],
        }
    )
    _install_fake_db(monkeypatch, mem)

    save_calls = 0
    orig_save = db.pg_save_catalog

    def counted_save(cat: dict):
        nonlocal save_calls
        save_calls += 1
        return orig_save(cat)

    monkeypatch.setattr(db, "pg_save_catalog", counted_save)

    spf_payload = {
        "error": False,
        "data": [
            {
                "instansi": "Badan Gizi Nasional",
                "rekrutmen_id": "rek-bgn",
                "jenis_pengadaan": "CPNS",
                "nama_jabatan": "Auditor Ahli Pertama",
                "lokasi_formasi": "Pusat",
                "nama_pendidikan": "S-1 Akuntansi",
                "jenis_formasi": "UMUM",
                "jumlah": 5,
            }
        ],
    }

    async def fake_fetch(url: str, cache_key: str, *, max_age_seconds: int = 120):
        return (deepcopy(spf_payload) if cache_key == "sscasn_spf" else {"error": False, "data": []}), "live", None

    monkeypatch.setattr(sscasn, "_fetch_sscasn_json", fake_fetch)

    out1 = asyncio.run(sscasn.sync_sscasn())
    assert out1["unchanged"] is False
    assert save_calls == 1

    out2 = asyncio.run(sscasn.sync_sscasn())
    assert out2["unchanged"] is True
    assert out2["catalog"] is None
    assert out2["report"]["unchanged"] is True
    assert save_calls == 1

    spf_payload["data"][0]["jumlah"] = 8
    out3 = asyncio.run(sscasn.sync_sscasn())
    assert out3["unchanged"] is False
    assert save_calls == 2
    bgn_rows = [f for f in out3["catalog"]["formasi"] if f["agencyId"] == "bgn"]
    assert bgn_rows[0]["total"] == 8


def test_fetch_agency_skips_pdf_reparse_when_unchanged(monkeypatch):
    mem = _InMemoryStore(
        initial_catalog={
            "schemaVersion": 1,
            "year": 2026,
            "checkedAt": "2026-11-30",
            "national": dict(store.DEFAULT_NATIONAL),
            "agencies": [],
            "formasi": [],
        }
    )
    _install_fake_db(monkeypatch, mem)

    pdf_url = AGENCIES_BY_ID["bpk"].source
    pdf_bytes = b"%PDF-1.4 version-1"
    parse_calls = 0

    class _FakeResp:
        def __init__(self, html: str, body: bytes = b""):
            self._sel = Selector(html, url=AGENCIES_BY_ID["bpk"].url)
            self.body = body

        def css(self, q: str):
            return self._sel.css(q)

    async def fake_fetch_http(url: str, *, timeout: int = 45, headers=None):
        if url == pdf_url:
            return _FakeResp("", body=pdf_bytes)
        return _FakeResp(f'<html><a href="{pdf_url}">Pengumuman</a></html>')

    async def fake_download(url: str, **kwargs):
        assert url == pdf_url
        return pdf_bytes, {"sha256": hashlib.sha256(pdf_bytes).hexdigest()}

    monkeypatch.setattr(agencies, "_download_pdf_bytes_with_meta", fake_download)

    def fake_pages_text(raw: bytes):
        nonlocal parse_calls
        parse_calls += 1
        return ["1. JF Pemeriksa Ahli Pertama 5 - - 5\nSKD CAT BKN. SKB CAT BKN dan tidak menyelenggarakan SKB tambahan."]

    monkeypatch.setattr(agencies, "_fetch_http", fake_fetch_http)
    monkeypatch.setattr(agencies, "extract_pdf_pages_text", fake_pages_text)
    monkeypatch.setattr(agencies, "extract_pdf_tables", lambda raw, **kw: [])

    code1, res1 = asyncio.run(server._execute_agency_fetch("bpk"))
    assert code1 == 200
    assert res1["ok"] is True
    assert parse_calls == 1

    code2, res2 = asyncio.run(server._execute_agency_fetch("bpk"))
    assert code2 == 200
    assert res2["ok"] is True
    assert parse_calls == 1
    assert "dilewati" in res2["message"].lower()

    pdf_bytes = b"%PDF-1.4 version-2-updated"
    code3, res3 = asyncio.run(server._execute_agency_fetch("bpk"))
    assert code3 == 200
    assert res3["ok"] is True
    assert parse_calls == 2


def test_formation_detail_endpoint_uses_single_row_lookup(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://test:test@localhost:5432/test")
    monkeypatch.setattr(db, "init_schema", lambda: None)
    monkeypatch.setattr(db, "close_pool", lambda: None)

    expected = {
        "id": "bgn-sscasn-auditor",
        "agencyId": "bgn",
        "title": "Auditor Ahli Pertama",
        "location": "Pusat",
        "qualifications": [],
        "allocations": [{"type": "Umum", "quota": 2}],
        "total": 2,
        "year": 2026,
        "checkedAt": "2026-11-30",
        "source": "https://sscasn.bkn.go.id/daftar-formasi",
        "section": "Data langsung SSCASN",
        "page": None,
        "origin": "sscasn",
    }

    monkeypatch.setattr(
        server,
        "load_catalog",
        lambda: (_ for _ in ()).throw(AssertionError("Full catalog scan should not run for detail endpoint")),
    )
    monkeypatch.setattr(server, "load_formation", lambda fid: expected if fid == expected["id"] else None)

    with TestClient(server.app) as client:
        ok = client.get(f"/api/formations/{expected['id']}")
        assert ok.status_code == 200
        assert ok.json()["id"] == expected["id"]

        missing = client.get("/api/formations/nonexistent")
        assert missing.status_code == 404


def test_paginated_formations_facets_and_summary_endpoints(monkeypatch):
    mem = _InMemoryStore(
        initial_catalog={
            "schemaVersion": 1,
            "year": 2026,
            "checkedAt": "2026-11-30",
            "national": dict(store.DEFAULT_NATIONAL),
            "agencies": [
                {
                    "id": "bgn",
                    "name": "Badan Gizi Nasional",
                    "short": "BGN",
                    "group": "Lembaga",
                    "url": "https://www.bgn.go.id/",
                    "quota": 10,
                    "status": "published",
                    "source": "https://sscasn.bkn.go.id/daftar-formasi",
                    "checkedAt": "2026-11-30",
                    "docs": [],
                    "selection": {"skd": "CAT BKN", "skb": "CAT BKN", "additional": False, "mode": "full_cat"},
                },
                {
                    "id": "bpk",
                    "name": "Badan Pemeriksa Keuangan",
                    "short": "BPK",
                    "group": "Lembaga",
                    "url": "https://rekrutmen-asn.bpk.go.id/",
                    "quota": 5,
                    "status": "published",
                    "source": "https://rekrutmen-asn.bpk.go.id/",
                    "checkedAt": "2026-11-30",
                    "docs": [],
                    "selection": {"skd": "CAT BKN", "skb": "CAT BKN", "additional": False, "mode": "full_cat"},
                },
            ],
            "formasi": [
                {
                    "id": "f-1",
                    "agencyId": "bgn",
                    "title": "Auditor Ahli Pertama",
                    "location": "Jakarta",
                    "qualifications": [{"degree": "S-1", "majors": ["Akuntansi", "Manajemen"]}],
                    "allocations": [{"type": "Umum", "quota": 6}, {"type": "Lulusan terbaik", "quota": 1}],
                    "total": 7,
                    "year": 2026,
                    "checkedAt": "2026-11-30",
                    "source": "https://sscasn.bkn.go.id/daftar-formasi",
                    "section": "SSCASN",
                    "page": None,
                    "origin": "sscasn",
                    "verification": {"status": "verified", "label": "Terverifikasi Resmi"},
                },
                {
                    "id": "f-2",
                    "agencyId": "bgn",
                    "title": "Analis Kebijakan Ahli Pertama",
                    "location": "Bandung",
                    "qualifications": [{"degree": "S-1", "majors": ["Hukum"]}],
                    "allocations": [{"type": "Umum", "quota": 3}],
                    "total": 3,
                    "year": 2026,
                    "checkedAt": "2026-11-30",
                    "source": "https://sscasn.bkn.go.id/daftar-formasi",
                    "section": "SSCASN",
                    "page": None,
                    "origin": "sscasn",
                    "verification": {"status": "sscasn_only", "label": "Data SSCASN"},
                },
                {
                    "id": "f-3",
                    "agencyId": "bpk",
                    "title": "Pemeriksa Ahli Pertama",
                    "location": "Surabaya",
                    "qualifications": [{"degree": "D-IV", "majors": ["Akuntansi Sektor Publik"]}],
                    "allocations": [{"type": "Penyandang disabilitas", "quota": 2}],
                    "total": 2,
                    "year": 2026,
                    "checkedAt": "2026-11-30",
                    "source": "https://rekrutmen-asn.bpk.go.id/",
                    "section": "Lampiran",
                    "page": 1,
                    "origin": "official",
                    "verification": {"status": "official_only", "label": "Dokumen Resmi Instansi"},
                },
            ],
        }
    )
    _install_fake_db(monkeypatch, mem)

    def summary_stub():
        catalog = store._normalize_catalog(deepcopy(mem.catalog))
        return {**catalog, "formasi": []}

    def page_stub(*, page, limit, jabatan, instansi, agency_ids, lokasi, jenis, jenjang, jurusan, tahapan):
        assert (instansi, lokasi) == ("", "")
        rows = mem.catalog["formasi"]
        if jabatan:
            assert (jabatan, jenis, jenjang, jurusan) == ("auditor pertama", "Lulusan terbaik", "S-1", "Akuntansi")
            rows = rows[:1]
        if agency_ids is not None:
            rows = [row for row in rows if row["agencyId"] in agency_ids]
        if tahapan:
            assert tahapan == "full_cat"
            rows = rows[:1]
        offset = (page - 1) * limit
        return {"rows": rows[offset:offset + limit], "total": len(rows), "pageCount": (len(rows) + limit - 1) // limit}

    def facets_stub(*, instansi, agency_ids):
        if agency_ids == []:
            return {"locations": []}
        if instansi == "bgn":
            return {"locations": ["Bandung", "Jakarta"]}
        return {
            "locations": ["Bandung", "Jakarta", "Surabaya"],
            "degrees": ["D-IV", "S-1"],
            "majorsByDegree": {"S-1": ["Akuntansi", "Hukum", "Manajemen"]},
        }

    monkeypatch.setattr(db, "pg_load_catalog_summary", summary_stub)
    monkeypatch.setattr(db, "pg_query_formasi", page_stub)
    monkeypatch.setattr(db, "pg_load_formasi_facets", facets_stub)

    with TestClient(server.app) as client:
        summary = client.get("/api/catalog?view=summary")
        assert summary.status_code == 200
        sbody = summary.json()
        assert sbody["formasi"] == []
        assert sbody["coverage"]["formationsCount"] == 3
        assert sbody["coverage"]["officialOnlyCount"] == 1
        assert sbody["coverage"]["sscasnCatalogCount"] == 2
        assert sbody["coverage"]["agencyCounts"] == {"bgn": 2, "bpk": 1}

        p1 = client.get("/api/formations?page=1&limit=2")
        assert p1.status_code == 200
        b1 = p1.json()
        assert b1["total"] == 3
        assert b1["pageCount"] == 2
        assert [r["id"] for r in b1["rows"]] == ["f-1", "f-2"]

        p2 = client.get("/api/formations?page=2&limit=2")
        assert [r["id"] for r in p2.json()["rows"]] == ["f-3"]

        filtered = client.get("/api/formations?jabatan=auditor+pertama&jenjang=S-1&jurusan=Akuntansi&jenis=Lulusan+terbaik")
        assert filtered.status_code == 200
        fb = filtered.json()
        assert fb["total"] == 1
        assert fb["rows"][0]["id"] == "f-1"

        scoped = client.get("/api/formations?agencyIds=bgn")
        assert scoped.json()["total"] == 2

        selection_filtered = client.get("/api/formations?tahapan=full_cat&agencyIds=bgn")
        assert selection_filtered.status_code == 200
        assert [row["id"] for row in selection_filtered.json()["rows"]] == ["f-1"]
        assert client.get("/api/formations?tahapan=invalid").status_code == 422

        facets = client.get("/api/formations/facets")
        assert facets.status_code == 200
        fac = facets.json()
        assert fac["degrees"] == ["D-IV", "S-1"]
        assert fac["majorsByDegree"]["S-1"] == ["Akuntansi", "Hukum", "Manajemen"]
        assert "Surabaya" in fac["locations"]

        bgn_facets = client.get("/api/formations/facets?instansi=bgn").json()
        assert bgn_facets["locations"] == ["Bandung", "Jakarta"]

        empty_facets = client.get("/api/formations/facets?agencyIds=").json()
        assert empty_facets["locations"] == []
        server._FACETS_CACHE.clear()
        assert client.get("/api/formations/facets?agencyIds=").json()["locations"] == []
        assert client.get("/api/formations/facets").json()["locations"] == fac["locations"]


def test_empty_sscasn_response_preserves_previous_cache(monkeypatch):
    mem = _InMemoryStore()
    _install_fake_db(monkeypatch, mem)
    saved = {"error": False, "data": [{"instansi": "Badan Gizi Nasional", "nama_jabatan": "Auditor", "jenis_pengadaan": "CPNS"}]}
    mem.cache["sscasn_spf"] = (saved, {}, time.time() - 600)
    monkeypatch.setattr(sscasn, "_http_get_sscasn", AsyncMock(return_value=(200, b'{"error":false,"data":[]}')))

    payload, state, warning = asyncio.run(sscasn._fetch_sscasn_json(sscasn.SSCASN_SPF_URL, "sscasn_spf"))
    assert payload == saved
    assert state == "cached_fallback"
    assert warning
    assert mem.cache["sscasn_spf"][0] == saved

    empty_key = "sscasn_spf"
    mem.cache.clear()
    sscasn._MEM_CACHE.clear()
    with pytest.raises(SourceFetchError):
        asyncio.run(sscasn._fetch_sscasn_json(sscasn.SSCASN_SPF_URL, empty_key))
    assert empty_key not in mem.cache


def test_sscasn_formation_ids_preserve_education_and_legacy_links():
    row = {"nama_jabatan": "Auditor", "lokasi_formasi": "Jakarta", "jumlah": 2}
    hukum = {**row, "nama_pendidikan": "S-1 Hukum"}
    akuntansi = {**row, "nama_pendidikan": "S-1 Akuntansi", "jumlah": 1}
    args = ("bgn", [hukum, akuntansi], "2026-11-30", "https://example.org")

    def ids(rows):
        return {item["qualifications"][0]["majors"][0]: item["id"] for item in rows}

    first = sscasn._aggregate_sscasn_formations(*args)
    hukum["jumlah"] = 1
    akuntansi["jumlah"] = 2
    assert ids(sscasn._aggregate_sscasn_formations(*args)) == ids(first)

    first[0]["id"] = "old-bookmark"
    expected = ids(first)
    assert ids(sscasn._aggregate_sscasn_formations(*args, previous_rows=first)) == expected


def test_agency_matching_rejects_blank_and_ambiguous_names():
    assert sscasn.resolve_sscasn_agency("") is None
    assert sscasn.resolve_sscasn_agency("Kementerian") is None
    assert sscasn.resolve_sscasn_agency(" BKKBN ").id == "kemendukbangga"


def test_unavailable_pdf_is_not_a_successful_empty_formation_table(monkeypatch):
    monkeypatch.setattr(agencies, "_fetch_pdf_conditional", AsyncMock(return_value=(None, {}, False)))
    docs = [{"label": "Lampiran Formasi CPNS 2026", "url": "https://example.org/formasi.pdf", "format": "PDF", "category": "formasi"}]
    with pytest.raises(SourceFetchError, match="Lampiran formasi"):
        asyncio.run(agencies._enrich_from_pdfs(AGENCIES_BY_ID["bgn"], docs, "2026-11-30"))


def test_cli_fetch_preserves_existing_sscasn_rows(monkeypatch):
    initial = store.empty_catalog()
    agency = {**AGENCIES_BY_ID["bgn"].__dict__, "quota": 10, "sscasnVisible": True, "status": "published"}
    row = {"id": "stable-sscasn-id", "agencyId": "bgn", "title": "Auditor", "total": 10, "origin": "sscasn"}
    initial["agencies"] = [agency]
    initial["formasi"] = [row]
    mem = _InMemoryStore(initial)
    _install_fake_db(monkeypatch, mem)
    fetched = {**agency, "quota": 1, "sscasnVisible": None}
    fake_fetch = AsyncMock(return_value={"agency": fetched, "formations": [], "status": "published", "message": "OK"})
    monkeypatch.setattr(cli, "fetch_agency", fake_fetch)

    asyncio.run(cli._run_cli(Namespace(cmd="fetch", agency_id="bgn")))

    assert mem.catalog["agencies"][0]["quota"] == 10
    assert mem.catalog["agencies"][0]["sscasnVisible"] is True
    assert mem.catalog["formasi"][0]["id"] == row["id"]


def test_public_refresh_cooldown_and_sync_completion(monkeypatch):
    _install_fake_db(monkeypatch, _InMemoryStore())
    report = {"unchanged": True}
    sync = AsyncMock(return_value={"report": report, "unchanged": True})
    monkeypatch.setattr(server, "sync_sscasn", sync)
    queue = asyncio.Queue()
    server._sse_subscribers.add(queue)
    try:
        with TestClient(server.app) as client:
            assert client.post("/api/sscasn/sync").status_code == 200
            limited = client.post("/api/sscasn/sync")
            assert limited.status_code == 429
            assert int(limited.headers["Retry-After"]) > 0
            assert queue.get_nowait() == {"_event": "sscasn-finished", "report": report}
            sync.assert_awaited_once()
    finally:
        server._sse_subscribers.discard(queue)


def test_detect_selection_ignores_bkn_schedule_and_non_skb_clauses():
    bps_like = detect_selection_from_pages([
        "Tabel 4. Jadwal Pelaksanaan Seleksi\n18 Pelaksanaan SKB CPNS 30 Maret s.d. 06 April 2027\n19 Pelaksanaan SKB CPNS Non CAT 03 s.d. 12 April 2027",
        "Tahapan Seleksi CPNS:\nb. Seleksi Kompetensi Dasar (SKD) menggunakan Computer Assisted Test (CAT) BKN bobot 40%.\nc. Seleksi Kompetensi Bidang (SKB) dengan Computer Assisted Test (CAT) BKN bobot 60%.",
    ])
    assert bps_like["mode"] == "full_cat"
    assert bps_like["skd"] == "CAT BKN"
    assert bps_like["skb"] == "CAT BKN"
    assert bps_like["additional"] is False

    kemenkop_like = detect_selection_from_pages([
        "G. Tahapan Seleksi\n2) SKD dilaksanakan menggunakan Computer Assisted Test (CAT).\n3) Seleksi Kompetensi Bidang menggunakan Computer Assisted Test (CAT).",
        "I. Penetapan Kelulusan\n4. Dalam hal pelamar merupakan peserta pada seleksi pengadaan Sumber Daya Manusia Koperasi Desa/Kelurahan Merah Putih (KDKMP) dan Kampung Nelayan Merah Putih (KNMP) yang memiliki nilai hasil Tes Potensi Kognitif (TPK) >= 120 diberikan penambahan nilai sebesar 10% dari nilai maksimal SKB;",
        "LAMPIRAN I\nNO JABATAN KUALIFIKASI PENDIDIKAN UNIT PENEMPATAN\n1 Analis S-1 Hukum Asisten Deputi Penilaian Kesehatan",
    ])
    assert kemenkop_like["mode"] == "full_cat"
    assert kemenkop_like["additional"] is False

    polri_like = detect_selection_from_pages([
        "3) Seleksi Kompetensi Dasar (SKD) menggunakan Computer Assisted Test (CAT) BKN.",
        "4) Seleksi Kompetensi Bidang (SKB) terdiri dari:\na) SKB seleksi menggunakan CAT BKN;\nb) SKB Tambahan meliputi:\n(1) Pemeriksaan Kesehatan (Rikkes)",
        "(2) Penelusuran Mental Kepribadian (PMK);\n(3) Tes Psikologi.\n5) Pembobotan: SKD 40%, SKB 60%.",
    ])
    assert polri_like["mode"] == "cat_non_cat"
    assert polri_like["skd"] == "CAT BKN"
    assert polri_like["skb"] == "CAT dan non-CAT"
    assert polri_like["additional"] is True
    assert polri_like["page"] == 2
    assert "tes kesehatan" in polri_like["note"]
    assert "PMK" in polri_like["note"]
    assert "psikologi/psikotes" in polri_like["note"]


def test_extract_pdf_pages_text_uses_ocr_on_scanned_pages(monkeypatch):
    import io
    import pymupdf
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (60, 40), color=(255, 255, 255)).save(buf, format="PNG")
    doc = pymupdf.open()
    page = doc.new_page(width=200, height=200)
    page.insert_image(pymupdf.Rect(10, 10, 190, 190), stream=buf.getvalue())
    pdf_bytes = doc.tobytes()
    doc.close()

    class _FakeOcrResult:
        txts = [
            "Seleksi Kompetensi Dasar (SKD) menggunakan CAT BKN.",
            "Seleksi Kompetensi Bidang (SKB) terdiri dari CAT BKN dan SKB Tambahan (Tes Psikologi serta Pemeriksaan Kesehatan).",
        ]

    monkeypatch.setattr(parsers, "_get_ocr_engine", lambda: (lambda img: _FakeOcrResult()))
    pages = extract_pdf_pages_text(pdf_bytes)
    assert len(pages) == 1
    sel = detect_selection_from_pages(pages)
    assert sel["mode"] == "cat_non_cat"
    assert sel["additional"] is True
    assert sel["skd"] == "CAT BKN"


def test_fetch_agency_invalidates_stale_parser_version_cache(monkeypatch):
    mem = _InMemoryStore(
        initial_catalog={
            "schemaVersion": 1,
            "year": 2026,
            "checkedAt": "2026-11-30",
            "national": dict(store.DEFAULT_NATIONAL),
            "agencies": [],
            "formasi": [],
        }
    )
    _install_fake_db(monkeypatch, mem)

    pdf_url = AGENCIES_BY_ID["bpk"].source
    pdf_bytes = b"%PDF-1.4 stable-pdf"
    sha = hashlib.sha256(pdf_bytes).hexdigest()
    mem.cache["agency_source:bpk"] = (
        {
            "strategy": "bpk",
            "parser_version": 1,
            "checkedAt": "2026-11-30",
            "resources": {pdf_url: {"sha256": sha}},
            "agency": {
                **AGENCIES_BY_ID["bpk"].__dict__,
                "status": "published",
                "quota": None,
                "checkedAt": "2026-11-30",
                "year": 2026,
                "docs": [],
                "selection": {"skd": "CAT BKN", "skb": None, "additional": None, "mode": "pending"},
            },
            "has_formations": False,
        },
        {},
        time.time(),
    )

    class _FakeResp:
        def __init__(self, html: str, body: bytes = b""):
            self._sel = Selector(html, url=AGENCIES_BY_ID["bpk"].url)
            self.body = body

        def css(self, q: str):
            return self._sel.css(q)

    async def fake_fetch_http(url: str, *, timeout: int = 45, headers=None):
        if url == pdf_url:
            return _FakeResp("", body=pdf_bytes)
        return _FakeResp(f'<html><a href="{pdf_url}">Pengumuman</a></html>')

    monkeypatch.setattr(agencies, "_fetch_http", fake_fetch_http)
    monkeypatch.setattr(
        agencies,
        "_download_pdf_bytes_with_meta",
        AsyncMock(return_value=(pdf_bytes, {"sha256": sha})),
    )
    monkeypatch.setattr(
        agencies,
        "extract_pdf_pages_text",
        lambda raw: ["SKD CAT BKN. SKB CAT BKN dan tidak menyelenggarakan SKB tambahan."],
    )
    monkeypatch.setattr(agencies, "extract_pdf_tables", lambda raw, **kw: [])

    code, res = asyncio.run(server._execute_agency_fetch("bpk"))
    assert code == 200
    assert res["ok"] is True
    assert res["agency"]["selection"]["mode"] == "full_cat"
    assert res["agency"]["selection"]["additional"] is False
    assert mem.cache["agency_source:bpk"][0]["parser_version"] == agencies._PARSER_VERSION


def test_http_get_sscasn_streams_with_brotli_and_long_fallback_timeout(monkeypatch):
    assert "br" in sscasn.SSCASN_HEADERS["Accept-Encoding"]

    class _FakeStreamResp:
        status_code = 403
        headers = {}
        num_bytes_downloaded = 0

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class _FakeClient:
        def stream(self, method: str, url: str):
            return _FakeStreamResp()

    captured: dict = {}

    async def fake_async_get(url: str, **kwargs):
        captured.update(kwargs)
        return type("Resp", (), {"status": 200, "body": b'{"error":false,"data":[]}'})()

    monkeypatch.setattr(sscasn.AsyncFetcher, "get", fake_async_get)
    status, body = asyncio.run(sscasn._http_get_sscasn(sscasn.SSCASN_SPF_URL, client=_FakeClient()))
    assert status == 200
    assert body == b'{"error":false,"data":[]}'
    assert captured["timeout"] >= 150
    assert "br" in captured["headers"]["Accept-Encoding"]


def test_sync_sscasn_skips_recently_probed_missing_agency_and_dedupes_warnings(monkeypatch):
    today = parsers.now_wib_date()
    mem = _InMemoryStore(
        initial_catalog={
            "schemaVersion": 1,
            "year": 2026,
            "checkedAt": today,
            "national": dict(store.DEFAULT_NATIONAL),
            "agencies": [
                {
                    **AGENCIES_BY_ID["polri"].__dict__,
                    "quota": 10,
                    "checkedAt": today,
                    "year": 2026,
                    "status": "pending",
                    "docs": [],
                    "selection": {"skd": "CAT BKN", "skb": None, "additional": None, "mode": "pending"},
                    "sscasnVisible": True,
                }
            ],
            "formasi": [],
        }
    )
    _install_fake_db(monkeypatch, mem)

    spf_payload = {
        "error": False,
        "data": [
            {
                "instansi": "Kepolisian Negara",
                "rekrutmen_id": "rek-polri",
                "jenis_pengadaan": "CPNS",
                "nama_jabatan": "Analis SDM",
                "lokasi_formasi": "Mabes Polri",
                "nama_pendidikan": "S-1 Hukum",
                "jenis_formasi": "UMUM",
                "jumlah": 2,
            }
        ],
    }

    async def fake_fetch_sscasn(url: str, cache_key: str, *, max_age_seconds: int = 120):
        return (spf_payload if cache_key == "sscasn_spf" else {"error": False, "data": []}), "live", None

    fetch_mock = AsyncMock(side_effect=SourceFetchError("Portal sibuk"))
    monkeypatch.setattr(sscasn, "_fetch_sscasn_json", fake_fetch_sscasn)
    monkeypatch.setattr(sscasn, "fetch_agency", fetch_mock)

    first = asyncio.run(sscasn.sync_sscasn())
    assert fetch_mock.await_count == 1
    assert "polri" in first["report"]["usedSavedDetails"] or any("polri" in w for w in first["report"]["warnings"])

    second = asyncio.run(sscasn.sync_sscasn())
    assert fetch_mock.await_count == 1
    assert second["unchanged"] is True

    merged = sscasn._merge_warnings(
        ["Gagal menghubungi SSCASN (timeout baru). Memakai salinan sinkronisasi terakhir."],
        ["Gagal menghubungi SSCASN (timeout lama). Memakai salinan sinkronisasi terakhir.", "Peringatan lain"],
    )
    assert merged == [
        "Gagal menghubungi SSCASN (timeout baru). Memakai salinan sinkronisasi terakhir.",
        "Peringatan lain",
    ]


def test_http_get_sscasn_only_uses_asyncfetcher_on_403_not_timeout(monkeypatch):
    import httpx

    async_get_mock = AsyncMock()
    monkeypatch.setattr(sscasn.AsyncFetcher, "get", async_get_mock)

    class _ResetStreamResp:
        status_code = 200
        headers = {"content-length": "1220099"}
        num_bytes_downloaded = 450000

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def aiter_bytes(self, chunk_size: int = 65536):
            yield b'{"error":false,'
            raise httpx.ReadError("Connection reset")

    class _ResetClient:
        def stream(self, method: str, url: str):
            return _ResetStreamResp()

    with pytest.raises(SourceFetchError, match="overload|memutus koneksi"):
        asyncio.run(sscasn._http_get_sscasn(sscasn.SSCASN_SPF_URL, client=_ResetClient()))

    async_get_mock.assert_not_awaited()


def test_sscasn_probe_endpoint_and_rich_progress(monkeypatch):
    mem = _InMemoryStore(initial_catalog=None)
    _install_fake_db(monkeypatch, mem)
    mem.cache["sscasn_spf"] = ({"error": False, "data": [{"instansi": "BGN", "nama_jabatan": "Auditor", "jenis_pengadaan": "CPNS"}]}, {}, time.time())

    with TestClient(server.app) as client:
        res = client.get("/api/sscasn/probe")
        assert res.status_code == 200
        body = res.json()
        assert body["ok"] is True
        assert body["status"] == "cached_fresh"
        assert body["cachedFresh"] is True

        server._public_refresh_after["sscasn"] = time.monotonic() + 30
        try:
            limited = client.get("/api/sscasn/probe").json()
            assert limited["ok"] is False
            assert limited["status"] == "cooldown"
            assert limited["retryAfterSeconds"] > 0
        finally:
            server._public_refresh_after.pop("sscasn", None)

    server._publish_sscasn_progress(
        "fetching_sscasn",
        "Mengunduh data SSCASN...",
        step=1,
        totalSteps=4,
        percent=42,
        bytesDownloaded=512000,
        totalBytes=1220099,
        speedBps=14336,
        isSlow=True,
    )
    assert server._sscasn_progress["step"] == 1
    assert server._sscasn_progress["percent"] == 42
    assert server._sscasn_progress["speedBps"] == 14336
    assert server._sscasn_progress["isSlow"] is True
    server._sscasn_progress = None


def test_resolve_sscasn_spf_url_and_probe_uses_event_endpoint(monkeypatch):
    import json
    import httpx

    mem = _InMemoryStore(initial_catalog=None)
    _install_fake_db(monkeypatch, mem)

    event_payload = {
        "status": 200,
        "error": False,
        "message": "success",
        "data": [
            {"event_id": "evt-pppk", "nama_event": "Seleksi CASN Sekolah Rakyat 2026"},
            {"event_id": "evt-nasional-999", "nama_event": "Seleksi CASN Nasional 2026"},
        ],
    }

    async def fake_fetch_sscasn(url: str, cache_key: str, *, max_age_seconds: int = 120):
        assert url == sscasn.SSCASN_EVENT_URL
        assert cache_key == "sscasn_event"
        return event_payload, "live", None

    monkeypatch.setattr(sscasn, "_fetch_sscasn_json", fake_fetch_sscasn)
    resolved = asyncio.run(sscasn.resolve_sscasn_spf_url())
    assert resolved == f"{sscasn.SSCASN_SPF_BASE_URL}/evt-nasional-999"

    # When event fetch fails and cached sscasn_spf exists, fall back to default SPF URL
    async def failing_event_fetch(url: str, cache_key: str, *, max_age_seconds: int = 120):
        raise SourceFetchError("Event endpoint down")

    monkeypatch.setattr(sscasn, "_fetch_sscasn_json", failing_event_fetch)
    with pytest.raises(SourceFetchError):
        asyncio.run(sscasn.resolve_sscasn_spf_url())

    mem.cache["sscasn_spf"] = ({"error": False, "data": [{"instansi": "BGN", "nama_jabatan": "Auditor", "jenis_pengadaan": "CPNS"}]}, {}, time.time() - 600)
    assert asyncio.run(sscasn.resolve_sscasn_spf_url()) == sscasn.SSCASN_SPF_URL

    # Non-empty event list without CPNS Nasional raises SourceFetchError
    async def only_pppk_event(url: str, cache_key: str, *, max_age_seconds: int = 120):
        return {"error": False, "data": [{"event_id": "evt-pppk", "nama_event": "Seleksi CASN Sekolah Rakyat 2026"}]}, "live", None

    monkeypatch.setattr(sscasn, "_fetch_sscasn_json", only_pppk_event)
    with pytest.raises(SourceFetchError, match="CPNS Nasional"):
        asyncio.run(sscasn.resolve_sscasn_spf_url())

    # probe_sscasn_connection resolves /portal/api/event before streaming /portal/api/spf/{event_id}
    sscasn._MEM_CACHE.clear()
    mem.cache.clear()
    seen_urls: list[str] = []
    spf_body = json.dumps({
        "error": False,
        "data": [{"instansi": "Badan Gizi Nasional", "nama_jabatan": "Auditor", "jenis_pengadaan": "CPNS"}],
    }).encode("utf-8")

    class _ProbeStreamResp:
        status_code = 200
        headers = {"content-length": str(len(spf_body))}
        num_bytes_downloaded = len(spf_body)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def aiter_bytes(self, chunk_size: int = 65536):
            yield spf_body

    class _ProbeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url: str):
            seen_urls.append(url)
            return type("EvResp", (), {"status_code": 200, "content": json.dumps(event_payload).encode("utf-8")})()

        def stream(self, method: str, url: str):
            seen_urls.append(url)
            return _ProbeStreamResp()

    monkeypatch.setattr(httpx, "AsyncClient", _ProbeClient)
    probe_out = asyncio.run(sscasn.probe_sscasn_connection())
    assert probe_out["ok"] is True
    assert probe_out["cachedFresh"] is True
    assert seen_urls == [sscasn.SSCASN_EVENT_URL, f"{sscasn.SSCASN_SPF_BASE_URL}/evt-nasional-999"]
    assert "sscasn_event" in sscasn._MEM_CACHE
    assert "sscasn_spf" in sscasn._MEM_CACHE


def test_sync_sscasn_fetches_resolved_event_spf_url(monkeypatch):
    today = parsers.now_wib_date()
    mem = _InMemoryStore(
        initial_catalog={
            "schemaVersion": 1,
            "year": 2026,
            "checkedAt": today,
            "national": dict(store.DEFAULT_NATIONAL),
            "agencies": [
                {
                    **AGENCIES_BY_ID["bgn"].__dict__,
                    "quota": 5,
                    "checkedAt": today,
                    "year": 2026,
                    "status": "published",
                    "docs": [{"label": "Pengumuman", "url": "https://www.bgn.go.id/pengumuman.pdf", "format": "PDF", "category": "pengumuman"}],
                    "selection": {"skd": "CAT BKN", "skb": "CAT BKN", "additional": None, "mode": "full_cat"},
                    "sscasnVisible": True,
                }
            ],
            "formasi": [],
        }
    )
    _install_fake_db(monkeypatch, mem)

    requested: list[tuple[str, str]] = []

    async def fake_fetch_sscasn(url: str, cache_key: str, *, max_age_seconds: int = 120):
        requested.append((cache_key, url))
        if cache_key == "sscasn_event":
            return {
                "error": False,
                "data": [{"event_id": "evt-live-2026", "nama_event": "Seleksi CASN Nasional 2026"}],
            }, "live", None
        if cache_key == "sscasn_spf":
            return {
                "error": False,
                "data": [
                    {
                        "instansi": "Badan Gizi Nasional",
                        "rekrutmen_id": "rek-bgn",
                        "jenis_pengadaan": "CPNS",
                        "nama_event": "Seleksi CASN Nasional 2026",
                        "nama_jabatan": "Auditor",
                        "lokasi_formasi": "Jakarta",
                        "nama_pendidikan": "S-1 Akuntansi",
                        "jenis_formasi": "UMUM",
                        "jumlah": 3,
                    }
                ],
            }, "live", None
        return {"error": False, "data": []}, "live", None

    monkeypatch.setattr(sscasn, "_fetch_sscasn_json", fake_fetch_sscasn)
    out = asyncio.run(sscasn.sync_sscasn())
    assert out["report"]["totalSscasnRows"] == 1
    assert ("sscasn_event", sscasn.SSCASN_EVENT_URL) in requested
    assert ("sscasn_spf", f"{sscasn.SSCASN_SPF_BASE_URL}/evt-live-2026") in requested
    assert ("sscasn_tahapan", sscasn.SSCASN_TAHAPAN_URL) in requested


def test_parse_dynamic_table_sparse_cells_and_kulifikasi_typo():
    pages = ["No Nama Jabatan Kulifikasi Pendidikan Disabilitas Umum Jumlah Formasi"]
    tables = [
        (
            1,
            [
                ["NO", "JABATAN", "KULIFIKASI PENDIDIKAN", "DISABILITAS", "UMUM", "JUMLAH", "UNIT KERJA"],
                ["1", "Guru Ahli Pertama", "", "", "5", "5", "Ditjen GTK"],
            ],
        )
    ]
    entries = parse_dynamic_formation_tables(tables, pages)
    assert len(entries) == 1
    assert entries[0]["title"] == "Guru Ahli Pertama"
    assert entries[0]["dis"] == 0
    assert entries[0]["umum"] == 5
    assert entries[0]["total"] == 5
    assert entries[0]["location"] == "Ditjen GTK"


def test_kemendikdasmen_aia_ssl_fallback_and_extractor(monkeypatch):
    mem = _InMemoryStore()
    _install_fake_db(monkeypatch, mem)

    class _FakeResp:
        def __init__(self, html: str, status: int = 200, headers=None, body: bytes | None = None):
            self.status = status
            self.headers = headers or {}
            self.body = body if body is not None else html.encode("utf-8")
            self._sel = Selector(html)

        def css(self, query: str):
            return self._sel.css(query)

    fetch_calls: list[dict] = []

    async def fake_async_get(url: str, **kwargs):
        fetch_calls.append({"url": url, **kwargs})
        if "verify" not in kwargs:
            raise RuntimeError("curl: (60) SSL certificate problem: unable to get local issuer certificate")
        return _FakeResp(
            '<html><a href="/download/pdf/casn2026/Pengumuman%20Pengadaan%20CPNS%20TA%202026_lamp2.pdf">Pengumuman CPNS 2026</a></html>'
        )

    monkeypatch.setattr(agencies.AsyncFetcher, "get", fake_async_get)
    monkeypatch.setattr(agencies, "_resolve_aia_ca_bundle", lambda url: "C:/tmp/fake_aia_bundle.pem")
    monkeypatch.setattr(
        agencies,
        "_fetch_pdf_conditional",
        AsyncMock(return_value=(b"%PDF-1.4 kemendikdasmen", {"sha256": "abc123"}, False)),
    )
    monkeypatch.setattr(
        agencies,
        "extract_pdf_pages_text",
        lambda b: [
            "PENGUMUMAN NOMOR 26289/B/MDM.A/KP.01.01/2026. IPK minimal 3,25. Jenjang S-1/D-IV.",
            "SKD menggunakan CAT BKN. SKB terdiri dari CAT BKN dan praktik kerja.",
        ],
    )
    monkeypatch.setattr(
        agencies,
        "parse_kemendikdasmen_pdf_tables",
        lambda b: [
            {
                "title": "Guru Ahli Pertama - Guru Kelas",
                "location": "Direktorat SD",
                "edu": "S-1/D-IV",
                "umum": 9,
                "cum": 0,
                "dis": 1,
                "papua": 0,
                "kalimantan": 0,
                "total": 10,
                "page": 16,
            }
        ],
    )

    out = asyncio.run(agencies.fetch_agency("kemendikdasmen"))
    assert len(fetch_calls) == 2
    assert fetch_calls[1]["verify"] == "C:/tmp/fake_aia_bundle.pem"
    assert out["status"] == "published"
    assert out["agency"]["quota"] == 10
    assert out["agency"]["selection"]["mode"] == "cat_non_cat"
    assert len(out["formations"]) == 1
    assert out["formations"][0]["total"] == 10


def test_bin_extractor_timeout_fallback_ocr_cleanup_and_selection(monkeypatch):
    mem = _InMemoryStore()
    _install_fake_db(monkeypatch, mem)

    async def timeout_fetch_http(url: str, **kwargs):
        raise SourceFetchError(f"ReadTimeout mengakses {url}")

    monkeypatch.setattr(agencies, "_fetch_http", timeout_fetch_http)

    peng_url = AGENCIES_BY_ID["bin"].source
    form_url = agencies._BIN_FORMASI_URL

    async def fake_cond(url: str, **kwargs):
        if url == peng_url:
            return b"%PDF-1.4 bin-pengumuman", {"sha256": "p1"}, False
        if url == form_url:
            return b"%PDF-1.4 bin-formasi", {"sha256": "f1"}, False
        raise AssertionError(f"Unexpected PDF URL {url}")

    monkeypatch.setattr(agencies, "_fetch_pdf_conditional", fake_cond)
    monkeypatch.setattr(
        agencies,
        "extract_pdf_pages_text",
        lambda b: [
            "PENG-01/PANSEL CPNS/XI/2026. IPK minimal 3,30. Jenjang S-2/SLTA/SMK.",
            "SKD menggunakan CAT BKN. SKB Non-CAT meliputi Tes Psikologi, Tes Kesehatan, Tes Kesegaran Jasmani, dan Litpers.",
        ],
    )
    monkeypatch.setattr(
        agencies,
        "parse_bin_pdf_tables",
        lambda b: [
            {
                "title": parsers._clean_bin_ocr_text("AS I STEN AGEN INTELIJEN"),
                "location": "Deputi Bidang Intelijen",
                "edu": parsers._clean_bin_ocr_text("D-111 MANAJEMEN"),
                "umum": 4,
                "cum": 0,
                "dis": 0,
                "papua": 0,
                "kalimantan": 0,
                "total": 4,
                "page": 2,
                "note": "Persyaratan khusus/keterangan: Tinggi badan minimal 165 cm",
            }
        ],
    )

    out = asyncio.run(agencies.fetch_agency("bin"))
    assert out["status"] == "published"
    assert out["agency"]["quota"] == 4
    assert out["agency"]["selection"]["mode"] == "cat_non_cat"
    assert "kesamaptaan" in (out["agency"]["selection"].get("note") or "")
    assert len(out["agency"]["docs"]) >= 2
    assert out["formations"][0]["title"] == "ASISTEN AGEN INTELIJEN"
    assert out["formations"][0]["qualifications"][0]["degree"] == "D-III"
    assert "Tinggi badan" in (out["formations"][0].get("placementNote") or "")


def test_antibot_challenge_detection_and_registry_url_sync(monkeypatch):
    class _BlockedResp:
        status = 403
        headers = {"x-ps-challenge": "1"}
        body = b"<!doctype html><title>Proxy Suite Kemenimipas</title><script>fetch('/__rc/verify')</script>"

        def css(self, query: str):
            return []

    monkeypatch.setattr(agencies.AsyncFetcher, "get", AsyncMock(return_value=_BlockedResp()))
    monkeypatch.setattr(agencies, "_get_cached_tahapan_urls", lambda aid: [])

    mem = _InMemoryStore(
        initial_catalog={
            "schemaVersion": 1,
            "year": 2026,
            "checkedAt": parsers.now_wib_date(),
            "national": dict(store.DEFAULT_NATIONAL),
            "agencies": [
                {
                    **AGENCIES_BY_ID["kemenimipas"].__dict__,
                    "url": "https://kemenimipas.go.id/",
                    "quota": 10629,
                    "checkedAt": parsers.now_wib_date(),
                    "year": 2026,
                    "status": "published",
                    "docs": [{"label": "Pengumuman", "url": "https://seleksicasn.kemenimipas.go.id/p.pdf", "format": "PDF", "category": "pengumuman"}],
                    "selection": {"skd": "CAT BKN", "skb": "CAT BKN", "additional": None, "mode": "full_cat"},
                    "sscasnVisible": True,
                }
            ],
            "formasi": [],
        }
    )
    _install_fake_db(monkeypatch, mem)

    with pytest.raises(SourceFetchError, match="anti-bot"):
        asyncio.run(agencies.fetch_agency("kemenimipas"))

    async def fake_fetch_sscasn(url: str, cache_key: str, *, max_age_seconds: int = 120):
        if cache_key == "sscasn_spf":
            return {
                "error": False,
                "data": [
                    {
                        "instansi": "Kementerian Imigrasi dan Pemasyarakatan",
                        "rekrutmen_id": "rek-imipas",
                        "jenis_pengadaan": "CPNS",
                        "nama_jabatan": "Penjaga Tahanan",
                        "lokasi_formasi": "Kanwil",
                        "nama_pendidikan": "SLTA Sederajat",
                        "jenis_formasi": "UMUM",
                        "jumlah": 100,
                    }
                ],
            }, "live", None
        return {"error": False, "data": []}, "live", None

    monkeypatch.setattr(sscasn, "_fetch_sscasn_json", fake_fetch_sscasn)
    sync_out = asyncio.run(sscasn.sync_sscasn())
    synced_imipas = next(a for a in sync_out["catalog"]["agencies"] if a["id"] == "kemenimipas")
    assert synced_imipas["url"] == "https://seleksicasn.kemenimipas.go.id/"


def test_split_education_tokens_merges_wrapped_bullet_lines():
    raw = "• S-1 Administrasi Publik\n• S-1 Administrasi\nNegara\n• S-1 Kebijakan Publik"
    quals = parse_qualifications(raw)
    assert [q["degree"] for q in quals] == ["S-1"]
    assert quals[0]["majors"] == ["Administrasi Publik", "Administrasi Negara", "Kebijakan Publik"]


def test_kemenimipas_pdf_extractor_title_matching_and_cli_ingest(monkeypatch, tmp_path):
    pdf_path = tmp_path / "kemenimipas-2026.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 mock-kemenimipas")

    mem = _InMemoryStore(
        initial_catalog={
            "schemaVersion": 1,
            "year": 2026,
            "checkedAt": parsers.now_wib_date(),
            "national": dict(store.DEFAULT_NATIONAL),
            "agencies": [
                {
                    **AGENCIES_BY_ID["kemenimipas"].__dict__,
                    "quota": 54,
                    "checkedAt": parsers.now_wib_date(),
                    "year": 2026,
                    "status": "published",
                    "docs": [],
                    "selection": {"skd": "CAT BKN", "skb": None, "additional": None, "mode": "pending"},
                    "sscasnVisible": True,
                }
            ],
            "formasi": [
                {
                    "id": "imipas-ssc-1",
                    "agencyId": "kemenimipas",
                    "title": "Administrator Kesehatan Ahli Pertama",
                    "location": "UPT Lapas",
                    "qualifications": [{"degree": "S-1", "majors": ["Kedokteran"]}],
                    "allocations": [{"type": "Umum", "quota": 12}],
                    "total": 12,
                    "year": 2026,
                    "checkedAt": parsers.now_wib_date(),
                    "source": "https://sscasn.bkn.go.id/daftar-formasi",
                    "section": "Data langsung SSCASN",
                    "page": None,
                    "origin": "sscasn",
                },
                {
                    "id": "imipas-ssc-2",
                    "agencyId": "kemenimipas",
                    "title": "Asisten Apoteker Terampil",
                    "location": "UPT Rutan",
                    "qualifications": [{"degree": "D-III", "majors": ["Farmasi"]}],
                    "allocations": [{"type": "Umum", "quota": 42}],
                    "total": 42,
                    "year": 2026,
                    "checkedAt": parsers.now_wib_date(),
                    "source": "https://sscasn.bkn.go.id/daftar-formasi",
                    "section": "Data langsung SSCASN",
                    "page": None,
                    "origin": "sscasn",
                },
            ],
        }
    )
    _install_fake_db(monkeypatch, mem)

    monkeypatch.setattr(
        agencies,
        "extract_pdf_pages_text",
        lambda b: [
            "PENGUMUMAN NOMOR SDM/SA.02.01/19/2026. IPK paling sedikit 2,75. Akreditasi A. Usia 18 sampai 35 tahun. S-1/D-IV/D-III.",
            "SKD menggunakan CAT BKN. SKB terdiri dari SKB CAT dan SKB Tambahan Tes Kesehatan, Wawancara, Praktik Kerja, Tes Kesamaptaan.",
            "LAMPIRAN NO JABATAN KUALIFIKASI PENDIDIKAN ALOKASI KEBUTUHAN UNIT PENEMPATAN",
        ],
    )
    monkeypatch.setattr(
        agencies,
        "extract_pdf_tables_for_pages",
        lambda b, pages: [
            (
                3,
                [
                    ["NO", "JABATAN", "KUALIFIKASI PENDIDIKAN", "UMUM", "PUTRA/PUTRI LULUSAN TERBAIK", "PUTRA/PUTRI PAPUA", "PENYANDANG DISABILITAS", "JUMLAH KEBUTUHAN", "UNIT PENEMPATAN"],
                    ["1", "Ahli Pertama - Administrator Kesehatan", "• S-1 Kedokteran", "12", "-", "-", "-", "12", "UPT"],
                    ["2", "Terampil - Apoteker", "• D-III Farmasi", "42", "-", "-", "-", "42", "UPT"],
                ],
            )
        ],
    )
    monkeypatch.setattr(store, "save_all_official_formations", lambda m: mem.cache.setdefault("_off", (m, {}, 0.0)))
    monkeypatch.setattr(sscasn, "save_all_official_formations", lambda m: mem.cache.setdefault("_off", (m, {}, 0.0)))

    args = Namespace(
        cmd="ingest-pdf",
        agency_id="kemenimipas",
        pdf_path=str(pdf_path),
        source_url="https://seleksicasn.kemenimipas.go.id/lampiran/3/lihat",
    )
    asyncio.run(cli._run_cli(args))

    updated_agency = next(a for a in mem.catalog["agencies"] if a["id"] == "kemenimipas")
    assert updated_agency["status"] == "published"
    assert updated_agency["source"] == "https://seleksicasn.kemenimipas.go.id/lampiran/3/lihat"
    assert updated_agency["selection"]["mode"] == "cat_non_cat"
    assert any(d["category"] == "pengumuman" for d in updated_agency["docs"])
    assert any(d["category"] == "formasi" and d.get("page") == 3 for d in updated_agency["docs"])
    imipas_rows = [r for r in mem.catalog["formasi"] if r["agencyId"] == "kemenimipas"]
    assert all(r["verification"]["status"] == "title_matched" for r in imipas_rows)
    assert all(r["origin"] == "merged" for r in imipas_rows)


def test_kemenag_extractor_rsc_http500_grid_parser_and_selection(monkeypatch):
    import pymupdf

    mem = _InMemoryStore()
    _install_fake_db(monkeypatch, mem)

    # Build a synthetic vector-grid Lampiran II PDF in memory
    doc = pymupdf.open()
    page = doc.new_page(width=792, height=612)
    shape = page.new_shape()
    for x in (30.8, 71.2, 187.4, 247.3, 305.5, 364.6, 545.0, 760.4):
        shape.draw_rect(pymupdf.Rect(x - 0.5, 100.0, x + 0.5, 220.0))
    for y in (100.0, 134.0, 180.0, 220.0):
        shape.draw_rect(pymupdf.Rect(30.8, y - 0.5, 760.4, y + 0.5))
    shape.finish(color=(0, 0, 0), fill=(0, 0, 0))
    shape.commit()

    page.insert_text((45, 118), "NO", fontsize=8)
    page.insert_text((100, 118), "Jabatan", fontsize=8)
    page.insert_text((205, 118), "Umum", fontsize=8)
    page.insert_text((255, 118), "Disabilitas", fontsize=8)
    page.insert_text((320, 118), "Papua", fontsize=8)
    page.insert_text((420, 118), "Unit Penempatan", fontsize=8)
    page.insert_text((600, 118), "Kualifikasi Pendidikan", fontsize=8)

    page.insert_text((48, 155), "1", fontsize=8)
    page.insert_text((76, 155), "DOSEN ASISTEN AHLI", fontsize=8)
    page.insert_text((215, 155), "4", fontsize=8)
    page.insert_text((275, 155), "1", fontsize=8)
    page.insert_text((332, 155), "0", fontsize=8)
    page.insert_text((370, 150), "KEMENTERIAN AGAMA | UIN AMBON", fontsize=7)
    page.insert_text((550, 150), "S-2 MATEMATIKA ; S-2 STATISTIKA", fontsize=7)
    lamp2_bytes = doc.tobytes()
    doc.close()

    peng_url = "https://cms2025.kemenag.go.id/storage/files/Pengumuman%20CPNS%20Kemenag%202026.pdf"
    lamp1_url = "https://cms2025.kemenag.go.id/storage/files/Lampiran%20I%20CPNS%202026.pdf"
    lamp2_url = "https://cms2025.kemenag.go.id/storage/files/Lampiran%20II%20CPNS%202026.pdf"

    rsc_html = (
        '<script>self.__next_f.push([1,"'
        'https://cms2025.kemenag.go.id/storage/files/Pengumuman CPNS Kemenag 2026.pdf '
        'https://cms2025.kemenag.go.id/storage/files/Lampiran I CPNS 2026.pdf '
        'https://cms2025.kemenag.go.id/storage/files/Lampiran II CPNS 2026.pdf'
        '"]);</script>'
    ).encode("utf-8")

    class _Http500RscResp:
        status = 500
        headers = {"content-type": "text/html"}
        body = rsc_html

    monkeypatch.setattr(agencies.AsyncFetcher, "get", AsyncMock(return_value=_Http500RscResp()))

    async def fake_cond(url: str, **kwargs):
        if url == peng_url:
            return b"%PDF-1.7 pengumuman", {"sha256": "p2026"}, False
        if url == lamp2_url:
            return lamp2_bytes, {"sha256": "l2026"}, False
        raise AssertionError(f"Unexpected conditional PDF URL {url}")

    monkeypatch.setattr(agencies, "_fetch_pdf_conditional", fake_cond)
    monkeypatch.setattr(
        agencies,
        "extract_pdf_pages_text",
        lambda b: [
            "PENGUMUMAN Nomor: 1/SJ/KP.00.1/Peng/11/2026. Usia paling rendah 18 tahun dan paling tinggi 35 tahun. "
            "Tidak mengajukan pindah antar unit kerja maupun instansi pemerintah lain dengan alasan pribadi paling singkat selama 5 (lima) tahun.",
            "SKD menggunakan CAT. SKB terdiri dari: CAT BKN, Praktik dan Sikap Kerja Berwawasan Moderasi Beragama, Wawancara Moderasi Beragama.",
        ],
    )

    out = asyncio.run(agencies.fetch_agency("kemenag"))
    assert out["status"] == "published"
    assert out["agency"]["quota"] == 5
    assert out["agency"]["source"] == peng_url
    assert out["agency"]["selection"]["mode"] == "cat_non_cat"
    assert "praktik kerja" in (out["agency"]["selection"].get("note") or "")
    assert "wawancara" in (out["agency"]["selection"].get("note") or "")
    assert "tidak pindah minimal 5 tahun" in (out["agency"]["educationNote"] or "")
    assert "S-2" in (out["agency"]["educationNote"] or "")
    assert any(d["category"] == "lainnya" and d["url"] == lamp1_url for d in out["agency"]["docs"])
    assert any(d["category"] == "formasi" and d["url"] == lamp2_url for d in out["agency"]["docs"])
    assert len(out["formations"]) == 1
    assert out["formations"][0]["total"] == 5
    assert out["formations"][0]["qualifications"] == [{"degree": "S-2", "majors": ["Matematika", "Statistika"]}]


def test_detect_selection_bgn_schedule_continuation_portofolio_and_rule_doc_filtering(monkeypatch):
    # BGN-style full CAT with a multi-page schedule table continuation mentioning Non-CAT
    bgn_like = detect_selection_from_pages([
        "IV. TAHAPAN SELEKSI\nB. SELEKSI KOMPETENSI DASAR (SKD)\nSKD dilaksanakan dengan sistem CAT BKN.",
        "C. SELEKSI KOMPETENSI BIDANG (SKB)\n3. SKB dilaksanakan dengan sistem CAT BKN dengan durasi waktu 90 menit.\nV. JADWAL SELEKSI\nNO KEGIATAN JADWAL\n1 Pengumuman Seleksi 25 November s.d. 09 Desember 2026",
        "NO KEGIATAN JADWAL\n17 Pengumuman Daftar Peserta SKB 24 s.d. 29 Maret 2027\n18 Pelaksanaan SKB CPNS 30 Maret s.d. 06 April 2027\n19 Pelaksanaan SKB CPNS Non-CAT 03 s.d. 12 April 2027\n22 Masa Sanggah 21 s.d. 23 April 2027\n26 Pengisian DRH NIP CPNS 03 s.d. 17 Mei 2027",
    ])
    assert bgn_like["mode"] == "full_cat"
    assert bgn_like["skb"] == "CAT BKN"
    assert bgn_like["additional"] is False
    assert bgn_like["page"] == 2

    # Negative non-CAT phrasing and "catatan:" substring must not trigger cat_non_cat
    neg_like = detect_selection_from_pages([
        "Catatan: SKD menggunakan CAT BKN. SKB dilaksanakan dengan CAT BKN tanpa wawancara dan tanpa tes kesehatan.",
    ])
    assert neg_like["mode"] == "full_cat"
    assert neg_like["additional"] is False

    # Kemenkes portofolio + Kemendikdasmen kemampuan bahasa Inggris
    kemenkes_like = detect_selection_from_pages([
        "SKD menggunakan CAT BKN.",
        "SKB meliputi: (a) Substansi jabatan dengan CAT BKN; (b) SKB Tambahan Portofolio (25%); (c) SKB Tambahan Wawancara (10%) serta kemampuan bahasa Inggris.",
    ])
    assert kemenkes_like["mode"] == "cat_non_cat"
    assert kemenkes_like["additional"] is True
    assert "portofolio" in (kemenkes_like.get("note") or "")
    assert "wawancara" in (kemenkes_like.get("note") or "")
    assert "tes bahasa asing" in (kemenkes_like.get("note") or "")

    # _enrich_from_pdfs: KepmenpanRB decree only resolves full_cat (without bogus page) when agency announcement
    # defines SKD + SKB and cites ministerial regulation; otherwise KepmenpanRB alone stays pending
    async def fake_cond(url: str, *, timeout: float = 60.0):
        return b"%PDF-1.4 fake", {"sha256": url}, False

    monkeypatch.setattr(agencies, "_fetch_pdf_conditional", fake_cond)
    monkeypatch.setattr(agencies, "select_formation_table_pages", lambda pages, max_pages=28: ([], []))

    # Case A: announcement cites Keputusan Menteri PANRB and has SKD + SKB outline without non-CAT -> full_cat without Kepmenpan page
    pdf_map_a = [
        [
            "SKD menggunakan sistem CAT berdasarkan Keputusan Menteri Pendayagunaan Aparatur Negara Nomor 674 Tahun 2026.",
            "3. Seleksi Kompetensi Bidang (SKB), dengan bobot 60%.",
        ],
        ["SKD CAT BKN. Seleksi Kompetensi Bidang (SKB) dilaksanakan dengan sistem CAT BKN."],
    ]
    call_idx = {"i": 0}

    def fake_extract_pages_a(pdf_bytes: bytes):
        pages = pdf_map_a[call_idx["i"]]
        call_idx["i"] += 1
        return pages

    monkeypatch.setattr(agencies, "extract_pdf_pages_text", fake_extract_pages_a)
    docs = [
        {"label": "PENGUMUMAN CPNS KEMENTAN 2026", "url": "https://casn.pertanian.go.id/pengumuman-cpns-kementan-2026.pdf", "format": "PDF"},
        {"label": "Keputusan Menteri PANRB Nomor 674 Tahun 2026", "url": "https://casn.pertanian.go.id/2026kepmenpanrb674.pdf", "format": "PDF"},
    ]
    _, selection_a, _, _, _, _ = asyncio.run(agencies._enrich_from_pdfs(AGENCIES_BY_ID["kementan"], docs, "2026-12-03"))
    assert selection_a["mode"] == "full_cat"
    assert selection_a["skb"] == "CAT BKN"
    assert selection_a["additional"] is False
    assert "page" not in selection_a

    # Case B: only KepmenpanRB exists without an announcement defining SKD + SKB -> stays pending
    monkeypatch.setattr(
        agencies,
        "extract_pdf_pages_text",
        lambda b: ["SKD CAT BKN. Seleksi Kompetensi Bidang (SKB) dilaksanakan dengan sistem CAT BKN."],
    )
    _, selection_b, _, _, _, _ = asyncio.run(
        agencies._enrich_from_pdfs(AGENCIES_BY_ID["kementan"], [docs[1]], "2026-12-03")
    )
    assert selection_b["mode"] == "pending"
    assert selection_b["skb"] is None

    # persist_official_fetches with empty rows preserves official formations while updating agency selection
    mem = _InMemoryStore(
        initial_catalog={
            "schemaVersion": 1,
            "year": 2026,
            "checkedAt": "2026-11-30",
            "national": dict(store.DEFAULT_NATIONAL),
            "agencies": [
                {
                    **AGENCIES_BY_ID["bgn"].__dict__,
                    "quota": 10,
                    "checkedAt": "2026-11-30",
                    "year": 2026,
                    "status": "published",
                    "docs": [],
                    "selection": {"skd": "CAT BKN", "skb": "CAT dan non-CAT", "additional": True, "mode": "cat_non_cat"},
                }
            ],
            "formasi": [
                {
                    "id": "bgn-1",
                    "agencyId": "bgn",
                    "title": "Analis Gizi",
                    "location": "Pusat",
                    "qualifications": [],
                    "allocations": [{"type": "Umum", "quota": 10}],
                    "total": 10,
                    "source": "https://www.bgn.go.id/",
                    "section": "Lampiran",
                    "page": 1,
                    "checkedAt": "2026-11-30",
                    "origin": "official",
                }
            ],
        }
    )
    _install_fake_db(monkeypatch, mem)
    monkeypatch.setattr(store, "load_all_official_formations", lambda: {"bgn": [mem.catalog["formasi"][0]]})
    monkeypatch.setattr(sscasn, "load_all_official_formations", lambda: {"bgn": [mem.catalog["formasi"][0]]})
    updated_cat = sscasn.persist_official_fetches({
        "bgn": {
            "agency": {
                **AGENCIES_BY_ID["bgn"].__dict__,
                "quota": None,
                "checkedAt": "2026-12-03",
                "year": 2026,
                "status": "published",
                "docs": [],
                "selection": {"skd": "CAT BKN", "skb": "CAT BKN", "additional": False, "mode": "full_cat"},
            },
            "formations": [],
            "sourceCache": None,
        }
    })
    updated_bgn = next(a for a in updated_cat["agencies"] if a["id"] == "bgn")
    assert updated_bgn["selection"]["mode"] == "full_cat"
    assert len(updated_cat["formasi"]) == 1
