"""Antigravity (`~/.gemini/config/mcp_config.json`, eski sürümde `~/.gemini/antigravity/`) kaydı.

Hepsi sahte (tmp_path) profil klasöründe; gerçek Antigravity gerekmez.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.mcp_server import istemciler

TANIM = {"command": r"C:\Program Files\EKLE\EKLE-mcp.exe", "args": ["--mcp"]}


@pytest.fixture()
def sahte(tmp_path, monkeypatch):
    monkeypatch.setattr("src.plat._ZORLA", "windows")
    appdata = tmp_path / "AppData" / "Roaming"
    ev = tmp_path / "Ev"
    appdata.mkdir(parents=True)
    ev.mkdir(parents=True)
    return {"APPDATA": str(appdata), "USERPROFILE": str(ev)}


def _ist():
    return istemciler.istemci("antigravity")


def test_tanim_ve_varsayilan_yol(sahte):
    ist = _ist()
    assert ist.ad == "Antigravity" and ist.kok_anahtar == "mcpServers" and ist.bicim == "json"
    # Hiçbir klasör yokken güncel yol döner (kurulu değil sayılır).
    yol = istemciler.ayar_yolu(ist, sahte)
    assert yol == Path(sahte["USERPROFILE"]) / ".gemini" / "config" / "mcp_config.json"
    assert istemciler.plan("antigravity", "kur", sahte, TANIM)["sonuc"] == "istemci_yok"


def test_guncel_klasor_tercih_edilir(sahte):
    ev = Path(sahte["USERPROFILE"])
    (ev / ".gemini" / "config").mkdir(parents=True)
    (ev / ".gemini" / "antigravity").mkdir(parents=True)
    assert istemciler.ayar_klasoru(_ist(), sahte) == ev / ".gemini" / "config"


def test_eski_klasor_yalniz_guncel_yoksa_kullanilir(sahte):
    ev = Path(sahte["USERPROFILE"])
    (ev / ".gemini" / "antigravity").mkdir(parents=True)
    assert istemciler.ayar_klasoru(_ist(), sahte) == ev / ".gemini" / "antigravity"
    r = istemciler.kur("antigravity", sahte, TANIM)
    assert r["yazildi"] is True
    yol = ev / ".gemini" / "antigravity" / "mcp_config.json"
    assert json.loads(yol.read_text(encoding="utf-8"))["mcpServers"]["ekle"] == TANIM


def test_kur_diger_sunuculara_dokunmaz_ve_kaldirir(sahte):
    ev = Path(sahte["USERPROFILE"])
    klasor = ev / ".gemini" / "config"
    klasor.mkdir(parents=True)
    yol = klasor / "mcp_config.json"
    yol.write_text(json.dumps({"mcpServers": {"baska": {"command": "x"}}}), encoding="utf-8")
    r = istemciler.kur("antigravity", sahte, TANIM)
    assert r["yazildi"] is True and r["yedek"]
    veri = json.loads(yol.read_text(encoding="utf-8"))
    assert veri["mcpServers"] == {"baska": {"command": "x"}, "ekle": TANIM}
    durum = {d["kimlik"]: d for d in istemciler.algila(sahte)}["antigravity"]
    assert durum["kurulu"] is True and durum["ekle_kayitli"] is True
    assert istemciler.kaldir("antigravity", sahte)["yazildi"] is True
    assert json.loads(yol.read_text(encoding="utf-8")) == {"mcpServers": {"baska": {"command": "x"}}}


def test_gemini_cli_ile_karismaz(sahte):
    """`~/.gemini` yalnız Gemini CLI'dan geliyorsa Antigravity kurulu sayılmaz."""
    ev = Path(sahte["USERPROFILE"])
    (ev / ".gemini").mkdir()
    (ev / ".gemini" / "settings.json").write_text("{}", encoding="utf-8")
    sonuc = {d["kimlik"]: d for d in istemciler.algila(sahte)}
    assert sonuc["gemini_cli"]["kurulu"] is True
    assert sonuc["antigravity"]["kurulu"] is False
