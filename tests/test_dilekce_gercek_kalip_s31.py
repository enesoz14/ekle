"""S30 beşinci tur: madde işaretleri, liste başlıkları, tarihli devam satırı, belge başlığı, numarasız öneri."""
from pathlib import Path

import pytest

from src.models.schemas import FileType
from src.parsers import petition_analyzer as pa

_B = "Kiracı bedeli ödememiştir."


def _coz(*paras):
    return pa.analyze_paragraphs(list(paras), Path("x.docx"), FileType.DOCX, use_llm=False)


def _liste(*paras):
    return [(x.annex_number, x.title) for x in _coz(_B, *paras).annexes]


def _onek(stil, i):
    rom = ["i", "ii", "iii"][i - 1]
    harf = "abc"[i - 1]
    return stil.format(n=i, r=rom, R=rom.upper(), h=harf, H=harf.upper())


@pytest.mark.parametrize("stil", [
    "{n}-) ", "{n}.) ", "{n}.- ", "{n}-. ", "{n} -) ", "({n}) ", "[{n}] ", "{n}° ", "{n}/ ", "{r}. ", "{R}. ",
    "{R}- ", "{h}- ", "{H}. ", "{h}) ", "({h}) ",
])
def test_madde_isareti_cesitleri(stil):
    adlar = ["Nüfus kaydı", "Ödeme dekontu", "Servis formu"]
    sonuc = _liste("EKLER", *(_onek(stil, i) + a for i, a in enumerate(adlar, 1)))
    assert sonuc == [(1, "Nüfus kaydı"), (2, "Ödeme dekontu"), (3, "Servis formu")]


def test_taninmayan_isaret_listeyi_tek_maddeye_dusurmez():
    sonuc = _liste("EKLER", "Belge 1 > Nüfus kaydı", "Belge 2 > Ödeme dekontu", "Belge 3 > Servis formu")
    assert len(sonuc) == 3


@pytest.mark.parametrize("baslik", [
    "DİLEKÇE EKLERİ", "Dilekçemizin Ekleri:", "EKLERİMİZ", "EK LİSTESİ", "EKLER LİSTESİ", "SUNULAN EKLER", "EK BELGELER",
])
def test_liste_basliklari(baslik):
    assert _liste(baslik, "1- Nüfus kaydı", "2- Ödeme dekontu") == [(1, "Nüfus kaydı"), (2, "Ödeme dekontu")]


def test_tarihle_baslayan_devam_satiri_madde_numarasi_degil():
    sonuc = _liste("EKLER", "(1) Kadastro paftası", "(2) Tarım İl Müdürlüğü'nün", "04.02.2022 tarihli görüş yazısı",
                   "(3) Servis formu")
    assert [n for n, _ in sonuc] == [1, 2, 3]
    assert "04.02.2022" in sonuc[1][1]


def test_karsi_tarafin_gonderdigi_belge_kaybolmaz():
    sonuc = _liste("EKLER", "Ek 1 - Bayilik sözleşmesi", "Ek 2 - Karşı tarafın e-posta ile gönderdiği", "ödeme dekontu",
                   "Ek 3 - Servis formu")
    assert [n for n, _ in sonuc] == [1, 2, 3]
    assert "dekontu" in sonuc[1][1] and "dekont" not in sonuc[0][1]


@pytest.mark.parametrize("satir", [
    "Katılan", "İtiraz eden borçlu vekili", "Müdahil vekili", "Bu dilekçe UYAP sistemi üzerinden elektronik olarak imzalanmıştır",
    "Davanın reddine karar verilmesini istiyoruz.", "Taraf bilgileri: Ayşe Demir",
])
def test_imza_ve_istem_satiri_ek_degil(satir):
    assert [n for n, _ in _liste("EKLER", "Nüfus kaydı", "Ödeme dekontu", satir)] == [1, 2]


@pytest.mark.parametrize("cumle,adlar", [
    ("Borçluya ihbarname yollanmış (Ek-1), ihbarname aynı gün tebellüğ edilmiştir (Ek-2).", {1: "İhbarname", 2: "İhbarname"}),
    ("Borç senet (Ek-1) ve ihtar yazışmaları (Ek-2) ile bellidir.", {1: "Senet", 2: "İhtar yazışmaları"}),
    ("Sunulan makbuzlar (Ek No: 1) ile eczane faturaları (Ek No: 2) ortadadır.", {1: "Makbuzlar", 2: "Eczane faturaları"}),
    ("Şirkete sipariş teklifi iletilmiş (Ek 1), ardından teslim tutanağı imzalanmış (Ek 2).",
     {1: "Sipariş teklifi", 2: "Teslim tutanağı"}),
    ("Ek-1 nüfus kayıt örneğinden anlaşılacağı üzere mirasçıdır.", {1: "Nüfus kayıt örneği"}),
    ("Ek-1'deki mirasçılık belgesi uyarınca hak sahibiyiz.", {1: "Mirasçılık belgesi"}),
    ("Müvekkile ait taahhütnamenin onaylı sureti (Ek-1) dosyadadır.", {1: "Taahhütname"}),
    ("Uzlaştırma tutanağının aslı (Ek-1) dosyadadır.", {1: "Uzlaştırma tutanağı"}),
    ("Borçlunun senedin ön ve arka yüz fotokopisi (Ek-1) dosyadadır.", {1: "Senet fotokopisi"}),
    ("Belediyenin 03.05.2023 tarihli cevap yazısı (Ek-1) bunu göstermektedir.", {1: "Cevap yazısı"}),
])
def test_atif_basligi(cumle, adlar):
    assert {x.annex_number: x.title for x in _coz(cumle).annexes} == adlar


@pytest.mark.parametrize("cumle", [
    "Ekte bir suret (Ek-1) vardır.", "Bu husus dosya (Ek-1) ile sabittir.",
])
def test_genel_sozcuk_baslik_olmaz(cumle):
    assert [x.title for x in _coz(cumle).annexes] in (["Ek-1"], [])


@pytest.mark.parametrize("cumle,adlar", [
    ("Gönderilen ihbarname ile teslim şerhini dilekçemiz ekinde Mahkemenize sunuyoruz.", ["İhbarname", "Teslim şerhi"]),
    ("Davacıya ait işe giriş bildirgesi ilişiktedir.", ["bildirgesi"]),
    ("Güncel vekaletnamemizi ekte sunarım.", ["Vekaletname"]),
    ("Hukuki mütalaa dilekçemiz ekinde takdim edilmiştir.", ["mütalaa"]),
    ("Uzlaştırma tutanağı ekte yer almaktadır.", ["tutanağı"]),
    ("Müteveffaya ait veraset ilamını ekte Mahkemenize arz ediyoruz.", ["ilamı"]),
])
def test_numarasiz_oneri(cumle, adlar):
    a = _coz(_B, cumle)
    assert not a.annexes
    basliklar = [x.title for x in a.suggested_annexes]
    assert len(basliklar) == len(adlar), basliklar
    for ad, baslik in zip(adlar, basliklar):
        assert ad.lower() in baslik.lower() or ad in baslik


@pytest.mark.parametrize("cumle", [
    "Davalı, replik dilekçesi ekinde bir dekont sunmuş olup bu dekonttaki kaşe sahtedir.",
    "Vergi Dairesi'nin cevabı ekinde gelen döküm değerlendirilmelidir.",
    "İlgili evraklar ekte sunulmuştur.",
])
def test_oneri_uretilmeyen(cumle):
    assert not _coz(_B, cumle).suggested_annexes


def test_dilekcemizin_numarali_eki_sayilir():
    a = _coz("Teslim fişi dilekçemizin 1 numaralı ekinde bulunmaktadır.")
    assert [x.annex_number for x in a.annexes] == [1]


@pytest.mark.parametrize("madde", [
    "Fazla mesai iddiasına ilişkin tanık isim listesi", "Keşif tutanağı", "Yemin metni", "Tanık", "Keşif",
])
@pytest.mark.parametrize("onek", ["{n}-) ", "{n}. "])
def test_ekler_numarali_listede_delil_suzgeci_madde_dusurmez(madde, onek):
    adlar = ["Azilname", madde, "Maaş bordrosu"]
    sonuc = _liste("EKLER:", *(onek.format(n=i) + a for i, a in enumerate(adlar, 1)))
    assert sonuc == [(1, "Azilname"), (2, madde), (3, "Maaş bordrosu")]


def test_deliller_listesinde_delil_turu_atlanir_sonrasi_kaybolmaz():
    sonuc = _liste("DELİLLER:", "1- Azilname", "2- Yemin", "3- Tanık beyan dilekçesi", "4- Maaş bordrosu")
    assert [n for n, _ in sonuc] == [1, 3, 4]


@pytest.mark.parametrize("baslik", [
    "Ek’ler", "Ek'lerimiz:", "İSPAT VASITALARI (DELİLLER)", "SAVUNMA DELİLLERİ", "EK", "İLİŞİKTE SUNULANLAR",
])
def test_ek_liste_basligi_bicimleri(baslik):
    assert [n for n, _ in _liste(baslik, "Azilname", "Maaş bordrosu")] == [1, 2]


def test_imza_ile_baslayan_belge_listeyi_kapatmaz():
    sonuc = _liste("EKLER :", "İmza örnekleri için alınan banka yazısı", "Maaş bordrosu", "İmza", "Ali Veli")
    assert [n for n, _ in sonuc] == [1, 2]


def test_okunamayan_liste_sessiz_kalmaz():
    a = _coz(_B, "SUNDUĞUMUZ İSPAT ARAÇLARIMIZ", "Azilname", "Maaş bordrosu")
    assert not a.annexes
    assert any("Bir ek listesi olabilir" in i.message for i in a.issues)


def test_delil_degerlendirmesi_basligi_uyari_uretmez():
    a = _coz(_B, "Delillerin değerlendirilmesi", "Davalının protokole uymadığı açıktır.", "Bu rapor dikkate alınmalıdır.")
    assert not any("Bir ek listesi olabilir" in i.message for i in a.issues)


@pytest.mark.parametrize("metin", [
    "Ek Listesi Ek 1. Azilname Ek 2. Maaş bordrosu Ek 3. Yemin metni",
    "Ek Listesi\nEk 1. Azilname\nEk 2. Maaş bordrosu\nEk 3. Yemin metni",
])
def test_birlesik_ek_listesi_basliklari_kaymaz(metin):
    assert [(x.annex_number, x.title) for x in _coz(_B, metin).annexes] == \
        [(1, "Azilname"), (2, "Maaş bordrosu"), (3, "Yemin metni")]


@pytest.mark.parametrize("basli", [(), ("EKLER",)])
def test_liste_maddesi_basligi_kisaltilmaz(basli):
    sonuc = _liste(*basli, "-EK1: İşlemin iptaline konu idari para cezası karar yazısı", "-EK2: Azilname")
    assert sonuc[0] == (1, "İşlemin iptaline konu idari para cezası karar yazısı")
