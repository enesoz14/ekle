"""UCUNCU_TARAF_LISANSLARI.txt dosyasını DERLENMİŞ paketten üretir.

Kullanım (paket üretildikten sonra, paketi üreten sanal ortamla):
    .venv\\Scripts\\python.exe scripts\\lisans_topla.py [--paket dist\\EKLE] [--cikti UCUNCU_TARAF_LISANSLARI.txt]

Pakete neyin girdiği ``_internal`` klasöründen ve iki exe içindeki PYZ arşivinden okunur; kurulu olup pakete
girmeyen dağıtımlar listeye girmez. Sahibi ya da lisansı bulunamayan bir bileşen varsa betik hata verir.
"""

from __future__ import annotations

import argparse
import re
import sys
from importlib.metadata import Distribution, distributions
from pathlib import Path

KOK = Path(__file__).resolve().parent.parent
EXELER = ("EKLE.exe", "EKLE-mcp.exe")
KENDI_DOSYALAR = {"LICENSE", "UCUNCU_TARAF_LISANSLARI.txt"}   # EKLE'nin kendi lisansı ve bu betiğin çıktısı
CIZGI = "=" * 100

#: METADATA'sı eksik ya da belirsiz olan dağıtımların lisansı (lisans dosyalarına bakılarak).
LISANS_DUZELTME = {
    "cryptography": "Apache-2.0 OR BSD-3-Clause",
    "extract-msg": "GPL-3.0",
    "pcodedmp": "GPL-3.0",
    "pymupdf": "AGPL-3.0 (ya da Artifex ticari lisansı)",
    "pyqt6": "GPL-3.0-only",
    "pyqt6-qt6": "LGPL-3.0",
    "rtfde": "LGPL-3.0",
    "colorama": "BSD-3-Clause",
    "lxml": "BSD-3-Clause",
    "olefile": "BSD-2-Clause",
    "oletools": "BSD-2-Clause",
    "pyinstaller": "GPL-2.0-or-later (paketlenen programlar için istisnalı)",
    "pyinstaller-hooks-contrib": "Apache-2.0 (çalışma anı kancaları)",
    "pywin32": "PSF-2.0 ve BSD",
}

#: AGPL-3.0 ile birlikte dağıtılamayacak lisans adları.
UYUMSUZ = re.compile(r"GPL-2\.0-only|GPLv2 only|SSPL|BUSL|CDDL|EPL-|CC-BY-NC|proprietary", re.IGNORECASE)


def _ad(dagitim: Distribution) -> str:
    return dagitim.metadata["Name"]


def _anahtar(ad: str) -> str:
    return re.sub(r"[-_.]+", "-", ad).lower()


def _oku(yol: Path) -> str:
    ham = yol.read_bytes()
    try:
        metin = ham.decode("utf-8-sig")
    except UnicodeDecodeError:
        metin = ham.decode("cp1252", errors="replace")
    return metin.replace("\r\n", "\n").replace("\f", "").strip()


# ---------------------------------------------------------------- paket içeriği
def paket_icerigi(paket: Path) -> tuple[set[str], list[str]]:
    """(iki exe'nin PYZ modül adları, _internal altındaki dosyalar)."""
    from PyInstaller.archive.readers import CArchiveReader

    moduller: set[str] = set()
    for ad in EXELER:
        arsiv = CArchiveReader(str(paket / ad))
        pyz = [n for n in arsiv.toc if n.lower().endswith(".pyz")][0]
        moduller |= set(arsiv.open_embedded_archive(pyz).toc)
    ic = paket / "_internal"
    dosyalar = sorted(p.relative_to(ic).as_posix() for p in ic.rglob("*") if p.is_file())
    return moduller, dosyalar


def _python_dosyasi(dosya: str) -> bool:
    """Python kurulumundan (ya da onun DLL bağımlılıklarından) gelen dosya mı?"""
    if dosya == "base_library.zip":
        return True
    if "/" in dosya:
        return False
    if re.match(r"(?i)(vcruntime|msvcp)\d+.*\.dll$|lib(crypto|ssl)-3.*\.dll$", dosya):
        return True
    taban = Path(sys.base_prefix)
    return (taban / dosya).is_file() or (taban / "DLLs" / dosya).is_file()


def paketteki_dagitimlar(moduller: set[str], dosyalar: list[str]) -> list[Distribution]:
    """Modülleri ve dosyaları dağıtımlara eşler; sahibi bulunamayan varsa SystemExit."""
    sahip: dict[str, Distribution] = {}
    kurulu = list(distributions())
    # setuptools'un içinde taşıdığı paketler kendi lisanslarıyla ayrıca listelenir.
    for d in list(kurulu):
        if _anahtar(_ad(d)) == "setuptools":
            kurulu += list(distributions(path=[str(d.locate_file("setuptools/_vendor"))]))
    for d in kurulu:
        kok = Path(str(d.locate_file("")))
        onek = "setuptools/_vendor/" if kok.name == "_vendor" else ""
        for f in d.files or []:
            sahip[(onek + str(f).replace("\\", "/")).lower()] = d

    bulunan: dict[str, Distribution] = {}
    sahipsiz: list[str] = []

    def ekle(d: Distribution) -> None:
        bulunan[_anahtar(_ad(d))] = d

    for modul in sorted(moduller):
        ust = modul.split(".")[0]
        if ust == "src" or ust in sys.stdlib_module_names or ust.startswith(("pyi", "_pyi")):
            continue
        yol = modul.replace(".", "/").lower()
        adaylar = [kok + yol + son
                   for kok in ("", "win32/", "win32/lib/", "pythonwin/")
                   for son in (".py", "/__init__.py", ".pyd", ".cp312-win_amd64.pyd")]
        d = next((sahip[a] for a in adaylar if a in sahip), None)
        if d is not None:
            ekle(d)
        elif not any(a.startswith(kok + yol + "/") for a in sahip for kok in ("", "win32/", "pythonwin/")):
            sahipsiz.append(modul)   # ad alanı paketi de değil

    for dosya in dosyalar:
        if dosya in KENDI_DOSYALAR or dosya.startswith(("src/", "tessdata/")) or _python_dosyasi(dosya):
            continue
        d = sahip.get(dosya.lower())
        if d is not None:
            ekle(d)
        else:
            sahipsiz.append(dosya)

    # Başlatıcı ve çalışma anı kancaları her pakette vardır (PYZ dışında durur).
    for d in kurulu:
        if _anahtar(_ad(d)) in ("pyinstaller", "pyinstaller-hooks-contrib"):
            ekle(d)

    if sahipsiz:
        raise SystemExit("HATA: pakette sahibi (dolayısıyla lisansı) bilinmeyen parçalar var:\n  "
                         + "\n  ".join(sahipsiz[:60]))
    return [bulunan[k] for k in sorted(bulunan)]


# ---------------------------------------------------------------- dağıtım bilgileri
def lisans_adi(d: Distribution) -> str:
    if _anahtar(_ad(d)) in LISANS_DUZELTME:
        return LISANS_DUZELTME[_anahtar(_ad(d))]
    m = d.metadata
    if m.get("License-Expression"):
        return m["License-Expression"]
    kisa = (m.get("License") or "").strip()
    if kisa and "\n" not in kisa and len(kisa) <= 60:
        return kisa
    siniflar = [c.split("::")[-1].strip() for c in m.get_all("Classifier", []) if c.startswith("License ::")]
    if siniflar:
        return ", ".join(siniflar)
    raise SystemExit(f"HATA: {_ad(d)} için lisans adı bulunamadı (LISANS_DUZELTME tablosuna ekleyin).")


def lisans_dosyalari(d: Distribution, moduller: set[str]) -> list[tuple[str, str]]:
    """dist-info içindeki lisans/bildirim dosyaları ile pakete giren alt paketlerin kendi lisansları."""
    sonuc: list[tuple[str, str]] = []
    for f in d.files or []:
        yol = str(f).replace("\\", "/")
        ad = yol.rsplit("/", 1)[-1]
        if not re.search(r"(?i)licen[cs]e|copying|notice", ad) or ad.lower().endswith((".py", ".pyc", ".pyd")):
            continue
        klasor = yol.rsplit("/", 1)[0] if "/" in yol else ""
        bilgi = ".dist-info" in yol
        alt_paket = klasor.replace("/", ".") in moduller and "/" in klasor
        if bilgi or alt_paket:
            tam = Path(str(d.locate_file(f)))
            if tam.is_file():
                sonuc.append((yol, _oku(tam)))
    if not sonuc:
        raise SystemExit(f"HATA: {_ad(d)} {d.version} pakette ama lisans metni bulunamadı.")
    return sorted(sonuc)


def telif(d: Distribution, metinler: list[tuple[str, str]]) -> str:
    satirlar: list[str] = []
    for yol, metin in metinler:
        if "3RD-PARTY" in yol or "_vendor/" in yol:   # birlikte gelen başka kitaplıkların telifleri
            continue
        for satir in metin.splitlines():
            s = satir.strip(" \t#*")
            if (re.match(r"(?i)(portions )?(copyright\b|\(c\) |© )", s) and re.search(r"(19|20)\d\d|^Copyright \(c\) [A-Z]", s)
                    and not re.search(r"Free Software Foundation|<copyright holders>|name of copyright owner", s)
                    and s not in satirlar):
                satirlar.append(s)
    if satirlar:
        return "; ".join(satirlar[:3])
    m = d.metadata
    yazar = m.get("Author") or m.get("Author-email") or m.get("Maintainer-email") or ""
    yazar = re.sub(r"\s*<[^>]*>|\"", "", yazar).strip()
    return f"Copyright (c) {yazar or _ad(d) + ' geliştiricileri'}"


def adres(d: Distribution) -> str:
    m = d.metadata
    baglantilar = dict(p.split(",", 1) for p in m.get_all("Project-URL", []) if "," in p)
    baglantilar = {k.strip().lower(): v.strip() for k, v in baglantilar.items()}
    for anahtar in ("homepage", "home", "source", "source code", "repository"):
        if anahtar in baglantilar:
            return baglantilar[anahtar]
    return m.get("Home-page") or f"https://pypi.org/project/{_ad(d)}/{d.version}/"


# ---------------------------------------------------------------- yazım
def kaynak_kodu_bolumu(surumler: dict[str, str], copyleft: list[tuple[str, str, str]]) -> str:
    import pymupdf

    qt = surumler["pyqt6-qt6"]
    qt_ana = ".".join(qt.split(".")[:2])
    opencv = ".".join(surumler["opencv-python-headless"].split(".")[:3])
    satirlar = [
        "KAYNAK KODU", CIZGI,
        "EKLE'nin kendi kaynak kodu: https://github.com/enesoz14/ekle",
        "",
        "GPL, AGPL, LGPL ve MPL lisanslı bileşenlerin bu pakette kullanılan sürümlerinin kaynak kodu:",
        "",
    ]
    for ad, surum, lisans in copyleft:
        satirlar.append(f"- {ad} {surum} ({lisans}): https://pypi.org/project/{ad}/{surum}/#files")
    satirlar += [
        f"- Qt {qt} (LGPL-3.0): https://download.qt.io/archive/qt/{qt_ana}/{qt}/",
        f"- MuPDF {pymupdf.mupdf_version} (AGPL-3.0): "
        f"https://github.com/ArtifexSoftware/mupdf/releases/tag/{pymupdf.mupdf_version} ve https://mupdf.com/",
        "- FFmpeg (LGPL-2.1, OpenCV ile gelen cv2/opencv_videoio_ffmpeg*.dll): https://ffmpeg.org/releases/ ve "
        "OpenCV'nin derleme tarifi "
        f"https://github.com/opencv/opencv/tree/{opencv}/3rdparty/ffmpeg",
        "",
        "Qt ve FFmpeg ayrı DLL dosyalarıdır; aynı arayüzü sağlayan kendi derlemenizle değiştirebilirsiniz.",
        "Bu adreslerden kaynağa ulaşamazsanız yukarıdaki EKLE deposunda bir konu (Issues) açın.",
    ]
    return "\n".join(satirlar)


def elle_eklenenler(surumler: dict[str, str], openssl_surumleri: list[str], metinler: dict[str, str]) -> list[str]:
    """Paketteki dağıtım kaydı olmayan parçalar. ``metinler``: ortak lisans metinleri."""
    import pymupdf

    python = ".".join(str(x) for x in sys.version_info[:3])

    def bolum(baslik: str, govde: str) -> str:
        return f"{CIZGI}\n{baslik}\n{CIZGI}\n{govde.strip()}"

    return [
        bolum(f"Python {python} (PSF-2.0)",
              "Copyright (c) 2001 Python Software Foundation. All rights reserved.\nhttps://www.python.org/\n"
              "Aşağıdaki metin, Python ile birlikte gelen kitaplıkların (libffi, bzip2, xz, zlib, expat, "
              "libmpdec ve diğerleri) bildirimlerini de içerir.\n\n" + metinler["python"]),
        bolum(f"Qt {surumler['pyqt6-qt6']} (LGPL-3.0)",
              "Copyright (C) The Qt Company Ltd. and other contributors.\nhttps://www.qt.io/\n"
              "Qt'nin içinde kullandığı üçüncü taraf kodların (PDFium dahil) listesi: "
              "https://doc.qt.io/qt-6/licenses-used-in-qt.html\n"
              "Qt klasöründeki opengl32sw.dll Mesa yazılım çizicisidir (MIT, https://mesa3d.org/).\n"
              "LGPL-3.0, GPL-3.0'a ek izinlerdir; GPL-3.0 metni PyQt6 bölümündedir.\n\n" + metinler["lgpl3"]),
        bolum(f"MuPDF {pymupdf.mupdf_version} (AGPL-3.0)",
              "Copyright (C) Artifex Software, Inc.\nhttps://mupdf.com/\n"
              "PyMuPDF'in içindeki PDF motorudur. AGPL sürüm 3 tam metni: programla birlikte gelen LICENSE "
              "(kurulum klasöründe LISANS.txt) dosyası."),
        bolum("OpenSSL " + ", ".join(openssl_surumleri) + " (Apache-2.0)",
              "Copyright (c) 1998-2026 The OpenSSL Authors. All rights reserved.\nhttps://www.openssl.org/\n\n"
              + metinler["apache"]),
        bolum("Tesseract dil verisi: tessdata/ (tur, eng, osd) (Apache-2.0)",
              "Copyright Google Inc. ve Tesseract katkıcıları.\nhttps://github.com/tesseract-ocr/tessdata\n"
              "Lisans metni: OpenSSL bölümündeki Apache License 2.0."),
        bolum("OpenCV ile birlikte gelen kitaplıklar (cv2/LICENSE-3RD-PARTY.txt)", metinler["opencv3"]),
        bolum("Microsoft Visual C++ çalışma zamanı (vcruntime*.dll, msvcp*.dll)",
              "Copyright (c) Microsoft Corporation.\nMicrosoft'un yeniden dağıtım koşullarıyla verilen sistem "
              "kitaplıklarıdır.\nhttps://learn.microsoft.com/cpp/windows/redistributing-visual-cpp-files"),
    ]


ISTEGE_BAGLI = f"""{CIZGI}
KURULUMDA İSTEĞE BAĞLI İNDİRİLEN, PAKETE DAHİL OLMAYAN PROGRAMLAR
{CIZGI}
Bunlar EKLE ile birlikte dağıtılmaz; siz onaylarsanız kendi yayıncılarından indirilir ve kendi lisansları geçerlidir.

- Ollama (MIT): https://ollama.com/
- Tesseract OCR (Apache-2.0): https://github.com/UB-Mannheim/tesseract
- LibreOffice (MPL-2.0): https://www.libreoffice.org/
- qwen2.5:7b ve qwen2.5:14b modelleri (Apache-2.0): https://ollama.com/library/qwen2.5
- bge-m3 modeli (MIT): https://ollama.com/library/bge-m3"""


def uret(paket: Path) -> str:
    moduller, dosyalar = paket_icerigi(paket)
    kayitlar = []
    for d in paketteki_dagitimlar(moduller, dosyalar):
        lisans = lisans_adi(d)
        if UYUMSUZ.search(lisans):
            raise SystemExit(f"HATA: {_ad(d)} lisansı AGPL-3.0 ile dağıtılamaz: {lisans}")
        metinler = lisans_dosyalari(d, moduller)
        kayitlar.append((_ad(d), d.version, lisans, telif(d, metinler), adres(d), metinler))

    surumler = {_anahtar(k[0]): k[1] for k in kayitlar}

    def dagitim_metni(ad: str, parca: str) -> str:
        kayit = next(k for k in kayitlar if _anahtar(k[0]) == ad)
        return next(metin for yol, metin in kayit[5] if yol.endswith(parca))

    # Python'un kendi OpenSSL'i (libcrypto) ile cryptography'nin içine gömülü olan ayrı sürümlerdir.
    openssl = sorted({m.group(1).decode() for f in dosyalar
                      if re.match(r"libcrypto-3.*\.dll$|cryptography/hazmat/bindings/_rust\.pyd$", f)
                      for m in [re.search(rb"OpenSSL (\d+\.\d+\.\d+) \d+ [A-Z][a-z]+ 20\d\d",
                                          (paket / "_internal" / f).read_bytes())] if m})
    ortak = {
        "python": _oku(Path(sys.base_prefix) / "LICENSE.txt"),
        "lgpl3": dagitim_metni("pyqt6-qt6", "LICENSE"),
        "apache": dagitim_metni("pytesseract", "LICENSE"),
        "opencv3": dagitim_metni("opencv-python-headless", "LICENSE-3RD-PARTY.txt"),
    }

    copyleft = [(ad, s, li) for ad, s, li, *_ in kayitlar
                if re.search(r"GPL|MPL", li) and not ad.lower().startswith(("pyqt6-qt6", "pyinstaller"))]
    bas = [
        "EKLE: ÜÇÜNCÜ TARAF LİSANSLARI", CIZGI,
        "EKLE, GNU AGPL sürüm 3 ya da sonrasıyla yayımlanır (LICENSE dosyası). © 2026 Enes Özhan.",
        "Kurulum paketi aşağıdaki üçüncü taraf bileşenleri içerir; her biri kendi lisansına tabidir.",
        "Bu dosya scripts/lisans_topla.py ile derlenmiş paketten üretilmiştir; elle düzenlemeyin.",
        "", "ÖZET", CIZGI,
        f"{'Bileşen':32} {'Sürüm':14} Lisans",
    ]
    ek = [("Python", ".".join(map(str, sys.version_info[:3])), "PSF-2.0"),
          ("Qt", surumler["pyqt6-qt6"], "LGPL-3.0"),
          ("MuPDF", __import__("pymupdf").mupdf_version, "AGPL-3.0"),
          ("OpenSSL", ", ".join(openssl), "Apache-2.0"),
          ("Tesseract dil verisi (tessdata)", "-", "Apache-2.0"),
          ("Microsoft Visual C++ çalışma zamanı", "-", "Microsoft yeniden dağıtım koşulları")]
    bas += [f"{ad:32} {s:14} {li}" for ad, s, li in ek + [k[:3] for k in kayitlar]]

    bolumler = ["\n".join(bas), kaynak_kodu_bolumu(surumler, copyleft)]
    bolumler += elle_eklenenler(surumler, openssl, ortak)

    gorulen = {ortak["opencv3"]: "OpenCV ile birlikte gelen kitaplıklar", ortak["lgpl3"]: f"Qt {surumler['pyqt6-qt6']}",
               ortak["apache"]: "OpenSSL"}
    for ad, surum, lisans, hak, url, metinler in kayitlar:
        govde = [CIZGI, f"{ad} {surum} ({lisans})", CIZGI, hak, url]
        for yol, metin in metinler:
            govde.append(f"\n--- {yol} ---")
            if len(metin) > 1500 and metin in gorulen:
                govde.append(f"(Metin yukarıdaki '{gorulen[metin]}' ile aynıdır.)")
            else:
                gorulen.setdefault(metin, f"{ad}: {yol}")
                govde.append(metin)
        bolumler.append("\n".join(govde))
    bolumler.append(ISTEGE_BAGLI)
    return "\n\n".join(bolumler) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--paket", type=Path, default=KOK / "dist" / "EKLE")
    ap.add_argument("--cikti", type=Path, default=KOK / "UCUNCU_TARAF_LISANSLARI.txt")
    a = ap.parse_args(argv)
    if not (a.paket / "_internal").is_dir():
        raise SystemExit(f"HATA: derlenmiş paket bulunamadı: {a.paket}")
    metin = uret(a.paket)
    a.cikti.write_text(metin, encoding="utf-8", newline="\r\n")
    print(f"{a.cikti} yazıldı ({len(metin):,} karakter).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
