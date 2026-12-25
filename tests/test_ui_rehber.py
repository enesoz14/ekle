"""İlk açılış rehberi (src/ui/widgets/rehber.py) — offscreen Qt; Ollama/Tesseract gerekmez.

İki bölüm: A (karşılama → dilekçe → klasör → Analiz Et) ilk açılışta, B (sonuç ekranı) ilk analizden ve
sorulardan sonra. Koşullu adımlarda "İleri" koşul sağlanmadan kapalıdır ama "Atla"/Esc hep açıktır; vurgulanan bölge alttaki bileşene açıktır; baloncuk 1280×720'de pencere içinde kalır ve
vurguyu örtmez; durum ayarlar.json'a (geçici klasör) yazılır.
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtCore import QEvent, QRectF, Qt  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication, QDialog  # noqa: E402

from src import ayarlar  # noqa: E402
from src.ui.main_window import MainWindow  # noqa: E402
from src.ui.widgets import rehber  # noqa: E402
from src.ui.widgets.left_panel import LeftPanel  # noqa: E402

KOK = Path(__file__).resolve().parent.parent
TEST_DATA = KOK / "test_data"


@pytest.fixture(scope="session")
def qapp():
    yield QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def ayar_klasoru(tmp_path, monkeypatch):
    """Rehber durumu gerçek kullanıcı ayarlarına yazılmasın."""
    monkeypatch.setenv(ayarlar.AYAR_KLASORU_DEGISKENI, str(tmp_path / "ayar"))
    return tmp_path / "ayar"


def _pencere(oturum=None) -> MainWindow:
    win = MainWindow(session=oturum, poll_ollama=False, show_summary=False)
    win.resize(1280, 720)
    win.show()
    win.refresh_all()
    QApplication.processEvents()
    return win


def _analizli_oturum(tmp_path: Path):
    from src.session import CaseSession

    oturum = CaseSession(use_llm=False, ocr=False)
    oturum.open_case(TEST_DATA / "dilekce_ornek.docx", TEST_DATA / "client_folder", tmp_path / "cikti")
    oturum.analyze()
    oturum.decide(apply_fix=True, add_table=False)
    oturum.index()
    oturum.match()
    return oturum


def test_ayar_varsayilanlari_ve_yalniz_degisen_yazilir(ayar_klasoru) -> None:
    assert ayarlar.oku()["rehber_bitti"] is False
    assert ayarlar.oku()["rehber_adim"] == 0
    ayarlar.yaz("rehber_adim", 3)
    import json

    ham = json.loads((ayar_klasoru / "ayarlar.json").read_text(encoding="utf-8"))
    assert ham == {"rehber_adim": 3}          # varsayılanlar dosyaya yazılmaz


def test_testte_ve_varsayilan_pencerede_rehber_kendiliginden_acilmaz(qapp) -> None:
    win = _pencere()
    try:
        assert win.rehber is None
    finally:
        win.close()


def test_zorunlu_adimlar_kosulsuz_gecilmez_kosulla_kendiliginden_ilerler(qapp, tmp_path) -> None:
    win = _pencere()
    try:
        k = rehber.RehberKatmani(win, kalici=False)
        k.baslat(0)
        assert k.sira == 0 and k.balon.ileri.isEnabled()          # karşılama
        k.ileri()
        assert k.sira == 1
        assert not k.balon.ileri.isEnabled() and k.balon.atla.isVisible()
        assert k.balon.sayac.text() == "1/3"                     # sayaç bölüm içi; karşılama sayılmaz
        k.ileri()                                                   # kilitli: ilerlemez
        assert k.sira == 1

        win.ctl.petition = TEST_DATA / "dilekce_ornek.docx"
        k._denetle()
        assert k.sira == 2
        win.ctl.client_folder = TEST_DATA / "client_folder"
        k._denetle()
        assert k.sira == 3
        assert not k.balon.ileri.isEnabled()                       # analiz yapılmadı
        k.geri()
        assert k.sira == 2
    finally:
        win.close()


def test_vurgu_alani_alttaki_bilesene_acik_ve_balon_icinde(qapp) -> None:
    win = _pencere()
    try:
        k = rehber.RehberKatmani(win, kalici=False)
        k.baslat(1)                                                 # dilekçe kartı
        QApplication.processEvents()
        kart = win.left.petition_card
        merkez = kart.mapTo(win, kart.rect().center())
        assert not k.mask().contains(merkez), "dilekçe kartı tıklanabilir/sürüklenebilir olmalı"
        karanlik = win.preview.mapTo(win, win.preview.rect().center())   # vurgu dışı: katman tutar
        assert k.mask().contains(karanlik)
        balon = QRectF(k.balon.geometry())
        assert QRectF(win.rect()).contains(balon)
        assert not balon.intersects(k._delik)
    finally:
        win.close()


def test_sonuc_adimlari_1280x720_balon_vurguyu_ortmez_ve_bitir(qapp, tmp_path, ayar_klasoru) -> None:
    win = _pencere(_analizli_oturum(tmp_path))
    try:
        k = rehber.RehberKatmani(win, bolum="b")                    # kalıcı: geçici ayar klasörüne yazar
        k.baslat(0)
        for sira in range(len(k.adimlar)):
            assert k.sira == sira
            QApplication.processEvents()
            assert k._delik is not None, k.adimlar[sira].baslik
            balon = QRectF(k.balon.geometry())
            assert QRectF(win.rect()).contains(balon), k.adimlar[sira].baslik
            assert not balon.intersects(k._delik), k.adimlar[sira].baslik
            assert k.balon.sayac.text() == f"{sira + 1}/{len(k.adimlar)}"
            assert k.balon.atla.isVisible()
            k.ileri()
        assert ayarlar.oku()["rehber_bitti"] is True
        assert ayarlar.oku()["rehber_adim"] == 0
        assert rehber.gerekiyorsa_baslat(win) is None              # bitti → bir daha açılmaz
    finally:
        win.close()


def test_balon_basina_en_cok_iki_cumle_ve_kilit_dili_yok(qapp) -> None:
    import re

    win = _pencere()
    try:
        metinler = [a.metin for a in rehber.adimlar_a(win) + rehber.adimlar_b(win)]
        metinler.append(rehber.karsilama_metni(6))
        for m in metinler:
            duz = re.sub(r"<[^>]+>", "", m)
            assert len(re.findall(r"[.!?](?:\s|$)", duz)) <= 2, duz
            assert "zorunlu" not in duz.lower() and "devam etmek için" not in duz
        assert "yaklaşık 6 GB" in rehber.karsilama_metni(6) and "beklemeden çalışabilirsiniz" in rehber.karsilama_metni(6)
    finally:
        win.close()


@pytest.mark.parametrize("yol", ["dugme", "esc"])
@pytest.mark.parametrize("sira", [0, 1, 3])
def test_atla_ve_esc_her_adimda_kalici_bitirir(qapp, yol, sira) -> None:
    win = _pencere()
    try:
        k = rehber.RehberKatmani(win)
        k.baslat(sira)
        QApplication.processEvents()
        if yol == "dugme":
            k.balon.atla.click()
        else:
            QTest.keyClick(k, Qt.Key.Key_Escape)
        QApplication.processEvents()
        assert ayarlar.oku()["rehber_bitti"] is True
        assert rehber.gerekiyorsa_baslat(win) is None
        win.rehber = None
        win.rehber_btn.click()                                     # "?" ile yeniden açılır
        assert win.rehber is not None and win.rehber.acik and win.rehber.bolum == "a"
    finally:
        win.close()


def test_kaldigi_yerden_surer_ama_saglanmamis_kosullu_adima_doner(qapp) -> None:
    win = _pencere()
    try:
        liste = rehber.adimlar_a(win)
        assert rehber.baslangic_adimi(liste, 3) == 1               # dilekçe seçili değil → 1. adım
        win.ctl.petition = TEST_DATA / "dilekce_ornek.docx"
        assert rehber.baslangic_adimi(liste, 3) == 2
        assert rehber.baslangic_adimi(liste, 99) == 2
        ayarlar.yaz("rehber_adim", 2)
        k = rehber.gerekiyorsa_baslat(win)
        assert k is not None and k.bolum == "a" and k.sira == 2
    finally:
        win.close()


def test_eski_ayarlar_bozulmaz(qapp, tmp_path) -> None:
    assert rehber.kayitli_durum({"rehber_adim": 2}) == ("a", 2)
    assert rehber.kayitli_durum({"rehber_adim": 6}) == ("b", 2)        # eski sonuç adımı → B bölümü
    assert rehber.kayitli_durum({"rehber_adim": "bozuk"}) == ("a", 0)
    ayarlar.yaz("rehber_adim", 6)
    win = _pencere()
    try:
        assert rehber.gerekiyorsa_baslat(win) is None              # analiz yokken sonuç bölümü açılmaz
    finally:
        win.close()
    win = _pencere(_analizli_oturum(tmp_path))
    try:
        k = rehber.gerekiyorsa_baslat(win)
        assert k is not None and k.bolum == "b" and k.sira == 2
        k.atla()
        ayarlar.yaz("rehber_adim", 1)
        assert rehber.gerekiyorsa_baslat(win) is None              # bitti=True → hiçbir rehber
    finally:
        win.close()


def test_b_yalniz_ilk_analizden_sonra_ve_sorular_kapaninca(qapp, tmp_path) -> None:
    win = _pencere(_analizli_oturum(tmp_path))                     # analiz sonucu hazır; rehber henüz A'da
    try:
        win.rehber = rehber.RehberKatmani(win, bolum="a")
        win.rehber.baslat(3)
        win._analiz_baslarken()                                    # "Analiz Et": A tamam
        assert ayarlar.oku()["rehber_bitti"] is False and ayarlar.oku()["rehber_bolum"] == "b"
        soru = QDialog(win)                                        # açık bir soru penceresi
        soru.setModal(True)
        soru.show()
        win._analiz_bitince_rehber()
        QTest.qWait(700)
        assert not _acik(win), "soru penceresi açıkken sonuç bölümü başlamaz"
        soru.close()
        QTest.qWait(800)
        assert _acik(win) and win.rehber.bolum == "b" and win.rehber.sira == 0
        win.rehber.atla()
        QApplication.processEvents()
        win.rehber = None
        win._analiz_baslarken()
        win._analiz_bitince_rehber()                               # ikinci analiz: bir daha açılmaz
        QTest.qWait(100)
        assert win.rehber is None
    finally:
        win.close()


def test_a_atlanirsa_b_kendiliginden_acilmaz(qapp, tmp_path) -> None:
    win = _pencere(_analizli_oturum(tmp_path))
    try:
        k = rehber.RehberKatmani(win, bolum="a")
        k.baslat(0)
        k.atla()
        QApplication.processEvents()
        win._analiz_baslarken()
        win._analiz_bitince_rehber()
        QTest.qWait(100)
        assert win.rehber is None
        win.rehber_btn.click()                                     # "?": analiz varsa B
        assert win.rehber.bolum == "b"
    finally:
        win.close()


def _acik(win) -> bool:
    try:
        return win.rehber is not None and win.rehber.acik
    except RuntimeError:
        return False


def test_rehber_dugmesi_bastan_baslatir(qapp) -> None:
    win = _pencere()
    try:
        win.rehber_btn.click()
        assert win.rehber is not None and win.rehber.acik and win.rehber.sira == 0
        assert win.rehberi_baslat(yeniden=True) is win.rehber      # açıkken ikinci katman açılmaz
    finally:
        win.close()


@pytest.mark.parametrize("tur", [QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.WindowStateChange,
                                 QEvent.Type.LayoutRequest, QEvent.Type.Wheel])
def test_yok_edilirken_gelen_olay_sureci_dusurmez(qapp, monkeypatch, tur) -> None:
    """Pencere yok edilirken Python alanları Qt nesnesinden önce silinebilir. Süzgeçte o anda oluşan hata PyQt'de bütün
    süreci kapatır (24.12.2026: test süreci 0xC0000409 ile düşüyordu)."""
    win = _pencere()
    try:
        katman = rehber.RehberKatmani(win, kalici=False)
        for nesne, alanlar in ((katman, ("win",)), (win, ("_cikti_sayaci", "export_panel")),
                               (win.findChild(LeftPanel), ("onceki_son_spin",))):
            with monkeypatch.context() as m:
                for alan in alanlar:
                    m.delattr(nesne, alan)
                assert nesne.eventFilter(win, QEvent(tur)) is False
    finally:
        win.close()
