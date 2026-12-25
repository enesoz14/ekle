"""Dilekçe ek-atfı tespiti K5 (liste başlıkları) + K6 (yeni etiket biçimleri).

K5: "IV. DELİLLER", "HUKUKİ SEBEPLER VE DELİLLER", "SUNULAN DELİLLER", "DELİLLER (HMK m.194 vd.)" gibi başlıklar, başlıkla
aynı satırdaki virgüllü/numaralı liste, belge dışı delillerin (tanık, keşif, yemin…) elenmesi.
K6: "Delil N", "Delil No: N", "Belge-N", "Ek Belge N", "Ekler: 1, 2", "EK/1", "Ek No:1", "N No.lu ek", "N. ek", "ek-1", "[EK-1]"
biçimleri KURAL yoluna alınır; "Delil N" ile "Ek N" ayrı numara aileleridir; docx_updater biçimi koruyarak yeniden numaralar.
Ollama gerekmez (yalnız kural yolu).
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from docx import Document

from src import ayarlar
from src.models.schemas import FileType, ReferenceKind
from src.parsers import docx_updater as du
from src.parsers import petition_analyzer as pa


def _an(paras, **kw):
    return pa.analyze_paragraphs(list(paras), Path("x.docx"), FileType.DOCX, use_llm=False, **kw)


def _nums(a):
    return sorted(x.annex_number for x in a.annexes)


def _titles(a):
    return {x.annex_number: x.title for x in a.annexes}


def _cand(a):
    return sorted({r.annex_number for r in a.candidate_references if r.char_start != r.char_end})


# =========================================================================== K5: başlık tanıma

@pytest.mark.parametrize("head", [
    "DELİLLER", "Deliller:", "DELİLLER :", "IV. DELİLLER", "4- DELİLLER:", "D) DELİLLER", "C. DELİLLER VE EKLER", "A- EKLER",
    "• DELİLLER", "V- DELİLLER VE EKLER", "VII. DELİL LİSTEMİZ:", "EK LİSTESİ", "EKLER LİSTESİ", "EKLER (BELGELER):",
    "SUNULAN DELİLLER", "SUNDUĞUMUZ DELİLLER", "DELİLLERİMİZ", "DAVACININ DELİLLERİ:", "DELİL VE BELGELER",
    "DELİL LİSTESİ VE EKLER:", "DELİLLER (HMK m.194 vd.):", "DELİLLER (HMK 194)", "HUKUKİ DELİLLER",
    "HUKUKİ SEBEPLER VE DELİLLER", "HUKUKİ SEBEPLER VE DELİLLER:", "DELİLLER VE HUKUKİ SEBEPLER",
    "DELİLLER VE HUKUKİ NEDENLER", "4. DELİLLER VE HUKUKİ SEBEPLER", "Delil Listesi",
])
def test_baslik_taninir(head):
    assert pa._parse_heading(head) is not None, head


@pytest.mark.parametrize("text", [
    "HUKUKİ SEBEPLER", "HUKUKİ SEBEPLER:", "SONUÇ VE İSTEM", "KONU:", "EK:", "deliller:",
    "Deliller aşağıda gösterilmiştir.", "Davacı deliller listesini sunmuştur.", "DELİLLERİN TOPLANMASI",
    "DELİLLER VE SAYIN MAHKEMENİN", "Delillerin değerlendirilmesinde hata yapılmıştır.",
    "Deliller: Yukarıda açıklanan nedenlerle davanın kabulüne karar verilmesi gerekir.",
    "EKLER: Ekte sunulmuştur.",
])
def test_baslik_degildir(text):
    assert pa._parse_heading(text) is None, text


def test_baslik_satir_ici_kalan_metin_ofseti():
    p = "IV. DELİLLER : Kira sözleşmesi, ihtarname."
    h = pa._parse_heading(p)
    assert h is not None and p[h.rest_off:] == h.rest and h.rest.strip().startswith("Kira")


@pytest.mark.parametrize("paras, expected_titles", [
    (["Davalı ödememiştir.", "IV. DELİLLER", "1- Kira sözleşmesi", "2- İhtarname", "SONUÇ VE İSTEM"],
     {1: "Kira sözleşmesi", 2: "İhtarname"}),
    (["Davalı ödememiştir.", "4- DELİLLER:", "1- Kira sözleşmesi", "2- İhtarname", "3- Tebligat mazbatası", "SONUÇ"],
     {1: "Kira sözleşmesi", 2: "İhtarname", 3: "Tebligat mazbatası"}),
    (["Zarar.", "D) DELİLLER", "1- Ticari defter kayıtları", "2- Banka hesap özeti", "SONUÇ"],
     {1: "Ticari defter kayıtları", 2: "Banka hesap özeti"}),
    (["Zarar.", "HUKUKİ SEBEPLER VE DELİLLER:", "1- Kaza tespit tutanağı", "2- Araç hasar fotoğrafları", "3- Eksper raporu", "SONUÇ"],
     {1: "Kaza tespit tutanağı", 2: "Araç hasar fotoğrafları", 3: "Eksper raporu"}),
    (["Alacak.", "DELİLLER VE HUKUKİ SEBEPLER:", "1- İhtarname", "2- Ödeme dekontları", "SONUÇ"],
     {1: "İhtarname", 2: "Ödeme dekontları"}),
    (["İşçilik.", "SUNULAN DELİLLER:", "1- İş sözleşmesi", "2- Ücret bordroları", "SONUÇ"],
     {1: "İş sözleşmesi", 2: "Ücret bordroları"}),
    (["Fatura.", "DELİL LİSTESİ VE EKLER:", "1- Sigorta poliçesi", "2- Hasar ihbar formu", "SONUÇ"],
     {1: "Sigorta poliçesi", 2: "Hasar ihbar formu"}),
    (["Bayilik.", "DELİLLER (HMK m.194 vd.):", "1- Bayilik sözleşmesi", "SONUÇ"], {1: "Bayilik sözleşmesi"}),
    (["Borç.", "DELİL VE BELGELER:", "1- Cari hesap ekstresi", "2- Fatura örnekleri", "SONUÇ"],
     {1: "Cari hesap ekstresi", 2: "Fatura örnekleri"}),
    (["Borç.", "EK LİSTESİ:", "1- E-posta yazışmaları", "2- Mesaj kayıtları", "SONUÇ"],
     {1: "E-posta yazışmaları", 2: "Mesaj kayıtları"}),
    (["Elatma.", "DAVACININ DELİLLERİ:", "1- Tapu kaydı", "2- Kadastro paftası", "3- Keşif tutanağı örneği", "SONUÇ"],
     {1: "Tapu kaydı", 2: "Kadastro paftası", 3: "Keşif tutanağı örneği"}),
])
def test_baslik_cesitleri_liste_maddeleri(paras, expected_titles):
    a = _an(paras)
    assert a.evidence_list_paragraph_range is not None
    assert _titles(a) == expected_titles
    assert a.proposed_fix is None and a.issues == []


def test_hukuki_sebepler_tek_basina_liste_degil_ve_listeyi_bitirir():
    a = _an(["Alacak.", "DELİLLER", "1- Sözleşme", "HUKUKİ SEBEPLER", "2- TBK m.315", "SONUÇ"])
    assert _nums(a) == [1]
    b = _an(["Alacak.", "HUKUKİ SEBEPLER", "6098 sayılı TBK ve HMK", "SONUÇ VE İSTEM"])
    assert b.annexes == [] and b.evidence_list_paragraph_range is None


def test_birlesik_baslikta_yasa_maddeleri_belge_sayilmaz():
    a = _an(["Alacak.", "HUKUKİ SEBEPLER VE DELİLLER:", "6098 sayılı TBK m. 315", "1- Kira sözleşmesi", "2- İhtarname", "SONUÇ"])
    assert _titles(a) == {1: "Kira sözleşmesi", 2: "İhtarname"}


def test_govdede_gecen_deliller_baslik_sayilmaz():
    a = _an(["Deliller aşağıda gösterilmiştir.", "Davacı deliller listesini sunmuştur.", "Sözleşme (EK-1) ile sabittir."])
    assert a.evidence_list_paragraph_range is None and _nums(a) == [1]


# --------------------------------------------------------------------------- satır içi liste (S9, S20)

@pytest.mark.parametrize("paras, expected_titles", [
    (["Davalı ödememiştir.", "DELİLLER : Kira sözleşmesi, ihtarname, banka kayıtları, tanık ve her türlü yasal delil."],
     {1: "Kira sözleşmesi", 2: "İhtarname", 3: "Banka kayıtları"}),
    (["Taşınmaz.", "DELİLLER: Tapu kaydı, nüfus kayıt örneği, bilirkişi incelemesi, keşif."],
     {1: "Tapu kaydı", 2: "Nüfus kayıt örneği"}),
    (["Mal bedeli.", "EKLER: Fatura suretleri, irsaliyeler, cari hesap ekstresi."],
     {1: "Fatura suretleri", 2: "İrsaliyeler", 3: "Cari hesap ekstresi"}),
    (["Alacak.", "DELİLLER: 1- Kira sözleşmesi 2- İhtarname 3- Banka dekontları 4- Tanık beyanları"],
     {1: "Kira sözleşmesi", 2: "İhtarname", 3: "Banka dekontları"}),
    (["Zarar.", "Deliller: Sigorta poliçesi; hasar ihbar formu; eksper raporu; yemin."],
     {1: "Sigorta poliçesi", 2: "Hasar ihbar formu", 3: "Eksper raporu"}),
    (["Defter.", "DELİL LİSTESİ: a) Ticari defterler b) Banka hesap özetleri c) Sevk irsaliyeleri"],
     {1: "Ticari defterler", 2: "Banka hesap özetleri", 3: "Sevk irsaliyeleri"}),
    (["İşçilik.", "DELİLLER (HMK m.194): iş sözleşmesi, ücret bordroları, SGK hizmet dökümü, tanık."],
     {1: "İş sözleşmesi", 2: "Ücret bordroları", 3: "SGK hizmet dökümü"}),
    (["Takip.", "SUNULAN DELİLLER: Ödeme emri, tebligat mazbatası, itiraz dilekçesi."],
     {1: "Ödeme emri", 2: "Tebligat mazbatası", 3: "İtiraz dilekçesi"}),
    (["Kaza.", "DELİLLER: Kaza tespit tutanağı, trafik kaza krokisi, araç fotoğrafları, ekspertiz raporu, tanık, bilirkişi, keşif."],
     {1: "Kaza tespit tutanağı", 2: "Trafik kaza krokisi", 3: "Araç fotoğrafları", 4: "Ekspertiz raporu"}),
    (["Mal.", "EK LİSTESİ: Teslim tutanağı, fatura, sevk irsaliyesi."],
     {1: "Teslim tutanağı", 2: "Fatura", 3: "Sevk irsaliyesi"}),
    (["Borç.", "DELİLLER: Kira sözleşmesi ve ihtarname."], {1: "Kira sözleşmesi", 2: "İhtarname"}),
])
def test_satir_ici_liste_maddelere_ayrilir(paras, expected_titles):
    a = _an(paras)
    assert _titles(a) == expected_titles
    assert a.evidence_list_paragraph_range == (1, 1)
    assert a.issues == [] and a.proposed_fix is None


def test_satir_ici_listede_parantez_ici_virgul_bolmez():
    a = _an(["Borç.", "DELİLLER: Tapu kaydı, kira sözleşmesi (12.03.2024, 3 sayfa), tanık."])
    assert _titles(a) == {1: "Tapu kaydı", 2: "Kira sözleşmesi (12.03.2024, 3 sayfa)"}


def test_satir_ici_liste_belge_disi_maddeler_numara_atlatmaz():
    a = _an(["Borç.", "DELİLLER: Sözleşme, tanık, fatura, yemin, ekstre."])
    assert _titles(a) == {1: "Sözleşme", 2: "Fatura", 3: "Ekstre"}   # tanık/yemin sıra almaz


@pytest.mark.parametrize("paras, expected_titles", [
    (["Davalı ödememiştir.", "DELİLLER", "Kira sözleşmesi, ihtarname, banka kayıtları, tanık ve her türlü yasal delil.", "SONUÇ VE İSTEM"],
     {1: "Kira sözleşmesi", 2: "İhtarname", 3: "Banka kayıtları"}),
    (["Tahliye.", "DELİLLER:", "Tapu kaydı, kira sözleşmesi, ihtarname, tebligat mazbatası, keşif, tanık.", "SONUÇ"],
     {1: "Tapu kaydı", 2: "Kira sözleşmesi", 3: "İhtarname", 4: "Tebligat mazbatası"}),
    (["Ödünç.", "DELİLLER", "Senet, banka dekontu, yazışma kayıtları, yemin, tanık.", "SONUÇ"],
     {1: "Senet", 2: "Banka dekontu", 3: "Yazışma kayıtları"}),
    (["Haksız ihbar.", "DELİLLER VE EKLER:", "İhbar yazısı, e-posta kayıtları, görüntü kayıtları, tanık.", "SONUÇ VE İSTEM"],
     {1: "İhbar yazısı", 2: "E-posta kayıtları", 3: "Görüntü kayıtları"}),
])
def test_basligin_altindaki_tek_satirlik_virgullu_liste(paras, expected_titles):
    a = _an(paras)
    assert _titles(a) == expected_titles and a.evidence_list_paragraph_range is not None


def test_basligin_altindaki_ayri_satirli_liste_degismez():
    """Çok satırlı (numarasız) liste eskisi gibi: her satır bir madde; satırdaki virgül maddeyi bölmez."""
    a = _an(["Borç.", "DELİLLER", "Kira sözleşmesi", "İhtarname, tebligat", "Banka kayıtları", "SONUÇ"])
    assert _titles(a) == {1: "Kira sözleşmesi", 2: "İhtarname, tebligat", 3: "Banka kayıtları"}


def test_satir_ici_evidence_list_atfi_basligin_gercek_konumunu_gosterir():
    paras = ["Borç.", "DELİLLER: 1- Kira sözleşmesi 2- İhtarname."]
    a = _an(paras)
    refs = [r for x in a.annexes for r in x.references if r.kind == ReferenceKind.EVIDENCE_LIST]
    assert sorted(r.raw_text for r in refs) == ["1", "2"]
    for r in refs:
        assert paras[r.paragraph_index][r.char_start:r.char_end] == r.raw_text
    b = _an(["Borç.", "DELİLLER: Kira sözleşmesi, ihtarname."])
    for x in b.annexes:
        r = x.references[0]
        assert b.paragraphs[r.paragraph_index][r.char_start:r.char_end] == r.raw_text


def test_satir_ici_numarali_liste_ek_atiflariyla_eslesir_ve_numara_onerisi_cikmaz():
    a = _an(["Sözleşme (EK-1) ve ihtarname (EK-2) sunulmuştur.", "DELİLLER: 1- Sözleşme 2- İhtarname"])
    assert _nums(a) == [1, 2] and a.issues == [] and a.proposed_fix is None
    assert all(x.in_evidence_list for x in a.annexes)


def test_pdf_satirlari_satir_ici_baslik_ve_liste_paragrafi():
    lines = ["Davalı borcunu ödememiştir.", "IV. DELİLLER : Kira sözleşmesi, ihtarname,", "banka kayıtları, tanık ve her türlü yasal delil.",
             "SONUÇ VE İSTEM"]
    paras = pa._lines_to_paragraphs(lines)
    assert paras[1].startswith("IV. DELİLLER") and paras[1].endswith("yasal delil.")
    a = _an(paras)
    assert _nums(a) == [1, 2, 3]


def test_pdf_baslik_tek_basina_sonraki_satir_yeni_paragraf():
    paras = pa._lines_to_paragraphs(["Davanın kabulü.", "DELİLLER", "Fatura, irsaliye", "ve ekstre.", "SAYGILARIMLA"])
    assert paras == ["Davanın kabulü.", "DELİLLER", "Fatura, irsaliye ve ekstre.", "SAYGILARIMLA"]
    assert _nums(_an(paras)) == [1, 2, 3]


def test_belge_disi_deliller_eleme():
    for t in ("Tanık beyanları", "Keşif", "Bilirkişi incelemesi", "Yemin", "İsticvap", "Her türlü yasal delil", "Sair deliller",
              "Karşı delil", "Karşı deliller", "Tanık ve her türlü yasal delil"):
        assert pa._is_non_doc(t), t
    for t in ("Bilirkişi raporu", "Keşif tutanağı örneği", "Tanık ifade tutanağı", "Kira sözleşmesi"):
        assert not pa._is_non_doc(t), t


# =========================================================================== K6: yeni etiket biçimleri

@pytest.mark.parametrize("paras, expected", [
    (["Kira alacağı sözleşmeyle sabittir (Delil 1).", "Temerrüt ihtarla oluşmuştur (Delil 2)."], [1, 2]),
    (["İş sözleşmesi (Delil No: 1) ve bordrolar (Delil No: 2) dosyaya sunulmuştur."], [1, 2]),
    (["Banka dekontu (Delil-1), ihtarname (Delil-2) ve tebligat (Delil-3) sunulmuştur."], [1, 2, 3]),
    (["Fotoğraflar Delil 1 olarak, tutanak ise Delil 2 olarak sunulmuştur."], [1, 2]),
    (["Sigorta poliçesi Delil No:1, hasar dosyası ise Delil No:2'dir."], [1, 2]),
    (["Faturalar (DELİL-1) kapsamında, dekontlar (DELİL-2) kapsamında değerlendirilmelidir."], [1, 2]),
    (["Kayıtlar (Delil 1 ve 2) olarak sunulmuştur."], [1, 2]),
    (["Ticari defterler Delil 1'de, ödeme planı Delil 2'de yer almaktadır."], [1, 2]),
    (["Yazışmalar Delil 1–3 arasında toplanmıştır."], [1, 2, 3]),
    (["Sözleşme (Belge-1) ile ihtarname (Belge-2) sunulmuştur."], [1, 2]),
    (["Kayıtlar (Ek Belge 1) ve (Ek Belge 2) olarak dosyadadır."], [1, 2]),
    (["Yazışmalar (Ek-Belge 1), hesap dökümü (Ek-Belge 2) olarak sunulmuştur."], [1, 2]),
    (["Dekontlar (Ekler: 1, 2) ile ispatlanmıştır."], [1, 2]),
    (["Faturalar (Ekler 1-3) ile ispatlanmıştır."], [1, 2, 3]),
    (["Faturalar (Ekler: 1-4) olarak sunulmuştur."], [1, 2, 3, 4]),
    (["Sözleşme (Ekler: 1 ve 2) ile sabittir."], [1, 2]),
    (["Sözleşme (EK/1) ile sabittir.", "İhtarname (EK/2) ile bildirilmiştir."], [1, 2]),
    (["Kira sözleşmesi Ek No:1 ile sabittir. İhtarname Ek No:2 ile bildirilmiştir."], [1, 2]),
    (["Teslim tutanağı Ek No. 1'de görülmektedir.", "Fatura Ek No. 2'de yer alır."], [1, 2]),
    (["Banka kaydı ek no 1 ile, ödeme emri ek no 2 ile sunulmuştur."], [1, 2]),
    (["Sözleşme (Ek-No: 1) ve ihtarname (Ek-No: 2) sunulmuştur."], [1, 2]),
    (["Sözleşme 1 No.lu ek ile sabittir.", "İhtarname 2 No.lu ek olarak sunulmuştur."], [1, 2]),
    (["Çek örnekleri 1 No.lu Ek’te, senet örnekleri 2 No.lu Ek’tedir."], [1, 2]),
    (["Sözleşme 1 nolu ek, ihtarname 2 numaralı ek, dekont 3 sayılı ek olarak sunulmuştur."], [1, 2, 3]),
    (["Sözleşme 1. ek olarak, ihtarname 2. ek olarak sunulmuştur."], [1, 2]),
    (["Sözleşme ek-1 olarak sunulmuştur.", "İhtarname ek-2 ile sabittir."], [1, 2]),
    (["Dekont ek.1, fatura ek.2 olarak dosyadadır."], [1, 2]),
    (["Tutanaklar ek-1 ve ek-2'de yer almaktadır."], [1, 2]),
    (["Banka kayıtları ek–1 niteliğindedir; ödeme emri ek–2 niteliğindedir."], [1, 2]),
    (["Teknik rapor ek-1 uyarınca düzenlenmiş olup ölçüm sonuçları ek-2'dedir."], [1, 2]),
    (["Müvekkile ait fatura ek-1 olup ödeme ek-2 ile yapılmıştır."], [1, 2]),
    (["Sözleşme ek 1'de, ihtarname ek 2'de yer almaktadır."], [1, 2]),
    (["Sözleşme [EK-1] ile sabittir.", "İhtarname [EK-2] ile sabittir."], [1, 2]),
    (["Fatura bedeli [Ek-1: Fatura] ile ispatlanmıştır."], [1]),
    (["Teslim tutanağı [Ek 1 – Tutanak] olarak sunulmuştur.", "Banka dekontu [Ek 2 – Dekont] olarak sunulmuştur."], [1, 2]),
    (["Hesap ekstreleri [EK-1] ve [EK-2] arasında karşılaştırılmıştır."], [1, 2]),
    (["Faturalar [EK 1], [EK 2] ve [EK 3]'te gösterilmiştir."], [1, 2, 3]),
    (["Kira sözleşmesi [EK-1: Kira Sözleşmesi] ile taraflar arasında sabittir."], [1]),
])
def test_yeni_etiket_bicimleri_kural_yolunda_ek_olur(paras, expected):
    a = _an(paras)
    assert _nums(a) == expected, paras
    assert a.candidate_references == [] and a.foreign_references == []   # aynı atıf hem kural hem aday olmaz
    for x in a.annexes:
        for r in x.references:
            if r.kind == ReferenceKind.INLINE_TAG and r.raw_text:
                assert a.paragraphs[r.paragraph_index][r.char_start:r.char_end] == r.raw_text
                assert str(r.annex_number) in r.raw_text


def test_koseli_parantez_baslik_ipucu_ek_basligi_olur():
    a = _an(["Kira sözleşmesi [EK-1: Kira Sözleşmesi] ile sabittir."])
    assert _titles(a)[1].lower().startswith("kira sözleşmesi")


@pytest.mark.parametrize("text", [
    "[BURAYA EK-2 KOYUNUZ] Fatura bedeli ödenmemiştir.",
    "Bu bölüme [Ek-3 buraya eklenecek] notu düşülmüştür.",
    "Fatura [Ek-3: buraya fatura eklenecek] denilmiştir.",
    "Fatura [Delil 2 koyunuz] denilmiştir.",
])
def test_taslak_notu_kural_yolunda_ek_olmaz(text):
    a = _an(["Başlık.", text])
    assert a.annexes == []
    assert not any("BURAYA" in r.raw_text for r in a.candidate_references)


@pytest.mark.parametrize("text", [
    "Ek 3 gün süre verilmiştir; ek 3 adet sunuldu; ek 2 sayfa; delil 3 adet.",
    "Delil 3 gün içinde sunulacaktır; Delil 5 adet çoğaltılacaktır.",
    "Belge 2 nüsha; Belge 3 sayfa; Belge 4 Mayıs tarihli.",
    "Kanunun Ek 2. maddesi uyarınca; ek 5. madde gereği; ek 2'nci madde.",
    "1 numaralı ek protokol ile 2 nolu ek sözleşme ve 3 sayılı ek protokol imzalanmıştır.",
    "Belge No: 12345 sayılı evrak; belge no 123; Belge 2024 yılında.",
    "Belge 7 numaralı dairede muhafaza edilmektedir; Delil 7 numaralı dairede.",
    "2. Ek sözleşme yapılmıştır.", "Bilirkişi 3. Ek Rapor sunmuştur.", "16.11.2023 tarihli 1. Ek rapor sunulmuştur.",
    "Ek olarak 3 delil sunulmuştur.", "Ekler aşağıdadır; ekler 3 sayfadır.",
    "Ek sözleşme, ek karar ve ek ödeme yapılmıştır.",
])
def test_tuzaklar_ek_olmaz(text):
    a = _an(["Başlık satırı.", text])
    assert a.annexes == [], text
    assert a.foreign_references == [], text


def test_n_nokta_ek_yalniz_guclu_baglamda():
    assert _nums(_an(["Fatura 3. ek olarak sunulmuştur."])) == [3]
    assert _nums(_an(["Fatura 3. ek'te yer alır."])) == [3]
    assert _nums(_an(["Bu durum 3. ek uyarınca değerlendirilmiştir."])) == [3]
    assert _nums(_an(["Davacı 2. ek bilirkişi raporu sundu."])) == []
    assert _nums(_an(["3. ek sözleşme imzalanmıştır."])) == []


def test_kucuk_harf_ek_bosluklu_baglamsiz_kural_olmaz_ama_kapatilmaz():
    """"ek 1" (küçük harf, ayırıcısız, kesme eksiz) güvenilir değildir: ek sayılmaz; ağ aday olarak sorar."""
    a = _an(["Sözleşme ek 1 ile sabittir."])
    assert a.annexes == []
    assert _cand(a) == [1]


# --------------------------------------------------------------------------- numara aileleri

def test_delil_ve_ek_ayri_aile_karismaz_delil_aday_olur():
    a = _an(["Sözleşme (Delil 1) ve fatura (Delil 2) ile sabittir.", "İhtarname (EK-1) ve dekont (EK-2) sunulmuştur."])
    assert _nums(a) == [1, 2]
    assert all("EK" in r.raw_text for x in a.annexes for r in x.references)
    assert _cand(a) == [1, 2]
    assert [r.raw_text for r in a.candidate_references] == ["Delil 1", "Delil 2"]
    assert a.issues == [] and a.proposed_fix is None   # sahte mükerrer / sıra uyarısı / numara önerisi yok


def test_delil_ve_ek_ayni_numaralar_mukerrer_uyarisi_uretmez():
    a = _an(["Sözleşme (Ek-1) ve (Delil 1) ile sabittir.", "Fatura (Ek-2) ve (Delil 2) sunulmuştur."])
    assert _nums(a) == [1, 2] and a.issues == [] and a.proposed_fix is None
    assert _cand(a) == [1, 2]


def test_delil_ailesi_tek_basina_normal_ek_gibi_islenir():
    a = _an(["Fatura (Delil 2) ile; sözleşme (Delil 1) ile sabittir."])
    assert _nums(a) == [1, 2] and a.candidate_references == []
    assert [i.type.value for i in a.issues] == ["out_of_order"]
    assert a.proposed_fix is not None and a.proposed_fix.mapping == {2: 1, 1: 2}


def test_ek_ailesi_tek_basina_degismedi():
    a = _an(["Fatura (Ek-2) ile; sözleşme (Ek-1) ile sabittir."])
    assert _nums(a) == [1, 2] and [i.type.value for i in a.issues] == ["out_of_order"]


def test_karisik_ailede_kullanici_delil_adayini_onaylarsa_ek_olur():
    paras = ["Sözleşme (Delil 1) ile sabittir.", "İhtarname (EK-1) sunulmuştur."]
    a = _an(paras)
    assert _cand(a) == [1] and _nums(a) == [1]
    key = pa.candidate_key(a, a.candidate_references[0])
    b = _an(paras, include_foreign={key})
    assert not b.candidate_references and _nums(b) == [1, 1]   # kullanıcı kararı: ikisi de ek (mükerrer numara uyarısı doğal)


def test_ek_ve_delil_ayni_grupta_birlesmez():
    a = _an(["Belgeler (Ek 1 ve Delil 2) ile sabittir."])
    assert _nums(a) == [1] and _cand(a) == [2]


def test_yabanci_belge_biciminde_delil_sorulur_kendi_eki_sayilmaz():
    a = _an(["Sözleşmenin Delil-2'si uyarınca borç doğmuştur.", "Fatura (Delil 1) sunulmuştur."])
    assert _nums(a) == [1]
    assert [r.annex_number for r in a.foreign_references] == [2] and a.foreign_references[0].raw_text == "Delil-2"
    assert a.candidate_references == []
    b = _an(["Sözleşmenin Ek-2'si uyarınca; Teknik Şartnamenin Delil 3'ü; Fatura (Ek-1)."])
    assert _nums(b) == [1] and sorted(r.annex_number for r in b.foreign_references) == [2, 3]


def test_yabanci_delil_ile_ek_ayri_ailede_sayilmaz():
    """Başka belgenin eki yalnız soruluyorsa kendi ailesine katılmaz: tek aile (Delil) normal işlenir."""
    a = _an(["Sözleşmenin Ek-2'si uyarınca borç doğmuştur.", "Fatura (Delil 1) ve ihtar (Delil 2) sunulmuştur."])
    assert _nums(a) == [1, 2] and a.candidate_references == []
    assert [r.annex_number for r in a.foreign_references] == [2]


def test_aday_ve_kural_atiflari_ust_uste_binmez():
    paras = ["Sözleşme (Delil 1), ihtar ek-2 ve dekont Ek-3 ile; fatura (Ek (4)) ve kayıt EK_5 ile; 6 nolu ek ve 7. ek olarak."]
    a = _an(paras)
    taken = [(r.char_start, r.char_end) for x in a.annexes for r in x.references if r.kind == ReferenceKind.INLINE_TAG and r.raw_text]
    for c in a.candidate_references:
        assert not any(c.char_start < tb and c.char_end > ta for ta, tb in taken), c.raw_text


# --------------------------------------------------------------------------- K6: docx_updater

def _docx(path, paras):
    d = Document()
    for p in paras:
        d.add_paragraph(p)
    d.save(str(path))
    return path


@pytest.mark.parametrize("src_text, expected_text", [
    ("Fatura (Delil 2) ile; sözleşme (Delil 1) ile sabittir.", "Fatura (Delil 1) ile; sözleşme (Delil 2) ile sabittir."),
    ("Fatura (Delil No: 2) ile; sözleşme (Delil No: 1) ile sabittir.", "Fatura (Delil No: 1) ile; sözleşme (Delil No: 2) ile sabittir."),
    ("Fatura Delil-2 olarak; sözleşme Delil-1 olarak sunulmuştur.", "Fatura Delil-1 olarak; sözleşme Delil-2 olarak sunulmuştur."),
    ("Fatura (Belge-2) ile; sözleşme (Belge-1) ile sabittir.", "Fatura (Belge-1) ile; sözleşme (Belge-2) ile sabittir."),
    ("Fatura (Ek Belge 2) ile; sözleşme (Ek Belge 1) ile sabittir.", "Fatura (Ek Belge 1) ile; sözleşme (Ek Belge 2) ile sabittir."),
    ("Fatura (EK/2) ile; sözleşme (EK/1) ile sabittir.", "Fatura (EK/1) ile; sözleşme (EK/2) ile sabittir."),
    ("Fatura Ek No:2 ile; sözleşme Ek No:1 ile sabittir.", "Fatura Ek No:1 ile; sözleşme Ek No:2 ile sabittir."),
    ("Fatura 2 No.lu ek ile; sözleşme 1 No.lu ek ile sabittir.", "Fatura 1 No.lu ek ile; sözleşme 2 No.lu ek ile sabittir."),
    ("Fatura 2 nolu ek ile; sözleşme 1 numaralı ek ile sabittir.", "Fatura 1 nolu ek ile; sözleşme 2 numaralı ek ile sabittir."),
    ("Fatura 2. ek olarak; sözleşme 1. ek olarak sunulmuştur.", "Fatura 1. ek olarak; sözleşme 2. ek olarak sunulmuştur."),
    ("Fatura ek-2 olarak; sözleşme ek-1 olarak sunulmuştur.", "Fatura ek-1 olarak; sözleşme ek-2 olarak sunulmuştur."),
    ("Fatura ek.2 olarak; sözleşme ek.1 olarak sunulmuştur.", "Fatura ek.1 olarak; sözleşme ek.2 olarak sunulmuştur."),
    ("Fatura [EK-2] ile; sözleşme [EK-1] ile sabittir.", "Fatura [EK-1] ile; sözleşme [EK-2] ile sabittir."),
    ("Fatura [Ek-2: Fatura] ile; sözleşme [Ek-1: Sözleşme] ile sabittir.", "Fatura [Ek-1: Fatura] ile; sözleşme [Ek-2: Sözleşme] ile sabittir."),
    ("Fatura (Ekler: 3, 4) ile; sözleşme (Ekler: 1, 2) ile sabittir.", "Fatura (Ekler: 1, 2) ile; sözleşme (Ekler: 3, 4) ile sabittir."),
])
def test_docx_updater_yeni_bicimleri_bicimini_koruyarak_yeniden_numaralar(tmp_path, src_text, expected_text):
    src = _docx(tmp_path / "in.docx", [src_text])
    a = pa.analyze_petition(src, use_llm=False, ocr_quotes=False)
    assert a.proposed_fix is not None and not a.proposed_fix.is_noop, src_text
    out = du.apply_numbering_fix(src, a, a.proposed_fix, tmp_path / "out.docx")
    paras = [p.text for p in Document(str(out)).paragraphs]
    assert paras == [expected_text]
    # düzeltilmiş dilekçe tekrar analiz edilince sıra uyarısı kalmaz
    b = pa.analyze_petition(out, use_llm=False, ocr_quotes=False)
    assert b.issues == [] and b.proposed_fix is None


def test_docx_updater_satir_ici_numarali_liste_numaralarini_gunceller(tmp_path):
    src = _docx(tmp_path / "in.docx", ["Fatura (EK-2) ile; sözleşme (EK-1) ile sabittir.", "DELİLLER: 1- Sözleşme 2- Fatura"])
    a = pa.analyze_petition(src, use_llm=False, ocr_quotes=False)
    assert a.proposed_fix is not None
    out = du.apply_numbering_fix(src, a, a.proposed_fix, tmp_path / "out.docx")
    paras = [p.text for p in Document(str(out)).paragraphs]
    assert paras[0] == "Fatura (EK-1) ile; sözleşme (EK-2) ile sabittir."
    assert paras[1] == "DELİLLER: 1- Fatura 2- Sözleşme" or paras[1] == "DELİLLER: 2- Sözleşme 1- Fatura"


def test_docx_updater_delil_ailesi_karisik_dilekcede_delil_yazisina_dokunmaz(tmp_path):
    src = _docx(tmp_path / "in.docx", ["Fatura (EK-2) ile; sözleşme (EK-1) ile; kayıt (Delil 7) ile sabittir."])
    a = pa.analyze_petition(src, use_llm=False, ocr_quotes=False)
    assert _cand(a) == [7]
    out = du.apply_numbering_fix(src, a, a.proposed_fix, tmp_path / "out.docx")
    assert [p.text for p in Document(str(out)).paragraphs] == ["Fatura (EK-1) ile; sözleşme (EK-2) ile; kayıt (Delil 7) ile sabittir."]


# --------------------------------------------------------------------------- Görev 3: ayar varsayılanı

def test_dilekce_yz_modu_varsayilani_A_acik_ayar_korunur(tmp_path, monkeypatch):
    monkeypatch.setenv(ayarlar.AYAR_KLASORU_DEGISKENI, str(tmp_path))
    assert ayarlar.VARSAYILANLAR["dilekce_yz_modu"] == "A"
    assert ayarlar.dilekce_yz_modu() == "A"
    ayarlar.yaz("dilekce_yz_modu", "B")
    assert ayarlar.dilekce_yz_modu() == "B"
    ayarlar.yaz("dilekce_yz_modu", "c")
    assert ayarlar.dilekce_yz_modu() == "C"
    ayarlar.yaz("dilekce_yz_modu", "geçersiz")
    assert ayarlar.dilekce_yz_modu() == "A"


def test_liste_kalemi_delil_n_ve_ek_no_etiketiyle_baslar():
    """DELİLLER altında "Delil 1: ..." / "Ek No: 2 ..." etiketli kalemler liste kalemi sayılır (numara etiketten)."""
    a = pa.analyze_paragraphs(
        ["Sözleşme Delil 1 ve ihtarname Delil 2 ile sabittir.", "DELİLLER",
         "Delil 1: Kira sözleşmesi", "Delil 2: İhtarname"],
        Path("x.docx"), FileType.DOCX, use_llm=False)
    assert sorted(x.annex_number for x in a.annexes) == [1, 2]
    assert {x.annex_number: x.title for x in a.annexes}[1].startswith("Kira")
