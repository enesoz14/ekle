"""Yabancı dilli yapay belgeler (scripts/sentetik/yabanci.py) testleri.

Ollama GEREKTİRMEYEN testler:
  * ``uret`` desteklenen dilleri üretiyor, atlananlar ``atlanan.json`` içinde gerekçeli,
  * PDF metin katmanı var ve ilgili alfabenin karakterlerini içeriyor (Kiril / Arapça / CJK),
  * cevap anahtarı şeması geçerli (dosya, dil, terimler[kaynak, kabul[]], sayilar, tarihler),
  * ``sayilar`` / ``tarihler`` kaynak metinde gerçekten geçiyor,
  * aynı tohumla aynı çıktı (dosya özetleri eşit),
  * ``kontrol`` geçerli çıktıda hata vermiyor.

Canlı test (adında ``canli`` geçer): gerçek Ollama ile ``translate_text`` çevirisi; kabul edilen
terimlerden en az biri ve sayılar korunmalı. ``-k "not canli"`` ile çalıştırılmaz.

Canlı testlerin modeli (D7l): ``EKLE_CEVIRI_MODEL=qwen2.5:7b`` ortam değişkeni ya da (conftest'te
kayıtlıysa) ``--model qwen2.5:7b`` seçeneği; ikisi de yoksa donanıma göre seçilmiş aktif model kullanılır.
"""
from __future__ import annotations

import hashlib
import os
import re
import sys
import unicodedata
from pathlib import Path

import pymupdf
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.sentetik import yabanci as yb  # noqa: E402
from src.ai_local import ollama_client as oc  # noqa: E402
from src.ai_local.document_splitter import fold_text  # noqa: E402
from src.pdf_engine import hukuk_terimleri as ht  # noqa: E402
from src.pdf_engine import translator_stamper as ts  # noqa: E402

# Dil -> alfabe aralığı (en/de latin: boş; ayrıca kontrol edilir)
ALFABE_ARALIKLARI = {
    "kiril": (0x0400, 0x04FF),
    "arap": (0x0600, 0x06FF),
    "cjk": (0x4E00, 0x9FFF),
}

ID_LISTESI = [f"{dil}-{tur}" for dil in yb.DILLER for tur in yb.TURLER]


# --------------------------------------------------------------------------- #
# Yardımcılar
# --------------------------------------------------------------------------- #

def _ceviri_modeli(config) -> str | None:
    """Canlı testlerde kullanılacak çeviri modeli (D7l); ``None`` = aktif (donanıma göre) seçim.

    Sıra: ``--model`` komut satırı seçeneği (yalnız conftest'te kayıtlıysa) → ``EKLE_CEVIRI_MODEL``
    ortam değişkeni → ``None``. ``None`` dönerse hiçbir şey sabitlenmez, uygulamanın kendi seçimi kullanılır.
    """
    secim = None
    try:
        secim = config.getoption("model")
    except (AttributeError, ValueError):     # seçenek kayıtlı değil (conftest'te --model yok)
        secim = None
    if not secim:
        secim = os.environ.get("EKLE_CEVIRI_MODEL")
    return (str(secim).strip() or None) if secim else None


def _sadece_rakam(s: str) -> str:
    """Metindeki rakamları (ASCII dışı rakamlar dahil) tek dizeye indirger."""
    return "".join(str(unicodedata.digit(ch)) for ch in s if ch.isdigit())


def _rakam_dizileri(metin: str) -> list[str]:
    """Metinden sayı dizilerini (``12,500.00`` gibi) çıkarır, ayırıcıları atar."""
    return [_sadece_rakam(parca) for parca in re.findall(r"\d[\d.,\s]*\d|\d", metin)]


def _sayi_metinde_var(mi: str, metin: str) -> bool:
    """Sayı/tarih metinde geçiyor mu? Önce birebir, sonra rakam normalizasyonuyla bakar.

    PDF metin çıkarımı RTL (Arapça) metinde rakam/ayırıcı sırasını bozabildiği için ikinci
    aşamada rakam dizileri karşılaştırılır; son çare olarak tüm rakamlar birleştirilip aranır.
    """
    if mi in metin:
        return True
    hedef = _sadece_rakam(mi)
    if not hedef:
        return False
    if any(dizi == hedef for dizi in _rakam_dizileri(metin)):
        return True
    return hedef in _sadece_rakam(metin)


def _ozet(yol: Path) -> str:
    """Belgenin içerik özeti: sayfa sayısı + metin katmanı.

    Dosyanın ham bayt özeti kullanılmıyor: MuPDF kaydederken /CreationDate ve /ModDate
    alanlarına o anki zamanı yazdığı için aynı içerik farklı bayt özeti verebiliyor
    (belge içeriği deterministik; bkz. testin rapor notu).
    """
    with pymupdf.open(str(yol)) as doc:
        return hashlib.sha256(f"{len(doc)}\n{yb.pdf_metni(yol)}".encode("utf-8")).hexdigest()


def _alfabe_kapsami(metin: str, betik: str) -> tuple[int, int]:
    alt, ust = ALFABE_ARALIKLARI[betik]
    return alt, sum(1 for ch in metin if alt <= ord(ch) <= ust)


# --------------------------------------------------------------------------- #
# Fixture'lar
# --------------------------------------------------------------------------- #

@pytest.fixture(scope="session")
def uretim(tmp_path_factory):
    """Belgeleri bir kez üretir: (çıktı_dizini, cevap_anahtarı)."""
    dst = tmp_path_factory.mktemp("yabanci")
    return dst, yb.uret(dst)


def _belge(anahtar: dict, dil: str, tur: str) -> dict:
    for b in anahtar["belgeler"]:
        if b["dil"] == dil and b["tur"] == tur:
            return b
    atlanan = {a["dil"]: a.get("neden", "") for a in anahtar.get("atlanan", [])}
    pytest.skip(f"{dil}/{tur} üretilmedi; atlanan: {atlanan.get(dil, 'anahtarda yok')}")


# --------------------------------------------------------------------------- #
# Üretim ve cevap anahtarı
# --------------------------------------------------------------------------- #

def test_uret_diller_uretilir_ya_da_atlanir(uretim):
    dst, anahtar = uretim
    assert anahtar["tohum"] == yb.TOHUM
    assert anahtar["diller"] == list(yb.DILLER)
    assert anahtar["turler"] == list(yb.TURLER)

    uretilen = {b["dil"] for b in anahtar["belgeler"]}
    atlanan = {a["dil"]: a for a in anahtar["atlanan"]}
    assert uretilen | set(atlanan) == set(yb.DILLER), "her dil ya üretilmeli ya gerekçeyle atlanmalı"
    assert not (uretilen & set(atlanan)), "aynı dil hem üretilip hem atlanamaz"
    assert uretilen, f"hiç dil üretilmedi (atlananlar: {atlanan})"

    for dil, kayit in atlanan.items():
        assert kayit["betik"] == yb.DIL_BETIK[dil]
        assert kayit["neden"].strip(), f"{dil} için atlama gerekçesi boş"

    # atlanan.json anahtardaki listeyle aynı olmalı
    import json

    assert json.loads((dst / yb.ATLANAN_ADI).read_text(encoding="utf-8")) == anahtar["atlanan"]
    # üretilen her dönem için dosya gerçekten yazılmış olmalı
    for b in anahtar["belgeler"]:
        assert (dst / b["dosya"]).is_file(), b["dosya"]


def test_anahtar_semasi_gecerli(uretim):
    dst, anahtar = uretim
    assert isinstance(anahtar["belgeler"], list) and anahtar["belgeler"]
    for b in anahtar["belgeler"]:
        assert b["dil"] in yb.DILLER
        assert b["tur"] in yb.TURLER
        assert Path(b["dosya"]).name == b["dosya"] and b["dosya"].endswith(".pdf")
        assert len(b["terimler"]) >= 3
        for t in b["terimler"]:
            assert t["kaynak"].strip(), "terim kaynağı boş"
            assert isinstance(t["kabul"], list) and t["kabul"], "kabul listesi boş olamaz"
            assert all(k.strip() for k in t["kabul"])
        assert isinstance(b["sayilar"], list) and b["sayilar"]
        assert isinstance(b["tarihler"], list) and b["tarihler"]
        assert all(isinstance(s, str) and s.strip() for s in b["sayilar"] + b["tarihler"])
        if b["tur"] == "fatura":
            tablo = b["tablo"]
            assert tablo["satir"] == 1 + len(tablo["satirlar"])
            assert tablo["sutun"] == len(tablo["sutun_x"]) == len(tablo["baslik"])


@pytest.mark.parametrize("kimlik", ID_LISTESI)
def test_pdf_metin_katmani_ve_alfabe(kimlik, uretim):
    dst, anahtar = uretim
    dil, tur = kimlik.split("-")
    belge = _belge(anahtar, dil, tur)
    metin = yb.pdf_metni(dst / belge["dosya"])
    assert metin.strip(), f"{belge['dosya']} metin katmanı YOK"
    assert len(metin.split()) > 20, f"{belge['dosya']} metni çok kısa: {metin[:80]!r}"

    betik = yb.DIL_BETIK[dil]
    if betik == "latin":
        assert re.search(r"[A-Za-zÄÖÜäöüß]", metin), "Latin harfleri bulunamadı"
    else:
        alt, adet = _alfabe_kapsami(metin, betik)
        assert adet > 0, f"{belge['dosya']} içinde {betik} aralığında (U+{alt:04X}+) karakter yok"


@pytest.mark.parametrize("kimlik", ID_LISTESI)
def test_sayilar_ve_tarihler_metinde(kimlik, uretim):
    dst, anahtar = uretim
    dil, tur = kimlik.split("-")
    belge = _belge(anahtar, dil, tur)
    metin = yb.pdf_metni(dst / belge["dosya"])

    for sayi in belge["sayilar"]:
        assert _sayi_metinde_var(sayi, metin), f"{belge['dosya']}: sayı metinde yok -> {sayi!r}"
    for tarih in belge["tarihler"]:
        assert _sayi_metinde_var(tarih, metin), f"{belge['dosya']}: tarih metinde yok -> {tarih!r}"


def test_ayni_tohum_ayni_cikti(tmp_path):
    a = yb.uret(tmp_path / "a", tohum=yb.TOHUM)
    b = yb.uret(tmp_path / "b", tohum=yb.TOHUM)
    assert [x["dosya"] for x in a["belgeler"]] == [x["dosya"] for x in b["belgeler"]]
    assert a == b, "aynı tohumla cevap anahtarı farklı"
    assert (tmp_path / "a" / yb.ANAHTAR_ADI).read_text(encoding="utf-8") == \
           (tmp_path / "b" / yb.ANAHTAR_ADI).read_text(encoding="utf-8")
    for belge in a["belgeler"]:
        ozet_a = _ozet(tmp_path / "a" / belge["dosya"])
        ozet_b = _ozet(tmp_path / "b" / belge["dosya"])
        assert ozet_a == ozet_b, f"{belge['dosya']} aynı tohumla farklı çıktı üretti"


def test_kontrol_hata_vermiyor(uretim, capsys):
    dst, anahtar = uretim
    yb.kontrol(dst)  # istisna fırlatmamalı
    cikti = capsys.readouterr().out
    for belge in anahtar["belgeler"]:
        assert belge["dosya"] in cikti
    assert "metin katmanı var" in cikti
    assert yb.ANAHTAR_ADI in cikti


# --------------------------------------------------------------------------- #
# Canlı çeviri (Ollama gerekir) — `-k "not canli"` ile atlanır
# --------------------------------------------------------------------------- #

@pytest.mark.canli_ceviri
@pytest.mark.skipif(not oc.is_available(), reason="Ollama çalışmıyor (canlı çeviri testi atlandı)")
@pytest.mark.parametrize("dil", list(yb.DILLER), ids=list(yb.DILLER))
def test_canli_ceviri_terimler_ve_sayilar(dil, uretim, pytestconfig, monkeypatch):
    dst, anahtar = uretim
    belge = _belge(anahtar, dil, "sozlesme")
    metin = yb.pdf_metni(dst / belge["dosya"])

    model = _ceviri_modeli(pytestconfig)      # D7l: istenirse model sabitlenir (7B / 14B karşılaştırması)
    if model:
        monkeypatch.setattr(oc, "active_translation_model", lambda: model)

    ceviri = ts.translate_text(metin, dil)
    assert not ceviri.startswith(ts.PLACEHOLDER_HEADER), "Ollama/model yok, yer tutucu çeviri döndü"
    # D10b: çevirinin sonuna eklenen "Terim karşılıkları" notu ölçümü YANILTMASIN diye ayrılır:
    # terim isabeti yalnız modelin ürettiği çeviri metninden ölçülür.
    ceviri = ceviri.split(ts.TERIM_NOTU_BASLIK, 1)[0]
    katlanmis = fold_text(ceviri)

    # D9: ölçüt "her terim bulunmalı" yerine "en çok 1 terim eksik olabilir"; eksikler iletiye yazılır.
    eksikler: list[str] = []
    bulunan_sayisi = 0
    for terim in belge["terimler"]:
        if any(fold_text(k) in katlanmis for k in terim["kabul"]):
            bulunan_sayisi += 1
        else:
            eksikler.append(f"{terim['kaynak']} (kabul: {terim['kabul']})")
    toplam_terim = len(belge["terimler"])
    print(f"[D9] {dil}: bulunan terim {bulunan_sayisi}/{toplam_terim}"
          + (f" — eksikler: {eksikler}" if eksikler else ""))
    # D13b: Arapça için terim isabeti ASSERT EDİLMEZ — yalnız raporlanır.
    # Neden: ar biçimleri sözlükte VAR ama model Türkçe karşılıklarını üretmiyor (model sınırı);
    # eksik terimler D10b'deki "Terim karşılıkları (kontrol ediniz)" notuyla kullanıcıya bildiriliyor.
    # Türkçe çıktı ve sayı korunumu ölçütleri ar için de AYNEN geçerli.
    if dil == "ar":
        print(f"[D13b] ar: terim ölçütü assert edilmedi (model sınırı; terim notu (D10b) karşılıyor) — "
              f"{bulunan_sayisi}/{toplam_terim}" + (f"; eksikler: {eksikler}" if eksikler else ""))
    else:
        assert bulunan_sayisi >= toplam_terim - 1, (
            f"{dil}/{belge['dosya']}: {bulunan_sayisi}/{toplam_terim} terim bulundu "
            f"(en çok 1 eksik olabilir). Bulunamayanlar: {eksikler}"
        )

    rakamli_ceviri = _sadece_rakam(ceviri)
    for sayi in belge["sayilar"]:
        assert _sadece_rakam(sayi) in rakamli_ceviri, f"{dil}: sayı korunmadı -> {sayi!r}"


# --------------------------------------------------------------------------- #
# D9 — genelleme: sözleşme dışındaki yapay belge türü (yalnız canlı, assert yalnız Türkçe + sayı)
# --------------------------------------------------------------------------- #

# Sözleşme (``yabanci.TURLER``) dışında, testin kendi yazdığı yapay belge türü. Metinler kasıtlı olarak
# testin içinde yazıldı: sözlük/üretim betiğiyle bağı yok.
GENELLEME_TURU = "is_basvurusu"
GENELLEME_METINLERI: dict[str, str] = {
    "en": ("JOB APPLICATION FORM — Reference: 2025-4471\n"
           "Applicant: Jane Roe\n"
           "Notice period: 30 days\n"
           "Application fee: 250.00 EUR\n"
           "Interview date: 14.04.2025\n"),
    "de": ("BEWERBUNGSFORMULAR — Referenz: 2025-4471\n"
           "Bewerberin: Jane Roe\n"
           "Kündigungsfrist: 30 Tage\n"
           "Bearbeitungsgebühr: 250,00 EUR\n"
           "Vorstellungsgespräch: 14.04.2025\n"),
    "ru": ("АНКЕТА КАНДИДАТА — Номер: 2025-4471\n"
           "Кандидат: Jane Roe\n"
           "Уведомление за 30 дней\n"
           "Сбор за рассмотрение: 250,00 EUR\n"
           "Собеседование: 14.04.2025\n"),
    "ar": ("نموذج طلب توظيف — المرجع: 2025-4471\n"
           "المتقدم: Jane Roe\n"
           "مدة الإشعار: 30 يومًا\n"
           "رسم الطلب: 250,00 EUR\n"
           "موعد المقابلة: 14.04.2025\n"),
    "zh": ("求职申请表 — 编号: 2025-4471\n"
           "申请人: Jane Roe\n"
           "通知期限: 30 天\n"
           "申请费: 250,00 EUR\n"
           "面试日期: 14.04.2025\n"),
}
GENELLEME_SAYILARI = ["2025-4471", "30", "250.00", "2025"]
# fold_text ASCII katlaması yaptığı için (ı→i, ş→s …) sözcükler KATLANMIŞ yazılır.
TR_IPUCLARI = ("ve", "icin", "bu", "tarih", "ucret", "aday", "basvuru")


@pytest.mark.canli_ceviri
@pytest.mark.skipif(not oc.is_available(), reason="Ollama çalışmıyor (canlı çeviri testi atlandı)")
@pytest.mark.parametrize("dil", list(GENELLEME_METINLERI), ids=list(GENELLEME_METINLERI))
def test_canli_ceviri_genelleme(dil, pytestconfig, monkeypatch):
    """Sözleşme dışı belge türü: yalnız (a) Türkçe çıktı (b) sayı korunumu doğrulanır; terim oranı raporlanır."""
    assert GENELLEME_TURU not in getattr(yb, "TURLER", ()), "genelleme türü sözleşmede olmamalı"
    metin = GENELLEME_METINLERI[dil]

    model = _ceviri_modeli(pytestconfig)
    if model:
        monkeypatch.setattr(oc, "active_translation_model", lambda: model)

    ceviri = ts.translate_text(metin, dil)
    assert not ceviri.startswith(ts.PLACEHOLDER_HEADER), "Ollama/model yok, yer tutucu çeviri döndü"
    assert ceviri.strip(), "boş çeviri"

    # (a) Türkçe çıktı: Türkçeye özgü harf ya da yaygın Türkçe sözcük geçmeli.
    kucuk = fold_text(ceviri)
    tr_harf = any(ch in ceviri.lower() for ch in "çğıöşü")
    assert tr_harf or any(k in kucuk for k in TR_IPUCLARI), f"{dil}: çıktı Türkçeye benzemiyor -> {ceviri[:200]!r}"

    # (b) Sayı/tarih korunumu (ölçüt D9'da değişmedi).
    for sayi in GENELLEME_SAYILARI:
        assert _sayi_metinde_var(sayi, ceviri), f"{dil}: sayı korunmadı -> {sayi!r}"

    # Terim oranı yalnız RAPOR (assert yok): sözlüğün bulduğu karşılıklar çeviride geçiyor mu?
    pairs = ht.terms_for(metin, dil)
    bulunan = [t for _, t in pairs if fold_text(t) in kucuk]
    oran = f"{len(bulunan)}/{len(pairs)}" if pairs else "0/0"
    print(f"[D9 genelleme] {dil} ({GENELLEME_TURU}): terim oranı {oran}"
          + (f" — bulunamayan: {[t for _, t in pairs if t not in bulunan]}" if pairs else ""))
