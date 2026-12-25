"""Claude Desktop Microsoft Store (MSIX) algılaması (S3a bulgusu).

MSIX uygulama ayarı yalnız sanal Roaming klasöründen okur; paket varsa EKLE oraya yazmalı.
Hepsi sahte ortam sözlüğüyle çalışır; gerçek profil klasörlerine dokunulmaz.
"""
from __future__ import annotations

import json

import pytest

from src.mcp_server import istemciler
from src.plat import yollar


@pytest.fixture()
def ortam(tmp_path, monkeypatch):
    monkeypatch.setattr("src.plat._ZORLA", "windows")
    appdata = tmp_path / "AppData" / "Roaming"
    yerel = tmp_path / "AppData" / "Local"
    (appdata / "Claude").mkdir(parents=True)
    yerel.mkdir(parents=True)
    return {"APPDATA": str(appdata), "LOCALAPPDATA": str(yerel), "USERPROFILE": str(tmp_path / "Ev")}


def _paket(ortam, ad="Claude_abc123"):
    kok = (__import__("pathlib").Path(ortam["LOCALAPPDATA"]) / "Packages" / ad
           / "LocalCache" / "Roaming" / "Claude")
    kok.mkdir(parents=True)
    return kok


def test_msix_yoksa_klasik_yol(ortam):
    ist = istemciler.istemci("claude_desktop")
    assert istemciler.ayar_klasoru(ist, ortam) == __import__("pathlib").Path(ortam["APPDATA"]) / "Claude"


def test_msix_varsa_sanal_klasor_tercih_edilir(ortam):
    msix = _paket(ortam)
    ist = istemciler.istemci("claude_desktop")
    assert istemciler.ayar_klasoru(ist, ortam) == msix
    assert istemciler.ayar_yolu(ist, ortam) == msix / "claude_desktop_config.json"


def test_kur_msix_klasorune_yazar_klasige_yazmaz(ortam):
    from pathlib import Path
    msix = _paket(ortam)
    sonuc = istemciler.kur("claude_desktop", ortam)
    assert sonuc["yazildi"] is True
    veri = json.loads((msix / "claude_desktop_config.json").read_text(encoding="utf-8"))
    assert "ekle" in veri["mcpServers"]
    assert not (Path(ortam["APPDATA"]) / "Claude" / "claude_desktop_config.json").exists()


def test_diger_istemciler_msix_den_etkilenmez(ortam):
    _paket(ortam)
    for kimlik in ("cursor", "vscode", "gemini_cli"):
        assert istemciler.istemci(kimlik).msix_paket == ""
        assert "Packages" not in str(istemciler.ayar_klasoru(istemciler.istemci(kimlik), ortam) or "")


def test_mac_ve_linux_ta_msix_yok(ortam, monkeypatch):
    _paket(ortam)
    monkeypatch.setattr("src.plat._ZORLA", "mac")
    assert yollar.msix_roaming_klasoru("Claude_", ("Claude",), ortam) is None


def test_localappdata_yoksa_none(ortam):
    assert yollar.msix_roaming_klasoru("Claude_", ("Claude",), {}) is None
