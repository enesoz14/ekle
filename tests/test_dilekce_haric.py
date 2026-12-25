"""E5 (3.6 gözlemi) — dilekçenin kendisi "açıkta kalan belge" olarak görünmemeli.

Yapay dava (`tests/_session_yardim.py`); Ollama/Tesseract gerekmez (`use_llm=False, ocr=False`).
Dilekçe müvekkil klasörünün içindeyse indekslenmemeli; aynı adlı başka klasördeki dosya etkilenmemeli.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import pytest

from src.plat.dosya import yol_anahtari
from src.ui.controller import EkleController
from tests._session_yardim import dava_kur


def _denetleyici(kok: Path, dilekce: Path, klasor: Path) -> EkleController:
    """Arayüzün dosya seçiminde yaptığı gibi denetleyici alanlarını doldurur."""
    ctl = EkleController(use_llm=False, ocr=False)
    ctl.petition, ctl.client_folder = dilekce, klasor
    ctl.output_dir = Path(kok) / "cikti"
    return ctl


def _cikti(ctl: EkleController):
    """Analiz + kararlar + indeksleme/eşleştirme (gerçek yol, canlı çağrı yok)."""
    rapor = ctl.run_analysis(lambda tur, baglam: False)
    return rapor, [d.original_name for d in ctl.documents]


# --------------------------------------------------------------------------- #
# 1) Dilekçe klasörün içinde → belge listesine ve çekmeceye girmemeli
# --------------------------------------------------------------------------- #
def test_dilekce_klasordeyse_listeye_girmez(tmp_path: Path) -> None:
    kok = tmp_path / "icerde"
    dilekce, klasor = dava_kur(kok)
    # Dilekçenin bir kopyası müvekkil klasörünün içinde (3.6 gözlemi)
    kopya = klasor / dilekce.name
    shutil.copy2(dilekce, kopya)

    ctl = _denetleyici(kok, kopya, klasor)
    rapor, adlar = _cikti(ctl)

    assert dilekce.name not in adlar                       # dilekçe indekslenmedi
    assert len(adlar) == 4                                 # 4 yapay belge (klasörde 5 dosya var)
    assert all(u.filename != dilekce.name for u in rapor.unmatched_documents)
    assert all(ctl.doc_by_id(u.document_id).original_name != dilekce.name
               for u in rapor.unmatched_documents)


def test_dilekce_klasordeyse_eslesme_sayisi_ayni(tmp_path: Path) -> None:
    """Dilekçesiz klasörle aynı belge/eşleşme sayısı (dilekçe yok sayılıyor)."""
    icerde, disarda = tmp_path / "icerde", tmp_path / "disarda"
    d1, k1 = dava_kur(icerde)
    shutil.copy2(d1, k1 / d1.name)
    ctl1 = _denetleyici(icerde, k1 / d1.name, k1)
    rapor1, adlar1 = _cikti(ctl1)

    d2, k2 = dava_kur(disarda)          # dilekçe klasörün dışında
    ctl2 = _denetleyici(disarda, d2, k2)
    rapor2, adlar2 = _cikti(ctl2)

    assert sorted(adlar1) == sorted(adlar2)
    assert len(rapor1.matches) == len(rapor2.matches)
    assert len(rapor1.unmatched_documents) == len(rapor2.unmatched_documents)
    assert rapor1.unmatched_annexes == rapor2.unmatched_annexes


# --------------------------------------------------------------------------- #
# 2) Dilekçe klasör dışında → değişiklik yok
# --------------------------------------------------------------------------- #
def test_dilekce_klasor_disindaysa_degisiklik_yok(tmp_path: Path) -> None:
    kok = tmp_path / "disarida"
    dilekce, klasor = dava_kur(kok)      # dilekçe kok/dilekce.docx, belgeler kok/gelen altında

    ctl = _denetleyici(kok, dilekce, klasor)
    rapor, adlar = _cikti(ctl)

    assert len(adlar) == 4
    assert dilekce.name not in adlar
    assert rapor.unmatched_documents is not None


# --------------------------------------------------------------------------- #
# 3) Aynı adlı başka alt klasör dosyası etkilenmez
# --------------------------------------------------------------------------- #
def test_ayni_adli_alt_klasor_dosyasi_etkilenmez(tmp_path: Path) -> None:
    kok = tmp_path / "altklasor"
    dilekce, klasor = dava_kur(kok)
    kopya = klasor / dilekce.name                  # klasör kökünde dilekçe
    shutil.copy2(dilekce, kopya)
    alt = klasor / "alt"                           # aynı adlı dosya başka alt klasörde
    alt.mkdir()
    alt_kopya = alt / dilekce.name
    shutil.copy2(dilekce, alt_kopya)

    ctl = _denetleyici(kok, kopya, klasor)
    _cikti(ctl)

    yollar = {str(Path(d.path)) for d in ctl.documents}
    assert str(alt_kopya) in yollar                # alt klasördeki aynı adlı dosya indekslendi
    assert str(kopya) not in yollar                # dilekçenin kendisi indekslenmedi
    assert len(ctl.documents) == 5                 # 4 yapay belge + alt klasördeki kopya


@pytest.mark.skipif(sys.platform not in ("win32", "darwin"), reason="Windows/Mac (APFS) dosya yolu büyük/küçük harf duyarsızlığı")
def test_buyuk_kucuk_harf_farki_esit_sayilir(tmp_path: Path) -> None:
    """Dilekçe yolu farklı harf büyüklüğüyle verilse de eşit kabul edilir (Windows)."""
    kok = tmp_path / "harf"
    dilekce, klasor = dava_kur(kok)
    kopya = klasor / dilekce.name
    shutil.copy2(dilekce, kopya)
    farkli = klasor / dilekce.name.upper()
    assert yol_anahtari(str(farkli)) == yol_anahtari(str(kopya))

    ctl = _denetleyici(kok, kopya, klasor)
    ctl.petition = farkli                     # analiz: yol var olan dosyayı göstermeli
    ctl.petition = kopya if not farkli.is_file() else farkli
    _cikti(ctl)

    adlar = [d.original_name for d in ctl.documents]
    assert len(adlar) == 4                     # dilekçe yine indekslenmedi
