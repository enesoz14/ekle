"""K11 (S19): eski biçimli dilekçeler — ``.odt``, ``.rtf``, ``.doc`` — yerel okuma katmanı.

Hepsi %100 yereldir (dış servis/API yok, program indirme yok). Sonuç ``docx`` yoluyla AYNI sözleşmeyi taşır:

    * paragraf listesi (0 tabanlı dizin = ``AnnexReference.paragraph_index``); metin NBSP -> boşluk, NFC (``normalize_text``)
    * delil/ek tablosu (``Ek No | Belge Niteliği | İspat Konusu`` benzeri) paragraf listesine KATILMAZ; satırları
      ``table_items`` olarak ayrıca döner (docx_paragraphs.is_evidence_table / petition_analyzer.docx_table_items ile aynı ölçüt)
    * gövde, tablo hücreleri, dipnot/sonnot ve metin kutusu okunur; üst/alt bilgi, içindekiler, izlenen silmeler,
      yorumlar okunmaz

Biçime göre yol:
    .odt  zip içindeki content.xml (ek bağımlılık yok)
    .rtf  küçük, kendi ayrıştırıcımız (\\ansicpg/\\fcharset kod sayfaları, \\uN, \\'hh, tablo, dipnot, metin kutusu)
    .doc  (ikili Word 97-2003) sırayla: (a) Microsoft Word COM (Windows; görünmez, salt okunur, geçici .docx'e
          SaveAs2) -> (b) LibreOffice ``soffice --headless --convert-to docx`` -> (c) yerleşik ikili okuyucu
          (``olefile``; yalnız metin: parça tablosu + dipnot + metin kutusu) -> (d) anlaşılır Türkçe uyarı.
    Uzantı yanıltabilir (".doc" adlı RTF/docx/odt çok yaygın): içerik imzasına bakılır.

Ek belge olarak (müvekkil klasörü; .docx/.doc/.odt/.rtf) kullanım dosyanın sonundadır: ``ek_turu``,
``gorunum_pdf`` (sayfa düzeni korunan
Word/LibreOffice dönüşümü; tarama boyunca ``word_oturumu`` ile tek Word örneği) ve ``duz_metin`` (yedek).

Bu biçimlerde numara düzeltmesi/delil tablosu ekleme YAPILMAZ (``docx_updater``: yalnız .docx); dilekçe değiştirilemez.
"""

from __future__ import annotations

import email
import email.policy
import html
import logging
import os
import queue
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import zipfile
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator, Optional

from src import plat
from src.models.schemas import FileType
from src.parsers import word_kopya
from src.plat.sistem import word_com_kayitli
from src.plat.yollar import libreoffice_adaylari

log = logging.getLogger(__name__)

LEGACY_EXTS = (".doc", ".rtf", ".odt")
_EXT_TYPE = {".doc": FileType.DOC, ".rtf": FileType.RTF, ".odt": FileType.ODT}

#: İletilerde önerilen düzenleyici (Mac'te Word olmayabilir).
_WORD_DE = "Word ya da Pages'te" if plat.mac_mu() else "Word'de"
DOC_UNREADABLE_MSG = f"Bu .doc dosyası okunamadı; {_WORD_DE} açıp .docx olarak kaydedin."
EMPTY_MSG = f"Bu dilekçede okunabilir metin yok; {_WORD_DE} açıp .docx olarak kaydedin."
_MAX_XML = 200 * 1024 * 1024          # content.xml sıkıştırılmamış üst sınırı (zip bombası koruması)
_HEADER_CELL_MAX = 60                  # docx_paragraphs ile aynı: başlık hücreleri kısa olmalı

WORD_TIMEOUT = 60                      # sn (Word COM)
SOFFICE_TIMEOUT = 120                  # sn (LibreOffice)


@dataclass
class LegacyDoc:
    paras: list[str]
    ftype: FileType
    has_table: bool = False
    table_items: list[tuple[int, str, str]] = field(default_factory=list)
    docx_path: Optional[Path] = None   # .doc Word/LibreOffice ile docx'e çevrildiyse geçici dosya (üst/alt bilgi, görsel)
    route: str = ""                    # hangi yol okudu: odt | rtf | word | libreoffice | yerlesik | docx | ...


def _pa():
    from src.parsers import petition_analyzer
    return petition_analyzer


# --------------------------------------------------------------------------- #
# Tablo satırlarından delil tablosu (docx ile aynı ölçüt; metin listesi üzerinden)
# --------------------------------------------------------------------------- #


def _header_idx(rows: list[list[str]]) -> Optional[int]:
    pa = _pa()
    for i, row in enumerate(rows[:2]):
        if pa._is_evidence_header(row):
            return i
    return None


def _is_evidence_rows(rows: list[list[str]]) -> bool:
    h = _header_idx(rows)
    return h is not None and all(len(c) <= _HEADER_CELL_MAX for c in rows[h])


def table_items_from_rows(rows: list[list[str]]) -> list[tuple[int, str, str]]:
    """``petition_analyzer.docx_table_items`` ile aynı mantık (otomatik liste numarası hariç)."""
    pa = _pa()
    h = _header_idx(rows)
    if h is None:
        return []
    num_c, title_c, subj_c = pa._column_roles(rows[h])
    out: list[tuple[int, str, str]] = []
    for cells in rows[h + 1:]:
        if len(cells) < 2 or max(num_c, title_c) >= len(cells):
            continue
        m = re.search(r"\d{1,3}", cells[num_c])
        title = re.sub(r"\s+", " ", cells[title_c]).strip()
        subj = re.sub(r"\s+", " ", cells[subj_c]).strip() if subj_c is not None and subj_c < len(cells) else ""
        if m and title:
            out.append((int(m.group()), title, subj))
    return out


class _TableSink:
    """Okuyucuların ortak çıktısı: paragraflar + (delil tablosu dışlanmış) + delil tablosu satırları."""

    def __init__(self) -> None:
        self.paras: list[str] = []
        self.items: list[tuple[int, str, str]] = []
        self.has_table = False
        self.tumu = False                 # ek belge metni: her tablo (delil tablosu dahil) satır satır korunur

    def table(self, rows: list[list[str]], paras_of_table: list[str]) -> None:
        """Bir tablo bitti. Delil tablosuysa paragraflara katılmaz; değilse hücre paragrafları sırayla eklenir."""
        if self.tumu:
            if rows:
                self.paras.extend(" | ".join(c.replace("\n", " ").strip() for c in r) for r in rows)
            else:
                self.paras.extend(paras_of_table)
            return
        pa = _pa()
        norm_rows = [[pa.normalize_text(c).strip() for c in r] for r in rows]
        if norm_rows and _header_idx(norm_rows) is not None:
            self.has_table = True
            self.items.extend(table_items_from_rows(norm_rows))
        if norm_rows and _is_evidence_rows(norm_rows):
            return
        self.paras.extend(paras_of_table)


def _finish(sink: _TableSink, ftype: FileType, route: str) -> LegacyDoc:
    pa = _pa()
    paras = [pa.normalize_text(p).strip("\r\n") for p in sink.paras]
    if not any(p.strip() for p in paras) and not sink.items:
        raise ValueError(EMPTY_MSG)
    has_table = sink.has_table or pa._text_has_evidence_table("\n".join(paras))
    return LegacyDoc(paras=paras, ftype=ftype, has_table=has_table, table_items=list(sink.items), route=route)


# --------------------------------------------------------------------------- #
# ODT
# --------------------------------------------------------------------------- #

_NS = {
    "office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
    "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
    "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
    "draw": "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0",
}


def _q(prefix: str, name: str) -> str:
    return "{%s}%s" % (_NS[prefix], name)


_T_P, _T_H, _T_LIST, _T_LI, _T_LH = (_q("text", "p"), _q("text", "h"), _q("text", "list"), _q("text", "list-item"),
                                      _q("text", "list-header"))
_T_S, _T_TAB, _T_BR, _T_NOTE, _T_NOTEBODY = (_q("text", "s"), _q("text", "tab"), _q("text", "line-break"),
                                             _q("text", "note"), _q("text", "note-body"))
_T_SECTION = _q("text", "section")
_TB_TABLE, _TB_ROW, _TB_CELL = _q("table", "table"), _q("table", "table-row"), _q("table", "table-cell")
_TB_ROWGROUPS = {_q("table", n) for n in ("table-header-rows", "table-rows", "table-row-group")}
_DRAW_PREFIX = "{%s}" % _NS["draw"]
_SKIP_INLINE = {_q("office", "annotation"), _q("text", "tracked-changes"), _q("text", "note-citation"),
                _q("office", "annotation-end")}
_WS = re.compile(r"[ \t\r\n]+")


class _OdtReader:
    def __init__(self) -> None:
        self.sink = _TableSink()

    # -- satır içi metin ------------------------------------------------------
    def _inline(self, el: ET.Element, extra: list[str]) -> str:
        parts: list[str] = []
        if el.text:
            parts.append(_WS.sub(" ", el.text))
        for ch in el:
            tag = ch.tag
            if tag in _SKIP_INLINE:
                pass
            elif tag == _T_S:
                try:
                    parts.append(" " * int(ch.get(_q("text", "c"), "1")))
                except ValueError:
                    parts.append(" ")
            elif tag == _T_TAB:
                parts.append("\t")
            elif tag == _T_BR:
                parts.append("\n")
            elif tag == _T_NOTE:
                body = ch.find(_T_NOTEBODY)
                if body is not None:
                    self._blocks(body, extra)
            elif tag.startswith(_DRAW_PREFIX):     # çerçeve / metin kutusu / şekil: paragrafları host'un arkasına
                self._blocks(ch, extra)
            else:
                parts.append(self._inline(ch, extra))
            if ch.tail:
                parts.append(_WS.sub(" ", ch.tail))
        return "".join(parts)

    # -- bloklar ---------------------------------------------------------------
    def _blocks(self, container: ET.Element, out: list[str]) -> None:
        """container'ın blok çocukları belge sırasıyla ``out``'a paragraf olarak eklenir; tablolar sink'e bildirilir."""
        for ch in container:
            tag = ch.tag
            if tag in (_T_P, _T_H):
                extra: list[str] = []
                out.append(self._inline(ch, extra))
                out.extend(extra)              # dipnot / metin kutusu paragrafları host'un hemen arkasına
            elif tag in (_T_LIST, _T_LI, _T_LH, _T_SECTION) or tag.startswith(_DRAW_PREFIX):
                self._blocks(ch, out)
            elif tag == _TB_TABLE:
                self._table(ch, out)

    def _table(self, tbl: ET.Element, out: list[str]) -> None:
        rows: list[list[str]] = []
        table_paras: list[str] = []

        def walk(node: ET.Element) -> None:
            for ch in node:
                if ch.tag == _TB_ROW:
                    cells: list[str] = []
                    for c in ch:
                        if c.tag == _TB_CELL:
                            cell_paras: list[str] = []
                            self._blocks(c, cell_paras)
                            cells.append("\n".join(cell_paras))
                            table_paras.extend(cell_paras)
                    rows.append(cells)
                elif ch.tag in _TB_ROWGROUPS:
                    walk(ch)

        walk(tbl)
        if out is self.sink.paras:
            self.sink.table(rows, table_paras)
        else:                                  # dipnot/hücre içindeki tablo: düz metin olarak okunur
            out.extend(table_paras)


def read_odt(path: Path, tumu: bool = False) -> LegacyDoc:
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            if "content.xml" not in names:
                raise ValueError("ODT içinde content.xml bulunamadı")
            info = z.getinfo("content.xml")
            if info.file_size > _MAX_XML:
                raise ValueError("ODT içeriği olağandışı büyük")
            if "META-INF/manifest.xml" in names and b"encryption-data" in z.read("META-INF/manifest.xml"):
                raise ValueError("ODT dilekçe parola korumalı; parolasız .docx olarak kaydedin")
            raw = z.read("content.xml")
    except zipfile.BadZipFile as exc:
        raise ValueError(f"ODT dosyası okunamadı (bozuk olabilir): {exc}") from exc
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError(f"ODT dosyası okunamadı (bozuk olabilir): {exc}") from exc
    body = root.find(f"{_q('office', 'body')}/{_q('office', 'text')}")
    if body is None:
        raise ValueError("ODT metin belgesi değil (office:text yok)")
    rd = _OdtReader()
    rd.sink.tumu = tumu
    rd._blocks(body, rd.sink.paras)
    return _finish(rd.sink, FileType.ODT, "odt")


# --------------------------------------------------------------------------- #
# RTF
# --------------------------------------------------------------------------- #

_RTF_CHARSET_CP = {1: None, 2: None, 77: 10000, 128: 932, 129: 949, 130: 1361, 134: 936, 136: 950, 161: 1253,
                   162: 1254, 163: 1258, 177: 1255, 178: 1256, 186: 1257, 204: 1251, 222: 874, 238: 1250,
                   254: 437, 255: 850}
_RTF_TOKEN = re.compile(
    r"\\([a-zA-Z]+)(-?\d+)? ?"            # 1,2 kontrol sözcüğü + parametre (+ ayırıcı boşluk)
    r"|\\'([0-9a-fA-F]{2})"               # 3 \'hh
    r"|\\([^a-zA-Z0-9\r\n])"              # 4 kontrol simgesi
    r"|\\(\r?\n)"                          # 5 ters bölü + satır sonu = \par
    r"|([{}])"                             # 6 grup
    r"|([^\\{}\r\n]+)")                    # 7 düz metin
# Metni çıkmayan hedefler (içeriği atlanır)
_RTF_SKIP = {
    "colortbl", "stylesheet", "info", "pict", "header", "headerl", "headerr", "headerf", "footer", "footerl",
    "footerr", "footerf", "private", "themedata", "colorschememapping", "latentstyles", "datastore", "xmlnstbl",
    "rsidtbl", "generator", "listtable", "listoverridetable", "revtbl", "filetbl", "pgptbl", "operator", "title",
    "subject", "author", "keywords", "comment", "doccomm", "objdata", "result", "shprslt", "listtext", "pn",
    "pntext", "pntxta", "pntxtb", "nonshppict", "blipuid", "falt", "fldinst", "bkmkstart", "bkmkend", "annotation",
    "atnauthor", "atnid", "atntime", "atnref", "sp", "sn", "sv", "xe", "tc", "txe", "rxe", "ftnsep", "ftnsepc",
    "aftnsep", "aftnsepc", "ftncn", "aftncn", "docvar", "userprops", "mmathPr", "wgrffmtfilter", "pgdsctbl",
    "fchars", "lchars", "template", "defchp", "defpap", "background", "panose", "fname", "ffdeftext", "ffl",
    "ffname", "ffhelptext", "ffstattext", "ffentrymcr", "ffexitmcr", "formfield", "oleclsid", "objclass",
    "objname", "mhtmltag", "protusertbl", "password", "passwordhash", "writeprotect",
}
# \* ile başlayan (yok sayılabilir) ama İŞLENECEK hedefler
_RTF_STAR_KEEP = {"ud", "shpinst", "shptxt"}
_RTF_SYMBOLS = {"endash": "–", "emdash": "—", "lquote": "‘", "rquote": "’", "ldblquote": "“", "rdblquote": "”",
                "bullet": "•", "emspace": " ", "enspace": " ", "qmspace": " ", "tab": "\t", "line": "\n",
                "lbr": "\n", "zwj": "", "zwnj": "", "ltrmark": "", "rtlmark": ""}
_RTF_SIMPLE_SYM = {"~": " ", "_": "-", "-": "", "\\": "\\", "{": "{", "}": "}", "|": "", ":": ""}


class _Ctx:
    """Bir paragraf akışı: ana metin / dipnot / metin kutusu."""

    def __init__(self) -> None:
        self.cur: list[str] = []
        self.paras: list[str] = []
        self.pending: list[str] = []   # dipnot / kutu paragrafları (host paragraftan SONRA eklenir)
        self.host: Optional["_Ctx"] = None


class _RtfState:
    __slots__ = ("skip", "uc", "font", "ctx", "dest", "fontdef", "star", "own")

    def __init__(self) -> None:
        self.skip = False
        self.uc = 1
        self.font = 0
        self.ctx: Optional[_Ctx] = None
        self.dest: Optional[str] = None
        self.fontdef = 0
        self.star = False
        self.own = False                 # bu grup kendi paragraf akışını (dipnot/kutu) açtı: yalnız o grup kapanışında biter

    def copy(self) -> "_RtfState":
        n = _RtfState()
        for a in self.__slots__:
            setattr(n, a, getattr(self, a))
        n.own = False
        return n


class _RtfReader:
    def __init__(self) -> None:
        self.sink = _TableSink()
        self.main = _Ctx()
        self.default_cp = 1252
        self.deff = 0
        self.fonts: dict[int, int] = {}          # font numarası -> charset
        self.pend: list[int] = []                # birikmiş \'hh baytları
        self.pend_cp = 1252
        self.skip_chars = 0                      # \uN sonrası atlanacak yedek karakter sayısı
        # tablo izleme
        self.in_row = False
        self.rows: list[list[str]] = []
        self.cells: list[str] = []
        self.cell_paras: list[str] = []
        self.tbl_start: Optional[int] = None
        self.row_end_len = -1

    # -- çıktı ------------------------------------------------------------------
    def _cp_for(self, st: _RtfState) -> int:
        cs = self.fonts.get(st.font)
        if cs is None or cs == 0:
            return self.default_cp
        cp = _RTF_CHARSET_CP.get(cs)
        return cp or self.default_cp

    def _flush_bytes(self, st: _RtfState) -> None:
        if not self.pend:
            return
        data = bytes(self.pend)
        self.pend = []
        cp = self.pend_cp
        try:
            txt = data.decode("mac_roman" if cp == 10000 else f"cp{cp}", errors="replace")
        except LookupError:
            txt = data.decode("cp1252", errors="replace")
        if st.ctx is not None and not st.skip:
            st.ctx.cur.append(txt)

    def _put(self, st: _RtfState, text: str) -> None:
        if st.skip or st.ctx is None or not text:
            return
        self._flush_bytes(st)
        st.ctx.cur.append(text)

    def _put_byte(self, st: _RtfState, b: int) -> None:
        if st.skip or st.ctx is None:
            return
        cp = self._cp_for(st)
        if self.pend and cp != self.pend_cp:
            self._flush_bytes(st)
        self.pend_cp = cp
        self.pend.append(b)

    def _flush_par(self, st: _RtfState, force: bool = True) -> None:
        ctx = st.ctx
        if ctx is None:
            return
        self._flush_bytes(st)
        raw = "".join(ctx.cur)
        ctx.cur = []
        if not force and not raw.strip():
            return
        text = raw.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
        if ctx is self.main and not self.in_row and self.tbl_start is not None:
            self._close_table()
        ctx.paras.append(text)
        if self.in_row and ctx is self.main:
            self.cell_paras.append(text)
        ctx.paras.extend(ctx.pending)
        if self.in_row and ctx is self.main:
            self.cell_paras.extend(ctx.pending)
        ctx.pending = []

    # -- tablo ------------------------------------------------------------------
    def _close_table(self) -> None:
        if self.tbl_start is None:
            return
        tp = self.main.paras[self.tbl_start:]
        del self.main.paras[self.tbl_start:]
        self.sink.paras.extend(self.main.paras)
        self.main.paras = []
        self.sink.table(self.rows, tp)
        self.rows, self.cells, self.cell_paras, self.tbl_start = [], [], [], None

    def _row_start(self) -> None:
        if self.tbl_start is not None and len(self.main.paras) != self.row_end_len:
            self._close_table()                # arada tablo dışı paragraf var: yeni tablo
        if self.tbl_start is None:
            self.tbl_start = len(self.main.paras)
        self.in_row = True
        self.cells, self.cell_paras = [], []

    # -- ana döngü ------------------------------------------------------------------
    def parse(self, s: str) -> None:
        pos, n = 0, len(s)
        st = _RtfState()
        st.ctx = self.main
        root = st
        stack: list[_RtfState] = []
        group_start = False
        match = _RTF_TOKEN.match
        while pos < n:
            m = match(s, pos)
            if m is None:
                pos += 1
                continue
            pos = m.end()
            word, param, hexv, sym, bslnl, grp, text = m.groups()
            if grp == "{":
                self._flush_bytes(st)
                stack.append(st)
                st = st.copy()
                st.star = False
                group_start = True
                self.skip_chars = 0
                continue
            if grp == "}":
                self._flush_bytes(st)
                self._end_group(st)
                st = stack.pop() if stack else st
                group_start = False
                self.skip_chars = 0
                continue
            if text is not None:
                if st.skip:
                    group_start = False
                    continue
                if self.skip_chars:
                    k = min(self.skip_chars, len(text))
                    self.skip_chars -= k
                    text = text[k:]
                self._plain(st, text)
                group_start = False
                continue
            if hexv is not None:
                if self.skip_chars:
                    self.skip_chars -= 1
                else:
                    self._put_byte(st, int(hexv, 16))
                group_start = False
                continue
            if bslnl is not None:
                if not st.skip:
                    self._par(st)
                group_start = False
                continue
            if sym is not None:
                self.skip_chars = 0
                if sym == "*":
                    st.star = True
                    continue                    # group_start korunur: hedef sözcük bir sonraki
                if sym in _RTF_SIMPLE_SYM:
                    self._put(st, _RTF_SIMPLE_SYM[sym])
                group_start = False
                continue
            # kontrol sözcüğü
            w = word
            val = int(param) if param is not None else None
            if group_start:
                group_start = False
                self._destination(st, w, stack)
            if w == "bin" and val:
                pos += val                      # ikili veri atlanır
                continue
            self._word(st, w, val)
            if w != "u":
                self.skip_chars = 0
        # belge sonu: kapanmamış gruplar olabilir; kök bağlamdaki son paragraf yazılır
        root.ctx = self.main
        self._flush_par(root, force=False)
        self._finish_doc()

    def _plain(self, st: _RtfState, text: str) -> None:
        # 0x80+ ham baytlar (standart dışı) varsayılan kod sayfasında okunur
        if text.isascii():
            self._put(st, text)
            return
        buf: list[str] = []
        for ch in text:
            if ord(ch) < 0x80:
                if self.pend:
                    self._flush_bytes(st)
                buf.append(ch)
            else:
                if buf:
                    self._put(st, "".join(buf))
                    buf = []
                self._put_byte(st, ord(ch) & 0xFF)
        if buf:
            self._put(st, "".join(buf))

    def _destination(self, st: _RtfState, w: str, stack: list[_RtfState]) -> None:
        if w == "fonttbl":
            st.skip, st.dest = True, "fonttbl"
        elif w in ("footnote",):
            st.dest = "note"
            host = stack[-1].ctx if stack else self.main
            nc = _Ctx()
            nc.host = host
            st.ctx = nc
            st.own = True
        elif w == "shptxt":
            st.dest = "box"
            host = stack[-1].ctx if stack else self.main
            nc = _Ctx()
            nc.host = host
            st.ctx = nc
            st.own = True
        elif st.star:
            if w not in _RTF_STAR_KEEP:
                st.skip = True
        elif w in _RTF_SKIP:
            st.skip = True
        elif w == "upr":
            st.skip = True                      # ANSI karşılığı; \ud içindeki Unicode sürümü okunur

    def _end_group(self, st: _RtfState) -> None:
        nc = st.ctx
        if st.own and nc is not None and nc.host is not None:
            self._flush_bytes(st)
            raw = "".join(nc.cur)
            nc.cur = []
            if raw.strip():
                nc.paras.append(raw)
            paras = [p.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace") for p in nc.paras]
            host = nc.host
            host.pending.extend(p for p in paras if p.strip())

    def _par(self, st: _RtfState) -> None:
        if st.ctx is not None:
            self._flush_par(st, force=True)

    def _word(self, st: _RtfState, w: str, val: Optional[int]) -> None:
        if st.dest == "fonttbl":
            if w == "f" and val is not None:
                st.fontdef = val
            elif w == "fcharset" and val is not None:
                self.fonts[st.fontdef] = val
            return
        if w == "ansicpg" and val:
            self.default_cp = val
            return
        if w == "pc":
            self.default_cp = 437
            return
        if w == "pca":
            self.default_cp = 850
            return
        if w == "mac":
            self.default_cp = 10000
            return
        if w == "deff" and val is not None:
            self.deff = val
            if st.font == 0:
                st.font = val
            return
        if st.skip:
            return
        if w == "f" and val is not None:
            st.font = val
        elif w == "uc" and val is not None:
            st.uc = val
        elif w == "u" and val is not None:
            code = val + 65536 if val < 0 else val
            if code and not 0xF000 <= code <= 0xF0FF:      # Symbol yazı tipi özel alan karakterleri (madde imi) atılır
                self._put(st, chr(code))
            self.skip_chars = st.uc
        elif w == "par":
            self._par(st)
        elif w in _RTF_SYMBOLS:
            self._put(st, _RTF_SYMBOLS[w])
        elif w == "cell" or w == "nestcell":
            if st.ctx is self.main:
                self._flush_par(st, force=True)
                if w == "cell":
                    self.cells.append("\n".join(self.cell_paras))
                    self.cell_paras = []
        elif w in ("trowd", "intbl"):     # Word ilk satir disinda trowd komutunu satir SONUNDA yazar; intbl hucre paragrafidir
            if st.ctx is self.main and not self.in_row:
                self._flush_par(st, force=False)
                self._row_start()
        elif w == "row":
            if st.ctx is self.main and self.in_row:
                self._flush_par(st, force=False)
                if self.cell_paras:
                    self.cells.append("\n".join(self.cell_paras))
                    self.cell_paras = []
                self.rows.append(self.cells)
                self.cells = []
                self.in_row = False
                self.row_end_len = len(self.main.paras)

    def _finish_doc(self) -> None:
        if self.tbl_start is not None:
            if self.in_row:
                self.in_row = False
            self._close_table()
        self.sink.paras.extend(self.main.paras)
        self.main.paras = []


def _rtf_text(raw: bytes) -> str:
    start = raw[:1024].find(b"{\\rtf")
    if start < 0 or raw[:start].strip(b"\xef\xbb\xbf \t\r\n\x00"):
        raise ValueError("RTF imzası bulunamadı (dosya RTF değil ya da bozuk)")
    return raw[start:].decode("latin-1")


def read_rtf(path: Path, tumu: bool = False) -> LegacyDoc:
    raw = Path(path).read_bytes()
    text = _rtf_text(raw)
    rd = _RtfReader()
    rd.sink.tumu = tumu
    try:
        rd.parse(text)
    except RecursionError as exc:       # pragma: no cover — yığın ayrıştırıcıda özyineleme yok; güvenlik ağı
        raise ValueError("RTF dosyası okunamadı (bozuk olabilir)") from exc
    return _finish(rd.sink, FileType.RTF, "rtf")


# --------------------------------------------------------------------------- #
# DOC: (a) Word COM  (b) LibreOffice  (c) yerleşik ikili okuyucu
# --------------------------------------------------------------------------- #


class _RouteUnavailable(Exception):
    """Bu yol bu makinede yok (Word/LibreOffice kurulu değil, platform uygun değil)."""


def word_available() -> bool:
    """Windows'ta Microsoft Word kayıtlı mı (HKCR\\Word.Application) ve pywin32 var mı.
    Platform/kayıt defteri denetimi platform katmanında (src/plat/sistem.py, SIRA5P kuralı)."""
    if not word_com_kayitli():
        return False
    try:
        import pythoncom  # noqa: F401
        import win32com.client  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    return True


def find_soffice() -> Optional[str]:
    """LibreOffice ``soffice`` yolu (kurulu değilse None)."""
    for name in ("soffice", "soffice.exe", "libreoffice"):
        p = shutil.which(name)
        if p:
            return p
    for c in libreoffice_adaylari():         # platforma özgü yollar katmanda (src/plat/yollar.py)
        if c.is_file():
            return str(c)
    return None


_DUMMY_PW = "ekle-parola-yok"
_last_word_pid: Optional[int] = None      # son başlatılan Word sürecinin kimliği (test/tanı)


def _winword_pids() -> set[int]:
    """Çalışan WINWORD.EXE süreç kimlikleri (tasklist; yalnız zaman aşımında doğru süreci bulmak için)."""
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq WINWORD.EXE", "/FO", "CSV", "/NH"],
                             capture_output=True, text=True, timeout=10,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except Exception:  # noqa: BLE001
        return set()
    return {int(m.group(1)) for m in re.finditer(r'"WINWORD\.EXE","(\d+)"', out, re.IGNORECASE)}


def _word_open_save(app, src: Path, dst: Path, box: dict, fmt: int = 16) -> None:
    """Belgeyi salt okunur açar, geçici .docx'e kaydeder, kapatır. COM nesneleri bu işlev bitince serbest kalır
    (CoUninitialize'dan ÖNCE bırakılmaları için ayrı işlevde)."""
    doc = app.Documents.Open(
        str(src.resolve()), ConfirmConversions=False, ReadOnly=True, AddToRecentFiles=False,
        PasswordDocument=_DUMMY_PW, PasswordTemplate=_DUMMY_PW, Revert=False,
        WritePasswordDocument=_DUMMY_PW, WritePasswordTemplate=_DUMMY_PW,
        Visible=False, NoEncodingDialog=True)
    try:
        try:                                   # kesin süreç kimliği (belge penceresinden)
            import win32process

            box["pid"] = win32process.GetWindowThreadProcessId(doc.ActiveWindow.Hwnd)[1]
        except Exception:  # noqa: BLE001
            pass
        if fmt == 17:
            # Son 0 = wdExportDocumentContent: yorumlar ve silinen (izlenen) metin PDF'e basılmaz.
            doc.ExportAsFixedFormat(str(Path(dst).resolve()), 17, False, 0, 0, 1, 1, 0)
        else:
            doc.SaveAs2(FileName=str(dst), FileFormat=fmt)   # 16: wdFormatDocumentDefault (docx)
    finally:
        _belgeyi_kapat(app, doc, src)


def _belgeyi_kapat(app, doc, src: Path) -> None:
    """Açtığımız belgeyi kapatır. Word, PDF aldıktan sonra bazı belgelerde ``doc`` bağlantısını koparır
    (RPC_E_DISCONNECTED) ve belge açık kalır; o zaman açık belgeler listesinden tam yoluyla bulunup kapatılır.
    Yalnız kendi dosyamız kapatılır, kullanıcının belgelerine dokunulmaz."""
    try:
        doc.Close(SaveChanges=0)
        return
    except Exception:  # noqa: BLE001
        pass
    try:
        for i in range(app.Documents.Count, 0, -1):
            acik = app.Documents.Item(i)
            if os.path.normcase(acik.FullName) == os.path.normcase(str(src.resolve())):
                acik.Close(SaveChanges=0)
                return
    except Exception as exc:  # noqa: BLE001
        log.info("Word belgesi kapatılamadı: %s", type(exc).__name__)


def _convert_with_word(src: Path, out_dir: Path, timeout: float = WORD_TIMEOUT, pdf: bool = False) -> Path:
    """Word'ü AYRI, görünmez bir örnek olarak başlatır (kullanıcının açık Word'üne dokunmaz), dosyayı SALT OKUNUR açar
    (makro kapalı) ve geçici .docx'e kaydeder. Zaman aşımında Word süreci öldürülür."""
    if not word_available():
        raise _RouteUnavailable("Microsoft Word bulunamadı")
    dst = out_dir / (src.stem + ("_word.pdf" if pdf else "_word.docx"))
    box: dict = {}
    onceki = _winword_pids()

    def work() -> None:
        import gc

        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()
        app = None
        eski: dict = {}
        try:
            app = win32com.client.DispatchEx("Word.Application")
            yeni = _winword_pids() - onceki    # tam bir yeni süreç göründüyse o bizimdir (belge açılmadan zaman aşımı için)
            if len(yeni) == 1:
                box["pid"] = next(iter(yeni))
            app.Visible = False
            app.DisplayAlerts = 0              # wdAlertsNone
            try:
                app.AutomationSecurity = 3     # msoAutomationSecurityForceDisable: makro çalışmaz
            except Exception:  # noqa: BLE001
                pass
            if pdf:
                eski = _ayarlari_kapat(app, _WORD_AYARLARI)
            _word_open_save(app, src, dst, box, 17 if pdf else 16)
            box["ok"] = True
        except Exception as exc:  # noqa: BLE001
            # İstisna NESNESİ saklanmaz: __traceback__ çerçeveleri COM vekillerini (doc/app) CoUninitialize sonrasına
            # taşır, sonraki çöp toplamada "access violation" verir (12.11 tam paket faulthandler dökümü). Yalnız metin.
            box["err"] = f"{type(exc).__name__}: {exc}"
        finally:
            try:
                if app is not None:
                    _ayarlari_geri(app, eski)
                    app.Quit(SaveChanges=0)
            except Exception:  # noqa: BLE001
                pass
            app = None
            gc.collect()                       # COM nesneleri CoUninitialize'dan önce bırakılır
            try:
                pythoncom.CoUninitialize()
            except Exception:  # noqa: BLE001
                pass

    t = threading.Thread(target=work, name="ekle-word-doc", daemon=True)
    t.start()
    t.join(timeout)
    global _last_word_pid
    _last_word_pid = box.get("pid")
    if t.is_alive():
        pid = box.get("pid")
        if pid:
            try:
                subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, timeout=15,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except Exception:  # noqa: BLE001
                pass
        raise TimeoutError(f"Word {timeout:.0f} sn içinde yanıt vermedi")
    if "err" in box:
        raise RuntimeError(f"Word dosyayı açamadı: {box['err']}")
    if not dst.is_file():
        raise RuntimeError("Word dönüştürme çıktısı üretmedi")
    return dst


def _convert_with_soffice(src: Path, out_dir: Path, timeout: float = SOFFICE_TIMEOUT, fmt: str = "docx") -> Path:
    exe = find_soffice()
    if exe is None:
        raise _RouteUnavailable("LibreOffice bulunamadı")
    profile = out_dir / "lo_profile"
    cmd = [exe, f"-env:UserInstallation={profile.resolve().as_uri()}", "--headless", "--norestore", "--nolockcheck",
           "--convert-to", fmt, "--outdir", str(out_dir), str(src)]
    r = subprocess.run(cmd, capture_output=True, timeout=timeout,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    dst = out_dir / (src.stem + "." + fmt)
    if r.returncode != 0 or not dst.is_file():
        raise RuntimeError(f"LibreOffice dönüştüremedi (kod {r.returncode})")
    return dst


def _u16(b: bytes, o: int) -> int:
    return struct.unpack_from("<H", b, o)[0]


def _u32(b: bytes, o: int) -> int:
    return struct.unpack_from("<I", b, o)[0]


def _doc_stories(path: Path) -> tuple[str, list[str]]:
    """İkili .doc (Word 97-2003): (ana metin, [dipnot/sonnot/metin kutusu metinleri]). Yalnız olefile gerekir."""
    try:
        import olefile
    except ImportError as exc:  # pragma: no cover
        raise _RouteUnavailable("olefile yok") from exc
    if not olefile.isOleFile(str(path)):
        raise ValueError("OLE belge değil")
    with olefile.OleFileIO(str(path)) as ole:
        if not ole.exists("WordDocument"):
            raise ValueError("WordDocument akışı yok")
        wd = ole.openstream("WordDocument").read()
        if len(wd) < 0x200 or _u16(wd, 0) != 0xA5EC:
            raise ValueError("Word 97-2003 imzası yok")
        if _u16(wd, 2) < 0x00C1:
            raise ValueError("Word 97'den eski biçim")
        flags = _u16(wd, 0x0A)
        if flags & 0x0100:
            raise ValueError("parola korumalı")
        tname = "1Table" if flags & 0x0200 else "0Table"
        if not ole.exists(tname):
            raise ValueError("Tablo akışı yok")
        tbl = ole.openstream(tname).read()
    if len(wd) < 160:
        raise ValueError("FIB kısa")
    csw = _u16(wd, 32)
    pos = 34 + csw * 2
    cslw = _u16(wd, pos)
    lw = pos + 2
    ccp = {k: _u32(wd, lw + off) for k, off in (("text", 12), ("ftn", 16), ("hdd", 20), ("atn", 28), ("edn", 32),
                                                ("txbx", 36), ("hdrtxbx", 40))}
    blob = lw + cslw * 4 + 2
    if len(wd) < blob + 33 * 8 + 8:
        raise ValueError("FIB bozuk")
    fc_clx, lcb_clx = _u32(wd, blob + 33 * 8), _u32(wd, blob + 33 * 8 + 4)
    clx = tbl[fc_clx:fc_clx + lcb_clx]
    i, plc = 0, None
    while i < len(clx):
        kind = clx[i]
        if kind == 1:
            i += 3 + _u16(clx, i + 1)
        elif kind == 2:
            lcb = _u32(clx, i + 1)
            plc = clx[i + 5:i + 5 + lcb]
            break
        else:
            raise ValueError("CLX bozuk")
    if plc is None:
        raise ValueError("Parça tablosu yok")
    npc = (len(plc) - 4) // 12
    cps = [_u32(plc, 4 * k) for k in range(npc + 1)]
    pcd = plc[4 * (npc + 1):]
    chunks: list[str] = []
    for k in range(npc):
        fc = _u32(pcd, 8 * k + 2)
        count = cps[k + 1] - cps[k]
        if fc & 0x40000000:
            off = (fc & 0x3FFFFFFF) // 2
            chunks.append(wd[off:off + count].decode("cp1252", errors="replace"))
        else:
            off = fc & 0x3FFFFFFF
            chunks.append(wd[off:off + 2 * count].decode("utf-16-le", errors="replace"))
    full = "".join(chunks)
    a = ccp["text"]
    main = full[:a]
    story = [full[a:a + ccp["ftn"]]]
    a2 = a + ccp["ftn"] + ccp["hdd"] + ccp["atn"]
    story.append(full[a2:a2 + ccp["edn"]])
    a3 = a2 + ccp["edn"]
    story.append(full[a3:a3 + ccp["txbx"]])
    return main, story


_DOC_DROP = set("\x01\x02\x05\x08\x0e\x0f")


def _doc_text_to_blocks(text: str, sink: _TableSink) -> None:
    """Word metin akışı -> paragraflar (CR), hücre sonu (BEL; hemen ardından gelen ikincisi satır sonu),
    alanlar (0x13 kod, 0x14 sonuç, 0x15 bitiş: yalnız sonuç okunur). Satırın ilk hücresinden sonraki hücrelerde çok
    paragraflı metin ayrışabilir; ilk hücrede ayrışmaz (PAPX okunmadığı için). Delil tablosu için yeterlidir."""
    fields: list[bool] = []              # True = alanın sonuç bölümünde
    cur: list[str] = []
    rows: list[list[str]] = []
    cells: list[str] = []
    cell_paras: list[str] = []
    tbl_paras: list[str] = []
    in_table = False
    last_cell_end = False

    def end_table() -> None:
        nonlocal rows, cells, cell_paras, tbl_paras, in_table
        if cell_paras:
            cells.append("\n".join(cell_paras))
            cell_paras = []
        if cells:
            rows.append(cells)
            cells = []
        sink.table(rows, tbl_paras)
        rows, tbl_paras, in_table = [], [], False

    def paragraph_end() -> None:
        nonlocal cur, last_cell_end
        piece = "".join(cur)
        cur = []
        last_cell_end = False
        if in_table and (cells or cell_paras):         # satırın ortasında: hücre içi paragraf
            cell_paras.append(piece)
            tbl_paras.append(piece)
            return
        if in_table:                                  # satır bitmişti: tablo bitti
            end_table()
        sink.paras.append(piece)

    for ch in text:
        if ch == "\x13":
            fields.append(False)
        elif ch == "\x14":
            if fields:
                fields[-1] = True
        elif ch == "\x15":
            if fields:
                fields.pop()
        elif not all(fields):
            continue
        elif ch == "\x07":
            piece = "".join(cur)
            cur = []
            if not piece and not cell_paras and last_cell_end:      # satır sonu işareti
                rows.append(cells)
                cells = []
                last_cell_end = False
                continue
            in_table = True
            cell_paras.append(piece)
            tbl_paras.append(piece)
            cells.append("\n".join(cell_paras))
            cell_paras = []
            last_cell_end = True
        elif ch == "\r" or ch == "\x0c":
            paragraph_end()
        elif ch in _DOC_DROP or ch == "\x1f":
            continue
        elif ch == "\x0b":
            cur.append("\n")
        elif ch == "\x1e":
            cur.append("-")
        else:
            cur.append(ch)
    if "".join(cur).strip():
        paragraph_end()
    if in_table:
        end_table()


def _read_doc_builtin(path: Path, tumu: bool = False) -> LegacyDoc:
    main, stories = _doc_stories(path)
    sink = _TableSink()
    sink.tumu = tumu
    _doc_text_to_blocks(main, sink)
    for s in stories:
        if s.strip():
            sub = _TableSink()
            sub.tumu = tumu
            _doc_text_to_blocks(s, sub)
            sink.paras.extend(p for p in sub.paras if p.strip())
    return _finish(sink, FileType.DOC, "yerlesik")


def _read_converted_docx(docx_path: Path, route: str) -> LegacyDoc:
    from docx import Document

    pa = _pa()
    paras, has_table = pa._read_docx(docx_path)
    items = pa.docx_table_items(Document(str(docx_path))) if has_table else []
    if not any(p.strip() for p in paras) and not items:
        raise ValueError(EMPTY_MSG)
    return LegacyDoc(paras=paras, ftype=FileType.DOC, has_table=has_table, table_items=items,
                     docx_path=docx_path, route=route)


def _sniff(path: Path) -> str:
    """İçerik imzası: 'ole' | 'rtf' | 'zip-odt' | 'zip-docx' | 'zip' | 'other'."""
    with open(path, "rb") as f:
        head = f.read(2048)
    if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "ole"
    if head.lstrip(b"\xef\xbb\xbf \t\r\n\x00").startswith(b"{\\rtf"):
        return "rtf"
    if head.startswith(b"PK"):
        try:
            with zipfile.ZipFile(path) as z:
                names = set(z.namelist())
                if "word/document.xml" in names:
                    return "zip-docx"
                if "content.xml" in names:
                    return "zip-odt"
        except zipfile.BadZipFile:
            return "other"
        return "zip"
    return "other"


def _read_doc(path: Path, tmp: Path, routes: tuple[str, ...]) -> LegacyDoc:
    """OLE (ikili Word) dosyası: sırayla Word -> LibreOffice -> yerleşik okuyucu; hepsi olmazsa Türkçe uyarı."""
    reasons: list[str] = []
    for route in routes:
        try:
            if route == "word":
                return _read_converted_docx(_convert_with_word(path, tmp), "word")
            if route == "libreoffice":
                return _read_converted_docx(_convert_with_soffice(path, tmp), "libreoffice")
            if route == "yerlesik":
                return _read_doc_builtin(path)
        except _RouteUnavailable as exc:
            reasons.append(f"{route}: yok ({exc})")
        except ValueError as exc:
            if str(exc) == EMPTY_MSG:      # yol çalıştı ama metin yok: diğer yollar da boş döner
                raise
            reasons.append(f"{route}: {exc}")
        except Exception as exc:  # noqa: BLE001  (zaman aşımı, COM hatası, bozuk docx ...)
            reasons.append(f"{route}: {exc}")
            log.info(".doc okuma yolu %s başarısız: %s", route, exc)
    log.info(".doc okunamadı: %s", "; ".join(reasons))
    if any("parola" in r for r in reasons):
        raise ValueError("Bu .doc dosyası parola korumalı; parolasız .docx olarak kaydedip seçin.")
    raise ValueError(DOC_UNREADABLE_MSG)


def _unreadable(ext: str) -> ValueError:
    if ext == ".doc":
        return ValueError(DOC_UNREADABLE_MSG)
    return ValueError(f"Bu {ext} dosyası okunamadı (bozuk ya da farklı biçimde olabilir); "
                      f"{_WORD_DE} açıp .docx olarak kaydedin.")


# --------------------------------------------------------------------------- #
# Dışa açık giriş
# --------------------------------------------------------------------------- #


# Son okunan birkaç dilekçenin (paragraf, tür, tablo var mı) önbelleği: arayüz ``has_evidence_table`` ile aynı dosyayı
# defalarca sorar; ``.doc`` için her okuma Word'ü yeniden başlatır (yaklaşık 3 sn). Anahtar: yol + değişme zamanı + boyut.
_CACHE: dict[tuple, tuple[list[str], FileType, bool]] = {}
_CACHE_MAX = 4


def _cache_key(p: Path) -> Optional[tuple]:
    try:
        st = p.stat()
        return (str(p.resolve()), st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def read_cached(path: str | Path) -> tuple[list[str], FileType, bool]:
    """``read_petition`` sözleşmesi (paragraflar, tür, delil tablosu var mı); aynı dosya değişmedikçe yeniden okunmaz."""
    p = Path(path)
    key = _cache_key(p)
    hit = _CACHE.get(key) if key else None
    if hit is not None:
        return list(hit[0]), hit[1], hit[2]
    with open_legacy(p) as ld:
        return list(ld.paras), ld.ftype, ld.has_table


@contextmanager
def open_legacy(path: str | Path, routes: Optional[tuple[str, ...]] = None) -> Iterator[LegacyDoc]:
    """``.odt/.rtf/.doc`` dilekçeyi okur. ``.doc`` Word/LibreOffice ile geçici .docx'e çevrildiyse ``docx_path`` o geçici
    dosyadır ve bağlam bitince (müvekkil verisi diskte kalmasın diye) silinir. Okunamazsa ``ValueError`` (Türkçe).

    Uzantı yerine içerik imzasına bakılır (".doc" adlı RTF/docx/odt yaygındır); ``ftype`` uzantıya göre verilir."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext not in LEGACY_EXTS:
        raise ValueError(f"Desteklenmeyen dilekçe biçimi: {ext}")
    tmp = tempfile.TemporaryDirectory(prefix="ekle_eski_", ignore_cleanup_errors=True)
    try:
        try:
            kind = _sniff(p)
            if kind == "rtf":
                doc = read_rtf(p)
            elif kind == "zip-odt":
                doc = read_odt(p)
            elif kind == "zip-docx":
                doc = _read_converted_docx(p, "docx")
            elif kind == "ole":
                doc = _read_doc(p, Path(tmp.name), routes or ("word", "libreoffice", "yerlesik"))
            else:
                raise _unreadable(ext)
        except (OSError, zipfile.BadZipFile) as exc:
            raise ValueError(f"{ext} dilekçe açılamadı: {exc}") from exc
        doc.ftype = _EXT_TYPE[ext]
        key = _cache_key(p)
        if key is not None:
            if len(_CACHE) >= _CACHE_MAX:
                _CACHE.pop(next(iter(_CACHE)))
            _CACHE[key] = (list(doc.paras), doc.ftype, doc.has_table)
        yield doc
    finally:
        tmp.cleanup()


# --------------------------------------------------------------------------- #
# S27 (P3): dilekçeyi yerelde PDF'e dönüştürme (birleşik PDF'e dilekçe eklemek için)
# --------------------------------------------------------------------------- #

#: PDF'e dönüştürülebilen dilekçe uzantıları (Word/LibreOffice ile). ``.pdf`` zaten PDF'tir; ``.udf`` dönüştürülemez.
PDF_DONUSUM_EXTS = (".docx", ".doc", ".rtf", ".odt")
UDF_PDF_YOK_MSG = (f"UDF dilekçeden PDF üretilemiyor; dilekçeyi {_WORD_DE} açıp PDF olarak kaydederek ya da UYAP'ta "
                   "PDF'e dönüştürerek seçin.")
PDF_YOL_YOK_MSG = (
    "Dilekçeyi PDF'e çevirmek için ücretsiz LibreOffice gerekir; bu bilgisayarda bulunamadı." if plat.mac_mu() else
    "Dilekçeyi PDF'e çevirmek için bu bilgisayarda Microsoft Word ya da LibreOffice gerekir; ikisi de bulunamadı.")


def pdf_donusumu_durumu(path: str | Path) -> tuple[bool, str]:
    """Dilekçe PDF'e çevrilebilir mi? ``(uygun, neden)``; uygunsa ``neden`` boştur. Dosya okunmaz, yalnız uzantıya
    ve bu bilgisayardaki yollara (Word COM, LibreOffice) bakılır."""
    ext = Path(path).suffix.lower()
    if ext == ".pdf":
        return True, ""
    if ext == ".udf":
        return False, UDF_PDF_YOK_MSG
    if ext not in PDF_DONUSUM_EXTS:
        return False, f"{ext or 'Bu'} biçimindeki dilekçe PDF'e çevrilemez."
    if word_available() or find_soffice():
        return True, ""
    return False, PDF_YOL_YOK_MSG


def convert_to_pdf(path: str | Path, out_dir: str | Path,
                   routes: tuple[str, ...] = ("word", "libreoffice")) -> Path:
    """Dilekçeyi ``out_dir`` içinde PDF'e dönüştürür (%100 yerel): sırayla Word COM (``ExportAsFixedFormat``; ayrı,
    görünmez, salt okunur örnek) -> LibreOffice ``--convert-to pdf``. Giriş dosyası değişmez; dönüştürülen, tarih
    alanları sabitlenmiş geçici kopyasıdır. ``.pdf`` verilirse
    olduğu gibi döner. Hiçbir yol yoksa ya da dönüşüm başarısızsa Türkçe ``ValueError``."""
    p, out = Path(path), Path(out_dir)
    ext = p.suffix.lower()
    if ext == ".pdf":
        return p
    uygun, neden = pdf_donusumu_durumu(p)
    if not uygun:
        raise ValueError(neden)
    out.mkdir(parents=True, exist_ok=True)
    reasons: list[str] = []
    kaynak, kind = p, ""
    try:
        (out / "_kopya").mkdir(exist_ok=True)
        shutil.copyfile(p, out / "_kopya" / p.name)
        kaynak = out / "_kopya" / p.name
        kind = ek_turu(kaynak)
        if kind == "zip-docx":
            word_kopya.dis_baglantilari_ayikla(kaynak)     # uzak şablon vb. için ağa çıkılmasın
        word_kopya.alanlari_sabitle(kaynak, kind)
    except OSError as exc:
        log.info("Dilekçenin geçici kopyası hazırlanamadı: %s", type(exc).__name__)
    for route in routes:
        try:
            if route == "word":
                return _convert_with_word(kaynak, out, pdf=True)
            if route == "libreoffice":
                if kaynak != p and kind == "zip-docx":
                    word_kopya.silinenleri_at(kaynak)
                return _convert_with_soffice(kaynak, out, fmt="pdf")
        except _RouteUnavailable as exc:
            reasons.append(f"{route}: yok ({exc})")
        except Exception as exc:  # noqa: BLE001  (zaman aşımı, COM hatası ...)
            reasons.append(f"{route}: {type(exc).__name__}")
            log.info("Dilekçe PDF dönüşümü: %s yolu başarısız (%s)", route, type(exc).__name__)
    log.info("Dilekçe PDF'e çevrilemedi: %d yol denendi", len(reasons))
    raise ValueError(f"Dilekçe PDF'e çevrilemedi; {_WORD_DE} açıp PDF olarak kaydederek PDF dilekçe seçin.")


# --------------------------------------------------------------------------- #
# Ek belge (müvekkil klasörü): tür tanıma, görünümü koruyan PDF, düz metin yedeği
# --------------------------------------------------------------------------- #

EK_PAROLA_MSG = "Bu dosya parola korumalı; parolasız bir kopyasını klasöre koyun."
EK_OKUNAMADI_MSG = f"Dosya okunamadı (bozuk ya da tanınmayan biçim); {_WORD_DE} açıp .docx ya da PDF olarak kaydedin."
_TUR_UZANTISI = {"ole": ".doc", "rtf": ".rtf", "zip-odt": ".odt", "zip-docx": ".docx"}
_EN_COK_ZAMAN_ASIMI = 2      # peş peşe bu kadar zaman aşımında o yol tarama boyunca bırakılır
_EN_COK_HATA = 5             # peş peşe bu kadar hatada Word bırakılır (her dosyada yeniden başlatıp beklenmesin)
_DIS_ALAN = re.compile(rb'INCLUDE(?:PICTURE|TEXT)[^\r\n]{0,60}?(?:https?:|ftp:|file:|"\s*\\\\)', re.IGNORECASE)
_DIS_ODT = re.compile(rb"<draw:(?:image|object|object-ole)\b[^>]*xlink:href=\"(?:https?:|ftp:|file:|//|\\\\)")
_DIS_REL = re.compile(rb"<Relationship\b[^>]*>")
_DIS_DIS = re.compile(rb"TargetMode\s*=\s*[\"']External[\"']")
_DIS_REL_TURU = re.compile(rb"relationships/(?:image|oleObject|attachedTemplate|frame|subDocument|aFChunk|"
                           rb"mailMergeSource|mailMergeHeaderSource)[\"']")


def ek_turu(path: str | Path) -> str:
    """İçerik imzasına göre: 'ole' | 'rtf' | 'zip-odt' | 'zip-docx' | 'html' | 'mhtml' | 'other'."""
    p = Path(path)
    kind = _sniff(p)
    if kind in _TUR_UZANTISI:
        return kind
    with open(p, "rb") as f:
        bas = f.read(4096).lstrip(b"\xef\xbb\xbf\xff\xfe \t\r\n").replace(b"\x00", b"").lower()
    if bas.startswith(b"mime-version:"):
        return "mhtml"
    if bas.startswith((b"<!doctype html", b"<html")) or (bas.startswith(b"<") and b"<html" in bas):
        return "html"
    return "other"


def parola_korumali(path: str | Path, kind: str) -> bool:
    """Word'ü hiç başlatmadan parola denetimi (ikili .doc bayrağı, şifreli paket, ODT şifreleme bildirimi)."""
    try:
        if kind == "ole":
            import olefile

            with olefile.OleFileIO(str(path)) as ole:
                if ole.exists("EncryptedPackage"):
                    return True
                if ole.exists("WordDocument"):
                    bas = ole.openstream("WordDocument").read(12)
                    return len(bas) == 12 and _u16(bas, 0) == 0xA5EC and bool(_u16(bas, 10) & 0x0100)
        elif kind == "zip-odt":
            with zipfile.ZipFile(path) as z:
                return ("META-INF/manifest.xml" in z.namelist()
                        and b"encryption-data" in z.read("META-INF/manifest.xml"))
    except Exception:  # noqa: BLE001 - bozuk dosya: dönüşüm yolu kendi hatasını verir
        return False
    return False


def dis_baglanti_var(path: str | Path, kind: str) -> bool:
    """Açılınca/çizilince dışarıdan (ağ, paylaşım) içerik çekebilecek bağlantı var mı? (köprüler sayılmaz)"""
    try:
        if kind in ("ole", "rtf"):
            return bool(_DIS_ALAN.search(Path(path).read_bytes().replace(b"\x00", b"")))
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                if info.file_size > _MAX_XML:
                    continue
                ad = info.filename
                if kind == "zip-odt" and ad in ("content.xml", "styles.xml") and _DIS_ODT.search(z.read(ad)):
                    return True
                if kind == "zip-docx" and ad.endswith(".rels"):
                    for rel in _DIS_REL.findall(z.read(ad)):
                        if _DIS_DIS.search(rel) and _DIS_REL_TURU.search(rel):
                            return True
            if kind == "zip-docx" and word_kopya.dis_alan_var(z):
                return True
    except Exception:  # noqa: BLE001
        return kind == "zip-docx"      # incelenemeyen docx Word'e verilmez
    return False


def _html_metni(ham: bytes) -> str:
    m = re.search(rb"charset=[\"']?([A-Za-z0-9_-]+)", ham[:4096])
    adaylar = ([m.group(1).decode("ascii")] if m else []) + ["utf-8", "cp1254"]
    if ham.startswith((b"\xff\xfe", b"\xfe\xff")):
        adaylar.insert(0, "utf-16")
    metin = None
    for kod in adaylar:
        try:
            metin = ham.decode(kod)
            break
        except (UnicodeError, LookupError):
            continue
    if metin is None:
        metin = ham.decode("cp1254", errors="replace")
    metin = re.sub(r"(?s)<!--.*?-->", " ", metin)
    metin = re.sub(r"(?is)<(head|script|style|xml)\b.*?</\1>", " ", metin)
    metin = re.sub(r"(?i)</t[dh]>", " | ", metin)
    metin = re.sub(r"[\r\n]+", " ", metin)
    metin = re.sub(r"(?i)<br\s*/?>|</(?:p|div|tr|li|h[1-6])>", "\n", metin)
    metin = html.unescape(re.sub(r"(?s)<[^>]+>", "", metin))
    return "\n".join(re.sub(r"[ \t\xa0]+", " ", x).strip(" |") for x in metin.split("\n")).strip()


def duz_metin(path: str | Path, kind: str) -> str:
    """Yerleşik okuyucuyla belgenin bütün metni (tablolar dahil). Okunamazsa / metin yoksa ``ValueError``."""
    p = Path(path)
    try:
        if kind == "rtf":
            paras = read_rtf(p, tumu=True).paras
        elif kind == "zip-odt":
            paras = read_odt(p, tumu=True).paras
        elif kind == "ole":
            paras = _read_doc_builtin(p, tumu=True).paras
        elif kind == "zip-docx":
            paras = _pa()._read_docx(p)[0]
        elif kind == "html":
            paras = [_html_metni(p.read_bytes())]
        elif kind == "mhtml":
            msg = email.message_from_bytes(p.read_bytes(), policy=email.policy.default)
            govde = next((x for x in msg.walk() if x.get_content_type() == "text/html"), None)
            paras = [_html_metni(govde.get_payload(decode=True))] if govde is not None else []
        else:
            raise ValueError(EK_OKUNAMADI_MSG)
    except ValueError as exc:
        if "parola" in str(exc):
            raise ValueError(EK_PAROLA_MSG) from None
        raise ValueError(EK_OKUNAMADI_MSG) from None
    except Exception as exc:  # noqa: BLE001 - bozuk dosya
        log.info("Düz metin okunamadı: %s", type(exc).__name__)
        raise ValueError(EK_OKUNAMADI_MSG) from None
    metin = "\n".join(paras)
    if not metin.strip():
        raise ValueError(EK_OKUNAMADI_MSG)
    return metin


def _sureci_kapat(pid: Optional[int]) -> None:
    if not pid:
        return
    try:
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, timeout=15,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:  # noqa: BLE001
        pass


class _Is:
    def __init__(self, src: Path, dst: Path) -> None:
        self.src, self.dst = src, dst
        self.bitti = threading.Event()
        self.kutu: dict = {}


#: Tarama süresince kapatılıp eski değerine döndürülen Word ayarları (bağlantı/alan güncellemesi, ağa çıkış,
#: gizli metnin basılması).
_WORD_AYARLARI = ("UpdateLinksAtOpen", "UpdateLinksAtPrint", "UpdateFieldsAtPrint", "PrintHiddenText")


def _ayarlari_kapat(app, adlar: tuple[str, ...]) -> dict:
    """Ayarları False yapar; eski değerleri döndürür (``_ayarlari_geri`` ile yüklenir)."""
    eski: dict = {}
    for ad in adlar:
        try:
            eski[ad] = getattr(app.Options, ad)
            setattr(app.Options, ad, False)
        except Exception:  # noqa: BLE001
            pass
    return eski


def _ayarlari_geri(app, eski: dict) -> None:
    for ad, deger in eski.items():
        try:
            setattr(app.Options, ad, deger)
        except Exception:  # noqa: BLE001
            pass


def _word_baslat(kutu: dict):
    """Ayrı, görünmez, makrosuz yeni Word örneği (çağıran iş parçacığında ``CoInitialize`` yapılmış olmalı)."""
    import win32com.client

    onceki = _winword_pids()
    app = win32com.client.DispatchEx("Word.Application")
    yeni = _winword_pids() - onceki
    if len(yeni) == 1:
        kutu["pid"] = next(iter(yeni))
    app.Visible = False
    app.DisplayAlerts = 0              # wdAlertsNone
    try:
        app.AutomationSecurity = 3     # msoAutomationSecurityForceDisable
    except Exception:  # noqa: BLE001
        pass
    return app, _ayarlari_kapat(app, _WORD_AYARLARI)


def _word_birak(app, eski: dict) -> None:
    """Ayarları geri yükler ve KENDİ örneğimizi kapatır. Kullanıcı bu sırada bir belgeyi bu örnekte açtıysa
    (Windows bunu yapabilir) kapatılmaz; pencere görünür yapılıp kullanıcıya bırakılır."""
    _ayarlari_geri(app, eski)
    try:
        if app.Documents.Count > 0:
            app.DisplayAlerts = -1
            app.Visible = True
            return
    except Exception:  # noqa: BLE001
        pass
    try:
        app.Quit(SaveChanges=0)
    except Exception:  # noqa: BLE001
        pass


def _word_isci(kuyruk: "queue.Queue[Optional[_Is]]") -> None:
    """Word'ün yaşadığı iş parçacığı: COM vekilleri yalnız burada oluşur ve CoUninitialize'dan önce bırakılır.
    Her dönüşüm hatasında örnek kapatılır; sonraki dosya yeni örnekle açılır."""
    import gc

    import pythoncom

    pythoncom.CoInitialize()
    app, eski, pid = None, {}, None
    try:
        while True:
            gorev = kuyruk.get()
            if gorev is None:
                break
            kutu = gorev.kutu
            try:
                if app is None:
                    kutu["baslatiliyor"] = True
                    app, eski = _word_baslat(kutu)
                    pid = kutu.get("pid")
                    kutu["baslatiliyor"] = False
                else:
                    kutu["pid"] = pid
                _word_open_save(app, gorev.src, gorev.dst, kutu, 17)
                pid = kutu.get("pid") or pid
            except Exception as exc:  # noqa: BLE001
                # İstisna NESNESİ saklanmaz (bkz. _convert_with_word): yalnız metin.
                kutu["err"] = f"{type(exc).__name__}: {exc}"
                if app is not None:
                    _word_birak(app, eski)
                    app = None
                    gc.collect()
            finally:
                gorev.bitti.set()
    finally:
        if app is not None:
            _word_birak(app, eski)
        app = None
        gc.collect()
        try:
            pythoncom.CoUninitialize()
        except Exception:  # noqa: BLE001
            pass


class _DonusumOturumu:
    """Bir klasör taraması: tek Word örneği, tek geçici klasör (LibreOffice profili de yeniden kullanılır)."""

    def __init__(self) -> None:
        self._tmp: Optional[tempfile.TemporaryDirectory] = None
        self._sayac = 0
        self._is: Optional[threading.Thread] = None
        self._kuyruk: Optional[queue.Queue] = None
        self._pid: Optional[int] = None
        self._word_kapali = False
        self._soffice_kapali = False
        self._word_asim = self._word_hata = self._soffice_asim = 0

    def klasor(self) -> Path:
        if self._tmp is None:
            self._tmp = tempfile.TemporaryDirectory(prefix="ekle_ek_", ignore_cleanup_errors=True)
        return Path(self._tmp.name)

    def yeni_ad(self) -> str:
        self._sayac += 1
        return f"kaynak{self._sayac}"

    def word_pdf(self, src: Path, dst: Path, timeout: float) -> bool:
        if self._word_kapali or not word_available():
            return False
        if self._is is None:
            self._kuyruk = queue.Queue()
            self._is = threading.Thread(target=_word_isci, args=(self._kuyruk,), name="ekle-word-ek", daemon=True)
            self._is.start()
        gorev = _Is(src, dst)
        self._kuyruk.put(gorev)
        bitti = gorev.bitti.wait(timeout)
        global _last_word_pid
        self._pid = _last_word_pid = gorev.kutu.get("pid")
        if not bitti:
            log.warning("Word %d sn içinde yanıt vermedi", int(timeout))
            self._word_asim += 1
            if self._pid is None or self._word_asim >= _EN_COK_ZAMAN_ASIMI:
                self._word_kapali = True      # süreci bilinmiyorsa yenisi başlatılıp biriktirilmez
            _sureci_kapat(self._pid)
            self._kuyruk.put(None)            # takılan iş parçacığı dönünce çıkar; yenisi ayrı başlar
            self._is = self._kuyruk = self._pid = None
            return False
        self._word_asim = 0
        if "err" in gorev.kutu or not dst.is_file():
            log.info("Word dönüşümü başarısız: %s", gorev.kutu.get("err", "çıktı yok"))
            self._word_hata += 1
            if gorev.kutu.get("baslatiliyor") or self._word_hata >= _EN_COK_HATA:
                self._word_kapali = True      # Word başlatılamıyor / peş peşe hata
            return False
        self._word_hata = 0
        return True

    def soffice_pdf(self, src: Path, dst: Path) -> bool:
        if self._soffice_kapali:
            return False
        try:
            _convert_with_soffice(src, dst.parent, fmt="pdf")
        except _RouteUnavailable:
            self._soffice_kapali = True
            return False
        except subprocess.TimeoutExpired:
            self._soffice_asim += 1
            self._soffice_kapali = self._soffice_asim >= _EN_COK_ZAMAN_ASIMI
            return False
        except Exception as exc:  # noqa: BLE001
            log.info("LibreOffice dönüşümü başarısız: %s", type(exc).__name__)
            return False
        self._soffice_asim = 0
        return dst.is_file()

    def kapat(self) -> None:
        if self._is is not None:
            self._kuyruk.put(None)
            self._is.join(30)
            if self._is.is_alive():
                _sureci_kapat(self._pid)
            self._is = self._kuyruk = self._pid = None
        if self._tmp is not None:
            self._tmp.cleanup()
            self._tmp = None


_yerel = threading.local()


@contextmanager
def word_oturumu() -> Iterator[_DonusumOturumu]:
    """İçinde yapılan bütün ek dönüşümleri aynı Word örneğini kullanır; çıkışta (hata/iptal dahil) kapatılır.
    Word ancak ilk dönüşümde başlatılır; iç içe kullanımda dıştaki oturum geçerlidir."""
    mevcut = getattr(_yerel, "oturum", None)
    if mevcut is not None:
        yield mevcut
        return
    oturum = _yerel.oturum = _DonusumOturumu()
    try:
        yield oturum
    finally:
        _yerel.oturum = None
        oturum.kapat()


def gorunum_pdf(path: str | Path, kind: str, hedef: Path) -> bool:
    """Sayfa düzeni korunmuş PDF'i ``hedef``'e yazar (Word -> LibreOffice). Yapılamazsa False.

    Word dosyanın kendisini değil, içerik imzasına uygun uzantılı geçici kopyasını açar (yanlış uzantı, Türkçe/uzun
    ad sorun olmaz; müvekkil klasöründe kilit dosyası oluşmaz). Kopyada tarih vb. alanlar sabitlenir; docx'te şablon
    ve gömülü kopyası olan resim bağlantıları ayıklanır."""
    if kind not in _TUR_UZANTISI:
        return False                                  # HTML vb.: Word açarken ağa çıkabilir
    if kind != "zip-docx" and dis_baglanti_var(path, kind):
        return False
    with word_oturumu() as oturum:
        kaynak = oturum.klasor() / (oturum.yeni_ad() + _TUR_UZANTISI[kind])
        ara = kaynak.with_suffix(".pdf")
        try:
            shutil.copyfile(path, kaynak)             # salt okunur özniteliği taşınmaz
            if kind == "zip-docx":
                word_kopya.dis_baglantilari_ayikla(kaynak)
                if dis_baglanti_var(kaynak, kind):    # ayıklanamayan bağlantı: düz metin
                    return False
            word_kopya.alanlari_sabitle(kaynak, kind)
            ok = oturum.word_pdf(kaynak, ara, WORD_TIMEOUT)
            if not ok:
                if kind == "zip-docx":
                    word_kopya.silinenleri_at(kaynak)
                ok = oturum.soffice_pdf(kaynak, ara)
            if ok:
                hedef.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(ara), str(hedef))
            return ok
        finally:
            for f in (kaynak, ara):
                try:
                    f.unlink(missing_ok=True)
                except OSError:
                    pass
