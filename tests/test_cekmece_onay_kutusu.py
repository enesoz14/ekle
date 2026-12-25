"""SIRA3H H5 — Çekmecede seçili satırlara sol onay kutucuğu + "N belge seçili" sayacı (3.B(e)).

Kullanıcı isteği: çekmece ağacındaki her satırın EN SOLUNDA bir onay kutusu olsun; seçili
satırlarda işaretli, değilse boş. Kutuya tıklamak satırı seçime ekler/çıkarır (Ctrl+tıklama
gibi); tek doğruluk kaynağı SEÇİM MODELİDİR (kutular seçimden türetilir). Çekmece başlığında
"N belge seçili" sayacı görünür. Çoklu sürükleme paketi yalnız İŞARETLİ satırları taşır.

Bu dosya olayı GERÇEK yoldan ölçer: `MainWindow` (show() edilmiş, 1280×720), yapay dava,
satır/kutu tıklamaları `QTest.mouseClick` ile viewport'a gönderilir; ağaca bırakma
`QDragEnterEvent` → `QDragMoveEvent` → `QDropEvent` olarak gerçek `dropEvent` yolundan geçer.

Offscreen; Ollama/Tesseract gerekmez (`use_llm=False, ocr=False`).
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtCore import QPoint, QPointF, QRect, Qt  # noqa: E402
from PyQt6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication, QStyle, QStyleOptionViewItem  # noqa: E402

from src.models.schemas import SessionStage  # noqa: E402
from src.session import CaseSession  # noqa: E402
from src.ui.widgets.common import unmatched_mime_coz  # noqa: E402
from src.ui.widgets.drawer import C_NAME as D_NAME, ROLE_SRC  # noqa: E402
from src.ui.widgets.match_tree import ROLE_ANNEX  # noqa: E402
from tests._session_yardim import belge_pdf, dava_kur  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _pencere(tmp_path: Path, fazla: int = 3):
    """Ana pencere + eşleştirmesi yapılmış yapay oturum (çekmecede ≥ 4 satır)."""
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
    win.drawer.set_open(True)
    qapp_ = QApplication.instance()
    assert qapp_ is not None
    qapp_.processEvents()
    return win, s


def _satirlar(win) -> list:
    """Çekmecedeki TÜM satırlar (dosya satırları + alt belge satırları), görünüm sırasıyla."""
    out: list = []
    dt = win.drawer.tree
    for i in range(dt.topLevelItemCount()):
        top = dt.topLevelItem(i)
        out.append(top)
        out.extend(top.child(j) for j in range(top.childCount()))
    return out


def _derinlik(item) -> int:
    n, p = 0, item.parent()
    while p is not None:
        n, p = n + 1, p.parent()
    return n


def _icerik_solu(agac, item) -> int:
    """Satırın ilk sütun İÇERİĞİNİN sol kenarı (dal alanı/girinti zaten visualItemRect'te)."""
    return agac.visualItemRect(item).left()


def _kutu_dikdortgeni(agac, item) -> QRect:
    """Qt'nin onay kutusunu (check indicator) çizdiği dikdörtgen — viewport koordinatı."""
    r = agac.visualItemRect(item)
    opt = QStyleOptionViewItem()
    opt.initFrom(agac)
    opt.rect = QRect(r.left(), r.top(), max(r.width(), 40), r.height())
    opt.features |= QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator
    opt.checkState = item.checkState(0)
    return agac.style().subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator, opt, agac)


def _kutu_tikla(agac, item) -> QPoint:
    """Onay kutusunun ortasına GERÇEK fare tıklaması gönderir."""
    agac.scrollToItem(item)
    QApplication.processEvents()
    kutu = _kutu_dikdortgeni(agac, item)
    merkez = kutu.center()
    QTest.mouseClick(agac.viewport(), Qt.MouseButton.LeftButton,
                     Qt.KeyboardModifier.NoModifier, merkez)
    QApplication.processEvents()
    return merkez


def _satir_tikla(agac, item, mod=Qt.KeyboardModifier.NoModifier) -> None:
    """Satır METNİNE gerçek fare tıklaması (kutuya değil): seçim değişsin."""
    agac.scrollToItem(item)
    QApplication.processEvents()
    r = agac.visualItemRect(item)
    nokta = QPoint(_icerik_solu(agac, item) + 70, r.center().y())
    QTest.mouseClick(agac.viewport(), Qt.MouseButton.LeftButton, mod, nokta)
    QApplication.processEvents()


def _hedef_ek(win):
    for i in range(win.tree.topLevelItemCount()):
        it = win.tree.topLevelItem(i)
        n = it.data(0, ROLE_ANNEX)
        if n is not None and it.childCount():
            return it, int(n)
    raise AssertionError("ağaçta belge içeren ek grubu bulunmalı")


def _agaca_birak(win, satirlar) -> int:
    """Çekmece satırlarını ağaçtaki hedef eke GERÇEK olay yolundan bırakır (dropEvent)."""
    hedef, ek = _hedef_ek(win)
    win.tree.scrollToItem(hedef)
    QApplication.processEvents()
    r = win.tree.visualItemRect(hedef)
    assert r.isValid() and r.height() > 0, "hedef ek satırı görünür olmalı"
    nokta = QPoint(r.center().x(), r.center().y())
    md = win.drawer.tree.mimeData(satirlar)
    vp = win.tree.viewport()
    QApplication.sendEvent(vp, QDragEnterEvent(nokta, Qt.DropAction.CopyAction, md,
                                               Qt.MouseButton.LeftButton,
                                               Qt.KeyboardModifier.NoModifier))
    QApplication.sendEvent(vp, QDragMoveEvent(nokta, Qt.DropAction.CopyAction, md,
                                              Qt.MouseButton.LeftButton,
                                              Qt.KeyboardModifier.NoModifier))
    olay = QDropEvent(QPointF(nokta), Qt.DropAction.CopyAction, md,
                      Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(vp, olay)
    QApplication.processEvents()
    assert olay.isAccepted(), "geçerli hedefe bırakma kabul edilmeli"
    return ek


# --------------------------------------------------------------------------- testler
def test_her_satirda_solda_onay_kutusu_var_ve_bos(qapp, tmp_path: Path) -> None:
    """Her satırda (dosya + alt belge) sol onay kutusu var, başlangıçta boş ve ekranda."""
    win, _s = _pencere(tmp_path)
    try:
        dt = win.drawer.tree
        satirlar = _satirlar(win)
        assert len(satirlar) >= 4, f"ölçüm için çekmecede ≥ 4 satır olmalı (var: {len(satirlar)})"
        assert win.drawer.secim_label.isVisible() is False, "başlangıçta sayaç gizli olmalı"
        assert dt.horizontalScrollBar().isVisible() is False, "yatay kaydırma çubuğu çıkmamalı"

        for it in satirlar:
            assert it.flags() & Qt.ItemFlag.ItemIsUserCheckable, \
                f"satır onay kutusu taşımalı: {it.text(0)!r}"
            assert it.checkState(0) == Qt.CheckState.Unchecked, \
                f"seçili olmayan satırın kutusu boş olmalı: {it.text(0)!r}"
            dt.scrollToItem(it)
            qapp.processEvents()
            kutu = _kutu_dikdortgeni(dt, it)
            r = dt.visualItemRect(it)
            assert kutu.width() >= 10 and kutu.height() >= 10, f"kutu çok küçük: {kutu.getRect()}"
            assert r.left() <= kutu.left() <= _icerik_solu(dt, it) + 8, \
                f"kutu satırın EN SOLUNDA değil: kutu {kutu.getRect()} satır {r.getRect()}"
            assert dt.viewport().rect().contains(kutu), "kutu görünür alanın içinde olmalı"

        # kutu GERÇEKTEN çiziliyor mu? (satır zemini beyaz; kutunun kenari/yüzeyi koyu pikseller)
        ilk = satirlar[0]
        dt.scrollToItem(ilk)
        qapp.processEvents()
        kutu = _kutu_dikdortgeni(dt, ilk).intersected(dt.viewport().rect())
        img = dt.viewport().grab().toImage()
        koyu = 0
        for y in range(max(kutu.top(), 0), min(kutu.bottom() + 1, img.height())):
            for x in range(max(kutu.left(), 0), min(kutu.right() + 1, img.width())):
                c = img.pixelColor(x, y)
                # boş kutunun çerçevesi açık gri (≈ 200 parlaklık); satır zemini beyaz (255)
                if (c.red() + c.green() + c.blue()) / 3 < 245:
                    koyu += 1
        assert koyu >= 6, f"onay kutusu çizilmemiş görünüyor (kutu pikseli: {koyu})"
    finally:
        win.close()


def test_kutu_tiklamasi_secimi_degistirir_ve_sayac_gunceller(qapp, tmp_path: Path) -> None:
    """Kutuya tıklamak satırı seçime ekler/çıkarır; sayaç ve kutu işareti eşzamanlı."""
    win, _s = _pencere(tmp_path)
    try:
        dt = win.drawer.tree
        satirlar = _satirlar(win)
        a, b = satirlar[0], satirlar[1]

        _kutu_tikla(dt, a)
        assert a.checkState(0) == Qt.CheckState.Checked, "kutu tıklanınca işaretlenmeli"
        assert a.isSelected(), "kutu tıklaması satırı seçime EKLEMELİ (Ctrl+tıklama gibi)"
        assert win.drawer.secim_label.isVisible(), "seçim varken sayaç görünmeli"
        assert win.drawer.secim_label.text() == "1 belge seçili"

        _kutu_tikla(dt, b)
        assert b.isSelected() and b.checkState(0) == Qt.CheckState.Checked
        assert a.isSelected(), "ikinci kutu birinci satırın seçimini bozmamalı"
        assert win.drawer.secim_label.text() == "2 belge seçili"

        _kutu_tikla(dt, a)                                  # aynı kutuya ikinci tıklama
        assert not a.isSelected(), "kutu tıklaması satırı seçimden ÇIKARMALI"
        assert a.checkState(0) == Qt.CheckState.Unchecked
        assert b.isSelected() and b.checkState(0) == Qt.CheckState.Checked
        assert win.drawer.secim_label.text() == "1 belge seçili"

        dt.clearSelection()
        qapp.processEvents()
        assert all(it.checkState(0) == Qt.CheckState.Unchecked for it in _satirlar(win)), \
            "seçim temizlenince bütün kutular boşalmalı"
        assert win.drawer.secim_label.isVisible() is False, "seçim yoksa sayaç gizlenmeli"
    finally:
        win.close()


def test_ctrl_ve_shift_seciminde_kutular_isaretlenir(qapp, tmp_path: Path) -> None:
    """Ctrl/Shift ile çoklu seçimde kutular işaretlenir; sayaç seçili satır sayısını verir."""
    win, _s = _pencere(tmp_path)
    try:
        dt = win.drawer.tree
        satirlar = _satirlar(win)
        a, b, c = satirlar[0], satirlar[1], satirlar[2]

        _satir_tikla(dt, a)                                 # normal tıklama: tek seçim
        assert a.isSelected() and a.checkState(0) == Qt.CheckState.Checked
        assert win.drawer.secim_label.text() == "1 belge seçili"

        _satir_tikla(dt, c, Qt.KeyboardModifier.ControlModifier)   # Ctrl+tıklama: ekle
        assert a.isSelected() and c.isSelected(), "Ctrl+tıklama seçime eklemeli"
        assert a.checkState(0) == Qt.CheckState.Checked and c.checkState(0) == Qt.CheckState.Checked
        assert win.drawer.secim_label.text() == "2 belge seçili"

        _satir_tikla(dt, b, Qt.KeyboardModifier.ShiftModifier)     # Shift+tıklama: aralık
        secili = dt.selectedItems()
        assert b.isSelected(), "Shift+tıklama aralığı seçmeli"
        assert win.drawer.secim_label.text() == f"{len(secili)} belge seçili", \
            f"sayaç seçili satır sayısıyla uyuşmalı (seçili: {len(secili)})"
        for it in _satirlar(win):
            beklenen = Qt.CheckState.Checked if it.isSelected() else Qt.CheckState.Unchecked
            assert it.checkState(0) == beklenen, \
                f"kutu seçimle eşzamanlı olmalı: {it.text(0)!r}"
    finally:
        win.close()


def test_surukleme_paketi_yalniz_isaretli_satirlari_tasir(qapp, tmp_path: Path) -> None:
    """Kutularla 2 satır işaretlenir: paket yalnız onları taşır, tek Geri Al hepsini döndürür."""
    win, s = _pencere(tmp_path)
    try:
        dt = win.drawer.tree
        satirlar = _satirlar(win)
        a, b, c = satirlar[0], satirlar[1], satirlar[2]

        _kutu_tikla(dt, a)
        _kutu_tikla(dt, c)
        assert a.isSelected() and c.isSelected()
        assert not b.isSelected() and b.checkState(0) == Qt.CheckState.Unchecked, \
            "işaretlenmeyen satır seçili/sürüklenir olmamalı"

        secilen = dt.selectedItems()
        assert secilen == [a, c], f"seçim yalnız işaretli satırlar olmalı (var: {secilen})"
        kimlikler = unmatched_mime_coz(dt.mimeData(secilen))
        beklenen = [it.data(D_NAME, ROLE_SRC) for it in (a, c)]
        # bırakma sonrası çekmece tazelenir (ağaç yeniden kurulur) → kimlik ÖNCEDEN saklanır
        b_id = b.data(D_NAME, ROLE_SRC)[0]
        assert kimlikler == beklenen, "paket yalnız işaretli satırları (görünüm sırasıyla) taşımalı"

        # GERÇEK bırakma yolu: paket ağaca bırakılır; yalnız işaretli 2 belge eşleşir
        ek = _agaca_birak(win, secilen)
        atanan = {m.document_id for m in s.engine.matching.matches
                  if m.annex_number == ek and m.document_id in {d for d, _x in beklenen}}
        assert atanan == {d for d, _x in beklenen}, "yalnız işaretli belgeler eklenmeli"
        assert not any(m.document_id == b_id
                       and m.annex_number == ek for m in s.engine.matching.matches), \
            "işaretlenmeyen belge eklenmemeli"

        yigin = len(s.engine._undo_stack)
        assert yigin >= 1
        s.undo()                                            # TEK adım
        assert not any(m.document_id in {d for d, _x in beklenen}
                       and m.annex_number == ek for m in s.engine.matching.matches), \
            "tek Geri Al iki belgeyi birlikte geri almalı"
    finally:
        win.close()


def test_1280x720_kutular_ve_sutun_asgarileri_bozulmadi(qapp, tmp_path: Path) -> None:
    """1280×720: kutular görünür, "Dosya" sütunu ≥ 80 px, yatay kaydırma yok (D11)."""
    win, _s = _pencere(tmp_path)
    try:
        win.resize(1280, 720)
        qapp.processEvents()
        qapp.processEvents()
        dt = win.drawer.tree
        assert win.drawer.satir_sayisi() > 0
        assert dt.header().sectionSize(D_NAME) >= 80, "“Dosya” sütunu ≥ 80 px kalmalı"
        toplam = sum(dt.header().sectionSize(c) for c in range(dt.header().count()))
        assert toplam <= dt.viewport().width(), \
            f"sütun toplamı {toplam} px > görünür alan {dt.viewport().width()} px"
        assert dt.horizontalScrollBar().isVisible() is False, "yatay kaydırma çubuğu çıkmamalı"
        for it in _satirlar(win)[:4]:
            dt.scrollToItem(it)
            qapp.processEvents()
            kutu = _kutu_dikdortgeni(dt, it)
            assert dt.viewport().rect().contains(kutu), \
                f"kutu pencere içinde görünmüyor: {kutu.getRect()}"
    finally:
        win.close()
