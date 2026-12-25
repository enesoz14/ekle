"""Güncelleme sonrası kayıt onarımı testleri (SIRA5B B1).

`onar` yalnız VAR OLAN ve güncel olmayan `ekle` kaydını yeniler; kayıt eklemez,
okunamayan dosyaya dokunmaz. Hepsi sahte (tmp_path) profil klasöründe.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.mcp_server import istemciler, kayit


@pytest.fixture()
def sahte(tmp_path, monkeypatch):
    """Windows dalı sabitlenmiş sahte profil klasörleri."""
    monkeypatch.setattr("src.plat._ZORLA", "windows")
    appdata = tmp_path / "AppData" / "Roaming"
    ev = tmp_path / "Ev"
    appdata.mkdir(parents=True)
    ev.mkdir(parents=True)
    return {"APPDATA": str(appdata), "USERPROFILE": str(ev)}


ESKI_TANIM = {"command": "C:/Eski/EKLE-mcp.exe", "args": ["--mcp"]}


def test_onar_eski_kaydi_gunceller_ve_dokunmaz(sahte):
    """Claude onarılır; kayıtsız Cursor'a dosya açılmaz, bozuk Gemini aynı kalır."""
    appdata = Path(sahte["APPDATA"])
    ev = Path(sahte["USERPROFILE"])
    claude_yol = appdata / "Claude" / "claude_desktop_config.json"
    claude_yol.parent.mkdir(parents=True)
    claude_yol.write_text(json.dumps({"mcpServers": {"baska": {"command": "y"},
                                                    "ekle": ESKI_TANIM}}), encoding="utf-8")

    cursor_yol = ev / ".cursor" / "mcp.json"
    cursor_yol.parent.mkdir(parents=True)

    gemini_yol = ev / ".gemini" / "settings.json"
    gemini_yol.parent.mkdir(parents=True)
    gemini_yol.write_bytes(b"{ bozuk json")

    sonuc = istemciler.onar(sahte)

    assert len(sonuc) == 1
    assert set(sonuc[0]) == {"istemci", "yazildi", "mesaj"}
    assert sonuc[0]["istemci"] == "claude_desktop"
    assert sonuc[0]["yazildi"] is True

    veri = json.loads(claude_yol.read_text(encoding="utf-8"))
    assert veri["mcpServers"]["ekle"] == kayit.istemci_tanimi("stdio")
    assert veri["mcpServers"]["baska"] == {"command": "y"}

    assert cursor_yol.exists() is False
    assert gemini_yol.read_bytes() == b"{ bozuk json"


def test_onar_guncel_kayitta_bos_liste(sahte):
    """Kayıt güncelse onar hiçbir şey yapmaz ve boş liste döndürür."""
    claude_yol = Path(sahte["APPDATA"]) / "Claude" / "claude_desktop_config.json"
    claude_yol.parent.mkdir(parents=True)
    assert istemciler.kur("claude_desktop", sahte)["yazildi"] is True
    onceki = claude_yol.read_bytes()

    assert istemciler.onar(sahte) == []
    assert claude_yol.read_bytes() == onceki


def test_onar_iksiz_dosyayla_baska_girdi_korunur(sahte):
    """EKLE kaydı olmayan ama başka kayıt içeren dosyaya `onar` ekleme yapmaz."""
    ev = Path(sahte["USERPROFILE"])
    cursor_yol = ev / ".cursor" / "mcp.json"
    cursor_yol.parent.mkdir(parents=True)
    cursor_yol.write_text(json.dumps({"mcpServers": {"baska": {"command": "y"}}}),
                          encoding="utf-8")
    onceki = cursor_yol.read_bytes()

    assert istemciler.onar(sahte) == []
    assert cursor_yol.read_bytes() == onceki
