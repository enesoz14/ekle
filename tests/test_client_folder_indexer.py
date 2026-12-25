"""client_folder_indexer testleri."""
from __future__ import annotations

import zipfile
from pathlib import Path

import pymupdf
import pytest

from src.models.schemas import ClientDocument, FileType
from src.parsers import client_folder_indexer as cfi
from src.parsers.client_folder_indexer import ensure_pdf, index_client_folder, pdf_path_for

ROOT = Path(__file__).resolve().parents[1]
CLIENT = ROOT / "test_data" / "client_folder"
needs_tess = pytest.mark.skipif(not cfi.tesseract_available(), reason="Tesseract yok")


@pytest.fixture(scope="module")
def indexed(tmp_path_factory):
    work = tmp_path_factory.mktemp("work")
    return index_client_folder(CLIENT, work), work


def _by_name(docs):
    return {d.original_name: d for d in docs}


def test_sample_folder_structure(indexed):
    docs, _ = indexed
    by = _by_name(docs)
    assert set(by) == {"kira_sozlesmesi.pdf", "ihtar_ve_dekont_birlesik.pdf", "invoice_INV-2024-117.pdf",
                       "faturalar.zip", "invoice_INV-2024-118.pdf", "taranmis_makbuz_egik.pdf", "vekaletname.pdf"}
    z = by["faturalar.zip"]
    assert z.file_type == FileType.ZIP and z.page_count == 0
    child = by["invoice_INV-2024-118.pdf"]
    assert child.parent_id == z.id and child.page_count == 1
    assert by["kira_sozlesmesi.pdf"].page_count == 2
    assert all(d.sha256 and d.size_bytes > 0 for d in docs)
    assert not any(d.errors for d in docs if d.original_name != "taranmis_makbuz_egik.pdf")


def test_language_detection(indexed):
    by = _by_name(indexed[0])
    assert by["invoice_INV-2024-117.pdf"].language == "en"
    assert by["invoice_INV-2024-118.pdf"].language == "en"
    assert by["kira_sozlesmesi.pdf"].language == "tr"


def test_text_layer_pages_not_ocrd(indexed):
    by = _by_name(indexed[0])
    assert "KİRA SÖZLEŞMESİ" in by["kira_sozlesmesi.pdf"].pages[0].text
    assert not any(p.ocr_applied for p in by["kira_sozlesmesi.pdf"].pages)


@needs_tess
def test_scanned_receipt_ocr_and_deskew(indexed):
    p = _by_name(indexed[0])["taranmis_makbuz_egik.pdf"].pages[0]
    assert p.ocr_applied and "MAKBUZ" in p.text.upper()
    assert abs(abs(p.deskew_angle) - 4.0) <= 1.5
    assert p.rotation_applied == 0
    assert p.ocr_confidence and p.ocr_confidence > 50


@needs_tess
def test_orientation_detection_upside_down(tmp_path):
    src = pymupdf.open(str(CLIENT / "taranmis_makbuz_egik.pdf"))
    page = src[0]
    xref = page.get_images()[0][0]
    pix = pymupdf.Pixmap(src, xref)
    from PIL import Image

    img = Image.frombytes("L" if pix.n == 1 else "RGB", (pix.width, pix.height), pix.samples)
    img.rotate(180).save(tmp_path / "ters.png")
    docs = index_client_folder(tmp_path, tmp_path / "w")
    pg = docs[0].pages[0]
    assert pg.rotation_applied == 180
    assert "MAKBUZ" in pg.text.upper()


def test_skips_hidden_and_temp(tmp_path):
    f = tmp_path / "c"
    f.mkdir()
    for n in ("~$gecici.docx", ".gitkeep", "Thumbs.db", ".gizli.pdf", "notlar.txt"):
        (f / n).write_bytes(b"x")
    assert index_client_folder(f, tmp_path / "w") == []


def test_corrupt_file_does_not_abort(tmp_path):
    f = tmp_path / "c"
    f.mkdir()
    (f / "bozuk.pdf").write_bytes(b"not a pdf")
    (f / "iyi.pdf").write_bytes((CLIENT / "vekaletname.pdf").read_bytes())
    docs = _by_name(index_client_folder(f, tmp_path / "w"))
    assert docs["bozuk.pdf"].errors
    assert docs["iyi.pdf"].page_count == 1


def test_zip_slip_blocked(tmp_path):
    f = tmp_path / "c"
    f.mkdir()
    with zipfile.ZipFile(f / "kotu.zip", "w") as z:
        z.writestr("../../kacak.pdf", (CLIENT / "vekaletname.pdf").read_bytes())
        z.writestr("/abs.pdf", b"x")
        z.writestr("ok/iyi.pdf", (CLIENT / "vekaletname.pdf").read_bytes())
    docs = index_client_folder(f, tmp_path / "w")
    names = {d.original_name for d in docs}
    assert names == {"kotu.zip", "iyi.pdf"}
    assert not (tmp_path / "kacak.pdf").exists()
    assert any("güvensiz" in e or "zip-slip" in e for e in docs[0].errors)


def test_zip_bomb_limits(tmp_path, monkeypatch):
    monkeypatch.setattr(cfi, "MAX_ZIP_FILE_BYTES", 1000)
    f = tmp_path / "c"
    f.mkdir()
    with zipfile.ZipFile(f / "b.zip", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("buyuk.pdf", b"\0" * 50_000)
    docs = index_client_folder(f, tmp_path / "w")
    assert len(docs) == 1 and any("sınır" in e for e in docs[0].errors)


def test_nested_zip_and_eml(tmp_path):
    from email.message import EmailMessage

    f = tmp_path / "c"
    f.mkdir()
    msg = EmailMessage()
    msg["Subject"] = "Fatura ektedir"
    msg["From"] = "a@example.com"
    msg["To"] = "b@example.com"
    msg.set_content("Merhaba, vekaletname ektedir.")
    msg.add_attachment((CLIENT / "vekaletname.pdf").read_bytes(), maintype="application", subtype="pdf",
                       filename="vekalet_eki.pdf")
    (f / "mesaj.eml").write_bytes(bytes(msg))
    docs = index_client_folder(f, tmp_path / "w")
    eml = next(d for d in docs if d.file_type == FileType.EML)
    att = next(d for d in docs if d.original_name == "vekalet_eki.pdf")
    # e-postanın kendisi de delil: başlık + gövde PDF'e işlenir (sayfa taşıyan belge), ekleri ayrı belge olur
    assert eml.page_count >= 1 and "vekaletname ektedir" in eml.pages[0].text
    assert pdf_path_for(eml, tmp_path / "w").exists()
    assert att.parent_id == eml.id and att.page_count == 1


def test_ensure_pdf_image_docx_udf(tmp_path):
    from docx import Document
    from PIL import Image, ImageDraw

    f = tmp_path / "c"
    f.mkdir()
    img = Image.new("RGB", (400, 300), "white")
    ImageDraw.Draw(img).text((20, 20), "HELLO", fill="black")
    img.save(f / "resim.png")
    d = Document()
    d.add_paragraph("Kira sözleşmesi örnek ğüşiöç")
    t = d.add_table(rows=1, cols=2)
    t.rows[0].cells[0].text = "A"
    t.rows[0].cells[1].text = "Tablo hücresi"
    d.save(f / "belge.docx")
    with zipfile.ZipFile(f / "dilekce.udf", "w") as z:
        z.writestr("content.xml", "<template><content><![CDATA[UDF satırı bir\nUDF satırı iki]]></content></template>")
    docs = _by_name(index_client_folder(f, tmp_path / "w", ocr=False))
    for name in ("resim.png", "belge.docx", "dilekce.udf"):
        doc = docs[name]
        pdf = pdf_path_for(doc, tmp_path / "w")
        assert pdf == tmp_path / "w" / "pdf" / f"{doc.id}.pdf" and pdf.exists()
        assert ensure_pdf(doc, tmp_path / "w") == pdf
        assert doc.page_count == 1 and doc.path.suffix != ".pdf"
    assert "Tablo hücresi" in docs["belge.docx"].pages[0].text
    assert "UDF satırı iki" in docs["dilekce.udf"].pages[0].text


def test_pdf_path_for_pdf_is_original(indexed):
    docs, work = indexed
    d = _by_name(docs)["vekaletname.pdf"]
    assert pdf_path_for(d, work) == d.path


def test_find_unsupported_files_bos_klasor(tmp_path):
    """2.2a: desteklenen dosya yoksa uyarı listesi boş."""
    f = tmp_path / "bos"
    f.mkdir()
    assert cfi.find_unsupported_files(f) == []
    # yalnız sistem dosyaları da boş liste verir (is_skipped)
    (f / "Thumbs.db").write_bytes(b"yapay")
    (f / "~$taslak.docx").write_bytes(b"yapay")
    assert cfi.find_unsupported_files(f) == []


def test_find_unsupported_files_ic_ice_klasor(tmp_path):
    """2.2a: alt klasörler de taranır; desteklenen türler listeye girmez."""
    kok = tmp_path / "kok"
    alt = kok / "alt" / "daha_derin"
    alt.mkdir(parents=True)
    (kok / "tablo.xlsx").write_bytes(b"yapay")
    (alt / "foto.heic").write_bytes(b"yapay")
    (alt / "sozlesme.pdf").write_bytes((CLIENT / "vekaletname.pdf").read_bytes())
    (alt / "Thumbs.db").write_bytes(b"yapay")

    bulunan = cfi.find_unsupported_files(kok)
    # indekslemedeki yürüyüş sırası: önce kök dosyaları (alfabetik), sonra alt klasörler
    assert [p.name for p in bulunan] == ["tablo.xlsx", "foto.heic"]
    assert all(p.exists() for p in bulunan)
    # desteklenen tür indekse girer, uyarı listesine girmez
    assert "sozlesme.pdf" not in {p.name for p in bulunan}


# --------------------------------------------------------------------------- #
# 2.9a — birebir aynı belgeleri gruplama (saf fonksiyon, dosya okumaz)
# --------------------------------------------------------------------------- #


def _sahte_doc(ad: str, sha256: str, boyut: int = 1024) -> ClientDocument:
    """Diskte olmayan yapay belge (find_duplicate_groups dosya okumaz)."""
    return ClientDocument(path=Path("/yapay") / ad, original_name=ad, file_type=FileType.PDF,
                          sha256=sha256, size_bytes=boyut)


def test_ayni_iki_belge_tek_grup_verir():
    a = _sahte_doc("a.pdf", "a" * 64)
    b = _sahte_doc("b.pdf", "a" * 64)
    gruplar = cfi.find_duplicate_groups([a, b])
    assert len(gruplar) == 1
    assert [d.original_name for d in gruplar[0]] == ["a.pdf", "b.pdf"]


def test_uc_ayni_belge_tek_grup_uc_uye():
    docs = [_sahte_doc(f"{i}.pdf", "c" * 64) for i in range(3)]
    gruplar = cfi.find_duplicate_groups(docs)
    assert len(gruplar) == 1
    assert [d.original_name for d in gruplar[0]] == ["0.pdf", "1.pdf", "2.pdf"]


def test_sha256_bos_olan_belgeler_gruplanmaz():
    """Okunamayan (sha256 boş) belgeler ya da 0 baytlık dosyalar kopya sayılmaz."""
    bos_sha = [_sahte_doc("x.pdf", ""), _sahte_doc("y.pdf", "")]
    sifir_bayt = [_sahte_doc("p.pdf", "d" * 64, boyut=0), _sahte_doc("q.pdf", "d" * 64, boyut=0)]
    assert cfi.find_duplicate_groups(bos_sha) == []
    assert cfi.find_duplicate_groups(sifir_bayt) == []
    assert cfi.find_duplicate_groups([]) == []


def test_farkli_icerik_gruplanmaz():
    docs = [_sahte_doc("a.pdf", "e" * 64), _sahte_doc("b.pdf", "f" * 64),
            _sahte_doc("c.pdf", "e" * 64)]
    gruplar = cfi.find_duplicate_groups(docs)
    assert len(gruplar) == 1
    assert [d.original_name for d in gruplar[0]] == ["a.pdf", "c.pdf"]
    assert all(len(g) >= 2 for g in gruplar)
