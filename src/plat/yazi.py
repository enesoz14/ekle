"""Yazı tipi seçimleri (SIRA5P): PDF gömme, metin→PDF adayları ve arayüz yazı tipi."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Optional

from src.plat import tur, yollar

_WINDOWS_PDF = (Path(r"C:\Windows\Fonts\segoeui.ttf"), Path(r"C:\Windows\Fonts\segoeuib.ttf"))  # AYNEN translator_stamper.py:71-72
_MAC_PDF = (Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
            Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"))           # Mac sistem yazı tipi (Aşama 2'de doğrulanır)
_WINDOWS_METIN_PDF = (r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\calibri.ttf",
                      "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")          # AYNEN client_folder_indexer.py:143-144
_MAC_METIN_PDF = ("/System/Library/Fonts/Supplemental/Arial.ttf", "/Library/Fonts/Arial.ttf",
                  "/System/Library/Fonts/Supplemental/Times New Roman.ttf")


@lru_cache(maxsize=1)
def _noto_yollari() -> Optional[tuple[Path, Path]]:
    """Mac: pymupdf-fonts'taki Noto Sans'ı veri klasörüne bir kez yazar. Mac'in Arial'ında ₺ (U+20BA) yoktur.
    Paket yoksa ya da yazılamazsa None (sistem yazı tipine düşülür)."""
    try:
        import pymupdf
        import pymupdf_fonts  # noqa: F401

        klasor = yollar.mac_veri_dizini() / "fonts"
        klasor.mkdir(parents=True, exist_ok=True)
        hedefler = []
        for kod, ad in (("notos", "NotoSans-Regular.ttf"), ("notosbo", "NotoSans-Bold.ttf")):
            veri = pymupdf.Font(kod).buffer
            hedef = klasor / ad
            if not hedef.is_file() or hedef.stat().st_size != len(veri):
                gecici = hedef.with_suffix(".tmp")
                gecici.write_bytes(veri)
                gecici.replace(hedef)
            hedefler.append(hedef)
        return hedefler[0], hedefler[1]
    except Exception:  # noqa: BLE001
        return None


def pdf_yazi_tipi_yollari() -> tuple[Path, Path]:
    """(normal, kalın) yazı tipi yolları — fihrist/ara kapak/çeviri PDF'i."""
    if tur() != "mac":
        return _WINDOWS_PDF
    return _noto_yollari() or _MAC_PDF


def metin_pdf_yazi_adaylari() -> tuple[str, ...]:
    """Metin→PDF dönüşümünde sırayla denenecek yazı tipi yolları; ilk var olan kullanılır."""
    if tur() != "mac":
        return _WINDOWS_METIN_PDF
    noto = _noto_yollari()
    return ((str(noto[0]),) if noto else ()) + _MAC_METIN_PDF


def arayuz_yazi_tipi() -> tuple[str, int]:
    """("", n) = sistem yazı tipi, yalnız boyut; Windows'ta Segoe UI 9 (AYNEN main.py:79)."""
    return ("", 13) if tur() == "mac" else ("Segoe UI", 9)
