"""Tek örnek koruması (src/tek_ornek.py): ikinci EKLE başlatılınca çalışan pencere öne gelir, yeni pencere açılmaz.

Gerçek yerel kanal (Windows named pipe) kullanılır; her test benzersiz kanal adı alır. İstemci ayrı iş parçacığında
koşar, ana iş parçacığı sunucunun olaylarını işler (gerçek kullanımda iki ayrı süreç vardır).
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import threading  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtNetwork import QLocalServer  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from src import tek_ornek  # noqa: E402
from src.plat import sistem  # noqa: E402

KOK = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def qapp():
    yield QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _izin_sessiz(monkeypatch):
    monkeypatch.setattr(sistem, "one_getirme_izni_ver", lambda: None)   # gerçek Windows çağrısı yapılmasın


@pytest.fixture
def ad() -> str:
    return f"EKLE-test-{uuid.uuid4().hex}"


def _istemci(ad: str, bekleme_ms: int = 1500):
    """mevcut_ornege_bildir'i ayrı iş parçacığında çalıştırır; ana iş parçacığı olayları işler."""
    sonuc: dict = {}
    t = threading.Thread(target=lambda: sonuc.setdefault("v", tek_ornek.mevcut_ornege_bildir(ad, bekleme_ms, bekleme_ms)))
    t.start()
    bitis = time.time() + 8
    while t.is_alive() and time.time() < bitis:
        QApplication.processEvents()
        time.sleep(0.01)
    t.join(1)
    return sonuc.get("v")


def test_calisan_ornek_yoksa_false(qapp, ad) -> None:
    assert _istemci(ad, 300) is False


def test_calisan_ornek_varsa_one_getirilir_ve_true(qapp, ad) -> None:
    cagrilar: list[int] = []
    sunucu = tek_ornek.TekOrnekSunucusu(lambda: cagrilar.append(1), ad)
    try:
        assert sunucu.baslat() is True
        assert _istemci(ad) is True
        assert cagrilar == [1]
        assert _istemci(ad) is True            # ikinci kez de çalışır
        assert cagrilar == [1, 1]
    finally:
        sunucu.durdur()


def test_one_getirme_hatasi_yine_de_yanitlanir(qapp, ad) -> None:
    def patla() -> None:
        raise RuntimeError("pencere yok")

    sunucu = tek_ornek.TekOrnekSunucusu(patla, ad)
    try:
        assert sunucu.baslat() is True
        assert _istemci(ad) is True            # uygulama düşmez, istemci yanıt alır
    finally:
        sunucu.durdur()


def test_yanit_vermeyen_ornek_icin_false(qapp, ad) -> None:
    """Bağlanılabilir ama yanıt vermeyen (takılmış) örnek: yeni süreç açılabilsin diye False döner."""
    sessiz = QLocalServer()
    QLocalServer.removeServer(ad)
    assert sessiz.listen(ad)
    try:
        assert _istemci(ad, 300) is False
    finally:
        sessiz.close()


def test_meşgul_ornek_gec_yanitlasa_da_ikinci_surec_beklenir(qapp, ad) -> None:
    """Açılışta ana pencere kurulurken olay döngüsü meşguldür: yanıt kısa bağlantı süresinden SONRA gelse de True.
    (24.11 paketli deneme: ikinci süreç 1,5 sn'de pes edip iki EKLE açtı.)"""
    def mesgul() -> None:
        time.sleep(0.8)                        # ana iş parçacığı meşgul; yanıt gecikir

    sunucu = tek_ornek.TekOrnekSunucusu(mesgul, ad)
    sonuc: dict = {}
    try:
        assert sunucu.baslat() is True
        t = threading.Thread(target=lambda: sonuc.setdefault("v", tek_ornek.mevcut_ornege_bildir(ad, 300, 5000)))
        t.start()
        bitis = time.time() + 8
        while t.is_alive() and time.time() < bitis:
            QApplication.processEvents()
            time.sleep(0.01)
        t.join(1)
        assert sonuc.get("v") is True
    finally:
        sunucu.durdur()


def test_varsayilan_yanit_bekleme_meşgul_acilisi_kapsar() -> None:
    assert tek_ornek.YANIT_BEKLEME_MS >= 10000


def test_kanal_adi_kullaniciya_ozel_ve_guvenli(monkeypatch) -> None:
    monkeypatch.setenv("USERNAME", "Ayşe Yılmaz-01")
    adi = tek_ornek.kanal_adi()
    assert adi.startswith("EKLE-tek-ornek-")
    assert all(c.isalnum() or c in "-_" for c in adi)
    monkeypatch.setenv("USERNAME", "baska")
    assert tek_ornek.kanal_adi() != adi


def test_ortam_degiskeni_korumayi_kapatir(monkeypatch) -> None:
    monkeypatch.delenv(tek_ornek.KAPALI_DEGISKENI, raising=False)
    assert tek_ornek.etkin() is True
    monkeypatch.setenv(tek_ornek.KAPALI_DEGISKENI, "0")
    assert tek_ornek.etkin() is False


def test_ikinci_dinleme_ayni_adda_basarisiz_olabilir_ama_patlamaz(qapp, ad) -> None:
    """Kanal alınamazsa baslat() False döner (koruma sessizce devre dışı), istisna fırlatmaz."""
    birinci = tek_ornek.TekOrnekSunucusu(lambda: None, ad)
    ikinci = tek_ornek.TekOrnekSunucusu(lambda: None, ad)
    try:
        assert birinci.baslat() is True
        sonuc = ikinci.baslat()
        assert sonuc in (True, False)
    finally:
        birinci.durdur()
        ikinci.durdur()


def test_main_tek_ornek_korumasini_kullanir() -> None:
    """main.py arayüz yolunda: kilit ağır içe aktarmadan (MainWindow) ÖNCE alınır; haber verme QApplication'dan
    SONRA, ana pencere kurulmadan ÖNCE yapılır (24.11: kilit yokken hızlı çift tıklamada iki süreç yarışıyordu)."""
    kaynak = (KOK / "src" / "main.py").read_text(encoding="utf-8-sig")
    assert "tek_ornek.birincil_mi()" in kaynak and "tek_ornek.birincil_ornege_bildir()" in kaynak
    assert (kaynak.index("tek_ornek.birincil_mi()")
            < kaynak.index("from src.ui.main_window import MainWindow")
            < kaynak.index("win = MainWindow()"))
    assert (kaynak.index("QApplication(argv")
            < kaynak.index("tek_ornek.birincil_ornege_bildir()")
            < kaynak.index("from src.ui.main_window import MainWindow"))


def test_kilit_ilk_alan_birincil_ikinci_degil(qapp, ad) -> None:
    from PyQt6.QtCore import QLockFile

    assert tek_ornek.birincil_mi(ad) is True
    try:
        assert tek_ornek.birincil_mi(ad) is True                      # aynı süreç: zaten tutuyor
        baska = QLockFile(tek_ornek._kilit_yolu(ad))
        baska.setStaleLockTime(0)
        assert baska.tryLock(0) is False                              # başka "süreç" alamaz
    finally:
        tek_ornek.kilidi_birak(ad)
    baska = QLockFile(tek_ornek._kilit_yolu(ad))
    assert baska.tryLock(0) is True                                   # bırakılınca alınır
    baska.unlock()


def test_birincil_olmusse_haber_verme_false_doner_ve_kilidi_alir(qapp, ad) -> None:
    try:
        assert tek_ornek.birincil_ornege_bildir(ad, toplam_ms=3000, yanit_bekleme_ms=300) is False
        assert ad in tek_ornek._kilitler                              # kilit artık bu sürecin: birincil olur
    finally:
        tek_ornek.kilidi_birak(ad)


def test_birincil_acilista_gec_dinlemeye_baslasa_da_bekler(qapp, ad) -> None:
    """Birincil kilidi tutuyor ama kanalı 0,7 sn SONRA dinlemeye başlıyor (ağır içe aktarma sürüyor): ikinci süreç
    bekler ve haber verir (24.11 çift tıklama yarışı)."""
    from PyQt6.QtCore import QLockFile, QTimer

    kilit = QLockFile(tek_ornek._kilit_yolu(ad))
    kilit.setStaleLockTime(0)
    assert kilit.tryLock(0)
    cagrilar: list[int] = []
    sunucu = tek_ornek.TekOrnekSunucusu(lambda: cagrilar.append(1), ad)
    sonuc: dict = {}
    try:
        QTimer.singleShot(700, sunucu.baslat)
        t = threading.Thread(target=lambda: sonuc.setdefault("v", tek_ornek.birincil_ornege_bildir(ad, 8000, 3000)))
        t.start()
        bitis = time.time() + 12
        while t.is_alive() and time.time() < bitis:
            QApplication.processEvents()
            time.sleep(0.01)
        t.join(1)
        assert sonuc.get("v") is True
        assert cagrilar == [1]
    finally:
        sunucu.durdur()
        kilit.unlock()
