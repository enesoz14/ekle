"""'Yerine Belge Seç…' testleri. Ollama gerekmez (use_llm=False)."""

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
from PyQt6.QtWidgets import QApplication, QToolButton  # noqa: E402

from src.models.schemas import (  # noqa: E402
    ClientDocument, DocumentSegment, ExportMode, FileType, MatchResult, MatchStatus, UnmatchedDocument,
)
from src.ui import style  # noqa: E402
from src.ui.controller import Q_MOVE, EkleController  # noqa: E402
from src.ui.dialogs.replace_dialog import ReplaceDocumentDialog  # noqa: E402
from src.ui.main_window import MainWindow  # noqa: E402
from src.ui.widgets import match_tree  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT / "test_workspace"
PETITION = WORKSPACE / "Dava_Dilekcesi_Taslak.docx"
CLIENT_DIR = WORKSPACE / "muvekkil_gelen_ham_dosyalar"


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
    c.run_analysis(lambda kind, ctx: True)
    return c


def _doc(ctl: EkleController, name: str) -> ClientDocument:
    return next(d for d in ctl.documents if d.original_name == name)


def _add_compound(ctl: EkleController, tmp_path: Path) -> ClientDocument:
    """7 sayfalık (her sayfada 'Sayfa N'), 3 parçalı, tamamen açıkta sentetik dosya."""
    pdf = tmp_path / "birlesik_tarama.pdf"
    with pymupdf.open() as doc:
        for i in range(7):
            doc.new_page().insert_text((72, 72), f"Sayfa {i + 1}")
        doc.save(pdf)
    d = ClientDocument(path=pdf, original_name=pdf.name, file_type=FileType.PDF, sha256="1" * 64,
                       size_bytes=pdf.stat().st_size, page_count=7)
    d.segments = [
        DocumentSegment(document_id=d.id, source_file=pdf.name, page_start=0, page_end=2, doc_type="Fatura",
                        detected_dates=[date(2026, 4, 26)], is_virtual=True),
        DocumentSegment(document_id=d.id, source_file=pdf.name, page_start=3, page_end=4, doc_type="Dekont",
                        detected_dates=[date(2026, 4, 29)], is_virtual=True),
        DocumentSegment(document_id=d.id, source_file=pdf.name, page_start=5, page_end=6,
                        title="Teslim Tutanağı Belgesi", is_virtual=True),
    ]
    ctl.documents.append(d)
    ctl.matching.unmatched_documents.append(UnmatchedDocument(document_id=d.id, filename=pdf.name, page_range=(1, 7)))
    return d


def _state(ctl: EkleController):
    return ([(m.id, m.annex_number, m.order_in_annex, m.document_id, m.segment_id, m.status, m.translate)
             for m in ctl.matching.matches],
            sorted((u.document_id, u.segment_id) for u in ctl.matching.unmatched_documents))


def _pages(pdf: Path) -> list[str]:
    with pymupdf.open(pdf) as d:
        return [p.get_text("text") for p in d]


def _first(texts: list[str], pattern: str, start: int = 0) -> int:
    return next((i for i in range(start, len(texts)) if re.search(pattern, texts[i])), -1)


# ------------------------------------------------------------------ temel değiştirme
def test_replace_keeps_slot_and_returns_old_to_drawer(ctl):
    ek3 = ctl.matching.for_annex(3)
    assert len(ek3) == 2
    first, old = ek3
    old_doc, old_name = old.document_id, ctl.file_name(old)
    new_doc = _doc(ctl, "ofis_kira_sozlesmesi_alakasiz.pdf")
    assert any(u.document_id == new_doc.id for u in ctl.matching.unmatched_documents)

    new = ctl.replace_match(old.id, new_doc.id)

    ek3 = ctl.matching.for_annex(3)
    assert [m.id for m in ek3] == [first.id, new.id]                 # aynı sıra
    assert [m.order_in_annex for m in ek3] == [1, 2] and new.order_in_annex == old.order_in_annex
    assert new.annex_number == 3 and new.document_id == new_doc.id and new.segment_id is None
    assert new.status == MatchStatus.MANUAL and new.confidence == 100
    assert new.rationale == f"Kullanıcı tarafından seçildi (yerine: {old_name})"
    assert ctl.match_by_id(old.id) is None
    # eski belge çekmeceye döndü, yeni belge çekmeceden çıktı
    ids = {u.document_id for u in ctl.matching.unmatched_documents}
    assert old_doc in ids and new_doc.id not in ids
    assert ctl.doc_no(new) == 2 and ctl.docs_in_annex(3) == 2
    # Türkçe belge: çeviri işareti yok; yabancı (Belge No. 1) aynen kaldı
    assert new.translate is False and first.translate is True
    assert ctl.can_undo and ctl.last_replace_label == "EK-3 Belge No. 2 değiştirildi"


def test_replace_sets_translate_for_foreign_replacement(ctl):
    old = ctl.matching.for_annex(1)[0]
    foreign = ctl.matching.for_annex(3)[0]
    fdoc = ctl.doc_by_id(foreign.document_id)
    ctl.matching.matches.remove(foreign)           # belgeyi serbest bırak (yabancı dilli)
    ctl._refresh_unmatched(fdoc.id)
    new = ctl.replace_match(old.id, fdoc.id)
    assert ctl.is_foreign(new) and new.translate is True
    ctl.undo_last_replace()
    ctl.set_translate_all(False)
    new = ctl.replace_match(old.id, fdoc.id)
    assert ctl.is_foreign(new) and new.translate is False   # kutu kapalıyken çevrilmez


def test_replace_errors(ctl):
    m = ctl.matching.for_annex(1)[0]
    with pytest.raises(ValueError):
        ctl.replace_match(m.id, m.document_id, m.segment_id)           # aynı belge
    with pytest.raises(ValueError):
        ctl.replace_match("yok", m.document_id)
    with pytest.raises(ValueError):
        ctl.replace_match(m.id, "yok-belge")
    d = _doc(ctl, "ofis_kira_sozlesmesi_alakasiz.pdf")
    with pytest.raises(ValueError):
        ctl.replace_match(m.id, d.id, page_range=(5, 3))
    with pytest.raises(ValueError):
        ctl.replace_match(m.id, d.id, page_range=(1, d.page_count + 1))
    with pytest.raises(ValueError):
        ctl.replace_match(m.id, d.id, "olmayan-parca")
    assert not ctl.can_undo                                            # hatalı denemeler iz bırakmaz
    assert not ctl._custom_segments


def test_export_after_replace_uses_new_document_and_keeps_stamps(ctl):
    ek3 = ctl.matching.for_annex(3)
    old = ek3[1]
    new_doc = _doc(ctl, "ofis_kira_sozlesmesi_alakasiz.pdf")
    ctl.set_translate_all(True)
    ctl.replace_match(old.id, new_doc.id)
    res = ctl.translate_and_export(ExportMode.SINGLE_MERGED)
    texts = _pages(res.merged_pdf)
    i_tr = _first(texts, r"EK-3 Belge No\. 1 TR")
    i_or = _first(texts, r"EK-3 Belge No\. 1 Orijinal")
    i_2 = _first(texts, r"EK-3 Belge No\. 2(?!\s*(TR|Orijinal))", i_or + 1)
    assert -1 not in (i_tr, i_or, i_2) and i_tr < i_or < i_2
    assert _first(texts, r"EK-3 Belge No\. 2 (TR|Orijinal)") == -1      # yeni belge Türkçe: TR/Orijinal yok
    # yeni belgenin içeriği (kira sözleşmesi) Belge No. 2 sayfasında, eski belgeninki yok
    with pymupdf.open(new_doc.path) as src:
        marker = " ".join(src[0].get_text("text").split())[:25]
    assert marker and marker in " ".join(texts[i_2].split())
    # delil tablosu ek başlığını değiştirmez
    assert [a.title for a in ctl.analysis.annexes if a.annex_number == 3]


def test_replace_then_second_replace_on_new_match(ctl):
    old = ctl.matching.for_annex(2)[0]
    d1 = _doc(ctl, "ofis_kira_sozlesmesi_alakasiz.pdf")
    d2 = _doc(ctl, "unutulan_konsimento_BL.pdf")
    n1 = ctl.replace_match(old.id, d1.id)
    n2 = ctl.replace_match(n1.id, d2.id)
    assert [m.id for m in ctl.matching.for_annex(2)] == [n2.id]
    ids = {u.document_id for u in ctl.matching.unmatched_documents}
    assert old.document_id in ids and d1.id in ids and d2.id not in ids
    assert "yerine: ofis_kira_sozlesmesi_alakasiz.pdf" in n2.rationale


# ------------------------------------------------------------------ başka ekten taşıma
def test_move_from_other_annex_renumbers_source(ctl):
    ek3 = ctl.matching.for_annex(3)
    ek1 = ctl.matching.for_annex(1)
    target = ek1[0]
    moved = ek3[0]                                    # EK-3 Belge No. 1 -> EK-1'in yerine
    assert ctl.conflicting_annex(target.id, moved.document_id, moved.segment_id) == 3
    ctl.replace_match(target.id, moved.document_id, moved.segment_id)
    left = ctl.matching.for_annex(3)
    assert len(left) == 1 and left[0].order_in_annex == 1             # EK-3 yeniden numaralandı
    assert ctl.match_by_id(moved.id) is None                           # oradan kaldırıldı
    assert len(ctl.matching.for_annex(1)) == len(ek1)                  # EK-1'de sayı aynı
    assert ctl.matching.for_annex(1)[0].document_id == moved.document_id
    assert ctl.match_by_id(target.id) is None
    assert target.document_id in {u.document_id for u in ctl.matching.unmatched_documents}


def test_no_conflict_for_free_document_or_custom_range(ctl):
    m = ctl.matching.for_annex(1)[0]
    free = _doc(ctl, "ofis_kira_sozlesmesi_alakasiz.pdf")
    assert ctl.conflicting_annex(m.id, free.id) is None
    other = ctl.matching.for_annex(3)[0]
    # özel aralık başka ekteki sayfalarla çakışıyorsa artık sorulur (aşağıdaki sayfa çakışması testleri)
    assert ctl.conflicting_annex(m.id, other.document_id, other.segment_id, page_range=(1, 1)) == 3


def test_move_question_text():
    assert EkleController().move_question(4)["question"] == "EK-4'ten alınıp buraya taşınsın mı?"
    assert EkleController().move_question(6)["question"] == "EK-6'dan alınıp buraya taşınsın mı?"
    assert EkleController().move_question(1)["question"] == "EK-1'den alınıp buraya taşınsın mı?"


# ------------------------------------------------------------------ parça ve özel sayfa aralığı
def test_choose_segment_of_compound_file(ctl, tmp_path):
    d = _add_compound(ctl, tmp_path)
    old = ctl.matching.for_annex(1)[0]
    seg = d.segments[1]
    new = ctl.replace_match(old.id, d.id, seg.id)
    assert new.segment_id == seg.id and ctl.page_range(new) == (4, 5)
    e = next(x for x in ctl.drawer_entries() if x["doc"].id == d.id)
    assert e["parts"][1]["annex"] == 1 and e["parts"][0]["unmatched"] is not None   # kalan parçalar çekmecede


def test_custom_page_range_creates_virtual_segment_and_exports_it(ctl, tmp_path):
    d = _add_compound(ctl, tmp_path)
    old = ctl.matching.for_annex(1)[0]
    n_segs = len(d.segments)
    new = ctl.replace_match(old.id, d.id, page_range=(4, 6))
    assert len(d.segments) == n_segs + 3        # seçilen aralık + kalan sayfalar (1–3 ve 7)
    seg = next(s for s in d.segments if s.id == new.segment_id)
    assert (seg.page_start, seg.page_end) == (3, 5)                    # 0 tabanlı, kapsayıcı
    assert seg.page_range == (4, 6) and seg.is_virtual and seg.document_id == d.id
    assert ctl.page_range(new) == (4, 6) and seg.id in ctl._custom_segments
    assert ctl.preview_pages(new.id, stamped=True)[0].page_index == 3
    # çekmecede dosyanın kalan sayfaları görünür; kullanılan aralık gri satır
    e = next(x for x in ctl.drawer_entries() if x["doc"].id == d.id)
    assert [(p["pages"], p["annex"]) for p in e["parts"]] == [((1, 3), None), ((4, 6), 1), ((7, 7), None)]
    res = ctl.translate_and_export(ExportMode.SINGLE_MERGED)
    texts = _pages(res.merged_pdf)
    body = [t for t in texts if re.search(r"Sayfa [1-7]\b", t) and "EK-1" in t]
    nums = [int(re.search(r"Sayfa ([1-7])\b", t).group(1)) for t in body]
    assert nums[-3:] == [4, 5, 6], nums
    for k in (1, 2, 3, 7):
        assert not any(f"Sayfa {k}\n" in t or t.strip().endswith(f"Sayfa {k}") for t in body[-3:])


def test_custom_range_covering_a_segment_does_not_consume_it(ctl, tmp_path):
    d = _add_compound(ctl, tmp_path)
    old = ctl.matching.for_annex(1)[0]
    ctl.replace_match(old.id, d.id, page_range=(4, 5))                 # tam olarak 2. ana parça
    e = next(x for x in ctl.drawer_entries() if x["doc"].id == d.id)
    assert [(p["pages"], p["annex"]) for p in e["parts"]] == [((1, 3), None), ((4, 5), 1), ((6, 7), None)]
    assert [p["label"] for p in e["parts"] if p["unmatched"]] == ["Kalan sayfalar (1–3)", "Kalan sayfalar (6–7)"]
    free = [u for u in ctl.matching.unmatched_documents if u.document_id == d.id]
    assert len(free) == 2 and all(u.segment_id in ctl._remainder_segments for u in free)


def test_remainder_pages_can_become_annex_and_undo_restores(ctl, tmp_path):
    d = _add_compound(ctl, tmp_path)
    segs0 = list(d.segments)
    old = ctl.matching.for_annex(1)[0]
    ctl.replace_match(old.id, d.id, page_range=(4, 6))
    e = next(x for x in ctl.drawer_entries() if x["doc"].id == d.id)
    last = next(p for p in e["parts"] if p["pages"] == (7, 7))
    assert last["label"] == "Kalan sayfa (7)"
    ctl.add_unmatched_as_annex(last["unmatched"], "Son sayfa")
    e = next(x for x in ctl.drawer_entries() if x["doc"].id == d.id)
    assert [p["pages"] for p in e["parts"] if p["unmatched"]] == [(1, 3)]
    assert ctl.undo_last_replace()
    assert d.segments == segs0 and not ctl._remainder_segments
    assert [u.segment_id for u in ctl.matching.unmatched_documents if u.document_id == d.id] == [None]


# ------------------------------------------------------------------ parçalar (part_of)
def test_parts_of_replaced_document_leave_with_it_and_undo_restores(ctl):
    old = ctl.matching.for_annex(1)[0]
    cover = _doc(ctl, "unutulan_konsimento_BL.pdf")
    new_doc = _doc(ctl, "ofis_kira_sozlesmesi_alakasiz.pdf")
    ctl.matching.matches.append(MatchResult(
        annex_number=1, document_id=cover.id, confidence=80, rationale="kapak", order_in_annex=2, part_of=old.id))
    ctl._refresh_unmatched(cover.id)
    assert ctl.docs_in_annex(1) == 1
    before = _state(ctl)
    new = ctl.replace_match(old.id, new_doc.id)
    assert [m.id for m in ctl.matching.for_annex(1)] == [new.id]       # kapak da çıktı
    assert not [m for m in ctl.matching.matches if m.part_of]
    ids = {u.document_id for u in ctl.matching.unmatched_documents}
    assert cover.id in ids and old.document_id in ids
    ctl.undo_last_replace()
    assert _state(ctl) == before
    assert any(m.part_of == old.id for m in ctl.matching.matches)


# ------------------------------------------------------------------ kapsayıcı dosyalar
def test_containers_are_not_selectable(ctl, tmp_path):
    zip_path = tmp_path / "faturalar.zip"
    zip_path.write_bytes(b"PK")
    z = ClientDocument(path=zip_path, original_name="faturalar.zip", file_type=FileType.ZIP, sha256="2" * 64,
                       size_bytes=2, page_count=0)
    child = ClientDocument(path=tmp_path / "ic.pdf", original_name="ic.pdf", file_type=FileType.PDF, sha256="3" * 64,
                           size_bytes=0, parent_id=z.id, page_count=0)
    eml = ClientDocument(path=tmp_path / "a.eml", original_name="a.eml", file_type=FileType.EML, sha256="4" * 64,
                         size_bytes=1, page_count=1)
    att = ClientDocument(path=tmp_path / "ek.pdf", original_name="ek.pdf", file_type=FileType.PDF, sha256="5" * 64,
                         size_bytes=0, parent_id=eml.id, page_count=1)
    ctl.documents += [z, child, eml, att]
    assert ctl.is_container(z) and ctl.is_container(eml) and not ctl.is_container(att)
    names = [e["doc"].original_name for e in ctl.document_tree()]
    assert "faturalar.zip" not in names and "a.eml" not in names and "ek.pdf" in names
    m = ctl.matching.for_annex(1)[0]
    with pytest.raises(ValueError):
        ctl.replace_match(m.id, z.id)
    assert all(c["doc"].id not in (z.id, eml.id) for c in ctl.replacement_candidates(m.id))
    # gerçek klasörde de ZIP'in kendisi sayfasız kapsayıcıdır
    assert not any(e["doc"].file_type == FileType.ZIP for e in ctl.document_tree())


# ------------------------------------------------------------------ sayfa çakışması
def _two_custom(ctl, tmp_path, r2=(3, 5)):
    d = _add_compound(ctl, tmp_path)
    ek2 = ctl.matching.for_annex(2)[0]
    ek1 = ctl.matching.for_annex(1)[0]
    m2 = ctl.replace_match(ek2.id, d.id, page_range=r2)
    return d, ek1, m2


def test_overlap_is_reported_with_pages_and_question_text(ctl, tmp_path):
    d, ek1, m2 = _two_custom(ctl, tmp_path)
    info = ctl.conflict_info(ek1.id, d.id, None, (4, 6))
    assert info == {"annex": 2, "pages": (4, 5)}
    assert ctl.conflicting_annex(ek1.id, d.id, None, (6, 7)) is None          # çakışma yok
    q = ctl.move_question(2, (4, 5))["question"]
    assert q == "EK-2'deki 4–5. sayfalar buraya alınsın mı?"
    assert ctl.move_question(4, (7, 7))["question"] == "EK-4'teki 7. sayfa buraya alınsın mı?"


def test_partial_overlap_keeps_remaining_pages_in_other_annex(ctl, tmp_path):
    d, ek1, m2 = _two_custom(ctl, tmp_path)                       # EK-2: s. 3–5
    new = ctl.replace_match(ek1.id, d.id, page_range=(4, 6))     # EK-1: s. 4–6
    assert ctl.page_range(new) == (4, 6)
    ek2 = ctl.matching.for_annex(2)
    assert len(ek2) == 1 and ek2[0].id == m2.id and ctl.page_range(ek2[0]) == (3, 3)
    assert ek2[0].segment_id in ctl._custom_segments


def test_full_overlap_removes_other_match(ctl, tmp_path):
    d, ek1, m2 = _two_custom(ctl, tmp_path)
    ctl.replace_match(ek1.id, d.id, page_range=(2, 6))
    assert ctl.match_by_id(m2.id) is None and ctl.matching.for_annex(2) == []


def test_middle_overlap_splits_other_match_in_two_pieces_and_undo(ctl, tmp_path):
    d, ek1, m2 = _two_custom(ctl, tmp_path, r2=(2, 6))
    before = _state(ctl)
    ctl.replace_match(ek1.id, d.id, page_range=(4, 4))
    ek2 = ctl.matching.for_annex(2)
    assert [ctl.page_range(m) for m in ek2] == [(2, 3), (5, 6)] and [m.order_in_annex for m in ek2] == [1, 2]
    ctl.undo_last_replace()
    assert _state(ctl) == before
    assert [ctl.page_range(m) for m in ctl.matching.for_annex(2)] == [(2, 6)]


def test_window_asks_about_overlapping_pages(win_overlap):
    win, d, ek1 = win_overlap
    win.holder["move"] = False
    assert win.apply_replacement(ek1.id, d.id, None, (4, 6)) is False
    q = [c for k, c in win.asked if k == Q_MOVE][-1]
    assert q["question"] == "EK-2'deki 4–5. sayfalar buraya alınsın mı?" and q["pages"] == (4, 5)
    assert not win.ctl.can_undo or win.ctl.last_replace_label.startswith("EK-2")   # yalnız ilk (hazırlık) işlemi var
    win.holder["move"] = True
    assert win.apply_replacement(ek1.id, d.id, None, (4, 6)) is True


def test_custom_range_inherits_type_of_host_segment(ctl, tmp_path):
    d = _add_compound(ctl, tmp_path)
    old = ctl.matching.for_annex(1)[0]
    new = ctl.replace_match(old.id, d.id, page_range=(4, 4))
    seg = next(s for s in d.segments if s.id == new.segment_id)
    assert seg.doc_type == "Dekont" and seg.detected_dates == [date(2026, 4, 29)]
    assert ctl.segment_label(d, seg).startswith("29.04.2026 tarihli Dekont")


# ------------------------------------------------------------------ geri al
def test_undo_restores_everything(ctl, tmp_path):
    d = _add_compound(ctl, tmp_path)
    before = _state(ctl)
    segs_before = len(d.segments)
    old = ctl.matching.for_annex(3)[1]
    other = ctl.matching.for_annex(1)[0]
    ctl.replace_match(old.id, d.id, page_range=(2, 3))
    assert _state(ctl) != before and len(d.segments) == segs_before + 3   # aralık + 2 kalan sayfa parçası
    assert ctl.undo_last_replace() == "EK-3 Belge No. 2 değiştirildi"
    assert _state(ctl) == before
    assert len(d.segments) == segs_before and not ctl._custom_segments
    assert ctl.match_by_id(old.id) is not None and ctl.match_by_id(other.id) is not None
    assert not ctl.can_undo and ctl.undo_last_replace() is None
    # taşıma içeren işlem de geri alınır
    moved = ctl.matching.for_annex(3)[0]
    before = _state(ctl)
    ctl.replace_match(other.id, moved.document_id, moved.segment_id)
    assert _state(ctl) != before
    ctl.undo_last_replace()
    assert _state(ctl) == before


def test_undo_is_a_stack(ctl):
    s0 = _state(ctl)
    a = ctl.matching.for_annex(2)[0]
    b = ctl.matching.for_annex(4)[0]
    d1 = _doc(ctl, "ofis_kira_sozlesmesi_alakasiz.pdf")
    d2 = _doc(ctl, "unutulan_konsimento_BL.pdf")
    ctl.replace_match(a.id, d1.id)
    s1 = _state(ctl)
    ctl.replace_match(b.id, d2.id)
    ctl.undo_last_replace()
    assert _state(ctl) == s1
    ctl.undo_last_replace()
    assert _state(ctl) == s0


def test_new_analysis_clears_undo(ctl):
    m = ctl.matching.for_annex(2)[0]
    ctl.replace_match(m.id, _doc(ctl, "ofis_kira_sozlesmesi_alakasiz.pdf").id)
    assert ctl.can_undo
    ctl.reset()
    assert not ctl.can_undo and not ctl._custom_segments


# ------------------------------------------------------------------ adaylar
def test_candidates_prioritize_best_candidate_for_this_annex(ctl, tmp_path):
    d = _add_compound(ctl, tmp_path)
    m = ctl.matching.for_annex(1)[0]
    far = _doc(ctl, "unutulan_konsimento_BL.pdf")
    for u in ctl.matching.unmatched_documents:
        u.best_candidate_annex, u.best_candidate_score = None, 0
        if u.document_id == far.id:
            u.best_candidate_annex, u.best_candidate_score = 1, 52
        if u.document_id == d.id:
            u.best_candidate_annex, u.best_candidate_score = 1, 71
    cands = ctl.replacement_candidates(m.id)
    assert 1 <= len(cands) <= 5
    assert [c["doc"].id for c in cands[:3]] == [d.id] * 3 and cands[0]["score"] == 71   # birleşik dosyanın 3 parçası
    assert {c["seg"].id for c in cands[:3]} == {s.id for s in d.segments}
    assert cands[3]["doc"].id == far.id and cands[3]["score"] == 52
    assert all(c["doc"].id != m.document_id or c["seg"] != ctl.segment_of(m) for c in cands)   # kendisi önerilmez
    assert ctl.replacement_candidates("yok") == []


def test_candidates_limit_five(ctl, tmp_path):
    for i in range(8):
        (tmp_path / f"k{i}").mkdir()
        d = _add_compound(ctl, tmp_path / f"k{i}")
        for u in ctl.matching.unmatched_documents:
            if u.document_id == d.id:
                u.best_candidate_annex, u.best_candidate_score = 2, 50 + i
    m = ctl.matching.for_annex(2)[0]
    cands = ctl.replacement_candidates(m.id)
    assert len(cands) == 5
    assert [c["score"] for c in cands] == sorted((c["score"] for c in cands), reverse=True)


# ------------------------------------------------------------------ arayüz
@pytest.fixture()
def win(qapp, workspace, tmp_path):
    petition, client = workspace
    c = EkleController(use_llm=False)
    c.petition, c.client_folder, c.output_dir = petition, client, tmp_path / "cikti"
    asked = []
    holder = {"move": True}

    def answer(kind, ctx):
        asked.append((kind, ctx))
        return holder["move"] if kind == Q_MOVE else True

    w = MainWindow(c, answer=answer, poll_ollama=False, show_summary=False)
    w.holder = holder
    w.asked = asked
    w.resize(1440, 900)
    w.show()
    w.run_analysis_sync()
    qapp.processEvents()
    yield w
    w.close()


def _row_buttons(win: MainWindow):
    out = {}
    for i in range(win.tree.topLevelItemCount()):
        top = win.tree.topLevelItem(i)
        for j in range(top.childCount()):
            it = top.child(j)
            mid = it.data(0, match_tree.ROLE_MATCH)
            if not mid:
                continue
            w = win.tree.itemWidget(it, match_tree.C_ACT)
            out[mid] = [b for b in w.findChildren(QToolButton) if b.text() == "Değiştir"]
    return out


def test_every_row_has_change_button_weak_rows_emphasized(win):
    btns = _row_buttons(win)
    assert btns and all(len(v) == 1 for v in btns.values())
    for mid, (b,) in btns.items():
        assert b.toolTip() == "Yerine Belge Seç…"
        m = win.ctl.match_by_id(mid)
        weak = m.status == MatchStatus.AUTO and style.badge_kind(m.confidence) != "green"
        assert b.objectName() == ("replaceStrong" if weak else "replace")
    # onaylanmış/elle satırda vurgu yok
    mid = next(iter(btns))
    win.tree._set_status(mid, MatchStatus.USER_CONFIRMED)
    QApplication.processEvents()
    assert _row_buttons(win)[mid][0].objectName() == "replace"


def test_change_button_emits_request(win, monkeypatch):
    monkeypatch.setattr(ReplaceDocumentDialog, "exec", lambda self: 0)   # modal pencere açılmasın
    got = []
    win.tree.replaceRequested.connect(got.append)
    mid, (b,) = next(iter(_row_buttons(win).items()))
    b.click()
    assert got == [mid]


def test_window_replace_flow_status_and_undo(win):
    ctl = win.ctl
    old = ctl.matching.for_annex(3)[1]
    d = next(x for x in ctl.documents if x.original_name == "ofis_kira_sozlesmesi_alakasiz.pdf")
    assert win.apply_replacement(old.id, d.id) is True
    assert not win.asked or all(k != Q_MOVE for k, _ in win.asked)
    assert "EK-3 Belge No. 2 değiştirildi" in win.top_status.text()
    # SIRA3I I2: tek "Geri Al" — yerine belge ağacı etkiler, düğme ağaç kartı başlığında.
    assert "Geri Al" in win.tree_undo_btn.text() and not win.tree_undo_btn.isHidden()
    assert any(win.tree.topLevelItem(2).child(k).text(0).startswith("＋ Belge No. 2")
               for k in range(win.tree.topLevelItem(2).childCount()))
    assert "Elle seçildi" in [win.tree.topLevelItem(2).child(k).text(2)
                              for k in range(win.tree.topLevelItem(2).childCount())]
    assert win.kpi_unmatched.value.text() == str(len(ctl.matching.unmatched_documents))
    # Ctrl+Z kısayolu da aynı işi yapar
    win._undo_shortcut.activated.emit()
    assert ctl.match_by_id(old.id) is not None and win.tree_undo_btn.isHidden()
    assert "geri alındı" in win.top_status.text()
    assert "ofis_kira_sozlesmesi_alakasiz.pdf" in win.drawer.file_names()


def test_window_move_question_yes_and_no(win):
    ctl = win.ctl
    target = ctl.matching.for_annex(1)[0]
    moved = ctl.matching.for_annex(4)[0]
    win.holder["move"] = False
    assert win.apply_replacement(target.id, moved.document_id, moved.segment_id) is False
    assert ctl.match_by_id(target.id) is not None and not ctl.can_undo      # Vazgeç: hiçbir şey değişmedi
    q = [c for k, c in win.asked if k == Q_MOVE][-1]
    assert q["question"] == "EK-4'ten alınıp buraya taşınsın mı?" and q["from_annex"] == 4
    win.holder["move"] = True
    assert win.apply_replacement(target.id, moved.document_id, moved.segment_id) is True
    assert ctl.matching.for_annex(4) == []
    assert ctl.matching.for_annex(1)[0].document_id == moved.document_id


def test_replace_blocked_while_busy(win, monkeypatch):
    monkeypatch.setattr(ReplaceDocumentDialog, "exec", lambda self: pytest.fail("meşgulken pencere açılmamalı"))
    m = win.ctl.matching.for_annex(2)[0]
    win._busy = True
    win.open_replace_dialog(m.id)        # sessizce çıkar (iletişim kutusu açılmaz)
    win.undo_replace()
    win._busy = False


def test_context_menu_has_replace_action(win, monkeypatch):
    from PyQt6.QtWidgets import QMenu

    monkeypatch.setattr(ReplaceDocumentDialog, "exec", lambda self: 0)
    it = win.tree.topLevelItem(0).child(0)
    got = []
    win.tree.replaceRequested.connect(got.append)
    orig = QMenu.exec
    QMenu.exec = lambda self, *a, **k: next(a for a in self.actions() if a.text().startswith("Yerine Belge Seç"))
    try:
        rect = win.tree.visualItemRect(it)
        win.tree._context_menu(rect.center())
    finally:
        QMenu.exec = orig
    assert got == [it.data(0, match_tree.ROLE_MATCH)]


# ------------------------------------------------------------------ pencere
def test_dialog_lists_all_files_candidates_search_range(win, tmp_path):
    ctl = win.ctl
    comp = _add_compound(ctl, tmp_path)
    ctl.matching.unmatched_documents[-1].best_candidate_annex = 3
    ctl.matching.unmatched_documents[-1].best_candidate_score = 66
    old = ctl.matching.for_annex(3)[1]
    dlg = ReplaceDocumentDialog(ctl, old.id)
    dlg.show()
    QApplication.processEvents()
    names = [dlg.tree.topLevelItem(i).data(0, 0x100) for i in range(dlg.tree.topLevelItemCount())]
    assert len(names) == len(ctl.documents)                              # klasördeki tüm dosyalar
    top = next(dlg.tree.topLevelItem(i) for i in range(dlg.tree.topLevelItemCount())
               if dlg.tree.topLevelItem(i).text(0).startswith("birlesik_tarama.pdf"))
    assert top.childCount() == 3 and top.child(0).text(0) == "26.04.2026 tarihli Fatura"
    assert top.child(0).text(1) == "s. 1–3"
    assert any(dlg.tree.topLevelItem(i).text(2).startswith("EK-") for i in range(dlg.tree.topLevelItemCount()))
    assert 1 <= dlg.cands.count() <= 5 and "birlesik_tarama.pdf" in dlg.cands.item(0).text()
    assert not dlg._ok.isEnabled() and dlg.selection() is None

    # aday seçince ağaçta o parça/dosya seçilir; sayfa aralığı varsayılanı parçanın aralığı
    dlg._on_candidate(dlg.cands.item(0))
    sel = dlg.selection()
    assert sel is not None and sel[0] == comp.id and sel[2] is None
    assert dlg._ok.isEnabled()

    # parçayı seç: aralık 4–5 gelir; daraltınca özel aralık döner
    dlg.tree.setCurrentItem(top.child(1))
    assert (dlg.sp_from.value(), dlg.sp_to.value()) == (4, 5) and dlg.selection() == (comp.id, comp.segments[1].id, None)
    dlg.sp_from.setValue(5)
    assert dlg.selection() == (comp.id, comp.segments[1].id, (5, 5))
    dlg.sp_from.setValue(4)
    assert dlg.selection()[2] is None
    # from > to düzeltilir
    dlg.sp_to.setValue(4)
    dlg.sp_from.setValue(5)
    assert dlg.sp_from.value() <= dlg.sp_to.value()
    # dosyanın tamamı: 1–7
    dlg.tree.setCurrentItem(top)
    assert (dlg.sp_from.value(), dlg.sp_to.value(), dlg.sp_to.maximum()) == (1, 7, 7)
    assert dlg.selection() == (comp.id, None, None)

    # arama: dosya adına ve parça adına göre
    dlg.search.setText("dekont")
    assert not top.isHidden() and top.child(0).isHidden() and not top.child(1).isHidden()
    dlg.search.setText("yokboyleadxx")
    assert all(dlg.tree.topLevelItem(i).isHidden() for i in range(dlg.tree.topLevelItemCount()))
    dlg.search.setText("")
    assert not top.isHidden() and not top.child(0).isHidden()

    # şu anki belgenin kendisi seçilemez (varsayılan aralıkla)
    cur = dlg._find_item(old.document_id, old.segment_id) or dlg._find_item(old.document_id, None)
    dlg.tree.setCurrentItem(cur)
    assert not dlg._ok.isEnabled()
    dlg.close()


def test_dialog_preview_renders_and_navigates(win, tmp_path):
    ctl = win.ctl
    comp = _add_compound(ctl, tmp_path)
    old = ctl.matching.for_annex(1)[0]
    dlg = ReplaceDocumentDialog(ctl, old.id)
    dlg.show()
    top = next(dlg.tree.topLevelItem(i) for i in range(dlg.tree.topLevelItemCount())
               if dlg.tree.topLevelItem(i).text(0).startswith("birlesik_tarama.pdf"))
    dlg.tree.setCurrentItem(top.child(0))        # sayfalar 1–3
    pm = dlg.pv.pixmap()
    assert pm is not None and not pm.isNull()
    assert "Sayfa 1" in dlg.pv_caption.text() and dlg.pv_pos.text() == "1 / 3"
    assert not dlg.pv_prev.isEnabled() and dlg.pv_next.isEnabled()
    dlg.pv_next.click()
    dlg.pv_next.click()
    assert dlg.pv_pos.text() == "3 / 3" and not dlg.pv_next.isEnabled()
    dlg.sp_to.setValue(2)                         # aralık daralınca sayfa içeride kalır
    assert dlg.pv_pos.text() == "1 / 2"
    dlg.close()


def test_dialog_accept_applies_through_window(win, tmp_path):
    ctl = win.ctl
    comp = _add_compound(ctl, tmp_path)
    old = ctl.matching.for_annex(1)[0]
    dlg = ReplaceDocumentDialog(ctl, old.id)
    top = next(dlg.tree.topLevelItem(i) for i in range(dlg.tree.topLevelItemCount())
               if dlg.tree.topLevelItem(i).text(0).startswith("birlesik_tarama.pdf"))
    dlg.tree.setCurrentItem(top.child(2))
    dlg.sp_from.setValue(7)
    sel = dlg.selection()
    assert sel == (comp.id, comp.segments[2].id, (7, 7))
    assert win.apply_replacement(old.id, *sel)
    new = ctl.matching.for_annex(1)[0]
    assert ctl.page_range(new) == (7, 7) and new.status == MatchStatus.MANUAL


@pytest.fixture()
def win_overlap(win, tmp_path):
    ctl = win.ctl
    d = _add_compound(ctl, tmp_path)
    ek2 = ctl.matching.for_annex(2)[0]
    ek1 = ctl.matching.for_annex(1)[0]
    win.holder["move"] = True
    assert win.apply_replacement(ek2.id, d.id, None, (3, 5))
    return win, d, ek1


def test_yerine_belge_sec_ve_geri_alma_oturum_uzerinden(win, monkeypatch):
    """U3: 'Yerine Belge Seç' ve 'Geri Al' session temsilcilerinden geçer; davranış aynı kalır."""
    cagrilar = []
    gercek_replace, gercek_undo = win.session.replace, win.session.undo

    def sahte_replace(*args, **kwargs):
        cagrilar.append("replace")
        return gercek_replace(*args, **kwargs)

    def sahte_undo(*args, **kwargs):
        cagrilar.append("undo")
        return gercek_undo(*args, **kwargs)

    monkeypatch.setattr(win.session, "replace", sahte_replace)
    monkeypatch.setattr(win.session, "undo", sahte_undo)
    ctl = win.ctl
    old = ctl.matching.for_annex(3)[1]
    d = next(x for x in ctl.documents if x.original_name == "ofis_kira_sozlesmesi_alakasiz.pdf")
    assert win.apply_replacement(old.id, d.id) is True
    assert cagrilar == ["replace"]
    assert "EK-3 Belge No. 2 değiştirildi" in win.top_status.text()
    win.undo_replace()
    assert cagrilar == ["replace", "undo"]
    assert ctl.match_by_id(old.id) is not None and win.tree_undo_btn.isHidden()