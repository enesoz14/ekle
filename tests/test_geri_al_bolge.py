"""SIRA3I I2 — Tek, BAĞLAMA DUYARLI "Geri Al" + KUSUR-29 (durum çubuğu iletisi).

Kullanıcı isteği (03.11.2026): pencerenin en sağ üstündeki "Geri Al" düğmesi kalkar; Geri Al
yalnız SON DEĞİŞİKLİĞİN ETKİ BÖLGESİNDE görünür (aynı anda en çok bir tane):

* ağaç içi değişiklik (belgeler arası taşıma, sıralama, çekmeceden ağaca bırakma) → ağaç kartı
  başlığındaki düğme görünür,
* ağaçtan çekmeceye bırakma → çekmece başlığındaki düğme görünür,
* Geri Al'a basılınca bölge yığının YENİ üstüne göre belirlenir; yığın boşalınca hiçbiri görünmez.

KUSUR-29: Geri Al sonrası yeni bir bırakma yapılırsa durum çubuğu "... geri alındı." iletisinde
kalmaz, yeni işlemi anlatır.

Olaylar GERÇEK yoldan geçer: `MainWindow` (show() edilmiş, 1280×720, yapay dava), ağacın/çekmecenin
KENDİ sürükleme paketleri (`surukleme_paketi`, `mimeData`) viewport'lara `DragEnter` → `DragMove` →
`Drop` olarak GÖNDERİLİR; iç işleyiciler (`drop_matches`, `remove_matches`, `undo_replace`) doğrudan
çağrılmaz. Geri Al düğmelerine QTest fare tıklaması yapılır.

Offscreen; Ollama/Tesseract gerekmez (`use_llm=False, ocr=False`).
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PyQt6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication, QPushButton  # noqa: E402

from src.models.schemas import MatchStatus, SessionStage  # noqa: E402
from src.session import CaseSession  # noqa: E402
from src.ui.widgets.drawer import C_NAME as D_NAME, ROLE_SRC  # noqa: E402
from src.ui.widgets.match_tree import C_NAME, ROLE_ANNEX, ROLE_MATCH  # noqa: E402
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
    win.resize(1280, 720)
    win.show()
    win.refresh_all()
    QApplication.processEvents()
    return win, s


# ------------------------------------------------------------------ yardımcılar
def _ek_grubu(tree, ek: int):
    """Verilen ek numarasının başlık satırı."""
    for i in range(tree.topLevelItemCount()):
        it = tree.topLevelItem(i)
        if int(it.data(C_NAME, ROLE_ANNEX) or 0) == int(ek):
            return it
    raise AssertionError(f"EK-{ek} başlık satırı bulunmalı")


def _belge_satirlari(win) -> list:
    """Ağaçtaki BELGE satırları (eşleşme kimliği taşıyan çocuk satırlar)."""
    out = []
    for i in range(win.tree.topLevelItemCount()):
        top = win.tree.topLevelItem(i)
        for j in range(top.childCount()):
            it = top.child(j)
            if it.data(C_NAME, ROLE_MATCH):
                out.append(it)
    return out


def _merkez(tree, oge) -> QPointF:
    tree.scrollToItem(oge)
    QApplication.processEvents()
    r = tree.visualItemRect(oge)
    assert r.isValid() and r.height() > 0, "satır görünür olmalı"
    return QPointF(r.center())


def _agaca_birak(win, md, hedef_oge) -> QDropEvent:
    """Verilen paketi ağaçtaki hedef satıra GERÇEK olay yolundan bırakır."""
    vp = win.tree.viewport()
    nokta = _merkez(win.tree, hedef_oge).toPoint()
    QApplication.sendEvent(vp, QDragEnterEvent(nokta, Qt.DropAction.MoveAction, md,
                                              Qt.MouseButton.LeftButton,
                                              Qt.KeyboardModifier.NoModifier))
    QApplication.sendEvent(vp, QDragMoveEvent(nokta, Qt.DropAction.MoveAction, md,
                                             Qt.MouseButton.LeftButton,
                                             Qt.KeyboardModifier.NoModifier))
    olay = QDropEvent(QPointF(nokta), Qt.DropAction.MoveAction, md,
                      Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(vp, olay)
    QApplication.processEvents()
    QApplication.processEvents()      # bırakma işi QTimer.singleShot(0) ile biter
    return olay


def _cekmeceden_birak(win, satirlar, ek: int) -> QDropEvent:
    """Çekmece satırlarını verilen eke GERÇEK olay yolundan bırakır."""
    md = win.drawer.tree.mimeData(satirlar)
    return _agaca_birak(win, md, _ek_grubu(win.tree, ek))


def _cekmeceye_birak(win, satirlar) -> QDropEvent:
    """Ağaç satırlarını çekmeceye GERÇEK olay yolundan bırakır."""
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
    QApplication.processEvents()
    return olay


def _beklenen_bolge(win) -> str:
    """KURAL: bölge yığının en üstündeki adımın etki bölgesinden türetilir ('' = yığın boş)."""
    if not win.ctl.can_undo:
        return ""
    return str(win.ctl.last_undo_bolge)


def _gorunen_geri_al(win) -> list[str]:
    """Görünen Geri Al bölgeleri: ['agac'] / ['cekmece'] / [] (en çok bir tane)."""
    out: list[str] = []
    if win.tree_undo_btn.isVisible():
        out.append("agac")
    if win.drawer.undo_btn.isVisible():
        out.append("cekmece")
    return out


def _cekmece_satirlari(win) -> list:
    dt = win.drawer.tree
    out = []
    for i in range(dt.topLevelItemCount()):
        top = dt.topLevelItem(i)
        for it in [top] + [top.child(j) for j in range(top.childCount())]:
            if it.data(D_NAME, ROLE_SRC):
                out.append(it)
    return out


def _agac_kimlikleri(win) -> set[str]:
    """Ağaçtaki ETKİN (reddedilmemiş) eşleşme kimlikleri."""
    out: set[str] = set()
    for it in _belge_satirlari(win):
        mid = it.data(C_NAME, ROLE_MATCH)
        m = win.ctl.match_by_id(mid)
        if m is None or m.status != MatchStatus.USER_REJECTED:
            out.add(mid)
    return out


def _cekmece_kimlikleri(win) -> set[str]:
    return {it.data(D_NAME, ROLE_SRC)[0] for it in _cekmece_satirlari(win)}


# ------------------------------------------------- 1) tek düğme, en sağ üstte değil
def test_ust_sag_geri_al_dugmesi_yok(qapp, tmp_path: Path) -> None:
    """Pencerenin en sağ üstündeki Geri Al KALDIRILDI: yalnız iki bölge düğmesi var, ikisi gizli."""
    win, _s = _pencere(tmp_path)
    try:
        dugmeler = [b for b in win.findChildren(QPushButton) if "Geri Al" in b.text()]
        kimlikler = {id(b) for b in dugmeler}
        assert kimlikler == {id(win.tree_undo_btn), id(win.drawer.undo_btn)}, \
            f"yalnız ağaç kartı ve çekmece başlığında Geri Al olmalı; bulunanlar: {[b.text() for b in dugmeler]}"
        assert not hasattr(win, "undo_btn"), "üst çubuktaki Geri Al düğmesi tamamen kalkmalı"
        assert _gorunen_geri_al(win) == [], "başlangıçta hiçbir bölgede Geri Al görünmemeli"
    finally:
        win.close()


# ------------------------------------ 2) çekmeceden ağaca bırakma → bölge AĞAÇ
def test_cekmeceden_agaca_birakma_agac_bolgesinde(qapp, tmp_path: Path) -> None:
    win, s = _pencere(tmp_path)
    try:
        satir = _cekmece_satirlari(win)[0]
        doc_id = satir.data(D_NAME, ROLE_SRC)[0]
        ek = 1
        olay = _cekmeceden_birak(win, [satir], ek)
        assert olay.isAccepted(), "geçerli hedefe bırakma kabul edilmeli"
        assert any(m.document_id == doc_id and m.annex_number == ek
                   for m in s.engine.matching.matches), "belge hedef eke atanmalı"

        assert _beklenen_bolge(win) == "agac"
        assert _gorunen_geri_al(win) == ["agac"], "yorum: yalnız ağaç kartında Geri Al görünmeli"
        assert win.tree_undo_hint.isVisible() and win.tree_undo_hint.text().strip()

        QTest.mouseClick(win.tree_undo_btn, Qt.MouseButton.LeftButton)
        QApplication.processEvents()
        assert not any(m.document_id == doc_id and m.annex_number == ek
                       for m in s.engine.matching.matches), "tek tıkla geri alınmalı"
        assert doc_id in _cekmece_kimlikleri(win), "belge çekmeceye dönmeli"
        assert _gorunen_geri_al(win) == [], "yığın boşalınca hiçbir düğme görünmemeli"
    finally:
        win.close()


# -------------------------------------- 3) ağaç içi taşıma → bölge AĞAÇ
def test_agac_ici_tasima_agac_bolgesinde(qapp, tmp_path: Path) -> None:
    win, s = _pencere(tmp_path)
    try:
        satir = _belge_satirlari(win)[0]
        mid = satir.data(C_NAME, ROLE_MATCH)
        eski = s.engine.match_by_id(mid).annex_number
        hedef = next(n for n in (1, 2, 3) if n != eski)

        win.tree.setCurrentItem(satir)
        QApplication.processEvents()
        md = win.tree.surukleme_paketi([satir])
        assert md is not None
        _agaca_birak(win, md, _ek_grubu(win.tree, hedef))

        assert s.engine.match_by_id(mid).annex_number == hedef, "belge hedef eke taşınmalı"
        assert _beklenen_bolge(win) == "agac"
        assert _gorunen_geri_al(win) == ["agac"], "ağaç içi taşımada Geri Al ağaç kartında"

        QTest.mouseClick(win.tree_undo_btn, Qt.MouseButton.LeftButton)
        QApplication.processEvents()
        assert s.engine.match_by_id(mid).annex_number == eski, "taşıma geri alınmalı"
        assert _gorunen_geri_al(win) == []
    finally:
        win.close()


# ------------------------------- 4) ağaçtan çekmeceye bırakma → bölge ÇEKMECE
def test_agactan_cekmeceye_birakma_cekmece_bolgesinde(qapp, tmp_path: Path) -> None:
    win, s = _pencere(tmp_path)
    try:
        satir = _belge_satirlari(win)[0]
        mid = satir.data(C_NAME, ROLE_MATCH)
        doc_id = s.engine.match_by_id(mid).document_id

        olay = _cekmeceye_birak(win, [satir])
        assert olay.isAccepted(), "çekmece belge paketini kabul etmeli"
        assert mid not in _agac_kimlikleri(win), "eşleşme ağaçtan düşmeli"
        assert doc_id in _cekmece_kimlikleri(win), "belge çekmeceye dönmeli"

        assert _beklenen_bolge(win) == "cekmece"
        assert _gorunen_geri_al(win) == ["cekmece"], "yorum: yalnız çekmecede Geri Al görünmeli"

        QTest.mouseClick(win.drawer.undo_btn, Qt.MouseButton.LeftButton)
        QApplication.processEvents()
        assert mid in _agac_kimlikleri(win), "Geri Al belgeyi eke geri koymalı"
        assert doc_id not in _cekmece_kimlikleri(win)
        assert _gorunen_geri_al(win) == []
    finally:
        win.close()


# ------------------- 5) Geri Al sonrası bölge yeni yığın üstüne göre belirlenir
def test_geri_al_sonrasi_bolge_guncellenir(qapp, tmp_path: Path) -> None:
    """İki işlem: (1) çekmece→ağaç, (2) ağaç→çekmece. Geri Al'lar bölgeyi sırayla geri izler."""
    win, s = _pencere(tmp_path)
    try:
        derinlik = len(s.engine._undo_stack)

        _cekmeceden_birak(win, [_cekmece_satirlari(win)[0]], 1)      # (1) bölge: ağaç
        assert _gorunen_geri_al(win) == ["agac"]

        _cekmeceye_birak(win, [_belge_satirlari(win)[0]])             # (2) bölge: çekmece
        assert _gorunen_geri_al(win) == ["cekmece"], "son işlem çekmeceyi etkiledi"
        assert len(s.engine._undo_stack) == derinlik + 2

        QTest.mouseClick(win.drawer.undo_btn, Qt.MouseButton.LeftButton)
        QApplication.processEvents()
        assert _gorunen_geri_al(win) == ["agac"], \
            "Geri Al sonrası bölge yığının yeni üstüne göre (ağaç) belirlenmeli"

        QTest.mouseClick(win.tree_undo_btn, Qt.MouseButton.LeftButton)
        QApplication.processEvents()
        assert _gorunen_geri_al(win) == [], "yığın boşalınca hiçbiri görünmez"
        assert len(s.engine._undo_stack) == derinlik
    finally:
        win.close()


# ------------------------------------- 6) KUSUR-29: yeni işlem iletisi tazelenir
def test_geri_al_sonrasi_yeni_birakma_durum_cubugunu_tazeler(qapp, tmp_path: Path) -> None:
    """EK-2, EK-3 bırak → Geri Al → EK-1 bırak: durum çubuğu EK-1'i anlatmalı."""
    win, _s = _pencere(tmp_path, fazla=3)
    try:
        _cekmeceden_birak(win, [_cekmece_satirlari(win)[0]], 2)
        assert "EK-2" in win.top_status.text(), win.top_status.text()
        _cekmeceden_birak(win, [_cekmece_satirlari(win)[0]], 3)
        assert "EK-3" in win.top_status.text(), win.top_status.text()

        QTest.mouseClick(win.tree_undo_btn, Qt.MouseButton.LeftButton)
        QApplication.processEvents()
        assert "geri alındı" in win.top_status.text(), win.top_status.text()

        _cekmeceden_birak(win, [_cekmece_satirlari(win)[0]], 1)
        metin = win.top_status.text()
        assert "geri alındı" not in metin, f"KUSUR-29: ileti eski kaldı: {metin!r}"
        assert "EK-1" in metin, f"yeni işlem anlatılmalı: {metin!r}"
        assert "Geri Al" in metin, f"Geri Al ipucu korunmalı: {metin!r}"
    finally:
        win.close()


# --------------------------------- 7) Ctrl+Z korunur (düğme bölgede olsa da)
def test_ctrl_z_bolge_dugmesinden_bagimsiz_calisir(qapp, tmp_path: Path) -> None:
    win, s = _pencere(tmp_path)
    try:
        satir = _belge_satirlari(win)[0]
        mid = satir.data(C_NAME, ROLE_MATCH)
        _cekmeceye_birak(win, [satir])
        assert mid not in _agac_kimlikleri(win)

        win.activateWindow()
        win.tree.setFocus()
        QApplication.processEvents()
        QTest.keyClick(win, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        QApplication.processEvents()
        assert mid in _agac_kimlikleri(win), "Ctrl+Z son bırakmayı geri almalı"
        assert _gorunen_geri_al(win) == []
    finally:
        win.close()
