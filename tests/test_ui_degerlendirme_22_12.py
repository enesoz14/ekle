"""22.12 arayüz değerlendirmesi: yanıltıcı boş ileti, soluk yazı, alçak pencere, ham hata metni."""

from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import shutil
from pathlib import Path

import pytest
from PyQt6.QtWidgets import QApplication, QLabel

from src.ui import style
from src.ui.main_window import ALCAK_PENCERE, ORTA_UST, MainWindow
from src.ui.widgets import drawer as drawer_mod
from src.ui.widgets.common import InfoIcon
from src.ui.widgets.preview import CIZIM_HATASI, HAZIRLAMA_HATASI

TEST_DATA = Path(__file__).resolve().parents[1] / "test_data"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(qapp):
    w = MainWindow(poll_ollama=False, show_summary=False, error_handler=lambda _m: None)
    w.left.llm_check.setChecked(False)
    yield w
    w.close()


def _analiz(w, kok: Path) -> None:
    veri = kok / "veri"
    shutil.copytree(TEST_DATA, veri, dirs_exist_ok=True)
    w._ask_raw = lambda _k, _c: False
    w.set_petition(veri / "dilekce_ornek.docx")
    w.set_client_folder(veri / "client_folder")
    w.set_output_dir(kok / "cikti")
    w.run_analysis_sync()


def test_bos_cekmece_iletisi_duruma_uyar(win, tmp_path):
    d = win.drawer
    assert d.bos_mesaj.text() == drawer_mod.BOS_ONCE_MESAJ
    _analiz(win, tmp_path)
    assert d.bos_metni() == drawer_mod.BOS_MESAJ
    belgeler = win.ctl.documents
    win.ctl.documents = []
    assert d.bos_metni() == drawer_mod.BOS_BELGESIZ_MESAJ
    win.ctl.documents = belgeler
    baska = tmp_path / "baska"
    baska.mkdir()
    win.set_client_folder(baska)
    assert d.bos_mesaj.text() == drawer_mod.BOS_ONCE_MESAJ
    d._birakma_vurgu(True)
    d._birakma_vurgu(False)
    assert d.bos_mesaj.text() == drawer_mod.BOS_ONCE_MESAJ


def _kontrast(a: str, b: str) -> float:
    def lum(h):
        c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    x, y = sorted((lum(a), lum(b)), reverse=True)
    return (x + 0.05) / (y + 0.05)


@pytest.mark.parametrize("yazi", [style.MUTED, style.AMBER, style.GREEN, style.BADGE_RED])
@pytest.mark.parametrize("zemin", [style.BG, style.CARD, style.SURFACE, style.ACCENT_SOFT])
def test_kucuk_yazi_kontrasti(yazi, zemin):
    if yazi == style.BADGE_RED and zemin in (style.BG, style.ACCENT_SOFT):
        pytest.skip("kırmızı yazı yalnız kart/beyaz üzerinde")
    assert _kontrast(yazi, zemin) >= 4.5


def test_rozet_kontrasti():
    for zemin, yazi in style.BADGES.values():
        assert _kontrast(yazi, zemin) >= 4.5


def test_alcak_pencere_yogun_yuksek_pencere_normal(win, qapp):
    # Ekrandan bağımsız: boyut olayını beklemeden yüksekliği taklit et.
    for yukseklik, alcak in ((ALCAK_PENCERE - 100, True), (ORTA_UST, False)):    # 1000+: bol yerleşim
        win.height = lambda y=yukseklik: y
        win._yogunluk_ayarla()
        assert win.kpi_annex.yogun is alcak
        assert win.tree_ipucu.isHidden() is alcak
        assert win.tree_kisa_ipucu.isHidden() is not alcak
        assert (win.export_scroll.minimumHeight() > 0) is alcak
    # açıklama kaybolmaz: (i) ipucunda tam metin durur
    ipucu = win.tree_kisa_ipucu.findChild(InfoIcon).toolTip()
    assert style.CONFIDENCE_HELP in ipucu
    assert style.CONFIDENCE_HELP in win.tree_ipucu.text()
    assert all(k.sub.text() for k in (win.kpi_annex, win.kpi_matched, win.kpi_unmatched, win.kpi_translate))
    assert isinstance(win.tree_ipucu, QLabel)


def test_onizleme_ham_hata_gostermez(win, tmp_path, monkeypatch, caplog):
    _analiz(win, tmp_path)
    p = win.preview
    gizli = r"C:\Users\birisi\dosya.pdf"

    def patla(*_a, **_k):
        raise RuntimeError(f"Failed to open file '{gizli}'")

    monkeypatch.setattr("src.ui.widgets.preview.render_page", patla)
    p.show_match(win.ctl.matching.matches[0].id)
    assert p.page_label.text() == CIZIM_HATASI
    assert gizli in caplog.text or "Sayfa çizilemedi" in caplog.text
    monkeypatch.setattr(win.ctl, "preview_pages", patla)
    p.refresh()
    assert p.caption.text() == HAZIRLAMA_HATASI
    assert gizli not in p.caption.text() + p.page_label.text()


@pytest.mark.skipif(os.name != "nt", reason="uzun yol sınırı yalnız Windows'ta")
def test_uzun_yol_surukle_birak_kabul_edilir(qapp, tmp_path):
    from PyQt6.QtCore import QMimeData, QUrl

    from src.plat.dosya import onekli
    from src.ui.widgets.left_panel import DropCard

    klasor = tmp_path
    while len(str(klasor)) < 270:
        klasor = klasor / ("uzun_klasor_adi_" * 3)
    os.makedirs(onekli(klasor))
    dilekce = klasor / "dilekce.docx"
    with open(onekli(dilekce), "wb") as f:
        f.write(b"x")
    try:
        for folder, yol in ((True, klasor), (False, dilekce)):
            kart = DropCard("Başlık", "Seç…", "ipucu", folder=folder)
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(str(yol))])
            assert kart._ok(mime) == yol          # öneksiz, olduğu gibi iletilir
    finally:
        shutil.rmtree(onekli(tmp_path / ("uzun_klasor_adi_" * 3)), ignore_errors=True)


@pytest.mark.skipif(sys.platform == "darwin", reason="Ölçü/piksel denetimi Windows görünümüne göre; Mac'te ekran görüntüsünden bakılır")
@pytest.mark.parametrize("sinif", ["QRadioButton", "QCheckBox"])
def test_secili_gosterge_gorunur(qapp, sinif):
    """Windows 11 stilinde seçili yuvarlak hiç çizilmiyordu; gösterge koyu dolgulu olmalı."""
    from PyQt6 import QtWidgets
    w = QtWidgets.QWidget()
    w.setStyleSheet(style.QSS)
    yer = QtWidgets.QVBoxLayout(w)
    dugme = getattr(QtWidgets, sinif)("x")
    yer.addWidget(dugme)

    def koyu() -> int:
        w.resize(120, 50)
        im = dugme.grab().toImage()
        return sum(im.pixelColor(x, y).lightness() < 90 for x in range(min(18, im.width())) for y in range(im.height()))

    bos = koyu()
    dugme.setChecked(True)
    assert koyu() > bos + 20
