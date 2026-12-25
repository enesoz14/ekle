"""SIRA5P3 P18 — kullanıcıya gösterilen kısayol metinleri Mac'te ⌘ (katman çağrısı; offscreen).

Windows'ta metinler birebir aynı kalır; Mac'te yalnız `sistem.kisayol(...)` ile sarılan sabit
kısım değişir. AST denetimi, elle yazılmış "Ctrl" metni kalmadığını doğrular.
"""

from __future__ import annotations

import ast
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")  # offscreen eklentisinde yazı tipi bulunsun

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication  # noqa: E402

from src.ui.main_window import MainWindow  # noqa: E402

KOK = Path(__file__).resolve().parents[1]
DOSYALAR = (
    KOK / "src" / "ui" / "main_window.py",
    KOK / "src" / "ui" / "widgets" / "drawer.py",
    KOK / "src" / "ui" / "dialogs" / "belge_buyut.py",
)

GERI_AL_IPUCU = "Son değiştirmeyi geri alır (Ctrl+Z)"
SECIM_IPUCU = "Seçili belgeler birlikte sürüklenir (çoklu seçim: Ctrl/Shift ya da kutu)"


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def qsettings_izole(tmp_path, monkeypatch):
    """Arayüz paneli ayarları gerçek kayıt defterine yazmasın (test_ui.py başlığından kopya)."""
    from PyQt6.QtCore import QSettings

    from src.ui.widgets import export_panel as ep

    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path))
    monkeypatch.setattr(ep, "QSettings",
                        lambda *_a, **_k: QSettings(QSettings.Format.IniFormat,
                                                    QSettings.Scope.UserScope, "EKLE", "EKLE"))


def _docstring_kimlikleri(agac: ast.AST) -> set[int]:
    """Modül/sınıf/işlev gövdesinin ilk ifadesi olan dizge sabitlerinin `id()` kümesi."""
    kimlikler: set[int] = set()
    for dugum in ast.walk(agac):
        if not isinstance(dugum, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        govde = getattr(dugum, "body", [])
        if not govde:
            continue
        ilk = govde[0]
        if isinstance(ilk, ast.Expr) and isinstance(ilk.value, ast.Constant) \
                and isinstance(ilk.value.value, str):
            kimlikler.add(id(ilk.value))
    return kimlikler


def test_ctrl_metinleri_kisayoldan_gecer():
    """Docstring/yorum dışında kalan her "Ctrl" metni `kisayol(` çağrısıyla sarılmış olmalı."""
    ihlaller: list[str] = []
    for yol in DOSYALAR:
        kaynak = yol.read_text(encoding="utf-8-sig")
        satirlar = kaynak.splitlines()
        agac = ast.parse(kaynak, filename=str(yol))
        docstringler = _docstring_kimlikleri(agac)
        for dugum in ast.walk(agac):
            if not isinstance(dugum, ast.Constant) or not isinstance(dugum.value, str):
                continue
            if id(dugum) in docstringler or "Ctrl" not in dugum.value:
                continue
            satir = satirlar[dugum.lineno - 1] if 0 < dugum.lineno <= len(satirlar) else ""
            if "kisayol(" not in satir:
                ihlaller.append(f"{yol.name}:{dugum.lineno}: {dugum.value!r}")
    assert not ihlaller, "kisayol() ile sarılmayan kısayol metni: " + " | ".join(ihlaller)


def _pencere(qapp) -> MainWindow:
    return MainWindow(poll_ollama=False, show_summary=False)


def test_windows_ipuclari_aynen(qapp, monkeypatch):
    """ALTIN: Windows'ta araç ipuçları bugünkü metinle birebir aynı."""
    monkeypatch.setattr("src.plat._ZORLA", "windows")
    win = _pencere(qapp)
    try:
        assert win.tree_undo_btn.toolTip() == GERI_AL_IPUCU
        assert win.drawer.undo_btn.toolTip() == GERI_AL_IPUCU
        assert win.drawer.secim_label.toolTip() == SECIM_IPUCU
    finally:
        win.close()
        win.deleteLater()


def test_mac_ipuclari_komut_isaretli(qapp, monkeypatch):
    """Mac'te sabit "Ctrl" parçaları ⌘ olur; çevre metin değişmez."""
    monkeypatch.setattr("src.plat._ZORLA", "mac")
    win = _pencere(qapp)
    try:
        assert win.tree_undo_btn.toolTip() == "Son değiştirmeyi geri alır (⌘Z)"
        assert win.drawer.undo_btn.toolTip() == "Son değiştirmeyi geri alır (⌘Z)"
        assert win.drawer.secim_label.toolTip() == \
            "Seçili belgeler birlikte sürüklenir (çoklu seçim: ⌘/Shift ya da kutu)"
    finally:
        win.close()
        win.deleteLater()
