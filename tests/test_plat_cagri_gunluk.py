"""P9: günlük klasörü ve perf.json dosyasının src/plat katmanından alınması.

Windows değerleri bugünküyle birebir aynı kalmalı (ALTIN); Mac değerleri yalnız
``_ZORLA="mac"`` iken devreye girer.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from src import logging_setup, sysinfo
from src.plat import yollar


@pytest.fixture()
def mac_ev(monkeypatch, tmp_path):
    """Mac dalı için ev klasörünü geçici klasöre yönlendirir."""
    monkeypatch.setattr(yollar, "_ev", lambda: tmp_path)
    return tmp_path


def test_gelistirmede_gunluk_dizini_proje_logs():
    # (a) Geliştirme kolu: <proje>/logs — katmanla birebir aynı
    assert logging_setup.LOG_DIR == logging_setup.ROOT / "logs"
    assert logging_setup.LOG_DIR == yollar.gunluk_dizini(False)


def test_paketli_windows_perf_dosyasi_altin(monkeypatch):
    # (b) ALTIN: Windows paketli sürümde günlük klasörünün kardeşi perf.json
    monkeypatch.delenv("EKLE_PERF_FILE", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr("src.plat._ZORLA", "windows")
    assert sysinfo.perf_file() == logging_setup.LOG_DIR.parent / "perf.json"


def test_paketli_mac_perf_dosyasi(monkeypatch, mac_ev):
    # (c) Mac: ~/Library/Application Support/EKLE/perf.json
    monkeypatch.delenv("EKLE_PERF_FILE", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr("src.plat._ZORLA", "mac")
    beklenen = mac_ev / "Library" / "Application Support" / "EKLE" / "perf.json"
    assert sysinfo.perf_file() == beklenen


@pytest.mark.parametrize("tur", ["windows", "mac"])
def test_env_perf_dosyasi_her_platformda(monkeypatch, tmp_path, tur):
    # (d) EKLE_PERF_FILE geçersiz kılması iki platformda da aynı
    hedef = tmp_path / "ozel" / "perf.json"
    monkeypatch.setenv("EKLE_PERF_FILE", str(hedef))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr("src.plat._ZORLA", tur)
    assert sysinfo.perf_file() == Path(hedef)
