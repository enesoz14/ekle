"""EKLE arayüz testleri (QT_QPA_PLATFORM=offscreen). Ollama gerekmez (use_llm=False)."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")  # offscreen eklentisinde yazı tipi bulunsun

import subprocess
import sys
from pathlib import Path

import pymupdf
import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from src.models.schemas import ExportMode, MatchStatus  # noqa: E402
from src.ui.controller import Q_NUMBERING, Q_NUMBERING_TEXT, Q_TABLE, Q_TABLE_TEXT, EkleController  # noqa: E402
from src.ui.main_window import MainWindow  # noqa: E402
from src.ui.widgets.drawer import BUTTON_TEXT  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT / "test_workspace"
PETITION = WORKSPACE / "Dava_Dilekcesi_Taslak.docx"
CLIENT_DIR = WORKSPACE / "muvekkil_gelen_ham_dosyalar"


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def qsettings_izole(tmp_path, monkeypatch):
    """B2: arayüz paneli ayarları okunurken Qt, Windows'ta gerçek kayıt defteri anahtarını oluşturur/yazar.
    Testler gerçek depoya dokunmasın diye panelin ``QSettings``i geçici INI dosyasına yönlendirilir."""
    from PyQt6.QtCore import QSettings

    from src.ui.widgets import export_panel as ep

    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path))
    monkeypatch.setattr(ep, "QSettings",
                        lambda *_a, **_k: QSettings(QSettings.Format.IniFormat,
                                                    QSettings.Scope.UserScope, "EKLE", "EKLE"))


@pytest.fixture(scope="module")
def workspace():
    if not PETITION.exists() or not CLIENT_DIR.exists():
        subprocess.run([sys.executable, "setup_test_env.py"], cwd=ROOT, check=True)
    return PETITION, CLIENT_DIR


@pytest.fixture(scope="module")
def analyzed(qapp, workspace, tmp_path_factory):
    """Pencere + denetleyici: iletişim kutuları geri çağrı ile otomatik 'Evet' yanıtlanır."""
    petition, client = workspace
    out = tmp_path_factory.mktemp("ekle_cikti")
    asked: list[tuple[str, dict]] = []

    def answer(kind: str, ctx: dict) -> bool:
        asked.append((kind, ctx))
        return True

    ctl = EkleController(use_llm=False)
    ctl.petition, ctl.client_folder, ctl.output_dir = petition, client, out
    win = MainWindow(ctl, answer=answer, poll_ollama=False, show_summary=False)
    win.resize(1440, 900)
    win.show()
    win.run_analysis_sync()
    qapp.processEvents()
    yield win, ctl, asked, out
    win.close()


def _tree_summary(win: MainWindow) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for i in range(win.tree.topLevelItemCount()):
        top = win.tree.topLevelItem(i)
        key = top.text(0).split(" — ")[0]
        out[key] = [top.child(c).text(0) for c in range(top.childCount())]
    return out


def test_questions_are_asked_with_exact_texts(analyzed):
    _, ctl, asked, out = analyzed
    kinds = [k for k, _ in asked]
    assert kinds == [Q_NUMBERING, Q_TABLE]
    assert asked[0][1]["question"] == Q_NUMBERING_TEXT
    assert asked[1][1]["question"] == Q_TABLE_TEXT
    assert "EK-3" in asked[0][1]["report"].missing_annexes
    assert asked[0][1]["mapping"]
    # orijinal dilekçeye dokunulmaz; düzeltilmiş kopya çıktı klasöründe
    assert ctl.base_petition.parent == out and ctl.base_petition != ctl.petition


def test_match_tree_shows_ek1_to_ek4(analyzed):
    win, ctl, _, _ = analyzed
    summary = _tree_summary(win)
    assert list(summary) == ["EK-1", "EK-2", "EK-3", "EK-4"]
    assert len(summary["EK-3"]) == 2
    ek3 = [g for g in ctl.annex_groups() if g.annex_number == 3][0]
    assert len(ek3.matches) == 2 and all(m.translate for m in ek3.matches)
    assert all(ctl.language_of(m) != "tr" for m in ek3.matches)
    # güven rozeti metni ve sayfa aralığı 1 tabanlı gösterilir
    top = win.tree.topLevelItem(0)
    assert "%" not in top.child(0).text(2) and top.child(0).text(2) in ("Kesin", "Muhtemel", "Kontrol edin")
    assert "s. 1–2" in top.child(0).text(1)


def test_translate_checkbox_bound_to_match(analyzed):
    win, ctl, _, _ = analyzed
    top = win.tree.topLevelItem(3)  # EK-4
    item = top.child(0)
    mid = item.data(0, Qt.ItemDataRole.UserRole)
    assert ctl.match_by_id(mid).translate is False
    item.setCheckState(5, Qt.CheckState.Checked)
    assert ctl.match_by_id(mid).translate is True
    item.setCheckState(5, Qt.CheckState.Unchecked)
    assert ctl.match_by_id(mid).translate is False


def test_reorder_and_reject(analyzed):
    win, ctl, _, _ = analyzed
    ek3 = [g for g in ctl.annex_groups() if g.annex_number == 3][0]
    first, second = ek3.matches[0].id, ek3.matches[1].id
    win.tree.drop_match(second, 3, 0)  # ikinciyi başa al
    ek3 = [g for g in ctl.annex_groups() if g.annex_number == 3][0]
    assert [m.id for m in ek3.matches] == [second, first]
    assert [m.order_in_annex for m in ek3.matches] == [1, 2]
    win.tree.drop_match(second, 3, 1)  # eski sıraya dön
    ek3 = [g for g in ctl.annex_groups() if g.annex_number == 3][0]
    assert [m.id for m in ek3.matches] == [first, second]
    ctl.set_status(first, MatchStatus.USER_REJECTED)
    assert [m.id for m in ctl.matching.for_annex(3)] == [second]
    ctl.set_status(first, MatchStatus.USER_CONFIRMED)
    assert len(ctl.matching.for_annex(3)) == 2


def test_move_between_annexes(analyzed):
    _, ctl, _, _ = analyzed
    m = ctl.matching.for_annex(4)[0]
    ctl.move_match(m.id, 1)
    assert [x.annex_number for x in ctl.matching.for_annex(1)] == [1, 1]
    assert [x.order_in_annex for x in ctl.matching.for_annex(1)] == [1, 2]
    ctl.move_match(m.id, 4)
    assert len(ctl.matching.for_annex(1)) == 1 and ctl.matching.for_annex(4)[0].id == m.id


def test_drawer_lists_unmatched(analyzed):
    win, _, _, _ = analyzed
    names = win.drawer.file_names()
    assert "unutulan_konsimento_BL.pdf" in names
    assert "ofis_kira_sozlesmesi_alakasiz.pdf" in names
    btn = win.drawer.buttons()[0]
    assert btn.text() == BUTTON_TEXT


def test_include_unmatched_creates_ek5_and_removes_from_drawer(analyzed):
    win, ctl, _, _ = analyzed
    u = next(x for x in ctl.matching.unmatched_documents if x.filename == "unutulan_konsimento_BL.pdf")
    annex = win.add_unmatched(u, "Konşimento (Bill of Lading)", "Yükün teslim alındığının ispatı")
    assert annex.annex_number == 5 and annex.is_user_added
    names = win.drawer.file_names()
    assert "unutulan_konsimento_BL.pdf" not in names and "ofis_kira_sozlesmesi_alakasiz.pdf" in names
    assert list(_tree_summary(win))[-1] == "EK-5"
    m = ctl.matching.for_annex(5)[0]
    assert m.status == MatchStatus.MANUAL and m.confidence == 100


def test_preview_original_and_stamped(analyzed):
    win, ctl, _, _ = analyzed
    mid = ctl.matching.for_annex(1)[0].id
    win.preview.show_match(mid)
    assert win.preview.pages and win.preview.page_label.pixmap() is not None
    win.preview.set_stamped(True)
    assert win.preview.pages[0].stamp == "EK-1"
    assert not win.preview.page_label.pixmap().isNull()
    win.preview.set_stamped(False)


def test_export_merged_has_stamp_sequence_and_ek5(analyzed):
    win, ctl, _, out = analyzed
    res = win.export_sync(ExportMode.SINGLE_MERGED)
    assert res.merged_pdf and Path(res.merged_pdf).exists()
    # dilekçe tablosu yeni ekle birlikte yazıldı; orijinal korunur
    assert ctl.current_petition.parent == out and ctl.current_petition != ctl.petition
    from docx import Document
    table_text = " ".join(c.text for r in Document(ctl.current_petition).tables[-1].rows for c in r.cells)
    assert "Konşimento" in table_text
    with pymupdf.open(res.merged_pdf) as d:
        texts = [p.get_text("text") for p in d]
    seq = ["EK-3 Belge No. 1 TR", "EK-3 Belge No. 1 Orijinal", "EK-3 Belge No. 2 TR", "EK-3 Belge No. 2 Orijinal"]
    idx = []
    for s in seq:
        i = next((n for n, t in enumerate(texts) if s in t), -1)
        assert i != -1, s
        idx.append(i)
    assert idx == sorted(idx)
    i5 = next((n for n, t in enumerate(texts) if n > idx[-1] and "EK-5" in t), -1)
    assert i5 > idx[-1]
    # çeviri ön izlemede damgalı TR sayfası olarak görünür
    m = ctl.matching.for_annex(3)[0]
    win.preview.show_match(m.id)
    win.preview.set_stamped(True)
    assert win.preview.pages[0].stamp == "EK-3 Belge No. 1 TR"
    win.preview.set_stamped(False)


def test_main_window_smoke_screenshots(analyzed, tmp_path):
    win, _, _, _ = analyzed
    p = tmp_path / "ui_smoke.png"
    assert win.grab().save(str(p)) and p.stat().st_size > 5000


def test_empty_window_smoke(qapp, tmp_path):
    win = MainWindow(EkleController(use_llm=False), poll_ollama=False)
    win.resize(1440, 900)
    win.show()
    qapp.processEvents()
    assert not win.left.analyze_btn.isEnabled()
    assert not win.export_panel.btn.isEnabled()
    assert win.grab().save(str(tmp_path / "empty.png"))
    win.close()


# --- U1: MainWindow oturumun sahibi (strangler: aynı denetleyici nesnesi) ----


def test_main_window_session_denetleyiciyi_sarar(qapp) -> None:
    """`MainWindow(controller=c)` → aynı denetleyici oturumun motoru olur."""
    c = EkleController(use_llm=False, ocr=False)
    win = MainWindow(controller=c, poll_ollama=False, show_summary=False)
    try:
        assert win.ctl is c
        assert win.session.engine is c
    finally:
        win.close()


def test_main_window_verilen_oturumu_kullanir(qapp) -> None:
    """`MainWindow(session=s)` → `ctl` oturumun motorudur; yeni denetleyici kurulmaz."""
    from src.session import CaseSession

    s = CaseSession(engine=EkleController(use_llm=False, ocr=False))
    win = MainWindow(session=s, poll_ollama=False, show_summary=False)
    try:
        assert win.session is s
        assert win.ctl is s.engine
    finally:
        win.close()


# --- U4a: çeviri/ek ekleme çağrıları oturum üzerinden -----------------------


def test_translate_all_ve_ek_ekleme_oturuma_gider(analyzed, monkeypatch) -> None:
    """`_on_translate_all` ve `add_unmatched` denetleyiciyi değil oturumu çağırır."""
    win, ctl, _asked, _out = analyzed
    cagrilar: list[tuple] = []
    monkeypatch.setattr(win.session, "set_translate_all",
                        lambda value: cagrilar.append(("translate_all", value)))
    win._on_translate_all(False)
    assert cagrilar == [("translate_all", False)]

    acikta = ctl.matching.unmatched_documents if ctl.matching else []
    if not acikta:
        pytest.skip("yapay davada açıkta kalan belge yok")

    class _SahteEk:
        annex_number = 99
        title = "Konşimento"

    ekler: list[tuple] = []

    def sahte_ek_ekle(u, title: str, subject: str = ""):
        ekler.append((u.document_id, title, subject))
        return _SahteEk()

    monkeypatch.setattr(win.session, "add_unmatched_as_annex", sahte_ek_ekle)
    annex = win.add_unmatched(acikta[0], "Konşimento", "")
    assert ekler == [(acikta[0].document_id, "Konşimento", "")]
    assert annex is not None and annex.title == "Konşimento"


# --- U5: dışa aktarma çağrıları oturum üzerinden ----------------------------


def test_disa_aktarma_oturum_uzerinden(analyzed, monkeypatch) -> None:
    """`export_sync` ve iş parçacığı yolu (`start_export`) `session.translate_and_export` kullanır."""
    from src.models.schemas import ExportResult

    win, ctl, _asked, _out = analyzed
    cagrilar: list[tuple] = []

    def sahte_tve(mode=None, progress=None, cancel=None, translate_progress=None):
        cagrilar.append((mode, progress, cancel, translate_progress))
        return ExportResult(total_pages=3)

    def yasak(*a, **k):  # denetleyiciye düşerse test kırılır
        raise AssertionError("dışa aktarma denetleyici yerine oturumdan geçmeli")

    monkeypatch.setattr(win.session, "translate_and_export", sahte_tve)
    monkeypatch.setattr(ctl, "translate_and_export", yasak)

    # 1) senkron yol
    assert ctl.ready
    res = win.export_sync(ExportMode.SINGLE_MERGED)
    assert res.total_pages == 3
    assert cagrilar[-1][0] == ExportMode.SINGLE_MERGED

    # 2) iş parçacığı yolu: `_run` yerine işi doğrudan çağır
    isler: list = []
    monkeypatch.setattr(win, "_open_progress", lambda *a, **k: None)
    monkeypatch.setattr(win, "_run", lambda job, done, *a, **k: isler.append((job, done)))
    win.start_export()
    assert isler, "start_export işi kuyruğa vermeli"
    job, _done = isler[0]
    sonuc = job(lambda *a: None, lambda: False)
    assert sonuc.total_pages == 3
    assert cagrilar[-1][0] == win.export_panel.mode()

    # her iki yol da oturumdan geçti, denetleyici hiç çağrılmadı
    assert len(cagrilar) == 2


# --- U6a: otomatik kayıt ----------------------------------------------------


def _oturum_ve_pencere(tmp_path):
    """Yapay davayı eşleştirmeye kadar getirip pencereyi kurar (Ollama/Tesseract yok)."""
    from tests._session_yardim import oturum_kur

    from src.session import CaseSession

    oturum = oturum_kur(tmp_path, analiz=True)
    oturum.run_analysis(lambda _k, _c: False)
    assert oturum.stage.value == "matched"
    win = MainWindow(session=oturum, poll_ollama=False, show_summary=False)
    win.show()
    return oturum, win


def test_analiz_bitince_oturum_kaydedilir(qapp, tmp_path) -> None:
    """Analiz sonucu arayüze işlendikten sonra `_calisma/ekle_oturum.json` yazılır."""
    from src.session import CaseSession

    oturum, win = _oturum_ve_pencere(tmp_path)
    try:
        win._after_analysis(None)  # arka plan işi bittiğinde çağrılan yol
        qapp.processEvents()
        kayit = oturum.engine.work_dir / "ekle_oturum.json"
        assert kayit.is_file()
        yeni, uyarilar = CaseSession.load(kayit)
        assert uyarilar == []
        assert yeni.stage == oturum.stage
        assert len(yeni.engine.matching.matches) == len(oturum.engine.matching.matches)
    finally:
        win.close()


def test_disa_aktarma_bitince_oturum_kaydedilir(qapp, tmp_path) -> None:
    """Dışa aktarma bittiğinde de otomatik kayıt yapılır (tek çağrı)."""
    from src.models.schemas import ExportResult

    oturum, win = _oturum_ve_pencere(tmp_path)
    cagrilar: list[int] = []
    gercek = oturum.save

    def sayan(*a, **k):
        cagrilar.append(1)
        return gercek(*a, **k)

    oturum.save = sayan
    try:
        win._after_export(ExportResult(total_pages=12))
        qapp.processEvents()
        assert cagrilar == [1]
        assert (oturum.engine.work_dir / "ekle_oturum.json").is_file()
    finally:
        win.close()


# --- U6b: "Kayıtlı Davayı Aç…" ----------------------------------------------


def test_kayitli_dava_acilir(qapp, tmp_path, monkeypatch) -> None:
    """Kaydedilmiş dava yeni pencereye yüklenir; eşleşmeler görünümde listelenir."""
    kaynak, win = _oturum_ve_pencere(tmp_path)
    kayit = kaynak.save()
    win.close()

    bos = MainWindow(controller=EkleController(use_llm=False, ocr=False), poll_ollama=False, show_summary=False)
    bos.show()
    try:
        monkeypatch.setattr("src.ui.main_window.QFileDialog.getOpenFileName",
                            lambda *a, **k: (str(kayit), "Dava çalışması (*.json)"))
        bilgi: list[tuple] = []
        monkeypatch.setattr("src.ui.main_window.QMessageBox.information",
                            lambda *a, **k: bilgi.append(a[1:]))
        assert bos.tree.topLevelItemCount() == 0

        bos.open_saved_case()
        qapp.processEvents()

        assert bos.session.stage == kaynak.stage
        assert len(bos.ctl.matching.matches) == len(kaynak.engine.matching.matches)
        assert bos.tree.topLevelItemCount() == len(bos.ctl.annex_groups())
        assert bos.tree.topLevelItemCount() > 0
        assert "Kayıtlı dava açıldı" in bos.top_status.text()
        assert bilgi == [], "uyarı yoksa bilgi kutusu gösterilmemeli"
    finally:
        bos.close()


def test_kayitli_dava_bozuksa_mesaj_ve_akis_bozulmaz(qapp, tmp_path, monkeypatch) -> None:
    """Bozuk dosyada anlaşılır kutu gösterilir; oturum ve pencere çalışmaya devam eder."""
    kaynak, win = _oturum_ve_pencere(tmp_path)
    win.close()
    bozuk = tmp_path / "bozuk_oturum.json"
    bozuk.write_text("{ bu bir json değil", encoding="utf-8")

    pencere = MainWindow(controller=EkleController(use_llm=False, ocr=False), poll_ollama=False, show_summary=False)
    pencere.show()
    try:
        monkeypatch.setattr("src.ui.main_window.QFileDialog.getOpenFileName", lambda *a, **k: (str(bozuk), ""))
        kutular: list[tuple] = []
        monkeypatch.setattr("src.ui.main_window.QMessageBox.warning",
                            lambda *a, **k: kutular.append(a[1:]))

        pencere.open_saved_case()  # hata yükselmemeli
        qapp.processEvents()

        assert len(kutular) == 1
        assert "bozuk_oturum.json" in kutular[0][1] or "bozuk" in kutular[0][1].lower()
        assert pencere.session.stage.value == "new", "başarısız yükleme oturumu değiştirmemeli"
        assert pencere.top_status.text() != ""
    finally:
        pencere.close()
    assert kaynak.stage.value == "matched"


def test_otomatik_kayit_hatasi_akisi_bozmaz(qapp, tmp_path, monkeypatch) -> None:
    """Kayıt başarısız olsa bile pencere çalışmaya devam eder; hata kullanıcıya gösterilmez."""
    oturum, win = _oturum_ve_pencere(tmp_path)
    uyarilar: list[str] = []

    def patla(*_a, **_k):
        raise OSError("disk dolu")

    monkeypatch.setattr(oturum, "save", patla)
    monkeypatch.setattr("src.ui.main_window.log.warning", lambda *a, **k: uyarilar.append(a[0] if a else ""))
    try:
        win._after_analysis(None)  # hata yükselmemeli
        qapp.processEvents()
        assert "Analiz tamamlandı" in win.top_status.text()
        assert uyarilar, "otomatik kayıt hatası günlüğe yazılmalı"
        assert not (oturum.engine.work_dir / "ekle_oturum.json").exists()
    finally:
        win.close()
