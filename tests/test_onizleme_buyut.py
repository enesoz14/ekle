"""SIRA3E E3 — sağ önizlemede "Büyüt" düğmesi ve büyük görüntüleyici (3.8a).

Offscreen; yapay dava (`tests/_session_yardim.py`), Ollama/Tesseract gerekmez.
Büyük görüntüleyici mevcut önizleme render yolunu (`src/ui/render.render_page`) kullanır.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PyQt6.QtGui import QKeyEvent, QWheelEvent  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication, QDialog, QWidget  # noqa: E402

from src.models.schemas import SessionStage  # noqa: E402
from src.session import CaseSession  # noqa: E402
from src.ui.widgets.preview import PreviewPanel  # noqa: E402
from tests._session_yardim import oturum_kur  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture()
def oturum(tmp_path: Path) -> CaseSession:
    """Eşleştirmesi yapılmış yapay oturum (MATCHED)."""
    s = oturum_kur(tmp_path, analiz=False)
    s.analyze()
    s.decide()
    s.index()
    s.match()
    assert s.stage == SessionStage.MATCHED
    assert s.engine.matching is not None and s.engine.matching.matches
    return s


@pytest.fixture()
def panel(qapp, oturum: CaseSession) -> PreviewPanel:
    p = PreviewPanel(oturum.engine)
    p.show()
    return p


def _ilk_eslesme(oturum: CaseSession):
    return oturum.engine.matching.matches[0]


def _tekerlek(ctrl: bool) -> QWheelEvent:
    """Ctrl+tekerlek olayı (yukarı yön: 120)."""
    mod = Qt.KeyboardModifier.ControlModifier if ctrl else Qt.KeyboardModifier.NoModifier
    return QWheelEvent(QPointF(30.0, 30.0), QPointF(30.0, 30.0), QPoint(0, 0), QPoint(0, 120),
                       Qt.MouseButton.NoButton, mod, Qt.ScrollPhase.NoScrollPhase, False)


def test_buton_belge_yokken_pasif(panel: PreviewPanel) -> None:
    """Belge seçili değilken "Büyüt" düğmesi pasif (3.8a)."""
    assert panel.btn_buyut.text() == "Büyüt"
    assert not panel.btn_buyut.isEnabled()


def test_buton_belge_seciliyken_etkin(panel: PreviewPanel, oturum: CaseSession) -> None:
    panel.show_match(_ilk_eslesme(oturum).id)
    assert panel.pages
    assert panel.btn_buyut.isEnabled()


def test_diyalog_acilir_ve_dogru_belgeyi_gosterir(panel: PreviewPanel, oturum: CaseSession) -> None:
    """Tıklayınca diyalog açılır, önizlenen belgenin ilk sayfası büyük çizilir (3.8a)."""
    m = _ilk_eslesme(oturum)
    panel.show_match(m.id)
    ilk = panel.pages[0]
    panel.btn_buyut.click()
    dlg = panel.buyut_dialog
    assert dlg is not None
    assert dlg.isVisible()
    assert dlg.pages and dlg.pages[0].pdf == ilk.pdf
    assert dlg.pages[0].page_index == ilk.page_index
    assert dlg.index == 0
    pm = dlg.resim.pixmap()
    assert pm is not None and not pm.isNull(), "büyük görüntüleyici ilk sayfayı çizmeli"
    dlg.close()


def test_damgali_varyantta_dogru_belge(panel: PreviewPanel, oturum: CaseSession) -> None:
    """Damgalı/çeviri varyantında önizlenen sayfa kümesi büyük görüntüleyiciye aynen gider."""
    m = _ilk_eslesme(oturum)
    panel.show_match(m.id)
    panel.set_stamped(True)
    panel.btn_buyut.click()
    dlg = panel.buyut_dialog
    assert len(dlg.pages) == len(panel.pages)
    assert dlg.pages[0].pdf == panel.pages[0].pdf
    assert dlg.pages[0].stamp == panel.pages[0].stamp
    dlg.close()


def test_yakinlastir_uzaklastir_sigdir(panel: PreviewPanel, oturum: CaseSession) -> None:
    panel.show_match(_ilk_eslesme(oturum).id)
    panel.btn_buyut.click()
    dlg = panel.buyut_dialog
    baslangic = dlg.zoom
    dlg.zin.click()
    assert dlg.zoom > baslangic
    yuksek = dlg.zoom
    dlg.zout.click()
    dlg.zout.click()
    assert dlg.zoom < yuksek
    dlg.fit.click()
    assert dlg.zoom == pytest.approx(1.0)
    dlg.close()


def test_ctrl_tekerlek_yakinlastirir(panel: PreviewPanel, oturum: CaseSession) -> None:
    panel.show_match(_ilk_eslesme(oturum).id)
    panel.btn_buyut.click()
    dlg = panel.buyut_dialog
    once = dlg.zoom
    dlg.scroll.wheelEvent(_tekerlek(ctrl=True))
    assert dlg.zoom > once
    dlg.close()


def test_esc_kapatir(panel: PreviewPanel, oturum: CaseSession) -> None:
    panel.show_match(_ilk_eslesme(oturum).id)
    panel.btn_buyut.click()
    dlg = panel.buyut_dialog
    assert dlg.isVisible()
    olay = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(dlg, olay)
    assert not dlg.isVisible()


# ---------------------------------------------------------------- E4: gezinme
def cok_sayfali_pdf(kok: Path, adet: int = 5) -> Path:
    """Verilen sayfa sayısında yapay PDF üretir (`tmp_path` içinde)."""
    import pymupdf

    yol = Path(kok) / f"cok_sayfali_{adet}.pdf"
    with pymupdf.open() as belge:
        for i in range(adet):
            sayfa = belge.new_page()
            sayfa.insert_text((72, 72), f"SAYFA {i + 1}")
        belge.save(yol)
    return yol


def sayfalar(pdf: Path, indeksler) -> list:
    """Verilen 0 tabanlı sayfa indekslerinden PreviewPage listesi kurar."""
    from src.ui.controller import PreviewPage

    return [PreviewPage(pdf=pdf, page_index=i, stamp=None, caption=f"Sayfa {i + 1}")
            for i in indeksler]


def _tus(dlg, tus) -> None:
    olay = QKeyEvent(QEvent.Type.KeyPress, tus, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(dlg, olay)


def test_sayfa_gezinme_sonraki_ve_sinir(qapp, tmp_path: Path) -> None:
    """5 sayfalık belgede sonraki ×4 → son sayfa; son sayfada "sonraki" pasif (3.8b)."""
    from src.ui.dialogs.belge_buyut import BelgeBuyutDialog

    pdf = cok_sayfali_pdf(tmp_path)
    dlg = BelgeBuyutDialog(sayfalar(pdf, range(5)))
    assert dlg.index == 0
    assert not dlg.btn_onceki.isEnabled(), "ilk sayfada önceki pasif"
    assert dlg.btn_sonraki.isEnabled()
    for _ in range(4):
        dlg.btn_sonraki.click()
    assert dlg.index == 4
    assert not dlg.btn_sonraki.isEnabled(), "son sayfada sonraki pasif"
    assert dlg.btn_onceki.isEnabled()
    dlg.btn_sonraki.click()                      # sınırda tıklama yok sayılır
    assert dlg.index == 4
    dlg.btn_onceki.click()
    assert dlg.index == 3
    dlg.close()


def test_sayfa_kutusuna_yazinca_o_sayfaya_gider(qapp, tmp_path: Path) -> None:
    """Kutuya 3 yazılınca 3. sayfa gösterilir (1 tabanlı gösterim, iç indeks 0 tabanlı) (3.8b)."""
    from src.ui.dialogs.belge_buyut import BelgeBuyutDialog

    pdf = cok_sayfali_pdf(tmp_path)
    dlg = BelgeBuyutDialog(sayfalar(pdf, range(5)))
    assert dlg.sayfa_kutu.minimum() == 1 and dlg.sayfa_kutu.maximum() == 5
    dlg.sayfa_kutu.setValue(3)
    qapp.processEvents()
    assert dlg.index == 2
    assert dlg.resim.pixmap() is not None and not dlg.resim.pixmap().isNull()
    dlg.sayfa_kutu.setValue(1)
    assert dlg.index == 0
    assert not dlg.btn_onceki.isEnabled()
    dlg.close()


def test_klavye_ile_gezinme(qapp, tmp_path: Path) -> None:
    """←/→, PageDown/PageUp, Home/End gezinir (3.8b)."""
    from src.ui.dialogs.belge_buyut import BelgeBuyutDialog

    pdf = cok_sayfali_pdf(tmp_path)
    dlg = BelgeBuyutDialog(sayfalar(pdf, range(5)))
    _tus(dlg, Qt.Key.Key_Right)
    assert dlg.index == 1
    _tus(dlg, Qt.Key.Key_PageDown)
    assert dlg.index == 2
    _tus(dlg, Qt.Key.Key_Left)
    assert dlg.index == 1
    _tus(dlg, Qt.Key.Key_PageUp)
    assert dlg.index == 0
    _tus(dlg, Qt.Key.Key_End)
    assert dlg.index == 4
    assert not dlg.btn_sonraki.isEnabled()
    _tus(dlg, Qt.Key.Key_Home)
    assert dlg.index == 0
    dlg.close()


def test_alt_belge_araligi_disina_cikilamaz(qapp, tmp_path: Path) -> None:
    """Alt belgede (sayfa 2-4) yalnız o aralık gezilir; aralık dışına çıkılamaz (3.8b)."""
    from src.ui.dialogs.belge_buyut import BelgeBuyutDialog

    pdf = cok_sayfali_pdf(tmp_path)
    dlg = BelgeBuyutDialog(sayfalar(pdf, [1, 2, 3]))       # 2-4. sayfalar (kapsayıcı)
    assert len(dlg.pages) == 3
    assert dlg.pages[dlg.index].page_index == 1
    assert dlg.sayfa_kutu.maximum() == 3
    for _ in range(5):
        dlg.btn_sonraki.click()
    assert dlg.index == 2
    assert dlg.pages[dlg.index].page_index == 3, "aralık sonu 4. sayfa, 5. sayfaya geçilmez"
    dlg.sayfa_kutu.setValue(99)
    qapp.processEvents()
    assert dlg.index == 2
    dlg.sayfa_kutu.setValue(1)
    qapp.processEvents()
    assert dlg.pages[dlg.index].page_index == 1, "aralık başı 2. sayfa"
    dlg.close()


def test_tek_sayfada_gezinme_pasif(qapp, tmp_path: Path) -> None:
    """Tek sayfalı belgede gezinme düğmeleri/kutusu pasif (3.8b)."""
    from src.ui.dialogs.belge_buyut import BelgeBuyutDialog

    pdf = cok_sayfali_pdf(tmp_path, adet=1)
    dlg = BelgeBuyutDialog(sayfalar(pdf, [0]))
    assert not dlg.btn_onceki.isEnabled()
    assert not dlg.btn_sonraki.isEnabled()
    assert not dlg.sayfa_kutu.isEnabled()
    dlg.close()


def test_gezinme_onizleme_panelinden_acilan_diyalogda_da_calisir(panel: PreviewPanel,
                                                                oturum: CaseSession) -> None:
    """Önizlemeden açılan büyük görüntüleyicide sayfa kutusu/gezinme çalışır (3.8b)."""
    panel.show_match(_ilk_eslesme(oturum).id)
    panel.btn_buyut.click()
    dlg = panel.buyut_dialog
    n = len(dlg.pages)
    assert dlg.sayfa_kutu.maximum() == n
    assert (dlg.btn_sonraki.isEnabled() == (n > 1))
    assert (dlg.btn_onceki.isEnabled() == (n > 1))
    dlg.close()


# ------------------------------------------------- F1: odak nerede olursa olsun klavye
def _odakla_ve_tus(qapp, dlg, widget, tus) -> None:
    """`widget`'a odak verir, gerçek odak widget'ına tuş olayı gönderir (KUSUR-19)."""
    widget.setFocus(Qt.FocusReason.OtherFocusReason)
    qapp.processEvents()
    hedef = dlg.focusWidget()
    assert hedef is not None, "diyalogda odakta bir widget olmalı"
    QApplication.sendEvent(hedef, QKeyEvent(QEvent.Type.KeyPress, tus,
                                            Qt.KeyboardModifier.NoModifier))
    qapp.processEvents()


def test_kaydirma_alani_odakliyken_klavye_gezinir(qapp, tmp_path: Path) -> None:
    """Odak kaydırma alanındayken ←/→/PageUp/PageDown/Home/End sayfayı değiştirir (KUSUR-19)."""
    from src.ui.dialogs.belge_buyut import BelgeBuyutDialog

    pdf = cok_sayfali_pdf(tmp_path)
    dlg = BelgeBuyutDialog(sayfalar(pdf, range(5)))
    dlg.show()
    qapp.processEvents()
    try:
        _odakla_ve_tus(qapp, dlg, dlg.scroll, Qt.Key.Key_Right)
        assert dlg.index == 1 and dlg.sayfa_kutu.value() == 2
        _odakla_ve_tus(qapp, dlg, dlg.scroll, Qt.Key.Key_PageDown)
        assert dlg.index == 2 and dlg.sayfa_kutu.value() == 3
        _odakla_ve_tus(qapp, dlg, dlg.scroll, Qt.Key.Key_Left)
        assert dlg.index == 1
        _odakla_ve_tus(qapp, dlg, dlg.scroll, Qt.Key.Key_PageUp)
        assert dlg.index == 0
        _odakla_ve_tus(qapp, dlg, dlg.scroll, Qt.Key.Key_PageUp)   # ilk sayfada taşmaz
        assert dlg.index == 0
        _odakla_ve_tus(qapp, dlg, dlg.scroll, Qt.Key.Key_End)
        assert dlg.index == 4 and dlg.sayfa_kutu.value() == 5
        _odakla_ve_tus(qapp, dlg, dlg.scroll, Qt.Key.Key_Right)    # son sayfada taşmaz
        assert dlg.index == 4
        _odakla_ve_tus(qapp, dlg, dlg.scroll, Qt.Key.Key_Home)
        assert dlg.index == 0
    finally:
        dlg.close()


def test_dugme_odakliyken_klavye_gezinir(qapp, tmp_path: Path) -> None:
    """Odak gezinme düğmesindeyken de tuşlar sayfayı değiştirir (KUSUR-19)."""
    from src.ui.dialogs.belge_buyut import BelgeBuyutDialog

    pdf = cok_sayfali_pdf(tmp_path)
    dlg = BelgeBuyutDialog(sayfalar(pdf, range(5)))
    dlg.show()
    qapp.processEvents()
    try:
        _odakla_ve_tus(qapp, dlg, dlg.btn_onceki, Qt.Key.Key_Right)
        assert dlg.index == 1
        _odakla_ve_tus(qapp, dlg, dlg.btn_sonraki, Qt.Key.Key_PageDown)
        assert dlg.index == 2
        _odakla_ve_tus(qapp, dlg, dlg.fit, Qt.Key.Key_Home)
        assert dlg.index == 0
    finally:
        dlg.close()


def test_sayfa_kutusu_odakliyken_pgup_onceki_sayfa(qapp, tmp_path: Path) -> None:
    """Sayfa kutusu odaktayken PageUp 3→2 yapar (3→8 değil); kutu değeri tutarlı (KUSUR-19)."""
    from src.ui.dialogs.belge_buyut import BelgeBuyutDialog

    pdf = cok_sayfali_pdf(tmp_path)
    dlg = BelgeBuyutDialog(sayfalar(pdf, range(10)))
    dlg.show()
    qapp.processEvents()
    try:
        dlg.sayfa_kutu.setValue(3)
        qapp.processEvents()
        assert dlg.index == 2
        satir = dlg.sayfa_kutu.lineEdit()
        _odakla_ve_tus(qapp, dlg, satir, Qt.Key.Key_PageUp)
        assert dlg.index == 1, "PageUp bir önceki sayfaya gider"
        assert dlg.sayfa_kutu.value() == 2, "kutu değeri sayfayla tutarlı kalır"
        _odakla_ve_tus(qapp, dlg, satir, Qt.Key.Key_PageDown)
        assert dlg.index == 2 and dlg.sayfa_kutu.value() == 3
        _odakla_ve_tus(qapp, dlg, satir, Qt.Key.Key_End)
        assert dlg.index == 9 and dlg.sayfa_kutu.value() == 10
        _odakla_ve_tus(qapp, dlg, satir, Qt.Key.Key_Home)
        assert dlg.index == 0 and dlg.sayfa_kutu.value() == 1
        # ←/→ kutu odaktayken metin imleci işidir: sayfa değişmez
        _odakla_ve_tus(qapp, dlg, satir, Qt.Key.Key_Right)
        assert dlg.index == 0, "→ kutu odaktayken metin imlecidir"
        _odakla_ve_tus(qapp, dlg, satir, Qt.Key.Key_Left)
        assert dlg.index == 0
    finally:
        dlg.close()


def test_sayfa_kutusunda_enter_sayfaya_gider(qapp, tmp_path: Path) -> None:
    """Kutuya yazıp Enter'a basınca o sayfaya gidilir (KUSUR-19)."""
    from src.ui.dialogs.belge_buyut import BelgeBuyutDialog

    pdf = cok_sayfali_pdf(tmp_path)
    dlg = BelgeBuyutDialog(sayfalar(pdf, range(5)))
    dlg.show()
    qapp.processEvents()
    try:
        satir = dlg.sayfa_kutu.lineEdit()
        satir.setFocus(Qt.FocusReason.OtherFocusReason)
        qapp.processEvents()
        satir.selectAll()
        satir.insert("4")
        QApplication.sendEvent(dlg.focusWidget(),
                               QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return,
                                         Qt.KeyboardModifier.NoModifier))
        qapp.processEvents()
        assert dlg.index == 3 and dlg.sayfa_kutu.value() == 4
    finally:
        dlg.close()


def test_alt_belge_araligi_klavyeyle_tasmaz(qapp, tmp_path: Path) -> None:
    """Alt belgede (sayfa 2-4) klavye ile aralık dışına çıkılamaz (KUSUR-19)."""
    from src.ui.dialogs.belge_buyut import BelgeBuyutDialog

    pdf = cok_sayfali_pdf(tmp_path)
    dlg = BelgeBuyutDialog(sayfalar(pdf, [1, 2, 3]))
    dlg.show()
    qapp.processEvents()
    try:
        _odakla_ve_tus(qapp, dlg, dlg.scroll, Qt.Key.Key_End)
        assert dlg.index == 2 and dlg.pages[dlg.index].page_index == 3
        _odakla_ve_tus(qapp, dlg, dlg.scroll, Qt.Key.Key_Right)
        assert dlg.index == 2, "aralık sonunda taşmaz"
        _odakla_ve_tus(qapp, dlg, dlg.scroll, Qt.Key.Key_Home)
        assert dlg.index == 0 and dlg.pages[dlg.index].page_index == 1
        _odakla_ve_tus(qapp, dlg, dlg.scroll, Qt.Key.Key_Left)
        assert dlg.index == 0, "aralık başında taşmaz"
    finally:
        dlg.close()


# ------------------------------------- F6: KUSUR-22 (ölçek, çizim sıklığı, pencere silinmesi)
def _sayacli_render(bb, monkeypatch, sayac, istek=None):
    """`belge_buyut.render_page` yerine çağrı sayan sarmalayıcı koyar (gerçek çizim küçük boyutta)."""
    from src.ui import render as render_mod

    def sahte_render(pdf, sayfa, genislik, stamp=None):
        sayac["n"] += 1
        if istek is not None:
            istek.append(genislik)
        return render_mod.render_page(pdf, sayfa, min(int(genislik), 300), stamp=stamp)

    monkeypatch.setattr(bb, "render_page", sahte_render)


def test_olcek_en_fazla_dort_kat_ve_piksel_siniri(qapp, tmp_path: Path, monkeypatch) -> None:
    """KUSUR-22a: 12 kez yakınlaştırınca ölçek ≈4x'te durur; istenen çizim ≈4000 px'i aşmaz."""
    from src.ui.dialogs import belge_buyut as bb

    sayac = {"n": 0}
    istek: list[int] = []
    _sayacli_render(bb, monkeypatch, sayac, istek)

    pdf = cok_sayfali_pdf(tmp_path)
    dlg = bb.BelgeBuyutDialog(sayfalar(pdf, range(5)))
    dlg.resize(1200, 900)
    dlg.show()
    qapp.processEvents()
    try:
        for _ in range(12):
            dlg.yakinlastir()
        QTest.qWait(300)
        qapp.processEvents()
        assert bb.EN_BUYUK_OLCEK <= 4.0, f"en büyük ölçek {bb.EN_BUYUK_OLCEK} hâlâ çok yüksek (≈4x olmalı)"
        assert dlg.zoom == pytest.approx(bb.EN_BUYUK_OLCEK), \
            f"ölçek {dlg.zoom} → {bb.EN_BUYUK_OLCEK} sınırına oturmadı"
        assert istek, "hiç çizim istenmedi — ölçüm anlamsız"
        assert max(istek) <= bb.EN_BUYUK_PIKSEL, \
            f"çizim genişliği {max(istek)} px > sınır {bb.EN_BUYUK_PIKSEL} px"
    finally:
        dlg.close()


def test_ardisik_yakinlastirma_cizimi_sinirlar(qapp, tmp_path: Path, monkeypatch) -> None:
    """KUSUR-22a: her yakınlaştırma tıkında yeniden çizilmez; çizim kısa süre geciktirilir."""
    from src.ui.dialogs import belge_buyut as bb

    sayac = {"n": 0}
    _sayacli_render(bb, monkeypatch, sayac)

    pdf = cok_sayfali_pdf(tmp_path)
    dlg = bb.BelgeBuyutDialog(sayfalar(pdf, range(5)))
    dlg.resize(1200, 900)
    dlg.show()
    qapp.processEvents()
    try:
        ilk = sayac["n"]
        for _ in range(10):
            dlg.yakinlastir()
        assert sayac["n"] - ilk <= 1, \
            f"10 yakınlaştırmada {sayac['n'] - ilk} kez çizildi (geciktirme yok)"
        QTest.qWait(300)
        qapp.processEvents()
        assert sayac["n"] - ilk <= 2, \
            f"gecikmeli çizim de sınırlı olmalı: {sayac['n'] - ilk} çizim"
    finally:
        dlg.close()


def test_kapanan_buyut_diyaloglari_silinir(panel: PreviewPanel, oturum: CaseSession,
                                           qapp) -> None:
    """KUSUR-22b: aç/kapat 5 kez → ana pencerede QDialog çocuğu birikmez."""
    panel.show_match(_ilk_eslesme(oturum).id)
    ilk = len(panel.findChildren(QDialog))
    for i in range(5):
        panel.btn_buyut.click()
        qapp.processEvents()
        dlg = panel.buyut_dialog
        assert dlg is not None and dlg.isVisible(), f"{i + 1}. açılışta diyalog yok"
        dlg.close()
        qapp.processEvents()
        QTest.qWait(20)
        qapp.processEvents()
    kalan = panel.findChildren(QDialog)
    assert len(kalan) <= ilk, \
        f"kapanan diyaloglar silinmiyor: {ilk} → {len(kalan)} QDialog çocuğu"
    assert panel.buyut_dialog is None, "kapanan diyaloga referans temizlenmedi"


def test_diyalog_1280x720_ekrana_sigar(qapp, oturum: CaseSession) -> None:
    """1280×720 ana pencerede diyalog ≈%85 boyutta ve pencere dışına taşmaz (3.8a)."""
    ana = QWidget()
    ana.resize(1280, 720)
    ana.show()
    qapp.processEvents()
    panel = PreviewPanel(oturum.engine, ana)
    panel.resize(420, 700)
    panel.show_match(_ilk_eslesme(oturum).id)
    panel.btn_buyut.click()
    qapp.processEvents()
    dlg = panel.buyut_dialog
    eg = ana.geometry()
    assert dlg.width() <= eg.width() and dlg.height() <= eg.height()
    dg = dlg.geometry()
    assert dg.left() >= eg.left() and dg.top() >= eg.top()
    assert dg.right() <= eg.right() and dg.bottom() <= eg.bottom()
    dlg.close()
    panel.close()
    ana.close()
