"""Seçme pencereleri Belgeler'den, sonra en son kullanılan klasörden başlar; kopmuş klasör bekletmez."""
from __future__ import annotations

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtCore import QStandardPaths  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from src import ayarlar  # noqa: E402
from src.ui import main_window as mw  # noqa: E402
from src.ui.widgets import common  # noqa: E402
from src.ui.widgets import left_panel as lp  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _izole(tmp_path, monkeypatch):
    monkeypatch.setenv("EKLE_AYAR_KLASORU", str(tmp_path / "ayar"))
    monkeypatch.setenv("EKLE_MCP_ONAY_KLASORU", str(tmp_path / "onay"))


def _belgeler() -> str:
    return QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)


@pytest.fixture()
def pencereler(monkeypatch):
    """Seçme pencerelerini taklit eder: açılış klasörlerini kaydeder, `cevap` yolunu seçilmiş sayar."""
    kayit: dict = {"acilis": [], "cevap": ""}

    def dosya(_ebeveyn, _baslik, klasor="", *_a):
        kayit["acilis"].append(klasor)
        return kayit["cevap"], ""

    def klasor_sec(_ebeveyn, _baslik, klasor="", *_a):
        kayit["acilis"].append(klasor)
        return kayit["cevap"]

    for modul in (lp, mw):
        monkeypatch.setattr(modul.QFileDialog, "getOpenFileName", dosya)
        monkeypatch.setattr(modul.QFileDialog, "getExistingDirectory", klasor_sec)
    return kayit


def test_ilk_seferde_belgeler(qapp) -> None:
    assert common.baslangic_klasoru() == _belgeler()


def test_son_kullanilan_klasor_saklanir(qapp, tmp_path, pencereler) -> None:
    dava = tmp_path / "dava"
    dava.mkdir()
    sol = lp.LeftPanel()
    pencereler["cevap"] = str(dava / "dilekce.docx")
    sol.petition_card._browse()
    assert pencereler["acilis"][-1] == _belgeler()
    assert ayarlar.son_klasor() == str(dava)
    yeni = lp.LeftPanel()                           # program yeniden açılmış gibi
    yeni.petition_card._browse()
    assert pencereler["acilis"][-1] == str(dava)


def test_vazgecince_klasor_degismez(qapp, pencereler) -> None:
    sol = lp.LeftPanel()
    sol.folder_card._browse()
    assert ayarlar.son_klasor() == ""


def test_ek_klasoru_dilekcenin_klasorunden_baslar(qapp, tmp_path, pencereler) -> None:
    baska, dava = tmp_path / "baska", tmp_path / "dava"
    baska.mkdir()
    dava.mkdir()
    ayarlar.yaz("son_klasor", str(baska))
    sol = lp.LeftPanel()
    sol.petition_card.set_path(dava / "dilekce.docx")
    sol.folder_card._browse()
    assert pencereler["acilis"][-1] == str(dava)


def test_kayitli_dava_penceresi_ayni_kurala_uyar(qapp, tmp_path, pencereler) -> None:
    win = mw.MainWindow(poll_ollama=False, show_summary=False)
    try:
        win.open_saved_case()
        assert pencereler["acilis"][-1] == _belgeler()
        ayarlar.yaz("son_klasor", str(tmp_path))
        win.open_saved_case()
        assert pencereler["acilis"][-1] == str(tmp_path)
    finally:
        win.close()


def test_silinmis_klasorde_belgelere_dusulur(qapp, tmp_path) -> None:
    ayarlar.yaz("son_klasor", str(tmp_path / "yok"))
    assert common.baslangic_klasoru() == _belgeler()


def test_yanit_vermeyen_klasor_bekletmez(qapp, tmp_path, monkeypatch) -> None:
    ayarlar.yaz("son_klasor", r"\\kopuk-sunucu\paylasim")
    monkeypatch.setattr(common, "KLASOR_DENETIM_SN", 0.1)
    monkeypatch.setattr(common.os.path, "isdir", lambda _y: time.sleep(3) or True)
    basla = time.perf_counter()
    assert common.baslangic_klasoru() == _belgeler()
    assert time.perf_counter() - basla < 1.5
