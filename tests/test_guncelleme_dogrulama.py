"""Güncelleme doğrulaması: özetsiz sürüm teklif edilmez, https dışına yönlenen adres reddedilir. Ağ kullanılmaz."""

from __future__ import annotations

import hashlib
import io
import json
import logging
import tempfile

import pytest

from src import updater

ADRES = "https://ornek.invalid/latest.json"
KURULUM = "https://ornek.invalid/EKLE_Kurulum_9.9.exe"
ICERIK = b"uydurma kurulum dosyasi"
OZET = hashlib.sha256(ICERIK).hexdigest()


class _Yanit(io.BytesIO):
    """`urlopen` yanıtının testte gereken kısmı."""

    def __init__(self, veri: bytes, son_adres: str) -> None:
        super().__init__(veri)
        self.headers = {"Content-Length": str(len(veri))}
        self._son_adres = son_adres

    def geturl(self) -> str:
        return self._son_adres


def _sahte_ag(monkeypatch, veri: bytes, son_adres: str = "") -> list:
    istekler: list = []

    def ac(req, timeout=None, context=None):
        istekler.append(req.full_url)
        return _Yanit(veri, son_adres or req.full_url)

    monkeypatch.setattr(updater.urllib.request, "urlopen", ac)
    return istekler


def _manifest(**ek) -> bytes:
    return json.dumps({"version": "9.9", "url": KURULUM, **ek}).encode("utf-8")


@pytest.fixture(autouse=True)
def _gecici(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))


@pytest.mark.parametrize("ek", [{}, {"sha256": ""}, {"sha256": "ab"}, {"sha256": "g" * 64},
                                {"sha256": OZET + "0"}, {"sha256": None}])
def test_ozetsiz_surum_teklif_edilmez(monkeypatch, caplog, ek) -> None:
    _sahte_ag(monkeypatch, _manifest(**ek))
    with caplog.at_level(logging.INFO, logger="ekle.updater"):
        assert updater.check_for_update(ADRES, current="1.0") is None
    assert "doğrulama" in caplog.text


def test_sistem_listesi_bosken_paketteki_sertifikalar_kullanilir(monkeypatch) -> None:
    """Temiz Windows'ta GitHub'ın kök sertifikası henüz yüklü değildi; denetim sessizce başarısız oluyordu."""
    monkeypatch.setattr(updater.ssl.SSLContext, "load_default_certs", lambda *a, **k: None)
    baglam = updater._tls_baglami()
    assert baglam.verify_mode == updater.ssl.CERT_REQUIRED and baglam.check_hostname
    assert len(baglam.get_ca_certs()) > 50


def test_istek_sertifika_baglamiyla_yapilir(monkeypatch) -> None:
    gelen: list = []

    def ac(req, timeout=None, context=None):
        gelen.append(context)
        return _Yanit(_manifest(sha256=OZET), req.full_url)

    monkeypatch.setattr(updater.urllib.request, "urlopen", ac)
    assert updater.check_for_update(ADRES, current="1.0") is not None
    assert isinstance(gelen[0], updater.ssl.SSLContext)


def test_dogru_ozetli_surum_teklif_edilir(monkeypatch) -> None:
    _sahte_ag(monkeypatch, _manifest(sha256=OZET.upper()))
    info = updater.check_for_update(ADRES, current="1.0")
    assert info is not None and info.sha256 == OZET


@pytest.mark.parametrize("ozet", ["", "ab"])
def test_ozetsiz_indirme_baslamaz(monkeypatch, ozet) -> None:
    istekler = _sahte_ag(monkeypatch, ICERIK)
    with pytest.raises(RuntimeError):
        updater.download_installer(updater.UpdateInfo("9.9", KURULUM, ozet))
    assert istekler == []


def test_ozeti_tutan_dosya_iner(monkeypatch) -> None:
    _sahte_ag(monkeypatch, ICERIK)
    yol = updater.download_installer(updater.UpdateInfo("9.9", KURULUM, OZET))
    assert yol.read_bytes() == ICERIK


def test_ozeti_tutmayan_dosya_silinir(monkeypatch, tmp_path) -> None:
    _sahte_ag(monkeypatch, b"baska icerik")
    with pytest.raises(RuntimeError):
        updater.download_installer(updater.UpdateInfo("9.9", KURULUM, OZET))
    assert list(tmp_path.rglob("*.exe")) == []


def test_httpye_yonlenen_surum_dosyasi_reddedilir(monkeypatch) -> None:
    _sahte_ag(monkeypatch, _manifest(sha256=OZET), son_adres="http://ornek.invalid/latest.json")
    assert updater.check_for_update(ADRES, current="1.0") is None


def test_httpye_yonlenen_kurulum_reddedilir(monkeypatch, tmp_path) -> None:
    _sahte_ag(monkeypatch, ICERIK, son_adres="http://ornek.invalid/x.exe")
    with pytest.raises(ValueError):
        updater.download_installer(updater.UpdateInfo("9.9", KURULUM, OZET))
    assert list(tmp_path.rglob("*.exe")) == []
