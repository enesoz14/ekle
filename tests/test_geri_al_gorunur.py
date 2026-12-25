"""SIRA3H H1 — Bırakma sonrası "Geri Al" düğmesi görünür ve çalışır (3.B(c)).

Kullanıcı gerçek denemede çekmeceden ağaca sürükledikten sonra Geri Al düğmesini görmedi.
Bu dosya olayı GERÇEK yoldan yeniden üretir: `MainWindow` (show() edilmiş), yapay dava,
çekmece ağacının ürettiği MIME paketi ağacın viewport'una `DragEnter` → `DragMove` → `Drop`
olarak GÖNDERİLİR (`QAbstractScrollArea.viewportEvent` → `MatchTree.dropEvent`); iç fonksiyon
doğrudan çağrılmaz. `itemAt` da sabitlenmez: hedef satır gerçekten kaydırılıp imleç koordinatı
`visualItemRect` ile hesaplanır.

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
from PyQt6.QtWidgets import QApplication  # noqa: E402

from src.models.schemas import SessionStage  # noqa: E402
from src.session import CaseSession  # noqa: E402
from src.ui.widgets.drawer import C_NAME as D_NAME, ROLE_SRC  # noqa: E402
from src.ui.widgets.match_tree import ROLE_ANNEX  # noqa: E402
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


def _hedef_satir_ve_ek(win):
    for i in range(win.tree.topLevelItemCount()):
        it = win.tree.topLevelItem(i)
        n = it.data(0, ROLE_ANNEX)
        if n is not None and it.childCount():
            return it, int(n)
    raise AssertionError("ağaçta belge içeren ek grubu bulunmalı")


def _birak(win, satirlar) -> tuple[int, int]:
    """Çekmece satırlarını ağaçtaki hedef eke GERÇEK olay yolundan bırakır.

    Olaylar ağacın viewport'una gönderilir: `QAbstractScrollArea.viewportEvent` → `dropEvent`.
    İmleç koordinatı hedef satırın GERÇEK dikdörtgeninden hesaplanır (itemAt sabitlenmez).
    Dönen: (hedef ek numarası, bırakılan belge sayısı).
    """
    hedef_oge, ek = _hedef_satir_ve_ek(win)
    win.tree.scrollToItem(hedef_oge)
    QApplication.processEvents()
    r = win.tree.visualItemRect(hedef_oge)
    assert r.isValid() and r.height() > 0, "hedef ek satırı görünür olmalı"
    nokta = QPointF(QPoint(r.center()))
    md = win.drawer.tree.mimeData(satirlar)
    vp = win.tree.viewport()
    QApplication.sendEvent(vp, QDragEnterEvent(nokta.toPoint(), Qt.DropAction.CopyAction, md,
                                               Qt.MouseButton.LeftButton,
                                               Qt.KeyboardModifier.NoModifier))
    QApplication.sendEvent(vp, QDragMoveEvent(nokta.toPoint(), Qt.DropAction.CopyAction, md,
                                              Qt.MouseButton.LeftButton,
                                              Qt.KeyboardModifier.NoModifier))
    olay = QDropEvent(nokta, Qt.DropAction.CopyAction, md,
                      Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(vp, olay)
    QApplication.processEvents()
    assert olay.isAccepted(), "geçerli hedefe bırakma kabul edilmeli"
    return ek, len(satirlar)


def _geri_al_dugmesi(win):
    """SIRA3I I2: TEK “Geri Al” — son değişikliğin ETKİ BÖLGESİNDEKİ düğme (yoksa None)."""
    for btn in (win.tree_undo_btn, win.drawer.undo_btn):
        if btn.isVisible():
            return btn
    return None


def _dugme_pencere_icinde(win) -> tuple[bool, str]:
    """Etki bölgesindeki Geri Al düğmesi görünür ve görünür dikdörtgeni pencere içinde mi?"""
    btn = _geri_al_dugmesi(win)
    if btn is None:
        return False, "hiçbir bölgede Geri Al görünmüyor"
    if not btn.isVisible() or btn.visibleRegion().isEmpty():
        return False, f"düğme görünmüyor (isVisible={btn.isVisible()})"
    sol_ust = btn.mapTo(win, QPoint(0, 0))
    dikdortgen = btn.rect().translated(sol_ust)
    if not win.rect().contains(dikdortgen):
        return False, (f"düğme dikdörtgeni pencere dışında: {dikdortgen.getRect()} "
                       f"pencere {win.rect().getRect()}")
    return True, f"düğme {dikdortgen.getRect()}"


def _cekmece_kimlikleri(win) -> set[str]:
    out = set()
    dt = win.drawer.tree
    for i in range(dt.topLevelItemCount()):
        top = dt.topLevelItem(i)
        for it in [top] + [top.child(j) for j in range(top.childCount())]:
            src = it.data(D_NAME, ROLE_SRC)
            if src:
                out.add(src[0])
    return out


def test_tekli_birakma_sonrasi_geri_al_gorunur_ve_pencere_icinde(qapp, tmp_path: Path) -> None:
    """1280×720: tekli bırakma sonrası düğme görünür, pencere içinde ve tek adımda geri alır."""
    win, s = _pencere(tmp_path)
    try:
        win.resize(1280, 720)
        qapp.processEvents()
        assert _geri_al_dugmesi(win) is None, "başlangıçta Geri Al gizli olmalı"

        satir = win.drawer.tree.topLevelItem(0)
        doc_id = satir.data(D_NAME, ROLE_SRC)[0]
        ek, _n = _birak(win, [satir])
        qapp.processEvents()

        gorunur, neden = _dugme_pencere_icinde(win)
        assert gorunur, f"bırakma sonrası Geri Al görünmeli: {neden}"
        btn = _geri_al_dugmesi(win)
        assert btn is not None and btn.isEnabled(), "bırakma sonrası Geri Al etkin olmalı"
        assert "Geri Al" in btn.text()
        assert doc_id not in _cekmece_kimlikleri(win), "belge çekmeceden düşmeli"
        assert any(m.document_id == doc_id and m.annex_number == ek
                   for m in s.engine.matching.matches), "belge hedef eke atanmalı"

        QTest.mouseClick(btn, Qt.MouseButton.LeftButton)
        qapp.processEvents()
        assert not any(m.document_id == doc_id and m.annex_number == ek
                       for m in s.engine.matching.matches), "tek tıkla geri alınmalı"
        assert doc_id in _cekmece_kimlikleri(win), "belge çekmeceye dönmeli"
        assert _geri_al_dugmesi(win) is None, "yığın boşalınca düğme gizlenmeli"
    finally:
        win.close()


def test_uclu_coklu_birakma_sonrasi_geri_al_gorunur(qapp, tmp_path: Path) -> None:
    """3 belge birlikte bırakılır: düğme görünür; tek tıkla üçü birden geri döner."""
    win, s = _pencere(tmp_path, fazla=3)
    try:
        win.resize(1280, 720)
        qapp.processEvents()
        dt = win.drawer.tree
        assert dt.topLevelItemCount() >= 3, "çekmecede en az 3 satır olmalı"
        satirlar = [dt.topLevelItem(i) for i in range(3)]
        # çoklu seçim: kullanıcı gibi Ctrl ile satırları seç
        dt.clearSelection()
        dt.setCurrentItem(satirlar[0])
        for it in satirlar[1:]:
            it.setSelected(True)
        kimlikler = {it.data(D_NAME, ROLE_SRC)[0] for it in satirlar}
        ek, _n = _birak(win, satirlar)
        qapp.processEvents()

        gorunur, neden = _dugme_pencere_icinde(win)
        assert gorunur, f"çoklu bırakma sonrası Geri Al görünmeli: {neden}"
        assert "Geri Al" in win.top_status.text(), "durum çubuğu ipucu vermeli"
        assert kimlikler <= {m.document_id for m in s.engine.matching.matches}, "üçü de eklenmeli"

        QTest.mouseClick(win.tree_undo_btn, Qt.MouseButton.LeftButton)
        qapp.processEvents()
        assert not (kimlikler & {m.document_id for m in s.engine.matching.matches}), \
            "tek Geri Al üçünü birden geri almalı"
        assert kimlikler <= _cekmece_kimlikleri(win), "üçü de çekmeceye dönmeli"
    finally:
        win.close()


def test_birakma_sonrasi_ctrl_z_geri_alir(qapp, tmp_path: Path) -> None:
    """Ctrl+Z klavyeden çalışır: düğme görünmese bile son bırakma geri alınır."""
    win, s = _pencere(tmp_path)
    try:
        win.resize(1280, 720)
        qapp.processEvents()
        satir = win.drawer.tree.topLevelItem(0)
        doc_id = satir.data(D_NAME, ROLE_SRC)[0]
        ek, _n = _birak(win, [satir])
        qapp.processEvents()
        assert win.tree_undo_btn.isVisible(), "ölçüm için düğme görünür olmalı"

        win.activateWindow()
        win.tree.setFocus()
        qapp.processEvents()
        QTest.keyClick(win, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        qapp.processEvents()
        assert not any(m.document_id == doc_id and m.annex_number == ek
                       for m in s.engine.matching.matches), "Ctrl+Z bırakmayı geri almalı"
    finally:
        win.close()


@pytest.mark.parametrize("en,boy", [(1180, 720), (1280, 720), (1366, 768)])
def test_geri_al_ipucu_uzun_durum_metninde_de_gorunur(qapp, tmp_path: Path, en: int, boy: int) -> None:
    """Uzun durum çubuğu metni düğmeyi pencere dışına itmemeli (dar pencereler)."""
    win, _s = _pencere(tmp_path)
    try:
        win.resize(en, boy)
        qapp.processEvents()
        satir = win.drawer.tree.topLevelItem(0)
        _birak(win, [satir])
        qapp.processEvents()
        win.top_status.setText("x" * 400)     # en kötü durum: çok uzun ileti
        qapp.processEvents()
        gorunur, neden = _dugme_pencere_icinde(win)
        assert gorunur, f"uzun iletide de Geri Al görünmeli: {neden}"
    finally:
        win.close()


# ------------------- H1 (SIRA3H): düğme İŞLEMİN YAPILDIĞI YERDE de görünmeli
def _dugme_bolge_icinde(win, btn, bolge) -> tuple[bool, str]:
    """Düğme görünür mü ve görünür dikdörtgeni verilen bölgenin (kart/çekmece) içinde mi?"""
    if not btn.isVisible() or btn.visibleRegion().isEmpty():
        return False, f"{btn.text()!r} görünmüyor (isVisible={btn.isVisible()})"
    sol_ust = btn.mapTo(win, QPoint(0, 0))
    r = btn.rect().translated(sol_ust)
    b = bolge.rect().translated(bolge.mapTo(win, QPoint(0, 0)))
    if not b.contains(r):
        return False, f"düğme {r.getRect()} bölge {b.getRect()} içinde değil"
    return True, f"düğme {r.getRect()}"


def test_tekli_birakma_sonrasi_geri_al_islem_bolgesinde(qapp, tmp_path: Path) -> None:
    """KULLANICI BULGUSU (02.11) + SIRA3I I2 (03.11): düğme İŞLEMİN YAPILDIĞI YERDE.

    Çekmeceden ağaca bırakma AĞACI etkiler: "Geri Al" yalnız ağaç kartı başlığında görünür
    (en çok bir düğme); tıklayınca tek adımda geri alır, yığın boşalınca gizlenir.
    """
    win, s = _pencere(tmp_path)
    try:
        win.resize(1280, 720)
        qapp.processEvents()
        satir = win.drawer.tree.topLevelItem(0)
        doc_id = satir.data(D_NAME, ROLE_SRC)[0]
        ek, _n = _birak(win, [satir])
        qapp.processEvents()

        # (1) ağaç kartındaki düğme: ağacın hemen üstünde, işlem bölgesinde
        ok, neden = _dugme_bolge_icinde(win, win.tree_undo_btn, win.tree_card)
        assert ok, f"ağaç kartındaki Geri Al görünmeli: {neden}"
        assert "geri al" in win.tree_undo_btn.text().lower()
        btn_ust = win.tree_undo_btn.mapTo(win, QPoint(0, 0)).y()
        agac_ust = win.tree.mapTo(win, QPoint(0, 0)).y()
        assert btn_ust < agac_ust, "düğme ağacın (bırakma yerinin) üstünde olmalı"
        assert win.tree_undo_hint.isVisible() and win.tree_undo_hint.text().strip(), \
            "son işlem durumu da aynı bölgede yazmalı"

        # (2) SIRA3I I2: aynı anda YALNIZ bir bölgede; çekmece başlığındaki düğme gizli
        assert win.drawer.undo_btn.isVisible() is False, \
            "ağacı etkileyen işlemde çekmecedeki Geri Al görünmemeli"

        # (3) tıklama tek adımda geri alır
        QTest.mouseClick(win.tree_undo_btn, Qt.MouseButton.LeftButton)
        qapp.processEvents()
        assert not any(m.document_id == doc_id and m.annex_number == ek
                       for m in s.engine.matching.matches), "tek tıkla geri alınmalı"
        assert doc_id in _cekmece_kimlikleri(win), "belge çekmeceye dönmeli"
        assert win.tree_undo_btn.isVisible() is False, "yığın boşalınca ağaçtaki düğme gizlenmeli"
        assert win.drawer.undo_btn.isVisible() is False, "yığın boşalınca çekmecedeki düğme gizlenmeli"
        assert win.tree_undo_hint.isVisible() is False, "durum etiketi de gizlenmeli"
    finally:
        win.close()


def test_uclu_birakma_sonrasi_tek_bolgede_gorunur(qapp, tmp_path: Path) -> None:
    """3 belge birlikte bırakılınca TEK düğme (ağaç kartı başlığında) görünür ve tek adım geri alır."""
    win, s = _pencere(tmp_path, fazla=3)
    try:
        win.resize(1280, 720)
        qapp.processEvents()
        dt = win.drawer.tree
        assert dt.topLevelItemCount() >= 3
        satirlar = [dt.topLevelItem(i) for i in range(3)]
        dt.clearSelection()
        dt.setCurrentItem(satirlar[0])
        for it in satirlar[1:]:
            it.setSelected(True)
        kimlikler = {it.data(D_NAME, ROLE_SRC)[0] for it in satirlar}
        _ek, _n = _birak(win, satirlar)
        qapp.processEvents()

        ok, neden = _dugme_bolge_icinde(win, win.tree_undo_btn, win.tree_card)
        assert ok, f"çoklu bırakma sonrası ağaç kartındaki düğme görünmeli: {neden}"
        assert win.drawer.undo_btn.isVisible() is False, "aynı anda tek Geri Al görünür"

        QTest.mouseClick(win.tree_undo_btn, Qt.MouseButton.LeftButton)
        qapp.processEvents()
        assert not (kimlikler & {m.document_id for m in s.engine.matching.matches}), \
            "ağaç kartındaki düğme üçünü birden geri almalı"
        assert kimlikler <= _cekmece_kimlikleri(win)
    finally:
        win.close()
