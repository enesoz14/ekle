"""Tarama hızlandırma: paralel OCR havuzu, kalıcı OCR önbelleği, dil/sayfa belleği (sonuç AYNI kalır)."""
from __future__ import annotations

import os
import threading
import unicodedata
from pathlib import Path

import numpy as np
import pymupdf
import pytest

from src.ai_local import document_splitter as ds
from src.models.schemas import ClientDocument, FileType, PageText
from src.parsers import client_folder_indexer as cfi
from src.parsers.petition_analyzer import normalize_text, tr_lower


# --------------------------------------------------------------------------- yardımcılar
def _bos_pdf(yol: Path, sayfa: int, metin_sayfalari: dict[int, str] | None = None) -> Path:
    """``sayfa`` sayfalık PDF; ``metin_sayfalari`` dışındakiler metinsizdir (OCR gerektirir)."""
    belge = pymupdf.open()
    for i in range(sayfa):
        pg = belge.new_page()
        if metin_sayfalari and i in metin_sayfalari:
            pg.insert_text((72, 100), metin_sayfalari[i])
    belge.save(yol)
    belge.close()
    return yol


@pytest.fixture()
def sahte_ocr(monkeypatch):
    """Tesseract'ı taklit eder: sayfa numarasına bağlı sabit metin; çağrı sayısı + eşzamanlılık ölçülür."""
    olcum = {"cagri": [], "ayni_anda": 0, "en_cok": 0, "kilit": threading.Lock(), "hata_sayfa": None}

    monkeypatch.setattr(cfi, "tesseract_available", lambda: True)
    monkeypatch.setattr(cfi, "_ocr_render", lambda page: np.full((8, 8), page.number, dtype=np.uint8))

    def goruntu(img, page_index):
        with olcum["kilit"]:
            olcum["cagri"].append(page_index)
            olcum["ayni_anda"] += 1
            olcum["en_cok"] = max(olcum["en_cok"], olcum["ayni_anda"])
        try:
            import time
            time.sleep(0.02)
            if olcum["hata_sayfa"] == page_index:
                raise RuntimeError("sahte OCR hatası")
            return PageText(page_index=page_index, text=f"Okunan sayfa numarası {page_index} metni uzun yeterli",
                            ocr_applied=True, ocr_confidence=88.0, rotation_applied=90 if page_index % 2 else 0,
                            deskew_angle=1.25)
        finally:
            with olcum["kilit"]:
                olcum["ayni_anda"] -= 1

    monkeypatch.setattr(cfi, "_ocr_goruntu", goruntu)
    return olcum


def _klasor(tmp_path: Path) -> Path:
    k = tmp_path / "musteri"
    k.mkdir()
    _bos_pdf(k / "a_taranmis.pdf", 4)
    _bos_pdf(k / "b_karisik.pdf", 3, {1: "Bu sayfada gerçek metin katmanı var ve OCR gerekmez"})
    _bos_pdf(k / "c_taranmis.pdf", 5)
    _bos_pdf(k / "d_metinli.pdf", 2, {0: "Birinci sayfa metni yeterince uzundur", 1: "İkinci sayfa metni de yeterince uzundur"})
    return k


def _ozet(docs):
    return [(d.original_name, d.page_count, d.language,
             [(p.page_index, p.text, p.ocr_applied, p.ocr_confidence, p.rotation_applied, p.deskew_angle)
              for p in d.pages], list(d.errors)) for d in docs]


# --------------------------------------------------------------------------- paralel havuz
def test_paralel_ve_seri_ayni_sonuc_ayni_sira(tmp_path, monkeypatch, sahte_ocr):
    k = _klasor(tmp_path)
    monkeypatch.setenv("EKLE_OCR_ISCI", "1")
    seri = cfi.index_client_folder(k, tmp_path / "w1")
    assert sahte_ocr["en_cok"] == 1
    sahte_ocr["cagri"].clear()
    monkeypatch.setenv("EKLE_OCR_ISCI", "4")
    paralel = cfi.index_client_folder(k, tmp_path / "w2")
    assert _ozet(paralel) == _ozet(seri)                       # sayfalar, metinler, dil, hatalar, SIRA aynı
    assert sorted(sahte_ocr["cagri"]) == sorted([0, 1, 2, 3, 0, 2, 0, 1, 2, 3, 4])
    assert sahte_ocr["en_cok"] > 1                             # gerçekten eşzamanlı çalıştı
    assert [d.original_name for d in paralel] == ["a_taranmis.pdf", "b_karisik.pdf", "c_taranmis.pdf", "d_metinli.pdf"]


def test_ilerleme_sirali_ve_tam(tmp_path, monkeypatch, sahte_ocr):
    k = _klasor(tmp_path)
    monkeypatch.setenv("EKLE_OCR_ISCI", "4")
    gorulen: list[tuple[int, int]] = []
    cfi.index_client_folder(k, tmp_path / "w", progress=lambda i, n, ad: gorulen.append((i, n)))
    assert gorulen == [(1, 4), (2, 4), (3, 4), (4, 4)]


def test_isci_hatasi_sayfayi_metin_katmanina_birakir(tmp_path, monkeypatch, sahte_ocr):
    k = _klasor(tmp_path)
    monkeypatch.setenv("EKLE_OCR_ISCI", "4")
    sahte_ocr["hata_sayfa"] = 1
    docs = cfi.index_client_folder(k, tmp_path / "w")
    a = docs[0]
    assert a.page_count == 4
    assert a.pages[1].ocr_applied is False and a.pages[1].text == ""      # hatalı sayfa: metin katmanı (boş)
    assert a.pages[0].ocr_applied and a.pages[2].ocr_applied              # diğerleri etkilenmez
    assert any(e.startswith("OCR hatası (sayfa 2)") for e in a.errors)
    assert len([e for e in a.errors if e.startswith("OCR hatası")]) == 1  # belge başına bir uyarı


def test_omp_sinirlamasi_geri_alinir(tmp_path, monkeypatch, sahte_ocr):
    k = _klasor(tmp_path)
    monkeypatch.setenv("EKLE_OCR_ISCI", "3")
    monkeypatch.delenv("OMP_THREAD_LIMIT", raising=False)
    cfi.index_client_folder(k, tmp_path / "w")
    assert "OMP_THREAD_LIMIT" not in os.environ
    monkeypatch.setenv("OMP_THREAD_LIMIT", "5")
    cfi.index_client_folder(k, tmp_path / "w2")
    assert os.environ["OMP_THREAD_LIMIT"] == "5"


def test_iptal_havuzu_kapatir_ve_istisnayi_yukseltir(tmp_path, monkeypatch, sahte_ocr):
    k = _klasor(tmp_path)
    monkeypatch.setenv("EKLE_OCR_ISCI", "3")
    monkeypatch.delenv("OMP_THREAD_LIMIT", raising=False)

    class Iptal(Exception):
        pass

    def ilerleme(i, n, ad):
        raise Iptal()

    with pytest.raises(Iptal):
        cfi.index_client_folder(k, tmp_path / "w", progress=ilerleme)
    assert "OMP_THREAD_LIMIT" not in os.environ


def test_ocr_isci_sayisi_ortam_ve_varsayilan(monkeypatch):
    monkeypatch.setenv("EKLE_OCR_ISCI", "6")
    assert cfi.ocr_isci_sayisi() == 6
    monkeypatch.setenv("EKLE_OCR_ISCI", "abc")
    assert 1 <= cfi.ocr_isci_sayisi() <= 12
    monkeypatch.delenv("EKLE_OCR_ISCI")
    monkeypatch.setattr(os, "cpu_count", lambda: 16)
    assert cfi.ocr_isci_sayisi() == 12
    monkeypatch.setattr(os, "cpu_count", lambda: 4)
    assert cfi.ocr_isci_sayisi() == 3
    monkeypatch.setattr(os, "cpu_count", lambda: 1)
    assert cfi.ocr_isci_sayisi() == 1


# --------------------------------------------------------------------------- kalıcı OCR önbelleği
def test_ocr_onbellegi_ikinci_kosuda_ocr_yapmaz(tmp_path, monkeypatch, sahte_ocr):
    k = _klasor(tmp_path)
    monkeypatch.setenv("EKLE_OCR_ISCI", "4")
    w = tmp_path / "w"
    ilk = cfi.index_client_folder(k, w)
    ilk_cagri = len(sahte_ocr["cagri"])
    assert ilk_cagri == 11
    assert list((w / "ocr_onbellek").glob("*.json"))
    sahte_ocr["cagri"].clear()
    ikinci = cfi.index_client_folder(k, w)
    assert sahte_ocr["cagri"] == []                            # tüm OCR sayfaları önbellekten
    assert _ozet(ikinci) == _ozet(ilk)                         # sonuç birebir aynı


def test_ocr_onbellegi_seri_yolda_da_calisir(tmp_path, monkeypatch, sahte_ocr):
    k = _klasor(tmp_path)
    monkeypatch.setenv("EKLE_OCR_ISCI", "1")
    w = tmp_path / "w"
    ilk = cfi.index_client_folder(k, w)
    sahte_ocr["cagri"].clear()
    assert _ozet(cfi.index_client_folder(k, w)) == _ozet(ilk)
    assert sahte_ocr["cagri"] == []


def test_ocr_onbellegi_surum_uyumsuzlugunda_yok_sayilir(tmp_path, monkeypatch, sahte_ocr):
    k = _klasor(tmp_path)
    monkeypatch.setenv("EKLE_OCR_ISCI", "2")
    w = tmp_path / "w"
    cfi.index_client_folder(k, w)
    for f in (w / "ocr_onbellek").glob("*.json"):
        f.write_text(f.read_text(encoding="utf-8").replace(cfi.OCR_ONBELLEK_SURUMU, "eski-surum"), encoding="utf-8")
    sahte_ocr["cagri"].clear()
    cfi.index_client_folder(k, w)
    assert len(sahte_ocr["cagri"]) == 11                       # önbellek geçersiz: yeniden OCR


def test_ocr_onbellegi_bozuk_dosyada_cokmez(tmp_path, monkeypatch, sahte_ocr):
    k = _klasor(tmp_path)
    monkeypatch.setenv("EKLE_OCR_ISCI", "2")
    w = tmp_path / "w"
    cfi.index_client_folder(k, w)
    for f in (w / "ocr_onbellek").glob("*.json"):
        f.write_text("{bozuk json", encoding="utf-8")
    sahte_ocr["cagri"].clear()
    docs = cfi.index_client_folder(k, w)
    assert len(sahte_ocr["cagri"]) == 11 and docs[0].pages[0].ocr_applied


def test_ocr_onbellegi_farkli_dosya_icerigi_paylasmaz(tmp_path, monkeypatch, sahte_ocr):
    k = tmp_path / "m"
    k.mkdir()
    _bos_pdf(k / "x.pdf", 2)
    w = tmp_path / "w"
    monkeypatch.setenv("EKLE_OCR_ISCI", "2")
    cfi.index_client_folder(k, w)
    _bos_pdf(k / "x.pdf", 3)                                   # içerik (sha256) değişti
    sahte_ocr["cagri"].clear()
    cfi.index_client_folder(k, w)
    assert sorted(sahte_ocr["cagri"]) == [0, 1, 2]


def test_ocr_kapaliyken_onbellek_ve_havuz_kullanilmaz(tmp_path, monkeypatch, sahte_ocr):
    k = _klasor(tmp_path)
    monkeypatch.setenv("EKLE_OCR_ISCI", "4")
    docs = cfi.index_client_folder(k, tmp_path / "w", ocr=False)
    assert sahte_ocr["cagri"] == []
    assert not (tmp_path / "w" / "ocr_onbellek").exists()
    assert not any(p.ocr_applied for d in docs for p in d.pages)


# --------------------------------------------------------------------------- dil belleği
def test_dil_tespiti_bellekli_ve_ayni_sonuc(monkeypatch):
    cfi._dil_onbellek.clear()
    metin_tr = "Taraflar arasında akdedilen kira sözleşmesi uyarınca kiracı aylık kirayı ödemekle yükümlüdür. " * 3
    metin_en = "This agreement is made between the parties and the tenant shall pay the monthly rent on time. " * 3
    cagri = []
    ham = cfi._detect_language_ham
    monkeypatch.setattr(cfi, "_detect_language_ham", lambda t: (cagri.append(1), ham(t))[1])
    assert cfi.detect_language(metin_tr) == "tr" and cfi.detect_language(metin_tr) == "tr"
    assert cfi.detect_language(metin_en) == "en" and cfi.detect_language(metin_en) == "en"
    assert len(cagri) == 2                                     # aynı metin için ham tespit tek sefer
    assert cfi.detect_language("kısa") == "tr"                 # <20 harf: bellek/langdetect kullanılmaz
    assert len(cagri) == 2


def test_dil_belleginde_sinir(monkeypatch):
    cfi._dil_onbellek.clear()
    monkeypatch.setattr(cfi, "_DIL_ONBELLEK_EN_COK", 3)
    monkeypatch.setattr(cfi, "_detect_language_ham", lambda t: "tr")
    for i in range(10):
        cfi.detect_language(("Yeterince uzun bir deneme metni numara %d " % i) * 3)
    assert len(cfi._dil_onbellek) <= 3


# --------------------------------------------------------------------------- bölme: sayfa belleği + fold_text
def _ref_fold(s: str) -> str:
    s = tr_lower(normalize_text(s or ""))
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return s.replace("ı", "i").replace("﴾", "(").replace("﴿", ")")


@pytest.mark.parametrize("metin", [
    "", "Plain ASCII text 123", "ŞİĞIÖÜ çğıöü İstanbul ISPARTA ışık", "é é­ ǅ Ⅷ ﬁ ﴾x﴿", "A B C",
    "Fatura No: 2024/117  Tarih: 12.03.2024  Tutar: 1.250,00 ₺", "ĞÜŞİÖÇ ğüşiöç — – “tırnak” ‘a’ …",
])
def test_fold_text_eski_uygulamayla_ayni(metin):
    assert ds.fold_text(metin) == _ref_fold(metin)


def _belge(ad: str, sayfalar: list[str]) -> ClientDocument:
    return ClientDocument(path=Path(ad), original_name=ad, file_type=FileType.PDF, sha256="x" * 8 + ad,
                          size_bytes=10, page_count=len(sayfalar),
                          pages=[PageText(page_index=i, text=t) for i, t in enumerate(sayfalar)])


SAYFALAR = [
    "SÖZLEŞME\nTaraflar arasında kira sözleşmesi. Madde 1 konu. kiralanan taşınmaz adres bilgisi burada yer alır.",
    "Madde 2 bedel. Kira bedeli aylık 5.000 TL olup her ayın ilk beş günü ödenir. devamı burada sürer.",
    "DEKONT\nGönderen hesap: TR12 0000 0000 0000. Alıcı: Ahmet. Tutar: 5.000,00 TL. Açıklama kira bedeli.",
    "FATURA\nFatura No: 117 Tarih: 12.03.2024 Mal hizmet toplam 1.200,00 TL KDV dahil ödeme.",
]


def test_sayfalar_parametresi_sonucu_degistirmez():
    d = _belge("birlesik.pdf", SAYFALAR)
    ayni = ds.auto_split_compound_pdf(d, use_llm=False, embeddings=None)
    hazir = ds.auto_split_compound_pdf(d, use_llm=False, embeddings=None, sayfalar=ds._doc_pages(d))
    assert [(s.page_start, s.page_end, s.doc_type, s.language, s.split_confidence) for s in ayni] == \
           [(s.page_start, s.page_end, s.doc_type, s.language, s.split_confidence) for s in hazir]


def test_segment_all_sayfalari_belge_basina_bir_kez_uretir(monkeypatch):
    belgeler = [_belge("a.pdf", SAYFALAR), _belge("b.pdf", SAYFALAR[:2])]
    sayac = []
    gercek = ds._doc_pages
    monkeypatch.setattr(ds, "_doc_pages", lambda d: (sayac.append(d.id), gercek(d))[1])
    monkeypatch.setattr(ds.ollama_client, "is_available", lambda *a, **k: False)
    ds.segment_all(belgeler, use_llm=False)
    assert sorted(sayac) == sorted(d.id for d in belgeler)     # eskiden belge başına 3-4 kez
    assert all(d.segments for d in belgeler)
