"""Ağ klasörü ve uzun yol: kopmuş/taşınmış klasör anlaşılır ileti verir; uzun yoldaki dilekçe PDF'e çevrilir."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import pytest

from src.pdf_engine import dilekce_koprusu
from src.plat import dosya
from src.ui.controller import EkleController
from tests._session_yardim import dava_kur


def _ctl(dilekce, klasor, cikti) -> EkleController:
    c = EkleController(use_llm=False, ocr=False)
    c.petition, c.client_folder, c.output_dir = Path(dilekce), Path(klasor), Path(cikti)
    return c


def test_olmayan_klasor_anlasilir_ileti(tmp_path) -> None:
    dilekce, _klasor = dava_kur(tmp_path / "dava")
    c = _ctl(dilekce, tmp_path / "yok", tmp_path / "cikti")
    with pytest.raises(ValueError, match="Ek belgeler klasörü açılamıyor.*ağ klasöründeyse"):
        c.run_analysis(lambda *_a: False)
    assert not (tmp_path / "cikti").exists()


def test_olmayan_dilekce_anlasilir_ileti(tmp_path) -> None:
    dilekce, klasor = dava_kur(tmp_path / "dava")
    c = _ctl(Path(dilekce).with_name("tasindi.docx"), klasor, tmp_path / "cikti")
    with pytest.raises(ValueError, match="Dilekçe açılamıyor"):
        c.run_analysis(lambda *_a: False)


def test_tarama_sirasinda_kopan_klasor_sifir_belge_sayilmaz(tmp_path) -> None:
    dilekce, klasor = dava_kur(tmp_path / "dava")
    c = _ctl(dilekce, klasor, tmp_path / "cikti")
    c.analyze_petition()
    c.apply_decisions(False, False)
    shutil.rmtree(klasor)
    with pytest.raises(ValueError, match="Ek belgeler klasörü açılamıyor"):
        c.index_and_match()


@pytest.mark.skipif(sys.platform != "win32", reason="260 karakter sınırı yalnız Windows'ta")
def test_uzun_yoldaki_dilekce_kisa_kopyadan_cevrilir(tmp_path, monkeypatch) -> None:
    dilekce, _klasor = dava_kur(tmp_path / "dava")
    yer = tmp_path / ("a" * 100) / ("b" * 100)
    uzun = yer / Path(dilekce).name
    os.makedirs(dosya.onekli(yer))
    shutil.copy(dilekce, dosya.onekli(uzun))
    if not dosya.uzun_mu(uzun):
        pytest.skip("geçici klasör yolu kısa")
    gelen: list[Path] = []
    monkeypatch.setattr(dilekce_koprusu.legacy_petition, "convert_to_pdf",
                        lambda p, _out: gelen.append(Path(p)) or Path(p))
    dilekce_koprusu.dilekce_pdf_hazirla(uzun, tmp_path / "calisma")
    assert len(str(gelen[0])) < 260 and gelen[0].is_file()
