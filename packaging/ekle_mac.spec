# PyInstaller tanımı (macOS; Apple ve Intel işlemci) — derleme: packaging/build_mac.sh
# Çıktı: dist/EKLE.app. Tek ikili: masaüstü ve `--mcp` aynı dosyadır (Windows'taki EKLE-mcp.exe'ye gerek yok).

import os
import re
from pathlib import Path

import PyQt6
from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve().parent
SURUM = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', (ROOT / "src" / "version.py").read_text(encoding="utf-8"),
                  re.MULTILINE).group(1)
SIMGE = os.environ.get("EKLE_ICNS") or None   # build_mac.sh PNG'den üretir
# Her işlemci için ayrı derlenir, sonra packaging/mac_birlestir.py birleştirir.
MIMARI = os.environ.get("EKLE_MAC_ARCH") or "arm64"

# Lisans metinleri paketin içine de girer (Hakkında penceresi oradan okur; ekle.spec ile aynı).
LISANSLAR = [ROOT / "LICENSE", ROOT / "UCUNCU_TARAF_LISANSLARI.txt"]
for _dosya in LISANSLAR:
    if not _dosya.is_file():
        raise SystemExit(f"Pakete girmesi gereken dosya yok: {_dosya}")

# Qt'nin kendi düğme yazıları (Tamam, Evet, Hayır) için Türkçe çeviri (src/main.py turkce_arayuz).
QT_TURKCE = Path(PyQt6.__file__).resolve().parent / "Qt6" / "translations" / "qtbase_tr.qm"
if not QT_TURKCE.is_file():
    raise SystemExit(f"Qt Türkçe çevirisi yok: {QT_TURKCE}")

a = Analysis(
    [str(ROOT / "packaging" / "ekle_launcher.py")],
    pathex=[str(ROOT)],
    datas=[
        (str(ROOT / "src" / "ui" / "resources"), "src/ui/resources"),
        (str(ROOT / "tessdata"), "tessdata"),
        (str(QT_TURKCE), "PyQt6/Qt6/translations"),
        *((str(d), ".") for d in LISANSLAR),
    ],
    hiddenimports=["src.main", "src.mcp_server.server", "pymupdf_fonts", *collect_submodules("pymupdf_fonts")],
    excludes=["pytest", "_pytest", "tkinter", "matplotlib", "IPython"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="EKLE",
    console=False,
    upx=False,
    argv_emulation=False,
    target_arch=MIMARI,
)
coll = COLLECT(exe, a.binaries, a.datas, name="EKLE", upx=False)

app = BUNDLE(
    coll,
    name="EKLE.app",
    icon=SIMGE,
    bundle_identifier="com.github.enesoz14.ekle",
    version=SURUM,
    info_plist={
        "CFBundleName": "EKLE",
        "CFBundleDisplayName": "EKLE",
        "CFBundleShortVersionString": SURUM,
        "CFBundleDevelopmentRegion": "tr",
        "NSHumanReadableCopyright": "© 2026 Enes Özhan. Lisans: GNU AGPL-3.0-or-later",
        # Tekerler ve gömülü Tesseract (conda-forge) macOS 13'e iner; packaging/mac_denetle.py denetler.
        "LSMinimumSystemVersion": "13.0",
        "NSHighResolutionCapable": True,
        "NSRequiresAquaSystemAppearance": True,   # arayüz açık temalıdır
        "NSDesktopFolderUsageDescription": "Seçtiğiniz dava klasöründeki belgeleri okumak ve çıktıyı yazmak için.",
        "NSDocumentsFolderUsageDescription": "Seçtiğiniz dava klasöründeki belgeleri okumak ve çıktıyı yazmak için.",
        "NSDownloadsFolderUsageDescription": "Seçtiğiniz dava klasöründeki belgeleri okumak ve çıktıyı yazmak için.",
        "NSRemovableVolumesUsageDescription": "Harici diskteki dava klasörünü okumak için.",
        "NSNetworkVolumesUsageDescription": "Ağ klasöründeki dava belgelerini okumak için.",
    },
)
