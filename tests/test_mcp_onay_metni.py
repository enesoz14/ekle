"""SIRA5B B4 — onay aracı metni (onay ekranı artık var; 4.6).

`veri_gonderme_onayi_iste` çıktısındaki sorumluluk reddi `yasal_metinler.SORUMLULUK_REDDI`
ile birebir aynı olmalı ve mesaj kullanıcıyı masaüstü onay ekranına yönlendirmeli.
Yapay veri; Ollama/Tesseract gerekmez (`use_llm=False, ocr=False`).
"""

from __future__ import annotations

from pathlib import Path

from src import yasal_metinler
from src.session import CaseSession
from tests._session_yardim import dava_kur
from tests.test_mcp_okuma import arac_json, sunucu_kur


def hazir_sunucu(tmp_path: Path):
    """Yapay dilekçe/klasörle açılmış dava taşıyan sunucu."""
    dilekce, klasor = dava_kur(tmp_path)
    sunucu = sunucu_kur(CaseSession(use_llm=False, ocr=False))
    arac_json(sunucu, "dava_ac", {
        "dilekce": str(dilekce), "klasor": str(klasor), "cikti": str(tmp_path / "cikti")})
    return sunucu


def test_sorumluluk_metni_yasal_metinden(tmp_path: Path) -> None:
    """Sorumluluk reddi tek kaynaktan (`yasal_metinler`) gelir."""
    durum = arac_json(hazir_sunucu(tmp_path), "veri_gonderme_onayi_iste")
    assert durum["sorumluluk_metni"] == yasal_metinler.SORUMLULUK_REDDI


def test_mesaj_onay_ekranini_gosterir(tmp_path: Path) -> None:
    """Mesaj masaüstü onay penceresini tarif eder; 'henüz yoktur' ifadesi geçmez."""
    durum = arac_json(hazir_sunucu(tmp_path), "veri_gonderme_onayi_iste")
    mesaj = durum["mesaj"]
    assert "Dava ▸" in mesaj
    assert "MCP veri onayı" in mesaj
    assert "henüz" not in mesaj.lower()
    assert "onay dava başına bir kezdir" in mesaj.lower()


def test_dava_kimligi_sizdirilmaz(tmp_path: Path) -> None:
    """KUSUR-39: araç çıktısında dava kimliği anahtarı bulunmaz; onay verilmez."""
    durum = arac_json(hazir_sunucu(tmp_path), "veri_gonderme_onayi_iste")
    assert "dava_kimligi" not in durum
    assert durum["onayli"] is False
