"""İstemci tablosu ve algılama testleri (SIRA5A A3).

Hepsi sahte ortam sözlüğüyle (tmp_path) çalışır; gerçek profil klasörlerine dokunulmaz.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.mcp_server import istemciler


@pytest.fixture()
def sahte(tmp_path, monkeypatch):
    """Windows dalı sabitlenmiş sahte profil klasörleri."""
    monkeypatch.setattr("src.plat._ZORLA", "windows")
    appdata = tmp_path / "AppData" / "Roaming"
    ev = tmp_path / "Ev"
    appdata.mkdir(parents=True)
    ev.mkdir(parents=True)
    return {"APPDATA": str(appdata), "USERPROFILE": str(ev)}


def test_tablo_icerigi():
    """Tablo altı uygulamayı içerir (Codex ve Antigravity dahil); Claude Code yoktur."""
    kimlikler = [i.kimlik for i in istemciler.ISTEMCILER]
    assert kimlikler == ["claude_desktop", "cursor", "vscode", "gemini_cli", "codex",
                         "antigravity"]
    vscode = istemciler.istemci("vscode")
    assert vscode.kok_anahtar == "servers"
    assert vscode.tur_alani is True
    assert vscode.dogrulama_gerekir is True
    assert istemciler.istemci("cursor").tur_alani is False


def test_bilinmeyen_kimlik():
    """Bilinmeyen kimlik Türkçe hata verir."""
    with pytest.raises(ValueError) as hata:
        istemciler.istemci("yok_boyle_bir_sey")
    assert "Bilinmeyen yapay zekâ uygulaması" in str(hata.value)


def test_ayar_yolu_windows(sahte):
    """Windows'ta yollar APPDATA / USERPROFILE tabanlıdır."""
    claude = istemciler.ayar_yolu(istemciler.istemci("claude_desktop"), sahte)
    assert claude == Path(sahte["APPDATA"]) / "Claude" / "claude_desktop_config.json"
    cursor = istemciler.ayar_yolu(istemciler.istemci("cursor"), sahte)
    assert cursor == Path(sahte["USERPROFILE"]) / ".cursor" / "mcp.json"
    # Taban ortamda yoksa yol da yoktur.
    assert istemciler.ayar_yolu(istemciler.istemci("cursor"), {}) is None
    assert istemciler.ayar_klasoru(istemciler.istemci("cursor"), {}) is None


def test_algila_karisik(sahte):
    """Kurulu/kayıtlı/bozuk durumlar birlikte doğru raporlanır."""
    appdata = Path(sahte["APPDATA"])
    ev = Path(sahte["USERPROFILE"])

    claude_klasor = appdata / "Claude"
    claude_klasor.mkdir()
    (claude_klasor / "claude_desktop_config.json").write_text(
        json.dumps({"mcpServers": {"ekle": {"command": "x"}}}), encoding="utf-8")

    (ev / ".cursor").mkdir()                                   # klasör var, dosya yok

    gemini = ev / ".gemini"
    gemini.mkdir()
    (gemini / "settings.json").write_text("{bozuk", encoding="utf-8")   # JSONC/bozuk → okunamadı

    sonuc = {k["kimlik"]: k for k in istemciler.algila(sahte)}
    assert set(sonuc) == {"claude_desktop", "cursor", "vscode", "gemini_cli", "codex", "antigravity"}

    claude = sonuc["claude_desktop"]
    assert claude["kurulu"] is True and claude["dosya_var"] is True
    assert claude["ekle_kayitli"] is True
    assert claude["dogrulama_gerekir"] is False
    assert claude["yol"] == str(claude_klasor / "claude_desktop_config.json")

    cursor = sonuc["cursor"]
    assert cursor["kurulu"] is True and cursor["dosya_var"] is False
    assert cursor["ekle_kayitli"] is False

    vscode = sonuc["vscode"]
    assert vscode["kurulu"] is False and vscode["dosya_var"] is False
    assert vscode["ekle_kayitli"] is False
    assert vscode["dogrulama_gerekir"] is True

    gemini_kayit = sonuc["gemini_cli"]
    assert gemini_kayit["kurulu"] is True and gemini_kayit["dosya_var"] is True
    assert gemini_kayit["ekle_kayitli"] is None


def test_algila_kok_anahtar_sozluk_degil(sahte):
    """`mcpServers` sözlük değilse kayıt durumu bilinmez."""
    klasor = Path(sahte["APPDATA"]) / "Claude"
    klasor.mkdir()
    (klasor / "claude_desktop_config.json").write_text(json.dumps({"mcpServers": ["ekle"]}),
                                                      encoding="utf-8")
    sonuc = {k["kimlik"]: k for k in istemciler.algila(sahte)}
    assert sonuc["claude_desktop"]["ekle_kayitli"] is None


def test_algila_ekle_yok(sahte):
    """Kayıt dosyası var ama `ekle` girdisi yoksa kayıtlı değildir."""
    klasor = Path(sahte["APPDATA"]) / "Claude"
    klasor.mkdir()
    (klasor / "claude_desktop_config.json").write_text(json.dumps({"mcpServers": {"baska": {}}}),
                                                      encoding="utf-8")
    sonuc = {k["kimlik"]: k for k in istemciler.algila(sahte)}
    assert sonuc["claude_desktop"]["ekle_kayitli"] is False


def test_mac_dali(tmp_path, monkeypatch):
    """Mac'te yollar HOME altındaki Application Support / nokta klasörleridir."""
    monkeypatch.setattr("src.plat._ZORLA", "mac")
    ortam = {"HOME": str(tmp_path)}
    claude = istemciler.ayar_yolu(istemciler.istemci("claude_desktop"), ortam)
    assert claude == tmp_path / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    cursor = istemciler.ayar_yolu(istemciler.istemci("cursor"), ortam)
    assert cursor == tmp_path / ".cursor" / "mcp.json"
    assert istemciler.ayar_klasoru(istemciler.istemci("claude_desktop"), ortam) == (
        tmp_path / "Library" / "Application Support" / "Claude"
    )
