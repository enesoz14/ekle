"""Word'ün açacağı GEÇİCİ kopya üzerinde düzeltmeler; özgün dosyaya hiç dokunulmaz.

    * ``alanlari_sabitle``: tarih / dosya adı / kullanıcı alanları kilitlenir (yoksa Word açarken bugünün tarihini yazar
      ve delil belgesi değişmiş olur). docx, rtf ve odt; ikili .doc için yol yoktur.
    * ``dis_baglantilari_ayikla``: docx'teki ofis şablonu bağlantısı ve gömülü kopyası olan resim bağlantıları kaldırılır.
    * ``silinenleri_at``: LibreOffice yolu için izlenen silmeler ve yorum işaretleri kaldırılır.
    * ``yorum_veya_izleme_var``: çıktıya girmeyecek yorum / izlenen değişiklik var mı (kullanıcıya bildirmek için).

Yeniden yazılamayan dosya olduğu gibi bırakılır. Ağ erişimi yoktur.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import zipfile
from pathlib import Path
from typing import Callable

from lxml import etree

log = logging.getLogger(__name__)

_MAX_XML = 200 * 1024 * 1024           # tek XML parçası (zip bombası koruması)
_MAX_TOPLAM = 1024 * 1024 * 1024       # yeniden yazılacak arşivin açılmış toplamı

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
#: Açıldığında değeri değişen alanlar (PAGE, NUMPAGES, TOC gibi sayfa düzeni alanları bilerek yok).
_SABIT_ALANLAR = frozenset((
    "DATE", "TIME", "PRINTDATE", "SAVEDATE", "CREATEDATE", "EDITTIME", "FILENAME", "TEMPLATE", "AUTHOR",
    "LASTSAVEDBY", "USERNAME", "USERINITIALS", "USERADDRESS", "INFO", "TITLE", "SUBJECT", "KEYWORDS", "COMMENTS",
    "DOCPROPERTY", "DOCVARIABLE"))
_GOVDE = re.compile(r"word/(document|header\d*|footer\d*|footnotes|endnotes)\.xml$")
_DIS_ALAN_TURU = frozenset(("INCLUDEPICTURE", "INCLUDETEXT", "IMPORT", "LINK", "DDE", "DDEAUTO"))
_AG_HEDEFI = re.compile(r"(?i)https?:|ftp:|file:|\"\s*\\\\|\s\\\\\\\\")
_IZ = re.compile(rb"<w:(?:ins|del|moveFrom|moveTo)[ />]")
_YORUM = re.compile(rb"<w:comment[ >]")


def _xml(ham: bytes):
    return etree.fromstring(ham, etree.XMLParser(resolve_entities=False, no_network=True))


def _yaz(kok) -> bytes:
    return etree.tostring(kok, xml_declaration=True, encoding="UTF-8", standalone=True)


def _oku(z: zipfile.ZipFile, ad: str) -> bytes:
    if z.getinfo(ad).file_size > _MAX_XML:
        raise ValueError("XML parçası çok büyük")
    return z.read(ad)


def _zip_degistir(yol: Path, uret: Callable[[zipfile.ZipFile], dict]) -> None:
    """``uret(z)`` -> {parça adı: yeni içerik}; boş değilse arşiv yeniden yazılır. Hata olursa dosya aynen kalır."""
    yeni = yol.with_name(yol.name + ".yeni")
    try:
        with zipfile.ZipFile(yol) as z:
            degisen = uret(z)
            if not degisen:
                return
            if sum(i.file_size for i in z.infolist()) > _MAX_TOPLAM:
                return
            with zipfile.ZipFile(yeni, "w", zipfile.ZIP_DEFLATED) as hedef:
                for bilgi in z.infolist():
                    if bilgi.filename in degisen:
                        hedef.writestr(bilgi.filename, degisen[bilgi.filename])
                    else:
                        with z.open(bilgi) as kaynak, hedef.open(bilgi.filename, "w") as cikis:
                            shutil.copyfileobj(kaynak, cikis)
        os.replace(yeni, yol)
    except Exception as exc:  # noqa: BLE001 - düzeltilemezse düz kopya kullanılır
        log.info("Geçici Word kopyası düzenlenemedi: %s", type(exc).__name__)
    finally:
        try:
            yeni.unlink(missing_ok=True)
        except OSError:
            pass


def _alanlar(kok):
    """Belgedeki alanlar: (öznitelik yazılacak öğe, komut metni). Komut birkaç parçaya bölünmüş olabilir."""
    yigin: list[list] = []          # [başlangıç öğesi, parçalar, komut bitti mi]
    for el in kok.iter(_W + "fldChar", _W + "instrText", _W + "fldSimple"):
        if el.tag == _W + "fldSimple":
            yield el, el.get(_W + "instr") or ""
        elif el.tag == _W + "instrText":
            if yigin and not yigin[-1][2]:
                yigin[-1][1].append(el.text or "")
        else:
            tur = el.get(_W + "fldCharType")
            if tur == "begin":
                yigin.append([el, [], False])
            elif tur == "separate" and yigin:
                yigin[-1][2] = True
            elif tur == "end" and yigin:
                bas, parcalar, _ = yigin.pop()
                yield bas, "".join(parcalar)


def _komut(metin: str) -> str:
    m = re.match(r"\s*([A-Za-z]+)", metin)
    return m.group(1).upper() if m else ""


def dis_alan_var(z: zipfile.ZipFile) -> bool:
    """docx içinde ağdan içerik çeken alan (INCLUDEPICTURE "http://…" vb.) var mı?"""
    for ad in z.namelist():
        if _GOVDE.match(ad):
            for _, komut in _alanlar(_xml(_oku(z, ad))):
                if _komut(komut) in _DIS_ALAN_TURU and _AG_HEDEFI.search(komut):
                    return True
    return False


def _docx_sabitle(z: zipfile.ZipFile) -> dict:
    degisen = {}
    for ad in z.namelist():
        if not _GOVDE.match(ad):
            continue
        kok = _xml(_oku(z, ad))
        sabitlenen = [el for el, komut in _alanlar(kok) if _komut(komut) in _SABIT_ALANLAR]
        for el in sabitlenen:
            el.set(_W + "fldLock", "1")
        if sabitlenen:
            degisen[ad] = _yaz(kok)
    return degisen


def _rtf_sabitle(yol: Path) -> None:
    ham = yol.read_bytes()
    ekle: list[int] = []
    for m in re.finditer(rb"\\field(?![a-z])", ham):
        komut_basi = ham.find(b"\\fldinst", m.end(), m.end() + 200)
        if komut_basi < 0 or b"\\fldlock" in ham[m.end():komut_basi]:
            continue
        parca = ham[komut_basi + 8:komut_basi + 600].split(b"\\fldrslt")[0]
        duz = re.sub(rb"\\[a-z]+-?\d* ?|\\\*|[{}\r\n]", b"", parca).decode("latin-1")
        if _komut(duz) in _SABIT_ALANLAR:
            ekle.append(m.end())
    for konum in reversed(ekle):
        ham = ham[:konum] + b"\\fldlock" + ham[konum:]
    if ekle:
        yol.write_bytes(ham)


def _odt_sabitle(z: zipfile.ZipFile) -> dict:
    degisen = {}
    etiket = re.compile(rb"<text:(?:date|time|file-name|author-name|author-initials)(?=[ />])[^>]*?(?=/?>)")

    def sabit(m):
        t = re.sub(rb"\s+text:fixed=(\"[^\"]*\"|'[^']*')", b"", m.group())
        return t + b' text:fixed="true"'

    for ad in ("content.xml", "styles.xml"):
        if ad in z.namelist():
            ham = _oku(z, ad)
            yeni = etiket.sub(sabit, ham)
            if yeni != ham:
                degisen[ad] = yeni
    return degisen


def alanlari_sabitle(yol: Path, kind: str) -> None:
    if kind == "zip-docx":
        _zip_degistir(yol, _docx_sabitle)
    elif kind == "zip-odt":
        _zip_degistir(yol, _odt_sabitle)
    elif kind == "rtf":
        try:
            _rtf_sabitle(yol)
        except Exception as exc:  # noqa: BLE001
            log.info("RTF alanları sabitlenemedi: %s", type(exc).__name__)


def _kaynak_parca(rels_adi: str) -> str:
    klasor, _, ad = rels_adi.rpartition("_rels/")
    return klasor + ad[:-len(".rels")]


def _ayikla(z: zipfile.ZipFile) -> dict:
    degisen = {}
    adlar = set(z.namelist())
    for rels_adi in z.namelist():
        if not rels_adi.endswith(".rels"):
            continue
        rels = _xml(_oku(z, rels_adi))
        dis = [r for r in rels if r.get("TargetMode") == "External"]
        parca = _kaynak_parca(rels_adi)
        if not dis or parca not in adlar:
            continue
        kok = _xml(_oku(z, parca))
        kaldirildi = False
        for rel in dis:
            tur, kimlik = (rel.get("Type") or "").rsplit("/", 1)[-1], rel.get("Id")
            kullanan = [el for el in kok.iter(tag=etree.Element) if kimlik in el.attrib.values()]
            if tur in ("attachedTemplate", "mailMergeSource", "mailMergeHeaderSource"):
                sil = "attachedTemplate" if tur == "attachedTemplate" else "mailMerge"
                for el in list(kok.iter(_W + sil)):
                    el.getparent().remove(el)
            elif tur == "image":
                # Yalnız gömülü kopyası olan bağlantı (a:blip r:link+r:embed, v:imagedata r:href+r:id) kaldırılabilir.
                ciftler = []
                for el in kullanan:
                    if el.get(_R + "link") == kimlik and el.get(_R + "embed") not in (None, kimlik):
                        ciftler.append((el, _R + "link"))
                    elif el.get(_R + "href") == kimlik and el.get(_R + "id") not in (None, kimlik):
                        ciftler.append((el, _R + "href"))
                    else:
                        break
                else:
                    for el, ozellik in ciftler:
                        del el.attrib[ozellik]
                    rels.remove(rel)
                    kaldirildi = True
                continue
            else:
                continue
            rels.remove(rel)
            kaldirildi = True
        if kaldirildi:
            degisen[rels_adi], degisen[parca] = _yaz(rels), _yaz(kok)
    return degisen


def dis_baglantilari_ayikla(yol: Path) -> None:
    _zip_degistir(yol, _ayikla)


def _silinenler(z: zipfile.ZipFile) -> dict:
    degisen = {}
    for ad in z.namelist():
        if not _GOVDE.match(ad):
            continue
        ham = _oku(z, ad)
        if not (_IZ.search(ham) or b"<w:comment" in ham):
            continue
        kok = _xml(ham)
        for el in list(kok.iter(_W + "del", _W + "moveFrom", _W + "commentRangeStart", _W + "commentRangeEnd",
                                _W + "commentReference")):
            ust = el.getparent()
            if ust is None:
                continue
            if ust.tag == _W + "trPr":            # silinmiş tablo satırı
                satir = ust.getparent()
                if satir is not None and satir.getparent() is not None:
                    satir.getparent().remove(satir)
            else:
                ust.remove(el)
        degisen[ad] = _yaz(kok)
    return degisen


def eklenenleri_yerlestir(govde) -> None:
    """İzlenen eklemeleri (w:ins / w:moveTo) olağan metne çevirir (bellekteki ağaçta). python-docx bu metni atlar;
    yoksa düz metin çıktısında eklenen sözler eksik kalırdı."""
    for el in list(govde.iter(_W + "ins", _W + "moveTo")):
        ust = el.getparent()
        if ust is None or ust.tag in (_W + "rPr", _W + "trPr"):       # paragraf/satır işareti: metin taşımaz
            continue
        konum = ust.index(el)
        for i, cocuk in enumerate(list(el)):
            ust.insert(konum + i, cocuk)
        ust.remove(el)


def silinenleri_at(yol: Path) -> None:
    _zip_degistir(yol, _silinenler)


def yorum_veya_izleme_var(path: str | Path) -> bool:
    """docx'te yorum ya da izlenen değişiklik var mı? (docx değilse / okunamazsa False)"""
    try:
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                if info.file_size > _MAX_XML:
                    continue
                if info.filename == "word/comments.xml" and _YORUM.search(z.read(info)):
                    return True
                if _GOVDE.match(info.filename) and _IZ.search(z.read(info)):
                    return True
    except Exception:  # noqa: BLE001
        return False
    return False
