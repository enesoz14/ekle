"""Yerel HTTP ayar kapısı testleri (SIRA5B B3, 4.13: varsayılan KAPALI).

Ayar dosyası sahte klasördedir (`EKLE_AYAR_KLASORU`); gerçek ağ açılmaz, sunucu sahtedir.
"""
from __future__ import annotations

import json

import pytest

from src.mcp_server import server as mcp_server


class SahteSunucu:
    """`run` çağrılarını kaydeden sahte MCP sunucusu."""

    def __init__(self) -> None:
        self.cagrilar: list = []

    def run(self, **secenekler) -> None:
        self.cagrilar.append(secenekler)


def _patlat(*args, **kwargs):
    """Ayar kapalıyken `olustur_server` çağrılırsa testi patlatır."""
    raise AssertionError("Ayar kapalıyken sunucu kurulmamalı")


def test_ayar_kapaliyken_sunucu_kurulmaz(tmp_path, monkeypatch, capsys):
    """Ayar dosyası yokken `--http` çıkış kodu 3 verir ve sunucu kurulmaz."""
    monkeypatch.setenv("EKLE_AYAR_KLASORU", str(tmp_path))   # dosya yok → varsayılan kapalı
    monkeypatch.setattr(mcp_server, "olustur_server", _patlat)

    assert mcp_server.calistir(["--http"]) == 3
    hata = capsys.readouterr().err
    assert "Adresle bağlantıya izin ver" in hata


def test_ayar_acikken_sunucu_kurulur(tmp_path, monkeypatch):
    """Ayar açıkken HTTP sunucusu kurulur ve streamable-http ile çalışır."""
    (tmp_path / "ayarlar.json").write_text(json.dumps({"mcp_http_etkin": True}),
                                           encoding="utf-8")
    monkeypatch.setenv("EKLE_AYAR_KLASORU", str(tmp_path))
    sahte = SahteSunucu()
    monkeypatch.setattr(mcp_server, "olustur_server", lambda *a, **k: sahte)

    assert mcp_server.calistir(["--http"]) == 0
    assert len(sahte.cagrilar) == 1
    assert sahte.cagrilar[0]["transport"] == "streamable-http"
    assert sahte.cagrilar[0]["host"] == "127.0.0.1"


def test_stdio_ayardan_etkilenmez(tmp_path, monkeypatch):
    """stdio yolu ayar kapalıyken de çalışır (masaüstü uygulamaları stdio kullanır)."""
    monkeypatch.setenv("EKLE_AYAR_KLASORU", str(tmp_path))
    sahte = SahteSunucu()
    monkeypatch.setattr(mcp_server, "olustur_server", lambda *a, **k: sahte)

    assert mcp_server.calistir([]) == 0
    assert sahte.cagrilar == [{"transport": "stdio"}]


def test_dis_adres_ayardan_once_reddedilir(tmp_path, monkeypatch):
    """Dış adres doğrulaması ayar kapısından ÖNCE çalışır (Türkçe hata)."""
    monkeypatch.setenv("EKLE_AYAR_KLASORU", str(tmp_path))
    with pytest.raises(SystemExit) as hata:
        mcp_server.calistir(["--http", "--host", "0.0.0.0"])
    assert "127.0.0.1" in str(hata.value.code)
