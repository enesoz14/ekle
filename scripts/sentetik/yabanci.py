"""Yabancı dilli yapay belge üretici: EN, DE, RU, AR (sağdan sola), ZH.

Her dil için üç belge türü üretilir (1-3 sayfa):
    ``<dil>_sozlesme.pdf``  sözleşme maddeleri (mücbir sebep, cezai şart, yetkili mahkeme, fesih,
                            tebligat adresi, gizlilik),
    ``<dil>_fatura.pdf``    tablolu fatura/ödeme listesi (başlık + 4 veri satırı x 4 sütun, KDV),
    ``<dil>_ihtar.pdf``     ihtar/bildirim yazısı (tarih, süre, temerrüt).

Yanına cevap anahtarı yazılır: ``dst/yabanci_anahtar.json`` (çeviride korunması gereken tutar/tarih/numaralar ve
kabul edilen Türkçe hukuki terim karşılıkları) + ``dst/atlanan.json`` (yazı tipi bulunamayan diller ve nedeni).

Yazı tipi seçimi
----------------
Gerçek kişi/şirket/kurum adı kullanılmaz; tüm adlar uydurmadır. Her betik için ``FONT_ADAYLARI`` listesindeki
Windows fontları sırayla denenir ve seçilen dosyanın o betiğin örnek karakterlerini (``ORNEK_KARAKTERLER``)
gerçekten çizebildiği ``pymupdf.Font.has_glyph`` ile doğrulanır. Uygun font yoksa o dil sessizce bozuk PDF olarak
üretilmez; atlanır ve nedeni ``atlanan.json`` + anahtardaki ``atlanan`` listesine yazılır.

Arapça (sağdan sola + harf birleştirme)
--------------------------------------
``arabic_reshaper``/``python-bidi`` projede yok ve yeni bağımlılık eklenmiyor. Bu nedenle Arapça satırlar
PyMuPDF'in HTML düzen motoruyla (``page.insert_htmlbox``, ``dir="rtl"`` + ``@font-face`` ile seçilen Arial/Tahoma
benzeri font) çizilir: harf birleştirme (şekillendirme) ve satır yönü MuPDF'in HTML düzenine bırakılır. HTML yolu
herhangi bir nedenle hata verirse aynı satır düz ``insert_text`` ile yazılır (yedek: harfler birleşmez, metin
yine de çıkarılabilir kalır). Bu yüzden Arapça çıktının görsel kalitesi elle kontrol edilmelidir.

Taranmış (görüntü) PDF
----------------------
``tarama=True``: belge önce metinli PDF olarak geçici dosyaya yazılır, sonra ``scripts.sentetik.tarama.scan_pdf``
ile görüntü PDF'e çevrilir (metin katmanı kalmaz, 2-5 derece eğiklik + gürültü, 150 dpi). ``dilekce.write_scanned_pdf``
kullanılmıyor: o yardımcı sabit bir Latin fontuyla çizdiği için Kiril/Arapça/Çince belgelerde glifler kaybolur;
tarama mekanizması (``scan_pdf``) aynıdır.

Kullanım
--------
    .venv\\Scripts\\python.exe scripts\\sentetik\\yabanci.py [çıktı_dizini] [--tarama] [--kontrol]

Kitaplık olarak: ``from scripts.sentetik import yabanci as yb; yb.uret(tmp_path)``.
"""
from __future__ import annotations

import json
import sys
from html import escape
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.sentetik.tarama import scan_pdf  # noqa: E402

TOHUM = 20250314
DILLER = ("en", "de", "ru", "ar", "zh")
TURLER = ("sozlesme", "fatura", "ihtar")
VARSAYILAN_CIKTI = Path.home() / "EKLE_Ornek" / "yabanci"
ANAHTAR_YOL = Path(__file__).with_name("yabanci_anahtar.json")
ANAHTAR_ADI = "yabanci_anahtar.json"
ATLANAN_ADI = "atlanan.json"

# --------------------------------------------------------------------------- #
# Yazı tipleri
# --------------------------------------------------------------------------- #

FONT_DIZINLERI = (Path(r"C:\Windows\Fonts"), Path("/usr/share/fonts"), Path("/usr/local/share/fonts"),
                  Path("/Library/Fonts"), Path("/System/Library/Fonts/Supplemental"), Path.home() / "AppData/Local/Microsoft/Windows/Fonts")

FONT_ADAYLARI: dict[str, tuple[str, ...]] = {
    # Latin + Kiril: Arial/Segoe UI/Tahoma/Times hepsi Kiril içerir
    "latin": ("arial.ttf", "segoeui.ttf", "tahoma.ttf", "calibri.ttf", "DejaVuSans.ttf"),
    "kiril": ("arial.ttf", "segoeui.ttf", "tahoma.ttf", "times.ttf", "DejaVuSans.ttf"),
    # Arapça: Arial/Tahoma/Times Arapça bloklarını içerir; Traditional Arabic ayrıca denenir
    "arap": ("arial.ttf", "tahoma.ttf", "times.ttf", "trado.ttf", "arabtype.ttf", "DejaVuSans.ttf"),
    # Çince: Windows'ta Microsoft YaHei / SimSun; yoksa Microsoft JhengHei / SimHei
    "cjk": ("msyh.ttc", "simsun.ttc", "msjh.ttc", "simhei.ttf", "deng.ttf", "simkai.ttf", "mingliu.ttc",
            "NotoSansCJK-Regular.ttc"),
}

# Fontun gerçekten o betiği çizebildiğini doğrulamak için örnek karakterler
ORNEK_KARAKTERLER: dict[str, str] = {
    "latin": "AaZz",
    "kiril": "АаЯя",
    "arap": "ابت",
    "cjk": "中文",
}

DIL_BETIK = {"en": "latin", "de": "latin", "ru": "kiril", "ar": "arap", "zh": "cjk"}

_FONT_ONBELLEK: dict[str, Path | None] = {}


def _font_destekliyor(dosya: Path, ornek: str) -> bool:
    if not dosya.exists():
        return False
    try:
        font = pymupdf.Font(fontfile=str(dosya))
    except Exception:  # bozuk/okunamayan font dosyası
        return False
    try:
        return all(bool(font.has_glyph(ord(ch))) for ch in ornek)
    except Exception:
        return False


def font_bul(betik: str) -> Path | None:
    """``betik``i çizebilen ilk yazı tipi dosyası; yoksa None (o dil atlanır)."""
    if betik in _FONT_ONBELLEK:
        return _FONT_ONBELLEK[betik]
    ornek = ORNEK_KARAKTERLER[betik]
    bulunan: Path | None = None
    for ad in FONT_ADAYLARI[betik]:
        for dizin in FONT_DIZINLERI:
            aday = dizin / ad
            if _font_destekliyor(aday, ornek):
                bulunan = aday
                break
            # Linux'ta alt dizinlerde olabilir (ör. .../truetype/dejavu/DejaVuSans.ttf)
            if dizin.exists() and betik in ("latin", "kiril"):
                eslesen = next(iter(dizin.glob(f"**/{ad}")), None)
                if eslesen is not None and _font_destekliyor(eslesen, ornek):
                    bulunan = eslesen
                    break
        if bulunan is not None:
            break
    _FONT_ONBELLEK[betik] = bulunan
    return bulunan


# --------------------------------------------------------------------------- #
# Sayfa düzeni ve çizim
# --------------------------------------------------------------------------- #

SAYFA_GENISLIK, SAYFA_YUKSEKLIK = 595.2, 841.7  # A4
SOL, SAG, UST, ALT = 64.0, 64.0, 70.0, 70.0
GOVDE_BOYUT, BASLIK_BOYUT, TABLO_BOYUT = 11.0, 15.0, 10.5
SATIR_KATSAYI = 1.45
SUTUN_X = (64.0, 190.0, 300.0, 420.0)  # fatura tablosunun 4 sütunu (sol kenar)


def _sar(metin: str, font: pymupdf.Font, boyut: float, genislik: float) -> list[str]:
    """Metni genişliğe sığacak satırlara böler; sığmayan tek kelimeyi harf harf böler (Çince, uzun Almanca)."""
    if not metin.strip():
        return [""]
    satirlar: list[str] = []
    cur = ""
    for kelime in metin.split():
        aday = f"{cur} {kelime}".strip()
        if font.text_length(aday, fontsize=boyut) <= genislik:
            cur = aday
            continue
        if cur:
            satirlar.append(cur)
        cur = ""
        while font.text_length(kelime, fontsize=boyut) > genislik:
            k = len(kelime)
            while k > 1 and font.text_length(kelime[:k], fontsize=boyut) > genislik:
                k -= 1
            satirlar.append(kelime[:k])
            kelime = kelime[k:]
        cur = kelime
    if cur:
        satirlar.append(cur)
    return satirlar or [""]


def _arap_css(font_dosyasi: Path, boyut: float) -> str:
    return ("@font-face {font-family: belge; src: url(" + font_dosyasi.name + ");}"
            f"body, div {{font-family: belge; font-size: {boyut}pt; line-height: 1.15; margin: 0;}}")


def _koy(page: pymupdf.Page, metin: str, x: float, taban: float, boyut: float, font_dosyasi: Path,
         arapca: bool, genislik: float, font: pymupdf.Font) -> None:
    """Tek satırı çizer. Arapça: HTML kutusu (sağdan sola + birleştirme), yedek: düz insert_text."""
    if not metin:
        return
    if arapca:
        rect = pymupdf.Rect(x, taban - boyut * 1.25, x + genislik, taban + boyut * 0.45)
        html = f'<div dir="rtl" style="direction:rtl;text-align:right">{escape(metin)}</div>'
        try:
            page.insert_htmlbox(rect, html, css=_arap_css(font_dosyasi, boyut),
                                archive=str(font_dosyasi.parent), scale_low=0.5)
            return
        except Exception:  # HTML düzeni başarısızsa düz yazıya düş
            pass
    page.insert_text((x, taban), metin, fontname="F0", fontsize=boyut)


def yaz_metin_pdf(sayfalar: list[list[str]], dst: Path, font_dosyasi: Path, dil: str) -> Path:
    """Sayfa listesini (satır listeleri) metinli PDF'e yazar.

    Satır biçimleri: ``#Başlık`` (büyük punto), ``hücre1\\thücre2\\t...`` (sütunlu tablo satırı, ``SUTUN_X``),
    ``""` (paragraf boşluğu), diğerleri normal gövde metni (satır genişliğe göre sarılır).
    """
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    font = pymupdf.Font(fontfile=str(font_dosyasi))
    arapca = DIL_BETIK.get(dil) == "arap"
    genislik = SAYFA_GENISLIK - SOL - SAG
    doc = pymupdf.open()
    try:
        for satirlar in sayfalar:
            page = doc.new_page(width=SAYFA_GENISLIK, height=SAYFA_YUKSEKLIK)
            page.insert_font(fontname="F0", fontfile=str(font_dosyasi))
            y = UST
            for ham in satirlar:
                if ham.startswith("#"):
                    boyut, metin = BASLIK_BOYUT, ham[1:].strip()
                elif "\t" in ham:
                    boyut, metin = TABLO_BOYUT, ham
                else:
                    boyut, metin = GOVDE_BOYUT, ham
                if "\t" in metin:
                    for i, hucre in enumerate(metin.split("\t")):
                        x = SUTUN_X[min(i, len(SUTUN_X) - 1)]
                        hucre_genislik = (SUTUN_X[i + 1] - x - 6.0) if i + 1 < len(SUTUN_X) else 110.0
                        _koy(page, hucre, x, y + boyut, boyut, font_dosyasi, arapca, hucre_genislik, font)
                    y += boyut * SATIR_KATSAYI
                    continue
                for parca in _sar(metin, font, boyut, genislik):
                    _koy(page, parca, SOL, y + boyut, boyut, font_dosyasi, arapca, genislik, font)
                    y += boyut * SATIR_KATSAYI
                if y > SAYFA_YUKSEKLIK - ALT:  # taşma güvenliği: yeni sayfa
                    page = doc.new_page(width=SAYFA_GENISLIK, height=SAYFA_YUKSEKLIK)
                    page.insert_font(fontname="F0", fontfile=str(font_dosyasi))
                    y = UST
        doc.save(str(dst), garbage=3, deflate=True)
    finally:
        doc.close()
    return dst


def _tara(kaynak: Path, hedef: Path, tohum: int) -> Path:
    """Metinli PDF'i taranmış görüntü PDF'e çevirir (tarama.scan_pdf; sabit tohumla tekrarlanabilir)."""
    gecici = hedef.with_name(hedef.stem + ".tmp.pdf")
    kaynak.replace(gecici)
    try:
        return scan_pdf(gecici, hedef, seed=tohum)
    finally:
        gecici.unlink(missing_ok=True)


def pdf_metni(yol: Path) -> str:
    """PDF'lerin metnini sayfa sırasıyla birleştirir (taranmış PDF'lerde boş döner)."""
    with pymupdf.open(str(yol)) as doc:
        return "\n".join(page.get_text("text") for page in doc)


# --------------------------------------------------------------------------- #
# Belge içerikleri (tüm adlar uydurma)
# --------------------------------------------------------------------------- #

def _sozlesme_sayfalari(m: dict) -> list[list[str]]:
    satirlar = [f"# {m['baslik']}", f"{m['no_etiket']}: {m['no']}", f"{m['tarih_etiket']}: {m['tarih']}", "",
                m["taraf1"], m["taraf2"], ""]
    for baslik, paragraf in m["maddeler"]:
        satirlar += [baslik, paragraf, ""]
    satirlar += [m["imza_etiketi"], m["imza"]]
    return [satirlar]


def _fatura_sayfalari(m: dict) -> list[list[str]]:
    satirlar = [f"# {m['baslik']}", f"{m['no_etiket']}: {m['no']}", f"{m['tarih_etiket']}: {m['tarih']}", "",
                f"{m['satici_etiket']}: {m['satici']}", f"{m['alici_etiket']}: {m['alici']}", "",
                "\t".join(m["sutunlar"])]
    satirlar += ["\t".join(satir) for satir in m["satirlar"]]
    satirlar += ["", f"{m['ara_etiket']}: {m['ara']}", f"{m['kdv_etiket']}: {m['kdv']}",
                 f"{m['toplam_etiket']}: {m['toplam']}", "", m["odeme"], m["vade"]]
    return [satirlar]


def _ihtar_sayfalari(m: dict) -> list[list[str]]:
    satirlar = [f"# {m['baslik']}", f"{m['tarih_etiket']}: {m['tarih']}", "",
                f"{m['kime_etiket']}: {m['kime']}", f"{m['kimden_etiket']}: {m['kimden']}",
                f"{m['konu_etiket']}: {m['konu']}", "", m["hitap"]]
    satirlar += m["paragraflar"]
    satirlar += ["", m["kapanis"]]
    return [satirlar]


def _icerik_en() -> dict:
    return {
        "sozlesme": {
            "metin": {
                "baslik": "DISTRIBUTION AND SUPPLY AGREEMENT",
                "no_etiket": "Contract No", "no": "EN-CNT-2025-014",
                "tarih_etiket": "Date", "tarih": "2025-03-14",
                "taraf1": 'Supplier: Northwind Trading Ltd., 18 Harbour Road, Bristol, United Kingdom '
                          '(the "Supplier")',
                "taraf2": 'Distributor: Bluewave Components GmbH, Hafenstrasse 44, 20095 Hamburg, Germany '
                          '(the "Distributor")',
                "maddeler": [
                    ("1. Scope and Delivery",
                     "The Supplier shall deliver industrial filtration units and spare parts to the Distributor "
                     "in four quarterly shipments. The total contract value is 12,500.00 USD per shipment and "
                     "the delivery period is 2025-04-01 to 2026-03-31."),
                    ("2. Force Majeure",
                     "Neither party shall be liable for any delay or non-performance caused by force majeure "
                     "events, including earthquake, flood, epidemic, war, embargo, strike and any act of "
                     "government. The affected party shall notify the other party within 10 days and shall use "
                     "reasonable efforts to resume performance as soon as the event has ceased."),
                    ("3. Liquidated Damages",
                     "If the Supplier fails to deliver within the agreed period, it shall pay to the Distributor "
                     "liquidated damages of 18% of the value of the delayed shipment, calculated at 0.5% for "
                     "each day of delay. Payment of liquidated damages shall not relieve the Supplier from its "
                     "obligation to perform."),
                    ("4. Termination",
                     "Either party may terminate this Agreement by written notice if the other party commits a "
                     "material breach and fails to remedy it within 30 days of such notice. Termination for "
                     "convenience shall require 60 days prior written notice."),
                    ("5. Notices and Service Address",
                     "All notices, notifications and other communications shall be in writing and shall be sent "
                     "by registered letter or courier to the service address of the respective party stated in "
                     "this Agreement. Any change of the service address shall be notified in writing within "
                     "5 days."),
                    ("6. Confidentiality",
                     "Each party shall keep confidential all commercial, technical and financial information "
                     "received from the other party and shall not disclose it to third parties without prior "
                     "written consent. This confidentiality obligation shall survive the termination of this "
                     "Agreement for a period of 5 years."),
                    ("7. Governing Law and Jurisdiction",
                     "This Agreement shall be governed by the laws of England and Wales. The courts of London "
                     "shall have exclusive jurisdiction over any dispute arising out of or in connection with "
                     "this Agreement."),
                ],
                "imza_etiketi": "Signed by the authorised representatives:",
                "imza": "Supplier: ______________     Distributor: ______________",
            },
            "terimler": [
                {"kaynak": "force majeure", "kabul": ["mücbir sebep", "zorlayıcı neden", "öngörülemeyen hal"]},
                {"kaynak": "liquidated damages", "kabul": ["cezai şart", "ceza koşulu", "götürü tazminat"]},
                {"kaynak": "exclusive jurisdiction", "kabul": ["münhasır yetki", "yetkili mahkeme",
                                                               "münhasır yargı yetkisi", "yetkili mahkemeler"]},
                {"kaynak": "termination", "kabul": ["fesih", "sona erdirme", "sona erme"]},
                {"kaynak": "service address", "kabul": ["tebligat adresi", "tebligat", "bildirim adresi"]},
                {"kaynak": "confidentiality", "kabul": ["gizlilik", "sır saklama", "gizlilik yükümlülüğü"]},
            ],
            "sayilar": ["12,500.00", "18%", "0.5%"],
            "tarihler": ["2025-03-14", "2025-04-01", "2026-03-31"],
        },
        "fatura": {
            "metin": {
                "baslik": "COMMERCIAL INVOICE",
                "no_etiket": "Invoice No", "no": "INV-EN-2025-0042",
                "tarih_etiket": "Invoice date", "tarih": "2025-03-14",
                "satici_etiket": "Seller", "satici": "Northwind Trading Ltd., Bristol, United Kingdom",
                "alici_etiket": "Buyer", "alici": "Bluewave Components GmbH, Hamburg, Germany",
                "sutunlar": ["Description", "Quantity", "Unit Price", "Amount"],
                "satirlar": [
                    ["Filter HF-220", "10", "1,250.00", "12,500.00"],
                    ["Sealing kit SK-45", "25", "84.50", "2,112.50"],
                    ["Gauge PG-9", "4", "3,700.00", "14,800.00"],
                    ["Valve CV-12", "8", "215.75", "1,726.00"],
                ],
                "ara_etiket": "Subtotal", "ara": "31,138.50",
                "kdv_etiket": "VAT 18%", "kdv": "5,604.93",
                "toplam_etiket": "Total amount due", "toplam": "36,743.43",
                "odeme": "Payment terms: bank transfer within 30 days",
                "vade": "Due date: 2025-04-13",
            },
            "terimler": [
                {"kaynak": "commercial invoice", "kabul": ["ticari fatura", "fatura"]},
                {"kaynak": "unit price", "kabul": ["birim fiyat", "birim fiyatı"]},
                {"kaynak": "VAT", "kabul": ["KDV", "katma değer vergisi"]},
                {"kaynak": "subtotal", "kabul": ["ara toplam", "ara tutar", "ara toplamı"]},
                {"kaynak": "payment terms", "kabul": ["ödeme koşulları", "ödeme şartları", "ödeme vadesi"]},
                {"kaynak": "due date", "kabul": ["vade tarihi", "son ödeme tarihi", "vade"]},
            ],
            "sayilar": ["12,500.00", "2,112.50", "14,800.00", "1,726.00", "31,138.50", "5,604.93", "36,743.43",
                        "18%"],
            "tarihler": ["2025-03-14", "2025-04-13"],
        },
        "ihtar": {
            "metin": {
                "baslik": "NOTICE OF DEFAULT AND FINAL DEMAND FOR PAYMENT",
                "tarih_etiket": "Date", "tarih": "2025-03-14",
                "kime_etiket": "To", "kime": "Bluewave Components GmbH, Hafenstrasse 44, 20095 Hamburg, Germany",
                "kimden_etiket": "From",
                "kimden": "Northwind Trading Ltd., 18 Harbour Road, Bristol, United Kingdom",
                "konu_etiket": "Subject",
                "konu": "Unpaid invoice INV-EN-2025-0042 and default in payment",
                "hitap": "Dear Sirs,",
                "paragraflar": [
                    "Under the supply agreement dated 2025-01-09 and invoice INV-EN-2025-0042, you were obliged "
                    "to pay the amount of 36,743.43 USD within 30 days of the invoice date.",
                    "The payment has not been received to date. You are therefore in default with the outstanding "
                    "amount of 36,743.43 USD.",
                    "We hereby grant you a final time limit of 14 days from receipt of this notice to pay the "
                    "amount stated above.",
                    "Should this time limit expire without payment, we shall claim default interest at 9% per "
                    "annum and take legal action, including enforcement of any security, without further notice.",
                    "This notice is issued without prejudice to our other rights and remedies.",
                ],
                "kapanis": "Yours faithfully, Northwind Trading Ltd. - Legal Department",
            },
            "terimler": [
                {"kaynak": "default", "kabul": ["temerrüt", "temerrüde düşme", "temerrüt hali", "gecikme"]},
                {"kaynak": "time limit", "kabul": ["süre", "mühlet", "son süre", "süre verilmesi"]},
                {"kaynak": "default interest", "kabul": ["temerrüt faizi", "gecikme faizi"]},
                {"kaynak": "notice", "kabul": ["ihtar", "ihtarname", "bildirim"]},
                {"kaynak": "outstanding amount", "kabul": ["ödenmemiş tutar", "bakiye tutar", "borç tutarı"]},
                {"kaynak": "unpaid invoice", "kabul": ["ödenmemiş fatura", "ödenmeyen fatura",
                                                       "vadesi geçmiş fatura"]},
            ],
            "sayilar": ["36,743.43", "14", "9%"],
            "tarihler": ["2025-03-14", "2025-01-09"],
        },
    }


def _icerik_de() -> dict:
    return {
        "sozlesme": {
            "metin": {
                "baslik": "RAHMENVERTRAG ÜBER LIEFERUNG UND MONTAGE",
                "no_etiket": "Vertragsnummer", "no": "DE-RV-2025-021",
                "tarih_etiket": "Datum", "tarih": "14.03.2025",
                "taraf1": 'Lieferant: Falkenberger Maschinenbau GmbH, Industriestrasse 12, 70565 Stuttgart '
                          '(der "Lieferant")',
                "taraf2": 'Auftraggeber: Delta Anlagenbau AG, Rheinufer 8, 40213 Düsseldorf '
                          '(der "Auftraggeber")',
                "maddeler": [
                    ("1. Vertragsgegenstand",
                     "Der Lieferant verpflichtet sich zur Lieferung und Montage von zwei Filteranlagen zum "
                     "Gesamtpreis von 12.500,00 EUR. Die Lieferzeit beträgt 90 Tage ab Auftragsbestätigung."),
                    ("2. Höhere Gewalt",
                     "Ereignisse höherer Gewalt, insbesondere Erdbeben, Hochwasser, Epidemien, Krieg, Embargo, "
                     "Streik und behördliche Anordnungen, befreien die Parteien für die Dauer der Störung von "
                     "der Leistungspflicht. Die betroffene Partei hat die andere Partei innerhalb von 10 Tagen "
                     "schriftlich zu unterrichten."),
                    ("3. Vertragsstrafe",
                     "Bei Überschreitung der Lieferfrist verpflichtet sich der Lieferant zur Zahlung einer "
                     "Vertragsstrafe in Höhe von 18% des Auftragswertes, pauschal berechnet mit 0,5% je "
                     "Verzugswoche. Die Geltendmachung eines weitergehenden Schadens bleibt vorbehalten."),
                    ("4. Kündigung",
                     "Beide Parteien können den Vertrag aus wichtigem Grund ohne Frist sowie mit einer Frist "
                     "von 30 Tagen zum Monatsende kündigen. Die Kündigung bedarf der Schriftform."),
                    ("5. Anschrift für Zustellungen",
                     "Alle Erklärungen, Mahnungen und sonstigen Mitteilungen sind an die im Vertrag genannte "
                     "Anschrift für Zustellungen zu richten. Eine Änderung der Anschrift ist innerhalb von "
                     "5 Tagen mitzuteilen."),
                    ("6. Vertraulichkeit",
                     "Die Parteien verpflichten sich zur Vertraulichkeit über alle kaufmännischen, technischen "
                     "und finanziellen Informationen, die sie im Rahmen dieses Vertrages erlangen. Die "
                     "Vertraulichkeitspflicht gilt für 5 Jahre nach Beendigung des Vertrages."),
                    ("7. Gerichtsstand",
                     "Ausschließlicher Gerichtsstand für alle Streitigkeiten aus und im Zusammenhang mit diesem "
                     "Vertrag ist Stuttgart. Es gilt das Recht der Bundesrepublik Deutschland."),
                ],
                "imza_etiketi": "Unterschriften der Vertragsparteien:",
                "imza": "Lieferant: ______________     Auftraggeber: ______________",
            },
            "terimler": [
                {"kaynak": "höhere Gewalt", "kabul": ["mücbir sebep", "zorlayıcı neden", "öngörülemeyen hal"]},
                {"kaynak": "Vertragsstrafe", "kabul": ["cezai şart", "ceza koşulu", "ceza"]},
                {"kaynak": "Gerichtsstand", "kabul": ["yetkili mahkeme", "mahkeme yeri", "yetkili mahkemeler"]},
                {"kaynak": "Kündigung", "kabul": ["fesih", "sona erdirme", "fesih hakkı"]},
                {"kaynak": "Anschrift für Zustellungen", "kabul": ["tebligat adresi", "tebligat",
                                                                   "bildirim adresi"]},
                {"kaynak": "Vertraulichkeit", "kabul": ["gizlilik", "sır saklama", "gizlilik yükümlülüğü"]},
            ],
            "sayilar": ["12.500,00", "18%", "0,5%"],
            "tarihler": ["14.03.2025"],
        },
        "fatura": {
            "metin": {
                "baslik": "HANDELSRECHNUNG",
                "no_etiket": "Rechnungsnummer", "no": "RE-DE-2025-0087",
                "tarih_etiket": "Rechnungsdatum", "tarih": "14.03.2025",
                "satici_etiket": "Verkäufer", "satici": "Falkenberger Maschinenbau GmbH, Stuttgart",
                "alici_etiket": "Käufer", "alici": "Delta Anlagenbau AG, Düsseldorf",
                "sutunlar": ["Bezeichnung", "Menge", "Einzelpreis", "Betrag"],
                "satirlar": [
                    ["Filter HF-220", "10", "1.250,00", "12.500,00"],
                    ["Dichtungssatz SK-45", "25", "84,50", "2.112,50"],
                    ["Manometer PG-9", "4", "3.700,00", "14.800,00"],
                    ["Regelventil CV-12", "8", "215,75", "1.726,00"],
                ],
                "ara_etiket": "Zwischensumme", "ara": "31.138,50",
                "kdv_etiket": "Umsatzsteuer 18%", "kdv": "5.604,93",
                "toplam_etiket": "Gesamtbetrag", "toplam": "36.743,43",
                "odeme": "Zahlungsbedingungen: Überweisung innerhalb von 30 Tagen",
                "vade": "Fällig am: 13.04.2025",
            },
            "terimler": [
                {"kaynak": "Handelsrechnung", "kabul": ["ticari fatura", "fatura"]},
                {"kaynak": "Einzelpreis", "kabul": ["birim fiyat", "birim fiyatı"]},
                {"kaynak": "Umsatzsteuer", "kabul": ["KDV", "katma değer vergisi"]},
                {"kaynak": "Zwischensumme", "kabul": ["ara toplam", "ara tutar"]},
                {"kaynak": "Zahlungsbedingungen", "kabul": ["ödeme koşulları", "ödeme şartları"]},
                {"kaynak": "Fällig am", "kabul": ["vade tarihi", "son ödeme tarihi", "vade"]},
            ],
            "sayilar": ["12.500,00", "2.112,50", "14.800,00", "1.726,00", "31.138,50", "5.604,93", "36.743,43",
                        "18%"],
            "tarihler": ["14.03.2025", "13.04.2025"],
        },
        "ihtar": {
            "metin": {
                "baslik": "MAHNUNG UND LETZTE ZAHLUNGSAUFFORDERUNG",
                "tarih_etiket": "Datum", "tarih": "14.03.2025",
                "kime_etiket": "An", "kime": "Delta Anlagenbau AG, Rheinufer 8, 40213 Düsseldorf",
                "kimden_etiket": "Von", "kimden": "Falkenberger Maschinenbau GmbH, 70565 Stuttgart",
                "konu_etiket": "Betreff", "konu": "Offene Rechnung RE-DE-2025-0087 - Verzug",
                "hitap": "Sehr geehrte Damen und Herren,",
                "paragraflar": [
                    "Gemäß dem Liefervertrag vom 09.01.2025 und der Rechnung RE-DE-2025-0087 waren Sie "
                    "verpflichtet, den Betrag von 36.743,43 EUR innerhalb von 30 Tagen zu zahlen.",
                    "Die Zahlung ist bis heute nicht eingegangen. Sie befinden sich daher mit dem offenen Betrag "
                    "in Verzug.",
                    "Wir setzen Ihnen hiermit eine letzte Frist von 14 Tagen ab Zugang dieser Mahnung zur "
                    "Zahlung des genannten Betrages.",
                    "Nach fruchtlosem Ablauf der Frist werden wir Verzugszinsen in Höhe von 9% p. a. sowie die "
                    "Kosten der Rechtsverfolgung geltend machen.",
                    "Diese Zahlungsaufforderung erfolgt ohne Verzicht auf weitergehende Rechte.",
                ],
                "kapanis": "Mit freundlichen Grüßen, Falkenberger Maschinenbau GmbH - Rechtsabteilung",
            },
            "terimler": [
                {"kaynak": "Verzug", "kabul": ["temerrüt", "temerrüde düşme", "temerrüt hali", "gecikme"]},
                {"kaynak": "Frist", "kabul": ["süre", "mühlet", "son süre"]},
                {"kaynak": "Verzugszinsen", "kabul": ["temerrüt faizi", "gecikme faizi"]},
                {"kaynak": "Mahnung", "kabul": ["ihtar", "ihtarname", "bildirim"]},
                {"kaynak": "offene Rechnung", "kabul": ["ödenmemiş fatura", "açık fatura",
                                                        "vadesi geçmiş fatura"]},
                {"kaynak": "Zahlungsaufforderung", "kabul": ["ödeme talebi", "ödemeye davet", "ödeme ihtarı"]},
            ],
            "sayilar": ["36.743,43", "14", "9%"],
            "tarihler": ["14.03.2025", "09.01.2025"],
        },
    }


def _icerik_ru() -> dict:
    return {
        "sozlesme": {
            "metin": {
                "baslik": "ДОГОВОР ПОСТАВКИ И МОНТАЖА",
                "no_etiket": "Номер договора", "no": "RU-DP-2025-008",
                "tarih_etiket": "Дата", "tarih": "2025-03-14",
                "taraf1": "Поставщик: ООО «Северный Ветер», наб. Реки Фонтанки, 12, Санкт-Петербург",
                "taraf2": "Покупатель: ООО «Волга-Строй», ул. Баумана, 45, Казань",
                "maddeler": [
                    ("1. Предмет договора",
                     "Поставщик обязуется поставить и смонтировать две фильтрационные установки. Общая цена "
                     "договора составляет 12500,00 евро. Срок поставки - 90 дней с даты подписания договора."),
                    ("2. Обстоятельства непреодолимой силы",
                     "Стороны освобождаются от ответственности за неисполнение обязательств, если оно вызвано "
                     "обстоятельствами непреодолимой силы: землетрясение, наводнение, эпидемия, война, "
                     "эмбарго, забастовка, акты государственных органов. Пострадавшая сторона обязана "
                     "письменно уведомить другую сторону в течение 10 дней."),
                    ("3. Неустойка",
                     "За нарушение срока поставки Поставщик уплачивает Покупателю неустойку в размере 18% от "
                     "цены договора, рассчитанную по ставке 0,5% за каждый день просрочки. Уплата неустойки "
                     "не освобождает Поставщика от исполнения обязательства."),
                    ("4. Расторжение договора",
                     "Каждая из Сторон вправе расторгнуть договор в случае существенного нарушения другой "
                     "Стороной и неустранения такого нарушения в течение 30 дней. Расторжение оформляется "
                     "письменным уведомлением."),
                    ("5. Уведомления и адреса для корреспонденции",
                     "Все уведомления и сообщения направляются заказным письмом по адресу, указанному в "
                     "договоре. Об изменении адреса Сторона сообщает в течение 5 дней."),
                    ("6. Конфиденциальность",
                     "Стороны обязуются сохранять конфиденциальность коммерческой, технической и финансовой "
                     "информации и не передавать ее третьим лицам без письменного согласия. Обязательство "
                     "действует 5 лет после прекращения договора."),
                    ("7. Подсудность и применимое право",
                     "Споры подлежат рассмотрению в арбитражном суде города Санкт-Петербурга. Применимое право "
                     "- право Российской Федерации."),
                ],
                "imza_etiketi": "Подписи Сторон:",
                "imza": "Поставщик: ______________     Покупатель: ______________",
            },
            "terimler": [
                {"kaynak": "непреодолимой силы", "kabul": ["mücbir sebep", "zorlayıcı neden",
                                                          "öngörülemeyen hal"]},
                {"kaynak": "неустойка", "kabul": ["cezai şart", "ceza koşulu", "ceza"]},
                {"kaynak": "Подсудность", "kabul": ["yetkili mahkeme", "yargı yeri", "yetkili mahkemeler"]},
                {"kaynak": "Расторжение", "kabul": ["fesih", "sona erdirme"]},
                {"kaynak": "Уведомления", "kabul": ["tebligat", "bildirim", "ihbar"]},
                {"kaynak": "Конфиденциальность", "kabul": ["gizlilik", "sır saklama", "gizlilik yükümlülüğü"]},
            ],
            "sayilar": ["12500,00", "18%", "0,5%"],
            "tarihler": ["2025-03-14"],
        },
        "fatura": {
            "metin": {
                "baslik": "СЧЕТ-ФАКТУРА",
                "no_etiket": "Номер счета", "no": "СФ-RU-2025-0087",
                "tarih_etiket": "Дата счета", "tarih": "2025-03-14",
                "satici_etiket": "Продавец", "satici": "ООО «Северный Ветер», Санкт-Петербург",
                "alici_etiket": "Покупатель", "alici": "ООО «Волга-Строй», Казань",
                "sutunlar": ["Наименование", "Кол-во", "Цена за ед.", "Сумма"],
                "satirlar": [
                    ["Фильтр HF-220", "10", "1250,00", "12500,00"],
                    ["Комплект SK-45", "25", "84,50", "2112,50"],
                    ["Манометр PG-9", "4", "3700,00", "14800,00"],
                    ["Клапан CV-12", "8", "215,75", "1726,00"],
                ],
                "ara_etiket": "Итого", "ara": "31138,50",
                "kdv_etiket": "НДС 18%", "kdv": "5604,93",
                "toplam_etiket": "Всего к оплате", "toplam": "36743,43",
                "odeme": "Условия оплаты: банковский перевод в течение 30 дней",
                "vade": "Срок оплаты: 2025-04-13",
            },
            "terimler": [
                {"kaynak": "Счет-фактура", "kabul": ["fatura", "ticari fatura"]},
                {"kaynak": "Цена за ед.", "kabul": ["birim fiyat", "birim fiyatı"]},
                {"kaynak": "НДС", "kabul": ["KDV", "katma değer vergisi"]},
                {"kaynak": "Итого", "kabul": ["ara toplam", "ara tutar", "toplam"]},
                {"kaynak": "Условия оплаты", "kabul": ["ödeme koşulları", "ödeme şartları"]},
                {"kaynak": "Срок оплаты", "kabul": ["ödeme süresi", "vade tarihi", "son ödeme tarihi"]},
            ],
            "sayilar": ["12500,00", "2112,50", "14800,00", "1726,00", "31138,50", "5604,93", "36743,43", "18%"],
            "tarihler": ["2025-03-14", "2025-04-13"],
        },
        "ihtar": {
            "metin": {
                "baslik": "ПРЕТЕНЗИЯ И ТРЕБОВАНИЕ ОБ ОПЛАТЕ",
                "tarih_etiket": "Дата", "tarih": "2025-03-14",
                "kime_etiket": "Кому", "kime": "ООО «Волга-Строй», ул. Баумана, 45, Казань",
                "kimden_etiket": "От", "kimden": "ООО «Северный Ветер», Санкт-Петербург",
                "konu_etiket": "Тема", "konu": "Неоплаченный счет СФ-RU-2025-0087 и просрочка платежа",
                "hitap": "Уважаемые господа,",
                "paragraflar": [
                    "В соответствии с договором поставки от 2025-01-09 и счетом СФ-RU-2025-0087 Вы обязаны "
                    "были оплатить сумму 36743,43 евро в течение 30 дней с даты счета.",
                    "Оплата до настоящего времени не поступила. Таким образом, Вы находитесь в просрочке по "
                    "указанной сумме.",
                    "Настоящим мы устанавливаем Вам окончательный срок 14 дней с даты получения настоящей "
                    "претензии для оплаты указанной суммы.",
                    "По истечении этого срока мы начислим проценты за просрочку в размере 9% годовых и "
                    "обратимся в арбитражный суд.",
                    "Настоящая претензия заявлена без отказа от иных прав.",
                ],
                "kapanis": "С уважением, ООО «Северный Ветер» - юридический отдел",
            },
            "terimler": [
                {"kaynak": "просрочка", "kabul": ["temerrüt", "gecikme", "temerrüde düşme"]},
                {"kaynak": "срок", "kabul": ["süre", "mühlet", "son süre"]},
                {"kaynak": "проценты за просрочку", "kabul": ["temerrüt faizi", "gecikme faizi"]},
                {"kaynak": "претензия", "kabul": ["ihtar", "ihtarname", "bildirim"]},
                {"kaynak": "Неоплаченный счет", "kabul": ["ödenmemiş fatura", "ödenmeyen fatura",
                                                          "vadesi geçmiş fatura"]},
                {"kaynak": "Требование об оплате", "kabul": ["ödeme talebi", "ödeme ihtarı", "ödemeye davet"]},
            ],
            "sayilar": ["36743,43", "14", "9%"],
            "tarihler": ["2025-03-14", "2025-01-09"],
        },
    }


def _icerik_ar() -> dict:
    return {
        "sozlesme": {
            "metin": {
                "baslik": "عقد توريد وتركيب",
                "no_etiket": "رقم العقد", "no": "AR-OT-2025-007",
                "tarih_etiket": "التاريخ", "tarih": "2025-03-14",
                "taraf1": "المورد: شركة النور للتجارة والتوريدات، شارع النيل 14، القاهرة",
                "taraf2": "المشتري: شركة الخليج للمقاولات، شارع الملك فهد 22، جدة",
                "maddeler": [
                    ("المادة الأولى - موضوع العقد",
                     "يلتزم المورد بتوريد وتركيب وحدتي ترشيح صناعيتين بقيمة إجمالية مقدارها 12,500.00 دولار، "
                     "على أن تكون مدة التوريد 90 يومًا من تاريخ توقيع العقد."),
                    ("المادة الثانية - القوة القاهرة",
                     "لا يتحمل أي من الطرفين المسؤولية عن التأخير أو عدم التنفيذ الناتج عن القوة القاهرة، "
                     "ومنها الزلازل والفيضانات والأوبئة والحروب والحظر والإضراب وقرارات الجهات الرسمية. "
                     "ويجب على الطرف المتأثر إخطار الطرف الآخر كتابيًا خلال 10 أيام."),
                    ("المادة الثالثة - الشرط الجزائي",
                     "عند تأخر المورد عن موعد التوريد يلتزم بأن يدفع للمشتري شرطًا جزائيًا بنسبة 18% من "
                     "قيمة العقد، محسوبًا بنسبة 0,5% عن كل يوم تأخير، دون الإخلال بحقه في المطالبة بأي "
                     "أضرار أخرى."),
                    ("المادة الرابعة - إنهاء العقد",
                     "يحق لأي من الطرفين إنهاء العقد في حالة إخلال الطرف الآخر إخلالًا جوهريًا وعدم تصحيحه "
                     "خلال 30 يومًا من الإخطار الكتابي."),
                    ("المادة الخامسة - الإشعارات وعنوان التبليغ",
                     "تُرسل جميع الإشعارات والمراسلات كتابيًا بالبريد المسجل إلى عنوان التبليغ المذكور في "
                     "العقد، ويجب إخطار الطرف الآخر بأي تغيير في العنوان خلال 5 أيام."),
                    ("المادة السادسة - السرية",
                     "يلتزم الطرفان بالحفاظ على سرية جميع المعلومات التجارية والفنية والمالية، ولا يجوز "
                     "إفشاؤها إلى أي طرف ثالث دون موافقة كتابية مسبقة، ويستمر هذا الالتزام لمدة 5 سنوات بعد "
                     "انتهاء العقد."),
                    ("المادة السابعة - المحكمة المختصة والقانون الواجب التطبيق",
                     "تخضع هذه الاتفاقية لأحكام القانون المصري، وتختص محاكم القاهرة بالنظر في أي نزاع ينشأ "
                     "عن تنفيذها."),
                ],
                "imza_etiketi": "توقيعات الطرفين:",
                "imza": "المورد: ______________     المشتري: ______________",
            },
            "terimler": [
                {"kaynak": "القوة القاهرة", "kabul": ["mücbir sebep", "zorlayıcı neden"]},
                {"kaynak": "الشرط الجزائي", "kabul": ["cezai şart", "ceza koşulu", "ceza şartı"]},
                {"kaynak": "المحكمة المختصة", "kabul": ["yetkili mahkeme", "yetkili mahkemeler"]},
                {"kaynak": "إنهاء العقد", "kabul": ["fesih", "sona erdirme", "sözleşmenin feshi"]},
                {"kaynak": "الإشعارات", "kabul": ["tebligat", "bildirim", "ihbar"]},
                {"kaynak": "السرية", "kabul": ["gizlilik", "sır saklama", "gizlilik yükümlülüğü"]},
            ],
            "sayilar": ["12,500.00", "18%", "0,5%"],
            "tarihler": ["2025-03-14"],
        },
        "fatura": {
            "metin": {
                "baslik": "فاتورة تجارية",
                "no_etiket": "رقم الفاتورة", "no": "INV-AR-2025-0042",
                "tarih_etiket": "تاريخ الفاتورة", "tarih": "2025-03-14",
                "satici_etiket": "البائع", "satici": "شركة النور للتجارة والتوريدات، القاهرة",
                "alici_etiket": "المشتري", "alici": "شركة الخليج للمقاولات، جدة",
                "sutunlar": ["البيان", "الكمية", "سعر الوحدة", "المبلغ"],
                "satirlar": [
                    ["مرشح HF-220", "10", "1,250.00", "12,500.00"],
                    ["طقم إحكام SK-45", "25", "84.50", "2,112.50"],
                    ["مقياس ضغط PG-9", "4", "3,700.00", "14,800.00"],
                    ["صمام CV-12", "8", "215.75", "1,726.00"],
                ],
                "ara_etiket": "المجموع الفرعي", "ara": "31,138.50",
                "kdv_etiket": "ضريبة القيمة المضافة 18%", "kdv": "5,604.93",
                "toplam_etiket": "الإجمالي المستحق", "toplam": "36,743.43",
                "odeme": "شروط الدفع: تحويل مصرفي خلال 30 يومًا",
                "vade": "تاريخ الاستحقاق: 2025-04-13",
            },
            "terimler": [
                {"kaynak": "فاتورة تجارية", "kabul": ["ticari fatura", "fatura"]},
                {"kaynak": "سعر الوحدة", "kabul": ["birim fiyat", "birim fiyatı"]},
                {"kaynak": "ضريبة القيمة المضافة", "kabul": ["KDV", "katma değer vergisi"]},
                {"kaynak": "المجموع الفرعي", "kabul": ["ara toplam", "ara tutar"]},
                {"kaynak": "شروط الدفع", "kabul": ["ödeme koşulları", "ödeme şartları"]},
                {"kaynak": "تاريخ الاستحقاق", "kabul": ["vade tarihi", "son ödeme tarihi", "vade"]},
            ],
            "sayilar": ["12,500.00", "2,112.50", "14,800.00", "1,726.00", "31,138.50", "5,604.93", "36,743.43",
                        "18%"],
            "tarihler": ["2025-03-14", "2025-04-13"],
        },
        "ihtar": {
            "metin": {
                "baslik": "إشعار بالتأخر في السداد ومطالبة نهائية بالدفع",
                "tarih_etiket": "التاريخ", "tarih": "2025-03-14",
                "kime_etiket": "إلى", "kime": "شركة الخليج للمقاولات، شارع الملك فهد 22، جدة",
                "kimden_etiket": "من", "kimden": "شركة النور للتجارة والتوريدات، القاهرة",
                "konu_etiket": "الموضوع", "konu": "فاتورة غير مدفوعة INV-AR-2025-0042 وتأخر السداد",
                "hitap": "السادة شركة الخليج للمقاولات،",
                "paragraflar": [
                    "بموجب عقد التوريد المؤرخ 2025-01-09 والفاتورة رقم INV-AR-2025-0042، كان عليكم سداد "
                    "مبلغ 36,743.43 دولار خلال 30 يومًا من تاريخ الفاتورة.",
                    "لم يتم استلام المبلغ حتى تاريخه، وبذلك تعتبرون متأخرين في السداد عن المبلغ غير المدفوع "
                    "المشار إليه أعلاه.",
                    "نمنحكم بموجب هذا إشعار مهلة نهائية مقدارها 14 يومًا من تاريخ استلامه لسداد المبلغ "
                    "المذكور.",
                    "وفي حال انقضاء المهلة دون سداد، سنطالب بفوائد التأخير بواقع 9% سنويًا، وسنتخذ "
                    "الإجراءات القانونية اللازمة.",
                    "هذا الإشعار لا يخل بأي من حقوقنا الأخرى.",
                ],
                "kapanis": "وتفضلوا بقبول فائق الاحترام، شركة النور للتجارة والتوريدات - الإدارة القانونية",
            },
            "terimler": [
                {"kaynak": "تأخر السداد", "kabul": ["temerrüt", "gecikme", "temerrüde düşme"]},
                {"kaynak": "مهلة", "kabul": ["süre", "mühlet", "son süre"]},
                {"kaynak": "فوائد التأخير", "kabul": ["temerrüt faizi", "gecikme faizi"]},
                {"kaynak": "إشعار", "kabul": ["ihtar", "ihtarname", "bildirim"]},
                {"kaynak": "فاتورة غير مدفوعة", "kabul": ["ödenmemiş fatura", "ödenmeyen fatura",
                                                          "vadesi geçmiş fatura"]},
                {"kaynak": "مطالبة", "kabul": ["talep", "ödeme talebi", "alacak talebi"]},
            ],
            "sayilar": ["36,743.43", "14", "9%"],
            "tarihler": ["2025-03-14", "2025-01-09"],
        },
    }


def _icerik_zh() -> dict:
    return {
        "sozlesme": {
            "metin": {
                "baslik": "供货及安装合同",
                "no_etiket": "合同编号", "no": "ZH-HT-2025-003",
                "tarih_etiket": "签订日期", "tarih": "2025-03-14",
                "taraf1": "供货方：北方精密机械有限公司，地址：上海市浦东新区世纪大道 88 号",
                "taraf2": "采购方：东方电子设备有限公司，地址：北京市朝阳区建国路 66 号",
                "maddeler": [
                    ("第一条 合同标的",
                     "供货方负责供应并安装两套工业过滤设备，合同总金额为 12,500.00 美元，交货期为合同签订"
                     "之日起 90 日。"),
                    ("第二条 不可抗力",
                     "因不可抗力事件，包括地震、洪水、疫情、战争、禁运、罢工及政府行为，导致不能履行或"
                     "延迟履行的，双方均不承担责任。受影响一方应在 10 日内以书面形式通知另一方。"),
                    ("第三条 违约金",
                     "供货方逾期交货的，应按合同金额的 18% 向采购方支付违约金，按每日 0.5% 计算，且不影响"
                     "采购方主张其他损失的权利。"),
                    ("第四条 合同解除",
                     "一方根本违约且在收到书面通知后 30 日内未予纠正的，另一方有权解除合同。"),
                    ("第五条 通知与送达地址",
                     "所有通知及函件均应以挂号信形式发送至合同中载明的送达地址；地址变更应在 5 日内书面"
                     "通知对方。"),
                    ("第六条 保密",
                     "双方应对因履行合同知悉的商业、技术和财务信息承担保密义务，未经书面同意不得向第三方"
                     "披露，该义务在合同终止后继续有效 5 年。"),
                    ("第七条 管辖法院",
                     "因本合同引起的争议适用中华人民共和国法律，由上海市第一中级人民法院管辖。"),
                ],
                "imza_etiketi": "双方签署：",
                "imza": "供货方：______________     采购方：______________",
            },
            "terimler": [
                {"kaynak": "不可抗力", "kabul": ["mücbir sebep", "zorlayıcı neden"]},
                {"kaynak": "违约金", "kabul": ["cezai şart", "ceza koşulu", "ceza"]},
                {"kaynak": "管辖法院", "kabul": ["yetkili mahkeme", "yetkili mahkemeler"]},
                {"kaynak": "合同解除", "kabul": ["fesih", "sona erdirme", "sözleşmenin feshi"]},
                {"kaynak": "通知", "kabul": ["tebligat", "bildirim", "ihbar"]},
                {"kaynak": "保密", "kabul": ["gizlilik", "sır saklama", "gizlilik yükümlülüğü"]},
            ],
            "sayilar": ["12,500.00", "18%", "0.5%"],
            "tarihler": ["2025-03-14"],
        },
        "fatura": {
            "metin": {
                "baslik": "商业发票",
                "no_etiket": "发票号", "no": "INV-ZH-2025-0042",
                "tarih_etiket": "开票日期", "tarih": "2025-03-14",
                "satici_etiket": "销售方", "satici": "北方精密机械有限公司，上海",
                "alici_etiket": "购买方", "alici": "东方电子设备有限公司，北京",
                "sutunlar": ["品名", "数量", "单价", "金额"],
                "satirlar": [
                    ["过滤器 HF-220", "10", "1,250.00", "12,500.00"],
                    ["密封件 SK-45", "25", "84.50", "2,112.50"],
                    ["压力表 PG-9", "4", "3,700.00", "14,800.00"],
                    ["调节阀 CV-12", "8", "215.75", "1,726.00"],
                ],
                "ara_etiket": "小计", "ara": "31,138.50",
                "kdv_etiket": "增值税 18%", "kdv": "5,604.93",
                "toplam_etiket": "应付合计", "toplam": "36,743.43",
                "odeme": "付款条件：30 日内银行转账",
                "vade": "到期日：2025-04-13",
            },
            "terimler": [
                {"kaynak": "商业发票", "kabul": ["ticari fatura", "fatura"]},
                {"kaynak": "单价", "kabul": ["birim fiyat", "birim fiyatı"]},
                {"kaynak": "增值税", "kabul": ["KDV", "katma değer vergisi"]},
                {"kaynak": "小计", "kabul": ["ara toplam", "ara tutar"]},
                {"kaynak": "付款条件", "kabul": ["ödeme koşulları", "ödeme şartları"]},
                {"kaynak": "到期日", "kabul": ["vade tarihi", "son ödeme tarihi", "vade"]},
            ],
            "sayilar": ["12,500.00", "2,112.50", "14,800.00", "1,726.00", "31,138.50", "5,604.93", "36,743.43",
                        "18%"],
            "tarihler": ["2025-03-14", "2025-04-13"],
        },
        "ihtar": {
            "metin": {
                "baslik": "逾期付款通知及最后催告",
                "tarih_etiket": "日期", "tarih": "2025-03-14",
                "kime_etiket": "收件人", "kime": "东方电子设备有限公司，北京市朝阳区建国路 66 号",
                "kimden_etiket": "发件人", "kimden": "北方精密机械有限公司，上海",
                "konu_etiket": "主题", "konu": "未付款发票 INV-ZH-2025-0042 及逾期付款",
                "hitap": "尊敬的女士们、先生们：",
                "paragraflar": [
                    "根据 2025-01-09 签订的供货合同及第 INV-ZH-2025-0042 号发票，贵司应在开票日期后 30 日内"
                    "支付 36,743.43 美元。",
                    "截至本通知之日，我方尚未收到上述款项，贵司已构成逾期付款。",
                    "现给予贵司自收到本通知之日起 14 日的最后期限，请在该期限内支付上述款项。",
                    "如逾期仍未支付，我方将按年利率 9% 主张逾期利息，并采取法律措施。",
                    "本通知不影响我方的其他权利。",
                ],
                "kapanis": "顺颂商祺，北方精密机械有限公司 法务部",
            },
            "terimler": [
                {"kaynak": "逾期付款", "kabul": ["temerrüt", "gecikme", "temerrüde düşme"]},
                {"kaynak": "期限", "kabul": ["süre", "mühlet", "son süre"]},
                {"kaynak": "逾期利息", "kabul": ["temerrüt faizi", "gecikme faizi"]},
                {"kaynak": "通知", "kabul": ["ihtar", "ihtarname", "bildirim"]},
                {"kaynak": "未付款发票", "kabul": ["ödenmemiş fatura", "ödenmeyen fatura",
                                                   "vadesi geçmiş fatura"]},
                {"kaynak": "催告", "kabul": ["ihtar", "ödeme talebi", "ihtarname"]},
            ],
            "sayilar": ["36,743.43", "14", "9%"],
            "tarihler": ["2025-03-14", "2025-01-09"],
        },
    }


ICERIK_URETICILERI = {"en": _icerik_en, "de": _icerik_de, "ru": _icerik_ru, "ar": _icerik_ar, "zh": _icerik_zh}
SAYFA_URETICILERI = {"sozlesme": _sozlesme_sayfalari, "fatura": _fatura_sayfalari, "ihtar": _ihtar_sayfalari}


# --------------------------------------------------------------------------- #
# Üretim
# --------------------------------------------------------------------------- #


def _tablo_bilgisi(m: dict) -> dict:
    """Fatura tablosunun cevap anahtarı: satır/sütun sayısı, sütun x konumları, hücre metinleri."""
    return {
        "satir": 1 + len(m["satirlar"]),  # başlık satırı + veri satırları
        "sutun": len(m["sutunlar"]),
        "sutun_x": [SUTUN_X[i] for i in range(len(m["sutunlar"]))],
        "baslik": list(m["sutunlar"]),
        "satirlar": [list(s) for s in m["satirlar"]],
    }


def uret(dst: Path, tarama: bool = False, tohum: int = TOHUM) -> dict:
    """Tüm desteklenen dillerin belgelerini ``dst`` altına yazar; cevap anahtarını döner.

    Yazılanlar: ``<dil>_<tür>.pdf`` (dil x tür), ``yabanci_anahtar.json``, ``atlanan.json``.
    Uygun yazı tipi bulunamayan dil atlanır ve nedeni ``atlanan.json`` içine yazılır; anahtarın ``belgeler``
    listesine o dil için kayıt girilmez, ``atlanan`` listesine gerekçe girilir.
    """
    dst = Path(dst)
    dst.mkdir(parents=True, exist_ok=True)
    atlanan: list[dict] = []
    belgeler: list[dict] = []

    for dil in DILLER:
        betik = DIL_BETIK[dil]
        font_dosyasi = font_bul(betik)
        if font_dosyasi is None:
            atlanan.append({
                "dil": dil,
                "betik": betik,
                "neden": f"{betik} alfabesini çizebilen yazı tipi bulunamadı (denenenler: "
                         f"{', '.join(FONT_ADAYLARI[betik])}); PDF üretilmedi.",
            })
            continue
        icerik = ICERIK_URETICILERI[dil]()
        for tur in TURLER:
            veri = icerik[tur]
            metin = veri["metin"]
            dosya_adi = f"{dil}_{tur}.pdf"
            hedef = dst / dosya_adi
            sayfalar = SAYFA_URETICILERI[tur](metin)
            yaz_metin_pdf(sayfalar, hedef, font_dosyasi, dil)
            if tarama:
                _tara(hedef, hedef, tohum + len(belgeler))
            belge = {
                "dosya": dosya_adi,
                "dil": dil,
                "tur": tur,
                "font": str(font_dosyasi),
                "terimler": veri["terimler"],
                "sayilar": veri["sayilar"],
                "tarihler": veri["tarihler"],
            }
            if tur == "fatura":
                belge["tablo"] = _tablo_bilgisi(metin)
            belgeler.append(belge)

    anahtar = {"tohum": tohum, "tarama": bool(tarama), "diller": list(DILLER), "turler": list(TURLER),
               "belgeler": belgeler, "atlanan": atlanan}
    (dst / ANAHTAR_ADI).write_text(json.dumps(anahtar, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (dst / ATLANAN_ADI).write_text(json.dumps(atlanan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return anahtar


def kontrol(dst: Path) -> None:
    """Elle inceleme yardımcısı: her PDF için sayfa sayısı, ilk satırlar ve metin katmanı var mı."""
    for yol in sorted(Path(dst).glob("*.pdf")):
        with pymupdf.open(str(yol)) as doc:
            metin = pdf_metni(yol)
            ozet = " ".join(metin.split())[:110]
            print(f"{yol.name}: {len(doc)} sayfa, metin katmanı {'var' if metin.strip() else 'YOK'}")
            print(f"    {ozet}")
            print(f"    repr: {metin[:160]!r}")
    for ad in (ANAHTAR_ADI, ATLANAN_ADI):
        yol = Path(dst) / ad
        if yol.exists():
            print(f"{ad}: {len(json.loads(yol.read_text(encoding='utf-8')))} kayıt/eleman")


def main() -> None:
    args = [a for a in sys.argv[1:]]
    tarama = "--tarama" in args
    kontrol_sec = "--kontrol" in args
    yollar = [a for a in args if not a.startswith("--")]
    dst = Path(yollar[0]) if yollar else VARSAYILAN_CIKTI
    anahtar = uret(dst, tarama=tarama)
    if not tarama:  # cevap anahtarının kalıcı kopyası (taranmış varyant anahtarı değiştirmez)
        ANAHTAR_YOL.write_text(json.dumps(anahtar, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Yazıldı: {dst} ({len(anahtar['belgeler'])} belge, atlanan: "
          f"{', '.join(a['dil'] for a in anahtar['atlanan']) or '-'})")
    if kontrol_sec:
        kontrol(dst)


if __name__ == "__main__":
    main()
