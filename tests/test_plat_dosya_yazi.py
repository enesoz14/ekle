"""SIRA5P P6 — src/plat/dosya.py ve src/plat/yazi.py testleri (+ W33 kanıtı)."""
from __future__ import annotations

import os
import unicodedata
from pathlib import Path

import pytest

import src.plat as plat
from src.plat import dosya, yazi

# Eski değerler (ALTIN): translator_stamper.py:71-72 ve client_folder_indexer.py:143-144
_ESKI_PDF = (Path(r"C:\Windows\Fonts\segoeui.ttf"), Path(r"C:\Windows\Fonts\segoeuib.ttf"))
_ESKI_METIN_PDF = (r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\calibri.ttf",
                   "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
_MAC_PDF = (Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
            Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"))
_MAC_METIN_PDF = ("/System/Library/Fonts/Supplemental/Arial.ttf", "/Library/Fonts/Arial.ttf",
                  "/System/Library/Fonts/Supplemental/Times New Roman.ttf")

_NFD_AD = unicodedata.normalize("NFD", "Şirket İhtarı.pdf")
_NFC_AD = unicodedata.normalize("NFC", "Şirket İhtarı.pdf")


@pytest.fixture()
def windows(monkeypatch):
    monkeypatch.setattr(plat, "_ZORLA", "windows")
    yield


@pytest.fixture()
def mac(monkeypatch):
    monkeypatch.setattr(plat, "_ZORLA", "mac")
    yield


# ---------------------------------------------------------------- Windows (ALTIN)

@pytest.mark.parametrize("yol", ["C:/Dava/Dilekçe.PDF", r"C:\DAVA\a.pdf", "C:\\Dava\\" + _NFD_AD])
def test_yol_anahtari_windows(windows, yol):
    assert dosya.yol_anahtari(yol) == os.path.normcase(yol)


def test_ad_metni_windows_degismez(windows):
    assert dosya.ad_metni(_NFD_AD) == _NFD_AD
    assert dosya.ad_metni(_NFC_AD) == _NFC_AD


def test_yazi_windows_altin(windows):
    assert yazi.pdf_yazi_tipi_yollari() == _ESKI_PDF
    assert yazi.metin_pdf_yazi_adaylari() == _ESKI_METIN_PDF
    assert yazi.arayuz_yazi_tipi() == ("Segoe UI", 9)


# ---------------------------------------------------------------- Mac

def test_yol_anahtari_mac_unicode(mac):
    nfd_yol = unicodedata.normalize("NFD", "/Users/A/Dava/Şirket İhtarı.PDF")
    nfc_yol = unicodedata.normalize("NFC", "/Users/A/Dava/Şirket İhtarı.PDF")
    assert dosya.yol_anahtari(nfd_yol) == dosya.yol_anahtari(nfc_yol) == unicodedata.normalize("NFC", nfd_yol).casefold()
    assert dosya.yol_anahtari("/Users/A/DAVA/a.pdf") == unicodedata.normalize("NFC", "/Users/A/DAVA/a.pdf").casefold()


def test_ad_metni_mac_nfc(mac):
    assert dosya.ad_metni(_NFD_AD) == _NFC_AD
    assert dosya.ad_metni(_NFC_AD) == _NFC_AD


def test_yazi_mac(mac, monkeypatch):
    monkeypatch.setattr(yazi, "_noto_yollari", lambda: None)     # paket yoksa sistem yazı tipi
    assert yazi.pdf_yazi_tipi_yollari() == _MAC_PDF
    assert yazi.metin_pdf_yazi_adaylari() == _MAC_METIN_PDF
    assert yazi.arayuz_yazi_tipi() == ("", 13)


# ---------------------------------------------------------------- W33 kanıtı (src değişmez)

def test_w33_nfd_ek_no_ayni():
    """W33: NFD dosya adında Ek numarası NFC ile aynı bulunmalı (bugünkü matcher davranışı)."""
    from src.ai_local.matcher import _file_annex_no
    nfd = unicodedata.normalize("NFD", "Ek-5 Şirket İhtarı.pdf")
    nfc = unicodedata.normalize("NFC", "Ek-5 Şirket İhtarı.pdf")
    assert _file_annex_no(nfc) == 5
    assert _file_annex_no(nfd) == _file_annex_no(nfc)
