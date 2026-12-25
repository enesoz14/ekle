"""Alt belge adı zenginleştirme testleri.

Ollama MOCK'lanır: gerçek model çağrısı yapılmaz. Kural tabanlı numara/tarih çıkarımı,
uydurma (grounding dışı) model çıktısının reddi, süre bütçesi ve denetleyici önbelleği sınanır.
"""

from __future__ import annotations

import logging
import time
from datetime import date
from pathlib import Path

import pytest

from src.ai_local import ollama_client, subdoc_namer
from src.ai_local.document_splitter import fold_text
from src.models.schemas import (
    ClientDocument, DocumentSegment, FileType, MatchingReport, MatchResult, MatchStatus, PageText,
    UnmatchedDocument,
)
from src.ui.controller import EkleController

KURAL = "15.01.2025 tarihli Fatura"


@pytest.fixture(autouse=True)
def _koruma_sifirla():
    ollama_client.baglanti_korumasi_sifirla()   # önceki testin reddedilen bağlantısı adlandırmayı etkilemesin
    yield
    ollama_client.baglanti_korumasi_sifirla()

# Zenginleştirme için tipik fatura metni (hem taraflar hem numara metinde geçer)
FATURA_METNI = (
    "Fatura No: FT250101-07\n"
    "Düzenleme Tarihi: 15.01.2025\n"
    "Akdal Denizcilik Ltd. Şti.\n"
    "Nordan Shipping Co.\n"
    "Nihai Fatura — navlun bedeli\n"
)


class _Sayac:
    """generate_json yerine geçen sahte model: çağrı sayısını tutar, istenen yanıtı döndürür."""

    def __init__(self, yanit=None, hata: Exception | None = None, gecikme: float = 0.0) -> None:
        self.yanit = yanit
        self.hata = hata
        self.gecikme = gecikme
        self.adet = 0
        self.istemler: list[str] = []

    def __call__(self, prompt: str, model: str = "", system=None, timeout=None):  # noqa: ANN001
        self.adet += 1
        self.istemler.append(prompt)
        if self.gecikme:
            time.sleep(self.gecikme)
        if self.hata is not None:
            raise self.hata
        return self.yanit


@pytest.fixture()
def model(monkeypatch):
    """Sahte modeli kurar ve sayaç nesnesini döndürür."""
    def kur(yanit=None, hata: Exception | None = None, gecikme: float = 0.0) -> _Sayac:
        s = _Sayac(yanit=yanit, hata=hata, gecikme=gecikme)
        monkeypatch.setattr(subdoc_namer.ollama_client, "generate_json", s)
        return s
    return kur


# --------------------------------------------------------------------------- #
# 1) Kural tabanlı numara çıkarımı
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("metin,beklenen", [
    ("Fatura No: FT250101-07", "FT250101-07"),
    ("Fatura Numarası: FTR-2024-118", "FTR-2024-118"),
    ("Esas No: 2023/456", "2023/456"),
    ("Invoice Number: INV-2024-77", "INV-2024-77"),
    ("B/L No: MEDU123456", "MEDU123456"),
    ("Sayı: 2024/1234", "2024/1234"),
])
def test_numara_cikarimi_bicimleri(metin, beklenen):
    assert subdoc_namer.extract_doc_number(metin) == beklenen


def test_numara_tarih_ile_karismaz():
    """'Fatura No: 12.04.2024' bir numara değil (tarih)."""
    assert subdoc_namer.extract_doc_number("Fatura No: 12.04.2024") == ""


# --------------------------------------------------------------------------- #
# 2) Grounding: uydurma sözcük içeren yanıtın TAMAMI atılır
# --------------------------------------------------------------------------- #


def test_uydurma_sozcuk_reddedilir(model):
    m = model({"taraflar": ["Akdal Denizcilik", "Nordan Shipping"], "konu": "Gizli Anlaşma"})
    ad = subdoc_namer.enrich_name("Fatura", FATURA_METNI, KURAL, date(2025, 1, 15))
    assert m.adet == 1
    assert ad == KURAL          # "gizli" metinde yok -> zenginleştirme tamamen atıldı
    assert "Gizli" not in ad


def test_uydurma_taraf_reddedilir(model):
    model({"taraflar": ["Deniz Ticaret Odası"], "konu": "navlun"})
    assert subdoc_namer.enrich_name("Fatura", FATURA_METNI, KURAL, date(2025, 1, 15)) == KURAL


# --------------------------------------------------------------------------- #
# 3) Geçerli model çıktısı birleşir: taraf(lar) + tarih + numara + tür
# --------------------------------------------------------------------------- #


def test_gecerli_cikti_birlesir(model):
    model({"taraflar": ["Akdal Denizcilik", "Nordan Shipping"], "konu": "Nihai Fatura"})
    ad = subdoc_namer.enrich_name("Fatura", FATURA_METNI, KURAL, date(2025, 1, 15))
    assert ad == ("Akdal Denizcilik – Nordan Shipping 15.01.2025 tarihli "
                  "FT250101-07 no'lu Nihai Fatura")


def test_numara_her_zaman_koddan_gelir(model):
    """Model numara/tarih uydursa bile ad koddan gelen numara ve tarihi taşır."""
    model({"taraflar": ["Akdal Denizcilik"], "konu": "navlun"})
    ad = subdoc_namer.enrich_name("Fatura", FATURA_METNI, KURAL, date(2025, 1, 15))
    assert "FT250101-07" in ad and "15.01.2025" in ad


# --------------------------------------------------------------------------- #
# 4) Model hatası / boş yanıt -> kural adı
# --------------------------------------------------------------------------- #


def test_model_hatasi_kural_adi_doner(model):
    m = model(hata=ollama_client.OllamaUnavailableError("ollama yok"))
    assert subdoc_namer.enrich_name("Fatura", FATURA_METNI, KURAL, date(2025, 1, 15)) == KURAL
    assert m.adet == 1


@pytest.mark.parametrize("yanit", [None, {}, {"taraflar": [], "konu": ""}, "bozuk yanıt", []])
def test_bos_yanit_kural_adi_doner(model, yanit):
    model(yanit)
    assert subdoc_namer.enrich_name("Fatura", FATURA_METNI, KURAL, date(2025, 1, 15)) == KURAL


def test_bos_metinde_model_cagrilmaz(model):
    m = model({"taraflar": ["Akdal Denizcilik"], "konu": "navlun"})
    assert subdoc_namer.enrich_name("Fatura", "   ", KURAL) == KURAL
    assert m.adet == 0


# --------------------------------------------------------------------------- #
# 5) Süre bütçesi
# --------------------------------------------------------------------------- #


def test_butce_dolunca_model_cagrilmaz(model):
    m = model({"taraflar": ["Akdal Denizcilik"], "konu": "navlun"})
    ogeler = [{"doc_type": "Fatura", "text": FATURA_METNI, "rule_name": f"kural {i}",
               "date": date(2025, 1, 15)} for i in range(3)]
    # Bütçe < LLM_TIMEOUT -> hiçbir çağrı yapılmaz
    assert subdoc_namer.enrich_many(ogeler, budget_seconds=1.0) == ["kural 0", "kural 1", "kural 2"]
    assert m.adet == 0


def test_butce_asilinca_kalanlar_kural_adi_alir(model, monkeypatch):
    monkeypatch.setattr(subdoc_namer, "LLM_TIMEOUT", 0.10)
    m = model({"taraflar": ["Akdal Denizcilik"], "konu": "navlun"}, gecikme=0.20)
    ogeler = [("Fatura", FATURA_METNI, f"kural {i}", date(2025, 1, 15)) for i in range(3)]
    adlar = subdoc_namer.enrich_many(ogeler, budget_seconds=0.25)
    assert len(adlar) == 3
    assert m.adet == 1                       # bütçe dolduktan sonra model çağrılmaz
    assert adlar[1:] == ["kural 1", "kural 2"]
    assert "FT250101-07" in adlar[0]


def test_use_llm_kapali_butce_harcanmaz(model):
    m = model({"taraflar": ["Akdal Denizcilik"], "konu": "navlun"})
    assert subdoc_namer.enrich_many([("Fatura", FATURA_METNI, KURAL, None)],
                                    budget_seconds=60.0, use_llm=False) == [KURAL]
    assert m.adet == 0


# --------------------------------------------------------------------------- #
# 6) Jenerik ad üretilmez
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("yanit", [
    {"taraflar": ["Belge"], "konu": "Dosya"},
    {"taraflar": ["Metin", "Evrak"], "konu": "Document"},
    {"taraflar": [], "konu": "belge"},
])
def test_jenerik_ad_yok(model, yanit):
    model(yanit)
    ad = subdoc_namer.enrich_name("Fatura", FATURA_METNI, KURAL, date(2025, 1, 15))
    assert ad == KURAL
    assert fold_text(ad) not in ("belge", "metin", "dosya")


# --------------------------------------------------------------------------- #
# 7) Uzunluk sınırı (~110 karakter)
# --------------------------------------------------------------------------- #


def test_ad_uzunlugu_sinirli(model):
    uzun_metin = (
        "Fatura No: FT250101-07\n"
        "Anadolu Deniz Taşımacılığı ve Ticaret Anonim Şirketi\n"
        "Marmara Lojistik Hizmetleri Limited Şirketi\n"
        "Nihai Fatura navlun bedeli\n"
    )
    model({"taraflar": ["Anadolu Deniz Taşımacılığı ve Ticaret Anonim Şirketi",
                        "Marmara Lojistik Hizmetleri Limited Şirketi"],
           "konu": "Nihai Fatura"})
    ad = subdoc_namer.enrich_name("Fatura", uzun_metin, KURAL, date(2025, 1, 15))
    assert subdoc_namer.MAX_NAME_LEN == 110
    assert 0 < len(ad) <= 110
    assert "FT250101-07" in ad          # numara kısaltma sırasında düşmez


# --------------------------------------------------------------------------- #
# 8) I/İ/ı/i duyarlılığı
# --------------------------------------------------------------------------- #


def test_turkce_buyuk_harf_uyumu(model):
    """Belgede BÜYÜK harfli Türkçe ad, model küçük/noktasız yazsa da eşleşir."""
    metin = "Fatura No: FT250101-07\nIŞIK DENİZCİLİK A.Ş.\nnavlun bedeli\n"
    model({"taraflar": ["Işık Denizcilik"], "konu": "navlun"})
    ad = subdoc_namer.enrich_name("Fatura", metin, KURAL, date(2025, 1, 15))
    assert ad != KURAL
    assert "Işık Denizcilik" in ad


def test_fold_text_i_varyantlari():
    assert fold_text("IŞIK") == fold_text("ışık") == fold_text("İŞİK") == fold_text("isik")
    assert fold_text("IŞIK") != fold_text("IŞIT")


def test_i_varyanti_uydurma_sozcuk_sayilmaz(model):
    """'İ' ile 'i' farkı grounding'i bozmaz; gerçek harf farkı bozar."""
    metin = "Fatura No: FT250101-07\nİSTANBUL LİMAN İŞLETMESİ\nnavlun bedeli\n"
    model({"taraflar": ["istanbul liman işletmesi"], "konu": "navlun"})
    assert subdoc_namer.enrich_name("Fatura", metin, KURAL, date(2025, 1, 15)) != KURAL

    model({"taraflar": ["İstanbul Limar İşletmesi"], "konu": "navlun"})
    assert subdoc_namer.enrich_name("Fatura", metin, KURAL, date(2025, 1, 15)) == KURAL


# --------------------------------------------------------------------------- #
# 9-10) Denetleyici: önbellek ve yapay zekâ kapalı davranışı
# --------------------------------------------------------------------------- #


def _belge(metinler: list[str], doc_type: str = "Fatura") -> ClientDocument:
    doc = ClientDocument(
        path=Path("faturalar.pdf"), original_name="faturalar.pdf", file_type=FileType.PDF,
        sha256="0" * 64, size_bytes=1, page_count=len(metinler),
        pages=[PageText(page_index=i, text=t) for i, t in enumerate(metinler)],
    )
    doc.segments = [DocumentSegment(document_id=doc.id, source_file=doc.original_name,
                                    page_start=0, page_end=len(metinler) - 1, doc_type=doc_type,
                                    is_virtual=False)]
    return doc


def test_denetleyici_onbellek_bosken_kural_adi_ve_model_cagrilmaz(model):
    """2.1c: `segment_label_ai` YALNIZ önbelleğe bakar; arayüz iş parçacığı model çağırmaz."""
    m = model({"taraflar": ["Akdal Denizcilik"], "konu": "navlun"})
    ctl = EkleController(use_llm=True)
    doc = _belge([FATURA_METNI, "ikinci sayfa"])
    seg = doc.segments[0]

    ilk = ctl.segment_label_ai(doc, seg)
    ikinci = ctl.segment_label_ai(doc, seg)

    assert m.adet == 0                                  # önbellek boş: model çağrılmadı
    assert ilk == ikinci == ctl.segment_label(doc, seg)  # kural adı döner
    assert isinstance(getattr(ctl, "_label_ai_cache"), dict)
    assert (doc.id, seg.id) not in ctl._label_ai_cache   # okuma önbelleği doldurmaz


def test_precompute_labels_sonrasi_zenginlestirilmis_ad(model):
    """`precompute_labels` adları hesaplayıp önbelleğe yazar; sonrasında arayüz zengin adı okur."""
    m = model({"taraflar": ["Akdal Denizcilik"], "konu": "navlun"})
    ctl = EkleController(use_llm=True)
    doc = _belge([FATURA_METNI, "ikinci sayfa"])
    ctl.documents.append(doc)
    seg = doc.segments[0]
    kural = ctl.segment_label(doc, seg)

    assert ctl.precompute_labels() == 1        # 1 alt belge hesaplandı
    ad = ctl.segment_label_ai(doc, seg)
    assert m.adet == 1
    assert ad != kural and "FT250101-07" in ad  # numara koddan gelir, uydurulmaz
    assert ctl._label_ai_cache[(doc.id, seg.id)] == ad
    # ikinci kez hesaplama: önbellekteki alt belge için model YENİDEN çağrılmaz
    assert ctl.precompute_labels() == 0
    assert m.adet == 1


def test_precompute_labels_hatali_model_akisi_bozmaz(model):
    """Model hata verirse adlar kural tabanlıya düşer, sayaç yine döner, istisna yükselmez."""
    m = model(hata=RuntimeError("model yok"))
    ctl = EkleController(use_llm=True)
    doc = _belge([FATURA_METNI])
    ctl.documents.append(doc)
    seg = doc.segments[0]

    assert ctl.precompute_labels() == 1
    assert m.adet == 1
    assert ctl.segment_label_ai(doc, seg) == ctl.segment_label(doc, seg)


def test_precompute_labels_butce_dolunca_kalanlar_kural_adi(model):
    """Bütçe dolunca kalan alt belgeler kural adıyla önbelleğe yazılır (model çağrılmaz)."""
    m = model({"taraflar": ["Akdal Denizcilik"], "konu": "navlun"}, gecikme=0.15)
    ctl = EkleController(use_llm=True)
    doc = _belge([FATURA_METNI, "ikinci sayfa", "üçüncü sayfa"])
    doc.segments = [DocumentSegment(document_id=doc.id, source_file=doc.original_name,
                                    page_start=i, page_end=i, doc_type="Fatura", is_virtual=True)
                    for i in range(3)]
    ctl.documents.append(doc)
    kurallar = [ctl.segment_label(doc, s) for s in doc.segments]

    # bütçe ≈ bir çağrı: ilk parça hesaplanır, bütçe dolunca sonrakiler kural adıyla kalır
    assert ctl.precompute_labels(budget_seconds=subdoc_namer.LLM_TIMEOUT + 0.2) == 3
    adlar = [ctl.segment_label_ai(doc, s) for s in doc.segments]
    assert m.adet >= 1                       # en az bir parça modelden geçti
    assert adlar[0] != kurallar[0]           # ilk parça zenginleştirildi
    assert adlar[-1] == kurallar[-1]         # bütçe doldu: kural adı korunur


def test_denetleyici_yapay_zeka_kapali(model):
    m = model({"taraflar": ["Akdal Denizcilik"], "konu": "navlun"})
    ctl = EkleController(use_llm=False)
    doc = _belge([FATURA_METNI])
    ctl.documents.append(doc)
    seg = doc.segments[0]
    assert ctl.precompute_labels() == 0                      # yapay zekâ kapalı: hesap yok
    assert ctl.segment_label_ai(doc, seg) == ctl.segment_label(doc, seg)
    assert m.adet == 0


def test_cekmecde_alt_belge_adlari_onbellekten_gelir(model):
    """Çekmece/eşleşme listesi alt belge adını `segment_label_ai` ile gösterir (2.1c/3)."""
    model({"taraflar": ["Akdal Denizcilik"], "konu": "navlun"})
    ctl = EkleController(use_llm=True)
    doc = _belge([FATURA_METNI, "ikinci sayfa"])
    sekiz = DocumentSegment(document_id=doc.id, source_file=doc.original_name,
                            page_start=0, page_end=0, doc_type="Fatura", is_virtual=True)
    doc.segments = [sekiz, DocumentSegment(document_id=doc.id, source_file=doc.original_name,
                                           page_start=1, page_end=1, doc_type="Dekont", is_virtual=True)]
    ctl.documents.append(doc)
    ctl.matching = MatchingReport(unmatched_documents=[
        UnmatchedDocument(document_id=doc.id, segment_id=None, filename=doc.original_name,
                          page_range=(1, 2))])

    once = [p["label"] for p in ctl.drawer_entries()[0]["parts"]]
    assert once[0] == ctl.segment_label(doc, sekiz)   # önbellek boş: kural adı
    ctl.precompute_labels()
    sonra = [p["label"] for p in ctl.drawer_entries()[0]["parts"]]
    assert sonra[0] == ctl.segment_label_ai(doc, sekiz) != once[0]


# --------------------------------------------------------------------------- #
# 7) Zaman aşımı: tek uyarı + art arda 2 zaman aşımında modelin durdurulması (D7c)
# --------------------------------------------------------------------------- #


class _SahteTimeout(TimeoutError):
    """requests.Timeout yerine geçen en küçük sınıf (alt neden zinciri için)."""


def _zaman_asimi_hatasi() -> ollama_client.OllamaUnavailableError:
    """ollama_client'ın ürettiği biçimde zaman aşımı hatası (``raise ... from`` ile alt nedenli)."""
    try:
        raise _SahteTimeout("read timed out")
    except _SahteTimeout as neden:
        try:
            raise ollama_client.OllamaUnavailableError("Ollama'ya bağlanılamadı: read timed out") from neden
        except ollama_client.OllamaUnavailableError as hata:
            return hata


class _Sirayla:
    """Sırayla yanıt/hata döndüren sahte model (zaman aşımı sayacını sınamak için)."""

    def __init__(self, yanitlar: list) -> None:
        self.yanitlar = list(yanitlar)
        self.adet = 0

    def __call__(self, prompt: str, model: str = "", system=None, timeout=None):  # noqa: ANN001
        sira = min(self.adet, len(self.yanitlar) - 1)
        self.adet += 1
        yanit = self.yanitlar[sira]
        if isinstance(yanit, Exception):
            raise yanit
        return yanit


def _uyarilar(caplog) -> list[str]:  # noqa: ANN001
    return [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]


def test_art_arda_iki_zaman_asiminda_model_durur(model, caplog):
    """İki ardışık zaman aşımından sonra kalan belgeler için model çağrılmaz; tek uyarı yazılır."""
    caplog.set_level(logging.WARNING, logger="src.ai_local.subdoc_namer")
    m = model(hata=_zaman_asimi_hatasi())
    ogeler = [("Fatura", FATURA_METNI, f"kural {i}", date(2025, 1, 15)) for i in range(4)]
    adlar = subdoc_namer.enrich_many(ogeler, budget_seconds=60.0)
    assert m.adet == 2                                  # 3. ve 4. belgede model çağrılmadı
    assert adlar == [f"kural {i}" for i in range(4)]     # kural adı korunur
    uyarilar = _uyarilar(caplog)
    assert len(uyarilar) == 1                            # iş sonunda TEK uyarı
    assert "2 model çağrısı zaman aşımına uğradı" in uyarilar[0]
    assert "2 belge model çağrılmadan kural tabanlı adlandırıldı" in uyarilar[0]


def test_zaman_asimi_sayaci_basarida_sifirlanir(monkeypatch, caplog):
    """Başarılı çağrı ardışıklığı sıfırlar: zaman aşımı, başarı, iki zaman aşımı -> 4 çağrı."""
    caplog.set_level(logging.WARNING, logger="src.ai_local.subdoc_namer")
    s = _Sirayla([_zaman_asimi_hatasi(), {"taraflar": ["Akdal Denizcilik"], "konu": "navlun"},
                  _zaman_asimi_hatasi(), _zaman_asimi_hatasi()])
    monkeypatch.setattr(subdoc_namer.ollama_client, "generate_json", s)
    ogeler = [("Fatura", FATURA_METNI, f"kural {i}", date(2025, 1, 15)) for i in range(4)]
    adlar = subdoc_namer.enrich_many(ogeler, budget_seconds=60.0)
    assert s.adet == 4                                   # hiçbir belge model çağrısından düşmedi
    assert adlar[1] != "kural 1" and "FT250101-07" in adlar[1]   # aradaki başarılı çağrı zenginleştirdi
    assert adlar[0] == "kural 0" and adlar[2:] == ["kural 2", "kural 3"]
    uyarilar = _uyarilar(caplog)
    assert len(uyarilar) == 1
    assert "3 model çağrısı zaman aşımına uğradı" in uyarilar[0]
    assert "model çağrılmadan" not in uyarilar[0]        # kalan belge yoktu: durdurma raporlanmaz


# --------------------------------------------------------------------------- #
# 8) Ad önbelleğinin geçersizleştirilmesi (D7d)
# --------------------------------------------------------------------------- #


def test_yeniden_indeksleme_ad_onbellegini_sifirlar(model, monkeypatch, tmp_path):
    """`index_and_match` başında önbellek boşaltılır, indeksleme sonrası adlar yeniden hesaplanır (D7d)."""
    from src.ui import controller as controller_mod

    m = model({"taraflar": ["Akdal Denizcilik"], "konu": "navlun"})
    ctl = EkleController(use_llm=True)
    ctl.output_dir = tmp_path / "cikti"          # work_dir için gerekli (çıktı yazılmıyor)
    doc = _belge([FATURA_METNI, "ikinci sayfa"])
    seg = doc.segments[0]
    ctl.documents.append(doc)

    assert ctl.precompute_labels() == 1
    assert ctl._label_ai_cache[(doc.id, seg.id)]                 # önbellek dolu
    ctl._label_ai_cache[("eski-belge", "eski-parca")] = "eski ad"
    assert m.adet == 1

    # yeniden indeksleme akışı taklit edilir: aynı yapay belge baştan okunur
    monkeypatch.setattr(controller_mod.pipeline, "index_client_folder", lambda *a, **k: [doc])
    monkeypatch.setattr(controller_mod.pipeline, "segment_all", lambda docs, **k: docs)
    monkeypatch.setattr(controller_mod.pipeline, "match_step",
                        lambda *a, **k: MatchingReport(threshold=60.0))
    monkeypatch.setattr(controller_mod, "find_unsupported_files", lambda *a, **k: [])
    monkeypatch.setattr(controller_mod, "find_duplicate_groups", lambda docs: [])

    ctl.index_and_match()

    assert ("eski-belge", "eski-parca") not in ctl._label_ai_cache   # eski önbellek gitti
    assert (doc.id, seg.id) in ctl._label_ai_cache                   # yeni adlar hesaplandı
    assert m.adet == 2                                              # model yeniden çağrıldı


def test_yerine_belge_sec_ilgili_belgelerin_ad_onbellegini_siler(model):
    """Özel sayfa aralığıyla yeni sanal parça üretilince değişen belgelerin ad önbelleği silinir (D7d)."""
    model({"taraflar": ["Akdal Denizcilik"], "konu": "navlun"})
    ctl = EkleController(use_llm=True)
    eski = _belge([FATURA_METNI, "ikinci sayfa"])
    yeni = _belge([FATURA_METNI, "üçüncü sayfa"], doc_type="Dekont")
    ctl.documents += [eski, yeni]
    match = MatchResult(annex_number=1, document_id=eski.id, segment_id=eski.segments[0].id,
                        confidence=100.0, status=MatchStatus.MANUAL, order_in_annex=1,
                        rationale="Elle seçim (test)")
    ctl.matching = MatchingReport(matches=[match], threshold=60.0)
    ctl._label_ai_cache = {
        (eski.id, eski.segments[0].id): "eski zengin ad",
        (yeni.id, yeni.segments[0].id): "yeni zengin ad",
        ("baska-belge", "parca"): "dokunulmayan ad",
    }

    yeni_eslesme = ctl.replace_match(match.id, yeni.id, page_range=(1, 1))

    # yeni sanal parça üretildi ve önbelleğinde adı YOK (kural adına düşer)
    assert yeni_eslesme.segment_id is not None
    assert yeni_eslesme.segment_id != yeni.segments[0].id
    assert ctl.segment_label_ai(yeni, next(s for s in yeni.segments if s.id == yeni_eslesme.segment_id)) \
        == ctl.segment_label(yeni, next(s for s in yeni.segments if s.id == yeni_eslesme.segment_id))
    kalan_belgeler = {k[0] for k in ctl._label_ai_cache}
    assert eski.id not in kalan_belgeler and yeni.id not in kalan_belgeler   # değişen belgeler temizlendi
    assert "baska-belge" in kalan_belgeler                                   # ilgisiz belgenin adı korunur


# --------------------------------------------------------------------------- #
# 9) D15 — donanıma göre zaman aşımı/bütçe, yıl ≠ numara, jenerik ad tanımı
# --------------------------------------------------------------------------- #


def _donanim(monkeypatch, ekran_karti: bool | None = None, hata: Exception | None = None) -> None:
    """Donanım profilini sahte: ekran kartı sınıfı / işlemci sınıfı ya da okunamaz (hata)."""
    from src import sysinfo

    subdoc_namer._d15_onbellegi_temizle()   # D19: donanım önbelleği testler arasında taşınmasın

    if hata is not None:
        def _patla(refresh: bool = False):  # noqa: ANN001
            raise hata
        monkeypatch.setattr(sysinfo, "hardware_profile", _patla)
    else:
        monkeypatch.setattr(sysinfo, "hardware_profile", lambda refresh=False: object())
    monkeypatch.setattr(sysinfo, "is_gpu_class", lambda info: bool(ekran_karti))


def test_zaman_asimi_donanima_gore(monkeypatch):
    """Ekran kartı sınıfında çağrı ≤ 5 sn, işlemcide ≤ 20 sn (D15)."""
    _donanim(monkeypatch, ekran_karti=True)
    assert subdoc_namer.varsayilan_zaman_asimi() == 5.0
    _donanim(monkeypatch, ekran_karti=False)
    assert subdoc_namer.varsayilan_zaman_asimi() == 20.0
    # açık argüman donanımı okumaz
    assert subdoc_namer.varsayilan_zaman_asimi(gpu=True) == 5.0
    assert subdoc_namer.varsayilan_zaman_asimi(gpu=False) == 20.0
    # modül sabiti import anında donanıma göre sabitlenir
    assert subdoc_namer.LLM_TIMEOUT in (subdoc_namer.LLM_TIMEOUT_GPU, subdoc_namer.LLM_TIMEOUT_CPU)


def test_butce_donanima_gore(monkeypatch):
    """Toplu adlandırma toplam bütçesi: ekran kartı 60 sn, işlemci 180 sn (D15)."""
    _donanim(monkeypatch, ekran_karti=True)
    assert subdoc_namer.varsayilan_butce() == 60.0
    _donanim(monkeypatch, ekran_karti=False)
    assert subdoc_namer.varsayilan_butce() == 180.0
    assert subdoc_namer.varsayilan_butce(gpu=True) == 60.0
    assert subdoc_namer.varsayilan_butce(gpu=False) == 180.0
    assert subdoc_namer.ENRICH_BUDGET in (subdoc_namer.ENRICH_BUDGET_GPU, subdoc_namer.ENRICH_BUDGET_CPU)


def test_donanim_okunamazsa_islemci_varsayimi(monkeypatch):
    """Donanım bilgisi alınamazsa güvenli taraf: 20 sn çağrı, 180 sn bütçe (istisna yok)."""
    _donanim(monkeypatch, hata=RuntimeError("WMI yok"))
    assert subdoc_namer._donanim_ekran_karti() is False
    assert subdoc_namer.varsayilan_zaman_asimi() == subdoc_namer.LLM_TIMEOUT_CPU
    assert subdoc_namer.varsayilan_butce() == subdoc_namer.ENRICH_BUDGET_CPU


def test_enrich_many_varsayilan_butce_modul_sabitinden(model, monkeypatch):
    """`budget_seconds` verilmezse bütçe ``ENRICH_BUDGET`` sabitinden gelir (donanıma göre)."""
    m = model({"taraflar": ["Akdal Denizcilik"], "konu": "navlun"})
    ogeler = [("Fatura", FATURA_METNI, f"kural {i}", date(2025, 1, 15)) for i in range(2)]
    monkeypatch.setattr(subdoc_namer, "LLM_TIMEOUT", 0.10)
    monkeypatch.setattr(subdoc_namer, "ENRICH_BUDGET", 0.05)   # bütçe çağrı sınırından küçük
    assert subdoc_namer.enrich_many(ogeler) == ["kural 0", "kural 1"]
    assert m.adet == 0
    monkeypatch.setattr(subdoc_namer, "ENRICH_BUDGET", subdoc_namer.ENRICH_BUDGET_CPU)
    adlar = subdoc_namer.enrich_many(ogeler)
    assert m.adet == 2                                   # varsayılan bütçe artık yeterli
    assert all("FT250101-07" in ad for ad in adlar)


def test_tek_basina_yil_numara_sayilmaz():
    """'Sayı: 2010' bir yıl; '2010 no'lu' hatası üretilmez (D15)."""
    assert subdoc_namer.extract_doc_number("Sayı: 2010\n15.01.2025\nEge İnşaat A.Ş.") == ""
    assert subdoc_namer.extract_doc_number("No: 2024") == ""
    assert subdoc_namer.extract_doc_number("Belge No: 1999") == ""
    # gerçek numara varsa yıl adaya dönüşmez, numara bulunur
    assert subdoc_namer.extract_doc_number("Sayı: 2019\nFatura No: FT250101-07") == "FT250101-07"


def test_tarih_parcasi_numara_sayilmaz():
    """Tarih parçası ('12.04') numara değil; yıl + sıra numarası ('2024/1234') numaradır (D15)."""
    assert subdoc_namer.extract_doc_number("Sayı: 12.04") == ""
    assert subdoc_namer.extract_doc_number("Sayı: 31.12") == ""
    assert subdoc_namer.extract_doc_number("Sayı: 2024/1234") == "2024/1234"
    assert subdoc_namer.extract_doc_number("Esas No: 2026/87") == "2026/87"


_TUR_SOZCUKLERI = ("fatura", "sozlesme", "vekaletname", "dekont", "ihtarname", "dilekce", "makbuz",
                   "konsimento", "invoice", "tutanak", "karar", "police", "protokol", "teminat mektubu")


def _jenerik_mi(ad: str) -> bool:
    """D15 jenerik ad tanımı: TÜR içermeyen adlar jeneriktir ("Belge", "Sayfa 3–5", "… tarihli belge").

    Tarih tek başına adı anlamlı kılmaz; kural tabanlı "tür + tarih" adları jenerik DEĞİLDİR.
    """
    kucuk = fold_text(ad)
    return not any(t in kucuk for t in _TUR_SOZCUKLERI)


def test_jenerik_ad_tanimi():
    """Türsüz adlar jenerik; tür içeren (ister tarihli ister tarihsiz) adlar değil (D15)."""
    assert _jenerik_mi("Belge")
    assert _jenerik_mi("Sayfa 3–5")
    assert _jenerik_mi("15.01.2025 tarihli belge")      # tür yok
    assert not _jenerik_mi("Fatura")
    assert not _jenerik_mi("15.01.2025 tarihli Fatura")  # tür + tarih
    assert not _jenerik_mi("Ege İnşaat 01.02.2026 tarihli 2026/87 no'lu Sözleşme")


def test_kural_tabanli_adlar_jenerik_degil():
    """Kural tabanlı ad ("tür + tarih") jenerik tanımına düşmez (D15)."""
    for tur in ("Fatura", "Sözleşme", "İhtarname"):
        ad = subdoc_namer._build(["Ege İnşaat"], date(2026, 2, 1), "2026/87", "", tur)
        assert fold_text(tur) in fold_text(ad) and "01.02.2026" in ad, ad
        assert not _jenerik_mi(ad), ad


# --------------------------------------------------------------------------- #
# 10) D19 — donanım sorgusu tembel (import anında nvidia-smi/WMI çalışmaz)
# --------------------------------------------------------------------------- #


def test_import_donanim_sorgusu_calismaz(monkeypatch):
    """D19: modülün içe aktarılması/yeniden yüklenmesi donanım sorgusu çalıştırmaz; değer ilk erişimde hesaplanır."""
    import importlib

    from src import sysinfo

    sayac = {"adet": 0}

    def _profil(refresh: bool = False):  # noqa: ANN001
        sayac["adet"] += 1
        return object()

    monkeypatch.setattr(sysinfo, "hardware_profile", _profil)
    monkeypatch.setattr(sysinfo, "is_gpu_class", lambda info: True)
    subdoc_namer._d15_onbellegi_temizle()
    importlib.reload(subdoc_namer)                       # import anı: donanım okunmamalı
    assert sayac["adet"] == 0
    subdoc_namer._d15_onbellegi_temizle()                # reload sonrası kalıntı değer olmasın
    assert subdoc_namer.LLM_TIMEOUT == subdoc_namer.LLM_TIMEOUT_GPU
    assert sayac["adet"] == 1                            # ilk kullanımda bir kez okunur
    assert subdoc_namer.ENRICH_BUDGET == subdoc_namer.ENRICH_BUDGET_GPU
    assert sayac["adet"] == 1                            # ikinci erişim önbellekten
    subdoc_namer._d15_onbellegi_temizle()


def test_donanim_sorgusu_ilk_kullanimda_bir_kez(monkeypatch):
    """D19: donanım profili süreçte bir kez ölçülür; zaman aşımı ve bütçe aynı ölçümü paylaşır."""
    from src import sysinfo

    sayac = {"adet": 0}

    def _profil(refresh: bool = False):  # noqa: ANN001
        sayac["adet"] += 1
        return object()

    monkeypatch.setattr(sysinfo, "hardware_profile", _profil)
    monkeypatch.setattr(sysinfo, "is_gpu_class", lambda info: False)
    subdoc_namer._d15_onbellegi_temizle()
    assert sayac["adet"] == 0
    assert subdoc_namer._d15_deger("LLM_TIMEOUT") == subdoc_namer.LLM_TIMEOUT_CPU
    assert sayac["adet"] == 1
    assert subdoc_namer._d15_deger("LLM_TIMEOUT") == subdoc_namer.LLM_TIMEOUT_CPU
    assert subdoc_namer._d15_deger("ENRICH_BUDGET") == subdoc_namer.ENRICH_BUDGET_CPU
    assert sayac["adet"] == 1                            # önbellek: ikinci kez okunmadı
    subdoc_namer._d15_onbellegi_temizle()
    assert subdoc_namer._d15_deger("LLM_TIMEOUT") == subdoc_namer.LLM_TIMEOUT_CPU
    assert sayac["adet"] == 2                            # temizlikten sonra yeniden bir kez
    subdoc_namer._d15_onbellegi_temizle()
