"""D1/KUSUR-1 — uygulama girişindeki `sys.excepthook`: yakalanmamış istisna çökertmesin.

Offscreen; Ollama/Tesseract gerekmez.
"""

from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication, QMessageBox  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def test_excepthook_istisnayi_kutuda_gosterir(qapp, monkeypatch) -> None:
    """Yakalanmamış istisna kullanıcı dostu kutuda gösterilir; süreç düşmez."""
    from src import main as giris

    gosterilen: list[tuple] = []
    monkeypatch.setattr(QMessageBox, "critical",
                        staticmethod(lambda *a, **k: gosterilen.append(a)))
    eski = sys.excepthook
    try:
        giris.kur_excepthook()
        assert sys.excepthook is giris.kullanici_hatasi
        try:
            raise RuntimeError("deneme hatası")
        except RuntimeError:
            sys.excepthook(*sys.exc_info())     # kanca istisnayı yutmamalı, fırlatmamalı
    finally:
        sys.excepthook = eski

    assert gosterilen, "hata kutusu açılmalı"
    baslik, metin = gosterilen[0][1], gosterilen[0][2]
    assert "Beklenmeyen" in baslik
    assert "deneme hatası" in metin


def test_excepthook_kutu_acilamazsa_cokmez(qapp, monkeypatch) -> None:
    """Kutu açılamazsa istisna günlüğe yazılır; kanca hata fırlatmaz."""
    from src import main as giris

    def _patlat(*_a, **_k):
        raise RuntimeError("kutu yok")

    monkeypatch.setattr(QMessageBox, "critical", staticmethod(_patlat))
    try:
        raise ValueError("ikinci deneme")
    except ValueError:
        giris.kullanici_hatasi(*sys.exc_info())   # fırlatmamalı
