"""Ayarlar penceresi (D2c): "Claude Code" satırı — komutla bağlanır (gerçek alt süreç YOK).

`which` ve `calistir` sahte verilir; sahte profil klasörleri `tmp_path` altında.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")  # offscreen eklentisinde yazı tipi bulunsun

import json  # noqa: E402

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtCore import Qt  # noqa: E402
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
    """Sahte profil: hiçbir uygulama kurulu değil (Claude Code satırı son satır olarak eklenir)."""
    monkeypatch.setattr("src.plat._ZORLA", "windows")
    monkeypatch.setenv("EKLE_AYAR_KLASORU", str(tmp_path / "ekle_ayar"))
    ad = tmp_path / "ad"
    up = tmp_path / "up"
    ad.mkdir()
    up.mkdir()
    return {"APPDATA": str(ad), "USERPROFILE": str(up)}


class SahteSonuc:
    """`subprocess.run` dönüşünün asgari taklidi."""

    def __init__(self, kod: int = 0) -> None:
        self.returncode = kod


def _satir_sec(dlg, kimlik: str) -> None:
    """Kimliğe göre satırı seçer."""
    for satir in range(dlg.tablo.rowCount()):
        if dlg.tablo.item(satir, 0).data(Qt.ItemDataRole.UserRole) == kimlik:
            dlg.tablo.selectRow(satir)
            return
    raise AssertionError(f"Satır bulunamadı: {kimlik}")


def test_claude_code_satiri_bulunamadi(qapp, profil):
    from src.ui.dialogs.ayarlar_dialog import AyarlarDialog

    dlg = AyarlarDialog(ortam=profil, which=lambda _ad: None)
    assert dlg.tablo.rowCount() == 7
    son = dlg.tablo.rowCount() - 1
    assert dlg.tablo.item(son, 0).text() == "Claude Code"
    assert dlg.tablo.item(son, 0).data(Qt.ItemDataRole.UserRole) == "claude_code"
    assert dlg.tablo.item(son, 1).text() == "Bilgisayarda bulunamadı"
    ipucu = dlg.tablo.item(son, 0).toolTip()
    assert "claude" in ipucu and "add-json" in ipucu      # elle çalıştırılacak komut görünür
    _satir_sec(dlg, "claude_code")
    assert not dlg.kur_btn.isEnabled()
    assert not dlg.kaldir_btn.isEnabled()
    dlg.close()


def test_claude_code_satiri_komutla_baglanir(qapp, profil):
    from src.ui.dialogs.ayarlar_dialog import AyarlarDialog

    cagrilar = []
    dlg = AyarlarDialog(ortam=profil, which=lambda _ad: "claude",
                        calistir=lambda komut, **kw: (cagrilar.append(komut), SahteSonuc(0))[1])
    son = dlg.tablo.rowCount() - 1
    assert dlg.tablo.item(son, 0).text() == "Claude Code"
    assert dlg.tablo.item(son, 1).text() == "Komutla bağlanır"
    _satir_sec(dlg, "claude_code")
    assert dlg.kur_btn.isEnabled()
    assert dlg.kaldir_btn.isEnabled()

    bilgiler = []
    dlg._evet_mi = lambda _soru: True
    dlg._bilgi = bilgiler.append
    dlg._kullanim_goster = bilgiler.append
    r = dlg.islem("kur")
    assert r is not None and r["yazildi"] is True
    assert len(cagrilar) == 1
    assert "add-json" in cagrilar[0]
    assert cagrilar[0][:3] == ["claude", "mcp", "add-json"]
    assert bilgiler, "kullanıcıya bilgi verilmedi"
    dlg.close()


def test_claude_code_reddedilince_komut_calismaz(qapp, profil):
    from src.ui.dialogs.ayarlar_dialog import AyarlarDialog

    cagrilar = []
    dlg = AyarlarDialog(ortam=profil, which=lambda _ad: "claude",
                        calistir=lambda komut, **kw: (cagrilar.append(komut), SahteSonuc(0))[1])
    _satir_sec(dlg, "claude_code")
    dlg._evet_mi = lambda _soru: False
    dlg._bilgi = lambda _metin: None
    dlg._kullanim_goster = lambda _adlar: None
    assert dlg.islem("kur") is None
    assert cagrilar == []
    dlg.close()


def test_claude_code_bulunamadiysa_islem_bilgi_verir(qapp, profil):
    from src.ui.dialogs.ayarlar_dialog import AyarlarDialog

    cagrilar = []
    dlg = AyarlarDialog(ortam=profil, which=lambda _ad: None,
                        calistir=lambda komut, **kw: (cagrilar.append(komut), SahteSonuc(0))[1])
    bilgiler = []
    dlg._evet_mi = lambda _soru: True
    dlg._bilgi = bilgiler.append
    dlg._kullanim_goster = bilgiler.append
    _satir_sec(dlg, "claude_code")
    assert dlg.islem("kur") is None
    assert cagrilar == []
    assert bilgiler and "bulunamadı" in bilgiler[0]
    dlg.close()


def test_yapilandirma_json_metni_gecerli(qapp, profil):
    """Sahte `calistir`e giden JSON, `kayit.istemci_tanimi` ile aynı olmalı."""
    from src.mcp_server import kayit
    from src.ui.dialogs.ayarlar_dialog import AyarlarDialog

    cagrilar = []
    dlg = AyarlarDialog(ortam=profil, which=lambda _ad: "claude",
                        calistir=lambda komut, **kw: (cagrilar.append(komut), SahteSonuc(0))[1])
    _satir_sec(dlg, "claude_code")
    dlg._evet_mi = lambda _soru: True
    dlg._bilgi = lambda _metin: None
    dlg._kullanim_goster = lambda _adlar: None
    dlg.islem("kur")
    assert json.loads(cagrilar[0][4]) == kayit.istemci_tanimi("stdio")
    dlg.close()
