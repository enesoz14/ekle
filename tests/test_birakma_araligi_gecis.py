"""[SIRA3I I5 / KUSUR-28] Satır arası açılma SINIRDAN SINIRA geçişte de çalışmalı.

Belirti: imleç bir bırakma sınırından (satır alt yarısı) ötekine doğrudan geçtiğinde satır aralığı
açılmıyor, yalnız kalın çizgi kalıyordu. Nedeni: animasyonun başlangıç değeri önceki aralıktan
(10) geldiği için başlangıç=bitiş=10 oluyor ve `valueChanged` yeni satıra hiç uygulanmıyordu.

Olay GERÇEK yoldan yeniden üretilir: `MainWindow` (show() edilmiş, yapay dava) + ağacın KENDİ
ürettiği MIME paketi, ağacın viewport'una `DragEnter` → ardışık `DragMove` → `DragLeave`/`Drop`
olarak gönderilir (`QAbstractScrollArea.viewportEvent` → `MatchTree.drag*Event`). İç fonksiyonlar
(`_birakma_guncelle`, `_aralik_animasyonu` …) doğrudan çağrılmaz.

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
from PyQt6.QtWidgets import QAbstractItemView, QApplication  # noqa: E402

from src.models.schemas import SessionStage  # noqa: E402
from src.session import CaseSession  # noqa: E402
from src.ui.widgets.common import KENAR_ESIK  # noqa: E402
from src.ui.widgets.match_tree import (  # noqa: E402
    ARALIK_AZAMI, C_NAME, ROLE_ANNEX, ROLE_MATCH, ROW_H,
)
from tests._session_yardim import belge_pdf, dava_kur  # noqa: E402

ARALIK_EN_AZ = 8      # görev aralığı ≈8–12 px
ARALIK_EN_COK = 14


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _pencere(tmp_path: Path, fazla: int = 4, boyut: tuple[int, int] = (1280, 720)):
    """Ana pencere + yapay oturum; EK-1'de en az 5 belge satırı olacak şekilde kurulur.

    `boyut`: pencere ölçüsü — 1280×720'de ağaç alanı kısadır (≈3 belge satırı sığar),
    1920×1080'de 4 sınıra kadar geçiş ölçülebilir.
    """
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
              for u in s.engine.matching.unmatched_documents][:fazla]
    assert len(ogeler) == fazla, "çekmecede yeterli belge olmalı"
    s.assign_many(1, ogeler)      # oturum üzerinden yazma (geri alınabilir)
    win = MainWindow(session=s, poll_ollama=False, show_summary=False)
    win.show()
    win.refresh_all()
    win.resize(*boyut)
    QTest.qWait(120)          # yerleşim (ağaç alanı) otursun
    return win, s


def _dolu_grup(tree, en_az: int = 5):
    """En çok belge satırı olan ek grubu (en az `en_az` belgeli)."""
    en, n = None, -1
    for i in range(tree.topLevelItemCount()):
        it = tree.topLevelItem(i)
        if it.childCount() > n:
            en, n = it, it.childCount()
    assert en is not None and n >= en_az, f"en az {en_az} belgeli bir ek grubu bulunmalı (var: {n})"
    return en


def _satirlar(grup) -> list:
    return [grup.child(i) for i in range(grup.childCount())]


def _grup_bul(tree, ek: int):
    for i in range(tree.topLevelItemCount()):
        it = tree.topLevelItem(i)
        if it.data(C_NAME, ROLE_ANNEX) == ek:
            return it
    raise AssertionError(f"EK-{ek} grubu bulunamadı")


def _araliklar(tree, satirlar: list) -> list[int]:
    """Ardışık belge satırları arasına açılan aralık (px) — görünen geometriden ölçülür."""
    return [tree.visualItemRect(satirlar[i + 1]).top() - tree.visualItemRect(satirlar[i]).top() - ROW_H
            for i in range(len(satirlar) - 1)]


def _mime(tree, oge):
    """Ağacın KENDİ ürettiği MIME (ağaç içi taşıma paketi)."""
    tree.setCurrentItem(oge)
    return tree.mimeData([oge])


def _nokta(tree, oge, oran: float) -> QPointF:
    """Satır içinde, üstten `oran` kadar aşağıda bir viewport noktası."""
    r = tree.visualItemRect(oge)
    assert r.isValid() and r.height() > 0, "satır görünür olmalı"
    return QPointF(r.center().x(), r.top() + max(2, int(r.height() * oran)))


def _alt_yarim(tree, oge) -> QPointF:
    """Satırın ALT yarısı → çizgi satırın ARKASINA (bir sonraki sınıra) açılır."""
    return _nokta(tree, oge, 0.75)


def _satir0_kenardan_iceri(tree, qapp, satir0) -> None:
    """İlk satırı üst KENAR_ESIK bölgesinin dışına (biraz aşağıya) kaydırır.

    `ScrollHint.PositionAtTop` satırı tam y=0'a koyar; oradan başlatılan ölçüm noktası otomatik
    kaydırma bölgesine düşer. Kaydırma çubuğu satırı `KENAR_ESIK+2` px'te tutacak şekilde ayarlanır.
    """
    r0 = tree.visualItemRect(satir0)
    eksik = (KENAR_ESIK + 2) - r0.top()
    if eksik <= 0:
        return
    sb = tree.verticalScrollBar()
    sb.setValue(max(sb.minimum(), sb.value() - eksik))
    qapp.processEvents()


def _olcum_hazir(tree, qapp, grup, son_satir: int = 2, kaydir: bool = True) -> list:
    """Grubun İLK belge satırını ölçüme hazır konuma getirir; satır listesini döndürür.

    Ölçüm noktaları (satırların alt yarısı) kenar OTOMATİK KAYDIRMA bölgesine girmemeli; aksi
    hâlde ağaç sürükleme sırasında kayar ve sınır ölçümü bozulur (1280×720'de ağaç alanı kısa).
    `son_satir`: ölçüm noktası gereken son satır indeksi (0 tabanlı).
    """
    satirlar = _satirlar(grup)
    tree.scrollToItem(satirlar[0], QAbstractItemView.ScrollHint.PositionAtTop)
    qapp.processEvents()
    if kaydir:
        _satir0_kenardan_iceri(tree, qapp, satirlar[0])
    vp = tree.viewport().height()
    for i in range(son_satir + 1):
        r = tree.visualItemRect(satirlar[i])
        alt_yarim = r.top() + int(r.height() * 0.75)
        assert r.top() >= KENAR_ESIK and alt_yarim <= vp - KENAR_ESIK, \
            f"satır {i + 1} ölçüm noktası kenar kaydırma bölgesinde olmamalı (rect={r}, vp={vp})"
    return satirlar


def _giris(qapp, tree, md, nokta: QPointF) -> None:
    """Sürükleme oturumunu açar (yalnız bu olay olmadan sonraki DragMove'lar iletilmez)."""
    vp = tree.viewport()
    QApplication.sendEvent(vp, QDragEnterEvent(nokta.toPoint(), Qt.DropAction.MoveAction, md,
                                               Qt.MouseButton.LeftButton,
                                               Qt.KeyboardModifier.NoModifier))
    qapp.processEvents()
    QTest.qWait(260)      # animasyon (100–150 ms) tamamlansın


def _tasima(qapp, tree, md, nokta: QPointF) -> None:
    """Gerçek DragMove: imleç yeni konuma geldi."""
    vp = tree.viewport()
    QApplication.sendEvent(vp, QDragMoveEvent(nokta.toPoint(), Qt.DropAction.MoveAction, md,
                                              Qt.MouseButton.LeftButton,
                                              Qt.KeyboardModifier.NoModifier))
    qapp.processEvents()
    QTest.qWait(260)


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


def _boylar(tree, satirlar: list) -> list[int]:
    return [tree.visualItemRect(s).height() for s in satirlar]


# ------------------------------- KUSUR-28: sınırdan sınıra geçişte aralık her seferinde açılır
def _sinirdan_sinira_gecis(qapp, tmp_path: Path, boyut: tuple[int, int], son_satir: int) -> None:
    """Satır1 alt yarısı → satır2 → … → satır`son_satir+1`: HER sınırda yükseklik ROW_H → ROW_H+10."""
    win, _s = _pencere(tmp_path, boyut=boyut)
    try:
        tree = win.tree
        grup = _dolu_grup(tree)
        satirlar = _olcum_hazir(tree, qapp, grup, son_satir=son_satir)
        assert max(_araliklar(tree, satirlar)) <= 2, "başlangıçta boşluk olmamalı"

        md = _mime(tree, satirlar[0])
        _giris(qapp, tree, md, _alt_yarim(tree, satirlar[1]))

        # Aynı sürükleme oturumunda sınırdan sınıra DOĞRUDAN geçilir (her adım yeni DragMove).
        for i in range(1, son_satir + 1):
            _tasima(qapp, tree, md, _alt_yarim(tree, satirlar[i]))

            acik = _araliklar(tree, satirlar)
            # `acik[j]`: satır j ile j+1 ARASINDAKİ aralık. Satır i'nin alt yarısı → altında aralık.
            assert acik[i] >= ARALIK_EN_AZ, \
                f"satır {i + 1} altında aralık açılmalı (ölçülen {acik[i]} px, {acik})"
            assert acik[i] <= ARALIK_EN_COK, f"aralık 8–12 px'te kalmalı ({acik})"
            digerleri = [g for j, g in enumerate(acik) if j != i]
            assert all(g <= 2 for g in digerleri), f"önceki sınırlar kapanmalı ({acik})"
            boy = _boylar(tree, satirlar)[i]
            assert abs(boy - (ROW_H + ARALIK_AZAMI)) <= 1, \
                f"satır {i + 1} yüksekliği {ROW_H + ARALIK_AZAMI} olmalı (ölçülen {boy})"

        _ayril(qapp, tree)                    # imleç ağaçtan ayrıldı
        assert _boylar(tree, satirlar) == [ROW_H] * len(satirlar), "ayrılınca tüm satırlar eski boyuna dönmeli"
        assert max(_araliklar(tree, satirlar)) <= 2, "ayrılınca aralık kapanmalı"
    finally:
        win.close()


def test_sinirdan_sinira_geciste_her_sinirda_aralik_acilir(qapp, tmp_path: Path) -> None:
    """1280×720 (ağaç alanı kısa): satır1 → satır2 → satır3 — her sınırda aralık açılır."""
    _sinirdan_sinira_gecis(qapp, tmp_path, (1280, 720), son_satir=2)


def test_1920x1080_dort_sinira_gecisi(qapp, tmp_path: Path) -> None:
    """1920×1080: satır1 → satır2 → satır3 → satır4 — dört sınırda da aralık açılır."""
    _sinirdan_sinira_gecis(qapp, tmp_path, (1920, 1080), son_satir=3)


def test_gecis_sonrasi_birakma_konumu_dogru(qapp, tmp_path: Path) -> None:
    """Sınırdan sınıra geçtikten sonra bırakma: aralık kapanır, belge GÖSTERİLEN sınırın yerine düşer."""
    win, _s = _pencere(tmp_path)
    try:
        tree = win.tree
        grup = _dolu_grup(tree)
        satirlar = _olcum_hazir(tree, qapp, grup)
        ek_no = grup.data(C_NAME, ROLE_ANNEX)

        md = _mime(tree, satirlar[0])
        suruklenen = _mid(satirlar[0])
        _giris(qapp, tree, md, _alt_yarim(tree, satirlar[1]))
        _tasima(qapp, tree, md, _alt_yarim(tree, satirlar[2]))   # sınır: satır2'nin arkası

        hedef = _mid(satirlar[2])
        # Bırakma noktası açık aralığın (satır2'nin alt yarısı) içinde kalmalı.
        nokta = _alt_yarim(tree, satirlar[2])
        _birak(qapp, tree, md, nokta)

        grup = _grup_bul(tree, ek_no)          # bırakma sonrası ağaç yeniden kurulur
        yeni = _satirlar(grup)
        assert _boylar(tree, yeni) == [ROW_H] * len(yeni), "bırakınca satırlar eski boyuna dönmeli"
        assert max(_araliklar(tree, yeni)) <= 2, "bırakınca aralık kapanmalı"
        midler = _sirali_midler(grup)
        assert suruklenen in midler and hedef in midler
        assert midler.index(suruklenen) == midler.index(hedef) + 1, \
            f"belge gösterilen sınırın (satır2 arkası) yerine düşmeli ({midler})"
    finally:
        win.close()


def test_geri_yukari_geciste_de_aralik_kayar(qapp, tmp_path: Path) -> None:
    """Aşağıdan yukarıya sınır geçişi de çalışır: satır4 → satır3 → satır2 → satır1 (1920×1080)."""
    win, _s = _pencere(tmp_path, boyut=(1920, 1080))
    try:
        tree = win.tree
        grup = _dolu_grup(tree)
        satirlar = _olcum_hazir(tree, qapp, grup, son_satir=3)

        md = _mime(tree, satirlar[0])
        _giris(qapp, tree, md, _alt_yarim(tree, satirlar[3]))

        for i in (3, 2, 1):
            _tasima(qapp, tree, md, _alt_yarim(tree, satirlar[i]))
            acik = _araliklar(tree, satirlar)
            assert acik[i] >= ARALIK_EN_AZ, f"satır {i + 1} altında aralık açılmalı ({acik})"
            digerleri = [g for j, g in enumerate(acik) if j != i]
            assert all(g <= 2 for g in digerleri), f"önceki sınırlar kapanmalı ({acik})"
    finally:
        win.close()
