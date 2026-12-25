"""Yapay belge üretici: fatura, sözleşme, sertifika, şartname, e-posta, teklif, konişmento, liste.

Her üretici ``list[str]`` (satırlar; boş satır = paragraf boşluğu) döndürür; ``write_doc`` bunu metinli PDF'e, isteğe
bağlı olarak taranmış PDF'e çevirir. Alanlar (tarih, tutar, taraf, numara) çağıran tarafından verilir; böylece belge
içeriği dilekçedeki ek tanımıyla (tarih, tutar, tür, taraflar) uyumlu kurulabilir ve cevap anahtarı üretimle yazılır.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.sentetik.dilekce import font_file, write_scanned_pdf, write_text_pdf  # noqa: E402

STOPS = [64, 135, 300, 400, 480]


def render_pages(pages: list[list[str]], dst: Path) -> Path:
    """Her sayfa = satır listesi. '#' ile başlayan satır büyük başlık; '\\t' sütun ayırır (STOPS)."""
    ff = font_file()
    doc = pymupdf.open()
    for lines in pages:
        pg = doc.new_page(width=595.2, height=841.7)
        pg.insert_font(fontname="F0", fontfile=ff)
        y = 70.0
        for ln in lines:
            size = 11.0
            if ln.startswith("#"):
                ln, size = ln[1:], 15.0
            if "\t" in ln:
                for i, cell in enumerate(ln.split("\t")):
                    pg.insert_text((STOPS[min(i, len(STOPS) - 1)] if i else 64, y), cell, fontname="F0", fontsize=size)
            elif ln:
                pg.insert_text((64, y), ln, fontname="F0", fontsize=size)
            y += size * 1.45
    doc.save(str(dst), garbage=3, deflate=True)
    doc.close()
    return dst


def fatura(no: str, tarih: str, satici: str, alici: str, kalem: str, miktar: str, birim_fiyat: str, tutar: str,
           para: str = "USD") -> list[str]:
    return [f"{satici}", "e-FATURA", "", f"SAYIN: {alici}", f"Fatura No: {no}", f"Fatura Tarihi: {tarih}", "",
            f"Malzeme/Hizmet Açıklaması: {kalem}", f"Miktar: {miktar}", f"Birim Fiyat: {birim_fiyat} {para}",
            f"Malzeme/Hizmet Toplam Tutarı: {tutar} {para}", f"Ödenecek Tutar: {tutar} {para}", "",
            "İş bu faturadaki bedel mal teslimi bedeli olup nakliye şirketimize aittir."]


def irsaliye(no: str, tarih: str, gonderen: str, alici: str, plaka: str, miktar: str) -> list[str]:
    return [f"{gonderen}", "SEVK İRSALİYESİ", "", f"İrsaliye No: {no}", f"İrsaliye Tarihi: {tarih}",
            f"Alıcı: {alici}", f"Araç Plakası: {plaka}", f"Mal: UN1824 KOSTİK SODA, 8, PGII", f"Miktar: {miktar}"]


def sozlesme(no: str, tarih: str, satici: str, alici: str, konu: str, miktar: str) -> list[str]:
    return ["CFR SATIŞ SÖZLEŞMESİ", f"NUMARA {no}", f"Tarih: {tarih}", "",
            f"SATICI: {satici}", f"ALICI: {alici}", "",
            f"Madde 1 - Konu: {konu}", f"Madde 2 - Miktar: {miktar}",
            "Madde 3 - Kalite: Berrak, kostik soda, konsantrasyon %48-52, NTU değeri 20'den küçük.",
            "Madde 4 - Ödeme: Akreditif ile görüldüğünde ödenir.",
            "Madde 5 - Uyuşmazlık: İşbu sözleşmeden doğan uyuşmazlıklar İstanbul mahkemelerinde çözülür.", "",
            "Satıcı kaşe/imza          Alıcı kaşe/imza"]


def sertifika(no: str, tarih: str, kurum: str, urun: str, liman: str, gorunum: str, dil: str = "tr") -> list[str]:
    if dil == "en":
        return [kurum, "CERTIFICATE OF QUALITY", f"No: {no}", f"Date: {tarih}", f"Product: {urun} IN BULK",
                f"Port of loading: {liman}", "RESULT OF ANALYSIS:", f"Appearance: {gorunum}",
                "Caustic soda content (NaOH): 50.2 %", "Iron (Fe): 8 ppm",
                "The issuance of this certificate does not exonerate buyers or sellers from their obligations."]
    return [kurum, "KALİTE BELGESİ (TERCÜME)", f"No: {no}", f"Tarih: {tarih}", f"Ürün: {urun}",
            f"Yükleme Limanı: {liman}", "ANALİZ SONUCU:", f"Dış görünüş: {gorunum}",
            "Kostik soda içeriği (NaOH): % 50,2", "Demir (Fe): 8 ppm"]


def sartname(firma: str, tarih: str, urun: str = "KOSTİK SODA", sartlar: str = "BERRAK TORTUSUZ") -> list[str]:
    return [f"{firma}", f"{urun} SATINALMA TEKNİK ŞARTNAMESİ", f"Yayın Tarihi: {tarih}", "",
            "MADDE 1 - KONU: Üretim ihtiyacı için kostik soda satın alınması.", "MADDE 2 - ÖZELLİKLER:",
            f"Görünüş: {sartlar}", "Konsantrasyon: min. %48", "Demir (Fe): en çok 20 ppm",
            "Yoğunluk (20 C): 1,527 ± 0,004", "Kül: en çok %0,15"]


def eposta(tarih: str, gonderen: str, alici: str, konu: str, govde: str) -> list[str]:
    return [f"Kimden: {gonderen}", f"Gönderme Tarihi: {tarih}", f"Kime: {alici}", f"Konu: {konu}", "",
            "Sayın İlgililer,", govde, "", "Saygılarımızla,"]


def teklif(tarih: str, firma: str, usd_ton: str, miktar: str = "22.000 ton") -> list[str]:
    return [firma, "REVİZE TEKLİF", f"Tarih: {tarih}", "",
            f"Defolu {miktar} civarı kostik soda için {usd_ton} USD/ton bedelle satın almak istiyoruz.",
            "Bedelin 5 iş günü içinde ödenmesi ve malın 30 gün içinde boşaltılması şartıyla."]


def konismento(no: str, tarih: str, gemi: str, yuk: str) -> list[str]:
    return ["BILL OF LADING / KONİŞMENTO", f"B/L No: {no}", f"Tarih: {tarih}", f"Gemi: {gemi}",
            f"Yük: {yuk}", "Yükleme limanı: NINGBO, ÇİN", "Tahliye limanı: BANDIRMA, TÜRKİYE",
            "Clean on board / Temiz yüklendi"]


def liste(baslik: str, satirlar: list[str]) -> list[str]:
    return [baslik, ""] + satirlar


def write_doc(lines: list[str], dst: Path, tarama: bool = True, seed: int = 1, skew: float | None = None) -> Path:
    """Satırları PDF'e yazar. tarama=True: görüntü (metin katmanı yok) + 2-5° eğiklik + gürültü, 150 dpi."""
    kw = dict(header=None, footer="")
    if tarama:
        return write_scanned_pdf(lines, dst, seed=seed, skew=skew, **kw)
    return write_text_pdf(lines, dst, **kw)
