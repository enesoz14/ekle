"""Bölme kararlılığı testleri.

Amaç: aynı belge kümesi farklı dosya SIRALARIYLA verildiğinde her belgenin parça sınırlarının
``(page_start, page_end)`` aynı kalması. Bugün sayfa ayırma hakemliğinin çalışma başına bütçesi
(``LLM_SPLIT_PER_RUN = 24``) sıraya göre tükendiği için bu tutmuyor; o testler ``xfail`` işaretlidir
(düzeltme sonrası işaret kaldırılacak — teşhis: tools/_gorevler/sonuc_2_2.md).

Ollama tamamen MOCK'lanır:
    * ``is_available`` -> True (hakem yolu açık),
    * ``embed``        -> varsayılan olarak OllamaUnavailableError (gömme yok: skorlar yalnız sezgisel),
    * ``generate_json``-> "belirsiz" sayfalar için DETERMİNİSTİK sahte cevap; çağrılar SAYILIR.

Gerçek müvekkil verisi yoktur: bütün sayfa metinleri bu dosyada üretilir. Nötr gövde metni bilinçli olarak
hiçbir ``DOC_TYPES`` anahtar sözcüğünü (sözleşme, fatura, dekont ...) ve yapısal işareti (devam, sayfa x/y,
antet, e-posta başlığı) içermez; böylece skorlar öngörülebilir kalır.
"""
from __future__ import annotations

import random
from pathlib import Path

import pytest

from src.ai_local import document_splitter as ds
from src.ai_local import ollama_client
from src.models.schemas import ClientDocument, FileType, PageText


# --------------------------------------------------------------------------- #
# Yapay belge üretimi
# --------------------------------------------------------------------------- #

def _metin(*satirlar: str) -> str:
    return "\n".join(satirlar)


# Belge türü anahtar sözcüğü İÇERMEYEN nötr Türkçe cümleler (detect_doc_type'ı yanıltmasın).
_GOVDE_CUMLELERI = (
    "Taraflar arasında yürütülen yazışmalar sonucunda ödeme takvimi belirlenmiş ve karşılıklı olarak kabul edilmiştir.",
    "İlk taksitin mart ayı içinde ödenmesi, kalan bakiyenin haziran ayında kapatılması kararlaştırılmıştır.",
    "Bu husus yetkililerce imza altına alınmış ve kayda geçirilmiştir; gecikme hâlinde faiz uygulanacaktır.",
    "Teslimat sonrası sayım yapılmış, eksik kalemler ayrı bir listeye işlenmiş ve karşılıklı teyit sağlanmıştır.",
    "Ödeme, bildirilen hesaba aktarılacak; işlem masrafları gönderen tarafa ait olacaktır.",
)

# Belge türü anahtar sözcüğü içermeyen büyük harfli, "SAYFA 1/3" işaretli başlıklar: _title_type "" ->
# skor "büyük harfli başlık" (+15) + "sayfa no 1" (+30) = 45 olur, yani hakemin çağrıldığı bölgede kalır
# (K27: LLM_SPLIT_MIN_SCORE = 40 altındaki sınırlar için hakem hiç çağrılmaz).
BASLIKSIZ_BASLIKLAR = (
    "ÖDEME PLANI VE TESLİM KOŞULLARI (SAYFA 1/3)",
    "TARAFLARIN YÜKÜMLÜLÜKLERİ (SAYFA 1/3)",
    "EK ÖDEME TAKVİMİ (SAYFA 1/3)",
    "TESLİMAT VE KABUL ŞARTLARI (SAYFA 1/3)",
    "GENEL HÜKÜMLER VE TAAHHÜTLER (SAYFA 1/3)",
)


def _govde(tohum: int) -> str:
    """Nötr gövde: iki cümle (tohuma göre değişir, böylece ardışık sayfalar birebir aynı olmaz)."""
    i = tohum % len(_GOVDE_CUMLELERI)
    j = (tohum + 2) % len(_GOVDE_CUMLELERI)
    return _metin(_GOVDE_CUMLELERI[i], _GOVDE_CUMLELERI[j])


def _belge(ad: str, sayfalar: list[str]) -> ClientDocument:
    return ClientDocument(
        path=Path(ad), original_name=ad, file_type=FileType.PDF, sha256="0", size_bytes=1,
        page_count=len(sayfalar),
        pages=[PageText(page_index=i, text=t) for i, t in enumerate(sayfalar)],
    )


def paket_A() -> dict[str, list[str]]:
    """Karışık yapay paket (5 belge): başlıksız devam sayfası, aynı türden art arda e-belgeler,
    sayfa numarası sıfırlanan belgeler ve tek bir BELİRSİZ sınır.

    Toplam belirsiz sınır sayısı 1 olduğu için hakem bütçesi (24) hiç tükenmez: sıra etkisi beklenmez.
    """
    return {
        # 0-1 sözleşme + başlıksız devam sayfası, 2. sayfa dekont -> yalnız son sınırda bölünme
        "A1_sozlesme_devam.pdf": [
            _metin("HİZMET SÖZLEŞMESİ", _govde(0), "Düzenleme tarihi 01.03.2024"),
            _metin("taraflar aşağıdaki hususlarda anlaşmıştır:", _govde(1)),
            _metin("BANKA DEKONTU", "Tutar: 85.000 TL", _govde(2)),
        ],
        # aynı türden art arda iki e-Fatura: her e-belge başlığı yeni belgedir
        "A2_ayni_tur_e_belgeler.pdf": [
            _metin("e-Fatura No: B-1", _govde(0)),
            _metin("e-Fatura No: B-2", _govde(1)),
        ],
        # sayfa numarası 2/2 -> 1/3 olarak SIFIRLANIYOR (iki ayrı belge)
        "A3_sayfa_no_sifirlanan.pdf": [
            _metin("VEKALETNAME (Sayfa 1/2)", _govde(0)),
            _metin("VEKALETNAME (Sayfa 2/2)", _govde(1)),
            _metin("TUTANAK (Sayfa 1/3)", _govde(2)),
            _metin("TUTANAK (Sayfa 2/3)", _govde(3)),
        ],
        # tek sayfalık belge (segment_all'da gömme/kapsayıcı yolunu da dolaşır)
        "A5_tek_sayfa.pdf": [_metin("VEKALETNAME", _govde(4))],
        # BELİRSİZ sınır: başlıksız büyük harfli başlıklar (+15) -> kararı yalnız hakem verir
        "A4_basliksiz_belirsiz.pdf": [
            _metin(BASLIKSIZ_BASLIKLAR[0], _govde(0)),
            _metin(BASLIKSIZ_BASLIKLAR[2], _govde(1)),
        ],
    }


def paket_B(belge_sayisi: int = 8, sayfa_sayisi: int = 5) -> dict[str, list[str]]:
    """Hakem bütçesini (çalışma başına 24) TÜKETEN senaryo.

    Her belgede ``sayfa_sayisi - 1`` tane belirsiz sınır var (skor 15, "belirsiz" bandında); belge başına üst sınır 4
    olduğu için belge başına 4 çağrı harcanır. 8 belge x 4 = 32 > 24 -> sıraya göre son belgeler hakemsiz kalır.
    """
    paket: dict[str, list[str]] = {}
    for b in range(belge_sayisi):
        sayfalar = [
            _metin(BASLIKSIZ_BASLIKLAR[(b + s) % len(BASLIKSIZ_BASLIKLAR)], _govde(b * 3 + s))
            for s in range(sayfa_sayisi)
        ]
        paket[f"B{b + 1:02d}_belirsiz.pdf"] = sayfalar
    return paket


# --------------------------------------------------------------------------- #
# Sahte Ollama
# --------------------------------------------------------------------------- #

class SahteOllama:
    """Ollama'yı taklit eder; hakem çağrılarını SAYAR, cevabı deterministiktir."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, yeni_belge: bool, gomme: str = "yok") -> None:
        self.yeni_belge = yeni_belge
        self.gomme = gomme          # "yok": embed hata verir (yalnız sezgisel skor), "var": deterministik vektör
        self.calls: list[str] = []  # her hakem çağrısının istemi (sayım için)
        self.avail_calls = 0        # ``is_available`` kaç kez çağrıldı (Ö5: çalışma başına BİR kez)
        monkeypatch.setattr(ollama_client, "is_available", self._is_available)
        monkeypatch.setattr(ollama_client, "generate_json", self._hakem)
        monkeypatch.setattr(ollama_client, "generate", self._generate)
        monkeypatch.setattr(ollama_client, "embed", self._embed)
        # Hakem modeli donanıma göre seçilir; testte sabitlenir (gerçek donanım/Ollama sorgusu yapılmaz).
        monkeypatch.setattr(ollama_client, "active_verify_model", lambda: ollama_client.VERIFY_MODEL)

    def _is_available(self, timeout: float = 2.0) -> bool:
        self.avail_calls += 1
        return True

    def _hakem(self, prompt: str, model: str = "", **_kw) -> dict:
        self.calls.append(prompt)
        return {"new_document": self.yeni_belge, "confidence": 90.0}

    @staticmethod
    def _generate(*_a, **_kw):
        raise AssertionError("bölme sırasında serbest metin LLM çağrısı yapılmamalı")

    def _embed(self, texts, **_kw):
        if self.gomme == "yok":
            raise ollama_client.OllamaUnavailableError("test: gömme yok")
        # Metnin kendisine bağlı vektör: parti (batch) kompozisyonundan bağımsız
        return [[float(len(t) % 7 + 1), float(sum(map(ord, t)) % 5 + 1)] for t in texts]


# --------------------------------------------------------------------------- #
# Yardımcılar
# --------------------------------------------------------------------------- #

def _calistir(paket: dict[str, list[str]], sira: list[str]) -> dict[str, list[tuple[int, int]]]:
    """Belgeleri verilen SIRAYLA segment_all'a verir; ad -> [(page_start, page_end)] döner."""
    docs = [_belge(ad, paket[ad]) for ad in sira]
    ds.segment_all(docs, use_llm=True)
    return {d.original_name: [(s.page_start, s.page_end) for s in d.segments] for d in docs}


def _permutasyonlar(adlar: list[str], adet: int = 5) -> list[list[str]]:
    """Sabit tohumlu, en az ``adet`` farklı sıra (ilk sıra dosya sırasıdır)."""
    rnd = random.Random(20250418)
    out: list[list[str]] = [list(adlar)]
    while len(out) < adet:
        p = list(adlar)
        rnd.shuffle(p)
        if p not in out:
            out.append(p)
    return out


# --------------------------------------------------------------------------- #
# 1) Yapay paketlerin beklenen davranışı (çoğu düzeltmeden bağımsız "zemin" kontrolleri)
# --------------------------------------------------------------------------- #

def test_paket_a_beklenen_bolunme(monkeypatch):
    """Yapay paket A gerçekten çok belgeli: sınırlar dokümante edildiği gibi çıkmalı."""
    SahteOllama(monkeypatch, yeni_belge=True)
    paket = paket_A()
    sonuc = _calistir(paket, list(paket))
    assert sonuc["A1_sozlesme_devam.pdf"] == [(0, 1), (2, 2)]      # başlıksız devam sayfası ayrılmaz
    assert sonuc["A2_ayni_tur_e_belgeler.pdf"] == [(0, 0), (1, 1)]  # art arda e-belgeler ayrılır
    assert sonuc["A3_sayfa_no_sifirlanan.pdf"] == [(0, 1), (2, 3)]  # sayfa no sıfırlanınca yeni belge
    assert sonuc["A5_tek_sayfa.pdf"] == [(0, 0)]
    assert sonuc["A4_basliksiz_belirsiz.pdf"] == [(0, 0), (1, 1)]   # hakem "yeni belge" dedi


def test_paket_b_sinirlari_gercekten_belirsiz(monkeypatch):
    """B paketinde her sınır 'belirsiz': hakem 'devam' derse bölünmez, 'yeni belge' derse bölünür."""
    paket = paket_B(belge_sayisi=1)
    SahteOllama(monkeypatch, yeni_belge=False)
    d1 = _belge("B01", paket["B01_belirsiz.pdf"])
    assert len(ds.auto_split_compound_pdf(d1, use_llm=True)) == 1
    monkeypatch.setattr(ollama_client, "generate_json",
                        lambda prompt, model="", **kw: {"new_document": True, "confidence": 90.0})
    d2 = _belge("B01", paket["B01_belirsiz.pdf"])
    assert len(ds.auto_split_compound_pdf(d2, use_llm=True)) == 5


# --------------------------------------------------------------------------- #
# 2) Bütçe sayacı: sınırlar ve çağrı sayısı
# --------------------------------------------------------------------------- #

def test_hakem_cagri_sayisi_butce_sinirlarinda(monkeypatch):
    """Bütçe: belge başına <= 4, çalışma başına <= 24 çağrı; 8 belge x 4 sınır = 32 istek -> 24'te durur."""
    paket = paket_B()
    sahte = SahteOllama(monkeypatch, yeni_belge=True)
    ds.segment_all([_belge(ad, paket[ad]) for ad in paket], use_llm=True)
    assert len(sahte.calls) == ds.LLM_SPLIT_PER_RUN, (
        f"beklenen {ds.LLM_SPLIT_PER_RUN} hakem çağrısı, sayılan {len(sahte.calls)}")
    assert ds.LLM_SPLIT_PER_DOC == 4 and ds.LLM_SPLIT_PER_RUN == 24


# --------------------------------------------------------------------------- #
# 3) Sıra bağımsızlığı (bütçe yetiyorsa)
# --------------------------------------------------------------------------- #

def test_paket_a_permutasyonda_ayni(monkeypatch):
    """Bütçe tükenmediği sürece dosya sırası sonucu değiştirmemeli (A paketi: 1 belirsiz sınır)."""
    paket = paket_A()
    SahteOllama(monkeypatch, yeni_belge=True)
    adlar = list(paket)
    sonuclar = [_calistir(paket, sira) for sira in _permutasyonlar(adlar, 5)]
    for ad in adlar:
        farkli = {tuple(s[ad]) for s in sonuclar}
        assert len(farkli) == 1, f"dosya sırası {ad} belgesinin parçalarını değiştirdi: {sorted(farkli)}"


# --------------------------------------------------------------------------- #
# 4) Bütçe tükenince sıra bağımsızlığı -> BUGÜN BAŞARISIZ (2.2)
# --------------------------------------------------------------------------- #

def test_butce_sirasi_belge_sonucunu_degistirmemeli(monkeypatch):
    """Aynı 8 belge: düz sıra ile ters sıra aynı parçaları vermeli (bütçe 24 çağrıda tükeniyor)."""
    paket = paket_B()
    SahteOllama(monkeypatch, yeni_belge=True)
    duz = _calistir(paket, list(paket))
    ters = _calistir(paket, list(reversed(list(paket))))
    degisen = {ad: (duz[ad], ters[ad]) for ad in paket if duz[ad] != ters[ad]}
    assert not degisen, f"belge sırası bölmeyi değiştirdi: {degisen}"


def test_paket_b_permutasyonda_ayni(monkeypatch):
    """Bütçeyi tüketen senaryoda 5 permütasyonun hepsi aynı parça sınırlarını vermeli."""
    paket = paket_B()
    sahte = SahteOllama(monkeypatch, yeni_belge=True)
    adlar = list(paket)
    sonuclar: list[dict[str, list[tuple[int, int]]]] = []
    for sira in _permutasyonlar(adlar, 5):
        sahte.calls.clear()
        sonuclar.append(_calistir(paket, sira))
        assert len(sahte.calls) <= ds.LLM_SPLIT_PER_RUN, "çalışma başına bütçe aşıldı"
    for ad in adlar:
        farkli = {tuple(s[ad]) for s in sonuclar}
        assert len(farkli) == 1, f"permütasyon {ad} belgesinin parçalarını değiştirdi: {sorted(farkli)}"


# --------------------------------------------------------------------------- #
# 5) Aynı girdi 5 kez -> aynı sonuç
# --------------------------------------------------------------------------- #

def test_ayni_paket_bes_kez_ayni(monkeypatch):
    """Aynı belge kümesi art arda 5 kez bölünürse sonuç özdeş olmalı (her çalıştırmada bütçe sıfırlanır)."""
    paket = paket_A()
    SahteOllama(monkeypatch, yeni_belge=True)
    ilk = _calistir(paket, list(paket))
    for _ in range(4):
        assert _calistir(paket, list(paket)) == ilk


def test_ayni_belge_bes_kez_ayni(monkeypatch):
    """Tek belge (bütçe paylaşımı yok) 5 kez art arda bölününce sonuç özdeş."""
    SahteOllama(monkeypatch, yeni_belge=True)
    sayfalar = paket_B(belge_sayisi=1)["B01_belirsiz.pdf"]
    ilk = [(s.page_start, s.page_end) for s in ds.auto_split_compound_pdf(_belge("B01", sayfalar), use_llm=True)]
    assert ilk == [(0, 0), (1, 1), (2, 2), (3, 3), (4, 4)]
    for _ in range(4):
        yeni = [(s.page_start, s.page_end)
                for s in ds.auto_split_compound_pdf(_belge("B01", sayfalar), use_llm=True)]
        assert yeni == ilk, "aynı belge art arda bölündüğünde sonuç değişti"


# --------------------------------------------------------------------------- #
# 6) Gömme çağrısının toplu/tekli olması sonucu değiştirmemeli
# --------------------------------------------------------------------------- #

def test_gomme_toplu_ve_tekli_ayni_sonuc(monkeypatch):
    """segment_all gömmeleri TEK çağrıda alır; belge belge hesaplandığında da aynı parçalar çıkmalı."""
    paket = paket_B(belge_sayisi=3)
    SahteOllama(monkeypatch, yeni_belge=False, gomme="var")
    toplu = _calistir(paket, list(paket))
    tekli = {
        ad: [(s.page_start, s.page_end)
             for s in ds.auto_split_compound_pdf(_belge(ad, sayfalar), use_llm=True)]
        for ad, sayfalar in paket.items()
    }
    assert toplu == tekli


# --------------------------------------------------------------------------- #
# 7) Ö5 (is_available tek çağrı), geriye dönük uyumluluk ve hata yolu (Ö4)
# --------------------------------------------------------------------------- #

def test_is_available_calisma_basina_tek_kez(monkeypatch):
    """Ollama erişilebilirliği ``segment_all`` başında BİR kez ölçülür, tüm belgelere geçirilir (Ö5).

    Belge sayısı arttıkça ``is_available`` çağrı sayısı artmamalı: aksi hâlde soğuk model/zaman
    aşımı nedeniyle belgeler arasında farklı sonuç (kararsızlık) doğar.
    """
    paket = paket_A()
    sahte = SahteOllama(monkeypatch, yeni_belge=True)
    ds.segment_all([_belge(ad, paket[ad]) for ad in paket], use_llm=True)
    assert sahte.avail_calls == 1, f"is_available {sahte.avail_calls} kez çağrıldı (1 olmalı)"


def test_llm_allowed_pages_none_eski_davranis(monkeypatch):
    """``llm_allowed_pages``/``collect_candidates`` verilmezse bütçe davranışı eskisi gibi kalır.

    Geriye dönük uyumluluk: belge başına en çok ``LLM_SPLIT_PER_DOC`` (4) hakem çağrısı yapılır.
    """
    sayfalar = paket_B(belge_sayisi=1)["B01_belirsiz.pdf"]      # 5 sayfa -> 4 belirsiz sınır
    sahte = SahteOllama(monkeypatch, yeni_belge=True)
    parcalar = ds.auto_split_compound_pdf(_belge("B01", sayfalar), use_llm=True)
    assert len(sahte.calls) == ds.LLM_SPLIT_PER_DOC
    assert [(s.page_start, s.page_end) for s in parcalar] == [(0, 0), (1, 1), (2, 2), (3, 3), (4, 4)]


def test_llm_allowed_pages_yalniz_izinli_sayfalarda_hakem(monkeypatch):
    """``llm_allowed_pages`` verilirse hakem YALNIZ bu sayfa indekslerinde çağrılır (bütçe yok sayılır)."""
    sayfalar = paket_B(belge_sayisi=1)["B01_belirsiz.pdf"]
    sahte = SahteOllama(monkeypatch, yeni_belge=False)
    parcalar = ds.auto_split_compound_pdf(_belge("B01", sayfalar), use_llm=True,
                                          llm_allowed_pages={1, 3})
    assert len(sahte.calls) == 2, f"plan dışı sayfada da hakem çağrıldı: {len(sahte.calls)}"
    assert len(parcalar) == 1      # hakem "devam" dedi


def test_hakem_none_sezgisel_karar_korunur(monkeypatch):
    """Hakem hata dönerse (``None``) o sınırda sezgisel karar kullanılır; planlı hak KAYDIRILMAZ (Ö4)."""
    sayfalar = paket_B(belge_sayisi=1)["B01_belirsiz.pdf"]
    SahteOllama(monkeypatch, yeni_belge=False)          # is_available/embed taklidi kurulur
    beklenen = [(s.page_start, s.page_end)
                for s in ds.auto_split_compound_pdf(_belge("B01", sayfalar), use_llm=False)]
    denemeler: list[str] = []

    def _hakem_yok(prompt: str, model: str = "", **_kw):
        denemeler.append(prompt)
        raise ollama_client.OllamaUnavailableError("test: hakem yanıt vermiyor")

    monkeypatch.setattr(ollama_client, "generate_json", _hakem_yok)
    sonuc = [(s.page_start, s.page_end) for s in ds.auto_split_compound_pdf(
        _belge("B01", sayfalar), use_llm=True, llm_allowed_pages={1, 2, 3, 4})]
    assert sonuc == beklenen == [(0, 4)], f"hata yolunda sezgisel karar bozuldu: {sonuc}"
    assert len(denemeler) == 4, "planlı hakem denemeleri atlanmamalı/kaydırılmamalı"


# --------------------------------------------------------------------------- #
# 7) İkiz belgeler (aynı sha256 + aynı ad) birbirinin planını ezmemeli (D7a)
# --------------------------------------------------------------------------- #

def _ikiz(ad: str, sayfalar: list[str]) -> ClientDocument:
    """``sha256`` BOŞ, verilen adı taşıyan belge: iki farklı belge aynı plan anahtarına düşer."""
    return ClientDocument(
        path=Path(ad), original_name=ad, file_type=FileType.PDF, sha256="", size_bytes=1,
        page_count=len(sayfalar),
        pages=[PageText(page_index=i, text=t) for i, t in enumerate(sayfalar)],
    )


def _sinirlar(doc: ClientDocument) -> list[tuple[int, int]]:
    return [(s.page_start, s.page_end) for s in doc.segments]


def test_ikiz_belgeler_kendi_planini_alir(monkeypatch):
    """Aynı ad + aynı (boş) sha256 taşıyan iki FARKLI belge tek çalışmada: her biri kendi planını almalı."""
    b_sayfalar = paket_B(belge_sayisi=1)["B01_belirsiz.pdf"]      # 5 sayfa -> 4 belirsiz sınır
    a_sayfalar = paket_A()["A1_sozlesme_devam.pdf"]              # 3 sayfa -> 1 belirsiz sınır
    ikiz_ad = "ikiz_belge.pdf"
    SahteOllama(monkeypatch, yeni_belge=True)

    # Referans: her belge TEK BAŞINA bölündüğünde çıkan sınırlar
    tek_b, tek_a = _ikiz(ikiz_ad, b_sayfalar), _ikiz(ikiz_ad, a_sayfalar)
    ds.segment_all([tek_b], use_llm=True)
    ds.segment_all([tek_a], use_llm=True)
    beklenen_b, beklenen_a = _sinirlar(tek_b), _sinirlar(tek_a)
    assert beklenen_b != beklenen_a, "ikizler aynı planı gerektiriyor; test ayırt edici değil"

    # Aynı çalışmada ikisi birlikte: adaylar birbirini ezmemeli (iki sıra da denenir)
    durumlar = [([b_sayfalar, a_sayfalar], [beklenen_b, beklenen_a]),
                ([a_sayfalar, b_sayfalar], [beklenen_a, beklenen_b])]
    for sayfa_listesi, beklenen in durumlar:
        docs = [_ikiz(ikiz_ad, sayfalar) for sayfalar in sayfa_listesi]
        ds.segment_all(docs, use_llm=True)
        sonuc = [_sinirlar(d) for d in docs]
        assert sonuc == beklenen, f"ikiz planları karıştı: {sonuc} != {beklenen}"


# --------------------------------------------------------------------------- #
# 8) Gömme yanıtı eksik gelirse güvenli dönüş (D7b)
# --------------------------------------------------------------------------- #

def test_eksik_gomme_yaniti_gommesiz_yola_duser(monkeypatch):
    """Model istenenden az vektör döndürürse IndexError değil, gömmesiz yol (aynı sınırlar)."""
    paket = paket_A()
    SahteOllama(monkeypatch, yeni_belge=True, gomme="yok")     # referans: gömme hiç yok
    referans = _calistir(paket, list(paket))

    # Eksik yanıt: istenen vektör sayısından 4 eksik döner (bazı sayfaların dilimi boş kalırdı)
    SahteOllama(monkeypatch, yeni_belge=True, gomme="var")
    monkeypatch.setattr(ollama_client, "embed",
                        lambda texts, **_k: [[1.0, 0.5]] * max(0, len(texts) - 4))

    # Doğrudan kontrol: eksik yanıt gömme SONUCU üretmez
    _, sayfalar = ds._doc_pages(_belge("X_uc_sayfa.pdf", ["a", "b", "c"]))
    assert ds._embed_page_groups([sayfalar], available=True) is None

    sonuc = _calistir(paket, list(paket))
    assert sonuc == referans, f"eksik gömme kararı değiştirdi: {sonuc}"
