from __future__ import annotations

import time
from typing import Any

from . import db
from .parsers import now_wib_date, now_wib_iso

DEFAULT_NATIONAL = {
    "quota": 154052,
    "opens": "2026-11-27",
    "closes": "2026-12-21",
    "source": "https://www.setneg.go.id/baca/index/pendaftaran_cpns_2026_dibuka_hari_ini_pemerintah_sederhanakan_persyaratan",
    "scheduleSource": "https://sscasn.bkn.go.id/",
}


def empty_catalog() -> dict[str, Any]:
    """Return an empty catalog structure when the Neon database has no records yet."""
    return {
        "schemaVersion": 1,
        "year": 2026,
        "checkedAt": None,
        "national": None,
        "coverage": {
            "confirmedAgencies": 0,
            "publishedAgencies": 0,
            "formationsCount": 0,
            "updatedAt": None,
            "sourceNote": "Belum ada data di database Neon PostgreSQL.",
        },
        "agencies": [],
        "formasi": [],
    }


def _normalize_catalog(catalog: dict[str, Any]) -> dict[str, Any]:
    catalog["schemaVersion"] = 1
    catalog["year"] = 2026
    if not catalog.get("checkedAt"):
        catalog["checkedAt"] = now_wib_date()
    if not catalog.get("national"):
        catalog["national"] = dict(DEFAULT_NATIONAL)

    seen_agencies: dict[str, dict[str, Any]] = {}
    for agency in catalog.get("agencies", []):
        if agency.get("id"):
            seen_agencies[agency["id"]] = agency
    catalog["agencies"] = sorted(seen_agencies.values(), key=lambda x: x["name"].lower())

    seen_formasi: dict[str, dict[str, Any]] = {}
    for row in catalog.get("formasi", []):
        if row.get("id"):
            seen_formasi[row["id"]] = row
    catalog["formasi"] = list(seen_formasi.values())

    published_count = sum(1 for a in catalog["agencies"] if a.get("status") == "published")
    agency_counts: dict[str, int] = {}
    official_only_count = 0
    for row in catalog["formasi"]:
        aid = row.get("agencyId")
        if aid:
            agency_counts[aid] = agency_counts.get(aid, 0) + 1
        ver_status = (row.get("verification") or {}).get("status")
        if ver_status == "official_only" or (ver_status is None and row.get("origin") == "official"):
            official_only_count += 1
    total_formations = len(catalog["formasi"])
    catalog["coverage"] = {
        "confirmedAgencies": len(catalog["agencies"]),
        "publishedAgencies": published_count,
        "formationsCount": total_formations,
        "officialOnlyCount": official_only_count,
        "sscasnCatalogCount": total_formations - official_only_count,
        "agencyCounts": agency_counts,
        "updatedAt": now_wib_iso(),
        "sourceNote": "Data diekstrak melalui Scrapling & httpx dari kanal resmi instansi serta portal SSCASN BKN.",
    }
    return catalog


def init_storage() -> str:
    """Initialize Neon PostgreSQL schema without seeding local JSON dummy/fallback data."""
    if not db.is_postgres_enabled():
        raise RuntimeError("DATABASE_URL is not configured")
    db.init_schema()
    return "neon"


def load_catalog() -> dict[str, Any]:
    loaded = db.pg_load_catalog()
    if loaded is None:
        return empty_catalog()
    return loaded


def load_catalog_index() -> dict[str, Any]:
    loaded = db.pg_load_catalog_index()
    if loaded is None:
        return empty_catalog()
    return loaded


def load_catalog_summary() -> dict[str, Any]:
    loaded = db.pg_load_catalog_summary()
    if loaded is None:
        return empty_catalog()
    return loaded


def query_formasi(
    *,
    page: int = 1,
    limit: int = 12,
    jabatan: str = "",
    instansi: str = "",
    agency_ids: list[str] | None = None,
    lokasi: str = "",
    jenis: str = "",
    jenjang: str = "",
    jurusan: str = "",
    tahapan: str = "",
) -> dict[str, Any]:
    return db.pg_query_formasi(
        page=page,
        limit=limit,
        jabatan=jabatan,
        instansi=instansi,
        agency_ids=agency_ids,
        lokasi=lokasi,
        jenis=jenis,
        jenjang=jenjang,
        jurusan=jurusan,
        tahapan=tahapan,
    )


def load_formasi_facets(*, instansi: str = "", agency_ids: list[str] | None = None) -> dict[str, Any]:
    return db.pg_load_formasi_facets(instansi=instansi, agency_ids=agency_ids)


def load_formation(formation_id: str) -> dict[str, Any] | None:
    return db.pg_load_formation(formation_id)


def load_agencies() -> list[dict[str, Any]]:
    return db.pg_load_agencies()


def load_catalog_meta() -> tuple[str | None, str | None]:
    return db.pg_load_catalog_meta()


def save_catalog(catalog: dict[str, Any]) -> dict[str, Any]:
    catalog = _normalize_catalog(catalog)
    db.pg_save_catalog(catalog)
    return catalog


def upsert_agency_result(
    catalog: dict[str, Any],
    agency_obj: dict[str, Any],
    formations: list[dict[str, Any]],
) -> dict[str, Any]:
    """Upsert an agency and its formations without creating duplicates."""
    agency_id = agency_obj["id"]
    agencies = [a for a in catalog.get("agencies", []) if a.get("id") != agency_id]
    agencies.append(agency_obj)
    catalog["agencies"] = agencies

    kept = [f for f in catalog.get("formasi", []) if f.get("agencyId") != agency_id]
    kept.extend(formations)
    catalog["formasi"] = kept
    catalog["checkedAt"] = now_wib_date()
    return catalog


def save_live_sync_report(report: dict[str, Any]) -> None:
    db.pg_save_sync_report(report)


def load_live_sync_report() -> dict[str, Any] | None:
    return db.pg_load_latest_sync_report()


def load_cache_entry(cache_key: str) -> tuple[dict[str, Any] | None, dict[str, Any], float | None]:
    return db.pg_load_cache(cache_key)


def load_cache_meta(cache_key: str) -> tuple[dict[str, Any], float | None]:
    return db.pg_load_cache_meta(cache_key)


def save_cache_entry(cache_key: str, payload: dict[str, Any], meta: dict[str, Any] | None = None) -> None:
    db.pg_save_cache(cache_key, payload, meta)


def save_cache_meta(cache_key: str, meta: dict[str, Any]) -> None:
    db.pg_save_cache_meta(cache_key, meta)


def is_cache_fresh(mtime: float | None, max_age_seconds: int) -> bool:
    return mtime is not None and (time.time() - mtime) < max_age_seconds


def load_official_formations(agency_id: str) -> list[dict[str, Any]]:
    payload, _, _ = load_cache_entry(f"official_agency:{agency_id}")
    if isinstance(payload, dict) and isinstance(payload.get("formations"), list):
        return payload["formations"]
    return []


def load_all_official_formations() -> dict[str, list[dict[str, Any]]]:
    raw = db.pg_load_cache_prefix("official_agency:")
    result = {}
    prefix = "official_agency:"
    for key, payload in raw.items():
        if key.startswith(prefix) and isinstance(payload, dict) and isinstance(payload.get("formations"), list):
            result[key[len(prefix):]] = payload["formations"]
    return result


def save_official_formations(agency_id: str, formations: list[dict[str, Any]]) -> None:
    save_cache_entry(
        f"official_agency:{agency_id}",
        {"agencyId": agency_id, "formations": formations},
        {"updated_at": now_wib_iso(), "count": len(formations)},
    )


def save_all_official_formations(items: dict[str, list[dict[str, Any]]]) -> None:
    if not items:
        return
    ts = now_wib_iso()
    batch = [
        (
            f"official_agency:{aid}",
            {"agencyId": aid, "formations": formations},
            {"updated_at": ts, "count": len(formations)},
        )
        for aid, formations in items.items()
    ]
    db.pg_save_cache_batch(batch)
