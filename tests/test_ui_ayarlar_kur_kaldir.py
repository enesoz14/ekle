"""Ayarlar penceresi (D2): "MCP olarak kur" / "Kaldır" — kullanıcı onaylı, yedekli yazma.

Gerçek ayar dosyalarına dokunulmaz: sahte profil klasörleri `tmp_path` altında. Onay ve bilgi
pencereleri monkeypatch ile sahte; alt süreç/ağ yok.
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
    """Sahte profil: Cursor'da başka bir kayıt var, Gemini'nin dosyası bozuk."""
    monkeypatch.setattr("src.plat._ZORLA", "windows")
    monkeypatch.setenv("EKLE_AYAR_KLASORU", str(tmp_path / "ekle_ayar"))

    ad = tmp_path / "ad"
    up = tmp_path / "up"
    (ad / "Claude").mkdir(parents=True)
    cursor = up / ".cursor"
    cursor.mkdir(parents=True)
    mcp = cursor / "mcp.json"
    mcp.write_text(json.dumps({"mcpServers": {"baska": {"command": "baska-uygulama"}}}), encoding="utf-8")
    gemini = up / ".gemini"
    gemini.mkdir(parents=True)
    (gemini / "settings.json").write_text("{bozuk json", encoding="utf-8")
    return {"APPDATA": str(ad), "USERPROFILE": str(up)}, mcp


def _satir_sec(dlg, kimlik: str) -> None:
    """Kimliğe göre satırı seçer."""
    from PyQt6.QtCore import Qt

    for satir in range(dlg.tablo.rowCount()):
        if dlg.tablo.item(satir, 0).data(Qt.ItemDataRole.UserRole) == kimlik:
            dlg.tablo.selectRow(satir)
            return
    raise AssertionError(f"Satır bulunamadı: {kimlik}")


def _dlg(ortam, evet=True, bilgiler=None):
    from src.ui.dialogs.ayarlar_dialog import AyarlarDialog

    dlg = AyarlarDialog(ortam=ortam)
    sorulan = []

    def _evet_mi(soru: str) -> bool:
        sorulan.append(soru)
        return evet

    monkeypatch_bilgi = bilgiler if bilgiler is not None else []
    dlg._evet_mi = _evet_mi
    dlg._bilgi = lambda metin: monkeypatch_bilgi.append(metin)
    dlg._kullanim_goster = lambda adlar="": monkeypatch_bilgi.append(adlar)   # rehber penceresi açılmasın
    dlg.sorulan = sorulan
    return dlg


def test_kur_onayli(qapp, profil):
    ortam, mcp = profil
    dlg = _dlg(ortam, evet=True)
    _satir_sec(dlg, "cursor")
    assert dlg.kur_btn.isEnabled()
    assert not dlg.kaldir_btn.isEnabled()

    sonuc = dlg.islem("kur")
    assert sonuc is not None and sonuc["yazildi"] is True
    assert dlg.sorulan and "Devam edilsin mi?" in dlg.sorulan[0]
    veri = json.loads(mcp.read_text(encoding="utf-8"))
    assert "ekle" in veri["mcpServers"]
    assert veri["mcpServers"]["baska"] == {"command": "baska-uygulama"}
    assert list(mcp.parent.glob(mcp.name + ".ekle-yedek-*")), "yedek dosyası oluşmadı"
    # yenile sonrası satır "Bağlı" olur ve kur düğmesi pasifleşir
    _satir_sec(dlg, "cursor")
    assert dlg.tablo.item(dlg.tablo.currentRow(), 1).text() == "Bağlı"
    assert not dlg.kur_btn.isEnabled()
    assert dlg.kaldir_btn.isEnabled()
    dlg.close()


def test_kur_reddedilince_dosya_degismez(qapp, profil):
    ortam, mcp = profil
    onceki = mcp.read_bytes()
    dlg = _dlg(ortam, evet=False)
    _satir_sec(dlg, "cursor")
    assert dlg.islem("kur") is None
    assert mcp.read_bytes() == onceki
    assert not list(mcp.parent.glob(mcp.name + ".ekle-yedek-*"))
    dlg.close()


def test_kaldir_yalniz_ekle_siler(qapp, profil):
    ortam, mcp = profil
    dlg = _dlg(ortam, evet=True)
    _satir_sec(dlg, "cursor")
    assert dlg.islem("kur") is not None
    _satir_sec(dlg, "cursor")
    sonuc = dlg.islem("kaldir")
    assert sonuc is not None and sonuc["yazildi"] is True
    veri = json.loads(mcp.read_text(encoding="utf-8"))
    assert "ekle" not in veri["mcpServers"]
    assert veri["mcpServers"]["baska"] == {"command": "baska-uygulama"}
    dlg.close()


def test_okunamayan_satirda_dugmeler_pasif(qapp, profil):
    ortam, _mcp = profil
    dlg = _dlg(ortam, evet=True)
    _satir_sec(dlg, "gemini_cli")
    assert not dlg.kur_btn.isEnabled()
    assert not dlg.kaldir_btn.isEnabled()
    assert dlg.islem("kur") is None
    dlg.close()


def test_secim_yoksa_islem_none(qapp, profil):
    ortam, _mcp = profil
    dlg = _dlg(ortam, evet=True)
    dlg.tablo.clearSelection()
    dlg.tablo.setCurrentCell(-1, -1)
    assert not dlg.kur_btn.isEnabled()
    assert not dlg.kaldir_btn.isEnabled()
    assert dlg.islem("kur") is None
    dlg.close()
