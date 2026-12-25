"""Ollama kapalıyken boş bekleme: bağlantı reddi koruması. Gerçek 11434'e hiç gidilmez: her istek kapalı bir yerel
bağlantı noktasına (ya da testin kendi sunucusuna) yönlendirilir ve gerçek bağlantı denemeleri sayılır."""
from __future__ import annotations

import logging
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from src.ai_local import model_indirici as mi
from src.ai_local import ollama_client as oc
from src.ai_local import subdoc_namer
from src.ui import workers


def _bos_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(autouse=True)
def temiz():
    oc.baglanti_korumasi_sifirla()
    oc.uretim_devre_kesici_sifirla()
    oc.embed_devre_kesici_sifirla()
    oc._resolved.clear()
    yield
    oc.baglanti_korumasi_sifirla()
    oc._resolved.clear()


@pytest.fixture
def ag(monkeypatch):
    """``ag["port"]`` hedef bağlantı noktası, ``ag["istek"]`` ağa gerçekten çıkan adresler."""
    durum = {"port": _bos_port(), "istek": []}
    gercek = oc._session.request

    def yonlendir(method, url, **kw):
        assert ":11434/" in url
        durum["istek"].append(url)
        return gercek(method, url.replace(":11434/", f":{durum['port']}/"), **kw)

    monkeypatch.setattr(oc._session, "request", yonlendir)
    return durum


class _Sunucu(BaseHTTPRequestHandler):
    kod = 200

    def _yanit(self):
        self.send_response(self.kod)
        self.send_header("Content-Length", "13")
        self.end_headers()
        self.wfile.write(b'{"models":[]}')

    do_GET = do_POST = _yanit

    def log_message(self, *a):
        pass


@pytest.fixture
def sunucu():
    acik = []

    def kur(kod: int = 200) -> int:
        s = ThreadingHTTPServer(("127.0.0.1", 0), type("S", (_Sunucu,), {"kod": kod}))
        threading.Thread(target=s.serve_forever, daemon=True).start()
        acik.append(s)
        return s.server_address[1]

    yield kur
    for s in acik:
        s.shutdown()
        s.server_close()


def _suresi_dolsun():
    for kayit in oc._baglanti_engeli.values():
        kayit["an"] -= oc.BAGLANTI_KORUMA_SURESI + 1


def test_varsayilan_adres_ip():
    assert oc.DEFAULT_BASE_URL == "http://127.0.0.1:11434"


def test_art_arda_50_cagrida_en_cok_bir_gercek_deneme(ag):
    for _ in range(10):
        assert oc.is_available() is False
        assert oc.model_available("bge-m3") is False
        for cagri in (lambda: oc.generate("x"), lambda: oc.embed(["x"]), lambda: oc._http("GET", "/api/tags")):
            with pytest.raises(oc.OllamaUnavailableError):
                cagri()
    assert len(ag["istek"]) == 1
    assert oc.erisilemiyor()


def test_sure_dolunca_tek_deneme(ag):
    oc.is_available()
    _suresi_dolsun()
    assert not oc.erisilemiyor()
    for _ in range(5):
        oc.is_available()
    assert len(ag["istek"]) == 2


def test_basarili_taze_yoklama_korumayi_kaldirir(ag, sunucu):
    # Sunucu önce kurulur: macOS koşucusunda kurulumu 30 sn'yi aşıyor ve koruma süresi arada doluyordu.
    acik_port = sunucu()
    assert oc.is_available() is False
    ag["port"] = acik_port                         # Ollama açıldı
    assert oc.is_available() is False              # koruma sürüyor, ağa çıkılmadı
    assert len(ag["istek"]) == 1
    assert oc.is_available(taze=True) is True
    assert not oc.erisilemiyor()
    assert oc.is_available() is True and len(ag["istek"]) == 3


def test_basarisiz_taze_yoklama_agi_dener_koruma_surer(ag):
    oc.is_available()
    assert oc.is_available(taze=True) is False
    assert len(ag["istek"]) == 2 and oc.erisilemiyor()


@pytest.mark.parametrize("kod", [404, 500])
def test_http_hatasi_korumayi_acmaz(ag, sunucu, kod):
    ag["port"] = sunucu(kod)
    for _ in range(3):
        with pytest.raises(oc.OllamaUnavailableError, match=str(kod)):
            oc._http("GET", "/api/tags")
    assert len(ag["istek"]) == 3 and not oc.erisilemiyor()


def test_okuma_zaman_asimi_korumayi_acmaz(ag):
    with socket.socket() as s:                     # bağlantı kurulur, yanıt hiç gelmez
        s.bind(("127.0.0.1", 0))
        s.listen(8)
        ag["port"] = s.getsockname()[1]
        for _ in range(2):
            with pytest.raises(oc.OllamaTimeoutError):
                oc._http("GET", "/api/tags", timeout=0.3)
            with pytest.raises(oc.OllamaTimeoutError):
                oc._http("POST", "/api/generate", {"prompt": "x"}, timeout=oc.UretimSuresi(5.0, 0.3))
    assert len(ag["istek"]) == 4 and not oc.erisilemiyor()


def test_es_zamanli_cagrilar(ag):
    hatalar = []

    def calis():
        try:
            for _ in range(25):
                assert oc.is_available() is False
        except BaseException as exc:  # noqa: BLE001
            hatalar.append(exc)

    def iki_is_parcacigi():
        isler = [threading.Thread(target=calis) for _ in range(2)]
        for t in isler:
            t.start()
        for t in isler:
            t.join(30)
        assert not hatalar

    iki_is_parcacigi()
    assert 1 <= len(ag["istek"]) <= 2              # ilk anda ikisi de deneyebilir
    once = len(ag["istek"])
    _suresi_dolsun()
    iki_is_parcacigi()
    assert len(ag["istek"]) == once + 1            # süre dolunca yalnız biri dener


def test_durum_gostergesi_ve_sunucu_hazirlama_korumayi_atlar(ag, sunucu, monkeypatch):
    oc.is_available()
    ag["port"] = sunucu()
    assert workers.ollama_state()[0] != workers.OLLAMA_DOWN
    assert not oc.erisilemiyor()

    oc.baglanti_korumasi_sifirla()
    ag["port"] = _bos_port()
    oc.is_available()
    ag["port"] = sunucu()
    monkeypatch.setattr(mi.yollar, "ollama_ikili_adaylari", lambda: [])
    assert mi.sunucuyu_hazirla(bekle_sn=0) is True


def test_toplu_adlandirma_erisilemeyince_durur(ag, monkeypatch, caplog):
    monkeypatch.setattr(subdoc_namer, "LLM_TIMEOUT", 20.0, raising=False)
    monkeypatch.setattr(subdoc_namer, "ENRICH_BUDGET", 180.0, raising=False)
    cagri = []
    gercek = oc.generate_json
    monkeypatch.setattr(oc, "generate_json", lambda *a, **k: cagri.append(1) or gercek(*a, **k))
    ogeler = [("Fatura", f"Deneme metni {i}", f"Kural adı {i}", None) for i in range(5)]
    with caplog.at_level(logging.WARNING, logger=subdoc_namer.log.name):
        assert subdoc_namer.enrich_many(ogeler) == [f"Kural adı {i}" for i in range(5)]
    assert len(cagri) == 1 and len(ag["istek"]) == 1
    satirlar = [r for r in caplog.records if r.name == subdoc_namer.log.name]
    assert len(satirlar) == 1 and "5 belge" in satirlar[0].getMessage()
