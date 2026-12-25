"""%150 ölçekli 1080p ekran (1280×693 mantıksal): ana pencere ekrana sığar, tablo düğmeleri kırpılmaz.

Gerçek Windows yazı tipi/biçemiyle bulunan kusurlar (23.12.2026): ✓ işareti düğme dolgusu yüzünden "/" gibi
görünüyordu; "Değiştir" kesiliyordu. (Bilgi şeridi açıkken yükseklik denetimi: `_olcek_d3_betik.py`.)
"""
from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QApplication, QToolButton

from src.ui import style
from src.ui.widgets.match_tree import C_ACT, C_NAME, _ActionBar, _islem_asgarisi


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def pencere(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("EKLE_AYAR_KLASORU", str(tmp_path / "ayar"))
    monkeypatch.setenv("EKLE_MCP_ONAY_KLASORU", str(tmp_path / "onay"))
    from src.ui.controller import EkleController
    from src.ui.main_window import MainWindow
    from tests._session_yardim import dava_kur

    dilekce, klasor = dava_kur(tmp_path / "dava")
    ctl = EkleController(use_llm=False, ocr=False)
    ctl.petition, ctl.client_folder, ctl.output_dir = dilekce, klasor, tmp_path / "cikti"
    ctl.run_analysis(lambda *_a: False)
    win = MainWindow(controller=ctl, poll_ollama=False, show_summary=False)
    win.setMinimumSize(0, 0)
    win.resize(1280, 693)
    win.show()
    win.refresh_all()
    for _ in range(4):
        qapp.processEvents()
    yield win
    win.close()


def _boyali_en(dugme: QToolButton) -> int:
    """Düğmenin ortasındaki yazı renginin (koyu/renkli piksel) kapladığı genişlik."""
    im = dugme.grab().toImage()
    sutunlar = [x for x in range(4, im.width() - 4)
                if any(QColor(im.pixel(x, y)).lightness() < 170 for y in range(4, im.height() - 4))]
    return sutunlar[-1] - sutunlar[0] + 1 if sutunlar else 0


@pytest.mark.skipif(sys.platform == "darwin", reason="Ölçü/piksel denetimi Windows görünümüne göre; Mac'te ekran görüntüsünden bakılır")
def test_onay_ve_ret_isareti_kirpilmaz(qapp) -> None:
    bar = _ActionBar(lambda: None, lambda: None, False)
    bar.setStyleSheet(style.QSS)
    bar.show()
    qapp.processEvents()
    for ad in ("ok", "no"):
        d = bar.findChild(QToolButton, ad)
        metin_en = d.fontMetrics().boundingRect(d.text()).width()
        assert _boyali_en(d) >= metin_en * 0.7, ad
    bar.close()


@pytest.mark.skipif(sys.platform == "darwin", reason="Ölçü/piksel denetimi Windows görünümüne göre; Mac'te ekran görüntüsünden bakılır")
def test_dar_tabloda_dugme_ve_belge_no_sigar(pencere) -> None:
    agac = pencere.tree
    agac._sutunlari_sigdir()
    h = agac.header()
    assert h.sectionSize(C_ACT) >= _islem_asgarisi(agac.font())
    assert h.sectionSize(C_NAME) >= agac._ad_asgarisi()
    assert agac.horizontalScrollBar().maximum() == 0


def test_acilir_kutu_kendi_okunu_kullanir() -> None:
    assert style.ASAGI_OK.exists()
    assert style.ASAGI_OK.as_posix() in style.QSS
