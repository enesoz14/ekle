from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from docx import Document
from docx.oxml.ns import qn

from src.ai_local import ollama_client as oc
from src.models.schemas import ConsistencyIssueType as T
from src.models.schemas import NumberingFix
from src.parsers import docx_updater as du
from src.parsers import petition_analyzer as pa

ROOT = Path(__file__).resolve().parents[1]
PETITION = ROOT / "test_data" / "dilekce_ornek.docx"


@pytest.fixture(autouse=True)
def no_ollama(monkeypatch):
    monkeypatch.setattr(oc, "is_available", lambda *a, **k: False)


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_has_evidence_table_false_on_sample():
    assert du.has_evidence_table(PETITION) is False


def test_apply_fix_on_sample(tmp_path):
    before = _sha(PETITION)
    a = pa.analyze_petition(PETITION, numbered_only=False)
    out = du.apply_numbering_fix(PETITION, a, a.proposed_fix, tmp_path / "fixed.docx")
    assert _sha(PETITION) == before and out.exists()
    text = "\n".join(p.text for p in Document(str(out)).paragraphs)
    assert "Kira Sözleşmesi (EK-1)" in text
    assert "ihtarnamesi (EK-2)" in text
    assert "faturalar (EK-3)" in text
    assert "banka dekontundan (EK-4) anlaşılmaktadır" in text

    again = pa.analyze_petition(out)
    assert not again.needs_numbering_confirmation
    assert not ({T.DUPLICATE_NUMBER, T.SKIPPED_NUMBER, T.OUT_OF_ORDER} & {i.type for i in again.issues})
    assert sorted(x.annex_number for x in again.annexes) == [1, 2, 3, 4]
    assert again.proposed_fix is None


def test_apply_fix_is_idempotent_second_pass(tmp_path):
    a = pa.analyze_petition(PETITION, numbered_only=False)
    out1 = du.apply_numbering_fix(PETITION, a, a.proposed_fix, tmp_path / "f1.docx")
    out2 = du.apply_numbering_fix(out1, a, a.proposed_fix, tmp_path / "f2.docx")  # eski analiz: NL zaten etiketli
    t = "\n".join(p.text for p in Document(str(out2)).paragraphs)
    assert t.count("(EK-4)") == 1


def test_refuses_to_overwrite_input(tmp_path):
    a = pa.analyze_petition(PETITION)
    with pytest.raises(ValueError):
        du.apply_numbering_fix(PETITION, a, a.proposed_fix, PETITION)


def _split_run_docx(path: Path) -> None:
    d = Document()
    p = d.add_paragraph()
    p.add_run("İhtarname ")
    r = p.add_run("(EK")
    r.bold = True
    p.add_run("-1")
    r3 = p.add_run(") ile temerrüt oluştu.")
    r3.italic = True
    d.add_paragraph("Sözleşme (EK-3) imzalandı.")
    d.save(path)


def test_reference_spanning_runs_preserves_formatting(tmp_path):
    src = tmp_path / "in.docx"
    _split_run_docx(src)
    # İhtarname (EK-1), Sözleşme (EK-3) -> okuma sırasına göre 1, 2
    a = pa.analyze_petition(src)
    assert T.SKIPPED_NUMBER in {i.type for i in a.issues}
    out = du.apply_numbering_fix(src, a, a.proposed_fix, tmp_path / "out.docx")
    doc = Document(str(out))
    assert doc.paragraphs[0].text == "İhtarname (EK-1) ile temerrüt oluştu."
    assert doc.paragraphs[1].text == "Sözleşme (EK-2) imzalandı."
    runs = doc.paragraphs[0].runs
    assert runs[1].bold and runs[1].text == "(EK"      # biçim korundu
    assert runs[3].italic and runs[3].text.startswith(")")


def test_split_number_across_runs_is_renumbered(tmp_path):
    src = tmp_path / "in2.docx"
    d = Document()
    p = d.add_paragraph()
    p.add_run("Sözleşme (EK-")
    p.add_run("3").bold = True
    p.add_run(") imzalandı.")
    d.save(src)
    # P1 (12.11): tek EK-3 artık "önceki dilekçenin devamı mı?" sorusu doğurur; "hayır" = eski davranış (3→1 önerisi).
    a = pa.analyze_petition(src, devam_cevabi="hayir")
    out = du.apply_numbering_fix(src, a, a.proposed_fix, tmp_path / "o.docx")
    doc = Document(str(out))
    assert doc.paragraphs[0].text == "Sözleşme (EK-1) imzalandı."
    assert doc.paragraphs[0].runs[1].bold


def test_noop_fix_changes_nothing(tmp_path):
    src = tmp_path / "ok.docx"
    d = Document()
    d.add_paragraph("Sözleşme (EK-1) sunuldu.")
    d.save(src)
    a = pa.analyze_petition(src)
    out = du.apply_numbering_fix(src, a, NumberingFix(mapping={1: 1}), tmp_path / "o.docx")
    assert Document(str(out)).paragraphs[0].text == "Sözleşme (EK-1) sunuldu."


def test_inject_table_into_sample(tmp_path):
    a = pa.analyze_petition(PETITION)
    fixed = du.apply_numbering_fix(PETITION, a, a.proposed_fix, tmp_path / "fixed.docx")
    re_a = pa.analyze_petition(fixed)
    ordered = sorted(re_a.annexes, key=lambda x: x.annex_number)
    out = du.inject_evidence_table(fixed, ordered, tmp_path / "table.docx")
    assert du.has_evidence_table(out) is True
    assert du.has_evidence_table(fixed) is False

    doc = Document(str(out))
    assert len(doc.tables) == 1
    t = doc.tables[0]
    assert [c.text for c in t.rows[0].cells] == list(du.TABLE_HEADERS)
    assert [r.cells[0].text for r in t.rows[1:]] == ["1.", "2.", "3.", "4."]
    assert [r.cells[1].text for r in t.rows[1:]] == ["Kira Sözleşmesi", "İhtarname", "Faturalar", "Banka dekontu"]
    assert t.rows[0].cells[0].paragraphs[0].runs[0].bold
    # büro biçimi: tekrarlanan başlık satırı, kenarlıklar, Times New Roman 13 pt, 679/3927/4394 sütunlar
    assert "w:tblHeader" in t.rows[0]._tr.xml and "w:tblBorders" in t._tbl.xml
    run = t.rows[1].cells[1].paragraphs[0].runs[0]
    assert run.font.name == "Times New Roman" and run.font.size.pt == 13
    assert [int(g.get(qn("w:w"))) for g in t._tbl.tblGrid.findall(qn("w:gridCol"))] == [679, 3927, 4394]

    texts = [p.text for p in doc.paragraphs]
    assert du.TABLE_HEADING in texts
    # sıra: delil listesi -> tablo başlığı -> SONUÇ
    i_list = next(i for i, x in enumerate(texts) if x.startswith("4. Banka"))
    i_head = texts.index(du.TABLE_HEADING)
    i_sonuc = next(i for i, x in enumerate(texts) if x.startswith("SONUÇ"))
    assert i_list < i_head < i_sonuc
    # büro biçimi: "Delil Listesi:" başlığı, bir boş satır, ardından tablo
    body = list(doc.element.body)
    h_el = doc.paragraphs[i_head]._p
    assert body[body.index(h_el) + 2] is t._tbl
    assert not "".join(body[body.index(h_el) + 1].itertext()).strip()

    # yeniden okuma: tablo algılanır, engelleyici sorun yok, belgeler aynı
    again = pa.analyze_petition(out)
    assert again.has_evidence_table and not again.needs_numbering_confirmation


def test_inject_table_without_list_appends_at_end(tmp_path):
    src = tmp_path / "nolist.docx"
    d = Document()
    d.add_paragraph("Sözleşme (EK-1) sunuldu.")
    d.save(src)
    a = pa.analyze_petition(src)
    out = du.inject_evidence_table(src, a.annexes, tmp_path / "o.docx")
    doc = Document(str(out))
    assert doc.paragraphs[-2].text == du.TABLE_HEADING or any(p.text == du.TABLE_HEADING for p in doc.paragraphs)
    assert len(doc.tables) == 1 and doc.tables[0].rows[1].cells[0].text == "1."


@pytest.mark.parametrize("ext", [".pdf", ".udf"])
def test_non_docx_writing_not_implemented(tmp_path, ext):
    f = tmp_path / f"x{ext}"
    f.write_bytes(b"x")
    a = pa.analyze_petition(PETITION)
    with pytest.raises(NotImplementedError):
        du.apply_numbering_fix(f, a, a.proposed_fix, tmp_path / "o.docx")
    with pytest.raises(NotImplementedError):
        du.inject_evidence_table(f, a.annexes, tmp_path / "o.docx")


# ---------------------------------------------------------------- regresyon: köşeli parantez notu

def _bracket_docx(path: Path) -> None:
    from tests.test_petition_analyzer import BRACKET_PARAS

    d = Document()
    for t in BRACKET_PARAS:
        d.add_paragraph(t)
    d.save(path)


def test_bracket_note_untouched_and_table_before_sonuc(tmp_path):
    src = tmp_path / "b.docx"
    _bracket_docx(src)
    a = pa.analyze_petition(src)
    out = du.apply_numbering_fix(src, a, a.proposed_fix, tmp_path / "fixed.docx")
    text = "\n".join(p.text for p in Document(str(out)).paragraphs)
    assert "(EK-3: Liman Demuraj" in text and "(EK-4: Beyoğlu" in text
    assert "[NOT: Burada EK-3 kasıtlı atlanmıştır!]" in text
    assert "EK-5" not in text
    again = pa.analyze_petition(out)
    assert not again.needs_numbering_confirmation
    out2 = du.inject_evidence_table(out, sorted(again.annexes, key=lambda x: x.annex_number), tmp_path / "t.docx")
    doc = Document(str(out2))
    assert doc.tables[-1].rows[0].cells[0].text == "Ek No."
    texts = [p.text for p in doc.paragraphs]
    assert texts.index(du.TABLE_HEADING) < texts.index("SONUÇ VE İSTEM")
