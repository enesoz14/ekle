"""İstemci ayar dosyasına yazma testleri (SIRA5A A5).

Yedekli, yalnız `ekle` girdisine dokunan yazma; hepsi sahte (tmp_path) profil klasöründe.
"""
from __future__ import annotations

import json
from datetime import datetime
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


def _claude(sahte):
    """Claude klasörünü ve ayar dosyası yolunu döndürür."""
    klasor = Path(sahte["APPDATA"]) / "Claude"
    klasor.mkdir(parents=True, exist_ok=True)
    return klasor, klasor / "claude_desktop_config.json"


def _yaz_veri(yol, veri):
    """Ayar dosyasını verilen içerikle yazar."""
    yol.write_text(json.dumps(veri, ensure_ascii=False), encoding="utf-8")


def _yedekler(klasor):
    """Klasördeki yedek dosyaları (eskiden yeniye)."""
    return sorted(klasor.glob("claude_desktop_config.json" + istemciler.YEDEK_EKI + "*"))


def test_kur_diger_girdileri_korur(sahte):
    """Başka sunucu ve başka üst düzey anahtar aynen korunur; yedek alınır."""
    klasor, yol = _claude(sahte)
    _yaz_veri(yol, {"mcpServers": {"baska": {"command": "y"}}, "preferences": {"tema": "koyu"}})
    eski_bayt = yol.read_bytes()

    sonuc = istemciler.kur("claude_desktop", sahte)

    assert sonuc["yazildi"] is True
    assert sonuc["dosya"] == str(yol)
    assert sonuc["yedek"] is not None
    assert Path(sonuc["yedek"]).read_bytes() == eski_bayt
    assert "kapatıp yeniden açın" in sonuc["mesaj"]

    yeni = json.loads(yol.read_text(encoding="utf-8"))
    assert yeni["preferences"] == {"tema": "koyu"}
    assert yeni["mcpServers"]["baska"] == {"command": "y"}
    assert yeni["mcpServers"]["ekle"] == kayit.istemci_tanimi("stdio")


def test_kur_yeni_dosya(sahte):
    """Dosya yokken oluşturulur; yedek alınmaz."""
    klasor, yol = _claude(sahte)
    sonuc = istemciler.kur("claude_desktop", sahte)
    assert sonuc["yazildi"] is True
    assert sonuc["yedek"] is None
    veri = json.loads(yol.read_text(encoding="utf-8"))
    assert list(veri) == ["mcpServers"]
    assert list(veri["mcpServers"]) == ["ekle"]
    assert _yedekler(klasor) == []


def test_kaldir_yalniz_ekle(sahte):
    """Kaldırma yalnız `ekle` girdisini siler; diğerleri kalır."""
    klasor, yol = _claude(sahte)
    assert istemciler.kur("claude_desktop", sahte)["yazildi"] is True
    _yaz_veri(yol, {"mcpServers": {"ekle": {"command": "x"}, "baska": {"command": "y"}},
                    "preferences": {"tema": "koyu"}})

    sonuc = istemciler.kaldir("claude_desktop", sahte)

    assert sonuc["yazildi"] is True
    veri = json.loads(yol.read_text(encoding="utf-8"))
    assert veri["mcpServers"] == {"baska": {"command": "y"}}
    assert veri["preferences"] == {"tema": "koyu"}


def test_kaldir_sonrasi_bos_sozluk_kalir(sahte):
    """Tek girdi `ekle` ise kök anahtar boş sözlük olarak kalır."""
    _klasor, yol = _claude(sahte)
    _yaz_veri(yol, {"mcpServers": {"ekle": {"command": "x"}}})
    assert istemciler.kaldir("claude_desktop", sahte)["yazildi"] is True
    veri = json.loads(yol.read_text(encoding="utf-8"))
    assert veri["mcpServers"] == {}


def test_degisiklik_yok_yazmaz(sahte):
    """Aynı girdi ikinci kez kurulmaz."""
    _klasor, yol = _claude(sahte)
    assert istemciler.kur("claude_desktop", sahte)["yazildi"] is True
    bayt = yol.read_bytes()
    sonuc = istemciler.kur("claude_desktop", sahte)
    assert sonuc["yazildi"] is False
    assert yol.read_bytes() == bayt
    assert "değişiklik gerekmiyor" in sonuc["mesaj"]


def test_yedek_siniri(sahte):
    """Çok sayıda yazmadan sonra en yeni 3 yedek kalır."""
    klasor, yol = _claude(sahte)
    _yaz_veri(yol, {"mcpServers": {}})
    for i in range(5):
        an = datetime(2026, 11, 6, 10, 0, i)
        if i % 2 == 0:
            istemciler.uygula(istemciler.plan("claude_desktop", "kur", sahte), simdi=an)
        else:
            istemciler.uygula(istemciler.plan("claude_desktop", "kaldir", sahte), simdi=an)

    yedekler = _yedekler(klasor)
    assert len(yedekler) <= 3
    assert len(yedekler) == istemciler.EN_COK_YEDEK
    # En yeni üç zaman damgası kalır (10:00:02, 10:00:03, 10:00:04).
    assert yedekler[-1].name.endswith("20261106-100004")


def test_okunamayan_dosya_degismez(sahte):
    """Bozuk JSON bayt bayt korunur, çökme olmaz."""
    _klasor, yol = _claude(sahte)
    yol.write_text("{bozuk", encoding="utf-8")
    once = yol.read_bytes()
    sonuc = istemciler.kur("claude_desktop", sahte)
    assert sonuc["yazildi"] is False
    assert yol.read_bytes() == once
    assert "elle ekleyin" in sonuc["mesaj"]


def test_plan_sonrasi_degisim(sahte):
    """Plan alındıktan sonra dosya değişirse yazılmaz."""
    _klasor, yol = _claude(sahte)
    _yaz_veri(yol, {"mcpServers": {}})
    p = istemciler.plan("claude_desktop", "kur", sahte)
    _yaz_veri(yol, {"mcpServers": {"yeni": {}}})
    sonuc = istemciler.uygula(p)
    assert sonuc["yazildi"] is False
    assert "bu arada değişti" in sonuc["mesaj"]
    assert json.loads(yol.read_text(encoding="utf-8")) == {"mcpServers": {"yeni": {}}}


def test_yazma_hatasi_tmp_birakmaz(sahte, monkeypatch):
    """os.replace hata verirse çökme olmaz, .tmp kalmaz, dosya değişmez."""
    klasor, yol = _claude(sahte)
    _yaz_veri(yol, {"mcpServers": {}})
    once = yol.read_bytes()
    p = istemciler.plan("claude_desktop", "kur", sahte)

    def _hata(*_a, **_k):
        raise PermissionError("kilitli")

    monkeypatch.setattr(istemciler.os, "replace", _hata)
    sonuc = istemciler.uygula(p)

    assert sonuc["yazildi"] is False
    assert "yazılamadı" in sonuc["mesaj"]
    assert "kapatıp yeniden deneyin" in sonuc["mesaj"]
    assert yol.read_bytes() == once
    assert not list(klasor.glob("*.tmp"))


def test_istemci_yok_klasor_olmaz(sahte):
    """Kurulu olmayan uygulama için dosya/klasör oluşturulmaz."""
    sonuc = istemciler.kur("vscode", sahte)
    assert sonuc["yazildi"] is False
    assert "bulunamadı" in sonuc["mesaj"]
    assert not (Path(sahte["APPDATA"]) / "Code").exists()


def test_vscode_tur_alani(sahte):
    """VS Code dosyasına yazılan girdi "type": "stdio" içerir."""
    klasor = Path(sahte["APPDATA"]) / "Code" / "User"
    klasor.mkdir(parents=True)
    yol = klasor / "mcp.json"
    _yaz_veri(yol, {"servers": {"baska": {"command": "y"}}, "inputs": []})

    sonuc = istemciler.kur("vscode", sahte)
    assert sonuc["yazildi"] is True
    veri = json.loads(yol.read_text(encoding="utf-8"))
    assert veri["inputs"] == []
    assert veri["servers"]["baska"] == {"command": "y"}
    assert veri["servers"]["ekle"]["type"] == "stdio"
