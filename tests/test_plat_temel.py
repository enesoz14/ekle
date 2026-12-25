"""SIRA5P P1 — src/plat/__init__.py platform tespiti testleri."""
from __future__ import annotations

import sys

import pytest

import src.plat as plat


def test_tur_varsayilan_altin(monkeypatch):
    """_ZORLA yokken tur() eski ortak formülle birebir aynı olmalı."""
    monkeypatch.setattr(plat, "_ZORLA", None)
    beklenen = {"win32": "windows", "darwin": "mac"}.get(sys.platform, "linux")
    assert plat.tur() == beklenen
    assert plat.windows_mu() == (beklenen == "windows")
    assert plat.mac_mu() == (beklenen == "mac")
    assert plat.TURLER == ("windows", "mac", "linux")


def test_zorla_mac(monkeypatch):
    monkeypatch.setattr(plat, "_ZORLA", "mac")
    assert plat.tur() == "mac"
    assert plat.mac_mu() is True
    assert plat.windows_mu() is False


def test_zorla_windows(monkeypatch):
    monkeypatch.setattr(plat, "_ZORLA", "windows")
    assert plat.tur() == "windows"
    assert plat.windows_mu() is True
    assert plat.mac_mu() is False


def test_zorla_linux(monkeypatch):
    monkeypatch.setattr(plat, "_ZORLA", "linux")
    assert plat.tur() == "linux"
    assert plat.windows_mu() is False
    assert plat.mac_mu() is False


def test_bilinmeyen_zorla_hata(monkeypatch):
    monkeypatch.setattr(plat, "_ZORLA", "bsd")
    with pytest.raises(ValueError):
        plat.tur()


def test_zorla_monkeypatch_geri_aldi():
    """monkeypatch geri aldıktan sonra _ZORLA yine None olmalı."""
    assert plat._ZORLA is None
