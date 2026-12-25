"""Ayarlar penceresi (D3): elle ekleme metni + adresle bağlantı ayarı.

Gerçek ayar dosyasına dokunulmaz: `EKLE_AYAR_KLASORU` her testte `tmp_path` altındadır.
Alt süreç/ağ yok; pano yalnız offscreen QApplication üzerinde kullanılır.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")  # offscreen eklentisinde yazı tipi bulunsun

import json  # noqa: E402

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def qsettings_izole(tmp_path, monkeypatch):
    """Arayüz ayarları gerçek depoya yazılmasın."""
    from PyQt6.QtCore import QSettings

    from src.ui.widgets import export_panel as ep

    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path))
    monkeypatch.setattr(ep, "QSettings",
                        lambda *_a, **_k: QSettings(QSettings.Format.IniFormat,
                                                    QSettings.Scope.UserScope, "EKLE", "EKLE"))


@pytest.fixture
def profil(tmp_path, monkeypatch):
    """Sahte profil + `tmp_path` altında ayar klasörü (gerçek ayar dosyasına dokunulmaz)."""
    monkeypatch.setattr("src.plat._ZORLA", "windows")
    monkeypatch.setenv("EKLE_AYAR_KLASORU", str(tmp_path / "ekle_ayar"))
    ad = tmp_path / "ad"
    up = tmp_path / "up"
    ad.mkdir()
    up.mkdir()
    return {"APPDATA": str(ad), "USERPROFILE": str(up)}


def test_kutu_basta_isaretsiz(qapp, profil):
    from src.ayarlar import mcp_http_etkin
    from src.ui.dialogs.ayarlar_dialog import AyarlarDialog

    dlg = AyarlarDialog(ortam=profil)
    assert dlg.http_kutusu.isChecked() is False
    assert mcp_http_etkin() is False
    assert "Adresle bağlantı" in dlg.http_kutusu.text()
    dlg.close()


def test_isaretlenince_ayar_yazilir_ve_sinyal_yayilir(qapp, profil):
    from src.ayarlar import mcp_http_etkin
    from src.ui.dialogs.ayarlar_dialog import AyarlarDialog

    dlg = AyarlarDialog(ortam=profil)
    gorulenler = []
    dlg.httpDegisti.connect(gorulenler.append)

    dlg.http_kutusu.setChecked(True)
    assert mcp_http_etkin() is True
    assert gorulenler == [True]

    dlg.http_kutusu.setChecked(False)
    assert mcp_http_etkin() is False
    assert gorulenler == [True, False]
    dlg.close()


def test_json_metni_kopyalanabilir(qapp, profil):
    from PyQt6.QtWidgets import QApplication

    from src.mcp_server import kayit
    from src.ui.dialogs.ayarlar_dialog import AyarlarDialog

    dlg = AyarlarDialog(ortam=profil)
    metin = dlg.json_kutusu.toPlainText()
    veri = json.loads(metin)
    assert "ekle" in veri["mcpServers"]
    assert dlg.json_kutusu.isReadOnly() is True
    assert metin == kayit.istemci_json("stdio")

    dlg.kopyala_btn.click()
    assert QApplication.clipboard().text() == metin
    assert "Kopyalandı" in dlg.kopyala_durum.text()
    dlg.close()


def test_adres_aciklamasi_url_icerir(qapp, profil):
    from src.mcp_server import kayit
    from src.ui.dialogs.ayarlar_dialog import AyarlarDialog

    dlg = AyarlarDialog(ortam=profil)
    url = kayit.istemci_tanimi("http")["url"]
    assert url in dlg.http_aciklama.text()
    dlg.close()
