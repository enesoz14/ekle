"""4.4b / KUSUR-50: spec'te konsollu EKLE-mcp.exe girişi; ana exe konsolsuz kalır."""

import sys
from pathlib import Path

import pytest

KOK = Path(__file__).resolve().parent.parent


def test_spec_konsollu_mcp_girisi_ve_ana_exe_konsolsuz():
    spec = (KOK / "packaging" / "ekle.spec").read_text(encoding="utf-8")
    assert 'name="EKLE-mcp"' in spec and spec.count("console=True") == 1
    assert spec.count("console=False") == 1
    assert (KOK / "packaging" / "ekle_mcp_launcher.py").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows kurulum yolu")
def test_sabit_exe_yolu_surumsuz():
    from src.mcp_server import kayit

    yol = kayit.sabit_exe_yolu(r"C:\Kullanici\AppData\Local")
    assert str(yol).endswith(r"Programs\EKLE\EKLE-mcp.exe")


def test_sabit_exe_yolu_mac(monkeypatch):
    from src.mcp_server import kayit

    monkeypatch.setattr("src.plat._ZORLA", "mac")
    assert kayit.sabit_exe_yolu().as_posix() == "/Applications/EKLE.app/Contents/MacOS/EKLE"
