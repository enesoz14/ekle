"""Dilekçe ek atfı tespiti — kendi etiket / numara önerisi emniyeti / parantezli liste / satır içi ek listesi.

Madde 1: belge adı + hâl eki + PARANTEZLİ "(EK-n)" o belgenin kendi etiketidir (bu dilekçenin eki); gerçek başka-belge
         biçimleri (raporunun Ek-2'si, raporu ekindeki Ek-3, raporundaki Ek-3'e …) korunur.
Madde 2: sorulan (cevapsız) şüpheli/aday atıf önerinin değiştireceği numara aralığına giriyorsa ya da değişen bir ekten
         önce geçiyorsa numara önerisi ÜRETİLMEZ; cevap verilince (evet/hayır) yeniden hesaplanır.
Madde 3: "EK (3) ve (4) … EK (6)" listesinde (4) kaybolmaz; Word düzeltme aralıkları doğru kalır.
Madde 4: "Ekler: EK-4 Dekont, EK-6 Fatura" satır içi listesinde madde kendi etiket numarasını taşır.
Yapay dilekçeler; Ollama/Tesseract gerekmez.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path

import pytest
from docx import Document

from scripts.sentetik import dilekce as dk
from src.models.schemas import (
    ExternalDecision, ExternalDecisionKind, FileType, PetitionAnalysis, ReferenceKind,
)
from src.parsers import docx_updater as du
from src.parsers import petition_analyzer as pa
from src.session import CaseSession
from src.ui.controller import EkleController
from tests._session_yardim import klasor_yaz


def _an(paras, **k) -> PetitionAnalysis:
    return pa.analyze_paragraphs(paras, Path("x.docx"), FileType.DOCX, use_llm=False, **k)


def _nums(a: PetitionAnalysis) -> list[int]:
    return sorted(x.annex_number for x in a.annexes)


def _oneri(a: PetitionAnalysis) -> dict:
    return {} if a.proposed_fix is None else {k: v for k, v in a.proposed_fix.mapping.items() if k != v}


def _yabanci(a: PetitionAnalysis) -> list[int]:
    return sorted(r.annex_number for r in a.foreign_references if r.char_start != r.char_end)


# --------------------------------------------------------------------------- Madde 1
@pytest.mark.parametrize("paras,ekler", [
    (["Zarar bilirkişi raporuyla (EK-1) belirlenmiş, tanık beyanları (EK-2) da bunu doğrulamıştır."], [1, 2]),
    (["Fesih bildirimi (EK-1) ile sözleşme sona ermiş, kazanç kaybı mali müşavir raporunda (EK-2) hesaplanmış, "
      "talep ihtarnameyle (EK-3) bildirilmiştir."], [1, 2, 3]),
    (["Alacak bilirkişi raporundan (EK-1) anlaşılmakta, müzekkereyle (EK-2) istenen kayıtlar dosyaya girmiştir."], [1, 2]),
    (["Taşınmazın değeri keşif tutanağında (EK-1) gösterilmiş, mahkeme kararıyla (EK-2) kesinleşmiştir."], [1, 2]),
    (["Ödeme emri ihtarnamesinde (EK-1) açıkça yer almış, karşılık yazıyla (EK-2) reddedilmiştir."], [1, 2]),
    (["Kira sözleşmesinde (EK-1) ödeme günü yazılı olup faturasıyla (EK-2) ve dekontundan (EK-3) ödendiği anlaşılmaktadır."], [1, 2, 3]),
])
def test_belge_adi_hal_eki_parantezli_etiket_kendi_eki(paras, ekler):
    a = _an(paras)
    assert _nums(a) == ekler and a.foreign_references == [] and a.candidate_references == []


def test_kendi_etiket_numara_onerisi_dogru():
    a = _an(["Zarar keşif raporuyla (EK-4) belirlenmiş, tanık beyanıyla (EK-6) doğrulanmıştır."], onceki_son_ek_no=3)
    assert _nums(a) == [4, 6] and _oneri(a) == {6: 5} and a.foreign_references == []


@pytest.mark.parametrize("paras,yabanci,ekler", [
    (["Teslim ihtarnameyle (EK-1) bildirilmiş olup Bilirkişi raporunun Ek-2'sinde yer alan tablo hatalıdır."], [2], [1]),
    (["Zarar bilirkişi raporuyla (EK-1) belirlenmiştir.", "Raporu ekindeki Ek-3 tablosu da bunu doğrular."], [3], [1]),
    (["Hasar ekspertiz raporuyla (EK-1) saptanmış, raporundaki Ek-3'e göre onarım bedeli belirlenmiştir."], [3], [1]),
    (["Yüklenicinin edimi sözleşmesinde (EK-1) açık olup Sözleşme'nin Ek-2'sinde ayrıca düzenlenmiştir."], [2], [1]),
    (["Borç ihtarnameyle (EK-1) bildirilmiş, Protokol ekinde yer alan Ek-3 ise taraflarca imzalanmıştır."], [3], [1]),
    (["Davalının Ek-7 olarak sunduğu belge sahte olup bilirkişi raporuyla (EK-1) bu husus ispatlanmıştır."], [7], [1]),
    # Madde 1 yönelme hâlini (eski kalıp) serbest bırakmaz: "dilekçesine (Ek-3)" başka dilekçeyi gösterir
    (["Bilirkişi raporuyla (EK-1) belirlenmiş, cevap dilekçesine (Ek-3) verilen yanıt sunulmuştur."], [3], [1]),
])
def test_gercek_baska_belge_bicimleri_korunur(paras, yabanci, ekler):
    a = _an(paras)
    assert _yabanci(a) == yabanci and _nums(a) == ekler


def test_kendi_etiket_yardimcisi_yonelme_ve_tamlayani_dislar():
    f = pa._own_paren_label
    assert f("zarar bilirkişi raporuyla (") and f("raporunda (") and f("ihtarnameyle (") and f("kararıyla (")
    assert f("tanık beyanlarıyla (") and f("müzekkereden (") and f("tutanağında (")
    assert not f("raporuna (") and not f("raporunun (") and not f("dilekçemizde (") and not f("raporu ekinde (")
    assert not f("dilekçeyle (")   # dilekçe/layiha kendi ya da önceki dilekçe olabilir: eski kalıplarla değerlendirilir


# --------------------------------------------------------------------------- Madde 2
ONCEKI = ["Davalının Ek-4 olarak sunduğu belge sahtedir.", "Kira bedeli ödenmiştir (EK-6).", "Dekont (EK-7) sunulmuştur."]


def test_sorulan_atif_varken_numara_onerisi_uretilmez():
    a = _an(ONCEKI, onceki_son_ek_no=3)
    assert _nums(a) == [6, 7] and _yabanci(a) == [4]
    assert a.proposed_fix is None                                   # eski kod: 6->4, 7->5 (EK-4 bu dilekçenin eki çıkarsa yanlış)
    assert [i.type.value for i in a.issues] == ["skipped_number"]   # tutarlılık uyarısı kalır
    assert a.needs_numbering_confirmation


def test_hayir_cevabi_oneriyi_yeniden_hesaplar():
    a = _an(ONCEKI, onceki_son_ek_no=3)
    anahtar = pa.foreign_key(a, a.foreign_references[0])
    pa.refresh_numbering_fix(a, {anahtar})
    assert _oneri(a) == {6: 4, 7: 5}


def test_evet_cevabi_dogru_oneri():
    a0 = _an(ONCEKI, onceki_son_ek_no=3)
    anahtar = pa.foreign_key(a0, a0.foreign_references[0])
    a = _an(ONCEKI, onceki_son_ek_no=3, include_foreign={anahtar})
    assert _nums(a) == [4, 6, 7] and a.foreign_references == []
    assert _oneri(a) == {6: 5, 7: 6}


def test_n0_aralik_icinde_sorulan_atif():
    a = _an(["Davalının Ek-2 olarak sunduğu belge geçersizdir.", "Fatura (EK-1) ve makbuz (EK-3) ibraz edilmiştir."])
    assert _nums(a) == [1, 3] and _yabanci(a) == [2] and a.proposed_fix is None


def test_sorulan_atif_degisen_ekten_once_gecerse_oneri_yok():
    a = _an(["Davalının Ek-9 olarak sunduğu belge geçersizdir.", "Fatura (EK-3) ve makbuz (EK-5) ibraz edilmiştir."])
    assert _nums(a) == [3, 5] and _yabanci(a) == [9] and a.proposed_fix is None   # EK-9 evet denirse 9->1, 3->2 …


def test_sorulan_atif_sonda_ve_aralik_disinda_oneri_korunur():
    a = _an(["Fatura (EK-3) ve makbuz (EK-5) ibraz edilmiştir.", "Davalının Ek-9 olarak sunduğu belge geçersizdir."])
    assert _yabanci(a) == [9] and _oneri(a) == {3: 1, 5: 2}


def test_onceki_dilekce_numarasi_oneriyi_engellemez():
    # <=N atıf (önceki dilekçenin eki) bu serinin dışında: P1 önerisi bozulmaz
    a = _an(["Önceki dilekçemizde sunulan ihtarname (EK-3) bu dilekçeyle ilgili değildir.",
             "Yeni dekont (EK-4) ve makbuz (EK-6) sunulmuştur."], onceki_son_ek_no=3)
    assert _yabanci(a) == [3] and _oneri(a) == {6: 5}


def test_aday_atif_oneriyi_engeller_cevapla_acilir():
    a = _an(["Kira bedeli ödenmiştir (EK-6).", "Dekont EK_4 ile ispatlanmıştır."], onceki_son_ek_no=3)
    assert _nums(a) == [6] and [r.annex_number for r in a.candidate_references] == [4]
    assert a.proposed_fix is None
    pa.refresh_numbering_fix(a, {pa.candidate_key(a, a.candidate_references[0])})
    assert _oneri(a) == {6: 4}


def test_etiket_ailesi_adayi_oneriyi_engellemez():
    a = _an(["Kira bedeli ödenmiştir (EK-6).", "Delil niteliği Exhibit C-1 ile kanıtlanmıştır."], onceki_son_ek_no=3)
    assert _oneri(a) == {6: 4}


def _ctl(tmp_path: Path, paras=ONCEKI, n: int = 3) -> EkleController:
    pet = dk.write_docx(paras, tmp_path / "d.docx")
    ctl = EkleController(use_llm=False, ocr=False)
    ctl.petition, ctl.client_folder, ctl.output_dir = pet, klasor_yaz(tmp_path), tmp_path / "cikti"
    ctl.onceki_son_ek_no = n
    ctl.analyze_petition()
    return ctl


def test_denetleyici_hayir_cevabi_oneriyi_acar(tmp_path):
    ctl = _ctl(tmp_path)
    assert ctl.original_analysis.proposed_fix is None
    q = ctl.numbering_question()
    assert q is not None and q["mapping"] == {} and q["can_apply"] is False   # cevapsız: düzeltme uygulanamaz
    ctl.apply_foreign_answer(set())                                           # "bu dilekçenin eki değil"
    assert _oneri(ctl.original_analysis) == {6: 4, 7: 5}
    assert ctl.numbering_question()["mapping"] == {6: 4, 7: 5}
    ctl.yeniden_degerlendir()                                                  # yeniden analiz cevabı unutmaz
    assert _oneri(ctl.original_analysis) == {6: 4, 7: 5}


def test_denetleyici_evet_cevabi_dogru_oneri(tmp_path):
    ctl = _ctl(tmp_path)
    anahtar = tuple(pa.foreign_key(ctl.original_analysis, ctl.original_analysis.foreign_references[0]))
    ctl.apply_foreign_answer({anahtar})
    a = ctl.original_analysis
    assert _nums(a) == [4, 6, 7] and _oneri(a) == {6: 5, 7: 6}


def test_denetleyici_aday_hayir_cevabi(tmp_path):
    ctl = _ctl(tmp_path, ["Kira bedeli ödenmiştir (EK-6).", "Dekont EK_4 ile ispatlanmıştır."])
    assert ctl.original_analysis.proposed_fix is None and ctl.candidate_question() is not None
    ctl.apply_candidate_answer(set())
    assert _oneri(ctl.original_analysis) == {6: 4}


def test_cevaplar_oturum_durumunda_saklanir(tmp_path):
    ctl = _ctl(tmp_path)
    ctl.apply_foreign_answer(set())
    oturum = CaseSession()
    oturum.engine = ctl
    durum = oturum.to_state()
    assert durum.cevaplanan_atiflar == [(0, 0)]
    yeni = CaseSession()
    yeni.restore_state(durum)
    assert yeni.engine.cevaplanan_atiflar == {(0, 0)}


def test_dis_karar_bos_cevap_hayir_sayilir(tmp_path):
    pet = dk.write_docx(ONCEKI, tmp_path / "d.docx")
    oturum = CaseSession()
    oturum.engine.use_llm = False
    oturum.engine.ocr = False
    oturum.open_case(pet, klasor_yaz(tmp_path), tmp_path / "cikti")
    oturum.engine.onceki_son_ek_no = 3
    oturum.analyze()
    assert oturum.engine.original_analysis.proposed_fix is None
    sonuc = oturum._dilekce_kararlari([ExternalDecision(
        kind=ExternalDecisionKind.FOREIGN_ANSWER, foreign_keys=[], rationale="hayır")])
    assert sonuc[0].ok
    assert _oneri(oturum.engine.original_analysis) == {6: 4, 7: 5}


# --------------------------------------------------------------------------- Madde 3
def test_parantezli_cubuk_numara_listesi_n3():
    a = _an(["Dekont EK (4) ve (5) ile makbuz EK (8) sunulmuştur."], onceki_son_ek_no=3)
    assert _nums(a) == [4, 5, 8] and a.candidate_references == []
    assert [i.annex_numbers for i in a.issues] == [[6, 7]] and _oneri(a) == {8: 6}


def test_parantezli_liste_kesme_ve_ve():
    a = _an(["Makbuzlar EK (1), (2) ve (3) ile sunulmuş, dekont EK (5) ile ispatlanmıştır."])
    assert _nums(a) == [1, 2, 3, 5] and _oneri(a) == {5: 4}


def test_parantezli_numara_birim_gelirse_atif_degil():
    a = _an(["Dekont EK (1) ve (2) adet nüsha olarak verilmiştir."])
    assert _nums(a) == [1]


def test_parantezli_liste_word_duzeltme_araliklari(tmp_path):
    kaynak, cikti = tmp_path / "d.docx", tmp_path / "out.docx"
    metin = "Dekont EK (3) ve (4) ile makbuz EK (6) sunulmuştur."
    dk.write_docx(["Giriş cümlesi.", metin], kaynak)
    a = pa.analyze_petition(kaynak, use_llm=False, ocr_quotes=False)
    assert _nums(a) == [3, 4, 6] and _oneri(a) == {3: 1, 4: 2, 6: 3}
    ham = {r.annex_number: (r.char_start, r.char_end, r.raw_text) for x in a.annexes for r in x.references}
    assert metin[ham[4][0]:ham[4][1]] == ham[4][2] == "(4)"         # (4)'ün aralığı yalnız "(4)"
    du.apply_numbering_fix(kaynak, a, a.proposed_fix, cikti)
    assert [p.text for p in Document(str(cikti)).paragraphs] == [
        "Giriş cümlesi.", "Dekont EK (1) ve (2) ile makbuz EK (3) sunulmuştur."]
    b = pa.analyze_petition(cikti, use_llm=False, ocr_quotes=False)
    assert _nums(b) == [1, 2, 3] and not b.issues and b.proposed_fix is None


# --------------------------------------------------------------------------- Madde 4
def test_satir_ici_ek_listesi_etiket_numaralari():
    a = _an(["Ekler: EK-4 Dekont, EK-6 Fatura"])
    assert _nums(a) == [4, 6]
    assert sorted(x.title.lower() for x in a.annexes) == ["dekont", "fatura"]
    assert {x.annex_number: x.title.lower() for x in a.annexes} == {4: "dekont", 6: "fatura"}
    assert _oneri(a) == {4: 1, 6: 2}      # paragraf biçimli "EK-4: Dekont" listesiyle aynı davranış


def test_satir_ici_liste_paragraf_listesiyle_ayni_sonuc():
    inline = _an(["Ekler: EK-1 Kira sözleşmesi, EK-3 İhtarname, EK-4 Dekont"])
    paragraf = _an(["Ekler:", "EK-1: Kira sözleşmesi", "EK-3: İhtarname", "EK-4: Dekont"])
    assert _nums(inline) == _nums(paragraf) == [1, 3, 4]
    assert _oneri(inline) == _oneri(paragraf) == {3: 2, 4: 3}


def test_satir_ici_liste_etiketsiz_madde_sira_numarasi_alir():
    assert _nums(_an(["Ekler: Dekont, Fatura"])) == [1, 2]


def test_satir_ici_liste_rakam_araligi_word_duzeltmesi(tmp_path):
    kaynak, cikti = tmp_path / "d.docx", tmp_path / "out.docx"
    dk.write_docx(["Ödeme dekontla (EK-4) ve faturayla (EK-6) ispatlanmıştır.", "Ekler: EK-4 Dekont, EK-6 Fatura"], kaynak)
    a = pa.analyze_petition(kaynak, use_llm=False, ocr_quotes=False)
    assert _nums(a) == [4, 6] and _oneri(a) == {4: 1, 6: 2}
    liste = [r for x in a.annexes for r in x.references if r.kind == ReferenceKind.EVIDENCE_LIST]
    assert sorted(r.raw_text for r in liste) == ["4", "6"]          # yalnız rakam aralığı yeniden yazılır
    du.apply_numbering_fix(kaynak, a, a.proposed_fix, cikti)
    assert [p.text for p in Document(str(cikti)).paragraphs] == [
        "Ödeme dekontla (EK-1) ve faturayla (EK-2) ispatlanmıştır.", "Ekler: EK-1 Dekont, EK-2 Fatura"]
