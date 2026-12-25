"""Çekmece alt belgeleri testleri. Ollama gerekmez (use_llm=False)."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import date
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

import pymupdf
import pytest

from src.models.schemas import (
    ClientDocument, DocumentSegment, FileType, MatchResult, MatchStatus, UnmatchedDocument,
)
from src.ui.controller import EkleController

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT / "test_workspace"
PETITION = WORKSPACE / "Dava_Dilekcesi_Taslak.docx"
CLIENT_DIR = WORKSPACE / "muvekkil_gelen_ham_dosyalar"

GENERIC = {"belge", "metin", "to", "sayin", "sayın", "tarih", "date", "page", "sayfa"}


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
    c.run_analysis(lambda kind, ctx: True)
    return c


def _add_compound_doc(ctl: EkleController, tmp_path: Path, name: str = "birlesik_tarama.pdf",
                      matched_first: bool = False) -> ClientDocument:
    """7 sayfalık, 3 alt belgeli (s.1-3 Fatura, s.4-5 Dekont, s.6-7 başlıklı belge) sentetik dosya."""
    pdf = tmp_path / name
    with pymupdf.open() as doc:
        for i in range(7):
            doc.new_page().insert_text((72, 72), f"Sayfa {i + 1}")
        doc.save(pdf)
    d = ClientDocument(path=pdf, original_name=name, file_type=FileType.PDF, sha256="0" * 64,
                       size_bytes=pdf.stat().st_size, page_count=7)
    d.segments = [
        DocumentSegment(document_id=d.id, source_file=name, page_start=0, page_end=2, doc_type="Fatura",
                        title="SAYIN", detected_dates=[date(2026, 4, 26)], is_virtual=True),
        DocumentSegment(document_id=d.id, source_file=name, page_start=3, page_end=4, doc_type="Dekont",
                        title="Banka dekontu", detected_dates=[date(2026, 4, 29)], is_virtual=True),
        DocumentSegment(document_id=d.id, source_file=name, page_start=5, page_end=6, doc_type="",
                        title="Kira Sözleşmesi Eki Teslim Tutanağı", is_virtual=True),
    ]
    ctl.documents.append(d)
    if matched_first:
        ctl.matching.matches.append(MatchResult(
            annex_number=1, document_id=d.id, segment_id=d.segments[0].id, confidence=88, rationale="test",
            status=MatchStatus.AUTO, order_in_annex=9))
        for s in d.segments[1:]:
            ctl.matching.unmatched_documents.append(UnmatchedDocument(
                document_id=d.id, segment_id=s.id, filename=name, page_range=s.page_range))
    else:
        ctl.matching.unmatched_documents.append(UnmatchedDocument(
            document_id=d.id, filename=name, page_range=(1, 7)))
    return d


def _entry(ctl: EkleController, doc: ClientDocument):
    return next((e for e in ctl.drawer_entries() if e["doc"].id == doc.id), None)


def test_fully_unmatched_compound_file_lists_all_parts(ctl, tmp_path):
    d = _add_compound_doc(ctl, tmp_path)
    e = _entry(ctl, d)
    assert e is not None and e["whole"] is not None
    assert len(e["parts"]) == len(d.segments) == 3
    assert [p["pages"] for p in e["parts"]] == [(1, 3), (4, 5), (6, 7)]
    assert all(p["annex"] is None and p["unmatched"] is not None for p in e["parts"])
    labels = [p["label"] for p in e["parts"]]
    assert labels[0] == "26.04.2026 tarihli Fatura"          # "SAYIN" başlığı ek bilgi olmaz
    assert labels[1].startswith("29.04.2026 tarihli Dekont")
    assert "Kira Sözleşmesi" in labels[2]                     # tür yok -> anlamlı başlık satırı
    for lb in labels:
        assert lb.strip().lower() not in GENERIC and len(lb) > 4


def test_single_segment_file_has_no_parts(ctl):
    singles = [e for e in ctl.drawer_entries() if len(e["doc"].segments) <= 1]
    assert singles and all(e["parts"] == [] and e["whole"] is not None for e in singles)


def test_adding_one_part_keeps_file_in_drawer(ctl, tmp_path):
    d = _add_compound_doc(ctl, tmp_path)
    e = _entry(ctl, d)
    mid = e["parts"][1]["unmatched"]
    annex = ctl.add_unmatched_as_annex(mid, ctl.suggest_annex_title(mid))
    e = _entry(ctl, d)
    assert e is not None, "dosya, kalan parçaları yüzünden çekmecede kalmalı"
    assert e["whole"] is None
    p0, p1, p2 = e["parts"]
    assert p1["annex"] == annex.annex_number and p1["unmatched"] is None
    assert p0["annex"] is None and p0["unmatched"] is not None
    assert p2["annex"] is None and p2["unmatched"] is not None
    m = [x for x in ctl.matching.matches if x.annex_number == annex.annex_number][0]
    assert m.segment_id == d.segments[1].id and m.status == MatchStatus.MANUAL
    assert annex.title.startswith("29.04.2026 tarihli Dekont")


def test_adding_all_parts_removes_file_from_drawer(ctl, tmp_path):
    d = _add_compound_doc(ctl, tmp_path)
    for _ in range(3):
        e = _entry(ctl, d)
        if e is None:
            break
        free = next(p["unmatched"] for p in e["parts"] if p["unmatched"] is not None)
        ctl.add_unmatched_as_annex(free, ctl.suggest_annex_title(free))
    assert _entry(ctl, d) is None
    assert not [u for u in ctl.matching.unmatched_documents if u.document_id == d.id]
    segs = {m.segment_id for m in ctl.matching.matches if m.document_id == d.id}
    assert segs == {s.id for s in d.segments}


def test_add_whole_file_removes_it(ctl, tmp_path):
    d = _add_compound_doc(ctl, tmp_path)
    ctl.add_unmatched_as_annex(_entry(ctl, d)["whole"], "Birleşik tarama")
    assert _entry(ctl, d) is None


def test_partially_matched_file_shows_matched_and_free_parts(ctl, tmp_path):
    d = _add_compound_doc(ctl, tmp_path, name="kismi.pdf", matched_first=True)
    e = _entry(ctl, d)
    assert e is not None and e["whole"] is None
    p0, p1, p2 = e["parts"]
    assert p0["annex"] == 1 and p0["unmatched"] is None
    assert p1["unmatched"] is not None and p2["unmatched"] is not None


def test_unmatched_preview_pages_ranges(ctl, tmp_path):
    d = _add_compound_doc(ctl, tmp_path)
    seg = d.segments[1]
    pages = ctl.unmatched_preview_pages(d.id, seg.id)
    assert [p.page_index for p in pages] == [3, 4]
    assert all(p.pdf.exists() and p.stamp is None for p in pages)
    assert "Sayfa 4" in pages[0].caption and "Dekont" in pages[0].caption
    whole = ctl.unmatched_preview_pages(d.id, None)
    assert [p.page_index for p in whole] == list(range(7))
    assert ctl.unmatched_preview_pages("yok", None) == []


def test_drawer_widget_tree(ctl, tmp_path):
    pytest.importorskip("PyQt6")
    from PyQt6.QtWidgets import QApplication

    from src.ui.widgets.drawer import BUTTON_TEXT, PART_BUTTON_TEXT, UnmatchedDrawer

    app = QApplication.instance() or QApplication([])
    d = _add_compound_doc(ctl, tmp_path)
    drawer = UnmatchedDrawer(ctl)
    app.processEvents()
    assert d.original_name in drawer.file_names()
    assert drawer.count() == len(drawer.file_names()) == len(ctl.drawer_entries())
    labels = drawer.part_labels(d.original_name)
    assert len(labels) == 3 and labels[0] == "26.04.2026 tarihli Fatura"
    texts = [b.text() for b in drawer.buttons()]
    assert texts.count(BUTTON_TEXT) >= 1 and texts.count(PART_BUTTON_TEXT) == 3
    # önizleme sinyali: bir parçaya tıklanınca (belge_id, segment_id)
    got = []
    drawer.previewRequested.connect(lambda doc_id, seg_id: got.append((doc_id, seg_id)))
    top = next(drawer.tree.topLevelItem(i) for i in range(drawer.count())
               if drawer.tree.topLevelItem(i).text(0) == d.original_name)
    drawer.tree.setCurrentItem(top.child(1))
    assert got and got[-1] == (d.id, d.segments[1].id)
    # bir parça ek yapılınca ağaç yenilenir: dosya kalır, ilgili parça gri 'eklendi'
    mid = ctl.drawer_entries()
    e = next(x for x in mid if x["doc"].id == d.id)
    ctl.add_unmatched_as_annex(e["parts"][1]["unmatched"], "Dekont")
    drawer.refresh()
    assert d.original_name in drawer.file_names()
    top = next(drawer.tree.topLevelItem(i) for i in range(drawer.count())
               if drawer.tree.topLevelItem(i).text(0) == d.original_name)
    assert "eklendi" in top.child(1).text(3 - 1)   # C_CAND sütunu
    assert [b.text() for b in drawer.buttons()].count(PART_BUTTON_TEXT) == 2
