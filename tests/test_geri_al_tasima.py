"""SIRA3I I1 — KUSUR-30: tekli ağaç içi taşıma KENDİ geri alma adımını oluştursun.

Olay GERÇEK yoldan yeniden üretilir: `MainWindow` show() edilir, belge satırı gerçek
`QDragEnterEvent` → `QDragMoveEvent` → `QDropEvent` dizisiyle hedef ek satırına bırakılır
(`QAbstractScrollArea.viewportEvent` → `MatchTree.dropEvent`); iç fonksiyon doğrudan
çağrılmaz. Geri alma Ctrl+Z ile (kullanıcı gibi) yapılır.

Kurulum: 6 belge çekmeceden EK-1'e TEK TEK atanır (6 ayrı geri alma adımı). Sonra bir belge
başka eke taşınır. Beklenen: taşıma 7. adımı oluşturur; ilk Geri Al YALNIZ taşımayı geri
alır (6 atama durur), ikinci Geri Al son atamayı geri alır.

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
from PyQt6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from src.models.schemas import SessionStage  # noqa: E402
from src.session import CaseSession  # noqa: E402
from src.ui.widgets.match_tree import C_NAME, ROLE_ANNEX, ROLE_MATCH  # noqa: E402
from tests._session_yardim import belge_pdf  # noqa: E402
from scripts.sentetik import dilekce as dk  # noqa: E402

# 7 eke atıf yapan yapay dilekçe (taşıma hedefi olarak ikinci bir ek gerekir).
DILEKCE_PARAGRAFLARI = [
    "17. ASİYE TİCARET MAHKEMESİ'NE",
    "DAVACI : ÖRNEK KİMYA SAN. VE TİC. LTD. ŞTİ.",
    "DAVALI : ÖRNEK LOJİSTİK A.Ş.",
    "KONU : Beyanlarımızın sunumudur.",
    "AÇIKLAMALAR",
    "Taraflar arasındaki kira sözleşmesi EK-1 ile sunulmuştur.",
    "Ödemeye ilişkin banka dekontu EK-2 ile sunulmuştur.",
    "Teslimi gösteren irsaliye EK-3 ile sunulmuştur.",
    "Düzenlenen fatura EK-4 ile sunulmuştur.",
    "Tapu kaydı EK-5 ile sunulmuştur.",
    "Bilirkişi raporu EK-6 ile sunulmuştur.",
    "Tanık beyanı EK-7 ile sunulmuştur.",
    "SONUÇ VE İSTEM : Davanın kabulüne karar verilmesini saygıyla talep ederiz.",
    "Davacı Vekili Av. Örnek Avukat",
]

BELGELER: list[tuple[str, list[str]]] = [
    ("kira_sozlesmesi.pdf", ["KIRA SOZLESMESI", "Kira bedeli aylik 1.000,00 TL'dir."]),
    ("banka_dekontu.pdf", ["BANKA DEKONTU", "Tutar: 1.000,00 TL"]),
    ("irsaliye.pdf", ["IRSALIYE", "Teslim edilen: 10 koli"]),
    ("fatura.pdf", ["FATURA", "Fatura No: FTR-2026-001"]),
    ("tapu_kaydi.pdf", ["TAPU KAYDI", "Ada: 123, Parsel: 45"]),
    ("bilirkisi_raporu.pdf", ["BILIRKISI RAPORU", "Inceleme konusu: kira bedeli"]),
    ("tanik_beyani.pdf", ["TANIK BEYANI", "Tanik: Örnek Kişi"]),
]

ATAMA_SAYISI = 6


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _pencere(tmp_path: Path):
    """Ana pencere + eşleştirmesi yapılmış yapay oturum (çekmecede ≥6 belge)."""
    from src.ui.main_window import MainWindow

    dilekce = dk.write_docx(DILEKCE_PARAGRAFLARI, tmp_path / "dilekce.docx")
    klasor = tmp_path / "gelen"
    klasor.mkdir(parents=True, exist_ok=True)
    for ad, satirlar in BELGELER:
        belge_pdf(klasor / ad, satirlar)
    for i in range(1, ATAMA_SAYISI + 1):     # çekmecede en az 6 belge olsun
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


def _alti_atama(s: CaseSession) -> list[str]:
    """Çekmecedeki 6 belgeyi EK-1'e TEK TEK atar; eşleşme kimliklerini döner (her biri 1 adım)."""
    ogeler = [(u.document_id, u.segment_id)
              for u in s.engine.matching.unmatched_documents][:ATAMA_SAYISI]
    assert len(ogeler) == ATAMA_SAYISI, "çekmecede en az 6 atanabilir belge olmalı"
    kimlikler: list[str] = []
    for doc_id, seg_id in ogeler:
        kimlikler.append(s.assign(1, doc_id, seg_id).id)
    return kimlikler


def _belge_satiri(win, doc_id: str):
    """Ağaçta verilen BELGE kimliğinin satırı (yoksa None)."""
    for i in range(win.tree.topLevelItemCount()):
        top = win.tree.topLevelItem(i)
        for j in range(top.childCount()):
            it = top.child(j)
            mid = it.data(C_NAME, ROLE_MATCH)
            if mid and win.ctl.match_by_id(mid).document_id == doc_id:
                return it
    return None


def _ek_grubu(tree, ek: int):
    """Verilen ek numarasının başlık satırı."""
    for i in range(tree.topLevelItemCount()):
        it = tree.topLevelItem(i)
        if int(it.data(C_NAME, ROLE_ANNEX) or 0) == int(ek):
            return it
    raise AssertionError(f"EK-{ek} başlık satırı bulunmalı")


def _merkez(tree, oge) -> QPointF:
    tree.scrollToItem(oge)
    QApplication.processEvents()
    r = tree.visualItemRect(oge)
    assert r.isValid() and r.height() > 0, "satır görünür olmalı"
    return QPointF(r.center())


def _agac_ici_birak(win, satir, hedef_oge) -> QDropEvent:
    """Ağacın kendi sürükleme paketini hedef satıra GERÇEK olay yolundan bırakır."""
    tree = win.tree
    tree.clearSelection()
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton,
                     Qt.KeyboardModifier.NoModifier, _merkez(tree, satir).toPoint())
    QApplication.processEvents()
    md = tree.surukleme_paketi([satir])
    assert md is not None, "belge satırı sürükleme paketi üretmeli"
    vp = tree.viewport()
    nokta = _merkez(tree, hedef_oge).toPoint()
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


def _geri_al(win) -> None:
    """Kullanıcı gibi Ctrl+Z (klavye kısayolu)."""
    win.activateWindow()
    win.tree.setFocus()
    QApplication.processEvents()
    QTest.keyClick(win, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    QApplication.processEvents()


def test_tekli_tasima_kendi_geri_alma_adimini_olusturur(qapp, tmp_path: Path) -> None:
    """6 atama → 1 taşıma → Geri Al: yalnız taşıma geri alınır, atamalar durur."""
    win, s = _pencere(tmp_path)
    try:
        kimlikler = _alti_atama(s)
        win.refresh_all()
        QApplication.processEvents()
        derinlik = len(s.engine._undo_stack)
        assert derinlik == ATAMA_SAYISI, "6 atama 6 geri alma adımı bırakmalı"

        mid = kimlikler[0]
        doc_id = s.engine.match_by_id(mid).document_id
        satir = _belge_satiri(win, doc_id)
        assert satir is not None, "atanan belgenin satırı ağaçta olmalı"
        hedef_ek = 2
        _agac_ici_birak(win, satir, _ek_grubu(win.tree, hedef_ek))

        assert s.engine.match_by_id(mid).annex_number == hedef_ek, "belge hedef eke taşınmalı"
        assert len(s.engine._undo_stack) == derinlik + 1, \
            "tekli taşıma TEK geri alma adımı oluşturmalı (KUSUR-30)"

        _geri_al(win)
        tasinan = s.engine.match_by_id(mid)
        assert tasinan is not None and tasinan.annex_number == 1, \
            "Geri Al YALNIZ taşımayı geri almalı (belge EK-1'e dönmeli)"
        for k in kimlikler:      # 6 atama durur
            assert next((x for x in s.engine.matching.matches if x.id == k), None) is not None, \
                "Geri Al atamaları bozmamalı"
        assert len(s.engine._undo_stack) == derinlik, "Geri Al yığını bir adım düşürmeli"

        _geri_al(win)            # ikinci Geri Al: SON atama geri alınır
        assert next((x for x in s.engine.matching.matches if x.id == kimlikler[-1]), None) is None, \
            "ikinci Geri Al son atamayı geri almalı"
        for k in kimlikler[:-1]:
            assert next((x for x in s.engine.matching.matches if x.id == k), None) is not None, \
                "önceki atamalar durmalı"
        assert len(s.engine._undo_stack) == derinlik - 1
    finally:
        win.close()


def test_tasima_geri_aldiktan_sonra_yeniden_uygulanabilir(qapp, tmp_path: Path) -> None:
    """Geri Al sonrası aynı taşıma yeniden yapılır: yeni adım oluşur ve yine geri alınır."""
    win, s = _pencere(tmp_path)
    try:
        kimlikler = _alti_atama(s)
        win.refresh_all()
        QApplication.processEvents()
        derinlik = len(s.engine._undo_stack)
        mid = kimlikler[1]
        doc_id = s.engine.match_by_id(mid).document_id
        hedef_ek = 3

        _agac_ici_birak(win, _belge_satiri(win, doc_id), _ek_grubu(win.tree, hedef_ek))
        assert s.engine.match_by_id(mid).annex_number == hedef_ek
        assert len(s.engine._undo_stack) == derinlik + 1

        _geri_al(win)
        assert s.engine.match_by_id(mid).annex_number == 1, "taşıma geri alınmalı"
        assert len(s.engine._undo_stack) == derinlik

        # Yeniden uygula: aynı taşıma yeniden yapılır, adım sayısı yine bir artar.
        _agac_ici_birak(win, _belge_satiri(win, doc_id), _ek_grubu(win.tree, hedef_ek))
        assert s.engine.match_by_id(mid).annex_number == hedef_ek, "taşıma yeniden uygulanabilmeli"
        assert len(s.engine._undo_stack) == derinlik + 1, "yeniden uygulama da tek adım olmalı"
        _geri_al(win)
        assert s.engine.match_by_id(mid).annex_number == 1
        assert len(s.engine._undo_stack) == derinlik
    finally:
        win.close()
