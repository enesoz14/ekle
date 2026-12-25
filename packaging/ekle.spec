# PyInstaller tanımı — derleme: packaging\build.ps1
# Çıktı: dist\EKLE\EKLE.exe (onedir; hızlı açılış için tek dosya değil)

import os
import re
import sys
from pathlib import Path

from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct, StringTable,
                                                 VarFileInfo, VarStruct, VSVersionInfo)

ROOT = Path(SPECPATH).resolve().parent

# Lisans dosyaları pakete girmek zorunda (AGPL). Pakette kaynak köküne konur: kaynak_yolu("LICENSE").
LISANSLAR = [ROOT / "LICENSE", ROOT / "UCUNCU_TARAF_LISANSLARI.txt"]
for _dosya in LISANSLAR:
    if not _dosya.is_file():
        raise SystemExit(f"Derleme durdu: lisans dosyası yok: {_dosya}")

# Sürüm tek yerde: src/version.py.
SURUM = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', (ROOT / "src" / "version.py").read_text(encoding="utf-8"), re.M)[1]


def surum_bilgisi(exe_adi, aciklama):
    """EXE dosya özellikleri (Özellikler > Ayrıntılar). Dil: Türkçe (0x041F), Unicode (1200)."""
    sayilar = tuple(([int(p) for p in SURUM.split(".")] + [0, 0, 0])[:4])
    alanlar = {
        "CompanyName": "Enes Özhan",
        "ProductName": "EKLE",
        "ProductVersion": SURUM,
        "FileVersion": SURUM,
        "FileDescription": aciklama,
        "InternalName": exe_adi,
        "OriginalFilename": exe_adi + ".exe",
        "LegalCopyright": "© 2026 Enes Özhan. Lisans: GNU AGPL-3.0-or-later",
    }
    return VSVersionInfo(
        ffi=FixedFileInfo(filevers=sayilar, prodvers=sayilar),
        kids=[
            StringFileInfo([StringTable("041f04b0", [StringStruct(a, d) for a, d in alanlar.items()])]),
            VarFileInfo([VarStruct("Translation", [0x041F, 1200])]),
        ],
    )


# Programın kullanmadığı parçalar (hedef yol, "/" ile):
#  - opencv_videoio_ffmpeg: yalnız video okuma/yazma; program OpenCV ile yalnız resim işler.
#  - opengl32sw: yazılımla OpenGL; pakette OpenGL/Qt Quick bileşeni yok, pencereler Qt Widgets.
#  - Qt6Pdf + qpdf: Qt ile PDF açma; PDF'ler PyMuPDF ile çizilir.
#  - _multiarray_tests: numpy'nin kendi testleri.
#  - Türkçe dışındaki Qt çevirileri.
#  - qopensslbackend + libssl/libcrypto "-x64": Qt'nin OpenSSL eklentisi; program Qt ile ağa çıkmaz. Bu iki DLL derleme
#    kabuğunun PATH'indeki başka programdan (Git) giriyordu. Python'un libssl-3.dll / libcrypto-3.dll dosyaları KALIR.
GEREKSIZ = re.compile(
    r"(^|/)(opencv_videoio_ffmpeg[^/]*\.dll|opengl32sw\.dll|Qt6Pdf\.dll|qpdf\.dll|_multiarray_tests[^/]*\.pyd"
    r"|qopensslbackend\.dll|libssl-3-x64\.dll|libcrypto-3-x64\.dll)$"
    r"|/translations/(?![^/]*_tr\.qm$)[^/]*\.qm$",
    re.IGNORECASE,
)


# Kullanılmayan modüller. win32ui/pywin: yalnız pywin32'nin kendi pencereleri (mfc140u.dll pakette yok); Word
# otomasyonu pythoncom, pywintypes ve win32com ile çalışır.
HARIC = ["pytest", "_pytest", "tkinter", "matplotlib", "IPython", "win32ui", "pywin"]


def ayikla(liste):
    return [oge for oge in liste if not GEREKSIZ.search(oge[0].replace("\\", "/"))]


# Pakete yalnız projeden, Python'dan, sanal ortamdan ve Windows klasöründen ikili girebilir. PATH'teki başka bir
# programın DLL'i girerse (lisansı ve sürümü bilinmez) derleme durur.
IZINLI_KOKLER = [os.path.normcase(os.path.realpath(k)) + os.sep
                 for k in (str(ROOT), sys.prefix, sys.base_prefix, os.environ["SystemRoot"])]


def yabanci_denetle(ikililer):
    yabanci = [kaynak for _ad, kaynak, _tur in ikililer
               if kaynak and not os.path.normcase(os.path.realpath(kaynak)).startswith(tuple(IZINLI_KOKLER))]
    if yabanci:
        raise SystemExit("Derleme durdu: proje ve Python dışından ikili dosya giriyor:\n  " + "\n  ".join(yabanci))


a = Analysis(
    [str(ROOT / "packaging" / "ekle_launcher.py")],
    pathex=[str(ROOT)],
    datas=[
        (str(ROOT / "src" / "ui" / "resources"), "src/ui/resources"),
        (str(ROOT / "tessdata"), "tessdata"),
        *((str(d), ".") for d in LISANSLAR),
    ],
    hiddenimports=["src.main"],
    excludes=HARIC,
    noarchive=False,
)
a.binaries, a.datas = ayikla(a.binaries), ayikla(a.datas)
yabanci_denetle(a.binaries)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="EKLE",
    icon=str(ROOT / "src" / "ui" / "resources" / "ekle.ico"),
    version=surum_bilgisi("EKLE", "EKLE - Dava eklerini hazırlama"),
    console=False,
    upx=False,
)

# 4.4b / KUSUR-50: MCP için konsollu ikinci giriş (ana exe konsolsuz kalır). Aynı klasörde
# (dist\EKLE\EKLE-mcp.exe) durur; yapay zekâ uygulamaları bunu stdio ile başlatır.
mcp_a = Analysis(
    [str(ROOT / "packaging" / "ekle_mcp_launcher.py")],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / "tessdata"), "tessdata")],
    hiddenimports=["src.main", "src.mcp_server.server"],
    excludes=HARIC,
    noarchive=False,
)
mcp_a.binaries, mcp_a.datas = ayikla(mcp_a.binaries), ayikla(mcp_a.datas)
yabanci_denetle(mcp_a.binaries)
mcp_pyz = PYZ(mcp_a.pure)
mcp_exe = EXE(
    mcp_pyz,
    mcp_a.scripts,
    [],
    exclude_binaries=True,
    name="EKLE-mcp",
    icon=str(ROOT / "src" / "ui" / "resources" / "ekle.ico"),
    version=surum_bilgisi("EKLE-mcp", "EKLE - Yapay zekâ uygulaması bağlantısı"),
    console=True,
    upx=False,
)

coll = COLLECT(
    exe, a.binaries, a.datas,
    mcp_exe, mcp_a.binaries, mcp_a.datas,
    name="EKLE", upx=False,
)
