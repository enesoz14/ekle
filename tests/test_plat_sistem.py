"""SIRA5P P5 — src/plat/sistem.py testleri."""
from __future__ import annotations

import subprocess
import sys

import pytest

import src.plat as plat
from src.plat import sistem


@pytest.fixture()
def windows(monkeypatch):
    monkeypatch.setattr(plat, "_ZORLA", "windows")
    yield


@pytest.fixture()
def mac(monkeypatch):
    monkeypatch.setattr(plat, "_ZORLA", "mac")
    yield


@pytest.fixture()
def linux(monkeypatch):
    monkeypatch.setattr(plat, "_ZORLA", "linux")
    yield


# ---------------------------------------------------------------- Windows

def test_gizli_bayrak_windows(windows):
    assert sistem.gizli_surec_bayraklari() == getattr(subprocess, "CREATE_NO_WINDOW", 0)


def test_klasoru_ac_windows(windows, monkeypatch, tmp_path):
    cagrilar = []

    def sahte(yol):
        cagrilar.append(yol)

    monkeypatch.setattr(sistem.os, "startfile", sahte, raising=False)
    assert sistem.klasoru_ac(tmp_path) is True
    assert cagrilar == [str(tmp_path)]


def test_klasoru_ac_windows_hata(windows, monkeypatch, tmp_path):
    def sahte(yol):
        raise OSError("açılamadı")

    monkeypatch.setattr(sistem.os, "startfile", sahte, raising=False)
    assert sistem.klasoru_ac(tmp_path) is False


def test_guncelleme_windows(windows):
    assert sistem.guncelleme_destekleniyor() is True


# ---------------------------------------------------------------- Mac

def test_gizli_bayrak_mac(mac):
    assert sistem.gizli_surec_bayraklari() == 0


def test_klasoru_ac_mac(mac, monkeypatch, tmp_path):
    cagrilar = []

    def kaydedici(argv, **kw):
        cagrilar.append((argv, kw))
        return object()

    monkeypatch.setattr(sistem.subprocess, "Popen", kaydedici)
    assert sistem.klasoru_ac(tmp_path) is True
    assert cagrilar[0][0] == ["open", str(tmp_path)]
    assert cagrilar[0][1]["stdin"] is subprocess.DEVNULL


def test_klasoru_ac_mac_hata(mac, monkeypatch, tmp_path):
    def patlayan(argv, **kw):
        raise OSError("open yok")

    monkeypatch.setattr(sistem.subprocess, "Popen", patlayan)
    assert sistem.klasoru_ac(tmp_path) is False


def test_windows_ozel_iglevler_mac_noop(mac):
    assert sistem.uygulama_kimligi_ayarla("X") is None
    assert sistem.windows_baslik_cubugu_boya(1, ((20, 0),)) is None


def test_guncelleme_mac(mac):
    assert sistem.guncelleme_destekleniyor() is False


# ---------------------------------------------------------------- Linux

def test_linux_klasoru_ac_false(linux, monkeypatch, tmp_path):
    cagrilar = []
    monkeypatch.setattr(sistem.subprocess, "Popen", lambda *a, **k: cagrilar.append((a, k)))
    monkeypatch.setattr(sistem.os, "startfile", lambda *a, **k: cagrilar.append((a, k)), raising=False)
    assert sistem.klasoru_ac(tmp_path) is False
    assert cagrilar == []


def test_linux_bayrak_ve_ozel_iglevler(linux):
    assert sistem.gizli_surec_bayraklari() == 0
    assert sistem.uygulama_kimligi_ayarla("X") is None
    assert sistem.windows_baslik_cubugu_boya(1, ((20, 0),)) is None
    assert sistem.guncelleme_destekleniyor() is True


# ---------------------------------------------------------------- kisayol

def test_kisayol_windows_altin(windows):
    assert sistem.kisayol("Son değiştirmeyi geri alır (Ctrl+Z)") == "Son değiştirmeyi geri alır (Ctrl+Z)"
    assert sistem.kisayol("Ctrl+Z") == "Ctrl+Z"
    assert sistem.kisayol("Seçili belgeler birlikte sürüklenir (çoklu seçim: Ctrl/Shift ya da kutu)") == \
        "Seçili belgeler birlikte sürüklenir (çoklu seçim: Ctrl/Shift ya da kutu)"
    assert sistem.kisayol("Uzaklaştır (Ctrl+tekerlek aşağı)") == "Uzaklaştır (Ctrl+tekerlek aşağı)"
    assert sistem.kisayol("Yakınlaştır (Ctrl+tekerlek yukarı)") == "Yakınlaştır (Ctrl+tekerlek yukarı)"


def test_kisayol_mac(mac):
    assert sistem.kisayol("Son değiştirmeyi geri alır (Ctrl+Z)") == "Son değiştirmeyi geri alır (⌘Z)"
    assert sistem.kisayol("Ctrl+Z") == "⌘Z"
    assert sistem.kisayol("Seçili belgeler birlikte sürüklenir (çoklu seçim: Ctrl/Shift ya da kutu)") == \
        "Seçili belgeler birlikte sürüklenir (çoklu seçim: ⌘/Shift ya da kutu)"
    assert sistem.kisayol("Uzaklaştır (Ctrl+tekerlek aşağı)") == "Uzaklaştır (⌘+tekerlek aşağı)"
    assert sistem.kisayol("Yakınlaştır (Ctrl+tekerlek yukarı)") == "Yakınlaştır (⌘+tekerlek yukarı)"


def test_kisayol_linux_degismez(linux):
    assert sistem.kisayol("Ctrl+Z") == "Ctrl+Z"


# ---------------------------------------------------------------- modül sınırları

def test_qt_ve_ag_yok():
    kaynak = open(sistem.__file__, encoding="utf-8").read()
    for yasak in ("PyQt6", "requests", "urllib", "httpx", "socket", "import http"):
        assert yasak not in kaynak, yasak
