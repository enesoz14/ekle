"""SIRA5P P2 — src/plat/yollar.py uygulama dizinleri testleri (ALTIN: eski ifadeler aynen kopya)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

import src.plat as plat
from src.plat import yollar


@pytest.fixture()
def windows(monkeypatch):
    monkeypatch.setattr(plat, "_ZORLA", "windows")
    yield


@pytest.fixture()
def mac(monkeypatch, tmp_path):
    monkeypatch.setattr(plat, "_ZORLA", "mac")
    monkeypatch.setattr(yollar, "_ev", lambda: tmp_path)
    yield tmp_path


# ---------------------------------------------------------------- Windows (ALTIN)

def test_gunluk_dizini_donmus_localappdata_var(windows, monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lad"))
    beklenen = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "EKLE" / "logs"
    assert yollar.gunluk_dizini(True) == beklenen


def test_gunluk_dizini_donmus_localappdata_yok(windows, monkeypatch):
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    beklenen = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "EKLE" / "logs"
    assert yollar.gunluk_dizini(True) == beklenen


def test_gunluk_dizini_donmus_localappdata_bos(windows, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", "")
    beklenen = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "EKLE" / "logs"
    assert yollar.gunluk_dizini(True) == beklenen


def test_gunluk_dizini_donmus_degil(windows, monkeypatch):
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    from src import logging_setup
    assert yollar.gunluk_dizini(False) == logging_setup.ROOT / "logs"
    assert yollar.gunluk_dizini() == logging_setup.ROOT / "logs"


def test_gunluk_dizini_donmus_none_frozen(windows, monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lad"))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert yollar.gunluk_dizini() == Path(str(tmp_path / "lad")) / "EKLE" / "logs"


def test_onay_dizini_windows(monkeypatch, windows, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lad"))
    beklenen = Path(os.environ.get("LOCALAPPDATA") or str(Path.home())) / "EKLE" / "mcp_onay"
    assert yollar.onay_dizini() == beklenen

    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    beklenen = Path(os.environ.get("LOCALAPPDATA") or str(Path.home())) / "EKLE" / "mcp_onay"
    assert yollar.onay_dizini() == beklenen == Path.home() / "EKLE" / "mcp_onay"

    monkeypatch.setenv("LOCALAPPDATA", "")
    beklenen = Path(os.environ.get("LOCALAPPDATA") or str(Path.home())) / "EKLE" / "mcp_onay"
    assert yollar.onay_dizini() == beklenen == Path.home() / "EKLE" / "mcp_onay"


def test_ayar_dizini_windows(monkeypatch, windows, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lad"))
    beklenen = Path(os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")) / "EKLE"
    assert yollar.ayar_dizini() == beklenen

    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    beklenen = Path(os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")) / "EKLE"
    assert yollar.ayar_dizini() == beklenen == Path.home() / "AppData" / "Local" / "EKLE"

    monkeypatch.setenv("LOCALAPPDATA", "")
    beklenen = Path(os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")) / "EKLE"
    assert yollar.ayar_dizini() == beklenen


def test_perf_dosyasi_windows(windows, tmp_path):
    assert yollar.donmus_perf_dosyasi(tmp_path / "a" / "logs") == tmp_path / "a" / "perf.json"


def test_proje_koku_ve_kaynak_yolu(windows):
    from src.parsers import client_folder_indexer
    assert yollar.proje_koku() == client_folder_indexer.PROJECT_ROOT
    assert yollar.kaynak_yolu("tessdata") == client_folder_indexer.PROJECT_ROOT / "tessdata"
    assert yollar.kaynak_yolu("a", "b") == client_folder_indexer.PROJECT_ROOT / "a" / "b"


# ---------------------------------------------------------------- Mac

def test_mac_gunluk_dizini(mac, monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lad_etkisiz"))
    assert yollar.gunluk_dizini(True) == tmp_path / "Library" / "Logs" / "EKLE"
    from src import logging_setup
    assert yollar.gunluk_dizini(False) == logging_setup.ROOT / "logs"


def test_mac_gunluk_dizini_frozen_none(mac, monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert yollar.gunluk_dizini() == tmp_path / "Library" / "Logs" / "EKLE"


def test_mac_veri_dizini_ve_turevleri(mac, monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lad_etkisiz"))
    veri = tmp_path / "Library" / "Application Support" / "EKLE"
    assert yollar.mac_veri_dizini() == veri
    assert yollar.donmus_perf_dosyasi(tmp_path / "a" / "logs") == veri / "perf.json"
    assert yollar.onay_dizini() == veri / "mcp_onay"
    assert yollar.ayar_dizini() == veri


def test_mac_kaynak_yolu_proje_kokunde(mac):
    from src.parsers import client_folder_indexer
    assert yollar.kaynak_yolu("tessdata") == client_folder_indexer.PROJECT_ROOT / "tessdata"
