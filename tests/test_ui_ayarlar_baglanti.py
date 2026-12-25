"""Ayarlar penceresinin ana pencereye bağlanması (D5): düğme, iletişim kutusu, yerel sunucu.

Gerçek alt süreç BAŞLATILMAZ: `HttpSunucuYoneticisi` sahtesi kullanılır. Ollama gerekmez.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")  # offscreen eklentisinde yazı tipi bulunsun

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication  # noqa: E402

from src.ui.controller import EkleController  # noqa: E402
from src.ui.main_window import MainWindow  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def qsettings_izole(tmp_path, monkeypatch):
    """Arayüz ayarları gerçek depoya yazılmasın."""
    from PyQt6.QtCore import QSettings

    from src.ui.widgets import export_panel as ep

    monkeypatch.setenv("EKLE_AYAR_KLASORU", str(tmp_path / "ekle_ayar"))
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path))
    monkeypatch.setattr(ep, "QSettings",
                        lambda *_a, **_k: QSettings(QSettings.Format.IniFormat,
                                                    QSettings.Scope.UserScope, "EKLE", "EKLE"))


@pytest.fixture
def pencere(qapp, tmp_path):
    win = MainWindow(EkleController(use_llm=False), poll_ollama=False, show_summary=False)
    yield win
    win.close()


class SahteSinyal:
    """`httpDegisti` sinyalinin asgari taklidi."""

    def __init__(self) -> None:
        self.baglananlar: list = []

    def connect(self, islev) -> None:
        self.baglananlar.append(islev)


class SahteDialog:
    """`AyarlarDialog` yerine geçen sahte pencere: `exec` yalnız sayılır."""

    son: "SahteDialog | None" = None

    def __init__(self, parent=None) -> None:
        self.parent = parent
        self.exec_sayisi = 0
        self.httpDegisti = SahteSinyal()
        SahteDialog.son = self

    def exec(self) -> int:
        self.exec_sayisi += 1
        return 0


class SahteYonetici:
    """`HttpSunucuYoneticisi` yerine geçen sahte: süreç başlatmaz."""

    def __init__(self) -> None:
        self.baslat_sayisi = 0
        self.durdur_sayisi = 0

    def baslat(self) -> bool:
        self.baslat_sayisi += 1
        return True

    def durdur(self) -> None:
        self.durdur_sayisi += 1


def test_ayarlar_dugmesi_var(pencere):
    assert pencere.ayarlar_btn.text() == "Yapay Zekâ Uygulamasına Bağla"
    assert "Yapay zekâ" in pencere.ayarlar_btn.toolTip()


def test_ayarlar_ac_sahte_dialogu_bir_kez_acar(pencere):
    pencere.ayarlar_ac(dialog_sinifi=SahteDialog)
    dlg = SahteDialog.son
    assert dlg is not None
    assert dlg.exec_sayisi == 1
    assert dlg.parent is pencere
    assert dlg.httpDegisti.baglananlar == [pencere._http_ayari_degisti]


def test_http_ayari_degisince_sunucu_baslar_ve_durar(pencere):
    yonetici = SahteYonetici()
    pencere._http = yonetici
    pencere._http_ayari_degisti(True)
    assert yonetici.baslat_sayisi == 1
    pencere._http_ayari_degisti(False)
    assert yonetici.durdur_sayisi == 1


def test_kapanista_sunucu_durar(pencere):
    yonetici = SahteYonetici()
    pencere._http = yonetici
    pencere.close()
    assert yonetici.durdur_sayisi == 1


def test_pencere_kurulunca_surec_baslamaz(qapp, tmp_path, monkeypatch):
    """`MainWindow()` kurulurken hiçbir alt süreç başlamaz (sunucu yalnız `main` içinde başlar)."""
    from src.ui import http_sunucu

    sayac = {"baslat": 0}

    def sahte_baslat(self) -> bool:
        sayac["baslat"] += 1
        return False

    monkeypatch.setattr(http_sunucu.HttpSunucuYoneticisi, "baslat", sahte_baslat)
    win = MainWindow(EkleController(use_llm=False), poll_ollama=False, show_summary=False)
    try:
        assert sayac["baslat"] == 0
        assert win._http is None
    finally:
        win.close()


def test_http_sunucusunu_baslat_sahte_yonetici(pencere):
    yonetici = SahteYonetici()
    assert pencere.http_sunucusunu_baslat(yonetici) is True
    assert yonetici.baslat_sayisi == 1
    assert pencere._http is yonetici
