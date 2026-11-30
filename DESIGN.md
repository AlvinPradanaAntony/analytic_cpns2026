---
version: 2
name: Formasi CPNS 2026
description: Katalog independen untuk mencari formasi dan memeriksa sumber rekrutmen CPNS 2026.
colors:
  background: "#F7F7EF"
  surface: "#FFFEFB"
  ink: "#252B20"
  muted: "#595F51"
  primary: "#263923"
  dark: "#1D2D21"
  on-dark: "#E3EBD8"
  lime: "#D5EF9E"
  accent: "#3E5B31"
  tint: "#EDF1E4"
  line: "#E0E4D6"
  control-border: "#858B7B"
  success: "#E7EFDB"
  warning: "#F8EDCF"
  danger: "#8C302C"
typography:
  display:
    fontFamily: Bricolage Grotesque
    fontWeight: 700
    letterSpacing: -0.04em
  body:
    fontFamily: Inter
    fontSize: 15px
    lineHeight: 1.5
rounded:
  control: 11px
  panel: 18px
  heading: 24px
  hero: 26px
  pill: 999px
spacing:
  touch: 44px
  content: 1328px
  desktop-rail: 80px
breakpoints:
  desktop: ">1080px"
  tablet: "<=1080px"
  filters-stacked: "<=850px"
  stacked: "<=710px"
  compact: "<=480px"
  narrow: "<=360px"
motion:
  dropdown: 140ms
  control: 160ms
  entrance: 260ms
  count-up: 650ms
---

# Formasi CPNS 2026

## Arah visual

Katalog berkarakter arsip editorial untuk pelamar yang perlu membandingkan jabatan, penempatan, dan kuota sebelum membuka dokumen resmi. Permukaan putih gading memberi ruang pada informasi. Hijau hutan membingkai navigasi dan pembuka. Lime menandai aksi utama di atas permukaan gelap dan rute yang sedang dibuka.

Pola potongan menyerupai tepi lembar arsip. Takik pada tiket menyambung garis perforasi yang memisahkan jadwal dari tautan sumber. Sudut cekung pada kartu KPI membuka tempat untuk ikon, sehingga label dan angka tetap mudah dipindai. Panel data memakai bidang rata dengan pemisah tipis.

## Tata letak dan tipografi

- Lebar konten maksimal 1.328 px. Di atas 1.080 px, pil navigasi selebar 58 px mengambang di kiri viewport dengan ikon dan target sentuh 44 × 44 px. Tooltip muncul saat ikon diarahkan kursor atau difokuskan lewat keyboard dan dapat ditutup dengan Escape. Pada tablet dan ponsel, pil berpindah ke atas dengan ikon dan label teks.
- Halaman Formasi dimulai dengan judul dan jadwal, kemudian ringkasan dan daftar. Pada ponsel, tiket jadwal berada di bawah judul. Di bawah 480 px, kuota nasional memakai satu baris penuh dan dua KPI katalog berbagi baris berikutnya.
- Daftar instansi memakai dua kolom pada layar lebar dan satu kolom pada ponsel. Detail formasi dan instansi mempertahankan pola panel yang sama. Hingga 710 px, judul baris formasi menempati lebar penuh dan atribut lain ditampilkan dengan label pada dua kolom.
- Gunakan Bricolage Grotesque untuk judul dan angka ringkasan. Gunakan Inter untuk kontrol, isi, dan tabel. Tanggal, kuota, dan nomor halaman memakai angka tabular. Font tersedia lokal dengan cadangan sistem.

## Data dan komponen

- Ikon antarmuka memakai Lucide React dengan ukuran dasar 20 px dan ketebalan garis 1,7. Navbar memakai `BriefcaseBusiness` untuk Formasi, `Building` untuk Instansi, dan `Server` untuk SSCASN. Pada rute aktif, bidang ikon terisi warna hijau gelap dengan opasitas 34% di atas latar lime. Rute lain memakai ikon garis. Logo instansi dan ilustrasi keadaan kosong memakai aset masing-masing.
- Kuota nasional bersumber dari pengumuman pembukaan. Jumlah entri dan cakupan instansi berasal dari katalog yang sedang dimuat. Tampilkan waktu pemeriksaan di dekat ringkasan. Status jadwal mengikuti tanggal Jakarta dan mengarah ke sumber SSCASN.
- Pencarian nama jabatan menerima kata kunci dan menawarkan saran. Filter instansi, penempatan, jenis kebutuhan, jenjang, dan jurusan membuka panel pilihan yang bisa ditelusuri dengan mengetik atau menekan panah. Enter memilih opsi dan Escape menutup panel. Jurusan mengikuti jenjang yang dipilih.
- Daftar utama menyimpan pencarian, filter, dan nomor halaman di URL. Perubahan filter kembali ke halaman pertama. Setiap halaman merender maksimal 12 baris. Katalog memuat indeks pencarian terlebih dahulu dan meminta rincian formasi saat pengguna membuka detail. Aset statis berasal dari snapshot katalog yang sama.
- Direktori menampilkan logo resmi dalam warna asli, dengan nama lengkap instansi di sampingnya. Simpan aset WebP di `public/logos` dan URL asal di `src/agency-logos.json`. Gunakan singkatan instansi jika aset tidak tersedia.
- Pembacaan sumber dan sinkronisasi menempatkan spinner di tombol yang sedang berjalan serta memberi status dalam teks. Gunakan skeleton shimmer pada area yang menunggu data. Keadaan kosong memusatkan ilustrasi arsip SVG, judul, penjelasan, dan tindakan pemulihan.
- Bedakan status pengumuman, salinan SSCASN, dan simulasi dengan teks. Gunakan “Belum terverifikasi” saat data sumber belum tersedia.
- Tampilkan status pengumuman di kanal resmi instansi dan status tampil di SSCASN sebagai dua badge di direktori dan detail instansi. Badge boleh turun ke baris berikutnya pada layar sempit.

## Gerak dan aksesibilitas

Gunakan Motion untuk masuknya pembuka serta transisi panel dan dropdown. Gerak menjelaskan perubahan antarmuka. Jaga fokus tetap terlihat, beri label permanen pada kolom isian, dan pertahankan urutan keyboard sesuai tampilan. Ikuti preferensi pengurangan gerak dari perangkat, termasuk pada skeleton dan spinner.

Angka ringkasan bergerak dari nol saat pertama terlihat. Pada kartu instansi, angka total tetap. Pembaca layar dan pengguna yang memilih pengurangan gerak langsung menerima nilai akhir.

## Implementasi Tailwind CSS v4

- Token tema berada di `src/tailwind.css`. Gunakan utility semantik seperti `bg-surface`, `text-muted`, `border-line`, `font-display`, `rounded-panel`, dan `min-h-touch`. Token `neutral`, `success`, `warning`, dan `danger` punya pasangan warna latar, teks, atau garis sesuai peran statusnya.
- Gunakan utility bawaan untuk komposisi dan state interaksi. Skala jarak dasar memakai 4 px. Varian breakpoint pada tabel token mempertahankan ambang katalog. Pada 850 px, lima filter bertumpuk menjadi tiga kolom. Pada 480 px, filter memakai dua kolom. Pada 360 px, jarak navigasi dan daftar sinkronisasi menyesuaikan lebar layar.
- Komponen bersama berada di `src/ui/`. Gunakan `Button` untuk tindakan, `ActionLink` untuk navigasi bergaya tombol, `Panel` untuk permukaan, serta `Pill`, `Field`, dan `Skeleton` sesuai perannya. Varian tombol dan tautan aksi memakai `primary`, `quiet`, dan `lime`. Varian label status memakai `neutral`, `success`, dan `warning`.
- Kartu dan tabel yang mengenal data domain berada di fitur pemiliknya. `AgencyCard` dipakai di direktori, `StatCard` menyusun ringkasan, dan `FormationTable` dipakai pada daftar utama serta hasil di detail instansi dan SSCASN. `App.tsx` memilih halaman, sementara navigasi dan sesi katalog berada di `src/app/`.
- Token khusus menyimpan komposisi yang membentuk identitas katalog, termasuk gradasi hijau pembuka, pola dan mask tiket, bayangan sudut cekung KPI, serta shimmer untuk area yang menunggu data. Gaya tiap komponen dirangkai di React dengan utility Tailwind.
