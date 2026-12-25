"""SIRA3H H4 — 3.B(d): Ters yön, ek ağacından çekmeceye sürükleme.

Ek altındaki belge satırları (çoklu dahil) çekmeceye sürüklenip bırakılınca eşleşme kaldırılır
ve belge "açıkta kalan"a döner. Çoklu bırakma ATOMİK ve TEK geri alma adımıdır.

Olay GERÇEK yoldan geçer: `MainWindow` (show() edilmiş), yapay dava, ağacın kendi sürükleme
paketi (`startDrag` ile AYNI üretici: `MatchTree.surukleme_paketi`) çekmece ağacının viewport'una
`DragEnter` → `DragMove` → `Drop` olarak GÖNDERİLİR (`QAbstractScrollArea.viewportEvent` →
`_DrawerTree.dropEvent`). Çekmece ağacındaki bırakma işleyicisi doğrudan çağrılmaz.

Offscreen; Ollama/Tesseract gerekmez (`use_llm=False, ocr=False`).
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtCore import QPointF, Qt  # noqa: E402
from PyQt6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from src.models.schemas import MatchStatus, SessionStage  # noqa: E402
from src.session import CaseSession  # noqa: E402
from src.ui.widgets.common import MIME_MATCH, MIME_UNMATCHED  # noqa: E402
from src.ui.widgets.drawer import C_NAME as D_NAME, ROLE_SRC  # noqa: E402
from src.ui.widgets import match_tree  # noqa: E402
from src.ui.widgets.match_tree import ROLE_ANNEX, ROLE_MATCH  # noqa: E402
from tests._session_yardim import belge_pdf, dava_kur  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _pencere(tmp_path: Path, fazla: int = 0):
    """Ana pencere + eşleştirmesi yapılmış yapay oturum (Ollama/Tesseract yok)."""
    from src.ui.main_window import MainWindow

    dilekce, klasor = dava_kur(tmp_path)
    for i in range(1, fazla + 1):
        belge_pdf(klasor / f"fazla_{i}.pdf",
                  [f"FAZLA BELGE {i}", "Bu belge dilekçede geçmiyor.", f"Tarih: 0{i}.07.2026"])
    s = CaseSession(use_llm=False, ocr=False)
    s.open_case(dilekce, klasor, tmp_path / "cikti")
    s.analyze()
    s.decide()
    s.index()
    s.match()
    assert s.stage == SessionStage.MATCHED
    win = MainWindow(session=s, poll_ollama=False, show_summary=False)
    win.show()
    win.refresh_all()
    return win, s


def _belge_satirlari(win) -> list:
    """Ağaçtaki BELGE satırları (ek başlıklarının çocukları; eşleşme kimliği taşıyanlar)."""
    out = []
    for i in range(win.tree.topLevelItemCount()):
        top = win.tree.topLevelItem(i)
        assert top.data(0, ROLE_ANNEX) is not None, "üst düzey satır ek başlığı olmalı"
        for j in range(top.childCount()):
            it = top.child(j)
            if it.data(0, ROLE_MATCH):
                out.append(it)
    return out


def _agac_kimlikleri(win) -> set[str]:
    """Ağaçtaki ETKİN belge (eşleşme) kimlikleri.

    Çıkarılan belgenin satırı ağaçta üstü çizili ``(Reddedildi)`` olarak kalır (uygulamanın
    mevcut ✓/✗ reddetme davranışı — bkz. tests/test_confidence_labels.py); bu yüzden
    “ağaçta -N” ölçümü ETKİN (reddedilmemiş) eşleşmeler üzerinden yapılır.
    """
    out: set[str] = set()
    for it in _belge_satirlari(win):
        mid = it.data(0, ROLE_MATCH)
        m = win.ctl.match_by_id(mid)
        if m is None or m.status != MatchStatus.USER_REJECTED:
            out.add(mid)
    return out


def _satir(win, match_id: str):
    """Ağaçta verilen eşleşme kimliğinin satırı (yoksa None)."""
    return next((it for it in _belge_satirlari(win) if it.data(0, ROLE_MATCH) == match_id), None)


def _cekmece_kimlikleri(win) -> set[str]:
    """Çekmecedeki belge kimlikleri (dosya + alt belge satırları)."""
    out: set[str] = set()
    dt = win.drawer.tree
    for i in range(dt.topLevelItemCount()):
        top = dt.topLevelItem(i)
        for it in [top] + [top.child(j) for j in range(top.childCount())]:
            src = it.data(D_NAME, ROLE_SRC)
            if src:
                out.add(src[0])
    return out


def _cekmeceye_birak(win, satirlar) -> QDropEvent:
    """Belge satırlarını çekmeceye GERÇEK olay yolundan bırakır; bırakma olayını döner.

    Paket, `MatchTree.startDrag` ile aynı üreticiden (`surukleme_paketi`) alınır; olaylar
    çekmece ağacının viewport'una gönderilir ve `_DrawerTree.dropEvent` içinde işlenir.
    """
    md = win.tree.surukleme_paketi(satirlar)
    assert md is not None, "belge satırları sürükleme paketi üretmeli"
    vp = win.drawer.tree.viewport()
    nokta = QPointF(vp.rect().center())
    QApplication.sendEvent(vp, QDragEnterEvent(nokta.toPoint(), Qt.DropAction.MoveAction, md,
                                               Qt.MouseButton.LeftButton,
                                               Qt.KeyboardModifier.NoModifier))
    QApplication.sendEvent(vp, QDragMoveEvent(nokta.toPoint(), Qt.DropAction.MoveAction, md,
                                              Qt.MouseButton.LeftButton,
                                              Qt.KeyboardModifier.NoModifier))
    olay = QDropEvent(nokta, Qt.DropAction.MoveAction, md,
                      Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(vp, olay)
    QApplication.processEvents()
    return olay


def test_tekli_agactan_cekmeceye_eslesmeyi_kaldirir(qapp, tmp_path: Path) -> None:
    """Tek belge çekmeceye bırakılır: eşleşme kalkar, belge çekmeceye döner, Geri Al tek adım."""
    win, s = _pencere(tmp_path)
    try:
        win.resize(1280, 720)
        qapp.processEvents()
        satirlar = _belge_satirlari(win)
        assert satirlar, "ağaçta en az bir belge satırı olmalı"
        satir = satirlar[0]
        mid = satir.data(0, ROLE_MATCH)
        doc_id = s.engine.match_by_id(mid).document_id
        onceki_cekmece = _cekmece_kimlikleri(win)

        olay = _cekmeceye_birak(win, [satir])

        assert olay.isAccepted(), "çekmece belge paketini kabul etmeli"
        assert s.engine.match_by_id(mid).status == MatchStatus.USER_REJECTED, \
            "eşleşme reddedildi olarak işaretlenmeli"
        assert mid not in _agac_kimlikleri(win), "etkin eşleşme ağaçtan düşmeli"
        kalan = _satir(win, mid)
        assert kalan is not None and "Reddedildi" in kalan.text(match_tree.C_NAME), \
            "çıkarılan satır ağaçta üstü çizili “(Reddedildi)” olarak kalmalı"
        assert doc_id in _cekmece_kimlikleri(win), "belge çekmeceye dönmeli"
        assert len(_cekmece_kimlikleri(win)) == len(onceki_cekmece | {doc_id})

        # H1 ile birlikte: işlem geri alınabilir ve düğme görünür.
        # SIRA3I I2: ağaçtan çekmeceye bırakma çekmeceyi etkiler → Geri Al çekmece başlığında.
        assert win.drawer.undo_btn.isVisible(), "bırakma sonrası Geri Al çekmecede görünmeli"
        QTest.mouseClick(win.drawer.undo_btn, Qt.MouseButton.LeftButton)
        qapp.processEvents()
        assert mid in _agac_kimlikleri(win), "Geri Al belgeyi eke geri koymalı"
        assert doc_id not in _cekmece_kimlikleri(win), "Geri Al çekmeceyi eski hâline getirmeli"
    finally:
        win.close()


def test_uclu_coklu_birakma_atomik_ve_tek_geri_alma(qapp, tmp_path: Path) -> None:
    """3 belge birlikte çekmeceye bırakılır: hepsi çıkar, TEK geri alma adımı hepsini geri koyar."""
    win, s = _pencere(tmp_path, fazla=3)
    try:
        win.resize(1280, 720)
        qapp.processEvents()
        satirlar = _belge_satirlari(win)
        assert len(satirlar) >= 3, "çoklu bırakma için ağaçta en az 3 belge satırı olmalı"
        secili = satirlar[:3]
        kimlikler = [it.data(0, ROLE_MATCH) for it in secili]
        belgeler = [s.engine.match_by_id(m).document_id for m in kimlikler]
        onceki_cekmece = _cekmece_kimlikleri(win)
        derinlik = len(s.engine._undo_stack)

        # kullanıcı gibi çoklu seçim
        tree = win.tree
        tree.clearSelection()
        tree.setCurrentItem(secili[0])
        for it in secili[1:]:
            it.setSelected(True)
        assert set(kimlikler) <= {it.data(0, ROLE_MATCH) for it in tree.selectedItems()}

        olay = _cekmeceye_birak(win, tree.selectedItems())

        assert olay.isAccepted(), "çekmece çoklu belge paketini kabul etmeli"
        assert not (set(kimlikler) & _agac_kimlikleri(win)), "üç belgenin de etkin eşleşmesi düşmeli"
        for mid in kimlikler:   # satırlar üstü çizili “(Reddedildi)” olarak kalır
            it = _satir(win, mid)
            assert it is not None and "Reddedildi" in it.text(match_tree.C_NAME)
        assert set(belgeler) <= _cekmece_kimlikleri(win), "üçü de çekmeceye dönmeli"
        assert len(_cekmece_kimlikleri(win)) == len(onceki_cekmece | set(belgeler))
        assert len(s.engine._undo_stack) == derinlik + 1, "çoklu çıkarma TEK geri alma adımı olmalı"

        QTest.mouseClick(win.drawer.undo_btn, Qt.MouseButton.LeftButton)
        qapp.processEvents()
        assert set(kimlikler) <= _agac_kimlikleri(win), "tek Geri Al üçünü birden geri koymalı"
        assert not (set(belgeler) & _cekmece_kimlikleri(win))
    finally:
        win.close()


def test_ek_baslik_satiri_suruklenirse_yok_sayilir(qapp, tmp_path: Path) -> None:
    """Ek başlık satırı sürüklenemez (paket üretilmez); yabancı paketler çekmecede yok sayılır."""
    win, s = _pencere(tmp_path)
    try:
        win.resize(1280, 720)
        qapp.processEvents()
        baslik = next(win.tree.topLevelItem(i) for i in range(win.tree.topLevelItemCount())
                      if win.tree.topLevelItem(i).childCount())
        assert win.tree.surukleme_paketi([baslik]) is None, "yalnız ek başlığı taşınmamalı"

        # çekmecenin KENDİ paketi (MIME_UNMATCHED) çekmecede bırakılırsa hiçbir şey değişmez
        dt = win.drawer.tree
        md = dt.mimeData([dt.topLevelItem(0)])
        assert md.hasFormat(MIME_UNMATCHED) and not md.hasFormat(MIME_MATCH)
        onceki = (len(s.engine.matching.matches), len(_cekmece_kimlikleri(win)))
        vp = dt.viewport()
        nokta = QPointF(vp.rect().center())
        QApplication.sendEvent(vp, QDragEnterEvent(nokta.toPoint(), Qt.DropAction.CopyAction, md,
                                                   Qt.MouseButton.LeftButton,
                                                   Qt.KeyboardModifier.NoModifier))
        olay = QDropEvent(nokta, Qt.DropAction.CopyAction, md,
                          Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(vp, olay)
        QApplication.processEvents()
        assert not olay.isAccepted(), "yalnız belge paketi kabul edilmeli"
        assert (len(s.engine.matching.matches), len(_cekmece_kimlikleri(win))) == onceki

        # ağaç içi taşımanın paketi KORUNUR: belge paketi hem ağaç içi hem belge kimliği taşır
        satir = _belge_satirlari(win)[0]
        paket = win.tree.surukleme_paketi([satir])
        assert paket.hasFormat(MIME_MATCH), "belge kimliği pakette olmalı (ters yön)"
        from src.ui.widgets.match_tree import MIME_AGAC_ICI
        assert paket.hasFormat(MIME_AGAC_ICI), "ağaç içi taşıma paketi bozulmamalı"
    finally:
        win.close()


def test_agactan_birakma_ayrilinca_durum_degismez(qapp, tmp_path: Path) -> None:
    """Sürükleme çekmeceye girip ayrılırsa (bırakma yok) hiçbir eşleşme kaldırılmaz."""
    win, s = _pencere(tmp_path)
    try:
        win.resize(1280, 720)
        qapp.processEvents()
        satir = _belge_satirlari(win)[0]
        mid = satir.data(0, ROLE_MATCH)
        md = win.tree.surukleme_paketi([satir])
        vp = win.drawer.tree.viewport()
        nokta = QPointF(vp.rect().center())
        QApplication.sendEvent(vp, QDragEnterEvent(nokta.toPoint(), Qt.DropAction.MoveAction, md,
                                                   Qt.MouseButton.LeftButton,
                                                   Qt.KeyboardModifier.NoModifier))
        QApplication.sendEvent(vp, QDragLeaveEvent())
        qapp.processEvents()
        assert s.engine.match_by_id(mid).status != MatchStatus.USER_REJECTED
        assert mid in _agac_kimlikleri(win)
    finally:
        win.close()
