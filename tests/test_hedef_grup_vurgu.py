"""SIRA3H H2 — Bırakma hedefinin TÜM grubu koyulaşır (3.B(a)).

Kullanıcı bulgusu: çekmeceden sürüklerken yalnız hedef ek BAŞLIK satırı boyanıyordu; ek altındaki
belge/alt belge satırları hedef olduğu hâlde hiç belirginleşmiyordu ve başlık kaydırmayla görünür
alan dışında kalınca hiçbir vurgu görünmüyordu.

Bu dosya olayı GERÇEK yoldan yeniden üretir: `MainWindow` (show() edilmiş, yapay dava), çekmece
ağacının ürettiği MIME paketi ağacın viewport'una `DragEnter` → `DragMove` (→ `Drop`) olarak
GÖNDERİLİR (`QAbstractScrollArea.viewportEvent` → `MatchTree.dragMoveEvent`); iç fonksiyon
(`_vurgula`/`_vurguyu_ciz`) doğrudan çağrılmaz. Ölçüm `viewport().grab()` ile EKRANDAKİ gerçek
piksellerden yapılır (QSS'in çizdiği görüntü).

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
from PyQt6.QtWidgets import QAbstractItemView, QApplication  # noqa: E402

from src.models.schemas import SessionStage  # noqa: E402
from src.session import CaseSession  # noqa: E402
from src.ui import style  # noqa: E402
from src.ui.widgets.common import unmatched_mime_coz  # noqa: E402
from src.ui.widgets.match_tree import C_NAME, ROLE_ANNEX  # noqa: E402
from tests._session_yardim import belge_pdf, dava_kur  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _pencere(tmp_path: Path, fazla: int = 0, gruba: int = 0):
    """Ana pencere + yapay oturum; `gruba` kadar fazladan belge EK-1'e atanır."""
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
    if gruba:
        ogeler = [(u.document_id, u.segment_id)
                  for u in s.engine.matching.unmatched_documents][:gruba]
        assert len(ogeler) == gruba, "çekmecede yeterli belge olmalı"
        s.assign_many(1, ogeler)      # oturum üzerinden yazma (geri alınabilir)
    win = MainWindow(session=s, poll_ollama=False, show_summary=False)
    win.show()
    win.refresh_all()
    return win, s


def _en_buyuk_grup(tree):
    """En çok belge satırı olan ek grubu (hedef)."""
    en, n = None, -1
    for i in range(tree.topLevelItemCount()):
        it = tree.topLevelItem(i)
        if it.childCount() > n:
            en, n = it, it.childCount()
    assert en is not None and n >= 2, "en az 2 belgeli bir ek grubu bulunmalı"
    return en


def _ek_grubu(tree, ek: int):
    """Verilen ek numarasının grup satırı."""
    for i in range(tree.topLevelItemCount()):
        it = tree.topLevelItem(i)
        if int(it.data(C_NAME, ROLE_ANNEX) or 0) == int(ek):
            return it
    raise AssertionError(f"EK-{ek} grup satırı bulunmalı")


def _drag_mime(win):
    """Çekmecedeki (kalan) bir satırın gerçek MIME paketi."""
    dt = win.drawer.tree
    assert dt.topLevelItemCount() >= 1, "sürüklenecek en az bir çekmece satırı kalmalı"
    return dt.mimeData([dt.topLevelItem(0)])


def _nokta(tree, oge) -> QPointF:
    r = tree.visualItemRect(oge)
    assert r.isValid() and r.height() > 0, "hedef satır görünür olmalı"
    return QPointF(r.center())


def _surukle(win, oge) -> QPointF:
    """Gerçek olay yolu: viewport'a DragEnter + DragMove gönderilir (imleç `oge` üzerinde)."""
    tree = win.tree
    vp = tree.viewport()
    md = _drag_mime(win)
    nokta = _nokta(tree, oge)
    QApplication.sendEvent(vp, QDragEnterEvent(nokta.toPoint(), Qt.DropAction.CopyAction, md,
                                               Qt.MouseButton.LeftButton,
                                               Qt.KeyboardModifier.NoModifier))
    QApplication.sendEvent(vp, QDragMoveEvent(nokta.toPoint(), Qt.DropAction.CopyAction, md,
                                              Qt.MouseButton.LeftButton,
                                              Qt.KeyboardModifier.NoModifier))
    QApplication.processEvents()
    return nokta


def _ayril(win) -> None:
    QApplication.sendEvent(win.tree.viewport(), QDragLeaveEvent())
    QApplication.processEvents()


def _satir_pikselleri(tree, oge) -> list[tuple[int, int, int]]:
    """Satırın viewport'taki gerçek pikselleri (`grab()`); satır görünmüyorsa boş liste."""
    tree.viewport().repaint()
    img = tree.viewport().grab().toImage()
    k = tree.visualItemRect(oge).intersected(tree.viewport().rect())
    if k.isEmpty() or k.height() < 6 or k.width() < 20:
        return []
    return [img.pixelColor(x, y).getRgb()[:3]
            for y in range(k.top() + 2, k.bottom() - 1, 2) for x in range(6, k.width() - 6, 5)]


def _ort_renk(px: list[tuple[int, int, int]]) -> tuple[float, float, float]:
    """Piksel kümesinin ortalama RGB rengi."""
    assert px, "karşılaştırılacak pikseller olmalı"
    n = len(px)
    return (sum(p[0] for p in px) / n, sum(p[1] for p in px) / n, sum(p[2] for p in px) / n)


def _ort_fark(a: list[tuple[int, int, int]], b: list[tuple[int, int, int]]) -> float:
    """İki görüntünün ortalama kanal farkı (0-765).

    Pikseller tek tek eşleştirilmez: sürükleme başlarken pencere/alt bilgi yerleşimi birkaç
    piksel değişebiliyor ve viewport'un ALT satırı kırpılabiliyor (piksel sayısı azalıyor).
    Ortalama renk karşılaştırması bu kırpılmadan etkilenmez; zemin tonu değişimi ölçülür.
    """
    ra, rb = _ort_renk(a), _ort_renk(b)
    return abs(ra[0] - rb[0]) + abs(ra[1] - rb[1]) + abs(ra[2] - rb[2])


def _koyuluk(px: list[tuple[int, int, int]]) -> float:
    """Piksellerin ortalama koyuluğu (0 beyaz … 255 siyah); vurgu tek renkli temada zemini koyulaştırır."""
    assert px
    return sum(255 - (p[0] + p[1] + p[2]) / 3 for p in px) / len(px)


def _gorunur_cocuklar(tree, grup) -> list:
    """Viewport'ta TAM ölçülebilecek (kenarda kırpılmamış) alt satırlar."""
    vp = tree.viewport().rect()
    out = []
    for i in range(grup.childCount()):
        c = grup.child(i)
        k = tree.visualItemRect(c).intersected(vp)
        if k.height() >= 14:
            out.append(c)
    return out


# --------------------------------------------------------------- H2: tüm grup boyanır
def test_hedef_grubun_basligi_ve_tum_belgeleri_vurgulanir(qapp, tmp_path: Path) -> None:
    """Sürükleme sırasında hedef ek başlığı VE altındaki belge satırları belirgin boyanır (3.B(a))."""
    win, _s = _pencere(tmp_path, fazla=2, gruba=2)      # EK-1'de 3 belge satırı
    try:
        win.resize(1280, 720)
        qapp.processEvents()
        win.tree.setStyleSheet(style.QSS)               # gerçek uygulama QSS'i (zemin fırçasını ezer)
        tree = win.tree
        grup = _en_buyuk_grup(tree)
        tree.scrollToItem(grup)
        qapp.processEvents()

        cocuklar = _gorunur_cocuklar(tree, grup)
        assert len(cocuklar) >= 2, "hedef grupta görünür en az 2 belge satırı olmalı"
        once_baslik = _satir_pikselleri(tree, grup)
        once = [(c, _satir_pikselleri(tree, c)) for c in cocuklar]
        assert once_baslik and all(px for _c, px in once)

        _surukle(win, cocuklar[0])                      # imleç hedefin BELGE satırında

        assert win.tree._vurgu_oge is grup, "hedef ek grubu işaretlenmeli"
        sonra_baslik = _satir_pikselleri(tree, grup)
        fark_baslik = _ort_fark(once_baslik, sonra_baslik)

        for c, px in once:
            sonra = _satir_pikselleri(tree, c)
            fark = _ort_fark(px, sonra)
            assert fark >= 12, f"belge satırı belirgin boyanmalı (ortalama fark {fark:.1f})"
            assert _koyuluk(sonra) - _koyuluk(px) >= 8, "belge satırı zemininde vurgu rengi görünmeli"
        assert fark_baslik >= 20, f"başlık satırı da koyulaşmalı (ortalama fark {fark_baslik:.1f})"
        assert fark_baslik > _ort_fark(once[0][1], _satir_pikselleri(tree, once[0][0])), \
            "başlık satırı belge satırlarından daha koyu olmalı"

        _ayril(win)                                     # ayrılınca temizlenir
        assert win.tree._vurgu_oge is None
        for c, px in once:
            temiz = _satir_pikselleri(tree, c)
            assert _ort_fark(px, temiz) <= 3, "ayrılınca belge satırı eski hâline dönmeli"
        assert _ort_fark(once_baslik, _satir_pikselleri(tree, grup)) <= 3
    finally:
        win.close()


@pytest.mark.skipif(sys.platform == "darwin", reason="Piksel ölçüsü Windows görünümüne göre; Mac'te gerçek ekranda bakılacak")
def test_baslik_kaydirma_disindayken_belge_satirlari_boyal(qapp, tmp_path: Path) -> None:
    """≥15 belgeli ekte başlık görünür alan dışında olsa da görünen belge satırları boyalı kalır."""
    win, _s = _pencere(tmp_path, fazla=30, gruba=24)
    try:
        win.resize(1280, 720)
        qapp.processEvents()
        tree = win.tree
        grup = _en_buyuk_grup(tree)
        assert grup.childCount() >= 15, "uzun ek grubu kurulmalı"

        # Bloğun ortasına kaydır: başlık viewport'un ÜSTÜNDE kalsın, altında belge satırları kalsın.
        tree.scrollToItem(grup.child(grup.childCount() // 2),
                          QAbstractItemView.ScrollHint.PositionAtTop)
        qapp.processEvents()
        vp = tree.viewport().rect()
        baslik_k = tree.visualItemRect(grup).intersected(vp)
        assert baslik_k.height() == 0, "başlık satırı görünür alan dışında olmalı (ölçüm koşulu)"

        cocuklar = _gorunur_cocuklar(tree, grup)
        assert len(cocuklar) >= 3, "görünür alanda en az 3 belge satırı olmalı"
        once = [(c, _satir_pikselleri(tree, c)) for c in cocuklar]
        assert all(px for _c, px in once)

        _surukle(win, cocuklar[1])

        for c, px in once:
            sonra = _satir_pikselleri(tree, c)
            assert _ort_fark(px, sonra) >= 12, "başlık görünmese de belge satırı boyanmalı"
            assert _koyuluk(sonra) - _koyuluk(px) >= 8, "vurgu zemini görünmeli"
        _ayril(win)
        for c, px in once:
            # Eşik 8: sürükleme sonrası viewport birkaç piksel kısalabildiği için alt satırın
            # örneklemi kırpılabiliyor (ortalama renkte ~6 birimlik oynama); vurgu farkı ≥12.
            assert _ort_fark(px, _satir_pikselleri(tree, c)) <= 8, "ayrılınca belge satırı eski hâline dönmeli"
    finally:
        win.close()


def test_koyu_temada_da_vurgu_gorunur(qapp, tmp_path: Path) -> None:
    """Koyu zemin/QSS altında da hedef belge satırları yüksek karşıtlıkla boyanır."""
    win, _s = _pencere(tmp_path, fazla=2, gruba=2)
    try:
        win.resize(1280, 720)
        qapp.processEvents()
        tree = win.tree
        tree.setStyleSheet(
            "QTreeWidget { background: #1E1E1E; color: #E0E0E0; }"
            "QTreeWidget::item { background: #1E1E1E; color: #E0E0E0; }"
            "QHeaderView::section { background: #2A2A2A; color: #E0E0E0; }")
        grup = _en_buyuk_grup(tree)
        tree.scrollToItem(grup)
        qapp.processEvents()
        cocuklar = _gorunur_cocuklar(tree, grup)
        assert cocuklar
        once = [(c, _satir_pikselleri(tree, c)) for c in cocuklar]

        _surukle(win, cocuklar[0])

        for c, px in once:
            sonra = _satir_pikselleri(tree, c)
            assert _ort_fark(px, sonra) >= 10, "koyu temada da zemin değişmeli"
            # Tek renkli (siyah) vurgu koyu zeminde yalnız zemin farkıyla sınanır (uygulama açık temalıdır).
        _ayril(win)
    finally:
        win.close()


def test_birakma_sonrasi_vurgu_temizlenir_ve_belge_atanir(qapp, tmp_path: Path) -> None:
    """Bırakınca vurgu temizlenir; belge hedef eke geçer (tek adım)."""
    win, s = _pencere(tmp_path, fazla=2, gruba=2)
    try:
        win.resize(1280, 720)
        qapp.processEvents()
        tree = win.tree
        grup = _en_buyuk_grup(tree)
        ek = int(grup.data(C_NAME, ROLE_ANNEX))
        tree.scrollToItem(grup)
        qapp.processEvents()
        cocuklar = _gorunur_cocuklar(tree, grup)
        once = [(c, _satir_pikselleri(tree, c)) for c in cocuklar]

        nokta = _surukle(win, cocuklar[0])
        md = _drag_mime(win)
        atilan = [d for d, _seg in unmatched_mime_coz(md)]
        olay = QDropEvent(nokta, Qt.DropAction.CopyAction, md,
                          Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(win.tree.viewport(), olay)
        qapp.processEvents()
        assert olay.isAccepted(), "geçerli hedefe bırakma kabul edilmeli"
        assert tree._vurgu_oge is None, "bırakınca vurgu temizlenmeli"
        assert tree._vurgu_satirlari() == [], "bırakınca vurgu çizimi bitmeli (paintEvent boş)"
        assert once and all(px for _c, px in once)
        # Ağaç yeniden kuruldu (eski satır nesneleri silindi): yeni hedef ek görünür olmalı.
        yeni = _ek_grubu(tree, ek)
        assert _gorunur_cocuklar(tree, yeni), "bırakma sonrası hedef ek görünür olmalı"
        assert any(m.annex_number == ek and m.document_id in atilan
                   for m in s.engine.matching.matches), "belge hedef eke atanmalı"
    finally:
        win.close()
