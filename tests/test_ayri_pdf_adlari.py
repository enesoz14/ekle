"""Ayrı PDF (SEPARATE_FOLDER) dosya adları.

Kural: yalnız yapay veri (`tmp_path`), `use_llm=False, ocr=False`, Ollama/Tesseract YOK.
Beklentiler koddan okunur: `src/pdf_engine/uyap_exporter.py` içinde ad
``ExportConfig.separate_filename_pattern`` (varsayılan ``EK-{annex_number}_{slug}.pdf``),
``{slug}`` = ``slugify(başlık)`` (Türkçe ASCII katlama, ``max_len=40``), ardından
``[\\/:*?"<>|]`` → ``_`` temizliği ve çakışmada ``_2``, ``_3`` … soneki.
"""

from __future__ import annotations

import re

import pymupdf
import pytest

from src.models.schemas import (
    ExportConfig,
    ExportMode,
    ExportPlan,
    ExportPlanItem,
    PageVariant,
)
from src.pdf_engine import uyap_exporter as ux

YASAKLI = set('<>:"/\\|?*')


# --------------------------------------------------------------------------- #
# Yardımcılar (yalnız yapay veri)
# --------------------------------------------------------------------------- #


def _pdf(path, sayfa_sayisi: int = 1, etiket: str = "Belge"):
    """`tmp_path` içine yapay (metinli) PDF üretir."""
    d = pymupdf.open()
    for i in range(sayfa_sayisi):
        p = d.new_page(width=595, height=842)
        p.insert_text((72, 100), f"{etiket} sayfa {i + 1}", fontsize=12, fontname="helv")
    d.save(path)
    d.close()
    return path


def _oge(annex: int, doc_no: int, docs_in_annex: int, kaynak, baslik: str) -> ExportPlanItem:
    return ExportPlanItem(
        annex_number=annex,
        annex_title=baslik,
        doc_no=doc_no,
        docs_in_annex=docs_in_annex,
        variant=PageVariant.SINGLE,
        source_pdf=kaynak,
        page_start=0,
        page_end=0,
    )


def _ayri_adlar(tmp_path, plan: ExportPlan, basliklar=None, desen: str | None = None):
    """SEPARATE_FOLDER modunda dışa aktarır, üretilen dosya adlarını döndürür."""
    kwargs = {}
    if desen is not None:
        kwargs["separate_filename_pattern"] = desen
    cfg = ExportConfig(output_dir=tmp_path / "out", mode=ExportMode.SEPARATE_FOLDER, **kwargs)
    sonuc = ux.export(plan, cfg, annex_titles=basliklar)
    assert sonuc.merged_pdf is None
    return [p.name for p in sonuc.separate_files], sonuc.separate_files, cfg


def _ad_denetle(ad: str) -> None:
    """Ortak ölçüt: yasaklı karakter yok, `.pdf` ile biter, ≤ 120 karakter."""
    assert not (YASAKLI & set(ad)), f"yasaklı karakter var: {ad!r}"
    assert ad.lower().endswith(".pdf"), ad
    assert len(ad) <= 120, f"ad çok uzun ({len(ad)}): {ad!r}"


# --------------------------------------------------------------------------- #
# 1) Türkçe karakterli başlık
# --------------------------------------------------------------------------- #


def test_turkce_karakterli_baslik_ascii_katlanir(tmp_path):
    """Bugünkü kural: Türkçe harfler ASCII'ye katlanır (Ş→S, ğ→g, İ→I)."""
    # Beklenti koddan okundu: slugify Türkçe katlama tablosu + ASCII'ye indirme.
    assert ux.slugify("Şirket Sözleşmesi Ğİ") == "Sirket_Sozlesmesi_GI"

    kaynak = _pdf(tmp_path / "a.pdf")
    plan = ExportPlan(items=[_oge(1, 1, 1, kaynak, "Şirket Sözleşmesi Ğİ")])
    adlar, yollar, _ = _ayri_adlar(tmp_path, plan)

    assert adlar == ["EK-1_Sirket_Sozlesmesi_GI.pdf"]
    _ad_denetle(adlar[0])
    # Türkçe harf dosya adında KALMAZ (bugünkü kural); yalnız ASCII.
    assert adlar[0].isascii()
    assert yollar[0].exists() and yollar[0].parent.name == "UYAP_Ekler"


# --------------------------------------------------------------------------- #
# 2) 300 karakterlik başlık
# --------------------------------------------------------------------------- #


def test_300_karakterlik_baslik_adi_sinirda_kalir(tmp_path):
    uzun = ("Çok Uzun Ek Başlığı " * 20).strip()  # ~ 380 karakter
    assert len(uzun) >= 300

    kaynak = _pdf(tmp_path / "b.pdf")
    plan = ExportPlan(items=[_oge(1, 1, 1, kaynak, uzun)])
    adlar, _, _ = _ayri_adlar(tmp_path, plan)

    _ad_denetle(adlar[0])
    assert len(adlar[0]) <= 120
    # {slug} 40 karakterle sınırlı (slugify varsayılanı) → ad kısa ve kararlı.
    assert len(ux.slugify(uzun)) <= 40
    assert adlar[0].startswith("EK-1_")
    # Uzun başlık kısaltılır: ad, başlığın ilk 40 karakterlik slug'ıyla birebir.
    assert adlar[0] == f"EK-1_{ux.slugify(uzun)}.pdf"
    assert len(adlar[0]) < len(uzun)


# --------------------------------------------------------------------------- #
# 3) Aynı başlıklı iki ek
# --------------------------------------------------------------------------- #


def test_ayni_baslikli_iki_ek_adlari_benzersiz(tmp_path):
    a = _pdf(tmp_path / "c1.pdf")
    b = _pdf(tmp_path / "c2.pdf")
    baslik = "Kira Sözleşmesi"
    plan = ExportPlan(items=[_oge(1, 1, 1, a, baslik), _oge(2, 1, 1, b, baslik)])

    adlar, _, _ = _ayri_adlar(tmp_path, plan, basliklar={1: baslik, 2: baslik})
    assert adlar == ["EK-1_Kira_Sozlesmesi.pdf", "EK-2_Kira_Sozlesmesi.pdf"]
    assert len(set(adlar)) == len(adlar)
    for ad in adlar:
        _ad_denetle(ad)

    # Ek numarası içermeyen kalıpta çakışma `_2` sonekiyle çözülür.
    adlar2, _, _ = _ayri_adlar(tmp_path / "ikinci", plan, basliklar={1: baslik, 2: baslik},
                              desen="{slug}.pdf")
    assert adlar2 == ["Kira_Sozlesmesi.pdf", "Kira_Sozlesmesi_2.pdf"]
    assert len(set(adlar2)) == len(adlar2)
    for ad in adlar2:
        _ad_denetle(ad)


# --------------------------------------------------------------------------- #
# 4) Aynı ekte iki belge (Belge No.)
# --------------------------------------------------------------------------- #


def test_ayni_ekte_iki_belge_tek_dosya(tmp_path):
    b1 = _pdf(tmp_path / "d1.pdf", etiket="Birinci")
    b2 = _pdf(tmp_path / "d2.pdf", etiket="Ikinci")
    baslik = "Faturalar"
    plan = ExportPlan(items=[_oge(1, 1, 2, b1, baslik), _oge(1, 2, 2, b2, baslik)])

    adlar, yollar, _ = _ayri_adlar(tmp_path, plan, basliklar={1: baslik})

    # Belge No. dosya adına GİRMEZ (ad ek düzeyinde); tek dosya üretilir.
    assert adlar == ["EK-1_Faturalar.pdf"]
    assert "Belge" not in adlar[0] and "No" not in adlar[0]
    _ad_denetle(adlar[0])
    d = pymupdf.open(yollar[0])
    try:
        assert len(d) == 2
        metin = " ".join(p.get_text() for p in d)
        assert "Birinci" in metin and "Ikinci" in metin
    finally:
        d.close()


# --------------------------------------------------------------------------- #
# 5) EK-2 / EK-10 dosya gezgini sıralaması
# --------------------------------------------------------------------------- #


def test_ek2_ek10_dosya_gezgini_sirasi(tmp_path):
    # KARAR: en büyük ek no >= 10 ise dinamik sıfır dolgusu (genişlik 2).
    a = _pdf(tmp_path / "e2.pdf")
    b = _pdf(tmp_path / "e10.pdf")
    plan = ExportPlan(items=[_oge(2, 1, 1, a, "İkinci Ek"), _oge(10, 1, 1, b, "Onuncu Ek")])

    adlar, _, _ = _ayri_adlar(tmp_path, plan)
    assert adlar == ["EK-02_Ikinci_Ek.pdf", "EK-10_Onuncu_Ek.pdf"]

    # Dosya gezgini (sözlüksel) sıralaması = sayısal sıra.
    assert sorted(adlar) == adlar, f"dosya gezgini sıralaması: {sorted(adlar)}"


def test_dokuz_ekte_sifir_dolgusu_yok(tmp_path):
    """En büyük ek no < 10 → adlar bugünkü gibi "EK-1_…" … "EK-9_…" (dolgu YOK)."""
    kaynaklar = [_pdf(tmp_path / f"d{i}.pdf") for i in range(1, 10)]
    plan = ExportPlan(
        items=[_oge(n, 1, 1, kaynaklar[n - 1], f"Belge {n}") for n in range(1, 10)]
    )
    adlar, _, _ = _ayri_adlar(tmp_path, plan)

    assert adlar == [f"EK-{n}_Belge_{n}.pdf" for n in range(1, 10)], adlar
    for ad in adlar:
        _ad_denetle(ad)
    assert sorted(adlar) == adlar


def test_on_iki_ekte_iki_haneli_dolgu(tmp_path):
    """En büyük ek no = 12 → "EK-01_…" … "EK-12_…", sözlüksel sıra = sayısal sıra."""
    kaynaklar = [_pdf(tmp_path / f"o{i}.pdf") for i in range(1, 13)]
    plan = ExportPlan(
        items=[_oge(n, 1, 1, kaynaklar[n - 1], "Belge") for n in range(1, 13)]
    )
    adlar, _, _ = _ayri_adlar(tmp_path, plan)

    assert adlar == [f"EK-{n:02d}_Belge.pdf" for n in range(1, 13)], adlar
    assert sorted(adlar) == adlar
    for ad in adlar:
        _ad_denetle(ad)


def test_yuzuncu_ekte_uc_haneli_dolgu(tmp_path):
    """Ekler 7 ve 100 → genişlik 3: "EK-007_…", "EK-100_…"."""
    a = _pdf(tmp_path / "y7.pdf")
    b = _pdf(tmp_path / "y100.pdf")
    plan = ExportPlan(items=[_oge(7, 1, 1, a, "Yedinci Ek"), _oge(100, 1, 1, b, "Yüzüncü Ek")])

    adlar, _, _ = _ayri_adlar(tmp_path, plan)
    assert adlar == ["EK-007_Yedinci_Ek.pdf", "EK-100_Yuzuncu_Ek.pdf"], adlar
    assert sorted(adlar) == adlar


def test_ozel_kalip_kendi_belirtecini_korur(tmp_path):
    """Kullanıcı "{annex_number:03d}" yazdıysa biz dolgu UYGULAMAYIZ (int geçer, hata yok)."""
    a = _pdf(tmp_path / "k2.pdf")
    b = _pdf(tmp_path / "k10.pdf")
    plan = ExportPlan(items=[_oge(2, 1, 1, a, "İkinci Ek"), _oge(10, 1, 1, b, "Onuncu Ek")])

    adlar, _, _ = _ayri_adlar(tmp_path, plan, desen="EK-{annex_number:03d}_{slug}.pdf")
    assert adlar == ["EK-002_Ikinci_Ek.pdf", "EK-010_Onuncu_Ek.pdf"], adlar


def test_dolgulu_adda_yer_imi_dolgusuz_kalir(tmp_path):
    """Sıfır dolgusu YALNIZ dosya adına uygulanır; dosya içi yer imi "EK-2 — …" kalır."""
    a = _pdf(tmp_path / "z2.pdf", sayfa_sayisi=1)
    b = _pdf(tmp_path / "z10.pdf", sayfa_sayisi=1)
    plan = ExportPlan(items=[_oge(2, 1, 1, a, "İkinci Ek"), _oge(10, 1, 1, b, "Onuncu Ek")])

    adlar, yollar, _ = _ayri_adlar(tmp_path, plan)
    assert adlar == ["EK-02_Ikinci_Ek.pdf", "EK-10_Onuncu_Ek.pdf"]

    d = pymupdf.open(yollar[0])
    try:
        toc = d.get_toc()
    finally:
        d.close()
    assert toc and toc[0][1] == "EK-2 — İkinci Ek", toc


# --------------------------------------------------------------------------- #
# 6) Yasaklı karakterler / benzersizlik (karışık başlıklar)
# --------------------------------------------------------------------------- #


def test_yasakli_karakterler_temizlenir_ve_adlar_benzersiz(tmp_path):
    kaynaklar = [_pdf(tmp_path / f"f{i}.pdf") for i in range(4)]
    basliklar = {
        1: 'A/B:C*D?E"F<G>H|I',
        2: "🔥 Yangın Raporu",
        3: "...---...",
        4: "Şirket Sözleşmesi Ğİ",
    }
    plan = ExportPlan(
        items=[_oge(n, 1, 1, kaynaklar[i], basliklar[n]) for i, n in enumerate(sorted(basliklar))]
    )
    adlar, _, _ = _ayri_adlar(tmp_path, plan, basliklar=basliklar)

    assert len(adlar) == 4
    assert len(set(adlar)) == 4, f"benzersiz değil: {adlar}"
    for ad in adlar:
        _ad_denetle(ad)

    # Yasaklı karakterler slugify aşamasında atılır, ayırıcı karakterler adı bozmaz.
    assert ux.slugify('A/B:C*D?E"F<G>H|I') == "ABCDEFGHI"
    assert ux.slugify("...---...") == "Ek"  # tamamen boşalan başlık yedek ada düşer

    # Kalıbın kendisi yasaklı karakter içerirse ad temizlenir (alt klasöre kaçmaz).
    adlar2, yollar2, cfg = _ayri_adlar(
        tmp_path / "kalip", ExportPlan(items=[_oge(3, 1, 1, kaynaklar[0], "Deneme")]),
        basliklar={3: "Deneme"}, desen="EK-{annex_number}/{slug}.pdf",
    )
    assert adlar2 == ["EK-3_Deneme.pdf"]
    _ad_denetle(adlar2[0])
    assert yollar2[0].parent == (tmp_path / "kalip" / "out" / cfg.separate_subdir).resolve()
