"""Orta boy ekran (%125 ölçekli 1920×1080 ≈ 1518×814 / 1536×816): çıktı türleri kaydırmadan görünür ve önizlemede
belge sayfasına yeterli yükseklik kalır; 999 px'e kadar aynı paylaşım sürer. 1000 px ve üstünde (1920×1080 tam ekran)
önizleme yine geniş, "Dilekçeyi PDF'in başına ekle" satırı da görünür. Küçük ekranda (%150 ölçekli 1080p, 1366×768)
bilgi notları tek satıra iner, önizlemenin yerini almaz (24.12.2026)."""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

import sys  # noqa: E402

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
pytestmark = pytest.mark.skipif(sys.platform == "darwin", reason="Ölçü/piksel denetimi Windows görünümüne göre; Mac'te ekran görüntüsünden bakılır")
from PyQt6.QtCore import QRect, QSettings  # noqa: E402
from PyQt6.QtGui import QFont, QScreen  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

ORTA_BOYLAR = [(1518, 814), (1536, 816)]
EKRAN = [1920, 1040]        # testin gördüğü ekranın kullanılabilir boyu


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def acik_pencere(qapp, tmp_path_factory):
    """Örnek davayla açılmış tek pencere: testler yalnız boyunu ve notlarını değiştirir."""
    kok = tmp_path_factory.mktemp("orta_boy")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("EKLE_AYAR_KLASORU", str(kok / "ayar"))
        mp.setenv("EKLE_MCP_ONAY_KLASORU", str(kok / "onay"))
        mp.setattr(QScreen, "availableGeometry", lambda self: QRect(0, 0, *EKRAN))
        from src.ui.widgets import export_panel as ep
        mp.setattr(ep, "QSettings", lambda *_a: QSettings(str(kok / "a.ini"), QSettings.Format.IniFormat))
        from src.ui.controller import EkleController
        from src.ui.main_window import MainWindow
        from tests._session_yardim import dava_kur

        eski_stil, eski_yazi = qapp.style().objectName(), qapp.font()
        qapp.setStyle("windows11")          # gerçek Windows ölçüleri
        qapp.setFont(QFont("Segoe UI", 9))
        dilekce, klasor = dava_kur(kok / "dava")
        ctl = EkleController(use_llm=False, ocr=False)
        ctl.petition, ctl.client_folder, ctl.output_dir = dilekce, klasor, kok / "cikti"
        ctl.run_analysis(lambda *_a: False)
        win = MainWindow(controller=ctl, poll_ollama=False, show_summary=False)
        win.setMinimumSize(0, 0)
        win.show()
        win.refresh_all()
        yield win
        win.close()
        qapp.setFont(eski_yazi)
        qapp.setStyle(eski_stil)


@pytest.fixture()
def pencere(acik_pencere):
    """Her test aynı başlangıçtan geçer: 1920×1080 ekranda, notsuz, 1480×920."""
    EKRAN[:] = [1920, 1040]
    acik_pencere.bilgi_seridi.gizle()
    _boyutla(acik_pencere, 1480, 920)
    return acik_pencere


def _boyutla(win, en: int, boy: int) -> None:
    win.resize(en, boy)
    for _ in range(12):
        QApplication.processEvents()


def _gorunur_secenekler(win) -> bool:
    """Dört seçenek de çerçevesiyle birlikte görünür ve altında en az 6 px boşluk var."""
    alan = win.export_scroll.viewport()
    kutular = [r.parentWidget() for r in win.export_panel.radios.values()]
    return all(0 <= k.mapTo(alan, k.rect().topLeft()).y()
               and alan.height() - 1 - k.mapTo(alan, k.rect().bottomLeft()).y() >= 6
               for k in kutular)


def _icinde(win, w) -> bool:
    return w.isVisible() and w.mapTo(win, w.rect().bottomLeft()).y() < win.height()


@pytest.mark.parametrize("en, boy", ORTA_BOYLAR)
def test_orta_boyda_secenekler_ve_onizleme(pencere, en, boy) -> None:
    pencere.bilgi_seridi.gizle()
    _boyutla(pencere, en, boy)
    assert (pencere.width(), pencere.height()) == (en, boy)
    assert _gorunur_secenekler(pencere)
    assert _icinde(pencere, pencere.export_panel.btn)
    assert pencere.preview.scroll.viewport().height() >= 280
    assert pencere.export_scroll.horizontalScrollBar().maximum() == 0


def test_bilgi_seridi_acikken_tasma_yok(pencere) -> None:
    _boyutla(pencere, 1536, 816)
    pencere.bilgi_seridi.notlari_goster(["Birinci not.", "İkinci not."])
    _boyutla(pencere, 1536, 816)
    assert pencere.height() == 816
    assert _gorunur_secenekler(pencere)
    assert _icinde(pencere, pencere.export_panel.btn)


@pytest.mark.parametrize("boy", [860, 912, 960, 999])
def test_1000_altinda_paylasim_surer(pencere, boy) -> None:
    pencere.bilgi_seridi.gizle()
    _boyutla(pencere, 1536, boy)
    assert pencere.height() == boy
    assert _gorunur_secenekler(pencere)
    assert _icinde(pencere, pencere.export_panel.btn)
    assert pencere.preview.scroll.viewport().height() >= 200
    assert pencere.kpi_annex.height() > 60           # sayaç kartları yoğunlaşmaz


def test_durum_satiri_yalniz_doluyken_yer_tutar(pencere) -> None:
    _boyutla(pencere, 1536, 816)
    durum = pencere.export_panel.status
    assert not durum.isVisible()
    durum.setText("Tamamlandı: 3 sayfa")
    assert durum.isVisible()
    durum.setText("")
    assert not durum.isVisible()


@pytest.mark.parametrize("boy", [1000, 1032, 1040])
def test_tam_ekranda_onizleme_genis(pencere, boy) -> None:
    """1920×1080 tam ekranda belge sayfasına 136-176 px kalıyordu (788ebb5)."""
    pencere.bilgi_seridi.gizle()
    pv, alan = pencere.preview, pencere.export_scroll.viewport()
    _boyutla(pencere, 1920, boy)
    assert pv.layout().indexOf(pv.caption) == 1          # açıklama düğmelerin altında
    assert pv.scroll.viewport().height() >= 200
    assert _gorunur_secenekler(pencere)
    onay = pencere.export_panel.petition_check
    assert onay.mapTo(alan, onay.rect().bottomLeft()).y() < alan.height()
    assert _icinde(pencere, pencere.export_panel.btn)


def test_sonradan_acilan_not_dilekce_satirini_gizlemez(pencere) -> None:
    """Hızlı mod notu pencere açıldıktan sonra beliriyor; alan hesabı onunla birlikte yenilenir."""
    pencere.bilgi_seridi.gizle()
    panel, alan = pencere.export_panel, pencere.export_scroll.viewport()
    for gorunur in (False, True, False):
        panel.kalite_not.setVisible(gorunur)
        _boyutla(pencere, 1920, 1032)
        onay = panel.petition_check
        for _ in range(12):
            QApplication.processEvents()
        assert onay.mapTo(alan, onay.rect().bottomLeft()).y() < alan.height()


def test_yuksek_ekranda_butun_ayarlar_kaydirmadan(pencere) -> None:
    pencere.bilgi_seridi.gizle()
    _boyutla(pencere, 2560, 1400)
    assert pencere.export_scroll.verticalScrollBar().maximum() == 0
    assert pencere.preview.scroll.viewport().height() >= 400


KUCUK_BOYLAR = [(1280, 641), (1280, 693), (1366, 697)]
UZUN_NOTLAR = ["3 dosya okunamadı ve eklere alınmadı: " + ", ".join(f"belge_{i}.pdf (bozuk)" for i in range(9)),
               "Yazı tanıma bileşeni kurulu değil: 1 taranmış belgenin yazısı okunamadı.", "Üçüncü not.", "Dördüncü not."]


def _kucuk_ekran(win, en: int, boy: int) -> None:
    """Pencere, kullanılabilir boyu ``en``×``boy`` olan ekranı kaplar."""
    EKRAN[:] = [en, boy]
    _boyutla(win, en, boy)


def _notlar(win, notlar) -> None:
    """Notları programın yaptığı gibi gösterir ya da gizler; yerleşim oturana kadar bekler."""
    win.bilgi_seridi.notlari_goster(notlar)
    win._yogunluk_ayarla()
    for _ in range(12):
        QApplication.processEvents()


def _olcu(win):
    return win.height(), win.preview.scroll.viewport().height(), win.export_scroll.height(), win.bilgi_seridi.height()


@pytest.mark.parametrize("en, boy", KUCUK_BOYLAR)
def test_kucuk_ekranda_secenekler_ve_onizleme(pencere, en, boy) -> None:
    """Dört çıktı türü ve belge sayfasının başı kaydırmadan görünür (önce önizleme 85-96 px, sonuncu tür gizliydi)."""
    _kucuk_ekran(pencere, en, boy)
    _notlar(pencere, [])
    assert pencere.height() == boy
    assert _gorunur_secenekler(pencere)
    assert _icinde(pencere, pencere.export_panel.btn)
    assert pencere.preview.scroll.viewport().height() >= 100


@pytest.mark.parametrize("en, boy", KUCUK_BOYLAR)
def test_kucuk_ekranda_notlar_tek_satir(pencere, en, boy) -> None:
    s = pencere.bilgi_seridi
    _kucuk_ekran(pencere, en, boy)
    _notlar(pencere, UZUN_NOTLAR)
    tek = _olcu(pencere)
    assert pencere.height() == boy and s.height() <= 40
    assert s.baslik.text() == "4 bilgi notu" and s.ozet.text().startswith("3 dosya okunamadı") and s.ozet.text().endswith("…")
    assert s.ac_btn.isVisible() and s.kapat_btn.isVisible() and not s.govde.isVisible()
    assert _gorunur_secenekler(pencere) and pencere.preview.scroll.viewport().height() >= 75
    s.ac_btn.click()                                    # "Tümünü göster": bütün notlar okunur, pencere taşmaz
    for _ in range(12):
        QApplication.processEvents()
    assert s.govde.isVisible() and not s.ozet.isVisible() and s.ac_btn.text() == "Daralt"
    assert "Dördüncü not." in s.metin.text() and pencere.height() == boy
    s.ac_btn.click()
    for _ in range(12):
        QApplication.processEvents()
    assert _olcu(pencere) == tek


def test_tek_kisa_not_dugmesiz(pencere) -> None:
    s = pencere.bilgi_seridi
    _kucuk_ekran(pencere, 1366, 697)
    _notlar(pencere, ["Kısa bir not."])
    assert s.ozet.text() == "Kısa bir not." and not s.ac_btn.isVisible() and s.kapat_btn.isVisible()
    _notlar(pencere, ["Kısa bir not.", "İkinci not."])
    assert s.ac_btn.isVisible()


def test_buyuk_ekranda_notlar_acik(pencere) -> None:
    s = pencere.bilgi_seridi
    for en, boy in ((1536, 785), (1920, 1009)):
        _boyutla(pencere, en, boy)
        _notlar(pencere, UZUN_NOTLAR)
        assert s.govde.isVisible() and not s.ozet.isVisible() and not s.ac_btn.isVisible()


def test_tam_ekranda_notlar_onizlemeyi_daraltmaz(pencere) -> None:
    """1920×1080'de notlar açılınca önizleme 119 px'e iniyordu; yer önce kaydırılabilen ayarlardan düşülür."""
    _boyutla(pencere, 1920, 1009)
    _notlar(pencere, UZUN_NOTLAR)
    acik = pencere.preview.scroll.viewport().height()
    assert acik >= 200 and _gorunur_secenekler(pencere) and _icinde(pencere, pencere.export_panel.btn)
    pencere.bilgi_seridi.kapat_btn.click()
    for _ in range(12):
        QApplication.processEvents()
    assert pencere.preview.scroll.viewport().height() >= acik
    onay, alan = pencere.export_panel.petition_check, pencere.export_scroll.viewport()
    assert onay.mapTo(alan, onay.rect().bottomLeft()).y() < alan.height()


def test_boy_degisip_donunce_ayni_yerlesim(pencere) -> None:
    def olcu():
        return pencere.preview.scroll.viewport().height(), pencere.export_scroll.height()

    pencere.bilgi_seridi.gizle()
    _boyutla(pencere, 1536, 816)
    ilk = olcu()
    for en, boy in ((1920, 1040), (1280, 693), (2560, 1400), (1536, 816)):
        _boyutla(pencere, en, boy)
        assert pencere.height() == boy          # yüksek pencereden tek adımda küçülür
    assert olcu() == ilk
