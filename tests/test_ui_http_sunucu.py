"""Adresle bağlantı sunucusu (D4): `HttpSunucuYoneticisi` — gerçek alt süreç YOK.

`popen` sahte verilir; ayar dosyası `EKLE_AYAR_KLASORU` ile `tmp_path` altındadır. Ağ yok, Qt yok.
"""

from __future__ import annotations

import subprocess

import pytest


class SahteSurec:
    """`subprocess.Popen` dönüşünün asgari taklidi."""

    def __init__(self, bekle_hata: bool = False) -> None:
        self.terminate_cagrildi = 0
        self.kill_cagrildi = 0
        self.wait_cagrildi = 0
        self._bekle_hata = bekle_hata
        self._bitti = False

    def poll(self):
        return 0 if self._bitti else None

    def terminate(self) -> None:
        self.terminate_cagrildi += 1

    def wait(self, timeout=None):
        self.wait_cagrildi += 1
        if self._bekle_hata:
            raise subprocess.TimeoutExpired("sahte", timeout or 3)
        self._bitti = True
        return 0

    def kill(self) -> None:
        self.kill_cagrildi += 1
        self._bitti = True


class SahtePopen:
    """Çağrıları kaydeden sahte `subprocess.Popen`."""

    def __init__(self, bekle_hata: bool = False) -> None:
        self.cagrilar: list = []
        self.surecler: list = []
        self._bekle_hata = bekle_hata

    def __call__(self, argv, **kw):
        self.cagrilar.append((list(argv), kw))
        surec = SahteSurec(self._bekle_hata)
        self.surecler.append(surec)
        return surec


@pytest.fixture
def izole(tmp_path, monkeypatch):
    """Ayar dosyası geçici klasörde, platform Windows dalında sabit."""
    monkeypatch.setattr("src.plat._ZORLA", "windows")
    monkeypatch.setenv("EKLE_AYAR_KLASORU", str(tmp_path / "ekle_ayar"))
    return tmp_path


def test_ayar_kapaliyken_surec_baslamaz(izole):
    from src.ui.http_sunucu import HttpSunucuYoneticisi

    sahte = SahtePopen()
    yonetici = HttpSunucuYoneticisi(popen=sahte)
    assert yonetici.baslat() is False
    assert sahte.cagrilar == []
    assert yonetici.calisiyor_mu() is False


def test_ayar_acikken_http_ile_baslar_ve_tek_surec(izole):
    from src.ayarlar import yaz
    from src.mcp_server import kayit
    from src.ui.http_sunucu import HttpSunucuYoneticisi

    yaz("mcp_http_etkin", True)
    sahte = SahtePopen()
    yonetici = HttpSunucuYoneticisi(popen=sahte)

    assert yonetici.baslat() is True
    assert len(sahte.cagrilar) == 1
    argv, kw = sahte.cagrilar[0]
    assert argv[-1] == "--http"
    tanim = kayit.istemci_tanimi("stdio")
    assert argv[:len([tanim["command"], *tanim["args"]])] == [tanim["command"], *tanim["args"]]
    assert kw["stdin"] is subprocess.DEVNULL
    assert kw["stdout"] is subprocess.DEVNULL
    assert kw["stderr"] is subprocess.DEVNULL

    assert yonetici.calisiyor_mu() is True
    assert yonetici.baslat() is True                      # ikinci kez yeni süreç açılmaz
    assert len(sahte.cagrilar) == 1


def test_durdur_terminate_cagirir(izole):
    from src.ayarlar import yaz
    from src.ui.http_sunucu import HttpSunucuYoneticisi

    yaz("mcp_http_etkin", True)
    sahte = SahtePopen()
    yonetici = HttpSunucuYoneticisi(popen=sahte)
    yonetici.baslat()
    yonetici.durdur()

    surec = sahte.surecler[0]
    assert surec.terminate_cagrildi == 1
    assert surec.wait_cagrildi == 1
    assert surec.kill_cagrildi == 0
    assert yonetici.calisiyor_mu() is False


def test_durdurma_zaman_asiminda_kill(izole):
    from src.ayarlar import yaz
    from src.ui.http_sunucu import HttpSunucuYoneticisi

    yaz("mcp_http_etkin", True)
    sahte = SahtePopen(bekle_hata=True)
    yonetici = HttpSunucuYoneticisi(popen=sahte)
    yonetici.baslat()
    yonetici.durdur()

    surec = sahte.surecler[0]
    assert surec.terminate_cagrildi == 1
    assert surec.kill_cagrildi == 1
    assert yonetici.calisiyor_mu() is False


def test_popen_hatasi_cokmez(izole):
    from src.ayarlar import yaz
    from src.ui.http_sunucu import HttpSunucuYoneticisi

    yaz("mcp_http_etkin", True)

    def patlayan(argv, **kw):
        raise OSError("başlatılamadı")

    yonetici = HttpSunucuYoneticisi(popen=patlayan)
    assert yonetici.baslat() is False
    assert yonetici.calisiyor_mu() is False
