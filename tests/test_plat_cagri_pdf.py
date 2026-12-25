"""P13: OCR ikilisi, tessdata, PDF yazı tipleri ve dosya adı NFC çağrı noktaları (platform katmanı)."""
from __future__ import annotations

import sys
import unicodedata
from pathlib import Path

import pymupdf
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.sentetik import dilekce as dk  # noqa: E402
from src.parsers import client_folder_indexer as idx  # noqa: E402
from src.pdf_engine import translator_stamper as ts  # noqa: E402

#: Eski (bölüm 1 öncesi) metin→PDF yazı tipi adayları — ALTIN.
_ESKI_METIN_PDF_ADAYLARI = (r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\arial.ttf",
                            r"C:\Windows\Fonts\calibri.ttf",
                            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
#: Eski sentetik dilekçe yazı tipi adayları — ALTIN.
_ESKI_DILEKCE_ADAYLARI = [r"C:\Windows\Fonts\times.ttf", r"C:\Windows\Fonts\arial.ttf",
                          "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
                          "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]


def _ilk_var_olan(adaylar):
    for c in adaylar:
        if Path(c).exists():
            return c
    return None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows değeri")
def test_windows_degerleri_altin():
    assert idx.TESSERACT_CMD == r"C:\Program Files\Tesseract-OCR\tesseract.exe"
    assert ts.FONT_REGULAR == Path(r"C:\Windows\Fonts\segoeui.ttf")
    assert ts.FONT_BOLD == Path(r"C:\Windows\Fonts\segoeuib.ttf")
    assert idx._find_font() == _ilk_var_olan(_ESKI_METIN_PDF_ADAYLARI)
    assert ts._Fonts().reg_name == ("segui" if ts.FONT_REGULAR.exists() else "helv")


def test_tessdata_proje_kokunde():
    assert idx.TESSDATA_DIR == idx.PROJECT_ROOT / "tessdata"


def _nfd_pdf(dizin: Path) -> Path:
    """Adı NFD biçiminde (Finder/ZIP) olan 1 sayfalık yapay PDF."""
    ad = unicodedata.normalize("NFD", "Ek-5 Şirket İhtarı.pdf")
    yol = dizin / ad
    belge = pymupdf.open()
    sayfa = belge.new_page()
    sayfa.insert_text((72, 100), "Ek-5 Şirket İhtarı")
    belge.save(yol)
    belge.close()
    return yol


def test_dosya_adi_windows_degismez(tmp_path, monkeypatch):
    monkeypatch.setattr("src.plat._ZORLA", "windows")
    p = _nfd_pdf(tmp_path)
    out: list = []
    idx._index_file(p, tmp_path / "w", None, False, 0, out)
    assert out[0].original_name == p.name                        # DEĞİŞMEDİ
    assert out[0].path == p


def test_dosya_adi_mac_nfc(tmp_path, monkeypatch):
    monkeypatch.setattr("src.plat._ZORLA", "mac")
    p = _nfd_pdf(tmp_path)
    out: list = []
    idx._index_file(p, tmp_path / "w", None, False, 0, out)
    assert out[0].original_name == unicodedata.normalize("NFC", p.name)
    assert out[0].path == p                                      # disk G/Ç özgün yolla


def test_dilekce_yazi_tipi_adaylari():
    assert dk.FONT_CANDIDATES[:4] == _ESKI_DILEKCE_ADAYLARI
