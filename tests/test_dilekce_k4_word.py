"""K4 (S6, S7): okunmayan Word bölgeleri. Gövde tablosu, blok w:sdt, dipnot/sonnot, metin kutusu OKUNUR ve numara
düzeltmesi aynı yerleri günceller; üst/alt bilgi okunmaz ama uyarı verilir. Tek paragraf sayıcı:
src/parsers/docx_paragraphs.py."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from docx import Document
from docx.opc.constants import CONTENT_TYPE as CT
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.packuri import PackURI
from docx.opc.part import Part
from docx.oxml import parse_xml
from docx.shared import Pt
from PIL import Image

from src.ai_local import ollama_client as oc
from src.models.schemas import ConsistencyIssueType as T
from src.parsers import docx_paragraphs as dp
from src.parsers import docx_updater as du
from src.parsers import petition_analyzer as pa

ROOT = Path(__file__).resolve().parents[1]
W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
MC = 'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"'
WPS = 'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape"'
VML = 'xmlns:v="urn:schemas-microsoft-com:vml"'
WNS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


@pytest.fixture(autouse=True)
def no_ollama(monkeypatch):
    monkeypatch.setattr(oc, "is_available", lambda *a, **k: False)


# --------------------------------------------------------------------------- #
# Belge üreticileri
# --------------------------------------------------------------------------- #


def _add_footnote(doc, par, note_id: int, text: str, part_cache: dict) -> None:
    """``par`` sonuna dipnot başvurusu ekler; footnotes.xml bölümünü (yoksa) kurar."""
    if "xml" not in part_cache:
        part_cache["xml"] = []
    part_cache["xml"].append(
        f'<w:footnote w:id="{note_id}"><w:p><w:r><w:footnoteRef/></w:r>'
        f'<w:r><w:t xml:space="preserve"> {text}</w:t></w:r></w:p></w:footnote>')
    par._p.append(parse_xml(f'<w:r {W}><w:footnoteReference w:id="{note_id}"/></w:r>'))


def _flush_footnotes(doc, part_cache: dict) -> None:
    body = "".join(part_cache.get("xml", []))
    if not body:
        return
    xml = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:footnotes {W}>'
           '<w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:footnote>'
           '<w:footnote w:type="continuationSeparator" w:id="0"><w:p><w:r><w:continuationSeparator/></w:r></w:p>'
           f'</w:footnote>{body}</w:footnotes>')
    part = Part(PackURI("/word/footnotes.xml"), CT.WML_FOOTNOTES, xml.encode("utf-8"), doc.part.package)
    doc.part.relate_to(part, RT.FOOTNOTES)


def _wrap_in_sdt(par, docpart: str | None = None) -> None:
    pr = f'<w:docPartObj><w:docPartGallery w:val="{docpart}"/></w:docPartObj>' if docpart else '<w:alias w:val="kutu"/>'
    sdt = parse_xml(f'<w:sdt {W}><w:sdtPr>{pr}</w:sdtPr><w:sdtContent/></w:sdt>')
    par._p.addprevious(sdt)
    sdt.find("{" + WNS + "}sdtContent").append(par._p)


def _add_textbox(par, text: str) -> None:
    inner = f'<w:txbxContent><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:txbxContent>'
    par._p.append(parse_xml(
        f'<w:r {W} {MC} {WPS} {VML}><mc:AlternateContent>'
        f'<mc:Choice Requires="wps"><w:drawing><wps:wsp><wps:txbx>{inner}</wps:txbx></wps:wsp></w:drawing></mc:Choice>'
        f'<mc:Fallback><w:pict><v:shape><v:textbox>{inner}</v:textbox></v:shape></w:pict></mc:Fallback>'
        '</mc:AlternateContent></w:r>'))


def _evidence_table(doc, rows: list[tuple[str, str, str]]):
    t = doc.add_table(rows=1 + len(rows), cols=3)
    for c, h in zip(t.rows[0].cells, ("Ek No.", "Belge Niteliği", "İspat Konusu")):
        c.text = h
    for r, vals in zip(t.rows[1:], rows):
        for c, v in zip(r.cells, vals):
            c.text = v
    return t


def build_regions_doc(path: Path, nums=(1, 3, 4, 5, 6, 7), delil_tablosu: bool = False, header: str | None = "Ek-9") -> Path:
    """Okuma sırası: gövde(EK-a) · tablo hücresi(b) · iç içe tablo(c) · sdt(d) · dipnot(e) · metin kutusu(f)."""
    a, b, c, d, e, f = nums
    doc = Document()
    doc.add_paragraph("DAVA DİLEKÇESİ")
    p1 = doc.add_paragraph()
    r = p1.add_run(f"Sözleşme (EK-{a})")
    r.bold = True
    p1.add_run(" ile sabittir.")
    # düzen tablosu: sol sütun başlık, sağ sütun metin; ikinci satırda birleştirilmiş hücre; iç içe tablo
    t = doc.add_table(rows=3, cols=2)
    t.rows[0].cells[0].text = "AÇIKLAMALAR"
    t.rows[0].cells[1].text = f"Fatura (EK-{b}) ibraz edilmiştir."
    merged = t.rows[1].cells[0].merge(t.rows[1].cells[1])
    merged.text = "Birleşik hücre metni"
    inner = t.rows[2].cells[1].add_table(rows=1, cols=1)
    inner.rows[0].cells[0].text = f"İç tablo ihtarname (EK-{c}) hakkındadır."
    t.rows[2].cells[0].text = "NETİCE"
    p3 = doc.add_paragraph(f"Blok içerik (EK-{d}) kanıtıdır.")
    _wrap_in_sdt(p3)
    p4 = doc.add_paragraph("Dipnotlu cümle.")
    cache: dict = {}
    _add_footnote(doc, p4, 1, f"Bkz. Ek-{e}", cache)
    p5 = doc.add_paragraph("Kutu burada: ")
    _add_textbox(p5, f"Kutuda (EK-{f}) var")
    doc.add_paragraph("Son paragraf.")
    if delil_tablosu:
        _evidence_table(doc, [("1.", "Sözleşme", "Borç"), ("2.", "Fatura", "Bedel")])
    if header:
        doc.sections[0].header.paragraphs[0].text = f"Üst bilgi {header}"
    _flush_footnotes(doc, cache)
    doc.save(str(path))
    return path


def _degisen(fix) -> dict[int, int]:
    return {k: v for k, v in fix.mapping.items() if k != v}


def texts(path: Path) -> list[str]:
    return dp.paragraph_texts(Document(str(path)))


# --------------------------------------------------------------------------- #
# Sayıcı: sıra, bölge, tekrarsızlık, delil tablosu
# --------------------------------------------------------------------------- #


def test_sayici_sira_ve_tekrarsizlik(tmp_path):
    p = build_regions_doc(tmp_path / "r.docx")
    items = dp.logical_paragraphs(Document(str(p)))
    txt = [lp.text.strip() for lp in items]
    regs = [lp.region for lp in items]
    non_empty = [t for t in txt if t]
    # her metin tam bir kez (birleştirilmiş hücre, kutu Choice/Fallback)
    assert len(non_empty) == len(set(non_empty))
    expected_order = ["DAVA DİLEKÇESİ", "Sözleşme (EK-1) ile sabittir.", "AÇIKLAMALAR", "Fatura (EK-3) ibraz edilmiştir.",
                      "Birleşik hücre metni", "NETİCE", "İç tablo ihtarname (EK-4) hakkındadır.",
                      "Blok içerik (EK-5) kanıtıdır.", "Dipnotlu cümle.", "Bkz. Ek-6", "Kutu burada:",
                      "Kutuda (EK-7) var", "Son paragraf."]
    # satır 3: önce sol hücre ("NETİCE"), sonra sağ hücredeki iç tablo
    assert non_empty == expected_order
    by = dict(zip(txt, regs))
    assert by["Fatura (EK-3) ibraz edilmiştir."] == "tablo" and by["İç tablo ihtarname (EK-4) hakkındadır."] == "tablo"
    assert by["Blok içerik (EK-5) kanıtıdır."] == "sdt"
    assert by["Bkz. Ek-6"] == "dipnot" and by["Kutuda (EK-7) var"] == "kutu"
    # dipnot dayandığı paragrafın HEMEN arkasında
    i = txt.index("Dipnotlu cümle.")
    assert txt[i + 1] == "Bkz. Ek-6"
    # ayırıcı/devam notları yok
    assert not any("separator" in t for t in txt)


def test_delil_tablosu_haric_ve_olcut(tmp_path):
    p = build_regions_doc(tmp_path / "r.docx", delil_tablosu=True)
    t = texts(p)
    assert not any(x in t for x in ("Ek No.", "Belge Niteliği", "İspat Konusu", "Borç", "Bedel"))
    q = build_regions_doc(tmp_path / "r2.docx", delil_tablosu=False)
    assert texts(q) == t                       # delil tablosu yokken de aynı liste


def test_delil_tablosu_tanima_olcutu():
    def tbl(rows):
        d = Document()
        t = d.add_table(rows=len(rows), cols=len(rows[0]))
        for r, vals in zip(t.rows, rows):
            for c, v in zip(r.cells, vals):
                c.text = v
        return d, t

    ok = [("Ek No", "Belge Niteliği", "İspat Konusu"), ("1", "x", "y")]
    d, t = tbl(ok)
    assert dp.is_evidence_table(t._tbl, d._body)
    d, t = tbl([("Sıra No.", "Ne Olduğu", "Neyi Kanıtladığı"), ("1", "x", "y")])
    assert dp.is_evidence_table(t._tbl, d._body)
    d, t = tbl([("Delil No", "Açıklama"), ("1", "x")])
    assert dp.is_evidence_table(t._tbl, d._body)
    # düzen tablosu: sol başlık, sağ sütunda uzun metin -> delil tablosu DEĞİL, okunur
    d, t = tbl([("AÇIKLAMALAR", "Davacı belge sundu (EK-2)."), ("", "")])
    assert not dp.is_evidence_table(t._tbl, d._body)
    # başlık satırı hücresi uzun metin (ek no sözcüğü geçse bile) -> delil tablosu değil
    long = "Davacının ek no 3 ile sunduğu belge hakkındaki uzun açıklama metni burada devam etmektedir."
    d, t = tbl([(long, "belge açıklaması"), ("a", "b")])
    assert not dp.is_evidence_table(t._tbl, d._body)


def test_geriye_uyum_tablosuz_belge_dizinleri_eski(tmp_path):
    """Tablo/sdt/dipnot/kutu içermeyen belgede liste doc.paragraphs ile BİREBİR aynı (oturum anahtarları bozulmaz)."""
    paths = [ROOT / "test_data" / "dilekce_ornek.docx"]
    plain = tmp_path / "plain.docx"
    d = Document()
    for i in range(6):
        d.add_paragraph(f"Paragraf {i} (EK-{i + 1})")
    d.add_paragraph("")
    d.add_paragraph("   ")
    d.save(str(plain))
    paths.append(plain)
    # yalnız delil tablosu olan belge de aynı kalır (delil tablosu sayıcı dışı)
    with_delil = tmp_path / "delil.docx"
    d = Document()
    d.add_paragraph("Metin (EK-1)")
    _evidence_table(d, [("1.", "Belge", "Konu")])
    d.add_paragraph("Son")
    d.save(str(with_delil))
    paths.append(with_delil)
    for path in paths:
        doc = Document(str(path))
        old = [pa.normalize_text(pa.paragraph_text(p)) for p in doc.paragraphs]
        assert dp.paragraph_texts(doc) == old, path.name
        assert pa.read_petition(path)[0] == old


def test_icindekiler_sdt_haric(tmp_path):
    d = Document()
    d.add_paragraph("Önce")
    toc = d.add_paragraph("Ek-1 ......... 3")
    _wrap_in_sdt(toc, docpart="Table of Contents")
    sd = d.add_paragraph("İçerik denetimi (EK-1)")
    _wrap_in_sdt(sd)
    p = tmp_path / "t.docx"
    d.save(str(p))
    assert texts(p) == ["Önce", "İçerik denetimi (EK-1)"]


def test_govde_kapsayan_blok_sdt_okunur(tmp_path):
    """Tüm gövdeyi saran içerik denetimi: eskiden hiç paragraf görünmezdi, şimdi okunur."""
    d = Document()
    ps = [d.add_paragraph(f"P{i} (EK-{i + 1})") for i in range(3)]
    sdt = parse_xml(f'<w:sdt {W}><w:sdtPr/><w:sdtContent/></w:sdt>')
    ps[0]._p.addprevious(sdt)
    for p in ps:
        sdt[1].append(p._p)
    path = tmp_path / "w.docx"
    d.save(str(path))
    assert texts(path) == ["P0 (EK-1)", "P1 (EK-2)", "P2 (EK-3)"]
    an = pa.analyze_petition(path)
    assert sorted(a.annex_number for a in an.annexes) == [1, 2, 3]


def test_satir_ici_sdt_host_paragrafta(tmp_path):
    d = Document()
    p = d.add_paragraph("Sözleşme ")
    p._p.append(parse_xml(f'<w:sdt {W}><w:sdtPr/><w:sdtContent><w:r><w:t>(EK-1)</w:t></w:r></w:sdtContent></w:sdt>'))
    path = tmp_path / "i.docx"
    d.save(str(path))
    assert texts(path) == ["Sözleşme (EK-1)"]


# --------------------------------------------------------------------------- #
# Analiz: bölgelerdeki atıflar okunur
# --------------------------------------------------------------------------- #


def test_analiz_tum_bolgelerdeki_atiflari_okur(tmp_path):
    p = build_regions_doc(tmp_path / "r.docx")
    an = pa.analyze_petition(p)
    assert sorted(a.annex_number for a in an.annexes) == [1, 3, 4, 5, 6, 7]
    assert an.paragraphs == texts(p)
    # her atıf kendi paragrafında (dizin = mantıksal paragraf dizini)
    for a in an.annexes:
        r = a.references[0]
        assert f"{a.annex_number}" in an.paragraphs[r.paragraph_index]
    # atlanan numara (2) bulundu -> numara düzeltme önerisi
    assert an.proposed_fix is not None and _degisen(an.proposed_fix) == {3: 2, 4: 3, 5: 4, 6: 5, 7: 6}
    assert T.SKIPPED_NUMBER in {i.type for i in an.issues}


def test_k4a_ust_bilgi_uyarisi_ve_metin_kutusu_okunur(tmp_path):
    p = build_regions_doc(tmp_path / "r.docx", header="Ek-9 ve Ek-10")
    notes = dp.unread_region_notes(Document(str(p)))
    assert notes == [("üst bilgi", 2)]
    an = pa.analyze_petition(p)
    uyari = [i for i in an.issues if i.type == T.UNREAD_REGION]
    assert len(uyari) == 1 and "üst bilgi" in uyari[0].message and "2" in uyari[0].message
    assert "okunmadı" in uyari[0].message
    # metin kutusu okunur: uyarı gerekmez
    assert not any("kutu" in i.message for i in uyari)
    # bilgi amaçlı: numaralandırma sorusunu tek başına tetiklemez
    q = tmp_path / "q.docx"
    d = Document()
    d.add_paragraph("Sözleşme (EK-1) ve fatura (EK-2) sunulmuştur.")
    d.sections[0].footer.paragraphs[0].text = "Dipte Ek-3 yazıyor"
    d.save(str(q))
    an2 = pa.analyze_petition(q)
    assert [i.type for i in an2.issues] == [T.UNREAD_REGION]
    assert "alt bilgi" in an2.issues[0].message
    assert not an2.needs_numbering_confirmation


def test_ust_bilgi_atifsiz_uyari_yok(tmp_path):
    d = Document()
    d.add_paragraph("Sözleşme (EK-1)")
    d.sections[0].header.paragraphs[0].text = "Av. Ahmet Yılmaz - Ek ders"
    p = tmp_path / "h.docx"
    d.save(str(p))
    assert dp.unread_region_notes(Document(str(p))) == []
    assert not [i for i in pa.analyze_petition(p).issues if i.type == T.UNREAD_REGION]


# --------------------------------------------------------------------------- #
# Okuma -> analiz -> düzeltme -> kaydet -> yeniden oku
# --------------------------------------------------------------------------- #


def test_numara_duzeltme_dongusu_tum_bolgeler(tmp_path):
    src = build_regions_doc(tmp_path / "r.docx", header=None)
    an = pa.analyze_petition(src)
    out = du.apply_numbering_fix(src, an, an.proposed_fix, tmp_path / "fixed.docx")
    t = [x.strip() for x in texts(out)]
    assert "Sözleşme (EK-1) ile sabittir." in t
    assert "Fatura (EK-2) ibraz edilmiştir." in t                 # gövde tablosu
    assert "İç tablo ihtarname (EK-3) hakkındadır." in t          # iç içe tablo
    assert "Blok içerik (EK-4) kanıtıdır." in t                   # sdt
    assert "Bkz. Ek-5" in t                                       # dipnot (kaydedilip yeniden okundu)
    assert "Kutuda (EK-6) var" in t                               # metin kutusu
    again = pa.analyze_petition(out)
    assert sorted(a.annex_number for a in again.annexes) == [1, 2, 3, 4, 5, 6]
    assert again.proposed_fix is None
    assert not {T.SKIPPED_NUMBER, T.OUT_OF_ORDER, T.DUPLICATE_NUMBER} & {i.type for i in again.issues}
    # delil tablosuna dokunulmadı (eşleme onun numaralarında yok) ve kaynak dosya değişmedi
    assert "Kutuda (EK-7) var" in texts(src)


def test_biçim_korunur_tablo_ve_dipnot(tmp_path):
    src = tmp_path / "b.docx"
    d = Document()
    d.add_paragraph("Giriş (EK-1) metni.")
    t = d.add_table(rows=1, cols=1)
    par = t.rows[0].cells[0].paragraphs[0]
    par.add_run("Hücre başı ")
    rr = par.add_run("(EK-3)")
    rr.bold = True
    rr.font.size = Pt(17)
    par.add_run(" hücre sonu")
    p2 = d.add_paragraph("Dipnotlu.")
    cache: dict = {}
    _add_footnote(d, p2, 1, "Bkz. Ek-4", cache)
    _flush_footnotes(d, cache)
    d.save(str(src))
    an = pa.analyze_petition(src)
    assert an.proposed_fix and _degisen(an.proposed_fix) == {3: 2, 4: 3}
    out = du.apply_numbering_fix(src, an, an.proposed_fix, tmp_path / "o.docx")
    doc = Document(str(out))
    cell_par = doc.tables[0].rows[0].cells[0].paragraphs[0]
    assert cell_par.text == "Hücre başı (EK-2) hücre sonu"
    run = next(r for r in cell_par.runs if "EK-2" in r.text)
    assert run.bold is True and run.font.size == Pt(17)
    assert "Bkz. Ek-3" in [x.strip() for x in texts(out)]


def test_birlesik_hucre_ayni_atif_tek_kez_degisir(tmp_path):
    src = tmp_path / "m.docx"
    d = Document()
    d.add_paragraph("Başlangıç (EK-1).")
    t = d.add_table(rows=2, cols=2)
    m = t.rows[0].cells[0].merge(t.rows[0].cells[1])
    m.text = "Birleşik (EK-3) hücre"
    t.rows[1].cells[0].text = "alt (EK-4)"
    d.save(str(src))
    an = pa.analyze_petition(src)
    out = du.apply_numbering_fix(src, an, an.proposed_fix, tmp_path / "o.docx")
    tt = texts(out)
    assert "Birleşik (EK-2) hücre" in tt and "alt (EK-3)" in tt
    assert sum("EK-2" in x for x in tt) == 1


def test_delil_tablosu_enjeksiyonu_cift_sayim_yok(tmp_path):
    src = build_regions_doc(tmp_path / "r.docx", header=None)
    an = pa.analyze_petition(src)
    out = du.inject_evidence_table(src, an.annexes, tmp_path / "inj.docx")
    assert du.has_evidence_table(out)
    again = pa.analyze_petition(out)
    assert sorted(a.annex_number for a in again.annexes) == sorted(a.annex_number for a in an.annexes)
    # enjekte edilen tablo sayıcı dışında: hücre metinleri paragraflarda yok
    assert "Ne Olduğu" not in again.paragraphs and "Neyi Kanıtladığı" not in again.paragraphs


def test_mevcut_delil_tablosu_numaralari_yine_duzelir(tmp_path):
    """Delil tablosu sayıcı dışında kalır ama _renumber_tables onu hâlâ yeniden numaralar (regresyon)."""
    src = tmp_path / "d.docx"
    d = Document()
    d.add_paragraph("Sözleşme (EK-1).")
    d.add_paragraph("Fatura (EK-3).")
    _evidence_table(d, [("1", "Sözleşme", "Borç"), ("3", "Fatura", "Bedel")])
    d.save(str(src))
    an = pa.analyze_petition(src)
    assert an.proposed_fix and an.proposed_fix.mapping.get(3) == 2
    out = du.apply_numbering_fix(src, an, an.proposed_fix, tmp_path / "o.docx")
    rows = [[c.text for c in r.cells] for r in Document(str(out)).tables[0].rows]
    assert rows[2][0] == "2"


# --------------------------------------------------------------------------- #
# Görseller: aynı dizin sözleşmesi
# --------------------------------------------------------------------------- #


def _png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (10, 20, 30)).save(buf, "PNG")
    return buf.getvalue()


def test_gorsel_dizini_mantiksal_paragraf_dizini(tmp_path):
    src = tmp_path / "g.docx"
    d = Document()
    d.add_paragraph("Giriş.")
    t = d.add_table(rows=1, cols=1)
    t.rows[0].cells[0].paragraphs[0].add_run().add_picture(io.BytesIO(_png_bytes()))
    d.add_paragraph("Alıntıya göre (EK-1) sabittir.")
    d.save(str(src))
    an = pa.analyze_petition(src, ocr_quotes=False)
    imgs = pa.docx_paragraph_images(src)
    idx = next(i for i, x in enumerate(an.paragraphs) if x == "")        # görselli hücre paragrafı
    assert list(imgs) == [idx]
    assert an.paragraphs[idx + 1].startswith("Alıntıya")


# --------------------------------------------------------------------------- #
# Oturum: eski düzenle kaydedilmiş oturum
# --------------------------------------------------------------------------- #


def test_analiz_surum_alani(tmp_path):
    p = build_regions_doc(tmp_path / "r.docx")
    an = pa.analyze_petition(p)
    assert an.paragraph_map_version == pa.PARAGRAPH_MAP_VERSION == 2
    from src.models.schemas import PetitionAnalysis

    old = PetitionAnalysis.model_validate_json(
        an.model_copy(update={"paragraph_map_version": 1}).model_dump_json())
    assert old.paragraph_map_version == 1
    legacy = an.model_dump(mode="json")
    legacy.pop("paragraph_map_version")
    assert PetitionAnalysis.model_validate(legacy).paragraph_map_version == 1   # eski kayıt = sürüm 1


def _eski_oturum_kur(tmp_path: Path, petition_builder) -> tuple[Path, Path]:
    """Dava açar, analiz eder, yabancı cevabı yazar, kaydeder ve dosyayı K4 ÖNCESİ biçime (sürüm alanı yok) çevirir."""
    import json

    from src.session import CaseSession
    from tests._session_yardim import klasor_yaz

    pet = petition_builder(tmp_path)
    klasor = klasor_yaz(tmp_path)
    oturum = CaseSession(use_llm=False, ocr=False)
    oturum.open_case(pet, klasor, output_dir=tmp_path / "cikti") if "output_dir" in CaseSession.open_case.__code__.co_varnames \
        else oturum.open_case(pet, klasor)
    oturum.analyze()
    oturum.engine.include_foreign = {(3, -1)}
    kayit = oturum.save(tmp_path / "oturum.json")
    veri = json.loads(kayit.read_text(encoding="utf-8"))
    for k in ("original_analysis", "analysis"):
        veri[k].pop("paragraph_map_version", None)           # K4 öncesi kayıtta alan yoktu
    kayit.write_text(json.dumps(veri), encoding="utf-8")
    return pet, kayit


def test_eski_oturum_tablolu_dilekce_yeniden_analiz_ve_cevaplar_sifirlanir(tmp_path):
    from src.session import PARAGRAF_DUZENI_UYARISI, CaseSession

    def kur(kok):
        return build_regions_doc(kok / "dilekce.docx")

    pet, kayit = _eski_oturum_kur(tmp_path, kur)
    yeni, uyarilar = CaseSession.load(kayit)
    assert PARAGRAF_DUZENI_UYARISI in uyarilar
    assert yeni.engine.include_foreign == set()
    assert yeni.stage.value == "analyzed"
    assert yeni.engine.original_analysis.paragraph_map_version == pa.PARAGRAPH_MAP_VERSION
    assert yeni.engine.original_analysis.paragraphs == texts(pet)       # yeni düzenle yeniden üretildi
    assert yeni.engine.current_petition == pet


def test_eski_oturum_tablosuz_dilekce_dokunulmaz(tmp_path):
    from src.session import PARAGRAF_DUZENI_UYARISI, CaseSession

    def kur(kok):
        d = Document()
        d.add_paragraph("Sözleşme (EK-1) sunulmuştur.")
        d.add_paragraph("Fatura (EK-2) sunulmuştur.")
        yol = kok / "dilekce.docx"
        d.save(str(yol))
        return yol

    pet, kayit = _eski_oturum_kur(tmp_path, kur)
    yeni, uyarilar = CaseSession.load(kayit)
    assert PARAGRAF_DUZENI_UYARISI not in uyarilar          # düzen aynı: eski anahtarlar geçerli kalır
    assert yeni.engine.include_foreign == {(3, -1)}
