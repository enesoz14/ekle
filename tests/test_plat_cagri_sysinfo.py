"""P10: sysinfo donanım sorgularının src/plat katmanından beslenmesi.

Windows değerleri bugünküyle birebir aynı kalmalı (ALTIN); Mac değerleri yalnız
``_ZORLA="mac"`` iken devreye girer.
"""

from __future__ import annotations

import sys

import pytest

from src import sysinfo
from src.plat import donanim, sistem

# vm_stat örneği: free + inactive + speculative = 655360 sayfa x 4096 = 2,5 GB
VM_STAT = """Mach Virtual Memory Statistics: (page size of 4096 bytes)
Pages free:                              400000.
Pages active:                            100000.
Pages inactive:                          200000.
Pages speculative:                        55360.
Pages wired down:                         50000.
"""

SYSCTL = {
    "hw.memsize": "17179869184",          # 16 GiB
    "machdep.cpu.brand_string": "Apple M2",
    "hw.physicalcpu": "8",
    "hw.logicalcpu": "8",
}


@pytest.fixture()
def mac_ortam(monkeypatch):
    """Sahte `_run`: sysctl/vm_stat yanıtları; NVIDIA yok."""
    monkeypatch.setattr("src.plat._ZORLA", "mac")

    def sahte_run(args, timeout: float = 8.0):
        if args == ["vm_stat"]:
            return VM_STAT
        if len(args) == 3 and args[0] == "sysctl" and args[1] == "-n":
            return SYSCTL.get(args[2])
        return None

    monkeypatch.setattr(sysinfo, "_run", sahte_run)
    monkeypatch.setattr(sysinfo, "_nvidia_smi_path", lambda: None)


def test_mac_donanim_detect_hardware(mac_ortam):
    # (a) Mac: cpu adı/çekirdek/iş parçacığı/bellek katmandan; GPU yok
    info = sysinfo.detect_hardware()
    assert info.cpu_name == "Apple M2"
    assert info.cores == 8
    assert info.threads == 8
    assert info.ram_gb == 16.0
    assert info.has_gpu is False


def test_mac_bos_bellek_uyarisi_susmuyor(mac_ortam):
    # (b) Mac'te boş bellek ölçülüyor → düşük bellek uyarısı çalışıyor
    assert sysinfo._avail_ram_gb() == 2.5
    assert sysinfo.memory_pressure_warning(model_gb=5.5) == sysinfo.DUSUK_BELLEK_UYARISI


def test_mac_registry_ve_gizli_bayrak(monkeypatch):
    # (c) Mac'te kayıt defteri yolu boş; gizli süreç bayrağı yok
    monkeypatch.setattr("src.plat._ZORLA", "mac")
    assert sysinfo._registry_cpu_name() == ""
    assert sistem.gizli_surec_bayraklari() == 0


@pytest.mark.skipif(sys.platform != "win32", reason="Windows değeri")
def test_windows_ram_gb_katmanla_ayni():
    # (d) ALTIN: Windows'ta toplam bellek katmanla birebir aynı
    ram = sysinfo._ram_gb()
    assert ram > 0
    assert ram == donanim.toplam_ram_gb(None)
