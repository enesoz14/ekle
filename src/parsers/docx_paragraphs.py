"""DOCX dilekçe için TEK "mantıksal paragraf" sayıcısı (K4).

Paragraf dizini sözleşmesi (üç yer AYNI listeyi kullanır; sırayı burası belirler):
    * petition_analyzer (okuma)            -> ``paragraph_texts``  (dizin = ``AnnexReference.paragraph_index``)
    * docx_updater.apply_numbering_fix      -> aynı listedeki ``LogicalParagraph.par`` yerinde güncellenir
    * petition_analyzer.docx_paragraph_images -> aynı dizinle görseller

Liste BELGE SIRASIYLA dolaşılarak üretilir:
    1. gövde paragrafı (``w:body/w:p``)                                        bölge ``govde``
    2. gövde tablosu hücre paragrafları: satır -> hücre -> paragraf, iç içe tablo dahil, birleştirilmiş
       hücreler (yatay ``gridSpan``, dikey ``vMerge`` devamı) HAM XML dolaşıldığı için tekrarlanmaz      ``tablo``
    3. blok ``w:sdt`` (içerik denetimi) içeriği, yerinde (satır içi ``w:sdt`` zaten host paragrafın
       metnindedir: ``visible_runs`` derin dolaşır)                                                     ``sdt``
    4. dipnot / sonnot paragrafları, dayandıkları paragrafın HEMEN ARKASINA                              ``dipnot``
    5. metin kutusu (``w:txbxContent``) paragrafları, host paragrafın arkasına (yalnız ``mc:Choice``;
       ``mc:Fallback`` kopyası atlanır)                                                                  ``kutu``

HARİÇ tutulanlar: delil/ek tablosu (``Ek No | Belge Niteliği | İspat Konusu`` benzeri; bkz. ``is_evidence_table``;
``docx_updater._renumber_tables`` ve liste mantığı yönetir), içindekiler (TOC) içerik denetimi, üst/alt bilgi
(taranır, okunmaz: ``unread_region_notes``).

Geriye uyum: tablosuz / blok-sdt'siz / dipnotsuz / metin kutusuz belgede liste ``doc.paragraphs`` ile BİREBİR aynıdır.
Dipnot/sonnot bölümleri python-docx'te ham ``Part`` olarak durur; düzenleme ``commit_edits`` ile geri yazılır.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Optional

from docx.oxml import parse_xml
from docx.table import Table
from docx.text.paragraph import Paragraph
from lxml import etree

from src.parsers.petition_analyzer import _TAG_RE, _header_row, normalize_text, paragraph_text

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
_P, _TBL, _TR, _TC, _SDT = _W + "p", _W + "tbl", _W + "tr", _W + "tc", _W + "sdt"
_TXBX = _W + "txbxContent"
_FALLBACK = _MC + "Fallback"
_FOOT_REF, _END_REF = _W + "footnoteReference", _W + "endnoteReference"

REGION_BODY, REGION_TABLE, REGION_SDT, REGION_NOTE, REGION_BOX = "govde", "tablo", "sdt", "dipnot", "kutu"

# Dipnot bölümündeki ayırıcı/devam notları gerçek not değildir.
_SKIP_NOTE_TYPES = {"separator", "continuationSeparator", "continuationNotice"}
# Otomatik üretilen içerik denetimleri (içindekiler vb.): başlıkların kopyasıdır, atıf kaynağı değildir.
_GENERATED_SDT_GALLERIES = {"table of contents", "tables of contents", "table of figures"}
# Delil tablosu tanıma ölçütüne ek koruma: başlık hücreleri kısa olmalı (uzun metin hücresi başlık sayılmaz).
_HEADER_CELL_MAX = 60


@dataclass
class LogicalParagraph:
    """Bir mantıksal paragraf: python-docx ``Paragraph`` + bölge etiketi + sahibi olan OPC bölümü."""

    par: Paragraph
    region: str
    part: object = None                 # paragrafın ait olduğu bölüm (görsel ilişkileri için)
    holder: Optional["_NotesHolder"] = None   # dipnot/sonnot bölümü ise geri yazılacak sahibi

    @property
    def text(self) -> str:
        return normalize_text(paragraph_text(self.par))


class _NotesHolder:
    """footnotes.xml / endnotes.xml (python-docx'te ham ``Part``): ayrıştırılmış ağaç + geri yazım."""

    def __init__(self, part) -> None:
        self.part = part
        el = getattr(part, "_element", None)
        self._native = el is not None
        self.root = el if self._native else parse_xml(part.blob)
        self._by_id: dict[str, object] = {}
        for note in self.root:
            if note.tag not in (_W + "footnote", _W + "endnote"):
                continue
            if note.get(_W + "type") in _SKIP_NOTE_TYPES:
                continue
            nid = note.get(_W + "id")
            if nid is not None:
                self._by_id[nid] = note

    def note(self, note_id: str):
        return self._by_id.get(note_id)

    def commit(self) -> None:
        if not self._native:
            self.part._blob = etree.tostring(self.root, xml_declaration=True, encoding="UTF-8", standalone=True)


# --------------------------------------------------------------------------- #
# Delil tablosu tanıma
# --------------------------------------------------------------------------- #


def is_evidence_table(tbl_el, parent=None) -> bool:
    """``Ek No | Belge Niteliği | İspat Konusu`` (veya ``Sıra No | Ne Olduğu | Neyi Kanıtladığı``, ``Delil No | …``)
    biçimli ek/delil tablosu mu?

    Ölçüt = ``petition_analyzer._header_row`` (ilk iki satırdan biri; numara sütunu başlığı + açıklama sözcüğü)
    ve EK koruma: başlık hücrelerinin her biri en çok 60 karakter (bir metin hücresi başlık sayılmaz). Bu tabloyu
    ``docx_updater._renumber_tables`` / liste mantığı yönetir; sayıcı dışında tutulur (çift sayım olmasın).
    """
    try:
        t = Table(tbl_el, parent)
        if not t.rows:
            return False
        h = _header_row(t)
        if h is None:
            return False
        from src.parsers.petition_analyzer import _cell_text, _row_cells

        return all(len(_cell_text(c)) <= _HEADER_CELL_MAX for c in _row_cells(t.rows[h]))
    except Exception:  # noqa: BLE001 — bozuk tablo yapısı: delil tablosu sayılmaz (okunur)
        return False


# --------------------------------------------------------------------------- #
# Dolaşma
# --------------------------------------------------------------------------- #


def _has_ancestor(el, tags: set, stop) -> bool:
    anc = el.getparent()
    while anc is not None and anc is not stop:
        if anc.tag in tags:
            return True
        anc = anc.getparent()
    return False


class _Ctx:
    def __init__(self, doc) -> None:
        self.doc = doc
        self.parent = doc._body
        self.part = doc.part
        self.notes: dict[str, Optional[_NotesHolder]] = {}
        self.seen_notes: set[tuple[str, str]] = set()
        self.out: list[LogicalParagraph] = []
        self._load_notes()

    def _load_notes(self) -> None:
        self.notes = {"footnote": None, "endnote": None}
        for rel in self.doc.part.rels.values():
            if getattr(rel, "is_external", False):
                continue
            rt = rel.reltype
            kind = "footnote" if rt.endswith("/footnotes") else "endnote" if rt.endswith("/endnotes") else None
            if kind and self.notes[kind] is None:
                try:
                    self.notes[kind] = _NotesHolder(rel.target_part)
                except Exception:  # noqa: BLE001 — bozuk dipnot bölümü okunmaz, belge yine açılmalı
                    self.notes[kind] = None


def _emit(p, region: str, ctx: _Ctx, part=None, holder=None) -> None:
    ctx.out.append(LogicalParagraph(Paragraph(p, ctx.parent), region, part or ctx.part, holder))
    # dipnot / sonnot: dayandığı paragrafın hemen arkasında
    for ref in p.iter(_FOOT_REF, _END_REF):
        if _has_ancestor(ref, {_FALLBACK}, p):
            continue
        kind = "footnote" if ref.tag == _FOOT_REF else "endnote"
        nid = ref.get(_W + "id")
        key = (kind, str(nid))
        h = ctx.notes.get(kind)
        if h is None or key in ctx.seen_notes:
            continue
        note = h.note(str(nid))
        if note is None:
            continue
        ctx.seen_notes.add(key)
        _walk(note, REGION_NOTE, ctx, part=h.part, holder=h)
    # metin kutuları: yalnız en dıştaki, yalnız mc:Choice (Fallback aynı metnin kopyasıdır)
    for box in p.iter(_TXBX):
        if _has_ancestor(box, {_TXBX, _FALLBACK}, p):
            continue
        _walk(box, REGION_BOX, ctx, part=part, holder=holder)


def _tr_cells(tr):
    for ch in tr.iterchildren():
        if ch.tag == _TC:
            yield ch
        elif ch.tag == _SDT:                       # hücreyi saran satır düzeyi sdt (nadir)
            content = ch.find(_W + "sdtContent")
            if content is not None:
                for c in content.iterchildren(_TC):
                    yield c


def _is_generated_sdt(sdt) -> bool:
    pr = sdt.find(_W + "sdtPr")
    if pr is None:
        return False
    gal = pr.find(_W + "docPartObj/" + _W + "docPartGallery")
    return gal is not None and (gal.get(_W + "val") or "").strip().lower() in _GENERATED_SDT_GALLERIES


def _walk(container, region: str, ctx: _Ctx, part=None, holder=None) -> None:
    for ch in container.iterchildren():
        tag = ch.tag
        if tag == _P:
            _emit(ch, region, ctx, part, holder)
        elif tag == _TBL:
            if is_evidence_table(ch, ctx.parent):
                continue
            for tr in ch.iterchildren(_TR):
                for tc in _tr_cells(tr):
                    _walk(tc, REGION_TABLE if region in (REGION_BODY, REGION_SDT) else region, ctx, part, holder)
        elif tag == _SDT:
            content = ch.find(_W + "sdtContent")
            if content is None or _is_generated_sdt(ch):
                continue
            _walk(content, REGION_SDT if region == REGION_BODY else region, ctx, part, holder)


def logical_paragraphs(doc) -> list[LogicalParagraph]:
    """Belge sırasıyla mantıksal paragraf listesi (modül açıklamasındaki sözleşme)."""
    ctx = _Ctx(doc)
    _walk(doc.element.body, REGION_BODY, ctx)
    return ctx.out


def paragraph_texts(doc) -> list[str]:
    """``analysis.paragraphs`` için normalize edilmiş metinler (dizin = mantıksal paragraf dizini)."""
    return [lp.text for lp in logical_paragraphs(doc)]


def commit_edits(items: Iterable[LogicalParagraph]) -> None:
    """Dipnot/sonnot paragraflarında yapılan düzenlemeleri bölümlere geri yazar (kaydetmeden ÖNCE çağrılır)."""
    done: set[int] = set()
    for lp in items:
        h = lp.holder
        if h is not None and id(h) not in done:
            done.add(id(h))
            h.commit()


def own_descendants(p_el, tag: str):
    """``p_el`` altında ``tag`` öğeleri; metin kutusu içindekiler (ayrı mantıksal paragraflardır) HARİÇ."""
    for el in p_el.iter(tag):
        if _has_ancestor(el, {_TXBX}, p_el):
            continue
        yield el


# --------------------------------------------------------------------------- #
# K4a: okunmayan bölgeler (üst bilgi / alt bilgi) taraması
# --------------------------------------------------------------------------- #


def _count_tags(text: str) -> int:
    n = 0
    prev_end = -1
    for m in _TAG_RE.finditer(text):
        s = m.group()
        if s[:1] == "e" and not text[max(0, m.start() - 2):m.start()].strip().endswith("("):
            continue   # küçük harfli "ek 2" yalnız parantez içinde atıf sayılır ("ek 2 gün" değil)
        if m.start() == prev_end:
            continue
        prev_end = m.end()
        n += 1
    return n


def unread_region_notes(doc) -> list[tuple[str, int]]:
    """Okunmayan Word bölgelerinde ("üst bilgi", "alt bilgi") ek atfı sayısı: [(bölge etiketi, atıf sayısı)].
    Yalnız atıf bulunan bölgeler döner. Okunan bölgeler (tablo, sdt, dipnot, metin kutusu) için uyarı gerekmez."""
    from docx.opc.constants import RELATIONSHIP_TYPE as RT

    counts = {"üst bilgi": 0, "alt bilgi": 0}
    seen: set[int] = set()
    for rel in doc.part.rels.values():
        if getattr(rel, "is_external", False) or rel.reltype not in (RT.HEADER, RT.FOOTER):
            continue
        part = rel.target_part
        if id(part) in seen:
            continue
        seen.add(id(part))
        label = "üst bilgi" if rel.reltype == RT.HEADER else "alt bilgi"
        root = getattr(part, "_element", None)
        if root is None:
            try:
                root = parse_xml(part.blob)
            except Exception:  # noqa: BLE001
                continue
        for p in root.iter(_P):
            if _has_ancestor(p, {_FALLBACK}, root):
                continue
            text = normalize_text(paragraph_text(Paragraph(p, doc._body)))
            counts[label] += _count_tags(text)
    return [(k, v) for k, v in counts.items() if v]


def legacy_layout_differs(path) -> bool:
    """K4 öncesi düzen (yalnız ``doc.paragraphs``) bu belge için bugünkü mantıksal listeden FARKLI mı?
    Farklıysa K4 öncesi kaydedilmiş analizin paragraf anahtarları (yabancı/aday cevapları, ek konumları) bu
    belgede kaymış olabilir. Tablo/sdt/dipnot/metin kutusu yoksa liste birebir aynıdır (False)."""
    from docx import Document

    doc = Document(str(path))
    legacy = [normalize_text(paragraph_text(p)) for p in doc.paragraphs]
    return paragraph_texts(doc) != legacy
