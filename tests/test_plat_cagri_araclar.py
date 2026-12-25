"""P12: MCP yol denetiminin platform katmanı çağrı noktaları (yasak sistem kökleri, örnek yollar)."""

import os
from pathlib import Path

import pytest

from src.mcp_server import araclar

#: Eski (bölüm 1 öncesi) araclar.py sabiti — ALTIN karşılaştırma için AYNEN kopya.
_SISTEM_KLASOR_DEGISKENLERI = ("SystemRoot", "WINDIR", "ProgramFiles", "ProgramFiles(x86)",
                               "ProgramW6432", "CommonProgramFiles", "CommonProgramFiles(x86)",
                               "ProgramData")


def _eski_sistem_kokleri(ortam) -> list:
    """Bölüm 1 öncesi `_sistem_kokleri` gövdesi (ALTIN)."""
    kokler: list = []
    for degisken in _SISTEM_KLASOR_DEGISKENLERI:
        ham = (ortam.get(degisken) or "").strip()
        if ham:
            kokler.append(Path(ham))
    return kokler


def test_sistem_kokleri_windows_altin(monkeypatch):
    monkeypatch.setattr("src.plat._ZORLA", "windows")
    assert araclar._sistem_kokleri() == _eski_sistem_kokleri(os.environ)


def test_unc_ve_goreli_ileti_windows_altin(monkeypatch):
    monkeypatch.setattr("src.plat._ZORLA", "windows")
    with pytest.raises(araclar.AracHatasi) as hata:
        araclar._yol_denetle("\\\\sunucu\\pay\\d.docx", "Dilekçe")
    assert "Sürücü harfli yerel bir yol verin (ör. C:\\Dava)." in str(hata.value)

    with pytest.raises(araclar.AracHatasi) as hata:
        araclar._yol_denetle("goreli\\klasor", "Klasör")
    assert "Örnek: C:\\Dava\\klasör" in str(hata.value)


def test_unc_ve_goreli_ileti_mac(monkeypatch):
    monkeypatch.setattr("src.plat._ZORLA", "mac")
    with pytest.raises(araclar.AracHatasi) as hata:
        araclar._yol_denetle("\\\\sunucu\\pay\\d.docx", "Dilekçe")
    assert "Yerel bir yol verin (ör. /Users/kullanici/Dava)." in str(hata.value)

    with pytest.raises(araclar.AracHatasi) as hata:
        araclar._yol_denetle("goreli\\klasor", "Klasör")
    assert "Örnek: /Users/kullanici/Dava/klasör" in str(hata.value)

    assert Path("/System") in araclar._sistem_kokleri()
