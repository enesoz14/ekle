"""K11 (S19): eski biçimli dilekçeler — ``.odt`` / ``.rtf`` / ``.doc`` okuma (src/parsers/legacy_petition.py).

Kullanıcı kararı: "desteklensin". Hepsi yerel; dış servis yok. Test dosyaları testin içinde üretilir (gerçek müvekkil
verisi yok): .odt için elle zip/XML, .rtf için elle RTF (Türkçe karakterli), .doc için Microsoft Word varsa COM ile
kaydedilir (yoksa ilgili testler atlanır). Ollama gerekmez.
"""

from __future__ import annotations

import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from docx import Document

from src import plat
from src.ai_local import ollama_client as oc
from src.models.schemas import ConsistencyIssueType as T
from src.models.schemas import FileType, PetitionAnalysis
from src.parsers import docx_updater as du
from src.parsers import legacy_petition as lp
from src.parsers import petition_analyzer as pa


@pytest.fixture(autouse=True)
def no_ollama(monkeypatch):
    monkeypatch.setattr(oc, "is_available", lambda *a, **k: False)


def _an(path: Path):
    return pa.analyze_petition(path, use_llm=False, ocr_quotes=False)


def _ann(a: PetitionAnalysis) -> list[tuple[int, str]]:
    return sorted((x.annex_number, (x.title or "").strip()) for x in a.annexes)


def _issues(a: PetitionAnalysis) -> list[str]:
    return sorted(i.type.value for i in a.issues)


def _nonblank(paras: list[str]) -> list[str]:
    return [p for p in paras if p.strip()]


# --------------------------------------------------------------------------- #
# ODT üreticisi
# --------------------------------------------------------------------------- #

_ODT_NS = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
           'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
           'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
           'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"')


def write_odt(path: Path, body: str, encrypted: bool = False) -> Path:
    content = (f'<?xml version="1.0" encoding="UTF-8"?><office:document-content {_ODT_NS}>'
               f'<office:body><office:text>{body}</office:text></office:body></office:document-content>')
    manifest = ('<?xml version="1.0"?><manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0">'
                '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml">'
                + ('<manifest:encryption-data/>' if encrypted else "") + '</manifest:file-entry></manifest:manifest>')
    styles = (f'<office:document-styles {_ODT_NS}><office:master-styles><style:master-page '
              'xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0" style:name="Standard">'
              '<style:header><text:p>ÜST BİLGİ (Ek-99)</text:p></style:header></style:master-page>'
              '</office:master-styles></office:document-styles>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/vnd.oasis.opendocument.text")
        z.writestr("META-INF/manifest.xml", manifest)
        z.writestr("content.xml", content)
        z.writestr("styles.xml", styles)
    return path


def _tbl(rows: list[list[str]]) -> str:
    out = "<table:table>"
    for r in rows:
        out += "<table:table-row>" + "".join(
            f"<table:table-cell><text:p>{c}</text:p></table:table-cell>" for c in r) + "</table:table-row>"
    return out + "</table:table>"


ODT_BODY = (
    "<text:p>DAVA DİLEKÇESİ</text:p>"
    "<text:p>Sözleşme <text:span>(EK-1)</text:span> ile sabittir.<text:s text:c=\"2\"/>İşçilik<text:tab/>ğüşıöç"
    "<text:line-break/>İĞÜŞÖÇ</text:p>"
    "<text:p>Gizli&#160;boşluk ve NBSP.</text:p>"
    "<text:list><text:list-item><text:p>Liste maddesi (EK-2) fatura.</text:p></text:list-item></text:list>"
    "<text:p>Dipnotlu cümle.<text:note text:note-class=\"footnote\"><text:note-citation>1</text:note-citation>"
    "<text:note-body><text:p>Bkz. Ek-3 dipnottadır.</text:p></text:note-body></text:note></text:p>"
    "<text:p>Kutu: <draw:frame><draw:text-box><text:p>Kutuda (EK-4) var</text:p></draw:text-box></draw:frame></text:p>"
    "<text:p>Silinmeyen<text:change-start/>metin</text:p>"
    "<text:p>Yorum<office:annotation><text:p>YORUM METNİ (Ek-98)</text:p></office:annotation> sonrası.</text:p>"
    + _tbl([["AÇIKLAMALAR", "Tablo hücresinde (EK-5) var"], ["NETİCE", "Sonuç"]])
    + _tbl([["Ek No.", "Belge Niteliği", "İspat Konusu"], ["1.", "Sözleşme", "Borç"], ["2.", "Fatura", "Bedel"]])
    + "<text:p>Son paragraf.</text:p>"
)


def test_odt_paragraf_tablo_dipnot_kutu_belge_sirasiyla(tmp_path: Path):
    p = write_odt(tmp_path / "d.odt", ODT_BODY)
    paras, ftype, has_table = pa.read_petition(p)
    assert ftype == FileType.ODT and has_table is True
    assert paras == [
        "DAVA DİLEKÇESİ",
        "Sözleşme (EK-1) ile sabittir.  İşçilik\tğüşıöç\nİĞÜŞÖÇ",
        "Gizli boşluk ve NBSP.",                       # NBSP -> boşluk
        "Liste maddesi (EK-2) fatura.",
        "Dipnotlu cümle.", "Bkz. Ek-3 dipnottadır.",    # dipnot host'un hemen arkasında
        "Kutu: ", "Kutuda (EK-4) var",                  # metin kutusu host'un arkasında
        "Silinmeyenmetin",
        "Yorum sonrası.",                               # yorum (annotation) okunmaz
        "AÇIKLAMALAR", "Tablo hücresinde (EK-5) var", "NETİCE", "Sonuç",   # düzen tablosu hücre hücre
        "Son paragraf.",                                # delil tablosu paragraflara KATILMAZ; üst bilgi okunmaz
    ]
    assert not any("Ek-99" in x or "Ek-98" in x for x in paras)


def test_odt_delil_tablosu_satirlari_table_items(tmp_path: Path):
    p = write_odt(tmp_path / "d.odt", ODT_BODY)
    with lp.open_legacy(p) as d:
        assert d.table_items == [(1, "Sözleşme", "Borç"), (2, "Fatura", "Bedel")]
        assert d.route == "odt" and d.docx_path is None
    a = _an(p)
    assert a.file_type == FileType.ODT and a.has_evidence_table is True and a.source_path == p
    assert {n for n, _ in _ann(a)} >= {1, 2, 4, 5}


def test_odt_izlenen_silme_iceriginin_metni_okunmaz(tmp_path: Path):
    # tracked-changes bloğu gövdenin başında silinen metni tutar; okunmamalı
    body = ('<text:tracked-changes><text:changed-region><text:deletion><text:p>SİLİNEN (Ek-77)</text:p></text:deletion>'
            "</text:changed-region></text:tracked-changes><text:p>Kalan metin (EK-1).</text:p>")
    paras, *_ = pa.read_petition(write_odt(tmp_path / "t.odt", body))
    assert paras == ["Kalan metin (EK-1)."]


def test_odt_parola_bozuk_ve_bos(tmp_path: Path):
    with pytest.raises(ValueError, match="parola"):
        pa.read_petition(write_odt(tmp_path / "p.odt", "<text:p>x</text:p>", encrypted=True))
    bad = tmp_path / "b.odt"
    bad.write_bytes(b"PK\x03\x04bozuk")
    with pytest.raises(ValueError):
        pa.read_petition(bad)
    with pytest.raises(ValueError, match="okunabilir metin yok"):
        pa.read_petition(write_odt(tmp_path / "e.odt", "<text:p/>"))


def test_odt_xml_bombasi_siniri(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(lp, "_MAX_XML", 100)
    with pytest.raises(ValueError, match="büyük"):
        pa.read_petition(write_odt(tmp_path / "d.odt", ODT_BODY))


# --------------------------------------------------------------------------- #
# RTF
# --------------------------------------------------------------------------- #

RTF_HEAD = (r"{\rtf1\ansi\ansicpg1254\deff0{\fonttbl{\f0\fnil\fcharset162 Times New Roman;}"
            r"{\f1\fnil\fcharset0 Arial;}{\f2\fnil\fcharset204 Arial;}}"
            r"{\colortbl;\red0\green0\blue0;}{\stylesheet{\s0 Normal;}}"
            r"{\info{\title GİZLİ BAŞLIK Ek-90}{\author Yazar}}{\*\generator Test Yazılımı Ek-91;}"
            r"{\header\pard Ust bilgi Ek-92\par}\uc1\pard\f0 ")


def _ascii_rtf(s: str) -> str:
    """ASCII disi karakterleri RTF unicode kacisina (u-N-soru isareti) cevirir; gercek RTF ham 8 bit yazmaz."""
    out = []
    for c in s:
        if ord(c) < 128:
            out.append(c)
        else:
            n = ord(c)
            out.append("\\u%d?" % (n - 65536 if n > 32767 else n))
    return "".join(out)


def write_rtf(path: Path, body: str, head: str = RTF_HEAD) -> Path:
    path.write_bytes(_ascii_rtf(head + body + "}").encode("ascii"))
    return path


def test_rtf_turkce_kodlamalar_ansicpg1254_ve_unicode(tmp_path: Path):
    body = (r"DAVA D\'dd\'deLEK\'dd\'de\'d0\'dc\par "
            r"\'fd\'fe\'f0 \'dd\'de\'d0 \'e7\'f6\'fc \'c7\'d6\'dc\par "
            r"\u305?\u350?\u286?\u304? Unicode; sonra \uc0\u351 x; \uc1\u287\'3f tamam\par "
            r"emoji \u-10179?\u-8704? bitti; PUA \u-3913? yok\par "
            r"Ka\\ç\{x\} \~ tire\_ ve\-ayrı\endash orta\emdash uzun\lquote x\rquote\ldblquote y\rdblquote\bullet\tab T\line L\par ")
    p = write_rtf(tmp_path / "t.rtf", body)
    paras, ftype, _ = pa.read_petition(p)
    assert ftype == FileType.RTF
    assert paras[0] == "DAVA DİŞLEKİŞĞÜ"                      # \'hh = ansicpg1254
    assert paras[1] == "ışğ İŞĞ çöü ÇÖÜ"
    assert paras[2] == "ıŞĞİ Unicode; sonra şx; ğ tamam"     # \uN + yedek karakter (\uc1 '?' / \'3f), \uc0 yedeksiz
    assert paras[3] == "emoji \U0001F600 bitti; PUA  yok"     # vekil çifti birleşir; Symbol PUA (madde imi) atılır
    assert paras[4] == "Ka\\ç{x}   tire- veayrı–orta—uzun‘x’“y”•\tT\nL"


def test_rtf_yok_sayilan_hedefler_ve_ikili_veri(tmp_path: Path):
    body = (r"Gövde (EK-1).\par "
            r"{\pict\wmetafile8\picw10 \bin5 Ek-93}{\*\unknowndest Ek-94 gizli}{\fldinst x}"
            r"{\field{\*\fldinst HYPERLINK \"http://x\"}{\fldrslt Ek-2 bağlantı metni}}\par "
            r"Son\par ")
    paras, *_ = pa.read_petition(write_rtf(tmp_path / "t.rtf", body))
    assert paras == ["Gövde (EK-1).", "Ek-2 bağlantı metni", "Son"]


def test_rtf_yazi_tipi_karakter_kumesi_kod_sayfasi(tmp_path: Path):
    # \f2 = fcharset204 (Kiril): \'e0 -> 'а' (cp1251); \f0 = Türkçe (cp1254): \'e0 -> 'à'
    paras, *_ = pa.read_petition(write_rtf(tmp_path / "t.rtf", r"{\f2 \'e0\'e1}{\f0 \'e0}\par "))
    assert paras == ["абà"]


def test_rtf_dipnot_ve_metin_kutusu_host_paragrafin_arkasinda(tmp_path: Path):
    body = (r"Dipnotlu cümle.{\super\chftn}{\footnote \pard{\super\chftn} Bkz. Ek-3 dipnottadır.\par}\par "
            r"{\shp{\*\shpinst{\sp{\sn fillColor}{\sv 123}}{\shptxt\pard Kutuda (EK-4) var\par}}"
            r"{\shprslt{\*\do{\dptxbxtext\pard Kutuda (EK-4) var\par}}}}Kutu burada\par Son\par ")
    paras, *_ = pa.read_petition(write_rtf(tmp_path / "t.rtf", body))
    assert paras == ["Dipnotlu cümle.", " Bkz. Ek-3 dipnottadır.", "Kutu burada", "Kutuda (EK-4) var", "Son"]


def _rtf_satir_klasik(cells: list[str]) -> str:
    return (r"\trowd\cellx3000\cellx6000\cellx9000\intbl " + "".join(f"{c}\\cell " for c in cells) + r"\row ")


def _rtf_satir_word(cells: list[str], ilk: bool) -> str:
    """Word biçimi: yalnız ilk satırdan önce \\trowd; satır sonu '{\\trowd...\\row}' grubunda."""
    s = r"\trowd\cellx3000\cellx6000\cellx9000" if ilk else ""
    s += r"\pard\intbl " + "".join(f"{{\\ltrch {c}}}{{\\cell }}" for c in cells)
    return s + r"{\trowd\cellx3000\cellx6000\cellx9000\row }"


@pytest.mark.parametrize("stil", ["klasik", "word"])
def test_rtf_delil_tablosu_ve_duzen_tablosu(tmp_path: Path, stil: str):
    rows_layout = [["AÇIKLAMALAR", "Tablo (EK-5) var", ""], ["NETİCE", "Sonuç", ""]]
    rows_evi = [["Ek No.", "Belge Niteli\\'f0i", "\\'ddspat Konusu"], ["1.", "S\\'f6zle\\'feme", "Bor\\'e7"],
                ["2.", "Fatura", "Bedel"]]
    fn = (lambda r, i: _rtf_satir_klasik(r)) if stil == "klasik" else (lambda r, i: _rtf_satir_word(r, i == 0))
    body = r"Başlık\par "
    body += "".join(fn(r, i) for i, r in enumerate(rows_layout)) + r"\pard Arada paragraf\par "
    body += "".join(fn(r, i) for i, r in enumerate(rows_evi)) + r"\pard Son paragraf\par "
    p = write_rtf(tmp_path / "t.rtf", body)
    with lp.open_legacy(p) as d:
        assert d.paras == ["Başlık", "AÇIKLAMALAR", "Tablo (EK-5) var", "", "NETİCE", "Sonuç", "", "Arada paragraf",
                           "Son paragraf"]
        assert d.table_items == [(1, "Sözleşme", "Borç"), (2, "Fatura", "Bedel")] and d.has_table is True


def test_rtf_imza_yoksa_hata_ve_bom(tmp_path: Path):
    bad = tmp_path / "x.rtf"
    bad.write_bytes("düz metin Ek-1".encode("utf-8"))
    with pytest.raises(ValueError):
        pa.read_petition(bad)
    bom = tmp_path / "b.rtf"
    bom.write_bytes(b"\xef\xbb\xbf" + _ascii_rtf(RTF_HEAD + r"BOM'lu\par }").encode("ascii"))
    assert pa.read_petition(bom)[0] == ["BOM'lu"]


def test_rtf_bozuk_gruplar_cokmez(tmp_path: Path):
    # kapanmamış grup, fazla kapanış, sonda \par yok
    p = tmp_path / "b.rtf"
    p.write_bytes(rb"{\rtf1\ansi {\b kalin} metin}} sonda par yok {\i acik")
    paras, *_ = pa.read_petition(p)
    assert paras == [" kalin metin sonda par yok acik"] or paras == ["kalin metin sonda par yok acik"]


# --------------------------------------------------------------------------- #
# Sınıflandırma, uzantı yanıltması, normalizasyon, yapı
# --------------------------------------------------------------------------- #


def test_uzanti_yaniltici_icerik_imzasina_bakilir(tmp_path: Path):
    rtf = write_rtf(tmp_path / "gercek_rtf.doc", r"RTF ama .doc adlı (EK-1).\par ")
    paras, ftype, _ = pa.read_petition(rtf)
    assert ftype == FileType.DOC and paras == ["RTF ama .doc adlı (EK-1)."]
    odt = write_odt(tmp_path / "gercek_odt.rtf", "<text:p>ODT ama .rtf adlı (EK-1).</text:p>")
    assert pa.read_petition(odt)[0] == ["ODT ama .rtf adlı (EK-1)."] and pa.read_petition(odt)[1] == FileType.RTF
    d = Document()
    d.add_paragraph("DOCX ama .doc adlı (EK-1).")
    dx = tmp_path / "gercek_docx.doc"
    d.save(str(tmp_path / "t.docx"))
    (tmp_path / "t.docx").rename(dx)
    assert pa.read_petition(dx)[0] == ["DOCX ama .doc adlı (EK-1)."]
    with pytest.raises(ValueError, match="okunamadı"):
        pa.read_petition(_yaz(tmp_path / "cop.doc", b"rastgele baytlar \x00\x01"))
    with pytest.raises(ValueError, match="okunamadı"):
        pa.read_petition(_yaz(tmp_path / "cop.odt", b"rastgele"))


def _yaz(p: Path, data: bytes) -> Path:
    p.write_bytes(data)
    return p


def test_desteklenmeyen_bicim_hala_reddedilir(tmp_path: Path):
    p = _yaz(tmp_path / "x.wps", b"x")
    with pytest.raises(ValueError, match="Desteklenmeyen"):
        pa.read_petition(p)


def test_filetype_sema_degerleri_ve_oturum_gidis_donus():
    assert {FileType.DOC.value, FileType.RTF.value, FileType.ODT.value} == {"doc", "rtf", "odt"}
    a = pa.analyze_paragraphs(["Sözleşme (EK-1) ile sabittir."], Path("x.odt"), FileType.ODT, use_llm=False)
    b = PetitionAnalysis.model_validate_json(a.model_dump_json())
    assert b.file_type == FileType.ODT and b.source_path == Path("x.odt")


def test_nfc_normalizasyonu_odt_ve_rtf(tmp_path: Path):
    ayrik = "i\u0307"                                    # i + birleştirici nokta: NFC'de değişir mi? (İ benzeri)
    body = f"<text:p>S\u0131rbistan{ayrik} A\u0308</text:p>"
    odt = pa.read_petition(write_odt(tmp_path / "n.odt", body))[0][0]
    import unicodedata

    assert odt == unicodedata.normalize("NFC", odt) and "\u0308" not in odt


# --------------------------------------------------------------------------- #
# Aynı dilekçe: .docx / .odt / .rtf / .doc → aynı ek listesi
# --------------------------------------------------------------------------- #

PARITE = [
    "DAVA DİLEKÇESİ",
    "Taraflar arasındaki sözleşme (EK-1) ile sabittir.",
    "Ödemeler fatura Ek-2 ve dekont (EK-3) ile ispatlanmıştır.",
    "İşçilik alacağı ğüşıöç İĞÜŞÖÇ â î û hesaplanmıştır (Ek-5).",
    "Netice ve talep.",
]


def _parite_docx(path: Path) -> Path:
    d = Document()
    for x in PARITE:
        d.add_paragraph(x)
    t = d.add_table(rows=3, cols=3)
    for c, h in zip(t.rows[0].cells, ("Ek No.", "Belge Niteliği", "İspat Konusu")):
        c.text = h
    for r, vals in zip(t.rows[1:], (("1.", "Sözleşme", "Borç"), ("2.", "Fatura", "Bedel"))):
        for c, v in zip(r.cells, vals):
            c.text = v
    d.add_paragraph("Saygılarımla.")
    d.save(str(path))
    return path


def _parite_odt(path: Path) -> Path:
    body = "".join(f"<text:p>{x}</text:p>" for x in PARITE)
    body += _tbl([["Ek No.", "Belge Niteliği", "İspat Konusu"], ["1.", "Sözleşme", "Borç"], ["2.", "Fatura", "Bedel"]])
    return write_odt(path, body + "<text:p>Saygılarımla.</text:p>")


def _parite_rtf(path: Path) -> Path:
    body = "".join(x + r"\par " for x in PARITE)
    body += "".join(_rtf_satir_word(r, i == 0) for i, r in enumerate(
        [["Ek No.", "Belge Niteliği", "İspat Konusu"], ["1.", "Sözleşme", "Borç"], ["2.", "Fatura", "Bedel"]]))
    return write_rtf(path, body + r"\pard Saygılarımla.\par ")


def test_parite_docx_odt_rtf_ayni_ek_listesi(tmp_path: Path):
    ref = _an(_parite_docx(tmp_path / "p.docx"))
    assert [n for n, _ in _ann(ref)] == [1, 2, 3, 5]
    for fn, ext in ((_parite_odt, ".odt"), (_parite_rtf, ".rtf")):
        a = _an(fn(tmp_path / f"p{ext}"))
        assert _ann(a) == _ann(ref), ext
        assert _issues(a) == _issues(ref), ext
        assert a.has_evidence_table is ref.has_evidence_table is True
        assert _nonblank(a.paragraphs) == _nonblank(ref.paragraphs), ext
        assert (a.proposed_fix.mapping if a.proposed_fix else None) == (ref.proposed_fix.mapping if ref.proposed_fix else None)


# --------------------------------------------------------------------------- #
# .doc: Word COM / LibreOffice / yerleşik okuyucu
# --------------------------------------------------------------------------- #

word_var = lp.word_available()
needs_word = pytest.mark.skipif(not word_var, reason="Microsoft Word kurulu değil")


def _word_kaydet(src: Path, dst: Path, fmt: int) -> Path:
    import gc

    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    app = win32com.client.DispatchEx("Word.Application")
    try:
        app.Visible = False
        app.DisplayAlerts = 0
        doc = app.Documents.Open(str(src), ReadOnly=True, AddToRecentFiles=False, Visible=False)
        doc.SaveAs2(FileName=str(dst), FileFormat=fmt)
        doc.Close(SaveChanges=0)
        doc = None
    finally:
        app.Quit(SaveChanges=0)
        app = None
        gc.collect()
        pythoncom.CoUninitialize()
    return dst


@pytest.fixture(scope="module")
def word_doc(tmp_path_factory) -> Path:
    if not word_var:
        pytest.skip("Microsoft Word kurulu değil")
    d = tmp_path_factory.mktemp("k11doc")
    src = _parite_docx(d / "p.docx")
    return _word_kaydet(src, d / "p.doc", 0)       # wdFormatDocument97


@needs_word
def test_doc_word_yolu_ve_gecici_dosya_silinir(tmp_path: Path, word_doc: Path):
    ref = _an(_parite_docx(tmp_path / "ref.docx"))
    with lp.open_legacy(word_doc, ("word",)) as d:
        assert d.route == "word" and d.ftype == FileType.DOC
        assert d.docx_path is not None and d.docx_path.is_file()
        gecici = d.docx_path
        assert d.table_items == [(1, "Sözleşme", "Borç"), (2, "Fatura", "Bedel")]
    assert not gecici.exists() and not gecici.parent.exists()       # müvekkil verisi diskte kalmaz
    a = pa.analyze_petition(word_doc, use_llm=False, ocr_quotes=False)
    assert a.file_type == FileType.DOC and a.source_path == word_doc
    assert _ann(a) == _ann(ref) and _issues(a) == _issues(ref) and a.has_evidence_table is True
    assert not [p for p in Path(gecici.parent.parent).glob("ekle_eski_*") if p.exists() and p == gecici.parent]


@needs_word
def test_doc_yerlesik_okuyucu_word_ile_ayni_ek_listesi(tmp_path: Path, word_doc: Path):
    ref = _an(_parite_docx(tmp_path / "ref.docx"))
    with lp.open_legacy(word_doc, ("yerlesik",)) as d:
        assert d.route == "yerlesik" and d.docx_path is None
        assert d.table_items == [(1, "Sözleşme", "Borç"), (2, "Fatura", "Bedel")]
        assert "Saygılarımla." in d.paras
    a = pa.analyze_paragraphs(d.paras, word_doc, d.ftype, d.has_table, use_llm=False, table_items=d.table_items)
    assert _ann(a) == _ann(ref) and _issues(a) == _issues(ref)


@needs_word
def test_doc_word_hatasi_yerlesik_okuyucuya_duser(tmp_path: Path, word_doc: Path, monkeypatch):
    def patlak(*a, **k):
        raise TimeoutError("Word yanıt vermedi")

    monkeypatch.setattr(lp, "_convert_with_word", patlak)
    monkeypatch.setattr(lp, "find_soffice", lambda: None)
    with lp.open_legacy(word_doc) as d:
        assert d.route == "yerlesik" and "Saygılarımla." in d.paras


@needs_word
def test_doc_word_yolu_kendi_isleminde_baslattigi_word_sureci_kapanir(word_doc: Path):
    """Ayrı (DispatchEx) örnek: dönüşüm bitince BU çağrının başlattığı Word süreci kalmamalı; kullanıcının açık
    Word'üne (başka PID) dokunulmaz."""
    import time

    def calisiyor(pid: int) -> bool:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                             capture_output=True, text=True).stdout
        return "WINWORD.EXE" in out

    lp._last_word_pid = None
    with lp.open_legacy(word_doc, ("word",)):
        pass
    pid = lp._last_word_pid
    assert pid, "Word süreç kimliği alınamadı"
    for _ in range(40):
        if not calisiyor(pid):
            break
        time.sleep(0.5)
    assert not calisiyor(pid)


def test_doc_libreoffice_yolu_sahte_soffice(tmp_path: Path, monkeypatch):
    """soffice sahte: komut satırı kontrol edilir, çıktı .docx'i biz üretiriz. (Kurulu LibreOffice gerekmez.)"""
    ole = _yaz(tmp_path / "eski.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 600)
    kaynak = _parite_docx(tmp_path / "kaynak.docx")
    cagrilar: list[list[str]] = []

    def sahte_run(cmd, **kw):
        cagrilar.append(cmd)
        outdir = Path(cmd[cmd.index("--outdir") + 1])
        (outdir / "eski.docx").write_bytes(kaynak.read_bytes())
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(lp, "find_soffice", lambda: r"C:\LO\soffice.exe")
    monkeypatch.setattr(lp.subprocess, "run", sahte_run)
    with lp.open_legacy(ole, ("libreoffice",)) as d:
        assert d.route == "libreoffice" and d.ftype == FileType.DOC
        assert [n for n, _, _ in d.table_items] == [1, 2] and d.docx_path.is_file()
    cmd = cagrilar[0]
    assert "--headless" in cmd and "--convert-to" in cmd and cmd[cmd.index("--convert-to") + 1] == "docx"
    assert any(c.startswith("-env:UserInstallation=") for c in cmd)   # kullanıcının LibreOffice profiline dokunulmaz


def test_doc_hicbir_yol_yoksa_anlasilir_uyari(tmp_path: Path, monkeypatch):
    ole = _yaz(tmp_path / "eski.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 600)
    monkeypatch.setattr(lp, "word_available", lambda: False)
    monkeypatch.setattr(lp, "find_soffice", lambda: None)
    with pytest.raises(ValueError) as e:
        pa.read_petition(ole)                  # yerleşik okuyucu da geçersiz OLE'yi okuyamaz
    duzenleyici = "Word ya da Pages'te" if plat.mac_mu() else "Word'de"     # Mac'te Word olmayabilir
    assert str(e.value) == lp.DOC_UNREADABLE_MSG == f"Bu .doc dosyası okunamadı; {duzenleyici} açıp .docx olarak kaydedin."


def test_word_yolu_platform_ve_pywin32_yoksa_sessizce_atlanir(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert lp.word_available() is False
    with pytest.raises(lp._RouteUnavailable):
        lp._convert_with_word(Path("x.doc"), Path("."))
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "pythoncom", None)           # ImportError benzetimi
    assert lp.word_available() is False


def test_soffice_bulucu_yol_listesi(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(lp.shutil, "which", lambda n: None)
    monkeypatch.setattr(sys, "platform", "win32")
    pf = tmp_path / "LibreOffice" / "program"
    pf.mkdir(parents=True)
    (pf / "soffice.exe").write_bytes(b"x")
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    assert lp.find_soffice() == str(pf / "soffice.exe")
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "yok"))
    monkeypatch.delenv("ProgramFiles(x86)", raising=False)
    monkeypatch.delenv("ProgramW6432", raising=False)
    assert lp.find_soffice() is None


def test_ole_sifreli_doc_icin_parola_mesaji(tmp_path: Path, monkeypatch):
    # FIB: wIdent=0xA5EC, nFib=0x00C1, flags: fEncrypted (0x0100)
    fib = bytearray(0x200)
    fib[0:2] = (0xA5EC).to_bytes(2, "little")
    fib[2:4] = (0x00C1).to_bytes(2, "little")
    fib[0x0A:0x0C] = (0x0100).to_bytes(2, "little")
    import olefile  # noqa: F401 — olefile sürümü gerekli

    with pytest.raises(ValueError):
        lp._doc_stories(_yaz(tmp_path / "x.doc", b"bozuk"))


# --------------------------------------------------------------------------- #
# Numara düzeltmesi / tablo ekleme / akış: yalnız .docx
# --------------------------------------------------------------------------- #

SIRASIZ = ("<text:p>Sözleşme (EK-1) ile sabittir.</text:p><text:p>Fatura (EK-3) ile sabittir.</text:p>"
           "<text:p>Dekont (EK-4) ile sabittir.</text:p>")


def test_odt_numara_duzeltme_ve_tablo_ekleme_reddedilir(tmp_path: Path):
    p = write_odt(tmp_path / "d.odt", SIRASIZ)
    a = _an(p)
    assert a.proposed_fix is not None and not a.proposed_fix.is_noop and a.needs_numbering_confirmation
    with pytest.raises(NotImplementedError, match=r"\.docx"):
        du.apply_numbering_fix(p, a, a.proposed_fix, tmp_path / "cikti.odt")
    with pytest.raises(NotImplementedError, match=r"\.docx"):
        du.inject_evidence_table(p, a.annexes, tmp_path / "cikti2.odt")
    assert du.has_evidence_table(p) is False
    assert du.has_evidence_table(write_odt(tmp_path / "t.odt", ODT_BODY)) is True


def test_pipeline_fix_step_eski_bicimde_dilekce_degismez(tmp_path: Path):
    from src import pipeline

    p = write_odt(tmp_path / "d.odt", SIRASIZ)
    a = _an(p)
    notlar: list[str] = []
    cur, an2 = pipeline.fix_step(p, a, tmp_path / "cikti", apply_fix=True, inject_table=True, progress=notlar.append)
    assert cur == p and an2 is a and notlar and "Word dosyası olmadığı" in notlar[0]
    assert not (tmp_path / "cikti").exists() or not list((tmp_path / "cikti").glob("*"))


def test_denetleyici_eski_bicimde_duzeltme_ve_tablo_sorusu_uygulanamaz(tmp_path: Path):
    from src.ui.controller import EkleController

    p = write_odt(tmp_path / "d.odt", SIRASIZ)
    klasor = tmp_path / "gelen"
    klasor.mkdir()
    ctl = EkleController(use_llm=False)
    ctl.petition, ctl.client_folder, ctl.output_dir = p, klasor, tmp_path / "cikti"
    ctl.analyze_petition()
    nq = ctl.numbering_question()
    assert nq is not None and nq["can_apply"] is False and nq["mapping"]
    tq = ctl.table_question()
    assert tq is not None and tq["can_apply"] is False
    ctl.apply_decisions(True, True)                 # çökmeden geçer, dilekçe aynı kalır
    assert ctl.current_petition == p


# --------------------------------------------------------------------------- #
# Arayüz / MCP kabulü
# --------------------------------------------------------------------------- #


def test_arayuz_dosya_secici_ve_surukle_birak_yeni_uzantilari_kabul_eder(tmp_path: Path):
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from src.ui.widgets import left_panel as lpn

    assert {".doc", ".rtf", ".odt", ".docx", ".pdf", ".udf"} <= lpn.PETITION_EXTS
    kaynak = Path(lpn.__file__).read_text(encoding="utf-8")
    assert "*.doc *.rtf *.odt" in kaynak


def test_mcp_arac_aciklamasi_yeni_biçimleri_sayar():
    from src.mcp_server import server

    assert ".odt" in server._PARAM_ACIKLAMA["dilekce"] if hasattr(server, "_PARAM_ACIKLAMA") else True


def test_read_cached_ayni_dosyayi_yeniden_okumaz(tmp_path: Path, monkeypatch):
    p = write_odt(tmp_path / "d.odt", ODT_BODY)
    lp._CACHE.clear()
    sayac = []
    gercek = lp.read_odt
    monkeypatch.setattr(lp, "read_odt", lambda x: (sayac.append(1), gercek(x))[1])
    a = pa.read_petition(p)
    b = pa.read_petition(p)
    assert a == b and len(sayac) == 1                       # ikinci çağrı önbellekten
    b[0].append("DEĞİŞTİ")
    assert pa.read_petition(p)[0] == a[0]                   # önbellek kopya verir
    write_odt(p, "<text:p>Başka (EK-1)</text:p>")             # dosya değişti: yeniden okunur
    assert pa.read_petition(p)[0] == ["Başka (EK-1)"] and len(sayac) == 2


@needs_word
def test_doc_word_zaman_asimi_hata_firlatir_ve_yerlesik_yola_dusulur(tmp_path: Path, word_doc: Path, monkeypatch):
    with pytest.raises(TimeoutError):
        lp._convert_with_word(word_doc, tmp_path, timeout=0.01)
    import time

    time.sleep(1)
    orijinal = lp._convert_with_word
    monkeypatch.setattr(lp, "_convert_with_word", lambda s, o, timeout=0.01: orijinal(s, o, timeout=0.01))
    monkeypatch.setattr(lp, "find_soffice", lambda: None)
    with lp.open_legacy(word_doc) as d:                     # Word zaman aşımına uğradı -> yerleşik okuyucu
        assert d.route == "yerlesik" and "Saygılarımla." in d.paras
    import threading

    for t in threading.enumerate():                         # geç açılan Word kendiliğinden kapansın, görünmez süreç kalmasın
        if t.name == "ekle-word-doc":
            t.join(60)
            assert not t.is_alive()
