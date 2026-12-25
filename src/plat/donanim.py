"""Donanım bilgisi (SIRA5P): bellek, işlemci, Apple Silicon ve nvidia-smi adayları.
Windows değerleri sysinfo.py'deki hesaplarla birebir aynıdır; `calistir` dışarıdan verilir
(gerçek alt süreç çağrısı yalnız çağıran modülde yapılır)."""
from __future__ import annotations

import ctypes
import platform
import re
from typing import Callable, Optional

from src.plat import tur

#: (argv) -> komut çıktısı ya da None (sysinfo `_run` imzası)
Calistir = Callable[[list[str]], Optional[str]]


class _MemStatus(ctypes.Structure):
    """Windows GlobalMemoryStatusEx yapısı (sysinfo.py:148-152 AYNEN)."""
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def _windows_bellek() -> Optional[_MemStatus]:
    """Windows bellek durumu; okunamazsa None."""
    st = _MemStatus()
    st.dwLength = ctypes.sizeof(_MemStatus)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
        return st
    return None


def _linux_meminfo(anahtar: str) -> float:
    """/proc/meminfo'daki tek bir alanı GB olarak döndürür (sysinfo.py:159-162 AYNEN); yoksa 0.0."""
    try:
        with open("/proc/meminfo", encoding="utf-8") as f:
            for line in f:
                if line.startswith(anahtar + ":"):
                    return round(int(line.split()[1]) / 1024 ** 2, 1)
    except Exception:  # noqa: BLE001
        pass
    return 0.0


def _sayi(calistir: Calistir, argv: list[str]) -> Optional[int]:
    """Komut çıktısını tam sayıya çevirir; çıktı yoksa/geçersizse None."""
    try:
        out = calistir(argv)
        if out is None:
            return None
        return int(out.strip())
    except Exception:  # noqa: BLE001
        return None


def toplam_ram_gb(calistir: Calistir) -> float:
    """Toplam fiziksel bellek (GB); okunamazsa 0.0."""
    try:
        if tur() == "windows":
            st = _windows_bellek()
            return round(st.ullTotalPhys / 1024 ** 3, 1) if st is not None else 0.0
        if tur() == "mac":
            n = _sayi(calistir, ["sysctl", "-n", "hw.memsize"])
            return round(n / 1024 ** 3, 1) if n else 0.0
        return _linux_meminfo("MemTotal")
    except Exception:  # noqa: BLE001
        return 0.0


def mac_vm_stat_bos_bayt(metin: str) -> int:
    """`vm_stat` çıktısından boş (free+inactive+speculative) bayt sayısı; sayfa boyu yoksa 0."""
    bulunan = re.search(r"page size of (\d+) bytes", metin)
    sayfa = int(bulunan.group(1)) if bulunan else 0
    if not sayfa:
        return 0
    toplam = 0
    for anahtar in ("Pages free", "Pages inactive", "Pages speculative"):
        satir = re.search(re.escape(anahtar) + r":\s+(\d+)", metin)
        if satir:
            toplam += int(satir.group(1))
    return sayfa * toplam


def bos_ram_gb(calistir: Calistir) -> float:
    """Boş (kullanılabilir) fiziksel bellek (GB); okunamazsa 0.0."""
    try:
        if tur() == "windows":
            st = _windows_bellek()
            return round(st.ullAvailPhys / 1024 ** 3, 1) if st is not None else 0.0
        if tur() == "mac":
            return round(mac_vm_stat_bos_bayt(calistir(["vm_stat"]) or "") / 1024 ** 3, 1)
        return _linux_meminfo("MemAvailable")
    except Exception:  # noqa: BLE001
        return 0.0


def windows_kayit_cpu_adi() -> str:
    """Windows kayıt defterinden işlemci adı (sysinfo.py:133-139 AYNEN); okunamazsa ""."""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
            return str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).strip()
    except Exception:  # noqa: BLE001
        return ""


def mac_cpu(calistir: Calistir) -> dict:
    """Mac işlemci bilgisi: ad, çekirdek (fiziksel) ve iş parçacığı sayısı; hiçbiri yoksa {}."""
    name = (calistir(["sysctl", "-n", "machdep.cpu.brand_string"]) or "").strip()
    cores = _sayi(calistir, ["sysctl", "-n", "hw.physicalcpu"]) or 0
    threads = _sayi(calistir, ["sysctl", "-n", "hw.logicalcpu"]) or 0
    if not name and not cores and not threads:
        return {}
    return {"name": name, "cores": cores, "threads": threads}


def apple_silicon_mu(calistir: Calistir) -> bool:
    """Apple Silicon (arm64) makinede miyiz? Windows/Linux'ta `calistir` çağrılmaz."""
    if tur() != "mac":
        return False
    if (calistir(["sysctl", "-n", "hw.optional.arm64"]) or "").strip() == "1":
        return True
    return platform.machine() == "arm64"


def nvidia_smi_adaylari() -> tuple[str, ...]:
    """nvidia-smi ikilisinin aranacağı yollar (sysinfo.py:227-228 AYNEN); Windows dışında boş."""
    if tur() == "windows":
        return (r"C:\Windows\System32\nvidia-smi.exe",
                r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe")
    return ()
