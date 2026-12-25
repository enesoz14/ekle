"""S32: metin içi atfın ek adı (atfın kendi belgesi, yalın hâl) ve "N numaralı ekte" biçiminin doğrudan sayılması."""
from pathlib import Path

import pytest

from src.models.schemas import FileType
from src.parsers import petition_analyzer as pa


def _coz(cumle: str):
    return pa.analyze_paragraphs([cumle], Path("x"), FileType.DOCX, False, use_llm=False)


def _adlar(cumle: str) -> dict:
    return {a.annex_number: a.title for a in _coz(cumle).annexes}


@pytest.mark.parametrize("cumle,beklenen", [
    ("Alacağımız, cari hesap mutabakat mektubuna (Ek-1), sevk irsaliyelerine (Ek-2) ve e-faturalara (Ek-3) dayanmaktadır.",
     {1: "Cari hesap mutabakat mektubu", 2: "Sevk irsaliyeleri", 3: "E-faturalar"}),
    ("Sanığın işyerinde bulunduğunu gösteren kart geçiş kayıtları (bkz. EK-1) ile aynı güne ait vardiya çizelgesi "
     "(bkz. EK-2) mahkemenin takdirine sunulmuştur.", {1: "Kart geçiş kayıtları", 2: "Vardiya çizelgesi"}),
    ("Borç kapatılmıştır; dekontu ek 1'de, alacaklının imzasını taşıyan ibranameyi ise ek 2'de takdim ediyoruz.",
     {1: "Dekont", 2: "İbraname"}),
    ("Dava açılmadan önce idareye yaptığımız başvuru dilekçesi ekte Ek-1, idarenin ret mahiyetindeki cevap yazısı ise "
     "Ek-2 olarak takdim edilmiştir.", {1: "Başvuru dilekçesi", 2: "Cevap yazısı"}),
    ("Davalı şirkete keşide ettiğimiz ihtarname (Ek No: 1), tebliğ şerhi (Ek No: 2) ve cevaben gönderilen yazı "
     "(Ek No: 3) birlikte değerlendirilmelidir.", {1: "İhtarname", 2: "Tebliğ şerhi", 3: "Yazı"}),
    ("Tarafımıza verilen vekaletnamenin onaylı örneği ekte sunulmuştur (EK 1).", {1: "Vekaletname"}),
    ("Taraflar evlenmiş olup bu husus ekte sunulan vukuatlı nüfus kayıt örneğiyle (Ek 1) sabittir.",
     {1: "Vukuatlı nüfus kayıt örneği"}),
    ("Kazaya ilişkin trafik kazası tespit tutanağı, olay yeri fotoğrafları ve ekspertiz raporu sırasıyla "
     "Ek-1, Ek-2 ve Ek-3 olarak sunulmuştur.", {2: "Olay yeri fotoğrafları", 3: "Ekspertiz raporu"}),
])
def test_her_atif_kendi_belgesini_alir(cumle, beklenen):
    adlar = _adlar(cumle)
    assert {n: adlar.get(n) for n in beklenen} == beklenen


@pytest.mark.parametrize("cumle,no", [
    ("Davalı taahhüdünü yerine getirmemiştir (Ek-3).", 3),
    ("Müvekkil her defasında ödeme yapmış, ancak davalı bunu inkar etmiştir (Ek-4).", 4),
])
def test_belge_adi_yoksa_uydurulmaz(cumle, no):
    assert _adlar(cumle) == {no: f"Ek-{no}"}


@pytest.mark.parametrize("cumle,nolar", [
    ("Sözleşme 1 numaralı ekte sunulan belgedir.", [1]),
    ("Bordrolar 2 nolu ekimizde yer alır.", [2]),
    ("Rapor 3 no'lu ekteki gibidir.", [3]),
    ("Faturalar 1 ve 2 numaralı eklerde sunulmuştur.", [1, 2]),
    ("Tapu kaydı bir numaralı ekte sunulmuştur.", [1]),
    ("Davalıya gönderilen ihtarname 1 numaralı ekte sunulmuştur.", [1]),
    ("Kapora bedeli davalının hesabına yatırılmıştır; dekontu dilekçemizin 1 numaralı ekinde yer almaktadır.", [1]),
])
def test_kendi_numarali_eki_dogrudan_sayilir(cumle, nolar):
    a = _coz(cumle)
    assert [x.annex_number for x in a.annexes] == nolar and not a.candidate_references


@pytest.mark.parametrize("cumle", [
    "Bilirkişi raporunun 2 numaralı ekinde hesap vardır.",
    "Sözleşmenin 3 nolu ekinde fiyat yazılıdır.",
    "Davalının dilekçesinde 1 numaralı ekte sunduğu belge sahtedir.",
    "İcra dosyasına sunulan 1 numaralı ekte görülmektedir.",
    "Cevap dilekçemizin 2 numaralı ekinde bu husus açıklanmıştır.",
    "Taraflar 1 numaralı ek protokol imzalamıştır.",
    "Dosyada 2 numaralı ek bilirkişi raporu vardır.",
    "Ekli 1 numaralı listede yazılıdır.",
])
def test_baska_belgenin_eki_sayilmaz(cumle):
    assert not _coz(cumle).annexes


def test_aday_anahtari_eski_cevapla_uyumlu():
    """Daha önce sorulup "evet" denmiş atfın anahtarı aynı kalır: sonuç yine tek ek."""
    cumle = "Sözleşme 1 numaralı ekte sunulan belgedir."
    a = pa.analyze_paragraphs([cumle], Path("x"), FileType.DOCX, False, use_llm=False, include_foreign={(0, -1)})
    assert [x.annex_number for x in a.annexes] == [1]
    assert pa.candidate_key(a, a.annexes[0].references[0]) == (0, -1)


# --------------------------------------------------------------------------- #
# Kapanış turu: sıra eşlemesi, belge adı olmayan sözcük, numaralı ek yazımları, liste notları
# --------------------------------------------------------------------------- #


def _a(*paragraflar: str):
    return pa.analyze_paragraphs(list(paragraflar), Path("x.docx"), FileType.DOCX, False, use_llm=False)


def _ekler(a) -> list:
    return sorted(x.annex_number for x in a.annexes)


@pytest.mark.parametrize("cumle", [
    "Mahkemece alınan 2 numaralı ek bilirkişi raporu önceki raporla çelişmektedir.",
    "Mahkemeye sunulan 1 numaralı ek beyan dilekçemizde de belirttiğimiz üzere zamanaşımı dolmamıştır.",
    "Davacı yanın delil listesine 6 numaralı ek olarak koyduğu yazışmalar hukuka aykırı biçimde elde edilmiştir.",
])
def test_ek_belge_turu_ve_karsi_yan_listesi_sayilmaz(cumle):
    assert _ekler(_a(cumle)) == []


@pytest.mark.parametrize("cumle,no", [
    ("Araç hasar bedeli 7 nolu ektedir.", 7),
    ("Poliçeyi 4 nolu ekimizle sunuyoruz.", 4),
    ("Ekte 1 numarayla sunduğumuz tapu senedi mülkiyeti göstermektedir.", 1),
    ("Ek listemizin 4 numaralı sırasında yer alan dekont ödemeyi göstermektedir.", 4),
    ("Fotoğraflar ekler arasında 3 numarada bulunmaktadır.", 3),
])
def test_numarali_ek_yazimlari_dogrudan_sayilir(cumle, no):
    assert _ekler(_a(cumle)) == [no]


def test_sirali_eslemede_ters_ad_yazilmaz():
    r = _a("Haciz sırasında düzenlenen 09.09.2026 tarihli haciz tutanağı ile eşyaların müvekkile ait olduğunu "
           "gösteren faturalar Ek-1 ve Ek-2'de ayrı ayrı sunulmuştur.")
    assert {x.annex_number: x.title for x in r.annexes} == {1: "Haciz tutanağı", 2: "Faturalar"}


def test_liste_maddesi_isareti_addan_silinir():
    r = _a("Ekler:", "Madde 1 - Tapu senedi", "2§ Ruhsat")
    assert [x.title for x in r.annexes] == ["Tapu senedi", "Ruhsat"]


def test_duz_numarali_listede_bosluk_bildirilir():
    r = _a("Ekler:", "1- Tapu senedi", "2- Ruhsat", "4- Dekont")
    assert any("numara atlanmış" in i.message for i in r.issues)


def test_tarih_ve_imzayla_biten_liste_uyari_uretmez():
    r = _a("Ekler :", "1- Takip dosyası sureti", "2- Senet fotokopisi", "02.02.2026", "Borçlu Vekili Av. Örnek Kişi")
    assert not r.issues


# --------------------------------------------------------------------------- #
# Listede maddenin kendi (Ek-N) etiketi varsa ek numarası etikettir
# --------------------------------------------------------------------------- #

DELIL = ["DELİLLER:", "1- Bayilik sözleşmesi (Ek-1)", "2- Ticari defterler", "3- Cari hesap ekstresi (Ek-2)",
         "4- Tanık beyanları, yemin ve sair deliller"]


def _ozet(a) -> list:
    return sorted((x.annex_number, x.title) for x in a.annexes)


@pytest.mark.parametrize("govde", [
    [], ["Bayilik sözleşmesi (Ek-1) imzalanmış, borç cari hesap ekstresiyle (Ek-2) sabittir."]])
def test_etiketli_delil_listesinde_sira_numarasi_ek_sayilmaz(govde):
    a = _a(*govde, *DELIL)
    assert _ozet(a) == [(1, "Bayilik sözleşmesi"), (2, "Cari hesap ekstresi")]
    assert [i.type.value for i in a.issues] == ["unread_region"]
    assert "Ticari defterler" in a.issues[0].message and "Tanık" not in a.issues[0].message


def test_bastaki_etiketli_listede_etiketsiz_madde_bildirilir():
    a = _a("DELİLLER", "Nüfus kayıtları", "Ek-1: Sağlık raporu", "Ek-2: Fotoğraflar", "Tanık anlatımları")
    assert _ozet(a) == [(1, "Sağlık raporu"), (2, "Fotoğraflar")]
    assert any("Nüfus kayıtları" in i.message for i in a.issues)


def test_ekler_basliginda_sira_etiketle_tutuyorsa_sira_surer():
    a = _a("EKLER:", "1- Kira sözleşmesi (Ek-1)", "2- İhtarname", "3- Dekont (Ek-3)")
    assert _ozet(a) == [(1, "Kira sözleşmesi"), (2, "İhtarname"), (3, "Dekont")]
    assert not a.issues


def test_baskasinin_etiketi_kendi_etiketi_degil():
    a = _a("DELİLLER:", "1- Taraflar arasındaki sözleşmenin Ek-2'si", "2- Ticari defterler")
    assert [x.annex_number for x in a.annexes] == [1, 2]


def test_etiketli_listede_numara_duzeltme_ve_delil_tablosu(tmp_path):
    import docx
    from src.pipeline import analyze_step, fix_step

    d = docx.Document()
    for x in ["Borç cari hesap ekstresiyle (Ek-2) sabittir.", "Bayilik sözleşmesi (Ek-1) imzalanmıştır.", *DELIL]:
        d.add_paragraph(x)
    yol = tmp_path / "dava.docx"
    d.save(yol)
    a = analyze_step(yol, use_llm=False)
    yeni, a2 = fix_step(yol, a, tmp_path, use_llm=False)
    metin = [p.text for p in docx.Document(yeni).paragraphs]
    assert "1- Bayilik sözleşmesi (Ek-2)" in metin and "3- Cari hesap ekstresi (Ek-1)" in metin
    assert "2- Ticari defterler" in metin
    assert _ozet(a2) == [(1, "Cari hesap ekstresi"), (2, "Bayilik sözleşmesi")]


@pytest.mark.parametrize("cumle,adlar", [
    ("Sırasıyla vasiyetname (Ek-1) ve veraset ilamı (Ek-2) sunulmuştur.", {1: "Vasiyetname", 2: "Veraset ilamı"}),
    ("Borçlu, ödeme emrine (Ek-1) süresi içinde itiraz etmiştir.", {1: "Ödeme emri"}),
    ("Borçlu ödeme emrine (Ek-1) rağmen itiraz etmiştir.", {1: "Ödeme emri"}),
])
def test_atfin_hemen_onundeki_belge_oncelikli(cumle, adlar):
    assert _adlar(cumle) == adlar


@pytest.mark.parametrize("cumle,beklenen", [
    ("Kira sözleşmesi delil listemize (Ek-3) eklenmiştir.", {3: "Kira sözleşmesi"}),
    ("Banka dekontu işbu dilekçemize Ek-2 olarak eklenmiştir.", {2: "Banka dekontu"}),
])
def test_eklenen_yer_ada_girmez(cumle, beklenen):
    assert _adlar(cumle) == beklenen
