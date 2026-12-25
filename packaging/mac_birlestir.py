"""İki ayrı EKLE.app'i (arm64 ve x86_64) tek pakette birleştirir.

Kullanım: python packaging/mac_birlestir.py <arm64.app> <x86_64.app> <çıktı.app>
* İki yanda da Mach-O ve farklı: `lipo -create`. * Aynı ya da tek yanda olan: kopyalanır.
* Simgesel bağlar korunur. * Mach-O olmayan farklı dosya: arm64 alınır. BEKLENEN listesinde yoksa "UYARI:
  beklenmeyen fark" yazılır ve derleme sürer (EKLE_MAC_KATI=1 ise durur).
* Durdurulanlar: simgesel bağ uyuşmazlığı, bir yanda Mach-O olup ötekinde olmayan dosya, eksik dilim.
"""

from __future__ import annotations

import fnmatch
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

#: İki derleme arasında farklı olması beklenen Mach-O dışı dosyalar (imza özetleri, teker kayıtları).
BEKLENEN = ("*/_CodeSignature/CodeResources", "*.dist-info/RECORD", "*.dist-info/WHEEL",
            "*.dist-info/direct_url.json", "*/base_library.zip")
_INCE = (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xfe\xed\xfa\xce")
_KALIN = (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf")
_MIMARILER = ("arm64", "x86_64")


class Fark(SystemExit):
    pass


def mach_o_mu(yol: Path) -> bool:
    with yol.open("rb") as f:
        bas = f.read(8)
    if bas[:4] in _INCE:
        return True
    # 0xCAFEBABE Java sınıf dosyasında da vardır; orada sonraki sayı büyüktür.
    return bas[:4] in _KALIN and len(bas) == 8 and int.from_bytes(bas[4:8], "big") < 20


class Lipo:
    def mimariler(self, yol: Path) -> list[str]:
        return subprocess.run(["lipo", "-archs", str(yol)], capture_output=True, text=True, check=True).stdout.split()

    def ince(self, yol: Path, mimari: str, hedef: Path) -> None:
        subprocess.run(["lipo", str(yol), "-thin", mimari, "-output", str(hedef)], check=True)

    def birlestir(self, parcalar: list[Path], hedef: Path) -> None:
        subprocess.run(["lipo", "-create", *map(str, parcalar), "-output", str(hedef)], check=True)


def _agac(kok: Path) -> dict[str, Path]:
    """Göreli yol → yol; dosyalar ve simgesel bağlar (klasör bağlarının içine girilmez)."""
    sonuc = {}
    for klasor, altlar, dosyalar in os.walk(kok):
        for ad in list(altlar):
            if (Path(klasor) / ad).is_symlink():
                altlar.remove(ad)
                dosyalar.append(ad)
        for ad in dosyalar:
            yol = Path(klasor) / ad
            sonuc[yol.relative_to(kok).as_posix()] = yol
    return sonuc


def _beklenen_fark(ad: str, a: Path, b: Path) -> bool:
    if not any(fnmatch.fnmatch("/" + ad, k) for k in BEKLENEN):
        return False
    if ad.endswith("base_library.zip"):          # yalnız zaman damgası/sıra farkı: aynı modüller olmalı
        with zipfile.ZipFile(a) as x, zipfile.ZipFile(b) as y:
            return sorted(x.namelist()) == sorted(y.namelist())
    return True


def _yap(a: Path, b: Path, hedef: Path, lipo) -> None:
    """Farklı iki Mach-O'dan iki mimarili dosya."""
    var_a, var_b = lipo.mimariler(a), lipo.mimariler(b)
    if set(_MIMARILER) <= set(var_a):
        shutil.copy2(a, hedef)
        return
    with tempfile.TemporaryDirectory() as gecici:
        parcalar = []
        for yol, var, mimari in ((a, var_a, "arm64"), (b, var_b, "x86_64")):
            if mimari not in var:
                raise Fark(f"{yol}: {mimari} dilimi yok ({var})")
            if len(var) == 1:
                parcalar.append(yol)
            else:
                parca = Path(gecici) / mimari
                lipo.ince(yol, mimari, parca)
                parcalar.append(parca)
        lipo.birlestir(parcalar, hedef)
    shutil.copymode(a, hedef)


def birlestir(arm: Path, intel: Path, cikti: Path, lipo=None, kati: bool | None = None) -> dict[str, list[str]]:
    """`cikti` paketini üretir; {'lipo', 'tek_yan', 'beklenen_fark', 'uyari'} listelerini döndürür."""
    lipo = lipo or Lipo()
    kati = os.environ.get("EKLE_MAC_KATI") == "1" if kati is None else kati
    a, b = _agac(arm), _agac(intel)
    rapor: dict[str, list[str]] = {"lipo": [], "tek_yan": [], "beklenen_fark": [], "uyari": []}
    sorunlar = []
    if cikti.exists():
        shutil.rmtree(cikti)
    for ad in sorted(set(a) | set(b)):
        x, y = a.get(ad), b.get(ad)
        hedef = cikti / ad
        hedef.parent.mkdir(parents=True, exist_ok=True)
        if x is None or y is None:
            rapor["tek_yan"].append(f"{ad} ({'x86_64' if x is None else 'arm64'})")
        kaynak = x if x is not None else y
        if kaynak.is_symlink():
            if x is not None and y is not None and (not y.is_symlink() or os.readlink(x) != os.readlink(y)):
                sorunlar.append(f"simgesel bağ farklı: {ad}")
                continue
            os.symlink(os.readlink(kaynak), hedef)
            continue
        if x is None or y is None:
            shutil.copy2(kaynak, hedef)
        elif y.is_symlink():
            sorunlar.append(f"bir yanda bağ, bir yanda dosya: {ad}")
        elif x.read_bytes() == y.read_bytes():
            shutil.copy2(x, hedef)
        elif mach_o_mu(x) and mach_o_mu(y):
            _yap(x, y, hedef, lipo)
            rapor["lipo"].append(ad)
        elif mach_o_mu(x) or mach_o_mu(y):
            sorunlar.append(f"bir yanda Mach-O, öteki yanda değil: {ad}")
        elif _beklenen_fark(ad, x, y):
            shutil.copy2(x, hedef)
            rapor["beklenen_fark"].append(ad)
        elif kati:
            sorunlar.append(f"beklenmeyen içerik farkı: {ad}")
        else:
            shutil.copy2(x, hedef)
            rapor["uyari"].append(ad)
            print(f"UYARI: beklenmeyen fark (arm64 alındı): {ad}", flush=True)
    if sorunlar:
        raise Fark("Birleştirme durdu:\n  " + "\n  ".join(sorunlar))
    return rapor


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__)
        return 2
    rapor = birlestir(*(Path(p) for p in argv))
    print(f"lipo ile birleşen: {len(rapor['lipo'])}")
    for baslik, anahtar in (("Yalnız tek yanda", "tek_yan"), ("Beklenen farklar (arm64 alındı)", "beklenen_fark")):
        print(f"{baslik}: {len(rapor[anahtar])}")
        for ad in rapor[anahtar]:
            print("  " + ad)
    print(f"Beklenmeyen fark: {len(rapor['uyari'])}")
    return 0


if __name__ == "__main__":
    for akis in (sys.stdout, sys.stderr):
        akis.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main(sys.argv[1:]))
