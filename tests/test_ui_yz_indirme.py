"""İlk açılışta yapay zekâ bileşenlerinin indirilmesi (açılış akışı, sol kart, "hazır" bildirimi) ve LibreOffice önerisi.

Offscreen Qt; Ollama, ağ, alt süreç ve winget taklit edilir.
"""
from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

import threading  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtCore import QThread, Qt  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from src import ayarlar  # noqa: E402
from src.ai_local import model_indirici as mi  # noqa: E402
from src.plat import libreoffice  # noqa: E402
from src.ui import workers  # noqa: E402
from src.ui.main_window import MainWindow  # noqa: E402
from src.ui.widgets import left_panel as lp  # noqa: E402
from src.ui.widgets import rehber  # noqa: E402

KOK = Path(__file__).resolve().parent.parent
TEST_DATA = KOK / "test_data"


@pytest.fixture(scope="session")
def qapp():
    yield QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def ayar_klasoru(tmp_path, monkeypatch):
    monkeypatch.setenv(ayarlar.AYAR_KLASORU_DEGISKENI, str(tmp_path / "ayar"))
    return tmp_path / "ayar"


@pytest.fixture(autouse=True)
def mac_sorusu_yok(monkeypatch):
    """Mac'te gerçek (kipli) Ollama sorusu testi kilitler."""
    monkeypatch.setattr(MainWindow, "_mac_ollama_soru", lambda self: False)


def _pencere() -> MainWindow:
    win = MainWindow(poll_ollama=False, show_summary=False)
    win.resize(1280, 720)
    win.show()
    win.refresh_all()
    QApplication.processEvents()
    return win


def _bekle(kosul, sn: float = 8.0) -> bool:
    """Olay döngüsünü işleterek koşulun sağlanmasını bekler."""
    import time

    bitis = time.monotonic() + sn
    while time.monotonic() < bitis:
        QApplication.processEvents()
        if kosul():
            return True
        QThread.msleep(10)
    QApplication.processEvents()
    return bool(kosul())


def _durum(**kw) -> mi.IndirmeDurumu:
    varsayilan = dict(model="qwen2.5:7b", sira=1, model_sayisi=2, model_yuzde=42.0, genel_yuzde=33.0,
                      indirilen_bayt=1, toplam_bayt=2, kalan_sn=360.0,
                      metin="qwen2.5:7b (1/2) · %42 · yaklaşık 6 dk kaldı")
    varsayilan.update(kw)
    return mi.IndirmeDurumu(**varsayilan)


# --------------------------------------------------------------------------- sol panel kartı
def test_kart_indirme_gorunumu_ve_yoklayici_ezmez(qapp):
    p = lp.LeftPanel()
    p.set_ollama(lp.OLLAMA_OK, [])
    assert p.ollama_label.text() == "Yapay zekâ hazır" and not p.indirme_cubugu.isVisibleTo(p)

    p.set_indirme(_durum())
    assert p.ollama_label.text() == "Yapay zekâ iniyor · %33"
    assert p.ai_sub.text() == "Beklemeden çalışabilirsiniz\nyaklaşık 6 dk kaldı"
    assert "qwen2.5:7b (1/2)" in p.ai_kart.toolTip()
    assert p.indirme_cubugu.isVisibleTo(p) and p.indirme_cubugu.value() == 330
    assert p.indirme_cubugu.isTextVisible() is False
    assert lp.style.AMBER in p.dot.styleSheet()
    assert p.indirme_suruyor

    p.set_ollama(lp.OLLAMA_DOWN, [])              # 10 sn'lik yoklayıcı: kartı EZMEMELİ
    assert p.ollama_label.text() == "Yapay zekâ iniyor · %33"
    assert p._ai_durumu == lp.OLLAMA_DOWN         # ama durum saklanır (geri bildirim vb.)

    p.set_indirme(None)                           # bitince son durum uygulanır
    assert p.ollama_label.text() == "Yapay zekâ kapalı"
    assert not p.indirme_cubugu.isVisibleTo(p) and not p.indirme_suruyor


def test_kart_basarisizlik_ve_yeniden_dene(qapp):
    p = lp.LeftPanel()
    sayac = []
    p.indirmeYenidenDene.connect(lambda: sayac.append(1))
    p.set_indirme(_durum())
    p.set_indirme_hatasi("bge-m3 indirilemedi: internet bağlantısı kurulamadı ya da kesildi.")
    assert p.ollama_label.text() == "Yapay zekâ bileşenleri indirilemedi"
    assert "internet" in p.ai_sub.text()
    assert p.indirme_yeniden_btn.isVisibleTo(p) and not p.indirme_cubugu.isVisibleTo(p)
    p.set_ollama(lp.OLLAMA_OK, [])                # yoklayıcı hata kartını ezmez
    assert p.ollama_label.text() == "Yapay zekâ bileşenleri indirilemedi"
    p.indirme_yeniden_btn.click()
    assert sayac == [1]
    p.set_indirme_hatasi(None)                    # yeniden deneme başlarken temizlenir
    assert p.ollama_label.text() == "Yapay zekâ hazır" and not p.indirme_yeniden_btn.isVisibleTo(p)


def test_kart_eksik_ve_indir_dugmesi(qapp):
    p = lp.LeftPanel()
    sayac = []
    p.indirmeYenidenDene.connect(lambda: sayac.append(1))
    p.set_eksik(6)
    assert p.ollama_label.text() == "Yapay zekâ bileşenleri eksik (yaklaşık 6 GB)"
    assert p.indirme_yeniden_btn.isVisibleTo(p) and p.indirme_yeniden_btn.text() == "İndir" and p.yz_hazir_degil
    p.set_ollama(lp.OLLAMA_PARTIAL, ["bge-m3"])   # yoklayıcı ezmez
    assert "eksik (yaklaşık" in p.ollama_label.text()
    p.indirme_yeniden_btn.click()
    assert sayac == [1]
    p.set_ollama(lp.OLLAMA_OK, [])                # başka yoldan tamamlandı
    assert p.ollama_label.text() == "Yapay zekâ hazır" and not p.indirme_yeniden_btn.isVisibleTo(p)


# --------------------------------------------------------------------------- açılış akışı
class Sahne:
    """model_indirici'yi taklit eder: sunucu/eksik/indir."""

    def __init__(self, monkeypatch, hazir=True, eksik=("qwen2.5:7b", "bge-m3"), indir_sonucu="ok"):
        self.hazir, self.eksik = hazir, list(eksik)
        self.indir_sonucu = indir_sonucu          # "ok" | "hata" | "bekle"
        self.indirmeler: list[list[str]] = []
        self.serbest = threading.Event()
        self.baslayan = threading.Event()
        self.iptal_edildi = threading.Event()
        monkeypatch.setattr(mi, "sunucuyu_hazirla", lambda *a, **k: self.hazir)
        monkeypatch.setattr(mi, "eksik_modeller", lambda modeller=None: list(self.eksik))
        monkeypatch.setattr(mi, "gerekli_modeller", lambda: ["qwen2.5:7b", "bge-m3"])
        monkeypatch.setattr(mi, "indir", self._indir)

    def _indir(self, modeller, cb, iptal=None, deneme=3):
        self.indirmeler.append(list(modeller))
        self.baslayan.set()
        cb(_durum(model=modeller[0], model_sayisi=len(modeller)))
        if self.indir_sonucu == "hata":
            raise mi.IndirmeHatasi("bge-m3 indirilemedi: internet bağlantısı kurulamadı ya da kesildi.")
        if self.indir_sonucu == "bekle":
            while not self.serbest.wait(0.02):
                if iptal is not None and iptal.is_set():
                    self.iptal_edildi.set()
                    raise mi.IndirmeIptal("iptal")
        cb(_durum(model=modeller[-1], model_yuzde=100.0, genel_yuzde=100.0))


def _rehber_acik(win) -> bool:
    return win.rehber is not None and _guvenli_acik(win.rehber)


def _guvenli_acik(r) -> bool:
    try:
        return r.acik
    except RuntimeError:
        return False


def _karartma_yok(win) -> bool:
    return QApplication.activeModalWidget() is None and not any(
        k.isVisible() for k in win.findChildren(rehber.RehberKatmani))


def test_ollama_yoksa_rehber_hemen_indirme_yok(qapp, monkeypatch):
    sahne = Sahne(monkeypatch, hazir=False)
    win = _pencere()
    try:
        win.acilis_akisi()
        assert _rehber_acik(win)                               # denetim beklenmez
        assert _bekle(lambda: not win._acilis_isci.isRunning())
        QApplication.processEvents()
        assert sahne.indirmeler == [] and not win.left.indirme_yeniden_btn.isVisibleTo(win.left)
    finally:
        win.close()


def test_eksik_yoksa_yalniz_rehber(qapp, monkeypatch):
    sahne = Sahne(monkeypatch, eksik=())
    win = _pencere()
    try:
        win.acilis_akisi()
        assert _rehber_acik(win)
        assert _bekle(lambda: not win._acilis_isci.isRunning())
        QApplication.processEvents()
        assert sahne.indirmeler == [] and "GB" not in win.rehber.balon.metin.text()
    finally:
        win.close()


@pytest.mark.parametrize("yol", ["basla", "atla"])
def test_eksik_ve_onay_yok_karsilama_boyutu_soyler_sonra_indirir(qapp, monkeypatch, yol):
    sahne = Sahne(monkeypatch, indir_sonucu="bekle")
    win = _pencere()
    try:
        win.acilis_akisi()
        assert _rehber_acik(win)
        k = win.rehber
        assert _bekle(lambda: "yaklaşık 6 GB" in k.balon.metin.text())
        assert k.sira == 0 and "arka planda" in k.balon.metin.text()
        assert sahne.indirmeler == [] and ayarlar.oku()["yz_indirme_onaylandi"] is False
        (k.balon.ileri if yol == "basla" else k.balon.atla).click()
        assert ayarlar.oku()["yz_indirme_onaylandi"] is True
        assert sahne.baslayan.wait(5)
        assert _bekle(lambda: win.left.indirme_suruyor)
        assert win.left.ollama_label.text().startswith("Yapay zekâ iniyor")
        assert sahne.indirmeler == [["qwen2.5:7b", "bge-m3"]]
        if yol == "basla":
            assert k.acik and k.sira == 1                      # indirme sürerken rehber açık
        sahne.serbest.set()
        assert _bekle(lambda: not win.left.indirme_suruyor and not win._yz_isci.isRunning())
        assert _bekle(win.yz_bildirim.isVisible)
        assert win.yz_bildirim.baslik.text() == "Yapay zekâ hazır" and not win.yz_bildirim.eylem_btn.isVisible()
        assert win.yz_bildirim.sure.isActive()                 # kendiliğinden kapanır
        assert QApplication.activeModalWidget() is None
        if yol == "atla":
            assert _karartma_yok(win)                          # indirme bitince hiçbir katman açılmaz
        win.yz_bildirim.kapat_btn.click()
        assert not win.yz_bildirim.isVisible()
    finally:
        win.close()


def test_rehber_bitmis_onay_yok_karartma_yok_indir_dugmesi(qapp, monkeypatch):
    ayarlar.yaz("rehber_bitti", True)
    sahne = Sahne(monkeypatch)
    win = _pencere()
    try:
        win.acilis_akisi()
        assert _bekle(lambda: win.left.indirme_yeniden_btn.isVisibleTo(win.left))
        assert win.left.indirme_yeniden_btn.text() == "İndir" and _karartma_yok(win)
        assert sahne.indirmeler == []
        win.left.indirme_yeniden_btn.click()
        assert ayarlar.oku()["yz_indirme_onaylandi"] is True
        assert _bekle(lambda: sahne.indirmeler == [["qwen2.5:7b", "bge-m3"]])
        assert _bekle(win.yz_bildirim.isVisible) and _karartma_yok(win)
    finally:
        win.close()


def test_onay_verilmisse_sessizce_indirir(qapp, monkeypatch):
    ayarlar.yaz("yz_indirme_onaylandi", True)
    sahne = Sahne(monkeypatch)
    win = _pencere()
    try:
        win.acilis_akisi()
        assert _bekle(lambda: sahne.indirmeler == [["qwen2.5:7b", "bge-m3"]])
        assert "GB" not in win.rehber.balon.metin.text()
    finally:
        win.close()


def test_basarisizlikta_kart_yeniden_dene_rehber_etkilenmez(qapp, monkeypatch):
    ayarlar.yaz("yz_indirme_onaylandi", True)
    sahne = Sahne(monkeypatch, indir_sonucu="hata")
    win = _pencere()
    try:
        win.acilis_akisi()
        ilk = win.rehber
        assert _bekle(lambda: win.left.indirme_yeniden_btn.isVisibleTo(win.left))
        assert win.left.ollama_label.text() == "Yapay zekâ bileşenleri indirilemedi"
        assert win.left.indirme_yeniden_btn.text() == "Yeniden dene"
        assert not win.yz_bildirim.isVisible() and win.rehber is ilk and ilk.acik
        sahne.indir_sonucu = "ok"
        win.left.indirme_yeniden_btn.click()                   # yeniden dene
        assert _bekle(lambda: len(sahne.indirmeler) == 2)
        assert _bekle(lambda: not win.left.indirme_yeniden_btn.isVisibleTo(win.left)
                      and not win.left.indirme_suruyor and not win._yz_isci.isRunning())
    finally:
        win.close()


def test_hazir_bildirimi_mesgulken_ertelenir(qapp):
    win = _pencere()
    try:
        win._busy = True                                       # analiz / dışa aktarma sürüyor
        win._yz_indirme_bitti(True, "")
        QTest.qWait(150)
        assert not win.yz_bildirim.isVisible()
        win._busy = False
        assert _bekle(win.yz_bildirim.isVisible)
    finally:
        win.close()


@pytest.mark.parametrize("elle, cevap, beklenen", [(False, False, 1), (True, False, 0), (True, True, 1)])
def test_yeniden_analiz_dugmesi_elle_duzeltme_varsa_sorar(qapp, monkeypatch, elle, cevap, beklenen):
    win = _pencere()
    try:
        analizler, sorular = [], []
        win.ctl.matching = None
        monkeypatch.setattr(type(win.ctl), "ready", property(lambda self: True))
        monkeypatch.setattr(type(win.ctl), "can_analyze", lambda self: True)
        monkeypatch.setattr(type(win.ctl), "can_undo", property(lambda self: elle))
        monkeypatch.setattr(win, "start_analysis", lambda: analizler.append(1))
        monkeypatch.setattr(win, "_yeniden_analiz_onayi", lambda: sorular.append(1) or cevap)
        win._analiz_yzsiz = True
        win._yz_indirme_bitti(True, "")
        b = win.yz_bildirim
        assert b.isVisible() and b.eylem_btn.text() == "Yeniden analiz et"
        assert b.eylem_btn.isVisible() and not b.sure.isActive()     # kendiliğinden kapanmaz
        assert b.eylem_btn.focusPolicy() == Qt.FocusPolicy.NoFocus and QApplication.activeModalWidget() is None
        b.eylem_btn.click()
        assert len(analizler) == beklenen and len(sorular) == int(elle)
    finally:
        win.close()


def test_kapanista_indirme_iptal_edilir(qapp, monkeypatch):
    ayarlar.yaz("yz_indirme_onaylandi", True)
    sahne = Sahne(monkeypatch, indir_sonucu="bekle")
    win = _pencere()
    win.acilis_akisi()
    assert sahne.baslayan.wait(8) or _bekle(lambda: sahne.baslayan.is_set())
    assert win._yz_isci is not None and win._yz_isci.isRunning()
    win.close()
    assert sahne.iptal_edildi.is_set()
    assert not win._yz_isci.isRunning()


def test_acilis_denetim_worker_hatada_hazir_degil_der(qapp, monkeypatch):
    def patla(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(mi, "sunucuyu_hazirla", patla)
    w = workers.AcilisDenetimWorker()
    sonuc = []
    w.sonuc.connect(lambda h, e: sonuc.append((h, e)))
    w.start()
    assert _bekle(lambda: bool(sonuc))
    assert sonuc == [(False, [])]
    w.wait(2000)


def test_indirme_worker_sinyalleri(qapp, monkeypatch):
    def indir(modeller, cb, iptal=None, deneme=3):
        for i in range(3):
            cb(_durum(genel_yuzde=i * 40.0))
        cb(_durum(genel_yuzde=100.0))

    monkeypatch.setattr(mi, "indir", indir)
    w = workers.ModelIndirmeWorker(["bge-m3"], aralik=0.0)
    ilerlemeler, bitenler = [], []
    w.ilerleme.connect(ilerlemeler.append)
    w.bitti.connect(lambda ok, m: bitenler.append((ok, m)))
    w.start()
    assert _bekle(lambda: bool(bitenler))
    w.wait(2000)
    assert bitenler == [(True, "")] and len(ilerlemeler) == 4

    def iptalli(modeller, cb, iptal=None, deneme=3):
        raise mi.IndirmeIptal("x")

    monkeypatch.setattr(mi, "indir", iptalli)
    w2 = workers.ModelIndirmeWorker(["bge-m3"])
    b2 = []
    w2.bitti.connect(lambda ok, m: b2.append((ok, m)))
    w2.start()
    assert _bekle(lambda: bool(b2))
    w2.wait(2000)
    assert b2 == [(False, "")]


# --------------------------------------------------------------------------- LibreOffice önerisi
def _lo_ortam(monkeypatch, gerekli=True, winget=True, kur_sonucu=True):
    kayit = {"soru": 0, "kur": 0, "adres_sor": [], "url": [], "bilgi": []}
    monkeypatch.setattr(libreoffice, "gerekli_mi", lambda yol: gerekli)
    monkeypatch.setattr(libreoffice, "winget_var", lambda: winget)

    def kur(zaman_asimi=1800):
        kayit["kur"] += 1
        return kur_sonucu

    monkeypatch.setattr(libreoffice, "kur", kur)
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: kayit["bilgi"].append(a[2])))

    class Sahte:
        def close(self):
            pass

    monkeypatch.setattr(MainWindow, "_libreoffice_ilerleme_penceresi", lambda self: Sahte())
    from PyQt6.QtGui import QDesktopServices

    monkeypatch.setattr(QDesktopServices, "openUrl", staticmethod(lambda url: kayit["url"].append(url.toString()) or True))
    return kayit


def test_libreoffice_oturumda_en_fazla_bir_kez_sorulur(qapp, monkeypatch):
    kayit = _lo_ortam(monkeypatch)
    win = _pencere()
    try:
        win.ctl.petition = TEST_DATA / "dilekce_ornek.docx"
        sorular = []
        win._libreoffice_soru = lambda: sorular.append(1) or False        # "Şimdilik hayır"
        win._on_petition_toggled(True)
        win._on_petition_toggled(True)
        win.set_petition(TEST_DATA / "dilekce_ornek.docx")
        assert sorular == [1] and kayit["kur"] == 0
        win._libreoffice_oner(zorla=True)                                 # düğme: sınırı aşar
        assert sorular == [1, 1]
    finally:
        win.close()


def test_libreoffice_gerekmiyorsa_sorulmaz_ve_kapaliyken_set_petition_sormaz(qapp, monkeypatch):
    _lo_ortam(monkeypatch, gerekli=False)
    win = _pencere()
    try:
        win.ctl.petition = TEST_DATA / "dilekce_ornek.docx"
        sorular = []
        win._libreoffice_soru = lambda: sorular.append(1) or True
        win._on_petition_toggled(True)
        win.set_petition(TEST_DATA / "dilekce_ornek.docx")
        assert sorular == []
    finally:
        win.close()


def test_libreoffice_set_petition_yalniz_secenek_aciksa_sorar(qapp, monkeypatch):
    _lo_ortam(monkeypatch, gerekli=False)
    win = _pencere()
    try:
        sorular = []
        win._libreoffice_soru = lambda: sorular.append(1) or False
        win.export_panel.petition_check.setChecked(True)                  # gerekli değilken açıldı: sorulmaz
        monkeypatch.setattr(libreoffice, "gerekli_mi", lambda yol: True)
        # set_petition → _update_enabled seçeneği kapatabilir; açıklık BAŞLANGIÇTA ölçülür
        win.set_petition(TEST_DATA / "dilekce_ornek.docx")
        assert sorular == [1]
    finally:
        win.close()


@pytest.mark.skipif(sys.platform == "darwin", reason="winget ile kurulum Windows'a özgü; Mac akışı test_mac_arayuz'da")
def test_libreoffice_kur_arka_planda_basari(qapp, monkeypatch):
    kayit = _lo_ortam(monkeypatch, kur_sonucu=True)
    win = _pencere()
    try:
        win.ctl.petition = TEST_DATA / "dilekce_ornek.docx"
        win.ctl._pdf_durum["_onbellek"] = (False, "x")
        win._libreoffice_soru = lambda: True
        win._on_petition_toggled(True)
        assert _bekle(lambda: kayit["bilgi"] != [])
        assert kayit["kur"] == 1 and "kuruldu" in kayit["bilgi"][0]
        assert "_onbellek" not in win.ctl._pdf_durum                       # uzantı önbelleği temizlendi
        assert win._lo_pencere is None
    finally:
        win.close()


@pytest.mark.skipif(sys.platform == "darwin", reason="winget ile kurulum Windows'a özgü; Mac akışı test_mac_arayuz'da")
def test_libreoffice_kur_basarisiz_indirme_adresi_onerilir(qapp, monkeypatch):
    kayit = _lo_ortam(monkeypatch, kur_sonucu=False)
    win = _pencere()
    try:
        win.ctl.petition = TEST_DATA / "dilekce_ornek.docx"
        win._libreoffice_soru = lambda: True
        win._libreoffice_adres_sor = lambda neden: kayit["adres_sor"].append(neden) or True
        win._on_petition_toggled(True)
        assert _bekle(lambda: kayit["url"] != [])
        assert kayit["url"] == ["https://www.libreoffice.org/download"]
        assert "otomatik kurulamadı" in kayit["adres_sor"][0]
    finally:
        win.close()


@pytest.mark.skipif(sys.platform == "darwin", reason="winget ile kurulum Windows'a özgü; Mac akışı test_mac_arayuz'da")
def test_libreoffice_winget_yoksa_dogrudan_adres_onerilir(qapp, monkeypatch):
    kayit = _lo_ortam(monkeypatch, winget=False)
    win = _pencere()
    try:
        win.ctl.petition = TEST_DATA / "dilekce_ornek.docx"
        win._libreoffice_soru = lambda: True
        win._libreoffice_adres_sor = lambda neden: kayit["adres_sor"].append(neden) or False   # "Hayır"
        win._on_petition_toggled(True)
        assert kayit["kur"] == 0 and "winget" in kayit["adres_sor"][0] and kayit["url"] == []
    finally:
        win.close()


@pytest.mark.skipif(sys.platform == "darwin", reason="winget ile kurulum Windows'a özgü; Mac akışı test_mac_arayuz'da")
def test_libreoffice_soru_metni_ve_dugmeleri(qapp, monkeypatch):
    """Sorunun metni ve "Kur"/"Şimdilik hayır" düğmeleri; kutu exec yerine kapatılarak sınanır."""
    win = _pencere()
    try:
        gorulen = {}

        def exec_(self):
            gorulen["metin"] = self.text()
            gorulen["ayrinti"] = self.informativeText()
            gorulen["dugmeler"] = [b.text() for b in self.buttons()]
            self.setProperty("secim", self.buttons()[0])
            return 0

        monkeypatch.setattr(QMessageBox, "exec", exec_)
        monkeypatch.setattr(QMessageBox, "clickedButton", lambda self: self.buttons()[0])
        assert win._libreoffice_soru() is True
        assert gorulen["dugmeler"] == ["Kur", "Şimdilik hayır"]
        assert "Microsoft Word ya da ücretsiz LibreOffice" in gorulen["metin"]
        assert "350 MB" in gorulen["ayrinti"] and "yönetici izni" in gorulen["ayrinti"]
        assert "PDF dilekçe seçebilirsiniz" in gorulen["ayrinti"]
    finally:
        win.close()


def test_libreoffice_kur_dugmesi_secenek_kapaliyken_gorunur(qapp, monkeypatch):
    _lo_ortam(monkeypatch, gerekli=True)
    win = _pencere()
    try:
        win.ctl.dilekce_pdf_secenegi = lambda: (False, "Word ya da LibreOffice gerekli.")
        win.ctl.petition = TEST_DATA / "dilekce_ornek.docx"
        win._update_enabled()
        assert win.export_panel.libreoffice_btn.isVisibleTo(win.export_panel)
        sorular = []
        win._libreoffice_soru = lambda: sorular.append(1) or False
        win._libreoffice_soruldu = True                                   # otomatik sorulmuş sayılsa da düğme sorar
        win.export_panel.libreoffice_btn.click()
        assert sorular == [1]
        monkeypatch.setattr(libreoffice, "gerekli_mi", lambda yol: False)
        win._update_enabled()
        assert not win.export_panel.libreoffice_btn.isVisibleTo(win.export_panel)
    finally:
        win.close()
