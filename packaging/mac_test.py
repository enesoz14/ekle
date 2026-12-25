"""Mac testleri: her test dosyası ayrı süreçte, süre sınırıyla koşar.

Bir dosyadaki çökme ya da takılma diğerlerini ve raporu düşürmez; her dosyanın sonucu biter bitmez yazılır.
Kullanım: python packaging/mac_test.py [test dosyaları...]
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

KOK = Path(__file__).resolve().parents[1]
DOSYA_SINIRI = 240      # saniye; en yavaş dosya Windows'ta bunun çok altında
TOPLAM_SINIRI = 1800    # saniye; aşılırsa kalan dosyalar koşulmaz (Mac dakikaları kotadan on kat düşer)
RAPOR = KOK / "mac_test_raporu.txt"
GECEN = re.compile(r"(PASSED|SKIPPED)( +\[ *\d+%\])?$")


def tek_dosya(yol: Path, klasor: Path, bitis: float) -> tuple[str, str, str]:
    """(dosya adı, durum, günlük) döner; durum boşsa dosya geçmiştir."""
    kalan = bitis - time.monotonic()
    if kalan <= 0:
        return yol.stem, "KOŞULMADI (toplam süre doldu)", ""
    gunluk = klasor / f"{yol.stem}.log"
    komut = [sys.executable, "-X", "faulthandler", "-m", "pytest", str(yol), "-v", "-rfE", "--tb=short",
             "-p", "no:cacheprovider", "-o", "faulthandler_timeout=90", "-m", "not ollama and not windows_only"]
    with gunluk.open("w", encoding="utf-8") as cikti:
        # Gerçek Mac ekranı 72 dpi sayar; ekransız (offscreen) Qt 96 sayıp yazıyı üçte bir büyük çizer.
        ortam = dict(os.environ, QT_FONT_DPI=os.environ.get("QT_FONT_DPI", "72"))
        surec = subprocess.Popen(komut, cwd=KOK, stdout=cikti, stderr=subprocess.STDOUT,
                                 start_new_session=True, env=ortam)
        try:
            kod = surec.wait(timeout=min(DOSYA_SINIRI, kalan))
            durum = "" if kod in (0, 5) else f"çıkış kodu {kod}"     # 5: seçilecek test yok
        except subprocess.TimeoutExpired:
            durum = "TAKILDI (süre sınırı)"
            if hasattr(os, "killpg"):
                os.killpg(surec.pid, signal.SIGKILL)    # testin açtığı alt süreçler de kapansın
            else:
                surec.kill()
            surec.wait()
    return yol.stem, durum, gunluk.read_text(encoding="utf-8", errors="replace")


def main(argv: list[str]) -> int:
    dosyalar = [Path(a).resolve() for a in argv] or sorted((KOK / "tests").glob("test_*.py"))
    klasor = Path(tempfile.mkdtemp(prefix="ekle_mac_test_"))
    bitis = time.monotonic() + TOPLAM_SINIRI
    gecen = 0
    sorunlu = 0
    with RAPOR.open("w", encoding="utf-8") as rapor, ThreadPoolExecutor(max_workers=3) as havuz:
        isler = [havuz.submit(tek_dosya, d, klasor, bitis) for d in dosyalar]
        for is_ in as_completed(isler):
            ad, durum, gunluk = is_.result()
            satirlar = gunluk.splitlines()
            gecen += sum(1 for s in satirlar if "PASSED" in s and GECEN.search(s))
            if not durum:
                continue
            sorunlu += 1
            # Geçen testlerin satırları atılır; hata ayrıntısı ve çökme/takılma izi kalır.
            metin = "\n".join([f"##### {ad}: {durum}"] + [s for s in satirlar if not GECEN.search(s)]) + "\n"
            rapor.write(metin)
            rapor.flush()
            print(metin, flush=True)
    print(f"Toplam geçen test: {gecen}; sorunlu dosya: {sorunlu}/{len(dosyalar)}", flush=True)
    return 1 if sorunlu else 0


if __name__ == "__main__":
    for akis in (sys.stdout, sys.stderr):
        akis.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main(sys.argv[1:]))
