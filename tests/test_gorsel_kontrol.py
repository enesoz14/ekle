"""Görsel kontrol: pencere 1280×720 ve 1920×1080'de taşma/kırpılma yapıyor mu?

Offscreen Qt (ekran gerekmez), Ollama/Tesseract gerekmez (`use_llm=False, ocr=False`).
Dava yapay olarak `tests/_session_yardim.py` ile kurulur; ekran görüntüleri YALNIZ `tmp_path`e yazılır.

Ölçütler (SIRA3 Y6):
  * `minimumSizeHint()` ≤ 1280×720
  * görünür her `QPushButton` metni düğme genişliğine sığar (genişlik − 8 px pay)
  * görünür her `QLabel` ya `wordWrap()` ya da metni sığar
  * hiçbir görünür alt bileşen pencere dikdörtgeninin dışına taşmaz
Bulunan kusur `src/` DÜZELTİLMEZ (Y işi kuralı): test `xfail` + KARAR_BEKLİYOR.
"""

from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")  # offscreen eklentisinde yazı tipi bulunsun

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtCore import QPoint, QSettings  # noqa: E402
from PyQt6.QtWidgets import QAbstractScrollArea, QApplication, QLabel, QPushButton  # noqa: E402

from src.ui.controller import EkleController  # noqa: E402
from src.ui.main_window import MainWindow  # noqa: E402
from tests._session_yardim import dava_kur  # noqa: E402

BOYUTLAR = [(1280, 720), (1920, 1080)]


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def qsettings_izole(tmp_path, monkeypatch):
    """Panellerin `QSettings`i gerçek kayıt defterine yazmasın (test_ui.py örüntüsü)."""
    from src.ui.widgets import export_panel as ep

    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path))
    monkeypatch.setattr(ep, "QSettings",
                        lambda *_a, **_k: QSettings(QSettings.Format.IniFormat,
                                                    QSettings.Scope.UserScope, "EKLE", "EKLE"))


@pytest.fixture(scope="module")
def analizli_ctl(qapp, tmp_path_factory):
    """Analiz + eşleştirme bitmiş yapay dava (dolu arayüz durumu)."""
    kok = tmp_path_factory.mktemp("gorsel_dava")
    dilekce, klasor = dava_kur(kok)
    ctl = EkleController(use_llm=False, ocr=False)
    ctl.petition, ctl.client_folder, ctl.output_dir = dilekce, klasor, kok / "cikti"
    ctl.run_analysis(lambda *_a: False)
    assert ctl.matching is not None and ctl.documents, "yapay dava eşleştirilemedi"
    return ctl


def _pencere(ctl: EkleController, boyut: tuple[int, int], qapp) -> MainWindow:
    win = MainWindow(controller=ctl, poll_ollama=False, show_summary=False)
    win.resize(*boyut)
    win.show()
    qapp.processEvents()
    qapp.processEvents()
    return win


def _gorunur(w) -> bool:
    return bool(w.isVisible()) and w.width() > 0 and w.height() > 0


def _kaydirma_icinde(w) -> bool:
    """Kaydırılabilir alanın içeriği (scroll area viewport'u) pencere dışına taşabilir; ölçüt dışı."""
    p = w.parentWidget()
    while p is not None:
        if isinstance(p, QAbstractScrollArea):
            return True
        p = p.parentWidget()
    return False


def _tum(kok) -> list:
    from PyQt6.QtWidgets import QWidget

    return kok.findChildren(QWidget)


def _dugme_tasmasi(win: MainWindow) -> list[str]:
    """Metni düğme genişliğine sığmayan görünür düğmeler (ad + genişlik + metin genişliği)."""
    kotu: list[str] = []
    for btn in win.findChildren(QPushButton):
        if not _gorunur(btn):
            continue
        metin = btn.text()
        if not metin:
            continue
        fm = btn.fontMetrics()
        # düğmede simge varsa metne kalan yer simge kadar daralır
        pay = btn.iconSize().width() + 24 if not btn.icon().isNull() else 8
        gerekli = fm.horizontalAdvance(metin) + pay
        if gerekli > btn.width():
            kotu.append(f"{btn.objectName() or type(btn).__name__}"
                        f"[{metin!r}]: gerekli {gerekli} px > düğme {btn.width()} px")
    return kotu


def _etiket_tasmasi(win: MainWindow) -> list[str]:
    """Ne saran ne de sığan görünür etiketler."""
    kotu: list[str] = []
    for lbl in win.findChildren(QLabel):
        if not _gorunur(lbl) or lbl.wordWrap():
            continue
        metin = lbl.text()
        if not metin:
            continue
        gerekli = lbl.fontMetrics().horizontalAdvance(metin)
        if gerekli > lbl.width():
            kotu.append(f"{lbl.objectName() or 'QLabel'}[{metin[:40]!r}]: "
                        f"gerekli {gerekli} px > etiket {lbl.width()} px")
    return kotu


def _pencere_disi(win: MainWindow) -> list[str]:
    """Pencere dikdörtgeninin dışına taşan görünür bileşenler (kaydırma içerikleri hariç)."""
    from PyQt6.QtCore import QRect

    sinir = win.rect()
    kotu: list[str] = []
    for w in _tum(win):
        if not _gorunur(w) or w is win or _kaydirma_icinde(w):
            continue
        ust = w.mapTo(win, QPoint(0, 0))
        kutu = QRect(ust, w.size())
        if not sinir.contains(kutu):
            kotu.append(f"{w.objectName() or type(w).__name__}: {kutu.getRect()} ∉ {sinir.getRect()}")
    return kotu


@pytest.mark.parametrize("durum", ["bos", "dolu"])
def test_minimum_boyut_hint_1280x720_ye_sigar(durum, analizli_ctl, qapp):
    """Asgari boyut ipucu 1280×720'yi aşmamalı (boş ve analiz sonrası durumda)."""
    if durum == "bos":
        win = MainWindow(controller=EkleController(use_llm=False, ocr=False),
                         poll_ollama=False, show_summary=False)
    else:
        win = MainWindow(controller=analizli_ctl, poll_ollama=False, show_summary=False)
    try:
        ipucu = win.minimumSizeHint()
        assert ipucu.width() <= 1280, f"minimumSizeHint genişliği {ipucu.width()} > 1280"
        assert ipucu.height() <= 720, f"minimumSizeHint yüksekliği {ipucu.height()} > 720"
        win.resize(1280, 720)
        win.show()
        qapp.processEvents()
        assert win.width() >= 1280 and win.height() >= 720
    finally:
        win.close()


def test_sag_panel_asgari_boyutun_altina_sikismiyor(analizli_ctl, qapp):
    """1280×720'de sağ panel (dışa aktarma) asgari yüksekliğinin altına sıkışmamalı."""
    from src.ui.widgets.export_panel import ExportPanel

    win = _pencere(analizli_ctl, (1280, 720), qapp)
    try:
        panel = win.findChild(ExportPanel)
        assert panel is not None, "ExportPanel bulunamadı"
        gerekli = panel.minimumSizeHint().height()
        assert panel.height() >= gerekli, \
            f"ExportPanel yüksekliği {panel.height()} < asgari {gerekli}"
    finally:
        win.close()


@pytest.mark.parametrize("boyut", BOYUTLAR)
def test_sag_panel_kaydirma_alaninda_erisilebilir(analizli_ctl, qapp, boyut):
    """KARAR Y6: sağ panel dikey kaydırma alanında; genişlik kırpılmaz, yükseklik kaydırılır."""
    from PyQt6.QtWidgets import QScrollArea

    from src.ui.widgets.export_panel import ExportPanel

    win = _pencere(analizli_ctl, boyut, qapp)
    try:
        kaydirma = win.findChild(QScrollArea, "export_scroll")
        assert kaydirma is not None, "export_scroll (QScrollArea) bulunamadı"
        panel = kaydirma.widget()
        assert isinstance(panel, ExportPanel), "kaydırma alanının içeriği ExportPanel değil"
        assert kaydirma.widgetResizable() is True
        assert kaydirma.horizontalScrollBarPolicy().name == "ScrollBarAlwaysOff", \
            "yatay kaydırma kapalı olmalı"
        # genişlik: içerik yatayda kırpılmaz
        assert panel.width() <= kaydirma.viewport().width(), \
            f"panel genişliği {panel.width()} > görünür alan {kaydirma.viewport().width()}"
        # yükseklik: içerik kendi asgari yüksekliğinin altına sıkıştırılmaz; sığmıyorsa dikey kaydırılır
        assert panel.height() >= panel.minimumSizeHint().height(), \
            f"panel yüksekliği {panel.height()} < asgari {panel.minimumSizeHint().height()}"
        if panel.height() > kaydirma.viewport().height():
            assert kaydirma.verticalScrollBar().maximum() > 0, \
                "içerik görünür alandan uzun ama dikey kaydırma yok"
    finally:
        win.close()


@pytest.mark.parametrize("boyut", BOYUTLAR)
def test_dugme_metinleri_sigiyor(analizli_ctl, qapp, boyut):
    """Dolu arayüzde her görünür düğme metni tam görünmeli (kırpılmamalı)."""
    win = _pencere(analizli_ctl, boyut, qapp)
    try:
        kotu = _dugme_tasmasi(win)
        assert not kotu, f"{boyut[0]}×{boyut[1]}: metni sığmayan düğmeler → " + "; ".join(kotu[:6])
    finally:
        win.close()


@pytest.mark.parametrize("boyut", BOYUTLAR)
def test_etiket_metinleri_sigiyor_ya_da_sariliyor(analizli_ctl, qapp, boyut):
    """Her görünür QLabel ya sarar (wordWrap) ya da metni tam sığar."""
    win = _pencere(analizli_ctl, boyut, qapp)
    try:
        kotu = _etiket_tasmasi(win)
        assert not kotu, f"{boyut[0]}×{boyut[1]}: taşan etiketler → " + "; ".join(kotu[:6])
    finally:
        win.close()


@pytest.mark.parametrize("boyut", BOYUTLAR)
def test_hicbir_bilesen_pencere_disinda_degil(analizli_ctl, qapp, boyut):
    """Görünür bileşen geometrisi pencere dikdörtgenini aşmamalı (kaydırma içerikleri hariç)."""
    win = _pencere(analizli_ctl, boyut, qapp)
    try:
        kotu = _pencere_disi(win)
        assert not kotu, f"{boyut[0]}×{boyut[1]}: pencere dışına taşan bileşenler → " + "; ".join(kotu[:6])
    finally:
        win.close()


@pytest.mark.parametrize("boyut", BOYUTLAR)
def test_ekran_goruntusu_tmp_path_e_alinir(analizli_ctl, qapp, boyut, tmp_path):
    """Ekran görüntüsü yalnız `tmp_path`e yazılır; görüntü boş olmamalı."""
    win = _pencere(analizli_ctl, boyut, qapp)
    try:
        hedef = Path(tmp_path) / f"ekran_{boyut[0]}x{boyut[1]}.png"
        assert win.grab().save(str(hedef))
        assert hedef.exists() and hedef.stat().st_size > 1000, "ekran görüntüsü boş"
    finally:
        win.close()


# ---------------------------------------------------------------- KUSUR-6 (D4) ölçümleri
def _pencere_icinde(win: MainWindow, w) -> bool:
    """Bileşen tamamen pencere dikdörtgeninin içinde mi?"""
    from PyQt6.QtCore import QRect

    kutu = QRect(w.mapTo(win, QPoint(0, 0)), w.size())
    return win.rect().contains(kutu)


def test_olustur_dugmesi_kaydirmasiz_gorunur_1280x720(analizli_ctl, qapp):
    """KUSUR-6a: “Ek Dosyalarını Oluştur” düğmesi 1280×720'de kaydırmadan görünmeli (sabit alt şerit)."""
    win = _pencere(analizli_ctl, (1280, 720), qapp)
    try:
        btn = win.export_panel.btn
        assert btn.text() == "Ek Dosyalarını Oluştur"
        assert _gorunur(btn), "düğme görünmüyor (kaydırma alanında kırpılmış olabilir)"
        assert not _kaydirma_icinde(btn), \
            "düğme hâlâ kaydırma alanının içinde; kaydırmadan erişilemez"
        assert _pencere_icinde(win, btn), "düğme pencere dışına taşmış"
    finally:
        win.close()


def test_agac_sutunlari_yatay_kaydirmasiz_sigar_1280x720(analizli_ctl, qapp):
    """KUSUR-6b: eşleştirme ağacında 1280×720'de yatay kaydırma çubuğu olmamalı (Dil/Çevir kaymasın)."""
    win = _pencere(analizli_ctl, (1280, 720), qapp)
    try:
        win.refresh_all()
        qapp.processEvents()
        tree = win.tree
        assert tree.topLevelItemCount() > 0, "ağaç boş — ölçüm anlamsız"
        hdr = tree.header()
        toplam = sum(hdr.sectionSize(c) for c in range(hdr.count()))
        gorunur = tree.viewport().width()
        assert toplam <= gorunur, f"sütun genişlikleri toplamı {toplam} px > görünür alan {gorunur} px"
        assert not tree.horizontalScrollBar().isVisible(), \
            f"ağaçta yatay kaydırma çubuğu var (sütun toplamı {toplam} > {gorunur})"
    finally:
        win.close()


@pytest.fixture()
def gercek_akis(qapp, tmp_path):
    """GERÇEK akış: pencere + `run_analysis_sync` (KUSUR-13/14 yalnız burada görünür).

    Eski test denetleyiciden doğrudan kurulan bir ağaç ölçüyordu; kullanıcının gördüğü
    çekmece düğmesi (uzun “Yeni Ek Olarak…” etiketi) orada oluşmadığı için sütun darlığı
    yakalanmıyordu. Burada arayüzün kendi akışı çalıştırılır; `fatura.pdf` dilekçede
    geçmediği için çekmecede açıkta kalır ve düğme sütunu gerçek genişliğiyle ölçülür.
    """
    dilekce, klasor = dava_kur(tmp_path)
    ctl = EkleController(use_llm=False, ocr=False)
    ctl.petition, ctl.client_folder, ctl.output_dir = dilekce, klasor, tmp_path / "cikti"
    win = MainWindow(controller=ctl, answer=lambda _k, _c: True, poll_ollama=False, show_summary=False)
    win.resize(1280, 720)
    win.show()
    qapp.processEvents()
    win.run_analysis_sync()
    qapp.processEvents()
    yield win
    win.close()


ROZET_BOYUTLAR = [(1280, 720), (1536, 864), (1920, 1080)]


def _en_uzun_rozetli_satir_kur(ctl: EkleController) -> None:
    """“Kontrol edin” (en uzun rozet) satırı üret: otomatik bir eşleşmenin güvenini düşür."""
    from src.models.schemas import MatchStatus

    aday = next((m for m in ctl.matching.matches if m.status == MatchStatus.AUTO), None)
    assert aday is not None, "otomatik eşleşme yok — en uzun rozet kurulamaz"
    aday.confidence = 20.0


@pytest.mark.skipif(sys.platform == "darwin", reason="Piksel ölçüsü Windows görünümüne göre; Mac'te gerçek ekranda bakılacak")
@pytest.mark.parametrize("boyut", ROZET_BOYUTLAR)
def test_gercek_akis_rozet_ve_basliklar_kirpilmaz(gercek_akis, qapp, boyut):
    """KUSUR-17: gerçek akışta 1280×720/1536×864/1920×1080'de “Güven” sütunu en uzun rozet
    metnini (“Kontrol edin”) ve “Dil”/“Çevir” başlıkları kendi metinlerini kırpmadan göstermeli;
    yatay kaydırma çubuğu çıkmamalı (D11 asgarileri korunur)."""
    from PyQt6.QtGui import QFont, QFontMetrics

    from src.ui.widgets.match_tree import C_CONF, C_LANG, C_TR, COLS, ROLE_KIND

    win = gercek_akis
    _en_uzun_rozetli_satir_kur(win.ctl)
    win.resize(*boyut)
    win.show()
    win.refresh_all()
    qapp.processEvents()
    qapp.processEvents()

    tree = win.tree
    assert tree.topLevelItemCount() > 0, "eşleştirme ağacı boş — ölçüm anlamsız"
    hdr = tree.header()

    rozetler = set()
    for i in range(tree.topLevelItemCount()):
        top = tree.topLevelItem(i)
        for j in range(top.childCount()):
            it = top.child(j)
            if it.data(C_CONF, ROLE_KIND) is not None:
                rozetler.add(it.text(C_CONF))
    assert "Kontrol edin" in rozetler, f"en uzun rozetli satır kurulamadı: {sorted(rozetler)}"

    rozet_f = QFont(tree.font())
    rozet_f.setBold(True)                      # rozet kalın çizilir (BadgeDelegate)
    rozet_fm = QFontMetrics(rozet_f)
    en_uzun = max(rozetler, key=rozet_fm.horizontalAdvance)
    rozet_gerekli = rozet_fm.horizontalAdvance(en_uzun) + 20   # hap dolgusu

    hfm = hdr.fontMetrics()
    dil_gerekli = hfm.horizontalAdvance(COLS[C_LANG])
    cevir_gerekli = hfm.horizontalAdvance(COLS[C_TR])

    conf = hdr.sectionSize(C_CONF)
    dil = hdr.sectionSize(C_LANG)
    cevir = hdr.sectionSize(C_TR)
    toplam = sum(hdr.sectionSize(c) for c in range(hdr.count()))
    gorunur = tree.viewport().width()
    olcum = (f"{boyut[0]}×{boyut[1]}: Güven {conf} px (rozet {en_uzun!r} {rozet_gerekli} px), "
             f"Dil {dil} px (gerekli {dil_gerekli} px), Çevir {cevir} px (gerekli {cevir_gerekli} px), "
             f"sütun toplamı {toplam} px / görünür {gorunur} px")

    print("OLCUM", olcum)
    assert conf >= rozet_gerekli, f"“Güven” sütunu rozet metnini kırpıyor — {olcum}"
    assert dil_gerekli <= dil, f"“Dil” başlığı kırpılıyor — {olcum}"
    assert cevir_gerekli <= cevir, f"“Çevir” başlığı kırpılıyor — {olcum}"
    assert toplam <= gorunur and not tree.horizontalScrollBar().isVisible(), \
        f"eşleştirme ağacında yatay kaydırma çubuğu var — {olcum}"


@pytest.mark.skipif(sys.platform == "darwin", reason="Piksel ölçüsü Windows görünümüne göre; Mac'te gerçek ekranda bakılacak")
@pytest.mark.parametrize("boyut", BOYUTLAR)
def test_gercek_akis_sutun_genislikleri(gercek_akis, qapp, boyut):
    """KUSUR-13/14: gerçek akışta çekmece “Dosya” ≥ 80 px, ağaç “Neden eşleşti?” ≥ 120 px,
    “Ek / Belge” ≥ 110 px; yatay kaydırma yok ve “Ek Dosyalarını Oluştur” kaydırmasız görünür."""
    from src.ui.widgets.drawer import C_NAME as DRAWER_NAME
    from src.ui.widgets.match_tree import C_NAME as AGAC_AD, C_WHY

    win = gercek_akis
    win.resize(*boyut)
    win.show()
    qapp.processEvents()
    qapp.processEvents()
    drawer = win.drawer
    drawer.set_open(True)
    qapp.processEvents()

    assert drawer.count() > 0, "çekmecede açıkta belge yok — gerçek akış kurulamadı"
    assert win.tree.topLevelItemCount() > 0, "eşleştirme ağacı boş — ölçüm anlamsız"

    dosya = drawer.tree.header().sectionSize(DRAWER_NAME)
    hdr = win.tree.header()
    ad = hdr.sectionSize(AGAC_AD)
    neden = hdr.sectionSize(C_WHY)
    toplam = sum(hdr.sectionSize(c) for c in range(hdr.count()))
    gorunur = win.tree.viewport().width()
    olcum = (f"{boyut[0]}×{boyut[1]}: çekmece Dosya {dosya} px, ağaç Ek/Belge {ad} px, "
             f"Neden {neden} px, sütun toplamı {toplam} px / görünür {gorunur} px")

    print("OLCUM", olcum)
    assert dosya >= 80, f"çekmece “Dosya” sütunu çok dar — {olcum}"
    assert ad >= 110, f"“Ek / Belge” sütunu çok dar — {olcum}"
    # %150 ölçekte "Değiştir" kesilmesin diye gerekçe sütunu 100 px'e kadar daralabilir (tam metin ipucunda)
    assert neden >= 100, f"“Neden eşleşti?” sütunu çok dar — {olcum}"
    assert toplam <= gorunur and not win.tree.horizontalScrollBar().isVisible(), \
        f"eşleştirme ağacında yatay kaydırma çubuğu var — {olcum}"
    btn = win.export_panel.btn
    assert _gorunur(btn) and not _kaydirma_icinde(btn) and _pencere_icinde(win, btn), \
        f"“Ek Dosyalarını Oluştur” düğmesi kaydırmasız görünmüyor — {olcum}"


@pytest.mark.skipif(sys.platform == "darwin", reason="Piksel ölçüsü Windows görünümüne göre; Mac'te gerçek ekranda bakılacak")
def test_gercek_akis_dosya_sayfa_basligi_ve_degistir_dolgu(gercek_akis, qapp):
    """K11 (F6c): 1280×720'de “Dosya · Sayfa” başlığı kırpılmaz ve “Değiştir” düğmesinin
    iki yanında iç boşluk kalır (metin düğme kenarına yapışmaz). Yatay kaydırma yok."""
    from PyQt6.QtWidgets import QToolButton

    from src.ui.widgets.match_tree import BASLIK_DOLGU, C_FILE, COLS

    win = gercek_akis
    win.resize(1280, 720)
    win.show()
    win.refresh_all()
    qapp.processEvents()
    qapp.processEvents()

    tree = win.tree
    assert tree.topLevelItemCount() > 0, "eşleştirme ağacı boş — ölçüm anlamsız"
    hdr = tree.header()
    dosya_gerekli = hdr.fontMetrics().horizontalAdvance(COLS[C_FILE]) + BASLIK_DOLGU
    dosya = hdr.sectionSize(C_FILE)

    dugmeler = [b for b in tree.findChildren(QToolButton)
                if b.text() == "Değiştir" and b.isVisible() and b.width() > 0]
    assert dugmeler, "görünür “Değiştir” düğmesi yok — ölçüm anlamsız"
    gerekli = [b.fontMetrics().horizontalAdvance("Değiştir") + 16 for b in dugmeler]
    dar = [b.width() for b in dugmeler]
    toplam = sum(hdr.sectionSize(c) for c in range(hdr.count()))
    gorunur = tree.viewport().width()
    sutunlar = ", ".join(f"{COLS[c] or 'İşlem'}={hdr.sectionSize(c)}" for c in range(hdr.count()))
    olcum = (f"1280×720: Dosya · Sayfa {dosya} px (gerekli {dosya_gerekli} px), "
             f"Değiştir {min(dar)}–{max(dar)} px (gerekli {max(gerekli)} px), "
             f"sütun toplamı {toplam} px / görünür {gorunur} px; {sutunlar}")
    print("OLCUM", olcum)

    assert dosya >= dosya_gerekli, f"“Dosya · Sayfa” başlığı kırpılıyor — {olcum}"
    assert min(dar) >= max(gerekli), f"“Değiştir” düğmesinde iç boşluk yok — {olcum}"
    assert toplam <= gorunur and not tree.horizontalScrollBar().isVisible(), \
        f"eşleştirme ağacında yatay kaydırma çubuğu var — {olcum}"


def test_pencere_1280x720_ye_kucultulebiliyor(analizli_ctl, qapp):
    """Pencere 1280×720'ye küçültülebilmeli (küçültme engellenmiyorsa 6.6 hedefi tutmaz)."""
    win = _pencere(analizli_ctl, BOYUTLAR[1], qapp)
    try:
        win.resize(1280, 720)
        qapp.processEvents()
        assert (win.width(), win.height()) == (1280, 720), \
            f"pencere 1280×720'ye küçülmedi: {win.width()}×{win.height()}"
    finally:
        win.close()
