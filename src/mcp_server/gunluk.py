"""MCP işlem günlüğü (4.9): istemciye verilen her metin için tek satır.

Kayıt yeri: ``<çıktı>/_calisma/mcp_gunluk.jsonl`` (JSON Lines, satır başına bir olay).
Satırda ZAMAN, dava kimliği, belge kimliği, 1 tabanlı sayfa numaraları, gönderilen karakter
sayısı ve kısaltma bayrağı bulunur — **METNİN KENDİSİ YAZILMAZ**.

Bu modül ağ kullanmaz; `src.ui` (PyQt6) içe aktarmaz.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional

from src.gunluk_maske import gizli

log = logging.getLogger("ekle.mcp.gunluk")

#: Günlük dosyasının adı (çıktı klasörü altındaki ``_calisma`` içinde).
GUNLUK_DOSYA_ADI = "mcp_gunluk.jsonl"
CALISMA_KLASORU = "_calisma"


def gunluk_yolu(cikti: Optional[Path | str]) -> Optional[Path]:
    """Günlük dosyasının yolu; çıktı klasörü yoksa ``None``."""
    if cikti is None:
        return None
    return Path(cikti) / CALISMA_KLASORU / GUNLUK_DOSYA_ADI


def metin_kaydet(cikti: Optional[Path | str], *, dava_kimligi: str, belge_id: str,
                 sayfalar: Iterable[int], karakter: int, kisaltildi: bool = False,
                 zaman: Optional[str] = None) -> Optional[Path]:
    """Metin verilişini günlüğe ekler; yazılamazsa ``None`` döner (araç çökmez).

    `sayfalar` 1 tabanlı sayfa numaralarıdır. Metin/içerik YAZILMAZ; yalnız sayısal özet.
    """
    yol = gunluk_yolu(cikti)
    if yol is None:
        return None
    kayit = {
        "zaman": zaman or datetime.now().isoformat(timespec="seconds"),
        "olay": "metin_gonderildi",
        "dava_kimligi": dava_kimligi,
        "belge_id": belge_id,
        "sayfalar": sorted({int(s) for s in sayfalar}),
        "karakter": int(karakter),
        "kisaltildi": bool(kisaltildi),
    }
    try:
        yol.parent.mkdir(parents=True, exist_ok=True)
        with yol.open("a", encoding="utf-8") as dosya:
            dosya.write(json.dumps(kayit, ensure_ascii=False) + "\n")
    except OSError as hata:              # günlük yazılamazsa metin akışı durdurulmaz
        log.warning("MCP günlüğü yazılamadı (%s): %s", yol, hata)
        return None
    log.info("MCP metin verilişi günlüğe yazıldı: belge=%s, sayfa=%s, karakter=%d",
             belge_id, kayit["sayfalar"], kayit["karakter"])
    return yol


def alan_kaydet(cikti: Optional[Path | str], *, dava_kimligi: str, arac: str,
                alanlar: dict[str, int], zaman: Optional[str] = None) -> Optional[Path]:
    """Metin taşıyan alanların (başlık, gerekçe…) verilişini günlüğe ekler (KUSUR-45).

    `alanlar`: alan adı → toplam karakter. Metnin kendisi YAZILMAZ. Yazılamazsa ``None``;
    çağıran bu durumda metni VERMEZ.
    """
    yol = gunluk_yolu(cikti)
    if yol is None:
        return None
    kayit = {
        "zaman": zaman or datetime.now().isoformat(timespec="seconds"),
        "olay": "alanlar_gonderildi",
        "dava_kimligi": dava_kimligi,
        "arac": arac,
        "alanlar": {str(k): int(v) for k, v in alanlar.items()},
    }
    try:
        yol.parent.mkdir(parents=True, exist_ok=True)
        with yol.open("a", encoding="utf-8") as dosya:
            dosya.write(json.dumps(kayit, ensure_ascii=False) + "\n")
    except OSError as hata:
        log.warning("MCP günlüğü yazılamadı (%s): %s", yol, hata)
        return None
    return yol


def ceviri_kaydet(cikti: Optional[Path | str], *, dava_kimligi: str, belge_id: str,
                  sayfalar: Iterable[int], karakter: int, tamamlandi: bool,
                  zaman: Optional[str] = None, olay: str = "ceviri_alindi") -> Optional[Path]:
    """İstemcinin `ceviri_ver` ile verdiği çeviriyi günlüğe ekler ("istemci üretimi").

    `olay`: ``ceviri_alindi`` (uygulamadan ÖNCE), ``ceviri_tamamlandi`` (çeviri uygulandıktan sonra) veya
    ``ceviri_basarisiz`` (uygulama hata verdi). `sayfalar` 1 tabanlı. Çeviri METNİ YAZILMAZ; yalnız
    alan/sayfa/karakter sayısı. Yazılamazsa ``None``.
    """
    yol = gunluk_yolu(cikti)
    if yol is None:
        return None
    kayit = {
        "zaman": zaman or datetime.now().isoformat(timespec="seconds"),
        "olay": olay,
        "kaynak": "istemci_uretimi",
        "dava_kimligi": dava_kimligi,
        "belge_id": belge_id,
        "alan": "ceviri_metni",
        "sayfalar": sorted({int(s) for s in sayfalar}),
        "karakter": int(karakter),
        "tamamlandi": bool(tamamlandi),
    }
    try:
        yol.parent.mkdir(parents=True, exist_ok=True)
        with yol.open("a", encoding="utf-8") as dosya:
            dosya.write(json.dumps(kayit, ensure_ascii=False) + "\n")
    except OSError as hata:
        log.warning("MCP günlüğü yazılamadı (%s): %s", yol, hata)
        return None
    return yol


def ceviri_geri_alma_kaydet(cikti: Optional[Path | str], *, dava_kimligi: str, belge_id: str,
                            kaldirilan: int, sayfalar: Iterable[int] = (),
                            zaman: Optional[str] = None) -> Optional[Path]:
    """İstemci çevirisinin geri alındığını günlüğe ekler (`ceviri_geri_al` aracı).

    Kayıtta yalnız OLAY ADI (``ceviri_geri_alindi``) ve SAYILAR bulunur (kaldırılan çeviri
    sayısı, 1 tabanlı sayfalar); çeviri METNİ YAZILMAZ. Yazılamazsa ``None`` döner; çağıran
    bu durumda çeviriyi KALDIRMAZ.
    """
    yol = gunluk_yolu(cikti)
    if yol is None:
        return None
    kayit = {
        "zaman": zaman or datetime.now().isoformat(timespec="seconds"),
        "olay": "ceviri_geri_alindi",
        "kaynak": "istemci_uretimi",
        "dava_kimligi": dava_kimligi,
        "belge_id": belge_id,
        "sayfalar": sorted({int(s) for s in sayfalar}),
        "kaldirilan_ceviri": int(kaldirilan),
    }
    try:
        yol.parent.mkdir(parents=True, exist_ok=True)
        with yol.open("a", encoding="utf-8") as dosya:
            dosya.write(json.dumps(kayit, ensure_ascii=False) + "\n")
    except OSError as hata:
        log.warning("MCP günlüğü yazılamadı (%s): %s", yol, hata)
        return None
    log.info("MCP istemci çevirisi geri alındı: belge=%s, adet=%d", belge_id, kayit["kaldirilan_ceviri"])
    return yol


def satirlar(cikti: Optional[Path | str]) -> list[dict]:
    """Günlük satırlarını okur (testler/denetim için); dosya yoksa boş liste."""
    yol = gunluk_yolu(cikti)
    if yol is None or not yol.is_file():
        return []
    kayitlar: list[dict] = []
    for satir in yol.read_text(encoding="utf-8").splitlines():
        satir = satir.strip()
        if not satir:
            continue
        try:
            kayitlar.append(json.loads(satir))
        except ValueError:
            log.warning("Bozuk günlük satırı atlandı: %s", gizli(satir[:60]))
    return kayitlar
