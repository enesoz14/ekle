"""test_data/ altına alt ajanların kendi kendini test edebileceği örnek dosyaları üretir.

Kasıtlı hatalar (dilekçe):
    * EK-1 iki farklı belgeye verilmiş (kira sözleşmesi + ihtarname)  -> DUPLICATE_NUMBER
    * EK-2 atlanıp EK-3'e geçilmiş                                  -> SKIPPED_NUMBER
    * Banka dekontuna yalnız doğal dille atıf var ("ekinde sunulan")
    * Dilekçe sonunda delil TABLOSU yok (sadece düz liste)

Müvekkil klasörü:
    kira_sozlesmesi.pdf            TR, 2 sayfa                          -> EK-1
    ihtar_ve_dekont_birlesik.pdf   TR, 2 sayfa: s1 ihtarname, s2 dekont  -> auto-split testi
    invoice_INV-2024-117.pdf       EN fatura, 12.04.2024, 15.000 USD    -> EK-3 Belge No. 1 (çeviri)
    faturalar.zip                  içinde EN fatura INV-2024-118        -> EK-3 Belge No. 2 (çeviri)
    taranmis_makbuz_egik.pdf       yalnız görüntü, ~4° eğik              -> OCR + deskew testi
    vekaletname.pdf                dilekçede geçmiyor                   -> Açıkta Kalan Belgeler

Kullanım:  .venv\\Scripts\\python.exe scripts\\make_test_data.py
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pymupdf as fitz
from docx import Document
from docx.shared import Pt
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1] / "test_data"
CLIENT = ROOT / "client_folder"
# Segoe UI: Arial/Times'ta boşluk glifi get_text()'te U+00A0 olarak çıkıyor.
FONT = Path(r"C:\Windows\Fonts\segoeui.ttf")
FONT_BOLD = Path(r"C:\Windows\Fonts\segoeuib.ttf")
if not FONT.exists():     # Mac
    FONT = Path("/System/Library/Fonts/Supplemental/Arial.ttf")
    FONT_BOLD = Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf")

A4 = fitz.paper_rect("a4")
MARGIN = 60


def _text_page(doc: fitz.Document, title: str, body: str) -> None:
    page = doc.new_page(width=A4.width, height=A4.height)
    page.insert_font(fontname="ar", fontfile=str(FONT))
    page.insert_font(fontname="arb", fontfile=str(FONT_BOLD))
    page.insert_textbox(
        fitz.Rect(MARGIN, MARGIN, A4.width - MARGIN, MARGIN + 40), title,
        fontname="arb", fontsize=15, align=fitz.TEXT_ALIGN_CENTER,
    )
    rc = page.insert_textbox(
        fitz.Rect(MARGIN, MARGIN + 55, A4.width - MARGIN, A4.height - MARGIN), body,
        fontname="ar", fontsize=10.5, lineheight=1.35,
    )
    if rc < 0:
        raise RuntimeError(f"'{title}' metni sayfaya sığmadı ({rc})")


def _pdf(pages: list[tuple[str, str]]) -> bytes:
    doc = fitz.open()
    for title, body in pages:
        _text_page(doc, title, body)
    doc.subset_fonts()
    data = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return data


# --------------------------------------------------------------------------- #
# İçerikler
# --------------------------------------------------------------------------- #

KIRA_1 = """İşbu Kira Sözleşmesi 01.03.2024 tarihinde, bir tarafta ACME Gayrimenkul A.Ş. (Kiraya Veren) ile diğer tarafta Delta Lojistik Ltd. Şti. (Kiracı) arasında aşağıdaki şartlarla akdedilmiştir.

Madde 1 - Kiralanan: İstanbul ili, Kadıköy ilçesi, Moda Mahallesi, Bahariye Caddesi No: 12 adresindeki depo.

Madde 2 - Süre: Kira süresi 01.03.2024 tarihinden başlamak üzere 1 (bir) yıldır.

Madde 3 - Kira Bedeli: Aylık kira bedeli 85.000 TL olup her ayın 5'inde peşin ödenir.

Madde 4 - Depozito: Kiracı 170.000 TL depozitoyu sözleşme tarihinde ödemiştir."""

KIRA_2 = """Madde 5 - Temerrüt: Kira bedelinin iki ay üst üste ödenmemesi halinde Kiraya Veren sözleşmeyi feshedebilir.

Madde 6 - Yetkili Mahkeme: İşbu sözleşmeden doğacak uyuşmazlıklarda İstanbul Anadolu Mahkemeleri ve İcra Daireleri yetkilidir.

Madde 7 - İşbu sözleşme 7 maddeden ibaret olup iki nüsha halinde imza altına alınmıştır.


KİRAYA VEREN                                                   KİRACI
ACME Gayrimenkul A.Ş.                                         Delta Lojistik Ltd. Şti."""

IHTAR = """Beyoğlu ... Noterliği
Yevmiye No: 11823          Tarih: 05.04.2024

KEŞİDECİ   : ACME Gayrimenkul A.Ş.
MUHATAP    : Delta Lojistik Ltd. Şti.

Taraflar arasındaki 01.03.2024 tarihli kira sözleşmesi uyarınca ödenmesi gereken Mart ve Nisan 2024 aylarına ait toplam 170.000 TL kira bedeli ödenmemiştir.

İşbu ihtarnamenin tebliğinden itibaren 30 gün içinde borcun ödenmesi, aksi halde TBK m. 315 uyarınca sözleşmenin feshedileceği ve tahliye davası açılacağı ihtar olunur."""

DEKONT = """T. ÖRNEK BANKASI A.Ş.
HESAP HAREKETİ / DEKONT

İşlem Tarihi     : 18.04.2024
Gönderen         : Delta Lojistik Ltd. Şti.
Alıcı            : ACME Gayrimenkul A.Ş.
IBAN             : TR00 0000 0000 0000 0000 0000 00
Tutar            : 85.000,00 TL
Açıklama         : Mart 2024 kira bedeli

Bu dekont elektronik ortamda üretilmiştir."""


def _invoice(no: str, date: str, amount: str, items: list[tuple[str, str]]) -> str:
    lines = "\n".join(f"  - {desc:<45} {amt}" for desc, amt in items)
    return f"""Northwind Trading LLC
1200 Harbor Blvd, Newark, NJ 07102, USA

Invoice No : {no}
Date       : {date}
Bill To    : Delta Lojistik Ltd. Şti., Istanbul, Turkey

Description
{lines}

TOTAL AMOUNT DUE: {amount}

Payment terms: Net 30 days. Late payments are subject to a 1.5% monthly interest charge.
This invoice is governed by the laws of the State of New Jersey."""


VEKALET = """Ben, ACME Gayrimenkul A.Ş. adına yetkili Ahmet Yılmaz, şirketimizin her türlü dava ve takiplerini yürütmek üzere Av. Mehmet Demir'i vekil tayin ettim.

Vekil; dava açmaya, davayı takip etmeye, feragat ve kabule, sulh olmaya, ahzu kabza yetkilidir.

Tarih: 10.01.2024"""


# --------------------------------------------------------------------------- #
# Üreticiler
# --------------------------------------------------------------------------- #


def make_scanned_receipt(path: Path) -> None:
    """Metin katmanı olmayan, 4° eğik 'taranmış' makbuz."""
    w, h = 1240, 1754  # A4 @150dpi
    img = Image.new("L", (w, h), 245)
    d = ImageDraw.Draw(img)
    f_title = ImageFont.truetype(str(FONT_BOLD), 46)
    f_body = ImageFont.truetype(str(FONT), 32)
    d.text((w // 2, 160), "TAHSİLAT MAKBUZU", font=f_title, fill=20, anchor="mm")
    body = [
        "Makbuz No   : 2024/0457",
        "Tarih       : 22.04.2024",
        "Tahsil Eden : ACME Gayrimenkul A.Ş.",
        "Ödeyen      : Delta Lojistik Ltd. Şti.",
        "Tutar       : 25.000,00 TL (Yirmibeşbin TL)",
        "Açıklama    : Nisan 2024 kirasına mahsuben kısmi ödeme",
    ]
    for i, line in enumerate(body):
        d.text((140, 320 + i * 70), line, font=f_body, fill=30)
    img = img.rotate(4, resample=Image.BICUBIC, expand=False, fillcolor=245)
    buf = io.BytesIO()
    img.save(buf, format="PNG")

    doc = fitz.open()
    page = doc.new_page(width=A4.width, height=A4.height)
    page.insert_image(page.rect, stream=buf.getvalue())
    doc.save(path, garbage=3, deflate=True)
    doc.close()


def make_petition(path: Path) -> None:
    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Times New Roman"
    style.font.size = Pt(12)

    def p(text: str, bold: bool = False, center: bool = False) -> None:
        para = doc.add_paragraph()
        run = para.add_run(text)
        run.bold = bold
        if center:
            para.alignment = 1

    p("İSTANBUL ANADOLU ( ) SULH HUKUK MAHKEMESİ'NE", bold=True, center=True)
    p("")
    p("DAVACI       : ACME Gayrimenkul A.Ş.")
    p("VEKİLİ       : Av. Mehmet Demir")
    p("DAVALI       : Delta Lojistik Ltd. Şti.")
    p("KONU         : Kira alacağının tahsili ve tahliye talebimizden ibarettir.")
    p("")
    p("AÇIKLAMALAR", bold=True, center=True)
    p("1. Müvekkil şirket ile davalı arasında 01.03.2024 tarihli Kira Sözleşmesi (EK-1) "
      "akdedilmiş olup aylık kira bedeli 85.000 TL olarak kararlaştırılmıştır.")
    p("2. Davalı, Mart ve Nisan 2024 aylarına ait kira bedellerini ödememiş; bunun üzerine "
      "Beyoğlu ... Noterliği'nin 05.04.2024 tarih ve 11823 yevmiye numaralı ihtarnamesi (EK-1) "
      "ile davalı temerrüde düşürülmüştür.")
    p("3. Davalı, kiralananda yaptığı tadilat masraflarını kira borcundan mahsup ettiğini ileri "
      "sürmekte ise de, dayanak gösterdiği 12.04.2024 tarihli toplam 15.000 USD tutarlı "
      "faturalar (EK-3) müvekkil ile ilgisi bulunmayan yabancı bir şirket tarafından düzenlenmiştir.")
    p("4. Davalı tarafından yalnızca Mart 2024 kirasına ilişkin 85.000 TL ödendiği, dilekçemiz "
      "ekinde sunulan 18.04.2024 tarihli banka dekontundan anlaşılmaktadır. Bu ödeme de "
      "süresinden sonra yapılmıştır.")
    p("5. Açıklanan nedenlerle TBK m. 315 uyarınca tahliye ve ödenmeyen kira bedellerinin "
      "tahsili için işbu davayı açma zorunluluğu doğmuştur.")
    p("")
    p("HUKUKİ SEBEPLER : TBK m. 299 vd., m. 315, HMK ve ilgili mevzuat.", bold=True)
    p("")
    p("DELİLLER :", bold=True)
    p("1. Kira Sözleşmesi")
    p("2. İhtarname")
    p("3. Faturalar")
    p("4. Banka dekontu")
    p("5. Tanık, bilirkişi incelemesi, keşif, yemin ve her türlü yasal delil.")
    p("")
    p("SONUÇ VE İSTEM : Yukarıda açıklanan nedenlerle davanın kabulü ile kiralananın tahliyesine, "
      "170.000 TL kira alacağının temerrüt tarihinden itibaren işleyecek yasal faiziyle birlikte "
      "davalıdan tahsiline, yargılama giderleri ve vekalet ücretinin davalıya yükletilmesine karar "
      "verilmesini vekaleten saygılarımızla arz ve talep ederiz. 16.10.2026", bold=False)
    p("")
    p("Davacı Vekili\nAv. Mehmet Demir")
    doc.save(path)


def main() -> None:
    CLIENT.mkdir(parents=True, exist_ok=True)
    for f in CLIENT.iterdir():
        if f.is_file() and f.name != ".gitkeep":
            f.unlink()

    make_petition(ROOT / "dilekce_ornek.docx")

    (CLIENT / "kira_sozlesmesi.pdf").write_bytes(
        _pdf([("KİRA SÖZLEŞMESİ", KIRA_1), ("KİRA SÖZLEŞMESİ (devam)", KIRA_2)])
    )
    (CLIENT / "ihtar_ve_dekont_birlesik.pdf").write_bytes(
        _pdf([("İHTARNAME", IHTAR), ("BANKA DEKONTU", DEKONT)])
    )
    (CLIENT / "invoice_INV-2024-117.pdf").write_bytes(_pdf([(
        "COMMERCIAL INVOICE",
        _invoice("INV-2024-117", "April 12, 2024", "USD 9,000.00", [
            ("Warehouse flooring renovation", "USD 6,500.00"),
            ("Electrical installation works", "USD 2,500.00"),
        ]),
    )]))
    inv2 = _pdf([(
        "COMMERCIAL INVOICE",
        _invoice("INV-2024-118", "April 12, 2024", "USD 6,000.00", [
            ("Loading dock door replacement", "USD 4,200.00"),
            ("Painting and finishing", "USD 1,800.00"),
        ]),
    )])
    with zipfile.ZipFile(CLIENT / "faturalar.zip", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("invoice_INV-2024-118.pdf", inv2)
    make_scanned_receipt(CLIENT / "taranmis_makbuz_egik.pdf")
    (CLIENT / "vekaletname.pdf").write_bytes(_pdf([("VEKALETNAME", VEKALET)]))

    for f in sorted(ROOT.rglob("*")):
        if f.is_file() and f.name != ".gitkeep":
            print(f"{f.relative_to(ROOT)}  ({f.stat().st_size:,} B)")


if __name__ == "__main__":
    main()
