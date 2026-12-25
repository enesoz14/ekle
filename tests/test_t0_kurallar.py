"""Aşama T0 kural testleri (antet, e-belge başlığı ve sonraki kuralların gerileme testleri).
Ollama kullanılmaz; sentetik ClientDocument / PetitionAnnex nesneleriyle çalışır.

* A1 antet (düzenleyen firma) değişimi ile bölme:  document_splitter._issuer / _same_issuer / _ADDRESSEE_RX
* A2 e-belge başlıkları:                             document_splitter._EDOC_RX
* A3 matcher / splitter kuralları:                   Poliçe, Kesinleşme Şerhi, Tebliğ Mazbatası, derleme birleştirme,
                                                     esas/karar no, ortak tarih, _later_part, çoğul ipuçları, LLM veto
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from src.ai_local import document_splitter as ds
from src.ai_local import matcher as mt
from src.ai_local import ollama_client
from src.models.schemas import (
    ClientDocument,
    DocumentSegment,
    FileType,
    PageText,
    PetitionAnalysis,
    PetitionAnnex,
)


@pytest.fixture(autouse=True)
def _no_ollama(monkeypatch):
    monkeypatch.setattr(ollama_client, "is_available", lambda *a, **k: False)


# --------------------------------------------------------------------------- #
# Yardımcılar
# --------------------------------------------------------------------------- #

def make_doc(texts, name="x.pdf"):
    return ClientDocument(path=Path(name), original_name=name, file_type=FileType.PDF, sha256="0", size_bytes=1,
                          page_count=len(texts), pages=[PageText(page_index=i, text=t) for i, t in enumerate(texts)])


def split(texts):
    """Sayfa metinlerini bölüp [(baş, son, tür)] (0 tabanlı, kapsayıcı) döndürür."""
    segs = ds.auto_split_compound_pdf(make_doc(texts), use_llm=False)
    return [(s.page_start, s.page_end, s.doc_type) for s in segs]


def mk_multi_doc(name, pages, segs):
    """Çok sayfalı belge; segs = [(baş, son, tür, başlık)]."""
    d = make_doc(pages, name)
    d.segments = [DocumentSegment(document_id=d.id, source_file=name, page_start=a, page_end=b, doc_type=t, title=ti)
                  for a, b, t, ti in segs]
    return d


def mk_analysis(*annexes):
    return PetitionAnalysis(source_path=Path("x.docx"), file_type=FileType.DOCX, full_text="", annexes=list(annexes))


def pipeline_scores(analysis, docs):
    """match_annexes_with_ids'in puanlama öncesi adımlarını yineler; {(ek, aday): _Score}, ekler, adaylar döndürür."""
    for d in docs:
        mt._merge_compilation(d)
    annexes = mt._build_annexes(analysis, None)
    for a in annexes:
        a.type_shared = sum(1 for b in annexes if a.types and b.types & a.types) or 1
        a.type_count = {t: sum(1 for b in annexes if t in b.types) for t in a.types}
        a.common_dates = {d for d in a.obj.expected_dates
                          if sum(1 for b in annexes if d in b.obj.expected_dates) >= mt.COMMON_DATE_ANNEXES}
    cands = mt._build_cands(docs)
    mt._build_para_info(annexes, cands)
    mt._drop_common_tokens(annexes, cands)
    sum_desc = mt._sum_matches(annexes, cands)
    pscale = mt._para_scales(annexes, cands)
    scores = {(a.index, ci): mt._score_pair(a, c, sum_desc.get((a.index, ci)), None, None,
                                            pscale.get((a.index, ci), 1.0))
              for a in annexes for ci, c in enumerate(cands)}
    return scores, annexes, cands


def fields(sc):
    return {e.field: e.weight for e in sc.evidence}


# --------------------------------------------------------------------------- #
# A1 — antet (düzenleyen firma) değişimi
# --------------------------------------------------------------------------- #

CELEBI = "ÇAMLI KÖRFEZ LİMAN İŞLETMESİ A.Ş."
LIMAS = "NÜMAŞ LİMAN İŞLETMELERİ A.Ş."
ALTUNA = "ALTUNA DENİZCİLİK LTD.ŞTİ."


def titled_invoice(firm, no):
    """Antet + 'FATURA' başlık satırı."""
    return f"{firm}\nFATURA\nFatura No: {no}\nSAYIN ABC TİCARET LTD.ŞTİ.\nHizmet bedeli\nToplam 1.000,00 TL"


def untitled_invoice(firm, no):
    """Yalnız antet (başlık satırı yok): yeni belgeyi tek başına antet değişimi belli eder."""
    return f"{firm}\nFatura No: {no}\nHizmet bedeli açıklaması burada yazılıdır\nToplam 1.000,00 TL"


def test_a1_issuer_extraction_first_two_lines():
    assert ds._issuer([CELEBI]) == "camli korfez"
    assert ds._issuer([LIMAS]) == "numas liman"
    assert ds._issuer([ALTUNA]) == "altuna denizcilik"
    # yalnız ilk iki satıra bakılır: 3. satırdaki şirket adı antet değildir
    assert ds._issuer(ds._lines(f"FATURA\nFatura No: 1\n{CELEBI}")[:2]) == ""


@pytest.mark.parametrize("builder", [titled_invoice, untitled_invoice], ids=["basliklı", "basliksiz"])
def test_a1_consecutive_invoices_of_different_firms_split(builder):
    texts = [builder(CELEBI, "A1"), builder(LIMAS, "B1"), builder(ALTUNA, "C1")]
    assert split(texts) == [(0, 0, "Fatura"), (1, 1, "Fatura"), (2, 2, "Fatura")]


@pytest.mark.parametrize("builder", [titled_invoice, untitled_invoice], ids=["basliklı", "basliksiz"])
def test_a1_same_firm_consecutive_invoices_current_behaviour(builder):
    """MEVCUT DAVRANIŞ (kayıt): aynı firmanın art arda iki faturası BÖLÜNMEZ; tek segment kalır (aynı antet +
    'aynı üst bilgi' puan düşürür). İki ayrı fatura ise eşleştirmede tek belge sayılır; kullanıcı gerekirse elle ayırır."""
    assert split([builder(CELEBI, "A1"), builder(CELEBI, "A2")]) == [(0, 1, "Fatura")]


def test_a1_issuer_not_taken_from_addressee_lines():
    for line in ("SAYIN ACME TİCARET A.Ş.", "Sayın ACME TİCARET A.Ş.", "Alıcı: ACME TİCARET A.Ş.",
                 "Cari Hesap Unvanı ACME TİCARET A.Ş.", "Bill To: ACME TRADING LTD", "Müşteri: ACME TİCARET A.Ş."):
        assert ds._issuer([line]) == "", line
    # muhatap satırı antetin önüne geçerse düzenleyen yoktur; sonraki satırdaki şirket de alınmaz
    assert ds._issuer(["SAYIN Müdür", "ACME TİCARET A.Ş."]) == ""
    # Sayfa seviyesinde: muhatap şirket adı sayfanın antetini belirlemez
    assert ds._Page("SAYIN ACME TİCARET A.Ş.\nFatura No: 1\nToplam 100 TL").issuer == ""


def test_a1_addressee_company_does_not_split_pages():
    """İki sayfa da aynı firmanın faturası; ama muhatap şirket adları farklı ('SAYIN …'): antet değişmiş sayılmamalı."""
    p1 = f"{CELEBI}\nFatura No: 1\nSAYIN ALFA TİCARET A.Ş.\nHizmet bedeli açıklaması\nToplam 1.000,00 TL"
    p2 = f"{CELEBI}\nFatura No: 2\nSAYIN BETA SANAYİ LTD.ŞTİ.\nHizmet bedeli açıklaması\nToplam 2.000,00 TL"
    assert split([p1, p2]) == [(0, 1, "Fatura")]


def test_a1_company_in_digit_heavy_table_row_is_not_issuer():
    row = "1 12 13 ACME TİCARET A.Ş. 1.234,00 5.678,00 99"
    assert ds._issuer([row]) == ""
    # tablo satırından sonra gelen gerçek antet yine alınır (rakam ağırlıklı satır atlanır)
    assert ds._issuer([row, CELEBI]) == "camli korfez"


def test_a1_same_issuer_rule():
    assert ds._same_issuer("camli korfez", "camli korfez")
    assert ds._same_issuer("camli korfez", "camli hava")           # ilk sözcük aynı -> aynı firma kabul edilir
    assert not ds._same_issuer("camli korfez", "numas liman")
    assert not ds._same_issuer("camli korfez", "altuna denizcilik")


# --------------------------------------------------------------------------- #
# A2 — e-belge başlıkları
# --------------------------------------------------------------------------- #

def e_invoice(firm, no):
    return f"e-Fatura\n{firm}\nFatura No: {no}\nSAYIN ABC LTD.ŞTİ.\nHizmet bedeli\nToplam 1.000,00 TL"


E_SMM = "e-SERBEST MESLEK MAKBUZU\nÖRNEK HUKUK BÜROSU\nMakbuz No: 5\nSayın ABC\nTutar 5.000,00 TL"


def test_a2_edoc_header_detected():
    p = ds._Page(e_invoice(CELEBI, "A1"))
    assert p.e_doc == "e-fatura" and p.title_type == "Fatura" and p.issuer == "camli korfez"
    s = ds._Page(E_SMM)
    assert s.e_doc == "e-serbest-meslek" and s.title_type == "Makbuz"


def test_a2_consecutive_efatura_of_different_firms_split():
    texts = [e_invoice(CELEBI, "A1"), e_invoice(LIMAS, "B1"), e_invoice(ALTUNA, "C1")]
    assert split(texts) == [(0, 0, "Fatura"), (1, 1, "Fatura"), (2, 2, "Fatura")]


def test_a2_esmm_after_efatura_splits():
    assert split([e_invoice(CELEBI, "A1"), E_SMM]) == [(0, 0, "Fatura"), (1, 1, "Makbuz")]


def test_a2_consecutive_efatura_same_firm_current_behaviour():
    """MEVCUT DAVRANIŞ (kayıt): aynı firmanın art arda iki e-Faturası BÖLÜNMEZ (e-belge puanı, aynı firma olduğu
    için verilmez). Antet okunamıyorsa (firma satırı yok) ise e-Fatura başlığı yeni belge sayılır."""
    assert split([e_invoice(CELEBI, "A1"), e_invoice(CELEBI, "A2")]) == [(0, 1, "Fatura")]
    no_firm = ["e-Fatura\nFatura No: 1\nBedel 100 TL\nmetin metin", "e-Fatura\nFatura No: 2\nBedel 200 TL\nmetin metin"]
    assert split(no_firm) == [(0, 0, "Fatura"), (1, 1, "Fatura")]


# --------------------------------------------------------------------------- #
# A3 — splitter: yeni belge türleri (21–22.10)
# --------------------------------------------------------------------------- #

POLICE_TITLE = "MAKİNA KIRILMASI SİGORTA POLİÇESİ            YENİLEME"


@pytest.mark.parametrize("text,expected", [
    ("MAKİNA KIRILMASI SİGORTA POLİÇESİ", "Poliçe"),
    ("Sigorta Poliçesi", "Poliçe"),
    ("ZEYİLNAME", "Poliçe"),
    ("KESİNLEŞME ŞERHİ", "Kesinleşme Şerhi"),
    ("Kesinleşmiştir", "Kesinleşme Şerhi"),
    ("TEBLİĞ MAZBATASI", "Tebliğ Mazbatası"),
    ("Tebligat Mazbatası", "Tebliğ Mazbatası"),
])
def test_a3_new_types_detected(text, expected):
    assert ds.detect_doc_type(text)[0] == expected
    assert expected in [t for _, t in ds.types_in(text)]


def test_a3_wide_spaced_title_gives_police_title_type():
    p = ds._Page(f"{POLICE_TITLE}\nPoliçe No: 12345\nSigortalı: ABC Ltd.")
    assert p.title_type == "Poliçe"


def test_a3_invoice_followed_by_policy_page_splits_at_policy():
    inv = "FATURA\nFatura No: 1\nToplam 100 TL\nmetin"
    pol = f"{POLICE_TITLE}\nPoliçe No: 12345\nSigortalı: ABC\nteminat metni"
    assert split([inv, inv.replace("100", "200"), pol]) == [(0, 1, "Fatura"), (2, 2, "Poliçe")]
    assert split([inv, pol]) == [(0, 0, "Fatura"), (1, 1, "Poliçe")]


# --------------------------------------------------------------------------- #
# A3 — matcher: _merge_compilation
# --------------------------------------------------------------------------- #

def test_a3_compilation_merged_when_invoice_dominates_with_companions():
    pages = ["FATURA\nx 100 TL"] * 20 + ["İRSALİYE\nx"] * 2 + ["MAKBUZ\nx"] * 2
    d = mk_multi_doc("derleme.pdf", pages, [(0, 19, "Fatura", "FATURA"), (20, 21, "İrsaliye", "İRSALİYE"),
                                            (22, 23, "Makbuz", "MAKBUZ")])
    mt._merge_compilation(d)
    assert len(d.segments) == 1 and d.segments[0].page_range == (1, 24) and d.segments[0].doc_type == "Fatura"
    assert not d.segments[0].is_virtual


def test_a3_compilation_companions_dekont_teklif_also_merge():
    pages = ["FATURA\nx"] * 21 + ["DEKONT\nx"] + ["TEKLİF\nx"] + ["FATURA\nx"]
    d = mk_multi_doc("derleme.pdf", pages, [(0, 20, "Fatura", "FATURA"), (21, 21, "Dekont", "DEKONT"),
                                            (22, 22, "Teklif", "TEKLİF"), (23, 23, "Fatura", "FATURA")])
    mt._merge_compilation(d)
    assert len(d.segments) == 1


def test_a3_invoice_plus_police_not_merged():
    """22 sayfa: 4 sayfa fatura + 18 sayfa poliçe -> baskın tür %80'e ulaşmaz / poliçe yan tür değil."""
    pages = ["FATURA\nx 100 TL"] * 4 + ["POLİÇE\nx"] * 18
    d = mk_multi_doc("belge_024.pdf", pages, [(0, 3, "Fatura", "FATURA"), (4, 21, "Poliçe", "POLİÇE")])
    mt._merge_compilation(d)
    assert len(d.segments) == 2


def test_a3_invoice_dominant_but_police_companion_not_merged():
    """Fatura %80'in üstünde olsa bile yanındaki tür yan tür listesinde (İrsaliye/Makbuz/Dekont/Teklif) değilse
    (Poliçe) birleştirilmez."""
    pages = ["FATURA\nx"] * 20 + ["POLİÇE\nx"] * 2
    d = mk_multi_doc("belge.pdf", pages, [(0, 19, "Fatura", "FATURA"), (20, 21, "Poliçe", "POLİÇE")])
    mt._merge_compilation(d)
    assert len(d.segments) == 2


def test_a3_short_file_never_merged():
    pages = ["FATURA\nx"] * 10 + ["MAKBUZ\nx"]
    d = mk_multi_doc("kisa.pdf", pages, [(0, 9, "Fatura", "FATURA"), (10, 10, "Makbuz", "MAKBUZ")])
    mt._merge_compilation(d)
    assert len(d.segments) == 2   # 20 sayfadan kısa


# --------------------------------------------------------------------------- #
# A3 — matcher: esas / karar numarası
# --------------------------------------------------------------------------- #

def test_a3_caseno_in_title_candidate_without_number_scores_lower():
    """Başlık '2021/987 E.' anıyorsa numarasız belgede tek başlık sözcüğü eşleşmesi artık %100 değil %25'tir."""
    annex = PetitionAnnex(annex_number=1, title="İstanbul 3. Asliye Ticaret Mahkemesi'nin 2021/987 E. sayılı dosyası")
    no_num = mk_multi_doc("a.pdf", ["İstanbul belgesi\nbir metin"], [(0, 0, "", "İstanbul belgesi")])
    with_num = mk_multi_doc("b.pdf", ["T.C. İSTANBUL 17. ASLİYE TİCARET MAHKEMESİ\nEsas No: 2021/987\nKarar"],
                            [(0, 0, "", "")])
    sc, _, _ = pipeline_scores(mk_analysis(annex), [no_num, with_num])
    low, high = sc[(0, 0)], sc[(0, 1)]
    assert "esas_karar_no" not in fields(low) and low.value <= 30
    assert fields(high)["esas_karar_no"] == mt.W_CASENO and high.value >= 90
    # numara başlıkta yoksa aynı tek sözcük eşleşmesi tam puan verirdi (karşılaştırma)
    plain = PetitionAnnex(annex_number=1, title="İstanbul Mahkemesi dosyası")
    sc2, _, _ = pipeline_scores(mk_analysis(plain), [no_num])
    assert sc2[(0, 0)].value > low.value


def test_a3_caseno_cited_in_body_gets_half_credit():
    """Künyesi 'Esas No: 2013/1111 / Karar No: 2014/2222' diyen kararın gövdesinde '2011/4321' anılıyorsa (alt derece
    dosyası) eşleşme atıftır: yarım puan. Kendi künyesi tutan belge tam puan alır."""
    annex = PetitionAnnex(annex_number=1, title="Yargıtay 3. HD'nin 2011/4321 E., 2013/555 K. sayılı kararı")
    cited = mk_multi_doc("k1.pdf", ["T.C. YARGITAY 3. HUKUK DAİRESİ\nEsas No: 2013/1111\nKarar No: 2014/2222\n"
                                    "Gövde: alt derece 2011/4321 esas sayılı dosya"], [(0, 0, "Karar", "YARGITAY")])
    own = mk_multi_doc("k2.pdf", ["T.C. YARGITAY 3. HUKUK DAİRESİ\nEsas No: 2011/4321\nKarar No: 2013/555\nGövde"],
                       [(0, 0, "Karar", "YARGITAY")])
    sc, _, _ = pipeline_scores(mk_analysis(annex), [cited, own])
    assert fields(sc[(0, 0)])["esas_karar_no"] == mt.W_CASENO * 0.5
    assert fields(sc[(0, 1)])["esas_karar_no"] == mt.W_CASENO
    assert sc[(0, 1)].value > sc[(0, 0)].value


def test_a3_caseno_in_email_gets_half_credit():
    """E-posta ('Kimden:' üst bilgisi) dosya numarasını yalnız anar; ek bir e-posta değilse yarım puan."""
    annex = PetitionAnnex(annex_number=1, title="Ret yazısı 2021/987 E. dosyası")
    mail = mk_multi_doc("e.pdf", ["Kimden: a@b.com\nGönderme Tarihi: 01.01.2024\nKonu: 2021/987 dosyası\nmetin"],
                        [(0, 0, "E-posta", "Konu")])
    court = mk_multi_doc("m.pdf", ["T.C. MAHKEMESİ\nEsas No: 2021/987\nRet yazısı"], [(0, 0, "", "")])
    sc, _, cands = pipeline_scores(mk_analysis(annex), [mail, court])
    assert "E-posta" in cands[0].types
    assert fields(sc[(0, 0)])["esas_karar_no"] == mt.W_CASENO * 0.5
    assert fields(sc[(0, 1)])["esas_karar_no"] == mt.W_CASENO


# --------------------------------------------------------------------------- #
# A3 — matcher: ortak tarih
# --------------------------------------------------------------------------- #

def test_a3_common_date_missing_does_not_count_against_candidate():
    """14.05.2012 üç ekin bağlamında geçiyorsa belgede bulunmaması aleyhte sayılmaz; yalnız iki ekte
    geçiyorsa sayılır."""
    d0 = date(2012, 5, 14)
    inv = mk_multi_doc("f.pdf", ["FATURA\nNo 1\nmetin 01.01.2020"], [(0, 0, "Fatura", "FATURA")])
    three = [PetitionAnnex(annex_number=1, title="Fatura", expected_dates=[d0]),
             PetitionAnnex(annex_number=2, title="Dekont", expected_dates=[d0]),
             PetitionAnnex(annex_number=3, title="Makbuz", expected_dates=[d0])]
    sc, annexes, _ = pipeline_scores(mk_analysis(*three), [inv])
    assert annexes[0].common_dates == {d0}
    assert sc[(0, 0)].value == 70.0 and "tarih" not in fields(sc[(0, 0)])      # tarih paydaya girmedi (tek bileşen sınırı 70)
    two = three[:2]
    sc2, annexes2, _ = pipeline_scores(mk_analysis(*two), [inv])
    assert annexes2[0].common_dates == set()
    assert sc2[(0, 0)].value < 60                                              # tarih paydada, tutmadı (35/60)


def test_a3_common_date_match_is_weak_evidence():
    d0 = date(2012, 5, 14)
    inv = mk_multi_doc("f.pdf", ["FATURA\nNo 1\nmetin 14.05.2012"], [(0, 0, "Fatura", "FATURA")])
    three = [PetitionAnnex(annex_number=i, title=t, expected_dates=[d0])
             for i, t in ((1, "Fatura"), (2, "Dekont"), (3, "Makbuz"))]
    sc, _, _ = pipeline_scores(mk_analysis(*three), [inv])
    assert fields(sc[(0, 0)])["tarih"] == mt.W_DATE * mt.BODY_ONLY_FACTOR   # ortak tarih: tutması kimlik değil


# --------------------------------------------------------------------------- #
# A3 — matcher: _later_part ve İlgi tarihleri
# --------------------------------------------------------------------------- #

def test_a3_official_letter_first_page_with_stray_2_is_not_later_part():
    page = "T.C. DEVLET SU İŞLERİ\nSayı : 123\nKonu : Ret\nmetin metin\nmetin\n2"
    d = mk_multi_doc("l.pdf", [page], [(0, 0, "", "")])
    assert mt._later_part(d, d.segments[0]) is False
    # karşılaştırma: aynı sayfa Sayı/Konu künyesi olmadan sonda tek "2" ile -> devam parçası sayılır
    d2 = mk_multi_doc("l2.pdf", ["metin devam eder\nmetin\n2"], [(0, 0, "", "")])
    assert mt._later_part(d2, d2.segments[0]) is True
    d3 = mk_multi_doc("l3.pdf", ["D. TALEP EDİLEN BEDELLER\nmetin"], [(0, 0, "", "")])
    assert mt._later_part(d3, d3.segments[0]) is True


def test_a3_ilgi_line_dates_are_not_head_dates():
    d = mk_multi_doc("i.pdf", ["T.C. BAKANLIK\nİlgi: 11.04.2017 tarihli dilekçeniz\nTarih: 20.04.2017\nKonu: cevap"],
                     [(0, 0, "", "")])
    cand = mt._build_cands([d])[0]
    assert cand.head_dates == {date(2017, 4, 20)}


# --------------------------------------------------------------------------- #
# A3 — matcher: çoğul ipuçları ve sıkı mod
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("title", [
    "Savcılık yazısı ile bu yazı ekinde yer alan Beyanname ile Alındı",
    "Emsal fatura örnekleri",
])
def test_a3_new_plural_cues(title):
    a = mt._build_annexes(mk_analysis(PetitionAnnex(annex_number=1, title=title)), None)[0]
    assert a.plural is True


def test_a3_singular_title_stays_singular():
    a = mt._build_annexes(mk_analysis(PetitionAnnex(annex_number=1, title="Kira Sözleşmesi")), None)[0]
    assert a.plural is False


def test_a3_strict_mode_threshold_100_assigns_nothing():
    annexes = [PetitionAnnex(annex_number=1, title="Emsal fatura örnekleri"),
               PetitionAnnex(annex_number=2, title="Savcılık yazısı ile bu yazı ekinde yer alan Beyanname")]
    docs = [mk_multi_doc(f"f{i}.pdf", [f"FATURA\nNo {i}\nToplam 100 TL"], [(0, 0, "Fatura", "FATURA")])
            for i in range(3)]
    loose = mt.match_annexes(mk_analysis(*annexes), docs, threshold=60.0, use_llm=False)
    assert loose.matches                                       # gevşek modda en az bir fatura atanır
    strict = mt.match_annexes(mk_analysis(*annexes), docs, threshold=100.0, use_llm=False)
    assert strict.matches == []                                 # sıkı modda eşik altındaki hiçbir şey atanmaz
    assert len(strict.unmatched_documents) == 3 and strict.unmatched_annexes == [1, 2]


# --------------------------------------------------------------------------- #
# A3 — matcher: LLM veto (yalnız ret yönü)
# --------------------------------------------------------------------------- #

def _veto_setup(monkeypatch):
    """Ollama 'var' görünür; gömme yok, _llm_check her zaman (False, 80) döner. Rerank çağrıları hata verir."""
    calls = []
    monkeypatch.setattr(ollama_client, "is_available", lambda *a, **k: True)

    def boom(*a, **k):
        raise ollama_client.OllamaUnavailableError("test")

    monkeypatch.setattr(ollama_client, "embed", boom)
    monkeypatch.setattr(ollama_client, "generate_json", boom)
    monkeypatch.setattr(ollama_client, "active_verify_model", lambda: ollama_client.VERIFY_MODEL)

    def fake_check(a, c):
        calls.append((a.number, c.doc.original_name))
        return (False, 80.0)

    monkeypatch.setattr(mt, "_llm_check", fake_check)
    return calls


def _invoice_cand():
    return mk_multi_doc("belge.pdf", ["FATURA\nNo 1\nmetin 01.01.2020"], [(0, 0, "Fatura", "FATURA")])


def test_a3_llm_veto_skipped_for_plural_annex_when_type_shared_by_less_than_3(monkeypatch):
    calls = _veto_setup(monkeypatch)
    # çoğul ek ("Faturalar"); tarih tutmuyor -> puan 58,3 (eşik 55'e göre belirsiz bant içinde)
    annex = PetitionAnnex(annex_number=1, title="Faturalar", expected_dates=[date(2024, 1, 1)])
    rep = mt.match_annexes(mk_analysis(annex), [_invoice_cand()], threshold=55.0, use_llm=True)
    assert calls, "belirsiz bantta hakemlik çağrılmalıydı"
    assert len(rep.matches) == 1, "türü uyan çoğul ek üyesi tek başına veto edilmemeli"


def test_a3_llm_veto_still_applies_when_3_annexes_share_the_type(monkeypatch):
    calls = _veto_setup(monkeypatch)
    annexes = [PetitionAnnex(annex_number=1, title="Faturalar", expected_dates=[date(2024, 1, 1)]),
               PetitionAnnex(annex_number=2, title="Hizmet Faturası", expected_dates=[date(2024, 1, 1)]),
               PetitionAnnex(annex_number=3, title="Özel Faturası", expected_dates=[date(2024, 1, 1)])]
    rep = mt.match_annexes(mk_analysis(*annexes), [_invoice_cand()], threshold=55.0, use_llm=True)
    assert calls
    # Çoğul ek (1) vetolandı. (Eleme turu belgeyi başka bir boş eke verebilir; burada yalnız EK-1'in durumuna bakılır.)
    assert 1 not in {m.annex_number for m in rep.matches}, "3+ ek aynı türü paylaşınca veto geçerli kalmalı"
    # karşılaştırma: hakemlik kapalıyken aynı kurulumda EK-1 eşleşir (puan eşiğe tam oturuyor)
    ctrl = mt.match_annexes(mk_analysis(*annexes), [_invoice_cand()], threshold=55.0, use_llm=False)
    assert 1 in {m.annex_number for m in ctrl.matches}
