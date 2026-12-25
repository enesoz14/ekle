"""`ollama_client.pull`: akışlı model indirme (POST /api/pull). Ağ yok; `_session.request` taklit edilir."""
from __future__ import annotations

import json
import threading

import pytest
import requests

from src.ai_local import ollama_client as oc


@pytest.fixture(autouse=True)
def _koruma_sifirla():
    oc.baglanti_korumasi_sifirla()       # sahte bağlantı zaman aşımı sonraki teste taşınmasın
    yield
    oc.baglanti_korumasi_sifirla()


class SahteYanit:
    def __init__(self, satirlar, status=200, hata_sonunda=None):
        self._satirlar = satirlar
        self.status_code = status
        self.text = "govde"
        self.kapandi = False
        self._hata = hata_sonunda

    def iter_lines(self, chunk_size=None):
        for s in self._satirlar:
            yield (json.dumps(s) if isinstance(s, dict) else s).encode()
        if self._hata is not None:
            raise self._hata

    def close(self):
        self.kapandi = True


@pytest.fixture
def istek(monkeypatch):
    kayit = {}

    def kur(yanit=None, hata=None):
        def request(method, url, **kw):
            kayit.update(method=method, url=url, **kw)
            if hata is not None:
                raise hata
            return yanit
        monkeypatch.setattr(oc._session, "request", request)
        return kayit
    return kur


def _satirlar():
    return [
        {"status": "pulling manifest"},
        {"status": "pulling aaa", "digest": "sha256:aaa", "total": 1000, "completed": 100},
        {"status": "pulling bbb", "digest": "sha256:bbb", "total": 500, "completed": 0},
        {"status": "pulling aaa", "digest": "sha256:aaa", "total": 1000, "completed": 600},
        {"status": "pulling bbb", "digest": "sha256:bbb", "total": 500, "completed": 500},
        {"status": "verifying sha256 digest"},
        {"status": "writing manifest"},
        {"status": "success"},
    ]


def test_katmanlar_birlestirilir_ve_istek_dogru_kurulur(istek):
    yanit = SahteYanit(_satirlar())
    kayit = istek(yanit)
    olaylar = []
    oc.pull("bge-m3", lambda i, t, d: olaylar.append((i, t, d)))
    assert kayit["method"] == "POST" and kayit["url"] == "http://127.0.0.1:11434/api/pull"
    assert kayit["json"] == {"model": "bge-m3", "stream": True}
    assert kayit["stream"] is True
    assert kayit["timeout"] == (10.0, 120.0)
    assert olaylar[0] == (0, 0, "Model bilgisi alınıyor")
    assert olaylar[1] == (100, 1000, "İndiriliyor")
    assert olaylar[2] == (100, 1500, "İndiriliyor")          # ikinci katman görününce toplam artar
    assert olaylar[3] == (600, 1500, "İndiriliyor")
    assert olaylar[4] == (1100, 1500, "İndiriliyor")
    assert olaylar[5][2] == "Dosya doğrulanıyor"
    assert olaylar[-1] == (1500, 1500, "Tamamlandı")        # success: sayaçlar tam
    assert yanit.kapandi


def test_error_satiri_turkce_istisna(istek):
    yanit = SahteYanit([{"status": "pulling manifest"},
                        {"error": "pull model manifest: file does not exist"}])
    istek(yanit)
    with pytest.raises(oc.OllamaIndirmeHatasi) as e:
        oc.pull("yok:1b")
    assert "bulunamadı" in str(e.value) and e.value.kalici
    assert yanit.kapandi


def test_ag_hatasi_kalici_degil_ve_unavailable_alt_sinifi(istek):
    istek(SahteYanit([{"error": "pull model manifest: dial tcp: lookup registry.ollama.ai: no such host"}]))
    with pytest.raises(oc.OllamaUnavailableError) as e:
        oc.pull("bge-m3")
    assert isinstance(e.value, oc.OllamaIndirmeHatasi) and not e.value.kalici
    assert "internet" in str(e.value)


def test_disk_dolu_kalici(istek):
    istek(SahteYanit([{"error": "write /x: no space left on device"}]))
    with pytest.raises(oc.OllamaIndirmeHatasi) as e:
        oc.pull("bge-m3")
    assert e.value.kalici and "boş yer" in str(e.value)


def test_iptal_baglantiyi_kapatir(istek):
    iptal = threading.Event()
    yanit = SahteYanit(_satirlar())
    istek(yanit)
    sayac = []

    def ilerleme(i, t, d):
        sayac.append(1)
        if len(sayac) == 2:
            iptal.set()

    with pytest.raises(oc.OllamaIndirmeIptal):
        oc.pull("bge-m3", ilerleme, iptal)
    assert len(sayac) == 2 and yanit.kapandi


def test_onceden_iptal_istek_atmaz(istek):
    kayit = istek(SahteYanit([]))
    iptal = threading.Event()
    iptal.set()
    with pytest.raises(oc.OllamaIndirmeIptal):
        oc.pull("bge-m3", None, iptal)
    assert "url" not in kayit


def test_baglanti_hatasi_unavailable(istek):
    istek(hata=requests.ConnectionError("kapali"))
    with pytest.raises(oc.OllamaUnavailableError):
        oc.pull("bge-m3")


def test_baglanti_zaman_asimi_timeout_alt_sinifi(istek):
    istek(hata=requests.ConnectTimeout("yavas"))
    with pytest.raises(oc.OllamaTimeoutError):
        oc.pull("bge-m3")


def test_akis_ortada_okuma_zaman_asimi(istek):
    istek(SahteYanit([{"status": "pulling manifest"}], hata_sonunda=requests.ReadTimeout("x")))
    with pytest.raises(oc.OllamaTimeoutError):
        oc.pull("bge-m3")


def test_success_gelmeden_biterse_hata(istek):
    istek(SahteYanit([{"status": "pulling manifest"}]))
    with pytest.raises(oc.OllamaUnavailableError):
        oc.pull("bge-m3")


def test_http_hatasi(istek):
    istek(SahteYanit([], status=500))
    with pytest.raises(oc.OllamaIndirmeHatasi):
        oc.pull("bge-m3")


def test_yalniz_yerel_adres(istek):
    with pytest.raises(ValueError):
        oc.pull("bge-m3", base_url="http://example.com:11434")
