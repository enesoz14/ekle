"""P11: MCP onay klasörü ve kayıt komutunun src/plat katmanından alınması.

Windows değerleri bugünküyle birebir aynı kalmalı (ALTIN); Mac değerleri yalnız
``_ZORLA="mac"`` iken devreye girer. `_kok()` yalnız hesaplanır, diske onay YAZILMAZ.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from src.mcp_server import kayit, onay
from src.plat import yollar


@pytest.fixture(autouse=True)
def _onay_env_temiz(monkeypatch):
    """Onay klasörü geçersiz kılması testler arasında sızmasın."""
    monkeypatch.delenv("EKLE_MCP_ONAY_KLASORU", raising=False)


def test_onay_kok_windows_altin(monkeypatch, tmp_path):
    # (a) ALTIN: %LOCALAPPDATA%\EKLE\mcp_onay
    monkeypatch.setattr("src.plat._ZORLA", "windows")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert onay._kok() == Path(str(tmp_path)) / "EKLE" / "mcp_onay"


def test_onay_kok_windows_yerel_veri_yok(monkeypatch):
    # (a) LOCALAPPDATA yoksa ev klasörü tabanı
    monkeypatch.setattr("src.plat._ZORLA", "windows")
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    assert onay._kok() == Path(str(Path.home())) / "EKLE" / "mcp_onay"


def test_onay_kok_mac(monkeypatch, tmp_path):
    # (b) Mac: ~/Library/Application Support/EKLE/mcp_onay
    monkeypatch.setattr("src.plat._ZORLA", "mac")
    monkeypatch.setattr(yollar, "_ev", lambda: tmp_path)
    beklenen = tmp_path / "Library" / "Application Support" / "EKLE" / "mcp_onay"
    assert onay._kok() == beklenen


@pytest.mark.parametrize("tur", ["windows", "mac"])
def test_onay_kok_ortam_degiskeni(monkeypatch, tmp_path, tur):
    # (c) EKLE_MCP_ONAY_KLASORU iki platformda da geçerli
    hedef = tmp_path / "x"
    monkeypatch.setenv("EKLE_MCP_ONAY_KLASORU", str(hedef))
    monkeypatch.setattr("src.plat._ZORLA", tur)
    assert onay._kok() == hedef


@pytest.mark.parametrize("tur", ["windows", "mac"])
def test_paketli_stdio_komutu(monkeypatch, tmp_path, tur):
    # (d) Paketli sürüm: Windows'ta yanındaki EKLE-mcp.exe, Mac'te aynı ikili
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "Programs" / "EKLE" / "EKLE.exe"))
    monkeypatch.setattr("src.plat._ZORLA", tur)
    tanim = kayit.istemci_tanimi("stdio")
    assert tanim["args"] == ["--mcp"]
    if tur == "windows":
        assert tanim == {"command": str(Path(sys.executable).with_name("EKLE-mcp.exe")),
                         "args": ["--mcp"]}
    else:
        assert tanim == {"command": sys.executable, "args": ["--mcp"]}


def test_gelistirme_stdio_komutu(monkeypatch):
    # (e) Geliştirme kolu aynen: python -m src.mcp_server
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert kayit.istemci_tanimi("stdio")["args"] == ["-m", "src.mcp_server"]


def test_exe_adi_katmanla_ayni():
    # (f) Windows exe adı değişmedi
    assert kayit.EXE_ADI == "EKLE-mcp.exe"
    assert kayit.EXE_ADI == yollar.MCP_EXE_ADI
