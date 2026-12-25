"""4.4b — yapay zekâ uygulamalarına EKLE'yi MCP sunucusu olarak kaydetme (yapılandırma parçası).

Bu modül yalnız kopyalanabilir yapılandırma verisini üretir; istemci dosyalarına yazmak masaüstü
uygulamasının işidir (5.2/5.3). Kurulu uygulamada kayıt, ana `EKLE.exe` ile aynı klasördeki
konsollu `EKLE-mcp.exe`'ye işaret eder (KUSUR-50: ana exe konsolsuzdur, stdio'ya bağlanamayabilir).
Yol sürüm numarası içermez; güncelleyici exe'yi aynı yerde değiştirdiği için kayıtlar güncel kalır.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Optional

from src.mcp_server.server import http_url
from src.plat import yollar

SUNUCU_ADI = "ekle"
EXE_ADI = yollar.MCP_EXE_ADI
_PROJE_KOK = Path(__file__).resolve().parent.parent.parent


def donmus_mu() -> bool:
    """PyInstaller ile paketlenmiş (kurulu) uygulama mı çalışıyor?"""
    return bool(getattr(sys, "frozen", False))


def sabit_exe_yolu(yerel_veri: Optional[str] = None) -> Path:
    """Kurulu MCP giriş dosyasının sürümden bağımsız sabit yolu (kurulum klasörü varsayılanı).

    Mac: /Applications/EKLE.app/Contents/MacOS/EKLE (src/plat/yollar.py)."""
    return yollar.kurulum_mcp_yolu(yerel_veri)


def _stdio_tanimi() -> dict:
    if donmus_mu():
        # Ana EKLE.exe'nin yanındaki konsollu MCP girişi.
        return {"command": yollar.donmus_mcp_komutu(sys.executable), "args": ["--mcp"]}
    return {"command": sys.executable, "args": ["-m", "src.mcp_server"],
            "env": {"PYTHONPATH": str(_PROJE_KOK)}}


def istemci_tanimi(tasima: str = "stdio") -> dict:
    """Tek bir sunucu tanımı: `stdio` (komut) ya da `http`/`streamable-http` (yerel URL)."""
    ad = (tasima or "").strip().lower()
    if ad == "stdio":
        return _stdio_tanimi()
    if ad in ("http", "streamable-http"):
        return {"url": http_url()}
    raise ValueError(f"Geçersiz taşıma: {tasima!r}. 'stdio' ya da 'http' kullanın.")


def istemci_parcasi(tasima: str = "stdio") -> dict:
    """Claude Desktop / Cursor / VS Code `mcpServers` biçiminde yapılandırma parçası."""
    return {"mcpServers": {SUNUCU_ADI: istemci_tanimi(tasima)}}


def istemci_json(tasima: str = "stdio") -> str:
    """Elle ekleme için kopyalanabilir JSON metni."""
    return json.dumps(istemci_parcasi(tasima), ensure_ascii=False, indent=2)
