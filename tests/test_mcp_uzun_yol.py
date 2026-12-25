"""MCP araçları ve Windows uzun yolu: yol denetimi, dava kimliği/onay, rakamsız atıfta dürüst ileti (yapay veri)."""

from __future__ import annotations

import io
import os
import shutil
import sys
from pathlib import Path

import pytest

from src.mcp_server import araclar, onay
from src.session import CaseSession
from tests.test_mcp_okuma import arac_hatasi, arac_json, sunucu_kur
from tests.test_uzun_yol import _dilekce, _pdf_bayt, _u, _uzun_klasor, _yaz

windows = pytest.mark.skipif(sys.platform != "win32", reason="Windows yol sınırı")


@pytest.fixture
def temizle(tmp_path, monkeypatch):
    monkeypatch.delenv(onay.ONAY_ORTAM_DEGISKENI, raising=False)
    monkeypatch.delenv(araclar.IZINLI_KOKLER_DEGISKENI, raising=False)
    yield
    shutil.rmtree(_u(tmp_path), ignore_errors=True)


def _dava(tmp_path):
    klasor = _uzun_klasor(tmp_path / "muvekkil")
    dilekce = _dilekce(klasor / "Dava Dilekcesi.docx")
    _yaz(klasor / "kira_sozlesmesi.pdf", _pdf_bayt("KIRA SOZLESMESI yapay belge"))
    return dilekce, klasor


@windows
def test_uzun_dilekce_ve_klasor_kabul_edilip_taranir(tmp_path, temizle):
    dilekce, klasor = _dava(tmp_path)
    oturum = CaseSession(use_llm=False, ocr=False)
    server = sunucu_kur(oturum)
    arac_json(server, "dava_ac", {"dilekce": str(dilekce), "klasor": str(klasor), "cikti": str(tmp_path / "c")})
    arac_json(server, "dilekce_analiz")
    arac_json(server, "kararlari_tamamla", {"onayla": True})
    arac_json(server, "klasor_tara")
    assert [d.original_name for d in oturum.engine.documents] == ["kira_sozlesmesi.pdf"]
    assert oturum.engine.petition == dilekce          # özgün yol korunur


@windows
@pytest.mark.parametrize("on_ek", ["\\\\?\\", "\\\\sunucu\\pay\\"])
def test_onek_ve_ag_paylasimi_hala_reddedilir(tmp_path, temizle, on_ek):
    dilekce, klasor = _dava(tmp_path)
    server = sunucu_kur(CaseSession(use_llm=False, ocr=False))
    metin = arac_hatasi(server, "dava_ac", {"dilekce": on_ek + str(dilekce), "klasor": str(klasor)})
    assert "ağ paylaşımı ya da uzun yol öneki" in metin


@windows
def test_uzun_yolda_izinli_kok_denetimi_surer(tmp_path, temizle, monkeypatch):
    dilekce, klasor = _dava(tmp_path)
    server = sunucu_kur(CaseSession(use_llm=False, ocr=False))
    monkeypatch.setenv(araclar.IZINLI_KOKLER_DEGISKENI, str(tmp_path / "baska"))
    assert "izinli köklerin dışında" in arac_hatasi(server, "dava_ac",
                                                    {"dilekce": str(dilekce), "klasor": str(klasor)})
    monkeypatch.setenv(araclar.IZINLI_KOKLER_DEGISKENI, str(tmp_path))
    arac_json(server, "dava_ac", {"dilekce": str(dilekce), "klasor": str(klasor), "cikti": str(tmp_path / "c")})


@windows
def test_dava_kimligi_ozgun_yoldan(tmp_path, temizle):
    dilekce, klasor = _dava(tmp_path)

    def kimlik(yol, cikti):
        s = CaseSession(use_llm=False, ocr=False)
        s.open_case(yol, klasor, tmp_path / cikti)
        s.analyze()
        return onay.dava_kimligi(s.engine.petition, s.engine.client_folder)

    beklenen = onay.dava_kimligi(dilekce, klasor)
    assert kimlik(dilekce, "c1") == kimlik(dilekce, "c2") == beklenen     # çıktı klasörü onayı değiştirmez
    baska = _dilekce(klasor / "Baska Dilekce.docx")
    assert kimlik(baska, "c1") != beklenen                               # başka davanın onayı geçmez


def test_rakamsiz_atifta_tutarsizlik_yok_denmez(tmp_path, temizle, monkeypatch):
    from docx import Document

    d = Document()
    d.add_paragraph("Sözleşme ikinci ekte, ihtarname (Ek-1) olarak sunulmuştur.")
    tampon = io.BytesIO()
    d.save(tampon)
    klasor = tmp_path / "m"
    klasor.mkdir()
    dilekce = tmp_path / "dilekce.docx"
    dilekce.write_bytes(tampon.getvalue())

    server = sunucu_kur(CaseSession(use_llm=False, ocr=False))
    arac_json(server, "dava_ac", {"dilekce": str(dilekce), "klasor": str(klasor), "cikti": str(tmp_path / "c")})
    arac_json(server, "dilekce_analiz")
    monkeypatch.setenv(onay.ONAY_ORTAM_DEGISKENI, onay.dava_kimligi(dilekce, klasor))
    sorular = arac_json(server, "dilekce_analiz")["bekleyen_sorular"]
    arac_json(server, "atif_cevapla",
              {"cevaplar": [{"kimlik": q["kimlik"], "ek_mi": True} for q in sorular], "onayla": True})
    sonuc = arac_json(server, "numaralari_duzelt", {"onayla": True})
    assert sonuc["uygulandi"] is False and sonuc["duzeltme_gerekli"] is True
    assert "elle" in sonuc["mesaj"] and "tutarsızlığı yok" not in sonuc["mesaj"]
