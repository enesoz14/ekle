"""SIRA3 testleri için ortak yapay dava kurulumu (alt çizgili ad: pytest toplamaz).

Gerçek müvekkil verisi kullanılmaz; dilekçe ve belgeler kodla üretilir
(`scripts/sentetik/dilekce.py`). Ollama/Tesseract gerekmez (`use_llm=False, ocr=False`).
"""

from __future__ import annotations

from pathlib import Path

import pymupdf

from scripts.sentetik import dilekce as dk

# 3 eke atıf yapan yapay dilekçe (delil tablosu YOK: tablo sorusu tetiklensin)
DILEKCE_PARAGRAFLARI = [
    "17. ASİYE TİCARET MAHKEMESİ'NE",
    "DAVACI : ÖRNEK KİMYA SAN. VE TİC. LTD. ŞTİ.",
    "DAVALI : ÖRNEK LOJİSTİK A.Ş.",
    "KONU : Beyanlarımızın sunumudur.",
    "AÇIKLAMALAR",
    "Taraflar arasındaki kira sözleşmesi EK-1 ile sunulmuştur.",
    "Ödemeye ilişkin banka dekontu EK-2 ile sunulmuştur.",
    "Teslimi gösteren irsaliye EK-3 ile sunulmuştur.",
    "SONUÇ VE İSTEM : Davanın kabulüne karar verilmesini saygıyla talep ederiz.",
    "Davacı Vekili Av. Örnek Avukat",
]

# Klasördeki yapay belgeler: (dosya adı, ilk satırlar)
BELGELER: list[tuple[str, list[str]]] = [
    ("kira_sozlesmesi.pdf", ["KIRA SOZLESMESI", "Taraflar asagidaki hususlarda anlasmistir.",
                             "Kira bedeli aylik 1.000,00 TL'dir."]),
    ("banka_dekontu.pdf", ["BANKA DEKONTU", "Tutar: 1.000,00 TL", "Tarih: 05.06.2026"]),
    ("irsaliye.pdf", ["IRSALIYE", "Teslim edilen: 10 koli", "Tarih: 12.06.2026"]),
    ("fatura.pdf", ["FATURA", "Fatura No: FTR-2026-001", "Tutar: 12.000,00 TL"]),
]


def belge_pdf(dst: Path, satirlar: list[str]) -> Path:
    """Tek sayfalık, verilen satırları taşıyan yapay PDF üretir."""
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    with pymupdf.open() as belge:
        sayfa = belge.new_page()
        y = 72
        for satir in satirlar:
            sayfa.insert_text((72, y), satir)
            y += 16
        belge.save(dst)
    return dst


def dilekce_yaz(kok: Path) -> Path:
    """Yapay dilekçe (.docx) dosyasını `kok` altına yazar."""
    return dk.write_docx(DILEKCE_PARAGRAFLARI, Path(kok) / "dilekce.docx")


def klasor_yaz(kok: Path) -> Path:
    """4 yapay belgeli müvekkil klasörünü `kok/gelen` altına kurar."""
    klasor = Path(kok) / "gelen"
    klasor.mkdir(parents=True, exist_ok=True)
    for ad, satirlar in BELGELER:
        belge_pdf(klasor / ad, satirlar)
    return klasor


def dava_kur(kok: Path) -> tuple[Path, Path]:
    """Yapay dilekçe + müvekkil klasörü kurar; (dilekçe, klasör) döner."""
    return dilekce_yaz(kok), klasor_yaz(kok)


def oturum_kur(kok: Path, use_llm: bool = False, ocr: bool = False,
               threshold: float = 60.0, analiz: bool = True):
    """`CaseSession` kurup davayı açar (isteğe bağlı olarak analiz eder)."""
    from src.session import CaseSession

    dilekce, klasor = dava_kur(kok)
    oturum = CaseSession(use_llm=use_llm, ocr=ocr, threshold=threshold)
    oturum.open_case(dilekce, klasor, Path(kok) / "cikti")
    if analiz:
        oturum.analyze()
    return oturum
