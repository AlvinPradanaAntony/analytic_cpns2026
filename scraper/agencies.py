from __future__ import annotations

import asyncio
import contextvars
import hashlib
import json
import os
import re
import socket
import ssl
import tempfile
import time
from typing import Any
from urllib.parse import quote, unquote, urljoin, urlparse

import certifi
import httpx
from scrapling.fetchers import AsyncFetcher

try:
    from scrapling.fetchers import DynamicFetcher
except ImportError:  # scrapling >= 0.5 removed DynamicFetcher in favor of StealthyFetcher
    try:
        from scrapling.fetchers import StealthyFetcher as DynamicFetcher
    except ImportError:
        DynamicFetcher = None  # type: ignore[assignment]

from .parsers import (
    clean_ws,
    detect_pdf_doc_sections,
    detect_selection_from_pages,
    extract_ipk_note,
    extract_pdf_pages_text,
    extract_pdf_tables,
    extract_pdf_tables_for_pages,
    extract_requirements_summary,
    make_allocations,
    now_wib_date,
    parse_bin_pdf_tables,
    parse_dynamic_formation_tables,
    parse_int_id,
    parse_kemenag_pdf_tables,
    parse_kemendikdasmen_pdf_tables,
    parse_qualifications,
    parse_summary_pages_text_fallback,
    select_formation_table_pages,
    slugify,
)
from . import db
from .registry import AGENCIES_BY_ID, AgencySpec, resolve_sscasn_agency
from .store import load_cache_entry, load_official_formations

_AGENCY_SOURCE_CTX: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "_AGENCY_SOURCE_CTX", default=None
)
_TAHAPAN_MEM_CACHE: tuple[dict[str, Any] | None, float] = (None, 0.0)
_AIA_BUNDLE_CACHE: dict[str, str] = {}
# Bump whenever PDF OCR or selection-stage extraction rules change so unchanged PDFs re-parse once.
_PARSER_VERSION = 7


class SourceFetchError(RuntimeError):
    """Raised when an official agency source cannot be fetched or parsed."""


def _is_missing_issuer_ssl_error(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return (
        "unable to get local issuer certificate" in msg
        or "certificate_verify_failed" in msg
        or "ssl certificate problem" in msg
    )


def _resolve_aia_ca_bundle(url: str) -> str | None:
    """
    When an HTTPS server omits its intermediate CA certificate from the TLS handshake,
    fetch the caIssuers AIA certificate advertised in the leaf cert and append it to
    certifi's CA bundle while keeping strict hostname and chain verification enabled.
    """
    parsed = urlparse(url)
    host = parsed.hostname
    if parsed.scheme != "https" or not host:
        return None
    cached = _AIA_BUNDLE_CACHE.get(host)
    if cached and os.path.exists(cached):
        return cached
    port = parsed.port or 443
    try:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with socket.create_connection((host, port), timeout=10) as sock:
            with ctx.wrap_socket(sock, server_hostname=host) as ssock:
                der = ssock.getpeercert(binary_form=True)
        if not der:
            return None
        leaf_pem = ssl.DER_cert_to_PEM_cert(der)
        fd, leaf_path = tempfile.mkstemp(suffix=".pem", prefix="cpns_leaf_")
        try:
            with os.fdopen(fd, "w", encoding="ascii") as handle:
                handle.write(leaf_pem)
            decoded = ssl._ssl._test_decode_cert(leaf_path)
        finally:
            try:
                os.unlink(leaf_path)
            except OSError:
                pass
        aia_urls = [
            u for u in (decoded.get("caIssuers") or ()) if isinstance(u, str) and u.startswith("http://")
        ]
        if not aia_urls:
            return None
        inter_pems: list[str] = []
        with httpx.Client(timeout=10.0, follow_redirects=True) as client:
            for aia_url in aia_urls[:2]:
                r = client.get(aia_url)
                if r.status_code < 400 and r.content:
                    if b"-----BEGIN CERTIFICATE-----" in r.content:
                        inter_pems.append(r.content.decode("ascii", "ignore"))
                    else:
                        inter_pems.append(ssl.DER_cert_to_PEM_cert(r.content))
        if not inter_pems:
            return None
        safe_host = re.sub(r"[^a-z0-9._-]+", "_", host.lower())
        bundle_path = os.path.join(tempfile.gettempdir(), f"cpns2026_ca_{safe_host}.pem")
        with open(certifi.where(), "r", encoding="utf-8") as base_f:
            base_bundle = base_f.read()
        with open(bundle_path, "w", encoding="utf-8") as out_f:
            out_f.write(base_bundle)
            out_f.write("\n# Intermediate CA resolved via AIA\n")
            for pem in inter_pems:
                out_f.write(pem)
                if not pem.endswith("\n"):
                    out_f.write("\n")
        _AIA_BUNDLE_CACHE[host] = bundle_path
        return bundle_path
    except Exception:
        return None


def _check_antibot_response(url: str, status: int, headers: Any, body: bytes | None) -> None:
    if status != 403:
        return
    hdrs = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    snippet = body[:2500].decode("utf-8", "replace").lower() if body else ""
    if (
        hdrs.get("x-ps-challenge")
        or hdrs.get("cf-mitigated") == "challenge"
        or "proxy suite" in snippet
        or "/__rc/verify" in snippet
        or ("proof-of-work" in snippet and "challenge" in snippet)
    ):
        raise SourceFetchError(
            f"Portal {url} diblokir mekanisme anti-bot / verifikasi tantangan (HTTP 403); pengambilan otomatis dihentikan."
        )


async def _fetch_http(
    url: str,
    *,
    timeout: int = 45,
    headers: dict[str, str] | None = None,
):
    try:
        resp = await AsyncFetcher.get(
            url,
            timeout=timeout,
            headers=headers,
            retries=2,
            retry_delay=1,
        )
    except Exception as exc:
        if _is_missing_issuer_ssl_error(exc):
            ca_bundle = await asyncio.to_thread(_resolve_aia_ca_bundle, url)
            if ca_bundle:
                try:
                    resp = await AsyncFetcher.get(
                        url,
                        timeout=timeout,
                        headers=headers,
                        retries=2,
                        retry_delay=1,
                        verify=ca_bundle,
                    )
                except Exception as retry_exc:
                    raise SourceFetchError(f"Gagal mengakses {url}: {retry_exc}") from retry_exc
            else:
                raise SourceFetchError(f"Gagal mengakses {url}: {exc}") from exc
        else:
            raise SourceFetchError(f"Gagal mengakses {url}: {exc}") from exc
    _check_antibot_response(
        url,
        resp.status,
        getattr(resp, "headers", None),
        getattr(resp, "body", b""),
    )
    if resp.status == 429:
        retry_after = int(resp.headers.get("Retry-After") or 60)
        raise SourceFetchError(f"HTTP 429 (retry_after: {retry_after}) dari {url}")
    if resp.status >= 400:
        raise SourceFetchError(f"HTTP {resp.status} dari {url}")
    return resp


async def _fetch_json_api(
    url: str,
    *,

    timeout: float = 25.0,
    headers: dict[str, str] | None = None,
) -> Any:
    last_exc: Exception | None = None
    for http2_flag in (True, False):
        try:
            async with httpx.AsyncClient(
                http2=http2_flag,

                timeout=timeout,
                follow_redirects=True,
                headers=headers,
            ) as client:
                resp = await client.get(url)
                if resp.status_code == 429:
                    retry_after = int(resp.headers.get("Retry-After") or 60)
                    raise SourceFetchError(f"HTTP 429 (retry_after: {retry_after}) dari {url}")
                if resp.status_code >= 400:
                    raise SourceFetchError(f"HTTP {resp.status_code} dari {url}")
                return resp.json()
        except SourceFetchError:
            raise
        except Exception as exc:
            last_exc = exc

    try:
        resp = await AsyncFetcher.get(
            url,
            timeout=int(timeout),

            headers=headers,
            retries=2,
            retry_delay=1,
        )
        if resp.status == 429:
            retry_after = int(resp.headers.get("Retry-After") or 60)
            raise SourceFetchError(f"HTTP 429 (retry_after: {retry_after}) dari {url}")
        if resp.status >= 400:
            raise SourceFetchError(f"HTTP {resp.status} dari {url}")
        return json.loads(resp.body.decode("utf-8"))
    except SourceFetchError:
        raise
    except Exception as exc:
        detail = str(exc) or (str(last_exc) if last_exc else "") or type(last_exc or exc).__name__
        raise SourceFetchError(f"Gagal mengambil JSON dari {url}: {detail}") from exc


async def _fetch_binary_httpx(
    url: str,
    *,

    timeout: float = 60.0,
) -> bytes:
    try:
        async with httpx.AsyncClient(
            http2=True,

            timeout=timeout,
            follow_redirects=True,
        ) as client:
            resp = await client.get(url)
            if resp.status_code >= 400:
                raise SourceFetchError(f"HTTP {resp.status_code} dari {url}")
            return resp.content
    except SourceFetchError:
        raise
    except Exception:
        resp = await _fetch_http(url, timeout=int(timeout))
        return resp.body


async def _fetch_browser(url: str, *, wait_ms: int = 2000):
    if DynamicFetcher is None:
        return await _fetch_http(url)
    try:
        resp = await DynamicFetcher.async_fetch(
            url,
            headless=True,
            network_idle=True,
            wait=wait_ms,
            timeout=45000,
        )
        if resp.status >= 400:
            raise SourceFetchError(f"HTTP {resp.status} dari {url}")
        return resp
    except SourceFetchError:
        raise
    except Exception:
        # Fallback to Scrapling AsyncFetcher when Chromium binaries are unavailable
        return await _fetch_http(url)


def _compact_cells(row: list[str | None]) -> list[str]:
    return [clean_ws(cell) for cell in row if cell is not None and clean_ws(cell) != ""]


def _is_row_number(token: str) -> bool:
    return bool(re.match(r"^\d{1,3}\.?$", token))


def _is_total_row(cells: list[str]) -> bool:
    joined = " ".join(cells).lower()
    return bool(re.match(r"^(jumlah|total)\b", joined))


def _is_header_row(cells: list[str]) -> bool:
    joined = " ".join(cells).lower()
    header_markers = (
        "kualifikasi pendidikan",
        "jenis kebutuhan",
        "alokasi kebutuhan",
        "penetapan kebutuhan",
        "nama jabatan",
        "jabatan",
        "putra/putri",
        "lulusan terbaik",
        "penyandang disabilitas",
        "orang asli papua",
        "jumlah kebutuhan",
        "jumlah formasi",
        "alokasi cpns",
        "alokasi penempatan",
    )
    return sum(1 for m in header_markers if m in joined) >= 2 or cells[0].lower() in {"no", "no."}


def _build_formation(
    *,
    agency_id: str,
    title: str,
    location: str | None,
    raw_edu: str,
    allocations: list[dict[str, Any]],
    total: int | None,
    source: str,
    section: str,
    page: int | None,
    checked_at: str,
    used_ids: set[str],
    placement_note: str | None = None,
    selection: dict[str, Any] | None = None,
) -> dict[str, Any]:
    base_id = slugify(
        f"{agency_id}-{title}"
        + (f"-{location}" if location and location not in {"Unit Pusat", "Unit Pusat dan Kantor Wilayah"} else ""),
        64,
    )
    fid = base_id
    idx = 2
    while fid in used_ids:
        fid = f"{base_id}-{idx}"
        idx += 1
    used_ids.add(fid)

    item: dict[str, Any] = {
        "id": fid,
        "agencyId": agency_id,
        "title": clean_ws(title),
        "location": clean_ws(location) if location else None,
        "qualifications": parse_qualifications(raw_edu),
        "allocations": allocations,
        "total": total,
        "year": 2026,
        "checkedAt": checked_at,
        "source": source,
        "section": section,
        "page": page,
        "origin": "official",
    }
    if placement_note:
        item["placementNote"] = placement_note
    if selection:
        item["selection"] = selection
    return item


def _parse_table_with_layout(
    tables: list[tuple[int, list[list[str | None]]]],
    *,
    agency_id: str,
    source_url: str,
    section: str,
    checked_at: str,
    layout: str,
) -> list[dict[str, Any]]:
    raw_entries: list[dict[str, Any]] = []
    current_title = ""

    for page_no, table in tables:
        for row in table:
            cells = _compact_cells(row)
            if not cells or _is_header_row(cells) or _is_total_row(cells):
                continue

            if len(cells) == 1 and cells[0].isupper() and not re.search(
                r"^(S-?\d|D-|SLTA|SMA|SMK|PROFESI|DOKTER)", cells[0]
            ):
                continue

            if layout == "kemenkop":
                if _is_row_number(cells[0]) and len(cells) >= 9:
                    current_title = cells[1]
                    raw_entries.append({
                        "title": current_title,
                        "location": cells[2],
                        "edu": cells[3],
                        "umum": parse_int_id(cells[4]),
                        "cum": parse_int_id(cells[5]),
                        "dis": parse_int_id(cells[6]),
                        "papua": parse_int_id(cells[7]),
                        "total": parse_int_id(cells[8]),
                        "page": page_no,
                    })
                    continue
                if len(cells) == 7 and current_title and ("|" in cells[0] or "kementerian" in cells[0].lower()):
                    raw_entries.append({
                        "title": current_title,
                        "location": cells[0],
                        "edu": cells[1],
                        "umum": parse_int_id(cells[2]),
                        "cum": parse_int_id(cells[3]),
                        "dis": parse_int_id(cells[4]),
                        "papua": parse_int_id(cells[5]),
                        "total": parse_int_id(cells[6]),
                        "page": page_no,
                    })
                    continue

            if _is_row_number(cells[0]):
                if layout == "kemenkum" and len(cells) >= 9:
                    raw_entries.append({
                        "title": cells[1],
                        "edu": cells[2],
                        "location": cells[3],
                        "umum": parse_int_id(cells[4]),
                        "cum": parse_int_id(cells[5]),
                        "dis": parse_int_id(cells[6]),
                        "papua": parse_int_id(cells[7]),
                        "total": parse_int_id(cells[8]),
                        "page": page_no,
                    })
                    continue
                if layout == "kemenham" and len(cells) >= 9:
                    raw_entries.append({
                        "title": cells[1],
                        "edu": cells[2],
                        "umum": parse_int_id(cells[3]),
                        "dis": parse_int_id(cells[4]),
                        "cum": parse_int_id(cells[5]),
                        "papua": parse_int_id(cells[6]),
                        "total": parse_int_id(cells[7]),
                        "location": cells[8],
                        "page": page_no,
                    })
                    continue
                if layout == "ma" and len(cells) >= 8:
                    title_clean = re.sub(r"\s*\((?:S-?1|D-?III|SLTA[^)]*)\)$", "", cells[1], flags=re.I)
                    loc = None
                    if "peradilan umum" in title_clean.lower():
                        loc = "Peradilan Umum"
                    elif "peradilan agama" in title_clean.lower():
                        loc = "Peradilan Agama"
                    elif "tata usaha negara" in title_clean.lower():
                        loc = "Peradilan Tata Usaha Negara"
                    raw_entries.append({
                        "title": title_clean,
                        "location": loc,
                        "edu": cells[3],
                        "umum": parse_int_id(cells[4]),
                        "cum": 0,
                        "dis": parse_int_id(cells[5]),
                        "papua": parse_int_id(cells[6]),
                        "total": parse_int_id(cells[7]),
                        "page": page_no,
                    })
                    continue
                if layout == "kejaksaan" and len(cells) >= 8:
                    raw_entries.append({
                        "title": cells[1],
                        "location": None,
                        "edu": cells[2],
                        "umum": parse_int_id(cells[3]),
                        "cum": parse_int_id(cells[4]),
                        "dis": parse_int_id(cells[5]),
                        "papua": parse_int_id(cells[6]),
                        "total": parse_int_id(cells[7]),
                        "page": page_no,
                    })
                    continue
                if layout == "bpk" and len(cells) >= 7:
                    title_clean = re.sub(
                        r"^(?:Jabatan\s+Fungsional\s*\(JF\)|Jabatan\s+Pelaksana\s*\(JP\)|JF|JP)\s+",
                        "",
                        cells[1],
                        flags=re.I,
                    ).strip()
                    raw_entries.append({
                        "title": title_clean,
                        "location": None,
                        "edu": cells[2],
                        "umum": parse_int_id(cells[3]),
                        "cum": 0,
                        "papua": parse_int_id(cells[4]),
                        "dis": parse_int_id(cells[5]),
                        "total": parse_int_id(cells[6]),
                        "page": page_no,
                    })
                    continue
                if layout == "bssn" and len(cells) >= 8:
                    raw_entries.append({
                        "title": cells[1],
                        "edu": cells[2],
                        "location": cells[4],
                        "umum": parse_int_id(cells[5]),
                        "cum": 0,
                        "dis": parse_int_id(cells[6]),
                        "papua": 0,
                        "total": parse_int_id(cells[7]),
                        "page": page_no,
                    })
                    continue

            if raw_entries and len(cells) <= 2:
                extra = " ".join(cells)
                if not re.match(r"^(?:a\.n\.|jakarta|mengetahui|ketua|sekretaris|nip\.|\d+$)", extra, re.I):
                    raw_entries[-1]["edu"] = (raw_entries[-1]["edu"] + "\n" + extra).strip()

    used_ids: set[str] = set()
    formations: list[dict[str, Any]] = []
    for entry in raw_entries:
        allocs = make_allocations(
            umum=entry.get("umum", 0),
            cum_laude=entry.get("cum", 0),
            disabilitas=entry.get("dis", 0),
            papua=entry.get("papua", 0),
        )
        formations.append(
            _build_formation(
                agency_id=agency_id,
                title=entry["title"],
                location=entry.get("location"),
                raw_edu=entry.get("edu", ""),
                allocations=allocs,
                total=entry.get("total"),
                source=source_url,
                section=section,
                page=entry.get("page"),
                checked_at=checked_at,
                used_ids=used_ids,
                placement_note=entry.get("note"),
            )
        )
    return formations


def _infer_doc_category(doc: dict[str, Any]) -> str:
    if doc.get("category"):
        return str(doc["category"])
    label = clean_ws(doc.get("label")).lower()
    url_low = clean_ws(doc.get("url")).lower()
    combo = f"{label} {url_low}"
    if any(k in combo for k in ("lamaran", "pernyataan", "formulir", "format", "template", "drh", "disabilitas", "papua")):
        return "format_surat"
    if any(k in combo for k in ("rincian", "formasi", "penempatan", "alokasi", "kebutuhan", "lampiran i", "lampiran ii")):
        return "formasi"
    if "pengumuman" in combo or "seleksi" in combo or "rekrutmen" in combo or "pelaksanaan" in combo or "pengadaan cpns" in combo:
        return "pengumuman"
    return "lainnya"


def _merge_pdf_doc_sections(docs: list[dict[str, Any]], pages_text: list[str], pdf_url: str) -> list[dict[str, Any]]:
    normalized = [{**d, "category": _infer_doc_category(d)} for d in docs]
    existing_cats = {d["category"] for d in normalized}
    for extra in detect_pdf_doc_sections(pages_text, pdf_url):
        if extra.get("category") not in existing_cats:
            normalized.append(extra)
            existing_cats.add(extra.get("category"))
    return normalized


def _build_agency_payload(
    spec: AgencySpec,
    *,
    status: str,
    quota: int | None,
    source: str,
    checked_at: str,
    docs: list[dict[str, Any]],
    selection: dict[str, Any] | None,
    education_note: str | None = None,
    fetch_note: str | None = None,
) -> dict[str, Any]:
    categorized_docs = [{**d, "category": _infer_doc_category(d)} for d in docs]
    obj: dict[str, Any] = {
        "id": spec.id,
        "name": spec.name,
        "short": spec.short,
        "group": spec.group,
        "url": spec.url,
        "quota": quota,
        "checkedAt": checked_at,
        "year": 2026,
        "status": status,
        "source": source,
        "docs": categorized_docs,
        "selection": selection,
    }
    if education_note:
        obj["educationNote"] = education_note
    if fetch_note:
        obj["lastFetchNote"] = fetch_note
    return obj


async def _extract_kemenkum(spec: AgencySpec, checked_at: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    page = await _fetch_http(spec.url)
    pdf_href = None
    for a in page.css("a"):
        href = a.attrib.get("href", "")
        if "/download/" in href or href.lower().endswith(".pdf"):
            pdf_href = urljoin(spec.url, href)
            break
    pdf_url = pdf_href or spec.source
    pdf_bytes, cached_res = await _try_reuse_cached_pdf_agency(pdf_url, checked_at)
    if cached_res is not None:
        return cached_res
    assert pdf_bytes is not None
    pages_text = extract_pdf_pages_text(pdf_bytes)
    tables = extract_pdf_tables(pdf_bytes, start_page=12)
    formations = _parse_table_with_layout(
        tables,
        agency_id=spec.id,
        source_url=pdf_url,
        section="Lampiran rincian kebutuhan",
        checked_at=checked_at,
        layout="kemenkum",
    )
    total_quota = sum(f["total"] or 0 for f in formations) or None
    selection = detect_selection_from_pages(pages_text)
    docs = [
        {"label": "Pengumuman pengadaan CPNS 2026", "url": pdf_url, "format": "PDF"},
        {"label": "Rincian formasi", "url": pdf_url, "format": "PDF", "page": 12},
        {
            "label": "Surat lamaran dan pernyataan",
            "url": "https://sscasn.bkn.go.id/",
            "format": "Portal",
            "note": "Ikuti ketentuan dokumen gabungan di pengumuman, halaman 4.",
        },
    ]
    agency = _build_agency_payload(
        spec,
        status="published",
        quota=total_quota,
        source=pdf_url,
        checked_at=checked_at,
        docs=docs,
        selection=selection,
        education_note=extract_ipk_note(pages_text),
        fetch_note=f"Diekstrak via Scrapling AsyncFetcher + PyMuPDF ({len(pages_text)} halaman).",
    )
    return agency, formations


async def _extract_bpk(spec: AgencySpec, checked_at: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    page = await _fetch_http(spec.url)
    docs: list[dict[str, Any]] = []
    pdf_url = spec.source
    for a in page.css("a"):
        href = urljoin(spec.url, a.attrib.get("href", ""))
        label = clean_ws(" ".join(a.css("::text").getall()))
        if not href.startswith("https://") or "wp-content/uploads" not in href:
            continue
        if href.lower().endswith(".pdf"):
            pdf_url = href
            docs.append({"label": "Pengumuman pengadaan CPNS 2026", "url": href, "format": "PDF"})
            docs.append({
                "label": "Lampiran rincian penempatan",
                "url": href,
                "format": "PDF",
                "note": "Lihat Lampiran 1 dan Lampiran 2 pengumuman.",
            })
        elif href.lower().endswith(".docx"):
            nice = re.sub(r"DOCX.*$", "", label).strip() or "Formulir pelamar CPNS BPK"
            docs.append({"label": nice.replace("-", " "), "url": href, "format": "DOCX"})
    docs.append({
        "label": "Surat lamaran dan pernyataan dari SSCASN",
        "url": "https://sscasn.bkn.go.id/",
        "format": "Portal",
        "note": "Dokumen dihasilkan dari laman SSCASN. Lihat ketentuan pada Lampiran 4 pengumuman.",
    })
    pdf_bytes, cached_res = await _try_reuse_cached_pdf_agency(pdf_url, checked_at)
    if cached_res is not None:
        return cached_res
    assert pdf_bytes is not None
    pages_text = extract_pdf_pages_text(pdf_bytes)
    tables = extract_pdf_tables(pdf_bytes, start_page=1, end_page=3)
    formations = _parse_table_with_layout(
        tables,
        agency_id=spec.id,
        source_url=pdf_url,
        section="Rekapitulasi jabatan (Lampiran rincian per regional di Lampiran 1 & 2)",
        checked_at=checked_at,
        layout="bpk",
    )
    if not any("pemeriksa ahli pertama" in f["title"].lower() for f in formations):
        p1 = pages_text[0] if pages_text else ""
        m = re.search(r"1\.\s+JF\s+Pemeriksa\s+Ahli\s+Pertama.*?(\d+)\s+(\d+|-)\s+(\d+|-)\s+(\d+)", p1, re.S | re.I)
        if m:
            umum = parse_int_id(m.group(1))
            papua = parse_int_id(m.group(2))
            dis = parse_int_id(m.group(3))
            tot = parse_int_id(m.group(4))
            formations.insert(
                0,
                {
                    "id": "bpk-pemeriksa-ahli-pertama",
                    "agencyId": spec.id,
                    "title": "Pemeriksa Ahli Pertama",
                    "location": "Kantor Pusat dan Perwakilan (Regional)",
                    "qualifications": parse_qualifications(
                        "S-1 Akuntansi | D-IV Akuntansi Sektor Publik | S-1 Hukum | S-1 Ilmu Ekonomi | S-1 Manajemen | S-1 Teknik Lingkungan | S-1 Sistem Informasi | S-1 Teknik Komputer | S-1 Teknik Sipil | S-1 Teknik Industri"
                    ),
                    "allocations": make_allocations(umum=umum, disabilitas=dis, papua=papua),
                    "total": tot,
                    "year": 2026,
                    "checkedAt": checked_at,
                    "source": pdf_url,
                    "section": "Daftar kebutuhan jabatan",
                    "page": 1,
                    "origin": "official",
                },
            )
    total_quota = sum(f["total"] or 0 for f in formations) or None
    selection = detect_selection_from_pages(pages_text)
    agency = _build_agency_payload(
        spec,
        status="published",
        quota=total_quota,
        source=pdf_url,
        checked_at=checked_at,
        docs=docs,
        selection=selection,
        education_note=extract_ipk_note(pages_text),
        fetch_note=f"Diekstrak via Scrapling AsyncFetcher + PyMuPDF ({len(pages_text)} halaman).",
    )
    return agency, formations


async def _extract_kemenham(spec: AgencySpec, checked_at: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    page = await _fetch_http(spec.url)
    pdf_url = spec.source
    for a in page.css("a"):
        href = a.attrib.get("href", "")
        if ".pdf" in href.lower() and "2026" in href:
            pdf_url = urljoin(spec.url, href)
            break
    pdf_bytes, cached_res = await _try_reuse_cached_pdf_agency(pdf_url, checked_at)
    if cached_res is not None:
        return cached_res
    assert pdf_bytes is not None
    pages_text = extract_pdf_pages_text(pdf_bytes)
    tables = extract_pdf_tables(pdf_bytes, start_page=12)
    formations = _parse_table_with_layout(
        tables,
        agency_id=spec.id,
        source_url=pdf_url,
        section="Lampiran I",
        checked_at=checked_at,
        layout="kemenham",
    )
    total_quota = sum(f["total"] or 0 for f in formations) or None
    selection = detect_selection_from_pages(pages_text)
    docs = _merge_pdf_doc_sections(
        [
            {"label": "Pengumuman pengadaan CPNS 2026", "url": pdf_url, "format": "PDF"},
            {"label": "Rincian formasi", "url": pdf_url, "format": "PDF", "page": 12},
        ],
        pages_text,
        pdf_url,
    )
    agency = _build_agency_payload(
        spec,
        status="published",
        quota=total_quota,
        source=pdf_url,
        checked_at=checked_at,
        docs=docs,
        selection=selection,
        education_note=extract_ipk_note(pages_text),
        fetch_note=f"Diekstrak via Scrapling AsyncFetcher + PyMuPDF ({len(pages_text)} halaman).",
    )
    return agency, formations


async def _extract_ma(spec: AgencySpec, checked_at: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    page = await _fetch_http(spec.url)
    pdf_url = spec.source
    for a in page.css("a"):
        href = a.attrib.get("href", "")
        if "mahkamahagung.go.id" in href and "/media/" in href:
            pdf_url = urljoin(spec.url, href)
            break
    pdf_bytes: bytes
    try:
        cand_bytes, cached_res = await _try_reuse_cached_pdf_agency(pdf_url, checked_at)
        if cached_res is not None:
            return cached_res
        if cand_bytes is None or cand_bytes[:4] != b"%PDF":
            pdf_url = spec.source
            cand_bytes, cached_res = await _try_reuse_cached_pdf_agency(pdf_url, checked_at)
            if cached_res is not None:
                return cached_res
        assert cand_bytes is not None
        pdf_bytes = cand_bytes
    except SourceFetchError:
        pdf_url = spec.source
        cand_bytes, cached_res = await _try_reuse_cached_pdf_agency(pdf_url, checked_at)
        if cached_res is not None:
            return cached_res
        assert cand_bytes is not None
        pdf_bytes = cand_bytes

    pages_text = extract_pdf_pages_text(pdf_bytes)
    tables = extract_pdf_tables(pdf_bytes, start_page=2, end_page=6)
    formations = _parse_table_with_layout(
        tables,
        agency_id=spec.id,
        source_url=pdf_url,
        section="Bagian II",
        checked_at=checked_at,
        layout="ma",
    )
    total_quota = sum(f["total"] or 0 for f in formations) or None
    selection = detect_selection_from_pages(pages_text)
    docs = [
        {"label": "Pengumuman pengadaan CPNS 2026", "url": pdf_url, "format": "PDF"},
        {"label": "Rincian formasi", "url": pdf_url, "format": "PDF", "page": 2},
        {"label": "Ketentuan surat lamaran dan pernyataan", "url": pdf_url, "format": "PDF", "page": 10},
    ]
    agency = _build_agency_payload(
        spec,
        status="published",
        quota=total_quota,
        source=pdf_url,
        checked_at=checked_at,
        docs=docs,
        selection=selection,
        education_note=extract_ipk_note(pages_text),
        fetch_note=f"Diekstrak via Scrapling AsyncFetcher + PyMuPDF ({len(pages_text)} halaman).",
    )
    return agency, formations


async def _extract_kejaksaan(spec: AgencySpec, checked_at: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    page = await _fetch_http(spec.url)
    pdf_url = spec.source
    extra_docs: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    for a in page.css("a"):
        href = urljoin(spec.url, a.attrib.get("href", ""))
        label = clean_ws(" ".join(a.css("::text").getall()))
        if href.lower().endswith(".pdf") and "2026" in href and "pengumuman" in href.lower():
            pdf_url = href
        elif ("mysimkari" in href or "template" in href.lower()) and href.startswith("https://") and href not in seen_urls:
            seen_urls.add(href)
            fmt = "DOCX" if href.lower().endswith((".doc", ".docx")) else "PDF"
            extra_docs.append({"label": label or "Template Surat Pernyataan", "url": href, "format": fmt})

    pdf_bytes, cached_res = await _try_reuse_cached_pdf_agency(pdf_url, checked_at)
    if cached_res is not None:
        return cached_res
    assert pdf_bytes is not None
    pages_text = extract_pdf_pages_text(pdf_bytes)
    tables = extract_pdf_tables(pdf_bytes, start_page=1, end_page=4)
    formations = _parse_table_with_layout(
        tables,
        agency_id=spec.id,
        source_url=pdf_url,
        section="Bagian I",
        checked_at=checked_at,
        layout="kejaksaan",
    )
    total_quota = sum(f["total"] or 0 for f in formations) or None
    selection = detect_selection_from_pages(pages_text)
    docs = [
        {"label": "Pengumuman pengadaan CPNS 2026", "url": pdf_url, "format": "PDF"},
        {"label": "Rincian formasi", "url": pdf_url, "format": "PDF", "page": 1},
        *extra_docs[:4],
    ]
    agency = _build_agency_payload(
        spec,
        status="published",
        quota=total_quota,
        source=pdf_url,
        checked_at=checked_at,
        docs=docs,
        selection=selection,
        education_note=extract_ipk_note(pages_text),
        fetch_note=f"Diekstrak via Scrapling AsyncFetcher + PyMuPDF ({len(pages_text)} halaman).",
    )
    return agency, formations


async def _extract_kemenkop(spec: AgencySpec, checked_at: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    page = await _fetch_http(spec.url)
    pdf_url = spec.source
    docx_url = None
    for a in page.css("a"):
        href = clean_ws(a.attrib.get("href", "")).replace("%20", "")
        if "berkas.kop.go.id" in href and ".pdf" in href.lower():
            pdf_url = href
        elif "berkas.kop.go.id" in href and ".docx" in href.lower():
            docx_url = href
    pdf_bytes, cached_res = await _try_reuse_cached_pdf_agency(pdf_url, checked_at)
    if cached_res is not None:
        return cached_res
    assert pdf_bytes is not None
    pages_text = extract_pdf_pages_text(pdf_bytes)
    tables = extract_pdf_tables(pdf_bytes, start_page=9, end_page=53)
    formations = _parse_table_with_layout(
        tables,
        agency_id=spec.id,
        source_url=pdf_url,
        section="Lampiran I",
        checked_at=checked_at,
        layout="kemenkop",
    )
    total_quota = sum(f["total"] or 0 for f in formations) or None
    selection = detect_selection_from_pages(pages_text)
    docs = [
        {"label": "Pengumuman pengadaan CPNS 2026", "url": pdf_url, "format": "PDF"},
        {"label": "Lampiran rincian penempatan", "url": pdf_url, "format": "PDF", "page": 9},
    ]
    if docx_url:
        docs.append({"label": "Template surat lamaran", "url": docx_url, "format": "DOCX"})
    agency = _build_agency_payload(
        spec,
        status="published",
        quota=total_quota,
        source=pdf_url,
        checked_at=checked_at,
        docs=docs,
        selection=selection,
        education_note=extract_ipk_note(pages_text),
        fetch_note=f"Diekstrak via Scrapling AsyncFetcher + PyMuPDF ({len(pages_text)} halaman).",
    )
    return agency, formations


async def _extract_kemenhut(spec: AgencySpec, checked_at: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    formasi_data, peng_resp = await asyncio.gather(
        _fetch_json_api("https://casn.kehutanan.go.id/assets/data/formasi-cpns.json"),
        _fetch_http("https://casn.kehutanan.go.id/assets/js/pengumuman.js", timeout=25),
    )
    peng_text = peng_resp.body.decode("utf-8", "replace")

    docs: list[dict[str, Any]] = [
        {"label": "Portal penerimaan CASN Kemenhut 2026", "url": spec.url, "format": "Portal"},
    ]
    peng_pdf_url: str | None = None
    for m in re.finditer(r'"label"\s*:\s*"([^"]+)"\s*,\s*"url"\s*:\s*"([^"]+)"', peng_text):
        label, link = m.group(1), m.group(2)
        if link.startswith("https://"):
            docs.append({"label": label, "url": link, "format": "PDF (Drive)"})
            low_lbl = label.lower()
            if peng_pdf_url is None and "pengumuman" in low_lbl and "lampiran" not in low_lbl:
                peng_pdf_url = link

    used_ids: set[str] = set()
    formations: list[dict[str, Any]] = []
    for row in formasi_data.get("perFormasiJabatan", []):
        title = clean_ws(row.get("namaJabatan"))
        if not title:
            continue
        allocs = make_allocations(
            umum=parse_int_id(row.get("umum")),
            disabilitas=parse_int_id(row.get("disabilitas")),
            papua=parse_int_id(row.get("putraPutriPapua")),
        )
        total = parse_int_id(row.get("jumlah"))
        formations.append(
            _build_formation(
                agency_id=spec.id,
                title=title,
                location=None,
                raw_edu="",
                allocations=allocs,
                total=total,
                source="https://casn.kehutanan.go.id/assets/data/formasi-cpns.json",
                section=f"Formasi per jabatan ({row.get('jenisJabatan', 'CPNS')})",
                page=None,
                checked_at=checked_at,
                used_ids=used_ids,
                placement_note="Rekapitulasi resmi per jabatan dari API JSON CASN Kemenhut. Rincian kualifikasi pendidikan per unit tersedia pada lampiran pengumuman.",
            )
        )

    total_quota = sum(f["total"] or 0 for f in formations) or None
    selection: dict[str, Any] = {
        "skd": "CAT BKN",
        "skb": "CAT dan non-CAT",
        "additional": True,
        "mode": "cat_non_cat",
        "note": "Timeline portal mencantumkan SKB dengan CAT dan SKB Non-CAT.",
    }
    education_note: str | None = None
    primary_source = peng_pdf_url or spec.source

    if peng_pdf_url:
        ctx = _AGENCY_SOURCE_CTX.get()
        prev_enrich = ctx.get("prev_enrich") if ctx else None
        pdf_bytes, _, not_mod = await _fetch_pdf_conditional(peng_pdf_url, timeout=60.0)
        if (
            not_mod
            and ctx is not None
            and prev_enrich
            and ctx.get("prev_parser_version") == _PARSER_VERSION
            and prev_enrich.get("pdf_urls") == [peng_pdf_url]
            and prev_enrich.get("selection")
        ):
            selection = dict(prev_enrich["selection"])
            education_note = prev_enrich.get("education_note")
        else:
            if pdf_bytes is None and not_mod:
                pdf_bytes = await _download_pdf_bytes(peng_pdf_url, timeout=60.0)
            if pdf_bytes:
                peng_pages = await asyncio.to_thread(
                    extract_pdf_pages_text,
                    pdf_bytes,
                    max_scan_pages=18,
                    max_ocr_pages=18,
                )
                detected = detect_selection_from_pages(peng_pages)
                if detected.get("mode") != "pending":
                    selection = detected
                    if selection.get("skd") is None:
                        selection["skd"] = "CAT BKN"
                education_note = extract_requirements_summary(peng_pages)
        if ctx is not None:
            ctx["enrich"] = {
                "pdf_urls": [peng_pdf_url],
                "docs": docs,
                "selection": selection,
                "education_note": education_note,
                "primary_pdf_url": peng_pdf_url,
                "total_pages": 18,
                "has_formations": bool(formations),
            }

    agency = _build_agency_payload(
        spec,
        status="published",
        quota=total_quota,
        source=primary_source,
        checked_at=checked_at,
        docs=docs,
        selection=selection,
        education_note=education_note,
        fetch_note=f"Diekstrak dari JSON resmi & pengumuman Kemenhut ({len(formations)} jabatan).",
    )
    return agency, formations


async def _extract_bssn(spec: AgencySpec, checked_at: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    page = await _fetch_http(spec.url)
    pdf_url = spec.source
    for a in page.css("a"):
        href = a.attrib.get("href", "")
        if ".pdf" in href.lower() and "2026" in href:
            pdf_url = urljoin(spec.url, href)
            break
    pdf_bytes, cached_res = await _try_reuse_cached_pdf_agency(pdf_url, checked_at)
    if cached_res is not None:
        return cached_res
    assert pdf_bytes is not None
    pages_text = extract_pdf_pages_text(pdf_bytes)
    tables = extract_pdf_tables(pdf_bytes, start_page=12, end_page=13)
    formations = _parse_table_with_layout(
        tables,
        agency_id=spec.id,
        source_url=pdf_url,
        section="Lampiran kebutuhan formasi",
        checked_at=checked_at,
        layout="bssn",
    )
    total_quota = sum(f["total"] or 0 for f in formations) or None
    selection = detect_selection_from_pages(pages_text)
    docs = [
        {"label": "Pengumuman pengadaan CPNS BSSN 2026", "url": pdf_url, "format": "PDF"},
        {"label": "Format dokumen lamaran BSSN (kode: CPNSBSSN2026)", "url": "https://s.id/FormatCPNSBSSN2026", "format": "Portal"},
    ]
    agency = _build_agency_payload(
        spec,
        status="published",
        quota=total_quota,
        source=pdf_url,
        checked_at=checked_at,
        docs=docs,
        selection=selection,
        education_note=extract_ipk_note(pages_text),
        fetch_note=f"Diekstrak via Scrapling AsyncFetcher + PyMuPDF ({len(pages_text)} halaman).",
    )
    return agency, formations


async def _extract_bpkp(spec: AgencySpec, checked_at: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    cms_base = "https://storage-sdm.bpkp.go.id/rekrutmen/cms-public"
    manifest = await _fetch_json_api(f"{cms_base}/manifest.json")
    domains = manifest.get("domains", {})

    async def get_domain(name: str) -> dict[str, Any]:
        path = (domains.get(name) or {}).get("path")
        if not path:
            return {}
        return await _fetch_json_api(f"{cms_base}{path}")

    peng_json, formasi_json = await asyncio.gather(get_domain("pengumuman"), get_domain("formasi"))
    docs: list[dict[str, Any]] = []
    main_pdf_url = spec.url
    for item in peng_json.get("data", {}).get("cpns-2026", []):
        att = (item.get("attachments") or [{}])[0].get("url")
        if att:
            full = f"{cms_base}{att}" if att.startswith("/") else att
            if item.get("urutan") == 1:
                main_pdf_url = full
            docs.append({"label": item.get("judul") or "Dokumen BPKP", "url": full, "format": "PDF"})

    selection: dict[str, Any] = {"skd": "CAT BKN", "skb": None, "additional": None}
    edu_note: str | None = None
    pages_count = 0
    if main_pdf_url.endswith(".pdf"):
        pdf_bytes = await _fetch_binary_httpx(main_pdf_url)
        pages_text = extract_pdf_pages_text(pdf_bytes)
        pages_count = len(pages_text)
        selection = detect_selection_from_pages(pages_text)
        edu_note = extract_ipk_note(pages_text)

    used_ids: set[str] = set()
    formations: list[dict[str, Any]] = []
    raw_items = formasi_json.get("data", {}).get("cpns-2026", [])
    # Group BPKP JSON entries by (nama_formasi, kualifikasi_pendidikan) across jenis_formasi
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for row in raw_items:
        title = clean_ws(row.get("nama_formasi"))
        if not title:
            continue
        edu = clean_ws(row.get("kualifikasi_pendidikan"))
        key = (title.lower(), edu.lower())
        entry = grouped.setdefault(key, {"title": title, "edu": edu, "umum": 0, "cum": 0, "dis": 0, "papua": 0, "total": 0})
        qty = parse_int_id(row.get("jumlah_formasi") or row.get("jumlah") or row.get("kuota"))
        j = clean_ws(row.get("jenis_formasi")).lower()
        if "disabilitas" in j:
            entry["dis"] += qty
        elif "papua" in j:
            entry["papua"] += qty
        elif "cum" in j or "terbaik" in j:
            entry["cum"] += qty
        else:
            entry["umum"] += qty
        entry["total"] += qty

    for entry in grouped.values():
        if entry["total"] <= 0:
            continue
        allocs = make_allocations(entry["umum"], entry["cum"], entry["dis"], entry["papua"])
        formations.append(
            _build_formation(
                agency_id=spec.id,
                title=entry["title"],
                location="Badan Pengawasan Keuangan dan Pembangunan",
                raw_edu=entry["edu"],
                allocations=allocs,
                total=entry["total"],
                source=main_pdf_url,
                section="CMS JSON resmi & Lampiran I BPKP",
                page=None,
                checked_at=checked_at,
                used_ids=used_ids,
            )
        )

    total_quota = sum(f["total"] or 0 for f in formations) or 2007
    agency = _build_agency_payload(
        spec,
        status="published",
        quota=total_quota,
        source=main_pdf_url,
        checked_at=checked_at,
        docs=docs or [{"label": "Portal Rekrutmen CPNS BPKP 2026", "url": spec.url, "format": "Portal"}],
        selection=selection,
        education_note=edu_note,
        fetch_note=f"Diekstrak dari API JSON resmi BPKP ({len(docs)} dokumen) & PDF ({pages_count} halaman).",
    )
    return agency, formations


async def _extract_kkp(spec: AgencySpec, checked_at: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    listing = await _fetch_http(spec.url)
    article_url = None
    for a in listing.css("a"):
        href = urljoin(spec.url, a.attrib.get("href", ""))
        if "pengadaan-pegawai-negeri-sipil" in href and "2026" in href:
            article_url = href
            break

    docs: list[dict[str, Any]] = [{"label": "Portal Pengumuman SDMAO KKP", "url": spec.url, "format": "Portal"}]
    pdf_download_url = spec.source
    if article_url:
        docs.insert(0, {"label": "Pengumuman Pengadaan PNS KKP TA 2026", "url": article_url, "format": "Portal"})
        art = await _fetch_http(article_url)
        for a in art.css("article a, main a, .post-content a, p a"):
            href = clean_ws(a.attrib.get("href", ""))
            if "portal-repo.kkp.go.id" in href:
                share_url = href.rstrip("/")
                pdf_download_url = share_url + "/download" if not share_url.endswith("/download") else share_url
                docs.insert(0, {"label": "Pengumuman & Rincian Formasi CPNS KKP TA 2026", "url": pdf_download_url, "format": "PDF"})
                break

    pdf_bytes = await _fetch_binary_httpx(pdf_download_url, timeout=60.0)
    pages_text = extract_pdf_pages_text(pdf_bytes)
    selection = detect_selection_from_pages(pages_text[:12])
    edu_note = extract_ipk_note(pages_text[:12])

    tables = extract_pdf_tables(pdf_bytes, start_page=13)
    grouped: dict[tuple[str, str, str], dict[str, Any]] = {}
    current_title = ""
    for page_no, tbl in tables:
        page_upper = pages_text[page_no - 1].upper() if 0 < page_no <= len(pages_text) else ""
        is_special_section = len(tbl[0]) < 9 if tbl and tbl[0] else False
        if "PUTRA/PUTRI PAPUA" in page_upper:
            special_type = "Putra/Putri Papua"
        elif "DISABILITAS" in page_upper and is_special_section:
            special_type = "Penyandang disabilitas"
        elif "LULUSAN TERBAIK" in page_upper or "CUMLAUDE" in page_upper:
            special_type = "Lulusan terbaik"
        else:
            special_type = "Kebutuhan khusus"

        for row in tbl:
            if not row or len(row) < 5:
                continue
            head = clean_ws(row[0]).lower()
            raw_title = clean_ws(row[1])
            if head == "no" or head == "no." or "nama jabatan" in raw_title.lower():
                continue
            if _is_total_row([clean_ws(c) for c in row if c]):
                continue
            if raw_title:
                current_title = raw_title
            if not current_title:
                continue

            raw_edu = clean_ws(row[2])
            qty = parse_int_id(row[3])
            location = clean_ws(row[4]) or "Kementerian Kelautan dan Perikanan"
            if qty <= 0 or not raw_edu:
                continue

            alloc_type = "Umum" if len(row) >= 9 else special_type
            key = (current_title.lower(), location.lower(), raw_edu.lower())
            entry = grouped.get(key)
            if entry is None:
                entry = {
                    "title": current_title,
                    "location": location,
                    "edu": raw_edu,
                    "allocs": {},
                    "total": 0,
                    "page": page_no,
                }
                grouped[key] = entry
            entry["allocs"][alloc_type] = entry["allocs"].get(alloc_type, 0) + qty
            entry["total"] += qty

    used_ids: set[str] = set()
    formations: list[dict[str, Any]] = []
    for entry in grouped.values():
        allocs = [{"type": k, "quota": v} for k, v in entry["allocs"].items() if v > 0]
        formations.append(
            _build_formation(
                agency_id=spec.id,
                title=entry["title"],
                location=entry["location"],
                raw_edu=entry["edu"],
                allocations=allocs,
                total=entry["total"],
                source=pdf_download_url,
                section="Lampiran I & III Pengumuman B.1389/SJ/KP.310/XI/2026",
                page=entry["page"],
                checked_at=checked_at,
                used_ids=used_ids,
            )
        )

    docs = _merge_pdf_doc_sections(docs, pages_text[:12], pdf_download_url)
    total_quota = sum(f["total"] or 0 for f in formations) or None
    agency = _build_agency_payload(
        spec,
        status="published",
        quota=total_quota,
        source=pdf_download_url,
        checked_at=checked_at,
        docs=docs,
        selection=selection,
        education_note=edu_note,
        fetch_note=f"Diekstrak via Scrapling AsyncFetcher + PyMuPDF ({len(pages_text)} halaman, {len(formations)} rincian formasi resmi).",
    )
    return agency, formations


_EXCLUDE_LINK_KEYWORDS = (
    "jpt pratama",
    "jptm",
    "pimpinan tinggi",
    "jasa lainnya",
    "tenaga pendukung",
    "ban-pt",
    "mutasi pegawai",
    "taruna",
    "sekdin",
    "sekolah kedinasan",
    "poltekpin",
    "spmb",
    "kabar duka",
    "hoax",
    "hoaks",
    "sumpah pemuda",
    "haornas",
    "beasiswa",
    "basket",
    "lhkpn",
    "lakip",
    "dipa",
    "badan layanan umum",
)

_STRONG_CPNS_KEYWORDS = (
    "cpns",
    "calon pegawai negeri sipil",
    "calon pns",
    "pengadaan pegawai negeri sipil",
    "rekrutmen pegawai negeri sipil",
    "penerimaan pegawai negeri sipil",
    "lowongan cpns",
    "seleksi cpns",
)

_MODERATE_CASN_KEYWORDS = (
    "casn",
    "seleksi pengadaan",
    "pengumuman",
    "formasi",
    "unduhan",
    "kelengkapan",
    "dokumen",
    "lamaran",
    "pernyataan",
    "lampiran",
    "persyaratan",
)

_NON_CPNS_TAHAPAN_HOSTS = (
    "ppsr.bkn.go.id",
    "sscasn.bkn.go.id",
    "sekdin.",
    "catar.",
    "spmb.",
    "sipencatar.",
    "spcp.ipdn.",
    "ptb.",
)


def _extract_clean_text(node: Any) -> str:
    """Extract visible text from a Scrapling node while ignoring script/style/noscript tags."""
    try:
        parts = node.xpath(".//text()[not(ancestor::script) and not(ancestor::style) and not(ancestor::noscript)]").getall()
        if parts:
            return clean_ws(" ".join(parts))
    except Exception:
        pass
    raw = clean_ws(" ".join(node.css("::text").getall()))
    return re.sub(r"\(\(\)\s*=>\s*\{.*?\}\)\(\);?", "", raw).strip()


def _gdrive_file_id(url: str) -> str | None:
    if "drive.google.com" not in url.lower() and "docs.google.com" not in url.lower():
        return None
    m = re.search(r"/file/d/([A-Za-z0-9_-]{15,})", url)
    if m:
        return m.group(1)
    m = re.search(r"[?&]id=([A-Za-z0-9_-]{15,})", url)
    if m and "/folders/" not in url:
        return m.group(1)
    return None


def _gdrive_folder_id(url: str) -> str | None:
    if "drive.google.com" not in url.lower():
        return None
    m = re.search(r"/drive/(?:u/\d+/)?folders/([A-Za-z0-9_-]{15,})", url)
    return m.group(1) if m else None


def _get_cached_tahapan_urls(agency_id: str) -> list[str]:
    """Return official non-SSCASN announcement URLs from cached SSCASN tahapan payload."""
    global _TAHAPAN_MEM_CACHE
    payload: dict[str, Any] | None = None
    now = time.time()
    if _TAHAPAN_MEM_CACHE[0] is not None and (now - _TAHAPAN_MEM_CACHE[1]) < 60:
        payload = _TAHAPAN_MEM_CACHE[0]
    else:
        try:
            payload, _, _ = load_cache_entry("sscasn_tahapan")
            if isinstance(payload, dict):
                _TAHAPAN_MEM_CACHE = (payload, now)
        except Exception:
            return []
    if not isinstance(payload, dict):
        return []
    urls: list[str] = []
    seen: set[str] = set()
    for item in payload.get("data", []):
        ev = (item.get("event_nama") or "").lower()
        if "sekolah kedinasan" in ev or "sekdin" in ev or "pppk" in ev:
            continue
        if "nasional" not in ev and "cpns" not in ev and item.get("jenis_pengadaan_id") != 5:
            continue
        spec = resolve_sscasn_agency(item.get("rekrutmen_instansi_nama", ""))
        if not spec or spec.id != agency_id:
            continue
        for st in item.get("rekrutmen_tahapan") or []:
            link = clean_ws(st.get("link"))
            if not link.startswith("https://") or link in seen:
                continue
            low = link.lower()
            if any(bad in low for bad in _NON_CPNS_TAHAPAN_HOSTS):
                continue
            seen.add(link)
            urls.append(link)
    return urls


async def _download_pdf_bytes_with_meta(
    url: str, *, timeout: float = 60.0
) -> tuple[bytes | None, dict[str, Any]]:
    """Download a PDF file (including Google Drive share links and confirm pages) along with HTTP headers metadata."""
    fid = _gdrive_file_id(url)
    dl_url = f"https://drive.google.com/uc?export=download&id={fid}" if fid else url

    async def _download_via_httpx(verify_ctx: ssl.SSLContext | bool = True) -> tuple[bytes | None, dict[str, Any]]:
        async with httpx.AsyncClient(
            http2=True,
            timeout=timeout,
            follow_redirects=True,
            verify=verify_ctx,
        ) as client:
            resp = await client.get(dl_url)
            if resp.status_code >= 400:
                return None, {}
            data = resp.content
            meta: dict[str, Any] = {}
            if resp.headers.get("etag"):
                meta["etag"] = resp.headers["etag"]
            if resp.headers.get("last-modified"):
                meta["last_modified"] = resp.headers["last-modified"]
            if data[:4] == b"%PDF":
                meta["sha256"] = hashlib.sha256(data).hexdigest()
                return data, meta
            if fid and b"<!DOCTYPE html" in data[:300].lower():
                html = data.decode("utf-8", "replace")
                m = re.search(r'href="([^"]*export=download[^"]*confirm=[^"]+)"', html)
                if m:
                    confirm_url = m.group(1).replace("&amp;", "&")
                    if confirm_url.startswith("/"):
                        confirm_url = f"https://drive.google.com{confirm_url}"
                    r2 = await client.get(confirm_url)
                    if r2.status_code < 400 and r2.content[:4] == b"%PDF":
                        return r2.content, {"sha256": hashlib.sha256(r2.content).hexdigest()}
                m_uuid = re.search(r'name="uuid"\s+value="([^"]+)"', html)
                m_conf = re.search(r'name="confirm"\s+value="([^"]+)"', html)
                if m_uuid:
                    conf_val = m_conf.group(1) if m_conf else "t"
                    r2 = await client.get(
                        f"https://drive.usercontent.google.com/download?id={fid}&export=download&confirm={conf_val}&uuid={m_uuid.group(1)}"
                    )
                    if r2.status_code < 400 and r2.content[:4] == b"%PDF":
                        return r2.content, {"sha256": hashlib.sha256(r2.content).hexdigest()}
            return None, {}

    try:
        return await _download_via_httpx(True)
    except Exception as exc:
        if _is_missing_issuer_ssl_error(exc):
            ca_bundle = await asyncio.to_thread(_resolve_aia_ca_bundle, dl_url)
            if ca_bundle:
                try:
                    ssl_ctx = ssl.create_default_context(cafile=ca_bundle)
                    return await _download_via_httpx(ssl_ctx)
                except Exception:
                    pass
        try:
            resp = await _fetch_http(dl_url, timeout=int(timeout))
            if resp.body[:4] == b"%PDF":
                meta = {"sha256": hashlib.sha256(resp.body).hexdigest()}
                hdrs = getattr(resp, "headers", None) or {}
                if hdrs.get("etag"):
                    meta["etag"] = hdrs["etag"]
                if hdrs.get("last-modified"):
                    meta["last_modified"] = hdrs["last-modified"]
                return resp.body, meta
            return None, {}
        except Exception:
            return None, {}


async def _download_pdf_bytes(url: str, *, timeout: float = 60.0) -> bytes | None:
    """Download a PDF file (including Google Drive share links and confirm pages)."""
    data, _ = await _download_pdf_bytes_with_meta(url, timeout=timeout)
    return data


async def _fetch_pdf_conditional(
    url: str, *, timeout: float = 60.0
) -> tuple[bytes | None, dict[str, Any], bool]:
    """
    Fetch PDF bytes using ETag / Last-Modified conditional GET and SHA-256 comparison
    against the cached agency_source context. Returns (pdf_bytes, resource_meta, not_modified).
    """
    ctx = _AGENCY_SOURCE_CTX.get()
    prev_meta = (ctx.get("prev_resources") or {}).get(url) if ctx else None
    if prev_meta and (prev_meta.get("etag") or prev_meta.get("last_modified")) and not _gdrive_file_id(url):
        cond_headers: dict[str, str] = {}
        if prev_meta.get("etag"):
            cond_headers["If-None-Match"] = prev_meta["etag"]
        if prev_meta.get("last_modified"):
            cond_headers["If-Modified-Since"] = prev_meta["last_modified"]
        async def _cond_get(verify_ctx: ssl.SSLContext | bool = True) -> tuple[bytes | None, dict[str, Any], bool] | None:
            async with httpx.AsyncClient(
                http2=True,
                timeout=timeout,
                follow_redirects=True,
                verify=verify_ctx,
            ) as client:
                resp = await client.get(url, headers=cond_headers)
                if resp.status_code == 304:
                    if ctx is not None:
                        ctx["new_resources"][url] = dict(prev_meta)
                    return None, dict(prev_meta), True
                if resp.status_code < 400 and resp.content[:4] == b"%PDF":
                    meta: dict[str, Any] = {"sha256": hashlib.sha256(resp.content).hexdigest()}
                    if resp.headers.get("etag"):
                        meta["etag"] = resp.headers["etag"]
                    if resp.headers.get("last-modified"):
                        meta["last_modified"] = resp.headers["last-modified"]
                    if ctx is not None:
                        ctx["new_resources"][url] = meta
                    unchanged = prev_meta.get("sha256") == meta["sha256"]
                    return resp.content, meta, unchanged
            return None

        try:
            res = await _cond_get(True)
            if res is not None:
                return res
        except Exception as exc:
            if _is_missing_issuer_ssl_error(exc):
                ca_bundle = await asyncio.to_thread(_resolve_aia_ca_bundle, url)
                if ca_bundle:
                    try:
                        res = await _cond_get(ssl.create_default_context(cafile=ca_bundle))
                        if res is not None:
                            return res
                    except Exception:
                        pass

    data, meta = await _download_pdf_bytes_with_meta(url, timeout=timeout)

    if data and ctx is not None:
        ctx["new_resources"][url] = meta
    unchanged = bool(data and prev_meta and prev_meta.get("sha256") == meta.get("sha256"))
    return data, meta, unchanged


async def _try_reuse_cached_pdf_agency(
    pdf_url: str,
    checked_at: str,
) -> tuple[bytes | None, tuple[dict[str, Any], list[dict[str, Any]]] | None]:
    """
    For direct-PDF extractors: fetch PDF conditionally and reuse cached agency + formations
    if the PDF is unchanged (HTTP 304 or matching SHA-256).
    """
    pdf_bytes, _, not_modified = await _fetch_pdf_conditional(pdf_url, timeout=60.0)
    ctx = _AGENCY_SOURCE_CTX.get()
    if (
        not_modified
        and ctx
        and ctx.get("prev_agency")
        and ctx.get("prev_parser_version") == _PARSER_VERSION
    ):
        prev_agency = dict(ctx["prev_agency"])
        prev_formations = ctx.get("prev_formations") or []
        has_formations = bool(ctx.get("prev_has_formations"))
        if prev_agency.get("source") == pdf_url and (not has_formations or prev_formations):
            prev_agency["checkedAt"] = checked_at
            prev_agency["lastFetchNote"] = "Sumber resmi tidak berubah sejak pemeriksaan terakhir; pemindaian ulang PDF dilewati."
            ctx["reused_cache"] = True
            return None, (prev_agency, prev_formations)

    if pdf_bytes is None:
        resp = await _fetch_http(pdf_url, timeout=60)
        pdf_bytes = resp.body
        if ctx is not None and pdf_bytes[:4] == b"%PDF":
            ctx["new_resources"][pdf_url] = {"sha256": hashlib.sha256(pdf_bytes).hexdigest()}
    return pdf_bytes, None


def _clean_drive_label(raw: str) -> str:
    text = re.sub(r"^(?:PDF|Word|Dokumen|Folder)\s+", "", clean_ws(raw), flags=re.I)
    text = re.sub(r"\s+Dibagikan\s+\d+.*$", "", text, flags=re.I)
    text = re.sub(r"\s+Download$", "", text, flags=re.I)
    return text.strip() or "Dokumen CPNS 2026"


async def _resolve_gdrive_folder(folder_id: str, *, depth: int = 0) -> list[dict[str, Any]]:
    """Resolve public Google Drive folder entries (including 1 level of subfolder) via Scrapling."""
    folder_url = f"https://drive.google.com/drive/folders/{folder_id}"
    try:
        resp = await _fetch_http(folder_url, timeout=25)
    except SourceFetchError:
        return []

    seen_ids: set[str] = set()
    docs: list[dict[str, Any]] = []
    subfolders: list[str] = []

    for el in resp.css("[data-id]"):
        did = clean_ws(el.attrib.get("data-id", ""))
        if not did or did == "_gd" or len(did) < 15 or did in seen_ids:
            continue
        raw_text = _extract_clean_text(el)
        if not raw_text:
            continue
        seen_ids.add(did)
        label = _clean_drive_label(raw_text)
        low_raw = raw_text.lower()
        tooltip_low = " ".join(el.css("[data-tooltip]::attr(data-tooltip), [aria-label]::attr(aria-label)").getall()).lower()
        is_folder = "shared folder" in tooltip_low or (
            "folder" in tooltip_low and "pdf" not in low_raw and ".doc" not in low_raw
        )
        is_explicit_file = (
            not is_folder
            and (
                "pdf" in low_raw
                or ".doc" in low_raw
                or label.lower().endswith((".pdf", ".doc", ".docx"))
            )
        )
        if not is_explicit_file and depth == 0:
            subfolders.append(did)
        else:
            fmt = "DOCX" if ".doc" in label.lower() else "PDF (Drive)"
            docs.append({
                "label": label,
                "url": f"https://drive.google.com/file/d/{did}/view?usp=sharing",
                "format": fmt,
            })

    if not docs and subfolders and depth == 0:
        for sub_id in subfolders[:3]:
            docs.extend(await _resolve_gdrive_folder(sub_id, depth=1))
    return docs[:12]


def _classify_cpns_link(
    label: str,
    full_url: str,
    *,
    page_has_2026: bool,
    base_host: str,
    in_cpns_context: bool = False,
) -> tuple[str | None, int]:
    """
    Score and classify an anchor URL as 'doc', 'gdrive_folder', or 'subpage' for CPNS 2026.
    Filters out non-CPNS notices (JPT Pratama, BAN-PT, Sekdin, etc.) and old years.
    """
    combo = f"{label} {full_url}".lower()
    if any(old in combo for old in ("2020", "2021", "2022", "2023", "2024", "2025")) and "2026" not in combo:
        return None, 0

    has_strong_cpns = any(k in combo for k in _STRONG_CPNS_KEYWORDS)
    if any(bad in combo for bad in _EXCLUDE_LINK_KEYWORDS) and not has_strong_cpns:
        return None, 0

    lower_url = full_url.lower()
    if any(lower_url.endswith(ext) for ext in (".jpg", ".jpeg", ".png", ".webp", ".svg", ".css", ".js", ".zip", ".rar")):
        return None, 0

    if _gdrive_folder_id(full_url):
        if has_strong_cpns or in_cpns_context or ("2026" in combo or page_has_2026):
            return "gdrive_folder", 90
        return None, 0

    is_doc_file = (
        lower_url.endswith((".pdf", ".doc", ".docx", ".xls", ".xlsx"))
        or _gdrive_file_id(full_url) is not None
        or "/download" in lower_url
        or "/berkas/" in lower_url
    )
    has_moderate = any(k in combo for k in _MODERATE_CASN_KEYWORDS)
    has_2026 = "2026" in combo or page_has_2026 or in_cpns_context

    score = 0
    if has_strong_cpns:
        score += 60
    elif has_moderate:
        score += 20
    if "2026" in combo:
        score += 30
    if "pengumuman" in combo:
        score += 15
    if any(k in combo for k in ("formasi", "rincian", "lampiran")):
        score += 10
    if any(k in combo for k in ("lamaran", "pernyataan", "format", "template", "drh")):
        score += 8

    if is_doc_file:
        if (has_strong_cpns or (has_moderate and (in_cpns_context or "2026" in combo))) and has_2026:
            return "doc", score + 20
        return None, 0

    # HTML subpage candidate (same host or agency domain)
    link_host = urlparse(full_url).netloc.lower()
    same_domain = link_host == base_host or link_host.endswith("." + base_host.lstrip("www.")) or base_host.lstrip("www.") in link_host
    is_casn_portal = base_host.startswith(("casn.", "e-casn.", "rekrutmen.", "rekrutmen-asn.", "pengumuman-cpns"))
    if same_domain and (
        has_strong_cpns
        or ((in_cpns_context or (is_casn_portal and page_has_2026)) and any(p in lower_url for p in ("/pengumuman", "/unduhan", "/dok", "/formasi", "/tahapan")))
        or (any(p in lower_url for p in ("/pengumuman/detail", "/news/pengumuman/")) and has_strong_cpns)
    ):
        return "subpage", score
    return None, 0


def _rank_pdf_docs(docs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Order PDF documents so primary official announcements are parsed first."""
    scored: list[tuple[int, dict[str, Any]]] = []
    for doc in docs:
        url = doc.get("url", "")
        fmt = (doc.get("format") or "").upper()
        if "DOCX" in fmt or url.lower().endswith((".doc", ".docx", ".xls", ".xlsx")):
            continue
        if not (url.lower().endswith(".pdf") or "PDF" in fmt or _gdrive_file_id(url) or "/download" in url.lower() or "DokumenPengumuman" in url):
            continue
        combo = f"{doc.get('label', '')} {url}".lower()
        score = 0
        if any(k in combo for k in ("pengumuman", "pelaksanaan seleksi", "pembukaan seleksi", "rekrutmen")):
            score += 50
        if "cpns" in combo or "calon pegawai negeri sipil" in combo:
            score += 30
        if "2026" in combo:
            score += 20
        if any(k in combo for k in ("lampiran i", "rincian", "formasi", "kebutuhan")):
            score += 15
        if any(k in combo for k in ("pernyataan", "lamaran", "drh", "jadwal", "kepmenpan", "permenpan", "deskripsi tugas")):
            score -= 35
        if any(k in combo for k in ("perubahan", "penyesuaian", "ralat", "kualdik")):
            score -= 20
        scored.append((score, doc))
    scored.sort(key=lambda item: -item[0])
    return [doc for _, doc in scored]


def _is_regulation_ref_doc(doc: dict[str, Any]) -> bool:
    combo = f"{doc.get('label', '')} {doc.get('url', '')}".lower()
    return any(k in combo for k in ("kepmenpan", "permenpan", "keputusan menteri pendayagunaan aparatur"))


def _is_selection_rule_doc(doc: dict[str, Any]) -> bool:
    """Exclude national decrees, schedules, templates, and job descriptions from selection-stage detection."""
    combo = f"{doc.get('label', '')} {doc.get('url', '')}".lower()
    if _is_regulation_ref_doc(doc) or "peraturan menteri" in combo or "s-instansi-jadwal" in combo:
        return False
    if any(k in combo for k in ("pernyataan", "lamaran", "drh", "deskripsi tugas", "jadwal seleksi", "jadwal pelaksanaan")):
        return "pengumuman" in combo and "lampiran" not in combo
    return True


def _has_agency_selection_outline(pages: list[str]) -> bool:
    """True when an agency announcement defines SKD and SKB stages and cites ministerial mechanism rules."""
    joined = clean_ws(" ".join(pages[:25])).lower()
    has_skd = "seleksi kompetensi dasar" in joined or bool(re.search(r"\bskd\b", joined))
    has_skb = "seleksi kompetensi bidang" in joined or bool(re.search(r"\bskb\b", joined))
    cites_reg = bool(
        re.search(
            r"keputusan\s+menteri\s+pendayagunaan\s+aparatur|kepmenpan|peraturan\s+menteri\s+pendayagunaan\s+aparatur",
            joined,
        )
    )
    return has_skd and has_skb and cites_reg


def _detect_selection_from_pdf_docs(
    pdf_docs_pages: list[tuple[dict[str, Any], list[str]]],
    primary_pdf_url: str | None,
    html_text: str = "",
) -> dict[str, Any]:
    """Detect selection stages per rule-bearing PDF instead of concatenating unrelated documents."""
    rule_docs = [(doc, pages) for doc, pages in pdf_docs_pages if _is_selection_rule_doc(doc)]
    reg_docs = [(doc, pages) for doc, pages in pdf_docs_pages if _is_regulation_ref_doc(doc)]
    candidates = rule_docs or ([] if reg_docs else pdf_docs_pages)

    best: dict[str, Any] = {"skd": "CAT BKN" if pdf_docs_pages else None, "skb": None, "additional": None, "mode": "pending"}
    for doc, pages in candidates:
        res = detect_selection_from_pages(pages[:30] if len(pages) > 40 else pages)
        if res.get("skd") and best.get("skd") is None:
            best["skd"] = res["skd"]
        if res.get("mode") != "pending":
            if doc.get("url") != primary_pdf_url:
                res.pop("page", None)
            if res.get("skd") is None:
                res["skd"] = "CAT BKN"
            return res

    if html_text:
        html_sel = detect_selection_from_pages([html_text])
        if html_sel.get("mode") != "pending":
            html_sel.pop("page", None)
            if html_sel.get("skd") is None:
                html_sel["skd"] = "CAT BKN"
            return html_sel

    if reg_docs and any(_has_agency_selection_outline(pages) for _, pages in rule_docs):
        for _, pages in reg_docs:
            reg_res = detect_selection_from_pages(pages[:30] if len(pages) > 40 else pages)
            if reg_res.get("mode") == "full_cat":
                reg_res.pop("page", None)
                reg_res["skd"] = reg_res.get("skd") or "CAT BKN"
                reg_res["note"] = (
                    "Pengumuman resmi instansi dan dokumen regulasi acuan pada portal resmi "
                    "mencantumkan SKD dan SKB berbasis CAT BKN tanpa ketentuan SKB non-CAT."
                )
                return reg_res
    return best


def _build_dynamic_formations(
    raw_entries: list[dict[str, Any]],
    *,
    agency_id: str,
    source_url: str,
    section: str,
    checked_at: str,
) -> list[dict[str, Any]]:
    used_ids: set[str] = set()
    formations: list[dict[str, Any]] = []
    for entry in raw_entries:
        allocs = make_allocations(
            umum=entry.get("umum", 0),
            cum_laude=entry.get("cum", 0),
            disabilitas=entry.get("dis", 0),
            papua=entry.get("papua", 0),
            kalimantan=entry.get("kalimantan", 0),
        )
        formations.append(
            _build_formation(
                agency_id=agency_id,
                title=entry["title"],
                location=entry.get("location"),
                raw_edu=entry.get("edu", ""),
                allocations=allocs,
                total=entry.get("total"),
                source=source_url,
                section=section,
                page=entry.get("page"),
                checked_at=checked_at,
                used_ids=used_ids,
                placement_note=entry.get("note"),
            )
        )
    return formations


async def _enrich_from_pdfs(
    spec: AgencySpec,
    docs: list[dict[str, Any]],
    checked_at: str,
    *,
    html_text: str = "",
) -> tuple[list[dict[str, Any]], dict[str, Any], str | None, list[dict[str, Any]], str | None, int]:
    """
    Download top CPNS PDF documents and dynamically extract selection stages,
    candidate requirements, PDF section links, and formation tables.
    """
    pdf_candidates = _rank_pdf_docs(docs)[:3]
    ctx = _AGENCY_SOURCE_CTX.get()
    prev_enrich = ctx.get("prev_enrich") if ctx else None
    prev_formations = ctx.get("prev_formations") or [] if ctx else []
    candidate_urls = [d["url"] for d in pdf_candidates]

    fetched_pdfs = await asyncio.gather(
        *(_fetch_pdf_conditional(u, timeout=60.0) for u in candidate_urls)
    )
    if (
        ctx is not None
        and prev_enrich
        and ctx.get("prev_parser_version") == _PARSER_VERSION
        and candidate_urls
        and prev_enrich.get("pdf_urls") == candidate_urls
        and all(not_mod for _, _, not_mod in fetched_pdfs)
        and (not prev_enrich.get("has_formations") or prev_formations)
    ):
        ctx["reused_cache"] = True
        return (
            prev_enrich["docs"],
            prev_enrich["selection"],
            prev_enrich.get("education_note"),
            prev_formations,
            prev_enrich.get("primary_pdf_url"),
            int(prev_enrich.get("total_pages") or 0),
        )

    all_pages_text: list[str] = []
    pdf_docs_pages: list[tuple[dict[str, Any], list[str]]] = []
    primary_pdf_url: str | None = None
    primary_pages: list[str] = []
    formations: list[dict[str, Any]] = []
    unavailable_pdfs = False

    for doc, (pdf_bytes, _, not_mod) in zip(pdf_candidates, fetched_pdfs):
        pdf_url = doc["url"]
        if pdf_bytes is None and not_mod:
            pdf_bytes = await _download_pdf_bytes(pdf_url, timeout=60.0)
        if not pdf_bytes:
            unavailable_pdfs = True
            continue
        pages_text = await asyncio.to_thread(extract_pdf_pages_text, pdf_bytes)
        if not pages_text:
            unavailable_pdfs = True
            continue
        if primary_pdf_url is None:
            primary_pdf_url = pdf_url
            primary_pages = pages_text
        pdf_docs_pages.append((doc, pages_text))
        all_pages_text.extend(pages_text)

        if not formations:
            summary_pages, detail_pages = select_formation_table_pages(pages_text, max_pages=28)
            raw_entries: list[dict[str, Any]] = []
            if summary_pages:
                tables = await asyncio.to_thread(extract_pdf_tables_for_pages, pdf_bytes, summary_pages)
                raw_entries = await asyncio.to_thread(parse_dynamic_formation_tables, tables, pages_text)
                if raw_entries:
                    found_pages = {pno for pno, _ in tables}
                    missing_summary = [p for p in summary_pages if p not in found_pages]
                    if missing_summary and tables:
                        from .parsers import _infer_leaf_columns
                        inferred_roles = _infer_leaf_columns(tables[0][1][:4])
                        extra_entries = parse_summary_pages_text_fallback(pages_text, missing_summary, inferred_roles)
                        if extra_entries:
                            raw_entries.extend(extra_entries)
            if not raw_entries and detail_pages:
                tables = await asyncio.to_thread(extract_pdf_tables_for_pages, pdf_bytes, detail_pages)
                raw_entries = await asyncio.to_thread(parse_dynamic_formation_tables, tables, pages_text)

            if raw_entries:
                formations = _build_dynamic_formations(
                    raw_entries,
                    agency_id=spec.id,
                    source_url=pdf_url,
                    section="Pengumuman resmi & lampiran rincian formasi",
                    checked_at=checked_at,
                )

    if unavailable_pdfs and not formations:
        raise SourceFetchError("Lampiran formasi belum dapat dibaca.")

    if primary_pdf_url and primary_pages:
        docs = _merge_pdf_doc_sections(docs, primary_pages, primary_pdf_url)
    else:
        docs = [{**d, "category": _infer_doc_category(d)} for d in docs]

    selection = (
        _detect_selection_from_pdf_docs(pdf_docs_pages, primary_pdf_url, html_text=html_text)
        if pdf_docs_pages
        else {"skd": "CAT BKN", "skb": None, "additional": None, "mode": "pending"}
    )
    if selection.get("skd") is None and all_pages_text:
        selection["skd"] = "CAT BKN"
    rule_pages = [p for doc, pages in pdf_docs_pages if _is_selection_rule_doc(doc) for p in pages] or all_pages_text
    education_note = extract_requirements_summary(rule_pages, html_text=html_text)
    if ctx is not None and candidate_urls:
        ctx["enrich"] = {
            "pdf_urls": candidate_urls,
            "docs": docs,
            "selection": selection,
            "education_note": education_note,
            "primary_pdf_url": primary_pdf_url,
            "total_pages": len(all_pages_text),
            "has_formations": bool(formations),
        }
    return docs, selection, education_note, formations, primary_pdf_url, len(all_pages_text)


async def _extract_kemenkeu_api(spec: AgencySpec, checked_at: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    payload = await _fetch_json_api(spec.source)
    items = payload.get("data") or []
    docs: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        title = clean_ws(
            item.get("Judul")
            or item.get("judul")
            or item.get("Nama")
            or item.get("nama")
            or item.get("Title")
            or item.get("title")
            or "Pengumuman CPNS Kemenkeu 2026"
        )
        doc_id = item.get("Id") or item.get("id")
        fallback_url = (
            f"https://rekrutmen.kemenkeu.go.id/api/Pengumuman/DokumenPengumuman/{doc_id}" if doc_id else spec.url
        )
        supplied_url = item.get("Url") or item.get("url")
        try:
            url = urljoin(spec.source, supplied_url) if isinstance(supplied_url, str) else fallback_url
            parsed_url = urlparse(url)
            if parsed_url.scheme != "https" or not parsed_url.hostname:
                url = fallback_url
        except ValueError:
            url = fallback_url
        low_title = title.lower()
        if "2026" in low_title and ("cpns" in low_title or "calon pegawai negeri sipil" in low_title):
            docs.append({"label": title, "url": url, "format": "Portal" if url == spec.url else "PDF", "category": "pengumuman"})

    if docs:
        enriched_docs, selection, education_note, formations, primary_pdf, total_pages = await _enrich_from_pdfs(
            spec, docs, checked_at
        )
        total_quota = sum(f["total"] or 0 for f in formations) or None
        fetch_note = (
            f"Diekstrak dari API resmi Kemenkeu ({len(enriched_docs)} dokumen, {total_pages} halaman, {len(formations)} rincian formasi)."
            if total_pages > 0
            else f"Ditemukan {len(enriched_docs)} pengumuman CPNS 2026 dari API resmi Kemenkeu."
        )
        return (
            _build_agency_payload(
                spec,
                status="published",
                quota=total_quota,
                source=primary_pdf or docs[0]["url"],
                checked_at=checked_at,
                docs=enriched_docs,
                selection=selection,
                education_note=education_note,
                fetch_note=fetch_note,
            ),
            formations,
        )

    return (
        _build_agency_payload(
            spec,
            status="pending",
            quota=None,
            source=spec.url,
            checked_at=checked_at,
            docs=[],
            selection=None,
            fetch_note="API resmi Kemenkeu (api/Pengumuman) aktif dan belum menampilkan pengumuman CPNS 2026.",
        ),
        [],
    )


def _detect_waiting_hint(page_text: str) -> str:
    low = page_text.lower()
    if re.search(
        r"\b(?:situs|website|situsweb|portal|server|sistem)\s+(?:ini\s+)?(?:sedang\s+)?(?:dalam\s+)?(?:perbaikan|pemeliharaan|maintenance)\b|\bunder\s+maintenance\b",
        low,
    ) or (len(low) < 400 and ("perbaikan" in low or "maintenance" in low)):
        return "Portal instansi sedang dalam pemeliharaan; rincian CPNS 2026 masih ditunggu."
    if re.search(r"\b(?:segera\s+(?:dibuka|hadir|diumumkan)|belum\s+ada\s+pengumuman|coming\s+soon)\b", low):
        return "Portal instansi menyatakan pengumuman CPNS 2026 segera hadir / belum diterbitkan."
    return "Rincian pengadaan CPNS 2026 belum dipublikasikan di kanal resmi."


async def _extract_generic_portal(spec: AgencySpec, checked_at: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    tahapan_urls = await asyncio.to_thread(_get_cached_tahapan_urls, spec.id)
    page_text = ""
    primary_resp = None
    fetch_error: SourceFetchError | None = None

    try:
        primary_resp = await (
            _fetch_browser(spec.url)
            if spec.use_browser
            else _fetch_http(spec.url, timeout=18)
        )
        page_text = _extract_clean_text(primary_resp)
        # Fallback to browser rendering if static HTML looks like an empty JS SPA shell
        if len(page_text) < 120 and not primary_resp.css("a") and not spec.use_browser:
            try:
                browser_resp = await _fetch_browser(spec.url, wait_ms=2500)
                browser_text = _extract_clean_text(browser_resp)
                if len(browser_text) > len(page_text):
                    primary_resp = browser_resp
                    page_text = browser_text
            except Exception:
                pass
    except SourceFetchError as exc:
        fetch_error = exc

    if primary_resp is None and not tahapan_urls:
        raise fetch_error or SourceFetchError(f"Gagal mengakses {spec.url}")

    docs: list[dict[str, Any]] = []
    seen_doc_urls: set[str] = set()
    seen_pages: set[str] = {spec.url}
    subpages_to_crawl: list[tuple[int, str, str]] = []
    gdrive_folders: list[str] = []
    seen_folders: set[str] = set()
    html_snippets: list[str] = []

    def _nice_doc_label(raw_label: str, url: str) -> str:
        lbl = clean_ws(raw_label)
        if lbl and lbl.lower() not in {"unduh", "download", "unduh pdf", "unduh berkas", "unduh format doc", "lihat", "klik disini", "di sini"}:
            return lbl
        fname = unquote(urlparse(url).path.rsplit("/", 1)[-1])
        fname = re.sub(r"\.(?:pdf|docx?|xlsx?)$", "", fname, flags=re.I)
        fname = re.sub(r"^\d+[-_.\s]+", "", fname)
        fname = re.sub(r"[-_]+signed$", "", fname, flags=re.I)
        fname = clean_ws(fname.replace("-", " ").replace("_", " "))
        return fname or lbl or "Dokumen Pengumuman CPNS 2026"

    def _add_doc(label: str, url: str, fmt: str, *, category: str | None = None) -> None:
        if url in seen_doc_urls:
            return
        seen_doc_urls.add(url)
        item: dict[str, Any] = {"label": _nice_doc_label(label, url), "url": url, "format": fmt}
        if category:
            item["category"] = category
        docs.append(item)

    def _scan_response(resp: Any, base_url: str, *, in_cpns_context: bool = False) -> None:
        txt = _extract_clean_text(resp)
        page_has_2026 = "2026" in txt
        if in_cpns_context and txt:
            article_txt = _extract_clean_text(resp.css("main, article, .content, .post-content")[0]) if resp.css("main, article, .content, .post-content") else txt
            html_snippets.append(article_txt[:4000])
        base_host = urlparse(base_url).netloc.lower()

        for a in resp.css("a"):
            href = clean_ws(a.attrib.get("href", ""))
            if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
                continue
            full_url = urljoin(base_url, href)
            if not full_url.startswith("https://"):
                continue
            label = _extract_clean_text(a)
            kind, score = _classify_cpns_link(
                label,
                full_url,
                page_has_2026=page_has_2026,
                base_host=base_host,
                in_cpns_context=in_cpns_context,
            )
            if kind == "doc":
                lower_url = full_url.lower()
                fmt = (
                    "DOCX"
                    if lower_url.endswith((".doc", ".docx"))
                    else ("PDF (Drive)" if _gdrive_file_id(full_url) else "PDF")
                )
                _add_doc(label, full_url, fmt)
            elif kind == "gdrive_folder":
                fid = _gdrive_folder_id(full_url)
                if fid and fid not in seen_folders:
                    seen_folders.add(fid)
                    gdrive_folders.append(fid)
            elif kind == "subpage" and full_url not in seen_pages:
                seen_pages.add(full_url)
                subpages_to_crawl.append((score, full_url, label))

        # Discover same-host CPNS PDF URLs embedded in SPA/Livewire JSON attributes (e.g., Kemenkes .rpd)
        raw_html = (getattr(resp, "body", b"") or b"").decode("utf-8", "replace")
        if raw_html and (".pdf" in raw_html.lower()):
            unescaped = raw_html.replace("&quot;", '"').replace("\\/", "/")
            seen_basenames = {urlparse(u).path.rsplit("/", 1)[-1].lower() for u in seen_doc_urls}
            for pdf_url in re.findall(r'https://[^\s"\'<>\\]+\.pdf(?:\?[^\s"\'<>\\]+)?', unescaped, re.I):
                if pdf_url in seen_doc_urls:
                    continue
                if urlparse(pdf_url).netloc.lower() != base_host:
                    continue
                bname = urlparse(pdf_url).path.rsplit("/", 1)[-1].lower()
                if bname in seen_basenames:
                    continue
                kind, _ = _classify_cpns_link(
                    bname,
                    pdf_url,
                    page_has_2026=page_has_2026,
                    base_host=base_host,
                    in_cpns_context=in_cpns_context,
                )
                if kind == "doc":
                    seen_basenames.add(bname)
                    _add_doc("", pdf_url, "PDF")

    if primary_resp is not None:
        _scan_response(primary_resp, spec.url, in_cpns_context=False)

    # Seed discovery with official announcement / Drive folder links from SSCASN tahapan
    announcement_pages: list[tuple[str, str]] = []
    for t_url in tahapan_urls:
        fid = _gdrive_folder_id(t_url)
        if fid:
            if fid not in seen_folders:
                seen_folders.add(fid)
                gdrive_folders.append(fid)
        elif _gdrive_file_id(t_url) or t_url.lower().endswith((".pdf", ".doc", ".docx")):
            _add_doc(f"Pengumuman Pengadaan CPNS {spec.short} 2026", t_url, "PDF (Drive)" if _gdrive_file_id(t_url) else "PDF", category="pengumuman")
        elif t_url not in seen_pages:
            seen_pages.add(t_url)
            subpages_to_crawl.append((100, t_url, f"Pengumuman CPNS {spec.short} 2026"))

    # Crawl top CPNS announcement/download subpages (up to 6 pages, depth <= 2)
    crawled = 0
    subpages_to_crawl.sort(key=lambda item: -item[0])
    queue = list(subpages_to_crawl[:6])
    sem = asyncio.Semaphore(4)

    async def _fetch_sub(url: str):
        async with sem:
            try:
                return await _fetch_http(url, timeout=18)
            except Exception:
                return None

    while queue and crawled < 6:
        batch = queue[: 6 - crawled]
        queue = queue[len(batch) :]
        responses = await asyncio.gather(*(_fetch_sub(u) for _, u, _ in batch))
        for (score, sub_url, sub_label), sub_resp in zip(batch, responses):
            crawled += 1
            if sub_resp is None:
                continue
            sub_txt = _extract_clean_text(sub_resp)
            if any(k in f"{sub_label} {sub_url}".lower() for k in _STRONG_CPNS_KEYWORDS) and (
                "2026" in sub_txt or "2026" in sub_url
            ):
                announcement_pages.append((sub_label or f"Pengumuman CPNS {spec.short} 2026", sub_url))
            before_count = len(subpages_to_crawl)
            _scan_response(sub_resp, sub_url, in_cpns_context=True)
            if len(subpages_to_crawl) > before_count:
                new_items = sorted(subpages_to_crawl[before_count:], key=lambda item: -item[0])
                queue.extend(new_items[:3])

    # Resolve any discovered Google Drive folders
    for folder_id in gdrive_folders[:2]:
        folder_docs = await _resolve_gdrive_folder(folder_id)
        for fd in folder_docs:
            _add_doc(fd["label"], fd["url"], fd["format"])

    # If an HTML CPNS announcement page was found (e.g. BGN/Kemlu) without direct file links, keep it as official portal doc
    if not docs and announcement_pages:
        title, ann_url = announcement_pages[0]
        _add_doc(title, ann_url, "Portal", category="pengumuman")

    if docs:
        combined_html = "\n".join(html_snippets) if html_snippets else page_text
        enriched_docs, selection, education_note, formations, primary_pdf, total_pages = await _enrich_from_pdfs(
            spec,
            docs,
            checked_at,
            html_text=combined_html,
        )
        total_quota = sum(f["total"] or 0 for f in formations) or None
        primary_source = primary_pdf or (announcement_pages[0][1] if announcement_pages else enriched_docs[0]["url"])
        parts = [f"{len(enriched_docs)} dokumen CPNS 2026"]
        if total_pages > 0:
            parts.append(f"{total_pages} halaman PDF diekstrak")
        if formations:
            parts.append(f"{len(formations)} rincian formasi")
        agency = _build_agency_payload(
            spec,
            status="published",
            quota=total_quota,
            source=primary_source,
            checked_at=checked_at,
            docs=enriched_docs,
            selection=selection,
            education_note=education_note,
            fetch_note="Diekstrak otomatis via Scrapling + PyMuPDF (" + ", ".join(parts) + ").",
        )
        return agency, formations

    if not docs and fetch_error is not None:
        raise fetch_error

    waiting_hint = _detect_waiting_hint(page_text)
    agency = _build_agency_payload(
        spec,
        status="pending",
        quota=None,
        source=spec.url,
        checked_at=checked_at,
        docs=[],
        selection=None,
        fetch_note=waiting_hint,
    )
    return agency, []


_BIN_FORMASI_URL = "https://drive.google.com/file/d/1GDM6QraZrU69JPJt1EmR6Q6t02yXVNoO/view"


async def _extract_kemendikdasmen(spec: AgencySpec, checked_at: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    pdf_url = spec.source
    extra_docs: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    try:
        page = await _fetch_http(spec.url, timeout=25)
        for a in page.css("a"):
            href = urljoin(spec.url, clean_ws(a.attrib.get("href", "")))
            label = _extract_clean_text(a)
            low = f"{label} {href}".lower()
            if not href.startswith("https://"):
                continue
            if "casn2026" in low and ".pdf" in low and ("lamp" in low or "pengumuman" in low):
                pdf_url = href
            elif (
                any(k in low for k in ("lamaran", "pernyataan", "persetujuan", "format", "kepdirjen"))
                and (".pdf" in low or ".doc" in low)
                and href not in seen_urls
                and href != pdf_url
            ):
                seen_urls.add(href)
                fmt = "DOCX" if ".doc" in low else "PDF"
                extra_docs.append({"label": label or "Dokumen Tambahan CPNS Kemendikdasmen 2026", "url": href, "format": fmt})
    except SourceFetchError:
        pass

    pdf_bytes, cached_res = await _try_reuse_cached_pdf_agency(pdf_url, checked_at)
    if cached_res is not None:
        return cached_res
    assert pdf_bytes is not None

    pages_text = await asyncio.to_thread(extract_pdf_pages_text, pdf_bytes)
    raw_entries = await asyncio.to_thread(parse_kemendikdasmen_pdf_tables, pdf_bytes)
    formations = _build_dynamic_formations(
        raw_entries,
        agency_id=spec.id,
        source_url=pdf_url,
        section="Lampiran I Pengumuman 26289/B/MDM.A/KP.01.01/2026",
        checked_at=checked_at,
    )
    front_pages = pages_text[:15]
    selection = detect_selection_from_pages(front_pages)
    if selection.get("skd") is None:
        selection["skd"] = "CAT BKN"
    edu_note = extract_requirements_summary(front_pages)
    docs = _merge_pdf_doc_sections(
        [
            {"label": "Pengumuman Pengadaan CPNS Kemendikdasmen TA 2026", "url": pdf_url, "format": "PDF"},
            {"label": "Lampiran I Rincian Kebutuhan Jabatan & Penempatan", "url": pdf_url, "format": "PDF", "page": 16},
            {"label": "Portal CASN Kemendikdasmen 2026", "url": spec.url, "format": "Portal", "category": "lainnya"},
            *extra_docs[:4],
        ],
        pages_text,
        pdf_url,
    )
    total_quota = sum(f["total"] or 0 for f in formations) or None
    agency = _build_agency_payload(
        spec,
        status="published",
        quota=total_quota,
        source=pdf_url,
        checked_at=checked_at,
        docs=docs,
        selection=selection,
        education_note=edu_note,
        fetch_note=f"Diekstrak via Scrapling + PyMuPDF ({len(pages_text)} halaman, {len(formations)} rincian formasi resmi).",
    )
    return agency, formations


async def _extract_bin(spec: AgencySpec, checked_at: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    peng_url = spec.source
    form_url = _BIN_FORMASI_URL
    extra_docs: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    try:
        page = await _fetch_http(spec.url, timeout=8)
        for a in page.css("a"):
            href = urljoin(spec.url, clean_ws(a.attrib.get("href", "")))
            label = _extract_clean_text(a)
            low = f"{label} {href}".lower()
            if not href.startswith("https://"):
                continue
            if ("2026" in low or "cpns" in low) and (_gdrive_file_id(href) or ".pdf" in low or ".doc" in low):
                if any(k in low for k in ("rincian", "formasi", "lampiran")) and "pengumuman" not in low:
                    form_url = href
                elif "pengumuman" in low and ("cpns" in low or "2026" in low):
                    peng_url = href
                elif href not in seen_urls and href not in (peng_url, form_url):
                    seen_urls.add(href)
                    fmt = "DOCX" if ".doc" in low else ("PDF (Drive)" if _gdrive_file_id(href) else "PDF")
                    extra_docs.append({"label": label or "Dokumen CPNS BIN 2026", "url": href, "format": fmt})
    except SourceFetchError:
        pass

    (peng_bytes, _, peng_not_mod), (form_bytes, _, form_not_mod) = await asyncio.gather(
        _fetch_pdf_conditional(peng_url, timeout=60.0),
        _fetch_pdf_conditional(form_url, timeout=60.0),
    )

    ctx = _AGENCY_SOURCE_CTX.get()
    if (
        peng_not_mod
        and form_not_mod
        and ctx
        and ctx.get("prev_agency")
        and ctx.get("prev_parser_version") == _PARSER_VERSION
    ):
        prev_agency = dict(ctx["prev_agency"])
        prev_formations = ctx.get("prev_formations") or []
        has_formations = bool(ctx.get("prev_has_formations"))
        if prev_agency.get("source") == peng_url and (not has_formations or prev_formations):
            prev_agency["checkedAt"] = checked_at
            prev_agency["lastFetchNote"] = "Sumber resmi tidak berubah sejak pemeriksaan terakhir; pemindaian ulang PDF dilewati."
            ctx["reused_cache"] = True
            return prev_agency, prev_formations

    if peng_bytes is None:
        peng_bytes, peng_meta = await _download_pdf_bytes_with_meta(peng_url, timeout=60.0)
        if peng_bytes and ctx is not None:
            ctx["new_resources"][peng_url] = peng_meta
    if form_bytes is None:
        form_bytes, form_meta = await _download_pdf_bytes_with_meta(form_url, timeout=60.0)
        if form_bytes and ctx is not None:
            ctx["new_resources"][form_url] = form_meta

    if not peng_bytes or not form_bytes:
        raise SourceFetchError("Gagal mengunduh dokumen resmi Pengumuman atau Lampiran Formasi CPNS BIN 2026.")

    peng_pages, raw_entries = await asyncio.gather(
        asyncio.to_thread(extract_pdf_pages_text, peng_bytes),
        asyncio.to_thread(parse_bin_pdf_tables, form_bytes),
    )
    formations = _build_dynamic_formations(
        raw_entries,
        agency_id=spec.id,
        source_url=form_url,
        section="Lampiran Pengumuman PENG-01/PANSEL CPNS/XI/2026",
        checked_at=checked_at,
    )
    selection = detect_selection_from_pages(peng_pages)
    if selection.get("skd") is None:
        selection["skd"] = "CAT BKN"
    edu_note = extract_requirements_summary(peng_pages)
    docs = _merge_pdf_doc_sections(
        [
            {
                "label": "Pengumuman Pengadaan CPNS BIN TA 2026 (PENG-01/PANSEL CPNS/XI/2026)",
                "url": peng_url,
                "format": "PDF (Drive)" if _gdrive_file_id(peng_url) else "PDF",
                "category": "pengumuman",
            },
            {
                "label": "Lampiran Rincian Formasi CPNS BIN TA 2026",
                "url": form_url,
                "format": "PDF (Drive)" if _gdrive_file_id(form_url) else "PDF",
                "category": "formasi",
            },
            *extra_docs[:4],
        ],
        peng_pages,
        peng_url,
    )
    total_quota = sum(f["total"] or 0 for f in formations) or None
    agency = _build_agency_payload(
        spec,
        status="published",
        quota=total_quota,
        source=peng_url,
        checked_at=checked_at,
        docs=docs,
        selection=selection,
        education_note=edu_note,
        fetch_note=f"Diekstrak dari dokumen resmi CPNS BIN 2026 ({len(peng_pages)} halaman pengumuman, {len(formations)} rincian formasi).",
    )
    return agency, formations


def extract_kemenimipas_from_pdf(
    spec: AgencySpec,
    pdf_bytes: bytes,
    *,
    source_url: str,
    checked_at: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Parse Kemenimipas TA 2026 CPNS announcement + appendix PDF bytes into agency & formation payloads."""
    pages_text = extract_pdf_pages_text(pdf_bytes)
    table_pages = [
        i
        for i, txt in enumerate(pages_text, start=1)
        if "unit penempatan" in txt.lower() and "alokasi kebutuhan" in txt.lower()
    ]
    if not table_pages:
        table_pages = list(range(1, len(pages_text) + 1))
    formasi_start_page = table_pages[0]

    tables = extract_pdf_tables_for_pages(pdf_bytes, table_pages)
    raw_entries = parse_dynamic_formation_tables(tables, pages_text)
    formations = _build_dynamic_formations(
        raw_entries,
        agency_id=spec.id,
        source_url=source_url,
        section="Lampiran Pengumuman SDM/SA.02.01/19/2026",
        checked_at=checked_at,
    )
    selection = detect_selection_from_pages(pages_text)
    if selection.get("skd") is None:
        selection["skd"] = "CAT BKN"
    edu_note = extract_requirements_summary(pages_text)
    docs = [
        {
            "label": "Pengumuman Seleksi Pengadaan CPNS Kemenimipas TA 2026 (SDM/SA.02.01/19/2026)",
            "url": source_url,
            "format": "PDF",
            "category": "pengumuman",
        },
        {
            "label": "Lampiran Rincian Kebutuhan Jabatan & Kualifikasi Pendidikan",
            "url": source_url,
            "format": "PDF",
            "page": formasi_start_page,
            "category": "formasi",
        },
        {
            "label": "Portal Seleksi CASN Kemenimipas 2026 (Format Surat Pernyataan)",
            "url": spec.url,
            "format": "Portal",
            "category": "format_surat",
            "note": "Format surat pernyataan diunduh pada laman seleksicasn.kemenimipas.go.id (ketentuan hlm. 5–6; jadwal hlm. 13–14).",
        },
    ]
    total_quota = sum(f["total"] or 0 for f in formations) or None
    quota_label = f"{total_quota:,}".replace(",", ".") if total_quota else "0"
    agency = _build_agency_payload(
        spec,
        status="published",
        quota=total_quota,
        source=source_url,
        checked_at=checked_at,
        docs=docs,
        selection=selection,
        education_note=edu_note,
        fetch_note=(
            f"Diekstrak dari dokumen PDF resmi Kemenimipas ({len(pages_text)} halaman, "
            f"{len(formations)} jenis kebutuhan jabatan, total {quota_label} formasi)."
        ),
    )
    return agency, formations


def extract_agency_from_local_pdf(
    agency_id: str,
    pdf_path: str,
    *,
    source_url: str | None = None,
) -> dict[str, Any]:
    """
    Extract official agency metadata, selection stages, and formations from a locally
    downloaded PDF (e.g. when the agency's portal gates automated scraping behind PoW).
    """
    spec = AGENCIES_BY_ID.get(agency_id)
    if spec is None:
        raise KeyError(f"Instansi '{agency_id}' tidak terdaftar.")

    with open(pdf_path, "rb") as handle:
        pdf_bytes = handle.read()
    if pdf_bytes[:4] != b"%PDF":
        raise SourceFetchError(f"Berkas lokal {pdf_path} bukan dokumen PDF yang valid.")

    checked_at = now_wib_date()
    resolved_source = clean_ws(source_url) or spec.source

    if agency_id == "kemenimipas":
        agency_obj, formations = extract_kemenimipas_from_pdf(
            spec,
            pdf_bytes,
            source_url=resolved_source,
            checked_at=checked_at,
        )
    else:
        pages_text = extract_pdf_pages_text(pdf_bytes)
        summary_pages, detail_pages = select_formation_table_pages(pages_text, max_pages=28)
        target_pages = summary_pages or detail_pages or list(range(1, len(pages_text) + 1))
        tables = extract_pdf_tables_for_pages(pdf_bytes, target_pages)
        raw_entries = parse_dynamic_formation_tables(tables, pages_text)
        formations = _build_dynamic_formations(
            raw_entries,
            agency_id=spec.id,
            source_url=resolved_source,
            section="Lampiran dokumen resmi instansi",
            checked_at=checked_at,
        )
        selection = detect_selection_from_pages(pages_text)
        if selection.get("skd") is None and pages_text:
            selection["skd"] = "CAT BKN"
        edu_note = extract_requirements_summary(pages_text)
        docs = _merge_pdf_doc_sections(
            [
                {
                    "label": f"Pengumuman Pengadaan CPNS {spec.short} 2026",
                    "url": resolved_source,
                    "format": "PDF",
                    "category": "pengumuman",
                }
            ],
            pages_text,
            resolved_source,
        )
        total_quota = sum(f["total"] or 0 for f in formations) or None
        agency_obj = _build_agency_payload(
            spec,
            status="published",
            quota=total_quota,
            source=resolved_source,
            checked_at=checked_at,
            docs=docs,
            selection=selection,
            education_note=edu_note,
            fetch_note=f"Diekstrak dari PDF resmi lokal ({len(pages_text)} halaman, {len(formations)} rincian formasi).",
        )

    sha = hashlib.sha256(pdf_bytes).hexdigest()
    source_cache = (
        {
            "strategy": spec.strategy,
            "parser_version": _PARSER_VERSION,
            "checkedAt": checked_at,
            "resources": {resolved_source: {"sha256": sha}},
            "agency": agency_obj,
            "has_formations": bool(formations),
        }
        if db.is_postgres_enabled()
        else None
    )
    return {
        "agency": agency_obj,
        "formations": formations,
        "checkedAt": checked_at,
        "status": agency_obj["status"],
        "unchanged": False,
        "message": agency_obj.get("lastFetchNote") or "Impor PDF lokal selesai.",
        "sourceCache": source_cache,
    }


_KEMENAG_LAMP1_URL = (
    "https://cms2025.kemenag.go.id/storage/files/Lampiran%20I%20Pengumuman%20CPNS%20Tahun%20Anggaran%202026.pdf"
)
_KEMENAG_LAMP2_URL = (
    "https://cms2025.kemenag.go.id/storage/files/Lampiran%20II%20Pengumuman%20CPNS%20Tahun%20Anggaran%202026.pdf"
)


async def _extract_kemenag(spec: AgencySpec, checked_at: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    peng_url = spec.source
    lamp1_url = _KEMENAG_LAMP1_URL
    lamp2_url = _KEMENAG_LAMP2_URL
    extra_docs: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    try:
        # kemenag.go.id Next.js SSR page may return status 500 while embedding full RSC "files" JSON
        resp = await AsyncFetcher.get(spec.url, timeout=20, retries=2, retry_delay=1)
        _check_antibot_response(
            spec.url,
            resp.status,
            getattr(resp, "headers", None),
            getattr(resp, "body", b""),
        )
        html = (getattr(resp, "body", b"") or b"").decode("utf-8", "replace")
        for raw_pdf in re.findall(
            r'https://cms2025\.kemenag\.go\.id/storage/files/(?:(?!\.pdf)[^"\'<>\\])+\.pdf',
            html,
            re.I,
        ):
            full_pdf = quote(clean_ws(raw_pdf), safe=":/%?&=#()")
            low = raw_pdf.lower()
            if "lampiran ii" in low:
                lamp2_url = full_pdf
            elif "lampiran i" in low:
                lamp1_url = full_pdf
            elif "pengumuman" in low and ("2026" in low or "cpns" in low):
                peng_url = full_pdf
            elif full_pdf not in seen_urls and full_pdf not in (peng_url, lamp1_url, lamp2_url):
                seen_urls.add(full_pdf)
                extra_docs.append({"label": unquote(full_pdf.rsplit("/", 1)[-1]), "url": full_pdf, "format": "PDF"})
    except SourceFetchError:
        raise
    except Exception:
        pass

    (peng_bytes, _, peng_not_mod), (lamp2_bytes, _, lamp2_not_mod) = await asyncio.gather(
        _fetch_pdf_conditional(peng_url, timeout=60.0),
        _fetch_pdf_conditional(lamp2_url, timeout=60.0),
    )

    ctx = _AGENCY_SOURCE_CTX.get()
    if (
        peng_not_mod
        and lamp2_not_mod
        and ctx
        and ctx.get("prev_agency")
        and ctx.get("prev_parser_version") == _PARSER_VERSION
    ):
        prev_agency = dict(ctx["prev_agency"])
        prev_formations = ctx.get("prev_formations") or []
        has_formations = bool(ctx.get("prev_has_formations"))
        if prev_agency.get("source") == peng_url and (not has_formations or prev_formations):
            prev_agency["checkedAt"] = checked_at
            prev_agency["lastFetchNote"] = "Sumber resmi tidak berubah sejak pemeriksaan terakhir; pemindaian ulang PDF dilewati."
            ctx["reused_cache"] = True
            return prev_agency, prev_formations

    if peng_bytes is None:
        peng_bytes, peng_meta = await _download_pdf_bytes_with_meta(peng_url, timeout=60.0)
        if peng_bytes and ctx is not None:
            ctx["new_resources"][peng_url] = peng_meta
    if lamp2_bytes is None:
        lamp2_bytes, lamp2_meta = await _download_pdf_bytes_with_meta(lamp2_url, timeout=60.0)
        if lamp2_bytes and ctx is not None:
            ctx["new_resources"][lamp2_url] = lamp2_meta

    if not peng_bytes or not lamp2_bytes:
        raise SourceFetchError("Gagal mengunduh dokumen resmi Pengumuman atau Lampiran II CPNS Kemenag 2026.")

    peng_pages, raw_entries = await asyncio.gather(
        asyncio.to_thread(extract_pdf_pages_text, peng_bytes),
        asyncio.to_thread(parse_kemenag_pdf_tables, lamp2_bytes),
    )
    formations = _build_dynamic_formations(
        raw_entries,
        agency_id=spec.id,
        source_url=lamp2_url,
        section="Lampiran II Pengumuman 1/SJ/KP.00.1/Peng/11/2026",
        checked_at=checked_at,
    )
    selection = detect_selection_from_pages(peng_pages)
    if selection.get("skd") is None:
        selection["skd"] = "CAT BKN"
    edu_sample = " ".join(e.get("edu", "") for e in raw_entries[:40])
    edu_note = extract_requirements_summary(peng_pages, html_text=edu_sample)
    docs = [
        {
            "label": "Pengumuman Pengadaan CPNS Kemenag TA 2026 (1/SJ/KP.00.1/Peng/11/2026)",
            "url": peng_url,
            "format": "PDF",
            "category": "pengumuman",
        },
        {
            "label": "Lampiran I Jadwal Pelaksanaan Seleksi CPNS Kemenag 2026",
            "url": lamp1_url,
            "format": "PDF",
            "category": "lainnya",
        },
        {
            "label": "Lampiran II Rincian Formasi CPNS Kemenag TA 2026",
            "url": lamp2_url,
            "format": "PDF",
            "page": 1,
            "category": "formasi",
        },
        {
            "label": "Surat Lamaran dan Pernyataan via SSCASN BKN",
            "url": "https://daftar-sscasn.bkn.go.id/",
            "format": "Portal",
            "category": "format_surat",
            "note": "Diunduh langsung dari portal daftar-sscasn.bkn.go.id dengan meterai/e-meterai Rp10.000 (ketentuan hlm. 4).",
        },
        *extra_docs[:3],
    ]
    total_quota = sum(f["total"] or 0 for f in formations) or None
    agency = _build_agency_payload(
        spec,
        status="published",
        quota=total_quota,
        source=peng_url,
        checked_at=checked_at,
        docs=docs,
        selection=selection,
        education_note=edu_note,
        fetch_note=(
            f"Diekstrak via Scrapling + PyMuPDF ({len(peng_pages)} hlm pengumuman OCR, "
            f"{len(formations)} rincian formasi dari Lampiran II)."
        ),
    )
    return agency, formations


EXTRACTORS = {
    "kemenkum": _extract_kemenkum,
    "bpk": _extract_bpk,
    "kemenham": _extract_kemenham,
    "ma": _extract_ma,
    "kejaksaan": _extract_kejaksaan,
    "kemenkop": _extract_kemenkop,
    "kemenhut": _extract_kemenhut,
    "bssn": _extract_bssn,
    "bpkp": _extract_bpkp,
    "kkp": _extract_kkp,
    "kemendikdasmen": _extract_kemendikdasmen,
    "bin": _extract_bin,
    "kemenag": _extract_kemenag,
    "kemenkeu_api": _extract_kemenkeu_api,
    "portal": _extract_generic_portal,
}


async def fetch_agency(agency_id: str) -> dict[str, Any]:
    """Run live async extraction (httpx API or Scrapling AsyncFetcher + PyMuPDF) for one verified agency."""
    spec = AGENCIES_BY_ID.get(agency_id)
    if spec is None:
        raise KeyError(f"Instansi '{agency_id}' tidak terdaftar.")

    checked_at = now_wib_date()
    can_use_cache = db.is_postgres_enabled()
    cached_source: dict[str, Any] | None = None
    if can_use_cache:
        cached_source, _, _ = await asyncio.to_thread(load_cache_entry, f"agency_source:{agency_id}")
    prev_resources = cached_source.get("resources") if isinstance(cached_source, dict) else {}
    prev_agency = cached_source.get("agency") if isinstance(cached_source, dict) else None
    prev_enrich = cached_source.get("enrich") if isinstance(cached_source, dict) else None
    prev_parser_version = cached_source.get("parser_version") if isinstance(cached_source, dict) else None
    prev_has_formations = bool(cached_source.get("has_formations")) if isinstance(cached_source, dict) else False
    prev_formations: list[dict[str, Any]] = []
    if can_use_cache and prev_has_formations:
        prev_formations = await asyncio.to_thread(load_official_formations, agency_id)

    ctx: dict[str, Any] = {
        "prev_resources": prev_resources or {},
        "new_resources": {},
        "prev_agency": prev_agency,
        "prev_enrich": prev_enrich,
        "prev_parser_version": prev_parser_version,
        "prev_has_formations": prev_has_formations,
        "prev_formations": prev_formations,
        "reused_cache": False,
        "enrich": None,
    }
    token = _AGENCY_SOURCE_CTX.set(ctx)
    try:
        extractor = EXTRACTORS[spec.strategy]
        agency_obj, formations = await extractor(spec, checked_at)
    finally:
        _AGENCY_SOURCE_CTX.reset(token)

    source_cache = None
    if ctx["reused_cache"]:
        agency_obj["lastFetchNote"] = "Sumber resmi tidak berubah sejak pemeriksaan terakhir; pemindaian ulang PDF dilewati."
    elif can_use_cache and ctx["new_resources"]:
        source_payload: dict[str, Any] = {
            "strategy": spec.strategy,
            "parser_version": _PARSER_VERSION,
            "checkedAt": checked_at,
            "resources": ctx["new_resources"],
            "agency": agency_obj,
            "has_formations": bool(formations),
        }
        if ctx["enrich"] is not None:
            source_payload["enrich"] = ctx["enrich"]
        source_cache = source_payload

    return {
        "agency": agency_obj,
        "formations": formations,
        "checkedAt": checked_at,
        "status": agency_obj["status"],
        "unchanged": ctx["reused_cache"],
        "message": agency_obj.get("lastFetchNote") or "Pengambilan selesai.",
        "sourceCache": source_cache,
    }
