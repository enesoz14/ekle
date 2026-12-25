"""Paketteki her Mach-O dosyasının her dilimi macOS 13 ya da daha eskisinde çalışabilmeli.

Kullanım: python packaging/mac_denetle.py <EKLE.app> <mimari> [mimari...]
En düşük sürüm `otool -l` çıktısından okunur. Ana ikili ve gömülü Tesseract istenen bütün mimarileri taşımalıdır;
Qt Türkçe çevirisi de pakette olmalıdır. Tek işlemcili kalan dosyalar günlüğe yazılır (yalnız bilgi).
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mac_birlestir import Lipo, _agac, mach_o_mu  # noqa: E402

SINIR = (13, 0)
ZORUNLU = ("Contents/MacOS/EKLE", "Contents/Resources/bin/tesseract")
_KOMUT = re.compile(r"cmd (LC_BUILD_VERSION|LC_VERSION_MIN_MACOSX)\b.*?\n\s*(?:minos|version) (\d+)\.(\d+)", re.S)


def _sonraki(metin: str) -> str:
    """Her yük komutunu ayrı ayrı arayabilmek için `platform`/`cmdsize` satırlarını atar."""
    return "\n".join(s for s in metin.splitlines() if not re.match(r"\s*(cmdsize|platform)\b", s))


def en_dusuk(otool_ciktisi: str) -> tuple[int, int] | None:
    eslesme = _KOMUT.search(_sonraki(otool_ciktisi))
    return (int(eslesme[2]), int(eslesme[3])) if eslesme else None


def _otool(yol: Path, mimari: str) -> str:
    return subprocess.run(["otool", "-arch", mimari, "-l", str(yol)], capture_output=True, text=True,
                          check=True).stdout


def denetle(uygulama: Path, mimariler: list[str], lipo=None, otool=_otool) -> tuple[list[str], list[str]]:
    """(hatalar, tek mimarili dosyalar)."""
    lipo = lipo or Lipo()
    hatalar, tekler = [], []
    for ad, yol in sorted(_agac(uygulama).items()):
        if yol.is_symlink() or not mach_o_mu(yol):
            continue
        var = lipo.mimariler(yol)
        eksik = [m for m in mimariler if m not in var]
        if eksik:
            tekler.append(f"{ad}: {' '.join(var)}")
            if ad in ZORUNLU:
                hatalar.append(f"{ad}: {' '.join(eksik)} dilimi yok")
        for mimari in var:
            surum = en_dusuk(otool(yol, mimari))
            if surum is None:
                hatalar.append(f"{ad} [{mimari}]: en düşük macOS sürümü okunamadı")
            elif surum > SINIR:
                hatalar.append(f"{ad} [{mimari}]: macOS {surum[0]}.{surum[1]} istiyor")
    return hatalar, tekler


def qt_turkce_var(uygulama: Path) -> bool:
    """Qt'nin Türkçe düğme yazıları pakette mi (PyQt6/Qt6/translations/qtbase_tr.qm)?"""
    return any(p.parent.name == "translations" for p in uygulama.rglob("qtbase_tr.qm"))


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    hatalar, tekler = denetle(Path(argv[0]).resolve(), argv[1:])
    print(f"Tek işlemcili kalan dosya: {len(tekler)}")
    for satir in tekler:
        print("  " + satir)
    if not qt_turkce_var(Path(argv[0]).resolve()):
        hatalar.append("Qt Türkçe çevirisi (qtbase_tr.qm) pakette yok")
    for satir in hatalar:
        print("HATA: " + satir)
    print("Sürüm denetimi " + ("BAŞARISIZ" if hatalar else "başarılı (hepsi macOS 13+)"))
    return 1 if hatalar else 0


if __name__ == "__main__":
    for akis in (sys.stdout, sys.stderr):
        akis.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main(sys.argv[1:]))
