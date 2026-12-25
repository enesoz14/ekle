"""Mac'e özgü arayüz davranışları (sahte platformla Windows'ta da koşar) ve Mac paket dosyaları."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from src import plat  # noqa: E402
from src.plat import yollar  # noqa: E402
from src.ui import main_window as mw  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def pencere(qapp, monkeypatch):
    acilanlar = []
    monkeypatch.setattr(mw.QDesktopServices, "openUrl", lambda url: acilanlar.append(url.toString()))

    pencereler = []

    def kur(platform: str):
        monkeypatch.setattr(plat, "_ZORLA", platform)
        w = mw.MainWindow(poll_ollama=False)
        w.acilanlar = acilanlar
        pencereler.append(w)
        return w

    yield kur
    for w in pencereler:
        w.close()
        w.deleteLater()
    qapp.processEvents()


def test_mac_yerel_pencere_cercevesi(pencere):
    w = pencere("mac")
    assert not w.windowFlags() & Qt.WindowType.FramelessWindowHint
    assert w.title_bar.isHidden()


def test_windows_cercevesiz_pencere_aynen(pencere):
    w = pencere("windows")
    assert w.windowFlags() & Qt.WindowType.FramelessWindowHint
    assert not w.title_bar.isHidden()


@pytest.mark.parametrize("platform, kurulu, kabul, beklenen", [
    ("mac", False, "sayfa", [yollar.OLLAMA_INDIRME_ADRESI]),
    ("mac", False, "", []),
    ("mac", True, "sayfa", []),
    ("windows", False, "sayfa", []),
])
def test_ollama_onerisi(pencere, monkeypatch, platform, kurulu, kabul, beklenen):
    w = pencere(platform)
    monkeypatch.setattr(yollar, "ollama_kurulu_mu", lambda: kurulu)
    monkeypatch.setattr(w, "_mac_ollama_soru", lambda: kabul)
    w._mac_ollama_oner()
    assert w.acilanlar == beklenen


def test_mac_libreoffice_indirme_sayfasi_acar(pencere):
    from src.plat import libreoffice

    w = pencere("mac")
    w._libreoffice_kur()
    assert w.acilanlar == [libreoffice.INDIRME_ADRESI]


def test_mac_paket_dosyalari():
    betik = (ROOT / "packaging" / "build_mac.sh").read_bytes()
    assert b"\r\n" not in betik
    spec = (ROOT / "packaging" / "ekle_mac.spec").read_text(encoding="utf-8")
    compile(spec, "ekle_mac.spec", "exec")
    assert "target_arch=MIMARI" in spec
    assert (ROOT / "packaging" / "mac_kurulum_oku.txt").is_file()
    # Betiğin gömdüğü yer ile uygulamanın aradığı yer aynı olmalı.
    assert b"Contents/Resources/bin/tesseract" in betik
