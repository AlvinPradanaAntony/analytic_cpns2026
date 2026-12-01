from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

FetchStrategy = Literal[
    "kemenkum",
    "bpk",
    "kemenham",
    "ma",
    "kejaksaan",
    "kemenkop",
    "kemenhut",
    "bssn",
    "bpkp",
    "kkp",
    "kemendikdasmen",
    "bin",
    "kemenag",
    "kemenkeu_api",
    "portal",
]


@dataclass(frozen=True)
class AgencySpec:
    id: str
    name: str
    short: str
    group: str
    sscasn_name: str
    url: str
    source: str
    strategy: FetchStrategy
    use_browser: bool = False


# Verified 24 central government agencies for CPNS 2026
# Sources:
# 1. https://sscasn.bkn.go.id/_astro/logos.CnnXZVhS.js (Seleksi CASN Nasional 2026 / PHTC)
# 2. Surat Dinas BKN Nomor 7758/B-KS.04.01/SD/K/2026 (24 November 2026)
AGENCY_REGISTRY: tuple[AgencySpec, ...] = (
    AgencySpec(
        id="kemenkum",
        name="Kementerian Hukum",
        short="Kemenkum",
        group="Kementerian",
        sscasn_name="Kementerian Hukum",
        url="https://casn.kemenkum.go.id/pengumuman/pengumuman-seleksi-pengadaan-cpns-kementerian-hukum-t-a-2026",
        source="https://casn.kemenkum.go.id/download/1",
        strategy="kemenkum",
    ),
    AgencySpec(
        id="kemenham",
        name="Kementerian Hak Asasi Manusia",
        short="KemenHAM",
        group="Kementerian",
        sscasn_name="Kementerian Hak Asasi Manusia",
        url="https://kemenham.go.id/seleksi-cpns-2026",
        source="https://cdn3.kemenham.go.id/Pengumuman%20Pengadaan%20CPNS%20Kementerian%20HAM%20TA%202026.pdf",
        strategy="kemenham",
    ),
    AgencySpec(
        id="ma",
        name="Mahkamah Agung Republik Indonesia",
        short="Mahkamah Agung",
        group="Lembaga",
        sscasn_name="Mahkamah Agung RI",
        url="https://rekrutmen.mahkamahagung.go.id/index.php/pengumuman/cpns2026-",
        source="https://www.mahkamahagung.go.id/cms/media/15387",
        strategy="ma",
    ),
    AgencySpec(
        id="kejaksaan",
        name="Kejaksaan Republik Indonesia",
        short="Kejaksaan RI",
        group="Lembaga",
        sscasn_name="Kejaksaan Republik Indonesia",
        url="https://rekrutmen.kejaksaan.go.id/pengumuman/detail/pelaksanaan-seleksi-pengadaan-calon-pegawai-negeri-sipil-kejaksaan-republik-indonesia-tahun-anggaran-2026",
        source="https://rekrutmen.kejaksaan.go.id/media/pengumuman/2026/PENG-1_2026_Pengadaan_CPNS_2026_signed.pdf",
        strategy="kejaksaan",
    ),
    AgencySpec(
        id="bpk",
        name="Badan Pemeriksa Keuangan",
        short="BPK",
        group="Lembaga",
        sscasn_name="Badan Pemeriksa Keuangan",
        url="https://rekrutmen-asn.bpk.go.id/periode/2026/",
        source="https://rekrutmen-asn.bpk.go.id/wp-content/uploads/2026/11/1-S.Peng-Pengumuman-Tentang-Pengadaan-Calon-Pegawai-Negeri-Sipil-Pada-Pelaksana-Badan-Pemeriksa-Keuangan-TA-2026.pdf",
        strategy="bpk",
    ),
    AgencySpec(
        id="kemenkop",
        name="Kementerian Koperasi",
        short="Kemenkop",
        group="Kementerian",
        sscasn_name="Kementerian Koperasi",
        url="https://pengumuman-cpns2026.kop.go.id/",
        source="https://berkas.kop.go.id/Pengumuman_Seleksi_CalonPNS_2026.pdf",
        strategy="kemenkop",
    ),
    AgencySpec(
        id="kemenhut",
        name="Kementerian Kehutanan",
        short="Kemenhut",
        group="Kementerian",
        sscasn_name="Kementerian Kehutanan",
        url="https://casn.kehutanan.go.id/index.html",
        source="https://casn.kehutanan.go.id/assets/data/formasi-cpns.json",
        strategy="kemenhut",
    ),
    AgencySpec(
        id="bssn",
        name="Badan Siber dan Sandi Negara",
        short="BSSN",
        group="Lembaga",
        sscasn_name="Badan Siber dan Sandi Negara",
        url="https://www.bssn.go.id/cpns-bssn-2026/",
        source="https://www.bssn.go.id/media/uploads/2026/11/PUM-Seleksi-Pengadaan-CPNS-BSSN-TA-2026_revisi-BKN.pdf",
        strategy="bssn",
    ),
    AgencySpec(
        id="bpkp",
        name="Badan Pengawasan Keuangan dan Pembangunan",
        short="BPKP",
        group="Lembaga",
        sscasn_name="Badan Pengawasan Keuangan dan Pembangunan",
        url="https://rekrutmen.bpkp.go.id/rekrutmen/cpns-2026",
        source="https://storage-sdm.bpkp.go.id/rekrutmen/cms-public/manifest.json",
        strategy="bpkp",
    ),
    AgencySpec(
        id="kkp",
        name="Kementerian Kelautan dan Perikanan",
        short="KKP",
        group="Kementerian",
        sscasn_name="Kementerian Kelautan dan Perikanan",
        url="https://sdmao.kkp.go.id/article/pengumuman/",
        source="https://portal-repo.kkp.go.id/s/iSdYzTWWjiHWk2A/download",
        strategy="kkp",
    ),
    AgencySpec(
        id="polri",
        name="Kepolisian Negara Republik Indonesia",
        short="Polri",
        group="Lembaga",
        sscasn_name="Kepolisian Negara",
        url="https://penerimaan.polri.go.id/",
        source="https://sscasn.bkn.go.id/daftar-formasi",
        strategy="portal",
    ),
    AgencySpec(
        id="kemenkes",
        name="Kementerian Kesehatan",
        short="Kemenkes",
        group="Kementerian",
        sscasn_name="Kementerian Kesehatan",
        url="https://casn.kemkes.go.id/",
        source="https://casn.kemkes.go.id/",
        strategy="portal",
    ),
    AgencySpec(
        id="kemdiktisaintek",
        name="Kementerian Pendidikan Tinggi, Sains, dan Teknologi",
        short="Kemdiktisaintek",
        group="Kementerian",
        sscasn_name="Kementerian Pendidikan Tinggi, Sains, dan Teknologi",
        url="https://osdm.kemdiktisaintek.go.id/pengadaan/casn.php",
        source="https://osdm.kemdiktisaintek.go.id/pengadaan/pengumuman.php",
        strategy="portal",
    ),
    AgencySpec(
        id="kemendikdasmen",
        name="Kementerian Pendidikan Dasar dan Menengah",
        short="Kemendikdasmen",
        group="Kementerian",
        sscasn_name="Kementerian Pendidikan Dasar dan Menengah",
        url="https://casn.kemendikdasmen.go.id/cpns/cpns2026",
        source="https://casn.kemendikdasmen.go.id/download/pdf/casn2026/Pengumuman%20Pengadaan%20CPNS%20TA%202026_lamp2.pdf",
        strategy="kemendikdasmen",
    ),
    AgencySpec(
        id="kemenag",
        name="Kementerian Agama",
        short="Kemenag",
        group="Kementerian",
        sscasn_name="Kementerian Agama",
        url="https://kemenag.go.id/informasi/pengumuman-pengadaan-calon-pegawai-negeri-sipil-kementerian-agama-republik-indonesia-tahun-anggaran-2026",
        source="https://cms2025.kemenag.go.id/storage/files/Pengumuman%20tentang%20Pengadaan%20Calon%20Pegawai%20Negeri%20Sipil%20Kementerian%20Agama%20Tahun%20Anggaran%202026.pdf",
        strategy="kemenag",
    ),
    AgencySpec(
        id="kemenkeu",
        name="Kementerian Keuangan",
        short="Kemenkeu",
        group="Kementerian",
        sscasn_name="Kementerian Keuangan",
        url="https://rekrutmen.kemenkeu.go.id/pengumuman",
        source="https://rekrutmen.kemenkeu.go.id/api/Pengumuman",
        strategy="kemenkeu_api",
    ),
    AgencySpec(
        id="kementan",
        name="Kementerian Pertanian",
        short="Kementan",
        group="Kementerian",
        sscasn_name="Kementerian Pertanian",
        url="https://casn.pertanian.go.id/",
        source="https://casn.pertanian.go.id/",
        strategy="portal",
    ),
    AgencySpec(
        id="bps",
        name="Badan Pusat Statistik",
        short="BPS",
        group="Lembaga",
        sscasn_name="Badan Pusat Statistik",
        url="https://casn.bps.go.id/",
        source="https://casn.bps.go.id/",
        strategy="portal",
    ),
    AgencySpec(
        id="bgn",
        name="Badan Gizi Nasional",
        short="BGN",
        group="Lembaga",
        sscasn_name="Badan Gizi Nasional",
        url="https://www.bgn.go.id/news/pengumuman/",
        source="https://www.bgn.go.id/news/pengumuman/",
        strategy="portal",
    ),
    AgencySpec(
        id="bin",
        name="Badan Intelijen Negara",
        short="BIN",
        group="Lembaga",
        sscasn_name="Badan Intelijen Negara",
        url="https://www.bin.go.id/karir",
        source="https://drive.google.com/file/d/1w_lcSryLWNDhe36kPOgWHBVIncdXWCEY/view",
        strategy="bin",
    ),
    AgencySpec(
        id="kemenimipas",
        name="Kementerian Imigrasi dan Pemasyarakatan",
        short="Kemenimipas",
        group="Kementerian",
        sscasn_name="Kementerian Imigrasi dan Pemasyarakatan",
        url="https://seleksicasn.kemenimipas.go.id/",
        source="https://seleksicasn.kemenimipas.go.id/lampiran/3/lihat",
        strategy="portal",
    ),
    AgencySpec(
        id="kemendukbangga",
        name="Kementerian Kependudukan dan Pembangunan Keluarga / BKKBN",
        short="Kemendukbangga",
        group="Kementerian",
        sscasn_name="Kementerian Kependudukan Dan Pembangunan Keluarga/Badan Kependudukan Dan Keluarga Berencana Nasional",
        url="https://www.kemendukbangga.go.id/",
        source="https://www.kemendukbangga.go.id/",
        strategy="portal",
    ),
    AgencySpec(
        id="kemlu",
        name="Kementerian Luar Negeri",
        short="Kemlu",
        group="Kementerian",
        sscasn_name="Kementerian Luar Negeri",
        url="https://e-casn.kemlu.go.id/",
        source="https://e-casn.kemlu.go.id/",
        strategy="portal",
    ),
    AgencySpec(
        id="kemenpora",
        name="Kementerian Pemuda dan Olahraga",
        short="Kemenpora",
        group="Kementerian",
        sscasn_name="Kementerian Pemuda dan Olahraga",
        url="https://www.kemenpora.go.id/pengumuman",
        source="https://www.kemenpora.go.id/pengumuman",
        strategy="portal",
    ),
)

AGENCIES_BY_ID: dict[str, AgencySpec] = {spec.id: spec for spec in AGENCY_REGISTRY}
AGENCIES_BY_SSCASN_NAME: dict[str, AgencySpec] = {
    spec.sscasn_name.strip().lower(): spec for spec in AGENCY_REGISTRY
}

SSCASN_ALIASES: dict[str, str] = {
    "kejaksaan agung": "kejaksaan",
    "kejaksaan ri": "kejaksaan",
    "mahkamah agung": "ma",
    "mahkamah agung ri": "ma",
    "kepolisian negara republik indonesia": "polri",
    "kepolisian negara": "polri",
    "kementerian kependudukan dan pembangunan keluarga": "kemendukbangga",
    "bkkbn": "kemendukbangga",
}


def resolve_sscasn_agency(instansi_name: str) -> AgencySpec | None:
    """Match an SSCASN agency label to a verified AgencySpec."""
    key = " ".join((instansi_name or "").strip().lower().split())
    if not key:
        return None
    if key in AGENCIES_BY_SSCASN_NAME:
        return AGENCIES_BY_SSCASN_NAME[key]
    alias_id = SSCASN_ALIASES.get(key)
    if alias_id:
        return AGENCIES_BY_ID.get(alias_id)
    matches = [
        spec for spec_name, spec in AGENCIES_BY_SSCASN_NAME.items()
        if key in spec_name or spec_name in key
    ]
    return matches[0] if len(matches) == 1 else None
