"""Ek numarası düzeltmesini .docx'e uygular ve HMK delil tablosunu enjekte eder.

Giriş dosyası asla değiştirilmez; çıktı ``out_path``'e yazılır. .udf/.pdf/.doc/.rtf/.odt dilekçeler şimdilik salt okunurdur.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Sequence

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt

from src.gunluk_maske import gizli
from src.models.schemas import AnnexReference, NumberingFix, PetitionAnalysis, PetitionAnnex, ReferenceKind
from src.parsers.docx_paragraphs import commit_edits, logical_paragraphs
from src.parsers.petition_analyzer import (
    _find_list,
    docx_has_evidence_table,
    normalize_text,
    paragraph_text,
    visible_runs,
    read_petition,
    tr_upper,
)

log = logging.getLogger(__name__)

# Büronun dilekçelerindeki delil listesi biçimi (büronun bir dava dilekçesi örnek alındı):
# "Delil Listesi:" (kalın) + 3 sütunlu tablo, Times New Roman 13 pt, iki yana yaslı, satır aralığı 1,2.
TABLE_HEADING = "Delil Listesi:"
TABLE_HEADERS = ("Ek No.", "Ne Olduğu", "Neyi Kanıtladığı")
TABLE_FONT = "Times New Roman"
TABLE_FONT_SIZE = 13            # pt (sz=26)
TABLE_COL_TWIPS = (679, 3927, 4394)   # toplam 9000 twip
TABLE_INDENT_TWIPS = 108
TABLE_LINE_SPACING = 288        # 240 = tek satır -> 1,2 satır
TABLE_ROW_HEIGHT = 349


def ispat_konusu_bos_ekler(annexes: Sequence[PetitionAnnex]) -> list[int]:
    """S26 / HMK m.194/2: ispat konusu (``evidence_subject``) boş ya da yalnız boşluktan oluşan eklerin
    numaraları (artan sırada, tekrarsız). Tablo yazımını DEĞİŞTİRMEZ; yalnız uyarı için kullanılır."""
    return sorted({a.annex_number for a in annexes if not (a.evidence_subject or "").strip()})


def _ek_listesi(numaralar: Sequence[int], en_cok: int = 8) -> str:
    etiket = [f"EK-{n}" for n in numaralar[:en_cok]]
    metin = ", ".join(etiket)
    if len(numaralar) > en_cok:
        metin += f" (+{len(numaralar) - en_cok} ek)"
    return metin


def hmk_194_2_uyarisi(numaralar: Sequence[int], kisa: bool = False) -> str:
    """Boş ispat konusu için avukata hitap eden 1-2 cümlelik uyarı; boş liste için ''.

    ``kisa=True``: kalıcı bilgi şeridi sürümü (tek cümle)."""
    if not numaralar:
        return ""
    liste = _ek_listesi(list(numaralar))
    if kisa:
        return (f"{liste} için ispat konusu boş; HMK m.194/2 gereği her delilin hangi vakıanın ispatı için "
                "gösterildiğini belirtmeniz gerekir.")
    return (f"{liste} için ispat konusu boş. HMK m.194/2 gereği her delilin hangi vakıanın ispatı için "
            "gösterildiğini belirtmeniz gerekir; boş bırakırsanız tabloyu elle doldurmanız gerekir.")


def _require_docx(path: Path, action: str) -> None:
    if Path(path).suffix.lower() != ".docx":
        raise NotImplementedError(
            f"{Path(path).suffix or 'bu'} biçimindeki dilekçeler şimdilik salt okunur; {action} yalnızca .docx için desteklenir."
        )


def _check_out(docx_path: Path, out_path: Path) -> None:
    if Path(out_path).resolve() == Path(docx_path).resolve():
        raise ValueError("Giriş dosyasının üzerine yazılamaz; farklı bir out_path verin.")
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)


# --------------------------------------------------------------------------- #
# Paragraf içi metin düzenleme (run biçimini koruyarak)
# --------------------------------------------------------------------------- #


def _replace_in_paragraph(par, a: int, b: int, new: str) -> None:
    """Paragraf metninde [a, b) aralığını ``new`` ile değiştirir (a == b: ekleme).

    Değişen metin, aralığın başladığı run'a yazılır; aralığın kapladığı diğer run'lardan karakterler silinir.
    Ekleme durumunda metin, a konumundan hemen önceki run'ın sonuna eklenir (atıf ifadesinin biçimini alır).
    """
    runs = visible_runs(par)  # izlenen eklemeler (w:ins) dahil; silinenler hariç
    texts = [r.text for r in runs]
    bounds, pos = [], 0
    for t in texts:
        bounds.append((pos, pos + len(t)))
        pos += len(t)
    if a == b:
        idx = next((i for i, (s, e) in enumerate(bounds) if s < a <= e), None)
        if idx is None:
            idx = next((i for i, (s, e) in enumerate(bounds) if s <= a < e), None)
        if idx is None:
            return
        s, _ = bounds[idx]
        t = texts[idx]
        runs[idx].text = t[: a - s] + new + t[a - s:]
        return
    first = True
    for i, (s, e) in enumerate(bounds):
        if e <= a or s >= b:
            continue
        t = texts[i]
        lo, hi = max(a, s) - s, min(b, e) - s
        runs[i].text = t[:lo] + (new if first else "") + t[hi:]
        first = False


def _locate(text: str, ref: AnnexReference) -> tuple[int, int] | None:
    a, b = ref.char_start, ref.char_end
    if text[a:b] == ref.raw_text:
        return a, b
    if ref.kind == ReferenceKind.NATURAL_LANGUAGE and not ref.raw_text:
        return None
    hits = [m.start() for m in re.finditer(re.escape(ref.raw_text), text)] if ref.raw_text else []
    if not hits:
        return None
    s = min(hits, key=lambda h: abs(h - a))
    return s, s + len(ref.raw_text)


def apply_numbering_fix(docx_path: str | Path, analysis: PetitionAnalysis, fix: NumberingFix,
                        out_path: str | Path) -> Path:
    """Ek numaralarını metinde ve delil listesinde yeniden yazar; sonucu ``out_path``'e kaydeder.

    ``fix.affected_references`` içindeki her referans yeni numarayı ``annex_number`` alanında taşır
    (bkz. petition_analyzer modül açıklaması). Doğal dil atıflarına atıf ifadesinden hemen sonra
    " (EK-n)" eklenir.
    """
    docx_path, out_path = Path(docx_path), Path(out_path)
    _require_docx(docx_path, "numara düzeltmesi")
    _check_out(docx_path, out_path)
    doc = Document(str(docx_path))
    # K4: dizin sözleşmesi okuma ile AYNI sayıcıdan gelir (gövde + tablo + sdt + dipnot + metin kutusu)
    items = logical_paragraphs(doc)

    by_par: dict[int, list[AnnexReference]] = {}
    for r in fix.affected_references:
        if r.annex_number is None:
            continue
        by_par.setdefault(r.paragraph_index, []).append(r)

    for pi, refs in by_par.items():
        if pi >= len(items):
            log.warning("Paragraf %s bulunamadı, atlandı", pi)
            continue
        par = items[pi].par
        for ref in sorted(refs, key=lambda r: r.char_start, reverse=True):
            raw = paragraph_text(par)
            text = normalize_text(raw)
            if len(text) != len(raw):
                text = raw  # NFC uzunluğu değiştiriyor; ham metinle ara
            loc = _locate(text, ref)
            if loc is None:
                log.warning("Atıf bulunamadı (paragraf %s): %r", pi, gizli(ref.raw_text))
                continue
            a, b = loc
            new_no = ref.annex_number
            if ref.kind == ReferenceKind.NATURAL_LANGUAGE:
                if re.match(r"\s*\(\s*EK", text[b:b + 12]):
                    continue  # zaten etiketli
                _replace_in_paragraph(par, b, b, f" (EK-{new_no})")
            elif ref.kind == ReferenceKind.EVIDENCE_LIST and not re.search(r"\d", text[a:b]):
                continue
            else:
                m = re.search(r"\d+", text[a:b])
                if not m:
                    continue
                _replace_in_paragraph(par, a + m.start(), a + m.end(), str(new_no))
    commit_edits(items)                       # dipnot/sonnot bölümlerine yapılan düzenlemeleri geri yaz
    _renumber_tables(doc, dict(fix.mapping or {}))
    doc.save(str(out_path))
    return out_path


def _renumber_tables(doc, mapping: dict[int, int]) -> None:
    """Dilekçedeki delil tablosu da metinle aynı eşlemeyle yeniden numaralanır ve satırlar yeni sıraya dizilir
    (aksi hâlde düzeltilmiş metin ile tablo çelişiyordu). Word'ün otomatik numaraları satır sırasından çıkar."""
    from src.parsers.petition_analyzer import _column_roles, _header_row, _row_cells

    if not mapping:
        return
    for t in doc.tables:
        h = _header_row(t) if t.rows else None
        if h is None:
            continue
        num_c, _, _ = _column_roles([c.text for c in _row_cells(t.rows[h])])
        rows = []
        for pos, row in enumerate(t.rows[h + 1:]):
            cells = _row_cells(row)
            if num_c >= len(cells):
                rows.append((10**6 + pos, row))
                continue
            cell = cells[num_c]
            text = cell.text
            m = re.search(r"\d{1,3}", text)
            old = int(m.group()) if m else pos + 1   # otomatik numara: satır sırası
            new = mapping.get(old, old)
            if m and new != old:
                for par in cell.paragraphs:
                    pt = paragraph_text(par)
                    pm = re.search(r"\d{1,3}", pt)
                    if pm:
                        _replace_in_paragraph(par, pm.start(), pm.end(), str(new))
                        break
            rows.append((new * 1000 + pos, row))
        ordered = [r for _, r in sorted(rows, key=lambda x: x[0])]
        if [id(r) for r in ordered] != [id(r) for _, r in rows]:
            tbl = t._tbl
            for r in ordered:
                tbl.remove(r._tr)
            for r in ordered:
                tbl.append(r._tr)


# --------------------------------------------------------------------------- #
# Delil tablosu
# --------------------------------------------------------------------------- #


def has_evidence_table(docx_path: str | Path) -> bool:
    p = Path(docx_path)
    if p.suffix.lower() == ".docx":
        return docx_has_evidence_table(Document(str(p)))
    return read_petition(p)[2]


def _el(tag: str, **attrs) -> OxmlElement:
    e = OxmlElement(tag)
    for k, v in attrs.items():
        e.set(qn(f"w:{k}"), str(v))
    return e


def _set_table_props(tbl) -> None:
    """Genişlik 9000 twip, girinti 108, tüm kenarlıklar tek çizgi 4/8 pt, sabit düzen."""
    tblPr = tbl._tbl.tblPr
    for child in list(tblPr):
        if child.tag in (qn("w:tblW"), qn("w:tblInd"), qn("w:tblBorders"), qn("w:tblLayout"), qn("w:jc")):
            tblPr.remove(child)
    tblPr.append(_el("w:tblW", w=sum(TABLE_COL_TWIPS), type="dxa"))
    tblPr.append(_el("w:tblInd", w=TABLE_INDENT_TWIPS, type="dxa"))
    borders = _el("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        borders.append(_el(f"w:{edge}", val="single", sz=4, space=0, color="auto"))
    tblPr.append(borders)
    tblPr.append(_el("w:tblLayout", type="fixed"))
    for gc, w in zip(tbl._tbl.tblGrid.findall(qn("w:gridCol")), TABLE_COL_TWIPS):
        gc.set(qn("w:w"), str(w))


def _format_par(par, bold: bool = False) -> None:
    pf = par.paragraph_format
    pf.space_before = Pt(0)
    pf.space_after = Pt(0)
    pf.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    pPr = par._p.get_or_add_pPr()
    spacing = pPr.find(qn("w:spacing"))
    if spacing is None:
        spacing = _el("w:spacing")
        pPr.append(spacing)
    spacing.set(qn("w:after"), "0")
    spacing.set(qn("w:line"), str(TABLE_LINE_SPACING))
    spacing.set(qn("w:lineRule"), "auto")


def _run(par, text: str, bold: bool = False):
    run = par.add_run(text)
    run.bold = bold
    run.font.name = TABLE_FONT
    run.font.size = Pt(TABLE_FONT_SIZE)
    rPr = run._r.get_or_add_rPr()
    fonts = rPr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = _el("w:rFonts")
        rPr.insert(0, fonts)
    for k in ("ascii", "hAnsi", "cs", "eastAsia"):
        fonts.set(qn(f"w:{k}"), TABLE_FONT)
    return run


def _cell_text(cell, text: str, bold: bool = False, width: int = 0, vcenter: bool = False) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    for child in list(tcPr):
        if child.tag in (qn("w:tcW"), qn("w:vAlign")):
            tcPr.remove(child)
    tcPr.append(_el("w:tcW", w=width, type="dxa"))
    if vcenter:
        tcPr.append(_el("w:vAlign", val="center"))
    par = cell.paragraphs[0]
    _format_par(par)
    lines = (text or "").split("\n")
    for i, ln in enumerate(lines):
        r = _run(par, ln, bold=bold)
        if i < len(lines) - 1:
            r.add_break()


def inject_evidence_table(docx_path: str | Path, annexes: Sequence[PetitionAnnex], out_path: str | Path) -> Path:
    """Delil listesinin ardına (liste yoksa 'SONUÇ' başlığından önce, o da yoksa belge sonuna) büronun
    biçimindeki 'Delil Listesi:' tablosunu ekler: Sıra No. | Ne Olduğu | Neyi Kanıtladığı."""
    docx_path, out_path = Path(docx_path), Path(out_path)
    _require_docx(docx_path, "delil tablosu enjeksiyonu")
    _check_out(docx_path, out_path)
    doc = Document(str(docx_path))

    paras = doc.paragraphs
    list_range, _ = _find_list([normalize_text(paragraph_text(p)) for p in paras])
    anchor = paras[list_range[1]]._p if list_range else None

    spacer = doc.add_paragraph()
    heading = doc.add_paragraph()
    _format_par(heading)
    _run(heading, TABLE_HEADING, bold=True)
    heading.paragraph_format.keep_with_next = True
    gap = doc.add_paragraph()
    _format_par(gap)

    rows = sorted(annexes, key=lambda a: a.annex_number)
    tbl = doc.add_table(rows=1 + len(rows), cols=3)
    tbl.autofit = False
    _set_table_props(tbl)
    for ri, row in enumerate(tbl.rows):
        trPr = row._tr.get_or_add_trPr()
        if ri == 0:
            trPr.append(OxmlElement("w:tblHeader"))  # sayfa geçişinde başlık satırı tekrarlanır
            for ci, h in enumerate(TABLE_HEADERS):
                _cell_text(row.cells[ci], h, bold=True, width=TABLE_COL_TWIPS[ci], vcenter=True)
        else:
            trPr.append(_el("w:trHeight", val=TABLE_ROW_HEIGHT))
            a = rows[ri - 1]
            _cell_text(row.cells[0], a.etiket or f"{a.annex_number}.", bold=True, width=TABLE_COL_TWIPS[0])  # P4: yabancı etiket korunur
            _cell_text(row.cells[1], a.title, width=TABLE_COL_TWIPS[1])
            _cell_text(row.cells[2], a.evidence_subject, width=TABLE_COL_TWIPS[2])
    trailing = doc.add_paragraph()
    _format_par(trailing)

    sonuc = None
    if anchor is None:  # delil listesi yok: SONUÇ başlığından önce
        sonuc = next((p for p in paras if tr_upper(normalize_text(paragraph_text(p))).strip().startswith(
            ("SONUÇ", "NETİCE"))), None)
    if sonuc is not None:
        for el in (spacer._p, heading._p, gap._p, tbl._tbl, trailing._p):
            sonuc._p.addprevious(el)
    elif anchor is not None:
        # sıra: boşluk, başlık, boş satır, tablo, boş paragraf
        for el in (trailing._p, tbl._tbl, gap._p, heading._p, spacer._p):
            anchor.addnext(el)
    else:
        spacer._p.getparent().remove(spacer._p)  # belge sonunda: boşluk paragrafı gereksiz
    doc.save(str(out_path))
    return out_path
