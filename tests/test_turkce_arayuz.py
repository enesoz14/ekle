"""Qt'nin kendi düğme ve menü yazıları Türkçe görünür (Tamam, Evet, Hayır, Kopyala, Yapıştır)."""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PyQt6")

from PyQt6.QtCore import QTranslator  # noqa: E402
from PyQt6.QtWidgets import QApplication, QLineEdit, QMessageBox  # noqa: E402

from src import main as ana  # noqa: E402


@pytest.fixture
def app():
    uygulama = QApplication.instance() or QApplication([])
    for cevirmen in uygulama.findChildren(QTranslator):       # önceki testlerin (ör. MCP pencereleri) kurduğu
        uygulama.removeTranslator(cevirmen)
    onceki = set(uygulama.findChildren(QTranslator))
    yield uygulama
    for cevirmen in set(uygulama.findChildren(QTranslator)) - onceki:   # öteki testler İngilizce yazılarla koşar
        uygulama.removeTranslator(cevirmen)
        cevirmen.deleteLater()


def test_soru_kutusu_dugmeleri_turkce(app):
    ana.turkce_arayuz(app)
    d = QMessageBox.StandardButton
    kutu = QMessageBox(QMessageBox.Icon.Question, "Soru", "Metin", d.Yes | d.No | d.Ok | d.Cancel)
    yazilar = {b.text().replace("&", "") for b in kutu.buttons()}
    kutu.deleteLater()
    assert yazilar == {"Evet", "Hayır", "Tamam", "İptal"}


def test_metin_kutusu_sag_tik_menusu_turkce(app):
    ana.turkce_arayuz(app)
    kutu = QLineEdit("metin")
    menu = kutu.createStandardContextMenu()
    yazilar = {a.text().split("\t")[0].replace("&", "") for a in menu.actions() if a.text()}
    menu.deleteLater()
    kutu.deleteLater()
    assert {"Kes", "Kopyala", "Yapıştır"} <= yazilar


def test_ceviri_dosyasi_yoksa_acilis_surer(app, monkeypatch, tmp_path):
    from PyQt6.QtCore import QLibraryInfo

    monkeypatch.setattr(QLibraryInfo, "path", staticmethod(lambda _: str(tmp_path)))
    ana.turkce_arayuz(app)
    kutu = QMessageBox(QMessageBox.Icon.Question, "Soru", "Metin", QMessageBox.StandardButton.Yes)
    yazi = kutu.buttons()[0].text().replace("&", "")
    kutu.deleteLater()
    assert yazi == "Yes"
