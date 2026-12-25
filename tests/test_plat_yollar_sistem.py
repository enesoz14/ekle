"""SIRA5P P4 — yollar.py ikililer, yasak sistem kökleri ve örnek yol testleri."""
from __future__ import annotations

import os
import sys
from pathlib import Path, PurePosixPath

import pytest

import src.plat as plat
from src.plat import yollar

# araclar.py:57-59'un testteki AYNEN kopyası (ALTIN döngü için)
_SISTEM_KLASOR_DEGISKENLERI = ("SystemRoot", "WINDIR", "ProgramFiles", "ProgramFiles(x86)",
                               "ProgramW6432", "CommonProgramFiles", "CommonProgramFiles(x86)",
                               "ProgramData")


def _eski_sistem_kokleri(ortam) -> list:
    kokenler = []
    for degisken in _SISTEM_KLASOR_DEGISKENLERI:
        ham = (ortam.get(degisken) or "").strip()
        if ham:
            kokenler.append(Path(ham))
    return kokenler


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

def test_tesseract_yolu_windows(windows):
    assert yollar.tesseract_yolu() == r"C:\Program Files\Tesseract-OCR\tesseract.exe"


def test_yasak_kokler_sahte_ortam(windows, tmp_path):
    ortam = {
        "SystemRoot": r"C:\Windows",
        "WINDIR": r"  C:\WINNT  ",
        "ProgramFiles": r"C:\Program Files",
        "ProgramFiles(x86)": "",
        "ProgramW6432": "   ",
        "CommonProgramFiles": r"C:\Program Files\Common Files",
        "ProgramData": r"C:\ProgramData",
    }
    assert yollar.yasak_sistem_kokleri(ortam) == _eski_sistem_kokleri(ortam)
    assert len(yollar.yasak_sistem_kokleri(ortam)) == 5


def test_yasak_kokler_os_environ(windows):
    assert yollar.yasak_sistem_kokleri() == _eski_sistem_kokleri(os.environ)
    assert yollar.yasak_sistem_kokleri(None) == _eski_sistem_kokleri(os.environ)


def test_ornek_yol_windows(windows):
    assert yollar.ornek_yol("Dava") == "C:\\Dava"
    assert yollar.ornek_yol("Dava", "klasör") == "C:\\Dava\\klasör"


def test_yerel_yol_istegi_windows(windows):
    assert yollar.yerel_yol_istegi() == "Sürücü harfli yerel bir yol verin"


def test_ollama_adaylari_windows(windows, monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    adaylar = yollar.ollama_ikili_adaylari()
    assert adaylar == [tmp_path / "Programs" / "Ollama" / "ollama.exe"]
    kok = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    assert adaylar == [Path(kok) / "Programs" / "Ollama" / "ollama.exe"]

    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    beklenen = Path(os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")) / "Programs" / "Ollama" / "ollama.exe"
    assert yollar.ollama_ikili_adaylari() == [beklenen]


# ---------------------------------------------------------------- Mac: tesseract

def test_mac_tesseract_yoksa_ilk_aday(mac, monkeypatch, tmp_path):
    birinci = tmp_path / "yok1" / "tesseract"
    ikinci = tmp_path / "yok2" / "tesseract"
    monkeypatch.setattr(yollar, "_MAC_TESSERACT_ADAYLARI", (str(birinci), str(ikinci)))
    monkeypatch.setattr(yollar.shutil, "which", lambda ad: None)
    assert yollar.tesseract_yolu() == str(birinci)


def test_mac_tesseract_ikinci_aday_var(mac, monkeypatch, tmp_path):
    birinci = tmp_path / "yok1" / "tesseract"
    ikinci = tmp_path / "var2" / "tesseract"
    ikinci.parent.mkdir(parents=True)
    ikinci.write_text("", encoding="utf-8")
    monkeypatch.setattr(yollar, "_MAC_TESSERACT_ADAYLARI", (str(birinci), str(ikinci)))
    monkeypatch.setattr(yollar.shutil, "which", lambda ad: None)
    assert yollar.tesseract_yolu() == str(ikinci)


def test_mac_tesseract_which_bulur(mac, monkeypatch, tmp_path):
    birinci = tmp_path / "yok1" / "tesseract"
    ikinci = tmp_path / "var2" / "tesseract"
    ikinci.parent.mkdir(parents=True)
    ikinci.write_text("", encoding="utf-8")
    monkeypatch.setattr(yollar, "_MAC_TESSERACT_ADAYLARI", (str(birinci), str(ikinci)))
    monkeypatch.setattr(yollar.shutil, "which", lambda ad: str(ikinci))
    assert yollar.tesseract_yolu() == str(ikinci)


def test_mac_tesseract_paket_ici(mac, monkeypatch, tmp_path):
    exe = tmp_path / "EKLE.app" / "Contents" / "MacOS" / "EKLE"
    ic = tmp_path / "EKLE.app" / "Contents" / "Resources" / "bin" / "tesseract"
    ic.parent.mkdir(parents=True)
    ic.write_text("", encoding="utf-8")
    monkeypatch.setattr(yollar, "_MAC_TESSERACT_ADAYLARI", (str(tmp_path / "yok1"), str(tmp_path / "yok2")))
    monkeypatch.setattr(yollar.shutil, "which", lambda ad: None)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    assert yollar.tesseract_yolu() == str(ic)


# ---------------------------------------------------------------- Mac: kökler, örnek yol

def test_mac_yasak_kokler(mac, tmp_path):
    kokler = yollar.yasak_sistem_kokleri()
    assert Path("/System") in kokler
    assert Path("/Applications") in kokler
    assert Path("/usr") in kokler
    assert yollar.mac_veri_dizini() in kokler
    assert tmp_path / "Library" / "Application Support" / "EKLE" in kokler

    sinanan = PurePosixPath("/private/var/folders/ab/T/x")
    for kok in kokler:
        assert not sinanan.is_relative_to(PurePosixPath(kok.as_posix())), kok


def test_mac_ornek_yol_ve_istek(mac):
    assert yollar.ornek_yol("Dava") == "/Users/kullanici/Dava"
    assert yollar.ornek_yol("Dava", "klasör") == "/Users/kullanici/Dava/klasör"
    assert yollar.yerel_yol_istegi() == "Yerel bir yol verin"


def test_mac_ollama_adaylari(mac, tmp_path):
    adaylar = yollar.ollama_ikili_adaylari()
    assert adaylar[0].as_posix() == "/Applications/Ollama.app/Contents/Resources/ollama"
    assert adaylar[1] == tmp_path / "Applications" / "Ollama.app" / "Contents" / "Resources" / "ollama"
    assert adaylar[2].as_posix() == "/opt/homebrew/bin/ollama"
    assert adaylar[3].as_posix() == "/usr/local/bin/ollama"
    assert len(adaylar) == 4
