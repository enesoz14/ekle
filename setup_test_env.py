import os
from pathlib import Path
import fitz  # PyMuPDF
from docx import Document
from PIL import Image, ImageDraw, ImageFont

BASE_DIR = Path("test_workspace")
CLIENT_DIR = BASE_DIR / "muvekkil_gelen_ham_dosyalar"
OUTPUT_DIR = BASE_DIR / "uyap_cikti_klasoru"

def setup_directories():
    CLIENT_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    print(f"[+] Klasör yapısı oluşturuldu: {BASE_DIR.resolve()}")

def create_mock_petition():
    """
    KARAR 2 TESTİ:
    - Metin içinde kasıtlı numaralandırma hatası var (EK-1, EK-2, ardından EK-3 atlanıp EK-4 yazılmış).
    - Dilekçe sonunda 'Delil Listesi Tablosu' kasıtlı olarak bırakılmamış (Tablo enjeksiyonunu test etmek için).
    """
    doc = Document()
    doc.add_heading("İSTANBUL NÖBETÇİ ASLİYE TİCARET MAHKEMESİ SAYIN BAŞKANLIĞINA", level=1)

    doc.add_paragraph("DAVACI : Marmara Denizcilik ve Dış Ticaret A.Ş.")
    doc.add_paragraph("DAVALI : Global Cargo Logistics Ltd.")
    doc.add_paragraph("KONU   : Navlun ve Demuraj Alacağımızın Tahsili Talebidir.")

    doc.add_heading("AÇIKLAMALAR", level=2)

    doc.add_paragraph(
        "1. Müvekkil şirket ile davalı arasında 12.04.2025 tarihinde deniz aşırı taşıma ve "
        "navlun sözleşmesi imzalanmıştır (EK-1: 12.04.2025 Tarihli Navlun Sözleşmesi). "
        "Sözleşme kapsamında davalı şirkete 45.000 USD avans ödemesi banka yoluyla gönderilmiştir "
        "(EK-2: 14.04.2025 Tarihli 45.000 USD Swift Dekontu)."
    )

    doc.add_paragraph(
        "2. Taşıma sürecinde limanda oluşan bekleme ve ek konteyner masraflarına ilişkin yabancı "
        "liman işletmesi tarafından kesilen iki adet İngilizce fatura müvekkilimizce ödenmiştir "
        "(EK-4: Liman Demuraj ve Konteyner Hizmet Faturaları). [NOT: Burada EK-3 kasıtlı atlanmıştır!]"
    )

    doc.add_paragraph(
        "3. Alacağın ödenmesi için davalıya Beyoğlu 12. Noterliği aracılığıyla 20.05.2025 tarihli "
        "ve 10942 yevmiye numaralı ihtarname keşide edilmiştir (EK-5: Beyoğlu 12. Noterliği İhtarnamesi)."
    )

    doc.add_heading("SONUÇ VE İSTEM", level=2)
    doc.add_paragraph(
        "Yukarıda arz ve izah edilen nedenlerle fazlaya ilişkin haklarımız saklı kalmak kaydıyla "
        "davamızın kabulüne karar verilmesini vekaleten arz ve talep ederiz."
    )

    petition_path = BASE_DIR / "Dava_Dilekcesi_Taslak.docx"
    doc.save(petition_path)
    print(f"[+] Kusurlu test dilekçesi oluşturuldu: {petition_path.name}")

def create_compound_pdf():
    """
    KARAR 1 TESTİ (Auto-Split):
    Müvekkil 3 sayfalık tek bir PDF göndermiştir:
    - Sayfa 1-2: Navlun Sözleşmesi (EK-1)
    - Sayfa 3: 45.000 USD Banka Dekontu (EK-2)
    Ajanın bu PDF'i sayfa geçişlerinden tanıyıp iki ayrı sanal belgeye bölmesi gerekir.
    """
    pdf = fitz.open()

    # Sayfa 1: Sözleşme Başlangıcı
    p1 = pdf.new_page()
    p1.insert_text((50, 70), "DENİZ TAŞIMA VE NAVLUN SÖZLEŞMESİ (Sayfa 1/2)\n\n"
                             "Tarih: 12.04.2025\n"
                             "Taraflar: Marmara Denizcilik A.Ş. ile Global Cargo Logistics Ltd.\n"
                             "Madde 1: İşbu sözleşme deniz yoluyla konteyner taşımacılığını kapsar.", fontsize=12)

    # Sayfa 2: Sözleşme Devamı
    p2 = pdf.new_page()
    p2.insert_text((50, 70), "DENİZ TAŞIMA VE NAVLUN SÖZLEŞMESİ (Sayfa 2/2)\n\n"
                             "Madde 8: Uyuşmazlık halinde İstanbul Ticaret Mahkemeleri yetkilidir.\n"
                             "İmzalar - 12.04.2025", fontsize=12)

    # Sayfa 3: Tamamen farklı bir belge (Dekont)
    p3 = pdf.new_page()
    p3.insert_text((50, 70), "TÜRKİYE İŞ BANKASI A.Ş. - SWIFT ÖDEME DEKONTU\n\n"
                             "İşlem Tarihi: 14.04.2025\n"
                             "Gönderen: Marmara Denizcilik A.Ş.\n"
                             "Alıcı: Global Cargo Logistics Ltd.\n"
                             "Tutar: 45.000,00 USD\n"
                             "Açıklama: 12.04.2025 tarihli sözleşme avans ödemesi.", fontsize=12)

    path = CLIENT_DIR / "tarama_birlesik_evraklar_001.pdf"
    pdf.save(path)
    pdf.close()
    print(f"[+] Birleşik PDF (Sözleşme + Dekont) oluşturuldu: {path.name}")

def create_english_invoices():
    """
    KARAR 4 TESTİ (Çeviri + Çoklu Belge + Kırmızı Damga):
    Aynı ek (Faturalar eki) altında birleşmesi gereken 2 adet İngilizce fatura.
    Beklenen çıktı dizilimi ve sağ üst KIRMIZI damgalar:
      1. EK-3 Belge No. 1 TR -> 2. EK-3 Belge No. 1 Orijinal
      3. EK-3 Belge No. 2 TR -> 4. EK-3 Belge No. 2 Orijinal
    """
    invoices = [
        ("IMG_9921_inv1.pdf", "COMMERCIAL INVOICE #INV-2025-01\nDate: 01.05.2025\n"
                              "Description: Port Demurrage Charges (4 Days)\n"
                              "Vessel: M/V AEGEAN STAR\nTotal Amount: 6,200.00 USD"),
        ("IMG_9922_inv2.pdf", "COMMERCIAL INVOICE #INV-2025-02\nDate: 05.05.2025\n"
                              "Description: Container Handling & Storage Fee\n"
                              "Vessel: M/V AEGEAN STAR\nTotal Amount: 3,450.00 USD")
    ]

    for filename, content in invoices:
        pdf = fitz.open()
        page = pdf.new_page()
        # Üst sınıra çok yakın metin koyuyoruz ki ajanın %93 küçültme (safe margin) kuralı test edilsin
        page.insert_text((40, 25), "TOP EDGE HEADER - DO NOT OVERWRITE WITH STAMP", fontsize=10)
        page.insert_text((50, 80), content, fontsize=12)
        pdf.save(CLIENT_DIR / filename)
        pdf.close()
    print("[+] 2 adet İngilizce fatura oluşturuldu (Çoklu belge ve çeviri testi için).")

def create_scanned_notice_image():
    """
    OCR TESTİ:
    WhatsApp'tan gelmiş gibi görünen, sadece görüntü içeren İhtarname belgesi (.jpg).
    """
    img = Image.new("RGB", (800, 1000), color=(250, 250, 245))
    draw = ImageDraw.Draw(img)
    text = (
        "T.C. BEYOGLU 12. NOTERLIGI\n"
        "IHTARNAME\n\n"
        "Yevmiye No: 10942\n"
        "Tarih: 20.05.2025\n\n"
        "Muhatap: Global Cargo Logistics Ltd.\n"
        "Konu: 45.000 USD avans ve liman masraflarinin 3 gun icinde odenmesi ihtaridir."
    )
    draw.text((60, 80), text, fill=(20, 20, 20))
    img_path = CLIENT_DIR / "WhatsApp_Image_2025_05_21.jpg"
    img.save(img_path)
    print(f"[+] Görsel formatta ihtarname oluşturuldu (OCR testi için): {img_path.name}")

def create_unmatched_extra_documents():
    """
    KARAR 3 TESTİ (Açıkta Kalan Belgeler Çekmecesi):
    Dilekçede hiç bahsedilmeyen ama müvekkil klasöründe yer alan 2 ekstra belge.
    """
    # 1. Davayla ilgili olabilecek unutulmuş belge
    pdf1 = fitz.open()
    p1 = pdf1.new_page()
    p1.insert_text((50, 70), "KONŞİMENTO / BILL OF LADING (B/L No: IST-88412)\n"
                             "Gemi: M/V AEGEAN STAR\nYükleme Limanı: Ambarlı\n"
                             "Not: Bu belgeden dilekçede bahsedilmemiştir.", fontsize=12)
    pdf1.save(CLIENT_DIR / "unutulan_konsimento_BL.pdf")
    pdf1.close()

    # 2. Tamamen alakasız belge
    pdf2 = fitz.open()
    p2 = pdf2.new_page()
    p2.insert_text((50, 70), "2024 YILI OFİS KİRA KONTRATI\nKadıköy / İstanbul", fontsize=12)
    pdf2.save(CLIENT_DIR / "ofis_kira_sozlesmesi_alakasiz.pdf")
    pdf2.close()
    print("[+] Dilekçede geçmeyen 2 adet açıkta kalan belge oluşturuldu (Çekmece testi için).")

if __name__ == "__main__":
    setup_directories()
    create_mock_petition()
    create_compound_pdf()
    create_english_invoices()
    create_scanned_notice_image()
    create_unmatched_extra_documents()
    print("\n[✓] Tüm simülasyon verileri hazır! Artık pytest doğrulama betiğini çalıştırabilirsiniz.")
