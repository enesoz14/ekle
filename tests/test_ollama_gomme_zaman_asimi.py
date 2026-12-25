"""Gömme (embed) zaman aşımı + metin modeli boşaltma + yeniden deneme + devre kesici (12.11 bulgusu).

4 GB ekran kartında metin modeli (qwen2.5:7b) yüklüyken bge-m3 ``/api/embed`` isteği süresiz asılıyordu.
Tümü sahte HTTP ile; gerçek Ollama gerekmez.
"""

from __future__ import annotations

import pytest

from src.ai_local import document_splitter as ds
from src.ai_local import matcher
from src.ai_local import ollama_client as oc


class SahteOllama:
    """``oc._http`` yerine geçer; çağrıları kaydeder. ``embed_planı``: her /api/embed çağrısı için
    'zaman_asimi' | 'ok' (sırayla; bitince 'ok')."""

    def __init__(self, embed_plani=(), yuklu=("qwen2.5:7b", "bge-m3:latest")):
        self.embed_plani = list(embed_plani)
        self.yuklu = list(yuklu)
        self.cagrilar: list[tuple[str, str, dict | None, float]] = []

    def __call__(self, method, path, json_body=None, timeout=300.0, base_url=""):
        self.cagrilar.append((method, path, json_body, timeout))
        if path == "/api/embed":
            adim = self.embed_plani.pop(0) if self.embed_plani else "ok"
            if adim == "zaman_asimi":
                raise oc.OllamaTimeoutError("Ollama'ya bağlanılamadı: Read timed out")
            n = len(json_body["input"])
            return {"embeddings": [[1.0, 0.0]] * n}
        if path == "/api/ps":
            return {"models": [{"name": a} for a in self.yuklu]}
        if path == "/api/generate":
            return {"response": "", "done": True}
        raise AssertionError(f"beklenmeyen istek: {method} {path}")

    def yollar(self, yol):
        return [c for c in self.cagrilar if c[1] == yol]

    def bosaltilanlar(self):
        return [c[2]["model"] for c in self.yollar("/api/generate") if c[2].get("keep_alive") == 0]


@pytest.fixture(autouse=True)
def _koruma_sifirla():
    oc.baglanti_korumasi_sifirla()       # sahte bağlantı zaman aşımı sonraki teste taşınmasın
    yield
    oc.baglanti_korumasi_sifirla()


@pytest.fixture(autouse=True)
def _kesici_sifirla():
    oc.embed_devre_kesici_sifirla()
    yield
    oc.embed_devre_kesici_sifirla()


def _kur(monkeypatch, **kw) -> SahteOllama:
    sahte = SahteOllama(**kw)
    monkeypatch.setattr(oc, "_http", sahte)
    return sahte


# --------------------------------------------------------------------------- normal yol


def test_normal_yol_degismedi(monkeypatch):
    sahte = _kur(monkeypatch)
    assert oc.embed(["a", "b"]) == [[1.0, 0.0], [1.0, 0.0]]
    (cagri,) = sahte.yollar("/api/embed")
    assert cagri[2]["model"] == oc.DEFAULT_EMBED_MODEL
    assert cagri[2]["input"] == ["a", "b"]
    assert cagri[2]["keep_alive"] == oc.KEEP_ALIVE
    assert cagri[3] == oc.EMBED_TIMEOUT == 30.0          # gömme için kısa zaman aşımı
    assert len(sahte.yollar("/api/ps")) == 1 and sahte.bosaltilanlar() == []   # yalnız yüklü-mü denetimi; boşaltma yok
    assert oc.embed([]) == []
    assert not oc.embed_devre_kesici_acik()


def test_acik_zaman_asimi_verilirse_ezilmez(monkeypatch):
    sahte = _kur(monkeypatch)
    oc.embed(["a"], timeout=7.5)
    assert sahte.yollar("/api/embed")[0][3] == 7.5


def test_timeout_alt_sinif_ve_genel_istisna():
    # Çağıranlar yalnız OllamaUnavailableError yakalar; zaman aşımı onun alt sınıfı olmalı.
    assert issubclass(oc.OllamaTimeoutError, oc.OllamaUnavailableError)
    assert issubclass(oc.EmbedDevreKesiciAcikError, oc.OllamaUnavailableError)


def test_http_requests_timeout_alt_siniga_cevrilir(monkeypatch):
    import requests

    def patla(*a, **k):
        raise requests.ReadTimeout("zaman aşımı")

    monkeypatch.setattr(oc._session, "request", patla)
    with pytest.raises(oc.OllamaTimeoutError):
        oc._http("POST", "/api/embed", {})

    def baglanti(*a, **k):
        raise requests.ConnectionError("reddedildi")

    monkeypatch.setattr(oc._session, "request", baglanti)
    with pytest.raises(oc.OllamaUnavailableError) as ei:
        oc._http("POST", "/api/embed", {})
    assert not isinstance(ei.value, oc.OllamaTimeoutError)   # bağlantı hatası zaman aşımı sayılmaz


# --------------------------------------------------------------------------- boşalt + yeniden dene


def test_zaman_asimi_metin_modeli_bosaltilir_ve_yeniden_denenir(monkeypatch):
    sahte = _kur(monkeypatch, embed_plani=["zaman_asimi", "ok"])
    assert oc.embed(["a", "b"]) == [[1.0, 0.0], [1.0, 0.0]]
    assert len(sahte.yollar("/api/embed")) == 2                      # tam bir kez yeniden denendi
    assert sahte.bosaltilanlar() == ["qwen2.5:7b"]                   # gömme modeli (bge-m3) boşaltılmadı
    sira = [c[1] for c in sahte.cagrilar]
    assert sira == ["/api/ps", "/api/embed", "/api/ps", "/api/generate", "/api/embed"]   # yüklü-mü, dene, boşalt, tekrar
    assert not oc.embed_devre_kesici_acik()                          # başarı sayacı sıfırladı


def test_birden_cok_metin_modeli_hepsi_bosaltilir(monkeypatch):
    sahte = _kur(monkeypatch, embed_plani=["zaman_asimi", "ok"],
                 yuklu=("qwen2.5:14b", "bge-m3", "qwen2.5:7b"))
    oc.embed(["a"])
    assert sorted(sahte.bosaltilanlar()) == ["qwen2.5:14b", "qwen2.5:7b"]


def test_ps_basarisiz_olsa_da_yeniden_denenir(monkeypatch):
    sahte = _kur(monkeypatch, embed_plani=["zaman_asimi", "ok"])
    asil = sahte.__call__

    def ps_patlar(method, path, json_body=None, timeout=300.0, base_url=""):
        if path == "/api/ps":
            raise oc.OllamaUnavailableError("ps yok")
        return asil(method, path, json_body, timeout, base_url)

    monkeypatch.setattr(oc, "_http", ps_patlar)
    assert oc.embed(["a"]) == [[1.0, 0.0]]


def test_bosaltma_hatasi_digerlerini_engellemez(monkeypatch):
    sahte = _kur(monkeypatch, embed_plani=["zaman_asimi", "ok"], yuklu=("model-a", "model-b"))
    asil = sahte.__call__

    def a_patlar(method, path, json_body=None, timeout=300.0, base_url=""):
        if path == "/api/generate" and json_body["model"] == "model-a":
            raise oc.OllamaUnavailableError("boşaltılamadı")
        return asil(method, path, json_body, timeout, base_url)

    monkeypatch.setattr(oc, "_http", a_patlar)
    assert oc.embed(["a"]) == [[1.0, 0.0]]
    assert sahte.bosaltilanlar() == ["model-b"]


# --------------------------------------------------------------------------- yedek yola düşme


def test_iki_kez_zaman_asimi_istisna_firlatir(monkeypatch, caplog):
    sahte = _kur(monkeypatch, embed_plani=["zaman_asimi", "zaman_asimi"])
    with caplog.at_level("WARNING", logger="ekle.llm"):
        with pytest.raises(oc.OllamaUnavailableError):
            oc.embed(["a"])
    assert len(sahte.yollar("/api/embed")) == 2                      # üçüncü deneme yok
    assert "yeniden deneme de başarısız" in caplog.text
    assert "Yerel yapay zekâ yanıt vermedi" not in caplog.text       # kesici henüz açılmadı: tek başarısız çağrı


def test_iki_zaman_asimi_sonrasi_bolucu_kuralli_yola_duser(monkeypatch):
    """document_splitter._embed_page_groups: istisna yakalanır, None döner (gömmesiz bölme)."""
    _kur(monkeypatch, embed_plani=["zaman_asimi", "zaman_asimi"])
    monkeypatch.setattr(oc, "is_available", lambda *a, **k: True)
    sayfa = ds._Page("Sayfa metni")
    assert ds._embed_page_groups([[sayfa]]) is None


def test_iki_zaman_asimi_sonrasi_eslestirici_kuralli_yola_duser(monkeypatch):
    _kur(monkeypatch, embed_plani=["zaman_asimi", "zaman_asimi"])
    monkeypatch.setattr(oc, "is_available", lambda *a, **k: True)

    class _Obj:
        title = "Ek"
        evidence_subject = "konu"

    class _Ek:
        obj = _Obj()

    class _Seg:
        title = "Belge"
        summary = "özet"

    class _Aday:
        seg = _Seg()
        text = "metin"

    assert matcher._embeddings([_Ek()], [_Aday()]) is None


# --------------------------------------------------------------------------- devre kesici


def test_devre_kesici_acilinca_http_istegi_atilmaz(monkeypatch, caplog):
    sahte = _kur(monkeypatch, embed_plani=["zaman_asimi"] * 4)
    with caplog.at_level("WARNING", logger="ekle.llm"):
        for _ in range(2):                                           # art arda 2 BAŞARISIZ ÇAĞRI (her biri 2 deneme)
            with pytest.raises(oc.OllamaTimeoutError):
                oc.embed(["a"])
    assert oc.embed_devre_kesici_acik()
    assert "Yerel yapay zekâ yanıt vermedi" in caplog.text
    onceki = len(sahte.cagrilar)
    with pytest.raises(oc.EmbedDevreKesiciAcikError):
        oc.embed(["b"])
    with pytest.raises(oc.OllamaUnavailableError):                   # çağıranların yakaladığı tür
        oc.embed(["c"])
    assert len(sahte.cagrilar) == onceki                             # 60 sn'lik bekleme tekrarlanmadı


def test_devre_kesici_bekleme_sonrasi_yeniden_dener(monkeypatch):
    sahte = _kur(monkeypatch, embed_plani=["zaman_asimi"] * 4)
    for _ in range(2):
        with pytest.raises(oc.OllamaTimeoutError):
            oc.embed(["a"])
    assert oc.embed_devre_kesici_acik()
    sahte.embed_plani = []                                            # sunucu düzeldi
    oc._embed_kesici["acilis"] -= oc.EMBED_KESICI_BEKLEME + 1         # bekleme süresi doldu
    assert not oc.embed_devre_kesici_acik()
    assert oc.embed(["a"]) == [[1.0, 0.0]]


def test_basarili_cagri_ardisik_sayaci_sifirlar(monkeypatch):
    sahte = _kur(monkeypatch, embed_plani=["zaman_asimi", "ok", "zaman_asimi", "ok"])
    oc.embed(["a"])
    oc.embed(["b"])
    assert not oc.embed_devre_kesici_acik()                          # tek tek zaman aşımları kesiciyi açmaz
    assert len(sahte.yollar("/api/embed")) == 4


def test_baglanti_hatasi_kesiciyi_acmaz_ve_yeniden_denenmez(monkeypatch):
    sayac = {"n": 0}

    def reddet(method, path, json_body=None, timeout=300.0, base_url=""):
        sayac["n"] += 1
        raise oc.OllamaUnavailableError("Ollama'ya bağlanılamadı: reddedildi")

    monkeypatch.setattr(oc, "_http", reddet)
    for _ in range(3):
        with pytest.raises(oc.OllamaUnavailableError):
            oc.embed(["a"])
    assert sayac["n"] == 6                                            # çağrı başına ps + embed; boşaltma/yeniden deneme yok
    assert not oc.embed_devre_kesici_acik()


# --------------------------------------------------------------------------- toplu istek (parça başına)


def test_toplu_istek_parcalara_bolunur_sira_korunur(monkeypatch):
    sahte = _kur(monkeypatch)
    metinler = [f"m{i}" for i in range(oc.EMBED_PARCA * 2 + 5)]

    def numarali(method, path, json_body=None, timeout=300.0, base_url=""):
        sahte.cagrilar.append((method, path, json_body, timeout))
        if path == "/api/ps":
            return {"models": [{"name": "bge-m3:latest"}]}
        return {"embeddings": [[float(m[1:]), 0.0] for m in json_body["input"]]}

    monkeypatch.setattr(oc, "_http", numarali)
    vec = oc.embed(metinler)
    assert [v[0] for v in vec] == [float(i) for i in range(len(metinler))]
    assert len(sahte.yollar("/api/embed")) == 3
    assert all(c[3] == oc.EMBED_TIMEOUT for c in sahte.yollar("/api/embed"))   # her parça kendi zaman aşımıyla


def test_toplu_istekte_ikinci_parca_zaman_asimi_yalniz_o_parca_yeniden_denenir(monkeypatch):
    sahte = _kur(monkeypatch, embed_plani=["ok", "zaman_asimi", "ok"])
    metinler = ["x"] * (oc.EMBED_PARCA + 3)
    vec = oc.embed(metinler)
    assert len(vec) == len(metinler)
    girdiler = [len(c[2]["input"]) for c in sahte.yollar("/api/embed")]
    assert girdiler == [oc.EMBED_PARCA, 3, 3]                         # 1. parça tekrarlanmadı
    assert sahte.bosaltilanlar() == ["qwen2.5:7b"]


def test_yanit_uzunlugu_yanlissa_hata(monkeypatch):
    monkeypatch.setattr(oc, "_http", lambda *a, **k: {"embeddings": [[1.0]]})
    with pytest.raises(oc.OllamaUnavailableError):
        oc.embed(["a", "b"])


# --------------------------------------------------------------------------- yükleme / yüklü zaman aşımı ayrımı (12.11 10:15)


def test_model_yuklu_degilken_uzun_yukluyken_30_sn_zaman_asimi(monkeypatch):
    sahte = _kur(monkeypatch, yuklu=("qwen2.5:7b",))                   # bge-m3 bellekte DEĞİL (7b -> bge-m3 geçişi)
    oc.embed(["a"])
    assert sahte.yollar("/api/embed")[0][3] == oc.EMBED_YUKLEME_ZAMAN_ASIMI == 120.0
    sahte2 = _kur(monkeypatch, yuklu=("qwen2.5:7b", "bge-m3:latest"))  # yüklü
    oc.embed(["a"])
    assert sahte2.yollar("/api/embed")[0][3] == oc.EMBED_TIMEOUT == 30.0


def test_ps_alinamazsa_yuklu_degil_sayilir_uzun_sure(monkeypatch):
    sahte = _kur(monkeypatch)
    asil = sahte.__call__

    def ps_patlar(method, path, json_body=None, timeout=300.0, base_url=""):
        if path == "/api/ps":
            raise oc.OllamaUnavailableError("ps yok")
        return asil(method, path, json_body, timeout, base_url)

    monkeypatch.setattr(oc, "_http", ps_patlar)
    oc.embed(["a"])
    assert sahte.yollar("/api/embed")[0][3] == oc.EMBED_YUKLEME_ZAMAN_ASIMI


def test_ilk_parca_basarisindan_sonra_sonraki_parcalar_yuklu_sayilir(monkeypatch):
    sahte = _kur(monkeypatch, yuklu=())                                # hiçbir şey yüklü değil
    oc.embed(["x"] * (oc.EMBED_PARCA + 2))
    sureler = [c[3] for c in sahte.yollar("/api/embed")]
    assert sureler == [oc.EMBED_YUKLEME_ZAMAN_ASIMI, oc.EMBED_TIMEOUT]  # 2. parça: model artık bellekte
    assert len(sahte.yollar("/api/ps")) == 1                           # ps yalnız ilk parçadan önce


def test_yukleme_zaman_asimi_sonrasi_yeniden_deneme_kisa_sureyle(monkeypatch):
    sahte = _kur(monkeypatch, yuklu=("qwen2.5:7b",), embed_plani=["zaman_asimi", "ok"])
    oc.embed(["a"])
    sureler = [c[3] for c in sahte.yollar("/api/embed")]
    assert sureler == [oc.EMBED_YUKLEME_ZAMAN_ASIMI, oc.EMBED_TIMEOUT]  # metin modeli boşaldı: kısa sınır yeter


def test_acik_zaman_asimi_ps_istemez(monkeypatch):
    sahte = _kur(monkeypatch, yuklu=())
    oc.embed(["a"], timeout=7.5)
    assert sahte.yollar("/api/ps") == [] and sahte.yollar("/api/embed")[0][3] == 7.5


# --------------------------------------------------------------------------- kesici: ÇAĞRI bazında


def test_tek_basarisiz_cagri_kesiciyi_acmaz_ikinci_acar(monkeypatch):
    sahte = _kur(monkeypatch, embed_plani=["zaman_asimi", "zaman_asimi"])
    with pytest.raises(oc.OllamaTimeoutError):
        oc.embed(["a"])                                                # ilk deneme + yeniden deneme = TEK çağrı
    assert not oc.embed_devre_kesici_acik()
    assert oc._embed_kesici["ardisik"] == 1
    sahte.embed_plani = ["zaman_asimi", "zaman_asimi"]
    with pytest.raises(oc.OllamaTimeoutError):
        oc.embed(["a"])                                                # art arda ikinci başarısız çağrı
    assert oc.embed_devre_kesici_acik()


def test_basarisiz_cagri_sonrasi_basari_sayaci_sifirlar(monkeypatch):
    sahte = _kur(monkeypatch, embed_plani=["zaman_asimi", "zaman_asimi"])
    with pytest.raises(oc.OllamaTimeoutError):
        oc.embed(["a"])
    oc.embed(["b"])                                                    # başarı
    sahte.embed_plani = ["zaman_asimi", "zaman_asimi"]
    with pytest.raises(oc.OllamaTimeoutError):
        oc.embed(["c"])
    assert not oc.embed_devre_kesici_acik()                            # art arda değiller
