"""Codex (`~/.codex/config.toml`) kaydı: TOML'da yalnız `[mcp_servers.ekle]` bölümüne dokunulur.

Hepsi sahte (tmp_path) profil klasöründe; gerçek Codex gerekmez.
"""
from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from src.mcp_server import istemciler

TANIM = {"command": r"C:\Program Files\EKLE\EKLE-mcp.exe", "args": ["--mcp"]}
BEKLENEN = {**TANIM, "startup_timeout_sec": 60}

KULLANICI_DOSYASI = """# Kullanıcının kendi ayarları
model = "gpt-5"
approval_policy = "on-request"

[mcp_servers.baska]
command = "npx"
args = ["-y", "baska-sunucu"]

# Profil yorumu (korunmalı)
[profiles.hizli]
model = "gpt-5-mini"
"""


@pytest.fixture()
def sahte(tmp_path, monkeypatch):
    monkeypatch.setattr("src.plat._ZORLA", "windows")
    appdata = tmp_path / "AppData" / "Roaming"
    ev = tmp_path / "Ev"
    appdata.mkdir(parents=True)
    ev.mkdir(parents=True)
    return {"APPDATA": str(appdata), "USERPROFILE": str(ev)}


def _codex(sahte, icerik=None) -> Path:
    klasor = Path(sahte["USERPROFILE"]) / ".codex"
    klasor.mkdir(exist_ok=True)
    yol = klasor / "config.toml"
    if icerik is not None:
        yol.write_bytes(icerik.encode("utf-8"))
    return yol


def _oku(yol: Path) -> dict:
    return tomllib.loads(yol.read_text(encoding="utf-8"))


def test_codex_tanimi_ve_yolu(sahte):
    ist = istemciler.istemci("codex")
    assert ist.bicim == "toml" and ist.kok_anahtar == "mcp_servers"
    assert istemciler.ayar_yolu(ist, sahte) == Path(sahte["USERPROFILE"]) / ".codex" / "config.toml"
    assert istemciler.girdi(ist, TANIM) == BEKLENEN
    # http tanımına başlangıç süresi eklenmez
    assert istemciler.girdi(ist, {"url": "http://127.0.0.1:1/mcp"}) == {"url": "http://127.0.0.1:1/mcp"}


def test_codex_yoksa_istemci_yok(sahte):
    p = istemciler.plan("codex", "kur", sahte, TANIM)
    assert p["sonuc"] == "istemci_yok"
    assert not (Path(sahte["USERPROFILE"]) / ".codex").exists()


def test_codex_dosya_yoksa_olusturur(sahte):
    yol = _codex(sahte)
    r = istemciler.kur("codex", sahte, TANIM)
    assert r["yazildi"] is True and r["yedek"] is None
    assert _oku(yol) == {"mcp_servers": {"ekle": BEKLENEN}}
    durum = {d["kimlik"]: d for d in istemciler.algila(sahte)}["codex"]
    assert durum["ekle_kayitli"] is True


def test_codex_kullanici_ayarlari_ve_yorumlar_korunur(sahte):
    yol = _codex(sahte, KULLANICI_DOSYASI)
    r = istemciler.kur("codex", sahte, TANIM)
    assert r["yazildi"] is True and r["yedek"]
    metin = yol.read_text(encoding="utf-8")
    assert metin.startswith(KULLANICI_DOSYASI)          # kullanıcı metni bayt bayt aynı
    veri = _oku(yol)
    assert veri["mcp_servers"]["ekle"] == BEKLENEN
    assert veri["mcp_servers"]["baska"] == {"command": "npx", "args": ["-y", "baska-sunucu"]}
    assert veri["model"] == "gpt-5" and veri["profiles"]["hizli"]["model"] == "gpt-5-mini"
    assert Path(r["yedek"]).read_text(encoding="utf-8") == KULLANICI_DOSYASI

    # Aynı kurulum ikinci kez: değişiklik yok
    assert istemciler.plan("codex", "kur", sahte, TANIM)["sonuc"] == "degisiklik_yok"

    # Kaldır: dosya ilk hâline döner (yalnız sondaki boş satır farkı olabilir)
    r2 = istemciler.kaldir("codex", sahte)
    assert r2["yazildi"] is True
    assert yol.read_text(encoding="utf-8").rstrip("\n") + "\n" == KULLANICI_DOSYASI


def test_codex_eski_kayit_ortadaysa_guncellenir_yorum_korunur(sahte):
    icerik = ('model = "gpt-5"\n\n[mcp_servers.ekle]\ncommand = "eski.exe"\nargs = []\n'
              '[mcp_servers.ekle.env]\nA = "1"\n\n# sonraki tablonun yorumu\n'
              '[mcp_servers.baska]\ncommand = "x"\n')
    yol = _codex(sahte, icerik)
    p = istemciler.plan("codex", "kur", sahte, TANIM)
    assert p["sonuc"] == "guncelle" and p["diger_girdi_sayisi"] == 1
    assert istemciler.uygula(p)["yazildi"] is True
    metin = yol.read_text(encoding="utf-8")
    assert "eski.exe" not in metin and "# sonraki tablonun yorumu" in metin
    veri = _oku(yol)
    assert veri["mcp_servers"] == {"ekle": BEKLENEN, "baska": {"command": "x"}}


def test_codex_dev_ortami_env_satir_ici_tablo(sahte):
    yol = _codex(sahte, "")
    tanim = {"command": r"C:\py\python.exe", "args": ["-m", "src.mcp_server"],
             "env": {"PYTHONPATH": r"C:\Users\x\EKLE Uygulamam"}}
    assert istemciler.kur("codex", sahte, tanim)["yazildi"] is True
    assert _oku(yol)["mcp_servers"]["ekle"]["env"] == {"PYTHONPATH": r"C:\Users\x\EKLE Uygulamam"}


def test_codex_crlf_satir_sonlari_korunur(sahte):
    yol = _codex(sahte)
    yol.write_bytes(b'model = "gpt-5"\r\n')
    assert istemciler.kur("codex", sahte, TANIM)["yazildi"] is True
    ham = yol.read_bytes()
    assert b"\r\n" in ham and b"\n" not in ham.replace(b"\r\n", b"")


def test_codex_bozuk_toml_dokunulmaz(sahte):
    yol = _codex(sahte, "model = \n[[[")
    p = istemciler.plan("codex", "kur", sahte, TANIM)
    assert p["sonuc"] == "okunamadi"
    assert istemciler.uygula(p)["yazildi"] is False
    assert yol.read_text(encoding="utf-8") == "model = \n[[["


def test_codex_satir_ici_ekle_kaydi_guvenle_reddedilir(sahte):
    """Kayıt `[mcp_servers]` içinde satır içi tanımlıysa metin cerrahisi yapılamaz → dokunulmaz."""
    icerik = '[mcp_servers]\nekle = { command = "eski.exe" }\n'
    yol = _codex(sahte, icerik)
    p = istemciler.plan("codex", "kur", sahte, TANIM)
    assert p["sonuc"] == "guncelle"
    r = istemciler.uygula(p)
    assert r["yazildi"] is False and "elle" in r["mesaj"]
    assert yol.read_text(encoding="utf-8") == icerik
    assert not list(yol.parent.glob("config.toml.ekle-yedek-*"))     # yedek bile alınmadı


def test_codex_onar_yalniz_eski_kaydi_gunceller(sahte):
    yol = _codex(sahte, '[mcp_servers.ekle]\ncommand = "eski.exe"\nargs = ["--mcp"]\n')
    sonuc = istemciler.onar(sahte, TANIM)
    assert [s["istemci"] for s in sonuc] == ["codex"] and sonuc[0]["yazildi"] is True
    assert _oku(yol)["mcp_servers"]["ekle"] == BEKLENEN
