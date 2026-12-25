"""Metin üretimi: ilk-parça zaman aşımı + öbür modelleri boşaltma + bir kez yeniden deneme + devre kesici (12.11).

4 GB ekran kartında gömme modeli (bge-m3) bellekteyken qwen2.5:7b /api/generate isteği süresiz asılıyordu.
Tümü sahte HTTP / sahte akış ile; gerçek Ollama gerekmez. Günlüğe istem/yanıt metni yazılmadığı da denetlenir.
"""

from __future__ import annotations

import json
import logging
import time as _gercek_zaman
from types import SimpleNamespace

import pytest
import requests
import urllib3

from src.ai_local import document_splitter as ds
from src.ai_local import ollama_client as oc

MODEL = "qwen2.5:7b"


# --------------------------------------------------------------------------- sahte katman 1: _http
class SahteOllama:
    """``oc._http`` yerine geçer. ``plan``: her ÜRETİM isteği için 'ilk_parca_yok' | 'toplam' | 'ok'
    (sırayla; bitince 'ok'). Boşaltma (prompt'suz /api/generate) ve /api/ps ayrıca kaydedilir."""

    def __init__(self, plan=(), yuklu=("bge-m3:latest",)):
        self.plan = list(plan)
        self.yuklu = list(yuklu)
        self.cagrilar: list[tuple[str, str, dict | None, float]] = []

    def __call__(self, method, path, json_body=None, timeout=300.0, base_url=""):
        self.cagrilar.append((method, path, json_body, timeout))
        if path == "/api/ps":
            return {"models": [{"name": a} for a in self.yuklu]}
        if path == "/api/generate" and "prompt" not in (json_body or {}):
            return {"response": "", "done": True}               # boşaltma isteği
        if path == "/api/generate":
            adim = self.plan.pop(0) if self.plan else "ok"
            if adim == "ilk_parca_yok":
                raise oc.OllamaIlkParcaZamanAsimiError("ilk parça yok (zaman aşımı)")
            if adim == "toplam":
                raise oc.OllamaTimeoutError("toplam süre aşıldı (zaman aşımı)")
            return {"response": '{"ok": true}', "done": True, "eval_count": 3, "eval_duration": 10**9}
        raise AssertionError(f"beklenmeyen istek: {method} {path}")

    def uretimler(self):
        return [c for c in self.cagrilar if c[1] == "/api/generate" and "prompt" in (c[2] or {})]

    def bosaltilanlar(self):
        return [c[2]["model"] for c in self.cagrilar
                if c[1] == "/api/generate" and "prompt" not in (c[2] or {}) and c[2].get("keep_alive") == 0]

    def ps_sayisi(self):
        return len([c for c in self.cagrilar if c[1] == "/api/ps"])


@pytest.fixture(autouse=True)
def _temiz(monkeypatch):
    oc.uretim_devre_kesici_sifirla()
    oc.baglanti_korumasi_sifirla()
    oc.embed_devre_kesici_sifirla()
    monkeypatch.setattr(oc, "resolve_model", lambda m: m)
    yield
    oc.baglanti_korumasi_sifirla()
    oc.uretim_devre_kesici_sifirla()
    oc.embed_devre_kesici_sifirla()


def _kur(monkeypatch, **kw) -> SahteOllama:
    sahte = SahteOllama(**kw)
    monkeypatch.setattr(oc, "_http", sahte)
    return sahte


# --------------------------------------------------------------------------- normal yol
def test_normal_yol_akis_icin_uretim_suresi_tasir(monkeypatch):
    sahte = _kur(monkeypatch)
    assert oc.generate("selam", model=MODEL) == '{"ok": true}'
    (cagri,) = sahte.uretimler()
    assert cagri[2]["stream"] is False                          # çağıran gövdesi eskisi gibi; akışa _http çevirir
    assert isinstance(cagri[3], oc.UretimSuresi)
    assert 290 < float(cagri[3]) <= 300.0                       # toplam süre = çağıranın timeout'u
    assert cagri[3].ilk_parca == oc._ilk_parca_siniri(MODEL, len("selam"), yuklu=False)   # varsayılan: model yüklü değil
    assert sahte.ps_sayisi() == 1 and sahte.bosaltilanlar() == []   # yalnız yüklü-mü denetimi; boşaltma yok


def test_model_yukluyse_ilk_parca_siniri_kisa_degilse_uzun(monkeypatch):
    sahte = _kur(monkeypatch, yuklu=(MODEL,))
    oc.generate("selam", model=MODEL)
    yuklu_sinir = sahte.uretimler()[0][3].ilk_parca
    assert yuklu_sinir == oc._ilk_parca_siniri(MODEL, 5, yuklu=True)
    sahte2 = _kur(monkeypatch, yuklu=("bge-m3:latest",))
    oc.generate("selam", model=MODEL)
    assert sahte2.uretimler()[0][3].ilk_parca > yuklu_sinir          # yüklü değil: yükleme payı dahil, daha uzun


def test_ps_alinamazsa_model_yuklu_degil_sayilir(monkeypatch):
    sahte = _kur(monkeypatch)
    asil = sahte.__call__

    def ps_patlar(method, path, json_body=None, timeout=300.0, base_url=""):
        if path == "/api/ps":
            raise oc.OllamaUnavailableError("ps yok")
        return asil(method, path, json_body, timeout, base_url)

    monkeypatch.setattr(oc, "_http", ps_patlar)
    oc.generate("selam", model=MODEL)
    assert sahte.uretimler()[0][3].ilk_parca == oc._ilk_parca_siniri(MODEL, 5, yuklu=False)


def test_ilk_parca_siniri_model_yuklu_olma_ve_istem_uzunluguna_gore():
    assert oc._ilk_parca_siniri("qwen2.5:7b", 0, True) == oc.URETIM_ILK_PARCA_ZAMAN_ASIMI == 60.0
    assert oc._ilk_parca_siniri("qwen2.5:14b", 0, True) == oc.URETIM_ILK_PARCA_BUYUK_MODEL == 90.0
    assert oc._ilk_parca_siniri("qwen2.5:7b", 0, False) == oc.URETIM_ILK_PARCA_YUKLEME == 120.0
    assert oc._ilk_parca_siniri("qwen2.5:14b", 0, False) == oc.URETIM_ILK_PARCA_YUKLEME_BUYUK == 240.0
    assert oc._ilk_parca_siniri("qwen2.5:7b", 4000, True) == pytest.approx(60.0 + 80.0)
    assert oc._ilk_parca_siniri("llama3.1:8b", 0, True) == 60.0
    assert oc._ilk_parca_siniri("qwen2.5:32b", 0, False) == 240.0


# --------------------------------------------------------------------------- ilk parça yok -> boşalt -> yeniden dene
def test_ilk_parca_gelmez_gomme_modeli_bosaltilir_yeniden_deneme_basarili(monkeypatch):
    sahte = _kur(monkeypatch, plan=["ilk_parca_yok", "ok"], yuklu=("bge-m3:latest", "qwen2.5:7b", "llama3.1:8b"))
    assert oc.generate_json("x", model=MODEL) == {"ok": True}
    assert len(sahte.uretimler()) == 2
    assert sorted(sahte.bosaltilanlar()) == ["bge-m3:latest", "llama3.1:8b"]    # gömme dahil; istenen model kalır
    assert MODEL not in sahte.bosaltilanlar()
    yollar = [c[1] for c in sahte.cagrilar]
    assert yollar[:3] == ["/api/ps", "/api/generate", "/api/ps"]            # yüklü-mü, deneme, ps, boşalt..., yeniden deneme
    assert yollar[-1] == "/api/generate" and "prompt" in sahte.cagrilar[-1][2]
    assert not oc.uretim_devre_kesici_acik(MODEL)                          # başarı sayacı sıfırlar


def test_bosaltma_ayni_model_adini_latest_ile_de_taniyor(monkeypatch):
    sahte = _kur(monkeypatch, plan=["ilk_parca_yok", "ok"], yuklu=("qwen2.5:7b", "bge-m3"))
    oc.generate("x", model="qwen2.5:7b")
    assert sahte.bosaltilanlar() == ["bge-m3"]


def test_iki_deneme_de_ilk_parcasiz_OllamaTimeoutError(monkeypatch):
    sahte = _kur(monkeypatch, plan=["ilk_parca_yok", "ilk_parca_yok"])
    with pytest.raises(oc.OllamaTimeoutError):
        oc.generate("x", model=MODEL)
    assert len(sahte.uretimler()) == 2 and sahte.ps_sayisi() == 2          # yüklü-mü denetimi + tam bir boşaltma turu
    assert issubclass(oc.OllamaTimeoutError, oc.OllamaUnavailableError)    # çağıranların except'i yakalar
    ilk, ikinci = (u[3] for u in sahte.uretimler())
    assert ilk.ilk_parca <= float(ilk) / 2 + 1e-6                          # ilk deneme toplamın en çok yarısı
    assert float(ikinci) < float(ilk) + 1e-6                               # yeniden deneme toplam süreden kalanla


def test_toplam_zaman_asimi_yeniden_denenmez_kesiciye_yazilmaz(monkeypatch):
    sahte = _kur(monkeypatch, plan=["toplam"])
    with pytest.raises(oc.OllamaTimeoutError) as e:
        oc.generate("x", model=MODEL)
    assert not isinstance(e.value, oc.OllamaIlkParcaZamanAsimiError)
    assert len(sahte.uretimler()) == 1 and sahte.ps_sayisi() == 1 and sahte.bosaltilanlar() == []
    assert not oc.uretim_devre_kesici_acik(MODEL)


def test_yeniden_deneme_icin_sure_kalmadiysa_denenmez(monkeypatch):
    sahte = _kur(monkeypatch, plan=["ilk_parca_yok", "ok"])
    monkeypatch.setattr(oc, "URETIM_YENIDEN_DENEME_MIN_KALAN", 10_000.0)
    with pytest.raises(oc.OllamaTimeoutError):
        oc.generate("x", model=MODEL)
    assert len(sahte.uretimler()) == 1                                      # boşaltıldı ama ikinci istek atılmadı


# --------------------------------------------------------------------------- kısa süreli çağıranlar etkilenmez
def test_kisa_timeout_eski_yol_akissiz_tek_deneme(monkeypatch):
    sahte = _kur(monkeypatch)
    oc.generate("x", model=MODEL, timeout=5.0)
    (cagri,) = sahte.uretimler()
    assert type(cagri[3]) is float and cagri[3] == 5.0                      # alt belge adı (5/20 sn) aynen
    assert sahte.ps_sayisi() == 0


def test_kisa_timeout_zaman_asimi_boşaltma_ve_kesici_yok(monkeypatch):
    sahte = _kur(monkeypatch, plan=["toplam", "toplam", "toplam"])
    for _ in range(3):
        with pytest.raises(oc.OllamaTimeoutError):
            oc.generate("x", model=MODEL, timeout=20.0)
    assert sahte.ps_sayisi() == 0 and not oc.uretim_devre_kesici_acik(MODEL)


# --------------------------------------------------------------------------- devre kesici
def test_tek_basarisiz_cagri_kesiciyi_acmaz_ikinci_acar(monkeypatch):
    sahte = _kur(monkeypatch, plan=["ilk_parca_yok"] * 2)
    with pytest.raises(oc.OllamaTimeoutError):
        oc.generate("x", model=MODEL)                                       # ilk deneme + yeniden deneme = TEK çağrı
    assert not oc.uretim_devre_kesici_acik(MODEL)
    assert oc.generate("x", model=MODEL) == '{"ok": true}'                  # istek hâlâ atılıyor; başarı sayacı sıfırlar
    sahte.plan = ["ilk_parca_yok"] * 4
    for _ in range(2):                                                      # art arda 2 BAŞARISIZ ÇAĞRI
        with pytest.raises(oc.OllamaTimeoutError):
            oc.generate("x", model=MODEL)
    assert oc.uretim_devre_kesici_acik(MODEL)


def test_kesici_acilir_istek_atilmaz_baska_model_etkilenmez_sifirlanir(monkeypatch):
    sahte = _kur(monkeypatch, plan=["ilk_parca_yok"] * 4)
    for _ in range(2):
        with pytest.raises(oc.OllamaTimeoutError):
            oc.generate("x", model=MODEL)
    assert oc.uretim_devre_kesici_acik(MODEL)
    n = len(sahte.cagrilar)
    with pytest.raises(oc.UretimDevreKesiciAcikError) as e:
        oc.generate("x", model=MODEL)
    assert len(sahte.cagrilar) == n                                         # hiç HTTP isteği atılmadı
    assert isinstance(e.value, oc.OllamaTimeoutError) and "zaman aşımı" in str(e.value)
    assert oc.generate("x", model="qwen2.5:14b") == '{"ok": true}'          # başka model denenir
    oc.uretim_devre_kesici_sifirla()
    assert oc.generate("x", model=MODEL) == '{"ok": true}'


def test_kesici_bekleme_dolunca_tek_deneme_hakki(monkeypatch):
    _kur(monkeypatch, plan=["ilk_parca_yok"] * 4)
    for _ in range(2):
        with pytest.raises(oc.OllamaTimeoutError):
            oc.generate("x", model=MODEL)
    assert oc.uretim_devre_kesici_acik(MODEL)
    monkeypatch.setattr(oc, "URETIM_KESICI_BEKLEME", 0.0)
    assert not oc.uretim_devre_kesici_acik(MODEL)
    assert oc.generate("x", model=MODEL) == '{"ok": true}'


def test_gomme_ve_uretim_kesicileri_ayri(monkeypatch):
    _kur(monkeypatch, plan=["ilk_parca_yok"] * 4)
    for _ in range(2):
        with pytest.raises(oc.OllamaTimeoutError):
            oc.generate("x", model=MODEL)
    assert oc.uretim_devre_kesici_acik(MODEL) and not oc.embed_devre_kesici_acik()
    oc.uretim_devre_kesici_sifirla()
    assert not oc.uretim_devre_kesici_acik(MODEL)


def test_gomme_yolu_ayni_yardimciyi_kullanir_davranis_ayni(monkeypatch):
    sahte = _kur(monkeypatch, yuklu=("qwen2.5:7b", "bge-m3:latest"))
    assert oc._metin_modellerini_bosalt("bge-m3") == ["qwen2.5:7b"]
    assert oc._digerlerini_bosalt("qwen2.5:7b") == ["bge-m3:latest"]
    assert sahte.bosaltilanlar() == ["qwen2.5:7b", "bge-m3:latest"]


# --------------------------------------------------------------------------- çağıranlar yedek yola düşer
def test_cagiran_yedek_yola_duser_ve_donmaz(monkeypatch):
    monkeypatch.setattr(oc, "active_verify_model", lambda: "qwen2.5:14b")
    sahte = _kur(monkeypatch, plan=["ilk_parca_yok"] * 4)
    sayfa = SimpleNamespace(text="metin")
    t0 = _gercek_zaman.perf_counter()
    assert ds._llm_decide(sayfa, sayfa) is None                             # kural tabanlı yola düşer (None)
    assert ds._llm_decide(sayfa, sayfa) is None                             # ikinci başarısız çağrı: kesici açılır
    assert _gercek_zaman.perf_counter() - t0 < 5.0
    assert len(sahte.uretimler()) == 4
    assert ds._llm_decide(sayfa, sayfa) is None                             # kesici açık: hiç istek atılmaz
    assert len(sahte.uretimler()) == 4


# --------------------------------------------------------------------------- sahte katman 2: gerçek _http + akış
class SahteYanit:
    """requests.Response benzeri. ``olaylar``: dict -> satır; ('bekle', sn) -> sahte saati ilerlet;
    ('okuma_zaman_asimi',) -> urllib3 ReadTimeoutError'u sarılı ConnectionError."""

    def __init__(self, olaylar, status=200, saat=None, okuma_sinir=None):
        self.olaylar = list(olaylar)
        self.status_code = status
        self.text = "model bulunamadı" if status >= 400 else ""
        self.kapandi = False
        self.saat = saat
        self.okuma_sinir = okuma_sinir      # soket okuma zaman aşımı (sn); bekle > sınır -> okuma zaman aşımı

    def iter_lines(self, chunk_size=None, **kw):
        for o in self.olaylar:
            if isinstance(o, dict):
                yield json.dumps(o).encode("utf-8")
            elif o[0] == "bekle":
                if self.okuma_sinir is not None and o[1] > self.okuma_sinir:
                    raise requests.ConnectionError(urllib3.exceptions.ReadTimeoutError(None, None, "Read timed out."))
                if self.saat is not None:
                    self.saat.t += o[1]
            elif o[0] == "okuma_zaman_asimi":
                raise requests.ConnectionError(urllib3.exceptions.ReadTimeoutError(None, None, "Read timed out."))

    def close(self):
        self.kapandi = True


class SahteSaat:
    """``oc.time`` yerine: monotonic sahte, perf_counter gerçek."""

    def __init__(self):
        self.t = 1000.0

    def monotonic(self):
        return self.t

    def perf_counter(self):
        return _gercek_zaman.perf_counter()


class _PsYaniti:
    status_code = 200

    def json(self):
        return {"models": []}


def _istek_kur(monkeypatch, yanit=None, hata=None):
    gorulen = {}

    def request(method, url, **kw):
        if url.endswith("/api/ps"):
            return _PsYaniti()
        gorulen.update(method=method, url=url, **kw)
        if hata is not None:
            raise hata
        yanit.okuma_sinir = yanit.okuma_sinir if yanit.okuma_sinir is not None else kw["timeout"][1]
        return yanit

    monkeypatch.setattr(oc._session, "request", request)
    return gorulen


def _parcalar(*metinler, **son):
    p = [{"model": MODEL, "response": m, "done": False} for m in metinler]
    p.append({"model": MODEL, "response": "", "done": True, "done_reason": "stop", "eval_count": 7,
              "eval_duration": 2 * 10**9, "prompt_eval_count": 11, "prompt_eval_duration": 10**8,
              "load_duration": 3 * 10**9, **son})
    return p


def test_akis_birlestirme_json_logprobs_seed_alanlari(monkeypatch):
    lp1 = [{"token": "{", "logprob": -0.1, "top_logprobs": [{"token": "{", "logprob": -0.1}]}]
    lp2 = [{"token": '"a"', "logprob": -0.2, "top_logprobs": []}, {"token": "}", "logprob": -0.3, "top_logprobs": []}]
    olaylar = [
        {"model": MODEL, "response": "{", "done": False, "logprobs": lp1},
        {"model": MODEL, "response": '"a"', "done": False, "logprobs": lp2[:1]},
        {"model": MODEL, "response": "}", "done": False, "logprobs": lp2[1:]},
        *_parcalar()[-1:],
    ]
    yanit = SahteYanit(olaylar)
    gorulen = _istek_kur(monkeypatch, yanit)
    ayr: dict = {}
    sema = {"type": "object"}
    out = oc.generate("kira sözleşmesi", model=MODEL, system="sys", seed=5, num_predict=77, json_schema=sema,
                      logprobs=True, ayrinti=ayr)
    assert out == '{"a"}'
    assert gorulen["json"]["stream"] is True                                # ağa akışlı gider
    assert gorulen["json"]["options"] == {"temperature": 0.0, "seed": 5, "num_predict": 77}
    assert gorulen["json"]["format"] == sema and gorulen["json"]["system"] == "sys"
    assert gorulen["json"]["logprobs"] is True and gorulen["json"]["top_logprobs"] == 5
    assert gorulen["json"]["keep_alive"] == oc.KEEP_ALIVE
    assert gorulen["stream"] is True
    connect, okuma = gorulen["timeout"]
    assert connect <= 10.0 and okuma == oc._ilk_parca_siniri(MODEL, len("kira sözleşmesi"), yuklu=False)
    assert ayr["logprobs"] == lp1 + lp2                                     # sıra korunarak birleşti
    assert ayr["eval_count"] == 7 and ayr["eval_duration"] == 2 * 10**9
    assert ayr["prompt_eval_count"] == 11 and ayr["load_duration"] == 3 * 10**9
    assert yanit.kapandi


def test_akis_json_ayrilir_ve_done_reason_korunur(monkeypatch):
    yanit = SahteYanit(_parcalar('{"ok"', ": true}", done_reason="length"))
    _istek_kur(monkeypatch, yanit)
    veri = oc._http("POST", "/api/generate", {"model": MODEL, "prompt": "p", "stream": False},
                    timeout=oc.UretimSuresi(300.0, 90.0))
    assert veri["response"] == '{"ok": true}' and veri["done_reason"] == "length" and veri["done"] is True
    assert "logprobs" not in veri                                           # istenmediyse alan yok (akışsızla aynı)
    _istek_kur(monkeypatch, SahteYanit(_parcalar('{"ok"', ": true}")))
    assert oc.generate_json("p", model=MODEL) == {"ok": True}


def test_akan_uzun_uretim_ilk_parca_siniriyla_kesilmez(monkeypatch):
    """Toplam 500 sn'lik akış (her parça arası 5 sn < 90 sn ilk-parça sınırı) zaman aşımına düşmez."""
    saat = SahteSaat()
    monkeypatch.setattr(oc, "time", saat)
    olaylar = []
    for _ in range(100):
        olaylar += [("bekle", 5.0), {"model": MODEL, "response": "a", "done": False}]
    olaylar.append(_parcalar()[-1])
    _istek_kur(monkeypatch, SahteYanit(olaylar, saat=saat))
    veri = oc._http("POST", "/api/generate", {"model": MODEL, "prompt": "p"}, timeout=oc.UretimSuresi(900.0, 90.0))
    assert veri["response"] == "a" * 100


def test_toplam_sure_asilirsa_duz_zaman_asimi(monkeypatch):
    saat = SahteSaat()
    monkeypatch.setattr(oc, "time", saat)
    olaylar = []
    for _ in range(100):
        olaylar += [("bekle", 5.0), {"model": MODEL, "response": "a", "done": False}]
    yanit = SahteYanit(olaylar, saat=saat)
    _istek_kur(monkeypatch, yanit)
    with pytest.raises(oc.OllamaTimeoutError) as e:
        oc._http("POST", "/api/generate", {"model": MODEL, "prompt": "p"}, timeout=oc.UretimSuresi(100.0, 90.0))
    assert not isinstance(e.value, oc.OllamaIlkParcaZamanAsimiError) and "zaman aşımı" in str(e.value)
    assert yanit.kapandi


def test_ilk_parca_okuma_zaman_asimi_uc_yolu(monkeypatch):
    govde = {"model": MODEL, "prompt": "p"}
    s = oc.UretimSuresi(300.0, 90.0)
    # 1) başlıklar bile gelmedi
    _istek_kur(monkeypatch, hata=requests.ReadTimeout("Read timed out"))
    with pytest.raises(oc.OllamaIlkParcaZamanAsimiError):
        oc._http("POST", "/api/generate", govde, timeout=s)
    # 2) başlıklar geldi, ilk satır gelmeden okuma zaman aşımı (ConnectionError içine sarılı)
    yanit = SahteYanit([("okuma_zaman_asimi",)])
    _istek_kur(monkeypatch, yanit)
    with pytest.raises(oc.OllamaIlkParcaZamanAsimiError):
        oc._http("POST", "/api/generate", govde, timeout=s)
    assert yanit.kapandi
    # 3) akış başladıktan sonra duraksama: düz zaman aşımı (yeniden denenmez)
    yanit = SahteYanit([{"model": MODEL, "response": "a", "done": False}, ("okuma_zaman_asimi",)])
    _istek_kur(monkeypatch, yanit)
    with pytest.raises(oc.OllamaTimeoutError) as e:
        oc._http("POST", "/api/generate", govde, timeout=s)
    assert not isinstance(e.value, oc.OllamaIlkParcaZamanAsimiError)
    # 4) bağlanma zaman aşımı: düz zaman aşımı
    _istek_kur(monkeypatch, hata=requests.ConnectTimeout("connect"))
    with pytest.raises(oc.OllamaTimeoutError) as e:
        oc._http("POST", "/api/generate", govde, timeout=s)
    assert not isinstance(e.value, oc.OllamaIlkParcaZamanAsimiError)


def test_akis_hata_yollari(monkeypatch):
    govde = {"model": MODEL, "prompt": "p"}
    s = oc.UretimSuresi(300.0, 90.0)
    _istek_kur(monkeypatch, SahteYanit([], status=404))
    with pytest.raises(oc.OllamaUnavailableError, match="404"):
        oc._http("POST", "/api/generate", govde, timeout=s)
    _istek_kur(monkeypatch, SahteYanit([{"error": "model 'x' not found"}]))
    with pytest.raises(oc.OllamaUnavailableError, match="Ollama hatası"):
        oc._http("POST", "/api/generate", govde, timeout=s)
    _istek_kur(monkeypatch, SahteYanit([{"response": "a", "done": False}]))      # done gelmeden bitti
    with pytest.raises(oc.OllamaUnavailableError, match="tamamlanmadan"):
        oc._http("POST", "/api/generate", govde, timeout=s)
    _istek_kur(monkeypatch, hata=requests.ConnectionError("refused"))
    with pytest.raises(oc.OllamaUnavailableError) as e:
        oc._http("POST", "/api/generate", govde, timeout=s)
    assert not isinstance(e.value, oc.OllamaTimeoutError)


def test_bosaltma_istegi_akisli_olmaz(monkeypatch):
    """prompt'suz /api/generate (model boşaltma) UretimSuresi taşısa bile eski, akışsız yoldan gider."""
    class Yanit:
        status_code = 200

        def json(self):
            return {"done": True}

    gorulen = {}

    def request(method, url, **kw):
        gorulen.update(kw)
        return Yanit()

    monkeypatch.setattr(oc._session, "request", request)
    oc._http("POST", "/api/generate", {"model": MODEL, "keep_alive": 0}, timeout=oc.UretimSuresi(20.0, 10.0))
    assert "stream" not in gorulen and gorulen["json"] == {"model": MODEL, "keep_alive": 0}


def test_uctan_uca_ilk_parca_yok_sonra_basari(monkeypatch):
    """Gerçek _http + sahte akış: ilk istek ilk parçasız, boşaltma sonrası yeniden deneme akar ve birleşir."""
    istekler: list[dict] = []
    yanitlar = [SahteYanit([("okuma_zaman_asimi",)]), SahteYanit(_parcalar('{"ok":', " true}"))]

    class PsYanit:
        status_code = 200

        def json(self):
            return {"models": [{"name": "bge-m3:latest"}, {"name": MODEL}]}

    class DuzYanit:
        status_code = 200

        def json(self):
            return {"done": True}

    def request(method, url, **kw):
        istekler.append({"method": method, "url": url, **kw})
        if url.endswith("/api/ps"):
            return PsYanit()
        if kw.get("json", {}).get("keep_alive") == 0 and "prompt" not in kw["json"]:
            return DuzYanit()
        y = yanitlar.pop(0)
        y.okuma_sinir = kw["timeout"][1]
        return y

    monkeypatch.setattr(oc._session, "request", request)
    assert oc.generate_json("x", model=MODEL) == {"ok": True}
    bosaltmalar = [i["json"]["model"] for i in istekler if i["json"] and i["json"].get("keep_alive") == 0
                   and "prompt" not in i["json"]]
    assert bosaltmalar == ["bge-m3:latest"]
    assert all(i["url"].startswith("http://127.0.0.1:11434") for i in istekler)


# --------------------------------------------------------------------------- gizlilik
def test_gunluge_istem_veya_yanit_metni_yazilmaz(monkeypatch, caplog):
    gizli = "MUVEKKIL-GIZLI-METIN-12345"
    _kur(monkeypatch, plan=["ilk_parca_yok"] * 4)
    with caplog.at_level(logging.DEBUG, logger="ekle.llm"):
        for _ in range(2):
            with pytest.raises(oc.OllamaTimeoutError):
                oc.generate(gizli, model=MODEL, system=gizli)
        with pytest.raises(oc.UretimDevreKesiciAcikError):
            oc.generate(gizli, model=MODEL)
    assert gizli not in caplog.text
    assert MODEL in caplog.text                                             # model adı / süre günlükte olabilir
