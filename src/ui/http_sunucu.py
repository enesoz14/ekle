"""Adresle bağlantı (5.4) — yerel MCP HTTP sunucusunu yönetir. Qt GEREKMEZ.

Yalnız "Adresle bağlantı" ayarı açıkken ve EKLE penceresi açıkken çalışır: sunucu alt süreç
olarak başlatılır, pencere kapanınca durdurulur. Sunucu yalnız `127.0.0.1` üzerinde dinler
(`src/mcp_server/server.py`, `--http`).
"""

from __future__ import annotations

import logging
import os
import subprocess

from src import ayarlar
from src.mcp_server import kayit
from src.plat import sistem

log = logging.getLogger(__name__)

#: Süreç kapanışı için beklenecek en uzun süre (saniye).
BEKLEME_SURESI = 3


class HttpSunucuYoneticisi:
    """Yerel MCP HTTP sunucusunun alt sürecini başlatır/durdurur."""

    def __init__(self, popen=subprocess.Popen) -> None:
        self._popen = popen
        self._surec = None

    def komut(self) -> tuple:
        """Çalıştırılacak komut ve ortam: stdio tanımı + `--http`."""
        tanim = kayit.istemci_tanimi("stdio")
        argv = [tanim["command"], *tanim.get("args", []), "--http"]
        ortam = {**os.environ, **tanim.get("env", {})}
        return argv, ortam

    def baslat(self) -> bool:
        """Ayar açıksa sunucuyu başlatır; başladıysa/çalışıyorsa True."""
        if not ayarlar.mcp_http_etkin():
            return False
        if self.calisiyor_mu():
            return True
        argv, ortam = self.komut()
        try:
            self._surec = self._popen(
                argv, env=ortam, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, creationflags=sistem.gizli_surec_bayraklari())
        except OSError as hata:                     # komut bulunamadı / çalıştırılamadı
            log.warning("Adresle bağlantı sunucusu başlatılamadı: %s", hata)
            self._surec = None
            return False
        return True

    def durdur(self) -> None:
        """Çalışan sunucuyu durdurur (yanıt vermezse zorla kapatır)."""
        surec, self._surec = self._surec, None
        if surec is None:
            return
        try:
            surec.terminate()
            surec.wait(timeout=BEKLEME_SURESI)
        except subprocess.TimeoutExpired:
            try:
                surec.kill()
            except OSError as hata:
                log.warning("Adresle bağlantı sunucusu kapatılamadı: %s", hata)
        except OSError as hata:
            log.warning("Adresle bağlantı sunucusu kapatılamadı: %s", hata)

    def calisiyor_mu(self) -> bool:
        """Süreç var ve hâlâ çalışıyor mu?"""
        surec = self._surec
        if surec is None:
            return False
        try:
            return surec.poll() is None
        except OSError:
            return False
