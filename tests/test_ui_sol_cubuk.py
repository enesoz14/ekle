"""Sol çubuk sabittir: desteklenen her pencere boyutunda ve yapay zekâ kartının her durumunda kaydırma
aralığı 0'dır, alt satır pencerenin içindedir ve fare tekerleği hiçbir şeyi oynatmaz (offscreen Qt)."""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PyQt6.QtGui import QWheelEvent  # noqa: E402
from PyQt6.QtWidgets import QApplication, QPushButton  # noqa: E402

from src import plat
from src import ayarlar  # noqa: E402
from src.ai_local import model_indirici as mi  # noqa: E402
from src.ui.main_window import MainWindow  # noqa: E402

#: 1180×720 = main_window'un desteklediği en küçük pencere.
BOYUTLAR = [(1180, 720), (1280, 720), (1366, 700), (1366, 768), (1440, 860), (1920, 1080)]
DURUMLAR = ["normal", "iniyor", "hata", "eksik"]
UZUN_HATA = ("qwen2.5:14b indirilemedi: internet bağlantısı kurulamadı ya da kesildi. Bağlantınızı denetleyip "
             "yeniden deneyin; indirme kaldığı yerden sürer. Diskte yeterli yer olduğundan da emin olun.")


@pytest.fixture(scope="session")
def qapp():
    yield QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def ayar_klasoru(tmp_path, monkeypatch):
    monkeypatch.setenv(ayarlar.AYAR_KLASORU_DEGISKENI, str(tmp_path / "ayar"))


def _islet() -> None:
    for _ in range(4):
        QApplication.processEvents()


def _uygula(sol, durum: str) -> None:
    if durum == "iniyor":
        sol.set_indirme(mi.IndirmeDurumu("qwen2.5:14b", 1, 2, 40.0, 40.0, 1, 2, 5400.0, "qwen2.5:14b (1/2)"))
    elif durum == "hata":
        sol.set_indirme_hatasi(UZUN_HATA)
    elif durum == "eksik":
        sol.set_eksik(11)


def _tekerlek(hedef, delta: int) -> None:
    orta = QPointF(hedef.rect().center())
    QApplication.sendEvent(hedef, QWheelEvent(
        orta, hedef.mapToGlobal(orta), QPoint(0, 0), QPoint(0, delta), Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))


@pytest.mark.parametrize("en, boy", BOYUTLAR)
@pytest.mark.parametrize("durum", DURUMLAR)
def test_sol_cubuk_sabit(qapp, tmp_path, en, boy, durum) -> None:
    klasor = tmp_path / "Örnek Müvekkil Anonim Şirketi ile Kiracı arasındaki uyuşmazlık belgeleri"
    klasor.mkdir()
    dilekce = tmp_path / "Kira alacağı ve tahliye istemli dava dilekçesi (düzeltilmiş son hali).docx"
    dilekce.write_bytes(b"")
    win = MainWindow(poll_ollama=False, show_summary=False)
    try:
        win.resize(en, boy)
        win.show()
        sol = win.left
        sol.petition_card.set_path(dilekce)
        sol.folder_card.set_path(klasor)
        _uygula(sol, durum)
        _islet()
        cubuk = sol.kaydirma.verticalScrollBar()
        assert cubuk.maximum() == 0, f"kaydırma aralığı {cubuk.maximum()} px"

        alt = sol.imza.mapTo(win, sol.imza.rect().bottomLeft()).y()
        assert sol.imza.isVisible() and alt < win.height()
        assert sol.geri_bildirim_btn.isVisible()
        kart = sol.ai_kart
        assert kart.mapTo(sol, kart.rect().topRight()).x() < sol.width() - 4, "kart sağdan kırpılıyor"
        for dugme in sol.findChildren(QPushButton):
            if dugme.isVisible() and dugme.text():
                # Mac yazısının satır yüksekliği daha düşüktür: aynı düğme 26 px olur.
                assert dugme.height() >= (26 if plat.mac_mu() else 28), dugme.text()

        konum = (sol.petition_card.mapTo(win, QPoint()), sol.imza.mapTo(win, QPoint()))
        for hedef in (sol.kaydirma.viewport(), sol.ai_kart, sol.onceki_son_spin, sol.imza):
            for delta in (-120, 120, -120):
                _tekerlek(hedef, delta)
        _islet()
        assert cubuk.value() == 0
        assert (sol.petition_card.mapTo(win, QPoint()), sol.imza.mapTo(win, QPoint())) == konum
        assert sol.onceki_son_spin.value() == 0
    finally:
        win.close()
