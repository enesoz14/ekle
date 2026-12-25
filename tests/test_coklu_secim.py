"""SIRA3H H6 — 3.B(f): Ek/belge ağacında çoklu seçim + çoklu Büyüt gezinmesi.

Kullanıcı isteği: ağaçta Ctrl/Shift ile birden çok BELGE satırı seçilebilsin; seçilen belgeler
(i) TEK sürüklemeyle başka eke taşınsın (atomik, TEK geri alma adımı; çekmeceye de),
(ii) sağ önizleme / Büyüt diyaloğu seçilen belgeler arasında gezinip belge sayacı göstersin
("2 / 5"). Tek belge seçiliyken mevcut davranış AYNEN korunur.

Seçim kuralı (belgelenen kural): çoklu seçim YALNIZ belge satırlarından oluşur; ek başlık satırı
ile belge satırı karışık seçilirse BELGELER tercih edilir, başlık satırları seçimden çıkarılır.

Olay GERÇEK yoldan geçer: `MainWindow` (show() edilmiş, 1280×720, yapay dava) + QTest fare
(Ctrl+tıklama) ve ağacın kendi sürükleme paketi (`MatchTree.surukleme_paketi`) viewport'a
`DragEnter` → `DragMove` → `Drop` olarak GÖNDERİLİR. `dropEvent`/`_on_selection_changed` gibi
iç işleyiciler doğrudan çağrılmaz.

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

from scripts.sentetik import dilekce as dk  # noqa: E402
from src.models.schemas import SessionStage  # noqa: E402
from src.session import CaseSession  # noqa: E402
from src.ui.widgets.match_tree import C_NAME, ROLE_ANNEX, ROLE_MATCH  # noqa: E402
from tests._session_yardim import belge_pdf  # noqa: E402

# 7 eke (EK-1 … EK-7) atıf yapan yapay dilekçe; EK-7'ye taşıma hedefi olarak ihtiyaç var.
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

# Klasördeki yapay belgeler: her ek için anahtar sözcüğü taşıyan ayrı dosyalar.
BELGELER: list[tuple[str, list[str]]] = [
    ("kira_sozlesmesi.pdf", ["KIRA SOZLESMESI", "Taraflar asagidaki hususlarda anlasmistir.",
                             "Kira bedeli aylik 1.000,00 TL'dir."]),
    ("banka_dekontu.pdf", ["BANKA DEKONTU", "Tutar: 1.000,00 TL", "Tarih: 05.06.2026"]),
    ("irsaliye.pdf", ["IRSALIYE", "Teslim edilen: 10 koli", "Tarih: 12.06.2026"]),
    ("fatura.pdf", ["FATURA", "Fatura No: FTR-2026-001", "Tutar: 12.000,00 TL"]),
    ("tapu_kaydi.pdf", ["TAPU KAYDI", "Ada: 123, Parsel: 45", "Tarih: 20.06.2026"]),
    ("bilirkisi_raporu.pdf", ["BILIRKISI RAPORU", "Inceleme konusu: kira bedeli",
                              "Tarih: 22.04.2026"]),
    ("tanik_beyani.pdf", ["TANIK BEYANI", "Tanik: Örnek Kişi", "Tarih: 25.04.2026"]),
]


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _pencere(tmp_path: Path):
    """Ana pencere + 7 ekli yapay oturum; ağaçta EN AZ 3 belge satırı olması garanti edilir."""
    from src.ui.main_window import MainWindow

    dilekce = dk.write_docx(DILEKCE_PARAGRAFLARI, tmp_path / "dilekce.docx")
    klasor = tmp_path / "gelen"
    klasor.mkdir(parents=True, exist_ok=True)
    for ad, satirlar in BELGELER:
        belge_pdf(klasor / ad, satirlar)
    s = CaseSession(use_llm=False, ocr=False)
    s.open_case(dilekce, klasor, tmp_path / "cikti")
    s.analyze()
    s.decide()
    s.index()
    s.match()
    assert s.stage == SessionStage.MATCHED
    # Yapay eşleştirme 3'ten az belge satırı bıraktıysa çekmeceden EK-1'e tamamla (oturum yolu).
    mevcut = len(s.engine.matching.matches)
    if mevcut < 3:
        ogeler = [(u.document_id, u.segment_id)
                  for u in s.engine.matching.unmatched_documents][:3 - mevcut]
        if ogeler:
            s.assign_many(1, ogeler)
    win = MainWindow(session=s, poll_ollama=False, show_summary=False)
    win.resize(1280, 720)
    win.show()
    win.refresh_all()
    QApplication.processEvents()
    return win, s


def _belge_satirlari(win) -> list:
    """Ağaçtaki BELGE satırları (ek başlıklarının çocukları; eşleşme kimliği taşıyanlar)."""
    out = []
    for i in range(win.tree.topLevelItemCount()):
        top = win.tree.topLevelItem(i)
        for j in range(top.childCount()):
            it = top.child(j)
            if it.data(C_NAME, ROLE_MATCH):
                out.append(it)
    return out


def _ek_grubu(tree, ek: int):
    """Verilen ek numarasının başlık satırı."""
    for i in range(tree.topLevelItemCount()):
        it = tree.topLevelItem(i)
        if int(it.data(C_NAME, ROLE_ANNEX) or 0) == int(ek):
            return it
    raise AssertionError(f"EK-{ek} başlık satırı bulunmalı")


def _merkez(tree, oge) -> QPointF:
    """Satırın viewport içindeki merkezi (görünür alana kaydırılır)."""
    tree.scrollToItem(oge)
    QApplication.processEvents()
    r = tree.visualItemRect(oge)
    assert r.isValid() and r.height() > 0, "satır görünür olmalı"
    return QPointF(r.center())


def _coklu_sec(win, satirlar) -> None:
    """Kullanıcı gibi seçim: ilk satıra düz tıklama, sonrakilere Ctrl+tıklama (QTest fare)."""
    tree = win.tree
    tree.clearSelection()
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton,
                     Qt.KeyboardModifier.NoModifier, _merkez(tree, satirlar[0]).toPoint())
    for it in satirlar[1:]:
        QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.ControlModifier, _merkez(tree, it).toPoint())
    QApplication.processEvents()


def _agaca_birak(win, md, hedef_oge) -> QDropEvent:
    """Ağacın kendi paketini hedef satıra GERÇEK olay yolundan bırakır."""
    tree = win.tree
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


# ------------------------------------------------------------------ 1) seçim kuralı
def test_ctrl_tiklama_coklu_secim_ve_baslik_satiri_haric(qapp, tmp_path: Path) -> None:
    """Ctrl+tıklama 3 belgeyi seçer; karışık seçimde BELGELER tercih edilir, başlık seçilmez."""
    win, _s = _pencere(tmp_path)
    try:
        satirlar = _belge_satirlari(win)
        assert len(satirlar) >= 3, "yapay davada en az 3 belge satırı olmalı"
        grup = satirlar[0].parent()

        _coklu_sec(win, satirlar[:3])
        secili = win.tree.selectedItems()
        assert len(secili) == 3, f"3 belge seçilmeli, seçili: {len(secili)}"
        assert all(it.data(C_NAME, ROLE_MATCH) for it in secili), "seçim yalnız belge satırları"

        # ek başlığı Ctrl ile seçilirse belge seçimi korunur, başlık seçime GİRMEZ
        QTest.mouseClick(win.tree.viewport(), Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.ControlModifier, _merkez(win.tree, grup).toPoint())
        QApplication.processEvents()
        secili = win.tree.selectedItems()
        assert grup not in secili, "ek başlık satırı çoklu seçime dahil edilmemeli"
        belgeler = [it for it in secili if it.data(C_NAME, ROLE_MATCH)]
        assert len(belgeler) == 3, "karışık seçimde belgeler tercih edilmeli"
    finally:
        win.close()


# ------------------------------------------------- 2) çoklu sürükle → başka eke taşıma
def test_uc_belge_surukle_ek7_tek_geri_al(qapp, tmp_path: Path) -> None:
    """3 belge seçilip EK-7'ye bırakılır: hepsi taşınır, TEK Geri Al üçünü geri koyar."""
    win, s = _pencere(tmp_path)
    try:
        satirlar = _belge_satirlari(win)
        assert len(satirlar) >= 3, "çoklu taşıma için en az 3 belge satırı olmalı"
        secili = satirlar[:3]
        kimlikler = [it.data(C_NAME, ROLE_MATCH) for it in secili]
        eski_ekler = [s.engine.match_by_id(m).annex_number for m in kimlikler]
        derinlik = len(s.engine._undo_stack)

        _coklu_sec(win, secili)
        md = win.tree.surukleme_paketi(win.tree.selectedItems())
        assert md is not None, "seçili belgeler sürükleme paketi üretmeli"

        hedef = _ek_grubu(win.tree, 7)
        _agaca_birak(win, md, hedef)

        for m in kimlikler:
            assert s.engine.match_by_id(m).annex_number == 7, \
                "seçili üç belge de EK-7'ye taşınmalı"
        assert len(s.engine._undo_stack) == derinlik + 1, \
            "çoklu taşıma TEK geri alma adımı üretmeli"

        # ağaç yenilendi: EK-7 altında 3 belge satırı var
        yeni_hedef = _ek_grubu(win.tree, 7)
        hedef_satirlar = [it for it in _belge_satirlari(win) if it.parent() is yeni_hedef]
        assert len(hedef_satirlar) >= 3, f"EK-7'de 3 belge satırı olmalı, {len(hedef_satirlar)}"

        # H1 ile birlikte: işlem geri alınabilir ve düğme görünür
        assert win.tree_undo_btn.isVisible(), "çoklu taşıma sonrası Geri Al görünmeli"
        QTest.mouseClick(win.tree_undo_btn, Qt.MouseButton.LeftButton)
        QApplication.processEvents()
        for m, ek in zip(kimlikler, eski_ekler):
            assert s.engine.match_by_id(m).annex_number == ek, \
                "tek Geri Al üç belgeyi de eski eklerine döndürmeli"
    finally:
        win.close()


# ------------------------------------------------------- 3) çoklu seçimle Büyüt gezinmesi
def test_coklu_secim_buyut_belgeler_arasi_gezinir(qapp, tmp_path: Path) -> None:
    """Büyüt diyaloğu seçili belgeler arasında gezinir, sayaç "2 / 3" olur, sınırda taşmaz."""
    win, _s = _pencere(tmp_path)
    try:
        satirlar = _belge_satirlari(win)
        assert len(satirlar) >= 3, "çoklu Büyüt için en az 3 belge satırı olmalı"
        _coklu_sec(win, satirlar[:3])
        assert len(win.preview.selection) == 3, "önizleme seçili belgeleri bilmeli"
        assert win.preview.pages, "önizleme sayfaları yüklenmiş olmalı"

        win.preview.btn_buyut.click()
        QApplication.processEvents()
        dlg = win.preview.buyut_dialog
        assert dlg is not None and dlg.isVisible(), "Büyüt diyaloğu açılmalı"
        assert dlg.belge_sayaci.isVisible(), "çoklu seçimde belge sayacı görünmeli"
        assert dlg.belge_sayaci.text() == "1 / 3", dlg.belge_sayaci.text()
        assert dlg.btn_belge_onceki.isVisible() and dlg.btn_belge_sonraki.isVisible()

        ilk_pdf = dlg.pages[0].pdf
        assert not dlg.btn_belge_onceki.isEnabled(), "ilk belgede 'önceki belge' pasif olmalı"
        dlg.btn_belge_sonraki.click()
        QApplication.processEvents()
        assert dlg.belge_sayaci.text() == "2 / 3", dlg.belge_sayaci.text()
        assert dlg.pages and dlg.pages[0].pdf != ilk_pdf, "ikinci belgenin sayfaları gösterilmeli"

        dlg.btn_belge_sonraki.click()
        QApplication.processEvents()
        assert dlg.belge_sayaci.text() == "3 / 3", dlg.belge_sayaci.text()
        assert not dlg.btn_belge_sonraki.isEnabled(), "son belgede 'sonraki belge' pasif olmalı"
        dlg.btn_belge_sonraki.click()          # sınır: taşmamalı
        QApplication.processEvents()
        assert dlg.belge_sayaci.text() == "3 / 3" and dlg.belge_index == 2
        assert dlg.pages and 0 <= dlg.index < len(dlg.pages)

        dlg.btn_belge_onceki.click()
        QApplication.processEvents()
        assert dlg.belge_sayaci.text() == "2 / 3", dlg.belge_sayaci.text()
        dlg.close()
    finally:
        win.close()


# ------------------------------------------- 4) tek seçimde mevcut davranış korunur
def test_tek_secimde_buyut_davranisi_ayni(qapp, tmp_path: Path) -> None:
    """Tek belge seçiliyken belge gezinme çubuğu gizli, diyalog aynı sayfaları gösterir."""
    win, _s = _pencere(tmp_path)
    try:
        satirlar = _belge_satirlari(win)
        assert satirlar
        QTest.mouseClick(win.tree.viewport(), Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier, _merkez(win.tree, satirlar[0]).toPoint())
        QApplication.processEvents()
        assert len(win.tree.selectedItems()) == 1
        assert len(win.preview.selection) == 1

        win.preview.btn_buyut.click()
        QApplication.processEvents()
        dlg = win.preview.buyut_dialog
        assert dlg is not None and dlg.isVisible()
        assert dlg.pages and len(dlg.pages) == len(win.preview.pages)
        assert dlg.pages[0].pdf == win.preview.pages[0].pdf
        assert dlg.belge_sayaci.isVisible() is False, "tek belgede belge sayacı gizli olmalı"
        assert dlg.btn_belge_sonraki.isVisible() is False
        dlg.close()
    finally:
        win.close()
