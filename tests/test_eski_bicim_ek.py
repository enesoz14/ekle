"""Müvekkil klasöründeki .doc/.odt/.rtf ek belgeleri: indeksleme, görünümlü dönüşüm, düz metin yedeği, tek Word."""
from __future__ import annotations

import shutil
import threading
import time
import zipfile
from pathlib import Path

import pymupdf
import pytest

from src.models.schemas import FileType
from src.parsers import client_folder_indexer as ix
from src.parsers import legacy_petition as lp

pytestmark = pytest.mark.gercek_word      # dönüşüm düzeneğinin kendisi sınanır (conftest varsayılanı kapalı)

RTF = (b"{\\rtf1\\ansi\\ansicpg1254\\deff0{\\fonttbl{\\f0\\fcharset162 Arial;}}"
       b"\\f0 \\u304?HTARNAME metni yeterince uzun bir c\\'fcmle.\\par "
       b"\\trowd\\cellx3000\\cellx6000\\intbl Ek No\\cell Belge Niteli\\u287?i\\cell\\row"
       b"\\trowd\\cellx3000\\cellx6000\\intbl 1\\cell Dekont\\cell\\row\\pard Son.\\par}")


def _odt(yol: Path, metin: str, ek: str = "") -> None:
    ns = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
          'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
          'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0" '
          'xmlns:xlink="http://www.w3.org/1999/xlink"')
    with zipfile.ZipFile(yol, "w") as z:
        z.writestr("content.xml", f"<office:document-content {ns}><office:body><office:text>"
                                  f"<text:p>{metin}</text:p>{ek}</office:text></office:body></office:document-content>")


@pytest.fixture
def word_yok(monkeypatch):
    monkeypatch.setattr(lp, "word_available", lambda: False)
    monkeypatch.setattr(lp, "find_soffice", lambda: None)


def _metin(doc) -> str:
    return " ".join(p.text for p in doc.pages)


def test_word_yoksa_duz_metin_notlu_tablo_korunur(tmp_path, word_yok):
    k = tmp_path / "müvekkil klasörü"
    k.mkdir()
    (k / "ihtarname.rtf").write_bytes(RTF)
    (k / "adi doc ama rtf.doc").write_bytes(RTF)
    _odt(k / "dekont.odt", "Banka dekontu: peşinat ödemesi yapılmıştır.")
    (k / "web.doc").write_text('<html><head><meta charset="utf-8"><style>x{}</style></head><body><!--[if]>gizli'
                               '<![endif]--><p>Ekspertiz raporu ışık değeri</p></body></html>', encoding="utf-8")
    docs = {d.original_name: d for d in ix.index_client_folder(k, tmp_path / "w", ocr=False)}
    assert {d.file_type for d in docs.values()} == {FileType.RTF, FileType.DOC, FileType.ODT}
    assert all(d.page_count == 1 and d.errors == [ix.DUZ_METIN_NOTU] for d in docs.values())
    assert "Belge Niteliği" in _metin(docs["ihtarname.rtf"]) and "Dekont" in _metin(docs["ihtarname.rtf"])
    assert "İHTARNAME" in _metin(docs["adi doc ama rtf.doc"])
    assert "peşinat" in _metin(docs["dekont.odt"])
    web = _metin(docs["web.doc"])
    assert "ışık" in web and "gizli" not in web and "x{}" not in web
    assert ix.find_unsupported_files(k) == []


def test_bozuk_bos_parolali_taramayi_durdurmaz(tmp_path, monkeypatch):
    k = tmp_path / "k"
    k.mkdir()
    (k / "bos.doc").write_bytes(b"")
    (k / "bozuk.doc").write_bytes(b"\x00\x01cop" * 100)
    (k / "bozuk.odt").write_bytes(b"PK\x03\x04bozuk")
    with zipfile.ZipFile(k / "parolali.odt", "w") as z:
        z.writestr("content.xml", b"\x99" * 50)
        z.writestr("META-INF/manifest.xml", "<manifest:encryption-data/>")
    (k / "saglam.rtf").write_bytes(RTF)
    monkeypatch.setattr(lp, "word_available", lambda: False)
    monkeypatch.setattr(lp, "find_soffice", lambda: None)
    docs = {d.original_name: d for d in ix.index_client_folder(k, tmp_path / "w", ocr=False)}
    for ad in ("bos.doc", "bozuk.doc", "bozuk.odt", "parolali.odt"):
        assert docs[ad].page_count == 0 and docs[ad].errors[0].startswith("İşlenemedi:"), ad
    assert "parola" in docs["parolali.odt"].errors[0]
    assert docs["saglam.rtf"].page_count == 1


def test_zip_icindeki_rtf(tmp_path, word_yok):
    k = tmp_path / "k"
    k.mkdir()
    with zipfile.ZipFile(k / "a.zip", "w") as z:
        z.writestr("ic/ihtarname.rtf", RTF)
    docs = ix.index_client_folder(k, tmp_path / "w", ocr=False)
    assert [d.page_count for d in docs if d.file_type == FileType.RTF] == [1]


def test_dis_baglantili_belge_word_ile_acilmaz(tmp_path, monkeypatch):
    monkeypatch.setattr(lp._DonusumOturumu, "word_pdf", lambda *a: pytest.fail("Word açılmamalı"))
    rtf = tmp_path / "a.rtf"
    rtf.write_bytes(b'{\\rtf1 {\\field{\\*\\fldinst INCLUDEPICTURE "http://ornek.invalid/a.png"}} metin}')
    odt = tmp_path / "a.odt"
    _odt(odt, "metin", '<draw:frame><draw:image xlink:href="http://ornek.invalid/a.png"/></draw:frame>')
    for f in (rtf, odt):
        assert lp.dis_baglanti_var(f, lp.ek_turu(f))
        assert not lp.gorunum_pdf(f, lp.ek_turu(f), tmp_path / "x.pdf")
    temiz = tmp_path / "b.rtf"
    temiz.write_bytes(b'{\\rtf1 {\\field{\\*\\fldinst HYPERLINK "http://ornek.invalid"}} metin}')
    assert not lp.dis_baglanti_var(temiz, "rtf")


def test_zaman_asiminda_yalniz_kendi_word_kapanir_ve_yol_birakilir(tmp_path, monkeypatch):
    oldurulen, cagri = [], []
    dur = threading.Event()

    def isci(kuyruk):
        while (g := kuyruk.get()) is not None:
            cagri.append(1)
            g.kutu["pid"] = 4242
            dur.wait(5)
            g.bitti.set()

    monkeypatch.setattr(lp, "word_available", lambda: True)
    monkeypatch.setattr(lp, "find_soffice", lambda: None)
    monkeypatch.setattr(lp, "_word_isci", isci)
    monkeypatch.setattr(lp, "_sureci_kapat", oldurulen.append)
    monkeypatch.setattr(lp, "WORD_TIMEOUT", 0.2)
    k = tmp_path / "k"
    k.mkdir()
    for i in range(5):
        (k / f"{i}.rtf").write_bytes(RTF + str(i).encode())
    bas = time.time()
    docs = ix.index_client_folder(k, tmp_path / "w", ocr=False)
    dur.set()
    assert time.time() - bas < 4
    assert len(cagri) == 2 and oldurulen == [4242, 4242]      # iki zaman aşımından sonra Word bırakılır
    assert all(d.page_count == 1 and ix.DUZ_METIN_NOTU in d.errors for d in docs)


def test_kullanici_belgesi_olan_ornek_kapatilmaz():
    class Belgeler:
        Count = 1

    class Uygulama:
        Documents = Belgeler()
        Options = type("O", (), {})()
        Visible = False

        def Quit(self, **_):
            pytest.fail("kullanıcının belgesi açıkken Quit çağrılmamalı")

    app = Uygulama()
    lp._word_birak(app, {"UpdateLinksAtOpen": True})
    assert app.Visible is True and app.Options.UpdateLinksAtOpen is True


@pytest.mark.skipif(not lp.word_available(), reason="Microsoft Word yok")
def test_word_ile_gorunum_korunur_tek_ornek_ve_onbellek(tmp_path, monkeypatch):
    baslatma = []
    asil = lp._word_baslat
    monkeypatch.setattr(lp, "_word_baslat", lambda kutu: (baslatma.append(1), asil(kutu))[1])
    k = tmp_path / "müvekkil ışık klasörü"
    k.mkdir()
    (k / "ihtarname çğ.rtf").write_bytes(RTF)
    (k / "aslinda rtf.doc").write_bytes(RTF + b" ")
    _odt(k / "dekont.odt", "Banka dekontu: peşinat ödemesi yapılmıştır.")
    docs = ix.index_client_folder(k, tmp_path / "w", ocr=False)
    assert baslatma == [1]
    assert [d.errors for d in docs] == [[], [], []] and all(d.page_count == 1 for d in docs)
    rtf = next(d for d in docs if d.file_type == FileType.RTF)
    with pymupdf.open(ix.pdf_path_for(rtf, tmp_path / "w")) as pdf:
        assert "Word" in f"{pdf.metadata.get('producer')} {pdf.metadata.get('creator')}"   # düz metin yedeği değil
    yeniden = ix.index_client_folder(k, tmp_path / "w", ocr=False)
    assert baslatma == [1] and [d.page_count for d in yeniden] == [1, 1, 1]


def test_secilen_dilekce_ek_listesine_girmez_ve_bildirimler(tmp_path, word_yok):
    from src.ui.controller import EkleController

    k = tmp_path / "k"
    k.mkdir()
    (k / "dilekçe.rtf").write_bytes(RTF)
    (k / "ek.rtf").write_bytes(RTF + b" ")
    (k / "bozuk.doc").write_bytes(b"cop" * 50)
    c = EkleController(use_llm=False, ocr=False)
    c.petition, c.client_folder, c.output_dir = k / "dilekçe.rtf", k, tmp_path / "cikti"
    c._index_phase()
    assert sorted(d.original_name for d in c.documents) == ["bozuk.doc", "ek.rtf"]
    assert "bozuk.doc" in c.unsupported_summary() and "desteklenmeyen" not in c.unsupported_summary()
    assert "ek.rtf" in c.warning_summary() and "düz metin" in c.warning_summary()
