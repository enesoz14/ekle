"""MCP araç sözleşmeleri.

Bellek içi MCP istemcisiyle HER araç için: (a) şemadaki tüm parametrelerde Türkçe
`description`, (b) eksik zorunlu parametre / yanlış tip → kısa Türkçe hata (ham pydantic izi ve
İngilizce "Error executing tool" yok), (c) `dava_ac` yapılmadan çağrı → "Önce dava_ac çağırın".
Yapay veri; Ollama/Tesseract gerekmez.
"""

from __future__ import annotations

import json
import re

import pytest

from src.session import CaseSession
from tests.test_mcp_okuma import arac_cagir, sunucu_kur

#: Beklenen tüm araçlar (sunucuya yeni araç eklenirse test bunu yakalar).
BEKLENEN_ARACLAR = {
    "dava_ac", "dilekce_analiz", "klasor_tara", "tarama_durumu", "belge_listesi", "sayfa_metni", "ek_eslestir",
    "acikta_kalanlar", "hakem_dosyasi", "veri_gonderme_onayi_iste", "onay_penceresini_ac", "ek_ata",
    "ek_belge_degistir", "belge_adi_ver", "atif_cevapla", "numaralari_duzelt", "delil_tablosu_ekle",
    "delil_ek_dizisi", "onceki_son_ek_no_belirle", "kararlari_tamamla", "cevir", "ceviri_bekleyenler", "ceviri_ver", "ceviri_geri_al", "disa_aktar",
}

#: Zorunlu parametresi olan araçlar → geçerli tipte, ama "oturum yok" sınamasına yeter argümanlar.
GECERLI_ARGUMANLAR = {
    "dava_ac": {"dilekce": "C:\\yok\\d.docx", "klasor": "C:\\yok\\k"},
    "sayfa_metni": {"belge_id": "x", "sayfalar": [1]},
    "ek_ata": {"ek_no": 1, "belge_id": "x"},
    "ek_belge_degistir": {"ek_no": 1, "belge_no": 1, "yeni_belge": "x"},
    "belge_adi_ver": {"belge_id": "x", "ad": "yeni"},
    "disa_aktar": {"mod": "Ayrı"},
    "delil_ek_dizisi": {"dizi": "ayri"},
    "onceki_son_ek_no_belirle": {"son_ek_no": 7},
    "ceviri_ver": {"belge_id": "x", "sayfalar": [{"sayfa": 1, "metin": "Merhaba"}]},
    "ceviri_geri_al": {"belge_id": "x"},
    "atif_cevapla": {"cevaplar": [{"kimlik": "S1.1", "ek_mi": True}]},
}

#: (araç, hatalı girdi, iletide geçmesi gereken parça)
HATALI_GIRDILER = [
    ("dava_ac", {}, "zorunlu alan eksik"),
    ("dava_ac", {"dilekce": "a"}, "klasor"),
    ("dava_ac", {"dilekce": 5, "klasor": "k"}, "metin olmalı"),
    ("sayfa_metni", {}, "zorunlu alan eksik"),
    ("sayfa_metni", {"belge_id": "x", "sayfalar": "bir"}, "liste olmalı"),
    ("sayfa_metni", {"belge_id": "x", "sayfalar": ["abc"]}, "tam sayı olmalı"),
    ("ek_ata", {"ek_no": "abc", "belge_id": "x"}, "tam sayı olmalı"),
    ("ek_ata", {"belge_id": "x"}, "ek_no"),
    ("ek_ata", {"ek_no": 1, "belge_id": "x", "onayla": "belki"}, "true ya da false"),
    ("ek_belge_degistir", {"ek_no": 1, "belge_no": "iki", "yeni_belge": "x"}, "tam sayı olmalı"),
    ("ek_belge_degistir", {"ek_no": 1}, "zorunlu alan eksik"),
    ("belge_adi_ver", {"belge_id": "x"}, "ad"),
    ("disa_aktar", {}, "zorunlu alan eksik"),
    ("disa_aktar", {"mod": ["Tek PDF"]}, "metin olmalı"),
    ("atif_cevapla", {}, "zorunlu alan eksik"),
    ("atif_cevapla", {"cevaplar": "evet"}, "liste olmalı"),
    ("atif_cevapla", {"cevaplar": [], "onayla": "belki"}, "true ya da false"),
    ("numaralari_duzelt", {"onayla": "evet olabilir"}, "true ya da false"),
    ("delil_tablosu_ekle", {"onayla": [1]}, "true ya da false"),
    ("kararlari_tamamla", {"onayla": "x"}, "true ya da false"),
    ("onceki_son_ek_no_belirle", {"son_ek_no": "yedi"}, "tam sayı olmalı"),
    ("onceki_son_ek_no_belirle", {}, "zorunlu alan eksik"),
    ("cevir", {"ek_no": "uc"}, "tam sayı olmalı"),
    ("ceviri_bekleyenler", {"ek_no": "uc"}, "tam sayı olmalı"),
    ("ceviri_ver", {}, "zorunlu alan eksik"),
    ("ceviri_ver", {"belge_id": "x", "sayfalar": "bir"}, "liste olmalı"),
    ("ceviri_ver", {"belge_id": "x", "sayfalar": [], "onayla": "belki"}, "true ya da false"),
    ("ceviri_geri_al", {"belge_id": "x", "onayla": "belki"}, "true ya da false"),
    ("dilekce_analiz", {"ek_onerisi": "belki"}, "true ya da false"),
]

_HAM_IZ = re.compile(r"pydantic|Traceback|validation error|Field required|Input should|"
                     r"Error executing tool|https?://errors\.pydantic", re.IGNORECASE)


@pytest.fixture(scope="module")
def sunucu():
    """Oturumu açılmamış (dava_ac çağrılmamış) sunucu; araçlar yalnız şema/hata sınaması için."""
    return sunucu_kur(CaseSession(use_llm=False, ocr=False))


def _araclar(sunucu):
    return {t.name: t for t in sunucu._tool_manager.list_tools()}


def test_arac_listesi_tam(sunucu) -> None:
    """Sunucudaki araç kümesi beklenenle birebir (yeni/silinen araç sözleşmeyi bozar)."""
    assert set(_araclar(sunucu)) == BEKLENEN_ARACLAR


def test_her_aracin_aciklamasi_turkce_ve_dolu(sunucu) -> None:
    """(a) Araç açıklaması dolu ve Türkçe karakter/sözcük içerir; parametre açıklamaları dolu."""
    for ad, arac in _araclar(sunucu).items():
        assert (arac.description or "").strip() and len(arac.description) > 30, ad
        for p, sema in (arac.parameters.get("properties") or {}).items():
            aciklama = (sema.get("description") or "").strip()
            assert len(aciklama) >= 10, f"{ad}.{p} açıklaması boş/kısa: {aciklama!r}"
            # Türkçe işareti: Türkçe harf ya da yaygın Türkçe sözcük
            assert re.search(r"[çğıöşüÇĞİÖŞÜ]|ya da|numara|yol|belge|işlem|olmalı|veri",
                             aciklama), f"{ad}.{p} Türkçe görünmüyor: {aciklama!r}"


def test_zorunlu_parametreler_semada_isaretli(sunucu) -> None:
    """Şemadaki `required` listesi beklenen zorunlu parametrelerle uyumlu."""
    beklenen = {
        "dava_ac": {"dilekce", "klasor"}, "sayfa_metni": {"belge_id", "sayfalar"},
        "ek_ata": {"ek_no", "belge_id"}, "ek_belge_degistir": {"ek_no", "belge_no", "yeni_belge"},
        "belge_adi_ver": {"belge_id", "ad"}, "disa_aktar": {"mod"},
            "ceviri_ver": {"belge_id", "sayfalar"}, "ceviri_geri_al": {"belge_id"}, "delil_ek_dizisi": {"dizi"},
            "onceki_son_ek_no_belirle": {"son_ek_no"}, "atif_cevapla": {"cevaplar"},
    }
    araclar = _araclar(sunucu)
    for ad, arac in araclar.items():
        assert set(arac.parameters.get("required") or []) == beklenen.get(ad, set()), ad


@pytest.mark.parametrize("arac,girdi,parca", HATALI_GIRDILER,
                         ids=[f"{a}-{i}" for i, (a, _, _) in enumerate(HATALI_GIRDILER)])
def test_hatali_girdi_kisa_turkce_hata(sunucu, arac, girdi, parca) -> None:
    """(b) Eksik/yanlış tipli girdi: isError, kısa Türkçe ileti, ham pydantic izi yok."""
    hata, metin = arac_cagir(sunucu, arac, girdi)
    assert hata, f"{arac} hata bekleniyordu, çıktı: {metin[:200]}"
    assert "girdi hatası" in metin, metin
    assert parca in metin, metin
    assert not _HAM_IZ.search(metin), metin
    assert len(metin) < 400, f"ileti uzun ({len(metin)}): {metin[:200]}"
    assert metin.startswith(arac), metin      # hangi araç olduğu iletide


def test_hata_iletisi_girdi_degerini_sizdirmaz(sunucu) -> None:
    """Hata iletisi kullanıcının verdiği değeri (ör. gizli yol) aynen geri yazmaz."""
    _, metin = arac_cagir(sunucu, "ek_ata", {"ek_no": "GIZLI-DEGER-123", "belge_id": "x"})
    assert "GIZLI-DEGER-123" not in metin, metin


@pytest.mark.parametrize("arac", sorted(BEKLENEN_ARACLAR - {"dava_ac"}))
def test_dava_ac_yapilmadan_anlasilir_hata(sunucu, arac) -> None:
    """(c) Oturum açılmadan her araç 'Önce dava_ac çağırın' benzeri anlaşılır hata verir."""
    hata, metin = arac_cagir(sunucu, arac, GECERLI_ARGUMANLAR.get(arac, {}))
    assert hata, f"{arac} hata bekleniyordu, çıktı: {metin[:200]}"
    assert "dava_ac" in metin, metin
    assert not _HAM_IZ.search(metin), metin


def test_bilinmeyen_arac_cokmez(sunucu) -> None:
    """Olmayan araç adı sunucuyu düşürmez; hata ya da istisna olarak anlaşılır döner."""
    try:
        hata, metin = arac_cagir(sunucu, "olmayan_arac", {})
    except Exception as e:      # noqa: BLE001 — SDK protokol hatası da kabul
        assert "olmayan_arac" in str(e) or "Unknown" in str(e) or "not found" in str(e).lower()
        return
    assert hata, metin
    # sunucu hâlâ yanıt veriyor
    hata2, _ = arac_cagir(sunucu, "veri_gonderme_onayi_iste", {})
    assert hata2      # oturum yok → hata, ama çökme değil


def test_arac_ciktilari_gecerli_json(tmp_path) -> None:
    """Başarılı çağrılar JSON sözlüğü döner (istemci ayrıştırabilir)."""
    from tests._session_yardim import dava_kur

    dilekce, klasor = dava_kur(tmp_path)
    oturum = CaseSession(use_llm=False, ocr=False)
    sunucu = sunucu_kur(oturum)
    hata, metin = arac_cagir(sunucu, "dava_ac", {
        "dilekce": str(dilekce), "klasor": str(klasor), "cikti": str(tmp_path / "cikti")})
    assert not hata
    assert isinstance(json.loads(metin), dict)
    for arac in ("dilekce_analiz", "veri_gonderme_onayi_iste"):
        hata, metin = arac_cagir(sunucu, arac, {})
        assert not hata, metin
        assert isinstance(json.loads(metin), dict), arac
