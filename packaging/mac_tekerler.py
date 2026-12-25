"""Kilit dosyasındaki paketlerin macOS 13 tekerlerini indirir (yalnız derleme makinesinde).

Kullanım: <o işlemcinin python'u> packaging/mac_tekerler.py <arm64|x86_64> <hedef klasör>
pip'e `--platform macosx_13_0_*` verilmezse derleme makinesine bakıp macOS 14/15 isteyen tekerleri seçer.
Hazır tekeri olmayan paket yalnız saf Python ise kaynaktan teker yapılır; platforma bağlı çıkarsa derleme durur.
"""

from __future__ import annotations

import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

KILIT = Path(__file__).resolve().parent / "mac_kilit.txt"
EN_DUSUK = "13_0"


def satirlar(kilit: Path = KILIT) -> list[str]:
    return [s for s in (ham.split("#")[0].strip() for ham in kilit.read_text(encoding="utf-8").splitlines()) if s]


def _pip(*arg: str) -> bool:
    return subprocess.run([sys.executable, "-m", "pip", *arg]).returncode == 0


def indir(gereksinim: str, hedef: Path, mimari: str, pip=_pip) -> bool:
    """macOS 13 tekerini indirir; hazır tekeri yoksa False."""
    return pip("download", "--no-deps", "--only-binary=:all:", "--platform", f"macosx_{EN_DUSUK}_{mimari}",
               "-d", str(hedef), gereksinim)


def getir(gereksinim: str, hedef: Path, mimari: str, pip=_pip) -> None:
    if indir(gereksinim, hedef, mimari, pip):
        return
    once = set(hedef.glob("*.whl"))
    if not pip("wheel", "--no-deps", "-w", str(hedef), gereksinim):
        raise SystemExit(f"Teker alınamadı: {gereksinim}")
    yeni = set(hedef.glob("*.whl")) - once
    if not yeni or any(not y.name.endswith("-none-any.whl") for y in yeni):
        raise SystemExit(f"macOS {EN_DUSUK} {mimari} tekeri yok ve saf Python değil: {gereksinim}")


def hepsini_getir(gereksinimler: list[str], hedef: Path, mimari: str, pip=_pip) -> None:
    """Tekerler dörder dörder iner (Mac dakikaları pahalıdır); inmeyenler sonra sırayla `getir` ile alınır."""
    with ThreadPoolExecutor(4) as havuz:
        indi = list(havuz.map(lambda g: indir(g, hedef, mimari, pip), gereksinimler))
    for gereksinim, oldu in zip(gereksinimler, indi):
        if not oldu:
            getir(gereksinim, hedef, mimari, pip)


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] not in ("arm64", "x86_64"):
        print(__doc__)
        return 2
    hedef = Path(argv[1])
    hedef.mkdir(parents=True, exist_ok=True)
    hepsini_getir(satirlar(), hedef, argv[0])
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
