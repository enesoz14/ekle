"""Dışarıya veri gitmiyor.

MCP araçları ve motor çalışırken ağ çağrıları izlenir (`socket.connect/create_connection`,
`getaddrinfo`, `requests` bağdaştırıcısı, `urllib.request.urlopen`, `http.client`). Yalnız
`127.0.0.1:11434` (Ollama) ve `127.0.0.1:47654` (MCP HTTP) izinlidir; `src/updater.py` dışında
hiçbir modül `http` istemcisi içe aktarmaz. Gerçek bağlantı HİÇ kurulmaz: izlenen her çağrı
kaydedilip bağlantı reddi ile döndürülür (Ollama "kapalı" gibi davranır; yedek yol çalışır).
"""

from __future__ import annotations

import ast
import socket
import threading
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

import pytest
import requests

from src.ai_local import ollama_client
from src.session import CaseSession
from tests._session_yardim import dava_kur
from tests.test_mcp_okuma import arac_cagir, arac_json, sunucu_kur
from tests.test_mcp_onay import onayla

KOK = Path(__file__).resolve().parents[1]
IZINLI_ADRESLER = {("127.0.0.1", 11434), ("127.0.0.1", 47654)}
YEREL_ADLAR = {"127.0.0.1", "localhost", "::1"}
_YEREL = threading.local()


def _norm(host, port) -> tuple[str, int | None]:
    host = "127.0.0.1" if str(host).lower() in ("localhost", "::1", "127.0.0.1") else str(host)
    return host, (int(port) if port not in (None, "") else None)


class AgIzleyici:
    """Ağ giriş noktalarını izler; bağlantıyı reddederek hiçbir veriyi dışarı bırakmaz."""

    def __init__(self) -> None:
        self.kayitlar: list[tuple[str, str, int | None]] = []     # (kaynak, host, port)

    def _kaydet(self, kaynak: str, host, port) -> None:
        h, p = _norm(host, port)
        self.kayitlar.append((kaynak, h, p))

    def ihlaller(self) -> list[tuple]:
        # getaddrinfo yalnız ad çözümlemesidir: yerel adlar izinli, başka ad = dış istek
        sonuc = []
        for kaynak, h, p in self.kayitlar:
            if kaynak == "getaddrinfo":
                if h != "127.0.0.1":
                    sonuc.append((kaynak, h, p))
            elif (h, p) not in IZINLI_ADRESLER:
                sonuc.append((kaynak, h, p))
        return sonuc

    def adresler(self) -> set[tuple[str, int | None]]:
        return {(h, p) for k, h, p in self.kayitlar if k != "getaddrinfo"}


@pytest.fixture
def ag(monkeypatch) -> AgIzleyici:
    ollama_client.baglanti_korumasi_sifirla()   # önceki testin reddi yoklamayı ağa çıkmaktan alıkoymasın
    izleyici = AgIzleyici()
    gercek_socketpair = socket.socketpair
    gercek_connect = socket.socket.connect
    gercek_connect_ex = socket.socket.connect_ex

    def socketpair(*a, **k):                # asyncio iç kanalı (loopback, rastgele port): izlenmez
        _YEREL.ic = getattr(_YEREL, "ic", 0) + 1
        try:
            return gercek_socketpair(*a, **k)
        finally:
            _YEREL.ic -= 1

    def connect(self, adres):
        if getattr(_YEREL, "ic", 0):
            return gercek_connect(self, adres)
        host, port = adres[0], adres[1]
        izleyici._kaydet("connect", host, port)
        raise ConnectionRefusedError(f"EKLE test: {host}:{port} bağlantısı reddedildi")

    def connect_ex(self, adres):
        if getattr(_YEREL, "ic", 0):
            return gercek_connect_ex(self, adres)
        izleyici._kaydet("connect_ex", adres[0], adres[1])
        return 10061

    def create_connection(adres, *a, **k):
        izleyici._kaydet("create_connection", adres[0], adres[1])
        raise ConnectionRefusedError(f"EKLE test: {adres} reddedildi")

    def getaddrinfo(host, port, *a, **k):
        izleyici._kaydet("getaddrinfo", host, port)
        if str(host).lower() in YEREL_ADLAR or str(host) == "":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", int(port or 0)))]
        raise socket.gaierror("EKLE test: dış ad çözümlemesi engellendi")

    def send(self, istek, **k):
        u = urlparse(istek.url)
        izleyici._kaydet("requests", u.hostname, u.port or (443 if u.scheme == "https" else 80))
        raise requests.ConnectionError("EKLE test: requests bağlantısı reddedildi")

    def urlopen(url, *a, **k):
        u = urlparse(url if isinstance(url, str) else url.full_url)
        izleyici._kaydet("urlopen", u.hostname, u.port or (443 if u.scheme == "https" else 80))
        raise OSError("EKLE test: urlopen reddedildi")

    import http.client

    def http_connect(self):
        izleyici._kaydet("http.client", self.host, self.port)
        raise ConnectionRefusedError("EKLE test: http.client reddedildi")

    monkeypatch.setattr(socket, "socketpair", socketpair)
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(socket, "create_connection", create_connection)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(http.client.HTTPConnection, "connect", http_connect)
    monkeypatch.setattr(http.client.HTTPSConnection, "connect", http_connect)
    return izleyici


# ------------------------------------------------------------ izleyicinin kendi sınaması
def test_izleyici_dis_adresi_yakalar(ag) -> None:
    """İzleyici çalışıyor: dış adrese her yoldan yapılan çağrı ihlal olarak kaydedilir."""
    with pytest.raises(requests.ConnectionError):
        requests.get("https://ornek-dis-adres.test/x", timeout=1)
    with pytest.raises(OSError):
        socket.create_connection(("203.0.113.9", 443), timeout=1)
    with pytest.raises(OSError):
        urllib.request.urlopen("https://ornek-dis-adres.test/y")
    kaynaklar = {k for k, _, _ in ag.ihlaller()}
    assert {"requests", "create_connection", "urlopen"} <= kaynaklar


def test_izleyici_izinli_adresleri_ihlal_saymaz(ag) -> None:
    for adres in (("127.0.0.1", 11434), ("localhost", 11434), ("127.0.0.1", 47654)):
        with pytest.raises(OSError):
            socket.create_connection(adres, timeout=1)
    assert ag.ihlaller() == []
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", 8080), timeout=1)      # izinsiz port
    assert ag.ihlaller() == [("create_connection", "127.0.0.1", 8080)]


# --------------------------------------------------------------------- tam akış
def _akis(tmp_path: Path, use_llm: bool) -> tuple[CaseSession, object]:
    dilekce, klasor = dava_kur(tmp_path)
    oturum = CaseSession(use_llm=use_llm, ocr=False)
    sunucu = sunucu_kur(oturum)
    arac_json(sunucu, "dava_ac", {"dilekce": str(dilekce), "klasor": str(klasor),
                                  "cikti": str(tmp_path / "cikti")})
    arac_json(sunucu, "dilekce_analiz")
    arac_json(sunucu, "kararlari_tamamla", {"onayla": True})
    arac_json(sunucu, "klasor_tara")
    arac_json(sunucu, "ek_eslestir")
    return oturum, sunucu


@pytest.mark.parametrize("use_llm", [False, True], ids=["llm_kapali", "llm_acik_ollama_yok"])
def test_tam_akis_onaysiz_ve_onayli_yalniz_izinli_adresler(tmp_path: Path, ag, use_llm) -> None:
    """dava_ac -> ... -> disa_aktar (onaysız), sonra onaylı sayfa_metni + disa_aktar."""
    oturum, sunucu = _akis(tmp_path, use_llm)
    for arac in ("acikta_kalanlar", "hakem_dosyasi", "belge_listesi", "veri_gonderme_onayi_iste"):
        arac_json(sunucu, arac)
    arac_cagir(sunucu, "cevir", {})              # Ollama yoksa Türkçe hata; yine de dışarı gitmez
    arac_json(sunucu, "disa_aktar", {"mod": "Tek PDF"})          # onaysız

    onayla(oturum)
    belge = oturum.engine.documents[0]
    arac_json(sunucu, "sayfa_metni", {"belge_id": belge.id, "sayfalar": [1]})
    arac_json(sunucu, "disa_aktar", {"mod": "İkisi"})            # onaylı
    arac_json(sunucu, "disa_aktar", {"mod": "UYAP"})

    assert ag.ihlaller() == [], f"izinsiz ağ erişimi: {ag.ihlaller()}"
    assert ag.adresler() <= IZINLI_ADRESLER
    if use_llm:
        assert ("127.0.0.1", 11434) in ag.adresler(), "Ollama yoklaması hiç yapılmadı (izleyici kör?)"


def test_masaustu_yolu_da_yalniz_yerel(tmp_path: Path, ag) -> None:
    """Masaüstü motoru (CaseSession) tam akışı: analiz → eşleştirme → dışa aktarma."""
    from src.models.schemas import ExportMode

    dilekce, klasor = dava_kur(tmp_path)
    o = CaseSession(use_llm=True, ocr=False)
    o.open_case(dilekce, klasor, tmp_path / "cikti")
    o.analyze()
    o.decide(apply_fix=False, add_table=True)
    o.index()
    o.match()
    o.export(ExportMode.BOTH)
    assert ag.ihlaller() == [], ag.ihlaller()


# ------------------------------------------------------------------ statik bekçiler
_AG_MODULLERI = {"requests", "urllib.request", "http.client", "socket", "smtplib", "ftplib",
                 "httpx", "aiohttp", "websockets", "websocket", "telnetlib", "xmlrpc.client",
                 "poplib", "imaplib", "urllib3", "ollama", "openai", "anthropic"}
#: modül -> izinli dosyalar (proje kuralı: Ollama çağrıları yalnız ollama_client; updater istisna)
_IZINLI = {
    "requests": {"src/ai_local/ollama_client.py"},
    "urllib.request": {"src/updater.py"},
}


def _icerilen_moduller(yol: Path) -> set[str]:
    agac = ast.parse(yol.read_text(encoding="utf-8-sig"))
    bulunan: set[str] = set()
    for dugum in ast.walk(agac):
        if isinstance(dugum, ast.Import):
            bulunan |= {a.name for a in dugum.names}
        elif isinstance(dugum, ast.ImportFrom) and dugum.module:
            bulunan.add(dugum.module)
            bulunan |= {f"{dugum.module}.{a.name}" for a in dugum.names}
    return bulunan


def test_ag_istemcisi_yalniz_izinli_dosyalarda_ice_aktarilir() -> None:
    ihlal = []
    for yol in sorted((KOK / "src").rglob("*.py")):
        goreli = yol.relative_to(KOK).as_posix()
        for mod in _icerilen_moduller(yol):
            for yasak in _AG_MODULLERI:
                if mod == yasak or mod.startswith(yasak + "."):
                    if goreli not in _IZINLI.get(yasak, set()):
                        ihlal.append((goreli, mod))
    assert not ihlal, f"izinsiz ağ içe aktarımı: {ihlal}"


def test_ollama_istemcisi_yalniz_yerel_adrese_izin_verir() -> None:
    from src.ai_local import ollama_client

    assert ollama_client.validate_base_url("http://localhost:11434")
    assert ollama_client.validate_base_url("http://127.0.0.1:11434/")
    for kotu in ("http://example.com:11434", "http://192.168.1.5:11434", "http://10.0.0.1",
                 "https://api.openai.com", "ftp://localhost", "http://localhost.evil.com"):
        with pytest.raises(ValueError):
            ollama_client.validate_base_url(kotu)


def test_mcp_http_yalniz_loopback_ve_sabit_port() -> None:
    from src.mcp_server import server as srv

    assert srv.http_adresi() == ("127.0.0.1", 47654)
    for kotu in ("0.0.0.0", "192.168.1.10", "example.com", ""):
        with pytest.raises(ValueError):
            srv.http_adresi(kotu)


def test_updater_yalniz_get_ve_kullanici_verisi_gondermez() -> None:
    """`src/updater.py`: istek gövdesi (data=) yok; yalnız GET ile manifest/kurulum indirir."""
    kaynak = (KOK / "src" / "updater.py").read_text(encoding="utf-8-sig")
    agac = ast.parse(kaynak)
    for d in ast.walk(agac):
        if isinstance(d, ast.Call):
            ad = getattr(d.func, "attr", getattr(d.func, "id", ""))
            if ad in ("Request", "urlopen"):
                assert not any(k.arg == "data" for k in d.keywords), "updater istek gövdesi gönderiyor"
                assert not any(k.arg == "method" and getattr(k.value, "value", "GET") != "GET"
                               for k in d.keywords), "updater GET dışı yöntem kullanıyor"
