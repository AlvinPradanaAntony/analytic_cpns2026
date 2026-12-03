from __future__ import annotations

import logging
import re
import threading
from datetime import datetime, timedelta, timezone
from typing import Any

import pymupdf

_OCR_LOCK = threading.Lock()
_OCR_ENGINE: Any = None
_OCR_INIT_FAILED = False

WIB = timezone(timedelta(hours=7))

DEGREE_PREFIXES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^(?:S-?3|DOKTOR)\b\s*", re.I), "S-3"),
    (re.compile(r"^(?:S-?2|MAGISTER|PASCA\s*SARJANA)\b\s*", re.I), "S-2"),
    (re.compile(r"^(?:DOKTER\s+SUB\s*SPESIALIS|SUB\s*SPESIALIS)\b\s*", re.I), "Subspesialis"),
    (re.compile(r"^(?:DOKTER\s+SPESIALIS|SPESIALIS)\b\s*", re.I), "Spesialis"),
    (re.compile(r"^(?:PROFESI)\b\s*", re.I), "Profesi"),
    (re.compile(r"^(?:D-?IV|DIV|DIPLOMA\s+IV|SARJANA\s+TERAPAN)\b\s*", re.I), "D-IV"),
    (re.compile(r"^(?:S-?1|STRATA\s*1|SARJANA)\b\s*", re.I), "S-1"),
    (re.compile(r"^(?:D-?III|DIII|DIPLOMA\s+III)\b\s*", re.I), "D-III"),
    (re.compile(r"^(?:D-?II|DII|DIPLOMA\s+II)\b\s*", re.I), "D-II"),
    (re.compile(r"^(?:D-?I|DI|DIPLOMA\s+I)\b\s*", re.I), "D-I"),
    (re.compile(r"^(?:SLTA\s*/?\s*SEDERAJAT|SMA\s*/?\s*MA\s*/?\s*SMK\s*/?\s*SEDERAJAT|SMA|SMK|MA|SLTA|MADRASAH\s+ALIYAH)\b\s*", re.I), "SLTA sederajat"),
)


def now_wib_date() -> str:
    return datetime.now(WIB).strftime("%Y-%m-%d")


def now_wib_iso() -> str:
    return datetime.now(WIB).isoformat(timespec="seconds")


def clean_ws(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def parse_int_id(value: Any) -> int:
    if value is None:
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    text = clean_ws(str(value))
    if not text or text in {"-", "–", "—", "nihil"}:
        return 0
    digits = re.sub(r"[^\d]", "", text)
    return int(digits) if digits else 0


def slugify(value: str, max_len: int = 48) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return s[:max_len].strip("-") or "item"


def make_allocations(
    umum: int = 0,
    cum_laude: int = 0,
    disabilitas: int = 0,
    papua: int = 0,
    kalimantan: int = 0,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if umum > 0:
        rows.append({"type": "Umum", "quota": umum})
    if cum_laude > 0:
        rows.append({"type": "Lulusan terbaik", "quota": cum_laude})
    if disabilitas > 0:
        rows.append({"type": "Penyandang disabilitas", "quota": disabilitas})
    if papua > 0:
        rows.append({"type": "Putra/Putri Papua", "quota": papua})
    if kalimantan > 0:
        rows.append({"type": "Putra/Putri Kalimantan", "quota": kalimantan})
    return rows


def smart_title_major(raw: str) -> str:
    text = clean_ws(raw).rstrip("*,.;")
    if not text:
        return ""
    if text.isupper():
        words = text.split(" ")
        keep_upper = {"IT", "TI", "SDM", "APBN", "PAUD", "BK", "IPA", "IPS", "TKJ", "RPL", "ICT", "K3"}
        lower_join = {"dan", "atau", "di", "ke", "dari", "untuk", "serta", "pada"}
        out = []
        for idx, w in enumerate(words):
            stripped = w.strip("()")
            if stripped in keep_upper:
                out.append(w)
            elif idx > 0 and stripped.lower() in lower_join:
                out.append(w.lower())
            else:
                out.append(w.capitalize())
        return " ".join(out)
    return text


_EDU_TOKEN_START_RE = re.compile(
    r"^\s*(?:[-•]|(?:S-?\d|D-?(?:IV|III|II|I)\b|Profesi|SLTA|SMA|SMK|MA\b|Madrasah|Dokter|Spesialis|Sub\s*spesialis|Magister|Sarjana|Diploma|Pasca\s*sarjana)\b)",
    re.I,
)


def split_education_tokens(raw: str) -> list[str]:
    raw_lines = [ln.strip() for ln in (raw or "").replace("\r", "\n").split("\n") if ln.strip()]
    joined_lines: list[str] = []
    for ln in raw_lines:
        if joined_lines and (
            joined_lines[-1] in {"-", "•"}
            or (not _EDU_TOKEN_START_RE.match(ln) and not joined_lines[-1].endswith(("|", ";")))
        ):
            joined_lines[-1] = f"{joined_lines[-1]} {ln}".strip()
        else:
            joined_lines.append(ln)
    text = "\n".join(joined_lines)
    text = re.sub(r"(?m)^\s*[-•]\s*", "", text)
    text = re.sub(r"\s+[-•]\s+(?=(?:S-?\d|D-?(?:I|II|III|IV)|Profesi|SLTA|SMA|SMK|Dokter))", "\n", text, flags=re.I)
    text = re.sub(
        r"\s*(?:\||/|;|,)\s*(?=(?:S-?\d|D-?(?:I|II|III|IV)|Profesi|SLTA|SMA|SMK|Madrasah|Dokter|Spesialis|Sub\s*spesialis))",
        "\n",
        text,
        flags=re.I,
    )
    text = re.sub(
        r"(?<!^)(?<=\S)\s+(?=(?:S-?[123]|D-(?:IV|III|II|I)|Profesi|SLTA)\b)",
        "\n",
        text,
    )
    tokens: list[str] = []
    for line in text.split("\n"):
        cleaned = clean_ws(line)
        if cleaned:
            tokens.append(cleaned)
    return tokens


def parse_qualifications(raw: str) -> list[dict[str, Any]]:
    grouped: dict[str, list[str]] = {}
    order: list[str] = []
    for token in split_education_tokens(raw):
        degree = ""
        major = token
        for pat, canonical in DEGREE_PREFIXES:
            m = pat.match(token)
            if m:
                degree = canonical
                if canonical == "SLTA sederajat":
                    rest = token[m.end():].strip(" /-*")
                    major = smart_title_major(token) if rest and "sederajat" not in token.lower() else ""
                else:
                    major = smart_title_major(token[m.end():])
                break
        if not degree:
            if re.match(r"^Dokter\b", token, re.I):
                degree = "Profesi"
                major = smart_title_major(token)
            else:
                degree = "Lainnya"
                major = smart_title_major(token)
        if degree not in grouped:
            grouped[degree] = []
            order.append(degree)
        if major and major not in grouped[degree]:
            grouped[degree].append(major)
    return [{"degree": deg, "majors": grouped[deg]} for deg in order]


def _get_ocr_engine() -> Any:
    """Return a lazily initialized RapidOCR singleton, or None if unavailable."""
    global _OCR_ENGINE, _OCR_INIT_FAILED
    if _OCR_ENGINE is not None:
        return _OCR_ENGINE
    if _OCR_INIT_FAILED:
        return None
    with _OCR_LOCK:
        if _OCR_ENGINE is not None:
            return _OCR_ENGINE
        if _OCR_INIT_FAILED:
            return None
        try:
            import os

            # Suppress verbose RapidOCR download/model INFO chatter
            logging.getLogger("RapidOCR").setLevel(logging.WARNING)
            from rapidocr import RapidOCR

            _OCR_ENGINE = RapidOCR(params={"Global.log_level": "warning", "Global.use_cls": False})
            return _OCR_ENGINE
        except Exception:
            try:
                from rapidocr import RapidOCR

                _OCR_ENGINE = RapidOCR()
                return _OCR_ENGINE
            except Exception:
                _OCR_INIT_FAILED = True
                return None


def _ocr_page_text(page: pymupdf.Page, engine: Any, *, dpi: int = 100) -> str:
    """Render a scanned PDF page to RGB pixels and extract text via RapidOCR."""
    import numpy as np

    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB)
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
    with _OCR_LOCK:
        result = engine(img)
    txts = getattr(result, "txts", None)
    if txts:
        return "\n".join(str(t) for t in txts if t)
    if isinstance(result, (list, tuple)) and result and isinstance(result[0], (list, tuple)):
        return "\n".join(str(row[1]) for row in result[0] if len(row) > 1 and row[1])
    return ""


def _looks_like_formasi_table_page(low: str) -> bool:
    """Detect appendix formation-table pages that do not describe selection rules."""
    if not low:
        return False
    has_table_cols = "kualifikasi pendidikan" in low and (
        "unit penempatan" in low or "nama jabatan" in low or "alokasi cpns" in low or "alokasi kebutuhan" in low
    )
    if not has_table_cols:
        return False
    has_rule_markers = any(
        k in low
        for k in (
            "tahapan seleksi",
            "sistem kelulusan",
            "norma kelulusan",
            "pembobotan",
            "bobot penilaian",
            "seleksi kompetensi bidang",
            "seleksi kompetensi dasar",
        )
    )
    return not has_rule_markers


def extract_pdf_pages_text(
    pdf_bytes: bytes,
    *,
    ocr_scanned: bool = True,
    max_scan_pages: int = 22,
    max_ocr_pages: int = 20,
) -> list[str]:
    """
    Extract text from all PDF pages, automatically falling back to RapidOCR on
    scanned/image-only announcement pages (up to max_scan_pages) so selection
    stages and requirements remain readable even on scanned documents.
    """
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        pages = [page.get_text("text") or "" for page in doc]
        if not ocr_scanned or not pages:
            return pages

        scan_limit = min(len(pages), max_scan_pages)
        needs_ocr = [
            idx
            for idx in range(scan_limit)
            if len(clean_ws(pages[idx])) < 40 and doc[idx].get_images()
        ]
        if not needs_ocr:
            return pages

        engine = _get_ocr_engine()
        if engine is None:
            return pages

        ocr_count = 0
        consecutive_table_pages = 0
        is_kepmenpan_decree = False
        found_skb_rule = False

        for idx in range(scan_limit):
            low = clean_ws(pages[idx]).lower()
            if idx in needs_ocr:
                if ocr_count >= max_ocr_pages:
                    break
                try:
                    ocr_txt = _ocr_page_text(doc[idx], engine)
                except Exception:
                    ocr_txt = ""
                if ocr_txt:
                    pages[idx] = ocr_txt
                    low = clean_ws(ocr_txt).lower()
                ocr_count += 1

            if idx < 4 and "keputusan menteri pendayagunaan aparatur negara" in low and "tahapan seleksi" not in low:
                is_kepmenpan_decree = True
            if "pengumuman" in low and ("tahapan seleksi" in low or "seleksi kompetensi bidang" in low):
                is_kepmenpan_decree = False

            if "seleksi kompetensi bidang" in low or re.search(r"\bskb\b", low):
                if any(k in low for k in ("cat", "bobot", "tahapan", "meliputi", "terdiri", "tambahan")):
                    found_skb_rule = True

            if _looks_like_formasi_table_page(low):
                consecutive_table_pages += 1
            else:
                consecutive_table_pages = 0

            # Stop early on pure KepmenpanRB attachment PDFs (e.g. 150-page formasi tables without announcement prose)
            if is_kepmenpan_decree and consecutive_table_pages >= 4 and not found_skb_rule:
                break
            # Stop early once we already captured the SKB rules and reached closing sections
            if found_skb_rule and idx >= 9 and any(k in low for k in ("masa sanggah", "lain-lain", "penutup", "dikeluarkan di")):
                break

        return pages


def extract_pdf_tables(
    pdf_bytes: bytes, start_page: int = 1, end_page: int | None = None
) -> list[tuple[int, list[list[str | None]]]]:
    results: list[tuple[int, list[list[str | None]]]] = []
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        limit = min(end_page or len(doc), len(doc))
        for idx in range(max(0, start_page - 1), limit):
            tabs = doc[idx].find_tables()
            for tab in tabs.tables:
                extracted = tab.extract()
                if extracted:
                    results.append((idx + 1, extracted))
    return results


def extract_pdf_tables_for_pages(
    pdf_bytes: bytes, page_numbers: list[int]
) -> list[tuple[int, list[list[str | None]]]]:
    """Run PyMuPDF table detection only on selected 1-based page numbers."""
    results: list[tuple[int, list[list[str | None]]]] = []
    if not page_numbers:
        return results
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        total_pages = len(doc)
        for pno in page_numbers:
            if 1 <= pno <= total_pages:
                tabs = doc[pno - 1].find_tables()
                for tab in tabs.tables:
                    extracted = tab.extract()
                    if extracted:
                        results.append((pno, extracted))
    return results


_HEADER_SKIP_MARKERS = (
    "kualifikasi pendidikan",
    "kulifikasi pendidikan",
    "nama pendidikan",
    "jenis kebutuhan",
    "alokasi kebutuhan",
    "penetapan kebutuhan",
    "nama jabatan",
    "jabatan",
    "unit penempatan",
    "penempatan",
    "lokasi",
    "jumlah formasi",
    "jumlah kebutuhan",
    "alokasi",
    "putra/putri",
    "lulusan terbaik",
    "penyandang disabilitas",
)


def _is_dynamic_header_row(cells: list[str]) -> bool:
    joined = " ".join(cells).lower()
    if not joined:
        return True
    if all(re.match(r"^\(\d+\)$", c) for c in cells):
        return True
    if cells[0].lower() in {"no", "no."}:
        return True
    return sum(1 for m in _HEADER_SKIP_MARKERS if m in joined) >= 2


def _infer_leaf_columns_with_indices(header_rows: list[list[str | None]]) -> tuple[list[str], list[int]]:
    """
    Infer ordered logical column roles and their corresponding source column indices
    from multi-row PDF table headers. Handles PyMuPDF merged-cell spacer columns.
    """
    if not header_rows:
        return [], []
    width = max(len(r) for r in header_rows)
    col_texts: list[str] = []
    for col in range(width):
        parts: list[str] = []
        for row in header_rows:
            val = clean_ws(row[col]) if col < len(row) and row[col] is not None else ""
            if val and not re.match(r"^\(\d+\)$", val):
                parts.append(val)
        col_texts.append(" ".join(parts))

    roles: list[str] = []
    col_indices: list[int] = []
    idx = 0
    while idx < len(col_texts):
        txt = col_texts[idx].strip()
        if not txt:
            idx += 1
            continue
        low = txt.lower()
        # Handle split two-column header like "Putra/Putri" + "Papua"
        if low == "putra/putri" and idx + 1 < len(col_texts):
            nxt = col_texts[idx + 1].strip().lower()
            if "papua" in nxt or "kalimantan" in nxt:
                low = f"{low} {nxt}"
                idx += 1
        # Ignore spanning group headers when followed by sub-columns in row 1+
        if low in {"jenis kebutuhan", "kebutuhan khusus", "khusus", "alokasi kebutuhan"}:
            idx += 1
            continue

        col_indices.append(idx)
        if low in {"no", "no."}:
            roles.append("no")
        elif "nama jabatan" in low or low == "jabatan" or "formasi jabatan" in low:
            roles.append("title")
        elif "kualifikasi" in low or "kulifikasi" in low or "pendidikan" in low or "program studi" in low:
            roles.append("edu")
        elif any(k in low for k in ("penempatan", "lokasi", "unit kerja", "satuan kerja")):
            roles.append("location")
        elif "umum" in low:
            roles.append("umum")
        elif "cum" in low or "terbaik" in low:
            roles.append("cum")
        elif "disabilitas" in low:
            roles.append("dis")
        elif "papua" in low:
            roles.append("papua")
        elif "kalimantan" in low:
            roles.append("kalimantan")
        elif any(k in low for k in ("jumlah", "total", "alokasi", "formasi")):
            roles.append("total")
        else:
            roles.append("other")
        idx += 1
    return roles, col_indices


def _infer_leaf_columns(header_rows: list[list[str | None]]) -> list[str]:
    """
    Infer ordered logical column roles from multi-row PDF table headers.
    Handles PyMuPDF merged-cell spacer columns by aligning header tokens left-to-right.
    """
    roles, _ = _infer_leaf_columns_with_indices(header_rows)
    return roles


def _section_alloc_from_text(text: str, current: str = "umum") -> str:
    low = clean_ws(text).lower()
    # Explicit section headers take precedence
    if re.search(r"kebutuhan\s+(?:khusus\s+)?putra/putri\s+papua|formasi\s+putra/putri\s+papua", low):
        return "papua"
    if re.search(r"kebutuhan\s+(?:khusus\s+)?(?:penyandang\s+)?disabilitas|formasi\s+disabilitas", low):
        return "dis"
    if re.search(r"kebutuhan\s+(?:khusus\s+)?(?:putra/putri\s+)?(?:lulusan\s+terbaik|cum\s*laude)", low):
        return "cum"
    if re.search(r"kebutuhan\s+(?:khusus\s+)?putra/putri\s+kalimantan", low):
        return "kalimantan"
    if re.search(r"kebutuhan\s+umum\b|formasi\s+umum\b", low):
        return "umum"
    return current


def select_formation_table_pages(pages_text: list[str], *, max_pages: int = 28) -> tuple[list[int], list[int]]:
    """
    Choose the best 1-based page numbers for PyMuPDF table extraction.
    Returns (summary_pages, detail_pages) so callers can prefer compact summary
    tables and fall back to detailed appendix pages if summary parsing yields no rows.
    """
    summary_pages: list[int] = []
    detail_pages: list[int] = []
    for idx, raw in enumerate(pages_text, start=1):
        low = clean_ws(raw).lower()
        has_job = (
            "nama jabatan" in low
            or ("jabatan" in low and ("no" in low or "alokasi" in low or "formasi" in low))
            or ("alokasi kebutuhan" in low and "umum" in low and "disabilitas" in low)
        )
        if not has_job:
            continue
        if "deskripsi umum pekerjaan" in low and "kualifikasi pendidikan" not in low:
            continue
        has_edu = "kualifikasi pendidikan" in low or "nama pendidikan" in low
        has_special_alloc = any(k in low for k in ("disabilitas", "putra/putri", "cum laude", "cumlaude", "lulusan terbaik"))
        has_breakdown = ("jenis kebutuhan" in low or "umum" in low) and has_special_alloc and (
            "jumlah" in low or "alokasi" in low or "formasi" in low
        )
        has_unit_col = "unit penempatan" in low or "penempatan" in low or "lokasi" in low
        if idx <= 25 and has_breakdown and (has_edu or not has_unit_col):
            summary_pages.append(idx)
        elif has_edu or has_breakdown or ("formasi" in low and has_unit_col):
            detail_pages.append(idx)

    return summary_pages[:max_pages], detail_pages[:max_pages]


def parse_summary_pages_text_fallback(
    pages_text: list[str],
    missing_pages: list[int],
    roles: list[str],
) -> list[dict[str, Any]]:
    """
    Fallback parser for summary table pages whose outer borders are split across PDF page breaks
    so PyMuPDF find_tables() returns 0 tables (e.g. page 1 or last page of summary table).
    """
    if not missing_pages or "title" not in roles:
        return []
    alloc_roles = [r for r in roles if r in {"umum", "dis", "papua", "cum", "kalimantan", "total"}]
    if len(alloc_roles) < 2:
        return []

    entries: list[dict[str, Any]] = []
    num_tokens = r"(?:\d[\d.]*|-|–)"
    tail_pattern = r"\s+".join(f"({num_tokens})" for _ in alloc_roles)
    row_re = re.compile(
        rf"(?m)^(\d{{1,3}})\s*\n?\s*([A-Z][^\n]+?)\n(.*?)\n{tail_pattern}\s*$",
        re.S,
    )
    for pno in missing_pages:
        if not (1 <= pno <= len(pages_text)):
            continue
        raw = pages_text[pno - 1]
        # Only parse segments after the table header if present
        m_hdr = re.search(r"(?:cum\s*laude|jumlah\s+formasi|jumlah\s+kebutuhan)\s*\n", raw, re.I)
        segment = raw[m_hdr.end():] if m_hdr else raw
        segment = re.split(r"(?m)^(?:Jumlah|Total|Dokumen ini)\b", segment)[0]
        for m in row_re.finditer(segment):
            title = clean_ws(m.group(2))
            edu = clean_ws(m.group(3).replace("\n", " "))
            vals = [parse_int_id(m.group(4 + i)) for i in range(len(alloc_roles))]
            counts = dict(zip(alloc_roles, vals))
            total = counts.get("total") or sum(v for k, v in counts.items() if k != "total")
            if total <= 0:
                continue
            entries.append({
                "title": title,
                "location": None,
                "edu": edu,
                "umum": counts.get("umum", 0),
                "cum": counts.get("cum", 0),
                "dis": counts.get("dis", 0),
                "papua": counts.get("papua", 0),
                "kalimantan": counts.get("kalimantan", 0),
                "total": total,
                "page": pno,
            })
    return entries


def parse_dynamic_formation_tables(
    tables: list[tuple[int, list[list[str | None]]]],
    pages_text: list[str],
) -> list[dict[str, Any]]:
    """
    Dynamically extract formation rows from PyMuPDF tables using keyword-mapped headers.
    Supports both multi-allocation summary tables and single-total sectional tables.
    """
    raw_entries: list[dict[str, Any]] = []
    current_roles: list[str] = []
    current_col_indices: list[int] = []
    current_section_alloc = "umum"
    last_page_checked = 0

    for page_no, table in tables:
        if page_no != last_page_checked and 1 <= page_no <= len(pages_text):
            current_section_alloc = _section_alloc_from_text(pages_text[page_no - 1], current_section_alloc)
            last_page_checked = page_no

        if not table:
            continue

        header_rows: list[list[str | None]] = []
        data_start = 0
        for idx, row in enumerate(table[:5]):
            cells = [clean_ws(c) for c in row if c is not None and clean_ws(c) != ""]
            if not cells:
                data_start = idx + 1
                continue
            if re.match(r"^\d{1,4}\.?$", cells[0]):
                break
            if _is_dynamic_header_row(cells) or header_rows:
                header_rows.append(row)
                data_start = idx + 1
            else:
                break

        inferred, inferred_indices = _infer_leaf_columns_with_indices(header_rows)
        if "title" in inferred and any(r in inferred for r in ("total", "umum", "edu")):
            current_roles = inferred
            current_col_indices = inferred_indices
        elif not current_roles:
            continue

        roles = current_roles
        col_indices = current_col_indices
        has_explicit_alloc_cols = any(r in roles for r in ("umum", "cum", "dis", "papua", "kalimantan"))

        for row in table[data_start:]:
            cells = [clean_ws(c) for c in row if c is not None and clean_ws(c) != ""]
            if not cells:
                continue
            joined_low = " ".join(cells).lower()
            if re.match(r"^(?:jumlah|total)\b", joined_low):
                continue
            if _is_dynamic_header_row(cells):
                continue

            # Detect section subheadings embedded as single-cell rows
            if len(cells) == 1:
                new_sec = _section_alloc_from_text(cells[0], "")
                if new_sec:
                    current_section_alloc = new_sec
                    continue

            # Align cells with logical roles: prefer exact header column index mapping for sparse rows (empty cells)
            mapped: dict[str, str] = {}
            if len(cells) == len(roles):
                mapped = {role: val for role, val in zip(roles, cells)}
            elif col_indices and len(col_indices) == len(roles) and len(row) > max(col_indices):
                indexed_mapped = {
                    role: clean_ws(row[ci]) if row[ci] is not None else ""
                    for role, ci in zip(roles, col_indices)
                }
                if "no" not in indexed_mapped or re.match(r"^\d{1,4}\.?$", indexed_mapped.get("no", "")):
                    mapped = indexed_mapped
                elif raw_entries and "edu" in roles and len(cells) <= 2:
                    extra = " ".join(cells)
                    if not re.match(r"^(?:a\.n\.|jakarta|mengetahui|ketua|sekretaris|nip\.|\d+$)", extra, re.I):
                        raw_entries[-1]["edu"] = (raw_entries[-1]["edu"] + "\n" + extra).strip()
                    continue
                else:
                    continue
            elif len(cells) == len(roles) - 1 and roles[0] == "no" and not re.match(r"^\d{1,4}\.?$", cells[0]):
                # Continuation row missing row number
                if raw_entries and "edu" in roles and len(cells) <= 2:
                    raw_entries[-1]["edu"] = (raw_entries[-1]["edu"] + "\n" + " ".join(cells)).strip()
                continue
            elif raw_entries and len(cells) <= 2 and not re.match(r"^\d{1,4}\.?$", cells[0]):
                extra = " ".join(cells)
                if not re.match(r"^(?:a\.n\.|jakarta|mengetahui|ketua|sekretaris|nip\.|\d+$)", extra, re.I):
                    raw_entries[-1]["edu"] = (raw_entries[-1]["edu"] + "\n" + extra).strip()
                continue
            else:
                continue

            no_val = mapped.get("no", "")
            if "no" in mapped and not re.match(r"^\d{1,4}\.?$", no_val):
                continue

            title = clean_ws(mapped.get("title", ""))
            if not title or len(title) < 3:
                continue

            edu = mapped.get("edu", "")
            loc = clean_ws(mapped.get("location", "")) or None
            umum = parse_int_id(mapped.get("umum"))
            cum = parse_int_id(mapped.get("cum"))
            dis = parse_int_id(mapped.get("dis"))
            papua = parse_int_id(mapped.get("papua"))
            kalimantan = parse_int_id(mapped.get("kalimantan"))
            total = parse_int_id(mapped.get("total"))

            if not has_explicit_alloc_cols and total > 0:
                if current_section_alloc == "cum":
                    cum = total
                elif current_section_alloc == "dis":
                    dis = total
                elif current_section_alloc == "papua":
                    papua = total
                elif current_section_alloc == "kalimantan":
                    kalimantan = total
                else:
                    umum = total
            elif total == 0:
                total = umum + cum + dis + papua + kalimantan

            if total <= 0 and not edu:
                continue

            raw_entries.append({
                "title": title,
                "location": loc,
                "edu": edu,
                "umum": umum,
                "cum": cum,
                "dis": dis,
                "papua": papua,
                "kalimantan": kalimantan,
                "total": total or None,
                "page": page_no,
            })

    return raw_entries


_NON_CAT_KEYWORDS = (
    (r"(?:tes|ujian|seleksi|aspek)\s+psikologi(?:\s+lanjutan)?|\bpsikotes\b|(?:,\s*|\bdan\s+|\d+[.)]\s*|[a-z][.)]\s*)psikologi\b", "psikologi/psikotes"),
    (r"(?:tes|ujian|pemeriksaan)\s+psikiatri|\bpsikiatri\b", "psikiatri"),
    (r"(?:tes|ujian|seleksi)?\s*wawancara(?:\s+(?:pengguna|substansi|kompetensi|user|panel|mendalam))?", "wawancara"),
    (r"(?:praktik(?:\s+dan\s+sikap)?|uji|tes)\s+(?:kerja|mengajar|micro\s*teaching)|micro\s*teaching|\bsimulasi(?:\s+(?:mengajar|kerja))?\b", "praktik kerja"),
    (r"\brikkes\b|(?:pemeriksaan|tes|ujian|seleksi)\s+kesehatan(?:\s+(?:fisik|jiwa|jasmani|rohani|dan\s+psikis))?|\btkk\b|kriteria\s+kesehatan", "tes kesehatan"),
    (r"kesamaptaan(?:\s+jasmani)?|tes\s+kebugaran|kesegaran\s+jasmani", "kesamaptaan"),
    (r"\blitpers\b|penelitian\s+personel", "litpers"),
    (r"penelusuran\s+mental\s+kepribadian|\bpmk\b", "PMK (Penelusuran Mental Kepribadian)"),
    (r"(?:tes|ujian|seleksi)\s+potensi(?:\s+(?:akademik|kognitif|kerja|kepemimpinan))?|potensi\s+akademik", "tes potensi"),
    (r"(?:(?:tes|ujian|seleksi)\s+)?(?:kemampuan|penguasaan)\s+bahasa\s+(?:asing|inggris)|(?:tes|ujian)\s+bahasa\s+(?:asing|inggris)", "tes bahasa asing"),
    (r"(?:tes|ujian|penulisan)\s+esai\b", "tes esai"),
    (r"\bsjt\b|situational\s+judgement", "SJT"),
    (r"(?:skb\s+tambahan\s+|tes\s+|ujian\s+|penilaian\s+|uji\s+)?portofolio\b", "portofolio"),
)

_MONTH_NAMES_RE = r"(?:januari|februari|maret|april|mei|juni|juli|agustus|september|oktober|november|desember)"
_SCHEDULE_SKB_ROW_RE = re.compile(
    rf"(?:(?:pemetaan\s+(?:titik\s+)?lokasi|pemilihan\s+(?:titik\s+)?lokasi|penjadwalan|"
    rf"pengumuman\s+(?:daftar\s+peserta[^.\n]{{0,45}}|jadwal|hasil)|pelaksanaan|integrasi\s+nilai[^.\n]{{0,25}})\s+)?"
    rf"(?:seleksi\s+kompetensi\s+bidang\s*(?:\(skb\)\s*)?|skb\b)\s*"
    rf"(?:cpns\s+)?(?:(?:dengan|non[- ]|tambahan)\s*cat\b|tambahan\b|non[- ]cat\b)"
    rf"(?:[^.\n]{{0,65}}?)\d{{1,2}}(?:\s+(?:s\.?d\.?|[-–]|{_MONTH_NAMES_RE}))",
    re.I,
)
_SKB_SECTION_STOP_RE = re.compile(
    r"\b(?:ketentuan\s+kelulusan|norma\s+kelulusan|penetapan\s+kelulusan|jadwal\s+(?:pelaksanaan|seleksi)|"
    r"no\.?\s+kegiatan\s+(?:jadwal|tanggal)|masa\s+sanggah|lain-lain|penutup|lampiran\s+[a-z0-9]|"
    r"persyaratan\s+(?:pelamar|umum|khusus)|tata\s+cara\s+pendaftaran|unggah\s+dokumen|"
    r"(?:2\.|b\.|ii\.)\s*seleksi\s+kompetensi\s+dasar)\b",
    re.I,
)
_SKB_NON_CAT_RE = re.compile(r"\bnon[- ]cat\b")
_SKB_ADDITIONAL = r"\b(?:skb|seleksi kompetensi bidang(?: \(skb\))?) tambahan\b"
_NO_SKB_ADDITIONAL_RE = re.compile(
    rf"(?:\b(?:tanpa|tidak (?:ada|terdapat|menyelenggarakan|mengadakan|dilaksanakan|dilakukan)) {_SKB_ADDITIONAL}"
    rf"|{_SKB_ADDITIONAL} (?:tidak (?:ada|dilaksanakan|dilakukan|diselenggarakan)|ditiadakan))"
)
_NO_NON_CAT_ITEM_RE = re.compile(
    r"\b(?:tanpa|tidak\s+(?:ada|terdapat|menggunakan|melaksanakan|menyelenggarakan|dilaksanakan|dilakukan))\s+"
    r"(?:tes\s+|ujian\s+|seleksi\s+)?(?:non[- ]cat|wawancara|psikotes|psikologi|praktik\s+kerja|kesamaptaan|"
    r"pemeriksaan\s+kesehatan|tes\s+kesehatan|litpers|portofolio|bahasa\s+(?:asing|inggris))\b"
)
_SKB_WINDOW_TRIGGER_RE = re.compile(
    r"\b(?:cat|non[- ]cat|skb\s+tambahan|seleksi\s+kompetensi\s+bidang\s+tambahan|bobot|terdiri|meliputi|"
    r"menggunakan|dilaksanakan|selain\s+(?:dengan\s+)?cat|materi\s+skb)\b|computer\s+assisted\s+test"
)


def _looks_like_schedule_table_page(low: str) -> bool:
    """Detect schedule-table pages (or continuations) that do not state SKB selection rules."""
    if not low:
        return False
    has_sched_markers = (
        ("no kegiatan jadwal" in low or "kegiatan tanggal pelaksanaan" in low or "jadwal pelaksanaan" in low or "jadwal seleksi" in low)
        or ("masa sanggah" in low and ("pengisian drh" in low or "usul penetapan nip" in low))
    )
    if not has_sched_markers:
        return False
    date_ranges = len(re.findall(rf"\d{{1,2}}(?:\s+{_MONTH_NAMES_RE})?\s+s\.?d\.?\s+\d{{1,2}}", low))
    if date_ranges < 3:
        return False
    has_skb_rules = any(
        k in low
        for k in (
            "bobot",
            "terdiri dari",
            "terdiri atas",
            "materi skb",
            "durasi waktu",
            "butir soal",
            "sifat dan kriteria",
            "menggugurkan",
        )
    )
    return not has_skb_rules


def _clean_selection_page_text(raw: str) -> str:
    """Normalize announcement page text and strip national BKN schedule rows and non-SKB health/bonus clauses."""
    low = clean_ws(raw).lower()
    low = _SCHEDULE_SKB_ROW_RE.sub(" ", low)
    low = _NO_NON_CAT_ITEM_RE.sub(" ", low)
    low = re.sub(
        r"(?:dalam\s+hal\s+pelamar[^.;]{0,450}?)?penambahan\s+nilai(?:\s+sebesar)?[^.;]{0,160}?\bskb\b[^.;]*",
        " ",
        low,
    )
    low = re.sub(
        r"surat\s+keterangan\s+(?:sehat|kesehatan)[^.;\n]{0,80}",
        " ",
        low,
    )
    return clean_ws(low)


def _extract_skb_windows(cleaned_pages: list[tuple[int, str]]) -> tuple[list[tuple[int, str]], list[str]]:
    """
    Extract SKB-specific text windows (with short spill into the next non-table/non-schedule page)
    so non-CAT components are only detected within SKB rules, not requirements or job names.
    """
    windows: list[tuple[int, str]] = []
    snippets: list[str] = []
    for pos, (page_idx, text) in enumerate(cleaned_pages):
        for m in re.finditer(r"seleksi\s+kompetensi\s+bidang|\bskb\b", text):
            start = max(0, m.start() - 80)
            tail = text[m.end():m.end() + 1400]
            stop_m = _SKB_SECTION_STOP_RE.search(tail)
            if stop_m and stop_m.start() > 40:
                tail = tail[:stop_m.start()]
            window = text[start:m.end()] + tail
            if m.end() + 1400 > len(text) and not stop_m and pos + 1 < len(cleaned_pages):
                next_text = cleaned_pages[pos + 1][1]
                if not _looks_like_schedule_table_page(next_text):
                    next_text = next_text[:1400]
                    next_stop = _SKB_SECTION_STOP_RE.search(next_text)
                    if next_stop and next_stop.start() > 40:
                        next_text = next_text[:next_stop.start()]
                    window = f"{window} {next_text}".strip()
            if _SKB_WINDOW_TRIGGER_RE.search(window):
                windows.append((page_idx, window))
                snippets.append(window)
    return windows, snippets


def detect_selection_from_pages(pages_text: list[str]) -> dict[str, Any]:
    skd: str | None = None
    has_skb_cat = False
    has_skb_non_cat = False
    has_additional = False
    explicit_no_additional = False
    note_parts: list[str] = []
    page_num: int | None = None

    cleaned_pages: list[tuple[int, str]] = []
    for idx, raw in enumerate(pages_text, start=1):
        cleaned = _clean_selection_page_text(raw)
        if not cleaned or _looks_like_formasi_table_page(cleaned):
            continue
        if "seleksi kompetensi dasar" in cleaned or re.search(r"\bskd\b", cleaned):
            if "computer assisted test" in cleaned or re.search(r"\bcat\b", cleaned):
                skd = "CAT BKN"
        if _looks_like_schedule_table_page(cleaned):
            continue
        cleaned_pages.append((idx, cleaned))

    skb_windows, skb_snippets = _extract_skb_windows(cleaned_pages)
    for idx, window in skb_windows:
        stages, negative_mentions = _NO_SKB_ADDITIONAL_RE.subn(" ", window)
        explicit_no_additional |= bool(negative_mentions)
        has_cat = bool(re.search(r"\bcat\b|computer assisted test", _SKB_NON_CAT_RE.sub(" ", stages)))
        has_non_cat = bool(
            _SKB_NON_CAT_RE.search(stages)
            or re.search(r"\bselain (?:dengan )?cat\b", stages)
            or any(re.search(kw, stages, re.I) for kw, _ in _NON_CAT_KEYWORDS)
        )
        mentions_additional = bool(re.search(_SKB_ADDITIONAL, stages))
        has_skb_cat |= has_cat
        has_skb_non_cat |= has_non_cat
        has_additional |= mentions_additional
        if page_num is None and (has_cat or has_non_cat or mentions_additional or negative_mentions):
            page_num = idx

    joined = clean_ws(" ".join(skb_snippets))
    if has_skb_non_cat:
        for kw, label in _NON_CAT_KEYWORDS:
            if re.search(kw, joined, re.I) and label not in note_parts:
                note_parts.append(label)

    additional = None
    if has_additional or has_skb_cat or has_skb_non_cat or explicit_no_additional:
        additional = has_additional
    skb = None
    if has_skb_non_cat:
        skb = "CAT dan non-CAT" if has_skb_cat else "Non-CAT"
        mode = "cat_non_cat"
    elif has_skb_cat:
        skb = "CAT BKN"
        mode = "full_cat"
    else:
        mode = "pending"

    result: dict[str, Any] = {"skd": skd, "skb": skb, "additional": additional, "mode": mode}
    if note_parts:
        result["note"] = "Meliputi " + ", ".join(note_parts) + "."
    elif mode == "full_cat" and additional is False and explicit_no_additional:
        result["note"] = "Pengumuman resmi menyatakan SKD dan SKB hanya menggunakan CAT BKN (tanpa SKB tambahan)."
    elif mode == "full_cat" and additional is False:
        result["note"] = "Pengumuman resmi mencantumkan SKD dan SKB berbasis CAT BKN tanpa ketentuan SKB non-CAT."
    if page_num is not None:
        result["page"] = page_num
    return result


def detect_pdf_doc_sections(pages_text: list[str], pdf_url: str) -> list[dict[str, Any]]:
    """Scan PDF pages for key sections (formasi & format surat lamaran/pernyataan) as document references."""
    extra: list[dict[str, Any]] = []
    formasi_page: int | None = None
    surat_page: int | None = None
    for idx, raw in enumerate(pages_text, start=1):
        low = clean_ws(raw).lower()
        if formasi_page is None and (
            ("kualifikasi pendidikan" in low and ("nama jabatan" in low or "jabatan" in low))
            or "rincian formasi" in low
            or "rincian kebutuhan" in low
        ):
            formasi_page = idx
        if surat_page is None and ("surat lamaran" in low or "surat pernyataan" in low) and (
            "format" in low or "contoh" in low or "ketentuan" in low or "diunggah" in low or "wajib" in low
        ):
            surat_page = idx
        if formasi_page is not None and surat_page is not None:
            break
    if formasi_page is not None:
        extra.append(
            {
                "label": "Rincian formasi dan kualifikasi pendidikan",
                "url": pdf_url,
                "format": "PDF",
                "page": formasi_page,
                "category": "formasi",
            }
        )
    if surat_page is not None:
        extra.append(
            {
                "label": "Ketentuan surat lamaran dan pernyataan",
                "url": pdf_url,
                "format": "PDF",
                "page": surat_page,
                "category": "format_surat",
            }
        )
    return extra


def extract_ipk_note(pages_text: list[str]) -> str | None:
    joined = clean_ws(" ".join(pages_text))
    m = re.search(r"(?:ipk|indeks prestasi kumulatif)[^.]{0,80}?(\d[,.]\d{2})", joined, re.I)
    if m:
        return f"IPK minimal {m.group(1).replace('.', ',')} sesuai ketentuan akreditasi pada pengumuman."
    return None


def extract_requirements_summary(pages_text: list[str], html_text: str = "") -> str | None:
    """
    Dynamically extract concise candidate requirements (IPK, accreditation, age limits,
    education levels, and placement commitment) from announcement PDF pages and HTML text.
    """
    corpus_parts = [clean_ws(p) for p in pages_text[:30] if clean_ws(p)]
    if html_text:
        corpus_parts.append(clean_ws(html_text))
    joined = " ".join(corpus_parts)
    if not joined:
        return None

    notes: list[str] = []

    # 1. IPK requirement
    ipk_match = re.search(
        r"(?:ipk|indeks prestasi kumulatif)[^.\n]{0,80}?(?:minimal|paling rendah|sekurang-kurangnya)?[^.\d\n]{0,20}(\d[,.]\d{2})",
        joined,
        re.I,
    )
    if ipk_match:
        ipk_val = ipk_match.group(1).replace(".", ",")
        notes.append(f"IPK minimal {ipk_val}")

    # 2. Accreditation requirement
    akred_match = re.search(
        r"terakreditasi\s+(?:paling rendah|minimal)?\s*(unggul|baik sekali|baik|a\b|b\b|[ab]\s*/\s*(?:unggul|baik sekali))",
        joined,
        re.I,
    )
    if akred_match:
        notes.append(f"akreditasi minimal {akred_match.group(1).strip()}")
    elif re.search(r"terakreditasi\s+(?:dalam\s+)?(?:ban-pt|lam|pddikti)", joined, re.I):
        notes.append("perguruan tinggi/prodi terakreditasi BAN-PT/LAM")

    # 3. Age requirement
    age_match = re.search(
        r"(?:usia|berusia)\s*(?:paling rendah|minimal)?\s*(\d{2})\s*(?:\([^)]+\))?\s*(?:tahun\s*)?(?:dan\s*(?:paling tinggi|maksimal)|s\.?d\.?|[–-])\s*(\d{2})\s*(?:\([^)]+\))?\s*tahun",
        joined,
        re.I,
    )
    if age_match:
        notes.append(f"usia {age_match.group(1)}–{age_match.group(2)} tahun")

    # 4. Education levels mentioned
    degree_checks = (
        ("S-1", r"\bS-?1\b|\bStrata\s*1\b"),
        ("D-IV", r"\bD-?IV\b|\bDiploma\s+IV\b|\bSarjana\s+Terapan\b"),
        ("D-III", r"\bD-?III\b|\bDiploma\s+III\b"),
        ("S-2", r"\bS-?2\b|\bMagister\b"),
        ("SLTA/SMK", r"\bSLTA\b|\bSMA/MA/SMK\b|\bSMK\b"),
    )
    found_degrees = [label for label, pat in degree_checks if re.search(pat, joined, re.I)]
    if found_degrees:
        notes.append("jenjang " + "/".join(found_degrees[:4]))

    # 5. Placement / service commitment
    bond_match = re.search(
        r"tidak\s+(?:mengajukan\s+)?pindah[^.\n]{0,100}?(?:paling singkat|minimal|sekurang-kurangnya)(?:\s*selama)?\s*(\d+)\s*(?:\([^)]+\))?\s*tahun",
        joined,
        re.I,
    )
    if bond_match:
        notes.append(f"tidak pindah minimal {bond_match.group(1)} tahun")

    if not notes:
        return None
    summary = "; ".join(notes)
    return summary[0].upper() + summary[1:] + " sesuai pengumuman resmi."


def _clean_bin_ocr_text(text: str) -> str:
    """Normalize common OCR scan artifacts present in BIN TA 2026 appendix PDFs."""
    cleaned = clean_ws(text)
    if not cleaned:
        return ""
    replacements = (
        (r"\bAS\s+I\s*STEN\b", "ASISTEN"),
        (r"\bTE\s*RAMP\s*IL\b", "TERAMPIL"),
        (r"\bPENG\s+OLAH\b", "PENGOLAH"),
        (r"\bINTEL[I!l]J\s*EN\b", "INTELIJEN"),
        (r"\blNTELIJEN\b", "INTELIJEN"),
        (r"\bPERENCANMN\b", "PERENCANAAN"),
        (r"\bPEMER[l!]NTAHAN\b", "PEMERINTAHAN"),
        (r"\bADMIN[I!]STRAS[J!]\b", "ADMINISTRASI"),
        (r"\bD-\s*111\b", "D-III"),
        (r"\b(?:0|D)-\s*(?:IV|lV)\b", "D-IV"),
        (r"\bS-\s*1\b", "S-1"),
        (r"\bS-\s*2\b", "S-2"),
        (r"\bLAKI-LAK[lI]\b", "LAKI-LAKI"),
        (r"\bUT\s+AMA\b", "UTAMA"),
    )
    for pat, repl in replacements:
        cleaned = re.sub(pat, repl, cleaned)
    return clean_ws(cleaned)


def parse_kemendikdasmen_pdf_tables(pdf_bytes: bytes) -> list[dict[str, Any]]:
    """
    Fast coordinate-based table parser for Kemendikdasmen Lampiran I (8-column table with
    numbered headers (1)..(8) spanning up to 140+ pages). Extracts all rows in < 0.5s.
    """
    bounds = [64.5, 168.0, 321.5, 421.0, 470.0, 519.0, 568.5]

    def _col_idx(x: float) -> int:
        for i, b in enumerate(bounds):
            if x < b:
                return i
        return 7

    entries: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None

    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        for pno, page in enumerate(doc, start=1):
            words = sorted(page.get_text("words"), key=lambda w: (round(w[1], 1), w[0]))
            markers = [w for w in words if re.match(r"^\(\d\)$", w[4])]
            if len(markers) < 6:
                continue
            hdr_y = max(w[3] for w in markers)
            lines: list[list[Any]] = []
            for w in words:
                if w[1] <= hdr_y + 2 or w[1] > 565:
                    continue
                if not lines or abs(w[1] - lines[-1][0]) > 3.5:
                    lines.append([w[1], [w]])
                else:
                    lines[-1][1].append(w)
            for _, ws in lines:
                cols: list[list[str]] = [[] for _ in range(8)]
                for w in sorted(ws, key=lambda x: x[0]):
                    cols[_col_idx(w[0])].append(w[4])
                c0 = " ".join(cols[0]).strip()
                if re.match(r"^\d{1,4}$", c0):
                    if cur is not None:
                        entries.append(cur)
                    cur = {
                        "title": clean_ws(" ".join(cols[1])),
                        "edu": clean_ws(" ".join(cols[2])),
                        "edu_note": clean_ws(" ".join(cols[3])),
                        "dis": parse_int_id(" ".join(cols[4])),
                        "umum": parse_int_id(" ".join(cols[5])),
                        "total": parse_int_id(" ".join(cols[6])),
                        "location": clean_ws(" ".join(cols[7])),
                        "page": pno,
                    }
                elif cur is not None:
                    if cols[1]:
                        cur["title"] = clean_ws(cur["title"] + " " + " ".join(cols[1]))
                    if cols[2]:
                        cur["edu"] = clean_ws(cur["edu"] + " " + " ".join(cols[2]))
                    if cols[3]:
                        cur["edu_note"] = clean_ws(cur["edu_note"] + " " + " ".join(cols[3]))
                    if cols[4] and not cur["dis"]:
                        cur["dis"] = parse_int_id(" ".join(cols[4]))
                    if cols[5] and not cur["umum"]:
                        cur["umum"] = parse_int_id(" ".join(cols[5]))
                    if cols[6] and not cur["total"]:
                        cur["total"] = parse_int_id(" ".join(cols[6]))
                    if cols[7]:
                        cur["location"] = clean_ws(cur["location"] + " " + " ".join(cols[7]))
        if cur is not None:
            entries.append(cur)

    cleaned: list[dict[str, Any]] = []
    for item in entries:
        total = item["total"] or (item["umum"] + item["dis"])
        if not item["title"] or total <= 0:
            continue
        edu = item["edu"]
        if not edu and item["edu_note"]:
            edu = item["edu_note"]
        elif not edu and "guru" in item["title"].lower():
            edu = "S-1/D-IV (Sesuai Kepdirjen GTK No. 59 Tahun 2026)"
        cleaned.append({
            "title": item["title"],
            "location": item["location"] or "Kementerian Pendidikan Dasar dan Menengah",
            "edu": edu,
            "umum": item["umum"],
            "cum": 0,
            "dis": item["dis"],
            "papua": 0,
            "kalimantan": 0,
            "total": total,
            "page": item["page"],
        })
    return cleaned


def parse_bin_pdf_tables(pdf_bytes: bytes) -> list[dict[str, Any]]:
    """
    Fast rotation-aware coordinate parser for BIN's 37-page landscape Lampiran Rincian Formasi PDF.
    Handles slight horizontal scan shifts across pages and normalizes common OCR glitches.
    """
    base_bounds = [59.0, 146.9, 313.4, 497.9, 550.4, 655.4]
    entries: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None

    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        for pno, page in enumerate(doc, start=1):
            rmat = page.rotation_matrix
            words: list[tuple[float, float, str]] = []
            for w in page.get_text("words"):
                pt1 = pymupdf.Point(w[0], w[1]) * rmat
                pt2 = pymupdf.Point(w[2], w[3]) * rmat
                words.append((min(pt1.x, pt2.x), min(pt1.y, pt2.y), w[4]))
            words.sort(key=lambda w: (round(w[1], 1), w[0]))

            hdr_no = [w for w in words if w[0] < 80 and w[2] in ("NO", "No")]
            hdr_jab = [w for w in words if w[2] == "JABATAN" and w[1] < 210]
            hdr_y = (hdr_no[-1][1] + 22) if hdr_no else 95.0
            dx = (hdr_no[-1][0] - 41.0) if hdr_no else 0.0
            bounds = [b + dx for b in base_bounds]
            if hdr_jab and hdr_no:
                bounds[0] = (hdr_no[-1][0] + hdr_jab[-1][0]) / 2.0 - 2.0

            def _col_idx(x: float) -> int:
                for i, b in enumerate(bounds):
                    if x < b:
                        return i
                return 6

            lines: list[list[Any]] = []
            for x0, y0, txt in words:
                if y0 <= hdr_y or y0 > 555:
                    continue
                if not lines or abs(y0 - lines[-1][0]) > 4.5:
                    lines.append([y0, [(x0, txt)]])
                else:
                    lines[-1][1].append((x0, txt))

            for _, ws in lines:
                cols: list[list[str]] = [[] for _ in range(7)]
                for x0, txt in sorted(ws, key=lambda x: x[0]):
                    cols[_col_idx(x0)].append(txt)
                c0 = " ".join(cols[0]).strip()
                if re.match(r"^\d{1,3}[.,]?$", c0):
                    if cur is not None:
                        entries.append(cur)
                    cur = {
                        "title": " ".join(cols[1]),
                        "edu": " ".join(cols[2]),
                        "location": " ".join(cols[3]),
                        "total": parse_int_id(" ".join(cols[4])),
                        "note": " ".join(cols[6]),
                        "page": pno,
                    }
                elif cur is not None:
                    joined_all = " ".join(" ".join(c) for c in cols).upper()
                    if "TOTAL" in joined_all and any(t.isdigit() for t in cols[4]):
                        continue
                    if "KEPALA BADAN INTELIJEN" in joined_all or "SEKRETARIS UTAMA" in joined_all:
                        continue
                    if cols[1]:
                        cur["title"] = (cur["title"] + " " + " ".join(cols[1])).strip()
                    if cols[2]:
                        cur["edu"] = (cur["edu"] + " " + " ".join(cols[2])).strip()
                    if cols[3]:
                        cur["location"] = (cur["location"] + " " + " ".join(cols[3])).strip()
                    if cols[4] and not cur["total"]:
                        cur["total"] = parse_int_id(" ".join(cols[4]))
                    if cols[6]:
                        cur["note"] = (cur["note"] + " " + " ".join(cols[6])).strip()
        if cur is not None:
            entries.append(cur)

    cleaned: list[dict[str, Any]] = []
    for item in entries:
        title = _clean_bin_ocr_text(item["title"])
        edu = _clean_bin_ocr_text(item["edu"]).replace(";", " | ")
        loc = _clean_bin_ocr_text(item["location"]) or "Badan Intelijen Negara"
        total = item["total"]
        if not title or total <= 0:
            continue
        note = _clean_bin_ocr_text(item["note"])
        cleaned.append({
            "title": title,
            "location": loc,
            "edu": edu,
            "umum": total,
            "cum": 0,
            "dis": 0,
            "papua": 0,
            "kalimantan": 0,
            "total": total,
            "page": item["page"],
            "note": f"Persyaratan khusus/keterangan: {note}" if note else None,
        })
    return cleaned


def parse_kemenag_pdf_tables(pdf_bytes: bytes) -> list[dict[str, Any]]:
    """
    Vector-grid coordinate parser for Kemenag Lampiran II Rincian Formasi PDF (171 pages,
    2,319 rows). Uses exact horizontal/vertical ruling lines from page drawings so
    multi-line Unit Penempatan and Kualifikasi Pendidikan never bleed across rows (< 1s).
    """
    default_bounds = [71.2, 187.4, 247.3, 305.5, 364.6, 545.0]
    entries: list[dict[str, Any]] = []

    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        for pno, page in enumerate(doc, start=1):
            xs: list[float] = []
            ys: list[float] = []
            for d in page.get_drawings():
                for it in d["items"]:
                    if it[0] == "re":
                        r = it[1]
                        if r.height > 50 and r.width < 5:
                            xs.append((r.x0 + r.x1) / 2.0)
                        elif r.width > 200 and r.height < 5:
                            ys.append((r.y0 + r.y1) / 2.0)

            dedup_x: list[float] = []
            for x in sorted(xs):
                if not dedup_x or x - dedup_x[-1] > 3.0:
                    dedup_x.append(x)
            dedup_y: list[float] = []
            for y in sorted(ys):
                if not dedup_y or y - dedup_y[-1] > 3.0:
                    dedup_y.append(y)

            bounds = dedup_x[1:7] if len(dedup_x) >= 7 else default_bounds
            if len(dedup_y) < 2:
                continue

            row_buckets: list[list[list[tuple[float, float, str]]]] = [
                [[] for _ in range(7)] for _ in range(len(dedup_y) - 1)
            ]
            for w in page.get_text("words"):
                xc = (w[0] + w[2]) / 2.0
                yc = (w[1] + w[3]) / 2.0
                for ri in range(len(dedup_y) - 1):
                    if dedup_y[ri] <= yc <= dedup_y[ri + 1]:
                        ci = next((i for i, b in enumerate(bounds) if xc < b), 6)
                        row_buckets[ri][ci].append((w[1], w[0], w[4]))
                        break

            for cols in row_buckets:
                cell_texts = [
                    clean_ws(" ".join(t[2] for t in sorted(cw, key=lambda t: (round(t[0] / 3.0), t[1]))))
                    for cw in cols
                ]
                if not re.match(r"^\d{1,4}$", cell_texts[0]):
                    continue
                umum = parse_int_id(cell_texts[2])
                dis = parse_int_id(cell_texts[3])
                papua = parse_int_id(cell_texts[4])
                total = umum + dis + papua
                if not cell_texts[1] or total <= 0:
                    continue
                entries.append({
                    "title": cell_texts[1],
                    "location": cell_texts[5] or "Kementerian Agama",
                    "edu": cell_texts[6],
                    "umum": umum,
                    "cum": 0,
                    "dis": dis,
                    "papua": papua,
                    "kalimantan": 0,
                    "total": total,
                    "page": pno,
                })
    return entries
