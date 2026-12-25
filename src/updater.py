"""Güncelleme denetimi ve indirme.

GİZLİLİK NOTU: Bu modül, ``ollama_client`` dışında dış ağa çıkan TEK modüldür. Yalnızca
``latest.json`` (sürüm bilgisi) ve kurulum dosyasını indirir; müvekkil verisi veya dilekçe
içeriği hiçbir koşulda gönderilmez (istek gövdesi/parametresi yok, salt GET).

latest.json biçimi::

    {"version": "1.1", "url": "https://.../EKLE_Kurulum_1.1.exe",
     "sha256": "<hex>", "notes": "Neler değişti"}
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import ssl
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import certifi

from src.version import APP_VERSION

log = logging.getLogger("ekle.updater")
TIMEOUT = 10
USER_AGENT = f"EKLE/{APP_VERSION}"


@dataclass(frozen=True)
class UpdateInfo:
    version: str
    url: str
    sha256: str = ""
    notes: str = ""


def parse_version(v: str) -> tuple[int, ...]:
    parts = re.findall(r"\d+", str(v))
    return tuple(int(p) for p in parts) or (0,)


def is_newer(candidate: str, current: str = APP_VERSION) -> bool:
    a, b = parse_version(candidate), parse_version(current)
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def _tls_baglami() -> ssl.SSLContext:
    """Sistemin sertifika listesi + pakete giren certifi listesi.

    Yalnız sistem listesi yetmez: paketli Mac uygulamasında Python onu bulamaz; Windows ise kök sertifikaları
    gerektikçe yükler ve temiz bir bilgisayarda GitHub'ınki henüz yüklü olmayabilir (25.12.2026, Korumalı Alan).
    Sistem listesi de kalır; kurum ağlarının kendi sertifikaları oradadır.
    """
    baglam = ssl.create_default_context()
    baglam.load_verify_locations(cafile=certifi.where())
    return baglam


def _get(url: str):
    if not url.lower().startswith("https://"):
        raise ValueError("Güncelleme adresi https olmalıdır.")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    yanit = urllib.request.urlopen(req, timeout=TIMEOUT, context=_tls_baglami())  # noqa: S310 (https doğrulandı)
    if not yanit.geturl().lower().startswith("https://"):   # yönlendirme https dışına çıkamaz
        yanit.close()
        raise ValueError("Güncelleme adresi https olmalıdır.")
    return yanit


def _ozet_gecerli(sha256: str) -> bool:
    """SHA-256 özeti: tam 64 onaltılık hane. Özetsiz kurulum dosyası denetlenemez, kabul edilmez."""
    return re.fullmatch(r"[0-9a-fA-F]{64}", sha256) is not None


def check_for_update(manifest_url: str, current: str = APP_VERSION) -> Optional[UpdateInfo]:
    """Yeni sürüm varsa ``UpdateInfo``, yoksa/ulaşılamazsa ``None`` döner (asla istisna fırlatmaz)."""
    if not manifest_url:
        return None
    try:
        with _get(manifest_url) as r:
            # utf-8-sig: Windows araçlarıyla yazılmış BOM'lu latest.json da okunur (13.11.2026).
            data = json.loads(r.read(64 * 1024).decode("utf-8-sig"))
        info = UpdateInfo(
            version=str(data["version"]),
            url=str(data["url"]),
            sha256=str(data.get("sha256", "")).lower(),
            notes=str(data.get("notes", "")),
        )
        if not info.url.lower().startswith("https://"):
            raise ValueError("Kurulum adresi https değil")
        if not _ozet_gecerli(info.sha256):
            raise ValueError("Sürüm dosyasında geçerli doğrulama özeti (sha256) yok")
        return info if is_newer(info.version, current) else None
    except Exception as exc:  # noqa: BLE001
        log.info("Güncelleme kontrolü yapılamadı: %s", exc)
        return None


def _indir(url: str, dest: Path, progress: Optional[Callable[[int, int], None]],
           cancelled: Callable[[], bool]) -> str:
    """``url``yi ``dest``e indirir; SHA-256 özetini döndürür."""
    h = hashlib.sha256()
    with _get(url) as r, open(dest, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while chunk := r.read(256 * 1024):
            if cancelled():
                raise RuntimeError("İndirme iptal edildi.")
            f.write(chunk)
            h.update(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    return h.hexdigest()


def download_installer(
    info: UpdateInfo,
    progress: Optional[Callable[[int, int], None]] = None,
    cancelled: Callable[[], bool] = lambda: False,
) -> Path:
    """Kurulum dosyasını geçici klasöre indirir, SHA-256'yı doğrular; yolunu döndürür."""
    if not _ozet_gecerli(info.sha256):
        raise RuntimeError("Kurulum dosyasının doğrulama bilgisi eksik; güncelleme iptal edildi.")
    dest_dir = Path(tempfile.mkdtemp(prefix="ekle_update_"))
    dest = dest_dir / f"EKLE_Kurulum_{info.version}.exe"
    if _indir(info.url, dest, progress, cancelled) != info.sha256.lower():
        dest.unlink(missing_ok=True)
        raise RuntimeError("İndirilen dosyanın SHA-256 özeti manifestle uyuşmuyor; güncelleme iptal edildi.")
    return dest


def dosya_indir(
    url: str,
    sha256: str,
    ad: str,
    progress: Optional[Callable[[int, int], None]] = None,
    cancelled: Callable[[], bool] = lambda: False,
) -> Path:
    """Özeti önceden bilinen bir dosyayı (Mac'te Ollama) yeni bir geçici klasöre indirir ve doğrular."""
    if not _ozet_gecerli(sha256):
        raise RuntimeError("Dosyanın doğrulama bilgisi eksik; indirme yapılmadı.")
    klasor = Path(tempfile.mkdtemp(prefix="ekle_indirme_"))
    dest = klasor / ad
    try:
        ozet = _indir(url, dest, progress, cancelled)
        if ozet != sha256.lower():
            raise RuntimeError("İndirilen dosya beklenen dosya değil; kullanılmadı.")
    except BaseException:
        shutil.rmtree(klasor, ignore_errors=True)
        raise
    return dest
