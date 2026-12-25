"""SIRA5P P7 — src/plat/donanim.py testleri."""
from __future__ import annotations

import ctypes
import sys

import pytest

import src.plat as plat
from src.plat import donanim

_VM_STAT = ("Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
            "Pages free:                               10000.\n"
            "Pages active:                            200000.\n"
            "Pages inactive:                          150000.\n"
            "Pages speculative:                         5000.\n"
            "Pages wired down:                         90000.\n")


class _SahteCalistir:
    """argv demetini çıktı sözlüğünde arar; bilinmeyen komut None döner."""

    def __init__(self, cevaplar=None):
        self.cevaplar = {tuple(k): v for k, v in (cevaplar or {}).items()}
        self.cagrilar = []

    def __call__(self, argv):
        self.cagrilar.append(list(argv))
        return self.cevaplar.get(tuple(argv))


@pytest.fixture()
def mac(monkeypatch):
    monkeypatch.setattr(plat, "_ZORLA", "mac")
    yield


@pytest.fixture()
def windows(monkeypatch):
    monkeypatch.setattr(plat, "_ZORLA", "windows")
    yield


@pytest.fixture()
def linux(monkeypatch):
    monkeypatch.setattr(plat, "_ZORLA", "linux")
    yield


# Eski Windows okumaları (ALTIN kopya)
class _EskiMemStatus(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def _eski_bellek():
    st = _EskiMemStatus()
    st.dwLength = ctypes.sizeof(_EskiMemStatus)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
        return st
    return None


def _eski_cpu_adi() -> str:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
            return str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).strip()
    except Exception:  # noqa: BLE001
        return ""


# ---------------------------------------------------------------- Mac

def test_mac_toplam_ram(mac):
    calistir = _SahteCalistir({("sysctl", "-n", "hw.memsize"): "17179869184\n"})
    assert donanim.toplam_ram_gb(calistir) == 16.0


def test_mac_bos_ram(mac):
    calistir = _SahteCalistir({("vm_stat",): _VM_STAT})
    assert donanim.mac_vm_stat_bos_bayt(_VM_STAT) == 16384 * 165000
    assert donanim.bos_ram_gb(calistir) == 2.5


def test_mac_vm_stat_sayfa_boyu_yok():
    assert donanim.mac_vm_stat_bos_bayt("Pages free: 10.\n") == 0
    assert donanim.mac_vm_stat_bos_bayt("") == 0


def test_mac_cpu(mac):
    calistir = _SahteCalistir({
        ("sysctl", "-n", "machdep.cpu.brand_string"): "Apple M2\n",
        ("sysctl", "-n", "hw.physicalcpu"): "8\n",
        ("sysctl", "-n", "hw.logicalcpu"): "8\n",
    })
    assert donanim.mac_cpu(calistir) == {"name": "Apple M2", "cores": 8, "threads": 8}


def test_mac_apple_silicon(mac):
    assert donanim.apple_silicon_mu(_SahteCalistir({("sysctl", "-n", "hw.optional.arm64"): "1\n"})) is True


def test_mac_hicbir_sey_yok(mac, monkeypatch):
    calistir = _SahteCalistir()
    monkeypatch.setattr(donanim.platform, "machine", lambda: "x86_64")
    assert donanim.toplam_ram_gb(calistir) == 0.0
    assert donanim.bos_ram_gb(calistir) == 0.0
    assert donanim.mac_cpu(calistir) == {}
    assert donanim.apple_silicon_mu(calistir) is False


def test_mac_apple_silicon_platform_yedegi(mac, monkeypatch):
    monkeypatch.setattr(donanim.platform, "machine", lambda: "arm64")
    assert donanim.apple_silicon_mu(_SahteCalistir()) is True


# ---------------------------------------------------------------- Windows

def test_windows_apple_silicon_calistirmaz(windows):
    calistir = _SahteCalistir()
    assert donanim.apple_silicon_mu(calistir) is False
    assert calistir.cagrilar == []


def test_nvidia_adaylari(windows):
    assert donanim.nvidia_smi_adaylari() == (r"C:\Windows\System32\nvidia-smi.exe",
                                             r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe")


def test_nvidia_adaylari_linux(linux):
    assert donanim.nvidia_smi_adaylari() == ()


def test_linux_bellek_dosyasi_yoksa_sifir(linux):
    # Bu makinede /proc/meminfo varsa değer > 0, yoksa 0.0 — her iki durumda istisna yok.
    assert donanim.toplam_ram_gb(None) >= 0.0
    assert donanim.bos_ram_gb(None) >= 0.0


def test_windows_donanim_yokken_sifir(windows, monkeypatch):
    monkeypatch.setattr(donanim, "_windows_bellek", lambda: None)
    assert donanim.toplam_ram_gb(None) == 0.0
    assert donanim.bos_ram_gb(None) == 0.0


# ---------------------------------------------------------------- gerçek Windows

@pytest.mark.windows_only
def test_gercek_windows_bellek_altin():
    eski = _eski_bellek()
    eski_toplam = round(eski.ullTotalPhys / 1024 ** 3, 1) if eski is not None else 0.0
    toplam = donanim.toplam_ram_gb(None)
    assert toplam > 0
    assert toplam == eski_toplam
    assert 0 < donanim.bos_ram_gb(None) <= toplam


@pytest.mark.windows_only
def test_gercek_windows_cpu_adi_altin():
    assert donanim.windows_kayit_cpu_adi() == _eski_cpu_adi()


def test_linux_kayitli_cpu_adi_yok(linux, monkeypatch):
    """Gerçek Windows'ta winreg okunur (kopya davranışı); Windows dışında boş dize beklenir."""
    if sys.platform == "win32":
        pytest.skip("Windows'ta winreg okunur (eski davranış)")
    assert donanim.windows_kayit_cpu_adi() == ""
