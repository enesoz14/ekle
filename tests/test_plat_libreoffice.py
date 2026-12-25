"""`src/plat/libreoffice.py`: ihtiyaç anında LibreOffice önerisi. Gerçek winget/kayıt defteri çalıştırılmaz."""
from __future__ import annotations

import subprocess

import pytest

from src.plat import libreoffice as lo
from src.plat import sistem


def _ortam(monkeypatch, word: bool, soffice: bool):
    monkeypatch.setattr(sistem, "word_com_kayitli", lambda: word)
    monkeypatch.setattr(lo, "soffice_var", lambda: soffice)


@pytest.mark.parametrize("ad", ["d.docx", "d.DOC", "d.rtf", "d.odt"])
def test_gerekli_uzanti_ve_ikisi_de_yoksa(monkeypatch, ad):
    _ortam(monkeypatch, word=False, soffice=False)
    assert lo.gerekli_mi(ad) is True


@pytest.mark.parametrize("ad", ["d.pdf", "d.udf", "d.txt", "dosya"])
def test_pdf_udf_ve_diger_uzantilar_gerekmez(monkeypatch, ad):
    _ortam(monkeypatch, word=False, soffice=False)
    assert lo.gerekli_mi(ad) is False


def test_word_varsa_gerekmez(monkeypatch):
    _ortam(monkeypatch, word=True, soffice=False)
    assert lo.gerekli_mi("d.docx") is False


def test_libreoffice_varsa_gerekmez(monkeypatch):
    _ortam(monkeypatch, word=False, soffice=True)
    assert lo.gerekli_mi("d.docx") is False


def test_dilekce_yoksa_gerekmez(monkeypatch):
    _ortam(monkeypatch, word=False, soffice=False)
    assert lo.gerekli_mi(None) is False
    assert lo.gerekli_mi("") is False


def test_winget_var(monkeypatch):
    monkeypatch.setattr(lo.shutil, "which", lambda ad: "C:\\winget.exe" if ad == "winget" else None)
    assert lo.winget_var() is True
    monkeypatch.setattr(lo.shutil, "which", lambda ad: None)
    assert lo.winget_var() is False


def test_kur_komutu_sessiz_calistirilir(monkeypatch):
    cagrilar = []

    def calistir(komut, zaman_asimi):
        cagrilar.append((komut, zaman_asimi))
        return 0

    monkeypatch.setattr(sistem, "sessiz_calistir", calistir)
    monkeypatch.setattr(lo, "soffice_var", lambda: True)
    assert lo.kur(zaman_asimi=99) is True
    assert cagrilar == [(["winget", "install", "--id", "TheDocumentFoundation.LibreOffice", "-e", "--silent",
                          "--accept-package-agreements", "--accept-source-agreements"], 99)]


def test_kur_sonucu_soffice_varligina_bakar(monkeypatch):
    monkeypatch.setattr(sistem, "sessiz_calistir", lambda komut, zaman_asimi: 1)
    monkeypatch.setattr(lo, "soffice_var", lambda: False)
    assert lo.kur() is False


def test_kur_zaman_asimi_ve_os_hatasi(monkeypatch):
    def yok(komut, zaman_asimi):
        raise FileNotFoundError("winget")

    monkeypatch.setattr(lo, "soffice_var", lambda: False)
    monkeypatch.setattr(sistem, "sessiz_calistir", lambda komut, zaman_asimi: None)   # zaman aşımı
    assert lo.kur(zaman_asimi=1) is False
    monkeypatch.setattr(lo, "soffice_var", lambda: True)                              # zaman aşımı ama kurulmuş
    assert lo.kur(zaman_asimi=1) is True
    monkeypatch.setattr(sistem, "sessiz_calistir", yok)
    assert lo.kur() is False


def test_sessiz_calistir_gizli_ve_cikissiz(monkeypatch):
    gorulen = {}

    def run(komut, **kw):
        gorulen.update(komut=komut, **kw)
        return subprocess.CompletedProcess(komut, 3)

    monkeypatch.setattr(sistem.subprocess, "run", run)
    monkeypatch.setattr(sistem, "gizli_surec_bayraklari", lambda: 0x08000000)
    assert sistem.sessiz_calistir(["x", "y"], 7) == 3
    assert gorulen["timeout"] == 7 and gorulen["creationflags"] == 0x08000000
    assert gorulen["stdin"] == gorulen["stdout"] == gorulen["stderr"] == subprocess.DEVNULL

    def zaman_asimi(komut, **kw):
        raise subprocess.TimeoutExpired(komut, 1)

    monkeypatch.setattr(sistem.subprocess, "run", zaman_asimi)
    assert sistem.sessiz_calistir(["x"], 1) is None


def test_indirme_adresi():
    assert lo.INDIRME_ADRESI == "https://www.libreoffice.org/download"
