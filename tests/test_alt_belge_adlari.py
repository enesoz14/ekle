"""Alt belge adları — yapay belgelerle uçtan uca adlandırma testleri.

Amaç: (a) yapay zekâ KAPALI iken kural tabanlı ad tür + tarih içersin, jenerik ad ("Belge",
"Metin", "Dosya") üretilmesin; (b) yapay zekâ AÇIK iken (Ollama MOCK) ad taraf + tarih + numara +
tür içersin ve metinde geçmeyen (uydurma) sözcük içeren model çıktısı reddedilsin.

Belge metinleri tamamen kodla uydurulmuştur (gerçek müvekkil verisi yok). Model çağrısı yapılmaz.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest

from src.ai_local import ollama_client, subdoc_namer
from src.ai_local.document_splitter import fold_text
from src.models.schemas import ClientDocument, DocumentSegment, FileType, PageText
from src.ui.controller import EkleController

# --------------------------------------------------------------------------- #
# Yapay belgeler (metin + cevap anahtarı)
# --------------------------------------------------------------------------- #

BELGELER: list[dict] = [
    {
        "ad": "fatura",
        "doc_type": "Fatura",
        "metin": (
            "Fatura No: RTA2026-118\n"
            "Düzenleme Tarihi: 11.03.2026\n"
            "Akdal Denizcilik A.Ş.\n"
            "Marmara Lojistik Ltd.\n"
            "Konu: navlun bedeli\n"
        ),
        "tarih": date(2026, 3, 11),
        "numara": "RTA2026-118",
        "taraflar": ["Akdal Denizcilik", "Marmara Lojistik"],
        "konu": "navlun bedeli",
    },
    {
        "ad": "dekont",
        "doc_type": "Dekont",
        "metin": (
            "Dekont No: DKT-90341\n"
            "04.01.2026\n"
            "Ziraat Bankası\n"
            "Ayşe Yılmaz\n"
            "Havale açıklaması: kira ödemesi\n"
        ),
        "tarih": date(2026, 1, 4),
        "numara": "DKT-90341",
        "taraflar": ["Ziraat Bankası", "Ayşe Yılmaz"],
        "konu": "kira ödemesi",
    },
    {
        "ad": "sozlesme",
        "doc_type": "Sözleşme",
        "metin": (
            "Sözleşme No: 2026/87\n"
            "01.02.2026\n"
            "Ege İnşaat A.Ş.\n"
            "Bodrum Turizm Ltd.\n"
            "Konu: tadilat işleri\n"
        ),
        "tarih": date(2026, 2, 1),
        "numara": "2026/87",
        "taraflar": ["Ege İnşaat", "Bodrum Turizm"],
        "konu": "tadilat işleri",
    },
    {
        "ad": "ihtarname",
        "doc_type": "İhtarname",
        "metin": (
            "Sayı: 2026/45\n"
            "18.04.2026\n"
            "Anadolu Sigorta A.Ş.\n"
            "Mehmet Kaya\n"
            "İşbu belge ile hasar tazminatı talep edilmektedir.\n"
        ),
        "tarih": date(2026, 4, 18),
        "numara": "2026/45",
        "taraflar": ["Anadolu Sigorta", "Mehmet Kaya"],
        "konu": "hasar tazminatı",
    },
    {
        "ad": "makbuz",
        "doc_type": "Makbuz",
        "metin": (
            "Makbuz No: MKB-771\n"
            "22.05.2026\n"
            "Selin Demir\n"
            "Dostlar Emlak\n"
            "Konu: depozito teslimi\n"
        ),
        "tarih": date(2026, 5, 22),
        "numara": "MKB-771",
        "taraflar": ["Selin Demir", "Dostlar Emlak"],
        "konu": "depozito teslimi",
    },
    {
        "ad": "eposta",
        "doc_type": "E-posta",
        "metin": (
            "Konu: kira artışı hakkında\n"
            "Gönderen: Cansu Aydın\n"
            "30.04.2026\n"
            "Yıldız Yapı Yönetimi\n"
            "Sayın ilgili, kira artışı hakkında bilgi veriyorum.\n"
        ),
        "tarih": date(2026, 4, 30),
        "numara": None,
        "taraflar": ["Cansu Aydın", "Yıldız Yapı Yönetimi"],
        "konu": "kira artışı",
    },
    {
        "ad": "teklif",
        "doc_type": "Teklif",
        "metin": (
            "Teklif No: TKF-2026-19\n"
            "09.09.2026\n"
            "Kayra Yazılım Ltd.\n"
            "Nova Market A.Ş.\n"
            "Konu: yazılım lisansı\n"
        ),
        "tarih": date(2026, 9, 9),
        "numara": "TKF-2026-19",
        "taraflar": ["Kayra Yazılım", "Nova Market"],
        "konu": "yazılım lisansı",
    },
    {
        "ad": "vekaletname",
        "doc_type": "Vekaletname",
        "metin": (
            "Vekaletname\n"
            "03.07.2026\n"
            "Fatma Şahin\n"
            "Nüfus Müdürlüğü\n"
            "Konu: taşınmaz satışı yetkisi\n"
        ),
        "tarih": date(2026, 7, 3),
        "numara": None,
        "taraflar": ["Fatma Şahin", "Nüfus Müdürlüğü"],
        "konu": "taşınmaz satışı",
    },
]

NUMARALI = [b for b in BELGELER if b["numara"]]
IDS = [b["ad"] for b in BELGELER]
NUMARALI_IDS = [b["ad"] for b in NUMARALI]

JENERIK = {"belge", "metin", "dosya", "evrak", "document", "file", "text"}


# --------------------------------------------------------------------------- #
# Yardımcılar
# --------------------------------------------------------------------------- #


class _SahteModel:
    """`ollama_client.generate_json` yerine geçen sahte model (çağrı sayacı + istenen yanıt)."""

    def __init__(self, yanit=None, hata: Exception | None = None) -> None:
        self.yanit = yanit
        self.hata = hata
        self.adet = 0

    def __call__(self, prompt: str, model: str = "", system=None, timeout=None):  # noqa: ANN001
        self.adet += 1
        if self.hata is not None:
            raise self.hata
        return self.yanit


@pytest.fixture()
def model(monkeypatch):
    """Sahte modeli kurar; `kur(yanit=..., hata=...)` ile yanıt seçilir."""
    def kur(yanit=None, hata: Exception | None = None) -> _SahteModel:
        s = _SahteModel(yanit=yanit, hata=hata)
        monkeypatch.setattr(subdoc_namer.ollama_client, "generate_json", s)
        return s
    return kur


def _s(metin: str) -> str:
    """Karşılaştırma için harf/rakam dışını at, Türkçe harfleri katla (büyük-küçük duyarsız)."""
    return re.sub(r"[^0-9a-zçğıöşü]", "", fold_text(metin or "").lower())


def _belge(b: dict) -> ClientDocument:
    """Yapay belge: tek sayfa metin + tek alt belge (tarih `detected_dates` ile verilir)."""
    doc = ClientDocument(
        path=Path(f"{b['ad']}.pdf"), original_name=f"{b['ad']}.pdf", file_type=FileType.PDF,
        sha256="0" * 64, size_bytes=1, page_count=1,
        pages=[PageText(page_index=0, text=b["metin"])],
    )
    doc.segments = [DocumentSegment(
        document_id=doc.id, source_file=doc.original_name, page_start=0, page_end=0,
        doc_type=b["doc_type"], detected_dates=[b["tarih"]], is_virtual=False,
    )]
    return doc


def _kural_adi(b: dict) -> str:
    """Arayüzün kullandığı kural tabanlı ad (denetleyiciden)."""
    ctl = EkleController(use_llm=False)
    doc = _belge(b)
    return ctl.segment_label(doc, doc.segments[0])


# --------------------------------------------------------------------------- #
# (a) Yapay zekâ KAPALI: kural tabanlı ad
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("belge", BELGELER, ids=IDS)
def test_kural_adi_tur_ve_tarih_icerir(belge):
    ad = _kural_adi(belge)
    assert _s(subdoc_namer.format_date(belge["tarih"])) in _s(ad), ad
    assert _s(belge["doc_type"]) in _s(ad), ad


@pytest.mark.parametrize("belge", BELGELER, ids=IDS)
def test_kural_adi_jenerik_degil(belge):
    ad = _kural_adi(belge)
    kelimeler = re.findall(r"[0-9a-zçğıöşü]+", _s(ad))
    assert kelimeler, ad
    assert not all(k in JENERIK for k in kelimeler), ad      # "Belge"/"Metin"/"Dosya" tek başına olmaz
    assert _s(ad) != _s(Path(belge["ad"]).stem), ad          # dosya adına geri düşülmemiş


@pytest.mark.parametrize("belge", NUMARALI, ids=NUMARALI_IDS)
def test_numara_cikarimi(belge):
    assert subdoc_namer.extract_doc_number(belge["metin"]) == belge["numara"]


@pytest.mark.parametrize("belge", BELGELER, ids=IDS)
def test_yz_kapali_ada_dokunulmaz_ve_model_cagrilmaz(model, belge):
    """`use_llm=False` iken ad kural adıdır; model hiç çağrılmaz."""
    m = model({"taraflar": [belge["taraflar"][0]], "konu": belge["konu"]})
    kural = _kural_adi(belge)
    ad = subdoc_namer.enrich_name(belge["doc_type"], belge["metin"], kural,
                                 date=belge["tarih"], use_llm=False)
    assert ad == kural
    assert m.adet == 0


# --------------------------------------------------------------------------- #
# (b) Yapay zekâ AÇIK (Ollama mock): zengin ad
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("belge", NUMARALI, ids=NUMARALI_IDS)
def test_yz_acik_ad_taraf_tarih_numara_tur_icerir(model, belge):
    model({"taraflar": [belge["taraflar"][0]], "konu": belge["konu"]})
    kural = _kural_adi(belge)
    ad = subdoc_namer.enrich_name(belge["doc_type"], belge["metin"], kural,
                                  date=belge["tarih"], use_llm=True)
    assert ad != kural
    assert _s(belge["taraflar"][0]) in _s(ad), ad                     # taraf
    assert _s(subdoc_namer.format_date(belge["tarih"])) in _s(ad), ad  # tarih
    assert belge["numara"] in ad, ad                                   # numara (koddan)
    assert "no'lu" in ad, ad
    assert _s(belge["doc_type"]) in _s(ad), ad                         # tür


@pytest.mark.parametrize("belge", BELGELER, ids=IDS)
def test_yz_acik_ad_jenerik_degil_ve_tarih_icerir(model, belge):
    model({"taraflar": [belge["taraflar"][0]], "konu": belge["konu"]})
    ad = subdoc_namer.enrich_name(belge["doc_type"], belge["metin"], _kural_adi(belge),
                                  date=belge["tarih"], use_llm=True)
    kelimeler = re.findall(r"[0-9a-zçğıöşü]+", _s(ad))
    assert not all(k in JENERIK for k in kelimeler), ad
    assert _s(subdoc_namer.format_date(belge["tarih"])) in _s(ad), ad


def test_yz_acik_ikinci_taraf_da_ada_yazilir(model):
    belge = BELGELER[1]                                  # dekont: Ziraat Bankası + Ayşe Yılmaz
    model({"taraflar": ["Ziraat Bankası", "Ayşe Yılmaz"], "konu": "kira ödemesi"})
    ad = subdoc_namer.enrich_name(belge["doc_type"], belge["metin"], _kural_adi(belge),
                                  date=belge["tarih"], use_llm=True)
    assert "Ziraat Bankası" in ad and "Ayşe Yılmaz" in ad, ad


def test_yz_acik_numarasiz_belgede_no_yazilmaz(model):
    belge = BELGELER[-1]                                 # vekaletname: numara yok
    model({"taraflar": ["Fatma Şahin"], "konu": "taşınmaz satışı"})
    ad = subdoc_namer.enrich_name(belge["doc_type"], belge["metin"], _kural_adi(belge),
                                  date=belge["tarih"], use_llm=True)
    assert "Fatma Şahin" in ad and "Vekaletname" in ad, ad
    assert "no'lu" not in ad, ad


def test_yz_acik_uydurma_taraf_reddedilir(model):
    """Metinde geçmeyen taraf önerisi (uydurma) tüm zenginleştirmeyi iptal eder."""
    belge = BELGELER[0]
    model({"taraflar": ["Sahte Denizcilik"], "konu": "navlun bedeli"})
    kural = _kural_adi(belge)
    ad = subdoc_namer.enrich_name(belge["doc_type"], belge["metin"], kural,
                                  date=belge["tarih"], use_llm=True)
    assert ad == kural
    assert "Sahte" not in ad


def test_yz_acik_uydurma_konu_reddedilir(model):
    belge = BELGELER[0]
    model({"taraflar": ["Akdal Denizcilik"], "konu": "navlun bedeli sigortası"})
    kural = _kural_adi(belge)
    ad = subdoc_namer.enrich_name(belge["doc_type"], belge["metin"], kural,
                                  date=belge["tarih"], use_llm=True)
    assert ad == kural                                   # "sigortası" metinde yok


def test_yz_acik_jenerik_oneri_reddedilir(model):
    """Metinde geçse bile 'Belge' gibi jenerik öneri kabul edilmez (ihtarname metninde geçer)."""
    belge = BELGELER[3]                                  # ihtarname: "... İşbu belge ile ..."
    model({"taraflar": ["Belge"], "konu": ""})
    kural = _kural_adi(belge)
    ad = subdoc_namer.enrich_name(belge["doc_type"], belge["metin"], kural,
                                  date=belge["tarih"], use_llm=True)
    assert ad == kural


def test_yz_acik_bos_yanit_kural_adi(model):
    belge = BELGELER[2]
    model({})
    kural = _kural_adi(belge)
    assert subdoc_namer.enrich_name(belge["doc_type"], belge["metin"], kural,
                                    date=belge["tarih"], use_llm=True) == kural


@pytest.mark.parametrize("hata", [
    RuntimeError("model yok"),
    ollama_client.OllamaUnavailableError("sunucu kapalı"),
], ids=["genel-hata", "ollama-yok"])
def test_yz_acik_model_hatasi_kural_adi(model, hata):
    belge = BELGELER[0]
    model(hata=hata)
    kural = _kural_adi(belge)
    assert subdoc_namer.enrich_name(belge["doc_type"], belge["metin"], kural,
                                    date=belge["tarih"], use_llm=True) == kural


def test_enrich_many_yz_kapali_ve_acik(model):
    """Toplu adlandırma: YZ kapalıyken model çağrılmaz, açıkken sıra korunur."""
    m = model({"taraflar": ["Akdal Denizcilik"], "konu": "navlun bedeli"})
    ogeler = [
        {"doc_type": b["doc_type"], "text": b["metin"], "rule_name": _kural_adi(b), "date": b["tarih"]}
        for b in BELGELER[:3]
    ]

    kapali = subdoc_namer.enrich_many(ogeler, use_llm=False)
    assert m.adet == 0
    assert kapali == [o["rule_name"] for o in ogeler]

    acik = subdoc_namer.enrich_many(ogeler, budget_seconds=60.0, use_llm=True)
    assert m.adet == 3
    assert len(acik) == 3
    assert acik[0] != kapali[0] and "Akdal Denizcilik" in acik[0]
    assert acik[1] == kapali[1]          # dekont metninde "Akdal Denizcilik" yok -> uydurma, kural adı
    assert acik[2] == kapali[2]
