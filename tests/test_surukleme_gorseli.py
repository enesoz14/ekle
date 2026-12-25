"""SIRA3I I3 — Sürükleme görüntüsü sade olsun (küçük kart pixmap).

Kullanıcı isteği (03.11.2026): ağaçta seçili belgeler sürüklenirken, seçili satırların TAM satır
ekran görüntüsü imleçte taşınıyor ve "tüm pencere kayıyor" hissi veriyordu. Yerine küçük, yarı
saydam, yuvarlak köşeli bir kart çizilir: her belge için YALNIZ "Belge No. n · dosya adı" (tek
satır, kısaltılmış), en çok 5 satır; fazlası "+N belge" özet satırına düşer. Kart genişliği
≈320 px'i (DPI ile ölçekli) aşmaz, imleçle uyumlu `setHotSpot` verilir.

Olaylar GERÇEK yoldan geçer: `MainWindow` (show() edilmiş, 1280×720, yapay dava) + QTest fare
(basılı tut + sürükle) → Qt'nin kendi `QAbstractItemView` sürükleme başlatması → `MatchTree.startDrag`.
Yalnız `QDrag.exec` (modal olay döngüsü) taklit edilir; `QDrag.setPixmap` GERÇEK yoldan çalışır ve
pixmap orada yakalanır. `_surukleme_pikselleri` gibi iç üreticiler doğrudan çağrılmaz.

Offscreen; Ollama/Tesseract gerekmez (`use_llm=False, ocr=False`).
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtCore import QPoint, Qt  # noqa: E402
from PyQt6.QtGui import QDrag  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication, QTreeWidgetItem  # noqa: E402

from src.models.schemas import SessionStage  # noqa: E402
from src.session import CaseSession  # noqa: E402
from src.ui.widgets.match_tree import (  # noqa: E402
    C_NAME, ROLE_MATCH, SURUKLEME_DOLGU, SURUKLEME_EN_COK_SATIR, SURUKLEME_EN_FAZLA,
    SURUKLEME_SATIR_H, MatchTree,
)
from tests._session_yardim import belge_pdf, dava_kur  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


# 10 eke (EK-1 … EK-10) atıf yapan yapay dilekçe; 10 belgeli ağaç için gerekir.
DILEKCE_10 = [
    "17. ASİYE TİCARET MAHKEMESİ'NE",
    "DAVACI : ÖRNEK KİMYA SAN. VE TİC. LTD. ŞTİ.",
    "DAVALI : ÖRNEK LOJİSTİK A.Ş.",
    "AÇIKLAMALAR",
    "Kira sözleşmesi EK-1 ile sunulmuştur.",
    "Banka dekontu EK-2 ile sunulmuştur.",
    "İrsaliye EK-3 ile sunulmuştur.",
    "Fatura EK-4 ile sunulmuştur.",
    "Tapu kaydı EK-5 ile sunulmuştur.",
    "Bilirkişi raporu EK-6 ile sunulmuştur.",
    "Tanık beyanı EK-7 ile sunulmuştur.",
    "Kira makbuzu EK-8 ile sunulmuştur.",
    "İhtar mektubu EK-9 ile sunulmuştur.",
    "Abonelik sözleşmesi EK-10 ile sunulmuştur.",
    "SONUÇ VE İSTEM : Davanın kabulüne karar verilmesini saygıyla talep ederiz.",
]
BELGELER_10: list[tuple[str, list[str]]] = [
    ("kira_sozlesmesi.pdf", ["KIRA SOZLESMESI", "Kira bedeli aylik 1.000,00 TL'dir."]),
    ("banka_dekontu.pdf", ["BANKA DEKONTU", "Tutar: 1.000,00 TL", "Tarih: 05.06.2026"]),
    ("irsaliye.pdf", ["IRSALIYE", "Teslim edilen: 10 koli"]),
    ("fatura.pdf", ["FATURA", "Fatura No: FTR-2026-001"]),
    ("tapu_kaydi.pdf", ["TAPU KAYDI", "Ada: 123, Parsel: 45"]),
    ("bilirkisi_raporu.pdf", ["BILIRKISI RAPORU", "Inceleme konusu: kira bedeli"]),
    ("tanik_beyani.pdf", ["TANIK BEYANI", "Tanik: Örnek Kişi"]),
    ("kira_makbuzu.pdf", ["KIRA MAKBUZU", "Odeme: 1.000,00 TL"]),
    ("ihtar_mektubu.pdf", ["IHTAR MEKTUBU", "Ihtar: kira borcu"]),
    ("abonelik_sozlesmesi.pdf", ["ABONELIK SOZLESMESI", "Abonelik: elektrik"]),
]


def _pencere(tmp_path: Path, belge: int = 0):
    """Ana pencere + eşleştirmesi yapılmış yapay oturum (Ollama/Tesseract yok).

    `belge=10` verilirse 10 eke atıf yapan dilekçe + 10 belge kurulur ve ağaçta en az 10 BELGE
    satırı olduğu garanti edilir (yetmeyen satırlar çekmeceden EK-1'e, oturum yoluyla tamamlanır).
    """
    from src.ui.main_window import MainWindow

    if belge >= 10:
        from scripts.sentetik import dilekce as dk

        dilekce = dk.write_docx(DILEKCE_10, tmp_path / "dilekce.docx")
        klasor = tmp_path / "gelen"
        klasor.mkdir(parents=True, exist_ok=True)
        for ad, satirlar_pdf in BELGELER_10:
            belge_pdf(klasor / ad, satirlar_pdf)
    else:
        dilekce, klasor = dava_kur(tmp_path)
    s = CaseSession(use_llm=False, ocr=False)
    s.open_case(dilekce, klasor, tmp_path / "cikti")
    s.analyze()
    s.decide()
    s.index()
    s.match()
    assert s.stage == SessionStage.MATCHED
    if belge >= 10:      # ağaçta 10 belge satırı: yetmeyenler çekmeceden EK-1'e (oturum yolu)
        while len(s.engine.matching.matches) < belge:
            kalan = s.engine.matching.unmatched_documents
            if not kalan:
                break
            s.assign_many(1, [(kalan[0].document_id, kalan[0].segment_id)])
    win = MainWindow(session=s, poll_ollama=False, show_summary=False)
    win.resize(1280, 720)
    win.show()
    win.refresh_all()
    QApplication.processEvents()
    return win, s


# ------------------------------------------------------------------ yardımcılar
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


def _merkez(tree, oge) -> QPoint:
    tree.scrollToItem(oge)
    QApplication.processEvents()
    r = tree.visualItemRect(oge)
    assert r.isValid() and r.height() > 0, "satır görünür olmalı"
    return r.center()


def _coklu_sec(win, satirlar) -> None:
    """Kullanıcı gibi seçim: ilk satıra düz tıklama, sonrakilere Ctrl+tıklama (QTest fare)."""
    tree = win.tree
    tree.clearSelection()
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton,
                     Qt.KeyboardModifier.NoModifier, _merkez(tree, satirlar[0]))
    for it in satirlar[1:]:
        QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.ControlModifier, _merkez(tree, it))
    QApplication.processEvents()


def _suruklemeyi_yakala(monkeypatch) -> list:
    """`QDrag.exec` taklit edilir (modal döngü yok); gerçek `QDrag` nesnesinin pixmap'i saklanır."""
    yakalanan: list = []

    def sahte_exec(self, *args, **kwargs):  # noqa: ANN001 — Qt imzası
        yakalanan.append(self)
        return Qt.DropAction.IgnoreAction

    monkeypatch.setattr(QDrag, "exec", sahte_exec)
    return yakalanan


def _fare_ile_surukle(gorunum, nokta: QPoint) -> None:
    """Gerçek fare: basılı tut → eşik ötesine sürükle (Qt kendi `startDrag` yolunu işletir)."""
    vp = gorunum.viewport()
    QTest.mousePress(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, nokta)
    QApplication.processEvents()
    for adim in range(1, 5):                      # kademeli hareket: eşik aşılsın
        QTest.mouseMove(vp, nokta + QPoint(0, 12 * adim), 20)
        QApplication.processEvents()
    QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                       nokta + QPoint(0, 60))
    QApplication.processEvents()


def _koyu_piksel_sayisi(pix) -> int:
    """Pixmap içindeki METİN pikselleri (kart zemini açık; yazı koyu)."""
    img = pix.toImage()
    n = 0
    for y in range(img.height()):
        for x in range(img.width()):
            c = img.pixelColor(x, y)
            if c.alpha() > 120 and c.lightness() < 140:
                n += 1
    return n


# --------------------------------------------------------- 1) ağaçtan sade kart
def test_agactan_surukleme_sade_kart(qapp, tmp_path: Path, monkeypatch) -> None:
    """3 belge seçilip sürüklenince imleçte KÜÇÜK kart: yükseklik ≈ 3 satır, genişlik ≤ 320·DPR."""
    win, _s = _pencere(tmp_path)
    try:
        satirlar = _belge_satirlari(win)
        assert len(satirlar) >= 3, "yapay davada en az 3 belge satırı olmalı"
        _coklu_sec(win, satirlar[:3])
        assert len(win.tree.selectedItems()) == 3

        yakalanan = _suruklemeyi_yakala(monkeypatch)
        _fare_ile_surukle(win.tree, _merkez(win.tree, satirlar[0]))
        assert len(yakalanan) == 1, "sürükleme Qt'nin kendi yolundan başlamalı (startDrag)"
        surukle = yakalanan[0]
        pix = surukle.pixmap()
        assert not pix.isNull(), "sürükleme görüntüsü boş olmamalı"

        dpr = pix.devicePixelRatio() or 1.0
        mantik_en = pix.width() / dpr
        mantik_boy = pix.height() / dpr
        assert mantik_en <= SURUKLEME_EN_FAZLA + 0.5, f"genişlik ≤ {SURUKLEME_EN_FAZLA} px olmalı: {mantik_en}"
        beklenen_boy = 2 * SURUKLEME_DOLGU + 3 * SURUKLEME_SATIR_H
        assert abs(mantik_boy - beklenen_boy) <= 2, \
            f"3 belge → yükseklik ≈ {beklenen_boy} px olmalı (satır başına {SURUKLEME_SATIR_H}): {mantik_boy}"
        assert mantik_boy < 120, "eski TAM satır görüntüsü kadar (≥3×34) büyük olmamalı"

        assert pix.hasAlphaChannel(), "kart yarı saydam olmalı (alfa kanalı)"
        assert _koyu_piksel_sayisi(pix) > 30, "kartın içi boş olmamalı: belge no · ad yazısı çizilmeli"
        # yuvarlak köşe: sol üst köşe saydam, kart zemini yarı saydam
        img = pix.toImage()
        assert img.pixelColor(0, 0).alpha() == 0, "köşeler yuvarlak (saydam) olmalı"
        kenar_alpha = img.pixelColor(img.width() - 3, img.height() // 2).alpha()
        assert 0 < kenar_alpha < 255, f"kart zemini yarı saydam olmalı, alfa: {kenar_alpha}"

        ipucu = surukle.hotSpot()
        assert 0 <= ipucu.x() <= int(mantik_en) and 0 <= ipucu.y() <= int(mantik_boy), \
            "imleç noktası kartın içinde olmalı"
        assert ipucu.y() < SURUKLEME_SATIR_H, "imleç ilk satıra denk gelmeli"
    finally:
        win.close()


# --------------------------------------------------------- 2) en çok 5 satır + "+N belge"
def test_cok_belgede_ozet_satiri(qapp, tmp_path: Path) -> None:
    """10 belge → kartta en çok 5 satır; son satır "+N belge" özetidir (satırlar tek satır)."""
    win, _s = _pencere(tmp_path, belge=10)
    try:
        ogeler = _belge_satirlari(win)
        assert len(ogeler) >= 10, f"ağaçta en az 10 belge satırı olmalı: {len(ogeler)}"
        satirlar = MatchTree.surukleme_satirlari(win.tree, ogeler[:10])
        assert len(satirlar) == SURUKLEME_EN_COK_SATIR, \
            f"en çok {SURUKLEME_EN_COK_SATIR} satır çizilmeli: {len(satirlar)}"
        assert satirlar[-1] == "+6 belge", f"fazlası özet satırına düşmeli: {satirlar}"
        assert satirlar[0].startswith("Belge No. "), "her satır 'Belge No. n · ad' biçiminde"
        assert " · " in satirlar[0]

        pix = win.tree.surukleme_gorseli(ogeler[:10])
        dpr = pix.devicePixelRatio() or 1.0
        assert pix.width() / dpr <= SURUKLEME_EN_FAZLA + 0.5
        beklenen = 2 * SURUKLEME_DOLGU + SURUKLEME_EN_COK_SATIR * SURUKLEME_SATIR_H
        assert abs(pix.height() / dpr - beklenen) <= 2, "10 belgede 5 satırlık kart çizilmeli"
    finally:
        win.close()


# --------------------------------------------------------- 3) çekmece sade kalır
def test_cekmeceden_surukleme_sade_kaliyor(qapp, tmp_path: Path, monkeypatch) -> None:
    """Çekmeceden sürükleme zaten sade: küçük etiket korunur (≤ 320 px, yükseklik < 3 satır)."""
    win, _s = _pencere(tmp_path)
    try:
        dt = win.drawer.tree
        assert dt.topLevelItemCount() > 0, "yapay davada çekmecede belge kalmalı"
        ust = dt.topLevelItem(0)
        yakalanan = _suruklemeyi_yakala(monkeypatch)
        _fare_ile_surukle(dt, _merkez(dt, ust))
        assert len(yakalanan) == 1, "çekmeceden sürükleme başlamalı"
        pix = yakalanan[0].pixmap()
        assert not pix.isNull()
        dpr = pix.devicePixelRatio() or 1.0
        assert pix.width() / dpr <= SURUKLEME_EN_FAZLA + 0.5
        assert pix.height() / dpr < 3 * SURUKLEME_SATIR_H, "çekmece görüntüsü sade kalmalı"
        img = pix.toImage()
        kose = img.pixelColor(0, 0)
        assert kose.alpha() == 255, "sade etiket dolu bir zemin olmalı (boş/saydam değil)"
    finally:
        win.close()
