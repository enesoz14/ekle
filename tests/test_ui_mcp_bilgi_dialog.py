"""SIRA5C C2 — MCP bilgi penceresi (`McpBilgiDialog`) testleri. Ollama gerekmez, pencere açılmaz."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")  # offscreen eklentisinde yazı tipi bulunsun

import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication, QDialog, QLabel  # noqa: E402

from src import yasal_metinler  # noqa: E402
from src.ui.dialogs.mcp_bilgi_dialog import McpBilgiDialog  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def qsettings_izole(tmp_path, monkeypatch):
    """Panel ayarları geçici INI dosyasına yönlendirilir (gerçek kayıt defterine yazılmaz)."""
    from PyQt6.QtCore import QSettings

    from src.ui.widgets import export_panel as ep

    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path))
    monkeypatch.setattr(ep, "QSettings",
                        lambda *_a, **_k: QSettings(QSettings.Format.IniFormat,
                                                    QSettings.Scope.UserScope, "EKLE", "EKLE"))


def _metin(pencere) -> str:
    """Penceredeki tüm yazı etiketlerinin metni (kullanıcının gördüğü metin)."""
    return "\n".join(etiket.text() for etiket in pencere.findChildren(QLabel))


def test_baslik_giris_ve_not(qapp) -> None:
    dlg = McpBilgiDialog()
    assert dlg.windowTitle() == yasal_metinler.MCP_BILGI_BASLIK
    toplam = _metin(dlg)
    assert yasal_metinler.MCP_BILGI_GIRIS in toplam
    assert yasal_metinler.MCP_BILGI_NOTU in toplam
    assert "Avantajlar" in toplam
    assert "Dezavantajlar" in toplam


def test_tum_maddeler_gorunur(qapp) -> None:
    """Avantaj/dezavantaj maddelerinin tamamı pencere metninde geçer."""
    toplam = _metin(McpBilgiDialog())
    for madde in yasal_metinler.MCP_AVANTAJLAR + yasal_metinler.MCP_DEZAVANTAJLAR:
        assert madde in toplam, f"madde görünmüyor: {madde[:40]}"


def test_teknik_terim_gecmez(qapp) -> None:
    """Kullanıcıya model/teknik terim gösterilmez."""
    kucuk = _metin(McpBilgiDialog()).lower()
    for terim in ("qwen", "ollama", "token", "json"):
        assert terim not in kucuk, f"teknik terim görünüyor: {terim}"


def test_boyut_sinirlari(qapp) -> None:
    """Pencere 1280×720 ekrana sığar, okunabilir alt sınırı vardır."""
    dlg = McpBilgiDialog()
    ipucu = dlg.sizeHint()
    assert ipucu.width() <= 900 and ipucu.height() <= 680, (ipucu.width(), ipucu.height())
    en, boy = dlg.minimumSize().width(), dlg.minimumSize().height()
    assert en >= 560 and boy >= 480, (en, boy)


def test_anladim_dugmesi_kapatir(qapp) -> None:
    dlg = McpBilgiDialog()
    assert dlg.tamam_btn.text() == "Anladım"
    dlg.tamam_btn.click()
    assert dlg.result() == int(QDialog.DialogCode.Accepted)
