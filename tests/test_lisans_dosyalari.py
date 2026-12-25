"""Açık kaynak yayını: lisans dosyaları ve belgelerdeki bağlantılar (dist\\ klasörü gerekmez)."""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import unquote

import pytest

from src.version import APP_VERSION

KOK = Path(__file__).resolve().parent.parent
BELGELER = [KOK / "README.md", *(KOK / "docs" / ad for ad in ("IMZASIZ_KURULUM.md", "MCP_KULLANIM.md"))]


def _oku(yol: Path) -> str:
    return yol.read_text(encoding="utf-8-sig")


def test_license_agpl3_tam_metni():
    metin = _oku(KOK / "LICENSE")
    assert metin.lstrip().startswith("GNU AFFERO GENERAL PUBLIC LICENSE")
    for parca in ("Version 3, 19 November 2007", "13. Remote Network Interaction",
                  "END OF TERMS AND CONDITIONS", "How to Apply These Terms to Your New Programs"):
        assert parca in metin
    assert len(metin) > 33_000


def test_ucuncu_taraf_dosyasi_zorunlu_bilesenler():
    metin = _oku(KOK / "UCUNCU_TARAF_LISANSLARI.txt")
    ozet = metin.split("KAYNAK KODU")[0]
    for ad in ("Python", "Qt", "MuPDF", "OpenSSL", "Tesseract dil verisi", "pymupdf", "PyQt6", "extract-msg",
               "RTFDE", "opencv-python-headless", "numpy", "pillow", "lxml", "python-docx", "mcp", "pydantic"):
        assert re.search(rf"^{re.escape(ad)}\s", ozet, re.MULTILINE), ad
    for ad in ("onnxruntime", "huggingface_hub", "py_spy", "py-spy", "tokenizers"):
        assert not re.search(rf"^{ad}\s", ozet, re.MULTILINE | re.IGNORECASE), ad
    for parca in ("GNU GENERAL PUBLIC LICENSE", "GNU LESSER GENERAL PUBLIC LICENSE", "Apache License",
                  "PAKETE DAHİL OLMAYAN", "Ollama", "LibreOffice", "bge-m3",
                  "https://pypi.org/project/pymupdf/", "https://download.qt.io/archive/qt/"):
        assert parca in metin, parca


def test_readme_lisans_ve_kurulum_dosyasi():
    metin = _oku(KOK / "README.md")
    assert "AGPL-3.0-or-later" in metin and "© 2026 Enes Özhan" in metin
    for belge in BELGELER:
        adlar = set(re.findall(r"EKLE_Kurulum_[\w.]+?\.exe", _oku(belge)))
        assert adlar <= {f"EKLE_Kurulum_{APP_VERSION}.exe"}, (belge.name, adlar)
    assert f"EKLE_Kurulum_{APP_VERSION}.exe" in metin


@pytest.mark.parametrize("belge", BELGELER, ids=lambda p: p.name)
def test_goreli_baglantilar_kirik_degil(belge: Path):
    metin = _oku(belge)
    hedefler = re.findall(r"\]\(([^)\s]+)\)", metin) + re.findall(r'(?:href|src)="([^"]+)"', metin)
    kirik = [h for h in hedefler
             if not h.startswith(("http://", "https://", "#", "mailto:"))
             and not (belge.parent / unquote(h.split("#")[0])).exists()]
    assert not kirik


def test_belgelerde_bos_yer_ve_eposta_yok():
    for belge in BELGELER:
        metin = _oku(belge)
        assert "BURAYA" not in metin and "doldurulacak" not in metin, belge.name
        assert not re.search(r"[\w.+-]+@[\w-]+\.\w+", metin), belge.name
