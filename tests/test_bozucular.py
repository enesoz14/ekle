"""Dosya türleri yapay senaryosunun birim testi — Ollama/Tesseract gerekmez.

Senaryo ve cevap anahtarı: scripts/sentetik/bozucular.py (``uret_dosya_turleri``).
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.sentetik import bozucular as bz  # noqa: E402
from src.ai_local import document_splitter as ds  # noqa: E402
from src.ai_local import ollama_client, subdoc_namer  # noqa: E402
from src.models.schemas import FileType  # noqa: E402
from src.parsers.client_folder_indexer import DUZ_METIN_NOTU, index_client_folder  # noqa: E402

TUR_ESLEME = {
    "pdf": FileType.PDF, "docx": FileType.DOCX, "udf": FileType.UDF, "image": FileType.IMAGE,
    "eml": FileType.EML, "msg": FileType.MSG, "zip": FileType.ZIP,
}


@pytest.fixture(scope="module")
def senaryo(tmp_path_factory):
    kok = tmp_path_factory.mktemp("bozucular_2_1")
    anahtar = bz.uret_dosya_turleri(kok, seed=7)
    docs = index_client_folder(kok / anahtar["klasor"], kok / "is", ocr=False)
    return anahtar, docs, kok


def _by_name(docs):
    return {d.original_name: d for d in docs}


def test_anahtar_uretimle_yazilir(senaryo):
    anahtar, _, kok = senaryo
    yol = kok / bz.ANAHTAR_DOSYASI
    assert yol.exists()
    assert json.loads(yol.read_text(encoding="utf-8"))["belgeler"] == anahtar["belgeler"]
    assert {b["tur"] for b in anahtar["belgeler"]} >= {"pdf", "docx", "udf", "image", "eml", "msg", "zip"}


def test_her_tur_ve_cocuk_belge_indekslenir(senaryo):
    anahtar, docs, _ = senaryo
    by = _by_name(docs)
    beklenen_adlar = {b["ad"] for b in anahtar["belgeler"]}
    assert beklenen_adlar - set(by) == set(), "indekslenmeyen tür var"
    for b in anahtar["belgeler"]:
        assert by[b["ad"]].file_type == TUR_ESLEME[b["tur"]], b["ad"]
        assert by[b["ad"]].sha256, b["ad"]


def test_sayfa_sayilari_dogru(senaryo):
    anahtar, docs, _ = senaryo
    by = _by_name(docs)
    for b in anahtar["belgeler"]:
        if b.get("beklenen") == "hata":
            continue
        doc = by[b["ad"]]
        # Testlerde Word dönüşümü kapalı (conftest): docx düz metne düşer ve yalnız bu notu taşır.
        beklenen = [DUZ_METIN_NOTU] if doc.file_type == FileType.DOCX else []
        assert doc.errors == beklenen, f"{b['ad']}: {doc.errors}"
        if b["sayfa"] is not None:
            assert doc.page_count == b["sayfa"], f"{b['ad']}: {doc.page_count} != {b['sayfa']}"
        else:  # docx/udf/eml -> metinden PDF'e çevrilir; en az bir sayfa
            assert doc.page_count >= 1, b["ad"]


def test_metin_ipuclari_bulunur(senaryo):
    anahtar, docs, _ = senaryo
    by = _by_name(docs)
    for b in anahtar["belgeler"]:
        if not b.get("ipucu"):
            continue
        metin = "\n".join(p.text for p in by[b["ad"]].pages)
        assert b["ipucu"].replace("İ", "i").lower() in metin.replace("İ", "i").lower(), b["ad"]


def test_zip_ve_eml_cocuklari_ust_belgeye_bagli(senaryo):
    anahtar, docs, _ = senaryo
    by = _by_name(docs)
    for b in anahtar["belgeler"]:
        if not b["ust"]:
            continue
        assert by[b["ad"]].parent_id == by[b["ust"]].id, b["ad"]
    assert anahtar["klasor"] and by["eposta.eml"].page_count >= 1


def test_eml_konu_ve_govde_metni_pdfte(senaryo):
    _, docs, _ = senaryo
    eml = _by_name(docs)["eposta.eml"]
    metin = "\n".join(p.text for p in eml.pages)
    assert "Kira ödemesi" in metin and "yapay.gonderen@ornek.test" in metin
    assert eml.language == "tr"


def test_ic_ice_klasor_ust_duzeyde_bulunur(senaryo):
    _, docs, _ = senaryo
    v = _by_name(docs)["vekaletname.pdf"]
    assert v.parent_id is None
    assert v.page_count == 1
    assert "VEKALETNAME" in v.pages[0].text


def test_bozuk_msg_cokmeden_uyari_verir(senaryo):
    _, docs, _ = senaryo
    m = _by_name(docs)["bozuk_mesaj.msg"]
    assert m.file_type == FileType.MSG
    assert m.errors and m.page_count == 0


# --------------------------------------------------------------------------- #
# 2.4 — OCR senaryosu (Tesseract yoksa atlanır)
# --------------------------------------------------------------------------- #

_TR_HARF = str.maketrans({"İ": "I", "ı": "I", "Ş": "S", "ş": "S", "Ğ": "G", "ğ": "G",
                          "Ü": "U", "ü": "U", "Ö": "O", "ö": "O", "Ç": "C", "ç": "C"})


def _sadelestir(metin: str) -> str:
    """Türkçe karakterleri ve büyük/küçük farkını eleyerek OCR karşılaştırmasına hazırlar."""
    return metin.translate(_TR_HARF).upper()


@pytest.fixture(scope="module")
def ocr_senaryo(tmp_path_factory):
    from src.parsers.client_folder_indexer import tesseract_available

    if not tesseract_available():
        pytest.skip("Tesseract kurulu değil (OCR senaryosu atlandı)")
    kok = tmp_path_factory.mktemp("bozucular_2_4")
    anahtar = bz.uret_ocr(kok, seed=11)
    docs = index_client_folder(kok / anahtar["klasor"], kok / "is", ocr=True)
    return anahtar, docs, kok


def test_ocr_anahtari_yazilir(ocr_senaryo):
    anahtar, _, kok = ocr_senaryo
    yol = kok / bz.ANAHTAR_DOSYASI
    assert yol.exists()
    assert json.loads(yol.read_text(encoding="utf-8"))["belgeler"] == anahtar["belgeler"]
    assert {b["aciklama"] for b in anahtar["belgeler"]} == {"dusuk cozunurluk", "perspektif_foto", "damgali_imzali"}


def test_ocr_gorselleri_indekslenir(ocr_senaryo):
    anahtar, docs, _ = ocr_senaryo
    by = _by_name(docs)
    assert {b["ad"] for b in anahtar["belgeler"]} <= set(by)
    for b in anahtar["belgeler"]:
        doc = by[b["ad"]]
        assert doc.file_type == FileType.IMAGE, b["ad"]
        # Testlerde Word dönüşümü kapalı (conftest): docx düz metne düşer ve yalnız bu notu taşır.
        beklenen = [DUZ_METIN_NOTU] if doc.file_type == FileType.DOCX else []
        assert doc.errors == beklenen, f"{b['ad']}: {doc.errors}"
        assert doc.page_count == b["sayfa"], b["ad"]


def test_ocr_uygulanir_ve_guven_verilir(ocr_senaryo):
    _, docs, _ = ocr_senaryo
    for doc in docs:
        for sayfa in doc.pages:
            assert sayfa.ocr_applied, doc.original_name
            assert sayfa.ocr_confidence is None or 0 <= sayfa.ocr_confidence <= 100
            assert len(sayfa.text.strip()) >= 20, f"{doc.original_name}: OCR metni çok kısa"


def test_ocr_beklenen_kelimeleri_bulur(ocr_senaryo):
    anahtar, docs, _ = ocr_senaryo
    by = _by_name(docs)
    eksik: list[str] = []
    for b in anahtar["belgeler"]:
        metin = _sadelestir("\n".join(p.text for p in by[b["ad"]].pages))
        for kelime in b["beklenen_kelimeler"]:
            if _sadelestir(kelime) not in metin:
                eksik.append(f"{b['ad']}->{kelime}")
    assert not eksik, "OCR beklenen kelimeleri bulamadı: " + ", ".join(eksik)


# --------------------------------------------------------------------------- #
# 2.3a — ters/yan taranmış sayfalar (uret_ters_tarama)
# --------------------------------------------------------------------------- #


@pytest.fixture(scope="module")
def ters_tarama_senaryo(tmp_path_factory):
    from src.parsers.client_folder_indexer import tesseract_available

    if not tesseract_available():
        pytest.skip("Tesseract kurulu değil (ters tarama senaryosu atlandı)")
    kok = tmp_path_factory.mktemp("bozucular_2_3a")
    anahtar = bz.uret_ters_tarama(kok, seed=29)
    docs = index_client_folder(kok / anahtar["klasor"], kok / "is", ocr=True)
    return anahtar, docs, kok


def test_ters_tarama_anahtari_tutarlidir(ters_tarama_senaryo):
    anahtar, _, kok = ters_tarama_senaryo
    yol = kok / bz.ANAHTAR_DOSYASI
    assert yol.exists()
    yazilan = json.loads(yol.read_text(encoding="utf-8"))
    assert yazilan["belgeler"] == anahtar["belgeler"]
    assert yazilan["sayfalar"] == anahtar["sayfalar"]

    # PDF sayfaları: üç açı, sayfa sırasıyla birebir
    pdf_sayfalari = [s for s in anahtar["sayfalar"] if s["ad"] == bz.TERS_PDF_ADI]
    assert [s["sayfa"] for s in pdf_sayfalari] == [1, 2, 3]
    assert [s["aci"] for s in pdf_sayfalari] == [90, 180, 270]

    adlar = {b["ad"] for b in anahtar["belgeler"]}
    for s in anahtar["sayfalar"]:
        assert s["ad"] in adlar, s["ad"]
        assert s["aci"] in (90, 180, 270), s["aci"]
        assert s["beklenen_kelimeler"], s["ad"]
        assert (kok / anahtar["klasor"] / s["ad"]).exists(), s["ad"]

    # PDF yalnız-görüntüdür: metin katmanı yok → okumak için OCR zorunlu
    import pymupdf

    with pymupdf.open(str(kok / anahtar["klasor"] / bz.TERS_PDF_ADI)) as d:
        assert d.page_count == 3
        assert all(not sayfa.get_text().strip() for sayfa in d)


def test_ters_tarama_yon_duzeltmesi_calisir(ters_tarama_senaryo):
    anahtar, docs, _ = ters_tarama_senaryo
    by = _by_name(docs)
    eksik: list[str] = []
    for s in anahtar["sayfalar"]:
        assert s["ad"] in by, s["ad"]
        doc = by[s["ad"]]
        assert doc.page_count >= s["sayfa"], s["ad"]
        sayfa = doc.pages[s["sayfa"] - 1]
        assert sayfa.ocr_applied, s["ad"]
        metin = _sadelestir(sayfa.text)
        bulunan = [k for k in s["beklenen_kelimeler"] if _sadelestir(k) in metin]
        if len(bulunan) < 0.8 * len(s["beklenen_kelimeler"]):
            eksik.append(f"{s['ad']}#{s['sayfa']} ({s['aci']}°): {len(bulunan)}/"
                         f"{len(s['beklenen_kelimeler'])} — metin: {sayfa.text[:120]!r}")
    assert not eksik, "yön düzeltmesi sonrası beklenen sözcükler okunamadı: " + " | ".join(eksik)


# --------------------------------------------------------------------------- #
# 2.3b — eğik taranmış sayfalar (uret_egik_tarama)
# --------------------------------------------------------------------------- #


@pytest.fixture(scope="module")
def egik_tarama_senaryo(tmp_path_factory):
    from src.parsers.client_folder_indexer import tesseract_available

    if not tesseract_available():
        pytest.skip("Tesseract kurulu değil (eğik tarama senaryosu atlandı)")
    kok = tmp_path_factory.mktemp("bozucular_2_3b")
    anahtar = bz.uret_egik_tarama(kok, seed=31)
    docs = index_client_folder(kok / anahtar["klasor"], kok / "is", ocr=True)
    return anahtar, docs, kok


def test_egik_tarama_anahtari_tutarlidir(egik_tarama_senaryo):
    anahtar, _, kok = egik_tarama_senaryo
    yol = kok / bz.ANAHTAR_DOSYASI
    assert yol.exists()
    yazilan = json.loads(yol.read_text(encoding="utf-8"))
    assert yazilan["belgeler"] == anahtar["belgeler"]
    assert yazilan["sayfalar"] == anahtar["sayfalar"]

    # PDF sayfaları: üç eğiklik + bir 180°+4° birleşik durum, sayfa sırasıyla birebir
    pdf_sayfalari = [s for s in anahtar["sayfalar"] if s["ad"] == bz.EGIK_PDF_ADI]
    assert [s["sayfa"] for s in pdf_sayfalari] == [1, 2, 3, 4]
    assert [s["egiklik"] for s in pdf_sayfalari] == [3.0, 5.0, 7.0, 4.0]
    assert [s["dondurme"] for s in pdf_sayfalari] == [0, 0, 0, 180]

    adlar = {b["ad"] for b in anahtar["belgeler"]}
    for s in anahtar["sayfalar"]:
        assert s["ad"] in adlar, s["ad"]
        assert s["beklenen_kelimeler"], s["ad"]
        assert (kok / anahtar["klasor"] / s["ad"]).exists(), s["ad"]

    # PDF yalnız-görüntüdür: metin katmanı yok → okumak için OCR zorunlu
    import pymupdf

    with pymupdf.open(str(kok / anahtar["klasor"] / bz.EGIK_PDF_ADI)) as d:
        assert d.page_count == 4
        assert all(not sayfa.get_text().strip() for sayfa in d)


def test_egik_tarama_egiklik_duzeltmesi_calisir(egik_tarama_senaryo):
    anahtar, docs, _ = egik_tarama_senaryo
    by = _by_name(docs)
    eksik: list[str] = []
    for s in anahtar["sayfalar"]:
        assert s["ad"] in by, s["ad"]
        doc = by[s["ad"]]
        assert doc.page_count >= s["sayfa"], s["ad"]
        sayfa = doc.pages[s["sayfa"] - 1]
        assert sayfa.ocr_applied, s["ad"]
        metin = _sadelestir(sayfa.text)
        bulunan = [k for k in s["beklenen_kelimeler"] if _sadelestir(k) in metin]
        if len(bulunan) < 0.8 * len(s["beklenen_kelimeler"]):
            eksik.append(f"{s['ad']}#{s['sayfa']} ({s['egiklik']}°/{s['dondurme']}°): {len(bulunan)}/"
                         f"{len(s['beklenen_kelimeler'])} — metin: {sayfa.text[:120]!r}")
    assert not eksik, "eğiklik düzeltmesi sonrası beklenen sözcükler okunamadı: " + " | ".join(eksik)


def test_ocr_100dpi_dusuk_cozunurluk_okunur(ocr_senaryo):
    """100 dpi görsel OCR'a verildiğinde en az iki anlamlı kelime çıkmalı (sayfa metni boş değil)."""
    _, docs, _ = ocr_senaryo
    d = _by_name(docs)["dusuk_cozunurluk_100dpi.png"]
    metin = _sadelestir(d.pages[0].text)
    bulunan = [k for k in ("KIRA", "TESPIT", "DILEKCESI", "HAKIMLIGE") if k in metin]
    assert len(bulunan) >= 2, f"100 dpi OCR zayıf: {d.pages[0].text!r}"


def test_ocr_damga_metni_bozmaz(ocr_senaryo):
    """Kaşe ve imza metnin okunmasını engellememeli."""
    _, docs, _ = ocr_senaryo
    d = _by_name(docs)["damgali_imzali.png"]
    metin = _sadelestir(d.pages[0].text)
    assert "TAAHHUTNAME" in metin and "BORC" in metin


# --------------------------------------------------------------------------- #
# 2.5 — Birleşik PDF bölme (üretici `uret_birlesik_pdf`)
# --------------------------------------------------------------------------- #

class _SahteOllamaBolme:
    """Bölücü için Ollama taklidi: gömme YOK, hakem çağrıları sayılır (deterministik).

    ``uret_birlesik_pdf`` metinleri yapısal olarak güçlü (belge türü başlığı, e-belge başlığı,
    sayfa numarası sıfırlama) olduğundan hakem hiç çağrılmamalıdır; çağrılırsa "devam" der.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.hakem_cagrilari: list[str] = []
        monkeypatch.setattr(ollama_client, "is_available", self._is_available)
        monkeypatch.setattr(ollama_client, "generate_json", self._hakem)
        monkeypatch.setattr(ollama_client, "generate", self._generate)
        monkeypatch.setattr(ollama_client, "embed", self._embed)
        # Hakem modeli donanıma göre seçilir; testte sabitlenir (gerçek donanım/Ollama sorgusu yapılmaz).
        monkeypatch.setattr(ollama_client, "active_verify_model", lambda: ollama_client.VERIFY_MODEL)

    @staticmethod
    def _is_available(timeout: float = 2.0) -> bool:
        return True

    def _hakem(self, prompt: str, model: str = "", **_kw) -> dict:
        self.hakem_cagrilari.append(prompt)
        return {"new_document": False, "confidence": 80.0}

    @staticmethod
    def _generate(*_a, **_kw):
        raise AssertionError("bölme sırasında serbest metin LLM çağrısı yapılmamalı")

    @staticmethod
    def _embed(texts, **_kw):
        raise ollama_client.OllamaUnavailableError("test: gömme yok")


@pytest.fixture(scope="module")
def birlesik_senaryo(tmp_path_factory):
    kok = tmp_path_factory.mktemp("bozucular_2_5")
    anahtar = bz.uret_birlesik_pdf(kok, seed=13)
    docs = index_client_folder(kok / anahtar["klasor"], kok / "is", ocr=False)
    return anahtar, docs, kok


def _segmentler(doc) -> list[tuple[int, int]]:
    return [(s.page_start, s.page_end) for s in doc.segments]


def _bolum_siniri(anahtar, ad: str) -> tuple[int, int]:
    bolum = next(b for b in anahtar["bolumler"] if b["ad"] == ad)
    return tuple(bolum["sayfalar"])  # type: ignore[return-value]


def test_birlesik_pdf_anahtari_tutarli(birlesik_senaryo):
    """Cevap anahtarı üretimle birlikte yazılır; bölümler 0 tabanlı ve bitişiktir."""
    anahtar, _, kok = birlesik_senaryo
    yol = kok / bz.ANAHTAR_DOSYASI
    assert yol.exists()
    yazilan = json.loads(yol.read_text(encoding="utf-8"))
    assert yazilan["bolumler"] == anahtar["bolumler"]
    assert yazilan["birlesik_pdf"] == bz.BIRLESIK_ADI
    assert yazilan["belgeler"][0]["sayfa"] == 9
    # bölümler: sırayla, boşluksuz, kapsayıcı
    bas = 0
    for b in anahtar["bolumler"]:
        assert b["sayfalar"] == [bas, b["sayfalar"][1]], b
        assert b["sayfalar"][0] <= b["sayfalar"][1], b
        bas = b["sayfalar"][1] + 1
    assert bas == 9
    assert len(anahtar["bolumler"]) == 6  # sözleşme, dekont, 2×e-Fatura, vekaletname, tutanak


def test_birlesik_pdf_indekslenir(birlesik_senaryo):
    anahtar, docs, _ = birlesik_senaryo
    d = _by_name(docs)[anahtar["birlesik_pdf"]]
    assert d.file_type == FileType.PDF
    assert not d.errors
    assert d.page_count == 9
    assert [p.page_index for p in d.pages] == list(range(9)), [p.page_index for p in d.pages]
    assert d.pages[2].text.startswith("BANKA DEKONTU"), d.pages[2].text[:60]


def test_birlesik_pdf_bolum_sinirlari_anahtarla_ayni(birlesik_senaryo, monkeypatch):
    """Sezgisel motor (hakem yok) belgelerin sınırlarını cevap anahtarındaki gibi bulmalı."""
    anahtar, docs, _ = birlesik_senaryo
    sahte = _SahteOllamaBolme(monkeypatch)
    d = _by_name(docs)[anahtar["birlesik_pdf"]]
    ds.segment_all([d], use_llm=True)
    beklenen = [tuple(b["sayfalar"]) for b in anahtar["bolumler"]]
    assert _segmentler(d) == beklenen, f"bölünme beklenenden farklı: {_segmentler(d)}"
    assert sahte.hakem_cagrilari == [], "güçlü yapısal sınırlarda hakem çağrılmamalı"


def test_birlesik_pdf_farkli_turler_ayrilir(birlesik_senaryo, monkeypatch):
    """Sözleşme/dekont/e-Fatura/vekaletname/tutanak art arda ayrı segment olur."""
    anahtar, docs, _ = birlesik_senaryo
    _SahteOllamaBolme(monkeypatch)
    d = _by_name(docs)[anahtar["birlesik_pdf"]]
    ds.segment_all([d], use_llm=False)
    segs = _segmentler(d)
    for ad in ("hizmet_sozlesmesi", "banka_dekontu", "e_fatura_b_1", "e_fatura_b_2",
               "vekaletname", "tutanak"):
        assert _bolum_siniri(anahtar, ad) in segs, f"{ad} sınırı bulunamadı: {segs}"


def test_birlesik_pdf_basliksiz_devam_ayrilmaz(birlesik_senaryo, monkeypatch):
    """Sözleşmenin küçük harfle başlayan 2. sayfası ('taraflar aşağıdaki...') ayrı belge sayılmamalı."""
    anahtar, docs, _ = birlesik_senaryo
    _SahteOllamaBolme(monkeypatch)
    d = _by_name(docs)[anahtar["birlesik_pdf"]]
    ds.segment_all([d], use_llm=False)
    assert _bolum_siniri(anahtar, "hizmet_sozlesmesi") == (0, 1)
    assert (0, 1) in _segmentler(d)
    assert (1, 1) not in _segmentler(d)


def test_birlesik_pdf_ayni_tur_art_arda_ayrilir(birlesik_senaryo, monkeypatch):
    """Aynı tür (iki e-Fatura, numaraları farklı) art arda gelse de ayrı belge olur."""
    anahtar, docs, _ = birlesik_senaryo
    _SahteOllamaBolme(monkeypatch)
    d = _by_name(docs)[anahtar["birlesik_pdf"]]
    ds.segment_all([d], use_llm=False)
    segs = _segmentler(d)
    assert _bolum_siniri(anahtar, "e_fatura_b_1") == (3, 3)
    assert _bolum_siniri(anahtar, "e_fatura_b_2") == (4, 4)
    assert (3, 4) not in segs, "iki ayrı e-Fatura tek segmentte birleşmiş"


def test_birlesik_pdf_sayfa_no_sifirlanan_bolunur(birlesik_senaryo, monkeypatch):
    """'Sayfa 2/2' -> 'Sayfa 1/3' geçişinde sayfa numarası sıfırlandığı için yeni belge başlar."""
    anahtar, docs, _ = birlesik_senaryo
    _SahteOllamaBolme(monkeypatch)
    d = _by_name(docs)[anahtar["birlesik_pdf"]]
    ds.segment_all([d], use_llm=False)
    segs = _segmentler(d)
    assert _bolum_siniri(anahtar, "vekaletname") == (5, 6)
    assert _bolum_siniri(anahtar, "tutanak") == (7, 8)
    assert (5, 8) not in segs, "sayfa numarası sıfırlanan tutanak vekaletnameye eklenmiş"


def test_birlesik_pdf_segment_metni_ipucu_icerir(birlesik_senaryo, monkeypatch):
    """Her segmentin birleşik metni cevap anahtarındaki ipucunu (belge türü başlığı) içerir."""
    anahtar, docs, _ = birlesik_senaryo
    _SahteOllamaBolme(monkeypatch)
    d = _by_name(docs)[anahtar["birlesik_pdf"]]
    ds.segment_all([d], use_llm=False)
    for bolum, seg in zip(anahtar["bolumler"], d.segments):
        metin = "\n".join(d.pages[i].text for i in range(seg.page_start, seg.page_end + 1))
        # PyMuPDF, yazı tipi kodlaması yüzünden "-" yerine yumuşak tire (U+00AD) döndürebiliyor;
        # karşılaştırma öncesi normalleştirilir (bu bir bölücü hatası değildir).
        metin = metin.replace("\xad", "-")
        assert bolum["ipucu"] in metin, f"{bolum['ad']}: '{bolum['ipucu']}' segmentte yok"
        assert seg.source_file == anahtar["birlesik_pdf"]
        assert seg.is_virtual is True


# --------------------------------------------------------------------------- #
# 2.7 — E-posta (üretici `uret_eposta`)
# --------------------------------------------------------------------------- #

@pytest.fixture(scope="module")
def eposta_senaryo(tmp_path_factory):
    kok = tmp_path_factory.mktemp("bozucular_2_7")
    anahtar = bz.uret_eposta(kok, seed=17)
    docs = index_client_folder(kok / anahtar["klasor"], kok / "is", ocr=False)
    return anahtar, docs, kok


def _eml_metni(doc) -> str:
    """E-posta/belge sayfa metinlerini birleştirir; yumuşak tire (U+00AD) normalleştirilir."""
    return "\n".join(p.text for p in doc.pages).replace("\xad", "-")


def _e_posta(anahtar: dict, aciklama: str) -> dict:
    return {e["aciklama"]: e for e in anahtar["e_postalar"]}[aciklama]


def test_eposta_anahtari_uretimle_yazilir(eposta_senaryo):
    """Cevap anahtarı üretimle birlikte yazılır; ekler yalnız e-postanın içinde kalır."""
    anahtar, _, kok = eposta_senaryo
    yol = kok / bz.ANAHTAR_DOSYASI
    assert yol.exists()
    yuklenen = json.loads(yol.read_text(encoding="utf-8"))
    assert yuklenen["e_postalar"] == anahtar["e_postalar"]
    assert yuklenen["belgeler"] == anahtar["belgeler"]
    assert {e["aciklama"] for e in anahtar["e_postalar"]} == {"ekli", "zincir", "html_yalniz", "turkce_konu"}
    # Ekler klasöre ayrıca yazılmamış olmalı: klasörde yalnız 4 .eml var (çocuklar e-postadan çıkarılır).
    assert sorted(p.name for p in (kok / anahtar["klasor"]).iterdir()) == sorted(
        e["dosya"] for e in anahtar["e_postalar"])


def test_dort_eposta_indekslenir(eposta_senaryo):
    """Dört senaryo da .EML olarak, hatasız, sayfa/metin üretilerek indekslenir."""
    anahtar, docs, _ = eposta_senaryo
    by = _by_name(docs)
    for e in anahtar["e_postalar"]:
        d = by[e["dosya"]]
        assert d.file_type == FileType.EML, e["dosya"]
        assert not d.errors, f"{e['dosya']}: {d.errors}"
        assert d.page_count >= 1
        assert d.language == "tr", e["dosya"]
        assert d.parent_id is None


def test_eposta_ekleri_cocuk_belge_olur(eposta_senaryo):
    """E-postadan çıkarılan ekler üst belgeye bağlı çocuk belge olarak indekslenir."""
    anahtar, docs, _ = eposta_senaryo
    by = _by_name(docs)
    ekli = _e_posta(anahtar, "ekli")
    ust = by[ekli["dosya"]]
    assert {ek["ad"] for ek in ekli["ekler"]} == {"ek_dekont.pdf", "ek_tutanak.docx"}
    for ek in ekli["ekler"]:
        cocuk = by[ek["ad"]]
        assert cocuk.parent_id == ust.id, ek["ad"]
        assert cocuk.file_type == TUR_ESLEME[ek["tur"]], ek["ad"]
        if ek["sayfa"] is not None:
            assert cocuk.page_count == ek["sayfa"], ek["ad"]
        else:
            assert cocuk.page_count >= 1, ek["ad"]


def test_ek_belgelerin_metni_okunur(eposta_senaryo):
    """E-postadan çıkan eklerin metni cevap anahtarındaki ipucunu içerir."""
    anahtar, docs, _ = eposta_senaryo
    by = _by_name(docs)
    for e in anahtar["e_postalar"]:
        for ek in e["ekler"]:
            assert ek["ad"] in by, f"{ek['ad']} indekslenmemiş"
            assert ek["ipucu"] in _eml_metni(by[ek["ad"]]), ek["ad"]


def test_eposta_konu_ve_govdesi_metne_gecer(eposta_senaryo):
    """Her e-postanın konusu ve gövdesi belge metnine (başlık + gövde) geçer."""
    anahtar, docs, _ = eposta_senaryo
    by = _by_name(docs)
    for e in anahtar["e_postalar"]:
        metin = _eml_metni(by[e["dosya"]])
        assert f"Subject: {e['konu']}" in metin, e["dosya"]
        for ipucu in e["ipuclari"]:
            assert ipucu in metin, f"{e['dosya']}: '{ipucu}' metinde yok"


def test_zincir_onekleri_ve_alintilar_korunur(eposta_senaryo):
    """RE:/FW: zincirinde konu önekleri ve gövdedeki alıntılanmış mesajlar korunur."""
    anahtar, docs, _ = eposta_senaryo
    z = _e_posta(anahtar, "zincir")
    metin = _eml_metni(_by_name(docs)[z["dosya"]])
    assert z["konu"].startswith("FW: ") and "RE:" in z["konu"]
    for onek in z["onekler"]:
        assert onek in z["konu"], onek
    assert metin.count("-----Önceki mesaj-----") == z["alinti_sayisi"]
    assert z["alinti_konu"] in metin


def test_html_yalniz_govde_etiketlerden_temizlenir(eposta_senaryo):
    """Düz metin alternatifi olmayan HTML gövde, etiketlerden arındırılıp metne çevrilir."""
    anahtar, docs, _ = eposta_senaryo
    h = _e_posta(anahtar, "html_yalniz")
    assert h["html"] is True
    metin = _eml_metni(_by_name(docs)[h["dosya"]])
    for ipucu in h["ipuclari"]:
        assert ipucu in metin, f"'{ipucu}' metinde yok"
    for etiket in h["etiket_yok"]:
        assert etiket not in metin, f"ham HTML kalıntısı: {etiket}"
    # Gövde iki kez eklenmemeli (plain alternatifi yok).
    assert metin.count("ÖDEME PLANI") == 1


def test_turkce_konu_ve_ek_adi_bozulmaz(eposta_senaryo):
    """Türkçe karakterli konu ve ek dosya adı (ı/İ/ş/ğ/ç/ö/ü) kodlama bozulmadan korunur."""
    anahtar, docs, _ = eposta_senaryo
    t = _e_posta(anahtar, "turkce_konu")
    by = _by_name(docs)
    metin = _eml_metni(by[t["dosya"]])
    assert t["konu"] in metin
    assert "ığşçöüİ" in metin
    ek = t["ekler"][0]
    assert ek["ad"] == "Ödeme_Dekontu.pdf"
    assert ek["ad"] in by, "Türkçe adlı ek indekslenmemiş"
    assert by[ek["ad"]].parent_id == by[t["dosya"]].id
    assert by[ek["ad"]].file_type == FileType.PDF


# --------------------------------------------------------------------------- #
# 2.8 — Alt belge adları: tür + tarih + taraf + numara (YZ'li / YZ'siz)
# --------------------------------------------------------------------------- #


@pytest.fixture(scope="module")
def ad_senaryo(tmp_path_factory):
    kok = tmp_path_factory.mktemp("bozucular_2_8")
    anahtar = bz.uret_alt_belge_adlari(kok, seed=19)
    docs = index_client_folder(kok / anahtar["klasor"], kok / "is", ocr=False)
    return anahtar, docs, kok


class _AdModeli:
    """``generate_json`` yerine geçen sahte model: promptta ipucu geçen yanıtı döndürür."""

    def __init__(self, tablo: dict | None = None, yedek: dict | None = None) -> None:
        self.tablo = dict(tablo or {})
        self.yedek = yedek
        self.adet = 0
        self.istemler: list[str] = []

    def __call__(self, prompt: str, model: str = "", system=None, timeout=None):  # noqa: ANN001
        self.adet += 1
        self.istemler.append(prompt)
        for ipucu, yanit in self.tablo.items():
            if ipucu in prompt:
                return yanit
        return self.yedek


def _model_kur(monkeypatch, **kw) -> _AdModeli:
    m = _AdModeli(**kw)
    monkeypatch.setattr(subdoc_namer.ollama_client, "generate_json", m)
    return m


def _dogru_yanitlar(anahtar: dict) -> dict[str, dict]:
    """Belge ipucu -> modelin "doğru" yanıtı (taraflar + konu; ikisi de metinde geçer)."""
    return {b["ipucu"]: {"taraflar": list(b["taraflar"]), "konu": b["konu"]} for b in anahtar["belgeler"]}


def _belge_metni(doc) -> str:
    """Belge sayfa metinleri. PyMuPDF bazı yazı tiplerinde "-" yerine yumuşak tire (U+00AD) döndürür;
    numara/ipucu karşılaştırmaları bozulmasın diye normalleştirilir."""
    return "\n".join(p.text for p in doc.pages).replace("\xad", "-")


def test_ad_anahtari_uretimle_yazilir(ad_senaryo):
    anahtar, _, kok = ad_senaryo
    yol = kok / bz.ANAHTAR_DOSYASI
    assert yol.exists()
    yazilan = json.loads(yol.read_text(encoding="utf-8"))
    assert yazilan["belgeler"] == anahtar["belgeler"]
    assert len(anahtar["belgeler"]) == 4
    for b in anahtar["belgeler"]:
        assert b["tur"] and b["tarih"] and b["taraflar"] and b["konu"] and b["ipucu"], b["ad"]
        assert b["kural_ad"] == f'{b["tarih"]} tarihli {b["tur"]}', b["ad"]
    # Jenerik/uydurma yanıtlar da üretimle birlikte yazılır (testler doğrudan kullanır).
    assert anahtar["jenerik_yanitlar"] and anahtar["uydurma_yanit"]


def test_ad_belgeleri_indekslenir(ad_senaryo):
    anahtar, docs, _ = ad_senaryo
    by = _by_name(docs)
    assert {b["ad"] for b in anahtar["belgeler"]} - set(by) == set(), "indekslenmeyen belge var"
    for b in anahtar["belgeler"]:
        doc = by[b["ad"]]
        assert doc.file_type == FileType.PDF, b["ad"]
        assert doc.errors == [], b["ad"]
        assert doc.page_count == b["sayfa"], b["ad"]
        assert b["ipucu"] in _belge_metni(doc), b["ad"]


def test_ad_tur_tarih_numara_metinden_cikarilir(ad_senaryo):
    """Kural tabanlı çıkarım cevap anahtarındaki tür/tarih/numarayı doğrular (YZ'siz temel)."""
    anahtar, docs, _ = ad_senaryo
    by = _by_name(docs)
    for b in anahtar["belgeler"]:
        metin = _belge_metni(by[b["ad"]])
        assert subdoc_namer.format_date(subdoc_namer.extract_doc_date(metin)) == b["tarih"], b["ad"]
        assert subdoc_namer.extract_doc_number(metin) == (b["numara"] or ""), b["ad"]
        # Tür başlık olarak metinde geçer (ad üretiminde tür buradan gelir).
        from src.ai_local.document_splitter import fold_text

        assert fold_text(b["tur"].split()[0]) in fold_text(metin), b["ad"]


def test_yz_yoksa_kural_adi_kullanilir(ad_senaryo, monkeypatch):
    """YZ kapalıyken (use_llm=False) ad kural tabanlı kalır ve model HİÇ çağrılmaz."""
    anahtar, docs, _ = ad_senaryo
    m = _model_kur(monkeypatch, tablo=_dogru_yanitlar(anahtar))
    by = _by_name(docs)
    ogeler = []
    for b in anahtar["belgeler"]:
        ad = subdoc_namer.enrich_name(b["tur"], _belge_metni(by[b["ad"]]), b["kural_ad"], use_llm=False)
        assert ad == b["kural_ad"], b["ad"]
        ogeler.append({"doc_type": b["tur"], "text": _belge_metni(by[b["ad"]]), "rule_name": b["kural_ad"]})
    assert subdoc_namer.enrich_many(ogeler, use_llm=False) == [b["kural_ad"] for b in anahtar["belgeler"]]
    assert m.adet == 0, "YZ kapalıyken model çağrılmamalı"


def test_yzli_ad_tur_tarih_taraf_numara_icerir(ad_senaryo, monkeypatch):
    """YZ açıkken ad taraf(lar) + tarih + numara + tür taşır ve kural adından zengindir."""
    anahtar, docs, _ = ad_senaryo
    m = _model_kur(monkeypatch, tablo=_dogru_yanitlar(anahtar))
    by = _by_name(docs)
    for b in anahtar["belgeler"]:
        ad = subdoc_namer.enrich_name(b["tur"], _belge_metni(by[b["ad"]]), b["kural_ad"])
        assert ad != b["kural_ad"], f'{b["ad"]}: ad zenginleşmedi ({ad!r})'
        assert f'{b["tarih"]} tarihli' in ad, ad
        assert b["tur"] in ad, ad
        assert b["taraflar"][0] in ad, ad        # en az düzenleyen taraf adda
        if b["numara"]:
            assert f'{b["numara"]} no\'lu' in ad, ad
        else:
            assert "no'lu" not in ad, ad          # numarasız belgede numara bölümü YOK
    assert m.adet == 4, "belge başına bir model çağrısı beklenir"


def test_jenerik_model_yaniti_reddedilir(ad_senaryo, monkeypatch):
    """Model "Belge"/"Metin"/"Dosya" gibi jenerik yanıt verirse kural adı korunur."""
    anahtar, docs, _ = ad_senaryo
    by = _by_name(docs)
    for jenerik in anahtar["jenerik_yanitlar"]:
        m = _model_kur(monkeypatch, tablo={}, yedek=jenerik)
        for b in anahtar["belgeler"]:
            ad = subdoc_namer.enrich_name(b["tur"], _belge_metni(by[b["ad"]]), b["kural_ad"])
            assert ad == b["kural_ad"], f'{b["ad"]} -> {ad!r} (jenerik yanıt kabul edildi)'
        assert m.adet == 4


def test_uydurma_taraf_iceren_yanit_reddedilir(ad_senaryo, monkeypatch):
    """Metinde geçmeyen taraf (uydurma) tüm yanıtı düşürür: kural adı döner."""
    anahtar, docs, _ = ad_senaryo
    by = _by_name(docs)
    _model_kur(monkeypatch, tablo={}, yedek=anahtar["uydurma_yanit"])
    for b in anahtar["belgeler"]:
        ad = subdoc_namer.enrich_name(b["tur"], _belge_metni(by[b["ad"]]), b["kural_ad"])
        assert ad == b["kural_ad"], b["ad"]
        assert "Ankara Ticaret Odası" not in ad


def test_adlar_benzersiz_ve_jenerik_degil(ad_senaryo, monkeypatch):
    """Toplu adlandırmada jenerik ad üretilmez, adlar birbirine karışmaz, ham dosya adı kullanılmaz."""
    anahtar, docs, _ = ad_senaryo
    by = _by_name(docs)
    _model_kur(monkeypatch, tablo=_dogru_yanitlar(anahtar))
    ogeler = [{"doc_type": b["tur"], "text": _belge_metni(by[b["ad"]]), "rule_name": b["kural_ad"]}
              for b in anahtar["belgeler"]]
    adlar = subdoc_namer.enrich_many(ogeler, budget_seconds=30.0)
    assert len(set(adlar)) == len(adlar), f"adlar benzersiz değil: {adlar}"
    jenerik = {"Belge", "Metin", "Dosya", "Evrak"}
    for b, ad in zip(anahtar["belgeler"], adlar):
        assert ad and ad not in jenerik, ad
        assert b["ad"].rsplit(".", 1)[0].replace("_", " ") not in ad, f'{b["ad"]}: ham dosya adı kullanıldı'
        assert len(ad) <= subdoc_namer.MAX_NAME_LEN, ad


# --------------------------------------------------------------------------- #
# Bozuk/şifreli/desteklenmeyen dosyalar ve birebir kopya
# --------------------------------------------------------------------------- #


@pytest.fixture(scope="module")
def bozuk_senaryo(tmp_path_factory):
    kok = tmp_path_factory.mktemp("bozucular_2_2_2_9")
    anahtar = bz.uret_bozuk_kopya(kok, seed=23)
    docs = index_client_folder(kok / anahtar["klasor"], kok / "is", ocr=False)
    return anahtar, docs, kok


def _beklenen(anahtar: dict, deger: str) -> list[dict]:
    return [b for b in anahtar["belgeler"] if b["beklenen"] == deger]


def test_bozuk_anahtari_uretimle_yazilir(bozuk_senaryo):
    anahtar, _, kok = bozuk_senaryo
    yol = kok / bz.ANAHTAR_DOSYASI
    assert yol.exists()
    assert json.loads(yol.read_text(encoding="utf-8"))["belgeler"] == anahtar["belgeler"]
    assert {b["beklenen"] for b in anahtar["belgeler"]} == {"okunur", "hata", "atlanir", "kopya"}
    assert anahtar["kopya_gruplari"][0]["sha256"]


def test_bozuk_senaryoda_tarama_cokmez_ve_saglam_belge_okunur(bozuk_senaryo):
    anahtar, docs, _ = bozuk_senaryo
    by = _by_name(docs)
    saglam = _beklenen(anahtar, "okunur")[0]
    doc = by[saglam["ad"]]
    assert doc.errors == [], doc.errors
    assert doc.file_type == FileType.PDF
    assert doc.page_count >= 1
    assert saglam["ipucu"] in "\n".join(p.text for p in doc.pages)


def test_sifreli_pdf_cokmeden_uyari_verir(bozuk_senaryo):
    anahtar, docs, _ = bozuk_senaryo
    b = [x for x in anahtar["belgeler"] if x.get("uyari") == "parola"][0]
    doc = _by_name(docs)[b["ad"]]
    assert doc.file_type == FileType.PDF
    assert doc.errors, "şifreli PDF uyarı üretmedi"
    assert any(b["uyari"] in e.lower() for e in doc.errors), doc.errors
    assert doc.page_count == 0    # metin okunamadı, sayfa yok


def test_gecersiz_ve_bos_dosya_uyari_verir(bozuk_senaryo):
    anahtar, docs, _ = bozuk_senaryo
    by = _by_name(docs)
    hatalar = [b for b in anahtar["belgeler"] if b["beklenen"] == "hata"]
    assert len(hatalar) == 3
    for b in hatalar:
        doc = by[b["ad"]]
        assert doc.errors, f'{b["ad"]}: uyarı yok'
        assert doc.page_count == 0, b["ad"]
        assert doc.size_bytes == (0 if b["ad"].startswith("bos_") else doc.size_bytes)


def test_bos_dosya_sifir_bayt_kaydedilir(bozuk_senaryo):
    anahtar, docs, _ = bozuk_senaryo
    bos = [b for b in anahtar["belgeler"] if b["ad"].startswith("bos_")][0]
    doc = _by_name(docs)[bos["ad"]]
    assert doc.size_bytes == 0
    assert not doc.pages


def test_desteklenmeyen_turler_indekse_girmez(bozuk_senaryo):
    """2.2 (mevcut davranış): .xlsx/.heic tanınmıyor → eke alınmıyor, uygulama çökmüyor."""
    from src.parsers.client_folder_indexer import file_type_for

    anahtar, docs, kok = bozuk_senaryo
    adlar = set(_by_name(docs))
    for b in _beklenen(anahtar, "atlanir"):
        assert (kok / anahtar["klasor"] / b["ad"]).exists(), b["ad"]
        assert file_type_for(Path(b["ad"])) is None, b["ad"]
        assert b["ad"] not in adlar, b["ad"]


def test_desteklenmeyen_turler_uyari_uretir(bozuk_senaryo, tmp_path):
    """Desteklenmeyen dosyalar indekse girmez ama uyarı listesine düşer."""
    from src.parsers.client_folder_indexer import find_unsupported_files, is_skipped

    anahtar, docs, kok = bozuk_senaryo
    klasor = kok / anahtar["klasor"]

    # is_skipped ile atlanan sistem dosyaları: alt klasöre yaz (diğer testlerin klasörünü kirletmesin)
    sistem = klasor / "sistem_dosyalari"
    sistem.mkdir(exist_ok=True)
    for ad in ("Thumbs.db", "~$taslak.docx"):
        (sistem / ad).write_bytes(b"yapay sistem dosyasi")
        assert is_skipped(ad), ad

    bulunan = find_unsupported_files(klasor)
    adlar = [p.name for p in bulunan]

    # desteklenmeyen türler listede (cevap anahtarındaki "atlanir" dosyaları)
    for b in _beklenen(anahtar, "atlanir"):
        assert b["ad"] in adlar, f'{b["ad"]} uyarı listesinde yok'

    # desteklenen türler ve sistem dosyaları listede DEĞİL
    indekste = set(_by_name(docs))
    for ad in indekste:
        assert ad not in adlar, f"{ad} desteklenmeyen sayıldı"
    for ad in ("Thumbs.db", "~$taslak.docx"):
        assert ad not in adlar, f"is_skipped atlanmadı: {ad}"

    # sıra, indekslemedeki yürüyüşle aynı yönde (alfabetik)
    assert adlar == sorted(adlar, key=str.lower), adlar
    assert all(p.is_absolute() for p in bulunan)

    # indeksleme davranışı değişmedi
    docs2 = index_client_folder(klasor, tmp_path / "is_tekrar", ocr=False)
    assert len(docs2) == len(docs)


def test_kopya_iki_dosya_da_indekslenir_ve_sha256_ayni(bozuk_senaryo):
    anahtar, docs, _ = bozuk_senaryo
    grup = anahtar["kopya_gruplari"][0]
    by = _by_name(docs)
    for ad in grup["adlar"]:
        assert ad in by, ad
        assert by[ad].sha256 == grup["sha256"], ad
        assert by[ad].page_count >= 1, ad
        assert grup["sha256"] == by[ad].sha256
    # içerik aynı: sayfa metinleri birebir eşit
    a, b = (by[ad] for ad in grup["adlar"])
    assert [p.text for p in a.pages] == [p.text for p in b.pages]


def test_kopya_gruplari_iki_ayni_dekontu_bulur(bozuk_senaryo):
    """Aynı içerikli iki dekont tek kopya grubunda toplanır."""
    from src.parsers.client_folder_indexer import find_duplicate_groups

    anahtar, docs, _ = bozuk_senaryo
    grup = anahtar["kopya_gruplari"][0]
    gruplar = find_duplicate_groups(docs)

    hedef = [g for g in gruplar if {d.original_name for d in g} == set(grup["adlar"])]
    assert len(hedef) == 1, f"kopya grubu bulunamadı: {[[d.original_name for d in g] for g in gruplar]}"
    uyeler = hedef[0]
    assert len(uyeler) == 2
    assert all(d.sha256 == grup["sha256"] for d in uyeler)
    assert {d.original_name for d in uyeler} == set(grup["adlar"])

    # giriş sırası korunur
    assert [d.original_name for d in uyeler] == [d.original_name for d in docs
                                                 if d.original_name in grup["adlar"]]


def test_kopya_dosya_cift_ek_olmaz_ve_uyari_verir(bozuk_senaryo):
    """Birebir aynı içerik iki adla → çıktı planında tek kalem, uyarı verilir."""
    from src.models.schemas import MatchingReport, MatchResult
    from src.pdf_engine import uyap_exporter as ux

    anahtar, docs, _ = bozuk_senaryo
    grup = anahtar["kopya_gruplari"][0]
    by = _by_name(docs)
    kopyalar = [by[ad] for ad in grup["adlar"]]
    assert len(kopyalar) == 2 and all(d.sha256 == grup["sha256"] for d in kopyalar)

    # İkisi de AYNI ekte (EK-1) eşleşmiş olsun; indeksleme ikisini de tutar (2.9a).
    report = MatchingReport(matches=[
        MatchResult(annex_number=1, document_id=d.id, confidence=90, rationale="r", order_in_annex=i + 1)
        for i, d in enumerate(kopyalar)
    ])
    plan = ux.build_export_plan(None, report, {d.id: d for d in docs})

    # 2.9b: ikinci kopya plandan çıkarılır → tek kalem (aynı içerik, aynı sayfa aralığı)
    assert len(plan.items) == 1, [(it.source_pdf.name, it.page_start, it.page_end) for it in plan.items]
    kept = plan.items[0]
    assert kept.match_id == report.matches[0].id  # ilk gelen kalır
    assert kept.page_start == 0 and kept.page_end >= 0

    notes = ux.duplicate_notes(plan)
    assert any("birebir aynı" in t and "ikinci kopya çıktıya eklenmedi" in t for t in notes), notes
    assert any("EK-1" in t for t in notes), notes
