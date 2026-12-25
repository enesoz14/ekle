"""matcher testleri: gerçek örnek veri (sezgisel mod), mock'lu Ollama, canlı (isteğe bağlı) testler."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from src.ai_local import matcher as mt
from src.ai_local import ollama_client
from src.ai_local.document_splitter import parse_amount_value, segment_all
from src.models.schemas import ClientDocument, DocumentSegment, FileType, PageText, PetitionAnalysis, PetitionAnnex
from src.parsers.client_folder_indexer import index_client_folder
from src.parsers.petition_analyzer import analyze_petition, plan_renumbering

ROOT = Path(__file__).resolve().parents[1]
CLIENT = ROOT / "test_data" / "client_folder"
PETITION = ROOT / "test_data" / "dilekce_ornek.docx"
WS = ROOT / "test_workspace"


@pytest.fixture(autouse=True)
def no_ollama(monkeypatch):
    monkeypatch.setattr(ollama_client, "is_available", lambda timeout=2.0: False)
    # Hakem modeli donanıma göre seçilir; testte sabitlenir (gerçek donanım/Ollama sorgusu yapılmaz).
    monkeypatch.setattr(ollama_client, "active_verify_model", lambda: ollama_client.VERIFY_MODEL)


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ollama_client, "is_available", lambda timeout=2.0: False)
        mp.setattr(ollama_client, "active_verify_model", lambda: ollama_client.VERIFY_MODEL)
        docs = index_client_folder(CLIENT, tmp_path_factory.mktemp("w"))
        segment_all(docs, use_llm=False)
        return analyze_petition(PETITION, use_llm=False), docs


def names(docs):
    return {d.id: d.original_name for d in docs}


def test_ground_truth_after_renumbering(env):
    analysis, docs = env
    nm = names(docs)
    rep = mt.match_annexes(analysis, docs, use_llm=False, numbering=plan_renumbering(analysis))
    got = {(m.annex_number, m.order_in_annex): (nm[m.document_id], m) for m in rep.matches}
    assert got[(1, 1)][0] == "kira_sozlesmesi.pdf"
    assert got[(2, 1)][0] == "ihtar_ve_dekont_birlesik.pdf"
    assert got[(4, 1)][0] == "ihtar_ve_dekont_birlesik.pdf"
    assert got[(3, 1)][0] == "invoice_INV-2024-117.pdf" and got[(3, 2)][0] == "invoice_INV-2024-118.pdf"
    assert got[(3, 1)][1].translate and got[(3, 2)][1].translate and not got[(1, 1)][1].translate
    seg_of = {m.annex_number: next(s for d in docs for s in d.segments if s.id == m.segment_id) for m in rep.matches}
    assert seg_of[2].page_range == (1, 1) and seg_of[4].page_range == (2, 2)
    assert {u.filename for u in rep.unmatched_documents} == {"taranmis_makbuz_egik.pdf", "vekaletname.pdf"}
    assert all(u.page_range == (1, 1) for u in rep.unmatched_documents)
    assert rep.unmatched_annexes == []
    assert all(m.confidence >= 60 for m in rep.matches)


def test_rationale_and_evidence(env):
    analysis, docs = env
    rep = mt.match_annexes(analysis, docs, use_llm=False, numbering=plan_renumbering(analysis))
    kira = rep.for_annex(1)[0]
    assert "Tarih 01.03.2024 ve 85.000 TL tutarı eşleşti" in kira.rationale
    assert {e.field for e in kira.evidence} >= {"tarih", "tutar", "belge_türü"}
    fat = rep.for_annex(3)
    assert "15.000 USD" in fat[0].rationale and "12.04.2024" in fat[0].rationale
    assert any(e.field == "tutar_toplamı" for e in fat[0].evidence)


def test_raw_numbering_keys_on_identity(env):
    analysis, docs = env
    rep, owner = mt.match_annexes_with_ids(analysis, docs, use_llm=False)
    titles = {a.id: a.title for a in analysis.annexes}
    by_title = {titles[owner[m.id]]: names(docs)[m.document_id] for m in rep.matches}
    assert by_title["Kira Sözleşmesi"] == "kira_sozlesmesi.pdf"
    assert by_title["İhtarname"] == "ihtar_ve_dekont_birlesik.pdf"
    assert sorted(m.annex_number for m in rep.matches) == [1, 1, 3, 3, 4]
    assert sorted(m.order_in_annex for m in rep.matches if m.annex_number == 1) == [1, 2]


def test_containers_never_matched(env):
    analysis, docs = env
    zip_id = next(d.id for d in docs if d.file_type == FileType.ZIP)
    rep = mt.match_annexes(analysis, docs, use_llm=False)
    assert all(m.document_id != zip_id for m in rep.matches)
    assert all(u.document_id != zip_id for u in rep.unmatched_documents)


def mk_doc(name, title, text, dtype="Fatura", lang="tr"):
    d = ClientDocument(path=Path(name), original_name=name, file_type=FileType.PDF, sha256="0", size_bytes=1,
                       page_count=1, pages=[PageText(page_index=0, text=text)])
    d.segments = [DocumentSegment(document_id=d.id, source_file=name, page_start=0, page_end=0, doc_type=dtype,
                                  title=title, language=lang)]
    return d


def mk_analysis(*annexes):
    return PetitionAnalysis(source_path=Path("x.docx"), file_type=FileType.DOCX, full_text="", annexes=list(annexes))


def test_singular_annex_takes_only_one_document():
    a = PetitionAnnex(annex_number=1, title="Kira Sözleşmesi", expected_dates=[date(2024, 3, 1)])
    d1 = mk_doc("a.pdf", "KİRA SÖZLEŞMESİ", "KİRA SÖZLEŞMESİ 01.03.2024", "Sözleşme")
    d2 = mk_doc("b.pdf", "OFİS KİRA SÖZLEŞMESİ", "OFİS KİRA SÖZLEŞMESİ 2024", "Sözleşme")
    rep = mt.match_annexes(mk_analysis(a), [d1, d2], use_llm=False)
    assert len(rep.matches) == 1 and len(rep.unmatched_documents) == 1
    assert rep.unmatched_documents[0].best_candidate_annex == 1
    assert rep.unmatched_documents[0].filename in {"a.pdf", "b.pdf"}


def test_adjacent_unmatched_parts_join_matched_annex():
    """Bölme hatayla ayırsa bile, aynı dosyanın bitişik ve en yakın adayı aynı ek olan parçaları eke katılır;
    eşleşmeyen dosyalar çekmecede tek satırdır."""
    a = PetitionAnnex(annex_number=1, title="Hukuki Mütalaa (Prof. Dr. Ayşe Yılmaz)")
    d = ClientDocument(path=Path("ayse yilmaz mutalaa.pdf"), original_name="ayse yilmaz mutalaa.pdf",
                       file_type=FileType.PDF, sha256="0", size_bytes=1, page_count=4,
                       pages=[PageText(page_index=i, text=t) for i, t in enumerate(
                           ["HUKUKİ MÜTALAA Prof. Dr. Ayşe Yılmaz", "değerlendirme", "SÖZLEŞME ...", "sonuç"])])
    d.segments = [DocumentSegment(document_id=d.id, source_file=d.original_name, page_start=0, page_end=1,
                                  doc_type="Mütalaa", title="HUKUKİ MÜTALAA"),
                  DocumentSegment(document_id=d.id, source_file=d.original_name, page_start=2, page_end=3,
                                  doc_type="", title="")]       # türü/başlığı tanınmayan devam parçası
    other = ClientDocument(path=Path("rapor.pdf"), original_name="rapor.pdf", file_type=FileType.PDF, sha256="0",
                           size_bytes=1, page_count=3,
                           pages=[PageText(page_index=i, text="BİLİRKİŞİ RAPORU") for i in range(3)])
    other.segments = [DocumentSegment(document_id=other.id, source_file="rapor.pdf", page_start=0, page_end=0,
                                      doc_type="Rapor"),
                      DocumentSegment(document_id=other.id, source_file="rapor.pdf", page_start=1, page_end=2,
                                      doc_type="Rapor")]
    rep = mt.match_annexes(mk_analysis(a), [d, other], use_llm=False)
    assert len(rep.matches) == 1
    seg = next(s for s in d.segments if s.id == rep.matches[0].segment_id)
    assert seg.page_range == (1, 4)
    assert [(u.filename, u.segment_id, u.page_range) for u in rep.unmatched_documents] == [("rapor.pdf", None, (1, 3))]


def test_quote_fingerprint_and_optimal_assignment():
    """Aynı rapordan, aynı tarih ve türde iki kesit: yalnızca dilekçedeki alıntı (3'lü sözcük dizileri) ayırır.
    Ayrıca bire bir atama, her eki kendi en iyi belgesine verir."""
    q1 = "çatı kaplamasının montajı esnasında açıkta kalan kısımlardan içeri giren su ve oksijen nedeniyle paslanma"
    q2 = "panel vidalaması hakkında görüş üst maddede conta ile ilişkili olduğu için ayrıca belirtilmiştir"
    a1 = PetitionAnnex(annex_number=1, title="15.06.2022 Tarihli Bilirkişi Raporu",
                       expected_dates=[date(2022, 6, 15)], quoted_text=q1)
    a2 = PetitionAnnex(annex_number=2, title="15.06.2022 Tarihli Bilirkişi Raporu",
                       expected_dates=[date(2022, 6, 15)], quoted_text=q2)
    head = "BİLİRKİŞİ RAPORU 15.06.2022 "
    d1 = mk_doc("x.pdf", "BİLİRKİŞİ RAPORU", head + q2.upper() + " ek metin", "Rapor")
    d2 = mk_doc("y.pdf", "BİLİRKİŞİ RAPORU", head + q1 + " ve sonuç", "Rapor")
    rep = mt.match_annexes(mk_analysis(a1, a2), [d1, d2], use_llm=False)
    got = {m.annex_number: m.document_id for m in rep.matches}
    assert got == {1: d2.id, 2: d1.id}
    assert "alıntı" in rep.for_annex(1)[0].rationale


def test_report_cover_joins_page_cited_annex_as_part():
    """'…Teknik Rapor, s. 13' atfında ek = rapor kapağı + 13. sayfa; ikisi ayrı dosyada gelmiş.
    Kapaksız eşleşen eke açıkta kalan kapak atanır, önüne konur ve aynı Belge No.'yu paylaşır."""
    from src.models.schemas import AnnexReference, ReferenceKind

    q = "binanın cephe ve çatısını teşkil eden sandviç panellerde çok kısa sürede paslanma olduğu tespit edilmiştir"
    ref = AnnexReference(kind=ReferenceKind.INLINE_TAG, raw_text="EK-1", annex_number=1, paragraph_index=0,
                         char_start=6, char_end=10, context="(Bkz. EK-1; Teknik Rapor, s. 13)")
    a = PetitionAnnex(annex_number=1, title="Teknik Rapor", references=[ref], quoted_text=q)
    page = mk_doc("IMG_1.pdf", "", "Survey sonuçları: " + q + " ve devamında", "")
    cover = mk_doc("IMG_2.pdf", "İNCELEME ve DEĞERLENDİRME RAPORU",
                   "ORNEKFIRMA A.Ş.\nTuzla tesisleri ile ilgili\nİNCELEME ve DEĞERLENDİRME RAPORU", "Rapor")
    rep = mt.match_annexes(mk_analysis(a), [page, cover], use_llm=False)
    ms = rep.for_annex(1)
    assert [m.document_id for m in ms] == [cover.id, page.id]          # kapak önde
    assert ms[0].part_of == ms[1].id and "kapak" in ms[0].rationale
    numbers, total = rep.doc_numbers(1)
    assert total == 1 and set(numbers.values()) == {1}                  # tek belge: damga "EK-1"
    assert not rep.unmatched_documents


def test_max_assignment_beats_greedy():
    # açgözlü: (0,0)=0.9 alınır, 1. satır boş kalır; en iyi: (0,1)+(1,0)
    assert sorted(mt._max_assignment([[0.9, 0.8], [0.85, 0.0]])) == [(0, 1), (1, 0)]


def test_plural_annex_takes_many():
    a = PetitionAnnex(annex_number=1, title="Liman Faturaları")
    docs = [mk_doc(f"f{i}.pdf", "INVOICE", "INVOICE total 5 USD") for i in range(3)]
    rep = mt.match_annexes(mk_analysis(a), docs, use_llm=False)
    assert [m.order_in_annex for m in rep.for_annex(1)] == [1, 2, 3]


def test_sum_of_amounts_and_threshold():
    a = PetitionAnnex(annex_number=2, title="Faturalar", expected_amounts=["15.000 USD"])
    d1 = mk_doc("1.pdf", "INVOICE", "INVOICE TOTAL: USD 9,000.00")
    d2 = mk_doc("2.pdf", "INVOICE", "INVOICE Total 6,000.00 USD")
    d3 = mk_doc("3.pdf", "INVOICE", "INVOICE Total 1,000.00 USD")
    rep = mt.match_annexes(mk_analysis(a), [d1, d2, d3], use_llm=False)
    assert {m.document_id for m in rep.matches} == {d1.id, d2.id}
    assert [u.document_id for u in rep.unmatched_documents] == [d3.id]
    assert mt.match_annexes(mk_analysis(a), [d1, d2, d3], threshold=100.0, use_llm=False).matches == []


def test_type_conflict_never_matches():
    a = PetitionAnnex(annex_number=1, title="Banka dekontu", expected_amounts=["85.000 TL"])
    d = mk_doc("k.pdf", "KİRA SÖZLEŞMESİ", "KİRA SÖZLEŞMESİ 85.000 TL", "Sözleşme")
    rep = mt.match_annexes(mk_analysis(a), [d], use_llm=False)
    assert rep.matches == [] and rep.unmatched_annexes == [1]


def test_embedding_and_llm_mocked(monkeypatch):
    a = PetitionAnnex(annex_number=1, title="Belge", evidence_subject="x")
    d = mk_doc("q.pdf", "Bilinmeyen", "bir takım metin", "")
    monkeypatch.setattr(ollama_client, "is_available", lambda timeout=2.0: True)
    monkeypatch.setattr(ollama_client, "embed", lambda texts, **k: [[1.0, 0.0]] * len(texts))
    rep = mt.match_annexes(mk_analysis(a), [d], use_llm=False)
    assert rep.matches and rep.matches[0].confidence <= 70
    assert any(e.field == "anlamsal_benzerlik" for e in rep.matches[0].evidence)
    # LLM reddederse eşik altına iner
    monkeypatch.setattr(ollama_client, "generate_json", lambda *a, **k: {"match": False, "confidence": 90})
    assert mt.match_annexes(mk_analysis(a), [d], threshold=65.0, use_llm=False).matches
    assert mt.match_annexes(mk_analysis(a), [d], threshold=65.0, use_llm=True).matches == []


def test_ollama_errors_fall_back(monkeypatch):
    a = PetitionAnnex(annex_number=1, title="Faturalar")
    d = mk_doc("1.pdf", "INVOICE", "INVOICE")
    monkeypatch.setattr(ollama_client, "is_available", lambda timeout=2.0: True)

    def boom(*a, **k):
        raise ollama_client.OllamaUnavailableError("x")

    monkeypatch.setattr(ollama_client, "embed", boom)
    monkeypatch.setattr(ollama_client, "generate_json", boom)
    assert mt.match_annexes(mk_analysis(a), [d], use_llm=True).matches


def test_amount_parsing_formats():
    assert parse_amount_value("15.000 USD") == (Decimal(15000), "USD")
    assert parse_amount_value("USD 9,000.00") == (Decimal(9000), "USD")
    assert parse_amount_value("85.000,00 TL") == (Decimal(85000), "TL")
    assert parse_amount_value("9,5 EUR") == (Decimal("9.5"), "EUR")


@pytest.mark.skipif(not (WS / "Dava_Dilekcesi_Taslak.docx").exists(), reason="test_workspace yok")
def test_workspace_set(tmp_path):
    docs = index_client_folder(WS / "muvekkil_gelen_ham_dosyalar", tmp_path)
    segment_all(docs, use_llm=False)
    an = analyze_petition(WS / "Dava_Dilekcesi_Taslak.docx", use_llm=False)
    rep = mt.match_annexes(an, docs, use_llm=False)
    nm = names(docs)
    seg = {s.id: s for d in docs for s in d.segments}
    got = {(nm[m.document_id], seg[m.segment_id].page_range): m.annex_number for m in rep.matches}
    assert got[("tarama_birlesik_evraklar_001.pdf", (1, 2))] == 1
    assert got[("tarama_birlesik_evraklar_001.pdf", (3, 3))] == 2
    assert got[("IMG_9921_inv1.pdf", (1, 1))] == got[("IMG_9922_inv2.pdf", (1, 1))] == 4
    assert got[("WhatsApp_Image_2025_05_21.jpg", (1, 1))] == 5
    assert {u.filename for u in rep.unmatched_documents} == {"ofis_kira_sozlesmesi_alakasiz.pdf",
                                                              "unutulan_konsimento_BL.pdf"}
    ocr = next(d for d in docs if d.original_name.startswith("WhatsApp"))
    assert "IHTARNAME" in ocr.pages[0].text.upper().replace("İ", "I") and "10942" in ocr.pages[0].text


@pytest.mark.ollama
def test_live_full_pipeline(monkeypatch, tmp_path):
    monkeypatch.undo()
    if not (ollama_client.is_available() and ollama_client.model_available("bge-m3")
            and ollama_client.model_available("qwen2.5:14b")):
        pytest.skip("Ollama modelleri yok")
    docs = index_client_folder(CLIENT, tmp_path)
    segment_all(docs, use_llm=False)
    an = analyze_petition(PETITION, use_llm=False)
    rep = mt.match_annexes(an, docs, use_llm=False, numbering=plan_renumbering(an))
    assert {m.annex_number for m in rep.matches} == {1, 2, 3, 4}
    assert {u.filename for u in rep.unmatched_documents} == {"taranmis_makbuz_egik.pdf", "vekaletname.pdf"}
    assert any(e.field == "anlamsal_benzerlik" for m in rep.matches for e in m.evidence)




def test_adjacent_weak_part_of_other_type_is_not_absorbed():
    """Komşu parçanın türü ekle çelişiyorsa (Sözleşme parçası, Mütalaa eki) bitişik olsa bile katılmaz."""
    a = PetitionAnnex(annex_number=1, title="Hukuki Mütalaa (Prof. Dr. Ayşe Yılmaz)")
    d = ClientDocument(path=Path("ayse yilmaz mutalaa.pdf"), original_name="ayse yilmaz mutalaa.pdf",
                       file_type=FileType.PDF, sha256="0", size_bytes=1, page_count=4,
                       pages=[PageText(page_index=i, text=t) for i, t in enumerate(
                           ["HUKUKİ MÜTALAA Prof. Dr. Ayşe Yılmaz", "değerlendirme", "SÖZLEŞME ...", "sonuç"])])
    d.segments = [DocumentSegment(document_id=d.id, source_file=d.original_name, page_start=0, page_end=1,
                                  doc_type="Mütalaa", title="HUKUKİ MÜTALAA"),
                  DocumentSegment(document_id=d.id, source_file=d.original_name, page_start=2, page_end=3,
                                  doc_type="Sözleşme", title="SÖZLEŞME")]
    rep = mt.match_annexes(mk_analysis(a), [d], use_llm=False)
    seg = next(s for s in d.segments if s.id == rep.matches[0].segment_id)
    assert seg.page_range == (1, 2)
    assert [(u.filename, u.page_range) for u in rep.unmatched_documents] == [("ayse yilmaz mutalaa.pdf", (3, 4))]
