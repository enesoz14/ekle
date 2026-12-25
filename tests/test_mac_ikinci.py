"""Mac arayüz farkları: iki dal da (Windows aynen, Mac değişik) sahte platformla sınanır."""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

import sys  # noqa: E402

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication, QLabel  # noqa: E402

from src import plat  # noqa: E402
from src.parsers import client_folder_indexer as indeksleyici  # noqa: E402
from src.plat import libreoffice, sistem, yollar  # noqa: E402
from src.ui import main_window as mw, style  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def ayar(tmp_path, monkeypatch):
    monkeypatch.setenv("EKLE_AYAR_KLASORU", str(tmp_path / "ayar"))


@pytest.fixture
def pencere(qapp):
    acik = []
    # Önceki testlerden açık kalan ilerleme penceresi "program meşgul" sayılır (_mesgul_mu); kapatılır.
    for _ in range(10):
        kalan = qapp.activeModalWidget()
        if kalan is None:
            break
        kalan.hide()

    def kur():
        w = mw.MainWindow(poll_ollama=False, show_summary=False)
        acik.append(w)
        return w

    yield kur
    for w in acik:
        w.close()


def test_yazi_boyu_yalniz_mac_te_buyur(monkeypatch):
    ornek = "a { font-size: 9pt; } b { font-size: 7.5pt; letter-spacing: 6px; padding: 12px; }"
    monkeypatch.setattr(plat, "_ZORLA", "windows")
    assert style.mac_olcek(ornek) == ornek
    assert "font-size: 9pt" in style.QSS or sys.platform == "darwin"
    monkeypatch.setattr(plat, "_ZORLA", "mac")
    assert style.mac_olcek(ornek) == ("a { font-size: 12pt; } b { font-size: 10pt; letter-spacing: 6px; "
                                      "padding: 12px; }")


@pytest.mark.parametrize("platform, punto", [("windows", "11pt"), ("mac", "14.7pt")])
def test_satir_ici_boylar(qapp, monkeypatch, platform, punto):
    from src.ui.widgets import left_panel, rehber

    monkeypatch.setattr(plat, "_ZORLA", platform)
    p = left_panel.LeftPanel()
    p.set_eksik(6)
    assert f"font-size: {punto}" in p.dot.styleSheet()
    balon = rehber._Balon(None)
    assert ("font-size: 8pt" in balon.styleSheet()) is (platform == "windows")


@pytest.mark.parametrize("platform", ["windows", "mac"])
def test_hakkinda_yeni_surum_satiri_yalniz_mac(qapp, monkeypatch, platform):
    from src.ui.dialogs import hakkinda_dialog as hd

    monkeypatch.setattr(plat, "_ZORLA", platform)
    monkeypatch.setattr(sistem, "guncelleme_destekleniyor", lambda: platform == "windows")
    d = hd.HakkindaDialog()
    metinler = [e.text() for e in d.findChildren(QLabel)]
    assert (hd.MAC_SURUM_METNI in metinler) is (platform == "mac")
    assert d.denetim_kutusu.isHidden() is (platform == "mac")
    d.close()


@pytest.mark.parametrize("surum, sonuc", [("13.7.1", False), ("14.0", True), ("15.6", True), ("10.16", True), ("", True)])
def test_ollama_en_dusuk_macos(monkeypatch, surum, sonuc):
    import platform as pf

    monkeypatch.setattr(pf, "mac_ver", lambda: (surum, ("", "", ""), ""))
    monkeypatch.setattr(plat, "_ZORLA", "mac")
    assert sistem.ollama_destekleniyor() is sonuc
    monkeypatch.setattr(plat, "_ZORLA", "windows")
    assert sistem.ollama_destekleniyor() is True


def test_eski_macos_ta_kurulum_onerilmez_tek_cumle(pencere, monkeypatch):
    monkeypatch.setattr(plat, "_ZORLA", "mac")
    w = pencere()
    monkeypatch.setattr(yollar, "ollama_kurulu_mu", lambda: False)
    monkeypatch.setattr(sistem, "ollama_destekleniyor", lambda: False)
    monkeypatch.setattr(w, "_mac_ollama_soru", lambda: pytest.fail("kurulum sorulmamalı"))
    w._mac_ollama_oner()
    assert not w.yz_bildirim.isHidden()
    assert any(e.text() == mw.MAC_ESKI_OLLAMA_METNI for e in w.yz_bildirim.findChildren(QLabel))
    assert w.yz_bildirim.y() == 58                        # gizli başlık çubuğunun boyu eklenmez


def test_windows_ta_bildirim_yeri_ayni(pencere, monkeypatch):
    monkeypatch.setattr(plat, "_ZORLA", "windows")
    w = pencere()
    w.yz_bildirim.bildir("a", "b")
    w._bildirimi_yerlestir()
    assert w.yz_bildirim.y() == w.title_bar.height() + 58 == 90


def test_ollama_sorusu_kilavuz_acikken_bekler(pencere, monkeypatch):
    monkeypatch.setattr(plat, "_ZORLA", "mac")
    w = pencere()
    monkeypatch.setattr(yollar, "ollama_kurulu_mu", lambda: False)
    monkeypatch.setattr(sistem, "ollama_destekleniyor", lambda: True)
    soruldu, ertelenen = [], []
    monkeypatch.setattr(w, "_mac_ollama_soru", lambda: soruldu.append(1) or False)
    monkeypatch.setattr(mw.QTimer, "singleShot", staticmethod(lambda ms, f: ertelenen.append(f)))
    monkeypatch.setattr(w, "_acik_rehber", lambda: object())
    w._mac_ollama_oner()
    assert soruldu == [] and len(ertelenen) == 1
    monkeypatch.setattr(w, "_acik_rehber", lambda: None)
    ertelenen.pop()()
    assert soruldu == [1] and ertelenen == []


@pytest.mark.parametrize("platform, var, beklenen", [("mac", False, True), ("mac", True, False),
                                                    ("windows", False, False)])
def test_word_eki_duz_yaziya_dusunce_libreoffice_notu(pencere, monkeypatch, platform, var, beklenen):
    monkeypatch.setattr(plat, "_ZORLA", platform)
    w = pencere()
    belge = type("B", (), {"errors": [indeksleyici.DUZ_METIN_NOTU], "original_name": "a.docx"})()
    monkeypatch.setattr(libreoffice, "soffice_var", lambda: var)
    monkeypatch.setattr(type(w.ctl), "documents", property(lambda self: [belge]), raising=False)
    assert w._mac_libreoffice_gerekli() is beklenen


@pytest.mark.parametrize("platform", ["windows", "mac"])
def test_libreoffice_sorusu_metni(pencere, monkeypatch, platform):
    from PyQt6.QtWidgets import QMessageBox

    monkeypatch.setattr(plat, "_ZORLA", platform)
    w = pencere()
    gorulen = []
    monkeypatch.setattr(QMessageBox, "exec", lambda self: gorulen.append(self.text() + self.informativeText()))
    w._libreoffice_soru()
    assert ("kapatıp yeniden açın" in gorulen[0]) is (platform == "mac")
    assert ("Windows yönetici izni" in gorulen[0]) is (platform == "windows")


@pytest.mark.parametrize("platform", ["windows", "mac"])
def test_tesseract_uyarisi_yonergesi(monkeypatch, platform):
    from src.ui.controller import EkleController

    monkeypatch.setattr(plat, "_ZORLA", platform)
    ctl = EkleController(use_llm=False, ocr=False)
    monkeypatch.setattr(indeksleyici, "okunamayanlar", lambda docs: [])
    monkeypatch.setattr(indeksleyici, "yazisi_okunamayanlar", lambda docs: [object()])
    monkeypatch.setattr(indeksleyici, "tesseract_available", lambda: False)
    metin = ctl.okunamayan_uyarilari()[0]
    assert metin.startswith("Yazı tanıma bileşeni (Tesseract) kurulu değil")
    assert ("kurulum dosyasını" in metin) is (platform == "windows")
    assert ("Uygulamalar klasöründekinin" in metin) is (platform == "mac")
