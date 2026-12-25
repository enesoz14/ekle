"""P15: `controller._yol_anahtari` yol eşitliği anahtarının platform katmanından beslenmesi.

Windows ALTIN değeri bugünküyle birebir aynı kalmalı (os.path.normcase); Mac'te
NFC + casefold (APFS harf duyarsız) devreye girer. Dosyaların var olması gerekmez.
"""

from __future__ import annotations

import os
import unicodedata
from pathlib import Path

import pytest

from src.ui.controller import _yol_anahtari


@pytest.fixture()
def windows_ortam(monkeypatch):
    monkeypatch.setattr("src.plat._ZORLA", "windows")


@pytest.fixture()
def mac_ortam(monkeypatch):
    monkeypatch.setattr("src.plat._ZORLA", "mac")


def _beklenen_windows(yol) -> str:
    """Eski (bölüm 1 öncesi) formül — ALTIN."""
    return os.path.normcase(str(Path(yol).expanduser().resolve()))


def test_windows_altin(windows_ortam, tmp_path: Path) -> None:
    for yol in (
        tmp_path / "Dava" / "Dilekçe.PDF",
        tmp_path / "DAVA" / "dilekçe.pdf",
        str(tmp_path / "Dava" / "Dilekçe.PDF").replace("\\", "/"),
    ):
        assert _yol_anahtari(yol) == _beklenen_windows(yol)


def test_mac_nfc_casefold(mac_ortam, tmp_path: Path) -> None:
    ad_nfd = unicodedata.normalize("NFD", "Şirket İhtarı.PDF")
    x = tmp_path / "Dava" / ad_nfd
    beklenen = unicodedata.normalize("NFC", str(Path(x).expanduser().resolve())).casefold()
    assert _yol_anahtari(x) == beklenen


def test_mac_nfd_ve_nfc_ayni_anahtar(mac_ortam, tmp_path: Path) -> None:
    ad_nfd = unicodedata.normalize("NFD", "Şirket İhtarı.PDF")
    ad_nfc = unicodedata.normalize("NFC", "Şirket İhtarı.PDF")
    assert _yol_anahtari(tmp_path / "Dava" / ad_nfd) == _yol_anahtari(tmp_path / "Dava" / ad_nfc)


def test_mac_klasor_harf_farki_ayni_anahtar(mac_ortam, tmp_path: Path) -> None:
    assert _yol_anahtari(tmp_path / "DAVA" / "dilekce.pdf") == _yol_anahtari(tmp_path / "Dava" / "Dilekce.pdf")
