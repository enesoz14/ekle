"""SIRA4A M1 — MCP sunucusu iskeleti ve `--mcp` çalışma modu testleri.

Gerçek `mcp` istemcisi (2.x) alt süreçte stdio üzerinden "sahte istemci" olarak sürülür:
`initialize` + `tools/list` yapılır, dönen JSON boş olmamalıdır. Yapay veri gerekmez
(bu adımda yalnız araç kaydı ve giriş modu denetlenir); Ollama/Tesseract çağrılmaz.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

PROJE_KOK = Path(__file__).resolve().parents[1]
KORUMA_DIZIN = PROJE_KOK / "tools" / "_koruma"


def alt_surec_ortami() -> dict[str, str]:
    """Alt süreç ortamı: proje kökü `sys.path`te olsun (geliştirme koruma kancası varsa o da)."""
    yollar = [str(PROJE_KOK)]
    if KORUMA_DIZIN.is_dir():
        # Geliştirme aracı koruması, koruma kancasız python başlatmayı reddeder.
        yollar.insert(0, str(KORUMA_DIZIN))
    return {"PYTHONPATH": os.pathsep.join(yollar)}


def test_arac_listesi_bos_degil() -> None:
    """`olustur_server` araç kaydeder; liste boş değildir ve `dava_ac` içindedir."""
    from src.mcp_server.server import olustur_server
    from src.session import CaseSession

    server = olustur_server(lambda: CaseSession(use_llm=False, ocr=False))
    araclar = asyncio.run(server.list_tools())
    adlar = [a.name for a in araclar]
    assert adlar, "MCP sunucusunda hiç araç kayıtlı değil"
    assert "dava_ac" in adlar, adlar


def test_arac_girdi_semalari_json_dostu() -> None:
    """Her aracın adı, açıklaması ve JSON dostu girdi şeması olur (istemci şemayı okuyabilir)."""
    from src.mcp_server.server import olustur_server
    from src.session import CaseSession

    server = olustur_server(lambda: CaseSession(use_llm=False, ocr=False))
    for arac in asyncio.run(server.list_tools()):
        assert arac.name and isinstance(arac.name, str)
        assert arac.description, f"{arac.name}: açıklama yok (Türkçe açıklama beklenir)"
        assert isinstance(arac.input_schema, dict), f"{arac.name}: girdi şeması sözlük değil"
        assert arac.input_schema.get("type") == "object", arac.input_schema
        json.dumps(arac.input_schema)   # JSON'a çevrilebilir olmalı


def test_stdio_initialize_ve_arac_listesi() -> None:
    """`python -m src.mcp_server` stdio sunucusu: initialize + tools/list gerçek istemciyle."""
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "src.mcp_server"],
        cwd=str(PROJE_KOK),
        env=alt_surec_ortami(),
    )

    async def tur() -> tuple[str, list[dict]]:
        async with stdio_client(params) as (okuma, yazma):
            async with ClientSession(okuma, yazma) as istemci:
                bilgi = await istemci.initialize()
                liste = await istemci.list_tools()
                return bilgi.server_info.name, [
                    {"ad": a.name, "aciklama": a.description or "", "sema": a.input_schema}
                    for a in liste.tools
                ]

    sunucu_adi, araclar = asyncio.run(asyncio.wait_for(tur(), timeout=180))
    assert sunucu_adi == "EKLE", f"sunucu adı {sunucu_adi!r}; 'EKLE' bekleniyordu"
    assert araclar, "tools/list boş döndü"
    ham = json.dumps({"araclar": araclar}, ensure_ascii=False)
    assert json.loads(ham)["araclar"], "araç listesi JSON'a çevrilemedi/boş"
    assert "dava_ac" in [a["ad"] for a in araclar]


def test_mcp_giris_noktasi_qt_ice_aktarmaz() -> None:
    """`src.mcp_server` ve `src.main --mcp` kolu PyQt6 yüklemez (ayrı süreçte denetim)."""
    kod = (
        "import sys, src.main, src.mcp_server.server\n"
        "print('PyQt6' in sys.modules)\n"
        "print(src.main.mcp_modu_isteniyor(['--mcp']))\n"
    )
    sonuc = subprocess.run(
        [sys.executable, "-c", kod],
        cwd=str(PROJE_KOK),
        env={**os.environ, **alt_surec_ortami()},
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert sonuc.returncode == 0, sonuc.stderr
    satirlar = sonuc.stdout.split()
    assert satirlar[0] == "False", f"MCP modu PyQt6 yükledi: {sonuc.stdout}"
    assert satirlar[1] == "True", f"--mcp tanınmadı: {sonuc.stdout}"


def test_mcp_modu_secenegi_taninir() -> None:
    """`--mcp` seçeneği komut satırında tanınır (arayüz açılmaz)."""
    from src import main as uygulama

    assert uygulama.mcp_modu_isteniyor(["--mcp"]) is True
    assert uygulama.mcp_modu_isteniyor([]) is False
    assert uygulama.mcp_modu_isteniyor(["--mcp", "--http"]) is True
