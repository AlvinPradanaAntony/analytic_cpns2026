from concurrent.futures import ThreadPoolExecutor
from os import environ
from threading import Event
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from scraper import db, store
from scraper.registry import AGENCIES_BY_ID


def test_catalog_transaction_and_formation_filters(monkeypatch):
    dsn = environ.get("TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("TEST_DATABASE_URL belum disetel untuk PostgreSQL uji")

    schema = sql.Identifier(f"cpns_test_{uuid4().hex}")
    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        try:
            def configure(conn):
                conn.execute(sql.SQL("SET search_path TO {}").format(schema))
                conn.commit()

            with ConnectionPool(dsn, min_size=1, max_size=3, kwargs={"row_factory": dict_row}, configure=configure) as pool:
                monkeypatch.setattr(db, "get_pool", lambda: pool)
                monkeypatch.setenv("DATABASE_URL", dsn)
                db.init_schema()
                _check_catalog_transaction_and_filters()
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))


def _check_catalog_transaction_and_filters():
    agency = {
        **vars(AGENCIES_BY_ID["bgn"]),
        "status": "published",
        "checkedAt": "2026-11-30",
        "selection": {"skb": "CAT BKN", "additional": False},
    }
    row = {
        "id": "auditor", "agencyId": "bgn", "title": "Auditor Ahli Pertama", "location": "Jakarta",
        "qualifications": [{"degree": "S-1", "majors": ["Akuntansi"]}], "total": 2,
        "source": agency["url"], "section": "Formasi", "checkedAt": agency["checkedAt"],
    }
    with db.catalog_transaction():
        catalog = store.empty_catalog()
        store.upsert_agency_result(catalog, agency, [row])
        store.save_catalog(catalog)

    assert db.pg_query_formasi(jabatan="auditor pertama", jenjang="S-1", jurusan="Akuntansi")["total"] == 1
    assert db.pg_load_formasi_facets()["locations"] == ["Jakarta"]
    assert db.pg_load_formasi_facets(agency_ids=[])["locations"] == []

    with pytest.raises(RuntimeError, match="abort"):
        with db.catalog_transaction():
            store.save_catalog(store.empty_catalog())
            store.save_all_official_formations({"bgn": [row]})
            store.save_live_sync_report({"checkedAt": agency["checkedAt"], "checkedAtIso": "2026-11-30T12:00:00+07:00"})
            raise RuntimeError("abort")

    assert db.pg_load_formation("auditor")["total"] == 2
    assert store.load_official_formations("bgn") == []
    assert store.load_live_sync_report() is None

    waiting = Event()
    read = Event()

    def read_after_lock():
        waiting.set()
        with db.catalog_transaction():
            total = db.pg_load_formation("auditor")["total"]
            read.set()
            return total

    with ThreadPoolExecutor(max_workers=1) as workers:
        with db.catalog_transaction():
            catalog = store.load_catalog()
            catalog["formasi"][0]["total"] = 3
            store.save_catalog(catalog)
            pending = workers.submit(read_after_lock)
            assert waiting.wait(5)
            assert not read.wait(0.15)

        assert pending.result(5) == 3

    with db.catalog_transaction():
        catalog = store.load_catalog()
        store.upsert_agency_result(catalog, agency, [
            catalog["formasi"][0],
            {**row, "id": "mixed", "selection": {"skb": "CAT dan non-CAT", "additional": False}},
            {**row, "id": "mixed-extra", "selection": {"mode": "cat_non_cat", "additional": True}},
            {**row, "id": "full-extra", "selection": {"mode": "full_cat", "additional": True}},
            {**row, "id": "non-cat-unconfirmed", "selection": {"skb": "Non-CAT"}},
            {**row, "id": "pending", "selection": {"mode": "pending", "additional": None}},
        ])
        store.save_catalog(catalog)

    full_cat = db.pg_query_formasi(tahapan="full_cat", instansi="bgn", limit=1, page=2)
    assert full_cat["total"] == full_cat["pageCount"] == 2
    assert [item["id"] for item in full_cat["rows"]] == ["full-extra"]
    mixed = db.pg_query_formasi(tahapan="cat_non_cat", lokasi="Jakarta")
    assert [item["id"] for item in mixed["rows"]] == ["mixed"]
    additional = db.pg_query_formasi(tahapan="skb_tambahan", jabatan="auditor pertama")
    assert [item["id"] for item in additional["rows"]] == ["mixed-extra"]
