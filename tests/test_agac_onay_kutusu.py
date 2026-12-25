"""SIRA3I I4 — Ağaçta belge satırlarının solunda onay kutusu + KUSUR-32 (boş kutu görünsün).

Kullanıcı isteği (elle deneme 2, 03.11.2026): çekmecedeki gibi EŞLEŞTİRME AĞACINDA da her
BELGE satırının en solunda onay kutusu olsun (ek başlığı satırında yok). Kutuya tıklamak
satırı seçime ekler/çıkarır (Ctrl+tıklama gibi); tek doğruluk kaynağı SEÇİM MODELİDİR —
kutular seçimden türetilir. Ağaç kartı başlığında "N belge seçili" sayacı görünür.

KUSUR-32: HEM ağaçta HEM çekmecede İŞARETSİZ kutu da görünür olmalı (kenarlık + beyaz zemin;
işaretliyken vurgu rengi + ✓). Doğrulama viewport `grab()` piksellerinden yapılır.

Olay GERÇEK yoldan ölçülür: `MainWindow` show() edilmiş (1280×720 ve 1920×1080), kutu/satır
tıklamaları `QTest.mouseClick` ile viewport'a, taşıma `QDragEnterEvent` → `QDragMoveEvent` →
`QDropEvent` dizisiyle `MatchTree.dropEvent` üzerinden geçer. İç fonksiyon doğrudan çağrılmaz.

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
from src.ui.widgets.common import MIME_MATCH  # noqa: E402
from src.ui.widgets.match_tree import C_NAME as T_NAME, ROLE_ANNEX, ROLE_MATCH  # noqa: E402
from scripts.sentetik import dilekce as dk  # noqa: E402
from tests._session_yardim import belge_pdf  # noqa: E402

# 3 eke atıf yapan yapay dilekçe; fazladan belgeler çekmecede kalır.
DILEKCE_PARAGRAFLARI = [
    "17. ASİYE TİCARET MAHKEMESİ'NE",
    "DAVACI : ÖRNEK KİMYA SAN. VE TİC. LTD. ŞTİ.",
    "DAVALI : ÖRNEK LOJİSTİK A.Ş.",
    "KONU : Beyanlarımızın sunumudur.",
    "AÇIKLAMALAR",
    "Taraflar arasındaki kira sözleşmesi EK-1 ile sunulmuştur.",
    "Ödeme dekontu EK-2 ile sunulmuştur.",
    "Teslimi gösteren irsaliye EK-3 ile sunulmuştur.",
    "SONUÇ VE İSTEM : Davanın kabulüne karar verilmesini saygıyla rica ederiz.",
    "Davacı Vekili Av. Örnek Avukat",
]

BELGELER: list[tuple[str, list[str]]] = [
    ("kira_sozlesmesi.pdf", ["KIRA SOZLESMESI", "Kira bedeli aylik 1.000,00 TL'dir."]),
    ("banka_dekontu.pdf", ["BANKA DEKONTU", "Tutar: 1.000,00 TL"]),
    ("irsaliye.pdf", ["IRSALIYE", "Teslim edilen: 10 koli"]),
    ("fatura.pdf", ["FATURA", "Fatura No: FTR-2026-001"]),
]


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _pencere(tmp_path: Path, ek_sayisi: int = 10, genislik: int = 1280, yukseklik: int = 720):
    """Ana pencere + eşleştirmesi yapılmış yapay oturum (ağaçta ≥3 ek, ≥4 belge)."""
    from src.ui.main_window import MainWindow

    dilekce = dk.write_docx(DILEKCE_PARAGRAFLARI, tmp_path / "dilekce.docx")
    klasor = tmp_path / "gelen"
    klasor.mkdir(parents=True, exist_ok=True)
    for ad, satirlar in BELGELER:
        belge_pdf(klasor / ad, satirlar)
    for i in range(1, ek_sayisi + 1):        # fazla belgeler: EK-1'e elle atanır (ağaç dolsun)
        belge_pdf(klasor / f"fazla_{i}.pdf",
                  [f"FAZLA BELGE {i}", "Bu belge dilekçede geçmiyor.", f"Tarih: 0{i}.07.2026"])
    s = CaseSession(use_llm=False, ocr=False)
    s.open_case(dilekce, klasor, tmp_path / "cikti")
    s.analyze()
    s.decide()
    s.index()
    s.match()
    assert s.stage == SessionStage.MATCHED
    # Ağaçta en az 3 belge satırı olsun: çekmecedeki ilk üç belge EK-1'e atanır.
    for u in list(s.engine.matching.unmatched_documents)[:3]:
        s.assign(1, u.document_id, u.segment_id)
    win = MainWindow(session=s, poll_ollama=False, show_summary=False)
    win.resize(genislik, yukseklik)
    win.show()
    win.refresh_all()
    QApplication.processEvents()
    QApplication.processEvents()
    return win, s


def _belge_satirlari(tree) -> list:
    """Ağaçtaki BELGE satırları (ek başlıkları hariç), görünüm sırasıyla."""
    out = []
    for i in range(tree.topLevelItemCount()):
        top = tree.topLevelItem(i)
        for j in range(top.childCount()):
            it = top.child(j)
            if it.data(T_NAME, ROLE_MATCH):
                out.append(it)
    return out


def _ek_basliklari(tree) -> list:
    return [tree.topLevelItem(i) for i in range(tree.topLevelItemCount())]


def _kutu_dikdortgeni(agac, item, sutun: int = 0) -> QRect:
    """Qt'nin onay kutusunu (check indicator) çizdiği dikdörtgen — viewport koordinatı."""
    r = agac.visualItemRect(item)
    opt = QStyleOptionViewItem()
    opt.initFrom(agac)
    opt.rect = QRect(r.left(), r.top(), max(r.width(), 40), r.height())
    opt.features |= QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator
    opt.checkState = item.checkState(sutun)
    return agac.style().subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator, opt, agac)


def _kutu_tikla(agac, item, sutun: int = 0) -> QPoint:
    """Onay kutusunun ortasına GERÇEK fare tıklaması gönderir."""
    agac.scrollToItem(item)
    QApplication.processEvents()
    merkez = _kutu_dikdortgeni(agac, item, sutun).center()
    QTest.mouseClick(agac.viewport(), Qt.MouseButton.LeftButton,
                     Qt.KeyboardModifier.NoModifier, merkez)
    QApplication.processEvents()
    return merkez


def _satir_tikla(agac, item, mod=Qt.KeyboardModifier.NoModifier) -> None:
    """Satır METNİNE gerçek fare tıklaması (kutuya değil): normal seçim davranışı."""
    agac.scrollToItem(item)
    QApplication.processEvents()
    r = agac.visualItemRect(item)
    nokta = QPoint(r.left() + 90, r.center().y())
    QTest.mouseClick(agac.viewport(), Qt.MouseButton.LeftButton, mod, nokta)
    QApplication.processEvents()


def _parlaklik(c) -> int:
    return int((c.red() + c.green() + c.blue()) / 3)


def _kutu_pikselleri(agac, item, sutun: int = 0) -> list:
    """Kutu dikdörtgeni içindeki gerçek pikseller (viewport `grab()`)."""
    agac.scrollToItem(item)
    QApplication.processEvents()
    kutu = _kutu_dikdortgeni(agac, item, sutun).intersected(agac.viewport().rect())
    assert kutu.width() >= 8 and kutu.height() >= 8, f"kutu dikdörtgeni geçersiz: {kutu.getRect()}"
    img = agac.viewport().grab().toImage()
    return [img.pixelColor(x, y)
            for y in range(max(kutu.top(), 0), min(kutu.bottom() + 1, img.height()))
            for x in range(max(kutu.left(), 0), min(kutu.right() + 1, img.width()))]


def _ek_grubu(tree, ek: int):
    for it in _ek_basliklari(tree):
        if int(it.data(T_NAME, ROLE_ANNEX) or 0) == int(ek):
            return it
    raise AssertionError(f"EK-{ek} başlık satırı bulunmalı")


def _merkez(tree, oge) -> QPoint:
    tree.scrollToItem(oge)
    QApplication.processEvents()
    r = tree.visualItemRect(oge)
    assert r.isValid() and r.height() > 0, "satır görünür olmalı"
    return r.center()


def _agaca_birak(win, satirlar, ek: int) -> QDropEvent:
    """Ağacın kendi paketini hedef ek başlığına GERÇEK olay yolundan bırakır."""
    tree = win.tree
    md = tree.surukleme_paketi(satirlar)
    assert md is not None, "belge satırları sürükleme paketi üretmeli"
    vp = tree.viewport()
    nokta = _merkez(tree, _ek_grubu(tree, ek))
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
    QApplication.processEvents()      # dropEvent işi QTimer.singleShot(0) ile bitirir
    return olay


# --------------------------------------------------------------------------- testler
def test_belge_satirlarinda_solda_onay_kutusu_var_ek_basliginda_yok(qapp, tmp_path: Path) -> None:
    """Her BELGE satırında en solda boş onay kutusu; ek başlığı satırında kutu YOK."""
    win, _s = _pencere(tmp_path)
    try:
        tree = win.tree
        satirlar = _belge_satirlari(tree)
        assert len(satirlar) >= 3, f"ölçüm için ağaçta ≥3 belge satırı olmalı (var: {len(satirlar)})"

        # NOT: `MainWindow.refresh_all()` önizleme için İLK belge satırını geçerli/seçili yapar
        # (mevcut davranış). Kutu SEÇİMDEN türetildiği için o satır işaretli olabilir; ölçüt
        # "kutu = seçim"dir. En az bir satır seçili değildir → işaretsiz (boş) kutu görünürlüğü
        # aşağıda ve `test_isaretsiz_kutu_hem_agacta_hem_cekmecede_gorunur` testinde ölçülür.
        assert any(not it.isSelected() for it in satirlar), "boş kutu ölçümü için seçili olmayan satır olmalı"
        for it in satirlar:
            assert it.flags() & Qt.ItemFlag.ItemIsUserCheckable, \
                f"belge satırı onay kutusu taşımalı: {it.text(T_NAME)!r}"
            beklenen = Qt.CheckState.Checked if it.isSelected() else Qt.CheckState.Unchecked
            assert it.checkState(T_NAME) == beklenen, \
                f"kutu seçimle eşzamanlı olmalı ({it.text(T_NAME)!r}: seçili={it.isSelected()})"
            tree.scrollToItem(it)
            qapp.processEvents()
            kutu = _kutu_dikdortgeni(tree, it)
            r = tree.visualItemRect(it)
            assert kutu.width() >= 10 and kutu.height() >= 10, f"kutu çok küçük: {kutu.getRect()}"
            assert r.left() <= kutu.left() <= r.left() + 30, \
                f"kutu satırın EN SOLUNDA değil: kutu {kutu.getRect()} satır {r.getRect()}"
            assert tree.viewport().rect().contains(kutu), "kutu görünür alanın içinde olmalı"

        for bas in _ek_basliklari(tree):
            assert not (bas.flags() & Qt.ItemFlag.ItemIsUserCheckable), \
                f"ek başlığı satırında onay kutusu OLMAMALI: {bas.text(T_NAME)!r}"
    finally:
        win.close()


def test_isaretsiz_kutu_hem_agacta_hem_cekmecede_gorunur(qapp, tmp_path: Path) -> None:
    """KUSUR-32: boş kutunun kenarlığı zeminden farklı (ağaç + çekmece, grab() pikselleri)."""
    win, _s = _pencere(tmp_path)
    try:
        win.drawer.set_open(True)
        qapp.processEvents()
        agac_satir = _belge_satirlari(win.tree)[0]
        piksel = _kutu_pikselleri(win.tree, agac_satir)
        assert piksel, "ağaçta kutu dikdörtgeni görünür alanda olmalı"
        en_koyu = min(_parlaklik(c) for c in piksel)
        assert en_koyu <= 210, \
            f"boş kutunun kenarlığı zeminden ayırt edilmeli (en koyu piksel: {en_koyu})"
        assert any(_parlaklik(c) >= 240 for c in piksel), "kutunun içi beyaz zeminli olmalı"

        dt = win.drawer.tree
        cekmece_satir = dt.topLevelItem(0)
        piksel_d = _kutu_pikselleri(dt, cekmece_satir)
        assert piksel_d, "çekmecede kutu dikdörtgeni görünür alanda olmalı"
        en_koyu_d = min(_parlaklik(c) for c in piksel_d)
        assert en_koyu_d <= 210, \
            f"çekmecede boş kutu da görünmeli (en koyu piksel: {en_koyu_d})"
    finally:
        win.close()


def test_isaretli_kutu_vurgu_renginde_ve_onay_isaretli(qapp, tmp_path: Path) -> None:
    """KUSUR-32: işaretli kutu vurgu renginde ve içinde ✓ (beyaz) piksel var; iki temada karşıtlık."""
    win, _s = _pencere(tmp_path)
    try:
        win.tree.clearSelection()          # önizleme için otomatik seçimi temizle (kutu = seçim)
        qapp.processEvents()
        it = _belge_satirlari(win.tree)[0]
        assert it.checkState(T_NAME) == Qt.CheckState.Unchecked, "seçim yokken kutu boş olmalı"
        _kutu_tikla(win.tree, it)
        assert it.checkState(T_NAME) == Qt.CheckState.Checked, "kutu tıklanınca işaretlenmeli"

        piksel = _kutu_pikselleri(win.tree, it)
        # Vurgu rengi tek renkli temada koyu grafittir (style.ACCENT).
        koyu = [c for c in piksel if max(c.red(), c.green(), c.blue()) < 70]
        beyaz = [c for c in piksel if c.red() > 225 and c.green() > 225 and c.blue() > 225]
        assert len(koyu) >= 6, f"işaretli kutu vurgu renginde olmalı (koyu piksel: {len(koyu)})"
        assert len(beyaz) >= 2, f"işaretli kutuda ✓ (beyaz) görünmeli (beyaz piksel: {len(beyaz)})"
    finally:
        win.close()


def test_kutu_tiklamasi_secimi_degistirir_ve_sayac_gunceller(qapp, tmp_path: Path) -> None:
    """Kutu tıklaması seçime ekler/çıkarır (Ctrl+tıklama gibi); ağaç kartı sayacı eşzamanlı."""
    win, _s = _pencere(tmp_path)
    try:
        tree = win.tree
        tree.clearSelection()               # önizleme için otomatik seçimi temizle (kutu = seçim)
        qapp.processEvents()
        satirlar = _belge_satirlari(tree)
        a, b = satirlar[0], satirlar[1]
        assert win.tree_secim_label.isVisible() is False, "seçim yokken sayaç gizli olmalı"

        _kutu_tikla(tree, a)
        assert a.isSelected() and a.checkState(T_NAME) == Qt.CheckState.Checked
        assert win.tree_secim_label.isVisible(), "seçim varken sayaç görünmeli"
        assert win.tree_secim_label.text() == "1 belge seçili"

        _kutu_tikla(tree, b)
        assert b.isSelected() and a.isSelected(), "ikinci kutu birinci satırın seçimini bozmamalı"
        assert win.tree_secim_label.text() == "2 belge seçili"

        _kutu_tikla(tree, a)                                # aynı kutuya ikinci tıklama
        assert not a.isSelected(), "kutu tıklaması satırı seçimden ÇIKARMALI"
        assert a.checkState(T_NAME) == Qt.CheckState.Unchecked
        assert b.isSelected() and win.tree_secim_label.text() == "1 belge seçili"

        _satir_tikla(tree, a)                               # metne tıklama: tek seçim
        assert a.isSelected() and not b.isSelected(), "metne tıklama tek seçim yapmalı"
        assert a.checkState(T_NAME) == Qt.CheckState.Checked
        assert b.checkState(T_NAME) == Qt.CheckState.Unchecked
        assert win.tree_secim_label.text() == "1 belge seçili"

        _satir_tikla(tree, b, Qt.KeyboardModifier.ControlModifier)   # Ctrl+tıklama: ekle
        assert a.isSelected() and b.isSelected()
        assert a.checkState(T_NAME) == Qt.CheckState.Checked
        assert win.tree_secim_label.text() == "2 belge seçili"

        tree.clearSelection()
        qapp.processEvents()
        assert all(it.checkState(T_NAME) == Qt.CheckState.Unchecked for it in _belge_satirlari(tree)), \
            "seçim temizlenince bütün kutular boşalmalı"
        assert win.tree_secim_label.isVisible() is False, "seçim yoksa sayaç gizlenmeli"
    finally:
        win.close()


def test_isaretli_belgeler_tek_suruklemede_tasinir(qapp, tmp_path: Path) -> None:
    """Kutularla 2 belge işaretlenir: paket ikisini taşır, tek bırakma + tek Geri Al."""
    win, s = _pencere(tmp_path)
    try:
        tree = win.tree
        tree.clearSelection()               # önizleme için otomatik seçimi temizle (kutu = seçim)
        qapp.processEvents()
        satirlar = _belge_satirlari(tree)
        a, b = satirlar[0], satirlar[1]
        kimlikler = [a.data(T_NAME, ROLE_MATCH), b.data(T_NAME, ROLE_MATCH)]
        assert all(kimlikler), "işaretlenecek satırlar belge satırı olmalı"

        _kutu_tikla(tree, a)
        _kutu_tikla(tree, b)
        assert a.isSelected() and b.isSelected()

        md = tree.surukleme_paketi([it for it in tree.selectedItems() if it.data(T_NAME, ROLE_MATCH)])
        assert md is not None and md.hasFormat(MIME_MATCH), "paket belge kimliklerini taşımalı"

        derinlik = len(s.engine._undo_stack)
        hedef = 2
        _agaca_birak(win, [a, b], hedef)
        for k in kimlikler:
            m = s.engine.match_by_id(k)
            assert m is not None and m.annex_number == hedef, "işaretli belge hedef eke taşınmalı"
        assert len(s.engine._undo_stack) == derinlik + 1, \
            "çoklu taşıma TEK geri alma adımı oluşturmalı"

        s.undo()
        for k in kimlikler:
            assert s.engine.match_by_id(k).annex_number == 1, "tek Geri Al ikisini de döndürmeli"
    finally:
        win.close()


def test_tekli_tasima_ve_ek_basligi_surukleme_bozulmadi(qapp, tmp_path: Path) -> None:
    """Ağaç içi tekli taşıma ve ek başlığı sürükleme (paket yok) davranışı korunur."""
    win, s = _pencere(tmp_path)
    try:
        tree = win.tree
        a = _belge_satirlari(tree)[0]
        _satir_tikla(tree, a)                       # metne tıklama: seçim (kutu ile eşzamanlı)
        assert a.isSelected() and a.checkState(T_NAME) == Qt.CheckState.Checked
        paket = tree.surukleme_paketi([a])
        assert paket is not None and paket.hasFormat(MIME_MATCH)
        assert a.data(T_NAME, ROLE_MATCH) in str(bytes(paket.data(MIME_MATCH)))

        bas = _ek_basliklari(tree)[0]
        tree.clearSelection()
        _satir_tikla(tree, bas)                     # yalnız ek başlığı seçili
        assert tree.surukleme_paketi([bas]) is None, \
            "ek başlığı sürüklemesi belge paketi üretmemeli (sürükleme başlamaz)"

        derinlik = len(s.engine._undo_stack)
        hedef = _ek_basliklari(tree)[2]
        hedef_ek = int(hedef.data(T_NAME, ROLE_ANNEX))
        _satir_tikla(tree, _belge_satirlari(tree)[0])
        satir = _belge_satirlari(tree)[0]
        mid = satir.data(T_NAME, ROLE_MATCH)
        _agaca_birak(win, [satir], hedef_ek)
        assert s.engine.match_by_id(mid).annex_number == hedef_ek, "tekli taşıma çalışmalı"
        assert len(s.engine._undo_stack) == derinlik + 1, "tekli taşıma tek adım bırakmalı"
    finally:
        win.close()


@pytest.mark.parametrize(("genislik", "yukseklik"), [(1280, 720), (1920, 1080)])
def test_kutular_ve_sutunlar_kirpilmaz(qapp, tmp_path: Path, genislik: int, yukseklik: int) -> None:
    """1280×720 ve 1920×1080: kutular görünür, sütun toplamı görünür alana sığar, yatay kaydırma yok."""
    win, _s = _pencere(tmp_path, genislik=genislik, yukseklik=yukseklik)
    try:
        qapp.processEvents()
        tree = win.tree
        assert tree.horizontalScrollBar().isVisible() is False, "yatay kaydırma çubuğu çıkmamalı"
        toplam = sum(tree.header().sectionSize(c) for c in range(tree.columnCount()))
        assert toplam <= tree.viewport().width(), \
            f"sütun toplamı {toplam} px > görünür alan {tree.viewport().width()} px"
        for it in _belge_satirlari(tree)[:4]:
            tree.scrollToItem(it)
            qapp.processEvents()
            kutu = _kutu_dikdortgeni(tree, it)
            assert tree.viewport().rect().contains(kutu), \
                f"kutu pencere içinde görünmüyor: {kutu.getRect()}"
    finally:
        win.close()
