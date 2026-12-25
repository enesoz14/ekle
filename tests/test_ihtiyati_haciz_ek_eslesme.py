"""Eşleştirme hatalarının YAPAY yeniden üretimi: ihtiyati haciz başvurusu.

Sınanan hatalar: (1) başka bir talep dilekçesinin müzekkere ekine girmesi, (2) tapu müdürlüğüne yazılan müzekkerenin
"Tapu" sanılması, (3) uzun raporun kapak ve tekrarlanan antet yüzünden bölünmesi, (4) nötr dosya adlarında
kararın açıkta kalması.
Metinler kodla üretilmiştir; gerçek kişi/kurum/esas no YOKTUR. Ollama kullanılmaz.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from src.ai_local import document_splitter as ds
from src.ai_local import matcher as mt
from src.ai_local import ollama_client
from src.models.schemas import ClientDocument, FileType, PageText, PetitionAnalysis, PetitionAnnex


@pytest.fixture(autouse=True)
def _no_ollama(monkeypatch):
    monkeypatch.setattr(ollama_client, "is_available", lambda *a, **k: False)


ESAS_ICRA = "2026/90001"

KARAR = [
    "T.C.\nKarşıyaka Adli Yargı -\nAdalet Komisyonu Bşk\n21/11/2026\nAidiyeti cihetiyle 9.\nİcra Dairelerine sunulmuştur\n"
    "5. ASLİYE TİCARET MAHKEMESİ\n(DENİZCİLİK İHTİSAS MAHKEMESİ SIFATIYLA)\nDEĞİŞİK İŞ KARAR\n"
    "ESAS NO : 2026/321 D.İş\nKARAR NO : 2026/318\nTALEP EDEN : ORNEK DENIZCILIK S.A.\n"
    "VEKİLİ : Av. Deniz Örnek\nKARŞI TARAF : DEMO KIMYA SANAYI ANONIM SIRKETI\nTALEP : İhtiyati Haciz\n"
    "TALEP TARİHİ : 17/11/2026\nKARAR TARİHİ : 18/11/2026\n"
    "İhtiyati haciz talep eden vekili tarafından ibraz edilen dilekçe ve ekleri incelendi.\nGEREĞİ DÜŞÜNÜLDÜ:\n"
    "Talep eden vekili dilekçesinde; müvekkilinin alacağının vadesinin geldiğini, rehinle temin edilmediğini "
    "belirterek ihtiyati haciz kararı verilmesini talep etmiştir.",
    "Dosya kapsamı incelendiğinde alacağın varlığı ve miktarı yaklaşık ispat ölçüsünde gösterilmiştir. "
    "Talebin kabulüne, 9.812.400,00 TL alacak için karşı tarafın taşınır ve taşınmaz mallarıyla üçüncü kişilerdeki "
    "hak ve alacaklarının ihtiyaten haczine, teminat yatırılmasına karar verilmiştir.",
    "HÜKÜM: Yukarıda açıklanan gerekçe ile talebin KABULÜNE, karar kesin olarak verildi. 18/11/2026\n"
    "Katip 111111 e-imzalıdır\nHakim 222222 e-imzalıdır",
]

MUZEKKERE = [
    f"T.C.\nKARŞIYAKA 19/11/2026\n9.İCRA DAİRESİ\n{ESAS_ICRA} ESAS\nTAPU VE KADASTRO GENEL MÜDÜRLÜĞÜ\n"
    "ALACAKLI : ORNEK DENIZCILIK S.A.\nBORÇLU : DEMO KIMYA SANAYI ANONIM SIRKETI\nBORÇ MİKTARI : 9.812.400,00 TL\n"
    "ŞERH TİPİ : İhtiyati Haciz\nYukarıda bilgileri yazılı borçlunun adına kayıtlı taşınmazlar üzerine ihtiyati haciz "
    "kararı gereğince haciz şerhinin eklenmesi rica olunur.\nİcra Dairesi Müdür Yardımcısı",
    f"T.C.\n9.İCRA DAİRESİ\n{ESAS_ICRA} ESAS\nUYAP-TNB PLAKA SORGU\nBorçlu adına kayıtlı araçlar üzerine "
    "haciz ve satış mahrumiyeti eklenmiştir.\nİcra Dairesi Müdür Yardımcısı",
    f"T.C.\n9.İCRA DAİRESİ\n{ESAS_ICRA} ESAS\nORNEK KATILIM BANKASI A.Ş. GENEL MÜDÜRLÜĞÜNE\n89/1 HACİZ İHBARNAMESİ\n"
    "Borçlunun bankanızdaki hak ve alacaklarının haczedildiğini bildiririz. Gereğinin yapılması rica olunur.\n"
    "İcra Dairesi Müdür Yardımcısı",
]

TENSIP = [
    f"T.C.\nKARŞIYAKA\n9. İCRA DAİRESİ\n{ESAS_ICRA} ESAS\nKARAR TENSİP TUTANAĞI\nTalebi ve dosya incelendi.\n"
    "Karar: İİK Madde 16 gereği taşkın haczi değerlendirme yetkisi İcra Mahkemesi'ne aittir. Bankalara müzekkere "
    "yazılmasına, talebin şimdilik reddine karar verildi. 01/12/2026\nİcra Müdürü"
]

TALEP_UDF = [
    "Ö R N E K\nKARŞIYAKA 9. İCRA DAİRESİ'NE\n"
    f"DOSYA NO : {ESAS_ICRA} Esas\nBORÇLU (TALEP EDEN) : DEMO KIMYA SANAYI ANONIM SIRKETI\n"
    "KONU : Taşkın hacizlerin kaldırılması talebimizdir.\n"
    "AÇIKLAMALAR : İhtiyati haciz kararı gereğince tapu, banka ve araçlar üzerine müzekkere yazılmıştır. "
    "Haciz ihbarnameleri ve tapu müzekkereleri ile alacaktan fazla haciz konulmuştur.",
    "Bu nedenle taşkın hacizlerin kaldırılmasına karar verilmesini saygılarımızla arz ve talep ederiz. 28/11/2026\n"
    "Borçlu Vekili\nAv. Selin Yıldız",
]

VEKALET = [
    "VEKALETNAME\nAşağıda imzası bulunan DEMO KIMYA SANAYI ANONIM SIRKETI adına, avukatlarımız Av. Selin Yıldız "
    "kendisine dava açma, takip etme yetkisi verilmiştir. Yevmiye No 4567.\nNOTER",
    "Bu vekaletname noter huzurunda düzenlenmiştir. Harç makbuzu ektedir.",
    "Tasdik şerhi.",
]

ANTET = ["GAYRİMENKUL\nDEĞERLEME\n& DANIŞMANLIK HİZMETLERİ A.Ş.",
         "A inni\nd\n& DANIŞMANLIK HİZMETLERİ A.Ş.",
         "GAYRİMENKUL\ni DEGERLEME\nA, DANIŞMANLIK HİZMETLERİ A.Ş.",
         "Pe DEĞERLEME\n44, GAYRİMENKUL\n& DANIŞMANLIK HİZMETLERİ A.Ş."]
ALT = ("0 (216) 000 00 00 Örnek Mah. Deneme Sokak\nBu belge 5070 sayılı Elektronik İmza Kanunu çerçevesinde mobil "
       "olarak imzalanmıştır.\nBelge içeriğinin doğruluğunu ilgili firmadan teyit edebilirsiniz.")


def _rapor() -> list[str]:
    kapak = ("DEĞERLEME RAPORU\nDEMO KIMYA SANAYI ANONIM SIRKETI\nKARŞIYAKA, 101 VE 102 NOLU PARSELLER ÜZERİNDEKİ\n"
             "FABRİKANIN BİR BÜTÜN HALDE SATIŞ DEĞERİNİN TESPİTİ\nKARŞIYAKA / İZMİR\nRAPOR NO: ÖZEL-2026-00999")
    ilk = ("1\nDEĞERLEME RAPORU\nDEĞERLEMEYİ TALEP EDEN : DEMO KIMYA SANAYI ANONIM SIRKETI\n"
           "DEĞERLEMESİ YAPILAN GAYRİMENKULÜN ADRESİ : İzmir İli, Karşıyaka İlçesi, 101 ve 102 Nolu Parseller.\n"
           "RAPOR TARİHİ : 01.12.2026\nKONTROL EDEN UZMAN : Ali Veli\nONAYLAYAN UZMAN : Ayşe Yılmaz")
    govde = [f"{n}\nRaporun {n}. bölümünde taşınmazın konumu, imar durumu, yapı özellikleri ve emsal analizi "
             "ayrıntılı olarak incelenmiş olup değerlemede pazar yaklaşımı esas alınmıştır. Emsal taşınmazların "
             "metrekare birim değerleri karşılaştırılmış, şerefiye ve düzeltme oranları uygulanmıştır."
             for n in range(2, 7)]
    ekler = []
    for k in range(10):
        ekler.append(f"{ANTET[k % len(ANTET)]}\nTapu kayıt örneği eki {k + 1}\n{ALT}")
    ayrac1 = "46\nYAPI RUHSAT VE YAPI KULLANMA İZİN BELGELERİ"
    ayrac2 = "68\nTAPU KAYIT BELGELERİ"
    return [kapak, ilk] + govde + ekler[:4] + [ayrac1] + ekler[4:7] + [ayrac2] + ekler[7:]


def _doc(name: str, pages: list[str], ft: FileType = FileType.PDF) -> ClientDocument:
    return ClientDocument(path=Path(name), original_name=name, file_type=ft, sha256=name, size_bytes=1,
                          page_count=len(pages),
                          pages=[PageText(page_index=i, text=t) for i, t in enumerate(pages)])


def _analysis() -> PetitionAnalysis:
    return PetitionAnalysis(source_path=Path("BASVURU.udf"), file_type=FileType.UDF, full_text="", annexes=[
        PetitionAnnex(annex_number=1, title="İhtiyati haciz kararı"),
        PetitionAnnex(annex_number=2, title="Tüm müzekkereler"),
        PetitionAnnex(annex_number=3, title="Değerleme Raporu"),
        PetitionAnnex(annex_number=4, title="Tensip Zaptı"),
    ])


ADLAR = {
    "gercek": {"karar": "EK-1.pdf", "muz": "EK-2.pdf", "rapor": "Ek- 3.pdf", "tensip": "EK-4.pdf"},
    "notr": {"karar": "tarama_0412.pdf", "muz": "tarama_0415.pdf", "rapor": "rapor_son.pdf",
             "tensip": "uyap_indirilen.pdf"},
}


@pytest.mark.parametrize("bicim", ["gercek", "notr"])
def test_env14_dort_ek_dogru_talep_ve_vekaletname_acikta(bicim):
    ad = ADLAR[bicim]
    docs = [
        _doc("HACIZLERIN KALDIRILMASI TALEBI.udf", TALEP_UDF, FileType.UDF),
        _doc(ad["rapor"], _rapor()),
        _doc(ad["karar"], KARAR),
        _doc(ad["muz"], MUZEKKERE),
        _doc(ad["tensip"], TENSIP),
        _doc("Vekaletname.pdf", VEKALET),
    ]
    rapor = mt.match_annexes(_analysis(), docs, threshold=60.0, use_llm=False)
    adlar = {d.id: d.original_name for d in docs}
    atama: dict[int, list[str]] = {}
    for m in rapor.matches:
        atama.setdefault(m.annex_number, []).append(adlar[m.document_id])
    assert atama == {1: [ad["karar"]], 2: [ad["muz"]], 3: [ad["rapor"]], 4: [ad["tensip"]]}
    acik = sorted(adlar[u.document_id] for u in rapor.unmatched_documents)
    assert acik == sorted(["HACIZLERIN KALDIRILMASI TALEBI.udf", "Vekaletname.pdf"])


def test_rapor_kapak_ve_tekrarlanan_antet_bolunmez():
    d = _doc("Ek- 3.pdf", _rapor())
    segs = ds.auto_split_compound_pdf(d, use_llm=False, embeddings=None)
    assert [(s.page_start, s.page_end) for s in segs] == [(0, d.page_count - 1)]


def test_turler_muzekkere_karar_tutanak_dilekce():
    assert ds.detect_doc_type(MUZEKKERE[0])[0] == "Müzekkere"     # tapu müdürlüğüne yazılmış icra müzekkeresi
    assert ds.detect_doc_type(KARAR[0])[0] == "Karar"             # başlık 9. satırda
    assert ds.detect_doc_type(TENSIP[0])[0] == "Tutanak"
    assert ds.dilekce_bicimli("\n".join(TALEP_UDF)) is True
    assert ds.dilekce_bicimli("\n".join(KARAR)) is False          # vekil satırı var, hitap yok
    assert ds.dilekce_bicimli("\n".join(MUZEKKERE)) is False      # makam yazısı


# --------------------------------------------------------------------------- #
# Kusur 1: bölüm ayracından sonra türlü başlıkla açılan sayfa (antetli derleme) bölünmez
# --------------------------------------------------------------------------- #

def _rapor_tapu_basliklı(baslik: str = "TAŞINMAZA AİT TAPU KAYO!") -> list[str]:
    """_rapor() + ayraç ("68 / TAPU KAYIT BELGELERİ") sonrası antet + tür içeren büyük harfli satırla açılan sayfa
    (gerçek OCR çıktısı "TAŞINMAZA AİT TAPU KAYO!": başlık sayılmaz ama türü okunur)."""
    p = _rapor()
    i = p.index("68\nTAPU KAYIT BELGELERİ") + 1
    p[i] = (f"{ANTET[3]}\n{baslik}\nİl: İzmir  İlçe: Karşıyaka  Ada/Parsel: 101/1\n"
            "Nitelik: Fabrika binası ve arsası\n" + ALT)
    return p


@pytest.mark.parametrize("baslik", ["TAŞINMAZA AİT TAPU KAYO!", "TAPU 101/1"])
def test_rapor_bolum_ayraci_sonrasi_tapu_basligi_bolunmez(baslik):
    d = _doc("Ek- 3.pdf", _rapor_tapu_basliklı(baslik))
    segs = ds.auto_split_compound_pdf(d, use_llm=False, embeddings=None)
    assert [(s.page_start, s.page_end) for s in segs] == [(0, d.page_count - 1)]


def test_bolum_ayraci_kurali_kapaliyken_kirik(monkeypatch):
    monkeypatch.setattr(ds, "_is_section_divider", lambda p: False)
    d = _doc("Ek- 3.pdf", _rapor_tapu_basliklı())
    segs = ds.auto_split_compound_pdf(d, use_llm=False, embeddings=None)
    assert len(segs) == 2     # kural olmadan ayraçtan sonra bölünür (kusurun yeniden üretimi)


def test_bolum_ayraci_anteti_olmayan_belgede_devreye_girmez():
    govde = [f"Raporun {n}. bölümünde taşınmazın konumu ve yapı özellikleri ayrıntılı olarak incelenmiş, "
             "emsal analizi ve düzeltme oranları uygulanmıştır, sonuç değere ulaşılmıştır." for n in range(1, 5)]
    pages = govde + ["3\nTAPU KAYIT BELGELERİ",
                     "TAPU 101/1\nİl: İzmir  Ada/Parsel: 101/1\nNitelik: Fabrika binası"]
    a, b = ds._Page(pages[-2]), ds._Page(pages[-1])
    assert ds._is_section_divider(a) and b.title_type == "Tapu" and not b.boiler_head
    score, why = ds._boundary_score(a, b, "Rapor", None, None, None)
    assert "bölüm ayracının duyurduğu bölüm" not in why and score >= ds.SPLIT_THRESHOLD
    segs = ds.auto_split_compound_pdf(_doc("x.pdf", pages), use_llm=False, embeddings=None)
    assert [s.page_start for s in segs][-1] == len(pages) - 1


def test_bolum_ayraci_turu_tutmazsa_devreye_girmez():
    # ayraç "SÖZLEŞME EKLERİ" duyuruyor ama sonraki sayfa Tapu başlıklı: tür tutmaz, kural çalışmaz
    div = ds._Page("7\nSÖZLEŞME EKLERİ")
    cur = ds._Page("TAPU 101/1\nİl: İzmir")
    cur.boiler_head = True
    _, why = ds._boundary_score(div, cur, "Rapor", None, None, None)
    assert "bölüm ayracının duyurduğu bölüm" not in why
    assert not ds._is_section_divider(ds._Page("Bu sayfa ayraç değil, tam bir cümle içeren uzun bir paragraf metnidir ve 80 karakteri aşar."))


# --------------------------------------------------------------------------- #
# Kusur 2: OCR'lı vekaletname, başlık ~10. satırda başka metinle aynı satırda büyük harfle
# --------------------------------------------------------------------------- #

OCR_VEKALET = ("ÜR.\nİŞLEM SOGUK MUHURLUD\n- ?\nÖRNEK NOTERLİĞİ\nDeneme Mah. Örnek Cad. No: 1 Karşıyaka İzmir\n"
               "Sicil: 12345  Mühür\n..\n:\nTel: 0212 000 00 00 Fax: 0212 000 00 01 VEKALETNAME -3 Ocak 2018\n"
               "Vekil edenler aşağıda yazılı kişiyi vekil tayin etmiştir. Vekil; ihtar çekmeye, ihtarname keşide etmeye, "
               "ihtar ve ihtarnamelere cevap vermeye, ihtar yazdırmaya yetkilidir. İhtarname gönderme yetkisi vardır.")


def test_ocr_vekaletname_basligi_buyuk_harfle_10_satirda():
    assert ds.detect_doc_type(OCR_VEKALET)[0] == "Vekaletname"


def test_buyuk_harf_kurali_kapaliyken_ihtarname_secilir(monkeypatch):
    monkeypatch.setattr(ds, "_caps_word_type", lambda lines: None)
    assert ds.detect_doc_type(OCR_VEKALET)[0] == "İhtarname"   # kusurun yeniden üretimi


def test_gercek_ihtarname_hala_ihtarname():
    metin = ("ÖRNEK NOTERLİĞİ\nDeneme Mah. Örnek Cad. No: 1 Karşıyaka İzmir\nSicil: 12345\n.\n.\n.\n.\n.\n"
             "Tel: 0212 000 00 00 Fax: 0212 000 00 01 DEMO KİMYA A.Ş. - 3 Ocak 2018\n"
             "Muhatap borçludur. Alacağın ödenmesi için işbu ihtarname keşide olunmuştur. İhtar tarihinden itibaren "
             "7 gün içinde ödeme yapılmazsa yasal yola başvurulacaktır; ihtarname tebliğ edilmiştir.")
    assert ds.detect_doc_type(metin)[0] == "İhtarname"


def test_basligi_fatura_olan_belge_hala_fatura():
    metin = ("ÖRNEK TİCARET LTD. ŞTİ.\nDeneme Mah. Örnek Cad. No: 1\nTel: 0212 000 00 00\n.\n.\n.\n.\n.\n"
             "Tel: 0212 000 00 00 Fax: 0212 000 00 01 FATURA No: 123 Tarih: 03.01.2018\n"
             "Ürün bedeli 1.000,00 TL. Ödeme için ihtar çekilmeyecektir, ihtarname gerekmez, ihtar yoktur.")
    assert ds.detect_doc_type(metin)[0] == "Fatura"


def test_buyuk_harfli_genel_sozcuk_ve_kisa_parcalar_tur_saymaz():
    # "RAPOR NO" gövdede büyük harfle geçer; "T.C.", "A.Ş." gibi kısa parçalar eşleşmez
    metin = ("T.C.\nA.Ş.\nÖRNEK LTD\n.\n.\n.\n.\n.\nİZMİR\nKONU : RAPOR NO 12 hk. görüşler\n"
             "Bu yazıda sözleşme ve sözleşme şartları, sözleşme bedeli anlatılmıştır.")
    assert ds._caps_word_type(ds._lines(metin)[:15]) is None
    assert ds.detect_doc_type(metin)[0] == "Sözleşme"
