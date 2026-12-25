"""P17: `src/main.py` (uygulama kimliği + arayüz yazı tipi) ve `_blend_title_bar` çağrı noktaları.

Windows değerleri bugünküyle birebir aynı kalmalı (ALTIN); Mac'te başlık çubuğu boyanmaz.
Gerçek `ctypes.windll` çağrısı YAPILMAZ (katman işlevi yamalanır).
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")  # offscreen eklentisinde yazı tipi bulunsun

import types  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication  # noqa: E402

from src.ui import main_window as mw  # noqa: E402
from src.ui import style  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def qsettings_izole(tmp_path, monkeypatch):
    """Arayüz paneli ayarları geçici INI dosyasına yönlendirilir (test_ui.py ile aynı)."""
    from PyQt6.QtCore import QSettings

    from src.ui.widgets import export_panel as ep

    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path))
    monkeypatch.setattr(ep, "QSettings",
                        lambda *_a, **_k: QSettings(QSettings.Format.IniFormat,
                                                    QSettings.Scope.UserScope, "EKLE", "EKLE"))


def test_kaynak_platform_denetimi_yok():
    main_kaynak = (ROOT / "src" / "main.py").read_text(encoding="utf-8")
    assert "sys.platform" not in main_kaynak
    assert "windll" not in main_kaynak
    assert 'uygulama_kimligi_ayarla("EKLE.DavaEki.App")' in main_kaynak
    assert "arayuz_yazi_tipi()" in main_kaynak

    mw_kaynak = (ROOT / "src" / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "windll" not in mw_kaynak
    assert "sys.platform" not in mw_kaynak


def _colorref(hex_color: str) -> int:
    """Eski (bölüm 1 öncesi) formül — ALTIN."""
    r, g, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    return r | (g << 8) | (b << 16)


@pytest.fixture()
def kaydedici(monkeypatch):
    cagrilar = []

    def sahte_boya(hwnd, ozellikler):
        cagrilar.append((hwnd, ozellikler))

    monkeypatch.setattr(mw._plat_sistem, "windows_baslik_cubugu_boya", sahte_boya)
    return cagrilar


def test_blend_title_bar_mac_cagirmaz(qapp, monkeypatch, kaydedici):
    monkeypatch.setattr("src.plat._ZORLA", "mac")
    mw._blend_title_bar(types.SimpleNamespace(winId=lambda: 1234))
    assert kaydedici == []


def test_blend_title_bar_windows_altin(qapp, monkeypatch, kaydedici):
    monkeypatch.setattr("src.plat._ZORLA", "windows")
    mw._blend_title_bar(types.SimpleNamespace(winId=lambda: 1234))
    assert len(kaydedici) == 1
    hwnd, ozellikler = kaydedici[0]
    assert hwnd == 1234
    assert ozellikler == ((20, 0),
                          (35, _colorref(style.BG)),
                          (34, _colorref(style.BG)),
                          (36, _colorref(style.TEXT)))
