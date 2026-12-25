"""Yerel yapay zekâyla aday seçimi tekrarlanabilirliği.

Yapay "bilgisiz atıf" senaryosu: dilekçede yalnız "(Bkz. EK-4)" + cümle bağlamı, klasörde 3
benzer aday belge. `src/ai_local/matcher.py::_llm_rerank` (RERANK_MIN_CONF=80) sahte
`ollama_client` ile sınanır: güven <80 → atanmaz; >=80 → atanır ve güven etiketi "Kontrol edin";
sahte LLM sabitken 5 tekrar aynı sonucu verir. Ollama gerekmez; hepsi mock'lanır.
"""

from __future__ import annotations

import re

import pytest

from src.ai_local import matcher as mt
from src.ai_local import ollama_client
from src.models.schemas import AnnexReference, MatchEvidence, PetitionAnnex, ReferenceKind
from src.ui.style import badge_label
from tests.test_matcher import mk_analysis, mk_doc

BAGLAM = "Davalının ödemelerde gecikmesi nedeniyle tahakkuk eden bedeller (Bkz. EK-4)"


def _ek4() -> PetitionAnnex:
    ref = AnnexReference(kind=ReferenceKind.INLINE_TAG, raw_text="EK-4", annex_number=4,
                         paragraph_index=0, char_start=6, char_end=10, context=BAGLAM)
    return PetitionAnnex(annex_number=4, title="Ek-4", references=[ref])


def _adaylar():
    return [
        mk_doc("belge_a.pdf", "Hesap Ekstresi",
               "HESAP EKSTRESI ödemeler gecikme bedeller 12.03.2025", "Ekstre"),
        mk_doc("belge_b.pdf", "Mutabakat Yazısı",
               "MUTABAKAT YAZISI bedeller ödemeler tahakkuk", "Yazı"),
        mk_doc("belge_c.pdf", "Tahsilat Listesi",
               "TAHSILAT LISTESI gecikme tahakkuk bedeller", "Liste"),
    ]


class SahteLLM:
    """`ollama_client` taklidi: tek-tek 'uyuyor mu' sorusuna ret, seçim sorusuna `cevaplar`."""

    def __init__(self, cevaplar) -> None:
        self.cevaplar = list(cevaplar)      # sırayla verilir; tükenirse sonuncusu tekrarlanır
        self.secim_istekleri: list[dict] = []

    def generate_json(self, prompt: str, **kw):
        if "ADAYLAR:" not in prompt:        # _llm_check: belge-ek doğrulama sorusu
            return {"match": False, "confidence": 50}
        sira = {int(m.group(1)): m.group(2) for m in
                re.finditer(r"^(\d)\) \[([^,\]]+),", prompt, re.MULTILINE)}
        i = len(self.secim_istekleri)
        cevap = self.cevaplar[min(i, len(self.cevaplar) - 1)]
        self.secim_istekleri.append({"prompt": prompt, "adaylar": sira, "cevap": cevap})
        if isinstance(cevap, BaseException):
            raise cevap
        return cevap


@pytest.fixture
def llm(monkeypatch):
    """Sahte LLM'i bağlar; test `llm.cevaplar` ile cevabı belirler."""
    sahte = SahteLLM([{"choice": 1, "confidence": 85}])
    monkeypatch.setattr(ollama_client, "is_available", lambda timeout=2.0: True)
    monkeypatch.setattr(ollama_client, "active_verify_model", lambda: "sahte-model")
    monkeypatch.setattr(ollama_client, "generate_json", sahte.generate_json)

    def gomme_yok(*a, **k):
        raise ollama_client.OllamaUnavailableError("gömme yok (test)")
    monkeypatch.setattr(ollama_client, "embed", gomme_yok)
    return sahte


def _puanla(monkeypatch, tablo: dict[str, float]):
    """Kontrollü kural puanı: yalnız çok sözcüklü atıf paragrafı kanıtı (somut değil, "çıplak" da değil).
    Yeni emniyet kuralı (13.11): kanıtsız seçim, kural puanı başka bir adayla eşitse ya da başka aday daha yüksekse
    modelin tek başına kararıyla atanmaz; bu yüzden testlerin senaryosunda seçilen aday açık farkla öndedir."""
    def sahte(a, c, *args, **kw):
        sc = mt._Score()
        sc.value = tablo.get(c.doc.original_name, 0.0)
        sc.evidence = [MatchEvidence(field="atıf_paragrafı", value="ödemeler, bedeller", weight=20.0)]
        sc.rationale = "sahte"
        return sc
    monkeypatch.setattr(mt, "_score_pair", sahte)


@pytest.fixture
def llm_onde(monkeypatch, llm):
    """belge_b açık farkla önde (52 / 40 / 40); eşik (60) altında olduğundan karar modele kalır."""
    _puanla(monkeypatch, {"belge_a.pdf": 40.0, "belge_b.pdf": 52.0, "belge_c.pdf": 40.0})
    return llm


def _calistir(extra_annex: PetitionAnnex | None = None, docs=None):
    docs = docs or _adaylar()
    ekler = [_ek4()] + ([extra_annex] if extra_annex else [])
    return mt.match_annexes(mk_analysis(*ekler), docs, use_llm=True), docs


def _ozet(rep, docs) -> tuple:
    ad = {d.id: d.original_name for d in docs}
    return (tuple((m.annex_number, ad[m.document_id], m.confidence, m.rationale)
                  for m in rep.matches),
            tuple(sorted(u.filename for u in rep.unmatched_documents)))


# --------------------------------------------------------------- güven eşiği
@pytest.mark.parametrize("guven", [0, 30, 59.9, 79, 79.9])
def test_guven_80_altinda_atanmaz(llm, guven) -> None:
    llm.cevaplar = [{"choice": 1, "confidence": guven}]
    rep, docs = _calistir()
    assert rep.matches == [], f"güven {guven} ile atandı: {rep.matches[0].rationale}"
    assert rep.unmatched_annexes == [4] and len(rep.unmatched_documents) == 3
    assert len(llm.secim_istekleri) == 1


@pytest.mark.parametrize("guven", [80, 85, 100])
def test_guven_80_ve_ustu_atanir_kontrol_edin_etiketiyle(llm_onde, guven) -> None:
    llm = llm_onde
    llm.cevaplar = [{"choice": 0, "confidence": guven}]
    rep, docs = _calistir()
    assert len(rep.matches) == 1
    m = rep.matches[0]
    secilen = llm.secim_istekleri[0]["adaylar"][0]
    assert secilen == "belge_b.pdf"
    assert next(d.original_name for d in docs if d.id == m.document_id) == secilen
    assert badge_label(m.confidence) == "Kontrol edin", m.confidence
    assert m.confidence < 75                      # "Muhtemel/Kesin"e çıkmaz
    assert "kontrol edin" in m.rationale and "yapay zekâ" in m.rationale
    assert any(e.field == "yapay_zekâ_seçimi" for e in m.evidence)
    assert len(rep.unmatched_documents) == 2


@pytest.mark.parametrize("guven", [80, 90, 100])
def test_esit_puanli_adaylar_arasinda_secim_atanmaz(llm, monkeypatch, guven) -> None:
    """Yeni emniyet: üç adayın kural puanı aynıysa (somut kanıt yok) model hangisini seçerse seçsin, güven 100 olsa
    bile atanmaz; belgeler açıkta kalır (yazı-tura kararı kullanıcıya bırakılır)."""
    _puanla(monkeypatch, {"belge_a.pdf": 51.6, "belge_b.pdf": 51.6, "belge_c.pdf": 51.6})
    llm.cevaplar = [{"choice": 1, "confidence": guven}]
    rep, _ = _calistir()
    assert rep.matches == [] and rep.unmatched_annexes == [4] and len(rep.unmatched_documents) == 3


def test_kanitsiz_secim_daha_yuksek_puanli_adayi_gecmez(llm_onde) -> None:
    """Somut kanıtsız seçim, kural puanı daha yüksek bir adayı atlayarak daha zayıf adaya gitmez."""
    llm_onde.cevaplar = [{"choice": 1, "confidence": 100}]
    rep, _ = _calistir()
    assert rep.matches == []


@pytest.mark.parametrize("cevap", [
    {"choice": -1, "confidence": 99},       # hiçbiri
    {"choice": 7, "confidence": 99},        # aralık dışı
    {"choice": 3, "confidence": 99},        # tam sınır dışı
    {"choice": 1},                          # güven yok → 0
    {"choice": "abc", "confidence": 90},    # bozuk tip
    {"confidence": 90},                     # seçim yok → -1
    {},                                     # boş
    {"choice": None, "confidence": 90},
])
def test_gecersiz_cevap_atama_yapmaz(llm, cevap) -> None:
    llm.cevaplar = [cevap]
    rep, _ = _calistir()
    assert rep.matches == [] and rep.unmatched_annexes == [4]


@pytest.mark.parametrize("hata", [ollama_client.OllamaUnavailableError("kapalı"),
                                  ValueError("bozuk json"), TypeError("x")])
def test_llm_hatasi_atama_yapmaz_ve_cokmez(llm, hata) -> None:
    llm.cevaplar = [hata]
    rep, _ = _calistir()
    assert rep.matches == [] and rep.unmatched_annexes == [4]


def test_ollama_kapaliysa_secim_sorulmaz(monkeypatch, llm) -> None:
    monkeypatch.setattr(ollama_client, "is_available", lambda timeout=2.0: False)
    rep, _ = _calistir()
    assert llm.secim_istekleri == [] and rep.matches == []


def test_use_llm_kapaliysa_secim_sorulmaz(llm) -> None:
    mt.match_annexes(mk_analysis(_ek4()), _adaylar(), use_llm=False)
    assert llm.secim_istekleri == []


# -------------------------------------------------------- aday sayısı / kapsam
def test_modele_en_cok_uc_aday_gosterilir(llm) -> None:
    docs = _adaylar() + [
        mk_doc("belge_d.pdf", "Cari Hesap", "CARI HESAP ödemeler bedeller gecikme", "Ekstre"),
        mk_doc("belge_e.pdf", "Gecikme Faizi", "GECIKME FAIZI hesabı tahakkuk bedeller", "Liste"),
    ]
    _calistir(docs=docs)
    assert llm.secim_istekleri
    assert len(llm.secim_istekleri[0]["adaylar"]) <= mt.RERANK_K == 3


def test_yalniz_bos_eklerde_secim_sorulur(llm) -> None:
    """Güçlü kanıtla dolan ek modele sorulmaz (yalnız boş EK-4 sorulur)."""
    guclu = PetitionAnnex(annex_number=1, title="Kira Sözleşmesi")
    docs = _adaylar() + [mk_doc("kira.pdf", "KİRA SÖZLEŞMESİ", "KİRA SÖZLEŞMESİ 01.03.2024",
                                "Sözleşme")]
    _calistir(extra_annex=guclu, docs=docs)
    for istek in llm.secim_istekleri:
        assert "EK-4:" in istek["prompt"] and "EK-1:" not in istek["prompt"]
        assert "kira.pdf" not in istek["adaylar"].values()


def test_cagri_sayisi_ust_sinirli(llm) -> None:
    ekler = [PetitionAnnex(annex_number=n, title=f"Ek-{n}",
                           references=[AnnexReference(kind=ReferenceKind.INLINE_TAG, raw_text=f"EK-{n}",
                                                      annex_number=n, paragraph_index=n, char_start=0,
                                                      char_end=4, context=BAGLAM)])
             for n in range(1, 16)]
    docs = [mk_doc(f"b{i}.pdf", "Hesap Ekstresi",
                   f"HESAP EKSTRESI ödemeler gecikme bedeller tahakkuk {i}", "Ekstre")
            for i in range(20)]
    mt.match_annexes(mk_analysis(*ekler), docs, use_llm=True)
    assert len(llm.secim_istekleri) <= mt.RERANK_MAX_CALLS


# -------------------------------------------------------- tekrarlanabilirlik
def test_sabit_sahte_llm_5_tekrarda_ayni_sonuc(llm_onde) -> None:
    llm = llm_onde
    llm.cevaplar = [{"choice": 0, "confidence": 85}]
    sonuclar = []
    for _ in range(5):
        rep, docs = _calistir()                    # her tekrarda yeni belge/analiz nesnesi
        sonuclar.append(_ozet(rep, docs))
    assert len(set(sonuclar)) == 1, sonuclar
    assert sonuclar[0][0][0][1] == "belge_b.pdf"


def test_sabit_dusuk_guvende_5_tekrar_hep_atamasiz(llm) -> None:
    llm.cevaplar = [{"choice": 2, "confidence": 70}]
    sonuclar = {_ozet(*_calistir()) for _ in range(5)}
    assert len(sonuclar) == 1 and next(iter(sonuclar))[0] == ()


def test_ayni_oturumda_ayni_girdi_tekrar_cagrilari_kararli(llm) -> None:
    """Aynı belge nesneleriyle art arda 5 çağrı: sonuç değişmez, belge durumu kirlenmez."""
    docs = _adaylar()
    analiz = mk_analysis(_ek4())
    ilk = None
    for _ in range(5):
        rep = mt.match_annexes(analiz, docs, use_llm=True)
        ozet = _ozet(rep, docs)
        ilk = ilk or ozet
        assert ozet == ilk


def test_degisen_cevaplarda_her_sonuc_kurala_uyar(llm_onde) -> None:
    """Farklı cevaplar (5 tekrar): atanma YALNIZ choice geçerli, güven >=80 ve seçilen aday kural puanıyla önde
    (choice 0) iken olur; atanan belge her zaman modele gösterilen seçilen adaydır; güven etiketi hep "Kontrol edin"."""
    llm = llm_onde
    cevaplar = [{"choice": 0, "confidence": 90}, {"choice": 1, "confidence": 79},
                {"choice": 2, "confidence": 80}, {"choice": -1, "confidence": 95},
                {"choice": 1, "confidence": 100}]
    for cevap in cevaplar:
        llm.cevaplar = [cevap]
        llm.secim_istekleri.clear()
        rep, docs = _calistir()
        gecerli = cevap["choice"] == 0 and cevap["confidence"] >= mt.RERANK_MIN_CONF
        if not gecerli:
            assert rep.matches == [], cevap
            continue
        assert len(rep.matches) == 1, cevap
        m = rep.matches[0]
        ad = next(d.original_name for d in docs if d.id == m.document_id)
        assert ad == llm.secim_istekleri[0]["adaylar"][cevap["choice"]], cevap
        assert badge_label(m.confidence) == "Kontrol edin"


def test_aday_sirasi_sabit_ve_gurultu_kaynakli_degil(llm) -> None:
    """Modele gösterilen aday sırası 5 tekrarda aynı (aksi hâlde aynı 'choice' farklı belge demek olur)."""
    siralar = []
    for _ in range(5):
        llm.secim_istekleri.clear()
        _calistir()
        siralar.append(tuple(sorted(llm.secim_istekleri[0]["adaylar"].items())))
    assert len(set(siralar)) == 1, siralar
