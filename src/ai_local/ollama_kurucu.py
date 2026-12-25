"""Mac'te Ollama'yı indirip kurar (Windows'ta bunu kurulum programı yapar: ``packaging/ekle_setup.iss``).

Sürüm sabittir ve dosya SHA-256 özetiyle denetlenir; özet tutmazsa hiçbir şey kurulmaz. İndirme ``src.updater``
üzerinden yapılır (yalnız GET; kullanıcı verisi gönderilmez). İndirme ve kurulum yalnız kullanıcı "İndir ve kur"
dediğinde başlar.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
from pathlib import Path
from typing import Callable, Optional

from src import updater

log = logging.getLogger("ekle.ollama_kurucu")

#: Windows kurulum programındaki sürümle aynı tutulur.
MAC_SURUM = "0.40.18"
MAC_ADRESI = f"https://github.com/ollama/ollama/releases/download/v{MAC_SURUM}/Ollama-darwin.zip"
MAC_SHA256 = "1d990f4a8a76985c9defaa9a6ddd007556d117fd8ed586d7e9cbf25a6e9a4a23"
MAC_BAYT = 231_986_751
MAC_MB = round(MAC_BAYT / 1_000_000)


def hedef_klasorler() -> list[Path]:
    """Ollama.app'in kurulacağı yer: yazılabiliyorsa "Uygulamalar", değilse kullanıcının kendi "Applications"ı."""
    return [Path("/Applications"), Path.home() / "Applications"]


def _calistir(komut: list[str], hata: str) -> None:
    try:
        sonuc = subprocess.run(komut, capture_output=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(hata) from exc
    if sonuc.returncode != 0:
        log.warning("%s başarısız (%s): %s", komut[0], sonuc.returncode, sonuc.stderr.decode("utf-8", "replace")[-500:])
        raise RuntimeError(hata)


def _hedef_sec() -> Path:
    for klasor in hedef_klasorler():
        try:
            klasor.mkdir(parents=True, exist_ok=True)
        except OSError:
            continue
        if not os.access(klasor, os.W_OK):
            continue
        hedef = klasor / "Ollama.app"
        if hedef.exists():       # kullanıcının dosyasının üzerine yazılmaz
            raise RuntimeError(f"{hedef} zaten var ama çalıştırılamıyor; onu Çöp Sepeti'ne taşıyıp yeniden deneyin.")
        return hedef
    raise RuntimeError("Uygulamalar klasörüne yazılamıyor.")


def mac_kur(ilerleme: Optional[Callable[[int, int], None]] = None,
            iptal: Callable[[], bool] = lambda: False) -> Path:
    """Sabit sürümlü Ollama'yı indirir, özetini ve imzasını denetler, kurar; ``Ollama.app`` yolunu döndürür.

    Hata durumunda kullanıcıya gösterilebilir iletiyle ``RuntimeError`` yükseltir."""
    hedef = _hedef_sec()                      # 230 MB indirmeden ÖNCE: kurulamayacaksa hemen söylenir
    zip_yolu = updater.dosya_indir(
        MAC_ADRESI, MAC_SHA256, "Ollama-darwin.zip",
        progress=(lambda biten, toplam: ilerleme(biten, toplam or MAC_BAYT)) if ilerleme else None,
        cancelled=iptal)
    try:
        acik = zip_yolu.parent / "acik"
        _calistir(["/usr/bin/ditto", "-x", "-k", str(zip_yolu), str(acik)], "İndirilen Ollama dosyası açılamadı.")
        uygulama = acik / "Ollama.app"
        if not uygulama.is_dir():
            raise RuntimeError("İndirilen dosyada Ollama uygulaması bulunamadı.")
        _calistir(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(uygulama)],
                  "Ollama'nın imzası doğrulanamadı; kurulmadı.")
        if iptal():
            raise RuntimeError("İndirme iptal edildi.")
        try:
            _calistir(["/usr/bin/ditto", str(uygulama), str(hedef)], "Ollama Uygulamalar klasörüne kopyalanamadı.")
        except RuntimeError:
            shutil.rmtree(hedef, ignore_errors=True)      # yarım kopya bizim: hedef başta yoktu
            raise
    finally:
        shutil.rmtree(zip_yolu.parent, ignore_errors=True)
    log.info("Ollama %s kuruldu.", MAC_SURUM)
    return hedef
