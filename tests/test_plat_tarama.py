"""Statik tarama: `src/plat/` dışında platform denetimi kalmadı mı?

Yalnız `ast` + dosya okuma; hiçbir modül çalıştırılmaz. Tarayıcının kendisi de sentetik
kaynakla sınanır (yanlış yeşile izin verilmez).
"""

from __future__ import annotations

import ast
from pathlib import Path

KOK = Path(__file__).resolve().parents[1]
PLAT = KOK / "src" / "plat"

YASAK_MODULLER = ("winreg", "msvcrt", "_winapi")
# Yalnız ortam değişkeni / Windows kök yolu dizgeleri.
YASAK_ALT_DIZGELER = (
    "LOCALAPPDATA", "APPDATA", "USERPROFILE", "C:\\",
    "Program Files", "ProgramFiles", "SystemRoot",
)
YASAK_OZNITELIKLER = (("os", "name"), ("sys", "platform"), ("os", "startfile"))
PLAT_SAF_YASAK = ("PyQt6", "requests", "urllib", "httpx", "socket", "http")
SUBPROCESS_SERBEST = ("sistem.py", "donanim.py")


def docstring_kimlikleri(agac: ast.AST) -> set[int]:
    """Modül/sınıf/işlev gövdesinin ilk öğesi olan dizge sabitlerinin `id()` kümesi."""
    kimlikler: set[int] = set()
    for dugum in ast.walk(agac):
        if not isinstance(dugum, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        govde = getattr(dugum, "body", [])
        if not govde:
            continue
        ilk = govde[0]
        if isinstance(ilk, ast.Expr) and isinstance(ilk.value, ast.Constant) \
                and isinstance(ilk.value.value, str):
            kimlikler.add(id(ilk.value))
    return kimlikler


def ihlaller(kaynak: str, ad: str) -> list[str]:
    """Kaynaktaki platform bağımlılığı ihlalleri: `"<ad>:<satır>: <neden>"` listesi."""
    agac = ast.parse(kaynak, filename=ad)
    dokunma = docstring_kimlikleri(agac)
    sonuc: list[str] = []
    for dugum in ast.walk(agac):
        if isinstance(dugum, ast.Attribute):
            if dugum.attr == "windll":
                sonuc.append(f"{ad}:{dugum.lineno}: ctypes.windll")
            elif isinstance(dugum.value, ast.Name) \
                    and (dugum.value.id, dugum.attr) in YASAK_OZNITELIKLER:
                sonuc.append(f"{ad}:{dugum.lineno}: {dugum.value.id}.{dugum.attr}")
        elif isinstance(dugum, ast.Import):
            for takma in dugum.names:
                if takma.name.split(".")[0] in YASAK_MODULLER:
                    sonuc.append(f"{ad}:{dugum.lineno}: import {takma.name}")
        elif isinstance(dugum, ast.ImportFrom):
            modul = dugum.module or ""
            if modul.split(".")[0] in YASAK_MODULLER:
                sonuc.append(f"{ad}:{dugum.lineno}: from {modul} import ...")
            if modul.split(".")[0] == "ctypes" and any(a.name == "windll" for a in dugum.names):
                sonuc.append(f"{ad}:{dugum.lineno}: from ctypes import windll")
        elif isinstance(dugum, ast.Constant) and isinstance(dugum.value, str):
            if id(dugum) in dokunma:
                continue
            bulunan = [d for d in YASAK_ALT_DIZGELER if d in dugum.value]
            if bulunan:
                # Aynı sabitte birden çok alt dizge olsa da tek ihlal sayılır (LOCALAPPDATA ⊃ APPDATA).
                sonuc.append(f"{ad}:{dugum.lineno}: yasak dizge {bulunan[0]}")
    return sonuc


def _kapsam_dosyalari() -> list[Path]:
    """`src/` altındaki tüm `.py` dosyaları; `src/plat/` ve `__pycache__` hariç."""
    return sorted(
        yol for yol in (KOK / "src").rglob("*.py")
        if PLAT not in yol.parents and "__pycache__" not in yol.parts
    )


def test_katman_disinda_platform_denetimi_yok():
    """Katman dışında os.name/sys.platform/os.startfile/windll/winreg/ortam dizgesi yok."""
    tum: list[str] = []
    for yol in _kapsam_dosyalari():
        tum.extend(ihlaller(yol.read_text(encoding="utf-8-sig"), str(yol.relative_to(KOK))))
    assert not tum, "platform denetimi katman dışında:\n" + "\n".join(tum)


def test_tarayici_kendini_yakalar():
    """Sentetik kaynak: her yasak yapıdan bir örnek → 7 ihlal; docstring/yorum → 0."""
    kaynak = (
        '"""Modül docstring: os.name, sys.platform, os.startfile, ctypes.windll, winreg,\n'
        '"C:\\\\Dava", "%LOCALAPPDATA%" burada serbest."""\n'
        '# Yorumda da serbest: os.name / sys.platform / "Program Files"\n'
        "\n"
        "import os\n"
        "import sys\n"
        "\n"
        "import ctypes\n"
        "import winreg\n"
        "\n"
        "\n"
        "def f(x):\n"
        '    if os.name == "nt":\n'
        "        pass\n"
        '    if sys.platform == "win32":\n'
        "        pass\n"
        "    os.startfile(x)\n"
        "    ctypes.windll.x()\n"
        '    return "C:\\\\Dava"\n'
        "\n"
        "\n"
        'YOL = "%LOCALAPPDATA%"\n'
    )
    bulunan = ihlaller(kaynak, "sentetik.py")
    assert len(bulunan) == 7, "\n".join(bulunan)

    temiz = (
        '"""Modül docstring: os.name, sys.platform, os.startfile(x), ctypes.windll, import winreg,\n'
        '"C:\\\\Dava", "%LOCALAPPDATA%", "Program Files" — hepsi yalnız metinde."""\n'
        '# Yorum: os.name / sys.platform / "USERPROFILE" / "SystemRoot" serbest.\n'
        "\n"
        "\n"
        "def f():\n"
        '    """İşlev docstring: sys.platform ve "APPDATA" serbest."""\n'
        "    return 1\n"
    )
    assert ihlaller(temiz, "temiz.py") == []


def test_katman_saf():
    """`src/plat/` ağır/GUI bağımlılığı içe aktarmaz; subprocess yalnız iki modülde."""
    sorunlar: list[str] = []
    for yol in sorted(PLAT.glob("*.py")):
        agac = ast.parse(yol.read_text(encoding="utf-8-sig"), filename=str(yol))
        adlar: list[tuple[str, int]] = []
        for dugum in ast.walk(agac):
            if isinstance(dugum, ast.Import):
                adlar.extend((a.name.split(".")[0], dugum.lineno) for a in dugum.names)
            elif isinstance(dugum, ast.ImportFrom) and dugum.module and dugum.level == 0:
                adlar.append((dugum.module.split(".")[0], dugum.lineno))
        for ad, satir in adlar:
            if ad in PLAT_SAF_YASAK:
                sorunlar.append(f"{yol.name}:{satir}: yasak içe aktarma {ad}")
            if ad == "subprocess" and yol.name not in SUBPROCESS_SERBEST:
                sorunlar.append(f"{yol.name}:{satir}: subprocess yalnız sistem/donanim")
    assert not sorunlar, "\n".join(sorunlar)
