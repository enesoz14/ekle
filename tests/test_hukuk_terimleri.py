"""Hukuk terimleri sözlüğü ve eşleyici testleri (SIRA2 / D8).

Bu dosyadaki örnek cümleler tamamen bu iş için elle yazılmış yapay cümlelerdir;
projedeki sentetik sınav belgeleri/cevap anahtarları kullanılmadı.
"""

from __future__ import annotations

import pytest

from src.pdf_engine import hukuk_terimleri as ht


# --------------------------------------------------------------------------- #
# 1) Sözlük yapısı
# --------------------------------------------------------------------------- #


def test_sozluk_alti_dili_kapsar():
    assert set(ht.TERIMLER) == {"en", "de", "fr", "ru", "ar", "zh"}
    assert set(ht.DILLER) == set(ht.TERIMLER)


@pytest.mark.parametrize("dil", ["en", "de", "fr", "ru", "ar", "zh"])
def test_her_dilde_en_az_otuz_kavram_var(dil):
    sozluk = ht.TERIMLER[dil]
    assert len(sozluk) >= 30
    # Değerler boş değil, Türkçe karşılıklar makul uzunlukta ve anahtar tekrarı yok
    assert all(k.strip() and v.strip() for k, v in sozluk.items())
    assert all(len(v) <= 45 for v in sozluk.values())
    # Her dilde kavramların en az 25'i farklı Türkçe karşılığa denk gelir
    assert len(set(sozluk.values())) >= 25


# --------------------------------------------------------------------------- #
# 2) Her dilde gerçek cümle ile isabet
# --------------------------------------------------------------------------- #

_ORNEK_CUMLELER = {
    "en": (
        "In case of Force Majeure the Seller shall bear no liability; the Buyer shall pay "
        "default interest on any late payment.",
        {"mücbir sebep", "satıcı", "sorumluluk", "alıcı", "gecikme faizi"},
    ),
    "de": (
        "Höhere Gewalt gilt als wichtiger Grund für die Kündigung; der Käufer zahlt Verzugszinsen.",
        {"mücbir sebep", "haklı neden", "fesih", "alıcı", "gecikme faizi"},
    ),
    "fr": (
        "En cas de force majeure, le bailleur peut prononcer la résiliation; "
        "le locataire paie des intérêts de retard.",
        {"mücbir sebep", "kiraya veren", "fesih", "kiracı", "gecikme faizi"},
    ),
    "ru": (
        "Обстоятельства непреодолимой силы освобождают стороны; неустойка начисляется за просрочку.",
        {"mücbir sebep", "cezai şart", "temerrüt"},
    ),
    "ar": (
        "في حالة القوة القاهرة يحق للطرفين فسخ العقد، ويلتزم المدين بالتعويض.",
        {"mücbir sebep", "fesih", "borçlu", "tazminat"},
    ),
    "zh": (
        "发生不可抗力时，任何一方可以解除合同，并要求赔偿。",
        {"mücbir sebep", "fesih", "tazminat"},
    ),
}


@pytest.mark.parametrize("dil", sorted(_ORNEK_CUMLELER))
def test_her_dilde_ornek_cumleden_terim_bulunur(dil):
    cumle, beklenen = _ORNEK_CUMLELER[dil]
    ciftler = ht.terms_for(cumle, dil)
    assert ciftler, f"{dil} için hiç terim bulunamadı"
    # Her çift (kaynak, türkçe) biçiminde ve kaynak metinde gerçekten geçiyor
    for kaynak, turkce in ciftler:
        assert isinstance(kaynak, str) and isinstance(turkce, str)
        assert turkce in ht.TERIMLER[dil].values()
    bulunan = {turkce for _, turkce in ciftler}
    assert beklenen <= bulunan, f"{dil}: eksik karşılıklar {beklenen - bulunan}"


# --------------------------------------------------------------------------- #
# 3) Büyük/küçük harf
# --------------------------------------------------------------------------- #


def test_buyuk_harfli_metin_de_eslesir():
    assert ("force majeure", "mücbir sebep") in ht.terms_for("ART. 12 FORCE MAJEURE", "en")
    assert ("vertragsstrafe", "cezai şart") in ht.terms_for("DIE VERTRAGSSTRAFE BETRAEGT...", "de")
    # Türkçe küçültme tuzağı: büyük I'lı yabancı kelimeler de bulunur
    assert ("termination", "fesih") in ht.terms_for("TERMINATION OF THE AGREEMENT", "en")


def test_kucuk_harfli_ve_karisik_yazim_ayni_sonucu_verir():
    kucuk = ht.terms_for("confidentiality and arbitration", "en")
    karisik = ht.terms_for("ConFiDentiality AND ArbiTration", "en")
    assert kucuk == karisik
    assert {t for _, t in kucuk} == {"gizlilik", "tahkim"}


# --------------------------------------------------------------------------- #
# 4) Rusça çekim gövdeleri / Arapça "ال"li-elsiz / Almanca bitişik-ayrık
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "metin",
    [
        "обстоятельства непреодолимой силы",
        "непреодолимой силе",
        "неустойки",  # -и çekimi, gövde "неустойк"
        "неустойку",
    ],
)
def test_rusca_cekimli_bicimler_bulunur(metin):
    assert ht.terms_for(metin, "ru")


def test_rusca_cekimli_bicim_dogru_kavrama_gider():
    ciftler = dict(ht.terms_for("Неустойки и проценты за просрочку уплачиваются должником.", "ru"))
    assert ciftler.get("неустойк") == "cezai şart"
    assert ciftler.get("проценты за просрочку") == "gecikme faizi"
    assert ciftler.get("должник") == "borçlu"


def test_arapca_elli_ve_elsiz_bicim_ayni_kavrama_gider():
    elli = ht.terms_for("القوة القاهرة", "ar")
    elsiz = ht.terms_for("قوة قاهرة", "ar")
    assert elli and elsiz
    assert {t for _, t in elli} == {"mücbir sebep"}
    assert {t for _, t in elsiz} == {"mücbir sebep"}


def test_arapca_sozlesme_feshi_bicimleri_eslenir():
    """D10 canlı ölçümünde görülen sözleşme feshi biçimleri (kaynak biçim sözlükte olmalı)."""
    for metin in ("إنهاء العقد", "فسخ العقد"):
        assert ("fesih") in {t for _, t in ht.terms_for(metin, "ar")}, f"{metin} eşlenmedi"


def test_almanca_bilesik_ve_ayrik_yazim():
    # bitişik bileşik
    assert ("schiedsverfahren", "tahkim") in ht.terms_for("Das Schiedsverfahren findet statt.", "de")
    # ayrık yazım
    assert ("anwendbares recht", "uygulanacak hukuk") in ht.terms_for(
        "Es gilt das anwendbares Recht der Türkei.", "de"
    )
    # ayrık ve bitişik biçimi aynı kavramda birleştiren kayıt
    assert {"abtretung", "zession"} & {k for k, _ in ht.terms_for("Zession und Abtretung", "de")}


# --------------------------------------------------------------------------- #
# 5) Sınır durumları
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("metin", ["", "   ", "\n\t ", None])
def test_bos_veya_gecersiz_metin_bos_liste_doner(metin):
    assert ht.terms_for(metin, "en") == []


@pytest.mark.parametrize("dil", ["it", "es", "", "EN", "tr", None, 5])
def test_bilinmeyen_dil_bos_liste_doner(dil):
    assert ht.terms_for("force majeure and arbitration", dil) == []
    assert ht.desteklenen_dil(dil) is False


def test_max_terms_siniri_uygulanir():
    metin = (
        "force majeure, penalty clause, termination, confidentiality, damages, liability, "
        "default interest, arbitration, assignment, delivery, payment, debtor, creditor"
    )
    hepsi = ht.terms_for(metin, "en")
    assert len(hepsi) > 5
    assert len(ht.terms_for(metin, "en", max_terms=3)) == 3
    assert len(ht.terms_for(metin, "en", max_terms=1)) == 1
    assert ht.terms_for(metin, "en", max_terms=0) == []


def test_ayni_turkce_karsilik_tekrarlanmaz():
    metin = (
        "Force Majeure. FORCE MAJEURE. force majeure clause. The Force Majeure event continues; "
        "a force majeure notice is given."
    )
    ciftler = ht.terms_for(metin, "en")
    turkceler = [t for _, t in ciftler]
    assert turkceler.count("mücbir sebep") == 1
    assert len(turkceler) == len(set(turkceler))


def test_uzun_eslesme_once_gelir():
    ciftler = ht.terms_for("The Buyer shall give a notice of default; any other notice in writing.", "en")
    turkceler = [t for _, t in ciftler]
    assert turkceler.index("ihtar") < turkceler.index("bildirim")


def test_arapca_ve_cince_duz_alt_dizi_ile_bulunur():
    # ar/zh için casefold yok; doğrudan alt dizgi araması yeterli
    ar = dict(ht.terms_for("ويلتزم المشتري بالتسليم", "ar"))
    assert ar.get("المشتري") == "alıcı"  # uzun ("ال"li) biçim önce gelir
    assert ar.get("التسليم") == "teslim"
    zh = dict(ht.terms_for("卖方应当交付货物", "zh"))
    assert zh.get("卖方") == "satıcı"
    assert zh.get("交付") == "teslim"


# --------------------------------------------------------------------------- #
# 6) Normalizasyon (NFC / NBSP / yumuşak tire)
# --------------------------------------------------------------------------- #


def test_nbsp_ve_yumusak_tire_normalize_edilir():
    # NBSP'li "force majeure" ve yumuşak tireli (U+00AD) "confidentiality"
    metin = "force\u00a0majeure ve confi\u00addentiality hükümleri"
    turkceler = {t for _, t in ht.terms_for(metin, "en")}
    assert {"mücbir sebep", "gizlilik"} <= turkceler


def test_normalize_yardimcisi_modul_duzeyinde_ice_aktarilmaz():
    # D9'da translator_stamper bu modülü içe aktaracak; modül düzeyinde ters içe aktarma
    # olmadığı için döngüsel içe aktarma riski yok.
    assert not hasattr(ht, "translator_stamper")
    assert ht.terms_for("force majeure", "en") == [("force majeure", "mücbir sebep")]


# --------------------------------------------------------------------------- #
# 7) D14b — kapanış sözlük ekleri (münhasır yetki, atama mektubu, kayıtlı malik,
#    karşı taraf, nüsha)
# --------------------------------------------------------------------------- #

#: D14b'de eklenen kavramlar için dil → yapay cümle (elle yazıldı).
_D14B_CUMLELER = {
    "en": (
        "Exclusive jurisdiction of the courts is agreed; the counterparty shall sign "
        "a counterpart and the registered owner confirms the letter of appointment."
    ),
    "de": (
        "Es gilt der ausschließliche Gerichtsstand; die Gegenpartei erhält eine "
        "Ausfertigung, der eingetragene Eigentümer bestätigt das Ernennungsschreiben."
    ),
    "fr": (
        "La compétence exclusive est retenue; la contrepartie signe un exemplaire, "
        "le propriétaire inscrit confirme la lettre de nomination."
    ),
    "ru": (
        "Установлена исключительная подсудность; контрагент подписывает экземпляр, "
        "зарегистрированный собственник подтверждает письмо о назначении."
    ),
}

_D14B_BEKLENEN = {
    "en": {"münhasır yetki", "atama mektubu", "kayıtlı malik", "karşı taraf", "nüsha"},
    "de": {"münhasır yetki", "atama mektubu", "kayıtlı malik", "karşı taraf", "nüsha"},
    "fr": {"münhasır yetki", "atama mektubu", "kayıtlı malik", "karşı taraf", "nüsha"},
    "ru": {"münhasır yetki", "atama mektubu", "kayıtlı malik", "karşı taraf", "nüsha"},
}


@pytest.mark.parametrize("dil", sorted(_D14B_CUMLELER))
def test_d14b_yeni_kavramlar_her_dilde_bulunur(dil):
    turkceler = {t for _, t in ht.terms_for(_D14B_CUMLELER[dil], dil)}
    eksik = _D14B_BEKLENEN[dil] - turkceler
    assert not eksik, f"{dil}: eksik kavramlar {sorted(eksik)}"


@pytest.mark.parametrize(
    ("dil", "metin", "beklenen"),
    [
        ("en", "The parties accept the Exclusive Jurisdiction of Istanbul courts.", "münhasır yetki"),
        ("de", "Ausschließlicher Gerichtsstand ist Istanbul.", "münhasır yetki"),
        ("fr", "Les parties retiennent la compétence exclusive.", "münhasır yetki"),
        ("ru", "Стороны согласовали: исключительная подсудность судов Стамбула.", "münhasır yetki"),
    ],
)
def test_d14b_munhasir_yetki_uzun_eslesmesi(dil, metin, beklenen):
    # "münhasır yetki" ifadesi, kısa "yetkili mahkeme" (jurisdiction/gerichtsstand/
    # подсудност) eşleşmesinden ÖNCE gelmeli: uzun eşleşme ilkesi.
    ciftler = ht.terms_for(metin, dil)
    turkceler = [t for _, t in ciftler]
    assert beklenen in turkceler
    assert turkceler.index(beklenen) == 0


def test_d14b_mevcut_uygulanacak_hukuk_kaydi_bozulmadi():
    # Var olan kavram korunuyor; yeni ekler aynı Türkçe karşılığı İKİ KEZ üretmiyor.
    for dil, metin in (
        ("en", "Governing law clause with exclusive jurisdiction and counterpart."),
        ("de", "Anwendbares Recht sowie ausschließlicher Gerichtsstand laut Ausfertigung."),
        ("fr", "Droit applicable et compétence exclusive selon exemplaire."),
        ("ru", "Применимое право и исключительная подсудность, экземпляр."),
    ):
        turkceler = [t for _, t in ht.terms_for(metin, dil)]
        assert "uygulanacak hukuk" in turkceler, dil
        assert len(turkceler) == len(set(turkceler)), dil
