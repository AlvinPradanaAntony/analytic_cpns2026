# Aturan kerja Formasi CPNS 2026

Saat bekerja dari root repositori ini, gunakan `../workspace/` untuk semua artefak pengembangan lokal. Baca [panduan workspace](../workspace/AGENTS.md) dan pilih folder berdasarkan fungsi sebelum menjalankan alat atau membuat file.

- Simpan dokumentasi kerja di `../workspace/docs/`, hasil audit di `../workspace/audits/`, serta hasil pengujian dan rekaman browser di `../workspace/qa/`.
- Arahkan keluaran, cache, profil browser, dan file sementara ke workspace dengan opsi alat yang tersedia. Jika alat memakai nama folder tetap, jalankan dari direktori khusus alat di workspace dengan target proyek yang eksplisit jika didukung. Bila alat wajib berjalan dari root, gunakan folder bawaannya sementara dan pindahkan hasilnya setelah proses selesai.
- Simpan kode aplikasi, aset runtime, sumber pengujian regresi, spesifikasi desain aktif, dan konfigurasi yang diperlukan untuk build, CI, serta deploy di repositori. `dist/` adalah keluaran build yang dibaca Vercel.
- Sebelum selesai, periksa root dan `git status --short` untuk memastikan artefak lokal tersimpan di workspace.

## Graphify

Untuk memahami arsitektur, alur, atau relasi antarsimbol, jalankan kueri Graphify terlebih dahulu sebelum memakai `rg` atau `grep`. Graf proyek tersimpan di `../workspace/architecture/graphify-out/graph.json`. Dari root repositori, ubah jalur itu menjadi absolut sebelum meneruskannya ke Graphify.

```powershell
$graph = (Get-Item -LiteralPath '../workspace/architecture/graphify-out/graph.json' -ErrorAction Stop).FullName
graphify query "Bagaimana alur sinkronisasi SSCASN?" --graph $graph
```

Ganti pertanyaan contoh dengan pertanyaan yang sedang dikerjakan. Gunakan hasil kueri untuk membuka berkas sumber yang relevan. Gunakan pencarian teks terarah jika graf tidak tersedia, kueri gagal, atau hasilnya belum menjawab pertanyaan.

Setelah mengubah kode, perbarui graf dengan `extract --code-only` dan `cluster-only` sesuai [panduan workspace](../workspace/AGENTS.md#perintah-dari-root-repositori). Gunakan root repositori sebagai sumber dan `../workspace/architecture/` sebagai direktori keluaran.
