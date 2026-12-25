"""P16: "Klasörü aç" ve kendini güncelleme çağrı noktalarının platform katmanından beslenmesi.

Windows davranışı bugünküyle birebir aynı kalmalı (ALTIN); Mac'te klasör ``open`` ile açılır ve
kendini güncelleme kapalıdır. Gerçek dosya yöneticisi / ağ çağrısı YAPILMAZ.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")  # offscreen eklentisinde yazı tipi bulunsun

import sys  # noqa: E402
import types  # noqa: E402

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication  # noqa: E402

from src.plat import sistem  # noqa: E402
from src.ui import update_flow  # noqa: E402
from src.ui.dialogs.dialogs import ExportSummaryDialog  # noqa: E402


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


def test_open_folder_katmani_cagirir(qapp, monkeypatch, tmp_path):
    kayit = []
    monkeypatch.setattr(sistem, "klasoru_ac", lambda y: kayit.append(y) or True)
    # Diyalog kurulmaz: yalnız çağrı noktası denetlenir.
    ExportSummaryDialog.open_folder(types.SimpleNamespace(out_dir=tmp_path))
    assert kayit == [tmp_path]


class _SahteCheckThread:
    """Ağ yok: yalnız `found.connect` ve `start` sayılır."""

    sayac = 0

    def __init__(self) -> None:
        self.found = types.SimpleNamespace(connect=lambda *_a, **_k: None)

    def start(self) -> None:
        type(self).sayac += 1


@pytest.fixture()
def sahte_guncelleme(monkeypatch):
    monkeypatch.setattr(update_flow, "UPDATE_MANIFEST_URL", "https://ornek.invalid/latest.json")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    _SahteCheckThread.sayac = 0
    monkeypatch.setattr(update_flow, "_CheckThread", _SahteCheckThread)
    return _SahteCheckThread


def test_guncelleme_mac_kapali(qapp, monkeypatch, sahte_guncelleme):
    monkeypatch.setattr("src.plat._ZORLA", "mac")
    update_flow.UpdateFlow(None).start()
    assert sahte_guncelleme.sayac == 0


def test_guncelleme_windows_acik(qapp, monkeypatch, sahte_guncelleme):
    monkeypatch.setattr("src.plat._ZORLA", "windows")
    update_flow.UpdateFlow(None).start()
    assert sahte_guncelleme.sayac == 1
