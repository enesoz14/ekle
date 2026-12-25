"""K9 (doğal dil tetikleyicileri, S17), K10 (başlıkta mahkeme adı karışması, S18) ve İŞ 0 (atıf parantezi cümle sınırı +
çoğul ekte tutar) birim testleri. Ollama gerekmez; YAPAY metin, gerçek müvekkil verisi YOK.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from src.models.schemas import ClientDocument, FileType, PageText, DocumentSegment
from src.parsers import petition_analyzer as pa


def _analiz(paras: list[str], numbered_only: bool = True):
    return pa.analyze_paragraphs(paras, Path("x.docx"), FileType.DOCX, use_llm=False, numbered_only=numbered_only)


# ------------------------------------------------------------------------------------ İŞ 0: atıf parantezi sınırı

ART_ARDA = (
    "Taraflar 12.03.2020 tarihinde sözleşme imzalamıştır. (Bkz. Ek – 1; Sözleşme) "
    "Davacı 15.04.2020 tarihinde 85.000,00-TL tutarında avans ödemiştir. (Bkz. Ek – 2; Avans dekontu) "
    "Davalı 20.05.2020 tarihinde 12.500,00-TL tutarlı faturayı düzenlemiştir. (Bkz. Ek – 3; Fatura) "
    "Davalıya 01.06.2020 tarihinde ihtarname çekilmiştir. (Bkz. Ek – 4; İhtarname)"
)


def test_is0_atif_parantezi_sonrasi_cumle_bolunur():
    metin = ART_ARDA
    p = metin.index("Ek – 2")
    s0, e0 = pa._sentence_bounds(metin, p)
    cumle = metin[s0:e0]
    assert cumle.startswith("Davacı 15.04.2020") and cumle.endswith("Avans dekontu)")
    assert "12.03.2020" not in cumle and "12.500" not in cumle


def test_is0_art_arda_eklerde_tutar_ve_tarih_yayilmaz():
    a = _analiz([ART_ARDA])
    by = {x.annex_number: x for x in a.annexes}
    assert sorted(by) == [1, 2, 3, 4]
    assert by[2].expected_amounts == ["85.000 TL"]
    assert by[2].expected_dates == [date(2020, 4, 15)]
    assert by[3].expected_amounts == ["12.500 TL"]
    assert by[3].expected_dates == [date(2020, 5, 20)]
    assert by[1].expected_amounts == [] and by[4].expected_amounts == []
    assert by[4].expected_dates == [date(2020, 6, 1)]


def test_is0_atif_olmayan_parantez_cumleyi_bolmez():
    metin = "Davacı (kısaca X) Davalıdan alacaklıdır. Ayrıca Ek-1 sunulmuştur."
    assert pa._ref_paren_cuts(metin) == []
    # numaralı atıf parantezi ama ardında küçük harf: cümle sürer
    m2 = "Sözleşme (Ek-1) uyarınca ödeme yapılmıştır."
    assert pa._ref_paren_cuts(m2) == []


# ------------------------------------------------------------------------------------------------ K9: doğal dil

POZITIF = [
    ("İlişikte sunulan kira sözleşmesi uyarınca ödeme yapılmıştır.", "sözleşme"),
    ("Dilekçemiz ekde sunulan fatura uyarınca ödeme yapılmıştır.", "fatura"),
    ("Dosyaya sunduğumuz fatura uyarınca ödeme yapılmıştır.", "fatura"),
    ("Dosyaya sunulan sigorta poliçesi teminat kapsamını göstermektedir.", "poliçe"),
    ("Bir örneği dilekçemize eklenen sözleşme uyarınca ödeme yapılmıştır.", "sözleşme"),
    ("Dilekçemize eklenen banka dekontu tahsilatı göstermektedir.", "dekont"),
    ("Ek olarak sunulan dekont uyarınca ödeme yapılmıştır.", "dekont"),
    ("İlişik ihtarname ile davalı temerrüde düşürülmüştür.", "ihtarname"),
    ("Bu dilekçeye ilişikte sunduğumuz sevk irsaliyesi teslimi ispatlar.", "irsaliye"),
    ("Ekde yer alan bilirkişi raporu hesap hatası içermektedir.", "rapor"),
    ("Dilekçemiz ile birlikte sunulan tapu kaydı davacının maliki olduğunu göstermektedir.", "tapu"),
    ("Bir örneği sunulan ihtarname davalıya tebliğ edilmiştir.", "ihtarname"),
]


@pytest.mark.parametrize("metin, kelime", POZITIF)
def test_k9_dogal_dil_asama1_yalniz_oneri(metin, kelime):
    a = _analiz([metin], numbered_only=True)
    assert a.annexes == []                        # numarasız atıf kesin ek sayılmaz
    basliklar = [pa._fold(x.title) for x in a.suggested_annexes]
    assert any(pa._fold(kelime) in b for b in basliklar), basliklar
    # tetikleyici sözcük başlığa karışmaz
    assert all(not pa._fold(x.title).startswith(("ilişik", "eklenen", "ek ", "ekde", "dosyaya")) for x in a.suggested_annexes)


@pytest.mark.parametrize("metin, kelime", POZITIF)
def test_k9_dogal_dil_asama2_ek_olur_numara_onerisi_degil(metin, kelime):
    a = _analiz([metin], numbered_only=False)
    assert [x.annex_number for x in a.annexes] == [1]
    assert any(pa._fold(kelime) in pa._fold(x.title) for x in a.annexes)


NEGATIF = [
    "Ek olarak, davalı sözleşmeyi feshetmiştir.",
    "Ek olarak belirtmek isteriz ki sözleşme geçersizdir.",
    "Ek olarak sunulan hususlar dikkate alınmalıdır.",         # belge adı yok
    "Davalının ilişik kesme belgesi alması gerekmektedir.",   # "ilişik kesme"
    "Taraflar arasındaki ilişikli sözleşme ilişkisi yoktur.",
    "Bu hususta ilişik beyan edilmiştir.",
    "Davalı, ilişkin olduğu sözleşmeyi feshetmiştir.",
    "Davacı ekonomik durumu nedeniyle dosyaya bilgi sunmuştur.",
]


@pytest.mark.parametrize("metin", NEGATIF)
def test_k9_gundelik_ifadeler_tetiklemez(metin):
    for no in (True, False):
        a = _analiz([metin], numbered_only=no)
        assert a.annexes == [] and a.suggested_annexes == [], (metin, no)


def test_k9_numarali_atiflar_degismedi():
    a = _analiz(["Kira sözleşmesi (EK-1) uyarınca ödeme yapılmıştır. İlişikte sunulan ihtarname (EK-2) tebliğ edilmiştir."])
    assert [x.annex_number for x in a.annexes] == [1, 2]
    assert a.suggested_annexes == []


# --------------------------------------------------------------------------------------------- K10: başlık karışması

BASLIK_KALIPLARI = [
    ("ANKARA 5. ASLİYE TİCARET MAHKEMESİNE", "Faturalar Ek-1 olarak sunulmuştur.", "fatura"),
    ("İSTANBUL 3. İŞ MAHKEMESİNE", "Bordrolar EK-1'dedir.", "bordro"),
    ("KOCAELİ 1. SULH HUKUK MAHKEMESİ'NE", "Tapu EK-1 olarak sunulmuştur.", "tapu"),
    ("BURSA ASLİYE HUKUK MAHKEMESİ SAYIN HAKİMLİĞİNE", "Sözleşme (EK-1) ekte sunulmuştur.", "sözleşme"),
    ("T.C. ANKARA BÖLGE ADLİYE MAHKEMESİ 12. HUKUK DAİRESİ'NE", "İhtarname Ek-1 olarak sunulmuştur.", "ihtarname"),
    ("Ankara 5. Asliye Ticaret Mahkemesine", "Faturalar Ek-1 olarak sunulmuştur.", "fatura"),   # karışık harf
    ("ESAS NO: 2023/145 E.", "Faturalar Ek-1 olarak sunulmuştur.", "fatura"),
    ("DAVACI: AHMET YILMAZ", "Dekontlar Ek 1'de yer almaktadır.", "dekont"),
    ("DAVALI : XYZ LTD. ŞTİ.", "Raporlar Ek-1 olarak sunulmuştur.", "rapor"),
    ("KONU: Alacak davasıdır.", "Faturalar Ek-1 olarak sunulmuştur.", "fatura"),
    ("AÇIKLAMALAR", "Faturalar Ek-1 olarak sunulmuştur.", "fatura"),
]


@pytest.mark.parametrize("ustsatir, atif, kelime", BASLIK_KALIPLARI)
def test_k10_baslik_satiri_basliga_karismaz(ustsatir, atif, kelime):
    a = _analiz([ustsatir, atif])
    (ek,) = a.annexes
    t = pa._fold(ek.title)
    assert kelime in t
    for kotu in ("mahkeme", "hakimlik", "daire", "esas", "davaci", "davali", "yilmaz", "konu", "aciklama"):
        assert kotu not in t, (ek.title, kotu)


def test_k10_ayni_paragrafta_mahkeme_basligi_baglama_katilmaz():
    # PDF'te satırlar tek paragrafa birleşmiş: "… MAHKEMESİNE Faturalar Ek-1 olarak sunulmuştur."
    metin = "ANKARA 5. ASLİYE TİCARET MAHKEMESİNE\nFaturalar Ek-1 olarak sunulmuştur."
    a = _analiz([metin])
    assert "mahkeme" not in pa._fold(a.annexes[0].title)


def test_k10_gercek_onceki_cumle_baglami_korunur():
    # önceki paragraf gerçek bir cümleyse (tutar/tarih içeren) bağlam yine alınır
    a = _analiz(["Davalı 15.04.2020 tarihinde 85.000,00-TL ödeme yapmıştır.", "Dekont Ek-1 olarak sunulmuştur."])
    (ek,) = a.annexes
    assert ek.expected_amounts == ["85.000 TL"] and ek.expected_dates == [date(2020, 4, 15)]


@pytest.mark.parametrize("satir, beklenen", [
    ("DAVACI: AHMET YILMAZ", True),
    ("Davacı : Ahmet Yılmaz", True),
    ("ESAS NO: 2023/145 E.", True),
    ("DAVALI AHMET YILMAZ", True),
    ("ANKARA 5. ASLİYE TİCARET MAHKEMESİNE", True),
    ("Ankara 5. Asliye Ticaret Mahkemesi'ne", True),
    ("AÇIKLAMALAR", True),
    ("Davacı, sözleşme gereği 85.000 TL ödemiştir.", False),
    ("Müvekkil Şirket 12.03.2020 tarihinde ihaleye katılmıştır.", False),
    ("Dosya Ankara Mahkemesine gönderilmiştir.", False),
    ("Davalı vekili Av. Ali Veli cevap vermiştir.", False),
])
def test_k10_baslik_satiri_tanima(satir, beklenen):
    assert pa._is_heading_line(satir) is beklenen


# -------------------------------------------------------------- İŞ 0 / matcher: çoğul ekin ikinci belgesi (tutarsız)

def _belge(ad: str, sayfalar: list[str], tur: str, tutarlar: list[str], baslik: str) -> ClientDocument:
    d = ClientDocument(path=Path(ad), original_name=ad, file_type=FileType.PDF, sha256=ad, size_bytes=1,
                       page_count=len(sayfalar),
                       pages=[PageText(page_index=i, text=t) for i, t in enumerate(sayfalar)])
    d.segments = [DocumentSegment(document_id=d.id, source_file=ad, page_start=0, page_end=len(sayfalar) - 1,
                                  doc_type=tur, title=baslik, detected_amounts=tutarlar)]
    return d


def test_coklu_belgeli_ekte_tutar_yalniz_birinde_ikinci_belge_dusmez(monkeypatch):
    """Ek 'X yazısı ile Y Beyannamesi ile Z Alındısı': tutar yazıda geçer, beyanname/alındıda geçmez. Tutar artık okunduğu
    için ilk belge eşiği tek başına geçiyor; ikinci belge (başlık sözcükleri uyuyor, başka ek yaklaşmıyor) yine eke girer."""
    from src.ai_local import matcher as m
    from src.ai_local import ollama_client

    monkeypatch.setattr(ollama_client, "is_available", lambda *a, **k: False)
    paras = [
        "Müvekkil 3.485.747,70-TL damga vergisini ödemiştir "
        "(Bkz. Ek – 1; Belediye Mali Hizmetler Müdürlüğü Giderler Şubesi yazısı ile bu yazı ekinde yer alan Aralık dönemine ait "
        "Damga Vergisi Beyannamesi ile Vergi Tahsil Alındısı).",
        "Ayrıca ihtarname 02.02.2010 tarihinde çekilmiştir (Bkz. Ek – 2; İhtarname).",
    ]
    analiz = _analiz(paras)
    docs = [
        _belge("belge_a.pdf", ["Belediye Mali Hizmetler Müdürlüğü Giderler Şubesi Damga Vergisi Beyannamesi hakkında yazı "
                              "3.485.747,70 TL tutar 10.07.2009"], "Yazı", ["3.485.747,70 TL"],
               "Belediye Mali Hizmetler Müdürlüğü yazı"),
        _belge("belge_b.pdf", ["DAMGA VERGİSİ BEYANNAMESİ Aralık dönemi Mali Hizmetler", "Vergi Tahsil Alındısı Aralık "
                                   "dönemi Beyannamesi Mali", "Alındı Damga Vergisi Beyannamesi Aralık"], "Makbuz", [],
               "Damga Vergisi Beyannamesi Aralık dönemi Vergi Tahsil Alındısı"),
        _belge("belge_c.pdf", ["İHTARNAME davalıya 02.02.2010 tarihinde çekilmiştir ihtar"], "İhtarname", [], "İhtarname"),
    ]
    rep = m.match_annexes(analiz, docs, use_llm=False)
    ek1 = {next(d.original_name for d in docs if d.id == x.document_id) for x in rep.matches if x.annex_number == 1}
    assert "belge_a.pdf" in ek1
    assert "belge_b.pdf" in ek1          # çoğul ekin ikinci belgesi
    assert "belge_c.pdf" not in ek1
