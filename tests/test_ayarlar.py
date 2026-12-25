"""Kalıcı kullanıcı ayarları testleri (SIRA5A A1).

Gerçek kullanıcı profiline dokunulmaz: `EKLE_AYAR_KLASORU` her testte `tmp_path`e
yönlendirilir; değişken yokken yol kuralı `yollar.ayar_dizini` taklit edilerek sınanır.
"""
from __future__ import annotations

import json

import pytest

from src import ayarlar
from src.plat import yollar


@pytest.fixture()
def klasor(tmp_path, monkeypatch):
    """Ayar klasörünü sahte klasöre yönlendir."""
    monkeypatch.setenv("EKLE_AYAR_KLASORU", str(tmp_path))
    return tmp_path


def test_degisken_klasoru_kullanilir(klasor):
    """EKLE_AYAR_KLASORU doluysa ayar dosyası oradadır."""
    assert ayarlar.ayar_dosyasi() == klasor / "ayarlar.json"


def test_degisken_yokken_ayar_dizini_kullanilir(tmp_path, monkeypatch):
    """Değişken yokken `yollar.ayar_dizini()` altındaki ayarlar.json kullanılır."""
    monkeypatch.delenv("EKLE_AYAR_KLASORU", raising=False)
    monkeypatch.setattr(yollar, "ayar_dizini", lambda: tmp_path)
    assert ayarlar.ayar_dosyasi() == tmp_path / "ayarlar.json"


def test_varsayilan_false(klasor):
    """Dosya yokken MCP HTTP kapalıdır ve varsayılanlar döner."""
    assert ayarlar.mcp_http_etkin() is False
    assert ayarlar.oku() == ayarlar.VARSAYILANLAR
    assert ayarlar.VARSAYILANLAR["mcp_http_etkin"] is False
    assert ayarlar.AYAR_KLASORU_DEGISKENI == "EKLE_AYAR_KLASORU"


def test_yaz_oku_true(klasor):
    """Yazılan değer geri okunur."""
    ayarlar.yaz("mcp_http_etkin", True)
    assert ayarlar.mcp_http_etkin() is True
    ham = json.loads((klasor / "ayarlar.json").read_text(encoding="utf-8"))
    assert ham == {"mcp_http_etkin": True}
    # Atomik yazma kalıntısı kalmaz.
    assert sorted(p.name for p in klasor.iterdir()) == ["ayarlar.json"]


def test_bozuk_json_varsayilan(klasor, caplog):
    """Bozuk dosya çökme yapmaz, varsayılanlar geçerli olur."""
    (klasor / "ayarlar.json").write_text("{bozuk json", encoding="utf-8")
    assert ayarlar.oku() == ayarlar.VARSAYILANLAR
    assert ayarlar.mcp_http_etkin() is False


def test_ust_duzey_sozluk_degil(klasor):
    """Üst düzey liste ise varsayılanlar döner."""
    (klasor / "ayarlar.json").write_text("[1, 2, 3]", encoding="utf-8")
    assert ayarlar.oku() == ayarlar.VARSAYILANLAR


def test_metin_true_bool_degil(klasor):
    """Metin "true" gerçek boolean sayılmaz."""
    (klasor / "ayarlar.json").write_text('{"mcp_http_etkin": "true"}', encoding="utf-8")
    assert ayarlar.mcp_http_etkin() is False


def test_bilinmeyen_anahtar_hata(klasor):
    """Tanımsız anahtar Türkçe ValueError verir."""
    with pytest.raises(ValueError) as hata:
        ayarlar.yaz("olmayan_anahtar", 1)
    assert "olmayan_anahtar" in str(hata.value)
    assert not (klasor / "ayarlar.json").exists()


def test_yabanci_anahtar_korunur(klasor):
    """Dosyadaki tanımadığımız anahtarlar silinmez."""
    (klasor / "ayarlar.json").write_text('{"yabanci": "deger", "baska": [1]}', encoding="utf-8")
    ayarlar.yaz("mcp_http_etkin", True)
    ham = json.loads((klasor / "ayarlar.json").read_text(encoding="utf-8"))
    assert ham["yabanci"] == "deger"
    assert ham["baska"] == [1]
    assert ham["mcp_http_etkin"] is True
    assert ayarlar.mcp_http_etkin() is True


def test_klasor_olusur(tmp_path, monkeypatch):
    """Alt klasör yoksa yazma sırasında oluşturulur."""
    hedef = tmp_path / "alt" / "derin"
    monkeypatch.setenv("EKLE_AYAR_KLASORU", str(hedef))
    ayarlar.yaz("mcp_http_etkin", True)
    assert (hedef / "ayarlar.json").is_file()
