""".docx eklerinin görünümü koruyan dönüşümü: sızıntı (yorum/silinen/gizli metin), tarih alanı, dış bağlantı, düz metin
yedeği, kayıtlı dava sayfa sayısı. Yalnız yapay belgeler."""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pymupdf
import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches
from PIL import Image

from src.parsers import client_folder_indexer as ix
from src.parsers import legacy_petition as lp
from src.parsers import word_kopya

EMBED = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"
LINK = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}link"


def _oge(run, etiket, **oz):
    e = OxmlElement(etiket)
    for k, v in oz.items():
        e.set(qn(k.replace("_", ":")), v)
    run._r.append(e)
    return e


def _alan(p, komut, sonuc):
    _oge(p.add_run(), "w:fldChar", w_fldCharType="begin")
    for parca in (komut[:3], komut[3:]):                   # komut birkaç parçaya bölünmüş
        _oge(p.add_run(), "w:instrText").text = parca
    _oge(p.add_run(), "w:fldChar", w_fldCharType="separate")
    p.add_run(sonuc)
    _oge(p.add_run(), "w:fldChar", w_fldCharType="end")


def _izli(p, tur, metin):
    iz = OxmlElement(f"w:{tur}")
    iz.set(qn("w:id"), "9" if tur == "ins" else "10")
    iz.set(qn("w:author"), "Deneme")
    r = OxmlElement("w:r")
    t = OxmlElement("w:t" if tur == "ins" else "w:delText")
    t.text = metin
    r.append(t)
    iz.append(r)
    p._p.append(iz)


def _zengin(yol: Path) -> Path:
    d = Document()
    d.sections[0].header.paragraphs[0].text = "ANTETBASLIK"
    p = d.add_paragraph("GOVDEMETNI ")
    d.add_comment(p.runs, text="YORUMMETNI", author="Deneme", initials="YZR")
    _izli(p, "ins", "EKLENENMETIN ")
    _izli(p, "del", "SILINENMETIN ")
    p.add_run("GIZLIMETIN").font.hidden = True
    _alan(d.add_paragraph("Tarih: "), ' DATE \\@ "dd.MM.yyyy" ', "01.01.2001")
    _alan(d.add_paragraph("Sayfa: "), " PAGE ", "77")
    png = io.BytesIO()
    Image.new("RGB", (120, 60), (10, 90, 200)).save(png, "PNG")
    png.seek(0)
    d.add_picture(png, width=Inches(1.5))
    d.add_table(rows=1, cols=1).rows[0].cells[0].text = "TABLOHUCRESI"
    d.save(yol)
    return yol


def _zip_ekle(yol: Path, degisen: dict) -> None:
    with zipfile.ZipFile(yol) as z:
        parcalar = {n: z.read(n) for n in z.namelist()}
    parcalar.update(degisen)
    with zipfile.ZipFile(yol, "w") as z:
        for ad, veri in parcalar.items():
            z.writestr(ad, veri)


def _rel(kimlik, tur, hedef):
    return (f'<Relationship Id="{kimlik}" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
            f'relationships/{tur}" Target="{hedef}" TargetMode="External"/>').encode()


def _sablon_bagla(yol: Path, hedef="file:///\\\\yok-sunucu.invalid\\s\\ofis.dotx") -> None:
    with zipfile.ZipFile(yol) as z:
        ayar = z.read("word/settings.xml")
    ek = (b'<w:attachedTemplate xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
          b'r:id="rIdT"/></w:settings>')
    _zip_ekle(yol, {
        "word/settings.xml": ayar.replace(b"</w:settings>", ek),
        "word/_rels/settings.xml.rels": b'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.'
        b'openxmlformats.org/package/2006/relationships">' + _rel("rIdT", "attachedTemplate", hedef)
        + b"</Relationships>"})


def _resim_bagla(yol: Path, gomulu: bool) -> None:
    d = Document(str(yol))
    blip = next(e for e in d.element.body.iter() if e.tag.endswith("}blip"))
    blip.set(LINK, "rIdL")
    if not gomulu:
        del blip.attrib[EMBED]
    d.save(yol)
    with zipfile.ZipFile(yol) as z:
        rels = z.read("word/_rels/document.xml.rels")
    _zip_ekle(yol, {"word/_rels/document.xml.rels": rels.replace(
        b"</Relationships>", _rel("rIdL", "image", "http://ornek.invalid/a.png") + b"</Relationships>")})


@pytest.fixture
def word_yok(monkeypatch):
    monkeypatch.setattr(lp, "word_available", lambda: False)
    monkeypatch.setattr(lp, "find_soffice", lambda: None)


@pytest.fixture
def sahte_word(monkeypatch):
    """Word yerine açılan geçici kopyayı yakalayıp tek sayfalık PDF üretir."""
    acilan: list[bytes] = []

    def word_pdf(self, src, dst, timeout):
        acilan.append(Path(src).read_bytes())
        d = pymupdf.open()
        d.new_page().insert_text((50, 50), "gorunumlu")
        d.new_page()
        d.save(str(dst))
        d.close()
        return True

    monkeypatch.setattr(lp._DonusumOturumu, "word_pdf", word_pdf)
    return acilan


def _tara(tmp_path, klasor):
    return {d.original_name: d for d in ix.index_client_folder(klasor, tmp_path / "w", ocr=False)}


def _parca(ham: bytes, ad: str) -> str:
    with zipfile.ZipFile(io.BytesIO(ham)) as z:
        return z.read(ad).decode("utf-8")


def test_word_yoksa_metin_bugunkuyle_ayni_not_ve_uyari(tmp_path, word_yok):
    from src.ui.controller import EkleController

    k = tmp_path / "k"
    k.mkdir()
    for i in range(5):
        _zengin(k / f"belge{i}.docx")
    (k / "bozuk.docx").write_bytes(b"PK\x03\x04bozuk")
    c = EkleController(use_llm=False, ocr=False)
    c.client_folder, c.output_dir = k, tmp_path / "cikti"
    c._index_phase()
    docs = {d.original_name: d for d in c.documents}
    doc = docs["belge0.docx"]
    assert doc.errors == [ix.DUZ_METIN_NOTU]
    beklenen = tmp_path / "beklenen.pdf"
    ix._text_to_pdf(ix.normalize_text(ix._docx_text(doc.path)), beklenen)
    with pymupdf.open(beklenen) as a, pymupdf.open(ix.pdf_path_for(doc, c.work_dir)) as b:
        assert [s.get_text() for s in a] == [s.get_text() for s in b]
    duz = [u for u in c.warnings if "düz metin" in u]
    assert len(duz) == 1 and "(+2 dosya)" in duz[0] and "Microsoft Word ya da LibreOffice" in duz[0]
    assert not any("yorumsuz" in u for u in c.warnings)          # düz metinde yorum uyarısı yok
    assert "bozuk.docx" in c.unsupported_summary()


def test_bos_parolali_bozuk_ve_yanlis_uzanti(tmp_path, word_yok):
    import olefile  # noqa: F401  (parola denetimi bu paketle yapılır)

    k = tmp_path / "k"
    k.mkdir()
    (k / "bos.docx").write_bytes(b"")
    (k / "bozuk.docx").write_bytes(b"\x00\x01cop" * 100)
    (k / "aslinda_rtf.docx").write_bytes(b"{\\rtf1\\ansi Yeterince uzun bir RTF metni.\\par}")
    docs = _tara(tmp_path, k)
    assert docs["bos.docx"].page_count == 0 and "boş" in docs["bos.docx"].errors[0]
    assert docs["bozuk.docx"].page_count == 0 and "okunamadı" in docs["bozuk.docx"].errors[0]
    assert docs["aslinda_rtf.docx"].page_count == 1 and "RTF metni" in docs["aslinda_rtf.docx"].pages[0].text


def test_parolali_docx_iletisi(tmp_path, monkeypatch, word_yok):
    monkeypatch.setattr(lp, "parola_korumali", lambda p, kind: True)
    k = tmp_path / "k"
    k.mkdir()
    (k / "p.docx").write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"0" * 600)
    assert lp.EK_PAROLA_MSG in _tara(tmp_path, k)["p.docx"].errors[0]


@pytest.mark.gercek_word
def test_kopyada_alanlar_sabit_sablon_ayiklanir_ozgun_degismez(tmp_path, sahte_word):
    k = tmp_path / "k"
    k.mkdir()
    f = _zengin(k / "a.docx")
    _sablon_bagla(f)
    _resim_bagla(f, gomulu=True)
    once = f.read_bytes()
    doc = _tara(tmp_path, k)["a.docx"]
    assert doc.errors == [] and doc.page_count == 2 and f.read_bytes() == once
    govde = _parca(sahte_word[0], "word/document.xml")
    assert govde.count('w:fldLock="1"') == 1 and "r:link" not in govde
    assert "attachedTemplate" not in _parca(sahte_word[0], "word/settings.xml")
    assert "invalid" not in _parca(sahte_word[0], "word/_rels/settings.xml.rels")
    assert "invalid" not in _parca(sahte_word[0], "word/_rels/document.xml.rels")
    onbellek = [p.name for p in (tmp_path / "w" / "donusum_onbellek").iterdir()]
    assert onbellek == [f"{doc.sha256[:40]}_{ix.DONUSUM_SURUMU}.pdf"]


@pytest.mark.gercek_word
def test_yalniz_bagli_resim_ve_ag_alani_duz_metne_duser(tmp_path, sahte_word):
    k = tmp_path / "k"
    k.mkdir()
    _resim_bagla(_zengin(k / "bagli.docx"), gomulu=False)
    d = Document()
    _alan(d.add_paragraph("Resim: "), ' INCLUDEPICTURE "http://ornek.invalid/a.png" ', "x")
    d.save(k / "alan.docx")
    docs = _tara(tmp_path, k)
    assert sahte_word == [] and all(x.errors == [ix.DUZ_METIN_NOTU] for x in docs.values())


@pytest.mark.gercek_word
def test_kayitli_davada_sayfa_sayisi_korunur(tmp_path, sahte_word):
    k = tmp_path / "k"
    k.mkdir()
    _zengin(k / "a.docx")
    doc = _tara(tmp_path, k)["a.docx"]
    hedef = ix.pdf_path_for(doc, tmp_path / "w")
    doc.page_count = 1                    # eski sürüm düz metinle 1 sayfa saklamıştı
    for _ in range(2):
        hedef.unlink()
        ix.ensure_pdf(doc, tmp_path / "w")
        with pymupdf.open(hedef) as pdf:
            assert pdf.page_count == 1 and "GOVDEMETNI" in pdf[0].get_text()
        assert doc.errors == [ix.DUZ_METIN_NOTU]
    doc.page_count = 7                    # hiçbiri tutmuyorsa görünümlü PDF kalır
    hedef.unlink()
    ix.ensure_pdf(doc, tmp_path / "w")
    with pymupdf.open(hedef) as pdf:
        assert pdf.page_count == 2


@pytest.mark.gercek_word
def test_yorum_uyarisi_tek_satir(tmp_path, sahte_word):
    from src.ui.controller import EkleController

    k = tmp_path / "k"
    k.mkdir()
    for i in range(4):
        _zengin(k / f"b{i}.docx")
    d = Document()
    d.add_paragraph("temiz belge")
    d.save(k / "temiz.docx")
    c = EkleController(use_llm=False, ocr=False)
    c.client_folder, c.output_dir = k, tmp_path / "cikti"
    c._index_phase()
    u = [x for x in c.warnings if "yorumsuz" in x]
    assert len(u) == 1 and "(+1 dosya)" in u[0] and "temiz" not in u[0]


def test_libreoffice_kopyasinda_silinen_metin_atilir(tmp_path):
    f = _zengin(tmp_path / "a.docx")
    assert word_kopya.yorum_veya_izleme_var(f)
    word_kopya.silinenleri_at(f)
    govde = _parca(f.read_bytes(), "word/document.xml")
    assert "SILINENMETIN" not in govde and "EKLENENMETIN" in govde and "commentReference" not in govde


def test_rtf_ve_odt_tarih_alanlari_sabitlenir(tmp_path):
    r = tmp_path / "a.rtf"
    r.write_bytes(b"{\\rtf1 {\\field{\\*\\fldinst {\\rtlch DA}{TE \\\\@ x}}{\\fldrslt 1}}"
                  b"{\\field{\\*\\fldinst PAGE}{\\fldrslt 2}}}")
    word_kopya.alanlari_sabitle(r, "rtf")
    ham = r.read_bytes()
    assert ham.count(b"\\fldlock") == 1 and b"\\field\\fldlock{\\*\\fldinst {\\rtlch DA}" in ham
    o = tmp_path / "a.odt"
    with zipfile.ZipFile(o, "w") as z:
        z.writestr("content.xml", '<a><text:date text:fixed="false" x="1">1</text:date><text:time/></a>')
    word_kopya.alanlari_sabitle(o, "zip-odt")
    icerik = _parca(o.read_bytes(), "content.xml")
    assert icerik.count('text:fixed="true"') == 2 and "false" not in icerik


word_gerek = pytest.mark.skipif(not lp.word_available(), reason="Microsoft Word yok")


def _cikti_denetle(pdf: Path) -> None:
    with pymupdf.open(pdf) as d:
        metin = " ".join(s.get_text() for s in d)
        assert any(s.get_images() for s in d)
    for var in ("ANTETBASLIK", "GOVDEMETNI", "EKLENENMETIN", "TABLOHUCRESI", "01.01.2001"):
        assert var in metin, var
    for yok in ("YORUMMETNI", "YZR", "SILINENMETIN", "GIZLIMETIN"):
        assert yok not in metin, yok
    assert "Sayfa: 1" in " ".join(metin.split()) and "77" not in metin


@word_gerek
@pytest.mark.gercek_word
def test_gercek_word_ek_ve_dilekce(tmp_path):
    k = tmp_path / "müvekkil ışık"
    k.mkdir()
    f = _zengin(k / "ek çğ.docx")
    _sablon_bagla(f)
    once = f.read_bytes()
    doc = _tara(tmp_path, k)["ek çğ.docx"]
    assert doc.errors == []
    _cikti_denetle(ix.pdf_path_for(doc, tmp_path / "w"))
    dilekce = _zengin(tmp_path / "dilekçe.docx")
    sonce = dilekce.read_bytes()
    pdf = lp.convert_to_pdf(dilekce, tmp_path / "d", routes=("word",))
    _cikti_denetle(pdf)
    assert f.read_bytes() == once and dilekce.read_bytes() == sonce


def test_duz_metinde_izlenen_eklemeler_kaybolmaz(tmp_path):
    f = _zengin(tmp_path / "a.docx")
    d = Document(str(f))
    p = d.tables[0].rows[0].cells[0].paragraphs[0]
    _izli(p, "ins", " HUCREEKI")
    _izli(p, "del", " HUCRESILINEN")
    d.save(f)
    metin = ix._docx_text(f)
    assert "GOVDEMETNI EKLENENMETIN" in metin and "TABLOHUCRESI HUCREEKI" in metin
    assert "SILINEN" not in metin and "YORUMMETNI" not in metin


@pytest.mark.gercek_word
def test_dilekce_kopyasindan_uzak_sablon_ayiklanir(tmp_path, monkeypatch):
    f = _zengin(tmp_path / "dilekce.docx")
    _sablon_bagla(f)
    ozgun, gorulen = f.read_bytes(), []

    def sahte(src, out, pdf=False, **_):
        gorulen.append(Path(src).read_bytes())
        return out / "x.pdf"

    monkeypatch.setattr(lp, "word_available", lambda: True)
    monkeypatch.setattr(lp, "_convert_with_word", sahte)
    lp.convert_to_pdf(f, tmp_path / "cikti")
    with zipfile.ZipFile(io.BytesIO(gorulen[0])) as z:
        assert not any(b"yok-sunucu" in z.read(n) for n in z.namelist())
    assert f.read_bytes() == ozgun


@word_gerek
@pytest.mark.gercek_word
def test_gercek_word_dilekce_goreli_cikti_yolu(tmp_path, monkeypatch):
    _zengin(tmp_path / "dilekce.docx")
    monkeypatch.chdir(tmp_path)
    assert lp.convert_to_pdf("dilekce.docx", "cikti").stat().st_size > 0


def test_word_baglantiyi_koparinca_yalniz_kendi_belgemiz_kapanir(tmp_path):
    """RPC_E_DISCONNECTED: doc.Close boşa gider; belge açık listeden tam yoluyla kapatılır, kullanıcınınki kalır."""
    kapanan = []

    class Belge:
        def __init__(self, yol):
            self.FullName = str(yol)

        def Close(self, SaveChanges=None):
            kapanan.append(self.FullName)

    class Kopuk:
        def Close(self, SaveChanges=None):
            raise RuntimeError("istemcilerinden ayrılmış")

    src = tmp_path / "kaynak1.docx"
    src.write_bytes(b"x")
    acik = [Belge(tmp_path / "baska" / "kaynak1.docx"), Belge(src.resolve()), Belge(tmp_path / "kullanici.docx")]
    belgeler = type("D", (), {"Count": 3, "Item": staticmethod(lambda i: acik[i - 1])})()
    lp._belgeyi_kapat(type("A", (), {"Documents": belgeler})(), Kopuk(), src)
    assert kapanan == [str(src.resolve())]
