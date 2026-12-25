"""Performans testleri (Y5).

Yalnızca YAPAY veri (`scripts/olc_performans.py` kodla üretir); Ollama/Tesseract gerekmez
(`use_llm=False, ocr=False`). 50 sayfalık ölçüm HER koşuda yapılır (eşik 120 sn = hedefin
2 katı); 200 (≤ 480 sn) ve 500 (≤ 1200 sn) sayfalık ölçümler yalnız `EKLE_PERF=1` iken koşar.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from scripts.olc_performans import (BELGE_SAYFASI, HEDEFLER, SAYFA_SECENEKLERI,
                                   _arg_ayristirici, olc, yaz)

# Test eşiği = hedef sürenin 2 katı (yavaş makinelerde de yeşil kalsın).
ESIK_KATI = 2
ASAMALAR = ("open", "analyze", "decide", "index", "match", "export")


@pytest.fixture(scope="module")
def sonuc50(tmp_path_factory: pytest.TempPathFactory) -> dict:
    """50 sayfalık yapay davanın uçtan uca ölçümü (modül boyunca tek kez koşar)."""
    return olc(50, tmp_path_factory.mktemp("perf50"))


def test_50_sayfa_esik_icinde(sonuc50: dict) -> None:
    """50 sayfalık uçtan uca akış hedefin 2 katının altında kalır ve tüm aşamalar ölçülür."""
    assert set(ASAMALAR) <= set(sonuc50["sureler_sn"])
    assert sonuc50["hedef_sn"] == HEDEFLER[50]
    assert sonuc50["akis_sn"] <= ESIK_KATI * HEDEFLER[50], sonuc50["sureler_sn"]
    assert sonuc50["akis_sn"] > 0


def test_50_sayfa_cikti_ve_eslesme(sonuc50: dict) -> None:
    """Üretilen yapay dava gerçekten 50 sayfa; birleşik PDF üretilmiş ve ekler eşleşmiş."""
    assert sonuc50["sayfa_hedefi"] == 50
    assert sonuc50["kaynak_sayfa"] == 50
    assert sonuc50["belge_sayisi"] == 50 // BELGE_SAYFASI
    assert sonuc50["okunan_belge"] == sonuc50["belge_sayisi"]
    assert sonuc50["ek_sayisi"] == sonuc50["belge_sayisi"]
    assert sonuc50["eslesme"] > 0
    # Çıktı, kapak/fihrist sayfaları kadar kaynaktan fazla olabilir; eksik olamaz.
    assert sonuc50["cikti_sayfa"] >= sonuc50["kaynak_sayfa"]
    assert sonuc50["use_llm"] is False and sonuc50["ocr"] is False


def test_json_cikti_dosyaya_yazilir(sonuc50: dict, tmp_path: Path) -> None:
    """Ölçüm UTF-8 JSON olarak yazılır (Türkçe karakterli yol) ve geri okunabilir."""
    metin = json.dumps(sonuc50, ensure_ascii=False)
    assert "sureler_sn" in metin

    yol = yaz(sonuc50, tmp_path / "Ölçüm ĞİŞ" / "performans.json")
    assert yol.is_file()
    okunan = json.loads(yol.read_text(encoding="utf-8"))
    assert okunan["sayfa_hedefi"] == sonuc50["sayfa_hedefi"]
    assert okunan["akis_sn"] == sonuc50["akis_sn"]
    assert not list(yol.parent.glob("*.tmp"))


def test_cli_sayfa_secenekleri() -> None:
    """Komut satırı yalnız 50/200/500 kabul eder; varsayılan 50."""
    ayristirici = _arg_ayristirici()
    assert ayristirici.parse_args([]).sayfa == 50
    for sayfa in SAYFA_SECENEKLERI:
        assert ayristirici.parse_args(["--sayfa", str(sayfa)]).sayfa == sayfa
    with pytest.raises(SystemExit):
        ayristirici.parse_args(["--sayfa", "75"])


@pytest.mark.skipif(os.environ.get("EKLE_PERF") != "1",
                    reason="200 sayfa ölçümü yalnız EKLE_PERF=1 iken koşar")
def test_200_sayfa_esik_icinde(tmp_path: Path) -> None:
    """200 sayfalık uçtan uca akış hedefin 2 katının (480 sn) altında kalır."""
    sonuc = olc(200, tmp_path / "perf200")
    assert sonuc["kaynak_sayfa"] == 200
    assert sonuc["eslesme"] > 0
    assert sonuc["akis_sn"] <= ESIK_KATI * HEDEFLER[200], sonuc["sureler_sn"]


@pytest.mark.skipif(os.environ.get("EKLE_PERF") != "1",
                    reason="500 sayfa ölçümü yalnız EKLE_PERF=1 iken koşar")
def test_500_sayfa_esik_icinde(tmp_path: Path) -> None:
    """500 sayfalık uçtan uca akış hedefin 2 katının (1200 sn) altında kalır."""
    sonuc = olc(500, tmp_path / "perf500")
    assert sonuc["kaynak_sayfa"] == 500
    assert sonuc["eslesme"] > 0
    assert sonuc["akis_sn"] <= ESIK_KATI * HEDEFLER[500], sonuc["sureler_sn"]
