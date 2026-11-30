from __future__ import annotations

import hashlib
import json
import os
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Iterator

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool


def _load_dotenv() -> None:
    """Populate os.environ from project .env file if keys are not already set."""
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        if key:
            os.environ.setdefault(key, value)


_load_dotenv()

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS catalog_meta (
  id SMALLINT PRIMARY KEY DEFAULT 1,
  schema_version INTEGER NOT NULL DEFAULT 1,
  year INTEGER NOT NULL DEFAULT 2026,
  checked_at TEXT NOT NULL,
  national JSONB NOT NULL,
  coverage JSONB NOT NULL DEFAULT '{}'::jsonb,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS agencies (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  short TEXT NOT NULL,
  "group" TEXT NOT NULL,
  url TEXT NOT NULL,
  quota INTEGER,
  status TEXT NOT NULL,
  source TEXT NOT NULL,
  checked_at TEXT NOT NULL,
  docs JSONB NOT NULL DEFAULT '[]'::jsonb,
  selection JSONB,
  education_note TEXT,
  last_fetch_note TEXT,
  sscasn_id TEXT,
  sscasn_visible BOOLEAN,
  sscasn_checked_at TEXT,
  sscasn_row_count INTEGER,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE agencies ADD COLUMN IF NOT EXISTS sscasn_row_count INTEGER;

CREATE TABLE IF NOT EXISTS formasi (
  id TEXT PRIMARY KEY,
  agency_id TEXT NOT NULL REFERENCES agencies(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  location TEXT,
  qualifications JSONB NOT NULL DEFAULT '[]'::jsonb,
  allocations JSONB NOT NULL DEFAULT '[]'::jsonb,
  total INTEGER,
  source TEXT NOT NULL,
  section TEXT NOT NULL,
  page INTEGER,
  checked_at TEXT NOT NULL,
  selection JSONB,
  placement_note TEXT,
  origin TEXT NOT NULL DEFAULT 'official',
  salary_min BIGINT,
  salary_max BIGINT,
  age_min INTEGER,
  age_max INTEGER,
  verification JSONB,
  content_hash TEXT,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE formasi ADD COLUMN IF NOT EXISTS verification JSONB;
ALTER TABLE formasi ADD COLUMN IF NOT EXISTS content_hash TEXT;

CREATE INDEX IF NOT EXISTS idx_formasi_agency ON formasi(agency_id);
CREATE INDEX IF NOT EXISTS idx_formasi_location ON formasi(location);
CREATE INDEX IF NOT EXISTS idx_formasi_total_title ON formasi(total DESC NULLS LAST, title ASC, id ASC);
CREATE INDEX IF NOT EXISTS idx_formasi_allocations_gin ON formasi USING GIN (allocations);
CREATE INDEX IF NOT EXISTS idx_formasi_qualifications_gin ON formasi USING GIN (qualifications);

CREATE TABLE IF NOT EXISTS sync_reports (
  id BIGSERIAL PRIMARY KEY,
  mode TEXT NOT NULL,
  sscasn_state TEXT NOT NULL,
  checked_at TEXT NOT NULL,
  checked_at_iso TEXT NOT NULL,
  report JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS sscasn_cache (
  cache_key TEXT PRIMARY KEY,
  payload JSONB NOT NULL,
  meta JSONB NOT NULL DEFAULT '{}'::jsonb,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""

_pool: ConnectionPool | None = None
_catalog_connection: ContextVar[Any | None] = ContextVar("catalog_connection", default=None)


def get_database_url() -> str:
    return (os.environ.get("DATABASE_URL") or "").strip()


def is_postgres_enabled() -> bool:
    return bool(get_database_url())


def get_pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        dsn = get_database_url()
        if not dsn:
            raise RuntimeError("DATABASE_URL is not configured")
        _pool = ConnectionPool(
            conninfo=dsn,
            min_size=1,
            max_size=5,
            open=False,
            kwargs={"prepare_threshold": None, "row_factory": dict_row},
        )
        _pool.open(wait=True, timeout=15)
    return _pool


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def get_conn() -> Iterator[Any]:
    current = _catalog_connection.get()
    if current is not None:
        yield current
        return
    with get_pool().connection() as conn:
        yield conn


@contextmanager
def catalog_transaction() -> Iterator[None]:
    with get_conn() as conn, conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(2026001)")
        token = _catalog_connection.set(conn)
        try:
            yield
        finally:
            _catalog_connection.reset(token)


def _backfill_sscasn_row_counts(conn: Any) -> None:
    """Populate sscasn_row_count for already-synced agencies missing it."""
    missing = conn.execute(
        "SELECT id FROM agencies WHERE sscasn_visible IS TRUE AND sscasn_row_count IS NULL"
    ).fetchall()
    if not missing:
        return

    counts: dict[str, int] = {}
    cache_row = conn.execute(
        "SELECT payload FROM sscasn_cache WHERE cache_key = 'sscasn_spf'"
    ).fetchone()
    if cache_row and isinstance(cache_row.get("payload"), dict):
        raw_data = cache_row["payload"].get("data")
        if isinstance(raw_data, list):
            from .registry import resolve_sscasn_agency

            for item in raw_data:
                if (
                    item.get("jenis_pengadaan") == "CPNS"
                    or "casn nasional" in (item.get("nama_event") or "").lower()
                ):
                    spec = resolve_sscasn_agency(item.get("instansi", ""))
                    if spec:
                        counts[spec.id] = counts.get(spec.id, 0) + 1

    missing_ids = [r["id"] for r in missing]
    fallback_rows = conn.execute(
        """
        SELECT agency_id, COALESCE(SUM(GREATEST(jsonb_array_length(allocations), 1)), 0) AS cnt
        FROM formasi
        WHERE agency_id = ANY(%s) AND origin IN ('sscasn', 'merged')
        GROUP BY agency_id
        """,
        (missing_ids,),
    ).fetchall()
    for r in fallback_rows:
        if r["agency_id"] not in counts and r["cnt"] > 0:
            counts[r["agency_id"]] = int(r["cnt"])

    update_pairs = [(aid, counts[aid]) for aid in missing_ids if aid in counts]
    if update_pairs:
        ids_col, cnts_col = zip(*update_pairs)
        conn.execute(
            """
            UPDATE agencies AS a
            SET sscasn_row_count = t.cnt
            FROM UNNEST(%s::text[], %s::integer[]) AS t(id, cnt)
            WHERE a.id = t.id AND a.sscasn_row_count IS NULL
            """,
            (list(ids_col), list(cnts_col)),
        )


def init_schema() -> None:
    if not is_postgres_enabled():
        raise RuntimeError("DATABASE_URL is not configured")
    with get_conn() as conn:
        conn.execute(SCHEMA_SQL)
        _backfill_sscasn_row_counts(conn)


def _agency_to_row(a: dict[str, Any]) -> tuple[Any, ...]:
    return (
        a["id"],
        a["name"],
        a["short"],
        a["group"],
        a["url"],
        a.get("quota"),
        a["status"],
        a["source"],
        a["checkedAt"],
        Jsonb(a.get("docs") or []),
        Jsonb(a["selection"]) if a.get("selection") is not None else None,
        a.get("educationNote"),
        a.get("lastFetchNote"),
        a.get("sscasnId"),
        a.get("sscasnVisible"),
        a.get("sscasnCheckedAt"),
        a.get("sscasnRowCount"),
    )


def _row_to_agency(row: dict[str, Any]) -> dict[str, Any]:
    obj: dict[str, Any] = {
        "id": row["id"],
        "name": row["name"],
        "short": row["short"],
        "group": row["group"],
        "url": row["url"],
        "quota": row["quota"],
        "status": row["status"],
        "source": row["source"],
        "checkedAt": row["checked_at"],
        "year": 2026,
        "docs": row["docs"] or [],
        "selection": row["selection"],
    }
    if row.get("education_note"):
        obj["educationNote"] = row["education_note"]
    if row.get("last_fetch_note"):
        obj["lastFetchNote"] = row["last_fetch_note"]
    if row.get("sscasn_id"):
        obj["sscasnId"] = row["sscasn_id"]
    if row.get("sscasn_visible") is not None:
        obj["sscasnVisible"] = row["sscasn_visible"]
    if row.get("sscasn_checked_at"):
        obj["sscasnCheckedAt"] = row["sscasn_checked_at"]
    if row.get("sscasn_row_count") is not None:
        obj["sscasnRowCount"] = row["sscasn_row_count"]
    return obj


def _formation_hash(f: dict[str, Any]) -> str:
    payload = {
        "agencyId": f["agencyId"],
        "title": f["title"],
        "location": f.get("location"),
        "qualifications": f.get("qualifications") or [],
        "allocations": f.get("allocations") or [],
        "total": f.get("total"),
        "source": f["source"],
        "section": f["section"],
        "page": f.get("page"),
        "checkedAt": f["checkedAt"],
        "selection": f.get("selection"),
        "placementNote": f.get("placementNote"),
        "origin": f.get("origin") or "official",
        "salaryMin": f.get("salaryMin"),
        "salaryMax": f.get("salaryMax"),
        "ageMin": f.get("ageMin"),
        "ageMax": f.get("ageMax"),
        "verification": f.get("verification"),
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _formation_to_row(f: dict[str, Any], content_hash: str | None = None) -> tuple[Any, ...]:
    return (
        f["id"],
        f["agencyId"],
        f["title"],
        f.get("location"),
        Jsonb(f.get("qualifications") or []),
        Jsonb(f.get("allocations") or []),
        f.get("total"),
        f["source"],
        f["section"],
        f.get("page"),
        f["checkedAt"],
        Jsonb(f["selection"]) if f.get("selection") is not None else None,
        f.get("placementNote"),
        f.get("origin") or "official",
        f.get("salaryMin"),
        f.get("salaryMax"),
        f.get("ageMin"),
        f.get("ageMax"),
        Jsonb(f["verification"]) if f.get("verification") is not None else None,
        content_hash or _formation_hash(f),
    )


def _row_to_formation(row: dict[str, Any]) -> dict[str, Any]:
    obj: dict[str, Any] = {
        "id": row["id"],
        "agencyId": row["agency_id"],
        "title": row["title"],
        "location": row["location"],
        "qualifications": row["qualifications"] or [],
        "allocations": row["allocations"] or [],
        "total": row["total"],
        "year": 2026,
        "checkedAt": row["checked_at"],
        "source": row["source"],
        "section": row["section"],
        "page": row["page"],
        "origin": row.get("origin") or "official",
    }
    if row.get("selection") is not None:
        obj["selection"] = row["selection"]
    if row.get("placement_note"):
        obj["placementNote"] = row["placement_note"]
    if row.get("salary_min") is not None:
        obj["salaryMin"] = row["salary_min"]
    if row.get("salary_max") is not None:
        obj["salaryMax"] = row["salary_max"]
    if row.get("age_min") is not None:
        obj["ageMin"] = row["age_min"]
    if row.get("age_max") is not None:
        obj["ageMax"] = row["age_max"]
    if row.get("verification") is not None:
        obj["verification"] = row["verification"]
    return obj


def pg_load_agencies() -> list[dict[str, Any]]:
    with get_conn() as conn:
        return [_row_to_agency(r) for r in conn.execute("SELECT * FROM agencies ORDER BY LOWER(name)").fetchall()]


def pg_load_catalog_meta() -> tuple[str | None, str | None]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT checked_at, coverage->>'updatedAt' AS updated_at FROM catalog_meta WHERE id = 1"
        ).fetchone()
        if not row:
            return None, None
        return row["checked_at"], row["updated_at"]


def _row_to_index_formation(r: dict[str, Any]) -> dict[str, Any]:
    item: dict[str, Any] = {
        "id": r["id"],
        "agencyId": r["agency_id"],
        "title": r["title"],
        "location": r["location"],
        "qualifications": r["qualifications"] or [],
        "allocations": r["allocations"] or [],
        "total": r["total"],
    }
    if r.get("verification") is not None:
        item["verification"] = r["verification"]
    return item


def _build_formasi_where(
    *,
    jabatan: str = "",
    instansi: str = "",
    agency_ids: list[str] | None = None,
    lokasi: str = "",
    jenis: str = "",
    jenjang: str = "",
    jurusan: str = "",
    tahapan: str = "",
) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []

    if instansi:
        clauses.append("agency_id = %s")
        params.append(instansi)
    if agency_ids is not None:
        clauses.append("agency_id = ANY(%s)")
        params.append(agency_ids)
    if lokasi:
        clauses.append("location = %s")
        params.append(lokasi)
    for term in jabatan.strip().split():
        escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        clauses.append("title ILIKE %s ESCAPE '\\'")
        params.append(f"%{escaped}%")
    if jenis:
        clauses.append("allocations @> %s::jsonb")
        params.append(json.dumps([{"type": jenis}], ensure_ascii=False))
    if jenjang and jurusan:
        clauses.append(
            "EXISTS (SELECT 1 FROM jsonb_array_elements(qualifications) AS q WHERE q->>'degree' = %s AND (q->'majors') @> %s::jsonb)"
        )
        params.extend([jenjang, json.dumps([jurusan], ensure_ascii=False)])
    elif jenjang:
        clauses.append("qualifications @> %s::jsonb")
        params.append(json.dumps([{"degree": jenjang}], ensure_ascii=False))
    elif jurusan:
        clauses.append(
            "EXISTS (SELECT 1 FROM jsonb_array_elements(qualifications) AS q WHERE (q->'majors') @> %s::jsonb)"
        )
        params.append(json.dumps([jurusan], ensure_ascii=False))
    if tahapan:
        clauses.append(
            r"""COALESCE(effective_selection->>'mode',
                CASE
                    WHEN effective_selection->>'skb' ~* '\mnon[- ]cat\M' THEN 'cat_non_cat'
                    WHEN effective_selection->>'skb' = 'CAT BKN' THEN 'full_cat'
                    ELSE 'pending'
                END
            ) = %s"""
        )
        params.append("cat_non_cat" if tahapan == "skb_tambahan" else tahapan)
    if tahapan in ("cat_non_cat", "skb_tambahan"):
        clauses.append("effective_selection->'additional' = %s::jsonb")
        params.append(json.dumps(tahapan == "skb_tambahan"))

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return where_sql, params


def pg_query_formasi(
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
    """Return a single page of filtered formation summaries plus total matching count."""
    safe_limit = max(1, min(50, limit))
    where_sql, params = _build_formasi_where(
        jabatan=jabatan,
        instansi=instansi,
        agency_ids=agency_ids,
        lokasi=lokasi,
        jenis=jenis,
        jenjang=jenjang,
        jurusan=jurusan,
        tahapan=tahapan,
    )
    from_sql = "FROM formasi"
    if tahapan:
        from_sql += """
            JOIN agencies ON agencies.id = formasi.agency_id
            CROSS JOIN LATERAL (
                SELECT COALESCE(NULLIF(formasi.selection, 'null'::jsonb), agencies.selection)
                    AS effective_selection
            ) AS selection_data
        """
    with get_conn() as conn:
        count_row = conn.execute(f"SELECT COUNT(*) AS total {from_sql} {where_sql}", params).fetchone()
        total = int(count_row["total"]) if count_row else 0
        page_count = max(1, (total + safe_limit - 1) // safe_limit)
        safe_page = min(page_count, max(1, page))
        offset = (safe_page - 1) * safe_limit
        rows = conn.execute(
            f"""
            SELECT formasi.id, agency_id, title, location, qualifications, allocations, total, verification
            {from_sql}
            {where_sql}
            ORDER BY total DESC NULLS LAST, title ASC, formasi.id ASC
            LIMIT %s OFFSET %s
            """,
            [*params, safe_limit, offset],
        ).fetchall()
    return {
        "rows": [_row_to_index_formation(r) for r in rows],
        "total": total,
        "page": safe_page,
        "pageCount": page_count,
        "limit": safe_limit,
    }


def pg_load_formasi_facets(
    *,
    instansi: str = "",
    agency_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Return distinct dropdown options (titles, locations, types, degrees, majorsByDegree)."""
    where_sql, params = _build_formasi_where(instansi=instansi, agency_ids=agency_ids)
    loc_where = f"{where_sql} AND location IS NOT NULL AND location <> ''" if where_sql else "WHERE location IS NOT NULL AND location <> ''"
    with get_conn() as conn:
        titles = [
            r["title"]
            for r in conn.execute(f"SELECT DISTINCT title FROM formasi {where_sql} ORDER BY title", params).fetchall()
            if r.get("title")
        ]
        locations = [
            r["location"]
            for r in conn.execute(f"SELECT DISTINCT location FROM formasi {loc_where} ORDER BY location", params).fetchall()
            if r.get("location")
        ]
        types = [
            r["val"]
            for r in conn.execute(
                f"SELECT DISTINCT a->>'type' AS val FROM formasi, jsonb_array_elements(allocations) AS a {where_sql} ORDER BY val",
                params,
            ).fetchall()
            if r.get("val")
        ]
        qual_rows = conn.execute(
            f"""
            SELECT DISTINCT q->>'degree' AS degree, m.val AS major
            FROM formasi,
                 jsonb_array_elements(qualifications) AS q
            LEFT JOIN LATERAL jsonb_array_elements_text(COALESCE(q->'majors', '[]'::jsonb)) AS m(val) ON TRUE
            {where_sql}
            """,
            params,
        ).fetchall()

    degrees_set: set[str] = set()
    all_majors: set[str] = set()
    majors_by_degree: dict[str, set[str]] = {}
    for r in qual_rows:
        deg = r.get("degree")
        maj = r.get("major")
        if deg:
            degrees_set.add(deg)
            if maj:
                majors_by_degree.setdefault(deg, set()).add(maj)
        if maj:
            all_majors.add(maj)

    return {
        "titles": titles,
        "locations": locations,
        "types": types,
        "degrees": sorted(degrees_set),
        "allMajors": sorted(all_majors),
        "majorsByDegree": {deg: sorted(vals) for deg, vals in sorted(majors_by_degree.items())},
    }


def pg_load_catalog_summary() -> dict[str, Any] | None:
    """Load catalog_meta, agencies, and formation counts without transferring formasi rows."""
    with get_conn() as conn:
        meta = conn.execute("SELECT * FROM catalog_meta WHERE id = 1").fetchone()
        if not meta:
            return None
        agencies = [_row_to_agency(r) for r in conn.execute("SELECT * FROM agencies ORDER BY LOWER(name)").fetchall()]
        coverage = dict(meta["coverage"] or {})
        if "agencyCounts" not in coverage or "officialOnlyCount" not in coverage:
            agg_rows = conn.execute(
                """
                SELECT agency_id, COALESCE(verification->>'status', origin) AS st, COUNT(*) AS cnt
                FROM formasi
                GROUP BY 1, 2
                """
            ).fetchall()
            agency_counts: dict[str, int] = {}
            official_only = 0
            total_count = 0
            for r in agg_rows:
                cnt = int(r["cnt"])
                aid = r["agency_id"]
                agency_counts[aid] = agency_counts.get(aid, 0) + cnt
                total_count += cnt
                if r["st"] == "official_only":
                    official_only += cnt
            coverage["formationsCount"] = total_count
            coverage["officialOnlyCount"] = official_only
            coverage["sscasnCatalogCount"] = total_count - official_only
            coverage["agencyCounts"] = agency_counts
        return {
            "schemaVersion": meta["schema_version"],
            "year": meta["year"],
            "checkedAt": meta["checked_at"],
            "national": meta["national"],
            "coverage": coverage,
            "agencies": agencies,
            "formasi": [],
        }


def pg_load_formation(formation_id: str) -> dict[str, Any] | None:
    """Load a single formation row by primary key without scanning the entire formasi table."""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM formasi WHERE id = %s", (formation_id,)).fetchone()
        return _row_to_formation(row) if row else None


def pg_load_catalog_index() -> dict[str, Any] | None:
    """Load catalog_meta, agencies, and only the index fields of formasi."""
    with get_conn() as conn:
        meta = conn.execute("SELECT * FROM catalog_meta WHERE id = 1").fetchone()
        if not meta:
            return None
        agencies = [_row_to_agency(r) for r in conn.execute("SELECT * FROM agencies ORDER BY LOWER(name)").fetchall()]
        rows = conn.execute(
            """
            SELECT id, agency_id, title, location, qualifications, allocations, total, verification
            FROM formasi
            """
        ).fetchall()
        index_rows: list[dict[str, Any]] = []
        for r in rows:
            item: dict[str, Any] = {
                "id": r["id"],
                "agencyId": r["agency_id"],
                "title": r["title"],
                "location": r["location"],
                "qualifications": r["qualifications"] or [],
                "allocations": r["allocations"] or [],
                "total": r["total"],
            }
            if r.get("verification") is not None:
                item["verification"] = r["verification"]
            index_rows.append(item)
        return {
            "schemaVersion": meta["schema_version"],
            "year": meta["year"],
            "checkedAt": meta["checked_at"],
            "national": meta["national"],
            "coverage": meta["coverage"] or {},
            "agencies": agencies,
            "formasi": index_rows,
        }


def pg_load_catalog() -> dict[str, Any] | None:
    with get_conn() as conn:
        meta = conn.execute("SELECT * FROM catalog_meta WHERE id = 1").fetchone()
        if not meta:
            return None
        agencies = [_row_to_agency(r) for r in conn.execute("SELECT * FROM agencies ORDER BY LOWER(name)").fetchall()]
        formasi = [_row_to_formation(r) for r in conn.execute("SELECT * FROM formasi").fetchall()]
        return {
            "schemaVersion": meta["schema_version"],
            "year": meta["year"],
            "checkedAt": meta["checked_at"],
            "national": meta["national"],
            "coverage": meta["coverage"] or {},
            "agencies": agencies,
            "formasi": formasi,
        }


def pg_save_catalog(catalog: dict[str, Any]) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO catalog_meta (id, schema_version, year, checked_at, national, coverage, updated_at)
            VALUES (1, %s, %s, %s, %s, %s, NOW())
            ON CONFLICT (id) DO UPDATE SET
              schema_version = EXCLUDED.schema_version,
              year = EXCLUDED.year,
              checked_at = EXCLUDED.checked_at,
              national = EXCLUDED.national,
              coverage = EXCLUDED.coverage,
              updated_at = NOW()
            """,
            (
                catalog["schemaVersion"],
                catalog["year"],
                catalog["checkedAt"],
                Jsonb(catalog["national"]),
                Jsonb(catalog.get("coverage") or {}),
            ),
        )
        agencies = catalog.get("agencies", [])
        agency_ids = [a["id"] for a in agencies]
        if agency_ids:
            conn.execute("DELETE FROM agencies WHERE NOT (id = ANY(%s))", (agency_ids,))
        else:
            conn.execute("DELETE FROM agencies")
        if agencies:
            agency_cols = [list(col) for col in zip(*[_agency_to_row(a) for a in agencies])]
            conn.execute(
                """
                INSERT INTO agencies (
                  id, name, short, "group", url, quota, status, source, checked_at,
                  docs, selection, education_note, last_fetch_note, sscasn_id, sscasn_visible,
                  sscasn_checked_at, sscasn_row_count, updated_at
                )
                SELECT
                  t.id, t.name, t.short, t."group", t.url, t.quota, t.status, t.source, t.checked_at,
                  t.docs, t.selection, t.education_note, t.last_fetch_note, t.sscasn_id, t.sscasn_visible,
                  t.sscasn_checked_at, t.sscasn_row_count, NOW()
                FROM UNNEST(
                  %s::text[], %s::text[], %s::text[], %s::text[], %s::text[], %s::integer[], %s::text[], %s::text[], %s::text[],
                  %s::jsonb[], %s::jsonb[], %s::text[], %s::text[], %s::text[], %s::boolean[], %s::text[], %s::integer[]
                ) AS t(
                  id, name, short, "group", url, quota, status, source, checked_at,
                  docs, selection, education_note, last_fetch_note, sscasn_id, sscasn_visible,
                  sscasn_checked_at, sscasn_row_count
                )
                ON CONFLICT (id) DO UPDATE SET
                  name = EXCLUDED.name,
                  short = EXCLUDED.short,
                  "group" = EXCLUDED."group",
                  url = EXCLUDED.url,
                  quota = EXCLUDED.quota,
                  status = EXCLUDED.status,
                  source = EXCLUDED.source,
                  checked_at = EXCLUDED.checked_at,
                  docs = EXCLUDED.docs,
                  selection = EXCLUDED.selection,
                  education_note = EXCLUDED.education_note,
                  last_fetch_note = EXCLUDED.last_fetch_note,
                  sscasn_id = EXCLUDED.sscasn_id,
                  sscasn_visible = EXCLUDED.sscasn_visible,
                  sscasn_checked_at = EXCLUDED.sscasn_checked_at,
                  sscasn_row_count = EXCLUDED.sscasn_row_count,
                  updated_at = NOW()
                """,
                agency_cols,
            )

        formasi = catalog.get("formasi", [])
        existing_hashes = {
            r["id"]: r["content_hash"]
            for r in conn.execute("SELECT id, content_hash FROM formasi").fetchall()
        }
        current_ids = {f["id"] for f in formasi}
        deleted_ids = [fid for fid in existing_hashes if fid not in current_ids]
        if deleted_ids:
            conn.execute("DELETE FROM formasi WHERE id = ANY(%s)", (deleted_ids,))

        changed_rows: list[tuple[Any, ...]] = []
        for f in formasi:
            f_hash = _formation_hash(f)
            if existing_hashes.get(f["id"]) != f_hash:
                changed_rows.append(_formation_to_row(f, f_hash))

        chunk_size = 1500
        for idx in range(0, len(changed_rows), chunk_size):
            chunk = changed_rows[idx : idx + chunk_size]
            cols = [list(col) for col in zip(*chunk)]
            conn.execute(
                """
                INSERT INTO formasi (
                  id, agency_id, title, location, qualifications, allocations, total,
                  source, section, page, checked_at, selection, placement_note,
                  origin, salary_min, salary_max, age_min, age_max, verification, content_hash, updated_at
                )
                SELECT
                  t.id, t.agency_id, t.title, t.location, t.qualifications, t.allocations, t.total,
                  t.source, t.section, t.page, t.checked_at, t.selection, t.placement_note,
                  t.origin, t.salary_min, t.salary_max, t.age_min, t.age_max, t.verification, t.content_hash, NOW()
                FROM UNNEST(
                  %s::text[], %s::text[], %s::text[], %s::text[], %s::jsonb[], %s::jsonb[], %s::integer[],
                  %s::text[], %s::text[], %s::integer[], %s::text[], %s::jsonb[], %s::text[],
                  %s::text[], %s::bigint[], %s::bigint[], %s::integer[], %s::integer[], %s::jsonb[], %s::text[]
                ) AS t(
                  id, agency_id, title, location, qualifications, allocations, total,
                  source, section, page, checked_at, selection, placement_note,
                  origin, salary_min, salary_max, age_min, age_max, verification, content_hash
                )
                ON CONFLICT (id) DO UPDATE SET
                  agency_id = EXCLUDED.agency_id,
                  title = EXCLUDED.title,
                  location = EXCLUDED.location,
                  qualifications = EXCLUDED.qualifications,
                  allocations = EXCLUDED.allocations,
                  total = EXCLUDED.total,
                  source = EXCLUDED.source,
                  section = EXCLUDED.section,
                  page = EXCLUDED.page,
                  checked_at = EXCLUDED.checked_at,
                  selection = EXCLUDED.selection,
                  placement_note = EXCLUDED.placement_note,
                  origin = EXCLUDED.origin,
                  salary_min = EXCLUDED.salary_min,
                  salary_max = EXCLUDED.salary_max,
                  age_min = EXCLUDED.age_min,
                  age_max = EXCLUDED.age_max,
                  verification = EXCLUDED.verification,
                  content_hash = EXCLUDED.content_hash,
                  updated_at = NOW()
                """,
                cols,
            )


def pg_save_sync_report(report: dict[str, Any]) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO sync_reports (mode, sscasn_state, checked_at, checked_at_iso, report)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (
                report.get("mode", "live"),
                report.get("sscasnState", "unknown"),
                report["checkedAt"],
                report["checkedAtIso"],
                Jsonb(report),
            ),
        )


def pg_load_latest_sync_report() -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT report FROM sync_reports ORDER BY id DESC LIMIT 1").fetchone()
        return row["report"] if row else None


def pg_load_cache_meta(cache_key: str) -> tuple[dict[str, Any], float | None]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT meta, EXTRACT(EPOCH FROM updated_at) AS ts FROM sscasn_cache WHERE cache_key = %s",
            (cache_key,),
        ).fetchone()
        if not row:
            return {}, None
        return row["meta"] or {}, float(row["ts"])


def pg_load_cache(cache_key: str) -> tuple[dict[str, Any] | None, dict[str, Any], float | None]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT payload, meta, EXTRACT(EPOCH FROM updated_at) AS ts FROM sscasn_cache WHERE cache_key = %s",
            (cache_key,),
        ).fetchone()
        if not row:
            return None, {}, None
        return row["payload"], row["meta"] or {}, float(row["ts"])


def pg_load_cache_prefix(prefix: str) -> dict[str, dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT cache_key, payload FROM sscasn_cache WHERE cache_key LIKE %s",
            (f"{prefix}%",),
        ).fetchall()
        return {r["cache_key"]: r["payload"] for r in rows}


def pg_save_cache(cache_key: str, payload: dict[str, Any], meta: dict[str, Any] | None = None) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO sscasn_cache (cache_key, payload, meta, updated_at)
            VALUES (%s, %s, %s, NOW())
            ON CONFLICT (cache_key) DO UPDATE SET
              payload = EXCLUDED.payload,
              meta = EXCLUDED.meta,
              updated_at = NOW()
            """,
            (cache_key, Jsonb(payload), Jsonb(meta or {})),
        )


def pg_save_cache_meta(cache_key: str, meta: dict[str, Any]) -> None:
    """Update only cache metadata without transferring the full JSONB payload."""
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO sscasn_cache (cache_key, payload, meta, updated_at)
            VALUES (%s, '{}'::jsonb, %s, NOW())
            ON CONFLICT (cache_key) DO UPDATE SET
              meta = EXCLUDED.meta,
              updated_at = NOW()
            """,
            (cache_key, Jsonb(meta)),
        )


def pg_save_cache_batch(entries: list[tuple[str, dict[str, Any], dict[str, Any]]]) -> None:
    """Upsert multiple sscasn_cache rows in a single UNNEST statement."""
    if not entries:
        return
    keys = [k for k, _, _ in entries]
    payloads = [Jsonb(p) for _, p, _ in entries]
    metas = [Jsonb(m or {}) for _, _, m in entries]
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO sscasn_cache (cache_key, payload, meta, updated_at)
            SELECT t.cache_key, t.payload, t.meta, NOW()
            FROM UNNEST(%s::text[], %s::jsonb[], %s::jsonb[]) AS t(cache_key, payload, meta)
            ON CONFLICT (cache_key) DO UPDATE SET
              payload = EXCLUDED.payload,
              meta = EXCLUDED.meta,
              updated_at = NOW()
            """,
            (keys, payloads, metas),
        )
