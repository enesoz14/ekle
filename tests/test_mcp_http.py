"""SIRA4A M6 — Yerel HTTP taşıma (4.2) ve istemci kayıt parçası (4.4b) testleri.

Denetlenenler:
* HTTP taşıması YALNIZ ``127.0.0.1`` üzerinde dinler; ``0.0.0.0`` ve LAN adresleri anlaşılır
  Türkçe hatayla reddedilir (müvekkil verisi makine dışına çıkmaz).
* Port sabittir (47654) ve ``EKLE_MCP_PORT`` ile değiştirilebilir; bozuk port reddedilir.
* Gerçek ``mcp`` 2.x istemcisi alt süreçte başlatılan sunucuya streamable HTTP ile bağlanır
  (``initialize`` + ``tools/list``); yapay veri gerekmez, Ollama çağrılmaz.
* `kayit.py` kopyalanabilir JSON parçası üretir: kurulu uygulamada sabit ``EKLE.exe`` yolu +
  ``--mcp``, geliştirmede ``python -m src.mcp_server``; yollar sürüm numarası içermez.
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

PROJE_KOK = Path(__file__).resolve().parents[1]
KORUMA_DIZIN = PROJE_KOK / "tools" / "_koruma"


def alt_surec_ortami(**ek: str) -> dict[str, str]:
    """Alt süreç ortamı: proje kökü `sys.path`te (geliştirme koruma kancası varsa o da)."""
    yollar = [str(PROJE_KOK)]
    if KORUMA_DIZIN.is_dir():
        yollar.insert(0, str(KORUMA_DIZIN))
    return {"PYTHONPATH": os.pathsep.join(yollar), **ek}


def _bos_port() -> int:
    """İşletim sisteminden boş bir yerel port alır (test için)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as soket:
        soket.bind(("127.0.0.1", 0))
        return int(soket.getsockname()[1])


def _portu_bekle(port: int, sure: float = 90.0) -> bool:
    """Sunucu `port`u dinlemeye başlayana kadar bekler."""
    bitis = time.monotonic() + sure
    while time.monotonic() < bitis:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as soket:
            soket.settimeout(1.0)
            if soket.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.25)
    return False


# ------------------------------------------------------------------ 1) adres doğrulama
def test_http_adresi_varsayilan_loopback_sabit_port() -> None:
    """Varsayılan adres ``127.0.0.1`` ve port sabit 47654 (ortam değişkeni yokken)."""
    from src.mcp_server import server as mcp_server

    with pytest.MonkeyPatch.context() as yama:
        yama.delenv(mcp_server.HTTP_PORT_ORTAM_DEGISKENI, raising=False)
        assert mcp_server.http_adresi() == ("127.0.0.1", 47654)
        assert mcp_server.http_url() == "http://127.0.0.1:47654/mcp"
        # `localhost` yazımı loopback'e çevrilir; başka ad kabul edilmez.
        assert mcp_server.http_adresi("localhost")[0] == "127.0.0.1"


@pytest.mark.parametrize("adres", ["0.0.0.0", "192.168.1.20", "10.0.0.5", "::", "", "ekle.local"])
def test_http_dis_adres_reddedilir(adres: str) -> None:
    """Loopback dışı adresler anlaşılır Türkçe hatayla reddedilir (4.2)."""
    from src.mcp_server import server as mcp_server

    with pytest.raises(ValueError) as hata:
        mcp_server.http_adresi(adres)
    assert "127.0.0.1" in str(hata.value)
    assert "yalnız" in str(hata.value)


def test_http_dis_adresle_sunucu_acilmaz() -> None:
    """`calistir(["--http", "--host", "0.0.0.0"])` sunucuyu başlatmadan Türkçe hata verir."""
    from src.mcp_server import server as mcp_server

    with pytest.raises(SystemExit) as hata:
        mcp_server.calistir(["--http", "--host", "0.0.0.0", "--port", "47654"])
    assert "127.0.0.1" in str(hata.value.code)


def test_http_portu_ortam_degiskeniyle_degisir() -> None:
    """`EKLE_MCP_PORT` geçerli portu ezer; bozuk/aralık dışı port reddedilir."""
    from src.mcp_server import server as mcp_server

    with pytest.MonkeyPatch.context() as yama:
        yama.setenv(mcp_server.HTTP_PORT_ORTAM_DEGISKENI, "50123")
        assert mcp_server.http_adresi()[1] == 50123
        assert mcp_server.http_url() == "http://127.0.0.1:50123/mcp"
        # Açık argüman ortam değişkeninden önce gelir.
        assert mcp_server.http_adresi(port=48000)[1] == 48000
        for bozuk in ("abc", "0", "70000", ""):
            yama.setenv(mcp_server.HTTP_PORT_ORTAM_DEGISKENI, bozuk)
            if bozuk == "":       # boş değer varsayılana döner
                assert mcp_server.http_adresi()[1] == mcp_server.VARSAYILAN_HTTP_PORTU
                continue
            with pytest.raises(ValueError) as hata:
                mcp_server.http_adresi()
            assert "Geçersiz port" in str(hata.value)


def test_http_secenekleri_ayiklanir() -> None:
    """`--http`, `--host`, `--port` (ayrı ya da `=` biçimi) tanınır; bilinmeyen seçenek hata."""
    from src.mcp_server import server as mcp_server

    assert mcp_server._argumanlari_ayikla(["--http"]) == (True, None, None)
    assert mcp_server._argumanlari_ayikla([]) == (False, None, None)
    assert mcp_server._argumanlari_ayikla(["--http", "--port", "49000"]) == (True, None, "49000")
    assert mcp_server._argumanlari_ayikla(["--http", "--port=49001"]) == (True, None, "49001")
    assert mcp_server._argumanlari_ayikla(["--host", "127.0.0.1"]) == (False, "127.0.0.1", None)
    with pytest.raises(SystemExit) as hata:
        mcp_server._argumanlari_ayikla(["--guvenli-degil"])
    assert "--guvenli-degil" in str(hata.value.code)
    with pytest.raises(SystemExit):
        mcp_server._argumanlari_ayikla(["--port"])


# ------------------------------------------------------- 2) gerçek HTTP istemcisi (stdio yok)
def test_http_streamable_initialize_ve_arac_listesi(tmp_path: Path) -> None:
    """Alt süreçteki sunucuya streamable HTTP ile bağlanılır: initialize + tools/list."""
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    (tmp_path / "ayarlar.json").write_text(json.dumps({"mcp_http_etkin": True}), encoding="utf-8")
    port = _bos_port()
    surec = subprocess.Popen(
        [sys.executable, "-m", "src.mcp_server", "--http", "--port", str(port)],
        cwd=str(PROJE_KOK),
        env={**os.environ, **alt_surec_ortami(EKLE_AYAR_KLASORU=str(tmp_path))},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert _portu_bekle(port), "HTTP sunucusu dinlemeye başlamadı"
        adres = f"http://127.0.0.1:{port}/mcp"

        async def tur() -> tuple[str, list[str]]:
            async with streamable_http_client(adres) as (okuma, yazma, *_):
                async with ClientSession(okuma, yazma) as istemci:
                    bilgi = await istemci.initialize()
                    liste = await istemci.list_tools()
                    return bilgi.server_info.name, [a.name for a in liste.tools]

        sunucu_adi, adlar = asyncio.run(asyncio.wait_for(tur(), timeout=180))
    finally:
        surec.terminate()
        try:
            surec.wait(timeout=30)
        except subprocess.TimeoutExpired:      # pragma: no cover — süreç asılı kaldı
            surec.kill()
    assert sunucu_adi == "EKLE", f"sunucu adı {sunucu_adi!r}; 'EKLE' bekleniyordu"
    assert adlar, "HTTP taşımasında tools/list boş döndü"
    assert "dava_ac" in adlar, adlar
    json.dumps(adlar)                          # JSON dostu liste


# ------------------------------------------------------------- 3) istemci kayıt parçası
def test_kayit_parcasi_gelistirme_modu_gecerli_json() -> None:
    """Geliştirmede parça ``python -m src.mcp_server`` çağırır; JSON geçerli ve kopyalanabilir."""
    from src.mcp_server import kayit

    assert kayit.donmus_mu() is False, "test geliştirme modunda koşmalı (paketlenmemiş)"
    parca = kayit.istemci_parcasi()
    assert set(parca) == {"mcpServers"}
    tanim = parca["mcpServers"]["ekle"]
    assert tanim["args"] == ["-m", "src.mcp_server"]
    assert Path(tanim["command"]).is_absolute()
    assert tanim["env"]["PYTHONPATH"] == str(PROJE_KOK)
    # Metin de geçerli JSON olmalı (istemci yapılandırmasına doğrudan yapıştırılır).
    metin = kayit.istemci_json()
    assert json.loads(metin) == parca
    assert "mcpServers" in metin


@pytest.mark.windows_only
def test_kayit_parcasi_kurulu_uygulama_sabit_exe() -> None:
    """Kurulu uygulamada parça sabit (sürümsüz) ``EKLE.exe --mcp`` çağırır."""
    from src.mcp_server import kayit

    with pytest.MonkeyPatch.context() as yama:
        yama.setattr(sys, "frozen", True, raising=False)
        yama.setattr(sys, "executable",
                     r"C:\Users\kullanici\AppData\Local\Programs\EKLE\EKLE.exe")
        assert kayit.donmus_mu() is True
        tanim = kayit.istemci_parcasi()["mcpServers"]["ekle"]
        # KUSUR-50: kayıt, konsolsuz ana exe yerine yanındaki konsollu EKLE-mcp.exe'ye işaret eder.
        assert tanim == {"command": r"C:\Users\kullanici\AppData\Local\Programs\EKLE\EKLE-mcp.exe",
                         "args": ["--mcp"]}
        # Sabit yol sürüm numarası içermez (güncellemede bozulmasın).
        assert not any(parca.isdigit() for parca in Path(tanim["command"]).parts)
        assert kayit.sabit_exe_yolu().name == kayit.EXE_ADI


def test_kayit_parcasi_http_bicimi() -> None:
    """HTTP taşıması için parça loopback URL'i taşır (ağa açık adres yazılmaz)."""
    from src.mcp_server import kayit

    with pytest.MonkeyPatch.context() as yama:
        yama.delenv("EKLE_MCP_PORT", raising=False)
        tanim = kayit.istemci_parcasi("http")["mcpServers"]["ekle"]
        assert tanim == {"url": "http://127.0.0.1:47654/mcp"}
        assert "0.0.0.0" not in json.dumps(tanim)
        # `streamable-http` yazımı da kabul edilir (istemci ayarlarındaki ad).
        assert kayit.istemci_tanimi("streamable-http") == tanim


def test_kayit_gecersiz_tasima_turkce_hata() -> None:
    """Bilinmeyen taşıma adı anlaşılır Türkçe hatayla reddedilir."""
    from src.mcp_server import kayit

    with pytest.raises(ValueError) as hata:
        kayit.istemci_parcasi("websocket")
    assert "Geçersiz taşıma" in str(hata.value)
