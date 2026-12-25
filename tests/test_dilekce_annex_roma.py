"""Dilekçe tespiti: Roma rakamlı yabancı etiketler (Annex II), "List of Exhibits" liste başlıkları ve iki kalıp kök nedeni
(belge adı "mektup/vekaletname…" + Ek-N; "ekli/ekteki belge N" + noktalama). Ollama gerekmez; yalnız kural yolu."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.models.schemas import ConsistencyIssueType as T, FileType
from src.parsers import etiket_aileleri as etk
from src.parsers import petition_analyzer as pa


def _an(*paras):
    return pa.analyze_paragraphs(list(paras), Path("x.docx"), FileType.DOCX, use_llm=False)


def _etiketler(a):
    return sorted(x.etiket for x in a.annexes if x.etiket)


def _ek_nolar(a):
    return sorted(x.annex_number for x in a.annexes if not x.etiket)


def _sorulan(a):
    return sorted(r.raw_text for r in a.candidate_references)


# ------------------------------------------------------------------ Roma rakamı yardımcıları

@pytest.mark.parametrize("tok,n", [("I", 1), ("II", 2), ("IV", 4), ("IX", 9), ("X", 10), ("XIV", 14), ("XXXIX", 39)])
def test_roma_say_gecerli(tok, n):
    assert etk.roma_say(tok) == n
    assert etk.say_roma(n) == tok


@pytest.mark.parametrize("tok", ["", "IIII", "VX", "IIX", "XL", "XXXX", "i", "A"])
def test_roma_say_gecersiz(tok):
    assert etk.roma_say(tok) is None


# ------------------------------------------------------------------ Roma rakamlı etiketler

def test_annex_roma_etiket_korunur_ic_numara_tamsayi():
    a = _an("The price is in Annex II and the plan in Annex IV.")
    assert _etiketler(a) == ["Annex II", "Annex IV"]
    assert all(x.etiket_ailesi == "annex-roma" for x in a.annexes)
    fam = a.etiket_aileleri[0]
    assert fam.anahtar == "annex-roma" and fam.etiketler == ["Annex II", "Annex IV"]
    # atlama notu Roma rakamıyla okunur (III yok)
    atlama = [i for i in a.issues if i.type == T.LABEL_SKIPPED_NUMBER]
    assert atlama and "Annex III" in atlama[0].message and "Annex 3" not in atlama[0].message


def test_exhibit_roma_ve_sira_denetimi_tamsayiyla():
    a = _an("The Claimant relies on Exhibit I, Exhibit II and Exhibit III.")
    assert _etiketler(a) == ["Exhibit I", "Exhibit II", "Exhibit III"] and not a.issues
    b = _an("Exhibit X shows it.", "Exhibit XII follows.", "Exhibit XI came later.")
    assert [i.type for i in b.issues] == [T.LABEL_OUT_OF_ORDER]   # X < XI < XII (sıralama tamsayıyla)


def test_roma_aralik_ve_liste():
    assert _etiketler(_an("Annexes I-III are enclosed.")) == ["Annex I", "Annex II", "Annex III"]
    assert _etiketler(_an("Annexes I and IV are enclosed.")) == ["Annex I", "Annex IV"]


def test_roma_ayri_aile_arap_rakamiyla_karismaz():
    a = _an("Annex 1 and Annex II are enclosed.")
    assert _etiketler(a) == ["Annex 1", "Annex II"]
    assert {x.etiket_ailesi for x in a.annexes} == {"annex", "annex-roma"}


def test_roma_turkce_belgede_parantezli_ek_sayilir():
    a = _an("Ödenen bedelin dekontu (Appendix III) olarak mahkemeye sunulmuş, davalı ödemeyi kabul etmiştir.")
    assert _etiketler(a) == ["Appendix III"]


def test_roma_baska_belgenin_eki_sorulur():
    a = _an("Annex IV to the Framework Agreement lists the warranties.")
    assert _etiketler(a) == [] and _sorulan(a) == ["Annex IV"]


@pytest.mark.parametrize("metin", [
    "As held in Part II, Section IV and Chapter III of the treatise, unlike World War II or the court of Louis XIV.",
    "Article XIV and Clause VII apply.",
    "Exhibit IIII and Annex VX are typing errors.",
    "Annex Id and Exhibit Xerox are words, not labels.",
    "annex ii and exhibit iii in lower case.",
])
def test_roma_yanlis_pozitif_yok(metin):
    a = _an(metin, "II. Hukuki Değerlendirme", "IV- SONUÇ")
    assert _etiketler(a) == [] and _ek_nolar(a) == [] and _sorulan(a) == []


def test_ek_roma_mevcut_davranis_korunur():
    # "Ek-II" EK ailesinde sayıya çevrilir (OK-029); etiket ailesi değildir
    a = _an("Fatura (EK-II) uyarınca ödenmiştir.", "Teslim ise EK-I ile sabittir.")
    assert _ek_nolar(a) == [1, 2] and _etiketler(a) == []


# ------------------------------------------------------------------ "List of Exhibits" başlıkları

@pytest.mark.parametrize("baslik", [
    "List of Exhibits", "LIST OF ANNEXES", "Index of Exhibits", "Schedule of Exhibits", "List of Exhibits:",
    "List of Appendices", "Exhibit List", "Table of Exhibits", "I. List of Exhibits", "List of Annexes and Exhibits",
])
def test_liste_basligi_tanindi(baslik):
    a = _an("Sözleşme (EK-1) ve ihtar (EK-2) sunulmuştur.", baslik, "1. Sözleşme", "2. İhtarname")
    assert a.evidence_list_paragraph_range is not None
    assert [x.in_evidence_list for x in a.annexes] == [True, True]


def test_list_of_exhibits_ek_listesi_maddeleri_ek_olur_ve_bitis():
    a = _an("The contract (EK-1) and the notice (EK-2) are produced.", "List of Exhibits",
            "1. Share Purchase Agreement", "2. Notice of Default", "Respectfully submitted,", "Counsel")
    assert a.evidence_list_paragraph_range == (1, 3)
    assert _ek_nolar(a) == [1, 2]


@pytest.mark.parametrize("baslik", ["List of Witnesses", "Table of Contents", "List of Abbreviations", "Index of Authorities"])
def test_liste_basligi_yanlis_pozitif_yok(baslik):
    a = _an("The witnesses are heard.", baslik, "1. John Smith", "2. Jane Doe")
    assert a.evidence_list_paragraph_range is None


def test_govdedeki_cumle_baslik_degil():
    a = _an("The list of exhibits is attached to this submission and the Tribunal may consult it at any time.")
    assert a.evidence_list_paragraph_range is None


# ------------------------------------------------------------------ S3: belge adı + tamlayan/yönelme + Ek-N

@pytest.mark.parametrize("ilk", [
    "Teklif mektubunun Ek-2'sinde belirtilen süre içinde iş tamamlanacaktır.",
    "Garanti mektubunun Ek-2'sinde teminat tutarı belirtilmiştir.",
    "Vekaletnamenin Ek-2'sinde yetkiler sayılmıştır.",
    "Kontratın Ek-2'sinde ceza koşulu düzenlenmiştir.",
])
def test_s3_belge_adi_ek_baska_belgenin_eki_sorulur(ilk):
    a = _an(ilk, "Belge sunumu (EK-1) ve ek yazı (EK-2) dosyaya verilmiştir.")
    assert _ek_nolar(a) == [1, 2]
    assert not any(i.type == T.OUT_OF_ORDER for i in a.issues)
    assert a.proposed_fix is None or not any(k != v for k, v in a.proposed_fix.mapping.items())
    # başka belgenin ekine işaret eden atıf ek sayılmadı, soruldu
    assert any(r.paragraph_index == 0 for r in a.foreign_references)


def test_s3_mektuba_yonelme_baska_belgeye_ekli():
    a = _an("Yüklenici niyet mektubuna Ek-4 olarak eklenen tabloyu kabul etmiştir.", "Sipariş formu (EK-1) sunulmuştur.")
    assert _ek_nolar(a) == [1] and [r.annex_number for r in a.foreign_references] == [4]


def test_s3_kendi_ekleri_yanlis_baska_belge_degil():
    a = _an("Taahhüt mektubu (EK-1) ve ibraname (EK-2) sunulmuştur, davalı mektubu kabul etmiştir.")
    assert _ek_nolar(a) == [1, 2] and not a.foreign_references


# ------------------------------------------------------------------ S5: ekli / ekteki belge N

@pytest.mark.parametrize("metin", [
    "Sözleşme ekteki belge 1, ihtarname ise ekteki belge 2 olarak sunulmuştur.",
    "Ödeme makbuzu ekli belge 1, banka yazısı ise ekli belge 2 olarak sunulmuştur.",
    "Fatura ekteki belge 1; irsaliye ekteki belge 2.",
    "Mahkemeye ekteki belge 1 ve ekteki belge 2 ile sunulmuştur.",
])
def test_s5_ekteki_belge_n_ek_sayilir(metin):
    a = _an(metin)
    assert _ek_nolar(a) == [1, 2] and not a.candidate_references


@pytest.mark.parametrize("metin", [
    "Davalıya ekteki belge 5 gün önce tebliğ edilmiştir.",
    "Ekteki belge 2 nüsha olarak düzenlenmiştir.",
])
def test_s5_ekteki_belge_n_birim_ek_degil(metin):
    a = _an(metin)
    assert _ek_nolar(a) == [] and not a.candidate_references
