"""Dilekçe biçimli (icra/mahkemeye hitaplı + vekil imzalı) başka belge kuralı testleri (YAPAY veri, kodla üretilmiş).

Kural: kullanıcının seçtiği dilekçeden BAŞKA "dilekçe biçimli" bir belge yalnız sözcük/tür benzerliğiyle hiçbir eke
eşleşmemeli, Açıkta Kalan Belgeler'e düşmeli. İstisnalar: (a) ek başlığı/atıf cümlesi dilekçe/talep/başvuru/beyan/
cevap anıyorsa, (b) dosya adı ekin numarasını taşıyorsa. Yanlış pozitifler (karar, ihtarname, e-posta, müzekkere)
dilekçe sayılmaz ve eskisi gibi eşleşir. Ollama kullanılmaz; gerçek kişi/kurum/esas no YOKTUR.
Not: işlev içe aktarmaları testlerin içindedir; kural yazılmadan dosya toptan düşmesin.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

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


def _doc(name, text, doc_type="", ft=FileType.PDF, title=None):
    d = ClientDocument(path=Path(name), original_name=name, file_type=ft, sha256=name, size_bytes=1,
                       page_count=1, pages=[PageText(page_index=0, text=text)])
    d.segments = [DocumentSegment(document_id=d.id, source_file=name, page_start=0, page_end=0, doc_type=doc_type,
                                  title=title or text.splitlines()[0])]
    return d


def _analysis(*annexes):
    return PetitionAnalysis(source_path=Path("dilekce.docx"), file_type=FileType.DOCX, full_text="",
                            annexes=list(annexes))


def _atama(rapor, docs):
    adlar = {d.id: d.original_name for d in docs}
    sonuc: dict[int, list[str]] = {}
    for m in rapor.matches:
        sonuc.setdefault(m.annex_number, []).append(adlar[m.document_id])
    return sonuc


def _acik(rapor, docs):
    adlar = {d.id: d.original_name for d in docs}
    return sorted(adlar[u.document_id] for u in rapor.unmatched_documents)


# --- sentetik metinler -------------------------------------------------------------------------------------------
TALEP = (
    "ANKARA 9. İCRA MÜDÜRLÜĞÜNE\n"
    "DOSYA NO : 2026/1234 Esas\n"
    "TALEP EDEN (ALACAKLI) : Zorvan Ticaret A.Ş.\n"
    "BORÇLU : Nehir Yapı Ltd. Şti.\n"
    "KONU : Borçlunun banka hesapları ve taşınmazları hakkında müzekkere yazılması talebidir.\n"
    "AÇIKLAMALAR : Borçlunun tapu müzekkerelerinden taşınmazının bulunduğu görülecektir. Bu nedenle ilgili "
    "kurumlara müzekkere yazılmasını talep ediyoruz. Bankalara müzekkere yazılması ve müzekkere cevaplarının "
    "dosyaya alınması hususunda gereğini saygılarımızla arz ve talep ederiz. 01.12.2026\n"
    "Talep Eden Vekili\nAv. Deniz Örnek"
)
CEVAP = (
    "ANKARA 3. ASLİYE HUKUK MAHKEMESİ'NE\n"
    "ESAS NO : 2026/55\n"
    "DAVALI : Nehir Yapı Ltd. Şti.\n"
    "KONU : Cevap dilekçesidir.\n"
    "AÇIKLAMALAR : Davacının iddiaları yerinde değildir. Davanın reddini talep ederiz. 05.11.2026\n"
    "Davalı Vekili\nAv. Selin Yıldız"
)
KARAR = (
    "T.C. ANKARA 3. ASLİYE HUKUK MAHKEMESİ\nARA KARAR\nESAS NO : 2026/55\n"
    "DAVACI : Zorvan Ticaret A.Ş.\nDAVACI VEKİLİ : Av. Deniz Örnek\n"
    "DAVALI : Nehir Yapı Ltd. Şti.\nDAVALI VEKİLİ : Av. Selin Yıldız\n"
    "Tensip zaptı: Dosya incelendi, tarafların tebligatı yapılsın, ön inceleme duruşması 10.01.2027 saat 10:00."
)
IHTAR = (
    "ANKARA 12. NOTERLİĞİ\nİHTARNAME\nMUHATAP : Nehir Yapı Ltd. Şti.\n"
    "İHTAR EDEN : Zorvan Ticaret A.Ş. VEKİLİ Av. Deniz Örnek\n"
    "Yevmiye No: 4321. Borcunuzu ödemeniz için işbu ihtarname tarafınıza gönderilmiştir. 15.09.2026"
)
EPOSTA = (
    "Konu: Sözleşme taslağı hakkında\nKimden: avukat@ornek.test\nKime: musteri@ornek.test\n"
    "Sayın müvekkilimiz, sözleşme taslağını inceledik; değişiklik önerilerimizi ekte iletiyoruz.\n"
    "Saygılarımızla,\nAv. Deniz Örnek"
)
MUZEKKERE = (
    "ANKARA 9. İCRA MÜDÜRLÜĞÜ\nSayı : 2026/1234 Esas\nKonu : Müzekkere\n"
    "TAPU MÜDÜRLÜĞÜNE\nAnkara\n"
    "Dosyamız borçlusu Nehir Yapı Ltd. Şti.'nin adına kayıtlı taşınmazların kayıt örneklerinin müzekkere "
    "cevabı olarak gönderilmesi rica olunur. 03.12.2026\nİcra Müdürü\nMehmet Kaya"
)
MUZEKKERE_TUR = "Müzekkere"


# --- birim: dilekce_bicimli --------------------------------------------------------------------------------------
def test_birim_dilekce_bicimli_dogru_pozitifler():
    from src.ai_local.matcher import dilekce_bicimli
    assert dilekce_bicimli(TALEP) is True
    assert dilekce_bicimli(CEVAP) is True
    assert dilekce_bicimli("İSTANBUL 4. İCRA DAİRESİ'NE\nİtiraz...\nAlacaklı Vekili\nAv. Ali Veli") is True
    assert dilekce_bicimli("ANKARA CUMHURİYET BAŞSAVCILIĞI'NA\nŞikayetçi Vekili\nAv. Ali Veli") is True


def test_birim_dilekce_bicimli_yanlis_pozitifler():
    from src.ai_local.matcher import dilekce_bicimli
    assert dilekce_bicimli(KARAR) is False          # vekil satırı var, mercie hitap yok
    assert dilekce_bicimli(IHTAR) is False          # vekil var, hitap yok
    assert dilekce_bicimli(EPOSTA) is False         # imza var, hitap yok
    assert dilekce_bicimli(MUZEKKERE) is False      # hitap var (TAPU MÜDÜRLÜĞÜNE), vekil imzası yok
    assert dilekce_bicimli("") is False


def test_birim_dilekce_bicimli_ikisi_birlikte_gerekir():
    from src.ai_local.matcher import dilekce_bicimli
    yalniz_hitap = "ANKARA 9. İCRA MÜDÜRLÜĞÜNE\nTalebimizdir.\nAlacaklı Şirket Yetkilisi"
    yalniz_vekil = "Bir açıklama metni.\nDavacı Vekili\nAv. Ali Veli"
    assert dilekce_bicimli(yalniz_hitap) is False
    assert dilekce_bicimli(yalniz_vekil) is False


def test_birim_dilekce_bicimli_nbsp_ve_buyuk_kucuk_harf():
    from src.ai_local.matcher import dilekce_bicimli
    metin = TALEP.replace(" ", "\u00a0").replace("İCRA MÜDÜRLÜĞÜNE", "icra müdürlüğüne")
    assert dilekce_bicimli(metin) is True


# --- birim: ek_dilekce_anar --------------------------------------------------------------------------------------
@pytest.mark.parametrize("baslik", [
    "İcra Müdürlüğüne verdiğimiz 01.12.2026 tarihli talep dilekçemiz",
    "Cevap dilekçesi",
    "Mahkemeye sunulan itiraz dilekçesi",
    "Savcılığa verilen şikâyet dilekçesi",
    "İcra dairesine yaptığımız başvurumuz",
    "Davalının beyan dilekçesi",
])
def test_birim_ek_dilekce_anar_pozitif(baslik):
    from src.ai_local.matcher import ek_dilekce_anar
    assert ek_dilekce_anar(PetitionAnnex(annex_number=5, title=baslik)) is True


def test_birim_ek_dilekce_anar_atif_cumlesi_baglami():
    from src.ai_local.matcher import ek_dilekce_anar
    from src.models.schemas import AnnexReference, ReferenceKind
    ref = AnnexReference(kind=ReferenceKind.INLINE_TAG, raw_text="(Ek-2)", annex_number=2, paragraph_index=3,
                         char_start=10, char_end=16,
                         context="Borçluya yaptığımız (Ek-2) başvurumuz cevapsız kalmıştır.")
    a = PetitionAnnex(annex_number=2, title="Belge", references=[ref])
    assert ek_dilekce_anar(a) is True


@pytest.mark.parametrize("baslik", [
    "Tüm müzekkereler",
    "Kira Sözleşmesi",
    "Banka Dekontu",
    "Noter İhtarnamesi",
    "Mahkeme ara kararı",
    "E-posta yazışmaları",
])
def test_birim_ek_dilekce_anar_negatif(baslik):
    from src.ai_local.matcher import ek_dilekce_anar
    assert ek_dilekce_anar(PetitionAnnex(annex_number=3, title=baslik)) is False


# --- uçtan uca ---------------------------------------------------------------------------------------------------
def _muzekkere_belgesi():
    return _doc("tapu_yazisi.pdf", MUZEKKERE, doc_type=MUZEKKERE_TUR)


def test_1_ilgisiz_talep_acikta_kalir_muzekkere_ek2ye_gider():
    """Gerçek hatanın kopyası: talep metni 'müzekkere' sözcüğü yüzünden Müzekkere türü sayılıp Ek-2'ye giriyordu."""
    talep = _doc("icra_talep_2026.pdf", TALEP, doc_type=MUZEKKERE_TUR)
    muz = _muzekkere_belgesi()
    docs = [talep, muz]
    a1 = PetitionAnnex(annex_number=1, title="Kira Sözleşmesi")
    a2 = PetitionAnnex(annex_number=2, title="Tüm müzekkereler")
    kira = _doc("kira.pdf", "KİRA SÖZLEŞMESİ\nKiraya veren ve kiracı arasında 01.02.2010 tarihinde yapılmıştır",
                doc_type="Sözleşme")
    docs.append(kira)
    rapor = mt.match_annexes(_analysis(a1, a2), docs, threshold=60.0, use_llm=False)
    atama = _atama(rapor, docs)
    assert atama.get(2) == ["tapu_yazisi.pdf"]
    assert atama.get(1) == ["kira.pdf"]
    assert "icra_talep_2026.pdf" not in [n for v in atama.values() for n in v]
    assert _acik(rapor, docs) == ["icra_talep_2026.pdf"]


def test_1b_talep_tur_etiketi_bos_olsa_da_acikta_kalir():
    """Tür etiketi (doc_type) yokken de, yalnız metindeki sözcük benzerliğiyle ekin başlığına eşleşmemeli."""
    talep = _doc("icra_talep_2026.pdf", TALEP)
    muz = _muzekkere_belgesi()
    docs = [talep, muz]
    rapor = mt.match_annexes(_analysis(PetitionAnnex(annex_number=2, title="Tüm müzekkereler")), docs,
                             threshold=60.0, use_llm=False)
    assert _atama(rapor, docs).get(2) == ["tapu_yazisi.pdf"]
    assert _acik(rapor, docs) == ["icra_talep_2026.pdf"]


def test_2_istisna_a_ek_basligi_talep_dilekcesini_anar():
    talep = _doc("icra_talep_2026.pdf", TALEP, doc_type="Dilekçe", title="TALEP DİLEKÇESİ")
    a5 = PetitionAnnex(annex_number=5,
                       title="İcra Müdürlüğüne verdiğimiz 01.12.2026 tarihli talep dilekçemiz")
    rapor = mt.match_annexes(_analysis(a5), [talep], threshold=60.0, use_llm=False)
    assert _atama(rapor, [talep]).get(5) == ["icra_talep_2026.pdf"]
    assert not rapor.unmatched_documents


def test_3_istisna_b_dosya_adi_ek_numarasini_tasir_udf():
    talep = _doc("EK-5 talep.udf", TALEP, ft=FileType.UDF)
    a5 = PetitionAnnex(annex_number=5, title="Borçlu hakkında yapılan işlemler")
    rapor = mt.match_annexes(_analysis(a5), [talep], threshold=60.0, use_llm=False)
    assert _atama(rapor, [talep]).get(5) == ["EK-5 talep.udf"]
    assert not rapor.unmatched_documents


def test_3b_istisna_b_dosya_adi_ek_numarasini_tasir_docx():
    talep = _doc("Ek-5.docx", TALEP, ft=FileType.DOCX)
    a5 = PetitionAnnex(annex_number=5, title="Borçlu hakkında yapılan işlemler")
    rapor = mt.match_annexes(_analysis(a5), [talep], threshold=60.0, use_llm=False)
    assert _atama(rapor, [talep]).get(5) == ["Ek-5.docx"]
    assert not rapor.unmatched_documents


def test_3c_dosya_adi_baska_ek_numarasi_tasiyorsa_istisna_isletilmez():
    """Dosya adı Ek-7 diyor, dilekçedeki Ek-5 başlığı dilekçeyi anmıyor: talep Ek-5'e girmemeli."""
    talep = _doc("EK-7 talep.udf", TALEP, ft=FileType.UDF)
    a5 = PetitionAnnex(annex_number=5, title="Tüm müzekkereler")
    rapor = mt.match_annexes(_analysis(a5), [talep], threshold=60.0, use_llm=False)
    assert 5 not in _atama(rapor, [talep])
    assert _acik(rapor, [talep]) == ["EK-7 talep.udf"]


def test_4_cevap_ek3e_ilgisiz_talep_acikta():
    cevap = _doc("cevap.pdf", CEVAP, doc_type="Dilekçe", title="CEVAP DİLEKÇESİ")
    talep = _doc("icra_talep_2026.pdf", TALEP, doc_type="Dilekçe")
    docs = [cevap, talep]
    rapor = mt.match_annexes(_analysis(PetitionAnnex(annex_number=3, title="Cevap dilekçesi")), docs,
                             threshold=60.0, use_llm=False)
    assert _atama(rapor, docs).get(3) == ["cevap.pdf"]
    assert _acik(rapor, docs) == ["icra_talep_2026.pdf"]


def test_5_mahkeme_karari_dilekce_sayilmaz_eskisi_gibi_eslesir():
    karar = _doc("karar.pdf", KARAR, doc_type="Karar")
    talep = _doc("icra_talep_2026.pdf", TALEP)
    docs = [karar, talep]
    rapor = mt.match_annexes(_analysis(PetitionAnnex(annex_number=1, title="Mahkeme ara kararı")), docs,
                             threshold=60.0, use_llm=False)
    assert _atama(rapor, docs).get(1) == ["karar.pdf"]


def test_6_noter_ihtarnamesi_dilekce_sayilmaz_eskisi_gibi_eslesir():
    ihtar = _doc("ihtar.pdf", IHTAR, doc_type="İhtarname")
    talep = _doc("icra_talep_2026.pdf", TALEP)
    docs = [ihtar, talep]
    rapor = mt.match_annexes(_analysis(PetitionAnnex(annex_number=1, title="Noter İhtarnamesi")), docs,
                             threshold=60.0, use_llm=False)
    assert _atama(rapor, docs).get(1) == ["ihtar.pdf"]


def test_7_eposta_dilekce_sayilmaz_eskisi_gibi_eslesir():
    eposta = _doc("yazisma.pdf", EPOSTA, title="E-posta yazışması: sözleşme taslağı")
    talep = _doc("icra_talep_2026.pdf", TALEP)
    docs = [eposta, talep]
    rapor = mt.match_annexes(_analysis(PetitionAnnex(annex_number=1, title="E-posta yazışması")), docs,
                             threshold=60.0, use_llm=False)
    assert _atama(rapor, docs).get(1) == ["yazisma.pdf"]


def test_8_icra_muzekkeresi_dilekce_sayilmaz_eskisi_gibi_eslesir():
    muz = _muzekkere_belgesi()
    docs = [muz]
    rapor = mt.match_annexes(_analysis(PetitionAnnex(annex_number=2, title="Tapu müzekkeresi")), docs,
                             threshold=60.0, use_llm=False)
    assert _atama(rapor, docs).get(2) == ["tapu_yazisi.pdf"]
    assert not rapor.unmatched_documents


def test_9_secilen_dilekcenin_kendisi_listeden_cikarilir_kural_karismaz(tmp_path):
    """Mevcut davranış (EkleController._dilekce_haric): seçilen dilekçe ek listesine girmez; başka talep kalır."""
    from src.ui.controller import EkleController
    dilekce = tmp_path / "ana_dilekce.docx"
    dilekce.write_text("x", encoding="utf-8")
    kendisi = _doc("ana_dilekce.docx", TALEP, ft=FileType.DOCX)
    kendisi.path = dilekce
    baska = _doc("icra_talep_2026.pdf", TALEP)
    baska.path = tmp_path / "icra_talep_2026.pdf"
    kalan = EkleController._dilekce_haric(SimpleNamespace(petition=dilekce), [kendisi, baska])
    assert [d.original_name for d in kalan] == ["icra_talep_2026.pdf"]
    # kalan belge kural gereği eke girmez, açıkta kalır; seçilen dilekçe hiçbir yerde görünmez
    rapor = mt.match_annexes(_analysis(PetitionAnnex(annex_number=2, title="Tüm müzekkereler")), kalan,
                             threshold=60.0, use_llm=False)
    assert _acik(rapor, kalan) == ["icra_talep_2026.pdf"]
    assert "ana_dilekce.docx" not in _acik(rapor, kalan)
