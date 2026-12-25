"""Dilekçe ek-atfı tespiti P4 (S28): yabancı/tahkim etiketleri + S5 kural-yolu genişletmesi + başka belgenin eki (2b).

Her önek ayrı numara ailesidir ("Exhibit C-", "Exhibit R-", "CLA-", "Annex ", ...). Tutarlılık (mükerrer/atlama/sıra) aile
içinde denetlenir, aileler arası numara önerisi YOKTUR. Türkçe yanlış pozitifler (R-1 sınıfı, C-1 blok, plaka) ek sayılmaz.
Ollama gerekmez; yalnız kural tabanlı yol.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.models.schemas import (
    ConsistencyIssueType as T, FileType, PageVariant, ExportPlanItem, stamp_label,
)
from src.parsers import etiket_aileleri as etk
from src.parsers import petition_analyzer as pa


def _an(*paras):
    return pa.analyze_paragraphs(list(paras), Path("x.docx"), FileType.DOCX, use_llm=False)


def _etiketler(a):
    return sorted(x.etiket for x in a.annexes if x.etiket)


def _ek_nolar(a):
    return sorted(x.annex_number for x in a.annexes if not x.etiket)


def _turler(a):
    return {i.type for i in a.issues}


def _sorulan(a):
    return sorted(r.annex_number for r in a.candidate_references)


# ------------------------------------------------------------ etiket_aileleri.gruplar (birim)

def test_gruplar_exhibit_c_ve_r_ayri_aile():
    _t = "The Claimant relies on Exhibit C-1 and the Respondent on Exhibit R-1."
    g = etk.gruplar(_t, etk.baglam([_t]))
    aileler = {x.family for x in g}
    assert len(aileler) == 2
    assert all(x.family.startswith(etk.ONEK) for x in g)
    assert all(x.accepted for x in g)


def test_gruplar_aralik_ve_liste_genisler():
    g = etk.gruplar("Exhibits C-1 to C-3 are attached.")
    assert len(g) == 1 and len(g[0].tokens) + len(g[0].mids) == 3
    g2 = etk.gruplar("Annexes 1-3 are enclosed.")
    assert len(g2[0].tokens) + len(g2[0].mids) == 3


def test_gruplar_turkce_baglamda_ciplak_kod_kabul_edilmez():
    for t in ("Taşınmaz R-1 sınıfı imar alanındadır.", "Davacı C-1 blok 5. kattaki dairesini satmıştır.",
              "Araç C-1 plakalı olup davalıya aittir.", "Müvekkil C-1 vizesi ile girmiştir."):
        assert [x for x in etk.gruplar(t, etk.baglam([t])) if x.accepted] == [], t


# ------------------------------------------------------------ analiz: pozitif etiketler

def test_exhibit_c_ve_r_ekler_etiketi_korur():
    a = _an("The Claimant relies on the Share Purchase Agreement (Exhibit C-1).",
            "The Respondent denies liability (Exhibit R-1).")
    assert _etiketler(a) == ["Exhibit C-1", "Exhibit R-1"]
    assert _ek_nolar(a) == []
    assert {f.anahtar for f in a.etiket_aileleri} == {"exhibit-c", "exhibit-r"}
    assert a.proposed_fix is None


@pytest.mark.parametrize("metin,beklenen", [
    ("The Tribunal is referred to CLA-1 and CLA-2. See also RLA-1.", ["CLA-1", "CLA-2", "RLA-1"]),
    ("Annex 1 contains the calculation. Annex 2 contains the schedule.", ["Annex 1", "Annex 2"]),
    ("See Appendix A and Appendix B.", ["Appendix A", "Appendix B"]),
    ("Schedule 1 sets out the fees. Attachment 1 is the order form. Enclosure 1 is the letter.",
     ["Attachment 1", "Enclosure 1", "Schedule 1"]),
    ("Exhibits C-1 through C-4 are attached; the Respondent's documents are Exhibits R-1 and R-2.",
     ["Exhibit C-1", "Exhibit C-2", "Exhibit C-3", "Exhibit C-4", "Exhibit R-1", "Exhibit R-2"]),
])
def test_etiket_aileleri_taninir(metin, beklenen):
    assert _etiketler(_an(metin)) == sorted(beklenen)


def test_ciplak_c_r_tahkim_baglaminda_kural_yolu():
    a = _an("The Claimant's payment is evidenced by the wire confirmation (C-1) and the invoice (C-2).",
            "The Respondent's reply is at R-1.")
    assert _etiketler(a) == ["C-1", "C-2", "R-1"]


# ------------------------------------------------------------ aile içi tutarlılık, aileler arası öneri yok

def test_aile_icinde_atlama_digerine_karismaz():
    a = _an("Annex 1 sets out the fees and Annex 3 the delivery plan.", "See also Appendix A for the formula.")
    atlama = [i for i in a.issues if i.type == T.LABEL_SKIPPED_NUMBER]
    assert len(atlama) == 1 and atlama[0].annex_numbers == [2]
    assert a.proposed_fix is None


@pytest.mark.parametrize("paras", [
    ["The Claimant refers to Exhibit C-1 and Exhibit C-3."],
    ["The Claimant relies on Exhibits C-1 to C-4.", "Later, the Claimant also relies on Exhibit C-12."],
    ["The Respondent relies on Exhibit R-1 and Exhibit R-9."],
    ["The Tribunal is referred to CLA-1 and CLA-8, and to RLA-2 and RLA-6."],
    ["The Claimant relies on Exhibit 1 and Exhibit 5."],
    ["The Claimant pays (C-1) and replies (C-7); the Respondent answers (R-1)."],
])
def test_tahkim_ailelerinde_atlama_notu_yok(paras):
    a = _an(*paras)
    assert T.LABEL_SKIPPED_NUMBER not in _turler(a)
    assert a.proposed_fix is None


def test_tahkim_ailelerinde_mukerrer_ve_sira_notu_kalir():
    a = _an("Exhibit C-2 is the contract.", "Exhibit C-1 is the invoice.")
    assert T.LABEL_OUT_OF_ORDER in _turler(a) and T.LABEL_SKIPPED_NUMBER not in _turler(a)


@pytest.mark.parametrize("metin", ["Annex 1 and Annex 4 are enclosed.", "See Appendix A and Appendix D.",
                                   "Schedule 1 sets the fee; Schedule 3 the delivery plan."])
def test_annex_appendix_schedule_ailelerinde_atlama_notu_kalir(metin):
    assert T.LABEL_SKIPPED_NUMBER in _turler(_an(metin))


def test_aile_icinde_sira_ve_mukerrer():
    a = _an("Exhibit C-2 is the contract.", "Exhibit C-1 is the invoice.")
    assert T.LABEL_OUT_OF_ORDER in _turler(a)
    b = _an("The contract (Exhibit C-1: Share Purchase Agreement) was signed.",
            "The lease (Exhibit C-1: Warehouse Lease) was terminated.")
    assert T.LABEL_DUPLICATE_NUMBER in _turler(b)


def test_devam_eden_numaralandirma_atlama_sayilmaz():
    a = _an("Exhibit C-45 shows the notice.", "Exhibit C-46 shows the reply.")
    assert _etiketler(a) == ["Exhibit C-45", "Exhibit C-46"]
    assert T.LABEL_SKIPPED_NUMBER not in _turler(a)


def test_harfli_etiket_uyari_verir_numara_onerisi_yok():
    a = _an("See Appendix A and Appendix C.")
    assert T.LABEL_SKIPPED_NUMBER in _turler(a)
    assert a.proposed_fix is None


def test_etiket_sorunlari_bilgi_notudur_numara_sorunu_degil():
    from src.models.schemas import NUMBERING_ISSUE_TYPES
    for t in (T.LABEL_DUPLICATE_NUMBER, T.LABEL_SKIPPED_NUMBER, T.LABEL_OUT_OF_ORDER):
        assert t not in NUMBERING_ISSUE_TYPES


# ------------------------------------------------------------ EK-N akışı bozulmaz

def test_ek_akisi_etiketlerle_karismaz():
    a = _an("Sözleşme EK-1, dekont EK-2 ve ihtarname EK-3 olarak sunulmuştur.",
            "Ayrıca Exhibit C-1 ve Exhibit C-2 sunulmuştur.")
    assert _ek_nolar(a) == [1, 2, 3]
    assert _etiketler(a) == ["Exhibit C-1", "Exhibit C-2"]
    assert a.proposed_fix is None


def test_ek_atlamasi_ek_ailesinde_onerilir_etiket_degismez():
    a = _an("Sözleşme EK-1 ve EK-3 olarak sunulmuştur.", "Exhibit C-1 ve Exhibit C-2 de eklenmiştir.")
    assert T.SKIPPED_NUMBER in _turler(a)
    assert a.proposed_fix is not None and a.proposed_fix.mapping == {1: 1, 3: 2}
    assert _etiketler(a) == ["Exhibit C-1", "Exhibit C-2"]


# ------------------------------------------------------------ Türkçe yanlış pozitifler / şüpheli = soru

@pytest.mark.parametrize("metin", [
    "Taşınmaz R-1 sınıfı imar alanında yer almaktadır.",
    "Davacı C-1 blok 5. kattaki dairesini satmıştır.",
    "Araç C-1 plakalı olup davalıya aittir.",
    "Taşınmaz R-1 bölgesinde kalmaktadır.",
    "Kat mülkiyeti C-1 bağımsız bölümüne ilişkindir.",
    "Ada 5 parsel 12 üzerindeki R-1 tipi yapı yıkılmıştır.",
    "Model ABC-1 ve XR-1 cihazları teslim edilmiştir.",
    "Dosya numarası 2020/R-1 olarak kayıtlıdır.",
    "Clause 3 of Annex 1.2 sets the rate.",
    "Schedule 5 days after notice, the Tribunal may act.",
])
def test_turkce_yanlis_pozitif_ek_degil_soru_da_yok(metin):
    a = _an(metin)
    assert a.annexes == []
    assert a.candidate_references == []


def test_tek_basina_parantezli_kod_ek_sayilmaz_sorulur():
    a = _an("The payment (C-1) was received on 5 May 2020.")
    assert _etiketler(a) == []
    assert len(a.candidate_references) == 1


@pytest.mark.parametrize("metin", [
    "Exhibit C-12 to the Statement of Claim is the notice of default.",
    "The Contract's Annex 2 defines the price.",
    "As set out in Appendix A of the Agreement, the fee is fixed.",
    "Exhibit C-4 was previously submitted with the Request for Arbitration.",
    "Sözleşmenin Annex 2 maddesi uyarınca fiyat belirlenir.",
])
def test_baska_belgenin_eki_etiket_ek_sayilmaz_sorulur(metin):
    a = _an(metin)
    assert _etiketler(a) == []
    assert len(a.candidate_references) == 1


# ------------------------------------------------------------ S5: kural yoluna alınan biçimler

@pytest.mark.parametrize("metin,no", [
    ("Dekont Ek (1) ve makbuz Ek (2) dosyaya sunulmuştur.", [1, 2]),
    ("Dosyaya ekli belge 1'de ödeme yapıldığı görülmektedir.", [1]),
    ("Ekteki 1 nolu dosyada borç doğrulanmaktadır.", [1]),
    ("Ödeme eklerin 1 numaralısıdır.", [1]),
])
def test_s5_kural_yoluna_alinan_bicimler(metin, no):
    a = _an(metin)
    assert _ek_nolar(a) == no
    assert a.candidate_references == []


@pytest.mark.parametrize("metin", [
    "Kanunun Ek (1) maddesi uyarınca süre başlar.",
    "Ek (2) bent uyarınca süre başlar.",
    "Ek (2)'nci madde uyarınca süre başlar.",
    "Ekli belge 5 sayfadan oluşmaktadır.",
])
def test_s5_ek_olmayan_kullanimlar_ek_sayilmaz(metin):
    a = _an(metin)
    assert a.annexes == []


def test_s5_sira_nolu_belge_soru_yolunda_kalir():
    a = _an("Teslim tutanağı 1 sıra no'lu belge olarak sunulmuştur.")
    assert a.annexes == []
    assert _sorulan(a) == [1]


# ------------------------------------------------------------ 2b: başka belgenin eki (Türkçe varyantlar)

@pytest.mark.parametrize("cumle,no", [
    ("Sözleşmesinde yer alan Ek-2 uyarınca bedel belirlenmiştir.", 2),
    ("Protokolde yer alan Ek-3 uyarınca teslim yapılacaktır.", 3),
    ("Sözleşmedeki Ek-2 uyarınca bedel belirlenmiştir.", 2),
    ("Bilirkişi raporundaki Ek-3'e göre hasar belirlenmiştir.", 3),
    ("Bilirkişi raporu ekinde yer alan Ek-3 incelendiğinde hasar görülür.", 3),
    ("Sözleşme ve eki Ek-2 taraflarca imzalanmıştır.", 2),
    ("Sözleşmenin eki olan Ek-2 fiyat listesini içerir.", 2),
    ("Sözleşmenin ayrılmaz parçası olan Ek-2 fiyat listesini içerir.", 2),
    ("Kira sözleşmesine ek Ek-2 depozito bedelini düzenler.", 2),
])
def test_baska_belgenin_eki_turkce_varyantlar(cumle, no):
    a = _an("Davaya konu ihtarname (EK-1) tebliğ edilmiştir.", cumle)
    assert _ek_nolar(a) == [1]
    assert [r.annex_number for r in a.foreign_references] == [no]


def test_sozlesme_ve_eklerinin_listesi_baska_belge():
    a = _an("Davaya konu ihtarname (EK-1) tebliğ edilmiştir.",
            "Sözleşmenin ve eklerinin (Ek-2, Ek-3) hükümleri uygulanmalıdır.")
    assert _ek_nolar(a) == [1]
    assert sorted(r.annex_number for r in a.foreign_references) == [2, 3]


def test_kendi_dilekcesinin_eki_baska_belge_sayilmaz():
    a = _an("Kira sözleşmesinin (EK-1) 3. maddesi uyarınca bedel ödenir.",
            "Dilekçemizin eki Ek-2 olarak sunulan dekont ödemeyi göstermektedir.")
    assert _ek_nolar(a) == [1, 2]
    assert a.foreign_references == []


# ------------------------------------------------------------ damga, dosya adı, plan

def test_stamp_label_etiketi_kullanir_ek_n_bozulmaz():
    assert stamp_label(3, 1, 1, PageVariant.SINGLE) == "EK-3"
    assert stamp_label(1, 1, 1, PageVariant.SINGLE, "Exhibit C-1") == "Exhibit C-1"
    assert stamp_label(1, 2, 2, PageVariant.TRANSLATION, "Exhibit C-1") == "Exhibit C-1 Belge No. 2 TR"
    assert stamp_label(1, 1, 1, PageVariant.ORIGINAL, "Exhibit C-1") == "Exhibit C-1 Orijinal"
    assert stamp_label(1, 1, 1, PageVariant.ORIGINAL, "  ") == "EK-1 Orijinal"


def test_export_plan_item_damga_etiketten():
    it = ExportPlanItem(annex_number=4, annex_title="Sözleşme", annex_label="Exhibit R-1", doc_no=1,
                        docs_in_annex=1, variant=PageVariant.SINGLE, source_pdf=Path("a.pdf"), page_start=0, page_end=0)
    assert it.stamp_text == "Exhibit R-1"
    it2 = it.model_copy(update={"annex_label": ""})
    assert it2.stamp_text == "EK-4"


def test_etiket_dosya_adi_ve_baslik_satiri():
    from src.pdf_engine import uyap_exporter as ex
    assert ex.etiket_dosya_adi("Exhibit C-1") == "Exhibit_C-1"
    assert ex.etiket_dosya_adi("Appendix A") == "Appendix_A"
    it = ExportPlanItem(annex_number=4, annex_title="Exhibit C-1", annex_label="Exhibit C-1", doc_no=1,
                        docs_in_annex=1, variant=PageVariant.SINGLE, source_pdf=Path("a.pdf"), page_start=0, page_end=0)
    assert ex.etiket_of([it]) == "Exhibit C-1"
    assert ex.baslik_satiri([it], "Exhibit C-1") == "Exhibit C-1"
    assert ex.baslik_satiri([it], "Sözleşme") == "Exhibit C-1 — Sözleşme"
    düz = it.model_copy(update={"annex_label": ""})
    assert ex.etiket_of([düz]) == "EK-4"
    assert ex.baslik_satiri([düz], "Sözleşme") == "EK-4 — Sözleşme"


# ------------------------------------------------------------ şema + MCP

def test_sema_etiketsiz_ek_label_ek_n():
    a = _an("Sözleşme (EK-1) sunulmuştur.")
    assert a.annexes[0].label == "EK-1"
    assert a.annexes[0].etiket == "" and a.etiket_aileleri == []


def test_sema_etiketli_ek_label_etiket():
    a = _an("The contract (Exhibit C-1) was signed.")
    assert a.annexes[0].label == "Exhibit C-1"
    assert a.annexes[0].etiket_ailesi


def test_mcp_ozeti_etiket_ailesini_gosterir_ek_alanlar():
    from src.mcp_server.araclar import _ek_ozeti
    a = _an("The contract (Exhibit C-1) was signed.", "Sözleşme ve ihtarname (EK-1) sunulmuştur.")
    ozet = _ek_ozeti(a.annexes[0])
    assert {"etiket", "etiket_ailesi", "ek_no", "baslik"} <= set(ozet)
    etiketli = [x for x in a.annexes if x.etiket][0]
    assert _ek_ozeti(etiketli)["etiket"] == "Exhibit C-1"
    assert _ek_ozeti(etiketli)["etiket_ailesi"] == "exhibit-c"
    düz = [x for x in a.annexes if not x.etiket][0]
    assert _ek_ozeti(düz)["etiket"] == ""
    json.dumps(ozet, ensure_ascii=False)


def test_mcp_analiz_ozeti_etiket_aileleri(tmp_path: Path):
    from scripts.sentetik import dilekce as dk
    from src.mcp_server.araclar import _analiz_ozeti
    from src.session import CaseSession
    from tests._session_yardim import klasor_yaz

    pet = dk.write_docx(["The Claimant relies on the Agreement (Exhibit C-1) and the invoice (Exhibit C-2)."],
                        tmp_path / "d.docx")
    s = CaseSession(use_llm=False, ocr=False)
    s.open_case(pet, klasor_yaz(tmp_path), tmp_path / "cikti")
    ozet = _analiz_ozeti(s, s.analyze(), onayli=True)
    assert [f["etiketler"] for f in ozet["etiket_aileleri"]] == [["Exhibit C-1", "Exhibit C-2"]]
    assert ozet["etiket_aileleri"][0]["anahtar"] == "exhibit-c"
    assert [e["etiket"] for e in ozet["ekler"]] == ["Exhibit C-1", "Exhibit C-2"]
    json.dumps(ozet, ensure_ascii=False)


# ------------------------------------------------------------ S28/İş 4: Türkçe belgede yabancı kelime önekli ad
@pytest.mark.parametrize("metin", [
    "Davalı işyerinde 'Shift Schedule 2' isimli çizelge uygulanmakta olup işçiler bu çizelgeye göre çalışmaktadır.",
    "Davacının işyerinde “Night Shift Schedule 3” adlı çalışma çizelgesi uygulanmış ve işçiler çalıştırılmıştır.",
    "Taşınmazın bahçesinde Annex 2 olarak anılan ek bina bulunmakta olup bu yapı davacıya aittir ve kullanılmaktadır.",
    "Davalı şirket, merkez binanın arkasındaki Appendix 1 adlı depo yapısını kiraya vermiş ve kira bedelini tahsil etmiştir.",
    "Müvekkilin 'Attachment 4' isminde bir yazılımı vardır ve davalı bu yazılımı izinsiz kullanmaktadır.",
])
def test_turkce_belgede_ad_icindeki_yabanci_etiket_ek_degil_soru_da_yok(metin):
    a = _an(metin)
    assert a.annexes == [] and a.candidate_references == []


@pytest.mark.parametrize("metin,etiket", [
    ("Müvekkil tarafından ödenen bedelin dekontu (Annex 2) olarak sunulmuştur ve davalı bu ödemeyi kabul etmiştir.", "Annex 2"),
    ("Teslim tutanağı Annex 1 olarak sunulmuş, davalı ise tutanağın içeriğini kabul etmiş ve itiraz etmemiştir.", "Annex 1"),
    ("Dilekçemize ekte sunulan Schedule 3 davalının ödeme planını göstermekte olup davalı bu planı kabul etmiştir.", "Schedule 3"),
])
def test_turkce_belgede_parantez_ve_acik_ek_baglami_etiket_sayilir(metin, etiket):
    a = _an(metin)
    assert _etiketler(a) == [etiket] and a.candidate_references == []


def test_turkce_belgede_acik_baglamsiz_etiket_sorulur_ek_sayilmaz():
    a = _an("Davalının sunduğu hesap özetinde Schedule 4 geçmekte olup bu bölümün anlamı davacı tarafından bilinmemektedir.")
    assert _etiketler(a) == [] and len(a.candidate_references) == 1


# ------------------------------------------------------------ S28/İş 5: Exhibit ailesi varken sahibi belirsiz Annex
@pytest.mark.parametrize("metin,etiket", [
    ("The procedure is set out in Annex 4, which both Parties accepted at the time of signing.", "Annex 4"),
    ("Pricing follows Schedule 3, as agreed in the framework contract.", "Schedule 3"),
    ("The fee formula is found in Appendix B, which was negotiated last year.", "Appendix B"),
])
def test_exhibit_ailesi_varken_ciplak_annex_sorulur(metin, etiket):
    a = _an("The Claimant relies on Exhibit C-1.", metin)
    assert _etiketler(a) == ["Exhibit C-1"]
    assert [r.raw_text for r in a.candidate_references] == [etiket]


def test_r_ailesi_varken_ciplak_schedule_sorulur():
    a = _an("The Respondent disputes the delivery (R-1) and the invoice (R-2).", "Pricing follows Schedule 3, as agreed.")
    assert _etiketler(a) == ["R-1", "R-2"] and [r.raw_text for r in a.candidate_references] == ["Schedule 3"]


@pytest.mark.parametrize("metin", ["Annex 1 is attached hereto and contains the calculation.",
                                   "Annex 1 and Exhibit C-2 are enclosed.",
                                   "The calculation is submitted as Annex 1."])
def test_exhibit_ailesi_varken_kendi_eki_isaretli_annex_ek_kalir(metin):
    a = _an("The Claimant relies on Exhibit C-1.", metin)
    assert "Annex 1" in _etiketler(a) and a.candidate_references == []


def test_exhibit_ailesi_yoksa_tutarli_annex_ailesi_ek_kalir():
    a = _an("Annex 1 contains the calculation of damages.", "Annex 2 contains the delivery schedule.")
    assert _etiketler(a) == ["Annex 1", "Annex 2"] and a.candidate_references == []


# ------------------------------------------------------------ S28/İş 6: imar lejantı
@pytest.mark.parametrize("metin", [
    "Taşınmaz R-2 konut alanı lejantında yer almakta olup davalı bu alanı kullanmaktadır.",
    "Parsel C-3 ticaret alanında kalmaktadır ve davacı bunu bilmektedir.",
    "Bölgenin R-1 yerleşik konut alanı olduğu bilirkişi raporunda belirtilmiştir ve davalı bunu bilmektedir.",
    "İmar planında R-2 olarak gösterilen taşınmaz davacıya aittir ve davalı tarafından kullanılmaktadır.",
    "Plan lejantında C-1 alanı ticaret fonksiyonlu olarak gösterilmiş olup davalı bunu kabul etmiştir.",
])
def test_imar_lejanti_ek_degil_soru_da_yok(metin):
    a = _an(metin)
    assert a.annexes == [] and a.candidate_references == [] and a.foreign_references == []
