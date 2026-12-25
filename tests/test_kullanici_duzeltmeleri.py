"""Kullanıcı düzeltmeleri dışa aktarılan PDF'e doğru yansıyor mu (offscreen Qt, Ollama yok).

Düzeltmeler: sürükle-bırak sıralama / ekler arası taşıma, onayla / reddet, çekmeceden yeni ek, bir dosyanın parçasını
yeni ek yapma. Her birinden sonra Tek Birleşik PDF üretilir ve sayfaların sağ üst köşesindeki damga dizisi ile
sayfa içerikleri (yerleşim planı + PDF) beklenenle karşılaştırılır.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

import pymupdf
import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication  # noqa: E402

from src.models.schemas import (  # noqa: E402
    ClientDocument, DocumentSegment, ExportMode, FileType, MatchStatus, UnmatchedDocument,
)
from src.ui.controller import EkleController  # noqa: E402
from src.ui.main_window import MainWindow  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT / "test_workspace"
PETITION = WORKSPACE / "Dava_Dilekcesi_Taslak.docx"
CLIENT_DIR = WORKSPACE / "muvekkil_gelen_ham_dosyalar"
STAMP_RX = re.compile(r"^EK-\d+(?: Belge No\. \d+)?(?: TR| Orijinal)?$")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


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


@pytest.fixture()
def ctl(workspace, tmp_path):
    petition, client = workspace
    c = EkleController(use_llm=False)
    c.petition, c.client_folder, c.output_dir = petition, client, tmp_path / "cikti"
    c.translate_enabled = False
    c.run_analysis(lambda kind, ctx: True)
    c.set_translate_all(False)
    return c


@pytest.fixture()
def win(qapp, workspace, tmp_path):
    petition, client = workspace
    c = EkleController(use_llm=False)
    c.petition, c.client_folder, c.output_dir = petition, client, tmp_path / "cikti"
    c.translate_enabled = False
    w = MainWindow(c, answer=lambda kind, ctx: True, poll_ollama=False, show_summary=False)
    w.resize(1440, 900)
    w.show()
    w.run_analysis_sync()
    c.set_translate_all(False)
    qapp.processEvents()
    yield w
    w.close()


def _export(ctl: EkleController):
    res = ctl.translate_and_export(ExportMode.SINGLE_MERGED)
    return res, ctl.plan


def _stamps(pdf: Path) -> list[str]:
    """Gövde sayfalarının sağ üst damgaları (fihrist / ara kapak sayfaları damgasızdır)."""
    out = []
    with pymupdf.open(pdf) as d:
        for p in d:
            w = p.rect.width
            t = " ".join(p.get_text("text", clip=pymupdf.Rect(w * 0.45, 0, w, 50)).split())
            if STAMP_RX.match(t):
                out.append(t)
    return out


def _plan_rows(plan) -> list[tuple[int, int, str, int, int]]:
    return [(i.annex_number, i.doc_no, i.source_pdf.name, i.page_start, i.page_end) for i in plan.items]


def _doc(ctl: EkleController, name: str) -> ClientDocument:
    return next(d for d in ctl.documents if d.original_name == name)


# ------------------------------------------------------------------------------------------- reddet / onayla
def test_reject_removes_pages_and_renumbers_stamps(ctl):
    res0, plan0 = _export(ctl)
    base = _stamps(res0.merged_pdf)
    assert base.count("EK-3 Belge No. 1") == 1 and base.count("EK-3 Belge No. 2") == 1
    ek3 = ctl.matching.for_annex(3)
    rejected_name = ctl.file_name(ek3[0])
    ctl.set_status(ek3[0].id, MatchStatus.USER_REJECTED)
    res, plan = _export(ctl)
    stamps = _stamps(res.merged_pdf)
    assert "EK-3 Belge No. 2" not in stamps and stamps.count("EK-3") == 1           # tek belge kaldı: sade damga
    assert not any(r[2].endswith(rejected_name) and r[0] == 3 for r in _plan_rows(plan))
    assert len(stamps) == len(base) - 1
    # reddi geri alıp onaylayınca eski çıktı döner
    ctl.set_status(ek3[0].id, MatchStatus.USER_CONFIRMED)
    res2, plan2 = _export(ctl)
    assert _stamps(res2.merged_pdf) == base and _plan_rows(plan2) == _plan_rows(plan0)


def test_confirm_does_not_change_output(ctl):
    res0, plan0 = _export(ctl)
    for m in list(ctl.matching.matches):
        ctl.set_status(m.id, MatchStatus.USER_CONFIRMED)
    res1, plan1 = _export(ctl)
    assert _stamps(res1.merged_pdf) == _stamps(res0.merged_pdf) and _plan_rows(plan1) == _plan_rows(plan0)


# ------------------------------------------------------------------------------------------- sürükle-bırak
def test_drag_drop_reorder_changes_document_order_in_output(win):
    ctl = win.ctl
    ek3 = ctl.matching.for_annex(3)
    first, second = ek3[0], ek3[1]
    n1, n2 = ctl.file_name(first), ctl.file_name(second)
    _, plan = _export(ctl)
    order = [r[2] for r in _plan_rows(plan) if r[0] == 3]
    win.tree.drop_match(second.id, 3, 0)                       # ikinciyi başa sürükle
    res, plan = _export(ctl)
    new_order = [r[2] for r in _plan_rows(plan) if r[0] == 3]
    assert new_order == order[::-1]
    assert [r[1] for r in _plan_rows(plan) if r[0] == 3] == [1, 2]       # Belge No. yeniden 1,2
    assert _stamps(res.merged_pdf).count("EK-3 Belge No. 1") == 1
    assert ctl.file_name(ctl.matching.for_annex(3)[0]) == n2 and ctl.file_name(ctl.matching.for_annex(3)[1]) == n1


def test_drag_drop_move_to_other_annex_restamps(win):
    ctl = win.ctl
    m = ctl.matching.for_annex(4)[0]
    src_pdf = None
    win.tree.drop_match(m.id, 1, 1)                            # EK-4'teki belgeyi EK-1'in sonuna bırak
    res, plan = _export(ctl)
    rows = _plan_rows(plan)
    stamps = _stamps(res.merged_pdf)
    assert not any(r[0] == 4 for r in rows) and not any(s.startswith("EK-4") for s in stamps)
    ek1 = [r for r in rows if r[0] == 1]
    assert len(ek1) == 2 and [r[1] for r in ek1] == [1, 2]
    assert "EK-1 Belge No. 1" in stamps and "EK-1 Belge No. 2" in stamps
    # taşınan belge EK-1'in 2. belgesi: kaynak dosyası WhatsApp görseli (EK-1'in ilk belgesi dilekçedeki sözleşme)
    assert ctl.file_name(ctl.matching.for_annex(1)[1]) == ctl.file_name(m)


# ------------------------------------------------------------------------------------------- çekmeceden ekle
def test_drawer_add_whole_file_becomes_next_annex_in_output(win):
    ctl = win.ctl
    u = next(x for x in ctl.matching.unmatched_documents if x.filename == "unutulan_konsimento_BL.pdf")
    annex = win.add_unmatched(u, "Konşimento (Bill of Lading)", "Yükün teslim alındığının ispatı")
    res, plan = _export(ctl)
    stamps = _stamps(res.merged_pdf)
    assert stamps[-1] == f"EK-{annex.annex_number}" and annex.annex_number == 5
    assert any(r[0] == 5 and r[2] for r in _plan_rows(plan))
    # fihrist sayfası yeni eki de listeler
    with pymupdf.open(res.merged_pdf) as d:
        assert "EK-5" in d[0].get_text("text") and "Konşimento" in d[0].get_text("text")
    # çekmeceden çıktı
    assert "unutulan_konsimento_BL.pdf" not in win.drawer.file_names()


# ------------------------------------------------------------------------------------------- parça ekle
def _add_compound(ctl: EkleController, tmp_path: Path) -> ClientDocument:
    pdf = tmp_path / "birlesik_parcalar.pdf"
    with pymupdf.open() as doc:
        for i in range(6):
            doc.new_page().insert_text((72, 120), f"Parca-sayfa {i + 1}")
        doc.save(pdf)
    d = ClientDocument(path=pdf, original_name=pdf.name, file_type=FileType.PDF, sha256="9" * 64,
                       size_bytes=pdf.stat().st_size, page_count=6)
    d.segments = [
        DocumentSegment(document_id=d.id, source_file=pdf.name, page_start=0, page_end=1, doc_type="Fatura",
                        detected_dates=[date(2026, 4, 26)], is_virtual=True),
        DocumentSegment(document_id=d.id, source_file=pdf.name, page_start=2, page_end=3, doc_type="Dekont",
                        is_virtual=True),
        DocumentSegment(document_id=d.id, source_file=pdf.name, page_start=4, page_end=5, title="Tutanak",
                        is_virtual=True),
    ]
    ctl.documents.append(d)
    ctl.matching.unmatched_documents.append(UnmatchedDocument(document_id=d.id, filename=pdf.name, page_range=(1, 6)))
    return d


def test_add_part_of_file_as_new_annex_exports_only_those_pages(ctl, tmp_path):
    d = _add_compound(ctl, tmp_path)
    ctl._refresh_unmatched(d.id)
    entry = next(e for e in ctl.drawer_entries() if e["doc"].id == d.id)
    part = next(p for p in entry["parts"] if p["pages"] == (3, 4))           # 2. parça (Dekont)
    annex = ctl.add_unmatched_as_annex(part["unmatched"], "Dekont parçası")
    res, plan = _export(ctl)
    rows = [r for r in _plan_rows(plan) if r[0] == annex.annex_number]
    assert rows == [(annex.annex_number, 1, rows[0][2], 2, 3)]                  # 0 tabanlı, kapsayıcı: 3-4. sayfalar
    with pymupdf.open(res.merged_pdf) as out:
        txt = [p.get_text("text") for p in out]
    stamp_pages = [i for i, p in enumerate(txt) if f"EK-{annex.annex_number}" in p and "Parca-sayfa" in p]
    assert [re.search(r"Parca-sayfa (\d)", txt[i]).group(1) for i in stamp_pages] == ["3", "4"]
    assert not any("Parca-sayfa 1" in t or "Parca-sayfa 5" in t for t in txt)         # kalan parçalar çıktıya girmedi
    # kalan iki parça çekmecede
    entry = next(e for e in ctl.drawer_entries() if e["doc"].id == d.id)
    assert sorted(p["pages"] for p in entry["parts"] if p["unmatched"]) == [(1, 2), (5, 6)]


def test_two_parts_of_same_file_in_different_annexes(ctl, tmp_path):
    d = _add_compound(ctl, tmp_path)
    ctl._refresh_unmatched(d.id)
    entry = next(e for e in ctl.drawer_entries() if e["doc"].id == d.id)
    p1 = next(p for p in entry["parts"] if p["pages"] == (1, 2))
    a1 = ctl.add_unmatched_as_annex(p1["unmatched"], "Fatura")
    entry = next(e for e in ctl.drawer_entries() if e["doc"].id == d.id)
    p3 = next(p for p in entry["parts"] if p["pages"] == (5, 6))
    a2 = ctl.add_unmatched_as_annex(p3["unmatched"], "Tutanak")
    res, plan = _export(ctl)
    rows = {r[0]: r for r in _plan_rows(plan)}
    assert (rows[a1.annex_number][3], rows[a1.annex_number][4]) == (0, 1)
    assert (rows[a2.annex_number][3], rows[a2.annex_number][4]) == (4, 5)
    with pymupdf.open(res.merged_pdf) as out:
        txt = [p.get_text("text") for p in out]
    got = {}
    for t in txt:
        mm = re.search(r"Parca-sayfa (\d)", t)
        if mm:
            got.setdefault(int(mm.group(1)), set()).update(re.findall(r"EK-\d+", t))
    assert set(got) == {1, 2, 5, 6}
    assert got[1] == got[2] == {f"EK-{a1.annex_number}"} and got[5] == got[6] == {f"EK-{a2.annex_number}"}


# ------------------------------------------------------------------------------------------- hepsi birden
def test_combined_corrections_one_export(win, tmp_path):
    ctl = win.ctl
    d = _add_compound(ctl, tmp_path)
    ctl._refresh_unmatched(d.id)
    ek3 = ctl.matching.for_annex(3)
    win.tree.drop_match(ek3[1].id, 3, 0)                                   # sürükle-bırak: sırayı değiştir
    ctl.set_status(ctl.matching.for_annex(2)[0].id, MatchStatus.USER_REJECTED)   # EK-2'yi reddet
    u = next(x for x in ctl.matching.unmatched_documents if x.filename == "unutulan_konsimento_BL.pdf")
    a5 = win.add_unmatched(u, "Konşimento", "")                              # çekmeceden tüm dosya
    entry = next(e for e in ctl.drawer_entries() if e["doc"].id == d.id)
    part = next(p for p in entry["parts"] if p["pages"] == (3, 4))
    a6 = ctl.add_unmatched_as_annex(part["unmatched"], "Dekont parçası")     # dosyanın parçası
    res, plan = _export(ctl)
    stamps = _stamps(res.merged_pdf)
    assert not any(s.startswith("EK-2") for s in stamps)
    assert stamps.count("EK-3 Belge No. 1") == 1 and stamps.count("EK-3 Belge No. 2") == 1
    assert stamps.index("EK-3 Belge No. 1") < stamps.index("EK-3 Belge No. 2")
    assert stamps[-3:] == [f"EK-{a5.annex_number}", f"EK-{a6.annex_number}", f"EK-{a6.annex_number}"]
    # kaynak dosyalar değişmedi
    assert (CLIENT_DIR / "unutulan_konsimento_BL.pdf").exists()


# ------------------------------------------------------------------------------------------- kapak / devam parçası
def test_replace_document_with_cover_part_drops_cover_pages_from_output(ctl):
    from src.models.schemas import MatchResult

    old = ctl.matching.for_annex(1)[0]
    cover = _doc(ctl, "unutulan_konsimento_BL.pdf")
    new_doc = _doc(ctl, "ofis_kira_sozlesmesi_alakasiz.pdf")
    ctl.matching.matches.append(MatchResult(annex_number=1, document_id=cover.id, confidence=80, rationale="kapak",
                                            order_in_annex=2, part_of=old.id))
    ctl._refresh_unmatched(cover.id)
    res0, plan0 = _export(ctl)
    n_old = len([r for r in _plan_rows(plan0) if r[0] == 1])
    assert n_old == 2                                                   # belge + kapak parçası aynı ekte
    new = ctl.replace_match(old.id, new_doc.id)
    res1, plan1 = _export(ctl)
    rows = [r for r in _plan_rows(plan1) if r[0] == 1]
    assert len(rows) == 1 and rows[0][2] != next(r[2] for r in _plan_rows(plan0) if r[0] == 1)
    assert _stamps(res1.merged_pdf).count("EK-1") == 1 or _stamps(res1.merged_pdf).count("EK-1") == new_doc.page_count
    ctl.undo_last_replace()
    _, plan2 = _export(ctl)
    assert _plan_rows(plan2) == _plan_rows(plan0)
