"""Yapay dilekçe üretici: paragraf listesinden metinli PDF, taranmış PDF, .docx ve .udf dilekçe üretir.

* ``write_text_pdf``: üst bilgi (kurum başlığı), alt bilgi (sayfa numarası), isteğe bağlı satır sonu tirelemesi.
* ``write_scanned_pdf``: aynısı + tarama efekti (tarama.py) — metin katmanı yok, OCR gerekir.
* ``write_docx`` / ``write_udf``: aynı paragraflardan Word / UYAP dilekçesi.
* ``OCR_NOISE``: "Ek-1" etiketlerini OCR hatalı biçimlere ("Ek-l", "EK-I", "Ek - 1", "Ek—1") çeviren yardımcı.

Kullanım (kitaplık): ``sys.path`` başına proje kökünü ekleyip ``from scripts.sentetik.dilekce import ...``.
"""
from __future__ import annotations

import re
import sys
import zipfile
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

FONT_CANDIDATES = [r"C:\Windows\Fonts\times.ttf", r"C:\Windows\Fonts\arial.ttf",
                   "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                   "/System/Library/Fonts/Supplemental/Times New Roman.ttf",
                   "/System/Library/Fonts/Supplemental/Arial.ttf"]


def font_file() -> str | None:
    """Türkçe karakterleri (ş ğ İ ı) çizebilen bir yazı tipi dosyası; yoksa None."""
    for f in FONT_CANDIDATES:
        if Path(f).exists():
            return f
    return None


_EK_WORD = re.compile(r"^\(?[Ee][Kk]-?\d")


def _wrap(text: str, font: pymupdf.Font, size: float, width: float, hyphenate: bool) -> list[str]:
    words = text.split()
    lines: list[str] = []
    cur = ""
    for w in words:
        trial = f"{cur} {w}".strip()
        if font.text_length(trial, fontsize=size) <= width:
            cur = trial
            continue
        if hyphenate and len(w) >= 9 and not _EK_WORD.match(w):
            # sığan en uzun öneki bul, tire ile böl
            k = len(w) - 2
            while k > 3 and font.text_length(f"{cur} {w[:k]}-".strip(), fontsize=size) > width:
                k -= 1
            if k > 3 and w[k - 1].isalpha() and w[k].isalpha():
                lines.append(f"{cur} {w[:k]}-".strip())
                cur = w[k:]
                continue
        if cur:
            lines.append(cur)
        cur = w
    if cur:
        lines.append(cur)
    return lines


def write_text_pdf(paras: list[str], dst: Path, header: str | None = "ÖRNEK AVUKATLIK BÜROSU",
                   footer: str = "Sayfa {n} / {total}", hyphenate: bool = False, fontsize: float = 11.5,
                   page_size: tuple[float, float] = (595.2, 841.7)) -> Path:
    """Paragrafları sayfalara döker. ``header``/``footer`` her sayfada tekrarlanır (sayfa numarası içerir)."""
    ff = font_file()
    if ff is None:
        raise RuntimeError("Türkçe karakterli yazı tipi bulunamadı")
    font = pymupdf.Font(fontfile=ff)
    W, H = page_size
    left, right, top, bottom = 64, 64, 90, 80
    width = W - left - right
    lh = fontsize * 1.35
    pages: list[list[tuple[str, float]]] = [[]]
    y = top
    for p in paras:
        lines = _wrap(p, font, fontsize, width, hyphenate) if p.strip() else [""]
        for ln in lines + [""]:
            if y + lh > H - bottom:
                pages.append([])
                y = top
            pages[-1].append((ln, y))
            y += lh
    doc = pymupdf.open()
    total = len(pages)
    for i, lines in enumerate(pages, 1):
        page = doc.new_page(width=W, height=H)
        page.insert_font(fontname="F0", fontfile=ff)
        if header:
            page.insert_text((left, 45), header, fontname="F0", fontsize=10)
            page.draw_line((left, 52), (W - right, 52), width=0.5)
        for ln, yy in lines:
            if ln:
                page.insert_text((left, yy + fontsize), ln, fontname="F0", fontsize=fontsize)
        if footer:
            page.insert_text((W / 2 - 30, H - 40), footer.format(n=i, total=total), fontname="F0", fontsize=9)
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(dst), garbage=3, deflate=True)
    doc.close()
    return Path(dst)


def write_scanned_pdf(paras: list[str], dst: Path, seed: int = 1, skew: float | None = None, **kw) -> Path:
    """Taranmış görünümlü (görüntü) PDF dilekçe: önce metinli PDF, sonra tarama efekti."""
    from scripts.sentetik.tarama import scan_pdf

    tmp = Path(dst).with_suffix(".tmp.pdf")
    write_text_pdf(paras, tmp, **kw)
    try:
        return scan_pdf(tmp, dst, seed=seed, skew=skew)
    finally:
        tmp.unlink(missing_ok=True)


def write_docx(paras: list[str], dst: Path) -> Path:
    from docx import Document

    doc = Document()
    for p in paras:
        doc.add_paragraph(p)
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(dst))
    return Path(dst)


def write_udf(paras: list[str], dst: Path) -> Path:
    """UYAP .udf (ZIP içinde content.xml: CDATA metin + paragraf aralıkları)."""
    text = "\n".join(paras)
    elems, pos = [], 0
    for p in paras:
        elems.append(f'<paragraph Alignment="0"><content startOffset="{pos}" length="{len(p)}" /></paragraph>')
        pos += len(p) + 1
    xml = ('<?xml version="1.0" encoding="UTF-8" ?>\n<template format_id="1.8" >\n'
           f"<content><![CDATA[{text}]]></content><properties><pageFormat mediaSizeName=\"1\" /></properties>"
           f'<elements resolver="hvl-default">{"".join(elems)}</elements></template>')
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("content.xml", xml.encode("utf-8"))
    return Path(dst)


def write_empty_udf(dst: Path, with_signature: bool = True) -> Path:
    """İçi boş / imzalı kabuk UDF: yalnızca 'UYAP ortamına aktarılamadığından ekte sunulmuştur'."""
    text = ("\n\n\t06.10.2024\n\nİSTANBUL\n17. ASLİYE TİCARET MAHKEMESİ\nSAYIN BAŞKANLIĞI'NA\n\nDosya No: 2022/314 E.\n\n"
            "Beyan dilekçemiz ve ekleri UYAP ortamına aktarılamadığından işbu dilekçe ekinde Sayın Mahkemenin "
            "dikkatine sunulmuştur.\n\nSaygılarımızla,\nDavacı\nVekili\n\nAv. Ali Veli\n")
    xml = ('<?xml version="1.0" encoding="UTF-8" ?>\n<template format_id="1.8" >\n'
           f"<content><![CDATA[{text}]]></content><properties /></template>")
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("content.xml", xml.encode("utf-8"))
        if with_signature:
            z.writestr("sign.sgn", b"0\x82\x08\xe4\x06\t*\x86H\x86\xf7\r\x01\x07\x02")
    return Path(dst)


# --- OCR hatası benzetimi (yalnız ek etiketlerinde) ---------------------------------------------------------

_TAG = re.compile(r"\b(EK|Ek)-(\d{1,2})\b")


def ocr_noise(text: str, style: str = "l") -> str:
    """Ek etiketlerini OCR hatalı biçime çevirir. style: 'l' (Ek-1 -> Ek-l), 'I' (EK-I), 'pipe' (EK-|),
    'space' (Ek - 1), 'emdash' (Ek—1). Yalnız 1 numarası l/I/| olur; diğer numaralar yalnız boşluk/tire biçimini alır."""

    def sub(m: re.Match) -> str:
        head, num = m.group(1), m.group(2)
        if style in ("l", "I", "pipe") and num == "1":
            return f"{head}-{ {'l': 'l', 'I': 'I', 'pipe': '|'}[style] }"
        if style == "space":
            return f"{head} - {num}"
        if style == "emdash":
            return f"{head}—{num}"
        return m.group(0)

    return _TAG.sub(sub, text)
