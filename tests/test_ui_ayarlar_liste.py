"""Ayarlar penceresi (D1): yapay zekâ uygulamaları listesi yalnız okur.

Gerçek ayar dosyalarına dokunulmaz: profil klasörleri `tmp_path` altında sahte ortamla verilir,
platform `_ZORLA="windows"` ile sabitlenir (Mac'te de aynı sonuç). Alt süreç/ağ yok.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")  # offscreen eklentisinde yazı tipi bulunsun

import json  # noqa: E402
from pathlib import Path  # noqa: E402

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
    """Sahte profil: Claude bağlı, Cursor dosyasız, VS Code yok, Gemini bozuk JSON."""
    monkeypatch.setattr("src.plat._ZORLA", "windows")
    monkeypatch.setenv("EKLE_AYAR_KLASORU", str(tmp_path / "ekle_ayar"))

    ad = tmp_path / "ad"
    up = tmp_path / "up"
    claude = ad / "Claude"
    claude.mkdir(parents=True)
    (claude / "claude_desktop_config.json").write_text(
        json.dumps({"mcpServers": {"ekle": {"command": "EKLE-mcp.exe"}}}), encoding="utf-8")
    (up / ".cursor").mkdir(parents=True)                    # klasör var, dosya yok → "Bağlı değil"
    gemini = up / ".gemini"
    gemini.mkdir(parents=True)
    (gemini / "settings.json").write_text("{bozuk json", encoding="utf-8")
    return {"APPDATA": str(ad), "USERPROFILE": str(up)}, claude, gemini


def _durumlar(dlg):
    """Tablodaki (uygulama, durum, kimlik, ipucu) satırları."""
    satirlar = []
    for satir in range(dlg.tablo.rowCount()):
        ad = dlg.tablo.item(satir, 0).text()
        durum = dlg.tablo.item(satir, 1).text()
        kimlik = dlg.tablo.item(satir, 0).data(Qt.ItemDataRole.UserRole)
        ipucu = dlg.tablo.item(satir, 0).toolTip()
        satirlar.append((ad, durum, kimlik, ipucu))
    return satirlar


def test_dialog_kurulur(qapp, profil):
    from src.ui.dialogs.ayarlar_dialog import AyarlarDialog

    ortam, _claude, _gemini = profil
    dlg = AyarlarDialog(ortam=ortam)
    assert dlg.windowTitle() == "Yapay Zekâ Uygulamasına Bağla"
    assert dlg.minimumWidth() >= 640
    assert dlg.minimumHeight() >= 480
    assert dlg.maximumWidth() <= 1280
    assert dlg.maximumHeight() <= 720
    assert dlg.tablo.columnCount() == 2
    assert dlg.tablo.horizontalHeaderItem(0).text() == "Uygulama"
    assert dlg.tablo.horizontalHeaderItem(1).text() == "Durum"
    assert dlg.kapat_btn.text() == "Kapat"
    assert dlg.bilgi_btn.text() == "ⓘ Bu nedir?"
    dlg.close()


def test_durumlar(qapp, profil):
    from src.ui.dialogs.ayarlar_dialog import AyarlarDialog

    ortam, claude, _gemini = profil
    dlg = AyarlarDialog(ortam=ortam)
    satirlar = _durumlar(dlg)
    assert len(satirlar) == 7
    assert [s[2] for s in satirlar] == ["claude_desktop", "cursor", "vscode", "gemini_cli",
                                       "codex", "antigravity", "claude_code"]
    durumlar = {s[2]: s[1] for s in satirlar}
    assert durumlar["claude_desktop"] == "Bağlı"
    assert durumlar["cursor"] == "Bağlı değil"
    assert durumlar["vscode"] == "Bilgisayarda bulunamadı (deneysel)"
    assert "okunamadı" in durumlar["gemini_cli"]
    ipuclari = {s[2]: s[3] for s in satirlar}
    assert ipuclari["claude_desktop"] == str(claude / "claude_desktop_config.json")
    dlg.close()


def test_yenile_durumu_gunceller(qapp, profil):
    from src.ui.dialogs.ayarlar_dialog import AyarlarDialog

    ortam, claude, _gemini = profil
    dlg = AyarlarDialog(ortam=ortam)
    (claude / "claude_desktop_config.json").write_text(
        json.dumps({"mcpServers": {"baska": {}}}), encoding="utf-8")
    dlg.yenile()
    durumlar = {s[2]: s[1] for s in _durumlar(dlg)}
    assert durumlar["claude_desktop"] == "Bağlı değil"
    assert dlg.tablo.rowCount() == 7
    dlg.close()
