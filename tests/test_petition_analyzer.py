from __future__ import annotations

import zipfile
from datetime import date
from pathlib import Path

import pytest

from src.ai_local import ollama_client as oc
from src.models.schemas import ConsistencyIssueType as T
from src.models.schemas import FileType, ReferenceKind
from src.parsers import petition_analyzer as pa

ROOT = Path(__file__).resolve().parents[1]
PETITION = ROOT / "test_data" / "dilekce_ornek.docx"


@pytest.fixture
def no_ollama(monkeypatch):
    monkeypatch.setattr(oc, "is_available", lambda *a, **k: False)


def _types(analysis):
    return {i.type for i in analysis.issues}


def _tags(paras):
    a = pa.analyze_paragraphs(paras, Path("x.docx"), FileType.DOCX, use_llm=False)
    return sorted((r.annex_number, r.raw_text) for an in a.annexes for r in an.references
                  if r.kind == ReferenceKind.INLINE_TAG)


# ---------------------------------------------------------------- gerçek dosya

def test_sample_petition_regex_only(no_ollama):
    a = pa.analyze_petition(PETITION)
    assert a.file_type == FileType.DOCX
    assert a.has_evidence_table is False
    assert a.evidence_list_paragraph_range is not None
    titles = {x.title for x in a.annexes}
    assert titles == {"Kira Sözleşmesi", "İhtarname", "Faturalar", "Banka dekontu"}  # 5. madde (tanık...) belge değil
    nums = sorted(x.annex_number for x in a.annexes)
    assert nums == [1, 1, 3, 4]
    assert all(x.in_evidence_list for x in a.annexes)
    assert {T.DUPLICATE_NUMBER, T.SKIPPED_NUMBER} <= _types(a)
    assert T.OUT_OF_ORDER not in _types(a)
    dup = next(i for i in a.issues if i.type == T.DUPLICATE_NUMBER)
    assert dup.annex_numbers == [1]
    skip = next(i for i in a.issues if i.type == T.SKIPPED_NUMBER)
    assert skip.annex_numbers == [2]
    assert a.needs_numbering_confirmation


def test_sample_natural_language_and_metadata(no_ollama):
    a = pa.analyze_petition(PETITION, numbered_only=False)
    dekont = next(x for x in a.annexes if x.title == "Banka dekontu")
    nl = [r for r in dekont.references if r.kind == ReferenceKind.NATURAL_LANGUAGE]
    assert len(nl) == 1 and nl[0].annex_number is None
    assert "ekinde sunulan" in nl[0].raw_text and nl[0].raw_text.endswith("dekontundan")
    assert str(dekont.expected_dates[0]) == "2024-04-18"
    assert dekont.expected_amounts == ["85.000 TL"]
    fat = next(x for x in a.annexes if x.title == "Faturalar")
    assert fat.expected_amounts == ["15.000 USD"] and str(fat.expected_dates[0]) == "2024-04-12"
    kira = next(x for x in a.annexes if x.title == "Kira Sözleşmesi")
    assert "85.000 TL" in kira.expected_amounts and str(kira.expected_dates[0]) == "2024-03-01"
    for x in a.annexes:  # offsetler paragraf metniyle tutarlı
        for r in x.references:
            if r.kind != ReferenceKind.EVIDENCE_LIST:
                assert a.paragraphs[r.paragraph_index][r.char_start:r.char_end] == r.raw_text


def test_sample_proposed_fix(no_ollama):
    a = pa.analyze_petition(PETITION, numbered_only=False)
    plan = pa.plan_renumbering(a)
    new = {x.title: plan[x.id] for x in a.annexes}
    assert new == {"Kira Sözleşmesi": 1, "İhtarname": 2, "Faturalar": 3, "Banka dekontu": 4}
    fix = a.proposed_fix
    assert fix is not None and not fix.is_noop
    by_kind = {(r.kind, r.annex_number) for r in fix.affected_references}
    assert (ReferenceKind.INLINE_TAG, 2) in by_kind          # ihtarname (EK-1 -> EK-2)
    assert (ReferenceKind.NATURAL_LANGUAGE, 4) in by_kind    # dekont numarasız -> EK-4
    assert len(fix.affected_references) == 2
    assert fix.mapping[1] == 2 and fix.mapping[3] == 3


def test_deterministic_fallback_when_llm_raises(monkeypatch):
    monkeypatch.setattr(oc, "is_available", lambda *a, **k: True)

    def boom(*a, **k):
        raise oc.OllamaUnavailableError("kapalı")

    monkeypatch.setattr(oc, "generate_json", boom)
    a = pa.analyze_petition(PETITION)
    assert len(a.annexes) == 4 and T.DUPLICATE_NUMBER in _types(a)


def test_llm_enhancement_mocked(monkeypatch):
    monkeypatch.setattr(oc, "is_available", lambda *a, **k: True)
    calls = []

    def fake(prompt, **k):
        calls.append(prompt)
        if "natural_references" in prompt.split("Yanıt biçimi")[-1]:
            return {"natural_references": []}
        return {"annexes": [{"group": "g0", "title": "Kira Akdi", "evidence_subject": "Kira ilişkisini ispat",
                             "list_item": None}]}

    monkeypatch.setattr(oc, "generate_json", fake)
    a = pa.analyze_petition(PETITION, numbered_only=False)
    assert len(calls) == 2
    first = a.annexes[0]
    assert first.title == "Kira Sözleşmesi" and first.evidence_subject == "Kira ilişkisini ispat"
    assert first.method.value == "hybrid"


def test_llm_finds_extra_natural_reference(monkeypatch):
    paras = ["1. Davalının ödemeyi yaptığını gösteren makbuzun bir örneği ekte sunulmuştur.",
             "2. Ayrıca yazışma örneği (EK-1) sunulmuştur."]
    monkeypatch.setattr(oc, "is_available", lambda *a, **k: True)

    def fake(prompt, **k):
        if "Yanıt biçimi: {\"natural_references\"" in prompt:
            return {"natural_references": [{"paragraph": 0, "phrase": "ödemeyi yaptığını gösteren makbuzun",
                                            "title": "Makbuz"}]}
        return {"annexes": []}

    monkeypatch.setattr(oc, "generate_json", fake)
    a = pa.analyze_paragraphs(paras, Path("x.docx"), FileType.DOCX, numbered_only=False)
    nl = [r for x in a.annexes for r in x.references if r.kind == ReferenceKind.NATURAL_LANGUAGE]
    assert len(nl) == 1 and nl[0].method.value == "llm"


def test_llm_reference_without_annex_cue_is_rejected(monkeypatch):
    """Cümlede 'ekinde/ekte/ekli' gibi bir ipucu yoksa modelin bulduğu ifade uydurma sayılır."""
    paras = ["1. Davalı ödemeyi yaptığını gösteren makbuzu göndermiştir.",
             "2. Ayrıca yazışma örneği (EK-1) sunulmuştur."]
    monkeypatch.setattr(oc, "is_available", lambda *a, **k: True)
    monkeypatch.setattr(oc, "generate_json", lambda prompt, **k: (
        {"natural_references": [{"paragraph": 0, "phrase": "ödemeyi yaptığını gösteren makbuzu",
                                 "title": "Metin"}]}
        if "natural_references" in prompt else {"annexes": []}))
    a = pa.analyze_paragraphs(paras, Path("x.docx"), FileType.DOCX)
    assert not [r for x in a.annexes for r in x.references if r.kind == ReferenceKind.NATURAL_LANGUAGE]


def _tracked_docx(path: Path) -> Path:
    """'Değişiklikleri İzle' açıkken numarası değiştirilmiş atıf + ek tablosu ."""
    from copy import deepcopy

    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    def tracked(par, old: str, new: str) -> None:
        for tag, text_tag, val in (("w:del", "w:delText", old), ("w:ins", "w:t", new)):
            box = OxmlElement(tag)
            box.set(qn("w:id"), "1")
            box.set(qn("w:author"), "Av")
            r = OxmlElement("w:r")
            t = OxmlElement(text_tag)
            t.text = val
            r.append(t)
            box.append(r)
            par._p.append(box)
        par.add_run(").")

    doc = Document()
    p = doc.add_paragraph("Davalı donatan tarafından Yetkilendirme Belgesi ile acente atanmıştır (Bkz. Ek-")
    tracked(p, "2", "1")
    p = doc.add_paragraph("Hizmetler 26.04.2026 tarihli Nihai Fatura ile bildirilmiştir (Bkz. Ek-")
    tracked(p, "3", "2")
    doc.add_paragraph("HUKUKİ DELİLLER")
    tbl = doc.add_table(rows=1, cols=3)
    for c, t in zip(tbl.rows[0].cells, ("Ek No.", "Ne Olduğu", "Neyi İspatladığı")):
        c.text = t
    for no, title, subj in (("1", "17.04.2026 tarihli Acente Yetkilendirme Belgesi", "Acentelik"),
                            ("2", "26.04.2026 tarihli Nihai Fatura ve ekleri (Delta Marine, Kuzey Vinç belgeleri)", "Bedel"),
                            ("3", "Onaylı vekâletname örneği", ""),
                            ("4", "Tanık (En az 2 kişi)", "")):
        row = tbl.add_row().cells
        row[0].text, row[1].text, row[2].text = no, title, subj
    doc.save(str(path))
    return path


def test_tracked_changes_and_evidence_table(tmp_path):
    a = pa.analyze_petition(_tracked_docx(tmp_path / "izli.docx"), use_llm=False)
    assert [(x.annex_number, x.title) for x in a.annexes] == [
        (1, "17.04.2026 tarihli Acente Yetkilendirme Belgesi"),
        (2, "26.04.2026 tarihli Nihai Fatura ve ekleri (Delta Marine, Kuzey Vinç belgeleri)"),
        (3, "Onaylı vekâletname örneği"),
    ]  # silinen (w:del) numaralar okunmaz, eklenenler (w:ins) okunur; "Tanık" belge değildir
    assert a.has_evidence_table and a.annexes[1].expected_dates == [date(2026, 4, 26)]
    assert not a.needs_numbering_confirmation


def test_bkz_title_after_tag_and_other_petition_attachment_ignored():
    """Kalıplar: başlık etiketten sonra gelir; 'X tarihli dilekçemizin ekinde' önceki bir
    dilekçenin ekidir (bu dilekçenin eki sayılırsa numaralar yanlışlıkla yeniden sıralanıyordu)."""
    paras = ["Raporun 13. sayfasında bu husus açıkça belirtilmiştir.",
             "(Bkz. EK-1; 24 Şubat 2021 Tarihli Dilekçemizin Ekinde Sunulan Teknik Rapor, s. 13)",
             "(Bkz. EK-2; 15.06.2022 Tarihli Bilirkişi Raporu, s. 8)",
             "Müvekkilin aldırdığı 24.02.2021 tarihli dilekçemizin ekinde sunulan Uzman Görüşü ile sabittir."]
    a = pa.analyze_paragraphs(paras, Path("x.docx"), FileType.DOCX, use_llm=False)
    assert [(x.annex_number, x.title) for x in a.annexes] == [
        (1, "24 Şubat 2021 Tarihli Dilekçemizin Ekinde Sunulan Teknik Rapor"),
        (2, "15.06.2022 Tarihli Bilirkişi Raporu")]
    assert a.annexes[0].expected_dates == [date(2021, 2, 24)]
    assert not a.issues


def test_phase1_numbered_only_and_suggestions():
    """Aşama 1: yalnızca numaralı atıflar ek sayılır. Numaralı atıf yoksa 'ekinde sunulan' ifadeleri öneri olur;
    'Dava Dilekçemize Ek-16' gibi başka belgenin ekleri hiç sayılmaz."""
    paras = ["Sözleşme imzalanmıştır (Bkz. Ek-1).",
             "Davalıya ihtar edilmiştir (Bkz. Dava Dilekçemize Ek-16).",
             "Dava Dilekçemize Ek-3 olarak sunulan Avukatlık Sözleşmesi gereğince.",
             "Ayrıca dilekçemiz ekinde sunulan banka dekontu ile ödeme sabittir."]
    a = pa.analyze_paragraphs(paras, Path("x.docx"), FileType.DOCX, use_llm=False)
    assert [x.annex_number for x in a.annexes] == [1] and not a.issues and not a.suggested_annexes

    only_nl = ["Nitekim işbu dilekçemiz ekinde sunduğumuz ve Prof. Dr. Ayşe Yılmaz tarafından düzenlenen "
               "Hukuki Mütalaa’da da bu husus belirtilmiştir."]
    b = pa.analyze_paragraphs(only_nl, Path("x.docx"), FileType.DOCX, use_llm=False)
    assert b.annexes == [] and [s.title for s in b.suggested_annexes] == ["Hukuki Mütalaa (Prof. Dr. Ayşe Yılmaz)"]
    c = pa.promote_suggestions(b)
    assert [x.annex_number for x in c.annexes] == [1] and not c.suggested_annexes


def test_foreign_references_are_asked_and_user_choice_changes_numbering():
    """Şüpheli atıflar ('Dava Dilekçemize Ek-2') varsayılan olarak ek sayılmaz ve foreign_references'ta listelenir;
    kullanıcı 'bu dilekçenin eki' derse dahil edilir ve numara denetimi buna göre yapılır."""
    paras = ["Sözleşme (Bkz. Ek-1).",
             "Fatura ve ihtarname (Bkz. Dava Dilekçemize Ek-2) sunulmuştur.",
             "Banka dekontu (Bkz. Ek-3)."]
    a = pa.analyze_paragraphs(paras, Path("x.docx"), FileType.DOCX, use_llm=False)
    assert [x.annex_number for x in a.annexes] == [1, 3]
    assert [r.annex_number for r in a.foreign_references] == [2]
    assert {i.type.value for i in a.issues} == {"skipped_number"}          # EK-2 eksik görünür
    key = pa.foreign_key(a, a.foreign_references[0])
    assert key == (1, 0)
    b = pa.analyze_paragraphs(paras, Path("x.docx"), FileType.DOCX, use_llm=False, include_foreign={key})
    assert [x.annex_number for x in b.annexes] == [1, 2, 3] and not b.issues and not b.foreign_references


def test_strong_context_tags():
    """Parantez içi, 'Bkz.' sonrası, ':' ';' sonrası 'ek' güçlü atıftır (küçük harf / 'Ek No:' dahil);
    bağlamsız 'ek 3 gün' atıf değildir; 'dava dilekçemize ek 8' şüpheli olarak sorulur."""
    paras = ["Sözleşme imzalanmıştır (bkz. ek 1).", "Fatura: Ek No: 2 olarak sunulmuştur.", "Dekont; ek-3.",
             "Davalıya ek 3 gün süre verilmiştir.", "İhtarname (ek 4) ile bildirilmiştir.",
             "Ayrıca dava dilekçemize ek 8 olarak sunulan rapor.", "(Bkz.Ek-5, Yargıtay kararı)"]
    a = pa.analyze_paragraphs(paras, Path("x.docx"), FileType.DOCX, use_llm=False)
    assert [x.annex_number for x in a.annexes] == [1, 2, 3, 4, 5]
    assert [r.annex_number for r in a.foreign_references] == [8] and not a.issues


def test_natural_reference_with_author_and_abbreviations():
    """Gerçek istinaf dilekçesi kalıbı: 'Prof. Dr.' noktaları cümle sonu sayılmaz; başlık + yazar çıkarılır."""
    paras = ["Nitekim işbu dilekçemiz ekinde sunduğumuz ve Sayın Hocamız Prof. Dr. Ayşe Yılmaz tarafından "
             "düzenlenen Hukuki Mütalaa’da da bu konuda şu açıklamalara yer verilmiştir:"]
    a = pa.analyze_paragraphs(paras, Path("x.docx"), FileType.DOCX, use_llm=False, numbered_only=False)
    assert [x.title for x in a.annexes] == ["Hukuki Mütalaa (Prof. Dr. Ayşe Yılmaz)"]
    assert a.annexes[0].references[0].kind == ReferenceKind.NATURAL_LANGUAGE


# ---------------------------------------------------------------- etiket varyantları

@pytest.mark.parametrize("text, expected", [
    ("Sözleşme (EK-1) sunuldu.", [(1, "(EK-1)")]),
    ("Sözleşme (Ek 2) sunuldu.", [(2, "(Ek 2)")]),
    ("Fatura (Ek-2: Fatura) sunuldu.", [(2, "Ek-2")]),
    ("Dekont EK 3 ile ispatlıdır.", [(3, "EK 3")]),
    ("Makbuz Ek.4 ekinde.", [(4, "Ek.4")]),
    ("Belgeler (EK-1, EK-2) ile sabittir.", [(1, "EK-1"), (2, "EK-2")]),
    ("Belgeler (EK-1 ve EK-2) ile sabittir.", [(1, "EK-1"), (2, "EK-2")]),
    ("Belgeler (EK-1, 2) ile sabittir.", [(1, "EK-1"), (2, "2")]),
    ("Belgeler (EK-1 ila EK-3) ile sabittir.", [(1, "EK-1"), (2, ""), (3, "EK-3")]),
    ("Belgeler EK–5 ile sabittir.", [(5, "EK–5")]),
])
def test_tag_variants(text, expected):
    assert _tags([text]) == sorted(expected)


def test_ek_word_not_a_tag():
    assert _tags(["Ek süre talep edilmiştir. ek 5 gün."]) == []


def test_same_document_twice_is_not_duplicate():
    paras = ["Kira Sözleşmesi (EK-1) imzalandı.", "Bu kira sözleşmesinin (EK-1) 3. maddesi gereği ödeme yapılır."]
    a = pa.analyze_paragraphs(paras, Path("x.docx"), FileType.DOCX, use_llm=False)
    assert len(a.annexes) == 1 and len(a.annexes[0].references) == 2
    assert T.DUPLICATE_NUMBER not in _types(a)


def test_range_has_no_skipped_false_positive():
    a = pa.analyze_paragraphs(["Belgeler (EK-1 ila EK-3) sunulmuştur."], Path("x.docx"), FileType.DOCX, use_llm=False)
    assert T.SKIPPED_NUMBER not in _types(a)


@pytest.mark.parametrize("text", [
    "Davalı ekte sunulan makbuz ile ödemeyi kanıtlamıştır.",
    "Ekli sözleşme uyarınca borç doğmuştur.",
    "Dilekçemiz ekinde sunulan 01.01.2024 tarihli kira sözleşmesi gereği.",
])
def test_natural_language_keywords(text):
    a = pa.analyze_paragraphs([text], Path("x.docx"), FileType.DOCX, use_llm=False, numbered_only=False)
    nl = [r for x in a.annexes for r in x.references if r.kind == ReferenceKind.NATURAL_LANGUAGE]
    assert len(nl) == 1


def test_natural_language_with_tag_not_double_counted():
    a = pa.analyze_paragraphs(["Ekinde sunulan sözleşme (EK-1) gereği."], Path("x.docx"), FileType.DOCX, use_llm=False)
    assert [r.kind for x in a.annexes for r in x.references] == [ReferenceKind.INLINE_TAG]


# ---------------------------------------------------------------- tutarlılık

def test_consistency_out_of_order_and_missing():
    paras = [
        "Önce Kira Sözleşmesi (EK-2) sonra İhtarname (EK-1) sunuldu.",
        "Ayrıca dekont (EK-3) vardır.",
        "DELİLLER :",
        "1. Kira Sözleşmesi",
        "2. İhtarname",
        "SONUÇ : kabul",
    ]
    a = pa.analyze_paragraphs(paras, Path("x.docx"), FileType.DOCX, use_llm=False)
    types = _types(a)
    assert T.OUT_OF_ORDER in types
    assert T.MISSING_IN_LIST in types      # dekont listede yok
    fix = pa.propose_numbering_fix(a)
    plan = pa.plan_renumbering(a)
    assert sorted(plan.values()) == [1, 2, 3]
    assert {r.annex_number for r in fix.affected_references} >= {1, 2}


def test_consistency_missing_in_text():
    paras = ["Sözleşme (EK-1) sunuldu.", "DELİLLER :", "1. Sözleşme", "2. Banka dekontu", "SONUÇ : kabul"]
    a = pa.analyze_paragraphs(paras, Path("x.docx"), FileType.DOCX, use_llm=False)
    miss = [i for i in a.issues if i.type == T.MISSING_IN_TEXT]
    assert len(miss) == 1 and "dekont" in miss[0].message.lower()
    assert not a.needs_numbering_confirmation


def test_clean_petition_has_no_blocking_issues():
    paras = ["Sözleşme (EK-1) ve ihtarname (EK-2) sunuldu.", "DELİLLER :", "1. Sözleşme", "2. İhtarname"]
    a = pa.analyze_paragraphs(paras, Path("x.docx"), FileType.DOCX, use_llm=False)
    assert not a.needs_numbering_confirmation
    assert a.proposed_fix is None


# ---------------------------------------------------------------- UDF / PDF

def _make_udf(path: Path, text: str, with_offsets: bool = True) -> None:
    pars = ""
    if with_offsets:
        pos = 0
        for line in text.split("\n"):
            pars += f'<paragraph Alignment="0"><content startOffset="{pos}" length="{len(line)}" /></paragraph>'
            pos += len(line) + 1
    xml = (f'<?xml version="1.0" encoding="UTF-8"?><template format_id="1.8"><content><![CDATA[{text}]]></content>'
           f"<elements>{pars}</elements></template>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("content.xml", xml.encode("utf-8"))
        z.writestr("documentproperties.xml", "<x/>")


UDF_TEXT = ("Kira sözleşmesi (EK-1) akdedilmiştir.\nİhtarname (EK-2) gönderilmiştir.\n"
            "DELİLLER :\n1. Kira sözleşmesi\n2. İhtarname\nSONUÇ : kabul")


@pytest.mark.parametrize("with_offsets", [True, False])
def test_udf_reader(tmp_path, no_ollama, with_offsets):
    p = tmp_path / "d.udf"
    _make_udf(p, UDF_TEXT, with_offsets)
    paras, ft, _ = pa.read_petition(p)
    assert ft == FileType.UDF
    assert paras[0] == "Kira sözleşmesi (EK-1) akdedilmiştir." and len(paras) == 6
    a = pa.analyze_petition(p)
    assert sorted(x.annex_number for x in a.annexes) == [1, 2]
    assert all(x.in_evidence_list for x in a.annexes)
    assert not a.needs_numbering_confirmation


def test_pdf_reader(tmp_path, no_ollama):
    import pymupdf

    p = tmp_path / "d.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    y = 72
    for line in ["Sözleşme (EK-1) sunulmuştur.", "DELİLLER :", "1. Sözleşme", "2. Tanık beyanı"]:
        page.insert_text((72, y), line, fontname="helv")
        y += 20
    doc.save(str(p))
    doc.close()
    paras, ft, _ = pa.read_petition(p)
    assert ft == FileType.PDF and any("EK-1" in x for x in paras)
    a = pa.analyze_petition(p)
    assert [x.annex_number for x in a.annexes] == [1]


def test_unsupported_extension(tmp_path):
    with pytest.raises(ValueError):
        pa.read_petition(tmp_path / "a.txt")


def test_normalization():
    assert pa.normalize_text("a b") == "a b"
    assert pa.tr_upper("ihtarname") == "İHTARNAME" and pa.tr_lower("IŞIK") == "ışık"


# ---------------------------------------------------------------- regresyon: köşeli parantez notu

BRACKET_PARAS = [
    "İSTANBUL NÖBETÇİ ASLİYE TİCARET MAHKEMESİ SAYIN BAŞKANLIĞINA",
    "AÇIKLAMALAR",
    "1. Navlun sözleşmesi imzalanmıştır (EK-1: 12.04.2025 Tarihli Navlun Sözleşmesi). Avans ödenmiştir "
    "(EK-2: 14.04.2025 Tarihli 45.000 USD Swift Dekontu).",
    "2. İki adet fatura ödenmiştir (EK-4: Liman Demuraj ve Konteyner Hizmet Faturaları). "
    "[NOT: Burada EK-3 kasıtlı atlanmıştır!]",
    "3. İhtarname keşide edilmiştir (EK-5: Beyoğlu 12. Noterliği İhtarnamesi).",
    "SONUÇ VE İSTEM",
    "Kabulüne karar verilmesini arz ederiz.",
]


def test_bracket_notes_are_not_references(no_ollama):
    a = pa.analyze_paragraphs(BRACKET_PARAS, Path("x.docx"), FileType.DOCX, use_llm=False)
    assert sorted(x.annex_number for x in a.annexes) == [1, 2, 4, 5]
    assert all("NOT" not in x.title and ")" not in x.title for x in a.annexes)
    types = _types(a)
    assert T.SKIPPED_NUMBER in types and T.OUT_OF_ORDER not in types
    assert next(i for i in a.issues if i.type == T.SKIPPED_NUMBER).annex_numbers == [3]
    assert a.consistency_report.missing_annexes == ["EK-3"] and a.consistency_report.has_missing_numbers
    assert a.proposed_fix.mapping == {1: 1, 2: 2, 4: 3, 5: 4}
    swift = next(x for x in a.annexes if x.annex_number == 2)
    assert "45.000 USD" in swift.expected_amounts


WORKSPACE_PETITION = ROOT / "test_workspace" / "Dava_Dilekcesi_Taslak.docx"


@pytest.mark.skipif(not WORKSPACE_PETITION.exists(), reason="test_workspace yok")
def test_workspace_petition(no_ollama):
    a = pa.analyze_petition(WORKSPACE_PETITION, use_llm=False)
    assert sorted(x.annex_number for x in a.annexes) == [1, 2, 4, 5]
    assert a.proposed_fix.mapping == {1: 1, 2: 2, 4: 3, 5: 4}
    assert T.OUT_OF_ORDER not in _types(a)


@pytest.mark.ollama
@pytest.mark.skipif(not WORKSPACE_PETITION.exists(), reason="test_workspace yok")
def test_live_llm_workspace_petition():
    if not oc.is_available() or not oc.model_available(oc.DEFAULT_MODEL):
        pytest.skip("Ollama veya model yok")
    a = pa.analyze_petition(WORKSPACE_PETITION, use_llm=True)
    assert sorted(x.annex_number for x in a.annexes) == [1, 2, 4, 5]
    assert T.OUT_OF_ORDER not in _types(a) and T.SKIPPED_NUMBER in _types(a)
    assert a.proposed_fix.mapping == {1: 1, 2: 2, 4: 3, 5: 4}


def test_bkz_dash_without_ek_word_and_numbered_list_by_ordinal():
    """İlk atıf "(Bkz. – 1; …)" ("Ek" yazılmamış); Ekler listesi otomatik numaralı, uzun madde içeriyor."""
    paras = [
        "İhale müvekkile satılmıştır. (Bkz. – 1; Kesin İhale Karar Örneği) Vergi tahakkuk ettirilmiştir. "
        "(Bkz. Ek – 2; Tahsil Müzekkeresi) Ödeme yapılmıştır (Bkz. Ek – 3; EFT dekontu).",
        "Ekler",
        "Kesin İhale Karar Örneği",
        "Tahsil Müzekkeresi",
        "Müvekkilimizin 00100200300400500 numaralı müşteri hesabından Örnek Büyükşehir Belediyesi Başkanlığı’nın "
        "Örnekbank hesabına 14.05.2012 tarihinde 350.000.000 TL tutarında yapılan ödemeye ilişkin EFT dekontu "
        "ve banka hesap ekstresi",
    ]
    a = pa.analyze_paragraphs(paras, Path("x.docx"), FileType.DOCX, use_llm=False)
    assert [x.annex_number for x in a.annexes] == [1, 2, 3]
    assert all(x.in_evidence_list for x in a.annexes)
    assert T.SKIPPED_NUMBER not in _types(a)


def test_prose_after_deliller_heading_is_not_a_list():
    """'Deliller' başlığının altındaki uzun düz metin liste maddesi (ek başlığı) sayılmaz."""
    paras = [
        "Yetki belgesi sunulmuştur (Bkz. Ek-1).",
        "DELİLLER",
        "Samsun 9. Asliye Hukuk Mahkemesi 2025/77 D.İş - 2025/77 K. sayılı ihtiyati haciz dosyası ve bu dosyada "
        "sunulan tüm belgeler ile dilekçemiz ekinde sunulan ve aşağıdaki tabloda gösterilen deliller, ayrıca "
        "müvekkil şirketin ticari defter ve kayıtları.",
        "Ayrıca gerektiğinde bilirkişi incelemesine, yemine ve sair her türlü yasal delile başvurma hakkımız saklıdır.",
    ]
    a = pa.analyze_paragraphs(paras, Path("x.docx"), FileType.DOCX, use_llm=False)
    assert [x.annex_number for x in a.annexes] == [1]
    assert "Samsun" not in a.annexes[0].title
