"""SIRA3H H3 — Belgeler arasına bırakmada belirgin çizgi + satır aralığı açılması (3.B(b)).

Kullanıcı bulgusu: ağaç içinde bir belgeyi iki belge ARASINA sürüklerken ekleme çizgisi ince ve
silikti; satırlar arasında görsel bir açılma yoktu (imlecin nereye bırakacağı zor seçiliyordu).

Bu dosya olayı GERÇEK yoldan yeniden üretir: `MainWindow` (show() edilmiş, yapay dava), ağacın
KENDİ ürettiği MIME paketi (ağaç içi taşıma) ağacın viewport'una `DragMove` (→ `Drop` /
`DragLeave`) olarak GÖNDERİLİR (`QAbstractScrollArea.viewportEvent` → `MatchTree.dragMoveEvent`).
Ölçüm `visualItemRect` geometrisi + `viewport().grab()` pikselleriyle yapılır; iç fonksiyon
(`_birakma_guncelle`, `_aralik_animasyonu` …) doğrudan çağrılmaz.

Offscreen; Ollama/Tesseract gerekmez (`use_llm=False, ocr=False`).
"""

from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtCore import QPointF, Qt  # noqa: E402
from PyQt6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from src.models.schemas import SessionStage  # noqa: E402
from src.session import CaseSession  # noqa: E402
from src.ui.widgets.match_tree import C_NAME, ROLE_ANNEX, ROLE_MATCH, ROW_H  # noqa: E402
from tests._session_yardim import belge_pdf, dava_kur  # noqa: E402

ARALIK_EN_AZ = 8      # açılması beklenen satır aralığı (px) — görev: ≈8–12 px
ARALIK_EN_COK = 14    # animasyon yumuşak; üst sınır biraz esnek
CIZGI_KALINLIK = 3    # ekleme çizgisi en az 3 px olmalı


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _pencere(tmp_path: Path, fazla: int = 2, gruba: int = 2):
    """Ana pencere + yapay oturum; EK-1'de en az 3 belge satırı olacak şekilde kurulur."""
    from src.ui.main_window import MainWindow

    dilekce, klasor = dava_kur(tmp_path)
    for i in range(1, fazla + 1):
        belge_pdf(klasor / f"fazla_{i}.pdf",
                  [f"FAZLA BELGE {i}", "Bu belge dilekçede geçmiyor.", f"Tarih: {i:02d}.07.2026"])
    s = CaseSession(use_llm=False, ocr=False)
    s.open_case(dilekce, klasor, tmp_path / "cikti")
    s.analyze()
    s.decide()
    s.index()
    s.match()
    assert s.stage == SessionStage.MATCHED
    ogeler = [(u.document_id, u.segment_id)
              for u in s.engine.matching.unmatched_documents][:gruba]
    assert len(ogeler) == gruba, "çekmecede yeterli belge olmalı"
    s.assign_many(1, ogeler)      # oturum üzerinden yazma (geri alınabilir)
    win = MainWindow(session=s, poll_ollama=False, show_summary=False)
    win.show()
    win.refresh_all()
    win.resize(1280, 720)
    return win, s


def _dolu_grup(tree, en_az: int = 3):
    """En çok belge satırı olan ek grubu (en az `en_az` belgeli)."""
    en, n = None, -1
    for i in range(tree.topLevelItemCount()):
        it = tree.topLevelItem(i)
        if it.childCount() > n:
            en, n = it, it.childCount()
    assert en is not None and n >= en_az, f"en az {en_az} belgeli bir ek grubu bulunmalı"
    return en


def _satirlar(grup) -> list:
    return [grup.child(i) for i in range(grup.childCount())]


def _grup_bul(tree, ek: int):
    """Ek numarasına göre grup satırı — yenilenmeden (`refresh`) sonra öğe nesneleri değişir."""
    for i in range(tree.topLevelItemCount()):
        it = tree.topLevelItem(i)
        if it.data(C_NAME, ROLE_ANNEX) == ek:
            return it
    raise AssertionError(f"EK-{ek} grubu bulunamadı")


def _araliklar(tree, satirlar: list) -> list[int]:
    """Ardışık belge satırları arasına AÇILAN ek aralık (px) — görünen geometriden ölçülür.

    Açılan aralık, çizginin üstündeki satırın boyu büyütülerek (`sizeHint`) oluşturulur: satırın ALT
    kenarı aşağı kayar ve alttaki satırlar da onunla birlikte iner. Bu yüzden ölçü, iki satırın üst
    kenarları arasındaki mesafenin normal satır boyundan (``ROW_H``) fazlasıdır: sürükleme yokken 0,
    aralık açıkken ≈8–12 px.
    """
    return [tree.visualItemRect(satirlar[i + 1]).top() - tree.visualItemRect(satirlar[i]).top() - ROW_H
            for i in range(len(satirlar) - 1)]


def _ic_mime(tree, oge):
    """Ağacın KENDİ ürettiği MIME (ağaç içi taşıma paketi)."""
    tree.setCurrentItem(oge)
    return tree.mimeData([oge])


def _nokta_ic(tree, oge, oran: float = 0.4) -> QPointF:
    """Satırın içinde, üstten `oran` kadar aşağıda bir viewport noktası."""
    r = tree.visualItemRect(oge)
    assert r.isValid() and r.height() > 0, "satır görünür olmalı"
    return QPointF(r.center().x(), r.top() + max(2, int(r.height() * oran)))


def _surukle(qapp, tree, md, nokta: QPointF) -> None:
    """Gerçek olay yolu: viewport'a sırayla DragEnter + DragMove gönderilir.

    Qt sürükleme durumunu `DragEnter` ile açar; yalnız `DragMove` gönderilirse olay
    `MatchTree.dragMoveEvent`'a hiç ulaşmaz (ölçüm boş çıkardı).
    """
    vp = tree.viewport()
    QApplication.sendEvent(vp, QDragEnterEvent(nokta.toPoint(), Qt.DropAction.MoveAction, md,
                                               Qt.MouseButton.LeftButton,
                                               Qt.KeyboardModifier.NoModifier))
    qapp.processEvents()
    QApplication.sendEvent(vp, QDragMoveEvent(nokta.toPoint(), Qt.DropAction.MoveAction, md,
                                              Qt.MouseButton.LeftButton,
                                              Qt.KeyboardModifier.NoModifier))
    qapp.processEvents()
    QTest.qWait(260)      # animasyon (100–150 ms) tamamlansın


def _birak(qapp, tree, md, nokta: QPointF) -> None:
    vp = tree.viewport()
    QApplication.sendEvent(vp, QDropEvent(nokta, Qt.DropAction.MoveAction, md,
                                          Qt.MouseButton.LeftButton,
                                          Qt.KeyboardModifier.NoModifier))
    qapp.processEvents()
    QTest.qWait(260)


def _ayril(qapp, tree) -> None:
    QApplication.sendEvent(tree.viewport(), QDragLeaveEvent())
    qapp.processEvents()
    QTest.qWait(260)


def _mid(oge) -> str | None:
    return oge.data(C_NAME, ROLE_MATCH) if oge is not None else None


def _sirali_midler(grup) -> list[str]:
    return [m for m in (_mid(grup.child(i)) for i in range(grup.childCount())) if m]


def _mavi_kosu(tree, y_bas: int, y_son: int, x: int) -> int:
    """`x` sütununda, [y_bas, y_son] aralığındaki bitişik koyu (vurgu) piksel koşusunun uzunluğu."""
    tree.viewport().repaint()
    img = tree.viewport().grab().toImage()
    en_uzun = 0
    simdiki = 0
    for y in range(max(0, y_bas), min(img.height(), y_son)):
        c = img.pixelColor(x, y)
        mavi = max(c.red(), c.green(), c.blue()) < 90   # vurgu tek renkli temada koyu grafit
        simdiki = simdiki + 1 if mavi else 0
        en_uzun = max(en_uzun, simdiki)
    return en_uzun


# ------------------------------------------------- H3: aralık açılır + kalın çizgi
def test_iki_belge_arasina_suruklemede_aralik_acilir(qapp, tmp_path: Path) -> None:
    """İmleç iki belge satırı arasındayken satır aralığı yumuşakça açılır (≈8–12 px)."""
    win, _s = _pencere(tmp_path)
    try:
        tree = win.tree
        grup = _dolu_grup(tree)
        tree.scrollToItem(grup)
        qapp.processEvents()
        satirlar = _satirlar(grup)
        once = _araliklar(tree, satirlar)
        assert max(once) <= 2, f"başlangıçta satırlar arasında boşluk olmamalı ({once})"

        md = _ic_mime(tree, satirlar[0])
        nokta = _nokta_ic(tree, satirlar[1])          # 1. ile 2. belge satırı arasına doğru
        _surukle(qapp, tree, md, nokta)

        sonra = _araliklar(tree, satirlar)
        fark = max(sonra) - max(once)
        assert fark >= ARALIK_EN_AZ, f"satır aralığı açılmalı (fark {fark} px, {sonra})"
        assert fark <= ARALIK_EN_COK, f"aralık 8–12 px'te kalmalı (fark {fark} px, {sonra})"
        # Açılan aralık imlecin bulunduğu sınırda olmalı (ilk iki satır arası ya da hemen yanı).
        assert sonra.index(max(sonra)) in (0, 1), f"aralık imlecin yanında açılmalı ({sonra})"
    finally:
        win.close()


@pytest.mark.skipif(sys.platform == "darwin", reason="Piksel ölçüsü Windows görünümüne göre; Mac'te gerçek ekranda bakılacak")
def test_birakma_cizgisi_kalin_ve_vurgu_renginde(qapp, tmp_path: Path) -> None:
    """Ekleme çizgisi en az 3 px kalınlıkta ve vurgu renginde (QSS'ten bağımsız) çizilir."""
    win, _s = _pencere(tmp_path)
    try:
        tree = win.tree
        grup = _dolu_grup(tree)
        tree.scrollToItem(grup)
        qapp.processEvents()
        satirlar = _satirlar(grup)
        x = tree.viewport().width() // 2
        once = _mavi_kosu(tree, tree.visualItemRect(satirlar[0]).top(),
                          tree.visualItemRect(satirlar[-1]).bottom(), x)
        assert once <= 1, "sürükleme yokken vurgu çizgisi olmamalı"

        md = _ic_mime(tree, satirlar[0])
        _surukle(qapp, tree, md, _nokta_ic(tree, satirlar[1]))

        r0 = tree.visualItemRect(satirlar[0])
        r1 = tree.visualItemRect(satirlar[1])
        kosu = _mavi_kosu(tree, r0.top(), r1.bottom() + 4, x)
        assert kosu >= CIZGI_KALINLIK, f"ekleme çizgisi ≥{CIZGI_KALINLIK} px olmalı (ölçülen {kosu})"
    finally:
        win.close()


def test_ayrilinca_ve_birakinca_aralik_kapanir(qapp, tmp_path: Path) -> None:
    """İmleç ayrılınca aralık eski hâline döner; bırakınca da kapanır ve belge doğru yere düşer."""
    win, _s = _pencere(tmp_path)
    try:
        tree = win.tree
        grup = _dolu_grup(tree)
        tree.scrollToItem(grup)
        qapp.processEvents()
        satirlar = _satirlar(grup)
        once = _araliklar(tree, satirlar)
        md = _ic_mime(tree, satirlar[0])
        nokta = _nokta_ic(tree, satirlar[1])

        _surukle(qapp, tree, md, nokta)
        assert max(_araliklar(tree, satirlar)) - max(once) >= ARALIK_EN_AZ

        _ayril(qapp, tree)                    # imleç ağaçtan ayrıldı
        assert max(_araliklar(tree, satirlar)) - max(once) <= 1, "ayrılınca aralık kapanmalı"
        assert [tree.visualItemRect(s).height() for s in satirlar] == [ROW_H] * len(satirlar)

        # yeniden sürükle ve bırak: aralık kapanmalı, belge hedefe komşu konmalı
        ek_no = grup.data(C_NAME, ROLE_ANNEX)
        md = _ic_mime(tree, satirlar[0])
        suruklenen = _mid(satirlar[0])
        hedef = _mid(satirlar[1])
        _surukle(qapp, tree, md, nokta)
        _birak(qapp, tree, md, nokta)

        grup = _grup_bul(tree, ek_no)        # bırakma sonrası ağaç yeniden kurulur
        yeni = _satirlar(grup)
        assert [tree.visualItemRect(s).height() for s in yeni] == [ROW_H] * len(yeni), \
            "bırakınca satır aralığı eski değerine dönmeli"
        assert max(_araliklar(tree, yeni)) <= 2, "bırakınca satır aralığı kapanmalı"
        midler = _sirali_midler(grup)
        assert suruklenen in midler and hedef in midler
        assert abs(midler.index(suruklenen) - midler.index(hedef)) == 1, \
            f"belge hedefe komşu konumda olmalı ({midler})"
    finally:
        win.close()
