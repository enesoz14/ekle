from __future__ import annotations

import time
from pathlib import Path

import pymupdf
import pytest

from src import plat

from src.ai_local import ollama_client as oc
from src.models.schemas import ExportConfig
from src.pdf_engine import hukuk_terimleri as ht
from src.pdf_engine import translator_stamper as ts

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "test_workspace" / "muvekkil_gelen_ham_dosyalar"
INV1 = RAW / "IMG_9921_inv1.pdf"
INV2 = RAW / "IMG_9922_inv2.pdf"
HEADER = "TOP EDGE HEADER - DO NOT OVERWRITE WITH STAMP"

needs_invoices = pytest.mark.skipif(not INV1.exists(), reason="test_workspace yok: setup_test_env.py çalıştırın")


def fake_llm(monkeypatch, response="TİCARİ FATURA #INV-2025-01\nToplam Tutar: 6,200.00 USD", calls=None):
    calls = calls if calls is not None else []
    monkeypatch.setattr(ts.ollama_client, "model_available", lambda m, timeout=5.0: True)
    # D7i: çeviri modeli artık donanıma göre seçilir (active_translation_model). Testler sabit modelle
    # çalışsın diye seçim taklit edilir; böylece donanım/Ollama sorgusu yapılmaz ve beklenti sabit kalır.
    monkeypatch.setattr(ts.ollama_client, "active_translation_model", lambda: "qwen2.5:14b")

    def gen(prompt, model=None, system=None, json_mode=False, temperature=0.0, timeout=0):
        calls.append(dict(prompt=prompt, model=model, system=system, temperature=temperature))
        return response if not callable(response) else response(prompt)

    monkeypatch.setattr(ts.ollama_client, "generate", gen)
    return calls


def red_spans(page):
    out = []
    for b in page.get_text("dict")["blocks"]:
        for line in b.get("lines", []):
            for s in line["spans"]:
                if s["color"] == 0xC80000 and s["text"].strip():
                    out.append(s)
    return out


def span_bbox(page, needle):
    for b in page.get_text("dict")["blocks"]:
        for line in b.get("lines", []):
            for s in line["spans"]:
                if needle in s["text"]:
                    return pymupdf.Rect(s["bbox"])
    return None


# --------------------------------------------------------------------------- #
# Metin / çeviri
# --------------------------------------------------------------------------- #


def test_normalize_text():
    assert ts.normalize_text("a b\r\nc‐d") == "a b\nc-d"
    assert ts.normalize_text("İ") == "İ"  # NFC


def test_chunk_text_respects_limit_and_keeps_content():
    paras = [f"Paragraph {i} " + "word " * 80 for i in range(20)]
    text = "\n\n".join(paras) + "\n\n" + "x" * 4000
    chunks = ts.chunk_text(text, 1500)
    assert len(chunks) > 3
    assert all(len(c) <= 1500 for c in chunks)
    assert "".join(chunks).replace("\n", "").replace(" ", "") == text.replace("\n", "").replace(" ", "")


def test_translate_text_uses_local_llm(monkeypatch):
    calls = fake_llm(monkeypatch, response=lambda p: "```\nÇeviri: \nFATURA\n```")
    long = "\n\n".join(["Invoice line " + "abc " * 100] * 6)
    out = ts.translate_text(long, "en")
    assert len(calls) == len(ts.chunk_text(long)) > 1
    assert all(c["model"] == "qwen2.5:14b" and c["temperature"] == 0.0 for c in calls)
    assert "Türk" in calls[0]["system"] and "İngilizce" in calls[0]["prompt"]
    assert "FATURA" in out and "```" not in out and "Çeviri:" not in out


def test_translate_text_placeholder_when_unavailable(monkeypatch):
    monkeypatch.setattr(ts.ollama_client, "model_available", lambda m, timeout=5.0: False)
    out = ts.translate_text("Invoice INV-1", "en")
    assert out.startswith(ts.PLACEHOLDER_HEADER)
    assert "Invoice INV-1" in out
    assert ts.translate_text("Invoice", "en", use_llm=False).startswith(ts.PLACEHOLDER_HEADER)


def test_translate_text_placeholder_on_llm_error(monkeypatch):
    monkeypatch.setattr(ts.ollama_client, "model_available", lambda m, timeout=5.0: True)

    def boom(*a, **k):
        raise oc.OllamaUnavailableError("down")

    monkeypatch.setattr(ts.ollama_client, "generate", boom)
    assert ts.translate_text("Hello", "en").startswith(ts.PLACEHOLDER_HEADER)


# --------------------------------------------------------------------------- #
# D9 — hukuk terimleri sözlüğünün çeviri istemine bağlanması
# --------------------------------------------------------------------------- #

TERIMSIZ_METIN = "A quick brown fox jumps over the lazy dog on 12.03.2025."
TERIMLI_METIN = (
    "This agreement may be terminated for breach of the confidentiality obligation; "
    "the penalty and the force majeure clauses survive termination."
)


def test_terim_yoksa_istem_eskisiyle_ayni(monkeypatch):
    """Sözlükte terim bulunmayan metinde istem eskisiyle BAYT BAYT aynı kalır."""
    assert ht.terms_for(TERIMSIZ_METIN, "en") == [], "kilit koşulu: metinde sözlük terimi olmalı YOK"

    calls = fake_llm(monkeypatch, response="Hızlı kahverengi tilki tembel köpeğin üstünden atlar.")
    ts.translate_text(TERIMSIZ_METIN, "en")

    beklenen = (
        "Aşağıdaki İngilizce metni Türkçeye çevir. Yalnızca çeviriyi yaz.\n\n"
        f"<<<METİN\n{TERIMSIZ_METIN}\nMETİN>>>"
    )
    assert len(calls) == 1
    assert calls[0]["prompt"] == beklenen
    assert ts.TERIM_BLOK_BASLIK not in calls[0]["prompt"]


def test_terim_varsa_istemde_terim_blogu(monkeypatch):
    """Terim bulunan metinde blok METİN satırından önce eklenir, satırlar '- kaynak → türkçe'."""
    pairs = ht.terms_for(TERIMLI_METIN, "en")
    assert pairs, "beklenen: hukuk terimleri sözlükte bulunmalı"

    calls = fake_llm(monkeypatch, response="Bu sözleşme, gizlilik yükümlülüğünün ihlali nedeniyle feshedilebilir.")
    ts.translate_text(TERIMLI_METIN, "en")
    prompt = calls[0]["prompt"]

    assert prompt.startswith(
        "Aşağıdaki İngilizce metni Türkçeye çevir. Yalnızca çeviriyi yaz.\n\n" + ts.TERIM_BLOK_BASLIK + "\n"
    )
    # Blok her zaman "<<<METİN" satırından ÖNCE gelir.
    assert prompt.index(ts.TERIM_BLOK_BASLIK) < prompt.index("<<<METİN")
    blok = prompt.split("<<<METİN", 1)[0]
    terim_satirlari = [s for s in blok.splitlines() if s.startswith("- ")]
    assert 0 < len(terim_satirlari) <= 25, "blok en çok 25 terim satırı içermeli"
    assert all(" → " in s for s in terim_satirlari)
    for kaynak, turkce in pairs:
        assert f"- {kaynak} → {turkce}" in prompt


def test_ceviri_kapaliyken_terim_blogu_yok(monkeypatch):
    """use_llm=False yolunda model çağrılmaz: yer tutucu eskisiyle aynı, istem hiç kurulmaz."""
    metin = "This agreement may be terminated for breach."
    calls = fake_llm(monkeypatch, response="kullanılmamalı")
    ceviri, model = ts._translate(metin, "en", False)

    assert calls == [], "use_llm=False iken model çağrılmamalı"
    assert model == ""
    assert ceviri == ts._placeholder(ts.normalize_text(metin))


# --------------------------------------------------------------------------- #
# D10b — çeviride karşılığı görünmeyen terimler için sonuna denetim notu
# --------------------------------------------------------------------------- #


def _not_satirlari(metin: str) -> list[str]:
    """Çeviri sonundaki 'Terim karşılıkları' notunun satırları ('- kaynak → türkçe')."""
    govde = metin.split(ts.TERIM_NOTU_BASLIK, 1)[1]
    return [s for s in govde.splitlines() if s.startswith("- ")]


def test_eksik_terim_ceviri_sonunda_not_olarak_eklenir(monkeypatch):
    """Modelin çeviride kullanmadığı terimler, çevirinin SONUNA '- kaynak → türkçe' olarak yazılır."""
    pairs = ht.terms_for(TERIMLI_METIN, "en")
    assert pairs, "kilit koşulu: metinde sözlük terimi bulunmalı"
    ceviri_metni = "Bu sözleşme herhangi bir nedenle sona erdirilebilir."  # sözlük karşılıkları YOK
    fake_llm(monkeypatch, response=ceviri_metni)

    out = ts.translate_text(TERIMLI_METIN, "en")

    assert out.startswith(ceviri_metni), "çeviri metni başta AYNEN korunmalı"
    assert ts.TERIM_NOTU_BASLIK in out
    assert out.index(ceviri_metni) < out.index(ts.TERIM_NOTU_BASLIK), "not çevirinin sonunda olmalı"
    satirlar = _not_satirlari(out)
    assert satirlar, "en az bir eksik terim satırı beklenir"
    for kaynak, turkce in pairs:
        assert f"- {kaynak} → {turkce}" in satirlar


def test_tum_terimler_ceviride_varsa_not_eklenmez(monkeypatch):
    """Türkçe karşılıkların hepsi çeviride geçiyorsa not EKLENMEZ, çıktı modelin yanıtıyla aynı olur."""
    pairs = ht.terms_for(TERIMLI_METIN, "en")
    assert pairs
    ceviri_metni = "Sözleşme metni: " + ", ".join(turkce for _k, turkce in pairs) + "."
    fake_llm(monkeypatch, response=ceviri_metni)

    out = ts.translate_text(TERIMLI_METIN, "en")

    assert out == ceviri_metni
    assert ts.TERIM_NOTU_BASLIK not in out


def test_yer_tutucu_ceviride_terim_notu_eklenmez(monkeypatch):
    """Yer tutucu (çeviri yapılamadı) durumunda not eklenmez; uyarı başlığı korunur."""
    monkeypatch.setattr(ts.ollama_client, "model_available", lambda m, timeout=5.0: False)
    out = ts.translate_text(TERIMLI_METIN, "en")
    assert out.startswith(ts.PLACEHOLDER_HEADER)
    assert ts.TERIM_NOTU_BASLIK not in out
    assert TERIMLI_METIN in out


def test_terim_notu_en_cok_15_satir(monkeypatch):
    """Çok sayıda terim eksik olsa da not en çok 15 satır yazar."""
    anahtarlar = list(ht.TERIMLER["en"])
    metin = "; ".join(anahtarlar) + "."
    assert len(ht.terms_for(metin, "en")) > ts.TERIM_NOTU_SINIR, "kilit koşulu: 15'ten çok terim bulunmalı"
    fake_llm(monkeypatch, response="Yalnız bu cümle çevrildi.")

    out = ts.translate_text(metin, "en")

    assert ts.TERIM_NOTU_BASLIK in out
    assert len(_not_satirlari(out)) == ts.TERIM_NOTU_SINIR == 15


# --------------------------------------------------------------------------- #
# D7g — zaman aşımında anlaşılır uyarı
# --------------------------------------------------------------------------- #


def _zaman_asimi_hatasi() -> Exception:
    """Gerçek zincire benzeyen hata: requests ReadTimeout -> OllamaUnavailableError."""

    class ReadTimeout(Exception):
        pass

    try:
        try:
            raise ReadTimeout("read timed out")
        except ReadTimeout as alt:
            raise oc.OllamaUnavailableError("Ollama'ya bağlanılamadı: read timed out") from alt
    except oc.OllamaUnavailableError as exc:
        return exc
    raise AssertionError("ulaşılmamalı")


def test_zaman_asiminda_yer_tutucu_nedeni_yazar(monkeypatch):
    monkeypatch.setattr(ts.ollama_client, "model_available", lambda m, timeout=5.0: True)

    def zaman_asimi(*a, **k):
        raise _zaman_asimi_hatasi()

    monkeypatch.setattr(ts.ollama_client, "generate", zaman_asimi)
    out = ts.translate_text("Invoice INV-1 total 6,200.00 USD", "en")
    assert out.startswith(ts.PLACEHOLDER_HEADER)
    assert ts.ZAMAN_ASIMI_NOTU in out
    # başlık -> neden -> orijinal metin sırası korunur, orijinal metin kaybolmaz
    assert out.index(ts.PLACEHOLDER_HEADER) < out.index(ts.ZAMAN_ASIMI_NOTU) < out.index("6,200.00 USD")
    assert "zaman aşımına uğradı" in ts.ZAMAN_ASIMI_NOTU and "yavaş" in ts.ZAMAN_ASIMI_NOTU


def test_zaman_asimi_disi_hatada_neden_yazilmaz(monkeypatch):
    monkeypatch.setattr(ts.ollama_client, "model_available", lambda m, timeout=5.0: True)

    def boom(*a, **k):
        raise oc.OllamaUnavailableError("down")

    monkeypatch.setattr(ts.ollama_client, "generate", boom)
    out = ts.translate_text("Hello", "en")
    assert out.startswith(ts.PLACEHOLDER_HEADER)
    assert ts.ZAMAN_ASIMI_NOTU not in out
    assert "Hello" in out
    # model hiç denenmeden (use_llm=False) da neden yazılmaz
    assert ts.ZAMAN_ASIMI_NOTU not in ts.translate_text("Hello", "en", use_llm=False)


def test_ceviri_zaman_asimi_yer_tutucuyu_tanir(monkeypatch):
    class _Sonuc:
        def __init__(self, metin: str) -> None:
            self.translated_text = metin

    assert ts.ceviri_zaman_asimi(_Sonuc(f"{ts.PLACEHOLDER_HEADER}\n\n{ts.ZAMAN_ASIMI_NOTU}\n\nHello"))
    assert not ts.ceviri_zaman_asimi(_Sonuc(f"{ts.PLACEHOLDER_HEADER}\n\nHello"))
    assert not ts.ceviri_zaman_asimi(_Sonuc(""))
    assert not ts.ceviri_zaman_asimi(_Sonuc("TİCARİ FATURA"))

    # gerçek üretim yolu: zaman aşımı -> sonuç "zaman aşımı" olarak tanınır
    monkeypatch.setattr(ts.ollama_client, "model_available", lambda m, timeout=5.0: True)

    def zaman_asimi(*a, **k):
        raise _zaman_asimi_hatasi()

    monkeypatch.setattr(ts.ollama_client, "generate", zaman_asimi)
    assert ts.ceviri_zaman_asimi(_Sonuc(ts.translate_text("Hello", "en")))


# --------------------------------------------------------------------------- #
# D10c — parça boyutu, uyarlanır zaman aşımı, ikiye bölerek yeniden deneme
# --------------------------------------------------------------------------- #


def _cevirici(monkeypatch, model: str = "qwen2.5:7b") -> None:
    """Model/Ollama sorgularını sabitler (gerçek donanım/Ollama çağrısı yapılmaz)."""
    monkeypatch.setattr(ts.ollama_client, "model_available", lambda m, timeout=5.0: True)
    monkeypatch.setattr(ts.ollama_client, "active_translation_model", lambda: model)


def _donanim(monkeypatch, vram: float = 0.0):
    """Donanım profilini taklit eder: ``vram=0`` -> işlemci sınıfı, ``vram>=6`` -> ekran kartı sınıfı."""
    from src import sysinfo

    info = sysinfo.HardwareInfo(cpu_name="test", cores=4, threads=8, ram_gb=32.0,
                                gpu_name="Test GPU" if vram else "", gpu_vram_gb=vram)
    monkeypatch.setattr(sysinfo, "hardware_profile", lambda refresh=False: info)
    return info


def _olcum(monkeypatch, tps=None, prompt_tps=None) -> None:
    """Ölçülen hızları taklit eder (``None`` -> ölçüm yok)."""
    from src import sysinfo

    monkeypatch.setattr(sysinfo, "measured_tokens_per_sec", lambda model=None: tps)
    monkeypatch.setattr(sysinfo, "measured_prompt_tokens_per_sec", lambda model=None: prompt_tps)


def test_parca_siniri_model_ve_donanima_gore(monkeypatch):
    _donanim(monkeypatch)
    assert ts.CHUNK_CHARS_CPU_KUCUK == 1200 and ts.CHUNK_CHARS_CPU_BUYUK == 900
    assert ts.chunk_limit("qwen2.5:7b") == 1200        # işlemcide küçük model
    assert ts.chunk_limit("qwen2.5:14b") == 900        # işlemcide büyük model (daha yavaş -> daha küçük parça)
    _donanim(monkeypatch, vram=12.0)
    assert ts.chunk_limit("qwen2.5:7b") == ts.CHUNK_CHARS == 1500   # ekran kartında eski sınır
    assert ts.chunk_limit("qwen2.5:14b") == ts.CHUNK_CHARS


def test_chunk_text_varsayilan_siniri_donanimdan_alir(monkeypatch):
    _donanim(monkeypatch)
    _cevirici(monkeypatch, "qwen2.5:14b")
    metin = " ".join(["kelime"] * 1400)             # ~9800 karakter, tek uzun satır
    parcalar = ts.chunk_text(metin)
    assert len(parcalar) > 5
    assert max(len(p) for p in parcalar) <= 900     # işlemci + 14B sınırı
    assert "".join(parcalar).replace(" ", "") == metin.replace(" ", "")


def test_zaman_asimi_hesabi_olcume_gore(monkeypatch):
    _donanim(monkeypatch)
    _cevirici(monkeypatch)
    parca = "a" * 1200                              # ~400 token
    _olcum(monkeypatch, tps=1.0, prompt_tps=10.0)
    assert ts._parca_zaman_asimi(parca) == pytest.approx(640.0)   # 1,5*400 + 40
    _olcum(monkeypatch, tps=20.0, prompt_tps=20.0)
    assert ts._parca_zaman_asimi(parca) == ts.ZAMAN_ASIMI_ALT == 300.0   # alt sınır
    _olcum(monkeypatch, tps=0.2, prompt_tps=0.2)
    assert ts._parca_zaman_asimi(parca) == ts.ZAMAN_ASIMI_UST == 900.0   # üst sınır
    _olcum(monkeypatch, tps=None, prompt_tps=None)
    assert ts._parca_zaman_asimi(parca) == ts.ZAMAN_ASIMI_OLCUMSUZ == 600.0


def test_zaman_asiminda_parca_ikiye_bolunup_yeniden_denenir(monkeypatch):
    _donanim(monkeypatch)
    _cevirici(monkeypatch, "qwen2.5:7b")
    cagrilar: list[dict] = []

    def gen(prompt, model=None, system=None, json_mode=False, temperature=0.0, timeout=0):
        cagrilar.append(dict(prompt=prompt, timeout=timeout))
        if len(cagrilar) == 1:
            raise _zaman_asimi_hatasi()
        return "PARÇA ÇEVİRİSİ"

    monkeypatch.setattr(ts.ollama_client, "generate", gen)
    metin = "\n\n".join(["Invoice line " + "abc " * 40] * 3)     # ~520 karakter -> tek parça
    cikti = ts.translate_text(metin, "en")
    assert len(cagrilar) == 3                       # 1 tam parça (zaman aşımı) + 2 yarım parça
    assert cikti.count("PARÇA ÇEVİRİSİ") == 2
    # ilk çağrı tam parçayı, sonrakiler yarıları gönderir (hiçbiri zaman aşımından uzun değil)
    assert len(cagrilar[1]["prompt"]) < len(cagrilar[0]["prompt"])
    assert all(c["timeout"] >= ts.ZAMAN_ASIMI_ALT for c in cagrilar)


def test_ikinci_basarisizlikta_yer_tutucu_ve_uyari(monkeypatch):
    _donanim(monkeypatch)
    _cevirici(monkeypatch, "qwen2.5:7b")
    cagrilar: list[str] = []

    def gen(prompt, model=None, system=None, json_mode=False, temperature=0.0, timeout=0):
        cagrilar.append(prompt)
        raise _zaman_asimi_hatasi()

    monkeypatch.setattr(ts.ollama_client, "generate", gen)
    metin = "\n\n".join(["Invoice line " + "abc " * 40] * 3)
    cikti = ts.translate_text(metin, "en")
    assert cikti.startswith(ts.PLACEHOLDER_HEADER)      # yer tutucu + D7g notu korunur
    assert ts.ZAMAN_ASIMI_NOTU in cikti
    # D14d: her parça bağımsız denenir (tam parça + iki yarım); hepsi başarısız -> belge yer tutucusu.
    assert len(cagrilar) == 3


def test_kisa_parca_ikiye_bolunmez():
    assert ts._parca_ikiye_bol("kısa metin") == ["kısa metin"]
    parcalar = ts._parca_ikiye_bol("a" * 500 + ". " + "b" * 500)
    assert len(parcalar) == 2 and all(parcalar) and "a" in parcalar[0] and "b" in parcalar[1]


# --------------------------------------------------------------------------- #
# D14 — çeviri çıktısı temizliği (ayırıcı/CJK/çevrilmemiş) ve parça bazlı yer tutucu
# --------------------------------------------------------------------------- #

TURKCE_UZUN = (
    "Satıcı, sözleşmede belirtilen malları alıcıya zamanında teslim etmekle yükümlüdür ve "
    "teslimde doğacak gecikmelerden sorumlu olacaktır."
)


class _Sonuc2:
    def __init__(self, metin: str) -> None:
        self.translated_text = metin


def _sirali_llm(monkeypatch, yanitlar):
    """generate taklidi: yanıtlar sırayla döner (sonuncusu tekrarlanır); istisna yükseltilebilir.

    Yanıt bir fonksiyon olabilir (istem metnine göre dallanmak için).
    """
    _donanim(monkeypatch)
    _cevirici(monkeypatch, "qwen2.5:7b")
    cagrilar: list[str] = []
    kuyruk = list(yanitlar)

    def gen(prompt, model=None, system=None, json_mode=False, temperature=0.0, timeout=0):
        cagrilar.append(prompt)
        yanit = kuyruk.pop(0) if len(kuyruk) > 1 else kuyruk[0]
        if callable(yanit):
            yanit = yanit(prompt)
        if isinstance(yanit, Exception):
            raise yanit
        return yanit

    monkeypatch.setattr(ts.ollama_client, "generate", gen)
    return cagrilar


def test_ayiricilar_ciktiya_sizmaz():
    """D14a: istem ayırıcıları (<<<METİN / METİN>>> ve varyantları) temizlenir."""
    assert ts._clean_llm_output("<<<METİN\nTİCARİ FATURA\nMETİN>>>") == "TİCARİ FATURA"
    assert ts._clean_llm_output("```\nİşte çeviri:\n<<< METIN\nFATURA 100 USD\nMETIN >>>\n```") == "FATURA 100 USD"
    assert ts._clean_llm_output("<<<METIN FATURA\nMETIN>>>") == "FATURA"


def test_ayirici_yalniz_satiri_silinir():
    """D21: yalnız ``>>>`` / ``<<<`` içeren satırlar tümüyle silinir, metnin geri kalanı korunur."""
    assert ts._clean_llm_output("FATURA 100 USD\n>>>\nToplam 100 USD") == (
        "FATURA 100 USD\nToplam 100 USD"
    )
    assert ts._clean_llm_output("FATURA\n<<<\nToplam") == "FATURA\nToplam"


def test_metin_jetonu_ayirici_bicimiyle_silinir():
    """D21: ``METİN>>>`` / ``>>>METIN`` gibi birleşik artıklar satırı boş bırakır, satır düşer."""
    assert ts._clean_llm_output("METİN>>>\nFATURA 100 USD") == "FATURA 100 USD"
    assert ts._clean_llm_output("<<<METIN\nFATURA 100 USD") == "FATURA 100 USD"


def test_satir_sonundaki_metin_jetonu_silinir():
    """D21: satırın başında/sonunda ya da tek başına kalan büyük harfli METİN jetonu silinir."""
    assert ts._clean_llm_output("Fatura 100 USD METİN") == "Fatura 100 USD"
    assert ts._clean_llm_output("METIN Fatura 100 USD") == "Fatura 100 USD"
    assert ts._clean_llm_output("Fatura 100 USD\nMETİN\nToplam 100 USD") == (
        "Fatura 100 USD\nToplam 100 USD"
    )


def test_cumle_ici_metin_sozcugu_korunur():
    """D21: cümle içinde küçük harfle anlamlı kullanılan 'metin' sözcüğü SİLİNMEZ."""
    cumle = "Sözleşme metni 12.10.2026 tarihinde imzalanmıştır; metin iki nüshadır."
    assert ts._clean_llm_output(cumle) == cumle
    # Satır başında küçük harfli "metin" de jeton sayılmaz (yalnız BÜYÜK harfli jeton silinir).
    assert ts._clean_llm_output("metin iki nüsha olarak düzenlenmiştir") == (
        "metin iki nüsha olarak düzenlenmiştir"
    )


def test_tam_genislik_ayirici_artiklari_silinir():
    """D21: tam genişlik köşeli ayraçlı (＞＞＞ / ＜＜＜) artıklar da temizlenir."""
    assert ts._clean_llm_output("FATURA\n＞＞＞\nToplam") == "FATURA\nToplam"
    assert ts._clean_llm_output("＜＜＜METİN\nFATURA 100 USD") == "FATURA 100 USD"


def test_yer_tutucu_bos_cikti_ayirici_temizliginde():
    """D21: boş çıktı ve yalnız ayırıcıdan oluşan çıktı boş metin verir (patlamaz)."""
    assert ts._clean_llm_output("") == ""
    assert ts._clean_llm_output(">>>\n<<<") == ""
    assert ts._clean_llm_output("METİN\n>>>\nMETIN") == ""


def test_cjk_karakterli_cikti_bir_kez_yeniden_denenir(monkeypatch):
    """D14b: kaynak dili zh/ja/ko değilse CJK içeren çıktı BİR kez yeniden denenir."""
    cagrilar = _sirali_llm(monkeypatch, ["发票 123 USD", "Fatura 123 USD"])

    out = ts.translate_text("Invoice 123 USD", "en")

    assert len(cagrilar) == 2
    assert out == "Fatura 123 USD"
    assert not ts._cjk_karakter_var(out)


def test_cjk_kaynak_dilinde_yeniden_denenmez(monkeypatch):
    """Kaynak dil zh ise çıktıdaki CJK karakter beklenen durumdur: ek deneme yapılmaz."""
    cagrilar = _sirali_llm(monkeypatch, ["發票號碼 123 USD 總計"])

    out = ts.translate_text("发票编号 123 USD 总计", "zh")

    assert len(cagrilar) == 1
    assert ts._cjk_karakter_var(out)


def test_cjk_ikinci_denemede_de_varsa_deneme_sinirlidir(monkeypatch):
    """D14b: yine CJK varsa (c)'ye düşülür; sonsuz yeniden deneme olmaz."""
    cagrilar = _sirali_llm(monkeypatch, ["发票 100 USD"])

    ts.translate_text("Invoice 100 USD", "en")

    assert len(cagrilar) == 2, "CJK nedeniyle yalnız BİR kez yeniden denenmeli"


def test_cevrilmemis_parca_bir_kez_yeniden_denenir(monkeypatch):
    """D14c: çıktı kaynakla ≥%60 örtüşüyorsa (çevrilmemiş) BİR kez yeniden denenir."""
    kaynak = "The seller shall deliver the goods to the buyer at the port of loading."
    assert ts._sozcuk_ortusmesi(kaynak, kaynak) == 1.0
    cagrilar = _sirali_llm(monkeypatch, [kaynak, TURKCE_UZUN])

    out = ts.translate_text(kaynak, "en")

    assert len(cagrilar) == 2
    assert out.startswith("Satıcı")
    assert kaynak not in out


def test_yabanci_dilde_kalan_cikti_yeniden_denenir(monkeypatch):
    """D14c: çıktı detect_language ile Türkçe değilse BİR kez yeniden denenir."""
    kaynak = "Goods shall be delivered on 12.03.2025."
    ingilizce = ("This document describes the general shipping arrangements between the parties "
                 "involved in the transportation process.")
    assert ts._cevrilmemis_mi(kaynak, ingilizce), "kilit koşulu: taklit çıktı Türkçe sayılmamalı"
    cagrilar = _sirali_llm(monkeypatch, [ingilizce, TURKCE_UZUN])

    out = ts.translate_text(kaynak, "en")

    assert len(cagrilar) == 2
    assert out.startswith("Satıcı")


def test_parca_hatasi_belge_tutucuya_dusurmez(monkeypatch):
    """D14d: bir parça çevrilemezse yalnız O parça orijinal metniyle bırakılır."""
    cagrilar = _sirali_llm(monkeypatch, [
        lambda prompt: TURKCE_UZUN if "seller" in prompt else oc.OllamaUnavailableError("model hatası"),
    ])
    # İki ayrı parça üretmek için parça sınırı küçültülür (donanıma bağlı varsayılan 900–1500).
    monkeypatch.setattr(ts, "chunk_limit", lambda model=None: 60)
    metin = "The seller shall deliver the goods.\n\nThe buyer shall pay the price."

    out = ts.translate_text(metin, "en")

    assert len(cagrilar) == 2
    assert ts.PLACEHOLDER_HEADER not in out, "belge yer tutucuya düşmemeli"
    assert out.startswith("Satıcı"), "çevrilen parça korunur"
    assert ts.PARCA_HATA_BASLIK in out
    assert "The buyer shall pay the price." in out, "çevrilemeyen parça orijinal metniyle kalır"
    assert out.index("Satıcı") < out.index(ts.PARCA_HATA_BASLIK)


def test_tum_parcalar_basarisizsa_belge_yer_tutucusu(monkeypatch):
    """D14d: tüm parçalar başarısızsa eski belge yer tutucusu (parça başlığı değil) döner."""
    _sirali_llm(monkeypatch, [oc.OllamaUnavailableError("model hatası")])

    out = ts.translate_text("Invoice INV-1", "en")

    assert out.startswith(ts.PLACEHOLDER_HEADER)
    assert "Invoice INV-1" in out
    assert ts.PARCA_HATA_BASLIK not in out
    assert ts.ZAMAN_ASIMI_NOTU not in out


def test_kismi_zaman_asiminda_parca_notu_ve_uyari(monkeypatch):
    """D14d + D7g: kısmi zaman aşımında parça notu yazılır, dışa aktarma uyarısı korunur."""
    _sirali_llm(monkeypatch, [
        lambda prompt: TURKCE_UZUN if "seller" in prompt else _zaman_asimi_hatasi(),
    ])
    monkeypatch.setattr(ts, "chunk_limit", lambda model=None: 60)
    metin = "The seller shall deliver the goods.\n\nThe buyer shall pay the price."

    out = ts.translate_text(metin, "en")

    assert ts.PLACEHOLDER_HEADER not in out
    assert ts.PARCA_ZAMAN_ASIMI_NOTU in out
    assert ts.ZAMAN_ASIMI_NOTU not in out, "belge düzeyi not kullanılmamalı"
    assert ts.ceviri_zaman_asimi(_Sonuc2(out)), "kısmi zaman aşımı uyarısı tanınmalı"
    assert "The buyer shall pay the price." in out


def test_system_prompt_ozel_ad_ve_eposta_kurali():
    """D14e: özel ad/kurum/alan adı/e-posta koruma kuralı istemde tek cümle olarak var."""
    assert ("Özel adları, kurum ve şirket adlarını, alan adlarını ve e-posta adreslerini aynen koru; "
            "çevirme.") in ts.SYSTEM_PROMPT


# --------------------------------------------------------------------------- #
# D17 — CJK kalıntısı temizliği ve "en iyi çıktı" seçimi
# --------------------------------------------------------------------------- #


def test_cjk_temizle_karakterleri_ve_bosluklari_toparlar():
    """D17a: kalan CJK karakterleri ve yanlarındaki CJK noktalaması silinir, çift boşluk kalmaz."""
    assert ts._cjk_temizle("Fatura  发票  123 USD 。") == "Fatura 123 USD"
    assert ts._cjk_temizle("Toplam: 500 USD 。\n总 计") == "Toplam: 500 USD"
    assert ts._cjk_temizle("") == ""
    assert ts._cjk_temizle("Fatura 123 USD") == "Fatura 123 USD", "temiz metin değişmez"


def test_cjk_kalintisi_cikti_dan_silinir(monkeypatch):
    """D17a: yeniden denemeden sonra da kalan CJK karakterleri parçadan SİLİNİR (kaynak dil en)."""
    kirli = "发票。 Fatura 123 USD 总"
    cagrilar = _sirali_llm(monkeypatch, [kirli, kirli])

    out = ts.translate_text("Invoice 123 USD", "en")

    assert len(cagrilar) == 2, "CJK nedeniyle yalnız BİR kez yeniden denenmeli"
    assert not ts._cjk_karakter_var(out), out
    assert out == "Fatura 123 USD", out
    assert "  " not in out, "çift boşluk temizlenmeli"


def test_cjk_temizleme_kaynak_cjk_ise_yapilmaz(monkeypatch):
    """D17a: kaynak dil zh/ja/ko ise CJK karakter beklenir; çıktı DEĞİŞMEZ, temizlik yapılmaz."""
    cagrilar = _sirali_llm(monkeypatch, ["發票號碼 123 USD 總計"])

    out = ts.translate_text("发票编号 123 USD 总计", "zh")

    assert len(cagrilar) == 1
    assert ts._cjk_karakter_var(out)
    assert out == "發票號碼 123 USD 總計"


def test_daha_iyi_cikti_olcut_sirasi():
    """D17b: önce CJK sayısı, sonra çevrilmemişlik, sonra kaynağa yakın uzunluk; eşitlikte ilk."""
    kaynak = "Invoice 123 USD"
    cjk_li = "Fatura 123 USD 发票"
    temiz = "Fatura 123 USD"
    assert ts._daha_iyi_cikti(kaynak, cjk_li, temiz) == temiz
    assert ts._daha_iyi_cikti(kaynak, temiz, cjk_li) == temiz
    # CJK eşitse kaynakla örtüşen (çevrilmemiş) aday kaybeder
    assert ts._daha_iyi_cikti(kaynak, "Invoice 123 USD", temiz) == temiz
    # ikisi de temizse kaynağa daha yakın uzunluk kazanır
    assert ts._daha_iyi_cikti(kaynak, "Fatura 123 USD tutarı", "Fatura 123") == "Fatura 123"
    # boş yeniden deneme adayı ilk çıktıyı düşürmez
    assert ts._daha_iyi_cikti(kaynak, temiz, "   ") == temiz


def test_az_cjk_li_aday_tercih_edilir(monkeypatch):
    """D17b: yeniden deneme daha çok CJK üretirse, ilk (daha iyi) aday seçilir."""
    cagrilar = _sirali_llm(monkeypatch, ["Fatura 123 USD 发", "发票 发票 Fatura 123 USD tutar"])

    out = ts.translate_text("Invoice 123 USD", "en")

    assert len(cagrilar) == 2
    assert out == "Fatura 123 USD", out


def test_yeniden_deneme_hatasinda_ilk_cikti_korunur(monkeypatch):
    """D17c: yeniden deneme zaman aşımı/hata verirse İLK çıktı (temizlenmiş) korunur, parça düşmez."""
    cagrilar = _sirali_llm(monkeypatch, ["Fatura 123 USD 发票", _zaman_asimi_hatasi()])

    out = ts.translate_text("Invoice 123 USD", "en")

    assert len(cagrilar) == 2
    assert out == "Fatura 123 USD", out
    assert ts.PLACEHOLDER_HEADER not in out, "belge yer tutucuya düşmemeli"
    assert ts.PARCA_HATA_BASLIK not in out, "parça yer tutucuya düşmemeli"


def test_tum_cikti_cjk_ise_ceviri_yok_sayilir(monkeypatch):
    """D17a: temizlikten sonra metin kalmazsa çeviri yok sayılır (eski belge yer tutucusu)."""
    cagrilar = _sirali_llm(monkeypatch, ["发票。", "发票。"])

    out = ts.translate_text("Invoice INV-1", "en")

    assert len(cagrilar) == 2
    assert out.startswith(ts.PLACEHOLDER_HEADER)
    assert "Invoice INV-1" in out
    assert not ts._cjk_karakter_var(out), "yer tutucuda CJK kalıntısı olmamalı"


# --------------------------------------------------------------------------- #
# Çeviri PDF'i
# --------------------------------------------------------------------------- #


def test_render_translation_pdf_multipage_turkish(tmp_path):
    body = "TİCARİ FATURA #INV-2025-01\nŞirket: Ğüşöç İı\n\n" + ("Uzun satır denemesi " * 600)
    p = ts.render_translation_pdf(body, tmp_path / "t.pdf", source_note="Kaynak belge: a.pdf, sayfa 1-1 · Dil: EN")
    doc = pymupdf.open(p)
    assert len(doc) >= 2
    t0 = doc[0].get_text()
    assert "TÜRKÇE ÇEVİRİ" in t0 and "Kaynak belge: a.pdf, sayfa 1-1 · Dil: EN" in t0
    assert "INV-2025-01" in t0 and "Şirket: Ğüşöç İı" in t0
    assert " " not in t0 and "‐" not in t0
    for page in doc:
        for b in page.get_text("blocks"):
            assert b[1] > page.rect.height * 0.07, "üst %7'lik bant boş olmalı"
    fonts = {f[3] for f in doc[0].get_fonts()}
    aile = "Noto" if plat.mac_mu() else "Segoe"
    assert any(aile in f and "+" in f for f in fonts), fonts  # alt küme gömülü
    assert p.stat().st_size < 400_000
    assert " " not in t0 and "‐" not in t0


def test_rendered_pdf_extracts_ascii_and_turkish_verbatim(tmp_path):
    line = "".join(chr(c) for c in range(0x21, 0x7F)) + " ÇçĞğİıÖöŞşÜü €₺ — “a” ‘b’ …"
    p = ts.render_translation_pdf(line, tmp_path / "a.pdf", title="BAŞLIK (DENEME) - 1")
    text = pymupdf.open(p)[0].get_text().replace("\n", "")  # uzun "kelime" satıra bölünür
    for chunk in line.split(" "):
        assert chunk in text, chunk
    assert "BAŞLIK (DENEME) - 1" in text


@needs_invoices
def test_translate_segment_mocked(monkeypatch, tmp_path):
    calls = fake_llm(monkeypatch)
    res = ts.translate_segment(INV1, 0, 0, "doc1", None, "en", tmp_path)
    assert "COMMERCIAL INVOICE #INV-2025-01" in calls[0]["prompt"]
    assert res.model == "qwen2.5:14b" and res.document_id == "doc1" and res.segment_id is None
    assert res.pdf_path.exists() and res.pdf_path.parent == tmp_path
    text = pymupdf.open(res.pdf_path)[0].get_text()
    assert "Kaynak belge: IMG_9921_inv1.pdf, sayfa 1 · Dil: EN" in text
    assert "INV-2025-01" in text and "6,200.00" in text


@needs_invoices
def test_translate_segment_placeholder(monkeypatch, tmp_path):
    monkeypatch.setattr(ts.ollama_client, "model_available", lambda m, timeout=5.0: False)
    res = ts.translate_segment(INV1, 0, 0, "doc1", "seg1", "en", tmp_path)
    assert res.model == ""
    assert res.translated_text.startswith(ts.PLACEHOLDER_HEADER)
    assert "OTOMATİK ÇEVİRİ YAPILAMADI" in pymupdf.open(res.pdf_path)[0].get_text()


# --------------------------------------------------------------------------- #
# Damga
# --------------------------------------------------------------------------- #


@needs_invoices
def test_stamp_invoice_red_extractable_and_clear_of_header(tmp_path):
    cfg = ExportConfig(output_dir=tmp_path)
    stamp = "EK-3 Belge No. 1 Orijinal"
    src = pymupdf.open(INV1)
    orig_header = span_bbox(src[0], HEADER)
    out = ts.stamp_pages(INV1, 0, 0, stamp, cfg)
    page = out[0]
    W, H = page.rect.width, page.rect.height
    assert (W, H) == (src[0].rect.width, src[0].rect.height)
    assert stamp in page.get_text()

    reds = red_spans(page)
    assert [s["text"] for s in reds] == [stamp]
    assert reds[0]["color"] == 0xC80000
    sbox = pymupdf.Rect(reds[0]["bbox"])

    # %93 ölçek, yatayda ortalı, alta yaslı
    s = cfg.page_scale
    expected = pymupdf.Rect(orig_header.x0 * s + W * (1 - s) / 2, orig_header.y0 * s + H * (1 - s),
                            orig_header.x1 * s + W * (1 - s) / 2, orig_header.y1 * s + H * (1 - s))
    header = span_bbox(page, HEADER)
    for a, b in zip(header, expected):
        assert abs(a - b) < 1.0
    assert abs(header.width / orig_header.width - 0.93) < 0.01
    content = ts.scaled_content_rect(page.rect, s)
    assert abs(content.y1 - H) < 1e-6 and abs(content.height / H - 0.93) < 1e-6

    # Damga üst bantta, sağ yarıda, başlıkla ve içerikle kesişmiyor
    assert not sbox.intersects(header)
    assert sbox.y1 <= H * (1 - s)
    assert sbox.x0 > W / 2
    for b in page.get_text("blocks"):
        if stamp not in b[4]:
            assert not sbox.intersects(pymupdf.Rect(b[:4]))
    # kenarlık çizimi de bant içinde
    for d in page.get_drawings():
        if d.get("color") and abs(d["color"][0] - 200 / 255) < 0.01:
            assert d["rect"].y1 <= H * (1 - s) + 0.5


@needs_invoices
def test_stamp_multipage_range(tmp_path):
    cfg = ExportConfig(output_dir=tmp_path)
    src = pymupdf.open()
    src.insert_pdf(pymupdf.open(INV1))
    src.insert_pdf(pymupdf.open(INV2))
    src.insert_pdf(pymupdf.open(INV1))
    out = ts.stamp_pages(src, 1, 2, "EK-2 TR", cfg)
    assert len(out) == 2
    assert "INV-2025-02" in out[0].get_text() and "INV-2025-01" in out[1].get_text()
    for p in out:
        assert [s["text"] for s in red_spans(p)] == ["EK-2 TR"]
    with pytest.raises(ValueError):
        ts.stamp_pages(src, 2, 5, "x", cfg)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("size", [(595, 842), (842, 595), (612, 1008), (300, 200)])
def test_stamp_rotation_and_page_sizes(tmp_path, rotation, size):
    cfg = ExportConfig(output_dir=tmp_path)
    src = pymupdf.open()
    p = src.new_page(width=size[0], height=size[1])
    p.insert_text((10, 18), "TOPLEFT", fontsize=9)
    p.insert_text((size[0] - 70, 18), "TOPRIGHT", fontsize=9)
    p.set_rotation(rotation)
    visual = {w: pymupdf.Rect(span_bbox(p, w)) * p.rotation_matrix for w in ("TOPLEFT", "TOPRIGHT")}
    vr = p.rect
    out = ts.stamp_pages(src, 0, 0, "EK-12 Belge No. 3 Orijinal", cfg)
    page = out[0]
    assert page.rotation == 0
    assert (round(page.rect.width), round(page.rect.height)) == (round(vr.width), round(vr.height))
    W, H = page.rect.width, page.rect.height
    s = cfg.page_scale
    reds = red_spans(page)
    assert len(reds) == 1 and reds[0]["text"] == "EK-12 Belge No. 3 Orijinal"
    sbox = pymupdf.Rect(reds[0]["bbox"])
    assert sbox.y1 <= H * (1 - s) + 0.01 and sbox.y0 >= 0 and sbox.x1 <= W and sbox.x0 >= 0
    for word, vbox in visual.items():
        exp = pymupdf.Rect(vbox.x0 * s + W * (1 - s) / 2, vbox.y0 * s + H * (1 - s),
                           vbox.x1 * s + W * (1 - s) / 2, vbox.y1 * s + H * (1 - s))
        got = span_bbox(page, word)
        assert got is not None
        assert abs(got.x0 - exp.x0) < 1.5 and abs(got.y0 - exp.y0) < 1.5, (word, got, exp)
        assert not sbox.intersects(got)


def test_stamp_custom_color_and_font(tmp_path):
    cfg = ExportConfig(output_dir=tmp_path, stamp_font_size=14, page_scale=0.95)
    src = pymupdf.open()
    src.new_page()
    page = ts.stamp_pages(src, 0, 0, "EK-1", cfg)[0]
    s = red_spans(page)[0]
    assert s["color"] == 0xC80000 and abs(s["size"] - 14) < 0.1
    assert pymupdf.Rect(s["bbox"]).y1 <= page.rect.height * 0.05


# --------------------------------------------------------------------------- #
# D18 — satır/blok düzeyinde çevrilmemiş içerik
# --------------------------------------------------------------------------- #

BLOK_ING = "The seller shall deliver the goods to the buyer at the port of loading."
BLOK_TR = "Satıcı, malları yükleme limanında alıcıya teslim etmekle yükümlüdür."


def _llm_parca_taklidi(monkeypatch, cevap):
    """``_llm_parca`` taklidi: çevrilen parçaları sırayla kaydeder (D18 testleri).

    ``cevap`` metin, fonksiyon ya da istisna olabilir; istisna ise yükseltilir.
    """
    cagrilar: list[str] = []

    def fake(chunk, source_language, model):
        cagrilar.append(chunk)
        sonuc = cevap(chunk) if callable(cevap) else cevap
        if isinstance(sonuc, Exception):
            raise sonuc
        return sonuc

    monkeypatch.setattr(ts, "_llm_parca", fake)
    return cagrilar


def test_blok_duzelt_cevrilmemis_satiri_yeniden_cevirir(monkeypatch):
    """D18: çevrilmeden kalan satır TEK BAŞINA bir kez yeniden çevrilir, Türkçe satıra dokunulmaz."""
    assert ts._blok_cevrilmemis_mi(BLOK_ING, BLOK_ING), "kilit koşulu: satır çevrilmemiş sayılmalı"
    assert not ts._blok_cevrilmemis_mi(BLOK_ING, BLOK_TR), "Türkçe satır çevrilmemiş sayılmamalı"
    cagrilar = _llm_parca_taklidi(monkeypatch, BLOK_TR)
    butce = [ts.BLOK_YENIDEN_DENEME_SINIR]

    yeni = ts._bloklari_duzelt(f"{BLOK_TR}\n{BLOK_ING}", BLOK_ING, "en", "qwen2.5:7b", butce)

    assert cagrilar == [BLOK_ING], "yalnız çevrilmemiş satır yeniden gönderilmeli"
    assert BLOK_ING not in yeni
    assert yeni.split("\n") == [BLOK_TR, BLOK_TR]
    assert butce[0] == ts.BLOK_YENIDEN_DENEME_SINIR - 1


def test_blok_ikinci_denemede_de_cevrilmezse_not_eklenir(monkeypatch):
    """D18: yeniden deneme de çevrilmemiş dönerse satırın sonuna [çevrilemedi] yazılır."""
    cagrilar = _llm_parca_taklidi(monkeypatch, BLOK_ING)

    yeni = ts._bloklari_duzelt(BLOK_ING, BLOK_ING, "en", "qwen2.5:7b", [ts.BLOK_YENIDEN_DENEME_SINIR])

    assert len(cagrilar) == 1
    assert yeni == f"{BLOK_ING} {ts.CEVRILEMEDI_NOTU}"


def test_blok_hatasi_notla_kapatilir_parca_dusmez(monkeypatch):
    """D18: yeniden çeviri hata/zaman aşımı verirse çökmez; satır notla kalır."""
    cagrilar = _llm_parca_taklidi(monkeypatch, oc.OllamaUnavailableError("model hatası"))

    yeni = ts._bloklari_duzelt(f"{BLOK_TR}\n{BLOK_ING}", BLOK_ING, "en", "qwen2.5:7b", [1])

    assert len(cagrilar) == 1
    assert yeni.split("\n") == [BLOK_TR, f"{BLOK_ING} {ts.CEVRILEMEDI_NOTU}"]


def test_blok_denetimi_kisa_ve_ozel_satirlari_atlar(monkeypatch):
    """D18: <6 sözcüklü, yalnız özel ad/e-posta/URL/sayı/tarih içeren satırlar denenmez."""
    cagrilar = _llm_parca_taklidi(monkeypatch, BLOK_TR)
    cikti = "\n".join([
        "ACME HOLDING ANONIM SIRKETI ADANA MERKEZ SUBESI",
        "Fatura No: INV-2025-01",
        "Bilgi için info@acme-holding.com adresine yazın",
        "https://www.acme-holding.com/invoice/details sayfasına bakınız",
        "12.03.2025 / 6.200,00 USD",
    ])

    yeni = ts._bloklari_duzelt(cikti, BLOK_ING, "en", "qwen2.5:7b", [ts.BLOK_YENIDEN_DENEME_SINIR])

    assert cagrilar == [], "bu satırlar için model çağrılmamalı"
    assert yeni == cikti


def test_blok_denemesi_belge_basina_sinirli(monkeypatch):
    """D18: belge başına en çok 3 blok yeniden denemesi yapılır; kalanlar notlanır."""
    cagrilar = _llm_parca_taklidi(monkeypatch, BLOK_ING)
    cikti = "\n".join(f"{BLOK_ING} {i}" for i in range(5))
    butce = [ts.BLOK_YENIDEN_DENEME_SINIR]

    yeni = ts._bloklari_duzelt(cikti, BLOK_ING, "en", "qwen2.5:7b", butce)

    assert len(cagrilar) == ts.BLOK_YENIDEN_DENEME_SINIR
    assert butce[0] == 0
    assert yeni.count(ts.CEVRILEMEDI_NOTU) == 5, "hiçbiri çevrilmedi: hepsi notlanmalı"


def test_ceviri_akisi_cevrilmemis_satiri_duzeltir(monkeypatch):
    """D18 (uçtan uca): parça çevirisi sonrası kalan İngilizce satır blok olarak düzeltilir."""
    _donanim(monkeypatch)
    _cevirici(monkeypatch, "qwen2.5:7b")
    ikinci = "The buyer shall pay the price on the agreed payment date."
    # İlk (parça) çevirisi ikinci satırı çevirmeden bırakır; blok denemesi o satırı çevirir.
    cagrilar = _llm_parca_taklidi(
        monkeypatch,
        lambda chunk: f"{BLOK_TR}\n{BLOK_ING}" if "\n" in chunk else BLOK_TR,
    )

    out = ts.translate_text(f"{BLOK_ING}\n{ikinci}", "en")

    assert cagrilar[-1] == BLOK_ING, "son çağrı çevrilmemiş satırın kendisi olmalı"
    assert BLOK_ING not in out, "çevrilmemiş satır çıktıda kalmamalı"
    assert out.count(BLOK_TR) == 2
    assert ts.PLACEHOLDER_HEADER not in out and ts.PARCA_HATA_BASLIK not in out


# --------------------------------------------------------------------------- #
# D22 — küçük düzeltmeler: CJK temizliği yalnız gerektiğinde + özel satır kapsamı
# --------------------------------------------------------------------------- #


def test_cjk_temizle_cjk_yoksa_metne_dokunmaz():
    """D22: metinde CJK yoksa ``_cjk_temizle`` metni DEĞİŞTİRMEZ (çift boşluk/boş satır korunur)."""
    metin = "Fatura  123  USD \n\nToplam: 500 USD  "
    assert ts._cjk_temizle(metin) == metin
    duz = "Satıcı  alıcıya\nteslim eder."
    assert ts._cjk_temizle(duz) == duz


def test_cjk_temizle_cjk_varsa_hala_temizler():
    """D22: CJK varsa eski davranış korunur (karakterler silinir, çift boşluk toparlanır)."""
    assert ts._cjk_temizle("Fatura  发票  123 USD") == "Fatura 123 USD"
    assert ts._cjk_temizle("Fatura 123 USD") == "Fatura 123 USD"


def test_yalniz_ozel_mi_eposta_satirlarini_kapsar():
    """D22: e-posta/iletişim satırları özel sayılır; düz uzun cümle sayılmaz."""
    assert ts._yalniz_ozel_mi("E-posta: info@acme-holding.com")
    assert ts._yalniz_ozel_mi("Tel: 0532 000 00 00 Faks: 0532 000 00 01 E-posta: satis@acme.com")
    assert not ts._yalniz_ozel_mi(
        "Please send the signed contract to info@acme-holding.com before the deadline ends"
    )


def test_yalniz_ozel_mi_dosya_adi_listelerini_kapsar():
    """D22: dosya adı listeleri özel sayılır; dosya adı geçen düz cümle sayılmaz."""
    assert ts._yalniz_ozel_mi("Ekler: sozlesme.pdf, fatura.docx, dekont.pdf")
    assert ts._yalniz_ozel_mi("belge.pdf belge.docx belge.xlsx")
    assert not ts._yalniz_ozel_mi(
        "Please check sozlesme.pdf and send the corrected version back to us today"
    )


def test_yalniz_ozel_mi_ad_listelerini_kapsar():
    """D22: "Ad Soyad; Ad Soyad" biçimli ad listeleri özel sayılır."""
    assert ts._yalniz_ozel_mi("Ahmet Yılmaz; Mehmet Demir; Ayşe Kaya")
    assert ts._yalniz_ozel_mi("Jan van der Berg; Peter Schmidt")
    assert not ts._yalniz_ozel_mi("The seller shall deliver; the buyer shall pay the price")


def test_blok_denetimi_iletisim_ve_dosya_satirlarina_not_eklemez(monkeypatch):
    """D22: e-posta/dosya adı satırları yeniden denenmez ve ``[çevrilemedi]`` notu ALMAZ."""
    cagrilar = _llm_parca_taklidi(monkeypatch, BLOK_ING)
    cikti = "\n".join([
        "E-posta: info@acme-holding.com Tel: 0532 000 00 00 Faks: 0532 000 00 01",
        "Ekler: sozlesme.pdf, fatura.docx, dekont.pdf ve nusha.docx",
    ])

    yeni = ts._bloklari_duzelt(cikti, BLOK_ING, "en", "qwen2.5:7b", [ts.BLOK_YENIDEN_DENEME_SINIR])

    assert cagrilar == [], "bu satırlar için model çağrılmamalı"
    assert yeni == cikti
    assert ts.CEVRILEMEDI_NOTU not in yeni


# --------------------------------------------------------------------------- #
# Canlı Ollama testi (opsiyonel)
# --------------------------------------------------------------------------- #


@pytest.mark.ollama
@needs_invoices
def test_live_translation_invoice(tmp_path):
    aktif = oc.active_translation_model()   # donanıma göre seçilen model (D7i)
    if not oc.model_available(aktif):
        pytest.skip(f"{aktif} yüklü değil / Ollama kapalı")
    t0 = time.perf_counter()
    res = ts.translate_segment(INV1, 0, 0, "inv1", None, "en", tmp_path)
    elapsed = time.perf_counter() - t0
    print(f"\n[canlı çeviri] {elapsed:.1f} sn\n{res.translated_text}")
    if ts.ceviri_zaman_asimi(res):
        # Makine yoğunken (başka testler/Ollama yükü) model 300 sn'de yanıt veremeyebilir: bu bir ürün
        # hatası değil, canlı doğrulamanın yapılamaması; yer tutucu çıktıya karşı doğruluk iddiası yürütülmez.
        pytest.skip(f"Ollama zaman aşımına uğradı ({elapsed:.0f} sn); canlı çeviri doğrulanamadı")
    txt = res.translated_text
    assert res.model == aktif
    assert "INV-2025-01" in txt
    assert "6,200.00" in txt or "6.200,00" in txt
    assert "fatura" in txt.casefold()
    assert "AEGEAN STAR" in txt  # özel ad çevrilmemeli
    pdf_text = pymupdf.open(res.pdf_path)[0].get_text()
    assert "INV-2025-01" in pdf_text
