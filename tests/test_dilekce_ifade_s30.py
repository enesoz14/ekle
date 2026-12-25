"""S30: başka avukatların yazım biçimleri. Emin olunan ek sayılır, emin olunmayan sorulur; sessiz kaçak olmaz."""
import random
from pathlib import Path

import pytest

from src.models.schemas import FileType
from src.parsers import petition_analyzer as pa


def _coz(*paras, **kw):
    return pa.analyze_paragraphs(list(paras), Path("x.docx"), FileType.DOCX, use_llm=False, **kw)


def _ekler(a):
    return sorted(x.annex_number for x in a.annexes)


def _adaylar(a):
    return sorted({r.annex_number for r in a.candidate_references})


@pytest.mark.parametrize("baslik", ["EKİ :", "Eki:", "EK :", "EK:"])
def test_tekil_liste_basligi(baslik):
    a = _coz("Kira ödenmemiştir.", "Saygılarımla.", baslik, "1) Vekaletname sureti", "2) Kira sözleşmesi sureti")
    assert _ekler(a) == [1, 2]
    assert a.evidence_list_paragraph_range is not None


def test_tekil_baslik_duz_not_liste_degil():
    a = _coz("Kira ödenmemiştir.", "Ek: Davalının itirazı yerinde değildir.")
    assert not a.annexes and a.evidence_list_paragraph_range is None


@pytest.mark.parametrize("metin,nolar", [
    ("Faturalar (EK 1...4) sunulmuştur.", [1, 2, 3, 4]),
    ("Faturalar EK 1…4 olarak sunulmuştur.", [1, 2, 3, 4]),
    ("Faturalar (Ek-1..Ek-4) sunulmuştur.", [1, 2, 3, 4]),
    ("Faturalar (Ek-1 … Ek-4) sunulmuştur.", [1, 2, 3, 4]),
])
def test_noktali_aralik(metin, nolar):
    a = _coz(metin)
    assert _ekler(a) == nolar
    assert a.proposed_fix is None


@pytest.mark.parametrize("metin,nolar", [
    ("Ekte 1 numara ile sunulan sözleşme ve ekte 2 numara ile sunulan fatura incelenmelidir.", [1, 2]),
    ("Sözleşme birinci ekte, ihtarname ikinci ekte sunulmuştur.", [1, 2]),
    ("Sözleşme örneği ektedir (1). İhtarname örneği ektedir (2).", [1, 2]),
    ("Eklerimizin 1. sırasında yer alan sözleşme ve 2. sırasında yer alan ihtarname okunmalıdır.", [1, 2]),
    ("Sözleşme (E.1) ve ihtarname (E.2) sunulmuştur.", [1, 2]),
    ("Sözleşme (Lahika 1) ve ihtarname (Lahika 2) sunulmuştur.", [1, 2]),
    ("Bilirkişi raporunun 3 numaralı ekinde yer alan tablo dikkate alınmalıdır.", [3]),
    ("Sözleşme ektedir¹. İhtarname ektedir².", [1, 2]),
    ("Sözleşme ilişikte 1 numarada sunulmuştur.", [1]),
    ("Sözleşme EK-BİR olarak sunulmuştur.", [1]),
    ("Tarafların imzaladığı sözleşmeEk-1 olarak sunulmuştur.", [1]),
])
def test_yeni_bicimler_sorulur_kendiliginden_eklenmez(metin, nolar):
    a = _coz(metin)
    assert _ekler(a) == []
    assert _adaylar(a) == nolar
    keys = {pa.candidate_key(a, r) for r in a.candidate_references}
    assert len(keys) == len(nolar)
    b = _coz(*a.paragraphs, include_foreign=keys)
    assert _ekler(b) == nolar
    assert not b.candidate_references


@pytest.mark.parametrize("metin", [
    "Ek 2. kat inşaatı ruhsatsızdır; ek 3 daire yapılmıştır.",
    "Binaya ek 2 oda ilave edilmiştir.",
    "Şantiyede ek 4 işçi çalıştırılmıştır.",
    "Borç için ek 3 taksit tanınmıştır.",
    "Ek bir talebimiz bulunmamaktadır.",
    "İkinci ek raporda kusur oranı değişmiştir.",
    "Mahkemenin (E.2023/45) sayılı dosyası beklenmelidir.",
])
def test_sifat_ek_ve_benzerleri_atif_degil(metin):
    a = _coz(metin)
    assert not a.annexes and not a.candidate_references and not a.foreign_references


@pytest.mark.parametrize("metin,no", [
    ("Ek 3 daire satış sözleşmesi ile sabittir.", 3),
    ("Ek 3 Daire Tapusu sunulmuştur.", 3),
    ("Ek 4 işçi bordrosu sunulmuştur.", 4),
])
def test_gercek_atif_bozulmaz(metin, no):
    assert _ekler(_coz(metin)) == [no]


def test_ek_3_fatura_ile_sorulmaya_devam():
    assert _adaylar(_coz("Zararımız ek 3 fatura ile sabittir.")) == [3]


def test_eski_aday_anahtarlari_kaymaz():
    # aynı paragrafta yeni biçim eski bir adaydan ÖNCE gelse de eski adayın anahtarı -1 kalır
    a = _coz("Sözleşme birinci ekte; zararımız ek 3 fatura ile sabittir.")
    anahtar = {r.annex_number: pa.candidate_key(a, r) for r in a.candidate_references}
    assert anahtar[3] == (0, -1)
    assert anahtar[1] == (0, -1001)


def test_rakamsiz_atifta_numara_onerisi_yok_uyari_var():
    ilk = _coz("Sözleşme ikinci ekte, ihtarname (Ek-1) olarak sunulmuştur.")
    keys = {pa.candidate_key(ilk, r) for r in ilk.candidate_references}
    a = _coz(*ilk.paragraphs, include_foreign=keys)
    assert a.needs_numbering_confirmation
    assert a.proposed_fix is None
    assert any("elle kontrol" in i.message for i in a.issues)
    pa.refresh_numbering_fix(a, keys)
    assert a.proposed_fix is None
    assert all(i.message.count("elle kontrol") <= 1 for i in a.issues)


# --- ikinci tur ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("baslik", ["E K L E R :", "D E L İ L L E R", "E K İ :", "İLİŞİKTEKİ BELGELER:", "İLİŞİK BELGELER",
                                    "SUNULAN BELGELER", "EKTE SUNULAN BELGELER"])
@pytest.mark.parametrize("maddeler", [("I- Vekaletname", "II- Teslim tutanağı"), ("1- Vekaletname", "2- Teslim tutanağı")])
def test_aralikli_ve_belge_basliklari(baslik, maddeler):
    a = _coz("Alacak ödenmemiştir.", baslik, *maddeler)
    assert _ekler(a) == [1, 2]
    assert a.proposed_fix is None


def test_ekler_altinda_belge_adi_ektir_delil_turu_degil():
    belgeler = _coz("Metin.", "EKLER", "1- Sözleşme", "2- Tanık listesi", "3- Keşif krokisi", "4- Yemin metni")
    assert _ekler(belgeler) == [1, 2, 3, 4]
    turler = _coz("Metin.", "EKLER", "1- Sözleşme", "2- Tanık", "3- Bilirkişi incelemesi", "4- Keşif")
    assert _ekler(turler) == [1]
    deliller = _coz("Metin.", "DELİLLER", "1- Sözleşme", "2- Tanık listesi", "3- Yemin")
    assert _ekler(deliller) == [1]


@pytest.mark.parametrize("metin,nolar", [
    ("İşbu dilekçemizin 1 numaralı ekinde kontrat, 2 numaralı ekinde makbuz vardır.", [1, 2]),
    ("Beyanname (EK_1) dosyadadır.", [1]),
    ("Hasar dosyası işbu dilekçeye merbut 1 sayılı ekte sunulmuştur.", [1]),
])
def test_belirsiz_olmayan_kendi_eki(metin, nolar):
    a = _coz(metin)
    assert _ekler(a) == nolar
    assert not a.candidate_references and not a.foreign_references


@pytest.mark.parametrize("metin", [
    "Cevap dilekçemizin 2 numaralı ekinde açıklanmıştır.",
    "12.05.2023 tarihli dilekçemizin 2 numaralı ekinde açıklanmıştır.",
    "Noter yazısı ikinci ek olarak verilmiştir.",
    "Cevap dilekçesinin Ek-2'si gerçeği yansıtmamaktadır.",
    "Davalının cevabına ait Ek-2 sahtedir.",
    "İstinaf dilekçesindeki Ek-2 dikkate alınmamalıdır.",
    "Keşideci ihtarnamesi ekindeki Ek-2 hatalıdır.",
    "Kovuşturma iddianamesinin ekinde Ek-2 olarak anılan döküm eksiktir.",
    "Davalının Ek-2 olarak sunduğu dekont sahtedir.",
    "Karşı tarafın dayandığı Ek-2 kabul edilemez.",
    "Bilirkişinin Ek-2'de gösterdiği hesap yanlıştır.",
    "Savcılığa Ek-2 ile sunulan görüntüler incelenmelidir.",
    "Sözleşmeye ekli Ek-2 imzalanmamıştır.",
    "İhtarname ile birlikte gönderilen Ek-2 elimize ulaşmamıştır.",
    "E-postanın Ek-2'sinde fiyat bilgisi vardır.",
    "Davalının delil listesindeki Ek-2 geçersizdir.",
    "Davalının 05.04.2023 tarihli cevap dilekçesinin ekinde, delil olarak Ek-2 numarasıyla yer alan yazı sahtedir.",
])
def test_baska_belgenin_eki_sorulur(metin):
    a = _coz(metin)
    assert not a.annexes
    assert [r.annex_number for r in a.candidate_references + a.foreign_references] == [2]
    assert a.proposed_fix is None


@pytest.mark.parametrize("metin", [
    "Taraflar arasındaki sözleşme (Ek-1) ihlal edilmiştir.",
    "Kusur oranı bilirkişi raporuyla (EK-1) sabittir.",
    "İhtarname ekte Ek-1 olarak sunulmuştur.",
    "Davalının cevabi ihtarnamesi (Ek-1) ile borç ikrar edilmiştir.",
    "Davalının imzasını taşıyan teslim tutanağını Ek-1 olarak sunuyoruz.",
    "Sözleşmeye ekli teknik liste işbu dilekçeye Ek-1 olarak eklenmiştir.",
    "Müvekkilin icra dosyasına yaptığı ödemeye ilişkin dekont Ek-1'dedir.",
    "Davalıya gönderilen ihtarname Ek-1'de sunulmuştur.",
    "Poliçe sureti Ek-1'de sunulmuştur.",
])
def test_kendi_eki_ek_kalir(metin):
    a = _coz(metin)
    assert _ekler(a) == [1]
    assert not a.foreign_references


def test_karisik_cumle():
    a = _coz("Makbuz (Ek-1) sunulmuş olup davalının Ek-4 olarak sunduğu dekont geçersizdir.")
    assert _ekler(a) == [1]
    assert [r.annex_number for r in a.foreign_references] == [4]


@pytest.mark.parametrize("metin", [
    "Vergi Usul Kanunu'nun Ek 4 üncü maddesi uygulanır.",
    "Avrupa İnsan Hakları Sözleşmesi'ne Ek 1 Nolu Protokol ihlal edilmiştir.",
    "Mahkeme 1 No'lu Ek Protokol kapsamında inceleme yapmıştır.",
    "İşçiye ek 1 maaş tutarında ödeme yapılmalıdır.",
    "Çalışanlara ek 2 ikramiye ödenir.",
])
def test_gereksiz_soru_yok(metin):
    a = _coz(metin)
    assert not a.annexes and not a.candidate_references and not a.foreign_references


# --- 0 numarası ve dayanıklılık ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("ek_metin,ekler", [
    (["Rapor EK-0 olarak sunulmuştur."], [1]),
    (["Rapor (Ek 0) sunulmuştur."], [1]),
    (["Rapor (Ek 00)."], [1]),
    (["Ekte sunulan 0 numaralı belge."], [1]),
    (["0 no'lu ek incelensin."], [1]),
    (["EKLER", "EK-0: Vekaletname", "EK-1: Sözleşme"], [1]),
    (["EKLER:", "0. Dilekçe", "1. Sözleşme"], [1]),
    (["EK 0-3 arası belgeler."], [1, 2, 3]),
    (["EK-0, EK-1 ve EK-2 sunulmuştur."], [1, 2]),
])
def test_sifir_numarasi_cokmez_ve_uyarir(ek_metin, ekler):
    a = _coz("Sözleşme (EK-1) sunulmuştur.", *ek_metin)
    assert _ekler(a) == ekler
    assert sum("EK-0 numarası işlenemez" in i.message for i in a.issues) == 1
    assert a.proposed_fix is None
    pa.refresh_numbering_fix(a)
    assert a.proposed_fix is None


@pytest.mark.parametrize("metin", ["Puan ek 0,5 olarak verilmiştir.", "Ek 0 TL ödenmiştir.", "Oran %0 olarak uygulanmıştır.",
                                   "Sözleşme (EK-10) sunulmuştur."])
def test_sifir_uyarisi_gereksiz_cikmaz(metin):
    assert not any("EK-0" in i.message for i in _coz(metin).issues)


def test_sifir_tabloda_ve_aday_cevabinda():
    a = pa.analyze_paragraphs(["Sözleşme (EK-1) sunulmuştur.", "Ek_0 ve ek 0 fatura ile sabittir."], Path("x.docx"),
                              FileType.DOCX, use_llm=False, table_items=[(0, "Vekaletname", ""), (1, "Sözleşme", "")])
    assert _ekler(a) == [1]
    keys = {(1, -1), (1, -2), (1, -1001)}
    assert _ekler(_coz(*a.paragraphs, include_foreign=keys)) == [1]


def test_rastgele_dayaniklilik():
    """Belirlenimli rastgele birleşimler: hiçbiri istisna üretmemeli."""
    rnd = random.Random(20261222)
    etiket = ["EK", "Ek", "ek", "Delil", "Belge", "Exhibit C", "Annex", "Appendix", "E", "Lahika", "ilişik"]
    no = ["0", "00", "1", "2", "5", "999", "1500", "IV", "II", "A", "B", "bir", "birinci", "", "¹", "0,5", "1.2"]
    ayrac = ["-", " ", ": ", ".", "/", "_", " No: ", " (", " – "]
    bag = [" ve ", ", ", "-", " ile ", "...", "…", "..", " ila ", "'den "]
    soz = ["sözleşme", "belge", "tanık", "kat", "daire", "madde", "numaralı", "nolu", "ekte", "ekinde", "sunulmuştur",
           "Davalının", "TL", "%"]
    baslik = ["EKLER", "E K L E R", "DELİLLER", "EKİ :", "EK:", "SUNULAN BELGELER", "EKLER: 0- a 1- b"]

    def atif() -> str:
        e, a = rnd.choice(etiket), rnd.choice(ayrac)
        t = e + a + rnd.choice(no) + (")" if "(" in a else "")
        for _ in range(rnd.randint(0, 2)):
            t += rnd.choice(bag) + rnd.choice(no)
        k = rnd.random()
        if k < .15:
            return f"{rnd.choice(no)} {rnd.choice(['numaralı', 'nolu', 'sayılı', '.'])} {rnd.choice(['ek', 'belge', 'ekinde'])}"
        if k < .2:
            return f"EK 5-{rnd.choice(no)}"
        return f"({t})" if k < .3 else t

    def satir() -> str:
        k = rnd.random()
        if k < .12:
            return rnd.choice(baslik)
        if k < .3:
            return f"{rnd.choice(no)}{rnd.choice('.-):')} {rnd.choice(soz + ['', atif()])}"
        if k < .35:
            return rnd.choice(["•", "-", "", " ", "[", "]"])
        return " ".join(rnd.choice([atif(), rnd.choice(soz), rnd.choice(soz), ".", ";"]) for _ in range(rnd.randint(1, 6)))

    for i in range(2500):
        paras = [satir() for _ in range(rnd.randint(1, 6))]
        tablo = [(rnd.choice([0, 1, 2]), rnd.choice(["Sözleşme", "-"]), "")] if rnd.random() < .1 else None
        a = pa.analyze_paragraphs(paras, Path("x.docx"), FileType.DOCX, use_llm=False, table_items=tablo,
                                  numbered_only=i % 3 != 0)
        keys = {pa.candidate_key(a, r) for r in a.candidate_references}
        keys |= {pa.foreign_key(a, r) for r in a.foreign_references}
        if keys:
            b = pa.analyze_paragraphs(paras, Path("x.docx"), FileType.DOCX, use_llm=False, table_items=tablo,
                                      include_foreign=keys)
            pa.refresh_numbering_fix(b, keys)


# --- üçüncü tur: gerçek dilekçe kalıplarından çıkan aileler -----------------------------------------------------------

_B = "Davalı şirket borcunu ödememiştir."


@pytest.mark.parametrize("artik", [
    "Bu belge, 5070 sayılı Kanun gereğince güvenli elektronik imza ile imzalanmıştır.",
    "Belge No: 44-AB/7", "Doğrulama Kodu: QW12-ER34", "Evrak sorgulama vatandas.uyap.gov.tr adresinden yapılır.",
    "Adres: Lale Sok. No:3 Bursa", "Tel: 0224 111 22 33 Faks: 0224 111 22 34", "KEP: buro@hs01.kep.tr",
    "Mersis No: 0123456789000001", "Bilgi için: kalem", "Ayrıntılı bilgi için başvurunuz", "Sayfa 2 / 4", "- 2 -",
    "18.05.2024", "......",
])
def test_liste_ortasindaki_dipnot_madde_degil(artik):
    a = _coz(_B, "EKLER:", "1- Vekaletname", "2- Sözleşme", artik, "3- Fatura")
    assert _ekler(a) == [1, 2, 3]
    assert [x.title for x in a.annexes] == ["Vekaletname", "Sözleşme", "Fatura"]


@pytest.mark.parametrize("kapanis", [
    "Arz ederiz.", "Saygılarımla arz ederim.", "Davacı Vekili", "Av. Selin Kurt", "DAVACI : Ali Kurt",
    "Davalı vekili Av. Selin Kurt", "Yukarıda açıklanan nedenlerle", "İhtar: süresinde cevap veriniz",
    "SONUÇ VE İSTEM:",
])
@pytest.mark.parametrize("baslik", ["EKLER:", "DELİLLER:"])
def test_liste_kapanista_biter(kapanis, baslik):
    a = _coz(_B, baslik, "Vekaletname", "Sözleşme", kapanis, "Başka bir satır")
    assert [x.title for x in a.annexes] == ["Vekaletname", "Sözleşme"]


def test_belge_adli_maddeler_kaybolmaz():
    adlar = ["Belge örneği", "Bu belgeye ilişkin tutanak", "İmza sirküleri", "Elektronik posta yazışmaları",
             "Doğrulama tutanağı", "Elektronik imza ile imzalanan sözleşme", "E-posta: 12.03.2024 tarihli yazışma",
             "Sicil kaydı (www.ticaretsicil.gov.tr çıktısı)", "Av. Ali Veli'ye verilen vekaletname"]
    numarali = _coz(_B, "EKLER:", *[f"{i}- {ad}" for i, ad in enumerate(adlar, 1)])
    assert _ekler(numarali) == list(range(1, len(adlar) + 1))
    duz = _coz(_B, "EKLER:", "Belge örneği", "İmza sirküleri", "Doğrulama tutanağı")
    assert [x.title for x in duz.annexes] == ["Belge örneği", "İmza sirküleri", "Doğrulama tutanağı"]


@pytest.mark.parametrize("cumle,no", [
    ("05.02.2024 tarihli beyan dilekçemizin Ek-2’si bunu gösterir.", 2),
    ("(05.02.2024 tarihli cevap dilekçemizin EK-1’i)", 1),
    ("Senet, cevap dilekçesi Ek-4 olarak sunulmuş bulunmaktadır.", 4),
    ("Davacı vekili; dava dilekçesi Ek-6 05.02.2024 tarihli yazıya dayanmıştır.", 6),
    ("(07.06.2023 dilekçesi EK-3) içeriği", 3),
    ("Kurul reddetmiştir (BR-7/Ek-2).", 2),
    ("Tutanakta ▢-12/Ek-5 sayfası mevcuttur.", 5),
])
def test_baska_dilekce_ya_da_evrak_eki_sorulur(cumle, no):
    a = _coz(_B, cumle)
    assert _ekler(a) == []
    assert no in [r.annex_number for r in a.foreign_references + a.candidate_references]


@pytest.mark.parametrize("cumle", [
    "Sözleşmeye ek olan AİHS Ek - 1 Protokol 1. maddesi mülkiyet hakkını korur.",
    "İnsan Hakları Sözleşmesine Ek -1 Protokol uyarınca",
])
def test_andlasma_protokolu_ne_ek_ne_soru(cumle):
    a = _coz(_B, cumle)
    assert _ekler(a) == [] and not a.candidate_references and not a.foreign_references


@pytest.mark.parametrize("cumle,no", [
    ("Ek-1 Protokol (taraflar arasında 05.01.2024 tarihli) ektedir.", 1),
    ("05.02.2024 tarihli dekont (EK-1) ile ödeme yapılmıştır.", 1),
    ("Kira sözleşmesi/Ek-1 olarak sunulmuştur.", 1),
    ("Ekspertiz raporu dilekçe ekinde sunulmuştur EK1) ve incelenmelidir.", 1),
    ("Makbuzu işbu dilekçe ekinde sunarız (EK-2; açıklamaya bakınız).", 2),
    ("İşbu dilekçemizin 4. Ekinde sunulan emsal karar uygulanmalıdır.", 4),
])
def test_kendi_eki_sayilir(cumle, no):
    assert _ekler(_coz(_B, cumle)) == [no]


@pytest.mark.parametrize("cumle,baslik", [
    ("Gider makbuzu ekte sunulmaktadır.", "Gider makbuzu"),
    ("Emsal kararlar da işbu dilekçemiz ekinde sunulmaktadır.", "Emsal kararlar"),
    ("Ödemeye ilişkin dekontlar EK'te sunulmuştur.", "Dekontlar"),
    ("Hesap özeti ekte takdim edilmiştir.", "Hesap özeti"),
    ("Ödeme yapılmıştır (banka dekontu dilekçe ekindedir).", "Banka dekontu"),
    ("İmzaya ilişkin yazı örnekleri ekte sunulmuş olup inceleme istenir.", "Yazı örnekleri"),
])
def test_numarasiz_atif_onerilir(cumle, baslik):
    a = _coz(_B, cumle, numbered_only=True)
    assert _ekler(a) == []
    assert [x.title for x in a.suggested_annexes] == [baslik]


@pytest.mark.parametrize("cumle", [
    "Davalının ekte sunduğu fatura kabul edilemez.",
    "Davalının cevap dilekçesi ekinde sunduğu belgeler gerçeği yansıtmıyor.",
    "Önceki dilekçemiz ekinde sunulan dekontlar dikkate alınmalıdır.",
    "Ekteki delillerle sabit olan bu husus açıktır.",
    "İlgili belgeler ekte sunulmuştur.",
    "Tanık listesi ekte sunulacaktır.",
])
def test_numarasiz_oneri_uretilmeyen(cumle):
    a = _coz(_B, cumle, numbered_only=True)
    assert not a.annexes and not a.suggested_annexes


def test_numarali_atif_varsa_oneri_uretilmez():
    a = _coz(_B, "Sözleşme EK-1 olarak sunulmuştur.", "Dekontlar ekte sunulmuştur.", numbered_only=True)
    assert _ekler(a) == [1] and not a.suggested_annexes


# --- dördüncü tur: liste sonu yapıyla, sıralı öneri, başlık -----------------------------------------------------------

_LISTE = ["EKLER:", "1- Tapu senedi", "2- Yapı ruhsatı"]


@pytest.mark.parametrize("artik", [
    "Kurt Avukatlık Ortaklığı", "Gazi Bulvarı No:12 Kat:3 Konya", "Davacı Demir Lojistik Ltd. Şti.", "Davacı",
    "Hasan Er", "NOT: Asılları duruşmada gösterilecektir.", "GİZLİLİK UYARISI: Bu ileti gizlidir.",
    "Kâtip 55012 Hâkim 40321", "Açıklanan nedenlerle;", "iki nüsha olarak",
    "a) giderlerin yükletilmesine karar verilmesi", "1- Davanın kabulüne,",
])
def test_isaretli_listede_isaretsiz_satir_madde_degil(artik):
    a = _coz(_B, *_LISTE, artik)
    assert [x.title for x in a.annexes] == ["Tapu senedi", "Yapı ruhsatı"]


@pytest.mark.parametrize("ara", ["Devamı arka sayfadadır", "Dosya No: 2024/5", "Selin Kurt"])
def test_atlanan_satirdan_sonra_sirali_madde_surer(ara):
    a = _coz(_B, *_LISTE, ara, "3- Emlak vergisi makbuzu")
    assert _ekler(a) == [1, 2, 3]


def test_kirilan_madde_devami_basliga_eklenir():
    a = _coz(_B, *_LISTE, "ve krokisi")
    assert [x.title for x in a.annexes] == ["Tapu senedi", "Yapı ruhsatı ve krokisi"]


def test_isaretsiz_belge_adi_sessizce_kaybolmaz():
    a = _coz(_B, *_LISTE, "Banka dekontu")
    assert _ekler(a) == [1, 2]
    assert any("Banka dekontu" in i.message for i in a.issues)


@pytest.mark.parametrize("son", ["Mehmet Ali Kurt", "Kurt Hukuk Bürosu", "Davacı Demir A.Ş.", "Açıklanan nedenlerle;"])
def test_isaretsiz_listede_belge_olmayan_satir_listeyi_bitirir(son):
    a = _coz(_B, "EKLER:", "Tapu senedi", "Yapı ruhsatı", son, "Başka satır")
    assert [x.title for x in a.annexes] == ["Tapu senedi", "Yapı ruhsatı"]


@pytest.mark.parametrize("cumle,nolar", [
    ("Mesai çizelgeleri 3 sayılı ekte, izin formları 4 sayılı ekte görülür.", [3, 4]),
])
def test_n_sayili_ekte_dogrudan_sayilir(cumle, nolar):
    # kullanıcı kararı (23.12): "N sayılı / numaralı ekte" kendi ekimizse sorulmadan sayılır
    a = _coz(_B, cumle)
    assert _ekler(a) == nolar and _adaylar(a) == []


@pytest.mark.parametrize("cumle,nolar", [
    ("Ödeme ek-1 puantaj cetveli ve ek-2 havale dekontu ile sabittir.", [1, 2]),
    ("Teslim fişi işbu dilekçenin 1 numaralı ekidir.", [1]),
])
def test_kacan_numarali_atiflar(cumle, nolar):
    assert _ekler(_coz(_B, cumle)) == nolar


@pytest.mark.parametrize("cumle,basliklar", [
    ("Depo sayım tutanağını, sevk fişini ve gümrük beyannamesini ekte sunuyoruz.",
     ["Depo sayım tutanağı", "Sevk fişi", "Gümrük beyannamesi"]),
    ("Servis formu ile onarım faturası dilekçemiz ekinde mahkemenize sunulmaktadır.",
     ["Servis formu", "Onarım faturası"]),
    ("İlişikte vekaletnamemi ve sağlık raporunu sunuyorum.", ["Vekaletname", "Sağlık raporu"]),
    ("Gider makbuzu ilişikte arz olunur.", ["Gider makbuzu"]),
])
def test_sirali_oneri_ve_yalin_baslik(cumle, basliklar):
    a = _coz(_B, cumle, numbered_only=True)
    assert [x.title for x in a.suggested_annexes] == basliklar


@pytest.mark.parametrize("cumle", [
    "Vergi Dairesi, yazısının ekinde mükellefiyet kaydını göndermiştir.",
    "Cevaplarımızı ve beyanlarımızı sunuyoruz.",
])
def test_sirali_oneri_uretilmeyen(cumle):
    assert not _coz(_B, cumle, numbered_only=True).suggested_annexes


@pytest.mark.parametrize("cumle,baslik", [
    ("EK-1 olarak sözleşme sunulmuştur.", "Sözleşme"),
    ("Kira sözleşmesi (EK-2; açıklama kısmında görülmektedir).", "Kira sözleşmesi"),
    ("İşbu dilekçemizin 3. Ekinde sunulan Yargıtay kararına konu olay benzerdir.", "Yargıtay kararı"),
    ("Müvekkile ait hesap hareketleri 2 numaralı ek olarak sunulmuştur.", "Hesap hareketleri"),
    ("Vardiya çizelgesi işbu dilekçenin 1 numaralı ekidir.", "Vardiya çizelgesi"),
])
def test_baslik_kalitesi(cumle, baslik):
    assert [x.title for x in _coz(_B, cumle).annexes] == [baslik]


@pytest.mark.parametrize("notu", [
    "(Celbi talep olunur).", "(Getirtilmesi talep olunur)", "(Müzekkere yazılması talep olunur).",
    "(İncelenmesi talep olunur).", "(Ekte).", "(ekte sunulmuştur)", "(dosyada mevcuttur)",
])
def test_parantezli_not_listeyi_dusurmez_ve_basliga_girmez(notu):
    a = _coz(_B, "DELİLLER:", f"Tapu Kaydı: Bursa 4 ada. {notu}", f"Fatura {notu}")
    assert [x.title for x in a.annexes] == ["Tapu Kaydı: Bursa 4 ada", "Fatura"]


@pytest.mark.parametrize("ilk", ["Banka kayıtları celbi talep olunur", "Kamera görüntülerinin celbi talep olunur."])
def test_parantezsiz_delil_istegi_listeyi_dusurmez(ilk):
    a = _coz(_B, "DELİLLER:", ilk, "Tapu kaydı", "Fatura")
    assert _ekler(a) == [1, 2, 3]


@pytest.mark.parametrize("baslik", ["Ek:", "EKİ:"])
def test_tekil_baslik_notlu_maddeler(baslik):
    a = _coz(_B, baslik, "• Mirasçılık belgesi (Celbi talep olunur).", "• İmza sirküleri (dosyada mevcuttur)")
    assert [x.title for x in a.annexes] == ["Mirasçılık belgesi", "İmza sirküleri"]


def test_ilk_satirda_kapanis_sanilirsa_sessiz_kalinmaz():
    a = _coz(_B, "EKLER:", "Yukarıda belirtilen dekont kayıtları", "Fatura")
    assert a.annexes or a.issues
