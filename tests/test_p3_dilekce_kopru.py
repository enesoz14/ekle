"""P3 / S27 — birleşik PDF'te dilekçeden eke köprü (İSTEĞE BAĞLI, VARSAYILAN KAPALI).

Hepsi sentetik PDF/DOCX ile çalışır (Ollama gerekmez). Word COM testleri Word kurulu değilse atlanır; kuruluysa
GERÇEKTEN dönüştürür ve Word sürecinin açık kalmadığını denetler.
"""

from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path

import pymupdf
import pytest
from docx import Document

from src import plat
from src.models.schemas import (
    AnnexReference,
    ExportConfig,
    ExportMode,
    ExportPlan,
    ExportPlanItem,
    PageVariant,
    ReferenceKind,
)
from src.parsers import legacy_petition as lp
from src.pdf_engine import dilekce_koprusu as dk
from src.pdf_engine import uyap_exporter as ux

ROOT = Path(__file__).resolve().parents[1]
ORNEK_DOCX = ROOT / "test_data" / "dilekce_ornek.docx"

# Mac'te Word yolu yoktur; ileti yalnız LibreOffice'i önerir.
LO_GEREKIR = "LibreOffice gerekir" if plat.mac_mu() else "Word ya da LibreOffice"


# --------------------------------------------------------------------------- #
# Yardımcılar
# --------------------------------------------------------------------------- #


def _pdf(path: Path, sayfalar: list[list[tuple[float, float, str]]]) -> Path:
    d = pymupdf.open()
    for satirlar in sayfalar:
        p = d.new_page()
        for x, y, t in satirlar:
            p.insert_text((x, y), t, fontsize=12)
    d.save(path)
    d.close()
    return path


def _atif(raw: str, no: int, sira: int = 0, kind=ReferenceKind.INLINE_TAG) -> tuple[int, AnnexReference]:
    return no, AnnexReference(kind=kind, raw_text=raw, annex_number=no, paragraph_index=0,
                              char_start=sira, char_end=sira + len(raw))


def _plan(tmp_path: Path, sayfalar: dict[int, int]) -> ExportPlan:
    """Her ek için tek belge: {ek no: sayfa sayısı}."""
    items = []
    for n, adet in sayfalar.items():
        pdf = _pdf(tmp_path / f"ek{n}.pdf", [[(60, 100, f"EK {n} BELGE sayfa {i + 1}")] for i in range(adet)])
        items.append(ExportPlanItem(annex_number=n, annex_title=f"Belge {n}", doc_no=1, docs_in_annex=1,
                                    variant=PageVariant.SINGLE, source_pdf=pdf, page_start=0, page_end=adet - 1))
    return ExportPlan(items=items)


DILEKCE_SAYFALARI = [
    [(60, 100, "Taraflar arasındaki sözleşme (EK-1) uyarınca borç doğmuştur."),
     (60, 130, "Fatura ekinde sunulan EK-"),
     (60, 145, "2 belgesinde görülmektedir. TEK-1 ve EK-10 ayrı şeylerdir.")],
    [(60, 100, "Makbuz Ek 3 ile ispatlanır."),
     (60, 200, "DELİLLER: EK-1 Kira Sözleşmesi"),
     (60, 220, "EK-9 başka bir belgedir.")],
]


@pytest.fixture
def senaryo(tmp_path):
    dilekce = _pdf(tmp_path / "dilekce.pdf", DILEKCE_SAYFALARI)
    plan = _plan(tmp_path, {1: 2, 2: 1, 3: 3})
    atiflar = [_atif("(EK-1)", 1, 0), _atif("EK-2", 2, 1), _atif("Ek 3", 3, 2),
               _atif("EK-1", 1, 3, ReferenceKind.EVIDENCE_LIST), _atif("EK-7", 7, 4)]
    return tmp_path, dilekce, plan, atiflar


def _cfg(tmp_path: Path, ad: str, **kw) -> ExportConfig:
    return ExportConfig(output_dir=tmp_path / ad, **kw)


def _yapi(yol: Path):
    """Yapısal parmak izi: sayfa sayısı, her sayfanın bağlantı (tür, hedef) sayısı, yer imleri."""
    with pymupdf.open(yol) as d:
        return (len(d), [len(p.get_links()) for p in d], d.get_toc(), [p.get_text() for p in d])


# --------------------------------------------------------------------------- #
# Seçenek KAPALIYKEN çıktı aynı
# --------------------------------------------------------------------------- #


def test_kapaliyken_cikti_eskisiyle_ayni(senaryo) -> None:
    tmp, dilekce, plan, atiflar = senaryo
    eski = ux.export(plan, _cfg(tmp, "eski"), petition_label="d.pdf")
    # (a) parametresiz çağrı ile (b) dilekçe verilmiş ama seçenek kapalı çağrı: aynı çıktı
    yeni = ux.export(plan, _cfg(tmp, "yeni"), petition_label="d.pdf", petition_pdf=dilekce, petition_refs=atiflar)
    assert _yapi(eski.merged_pdf) == _yapi(yeni.merged_pdf)
    assert eski.total_pages == yeni.total_pages and eski.warnings == yeni.warnings
    assert [t[1] for t in pymupdf.open(yeni.merged_pdf).get_toc()][0] == "Ekler Fihristi"
    # varsayılan yapılandırma
    assert ExportConfig(output_dir=tmp).include_petition is False


def _kimliksiz(veri: bytes) -> bytes:
    """PyMuPDF her kayıtta rastgele bir ``/ID`` yazar; bayt kıyasında yalnız o dizi maskelenir."""
    return re.sub(rb"/ID\[<[0-9A-Fa-f]*><[0-9A-Fa-f]*>\]", b"/ID[]", veri)


def test_kapaliyken_bayt_bayt_ayni(senaryo) -> None:
    """Seçenek kapalıyken (varsayılan) çıktı, eski çağrıyla BAYT BAYT aynıdır (yalnız rastgele dosya kimliği hariç)."""
    tmp, dilekce, plan, atiflar = senaryo
    a = ux.export(plan, _cfg(tmp, "a"), petition_label="d.pdf").merged_pdf.read_bytes()
    b = ux.export(plan, _cfg(tmp, "b"), petition_label="d.pdf").merged_pdf.read_bytes()
    c = ux.export(plan, _cfg(tmp, "c"), petition_label="d.pdf", petition_pdf=dilekce,
                  petition_refs=atiflar).merged_pdf.read_bytes()
    assert _kimliksiz(a) == _kimliksiz(b) == _kimliksiz(c)
    assert len(a) == len(c)


# --------------------------------------------------------------------------- #
# Seçenek AÇIKKEN
# --------------------------------------------------------------------------- #


def test_acikken_dilekce_basa_eklenir_fihrist_ve_yer_imleri_kayar(senaryo) -> None:
    tmp, dilekce, plan, atiflar = senaryo
    eski = ux.export(plan, _cfg(tmp, "eski"), petition_label="d.pdf")
    yeni = ux.export(plan, _cfg(tmp, "yeni", include_petition=True), petition_label="d.pdf",
                     petition_pdf=dilekce, petition_refs=atiflar)
    P = 2                                                            # dilekçe sayfa sayısı
    assert yeni.total_pages == eski.total_pages + P
    with pymupdf.open(eski.merged_pdf) as e, pymupdf.open(yeni.merged_pdf) as y:
        # fihrist sayfası hariç (sayfa numaraları kayar) ekler/ara kapaklar aynı sırada ve aynı metinde
        assert [p.get_text() for p in e][1:] == [p.get_text() for p in y][P + 1:]
        te, ty = e.get_toc(), y.get_toc()
        assert ty[0] == [1, "Dilekçe", 1]                                      # yer imlerinin en üstü
        assert ty[1][:2] == [1, "Ekler Fihristi"] and ty[1][2] == te[0][2] + P
        assert [(l, t, pg + P) for l, t, pg in te[1:]] == [tuple(x) for x in ty[2:]]
        # fihrist bağlantıları: aynı sayıda, hedefleri P kadar kaymış, bağlantı dikdörtgenleri aynı
        le = e[0].get_links()
        ly = y[P].get_links()
        assert len(le) == len(ly) == 3
        assert [l["page"] + P for l in le] == [l["page"] for l in ly]
        assert [l["from"] for l in le] == [l["from"] for l in ly]


def test_atif_baglantilari_dogru_ekin_ilk_sayfasina_gider(senaryo) -> None:
    tmp, dilekce, plan, atiflar = senaryo
    yeni = ux.export(plan, _cfg(tmp, "yeni", include_petition=True), petition_label="d.pdf",
                     petition_pdf=dilekce, petition_refs=atiflar)
    with pymupdf.open(yeni.merged_pdf) as y:
        toc = {t[1]: t[2] - 1 for t in y.get_toc() if t[0] == 1}          # yer imi sayfaları (0 tabanlı)
        hedef = {1: toc["EK-1 — Belge 1"], 2: toc["EK-2 — Belge 2"], 3: toc["EK-3 — Belge 3"]}
        # ara kapak var: hedef, ekin ilk blok sayfasından bir önceki sayfa (ara kapak) olmalı
        assert "EK-1" in y[hedef[1]].get_text() and "Bu ek 1 belgeden" in y[hedef[1]].get_text()
        sayfa_baglari = [[(l["page"], l["from"]) for l in y[i].get_links()] for i in range(2)]
        gidilen = sorted(pg for liste in sayfa_baglari for pg, _ in liste)
        # (EK-1) + liste EK-1 -> ek1 ; "EK-" satır sonu bölünmesi 2 dikdörtgen (ek2) ; "Ek 3" NBSP -> ek3
        assert gidilen == sorted([hedef[1], hedef[1], hedef[2], hedef[2], hedef[3]])
        # bağlantı dikdörtgeni gerçekten atıf metninin üstünde
        for i, liste in enumerate(sayfa_baglari):
            for pg, rect in liste:
                if pg == hedef[3]:
                    assert "Ek" in y[i].get_textbox(rect) and "3" in y[i].get_textbox(rect)
    s = dk.son_sonuc()
    assert (s.toplam, s.bulunan, s.bulunamayan, s.hedefsiz, s.baglanti) == (5, 4, 0, 1, 5)


def test_bulunamayan_atif_sayisi_uyariya_yalniz_sayi_olarak_girer(senaryo) -> None:
    tmp, dilekce, plan, atiflar = senaryo
    atiflar = atiflar + [_atif("(EK-2)", 2, 9)]                           # dilekçede ikinci EK-2 yok
    yeni = ux.export(plan, _cfg(tmp, "yeni", include_petition=True), petition_label="d.pdf",
                     petition_pdf=dilekce, petition_refs=atiflar)
    assert dk.son_sonuc().bulunamayan == 1
    assert any("1 ek atfı sayfada bulunamadı" in w for w in yeni.warnings)
    assert not any("sunulan" in w or "sözleşme" in w for w in yeni.warnings)      # dilekçe metni uyarıya girmez


def test_ek_sinirlari_ve_turkce_katlama() -> None:
    assert dk.katla("EK -–1") == dk.katla("EK--1") == "ek--1"
    assert dk.katla("Ek 3") == dk.katla("EK 3") == "ek3"
    assert dk.katla("İKİNCİ") == dk.katla("ikinci") == dk.katla("Ikıncı")


def test_dilekce_basa_eklenince_birlesik_pdf_ayri_klasor_ve_uyap_modunda_eklenmez(senaryo) -> None:
    tmp, dilekce, plan, atiflar = senaryo
    ayri = ux.export(plan, _cfg(tmp, "ayri", mode=ExportMode.SEPARATE_FOLDER, include_petition=True),
                     petition_pdf=dilekce, petition_refs=atiflar)
    assert ayri.merged_pdf is None
    assert any("yalnız birleşik PDF" in w for w in ayri.warnings)
    uyap = ux.export(plan, _cfg(tmp, "uyap", mode=ExportMode.UYAP_PACKED, include_petition=True),
                     petition_pdf=dilekce, petition_refs=atiflar)
    # 12.11: UYAP paketinde dilekçe AYRI dosya olarak çıktı klasörüne yazılır (ek dosyalarına eklenmez)
    assert not any("yalnız birleşik PDF" in w for w in uyap.warnings)
    assert uyap.petition_pdf is not None and uyap.petition_pdf.exists()
    for f in uyap.separate_files:
        with pymupdf.open(f) as d:
            assert "Taraflar arasındaki" not in d[0].get_text()


def test_both_modunda_dilekce_ve_boyut_siniri_mantigi(senaryo) -> None:
    """İkisi birden: birleşik PDF dilekçeyle birlikte ``_save`` sıkıştırma/sınır mantığından geçer; ayrı dosyalar
    dilekçesiz kalır."""
    tmp, dilekce, plan, atiflar = senaryo
    r = ux.export(plan, _cfg(tmp, "both", mode=ExportMode.BOTH, include_petition=True),
                  petition_pdf=dilekce, petition_refs=atiflar)
    assert r.merged_pdf is not None and not r.oversized_files
    with pymupdf.open(r.merged_pdf) as d:
        assert d.get_toc()[0][1] == "Dilekçe"
    for f in r.separate_files:
        with pymupdf.open(f) as d:
            assert all(t[1] != "Dilekçe" for t in d.get_toc())


def test_dilekce_sinir_asimi_uyarisi_calisir(senaryo) -> None:
    """Dilekçe eklenmiş birleşik PDF de UYAP sınırı uyarısına tabidir (sınır küçültülerek denenir)."""
    tmp, dilekce, plan, atiflar = senaryo
    r = ux.export(plan, _cfg(tmp, "kucuk", include_petition=True, max_file_size_mb=0.0005),
                  petition_pdf=dilekce, petition_refs=atiflar)
    assert r.oversized_files and any("UYAP sınırı" in w for w in r.warnings)


def test_bozuk_dilekce_pdf_cikti_engellemez(senaryo) -> None:
    tmp, dilekce, plan, atiflar = senaryo
    bozuk = tmp / "bozuk.pdf"
    bozuk.write_bytes(b"%PDF-1.4 bozuk")
    r = ux.export(plan, _cfg(tmp, "bozuk", include_petition=True), petition_pdf=bozuk, petition_refs=atiflar)
    assert r.merged_pdf is not None and any("açılamadığı" in w for w in r.warnings)
    with pymupdf.open(r.merged_pdf) as d:
        assert d.get_toc()[0][1] == "Ekler Fihristi"


# --------------------------------------------------------------------------- #
# Seçenek durumu ve dönüştürme yolları
# --------------------------------------------------------------------------- #


def test_secenek_durumu_pdf_udf_ve_yolsuz(monkeypatch, tmp_path) -> None:
    assert dk.secenek_durumu(tmp_path / "d.pdf") == (True, "")
    ok, neden = dk.secenek_durumu(tmp_path / "d.udf")
    assert not ok and "UDF" in neden
    ok, neden = dk.secenek_durumu(tmp_path / "d.xyz")
    assert not ok and neden
    assert dk.secenek_durumu(None)[0] is False
    monkeypatch.setattr(lp, "word_available", lambda: False)
    monkeypatch.setattr(lp, "find_soffice", lambda: None)
    ok, neden = dk.secenek_durumu(tmp_path / "d.docx")
    assert not ok and LO_GEREKIR in neden
    monkeypatch.setattr(lp, "find_soffice", lambda: "soffice")
    assert dk.secenek_durumu(tmp_path / "d.docx") == (True, "")


def test_pdf_dilekce_oldugu_gibi_kullanilir(tmp_path) -> None:
    p = _pdf(tmp_path / "d.pdf", [[(60, 100, "x")]])
    assert dk.dilekce_pdf_hazirla(p, tmp_path / "c") == p


def test_udf_ve_yolsuz_donusum_turkce_hata_verir(monkeypatch, tmp_path) -> None:
    u = tmp_path / "d.udf"
    u.write_bytes(b"PK")
    with pytest.raises(ValueError, match="UDF"):
        dk.dilekce_pdf_hazirla(u, tmp_path / "c")
    monkeypatch.setattr(lp, "word_available", lambda: False)
    monkeypatch.setattr(lp, "find_soffice", lambda: None)
    d = tmp_path / "d.docx"
    Document().save(d)
    with pytest.raises(ValueError, match=LO_GEREKIR):
        dk.dilekce_pdf_hazirla(d, tmp_path / "c")


def test_word_basarisizsa_libreoffice_denenir(monkeypatch, tmp_path) -> None:
    d = tmp_path / "d.docx"
    Document().save(d)
    cagri = []

    def word(src, out, timeout=0, pdf=False):
        cagri.append("word")
        raise RuntimeError("Word dosyayı açamadı")

    def soffice(src, out, timeout=0, fmt="docx"):
        cagri.append(f"lo:{fmt}")
        hedef = Path(out) / "d.pdf"
        hedef.write_bytes(b"%PDF")
        return hedef

    monkeypatch.setattr(lp, "word_available", lambda: True)
    monkeypatch.setattr(lp, "find_soffice", lambda: "soffice")
    monkeypatch.setattr(lp, "_convert_with_word", word)
    monkeypatch.setattr(lp, "_convert_with_soffice", soffice)
    assert lp.convert_to_pdf(d, tmp_path / "c").name == "d.pdf"
    assert cagri == ["word", "lo:pdf"]


def _word_sayisi() -> set[int]:
    return lp._winword_pids()


@pytest.mark.skipif(not lp.word_available(), reason="Microsoft Word kurulu değil")
def test_gercek_word_ile_docx_pdfe_cevrilir_ve_surec_kalmaz(tmp_path) -> None:
    once = _word_sayisi()
    pdf = dk.dilekce_pdf_hazirla(ORNEK_DOCX, tmp_path / "c")
    pid = lp._last_word_pid
    assert pdf.suffix == ".pdf" and pdf.is_file()
    with pymupdf.open(pdf) as d:
        assert len(d) >= 1 and "AÇIKLAMALAR" in d[0].get_text()
    # bu dönüşümün başlattığı Word süreci kapanmış olmalı (başkalarının Word'üne dokunulmaz)
    if pid:
        for _ in range(30):             # Quit() sonrası süreç birkaç saniyede kapanır
            cikti = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                                   capture_output=True, text=True).stdout
            if "WINWORD.EXE" not in cikti:
                break
            time.sleep(0.5)
        assert "WINWORD.EXE" not in cikti
    else:                               # süreci bilinmiyorsa sayıya bakılır (bilinirken bakılmaz: o sırada başkası Word açabilir)
        assert not (_word_sayisi() - once)


@pytest.mark.skipif(not lp.word_available(), reason="Microsoft Word kurulu değil")
def test_gercek_word_donusumu_ile_uctan_uca_baglanti(tmp_path) -> None:
    """Gerçek dilekçe (docx -> Word PDF) + dışa aktarma: atıflar bulunur ve bağlanır."""
    from src.parsers.petition_analyzer import analyze_petition

    analiz = analyze_petition(ORNEK_DOCX, use_llm=False)
    atiflar = dk.atiflari_topla(analiz)
    assert atiflar, "örnek dilekçede atıf yok"
    pdf = dk.dilekce_pdf_hazirla(ORNEK_DOCX, tmp_path / "c")
    plan = _plan(tmp_path, {a.annex_number: 1 for a in analiz.annexes})
    r = ux.export(plan, ExportConfig(output_dir=tmp_path / "o", include_petition=True), petition_pdf=pdf,
                  petition_refs=atiflar)
    s = dk.son_sonuc()
    assert s.toplam == len(atiflar) and s.bulunan >= 1 and s.baglanti >= s.bulunan
    with pymupdf.open(r.merged_pdf) as d:
        assert d.get_toc()[0][1] == "Dilekçe"


# --------------------------------------------------------------------------- #
# Denetleyici / panel / MCP
# --------------------------------------------------------------------------- #


def test_denetleyici_pdf_ve_udf_dilekce_hazirligi(tmp_path) -> None:
    from src.models.schemas import FileType, PetitionAnalysis, PetitionAnnex
    from src.ui.controller import EkleController

    c = EkleController(use_llm=False, ocr=False)
    assert c.petition_ekle is False                              # VARSAYILAN KAPALI
    pdf = _pdf(tmp_path / "d.pdf", [[(60, 100, "Sözleşme (EK-1) gereği")]])
    c.petition = c.base_petition = c.current_petition = pdf
    c.output_dir = tmp_path / "cikti"
    ref = AnnexReference(kind=ReferenceKind.INLINE_TAG, raw_text="(EK-1)", annex_number=1, paragraph_index=0,
                         char_start=0, char_end=6)
    c.analysis = PetitionAnalysis(source_path=pdf, file_type=FileType.PDF, full_text="",
                                  annexes=[PetitionAnnex(annex_number=1, title="S", references=[ref])])
    assert c.dilekce_pdf_secenegi() == (True, "")
    yol, atiflar, uyari = c._dilekce_pdf_hazirla(None)
    assert yol == pdf and len(atiflar) == 1 and uyari == []

    udf = tmp_path / "d.udf"
    udf.write_bytes(b"PK")
    c.petition = c.base_petition = c.current_petition = udf
    c._pdf_durum.clear()
    ok, neden = c.dilekce_pdf_secenegi()
    assert not ok and "UDF" in neden
    yol, atiflar, uyari = c._dilekce_pdf_hazirla(None)
    assert yol is None and atiflar == [] and "eklenmedi" in uyari[0] and "UDF" in uyari[0]


def test_export_step_imzasi_varsayilan_dilekcesiz() -> None:
    """pipeline.export_step: dilekçe parametreleri varsayılan None (mevcut çağıranlar etkilenmez)."""
    import inspect

    from src import pipeline

    imza = inspect.signature(pipeline.export_step).parameters
    assert imza["petition_pdf"].default is None and imza["petition_refs"].default is None


def test_disa_aktarma_paneli_varsayilan_kapali_ve_gri_nedeni(monkeypatch) -> None:
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    from src.ui.widgets.export_panel import ExportPanel

    _ = QApplication.instance() or QApplication([])
    p = ExportPanel()
    assert p.petition_check.isChecked() is False
    olaylar = []
    p.petitionToggled.connect(olaylar.append)
    p.set_petition_option(True, "")
    assert p.petition_check.isEnabled() and p.petition_not.isHidden()
    p.petition_check.setChecked(True)
    p.set_petition_option(False, "UDF dilekçeden PDF üretilemiyor.")
    assert not p.petition_check.isEnabled() and not p.petition_check.isChecked()      # gri + işaretsiz
    assert not p.petition_not.isHidden() and "UDF" in p.petition_not.text()
    assert olaylar == [True, False]
    p.set_petition_option(True, "", mesgul=True)
    assert not p.petition_check.isEnabled()                      # iş sürerken değiştirilemez


def test_mcp_disa_aktar_varsayilan_dilekcesiz_ve_parametre(tmp_path) -> None:
    from tests.test_mcp_yazma import arac_json, eslesmis_oturum

    oturum, server = eslesmis_oturum(tmp_path)
    y = arac_json(server, "disa_aktar", {"mod": "Tek PDF"})
    assert y["dilekce_ekle_istendi"] is False and y["dilekce_eklendi"] is False
    assert y["dilekce_baglantilari"] is None and oturum.engine.petition_ekle is False
    with pymupdf.open(oturum.engine.export_result.merged_pdf) as d:      # çıktıdaki yol onaysız maskelenir
        assert d.get_toc()[0][1] == "Ekler Fihristi"
    sayfa = y["toplam_sayfa"]

    if not (lp.word_available() or lp.find_soffice()):
        pytest.skip("Word/LibreOffice yok: dilekçe dönüşümü denenemez")
    y2 = arac_json(server, "disa_aktar", {"mod": "Tek PDF", "dilekceyi_ekle": True})
    assert y2["dilekce_ekle_istendi"] is True and y2["dilekce_eklendi"] is True
    b = y2["dilekce_baglantilari"]
    assert b["atif"] >= 1 and b["bulunan"] + b["bulunamayan"] + b["hedefsiz"] == b["atif"]
    assert y2["toplam_sayfa"] > sayfa and oturum.engine.petition_ekle is False      # çağrı sonrası kapalı
    with pymupdf.open(oturum.engine.export_result.merged_pdf) as d:
        assert d.get_toc()[0][1] == "Dilekçe"
