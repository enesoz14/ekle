"""SIRA3I I6 — KUSUR-31: çekmece BOŞKEN ağaçtan çekmeceye bırakma hedefi yok.

Çekmecede satır kalmadığında liste gizleniyor (KUSUR-21a) ve çekmece ağacı bırakma hedefi
olmaktan çıkıyordu; ağaçtan çekmeceye bırakma HİÇ çalışmıyordu. Beklenen: çekmece boşken de
tüm çekmece alanı (başlık, çerçeve, boş mesaj + "Buraya bırakın" ipucu) `MIME_MATCH` paketini
kabul eder, bırakma hedefi görsel olarak vurgulanır ve belgeler çekmeceye döner.

Olay GERÇEK yol: `MainWindow` (show() edilmiş), yapay dava, ağacın kendi sürükleme paketi
(`MatchTree.surukleme_paketi`). Hedef, Qt'nin kendi araması gibi bulunur: imleç altındaki en
derin çocuktan yukarı doğru `acceptDrops()` olan ilk bileşen. Olaylar o bileşene
`DragEnter` → `DragMove` → (`DragLeave` | `Drop`) olarak gönderilir; iç işleyici doğrudan
çağrılmaz.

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
from PyQt6.QtWidgets import QApplication, QWidget  # noqa: E402

from src.models.schemas import MatchStatus, SessionStage  # noqa: E402
from src.session import CaseSession  # noqa: E402
from src.ui.widgets.drawer import BOS_MESAJ, C_NAME as D_NAME, ROLE_SRC  # noqa: E402
from src.ui.widgets.match_tree import ROLE_MATCH  # noqa: E402
from tests._session_yardim import belge_pdf, dava_kur  # noqa: E402

BIRAK_IPUCU = "Buraya bırakın"


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _penceret(tmp_path: Path, fazla: int = 0, hepsi_ekli: bool = True):
    """Ana pencere + eşleştirilmiş yapay oturum.

    ``hepsi_ekli`` — açıkta kalan bütün belgeler yeni ek yapılır, yani ÇEKMECE BOŞ kalır
    (KUSUR-31 senaryosu: her şey eşleşmiş).
    """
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
    if hepsi_ekli:
        for i, u in enumerate(list(s.engine.matching.unmatched_documents), start=1):
            s.add_unmatched_as_annex(u, f"Açıkta Belge {i}")
    win = MainWindow(session=s, poll_ollama=False, show_summary=False)
    win.show()
    win.refresh_all()
    return win, s


def _belge_satirlari(win) -> list:
    """Ağaçtaki BELGE satırları (eşleşme kimliği taşıyan çocuk satırlar)."""
    out = []
    for i in range(win.tree.topLevelItemCount()):
        top = win.tree.topLevelItem(i)
        for j in range(top.childCount()):
            it = top.child(j)
            if it.data(0, ROLE_MATCH):
                out.append(it)
    return out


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


def _etkin_agac_kimlikleri(win) -> set[str]:
    """Ağaçta ETKİN (reddedilmemiş) eşleşme kimlikleri."""
    out: set[str] = set()
    for it in _belge_satirlari(win):
        mid = it.data(0, ROLE_MATCH)
        m = win.ctl.match_by_id(mid)
        if m is None or m.status != MatchStatus.USER_REJECTED:
            out.add(mid)
    return out


def _hedef_bul(kok: QWidget, alt: QWidget):
    """Qt'nin DnD hedef araması: imleç altındaki en derin çocuktan yukarı `acceptDrops`.

    Dönen: (hedef bileşen ya da None, olay noktası — hedefin yerel koordinatında).
    """
    nokta = alt.mapTo(kok, alt.rect().center())
    w = kok.childAt(nokta)
    while w is not None and w is not kok and not w.acceptDrops():
        w = w.parentWidget()
    hedef = w if (w is not None and w.acceptDrops()) else None
    if hedef is None:
        return None, QPointF(0, 0)
    return hedef, QPointF(alt.mapTo(hedef, alt.rect().center()))


def _paket(win, satirlar):
    md = win.tree.surukleme_paketi(satirlar)
    assert md is not None, "belge satırları sürükleme paketi üretmeli"
    return md


def _olay_gonder(hedef: QWidget, olay) -> None:
    QApplication.sendEvent(hedef, olay)


def _giris(hedef: QWidget, nokta: QPointF, md) -> QDragEnterEvent:
    olay = QDragEnterEvent(nokta.toPoint(), Qt.DropAction.MoveAction, md,
                           Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    _olay_gonder(hedef, olay)
    return olay


def _hareket(hedef: QWidget, nokta: QPointF, md) -> QDragMoveEvent:
    olay = QDragMoveEvent(nokta.toPoint(), Qt.DropAction.MoveAction, md,
                          Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    _olay_gonder(hedef, olay)
    return olay


def _birak(hedef: QWidget, nokta: QPointF, md) -> QDropEvent:
    olay = QDropEvent(nokta, Qt.DropAction.MoveAction, md,
                      Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    _olay_gonder(hedef, olay)
    QApplication.processEvents()
    return olay


def test_cekmece_bosken_tek_belge_birakilir(qapp, tmp_path: Path) -> None:
    """Her şey eşleşmişken (çekmece boş) tek belge boş mesajın üzerine bırakılır."""
    win, s = _penceret(tmp_path)
    try:
        win.resize(1280, 720)
        qapp.processEvents()
        d = win.drawer
        assert d.satir_sayisi() == 0, "çekmece boş olmalı (bütün belgeler eke bağlı)"
        assert not d.tree.isVisibleTo(d), "boş çekmecede liste gizli"
        satir = _belge_satirlari(win)[0]
        mid = satir.data(0, ROLE_MATCH)
        doc_id = s.engine.match_by_id(mid).document_id

        md = _paket(win, [satir])
        hedef, nokta = _hedef_bul(d, d.bos_mesaj)
        assert hedef is not None, "KUSUR-31: çekmece boşken ağaçtan bırakma hedefi yok"

        giris = _giris(hedef, nokta, md)
        assert giris.isAccepted(), "boş çekmece ağaçtan gelen belge paketini kabul etmeli"
        # Bırakma hedefi vurgulanır + "Buraya bırakın" ipucu görünür.
        assert BIRAK_IPUCU in d.bos_mesaj.text(), "boş mesaj bırakma ipucuna dönmeli"
        assert bool(d.property("birakma")) is True, "çekmece çerçevesi vurgulanmalı"
        hareket = _hareket(hedef, nokta, md)
        assert hareket.isAccepted(), "sürükleme çekmece üzerinde kabul edilmeli"

        birakma = _birak(hedef, nokta, md)
        assert birakma.isAccepted(), "bırakma kabul edilmeli"
        assert bool(d.property("birakma")) is False, "bırakma sonrası vurgu kalkmalı"
        assert d.bos_mesaj.text() == BOS_MESAJ, "boş mesaj eski hâline dönmeli"

        assert s.engine.match_by_id(mid).status == MatchStatus.USER_REJECTED
        assert mid not in _etkin_agac_kimlikleri(win), "belge etkin eşleşmeden çıkmalı"
        assert doc_id in _cekmece_kimlikleri(win), "belge çekmeceye gelmeli"
        assert d.satir_sayisi() > 0, "çekmecede artık satır olmalı"

        # Tek geri alma adımı: bırakma geri alınınca her şey eski hâline döner.
        assert d.undo_btn.isVisible(), "Geri Al çekmece başlığında görünmeli (I2)"
        QTest.mouseClick(d.undo_btn, Qt.MouseButton.LeftButton)
        qapp.processEvents()
        assert mid in _etkin_agac_kimlikleri(win), "Geri Al belgeyi eke geri koymalı"
        assert doc_id not in _cekmece_kimlikleri(win), "Geri Al çekmeceyi boşaltmalı"
    finally:
        win.close()


def test_cekmece_bosken_uclu_birakma_tek_geri_alma(qapp, tmp_path: Path) -> None:
    """Çekmece boşken 3 belge birlikte bırakılır: çekmece +3, TEK Geri Al hepsini geri alır."""
    win, s = _penceret(tmp_path, fazla=3)
    try:
        win.resize(1920, 1080)
        qapp.processEvents()
        d = win.drawer
        assert d.satir_sayisi() == 0
        satirlar = _belge_satirlari(win)[:3]
        assert len(satirlar) == 3
        kimlikler = [it.data(0, ROLE_MATCH) for it in satirlar]
        onceki = _etkin_agac_kimlikleri(win)

        md = _paket(win, satirlar)
        hedef, nokta = _hedef_bul(d, d.bos_mesaj)
        assert hedef is not None, "KUSUR-31: çekmece boşken bırakma hedefi yok"
        _giris(hedef, nokta, md)
        _hareket(hedef, nokta, md)
        birakma = _birak(hedef, nokta, md)
        assert birakma.isAccepted()
        assert len(_cekmece_kimlikleri(win)) == 3, "üç belge de çekmeceye gelmeli"
        assert not (set(kimlikler) & _etkin_agac_kimlikleri(win)), "üçü de ağaçtan çıkmalı"

        QTest.mouseClick(d.undo_btn, Qt.MouseButton.LeftButton)
        qapp.processEvents()
        assert _etkin_agac_kimlikleri(win) == onceki, "tek Geri Al üçünü de geri koymalı"
        assert _cekmece_kimlikleri(win) == set(), "çekmece yine boş olmalı"
    finally:
        win.close()


def test_baslik_uzerine_birakma_ve_ayrilinca_temizlenir(qapp, tmp_path: Path) -> None:
    """Çekmecenin başlığı da hedeftir; sürükleme ayrılınca durum değişmez, ipucu silinir."""
    win, s = _penceret(tmp_path)
    try:
        win.resize(1280, 720)
        qapp.processEvents()
        d = win.drawer
        satir = _belge_satirlari(win)[0]
        mid = satir.data(0, ROLE_MATCH)
        md = _paket(win, [satir])

        hedef, nokta = _hedef_bul(d, d.toggle)
        assert hedef is not None, "çekmece başlığı da bırakma hedefi olmalı"
        _giris(hedef, nokta, md)
        assert BIRAK_IPUCU in d.bos_mesaj.text()
        QApplication.sendEvent(hedef, QDragLeaveEvent())
        qapp.processEvents()
        assert bool(d.property("birakma")) is False, "ayrılınca vurgu kalkmalı"
        assert d.bos_mesaj.text() == BOS_MESAJ, "ayrılınca ipucu silinmeli"
        assert s.engine.match_by_id(mid).status != MatchStatus.USER_REJECTED, \
            "ayrılan sürükleme durumu değiştirmemeli"
    finally:
        win.close()
