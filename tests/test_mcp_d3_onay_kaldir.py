"""SIRA4D D3 — KUSUR-68b: onay kaydı silme/yazmada Windows `PermissionError` dayanıklılığı.

Windows'ta onay dosyası kısa süre kilitli kalabilir (antivirüs, eşzamanlı okuyucu): silme ya
da yazma `PermissionError` verirse 3 kez 50 ms arayla yeniden denenir; yine olmazsa çökme
yerine `False` (silme) / Türkçe kısa `PermissionError` (yazma) döner. Yalnız yapay veri;
onay klasörü `tests/conftest.py` içinde geçici dizine alınır (kullanıcı profiline dokunulmaz).
"""

from __future__ import annotations

import os
import time

import pytest

from src.mcp_server import onay

KIMLIK = "0123456789abcdef"
SURUM = "abc123abc123"
ZAMAN = "2026-11-06T10:00:00"


def _kilit(monkeypatch, ad: str, hata_sayisi: int | None) -> dict:
    """`onay.os.<ad>` işlevini ilk `hata_sayisi` çağrıda `PermissionError` fırlatacak biçimde sarar.

    `hata_sayisi=None` ise işlev HER çağrıda kilitli davranır (sayaç `{"n": ...}` döner).
    """
    gercek = getattr(os, ad)
    sayac = {"n": 0}

    def sahte(*a, **k):
        sayac["n"] += 1
        if hata_sayisi is None or sayac["n"] <= hata_sayisi:
            raise PermissionError(13, "Dosya başka bir süreç tarafından kullanılıyor", str(a[0]))
        return gercek(*a, **k)

    monkeypatch.setattr(onay.os, ad, sahte)
    return sayac


# ------------------------------------------------------------------ onay kaldırma
def test_onay_kaldir_iki_permissionerror_sonra_siler(monkeypatch) -> None:
    """İlk iki silme denemesi kilitli, üçüncüsü başarılı: onay kaldırılır, çökme yok."""
    yol = onay.onay_ver(KIMLIK, SURUM, zaman=ZAMAN)
    assert yol.is_file()

    sayac = _kilit(monkeypatch, "unlink", 2)
    assert onay.onay_kaldir(kimlik=KIMLIK) is True
    assert sayac["n"] == 3, f"3 deneme beklenirdi, {sayac['n']} oldu"
    assert not yol.is_file()
    assert onay.durum(KIMLIK, SURUM)["onayli"] is False


def test_onay_kaldir_surekli_kilitli_cokmez(monkeypatch) -> None:
    """Silme hep kilitliyse 3 denemeden sonra `False` döner; dosya yerinde kalır, çökme yok."""
    yol = onay.onay_ver(KIMLIK, SURUM, zaman=ZAMAN)

    sayac = _kilit(monkeypatch, "unlink", None)
    assert onay.onay_kaldir(kimlik=KIMLIK) is False
    assert sayac["n"] == 3, "yeniden deneme 3 ile sınırlı olmalı"
    assert yol.is_file()


def test_onay_kaldir_tum_kayitlar_kilitliyken_cokmez(monkeypatch) -> None:
    """Kimlik verilmeden (tüm kayıtlar) silmede de kilit çökme yaratmaz."""
    onay.onay_ver(KIMLIK, SURUM, zaman=ZAMAN)
    _kilit(monkeypatch, "unlink", None)
    assert onay.onay_kaldir() is False


def test_onay_kaldir_denemeler_arasi_bekler(monkeypatch) -> None:
    """Yeniden denemeler arasında ~50 ms beklenir (toplam iki bekleme ≈ 100 ms)."""
    onay.onay_ver(KIMLIK, SURUM, zaman=ZAMAN)
    _kilit(monkeypatch, "unlink", None)

    bas = time.monotonic()
    assert onay.onay_kaldir(kimlik=KIMLIK) is False
    gecen = time.monotonic() - bas
    assert 0.08 <= gecen < 5.0, f"bekleme beklenen aralıkta değil: {gecen:.3f} sn"


# ------------------------------------------------------------------ onay yazma
def test_onay_ver_iki_permissionerror_sonra_yazar(monkeypatch) -> None:
    """Yazma (os.replace) iki kez kilitlenirse üçüncü denemede onay kaydı oluşur."""
    sayac = _kilit(monkeypatch, "replace", 2)
    yol = onay.onay_ver(KIMLIK, SURUM, zaman=ZAMAN)
    assert sayac["n"] == 3
    assert yol.is_file()
    assert onay.durum(KIMLIK, SURUM)["onayli"] is True


def test_onay_ver_surekli_kilitliyken_turkce_hata(monkeypatch) -> None:
    """Yazma hep kilitliyse çökme yerine kısa Türkçe `PermissionError` verilir; onay yok."""
    onay.onay_kaldir(kimlik=KIMLIK)                 # önceki testten kalan kayıt olmasın
    assert onay.durum(KIMLIK, SURUM)["onayli"] is False
    _kilit(monkeypatch, "replace", None)
    with pytest.raises(PermissionError) as bilgi:
        onay.onay_ver(KIMLIK, SURUM, zaman=ZAMAN)
    assert "kilitli" in str(bilgi.value).lower()
    assert onay.durum(KIMLIK, SURUM)["onayli"] is False
