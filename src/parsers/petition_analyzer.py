"""Dilekçe okuma (.docx/.pdf/.udf; K11: .doc/.rtf/.odt), ek atıflarının regex+LLM hibrit çıkarımı, tutarlılık denetimi
ve okuma sırasına göre yeniden numaralandırma önerisi.

Tasarım notları (docx_updater ile sözleşme):
    * ``PetitionAnalysis.annexes`` her BELGE için bir ``PetitionAnnex`` içerir. Aynı numara iki farklı
      belgeye verilmişse (mükerrer) aynı ``annex_number`` ile iki ayrı annex bulunur.
    * Numarasız (doğal dil) atıf yalnızca delil listesiyle eşleşirse listedeki sıra numarasını,
      eşleşmezse boş bir sonraki numarayı geçici ``annex_number`` olarak alır.
    * ``AnnexReference`` ofsetleri paragraf metnine (normalize edilmiş) göredir:
        - INLINE_TAG: tek ``(EK-1)`` için parantezler dahil; çoklu atıflarda ("EK-1, EK-2", "EK-1 ila EK-3")
          her numara kendi belirteciyle ayrı referans. Aralığın ortadaki numaraları sıfır uzunluklu
          (char_start == char_end, raw_text == "") referanstır; güncelleyici bunları yok sayar.
        - EVIDENCE_LIST: raw_text yalnızca madde numarasının rakamlarıdır ("3").
        - NATURAL_LANGUAGE: ifade ("ekinde sunulan ... banka dekontundan"); annex_number None.
    * ``NumberingFix.affected_references`` içindeki her referans, ASIL referansın kopyasıdır ve
      ``annex_number`` alanı YENİ numarayı taşır (konum = paragraph_index/char_start/char_end).
      Böylece mükerrer numaralar belirsizlik yaratmadan referans bazında eşlenir. ``mapping`` eski->yeni
      özetidir; mükerrer eski numaralarda değişen eşleme tercih edilir.
"""

from __future__ import annotations

import logging
import re
import unicodedata
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Iterable, Optional

from src.ai_local import ollama_client
from src import gunluk_maske
from src.gunluk_maske import gizli_hata
from src.parsers import etiket_aileleri as _etk
from src.models.schemas import (
    DELIL_EK_AYRI,
    DELIL_EK_TEK,
    DEVAM_HAYIR,
    NUMBERING_ISSUE_TYPES,
    AnnexReference,
    ConsistencyIssue,
    ConsistencyIssueType,
    ExtractionMethod,
    FileType,
    NumberingFix,
    PetitionAnalysis,
    PetitionAnnex,
    ReferenceKind,
)

log = logging.getLogger(__name__)

# K4: paragraf dizini düzeni. 1 = yalnız doc.paragraphs (eski), 2 = mantıksal paragraflar (docx_paragraphs.py).
PARAGRAPH_MAP_VERSION = 2

# --------------------------------------------------------------------------- #
# Türkçe / metin yardımcıları
# --------------------------------------------------------------------------- #


def tr_lower(s: str) -> str:
    return s.replace("İ", "i").replace("I", "ı").lower()


def tr_upper(s: str) -> str:
    return s.replace("i", "İ").replace("ı", "I").upper()


def _fold(s: str) -> str:
    """Karşılaştırma için: Türkçe küçük harf + ı->i (uzunluk korunur)."""
    return tr_lower(s).replace("ı", "i")


_CHAR_FIX = str.maketrans({"\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2212": "-",
                           "\ufd3e": "(", "\ufd3f": ")"})


def normalize_text(s: str) -> str:
    """NBSP vb. -> bo\u015fluk; yaz\u0131 tipi e\u015fleme hatas\u0131ndan gelen tire/parantez varyantlar\u0131 -> ASCII; NFC."""
    for ch in ("\u00a0", "\u202f", "\u2007", "\u2009"):
        s = s.replace(ch, " ")
    return unicodedata.normalize("NFC", s.translate(_CHAR_FIX))


# --------------------------------------------------------------------------- #
# Dosya okuma
# --------------------------------------------------------------------------- #


_W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
# w:txbxContent: metin kutusunun paragrafları ayrı MANTIKSAL paragraftır (docx_paragraphs); host paragrafa karışmaz
# (eskiden Choice + Fallback kopyası host paragrafın metnine iki kez ekleniyordu).
_HIDDEN_PARENTS = {_W_NS + "del", _W_NS + "moveFrom", _W_NS + "txbxContent"}


def visible_runs(par) -> list:
    """Paragrafın, Word'de 'Tüm Değişiklikleri Kabul Et' sonrasında görünecek run'ları.

    python-docx ``paragraph.runs`` izlenen eklemelerin (w:ins), alanların (w:fldSimple) ve köprülerin içindeki
    run'ları atlar; avukat taslaklarında ek numaraları sık sık bu run'larda durur. Silinenler (w:del) dahil edilmez.
    """
    from docx.text.run import Run

    out = []
    for r in par._p.iter(_W_NS + "r"):
        anc = r.getparent()
        hidden = False
        while anc is not None and anc is not par._p:
            if anc.tag in _HIDDEN_PARENTS:
                hidden = True
                break
            anc = anc.getparent()
        if not hidden:
            out.append(Run(r, par))
    return out


def paragraph_text(par) -> str:
    return "".join(r.text for r in visible_runs(par))


def _cell_text(cell) -> str:
    return normalize_text("\n".join(paragraph_text(p) for p in cell.paragraphs)).strip()


def _is_evidence_header(cells: list[str]) -> bool:
    """'Ek No | Belge Niteliği | İspat Konusu', 'Sıra No. | Ne Olduğu | Neyi Kanıtladığı', 'Delil No | …'"""
    if len(cells) < 2:
        return False
    head = " | ".join(_fold(c) for c in cells)
    # numara sütunu ilk sütun olmak zorunda değil ("Belge Niteliği | Ek No | İspat Konusu")
    numbered = any(re.search(r"\b(?:ek|sira|delil)\s*no\b|ek numara|^sira\b|^no\b", _fold(c).strip()) for c in cells)
    described = any(k in head for k in ("belge", "ispat", "nitelik", "ne oldu", "kanit", "delil", "açıklama",
                                         "aciklama"))
    return numbered and described


def _row_cells(row) -> list:
    """Satırın benzersiz hücreleri (yatay birleşik hücre python-docx'te tekrarlanır; bir kez sayılır)."""
    out, seen = [], set()
    for c in row.cells:
        if id(c._tc) in seen:
            continue
        seen.add(id(c._tc))
        out.append(c)
    return out


def _header_row(t) -> Optional[int]:
    """Başlık satırı ilk iki satırdan biri olabilir (üstte "DELİL LİSTESİ" gibi birleşik başlık satırı)."""
    for i, row in enumerate(t.rows[:2]):
        if _is_evidence_header([_cell_text(c) for c in _row_cells(row)]):
            return i
    return None


def _column_roles(header: list[str]) -> tuple[int, int, Optional[int]]:
    """(numara, belge niteliği, ispat konusu) sütunları başlık sözcüklerinden: sıra farklı olabilir
    ('Belge | Ek No | İspat Konusu')."""
    f = [_fold(h) for h in header]
    num = next((i for i, h in enumerate(f) if re.search(r"\b(?:ek|sira|delil)\s*no|\bno\b|numara|^sira", h)), 0)
    subj = next((i for i, h in enumerate(f) if i != num and re.search(r"ispat|kanit|neyi|konusu|amac", h)), None)
    title = next((i for i, h in enumerate(f) if i not in (num, subj)
                  and re.search(r"nitelik|ne oldu|belge|aciklama|açıklama|delil|adi|ad[ıi]", h)), None)
    if title is None:
        title = next((i for i in range(len(f)) if i not in (num, subj)), min(1, len(f) - 1))
    return num, title, subj


def docx_has_evidence_table(doc) -> bool:
    """python-docx Document içinde 'Ek No | Belge Niteliği | İspat Konusu' (veya benzeri) başlıklı tablo var mı."""
    return any(t.rows and _header_row(t) is not None for t in doc.tables)


def docx_table_items(doc) -> list[tuple[int, str, str]]:
    """Dilekçedeki ek tablosunun satırları: (ek no, belge niteliği, ispat konusu). Boş satırlar atlanır.
    Sütun sırası başlıktan okunur; birleşik hücreler bir kez sayılır; başlık ilk iki satırdan birinde olabilir."""
    out: list[tuple[int, str, str]] = []
    for t in doc.tables:
        h = _header_row(t) if t.rows else None
        if h is None:
            continue
        num_c, title_c, subj_c = _column_roles([_cell_text(c) for c in _row_cells(t.rows[h])])
        auto = 0  # Word otomatik liste numaralandırması (hücre metni boş, numara "1." biçiminde çiziliyor)
        for row in t.rows[h + 1:]:
            cells_x = _row_cells(row)
            cells = [_cell_text(c) for c in cells_x]
            if len(cells) < 2 or max(num_c, title_c) >= len(cells):
                continue
            has_auto = cells_x[num_c]._tc.find(".//" + _W_NS + "numPr") is not None
            if has_auto:
                auto += 1
            m = re.search(r"\d{1,3}", cells[num_c])
            title = re.sub(r"\s+", " ", cells[title_c]).strip()
            number = int(m.group()) if m else (auto if has_auto else None)
            subj = re.sub(r"\s+", " ", cells[subj_c]).strip() if subj_c is not None and subj_c < len(cells) else ""
            if number and title:
                out.append((number, title, subj))
    return out


def _text_has_evidence_table(text: str) -> bool:
    f = _fold(text)
    return "hukuki deliller ve ekler tablosu" in f or ("ek no" in f and "belge niteli" in f and "ispat konusu" in f)


def _read_docx(path: Path) -> tuple[list[str], bool]:
    from docx import Document

    from src.parsers.docx_paragraphs import paragraph_texts

    doc = Document(str(path))
    paras = paragraph_texts(doc)       # K4: gövde + tablo + sdt + dipnot + metin kutusu (belge sırasıyla)
    return paras, docx_has_evidence_table(doc)


_PARA_BREAK_END = (".", ":", ";", "!", "?")
# satır başındaki tarih (12.06.2023) hiçbir zaman madde numarası değildir
_TARIH_BASI = r"\d{1,2}\s*[./\-]\s*\d{1,2}\s*[./\-]\s*(?:19|20)\d{2}(?!\d)"
# rakamlı işaret: "1-", "1.", "1)", "1-)", "1.)", "1.-", "1-.", "1 -)", "(1)", "[1]", "1°", "1/", "1:"
_NUM_ISARET = (r"(?!" + _TARIH_BASI + r")(?:\(\s*(?P<p>\d{1,3})\s*\)(?:\s*[-.:–—](?!\d))?|\[\s*(?P<k>\d{1,3})\s*\](?:\s*[-.:–—](?!\d))?"
               r"|(?P<n>\d{1,3})\s*(?:°|/(?!\d)|\.(?!\d)|[-–—):])(?:\s*[-–—.)](?!\d))?)")
# harf / roma işareti: "a)", "a-", "A.", "i.", "II-", "(a)"
_HARF_ISARET = r"\(?(?:[ivx]{2,5}|[IVX]{2,5}|[a-zçğışöüA-ZÇĞİÖŞÜ])\s*(?:\)|\]|\.(?=\s)|-(?=\s))(?:\s*[-)](?=\s))?"
_LINE_STARTS_NEW = re.compile(
    r"^\s*(?:" + _NUM_ISARET + r"|[•·▪◦\-–*]\s|(?:EK|Ek|DELİL|Delil)\s*[-–./]?\s*\d)")


_TEKIL_SATIR_RE = re.compile(r"^(?:E\s*K\s*İ|Eki|E\s*K)\s*:\s*$")   # "EKİ :" satırı imza satırına yapışmasın


def _lines_to_paragraphs(lines: list[str]) -> list[str]:
    """PDF satırlarını paragraflara birleştirir (kıvrılan satırlar birleşir)."""
    out: list[str] = []
    cur = ""
    for raw in lines:
        line = raw.strip()
        if not line:
            if cur:
                out.append(cur)
                cur = ""
            continue
        heading = _parse_heading(line) is not None
        cur_h = _parse_heading(cur) if cur else None
        if cur and (_LINE_STARTS_NEW.match(line) or heading or _TEKIL_SATIR_RE.match(line) or cur.rstrip().endswith(_PARA_BREAK_END)
                    or (cur_h is not None and not cur_h.rest)):
            out.append(cur)
            cur = line
        else:
            cur = f"{cur} {line}".strip() if cur else line
    if cur:
        out.append(cur)
    return out


PDF_OCR_MIN_CHARS = 40   # sayfada bundan az metin varsa metin katmanı yok sayılır, sayfa OCR'lanır

# --- OCR / PDF okuma yardımcıları (yalnız okuma katmanı; ek atfı tarama mantığına dokunmaz) ---

_LETTER = "A-Za-zÇĞİÖŞÜçğıöşü"
# Ek etiketi bağlamında OCR'ın 1 yerine okuduğu karakterler: l, I, |, !, ı (ör. "Ek-l", "EK-I", "EK-|", "Ek-l1")
_OCR_LABEL_RE = re.compile(
    rf"(?<![{_LETTER}0-9])(EK|Ek|ek)(\s*[-–—]?\s*)([0-9lI|!ı]{{1,3}})(?![{_LETTER}0-9])")
# "Bkz.- 3" / "Bkz.–3": Ek sözcüğü unutulmuş atıf; "Bkz." ile tire arasına boşluk konur (tarama deseni boşluk bekler)
_BKZ_DASH_RE = re.compile(r"(?i)\b(bkz)\.\s*([-–—])\s*(?=\d)")
# "…dilekçeye 005 olarak sunulmuştur": "Ek-5" yerine "005" okunmuş; yalnız "00N olarak" kalıbı
_OCR_ZERO_EK_RE = re.compile(r"(?<![\d.,])(\s*)00(\d{1,2})(?=\s+olarak\b)")
_PAGE_NUM_RE = re.compile(
    r"^[\W_]{0,3}(?:(?:sayfa|page|s\.?|p\.?)\s*)?\d{1,3}(?![.)\d])(?:\s*(?:/|of)\s*\d{1,3})?[\W_]{0,3}$",
    re.IGNORECASE)
_OCR_JUNK_RE = re.compile(rf"^[^{_LETTER}0-9]{{0,3}}$|^[{_LETTER}]$")


def fix_ocr_annex_labels(text: str) -> str:
    """OCR'ın ek etiketlerinde yaptığı tipik hataları düzeltir; genel metne dokunmaz.

    ``Ek-l``, ``EK-I``, ``EK-|``, ``Ek- l1`` -> ``Ek-1`` / ``EK-11``; ``Ek - 1``, ``Ek—1`` -> ``Ek-1``;
    ``(Bkz.- 3)`` -> ``(Bkz. - 3)``. Yalnız ``Ek``/``EK`` sözcüğünden hemen sonra gelen, tümü rakam/l/I/|/! olan
    1-3 karakterlik belirteç dönüştürülür (``Ekim``, ``ekle``, ``Ek Yol`` gibi sözcüklere bulaşmaz)."""

    def _fix(m: re.Match) -> str:
        tok = m.group(3)
        if tok.isdigit():          # zaten doğru ("Ek - 1" boşluklu biçimi tarama deseni tanır)
            return m.group(0)
        return f"{m.group(1)}-" + "".join("1" if c in "lI|!ı" else c for c in tok)

    text = _BKZ_DASH_RE.sub(lambda m: f"{m.group(1)}. {m.group(2)} ", text)
    text = _OCR_ZERO_EK_RE.sub(lambda m: f"{m.group(1)}Ek-{m.group(2)}", text)
    return _OCR_LABEL_RE.sub(_fix, text)


def _is_page_noise(line: str) -> bool:
    s = line.strip()
    return bool(s) and (bool(_PAGE_NUM_RE.match(s)) or bool(_OCR_JUNK_RE.match(s)))


def _line_key(line: str) -> str:
    return re.sub(r"\d+", "#", _fold(re.sub(r"\s+", " ", line.strip())))


def _strip_page_furniture(pages: list[list[str]]) -> list[list[str]]:
    """Sayfa üst/alt bilgisi ve sayfa numaralarını ayıklar.

    * Sayfanın ilk/son 3 dolu satırı arasında tek başına sayfa numarası olan ya da OCR artığı (1-3 simge) satırlar.
    * Çok sayfada (>= 2 ve sayfaların >= %60'ı) üst/alt bölgede aynı (rakamlar # sayılarak) görünen satırlar."""
    n = len(pages)
    counts: dict[str, int] = {}
    for lines in pages:
        edge = [ln for ln in lines if ln.strip()]
        keys = {_line_key(ln) for ln in edge[:3] + edge[-3:] if len(ln.strip()) >= 3}
        for k in keys:
            counts[k] = counts.get(k, 0) + 1
    repeated = {k for k, c in counts.items() if n >= 2 and c >= 2 and c >= 0.6 * n
                and not any(w in k for w in ("ispat", "ek no", "sira no", "delil no"))}
    out: list[list[str]] = []
    for lines in pages:
        idx = [i for i, ln in enumerate(lines) if ln.strip()]
        drop: set[int] = set()
        for i in idx[:3] + idx[-3:]:
            ln = lines[i]
            if _line_key(ln) in repeated or (_is_page_noise(ln) and i in idx[:2] + idx[-2:]):
                drop.add(i)
        out.append([ln for i, ln in enumerate(lines) if i not in drop])
    return out


def _join_hyphenation(lines: list[str]) -> list[str]:
    """Satır sonu tirelemesini birleştirir: 'bilir-' + 'kişi' -> 'bilirkişi'. 'Ek-' + '1' birleşir (tire korunur)."""
    lines = list(lines)
    out: list[str] = []
    i = 0
    while i < len(lines):
        cur = lines[i]
        nxt_i = i + 1
        while cur.rstrip().endswith("-") and nxt_i < len(lines) and not lines[nxt_i].strip():
            nxt_i += 1  # araya giren boş satırı atla (sayfa sonu)
        if cur.rstrip().endswith("-") and nxt_i < len(lines):
            nxt = lines[nxt_i].lstrip()
            body = cur.rstrip()[:-1]
            if re.search(rf"(?<![{_LETTER}0-9])(?:EK|Ek|ek)$", body) and nxt[:1].isdigit():
                lines[nxt_i] = f"{body}-{nxt}"
                i = nxt_i
                continue
            if body and body[-1].isalpha() and nxt[:1].islower():
                lines[nxt_i] = body + nxt   # birleşen satır kendisi de tireyle bitebilir: yeniden incelenir
                i = nxt_i
                continue
        out.append(cur)
        i += 1
    return out


def _page_lines_text(page) -> tuple[list[str], bool]:
    """Sayfanın satırları (paragraf sınırları '' ile) ve OCR kullanıldı mı."""
    lines: list[str] = []
    for block in page.get_text("blocks"):
        if len(block) > 6 and block[6] != 0:  # görsel blok
            continue
        # PDF yazı tipleri tire glifini çoğu kez U+00AD (yumuşak tire) olarak verir: "Ek\xad1" -> "Ek-1"
        lines.extend(normalize_text(block[4]).replace("­", "-").split("\n"))
        lines.append("")
    if sum(len(ln.strip()) for ln in lines) >= PDF_OCR_MIN_CHARS:
        return lines, False
    from src.parsers import client_folder_indexer as idx

    if not idx.tesseract_available():
        return lines, False
    try:
        text = idx.ocr_page(page).text
    except Exception as exc:  # noqa: BLE001
        log.warning("Dilekçe sayfası OCR'lanamadı (s.%d): %s", page.number + 1, exc)
        return lines, False
    return normalize_text(text).split("\n"), True


def _read_pdf(path: Path) -> list[str]:
    """PDF dilekçe. Metin katmanı olmayan/çok az olan sayfalar OCR'lanır (yön + eğiklik düzeltmeli, indexer'daki
    aynı hat). Sayfa üst/alt bilgisi ve numaraları ayıklanır, satır sonu tirelemesi birleştirilir, OCR'ın ek
    etiketlerindeki hataları (Ek-l, EK-I, Ek - 1) düzeltilir."""
    import pymupdf

    pages: list[list[str]] = []
    ocr_pages = 0
    with pymupdf.open(str(path)) as doc:
        if doc.needs_pass:
            raise ValueError("PDF dilekçe parola korumalı")
        for page in doc:
            lines, used_ocr = _page_lines_text(page)
            ocr_pages += used_ocr
            pages.append(lines)
        n_pages = len(doc)
    if ocr_pages:
        log.info("PDF dilekçe: %d/%d sayfa OCR ile okundu", ocr_pages, n_pages)
    pages = _strip_page_furniture(pages)
    lines = [ln for pg in pages for ln in pg]
    if sum(len(ln.strip()) for ln in lines) < PDF_OCR_MIN_CHARS:
        raise ValueError("Bu PDF dilekçede okunabilir metin yok (taranmış olabilir; OCR/Tesseract kullanılamadı). "
                         "Metinli PDF veya Word hâlini seçin.")
    lines = _join_hyphenation(lines)
    return _lines_to_paragraphs([fix_ocr_annex_labels(ln) for ln in lines])


def _attr_int(el: ET.Element, *names: str) -> Optional[int]:
    for n in names:
        v = el.get(n)
        if v is not None:
            try:
                return int(v)
            except ValueError:
                pass
    return None


def _read_udf(path: Path) -> list[str]:
    """UYAP UDF: ZIP içinde content.xml; metin CDATA <content>, paragraflar <elements>/<paragraph>."""
    with zipfile.ZipFile(path) as z:
        name = next((n for n in z.namelist() if n.lower().endswith("content.xml")), None)
        if name is None:
            raise ValueError("UDF içinde content.xml bulunamadı")
        raw = z.read(name)
    root = ET.fromstring(raw)
    content_el = next((c for c in root if c.tag.split("}")[-1] == "content"), None)
    if content_el is None:  # derindeki ilk content (olağandışı yapı)
        content_el = next((c for c in root.iter() if c.tag.split("}")[-1] == "content" and (c.text or "").strip()), None)
    text = normalize_text(content_el.text or "") if content_el is not None else ""
    if not text:
        return []

    paras: list[str] = []
    covered = 0
    for par in (e for e in root.iter() if e.tag.split("}")[-1] == "paragraph"):
        spans: list[tuple[int, int]] = []
        for child in par.iter():
            start = _attr_int(child, "startOffset", "offset", "start")
            length = _attr_int(child, "length")
            if start is None:
                continue
            if length is None:
                end = _attr_int(child, "endOffset", "end")
                if end is None:
                    continue
                length = end - start
            if length >= 0:
                spans.append((start, start + length))
        if not spans:
            continue
        a, b = min(s for s, _ in spans), max(e for _, e in spans)
        a, b = max(a, 0), min(b, len(text))
        piece = text[a:b].strip("\r\n")
        if piece.strip():
            paras.append(piece.strip())
            covered += len(piece.strip())
    total = len(re.sub(r"\s+", "", text))
    if not paras or len(re.sub(r"\s+", "", "".join(paras))) < 0.5 * total:
        return [ln.strip() for ln in text.splitlines()]
    # paragraf içindeki satır sonlarını koru; yalnız boş paragrafları ayıkla
    return paras


UDF_EMPTY_MSG = "Bu UYAP dosyasında okunabilir metin yok; dilekçenin PDF veya Word hâlini seçin."
_UDF_SHELL_RE = re.compile(r"uyap\s+ortam\w*\s+aktar\w*", re.IGNORECASE)
_UDF_ANNEX_RE = re.compile(r"(?<![\wÇĞİÖŞÜçğıöşü])(?:ek|delil)\s*[-–.:]?\s*(?:no\s*[:.]?\s*)?\d", re.IGNORECASE)


def _udf_is_empty_shell(paras: list[str]) -> bool:
    """İçi boş / imzalı kabuk UDF: hiç metin yok, ya da yalnızca 'beyanımız UYAP ortamına aktarılamadığından ekte
    sunulmuştur' türü üst yazı (kısa, ek atfı içermeyen)."""
    text = "\n".join(paras)
    plain = re.sub(r"\s+", "", text)
    if not plain:
        return True
    if len(plain) < 1500 and _UDF_SHELL_RE.search(text) and not _UDF_ANNEX_RE.search(text):
        return True
    return False


def read_petition(path: str | Path) -> tuple[list[str], FileType, bool]:
    """(paragraflar, dosya tipi, delil tablosu var mı)."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext == ".docx":
        paras, has_table = _read_docx(p)
        return paras, FileType.DOCX, has_table
    if ext == ".pdf":
        try:
            paras = _read_pdf(p)
        except ValueError:
            raise
        except Exception as exc:  # noqa: BLE001  (bozuk PDF: pymupdf FileDataError vb.)
            raise ValueError(f"PDF dilekçe açılamadı: {exc}") from exc
        return paras, FileType.PDF, _text_has_evidence_table("\n".join(paras))
    if ext == ".udf":
        try:
            paras = [fix_ocr_annex_labels(x) for x in _read_udf(p)]
        except (zipfile.BadZipFile, ET.ParseError) as exc:
            raise ValueError(f"UDF dosyası okunamadı (bozuk olabilir): {exc}") from exc
        if _udf_is_empty_shell(paras):
            raise ValueError(UDF_EMPTY_MSG)
        return paras, FileType.UDF, _text_has_evidence_table("\n".join(paras))
    if ext in (".doc", ".rtf", ".odt"):
        from src.parsers.legacy_petition import read_cached

        return read_cached(p)
    raise ValueError(f"Desteklenmeyen dilekçe biçimi: {ext}")


# --------------------------------------------------------------------------- #
# Desenler
# --------------------------------------------------------------------------- #

_TAG_RE = re.compile(
    # Ek / Ek No / Ek-No / Ek Belge / EK/1 / ek.1 (küçük harf güvenilirliği _tag_is_credible'da)
    r"(?:(?<![\wÇĞİÖŞÜçğıöşü])(?:EK|Ek|ek)(?:[\s\-–—]*(?i:belge))?\s*(?:[-–—.]\s*)?"
    r"(?:(?:[Nn][Oo]|[Nn]olu|[Nn]umaralı)\s*[.:]?\s*)?[-–—./:]?\s*"
    # K6: "Ekler: 1, 2", "Ekler 1-3" (numaralar _collect_group'ta toplanır)
    r"|(?<![\wÇĞİÖŞÜçğıöşü])(?:EKLER|Ekler|ekler)\s*[-–—.:]?\s*"
    # K6: "Delil 3", "Delil No: 3", "Delil-3", "DELİL-3", "Belge-3" (ayrı numara ailesi; küçük harf yalnız ek'te)
    r"|(?<![\wÇĞİÖŞÜçğıöşü])(?:DELİL|DELIL|Delil|BELGE|Belge)\s*(?:[-–—./:]\s*)?"
    r"(?:(?:[Nn][Oo]|[Nn]olu|[Nn]umaralı)\s*[.:]?\s*)?[-–—./:]?\s*"
    # "(Bkz. – 1; … Karar Örneği)": "Ek" sözcüğü unutulmuş ilk atıf
    r"|(?<=[Bb][Kk][Zz]\.\s)[-–—]\s*"
    # "1 No'lu Ek", "3 nolu ek", "2 numaralı ek", "1 No.lu ek", "1 sayılı ek": numara etiketten önce
    r"|(?<![\d.,/])(?=\d{1,3}\s*(?:[Nn][Oo]['’`.]?\s*[Ll][Uu]|[Nn]olu|[Nn]umaralı|[Ss]ayılı)\s+[Ee][Kk]\b)"
    # K6: "1. ek olarak" (yalnız güçlü bağlamda: _dot_ek_ok)
    r"|(?<![\d.,/])(?=\d{1,3}\.\s*[Ee][Kk](?![A-Za-zÇĞİÖŞÜçğıöşü])))"
    # "Ek 1.2" -> EK-1 (alt numara ekin bir belgesi); "Ek 12.03.2024" tarih olduğu için eşleşmez
    r"(\d{1,3})(?:\.(\d{1,2})(?![.\d]))?(?!\d|,\d|\.\d)")
# Güçlü atıf bağlamı: "(ek 3)", "(Bkz. ek-3)", "…; Ek No: 3", ": ek 4" — küçük harf / "No" biçimleri yalnızca bunlarda
_STRONG_BEFORE_RE = re.compile(r"(?:\(|\b(?:bkz|bakınız|bknz|bk)\.?|[:;])\s*$", re.IGNORECASE)
_CONNECTOR_RE = re.compile(r"\s*(,|\bve\b|\bile\b|\bila\b|\bilâ\b|-|–|—|\.{2,4}|…)\s*")
# Önceki cümleye gönderme yapan cümle başı: "Anılan …", "Bu masrafa …", "Söz konusu …", "Mezkûr …"
_ANAPHOR_RE = re.compile(r"(?:anılan|anilan|bu\s+(?:masraf|zarar|kalem|fatura|belge|ödeme|tutar|bedel)\w*|söz\s+konusu|soz\s+konusu|mezkur|mezkûr|bahse\s+konu|işbu|"
                         r"belirtilen|yukarıda)\b", re.IGNORECASE)
# K10 (S18): kısa atıf cümlesi ("Faturalar Ek-1 olarak sunulmuştur.") önceki cümleden bağlam alırken önceki "cümle"
# mahkeme başlığı ("ANKARA 5. ASLİYE TİCARET MAHKEMESİNE"), bölüm başlığı ("AÇIKLAMALAR") ya da taraf/dosya bilgisi
# satırı ("DAVACI: …", "ESAS NO: …", "KONU: …") ise bağlama KATILMAZ ("MAHKEMESİNE Faturalar" başlığı oluşuyordu).
_PARTY_LABELS = tuple(sorted((tr_lower(x).replace("ı", "i") for x in (
    "davacı vekili", "davalı vekili", "davacılar", "davalılar", "davacı", "davalı", "vekilleri", "vekili", "vekil",
    "konu", "adres", "adresi", "tebligat adresi", "esas no", "esas", "dosya no", "dosya", "karar no", "karar",
    "sanık", "müşteki", "mağdur", "katılan", "müdahil", "borçlu", "alacaklı", "muhatap", "keşideci", "ilgili",
    "tarih", "tc kimlik no", "t.c. kimlik no", "tc no", "t.c. no", "vergi no", "vergi dairesi", "mersis no",
    "dava değeri", "davanın konusu", "talep", "mahkeme", "ihbar olunan", "ihtar eden", "ihtar olunan", "iş bu",
)), key=len, reverse=True))
_COURT_END_RE = re.compile(
    r"(?:mahkemesi|mahkemesine|hakimligi|hakimligine|hâkimligine|dairesi|dairesine|baskanligi\w*|mudurlugu\w*|"
    r"mudurlugune|huzuruna|sayin\s+hakimligine)\s*['’]?\s*(?:ne|na)?\W*$")


def _upper_ratio(s: str) -> float:
    letters = [c for c in s if c.isalpha()]
    return sum(c.isupper() for c in letters) / len(letters) if letters else 0.0


def _is_heading_line(s: str) -> bool:
    """Mahkeme başlığı, bölüm başlığı ya da taraf/dosya bilgisi satırı mı (atıf cümlesine bağlam olamaz)."""
    t = s.strip()
    if not t:
        return False
    f = _fold(t)
    words = t.split()
    for lab in _PARTY_LABELS:
        if f.startswith(lab) and (len(f) == len(lab) or not f[len(lab)].isalpha() or lab.endswith(".")):
            rest = f[len(lab):]
            # "DAVACI: X", "ESAS NO : 2023/1 E.", tab ayraçlı ya da büyük harfli "DAVALI AHMET YILMAZ"
            if re.match(r"\s*[:：]", rest) or rest.startswith("\t") or (_upper_ratio(t) >= 0.8 and rest[:1] == " "):
                return True
    if t.startswith(("T.C.", "T.C ")) and len(words) <= 14:
        return True
    ended = bool(re.search(r"[.!?]\s*$", t)) and not _is_abbr(words[-1])
    if len(words) <= 14 and not ended:
        if _COURT_END_RE.search(f):
            return True
        if _upper_ratio(t) >= 0.8:      # "AÇIKLAMALAR", "DAVA DİLEKÇESİ", "SONUÇ VE İSTEM"
            return True
    return False


def _needs_prev_sentence(sent: str) -> bool:
    """Atıf cümlesi önceki cümleye mi dayanıyor? ("Anılan zarar kalemine ilişkin faturalar Ek-6 …" ya da bilgisiz
    kısa cümle "Emsal faturalar Ek-7 olarak sunulmuştur.") Öyleyse tutar/konu önceki cümlededir."""
    s = re.sub(r"^\s*\d{1,3}[.)]\s*", "", sent)
    if _ANAPHOR_RE.match(s):
        return True
    words = [w for w in re.findall(r"[A-Za-zÇĞİÖŞÜçğıöşü]{3,}", _TAG_RE.sub(" ", s))
             if _fold(w) not in {"olarak", "sunulmustur", "sunulmuştur", "sunuyoruz", "ekte", "ekli", "bkz"}]
    return len(words) <= 3


# --- K1: aralık / çoklu atıf, çıplak numara bağlamı ve birim koruması ---------------------------------------------------
# "Ek 1 ve 2", "Ek 2, 3 ve 4", "EK 1-4'te", "Ek-2'den Ek-5'e kadar", "Ek 5 ve Ek 9 arasındaki": numaralar parantez dışında
# da okunur. Çıplak numara (etiketsiz rakam) YALNIZ atıf bağlamıyla kabul edilir (ardından 'olarak', kesme+hâl eki,
# 'numaralı/nolu', kapanış/ayraç, 've/ile', cümle sonu) ve ardından birim sözcüğü gelmemelidir.
_DOT_CONNECTORS = ("..", "...", "....", "…")   # "EK 1...4", "Ek-1..Ek-4", "Ek-1 … Ek-4"
_RANGE_CONNECTORS = ("ila", "ilâ", "-", "–", "—") + _DOT_CONNECTORS
_RANGE_FROM_RE = re.compile(r"['’`´]\s*[dt][ae]n\s+")                     # "Ek-2'den Ek-5'e kadar"
_RANGE_TO_BARE_RE = re.compile(r"\s*(?:['’`´]\s*)?y?[ae]\s+kadar(?![A-Za-zÇĞİÖŞÜçğıöşü])")  # "5'e kadar"
_ARASI_RE = re.compile(r"\s*aras[ıi]")                                      # "… arası/arasında/arasındaki"
_BARE_TOKEN_RE = re.compile(r"(\d{1,3})(?!\d)(?![.,]\d)")
_PAREN_BARE_RE = re.compile(r"\(\s*(\d{1,3})\s*\)(?![\d])")   # Madde 3: "EK (3) ve (4)" -> (4)
_BARE_AFTER_RE = re.compile(
    r"(?:\s*$"
    r"|['’`´]\s*[A-Za-zÇĞİÖŞÜçğıöşü]"
    r"|\s*[)\],;:]"
    r"|\s*\.(?:\s*$|\s+(?=[A-ZÇĞİÖŞÜ0-9(\"“]))"
    r"|\s+(?i:olarak)(?![A-Za-zÇĞİÖŞÜçğıöşü])"
    r"|\s+(?i:no['’]?\s*lu|nolu|numaral[ıi])(?![A-Za-zÇĞİÖŞÜçğıöşü])"
    r"|\s+(?i:ve|ile|ila|ilâ)(?![A-Za-zÇĞİÖŞÜçğıöşü])"
    r"|\s+(?i:aras[ıi])"
    r"|\s*[-–—]\s*\d)")
# Numaradan sonra birim sözcüğü gelirse "ek" bir ek-belge etiketi değil, "ilave" anlamındadır ("Ek 3 gün", "Ek 2 adet",
# "Kanunun Ek 2. maddesi"). Katlanmış (_fold) sözcük üzerinde tam eşleşme.
_UNIT_FOLDED_RE = re.compile(
    r"(?:gün(?:lük|e|de|den|ü|ler\w*)?|ay(?:lik|a|da|dan|i|lar\w*)?|yil(?:lik|a|da|dan|i|lar\w*)?|"
    r"hafta(?:lik|ya|da|dan|yi|lar\w*)?|saat(?:lik|e|te|ten|i|ler\w*)?|dakika\w*|adet\w*|kalem\w*|sayfa\w*|"
    r"kişi\w*|kez|kere\w*|defa\w*|sefer\w*|tane\w*|tl|usd|eur|try|gbp|abd|lira\w*|dolar\w*|euro\w*|avro\w*|"
    r"kuruş\w*|milyon\w*|milyar\w*|bin|puan(?:a|i|lik|da|dan|lar\w*)?|derece\w*|ton|kg|metre\w*|litre\w*|(?:madde|fikra|bent)\w*)")
_UNIT_AHEAD_RE = re.compile(r"\s*['’`´]?\s*(\.\s*)?(%|₺|[A-Za-zÇĞİÖŞÜçğıöşü]+)")
_UNIT_DOT_OK = ("madde", "fikra", "bent")
# "1 numaralı ek protokol", "2 nolu ek sözleşme": belge adı (ek protokol), ek-belge atfı değil
_EK_NAME_AFTER_RE = re.compile(r"\s*(?i:no['’.]?\s*lu|nolu|numaral[ıi]|sayıl[ıi])\s+(?i:ek)\s+([A-Za-zÇĞİÖŞÜçğıöşü]+)")
_EK_NAME_STEMS = ("protokol", "sözleşme", "karar", "ödeme", "anlaşma", "madde", "süre", "tadil", "rapor", "bilirkişi", "beyan",
                  "dilekçe", "cevap", "savunma", "iddianame", "tutanak", "mütalaa", "hesap")


def _unit_follows(text: str, pos: int, strong: bool = False) -> bool:
    """``pos`` konumundaki numaradan hemen sonra bir birim sözcüğü var mı. ``strong``: etiket "Ek-3"/"EK:3" gibi açık
    ayırıcıyla yazılmış; bu durumda "sayfa" birim sayılmaz ("EK-5 sayfa 3" bir atıftır)."""
    m = _UNIT_AHEAD_RE.match(text, pos)
    if not m:
        return False
    word = m.group(2)
    if word in ("%", "₺"):
        return True
    w = _fold(word)
    if not _UNIT_FOLDED_RE.fullmatch(w):
        return False
    if m.group(1) and not w.startswith(_UNIT_DOT_OK):
        return False   # "Ek 3. gün"; yalnız "Ek 2. maddesi" biçiminde nokta kabul
    if strong and w.startswith("sayfa"):
        return False
    return True


def _tag_strong(m: re.Match) -> bool:
    """Etiket numarasından önce açık ayırıcı (- – — . :) ya da 'No' var mı ("Ek-3", "EK:3", "Ek No: 3")."""
    return bool(re.search(r"[-–—.:/]|[Nn][Oo]", m.group(0)[:m.start(1) - m.start()]))


def _is_ek_name(text: str, m: re.Match) -> bool:
    """'1 numaralı ek protokol' gibi belge adı mı (numara etiketten ÖNCE gelen biçim)."""
    if not m.group(0)[:1].isdigit():
        return False
    nm = _EK_NAME_AFTER_RE.match(text, m.end())
    return bool(nm) and _fold(nm.group(1)).startswith(tuple(_fold(x) for x in _EK_NAME_STEMS))


def _bare_ok(text: str, bm: re.Match) -> bool:
    """Çıplak numara atıf sayılır mı: birim yok + atıf bağlamı var."""
    return not _unit_follows(text, bm.end()) and bool(_BARE_AFTER_RE.match(text, bm.end()))


# "ek" SIFAT ("ilave"): "Ek 2. kat inşaatı", "ek 3 daire yapılmıştır", "ek 2 oda", "ek 4 işçi", "ek 3 taksit". Yalnız
# ayırıcısız "ek N" / "Ek N" + sayılan ad; ardından aynı yan cümlede belge adı ya da sunum sözü varsa ("ek 3 daire satış
# sözleşmesi", "ek 2 işçi bordrosu") bu kural uygulanmaz (eski davranış: sorulur / ek sayılır).
_SIFAT_LEAD_RE = re.compile(r"(?:ek|Ek)\s+")
_SIFAT_NOUN_RE = re.compile(
    r"\s*(?:\.\s*)?(?:kat(?:a|ta|tan|ı|lar\w*)?|oda(?:sı|lar\w*)?|daire(?:si|ler\w*)?|işçi\w*|personel\w*|eleman\w*|"
    r"hemşire\w*|taksit\w*|bina(?:sı|lar\w*)?|blok(?:lar\w*)?|dükk[aâ]n\w*|depo(?:su|lar\w*)?|araç\w*|vardiya\w*|"
    r"maaş\w*|ücret\w*|ikramiye\w*|yevmiye\w*|mesai\w*|imalat\w*|inşaat\w*|ünite\w*|asansör\w*|bağımsız\s+bölüm\w*)(?![a-zçğıöşü])")
_SIFAT_BELGE_RE = re.compile(
    r"sözleşme|fatura|dekont|makbuz|tutana|rapor|tapu|fotoğraf|belge|senet|senedi|ihtar|protokol|yazı|dilekçe|karar(?!laş)|suret|"
    r"örne[kğ]|proje|plan|kroki|liste|poliçe|bordro|cetvel|döküm|ruhsatı|tescil|teslim|görüntü|kayıt|kaydı|teklif|mektu|ekspertiz|beyan|resim|resm|foto|şartname|keşif|pusula|hesa[pb]|ekstre|tablo|çizelge|olarak|sunul|sabit|ektedir|ekte")


def _sifat_ek(text: str, m: "re.Match | _NetShim", start: int, num_start: int, num_end: int) -> bool:
    """``start``..``num_start`` arası etiket, ``num_end`` numaranın sonu: "ek" burada "ilave" anlamında mı?"""
    if not _SIFAT_LEAD_RE.fullmatch(text[start:num_start]) or text[:start].rstrip().endswith(("(", "[")):
        return False
    tail = tr_lower(text[num_end:num_end + 90])
    nm = _SIFAT_NOUN_RE.match(tail)
    if not nm:
        return False
    if next((c for c in text[num_end:num_end + 90] if c.isalpha()), "").isupper():
        return False   # "Ek 3 Daire Tapusu": büyük harfle başlayan ad bir başlıktır
    clause = re.split(r"[.;:!?()]", tail[nm.end():])[0]
    return not _SIFAT_BELGE_RE.search(" ".join(clause.split()[:4]))


def _tag_family(m: "re.Match | str") -> str:
    """K6: numara ailesi. "d" = Delil/Belge etiketleri, "e" = Ek etiketleri (Ek, Ekler, EK/1, 3 nolu ek, 2. ek …).
    "Delil N" ile "Ek N" ayrı numara aileleridir; birbirine karışmazlar."""
    g = m if isinstance(m, str) else m.group(0)
    return "d" if g[:1] in ("D", "d", "B", "b") else "e"


def _collect_group(text: str, m: re.Match, family: Optional[str] = None
                   ) -> tuple[list[tuple[int, int, int]], list[str]]:
    """İlk etiketten (``m``) başlayıp bağlaçlarla bağlı numara grubunu toplar: ([(numara, başlangıç, bitiş)], halkalar).
    ``halkalar[k-1]`` k. numaranın bir öncekine bağı: ``"list"`` (ayrı numara) ya da ``"range"`` (aralık).
    ``family``: gruba yalnız aynı numara ailesinden etiketler katılır ("Ek 1 ve Delil 2" iki ayrı atıftır)."""
    toks = [(int(m.group(1)), m.start(), m.end())]
    links: list[str] = []
    conns: list[str] = []
    cur_end = m.end()
    while True:
        rm = _RANGE_FROM_RE.match(text, cur_end)
        if rm:   # "Ek-2'den Ek-5'e kadar", "Ek 3'ten 6'ya kadar"
            nm = _TAG_RE.match(text, rm.end())
            if nm and family is not None and _tag_family(nm) != family:
                break
            if nm and not _unit_follows(text, nm.end(), _tag_strong(nm)):
                toks.append((int(nm.group(1)), nm.start(), nm.end()))
            else:
                bm = _BARE_TOKEN_RE.match(text, rm.end())
                if not (bm and _RANGE_TO_BARE_RE.match(text, bm.end()) and not _unit_follows(text, bm.end())):
                    break
                toks.append((int(bm.group(1)), bm.start(), bm.end()))
            links.append("range")
            conns.append("'den")
            cur_end = toks[-1][2]
            continue
        cm = _CONNECTOR_RE.match(text, cur_end)
        if not cm:
            break
        conn = cm.group(1).lower()
        if conn in _DOT_CONNECTORS and not cm.group(0)[:1].isspace() and cm.group(0)[-1:].isspace():
            break   # "Ek-1... Ek-5 ise": sözün kesilmesi; "Ek-1 … Ek-4" ve "Ek-1…Ek-4" aralıktır
        kind = "range" if conn in _RANGE_CONNECTORS else "list"
        nm = _TAG_RE.match(text, cm.end())
        if nm:
            if family is not None and _tag_family(nm) != family:
                break
            if (_unit_follows(text, nm.end(), _tag_strong(nm)) or _is_ek_name(text, nm)
                    or _sifat_ek(text, nm, nm.start(), nm.start(1), nm.end())):
                break
            toks.append((int(nm.group(1)), nm.start(), nm.end()))
        else:
            # Madde 3: "EK (3) ve (4)", "EK (1), (2) ve (3)": önceki numara da parantezli yazıldıysa (jeton ")" ile biter)
            # bağlaçtan sonraki parantezli çıplak numara da gruba girer; sessizce kaybolmaz. Jeton aralığı "(4)"ün kendisidir
            # (Word düzeltmesi rakamı bu aralıkta değiştirir). Ardından birim gelirse ("(2) adet") ek numarası değildir.
            pm = _PAREN_BARE_RE.match(text, cm.end()) if text[toks[-1][2] - 1:toks[-1][2]] == ")" else None
            if pm and not _unit_follows(text, pm.end()):
                toks.append((int(pm.group(1)), pm.start(), pm.end()))
            else:
                bm = _BARE_TOKEN_RE.match(text, cm.end())
                if not (bm and _bare_ok(text, bm)):
                    break
                toks.append((int(bm.group(1)), bm.start(), bm.end()))
        links.append(kind)
        conns.append(conn)
        cur_end = toks[-1][2]
    # "Ek 5 ve Ek 9 arasındaki", "Ek-2 ile Ek-5 arası": iki numara + "ve/ile" + "arası" bir aralıktır
    if len(toks) == 2 and links == ["list"] and conns[0] in ("ve", "ile") and _ARASI_RE.match(text, cur_end):
        links = ["range"]
    return toks, links
# "Ek-A", "Ek-II": harf / Romen rakamı -> sayı (aynı uzunlukta; karakter konumları kaymaz)
_ALPHA_TAG_RE = re.compile(r"(?<![\wÇĞİÖŞÜçğıöşü])((?:EK|Ek|ek)\s*[-–—.:]?\s*)([A-Z]|[IVX]{1,5})(?![\wÇĞİÖŞÜçğıöşü])")
_ROMAN = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7, "VIII": 8, "IX": 9, "X": 10,
          "XI": 11, "XII": 12, "XIII": 13, "XIV": 14, "XV": 15, "XVI": 16, "XVII": 17, "XVIII": 18, "XIX": 19, "XX": 20}


def _alpha_tags_to_digits(text: str) -> str:
    def rep(m: re.Match) -> str:
        tok = m.group(2)
        n = _ROMAN.get(tok) if tok in _ROMAN else (ord(tok) - 64 if len(tok) == 1 else None)
        s = str(n) if n else ""
        if not s or (len(tok) == 1 and re.match(r"\s+[A-ZÇĞİÖŞÜ](?![\wÇĞİÖŞÜçğıöşü])", text[m.end():])):
            return m.group(0)
        prefix = m.group(1)
        if len(s) > len(tok):
            # "Ek-X" -> "Ek10": ayırıcı/boşluk harcanarak uzunluk korunur (karakter konumları kaymaz)
            extra = len(s) - len(tok)
            trimmed = prefix.rstrip(" -–—.:")
            if len(prefix) - len(trimmed) < extra:
                return m.group(0)
            prefix = prefix[:len(prefix) - extra]
            return prefix + s
        return prefix + s.ljust(len(tok))
    return _ALPHA_TAG_RE.sub(rep, text)
_DATE_RE = re.compile(r"(?<!\d)(\d{1,2})[./](\d{1,2})[./](\d{4})(?!\d)")
_CUR_ALT = r"TL|TRY|USD|EUR|GBP|₺|\$|€|£|Euro|Avro|ABD\s+Doları|Amerikan\s+Doları|Dolar|Türk\s+Lirası"
# Sayı biçimleri (K7): Türkçe "85.000,00", İngilizce "9,000.50", yalın "85000" / "85,50"
_NUM_AMT = r"\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+(?:,\d{1,2})?"
# "85.000,00-TL", "85.000.-TL", "85.000,-TL", "9.000,00-USD": sayı ile para birimi arasında ".-" ya da "-" olabilir
_AMOUNT_RE = re.compile(
    r"(?<![\d.,])(" + _NUM_AMT + r")(?:[.,]-|-)?\s*(" + _CUR_ALT + r")(?![A-Za-zÇĞİÖŞÜçğıöşü])",
    re.IGNORECASE,
)
# "85 bin TL", "2 milyon TL", "1,5 milyon TL"
_AMOUNT_MULT_RE = re.compile(
    r"(?<![\d.,])(\d{1,3}(?:\.\d{3})*|\d+)(?:,(\d{1,2}))?\s+(bin|milyon|milyar)(?:\s+(\d{1,3}))?\s*(" + _CUR_ALT
    + r")(?![A-Za-zÇĞİÖŞÜçğıöşü])", re.IGNORECASE)
_AMOUNT_PRE_RE = re.compile(
    r"(?<!\d)(?<!\d )\b(TL|TRY|USD|EUR|GBP)\s*(\d{1,3}(?:[.,]\d{3})+|\d+)(?:[.,](\d{1,2}))?(?!\d)"
)
# "₺85.000", "$9,000", "€1.250": simge sayıdan önce. Simgenin önünde sayı varsa ("9.000 $ 1 gün") bu bir sonek simgesidir.
_AMOUNT_SYM_RE = re.compile(
    r"(?<!\d)(?<!\d )([₺$€£])[ \t]?(\d{1,3}(?:[.,]\d{3})+|\d+)(?:[.,](\d{1,2}))?(?!\d)"
)
_SENT_SPLIT_RE = re.compile(r"(?<=[^.\s][.!?])\s+(?=[A-ZÇĞİÖŞÜ])")
# Cümle sonu sayılmaması gereken kısaltmalar (Prof. Dr. Av. Ltd. Şti. vb.)
_ABBR_RE = re.compile(
    r"(?<![\wÇĞİÖŞÜçğıöşü])(?:Prof|Dr|Doç|Av|Yrd|Öğr|Gör|Sn|Ltd|Şti|Tic|San|Mad|Kim|Müh|Mah|Cad|Sok|Apt|"
    r"vb|vs|vd|örn|Örn|bkz|Bkz|BKZ|bk|Bk|md|Md|No|T\.C|A\.Ş|[A-ZÇĞİÖŞÜ])\.")


def _is_abbr(word: str) -> bool:
    return bool(_ABBR_RE.fullmatch(word.strip("(\"'")))


def _mask_abbr(text: str) -> str:
    """Kısaltma noktalarını aynı uzunlukta bir işaretle değiştirir (cümle bölme için)."""
    text = _ABBR_RE.sub(lambda m: m.group()[:-1] + "§", text)
    # "dilekçemizin 3. Ekinde": sıra sayısı noktası cümle sonu değildir
    text = re.sub(r"(?i)(dilekçe[a-zçğıöşü]*\s+\d{1,3})\.(?=\s+ek(?:i|inde|indeki)(?![a-zçğıöşü]))", lambda m: m.group(1) + "§", text)
    # tırnak/parantez içi madde numarası cümle sonu değildir: “2. Outstanding services …”
    return re.sub(r"(?<=[“\"(‘'])(\d{1,2})\.", lambda m: m.group(1) + "§", text)

_LIST_HEADINGS = {
    "DELİLLER", "EKLER", "DELİLLER VE EKLER", "EKLER VE DELİLLER", "DELİL LİSTESİ", "DELİLLER LİSTESİ",
    "EKLER LİSTESİ", "HUKUKİ DELİLLER", "DELİLLER VE EKLER LİSTESİ", "DELİL VE EKLER",
}
_STOP_PREFIXES = (
    "SONUÇ", "NETİCE", "HUKUKİ SEBEP", "HUKUKİ NEDEN", "TALEP", "İSTEM", "SAYGILARIMIZLA", "SAYGILARIMLA",
    "DAVACI VEKİLİ", "DAVALI VEKİLİ", "VEKİLİ", "AÇIKLAMALAR", "KONU", "İMZA", "TARİH",
)
# yabancı dilli dilekçe sonları (liste başlığı "List of Exhibits" altında listeyi bitirir); tr_upper ile karşılaştırıldığı için
# küçük harften Türkçe büyük harfe çevrilir (i -> İ)
_STOP_PREFIXES += tuple(tr_upper(x.lower()) for x in (
    "RESPECTFULLY", "SINCERELY", "YOURS FAITHFULLY", "YOURS SINCERELY", "PRAYER FOR RELIEF", "CONCLUSION",
    "REQUEST FOR RELIEF"))
_NON_DOC_WORDS = (
    "tanik", "tanık", "bilirkişi", "bilirkisi", "keşif", "kesif", "yemin", "yasal delil", "her türlü",
    "her turlu", "istinabe", "takdir", "sair delil", "ve sair", "isticvap", "mahkemece",
    "karşı deliller", "karşı delil", "karşı tarafın", "celbi sağlanacak", "doktrin", "yargıtay kararları",
    "diğer delil", "ikame edilecek", "ileride sunulacak", "dosya kapsamı", "dosya kapsamındaki",
)


# --- K5: liste başlığı tanıma ------------------------------------------------------------------------------------------
# Eskiden başlık yalnız birebir eşleşiyordu (_LIST_HEADINGS). Şimdi: önek atılır ("IV.", "4-", "D)", "•"), parantez
# ("HMK m.194 vd.") yok sayılır, başlık sözcükleri sınırlı bir sözlükten olmalı ve en az bir ÇEKİRDEK sözcük ("deliller",
# "ekler", "ek listesi") içermelidir: "HUKUKİ SEBEPLER VE DELİLLER", "DELİL LİSTESİ VE EKLER", "SUNULAN DELİLLER",
# "DAVACININ DELİLLERİ" başlıktır; "HUKUKİ SEBEPLER" tek başına ve gövdede geçen "deliller" sözcüğü başlık değildir.
# İki nokta üstüste sonrasında aynı satırda yazılmış liste ("DELİLLER: 1- A 2- B", "DELİLLER: A, B, C") maddelere ayrılır.
_HEAD_PREFIX_RE = re.compile(
    r"^\s*(?:[•·*\-–—]\s*)?(?:(?:[IVXL]{1,6}|\d{1,2}|[A-Za-zÇĞİÖŞÜçğıöşü])\s*[.)\-–—]\s*)?")
_HEAD_FILLER = frozenset(_fold(w) for w in (
    "liste", "listesi", "listemiz", "listeler", "ve", "ile", "hukuki", "hukuk", "sebepler", "sebep", "sebebi",
    "nedenler", "neden", "nedeni", "belge", "belgeler", "belgeleri", "belgelerimiz", "sunulan", "sunduğumuz",
    "sunulmuş", "davacının", "davalının", "davacı", "davalı", "müvekkilin", "müvekkil", "tarafımızca",
    "tarafımızın", "tarafların", "ibraz", "edilen", "hmk", "m", "md", "madde", "vd", "sair", "dayanak",
    "dayanağı", "dayanaklar", "yasal", "isbat", "savunma", "savunmanın", "dilekçe", "dilekçemiz", "dilekçemizin", "ispat", "vasıtaları", "vasitalari", "kanıtlar", "kanitlar",
))
_HEAD_CORE_WORDS = frozenset(("ekler", "eklerimiz", "ekleri", "eklerin"))
# Yabancı dilli (tahkim / uluslararası) dilekçe liste başlıkları: "List of Exhibits", "Index of Annexes", "Schedule of
# Exhibits", "Exhibit List". Katlanmış (_fold) başlık metninde TAM eşleşme; bu başlığın altındaki maddeler ek listesi maddeleridir.
_HEAD_EN_RE = re.compile(
    r"(?:(?:list|index|schedule|table|summary)\s+of\s+(?:the\s+)?(?:exhibits?|annex(?:es|ures?)?|appendices|appendix|attachments?|"
    r"enclosures?)(?:\s+and\s+(?:exhibits?|annex(?:es|ures?)?|appendices|appendix|attachments?|enclosures?))?"
    r"|(?:exhibit|annex|annexure|appendix|attachment|enclosure)\s+(?:list|index|schedule))")
_SENTENCE_WORDS_RE = re.compile(
    r"(?<![a-zçğıöşü])(?:ekte|ekinde|aşağıda|yukarıda|ilişikte|sunulmuştur|sunulmaktadır|bulunmaktadır|"
    r"sunuyoruz|sunuyorum|göstermektedir)(?![a-zçğıöşü])", re.IGNORECASE)


@dataclass
class _Heading:
    rest_off: int   # başlıktan sonraki satır içi metnin paragraf içi başlangıcı (başlık tek başınaysa len(p))
    rest: str       # aynı satırda başlığı izleyen metin ("" = yalnız başlık)
    tekil: bool = False   # "EKİ :", "Eki:", "EK :": maddeleri numaralı ya da belge adı taşıyorsa listedir
    suz: bool = False     # zayıf başlık (tekil, "SUNULAN BELGELER"): maddeler aynı süzgeçten geçer
    ek_basligi: bool = False   # "delil" geçmeyen başlık: "tanık listesi", "keşif krokisi" gibi BELGE adları ektir


def _harfleri_birlestir(head: str) -> str:
    """"E K L E R", "D E L İ L L E R", "E K İ" -> bitişik yazım (yalnız başlık tanımada; metin değişmez)."""
    parts = []
    for part in re.split(r"\s{2,}", head.strip()):
        t = part.split()
        if len(t) >= 2 and all(x.isalpha() and len(x) <= 2 for x in t) and sum(len(x) == 1 for x in t) >= len(t) - 1 \
                and (len(t) >= 3 or "".join(t) == "EK"):
            part = "".join(t)
        parts.append(part)
    return " ".join(parts)


# "İLİŞİKTEKİ BELGELER", "SUNULAN BELGELER", "EKTE SUNULAN BELGELER": "ekler/deliller" geçmese de ek listesi başlığı
_BELGE_NITELEME = frozenset(_fold(w) for w in (
    "ilişik", "ilişikte", "ilişikteki", "ekte", "ekteki", "ekli", "sunulan", "sunduğumuz", "eklenen"))


def _belge_basligi(words: list[str]) -> bool:
    return any(w.startswith("belgeler") for w in words) and any(w in _BELGE_NITELEME for w in words)


def _heading_words_ok(head: str) -> bool:
    f = _fold(re.sub(r"\([^)]*\)", " ", head))
    f = re.sub(r"(?<![^\W\d_])ek\s*['’`´]\s*(?=ler|i)", "ek", f)   # "Ek’ler"
    words = re.findall(r"[^\W\d_]+|\d+", f)
    if not words or len(words) > 10:
        return False
    core = _belge_basligi(words)
    ham = set(words)
    if any(w.startswith(_fold("ispat")) or w == "isbat" for w in ham) and any(w.startswith(_fold("vasıta")[:4]) for w in ham):
        core = True   # "İSPAT VASITALARI"
    if any(w.startswith(_fold("ilişik")) or w == "ekte" for w in ham) and any(w.startswith(("sunulan", "eklenen")) for w in ham):
        core = True   # "İLİŞİKTE SUNULANLAR"
        words = [w for w in words if not w.startswith(("sunulan", "eklenen"))]
    for i, w in enumerate(words):
        if w.startswith("delil") or w in _HEAD_CORE_WORDS:
            core = True
        elif w == "ek" and i + 1 < len(words) and words[i + 1].startswith(("liste", "belgeler")):
            core = True   # "EK LİSTESİ"
        elif w in _HEAD_FILLER or w in _BELGE_NITELEME or w.isdigit():
            continue
        else:
            return False
    return core


def _heading_en_ok(head: str) -> bool:
    f = re.sub(r"\s+", " ", _fold(re.sub(r"\([^)]*\)", " ", head))).strip(" .:;-–—")
    return bool(_HEAD_EN_RE.fullmatch(f))


def _piece_sane(piece: str) -> bool:
    """Satır içi liste maddesi bir belge adına benziyor mu (cümle değil)."""
    w = piece.split()
    return 0 < len(w) <= 9 and not _SENTENCE_WORDS_RE.search(piece) and not _VERB_END_RE.search(_fold(w[-1].strip(".,;:")))


def _top_level_ranges(s: str, sep: str) -> list[tuple[int, int]]:
    """``s``'i parantez/köşeli parantez DIŞINDaki ``sep`` karakterlerinden böler: [(başlangıç, bitiş)]."""
    out: list[tuple[int, int]] = []
    depth = 0
    start = 0
    for i, ch in enumerate(s):
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        elif ch == sep and depth == 0:
            out.append((start, i))
            start = i + 1
    out.append((start, len(s)))
    return out


def _top_level_count(s: str, sep: str) -> int:
    return len(_top_level_ranges(s, sep)) - 1


def _split_inline(rest: str, base: int) -> Optional[list[tuple[Optional[int], str, int, Optional[tuple[int, int]]]]]:
    """Satır içi liste: [(basılı numara | None, başlık, başlığın paragraf içi başlangıcı, numara aralığı | None)].
    Biçimler: "1- A 2- B" (ardışık numaralar), "a) A b) B", "A; B", "A, B ve C". Cümle gibi duran metin için None."""
    s = rest
    pieces: list[tuple[Optional[int], str, int, Optional[tuple[int, int]]]] = []

    def clean(a: int, b: int) -> tuple[str, int]:
        seg = s[a:b]
        body = seg.lstrip(" \t.;:,-–")
        lead = len(seg) - len(body)
        vm = re.match(r"ve\s+(?=\S)", body)
        if vm:   # "…, tanık ve her türlü …": baştaki bağlaç madde başlığına girmez
            lead += vm.end()
            body = body[vm.end():]
        return body.rstrip(" \t.;:,-–"), base + a + lead

    m0 = re.match(r"\s*(\d{1,3})\s*[-.)–:](?:\s*[-.)](?!\d))?\s*(?=\S)", s)
    if m0:   # numaralı: ardışık numaralar (k, k+1, ...) — tarih/tutar içindeki rakamlar bölme noktası olmasın
        marks = [(int(m0.group(1)), m0.start(1), m0.end(1), m0.end())]
        while True:
            k = marks[-1][0] + 1
            nm = re.compile(rf"(?<![\d.,/])(?<=[\s,;.])({k})\s*[-.)–](?:\s*[-.)](?!\d))?\s*(?=\S)").search(s, marks[-1][3])
            if not nm:
                break
            marks.append((k, nm.start(1), nm.end(1), nm.end()))
        for j, (num, ns, ne, cs) in enumerate(marks):
            ce = marks[j + 1][1] if j + 1 < len(marks) else len(s)
            txt, off = clean(cs, ce)
            if txt:
                pieces.append((num, txt, off, (base + ns, base + ne)))
    else:
        lm = re.match(r"\s*a\)\s*(?=\S)", s)
        if lm:   # harfli: a) b) c)
            marks2 = [(0, lm.start(), lm.end())]
            while True:
                ch = chr(ord("a") + len(marks2))
                nm = re.compile(rf"(?<=[\s,;.]){ch}\)\s*(?=\S)").search(s, marks2[-1][2])
                if not nm:
                    break
                marks2.append((len(marks2), nm.start(), nm.end()))
            for j, (_, ms, me) in enumerate(marks2):
                ce = marks2[j + 1][1] if j + 1 < len(marks2) else len(s)
                txt, off = clean(me, ce)
                if txt:
                    pieces.append((None, txt, off, None))
        else:
            sep = ";" if _top_level_count(s, ";") else ","
            raw = _top_level_ranges(s, sep)
            # son parça "A ve B" ise bölünür: yalnız iki yarı da belge adı ya da belge dışı delil sözcüğü içeriyorsa
            if raw:
                a, b = raw[-1]
                seg = s[a:b]
                vm = re.search(r"\s+ve\s+", seg)
                if vm and len(re.findall(r"\s+ve\s+", seg)) == 1:
                    left, right = seg[:vm.start()], seg[vm.end():]
                    if all(_noun_keys(x) or _is_non_doc(x) for x in (left, right)):
                        raw[-1:] = [(a, a + vm.start()), (a + vm.end(), b)]
            for a, b in raw:
                txt, off = clean(a, b)
                if txt and not re.fullmatch(r"(?:vb|vs|v\.s|ve\s+sair|ve\s+diğerleri)\.?", txt, re.IGNORECASE):
                    pieces.append((None, txt, off, None))
    if not pieces or not all(_piece_sane(t) for _n, t, _o, _sp in pieces):
        return None
    return pieces


def _parse_heading(p: str, tekil_yalin: bool = False) -> Optional[_Heading]:
    """Paragraf bir liste başlığı mı (öneki atılır, parantez yok sayılır); satır içi liste varsa onu da döndürür.
    Başlık ölçütü: kısa, ilk harf büyük, yalnız başlık sözlüğünden sözcükler, en az bir çekirdek sözcük."""
    if not p.strip() or len(p) > 900:
        return None
    pre = _HEAD_PREFIX_RE.match(p)
    off = pre.end() if pre else 0
    body = p[off:]
    ci = body.find(":")
    head = body if ci < 0 else body[:ci]
    if len(head) > 100:
        return None
    first = next((c for c in head if c.isalpha()), "")
    head = _harfleri_birlestir(head)
    fh = _fold(head).strip()
    # yalnız iki noktayla; "Ek" tek sözcüğü başlık değildir
    tekil = ci >= 0 and fh in ("ek", "eki", _fold("ilişik"), _fold("ilişikler"))
    tekil = tekil or (ci < 0 and tekil_yalin and p.strip() == "EK")   # tek başına "EK" satırı
    if not first.isupper() or not (tekil or _heading_words_ok(head) or _heading_en_ok(head)):
        return None
    hw = re.findall(r"[^\W\d_]+", _fold(re.sub(r"\([^)]*\)", " ", head)))
    ek_b = not any(w.startswith("delil") for w in hw)
    suz = tekil or (_belge_basligi(hw) and not any(w.startswith("delil") or w in _HEAD_CORE_WORDS for w in hw))
    if ci < 0 or not body[ci + 1:].strip():
        # yalın "EK:" satırı tek başına başlık sayılmaz; yalnız liste aramasında (ardından madde gelirse)
        return None if tekil and not tekil_yalin else _Heading(len(p), "", tekil, suz, ek_b)
    rest_off = off + ci + 1
    return _Heading(rest_off, body[ci + 1:], tekil, suz, ek_b) if _split_inline(body[ci + 1:], rest_off) else None
def _is_non_doc(title: str) -> bool:
    """Tanık, bilirkişi incelemesi, yemin gibi belge olmayan deliller. Sözcük satırın BAŞINDA olmalı ya da satır
    kısa olmalı: "… (avukatlık, bilirkişi ücreti …) masrafları gösterir belgeler" bir belgedir."""
    f = _fold(title).strip(" -–•*.:;,")
    if re.search(r"bilirki\w*\s+rapor", f):
        return False   # "Bilirkişi raporu" bir belgedir (bilirkişi İNCELEMESİ değil)
    if re.match(r"(?:ke[sş]if|tan[ıi]k)\w*\s+(?:\w+\s+)?(?:tutana|rapor|[oö]rne)", f):
        return False   # "Keşif tutanağı örneği", "Tanık ifade tutanağı": belgedir (keşif/tanık TALEBİ değil)
    # "tanık (isim) listesi", "tanık beyan dilekçesi", "keşif tutanağı", "yemin metni": delil türü değil, BELGE
    if re.search(r"(?:tan[ıi]k|ke[sş]if|yemin|isticvap)\w*\s+(?:\w+\s+){0,2}(?:liste|dilek[cç]e|tutana|rapor|metn|[oö]rne|suret)",
                 _PAREN_RE.sub(" ", f)) and not re.fullmatch(r"tan[ıi]k\s+liste\w*", f) and not re.search(r"ileride|sunulacak|ikame|alınacak|yapılacak|aldırılacak|düzenlenecek", f):
        return False
    # "Karşı tarafın verdiği cevap yazısı": karşı taraftan gelen belge de belgedir
    if re.match(r"kar[sş][ıi]\s+taraf[ıi]n\b.*(?:yaz[ıi]s[ıi]|mektubu|ihtarnamesi|faturas[ıi]|makbuzu|dekontu|tutana[ğg][ıi]|raporu)$", f):
        return False
    short = len(f.split()) <= 6
    return any(f.startswith(_fold(w)) or (short and _fold(w) in f) for w in _NON_DOC_WORDS)


_EK_BELGE_ADI_RE = re.compile(r"(?<![a-zçğıöşü])(?:liste(?:si|miz)|kroki\w*|rapor(?:u|umuz)|metni|tutana[kğ]\w*|örne[kğ]\w*|"
                              r"sureti?|belgesi|fotoğraf\w*)(?![a-zçğıöşü])")
_GELECEK_DELIL_RE = re.compile(r"ileride|sunulacak|ikame|celb|alınacak|yapılacak|aldırılacak|düzenlenecek")


def _belge_degil(title: str, ek_basligi: bool) -> bool:
    """``_is_non_doc``; ancak "delil" geçmeyen ek başlığı altında belge adı taşıyan madde ("Tanık listesi") ektir."""
    if not _is_non_doc(title):
        return False
    f = _fold(title)
    return not (ek_basligi and _EK_BELGE_ADI_RE.search(f) and not _GELECEK_DELIL_RE.search(f))


_ITEM_RE = re.compile(
    r"^\s*(?:" + _NUM_ISARET + r"\s*|(?P<h>" + _HARF_ISARET + r")\s+|[•·▪◦\-–—*]\s*)(?P<t>.+?)\s*$", re.DOTALL)
_ITEM_TAG_RE = re.compile(r"^\(?\s*(?:EK|Ek|DELİL|Delil)\s*[-–—./:]?\s*(?:[Nn][Oo]\s*[.:]?\s*)?(\d{1,3})\s*\)?\s*[:\-–.]?\s*(.*)$",
                          re.DOTALL)

_NOUN_STEMS = tuple(_fold(s) for s in (
    "sözleş", "ihtar", "fatura", "dekont", "makbuz", "senet", "vekalet", "vekâlet", "rapor", "tutanak",
    "eposta", "e-posta", "yazı", "mesaj", "protokol", "ilam", "tapu", "irsaliye", "sipariş", "teklif",
    "bordro", "defter", "ekstre", "fotoğraf", "ihbar", "tespit", "belge", "karar", "ekran", "kayıt",
    "mütala", "müzekker", "sertifika", "poliçe", "konşimento", "konsimento", "beyanname", "kroki", "ruhsat",
    "ekspertiz", "mektup", "görüş", "analiz", "liste", "döküm", "cetvel", "kontrat", "dosya", "evrak",
    "tutanağ", "kayd", "mektub",  # ünsüz yumuşaması: tutanağı, kaydı, mektubu
    "tablo", "örnek", "excel",
))
_GENERIC_NOUNS = {"belge"}
_TOKEN_STOP = {
    "tarih", "numar", "tutar", "sayil", "iliski", "ekind", "ekte", "sunul", "dilek", "davac", "davali",
    "muvek", "müvek", "taraf", "olara", "bulun", "ilgil", "mahke", "yukar", "ile", "olan", "arasi", "aras",
    "toplam", "dayan", "göste", "goste", "ekli", "sunul", "yapil",
}


def _is_noun(word: str) -> bool:
    return any(word.startswith(s) and len(word) <= len(s) + 8 for s in _NOUN_STEMS)


def _word_core(w: str) -> str:
    return re.sub(r"[^\wçğıöşü-]", "", _fold(w))


def _noun_keys(text: str) -> set[str]:
    keys = set()
    for w in re.findall(r"\S+", text):
        c = _word_core(w)
        for s in _NOUN_STEMS:
            if c.startswith(s) and len(c) <= len(s) + 8 and s not in _GENERIC_NOUNS:
                keys.add(s)
    return keys


def _tokens(text: str) -> set[str]:
    toks = set()
    for w in re.findall(r"[^\W\d_]+", _fold(text)):
        if len(w) >= 4:
            st = w[:5]
            if st not in _TOKEN_STOP:
                toks.add(st)
    return toks


# İŞ 0 (12.11): "… tahakkuk ettirilmiştir. (Bkz. Ek – 2; Tahsil Müzekkeresi) Anılan tahsil müzekkeresi …" gibi tek bir
# paragrafta art arda dizilen atıf parantezleri: kapanış ")" sonrası büyük harfle yeni cümle başlar ama cümle bölücü
# yalnızca ".!?" sonrasında kesiyordu; paragrafın tamamı dört eke birden bağlam oluyor, tutar/tarih hepsine yayılıyordu.
# Yalnız "(Bkz …)", "(Ek …)", "(Delil …)", "(Belge …)" biçimindeki ATIF parantezlerinin kapanışında ek kesim yapılır.
_REF_PAREN_CLOSE_RE = re.compile(r"\)[ \t]+(?=[A-ZÇĞİÖŞÜ])")
_REF_PAREN_OPEN_RE = re.compile(r"\(\s*(?:bkz|bak[ıi]n[ıi]z|bknz|bk|ek|delil|belge)(?![A-Za-zÇĞİÖŞÜçğıöşü])", re.IGNORECASE)
_REF_PAREN_MAX = 2000


def _ref_paren_cuts(text: str) -> list[tuple[int, int]]:
    """Atıf parantezinin kapanışından sonraki cümle sınırları: [(parantez sonu, sonraki cümle başı)]."""
    out: list[tuple[int, int]] = []
    for m in _REF_PAREN_CLOSE_RE.finditer(text):
        depth = 0
        i = m.start()
        lo = max(0, i - _REF_PAREN_MAX)
        while i >= lo:
            ch = text[i]
            if ch == ")":
                depth += 1
            elif ch == "(":
                depth -= 1
                if depth == 0:
                    break
            i -= 1
        if i >= lo and depth == 0 and _REF_PAREN_OPEN_RE.match(text, i):
            out.append((m.start() + 1, m.end()))
    return out


def _heading_newline_cuts(text: str) -> list[tuple[int, int]]:
    """K10: aynı paragrafta satır sonuyla ayrılmış başlık/taraf satırı ("ANKARA 5. ASLİYE TİCARET MAHKEMESİNE\nFaturalar
    …") ayrı cümledir (soft satır sonu cümle sınırı sayılmıyordu)."""
    if "\n" not in text:
        return []
    out: list[tuple[int, int]] = []
    start = 0
    for line in text.split("\n")[:-1]:
        end = start + len(line)
        if line.strip() and _is_heading_line(line):
            out.append((end, end + 1))
        start = end + 1
    return out


def _sentence_bounds(text: str, pos: int) -> tuple[int, int]:
    cuts = [0]
    ends: list[int] = []
    splits = [(m.start(), m.end()) for m in _SENT_SPLIT_RE.finditer(_mask_abbr(text))]
    splits = sorted(set(splits) | set(_ref_paren_cuts(text)) | set(_heading_newline_cuts(text)))
    for a, b in splits:
        ends.append(a)
        cuts.append(b)
    ends.append(len(text))
    pieces = list(zip(cuts, ends))
    merged: list[tuple[int, int]] = []
    i = 0
    while i < len(pieces):
        a, b = pieces[i]
        if re.fullmatch(r"\d{1,3}[.)]", text[a:b].strip()) and i + 1 < len(pieces):
            a = a
            b = pieces[i + 1][1]
            i += 1
        merged.append((a, b))
        i += 1
    for a, b in merged:
        if a <= pos <= b:
            return a, b
    return 0, len(text)


_TR_MONTHS = {"ocak": 1, "şubat": 2, "subat": 2, "mart": 3, "nisan": 4, "mayıs": 5, "mayis": 5, "haziran": 6,
              "temmuz": 7, "ağustos": 8, "agustos": 8, "eylül": 9, "eylul": 9, "ekim": 10, "kasım": 11,
              "kasim": 11, "aralık": 12, "aralik": 12}
_DATE_TR_RE = re.compile(r"(?<!\d)(\d{1,2})\s+(" + "|".join(_TR_MONTHS) + r")\s+(\d{4})(?!\d)", re.IGNORECASE)


# K7: "01-03-2024", ISO "2024-03-01" ve iki haneli yıl ("01.03.24") — sonuncusu yalnız "tarih" bağlamında.
# Ek aralığı ("Ek 1-3"), dosya numarası ("2024/123 E."), sürüm ("3.1.24") ve telefon/sayfa aralığı tarih sayılmaz.
_DATE_DASH_RE = re.compile(r"(?<![\d-])(\d{1,2})-(\d{1,2})-((?:19|20)\d{2})(?!\d)(?!-\d)")
_DATE_ISO_RE = re.compile(r"(?<![\d-])((?:19|20)\d{2})-(\d{1,2})-(\d{1,2})(?!\d)(?!-\d)")
_DATE_2Y_RE = re.compile(r"(?<![\d.,/-])(\d{1,2})([./-])(\d{1,2})\2(\d{2})(?!\d)(?![.,]\d)")
_DATE_CTX_AFTER_RE = re.compile(r"\s*['’]?\s*tar[iıİI]h", re.IGNORECASE)
_DATE_CTX_BEFORE_RE = re.compile(r"tar[iıİI]h\w*\s*[:=]?\s*$", re.IGNORECASE)


def parse_dates(text: str) -> list[date]:
    """'15.06.2022', '15/06/2022', '15-06-2022', ISO '2022-06-15' ve '24 Şubat 2021' biçimleri; '16.06.22' yalnız
    'tarihli/tarihinde…' bağlamında. Geçersiz tarih (31.04.2024) ve yalnız ay/yıl ('Mart 2024') tarih üretmez."""
    out: list[date] = []
    found = [(m.start(), int(m.group(3)), int(m.group(2)), int(m.group(1))) for m in _DATE_RE.finditer(text)]
    found += [(m.start(), int(m.group(3)), _TR_MONTHS[tr_lower(m.group(2))], int(m.group(1)))
              for m in _DATE_TR_RE.finditer(text)]
    found += [(m.start(), int(m.group(3)), int(m.group(2)), int(m.group(1))) for m in _DATE_DASH_RE.finditer(text)]
    found += [(m.start(), int(m.group(1)), int(m.group(2)), int(m.group(3))) for m in _DATE_ISO_RE.finditer(text)]
    for m in _DATE_2Y_RE.finditer(text):
        if (_DATE_CTX_AFTER_RE.match(text, m.end())
                or _DATE_CTX_BEFORE_RE.search(text[max(0, m.start() - 24):m.start()])):
            yy = int(m.group(4))
            found.append((m.start(), 2000 + yy if yy <= 49 else 1900 + yy, int(m.group(3)), int(m.group(1))))
    for _, y, mo, d in sorted(found):
        try:
            dt = date(y, mo, d)
        except ValueError:
            continue
        if dt not in out:
            out.append(dt)
    return out


# --- Göreli tarihler (K25): "Ertesi gün … (EK-3)", "iki gün sonra …" -----------------------------------------------
# Atıf cümlesi kendi tarihini vermiyor ama bir önceki olaya göre gün söylüyorsa, tarih önceki metindeki SON açık tarihten
# türetilir ve eşleştirmeye ek ipucu olur (e-posta başlığındaki tarihle karşılaştırılır). Yalnız somut gün sayısı
# bilinen kalıplar: "birkaç gün sonra" gibi belirsiz ifadeler türetilmez.
_NUM_WORDS = {"bir": 1, "iki": 2, "üç": 3, "dört": 4, "beş": 5, "alti": 6, "yedi": 7, "sekiz": 8, "dokuz": 9, "on": 10}
_REL_NEXT_RX = re.compile(r"\bertesi\s+(?:gün|gece|sabah|akşam)\w*|\bsonraki\s+gün\w*|\bizleyen\s+gün\w*")  # "ertesi ay/yıl/hafta" +1 gün DEĞİL
_REL_SAME_RX = re.compile(r"\bayni\s+(?:gün|gece)\b")
_REL_N_RX = re.compile(r"\b(\d{1,2}|" + "|".join(_NUM_WORDS) + r")\s+(gün|hafta)\s+sonra\b")
_REL_LOOKBACK_PARAS = 3
_REL_MAX_CHARS = 1500


def _relative_dates(paras: list[str], infos: list) -> list[date]:
    """Atıf cümlelerindeki göreli gün ifadelerinden türetilen tarihler (açık tarihli cümleye dokunulmaz)."""
    out: list[date] = []
    for info in infos:
        sent = getattr(info, "sent", "") or ""
        f = _fold(sent)
        delta: Optional[int] = None
        if _REL_NEXT_RX.search(f):
            delta = 1
        elif _REL_SAME_RX.search(f):
            delta = 0
        else:
            m = _REL_N_RX.search(f)
            if m:
                n = int(m.group(1)) if m.group(1).isdigit() else _NUM_WORDS[m.group(1)]
                delta = n * (7 if m.group(2) == "hafta" else 1)
        if delta is None or parse_dates(sent):
            continue
        pi = info.ref.paragraph_index
        if not 0 <= pi < len(paras):
            continue
        cut = paras[pi].find(sent[:40]) if sent else -1
        cut = cut if cut >= 0 else info.ref.char_start
        before = "\n".join(paras[max(0, pi - _REL_LOOKBACK_PARAS):pi] + [paras[pi][:cut]])[-_REL_MAX_CHARS:]
        prior = parse_dates(before)
        if not prior:
            continue
        # parse_dates konum sırasıyla döner; son açık tarih olaylar zincirinin en yakın halkasıdır
        d = prior[-1] + timedelta(days=delta)
        if d not in out:
            out.append(d)
    return out


def _split_amount(num: str) -> tuple[str, Optional[str]]:
    """'85.000,50' / '9,000.50' / '85.000' / '9,000' / '85,5' -> (tam kısım rakamları, ondalık ya da None)."""
    if "," in num and "." in num:
        dsep: Optional[str] = "," if num.rfind(",") > num.rfind(".") else "."
    elif "," in num or "." in num:
        sep = "," if "," in num else "."
        parts = num.split(sep)
        dsep = None if (len(parts) > 2 or len(parts[-1]) == 3) else sep   # tek ayırıcı + 3 hane = binlik
    else:
        dsep = None
    if dsep:
        ip, dp = num.rsplit(dsep, 1)
        return re.sub(r"\D", "", ip), dp
    return re.sub(r"\D", "", num), None


def _fmt_amount(num: str, dec: Optional[str], cur: str) -> str:
    key = re.sub(r"\s+", " ", cur.lower())
    cur_n = {"₺": "TL", "$": "USD", "€": "EUR", "£": "GBP", "euro": "EUR", "avro": "EUR", "dolar": "USD",
             "try": "TL", "abd doları": "USD", "amerikan doları": "USD", "türk lirası": "TL"}.get(key, cur.upper())
    ip, dp = _split_amount(num)
    if dec is None and dp is not None:
        dec = dp
    s = f"{int(ip or 0):,}".replace(",", ".")
    if dec and int(dec) != 0:
        s += "," + dec
    return f"{s} {cur_n}"


# "145 USD'den daha düşük bir fiyata", "1.000 TL'nin altında": tutar bir karşılaştırma ölçütüdür, ekteki belgenin
# tutarı değil (ör. bir fatura yalnız ölçüt olarak anılır, atıf yapılan faturaların tutarı farklıdır).
_COMPARISON_AFTER_RE = re.compile(
    r"^\s*['’`]?\s*(?:[dt][ae]n|n[ıi]n|[ıi]n)?\s*(?:daha\s+)?"
    r"(?:düşük|yüksek|az\b|fazla|ucuz|pahalı|altında|altına|üzerinde|üstünde|aşağı|yukarı)", re.IGNORECASE)


_MULT = {"bin": 1000, "milyon": 1_000_000, "milyar": 1_000_000_000}


def parse_amounts(text: str, skip_comparisons: bool = False) -> list[str]:
    """Tutarlar '85.000 TL' / '12.500,75 TL' biçiminde. Okunan biçimler (K7): '85.000,00-TL', '85.000.-TL',
    '85.000,-TL', '₺85.000', '$9,000', '€1.250', '9,000 USD', '85 bin TL', '2 milyon TL'."""
    out: list[str] = []

    def skip(m) -> bool:
        return skip_comparisons and bool(_COMPARISON_AFTER_RE.match(text[m.end():m.end() + 40]))

    post: list[tuple[int, str]] = []
    spans: list[tuple[int, int]] = []
    for m in _AMOUNT_MULT_RE.finditer(text):
        if skip(m):
            continue
        mult = _MULT[tr_lower(m.group(3))]
        v = int(re.sub(r"\D", "", m.group(1))) * mult
        if m.group(2):
            v += int(m.group(2).ljust(2, "0")) * mult // 100
        if m.group(4):
            v += int(m.group(4))      # "3 bin 500 TL"
        post.append((m.start(), _fmt_amount(str(v), None, m.group(5))))
        spans.append(m.span())
    for m in _AMOUNT_RE.finditer(text):
        if re.search(r"\d-$", text[:m.start(1)]) and "-" in text[m.end(1):m.start(2)]:
            continue   # "12-2024-USD": tarih parçası, tutar değil
        if any(a <= m.start() < b for a, b in spans):
            continue   # "3 bin 500 TL": çarpanlı tutarın parçası
        if not skip(m):
            post.append((m.start(), _fmt_amount(m.group(1), None, m.group(2))))
    pre: list[tuple[int, str]] = []
    for m in _AMOUNT_PRE_RE.finditer(text):
        if not skip(m):
            pre.append((m.start(), _fmt_amount(m.group(2), m.group(3), m.group(1))))
    for m in _AMOUNT_SYM_RE.finditer(text):
        if not skip(m):
            pre.append((m.start(), _fmt_amount(m.group(2), m.group(3), m.group(1))))
    for _, a in sorted(post) + sorted(pre):
        if a not in out:
            out.append(a)
    return out


# --------------------------------------------------------------------------- #
# Çıkarım: delil listesi
# --------------------------------------------------------------------------- #


@dataclass
class _Item:
    para: int
    ordinal: int            # basılı numara ya da sıra
    tag_num: Optional[int]  # "EK-2: ..." biçimli maddelerde
    title: str
    span: Optional[tuple[int, int]]  # numara rakamlarının paragraf içi aralığı
    text: str
    tokens: set[str] = field(default_factory=set)
    title_off: Optional[int] = None   # K5: satır içi (başlıkla aynı paragraftaki) maddelerde başlığın paragraf içi konumu
    etiket: Optional[tuple[int, int, int]] = None   # sondaki kendi "(Ek-N)" etiketi: (paragraf, rakam başı, sonu)
    sira: Optional[int] = None        # etiketle tutan basılı sıra numarası: yeniden numaralamada o da yazılır


def _find_list(paras: list[str],
               atlanan: Optional[list[str]] = None) -> tuple[Optional[tuple[int, int]], list[_Item]]:
    """Dilekçede birden çok liste başlığı olabilir ("EKLER" + sonda "DELİLLER": tanık, bilirkişi…). Her başlığın
    listesi okunur; en çok belge maddesi içeren seçilir (eşitse sondaki — eski davranış)."""
    heads = [i for i, p in enumerate(paras) if _parse_heading(p, True) is not None]
    best: tuple[Optional[tuple[int, int]], list[_Item]] = (None, [])
    for head in heads:
        atl: list[str] = []
        rng, items = _scan_list(paras, head, atl)
        if items and len(items) >= len(best[1]):
            best = (rng, items)
            if atlanan is not None:
                atlanan[:] = atl
        elif not best[1] and atl and atlanan is not None:
            atlanan[:] = atl
    return best


_KENDI_ETIKET = (r"(?<![\wçğıöşü])(?:EK|Ek|ek|DELİL|Delil)\s*[-–—./:]?\s*(?:[Nn][Oo]\s*[.:]?\s*)?(\d{1,3})"
                 r"(?:\s*['’](?!s[ıiuü])[a-zçğıöşü]{1,4})?")
# madde sonundaki kendi etiketi: "… (Ek-1)", "… – Ek 2", "… (Ek-1'de sunulmuştur)", "… (Ek-1, Ek-2)"
_SON_ETIKET_RE = re.compile(
    r"\s*[-–—,:]?\s*(?P<ac>[(\[])?\s*" + _KENDI_ETIKET + r"(?:\s*(?:,|ve)\s*" + _KENDI_ETIKET.replace("(\\d{1,3})", r"\d{1,3}")
    + r")*(?:\s+olarak)?(?:\s+(?:sunul|ibraz|eklen|ektedir)[a-zçğıöşü]*)?\s*[)\]]?\s*[.;,]*\s*$")


def _son_etiket(title: str) -> Optional[re.Match]:
    """Maddenin KENDİ etiketi; "sözleşmenin Ek-2" (başkasının eki) değildir."""
    m = _SON_ETIKET_RE.search(title)
    if m is None or not title[:m.start()].strip():
        return None
    once = title[:m.start()].rstrip()
    if not m.group("ac") and re.search(r"(?:[ıiuü]n|['’]n?[ıiuü]n)$", tr_lower(once)):
        return None
    return m


def _etiketli_liste(paras: list[str], rng: Optional[tuple[int, int]],
                    items: list[_Item]) -> tuple[list[_Item], list[str]]:
    """Listede en az bir madde kendi ek etiketini taşıyorsa ek numarası ETİKETTİR: etiketsiz madde ek sayılmaz
    (belge adıysa ayrıca bildirilir). İstisna: "EKLER" başlığında basılı sıra etiketlerle tutuyorsa sıra sürer.
    Döner: (maddeler, etiketsiz olduğu için alınmayan belge adları)."""
    if rng is None:
        return items, []
    bulunan = {id(it): m for it in items if it.tag_num is None and (m := _son_etiket(it.title)) and int(m.group(2)) >= 1}
    if not bulunan and not any(it.tag_num is not None for it in items):
        return items, []
    etiketli = [it for it in items if id(it) in bulunan or it.tag_num is not None]
    h = _parse_heading(paras[rng[0]], True)
    sira_tutar = bool(h and h.ek_basligi) and all(
        it.ordinal == (it.tag_num if it.tag_num is not None else int(bulunan[id(it)].group(2))) for it in etiketli)
    for it in items:
        m = bulunan.get(id(it))
        if m is None:
            continue
        no = int(m.group(2))
        it.title = it.title[:m.start()].strip(" \t.;:,-–(")
        it.tokens = _tokens(it.title)
        it.tag_num = no
        sira = it.span if it.span and sira_tutar else None
        for j in range(it.para, rng[1] + 1):   # etiket devam satırında olabilir
            son = list(re.finditer(_KENDI_ETIKET, paras[j]))
            if son and any(int(x.group(1)) == no for x in son):
                x = next(x for x in reversed(son) if int(x.group(1)) == no)
                it.etiket = (j, x.start(1), x.end(1))
                break
        if sira is not None and it.etiket is not None:
            it.sira = it.ordinal
        it.ordinal = no
    if sira_tutar:
        return items, []
    atlanan = [it.title for it in items if it.tag_num is None and not _is_non_doc(it.title)]
    return etiketli, atlanan


_LEGAL_GROUND_RE = re.compile(r"(?<![a-zçğıöşü])(?:kanun\w*|tbk|hmk|tmk|ttk|iik|cmk|mevzuat|madde\w*|m\.\s*\d|"
                              r"sayılı|yönetmeli\w*|ilgili\s+hükümler|içtihat\w*)(?![a-zçğıöşü])", re.IGNORECASE)


def _is_legal_ground(title: str, combined: bool) -> bool:
    """"HUKUKİ SEBEPLER VE DELİLLER" gibi birleşik başlıklarda yasa maddesi sayılan maddeler belge değildir."""
    return combined and bool(_LEGAL_GROUND_RE.search(title)) and not _noun_keys(title)


_MADDE_ISARET_RE = re.compile(
    r"^\s*(?:(?:Madde|MADDE)\s*(?P<a>\d{1,3})\s*[-–—.:)]|(?P<b>\d{1,3})\s*§\s*[-–—.:)]?)\s*(?P<t>.+?)\s*$", re.DOTALL)


def _list_item_from_paragraph(paras: list[str], i: int, counter: int, ek_basligi: bool = False,
                              metin: Optional[str] = None) -> Optional[_Item]:
    """``metin``: devam satırları eklenmiş madde metni (ilk satırı ``paras[i]``)."""
    p = metin if metin is not None else paras[i]
    m = _ITEM_RE.match(p)
    if m:
        rest = m.group("t")
        g = next((x for x in ("p", "k", "n") if m.group(x)), None)
        ordinal = int(m.group(g)) if g else counter   # harf / roma / madde imi: sıra sayılır
        span = (m.start(g), m.end(g)) if g else None
        rest_off = m.start("t")
    else:
        rest, ordinal, span, rest_off = p.strip(), counter, None, 0
    mm = _MADDE_ISARET_RE.match(p) if not m else None   # "Madde 1 - …", "1§ …": işaret ada girmez
    if mm:
        g_no = "a" if mm.group("a") else "b"
        rest, ordinal, span, rest_off = mm.group("t").strip(), int(mm.group(g_no)), (mm.start(g_no), mm.end(g_no)), mm.start("t")
    tag_num = None
    title = rest
    mt = _ITEM_TAG_RE.match(rest)
    if mt:
        tag_num = int(mt.group(1))
        title = mt.group(2)
        span = (rest_off + mt.start(1), rest_off + mt.end(1))
        ordinal = tag_num
    title = title.strip(" \t.;:,-–")
    # EKLER başlıklı numaralı madde: avukat ona ek numarası vermiş; düşerse sonraki numaralar da kayar
    numarali = ek_basligi and m is not None and (span is not None or bool(m.group("h")))
    if ordinal < 1 or not title or (not numarali and _belge_degil(title, ek_basligi)):
        return None
    title = _notsuz(title)
    return _Item(i, ordinal, tag_num, title, span, p, _tokens(title))


def _inline_items(paras: list[str], i: int, rest: str, rest_off: int, counter: int,
                  combined: bool, ek_basligi: bool = False) -> tuple[list[_Item], int]:
    """Satır içi liste ("DELİLLER: 1- A 2- B", "DELİL LİSTESİ: A, B, C"): paragraf ``i`` içindeki maddeler. Numarasız
    maddelerde sıra yalnız BELGE maddelerini sayar (tanık, keşif… atlanır). Dönüş: (maddeler, yeni sayaç)."""
    out: list[_Item] = []
    pieces = _split_inline(rest, rest_off)
    for num, title, off, span in pieces or []:
        # Madde 4: "Ekler: EK-4 Dekont, EK-6 Fatura" -> madde kendi etiket numarasını taşıyorsa o numara kullanılır (paragraf
        # biçimli listelerdeki "EK-4: Dekont" ile aynı: tag_num, rakam aralığı, etiketsiz başlık). Etiketsiz madde: sıra.
        mt = _ITEM_TAG_RE.match(title) if num is None else None
        if mt and mt.group(2).strip(" 	.;:,-–"):
            etiket_no = int(mt.group(1))
            if etiket_no < 1:
                continue
            ttl = mt.group(2).strip(" 	.;:,-–")
            if (not ek_basligi and _belge_degil(ttl, ek_basligi)) or _is_legal_ground(ttl, combined):
                continue
            counter = max(counter, etiket_no)
            lead = len(mt.group(2)) - len(mt.group(2).lstrip(" 	.;:,-–"))
            out.append(_Item(i, etiket_no, etiket_no, ttl, (off + mt.start(1), off + mt.end(1)),
                             f"EK-{etiket_no} {ttl}", _tokens(ttl), title_off=off + mt.start(2) + lead))
            continue
        if (not (ek_basligi and num is not None) and _belge_degil(title, ek_basligi)) or _is_legal_ground(title, combined):
            continue
        title = _notsuz(title)
        if num is not None:
            if num < 1:
                continue
            ordinal = num
            counter = max(counter, num)
        else:
            counter += 1
            ordinal = counter
        raw = paras[i][span[0]:span[1]] if span else ""
        out.append(_Item(i, ordinal, None, title, span, f"{raw} {title}".strip() if raw else title,
                         _tokens(title), title_off=off))
    return out, counter


# Liste içine / sonuna düşen sayfa artığı: e-imza ve doğrulama dipnotu, UYAP satırları, adres altlığı, sayfa numarası.
# Atlanır (liste sürer: PDF'te dipnot listenin ortasına, sayfa sonuna düşebilir). ``_fold`` + ı->i metninde aranır.
_ARTIK_RE = re.compile(
    r"(?:elektronik\s+imza\s+ile\s+(?:imzalanmiştir|onaylanmiştir))|güvenli\s+elektronik\s+imza"
    r"|^\W*(?:bu\s+)?(?:belge|evrak)(?:\s*,)?\s.*(?:imzalanmiştir|doğrulama\s+kodu|sorgula\w*|adresinden|teyit\s+edil)"
    r"|^\W*(?:belge|evrak)\s*(?:no|numarasi|doğrulama)\s*[:=]"
    r"|^\W*(?:e-?imza\s+)?(?:(?:belge|evrak)\s+)?(?:doğrulama\s+(?:kodu|adresi)|sorgulama)\b|^\W*evrak\s*(?:sorgulama|doğrulama)\s*(?:[:=]|adres)"
    r"|adresinden\s+(?:erişil|ulaşil|sorgula|yapil|kontrol\s+edil|teyit)"
    r"|^\W*(?:adres|telefon|tel|faks|fax|gsm|e-?posta|e-?mail|kep(?:\s+adresi)?|mersis(?:\s+no)?|web|bilgi\s+için|irtibat)\s*[:=]"
    r"|(?:^|\s)(?:tel|telefon|faks|fax|gsm|mersis(?:\s+no)?)\s*[:=]\s*[\d(+][\d\s()+\-]{6,}"
    r"|(?:^|\s)(?:kep|e-?posta|e-?mail)\s*[:=]\s*\S+@"
    r"|^\W*(?:www\.|https?://)\S*\W*$"
    r"|^\W*ayrintili\s+bilgi|^\W*(?:işbu|bu)\s+(?:dilekçe|belge|evrak)\b.*(?:uyap|elektronik).*(?:gönderil|imzalan|oluşturul|sunul)"
    r"|^\W*(?:sayfa|sahife)\s*(?:no\s*:?\s*)?\d+(?:\s*[/\-]\s*\d+)?\W*$")
# Dilekçenin kapanışı: liste burada BİTER
_KAPANIS_RE = re.compile(
    r"^\W*saygi(?:lar)?(?:imizla|imla)\b"
    r"|^\W*yukarida\s+(?:arz|açikla|izah|belirtil|sayil)|^\W*(?:davaci|davali|müvekkil|vekili|müdahil)\s*:|^\W*ihtar\s*:"
    r"|^\W*(?:davaci|davali|müdahil)\b.{0,40}\bvekil(?:i|leri)\W*$|^\W*(?:davaci|davali)\s+vekil\w*\s+av\b")
# kapanış sözcüğüyle başlayan ama belge adı olan maddeler: "İmza sirküleri", "Talep yazısı"
_DURMAZ_RE = re.compile(r"^\W*(?:imza\w*\s+(?!av\b|sahib)[a-zçğiöşü]{3,}|talep\s+(?:yazi|formu)|tarihli\s)")
# tek başına taraf sıfatı ("Müşteki", "İstinaf eden davalı vekili", "Katılan vekili"): imza bloğu
_TARAF_SATIRI_RE = re.compile(
    r"^\W*(?:(?:istinaf|temyiz|itiraz)\s+(?:eden|yoluna\s+başvuran)\s+)?(?:(?:davaci|davali|müşteki|şikayetçi|şikâyetçi|katilan|"
    r"sanik|müdahil|alacakli|borçlu|başvuran|başvurucu|mağdur|suçtan\s+zarar\s+gören|ihbar\s+olunan)(?:\s*[-/]\s*|\s+|\b))+"
    r"(?:vekil(?:i|leri)?|müdafi(?:i)?|asil)?\W*$")
_AVUKAT_SATIRI_RE = re.compile(r"^\W*Av\.\s*(?:[A-ZÇĞİÖŞÜ][\wÇĞİÖŞÜçğıöşü]*\s*){1,4}\W*$")


_ISTEM_FIILI_RE = re.compile(r"(?:arz|talep)(?:\s+(?:ve|ile)\s+(?:arz|talep))?\s+(?:ederim|ederiz|olunur)|(?<![a-zçğiöşü])ist(?:eriz|emekteyiz|iyoruz)")
# delil toplama isteği ("celbi talep olunur"): kapanış değil, listenin parçası
_DELIL_ISTEGI_RE = re.compile(r"celb|getirt|müzekkere|incelen|keşif|bilirkişi|dinlen")
_PAREN_RE = re.compile(r"\([^()]*\)")
# başlıktan hemen sonraki satırın kapanış sayılması için satırın böyle başlaması gerekir
_KAPANIS_BASI_RE = re.compile(r"\W*(?:arz|saygi|yukari|açikla|davaci|davali|vekil|ihtar|talep|bu\s+neden|sonuç|netice|gereğini)")


def _kapanis(p: str) -> bool:
    """Satırın KENDİSİ istem / kapanış cümlesi mi (parantez içi notlar ve delil istekleri sayılmaz)."""
    f = _PAREN_RE.sub(" ", _fold(p).replace("ı", "i")).strip()
    if _KAPANIS_RE.search(f):
        return True
    if not _ISTEM_FIILI_RE.search(f) or _DELIL_ISTEGI_RE.search(f):
        return False
    return bool(re.search(r"karar|kabul|redd|nedenler|gerekçe|sayg|gereğ|hükm|tahsil|iptal", f)
                or _KAPANIS_BASI_RE.match(f) or len(f.split()) <= 3)


# madde sonundaki parantezli not: başlık kapak sayfasına ve dosya adına gider
_MADDE_NOTU_RE = re.compile(
    r"\s*\(\s*[^()]*?(?<![a-zçğıöşü])(?:ekte|ekde|ekindedir|ektedir|talep\s+olun|celb|getirt|müzekkere|incelen|mevcut|"
    r"sunul|sunulacak|ibraz\s+edil|dosya(?:sın)?da(?:dır)?(?![a-zçğıöşü]))[^()]*\)\s*\.?", re.IGNORECASE)


def _notsuz(baslik: str) -> str:
    temiz = _MADDE_NOTU_RE.sub("", baslik).strip(" \t.;:,-–")
    return temiz or baslik


def _liste_artigi(p: str) -> bool:
    if not any(c.isalpha() for c in p):
        return True   # yalnız noktalama / sayı / tarih
    return bool(_ARTIK_RE.search(_fold(p).replace("ı", "i")))


_TEKIL_BELGE_RE = re.compile(r"suret|[oö]rne|vek[aâ]letname|nüfus|kimlik|dekont|makbuz")


# --- liste yapısı: işaretli listede yeni madde aynı tür işareti taşır ------------------------------------------------
_ISARETLER = (
    ("ek", re.compile(r"\(?\s*(?:ek|delil)\s*[-–—./:]?\s*(?:no\s*[.:]?\s*)?\d", re.IGNORECASE)),
    ("num", re.compile(_NUM_ISARET)),
    ("harf", re.compile(r"(?:" + _HARF_ISARET + r")\s")),
    ("mad", re.compile(r"[•·▪◦*\-–—]")),
)
# belge adında geçebilecek sözcükler (``_fold`` + ı->i metninde); tek başına eksik kalmasın diye geniş tutulur
_BELGE_SOZ_RE = re.compile(
    r"(?<![a-zçğiöşü])(?:diploma|mal\s+beyan)|"
    r"sözleşme|ihtar|fatura|dekont|makbuz|senet|senedi|vekaletname|vekâletname|rapor|tutana|posta|yazi|mesaj|protokol|ilam|"
    r"tapu|irsaliye|sipariş|teklif|bordro|defter|ekstre|fotoğraf|ihbar|tespit|belge|karar|ekran|kayit|kayd|mütalaa|"
    r"müzekker|sertifika|poliçe|beyanname|kroki|ruhsat|ekspertiz|mektu|analiz|liste|döküm|cetvel|dosya|evrak|tablo|örne|"
    r"suret|görüntü|görsel|hareket|özet|çikti|sirkü|sicil|fiş|dilekçe|kamera|(?<![a-z])cd(?![a-z])|delil|tanik|bilirkişi|"
    r"keşif|yemin|isticvap|her\s+türlü|sair|kimlik|nüfus|ilmühaber|mazbata|parça|hesap|ödeme|resmi|resim|harç|çek(?![a-z])|"
    r"bono|şerh|levha|puantaj|[a-zçğiöşü]{2}name(?![a-zçğiöşü])|makine|ölçüm|proje|plan(?![a-z])|bilgi|form|onay|izin|ceza|tebli|davetiye|sms|whatsapp|video|ses\s")
_BELGE_DEGIL_RE = re.compile(
    r"(?<![a-zçğiöşü])(?:a\.?\s?ş\.?|ltd\.?|şti\.?|hukuk\s+(?:ve\s+\S+\s+)?bürosu|avukatlik\s+(?:bürosu|ortakliği)|"
    r"mah\.|mahallesi|cad\.|caddesi|sok\.|sokak|sk\.|bulvari|plaza|apt\.|kat\s*:|katip|kâtip|hâkim|hakim|nüsha|"
    r"nedenlerle|gerekçelerle)(?![a-zçğiöşü])|^\W*(?:davaci|davali|vekili|müvekkil|sayin)(?![a-zçğiöşü])")


def _isaret(p: str) -> Optional[str]:
    t = p.lstrip()
    return next((ad for ad, rx in _ISARETLER if rx.match(t)), None)


_UST_VERI_ETIKETI_RE = re.compile(
    r"(?:(?:.*(?<![a-zçğiöşü]))?(?:no|sayi(?:si)?|not|uyarisi)|(?:davaci|davali|müdahil)(?:\s+vekili)?|vekili|vekil|müvekkil|"
    r"adres|konu|telefon|tel|faks|e-?posta|kep|mersis(?:\s+no)?|mahkeme(?:si)?|sayin|imza|ilgi|hazirlayan|sunan|ihtar|"
    r"dikkat|açiklama|(?:vekil|taraf|davaci|davali|büro)\s+bilgileri)")


def _etiketli_not(p: str) -> bool:
    """"NOT: …", "Dosya No: …", "DAVACI: …": üst veri etiketi. "Tapu Kaydı: …", "Sözleşme: …" gibi satırlar maddedir."""
    m = re.match(r"\s*\W{0,3}([^:]{1,30}):\s*\S", p)
    return bool(m) and bool(_UST_VERI_ETIKETI_RE.fullmatch(_fold(m.group(1)).replace("ı", "i").strip(" .-")))


def _belge_adi_gibi(p: str) -> bool:
    """İşaretsiz listede satır bir madde olabilir mi: kişi / şirket / büro adı, adres, cümle, "Etiket: değer" değil."""
    f = _fold(p).replace("ı", "i")
    p = _PAREN_RE.sub(" ", p).strip() or p
    words = p.split()
    if _etiketli_not(p):
        return False
    if _BELGE_SOZ_RE.search(f) or re.match(r"\s*[^:]{1,30}:\s*\S", p):
        return True
    if _BELGE_DEGIL_RE.search(f):
        return False
    if len(words) >= 5 and p.rstrip().endswith(".") and _VERB_END_RE.search(_fold(words[-1].strip(".,;:"))):
        return False
    # 2-4 büyük harfli sözcük: kişi adı
    return not (2 <= len(words) <= 4 and all(re.fullmatch(r"[A-ZÇĞİÖŞÜ][a-zçğıöşüA-ZÇĞİÖŞÜ.]*", w) for w in words))


# sonuç ve istem satırı: numaralı olsa da ek listesinin maddesi değildir
_ISTEM_RE = re.compile(r"(?:kabulüne|reddine|tahsiline|iptaline|tespitine|hükmedilmesine|yükletilmesine|birakilmasina|"
                       r"karar\s+verilmesi)")


def _istem_maddesi(duz: str) -> bool:
    """İstem sözcüğü cümlenin SONUNDA (ya da "karar verilmesi") ise istem. "Hizmet tespitine esas tanık listesi",
    "Tapu iptaline konu resmi senet" belgedir: sözcük ardından gelen adı niteler."""
    return any(m.group(0).startswith("karar") or re.match(r"\W*(?:$|(?:karar|ve|ile)(?![a-zçğiöşü]))|\s*,", duz[m.end():])
               for m in _ISTEM_RE.finditer(duz))


# satır yarım kalmış: tamlayan ("Müdürlüğü'nün"), ortaç ("verdiği") ya da bağlayıcı sözcükle bitiyor
_YARIM_SON_RE = re.compile(r"(?:n[ıiuü]n|['’]n?[ıiuü]n|(?<![a-zçğiöşü])(?:verdiği|yazdığı|gönderdiği|düzenlediği|sunduğu|"
                           r"ilişkin|ait|dair|tarihli|sayili|numarali|olan|ile|ve))$")
_TARIH_ILE_BASLAR_RE = re.compile(r"\s*" + _TARIH_BASI)


def _devam_satiri(onceki: str, p: str) -> bool:
    """Önceki maddenin kırılmış devamı mı: küçük harfle / tarihle başlıyor ya da önceki satır yarım kalmış."""
    o = onceki.rstrip()
    return (p.lstrip()[:1].islower() or bool(_TARIH_ILE_BASLAR_RE.match(p)) or o.endswith((",", "-", "–", "("))
            or bool(_YARIM_SON_RE.search(_fold(o).replace("ı", "i"))) or o.count("(") > o.count(")"))


def _devam_topla(paras: list[str], i: int) -> tuple[str, int]:
    """``i``. paragraftaki maddenin devam satırlarını ekler: (madde metni, son tüketilen paragraf)."""
    metin, son, onceki = paras[i], i, paras[i]
    for j in range(i + 1, len(paras)):
        q = paras[j]
        if not q.strip():
            break
        f = _fold(q).replace("ı", "i")
        if (_isaret(q) or len(q) > 200 or _liste_artigi(q) or _parse_heading(q, True) is not None or _etiketli_not(q)
                or _kapanis(q) or _BELGE_DEGIL_RE.search(f) or _TARAF_SATIRI_RE.match(f)
                or any(tr_upper(q).strip().startswith(x) for x in _STOP_PREFIXES) or not _devam_satiri(onceki, q)):
            break
        metin, son, onceki = f"{metin.rstrip()} {q.strip()}", j, q
    return metin, son


def _satir_bicimi(p: str) -> str:
    """Tanınmayan bir satır başı işareti ("Madde 1 -", "1§" …) varsa kalıbı ("a #%"); yoksa ""."""
    m = re.match(r"\s*([^\w\s]{0,2}(?:[^\W\d_]{1,6}\s?)?\d{1,3}\s?[^\w\s]{1,3}|[^\w\s]{1,3}(?=\s))", p)
    return re.sub(r"\d+", "#", re.sub(r"[^\W\d_]+", "a", m.group(1))) if m else ""


def _atlanan_ekle(atlanan: Optional[list[str]], p: str) -> None:
    """Liste boş kalmasın diye sessiz geçilmeyen satır: belge adı taşıyorsa uyarıya yazılır."""
    f = _fold(p).replace("ı", "i")
    if atlanan is not None and len(p) <= 150 and _BELGE_SOZ_RE.search(f) and not _is_non_doc(p) and not _etiketli_not(p) \
            and not _BELGE_DEGIL_RE.search(f):
        atlanan.append(p.strip())


# "liste sessizce kaybolmasın": başlığa benzeyen kısa satır + altında belge adlı kısa satırlar, ama hiç ek okunamadı
_SUPHELI_KOK_RE = re.compile(r"(?<![a-zçğiöşü])(?:ek|eklen[a-zçğiöşü]*|ekler[a-zçğiöşü]*|ekli[a-zçğiöşü]*|ekte[a-zçğiöşü]*|ilişik[a-zçğiöşü]*|"
                             r"delil[a-zçğiöşü]*|ispat[a-zçğiöşü]*|isbat)(?![a-zçğiöşü])")


def _supheli_basliklar(paras: list[str]) -> list[str]:
    def duz(t: str) -> str:
        return re.sub(r"(?<![a-zçğiöşü])ek\s*['’`´]\s*(?=ler|i)", "ek", _fold(t).replace("ı", "i")).strip()

    def cumle(t: str) -> bool:
        son = t.split()[-1].strip(".,;:()")
        return bool(_VERB_END_RE.search(_fold(son))) or bool(_ISTEM_FIILI_RE.search(duz(t)))

    out: list[str] = []
    dolu = [p.strip() for p in paras if p.strip()]
    for i, p in enumerate(dolu):
        if len(p) > 50 or len(p.split()) > 6 or p.endswith((".", ",", ";")) or not p[:1].isupper() \
                or not _SUPHELI_KOK_RE.search(duz(p)) or cumle(p) or re.search(r"\d\s*$", p):
            continue
        belge = [q for q in dolu[i + 1:i + 5] if len(q) <= 90 and _BELGE_SOZ_RE.search(duz(q)) and not _is_non_doc(q)
                 and not _etiketli_not(q) and not _BELGE_DEGIL_RE.search(duz(q)) and not (q.endswith(".") and cumle(q))
                 and not _SUPHELI_KOK_RE.fullmatch(duz(q))]
        if len(belge) >= 2:
            out.append(p)
    return out


def _liste_suruyor(paras: list[str], i: int) -> bool:
    """Kişi adına benzeyen kısa satır ("Kesinleşme Şerhi") ardından belge maddesi geliyorsa listenin maddesidir;
    imza bloğundaki ad listenin SONUNDADIR."""
    p = paras[i]
    if len(p.split()) > 4 or _BELGE_DEGIL_RE.search(_fold(p).replace("ı", "i")) or ":" in p:
        return False
    q = next((x for x in paras[i + 1:] if x.strip()), "")
    f = _fold(q).replace("ı", "i")
    return bool(q and _BELGE_SOZ_RE.search(f) and not _etiketli_not(q) and not _BELGE_DEGIL_RE.search(f)
                and not _kapanis(q) and _belge_adi_gibi(q))


def _scan_list(paras: list[str], head: int, atlanan: Optional[list[str]] = None,
               yapisal: bool = True) -> tuple[Optional[tuple[int, int]], list[_Item]]:
    """``yapisal=False``: işaret yapısına bakmayan yol (yapısal kural listeyi tek maddeye düşürürse)."""
    items: list[_Item] = []
    last = head
    counter = 0
    h0 = _parse_heading(paras[head], True)
    ek_b = bool(h0 and h0.ek_basligi)
    combined = bool(re.search(r"hukuki\s+(?:sebep|neden)", _fold(paras[head])))
    if h0 is not None and h0.rest:
        its, counter = _inline_items(paras, head, h0.rest, h0.rest_off, counter, combined, ek_b)
        items.extend(its)
    tip: Optional[str] = None if yapisal else "yok"   # ilk maddenin işaret türü; "yok" = işaretsiz liste
    tuketilen = head            # devam satırı olarak maddeye eklenmiş son paragraf
    bicimler: list[str] = []    # atlanan satırların tanınmayan işaret kalıpları
    ara = 0                     # son maddeden bu yana atlanan satır sayısı
    son_no = 0                  # son işaretli maddenin numarası
    for i in range(head + 1, len(paras)):
        p = paras[i]
        if not p.strip() or i <= tuketilen:
            continue
        if _liste_artigi(p):
            continue
        up = tr_upper(p).strip()
        hd = _parse_heading(p, True)
        if hd is not None:
            last = i
            tip, ara, son_no = None if yapisal else "yok", 0, 0
            if hd.rest:
                its, counter = _inline_items(paras, i, hd.rest, hd.rest_off, counter, False, hd.ek_basligi)
                items.extend(its)
            continue
        onek = any(up.startswith(s) for s in _STOP_PREFIXES) and not _DURMAZ_RE.match(_fold(p).replace("ı", "i"))
        ilk = not items and counter == 0   # başlıktan hemen sonraki satır: yanlış kapanış bütün listeyi yok eder
        if (onek or (_kapanis(p) and (not ilk or _KAPANIS_BASI_RE.match(_fold(p).replace("ı", "i"))))
                or (tip in (None, "yok") and (_AVUKAT_SATIRI_RE.match(p)
                                              or _TARAF_SATIRI_RE.match(_fold(p).replace("ı", "i"))))):
            if ilk and not onek:
                _atlanan_ekle(atlanan, p)
            break
        isaret = _isaret(p)
        if tip is None and isaret is not None:
            tip = isaret
        if tip not in (None, "yok"):
            duz = _PAREN_RE.sub(" ", _fold(p).replace("ı", "i"))
            if isaret is not None and _istem_maddesi(duz) and not _DELIL_ISTEGI_RE.search(duz):
                break
            if isaret == tip or isaret == "ek":
                nm = re.match(r"\s*(\d{1,3})", p)
                no = int(nm.group(1)) if isaret == "num" and nm else 0
                if ara and no and son_no and not son_no < no <= son_no + 2:
                    break   # araya metin girmiş ve numara sürmüyor: başka bir numaralı bölüm
                ara, son_no = 0, no or son_no
                metin, tuketilen = _devam_topla(paras, i)
                counter += 1
                it = _list_item_from_paragraph(paras, i, counter, ek_b, metin)
                last = tuketilen
                if it is not None and not _is_legal_ground(it.title, combined):
                    items.append(it)
                continue
            else:
                if atlanan is not None and len(p) <= 90 and not _etiketli_not(p) \
                        and _BELGE_SOZ_RE.search(_fold(p).replace("ı", "i")) and _belge_adi_gibi(p) \
                        and not _BELGE_DEGIL_RE.search(_fold(p).replace("ı", "i")) \
                        and not _VERB_END_RE.search(_fold(p.split()[-1].strip(".,;:"))) \
                        and not _AVUKAT_SATIRI_RE.match(p) and not re.search(r"(?<!\w)Av\.", p):   # imza satırı
                    atlanan.append(p.strip())
                if len(p) > 450:
                    break
                ara += 1
                if isaret is None:
                    bicimler.append(_satir_bicimi(p))
                continue
        elif isaret is None and not _belge_adi_gibi(p) and not _liste_suruyor(paras, i):
            if not items and p.rstrip().endswith(":"):
                continue
            if ilk:
                _atlanan_ekle(atlanan, p)
            break
        m = _ITEM_RE.match(p)
        # Uzun numarasız paragraf listeyi bitirir; yalnız liste kısa maddelerle başlamışsa otomatik numaralı uzun bir
        # madde sayılır. Başlığın hemen altındaki düz metin ('… Asliye Hukuk …
        # ihtiyati haciz dosyası ve …') liste değildir.
        if m is None and (len(p) > 450 or (len(p) > 150 and not items)):
            break
        # K5/S20: başlığın hemen altındaki TEK satırlık virgüllü liste ("Kira sözleşmesi, ihtarname, tanık.")
        if m is None and not items and counter == 0:
            seps = p.count(",") + p.count(";")
            nxt = next((paras[j] for j in range(i + 1, len(paras)) if paras[j].strip()), "")
            alone = (not nxt or _parse_heading(nxt) is not None or tr_upper(nxt).strip().startswith(_STOP_PREFIXES)
                     or (_ITEM_RE.match(nxt) is None and len(nxt) > 150))
            if (seps >= 2 or (seps == 1 and alone)) and len(p) <= 450:
                its, ncount = _inline_items(paras, i, p, 0, counter, combined, ek_b)
                if its:
                    items.extend(its)
                    counter = ncount
                    last = i
                    tip = "yok"
                    continue
        if tip is None:
            tip = "yok"
        counter += 1
        it = _list_item_from_paragraph(paras, i, counter, ek_b)
        last = i
        if it is None:
            continue
        if _is_legal_ground(it.title, combined):
            continue
        items.append(it)
    if yapisal and len(items) <= 1 and any(b and bicimler.count(b) >= 2 for b in bicimler):
        if atlanan is not None:
            atlanan.clear()
        return _scan_list(paras, head, atlanan, yapisal=False)
    if h0 is not None and h0.suz and tip in (None, "yok") and not any(it.span or _noun_keys(it.title) or _TEKIL_BELGE_RE.search(_fold(it.title))
                                               or (len(it.title.split()) <= 6 and _piece_sane(it.title)
                                                   and _BELGE_SOZ_RE.search(_fold(it.title).replace("ı", "i")))
                                               for it in items):
        return None, []   # "Ek: Davalının cevabı" gibi: ne numara ne belge adı -> liste değil
    while items and _belge_degil(items[-1].title, ek_b):
        items.pop()
    if not items:
        return None, []
    return (head, last), items


# --------------------------------------------------------------------------- #
# Çıkarım: satır içi etiketler ve doğal dil atıfları
# --------------------------------------------------------------------------- #


@dataclass
class _RefInfo:
    ref: AnnexReference
    keys: set[str]
    tokens: set[str]
    hint: str = ""
    sent: str = ""
    family: str = "e"   # K6: "e" = Ek numara ailesi, "d" = Delil/Belge ailesi
    yeni_kabul: bool = False   # "N numaralı ekte" biçimiyle kendiliğinden kabul edilen atıf


def _scan_tags(text: str, para_idx: int, include_foreign: "bool | set[tuple[int, int]]" = False,
               foreign: Optional[list[AnnexReference]] = None, petition_type: Optional[str] = None,
               skip_family: Optional[str] = None, onceki_son: int = 0) -> list[_RefInfo]:
    """``include_foreign``: başka belgenin eki gibi görünen atıfları da ek say — True (hepsi) ya da kullanıcının
    'bu dilekçenin eki' dediği atıfların {(paragraf, karakter)} kümesi. Diğerleri ``foreign`` listesine eklenir.
    ``skip_family`` (K6): bu numara ailesinin etiketleri atlanır (aynı dilekçede "Delil N" ile "Ek N" birlikte
    geçiyorsa Delil ailesi kural yolundan çıkar; K3 ağı onları aday olarak sorar).
    ``onceki_son`` (P1/S25): önceki dilekçenin son ek numarası N. N>0 iken numarası <=N olan atıflar ("önceki
    dilekçemiz ekinde sunulan EK-3") bu dilekçenin eki sayılmaz; ``foreign`` listesine (sorulacak) düşer."""
    out: list[_RefInfo] = []
    tag_starts = [x.start() for x in _TAG_RE.finditer(text)]
    pos = 0
    while True:
        m = _TAG_RE.search(text, pos)
        if not m:
            break
        ordinal = tag_starts.index(m.start()) if m.start() in tag_starts else -1
        if not _tag_is_credible(text, m, petition_type):
            pos = m.end()
            continue  # "ek 3 gün süre" gibi bağlamsız küçük harf kullanım atıf değildir
        fam = _tag_family(m)
        if _unit_follows(text, m.end(), _tag_strong(m)) or _is_ek_name(text, m) or _label_extra_unit(text, m, fam):
            pos = m.end()
            continue  # "Ek 3 gün", "Ek 2 adet", "Kanunun Ek 2. maddesi", "1 numaralı ek protokol": atıf değil
        if _sifat_ek(text, m, m.start(), m.start(1), m.end()) or _ek_ad_parcasi(text, m.start(), m.end()):
            pos = m.end()
            continue  # "Ek 2. kat inşaatı", "ek 3 daire": "ek" sıfat
        if skip_family is not None and fam == skip_family:
            pos = m.end()
            continue
        toks, links = _collect_group(text, m, fam)
        cur_end = toks[-1][2]
        pos = cur_end
        s0, e0 = _sentence_bounds(text, m.start())
        sent = text[s0:e0].strip()
        if s0 > 0 and _needs_prev_sentence(sent):
            # "… liman bekleme ücreti 5.764,00 ABD Doları. Anılan zarar kalemine ilişkin faturalar Ek-6 …": tutar,
            # tarih ve konu önceki cümlede; bağlama katılır (başlık yine atıf cümlesinden çıkar)
            p0, _ = _sentence_bounds(text, max(0, s0 - 2))
            if not _is_heading_line(text[p0:s0]):
                sent = text[p0:e0].strip()
        prev_end = max((pm.end() for pm in _TAG_RE.finditer(text, s0, m.start())), default=s0)
        window = re.sub(r"^\s*\d{1,3}[.)]\s*", "", text[prev_end:m.start()]).lstrip(") ,;").rstrip(" (")
        wwords = window.split()[-7:]
        wtext = " ".join(wwords)
        keys = _noun_keys(wtext)
        toks_set = _tokens(wtext)
        single = len(toks) == 1
        items: list[tuple[int, int, int, str]] = []  # num, start, end, raw
        if single:
            num, a, b = toks[0]
            hint = ""
            # "(EK-1: Fatura)", "(Bkz. EK-1; 15.06.2022 Tarihli Bilirkişi Raporu, s. 8)" -> başlık etiketten sonra
            opened = a > 0 and (text[a - 1] in "([" or _BKZ_BEFORE_RE.search(text[max(0, a - 14):a]))
            if opened:
                mh = re.match(r"\s*[:;,\-–]\s*([^)\]\n]{2,420})[)\]]", text[b:])
                if mh:
                    hint = _PAGE_SUFFIX_RE.sub("", mh.group(1)).strip()
                    if len(hint) > 400:  # başlık kesilmez (ör. "...tarihli Cevap Dilekçesi" kaybolmasın)
                        hint = hint[:400].rsplit(" ", 1)[0] + "…"
                    keys |= _noun_keys(hint)
                    toks_set |= _tokens(hint)
                elif (text[b:b + 1] == ")" and text[a - 1] == "(") or (text[b:b + 1] == "]" and text[a - 1] == "["):
                    a, b = a - 1, b + 1
            items.append((num, a, b, text[a:b]))
        else:
            hint = ""
            keys, toks_set = set(), set()  # çoklu atıf belge bilgisi taşımaz
            for k, (num, a, b) in enumerate(toks):
                items.append((num, a, b, text[a:b]))
                if k > 0 and links[k - 1] == "range" and 1 < num - toks[k - 1][0] <= 150:
                    for mid in range(toks[k - 1][0] + 1, num):
                        items.append((mid, toks[k - 1][2], toks[k - 1][2], ""))
        items = [x for x in items if x[0] >= 1]   # "EK-0" ek üretmez (uyarı: _sifir_var)
        if not items:
            continue
        keep = include_foreign is True or (isinstance(include_foreign, (set, frozenset))
                                           and (para_idx, ordinal) in include_foreign)
        if not keep and onceki_son > 0:
            eski = [x for x in items if x[0] <= onceki_son]
            if eski:
                log.info("Önceki dilekçenin numaralı eki gibi görünüyor, sorulacak: paragraf %d, %d atıf", para_idx, len(eski))
                if foreign is not None:
                    for num, a, b, raw in eski:
                        foreign.append(AnnexReference(
                            kind=ReferenceKind.INLINE_TAG, raw_text=raw, annex_number=num, paragraph_index=para_idx,
                            char_start=a, char_end=b, context=sent, method=ExtractionMethod.REGEX))
                items = [x for x in items if x[0] > onceki_son]
                if not items:
                    continue
        if not keep and _is_foreign_tag(text, m.start(), m.end(), petition_type):
            # Gizlilik: günlüğe dilekçe metni yazılmaz, yalnız konum/sayı (12.11 tam paket bulgusu)
            log.info("Başka belgenin eki gibi görünüyor, sorulacak: paragraf %d, %d atıf", para_idx, len(items))
            if foreign is not None:
                for num, a, b, raw in items:
                    foreign.append(AnnexReference(
                        kind=ReferenceKind.INLINE_TAG, raw_text=raw, annex_number=num, paragraph_index=para_idx,
                        char_start=a, char_end=b, context=sent, method=ExtractionMethod.REGEX))
            continue  # "Dava Dilekçemize Ek-16", "raporunun Ek-2'si": varsayılan olarak bu dilekçenin eki değil
        for num, a, b, raw in items:
            ref = AnnexReference(
                kind=ReferenceKind.INLINE_TAG, raw_text=raw, annex_number=num, paragraph_index=para_idx,
                char_start=a, char_end=b, context=sent, method=ExtractionMethod.REGEX,
            )
            out.append(_RefInfo(ref, keys, toks_set, hint, sent, fam))
    return out


# Başka bir belgeye ait ek atfı: belge adı yönelme/-in hâlinde hemen etiketin önünde
# ("Dava Dilekçemize Ek-16", "Cevap Dilekçesinin EK-3'ü", "Bilirkişi Raporuna Ek 2", "… tarihli dilekçemiz ekinde EK-5").
_DOC_NOUN = (r"(?:dilekçe|layiha|rapor|tutanağ|tutanak|beyan|ihtarname|müzekkere|cevab|karar|yazı|başvuru|"
             r"tensip|bilirkişi\s+rapor|dosya)")
# K2: sözleşme / mevzuat benzeri belge adları ("Sözleşmenin Ek-2'si", "Teknik Şartnamenin Ek-3'ünde", "Poliçenin Ek-1'i",
# "Protokolün EK-A'sı", "İhale Dokümanının Ek-6'sı", "Mutabakat Zaptının Ek-3'ü"). Bunlar YALNIZ parantezsiz, adın
# -in/-e hâlinde HEMEN etiketin önünde durduğunda (ya da açık "ekinde/eki" sözcüğüyle) başka belgenin eki sayılır:
# "kira sözleşmesinin (EK-1) 3. maddesi" belgenin kendisinin ek olduğunu gösterir ve BU dilekçenin ekidir.
_DOC_NOUN_X = (r"(?<![a-zçğıöşü])(?:sözleşme|şartname|protokol|poliçe|yönetmeli[kğ]|tebli[ğg]|kanun|genelge|talimat|"
               r"tüzü[kğ]|kararname|doküman|teklif|mutabakat|zapt|zabıt|anlaşma|mevzuat|şartlar|mukavele|taahhütname|"
               r"yönerge|tarife|mektu[pb]|vekalet\s?name|vekâlet\s?name|ibraname|kontrat)")
_CASE_X = r"(?:mizin|nizin|sinin|sının|sunun|sünün|nin|nın|nun|nün|in|ın|un|ün|ye|ya|e|a|ne|na|ine|ına|une|üne)"
# S3: özel belge adı kesme işaretiyle ayrılabilir ("Hizmet Sözleşmesi'nin Ek-2'si", "Şartname'nin", "Protokolü’nün"; ', ’, ʼ, `, ´)
_AP = r"['’ʼ`´]?"
_EK_WORD = r"ek(?:i|inde|indeki|ine|leri|lerinde|lerindeki|lerinden|ler\w*|li)"
_FOREIGN_X_RE = re.compile(_DOC_NOUN_X + r"[a-zçğıöşü]*?" + _AP + _CASE_X + r"\s*$")
# P4/İş 2b: "sözleşmenin ve eklerinin Ek-2", "sözleşme ve eki Ek-2" (ve), "sözleşmenin eki olan Ek-2" (olan/sayılan),
# "kira sözleşmesine ek Ek-2" (yönelme hâli + çıplak "ek" = o belgeye ek; parantez kabul edilmez)
_FOREIGN_X_EK_RE = re.compile(_DOC_NOUN_X + r"[a-zçğıöşü]*?" + _AP + r"(?:" + _CASE_X + r"|si|sı|su|sü)?(?:\s+ve)?\s+" + _EK_WORD
                              + r"(?:\s+(?:sunulan|eklenen|yer\s+alan|bulunan|olan|sayılan))?\s*[(:\-–]?\s*$"
                              r"|" + _DOC_NOUN_X + r"[a-zçğıöşü]*?" + _AP + r"(?:ye|ya|ine|ına|une|üne|ne|na|e|a)\s+ek\s*[:\-–]?\s*$"
                              # "sözleşmenin ayrılmaz parçası olan Ek-2"
                              r"|" + _DOC_NOUN_X + r"[a-zçğıöşü]*?" + _AP + r"(?:" + _CASE_X + r"|si|sı|su|sü)?\s+ayrılmaz\s+(?:bir\s+)?"
                              r"parça\w*\s+(?:olan|sayılan)\s*[:\-–]?\s*$")
# İş 2b: "sözleşmedeki Ek-2", "protokolde yer alan Ek-3", "raporundaki Ek-3'e", "sözleşmesinde bulunan Ek-2": belge adı +
# bulunma hâli (+ yer alan/bulunan) HEMEN etiketin önünde = o belgenin içindeki ek (parantez kabul edilmez)
_FOREIGN_LOC_RE = re.compile(
    r"(?<![a-zçğıöşü])(?:sözleşme|şartname|protokol|poliçe|yönetmeli[kğ]|tebli[ğg]|kanun|genelge|talimat|tüzü[kğ]|"
    r"kararname|doküman|teklif|mutabakat|zapt|zabıt|anlaşma|mukavele|taahhütname|yönerge|tarife|rapor|ihtarname|"
    r"tutanak|tutanağ|müzekkere)[a-zçğıöşü]*?" + _AP + r"(?:nde|nda|de|da|te|ta)(?:ki)?(?:\s+(?:yer\s+alan|bulunan|mevcut|görülen))?"
    r"\s*[:\-–]?\s*$")
# belirtisiz tamlama: "İhale Uygulama Yönetmeliği Ek-4'te", "Teknik Şartname Ek-3'ün" — yalnız mevzuat/şartname türü adlar
# ve etiketin kendisi hâl eki taşıyorsa ("kira sözleşmesi Ek-1 olarak" gibi kendi ekleri karıştırılmaz)
_FOREIGN_REG_BARE_RE = re.compile(r"(?<![a-zçğıöşü])(?:yönetmeli[kğ]|şartname|tebli[ğg]|genelge|talimat|tüzü[kğ]|"
                                  r"kararname|kanun)[a-zçğıöşü]{0,6}(?:['’ʼ`´][a-zçğıöşü]{1,6})?\s*$")
# Dilekçe kendisini çoğu zaman niteleme olmadan anar ("dilekçemize ek", "delil listemize ek", "işbu dilekçemize
# ek"): bunlar BU dilekçenin ekidir. Başka bir dilekçeyi gösteren niteleme varsa şüphelidir ("… tarihli
# dilekçemize", "dava/cevap/istinaf dilekçemize").
_PETITION_QUALIFIER_RE = re.compile(
    r"(?:tarihli|dava|cevap|cevaba|istinaf|temyiz|replik|düplik|ıslah|islah|itiraz|beyan|önceki|ilk|ikinci|"
    r"karşı|ihtiyati|şikayet|ek\s+dava|bilirkişi|tensip)\s*$")
_EK_TRAIL = (r"(?:ek(?:i|ler|leri|lerinden|inde|indeki|li)?(?:\s+(?:sunulan|sunduğumuz|eklenen|yer\s+alan|bulunan|olan|sayılan))?\s*)?")
_FOREIGN_BEFORE_RE = re.compile(
    _DOC_NOUN + r"[a-zçğıöşü]*?(?:mize|nize|sine|sına|una|üne|ine|ına|ye|ya|e|a|mizin|nizin|sinin|sının|nun|nün"
    r"|nin|nın|in|ın|un|ün)\s*" + _EK_TRAIL + r"[(:\-–]?\s*$"
    # "Dava dilekçemiz ekinde EK-6": birinci çoğul iyelik yalnız açık "ek…" sözcüğüyle (belirtisiz "ihtarnamemiz (EK-1)"
    # kendi ekimizdir)
    r"|(?:dilekçe|layiha)(?:miz|niz)\s+ek(?:i|inde|indeki|li)(?:\s+(?:sunulan|sunduğumuz|eklenen|yer\s+alan|bulunan))?"
    r"\s*[(:\-–]?\s*$")
# "karşı tarafın cevap dilekçesi ekindeki Ek-5", "bilirkişi raporu eklerinde EK-2": iyelik + açık "ek…" sözcüğü
_FOREIGN_POSS_RE = re.compile(_DOC_NOUN + r"[a-zçğıöşü]*?(?:si|sı|su|sü|u|ü|ı|i)\s+ek(?:i|inde|indeki|ine|leri|lerinde|lerindeki)"
                              r"(?:\s+(?:sunulan|sunduğumuz|eklenen|yer\s+alan|bulunan))?\s*[(:\-–]?\s*$")
_FOREIGN_DATED_RE = re.compile(r"\d\s+tarihli\s+[^().;]{0,60}?(?:" + _DOC_NOUN + r"|"
                               + _DOC_NOUN_X.replace("(?<![a-zçğıöşü])", "")
                               + r")[a-zçğıöşü]*\s+(?:ekinde|eki|ekleri)\s*$")
_SELF_RE = re.compile(r"(?:işbu|bu|iş\s+bu)\s+(?:\w+\s+){0,2}$")

# K2: karşı tarafın / önceki dilekçenin eki. Özne "müvekkil(imiz)/tarafımızca/işbu dilekçe" ise kendi ekidir.
_CP_NAME = r"(?:davalı|davacı|müdahil|karşı\s+(?:taraf|yan|vekil)|diğer\s+taraf)"
# "davalıya sunulan Ek-3" (davalıya YÖNELİK) karşı tarafın eki değildir: ad yalnız yalın / tamlayan / "-ca" hâlinde özne sayılır
_CP_ACTOR_RE = re.compile(r"(?<![a-zçğıöşü])(?:(?:davalı|davacı|müdahil)(?:nın|nin|nun|nün|ca|ce|ça|çe)?|"
                          r"karşı\s+(?:taraf|yan|vekil)\w*|diğer\s+taraf\w*)(?![a-zçğıöşü])")
# etiketin HEMEN önünde karşı taraf adı + tamlayan/ilgeç eki: "Davalının Ek-7", "karşı tarafça Ek-4",
# "Davacı vekilinin Ek-5", "Davalı tarafından Ek-3"
_CP_ADJ_RE = re.compile(
    r"(?<![a-zçğıöşü])(?:davalı|davacı|müdahil)(?:nın|nin|nun|nün|ca|ce|ça|çe)\s*\(?\s*$"
    r"|(?<![a-zçğıöşü])" + _CP_NAME + r"(?:\s+(?:taraf|yan|vekil)\w*?)?\s*(?:ın|in|un|ün|ça|ca|ce|çe|ından|inden|ince|ınca)"
    r"\s*\(?\s*$"
    r"|(?<![a-zçğıöşü])" + _CP_NAME + r"\s+(?:vekil\w*?\s+)?tarafından\s*\(?\s*$")
_CP_PART_BEFORE_RE = re.compile(
    r"(?:(?:dosyaya|mahkemeye|dilekçeye)\s+)?(?:sunulan|sunduğu|sunmuş\s+olduğu|ibraz\s+edilen|ibraz\s+ettiği|ibraz\s+olunan|"
    r"eklenen|eklediği|ekleyen|sunulmuş\s+olan)\s*\(?\s*$")
_CP_PART_AFTER_RE = re.compile(r"\s*(?:(?:numaralı|nolu|no\s*[.'’]?\s*lu|sayılı)\s+ek[a-zçğıöşü]*\s+)?(?:olarak\s+)?"
                               r"(?:sunduğu|ibraz\s+ettiği|eklediği|koyduğu|koymuş\s+olduğu|sunmuş\s+olduğu|ibraz\s+olunan)")
# "davacı yanın delil listesine …": karşı tarafın listesi
_CP_LISTE_RE = re.compile(r"(?<![a-zçğıöşü])(?:davalı|davacı|müdahil|karşı\s+(?:taraf|yan))(?:n[ıiuü]n|\s+(?:yan|taraf|vekil)[a-zçğıöşü]*[ıiuü]n)\s+delil\s+liste[a-zçğıöşü]*\s*$")
# "verdiğimiz başvuru dilekçesi Ek-2'de": bizim belgemiz Ek-2'de sunulmuş
_BIZIM_ORTAC_RE = re.compile(r"[dt][ıiuü]ğ[ıiuü]m[ıiuü]z\s+(?:[a-zçğıöşü]+\s+){0,2}[a-zçğıöşü]+\s*$")
_OWN_MARK_RE = re.compile(
    r"müvekkil\w*|tarafımız\w*|(?<![a-zçğıöşü])biz(?:im|e|den)?(?![a-zçğıöşü])|sunduğumuz|ettiğimiz|eklediğimiz|"
    r"(?<![a-zçğıöşü])kendi(?![a-zçğıöşü])|işbu\s+dilekçe\w*|\w+(?:mız|miz|muz|müz)(?![a-zçğıöşü])")
_CLAUSE_SPLIT_RE = re.compile(r"[.;:](?:\s|$)")

# Y4: tür belirtili "… dilekçemize" — niteleme bu dilekçenin kendi türünü gösteriyorsa kendi atfıdır
_QUALIFIER_TYPE = (
    (re.compile(r"cevaba\s+cevap\s*$"), "cevaba_cevap"),
    (re.compile(r"(?:ikinci\s+cevap|düplik)\s*$"), "ikinci_cevap"),
    (re.compile(r"replik\s*$"), "cevaba_cevap"),
    (re.compile(r"bilirkişi\s+raporuna\s+itiraz\s*$"), "bilirkisi_itiraz"),
    (re.compile(r"dava\s*$"), "dava"),
    (re.compile(r"cevap\s*$"), "cevap"),
    (re.compile(r"istinaf\s*$"), "istinaf"),
    (re.compile(r"temyiz\s*$"), "temyiz"),
    (re.compile(r"itiraz\s*$"), "itiraz"),
    (re.compile(r"beyan\s*$"), "beyan"),
)
# niteleme önceki bir dilekçeyi gösteriyor mu: tarih, "önceki/ilk", "daha önce sunduğumuz"
_EARLIER_MARK_RE = re.compile(
    r"tarihli|önceki|(?<![a-zçğıöşü])ilk(?![a-zçğıöşü])|daha\s+önce|evvelce|sunduğumuz|verdiğimiz|"
    r"\d{1,2}[./]\d{1,2}[./]\d{2,4}")


def _qualifier_is_own_type(head: str, ptype: Optional[str]) -> bool:
    """'dava dilekçemize' ifadesinde niteleme (dava/cevap/istinaf…) bu dilekçenin türüyle aynı ve önceki bir dilekçeyi
    gösteren tarih/önceki niteleme yoksa BU dilekçeden söz edilir."""
    if not ptype:
        return False
    h = head.rstrip()
    for rx, typ in _QUALIFIER_TYPE:
        qm = rx.search(h)
        if qm:
            if typ != ptype:
                return False
            return not _EARLIER_MARK_RE.search(h[max(0, qm.start() - 70):])
    return False


def _counterparty_tag(text: str, end: Optional[int], before: str) -> bool:
    """Karşı tarafın ya da önceki dilekçenin eki mi: 'Davalının EK-7 olarak sunduğu', 'karşı tarafça sunulan Ek-4',
    'Davalı vekilince ibraz edilen Ek-2', 'Davacı vekilinin … sunduğu Ek-5'. Özne biz isek (müvekkil/tarafımızca) değil."""
    clause = _CLAUSE_SPLIT_RE.split(before)[-1]
    if _CP_ADJ_RE.search(clause):
        return True
    am = None
    for am in _CP_ACTOR_RE.finditer(clause):
        pass
    if am is None:
        return False
    seg = clause[am.end():]
    if _OWN_MARK_RE.search(seg) or len(seg.split()) > 10:
        return False
    if _CP_PART_BEFORE_RE.search(clause):
        return True
    after = tr_lower(text[end:end + 60]) if end is not None else ""
    return bool(_CP_PART_AFTER_RE.match(after))


# Madde 1 (S3 eski hata): "bilirkişi raporuyla (EK-1)", "raporunda (EK-2)", "ihtarnameyle (EK-3)", "kararıyla (EK-1)" gibi
# BELGE ADI + (yönelme/-in dışı) hâl eki + PARANTEZLİ etiket, o belgenin KENDİ etiketidir (bu dilekçenin eki). Eski
# ``_FOREIGN_BEFORE_RE`` kalıbı lazy ``[a-zçğıöşü]*?`` gövdesi yüzünden "-yla/-nda/-ıyla" sonundaki "a/e"yi yönelme hâli
# sanıyordu. Yalnız belge sözcükleri; dilekçe/layiha/dosya (kendi ya da önceki dilekçeyi gösterebilir) HARİÇ.
_OWN_LABEL_STEMS = (r"bilirkişi\s+rapor", "rapor", "ihtarname", "tutanağ", "tutanak", "beyan", "müzekkere", "karar", "yazı", "başvuru")
_OWN_LABEL_POSS = ("", "u", "ı", "i", "ü", "su", "sı", "si", "sü")
_OWN_LABEL_CASE = ("", "nda", "nde", "ndan", "nden", "nu", "nı", "ni", "nü", "yla", "yle", "la", "le", "da", "de", "dan", "den",
                   "ta", "te", "tan", "ten", "yı", "yi", "yu", "yü")
_OWN_LABEL_SUFFIXES = frozenset(pl + p + c for pl in ("", "lar", "ler") for p in _OWN_LABEL_POSS for c in _OWN_LABEL_CASE)
_OWN_LABEL_WORD_RE = re.compile(
    r"(?<![a-zçğıöşü])(?:" + "|".join(_OWN_LABEL_STEMS) + r")([a-zçğıöşü]*?)(?:['’ʼ`´]([a-zçğıöşü]{1,6}))?\s*\(\s*$")


def _own_paren_label(before: str) -> bool:
    """``before`` (etiketten önceki küçük harfli metin) "<belge adı><hâl eki> (" ile bitiyorsa: parantezli etiket o belgenin
    kendi etiketidir. Hâl eki yalnız izinli listeden (araç/bulunma/çıkma/belirtme/yalın-iyelik); yönelme ve tamlayan
    (raporuna, raporunun) dışarıda kalır ve eski kalıplarla değerlendirilir."""
    m = _OWN_LABEL_WORD_RE.search(before)
    if not m:
        return False
    rest = (m.group(1) or "") + (m.group(2) or "")
    return rest in _OWN_LABEL_SUFFIXES


# --- Belge sahipliği: etiket BAŞKA bir belgenin / kişinin eki gibi mi duruyor (yalnız SORULUR; ek sayılmaz) -------------
# Ölçüt dil yapısıdır: tamlama ("X'in Ek-N'i"), ait/ekli/eklenen, "ile birlikte gönderilen", "-deki", "ekinde … Ek-N",
# başkasının fiili ("sunduğu", "dayandığı"), başka yere verilme ("savcılığa … Ek-N ile sunulan"). Avukatın kendi sunum sözü
# ("Ek-N olarak sunuyoruz/sunulmuştur") bu denetimi kapatır.
_SH_BELGE = (r"(?:dilekçe|cevab|cevap|layiha|dava|rapor|sözleşme|şartname|doküman|protokol|poliçe|ihtarname|ihtar|iddianame|"
             r"tutana[kğ]|tebligat|tebliğ|müzekkere|karar|yönetmeli[kğ]|kanun|fatura|posta|mesaj|yazı|mektu[pb]|teklif|dosya|"
             r"başvuru|beyan|tensip|mütalaa|zapt|genelge|talimat)")
_SH_KISI = (r"(?:davalı|davacı|müdahil|karşı\s+taraf|taraf|bilirkişi|heyet|makam|şirket|idare|savcılı[kğ]|mahkeme|kurum|banka|"
            r"işveren|yüklenici|sigorta|müfettiş|eksper|noter)")
_SH_AD = r"(?<![a-zçğıöşü])(?:e-)?(?:" + _SH_BELGE + "|" + _SH_KISI + r")[a-zçğıöşü'’]*?"
_SH_IYELIK_RE = re.compile(r"\s*['’]s[ıiuü](?:n[a-zçğıöşü]*)?(?![a-zçğıöşü])")                     # "Ek-7'sinde"
_SH_TAMLAYAN = r"(?:n[ıiuü]n|['’]?[ıiuü]n)"
_SH_BITIS = [re.compile(x) for x in (
    _SH_AD + _SH_TAMLAYAN + r"\s*$",                                                            # "davalının Ek-7"
    _SH_AD + r"['’]?(?:y[ae]|n[ae]|[ae])\s+(?:ait|ekli|eklenen|eklenmiş|iliştirilen|iliştirilmiş|ek\s+olan|bağlı)\s*$",            # "şartnameye ait"
    _SH_AD + r"\s+ile\s+(?:birlikte|beraber)\s+(?:gönderilen|gelen|tebliğ\s+edilen|verilen|alınan)\s*$",
    _SH_AD + r"['’]?n?[dt][ae]ki\s*$",                                                           # "dilekçesindeki"
    r"(?<![a-zçğıöşü])(?:dayandığı|sunduğu|sunmuş\s+olduğu|ibraz\s+ettiği|gösterdiği|eklediği|verdiği|gönderdiği|"
    r"belirttiği|hazırladığı|düzenlediği)\s*$",
    r"ayrılmaz\s+(?:bir\s+)?(?:parçası|eki)\s+(?:olan|sayılan|niteliğindeki|niteliğinde\s+olan)\s*$",
    r"(?:uyarınca|gereğince|kapsamında)\s+(?:hazırlanan|düzenlenen|hazırlanması\s+gereken)\s*$",
    # "davalının delil listesindeki", "keşif raporunun eklerinden"
    _SH_AD + _SH_TAMLAYAN + r"\s+(?:[^\s.;,]+\s+){0,2}[^\s.;,]+(?:n?[dt][ae]ki|nden|ndan)\s*$",
    r"(?:davalı|karşı\s+taraf|bilirkişi)[a-zçğıöşü]*\s+(?:belge|ek|delil|evrak)[a-zçğıöşü]*(?:nden|ndan)\s*$",
)]
_SH_SONRA_SIFAT_RE = re.compile(r"\s*(?:sayılı|numaralı|nolu)\s+(?:davalı|karşı\s+taraf|bilirkişi)")   # "Ek-4 sayılı davalı belgesi"
_SH_EKINDE_RE = re.compile(_SH_AD + r"\s+ek(?:inde(?:ki)?|indeki|lerinde(?:ki)?)(?![a-zçğıöşü])(?P<ara>(?:[,\s]+[^\s.;,]+){0,7}?)[,\s]*$")
_SH_YERALAN_RE = re.compile(r"(?<![a-zçğıöşü])(?:yer\s+alan|bulunan)\s*$")
_SH_BELGE_HALI_RE = re.compile(_SH_AD + r"(?:" + _SH_TAMLAYAN + r"|['’]?n?[dt][ae])(?![a-zçğıöşü])")   # "raporunun", "davasında"
_SH_SONRA_BASKASI_RE = re.compile(
    r"(?:['’][a-zçğıöşü]+)?\s*(?:(?:olarak|diye|ile|numarasıyla)\s+)?(?:[a-zçğıöşü]+\s+){0,2}?"
    r"(?:dayandığı|sunduğu|sunmuş\s+olduğu|ibraz\s+ettiği|gösterdiği|eklediği|verdiği|gönderdiği|belirttiği)(?![a-zçğıöşü])")
_SH_SONRA_ORTAC_RE = re.compile(
    r"(?:['’][a-zçğıöşü]+)?\s*(?:(?:olarak|diye|ile|numarasıyla)\s+)?"
    r"(?:sunulan|verilen|gönderilen|numaralandırılan|gösterilen|anılan|belirtilen|yer\s+alan)(?![a-zçğıöşü])")
_SH_YERE_RE = re.compile(
    r"(?<![a-zçğıöşü])(?:savcılı[ğk][ae]|idareye|dosyasına|kuruma|kurumuna|müdürlüğüne|noterliğe|bankaya|şirketine|komisyona|"
    r"kurula|kuruluna|mahkemeye)(?![a-zçğıöşü])|(?:davalı|karşı\s+taraf|davacı)\s+(?:tarafça|tarafından)")
_SH_NOMINATIF_RE = re.compile(r"(?<![a-zçğıöşü])(?:sözleşme|şartname|protokol|poliçe|yönetmelik|rapor|kanun|iddianame|dilekçesi|doküman[ıi]?)\s*$")
_SH_MADDE_RE = re.compile(r"(?:['’](?:de|da|te|ta|ünde|unda|sinde|sında)(?:ki)?)\s+(?:belirtilen|gösterilen|yer\s+alan|"
                          r"düzenlenen|öngörülen|sayılan)(?![a-zçğıöşü])")
_SH_KENDI_SONRA_RE = re.compile(
    r"(?:['’][a-zçğıöşü]+)?\s*[)\]]?\s*(?:(?:olarak|ile)\s+)?(?:ekte\s+|ilişikte\s+)?"
    r"(?:sunuyoruz|sunmaktayız|ekliyoruz|sunduğumuz|sunulmuştur|sunulmaktadır|eklenmiştir|arz\s+ediyoruz)")
_SH_KENDI_ONCE_RE = re.compile(r"(?:dilekçemiz[a-zçğıöşü]*|işbu\s+dilekçe[a-zçğıöşü]*|tarafımızca)(?:\s+(?:ekinde|ekli|ile\s+"
                               r"birlikte|sunulan))*\s*$")

_SH_MUVEKKIL_RE = re.compile(r"(?<![a-zçğıöşü])müvekkil[a-zçğıöşü'’]*(?:\s+(?:şirket|banka|kurum|idare)[a-zçğıöşü'’]*)?$")

def _sahiplik_baska(text: str, start: int, end: Optional[int]) -> bool:
    if end is None:
        return False
    s0 = _sentence_bounds(text, start)[0]
    once = tr_lower(text[s0:start])
    once = re.split(r"[;:]\s", once)[-1].rstrip()
    once = re.sub(r"(?:bkz|bakınız|bknz|bk)\s*[.:]?\s*$", "", once).rstrip()
    parantezli = once.endswith(("(", "["))
    once = re.sub(r"\([^()]*\)|\[[^\[\]]*\]", " ", once.rstrip("([\"“ "))
    once = re.sub(r"\s{2,}", " ", once).rstrip()
    sonra = tr_lower(text[end:end + 90])
    if _SH_MUVEKKIL_RE.search(once):
        return False   # "Müvekkilin Ek-3 olarak sunduğu": kendi tarafımız
    if _SH_KENDI_ONCE_RE.search(once) or re.search(r"(?<![a-zçğıöşü])dosyaya\s+ekli$", once):
        return False
    em = _SH_EKINDE_RE.search(once)
    if em and not re.search(r"m[ıiuü]z", em.group(0)[:em.start("ara") - em.start()]) and not _SH_KENDI_SONRA_RE.match(sonra):
        return True
    if parantezli:
        return False   # "davalının cevabi ihtarnamesi (Ek-7)": parantezli etiket belgenin kendi numarasıdır
    if _SH_KENDI_SONRA_RE.match(sonra):
        return False
    if _SH_IYELIK_RE.match(sonra) or any(rx.search(once) for rx in _SH_BITIS):
        return True
    if _SH_SONRA_BASKASI_RE.match(sonra) or _SH_SONRA_SIFAT_RE.match(sonra):
        return True
    if _SH_YERALAN_RE.search(once) and _SH_BELGE_HALI_RE.search(once):
        return True
    if _SH_SONRA_ORTAC_RE.match(sonra) and (_SH_BELGE_HALI_RE.search(once) or _SH_YERE_RE.search(once)):
        return True
    return bool(_SH_NOMINATIF_RE.search(once) and _SH_MADDE_RE.match(sonra))


# Tarihli ya da sahipsiz ("cevap dilekçesi Ek-3") başka dilekçeye gönderme: o dilekçenin eki (sorulur)
_TARIHLI_DILEKCE_RE = re.compile(
    r"(?:\d{1,2}[./]\d{1,2}[./]\d{2,4}|(?:19|20)\d{2}\s+tarihli)\s*(?:tarihli\s+)?(?:[a-zçğıöşü]+\s+){0,3}?"
    r"(?:dilekçe|layiha)[a-zçğıöşü'’]*(?:\s+ek(?:i|inde|indeki|li)?)?(?:\s+(?:olan|sunulan|yer\s+alan))?\s*[(\[:\-–]?\s*$")
_UCUNCU_DILEKCE_RE = re.compile(
    r"(?<![a-zçğıöşü])(?:dava|cevap|cevaba\s+cevap|istinaf|temyiz|replik|düplik|ıslah|beyan|itiraz|talep)\s+"
    r"(?:dilekçe(?:si(?:nin|nde(?:ki)?|ne)?)?|layiha(?:sı)?)(?:\s+ek(?:i|inde|indeki|li))?\s*[(\[:\-–]?\s*$")
# "dilekçe ekinde sunulmuştur (EK-1)", "işbu dilekçe ekinde sunarız (EK-2": kendi ekimiz
_KENDI_EKINDE_RE = re.compile(
    r"(?P<isbu>(?:işbu|iş\s+bu)\s+)?(?<![a-zçğıöşü])dilekçe(?:miz)?\s+ek(?:i)?(?:nde|indedir)\s+(?:de\s+)?"
    r"(?:sunulmuştur|sunulmaktadır|sunulan|sunarız|sunuyoruz|sunmaktayız|sunulmuş(?:tur)?|arz\s+ederiz|takdim\s+edil\w+)?"
    r"\s*[(\[]?\s*$")
# "(KT-12/Ek-1", "13/Ek-4", "▢-#/Ek-2": evrak / tutanak kodunun eki
_KOD_ONEKI_RE = re.compile(r"(?:^|[\s(\[])(?![(\[]?ek)[^\s()\[\]]*[0-9▢#][^\s()\[\]]*/$", re.IGNORECASE)


def _kendi_dilekce_ekinde(sentence_before: str) -> bool:
    m = _KENDI_EKINDE_RE.search(sentence_before)
    if not m:
        return False
    if m.group("isbu"):
        return True
    once = sentence_before[:m.start()].rstrip()
    if re.search(r"(?:davalı|karşı\s+taraf|davacı|bilirkişi)\w*(?:nın|nin)$|[ıiuü]n(?:ın|in)$", once):
        return False
    return not (_S30_ONCEKI_RE.search(once[-60:]) or re.search(r"davalı|karşı\s+taraf", once[-60:]))


def _is_foreign_tag(text: str, start: int, end: Optional[int] = None, ptype: Optional[str] = None) -> bool:
    before = tr_lower(text[max(0, start - 90):start]).rstrip()
    before = re.sub(r"\(?\s*(?:bkz|bakınız|bknz)\s*[.:]?\s*$", "", before).rstrip()
    if _KOD_ONEKI_RE.search(text[max(0, start - 30):start]):
        return True
    cumle = tr_lower(text[_sentence_bounds(text, start)[0]:start])
    if _kendi_dilekce_ekinde(cumle.rstrip() + " "):
        return False
    if end is not None and re.match(r"['’`´]\s*[dt][ae](?![a-zçğıöşü])", tr_lower(text[end:end + 6])) and _BIZIM_ORTAC_RE.search(before) \
            and not re.search(r"önce|evvel|tarihli|dilekçemiz|davalı|karşı\s+(?:taraf|yan)", cumle):
        return False
    if _CP_LISTE_RE.search(re.sub(r"\s*(?:ek(?:i|leri)?\s*)?[(:\-–]?\s*$", "", before)):
        return True
    for rx in (_TARIHLI_DILEKCE_RE, _UCUNCU_DILEKCE_RE):
        dm = rx.search(before)
        if dm and not re.search(r"(?:işbu|iş\s+bu|(?<![a-zçğıöşü])bu)\s+(?:[a-zçğıöşü]+\s+){0,2}$", before[:dm.start()]):
            return True
    dl = re.search(r"delil\s+liste(?:mize|sine|mizde|sinde|si)\s*(?:ek(?:i|leri)?\s*)?[(:\-–]?\s*$", before)
    if dl:
        # "Delil listemize Ek-11": prensip olarak bu dilekçenin eki; "12.05.2023 tarihli delil listemize" ise
        # önceki bir listeyi gösterir -> şüpheli
        return bool(_PETITION_QUALIFIER_RE.search(before[:dl.start()]))
    m = None
    if not _own_paren_label(before):   # Madde 1: "raporuyla (EK-1)" belgenin kendi etiketi; yönelme/ek-sözcüğü kalıpları atlanır
        m = _FOREIGN_BEFORE_RE.search(before) or _FOREIGN_DATED_RE.search(before) or _FOREIGN_POSS_RE.search(before)
    if m:
        head = before[:m.start()]
        if _SELF_RE.search(head):
            return False   # "işbu dilekçemize ekli EK-1" bu dilekçenindir
        if before[m.start():].startswith("dilekçemiz"):
            if not _PETITION_QUALIFIER_RE.search(head):
                return False   # niteleme yok: "… dilekçemize Ek-3 olarak sunuyoruz" bu dilekçe
            if _qualifier_is_own_type(head, ptype):
                return False   # Y4: "dava dilekçemize Ek-3" ve bu dilekçe zaten dava dilekçesi
        return True
    # K2: sözleşme/şartname/poliçe/protokol/yönetmelik … belgesinin eki
    if _named_doc_foreign(text, before, end):
        return True
    # K2: karşı taraf / önceki dilekçe
    return _counterparty_tag(text, end, before) or _sahiplik_baska(text, start, end)


_BELGE_EKINDE_RE = re.compile(
    r"(?<![a-zçğıöşü])(?:iddianame|tensip|ihtarname|ihtar|rapor|tutana[kğ]|zab[ıt]t|zapt|müzekkere|mektu[pb]|yazı|karar|"
    r"tebligat|posta(?:sı)?|mesaj|mütalaa|sözleşme|şartname|protokol|poliçe|başvuru|teklif|fatura|layiha|beyan)(?P<ek>[a-zçğıöşü'’]*)\s+"
    r"ek(?:i|inde|indeki|inden|ine|lerinde|lerindeki|lerinden)"
    r"(?:\s+(?:olarak|yer\s+alan|bulunan|sunulan|gösterilen|belirtilen|mevcut|olan))*\s*[(\[“\"]?\s*$")


def _named_doc_foreign(text: str, before: str, end: Optional[int]) -> bool:
    """K2/S3: etiket, adı geçen bir sözleşme/şartname/protokol/yönetmelik gibi belgenin eki mi ("Sözleşmenin Ek-2'si",
    "Hizmet Sözleşmesi'nin Ek-2'sinde", "Protokolü’nün Ek-4 numaralı …"). ``before``: etiketten önceki (küçük harfli) metin."""
    if _FOREIGN_X_RE.search(before) or _FOREIGN_X_EK_RE.search(before) or _FOREIGN_LOC_RE.search(before):
        return True
    bm = _BELGE_EKINDE_RE.search(before)
    if bm and not re.search(r"m[ıiuü]z", bm.group("ek")):   # "yazımız ekinde": kendi gönderimiz
        return True
    return bool(end is not None and _FOREIGN_REG_BARE_RE.search(before)
                and re.match(r"['’ʼ`´][A-Za-zÇĞİÖŞÜçğıöşü]", text[end:end + 2]))


_ORDINAL_SUFFIX_RE = re.compile(r"['’`´](?:nci|inci|ıncı|üncü|uncu)(?![a-zçğıöşü])", re.IGNORECASE)
_APOS_AFTER_RE = re.compile(r"['’`´][A-Za-zÇĞİÖŞÜçğıöşü]")


_ORDINAL_MADDE_RE = re.compile(r"(?:\s*['’`´]|\s+)(?:nci|ncı|ncu|ncü|inci|ıncı|uncu|üncü)\s+(?:madde|fıkra|bent)",
                               re.IGNORECASE)
_PROTOKOL_ADI_RE = re.compile(r"ek\s+\d{1,3}\s*(?:no\s*[.'’]?\s*lu|nolu|numaralı|sayılı)\s+protokol")
_ANTLASMA_RE = re.compile(r"aihs|insan\s+hakları|sözleşme(?:si)?['’]?(?:ne|ye)(?![a-zçğıöşü])")


def _ek_ad_parcasi(text: str, start: int, num_end: int) -> bool:
    """"Ek 9 uncu maddesi" ve "Sözleşmesi'ne Ek 1 Nolu Protokol": numara bir maddenin / protokolün adıdır (ek de soru da
    değil). Protokol aynı cümlede sunum sözüyle geçiyorsa (suret, sunulan, ektedir) bu kural uygulanmaz."""
    if _ORDINAL_MADDE_RE.match(text, num_end):
        return True
    # "AİHS … Ek - 1 protokol", "Sözleşmesi ve Ek -1 Protokol 1. maddesi": andlaşma protokolünün adı
    if re.match(r"\s*protokol", text[num_end:num_end + 20], re.IGNORECASE):
        once = tr_lower(text[max(0, start - 90):start])
        if re.search(r"aihs|insan\s+hakları|sözleşme(?:si)?['’]?(?:ne|ye)\s*$", once):
            return True
    if not _PROTOKOL_ADI_RE.match(tr_lower(text[start:start + 60])) or text[:start].rstrip().endswith(("(", "[")):
        return False
    if _ANTLASMA_RE.search(tr_lower(text[max(0, start - 80):start])):
        return True
    s0, e0 = _sentence_bounds(text, start)
    return not re.search(r"suret|örne|sunul|sunduğ|ibraz|ektedir|ekte", tr_lower(text[s0:e0].replace("No.", "No§")))


def _label_extra_unit(text: str, m: re.Match, fam: str) -> bool:
    """K6: Delil/Belge/Ekler etiketlerinde (ve "'nci" sıra eki) numara bir belge sırası değil: "Delil 3 gün", "Belge 2 nüsha",
    "Delil 5 Mayıs", "ek 2'nci madde"."""
    if _ORDINAL_SUFFIX_RE.match(text, m.end()):
        return True
    if fam == "d" or m.group(0)[:5].lower() == "ekler":
        return _net_unit_follows(text, m.end(), _tag_strong(m))
    return False


def _dot_ek_ok(text: str, m: re.Match) -> bool:
    """K6: "1. ek olarak" biçimi yalnız güçlü bağlamda etiket sayılır (paragraf başındaki liste numarası, "2. Ek sözleşme",
    "3. Ek Rapor", "tarihli 1. Ek" değil); ek sözcüğünden sonra olarak/ile/ve/olup/uyarınca, kesme+hâl eki, noktalama ya da cümle
    sonu gelmeli."""
    start = m.start()
    if not text[:start].strip():
        return False
    em = re.compile(r"\d{1,3}\.\s*[Ee][Kk]").match(text, start)
    if not em:
        return False
    after = text[em.end():em.end() + 25]
    if re.match(r"\s*[-–—.:]?\s*\d", after):
        return False
    if re.match(r"\s+(?:" + _NET_EK_NAME_RE + r"|rapor|bilirkişi|tutanak)", tr_lower(after)):
        return False
    if re.search(r"(?:tarihli|bilirkişi|rapor\w*|heyet\w*)\s+$", tr_lower(text[max(0, start - 20):start])):
        return False
    return bool(re.match(r"(?:\s*['’`´][A-Za-zÇĞİÖŞÜçğıöşü]|\s+(?i:olarak|ile|ve|olup|uyarınca|kapsamında)(?![A-Za-zÇĞİÖŞÜçğıöşü])"
                         r"|\s*[,;:)\].]|\s*$)", after))


def _tag_is_credible(text: str, m: re.Match, ptype: Optional[str] = None) -> bool:
    """'EK-3' / 'Ek 3' her zaman atıftır. Küçük harfli ('ek 3') ya da 'Ek No: 3' biçimi ise yalnızca güçlü bağlamda:
    parantez içi, 'Bkz.' sonrası, ':' / ';' sonrası, kapanış parantezinden hemen önce ya da bir belge adının
    hemen arkasında ('dava dilekçemize ek 8' — bu son durum ayrıca şüpheli atıf olarak sorulur).

    K6 eklemeleri: "Ek No:1" / "Ek No. 1" (No'dan sonra nokta ya da iki nokta) ve "ek no 1 ile" (atıf bağlamı); küçük harfli
    açık ayırıcılı "ek-1" / "ek.1" / "ek/1" ve kesme eki taşıyan "ek 1'de"; Delil biçimleri ("Delil-1", "Delil No: 1", "Delil 1
    olarak", "Delil 1'de"), "Belge-1"; "N nolu/No.lu/numaralı/sayılı ek"; "N. ek" (yalnız güçlü bağlam)."""
    tag = m.group(0)
    after = text[m.end():]
    if tag[:1].isdigit():   # numara etiketten önce
        if re.match(r"\s*(?:no['’`.]?\s*lu|nolu|numaralı|sayılı)\s+ek\b", after, re.IGNORECASE):
            return True   # "1 No'lu Ek" / "3 nolu ek": numaralı ek açıkça yazılmış
        if _dot_ek_ok(text, m):
            return True   # "1. ek olarak"
    else:
        fam = _tag_family(m)
        lead = tag[:m.start(1) - m.start()]
        has_no = bool(re.search(r"[Nn](?:o|olu|umaralı)", lead))
        no_formal = bool(re.search(r"[Nn](?:o|olu|umaralı)\s*[.:]", lead))
        explicit = bool(re.search(r"[-–—./:]", lead))
        is_ekler = lead[:5].lower() == "ekler"
        if fam == "e" and not is_ekler:
            if lead[:2] in ("EK", "Ek") and not has_no:
                return True
            if has_no and (no_formal or _BARE_AFTER_RE.match(text, m.end())):
                return True   # "Ek No:1", "Ek No. 1'de", "ek no 1 ile"
            if lead[:2] == "ek" and not has_no and (
                    re.search(r"[-–—./:]", lead) or (_APOS_AFTER_RE.match(after) and not _ORDINAL_SUFFIX_RE.match(after))):
                return True   # "ek-1", "ek.1", "ek 1'de"
        elif fam == "d":
            belge = lead[:5].lower() == "belge"
            if belge and has_no:
                return False   # "Belge No: 12345": belge kimlik numarası, ek sırası değil
            nn = re.match(r"\s*(?:no['’`.]?\s*lu|nolu|numaralı)\s*([A-Za-zÇĞİÖŞÜçğıöşü]+)", after, re.IGNORECASE)
            if nn and _fold(nn.group(1)) not in _NET_DOC_NOUNS:
                return False   # "Delil 7 numaralı dairede"
            if (re.search(r"[-–—]", lead) if belge else (explicit or has_no)):
                return True    # "Delil-1", "Delil No: 1", "Belge-1"
            if not belge and _BARE_AFTER_RE.match(text, m.end()):
                return True    # "Delil 1 olarak", "Delil 1'de", "Delil 1 ve 2", "Delil 1–3 arasında"
    before = text[max(0, m.start() - 40):m.start()]
    if _STRONG_BEFORE_RE.search(before.rstrip()) or re.match(r"\s*[)\]]", after):
        return True
    return _is_foreign_tag(text, m.start(), m.end(), ptype)


# --- K6: köşeli parantez ---------------------------------------------------------------------------------------------
# "[...]" blokları genelde taslak notu / yer tutucudur ("[BURAYA EK-2 KOYUNUZ]") ve atıf kaynağı değildir. İSTİSNA: yalnız etiket
# ("[EK-1]", "[Ek 3]") ya da etiket + kısa başlık ("[Ek-1: Fatura]", "[Ek 1 – Tutanak]") içeren blok gerçek atıftır.
_DRAFT_WORDS_RE = re.compile(r"buraya|eklenecek|konulacak|koyunuz|ekleyiniz|yapıştır|yapistir|doldur|todo|taslak|düzenlen",
                             re.IGNORECASE)
_BRACKET_RE = re.compile(r"\[[^\]]*\]")


def _bracket_is_label(block: str) -> bool:
    inner = block[1:-1].strip()
    m = _TAG_RE.match(inner)
    if not m or m.start() != 0 or not _tag_is_credible_label_only(inner, m):
        return False
    rest = inner[m.end():]
    if not rest.strip():
        return True
    return bool(re.match(r"\s*[:\-–—]\s*\S[^\[\]]{0,40}$", rest)) and not _DRAFT_WORDS_RE.search(rest)


def _tag_is_credible_label_only(inner: str, m: re.Match) -> bool:
    """Köşeli parantezin başındaki etiket kendi başına güvenilir mi (büyük harfli Ek/Delil/Ek No, ya da açık ayırıcılı)."""
    tag = m.group(0)
    if tag[:1].isdigit():
        return False
    lead = tag[:m.start(1) - m.start()]
    if lead[:5].lower() == "belge" and re.search(r"[Nn][Oo]", lead):
        return False
    return lead[:1].isupper() or bool(re.search(r"[-–—./:]", lead))


def _mask_drafts(p: str) -> str:
    """Taslak notu/yer tutucu köşeli parantez bloklarını boşlukla örter (uzunluk korunur); etiket bloklarına dokunmaz."""
    return _BRACKET_RE.sub(lambda m: m.group() if _bracket_is_label(m.group()) else " " * len(m.group()), p)


# --- K3: yakalama ağı --------------------------------------------------------------------------------------------------
# Kural yolunun (_TAG_RE + güvenilirlik/şüpheli denetimi) almadığı geniş "ek / ekler / ek belge / delil / belge + sayı",
# "N no'lu/numaralı ek", "N. ek", "Ek (1)", "EK_1", "ek-1", "[EK-1]" biçimleri SESSİZCE kaybolmasın diye aday olarak
# toplanır ve kullanıcıya SORULUR (varsayılan: ek sayılmaz). Aday anahtarı (paragraf, -(grup sırası+1)); grup sırası
# paragraftaki TÜM ağ gruplarına göre verilir (kural yolu kabul etse de), böylece include kümesi değişse de sabit kalır.
_NET_LETTER = r"A-Za-zÇĞİÖŞÜçğıöşü"
_NET_KW = r"(?:ekler|ek[\s\-–—]*belge|ek|deliller|delil|belgeler|belge)"
_NET_F1_RE = re.compile(
    r"(?<![\wÇĞİÖŞÜçğıöşü])(?P<kw>" + _NET_KW + r")(?![" + _NET_LETTER + r"])"
    r"(?P<sep>\s*(?:[-–—_./:]\s*)?(?:(?P<no>no\s*[.'’`]?\s*lu|nolu|numaralı|no)\s*[.:]?\s*)?\(?\s*)"
    r"(?P<num>\d{1,3})(?!\d)(?![.,/]\d)", re.IGNORECASE)
_NET_F2_RE = re.compile(
    r"(?<![\w.,/])(?P<num>\d{1,3})(?!\d)\s*(?:sıra\s*)?(?:no\s*[.'’`]?\s*lu|nolu|numaralı)(?![" + _NET_LETTER + r"])"
    r"\s*(?P<noun>ek(?:te|ten|ti|in|i|e|ler[" + _NET_LETTER + r"]*|li)?(?![" + _NET_LETTER + r"])|"
    r"(?:belge|dosya|delil|evrak)[" + _NET_LETTER + r"]*)", re.IGNORECASE)
_NET_F3_RE = re.compile(
    r"(?<![\wÇĞİÖŞÜçğıöşü])(?:ekler[" + _NET_LETTER + r"]*|ekteki|ekli|ek|belge[" + _NET_LETTER + r"]*|"
    r"delil[" + _NET_LETTER + r"]*)\s+(?P<num>\d{1,3})(?!\d)\s*numaral[ıi][" + _NET_LETTER + r"]+", re.IGNORECASE)
_NET_F4_RE = re.compile(r"(?<![\d.,/])(?P<num>\d{1,3})\.\s*ek(?![" + _NET_LETTER + r"])", re.IGNORECASE)
# kural yolundaki birimlere ek: ağ kapsamında "belge 2 nüsha", "ek 5 Mayıs" gibi nüsha/bölüm/ay adı da birimdir
_NET_UNIT_EXTRA_RE = re.compile(
    r"(?:nüsha\w*|paragraf\w*|bölüm\w*|kısım\w*|takım\w*|ocak|şubat|mart|nisan|mayıs|haziran|temmuz|ağustos|eylül|"
    r"ekim|kasım|aralık)")
_NET_UNIT_AHEAD_RE = re.compile(r"\s*['’`´]?\s*([" + _NET_LETTER + r"]+)")
_NET_NOLU_AFTER_RE = re.compile(r"\s*(?:no\s*[.'’`]?\s*lu|nolu|numaralı)(?![" + _NET_LETTER + r"])\s*([" + _NET_LETTER + r"]+)",
                                re.IGNORECASE)
_NET_DOC_NOUNS = {"ek", "belge", "dosya", "delil", "evrak"}
_NET_EK_NAME_RE = "(?:" + "|".join(_EK_NAME_STEMS) + ")"


@dataclass
class _NetGroup:
    """Ağın bulduğu tek atıf (ya da 've/ile/-' ile bağlı numara grubu): [(numara, başlangıç, bitiş, ham)] ve
    aralık ortaları [(numara, ekleneceği konum)]."""
    tokens: list[tuple[int, int, int, str]]
    mids: list[tuple[int, int]]
    family: str = "e"   # numara ailesi ("d" = Delil/Belge): ayrı dizi cevabında Delil grupları sorulmaz
    accepted: bool = False   # P4: yalnız yabancı etiket aileleri ("L:…"): kural yolunda ek sayılır (False = aday/soru)
    hint: str = ""           # P4: etiketin yanında yazılı kısa belge adı
    rejected: bool = False   # P4/İş 4: ad / yapı adı parçası: ek değil, soru da değil (grup sırası yine sayılır)


class _NetShim:
    """``_collect_group`` için ``re.Match`` benzeri: ilk numara + eşleşmenin aralığı."""

    def __init__(self, num: int, start: int, end: int) -> None:
        self._n, self._s, self._e = num, start, end

    def group(self, i: int = 0) -> str:
        return str(self._n)

    def start(self) -> int:
        return self._s

    def end(self) -> int:
        return self._e


def _net_unit_follows(text: str, pos: int, strong: bool) -> bool:
    if _unit_follows(text, pos, strong):
        return True
    m = _NET_UNIT_AHEAD_RE.match(text, pos)
    return bool(m) and bool(_NET_UNIT_EXTRA_RE.fullmatch(tr_lower(m.group(1))))


def _net_bracket_ok(text: str, start: int) -> bool:
    """[..] içindeki eşleşme yalnız köşeli parantezin başında etiket varsa ("[EK-1]", "[Ek-1: Fatura]") aday olur;
    "[BURAYA EK-2 KOYUNUZ]" gibi taslak notları olmaz."""
    for m in re.finditer(r"\[[^\]]*\]", text):
        if m.start() < start < m.end():
            return not text[m.start() + 1:start].strip()
    return True


def _net_groups(text: str, label_ctx: "Optional[_etk.Baglam]" = None) -> list[_NetGroup]:
    """Paragraftaki tüm ağ grupları, konum sırasıyla (kural yolu çakışması/kabul-ret BURADA uygulanmaz).
    P4: yabancı/tahkim etiket aileleri ("Exhibit C-1", "Annex 1" …) da grup olarak eklenir; VARLIKLARI ve sıraları bağlamdan
    bağımsızdır (aday anahtarı kararlı), ``label_ctx`` yalnız ``accepted`` bayrağını belirler."""
    leads: list[tuple[int, int, int, str, bool]] = []   # (başlangıç, bitiş, numara, numara ailesi, kural yoluna alınır mı)
    for m in _NET_F1_RE.finditer(text):
        if _fold(m.group("kw")).startswith("belge") and m.group("no"):
            continue   # "belge no 123": belge kimlik numarası, ek sırası değil
        strong = bool(re.search(r"[-–—.:/_]|no", m.group("sep"), re.IGNORECASE))
        if _net_unit_follows(text, m.end(), strong):
            continue
        nn = _NET_NOLU_AFTER_RE.match(text, m.end())
        if nn and _fold(nn.group(1)) not in _NET_DOC_NOUNS:
            continue   # "Belge 7 numaralı dairede": numara bir dairenin/maddenin numarası
        fam, acc = _tag_family(m.group("kw")), False
        kw, sep = m.group("kw"), m.group("sep")
        lead_end = m.end()
        if "(" in sep and text[m.end():m.end() + 1] == ")":
            # "Kanunun Ek (1) maddesi", "Ek (2) bent": kapanış parantezinden sonra gelen birim = ek değil
            if _net_unit_follows(text, m.end() + 1, True) or _ORDINAL_SUFFIX_RE.match(text, m.end() + 1):
                continue
            if kw in ("EK", "Ek") and not m.group("no"):
                lead_end = m.end() + 1   # "Ek (1)" -> kapanış parantezi etiketin parçası
        if not _ORDINAL_SUFFIX_RE.match(text, m.end()):
            if kw in ("EK", "Ek") and not m.group("no"):
                # İş 2a (S5): "EK (1)", "Ek (1)'de" (kapanış parantezi + birim yok) belirsiz değildir; "EK_1" aday (sorulur) kalır
                if re.fullmatch(r"\s*\(\s*", sep) and text[m.end():m.end() + 1] == ")"                         and not _net_unit_follows(text, m.end() + 1, True):
                    acc = True
                elif sep == "_" and text[m.start() - 1:m.start()] == "(" and text[m.end():m.end() + 1] == ")":
                    acc = True   # "(EK_1)": parantez içinde tek başına etiket
            elif _fold(kw) == "belge" and _BARE_AFTER_RE.match(text, m.end()) and re.search(
                    r"(?<![a-zçğıöşü])(?:ekli|ekteki|ilişikteki|ilişik)\s+$", tr_lower(text[max(0, m.start() - 16):m.start()])):
                acc, fam = True, "e"   # "ekli belge 1'de": ek cümlede açıkça bildirilmiş (Ek ailesi)
        leads.append((m.start(), lead_end, int(m.group("num")), fam, acc))
    for m in _NET_F2_RE.finditer(text):
        if _fold(m.group("noun"))[:2] == "ek" and re.match(
                r"\s+" + _NET_EK_NAME_RE, tr_lower(text[m.end("noun"):m.end("noun") + 25])):
            continue   # "1 numaralı ek protokol"
        acc = False
        if _fold(m.group("noun"))[:5] in ("belge", "dosya", "evrak", "delil"):
            # İş 2a (S5): "ekteki 1 nolu dosyada, … 2 nolu dosyada": cümlede "ekteki/ekli/ilişikteki" varsa ek anlatılıyordur
            s0, _e0 = _sentence_bounds(text, m.start("num"))
            acc = bool(re.search(r"(?<![a-zçğıöşü])(?:ekli|ekteki|ilişikteki)(?![a-zçğıöşü])",
                                 tr_lower(text[s0:m.start("num")])))
        leads.append((m.start("num"), m.end("num"), int(m.group("num")), "e", acc))
    for m in _NET_F3_RE.finditer(text):
        # İş 2a (S5): "eklerin 1 numaralısı", "ekteki 2 numaralı" -> belge sırası değil, ek sırası
        acc = _fold(m.group(0))[:5] == "ekler" or _fold(m.group(0)).startswith(("ekteki", "ekli"))
        leads.append((m.start("num"), m.end("num"), int(m.group("num")), _tag_family(m.group(0)), acc))
    for m in _NET_F4_RE.finditer(text):
        if not text[:m.start()].strip():
            continue   # paragraf başındaki liste numarası: "2. Ek sözleşme …"
        after = text[m.end():m.end() + 25]
        if re.match(r"\s*[-–—.:]?\s*\d", after):
            continue   # "3. Ek-1 …": etiketin kendisi var
        if re.match(r"\s+(?:" + _NET_EK_NAME_RE + r"|rapor|bilirkişi|tutanak)", tr_lower(after)):
            continue   # "2. Ek bilirkişi raporu", "1. ek rapor": ek rapor/karar, bir ekin sırası değil
        if re.search(r"(?:tarihli|bilirkişi|rapor\w*|heyet\w*)\s+$", tr_lower(text[max(0, m.start() - 20):m.start()])):
            continue   # "16.11.2023 tarihli 1. Ek", "Bilirkişi 3. Ek Rapor": belgenin kendi ek-rapor sırası
        leads.append((m.start("num"), m.end("num"), int(m.group("num")), "e", False))
    leads.sort()
    out: list[_NetGroup] = []
    consumed = -1
    for s, e, num, fam, acc in leads:
        sifat = False
        sm = re.compile(r"(?:ek|Ek)\s+(\d{1,3})").match(text, s)
        if sm:
            sifat = _sifat_ek(text, None, s, sm.start(1), sm.end(1)) or _ek_ad_parcasi(text, s, sm.end(1))
        am = re.compile(r"(?:ek|Ek|EK)\s*[-–—.]?\s*(\d{1,3})").match(text, s)
        sifat = sifat or bool(am and _ek_ad_parcasi(text, s, am.end(1)))
        if s < consumed or not _net_bracket_ok(text, s):
            continue
        toks, links = _collect_group(text, _NetShim(num, s, e), fam)
        items = [(n, a, b, text[a:b]) for n, a, b in toks]
        mids: list[tuple[int, int]] = []
        for k in range(1, len(toks)):
            if links[k - 1] == "range" and 1 < toks[k][0] - toks[k - 1][0] <= 150:
                mids.extend((mid, toks[k - 1][2]) for mid in range(toks[k - 1][0] + 1, toks[k][0]))
        consumed = items[-1][2]
        # Madde 3: "EK (3) ve (4)" -> tüm jetonlar parantezli ("EK (3)" ya da "(4)") ise tek parantezli "Ek (1)" kadar
        # belirsizlik yoktur; sorusuz kabul edilir. Diğer çok jetonlu gruplar eskisi gibi sorulur.
        paren_chain = len(items) > 1 and all(text[b - 1:b] == ")" for _n, _a, b, _r in items)
        out.append(_NetGroup(items, mids, fam, accepted=acc and (len(items) == 1 or paren_chain), rejected=sifat))
    lab = []
    for lg in _etk.gruplar(text, label_ctx):
        a0, b0 = lg.tokens[0][1], lg.tokens[-1][2]
        if any(g.tokens[0][1] < b0 and g.tokens[-1][2] > a0 for g in out):
            continue   # EK/Delil ağı aynı yeri zaten tutmuş
        lab.append(_NetGroup(lg.tokens, lg.mids, lg.family, lg.accepted, lg.hint, lg.rejected))
    if lab:
        out = sorted(out + lab, key=lambda g: g.tokens[0][1])
    return out


# --- S30: başka yazım biçimleri (yalnız ADAY: sorulur, kendiliğinden ek sayılmaz) ------------------------------------
# Bu gruplar ``_net_groups``'tan AYRIDIR ve ayrı anahtar alanı kullanır (-1001, -1002, …): eski aday anahtarlarının grup
# sırası değişmez, kayıtlı davalardaki cevaplar geçerli kalır. Desenler ``tr_lower`` metninde aranır.
_S30_KEY_BASE = 1000
_S30_ORD = {"birinci": 1, "ikinci": 2, "üçüncü": 3, "dördüncü": 4, "beşinci": 5, "altıncı": 6, "yedinci": 7,
            "sekizinci": 8, "dokuzuncu": 9, "onuncu": 10}
_S30_CARD = {"bir": 1, "iki": 2, "üç": 3, "dört": 4, "beş": 5, "altı": 6, "yedi": 7, "sekiz": 8, "dokuz": 9, "on": 10}
_S30_SUP = {c: i for i, c in enumerate("⁰¹²³⁴⁵⁶⁷⁸⁹")}
_S30_O = "(?:" + "|".join(_S30_ORD) + ")"
_S30_C = "(?:" + "|".join(sorted(_S30_CARD, key=len, reverse=True)) + ")"
_S30_W = r"(?![a-zçğıöşü0-9])"
_S30_N = r"(?<!\d)(?<!\d[.,/])(?P<num>\d{1,3})(?!\d|[.,/]\d)"
_S30_DEGIL_AD = (r"(?!\s+(?:numaralı\s+|nolu\s+)?(?:daire|parsel|bağımsız|dükk|ada(?![a-z])|oda|blok|hesab|hesap))")
_S30_EKAD = (r"(?!\s+(?:protokol|sözleşme|rapor|bilirkişi|karar|süre|ödeme|madde|tadil|dilekçe|beyan|cevab|cevap|iddianame|"
             r"tutana|talep|gider|ücret|prim|mesai|iş|tensip|anlaşma|zeyil|poliçe))")
_S30_EKYER = r"(?:ek['’]?te(?:ki)?|ekde(?:ki)?|ekinde(?:ki)?|ilişikte(?:ki)?|mahfuzen|merbutan|ekli)"
_S30_SIRA = r"(?:sıra(?:sında(?:ki)?|da(?:ki)?|\s+numara\w*)|numara(?:sında(?:ki)?|da(?:ki)?|yla|\s+ile|lı)|maddesinde(?:ki)?)"
_S30_RES = [re.compile(x) for x in (
    # "ekte 1 numara ile", "ilişikte 1 numarada", "mahfuzen 1 numara ile", "ekte 1. sırada"
    rf"(?<![\wçğıöşü]){_S30_EKYER}[,]?\s+(?:sunulan\s+)?\(?{_S30_N}\)?\s*\.?\s*{_S30_SIRA}{_S30_W}{_S30_DEGIL_AD}",
    # "1 numarayla ekte", "2 numara ile ilişikte"
    rf"{_S30_N}\s*(?:numarayla|numara\s+ile|sıra\s+numarasıyla|sırada)\s+{_S30_EKYER}{_S30_W}",
    # "eklerimizin 1. sırasında", "ek listesinin 2. maddesinde", "ekin 1 numarasında"
    rf"(?<![\wçğıöşü])(?:ekler(?:imizin|in|imizdeki)|ekin|ek\s+liste(?:sinin|mizin|nin|sinde|mizde))\s+{_S30_N}\s*\.?\s*{_S30_SIRA}{_S30_W}",
    # "ek sıra 1'de", "ekimiz 1'de"
    rf"(?<![\wçğıöşü])(?:ek\s+sıra(?:\s*no)?\s*[.:]?|ekimiz)\s+{_S30_N}(?=['’]|\s+(?:olarak|ile|de|da){_S30_W})",
    # "3 numaralı ekinde", "1 nolu ekimizdir" (başka belgenin eki de olabilir: sorulur)
    rf"{_S30_N}\s*(?:numaralı|no\s*[.'’]?\s*lu|nolu|sayılı)\s+(?:ekinde(?:ki)?|ekine|ekimiz(?:de|dir|deki)?|ekindedir|ekte(?:ki)?){_S30_W}{_S30_EKAD}",
    # "(E.1)", "(E-2)"
    rf"\(\s*e\s*[.\-–/]\s*{_S30_N}\s*\)",
    # "Lahika 1", "zeyil-2", "ilişik 1", "merbut 1", "1 nolu ilişik"
    rf"(?<![\wçğıöşü])(?:lahika|lahik|zeyil|ilişik|merbut|mahfuz)(?:\s*[-–—.:/]\s*|\s+)(?:no\s*[.:]?\s*)?{_S30_N}"
    rf"(?!\s*(?:gün|ay|yıl|adet|kez|sayfa|tarih))",
    rf"{_S30_N}\s*(?:numaralı|no\s*[.'’]?\s*lu|nolu|sayılı)\s+(?:lahika|zeyil|ilişik|merbut){_S30_W}",
    # "ektedir (1)", "ekte sunulmuştur (2)"
    rf"(?<![\wçğıöşü])(?:ektedir|eklidir|ilişiktedir|ekte(?:ki)?\s+[a-zçğıöşü]+|ekte)\s*\(\s*{_S30_N}\s*\)",
    # "ektedir¹", "Ek¹"
    rf"(?<![\wçğıöşü])(?:ektedir|eklidir|ilişiktedir|ekte\s+sunul[a-zçğıöşü]+|ek)\s*(?P<sup>[¹²³⁴⁵⁶⁷⁸⁹])",
    # "birinci ekte", "ikinci ekimizde", "1. ve 2. ekte", "birinci ek olarak sunulmuştur"
    rf"(?<![\wçğıöşü])(?P<list>(?:{_S30_O}|\d{{1,2}}\.)(?:\s*(?:,|ve|ile)\s*(?:{_S30_O}|\d{{1,2}}\.))*)\s+"
    rf"(?:ek['’]?(?:te(?:ki)?|inde(?:ki)?|imizde(?:ki)?)|ek(?=\s+olarak\s+(?:sunul|sunduğ|ibraz|eklen|bağlan|iliştiril|konul|takdim|veril|gönderil))){_S30_W}{_S30_EKAD}",
    # "bir numaralı ekte"
    rf"(?<![\wçğıöşü])(?P<card>{_S30_C})\s+(?:numaralı|nolu)\s+ek(?:te(?:ki)?|inde(?:ki)?|imizde|ler\w*)?{_S30_W}{_S30_EKAD}",
    # "(Ek-bir)", "EK-BİR", "Ek Bir olarak" (küçük harfli "ek bir süre" asla)
    rf"(?<![\wçğıöşü])ek\s*[-–—.:]\s*(?P<card2>{_S30_C}){_S30_W}{_S30_EKAD}",
    rf"(?<![\wçğıöşü])ek\s+(?P<card3>{_S30_C})(?=\s*\)|['’]|\s+(?:olarak|ile\s+sunul))",
    # OCR / yazım: "Ek~1", "Ek=1", "Ek #1", "E K - 1", "Ek-l"
    rf"(?<![\wçğıöşü])ek\s*[~=|#*+\\]\s*{_S30_N}",
    rf"(?<![\wçğıöşü])e\s+k\s*[-–—.:]\s*{_S30_N}",
    r"(?<![\wçğıöşü])ek\s*[-–—.]\s*(?P<ell>l)(?![\wçğıöşü'’])",
)]
# bitişik yazım: "SözleşmeEk-1" (büyük E şart; "örnek-1" değil)
_S30_BITISIK_RE = re.compile(r"(?<=[a-zçğıöşü])(?:Ek|EK)\s*[-–—]\s*(?P<num>\d{1,3})(?!\d|[.,]\d)")
# "… 1. sırasında … ve 2. sırasında": çapa sözü olmayan devam numarası (aynı cümlede)
_S30_DEVAM_RE = re.compile(rf"(?:(?<![a-zçğıöşü])(?:ve|ile)|,)\s+{_S30_N}\s*\.?\s*(?:sıra(?:sında(?:ki)?|da(?:ki)?)|numarada(?:ki)?)")


# Belirsiz olmayan kendi eki: "işbu dilekçemizin 1 numaralı ekinde", "işbu dilekçeye merbut 2 sayılı ekte"
_S30_NO = r"(?:numaralı|nolu|no\s*[.'’]?\s*lu|sayılı)"
_S30_KENDI_RE = re.compile(
    rf"(?<![\wçğıöşü])(?:(?P<isbu>(?:işbu|iş\s+bu|bu)\s+)dilekçe(?:mizin|nin|ye\s+merbut|mize\s+merbut)|"
    rf"dilekçemiz(?:in|e\s+merbut))\s+{_S30_N}(?:\.\s*|\s*{_S30_NO}\s+)ek(?:inde(?:ki)?|indedir|idir|imizdir|ine|te(?:ki)?){_S30_W}")
# "… 2 numaralı ekinde": aynı cümlede kendi ekinden sonra virgül / ve / ile ile sürer
_S30_KENDI_DEVAM_RE = re.compile(rf"{_S30_N}\s*{_S30_NO}\s+ek(?:inde(?:ki)?|indedir|ine|te(?:ki)?){_S30_W}")
# niteleme varsa ("cevap dilekçemizin", "12.05.2023 tarihli dilekçemizin") önceki dilekçe olabilir: sorulur
_S30_ONCEKI_RE = re.compile(r"önceki|evvelki|daha\s+önce|tarihli|cevap|dava|replik|düplik|beyan|ıslah|ilk|"
                            r"\d{1,2}[./]\d{1,2}[./]\d{4}")


def _s30_kendi(text: str, low: str) -> list[tuple[int, int, int, bool]]:
    """[(baş, son, numara, kabul)] — kabul False ise yalnız aday (sorulur)."""
    out: list[tuple[int, int, int, bool]] = []
    for m in _S30_KENDI_RE.finditer(low):
        s0, e0 = _sentence_bounds(text, m.start())
        kabul = bool(m.group("isbu")) or not _S30_ONCEKI_RE.search(low[s0:m.start()])
        out.append((m.start(), m.end(), int(m.group("num")), kabul))
        if not kabul:
            continue
        for d in _S30_KENDI_DEVAM_RE.finditer(low, m.end(), e0):
            if re.search(r"(?:,|(?<![a-zçğıöşü])(?:ve|ile))\s*$", low[m.end():d.start()]):
                out.append((d.start(), d.end(), int(d.group("num")), True))
    return out


def _s30_groups(text: str) -> list[_NetGroup]:
    """S30 aday grupları, konum sırasıyla. Grup sırası yalnız metne bağlıdır (aday anahtarı kararlı)."""
    low = tr_lower(text)
    if len(low) != len(text):
        return []
    found: list[tuple[int, int, list[tuple[int, int, int]]]] = []   # (baş, son, [(numara, baş, son)])
    kabul: set[tuple[int, int]] = set()
    for a, b, n, ok in _s30_kendi(text, low):
        found.append((a, b, [(n, a, b)]))
        if ok:
            kabul.add((a, b))
    for rx in _S30_RES:
        for m in rx.finditer(low):
            g = m.groupdict()
            a, b = m.start(), m.end()
            if g.get("list"):
                nums = [_S30_ORD.get(x) or int(x.rstrip(".")) for x in re.findall(rf"{_S30_O}|\d{{1,2}}\.", g["list"])]
                spans = [(x.start(), x.end()) for x in re.finditer(rf"{_S30_O}|\d{{1,2}}\.", g["list"])]
                toks = [(n, m.start("list") + sa, b if len(nums) == 1 else m.start("list") + se)
                        for n, (sa, se) in zip(nums, spans)]
            else:
                if g.get("num"):
                    n = int(g["num"])
                elif g.get("sup"):
                    n = _S30_SUP[g["sup"]]
                elif g.get("ell"):
                    n = 1
                else:
                    n = _S30_CARD[g.get("card") or g.get("card2") or g.get("card3")]
                toks = [(n, a, b)]
            found.append((a, b, toks))
    for m in _S30_BITISIK_RE.finditer(text):
        found.append((m.start(), m.end(), [(int(m.group("num")), m.start(), m.end())]))
    for a, b, _t in list(found):
        if not re.search(r"sıra|numarada", low[a:b]):
            continue
        end = _sentence_bounds(text, a)[1]
        for m in _S30_DEVAM_RE.finditer(low, b, end):
            found.append((m.start("num"), m.end(), [(int(m.group("num")), m.start("num"), m.end())]))
    out: list[_NetGroup] = []
    consumed = -1
    for a, b, toks in sorted(found, key=lambda x: (x[0], -x[1])):
        if a < consumed or not _net_bracket_ok(text, a):
            continue
        consumed = b
        out.append(_NetGroup([(n, x, y, text[x:y]) for n, x, y in toks if n > 0], [], accepted=(a, b) in kabul))
    return [g for g in out if g.tokens]


def candidate_key(analysis: PetitionAnalysis, ref: AnnexReference) -> tuple[int, int]:
    """Aday atfın kalıcı anahtarı: (paragraf, -(paragraftaki ağ grubu sırası + 1)). Negatif ikinci öğe yabancı atıf
    anahtarlarıyla (paragraf, ≥0) çakışmayı önler; gruptaki her numara aynı anahtarı taşır."""
    p = analysis.paragraphs[ref.paragraph_index] if ref.paragraph_index < len(analysis.paragraphs) else ""
    for base, bul in ((0, _net_groups), (_S30_KEY_BASE, _s30_groups), (2 * _S30_KEY_BASE, _ne_grup)):
        for gi, g in enumerate(bul(p)):
            if any(a == ref.char_start and b == ref.char_start + len(ref.raw_text) for _n, a, b, _r in g.tokens):
                return ref.paragraph_index, -(base + gi + 1)
    for gi, g in enumerate(_net_groups(p)):
        if any(a == ref.char_start for _n, a, _b, _r in g.tokens):
            return ref.paragraph_index, -(gi + 1)
    return ref.paragraph_index, -1


def _net_scan(text: str, para_idx: int, taken: list[tuple[int, int]], include: "set[tuple[int, int]] | frozenset",
              candidates: list[AnnexReference], skip_family: Optional[str] = None,
              label_ctx: "Optional[_etk.Baglam]" = None, onceki_son: int = 0) -> list[_RefInfo]:
    """Ağ taraması: kural yolunun (``taken``) almadığı atıflar ``candidates``'e düşer; kullanıcının onayladığı
    (anahtarı ``include`` içinde) adaylar gerçek ek atfı (``_RefInfo``) olur. ``skip_family``: bu numara ailesinin
    grupları atlanır (kullanıcı "Delil ayrı dizi" dedi: Delil benzeri ifadeler tekrar sorulmaz); grup sırası
    (``gi``, aday anahtarı) YİNE tüm gruplar üzerinden sayılır. ``onceki_son`` (P1/S25) >0 iken numarası <=N olan ve
    normalde sorusuz kabul edilecek ("accepted") gruplar kabul EDİLMEZ, aday olarak sorulur."""
    out: list[_RefInfo] = []
    spans = [(ta, tb) for ta, tb in taken if ta != tb]
    eski = _net_groups(text, label_ctx)
    dolu = [(g.tokens[0][1], g.tokens[-1][2]) for g in eski]
    gruplar = [(-(gi + 1), g) for gi, g in enumerate(eski)]
    for gi, g in enumerate(_s30_groups(text)):
        if not any(g.tokens[0][1] < b and g.tokens[-1][2] > a for a, b in dolu):
            gruplar.append((-(_S30_KEY_BASE + gi + 1), g))
    for gi, g in enumerate(_ne_grup(text)):
        gruplar.append((-(2 * _S30_KEY_BASE + gi + 1), g))
    for anahtar, g in sorted(gruplar, key=lambda x: x[1].tokens[0][1]):
        if (skip_family is not None and g.family == skip_family) or g.rejected:
            continue
        is_label = g.family.startswith(_etk.ONEK)
        if any(n < 1 for n, _a, _b, _r in g.tokens) or any(n < 1 for n, _pos in g.mids):
            g = replace(g, tokens=[t for t in g.tokens if t[0] >= 1], mids=[m for m in g.mids if m[0] >= 1])
            if not g.tokens:
                continue
        if any(a < tb and b > ta for _n, a, b, _r in g.tokens for ta, tb in spans):
            continue   # kural yolu bu atfı zaten kabul etmiş ya da şüpheli (yabancı) olarak sormuş
        key = (para_idx, anahtar)
        yeni = None
        if not g.accepted and not is_label and g.family == "e" and key not in include:
            yeni = _ne_kabul(text, g, spans)
            g = yeni or g
        s0, e0 = _sentence_bounds(text, g.tokens[0][1])
        sent = text[s0:e0].strip()
        if s0 > 0 and _needs_prev_sentence(sent):
            p0, _ = _sentence_bounds(text, max(0, s0 - 2))
            sent = text[p0:e0].strip()
        eski_no = bool(onceki_son) and not is_label and any(n <= onceki_son for n, _a, _b, _r in g.tokens)
        # S3: ağın sorusuz kabul ettiği tek atıf ("Ek (2)'si", "2 nolu ek") başka belgenin eki gibi duruyorsa
        # ("Sözleşme'nin Ek (2)'si") kural yoluyla aynı ölçüt: kabul edilmez, sorulur
        yabanci_gibi = bool(g.accepted) and not is_label and (_named_doc_foreign(
            text, tr_lower(text[max(0, g.tokens[0][1] - 90):g.tokens[0][1]]).rstrip(), g.tokens[-1][2])
            or _sahiplik_baska(text, g.tokens[0][1], g.tokens[-1][2]))
        if key not in include and (not g.accepted or eski_no or yabanci_gibi):
            for n, a, b, raw in g.tokens:
                candidates.append(AnnexReference(
                    kind=ReferenceKind.INLINE_TAG, raw_text=raw, annex_number=n, paragraph_index=para_idx,
                    char_start=a, char_end=b, context=sent, method=ExtractionMethod.REGEX))
            continue
        keys: set[str] = set()
        toks_set: set[str] = set()
        hint = g.hint if is_label else ""
        if len(g.tokens) == 1 and not is_label:
            n, a, b, raw = g.tokens[0]
            prev_end = max([s0] + [tb for _ta, tb in spans if s0 <= tb <= a])
            window = re.sub(r"^\s*\d{1,3}[.)]\s*", "", text[prev_end:a]).lstrip(") ,;").rstrip(" (")
            wtext = " ".join(window.split()[-7:])
            keys, toks_set = _noun_keys(wtext), _tokens(wtext)
            if a > 0 and text[a - 1] in "([":
                mh = re.match(r"\s*[:;,\-–]\s*([^)\]\n]{2,420})[)\]]", text[b:])
                if mh:
                    hint = _PAGE_SUFFIX_RE.sub("", mh.group(1)).strip()
                    keys |= _noun_keys(hint)
                    toks_set |= _tokens(hint)
        for n, a, b, raw in g.tokens:
            out.append(_RefInfo(AnnexReference(
                kind=ReferenceKind.INLINE_TAG, raw_text=raw, annex_number=n, paragraph_index=para_idx,
                char_start=a, char_end=b, context=sent, method=ExtractionMethod.REGEX), keys, toks_set, hint, sent,
                g.family if is_label else "e", yeni is not None))
        for mid, pos in g.mids:
            out.append(_RefInfo(AnnexReference(
                kind=ReferenceKind.INLINE_TAG, raw_text="", annex_number=mid, paragraph_index=para_idx,
                char_start=pos, char_end=pos, context=sent, method=ExtractionMethod.REGEX), set(), set(), "", sent,
                g.family if is_label else "e"))
    return out


def foreign_key(analysis: PetitionAnalysis, ref: AnnexReference) -> tuple[int, int]:
    """Şüpheli atfın kalıcı anahtarı: (paragraf, paragraftaki kaçıncı ek etiketi). Numara düzeltmesi
    karakter konumlarını kaydırsa da bu anahtar değişmez."""
    p = analysis.paragraphs[ref.paragraph_index] if ref.paragraph_index < len(analysis.paragraphs) else ""
    pm = _mask_drafts(p)
    starts = [x.start() for x in _TAG_RE.finditer(pm)]
    return ref.paragraph_index, sum(1 for s in starts if s < ref.char_start)


_BKZ_BEFORE_RE = re.compile(r"\(\s*(?:bkz|bakınız|bknz|bk)\s*[.:]?\s*$", re.IGNORECASE)
_PAGE_SUFFIX_RE = re.compile(r"[,;]\s*(?:s|sf|syf|sayfa|sh)\.?\s*\d[\d\s,\-–ve]*$", re.IGNORECASE)
# "... tarihli dilekçemizin ekinde": başka (önceki) bir dilekçenin eki -> bu dilekçenin eki değildir
_OTHER_PETITION_RE = re.compile(r"(dilekçemizin|dilekçenin|dilekçesinin|dilekçelerimizin|dilekçesi\s+ekinde)\s*$")
# K9 (S17): "ilişikte/ilişik sunulan", "ekde" (yaygın yazım hatası), "ek olarak sunulan", "dosyaya sunduğumuz/sunulan",
# "dilekçemize eklenen", "dilekçemiz ile birlikte sunulan", "bir örneği sunulan". Hepsi numarasız doğal dil atfıdır:
# kesin ek sayılmaz, yalnız öneri/aday olur (aşama 1). Yanlış pozitife karşı: "ek olarak" yalnız ardından bir sunuş
# fiili gelirse ("Ek olarak, davalı ..." değil), "ilişik kes-" (ilişik kesme) ve "ilişikte" dışı çekimler (ilişkin,
# ilişkisi) tetiklemez; belge adı (isim) yine de tetikleyiciden hemen sonraki pencerede bulunmalıdır.
_NL_PRESENT = r"(?:sunul|sunduğ|sunac|sunmuş|ibraz|eklen|takdim|ilave\s+edil|verilen|yer\s+alan)\w*"
_NL_TRIGGER_RE = re.compile(
    r"(?<![a-zçğıöşü0-9])(ekinde|ekindeki|ekine|ekte|ekteki|ekde|ekli|"
    r"ilişikteki|ilişikte|ilişik(?!\s+kes)|"
    r"ek\s+olarak(?=\s+" + _NL_PRESENT + r")|"
    r"(?:dosyaya|dilekçemize|dilekçemizle|dilekçeye)\s+(?:ek\s+olarak\s+)?(?:sunul|sunduğ|eklen|ibraz)\w*|"
    r"dilekçe\w*\s+(?:ile\s+birlikte|ile\s+beraber)\s+(?:sunul|sunduğ|ibraz)\w*|"
    r"bir\s+örneği\s+(?:sunul|sunduğ|ibraz|eklen)\w*)(?![a-zçğıöşü0-9])")
# belge adı olmayan tetikleyici sözcükler (başlık türetirken atlanır)
_NL_TRIGGER_WORDS = frozenset((
    "ekinde", "ekindeki", "ekte", "ekteki", "ekde", "ekli", "ilişikte", "ilişikteki", "ilişik", "ek", "olarak",
    "dosyaya", "dilekçemize", "dilekçemizle", "dilekçeye", "eklenen", "birlikte", "beraber", "ile", "örneği", "bir",
    "sunulan", "sunduğumuz", "sunulmuş", "ibraz", "edilen", "yer", "alan", "dilekçemiz", "dilekçe"))
# Belge adından önce gelebilen uzun niteleme ("... tarafından düzenlenen ...") için daha geniş pencere
_NL_LONG_CUE_RE = re.compile(r"tarafindan|düzenlenen|hazirlanan|tanzim|imzali|imzalanan|keşide")  # katlanmış
_APOS_SUFFIX_RE = re.compile(r"[’'`´][A-Za-zÇĞİÖŞÜçğıöşü]{1,6}$")
_AUTHOR_RE = re.compile(
    r"((?:(?:Prof|Doç|Dr|Av|Yrd|Öğr|Gör)\.\s*)*(?:[A-ZÇĞİÖŞÜ][\wçğıöşü]+\s+){0,3}[A-ZÇĞİÖŞÜ][\wçğıöşü]+)"
    r"\s+tarafından")
_GENERIC_TITLES = {"metin", "belge", "ek", "evrak", "dosya", "doküman", "döküman", "bilgi", "içerik"}
_NL_PREFIX_RE = re.compile(r"(dilekçemiz\w*|dilekçe\w*)\s+$")


# "Harç makbuzu ekte sunulmaktadır", "Dekontlar EK'te sunulmuştur", "(dekont dilekçe ekindedir)" (katlanmış, ı->i)
_ONCE_AD_RE = re.compile(
    r"(?<![a-zçğiöşü0-9])(?:(?:işbu\s+|iş\s+bu\s+)?(?:dilekçe(?:miz)?\s+)?"
    r"(?:ekte|ek['’]te|ekde|ilişikte|dilekçe(?:miz)?\s+ekinde|(?:dilekçe(?:miz)?e\s+)?ek\s+olarak)\s+(?:de\s+|da\s+)?"
    r"(?:(?:sayin\s+)?mahkeme(?:nize|ye)\s+)?(?:arz\s+olunur|arz\s+ederiz|"
    r"(?:tarafimizca\s+)?(?:sunulmuş|sunulmakta|sunulu(?=dur)|sunulacak|sunuyoruz|sunmaktayiz|sunuldu|sunulmuştur|"
    r"takdim\s+edil|ibraz\s+edil|eklenmiş)\w*)"
    r"|(?:işbu\s+)?(?:dilekçe(?:miz)?\s+)?ekindedir)(?![a-zçğiöşü])")
_ONCE_DOLGU = frozenset(("da", "de", "ise", "ayrica", "işbu", "bu", "dilekçe", "dilekçemiz", "dilekçemizin", "bir", "olup",
                         "tarafimizca", "ilişikte", "ekte"))
_ONCE_AD_EK = ("özet", "döküm", "ekstre", "görsel", "görüntü", "vekaletname", "nüfus", "kimlik", "ilmühaber", "çikti",
               "örneğ", "örnek", "makbuz", "dekont", "suret")
_ONCE_GENEL = frozenset(("belge", "belgeler", "belgesi", "evrak", "evraklar", "dosya", "bilgi", "delil", "deliller"))
_ONCE_GENEL_NITELEME = frozenset(("ilgili", "söz", "konusu", "anilan", "tüm", "diğer", "gerekli", "bahse", "konu", "mezkur"))


# --- belge adı öbeği: hem atıf başlığı hem numarasız öneri kullanır -------------------------------------------------------
# baş sözcük kökleri (tr_lower); ekler ayrıca soyulur
_AD_KOKLERI = (
    "ihtarname", "ihtar", "bono", "senet", "sened", "çek", "evrak", "reçete", "fatura", "teklif", "form", "sözleşme",
    "bildirim", "gazete", "sirküler", "ilam", "vekaletname", "vekâletname", "vasiyetname", "tutanak", "tutanağ", "yazı",
    "kayıt", "kayd", "dekont", "makbuz", "rapor", "beyanname", "taahhütname", "protokol", "poliçe", "ekstre", "döküm",
    "bordro", "fotoğraf", "belge", "mektup", "mektub", "karar", "ilmühaber", "ruhsat", "tapu", "irsaliye", "sipariş",
    "levha", "defter", "çizelge", "tablo", "cetvel", "kroki", "proje", "liste", "yazışma", "mesaj", "e-posta", "eposta",
    "görüş", "mütalaa", "şerh", "mazbata", "fiş", "özet", "görüntü", "kontrat", "makbu", "ilan", "diploma", "karne",
    "bilet", "sertifika", "şartname", "ihbarname", "ihbar", "bildirge", "tebligat", "davetiye", "talimat", "harita", "sicil",
    "kimlik", "ekspertiz", "hareket", "puantaj", "veraset", "nüfus", "analiz", "fatur", "ibraname", "bellek",
)
_AD_EK = (r"(?:l[ae]r)?(?:[ıiuü]m[ıiuü]z|[ıiuü]m|m[ıiuü]z|m|s[ıiuü]|[ıiuü])?"
          r"(?:n?[ıiuü]n|y[ıiuü]|n[ıiuü]|n?d[ae]n|t[ae]n|n?d[ae]|t[ae]|n[ae]|y[ae]|y?l[ae]|y?l[ae]r|[ae]|[ıiuü])?(?:ki)?")
_AD_BAS_RE = re.compile(r"(?:" + "|".join(sorted(_AD_KOKLERI, key=len, reverse=True)) + r")(?:['’]?)" + _AD_EK)
# tek başına başlık olamayan sözcükler
_AD_ZAYIF_RE = re.compile(r"(?:örne(?:k|ğ)|suret|asl|asıl|fotokopi|dosya)[a-zçğıöşü]*")
_AD_DURAK = frozenset((
    "ile", "ve", "veya", "bir", "bu", "şu", "o", "işbu", "olan", "olarak", "tarihli", "sayılı", "numaralı", "nolu", "no",
    "ek", "davalı", "davacı", "tarafından", "ayrıca", "ekte", "ilişikte", "ekli", "adet", "yer", "alan", "sunulan",
    "ilgili", "söz", "konusu", "anılan", "mezkur", "mezkûr", "keşide", "edilen", "düzenlenen", "düzenlenmiş", "ait",
    "dair", "ilişkin", "göre", "üzere", "için", "kadar", "sonra", "önce", "gibi", "de", "da", "ise", "dahi", "hem",
    "müvekkil", "taraflar", "usulüne", "uygun", "her", "iki", "ekteki", "sayın", "mahkemenize", "yazılan", "verilen",
    "gönderilen", "tebliğ", "imzalanan", "hazırlanan", "konuya", "hususa", "husus", "alacak", "borç"))
# durak ekine benzer biten ama niteleyici olabilen sözcükler
_AD_DURAK_DEGIL = frozenset(("uzman", "hastane", "eczane", "postane", "tersane", "zaman", "liman", "orman", "plan", "iskan",
                             "ölüm", "satın", "yayın", "alın", "tayin", "izin", "gider", "gelen", "dosya", "vardiya", "dünya", "kimya"))
_AD_DURAK_SON_RE = re.compile(r"(?:m[ıiuü]ş|ken|arak|erek|[ae]n|dığı|diği|duğu|düğü|nden|ndan|nde|nda|ye|ya|ne|na|ki|den|dan|"
                              r"[ıiuü]p|mekte|makta|tir|tır|dir|dır|tur|dur|ete)$")


def _ad_sozcukleri(parca: str) -> list[str]:
    return [w.strip(".'’“”\"") for w in re.findall(r"[^\s()\[\],;:]+|[,;:]", parca)]


def _ad_tamlayan_yalin(w: str) -> Optional[str]:
    """"vekaletnamenin" -> "vekaletname", "tutanağın" -> "tutanak", "kaydının" -> "kaydı", "çekin" -> "çek"."""
    low = tr_lower(w)
    m = re.fullmatch(r"(.+?[aeıioöuü])n[ıiuü]n", low)
    if m and _AD_BAS_RE.fullmatch(m.group(1)):
        return w[:len(m.group(1))]
    m = re.fullmatch(r"(.+?)([ıiuü]n)", low)
    if m and m.group(1) == "sened":
        return w[:4] + "t"
    if m and m.group(1).endswith("ğ") and _AD_BAS_RE.fullmatch(m.group(1)):
        return w[:len(m.group(1)) - 1] + "k"
    if m and m.group(1) in _AD_KOKLERI:
        return w[:len(m.group(1))]
    return None


def _ad_yalin(w: str, tek: bool) -> str:
    """Baş sözcükten GÜVENLİ hâl eklerini soyar; emin olunmayan sözcük olduğu gibi kalır."""
    low = tr_lower(w)
    m = re.fullmatch(r"(.+?(?:name|belge|sözleşme|fatura|fotoğraflar))(?:mizi|mi|miz)", low)
    if m:
        return w[:len(m.group(1))]
    m = re.fullmatch(r"(.+?[aeıioöuü])(?:nden|ndan|nde|nda|ne|na|ni|nı|nu|nü|nin|nın|nun|nün|yle|yla)", low)
    if m and _AD_BAS_RE.fullmatch(m.group(1)):
        w, low = w[:len(m.group(1))], m.group(1)
    else:
        m = re.fullmatch(r"(.+?[aeıioöuü])(?:yi|yı|yu|yü|ye|ya|den|dan|de|da)", low)
        if m and m.group(1) in _AD_KOKLERI:
            w, low = w[:len(m.group(1))], m.group(1)
        else:
            m = re.fullmatch(r"(.+?)(?:in|ın|un|ün|den|dan|ten|tan|de|da|te|ta|le|la)", low)
            if m and m.group(1) in _AD_KOKLERI and not m.group(1).endswith("ğ"):
                w, low = w[:len(m.group(1))], m.group(1)
    if tek and re.fullmatch(r".*tutana(?:ğ|ğın)", low):
        return w[:low.index("tutana") + 6] + "k"
    return w


def _ad_obegi(words: list[str], i: int, alt: int = 0) -> tuple[int, list[str]]:
    """``words[i]`` baş sözcüğü ve önündeki en çok 3 niteleyici: (ilk indeks, sözcükler)."""
    out = [words[i]]
    j = i - 1
    while j >= alt and len(out) < 4:
        w = words[j]
        low = tr_lower(w)
        gen = _ad_tamlayan_yalin(w)
        if gen is not None and _AD_BAS_RE.fullmatch(tr_lower(gen)) and tr_lower(gen).startswith(("kayd", "kayıt")):
            out.insert(0, gen)   # "ses kaydının çözüm tutanağı"
            j -= 1
            continue
        if (not low or low in ",;:" or low in _AD_DURAK or any(c.isdigit() for c in low) or gen is not None
                or low.startswith("müvekkil") or low not in _AD_DURAK_DEGIL and (
                    _AD_DURAK_SON_RE.search(low) and not _AD_BAS_RE.fullmatch(low)
                    or re.search(r"(?:n[ıiuü]n|[ıiuü]n|y[ae]|[ıiuü]n[ae])$", low))):
            break
        out.insert(0, w)
        j -= 1
    return j + 1, out


def _belge_adi_bul(words: list[str], bastan: bool = False) -> str:
    """Parçadaki belge adı (``bastan``: ilk, yoksa etikete en yakın son); bulunamazsa ""."""
    sira = range(len(words)) if bastan else range(len(words) - 1, -1, -1)
    for i in sira:
        low = tr_lower(words[i])
        if _AD_ZAYIF_RE.fullmatch(low):
            # "vekaletnamenin onaylı örneği", "çekin ön ve arka yüz fotokopisi": asıl ad tamlayandadır
            for j in range(i - 1, max(-1, i - 8), -1):
                if words[j] in ",;:":
                    break
                gen = _ad_tamlayan_yalin(words[j])
                if gen is not None:
                    _k, obek = _ad_obegi(words[:j] + [gen], j)
                    ad = " ".join(obek)
                    return f"{ad} fotokopisi" if low.startswith("fotokopi") else ad
            if i and _AD_BAS_RE.fullmatch(tr_lower(words[i - 1])) and not low.startswith("dosya"):
                _k, obek = _ad_obegi(words, i - 1)   # "tapu kaydı örneği", "yazı örnekleri"
                son = re.sub(r"(?i)(örneği|sureti|aslı|fotokopisi)(?:n(?:den|dan|de|da|in|e|i)|yle)$", r"\1", words[i])
                return " ".join(obek + [son])
            continue
        if not _AD_BAS_RE.fullmatch(low):
            continue
        if bastan and i + 1 < len(words) and (_AD_BAS_RE.fullmatch(tr_lower(words[i + 1]))
                                              or _AD_ZAYIF_RE.fullmatch(tr_lower(words[i + 1]))) \
                and _ad_yalin(words[i], False) == words[i]:
            continue   # "ticaret sicil gazetesinden": öbeğin sonundaki ad baştır
        if low.startswith("liste") and i and tr_lower(words[i - 1]) in ("delil", "deliller", "tanık"):
            continue   # "Delil Listemize Ek-20 olarak sunduğumuz …": liste belge adı değil
        k, obek = _ad_obegi(words, i)
        obek[-1] = _ad_yalin(obek[-1], len(obek) == 1)
        if not bastan and k >= 2 and tr_lower(words[k - 1]) in ("ve", "ile") and _AD_BAS_RE.fullmatch(tr_lower(words[k - 2])) \
                and _ad_yalin(words[k - 2], False) == words[k - 2]:
            _k2, onceki_obek = _ad_obegi(words, k - 2)   # "sevk irsaliyesi ve fatura"
            obek = onceki_obek + [words[k - 1]] + obek
        if len(obek) == 1 and re.fullmatch(r"yazı(?:sı|sını|)", tr_lower(obek[0])):
            continue
        return " ".join(obek)
    return ""


def _baslik_bicimi(ad: str) -> str:
    return (ad[:1].replace("i", "İ").upper() + ad[1:]) if ad else ad


def _atif_belge_adi(context: str, raw: str) -> str:
    """Numaralı atfın belge adı: parantezli / cümle sonundaki atıfta bir önceki atıftan SONRAKİ parçadaki en yakın ad;
    "Ek-1'de yer alan …", "Ek-2 imza sirkülerinden" biçiminde atıftan sonraki ad."""
    k = context.find(raw)
    if k < 0:
        return ""
    once, sonra = context[:k], context[k + len(raw):]
    parantezli = raw.startswith(("(", "[")) or once.rstrip().endswith(("(", "[")) or sonra.lstrip().startswith((")", "]"))
    onceki = list(_TAG_RE.finditer(once))
    if onceki:
        once = once[onceki[-1].end():]
        once = re.sub(r"^[^\s()]*[)\]]?", "", once)
    once = re.sub(r"(?:bkz|Bkz)\s*[.:]?\s*$", "", once.rstrip(" ([“\""))
    once_ad = _belge_adi_bul(_ad_sozcukleri(once))
    if parantezli:
        return _baslik_bicimi(once_ad)
    kesme = bool(re.match(r"['’`´][A-Za-zÇĞİÖŞÜçğıöşü]+", sonra))
    if kesme or not once_ad:
        kalan = re.sub(r"^['’`´][A-Za-zÇĞİÖŞÜçğıöşü]+", "", sonra)
        kalan = re.sub(r"^\s*(?:(?:yer\s+alan|sunulan|olan|bulunan)\s+)?", "", kalan)
        sonraki = _TAG_RE.search(kalan)
        kalan = re.split(r"[.;(),]", kalan[:sonraki.start()] if sonraki else kalan)[0]
        words = _ad_sozcukleri(kalan)[:5]
        if words and tr_lower(words[0]) != "olarak":
            ad = _belge_adi_bul(words, bastan=True)
            if ad:
                return _baslik_bicimi(ad)
    return _baslik_bicimi(once_ad)


# numarasız öneri: (ekte | ilişikte | ekli | dilekçe ekinde) + sunma fiili / "-dır" / "yer almaktadır"
_ONERI_TETIK_RE = re.compile(
    r"(?<![a-zçğiöşü])(?:ekte(?!ki)|ek['’]te|ekde|ilişikte|ilişiktedir|ektedir|eklidir|ekli(?![a-zçğiöşü])|"
    r"dilekçe(?:miz)?\s+ekinde|ekindedir|(?:dilekçe(?:miz)?e\s+)?ek\s+olarak)")
_ONERI_FIIL_RE = re.compile(
    r"(?<![a-zçğiöşü])(?:sunuyoruz|sunuyorum|sunariz|sunarim|sunmaktayiz|sunmaktayim|sunulmuş\w*|sunulmakta\w*|sunulmuştur|"
    r"sunuldu|sunulacak\w*|sunulur|(?:takdim|arz|ibraz)\s+(?:ediyoruz|ediyorum|ederiz|ederim|edilmiş\w*|edilmekte\w*|olunur|edildi)|"
    r"(?:ibraz|takdim|arz)\s+olunmuş\w*|teslim\s+edil(?:miş\w*|di)|ekliyoruz|eklenmiş\w*|yer\s+almakta\w*|mevcuttur|bulunmaktadir|ektedir|ilişiktedir|ekindedir|eklidir)(?![a-zçğiöşü])")
_UCUNCU_SUNAN_RE = re.compile(
    r"sunmuş(?!uz)|sunduğu(?!muz)|göndermiş|göndermiştir|gönderilmiş|bildirmiş|iletmiştir|(?<![a-zçğiöşü])gelen(?![a-zçğiöşü])|"
    r"ibraz\s+ettiği|(?:davali|karşi\s+taraf)\w*[^.;]{0,70}(?:ekinde|ekte)|(?:tarihli|önceki|cevap|dava|replik|beyan)\s+dilekçe|"
    r"tanik\s+listesi")
_ONERI_BELGE_DEGIL = re.compile(r"beyan(?!name)|cevaplar|delil|açiklama|itiraz|savunma|husus|takdir")


def _oneri_ogeleri(text: str, f: str) -> list[tuple[int, int, str]]:
    """Cümledeki sunulan belge adları: [(başlangıç, bitiş, ad)]."""
    out: list[tuple[int, int, str]] = []
    gorulen: set[int] = set()
    for fm in _ONERI_FIIL_RE.finditer(f):
        s0, e0 = _sentence_bounds(text, fm.start())
        if s0 in gorulen:
            continue
        cumle = f[s0:e0]
        etken = bool(re.match(r"(?:sunuyor|ekliyor)", fm.group(0)))
        if not (_ONERI_TETIK_RE.search(cumle) or etken) or _UCUNCU_SUNAN_RE.search(cumle) or _TAG_RE.search(text[s0:e0]):
            continue
        gorulen.add(s0)
        son = s0 + max(m.end() for m in _ONERI_FIIL_RE.finditer(cumle))
        a = s0
        for sm in list(re.finditer(r"\s*[,;:(\[)\]]\s*|\s+(?:ve|ile)\s+|\s+olup\s+", f[s0:son])) + [None]:
            b = s0 + sm.start() if sm else son
            parca = text[a:b]
            a2, a = a, (s0 + sm.end() if sm else son)
            if re.search(r"(?:uyarinca|gereğince|dayanilarak|kapsaminda)", f[a2:b]):
                continue
            words = _ad_sozcukleri(parca)
            ad = _belge_adi_bul(words)
            if not ad or _ONERI_BELGE_DEGIL.search(_fold(ad).replace("ı", "i")) or _is_non_doc(ad) \
                    or all(tr_lower(w) in _ONCE_GENEL or tr_lower(w) in _ONCE_GENEL_NITELEME for w in ad.split()):
                continue
            ilk, sonuncu = ad.split()[0], ad.split()[-1]
            x = parca.find(ilk[:4])
            y = parca.rfind(sonuncu[:4])
            x = a2 + max(x, 0)
            y = a2 + (y if y >= 0 else 0)
            y += len(re.match(r"\S*", text[y:]).group(0).rstrip(".,;:)("))
            out.append((x, max(y, x + 1), ad))
    return out


def _scan_natural(text: str, para_idx: int, taken: list[tuple[int, int]], once_ad: bool = False) -> list[_RefInfo]:
    """``once_ad``: belge adı tetikleyiciden ÖNCE gelen biçimler de taranır (yalnız ÖNERİ turunda; kesin ek sayılmaz)."""
    out: list[_RefInfo] = []
    f = _fold(text)
    f = f.replace("ı", "i")
    if once_ad and len(f) == len(text):
        for start, bitis, ad in _oneri_ogeleri(text, f):
            if any(not (bitis <= a or start >= b) for a, b in taken):
                continue
            s0, e0 = _sentence_bounds(text, start)
            sent = text[s0:e0].strip()
            ref = AnnexReference(
                kind=ReferenceKind.NATURAL_LANGUAGE, raw_text=text[start:bitis], annex_number=None,
                paragraph_index=para_idx, char_start=start, char_end=bitis, context=sent, method=ExtractionMethod.REGEX,
            )
            # anahtar boş: aynı cümledeki iki "raporu" tek eke birleşmesin
            out.append(_RefInfo(ref, set(), _tokens(ad), _baslik_bicimi(ad), sent))
            taken.append((start, bitis))
    for m in _NL_TRIGGER_RE.finditer(f):
        trig = m.group(1)
        pos = m.end()
        words = list(re.finditer(r"\S+", f[pos:pos + 260]))
        limit = 4 if trig == "ekli" else 3 if trig == "ilişik" else (20 if _NL_LONG_CUE_RE.search(f[pos:pos + 200]) else 10)
        end = None
        for i, w in enumerate(words[:limit]):
            raw = w.group()
            core = re.sub(r"[.,;:)\"']+$", "", raw)
            core_clean = core.strip("(\"'")
            if _is_noun(core_clean):
                end = pos + w.start() + len(core)
                j = i + 1
                while j < len(words):  # ardışık isimler (kira sözleşmesi)
                    c2 = re.sub(r"[.,;:)\"']+$", "", words[j].group()).strip("(\"'")
                    if _is_noun(c2):
                        end = pos + words[j].start() + len(re.sub(r"[.,;:)\"']+$", "", words[j].group()))
                        j += 1
                    else:
                        break
                break
            if raw.endswith((";",)) or (raw.endswith(".") and not re.fullmatch(r"[\d.]+", raw)
                                        and not _is_abbr(text[pos + w.start():pos + w.end()])):
                break
        if end is None:
            continue
        if re.match(r"\s+(?:sunduği?u?(?!muz)|sunduğu(?!muz)|sunmuş\s+olduğu|ibraz\s+ettiği)(?![a-zçğiöşü])", f[m.end():]):
            continue  # "ekte sunduğu": karşı tarafın / başkasının sunduğu
        if once_ad and _UCUNCU_SUNAN_RE.search(f[_sentence_bounds(text, m.start())[0]:_sentence_bounds(text, m.start())[1]]):
            continue  # karşı tarafın / kurumun ekinde sunduğu, gönderdiği belge
        if _OTHER_PETITION_RE.search(f[:m.start()]) or re.search(
                r"(?:önceki|evvelki|tarihli)\s+dilekçe(?:miz|niz|si)?\s*$", f[:m.start()]):
            continue  # "24.02.2021 tarihli dilekçemizin ekinde ..." : önceki dilekçenin eki
        po, pc = text.rfind("(", 0, m.start()), text.rfind(")", 0, m.start())
        if po > pc and _TAG_RE.search(text[po:m.start()]):
            continue  # "(Bkz. EK-1; ... Ekinde Sunulan ...)" : etiketli atfın açıklaması
        start = m.start()
        pm = _NL_PREFIX_RE.search(f[:start])
        if pm:
            start = pm.start()
        if any(not (end <= a or start >= b) for a, b in taken):
            continue
        after = text[end:end + 45]
        cut = re.search(r"[.;]\s", after)
        if _TAG_RE.search(after[:cut.start()] if cut else after):
            continue  # zaten etiketlenmiş
        s0, e0 = _sentence_bounds(text, start)
        sent = text[s0:e0].strip()
        phrase = text[start:end]
        ref = AnnexReference(
            kind=ReferenceKind.NATURAL_LANGUAGE, raw_text=phrase, annex_number=None, paragraph_index=para_idx,
            char_start=start, char_end=end, context=sent, method=ExtractionMethod.REGEX,
        )
        out.append(_RefInfo(ref, _noun_keys(phrase), _tokens(phrase), "", sent))
        taken.append((start, end))
    return out


# --------------------------------------------------------------------------- #
# LLM (isteğe bağlı iyileştirme)
# --------------------------------------------------------------------------- #

_SYSTEM = (
    "Sen Türk hukuk dilekçelerini inceleyen bir asistansın. Yalnızca geçerli JSON döndür; açıklama yazma."
)


_LLM_CUE_RE = re.compile(
    r"(?<![a-zçğıöşü])(ekinde|ekindeki|ekine|ekte|ekteki|ekli|ekleri|ekler|ek\s*[-.:]?\s*\d)(?![a-zçğıöşü])",
)


def _llm_candidates(paras: list[str], skip: set[int]) -> list[int]:
    """Yalnızca ek atfı ipucu içeren paragraflar modele gönderilir (hız + uydurmaya karşı)."""
    return [i for i, p in enumerate(paras)
            if i not in skip and p.strip() and _LLM_CUE_RE.search(_fold(p))][:40]


def _cue_window(p: str, width: int = 420) -> str:
    """Paragrafın ipucu içeren cümlesi (ve çevresi); uzun paragrafların tamamı gönderilmez."""
    m = _LLM_CUE_RE.search(_fold(p))
    if not m or len(p) <= width:
        return p[:width]
    s0, e0 = _sentence_bounds(p, m.start())
    if e0 - s0 > width:
        a = max(s0, m.start() - width // 2)
        return p[a:a + width]
    return p[s0:e0]


def _llm_natural_refs(paras: list[str], found_phrases: list[str], candidates: list[int]) -> list[dict]:
    text = "\n".join(f"[{i}] {_cue_window(paras[i])}" for i in candidates)[:6000]
    prompt = (
        "Aşağıdaki dilekçede, numara içeren (EK-1) gibi etiket OLMAYAN ama dilekçeye eklenen bir belgeye atıf yapan "
        "doğal dil ifadelerini bul (ör. 'dilekçemiz ekinde sunulan 18.04.2024 tarihli banka dekontu').\n"
        "Sonunda 'DELİLLER' listesi varsa onu atıf sayma. Mahkeme dosyasında zaten bulunan belgelere "
        "(bilirkişi raporu, gerekçeli karar vb.) yapılan atıflar, dilekçeye EKLENMEDİKÇE atıf sayılmaz. "
        "Emin değilsen ekleme; boş liste döndürmek serbesttir.\n"
        f"Zaten bulunanlar: {found_phrases}\n\n"
        f"DİLEKÇE PARAGRAFLARI (yalnızca ilgili olanlar):\n{text}\n\n"
        'Yanıt biçimi: {"natural_references":[{"paragraph":<int>,"phrase":"<metinden BİREBİR kopya ifade>",'
        '"title":"<belge niteliği>"}]}'
    )
    data = ollama_client.generate_json(prompt, system=_SYSTEM)
    refs = data.get("natural_references", [])
    return refs if isinstance(refs, list) else []


def _grounded(title: str, context: str) -> bool:
    """Yapay zekânın önerdiği başlık atıf cümlesine dayanıyor mu? Başlığın anlamlı sözcüklerinin (kök, ilk 5
    harf) çoğu cümlede geçmeli. ('Kira Sözleşmesi' önerisi kira geçmeyen bir cümlede reddedilir.)"""
    words = [w[:5] for w in re.findall(r"[a-zçğıöşü]{4,}", _fold(title))]
    if not words:
        return False
    ctx = _fold(context)
    hits = sum(1 for w in words if w in ctx)
    return hits >= max(1, -(-len(words) * 2 // 3))


def _llm_annex_meta(groups: list[dict], items: list[dict]) -> list[dict]:
    prompt = (
        "Aşağıda bir dilekçedeki ek (belge) grupları ve sondaki delil listesi maddeleri var. Her grup için kısa bir "
        "'title' (belge niteliği; YALNIZCA grubun cümlelerinde geçen sözcüklerle, uydurma), "
        "'evidence_subject' (neyi ispat ettiği, tek cümle) üret "
        "ve grubun hangi delil listesi maddesine karşılık geldiğini 'list_item' alanında belirt (yoksa null).\n\n"
        f"GRUPLAR: {groups}\nLİSTE MADDELERİ: {items}\n\n"
        'Yanıt biçimi: {"annexes":[{"group":"g0","title":"...","evidence_subject":"...","list_item":<int|null>}]}'
    )
    data = ollama_client.generate_json(prompt, system=_SYSTEM)
    res = data.get("annexes", [])
    return res if isinstance(res, list) else []


# --------------------------------------------------------------------------- #
# Kümeleme ve analiz
# --------------------------------------------------------------------------- #


@dataclass
class _Cluster:
    number: Optional[int]
    infos: list[_RefInfo] = field(default_factory=list)
    keys: set[str] = field(default_factory=set)
    tokens: set[str] = field(default_factory=set)
    hint: str = ""
    item: Optional[_Item] = None
    llm: bool = False
    title: str = ""
    subject: str = ""
    table: bool = False   # dilekçedeki ek tablosunda satırı var
    tek_cogul: bool = False   # "Ek-N" yerine tek çoğul sözcük ("Faturaları") kondu: ayırt edici mi denetlenir
    bolge_cogul: bool = False   # bölgeden bulunan çoğul ad ("Teknik Şartnameler"): başka ek aynı türdense kullanılmaz

    @property
    def first_pos(self) -> tuple[int, int]:
        if self.infos:
            return min((i.ref.paragraph_index, i.ref.char_start) for i in self.infos)
        return (10**9, self.item.ordinal if self.item else (self.number or 0))


def _compatible(c: _Cluster, keys: set[str]) -> bool:
    if not keys or not c.keys:
        return True
    return bool(keys & c.keys)


_CORRESPONDENCE = tuple(_fold(s) for s in ("eposta", "e-posta", "mesaj", "yazı", "kayıt", "kayd", "mektup",
                                           "mektub", "ekran"))


def _same_family(a: set[str], b: set[str]) -> bool:
    """Aynı numaraya 'e-posta mesajında' ve 'yazıştığı' gibi farklı sözcüklerle atıf: ikisi de yazışma ailesinden
    ise aynı ekin (birden çok e-posta içerebilen) parçasıdır; mükerrer numara sayılmaz."""
    fam = lambda ks: bool(ks) and all(k.startswith(_CORRESPONDENCE) for k in ks)  # noqa: E731
    return fam(a) and fam(b)


def _build_clusters(infos: list[_RefInfo]) -> list[_Cluster]:
    clusters: list[_Cluster] = []
    for inf in sorted(infos, key=lambda i: (i.ref.paragraph_index, i.ref.char_start)):
        r = inf.ref
        if r.kind == ReferenceKind.NATURAL_LANGUAGE:
            c = _Cluster(None, [inf], set(inf.keys), set(inf.tokens), inf.hint)
            clusters.append(c)
            continue
        same = [c for c in clusters if c.number == r.annex_number]
        target = next((c for c in same if inf.keys and (c.keys & inf.keys or _same_family(c.keys, inf.keys))),
                      None)
        if target is None and same and (not inf.keys or not any(c.keys for c in same)):
            target = same[0]  # bilgi yok: aynı numaralı ilk belgeye ait say
        if target is None:
            target = _Cluster(r.annex_number)
            clusters.append(target)
        target.infos.append(inf)
        target.keys |= inf.keys
        target.tokens |= inf.tokens
        target.hint = target.hint or inf.hint
    return clusters


def _link_items(clusters: list[_Cluster], items: list[_Item]) -> None:
    cands = []
    for it in items:
        for ci, c in enumerate(clusters):
            overlap = len(it.tokens & c.tokens) if c.tokens else 0
            tag = 10 if (it.tag_num is not None and c.number == it.tag_num) else 0
            if overlap == 0 and tag == 0 and not (c.number is not None and c.number == it.ordinal):
                continue  # sıra numarası aynıysa (otomatik numaralı "Ekler" listesi) ortak sözcük şart değil
            bonus = 0.5 if (c.number is not None and c.number == it.ordinal) else 0
            cands.append((overlap + tag + bonus, it.para, ci, it))
    cands.sort(key=lambda t: (-t[0], t[1], t[2]))
    used_items: set[int] = set()
    used_cl: set[int] = set()
    for _, _, ci, it in cands:
        if id(it) in used_items or ci in used_cl:
            continue
        clusters[ci].item = it
        used_items.add(id(it))
        used_cl.add(ci)


def _liste_numaralarini_kaydir(clusters: list[_Cluster], onceki_son: int) -> None:
    """P1 (S25): önceki dilekçenin son ek numarası N>0 iken, numarası yalnız listedeki sıradan gelen (EK etiketi olmayan)
    ve sırası <=N olan ekler N+sıra numarasına kaydırılır (doluysa sonraki boş numara). Etiketli ekler (EK-8 …) ve basılı
    sırası zaten N'den büyük olanlar değişmez; N=0 iken hiç çağrılmaz."""
    adaylar = [c for c in clusters
               if c.item is not None and c.item.tag_num is None and c.number is not None
               and c.number == c.item.ordinal and c.number <= onceki_son
               and not any(i.ref.kind == ReferenceKind.INLINE_TAG for i in c.infos)]
    if not adaylar:
        return
    dolu = {c.number for c in clusters if c not in adaylar and c.number is not None}
    for c in sorted(adaylar, key=lambda x: x.item.ordinal):
        n = onceki_son + c.item.ordinal
        while n in dolu:
            n += 1
        c.number = n
        dolu.add(n)


def _clean_title(t: str) -> str:
    t = re.sub(r"\s+", " ", t).strip(" \t.;:,-–(")
    while t.endswith(")") and t.count(")") > t.count("("):
        t = t[:-1].rstrip(" \t.;:,-–")
    if t.count("(") > t.count(")"):
        t += ")"  # hücre/satır sonunda kesilmiş parantezi kapat
    return tr_upper(t[:1]) + t[1:] if t else t


def _natural_title(phrase: str) -> str:
    """'dilekçemiz ekinde sunduğumuz ... Prof. Dr. X Y tarafından düzenlenen Hukuki Mütalaa’da'
    -> 'Hukuki Mütalaa (Prof. Dr. X Y)'. Belge adı: son isim + önündeki en çok 2 büyük harfli sözcük."""
    words = phrase.split()
    if not words:
        return ""
    # "ekteki güncel masraf tablosunda da ayrıntılı olarak dökümü" -> "Masraf tablosu" (belge sözcüğü öbeğin
    # ortasında olabilir; son sözcük her zaman belge adı değildir)
    if not _is_doc_word(words[-1]):
        head = _noun_phrase(words, from_end=False)
        if head:
            out = _clean_title(head)
            am = _AUTHOR_RE.search(phrase)
            return out + (f" ({am.group(1).strip()})" if am else "")
    last = _APOS_SUFFIX_RE.sub("", words[-1].strip(".,;:()\"'"))
    title = [last]
    for w in reversed(words[:-1][-2:]):
        wc = w.strip(".,;:()\"'")
        if wc[:1].isupper() and not re.search(r"\d", wc) and _fold(wc) not in _NL_TRIGGER_WORDS:
            title.insert(0, wc)
        else:
            break
    if len(title) == 1:  # büyük harfli niteleyici yoksa önceki sözcüğü al ("banka dekontu")
        prev = [w.strip(".,;:()\"'") for w in words[:-1][-1:]]
        if prev and prev[0].isalpha() and _fold(prev[0]) not in _NL_TRIGGER_WORDS | {
                "tarihli", "olan", "ve", "düzenlenen", "hazirlanan",
                "tarafindan", "işbu", "bu", "söz", "konusu"}:
            title.insert(0, prev[0])
    out = _clean_title(" ".join(title))
    am = _AUTHOR_RE.search(phrase)
    if am:
        out += f" ({am.group(1).strip()})"
    return out


# başlığın başında kalmaması gereken sözcükler
_BASLIK_ON_RE = re.compile(r"^(?:(?:olarak|ise|da|de|ile|bu|işbu|ve|ayrıca|olan|sunulan)\b[\s,;:]*)+", re.IGNORECASE)
_BASLIK_EKLER = ("hareket", "döküm", "görüntü", "kayıt", "kayd", "özet", "ekstre", "çizelge")
_HINT_CUMLE_RE = re.compile(r"(?:mektedir|maktadır|mıştır|miştir|muştur|müştür|lmalıdır|lmelidir|bakınız)\s*\.?$", re.IGNORECASE)


def _ek_oncesi_ad(before: str, after: str) -> str:
    """Kural yolu başlık bulamadığında: etiketten önceki öznenin ("hesap hareketleri") ya da "… ekinde sunulan X'e" adı."""
    after = re.sub(r"^[’'`´][A-Za-zÇĞİÖŞÜçğıöşü]{1,5}", "", after).strip()
    am = re.match(r"(?:(?:sunulan|yer\s+alan|olan|gösterilen|bulunan)\s+)((?:[^\s.,;()]+\s+){0,2}[^\s.,;()]+)", after)
    if am:
        words = am.group(1).split()
        for k in range(len(words), 0, -1):
            w = re.sub(r"(?<=[ıiuü])n[ae]$", "", words[k - 1])
            if _is_noun(_fold(w)):
                return " ".join(words[:k - 1] + [w])
    words = re.sub(r"\(.*$", "", before).split()
    while words and (re.match(r"(?i)(?:no|numaralı|nolu|sayılı)$", words[-1]) or words[-1].isdigit()):
        words.pop()
    if words and _fold(words[-1]).startswith(_BASLIK_EKLER):
        al = words[-2:] if len(words) > 1 and words[-2].isalpha() and not re.search(r"(?:ye|ya|[ıiuü]n)$", words[-2]) \
            else words[-1:]
        return " ".join(al)
    return ""


_EK_LISTESI_ON_RE = re.compile(r"\s*(?:ek(?:ler)?\s+listesi|ekler)(?![a-zçğıöşü])", re.IGNORECASE)


def _satir_basi_adi(context: str, raw: str) -> str:
    """Satır başındaki etiketten sonra yazılan madde metni ("-EK1: Tapu iptaline konu … senet") KISALTILMAZ; satırları
    birleşmiş "Ek Listesi Ek 1. …" öbeğinde de ad etiketten SONRAKİ metindir."""
    m = re.search(r"(?:^|\n)[ \t]*[-•–—*]?[ \t]*" + re.escape(raw) + r"[ \t]*[:\-–—.)][ \t]*([^\n]+)", context)
    if m is None and _EK_LISTESI_ON_RE.match(context):
        m = re.search(re.escape(raw) + r"(?!\d)[ \t]*[:\-–—.)]?[ \t]*([^\n]+)", context)
    if m is None:
        return ""
    ad = m.group(1)
    sonraki = _TAG_RE.search(ad)
    ad = (ad[:sonraki.start()] if sonraki else ad).strip(" \t.;:,-–")
    if not ad or len(ad) > 150 or not ad[:1].isupper() or len(ad.split()) > 14 \
            or _VERB_END_RE.search(_fold(ad.split()[-1].strip(".,;:"))) \
            or not (_EK_LISTESI_ON_RE.match(context) or _BELGE_SOZ_RE.search(_fold(ad).replace("ı", "i"))):
        return ""
    return ad


_GENEL_TEK_AD = frozenset(("tutanak", "tutanağı", "mesaj", "mesajı", "yazışma", "belge", "evrak", "yazı", "yazısı", "husus",
                           "bir", "bu", "işbu"))
_TEK_BASINA_AD_DEGIL = frozenset(("talimat", "talimatı", "mesaj", "mesajı", "tutanak", "tutanağı", "yazı", "yazısı", "belge", "evrak"))
_ARTIK_ILK_SOZ = frozenset(("olarak", "ardından", "ise", "da", "de", "ile", "ayrıca", "husus", "alacak", "borç"))


def _ad_kotu(eski: str, yeni: str, context: str, raw: str, number: int) -> bool:
    """Eski kuralın adı bozuk / boş / genel mi? Yalnız o zaman yeni ad kullanılır: düzgün belge adı AYNEN kalır."""
    ws = tr_lower(eski).split()
    if not ws or eski == f"Ek-{number}":
        return True
    if len(ws) == 1 and not ws[0].endswith(("dır", "dir", "tır", "tir")) and (ws[0] in _GENEL_TEK_AD or _AD_ZAYIF_RE.fullmatch(ws[0])):
        return len(yeni.split()) >= 2   # genel sözcük: yalnız daha bilgi verici adla değişir ("Mesaj" → "E-posta mesajı")
    # kırpılmış ad: yenisi yalnız eki ("faturalar" → "faturaları") ya da örnek / suret sözcüğünü ekliyor
    if tr_lower(yeni).startswith(tr_lower(eski)):
        kalan = tr_lower(yeni)[len(eski):]
        if kalan in ("ı", "i", "sı", "si") or _AD_ZAYIF_RE.fullmatch(kalan.strip()):
            return True
    if (ws[-1].endswith(("dır", "dir", "tır", "tir", "dur", "tur", "dür", "tür")) or ws[0] in _ARTIK_ILK_SOZ or (len(ws) == 2 and ws[0] == "davalı") or eski[:1].islower()
            or ws[-1] in ("örnek", "suret", "asıl", "fotokopi", "dosya")
            or any(w.endswith(("iyle", "ıyla", "uyla", "üyle")) for w in ws)
            or re.search(r"(?:ğ[ıiuü]n|n[ıiuü]n)$", ws[-1]) or _VERB_END_RE.search(_fold(ws[-1].strip(".,;:")))
            and not _BELGE_SOZ_RE.search(_fold(ws[-1]).replace("ı", "i"))):
        return True
    # eski ad daha kısa biçimiyle yeninin sonunda ("Hesap Özeti" → "Ön Nihai Hesap Özeti")
    if len(yeni) > len(eski) and tr_lower(yeni).endswith(" " + tr_lower(eski)) and all(w[:1].isupper() for w in yeni.split()):
        return True
    # parantezli atıfta eski ad etiketten SONRAKİ parçadan geliyorsa başka atfın belgesidir
    k = context.find(raw)
    if k >= 0 and (raw.startswith(("(", "[")) or context[:k].rstrip().endswith(("(", "["))):
        govde = tr_lower(eski)[:6]
        if govde not in tr_lower(context[:k]) and govde in tr_lower(context[k + len(raw):]):
            return True
    return False


def _kanit_duser(eski: str, yeni: str) -> bool:
    """Tarih, sayı, parantez içi özgün ad ve "X ve Y" birlikteliği eşleştirme kanıtıdır: addan düşmez."""
    return (bool(re.search(r"\d", eski)) and not re.search(r"\d", yeni)) or ("(" in eski and "(" not in yeni) \
        or (" ve " in eski and " ve " not in yeni)


def _yalin_baslik(t: str) -> str:
    """Belirtme hâli yalına döner ("Talimatı" → "Talimat", "… örneklerini" → "… örnekleri"); ad tamlaması iyeliği kalır."""
    t = re.sub(r"(?i)^((?:yazılı|sözlü|elektronik)\s+(?:mesaj|talimat|rapor|bildirim|teklif|ihtar))[ıi]$", r"\1", t)
    t = re.sub(r"((?:s[ıiuü]|lar[ıi]|ler[iı]))n[ıiuü]$", r"\1", t)
    if t and len(t.split()) == 1:
        low = tr_lower(t)
        for kok in ("tutanak", "talimat", "rapor", "dekont", "senet", "ilam", "protokol", "bono", "teklif", "mektup"):
            govde = {"tutanak": "tutanağ", "senet": "sened", "mektup": "mektub"}.get(kok, kok)
            if re.fullmatch(govde + r"[ıiuü]", low):
                return t[:len(kok) - 1] + kok[-1]
    return t


# --- Metin içi ek adı: cümle -> atfın bölgesi -> bölgedeki belge öbeği -> yalın hâl -----------------------------------
# Yalnız bugünkü ad "Ek-N", genel, kırpık ya da komşu atfın belgesiyken devreye girer (bkz. ``_ad_iyilestir``).
# "1 numaralı ekte", "2 ve 3 no'lu eklerde", "bir numaralı ekte": hem atıf yeri hem (aşağıda) kendi ekimiz denetimi
_NE_SAYI = r"(?:\d{1,3}|" + _S30_C + r")"
_NE_RE = re.compile(
    rf"(?<![\wçğıöşü.,/])(?P<list>{_NE_SAYI}(?:\s*(?:,|ve|ile)\s*{_NE_SAYI})*)\s*(?:numaralı|nolu|no\s*[.'’]?\s*lu|sayılı)\s+"
    rf"(?:ek(?:tedir|te(?:ki)?|inde(?:ki)?|indedir|imizde(?:ki)?|imizdir|imizle|imizden|imize|imiz|ine|ler(?:de(?:ki)?|imizde(?:ki)?|inde(?:ki)?)?|"
    rf"i(?=\s+olarak)|(?=\s+olarak\s+(?:sunul|sunduğ|ibraz|eklen|takdim))))(?![a-zçğıöşü]){_S30_EKAD}")
# "tarihli / cevap … dilekçemizin": önceki dilekçe olabilir; karşı tarafın sunduğu ek bizim değildir
_NE_ONCEKI_RE = re.compile(r"(?<![a-zçğıöşü])(?:önceki|evvelki|daha\s+önce|tarihli|cevap|cevaba|dava|replik|düplik|beyan|ıslah|ilk)"
                           r"(?![a-zçğıöşü])|\d{1,2}[./]\d{1,2}[./]\d{4}")
_NE_SUNAN_RE = re.compile(r"sunmuş(?!uz)|sunduğu(?!muz)|ibraz\s+ettiği|eklediği(?!miz)|koyduğu(?!muz)|"
                          r"(?:davalı|karşı\s+taraf|karşı\s+yan)(?:n[ıi]n|ın|\s+(?:tarafın|vekilin)\w*)[^.;,]{0,60}(?:ekinde|ekte)")
# "ekte 1 numarayla sunduğumuz", "ek listemizin 4 numaralı sırasında", "ekler arasında 3 numarada"
_NE_LISTE = rf"(?P<list>{_NE_SAYI})"
_NE_RES = (
    _NE_RE,
    re.compile(rf"(?<![a-zçğıöşü])(?:ekte|ilişikte)\s+{_NE_LISTE}\s*(?:numarayla|numara\s+ile|sıra\s+numarasıyla|sırada)\s+(?:olarak\s+)?sunduğumuz"),
    re.compile(rf"(?<![\wçğıöşü.,/]){_NE_LISTE}\s*(?:numarayla|numara\s+ile)\s+(?:ekte|ilişikte)\s+sunduğumuz"),
    re.compile(rf"(?<![a-zçğıöşü])ek\s+listemizin\s+{_NE_LISTE}\s*\.?\s*(?:numaralı\s+|nolu\s+)?(?:sırasında(?:ki)?|sırada(?:ki)?|maddesinde(?:ki)?)"),
    re.compile(rf"(?<![a-zçğıöşü])(?:ekler(?:imiz)?\s+arasında)\s+{_NE_LISTE}\s*\.?\s*(?:numarada(?:ki)?|numaralı\s+sırada|sırada(?:ki)?)"),
)


def _ne_bul(low: str) -> list:
    out: list = []
    for rx in _NE_RES:
        out += [m for m in rx.finditer(low) if not any(m.start() < o.end() and m.end() > o.start() for o in out)]
    return sorted(out, key=lambda m: m.start())


def _ne_grup(text: str) -> list["_NetGroup"]:
    """Ağın ve S30'un hiç görmediği "N numaralı ek" yazımları ("7 nolu ektedir", "4 nolu ekimizle"); ayrı anahtar alanı."""
    low = tr_lower(text)
    if len(low) != len(text):
        return []
    dolu = [(g.tokens[0][1], g.tokens[-1][2]) for g in _net_groups(text) + _s30_groups(text)]
    dolu += [(m.start(), m.end()) for m in _TAG_RE.finditer(text)]
    out = []
    for m in _ne_bul(low):
        if any(m.start() < b and m.end() > a for a, b in dolu) or not _net_bracket_ok(text, m.start()):
            continue
        toks = []
        for x in re.finditer(_NE_SAYI, m.group("list")):
            n = int(x.group()) if x.group().isdigit() else _S30_CARD[x.group()]
            a, b = m.start("list") + x.start(), m.start("list") + x.end()
            if n > 0:
                toks.append((n, a, b, text[a:b]))
        if toks:
            out.append(_NetGroup(toks, [], "e", _ne_kendi(text, low, m)))
    return out


_NE_BASKA_BELGE_RE = re.compile(
    r"(?<![a-zçğıöşü])(?:dilekçe(?!miz)|rapor|sözleşme|şartname|protokol|poliçe|layiha|tutana[kğ]|karar|iddianame|müzekkere|"
    r"cevab|ihtarname|ilam|tensip|zapt|zabıt|dosyas[ıi])[a-zçğıöşü'’]*?(?:[nd][ae](?:ki)?|[nd][ae]n|n[ae]|y[ae]|n[ıiuü]n|[ıiuü]n)"
    r"(?![a-zçğıöşü])(?!\s+(?:ilişkin|dair|ait|göre|uyarınca|örne|suret|asl|fotokopi))")


def _ne_kendi(text: str, low: str, m: "re.Match") -> bool:
    """"N numaralı ekte" bu dilekçenin eki mi (belirsizse False: sorulur)."""
    s0, e0 = _sentence_bounds(text, m.start())
    once, sonra = low[s0:m.start()], low[m.end():e0]
    if re.search(r"(?:[-–—/]|(?<![a-zçğıöşü])ila)\s*$", once):
        return False   # aralık: eksik numara kalmasın
    once_d = re.sub(r"(?:işbu\s+|iş\s+bu\s+|bu\s+)?dilekçe(?:miz(?:in|de|e)?|nin)(?:\s+ek(?:i|inde)?)?\s*$", "", once)
    if "dilekçemiz" in once and _NE_ONCEKI_RE.search(" ".join(once[:once.find("dilekçemiz")].split()[-3:])):
        return False
    if _NE_BASKA_BELGE_RE.search(once_d) or re.search(r"(?:n[ıiuü]n|['’][ıiuü]n|s[ıiuü]n[ıiuü]n)\s*$", once_d):
        return False
    if _NE_SUNAN_RE.search(low[s0:e0]):
        return False
    return True


def _ne_kabul(text: str, g: "_NetGroup", dolu: list[tuple[int, int]]) -> "Optional[_NetGroup]":
    """Ağın sorduğu grup kendi "N numaralı ek" ifadesiyse kabul edilmiş (bütün numaralarıyla) grup; değilse None."""
    low = tr_lower(text)
    if len(low) != len(text):
        return None
    a0, b0 = g.tokens[0][1], g.tokens[-1][2]
    for m in _ne_bul(low):
        if not (a0 < m.end() and b0 > m.start()):
            continue
        if not _net_bracket_ok(text, m.start()) or not _ne_kendi(text, low, m):
            return None
        toks = list(g.tokens)
        for x in re.finditer(_NE_SAYI, m.group("list")):
            n = int(x.group()) if x.group().isdigit() else _S30_CARD[x.group()]
            a, b = m.start("list") + x.start(), m.start("list") + x.end()
            if n > 0 and all(t[0] != n for t in toks) and not any(a < tb and b > ta for ta, tb in dolu):
                toks.append((n, a, b, text[a:b]))
        return _NetGroup(sorted(toks, key=lambda t: t[1]), g.mids, g.family, True, g.hint, g.rejected)
    return None


_BA_BAS_RE = re.compile(
    r"(?:e-)?(?:(?:" + "|".join(sorted(_AD_KOKLERI + ("dilekçe", "beyan", "başvuru", "savunma", "itiraz", "ibraname",
                                                      "epikriz", "pafta", "cüzdan", "plan", "tercüme", "çeviri", "alındı", "çıktı", "cevap", "cevab",
                                                      "not", "cd", "emir", "emr"), key=len, reverse=True))
    + r")(?:['’]?)" + _AD_EK + r")")
_BA_EDAT = ("ilişkin", "dair", "ait", "göre", "uyarınca", "gereğince", "gereği", "rağmen", "dayalı", "konu", "sonra",
            "önce", "kapsamında", "hakkında", "için", "üzerine", "istinaden", "karşı", "dayanak", "altındaki", "nedeniyle")
_BA_KOPUK = frozenset(("ancak", "fakat", "ama", "oysa", "rağmen", "halde", "iken", "karşın"))
# belge ile atıf arasında durabilen "sunma" sözleri
_BA_HAFIF_RE = re.compile(
    r"(?:sun|ibraz|ekle|takdim|görül|anlaşıl|mevcut|bulun|yer|alan|almakta|sabit|olup|olarak|ekte|ekli|ekinde|ekimiz|ilişik|"
    r"dilekçe|dosya|mahkeme|tarafımız|sayın|aslı|asıl|suret|örne|fotokopi|onaylı|tarih|numaralı|sayılı|kazandır|veril|edil|ettiği|"
    r"ediyor|olunur|yine|ayrı|mahkemenize|topluca|sırasıyla|incelen|değerlendir|takdir|açıkça|ayrıca|birlikte|nitekim|işbu|husus|ortamında|cd)\w*|de|da|dahi|ise|ve|bu|\d\S*")
_BA_KANIT_RE = re.compile(r"göster|ortaya|kanıtla|ispat|teyit|doğrula|sabit|anlaşıl|görül|belgele|tespit|belirtil|yazılı|kayıtlı")
# "-an/-en" ile bittiği için ortaç sanılan ad niteleyicileri
_BA_NITELEYICI = frozenset(("ekran", "encümen"))
_BA_ORTAC_RE = re.compile(r"\w*(?:d[ıiuü]ğ|t[ıiuü]ğ)\w+|\w+(?:m[ıiuü]ş|[ae]c[ae]k)|dayanak|olan|ilgili|anılan|alacağı|borcu")


def _ba_sozler(s: str) -> list[str]:
    return [w.strip(".'’“”\"") for w in re.findall(r"[^\s()\[\],;:.!?]+(?:[.'’/][^\s()\[\],;:.!?]+)*|[,;:]", s)]


def _ba_bas_mi(w: str) -> bool:
    low = tr_lower(w)
    return bool(_BA_BAS_RE.fullmatch(re.sub(r"(?<=[a-zçğıöşü])['’](?=[a-zçğıöşü])", "", low))) \
        and not low.startswith("dilekçemiz") and low != "dosya"


def _ba_dilekce_eki(words: list[str], j: int) -> bool:
    """"… dilekçe ekinde sunulmuştur": bu dilekçenin kendisi, belge adı değil."""
    return tr_lower(words[j]).startswith("dilekçe") and j + 1 < len(words) and bool(re.fullmatch(r"ek(?:i|inde|indeki|ine|li)", tr_lower(words[j + 1])))


def _ba_degil(words: list[str], j: int) -> bool:
    """"el yazısı", "dilekçe ekinde": belge adının başı değil."""
    return _ba_dilekce_eki(words, j) or (j > 0 and tr_lower(words[j - 1]) == "el" and tr_lower(words[j]).startswith("yazı"))


def _ba_yalin(w: str) -> str:
    """Belge adının baş sözcüğü yalın hâle: "raporunu"->"raporu", "ibranameyi"->"ibraname", "faturalara"->"faturalar"."""
    low = tr_lower(w)
    for desen in (r"(.+?(?:s[ıiuü]|l[ae]r[ıi]|[^aeıioöuü][ıiuü]))n(?:[ıiuü]n?|[ae]|d[ae]n?(?:ki)?)", r"(.+?l[ae]r)(?:[ae]|d[ae]n?)",
                  r"(.+?[aeıioöuü])(?:y[ıiuüae]|yl[ae]|d[ae]n?)", r"(.+?)(?:[ıiuü]m[ıiuü]z(?:[ıiuüae]|d[ae]n?)?|d[ae]n|t[ae]n)"):
        m = re.fullmatch(desen, low)
        if m and _ba_bas_mi(m.group(1)):
            w = w[:len(m.group(1))]
            break
    low = tr_lower(w)
    if low.startswith("tutanağ") and len(low) == 7:
        w = w[:6] + "k"
    return w


def _ba_obek(words: list[str], j: int) -> str:
    """``words[j]`` baş sözcüğünün öbeği (önündeki niteleyiciler + "ve/ile" ile bağlı yalın ad)."""
    low = tr_lower(words[j])
    k, obek = _ad_obegi(words, j)
    for n in range(len(obek) - 2, -1, -1):   # niteleyiciler ortaç / edat / durak sözcüğünde kesilir
        w = tr_lower(obek[n])
        if _BA_ORTAC_RE.fullmatch(w) or w in _AD_DURAK or w in _BA_EDAT:
            obek, k = obek[n + 1:], k + n + 1
            break
    while k and tr_lower(words[k - 1]) in _BA_NITELEYICI:
        obek, k = [words[k - 1]] + obek, k - 1
    if k and low.startswith("şerh") and tr_lower(words[k - 1]) == "tebliğ":
        obek, k = [words[k - 1]] + obek, k - 1
    while k and len(obek) < 4 and _ba_bas_mi(words[k - 1]) and _ba_yalin(words[k - 1]) == words[k - 1]:
        obek, k = [words[k - 1]] + obek, k - 1
    # "Aracın onarım bedeli servis faturası": tamlayanlı konu adı ("onarım bedeli") belge adının parçası değil
    if k and re.search(r"[ıiuü]n$", tr_lower(words[k - 1])):
        for n in range(len(obek) - 3, -1, -1):
            if re.search(r"[^aeıioöuü][ıiuü]$|s[ıiuü]$", tr_lower(obek[n])):
                obek, k = obek[n + 1:], k + n + 1
                break
    obek = obek[:-1] + [_ba_yalin(words[j]) if not low.endswith("örneği") else words[j]]
    # parçanın en başındaki ad önceki atfın kendi belgesi olabilir ("Ek-4 çizelgesi ile bordrolar"): bağlanmaz
    if k >= 2 and tr_lower(words[k - 1]) in ("ve", "ile") and _ba_bas_mi(words[k - 2]) \
            and _ba_yalin(words[k - 2]) == words[k - 2] and not (k == 2 and words[0][:1].islower()):
        _a, onceki = _ad_obegi(words, k - 2)
        obek = onceki + [words[k - 1]] + obek
    return _yalin_baslik(" ".join(obek)) if len(obek) == 1 else " ".join(obek)


def _ba_uygun(ad: str) -> str:
    ws = [tr_lower(w) for w in ad.split()]
    if not ws or len(ws) == 1 and ws[0].startswith("dilekçe") or _is_non_doc(ad) or all(w in _ONCE_GENEL or w in _ONCE_GENEL_NITELEME or w in ("belgeler", "belgelerden")
                                        for w in ws):
        return ""
    return _baslik_bicimi(ad)


def _ba_onceki(parca: str) -> str:
    """Atıftan ÖNCEKİ bölgedeki en yakın uygun belge öbeği."""
    parca = re.sub(r"(?i)[(\[]?\s*(?:bkz|bakınız)\s*[.:]?\s*$", "", parca.rstrip(" ([“\""))
    parca = re.sub(r"(?i)(?:işbu\s+|bu\s+)?dilekçe(?:miz)?(?:in|nin)?\s+(?:ek(?:i|inde|ine)?\s*)?$", "", parca.rstrip(" (["))
    words = _ba_sozler(parca)
    while words and words[-1] in (",", ";", ":"):
        words.pop()
    for j in range(len(words) - 1, -1, -1):
        if not _ba_bas_mi(words[j]) or _ba_degil(words, j):
            continue
        low = tr_lower(words[j])
        rest = [tr_lower(w) for w in words[j + 1:] if w not in ",;:"]
        if rest and (rest[0] in _BA_EDAT or rest[0] == "birlikte" and re.search(r"(?:y|l[ae]r)?l[ae]$", low)):
            continue   # "makbuzlarla birlikte": asıl belge daha önde
        gen = _ad_tamlayan_yalin(words[j])
        if gen is None:
            m = re.fullmatch(r"(.+?(?:s[ıiuü]|l[ae]r[ıi]))n[ıiuü]n", low)
            gen = words[j][:len(m.group(1))] if m else None
        if gen is not None and rest:
            # "vekaletnamenin onaylı örneği": asıl ad tamlayandadır
            z = next((i for i, w in enumerate(rest[:3]) if re.match(r"örne|suret|asl|fotokopi", w)), None)
            if z is None or not all(_BA_HAFIF_RE.fullmatch(w) for w in rest[z:]):
                return ""
            ad = _ba_obek(words[:j] + [gen], j)
            return _ba_uygun(ad + (" fotokopisi" if rest[z].startswith("fotokopi") else ""))
        if rest and re.search(r"(?:[ıiuü]n[ae]|l[ae]r[ae]|[aeıioöuü]y[ae]|s[ıiuü]n[ae])$", low):
            return ""   # yönelme: "ihtarnameye rağmen", "sözleşmeye göre"
        if rest:
            if any(w in _BA_KOPUK for w in rest):
                return ""
            hafif = all(_BA_HAFIF_RE.fullmatch(w) for w in rest)
            if not hafif and not (len(rest) <= 25 and any(_BA_KANIT_RE.search(w) for w in rest[-5:])):
                return ""
        ad = _ba_uygun(_ba_obek(words, j))
        if ad and rest and rest[0].startswith(("örneğ", "suret")):   # "nüfus kayıt örneğiyle"
            ad += " örneği" if rest[0].startswith("örne") else " sureti"
        return ad
    return ""


def _ba_sonraki(parca: str) -> str:
    """Atıftan SONRAKİ bölgedeki ilk uygun belge öbeği ("Ek-1 ticaret sicil gazetesinden", "Ek-6 olarak sunduğumuz … X")."""
    parca = re.sub(r"^['’`´][A-Za-zÇĞİÖŞÜçğıöşü]+", "", parca).lstrip(" )]:=-–—")
    sunum = re.match(r"(?i)\s*(?:olarak\s+)?(?:sunduğumuz|sunulan|eklediğimiz|eklenen|ibraz\s+(?:ettiğimiz|edilen))", parca)
    parca = re.sub(r"(?i)^\s*(?:numaralı|nolu)\s+(?:belge|ek)\s+(?:olan\s+)?", "", parca)
    parca = re.split(r"(?<=[a-zçğıöşü])[.!?](?:\s|$)|;", parca)[0]
    words = _ba_sozler(parca)
    for i, w in enumerate(words[:16]):
        low = tr_lower(w)
        if low in _BA_KOPUK or _VERB_END_RE.search(_fold(low)) and not _ba_bas_mi(w):
            return ""
        if not _ba_bas_mi(w):
            continue
        j = i
        while j + 1 < len(words) and (_ba_bas_mi(words[j + 1]) or re.match(r"örneğ|suret", tr_lower(words[j + 1]))):
            j += 1
        if not sunum and j + 1 < len(words) and tr_lower(words[j + 1]) in _BA_EDAT:
            return ""
        if _ad_tamlayan_yalin(words[j]) is not None:
            return ""
        return _ba_uygun(_ba_obek(words, j))
    return ""


def _bolge_adi(context: str, raw: str, number: int) -> Optional[tuple[str, str, str]]:
    """(belge adı ya da "", atfın kendi bölgesi, diğer atıfların bölgeleri); atıf cümlede bulunamazsa None."""
    low = tr_lower(context)
    if len(low) != len(context) or not raw:   # aralık ortası ("EK 1-4" içindeki 2): ham metni yok
        return None
    ne = [(m.start(), m.end(), {int(x) if x.isdigit() else _S30_CARD[x] for x in re.findall(_NE_SAYI, m.group("list"))})
          for m in _NE_RE.finditer(low)]
    spans = [(a, b) for a, b, _n in ne]
    spans += [(m.start(), m.end()) for m in _TAG_RE.finditer(context) if not any(m.start() < b and m.end() > a for a, b in spans)]
    spans.sort()
    if raw.strip().isdigit():
        k = next((a for a, _b, ns in ne if number in ns), -1)
    else:
        k = context.find(raw)
    if k < 0:
        return None
    if not any(a <= k < b for a, b in spans):
        ic = next((a for a, _b in spans if k < a < k + len(raw)), None)   # ham metin "(Ek-1)" etiketi kapsar
        if ic is None:
            spans = sorted(spans + [(k, k + len(raw))])
        else:
            k = ic
    gruplar: list[list[tuple[int, int]]] = []
    for a, b in spans:
        if gruplar and re.fullmatch(r"\s*[)\]]?\s*(?:,|/|ve|ile|ila|-|–|\.\.)?\s*[(\[]?\s*", context[gruplar[-1][-1][1]:a]):
            gruplar[-1].append((a, b))
        else:
            gruplar.append([(a, b)])
    i = next(i for i, g in enumerate(gruplar) if any(a <= k < b for a, b in g))
    g = gruplar[i]
    bas = lambda x: gruplar[x - 1][-1][1] if x else 0   # noqa: E731
    son = lambda x: gruplar[x + 1][0][0] if x + 1 < len(gruplar) else len(context)   # noqa: E731
    once, sonra = context[bas(i):g[0][0]], context[g[-1][1]:son(i)]
    ilk_once, ilk_sonra = context[:gruplar[0][0][0]], context[gruplar[0][-1][1]:son(0)]
    etiket_once = not any(_ba_bas_mi(w) for w in _ba_sozler(ilk_once)) and bool(_ba_sonraki(ilk_sonra))
    parantezli = raw.startswith(("(", "[")) or once.rstrip().endswith(("(", "["))
    # "ödeme emrine (Ek-1) …": parantezli etiketin hemen önünde belge adı varsa atıf ONUNDUR (etiket-önce değil)
    onu = context[:gruplar[0][0][0]].rstrip(" ([")
    if parantezli and onu and _ba_onceki(onu) and _ba_bas_mi((_ba_sozler(onu) or [""])[-1]):
        etiket_once = False
    sunum = re.match(r"(?i)\s*olarak\s+(?:sunduğumuz|sunulan|eklediğimiz|eklenen|ibraz\s+(?:ettiğimiz|edilen))", sonra)
    sonraki_taraf = etiket_once or bool(sunum) or (
        not any(_ba_bas_mi(w) for w in _ba_sozler(once)) and len(gruplar) == 1)
    if parantezli and not etiket_once or re.match(r"\s*['’`´]\s*[dt][ae](?:d[ıi]r)(?![a-zçğıöşü])", sonra):
        sonraki_taraf = False
    kendi = sonra if sonraki_taraf else once
    diger = " ".join([context[bas(x):gruplar[x][0][0]] if not etiket_once else context[gruplar[x][-1][1]:son(x)]
                      for x in range(len(gruplar)) if x != i])
    # grubun numaraları (bir "N, M ve K numaralı ek" ifadesi birden çok numara taşır)
    nolar: list[tuple[int, int]] = []   # (aralık sırası, numara)
    for n, (a, b) in enumerate(g):
        ns = next((ns for x, _y, ns in ne if x == a), None)
        nolar += [(n, x) for x in sorted(ns)] if ns else [(n, -1)]
    if len(nolar) > 1:
        # "X ile Y Ek-1 ve Ek-2'de": sırayla eşlenir; eşlenemiyorsa (ve birden çok belge anılıyorsa) "Ek-N"
        if any(not re.fullmatch(r"\s*[)\]]?\s*(?:,|ve|ile)?\s*[(\[]?\s*", context[g[n - 1][1]:g[n][0]]) for n in range(1, len(g))):
            return None   # aralık ("Ek-1 ila Ek-3"): tek belge adı hepsini anlatabilir
        sira = [x for _n, x in nolar].index(number) if nolar[0][1] >= 0 and number in [x for _n, x in nolar] \
            else next(n for n, (a, b) in enumerate(g) if a <= k < b)
        metin = re.sub(r"(?i)sırasıyla|ayrı\s+ayrı", " ", once)
        ogeler = [p for p in re.split(r",|(?<!\w)(?:ve|ile)(?!\w)", metin) if p.strip()]
        n = len(nolar)
        adlar = [_ba_onceki(p) for p in ogeler[-n:]]
        fazla = any(_ba_onceki(p) for p in ogeler[:-n]) if "sırasıyla" not in low else False
        if len(ogeler) >= n and all(adlar) and len({tr_lower(a) for a in adlar}) == n and not fazla:
            return adlar[sira], ogeler[-n:][sira], None   # None: sırayla eşlendi
        if sum(1 for p in ogeler if any(_ba_bas_mi(w) for w in _ba_sozler(p))) >= 2:
            return f"Ek-{number}", "", once
        return None
    ad = _ba_sonraki(sonra) if sonraki_taraf else _ba_onceki(once)
    # "Borçlu ödeme emrine (Ek-1) …": belge yönelme hâlindeyse baştaki taraf adı cümlenin öznesidir, ada girmez
    ws = ad.split()
    if parantezli and len(ws) >= 3 and tr_lower(ws[0]) in ("borçlu", "alacaklı", "davalı", "davacı", "müvekkil") \
            and re.search(r"(?:n[ae]|y[ae])\s*[(\[]?\s*$", once):
        ad = " ".join(ws[1:])
        ad = ad[:1].replace("i", "İ").upper() + ad[1:]
    return ad, kendi, diger


def _ba_cop(ad: str) -> bool:
    """Belge adı olmayan artık: fiil / ortaç / araç hâli / tek başına "Evrak" gibi."""
    ws = tr_lower(ad).split()
    if not ws:
        return False
    return (ws[0] in ("numaralı", "nolu", "kendi") or ws[-1] == "rağmen"
            or any(re.fullmatch(r"\w+(?:d[ıi]k|t[ıi]k|ildik|ıldık)", w) for w in ws[-1:])
            or bool(re.fullmatch(r"(?:gösteren|belirten|içeren)", ws[0]))
            or bool(re.search(r"(?:l[ae]r|y)l[ae]$", ws[-1]))
            or len(ws) == 1 and ws[0] in ("evrak", "posta", "belge", "belgeler", "belgeleri", "dosya", "husus"))


def _ba_anilan(ad: str, context: str, raw: str) -> bool:
    """"İhtarnameye rağmen … (Ek-8)", "Sözleşme uyarınca …": anılan belge atfın belgesi değil."""
    ws = tr_lower(ad).split()
    low = tr_lower(context)
    if not ws or len(ws) > 3 or re.search(r"olarak\s+(?:sunduğumuz|sunulan|eklediğimiz)", low):
        return False
    govde = ws[-1][:max(4, len(ws[-1]) - 2)]
    gecen = list(re.finditer(r"(?<![a-zçğıöşü])" + re.escape(govde) + r"[a-zçğıöşü'’]*", low))
    if not gecen:
        return False
    k = context.find(raw)
    for m in gecen:
        if k >= 0 and (0 <= k - m.end() <= 3 or 0 <= m.start() - k - len(raw) <= 40):
            return False   # ad etiketin hemen yanında
        if not re.match(r"\s+(?:rağmen|uyarınca|gereğince|gereği|altındaki)(?![a-zçğıöşü])", low[m.end():]):
            return False
    return True


def _ba_birlikte(context: str, raw: str) -> str:
    """"X ile Y birlikte / tek ek hâlinde Ek-N": iki belge de bu ekte; tek atıflı cümlede ikisi birden ad olur."""
    low = tr_lower(context)
    k = context.find(raw)
    if k < 0 or len(low) != len(context) or len(list(_TAG_RE.finditer(context))) != 1:
        return ""
    once = context[:k]
    m = re.search(r"(?i)\s+(?:birlikte|tek\s+(?:bir\s+)?ek\s+(?:halinde|hâlinde|olarak))(?![a-zçğıöşü])", once)
    if not m:
        return ""
    parcalar = re.split(r"(?<!\w)(?:ve|ile)(?!\w)", once[:m.start()])
    if len(parcalar) != 2:
        return ""
    ilk = _ba_onceki(parcalar[0])
    son = _ba_onceki(re.sub(r"(?i)\s*eki\s+niteliğindeki", " ", parcalar[1]))
    if not ilk or not son:
        return ""
    return f"{ilk} ve {son[:1].replace('İ', 'i').replace('I', 'ı').lower() + son[1:]}"


#: "Sözleşme delil listemize Ek-3 olarak": eklenen yeri (dilekçenin kendisini) anan sözcükler ada girmez
_EKLENEN_YER_RE = re.compile(r"\s+(?:(?:işbu|bu)\s+)?(?:delil(?:ler)?\s+liste(?:mize|sine)|dilekçemize)(?=\s*\(?\s*$)", re.IGNORECASE)


def _ad_iyilestir(c: "_Cluster", eski: str) -> str:
    """Metin içi atfın adı: bugünkü ad düzgünse AYNEN; "Ek-N" / genel / kırpık / komşu atfın belgesiyse bölgeden."""
    inf = c.infos[0]
    k0 = inf.ref.context.find(inf.ref.raw_text)
    baglam = inf.ref.context if k0 < 0 else _EKLENEN_YER_RE.sub("", inf.ref.context[:k0]) + " " + inf.ref.context[k0:]
    r = _bolge_adi(baglam, inf.ref.raw_text, c.number)
    bos = f"Ek-{c.number}"
    if inf.yeni_kabul:
        return (r[0] if r and r[0] else bos)
    if r is None:
        return bos if _ba_cop(eski) else eski
    ad, kendi, diger = r
    if ad == bos:
        return bos   # birden çok belge, birden çok numara: hangisi olduğu bilinemiyor (ters ad yazılmaz)
    if diger is None:   # sırayla eşlenen belge: eski ad kendi parçasından değilse komşunundur
        ws = re.findall(r"\w+", tr_lower(eski))
        koku = [w[:max(4, len(w) - 3)] for w in ws]
        eksik = len(ad.split()) > len(ws) and all(w in tr_lower(ad) for w in koku)   # "Rapor" -> "Ekspertiz raporu"
        return eski if eski != bos and ws and not eksik and all(w in tr_lower(kendi) for w in koku) else ad
    birlesik = _ba_birlikte(inf.ref.context, inf.ref.raw_text)
    if birlesik and (eski == bos or all(w in tr_lower(birlesik) for w in re.findall(r"\w{4,}", tr_lower(eski)))
                     or tr_lower(eski) in tr_lower(birlesik)):
        return birlesik
    if _ba_cop(eski) or _ba_anilan(eski, inf.ref.context, inf.ref.raw_text):
        return ad if ad and not _ba_cop(ad) else bos
    if ad and tr_lower(eski) in ("kararı", "karar") and ad != eski:
        return ad
    if eski == bos:
        return ad if ad and not _ba_cop(ad) else bos
    ws = tr_lower(eski).split()
    govde = lambda s: [w[:max(4, len(w) - 3)] for w in re.findall(r"\w+", tr_lower(s))]   # noqa: E731
    kirpik = len(ws) == 1 and (ws[0] in _ONCE_GENEL or ws[0] in ("kayıt", "kayıtlar", "kayıtları")
                               or bool(re.search(r"(?:s[ıiuü]|l[ae]r[ıi]?)$", ws[0])))
    bozuk = bool(re.fullmatch(r"(?:\w+(?:d[ıiuü]ğ|t[ıiuü]ğ)\w+|dayanak|kapatılmıştır|\w+mıştır|\w+miştir)", ws[0])) if ws else False
    if ad and ad != eski and not _kanit_duser(eski, ad):
        if all(g in tr_lower(ad) for g in govde(eski)) and len(ad.split()) > len(ws):
            return ad   # aynı ad, eksik niteleyicisiyle ("Kayıt tablosu" -> "Nüfus kayıt tablosu")
        kirik = tr_lower(ad).startswith(tr_lower(eski)) and len(ad) - len(eski) <= 2   # "Servis faturas" -> "… faturası"
        if bozuk or kirik or kirpik and len(ad.split()) > 1:
            return ad
    g = govde(eski)
    if g and diger and all(x in tr_lower(diger) for x in g) and not all(x in tr_lower(kendi) for x in g) \
            and not re.search(r"\d", eski):   # komşu atfın belgesi alınmış
        if ad:
            return ad
        # atfın kendi belgesi yoksa (aralık: "Ek-1'den Ek-3'e kadar") ya da ad etiketin hemen yanındaysa dokunulmaz
        k = inf.ref.context.find(inf.ref.raw_text)
        yakin = " ".join(_ba_sozler(inf.ref.context[:k])[-4:] + _ba_sozler(inf.ref.context[k + len(inf.ref.raw_text):])[:4])
        if any(_ba_bas_mi(w) for w in _ba_sozler(kendi)) and not all(x in tr_lower(yakin) for x in g):
            return bos
    return eski


def _derive_title(c: _Cluster) -> str:
    if c.item or not c.infos or c.infos[0].ref.kind == ReferenceKind.NATURAL_LANGUAGE:
        return _derive_title_eski(c)
    bugun = _derive_title_bugun(c)
    if _satir_basi_adi(c.infos[0].ref.context, c.infos[0].ref.raw_text) or c.hint and not _HINT_CUMLE_RE.search(c.hint):
        return bugun
    yeni = _ad_iyilestir(c, bugun)
    if yeni != bugun:
        c.tek_cogul = False
        c.bolge_cogul = bugun == f"Ek-{c.number}" and bool(re.search(r"l[ae]r[ıi]?$", tr_lower(yeni)))
    return yeni


def _derive_title_bugun(c: _Cluster) -> str:
    ref = c.infos[0].ref
    ad = _satir_basi_adi(ref.context, ref.raw_text)
    if ad:
        return _clean_title(ad)
    eski = _derive_title_eski(c)
    if not (c.hint and not _HINT_CUMLE_RE.search(c.hint)):
        yeni = _clean_title(_atif_belge_adi(ref.context, ref.raw_text) or "")
        if yeni and yeni != eski and tr_lower(yeni) not in _TEK_BASINA_AD_DEGIL and _ad_kotu(eski, yeni, ref.context, ref.raw_text, c.number) \
                and (eski == f"Ek-{c.number}" or not _kanit_duser(eski, yeni)):
            c.tek_cogul = eski == f"Ek-{c.number}" and bool(re.fullmatch(r"\S+(?:ları|leri)", yeni))
            return _yalin_baslik(yeni)
    ws = tr_lower(eski).split()
    if all(_AD_ZAYIF_RE.fullmatch(w) or w in ("bir", "bu", "husus", "işbu") for w in ws) or ws in (["yazı"], ["yazısı"]):
        return f"Ek-{c.number}"
    return _yalin_baslik(eski)


def _derive_title_eski(c: _Cluster) -> str:
    t = _derive_title_ham(c)
    temiz = _BASLIK_ON_RE.sub("", t).strip(" ,;:")
    if temiz != t and not c.item:   # liste maddesinin yazılı adı değiştirilmez
        t = temiz[:1].replace("i", "İ").upper() + temiz[1:] if temiz else f"Ek-{c.number}"
    if c.infos and not c.item:
        # "Vardiya çizelgesi işbu dilekçenin 1 numaralı ekidir": belge adı cümlenin öznesidir
        om = re.match(r"\s*((?:[^\s.,;:()]+\s+){0,3}[^\s.,;:()]+?)\s*,?\s+(?:işbu|iş\s+bu)\s+dilekçe", c.infos[0].sent)
        if om and re.search(r"ek(?:idir|imizdir)", c.infos[0].sent) and (
                _is_noun(_fold(om.group(1).split()[-1])) or _fold(om.group(1).split()[-1]).startswith(_BASLIK_EKLER)):
            return _clean_title(om.group(1))
    if t == f"Ek-{c.number}" and c.infos:
        ref = c.infos[0].ref
        k = ref.context.find(ref.raw_text)
        if k >= 0:
            ad = _ek_oncesi_ad(ref.context[:k], ref.context[k + len(ref.raw_text):])
            if ad:
                return _clean_title(ad)
    return t


def _derive_title_ham(c: _Cluster) -> str:
    if c.item and c.item.title:
        return _clean_title(c.item.title)
    if c.hint and not _HINT_CUMLE_RE.search(c.hint):
        return _clean_title(c.hint)
    if not c.infos:
        return ""   # tablo satırı: başlık noktalamadan ibaretse atıf cümlesi de yoktur
    inf = c.infos[0]
    if inf.ref.kind == ReferenceKind.NATURAL_LANGUAGE:
        return _natural_title(inf.ref.raw_text)
    t = re.sub(r"^\s*\d{1,3}[.)]\s*", "", inf.sent)
    sent_start = inf.ref.context.find(inf.ref.raw_text)
    before = inf.ref.context[:sent_start] if sent_start >= 0 else t
    after = inf.ref.context[sent_start + len(inf.ref.raw_text):] if sent_start >= 0 else ""
    # "Sözleşme delil listemize / işbu dilekçemize Ek-3 olarak": dilekçenin kendisini anan sözcükler belge adı değil
    before = re.sub(r"(?:\s+(?:işbu|iş\s+bu|bu))?\s+(?:delil\s+liste\w*|dilekçe\w*)\s*$", "", before,
                    flags=re.IGNORECASE)
    # 0) "… sevk irsaliyesi ve faturayı Ek-1 olarak sunuyoruz": belirtme hâlindeki nesne öbeği
    obj = _object_phrase(before, after)
    if obj:
        return _clean_title(obj)
    # 1) etiketin hemen önündeki belge adı ("… imzalanan Sözleşme (Bkz. Ek-1)")
    bw = re.sub(r"\(?\s*(?:bkz|bakınız)\.?\s*$", "", before.rstrip(" ("), flags=re.I).split()[-4:]
    phrase = _noun_phrase(bw, from_end=True)
    if phrase:
        return _clean_title(phrase)
    # 2) etiketten sonra gelen belge adı ("EK-5'de yer alan yazışma kayıtları", "EK-6 e-postanın")
    after = re.sub(r"^[’'`´][A-Za-zÇĞİÖŞÜçğıöşü]{1,5}", "", after).lstrip(" )")
    phrase = _noun_phrase(after.split()[:6], from_end=False)
    if phrase:
        return _clean_title(phrase)
    # 3) cümlenin içinde, etikete en yakın belge adı ("… “Yetkilendirme Belgesi” (Letter of Appointment) ile
    #    … atanmıştır (Bkz. Ek-1)", "… 26.04.2026 tarihli … Nihai Fatura ile … iletilmiştir (Bkz. Ek-2)")
    phrase = _sentence_doc_phrase(before)
    if phrase:
        return _clean_title(phrase)
    return f"Ek-{c.number}"


_ND = (r"\d{1,2}[./-]\d{1,2}[./-]\d{4}|(?:19|20)\d{2}-\d{1,2}-\d{1,2}|"
       r"\d{1,2}\s+[A-Za-zÇĞİÖŞÜçğıöşü]+\s+\d{4}")
_INCIDENTAL_DATE_RE = re.compile(
    r"(" + _ND + r")"
    r"(?=\s*(?:’|')?\s*(?:tarihinden|tarihine|tarihleri|tarihi\s+itibar|itibar|ile\s+\d|ila|-\s*\d))", re.I)


def _drop_incidental_dates(text: str) -> str:
    """Belgenin kendi tarihi olmayan tarihleri atar: '25.04.2026 tarihinden itibaren görev yapan',
    '29 Mart 2026 ile 25 Nisan 2026 tarihleri arasında'. Bunlar başka belgelerle yanlış eşleşmeye yol açıyordu."""
    text = re.sub(r"(" + _ND + r")\s+(?:ile|ila|-)\s+(" + _ND + r")\s+tarihleri", " tarihleri", text, flags=re.I)
    return _INCIDENTAL_DATE_RE.sub(" ", text)


_OBJ_TRAIL = {"işbu", "isbu", "dilekçeye", "dilekçemize", "de", "da", "ayrıca", "sayın", "mahkemenin", "dikkatine"}
_OBJ_STOP = {"ilişkin", "dair", "ait", "olan", "ile", "için", "gibi", "olarak", "üzere", "bu", "şu", "anılan",
             "söz", "konusu", "işbu", "ve/veya"}
_ACC_RX = re.compile(r"(?<=[aeıioöuü])(?:y|n)[ıiuü]$|(?<=[a-zçğıöşü]{3}[lr]er)i$|(?<=[a-zçğıöşü]{3}[lr]ar)ı$")


def _strip_acc(w: str) -> str:
    """Belirtme hâli eki: faturayı→fatura, tablosunu→tablosu, örneklerini→örnekleri, tutanağı→tutanak
    (ünsüz yumuşaması geri alınır; iyelik -sı/-si korunur)."""
    if re.search(r"[aeıioöuü]ğ[ıiuü]$", w) and _is_noun(_fold(w[:-2] + "k")):
        return w[:-2] + "k"
    return _ACC_RX.sub("", w)


def _object_phrase(before: str, after: str) -> str:
    """'X'i Ek-N olarak sunuyoruz' kalıbında X (en çok 8 sözcük, bağlaçla birleşmiş belge adları)."""
    words = [w.strip(".,;:()\"'“”‘’") for w in before.split()]
    while words and (_fold(words[-1]) in {_fold(x) for x in _OBJ_TRAIL} or not words[-1]):
        words.pop()
    if not words or not re.search(r"(?:y|n)[ıiuü]$", words[-1]) or not _is_doc_word(_strip_acc(words[-1])):
        return ""
    out: list[str] = []
    for w in reversed(words[-10:]):
        fw = _fold(w)
        if fw in {_fold(x) for x in _OBJ_STOP} or re.search(r"\d", w) or len(out) >= 8:
            break
        if fw not in ("ve", "ile") and not _is_doc_word(_strip_acc(w)) and (
                _VERB_END_RE.search(fw) or re.search(r"(?:an|en|dığı|diği|duğu|düğü|tığı|tiği)$", fw)):
            break
        out.insert(0, _strip_acc(w))
    while out and _fold(out[0]) in ("ve", "ile"):
        out.pop(0)
    return " ".join(out) if len(out) >= 2 else ""


def _sentence_doc_phrase(before: str, max_dist: int = 15) -> str:
    words = re.sub(r"\(?\s*(?:bkz|bakınız)\.?\s*$", "", before.rstrip(" ("), flags=re.I).split()
    n = len(words)
    for i in range(n - 1, max(-1, n - 1 - max_dist), -1):
        w = words[i].strip(".,;:()\"'“”‘’")
        if not w or re.search(r"\d", w) or not _is_doc_word(w) or \
                _fold(w).startswith(("fatural", "dilekce", "gorusme", "yazili", "kayitli", "tespit")):
            continue  # "faturalandırılmış", "yazılı olarak", "görüşmeleri" belge adı değil; "dilekçemiz" bu dilekçe
        head = _strip_case(w)
        parts = [head]
        j = i - 1
        while j >= 0 and len(parts) < 3:  # önündeki büyük harfli niteleyiciler: "Nihai Fatura", "Arabuluculuk Son Tutanağı"
            p = words[j].strip(".,;:()\"'“”‘’")
            if p[:1].isupper() and p.isalpha() and _fold(p) not in _NOT_TITLE:
                parts.insert(0, p)
                j -= 1
            else:
                break
        title = " ".join(parts)
        # hemen önünde "26.04.2026 tarihli (ve … numaralı)" varsa tarih başlığa katılır (eşleştirme ipucu)
        pre = " ".join(words[max(0, j - 5):j + 1])
        dm = re.search(r"(\d{1,2}[./]\d{1,2}[./]\d{4})\s+tarihli\b", pre, re.I)
        if dm:
            title = f"{dm.group(1)} tarihli {title}"
        # ardından gelen yabancı karşılık: "(Letter of Appointment)"
        rest = " ".join(words[i + 1:i + 6])
        pm = re.match(r"\(([A-Za-z][A-Za-z /&-]{2,40})\)", rest)
        if pm:
            title += f" ({pm.group(1)})"
        return title
    return ""


_CASE_END_RE = re.compile(r"(?:ndaki|ndeki|daki|deki|taki|teki|nda|nde|ndan|nden|dan|den|tan|ten|nın|nin|nun|nün"
                          r"|ında|inde|unda|ünde|da|de|ta|te|na|ne|ya|ye)$")
_NOT_TITLE = {"tarihli", "tarih", "ve", "ile", "toplam", "tutarlı", "alan", "yer", "olan", "gelen", "verilen",
              "ilgili", "söz", "konusu", "bu", "işbu", "ilk", "son", "ilişkin", "dair", "ait", "anılan",
              "sunulan", "sunduğumuz", "eklenen", "ekli", "ekte", "ekteki", "kesilen", "düzenlenen", "gönderilen"}


def _strip_case(word: str) -> str:
    """'kayıtlarında' -> 'kayıtları', 'e-postanın' -> 'e-posta' (en fazla bir hâl eki)."""
    w = _strip_acc(_APOS_SUFFIX_RE.sub("", word.strip(".,;:()\"'")))   # "faturayı" -> "fatura"
    m = _CASE_END_RE.search(w)
    return w[:m.start()] if m and len(w) - len(m.group()) >= 4 else w


def _is_doc_word(word: str) -> bool:
    f = _fold(_strip_case(word))
    return _is_noun(f) or "posta" in f or f.startswith(("mail", "yazışma", "yazisma", "kayıt", "kayit"))


_VERB_END_RE = re.compile(r"(?:mi[sş]tir|mu[sş]tur|mü[sş]tür|mı[sş]tır|maktadır|mektedir|mistir|mustur|dir|dır|"
                          r"tir|tır|dur|dür|tur|tür|miştir|edilmiştir|yapılmıştır|sunulmuştur)$")


def _noun_phrase(words: list[str], from_end: bool) -> str:
    """Belge adı öbeği: bir belge sözcüğü + önündeki en fazla bir niteleyici (yazışma kayıtları, banka dekontu)."""
    seq = list(reversed(words)) if from_end else words
    for i, w in enumerate(seq):
        if re.search(r"\d", w) or not _is_doc_word(w):
            # etiketten hemen önceki bir-iki fiil atlanır: "“Sözleşme” imzalamıştır (Bkz. Ek-1)"
            if from_end and not (i < 2 and _VERB_END_RE.search(_fold(w.strip(".,;:()\"'“”")))):
                return ""
            continue
        idx = len(words) - 1 - i if from_end else i
        head = _strip_case(words[idx])
        prev = words[idx - 1].strip(".,;:()\"'") if idx > 0 else ""
        if prev and prev.isalpha() and len(prev) > 2 and _fold(prev) not in _NOT_TITLE \
                and not re.search(r"(dığı|diği|duğu|düğü|tığı|tiği|tuğu|tüğü)$", prev):
            return f"{prev} {head}"
        return head
    return ""


def _context_subject(c: _Cluster) -> str:
    inf = c.infos[0] if c.infos else None
    if not inf:
        return ""
    s = _TAG_RE.sub("", inf.sent)
    s = re.sub(r"\(\s*[,\s]*\)", "", s)
    s = re.sub(r"^\s*\d{1,3}[.)]\s*", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:200]


# --- Y4: dilekçe türü (kural tabanlı; başlık / "KONU:" satırı) ---------------------------------------------------------
# Desenler _fold (ı->i) çıktısına uygulanır. Sıra önemlidir: özel olan genel olandan önce ("cevaba cevap" "cevap"tan, "bilirkişi raporuna itiraz" "itiraz"dan önce).
_PTYPE_RULES: tuple[tuple[str, "re.Pattern[str]"], ...] = (
    ("bilirkisi_itiraz", re.compile(r"bilirkişi.{0,40}itiraz|rapor\w*\s+(?:karş[ıi]\s+)?itiraz|rapora\s+(?:karş[ıi]\s+)?itiraz")),
    ("ikinci_cevap", re.compile(r"ikinci\s+cevap|düplik|cevab\w*\s+cevab\w*\s+cevap")),
    ("cevaba_cevap", re.compile(r"cevab\w*\s+(?:karş[ıi]\s+)?cevap|replik|cevap\s+dilekçe\w*\s+(?:karş[ıi]|cevap)|"
                                r"cevap\w*\s+karş[ıi]\s+(?:beyan|diyecek|savunma)|cevap\s+dilekçesine\s+(?:karş[ıi]|cevap)")),
    ("cevap", re.compile(r"(?<![a-zçğıöşü])cevap(?:\s+dilekçe|\s+layiha|lar[ıi]m[ıi]z|\s+veren|$|\s*:)")),
    ("istinaf", re.compile(r"istinaf")),
    ("temyiz", re.compile(r"temyiz")),
    ("itiraz", re.compile(r"itiraz")),
    ("beyan", re.compile(r"beyan\s+dilekçe|beyanlar[ıi]m[ıi]z|(?:^|\s)beyan(?:\s|$)")),
    ("dava", re.compile(r"dava\s+dilekçe|dava\s+layiha|dava(?:s[ıi]n[ıi]n|s[ıi]|n[ıi]n)\s+(?:aç[ıi]lma|ikame)|"
                        r"davan[ıi]n\s+(?:aç[ıi]lma|ikame)")),
)
_KONU_RE = re.compile(r"\s*(?:konu|konusu)\s*[:：]\s*(.*)$", re.IGNORECASE | re.DOTALL)
PTYPE_SCAN_PARAS = 15


def _title_petition_type(line: str) -> Optional[str]:
    s = line.strip()
    km = _KONU_RE.match(s)
    if km:
        body = km.group(1)[:300]
    else:
        letters = [c for c in s if c.isalpha()]
        upper = sum(1 for c in letters if c.isupper())
        # başlık: kısa ve büyük harfli ("DAVA DİLEKÇESİ") ya da en çok 6 sözcüklü, noktalama/rakam taşımayan başlık satırı
        # ("Cevap Dilekçesi"); gövde cümleleri ("Dava dilekçemiz ekinde …") başlık sayılmaz
        short_title = len(s.split()) <= 6 and not s.rstrip().endswith((".", ";", ",")) and not re.search(r"\d", s)
        if len(s) > 100 or not letters or not (upper >= 0.7 * len(letters) or short_title):
            return None
        body = s
    f = _fold(body)
    for typ, rx in _PTYPE_RULES:
        if rx.search(f):
            return typ
    return None


def detect_petition_type(paras: list[str]) -> Optional[str]:
    """Dilekçenin türü: ilk ~15 dolu paragrafta başlık ya da "KONU:" satırından. Değerler: dava, cevap, cevaba_cevap,
    ikinci_cevap, beyan, istinaf, temyiz, itiraz, bilirkisi_itiraz; belirlenemezse None (bugünkü şüpheli-sor davranışı)."""
    seen = 0
    for p in paras:
        if not p.strip():
            continue
        seen += 1
        if seen > PTYPE_SCAN_PARAS:
            break
        t = _title_petition_type(p)
        if t:
            return t
    return None


PETITION_TYPES: tuple[str, ...] = tuple(dict.fromkeys(t for t, _rx in _PTYPE_RULES))   # Y4: izinli tür kümesi


def petition_type_matters(paras: list[str]) -> bool:
    """Y4 model yedeği için: dilekçe türü bilinseydi sonucu değişecek bir atıf var mı? ('dava/cevap … dilekçemize Ek-N':
    türe göre bu dilekçenin eki ya da önceki dilekçenin eki). Yalnız kural yolu tür bulamadığında anlamlıdır."""
    for p in paras:
        if not p.strip():
            continue
        text = _mask_drafts(_alpha_tags_to_digits(p))
        for m in _TAG_RE.finditer(text):
            if not _is_foreign_tag(text, m.start(), m.end(), None):
                continue
            if any(not _is_foreign_tag(text, m.start(), m.end(), t) for t in PETITION_TYPES):
                return True
    return False


def analyze_petition(path: str | Path, use_llm: bool = True, ocr_quotes: bool = True,
                     numbered_only: bool = True, include_foreign: bool = False,
                     petition_type_hint: Optional[str] = None, delil_modu: Optional[str] = None,
                     onceki_son_ek_no: int = 0, devam_cevabi: Optional[str] = None) -> PetitionAnalysis:
    """``petition_type_hint`` (Y4 model yedeği): kural yolu dilekçe türünü bulamazsa kullanılacak tür (izinli kümeden);
    kural bir tür bulursa kural kazanır. ``delil_modu``: "Delil N" ile "Ek N" birlikte sorusunun cevabı ("ayri" | "tek" |
    None = cevap yok, bugünkü davranış: Delil aday olarak sorulur). ``onceki_son_ek_no`` (P1/S25): önceki dilekçenin son
    ek numarası (0 = yok); ``devam_cevabi``: "ekler EK-k'dan başlıyor, devamı mı?" sorusunun cevabı ("hayir" = eski
    davranış; None/"evet" = 0 iken otomatik fark etme açık)."""
    gunluk_maske.dilekce_adi_kaydet(Path(path).name)
    if Path(path).suffix.lower() in (".doc", ".rtf", ".odt"):
        return _analyze_legacy(Path(path), use_llm, ocr_quotes, numbered_only, include_foreign, petition_type_hint,
                               delil_modu, onceki_son_ek_no, devam_cevabi)
    paras, ftype, has_table = read_petition(path)
    table_items: list[tuple[int, str, str]] = []
    if ftype == FileType.DOCX and has_table:
        from docx import Document

        table_items = docx_table_items(Document(str(path)))
    analysis = analyze_paragraphs(paras, Path(path), ftype, has_table, use_llm=use_llm, table_items=table_items,
                                  numbered_only=numbered_only, include_foreign=include_foreign,
                                  petition_type_hint=petition_type_hint, delil_modu=delil_modu,
                                  onceki_son_ek_no=onceki_son_ek_no, devam_cevabi=devam_cevabi)
    if ftype == FileType.DOCX:
        analysis.issues.extend(_unread_region_issues(Path(path)))
    if ftype == FileType.DOCX and ocr_quotes and analysis.annexes:
        attach_quoted_images(analysis, Path(path))
    return analysis


def _analyze_legacy(path: Path, use_llm: bool, ocr_quotes: bool, numbered_only: bool, include_foreign,
                    petition_type_hint: Optional[str], delil_modu: Optional[str] = None,
                    onceki_son_ek_no: int = 0, devam_cevabi: Optional[str] = None) -> PetitionAnalysis:
    """K11: .doc/.rtf/.odt. Delil tablosu satırları ``table_items`` olarak (docx ile aynı); ``.doc`` Word/LibreOffice
    ile geçici .docx'e çevrildiyse üst/alt bilgi uyarısı ve alıntı görseli OCR'ı da çalışır (geçici dosya sonra silinir).
    ``source_path`` her zaman ORİJİNAL dosyadır."""
    from src.parsers.legacy_petition import open_legacy

    with open_legacy(path) as ld:
        analysis = analyze_paragraphs(ld.paras, path, ld.ftype, ld.has_table, use_llm=use_llm,
                                      table_items=ld.table_items, numbered_only=numbered_only,
                                      include_foreign=include_foreign, petition_type_hint=petition_type_hint,
                                      delil_modu=delil_modu, onceki_son_ek_no=onceki_son_ek_no,
                                      devam_cevabi=devam_cevabi)
        if ld.docx_path is not None:
            analysis.issues.extend(_unread_region_issues(ld.docx_path))
            if ocr_quotes and analysis.annexes:
                attach_quoted_images(analysis, ld.docx_path)
    return analysis


def _unread_region_issues(path: Path) -> list[ConsistencyIssue]:
    """K4a: üst/alt bilgi okunmaz; içinde "Ek-N" benzeri atıf varsa bilgi uyarısı döner (numaralandırma sorusunu
    tetiklemez). Metin kutusu, tablo, sdt, dipnot/sonnot OKUNUR; onlar için uyarı yoktur."""
    from docx import Document

    from src.parsers.docx_paragraphs import unread_region_notes

    try:
        notes = unread_region_notes(Document(str(path)))
    except Exception as exc:  # noqa: BLE001 — uyarı üretilemese de analiz sürmeli
        log.info("Üst/alt bilgi taranamadı: %s", exc)
        return []
    return [ConsistencyIssue(
        type=ConsistencyIssueType.UNREAD_REGION,
        message=f"Word'ün {label} bölümünde {n} ek atfı var; okunmadı, kontrol edin.") for label, n in notes]


def promote_suggestions(analysis: PetitionAnalysis) -> PetitionAnalysis:
    """Kullanıcı onayıyla önerilen ('… ekinde sunulan …') belgeleri ek olarak kabul eder."""
    if analysis.annexes or not analysis.suggested_annexes:
        return analysis
    a = analysis.model_copy(update={"annexes": list(analysis.suggested_annexes), "suggested_annexes": []})
    a.issues = check_annex_consistency(a) + [i for i in analysis.issues
                                             if i.type in (ConsistencyIssueType.UNREAD_REGION,
                                                           ConsistencyIssueType.DELIL_DUPLICATE_NUMBER,
                                                           ConsistencyIssueType.DELIL_SKIPPED_NUMBER,
                                                           ConsistencyIssueType.DELIL_OUT_OF_ORDER)]
    return a


_A_NS = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_R_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
QUOTE_LOOKBACK = 3          # atıftan önce en çok kaç paragraf geriye bakılır
QUOTE_MAX_IMAGES = 20       # dilekçe başına OCR'lanacak en çok görsel


def docx_paragraph_images(path: Path) -> dict[int, list[bytes]]:
    """Paragraf indeksi -> o paragraftaki gömülü görsellerin baytları. Dizin, ``read_petition``/``apply_numbering_fix``
    ile AYNI mantıksal paragraf dizinidir (docx_paragraphs); metin kutusundaki görsel kutu paragrafına yazılır;
    dipnot paragrafındaki görsel kendi bölümünün ilişkilerinden okunur."""
    from docx import Document

    from src.parsers.docx_paragraphs import logical_paragraphs, own_descendants

    doc = Document(str(path))
    out: dict[int, list[bytes]] = {}
    for i, lp in enumerate(logical_paragraphs(doc)):
        blobs = []
        related = getattr(lp.part, "related_parts", None) or doc.part.related_parts
        for blip in own_descendants(lp.par._p, _A_NS + "blip"):
            rid = blip.get(_R_NS + "embed")
            part = related.get(rid) if rid else None
            if part is not None and getattr(part, "blob", None):
                blobs.append(part.blob)
        if blobs:
            out[i] = blobs
    return out


def attach_quoted_images(analysis: PetitionAnalysis, path: Path) -> None:
    """Etiketli atıftan hemen önceki (yalnızca görsel içeren) paragraflardaki alıntı görsellerini OCR'lar ve
    ``PetitionAnnex.quoted_text`` alanına yazar. Bilirkişi raporu kesiti gibi eklerde tarih/tür aynı olduğundan
    ekleri birbirinden ayıran tek bilgi çoğu zaman bu alıntıdır."""
    try:
        images = docx_paragraph_images(path)
    except Exception as exc:  # noqa: BLE001
        log.info("Dilekçe görselleri okunamadı: %s", exc)
        return
    if not images:
        return
    from src.parsers.client_folder_indexer import ocr_image_bytes, tesseract_available

    if not tesseract_available():
        return
    ref_paras = {r.paragraph_index for a in analysis.annexes for r in a.references
                 if r.kind == ReferenceKind.INLINE_TAG}
    budget = QUOTE_MAX_IMAGES
    cache: dict[int, str] = {}
    for a in analysis.annexes:
        texts = []
        for r in a.references:
            if r.kind != ReferenceKind.INLINE_TAG:
                continue
            for q in range(r.paragraph_index, max(-1, r.paragraph_index - QUOTE_LOOKBACK - 1), -1):
                if q != r.paragraph_index and (q in ref_paras or len(analysis.paragraphs[q].strip()) > 40):
                    break  # başka bir atfa ya da gövde metnine ulaşıldı
                for k, blob in enumerate(images.get(q, [])):
                    key = hash((q, k))
                    if key not in cache and budget > 0:
                        budget -= 1
                        cache[key] = ocr_image_bytes(blob)
                    if cache.get(key):
                        texts.append(cache[key])
        if texts:
            a.quoted_text = normalize_text("\n".join(texts))[:6000]
    n = sum(1 for a in analysis.annexes if a.quoted_text)
    if n:
        log.info("Dilekçedeki alıntı görselleri okundu: %d ek için parmak izi çıkarıldı", n)


def analyze_paragraphs(paras: list[str], source: Path, ftype: FileType, has_table: bool = False,
                       use_llm: bool = True,
                       table_items: Optional[list[tuple[int, str, str]]] = None,
                       numbered_only: bool = True, include_foreign: bool = False,
                       petition_type_hint: Optional[str] = None, delil_modu: Optional[str] = None,
                       onceki_son_ek_no: int = 0, devam_cevabi: Optional[str] = None) -> PetitionAnalysis:
    """``onceki_son_ek_no`` / ``devam_cevabi`` (P1/S25): bkz. ``analyze_petition``. ``delil_modu``: "Delil N" ile "Ek N"
    birlikte sorusunun cevabı ("ayri" | "tek" | None). ``petition_type_hint``:
    kural yolu dilekçe türünü bulamazsa kullanılacak tür (Y4 model yedeği; izinli
    ``PETITION_TYPES`` dışı değer yok sayılır). ``table_items``: dilekçedeki ek tablosunun (Ek No, Ne Olduğu, Neyi İspatladığı) satırları; varsa
    ek başlığı ve ispat konusu için metinden çıkarılandan önceliklidir, metinde atfı olmayan ekleri de ekler.

    ``numbered_only`` (aşama 1, varsayılan): yalnızca avukatın açıkça numaralandırdığı atıflar (metindeki EK-N,
    delil listesi, ek tablosu) ek sayılır. "… ekinde sunulan …" gibi doğal dil ifadeleri ek sayılmaz; dilekçede
    hiç numaralı atıf yoksa bunlar ``suggested_annexes`` olarak döner ve kullanıcıya sorulur."""
    # "Ek-A" / "Ek-II" -> "Ek-1" / "Ek-2 " (aynı uzunluk). Damga ve tablo Arap rakamıyla yazılır; Word'de numara
    # düzeltmesi bu biçimdeki etiketleri bulamayabilir (bilinen sınır).
    paras = [_alpha_tags_to_digits(p) for p in paras]
    ptype = detect_petition_type(paras)
    if ptype is None and petition_type_hint in PETITION_TYPES:
        ptype = petition_type_hint
    onceki_son = max(0, int(onceki_son_ek_no or 0))
    if numbered_only:
        a = _analyze(paras, source, ftype, has_table, use_llm, table_items, natural=False,
                     include_foreign=include_foreign, petition_type=ptype, delil_modu=delil_modu,
                     onceki_son=onceki_son, devam_cevabi=devam_cevabi)
        if not a.annexes and not a.foreign_references:
            s = _analyze(paras, source, ftype, has_table, False, table_items, natural=True,
                         include_foreign=include_foreign, petition_type=ptype, delil_modu=delil_modu,
                         onceki_son=onceki_son, devam_cevabi=devam_cevabi, once_ad=True)
            a.suggested_annexes = s.annexes
        return a
    return _analyze(paras, source, ftype, has_table, use_llm, table_items, natural=True,
                    include_foreign=include_foreign, petition_type=ptype, delil_modu=delil_modu,
                    onceki_son=onceki_son, devam_cevabi=devam_cevabi)


_D_QUICK_RE = re.compile(r"delil|belge", re.IGNORECASE)


def _family_scan(paras: list[str], skip: set[int], include_foreign: "bool | set[tuple[int, int]]",
                 petition_type: Optional[str]) -> tuple[Optional[str], list[_RefInfo]]:
    """K6: aynı dilekçede hem "Ek N" hem "Delil N"/"Belge N" etiketleri (kural yolunda KABUL edilenler) varsa iki ayrı numara
    ailesi vardır; karışmasınlar diye Delil/Belge ailesi kural yolundan çıkarılır ("d" döner) ve K3 ağı onları aday olarak
    sorar (varsayılan: ek sayılmaz → sahte mükerrer/sıra uyarısı ve numara önerisi çıkmaz). Tek ailede None.
    İkinci dönüş: kabul edilen Delil/Belge etiketli atıflar (yalnız karışık durumda dolu; Delil dizisi denetimi ve soru
    metnindeki numaralar için)."""
    if not any(_D_QUICK_RE.search(p) for i, p in enumerate(paras) if i not in skip):
        return None, []
    fams: set[str] = set()
    d_infos: list[_RefInfo] = []
    for i, p in enumerate(paras):
        if i in skip or not p.strip():
            continue
        for t in _scan_tags(_mask_drafts(p), i, include_foreign, None, petition_type):
            fams.add(t.family)
            if t.family == "d":
                d_infos.append(t)
    return ("d", d_infos) if len(fams) > 1 else (None, [])


def _mixed_family_skip(paras: list[str], skip: set[int], include_foreign: "bool | set[tuple[int, int]]",
                       petition_type: Optional[str]) -> Optional[str]:
    """``_family_scan``'in yalnız aile kararı ("d" ya da None)."""
    return _family_scan(paras, skip, include_foreign, petition_type)[0]


def _delil_word(infos: list[_RefInfo]) -> str:
    """Dilekçedeki Delil ailesi etiketinin yazılışı: "Belge" yalnız tüm etiketli atıflar "Belge ..." ise, aksi hâlde "Delil"."""
    firsts = {c.lower() for i in infos for c in [next((ch for ch in i.ref.raw_text if ch.isalpha()), "")] if c}
    return "Belge" if firsts == {"b"} else "Delil"


def _delil_issues(infos: list[_RefInfo]) -> list[ConsistencyIssue]:
    """"İki ayrı dizi" cevabı: Delil dizisinin kendi tekrar/atlama/sıra denetimi. YALNIZ uyarıdır (bilgi amaçlı): Delil
    numaraları düzeltilmez, numara önerisi (proposed_fix) üretilmez, numaralandırma sorusunu tetiklemez. Mesajlar
    "Delil n" der; dilekçe metni mesaja girmez (günlük gizliliği: yalnız numaralar)."""
    if not infos:
        return []
    word = _delil_word(infos)
    clusters = _build_clusters(infos)
    out: list[ConsistencyIssue] = []
    by_num: dict[int, int] = {}
    for c in clusters:
        if c.number is not None:
            by_num[c.number] = by_num.get(c.number, 0) + 1
    for n, k in sorted(by_num.items()):
        if k > 1:
            out.append(ConsistencyIssue(
                type=ConsistencyIssueType.DELIL_DUPLICATE_NUMBER, annex_numbers=[n],
                message=f"{word} {n} numarası birden fazla farklı belge için kullanılmış görünüyor. Bilgi amaçlıdır; "
                        f"{word} numaraları otomatik değiştirilmez."))
    explicit = {i.ref.annex_number for i in infos if i.ref.annex_number is not None}
    if explicit:
        missing = [n for n in range(1, max(explicit) + 1) if n not in explicit]
        if missing:
            out.append(ConsistencyIssue(
                type=ConsistencyIssueType.DELIL_SKIPPED_NUMBER, annex_numbers=missing,
                message=f"{word} numaralarında sıra atlanmış; kullanılmayan numara(lar): "
                        + ", ".join(f"{word} {n}" for n in missing) + ". Bilgi amaçlıdır; numaralar otomatik değiştirilmez."))
    seq = [c.number for c in sorted(clusters, key=lambda c: c.first_pos) if c.number is not None]
    peak = 0
    bad: list[int] = []
    for n in seq:
        if n < peak:
            bad.append(n)
        peak = max(peak, n)
    if bad:
        out.append(ConsistencyIssue(
            type=ConsistencyIssueType.DELIL_OUT_OF_ORDER, annex_numbers=sorted(set(bad)),
            message=f"{word} numaraları metindeki ilk geçiş sırasına göre artmıyor (sıra kayması): "
                    + " → ".join(f"{word} {n}" for n in seq) + ". Bilgi amaçlıdır; numaralar otomatik değiştirilmez."))
    return out


_SIFIR_UYARISI = "EK-0 numarası işlenemez; numarayı dilekçede elle kontrol edin."
_SIFIR_LISTE_RE = re.compile(r"(?<![\d.,/])0{1,3}\s*[.)\-–]\s*(?=[^\W\d_])")


def _sifir_var(paras: list[str], list_range: Optional[tuple[int, int]],
               table_items: Optional[list[tuple[int, str, str]]]) -> bool:
    """Belgeye açıkça 0 numarası verilmiş mi ("EK-0", "0 numaralı belge", listede "0.")? "ek 0,5", tutar/oran sayılmaz."""
    if any(n == 0 for n, _t, _s in table_items or []):
        return True
    for i, p in enumerate(paras):
        if list_range and list_range[0] <= i <= list_range[1] and _SIFIR_LISTE_RE.search(p):
            return True
        if "0" in p and any(n == 0 for g in _net_groups(_mask_drafts(p)) if not g.rejected for n, _a, _b, _r in g.tokens):
            return True
    return False


def _analyze(paras: list[str], source: Path, ftype: FileType, has_table: bool, use_llm: bool,
             table_items: Optional[list[tuple[int, str, str]]], natural: bool,
             include_foreign: bool = False, petition_type: Optional[str] = None,
             delil_modu: Optional[str] = None, onceki_son: int = 0,
             devam_cevabi: Optional[str] = None, once_ad: bool = False) -> PetitionAnalysis:
    listede_atlanan: list[str] = []
    list_range, items = _find_list(paras, listede_atlanan)
    items, etiketsiz = _etiketli_liste(paras, list_range, items)
    skip = set(range(list_range[0], list_range[1] + 1)) if list_range else set()

    foreign: list[AnnexReference] = []
    net_cands: list[AnnexReference] = []
    infos: list[_RefInfo] = []
    taken: dict[int, list[tuple[int, int]]] = {}
    prev_para = ""
    # "Delil N" + "Ek N" birlikte: cevap yoksa Delil kural yolundan çıkar (aday olarak sorulur); "tek" = Delil N = Ek N
    # (kural yolunda ek sayılır, tek liste); "ayri" = Delil ayrı dizi (ek listesine girmez, yalnız kendi denetimi).
    mixed, d_infos = _family_scan(paras, skip, include_foreign, petition_type)
    skip_family = None if (mixed and delil_modu == DELIL_EK_TEK) else mixed
    ayri = bool(mixed) and delil_modu == DELIL_EK_AYRI
    label_ctx = _etk.baglam(paras)   # P4: tahkim / Türkçe / parantez-serisi bağlamı (belge düzeyi)
    d_spans: dict[int, list[tuple[int, int]]] = {}
    if ayri:
        for t in d_infos:
            d_spans.setdefault(t.ref.paragraph_index, []).append((t.ref.char_start, t.ref.char_end))
    for i, p in enumerate(paras):
        if i in skip or not p.strip():
            continue
        # [..] blokları taslak notu / yer tutucudur; atıf kaynağı değildir (uzunluk korunarak maskelenir)
        pm = _mask_drafts(p)
        tags = _scan_tags(pm, i, include_foreign, foreign, petition_type, skip_family, onceki_son)
        # Paragrafın ilk cümlesi önceki cümleye dayanıyorsa önceki paragrafın son cümlesi bağlama katılır (PDF
        # dilekçede satır sonları cümleyi ayrı paragrafa düşürebiliyor).
        for t in tags:
            if prev_para and pm.lstrip().startswith(t.sent[:30]) and _needs_prev_sentence(t.sent):
                ps, pe = _sentence_bounds(prev_para, max(0, len(prev_para.rstrip()) - 1))
                extra = prev_para[ps:pe].strip()
                if extra and not _TAG_RE.search(extra) and not _is_heading_line(extra):
                    t.sent = f"{extra} {t.sent}"
                    t.ref.context = f"{extra} {t.ref.context}"
        if pm.strip():
            prev_para = pm
        infos.extend(tags)
        taken[i] = [(t.ref.char_start, t.ref.char_end) for t in tags] + d_spans.get(i, [])
        # K3: kural yolunun almadığı geniş atıflar aday olarak sorulur; kullanıcının onayladığı adaylar ek olur
        net_taken = taken[i] + [(r.char_start, r.char_end) for r in foreign if r.paragraph_index == i]
        net_infos = _net_scan(p, i, net_taken, include_foreign if isinstance(include_foreign, (set, frozenset))
                              else frozenset(), net_cands, skip_family="d" if ayri else None, label_ctx=label_ctx,
                              onceki_son=onceki_son)
        infos.extend(net_infos)
        taken[i].extend((t.ref.char_start, t.ref.char_end) for t in net_infos)
        if natural:
            infos.extend(_scan_natural(pm, i, taken[i], once_ad))

    # P4: yabancı/tahkim etiket aileleri ("Exhibit C-1", "Annex 1" …) EK/Delil kümeleme ve numaralandırmasına GİRMEZ;
    # analiz sonunda ayrı aileler olarak eklenir (numara önerisi yok, yalnız bilgi uyarısı)
    label_infos = [x for x in infos if x.family.startswith(_etk.ONEK)]
    if label_infos:
        infos = [x for x in infos if not x.family.startswith(_etk.ONEK)]

    llm_ok = use_llm and ollama_client.is_available()
    llm_used = False
    candidates = _llm_candidates(paras, skip) if (llm_ok and natural) else []
    if llm_ok and candidates:
        try:
            found = [x.ref.raw_text for x in infos if x.ref.kind == ReferenceKind.NATURAL_LANGUAGE]
            for r in _llm_natural_refs(paras, found, candidates):
                idx, phrase = r.get("paragraph"), str(r.get("phrase", "")).strip()
                if not isinstance(idx, int) or not (0 <= idx < len(paras)) or idx in skip or len(phrase) < 8:
                    continue
                a = paras[idx].find(phrase)
                if a < 0:
                    continue
                b = a + len(phrase)
                if any(not (b <= x or a >= y) for x, y in taken.get(idx, [])):
                    continue
                if len(phrase) > 150 or not (_noun_keys(phrase) or "belge" in _fold(phrase)):
                    continue
                if any(br.start() <= a < br.end() for br in re.finditer(r"\[[^\]]*\]", paras[idx])):
                    continue
                s0, e0 = _sentence_bounds(paras[idx], a)
                if _TAG_RE.search(paras[idx][s0:e0]):
                    continue  # cümlede zaten etiketli atıf var
                if not _LLM_CUE_RE.search(_fold(paras[idx][s0:e0])):
                    continue  # cümlede 'ekinde/ekte/sunulan' gibi bir ipucu yoksa uydurma sayılır
                if any(a <= x.ref.char_start < b or x.ref.char_start <= a < x.ref.char_end
                       for x in infos if x.ref.paragraph_index == idx):
                    continue  # kural tabanlı tarama aynı atfı zaten buldu
                ref = AnnexReference(
                    kind=ReferenceKind.NATURAL_LANGUAGE, raw_text=phrase, annex_number=None, paragraph_index=idx,
                    char_start=a, char_end=b, context=paras[idx][s0:e0].strip(), method=ExtractionMethod.LLM,
                )
                hint = str(r.get("title", "")).strip()
                if _fold(hint) in _GENERIC_TITLES or len(hint) < 3:
                    hint = ""
                infos.append(_RefInfo(ref, _noun_keys(phrase), _tokens(phrase), hint, ref.context))
                taken.setdefault(idx, []).append((a, b))
                llm_used = True
        except (ollama_client.OllamaUnavailableError, ValueError, TypeError, AttributeError) as exc:
            log.info("LLM doğal dil atıf adımı atlandı: %s", gizli_hata(exc))
            llm_ok = False

    clusters = _build_clusters(infos)
    _link_items(clusters, items)

    if llm_ok and (clusters or items):
        try:
            groups = [{"group": f"g{i}", "number": c.number, "context": (c.infos[0].sent if c.infos else "")[:300]}
                      for i, c in enumerate(clusters)]
            litems = [{"index": it.ordinal, "title": it.title} for it in items]
            for m in _llm_annex_meta(groups, litems):
                g = str(m.get("group", ""))
                if not re.fullmatch(r"g\d+", g) or int(g[1:]) >= len(clusters):
                    continue
                c = clusters[int(g[1:])]
                if (isinstance(m.get("title"), str) and m["title"].strip() and not c.hint and c.item is None
                        and _fold(m["title"].strip()) not in _GENERIC_TITLES
                        and _grounded(m["title"], " ".join(i.sent for i in c.infos))
                        and not any(i.ref.kind == ReferenceKind.NATURAL_LANGUAGE for i in c.infos)):
                    c.title = _clean_title(m["title"])
                if isinstance(m.get("evidence_subject"), str) and m["evidence_subject"].strip():
                    c.subject = m["evidence_subject"].strip()
                li = m.get("list_item")
                if c.item is None and isinstance(li, int):
                    it = next((x for x in items if x.ordinal == li and not any(cc.item is x for cc in clusters)), None)
                    if it is not None:
                        c.item = it
                c.llm = True
                llm_used = True
        except (ollama_client.OllamaUnavailableError, ValueError, TypeError, AttributeError) as exc:
            log.info("LLM ek üst veri adımı atlandı: %s", gizli_hata(exc))

    # listede eşleşmeyen maddeler -> yalnızca listede bulunan ekler
    linked = {id(c.item) for c in clusters if c.item}
    for it in items:
        if id(it) not in linked:
            clusters.append(_Cluster(it.tag_num if it.tag_num else it.ordinal, [], set(), set(it.tokens), "", it))

    # numaralar
    for c in clusters:
        if c.number is None and c.item is not None:
            c.number = c.item.ordinal
    if onceki_son:
        _liste_numaralarini_kaydir(clusters, onceki_son)
    used = {c.number for c in clusters if c.number is not None}
    nxt = max(max(used, default=0), onceki_son)
    for c in sorted((c for c in clusters if c.number is None), key=lambda c: c.first_pos):
        nxt += 1
        c.number = nxt

    mismatches: list[tuple[int, str, str]] = []
    # Dilekçedeki ek tablosu: belge niteliği ve ispat konusu için birinci kaynak
    for n, t_title, t_subject in table_items or []:
        if n < 1:
            continue
        same = [c for c in clusters if c.number == n]
        if not same and _is_non_doc(t_title):
            continue  # tanık, yemin, bilirkişi incelemesi vb. belge değildir
        if not same:
            c = _Cluster(n, [], set(), _tokens(t_title), "")
            c.title = _clean_title(t_title)
            c.subject = t_subject
            c.table = True
            clusters.append(c)
            continue
        for c in same[:1]:
            c.table = True
            # tablo ile metin aynı numaraya farklı belge diyor mu? (ortak belge sözcüğü yoksa çelişki)
            tkeys = _noun_keys(t_title) - _GENERIC_NOUNS
            ckeys = c.keys - _GENERIC_NOUNS
            if tkeys and ckeys and not (tkeys & ckeys):
                mismatches.append((n, t_title, ", ".join(sorted(ckeys))))
            if c.item is None:
                c.title = _clean_title(t_title)
            if t_subject:
                c.subject = t_subject

    clusters.sort(key=lambda c: c.first_pos)
    annexes: list[PetitionAnnex] = []
    for c in clusters:
        refs = [i.ref for i in c.infos]
        if c.item is not None and c.item.etiket is not None:
            it = c.item
            for j, a, b in [it.etiket] + ([(it.para, *it.span)] if it.sira is not None else []):
                refs.append(AnnexReference(
                    kind=ReferenceKind.EVIDENCE_LIST, raw_text=paras[j][a:b], annex_number=it.tag_num,
                    paragraph_index=j, char_start=a, char_end=b, context=it.text.strip(), method=ExtractionMethod.REGEX))
        elif c.item is not None:
            it = c.item
            raw = paras[it.para][it.span[0]:it.span[1]] if it.span else it.title
            t_off = it.title_off if it.title_off is not None else 0   # K5: satır içi maddede başlığın gerçek konumu
            refs.append(AnnexReference(
                kind=ReferenceKind.EVIDENCE_LIST, raw_text=raw, annex_number=it.tag_num or it.ordinal,
                paragraph_index=it.para, char_start=it.span[0] if it.span else t_off,
                char_end=it.span[1] if it.span else t_off + len(it.title), context=it.text.strip(),
                method=ExtractionMethod.REGEX,
            ))
        refs.sort(key=lambda r: (r.paragraph_index, r.char_start))
        contexts = []
        for i in c.infos:
            if i.sent and i.sent not in contexts:
                contexts.append(i.sent)
        ctx_text = _drop_incidental_dates(" ".join(contexts))
        ref0 = c.infos[0].ref if c.infos and not (c.title or c.item) else None
        tum = paras[ref0.paragraph_index] if ref0 is not None and 0 <= ref0.paragraph_index < len(paras) else ""
        # "Ek Listesi Ek 1. … Ek 2. …" (satırlar birleşmiş): ad etiketten SONRAKİ metindir
        title = c.title or (_clean_title(_satir_basi_adi(tum, ref0.raw_text)) if _EK_LISTESI_ON_RE.match(tum) else "") \
            or _derive_title(c)
        if c.table:
            ctx_text = f"{title} {c.subject} {ctx_text}"  # tablodaki tarih/tutar da eşleştirme ipucudur
        method = ExtractionMethod.HYBRID if (c.llm or any(r.method == ExtractionMethod.LLM for r in refs)) \
            else ExtractionMethod.REGEX
        annexes.append(PetitionAnnex(
            annex_number=c.number, title=title or f"Ek-{c.number}",
            evidence_subject=c.subject or _context_subject(c),
            expected_dates=list(dict.fromkeys(parse_dates(ctx_text) + _relative_dates(paras, c.infos))),
            expected_amounts=parse_amounts(ctx_text, skip_comparisons=True),
            references=refs, in_evidence_list=c.item is not None or c.table, method=method,
        ))

    kokler = {a.annex_number: _fold(a.title.split()[-1])[:5] for a in annexes if a.title}
    for n in [c.number for c in clusters if c.bolge_cogul]:
        for a in annexes:
            if a.annex_number == n and any(kokler.get(n, "?") in _fold(b.title) for b in annexes if b is not a):
                a.title = f"Ek-{n}"

    # ayırt edici olmayan tek sözcük ("Faturaları") başka ekte de geçen belge türüyse o ekin sayfalarını çeker: "Ek-N"
    cogul = {c.number for c in clusters if c.tek_cogul}
    for a in annexes:
        if a.annex_number in cogul:
            kok = _fold(a.title)[:5]
            if any(kok in _fold(b.title) for b in annexes if b is not a):
                a.title = f"Ek-{a.annex_number}"

    for a in annexes:
        m = re.match(r"(?i)s[ıi]ras[ıi]yla\s+(?=\w)", a.title)
        if m:
            a.title = a.title[m.end()].replace("i", "İ").upper() + a.title[m.end() + 1:]

    analysis = PetitionAnalysis(
        source_path=source, file_type=ftype, full_text="\n".join(paras), paragraphs=paras, annexes=annexes,
        has_evidence_table=has_table, evidence_list_paragraph_range=list_range, foreign_references=foreign,
        candidate_references=net_cands, petition_type=petition_type, paragraph_map_version=PARAGRAPH_MAP_VERSION,
        delil_ek_birlikte=bool(mixed),
        delil_numaralari=sorted({t.ref.annex_number for t in d_infos if t.ref.annex_number is not None}),
        onceki_son_ek_no=onceki_son,
    )
    if not onceki_son and devam_cevabi != DEVAM_HAYIR:
        analysis.devam_adayi_ilk_no = devam_adayi(analysis)   # P1: ekler EK-k'dan başlıyor ve tutarlı -> sorulacak
    analysis.issues = check_annex_consistency(analysis)
    # yalnız düz numaralı maddeler ("1-", "2-"); "EK-4, EK-6" yazan avukat numarayı bilerek vermiştir
    maddeler = {a.annex_number for a in annexes
                if any(r.kind == ReferenceKind.EVIDENCE_LIST and not _TAG_RE.search(r.context) for r in a.references)}
    if maddeler and not any(i.type == ConsistencyIssueType.SKIPPED_NUMBER for i in analysis.issues):
        tum = {a.annex_number for a in annexes}
        bosluk = [n for n in range(min(maddeler), max(maddeler)) if n not in tum]
        if bosluk:
            analysis.issues.append(ConsistencyIssue(
                type=ConsistencyIssueType.UNREAD_REGION,
                message="Ek listesinde numara atlanmış; " + ", ".join(map(str, bosluk))
                        + " numaralı madde yok ya da listeye alınamadı, kontrol edin."))
    # etiketli listede etiketsiz kalan belge: metindeki bir ekle aynı değilse kullanıcıya bildirilir
    listede_atlanan += [x for x in etiketsiz
                        if not any(_tokens(x) and _tokens(x) <= _tokens(a.title) for a in annexes)]
    if listede_atlanan:
        analysis.issues.append(ConsistencyIssue(
            type=ConsistencyIssueType.UNREAD_REGION,
            message="Ek listesinde numarasız satır listeye alınmadı; ek ise elle ekleyin: "
                    + ", ".join(f"“{x}”" for x in listede_atlanan[:5])))
    supheli = [] if analysis.annexes or listede_atlanan else _supheli_basliklar(paras)
    if supheli:
        analysis.issues.append(ConsistencyIssue(
            type=ConsistencyIssueType.UNREAD_REGION,
            message=f"Bir ek listesi olabilir, elle kontrol edin: “{supheli[0]}”"))
    if _sifir_var(paras, list_range, table_items):
        analysis.issues.append(ConsistencyIssue(type=ConsistencyIssueType.UNREAD_REGION, message=_SIFIR_UYARISI))
    lab = _series_label(analysis)
    for n, t_title, words in mismatches:
        analysis.issues.append(ConsistencyIssue(
            type=ConsistencyIssueType.TABLE_TEXT_MISMATCH, annex_numbers=[n],
            message=f"{lab(n)} tabloda “{t_title}” olarak, dilekçe metninde ise “{words}” olarak anılıyor; "
                    "aynı numara farklı belgelere verilmiş olabilir."))
    if ayri:
        analysis.issues.extend(_delil_issues(d_infos))
    refresh_numbering_fix(analysis)   # sorulan (cevapsız) atıf varken numara önerisi üretilmez (Madde 2)
    if label_infos:
        _attach_label_families(analysis, label_infos)   # numara düzeltmesi/denetimi EK dizisi için yukarıda bitti
    return analysis


def _attach_label_families(analysis: PetitionAnalysis, infos: list[_RefInfo]) -> None:
    """P4: yabancı/tahkim etiket ailelerini ek olarak ekler. Her (aile, numara) bir ``PetitionAnnex``; ``annex_number``
    yalnız dahili sıra numarasıdır (EK dizisinin en büyük numarasından sonra, aile sırasıyla; EK numaralarıyla
    çakışmaz), kullanıcıya/damgaya/dosya adına ``etiket`` ("Exhibit C-1") gider. Aileler birbirine karışmaz; denetim aile
    başınadır ve yalnız BİLGİ uyarısı üretir (numara önerisi yok, ``proposed_fix`` değişmez)."""
    fams: dict[str, list[_RefInfo]] = {}
    for inf in sorted(infos, key=lambda i: (i.ref.paragraph_index, i.ref.char_start)):
        fams.setdefault(_etk.aile_anahtari(inf.family), []).append(inf)
    nxt = max((a.annex_number for a in analysis.annexes), default=0)
    yeni: list[PetitionAnnex] = []
    diziler: list[_etk.AileDizisi] = []
    ozetler = []
    for key, lst in fams.items():
        onek, harfli = _etk.onek_ve_harfli(key, [i.ref.raw_text for i in lst if i.ref.raw_text])
        dizi = _etk.AileDizisi(key, onek, harfli, _etk.roma_mi(key))
        by_num: dict[int, list[_RefInfo]] = {}
        for i in lst:
            n = i.ref.annex_number
            if n is None:
                continue
            by_num.setdefault(n, []).append(i)
            if i.ref.raw_text:
                dizi.atiflar.append((n, i.ref.paragraph_index, i.ref.char_start, i.hint))
            else:
                dizi.mids.add(n)
        esle: dict[int, int] = {}
        for n in sorted(by_num):
            grup = by_num[n]
            nxt += 1
            esle[n] = nxt
            etiket = _etk.okunur_etiket(onek, harfli, n, dizi.roma)
            hint = next((i.hint for i in grup if i.hint), "")
            contexts: list[str] = []
            for i in grup:
                if i.sent and i.sent not in contexts:
                    contexts.append(i.sent)
            ctx_text = _drop_incidental_dates(" ".join(contexts))
            yeni.append(PetitionAnnex(
                annex_number=nxt, title=_clean_title(hint) if hint else etiket, evidence_subject="",
                expected_dates=list(dict.fromkeys(parse_dates(ctx_text))),
                expected_amounts=parse_amounts(ctx_text, skip_comparisons=True),
                references=sorted((i.ref for i in grup), key=lambda r: (r.paragraph_index, r.char_start)),
                in_evidence_list=False, method=ExtractionMethod.REGEX, etiket=etiket, etiket_ailesi=key))
        diziler.append(dizi)
        ozetler.append(_etk.aile_ozeti(dizi, esle))
    analysis.annexes = [*analysis.annexes, *yeni]
    analysis.etiket_aileleri = ozetler
    analysis.issues = [*analysis.issues, *_etk.aile_sorunlari(diziler)]
    log.info("Yabancı etiket aileleri: %d aile, %d ek", len(ozetler), len(yeni))   # yalnız sayı (gizlilik)


# --------------------------------------------------------------------------- #
# Tutarlılık denetimi
# --------------------------------------------------------------------------- #


def _body_refs(a: PetitionAnnex) -> list[AnnexReference]:
    return [r for r in a.references if r.kind != ReferenceKind.EVIDENCE_LIST]


def _explicit_numbers(a: PetitionAnnex) -> set[int]:
    return {r.annex_number for r in a.references
            if r.annex_number is not None and (r.kind == ReferenceKind.INLINE_TAG
                                               or (r.kind == ReferenceKind.EVIDENCE_LIST and r.raw_text.strip().isdigit()))}


def _first_pos(a: PetitionAnnex) -> tuple[int, int]:
    body = _body_refs(a)
    if body:
        return min((r.paragraph_index, r.char_start) for r in body)
    lst = [r for r in a.references]
    if lst:
        return (10**9, min(r.paragraph_index for r in lst))
    return (10**9, 10**9)


def _series_label(analysis: PetitionAnalysis):
    """Uyarı mesajlarındaki numara etiketi: dilekçe yalnız "Delil N"/"Belge N" yazıyorsa "Delil 3", aksi hâlde "EK-3"
    (``PetitionAnalysis.etiket_oneki``)."""
    pre = analysis.etiket_oneki
    return lambda n: f"{pre}{n}"


def ek_baslangici(analysis: PetitionAnalysis) -> int:
    """Beklenen ek dizisinin ilk numarası (P1/S25): önceki dilekçenin son ek numarası N>0 ise N+1; ayar yokken dilekçe
    EK-k'dan tutarlı başlıyorsa (``devam_adayi_ilk_no``) k; aksi hâlde 1."""
    if analysis.onceki_son_ek_no:
        return analysis.onceki_son_ek_no + 1
    return analysis.devam_adayi_ilk_no or 1


def _devam_numaralari(analysis: PetitionAnalysis) -> set[int]:
    """Dilekçenin açıkça yazdığı ek numaraları: metindeki etiketler (aralık ortaları dahil) ve basılı sırası ekin
    numarasına eşit olan liste maddeleri. Listede yeniden başlayan sıra ("1-, 2-") ek numarası sayılmaz."""
    out: set[int] = set()
    for a in analysis.annexes:
        if a.etiket:
            continue
        for r in a.references:
            if r.annex_number is None:
                continue
            if r.kind == ReferenceKind.INLINE_TAG:
                out.add(r.annex_number)
            elif (r.kind == ReferenceKind.EVIDENCE_LIST and r.raw_text.strip().isdigit()
                  and r.annex_number == a.annex_number):
                out.add(r.annex_number)
    return out


_LABEL_RAW_RE = re.compile(r"(?i:exhibits?|annex(?:es|ure|ures)?|appendix|appendices|schedules?|attachments?|enclosures?)(?![A-Za-zÇĞİÖŞÜçğıöşü])"
                           r"|(?:CLA|RLA|C|R)\s?[-–]\s?\d")


def devam_adayi(analysis: PetitionAnalysis) -> Optional[int]:
    """P1/S25 otomatik fark etme: ayar yokken (N=0) dilekçedeki ilk ek numarası k>1 ve k..m numaraları ardışık/tutarlıysa
    (mükerrer, atlama, sıra kayması yok) k, değilse None. Yalnız ``onceki_son_ek_no``=0 olan analizde anlamlıdır."""
    if analysis.onceki_son_ek_no:
        return None
    nums = _devam_numaralari(analysis)
    if not nums:
        return None
    k = min(nums)
    if k <= 1:
        return None
    # Sorulacak (aday) EK atıfları da diziye girer: avukat onaylarsa bu dilekçenin eki olurlar; k..m kesintisiz değilse
    # ("EK-6" + sorulan "ek 8", "ek 9": 7 atlanmış) ya da k'dan küçük aday varsa dizi tutarsızdır. Etiket aileleri (P4) ayrı dizidir.
    aday = {r.annex_number for r in analysis.candidate_references
            if r.annex_number is not None and not _LABEL_RAW_RE.match(r.raw_text.strip())}
    if aday and (min(aday) < k or set(range(k, max(nums | aday) + 1)) - (nums | aday)):
        return None
    if set(range(k, max(nums) + 1)) - nums:
        return None   # k..m kesintisiz değil (liste numaraları dahil): "Ekler: EK-4, EK-6"
    probe = check_annex_consistency(analysis, baslangic=k)
    if any(i.type in NUMBERING_ISSUE_TYPES for i in probe):
        return None   # tutarsız dizi: eski davranış (atlama uyarısı + öneri), ek soru yok
    return k


def check_annex_consistency(analysis: PetitionAnalysis, baslangic: Optional[int] = None) -> list[ConsistencyIssue]:
    """``baslangic``: beklenen dizinin ilk numarası (None = ``ek_baslangici``). P1/S25: N>0 iken 1..N eksikliği atlama
    sayılmaz."""
    issues: list[ConsistencyIssue] = []
    annexes = analysis.annexes
    ilk = baslangic if baslangic is not None else ek_baslangici(analysis)
    lab = _series_label(analysis)
    noun = "Ek" if analysis.etiket_oneki == "EK-" else analysis.etiket_oneki.strip()
    has_list = analysis.evidence_list_paragraph_range is not None or any(a.in_evidence_list for a in annexes)

    # 1) Mükerrer numara: aynı numara farklı belgelere verilmiş
    by_num: dict[int, list[PetitionAnnex]] = {}
    for a in annexes:
        by_num.setdefault(a.annex_number, []).append(a)
    for n, group in sorted(by_num.items()):
        if len(group) > 1:
            titles = ", ".join(a.title for a in group)
            refs = [r for a in group for r in a.references if r.kind == ReferenceKind.INLINE_TAG]
            issues.append(ConsistencyIssue(
                type=ConsistencyIssueType.DUPLICATE_NUMBER, annex_numbers=[n], references=refs,
                message=f"{lab(n)} numarası birden fazla farklı belge için kullanılmış: {titles}.",
            ))

    # 2) Atlanan numara
    explicit: set[int] = set()  # yalnız metindeki (EK-n) etiketleri; liste sıra numaraları sayılmaz
    for a in annexes:
        explicit |= {r.annex_number for r in a.references
                     if r.kind == ReferenceKind.INLINE_TAG and r.annex_number is not None}
    if explicit:
        missing = [n for n in range(ilk, max(explicit) + 1) if n not in explicit]
        if missing:
            labels = ", ".join(lab(n) for n in missing)
            issues.append(ConsistencyIssue(
                type=ConsistencyIssueType.SKIPPED_NUMBER, annex_numbers=missing,
                message=f"{noun} numaralarında sıra atlanmış; kullanılmayan numara(lar): {labels}.",
            ))

    # 3) Sıra kayması: ilk geçiş sırası numara sırasıyla uyuşmuyor
    ordered = sorted((a for a in annexes if _body_refs(a)), key=_first_pos)
    seq = [a.annex_number for a in ordered]
    peak = 0
    bad: list[int] = []
    for n in seq:
        if n < peak:
            bad.append(n)
        peak = max(peak, n)
    if bad:
        refs = [r for a in ordered if a.annex_number in bad for r in _body_refs(a)][:6]
        issues.append(ConsistencyIssue(
            type=ConsistencyIssueType.OUT_OF_ORDER, annex_numbers=sorted(set(bad)), references=refs,
            message=f"{noun} numaraları metindeki ilk geçiş sırasına göre artmıyor (sıra kayması): "
                    + " → ".join(lab(n) for n in seq) + ".",
        ))

    # 4) Metinde var, listede yok
    if has_list:
        for a in annexes:
            if _body_refs(a) and not a.in_evidence_list:
                issues.append(ConsistencyIssue(
                    type=ConsistencyIssueType.MISSING_IN_LIST, annex_numbers=[a.annex_number],
                    references=_body_refs(a)[:3],
                    message=f"{lab(a.annex_number)} ({a.title}) metinde atıf yapılmış ancak delil listesinde yer almıyor.",
                ))
    # 5) Listede var, metinde yok (bilgi amaçlı). Dilekçe metinde hiç numaralı atıf kullanmıyorsa (yalnız delil
    #    tablosu) bu bir üslup tercihidir; her ek için ayrı uyarı üretilmez.
    any_body = any(_body_refs(a) for a in annexes)
    for a in annexes:
        if any_body and a.in_evidence_list and not _body_refs(a):
            issues.append(ConsistencyIssue(
                type=ConsistencyIssueType.MISSING_IN_TEXT, annex_numbers=[a.annex_number],
                references=[r for r in a.references][:1],
                message=f"{lab(a.annex_number)} ({a.title}) delil listesinde var ancak dilekçe metninde atıf yapılmamış.",
            ))
    # 6) K8: aynı belge iki farklı numarayla anılmış olabilir (bilgi amaçlı; numara önerisi/soru YOK)
    issues.extend(_same_document_issues(annexes, lab))
    return issues


# --- K8: aynı belgeye iki numara -------------------------------------------------------------------------------------
# Ölçüt (ikisinden biri, yanlış alarm olmasın diye ek koşullarla):
#   (a) ortak belge sözcüğü + AYNI tarih ya da AYNI tutar  (başlık yalın "Fatura" olsa bile), ya da
#   (b) AYNI başlık (en az 2 anlamlı sözcük: "Kira sözleşmesi", "Hesap ekstresi").
# Her iki durumda: atıflar FARKLI cümlelerde olmalı (liste/aralık/"X ve Y" aynı cümle sayılmaz); başlık çoğul
# ("Faturalar") olmamalı; çelişen tarih ya da tutar bulunmamalı (farklı tarihli iki fatura iki ayrı belgedir).
_PLURAL_TITLE_RE = re.compile(r"l[ae]r(?:i|ı|in|ın|e|a|den|dan|de|da|le|la)?$")


def _title_stems(title: str) -> frozenset:
    return frozenset(w[:5] for w in re.findall(r"[^\W\d_]{3,}", _fold(title)) if w[:5] not in _TOKEN_STOP)


def _title_nums(title: str) -> frozenset:
    """Başlıktaki sayı dizileri (karar/esas numarası, tarih, sayı numarası): farklıysa belgeler farklıdır."""
    return frozenset(re.findall(r"\d+", title))


def _plural_title(title: str) -> bool:
    words = re.findall(r"[^\W\d_]+", _fold(title))
    return bool(words) and bool(_PLURAL_TITLE_RE.search(words[-1])) and len(words[-1]) > 5


def _sentence_keys(a: PetitionAnnex) -> set:
    return {(r.paragraph_index, r.context or r.char_start) for r in _body_refs(a) if r.char_start != r.char_end}


def _same_document_issues(annexes: list[PetitionAnnex], lab=lambda n: f"EK-{n}") -> list[ConsistencyIssue]:
    cand = [a for a in annexes if _sentence_keys(a) and re.search(r"[^\W\d_]{3,}", a.title)
            and not re.fullmatch(r"(?i)ek-?\s*\d+", a.title.strip()) and not _plural_title(a.title)]
    parent = {a.annex_number: a.annex_number for a in cand}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    pairs = []
    for i, a in enumerate(cand):
        for b in cand[i + 1:]:
            if a.annex_number == b.annex_number or _sentence_keys(a) & _sentence_keys(b):
                continue
            da, db = set(a.expected_dates), set(b.expected_dates)
            ma, mb = set(a.expected_amounts), set(b.expected_amounts)
            if (da and db and not da & db) or (ma and mb and not ma & mb):
                continue   # çelişen tarih/tutar: ayrı belgeler
            na, nb = _title_nums(a.title), _title_nums(b.title)
            if na != nb:
                continue   # başlıkta farklı karar/esas/sayı numarası ya da tarih: ayrı belgeler
            sa, sb = _title_stems(a.title), _title_stems(b.title)
            same_title = bool(sa) and sa == sb and len(sa) >= 2
            shared_noun = bool((_noun_keys(a.title) & _noun_keys(b.title)) - _GENERIC_NOUNS)
            same_fact = (bool(da) and da == db) or (bool(ma) and ma == mb)   # küme eşitliği: tesadüfi ortak tarih sayılmaz
            if same_title or (shared_noun and same_fact):
                pairs.append((a, b))
                ra, rb = find(a.annex_number), find(b.annex_number)
                if ra != rb:
                    parent[rb] = ra
    groups: dict[int, list[PetitionAnnex]] = {}
    for a, b in pairs:
        for x in (a, b):
            g = groups.setdefault(find(x.annex_number), [])
            if x not in g:
                g.append(x)
    out = []
    for g in sorted(groups.values(), key=lambda g: min(x.annex_number for x in g)):
        g.sort(key=lambda x: x.annex_number)
        nums = [x.annex_number for x in g]
        labels = " ve ".join(lab(n) for n in nums) if len(nums) == 2 else ", ".join(lab(n) for n in nums)
        out.append(ConsistencyIssue(
            type=ConsistencyIssueType.SAME_DOCUMENT_TWO_NUMBERS, annex_numbers=nums,
            references=[r for x in g for r in _body_refs(x)][:6],
            message=f"{labels} aynı belge olabilir ({g[0].title}): aynı belge farklı numaralarla anılmış görünüyor. "
                    "Bilgi amaçlıdır; numaralar otomatik değiştirilmedi, gerekirse dilekçede birleştirin."))
    return out


# --------------------------------------------------------------------------- #
# Numaralandırma düzeltme önerisi
# --------------------------------------------------------------------------- #


def plan_renumbering(analysis: PetitionAnalysis) -> dict[str, int]:
    """annex.id -> yeni numara (metindeki ilk geçiş sırası; yalnız listede olanlar sona, liste sırasıyla)."""
    ordered = sorted(analysis.annexes, key=_first_pos)
    ilk = ek_baslangici(analysis)
    return {a.id: i + ilk for i, a in enumerate(ordered)}


def propose_numbering_fix(analysis: PetitionAnalysis) -> NumberingFix:
    plan = plan_renumbering(analysis)
    taban = ek_baslangici(analysis) - 1   # P1: önceki dilekçenin son ek numarası (0 = ilk dilekçe)
    mapping: dict[int, int] = {}
    affected: list[AnnexReference] = []
    for a in analysis.annexes:
        new = plan[a.id]
        if _explicit_numbers(a):
            old = a.annex_number
            if old not in mapping or (mapping[old] == old and new != old):
                mapping[old] = new
        for r in a.references:
            if r.char_start == r.char_end and r.raw_text == "":
                continue  # aralığın örtük orta numarası
            if r.kind == ReferenceKind.EVIDENCE_LIST and not r.raw_text.strip().isdigit():
                continue  # numarasız madde işareti
            if taban and r.kind == ReferenceKind.EVIDENCE_LIST and (r.annex_number or 0) <= taban:
                continue  # P1: listede yeniden başlayan sıra ("1-, 2-") ek numarası değildir; yeniden yazılmaz
            if r.annex_number != new:
                affected.append(r.model_copy(update={"annex_number": new}))
    affected.sort(key=lambda r: (r.paragraph_index, r.char_start))
    return NumberingFix(mapping=mapping, affected_references=affected)


# --------------------------------------------------------------------------- #
# Numara önerisi emniyeti (Madde 2): sorulan atıf varken öneri üretilmez
# --------------------------------------------------------------------------- #


def pending_question_refs(analysis: PetitionAnalysis, cevaplanan: Iterable[tuple[int, int]] = ()
                          ) -> list[tuple[int, tuple[int, int]]]:
    """Henüz CEVAPLANMAMIŞ şüpheli (``foreign_references``) ve aday (``candidate_references``) atıfların
    [(ek numarası, (paragraf, karakter başlangıcı))] listesi. ``cevaplanan``: kullanıcının cevapladığı atıf anahtarları
    (``foreign_key`` / ``candidate_key``; "evet" denenler zaten ``include_foreign`` ile ek olmuştur, "hayır" denenler
    burada elenir). Yabancı/tahkim etiketleri (Exhibit, Annex …) ayrı numara ailesidir; dışarıda bırakılır."""
    cevap = {(int(a), int(b)) for a, b in cevaplanan}
    out: list[tuple[int, tuple[int, int]]] = []
    for r in analysis.foreign_references:
        if r.annex_number is None or foreign_key(analysis, r) in cevap:
            continue
        out.append((r.annex_number, (r.paragraph_index, r.char_start)))
    for r in analysis.candidate_references:
        if r.annex_number is None or _LABEL_RAW_RE.match(r.raw_text.strip()) or candidate_key(analysis, r) in cevap:
            continue
        out.append((r.annex_number, (r.paragraph_index, r.char_start)))
    return out


def _guard_numbering_fix(analysis: PetitionAnalysis, fix: NumberingFix,
                         bekleyen: list[tuple[int, tuple[int, int]]]) -> bool:
    """Öneri sorulan bir atıfla çakışıyor mu (True = üretilmemeli). Sorulan atıf "evet" denirse bu dilekçenin eki olur ve
    okuma sırası/numaralar kayar; bu yüzden (a) numarası önerinin değiştirdiği numara aralığına (eski ve yeni numaraların
    en küçüğü..en büyüğü) giriyorsa ya da (b) metinde değişen bir ekten ÖNCE geçiyorsa öneri yanlış çıkabilir."""
    taban = ek_baslangici(analysis) - 1
    bekleyen = [(n, pos) for n, pos in bekleyen if n > taban]   # <=N: önceki dilekçenin numarası, bu serinin dışında
    if not bekleyen:
        return False
    plan = plan_renumbering(analysis)
    degisen = [(a, plan[a.id]) for a in analysis.annexes if plan[a.id] != a.annex_number]
    sayilar = {a.annex_number for a, _ in degisen} | {y for _, y in degisen}
    sayilar |= {r.annex_number for r in fix.affected_references if r.annex_number is not None}
    if not sayilar:
        return False
    alt, ust = min(sayilar), max(sayilar)
    ilk_konum = [_first_pos(a) for a, _ in degisen]
    for n, pos in bekleyen:
        if alt <= n <= ust or any(pos < k for k in ilk_konum):
            return True
    return False


_ELLE_UYARI = (" Bazı ek atıfları rakamla yazılmadığından numaralar otomatik düzeltilemez; "
               "dilekçede elle kontrol edin.")


def refresh_numbering_fix(analysis: PetitionAnalysis, cevaplanan: Iterable[tuple[int, int]] = ()) -> None:
    """``analysis.proposed_fix``'i (yeniden) hesaplar. Cevaplanmamış şüpheli/aday atıf (``pending_question_refs``) önerinin
    numaralarıyla çakışıyorsa öneri ÜRETİLMEZ (tutarlılık uyarıları kalır; sorular cevaplanınca bu fonksiyon yeniden
    çağrılır). Yanlış numara önerisi Word dilekçesine yazılan en pahalı hata olduğundan emniyet yönündedir."""
    if any(i.message == _SIFIR_UYARISI for i in analysis.issues):
        analysis.proposed_fix = None   # 0'dan başlayan numaralamada öneri yanlış olabilir: elle kontrol
        return
    fix = propose_numbering_fix(analysis)
    if any(r.kind == ReferenceKind.INLINE_TAG and r.raw_text and not re.search(r"\d", r.raw_text)
           for r in fix.affected_references):
        # "birinci ekte", "EK-BİR", "Ek¹": Word'de yeniden yazılamaz; yarım düzeltme dilekçeyi bozar
        analysis.proposed_fix = None
        for i in analysis.issues:
            if i.type in (ConsistencyIssueType.SKIPPED_NUMBER, ConsistencyIssueType.OUT_OF_ORDER,
                          ConsistencyIssueType.DUPLICATE_NUMBER) and _ELLE_UYARI not in i.message:
                i.message += _ELLE_UYARI
        return
    if (fix.is_noop and not fix.affected_references) or _guard_numbering_fix(
            analysis, fix, pending_question_refs(analysis, cevaplanan)):
        analysis.proposed_fix = None
        return
    analysis.proposed_fix = fix
