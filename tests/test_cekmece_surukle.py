"""SIRA3E E1/E2 — Açıkta Kalan Belgeler çekmecesinden ek ağacına sürükle-bırak.

Offscreen; yapay dava (`tests/_session_yardim.py`), Ollama/Tesseract gerekmez.
Çekmece satırı gerçek bir `QTreeWidget` sürüklemesi gibi MIME üretir; ağaca bırakma
`MatchTree.dropEvent` yolundan (ya da aynı işi yapan `drop_unmatched`) geçer.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtCore import QMimeData, QPoint, QPointF, Qt  # noqa: E402
from PyQt6.QtGui import QDragLeaveEvent, QDragMoveEvent, QDropEvent  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QAbstractItemView, QApplication, QToolButton  # noqa: E402

from src.models.schemas import MatchStatus, SessionStage  # noqa: E402
from src.ui import style  # noqa: E402
from src.session import CaseSession  # noqa: E402
from src.ui.widgets.common import MIME_UNMATCHED, unmatched_mime_coz  # noqa: E402
from src.ui.widgets.drawer import C_NAME as D_NAME, ROLE_SRC, UnmatchedDrawer  # noqa: E402
from src.ui.widgets.match_tree import C_ACT, ROLE_ANNEX, ROLE_MATCH, MatchTree  # noqa: E402
from tests._session_yardim import BELGELER, belge_pdf, dava_kur, oturum_kur  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture()
def oturum(tmp_path: Path) -> CaseSession:
    """Eşleştirmesi yapılmış yapay oturum (MATCHED) — çekmecede en az bir belge kalır."""
    s = oturum_kur(tmp_path, analiz=False)
    s.analyze()
    s.decide()
    s.index()
    s.match()
    assert s.stage == SessionStage.MATCHED
    assert s.engine.matching is not None
    return s


@pytest.fixture()
def ekran(qapp, oturum: CaseSession):
    """(çekmece, ağaç) — ikisi de aynı oturuma bağlı.

    `qapp` açıkça istenir: QApplication kurulmadan QWidget oluşturmak süreci düşürür
    (offscreen/Qt "Must construct a QApplication before a QWidget" ile çökerdi).
    """
    drawer = UnmatchedDrawer(oturum.engine)
    tree = MatchTree(oturum.engine, session=oturum)
    drawer.refresh()
    tree.refresh()
    return drawer, tree


def _cekmece_kimlikleri(drawer: UnmatchedDrawer) -> list[tuple[str, str | None]]:
    """Çekmece ağacındaki tüm satırların (document_id, segment_id) kimlikleri."""
    out: list[tuple[str, str | None]] = []
    for i in range(drawer.tree.topLevelItemCount()):
        top = drawer.tree.topLevelItem(i)
        for it in [top] + [top.child(j) for j in range(top.childCount())]:
            src = it.data(D_NAME, ROLE_SRC)
            if src:
                out.append((src[0], src[1]))
    return out


def _atilmis_mi(oturum: CaseSession, doc_id: str, ek: int) -> bool:
    return any(m.document_id == doc_id and m.annex_number == ek
               for m in oturum.engine.matching.matches)


def test_cekmece_agaci_suruklemeyi_baslatir(ekran) -> None:
    """Çekmece ağacında sürükleme etkin ve satır kendi MIME paketini üretir (3.7a)."""
    drawer, _tree = ekran
    assert drawer.tree.dragEnabled() is True
    assert drawer.tree.topLevelItemCount() > 0, "yapay davada çekmecede belge kalmalı"
    top = drawer.tree.topLevelItem(0)
    md = drawer.tree.mimeData([top])
    assert md is not None and md.hasFormat(MIME_UNMATCHED)
    kimlikler = unmatched_mime_coz(md)
    assert kimlikler == [top.data(D_NAME, ROLE_SRC)]


def test_cekmeceden_eke_birakma_tekli(ekran, oturum: CaseSession) -> None:
    """Tekli bırakma: belge hedef eke atanır, çekmeceden düşer, Geri Al geri koyar (3.7a)."""
    drawer, tree = ekran
    top = drawer.tree.topLevelItem(0)
    doc_id, seg_id = top.data(D_NAME, ROLE_SRC)
    assert seg_id is None
    ek = oturum.engine.annex_groups()[1].annex_number      # var olan ikinci ek (örn. EK-2)

    md = drawer.tree.mimeData([top])
    assert tree.drop_unmatched(unmatched_mime_coz(md), ek) is True

    assert _atilmis_mi(oturum, doc_id, ek), "belge hedef eke atanmalı"
    drawer.refresh()
    assert doc_id not in {d for d, _s in _cekmece_kimlikleri(drawer)}, "belge çekmeceden düşmeli"

    etiket = oturum.undo()                                  # tek geri alma adımı
    assert etiket and "EK-" in etiket
    assert not _atilmis_mi(oturum, doc_id, ek)
    drawer.refresh()
    assert doc_id in {d for d, _s in _cekmece_kimlikleri(drawer)}, "Geri Al belgeyi çekmeceye koymalı"


def test_agaca_birakma_olayi_dogru_eki_bulur(ekran, oturum: CaseSession) -> None:
    """`dropEvent`: MIME paketi doğru ek düğümüne bırakılınca belgeyi o eke atar (3.7a)."""
    drawer, tree = ekran
    top = drawer.tree.topLevelItem(0)
    doc_id, _seg = top.data(D_NAME, ROLE_SRC)
    hedef_oge = None
    ek = None
    for i in range(tree.topLevelItemCount()):
        aday = tree.topLevelItem(i)
        n = aday.data(0, ROLE_ANNEX)
        if n is not None and aday.childCount():
            hedef_oge, ek = aday, int(n)
            break
    assert hedef_oge is not None, "ağaçta ek grup satırı bulunmalı"

    md = drawer.tree.mimeData([top])
    # imleç ek grup satırının üzerindeymiş gibi: öğe eşlemesi taklit edilir (offscreen ölçümü güvenilmez)
    tree.itemAt = lambda _pos, _o=hedef_oge: _o                      # type: ignore[assignment]
    olay = QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, md,
                      Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    tree.dropEvent(olay)

    assert olay.isAccepted(), "geçerli hedefte bırakma kabul edilmeli"
    assert _atilmis_mi(oturum, doc_id, ek)


def test_gecersiz_hedefte_birakma_yok_sayilir(ekran, oturum: CaseSession) -> None:
    """Kök/boşluğa bırakma sessizce yok sayılır; çökme ve yazma olmaz (3.7a)."""
    drawer, tree = ekran
    top = drawer.tree.topLevelItem(0)
    doc_id, seg_id = top.data(D_NAME, ROLE_SRC)
    onceki = len(oturum.engine.matching.matches)
    md = drawer.tree.mimeData([top])

    tree.itemAt = lambda _pos: None                                 # boşluk: altında satır yok
    olay = QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, md,
                      Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    tree.dropEvent(olay)

    assert not olay.isAccepted()
    assert len(oturum.engine.matching.matches) == onceki, "geçersiz hedefte hiçbir şey yazılmamalı"
    assert tree.hedef_ek(None) is None
    assert tree.drop_unmatched([(doc_id, seg_id)], None) is False   # hedef ek yok → sessiz reddet


def test_birakma_hedefi_vurgulanir(ekran) -> None:
    """Sürükleme sırasında hedef ek satırı vurgulanır, ayrılınca vurgu kalkar (3.7a)."""
    _drawer, tree = ekran
    ek = tree.topLevelItem(0).data(0, ROLE_ANNEX)
    tree._vurgula(int(ek))
    assert tree.topLevelItem(0).background(0).color().name().lower() == style.ACCENT_SOFT.lower()
    tree._vurgu_temizle()
    assert tree.topLevelItem(0).background(0).color().name().lower() != style.ACCENT_SOFT.lower()


def _satir_pikselleri(tree: MatchTree, oge) -> list[tuple[int, int, int]]:
    """Hedef satırın ekrandaki pikselleri (viewport `grab()`; QSS'in çizdiği gerçek görüntü)."""
    tree.viewport().repaint()
    img = tree.viewport().grab().toImage()
    r = tree.visualItemRect(oge)
    assert r.isValid() and r.height() > 0 and r.top() < img.height(), "hedef satır görünür olmalı"
    alt = min(r.bottom(), img.height() - 1)
    return [img.pixelColor(x, y).getRgb()[:3]
            for y in range(max(r.top(), 0), alt + 1) for x in range(0, img.width(), 4)]


def _fark(a: list[tuple[int, int, int]], b: list[tuple[int, int, int]]) -> int:
    """İki görüntünün kanal farkları toplamı (piksel sayısı aynı varsayılır)."""
    assert len(a) == len(b)
    return sum(abs(p[0] - q[0]) + abs(p[1] - q[1]) + abs(p[2] - q[2]) for p, q in zip(a, b))


def test_birakma_hedefi_vurgusu_ekranda_gorunur(ekran, qapp) -> None:
    """KUSUR-20: sürükleme sırasında hedef satır EKRANDA belirgin çizilir, ayrılınca temizlenir."""
    drawer, tree = ekran
    tree.setStyleSheet(style.QSS)      # gerçek uygulamadaki QSS: öğe zemin fırçasını ezer
    tree.resize(900, 360)
    tree.show()
    qapp.processEvents()
    hedef = tree.topLevelItem(0)
    ek = int(hedef.data(0, ROLE_ANNEX))
    md = drawer.tree.mimeData([drawer.tree.topLevelItem(0)])
    tree.itemAt = lambda _pos, _o=hedef: _o                     # type: ignore[assignment]

    once = _satir_pikselleri(tree, hedef)
    tree.dragMoveEvent(QDragMoveEvent(QPointF(5, 5).toPoint(), Qt.DropAction.CopyAction, md,
                                      Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    assert tree._vurgu_oge is hedef, "sürükleme sırasında hedef ek satırı işaretlenmeli"
    sonra = _satir_pikselleri(tree, hedef)
    assert _fark(once, sonra) >= 40, "vurgu ekranda çizilmeli (pikseller değişmeli)"

    tree.dragLeaveEvent(QDragLeaveEvent())
    assert tree._vurgu_oge is None
    temiz = _satir_pikselleri(tree, hedef)
    assert _fark(once, temiz) <= 8, "ayrılınca satır eski hâline dönmeli"


# ------------------------------------------------ 3.7b: çoklu seçim + birlikte sürükleme
@pytest.fixture()
def coklu_oturum(tmp_path: Path) -> CaseSession:
    """Çekmecede en az 3 satır kalan yapay oturum (klasöre 3 fazladan PDF eklenir)."""
    dilekce, klasor = dava_kur(tmp_path)
    for i in (1, 2, 3):
        belge_pdf(klasor / f"fazla_belge_{i}.pdf",
                  [f"FAZLA BELGE {i}", "Bu belge dilekçede geçmiyor.", f"Tarih: 0{i}.07.2026"])
    s = CaseSession(use_llm=False, ocr=False)
    s.open_case(dilekce, klasor, tmp_path / "cikti")
    s.analyze()
    s.decide()
    s.index()
    s.match()
    assert s.stage == SessionStage.MATCHED
    return s


@pytest.fixture()
def coklu_ekran(qapp, coklu_oturum: CaseSession):
    """Çekmecede en az 3 satır bulunan (çekmece, ağaç) çifti."""
    drawer = UnmatchedDrawer(coklu_oturum.engine)
    tree = MatchTree(coklu_oturum.engine, session=coklu_oturum)
    drawer.refresh()
    tree.refresh()
    assert drawer.tree.topLevelItemCount() >= 3, "çekmecede en az 3 satır kalmalı"
    return drawer, tree


def test_cekmecede_coklu_secim_etkin(coklu_ekran) -> None:
    """Çekmece ağacı Ctrl/Shift ile çoklu seçime izin verir (3.7b)."""
    drawer, _tree = coklu_ekran
    assert drawer.tree.selectionMode() == QAbstractItemView.SelectionMode.ExtendedSelection


def test_coklu_surukleme_paketi_gorunum_sirasini_korur(coklu_ekran) -> None:
    """Seçilen TÜM satırlar tek pakette, çekmecedeki görünüm sırasıyla taşınır (3.7b)."""
    drawer, _tree = coklu_ekran
    satirlar = [drawer.tree.topLevelItem(i) for i in range(3)]
    drawer.tree.clearSelection()
    for it in satirlar:
        it.setSelected(True)
    kimlikler = drawer.tree.secili_kimlikler()
    assert kimlikler == [it.data(D_NAME, ROLE_SRC) for it in satirlar], "görünüm sırası korunmalı"
    assert unmatched_mime_coz(drawer.tree.mimeData(drawer.tree.selectedItems())) == kimlikler
    # imleç ipucu çoklu sayıyı gösterir ("3 belge" etiketi "1 belge"den geniştir)
    assert drawer.tree.surukleme_ipucu(3).width() > drawer.tree.surukleme_ipucu(1).width()


def test_coklu_birakma_hepsini_ekler_tek_geri_alinir(coklu_ekran, coklu_oturum: CaseSession) -> None:
    """3 satırı aynı eke bırakma: hepsi eklenir, sıra korunur, TEK Geri Al hepsini geri alır (3.7b)."""
    drawer, tree = coklu_ekran
    oturum = coklu_oturum
    kimlikler = [drawer.tree.topLevelItem(i).data(D_NAME, ROLE_SRC) for i in range(3)]
    belgeler = {d for d, _s in kimlikler}
    ek = oturum.engine.annex_groups()[0].annex_number
    yigin = len(oturum.engine._undo_stack)

    assert tree.drop_unmatched(kimlikler, ek) is True

    atanan = sorted((m for m in oturum.engine.matching.matches
                     if m.annex_number == ek and m.document_id in belgeler),
                    key=lambda m: m.order_in_annex)
    assert [m.document_id for m in atanan] == [d for d, _s in kimlikler], "belge sırası korunmalı"

    drawer.refresh()
    assert not (belgeler & {d for d, _s in _cekmece_kimlikleri(drawer)}), "3 satır çekmeceden düşmeli"

    assert len(oturum.engine._undo_stack) == yigin + 1, "tek geri alma adımı oluşmalı"
    etiket = oturum.undo()
    assert etiket and "3" in etiket
    assert not any(m.document_id in belgeler for m in oturum.engine.matching.matches)
    drawer.refresh()
    assert belgeler <= {d for d, _s in _cekmece_kimlikleri(drawer)}, "Geri Al 3 belgeyi geri koymalı"


# ------------- F4 / KUSUR-21 + KUSUR-24: 1280×720 yükseklik, otomatik kaydırma, bırakma konumu
def _satir_px(agac) -> int:
    """Ağaçtaki bir satırın piksel yüksekliği (görünür satır sayısı bundan hesaplanır)."""
    h = agac.sizeHintForRow(0)
    return h if h > 0 else agac.fontMetrics().height() + 4


def _surukleme_olayi(agac, y: int, md):
    """Viewport koordinatında (ortada, verilen y) bir `QDragMoveEvent` üretir."""
    pos = QPointF(agac.viewport().width() // 2, y).toPoint()
    return QDragMoveEvent(pos, Qt.DropAction.CopyAction, md,
                          Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)


def _cok_ekli_dava(tmp_path: Path, ek_sayisi: int = 13):
    """Dilekçesinde `ek_sayisi` kadar ek bulunan, çekmecede belge kalan yapay dava."""
    from scripts.sentetik import dilekce as dk

    paragraflar = [
        "17. ASİYE TİCARET MAHKEMESİ'NE",
        "DAVACI : ÖRNEK KİMYA SAN. VE TİC. LTD. ŞTİ.",
        "DAVALI : ÖRNEK LOJİSTİK A.Ş.",
        "KONU : Beyanlarımızın sunumudur.",
        "AÇIKLAMALAR",
    ]
    for i in range(1, ek_sayisi + 1):
        paragraflar.append(f"Belge {i} ekte EK-{i} ile sunulmuştur.")
    paragraflar += ["SONUÇ VE İSTEM : Davanın kabulüne karar verilmesini saygıyla talep ederiz.",
                    "Davacı Vekili Av. Örnek Avukat"]
    dilekce = dk.write_docx(paragraflar, tmp_path / "dilekce_cok_ek.docx")
    klasor = tmp_path / "gelen"
    for ad, satirlar in BELGELER:
        belge_pdf(klasor / ad, satirlar)
    s = CaseSession(use_llm=False, ocr=False)
    s.open_case(dilekce, klasor, tmp_path / "cikti")
    s.analyze()
    s.decide()
    s.index()
    s.match()
    return s


def _cok_ekli_pencere(tmp_path: Path, ek_sayisi: int = 13):
    """13 ekli yapay dava + ana pencere (1280×720)."""
    from src.ui.main_window import MainWindow

    s = _cok_ekli_dava(tmp_path, ek_sayisi)
    win = MainWindow(session=s, poll_ollama=False, show_summary=False)
    win.resize(1280, 720)
    win.show()
    win.refresh_all()
    return win, s


def _ek_ogesi(agac, ek: int):
    """Ağaçta verilen ek numarasının grup satırı (yoksa ``None``)."""
    for i in range(agac.topLevelItemCount()):
        it = agac.topLevelItem(i)
        if it.data(0, ROLE_ANNEX) == ek:
            return it
    return None


def test_1280x720_cekmecede_uc_satir_agacta_200px(qapp, tmp_path: Path) -> None:
    """KUSUR-21: 1280×720'de çekmecede en az 3 satır, ek ağacında en az 200 px görünür alan."""
    win, _s = _eslesmis_pencere(tmp_path)
    try:
        win.resize(1280, 720)
        qapp.processEvents()
        assert (win.width(), win.height()) == (1280, 720), "pencere 1280×720 olmalı"
        win.drawer.set_open(True)
        qapp.processEvents()
        qapp.processEvents()
        dt = win.drawer.tree
        satir = _satir_px(dt)
        gorunen = dt.viewport().height() // satir
        print("OLCUM", win.center.sizes(), "cekmece", win.drawer.height(), "tree", win.tree.height(),
               "dt", dt.height(), "vp", dt.viewport().height(), "header", dt.header().height(),
               "cevir", win.drawer.en_az_yukseklik())
        assert gorunen >= 3, (f"çekmecede görünen satır {gorunen} < 3 "
                              f"(viewport {dt.viewport().height()} px, satır {satir} px)")
        assert win.tree.height() >= 200, f"ek ağacı yüksekliği {win.tree.height()} < 200 px"

        win.resize(1920, 1080)          # büyük ekranda düzen bozulmaz
        qapp.processEvents()
        qapp.processEvents()
        assert dt.viewport().height() // satir >= 3, "1920×1080'de çekmece küçülmemeli"
        assert win.tree.height() >= 200
    finally:
        win.close()


def test_kenarda_suruklerken_otomatik_kaydirma_hizlanir(qapp, tmp_path: Path) -> None:
    """KUSUR-21b: imleç viewport kenarına yaklaşınca kaydırma olur; kenara yaklaştıkça hızlanır."""
    win, _s = _cok_ekli_pencere(tmp_path)
    try:
        qapp.processEvents()
        tree = win.tree
        bar = tree.verticalScrollBar()
        assert bar.maximum() > 0, "13 ekli ağaç 1280×720'de kaydırılabilir olmalı"
        md = win.drawer.tree.mimeData([win.drawer.tree.topLevelItem(0)])
        tree.itemAt = lambda _pos: None              # satır altında değil: kaydırma yine çalışmalı
        vp = tree.viewport()

        bar.setValue(0)
        tree.dragMoveEvent(_surukleme_olayi(tree, vp.height() // 2, md))
        assert bar.value() == 0, "ortada sürüklerken ağaç kaymamalı"

        tree.dragMoveEvent(_surukleme_olayi(tree, vp.height() - 20, md))
        yakin = bar.value()
        assert yakin > 0, "alt kenara 20 px kala ağaç aşağı kaymalı"

        bar.setValue(0)
        tree.dragMoveEvent(_surukleme_olayi(tree, vp.height() - 2, md))
        cok_yakin = bar.value()
        assert cok_yakin > yakin, f"kenara yaklaştıkça hız artmalı ({cok_yakin} ≤ {yakin})"

        # üst kenarda yukarı kaydırma
        bar.setValue(min(bar.maximum(), 200))
        once = bar.value()
        tree.dragMoveEvent(_surukleme_olayi(tree, 2, md))
        assert bar.value() < once, "üst kenarda sürüklerken ağaç yukarı kaymalı"
    finally:
        win.close()


def test_cekmece_kendi_suruklemesinde_kaydirma_kopyasi_yok(qapp, tmp_path: Path) -> None:
    """KUSUR-26 + SIRA3H H4: çekmece YALNIZ ağaçtan gelen belge paketini kabul eder.

    SIRA3E döneminde çekmece ``DragOnly`` idi (bırakma kabul etmezdi). SIRA3H H4 (3.B(d)) ters
    yönü (ağaçtan çekmeceye sürükleme) istediği için çekmece artık ``DragDrop``tur ve
    ``dragMoveEvent``ı vardır — ama yalnız ``MIME_MATCH`` paketini kabul eder. KUSUR-26'nın
    ölçtüğü şey korunur: çekmecede **kenar otomatik kaydırma kopyası yoktur** (kaydırma yalnız
    HEDEF olan ek ağacında, `MatchTree`, çalışır) — `dragMoveEvent` kaydırma çubuğuna dokunmaz.
    """
    from src.ui.widgets.drawer import _DrawerTree

    win, _s = _eslesmis_pencere(tmp_path, fazla=12)     # çekmecede 13 satır: kaydırılabilir
    try:
        qapp.processEvents()
        dt = win.drawer.tree
        assert dt.acceptDrops() is True, "H4: çekmece ağaçtan gelen belge paketini kabul eder"
        assert "dragMoveEvent" in _DrawerTree.__dict__, "H4: bırakma kabulü için dragMove var"
        bar = dt.verticalScrollBar()
        assert bar.maximum() > 0, "çekmece ağacı kaydırılabilir olmalı"

        # çekmecenin KENDİ paketi: kabul edilmez, kenar kaydırma da tetiklenmez
        md = dt.mimeData([dt.topLevelItem(0)])
        assert md.hasFormat(MIME_UNMATCHED), "çekmece kendi paketini üretmeli"
        bar.setValue(0)
        olay = QDragMoveEvent(QPoint(5, dt.viewport().height() - 2), Qt.DropAction.CopyAction, md,
                              Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        dt.dragMoveEvent(olay)
        assert not olay.isAccepted(), "çekmece kendi paketini kabul etmemeli"
        assert bar.value() == 0, "çekmecede kenar otomatik kaydırma kopyası olmamalı"
    finally:
        win.close()


def test_birakma_sonrasi_hedef_ek_gorunur_ve_secili(qapp, tmp_path: Path) -> None:
    """KUSUR-24: çekmeceden uzak eke (EK-13) bırakınca ağaç en üste kaymaz; hedef görünür/seçili."""
    win, _s = _cok_ekli_pencere(tmp_path)
    try:
        qapp.processEvents()
        tree = win.tree
        bar = tree.verticalScrollBar()
        assert bar.maximum() > 0, "ağaç kaydırılabilir olmalı"
        hedef = _ek_ogesi(tree, 13)
        assert hedef is not None, "EK-13 grup satırı ağaçta olmalı"
        bar.setValue(0)                                # kullanıcı en üstte
        qapp.processEvents()
        vp = tree.viewport().rect()
        assert bar.value() == 0, "ölçüm için başlangıçta en üstte"
        assert tree.visualItemRect(hedef).top() >= vp.height(), \
            "ölçüm öncesi EK-13 görünür alanın altında olmalı (ağaç kaydırılabilir)"

        satir = win.drawer.tree.topLevelItem(0)
        md = win.drawer.tree.mimeData([satir])
        tree.itemAt = lambda _pos, _o=hedef: _o        # type: ignore[assignment]
        olay = QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, md,
                          Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        tree.dropEvent(olay)
        assert olay.isAccepted(), "geçerli hedefte bırakma kabul edilmeli"
        qapp.processEvents()

        hedef = _ek_ogesi(tree, 13)                    # refresh sonrası yeni öğe
        r = tree.visualItemRect(hedef)
        assert r.isValid() and r.top() >= 0 and r.bottom() <= vp.height(), \
            f"bırakma sonrası EK-13 satırı görünür olmalı (satır {r.getRect()}, alan {vp.getRect()})"
        assert tree.currentItem() is hedef, "bırakılan hedef ek seçili olmalı"
    finally:
        win.close()


def test_coklu_birakmada_bir_satir_gecersizse_hicbiri_atanmaz(coklu_ekran,
                                                              coklu_oturum: CaseSession) -> None:
    """Aralarından biri eklenemezse hiçbiri atanmaz (atomik) ve kullanıcıya ileti gider (3.7b)."""
    drawer, tree = coklu_ekran
    oturum = coklu_oturum
    kimlikler = [drawer.tree.topLevelItem(i).data(D_NAME, ROLE_SRC) for i in range(2)]
    ogeler = list(kimlikler) + [("olmayan-belge-kimligi", None)]
    ek = oturum.engine.annex_groups()[0].annex_number
    onceki = len(oturum.engine.matching.matches)
    yigin = len(oturum.engine._undo_stack)
    iletiler: list[str] = []
    tree.problemRaised.connect(iletiler.append)

    assert tree.drop_unmatched(ogeler, ek) is False

    assert len(oturum.engine.matching.matches) == onceki, "atomik: hiçbir belge eklenmemeli"
    assert len(oturum.engine._undo_stack) == yigin, "yarım geri alma adımı kalmamalı"
    assert iletiler and "eklenmedi" in iletiler[-1], "kullanıcıya ileti gösterilmeli"
    drawer.refresh()
    assert {d for d, _s in kimlikler} <= {d for d, _s in _cekmece_kimlikleri(drawer)}


def test_agac_ici_tasima_bozulmadi(qapp, oturum: CaseSession) -> None:
    """Mevcut ağaç içi sürükle-bırak (ek↔ek taşıma) çalışmaya devam eder."""
    tree = MatchTree(oturum.engine, session=oturum)
    tree.refresh()
    m = sorted(oturum.engine.matching.matches, key=lambda x: (x.annex_number, x.order_in_annex))[0]
    hedef = 1 if m.annex_number != 1 else 2
    tree.drop_match(m.id, hedef, None)
    assert oturum.engine.match_by_id(m.id).annex_number == hedef


# ------------------------------- KUSUR-18: bırakma sonrası "Geri Al" görünürlüğü
def _eslesmis_pencere(tmp_path: Path, fazla: int = 0):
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
    win = MainWindow(session=s, poll_ollama=False, show_summary=False)
    win.show()
    win.refresh_all()          # analiz sonrası arayüz yenilemesi (ağaç/çekmece dolsun)
    return win, s


def _hedef_ek_satiri(win):
    """Ağaçta belge alt satırı olan ilk ek grubunu (ek numarasıyla) döner."""
    for i in range(win.tree.topLevelItemCount()):
        it = win.tree.topLevelItem(i)
        n = it.data(0, ROLE_ANNEX)
        if n is not None and it.childCount():
            return it, int(n)
    raise AssertionError("ağaçta belge içeren ek grubu bulunmalı")


def _cekmeceden_birak(win, satirlar) -> int:
    """Çekmece satırlarını ağaçtaki hedef eke bırakır (gerçek `dropEvent` yolu).

    Olay ağacın viewport'una gönderilir: `QAbstractScrollArea.viewportEvent` → `dropEvent`.
    Offscreen'de koordinat→öğe eşlemesi güvenilmez; `itemAt` yalnız bu ölçüm için sabitlenir.
    """
    hedef_oge, ek = _hedef_ek_satiri(win)
    md = win.drawer.tree.mimeData(satirlar)
    win.tree.itemAt = lambda _pos, _o=hedef_oge: _o            # type: ignore[assignment]
    olay = QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, md,
                      Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    win.tree.dropEvent(olay)
    assert olay.isAccepted(), "geçerli hedefte bırakma kabul edilmeli"
    return ek


def test_birakma_sonrasi_geri_al_gorunur(qapp, tmp_path: Path) -> None:
    """KUSUR-18: bırakma sonrası Geri Al düğmesi görünür/etkin ve durum çubuğunda ileti var."""
    win, _s = _eslesmis_pencere(tmp_path)
    try:
        # SIRA3I I2: tek Geri Al, işlemin ETKİ BÖLGESİNDE görünür (bu bırakma hedefi ağaç).
        assert win.tree_undo_btn.isVisible() is False, "başlangıçta Geri Al gizli"
        ek = _cekmeceden_birak(win, [win.drawer.tree.topLevelItem(0)])
        qapp.processEvents()
        assert win.tree_undo_btn.isVisible(), "bırakma sonrası Geri Al görünmeli"
        assert win.tree_undo_btn.isEnabled(), "bırakma sonrası Geri Al etkin olmalı"
        metin = win.top_status.text()
        assert f"EK-{ek}" in metin, f"durum çubuğu hedef eki yazmalı: {metin!r}"
        assert "Geri Al" in metin, f"durum çubuğu Geri Al ipucu vermeli: {metin!r}"

        win.tree_undo_btn.click()
        qapp.processEvents()
        assert "geri alındı" in win.top_status.text().lower(), "Geri Al sonrası ileti güncellenmeli"
        assert win.tree_undo_btn.isVisible() is False, "yığın boşalınca düğme gizlenmeli"
    finally:
        win.close()


def test_coklu_birakma_sonrasi_geri_al_gorunur(qapp, tmp_path: Path) -> None:
    """KUSUR-18: çoklu bırakmada da Geri Al görünür; ileti belge sayısını yazar."""
    win, s = _eslesmis_pencere(tmp_path, fazla=3)
    try:
        satirlar = [win.drawer.tree.topLevelItem(i) for i in range(2)]
        kimlikler = [it.data(D_NAME, ROLE_SRC)[0] for it in satirlar]
        ek = _cekmeceden_birak(win, satirlar)
        qapp.processEvents()
        assert win.tree_undo_btn.isVisible(), "çoklu bırakma sonrası Geri Al görünmeli"
        metin = win.top_status.text()
        assert "2 belge" in metin, f"ileti belge sayısını yazmalı: {metin!r}"
        assert f"EK-{ek}" in metin and "Geri Al" in metin

        win.tree_undo_btn.click()
        qapp.processEvents()
        assert not any(m.document_id in kimlikler for m in s.engine.matching.matches), \
            "Geri Al iki belgeyi de geri almalı"
        assert win.tree_undo_btn.isVisible() is False
    finally:
        win.close()


# ---------- KUSUR-26 (SIRA3G G2): kenar otomatik kaydırma satır/olay sınırı + QTimer
def _satir_yuksekligi_px(agac) -> int:
    """Ağaçtaki bir satırın piksel yüksekliği (olay başına sınır bundan ölçülür)."""
    h = agac.sizeHintForRow(0)
    return h if h > 0 else agac.fontMetrics().height() + 10


def test_agac_ve_cekmece_piksel_bazli_kaydirir(qapp, tmp_path: Path) -> None:
    """KUSUR-26: ağaç ve çekmece `ScrollPerPixel` ile kaydırılır (24 „satır“ atlanmaz)."""
    win, _s = _cok_ekli_pencere(tmp_path)
    try:
        qapp.processEvents()
        assert win.tree.verticalScrollMode() == QAbstractItemView.ScrollMode.ScrollPerPixel, \
            "ek ağacı piksel bazlı kaydırmalı"
        assert win.drawer.tree.verticalScrollMode() == QAbstractItemView.ScrollMode.ScrollPerPixel, \
            "çekmece piksel bazlı kaydırmalı"
    finally:
        win.close()


def test_tek_dragmove_olayinda_en_cok_iki_satir_kaydirma(qapp, tmp_path: Path) -> None:
    """KUSUR-26: tek `dragMove` olayında en çok ≈2 satır kaydırılır (alt ve üst kenar)."""
    win, _s = _cok_ekli_pencere(tmp_path)
    try:
        qapp.processEvents()
        tree = win.tree
        vp = tree.viewport()
        bar = tree.verticalScrollBar()
        satir = _satir_yuksekligi_px(tree)
        md = win.drawer.tree.mimeData([win.drawer.tree.topLevelItem(0)])
        sinir = 2 * satir + 1

        bar.setValue(0)
        tree.dragMoveEvent(_surukleme_olayi(tree, vp.height() - 1, md))
        asagi = bar.value()
        assert asagi > 0, "alt kenarda ağaç aşağı kaymalı"
        assert asagi <= sinir, f"tek olayda {asagi} px kaydı: en çok {sinir} px (2 satır) olmalı"

        bar.setValue(min(bar.maximum(), 5 * satir))
        once = bar.value()
        tree.dragMoveEvent(_surukleme_olayi(tree, 1, md))
        yukari = once - bar.value()
        assert yukari > 0, "üst kenarda ağaç yukarı kaymalı"
        assert yukari <= sinir, f"tek olayda {yukari} px kaydı: en çok {sinir} px (2 satır) olmalı"
        tree.dragLeaveEvent(QDragLeaveEvent())      # kaydırmayı durdur
    finally:
        win.close()


def test_kenar_zamanlayicisi_surekli_kaydirir_cikinca_durur(qapp, tmp_path: Path) -> None:
    """KUSUR-26: imleç kenar bölgesinde kaldıkça `QTimer` ile kaydırır; çıkınca durur."""
    win, _s = _cok_ekli_pencere(tmp_path)
    try:
        qapp.processEvents()
        tree = win.tree
        vp = tree.viewport()
        bar = tree.verticalScrollBar()
        satir = _satir_yuksekligi_px(tree)
        md = win.drawer.tree.mimeData([win.drawer.tree.topLevelItem(0)])

        bar.setValue(0)
        tree.dragMoveEvent(_surukleme_olayi(tree, vp.height() - 2, md))
        ilk = bar.value()
        assert ilk > 0
        QTest.qWait(300)                             # birkaç zamanlayıcı tiki
        sonra = bar.value()
        assert sonra > ilk + 2 * satir, \
            f"zamanlayıcı birden çok tikte kaydırmalı (ilk {ilk} px → sonra {sonra} px)"

        tree.dragMoveEvent(_surukleme_olayi(tree, vp.height() // 2, md))   # kenardan çık
        durum = bar.value()
        QTest.qWait(200)
        assert bar.value() == durum, "kenardan çıkınca kaydırma durmalı"

        tree.dragLeaveEvent(QDragLeaveEvent())
    finally:
        win.close()


def test_kenarda_kaydirip_uzak_eke_birakma_dogru_eke_duser(qapp, tmp_path: Path) -> None:
    """KUSUR-26: kenarda kaydırıp EK-13'e bırakma yanlış eke (EK-4/EK-7) düşmez."""
    win, s = _cok_ekli_pencere(tmp_path)
    try:
        qapp.processEvents()
        tree = win.tree
        vp = tree.viewport()
        bar = tree.verticalScrollBar()
        ek13 = _ek_ogesi(tree, 13)
        assert ek13 is not None, "EK-13 grup satırı ağaçta olmalı"
        bar.setValue(0)
        qapp.processEvents()
        assert tree.visualItemRect(ek13).top() >= vp.height(), "ölçüm öncesi EK-13 görünmemeli"

        satir = win.drawer.tree.topLevelItem(0)
        doc_id = satir.data(D_NAME, ROLE_SRC)[0]
        md = win.drawer.tree.mimeData([satir])

        # gerçek sürükleme olayları + zamanlayıcı: imleç alt kenarda dururken ağaç kayar
        for _ in range(80):
            tree.dragMoveEvent(_surukleme_olayi(tree, vp.height() - 2, md))
            QTest.qWait(20)
            r = tree.visualItemRect(_ek_ogesi(tree, 13))
            if r.isValid() and r.top() >= 0 and r.bottom() <= vp.height():
                break
        ek13 = _ek_ogesi(tree, 13)
        r = tree.visualItemRect(ek13)
        assert r.isValid() and r.top() >= 0 and r.bottom() <= vp.height(), \
            f"otomatik kaydırma EK-13'ü görünür alana getirmeli (satır {r.getRect()})"

        nokta = QPoint(vp.width() // 2, r.center().y())
        oge = tree.itemAt(nokta)
        assert oge is not None and tree.hedef_ek(oge) == 13, \
            "imlecin altındaki satır EK-13 olmalı (kaydırma miktarı doğru)"
        olay = QDropEvent(QPointF(nokta), Qt.DropAction.CopyAction, md,
                          Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        tree.dropEvent(olay)
        assert olay.isAccepted(), "geçerli hedefte bırakma kabul edilmeli"
        qapp.processEvents()
        ekler = [m.annex_number for m in s.engine.matching.matches if m.document_id == doc_id]
        assert ekler == [13], f"belge yalnız EK-13'e atanmalı: {ekler}"
    finally:
        win.close()


# ---------- KUSUR-21 (SIRA3G G3): boş/az satırlı çekmece, yatay kaydırma, bırakma görünürlüğü
def _cekmeceyi_bosalt(win, qapp) -> None:
    """Çekmecedeki bütün satırları GERÇEK bırakma yolundan (dropEvent) ek ağacına aktarır."""
    for _ in range(30):                       # güvenlik üst sınırı: sonsuz döngü olmasın
        if win.drawer.tree.topLevelItemCount() == 0:
            break
        satirlar = [win.drawer.tree.topLevelItem(i)
                    for i in range(win.drawer.tree.topLevelItemCount())]
        _cekmeceden_birak(win, satirlar)
        qapp.processEvents()
        qapp.processEvents()


def test_bos_cekmece_az_yer_kaplar_agaca_yer_kalir(qapp, tmp_path: Path) -> None:
    """KUSUR-21a: boş çekmece 1280×720'de ≤ 80 px; ek ağacına ≥ 200 px kalır."""
    win, _s = _eslesmis_pencere(tmp_path)
    try:
        win.resize(1280, 720)
        win.show()
        qapp.processEvents()
        _cekmeceyi_bosalt(win, qapp)
        assert win.drawer.satir_sayisi() == 0, "çekmece boşaltılmalı (gerçek bırakma yolu)"
        assert win.drawer.is_open(), "boş çekmece açık kalır (yalnız küçülür)"
        assert win.drawer.bos_mesaj.isVisible(), "boş çekmecede boş mesajı görünmeli"
        assert win.drawer.tree.isVisible() is False, "boş çekmecede liste gizlenmeli"
        print("OLCUM", win.center.sizes(), "cekmece", win.drawer.height(),
              "tree vp", win.tree.viewport().height())
        assert win.drawer.height() <= 80, f"boş çekmece {win.drawer.height()} px > 80 px"
        assert win.tree.viewport().height() >= 200, \
            f"ağaç görünür alanı {win.tree.viewport().height()} px < 200 px"
    finally:
        win.close()


def test_cekmecede_yatay_kaydirma_cubugu_cikmaz(qapp, tmp_path: Path) -> None:
    """KUSUR-21b: dar pencerede (1180 px) çekmecede yatay kaydırma çubuğu çıkmaz."""
    win, _s = _eslesmis_pencere(tmp_path, fazla=4)
    try:
        win.resize(1180, 720)
        win.show()
        qapp.processEvents()
        qapp.processEvents()
        win.drawer.set_open(True)
        qapp.processEvents()
        tree = win.drawer.tree
        assert win.drawer.satir_sayisi() > 0, "ölçüm için çekmecede satır olmalı"
        assert tree.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff, \
            "çekmecede yatay kaydırma kapalı olmalı"
        assert tree.horizontalScrollBar().isVisible() is False, \
            "yatay kaydırma çubuğu görünmemeli"
        toplam = sum(tree.header().sectionSize(c) for c in range(tree.header().count()))
        assert toplam <= tree.viewport().width(), \
            f"sütun toplamı {toplam} px > görünür alan {tree.viewport().width()} px"
        assert tree.header().sectionSize(D_NAME) >= 80, "“Dosya” sütunu ≥ 80 px kalmalı"
    finally:
        win.close()


def test_birakma_sonrasi_eklenen_alt_satir_tam_gorunur(qapp, tmp_path: Path) -> None:
    """KUSUR-21c: bırakma sonrası hedef ek satırı ve eklenen ALT satır kırpılmaz."""
    win, _s = _cok_ekli_pencere(tmp_path)
    try:
        qapp.processEvents()
        tree = win.tree
        bar = tree.verticalScrollBar()
        bar.setValue(0)                       # kullanıcı en üstte: EK-13 görünmüyor
        qapp.processEvents()
        hedef = _ek_ogesi(tree, 13)
        assert hedef is not None
        md = win.drawer.tree.mimeData([win.drawer.tree.topLevelItem(0)])
        tree.itemAt = lambda _pos, _o=hedef: _o      # type: ignore[assignment]
        olay = QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, md,
                          Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        tree.dropEvent(olay)
        assert olay.isAccepted(), "geçerli hedefte bırakma kabul edilmeli"
        qapp.processEvents()
        hedef = _ek_ogesi(tree, 13)
        vp = tree.viewport().rect()
        r = tree.visualItemRect(hedef)
        assert r.isValid() and r.top() >= 0 and r.bottom() <= vp.height(), \
            f"hedef ek satırı tam görünmeli (satır {r.getRect()}, alan {vp.getRect()})"
        assert hedef.childCount() >= 1, "bırakılan belge hedef ekte alt satır olmalı"
        for i in range(hedef.childCount()):
            rc = tree.visualItemRect(hedef.child(i))
            assert rc.isValid() and rc.top() >= 0 and rc.bottom() <= vp.height(), \
                (f"eklenen alt satır {i} kırpılmamalı (satır {rc.getRect()}, "
                 f"alan {vp.getRect()})")
    finally:
        win.close()


def _islem_dugmesi(tree, oge, ad: str) -> QToolButton:
    """Satırın “İşlem” sütunundaki (✓/✕) gerçek düğmesi."""
    cubuk = tree.itemWidget(oge, C_ACT)
    dugme = cubuk.findChild(QToolButton, ad) if cubuk is not None else None
    assert dugme is not None, f"işlem düğmesi ({ad}) bulunamadı"
    return dugme


def test_geri_alma_iletisi_onay_red_sonrasi_korunur(qapp, tmp_path: Path) -> None:
    """KUSUR-21d: onay/red sonrası son bırakma etiketi “geri alındı” iletisini ezmez."""
    # İki ayrı bırakma için çekmecede en az 2 satır gerekir (1 satırlı çekmece ilk bırakmada boşalır).
    win, s = _eslesmis_pencere(tmp_path, fazla=2)
    try:
        # İKİ ayrı bırakma: birini geri alınca yığın dolu kalır (can_undo = True).
        _cekmeceden_birak(win, [win.drawer.tree.topLevelItem(0)])
        qapp.processEvents()
        _cekmeceden_birak(win, [win.drawer.tree.topLevelItem(0)])
        qapp.processEvents()
        assert len(s.engine._undo_stack) >= 2, "iki bırakma iki geri alma adımı bırakmalı"

        # SIRA3I I2: çekmeceden ağaca bırakma AĞACI etkiler → Geri Al ağaç kartı başlığında.
        win.tree_undo_btn.click()
        qapp.processEvents()
        assert "geri alındı" in win.top_status.text().lower(), \
            f"Geri Al sonrası ileti yazılmalı: {win.top_status.text()!r}"
        assert win.ctl.can_undo, "ölçüm için geri alma yığını boş olmamalı"

        hedef, _ek = _hedef_ek_satiri(win)
        satir = hedef.child(0)
        mid = satir.data(0, ROLE_MATCH)
        QTest.mouseClick(_islem_dugmesi(win.tree, satir, "no"), Qt.MouseButton.LeftButton)
        qapp.processEvents()
        qapp.processEvents()
        assert s.engine.match_by_id(mid).status == MatchStatus.USER_REJECTED, \
            "reddetme gerçekten uygulanmalı (olay yolu çalışsın)"
        metin = win.top_status.text()
        assert "geri alındı" in metin.lower(), \
            f"onay/red iletisi “geri alındı”yı ezmemeli: {metin!r}"
        assert "Geri Al: Ctrl+Z" not in metin, \
            f"eski bırakma etiketi yeniden yazılmamalı: {metin!r}"
    finally:
        win.close()
