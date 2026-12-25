"""Okunamayan (parolalı, bozuk, boş) dosyalar ve yazı tanıma eksikliği kullanıcıya bildirilir.

Yapay dilekçe + yapay klasör; Ollama ve Tesseract gerekmez.
"""

from __future__ import annotations

import json
import os
import zipfile
from email.message import EmailMessage
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

import pymupdf
import pytest
from PyQt6.QtWidgets import QApplication

from src.parsers import client_folder_indexer as cfi
from src.session import CaseSession
from src.ui.controller import EkleController
from tests._session_yardim import belge_pdf, dava_kur, dilekce_yaz
from tests.test_mcp_okuma import arac_json, sunucu_kur

app = QApplication.instance() or QApplication([])

METIN = ["KIRA SOZLESMESI", "Taraflar asagidaki hususlarda anlasmistir."]


def _parolali_pdf(yol: Path) -> None:
    with pymupdf.open() as d:
        d.new_page().insert_text((72, 90), "gizli metin")
        d.save(str(yol), encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="a", owner_pw="b")


def _taranmis_pdf(yol: Path) -> None:
    """Metin katmanı olmayan, yalnız görselden oluşan sayfa."""
    pix = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 300, 400), False)
    pix.clear_with(200)
    with pymupdf.open() as d:
        s = d.new_page()
        s.insert_image(s.rect, pixmap=pix)
        d.save(str(yol))


def _parolali_zip(yol: Path) -> None:
    """Girdinin "şifreli" bayrağı elle işaretlenir (zipfile şifreli arşiv yazamaz)."""
    with zipfile.ZipFile(yol, "w") as z:
        z.writestr("makbuz.pdf", b"x")
    veri = bytearray(yol.read_bytes())
    for imza, konum in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        veri[veri.index(imza) + konum] |= 1
    yol.write_bytes(bytes(veri))


def _bozuklar(klasor: Path) -> None:
    _parolali_pdf(klasor / "ekstre.pdf")
    (klasor / "sozlesme.pdf").write_bytes(b"%PDF-1.4 bozuk icerik")
    (klasor / "bos.pdf").write_bytes(b"")


def _ctl(tmp_path: Path, klasor: Path, ocr: bool = False) -> EkleController:
    ctl = EkleController(use_llm=False, ocr=ocr)
    ctl.client_folder, ctl.output_dir = klasor, tmp_path / "cikti"
    ctl._index_phase()
    return ctl


@pytest.fixture()
def klasor(tmp_path: Path) -> Path:
    k = tmp_path / "gelen"
    k.mkdir()
    belge_pdf(k / "kira.pdf", METIN)
    return k


@pytest.fixture()
def ocrsuz(monkeypatch):
    monkeypatch.setattr(cfi, "tesseract_available", lambda: False)


def test_parolali_bozuk_bos_tek_mesajda_nedeniyle(tmp_path, klasor):
    _bozuklar(klasor)
    ctl = _ctl(tmp_path, klasor)
    (mesaj,) = ctl.okunamayan_uyarilari()
    assert mesaj.startswith("3 dosya okunamadı ve eklere alınmadı: ")
    for parca in ("ekstre.pdf (parolalı)", "sozlesme.pdf (bozuk)", "bos.pdf (boş dosya)"):
        assert parca in mesaj
    assert mesaj.endswith("Parolalı dosyanın parolasız kopyasını klasöre koyup yeniden analiz edin.")
    assert "kira.pdf" not in mesaj and "İşlenemedi" not in mesaj and str(tmp_path) not in mesaj
    assert mesaj in ctl.unsupported_summary()      # çekmecede aynı cümle


def test_bozuk_resim_tekil_ve_parolasiz_oneri(tmp_path, klasor):
    (klasor / "foto.jpg").write_bytes(b"resim degil")
    (mesaj,) = _ctl(tmp_path, klasor).okunamayan_uyarilari()
    assert mesaj.startswith("1 dosya okunamadı ve eklere alınmadı: foto.jpg (bozuk). ")
    assert "Parolalı" not in mesaj


def test_cok_dosyada_ilk_besi_ve_kalan_sayisi(tmp_path, klasor):
    for i in range(7):
        (klasor / f"b{i}.pdf").write_bytes(b"")
    (mesaj,) = _ctl(tmp_path, klasor).okunamayan_uyarilari()
    assert "b4.pdf (boş dosya) +2 dosya." in mesaj and "b5.pdf" not in mesaj


def test_parolali_zip_girdisi(tmp_path, klasor):
    _parolali_zip(klasor / "ek.zip")
    (mesaj,) = _ctl(tmp_path, klasor).okunamayan_uyarilari()
    assert "ek.zip içindeki makbuz.pdf (parolalı)" in mesaj


def test_zip_ve_eposta_icindeki_atlanan_girdiler(tmp_path, klasor, monkeypatch):
    monkeypatch.setattr(cfi, "MAX_ZIP_FILE_BYTES", 2000)
    with zipfile.ZipFile(klasor / "ek.zip", "w") as z:
        z.writestr("buyuk.pdf", b"x" * 3000)
        z.writestr("tablo.xlsx", b"x")
    e = EmailMessage()
    e["Subject"] = "yapay"
    e.set_content("yapay e-posta metni")
    ic = EmailMessage()
    ic.set_content("iletilen")
    e.add_attachment(ic)          # message/rfc822: açılamayan ek
    (klasor / "posta.eml").write_bytes(bytes(e))
    metin = " ".join(_ctl(tmp_path, klasor).okunamayan_uyarilari())
    assert "ek.zip içindeki buyuk.pdf (çok büyük)" in metin
    assert "ek.zip içindeki tablo.xlsx (desteklenmeyen tür)" in metin
    assert "posta.eml içindeki" in metin


def test_okunamayan_sayfa_bildirilir(tmp_path, klasor, monkeypatch):
    _taranmis_pdf(klasor / "tarama.pdf")
    monkeypatch.setattr(cfi, "tesseract_available", lambda: True)
    monkeypatch.setattr(cfi, "ocr_isci_sayisi", lambda: 1)

    def patla(page):
        raise RuntimeError("C:\\gizli\\yol")

    monkeypatch.setattr(cfi, "ocr_page", patla)
    (mesaj,) = _ctl(tmp_path, klasor, ocr=True).okunamayan_uyarilari()
    assert "tarama.pdf (bazı sayfaları okunamadı)" in mesaj and "gizli" not in mesaj


def test_metinli_pdfte_tesseract_uyarisi_cikmaz(tmp_path, klasor, ocrsuz):
    with pymupdf.open(klasor / "kira.pdf") as d:
        d.new_page()                                  # boş ayraç sayfası taranmış belge sayılmaz
        d.save(str(klasor / "ayracli.pdf"))
    assert _ctl(tmp_path, klasor, ocr=True).okunamayan_uyarilari() == []


def test_tesseract_yokken_taranmis_pdf(tmp_path, klasor, ocrsuz):
    _taranmis_pdf(klasor / "tarama.pdf")
    ctl = _ctl(tmp_path, klasor, ocr=True)
    (mesaj,) = ctl.okunamayan_uyarilari()
    assert mesaj.startswith("Yazı tanıma bileşeni (Tesseract) kurulu değil: 1 taranmış belgenin yazısı okunamadı, "
                            "bu belge eklere kendiliğinden bağlanamaz.")
    assert mesaj in ctl.unsupported_summary()


def test_kayitli_dava_yeniden_acilinca_gorunur(tmp_path, ocrsuz):
    dilekce, klasor = dava_kur(tmp_path)
    _bozuklar(klasor)
    _taranmis_pdf(klasor / "tarama.pdf")
    oturum = CaseSession(use_llm=False, ocr=True)
    oturum.open_case(dilekce, klasor, tmp_path / "cikti")
    oturum.analyze()
    oturum.decide()
    oturum.index_and_match()
    once = oturum.engine.okunamayan_uyarilari()
    assert len(once) == 2
    yol = oturum.save()
    yeni = CaseSession(use_llm=False, ocr=True)
    yeni.load_into(yol)
    assert yeni.engine.okunamayan_uyarilari() == once


def test_bilgi_seridinin_basinda(tmp_path, ocrsuz):
    from src.ui.main_window import MainWindow

    klasor = tmp_path / "gelen"
    klasor.mkdir()
    _bozuklar(klasor)
    ctl = EkleController(use_llm=False, ocr=False)
    ctl.petition, ctl.client_folder, ctl.output_dir = dilekce_yaz(tmp_path), klasor, tmp_path / "cikti"
    ctl.run_analysis(lambda kind, ctx: False)
    win = MainWindow(ctl, poll_ollama=False, show_summary=False)
    win.refresh_all()
    assert win.bilgi_seridi.mesajlar()[0] == ctl.okunamayan_uyarilari()[0]
    win.close()


def test_mcp_okunamayanlar_onaysiz_gizli_onayli_adli(tmp_path, ocrsuz):
    from tests.test_mcp_onay import onayla

    dilekce, klasor = dava_kur(tmp_path)
    _bozuklar(klasor)
    _parolali_zip(klasor / "muvekkil_adi.zip")
    _taranmis_pdf(klasor / "tarama.pdf")
    oturum = CaseSession(use_llm=False, ocr=True)
    server = sunucu_kur(oturum)
    arac_json(server, "dava_ac", {"dilekce": str(dilekce), "klasor": str(klasor), "cikti": str(tmp_path / "c")})
    arac_json(server, "dilekce_analiz")
    oturum.decide()
    veri = arac_json(server, "klasor_tara", {"bekle_sn": 50})
    liste = veri["okunamayan_dosyalar"]
    assert sorted(o["neden"] for o in liste) == sorted(["boş dosya", "bozuk", "parolalı", "parolalı"])
    assert veri["yazi_tanima_yok_okunamayan_sayisi"] == 1
    ham = json.dumps(veri, ensure_ascii=False)
    for gizli in ("ekstre", "sozlesme.pdf", "bos.pdf", "muvekkil_adi", "makbuz", "tarama", str(tmp_path.name)):
        assert gizli not in ham, gizli
    nolar = {b["belge_no"]: b["ad"] for b in veri["belgeler"]}
    assert all(o["ad"] in nolar.values() or o["ad"].startswith("dosya_") for o in liste)

    onayla(oturum)
    adli = {o["ad"] for o in arac_json(server, "klasor_tara")["okunamayan_dosyalar"]}
    assert adli == {"ekstre.pdf", "sozlesme.pdf", "bos.pdf", "muvekkil_adi.zip içindeki makbuz.pdf"}
