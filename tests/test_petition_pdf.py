"""PDF (metinli / taranmış) ve UDF dilekçe okuma testleri — yapay üretilmiş dilekçelerle (scripts/sentetik)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.sentetik import dilekce as dk  # noqa: E402
from src.parsers import client_folder_indexer as idx  # noqa: E402
from src.parsers.petition_analyzer import (  # noqa: E402
    UDF_EMPTY_MSG,
    analyze_petition,
    fix_ocr_annex_labels,
    read_petition,
)

needs_font = pytest.mark.skipif(dk.font_file() is None, reason="Türkçe karakterli yazı tipi yok")
needs_ocr = pytest.mark.skipif(not idx.tesseract_available() or dk.font_file() is None,
                               reason="Tesseract / yazı tipi yok")


def petition_paras(tag=lambda n: f"(Ek-{n})") -> list[str]:
    """Üç ekli, birkaç sayfaya yayılan yapay dilekçe."""
    filler = ("Davacı müvekkil, davalının sözleşmeye aykırı davranışı nedeniyle bilirkişi incelemesinde "
              "tespit edilen zararın tazminini talep etmekte olup bu husus dosya kapsamındaki belgelerle "
              "sabittir. ") * 4
    return [
        "17. ASLİYE TİCARET MAHKEMESİ'NE",
        "DAVACI : KİMYA MERKEZ SAN. VE TİC. LTD. ŞTİ.",
        "DAVALI : MERİN PTE LTD.",
        "KONU : Beyanlarımızın sunumudur.",
        "AÇIKLAMALAR",
        filler,
        f"Taraflar arasındaki satış sözleşmesi 09.03.2021 tarihinde imzalanmıştır {tag(1)}.",
        filler,
        f"Yükün kalitesine ilişkin analiz sertifikası ise ekte sunulmuştur {tag(2)}.",
        filler,
        f"Zarar kalemlerini gösteren fatura 05.07.2021 tarihlidir {tag(3)}.",
        filler,
        "SONUÇ VE İSTEM : Yukarıda arz edilen nedenlerle davanın kabulüne karar verilmesini saygıyla talep ederiz.",
        "Davacı Vekili Av. Ali Veli",
    ]


def annex_numbers(path: Path) -> list[int]:
    a = analyze_petition(path, use_llm=False, ocr_quotes=False)
    return sorted({x.annex_number for x in a.annexes})


# --- (a) metinli PDF -----------------------------------------------------------------------------------------

@needs_font
def test_text_pdf_petition(tmp_path):
    pdf = dk.write_text_pdf(petition_paras(), tmp_path / "dilekce.pdf")
    paras, ftype, has_table = read_petition(pdf)
    assert ftype.value.lower() == "pdf" and not has_table
    assert annex_numbers(pdf) == [1, 2, 3]


@needs_font
def test_text_pdf_evidence_table_detected(tmp_path):
    paras = petition_paras() + ["HUKUKİ DELİLLER VE EKLER TABLOSU", "Ek No | Belge Niteliği | İspat Konusu",
                                "1 | Satış sözleşmesi | Sözleşme ilişkisi"]
    pdf = dk.write_text_pdf(paras, tmp_path / "dilekce.pdf")
    assert read_petition(pdf)[2] is True


# --- (b) taranmış (görüntü) PDF ------------------------------------------------------------------------------

@needs_ocr
def test_scanned_pdf_petition_ocr(tmp_path):
    pdf = dk.write_scanned_pdf(petition_paras(), tmp_path / "tarama.pdf", seed=3, skew=3.0)
    import pymupdf

    with pymupdf.open(pdf) as d:
        assert sum(len(p.get_text().strip()) for p in d) == 0, "tarama PDF'inde metin katmanı olmamalı"
    paras, _, _ = read_petition(pdf)
    assert any("sözleşme" in p.lower() for p in paras)
    assert annex_numbers(pdf) == [1, 2, 3]


# --- (c) OCR hatalı ek etiketleri ----------------------------------------------------------------------------

@pytest.mark.parametrize("raw,want", [
    ("(Ek-l)", "(Ek-1)"), ("(EK-I)", "(EK-1)"), ("(EK-|)", "(EK-1)"), ("(Ek-l1)", "(Ek-11)"),
    ("Ek - 2", "Ek - 2"), ("Bkz.- 3", "Bkz. - 3"), ("dilekçeye 005 olarak sunulmuştur", "dilekçeye Ek-5 olarak sunulmuştur"),
])
def test_fix_ocr_annex_labels(raw, want):
    assert fix_ocr_annex_labels(raw) == want


@pytest.mark.parametrize("text", ["Ekim ayında", "ekle ve çıkar", "Ek Yol", "ekler listesi", "ek bilgi: I. Madde",
                                  "Eki 1 adet", "tekil lI kelimesi", "Ankara 1.234,00 TL"])
def test_fix_ocr_annex_labels_leaves_normal_text(text):
    assert fix_ocr_annex_labels(text) == text


@needs_font
def test_pdf_petition_with_ocr_noise_labels(tmp_path):
    tags = {1: "(Ek-l)", 2: "(EK - 2)", 3: "(Ek—3)"}
    pdf = dk.write_text_pdf(petition_paras(lambda n: tags[n]), tmp_path / "gurultulu.pdf")
    assert annex_numbers(pdf) == [1, 2, 3]
    pdf2 = dk.write_text_pdf(petition_paras(lambda n: {1: "(EK-I)", 2: "(EK-2)", 3: "(EK-3)"}[n]),
                             tmp_path / "gurultulu2.pdf")
    assert annex_numbers(pdf2) == [1, 2, 3]


# --- (d) UDF -------------------------------------------------------------------------------------------------

def test_empty_udf_shell_gives_clear_error(tmp_path):
    udf = dk.write_empty_udf(tmp_path / "bos.udf")
    with pytest.raises(ValueError) as e:
        read_petition(udf)
    assert str(e.value) == UDF_EMPTY_MSG
    assert "PDF veya Word" in UDF_EMPTY_MSG
    with pytest.raises(ValueError):
        analyze_petition(udf, use_llm=False)


def test_blank_udf_gives_clear_error(tmp_path):
    udf = dk.write_udf([], tmp_path / "bosluk.udf")
    with pytest.raises(ValueError):
        read_petition(udf)


def test_real_udf_petition_still_reads(tmp_path):
    udf = dk.write_udf(petition_paras(), tmp_path / "dilekce.udf")
    assert annex_numbers(udf) == [1, 2, 3]


# --- (e) üst/alt bilgi, sayfa numarası, tireleme -------------------------------------------------------------

@needs_font
def test_header_footer_and_page_numbers_are_not_paragraphs(tmp_path):
    pdf = dk.write_text_pdf(petition_paras(), tmp_path / "dilekce.pdf", header="ÖRNEK AVUKATLIK BÜROSU",
                            footer="Sayfa {n} / {total}")
    import pymupdf

    with pymupdf.open(pdf) as d:
        assert len(d) >= 2
    paras, _, _ = read_petition(pdf)
    joined = "\n".join(paras)
    assert "ÖRNEK AVUKATLIK" not in joined
    assert not any(p.strip().lower().startswith("sayfa") for p in paras)
    assert "Sayfa 1 /" not in joined and "Sayfa 2 /" not in joined
    assert not any(p.strip().isdigit() for p in paras)


@needs_font
def test_line_end_hyphenation_is_joined(tmp_path):
    pdf = dk.write_text_pdf(petition_paras(), tmp_path / "tireli.pdf", hyphenate=True, fontsize=14)
    paras, _, _ = read_petition(pdf)
    joined = " ".join(paras)
    assert "bilir- kişi" not in joined and "bilir-kişi" not in joined
    assert annex_numbers(pdf) == [1, 2, 3]
    # tirelenmiş sözcükler birleşmiş olmalı (art arda iki satır sonu tiresi dahil)
    import re

    plain = re.sub(r"Ek-\d+", "Ek", joined)
    assert not re.search(r"\w- ?\w", plain), re.findall(r".{12}\w- ?\w.{12}", plain)[:3]
    assert joined.count("tazminini") == 16 and joined.count("kapsamındaki") == 16


def test_page_noise_stripped_only_at_page_edges():
    from src.parsers.petition_analyzer import _strip_page_furniture

    pages = [["ÖRNEK", "Birinci sayfa metni burada.", "1. madde metni", "2"],
             ["ÖRNEK", "İkinci sayfa metni.", "3"],
             ["ÖRNEK", "Üçüncü sayfa.", "4"]]
    out = _strip_page_furniture(pages)
    assert out[0] == ["Birinci sayfa metni burada.", "1. madde metni"]
    assert all("ÖRNEK" not in ln for pg in out for ln in pg)
    assert all(not ln.isdigit() for pg in out for ln in pg)


def test_corrupt_pdf_and_udf_give_value_error(tmp_path):
    bad_pdf = tmp_path / "bozuk.pdf"
    bad_pdf.write_bytes(b"%PDF-1.4 bozuk icerik")
    with pytest.raises(ValueError):
        read_petition(bad_pdf)
    bad_udf = tmp_path / "bozuk.udf"
    bad_udf.write_bytes(b"zip degil")
    with pytest.raises(ValueError):
        read_petition(bad_udf)
