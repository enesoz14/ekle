"""SIRA5P P3 — yollar.py MCP komutu ve istemci tabanları testleri."""
from __future__ import annotations

import os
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


# ---------------------------------------------------------------- sabitler

def test_sabitler():
    assert yollar.MCP_EXE_ADI == "EKLE-mcp.exe"
    assert yollar.MASAUSTU_EXE_ADI == "EKLE.exe"
    assert yollar.MAC_CALISTIRILABILIR == Path("/Applications/EKLE.app/Contents/MacOS/EKLE")
    assert yollar.ISTEMCI_TABANLARI == ("UYGULAMA_VERISI", "EV")


# ---------------------------------------------------------------- Windows (ALTIN)

def test_kurulum_mcp_yolu_yerel_veri(windows):
    yol = r"C:\Kullanici\AppData\Local"
    assert yollar.kurulum_mcp_yolu(yol) == Path(yol) / "Programs" / "EKLE" / "EKLE-mcp.exe"


def test_kurulum_mcp_yolu_localappdata(windows, monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lad"))
    beklenen = Path(os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")) / "Programs" / "EKLE" / yollar.MCP_EXE_ADI
    assert yollar.kurulum_mcp_yolu() == beklenen


def test_kurulum_mcp_yolu_localappdata_yok(windows, monkeypatch):
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    beklenen = Path(os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")) / "Programs" / "EKLE" / yollar.MCP_EXE_ADI
    assert yollar.kurulum_mcp_yolu() == beklenen


def test_kurulum_mcp_yolu_localappdata_bos(windows, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", "")
    beklenen = Path(os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")) / "Programs" / "EKLE" / yollar.MCP_EXE_ADI
    assert yollar.kurulum_mcp_yolu() == beklenen


def test_donmus_mcp_komutu_windows(windows, tmp_path):
    exe = str(tmp_path / "P" / "EKLE.exe")
    assert yollar.donmus_mcp_komutu(exe) == str(Path(exe).with_name("EKLE-mcp.exe"))


def test_donmus_masaustu_komutu_windows(windows, tmp_path):
    exe = str(tmp_path / "P" / "EKLE-mcp.exe")
    assert yollar.donmus_masaustu_komutu(exe) == str(Path(exe).with_name("EKLE.exe"))


def test_istemci_tabani_windows(windows, tmp_path):
    ad = str(tmp_path / "ad")
    ev = str(tmp_path / "ev")
    assert yollar.istemci_tabani("UYGULAMA_VERISI", {"APPDATA": ad}) == Path(ad)
    assert yollar.istemci_tabani("EV", {"USERPROFILE": ev}) == Path(ev)
    assert yollar.istemci_tabani("UYGULAMA_VERISI", {}) is None
    assert yollar.istemci_tabani("EV", {"USERPROFILE": ""}) is None


def test_istemci_tabani_ortam_none_windows(windows, monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path / "ad"))
    monkeypatch.delenv("USERPROFILE", raising=False)
    assert yollar.istemci_tabani("UYGULAMA_VERISI") == tmp_path / "ad"
    assert yollar.istemci_tabani("EV") is None


# ---------------------------------------------------------------- Mac

def test_kurulum_mcp_yolu_mac(mac):
    assert yollar.kurulum_mcp_yolu().as_posix() == "/Applications/EKLE.app/Contents/MacOS/EKLE"
    assert yollar.kurulum_mcp_yolu(r"C:\yok").as_posix() == "/Applications/EKLE.app/Contents/MacOS/EKLE"


def test_donmus_komutlari_mac(mac, tmp_path):
    x = str(tmp_path / "EKLE.app" / "Contents" / "MacOS" / "EKLE")
    assert yollar.donmus_mcp_komutu(x) == x
    assert yollar.donmus_masaustu_komutu(x) == x


def test_istemci_tabani_mac(mac, tmp_path):
    ev = str(tmp_path)
    assert yollar.istemci_tabani("UYGULAMA_VERISI", {"HOME": ev}) == tmp_path / "Library" / "Application Support"
    assert yollar.istemci_tabani("EV", {"HOME": ev}) == tmp_path
    assert yollar.istemci_tabani("UYGULAMA_VERISI", {"APPDATA": "x"}) is None
    assert yollar.istemci_tabani("EV", {"HOME": ""}) is None


# ---------------------------------------------------------------- iki platform

@pytest.mark.parametrize("zorla", ["windows", "mac", "linux"])
def test_bilinmeyen_taban_hata(monkeypatch, zorla):
    monkeypatch.setattr(plat, "_ZORLA", zorla)
    with pytest.raises(ValueError):
        yollar.istemci_tabani("BASKA", {"HOME": "/x", "APPDATA": "x", "USERPROFILE": "x"})
