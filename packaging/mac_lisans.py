"""Mac paketindeki `UCUNCU_TARAF_LISANSLARI.txt` sonuna Mac'e özgü bileşenleri ekler (imzalamadan ÖNCE).

Kullanım (yalnız Mac, build_mac.sh çağırır): python packaging/mac_lisans.py dist/EKLE.app <conda ortamı>...
Ortak liste Windows paketine göre hazırlanır; Mac'te gömülü Tesseract ile conda-forge bağımlılıkları, Noto yazı tipi
(pymupdf-fonts) ve OpenCV'nin taşıdığı kitaplıklar ayrıca yazılır. Metni bulunamayan bileşen derlemeyi DURDURMAZ:
günlüğe ve pakete "metni bulunamadı" diye yazılır, elle denetlenir.
"""

from __future__ import annotations

import json
import os
import re
import sys
from importlib import metadata
from pathlib import Path

BASLIK = "MAC SÜRÜMÜNE ÖZGÜ BİLEŞENLER"
BULUNAMADI = "LİSANS METNİ BULUNAMADI"
_AD = re.compile(r"licen[cs]e|copying|copyright|notice", re.IGNORECASE)
_EN_BUYUK = 300_000


def lisans_dosyalari(kok: Path, derinlik: int = 3) -> list[Path]:
    """`kok` altında (en çok `derinlik` basamak) adı lisans metnine benzeyen dosyalar."""
    if not kok.is_dir():
        return []
    sonuc = []
    for klasor, altlar, dosyalar in os.walk(kok):
        if len(Path(klasor).relative_to(kok).parts) >= derinlik - 1:
            altlar[:] = []
        for ad in dosyalar:
            yol = Path(klasor) / ad
            if _AD.search(ad) and yol.is_file() and yol.stat().st_size <= _EN_BUYUK:
                sonuc.append(yol)
    return sorted(sonuc)


def _metinler(dosyalar: list[Path], ad: str, eksik: list[str]) -> str:
    if not dosyalar:
        eksik.append(ad)
        return f"{BULUNAMADI}: {ad}\n"
    return "".join(f"--- {d.name} ---\n{d.read_text(encoding='utf-8', errors='replace').strip()}\n\n"
                   for d in dosyalar)


def conda_bolumu(ortamlar: list[Path], eksik: list[str]) -> str:
    """Gömülü Tesseract ve bağımlılıkları: ad, sürüm, lisans (conda `info/index.json`) ve `info/licenses`."""
    paketler: dict[tuple[str, str], tuple[str, list[Path]]] = {}
    for ortam in ortamlar:
        for kayit in sorted((ortam / "conda-meta").glob("*.json")):
            bilgi = json.loads(kayit.read_text(encoding="utf-8"))
            klasor = Path(bilgi.get("extracted_package_dir") or ortam / "yok") / "info"
            try:
                bilgi = {**bilgi, **json.loads((klasor / "index.json").read_text(encoding="utf-8"))}
            except (OSError, ValueError):
                pass
            anahtar = (bilgi.get("name") or kayit.stem, bilgi.get("version") or "?")
            metinler = sorted(d for d in (klasor / "licenses").rglob("*")
                              if d.is_file() and d.stat().st_size <= _EN_BUYUK)
            if anahtar not in paketler or not paketler[anahtar][1]:
                paketler[anahtar] = (bilgi.get("license") or "?", metinler)
    if not paketler:
        eksik.append("tesseract (conda ortamı okunamadı)")
        return f"{BULUNAMADI}: tesseract ve bağımlılıkları\n"
    return "\n".join(f"== {ad} {surum} (lisans: {lisans}; kaynak: conda-forge)\n" + _metinler(metinler, ad, eksik)
                     for (ad, surum), (lisans, metinler) in sorted(paketler.items()))


def pymupdf_fonts_bolumu(eksik: list[str]) -> str:
    try:
        dagitim = metadata.distribution("pymupdf-fonts")
        surum = dagitim.version
        dosyalar = [Path(dagitim.locate_file(f)) for f in (dagitim.files or []) if _AD.search(f.name)]
    except metadata.PackageNotFoundError:
        surum, dosyalar = "?", []
    bas = f"== pymupdf-fonts {surum}: Noto Sans yazı tipleri (SIL Open Font License 1.1, https://openfontlicense.org)\n"
    return bas + _metinler([d for d in dosyalar if d.is_file()], "pymupdf-fonts", eksik)


def opencv_dylibleri(uygulama: Path) -> list[str]:
    """Paketteki `cv2/.dylibs` dosya adları (OpenCV'nin Mac tekerinin taşıdığı kitaplıklar)."""
    adlar = set()
    for klasor, _altlar, dosyalar in os.walk(uygulama):
        yol = Path(klasor)
        if yol.name in (".dylibs", "__dot__dylibs") and yol.parent.name == "cv2":
            adlar.update(dosyalar)
    return sorted(adlar)


def bolum(uygulama: Path, ortamlar: list[Path]) -> tuple[str, list[str]]:
    """(eklenecek metin, metni bulunamayan bileşenler)."""
    eksik: list[str] = []
    gomulu = sorted(p.name for p in (uygulama / "Contents" / "Resources" / "tesseract-lib").glob("*.dylib"))
    dylib = opencv_dylibleri(uygulama)
    conda = conda_bolumu(ortamlar, eksik)
    yazi = pymupdf_fonts_bolumu(eksik)
    metin = (f"\n\n{'=' * 78}\n{BASLIK}\n{'=' * 78}\n\n"
             "Yukarıdaki listede yalnız Windows paketinde bulunan bileşenler (ör. pywin32, Visual C++ çalışma "
             "zamanı, DLL dosyaları) Mac paketinde yoktur. Mac paketinde Tesseract ve aşağıdaki kitaplıklar "
             "pakete dahildir.\n\n"
             "Pakete gömülü kitaplık dosyaları: " + (", ".join(gomulu) or "yok") + "\n\n"
             + conda + "\n" + yazi + "\n"
             "== OpenCV paketinin taşıdığı kitaplıklar (cv2/.dylibs; lisans bilgisi yukarıdaki opencv girdisinde)\n"
             + ("\n".join(dylib) or "bulunamadı") + "\n")
    return metin, eksik


def main(uygulama: Path, ortamlar: list[Path]) -> int:
    adaylar = [uygulama / "Contents" / k / "UCUNCU_TARAF_LISANSLARI.txt" for k in ("Resources", "Frameworks")]
    hedef = next((a for a in adaylar if a.is_file()), None)
    if hedef is None:
        print("UCUNCU_TARAF_LISANSLARI.txt pakette yok")
        return 1
    hedef = hedef.resolve()
    ek, eksik = bolum(uygulama, ortamlar)
    with hedef.open("a", encoding="utf-8") as dosya:
        dosya.write(ek)
    for ad in eksik:
        print(f"UYARI: {BULUNAMADI}: {ad}")
    print("cv2/.dylibs: " + (", ".join(opencv_dylibleri(uygulama)) or "bulunamadı"))
    print(f"Mac lisans bölümü eklendi ({len(eksik)} bileşenin metni bulunamadı)")
    return 0


if __name__ == "__main__":
    for akis in (sys.stdout, sys.stderr):
        akis.reconfigure(encoding="utf-8", errors="replace")
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(Path(sys.argv[1]).resolve(), [Path(a).resolve() for a in sys.argv[2:]]))
