"""Dilekçe ek-atfı tespiti Y1-Y4/Y6: yerel yapay zekâ sınıflayıcı.

Ollama MOCK'lanır (sahte istemci); gerçek model gerekmez. Dayanak şartı, hata yolları (A), A/B/C modları, pencere
ön-işaretleri, MCP alanları, günlükte yalnız sayı, Y4 model yedeği ve Y6 (önerilen ek) arka ucu sınanır.
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from scripts.sentetik import dilekce as dk
from src import ayarlar
from src.ai_local import atif_siniflayici as S
from src.ai_local import ollama_client
from src.models.schemas import CaseSessionState, FileType, ReferenceVerdict
from src.parsers import petition_analyzer as pa
from tests._session_yardim import klasor_yaz

# Kural yolunun şüpheli (foreign) ve aday (candidate) olarak sorduğu iki cümle
SUPHELI = "Sözleşmenin Ek-2'si uyarınca kira bedeli artırılmıştır."          # foreign, anahtar (i, 0)
ADAY = "Fatura EK_1 ile sabittir."                                            # candidate, anahtar (i, -1)


@pytest.fixture(autouse=True)
def _ayar_izole(tmp_path, monkeypatch):
    """Ayar dosyası kullanıcı profiline değil geçici klasöre bakar (varsayılanlar test edilebilsin)."""
    monkeypatch.setenv(ayarlar.AYAR_KLASORU_DEGISKENI, str(tmp_path / "ayar"))


@pytest.fixture(autouse=True)
def _ollama_yok(monkeypatch, request):
    """Bu dosyadaki (canlı işaretsiz) testler gerçek Ollama'ya GİTMEZ: use_llm=True denetleyici/oturum yolları analizde
    ``ollama_client.is_available()`` yoklaması yapıp canlı model çağırıyordu (kuyruğu kilitleyebilir). Sınıflayıcı
    testleri kendi sahte istemcisini (``Sahte``) enjekte eder; canlı olan tek test ``@pytest.mark.ollama`` işaretlidir."""
    if "ollama" in request.keywords:                       # canlı test gerçek yoklamayı kullanır
        return
    monkeypatch.setattr(ollama_client, "is_available", lambda *a, **k: False)


def _an(paras, **kw):
    return pa.analyze_paragraphs(list(paras), Path("x.docx"), FileType.DOCX, use_llm=False, **kw)


def _nums(a):
    return sorted(x.annex_number for x in a.annexes)


# --------------------------------------------------------------------------- sahte istemci
class Sahte:
    """``generate_json`` çağrılarını kaydeder. ``karar``: {öğe_no: kayıt sözlüğü | None} ya da ``fn(no, cumle,
    numaralar) -> kayıt``; verilmezse her öğeye ``bu_dilekce`` / %95 döner. Y1b: model ``alinti``/``ek_no`` VERMEZ
    (kod atfın kendi aralığından / numarasından türetir); yalnız testin açıkça verdiği alan kullanılır."""

    def __init__(self, karar=None, hata=None, mevcut=True, model_var=True, ham=None):
        self.karar, self.hata, self.mevcut, self.model_var, self.ham = karar, hata, mevcut, model_var, ham
        self.cagrilar: list[tuple[str, dict]] = []

    def is_available(self):
        return self.mevcut

    def model_available(self, _model):
        return self.model_var

    @staticmethod
    def bloklar(prompt: str):
        out = []
        for m in re.finditer(r"^(\d+)\) Önceki cümle: (.*)\n   Cümle: (.*)$", prompt, re.M):
            no, onceki, cumle = int(m.group(1)), m.group(2), m.group(3)
            isaretli = re.search(r"\[\[(.*?)\]\]", cumle)
            nums = [int(x) for x in re.findall(r"\d+", isaretli.group(1))] if isaretli else []
            out.append((no, onceki, cumle.replace("[[", "").replace("]]", ""), nums))
        return out

    def generate_json(self, prompt, **kw):
        self.cagrilar.append((prompt, kw))
        if self.hata is not None:
            raise self.hata
        if self.ham is not None:
            return self.ham
        if "türünü belirle" in prompt:
            return {"tur": "bilinmiyor", "gerekce": "", "guven": 10}
        sonuc = []
        for no, _onceki, cumle, nums in self.bloklar(prompt):
            if callable(self.karar):
                k = self.karar(no, cumle, nums)
            elif isinstance(self.karar, dict) and no in self.karar:
                k = self.karar[no]
            else:
                k = {"karar": "bu_dilekce", "guven": 95}
            if k is None:
                continue
            k = dict(k)
            k.setdefault("no", no)
            k.setdefault("gerekce", "sahte gerekçe")
            sonuc.append(k)
        return {"sonuclar": sonuc}


def _cik(sonuc):
    return {(v.kaynak, tuple(v.anahtar)): v for v in sonuc.verdicts}


def _analiz():
    return _an(["Giriş paragrafı.", SUPHELI, ADAY])


# --------------------------------------------------------------------------- Y1: temel davranış
def test_oge_yoksa_model_cagrilmaz():
    a = _an(["Taraflar sözleşme imzalamıştır (EK-1).", "Fatura (EK-2) ile sabittir."])
    assert not a.foreign_references and not a.candidate_references
    c = Sahte()
    r = S.classify_references_ex(a, client=c)
    assert r.verdicts == [] and c.cagrilar == [] and r.durum == "oge_yok" and r.mesaj == ""
    assert S.classify_references(a, client=c) == [] and c.cagrilar == []


def test_dilekce_basina_tek_cagri_temperature_sifir_sabit_tohum():
    c = Sahte()
    r = S.classify_references_ex(_analiz(), client=c, model="qwen2.5:7b")
    assert len(c.cagrilar) == 1 and r.durum == "ok" and r.oge_sayisi == 2
    _istem, kw = c.cagrilar[0]
    assert kw["temperature"] == 0.0 and kw["seed"] == S.SEED and kw["model"] == "qwen2.5:7b"
    assert kw["timeout"] <= S.TOPLAM_SURE_SN
    cik = _cik(r)
    assert set(cik) == {("supheli", (1, 0)), ("aday", (2, -1))}
    v = cik[("supheli", (1, 0))]
    assert v.karar == "bu_dilekce" and v.ek_no == 2 and v.guven == 95.0 and v.model == "qwen2.5:7b"


def test_modele_yalniz_atif_cumlesi_ve_onceki_cumle_gider():
    uzak = "UZAKPARAGRAFSOZCUGU dilekçenin başka bir yerindeki alakasız metin."
    sonraki = "SONRAKIPARAGRAFSOZCUGU sonuç bölümü."
    a = _an([uzak, "Önceki cümle burada geçer. " + SUPHELI, ADAY, sonraki])
    c = Sahte()
    S.classify_references_ex(a, client=c)
    prompt = c.cagrilar[0][0]
    assert "UZAKPARAGRAFSOZCUGU" not in prompt and "SONRAKIPARAGRAFSOZCUGU" not in prompt   # dilekçenin tamamı gitmez
    assert "Önceki cümle burada geçer." in prompt                                         # bir önceki cümle
    assert "[[Ek-2]]" in prompt and "[[EK_1]]" in prompt                                  # atıf işaretli


def test_dayanak_uydurma_alinti_atilir():
    c = Sahte(karar=lambda no, cumle, nums: {"karar": "bu_dilekce", "guven": 99,
                                             "alinti": "Bu cümle dilekçede hiç geçmiyor EK_1"})
    r = S.classify_references_ex(_analiz(), client=c)
    assert r.verdicts == [] and r.atilma_nedenleri == {"alinti_bulunamadi": 2} and r.durum == "ok"
    assert S.classify_references(_analiz(), client=c) == []


def test_dayanak_uydurma_ek_numarasi_atilir():
    # atıf Ek-2; model ek_no=9 uyduruyor (atfın numarasıyla çelişir) -> atılır; doğru numara kalır
    c = Sahte(karar={1: {"karar": "bu_dilekce", "guven": 90, "ek_no": 9}, 2: {"karar": "bu_dilekce", "guven": 90}})
    r = S.classify_references_ex(_analiz(), client=c)
    assert set(_cik(r)) == {("aday", (2, -1))} and r.atilma_nedenleri == {"ek_no_celisiyor": 1}


def test_bu_dilekce_icin_ek_no_alintida_gecmeli_ve_bos_olamaz():
    # model KENDİ alıntısını verirse eski sıkı yol: alıntı paragrafta var ama numarayı içermiyor → atılır
    c = Sahte(karar={1: {"karar": "bu_dilekce", "guven": 90, "alinti": "uyarınca kira bedeli"},
                     2: {"karar": "bu_dilekce", "guven": 90, "ek_no": None}})
    r = S.classify_references_ex(_analiz(), client=c)
    assert r.atilma_nedenleri == {"ek_no_alintida_yok": 1}
    # Y1b: model ek_no vermezse (null) kod atfın kendi tek numarasını yazar → karar kabul edilir
    assert set(_cik(r)) == {("aday", (2, -1))} and _cik(r)[("aday", (2, -1))].ek_no == 1
    # başka_belge kararı numarayı alıntıda taşımak zorunda DEĞİL (yalnız bu_dilekce şartı)
    c2 = Sahte(karar={1: {"karar": "baska_belge", "guven": 80, "alinti": "uyarınca kira bedeli", "ek_no": None}})
    assert ("supheli", (1, 0)) in _cik(S.classify_references_ex(_analiz(), client=c2))


def test_bu_dilekce_alinti_atfin_karakter_araligina_degmeli():
    uzun = "Davalıya ihtarname çekilmiştir. " + SUPHELI
    a = _an([uzun])
    # alıntı paragrafta var, ek_no'yu (2) yanlış yerden içeriyor değil: atıf bölgesine değmeyen parça
    c = Sahte(karar={1: {"karar": "bu_dilekce", "guven": 90, "alinti": "Davalıya ihtarname çekilmiştir"}})
    r = S.classify_references_ex(a, client=c)
    assert r.verdicts == [] and r.atilma_nedenleri == {"ek_no_alintida_yok": 1}
    # ek no alıntıda geçsin ama atıfla bağı olmayan bir "2" ("2 ihtarname"): aralığa değmediği için atılır
    a2 = _an(["2 ihtarname çekilmiştir. " + SUPHELI])
    c2 = Sahte(karar={1: {"karar": "bu_dilekce", "guven": 90, "alinti": "2 ihtarname çekilmiştir"}})
    r2 = S.classify_references_ex(a2, client=c2)
    assert r2.verdicts == [] and r2.atilma_nedenleri == {"alinti_atfa_degmiyor": 1}


def test_nbsp_buyuk_kucuk_harf_ve_tirnak_normalizasyonu():
    a = _an(["Fatura\u00a0EK_1 ile sabittir."])
    assert a.candidate_references
    c = Sahte(karar={1: {"karar": "bu_dilekce", "guven": 90, "alinti": "FATURA EK_1 ile\nsabittir."}})
    r = S.classify_references_ex(a, client=c)
    assert len(r.verdicts) == 1 and r.verdicts[0].ek_no == 1


def test_karar_ve_guven_gecersizse_atilir():
    c = Sahte(karar={1: {"karar": "belki", "guven": 90}, 2: {"karar": "bu_dilekce", "guven": "çok"}})
    r = S.classify_references_ex(_analiz(), client=c)
    assert r.verdicts == [] and r.atilma_nedenleri == {"karar_gecersiz": 1, "guven_gecersiz": 1}
    # guven metin olarak sayı ise ("85") kabul; 0-100 dışı atılır
    c2 = Sahte(karar={1: {"karar": "baska_belge", "guven": "85"}, 2: {"karar": "bu_dilekce", "guven": 140}})
    cik = _cik(S.classify_references_ex(_analiz(), client=c2))
    assert set(cik) == {("supheli", (1, 0))} and cik[("supheli", (1, 0))].guven == 85.0


def test_eksik_kayit_atilir_ve_tek_ogede_no_sasirmasi_toleransli():
    c = Sahte(karar={1: None})   # 1. öğe için kayıt yok
    r = S.classify_references_ex(_analiz(), client=c)
    assert set(_cik(r)) == {("aday", (2, -1))} and r.atilma_nedenleri == {"yanit_yok": 1}
    a = _an([ADAY])
    c2 = Sahte(ham={"sonuclar": [{"no": 2, "karar": "bu_dilekce", "ek_no": 1, "alinti": ADAY, "gerekce": "g", "guven": 80}]})
    assert len(S.classify_references_ex(a, client=c2).verdicts) == 1


def test_en_cok_oge_sinirinin_otesi_siniflanmaz():
    paras = [f"Fatura EK_{i} ile sabittir." for i in range(1, S.EN_COK_OGE + 4)]
    r = S.classify_references_ex(_an(paras), client=Sahte())
    assert r.oge_sayisi == S.EN_COK_OGE + 3 and len(r.verdicts) == S.EN_COK_OGE
    assert r.atilma_nedenleri == {"en_cok_oge_asildi": 3}


# --------------------------------------------------------------------------- Y1b: istem, şema, türetilmiş dayanak, güven
def _oge(**kw):
    d = dict(no=1, kaynak="aday", anahtar=(0, -1), paragraf=0, numaralar=[1, 2, 3], ifadeler=["Ekler 1-3"], bas=0, bit=9,
             ifade_metni="Ekler 1-3")
    d.update(kw)
    return S._Oge(**d)


def test_y1b_cagri_sema_logprobs_ve_token_sinirini_kullanir():
    c = Sahte()
    S.classify_references_ex(_analiz(), client=c)
    kw = c.cagrilar[0][1]
    assert kw["json_schema"] == S._sema(2) and kw["logprobs"] is True and isinstance(kw["ayrinti"], dict)
    assert kw["num_predict"] <= 1200 and kw["temperature"] == 0.0
    sema = kw["json_schema"]["properties"]["sonuclar"]
    assert sema["minItems"] == sema["maxItems"] == 2                   # tam n kayıt zorlanır
    alanlar = sema["items"]["properties"]
    assert list(alanlar) == ["no", "karar", "gerekce", "guven"]       # karar gerekçeden önce üretilir (güven ilk belirteçten)
    assert set(alanlar["karar"]["enum"]) == set(S.KARARLAR)


def test_y1b_dayanak_kod_tarafinda_atfin_kendi_araligindan_turetilir():
    cik = _cik(S.classify_references_ex(_analiz(), client=Sahte()))
    v, w = cik[("supheli", (1, 0))], cik[("aday", (2, -1))]
    assert v.alinti == "Ek-2" and v.ek_no == 2 and v.alinti in SUPHELI           # model alıntı/numara vermedi
    assert w.alinti == "EK_1" and w.ek_no == 1 and w.alinti in ADAY


def test_y1b_model_var_olmayan_oge_numarasi_uyduramaz():
    c = Sahte(ham={"sonuclar": [{"no": 7, "karar": "bu_dilekce", "guven": 99, "gerekce": "x"}]})
    r = S.classify_references_ex(_analiz(), client=c)
    assert r.verdicts == [] and r.atilma_nedenleri == {"yanit_yok": 2}


def test_y1b_dogrula_dogrudan_numara_ve_dayanak_kurallari():
    o = _oge()
    v, n = S._dogrula(o, {"karar": "bu_dilekce", "guven": 80, "gerekce": "g"}, "m")
    assert v is not None and v.ek_no is None and v.alinti == "Ekler 1-3"          # çok numaralı grup: ek_no boş kalır
    assert S._dogrula(o, {"karar": "bu_dilekce", "guven": 80, "ek_no": 2}, "m")[0].ek_no == 2
    assert S._dogrula(o, {"karar": "bu_dilekce", "guven": 80, "ek_no": 9}, "m") == (None, "ek_no_celisiyor")
    assert S._dogrula(o, {"karar": "bu_dilekce", "guven": 80, "ek_no": "x"}, "m") == (None, "ek_no_gecersiz")
    o2 = _oge(numaralar=[])
    assert S._dogrula(o2, {"karar": "bu_dilekce", "guven": 80}, "m") == (None, "ek_no_yok")     # numarasız ifade ek sayılmaz
    assert S._dogrula(o2, {"karar": "baska_belge", "guven": 80}, "m")[0] is not None
    assert S._dogrula(_oge(ifade_metni=""), {"karar": "baska_belge", "guven": 80}, "m")[1] == "alinti_yok"   # dayanak yok
    assert S._dogrula(o, {"karar": "bu_dilekce", "guven": 80, "alinti": 5}, "m") == (None, "alinti_yok")


def _tok(t, alts=()):
    import math

    lp = next((math.log(p) for a, p in alts if a == t), -0.01)          # seçilen belirteç alternatif listesindeki olasılığı taşır
    return {"token": t, "bytes": list(t.encode("utf-8")), "logprob": lp,
            "top_logprobs": [{"token": a, "bytes": list(a.encode("utf-8")), "logprob": math.log(p)} for a, p in alts]}


def _lp_kayitlari(olasiliklar, birlesik=False):
    """Her kayıt için ``{"no":i,"gerekce":"g","karar":"..","guven":90}`` üreten belirteç listesi (karar belirteci alternatifli)."""
    ilk = {"bu_dilekce": "bu", "baska_belge": "ba", "atif_degil": "at"}
    out = [_tok('{"sonuclar":[')]
    for i, ol in enumerate(olasiliklar, 1):
        onek = '":"' if birlesik else None
        alts = [((onek or "") + ilk[k], p) for k, p in ol.items()]
        out.append(_tok(f'{{"no":{i},"gerekce":"g","karar'))
        if birlesik:
            out.append(_tok(onek + "bu", alts))      # tırnak ve değer başı tek belirteçte
            out.append(_tok('_dilekce","guven":90},'))
        else:
            out.append(_tok('":"'))
            out.append(_tok("bu", alts))
            out.append(_tok('_dilekce","guven":90},'))
    out.append(_tok("]}"))
    return out


def test_y1b_karar_olasiliklari_ayri_ve_birlesik_belirtec():
    ol = {"bu_dilekce": 0.6, "baska_belge": 0.3, "atif_degil": 0.1}
    for birlesik in (False, True):
        s = S._karar_olasiliklari(_lp_kayitlari([ol, {"bu_dilekce": 0.2, "baska_belge": 0.7, "atif_degil": 0.1}], birlesik))
        assert len(s) == 2
        assert s[0]["bu_dilekce"] == pytest.approx(0.6) and s[1]["baska_belge"] == pytest.approx(0.7)
        assert sum(s[0].values()) == pytest.approx(1.0)
    # gerçek durum: etiketler ortak "b" önekini paylaşır; karar ikinci belirteçte ("aska" / "u") ayrışır
    ortak = [_tok('{"sonuclar":[{"no":1,"karar'), _tok('":"'), _tok("b", [("b", 0.999), ("at", 0.001)]),
             _tok("aska", [("aska", 0.7), ("u", 0.3)]), _tok('_belge","guven":90}]}')]
    o = S._karar_olasiliklari(ortak)[0]
    assert o["baska_belge"] == pytest.approx(0.7, abs=0.01) and o["bu_dilekce"] == pytest.approx(0.3, abs=0.01)
    assert o["atif_degil"] < 0.01
    assert S._karar_olasiliklari(None) == [] and S._karar_olasiliklari([{"token": "x"}]) == []
    assert S._karar_olasiliklari("bozuk") == []


def test_y1b_nihai_guven_kipleri():
    assert S._nihai_guven(95, 55.0, "model") == 95.0
    assert S._nihai_guven(95, 55.0, "lp") == 55.0
    assert S._nihai_guven(95, 55.0, "min") == 55.0 and S._nihai_guven(40, 55.0, "min") == 40.0
    assert S._nihai_guven(90, None, "lp") == 90.0                      # logprob yoksa model sayısı


class LpSahte(Sahte):
    def __init__(self, olasiliklar, **kw):
        super().__init__(**kw)
        self.olasiliklar = olasiliklar

    def generate_json(self, prompt, **kw):
        out = super().generate_json(prompt, **kw)
        ayr = kw.get("ayrinti")
        if ayr is not None and isinstance(out, dict) and "sonuclar" in out:
            ayr["logprobs"] = _lp_kayitlari(self.olasiliklar[:len(out["sonuclar"])])
            ayr["prompt_eval_count"], ayr["eval_count"] = 321, 45
        return out


def test_y1b_guven_log_olasiliktan_gelir_model_sayisi_ham_kayitta_kalir(monkeypatch):
    ol = {"bu_dilekce": 0.55, "baska_belge": 0.40, "atif_degil": 0.05}
    c = LpSahte([ol, ol], karar={1: {"karar": "bu_dilekce", "guven": 95}, 2: {"karar": "bu_dilekce", "guven": 95}})
    r = S.classify_references_ex(_analiz(), client=c)
    assert r.prompt_token == 321 and r.uretilen_token == 45
    cik = _cik(r)
    assert cik[("supheli", (1, 0))].guven == pytest.approx(55.0, abs=0.1)         # modelin "95"i değil, olasılık
    hg = r.ham_guven[("supheli", (1, 0))]
    assert hg["model"] == 95.0 and hg["lp"] == pytest.approx(55.0) and hg["olas"]["baska_belge"] == pytest.approx(0.40)
    monkeypatch.setattr(S, "GUVEN_KIPI", "model")
    assert _cik(S.classify_references_ex(_analiz(), client=c))[("supheli", (1, 0))].guven == 95.0
    # logprob yoksa (eski sunucu) model sayısı kullanılır
    assert _cik(S.classify_references_ex(_analiz(), client=Sahte()))[("supheli", (1, 0))].guven == 95.0


# --------------------------------------------------------------------------- Y1: hata yolları (A yolu, çökme yok)
def test_bozuk_json_bos_liste_ve_kisa_bilgi():
    r = S.classify_references_ex(_analiz(), client=Sahte(hata=ValueError("Yanıtta JSON nesnesi bulunamadı")))
    assert r.verdicts == [] and r.durum == "bozuk_yanit" and "okunamadı" in r.mesaj
    r2 = S.classify_references_ex(_analiz(), client=Sahte(ham={"baska": 1}))
    assert r2.verdicts == [] and r2.durum == "bozuk_yanit"


def test_zaman_asimi_bos_liste_ve_kisa_bilgi():
    hata = ollama_client.OllamaUnavailableError("Ollama'ya bağlanılamadı: Read timed out. (read timeout=60)")
    r = S.classify_references_ex(_analiz(), client=Sahte(hata=hata))
    assert r.verdicts == [] and r.durum == "zaman_asimi" and "bitmedi" in r.mesaj


def test_toplam_sure_asilirsa_cagri_yapilmaz_ve_asildiysa_sonuc_atilir(monkeypatch):
    c = Sahte()
    r = S.classify_references_ex(_analiz(), client=c, timeout_s=0.5)
    assert r.durum == "zaman_asimi" and c.cagrilar == []
    # çağrı süre bütçesini aşarsa dönen sonuç kullanılmaz
    t = iter([0.0, 0.0, 0.0, 61.0, 61.0, 61.0, 61.0])
    monkeypatch.setattr(S.time, "monotonic", lambda: next(t, 61.0))
    r2 = S.classify_references_ex(_analiz(), client=Sahte(), timeout_s=60)
    assert r2.verdicts == [] and r2.durum == "zaman_asimi"


def test_ollama_yok_ve_model_yok_bos_liste_cagri_yok():
    c = Sahte(mevcut=False)
    r = S.classify_references_ex(_analiz(), client=c)
    assert r.verdicts == [] and r.durum == "ollama_yok" and c.cagrilar == [] and "Ollama" in r.mesaj
    c2 = Sahte(model_var=False)
    r2 = S.classify_references_ex(_analiz(), client=c2, model="qwen2.5:14b")
    assert r2.durum == "model_yok" and c2.cagrilar == [] and "qwen2.5:14b" in r2.mesaj
    c3 = Sahte(hata=ollama_client.OllamaUnavailableError("Ollama'ya bağlanılamadı: Connection refused"))
    assert S.classify_references_ex(_analiz(), client=c3).durum == "ollama_yok"


def test_beklenmedik_hata_analizi_dusurmez():
    r = S.classify_references_ex(_analiz(), client=Sahte(hata=RuntimeError("beklenmedik")))
    assert r.verdicts == [] and r.durum == "hata"


# --------------------------------------------------------------------------- şema + oturum kalıcılığı
def test_reference_verdict_semasi_ve_karar_dogrulamasi():
    v = ReferenceVerdict(anahtar=(1, 0), karar="baska_belge", guven=80)
    assert v.kaynak == "supheli" and v.ek_no is None and v.alinti == "" and v.model == ""
    with pytest.raises(ValueError):
        ReferenceVerdict(anahtar=(1, 0), karar="belki")
    with pytest.raises(ValueError):
        ReferenceVerdict(anahtar=(1, 0), karar="bu_dilekce", guven=101)
    assert _an([ADAY]).reference_verdicts == []   # varsayılan boş: eski kayıtlarla uyumlu


def test_kararlar_oturum_kaydindan_geri_gelir(tmp_path):
    from src.session import CaseSession

    pet = dk.write_docx(["Giriş.", SUPHELI, ADAY], tmp_path / "d.docx")
    s = CaseSession(use_llm=True, ocr=False)
    s.engine.yz_istemci, s.engine.yz_modu = Sahte(), "B"
    s.open_case(pet, klasor_yaz(tmp_path), tmp_path / "cikti")
    s.analyze()
    kararlar = s.engine.original_analysis.reference_verdicts
    assert len(kararlar) == 2
    durum = s.to_state()
    geri = CaseSessionState.model_validate_json(durum.model_dump_json())   # JSON gidiş-dönüş
    s2 = CaseSession(use_llm=False, ocr=False)
    s2.restore_state(geri)
    assert [(v.kaynak, tuple(v.anahtar), v.karar) for v in s2.engine.original_analysis.reference_verdicts] == \
           [(v.kaynak, tuple(v.anahtar), v.karar) for v in kararlar]
    # eski kayıt (alan yok) hâlâ yüklenir
    eski = json.loads(durum.model_dump_json())
    eski["original_analysis"].pop("reference_verdicts")
    assert CaseSessionState.model_validate(eski).original_analysis.reference_verdicts == []


# --------------------------------------------------------------------------- A / B / C modları (saf fonksiyonlar)
def _v(kaynak, anahtar, karar, guven):
    return ReferenceVerdict(anahtar=anahtar, kaynak=kaynak, karar=karar, ek_no=1, alinti="x", guven=guven)


def test_plan_mode_a_b_c_esik_davranisi():
    kararlar = [_v("aday", (2, -1), "bu_dilekce", 95), _v("aday", (3, -1), "bu_dilekce", 60),
                _v("supheli", (1, 0), "baska_belge", 92), _v("supheli", (4, 0), "atif_degil", 50),
                _v("oneri", (5, 7), "bu_dilekce", 99)]
    a = S.plan_mode(kararlar, "A", 90)
    assert not a.onayla and not a.cozulen and not a.onceden_isaretli
    b = S.plan_mode(kararlar, "B", 90)
    assert not b.onayla and not b.cozulen and b.onceden_isaretli == {(2, -1), (3, -1)}   # öneri mod kümelerine girmez
    c = S.plan_mode(kararlar, "C", 90)
    assert c.onayla == {(2, -1)} and c.cozulen == {(1, 0)} and c.onceden_isaretli == {(3, -1)}
    c2 = S.plan_mode(kararlar, "C", 50)   # eşik düşünce eşik altı kalmaz
    assert c2.onayla == {(2, -1), (3, -1)} and c2.cozulen == {(1, 0), (4, 0)} and not c2.onceden_isaretli
    assert S.plan_mode(kararlar, "x", 90).mod == "B"   # geçersiz mod B


def test_apply_mode_c_otomatik_kabul_ve_soru_listesi_suzme():
    a = _an([SUPHELI, ADAY, "Dekont EK_3 ile sabittir."])
    kararlar = [_v("aday", (1, -1), "bu_dilekce", 97), _v("aday", (2, -1), "bu_dilekce", 70),
                _v("supheli", (0, 0), "baska_belge", 95)]
    kararlar[0] = kararlar[0].model_copy(update={"ek_no": 1})
    kararlar[1] = kararlar[1].model_copy(update={"ek_no": 3})
    assert _nums(a) == []
    # A: aynen
    assert S.apply_mode(a, kararlar, "A") is a
    # B: ek eklenmez, kararlar eklenir; avukat öneriyi kabul ederse ikisi de eklenir
    b = S.apply_mode(a, kararlar, "B")
    assert _nums(b) == [] and len(b.reference_verdicts) == 3 and len(b.candidate_references) == 2
    b2 = S.apply_mode(a, kararlar, "B", avukat_onerileri_kabul=True)
    assert _nums(b2) == [1, 3]
    # C: yalnız eşik üstü otomatik; baska_belge eşik üstü soru listesinden çıkar; eşik altı (3) sorulur
    c = S.apply_mode(a, kararlar, "C", 90)
    assert _nums(c) == [1] and not c.foreign_references
    assert sorted(r.annex_number for r in c.candidate_references) == [3]
    c2 = S.apply_mode(a, kararlar, "C", 90, avukat_onerileri_kabul=True)
    assert _nums(c2) == [1, 3]
    # imza (Y5 için): apply_mode(analysis, verdicts, mode, esik, *, reanalyze=None, numbered_only=True, ...)
    cagri = []
    S.apply_mode(a, kararlar, "C", 90, reanalyze=lambda keys: cagri.append(set(keys)) or a)
    assert cagri == [{(1, -1)}]


def test_hicbir_mod_numara_duzeltmesini_uygulamaz():
    # C: Ek-1 ve Ek-3 otomatik kabul → Ek-2 atlandı; öneri hesaplanır ama uygulanmaz (yalnız proposed_fix)
    a = _an(["Fatura EK_1 ile sabittir.", "Dekont EK_3 ile sabittir."])
    kararlar = [_v("aday", (0, -1), "bu_dilekce", 99).model_copy(update={"ek_no": 1}),
                _v("aday", (1, -1), "bu_dilekce", 99).model_copy(update={"ek_no": 3})]
    c = S.apply_mode(a, kararlar, "C", 90)
    assert _nums(c) == [1, 3] and c.needs_numbering_confirmation and c.proposed_fix is not None
    assert c.paragraphs == a.paragraphs   # metin değişmedi


# --------------------------------------------------------------------------- denetleyici: A/B/C akışı
def _ctl(tmp_path, paras, mod, istemci, esik=90.0, use_llm=True):
    from src.ui.controller import EkleController

    pet = dk.write_docx(paras, tmp_path / "dilekce.docx")
    klasor = tmp_path / "gelen"
    klasor.mkdir(exist_ok=True)
    ctl = EkleController(use_llm=use_llm)
    ctl.petition, ctl.client_folder, ctl.output_dir = pet, klasor, tmp_path / "cikti"
    ctl.yz_modu, ctl.yz_esik, ctl.yz_istemci = mod, esik, istemci
    return ctl


def _ctl_analiz(ctl):
    ctl.analyze_petition()
    return ctl


PARAS = ["Giriş paragrafı.", SUPHELI, ADAY]


def test_mod_a_siniflayici_cagrilmaz(tmp_path):
    c = Sahte()
    ctl = _ctl_analiz(_ctl(tmp_path, PARAS, "A", c))
    assert c.cagrilar == [] and ctl.original_analysis.reference_verdicts == []
    q = ctl.candidate_question()
    assert q["items"][0]["oneri"] is None and q["items"][0]["yz_karar"] == ""
    assert ctl.foreign_question()["items"][0]["oneri"] is None


def test_yapay_zeka_kapaliysa_siniflayici_cagrilmaz(tmp_path):
    c = Sahte()
    ctl = _ctl_analiz(_ctl(tmp_path, PARAS, "B", c, use_llm=False))
    assert c.cagrilar == [] and ctl.original_analysis.reference_verdicts == []


def test_sorulacak_oge_yoksa_denetleyici_model_cagirmaz(tmp_path):
    c = Sahte()
    _ctl_analiz(_ctl(tmp_path, ["Sözleşme (EK-1) ile sabittir.", "Fatura (EK-2) ile sabittir."], "B", c))
    assert c.cagrilar == []


def test_mod_b_onisaret_gerekce_guven_pencere_baglami(tmp_path):
    c = Sahte(karar={1: {"karar": "baska_belge", "guven": 88, "gerekce": "sözleşme eki"},
                     2: {"karar": "bu_dilekce", "guven": 77, "gerekce": "fatura bu dilekçeye ait"}})
    ctl = _ctl_analiz(_ctl(tmp_path, PARAS, "B", c))
    assert len(c.cagrilar) == 1
    fq, cq = ctl.foreign_question(), ctl.candidate_question()
    fi, ci = fq["items"][0], cq["items"][0]
    assert fi["oneri"] is False and fi["yz_karar"] == "baska_belge" and fi["guven"] == 88.0 and fi["gerekce"] == "sözleşme eki"
    assert ci["oneri"] is True and ci["yz_karar"] == "bu_dilekce" and ci["guven"] == 77.0
    assert fq["yz_bilgi"] == "" and cq["yz_bilgi"] == ""
    assert ctl.original_analysis.annexes == []   # B: avukat onaylamadan hiçbir şey eklenmez


def test_mod_b_kararlar_yeniden_analizden_sonra_da_kalir(tmp_path):
    c = Sahte()
    ctl = _ctl_analiz(_ctl(tmp_path, PARAS, "B", c))
    key = tuple(ctl.candidate_question()["items"][0]["key"])
    ctl.apply_candidate_answer({key})
    assert _nums(ctl.original_analysis) == [1]
    assert len(ctl.original_analysis.reference_verdicts) == 2           # taşındı
    assert ctl.foreign_question()["items"][0]["yz_karar"] == "bu_dilekce"   # şüpheli öğe hâlâ öneri taşıyor


def test_mod_c_esik_ustu_otomatik_kabul_esik_alti_sorulur(tmp_path):
    c = Sahte(karar={1: {"karar": "bu_dilekce", "guven": 60, "gerekce": "emin değilim"},
                     2: {"karar": "bu_dilekce", "guven": 96}})
    ctl = _ctl_analiz(_ctl(tmp_path, PARAS, "C", c, esik=90))
    assert _nums(ctl.original_analysis) == [1]                        # aday (güven 96) onaysız eklendi
    assert ctl.candidate_question() is None                           # eklendi: bir daha sorulmaz
    fq = ctl.foreign_question()                                       # 60 < 90: B gibi sorulur, ön-işaretli
    assert fq is not None and fq["items"][0]["oneri"] is True
    assert len(ctl.include_foreign) == 1


def test_mod_c_esik_ustu_baska_belge_sorulmaz(tmp_path):
    c = Sahte(karar={1: {"karar": "baska_belge", "guven": 95}, 2: {"karar": "atif_degil", "guven": 92}})
    ctl = _ctl_analiz(_ctl(tmp_path, PARAS, "C", c, esik=90))
    assert ctl.foreign_question() is None and ctl.candidate_question() is None
    assert ctl.original_analysis.annexes == [] and len(ctl.original_analysis.reference_verdicts) == 2
    # eşik altı: sorulur
    ctl2 = _ctl_analiz(_ctl(tmp_path / "b", PARAS, "C", Sahte(karar={1: {"karar": "baska_belge", "guven": 70}}),
                            esik=90))
    assert ctl2.foreign_question() is not None


def test_mod_c_numara_sorusu_her_zaman_sorulur_ve_onaysiz_uygulanmaz(tmp_path):
    from src.ui.controller import Q_NUMBERING

    paras = ["Fatura EK_1 ile sabittir.", "Dekont EK_3 ile sabittir."]
    ctl = _ctl(tmp_path, paras, "C", Sahte(), esik=90)
    sorular: list[str] = []
    ctl.index_and_match = lambda *a, **k: None   # yalnız soru akışı sınanıyor

    def cevap(kind, ctx):
        sorular.append(kind)
        return False   # numara düzeltmesi: Hayır

    ctl.run_analysis(cevap)
    assert _nums(ctl.original_analysis) == [1, 3]       # C iki adayı da otomatik ekledi
    assert Q_NUMBERING in sorular                        # numara sorusu YİNE sorulur
    assert ctl.apply_fix is False                        # cevap Hayır: metin değişmedi
    assert dk and "EK_3" in "\n".join(ctl.original_analysis.paragraphs)


def test_siniflayici_basarisizsa_a_yolu_kisa_bilgi_sorular_isaretsiz(tmp_path):
    ctl = _ctl(tmp_path, PARAS, "B", Sahte(mevcut=False))
    notlar: list[str] = []
    ctl.analyze_petition(progress=lambda step, msg: notlar.append(msg))
    assert ctl.original_analysis.reference_verdicts == []
    assert "Ollama" in ctl.yz_bilgisi and ctl.yz_bilgisi in ctl.warnings and ctl.yz_bilgisi in notlar
    q = ctl.candidate_question()
    assert q["items"][0]["oneri"] is None and q["yz_bilgi"] == ctl.yz_bilgisi
    assert ctl.foreign_question()["items"][0]["oneri"] is None


# --------------------------------------------------------------------------- Y3: pencereler
@pytest.fixture(scope="module")
def qapp():
    pytest.importorskip("PyQt6")
    from PyQt6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_yabanci_dialog_isaret_anlami_ters_ve_gerekce_gorunur(qapp):
    from PyQt6.QtWidgets import QLabel

    from src.ui.dialogs import dialogs as dg

    ctx = {"question": "q", "yz_bilgi": "", "items": [
        {"key": (1, 0), "label": "Ek-2", "context": "Sözleşmenin Ek-2'si", "oneri": False, "yz_karar": "baska_belge",
         "gerekce": "sözleşme eki", "guven": 88.0},
        {"key": (2, 0), "label": "Ek-5", "context": "Fatura Ek-5", "oneri": True, "yz_karar": "bu_dilekce",
         "gerekce": "bu dilekçeye ait", "guven": 91.0},
        {"key": (3, 0), "label": "Ek-7", "context": "x"},   # karar yok -> varsayılan işaretli (başka belge)
    ]}
    dlg = dg.ForeignRefsDialog(ctx)
    # işaretli = başka belge: baska_belge/atif_degil -> işaretli, bu_dilekce -> işaretsiz, karar yok -> işaretli
    assert [cb.isChecked() for cb, _k in dlg.boxes] == [True, False, True]
    assert dlg.included() == {(2, 0)}      # yalnız işareti kalkan = bu dilekçenin eki
    metin = " ".join(l.text() for l in dlg.findChildren(QLabel))
    assert "başka belgenin eki" in metin and "güven %88" in metin and "sözleşme eki" in metin
    assert "bu dilekçenin eki" in metin and "güven %91" in metin
    assert "önerisine göre işaretlendi" in metin
    dlg.boxes[0][0].setChecked(False)       # avukat öneriyi değiştirebilir
    assert dlg.included() == {(1, 0), (2, 0)}


def test_aday_dialog_onisaret_gerekce_ve_yz_bilgi(qapp):
    from PyQt6.QtWidgets import QLabel

    from src.ui.dialogs import dialogs as dg

    ctx = {"question": "q", "yz_bilgi": "Yapay zekâ yanıt vermedi; atıflar işaretsiz sorulacak.", "items": [
        {"key": (3, -1), "label": "Ek-1", "context": "Fatura EK_1", "ifade": "EK_1", "oneri": True,
         "yz_karar": "bu_dilekce", "gerekce": "fatura ekte", "guven": 80.0},
        {"key": (4, -1), "label": "Ek-9", "context": "x", "ifade": "", "oneri": False, "yz_karar": "atif_degil",
         "gerekce": "süre ifadesi", "guven": 90.0},
        {"key": (5, -1), "label": "Ek-3", "context": "y", "ifade": "", "oneri": None, "yz_karar": ""},
    ]}
    dlg = dg.CandidateRefsDialog(ctx)
    assert [cb.isChecked() for cb, _k in dlg.boxes] == [True, False, False]
    assert dlg.included() == {(3, -1)}
    metin = " ".join(l.text() for l in dlg.findChildren(QLabel))
    assert "fatura ekte" in metin and "güven %80" in metin and "ek atfı değil" in metin and "süre ifadesi" in metin
    assert "yanıt vermedi" in metin
    assert dg.yz_satiri({"key": (0, 0), "label": "x", "context": "", "oneri": None}) == ""


def test_dialog_ayni_ctx_denetleyiciden_gelince_calisir(tmp_path, qapp):
    from src.ui.dialogs import dialogs as dg

    ctl = _ctl_analiz(_ctl(tmp_path, PARAS, "B", Sahte(karar={2: {"karar": "bu_dilekce", "guven": 85}})))
    d = dg.CandidateRefsDialog(ctl.candidate_question())
    assert d.included() == {tuple(ctl.candidate_question()["items"][0]["key"])}


# --------------------------------------------------------------------------- Y3: günlük (yalnız sayı)
def test_gunluk_yalniz_sayi_yazar_metin_ve_numara_yazmaz(tmp_path, caplog):
    gizli = "GIZLIKELIMEXYZ"
    paras = ["Giriş.", f"Sözleşmenin Ek-2'si {gizli} uyarınca kira bedeli artırılmıştır.", f"Fatura EK_1 {gizli} ile sabittir."]
    c = Sahte(karar={1: {"karar": "baska_belge", "guven": 80, "gerekce": f"{gizli} gerekçe"},
                     2: {"karar": "bu_dilekce", "guven": 80, "gerekce": f"{gizli} gerekçe"}})
    ctl = _ctl_analiz(_ctl(tmp_path, paras, "B", c))
    assert gizli in ctl.candidate_question()["items"][0]["context"]
    with caplog.at_level(logging.INFO, logger="ekle.yz"):
        ctl.apply_foreign_answer({tuple(ctl.foreign_question()["items"][0]["key"])})   # öneriyi DEĞİŞTİRİR (başka belge → bu dilekçe)
        ctl.apply_candidate_answer(set())                                                # öneriyi değiştirir (bu dilekçe → değil)
    satirlar = [r.getMessage() for r in caplog.records if r.name == "ekle.yz"]
    sayilar = [m for m in satirlar if "yalnız sayı" in m]
    assert len(sayilar) == 2
    assert "kaynak=supheli öneri=1 kabul=0 değiştirilen=1" in sayilar[0]
    assert "kaynak=aday öneri=1 kabul=0 değiştirilen=1" in sayilar[1]
    tum = " ".join(r.getMessage() for r in caplog.records)
    for yasak in (gizli, "kira bedeli", "Sözleşmenin", "Ek-2", "EK_1", "Fatura"):
        assert yasak not in tum


def test_gunluk_sayilari_kabul_ve_degisen():
    kararlar = [_v("aday", (1, -1), "bu_dilekce", 90), _v("aday", (2, -1), "atif_degil", 90),
                _v("aday", (3, -1), "bu_dilekce", 90)]
    assert S.sayilari_gunlukle("aday", [((1, -1), True), ((2, -1), True), ((3, -1), False), ((9, -1), True)],
                               kararlar) == (3, 1, 2)   # (9,-1)'in kararı yok: sayılmaz


# --------------------------------------------------------------------------- MCP özeti
def test_mcp_ozeti_yz_alanlari_ve_onaysizda_gerekce_yok(tmp_path):
    from src.mcp_server.araclar import _analiz_ozeti
    from src.session import CaseSession

    pet = dk.write_docx(PARAS, tmp_path / "d.docx")
    s = CaseSession(use_llm=True, ocr=False)
    s.engine.yz_modu, s.engine.yz_istemci = "B", Sahte(karar={1: {"karar": "baska_belge", "guven": 88, "gerekce": "g1"},
                                                              2: {"karar": "bu_dilekce", "guven": 77, "gerekce": "g2"}})
    s.open_case(pet, klasor_yaz(tmp_path), tmp_path / "cikti")
    analiz = s.analyze()
    ozet = _analiz_ozeti(s, analiz, onayli=True)
    assert ozet["yabanci_atiflar"][0]["yz_karar"] == "baska_belge" and ozet["yabanci_atiflar"][0]["yz_guven"] == 88.0
    assert ozet["yabanci_atiflar"][0]["yz_gerekce"] == "g1"
    assert ozet["aday_atiflar"][0]["yz_karar"] == "bu_dilekce" and ozet["aday_atiflar"][0]["yz_gerekce"] == "g2"
    json.dumps(ozet, ensure_ascii=False)
    kapali = _analiz_ozeti(s, analiz, onayli=False)
    assert kapali["yabanci_atiflar"] == [] and kapali["aday_atiflar"] == []


def test_mcp_ozeti_karar_yoksa_bos_alanlar(tmp_path):
    from src.mcp_server.araclar import _analiz_ozeti
    from src.session import CaseSession

    pet = dk.write_docx(PARAS, tmp_path / "d.docx")
    s = CaseSession(use_llm=False, ocr=False)
    s.open_case(pet, klasor_yaz(tmp_path), tmp_path / "cikti")
    ozet = _analiz_ozeti(s, s.analyze(), onayli=True)
    for x in ozet["yabanci_atiflar"] + ozet["aday_atiflar"]:
        assert x["yz_karar"] == "" and x["yz_gerekce"] == "" and x["yz_guven"] is None


# --------------------------------------------------------------------------- Y4: dilekçe türü model yedeği
TUR_PARAS = ["Mahkemenize sunulan hususlar şunlardır.", "Dava dilekçemize Ek-3 olarak sunulan belge geçerlidir.",
             "Sözleşme EK_1 ile sabittir."]


def test_petition_type_matters_yalniz_tur_bagimli_atifta_dogru():
    assert pa.petition_type_matters(TUR_PARAS) is True
    assert pa.petition_type_matters(["Sözleşme (EK-1) ile sabittir."]) is False
    assert pa.petition_type_matters(["Sözleşmenin Ek-2'si uyarınca artış yapılmıştır."]) is False   # türden bağımsız


def test_petition_type_hint_kural_yoksa_kullanilir_kural_varsa_kural_kazanir():
    a0 = _an(TUR_PARAS)
    assert a0.petition_type is None and len(a0.foreign_references) == 1
    a1 = _an(TUR_PARAS, petition_type_hint="dava")
    assert a1.petition_type == "dava" and not a1.foreign_references and 3 in _nums(a1)
    a2 = _an(TUR_PARAS, petition_type_hint="cevap")   # tür dava dilekçesini göstermiyor -> hâlâ şüpheli
    assert a2.petition_type == "cevap" and len(a2.foreign_references) == 1
    assert _an(TUR_PARAS, petition_type_hint="uydurma").petition_type is None   # izinli küme dışı yok sayılır
    assert _an(["CEVAP DİLEKÇESİ"] + TUR_PARAS, petition_type_hint="dava").petition_type == "cevap"   # kural kazanır


def test_dilekce_turu_yz_izinli_kume_guven_ve_hatalar():
    p = ["DAVACI : X", "Konu : Beyanlar"]
    assert S.dilekce_turu_yz(p, client=Sahte(ham={"tur": "dava", "guven": 85})) == "dava"
    assert S.dilekce_turu_yz(p, client=Sahte(ham={"tur": "Cevaba_Cevap", "guven": "90"})) == "cevaba_cevap"
    assert S.dilekce_turu_yz(p, client=Sahte(ham={"tur": "bilinmiyor", "guven": 99})) is None
    assert S.dilekce_turu_yz(p, client=Sahte(ham={"tur": "icra_takibi", "guven": 99})) is None   # izinli küme dışı atılır
    assert S.dilekce_turu_yz(p, client=Sahte(ham={"tur": "dava", "guven": 40})) is None          # düşük güven
    assert S.dilekce_turu_yz(p, client=Sahte(ham={"tur": "dava"})) is None                        # güven yok
    assert S.dilekce_turu_yz(p, client=Sahte(mevcut=False)) is None
    assert S.dilekce_turu_yz(p, client=Sahte(hata=ValueError("bozuk"))) is None
    assert S.dilekce_turu_yz(p, client=Sahte(hata=ollama_client.OllamaUnavailableError("timed out"))) is None
    assert S.dilekce_turu_yz([], client=Sahte(ham={"tur": "dava", "guven": 99})) is None
    # yalnız başlık satırları (ilk ~15 dolu paragraf) gider, 200 karakterle kısaltılır
    c = Sahte(ham={"tur": "dava", "guven": 85})
    S.dilekce_turu_yz([f"Satır {i} " + "x" * 300 for i in range(40)], client=c)
    prompt = c.cagrilar[0][0]
    assert "Satır 14 " in prompt and "Satır 15 " not in prompt and "x" * 201 not in prompt


class TurSahte(Sahte):
    def __init__(self, tur_yaniti, **kw):
        super().__init__(**kw)
        self.tur_yaniti = tur_yaniti

    def generate_json(self, prompt, **kw):
        if "türünü belirle" in prompt:
            self.cagrilar.append((prompt, kw))
            return self.tur_yaniti
        return super().generate_json(prompt, **kw)


def test_denetleyici_tur_yedegi_atifi_bu_dilekcenin_eki_yapar(tmp_path):
    c = TurSahte({"tur": "dava", "guven": 90})
    ctl = _ctl_analiz(_ctl(tmp_path, TUR_PARAS, "B", c))
    assert ctl.original_analysis.petition_type == "dava"
    assert ctl.foreign_question() is None and 3 in _nums(ctl.original_analysis)
    assert sum("türünü belirle" in p for p, _ in c.cagrilar) == 1
    # yeniden analizde (başka bir kullanıcı cevabı) tür kaybolmaz → atıf yine kendi eki
    key = tuple(ctl.candidate_question()["items"][0]["key"])
    ctl.apply_candidate_answer({key})
    assert ctl.original_analysis.petition_type == "dava" and 3 in _nums(ctl.original_analysis)
    assert sum("türünü belirle" in p for p, _ in c.cagrilar) == 1   # model yeniden sorulmadı


def test_denetleyici_tur_bilinmiyorsa_sorulmaya_devam_eder_ve_mod_a_model_cagirmaz(tmp_path):
    ctl = _ctl_analiz(_ctl(tmp_path, TUR_PARAS, "B", TurSahte({"tur": "bilinmiyor", "guven": 99})))
    assert ctl.original_analysis.petition_type is None and ctl.foreign_question() is not None
    c = TurSahte({"tur": "dava", "guven": 99})
    ctl2 = _ctl_analiz(_ctl(tmp_path / "a", TUR_PARAS, "A", c))
    assert c.cagrilar == [] and ctl2.foreign_question() is not None


# --------------------------------------------------------------------------- Y6: önerilen ek (numarasız) arka ucu
NUMARASIZ = ["Davacının zararı ekte sunulan eksper raporu ile belirlenmiştir.",
             "Dilekçemize ekli bilirkişi raporu hesap hatası içermektedir."]


def test_y6_oneri_ogeleri_siniflanir_ek_no_yok_sayilir_baska_belge_atif_degile_cevrilir():
    a = _an(NUMARASIZ)
    assert a.suggested_annexes and not a.annexes
    ogeler = S._ogeleri_topla(a)
    assert ogeler and all(o.kaynak == "oneri" and o.numaralar == [] for o in ogeler)
    c = Sahte(karar=lambda no, cumle, nums: (
        {"karar": "bu_dilekce", "guven": 90, "ek_no": 7} if no == 1 else {"karar": "baska_belge", "guven": 70}))
    r = S.classify_references_ex(a, client=c)
    cik = list(r.verdicts)
    assert [v.kaynak for v in cik] == ["oneri"] * len(cik)
    assert cik[0].karar == "bu_dilekce" and cik[0].ek_no is None          # model numara veremez
    assert cik[1].karar == "atif_degil"                                    # önerilen ek için baska_belge → atif_degil
    ilk = S.verdict_for_suggestion(a.model_copy(update={"reference_verdicts": cik}), a.suggested_annexes[0])
    assert ilk is not None and ilk.karar == "bu_dilekce"


def test_y6_oneri_alinti_ifade_araligina_degmeli():
    a = _an(NUMARASIZ)
    c = Sahte(karar={1: {"karar": "bu_dilekce", "guven": 90, "alinti": "Davacının zararı"}})
    r = S.classify_references_ex(a, client=c)
    assert all(v.karar != "bu_dilekce" or v.alinti != "Davacının zararı" for v in r.verdicts)
    assert r.atilma_nedenleri.get("alinti_atfa_degmiyor") == 1


def test_y6_oneri_mod_kumelerine_girmez_ve_masaustu_oneri_akisi_degismez(tmp_path):
    from src.ui.controller import Q_SUGGEST

    ctl = _ctl_analiz(_ctl(tmp_path, NUMARASIZ, "C", Sahte(), esik=50))
    a = ctl.original_analysis
    assert len(a.reference_verdicts) >= 1 and all(v.kaynak == "oneri" for v in a.reference_verdicts)
    assert a.annexes == [] and a.suggested_annexes                  # C bile öneriyi otomatik kabul etmez
    q = ctl.suggestion_question()
    assert q is not None and set(q) == {"question", "annexes"} and Q_SUGGEST == "suggested_annexes"
    assert ctl.include_foreign == set()


def test_y6_mcp_onerilen_ekler_yz_alanlari(tmp_path):
    from src.mcp_server.araclar import _analiz_ozeti
    from src.session import CaseSession

    pet = dk.write_docx(NUMARASIZ, tmp_path / "d.docx")
    s = CaseSession(use_llm=True, ocr=False)
    s.engine.yz_modu, s.engine.yz_istemci = "B", Sahte()
    s.open_case(pet, klasor_yaz(tmp_path), tmp_path / "cikti")
    ozet = _analiz_ozeti(s, s.analyze(), onayli=True)
    assert ozet["onerilen_ekler"] and all("yz_karar" in x and "yz_guven" in x and "yz_gerekce" in x
                                          for x in ozet["onerilen_ekler"])
    assert ozet["onerilen_ekler"][0]["yz_karar"] == "bu_dilekce"
    kapali = _analiz_ozeti(s, s.engine.original_analysis, onayli=False)
    assert all(x["yz_gerekce"] == "" for x in kapali["onerilen_ekler"])


# --------------------------------------------------------------------------- ayarlar + ollama_client
def test_ayar_varsayilanlari_ve_gecersiz_degerler(tmp_path):
    # 12.11.2026: varsayılan B'den A'ya çevrildi (7b sınıflayıcı isabeti %53); açıkça yazılan B/C etkilenmez
    assert ayarlar.dilekce_yz_modu() == "A" and ayarlar.dilekce_yz_esik() == 90.0 and ayarlar.dilekce_yz_model() == ""
    ayarlar.yaz("dilekce_yz_modu", "b")
    assert ayarlar.dilekce_yz_modu() == "B"
    ayarlar.yaz("dilekce_yz_modu", "c")
    ayarlar.yaz("dilekce_yz_esik", 75)
    ayarlar.yaz("dilekce_yz_model", " qwen2.5:14b ")
    assert ayarlar.dilekce_yz_modu() == "C" and ayarlar.dilekce_yz_esik() == 75.0
    assert ayarlar.dilekce_yz_model() == "qwen2.5:14b"
    ayarlar.yaz("dilekce_yz_modu", "Z")
    ayarlar.yaz("dilekce_yz_esik", 250)
    assert ayarlar.dilekce_yz_modu() == "A" and ayarlar.dilekce_yz_esik() == 90.0
    ayarlar.yaz("dilekce_yz_esik", True)
    assert ayarlar.dilekce_yz_esik() == 90.0


def test_denetleyici_modu_ayardan_okur(tmp_path):
    from src.ui.controller import EkleController

    ctl = EkleController(use_llm=False)
    assert ctl.yz_mod() == "A" and ctl.yz_esigi() == 90.0
    ayarlar.yaz("dilekce_yz_modu", "B")
    assert ctl.yz_mod() == "B"
    ayarlar.yaz("dilekce_yz_modu", "A")
    ayarlar.yaz("dilekce_yz_esik", 80)
    assert ctl.yz_mod() == "A" and ctl.yz_esigi() == 80.0
    ctl.yz_modu = "c"
    assert ctl.yz_mod() == "C"


def test_ollama_client_seed_ve_num_predict_yalniz_verilince_gider(monkeypatch):
    govdeler: list[dict] = []

    def sahte_http(method, path, body=None, timeout=0, base_url=""):
        if path != "/api/generate":          # /api/ps (model yüklü mü denetimi) gövde sayılmaz
            return {"models": []}
        govdeler.append(body)
        return {"response": "{}"}

    monkeypatch.setattr(ollama_client, "_http", sahte_http)
    monkeypatch.setattr(ollama_client, "resolve_model", lambda m: m)
    ollama_client.generate("x", model="m")
    ollama_client.generate_json("x", model="m", seed=5, num_predict=77)
    assert govdeler[0]["options"] == {"temperature": 0.0}                        # eski istek birebir aynı
    assert govdeler[1]["options"] == {"temperature": 0.0, "seed": 5, "num_predict": 77}
    assert govdeler[1]["format"] == "json"


def test_siniflayici_yalniz_ollama_client_uzerinden_konusur():
    kaynak = (Path(S.__file__)).read_text(encoding="utf-8")
    assert "import requests" not in kaynak and "urllib" not in kaynak and "socket" not in kaynak
    assert "ollama_client" in kaynak


@pytest.mark.ollama
def test_canli_siniflayici_gercek_modelle_dayanak_kurallarini_korur():
    """Gerçek yerel model (yoksa atlanır): sonuç ne olursa olsun her karar dayanak şartını sağlar, çökme yok."""
    a = _an([ADAY])
    r = S.classify_references_ex(a, timeout_s=120)
    assert r.durum in ("ok", "zaman_asimi", "bozuk_yanit", "model_yok")
    for v in r.verdicts:
        assert v.karar in S.KARARLAR and 0 <= v.guven <= 100
        assert S._norm(v.alinti) in S._norm(a.paragraphs[0]) and v.ek_no in (None, 1)
