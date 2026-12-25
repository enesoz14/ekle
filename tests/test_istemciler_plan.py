"""İstemci girdisi ve kuru plan testleri (SIRA5A A4).

Plan hiçbir şey yazmaz; tüm yollar sahte (tmp_path) ortam sözlüğünden gelir.
"""
from __future__ import annotations

import hashlib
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


def _claude_dosyasi(sahte, veri=None):
    """Claude ayar dosyasını (isteğe bağlı içerikle) kurar."""
    klasor = Path(sahte["APPDATA"]) / "Claude"
    klasor.mkdir(parents=True, exist_ok=True)
    yol = klasor / "claude_desktop_config.json"
    if veri is not None:
        yol.write_text(json.dumps(veri), encoding="utf-8")
    return yol


def test_girdi_varsayilan_ve_tur_alani():
    """Varsayılan tanım stdio'dur; yalnız VS Code'a "type" eklenir."""
    claude = istemciler.girdi(istemciler.istemci("claude_desktop"))
    assert "command" in claude
    assert "type" not in claude

    vscode = istemciler.girdi(istemciler.istemci("vscode"))
    assert list(vscode)[0] == "type"
    assert vscode["type"] == "stdio"
    assert "command" in vscode


def test_girdi_verilen_tanimun_kopyasi():
    """Verilen tanım değiştirilmez; sonuç onun kopyasıdır."""
    tanim = {"command": "x", "args": ["--mcp"]}
    sonuc = istemciler.girdi(istemciler.istemci("claude_desktop"), tanim)
    assert sonuc == tanim
    assert sonuc is not tanim
    sonuc["args"].append("ek")
    assert tanim["args"] == ["--mcp"]


def test_plan_olustur(sahte):
    """Klasör var, dosya yoksa plan 'olustur' der ve girdiyi hazırlar."""
    (Path(sahte["APPDATA"]) / "Claude").mkdir()
    p = istemciler.plan("claude_desktop", "kur", sahte)
    assert p["eylem"] == "kur"
    assert p["sonuc"] == "olustur"
    assert p["istemci"] == "claude_desktop"
    assert p["ad"] == "Claude Desktop"
    assert p["dosya"] == str(Path(sahte["APPDATA"]) / "Claude" / "claude_desktop_config.json")
    assert p["onceki_sha256"] is None
    assert p["yeni_girdi"] == kayit.istemci_tanimi("stdio")
    assert p["diger_girdi_sayisi"] == 0
    assert "yalnız EKLE kaydı eklenecek" in p["mesaj"]
    assert "yedeği alınır" in p["mesaj"]


def test_plan_ekle(sahte):
    """Dosya var, kayıt yoksa 'ekle' ve diğer girdi sayısı bildirilir."""
    _claude_dosyasi(sahte, {"mcpServers": {"baska": {"command": "y"}}})
    p = istemciler.plan("claude_desktop", "kur", sahte)
    assert p["sonuc"] == "ekle"
    assert p["diger_girdi_sayisi"] == 1
    assert p["onceki_sha256"] is not None


def test_plan_degisiklik_yok(sahte):
    """Aynı girdi zaten varsa değişiklik gerekmez."""
    tanim = kayit.istemci_tanimi("stdio")
    _claude_dosyasi(sahte, {"mcpServers": {"ekle": tanim}})
    p = istemciler.plan("claude_desktop", "kur", sahte)
    assert p["sonuc"] == "degisiklik_yok"
    assert "değişiklik gerekmiyor" in p["mesaj"]


def test_plan_guncelle(sahte):
    """Farklı girdi varsa 'guncelle'."""
    _claude_dosyasi(sahte, {"mcpServers": {"ekle": {"command": "eski"}}})
    p = istemciler.plan("claude_desktop", "kur", sahte)
    assert p["sonuc"] == "guncelle"


def test_plan_sil(sahte):
    """Kayıt varsa kaldırma planı 'sil' der."""
    _claude_dosyasi(sahte, {"mcpServers": {"ekle": {"command": "x"}, "baska": {}}})
    p = istemciler.plan("claude_desktop", "kaldir", sahte)
    assert p["sonuc"] == "sil"
    assert p["yeni_girdi"] is None
    assert p["diger_girdi_sayisi"] == 1
    assert "yalnız EKLE kaydı silinecek" in p["mesaj"]


def test_plan_sil_kayit_yok(sahte):
    """Kayıt yokken kaldırma planı 'degisiklik_yok' der."""
    _claude_dosyasi(sahte, {"mcpServers": {"baska": {}}})
    p = istemciler.plan("claude_desktop", "kaldir", sahte)
    assert p["sonuc"] == "degisiklik_yok"


def test_plan_okunamadi(sahte):
    """Bozuk JSON planda 'okunamadi' olur; elle ekleme önerilir."""
    yol = Path(sahte["APPDATA"]) / "Claude" / "claude_desktop_config.json"
    yol.parent.mkdir(parents=True)
    yol.write_text("{bozuk", encoding="utf-8")
    p = istemciler.plan("claude_desktop", "kur", sahte)
    assert p["sonuc"] == "okunamadi"
    assert "elle ekleyin" in p["mesaj"]
    assert p["onceki_sha256"] is not None


def test_plan_istemci_yok(sahte):
    """Klasör yoksa plan dosya/klasör oluşturmaz."""
    p = istemciler.plan("vscode", "kur", sahte)
    assert p["sonuc"] == "istemci_yok"
    assert "bulunamadı" in p["mesaj"]
    assert not (Path(sahte["APPDATA"]) / "Code").exists()


def test_plan_dosyayi_degistirmez(sahte):
    """Plan kuru çalışır: dosya baytları aynı kalır, sha256 raporlanır."""
    veri = {"mcpServers": {"baska": {"command": "y"}}, "preferences": {"tema": "koyu"}}
    yol = _claude_dosyasi(sahte, veri)
    once = yol.read_bytes()
    p = istemciler.plan("claude_desktop", "kur", sahte)
    assert yol.read_bytes() == once
    assert p["onceki_sha256"] == hashlib.sha256(once).hexdigest()


def test_gecersiz_eylem(sahte):
    """Bilinmeyen eylem ValueError verir."""
    with pytest.raises(ValueError):
        istemciler.plan("claude_desktop", "sil", sahte)
    with pytest.raises(ValueError):
        istemciler.plan("yok_boyle", "kur", sahte)


def test_bomlu_ayar_dosyasi_okunur_ve_kayit_eklenir(sahte):
    """UTF-8 BOM'lu (Not Defteri / PowerShell 5.1) ayar dosyası reddedilmez: diğer girdiler korunur,
    yedek BOM'lu özgün dosyadan alınır, yazılan dosya BOM'suz olur."""
    yol = Path(sahte["APPDATA"]) / "Claude" / "claude_desktop_config.json"
    yol.parent.mkdir(parents=True)
    ozgun = json.dumps({"mcpServers": {"baska": {"command": "x"}}, "theme": "dark"}).encode("utf-8")
    yol.write_bytes(b"\xef\xbb\xbf" + ozgun)

    p = istemciler.plan("claude_desktop", "kur", sahte)
    assert p["sonuc"] != "okunamadi", p
    istemciler.uygula(p)

    ham = yol.read_bytes()
    assert not ham.startswith(b"\xef\xbb\xbf")
    veri = json.loads(ham.decode("utf-8"))
    assert "ekle" in veri["mcpServers"] and "baska" in veri["mcpServers"]
    assert veri["theme"] == "dark"
    yedekler = list(yol.parent.glob("claude_desktop_config.json" + istemciler.YEDEK_EKI + "*"))
    assert len(yedekler) == 1
    assert yedekler[0].read_bytes() == b"\xef\xbb\xbf" + ozgun
