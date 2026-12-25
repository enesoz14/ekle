"""Windows uzun yol (LongPathsEnabled=0, >= 260 karakter): belgeler sessizce atlanmamalı.

Yalnız yapay veri (``tmp_path``); uzun klasörler ``\\\\?\\`` ile oluşturulur ve aynı önekle silinir.
"""

from __future__ import annotations

import io
import os
import shutil
import sys
import zipfile
from pathlib import Path

import pymupdf
import pytest

from src.parsers import client_folder_indexer as cfi
from src.plat import dosya
from src.session import CaseSession
from src.ui.controller import EkleController

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows yol sınırı")


def _u(p) -> str:
    return "\\\\?\\" + os.path.abspath(p)


def _uzun_klasor(kok: Path, hedef: int = 280) -> Path:
    p = kok
    while len(str(p)) < hedef:
        p = p / ("uzun_klasor_adi_" + "x" * 30)
    os.makedirs(_u(p), exist_ok=True)
    return p


def _pdf_bayt(metin: str) -> bytes:
    with pymupdf.open() as d:
        d.new_page().insert_text((50, 72), metin)
        return d.tobytes()


def _yaz(yol: Path, veri: bytes) -> Path:
    with open(_u(yol), "wb") as f:
        f.write(veri)
    return yol


@pytest.fixture
def klasor(tmp_path):
    k = tmp_path / "muvekkil"
    k.mkdir()
    yield k
    shutil.rmtree(_u(tmp_path), ignore_errors=True)


def _uc_belge(klasor: Path) -> set[str]:
    """Kısa yol + uzun klasör yolu + yalnız dosya yolu uzun."""
    _yaz(klasor / "kisa.pdf", _pdf_bayt("Kisa yoldaki yapay belge metni"))
    _yaz(_uzun_klasor(klasor) / "derindeki.pdf", _pdf_bayt("Derin klasordeki yapay belge metni"))
    ara = klasor / "a"
    ara.mkdir()
    ad = "Kira Sözleşmesi " + "y" * (265 - len(str(ara))) + ".pdf"
    ad = ad if len(ad) <= 250 else ad[-250:]
    assert len(str(ara / ad)) >= 260 > len(str(ara))
    _yaz(ara / ad, _pdf_bayt("Uzun dosya adli yapay belge metni"))
    return {"kisa.pdf", "derindeki.pdf", ad}


def test_uzun_yoldaki_belgeler_bulunur(tmp_path, klasor):
    adlar = _uc_belge(klasor)
    sorunlar: list[str] = []
    docs = cfi.index_client_folder(klasor, tmp_path / "w", ocr=False, sorunlar=sorunlar)

    assert {d.original_name for d in docs} == adlar
    assert sorunlar == []
    for d in docs:
        assert d.errors == [] and d.page_count == 1 and "yapay belge" in d.pages[0].text
        assert len(str(d.path)) < 260 and Path(d.path).is_file()
    kisa = next(d for d in docs if d.original_name == "kisa.pdf")
    assert kisa.path == klasor / "kisa.pdf"          # kısa yolda davranış aynen


def test_uzun_yoldaki_zip_eml_ve_desteklenmeyen(tmp_path, klasor):
    derin = _uzun_klasor(klasor)
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w") as z:
        z.writestr("alt/ic_belge.pdf", _pdf_bayt("Arsiv icindeki yapay belge metni"))
    _yaz(derin / "arsiv.zip", tampon.getvalue())
    _yaz(derin / "tablo.xlsx", b"x")

    docs = cfi.index_client_folder(klasor, tmp_path / "w", ocr=False)
    assert {d.original_name for d in docs} == {"arsiv.zip", "ic_belge.pdf"}
    assert all(d.errors == [] for d in docs)
    assert [p.name for p in cfi.find_unsupported_files(klasor)] == ["tablo.xlsx"]


def test_gezilemeyen_klasor_ve_okunamayan_dosya_bildirilir(tmp_path, klasor, monkeypatch):
    (klasor / "kapali").mkdir()
    _yaz(_uzun_klasor(klasor) / "kilitli.pdf", _pdf_bayt("yapay"))
    gercek_scandir, gercek_kopya = os.scandir, dosya.kisa_kopya

    def scandir(yol="."):
        if str(yol).endswith("kapali"):
            raise PermissionError(13, "erişim yok", str(yol))
        return gercek_scandir(yol)

    def kopya(*a, **k):
        raise PermissionError(13, "erişim yok")

    monkeypatch.setattr(os, "scandir", scandir)
    monkeypatch.setattr(dosya, "kisa_kopya", kopya)
    ctl = EkleController(use_llm=False, ocr=False)
    ctl.client_folder, ctl.output_dir = klasor, tmp_path / "cikti"
    ctl._index_phase()

    assert ctl.documents == []
    ozet = ctl.unsupported_summary()
    assert "Açılamadığı" in ozet and "kapali" in ozet and "kilitli.pdf" in ozet
    assert "erişim" not in ozet and str(tmp_path) not in ozet
    monkeypatch.setattr(dosya, "kisa_kopya", gercek_kopya)


def _dilekce(yol: Path) -> Path:
    from docx import Document

    d = Document()
    d.add_paragraph("Taraflar arasında kira sözleşmesi imzalanmıştır (EK-1).")
    d.add_paragraph("DELİLLER VE EKLER")
    d.add_paragraph("EK-1: Kira Sözleşmesi")
    b = io.BytesIO()
    d.save(b)
    return _yaz(yol, b.getvalue())


@pytest.mark.parametrize("mod", ["SINGLE_MERGED", "SEPARATE_FOLDER", "BOTH", "UYAP_PACKED"])
def test_uzun_yolda_uctan_uca_cikti_ve_yeniden_acma(tmp_path, klasor, monkeypatch, mod):
    from src.models.schemas import ExportMode

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "ev"))
    derin = _uzun_klasor(klasor)
    _yaz(derin / "kira_sozlesmesi.pdf", _pdf_bayt("KIRA SOZLESMESI yapay belge"))
    dilekce = _dilekce(derin / "Dava Dilekcesi.docx")

    s = CaseSession(use_llm=False, ocr=False)
    s.open_case(dilekce, klasor)
    cikti = s.engine.output_dir
    assert cikti.is_relative_to(tmp_path / "ev" / "Documents" / "EKLE_Cikti")
    s.analyze()
    s.index_and_match()
    assert [d.original_name for d in s.engine.documents] == ["kira_sozlesmesi.pdf"]   # dilekçe ek sayılmaz
    assert any("çok uzun" in u for u in s.engine.warnings)

    s.engine.preview_pages(s.engine.matching.matches[0].id, stamped=False)
    s.export(ExportMode[mod])
    sonuc = s.engine.export_result
    assert any(cikti.rglob("*.pdf")) and sonuc is not None

    kayit = s.save()
    s2, uyarilar = CaseSession.load(kayit, EkleController(use_llm=False, ocr=False))
    assert not uyarilar
    s2.export(ExportMode[mod])
    assert os.path.isfile(_u(dilekce))


def test_uzun_cikti_klasoru_turkce_ileti(tmp_path, klasor):
    dilekce = _dilekce(klasor / "dilekce.docx")
    s = CaseSession(use_llm=False, ocr=False)
    s.open_case(dilekce, klasor, _uzun_klasor(tmp_path / "c"))
    with pytest.raises(ValueError, match="Çıktı klasörünün yolu çok uzun"):
        s.analyze()


def test_onek_ve_platform(monkeypatch):
    from src import plat

    assert dosya.onekli(r"\\sunucu\pay\a.pdf") == "\\\\?\\UNC\\sunucu\\pay\\a.pdf"
    assert dosya.onekli(r"C:\a\b.pdf") == "\\\\?\\C:\\a\\b.pdf"
    monkeypatch.setattr(plat, "_ZORLA", "mac")
    assert not dosya.uzun_mu("/a" * 200) and dosya.onekli("/a/b") == "/a/b"
    assert not dosya.cikti_klasoru_uzun_mu("/a" * 200)


@pytest.mark.parametrize("mod", ["SINGLE_MERGED", "SEPARATE_FOLDER", "BOTH", "UYAP_PACKED"])
def test_cikti_sinirda_uzun_ek_adiyla_iki_kez_yazilir(tmp_path, klasor, mod):
    """Eşik gerekçesi: izin verilen EN UZUN çıktı klasörüne gerçekten yazılabiliyor; bir karakter fazlası reddediliyor."""
    from docx import Document

    from src.models.schemas import ExportMode

    baslik = "Kira Sözleşmesi ve Ekindeki Teslim Tutanağı ile Ödeme Belgeleri"
    d = Document()
    d.add_paragraph("Taraflar arasında kira sözleşmesi imzalanmıştır (EK-1).")
    d.add_paragraph("DELİLLER VE EKLER")
    d.add_paragraph(f"EK-1: {baslik}")
    d.save(str(klasor / "dilekce.docx"))
    _yaz(klasor / "kira_sozlesmesi.pdf", _pdf_bayt("KIRA SOZLESMESI yapay belge"))

    def calistir(uzunluk: int) -> CaseSession:
        cikti = tmp_path / f"c{uzunluk}"
        while len(str(cikti)) < uzunluk:
            cikti = cikti / ("d" * min(40, max(1, uzunluk - len(str(cikti)) - 1)))
        s = CaseSession(use_llm=False, ocr=False)
        s.open_case(klasor / "dilekce.docx", klasor, cikti)
        s.analyze()
        s.index_and_match()
        return s

    deneme = calistir(150)
    sinir = dosya.EN_UZUN_YOL - deneme.engine._cikti_alt_yolu(ExportMode[mod])
    assert sinir > 180                                       # 181+ artık gereksiz yere reddedilmez
    s = calistir(sinir)
    assert len(str(s.engine.output_dir)) == sinir
    s.export(ExportMode[mod])
    s.export(ExportMode[mod])                                # .tmp.eski yedekli yeniden yazım
    assert any(s.engine.output_dir.rglob("*.pdf"))
    with pytest.raises(ValueError, match="Çıktı klasörünün yolu çok uzun"):
        calistir(sinir + 1).export(ExportMode[mod])
