# Formasi CPNS 2026

Katalog independen untuk menelusuri formasi, pengumuman instansi, dan dokumen seleksi CPNS 2026. Desain antarmuka mengikuti [DESIGN.md](DESIGN.md).

## Menjalankan proyek (Web + FastAPI Scrapling + Neon PostgreSQL)

Gunakan Node.js 22.12+ atau 24 dan Python 3.12+ dengan dependensi di [scraper/requirements.txt](scraper/requirements.txt). Pastikan `DATABASE_URL` pada `.env` sudah diisi dengan connection string Neon PostgreSQL.

1. Jalankan migrasi & pembaruan data awal ke Neon PostgreSQL (mengambil data aktual instansi dan sinkronisasi SSCASN):

```sh
python -m scraper.cli refresh-all
```

2. Jalankan backend FastAPI (port `8787`, membaca `.env` otomatis dan terhubung langsung ke Neon PostgreSQL, dilengkapi parser `PyMuPDF`, `httpx.AsyncClient` + Scrapling `AsyncFetcher`/`DynamicFetcher`, single-flight lock, `pg_advisory_xact_lock`, dan cron 5 jam):

```sh
python -m scraper.server
```

3. Jalankan frontend Vite (port `5173`, terhubung langsung ke backend melalui `VITE_API_BASE` di `.env`, misalnya `VITE_API_BASE=http://127.0.0.1:8787`):

```sh
npm ci
npm run dev
```

Panduan deploy produksi (**Vercel** + **Hugging Face Docker Space** + **Neon PostgreSQL**) tersimpan di workspace lokal pada `../workspace/docs/DEPLOY-VERCEL-HF-NEON.md`.

Tetapkan `CRON_SECRET` yang sama di backend dan GitHub Actions untuk mengaktifkan refresh melalui endpoint cron. Cron internal tetap berjalan sesuai interval backend.

Gunakan `npm run lint` untuk memeriksa kode frontend, `npm run build` untuk menghasilkan `dist/`, `npm run preview` untuk pratinjau produksi, dan `python -B -m pytest -q -o "cache_dir=../workspace/qa/.pytest_cache"` untuk menguji modul Scrapling. Lihat [aturan proyek](AGENTS.md) untuk penempatan artefak pengembangan.

Setel `TEST_DATABASE_URL` ke database PostgreSQL pengujian untuk menjalankan tes integrasi SQL. Tes memakai skema sementara dan menghapusnya setelah selesai.

## Sumber data

- Seluruh data instansi, formasi, dan laporan sinkronisasi SSCASN disimpan dan dibaca langsung dari **Neon PostgreSQL** (`catalog_meta`, `agencies`, `formasi`, `sync_reports`, `sscasn_cache`) tanpa data dummy atau fallback JSON lokal.
- Jika database belum memiliki data, antarmuka menampilkan *empty state* hingga proses `refresh-all` atau **Sinkronkan SSCASN** dijalankan.
- Tautan pengumuman dan lampiran mengarah langsung ke dokumen penerbit. Proses pendaftaran dilakukan melalui [SSCASN resmi](https://sscasn.bkn.go.id/).
