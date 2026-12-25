"""K7 (tutar/tarih biçimleri) ve K8 (aynı belgeye iki numara — bilgi uyarısı) birim testleri.

Ollama gerekmez; yalnız kural tabanlı çözümleyici (petition_analyzer) ve eşleştirme ipucu tüketicileri sınanır.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from src.models.schemas import ConsistencyIssueType as T
from src.models.schemas import FileType
from src.parsers import petition_analyzer as pa


# ---------------------------------------------------------------------------------------------------- K7: tutar

@pytest.mark.parametrize("metin, beklenen", [
    ("Aylık kira bedeli 85.000,00-TL olarak belirlenmiştir.", ["85.000 TL"]),
    ("Davalı sözleşme gereği 85.000.-TL ödeme yapmıştır.", ["85.000 TL"]),
    ("Bakiye borç 85.000,-TL'dir.", ["85.000 TL"]),
    ("Davalıdan tahsil edilen tutar ₺85.000 olup dekontta görülmektedir.", ["85.000 TL"]),
    ("Müvekkil kaparo olarak 9.000,00-USD ödemiştir.", ["9.000 USD"]),
    ("Depozito olarak $9,000 yatırılmıştır.", ["9.000 USD"]),
    ("Peşinat €1.250 olarak ödenmiştir.", ["1.250 EUR"]),
    ("Faturalanan bedel 12.500,75-TL'dir.", ["12.500,75 TL"]),
    ("Satış bedeli ₺1.250.000,00 olarak belirlenmiştir.", ["1.250.000 TL"]),
    ("Teminat mektubu tutarı 50.000,-TL (ellibin Türk Lirası)'dir.", ["50.000 TL"]),
    ("Bakiye 10.000.-USD ve 4.500,00-TL olarak hesaplanmıştır.", ["10.000 USD", "4.500 TL"]),
    ("Davacı vekili 85 bin TL manevi tazminat talep etmektedir.", ["85.000 TL"]),
    ("Tazminat olarak 2 milyon TL talep edilmiştir.", ["2.000.000 TL"]),
    ("Bedel 1,5 milyon TL'dir.", ["1.500.000 TL"]),
    ("Ödenen 9,000 USD karşılığıdır.", ["9.000 USD"]),     # İngilizce binlik virgül
    ("$9,000.50 tahsil edilmiştir.", ["9.000,50 USD"]),
])
def test_k7_tutar_bicimleri(metin, beklenen):
    assert sorted(pa.parse_amounts(metin)) == sorted(beklenen)


@pytest.mark.parametrize("metin", [
    "Dosyada 15.000 adet ürün sayılmış olup faiz oranı %18'dir.",
    "Taşınmaz tapuda 7.500 m2 olarak kayıtlıdır.",
    "Davalıya ek 3 gün süre verilmiştir.",
    "Belgeler Ek 1-3 arasındadır.",
    "Sayfa 12-15 arası ile 2024/123 E. sayılı dosya.",
])
def test_k7_tutar_degil(metin):
    assert pa.parse_amounts(metin) == []


def test_k7_eski_tutar_biçimleri_degismedi():
    assert pa.parse_amounts("15.000 USD ve 85.000 TL ile 1.250,50 TL; TL 7.000 ve USD 300") == [
        "15.000 USD", "85.000 TL", "1.250,50 TL", "7.000 TL", "300 USD"]


def test_k7_karsilastirma_tutari_atlanir():
    assert pa.parse_amounts("145 USD'den daha düşük bir fiyata", skip_comparisons=True) == []
    assert pa.parse_amounts("₺1.000'nin altında bir bedel", skip_comparisons=True) == []
    assert pa.parse_amounts("145 USD'den daha düşük bir fiyata") == ["145 USD"]


def test_k7_simge_oncesi_sayi_yanlis_tutar_uretmez():
    # "9.000 $" tek tutardır; ardından gelen "1 gün" ikinci bir "1 USD" olmamalı
    assert pa.parse_amounts("9.000 $ 1 gün içinde ödenmelidir.") == ["9.000 USD"]


# ---------------------------------------------------------------------------------------------------- K7: tarih

@pytest.mark.parametrize("metin, beklenen", [
    ("Sözleşme 01-03-2024 tarihinde imzalanmıştır.", [date(2024, 3, 1)]),
    ("Sözleşme 2024-03-01 tarihlidir.", [date(2024, 3, 1)]),
    ("Tebligatlar 12.05.2023 ve 14-06-2023 tarihlerinde yapılmıştır.", [date(2023, 5, 12), date(2023, 6, 14)]),
    ("Tebligat 5-4-2023 tarihinde gerçekleşmiştir.", [date(2023, 4, 5)]),
    ("Karar 2023-11-29 tarihli olup 2023/145 sayılıdır.", [date(2023, 11, 29)]),
    ("Fatura 15/06/2022 tarihlidir.", [date(2022, 6, 15)]),
    ("Fatura 24 Şubat 2021 tarihlidir.", [date(2021, 2, 24)]),
    ("Görev 01.03.2024-15.03.2024 arasında sürmüştür.", [date(2024, 3, 1), date(2024, 3, 15)]),
])
def test_k7_tarih_bicimleri(metin, beklenen):
    assert pa.parse_dates(metin) == beklenen


@pytest.mark.parametrize("metin, beklenen", [
    ("İhtarname 01.03.24 tarihli olup tebliğ edilmiştir.", [date(2024, 3, 1)]),
    ("Ödeme 15.11.23 tarihinde banka aracılığıyla yapılmıştır.", [date(2023, 11, 15)]),
    ("Fatura 1.4.23 tarihli olup ödenmemiştir.", [date(2023, 4, 1)]),
    ("İhtarname 01.03.24 TARİHLİ olup tebliğ edilmiştir.", [date(2024, 3, 1)]),
    ("Fatura tarihi: 01.03.24 olarak görünmektedir.", [date(2024, 3, 1)]),
    ("Sözleşme 12.05.98 tarihlidir.", [date(1998, 5, 12)]),
])
def test_k7_iki_haneli_yil_yalniz_guclu_baglamda(metin, beklenen):
    assert pa.parse_dates(metin) == beklenen


@pytest.mark.parametrize("metin", [
    "Fiyat listesi sürüm 3.1.24 olarak güncellenmiştir.",          # bağlam yok: sürüm numarası
    "Fatura no 01.03.24 ile sunulmuştur.",                         # bağlam yok
    "Mart 2024 tarihli kira ödemesi yapılmamıştır.",               # yalnız ay/yıl: gün yok, tarih üretilmez
    "Dekont 31.04.2024 tarihlidir.",                               # geçersiz tarih
    "Teslim 30 Şubat 2024 tarihinde yapılmıştır.",                 # geçersiz tarih
    "Belgeler Ek 1-3 olarak sunulmuştur.",                         # ek aralığı
    "Bu hususlar (EK-1-3) ekinde sunulmuştur.",
    "Davalıya 2024/123 E. sayılı dosyada süre verilmiştir.",       # dosya numarası
    "Karar 2023/145 E., 2023/678 K. sayılıdır.",
    "Sayfa 3-5 ile 12-14 arasında yer almaktadır.",
    "Tarih 31.13.2024 olarak yazılmıştır.",
    "Telefon 0212-12-2024 numarasıdır.",
])
def test_k7_tarih_degil(metin):
    assert pa.parse_dates(metin) == []


def test_k7_dort_haneli_yil_iki_haneliye_donusmez():
    assert pa.parse_dates("Sözleşme 01.03.2024 tarihlidir.") == [date(2024, 3, 1)]


def test_k7_gecici_tarih_dusurme_tireli_biçimlerde_de_calisir():
    # "tarihinden itibaren" gibi kendi tarihi olmayan tarihler eşleştirme ipucuna girmez; yeni biçimler de aynı
    metin = "01-03-2024 tarihinden itibaren görev yapan müdür sözleşmeyi (EK-1) imzalamıştır."
    a = pa.analyze_paragraphs([metin], Path("x.docx"), FileType.DOCX, use_llm=False)
    assert a.annexes[0].expected_dates == []
    metin2 = "2024-03-01 tarihli sözleşme (EK-1) imzalanmıştır."
    b = pa.analyze_paragraphs([metin2], Path("x.docx"), FileType.DOCX, use_llm=False)
    assert b.annexes[0].expected_dates == [date(2024, 3, 1)]


def test_k7_ek_ipuclari_yeni_biçimlerle_dolar():
    paras = ["Kira bedeli 85.000,00-TL olan sözleşme 01-03-2024 tarihli (EK-1) olup ödemeler ₺85.000 dekont (EK-2) ile yapılmıştır."]
    a = pa.analyze_paragraphs(paras, Path("x.docx"), FileType.DOCX, use_llm=False)
    assert a.annexes[0].expected_dates == [date(2024, 3, 1)]
    assert "85.000 TL" in a.annexes[0].expected_amounts


# ----------------------------------------------------------------------------- K7: aşağı akış (eşleştirme) bozulmaz

def test_k7_matcher_tutar_cozumleyici_yeni_biçimlerle_uyumlu():
    from src.ai_local.matcher import _parse_amounts
    from decimal import Decimal

    out = _parse_amounts(pa.parse_amounts("85 bin TL, $9,000, ₺1.250.000,00, 12.500,75-TL"))
    assert out == [(Decimal(85000), "TL"), (Decimal(1250000), "TL"), (Decimal("12500.75"), "TL"),
                   (Decimal(9000), "USD")] or sorted(out) == sorted([
        (Decimal(85000), "TL"), (Decimal(1250000), "TL"), (Decimal("12500.75"), "TL"), (Decimal(9000), "USD")])


def test_k7_matcher_cok_atif_tarih_sinyali_yeni_biçimle_calisir():
    """Aynı ek numarasına farklı tarihli iki atıf: tireli/ISO tarihler de 'farklı tarihli belgeler' sayılır."""
    from src.ai_local import matcher as M

    paras = ["Fatura 01-03-2024 tarihli (EK-1) düzenlenmiştir.", "Aynı ek 2024-04-05 tarihli (EK-1) ile teyit edilir."]
    a = pa.analyze_paragraphs(paras, Path("x.docx"), FileType.DOCX, use_llm=False)
    assert len(a.annexes) == 1
    assert M._multi_citation(a.annexes[0]) is True


# ---------------------------------------------------------------------------------------------------- K8

def _analiz(paras):
    return pa.analyze_paragraphs(paras, Path("x.docx"), FileType.DOCX, use_llm=False)


def _tur(a):
    return [i.type for i in a.issues]


def _ayni(a):
    return [i for i in a.issues if i.type == T.SAME_DOCUMENT_TWO_NUMBERS]


def test_k8_sema_degeri():
    assert T.SAME_DOCUMENT_TWO_NUMBERS.value == "same_document_two_numbers"


@pytest.mark.parametrize("paras, numaralar", [
    (["Kira Sözleşmesi (EK-1) imzalanmıştır.", "İhtarname (EK-2) gönderilmiştir.",
      "Kira sözleşmesinin (EK-3) 5. maddesi uyarınca kira artışı yapılmıştır."], [1, 3]),
    (["Cari hesap ekstresi (EK-1) bakiyeyi göstermektedir.", "Hesap tablosu (EK-2) farkı göstermektedir.",
      "Cari hesap ekstresinin (EK-3) son sayfasında borç görünmektedir."], [1, 3]),
    (["İhtarname (EK-1) 03.04.2023 tarihlidir.", "Dekont (EK-2) ile ödeme yapılmıştır.",
      "03.04.2023 tarihli ihtarname (EK-3) tebliğ edilmemiştir."], [1, 3]),
    (["15.000,00 TL bedelli fatura (EK-1) düzenlenmiştir.", "Ödeme dekontu (EK-2) sunulmuştur.",
      "15.000 TL bedelli fatura (EK-3) iade edilmemiştir."], [1, 3]),
    (["İş sözleşmesi (EK-1) 01.02.2020 tarihlidir.", "Bordro (EK-2) ödemeyi göstermektedir.",
      "01.02.2020 tarihli iş sözleşmesi (EK-3) fesih hakkını düzenlemektedir."], [1, 3]),
    # yeni tarih biçimiyle aynı tarih (K7 + K8 birlikte)
    (["Fatura (EK-1) 01-03-2024 tarihlidir.", "Dekont (EK-2) ödemeyi gösterir.",
      "01.03.2024 tarihli fatura (EK-3) ödenmemiştir."], [1, 3]),
])
def test_k8_ayni_belgeye_iki_numara_bilgi_uyarisi(paras, numaralar):
    a = _analiz(paras)
    bulunan = _ayni(a)
    assert len(bulunan) == 1 and bulunan[0].annex_numbers == numaralar
    assert "aynı belge" in bulunan[0].message.lower()
    # yalnız bilgi: numara önerisi yok, numaralandırma sorusu tetiklenmez, ekler değişmez
    assert not a.needs_numbering_confirmation
    assert a.proposed_fix is None
    assert [x.annex_number for x in a.annexes] == [1, 2, 3]
    assert _tur(a) == [T.SAME_DOCUMENT_TWO_NUMBERS]


@pytest.mark.parametrize("paras", [
    # farklı tarihli iki fatura
    ["Fatura (EK-1) 01.03.2024 tarihlidir.", "Dekont (EK-2) ödemeyi gösterir.",
     "12.04.2024 tarihli fatura (EK-3) ödenmemiştir."],
    # farklı tutarlı iki fatura
    ["15.000 TL bedelli fatura (EK-1) düzenlenmiştir.", "Dekont (EK-2) sunulmuştur.",
     "27.500 TL bedelli fatura (EK-3) iade edilmemiştir."],
    # aynı türde iki dekont (yalın başlık)
    ["Dekont (EK-1) ile ilk ödeme yapılmıştır.", "Dekont (EK-2) ile ikinci ödeme yapılmıştır."],
    # aynı türde iki dekont, farklı sıfatlı başlık
    ["Ödeme dekontu (EK-1) sunulmuştur.", "Havale dekontu (EK-2) sunulmuştur."],
    # aynı cümlede liste / aralık
    ["Faturalar (EK-1 ila EK-3) sunulmuştur."],
    ["Teknik rapor ek-1 uyarınca düzenlenmiş olup ölçüm sonuçları ek-2'dedir."],
    ["Banka dekontu (Delil-1), ihtarname (Delil-2) ve tebligat (Delil-3) sunulmuştur."],
    # aynı belgeye aynı numarayla iki atıf
    ["Kira Sözleşmesi (EK-1) imzalandı.", "Bu kira sözleşmesinin (EK-1) 3. maddesi gereği ödeme yapılır."],
    # farklı belgeler
    ["Kira sözleşmesi (EK-1) imzalandı.", "İhtarname (EK-2) gönderildi.", "Dekont (EK-3) sunuldu."],
])
def test_k8_yanlis_alarm_yok(paras):
    a = _analiz(paras)
    assert _ayni(a) == []


def test_k8_ortak_kume_icinde_tarih_celiskisi_uyari_vermez():
    """Aynı başlık ama biri tarihli: tarih farklıysa iki ayrı belge sayılır."""
    paras = ["Hizmet sözleşmesi (EK-1) 01.02.2020 tarihlidir.", "Bordro (EK-2) ödemeyi göstermektedir.",
             "Hizmet sözleşmesinin 05.06.2021 tarihli yenilemesi (EK-3) fesih hakkını düzenlemektedir."]
    assert _ayni(_analiz(paras)) == []


def test_k8_mukerrer_numara_ile_birlikte_bile_numara_onerisi_k8den_gelmez():
    """K8, mükerrer/sıra uyarısı üretmez; var olan numara düzeltme akışı ona bağlı değildir."""
    paras = ["Kira Sözleşmesi (EK-1) imzalanmıştır.", "İhtarname (EK-2) gönderilmiştir.",
             "Kira sözleşmesinin (EK-3) 5. maddesi uyarınca kira artışı yapılmıştır."]
    a = _analiz(paras)
    assert {T.DUPLICATE_NUMBER, T.SKIPPED_NUMBER, T.OUT_OF_ORDER}.isdisjoint(_tur(a))


def test_k8_blokaj_kumesi_degismedi():
    from src.models.schemas import ConsistencyIssue, PetitionAnalysis
    a = PetitionAnalysis(source_path=Path("x.docx"), file_type=FileType.DOCX, full_text="",
                         issues=[ConsistencyIssue(type=T.SAME_DOCUMENT_TWO_NUMBERS, annex_numbers=[1, 3], message="m")])
    assert a.needs_numbering_confirmation is False


# ------------------------------------------------------------------------------------- K3 görevi: varsayılan mod A

def test_gorev3_yz_mod_varsayilan_a(monkeypatch):
    from src import ayarlar
    from src.ui import controller as C

    monkeypatch.setattr(ayarlar, "dilekce_yz_modu", lambda: "")
    ctl = C.EkleController.__new__(C.EkleController)
    ctl.yz_modu = None
    assert ctl.yz_mod() == "A"


# ------------------------------------------------------------------------------- K7: ek yanlış-alarm korumaları

def test_k7_tarih_parcasi_ve_sayi_dizisi_tutar_degildir():
    assert pa.parse_amounts("15-12-2024-USD") == []
    assert pa.parse_amounts("Tutar 5 TL 100 USD ve kdv %18 TL 3 gün") == ["5 TL", "100 USD", "18 TL"]


def test_k7_binli_toplam_tutar():
    assert pa.parse_amounts("3 bin 500 TL ve 85 bin TL") == ["3.500 TL", "85.000 TL"]


def test_k8_farkli_karar_numarali_kararlar_ayri_belgedir():
    paras = ["Yargıtay 15. Hukuk Dairesi’nin 1995/9430 E., 1995/2935 K. sayılı kararı (Bkz. Ek-2) emsaldir.",
             "Yargıtay 15. Hukuk Dairesi’nin 1991/6034 E., 1991/6247 K. sayılı kararı (Bkz. Ek-3) de aynı yöndedir."]
    assert _ayni(_analiz(paras)) == []


def test_k8_tesadufi_ortak_tarih_ayni_belge_sayilmaz():
    paras = ["24.08.2009 tarihli vergi tahsil alındısı yazısı (EK-1) ile 24.06.2009 tarihli ihale tutanağı sunulmuştur.",
             "Vergi dairesinin 24.08.2009 ve 10.12.2015 tarihli yazısı (EK-2) reddi bildirmektedir."]
    assert _ayni(_analiz(paras)) == []
