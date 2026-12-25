"""Yapay "zor" veri üreticileri.

HER ÜRETİCİ TOHUMLUDUR (seed) ve cevap anahtarını üretimle BİRLİKTE döndürür. Amaç: indeksleyici / bölücü /
adlandırıcıyı gerçekçi ama TAMAMEN YAPAY veriyle sınamak. Gerçek müvekkil verisi kullanılmaz, ağa çıkılmaz.

Üreticiler (SIRA 3a–3e):
    * ``uret_dosya_turleri``  — 2.1: pdf, docx, udf, jpg/png, çok sayfalı tif, eml, msg, zip, iç içe klasör
    * ``uret_ocr``           — 2.4: 100 dpi, perspektif/foto, damgalı-imzalı sayfalar
    * ``uret_ters_tarama``   — 2.3a: 90°/180°/270° döndürülmüş yalnız-görüntü sayfalar + açı anahtarı
    * ``uret_egik_tarama``   — 2.3b: 3°/5°/7° eğik ve 180°+4° birleşik yalnız-görüntü sayfalar + eğiklik anahtarı
    * ``uret_birlesik_pdf``  — 2.5: tek PDF içinde birleşik belgeler (farklı tür, aynı tür, başlıksız devam, sayaç)
    * ``uret_eposta``        — 2.7: ekli, RE:/FW: zinciri, HTML-yalnız, Türkçe karakterli konu
    * ``uret_alt_belge_adlari`` — 2.8: tür + tarih + taraf + numara bilinen belgeler (ad doğruluğu)
    * ``uret_bozuk_kopya``   — 2.2 + 2.9: şifreli/bozuk/0 bayt/.xlsx/.heic dosyalar + birebir kopya

Cevap anahtarı biçimi::

    {"seed": 7, "klasor": "<müvekkil klasörü>", "belgeler": [
        {"ad": "kira_dilekcesi.pdf", "tur": "pdf", "sayfa": 2, "ipucu": "KİRA TESPİT",
         "ust": None, "dil": "tr"}, ...]}

``ust`` dolu ise belge, o ada sahip belgenin (ZIP/e-posta) ÇOCUĞUDUR. ``sayfa`` = 0 ise sayfa taşımayan arşiv.
``beklenen`` alanı "hata" ise dosyanın çökmeden uyarı üretmesi beklenir (bozuk/geçersiz biçim).

NOT (biçim sınırı): Outlook ``.msg`` biçimi bu projede YAZILAMIYOR (bkz. scripts/anon/mail.py). Bu yüzden
``.msg`` için yalnız "tür tanınır + bozuk dosya çökmeden uyarı verir" senaryosu üretilir.
"""
from __future__ import annotations

import json
import random
import sys
import zipfile
from email.message import EmailMessage
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.sentetik.dilekce import write_text_pdf, write_udf  # noqa: E402

KLASOR = "musteri_klasoru"
ANAHTAR_DOSYASI = "anahtar.json"


# --------------------------------------------------------------------------- #
# Yardımcılar
# --------------------------------------------------------------------------- #


def _pdf_sayfa(pdf: Path) -> int:
    """PDF'in gerçek sayfa sayısı (cevap anahtarı için)."""
    import pymupdf

    with pymupdf.open(str(pdf)) as d:
        return d.page_count


def _gorsel_sayfa(img: Path) -> int:
    """Görselin PDF'e çevrildiğinde kaç sayfa olacağı (PyMuPDF çerçeve sayısı)."""
    import pymupdf

    with pymupdf.open(str(img)) as im:
        try:
            return im.page_count
        except Exception:  # noqa: BLE001
            return 1


def _jel_metin(sayfa: str) -> str:
    return (f"Sayın Hâkimliğe, müvekkilimiz ile davalı arasındaki sözleşme kapsamında {sayfa} numaralı sayfa "
            "kapsamında beyanlarımız aşağıda sunulmuştur.")


def _kira_dilekcesi(rnd: random.Random) -> list[str]:
    paras = ["İSTANBUL 5. SULH HUKUK MAHKEMESİ'NE", "",
             "KİRA TESPİT DAVASI DİLEKÇESİ", "",
             "DAVACI: Ayşe Yılmaz (yapay)", "DAVALI: Mehmet Demir (yapay)", "KONU: Kira bedelinin tespiti", ""]
    for i in range(1, 26 + rnd.randint(0, 4)):
        paras.append(f"{i}. bent — {_jel_metin(str(i))} Bu bent yapay üretilmiştir, gerçek kişi/kurum yoktur.")
        if i % 5 == 0:
            paras.append("")
    paras += ["SONUÇ: Kira bedelinin aylık 12.500 TL olarak tespitine karar verilmesini talep ederiz.", "",
              "Davacı Vekili"]
    return paras


def _yaz_docx(dst: Path) -> Path:
    from docx import Document

    d = Document()
    d.add_paragraph("TUTANAK")
    d.add_paragraph("Taraflar 12.03.2024 tarihinde büroda bir araya gelmiştir (yapay).")
    d.add_paragraph("Görüşülen hususlar aşağıdaki tabloda özetlenmiştir.")
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text = "Konu"
    t.cell(0, 1).text = "Sonuç"
    t.cell(1, 0).text = "Ödeme planı"
    t.cell(1, 1).text = "Üç taksit"
    d.add_paragraph("İşbu tutanak iki nüsha düzenlenmiştir.")
    dst.parent.mkdir(parents=True, exist_ok=True)
    d.save(str(dst))
    return dst


def _yaz_gorsel(dst: Path, renk: tuple[int, int, int], boyut: tuple[int, int] = (600, 900)) -> Path:
    from PIL import Image, ImageDraw

    img = Image.new("RGB", boyut, "white")
    dr = ImageDraw.Draw(img)
    dr.rectangle([40, 40, boyut[0] - 40, boyut[1] - 40], outline=renk, width=6)
    dr.line([60, 140, boyut[0] - 60, 140], fill=renk, width=3)
    dst.parent.mkdir(parents=True, exist_ok=True)
    img.save(dst)
    return dst


def _yaz_cok_sayfali_tif(dst: Path, sayfa: int = 3, boyut: tuple[int, int] = (500, 700)) -> Path:
    from PIL import Image, ImageDraw

    kareler = []
    for i in range(sayfa):
        img = Image.new("RGB", boyut, "white")
        dr = ImageDraw.Draw(img)
        dr.rectangle([30, 30, boyut[0] - 30, boyut[1] - 30], outline=(40, 40, 160), width=5)
        for j in range(i + 1):  # her sayfada farklı sayıda çizgi -> çerçeveler birbirinden ayrılır
            dr.line([50, 100 + j * 40, boyut[0] - 50, 100 + j * 40], fill=(40, 40, 160), width=3)
        kareler.append(img)
    dst.parent.mkdir(parents=True, exist_ok=True)
    kareler[0].save(dst, save_all=True, append_images=kareler[1:], format="TIFF")
    return dst


def _yaz_eml(dst: Path, ek: Path) -> Path:
    m = EmailMessage()
    m["From"] = "yapay.gonderen@ornek.test"
    m["To"] = "yapay.alici@ornek.test"
    m["Date"] = "Tue, 12 Mar 2024 09:30:00 +0300"
    m["Subject"] = "Kira ödemesi hakkında (yapay)"
    m.set_content("Sayın İlgililer,\n\nKira ödemesi 12.03.2024 tarihinde yapılmıştır. Ekte dekont yer alır.\n\n"
                  "Saygılarımızla,\nYapay Gönderen\n")
    m.add_attachment(ek.read_bytes(), maintype="application", subtype="pdf", filename=ek.name)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(bytes(m))
    return dst


# --------------------------------------------------------------------------- #
# 2.1 — Dosya türleri
# --------------------------------------------------------------------------- #


def uret_dosya_turleri(dst: Path, seed: int = 7, anahtar_yaz: bool = True) -> dict:
    """2.1 senaryosu: her desteklenen türden en az bir dosya + iç içe klasörler + cevap anahtarı.

    ``dst`` altında ``musteri_klasoru/`` oluşturulur (indeksleyiciye verilecek klasör), ``dst/anahtar.json``
    cevap anahtarını içerir. Döndürülen sözlük aynı anahtardır.
    """
    rnd = random.Random(seed)
    dst = Path(dst)
    kok = dst / KLASOR
    kok.mkdir(parents=True, exist_ok=True)
    belgeler: list[dict] = []

    # 1) Metinli PDF (çok sayfalı)
    pdf = write_text_pdf(_kira_dilekcesi(rnd), kok / "kira_dilekcesi.pdf")
    belgeler.append({"ad": pdf.name, "tur": "pdf", "sayfa": _pdf_sayfa(pdf),
                     "ipucu": "KİRA TESPİT", "ust": None, "dil": "tr"})

    # 2) DOCX (paragraf + tablo)
    docx = _yaz_docx(kok / "tutanak.docx")
    belgeler.append({"ad": docx.name, "tur": "docx", "sayfa": None, "ipucu": "TUTANAK",
                     "ust": None, "dil": "tr"})

    # 3) UDF (UYAP, ZIP içinde content.xml)
    udf = write_udf(["BEYAN DİLEKÇESİ", "Davalı vekili olarak beyanlarımızı sunarız (yapay).",
                     "Eklerimiz dilekçe ekindedir."], kok / "beyan.udf")
    belgeler.append({"ad": udf.name, "tur": "udf", "sayfa": None, "ipucu": "BEYAN",
                     "ust": None, "dil": "tr"})

    # 4) Tek sayfalık görseller (jpg, png)
    jpg = _yaz_gorsel(kok / "makbuz.jpg", (150, 40, 40))
    belgeler.append({"ad": jpg.name, "tur": "image", "sayfa": _gorsel_sayfa(jpg),
                     "ipucu": None, "ust": None, "dil": None})
    png = _yaz_gorsel(kok / "kroki.png", (40, 120, 40), boyut=(700, 500))
    belgeler.append({"ad": png.name, "tur": "image", "sayfa": _gorsel_sayfa(png),
                     "ipucu": None, "ust": None, "dil": None})

    # 5) Çok sayfalı TIF (tarama)
    tif = _yaz_cok_sayfali_tif(kok / "taranmis_3sayfa.tif", sayfa=3)
    belgeler.append({"ad": tif.name, "tur": "image", "sayfa": _gorsel_sayfa(tif),
                     "ipucu": None, "ust": None, "dil": None})

    # 6) E-posta (.eml) + eki (ek PDF de ayrı belge olarak indekslenir)
    ek = write_text_pdf(["DEKONT", "12.03.2024 tarihli kira ödemesi dekontu (yapay)."], kok / "ek_dekont.pdf",
                        header=None, footer="")
    eml = _yaz_eml(kok / "eposta.eml", ek)
    belgeler.append({"ad": eml.name, "tur": "eml", "sayfa": None, "ipucu": "Kira ödemesi",
                     "ust": None, "dil": "tr"})
    belgeler.append({"ad": ek.name, "tur": "pdf", "sayfa": _pdf_sayfa(ek), "ipucu": "DEKONT",
                     "ust": eml.name, "dil": "tr"})
    ek.unlink()  # ek yalnız e-postanın içinde kalsın

    # 7) ZIP (kendi içinde PDF + DOCX, alt klasörlü)
    zip_pdf = write_text_pdf(["ARŞİV İÇİ BELGE", "ZIP içindeki metinli PDF (yapay)."], dst / "arsiv_icerik.pdf",
                             header=None, footer="")
    zip_docx = _yaz_docx(dst / "arsiv_icerik2.docx")
    zip_yolu = kok / "deliller.zip"
    with zipfile.ZipFile(zip_yolu, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(zip_pdf.name, zip_pdf.read_bytes())
        z.writestr(f"alt/{zip_docx.name}", zip_docx.read_bytes())
    belgeler.append({"ad": zip_yolu.name, "tur": "zip", "sayfa": 0, "ipucu": None,
                     "ust": None, "dil": None})
    belgeler.append({"ad": zip_pdf.name, "tur": "pdf", "sayfa": 1, "ipucu": "ARŞİV İÇİ",
                     "ust": zip_yolu.name, "dil": None})
    belgeler.append({"ad": zip_docx.name, "tur": "docx", "sayfa": None, "ipucu": "TUTANAK",
                     "ust": zip_yolu.name, "dil": None})
    zip_pdf.unlink()
    zip_docx.unlink()

    # 8) İç içe klasörler (2 seviye)
    vekalet = write_text_pdf(["VEKALETNAME", "Noter onaylı vekaletname (yapay)."], 
                             kok / "alt_klasor" / "ic_klasor" / "vekaletname.pdf", header=None, footer="")
    belgeler.append({"ad": vekalet.name, "tur": "pdf", "sayfa": 1, "ipucu": "VEKALETNAME",
                     "ust": None, "dil": "tr"})

    # 9) MSG: biçim yazılamadığı için yalnız "tür tanınır + çökmeden uyarı" senaryosu
    msg = kok / "bozuk_mesaj.msg"
    msg.write_bytes(b"\xd0\xcf\x11\xe0 yapay bozuk msg govdesi")
    belgeler.append({"ad": msg.name, "tur": "msg", "sayfa": 0, "ipucu": None,
                     "ust": None, "dil": None, "beklenen": "hata"})

    anahtar = {"seed": seed, "klasor": KLASOR, "belgeler": belgeler}
    if anahtar_yaz:
        (dst / ANAHTAR_DOSYASI).write_text(json.dumps(anahtar, ensure_ascii=False, indent=2), encoding="utf-8")
    return anahtar


# --------------------------------------------------------------------------- #
# 2.4 — OCR (100 dpi, perspektif/foto, damgalı-imzalı)
# --------------------------------------------------------------------------- #

FONT_ADAYLARI = ["/System/Library/Fonts/Supplemental/Arial.ttf",
                 r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\segoeui.ttf",
                 r"C:\Windows\Fonts\times.ttf", r"C:\Windows\Fonts\calibri.ttf",
                 "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                 "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"]
_FONT_ONBELLEK: dict[int, object] = {}


def _font(px: int):
    """Okunaklı (Türkçe karakterli) bir TrueType font; bulunamazsa PIL varsayılanı."""
    from PIL import ImageFont

    if px not in _FONT_ONBELLEK:
        secili = next((p for p in FONT_ADAYLARI if Path(p).exists()), None)
        _FONT_ONBELLEK[px] = ImageFont.truetype(secili, px) if secili else ImageFont.load_default()
    return _FONT_ONBELLEK[px]


def _yazi_sayfasi(satirlar: list[str], boyut: tuple[int, int] = (827, 1169),
                  px: int = 30) -> "object":
    """Beyaz zemin üzerine düz metin sayfası çizer (A4 100 dpi = 827x1169 piksel)."""
    from PIL import Image, ImageDraw

    img = Image.new("RGB", boyut, "white")
    dr = ImageDraw.Draw(img)
    f = _font(px)
    y = int(px * 1.6)
    for satir in satirlar:
        dr.text((int(px * 1.5), y), satir, fill=(25, 25, 25), font=f)
        y += int(px * 1.7)
    return img


def _perspektif_uygula(img, dikey: float = 0.05, yatay: float = 0.06, seed: int = 0):
    """Düz sayfayı el/foto çekimi gibi hafif perspektif + ışık gradyanı + az gürültüyle bozar."""
    import cv2
    import numpy as np

    arr = np.array(img.convert("RGB"))
    h, w = arr.shape[:2]
    src = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    dst = np.float32([[w * yatay, h * dikey],
                      [w * (1 - yatay * 0.5), h * dikey * 1.6],
                      [w * (1 - yatay), h * (1 - dikey * 0.4)],
                      [w * yatay * 0.5, h * (1 - dikey * 1.1)]])
    m = cv2.getPerspectiveTransform(src, dst)
    out = cv2.warpPerspective(arr, m, (w, h), flags=cv2.INTER_CUBIC,
                              borderMode=cv2.BORDER_CONSTANT, borderValue=(232, 232, 232))
    # ışık gradyanı: sağ üst biraz koyu
    gx = np.linspace(1.0, 0.86, w, dtype="float32")[None, :, None]
    out = np.clip(out.astype("float32") * gx, 0, 255)
    rnd = np.random.default_rng(seed)
    out = np.clip(out + rnd.normal(0, 3.0, out.shape), 0, 255).astype("uint8")
    from PIL import Image

    return Image.fromarray(out)


def _damga_ve_imza_ekle(img, seed: int = 0):
    """Sayfaya kırmızı yuvarlak kaşe ve el imzası çizer (metin okunabilir kalır)."""
    from PIL import ImageDraw

    dr = ImageDraw.Draw(img)
    w, h = img.size
    # kaşe: kırmızı çift elips + iç yazı
    cx, cy, rx, ry = int(w * 0.68), int(h * 0.72), int(w * 0.16), int(h * 0.075)
    for kalinlik in (5, 2):
        dr.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], outline=(190, 30, 30), width=kalinlik)
        dr.ellipse([cx - rx + 8, cy - ry + 8, cx + rx - 8, cy + ry - 8], outline=(190, 30, 30), width=1)
    f = _font(int(w * 0.026))
    dr.text((cx - int(rx * 0.62), cy - int(ry * 0.55)), "YAPAY NOTER", fill=(190, 30, 30), font=f)
    # imza: birkaç serbest çizgi
    rnd = random.Random(seed)
    x, y = int(w * 0.18), int(h * 0.86)
    noktalar = [(x, y)]
    for _ in range(9):
        x += rnd.randint(18, 46)
        y += rnd.randint(-26, 26)
        noktalar.append((x, y))
    dr.line(noktalar, fill=(20, 20, 90), width=4, joint="curve")
    return img


def uret_ocr(dst: Path, seed: int = 11, anahtar_yaz: bool = True) -> dict:
    """2.4 senaryosu: OCR'ı zorlayan üç görsel sayfa + cevap anahtarı.

    * ``dusuk_cozunurluk_100dpi.png`` — A4'ün 100 dpi karşılığı (827x1169 px), küçük puntolu düz metin.
    * ``perspektif_foto.jpg`` — perspektif bozulmuş, ışığı düzensiz "telefonla çekilmiş" sayfa.
    * ``damgali_imzali.png`` — kırmızı kaşe ve el imzası bulunan dilekçe benzeri sayfa.

    Cevap anahtarı (``anahtar.json``) her belge için OCR'ın bulması beklenen ASCII'ye indirgenmiş
    kelimeleri (``beklenen_kelimeler``) taşır; gerçek kişi/kurum adı yoktur.
    """
    dst = Path(dst)
    kok = dst / KLASOR
    kok.mkdir(parents=True, exist_ok=True)
    belgeler: list[dict] = []

    # 1) 100 dpi (düşük çözünürlük) düz tarama
    d1 = kok / "dusuk_cozunurluk_100dpi.png"
    _yazi_sayfasi([
        "KIRA TESPIT DILEKCESI",
        "",
        "Sayin Hakimlige,",
        "Muvekkilimiz ile davali arasindaki kira sozlesmesi kapsaminda",
        "asagidaki hususlarin tespitini talep ederiz.",
        "",
        "Kira bedeli aylik 12500 TL olarak belirlenmistir (yapay).",
        "Is bu dilekce yapay uretilmistir, gercek kisi yoktur.",
        "",
        "Davaci Vekili",
    ], px=30).save(d1)
    belgeler.append({"ad": d1.name, "tur": "image", "sayfa": 1, "dpi": 100,
                     "beklenen_kelimeler": ["KIRA", "TESPIT", "DILEKCESI"], "aciklama": "dusuk cozunurluk"})

    # 2) Perspektif/foto çekimi
    d2 = kok / "perspektif_foto.jpg"
    sayfa = _yazi_sayfasi([
        "ODEME PLANI",
        "",
        "Borclu ile alacakli arasinda odeme plani duzenlenmistir.",
        "Odeme uc taksit halinde yapilacaktir.",
        "Birinci taksit 12.03.2024 tarihindedir (yapay).",
        "Perspektif fotograf simulasyonu ile bozulmustur.",
        "",
        "Taraflar",
    ], px=32)
    _perspektif_uygula(sayfa, seed=seed).save(d2, quality=88)
    belgeler.append({"ad": d2.name, "tur": "image", "sayfa": 1,
                     "beklenen_kelimeler": ["ODEME", "PLANI", "TAKSIT"], "aciklama": "perspektif_foto"})

    # 3) Damgalı + imzalı sayfa
    d3 = kok / "damgali_imzali.png"
    sayfa = _yazi_sayfasi([
        "TAAHHUTNAME",
        "",
        "Muvekkilimiz borc taahhudunu kabul etmektedir.",
        "Is bu belge iki nusha olarak duzenlenmistir (yapay).",
        "",
        "Borclu           Alacakli",
    ], px=32, boyut=(827, 1169))
    _damga_ve_imza_ekle(sayfa, seed=seed).save(d3)
    belgeler.append({"ad": d3.name, "tur": "image", "sayfa": 1,
                     "beklenen_kelimeler": ["TAAHHUTNAME", "BORC", "NOTER"], "aciklama": "damgali_imzali"})

    anahtar = {"seed": seed, "klasor": KLASOR, "belgeler": belgeler}
    if anahtar_yaz:
        (dst / ANAHTAR_DOSYASI).write_text(json.dumps(anahtar, ensure_ascii=False, indent=2), encoding="utf-8")
    return anahtar


# --------------------------------------------------------------------------- #
# 2.5 — Birleşik PDF bölme
# --------------------------------------------------------------------------- #

BIRLESIK_ADI = "birlesik_dosya.pdf"

# Belge türü anahtar sözcüğü İÇERMEYEN nötr Türkçe cümleler: bölücünün tür sezgisini yanıltmasınlar
# (aynı cümleler tests/test_bolme_kararlilik.py içinde de kullanılıyor).
_NOTR_CUMLELER = (
    "Taraflar arasında yürütülen yazışmalar sonucunda ödeme takvimi belirlenmiş ve karşılıklı olarak kabul edilmiştir.",
    "İlk taksitin mart ayı içinde ödenmesi, kalan bakiyenin haziran ayında kapatılması kararlaştırılmıştır.",
    "Bu husus yetkililerce imza altına alınmış ve kayda geçirilmiştir; gecikme hâlinde faiz uygulanacaktır.",
    "Teslimat sonrası sayım yapılmış, eksik kalemler ayrı bir listeye işlenmiş ve karşılıklı teyit sağlanmıştır.",
    "Ödeme, bildirilen hesaba aktarılacak; işlem masrafları gönderen tarafa ait olacaktır.",
)


def _govde(tohum: int, adet: int = 3) -> list[str]:
    """Nötr gövde satırları (tohuma göre döner; ardışık sayfalar birebir aynı olmasın)."""
    return [_NOTR_CUMLELER[(tohum + i) % len(_NOTR_CUMLELER)] for i in range(adet)]


def _yaz_sayfali_pdf(sayfalar: list[list[str]], dst: Path) -> Path:
    """Her liste öğesini AYRI bir sayfaya yazan küçük yardımcı (sayfa sayısı birebir korunur)."""
    import pymupdf

    from scripts.sentetik.dilekce import font_file

    ff = font_file()
    if ff is None:
        raise RuntimeError("Türkçe karakterli yazı tipi bulunamadı")
    doc = pymupdf.open()
    for satirlar in sayfalar:
        page = doc.new_page(width=595.2, height=841.7)
        page.insert_font(fontname="F0", fontfile=ff)
        page.insert_textbox(pymupdf.Rect(64, 70, 531, 790), "\n".join(satirlar),
                            fontname="F0", fontfile=ff, fontsize=11.5, lineheight=1.35)
    dst.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(dst), garbage=3, deflate=True)
    doc.close()
    return dst


def uret_birlesik_pdf(dst: Path, seed: int = 13, anahtar_yaz: bool = True) -> dict:
    """2.5 senaryosu: TEK PDF içinde birleştirilmiş 5 belge (9 sayfa) + cevap anahtarı.

    Kapsanan durumlar:
      * farklı türler art arda (sözleşme → dekont → e-Fatura → vekaletname → tutanak),
      * aynı tür art arda (iki e-Fatura, numaraları farklı),
      * başlıksız devam sayfası (sözleşmenin 2. sayfası küçük harfle başlar, başlık yok),
      * sayfa numarası sıfırlanan sayfa ("Sayfa 2/2" → "Sayfa 1/3").

    Cevap anahtarı (``dst/anahtar.json`` ve döndürülen sözlük)::

        {"seed": 13, "klasor": "musteri_klasoru",
         "belgeler": [{"ad": "birlesik_dosya.pdf", "tur": "pdf", "sayfa": 9, "ipucu": ..., "ust": None, "dil": "tr"}],
         "birlesik_pdf": "birlesik_dosya.pdf",
         "bolumler": [{"ad": "hizmet_sozlesmesi", "tur": "sozlesme", "ipucu": "...", "sayfalar": [0, 1]}, ...]}

    ``sayfalar`` = [ilk, son] (0 tabanlı, KAPSAYICI). Çıktı tamamen deterministiktir (tohum ortak imza için var).
    """
    kok = dst / KLASOR
    kok.mkdir(parents=True, exist_ok=True)

    sayfalar: list[list[str]] = []
    bolumler: list[dict] = []

    def ekle(ad: str, tur: str, ipucu: str, yeni: list[list[str]]) -> None:
        bas = len(sayfalar)
        sayfalar.extend(yeni)
        bolumler.append({"ad": ad, "tur": tur, "ipucu": ipucu, "sayfalar": [bas, len(sayfalar) - 1]})

    # 1) Sözleşme: başlıklı sayfa + BAŞLIKSIZ DEVAM sayfası (ikisi tek belge)
    ekle("hizmet_sozlesmesi", "sozlesme", "HİZMET SÖZLEŞMESİ", [
        ["HİZMET SÖZLEŞMESİ", "", "Düzenleme tarihi 01.03.2024 (yapay)", ""] + _govde(0, 4),
        ["taraflar aşağıdaki hususlarda anlaşmıştır:", ""] + _govde(1, 4),
    ])
    # 2) Farklı tür: banka dekontu (tek sayfa)
    ekle("banka_dekontu", "dekont", "BANKA DEKONTU", [
        ["BANKA DEKONTU", "", "Tutar: 85.000 TL", "İşlem tarihi: 12.03.2024"] + _govde(2, 2),
    ])
    # 3) AYNI TÜR ART ARDA: iki ayrı e-Fatura (numaralar farklı) -> iki belge
    for no, tohum in (("B-1", 3), ("B-2", 4)):
        ekle(f"e_fatura_{no.replace('-', '_').lower()}", "e_fatura", f"e-Fatura No: {no}", [
            [f"e-Fatura No: {no}", ""] + _govde(tohum, 3),
        ])
    # 4) Vekaletname (2 sayfa, sayfa numarası 1/2 -> 2/2 sürekli)
    ekle("vekaletname", "vekaletname", "VEKALETNAME", [
        ["VEKALETNAME (Sayfa 1/2)", ""] + _govde(0, 3),
        ["VEKALETNAME (Sayfa 2/2)", ""] + _govde(2, 3),
    ])
    # 5) Tutanak: SAYFA NUMARASI SIFIRLANIYOR (2/2 -> 1/3) -> yeni belge
    ekle("tutanak", "tutanak", "TUTANAK", [
        ["TUTANAK (Sayfa 1/3)", ""] + _govde(1, 3),
        ["TUTANAK (Sayfa 2/3)", ""] + _govde(3, 3),
    ])

    pdf = _yaz_sayfali_pdf(sayfalar, kok / BIRLESIK_ADI)
    gercek = _pdf_sayfa(pdf)
    if gercek != len(sayfalar):  # üretim kendi kendini denetler
        raise RuntimeError(f"birleşik PDF sayfa sayısı beklenmedik: {gercek} != {len(sayfalar)}")

    anahtar = {
        "seed": seed,
        "klasor": KLASOR,
        "belgeler": [{"ad": pdf.name, "tur": "pdf", "sayfa": gercek, "ipucu": "HİZMET SÖZLEŞMESİ",
                      "ust": None, "dil": "tr"}],
        "birlesik_pdf": pdf.name,
        "bolumler": bolumler,
    }
    if anahtar_yaz:
        (dst / ANAHTAR_DOSYASI).write_text(json.dumps(anahtar, ensure_ascii=False, indent=2), encoding="utf-8")
    return anahtar


# --------------------------------------------------------------------------- #
# 2.7 — E-posta (ekli, RE:/FW: zinciri, HTML-yalnız gövde, Türkçe karakterli konu)
# --------------------------------------------------------------------------- #

_EK_ALT_TURLER = {
    ".pdf": "pdf",
    ".docx": "vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "plain",
}


def _eml_yaz(dst: Path, *, kimden: str, kime: str, tarih: str, konu: str, govde: str,
             html: bool = False, ekler: list[Path] | None = None) -> Path:
    """Tek bir ``.eml`` dosyası yazar. ``html=True`` ise gövde YALNIZ HTML parçasıdır (düz metin alternatifi yok)."""
    m = EmailMessage()
    m["From"] = kimden
    m["To"] = kime
    m["Date"] = tarih
    m["Subject"] = konu
    if html:
        m.set_content(govde, subtype="html", charset="utf-8")
    else:
        m.set_content(govde, charset="utf-8")
    for ek in ekler or []:
        alt = _EK_ALT_TURLER.get(ek.suffix.lower(), "octet-stream")
        m.add_attachment(ek.read_bytes(), maintype="application", subtype=alt, filename=ek.name)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(bytes(m))
    return dst


def _eposta_ekli(kok: Path) -> tuple[Path, dict]:
    """(a) Ekli e-posta: gövde + PDF ve DOCX eki (ekler ayrıca çocuk belge olarak indekslenir)."""
    ek_pdf = write_text_pdf(["BANKA DEKONTU", "Tutar: 85.000 TL — 12.03.2024 tarihli kira ödemesi (yapay)."],
                            kok / "ek_dekont.pdf", header=None, footer="")
    ek_docx = _yaz_docx(kok / "ek_tutanak.docx")
    eml = _eml_yaz(kok / "ekli_eposta.eml", kimden="yapay.gonderen@ornek.test",
                   kime="yapay.alici@ornek.test", tarih="Tue, 12 Mar 2024 09:30:00 +0300",
                   konu="Kira ödemesi hakkında ekler (yapay)",
                   govde=("Sayın İlgililer,\n\nKira ödemesi 12.03.2024 tarihinde yapılmıştır. "
                          "Ekte dekont ve tutanak yer alır. (yapay)\n\nSaygılarımızla,\nYapay Gönderen\n"),
                   ekler=[ek_pdf, ek_docx])
    meta = {"aciklama": "ekli", "konu": "Kira ödemesi hakkında ekler",
            "ipuclari": ["Kira ödemesi", "yapay.gonderen@ornek.test"],
            "ekler": [{"ad": ek_pdf.name, "tur": "pdf", "sayfa": _pdf_sayfa(ek_pdf), "ipucu": "BANKA DEKONTU"},
                      {"ad": ek_docx.name, "tur": "docx", "sayfa": None, "ipucu": "TUTANAK"}],
            "ekler_dosya": [ek_pdf, ek_docx]}
    return eml, meta


def _eposta_zincir(kok: Path) -> tuple[Path, dict]:
    """(b) RE:/FW: zinciri: konu önekleri + gövdede iki alıntılanmış önceki mesaj."""
    konu = "FW: RE: Kira artışı hakkında (yapay)"
    govde = ("Sayın Avukat Bey,\n\nAşağıdaki yazışmayı bilginize sunarım; artış oranı teyit edilmiştir. "
             "(yapay)\n\n"
             "-----Önceki mesaj-----\n"
             "Kimden: yapay.alici@ornek.test\n"
             "Gönderilme: Mon, 11 Mar 2024 15:20:00 +0300\n"
             "Konu: RE: Kira artışı hakkında (yapay)\n"
             "Kime: yapay.gonderen@ornek.test\n\n"
             "Artış oranını teyit eder misiniz? (yapay)\n\n"
             "-----Önceki mesaj-----\n"
             "Kimden: yapay.gonderen@ornek.test\n"
             "Gönderilme: Mon, 11 Mar 2024 11:05:00 +0300\n"
             "Konu: Kira artışı hakkında (yapay)\n"
             "Kime: yapay.alici@ornek.test\n\n"
             "2024 yılı artış oranı TÜFE'ye göre uygulanacaktır. (yapay)\n")
    eml = _eml_yaz(kok / "zincir_eposta.eml", kimden="yapay.alici@ornek.test",
                   kime="yapay.gonderen@ornek.test", tarih="Wed, 13 Mar 2024 08:00:00 +0300",
                   konu=konu, govde=govde)
    meta = {"aciklama": "zincir", "konu": konu, "onekler": ["FW:", "RE:"], "alinti_sayisi": 2,
            "ipuclari": ["Artış oranını teyit eder misiniz", "TÜFE'ye göre"],
            "alinti_konu": "Konu: RE: Kira artışı hakkında", "ekler": []}
    return eml, meta


def _eposta_html_yalniz(kok: Path) -> tuple[Path, dict]:
    """(c) HTML-yalnız gövde: düz metin alternatifi yok; etiketler temizlenip metne çevrilmeli."""
    html = ("<html><head><meta charset='utf-8'></head><body>"
            "<h1>ÖDEME PLANI</h1>"
            "<p>Toplam <b>85.000 TL</b> tutarında ödeme planı aşağıdadır;&nbsp;taksit sayısı 3'tür.</p>"
            "<table border='1'><tr><td>Taksit 1</td><td>30.000 TL</td></tr>"
            "<tr><td>Taksit 2</td><td>30.000 TL</td></tr>"
            "<tr><td>Taksit 3</td><td>25.000 TL</td></tr></table>"
            "<p>Saygılarımızla,<br/><i>Yapay Muhasebe</i></p></body></html>")
    eml = _eml_yaz(kok / "html_yalniz.eml", kimden="yapay.muhasebe@ornek.test",
                   kime="yapay.alici@ornek.test", tarih="Thu, 14 Mar 2024 10:15:00 +0300",
                   konu="Ödeme planı (yalnız HTML, yapay)", govde=html, html=True)
    meta = {"aciklama": "html_yalniz", "konu": "Ödeme planı (yalnız HTML, yapay)", "html": True,
            "ipuclari": ["ÖDEME PLANI", "Taksit 2", "85.000 TL"],
            "etiket_yok": ["<p>", "<b>", "<table", "&nbsp;"], "ekler": []}
    return eml, meta


def _eposta_turkce_konu(kok: Path) -> tuple[Path, dict]:
    """(d) Türkçe karakterli konu (ı, İ, ş, ğ, ç, ö, ü) + Türkçe adlı ek."""
    konu = "ÖĞÜN ŞİKÂYETİ — İcra Takibine İtirazımız ÇĞİÖŞÜ (yapay)"
    ek = write_text_pdf(["İTİRAZ DİLEKÇESİ", "Borca itirazımız saklıdır (yapay)."],
                        kok / "Ödeme_Dekontu.pdf", header=None, footer="")
    eml = _eml_yaz(kok / "turkce_konu.eml", kimden="yapay.borclu@ornek.test",
                   kime="yapay.alici@ornek.test", tarih="Fri, 15 Mar 2024 16:45:00 +0300",
                   konu=konu,
                   govde=("Sayın Hâkimliğe,\n\nİcra takibine ığşçöüİ harflerini içeren itirazımızı sunarız. "
                          "(yapay)\n\nSaygılarımızla,\nYapay Borçlu\n"),
                   ekler=[ek])
    meta = {"aciklama": "turkce_konu", "konu": konu,
            "ipuclari": [konu, "İcra takibine ığşçöüİ harflerini"], "dil": "tr",
            "ekler": [{"ad": ek.name, "tur": "pdf", "sayfa": _pdf_sayfa(ek), "ipucu": "İTİRAZ DİLEKÇESİ"}],
            "ekler_dosya": [ek]}
    return eml, meta


def uret_eposta(dst: Path, seed: int = 17, anahtar_yaz: bool = True) -> dict:
    """2.7 senaryosu: dört e-posta (ekli, RE:/FW: zinciri, HTML-yalnız, Türkçe karakterli konu) + cevap anahtarı.

    ``dst`` altında ``musteri_klasoru/`` oluşturulur (indeksleyiciye verilecek klasör), ``dst/anahtar.json``
    cevap anahtarını içerir. Ekler yalnız e-postanın İÇİNDE kalır (kaynak dosyalar silinir), böylece çocuk
    belge olarak indekslenmeleri sınanabilir. Cevap anahtarı::

        {"seed": 17, "klasor": "musteri_klasoru",
         "belgeler": [{"ad": "ekli_eposta.eml", "tur": "eml", "sayfa": None, "ipucu": ..., "ust": None, "dil": "tr"}, ...],
         "e_postalar": [{"aciklama": "ekli", "konu": ..., "ipuclari": [...],
                         "ekler": [{"ad": ..., "tur": "pdf", "sayfa": 1}], "dosya": "ekli_eposta.eml"}, ...]}

    Çıktı tamamen deterministiktir (``seed`` ortak imza için var; rastgelelik kullanılmaz).
    """
    dst = Path(dst)
    kok = dst / KLASOR
    kok.mkdir(parents=True, exist_ok=True)
    random.Random(seed)  # tohum imzası

    belgeler: list[dict] = []
    e_postalar: list[dict] = []
    for uretici in (_eposta_ekli, _eposta_zincir, _eposta_html_yalniz, _eposta_turkce_konu):
        eml, meta = uretici(kok)
        ek_dosyalar = meta.pop("ekler_dosya", [])
        dil = meta.get("dil", "tr")
        belgeler.append({"ad": eml.name, "tur": "eml", "sayfa": None, "ipucu": meta["ipuclari"][0],
                         "ust": None, "dil": dil})
        for ek_meta in meta["ekler"]:
            belgeler.append({"ad": ek_meta["ad"], "tur": ek_meta["tur"], "sayfa": ek_meta["sayfa"],
                             "ipucu": ek_meta["ipucu"], "ust": eml.name, "dil": dil})
        for ek in ek_dosyalar:
            ek.unlink(missing_ok=True)  # ek yalnız e-postanın İÇİNDE kalsın
        meta["dosya"] = eml.name
        e_postalar.append(meta)

    anahtar = {"seed": seed, "klasor": KLASOR, "belgeler": belgeler, "e_postalar": e_postalar}
    if anahtar_yaz:
        (dst / ANAHTAR_DOSYASI).write_text(json.dumps(anahtar, ensure_ascii=False, indent=2), encoding="utf-8")
    return anahtar


# --------------------------------------------------------------------------- #
# 2.8 — Alt belge adları (tür + tarih + taraf + numara)
# --------------------------------------------------------------------------- #

# Her belgenin künyesinde tür başlığı, (varsa) numara, tarih, taraf(lar) ve konu satırı bulunur.
# Kural tabanlı ad "GG.AA.YYYY tarihli <tür>" olur; zengin ad taraf + tarih + numara + tür taşır.
_AD_BELGELERI: tuple[dict, ...] = (
    {
        "dosya": "nihai_fatura.pdf", "tur": "Fatura", "sayfa": 2,
        "baslik": "NİHAİ FATURA", "numara_etiketi": "Fatura No", "numara": "FT250101-07",
        "tarih_etiketi": "Düzenleme Tarihi", "tarih": "26.04.2026",
        "taraflar": ["Akdal Denizcilik", "Nordan Shipping"],
        "konu": "Nihai Fatura", "konu_satiri": "Nihai Fatura — navlun bedeli",
        "ipucu": "FT250101-07",
    },
    {
        # Numarasız belge: ad üretilirken "no'lu" bölümü HİÇ eklenmemeli
        "dosya": "kira_sozlesmesi.pdf", "tur": "Kira Sözleşmesi", "sayfa": 2,
        "baslik": "KİRA SÖZLEŞMESİ", "numara_etiketi": None, "numara": None,
        "tarih_etiketi": "Sözleşme Tarihi", "tarih": "01.03.2025",
        "taraflar": ["Emlak Vega", "Ayşe Yıldız"],
        "konu": "Kira Sözleşmesi", "konu_satiri": "Konut kira sözleşmesi",
        "ipucu": "Emlak Vega",
    },
    {
        "dosya": "vekaletname.pdf", "tur": "Vekaletname", "sayfa": 1,
        "baslik": "VEKALETNAME", "numara_etiketi": "Sayı", "numara": "2024/1234",
        "tarih_etiketi": "Düzenleme Tarihi", "tarih": "12.04.2024",
        "taraflar": ["Yıldız Hukuk Bürosu", "Mehmet Demir"],
        "konu": "Vekaletname", "konu_satiri": "Vekaletname — dava takibi yetkisi",
        "ipucu": "2024/1234",
    },
    {
        # Tek taraflı belge (banka dekontu): taraf sayısı 1
        "dosya": "havale_dekontu.pdf", "tur": "Dekont", "sayfa": 1,
        "baslik": "HAVALE DEKONTU", "numara_etiketi": "Dekont No", "numara": "DKN-2026-88",
        "tarih_etiketi": "İşlem Tarihi", "tarih": "03.02.2026",
        "taraflar": ["Ziraat Bankası"],
        "konu": "Havale Dekontu", "konu_satiri": "Havale dekontu — masraf karşılığı",
        "ipucu": "DKN-2026-88",
    },
)

# Ad üretiminde KABUL EDİLMEMESİ gereken model yanıtları (testler bunları doğrudan kullanır)
_AD_JENERIK_YANITLAR: tuple[dict, ...] = (
    {"taraflar": ["Belge"], "konu": "Metin"},
    {"taraflar": [], "konu": "Dosya"},
)
# Belge metninde GEÇMEYEN (uydurulmuş) taraf: grounding koruması tüm yanıtı atmalı
_AD_UYDURMA_YANIT: dict = {"taraflar": ["Ankara Ticaret Odası"], "konu": "navlun"}


def _ad_belgesi_sayfalari(belge: dict, tohum: int) -> list[list[str]]:
    """Künye sayfası (başlık, numara, tarih, taraflar, konu) + nötr gövde sayfaları."""
    kunye: list[str] = [belge["baslik"]]
    if belge["numara"]:
        kunye.append(f'{belge["numara_etiketi"]}: {belge["numara"]}')
    kunye.append(f'{belge["tarih_etiketi"]}: {belge["tarih"]}')
    kunye.extend(belge["taraflar"])
    kunye.append(belge["konu_satiri"])
    sayfalar = [kunye]
    for i in range(1, int(belge["sayfa"])):
        sayfalar.append(_govde(tohum + i, adet=4))
    return sayfalar


def uret_alt_belge_adlari(dst: Path, seed: int = 19, anahtar_yaz: bool = True) -> dict:
    """2.8 senaryosu: künyesi bilinen 4 belge (tür + tarih + taraf + numara) + cevap anahtarı.

    ``dst`` altında ``musteri_klasoru/`` (PDF'ler) ve ``dst/anahtar.json`` oluşturulur. Cevap anahtarı::

        {"seed": 19, "klasor": "musteri_klasoru",
         "belgeler": [{"ad": "nihai_fatura.pdf", "tur": "Fatura", "sayfa": 2, "ipucu": "FT250101-07",
                       "ust": None, "dil": "tr", "tarih": "26.04.2026", "numara": "FT250101-07",
                       "taraflar": ["Akdal Denizcilik", "Nordan Shipping"], "konu": "Nihai Fatura",
                       "kural_ad": "26.04.2026 tarihli Fatura"}, ...],
         "jenerik_yanitlar": [...], "uydurma_yanit": {...}}

    Çıktı tohumla deterministiktir (gövde cümleleri ``seed`` ile seçilir).
    """
    dst = Path(dst)
    kok = dst / KLASOR
    kok.mkdir(parents=True, exist_ok=True)
    random.Random(seed)   # tohum imzası: aynı tohum aynı gövde cümlelerini seçer

    belgeler: list[dict] = []
    for i, sablon in enumerate(_AD_BELGELERI):
        belge = dict(sablon)
        tohum = seed + i
        pdf = _yaz_sayfali_pdf(_ad_belgesi_sayfalari(belge, tohum=tohum), kok / belge["dosya"])
        belgeler.append({
            "ad": pdf.name, "tur": belge["tur"], "sayfa": int(belge["sayfa"]),
            "ipucu": belge["ipucu"], "ust": None, "dil": "tr",
            "tarih": belge["tarih"], "numara": belge["numara"],
            "taraflar": list(belge["taraflar"]), "konu": belge["konu"],
            "kural_ad": f'{belge["tarih"]} tarihli {belge["tur"]}',
        })

    anahtar = {
        "seed": seed, "klasor": KLASOR, "belgeler": belgeler,
        "jenerik_yanitlar": [dict(y) for y in _AD_JENERIK_YANITLAR],
        "uydurma_yanit": dict(_AD_UYDURMA_YANIT),
    }
    if anahtar_yaz:
        (dst / ANAHTAR_DOSYASI).write_text(json.dumps(anahtar, ensure_ascii=False, indent=2), encoding="utf-8")
    return anahtar


# --------------------------------------------------------------------------- #
# 2.2 + 2.9 — bozuk / şifreli / desteklenmeyen dosyalar ve birebir kopya
# --------------------------------------------------------------------------- #


def _bozuk_gecerli_pdf(kok: Path) -> Path:
    """Kontrol belgesi: bozuk dosyaların arasında SAĞLAM bir PDF (tarama devam etmeli)."""
    return write_text_pdf([
        "VEKALETNAME (yapay)",
        "Müvekkil Ayşe Yılmaz (yapay) tarafından Av. Deniz Kara'ya (yapay) verilmiştir.",
        "Vekâlet kapsamı: kira tespit davası ve fer'ileri.",
        "İş bu vekaletname yapay üretilmiştir; gerçek kişi/kurum yoktur.",
    ], kok / "gecerli_vekaletname.pdf")


def _bozuk_sifreli_pdf(kok: Path) -> Path:
    """Parola korumalı (şifreli) PDF — açılmamalı, çökme olmadan uyarı üretmeli."""
    import pymupdf

    out = kok / "sifreli_kira_sozlesmesi.pdf"
    with pymupdf.open() as d:
        page = d.new_page()
        page.insert_text((72, 90), "KIRA SOZLESMESI (yapay, sifreli ornek)", fontsize=13)
        page.insert_text((72, 122), "Bu belge parola korumalidir; metni okunmamalidir.", fontsize=11)
        d.save(str(out), encryption=pymupdf.PDF_ENCRYPT_AES_256,
               owner_pw="sahip-yapay", user_pw="1234")
    return out


def _bozuk_gecersiz_pdf(kok: Path) -> Path:
    """Yapısal olarak bozuk PDF: başlık dışında hiçbir geçerli nesne/xref yok (onarılamaz)."""
    out = kok / "bozuk_tarama.pdf"
    out.write_bytes(
        b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"
        + bytes(range(256)) * 6)   # nesne tanımı, xref ve %%EOF yok -> PyMuPDF onaramaz
    return out


def _bozuk_bos_dosya(kok: Path) -> Path:
    """0 baytlık (boş) dosya — yarım kalmış indirme benzetimi."""
    out = kok / "bos_beyan.pdf"
    out.write_bytes(b"")
    return out


def _bozuk_xlsx(kok: Path) -> Path:
    """Desteklenmeyen tür (Excel): gerçek xlsx yapısı, uygulama eke almamalı."""
    out = kok / "odeme_tablosu.xlsx"
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/'
                   'package/2006/content-types"><Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-'
                   'officedocument.spreadsheetml.sheet.main+xml"/></Types>')
        z.writestr("xl/workbook.xml",
                   '<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="http://schemas.openxmlformats.org/'
                   'spreadsheetml/2006/main"><sheets><sheet name="Odemeler" sheetId="1"/></sheets></workbook>')
    return out


def _bozuk_heic(kok: Path) -> Path:
    """Desteklenmeyen tür (iPhone HEIC/HEIF): uygulama eke almamalı."""
    out = kok / "telefon_fotografi.heic"
    out.write_bytes(b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic" + b"\x00" * 64
                    + b"yapay heic govdesi")
    return out


def _kopya_cift(kok: Path) -> dict:
    """2.9: birebir aynı içerik iki farklı adla (aynı dekont iki kez kaydedilmiş)."""
    import hashlib

    ilk = write_text_pdf([
        "DEKONT (yapay)",
        "Gönderen: Akdal Denizcilik (yapay) — Alıcı: Nordan Shipping (yapay)",
        "Tutar: 24.750,00 TL — Tarih: 15.01.2025 — Referans: DEK-2025-0148",
        "Açıklama: Ocak ayı kira ödemesi (yapay veri).",
    ], kok / "dekont_ocak.pdf")
    ikinci = kok / "dekont_ocak (1).pdf"
    ikinci.write_bytes(ilk.read_bytes())     # bayt bayt aynı -> aynı sha256
    sha = hashlib.sha256(ilk.read_bytes()).hexdigest()
    return {"adlar": [ilk.name, ikinci.name], "sha256": sha}


def uret_bozuk_kopya(dst: Path, seed: int = 23, anahtar_yaz: bool = True) -> dict:
    """Bozuk/şifreli/desteklenmeyen dosyalar ve birebir kopya.

    ``dst`` altında ``musteri_klasoru/`` ve ``dst/anahtar.json`` oluşturulur. Cevap anahtarı::

        {"seed": 23, "klasor": "musteri_klasoru",
         "belgeler": [{"ad": "sifreli_kira_sozlesmesi.pdf", "tur": "pdf", "beklenen": "hata",
                       "uyari": "parola"}, ...],
         "kopya_gruplari": [{"adlar": ["dekont_ocak.pdf", "dekont_ocak (1).pdf"], "sha256": "..."}]}

    ``beklenen`` değerleri: ``"okunur"`` (sağlam kontrol belgesi), ``"hata"`` (çökmeden uyarı), ``"atlanir"``
    (desteklenmeyen tür: indekse hiç girmez), ``"kopya"`` (birebir aynı içerik). Tohum yalnız imza içindir;
    içerik deterministiktir.
    """
    dst = Path(dst)
    kok = dst / KLASOR
    kok.mkdir(parents=True, exist_ok=True)
    random.Random(seed)   # tohum imzası (ileride gövde çeşitlendirilirse aynı tohum aynı çıktı)

    gecerli = _bozuk_gecerli_pdf(kok)
    sifreli = _bozuk_sifreli_pdf(kok)
    gecersiz = _bozuk_gecersiz_pdf(kok)
    bos = _bozuk_bos_dosya(kok)
    xlsx = _bozuk_xlsx(kok)
    heic = _bozuk_heic(kok)
    kopya = _kopya_cift(kok)

    belgeler = [
        {"ad": gecerli.name, "tur": "pdf", "beklenen": "okunur", "ipucu": "VEKALETNAME"},
        {"ad": sifreli.name, "tur": "pdf", "beklenen": "hata", "uyari": "parola"},
        {"ad": gecersiz.name, "tur": "pdf", "beklenen": "hata"},
        {"ad": bos.name, "tur": "pdf", "beklenen": "hata"},
        {"ad": xlsx.name, "tur": "other", "beklenen": "atlanir"},
        {"ad": heic.name, "tur": "other", "beklenen": "atlanir"},
        {"ad": kopya["adlar"][0], "tur": "pdf", "beklenen": "kopya", "kopya_grup": "dekont",
         "ipucu": "DEK-2025-0148"},
        {"ad": kopya["adlar"][1], "tur": "pdf", "beklenen": "kopya", "kopya_grup": "dekont",
         "ipucu": "DEK-2025-0148"},
    ]
    anahtar = {
        "seed": seed, "klasor": KLASOR, "belgeler": belgeler,
        "kopya_gruplari": [{"adlar": list(kopya["adlar"]), "sha256": kopya["sha256"]}],
    }
    if anahtar_yaz:
        (dst / ANAHTAR_DOSYASI).write_text(json.dumps(anahtar, ensure_ascii=False, indent=2), encoding="utf-8")
    return anahtar


# --------------------------------------------------------------------------- #
# 2.3a — Ters/yan taranmış (yalnız görüntü) sayfalar
# --------------------------------------------------------------------------- #

TERS_KLASOR = "ters_tarama_klasoru"
TERS_PDF_ADI = "ters_tarama.pdf"

# (saat yönünde döndürme açısı, o sayfada okunması beklenen sözcükler)
_TERS_SAYFALAR: tuple[tuple[int, tuple[str, ...]], ...] = (
    (90, ("TAPU", "DEVRİ", "SATIŞ", "NOTER", "ALICI")),
    (180, ("VEKALETNAME", "TEMİNAT", "KEFALET", "BORÇLU", "ALACAKLI")),
    (270, ("İHTARNAME", "TEMERRÜT", "FAİZ", "ÖDEME", "TAKSİT")),
)


def _ters_sayfa_metni(sayfa_no: int, kelimeler: tuple[str, ...]) -> list[str]:
    """Yapay sayfanın metni: başlık + beklenen sözcükler + kapanış (gerçek kişi/kurum yok)."""
    return [f"YAPAY BELGE {sayfa_no}", "", *kelimeler, "",
            "Bu sayfa yapay uretilmistir.", "Gercek kisi yoktur."]


def _dondur(img, aci: int):
    """Sayfayı saat yönünde ``aci`` derece döndürür (90/180/270); beyaz dolgu, içerik kırpılmaz."""
    return img.rotate((360 - aci) % 360, expand=True, fillcolor="white")


def _yalniz_gorsel_pdf(sayfalar: list[Path], hedef: Path) -> Path:
    """Her görseli AYRI sayfaya tam sayfa olarak gömen yalnız-görüntü PDF yazar (metin katmanı yok)."""
    import pymupdf

    belge = pymupdf.open()
    try:
        for yol in sayfalar:
            with pymupdf.open(str(yol)) as im:
                rect = im[0].rect
            sayfa = belge.new_page(width=rect.width, height=rect.height)
            sayfa.insert_image(sayfa.rect, filename=str(yol))
        belge.save(str(hedef))
    finally:
        belge.close()
    return hedef


def uret_ters_tarama(dst: Path, seed: int = 29, anahtar_yaz: bool = True) -> dict:
    """Ters/yan taranmış (yalnız görüntü) üç sayfa + cevap anahtarı.

    Her sayfa Pillow ile çizilen yapay metnin saat yönünde 90°, 180°, 270° döndürülmüş görüntüsüdür. Üretilenler:
    ``ters_sayfa1_90.png``, ``ters_sayfa2_180.png``, ``ters_sayfa3_270.png`` ve bu üç görseli tam sayfa olarak
    gömen tek bir yalnız-görüntü PDF (``ters_tarama.pdf``; metin katmanı YOK, kokte OCR gerekir). Cevap anahtarı::

        {"seed": 29, "klasor": "ters_tarama_klasoru",
         "belgeler": [{"ad": "ters_tarama.pdf", "tur": "pdf", "sayfa": 3}, ...],
         "sayfalar": [{"ad": "ters_tarama.pdf", "sayfa": 1, "aci": 90,
                       "beklenen_kelimeler": ["TAPU", "DEVRİ", "SATIŞ", "NOTER", "ALICI"]}, ...]}

    ``aci`` = sayfaya uygulanan SAAT YÖNÜNDEKİ döndürme (derece). ``sayfalar`` hem PDF sayfalarını hem PNG'leri
    kapsar. Tohum yalnız imza içindir; içerik deterministiktir, gerçek kişi/kurum adı yoktur.
    """
    dst = Path(dst)
    kok = dst / TERS_KLASOR
    kok.mkdir(parents=True, exist_ok=True)
    random.Random(seed)   # tohum imzası (içerik deterministik)

    pngler: list[Path] = []
    for i, (aci, kelimeler) in enumerate(_TERS_SAYFALAR, start=1):
        img = _dondur(_yazi_sayfasi(_ters_sayfa_metni(i, kelimeler), px=44), aci)
        yol = kok / f"ters_sayfa{i}_{aci}.png"
        img.save(yol)
        pngler.append(yol)

    pdf = _yalniz_gorsel_pdf(pngler, kok / TERS_PDF_ADI)

    belgeler: list[dict] = [{"ad": pdf.name, "tur": "pdf", "sayfa": len(_TERS_SAYFALAR)}]
    belgeler += [{"ad": p.name, "tur": "image", "sayfa": 1} for p in pngler]
    sayfalar: list[dict] = [
        {"ad": pdf.name, "sayfa": i, "aci": aci, "beklenen_kelimeler": list(kelimeler)}
        for i, (aci, kelimeler) in enumerate(_TERS_SAYFALAR, start=1)
    ]
    sayfalar += [
        {"ad": p.name, "sayfa": 1, "aci": aci, "beklenen_kelimeler": list(kelimeler)}
        for p, (aci, kelimeler) in zip(pngler, _TERS_SAYFALAR)
    ]

    anahtar = {"seed": seed, "klasor": TERS_KLASOR, "belgeler": belgeler, "sayfalar": sayfalar}
    if anahtar_yaz:
        (dst / ANAHTAR_DOSYASI).write_text(json.dumps(anahtar, ensure_ascii=False, indent=2), encoding="utf-8")
    return anahtar


# --------------------------------------------------------------------------- #
# 2.3b — Eğik (eğilmiş) taranmış sayfalar
# --------------------------------------------------------------------------- #

EGIK_KLASOR = "egik_tarama_klasoru"
EGIK_PDF_ADI = "egik_tarama.pdf"

# (eğiklik derecesi, ek döndürme, o sayfada okunması beklenen sözcükler)
_EGIK_SAYFALAR: tuple[tuple[float, int, tuple[str, ...]], ...] = (
    (3.0, 0, ("KİRA", "SÖZLEŞME", "KİRACI", "KİRAYA", "VEREN")),
    (5.0, 0, ("TAZMİNAT", "SORUMLULUK", "TEMERRÜT", "İHTAR", "TAHKİM")),
    (7.0, 0, ("FESİH", "BİLDİRİM", "GİZLİLİK", "TEMLİK", "DEVİR")),
    (4.0, 180, ("YÜRÜRLÜK", "PROTOKOL", "ÖDEME", "TARAFLAR", "İMZA")),
)


def _egik_sayfa_metni(sayfa_no: int, kelimeler: tuple[str, ...]) -> list[str]:
    """Yapay sayfanın metni: başlık + beklenen sözcükler + kapanış (gerçek kişi/kurum yok)."""
    return [f"YAPAY BELGE {sayfa_no}", "", *kelimeler, "",
            "Bu sayfa yapay uretilmistir.", "Gercek kisi yoktur."]


def _egiklestir(img, egiklik: float, dondurme: int = 0):
    """Sayfayı ``egiklik`` derece eğer (saat yönünün tersine), ardından ``dondurme`` derece döndürür.

    Her iki dönüşümde de tuval büyütülür (``expand=True``) ve boşluklar beyaz doldurulur; içerik kırpılmaz.
    """
    if egiklik:
        img = img.rotate(egiklik, expand=True, fillcolor="white")
    if dondurme:
        img = img.rotate(dondurme, expand=True, fillcolor="white")
    return img


def _egik_png_adi(sayfa_no: int, egiklik: float, dondurme: int) -> str:
    """Görüntü adı: ``egik_sayfa2_e5.png`` / birleşik durumda ``egik_sayfa4_180art_e4.png``."""
    eg = f"e{egiklik:g}".replace(".", "_")
    if dondurme:
        return f"egik_sayfa{sayfa_no}_{dondurme}art_{eg}.png"
    return f"egik_sayfa{sayfa_no}_{eg}.png"


def uret_egik_tarama(dst: Path, seed: int = 31, anahtar_yaz: bool = True) -> dict:
    """Eğik taranmış (yalnız görüntü) dört sayfa + cevap anahtarı.

    Her sayfa Pillow ile çizilen yapay metnin önce saat yönünün tersine eğikleştirilmiş (3°, 5°, 7°), son
    sayfa ise 180° döndürülüp ayrıca 4° eğikleştirilmiş (birleşik durum) görüntüsüdür. Üretilenler:
    ``egik_sayfa1_e3.png`` … ``egik_sayfa3_e7.png``, ``egik_sayfa4_180art_e4.png`` ve bu dört görseli tam
    sayfa olarak gömen tek bir yalnız-görüntü PDF (``egik_tarama.pdf``; metin katmanı YOK). Cevap anahtarı::

        {"seed": 31, "klasor": "egik_tarama_klasoru",
         "belgeler": [{"ad": "egik_tarama.pdf", "tur": "pdf", "sayfa": 4}, ...],
         "sayfalar": [{"ad": "egik_tarama.pdf", "sayfa": 1, "egiklik": 3.0, "dondurme": 0,
                       "beklenen_kelimeler": ["KİRA", "SÖZLEŞME", ...]}, ...]}

    ``egiklik`` = içeriğin saat yönünün tersine eğikliği (derece), ``dondurme`` = ek döndürme (0 veya 180).
    ``sayfalar`` hem PDF sayfalarını hem PNG'leri kapsar. Tohum yalnız imza içindir; içerik deterministiktir,
    gerçek kişi/kurum adı yoktur.
    """
    dst = Path(dst)
    kok = dst / EGIK_KLASOR
    kok.mkdir(parents=True, exist_ok=True)
    random.Random(seed)   # tohum imzası (içerik deterministik)

    pngler: list[Path] = []
    for i, (egiklik, dondurme, kelimeler) in enumerate(_EGIK_SAYFALAR, start=1):
        img = _egiklestir(_yazi_sayfasi(_egik_sayfa_metni(i, kelimeler), px=44), egiklik, dondurme)
        yol = kok / _egik_png_adi(i, egiklik, dondurme)
        img.save(yol)
        pngler.append(yol)

    pdf = _yalniz_gorsel_pdf(pngler, kok / EGIK_PDF_ADI)

    belgeler: list[dict] = [{"ad": pdf.name, "tur": "pdf", "sayfa": len(_EGIK_SAYFALAR)}]
    belgeler += [{"ad": p.name, "tur": "image", "sayfa": 1} for p in pngler]
    sayfalar: list[dict] = [
        {"ad": pdf.name, "sayfa": i, "egiklik": egiklik, "dondurme": dondurme,
         "beklenen_kelimeler": list(kelimeler)}
        for i, (egiklik, dondurme, kelimeler) in enumerate(_EGIK_SAYFALAR, start=1)
    ]
    sayfalar += [
        {"ad": p.name, "sayfa": 1, "egiklik": egiklik, "dondurme": dondurme,
         "beklenen_kelimeler": list(kelimeler)}
        for p, (egiklik, dondurme, kelimeler) in zip(pngler, _EGIK_SAYFALAR)
    ]

    anahtar = {"seed": seed, "klasor": EGIK_KLASOR, "belgeler": belgeler, "sayfalar": sayfalar}
    if anahtar_yaz:
        (dst / ANAHTAR_DOSYASI).write_text(json.dumps(anahtar, ensure_ascii=False, indent=2), encoding="utf-8")
    return anahtar
