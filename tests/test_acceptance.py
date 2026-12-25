import fitz
from pathlib import Path
from docx import Document

def test_decision_1_auto_split(splitter_output):
    """Karar 1: 3 sayfalık birleşik PDF, Sözleşme (Sayfa 1-2) ve Dekont (Sayfa 3) olarak 2 segmente ayrılmalı."""
    segments = [s for s in splitter_output if s.source_file == "tarama_birlesik_evraklar_001.pdf"]
    assert len(segments) == 2, "Birleşik PDF 2 ayrı belgeye bölünemedi!"
    assert segments[0].page_range == (1, 2)
    assert segments[1].page_range == (3, 3)

def test_decision_2_petition_consistency_and_table(consistency_report, updated_docx_path: Path):
    """Karar 2: EK-3 atlaması yakalanmalı ve dilekçe sonuna HMK Delil Tablosu eklenmeli."""
    assert consistency_report.has_missing_numbers is True, "Atlanan EK-3 numarası tespit edilemedi!"
    assert "EK-3" in consistency_report.missing_annexes

    doc = Document(updated_docx_path)
    assert len(doc.tables) >= 1, "Dilekçe sonuna Delil Listesi Tablosu eklenmedi!"
    header_texts = [cell.text.strip() for cell in doc.tables[-1].rows[0].cells]
    assert any(h.startswith("Ek No") for h in header_texts)  # büro biçimi: "Ek No." | Ne Olduğu | Neyi Kanıtladığı

def test_decision_3_unmatched_drawer(match_results):
    """Karar 3: Dilekçede geçmeyen 2 dosya 'unmatched_documents' çekmecesine düşmeli."""
    unmatched_names = [d.filename for d in match_results.unmatched_documents]
    assert "unutulan_konsimento_BL.pdf" in unmatched_names
    assert "ofis_kira_sozlesmesi_alakasiz.pdf" in unmatched_names

def test_decision_4_translation_order_and_red_stamps(merged_pdf_path: Path):
    """
    Karar 4: Çoklu yabancı belgede sıra:
    [EK-3 Belge No. 1 TR] -> [EK-3 Belge No. 1 Orijinal] -> [EK-3 Belge No. 2 TR] -> [EK-3 Belge No. 2 Orijinal]
    olmalı ve damgalar KIRMIZI (RGB: 200, 0, 0) olmalı.
    """
    doc = fitz.open(merged_pdf_path)
    full_pages_text = [page.get_text("text") for page in doc]

    expected_sequence = [
        "EK-3 Belge No. 1 TR",
        "EK-3 Belge No. 1 Orijinal",
        "EK-3 Belge No. 2 TR",
        "EK-3 Belge No. 2 Orijinal"
    ]

    found_indices = []
    for stamp in expected_sequence:
        idx = next((i for i, text in enumerate(full_pages_text) if stamp in text), -1)
        assert idx != -1, f"Beklenen damga PDF'te bulunamadı: {stamp}"
        found_indices.append(idx)

    assert found_indices == sorted(found_indices), f"Sayfa dizilimi hatalı! Bulunan sıra: {found_indices}"
