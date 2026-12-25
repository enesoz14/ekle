"""document_splitter testleri (Ollama mock'lu; sezgisel mod gerçek veri üzerinde)."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from src.ai_local import document_splitter as ds
from src.ai_local import ollama_client
from src.models.schemas import ClientDocument, FileType, PageText
from src.parsers.client_folder_indexer import index_client_folder

ROOT = Path(__file__).resolve().parents[1]
CLIENT = ROOT / "test_data" / "client_folder"
WS = ROOT / "test_workspace" / "muvekkil_gelen_ham_dosyalar"


@pytest.fixture(autouse=True)
def no_ollama(monkeypatch):
    monkeypatch.setattr(ollama_client, "is_available", lambda timeout=2.0: False)
    # Hakem modeli donanıma göre seçilir; testte sabitlenir (gerçek donanım/Ollama sorgusu yapılmaz).
    monkeypatch.setattr(ollama_client, "active_verify_model", lambda: ollama_client.VERIFY_MODEL)


@pytest.fixture(scope="module")
def docs(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ollama_client, "is_available", lambda timeout=2.0: False)
        mp.setattr(ollama_client, "active_verify_model", lambda: ollama_client.VERIFY_MODEL)
        out = index_client_folder(CLIENT, tmp_path_factory.mktemp("w"))
        ds.segment_all(out, use_llm=False)
    return {d.original_name: d for d in out}


def make_doc(texts, name="x.pdf"):
    return ClientDocument(path=Path(name), original_name=name, file_type=FileType.PDF, sha256="0", size_bytes=1,
                          page_count=len(texts), pages=[PageText(page_index=i, text=t) for i, t in enumerate(texts)])


def test_compound_pdf_splits_in_two(docs):
    segs = docs["ihtar_ve_dekont_birlesik.pdf"].segments
    assert [(s.page_start, s.page_end) for s in segs] == [(0, 0), (1, 1)]
    assert [s.doc_type for s in segs] == ["İhtarname", "Dekont"]
    assert all(s.is_virtual and s.source_file == "ihtar_ve_dekont_birlesik.pdf" for s in segs)
    assert segs[1].page_range == (2, 2)
    assert date(2024, 4, 18) in segs[1].detected_dates and "85.000 TL" in segs[1].detected_amounts


def test_devam_page_stays_single(docs):
    segs = docs["kira_sozlesmesi.pdf"].segments
    assert len(segs) == 1 and (segs[0].page_start, segs[0].page_end) == (0, 1)
    assert not segs[0].is_virtual and segs[0].doc_type == "Sözleşme"
    assert segs[0].page_count == 2


def test_invoices_english_with_amounts(docs):
    s = docs["invoice_INV-2024-117.pdf"].segments[0]
    assert s.language == "en" and s.needs_translation and s.doc_type == "Fatura"
    assert date(2024, 4, 12) in s.detected_dates
    assert "9.000 USD" in s.detected_amounts
    assert "6.000 USD" in docs["invoice_INV-2024-118.pdf"].segments[0].detected_amounts


def test_segment_all_skips_containers(docs):
    assert docs["faturalar.zip"].segments == []


def test_single_page_and_empty():
    d = make_doc(["SÖZLEŞME\nmetin"])
    segs = ds.auto_split_compound_pdf(d, use_llm=False)
    assert len(segs) == 1 and not segs[0].is_virtual
    assert ds.auto_split_compound_pdf(make_doc([]), use_llm=False) == []


def test_page_number_continuity_signal():
    d = make_doc(["FATURA (Sayfa 1/2)\nmetin metin", "FATURA (Sayfa 2/2)\nmetin"])
    assert len(ds.auto_split_compound_pdf(d, use_llm=False)) == 1


def test_corrupt_encoding_keywords():
    assert ds.detect_doc_type("KON··MENTO / BILL OF LADING")[0] == "Konşimento"
    assert ds.detect_doc_type("DEN·Z TA·IMA VE NAVLUN SÖZLE·MES·")[0] == "Sözleşme"
    assert ds.detect_doc_type("OF·S K·RA KONTRATI")[0] == "Sözleşme"


def test_amount_and_date_helpers():
    assert ds.extract_amounts("Tutar: 85.000,00 TL ve USD 9,000.00 ve 6,200.00 USD ve 15.000 USD") == [
        "85.000 TL", "6.200 USD", "15.000 USD", "9.000 USD"] or set(ds.extract_amounts(
            "Tutar: 85.000,00 TL ve USD 9,000.00 ve 6,200.00 USD ve 15.000 USD")) == {
        "85.000 TL", "9.000 USD", "6.200 USD", "15.000 USD"}
    assert ds.extract_dates("April 12, 2024; 18 Mayıs 2024; 01.03.2024; 2024-05-03") == [
        date(2024, 3, 1), date(2024, 4, 12), date(2024, 5, 3), date(2024, 5, 18)]


def test_embedding_drives_ambiguous_split(monkeypatch):
    """Başlıksız iki sayfa: gömme benzerliği düşükse bölünür, yüksekse bölünmez."""
    d = make_doc(["Madde 1 bir şeyler yazıyor.\nbirinci sayfa metni", "KONU DEĞİŞTİ\nBaşka bir konu hakkında kısa not."])
    monkeypatch.setattr(ollama_client, "is_available", lambda timeout=2.0: True)
    monkeypatch.setattr(ollama_client, "embed", lambda texts, **k: [[1.0, 0.0] if i < 3 else [0.0, 1.0]
                                                                   for i in range(len(texts))])
    assert len(ds.auto_split_compound_pdf(d, use_llm=False)) == 2
    monkeypatch.setattr(ollama_client, "embed", lambda texts, **k: [[1.0, 0.1]] * len(texts))
    assert len(ds.auto_split_compound_pdf(d, use_llm=False)) == 1


@pytest.mark.parametrize("line,expected", [
    ("KİRA SÖZLEŞMESİ", "Sözleşme"),
    ("COMMERCIAL INVOICE #INV-2025-01", "Fatura"),
    ("BANKA DEKONTU", "Dekont"),
    ("HUKUKİ MÜTALAA", "Mütalaa"),
    ("SÖZLEŞMENİN FESHİ", ""),            # çekimli kullanım: ara başlık
    ("RAPORDA BELİRTİLEN HUSUSLAR", ""),
    ("III. SÖZLEŞME HÜKÜMLERİ", ""),      # numaralı ara başlık
])
def test_title_line_rules(line, expected):
    got = ds._title_type(line) if ds._is_title_line(line) else ""
    assert got == expected


def test_section_heading_does_not_split_long_document():
    """Gerçek dosya hatası: 19 sayfalık mütalaanın 10. sayfasındaki ara başlık yeni belge sanılıyordu."""
    pages = ["HUKUKİ MÜTALAA\nProf. Dr. X tarafından hazırlanmıştır.\n1"]
    pages += [f"Değerlendirme metni devam ediyor, sayfa {i}.\n{i}" for i in range(2, 10)]
    pages += ["III. SÖZLEŞMENİN NİTELİĞİ\nTaraflar arasındaki sözleşme ...\n10"]
    pages += [f"sözleşme hükümleri incelendiğinde ...\n{i}" for i in range(11, 13)]
    segs = ds.auto_split_compound_pdf(make_doc(pages), use_llm=False)
    assert [(s.page_start, s.page_end) for s in segs] == [(0, 11)]


def test_segment_all_embeds_once(monkeypatch):
    """Çok sayfalı tüm belgeler tek embed çağrısıyla vektörlenir; tek sayfalılar hiç gönderilmez."""
    docs = [make_doc(["Madde 1 bir\nbirinci", "KONU DEĞİŞTİ\nbaşka"]),
            make_doc(["Tek sayfa"]),
            make_doc(["SÖZLEŞME\nA", "devamı B", "DEKONT\nC"])]
    calls: list[int] = []

    def fake_embed(texts, **k):
        calls.append(len(texts))
        return [[1.0, 0.0]] * len(texts)

    monkeypatch.setattr(ollama_client, "is_available", lambda timeout=2.0: True)
    monkeypatch.setattr(ollama_client, "embed", fake_embed)
    ds.segment_all(docs, use_llm=False)
    assert calls == [(2 + 3) * 3]
    assert all(d.segments for d in docs)


def test_llm_tiebreak_for_ambiguous(monkeypatch):
    d = make_doc(["Metin A\nilk sayfa", "FATURA\nikinci"])  # başlıkta belge türü: 45 puan -> belirsiz (hakem bölgesi)
    monkeypatch.setattr(ollama_client, "is_available", lambda timeout=2.0: True)
    monkeypatch.setattr(ollama_client, "embed", lambda *a, **k: (_ for _ in ()).throw(
        ollama_client.OllamaUnavailableError("yok")))
    monkeypatch.setattr(ollama_client, "generate", lambda *a, **k: pytest.fail("özet için LLM çağrılmamalı"))
    monkeypatch.setattr(ollama_client, "generate_json", lambda *a, **k: {"new_document": True, "confidence": 90})
    segs = ds.auto_split_compound_pdf(d, use_llm=True)
    assert len(segs) == 2 and segs[0].summary == "ilk sayfa"
    monkeypatch.setattr(ollama_client, "generate_json", lambda *a, **k: {"new_document": False, "confidence": 90})
    assert len(ds.auto_split_compound_pdf(d, use_llm=True)) == 1


def test_llm_failure_falls_back(monkeypatch):
    d = make_doc(["Metin A", "ALTIN BAŞLIK\nikinci"])
    monkeypatch.setattr(ollama_client, "is_available", lambda timeout=2.0: True)

    def boom(*a, **k):
        raise ollama_client.OllamaUnavailableError("x")

    for fn in ("embed", "generate", "generate_json"):
        monkeypatch.setattr(ollama_client, fn, boom)
    assert ds.auto_split_compound_pdf(d, use_llm=True)


@pytest.mark.skipif(not WS.exists(), reason="test_workspace yok")
def test_workspace_scanned_compound(tmp_path):
    out = {d.original_name: d for d in index_client_folder(WS, tmp_path)}
    d = out["tarama_birlesik_evraklar_001.pdf"]
    segs = ds.auto_split_compound_pdf(d, use_llm=False)
    assert [(s.page_start, s.page_end) for s in segs] == [(0, 1), (2, 2)]
    assert [s.doc_type for s in segs] == ["Sözleşme", "Dekont"]
    assert out["IMG_9921_inv1.pdf"].language == "en" and out["IMG_9922_inv2.pdf"].language == "en"


@pytest.mark.ollama
def test_live_split(monkeypatch):
    monkeypatch.undo()
    if not (ollama_client.is_available() and ollama_client.model_available("bge-m3")):
        pytest.skip("bge-m3 yok")
    d = make_doc(["İHTARNAME\nTebliğ olunur.", "BANKA DEKONTU\nTutar 85.000 TL"])
    assert len(ds.auto_split_compound_pdf(d, use_llm=False)) == 2


# --------------------------------------------------------------------------- #
# U+00AD (yumuşak tire) — e-belge başlığının tanınması (D1 kilitleme testi)
# --------------------------------------------------------------------------- #

YUMUSAK_TIRE = "\u00ad"


def _e_fatura_yumusak(firma: str, no: str) -> str:
    """PDF yazı tipinin sık ürettiği biçim: başlıkta tire yerine U+00AD (yumuşak tire)."""
    return (f"e{YUMUSAK_TIRE}Fatura\n{firma}\nFatura No: {no}\nHizmet bedeli\n"
            "Toplam 1.000,00 TL\nmetin metin")


def _e_fatura_duz(firma: str, no: str) -> str:
    """Aynı sayfanın U+00AD içermeyen biçimi (dönüşümden etkilenmemesi gereken durum)."""
    return (f"e-Fatura\n{firma}\nFatura No: {no}\nHizmet bedeli\n"
            "Toplam 1.000,00 TL\nmetin metin")


def test_soft_hyphen_efatura_title_recognized_and_split():
    """U+00AD tireye çevrilmezse "e­Fatura" e-belge başlığı sayılmaz: başlık tanınmalı ve iki farklı
    firmanın art arda e-faturası iki ayrı parçaya bölünmeli."""
    p = ds._Page(_e_fatura_yumusak("ALFA LOJİSTİK A.Ş.", "A-1"))
    assert YUMUSAK_TIRE not in p.text and "e-Fatura" in p.text
    assert (p.e_doc, p.title_type, p.issuer) == ("e-fatura", "Fatura", "alfa lojistik")
    segs = ds.auto_split_compound_pdf(
        make_doc([_e_fatura_yumusak("ALFA LOJİSTİK A.Ş.", "A-1"),
                  _e_fatura_yumusak("BETA NAKLİYAT LTD. ŞTİ.", "B-1")]), use_llm=False)
    assert [(s.page_start, s.page_end) for s in segs] == [(0, 0), (1, 1)]
    assert [s.doc_type for s in segs] == ["Fatura", "Fatura"]


def test_no_soft_hyphen_text_unchanged_by_conversion():
    """U+00AD içermeyen metin dönüşümden etkilenmez (metin aynı kalır, bölme sonucu değişmez)."""
    sayfa = _e_fatura_duz("ALFA LOJİSTİK A.Ş.", "A-1")
    assert ds._Page(sayfa).text == ds.normalize_text(sayfa)
    segs = ds.auto_split_compound_pdf(
        make_doc([sayfa, _e_fatura_duz("BETA NAKLİYAT LTD. ŞTİ.", "B-1")]), use_llm=False)
    assert [(s.page_start, s.page_end) for s in segs] == [(0, 0), (1, 1)]


